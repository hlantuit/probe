#!/usr/bin/env python3
"""Load the MSU tabular (massive) ground-ice database into the EXISTING database $PSDB/db/psdb.gpkg (append only, idempotent).

Source  Streletskaya I.D., Ukraintseva N.G., Drozdov I.D. (MSU Faculty of Geography, INTAS 97-0484, "MGU, Moscow, 2001"): the web database
        www.geogr.msu.ru/cryolithology (404 today), read from the Internet Archive captures; described in their ICOP 2003 paper "A digital
        database on tabular ground ice in the Arctic". 164 points on an index map; each point lists the references "having more or less the
        same geographical coordinates". Only the point list (number, region, location, coordinates) and the five references of point 140 were
        ever archived: the other 163 reference sheets, the abstracts, tables and figures are lost. hpc/parse_msu_tabular.py turned the captures
        into harvest_grey_ru/msu_tabular_sites.csv (164 rows; 157 with parsed coordinates) and msu_tabular_references.csv (5 rows).

One record per point WITH coordinates, in the shape the schema prescribes for "site known only from literature" (MODEL.md, example E7):
  site (known_only_from_literature = 1)  >  sampling_feature 'literature_site_record'  >  aggregate (material MAT_ICE, ice form, no values)
  + one occurrence per entity (verbatim CSV row), + source_citation rows for the references of point 140.
The AGGREGATE is what dashboard/count_compilation.py counts in `tabular_ice_sites` (a site counts when a sample or an aggregate on it carries
ice_form_code FORM_TABULAR / FORM_MASSIVE / FORM_MASSIVE_IRREG); a site and a literature_site_record alone would not be counted.

Rules (also written into the bundles' curation notes)
- Coordinates are kept as printed ('69*48 N / 155*30 W' in coords_as_given, the two halves in occurrence.lat_as_given / lon_as_given); decimal
  degrees are recomputed from the printed degrees and minutes and must agree with the CSV (4 decimals). Nothing is geocoded: 7 points without
  usable coordinates ('?', blank, or a latitude without its hemisphere letter) are NOT loaded and are listed in the summary.
- Location uncertainty is never smaller than what the printed digits allow, and the digits say less than they seem to: minutes of 00 and 30
  are over-represented (lat 26 and 25 of 157, lon 41 and 27; 2.6 expected per value if minutes were uniform), so a coordinate printed with
  minutes 00 is taken as rounded to a whole degree (step 60'), 30 to 30', other multiples of 15 / 10 / 5 minutes to that step, anything else
  to 1'. radius = half diagonal of the rounding cell. Where the most specific part of the location text names an area (river basin, region,
  coast, bay, deposit ...) the radius is at least 25 km: the same place name sits at points 44 km (145 / 169, Bolshaya Kheta river basin) and
  56 km (221 / 222, Rekuul river) apart. Both numbers are conventions for the  (uncertainty_basis class_default_convention when
  the area floor decides, inferred_from_decimal_precision otherwise).
- Ice form: where the point's own description (location text, archived reference titles and key words) says 'tabular' or 'massive ice' that
  states the form (FORM_TABULAR / FORM_MASSIVE); otherwise the form is the database's own subject for every point, 'tabular ground ice (TGI)'
  (FORM_TABULAR, said so in the aggregate note). A genesis is NOT coded (only point 140 carries one, 'injection genesis', in key words kept
  verbatim). Missing is not zero: no ice content, thickness or sample count is invented.
- Suspected source errors are never corrected: the cells of reference 140-5 are misplaced in the source sheet (title in the author cell, source
  in the date cell); they are loaded verbatim and a qc_issue says so.
- Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_msu_tabular.json (counts, skipped points with reasons, reconciliation, a re-read of every loaded point against the
CSV, the count_compilation check). Exit code 3 and a PROBLEMS list when a bundle was rejected, a reconciliation line is unbalanced, a re-read
differs or an input is missing.
Run order (HPC_PLAN.md): after hpc/soils_adapter.py, before hpc/jobs/scope_check.sbatch.
  python hpc/msu_tabular_adapter.py [--db PATH] [--summary PATH] [--sites CSV] [--refs CSV] [--limit N]
  sbatch -J psdb_msu_tabular hpc/jobs/fetch.sbatch hpc/msu_tabular_adapter.py
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import adapter_kit as K
from adapter_kit import PSDB, DATA, ids, validator

RAISED_BY = "rule:msu_tabular_adapter"
COMP = "msu_tabular"
SRC_DB = "src:msu:tabular-ground-ice-database"
SRC_PAPER = "src:icop:icop08-ch194-streletskaya-2003"
SITES_REL = "harvest_grey_ru/msu_tabular_sites.csv"
REFS_REL = "harvest_grey_ru/msu_tabular_references.csv"
CAPTURE_REL = "harvest_grey_ru/data/msu_tabular_db/cryolithology__pointscoord.htm_20051218143737.htm"
WB = "https://web.archive.org/web/{ts}/http://www.geogr.msu.ru/cryolithology/{page}"
URL_POINTS, URL_INDEX, URL_P140 = (WB.format(ts="20051218143737", page="PointsCoord.htm"), WB.format(ts="20051217072009", page="index.html"),
                                   WB.format(ts="20050528123527", page="Data/PointList/140.htm"))
ICOP_URL = "https://www.arlis.org/docs/vol1/ICOP/55700698/Pdf/Chapter_194.pdf"
CHUNK = 100                                   # points per bundle
AREA_RADIUS_M = 25_000.0                      # convention, see the module docstring
TABULAR_ICE_FORMS = ("FORM_TABULAR", "FORM_MASSIVE", "FORM_MASSIVE_IRREG")      # as dashboard/count_compilation.py
USED_CODES = {"licence": ("licensing_unknown", "publisher_copyright"), "sampling_feature_type": ("literature_site_record",),
              "material_type": ("MAT_ICE",), "ice_form": ("FORM_TABULAR", "FORM_MASSIVE"), "location_accuracy": ("rounded_coordinates",)}
COUNTRY = {"Alaska": "US", "Canadian North": "CA", "Canadian Arctic Archipelago": "CA", "Baffin Island, Canada": "CA",
           "Canadian Rocky Mountain Divide": "CA", "Greenland Isl.": "GL", "Svalbard": "SJ", "Franz Josef Land": "RU", "Novaya Zemlya": "RU",
           "Kolskii peninsula": "RU", "European North": "RU", "West Siberia": "RU", "West Siberia, Yamal-Gydan province": "RU",
           "West Siberia,Yenisei North": "RU", "East Siberia": "RU", "Chyukotka": "RU", "Kamchatka": "RU"}
# coarse boxes (lat_min, lat_max, lon_min, lon_max; lon_min > lon_max = the box crosses 180) used only to FLAG a coordinate, never to change it
BOX = {"Alaska": (51, 72, -170, -129), "Canadian North": (41, 84, -142, -52), "Canadian Arctic Archipelago": (66, 84, -125, -60),
       "Baffin Island, Canada": (60, 74, -80, -60), "Canadian Rocky Mountain Divide": (41, 84, -142, -52), "Greenland Isl.": (59, 84, -74, -11),
       "Svalbard": (76, 81, 9, 35), "Franz Josef Land": (79, 82, 44, 66), "Novaya Zemlya": (70, 77.5, 51, 69), "Kolskii peninsula": (66, 70, 28, 42),
       "European North": (62, 71, 44, 68), "West Siberia": (62, 74, 60, 90), "West Siberia, Yamal-Gydan province": (62, 74, 60, 90),
       "West Siberia,Yenisei North": (62, 74, 60, 90), "East Siberia": (60, 78, 78, 165), "Chyukotka": (62, 72, 160, -165),
       "Kamchatka": (50, 62, 155, 165), "Scandinavia": (55, 72, 4, 32)}
COORD = re.compile(r"(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)?\s*(?:\*\s*(\d+(?:\.\d+)?))?\s*([NS])\s*/?\s*"
                   r"(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)?\s*(?:\*\s*(\d+(?:\.\d+)?))?\s*([EW])", re.I)
AREA = re.compile(r"\b(?:basin|region|peninsula|province|lowland|plain|interfluve|mountains?|ridge|massif|coast|seacoast|bay|system|deposits?)\b", re.I)
FORM_RULES = ((re.compile(r"\btabular\b|\bmassive\s+ice\s+beds?\b", re.I), "FORM_TABULAR", "tabular / massive ice bed"),
              (re.compile(r"\bmassive\s+(?:ground\s+)?ice\b|\bmassive\s+ground\s+ice\b", re.I), "FORM_MASSIVE", "massive ice, shape not stated"))
DB_SUBJECT_PHRASE = "tabular ground ice (TGI)"


# ----------------------------------------------------------------------------------------------------- coordinates
def step_minutes(min_s, sec_s):
    """Rounding step (arc-minutes) implied by the digits printed for one coordinate (see the module docstring)."""
    if sec_s is not None:
        return (1.0 / 60.0) * 10 ** (-(len(sec_s.split(".")[1]) if "." in sec_s else 0))
    if min_s is None:
        return 60.0
    if "." in min_s:
        return 10 ** (-len(min_s.split(".")[1]))
    m = int(min_s)
    if m == 0:
        return 60.0
    if m == 30:
        return 30.0
    return 15.0 if m % 15 == 0 else 10.0 if m % 10 == 0 else 5.0 if m % 5 == 0 else 1.0


# authors' decision 2026-10-13: point 169 prints '69*00/84*00E' with no hemisphere letter on the latitude; read it as N
PI_LAT_HEMISPHERE = {169: "N"}


def parse_printed(s):
    """'69*48 N / 155*30 W' -> dict(lat, lon, lat_text, lon_text, step_lat, step_lon) or None."""
    t = (s or "").replace(",", ".")
    m = COORD.search(t)
    if not m:
        return None

    def dd(d, mi, se, hem):
        v = float(d) + (float(mi) / 60 if mi else 0) + (float(se) / 3600 if se else 0)
        return -v if hem.upper() in "SW" else v

    lat, lon = dd(m.group(1), m.group(2), m.group(3), m.group(4)), dd(m.group(5), m.group(6), m.group(7), m.group(8))
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return {"lat": round(lat, 6), "lon": round(lon, 6), "lat_text": t[:m.end(4)].strip(), "lon_text": t[m.end(4):].lstrip(" /").strip(),
            "step_lat": step_minutes(m.group(2), m.group(3)), "step_lon": step_minutes(m.group(6), m.group(7))}


def print_radius_m(p):
    hlat, hlon = p["step_lat"] / 2 / 60, p["step_lon"] / 2 / 60
    return math.hypot(hlat * 111320.0, hlon * 111320.0 * math.cos(math.radians(p["lat"])))


def in_box(region, lat, lon):
    b = BOX.get(region)
    if not b:
        return True
    la0, la1, lo0, lo1 = b
    ok_lon = (lo0 <= lon <= lo1) if lo0 <= lo1 else (lon >= lo0 or lon <= lo1)
    return la0 <= lat <= la1 and ok_lon


def last_segment(location):
    return [x.strip() for x in (location or "").split(",") if x.strip()][-1:] or [""]


def ice_form_of(description):
    """(code, phrase as found, basis) from the point's own description; the database subject when it says nothing."""
    for rx, code, what in FORM_RULES:
        m = rx.search(description or "")
        if m:
            return code, m.group(0), "stated_in_point_description"
    return "FORM_TABULAR", DB_SUBJECT_PHRASE, "database_subject"


# ------------------------------------------------------------------------------------------------------ the loader
def find_input(rel):
    for base in (PSDB, DATA, DATA / "data"):
        if (base / rel).exists():
            return base / rel
    raise FileNotFoundError(f"input not found under $PSDB, $DATA or $DATA/data: {rel}")


def ref_text(r):
    """One reference as printed: the cells in the order Author | Date | Title | Source | Press | Pages (verbatim)."""
    cells = " | ".join((r.get(k) or "").strip() for k in ("Author", "Date of publication", "Title", "Source", "Press", "Pages"))
    return f"{cells} [MSU database reference {r.get('Referens number', '')}, point {r.get('Point', '')}]"


def build(rn, sites, refs, C, a):
    """Sources, then the points. Returns (db source id, skipped list)."""
    cap = None
    try:
        cap = find_input(CAPTURE_REL)
    except FileNotFoundError:
        C.notes.append(f"capture file {CAPTURE_REL} not found: source.local_copy_md5 left empty")
    paper = K.add_source(
        rn, f"{COMP}_paper", SRC_PAPER, citation=("Streletskaya, I.D., Ukraintseva, N.G. & Drozdov, I.D. (2003): A digital database on tabular ground ice in the Arctic. "
                                                 "Lomonosov Moscow State University, Faculty of Geography. In: 8th International Conference on Permafrost (ICOP), "
                                                 "Zurich 2003, proceedings, p. 1107 ff. Chapter text read from the ICOP harvest of this project (source file "
                                                 f"{ICOP_URL}). UNVERIFIED: editors, publisher and last page (not shown in the harvested chapter text)."),
        year=2003, licence="publisher_copyright", licence_note="chapter of the conference proceedings; only bibliographic facts and the description of the database are used",
        note="The paper describes the MSU database: 'more than 164 study sites in the Arctic coastal zone, among those more than 134 in Russia'; 'tabular ground ice with a "
             "thickness of 1-50 m'; each point lists the references 'having more or less the same geographical coordinates'.",
        handle=ICOP_URL, source_type="book_chapter", shape_note="(ICOP 2003 paper)", raised_by=RAISED_BY)
    if not paper:
        raise RuntimeError("source bundle of the ICOP paper rejected")
    cites = [(ref_text(r), f"archived reference sheet of point {r.get('Point')} ({URL_P140}); the cells are verbatim"
              + (f"; check flag of the parser: {r['check']}" if r.get("check") else ""), None) for r in refs]
    src = K.add_source(
        rn, COMP, SRC_DB, citation=("Streletskaya, I.D., Ukraintseva, N.G. & Drozdov, I.D. (2001): Late Pleistocene history reconstruction based on the massive ground ice origin "
                                    "in the Arctic coastal zone - massive (tabular) ground ice database [web database in HTML; INTAS grant 97-0484]. Faculty of Geography, "
                                    "Lomonosov Moscow State University, Moscow (page footer: 'MGU, Moscow, 2001'). Live site www.geogr.msu.ru/cryolithology (HTTP 404 "
                                    f"in 2026); read from the Internet Archive: point list {URL_POINTS}; description {URL_INDEX}; reference sheet of point 140 {URL_P140}. "
                                    "Described in: Streletskaya, Ukraintseva & Drozdov (2003), ICOP 8, Zurich (see the source of that paper)."),
        year=2001, licence="licensing_unknown", licence_note="no licence or terms on the archived pages; coordinates, place names and reference lists are facts as printed",
        local_path=cap, note=("Index map = Encarta Interactive World Atlas 2001 with 12 regions; 164 points listed in PointsCoord.htm; per point a reference sheet (references, key "
                              "words, abstracts, scanned tables and figures). Archived: the point list and the sheet of point 140 only (5 references); the other 163 sheets "
                              "(Data\\PointList\\N.htm) answer 404 in the Wayback. Parsed by hpc/parse_msu_tabular.py into harvest_grey_ru/msu_tabular_sites.csv and "
                              "msu_tabular_references.csv."),
        handle=URL_POINTS, source_type="database", citations=cites, shape_note="(MSU tabular ground ice database)", is_compilation=1,
        supplement_to=paper, raised_by=RAISED_BY, retrieved_on=time.strftime("%Y-%m-%d", time.gmtime(cap.stat().st_mtime)) if cap else None)
    if not src:
        raise RuntimeError("source bundle of the MSU database rejected")
    C.extra["source_id"], C.extra["paper_source_id"] = src, paper
    refs_by_point = {}
    for r in refs:
        refs_by_point.setdefault(int(r["Point"]), []).append(r)
    skipped, done, b = [], 0, None
    notes = [f"built by hpc/msu_tabular_adapter.py from {SITES_REL}",
             "one site + literature_site_record + aggregate (no values) per point with usable coordinates; the aggregate carries the ice form so that "
             "dashboard/count_compilation.py counts the site in tabular_ice_sites",
             "coordinates as printed; radius from the rounding step the printed minutes imply (00 -> 1 deg, 30 -> 30', multiples of 15/10/5 -> that step, else 1'), "
             f"at least {AREA_RADIUS_M / 1000:.0f} km when the most specific part of the location text names an area; both are conventions for the PI to confirm",
             "ice form from the point's own description where it says tabular / massive ice, otherwise the database's own subject 'tabular ground ice'; genesis not coded"]
    for i, row in enumerate(sites[:a.limit] if a.limit else sites, start=1):
        C.read["points"] += 1
        n = int(row["point"])
        p = parse_printed(row["coordinates_as_given"]) if row["coord_parse"] == "ok" else None
        pi_hem = None
        if p is None and n in PI_LAT_HEMISPHERE:
            fixed = re.sub(r"^(\s*\d+\s*\*\s*\d+(?:\s*\*\s*\d+)?)\s*/", rf"\1 {PI_LAT_HEMISPHERE[n]} /", row["coordinates_as_given"])
            p = parse_printed(fixed)
            pi_hem = PI_LAT_HEMISPHERE[n] if p else None
        if p is None:
            why = ("no coordinates printed (blank)" if not row["coordinates_as_given"].strip() else
                   "coordinates not given ('?')" if row["coordinates_as_given"].strip() == "?" else
                   f"printed coordinate cannot be read as degrees*minutes with hemisphere letters: '{row['coordinates_as_given']}'")
            skipped.append({"point": n, "region": row["region"], "location": row["location"], "coordinates_as_given": row["coordinates_as_given"], "why": why})
            continue
        csv_lat, csv_lon = K.fnum(row["lat"]), K.fnum(row["lon"])
        if pi_hem is None and (csv_lat is None or csv_lon is None or abs(csv_lat - p["lat"]) > 6e-5 or abs(csv_lon - p["lon"]) > 6e-5):
            raise RuntimeError(f"point {n}: decimal degrees recomputed from '{row['coordinates_as_given']}' ({p['lat']}, {p['lon']}) differ from the CSV ({row['lat']}, {row['lon']})")
        if b is None:
            b = K.Bundle(f"{COMP}_points_{done // CHUNK:03d}", "MSU tabular ground ice database points", "literature_site_compilation", notes, RAISED_BY)
        region = re.sub(r"\s+", " ", row["region"]).strip()
        loc = row["location"].strip()
        name = loc or f"{region} (MSU point {n})"
        r_print = print_radius_m(p)
        area = bool(AREA.search(last_segment(loc)[0])) if loc else False
        unc = round(max(r_print, AREA_RADIUS_M if area else 0.0), 1)
        basis = "class_default_convention" if (area and AREA_RADIUS_M > r_print) else "inferred_from_decimal_precision"
        country = "FI" if (region == "Scandinavia" and loc.lower() == "finland") else COUNTRY.get(region)
        pr = refs_by_point.get(n, [])
        desc = " ".join([loc, row.get("references_archived", ""), row.get("key_words", "")])
        form, phrase, form_basis = ice_form_of(desc)
        site_id, sf_id = ids.stable("site", COMP, n), ids.stable("sf", COMP, n)
        agg = ids.stable("agg", sf_id, COMP, "point")
        loc_key = f"{Path(SITES_REL).name}: row point={n} #{i}"
        pnote = (f"MSU tabular ground ice database, point {n}; region as printed '{row['region']}'; coordinates as printed '{row['coordinates_as_given']}' "
                 f"(degrees*minutes, datum not stated); rounding step {p['step_lat']:g}' lat / {p['step_lon']:g}' lon -> {r_print:.0f} m; "
                 + (f"location text names an area ('{last_segment(loc)[0]}'): radius at least {AREA_RADIUS_M / 1000:.0f} km (convention)" if area else
                    "location text names no area: radius from the printed digits only")
                 + ("; country_code derived from the region label" if country else "")
                 + (f"; the latitude has no hemisphere letter in the source, read as {pi_hem} on the PI's decision of 2026-10-13"
                    if pi_hem else ""))
        K.add_site_sf(b, site_id=site_id, sf_id=sf_id, name=name, lat=p["lat"], lon=p["lon"], acc="rounded_coordinates", unc=unc, basis=basis,
                      coords=row["coordinates_as_given"].strip(), crs="degrees*minutes N/S, E/W as printed on PointsCoord.htm (datum not stated)",
                      sf_type="literature_site_record", label=f"point {n}" + (f": {loc}" if loc else ""), region=region or None, country=country,
                      alt_names=f"MSU point {n}", site_note=pnote, known_lit=1, note=f"MSU tabular ground ice database point {n} (literature site record, no samples)")
        agg_note = (f"Site-level literature record of the MSU tabular ground ice database, point {n}: the database lists the references that deal with ground ice at about "
                    f"these coordinates. No values, thickness, ice content or sample count are given on the archived point list. "
                    + (f"{len(pr)} reference sheet rows archived for this point (cited by the source). " if pr else
                       f"The reference sheet {row['sheet_url_in_db']} of this point is not in the Wayback (404): its references, abstracts, tables and figures are lost. ")
                    + (f"Ice form {form}: stated in the point's own description ('{phrase}'). " if form_basis == "stated_in_point_description" else
                       f"Ice form {form}: the database's own subject for every point ('{DB_SUBJECT_PHRASE}', Streletskaya et al. 2003), not stated per point. ")
                    + "Genesis not coded." + (f" Key words as printed: {row['key_words']}" if row.get("key_words") else ""))
        b.add("aggregate", {"aggregate_id": agg, "site_id": site_id, "sf_id": sf_id, "population_as_given": f"{phrase} at {loc or region} (MSU database point {n})"[:300],
                            "material_type_code": "MAT_ICE", "ice_form_code": form, "ice_type_as_given": phrase, "n_as_given": None,
                            "member_link_status": "no_members_in_db", "reproduced": "not_attempted", "source_id": src, "source_locator": loc_key, "note": agg_note})
        extra = {k: v for k, v in row.items() if v not in ("", None)}
        for kind, eid in (("site", site_id), ("sampling_feature", sf_id), ("aggregate", agg)):
            K.add_occurrence(b, src, kind, eid, loc_key, label=loc or name, lat=p["lat_text"], lon=p["lon_text"], extra=extra,
                             note=f"MSU tabular ground ice database point {n}")
        if not in_box(region, p["lat"], p["lon"]):
            b.qc("site", site_id, "coordinate_vs_region", f"point {n}: coordinates {p['lat']}, {p['lon']} lie outside the coarse extent of the region '{region}'; kept as printed")
            C.flags["coordinate_vs_region"] += 1
        for r in pr:
            if r.get("check"):
                b.qc("aggregate", agg, "source_cell_misalignment",
                     f"reference {r.get('Referens number')} of point {n}: {r['check']}; Author cell = '{(r.get('Author') or '')[:120]}', Date cell = '{(r.get('Date of publication') or '')[:120]}'; kept verbatim",
                     severity="info")
                C.flags["source_cell_misalignment"] += 1
        C.counts["points_loaded"] += 1
        C.counts[f"ice_form_{form}"] += 1
        C.counts[f"form_basis_{form_basis}"] += 1
        C.counts[f"uncertainty_basis_{basis}"] += 1
        C.counts["area_location"] += int(area)
        C.counts[f"country_{country or 'none'}"] += 1
        C.extra.setdefault("radius_m", []).append(unc)
        done += 1
        if done % CHUNK == 0:
            rn.load(COMP, b.d["bundle_id"], b)
            b = None
    if b is not None:
        rn.load(COMP, b.d["bundle_id"], b)
    return src, skipped


def verify(rn, src, sites, a):
    """Independent re-read of every loaded point: CSV (csv module) against the database."""
    q = lambda s, *p: rn.con.execute(s, p).fetchone()
    res = {"checked": 0, "passed": 0, "failed": []}
    for row in (sites[:a.limit] if a.limit else sites):
        if row["coord_parse"] != "ok" or parse_printed(row["coordinates_as_given"]) is None:
            continue
        n = int(row["point"])
        res["checked"] += 1
        site = q("SELECT coords_as_given, lat, lon, known_only_from_literature, region FROM site WHERE site_id=?", ids.stable("site", COMP, n))
        sf = q("SELECT sf_type_code, label_as_given FROM sampling_feature WHERE sf_id=?", ids.stable("sf", COMP, n))
        ag = q("SELECT ice_form_code, source_id, material_type_code FROM aggregate WHERE aggregate_id=?", ids.stable("agg", ids.stable("sf", COMP, n), COMP, "point"))
        ok = (site and sf and ag and site[0] == row["coordinates_as_given"].strip() and abs(site[1] - float(row["lat"])) <= 6e-5 and abs(site[2] - float(row["lon"])) <= 6e-5
              and site[3] == 1 and sf[0] == "literature_site_record" and sf[1].startswith(f"point {n}") and ag[0] in TABULAR_ICE_FORMS and ag[1] == src and ag[2] == "MAT_ICE")
        if ok:
            res["passed"] += 1
        else:
            res["failed"].append({"point": n, "db": [site, sf, ag]})
    return res


def tabular_sites(con, sid=None):
    """The tabular_ice_sites query of dashboard/count_compilation.py (all_counts), optionally restricted to one source."""
    ph = ",".join("?" * len(TABULAR_ICE_FORMS))
    extra_s, extra_a = ("AND s.sample_id IN (SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id=?)", "AND a.source_id = ?") if sid else ("", "")
    args = list(TABULAR_ICE_FORMS) + ([sid] if sid else []) + list(TABULAR_ICE_FORMS) + ([sid] if sid else [])
    return con.execute(f"""SELECT COUNT(DISTINCT site_id) FROM (
                  SELECT f.site_id FROM sample s JOIN sampling_feature f ON f.sf_id = s.sf_id WHERE s.ice_form_code IN ({ph}) {extra_s}
                  UNION
                  SELECT COALESCE(a.site_id, f.site_id) FROM aggregate a LEFT JOIN sampling_feature f ON f.sf_id = a.sf_id
                  WHERE a.ice_form_code IN ({ph}) {extra_a}) WHERE site_id IS NOT NULL""", args).fetchone()[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(K.DB))
    ap.add_argument("--summary", default=str(K.OUT / "summary_msu_tabular.json"))
    ap.add_argument("--sites", default="")
    ap.add_argument("--refs", default="")
    ap.add_argument("--limit", type=int, default=0, help="first N points (smoke tests only)")
    a = ap.parse_args()
    t0 = time.time()
    problems, failed = [], {}
    sites_p = Path(a.sites) if a.sites else find_input(SITES_REL)
    refs_p = Path(a.refs) if a.refs else find_input(REFS_REL)
    with open(sites_p, newline="", encoding="utf-8") as f:
        sites = list(csv.DictReader(f))
    with open(refs_p, newline="", encoding="utf-8") as f:
        refs = list(csv.DictReader(f))
    Path(a.summary).parent.mkdir(parents=True, exist_ok=True)
    con, vocab, known, existed, refreshed = K.open_db(a.db, USED_CODES)
    before = K.db_counts(con)
    tab_before = tabular_sites(con)
    rn = K.Runner(con, known, vocab, DATA / "bundles" / COMP)
    C = rn.ctx(COMP)
    src, skipped = None, []
    try:
        src, skipped = build(rn, sites, refs, C, a)
    except Exception as e:                                          # noqa: BLE001  (a changed input: report, exit 3)
        import traceback
        failed[COMP] = f"{type(e).__name__}: {e}"[:600]
        print(traceback.format_exc()[-1500:], flush=True)
    for s in skipped:
        C.skip("point without usable coordinates", 1, s["why"])
    C.extra["skipped_points"] = skipped
    radii = C.extra.pop("radius_m", [])
    if radii:
        C.extra["location_uncertainty_m"] = {"min": min(radii), "median": statistics.median(radii), "max": max(radii)}
    K.loader.finalize(con)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    st = rn.stats[COMP]
    summary = {"run": {"database": a.db, "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": a.limit, "seconds": round(time.time() - t0),
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"), "build_failed": failed,
                       "inputs": {"sites": str(sites_p), "references": str(refs_p)},
                       "conventions_for_pi_sign_off": {
                           "coordinate_rounding_ladder": "printed minutes 00 -> 60', 30 -> 30', other multiples of 15 / 10 / 5 -> that step, else 1' (half diagonal of the cell)",
                           "area_location_floor_m": AREA_RADIUS_M,
                           "area_words": AREA.pattern, "default_ice_form": "FORM_TABULAR (the database's own subject), FORM_MASSIVE where the point's description says massive ice",
                           "licence": "licensing_unknown (nothing stated on the archived pages)", "country_code": "derived from the region label"}},
               "db_counts_before": before, "db_counts_after": K.db_counts(con)}
    sid = src or (con.execute("SELECT source_id FROM source WHERE source_id=?", (SRC_DB,)).fetchone() or [None])[0]
    summary["source"] = K.source_stats(rn, COMP, C, sid, failed)
    if sid:
        n_points = C.read["points"] if not a.limit else min(a.limit, len(sites))
        n_refs = len(refs)
        pairs = {"points": K.bal(n_points, q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid), len(skipped)),
                 "aggregates": K.bal(n_points, q("SELECT COUNT(*) FROM aggregate WHERE source_id=?", sid), len(skipped)),
                 "references_of_point_140": K.bal(n_refs, q("SELECT COUNT(*) FROM source_citation WHERE citing_source_id=?", sid), 0)}
        summary["source"]["reconciliation"] = pairs
        summary["source"]["counts_from_database"] = K.per_source_counts(con, sid)
        summary["source"]["reread_against_the_csv"] = ver = verify(rn, sid, sites, a)
        summary["count_compilation_check"] = {
            "query": "tabular_ice_sites of dashboard/count_compilation.py (all_counts), reproduced here",
            "tabular_ice_sites_whole_database_before": tab_before, "tabular_ice_sites_whole_database_after": tabular_sites(con),
            "tabular_ice_sites_from_this_source": tabular_sites(con, sid),
            "sites_of_this_source": q("SELECT COUNT(DISTINCT site_id) FROM aggregate WHERE source_id=?", sid),
            "note": "counted through aggregate.ice_form_code; the scoped block of counts.json also needs scope_sources.csv to class this source as permafrost_or_active_layer"}
        unbalanced = [k for k, v in pairs.items() if not v["balanced"] and not a.limit]
        if unbalanced:
            problems.append(f"unbalanced reconciliation items: {unbalanced}")
        if ver["failed"]:
            problems.append(f"{len(ver['failed'])} points differ between the CSV and the database (first: {ver['failed'][:2]})")
    if failed:
        problems.append(f"build failed: {failed}")
    if st["bundles_rejected"]:
        problems.append(f"{st['bundles_rejected']} bundles rejected: {st['rejected']}")
    con.close()
    print(json.dumps({"db_counts_after": summary["db_counts_after"], "loaded": dict(st["loaded"]), "skipped_points": len(skipped), "failed": failed,
                      "reconciliation": summary["source"].get("reconciliation"), "reread": {k: summary["source"].get("reread_against_the_csv", {}).get(k) for k in ("checked", "passed")},
                      "count_compilation_check": summary.get("count_compilation_check")}, indent=1, default=str))
    K.finish(a.summary, summary, problems)


if __name__ == "__main__":
    main()
