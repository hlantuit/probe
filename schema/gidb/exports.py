"""Export views of a PSDB GeoPackage.

  pangaea_flat()   one PANGAEA-style tab file per sampling feature (header block + data matrix;
                   '<' for censored, '?' prefix for questionable values, per the PANGAEA wiki)
  inice()          ice-content records (point/interval, depth, gravimetric/volumetric/visible ice)
  igsn_batch()     GFZ "FAIR SAMPLES Template v2.0" style CSV + DataCite JSON drafts (NOT sent)
  carbon_layers()  ISCN3 'layer' columns and Palmtag et al. 2022 'sample-data' columns
  permhg_soil()    PermHg V1.0 soil_hg_template.csv columns (-999 / 'NA' missing values)
  datapackage()    every base table as CSV + Parquet with a Frictionless datapackage.json

Usage: python -m gidb.exports out/psdb_examples.gpkg out/exports
"""
import csv
import datetime as _dt
import json
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ICE_CONTENT_VARS = ("gravimetric_water_content_dry_basis", "water_content_dry_basis_as_labelled",
                    "volumetric_water_content", "visible_ice_volume_fraction", "water_mass_per_volume",
                    "excess_ice_volume_fraction", "gravimetric_ice_content_wet_basis")
COUNTRY = {"CA": "CANADA", "RU": "RUSSIA", "US": "UNITED STATES", "NO": "NORWAY", "GL": "GREENLAND"}


def _con(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def _identity(m):
    return m["normalisation"] in (None, "identity") or str(m["normalisation"]).startswith("curated")


def _fmt(m):
    """Render one measurement the PANGAEA way."""
    if m["censoring"] in ("lt", "le", "gt", "ge"):
        sym = {"lt": "<", "le": "<=", "gt": ">", "ge": ">="}[m["censoring"]]
        dl = m["detection_limit"]
        if _identity(m) or dl is None:
            s = m["value_as_given"]
        else:
            from .units import normalise   # the factor is not stored; recompute it from the unit table
            fac = normalise(m["unit_as_given"])[1] or 1.0
            s = f"{sym}{dl * fac:.6g}"
    elif m["censoring"] == "range":
        s = f"{m['value_low_norm'] if m['value_low_norm'] is not None else m['value_low']:g}-" \
            f"{m['value_high_norm'] if m['value_high_norm'] is not None else m['value_high']:g}"
    elif m["value_norm"] is not None and m["normalisation"] not in (None, "identity") and \
            not str(m["normalisation"]).startswith("curated"):
        s = f"{m['value_norm']:.6g}"
    else:
        s = m["value_as_given"]
    if m["qc_flag"] == "questionable":
        s = "?" + s
    elif m["qc_flag"] == "bad":
        s = "/" + s
    return s


def _rereported(con):
    """Measurement ids that are the re-reported copy (a-side) of a same_result_as assertion.
    Convention: in identity_assertion(relation='same_result_as'), a_id is the copy and b_id the original."""
    return {r[0] for r in con.execute("SELECT a_id FROM identity_assertion WHERE entity_kind='measurement' "
                                      "AND relation='same_result_as' AND confidence IN ('certain','probable')")}


def _sample_positions(con):
    pos = defaultdict(dict)
    for p in con.execute("SELECT * FROM position WHERE sample_id IS NOT NULL"):
        pos[p["sample_id"]][p["axis"]] = p
    return pos


def _interval_positions(con):
    pos = defaultdict(dict)
    for p in con.execute("SELECT * FROM position WHERE interval_id IS NOT NULL"):
        pos[p["interval_id"]][p["axis"]] = p
    return pos


# ---------------------------------------------------------------------------
def pangaea_flat(db, out_dir):
    con = _con(db)
    out = Path(out_dir) / "pangaea_flat"
    out.mkdir(parents=True, exist_ok=True)
    pos = _sample_positions(con)
    files = []
    for f in con.execute("SELECT * FROM sampling_feature ORDER BY sf_id").fetchall():
        ms = con.execute("""SELECT m.*, s.label AS slabel, s.igsn, o.name AS lab, mt.name_as_given AS method,
                                   src.doi, src.citation, src.licence_code
                            FROM measurement m JOIN sample s ON s.sample_id = m.sample_id
                            LEFT JOIN organization o ON o.org_id = m.lab_org_id
                            LEFT JOIN method mt ON mt.method_id = m.method_id
                            JOIN source src ON src.source_id = m.source_id
                            WHERE s.sf_id = ? AND m.statistic = 'value'""", (f["sf_id"],)).fetchall()
        if not ms:
            continue
        site = con.execute("SELECT * FROM site WHERE site_id=?", (f["site_id"],)).fetchone()
        cols = {}
        for m in ms:
            key = (m["variable_code"], m["unit_norm"] or m["unit_as_given"], m["lab"] or "", m["method"] or "")
            cols.setdefault(key, {"doi": set(), "var_given": m["variable_as_given"]})["doi"].add(m["doi"] or m["source_id"])
        keys = sorted(cols)
        rows = defaultdict(dict)
        for m in ms:
            key = (m["variable_code"], m["unit_norm"] or m["unit_as_given"], m["lab"] or "", m["method"] or "")
            rows[m["sample_id"]][key] = _fmt(m)
        lic = sorted({m["licence_code"] or "unknown" for m in ms})
        cits = sorted({m["citation"] for m in ms})
        lat = f["lat"] if f["lat"] is not None else site["lat"]
        lon = f["lon"] if f["lon"] is not None else site["lon"]
        head = ["/* DATA DESCRIPTION:",
                f"Citation:\tPSDB export (not a PANGAEA dataset) of sampling feature {f['label_as_given']}, "
                f"generated {_dt.date.today().isoformat()}",
                "Source(s):\t" + "\n\t".join(cits),
                f"Event(s):\t{f['label_as_given']} * LATITUDE: {lat:.6f} * LONGITUDE: {lon:.6f}"
                + (f" * ELEVATION: {f['surface_elevation_m']} m" if f["surface_elevation_m"] is not None else "")
                + f" * LOCATION: {site['name']}"
                + (f" * METHOD/DEVICE: {f['device_as_given']}" if f["device_as_given"] else ""),
                "Parameter(s):\tEvent label (Event)", "\tSample label (Sample label)", "\tIGSN (IGSN)",
                "\tDEPTH, sediment/rock [m] (Depth sed) * GEOCODE * COMMENT: midpoint when an interval is given",
                "\tDepth, top/min [m] (Depth top)", "\tDepth, bottom/max [m] (Depth bot)",
                "\tELEVATION [m a.s.l.] (Elevation)", "\tPOINT DISTANCE from start [m] (Distance)"]
        for k in keys:
            var, unit, lab, meth = k
            line = f"\t{var} [{unit}] ({cols[k]['var_given'] or var})"
            if meth:
                line += f" * METHOD/DEVICE: {meth}"
            line += " * COMMENT: source " + ", ".join(sorted(cols[k]["doi"])) + (f"; lab {lab}" if lab else "")
            head.append(line)
        head += [f"License:\t{', '.join(lic)} (per contributing source; see Source(s))",
                 "Quality flags:\t'<' below detection limit; '?' questionable (PSDB qc_flag), as on wiki.pangaea.de/wiki/Quality_flag",
                 "*/"]
        hdr = ["Event", "Sample label", "IGSN", "Depth sed [m]", "Depth top [m]", "Depth bot [m]",
               "Elevation [m a.s.l.]", "Distance [m]"] + [f"{k[0]} [{k[1]}]" + (f" ({k[2]})" if k[2] else "") for k in keys]
        lines = ["\t".join(hdr)]
        samples = con.execute("SELECT sample_id, label, igsn FROM sample WHERE sf_id=? ORDER BY sample_id",
                              (f["sf_id"],)).fetchall()

        def sortkey(s):
            p = pos.get(s["sample_id"], {})
            for ax in ("depth_below_surface", "sequence_index", "elevation_asl"):
                if ax in p:
                    v = p[ax]["value"] if p[ax]["value"] is not None else p[ax]["top"]
                    return (0, -v if ax == "elevation_asl" else v)
            return (1, s["label"] or "")
        for s in sorted(samples, key=sortkey):
            if s["sample_id"] not in rows:
                continue
            p = pos.get(s["sample_id"], {})
            d = p.get("depth_below_surface")
            dmid = (d["value"] if d["value"] is not None else (d["top"] + d["bottom"]) / 2
                    if d["top"] is not None and d["bottom"] is not None else d["top"]) if d else None
            e = p.get("elevation_asl")
            dist = p.get("distance_along_transect")
            vals = [f["label_as_given"], s["label"] or "", s["igsn"] or "",
                    "" if dmid is None else f"{dmid:g}",
                    "" if not d or d["top"] is None else f"{d['top']:g}",
                    "" if not d or d["bottom"] is None else f"{d['bottom']:g}",
                    "" if not e or e["value"] is None else f"{e['value']:g}",
                    "" if not dist or dist["value"] is None else f"{dist['value']:g}"]
            vals += [rows[s["sample_id"]].get(k, "") for k in keys]
            lines.append("\t".join(vals))
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", f["label_as_given"])[:60]
        fp = out / f"{safe}.tab"
        fp.write_text("\n".join(head) + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
        files.append((fp, len(lines) - 1, len(keys)))
    return files


# ---------------------------------------------------------------------------
INICE_FIELDS = ["record_id", "record_level", "site_name", "latitude", "longitude", "location_uncertainty_m",
                "location_accuracy", "feature_label", "feature_type", "sample_label", "igsn", "depth_top_m",
                "depth_bottom_m", "depth_mid_m", "frozen_state", "material", "texture_as_given",
                "ice_description_as_given", "ice_content_variable", "value", "value_low", "value_high", "unit",
                "censoring", "is_derived", "derivation", "qc_flag", "qc_note", "method", "source_doi_or_id",
                "source_locator", "psdb_measurement_id"]


def inice(db, path):
    """Ice-content export. The InICE data sheet is not public (its 2025 application PDF defines no
    fields), so this is a PROPOSED layout to be agreed with InICE (via J. Strauss)."""
    con = _con(db)
    spos, ipos = _sample_positions(con), _interval_positions(con)
    rows = []
    q = f"""SELECT m.*, src.doi FROM measurement m JOIN source src ON src.source_id=m.source_id
            WHERE m.variable_code IN ({','.join('?' * len(ICE_CONTENT_VARS))}) AND m.statistic='value'
            AND (m.sample_id IS NOT NULL OR m.interval_id IS NOT NULL)"""
    for m in con.execute(q, ICE_CONTENT_VARS).fetchall():
        if m["sample_id"]:
            s = con.execute("SELECT * FROM v_sample_context WHERE sample_id=?", (m["sample_id"],)).fetchone()
            p = spos.get(m["sample_id"], {}).get("depth_below_surface")
            smp = con.execute("SELECT * FROM sample WHERE sample_id=?", (m["sample_id"],)).fetchone()
            base = dict(record_level="sample", site_name=s["site_name"], latitude=s["lat"], longitude=s["lon"],
                        location_uncertainty_m=s["location_uncertainty_m"], location_accuracy=s["location_accuracy_code"],
                        feature_label=s["sf_label"], feature_type=s["sf_type_code"], sample_label=s["label"],
                        igsn=s["igsn"], material=smp["material_type_code"], texture_as_given=smp["material_as_given"],
                        frozen_state="frozen" if smp["material_type_code"] == "bulk_frozen_sediment" else "unknown",
                        ice_description_as_given=None)
        else:
            iv = con.execute("SELECT * FROM interval WHERE interval_id=?", (m["interval_id"],)).fetchone()
            f = con.execute("SELECT f.*, si.name AS site_name, si.lat AS slat, si.lon AS slon, "
                            "si.location_uncertainty_m AS sunc, si.location_accuracy_code AS sacc "
                            "FROM sampling_feature f JOIN site si ON si.site_id=f.site_id WHERE f.sf_id=?",
                            (iv["sf_id"],)).fetchone()
            p = ipos.get(m["interval_id"], {}).get("depth_below_surface")
            base = dict(record_level="interval", site_name=f["site_name"], latitude=f["lat"] or f["slat"],
                        longitude=f["lon"] or f["slon"],
                        location_uncertainty_m=f["location_uncertainty_m"] or f["sunc"],
                        location_accuracy=f["location_accuracy_code"] or f["sacc"], feature_label=f["label_as_given"],
                        feature_type=f["sf_type_code"], sample_label=None, igsn=None,
                        material=iv["host_material_code"], texture_as_given=iv["texture_as_given"],
                        frozen_state=iv["frozen_state"] or "unknown",
                        ice_description_as_given=iv["ice_description_as_given"])
        top = p["top"] if p else None
        bot = p["bottom"] if p else None
        mid = (p["value"] if p and p["value"] is not None else
               (top + bot) / 2 if top is not None and bot is not None else None) if p else None
        meth = con.execute("SELECT name_as_given FROM method WHERE method_id=?", (m["method_id"],)).fetchone() if m["method_id"] else None
        rec = dict(base, record_id=f"inice:{m['measurement_id']}", depth_top_m=top, depth_bottom_m=bot, depth_mid_m=mid,
                   ice_content_variable=m["variable_code"],
                   value=m["value_norm"] if m["value_norm"] is not None else m["value_num"],
                   value_low=m["value_low_norm"] if m["value_low_norm"] is not None else m["value_low"],
                   value_high=m["value_high_norm"] if m["value_high_norm"] is not None else m["value_high"],
                   unit=m["unit_norm"] or m["unit_as_given"], censoring=m["censoring"], is_derived=m["is_derived"],
                   derivation=m["derivation"], qc_flag=m["qc_flag"], qc_note=m["qc_note"],
                   method=meth[0] if meth else None, source_doi_or_id=m["doi"] or m["source_id"],
                   source_locator=m["source_locator"], psdb_measurement_id=m["measurement_id"])
        rows.append(rec)
        # exact re-expression: dry-basis gravimetric water content -> wet-basis (absolute) content
        if m["variable_code"] == "gravimetric_water_content_dry_basis" and m["value_num"] is not None:
            w = m["value_num"]
            rows.append(dict(rec, record_id=f"inice:{m['measurement_id']}:wet", ice_content_variable=
                             "gravimetric_water_content_wet_basis", value=round(100 * w / (100 + w), 2),
                             value_low=None, value_high=None, unit="percent", is_derived=1,
                             derivation="w_wet = 100*w_dry/(100+w_dry); same water, other reference mass; "
                                        "equals ice content only if all water was frozen"))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=INICE_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in INICE_FIELDS})
    return len(rows)


# ---------------------------------------------------------------------------
FAIR_COLS = ["igsn", "name", "sample_other_names", "is_private", "parent_igsn", "parent_sample_name",
             "sample_type", "material", "description", "age_min", "age_max", "age_unit", "collection_start_date",
             "depth_min", "depth_max", "depth_scale", "collection_method", "collection_method_descr",
             "cruise_field_prgrm", "latitude", "longitude", "coordinate_system", "elevation", "elevation_unit",
             "primary_location_name", "locality", "country", "collector", "orcid", "affiliation", "current_archive",
             "sampleAccess", "relatedIdentifier", "relatedidentifierType", "relationtype",
             "_psdb_id", "_level", "_register_recommendation", "_missing_mandatory"]
SAMPLE_TYPE = {"core": "Core", "borehole": "Bore Hole", "exposure": "Terrestrial Section",
               "thaw_slump_headwall": "Terrestrial Section", "core_section": "Core Section",
               "field_sample": "Individual Sample", "subsample": "Individual Sample", "extract": "Individual Sample",
               "split": "Individual Sample", "aliquot": "Individual Sample", "dated_fraction": "Individual Sample",
               "composite": "Other"}
MATERIAL = {"ice": "Ice", "meltwater": "Liquid>aqueous", "pore_water": "Liquid>aqueous>porewater",
            "bulk_frozen_sediment": "Sediment", "sediment": "Sediment", "peat": "Organic Material",
            "plant_macrofossil": "Organic Material", "surface_water": "Liquid>aqueous"}
METHOD = {"rotary_core_drill": "Coring>DrillCorer", "hand_ice_drill": "Coring>HandHeldCorer",
          "chain_saw": "Manual>Chainsaw", "hand_sampling": "Manual", "sipre_corer": "Coring>Sipre",
          "soil_sampling_ring": "Manual>Corer", "hole_saw_subsampling": "Drill>Electric>Holesaw",
          "grab_engineering": "Grab", "crrel_core": "Coring>DrillCorer", "unknown": "Unknown"}
MANDATORY = ("name", "sample_type", "material", "collector", "affiliation")


def _pi_of_feature(con, sf_id):
    while sf_id:
        r = con.execute("""SELECT p.name, p.orcid FROM agent_role a JOIN person p ON p.person_id=a.person_id
                           WHERE a.entity_kind='sampling_feature' AND a.entity_id=? AND a.role IN ('pi','collector')""",
                        (sf_id,)).fetchone()
        if r:
            return r
        sf_id = con.execute("SELECT parent_sf_id FROM sampling_feature WHERE sf_id=?", (sf_id,)).fetchone()[0]
    return None


def igsn_batch(db, out_dir, prefix="10.60510"):
    """Registration batch. Nothing is sent. `prefix` is a placeholder for the allocating agent's
    prefix (10.60510 = GFZ IGSN catalogue per IGSN e.V.); the namespace is a authors' decision."""
    con = _con(db)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pos = _sample_positions(con)
    rows, drafts = [], []
    feats = con.execute("""SELECT f.*, si.name AS site_name, si.country_code, si.lat AS slat, si.lon AS slon
                           FROM sampling_feature f JOIN site si ON si.site_id=f.site_id
                           WHERE f.sf_type_code IN ('core','borehole','exposure','thaw_slump_headwall')""").fetchall()
    fname = {}
    for f in feats:
        pi = _pi_of_feature(con, f["sf_id"])
        r = dict(igsn=f["igsn"] or "", name=f["label_as_given"], sample_other_names=f["sf_id"], is_private=0,
                 sample_type=SAMPLE_TYPE.get(f["sf_type_code"], "Other"), material="Sediment" if f["sf_type_code"] in ("core", "borehole") else "Other",
                 description=f"{f['sf_type_code']} at {f['site_name']}" + (f"; length {f['total_length_m']} m" if f["total_length_m"] else ""),
                 collection_start_date=f["date_start"] or "", collection_method=METHOD.get(f["device_code"] or "unknown", "Unknown"),
                 collection_method_descr=f["device_as_given"] or "", latitude=f["lat"] if f["lat"] is not None else f["slat"],
                 longitude=f["lon"] if f["lon"] is not None else f["slon"], coordinate_system="WGS84",
                 elevation=f["surface_elevation_m"] if f["surface_elevation_m"] is not None else "",
                 elevation_unit="m above sea level" if f["surface_elevation_m"] is not None else "",
                 primary_location_name=f["site_name"], country=COUNTRY.get(f["country_code"], f["country_code"] or ""),
                 collector=pi["name"] if pi else "", orcid=pi["orcid"] if pi else "", affiliation="",
                 sampleAccess="", _psdb_id=f["sf_id"], _level="parent", parent_sample_name="")
        rows.append(r)
        fname[f["sf_id"]] = f["label_as_given"]
    samples = con.execute("""SELECT s.*, f.label_as_given AS sf_label, f.sf_type_code, f.device_code AS sf_device,
                                    f.depth_zero_ref, f.lat AS flat, f.lon AS flon, f.parent_sf_id, f.campaign_id,
                                    si.name AS site_name, si.country_code, si.lat AS slat, si.lon AS slon
                             FROM sample s JOIN sampling_feature f ON f.sf_id=s.sf_id JOIN site si ON si.site_id=f.site_id
                             ORDER BY s.parent_sample_id IS NOT NULL, s.sample_id""").fetchall()
    labels = {s["sample_id"]: s["label"] for s in samples}
    for s in samples:
        p = pos.get(s["sample_id"], {})
        d = p.get("depth_below_surface")
        e = p.get("elevation_asl")
        if s["parent_sample_id"]:
            parent_name = labels.get(s["parent_sample_id"], "")
        else:
            # nearest registrable ancestor feature
            sf_id, parent_name = s["sf_id"], ""
            while sf_id:
                if sf_id in fname:
                    parent_name = fname[sf_id]
                    break
                sf_id = con.execute("SELECT parent_sf_id FROM sampling_feature WHERE sf_id=?", (sf_id,)).fetchone()[0]
        pi = _pi_of_feature(con, s["sf_id"])
        dois = [r[0] for r in con.execute("""SELECT DISTINCT src.doi FROM occurrence o JOIN source src ON src.source_id=o.source_id
                                              WHERE o.entity_kind='sample' AND o.entity_id=? AND src.doi IS NOT NULL""",
                                           (s["sample_id"],))]
        gfz = [r[0] for r in con.execute("SELECT identifier FROM alternate_identifier WHERE entity_kind='sample' AND entity_id=?",
                                         (s["sample_id"],))]
        access = {"consumed": "destroyed", "destroyed": "destroyed", "curated": "accessible"}.get(s["physical_status"], "")
        rec = "review"
        if s["physical_status"] in ("curated", "exists_uncurated"):
            rec = "yes"
        elif s["existence_evidence"] == "described_in_literature":
            rec = "no_unless_PI_decides"
        r = dict(igsn=s["igsn"] or "", name=s["label"] or s["sample_id"], sample_other_names=";".join([s["sample_id"]] + gfz),
                 is_private=0, parent_igsn="", parent_sample_name=parent_name,
                 sample_type=SAMPLE_TYPE.get(s["sample_kind"], "Other"), material=MATERIAL.get(s["material_type_code"], "Other"),
                 description="; ".join(x for x in [s["material_as_given"], s["ice_type_as_given"], s["preparation_as_given"],
                                                   f"PSDB existence evidence: {s['existence_evidence']}"] if x),
                 collection_start_date=s["collection_date"] or "",
                 depth_min="" if not d else (d["value"] if d["value"] is not None else d["top"]),
                 depth_max="" if not d else (d["value"] if d["value"] is not None else d["bottom"]),
                 depth_scale="m below ground surface" if d else "",
                 collection_method=METHOD.get(s["collection_device_code"] or "unknown", "Unknown"),
                 collection_method_descr=s["collection_device_as_given"] or "",
                 cruise_field_prgrm=(s["campaign_id"] or "").replace("camp:", ""),
                 latitude=s["flat"] if s["flat"] is not None else s["slat"],
                 longitude=s["flon"] if s["flon"] is not None else s["slon"], coordinate_system="WGS84",
                 elevation="" if not e or e["value"] is None else e["value"],
                 elevation_unit="m above sea level" if e and e["value"] is not None else "",
                 primary_location_name=s["site_name"], locality=s["sf_label"],
                 country=COUNTRY.get(s["country_code"], s["country_code"] or ""),
                 collector=pi["name"] if pi else "", orcid=pi["orcid"] if pi else "", affiliation="",
                 sampleAccess=access, relatedIdentifier=";".join(dois), relatedidentifierType=";".join("DOI" for _ in dois),
                 relationtype=";".join("IsReferencedBy" for _ in dois), _psdb_id=s["sample_id"],
                 _level="child", _register_recommendation=rec)
        rows.append(r)
        drafts.append({"data": {"type": "dois", "attributes": {
            "prefix": prefix,
            "types": {"resourceTypeGeneral": "PhysicalObject", "resourceType": r["sample_type"]},
            "titles": [{"title": r["name"]}],
            "creators": [{"name": pi["name"], "nameType": "Personal",
                          "nameIdentifiers": [{"nameIdentifier": f"https://orcid.org/{pi['orcid']}", "nameIdentifierScheme": "ORCID"}]
                          if pi and pi["orcid"] else []}] if pi else [{"name": ":unkn"}],
            "publisher": {"name": "TO BE SET: registering organisation (PI decision)"},
            "publicationYear": _dt.date.today().year,
            "alternateIdentifiers": [{"alternateIdentifier": s["sample_id"], "alternateIdentifierType": "local"}],
            "dates": ([{"date": s["collection_date"], "dateType": "Collected"}] if s["collection_date"] else []),
            "geoLocations": [{"geoLocationPlace": s["site_name"],
                              "geoLocationPoint": {"pointLatitude": r["latitude"], "pointLongitude": r["longitude"]}}],
            "relatedIdentifiers": [{"relatedIdentifier": dd, "relatedIdentifierType": "DOI", "relationType": "IsReferencedBy",
                                    "resourceTypeGeneral": "Dataset"} for dd in dois],
            "descriptions": [{"description": r["description"], "descriptionType": "Other"}],
            "_psdb_parent_pending": s["parent_sample_id"] or parent_name or None,
            "_psdb_note": "draft only - parent IsPartOf link is added after the parent IGSN exists; consumed samples "
                          "get a dates entry dateType 'Other', dateInformation 'Destroyed' once the date is known"}}})
    for r in rows:
        miss = [k for k in MANDATORY if not r.get(k)]
        r["_missing_mandatory"] = ";".join(miss)
        r.setdefault("_register_recommendation", "yes" if r["_level"] == "parent" else "review")
    with open(out / "igsn_fair_samples_batch.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FAIR_COLS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FAIR_COLS})
    (out / "igsn_datacite_drafts.NOT_SENT.json").write_text(json.dumps(drafts, indent=1, ensure_ascii=False), encoding="utf-8")
    return len(rows), sum(1 for r in rows if r["_missing_mandatory"])


# ---------------------------------------------------------------------------
ISCN_COLS = ["dataset_name_sub", "lat (dec. deg)", "long (dec. deg)", "datum (datum)", "country (country)", "site_name",
             "observation_date (YYYY-MM-DD)", "profile_name", "layer_name", "layer_top (cm)", "layer_bot (cm)",
             "hzn_desgn", "layer_note", "bd_method", "bd_samp (g cm-3)", "c_method", "c_tot (percent)", "oc (percent)",
             "n_tot (percent)", "c_to_n (mass ratio)", "13c (‰)", "14c_age (BP)", "14c_age_sigma (BP)",
             "textureClass", "locator_parent_alias"]
PALMTAG_COLS = ["Site name & location", "Sample name with depth", "Upper sample depth", "Lower sample depth",
                "Increment thickness (cm)", "N %", "C/N weight ratio", "C ea (%) and LOI", "Dry bulk density  (g/cm3)",
                "PF (0=no; 1=yes)", "Isotope data δ13C/12C"]


def carbon_layers(db, out_dir):
    con = _con(db)
    out = Path(out_dir)
    pos = _sample_positions(con)
    vals = defaultdict(dict)
    copies = _rereported(con)
    for m in con.execute("""SELECT m.*, mt.name_as_given AS method FROM measurement m LEFT JOIN method mt ON mt.method_id=m.method_id
                            WHERE m.sample_id IS NOT NULL AND m.statistic='value' ORDER BY m.measurement_id"""):
        if m["measurement_id"] in copies:
            continue          # counted once, at its original
        prev = vals[m["sample_id"]].get(m["variable_code"])
        if prev is None or (prev["qc_flag"] == "questionable" and m["qc_flag"] != "questionable"):
            vals[m["sample_id"]][m["variable_code"]] = m
    iscn, palm, skipped = [], [], 0
    for s in con.execute("SELECT * FROM v_sample_context").fetchall():
        v = vals.get(s["sample_id"], {})
        if not ({"toc_mass_fraction", "tc_mass_fraction", "tn_mass_fraction"} & set(v)):
            continue
        d = pos.get(s["sample_id"], {}).get("depth_below_surface")
        if not d or d["top"] is None or d["bottom"] is None:
            skipped += 1          # ISCN layers need top AND bottom; a point depth is not invented into a layer
            continue
        # 14C on a dated child fraction is reported on its parent layer
        c14 = con.execute("""SELECT m.value_num, m.uncertainty FROM sample c JOIN measurement m ON m.sample_id=c.sample_id
                             WHERE c.parent_sample_id=? AND m.variable_code='c14_age_conventional'""", (s["sample_id"],)).fetchone()
        smp = con.execute("SELECT * FROM sample WHERE sample_id=?", (s["sample_id"],)).fetchone()
        srcs = {m["source_id"] for m in v.values()}

        def g(code):
            m = v.get(code)
            if not m or m["censoring"] not in ("none", "approx") or m["value_num"] is None:
                return ""
            return m["value_norm"] if m["value_norm"] is not None else m["value_num"]
        bd = g("dry_bulk_density")
        iscn.append({"dataset_name_sub": ";".join(sorted(srcs)), "lat (dec. deg)": s["lat"], "long (dec. deg)": s["lon"],
                     "datum (datum)": "WGS84", "country (country)": s["country_code"], "site_name": s["site_name"],
                     "observation_date (YYYY-MM-DD)": smp["collection_date"] or "", "profile_name": s["sf_label"],
                     "layer_name": s["label"], "layer_top (cm)": round(d["top"] * 100, 1),
                     "layer_bot (cm)": round(d["bottom"] * 100, 1), "hzn_desgn": "",
                     "layer_note": f"PSDB {s['sample_id']}; material {smp['material_type_code']}",
                     "bd_method": (v["dry_bulk_density"]["method"] or "") if "dry_bulk_density" in v else "",
                     "bd_samp (g cm-3)": bd, "c_method": (v.get("toc_mass_fraction") or {"method": ""})["method"] or "",
                     "c_tot (percent)": g("tc_mass_fraction"), "oc (percent)": g("toc_mass_fraction"),
                     "n_tot (percent)": g("tn_mass_fraction"), "c_to_n (mass ratio)": g("c_n_ratio"),
                     "13c (‰)": g("d13C_org"), "14c_age (BP)": c14["value_num"] if c14 else "",
                     "14c_age_sigma (BP)": c14["uncertainty"] if c14 else "", "textureClass": smp["material_as_given"] or "",
                     "locator_parent_alias": s["sf_id"]})
        palm.append({"Site name & location": s["site_name"], "Sample name with depth": s["label"],
                     "Upper sample depth": round(d["top"] * 100, 1), "Lower sample depth": round(d["bottom"] * 100, 1),
                     "Increment thickness (cm)": round((d["bottom"] - d["top"]) * 100, 1), "N %": g("tn_mass_fraction"),
                     "C/N weight ratio": g("c_n_ratio"), "C ea (%) and LOI": g("toc_mass_fraction"),
                     "Dry bulk density  (g/cm3)": bd,
                     "PF (0=no; 1=yes)": 1 if smp["material_type_code"] == "bulk_frozen_sediment" else (0 if "active" in (smp["material_as_given"] or "") else ""),
                     "Isotope data δ13C/12C": g("d13C_org")})
    for name, cols, rows in (("carbon_iscn3_layer.csv", ISCN_COLS, iscn), ("carbon_palmtag2022_sample.csv", PALMTAG_COLS, palm)):
        with open(out / name, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
    return len(iscn), skipped


# ---------------------------------------------------------------------------
PERMHG_COLS = ["Site_ID", "Location_ID", "country", "Sample_ID", "Date", "Laboratory", "Contact_NAme", "Contact_email",
               "Paper_code", "Latitude", "Longitude", "Soil_typ", "Horizon", "Veg_typ", "D_min", "D_max", "D_ave",
               "Bulk_den", "Bulk_den_e", "LOI", "SOC_inst", "SOC", "SOC_err", "STHg_inst", "STHg", "STHg_err",
               "RHgC", "RHgC_err", "VWC", "VWC_err", "Notes", "Extractor", "Range Flag", "Outlier Flag"]


def permhg_soil(db, path):
    con = _con(db)
    pos = _sample_positions(con)
    rows = []
    for m in con.execute("""SELECT m.*, mt.name_as_given AS method, src.citation FROM measurement m
                            LEFT JOIN method mt ON mt.method_id=m.method_id JOIN source src ON src.source_id=m.source_id
                            WHERE m.variable_code='mercury_total_solid' AND m.sample_id IS NOT NULL AND m.statistic='value'"""):
        s = con.execute("SELECT * FROM v_sample_context WHERE sample_id=?", (m["sample_id"],)).fetchone()
        smp = con.execute("SELECT * FROM sample WHERE sample_id=?", (m["sample_id"],)).fetchone()
        site = con.execute("SELECT * FROM site WHERE site_id=?", (s["site_id"],)).fetchone()
        oth = {x["variable_code"]: x for x in con.execute(
            """SELECT m2.*, mt.name_as_given AS method FROM measurement m2 LEFT JOIN method mt ON mt.method_id=m2.method_id
               WHERE m2.sample_id=? AND m2.statistic='value'""", (m["sample_id"],))}
        d = pos.get(m["sample_id"], {}).get("depth_below_surface")
        top = d["top"] if d and d["top"] is not None else (d["value"] if d else None)
        bot = d["bottom"] if d and d["bottom"] is not None else (d["value"] if d else None)

        def num(x):
            return -999 if x is None else x
        soc = oth.get("toc_mass_fraction")
        soc_v = soc["value_num"] if soc and soc["censoring"] == "none" else None
        hg = m["value_norm"] if m["censoring"] == "none" else None
        bd = oth.get("dry_bulk_density")
        au = re.match(r"([^,;]+),", m["citation"])
        yr = re.search(r"\((\d{4})\)", m["citation"])
        cdate = smp["collection_date"] or ""
        try:
            cdate = _dt.date.fromisoformat(cdate[:10]).strftime("%m/%d/%Y")
        except ValueError:
            cdate = "NA"
        notes = [f"PSDB {m['sample_id']}"]
        if "water_mass_per_volume" in oth:
            notes.append("water mass per volume (g/cm3) available in PSDB; not converted to VWC (needs a density assumption)")
        rows.append({"Site_ID": site["name"], "Location_ID": site["region"] or "NA", "country": COUNTRY.get(site["country_code"], "NA"),
                     "Sample_ID": smp["label"], "Date": cdate, "Laboratory": "NA", "Contact_NAme": "NA", "Contact_email": "NA",
                     "Paper_code": f"{au.group(1).strip()}_{yr.group(1)}" if au and yr else "NA",
                     "Latitude": s["lat"], "Longitude": s["lon"], "Soil_typ": "NA", "Horizon": smp["material_as_given"] or "NA",
                     "Veg_typ": "NA", "D_min": num(None if top is None else round(top * 100, 2)),
                     "D_max": num(None if bot is None else round(bot * 100, 2)),
                     "D_ave": num(None if top is None else round((top + bot) * 50, 2)),
                     "Bulk_den": num(bd["value_num"] if bd else None), "Bulk_den_e": -999, "LOI": -999,
                     "SOC_inst": soc["method"] if soc and soc["method"] else "NA", "SOC": num(soc_v), "SOC_err": -999,
                     "STHg_inst": m["method"] or "NA", "STHg": num(hg), "STHg_err": -999,
                     "RHgC": num(round(hg / (soc_v * 10), 6) if hg is not None and soc_v else None), "RHgC_err": -999,
                     "VWC": -999, "VWC_err": -999, "Notes": "; ".join(notes), "Extractor": "PSDB",
                     "Range Flag": -999, "Outlier Flag": -999})
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=PERMHG_COLS)
        w.writeheader()
        w.writerows(rows)
    return len(rows)


# ---------------------------------------------------------------------------
def datapackage(db, out_dir):
    """All base tables as CSV + Parquet, described by a Frictionless Data Package."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from .jsonschema_gen import BUNDLE_TABLES
    from .validator import FK, PK
    con = _con(db)
    out = Path(out_dir) / "datapackage"
    out.mkdir(parents=True, exist_ok=True)
    resources = []
    tmap = {"TEXT": "string", "REAL": "number", "INTEGER": "integer", "BLOB": "string"}
    for t in BUNDLE_TABLES + ["vocab_term"]:
        info = [r for r in con.execute(f"PRAGMA table_info({t})") if r[1] not in ("fid", "geom")]
        names = [r[1] for r in info]
        data = con.execute(f"SELECT {','.join(names)} FROM {t}").fetchall()
        with open(out / f"{t}.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(names)
            w.writerows([list(r) for r in data])
        cols = {n: [r[i] for r in data] for i, n in enumerate(names)}
        arrays = {}
        for r in info:
            typ = {"REAL": pa.float64(), "INTEGER": pa.int64()}.get(r[2].upper(), pa.string())
            arrays[r[1]] = pa.array(cols[r[1]], type=typ)
        pq.write_table(pa.table(arrays), out / f"{t}.parquet")
        schema = {"fields": [{"name": r[1], "type": tmap.get(r[2].upper(), "string"),
                              **({"constraints": {"required": True}} if r[3] else {})} for r in info]}
        if t in PK:
            schema["primaryKey"] = PK[t]
        fks = [{"fields": col, "reference": {"resource": tgt, "fields": PK[tgt]}}
               for (tt, col), tgt in FK.items() if tt == t]
        if fks:
            schema["foreignKeys"] = fks
        resources.append({"name": t, "path": f"{t}.csv", "profile": "tabular-data-resource", "format": "csv",
                          "encoding": "utf-8", "schema": schema})
    pkg = {"name": "psdb-examples", "title": "Permafrost sample database - example records",
           "profile": "tabular-data-package", "version": "0.2.0",
           "licenses": [{"name": "mixed", "title": "per-row source licence, see table 'source' (licence_code)"}],
           "resources": resources}
    (out / "datapackage.json").write_text(json.dumps(pkg, indent=1, ensure_ascii=False), encoding="utf-8")
    return out / "datapackage.json"


def main(argv):
    db, out = argv[0], Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    print("pangaea_flat:", [(p.name, n, k) for p, n, k in pangaea_flat(db, out)])
    print("inice rows:", inice(db, out / "inice_ice_content.csv"))
    print("igsn rows, rows missing mandatory fields:", igsn_batch(db, out))
    print("carbon layers (written, skipped point-depth samples):", carbon_layers(db, out))
    print("permhg rows:", permhg_soil(db, out / "permhg_soil_hg.csv"))
    print("datapackage:", datapackage(db, out))


if __name__ == "__main__":
    main(sys.argv[1:])
