#!/usr/bin/env python3
"""Generic adapters for datasets that repository discovery found (hpc/discover_repos.py): MEGA14C, wiDB, and the ESS-DIVE reporting format.
Loads into the EXISTING database $PSDB/db/psdb.gpkg (append only, idempotent), reading the files that `discover_repos.py download` (or
hpc/ingest_retrieved.py, for files a person fetched) put under $DATA/raw/discovery/<repo>/<id>/. One sub-adapter per FORMAT:

  mega14c   Figshare workbook MEGA14C_Dataset_figshare.xlsx (sheet MEGA14C_raw; Herrando-Perez et al.), 11,715 radiocarbon dates on Holarctic
            mammal collagen. Rows inside the Northern Hemisphere permafrost region -> site + grab_locality + SAMPLE (bone, tooth ... = MAT_REMAINS) with
            radiocarbon_age (years BP, 1 SD error as the uncertainty, laboratory code, the chemical PRETREATMENT as the method), d13C, d15N and the taxon.
            Region rule (--mega-region): obu = Obu et al. (2019) permafrost zones (isolated patches or more, read from the class image
            dashboard/atlas/obu_zones.png, 10 km pixels, a 3 x 3 pixel tolerance), lat55 = north of 55 N, all = no cut.
  widb      wiDB water-isotope tables (data.csv layout; the derived wiDB_project_<id>_permafrost_samples.csv of the download stage): d2H and d18O of
            water samples, sample type -> material, project -> source (citation, DOI/URL), laboratory -> organization.
  essdive   ESS-DIVE packages: data CSV + <name>_dd.csv data dictionary (units, definitions, missing-value codes) + <name>_flmd.csv file-level metadata
            (header rows, orientation, coordinates); also the 'Water-Soil-Sediment Chem' layout with #Header_Rows and a separate sample-metadata table.

Rules (also written into the bundles' curation notes), as in hpc/compilations_adapter.py and hpc/canada_adapter.py
- Values and units are kept as given (value_as_given, unit_as_given); the unit label is related to the vocabulary's canonical unit only by exact
  relabelling the source itself justifies (extra_units, the reason is written into measurement.normalisation); a conversion that needs an assumption is
  not applied (gidb.loader then flags unit_mismatch). A MASS BASIS IS NEVER ASSUMED: a water-content or density column whose definition does not state
  dry / wet is not mapped to a basis-specific variable; a C:N ratio is not mapped when its basis (mass / atomic) is not stated.
- Columns without a variable in nomenclature/vocab/slot_variable.csv, or whose unit / material cannot be checked, are NOT loaded as measurements: they stay
  verbatim in occurrence.extra_as_given and are listed in hpc/out/unmapped_discovery_columns.csv (the review list).
- Missing-value codes of a source are not loaded as values (MEGA14C 'NA'; wiDB -9999, and 9999 = embargoed; ESS-DIVE the codes of the dd / flmd).
- Suspected source problems are never corrected: a value the source itself flags (MEGA14C Caveat_Reliability) is loaded with qc_flag questionable and the
  source's words in qc_note; a wiDB row that the discovery filter selected only through a substring ('talik' in 'Amakuttalik') gets a qc_issue.
- Location uncertainty comes from the digits printed (degrees, minutes, seconds or decimals; trailing zeros of a fixed-width export are not information);
  nothing is geocoded: a record without coordinates is not loaded and is counted.
- Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_discovery_adapter.json (per sub-adapter and per source: rows read, loaded, skipped with reasons, reconciliation, spot checks
re-read from the files) and hpc/out/unmapped_discovery_columns.csv. Exit code 3 and a PROBLEMS list when a sub-adapter failed, a bundle was rejected, a
reconciliation line is unbalanced or a spot check differs from the file. A dataset the adapter cannot interpret is REPORTED (skipped), not a problem.
Run order (HPC_PLAN.md): after hpc/soils_adapter.py and hpc/msu_tabular_adapter.py, before hpc/jobs/scope_check.sbatch.
  python hpc/discovery_adapter.py [--only mega14c,widb,essdive] [--db PATH] [--raw DIR] [--summary PATH] [--limit N] [--mega-region obu|lat55|all]
  sbatch -J psdb_discovery_adapter hpc/jobs/fetch.sbatch hpc/discovery_adapter.py
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import random
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import adapter_kit as K
import discovery_lib as L
from adapter_kit import PSDB, DATA, ids, parse, validator

RAISED_BY = "rule:discovery_adapter"
RAW = DATA / "raw" / "discovery"
OUT = PSDB / "hpc" / "out"
CHUNK = 500                                         # samples per bundle
ZONES_PNG_REL = "dashboard/atlas/obu_zones.png"
USED_CODES = {
    "licence": ("CC-BY-4.0", "CC0-1.0", "licensing_unknown"),
    "sampling_feature_type": ("grab_locality", "core", "pit", "borehole"),
    "material_type": ("MAT_REMAINS", "MAT_SED", "MAT_ORG", "MAT_ICE", "MAT_CORE", "MAT_WATER_PORE", "MAT_WATER_REF"),
    "location_accuracy": ("rounded_coordinates", "precise_method_unstated"),
    "variable": ("radiocarbon_age", "d13c_toc", "d15n_bulk", "vertebrate_remain_taxon", "d2h_water", "d18o_water"),
    "method": ("radiocarbon_ams",),
}
MEGA_NA = {"", "NA"}
CAVEAT_FLAG = {"UNRELIABLE": "questionable", "CAUTION": "questionable", "DATED_FRACTION": "questionable", "UNCONFIRMED_PRETREATMENT": "questionable",
               "INFINITE": "questionable", "UNQUESTIONED": "unchecked"}
AGE_UNIT_RELABEL = {"years BP": ("yr_BP", 1.0, "relabel: MEGA14C README, column Date = non-calibrated 14C date in years BP")}
WIDB_RX = re.compile(r"permafrost|ground[\s-]?ice|ice[\s-]?wedge|wedge[\s-]?ice|massive[\s-]?ice|active[\s-]?layer|thermokarst|"
                     r"thaw[\s-]?(?:slump|pond|lake|front)|taliks?\b|pingo|palsa|frozen[\s-]?(?:ground|soil)|polygonal|yedoma", re.I)   # the discovery job's filter
WIDB_STRICT = re.compile(WIDB_RX.pattern.replace(r"taliks?\b", r"\btaliks?\b"), re.I)       # 'talik' inside Amakuttalik is not a permafrost word; 'pingo' inside D1Pingo is
WIDB_MATERIAL = {"Soil": ("MAT_WATER_PORE", "water sampled from soil; mapped to the pore-water code (the vocabulary has no active-layer / suprapermafrost water code)"),
                 "Lake_or_pond": ("MAT_WATER_REF", "surface water (lake or pond)"), "River_or_stream": ("MAT_WATER_REF", "surface water (river or stream)"),
                 "Spring": ("MAT_WATER_REF", "spring water"), "Ground": ("MAT_WATER_PORE", "groundwater")}
WIDB_UNIT = {"permil (VSMOW-SLAP scale)": ("permil_VSMOW", 1.0, "relabel: wiDB HeaderDescriptions.xlsx states 'calibrated on VSMOW-SLAP scale in permil'")}
LICENCES = (("creativecommons.org/licenses/by/4.0", "CC-BY-4.0"), ("cc by 4.0", "CC-BY-4.0"), ("cc-by-4.0", "CC-BY-4.0"),
            ("creativecommons.org/publicdomain/zero", "CC0-1.0"), ("cc0", "CC0-1.0"))


# ================================================================================================================
# dataset metadata (what the discovery stage knew about a record)
# ================================================================================================================
class Meta:
    def __init__(self, repo, did):
        self.repo, self.id = repo, did
        self.title = self.doi = self.url = self.licence = self.year = self.authors = self.abstract = self.retrieved = ""
        self.files = {}                           # file name -> manifest row



def _nl(text):
    """Bare carriage returns (old Mac line ends) break the csv module inside StringIO: normalise all line ends
    (2 ESS-DIVE packages failed with 'new-line character seen in unquoted field', 2026-10-13)."""
    return text.replace("\r\n", "\n").replace("\r", "\n")

def load_meta(cand_path, extras_path, manifest_path):
    metas = {}
    if Path(cand_path).exists():
        for r in L.read_csv(cand_path):
            m = metas.setdefault((L.slug(r["repo"]), L.slug(r["id"])), Meta(r["repo"], r["id"]))
            m.title, m.doi, m.url, m.licence, m.abstract = r.get("title", ""), r.get("doi", ""), r.get("url", ""), r.get("licence", ""), r.get("abstract", "")
    if Path(extras_path).exists():
        for line in open(extras_path, encoding="utf-8"):
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = metas.setdefault((L.slug(e["repo"]), L.slug(e["id"])), Meta(e["repo"], e["id"]))
            m.year, m.authors = str(e.get("year") or ""), str(e.get("authors") or "")
    if Path(manifest_path).exists():
        for r in L.read_csv(manifest_path):
            m = metas.setdefault((L.slug(r["repo"]), L.slug(r["dataset_id"])), Meta(r["repo"], r["dataset_id"]))
            m.files[r["file"]] = r
            m.licence = m.licence or r.get("licence", "")
            if r.get("retrieved_utc"):
                m.retrieved = max(m.retrieved, r["retrieved_utc"][:10])
    return metas


def licence_of(raw):
    low = (raw or "").lower()
    for key, code in LICENCES:
        if key in low:
            return code, None
    return "licensing_unknown", (f"licence text on the record: '{raw}'" if raw else "no licence stated on the record")


def meta_for(metas, repo, did):
    return metas.get((L.slug(repo), L.slug(did))) or Meta(repo, did)


# ================================================================================================================
# permafrost region: Obu et al. (2019) zones from the class image of the atlas
# ================================================================================================================
class ObuZones:
    """Classes 0 ocean/no data, 1 land without permafrost, 2 isolated patches, 3 sporadic, 4 discontinuous, 5 continuous, in EPSG:3995 (WGS 84 / Arctic
    Polar Stereographic, standard parallel 71 N, Polar Stereographic variant B; formulas of the EPSG guidance note 7-2, no pyproj needed)."""

    A, E2 = 6378137.0, 0.00669437999014

    def __init__(self, png, meta_json):
        from PIL import Image                                              # noqa: PLC0415  (Pillow: in the psdb env and the schema venv)
        im = Image.open(png)
        self.W, self.H = im.size
        self.px = im.load()
        m = json.loads(Path(meta_json).read_text(encoding="utf-8"))
        self.xmin, self.ymin, self.xmax, self.ymax = m["bounds"]
        self.e = math.sqrt(self.E2)
        phi_f = math.radians(71.0)
        self.m_f = math.cos(phi_f) / math.sqrt(1 - self.E2 * math.sin(phi_f) ** 2)
        self.t_f = self._t(phi_f)
        self.source = f"{png} (Obu et al. 2019, doi:10.1016/j.earscirev.2019.04.023)"

    def _t(self, phi):
        s = math.sin(phi)
        return math.tan(math.pi / 4 - phi / 2) / (((1 - self.e * s) / (1 + self.e * s)) ** (self.e / 2))

    def xy(self, lat, lon):
        rho = self.A * self.m_f * self._t(math.radians(lat)) / self.t_f
        lam = math.radians(lon)
        return rho * math.sin(lam), -rho * math.cos(lam)

    def pixel(self, lat, lon):
        x, y = self.xy(lat, lon)
        return int((x - self.xmin) / (self.xmax - self.xmin) * self.W), int((self.ymax - y) / (self.ymax - self.ymin) * self.H)

    def klass(self, lat, lon, tol=0):
        """Highest class within tol pixels (10 km per pixel); None outside the image."""
        c, r = self.pixel(lat, lon)
        best = None
        for dc in range(-tol, tol + 1):
            for dr in range(-tol, tol + 1):
                if 0 <= c + dc < self.W and 0 <= r + dr < self.H:
                    v = self.px[c + dc, r + dr]
                    best = v if best is None or v > best else best
        return best


def find_zones(arg):
    for p in ([Path(arg)] if arg else []) + [PSDB / ZONES_PNG_REL, DATA / ZONES_PNG_REL]:
        if p.exists() and p.with_suffix(".json").exists():
            return p
    return None


# ================================================================================================================
# coordinates from the digits printed
# ================================================================================================================
def n_decimals(s):
    """Decimals of a printed number, counted by gidb.parse.decimals_of (the shared helper; an exponent part is not a decimal)."""
    return parse.decimals_of(re.split("[eE]", str(s).strip())[0])


def strip_zeros(s):
    """'62.2591700000000' -> '62.25917' (trailing zeros of a fixed-width export carry no information); '62.0' -> '62'."""
    s = str(s).strip()
    return re.sub(r"\.?0+$", "", s) if "." in s else s


def cell_radius_m(step_lat_deg, step_lon_deg, lat):
    return math.hypot(step_lat_deg / 2 * 111320.0, step_lon_deg / 2 * 111320.0 * math.cos(math.radians(lat)))


def location_class(radius_m, floor=10.0):
    r = round(max(radius_m, floor), 1)
    return ("rounded_coordinates" if r > 100 else "precise_method_unstated"), r, "inferred_from_decimal_precision"


def dms_step_deg(d, m, s, na):
    """Rounding step in degrees from the raw degree / minute / second cells of one coordinate."""
    if s not in na:
        return (1 / 3600.0) * 10 ** (-n_decimals(s))
    if m not in na:
        return (1 / 60.0) * 10 ** (-n_decimals(m))
    return 10 ** (-n_decimals(d))


# ================================================================================================================
# run bookkeeping shared by the sub-adapters
# ================================================================================================================
class Run:
    def __init__(self, rn, args, metas):
        self.rn, self.a, self.metas = rn, args, metas
        self.datasets, self.unmapped, self.spots = [], [], []
        self.failed = {}
        self.cache = {}


def add_unmapped(run, dataset, file, column, unit, definition, why, n_values):
    run.unmapped.append({"dataset": dataset, "file": file, "column": column, "unit_as_given": unit or "", "definition": (definition or "")[:200], "why_not_loaded": why,
                         "n_values": n_values})


# ================================================================================================================
# 1. MEGA14C
# ================================================================================================================
def mega_table(path):
    """(header, rows) of the MEGA14C data sheet, or None when the file has no MEGA14C layout."""
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        sheets = K.read_xlsx(path.read_bytes())
        name = "MEGA14C_raw" if "MEGA14C_raw" in sheets else next((k for k, v in sheets.items() if v and {"Code", "Date", "Latitude"} <= set(v[0])), None)
        if name is None:
            return None
        rows = sheets[name]
        return rows[0], rows[1:]
    if path.suffix.lower() == ".csv":
        hdr, rows = K.read_csv_rows(path)
        return (hdr, rows) if {"Code", "Date", "Latitude", "Longitude"} <= set(hdr) else None
    return None


def run_mega14c(run, ds_dir):
    a, rn = run.a, run.rn
    metas = run.metas
    zones = None
    mode = a.mega_region
    zpath = find_zones(a.zones_png)
    if mode in ("obu", "obu_strict"):
        if zpath:
            zones = ObuZones(zpath, zpath.with_suffix(".json"))
        else:
            mode = "lat55"
    tab, f = None, None
    for cand in sorted(ds_dir.glob("*")):
        if cand.suffix.lower() in (".xlsx", ".csv"):
            tab = mega_table(cand)
            if tab:
                f = cand
                break
    meta = meta_for(metas, "MEGA14C", ds_dir.name)
    C = rn.ctx(f"mega14c:{ds_dir.name}")
    if not tab:
        run.datasets.append({"adapter": "mega14c", "dataset": ds_dir.name, "status": "skipped", "why": "no file with the MEGA14C layout (columns Code, Date, Latitude, Longitude)"})
        return
    header, rows = tab
    col = {h: i for i, h in enumerate(header) if h}
    cell = lambda r, h: (r[col[h]].strip() if h in col and col[h] < len(r) else "")
    nrec = "N_Record_v1" if "N_Record_v1" in col else ("N_Record" if "N_Record" in col else None)
    C.notes.append(f"region rule: {mode}" + (f" ({zones.source})" if zones and mode.startswith("obu") else "") +
                   ("; Obu zones image not found, rule lat55 used instead" if a.mega_region.startswith("obu") and mode == "lat55" else ""))
    sel, skipped = [], Counter()
    zone_hist, n55 = Counter(), 0
    for i, r in enumerate(rows[:a.limit] if a.limit else rows, start=2):
        C.read["rows"] += 1
        lat_s, lon_s = cell(r, "Latitude"), cell(r, "Longitude")
        lat, lon = K.fnum(lat_s), K.fnum(lon_s)
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            skipped["no usable coordinates (Latitude / Longitude NA)"] += 1
            continue
        n55 += lat >= 55
        z = zones.klass(lat, lon, 0) if zones else None
        zt = zones.klass(lat, lon, 1) if zones else None
        zone_hist[("outside image" if z is None else z, "tol:" + ("-" if zt is None else str(zt)))] += 1
        if mode == "obu":
            ok = zt is not None and zt >= 2
        elif mode == "obu_strict":
            ok = z is not None and z >= 2
        elif mode == "lat55":
            ok = lat >= 55
        else:
            ok = True
        if not ok:
            skipped[f"outside the permafrost region (rule {mode})"] += 1
            continue
        pv_date = parse.parse_value(cell(r, "Date"))
        if cell(r, "Date") in MEGA_NA or (pv_date["value_num"] is None and pv_date["value_low"] is None and pv_date["censoring"] == "none"):
            skipped["no 14C date (Date NA or not a number)"] += 1
            continue
        sel.append((i, r, lat, lon))
    C.counts["rows_in_region_with_a_date"] = len(sel)
    C.extra["selection"] = {"rule": mode, "rows_read": C.read["rows"], "rows_with_coordinates": C.read["rows"] - sum(v for k, v in skipped.items() if k.startswith("no usable")),
                            "rows_north_of_55N_any": n55, "rows_loaded": len(sel), "not_loaded": dict(skipped),
                            "obu_class_at_point_and_with_3x3_tolerance": {f"{k[0]} / {k[1]}": v for k, v in sorted(zone_hist.items(), key=lambda kv: -kv[1])[:30]} if zones else None}
    for why, n in skipped.items():
        C.skip("MEGA14C row", n, why)
    lic, lic_note = licence_of(meta.licence or "CC BY 4.0")
    refs = Counter()
    for _, r, _, _ in sel:
        pr, pa = cell(r, "Primary_Reference"), cell(r, "Primary_Access")
        if pr not in MEGA_NA:
            refs[(pr + (f" {pa}" if pa not in MEGA_NA else "")).strip()] += 1
    sid = f"src:figshare:{ds_dir.name}"
    src = K.add_source(
        rn, f"mega14c_{ds_dir.name}", sid, doi=meta.doi or None, year=int(meta.year) if meta.year.isdigit() else 2025, licence=lic, licence_note=lic_note,
        citation=("Herrando-Perez, S. (2025): MEGA14C: a database of radiocarbon dates from Holarctic mammal collagen purified with high-quality chemistry. figshare. "
                  f"https://doi.org/{meta.doi or '10.6084/m9.figshare.' + ds_dir.name} (workbook {f.name}). Research paper named in the README: Herrando-Perez, S., Mitchell, K.J., "
                  "Southon, J.R., Turney, C.S.M. & Stafford, T.W. Jr., Scientific Data (in review at the time of the README; the record's description gives "
                  "https://doi.org/10.1038/s41597-026-06562-3 for the published article, not opened: UNVERIFIED)."),
        local_path=f, note=(f"Every row = one fossil with one AMS 14C date (11,715 in the workbook). Loaded here: the {len(sel)} rows with coordinates and a date inside the "
                            f"permafrost region (rule {mode}); the others stay in the file. Columns: README_FOR_CITATION_FORMAT_AND_CONTENT_OF_DATASET.pdf of the record."),
        handle=meta.url or None, source_type="dataset", is_compilation=1, retrieved_on=meta.retrieved or None, raised_by=RAISED_BY,
        citations=[(ref, f"primary reference of {n} loaded MEGA14C rows (columns Primary_Reference, Primary_Access)", None) for ref, n in sorted(refs.items())],
        shape_note="(MEGA14C)")
    if not src:
        run.failed[f"mega14c:{ds_dir.name}"] = "source bundle rejected"
        return
    C.extra["source_id"] = src
    methods = {}
    b, nb = None, 0
    notes = ["built by hpc/discovery_adapter.py (MEGA14C)",
             "one sample per row (the dated fossil), site + grab_locality per distinct Site/Region/Country/coordinates; radiocarbon_age in years BP with the 1 SD error as the uncertainty, "
             "laboratory code as lab_sample_code, the chemical pretreatment as the method; d13C and d15N mapped to the closest vocabulary variables (see qc_note)",
             "coordinates are those compiled from the literature; precision from the digits of the raw degree / minute / second cells; the dataset does not say which were estimated from a place name",
             "Caveat_Reliability other than NA / UNQUESTIONED -> qc_flag questionable with the source's own words; CNratio is NOT mapped (the README calls it a mass ratio, collagen quality limits are atomic)"]
    done = 0
    for i, r, lat, lon in sel:
        n = cell(r, nrec) if nrec else str(i)
        code = cell(r, "Code")
        loc = f"{f.name}: row {nrec or 'row'}={n} #{i}"
        site_name = cell(r, "Site") if cell(r, "Site") not in MEGA_NA else (cell(r, "Region") if cell(r, "Region") not in MEGA_NA else f"MEGA14C locality {lat}, {lon}")
        key = (cell(r, "Site"), cell(r, "Region"), cell(r, "Country"), cell(r, "Latitude"), cell(r, "Longitude"))
        site_id, sf_id = ids.stable("site", "mega14c", *key), ids.stable("sf", "mega14c", *key)
        if b is None:
            b = K.Bundle(f"mega14c_{ds_dir.name}_{nb:04d}", "MEGA14C radiocarbon dates in the permafrost region", "radiocarbon_dates_on_mammal_remains", notes, RAISED_BY)
            nb += 1
        step_lat = dms_step_deg(cell(r, "Lat_D"), cell(r, "Lat_M"), cell(r, "Lat_S"), MEGA_NA)
        step_lon = dms_step_deg(cell(r, "Lon_D"), cell(r, "Lon_M"), cell(r, "Lon_S"), MEGA_NA)
        acc, unc, basis = location_class(cell_radius_m(step_lat, step_lon, lat))
        raw_lat = " ".join(x for x in (cell(r, "Lat_D"), cell(r, "Lat_M"), cell(r, "Lat_S"), cell(r, "North/South")) if x not in MEGA_NA)
        raw_lon = " ".join(x for x in (cell(r, "Lon_D"), cell(r, "Lon_M"), cell(r, "Lon_S"), cell(r, "East/West")) if x not in MEGA_NA)
        region = ", ".join(x for x in (cell(r, "Region"), cell(r, "Country")) if x not in MEGA_NA) or None
        if b.add("site", {"site_id": site_id, "name": site_name[:200], "alt_names": None, "country_code": None, "region": region, "lat": lat, "lon": lon,
                          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis,
                          "coords_as_given": f"{raw_lat} / {raw_lon}" if raw_lat and raw_lon else f"{cell(r, 'Latitude')} {cell(r, 'Longitude')}",
                          "crs_as_given": "degrees / minutes / seconds or decimal degrees as compiled from the literature (MEGA14C columns Lat_D..Lon_S, Latitude, Longitude); datum not stated",
                          "known_only_from_literature": 1,
                          "note": f"MEGA14C locality; Geolocation (broad area) as given: {cell(r, 'Geolocation')}; coordinates compiled from the literature"}):
            b.add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": "grab_locality", "label_as_given": site_name[:200], "lat": lat, "lon": lon,
                                       "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis,
                                       "coords_as_given": f"{raw_lat} / {raw_lon}" if raw_lat and raw_lon else f"{cell(r, 'Latitude')} {cell(r, 'Longitude')}",
                                       "note": "locality of one or more dated fossils (MEGA14C)"})
            site_loc = f"{f.name}: site {'|'.join(key)}"
            for kind, eid in (("site", site_id), ("sampling_feature", sf_id)):
                K.add_occurrence(b, src, kind, eid, site_loc, label=site_name[:200], lat=raw_lat or cell(r, "Latitude"), lon=raw_lon or cell(r, "Longitude"),
                                 extra={k: cell(r, k) for k in ("Site", "Region", "Country", "Geolocation") if cell(r, k) not in MEGA_NA})
        smp = ids.stable("smp", "mega14c", ds_dir.name, code)
        label = next((cell(r, k) for k in ("Collection_ID", "Sample_ID") if cell(r, k) not in MEGA_NA), code)
        mat = cell(r, "Material")
        b.add("sample", {"sample_id": smp, "label": label[:200], "sf_id": sf_id, "sample_kind": "field_sample", "material_type_code": "MAT_REMAINS",
                         "material_as_given": mat if mat not in MEGA_NA else None, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                         "note": f"MEGA14C record {n}; {cell(r, 'Genus_Species')}; find: {cell(r, 'Find')}"})
        extra = {h: v for h, v in zip(header, r) if h and v.strip() not in MEGA_NA and not h.endswith("_")}
        occ = K.add_occurrence(b, src, "sample", smp, loc, label=code, lat=raw_lat or cell(r, "Latitude"), lon=raw_lon or cell(r, "Longitude"), extra=extra)
        pre, psrc = cell(r, "Pretreatment"), cell(r, "Psource")
        mkey = (pre, psrc)
        if mkey not in methods:
            methods[mkey] = K.add_method(b, src, f"{pre}|{psrc}", pre if pre not in MEGA_NA else "AMS 14C date, pretreatment not reported (NA)", code="radiocarbon_ams",
                                         description=(f"AMS 14C date of mammal collagen; chemical purification of the fossil bone before dating as given in MEGA14C column 'Pretreatment': "
                                                      f"'{pre}'; source of that information (column 'Psource'): '{psrc}'"), scope="mega14c")
        else:
            K.add_method(b, src, f"{pre}|{psrc}", "x", scope="mega14c")           # same id: dropped by the bundle, keeps the reference valid in a new chunk
        cav = cell(r, "Caveat_Reliability")
        flag = CAVEAT_FLAG.get(cav, "unchecked")
        note = (f"MEGA14C caveat: {cav}; type: {cell(r, 'Caveat_Type')}; {cell(r, 'Caveat_Description')[:300]}" if cav not in MEGA_NA else None)
        err = cell(r, "Error")
        m = K.add_measurement(b, src, subj=("sample_id", smp), var="radiocarbon_age", given="Date", raw=cell(r, "Date"), unit="years BP", locator='column "Date"', loc=loc, occ=occ,
                              unc=K.fnum(err) if err not in MEGA_NA else None, unc_kind="sd_1sigma", method=methods[mkey], lab_sample_code=code if code not in MEGA_NA else None,
                              flag=flag, note=note, extra_units=AGE_UNIT_RELABEL)
        if m:
            rn.consider_spot("mega14c", (m["measurement_id"], str(f), "xlsx_or_csv", i, "Date", cell(r, "Date"), nrec, n))
        for h, var, why in (("δ13C", "d13c_toc", "d13C of the dated collagen (MEGA14C chemistry field); mapped to d13c_toc, the closest vocabulary variable (stable carbon isotope ratio of "
                                                  "organic carbon; the vocabulary has no collagen variable); the reference scale is not stated in the README"),
                            ("δ15N", "d15n_bulk", "d15N of the dated collagen (MEGA14C chemistry field); mapped to d15n_bulk, the closest vocabulary variable (nitrogen isotope ratio of total nitrogen)")):
            if cell(r, h) not in MEGA_NA:
                m = K.add_measurement(b, src, subj=("sample_id", smp), var=var, given=h, raw=cell(r, h), unit="‰", locator=f'column "{h}"', loc=loc, occ=occ, note=why,
                                      lab_sample_code=None)
                if m:
                    rn.consider_spot("mega14c", (m["measurement_id"], str(f), "xlsx_or_csv", i, h, cell(r, h), nrec, n))
        if cell(r, "Genus_Species") not in MEGA_NA:
            K.add_measurement(b, src, subj=("sample_id", smp), var="vertebrate_remain_taxon", given="Genus_Species", raw=cell(r, "Genus_Species"), unit=None,
                              locator='column "Genus_Species"', loc=loc, occ=occ)
        C.counts["samples"] += 1
        done += 1
        if done % CHUNK == 0:
            rn.load(f"mega14c:{ds_dir.name}", b.d["bundle_id"], b)
            b = None
    if b is not None:
        rn.load(f"mega14c:{ds_dir.name}", b.d["bundle_id"], b)
    C.kept_verbatim.update({h: C.read["rows"] for h in ("CNratio", "Replicates", "Collection_ID", "Genetics", "Secondary_Reference", "Class..Genus_Species (taxonomy)")})
    C.extra["not_mapped"] = {"CNratio": "README: 'carbon-to-nitrogen mass ratio'; the usual collagen quality limits are ATOMIC ratios: basis ambiguous, kept verbatim",
                             "d13C / d15N units": "the source gives no unit label: per mil is the README's formula; the reference standard is not named (unit_mismatch warning of the loader is expected for d13C)"}
    run.datasets.append({"adapter": "mega14c", "dataset": ds_dir.name, "file": str(f), "status": "loaded", "source_id": src, "rows_loaded": len(sel), "rule": mode})
    add_unmapped(run, f"MEGA14C/{ds_dir.name}", f.name, "CNratio", "", "carbon-to-nitrogen mass ratio (README); basis ambiguous", "mass basis stated but collagen C:N is conventionally atomic: not assumed", None)


# ================================================================================================================
# 2. wiDB
# ================================================================================================================
WIDB_COLS = {"Site_ID", "Latitude", "Longitude", "Sample_ID", "Type", "d2H", "d18O", "Project_ID"}


def widb_parent(run):
    """The collection source of wiDB (one row, created on first use). -> source id or None."""
    if "widb_parent" in run.cache:
        return run.cache["widb_parent"]
    rn = run.rn
    parent = K.add_source(rn, "widb_collection", "src:widb:database", citation="Water Isotopes Database (wiDB), https://wateriso.utah.edu/waterisotopes/ (University of Utah); "
                          "data retrieved through the public API download.php?minLat=25 by hpc/discover_repos.py", year=None, licence="licensing_unknown",
                          licence_note="wiDB data use policy: public data only; embargoed values are returned as 9999", handle="https://wateriso.utah.edu/waterisotopes/",
                          source_type="dataset_collection", is_compilation=1, note="global database of water stable isotopes (all sample types and regions); the projects loaded from it are separate sources that name this record as their parent "
                          "and state how their rows were selected", raised_by=RAISED_BY, shape_note="(wiDB collection)")
    run.cache["widb_parent"] = parent
    return parent


def run_widb(run, ds_dir):
    rn, a = run.rn, run.a
    parent = widb_parent(run)
    if not parent:
        raise RuntimeError("collection source of wiDB rejected")
    tables = []
    for f in sorted(ds_dir.glob("*.csv")):
        hdr, rows = K.read_csv_rows(f)
        if WIDB_COLS <= set(hdr):
            tables.append((ds_dir.name, f, hdr, rows))
    if not tables:
        run.datasets.append({"adapter": "widb", "dataset": ds_dir.name, "status": "skipped", "why": "no CSV with the wiDB data layout (Site_ID, Latitude, Longitude, Sample_ID, Type, d2H, d18O, Project_ID)"})
    for dsid, f, hdr, rows in tables:
        meta = meta_for(run.metas, "wiDB", dsid)
        col = {h: i for i, h in enumerate(hdr)}
        cell = lambda r, h: (r[col[h]].strip() if h in col and col[h] < len(r) else "")
        proj = {}
        pf = next((p for p in f.parent.glob("*project.csv")), None)
        if pf:
            ph, pr = K.read_csv_rows(pf)
            proj = {h: v for h, v in zip(ph, pr[0])} if pr else {}
        pid = cell(rows[0], "Project_ID") if rows else dsid
        comp = f"widb:{pid}"
        C = rn.ctx(comp)
        is_global = not f.name.endswith("_permafrost_samples.csv")
        sel = []
        for i, r in enumerate(rows[:run.a.limit] if run.a.limit else rows, start=2):
            C.read["rows"] += 1
            if cell(r, "Project_ID") != pid and not is_global:
                C.skip("row of another project", 1, "Project_ID differs from the file's project")
                continue
            if is_global:
                text = " ".join([cell(r, "Sample_Comments"), cell(r, "Site_Name"), cell(r, "Site_ID"), proj.get("Project_Name", "")])
                if not WIDB_RX.search(text):
                    continue                                              # the discovery job's selection, applied again to a raw wiDB table
            sel.append((i, r))
        if not sel:
            run.datasets.append({"adapter": "widb", "dataset": dsid, "file": str(f), "status": "skipped", "why": "no rows after the selection"})
            continue
        cit = re.sub(r"\s+", " ", proj.get("Citation") or "").strip()
        url = (proj.get("URL") or "").strip()
        doi_m = re.search(r"10\.\d{4,9}/[^\s\"<>]+", url)
        doi = doi_m.group(0).rstrip(".").lower() if doi_m else None
        ym = re.search(r"\((\d{4})\)|\b((?:19|20)\d\d)\b", cit)
        year = int(ym.group(1) or ym.group(2)) if ym else None
        sid = f"src:widb:{pid}"
        title = proj.get("Project_Name") or meta.title or f"wiDB project {pid}"
        # how the rows of this project came to be selected, worded from the rows themselves: scope_check reads the citation + note + local copy of a non-PANGAEA source as evidence, so
        # a project that was selected only through a fragment of a longer word (talik inside a place name) must not carry permafrost words in its source record
        strict_words, n_strict, n_substr = Counter(), 0, 0
        for _, r in sel:
            text = " ".join([cell(r, "Sample_Comments"), cell(r, "Site_Name"), cell(r, "Site_ID"), proj.get("Project_Name", "")])
            words = {m.group(0).lower() for m in WIDB_STRICT.finditer(text)}
            if words:
                strict_words.update(words)
                n_strict += 1
            elif WIDB_RX.search(text):
                n_substr += 1
        if strict_words:
            sel_note = (f"Rows loaded here were selected by the discovery job on keywords in Sample_Comments / Site_Name / Site_ID / project name; words found at word boundaries "
                        f"({n_strict} of {len(sel)} rows): " + ", ".join(f"'{w}' x{n}" for w, n in strict_words.most_common(6))
                        + (f"; {n_substr} rows matched only inside longer words (flag selection_by_substring)" if n_substr else "")
                        + (f"; {len(sel) - n_strict - n_substr} rows carry none of this adapter's keywords (selected by the job's own filter)" if len(sel) - n_strict - n_substr else "") + ".")
        else:
            sel_note = (f"All {len(sel)} rows were selected by the discovery job's keyword filter only through fragments of longer words (no match at a word boundary): the selection is weak "
                        "evidence for the scope of this project; see the selection_by_substring flags of the samples.")
        orgs = {}
        src = K.add_source(
            rn, comp, sid, doi=doi, year=year, licence="licensing_unknown",
            licence_note="wiDB data use policy: public data only; embargoed values are returned as 9999; the terms of the project's data owner apply (see the wiDB record)",
            citation=(f"{cit + ' ' if cit else ''}wiDB project {pid}: {title}. Water Isotopes Database (wiDB), https://wateriso.utah.edu/waterisotopes/ "
                      "(data retrieved through the public API; the file name is in the locator of every occurrence). " + sel_note),
            local_path=ds_dir, note="d2H and d18O of water samples, columns as in the wiDB download (HeaderDescriptions.xlsx: d2H / d18O 'calibrated on VSMOW-SLAP scale in permil'; "
                                    "9999 = proprietary, -9999 = no value). The contact name and e-mail of the project record are not stored.",
            handle=url or meta.url or "https://wateriso.utah.edu/waterisotopes/", source_type="dataset", parent=parent, retrieved_on=meta.retrieved or None, raised_by=RAISED_BY,
            citations=[(cit, "project citation as given in the wiDB project table (the original publication or dataset)", None)] if cit else [], shape_note="(wiDB project)")
        if not src:
            run.failed[comp] = "source bundle rejected"
            continue
        C.extra["source_id"] = src
        b, nb, done = None, 0, 0
        notes = ["built by hpc/discovery_adapter.py (wiDB)",
                 "one sample per row; sample Type -> material (Soil -> MAT_WATER_PORE with a note: no active-layer water code; lake / river / spring -> MAT_WATER_REF); depth only for Soil",
                 "d2H / d18O verbatim with the unit the wiDB header description states (per mil, VSMOW-SLAP scale); 9999 (embargoed) and -9999 (no value) are not loaded",
                 "Analytical_SD columns -> measurement.uncertainty (kind analytical_precision); laboratory (WI_Analysis_Source) -> organization / lab_org_id"]
        seen_labels = Counter()
        for i, r in sel:
            sample_label = cell(r, "Sample_ID") or f"row{i}"
            seen_labels[sample_label] += 1
            lat_s, lon_s = strip_zeros(cell(r, "Latitude")), strip_zeros(cell(r, "Longitude"))
            lat, lon = K.fnum(lat_s), K.fnum(lon_s)
            typ = cell(r, "Type")
            loc = f"{f.name}: row Sample_ID={sample_label} #{i}"
            if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                C.skip("wiDB row", 1, "no usable coordinates")
                continue
            if typ not in WIDB_MATERIAL:
                C.skip("wiDB row", 1, f"sample type '{typ}' has no material code in this adapter")
                continue
            if b is None:
                b = K.Bundle(f"widb_{pid}_{nb:04d}", f"wiDB project {pid}", "water_isotope_samples", notes, RAISED_BY)
                nb += 1
            mat, mat_note = WIDB_MATERIAL[typ]
            acc, unc, basis = location_class(cell_radius_m(10 ** -n_decimals(lat_s), 10 ** -n_decimals(lon_s), lat))
            site_name = cell(r, "Site_Name") or cell(r, "Site_ID")
            key = (pid, cell(r, "Site_ID"), lat_s, lon_s)
            site_id, sf_id = ids.stable("site", "widb", *key), ids.stable("sf", "widb", *key)
            coords = f"{cell(r, 'Latitude')} {cell(r, 'Longitude')}"
            if b.add("site", {"site_id": site_id, "name": site_name[:200], "alt_names": None, "country_code": None, "region": proj.get("Project_Name") or None, "lat": lat, "lon": lon,
                              "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords,
                              "crs_as_given": "decimal degrees (wiDB: South and West negative); datum not stated", "known_only_from_literature": 0,
                              "note": f"wiDB site {cell(r, 'Site_ID')}; precision from the decimals after removing the trailing zeros of the fixed-width export"}):
                b.add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": "grab_locality", "label_as_given": cell(r, "Site_ID")[:200], "lat": lat, "lon": lon,
                                           "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords,
                                           "note": "locality of water samples (wiDB)"})
                for kind, eid in (("site", site_id), ("sampling_feature", sf_id)):
                    K.add_occurrence(b, src, kind, eid, f"{f.name}: site {cell(r, 'Site_ID')}", label=cell(r, "Site_ID"), lat=cell(r, "Latitude"), lon=cell(r, "Longitude"),
                                     elev=cell(r, "Elevation") or None)
            smp = ids.stable("smp", "widb", pid, sample_label, seen_labels[sample_label] if seen_labels[sample_label] > 1 else "")
            date_raw = cell(r, "Collection_Date")
            b.add("sample", {"sample_id": smp, "label": sample_label[:200], "sf_id": sf_id, "sample_kind": "field_sample", "material_type_code": mat, "material_as_given": typ,
                             "collection_date": K.iso_date(date_raw), "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                             "note": f"wiDB Type '{typ}': {mat_note}" + (f"; Phase as given: {cell(r, 'Phase')}" if cell(r, "Phase") else "")})
            extra = {h: v for h, v in zip(hdr, r) if v.strip()}
            occ = K.add_occurrence(b, src, "sample", smp, loc, label=sample_label, lat=cell(r, "Latitude"), lon=cell(r, "Longitude"), elev=cell(r, "Elevation") or None,
                                   date=date_raw or None, extra=extra)
            comments = " ".join([cell(r, "Sample_Comments"), cell(r, "Site_Name"), cell(r, "Site_ID"), proj.get("Project_Name", "")])
            if WIDB_RX.search(comments) and not WIDB_STRICT.search(comments):
                b.qc("sample", smp, "selection_by_substring",
                     f"selected by the discovery filter only through a substring ({WIDB_RX.search(comments).group(0)!r} inside a longer word of '{comments.strip()[:120]}'): "
                     "probably not a permafrost sample; loaded as given", severity="warning")
                C.flags["selection_by_substring"] += 1
            if typ == "Soil" and cell(r, "Depth_meters") and (K.fnum(cell(r, "Depth_meters")) or 0) >= 0 and K.fnum(cell(r, "Depth_meters")) is not None:
                K.add_depth(b, src, sample_id=smp, value=K.fnum(cell(r, "Depth_meters")), unit="m", occ=occ,
                            note="wiDB column Depth_meters (header description: 'The depth of sampling, levels above ground entered as negative numbers'); read as depth below the soil surface for Type Soil")
            lab = cell(r, "WI_Analysis_Source")
            lab_org = None
            if lab:
                lab_org = ids.stable("org", "widb", lab)
                b.add("organization", {"org_id": lab_org, "name": lab[:200], "ror": None, "kind": "laboratory", "note": "wiDB column WI_Analysis_Source ('Lab that performed analysis')"})
            for h, var, sd_col in (("d2H", "d2h_water", "d2H_Analytical_SD"), ("d18O", "d18o_water", "d18O_Analytical_SD")):
                v = cell(r, h)
                if v == "" or K.fnum(v) == -9999:
                    C.counts[f"{h}_no_value"] += 1
                    continue
                if K.fnum(v) == 9999:
                    C.counts[f"{h}_embargoed"] += 1
                    continue
                sd = cell(r, sd_col)
                m = K.add_measurement(b, src, subj=("sample_id", smp), var=var, given=h, raw=v, unit="permil (VSMOW-SLAP scale)", locator=f'column "{h}"', loc=loc, occ=occ,
                                      unc=K.fnum(sd) if sd != "" and K.fnum(sd) not in (-9999, 9999) else None, unc_kind="analytical_precision", extra_units=WIDB_UNIT,
                                      note=f"unit as stated in the wiDB HeaderDescriptions.xlsx; uncertainty = {sd_col} ('Analytical standard deviation (from instrument)')" if sd != "" and K.fnum(sd) not in (-9999, 9999) else None)
                if m:
                    if lab_org:
                        m["lab_org_id"] = lab_org
                    rn.consider_spot("widb", (m["measurement_id"], str(f), "csv", i, h, v, "Sample_ID", sample_label))
            C.kept_verbatim.update({"D17O": 1})
            C.counts["samples"] += 1
            done += 1
            if done % CHUNK == 0:
                rn.load(comp, b.d["bundle_id"], b)
                b = None
        if b is not None:
            rn.load(comp, b.d["bundle_id"], b)
        add_unmapped(run, f"wiDB/{pid}", f.name, "D17O (+ D17O_Analytical_SD)", "", "triple oxygen isotope excess", "no variable in the vocabulary", sum(1 for _, r in sel if cell(r, "D17O")))
        run.datasets.append({"adapter": "widb", "dataset": dsid, "project": pid, "file": str(f), "status": "loaded", "source_id": src, "rows_selected": len(sel),
                             "global_table": is_global})


# ================================================================================================================
# 3. ESS-DIVE reporting format
# ================================================================================================================
ESS_NA = {"", "NA", "N/A", "NaN", "nan", "na", "n/a", "NULL", "null", "None", "-9999", "-999", "-99999"}
PLANT_WORDS = re.compile(r"\b(leaf|leaves|foliage|plant|plants|root|roots|stem|shoot|shoots|biomass|litter|canopy|species|vegetation|tree|trees|needle|flux|chamber)\b", re.I)
UNIT_PERCENT = re.compile(r"^(%|percent|pct|wt ?%|percent_by_mass|% ?by ?(?:mass|weight)|percent_dry_weight)$", re.I)
UNIT_PERMIL = re.compile(r"^(‰|permil|per ?mil|per_mil|ppt|parts per thousand)(?:\s*[(\[]?\s*(?:vs\.?\s*)?(vpdb|pdb|vsmow|smow|vsmow-slap|air)\s*[)\]]?)?$", re.I)
UNIT_G_CM3 = re.compile(r"^(g/cm3|g cm-3|g_cm-3|g/cm\^3|grams_per_cubic_centimeter|g cm\^-3|g/cc)$", re.I)
UNIT_DEGC = re.compile(r"^(°c|degc|celsius|degrees? ?c(elsius)?)$", re.I)
UNIT_UGG = re.compile(r"^(ug/g|µg/g|μg/g|ug g-1|ppm|mg/kg|mg kg-1|milligrams_per_kilogram|micrograms_per_gram)$", re.I)
UNIT_MGG = re.compile(r"^(mg/g|mg g-1|milligrams_per_gram)$", re.I)
UNIT_NGG = re.compile(r"^(ng/g|ng g-1|nanograms_per_gram|ug/kg|µg/kg)$", re.I)
# (name regex on the canonical header, definition regex or None, variable, unit regex or None, needs a stated unit, mass-basis words required)
# Rules are tried in order; the first whose conditions all hold wins. A basis-specific variable needs the basis in the NAME or DEFINITION.
ESS_RULES = (
    (r"^(toc|totalorganiccarbon|organiccarbon|corg|soc|socpercent|tocpercent)$", None, "total_organic_carbon", UNIT_PERCENT, True),
    (r"^(tn|totalnitrogen|ntotal|tnpercent)$", None, "total_nitrogen", UNIT_PERCENT, True),
    (r"^(tc|totalcarbon|ctotal|tcpercent)$", None, "total_carbon", UNIT_PERCENT, True),
    (r"^(loi|lossonignition)$", None, "loss_on_ignition", UNIT_PERCENT, True),
    (r"^(tic|totalinorganiccarbon)$", None, "total_inorganic_carbon", UNIT_PERCENT, True),
    (r"(d13c|delta13c|δ13c|^13c|c13)", r"organic|soc|toc|bulk|soil|sediment", "d13c_toc", UNIT_PERMIL, True),
    (r"(d15n|delta15n|δ15n|^15n)", r"soil|sediment|bulk|organic", "d15n_bulk", UNIT_PERMIL, True),
    (r"(d18o|delta18o|δ18o|^18o)", r"water|ice|pore|melt", "d18o_water", UNIT_PERMIL, True),
    (r"(d2h|dd$|deltad|δd|deuterium)", r"water|ice|pore|melt", "d2h_water", UNIT_PERMIL, True),
    (r"(drybulkdensity|bulkdensitydry|dbd)", None, "dry_bulk_density", UNIT_G_CM3, True),
    (r"(wetbulkdensity|bulkdensitywet|fieldbulkdensity)", None, "wet_bulk_density", UNIT_G_CM3, True),
    (r"(bulkdensity|^bd)", r"\bdry\b", "dry_bulk_density", UNIT_G_CM3, True),                 # the basis may sit in the definition ('Dry bulk density of the section')
    (r"(bulkdensity|^bd)", r"\bwet\b|in situ|field|moist", "wet_bulk_density", UNIT_G_CM3, True),
    (r"(bulkdensity|^bd)$", r"bulk density", "bulk_density_unspecified", UNIT_G_CM3, True),
    (r"(volumetricwatercontent|vwc|volumetricmoisture)", None, "water_content_volumetric", UNIT_PERCENT, True),
    (r"(gravimetricwatercontent|gwc|watercontentgravimetric)", r"\bdry\b|dry (?:mass|weight)", "water_content_gravimetric_dry", UNIT_PERCENT, True),
    (r"(gravimetricwatercontent|gwc|watercontentgravimetric)", r"\bwet\b|wet (?:mass|weight)", "water_content_gravimetric_wet", UNIT_PERCENT, True),
    (r"(icecontent|totalicecontent)", r"gravimetric|dry (?:mass|weight)", "ice_content_gravimetric", UNIT_PERCENT, True),
    (r"(icecontent|totalicecontent)", r"volum", "ice_content_volumetric", UNIT_PERCENT, True),
    (r"(hgtotal|totalmercury|thg)", None, "hg_total", UNIT_NGG, True),
    (r"^(sand|sandpercent|sandfraction)$", None, "sand_fraction", UNIT_PERCENT, True),
    (r"^(silt|siltpercent|siltfraction)$", None, "silt_fraction", UNIT_PERCENT, True),
    (r"^(clay|claypercent|clayfraction)$", None, "clay_fraction", UNIT_PERCENT, True),
    (r"(soiltemperatureatsampling|sampletemperature|temperatureatsampling)", None, "sample_temperature", UNIT_DEGC, True),
)
ESS_RULES = tuple((re.compile(n), re.compile(d, re.I) if d else None, v, u, need) for n, d, v, u, need in ESS_RULES)
ESS_UNIT_TO_CANON = ((UNIT_PERCENT, ("percent", "identity: percent = %")), (UNIT_PERMIL, ("permil", "identity: per mil")), (UNIT_G_CM3, ("g_per_cm3", "identity: same unit, other spelling")),
                     (UNIT_DEGC, ("degC", "identity: degrees Celsius")), (UNIT_UGG, ("ug_per_g", "identity: 1 mg/kg = 1 ug/g = 1 ppm (by mass)")),
                     (UNIT_MGG, ("mg_per_g", "identity: same unit, other spelling")), (UNIT_NGG, ("ng_per_g", "identity: 1 ug/kg = 1 ng/g")))
ESS_MATERIAL = ((re.compile(r"peat|histosol|organic soil|organic horizon|moss"), "MAT_ORG"), (re.compile(r"ground ice|ice wedge|massive ice|ice core|segregated ice"), "MAT_ICE"),
                (re.compile(r"frozen core|permafrost core|frozen soil|frozen sediment"), "MAT_CORE"),
                (re.compile(r"soil|sediment|mineral|silt|clay|sand|till|loess|substrate|regolith|core"), "MAT_SED"))
ID_RX = re.compile(r"^(sampleid|samplename|sample|sampleidentifier|corename|coreid|core|plotid|plot|specimenid|labid|labcode|id|sampleno|samplenumber)$")
LAT_RX = re.compile(r"^(lat|latitude|decimallatitude|latdd|latitudedd|latitudedeg|latitudedecimal)$")
LON_RX = re.compile(r"^(lon|long|longitude|decimallongitude|londd|longitudedd|longitudedeg|longitudedecimal)$")
DATE_RX = re.compile(r"^(date|sampledate|collectiondate|datecollected|samplingdate|dateofsampling)$")
TOP_RX = re.compile(r"(depth(top|min|upper|start|from)|(top|min|upper|start|from)depth|^(mindepth|topcm|depthtopcm|depthmincm|mindepthcm))")
BOT_RX = re.compile(r"(depth(bottom|max|lower|end|to)|(bottom|max|lower|end|to)depth|^(maxdepth|botcm|depthbottomcm|depthmaxcm|maxdepthcm))")
MID_RX = re.compile(r"^(depth|depthcm|depthm|sampledepth|depthbelowsurface)$")


def ess_files(pkg):
    out = {"dd": [], "flmd": [], "data": [], "other": []}
    for f in sorted(p for p in pkg.glob("*") if p.is_file()):
        low = f.name.lower()
        if not low.endswith(".csv"):
            out["other"].append(f)
        elif low.endswith("_dd.csv") or low == "dd.csv" or "data_dictionary" in low or "datadictionary" in low:
            out["dd"].append(f)
        elif "flmd" in low:
            out["flmd"].append(f)
        else:
            out["data"].append(f)
    return out


def read_dd(path):
    hdr, rows = K.read_csv_rows(path)
    ci = {K.canon(h): i for i, h in enumerate(hdr)}
    name_i = ci.get("columnorrowname", ci.get("columnname", 0))
    res = {}
    for r in rows:
        if not r or name_i >= len(r):
            continue
        g = lambda k: (r[ci[k]].strip() if k in ci and ci[k] < len(r) else "")
        res[r[name_i].strip()] = {"unit": g("unit"), "definition": g("definition"), "dtype": g("datatype"), "term": g("termtype"), "missing": g("missingvaluecode") or g("missingvaluecodes"),
                                  "long": g("columnorrowlongname")}
    return res


def read_flmd(paths):
    res = {}
    for p in paths:
        hdr, rows = K.read_csv_rows(p)
        ci = {K.canon(h): i for i, h in enumerate(hdr)}
        for r in rows:
            g = lambda k: (r[ci[k]].strip() if k in ci and ci[k] < len(r) else "")
            name = g("filename")
            if name:
                res[name] = {"standard": g("standard"), "header_rows": g("headerrows"), "name_position": g("columnorrownameposition"), "orientation": g("dataorientation").lower(),
                             "missing": g("missingvaluecodes"), "lat": g("latitude"), "lon": g("longitude"), "start": g("datestart"), "description": g("filedescription")}
    return res


def ess_table(path, flmd_entry):
    """-> (names, unit_row, data_rows, meta_rows) for the two layouts, or (None, reason)."""
    hdr0, rows = None, None
    text = K.decode(Path(path).read_bytes())
    allrows = [r for r in csv.reader(io.StringIO(_nl(text))) if any(c.strip() for c in r)]
    if not allrows:
        return None, "empty table"
    if flmd_entry.get("orientation") == "vertical":
        return None, "data_orientation vertical (parameters in rows): not read by this adapter"
    if allrows[0][0].strip().lower().startswith(("#columns", "#header_rows")):
        hi = next((j for j, r in enumerate(allrows[:4]) if r[0].strip().lower() == "#header_rows"), None)
        nh = int(allrows[hi][1]) if hi is not None and len(allrows[hi]) > 1 and allrows[hi][1].strip().isdigit() else 0
        head = allrows[hi + 1: hi + 1 + nh] if hi is not None else []
        meta = {r[0].strip(): r[1:] for r in head}
        names = meta.get("Column_Name") or meta.get("column_name")
        if not names:
            return None, "#Header_Rows layout without a Column_Name row"
        body = []
        for r in allrows[hi + 1 + nh:]:
            if r[0].strip().lower().startswith("#end"):
                break
            body.append(r[1:])                                   # the first cell is the marker column ('#Start_Data' or empty)
        return ([n.strip() for n in names], meta, body, "header_rows_layout"), None
    pos = int(flmd_entry["name_position"]) if flmd_entry.get("name_position", "").isdigit() else 1
    nh = int(flmd_entry["header_rows"]) if flmd_entry.get("header_rows", "").isdigit() else 1
    names = allrows[pos - 1]
    return ([n.strip() for n in names], {}, allrows[max(nh, pos):], "single_header"), None


def ess_material(texts):
    low = " ".join(texts).lower()
    for rx, code in ESS_MATERIAL:
        if rx.search(low):
            return code
    return None


def run_essdive(run, pkg):
    rn = run.rn
    meta = meta_for(run.metas, "ESS-DIVE", pkg.name)
    comp = f"essdive:{pkg.name}"
    C = rn.ctx(comp)
    fl = ess_files(pkg)
    flmd = read_flmd(fl["flmd"])
    dds = {f.name: read_dd(f) for f in fl["dd"]}
    results = []
    title = meta.title or pkg.name
    pkg_text = " ".join([title, meta.abstract, " ".join(v.get("description", "") for v in flmd.values())])
    if PLANT_WORDS.search(title) and not re.search(r"soil|sediment|permafrost|ground|core", title, re.I):
        run.datasets.append({"adapter": "essdive", "dataset": pkg.name, "title": title, "status": "skipped", "why": "title is about plants / fluxes, not about soil or sediment samples"})
        return
    loaded_any, src = False, None
    for f in fl["data"]:
        entry = next((v for k, v in flmd.items() if k.lower() == f.name.lower()), {})
        tab, why = ess_table(f, entry)
        if tab is None:
            results.append({"file": f.name, "status": "skipped", "why": why})
            C.skip("table", 1, f"{f.name}: {why}")
            continue
        names, meta_rows, data, layout = tab
        stem = re.sub(r"\.csv$", "", f.name, flags=re.I)
        dd = next((v for k, v in dds.items() if k.lower() in (stem.lower() + "_dd.csv", stem.lower() + "dd.csv")), None)
        if dd is None and len(dds) == 1:
            dd = next(iter(dds.values()))
        if dd is None:
            results.append({"file": f.name, "status": "skipped", "why": "no data dictionary (_dd.csv) for this table: units and definitions unknown"})
            C.skip("table", 1, f"{f.name}: no data dictionary")
            continue
        res = ess_load_table(run, comp, C, pkg, meta, f, names, meta_rows, data, layout, dd, entry, fl, flmd, title, pkg_text)
        results.append(res)
        loaded_any = loaded_any or res["status"] == "loaded"
    run.datasets.append({"adapter": "essdive", "dataset": pkg.name, "title": title, "status": "loaded" if loaded_any else "skipped", "tables": results,
                         "why": None if loaded_any else "; ".join(sorted({r.get("why", "") for r in results if r.get("why")}))[:400] or "no table could be interpreted"})


def ess_source(run, comp, C, pkg, meta, title, files_note):
    rn = run.rn
    lic, lic_note = licence_of(meta.licence)
    doi = meta.doi.lower() if meta.doi else None
    sid = "src:essdive:" + (K.slug(doi) if doi else K.slug(pkg.name))
    yr = int(meta.year) if meta.year.isdigit() else None
    return K.add_source(
        rn, comp, sid, doi=doi, year=yr, licence=lic, licence_note=lic_note,
        citation=(f"{meta.authors + ' ' if meta.authors else ''}({meta.year or 'n.d.'}): {title}. ESS-DIVE" + (f", doi:{doi}" if doi else "") + (f" ({meta.url})" if meta.url else "")
                  + f". Files read: {files_note}."),
        local_path=pkg, note="ESS-DIVE package in the ESS-DIVE reporting format (data CSV + data dictionary + file-level metadata); units, definitions and missing-value codes "
                             "from the data dictionary; " + (meta.abstract[:300] if meta.abstract else "abstract not available"),
        handle=meta.url or None, source_type="dataset", retrieved_on=meta.retrieved or None, raised_by=RAISED_BY, shape_note="(ESS-DIVE package)")


def unit_relabel(unit):
    """(canonical unit code, note) for a unit label of a data dictionary when the relabelling is exact, else (None, None). Per mil gets its scale from the
    label itself (VPDB, VSMOW, AIR); a bare 'permil' stays 'permil' (the loader then flags d13C against the VPDB-scaled variable: not assumed)."""
    u = (unit or "").strip()
    m = UNIT_PERMIL.match(u)
    if m:
        scale = (m.group(2) or "").lower()
        if scale in ("vpdb", "pdb"):
            return "permil_VPDB", "identity: per mil on the VPDB scale (named in the unit label)"
        if scale in ("vsmow", "smow", "vsmow-slap"):
            return "permil_VSMOW", "identity: per mil on the VSMOW scale (named in the unit label)"
        return "permil", "identity: per mil" + (" (reference AIR named in the unit label)" if scale == "air" else "")
    for pat, (canon_unit, note) in ESS_UNIT_TO_CANON:
        if pat.match(u):
            return canon_unit, note
    return None, None


def ess_load_table(run, comp, C, pkg, meta, f, names, meta_rows, data, layout, dd, entry, fl, flmd, title, pkg_text):
    rn = run.rn
    canon_names = [K.canon(n) for n in names]
    units_list = next((v for k, v in meta_rows.items() if k.strip().lower() in ("unit", "units")), [])
    unit_row = {n: (units_list[i].strip() if i < len(units_list) else "") for i, n in enumerate(names)}
    missing_codes = set(ESS_NA) | {c.strip() for c in re.split(r"[;,|]", entry.get("missing", "")) if c.strip()}
    for d in dd.values():
        missing_codes |= {c.strip() for c in re.split(r"[;|]", d.get("missing", "")) if c.strip() and c.strip().lower() != "n/a"}
    missing_nums = {x for x in (K.fnum(c) for c in missing_codes) if x is not None}        # -9999 means -9999.0 and -9999.00000 too (gidb.parse reads the numbers)

    def is_missing(v):
        v = (v or "").strip()
        return v in missing_codes or (K.fnum(v) is not None and K.fnum(v) in missing_nums)

    def info(n):
        d = dd.get(n.strip(), {})
        return d.get("unit") or unit_row.get(n, ""), d.get("definition", ""), d

    # column roles
    role = {}
    for i, n in enumerate(names):
        k, unit, defn = canon_names[i], *info(n)[:2]
        if LAT_RX.match(k):
            role[n] = "lat"
        elif LON_RX.match(k):
            role[n] = "lon"
        elif DATE_RX.match(k) or (dd.get(n, {}).get("dtype", "").lower() == "date" and k in ("date", "sampledate", "collectiondate")):
            role[n] = "date"
        elif ID_RX.match(k) and "id" not in role.values():
            role[n] = "id"
        elif TOP_RX.search(k):
            role[n] = ("top", unit)
        elif BOT_RX.search(k):
            role[n] = ("bottom", unit)
        elif MID_RX.match(k):
            role[n] = ("mid", unit)
    # variable mapping
    vmap, why_not = {}, {}
    for i, n in enumerate(names):
        if n in role:
            continue
        unit, defn, d = info(n)
        text = f"{n} {defn} {d.get('long', '')}"
        if PLANT_WORDS.search(text):
            why_not[n] = "definition mentions plants / vegetation: not a permafrost sample variable"
            continue
        if (d.get("dtype", "").lower() in ("text", "string", "date", "datetime")):
            continue
        hit = None
        for rx_n, rx_d, var, rx_u, need_unit in ESS_RULES:
            if not (rx_n.search(canon_names[i]) or rx_n.search(re.sub(r"\s+", "", n.lower()))):
                continue
            if rx_d and not rx_d.search(text):
                continue
            hit = (var, rx_u, need_unit)
            break
        if not hit:
            why_not[n] = "no vocabulary variable matches the name and definition"
            continue
        var, rx_u, need_unit = hit
        if need_unit and (not unit or unit.upper() in ("N/A", "NA") or not rx_u.match(unit.strip())):
            why_not[n] = f"unit '{unit}' does not match the unit this variable needs ({var}); not converted, not assumed"
            continue
        vmap[n] = (var, unit, defn)
    # material of the table
    mat_col = next((n for i, n in enumerate(names) if canon_names[i] in ("material", "sampletype", "samplematerial", "medium")), None)
    mat_from_text = ess_material([title, pkg_text, entry.get("description", "")])
    # sample metadata table (coordinates, depth, date) of the package
    sm = None
    smf = next((p for p in fl["data"] if re.search(r"sample.?metadata|sample_info|sampleinfo", p.name, re.I)), None)
    if smf and smf != f:
        sh, sr = None, None
        raw = [r for r in csv.reader(io.StringIO(_nl(K.decode(smf.read_bytes())))) if any(c.strip() for c in r)]
        hi = next((j for j, r in enumerate(raw) if "samplename" in [K.canon(c) for c in r]), None)
        if hi is not None:
            sh = [K.canon(c) for c in raw[hi]]
            sm = {r[sh.index("samplename")].strip(): {h: (r[j].strip() if j < len(r) else "") for j, h in enumerate(sh)} for r in raw[hi + 1:] if len(r) > sh.index("samplename")}
    id_col = next((n for n, r in role.items() if r == "id"), None)
    lat_col = next((n for n, r in role.items() if r == "lat"), None)
    lon_col = next((n for n, r in role.items() if r == "lon"), None)
    ds_lat, ds_lon = entry.get("lat", ""), entry.get("lon", "")
    if id_col is None:
        return {"file": f.name, "status": "skipped", "why": "no sample identifier column (not a sample table)"}
    if lat_col is None and not (sm and any(v.get("decimallatitude") for v in sm.values())) and not (K.fnum(ds_lat) is not None and K.fnum(ds_lon) is not None):
        return {"file": f.name, "status": "skipped", "why": "no coordinates in the table, the sample metadata or the file-level metadata"}
    if mat_col is None and mat_from_text is None:
        return {"file": f.name, "status": "skipped", "why": "the material of the samples cannot be identified (no Material column; the title does not say soil / sediment / ice / peat)"}
    if not vmap:                                                       # a sample table without a mappable parameter: the review list gets every column
        for n, why in why_not.items():
            add_unmapped(run, f"ESS-DIVE/{pkg.name}", f.name, n, info(n)[0], info(n)[1], why, None)
        return {"file": f.name, "status": "skipped", "why": "no column maps to a vocabulary variable with a verified unit (columns are in unmapped_discovery_columns.csv)"}
    src = ess_source(run, comp, C, pkg, meta, title, f"{f.name} + data dictionary" + (f" + {smf.name}" if sm else "") + (" + file-level metadata" if entry else ""))
    if not src:
        return {"file": f.name, "status": "skipped", "why": "source bundle rejected"}
    C.extra["source_id"] = src
    b = K.Bundle(f"essdive_{K.slug(pkg.name)}_{K.slug(f.stem)}", f"ESS-DIVE {pkg.name} {f.name}", "essdive_sample_table",
                 ["built by hpc/discovery_adapter.py (ESS-DIVE reporting format)", "units, definitions and missing-value codes from the data dictionary; a variable is mapped only when name, definition and unit agree; "
                  "mass bases are never assumed", f"table layout: {layout}"], RAISED_BY)
    col_i = {n: i for i, n in enumerate(names)}
    ncols = len(names)
    n_rows = n_loaded = 0
    for ri, r in enumerate(data, start=1):
        r = list(r) + [""] * (ncols - len(r))
        n_rows += 1
        g = lambda n: r[col_i[n]].strip() if n in col_i else ""
        label = g(id_col)
        if is_missing(label):
            C.skip("row", 1, "no sample identifier")
            continue
        s = sm.get(label, {}) if sm else {}
        lat_s = g(lat_col) if lat_col else (s.get("decimallatitude") or ds_lat)
        lon_s = g(lon_col) if lon_col else (s.get("decimallongitude") or ds_lon)
        lat, lon = K.fnum(lat_s), K.fnum(lon_s)
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            C.skip("row", 1, "no usable coordinates")
            continue
        mat = None
        if mat_col:
            mat = ess_material([g(mat_col)])
        mat = mat or mat_from_text
        if mat is None:
            C.skip("row", 1, "material not identifiable")
            continue
        acc, unc, basis = location_class(cell_radius_m(10 ** -n_decimals(strip_zeros(lat_s)), 10 ** -n_decimals(strip_zeros(lon_s)), lat))
        site_key = (src, strip_zeros(lat_s), strip_zeros(lon_s))
        site_id, sf_id = ids.stable("site", "essdive", *site_key), ids.stable("sf", "essdive", *site_key)
        coords = f"{lat_s} {lon_s}"
        loc = f"{f.name}: row {id_col}={label} #{ri}"
        sf_type = "core" if re.search(r"\bcore", " ".join([title, s.get("objecttype", ""), s.get("material", "")]), re.I) else "grab_locality"
        if b.add("site", {"site_id": site_id, "name": (s.get("locationdescription") or title)[:200], "alt_names": None, "country_code": None, "region": None, "lat": lat, "lon": lon,
                          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords,
                          "crs_as_given": "decimal degrees as given (datum not stated)", "known_only_from_literature": 0,
                          "note": "coordinates from the " + ("data table" if lat_col else "sample metadata table" if s else "file-level metadata (one point for the whole file)")}):
            b.add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": (s.get("locationdescription") or label)[:200], "lat": lat, "lon": lon,
                                       "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords,
                                       "note": "sampling locality (ESS-DIVE package)"})
            for kind, eid in (("site", site_id), ("sampling_feature", sf_id)):
                K.add_occurrence(b, src, kind, eid, f"{f.name}: site {coords}", label=(s.get("locationdescription") or title)[:200], lat=lat_s, lon=lon_s)
        smp = ids.stable("smp", "essdive", pkg.name, f.name, label, ri)
        date_raw = g(next((n for n, v in role.items() if v == "date"), "")) if any(v == "date" for v in role.values()) else s.get("collectiondate", "")
        iso = K.iso_date(date_raw) or (f"{date_raw[:4]}-{date_raw[4:6]}-{date_raw[6:8]}" if re.fullmatch(r"\d{8}", date_raw or "") else None)
        b.add("sample", {"sample_id": smp, "label": label[:200], "sf_id": sf_id, "sample_kind": "field_sample", "material_type_code": mat, "material_as_given": (g(mat_col) if mat_col else None) or None,
                         "collection_date": iso, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                         "note": f"ESS-DIVE table {f.name}" + ("; material from the title / description" if not mat_col else "")})
        extra = {h: v for h, v in zip(names, r) if v.strip() and not is_missing(v)}
        if s:
            extra["_sample_metadata"] = {k: v for k, v in s.items() if v}
        occ = K.add_occurrence(b, src, "sample", smp, loc, label=label, lat=lat_s, lon=lon_s, date=date_raw or None, extra=extra)
        # depth: prefer centimetres / metres as given; inches only when nothing else exists (exact x 2.54)
        tops = [(n, v[1]) for n, v in role.items() if isinstance(v, tuple) and v[0] == "top"]
        bots = [(n, v[1]) for n, v in role.items() if isinstance(v, tuple) and v[0] == "bottom"]
        mids = [(n, v[1]) for n, v in role.items() if isinstance(v, tuple) and v[0] == "mid"]

        def pos_unit(u):
            u = (u or "").strip().lower()
            return {"cm": "cm", "centimeters": "cm", "centimetres": "cm", "m": "m", "meters": "m", "metres": "m", "mm": "mm", "millimeters": "mm"}.get(u)
        tn = next(((n, pos_unit(u)) for n, u in tops if pos_unit(u)), None)
        bn = next(((n, pos_unit(u)) for n, u in bots if pos_unit(u) and (not tn or pos_unit(u) == tn[1])), None)
        mn = next(((n, pos_unit(u)) for n, u in mids if pos_unit(u)), None)
        try:
            if tn and bn and not is_missing(g(tn[0])) and not is_missing(g(bn[0])):
                K.add_depth(b, src, sample_id=smp, top=K.fnum(g(tn[0])), bottom=K.fnum(g(bn[0])), unit=tn[1], occ=occ, note=f'columns "{tn[0]}", "{bn[0]}"')
            elif mn and not is_missing(g(mn[0])):
                K.add_depth(b, src, sample_id=smp, value=K.fnum(g(mn[0])), unit=mn[1], occ=occ, note=f'column "{mn[0]}"')
            elif s.get("minimumdepthinmeters") not in (None, "") and s.get("maximumdepthinmeters") not in (None, ""):
                K.add_depth(b, src, sample_id=smp, top=K.fnum(s["minimumdepthinmeters"]), bottom=K.fnum(s["maximumdepthinmeters"]), unit="m", occ=occ,
                            note="sample metadata columns minimumDepthInMeters / maximumDepthInMeters")
        except (TypeError, ValueError):
            pass
        for n, (var, unit, defn) in vmap.items():
            v = g(n)
            if is_missing(v):
                continue
            canon_unit, why = unit_relabel(unit)
            extra_units = {unit: (canon_unit, 1.0, f"{why}; unit label from the data dictionary")} if canon_unit else None
            m = K.add_measurement(b, src, subj=("sample_id", smp), var=var, given=n, raw=v, unit=unit, locator=f'column "{n}"', loc=loc, occ=occ, extra_units=extra_units,
                                  note=f"data dictionary: {defn[:200]}" if defn else None)
            if m:
                C.counts[f"var_{var}"] += 1
                rn.consider_spot(comp, (m["measurement_id"], str(f), "csv_ess", ri, n, v, id_col, label))
        C.counts["samples"] += 1
        n_loaded += 1
    for n, why in why_not.items():
        add_unmapped(run, f"ESS-DIVE/{pkg.name}", f.name, n, info(n)[0], info(n)[1], why, sum(1 for r in data if len(r) > col_i[n] and not is_missing(r[col_i[n]])))
    rn.load(comp, b.d["bundle_id"], b)
    C.read["rows"] += n_rows
    return {"file": f.name, "status": "loaded", "rows": n_rows, "samples_loaded": n_loaded, "columns_mapped": {n: v[0] for n, v in vmap.items()}, "columns_not_mapped": len(why_not),
            "layout": layout}


# ================================================================================================================
# verification, reconciliation, main
# ================================================================================================================
def reread(path, kind, row_no, header, key_col, key_val):
    """Independent re-read of one source cell with a different reader (openpyxl for xlsx, the csv module for csv)."""
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        try:
            import openpyxl                                                 # noqa: PLC0415
            ws = openpyxl.load_workbook(path, read_only=True, data_only=True)["MEGA14C_raw"]
            it = ws.iter_rows(min_row=1, max_row=row_no, values_only=True)
            rows = list(it)
            hdr = [str(h) if h is not None else "" for h in rows[0]]
            v = rows[row_no - 1][hdr.index(header)]
            kv = rows[row_no - 1][hdr.index(key_col)] if key_col in hdr else None
            f = lambda x: "" if x is None else (str(int(x)) if isinstance(x, float) and x.is_integer() else repr(x) if isinstance(x, float) else str(x))
            return f(v).strip(), f(kv).strip()
        except ImportError:
            tab = mega_table(path)
            hdr, rows = tab
            return rows[row_no - 2][hdr.index(header)].strip(), rows[row_no - 2][hdr.index(key_col)].strip() if key_col in hdr else None
    text = K.decode(path.read_bytes())
    rows = [r for r in csv.reader(io.StringIO(_nl(text))) if any(c.strip() for c in r)]
    if kind == "csv_ess":
        hi = next((j for j, r in enumerate(rows) if header in [c.strip() for c in r] and (j == 0 or rows[0][0].strip().lower().startswith("#") or True)), 0)
        hdr = [c.strip() for c in rows[hi]]
        body = rows[hi + 1:]
        for r in body:                                                      # find the row by its key (row numbers differ with header rows)
            if key_col in hdr and len(r) > hdr.index(key_col) and r[hdr.index(key_col)].strip() == key_val and len(r) > hdr.index(header):
                return r[hdr.index(header)].strip(), r[hdr.index(key_col)].strip()
        return None, None
    hdr = [c.strip() for c in rows[0]]
    r = rows[row_no - 1]
    return r[hdr.index(header)].strip(), (r[hdr.index(key_col)].strip() if key_col in hdr else None)


def verify_spots(rn):
    out = {}
    for comp, recs in rn.spot.items():
        res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
        for mid, path, kind, row_no, header, raw, key_col, key_val in recs:
            res["checked"] += 1
            try:
                m = rn.con.execute("SELECT value_as_given, variable_code, sample_id FROM measurement WHERE measurement_id=?", (mid,)).fetchone()
                if m is None:
                    res["failed"].append({"measurement_id": mid, "problem": "not in database"})
                    continue
                cell_v, key_v = reread(path, kind, row_no, header, key_col, key_val)
                lab = rn.con.execute("SELECT label FROM sample WHERE sample_id=?", (m[2],)).fetchone()
                same = lambda a, b: a == b or (K.fnum(a) is not None and K.fnum(b) is not None and abs(K.fnum(a) - K.fnum(b)) < 1e-9)
                if cell_v is not None and same(m[0], cell_v) and same(m[0], raw):
                    res["passed"] += 1
                else:
                    res["failed"].append({"measurement_id": mid, "db_value": m[0], "file_cell": cell_v, "loaded_raw": raw, "label": lab[0] if lab else None})
                res["examples"].append({"file": Path(path).name, "row": row_no, "column": header, "file_cell": cell_v, "database_value": m[0], "variable": m[1], "key": key_v})
            except Exception as e:                                          # noqa: BLE001  (a re-read problem is a failed check, not a crash)
                res["failed"].append({"measurement_id": mid, "problem": f"{type(e).__name__}: {e}"[:300]})
        res["examples"] = res["examples"][:6]
        out[comp] = res
    return out


def main():
    global RAW
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="", help="comma list of: mega14c, widb, essdive (default all)")
    ap.add_argument("--db", default=str(K.DB))
    ap.add_argument("--raw", default=str(RAW))
    ap.add_argument("--summary", default=str(OUT / "summary_discovery_adapter.json"))
    ap.add_argument("--candidates", default=str(OUT / "discovery_candidates.csv"))
    ap.add_argument("--extras", default=str(OUT / "discovery_candidates_extra.jsonl"))
    ap.add_argument("--limit", type=int, default=0, help="first N rows of each table (smoke tests only)")
    ap.add_argument("--mega-region", default="obu", choices=("obu", "obu_strict", "lat55", "all"), help="which MEGA14C rows count as permafrost region")
    ap.add_argument("--zones-png", default="", help="class image of the Obu et al. zones (default dashboard/atlas/obu_zones.png)")
    a = ap.parse_args()
    RAW = Path(a.raw)
    t0 = time.time()
    chosen = [c for c in (a.only.split(",") if a.only else ("mega14c", "widb", "essdive")) if c]
    assert all(c in ("mega14c", "widb", "essdive") for c in chosen), "--only takes mega14c, widb, essdive"
    Path(a.summary).parent.mkdir(parents=True, exist_ok=True)
    con, vocab, known, existed, refreshed = K.open_db(a.db, USED_CODES)
    before = K.db_counts(con)
    metas = load_meta(a.candidates, a.extras, RAW / "manifest.csv")
    rn = K.Runner(con, known, vocab, DATA / "bundles" / "discovery")
    run = Run(rn, a, metas)
    fns = {"mega14c": (run_mega14c, "MEGA14C"), "widb": (run_widb, "wiDB"), "essdive": (run_essdive, "ESS-DIVE")}
    empty = []
    for name in chosen:
        fn, repo_dir = fns[name]
        dirs = sorted(p for p in (RAW / repo_dir).glob("*") if p.is_dir()) if (RAW / repo_dir).exists() else []
        if not dirs:
            empty.append(name)
            print(name, "nothing under", RAW / repo_dir, "(the discovery download, hpc/discover_repos.py download, has not delivered this repository yet: nothing loaded; rerun this adapter afterwards)", flush=True)
        for ds in dirs:                                                     # a dataset that fails must not stop the others
            t1 = time.time()
            try:
                fn(run, ds)
            except Exception as e:                                          # noqa: BLE001  (changed input: log, carry on, exit 3)
                import traceback
                run.failed[f"{name}:{ds.name}"] = f"{type(e).__name__}: {e}"[:600]
                print(traceback.format_exc()[-1500:], flush=True)
            print(name, ds.name, "done" if f"{name}:{ds.name}" not in run.failed else "FAILED " + run.failed[f"{name}:{ds.name}"], f"{time.time() - t1:.0f} s", flush=True)
    K.loader.finalize(con)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    summary = {"run": {"database": a.db, "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": a.limit, "raw_dir": str(RAW), "sub_adapters": chosen,
                       "mega_region_rule": a.mega_region, "sub_adapters_without_data": empty, "seconds": round(time.time() - t0), "build_failed": run.failed,
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'")},
               "datasets": run.datasets, "sources": {}, "db_counts_before": before, "db_counts_after": K.db_counts(con)}
    unbalanced, rejected = [], 0
    for comp, C in rn.ctxs.items():
        sid = C.extra.get("source_id")
        if not sid:
            continue
        st = rn.stats[comp]
        s = K.source_stats(rn, comp, C, sid, run.failed)
        s["counts_from_database"] = K.per_source_counts(con, sid)
        n_s = q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid)
        s["reconciliation"] = {"samples": K.bal(C.counts["samples"], n_s, 0)}
        summary["sources"][comp] = s
        rejected += st["bundles_rejected"]
        if not s["reconciliation"]["samples"]["balanced"] and not a.limit:
            unbalanced.append(f"{comp}: samples")
    summary["spot_checks_values_reread_from_the_source_files"] = spots = verify_spots(rn)
    summary["reconciliation_all_balanced"] = not unbalanced
    summary["reconciliation_unbalanced_items"] = unbalanced
    unmapped_path = Path(a.summary).parent / "unmapped_discovery_columns.csv"          # next to the summary (hpc/out by default; a test run with its own --summary stays out of hpc/out)
    if run.unmapped:
        L.write_csv(unmapped_path, run.unmapped, ["dataset", "file", "column", "unit_as_given", "definition", "why_not_loaded", "n_values"])
    summary["unmapped_columns"] = {"file": str(unmapped_path), "n": len(run.unmapped)}
    con.close()
    problems = []
    if run.failed:
        problems.append(f"sub-adapters failed: {run.failed}")
    if rejected:
        problems.append(f"{rejected} bundles rejected (see sources.<name>.rejected)")
    if unbalanced:
        problems.append(f"unbalanced reconciliation items: {unbalanced}")
    bad = {c: len(v["failed"]) for c, v in spots.items() if v["failed"]}
    if bad:
        problems.append(f"spot checks failed: {bad}")
    print(json.dumps({"db_counts_after": summary["db_counts_after"], "datasets": [{k: d.get(k) for k in ("adapter", "dataset", "status", "why")} for d in run.datasets],
                      "spot_checks": {c: [v["checked"], v["passed"]] for c, v in spots.items()}, "failed": run.failed}, indent=1, default=str))
    K.finish(a.summary, summary, problems)


if __name__ == "__main__":
    main()
