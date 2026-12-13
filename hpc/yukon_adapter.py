"""Load the Yukon Permafrost Database geotechnical export into the EXISTING database $PSDB/db/psdb.gpkg (append only, idempotent).

Input: the zip the authors downloaded in a browser (the Yukon file server sits behind a Cloudflare check, so there is no fetch script):
  $DATA/raw/yukon/Yukon_Permafrost_Geotech_Data.zip   (export of 2025-09-21; 18 CSV tables + 'Geotechnical data fields_Dec2021.pdf')
The zip is read in place (nothing is unpacked). Helpers come from hpc/canada_adapter.py (imported, never edited; a start-up check stops the
script with exit code 3 when a helper it calls has changed).

What becomes what (one source row, src:yukon:permafrost-geotech; licence note and the contributors of Table 1 of the documentation inside):
- PF_LOCATIONS            site + sampling feature (borehole; test pit for hole types T / TP) + one occurrence with every other field of the
                          row and the rows of the small tables (PF_INSITU, PF_RECOVERY, PF_INSTALL_DESC, PF_BACKFILL, PF_ENVIRONMENTAL,
                          PF_SURFACE_DESC) verbatim
- PF_SAMPLE               samples (depth_below_surface positions), one occurrence per row
- PF_GEOTECH_TESTING      measurements on the sample with the same SAMPLE_NUMBER (and depth; '002' = '2'; a row with no number joins the
                          PF_SAMPLE row with no number at the same top depth when there is exactly one); one occurrence per test row. A test
                          whose sample cannot be found by number joins the one PF_SAMPLE sample whose depth range contains it (source-complete review, 2026-10-27);
                          otherwise, or when that is not unique, it gets a sample of its own (known only from the test row)
- PF_SOIL_DESC            lithological_unit intervals (zero-thickness rows are notes: interval_kind 'other')
- PF_PERMAFROST_DESC      ice_description intervals: ICE_CODE (NRC / ASTM D4083, documented in PF_GR_ICE_DESC) verbatim plus the crosswalked
                          cryostructure code where it gives exactly one; PERCENT_ICE -> visible_ice_content; TEMPERATURE -> sample_temperature
- PF_PERMAFROST_TESTING   occurrences only: UNFROZEN_WATER (%) is documented as unfrozen water content and, for thawed samples, as gravimetric
                          ice content (percent of dry weight); the row does not say which, so the value stays verbatim (authors' decision)
Numbers: 627 cells are printed without the leading zero ('.5', '-.5'); value_num is read from them, value_as_given keeps the print.
Frozen state (interval.frozen_state, which the ice-content tiers of dashboard/count_compilation.py read): from the ice code (X = not
frozen, F / Fx, N, Nf, Nb, Nbn, Nbe, V*, ICE = frozen), else from the wording of PERMAFROST_DESC / COMMENTS / SOIL_DESC when it is a plain
statement (frozen, seasonally frozen, partly frozen, unfrozen, thawed, not frozen, 'frozen below 2.0 m' on a note at 2.0 m), else from
SURFACE_THAW (the documented depth where frozen ground is first encountered) when it equals the top of the row. Hedged, positional ('frozen
to 1.3 m') or mixed wording gives no state. --no-text-state turns the wording rules off (codes and SURFACE_THAW only). A sample inside ONE
interval (or several that agree) with a known state is linked to it (sample.interval_id): certain by depth containment, never by guess.
Mass bases only as the documentation states them: MOISTURE = gravimetric, percent of the DRY weight (water_content_gravimetric_dry);
BULK_DENSITY = at natural moisture (wet_bulk_density); DRY_DENSITY = after drying. ORGANICS has no stated basis (said so in the note).
Locations: lat/lon as given (they agree with the NAD83 UTM to 0.14 m median); COORD_ACQ states a method for 124 of 15,436 rows only.
Radii are conventions (listed under run.conventions_for_pi_sign_off). Placeholders (ELEVATION 0, HOLE_DEPTH 0, AZIMUTH -999) are not loaded.
Identity: a Yukon borehole that is the same as a borehole of the NRCan PIN or a GSC Open File already in the database is NOT loaded a second
time. Evidence for 'certain': a sample of the same depth with the same laboratory values (at least two, none different) AND the same end
day AND the same hole depth. Then its rows hang on the existing sampling feature (and, where the sample matches too, on the existing
sample), every Yukon occurrence carries the identity_assertion that attached it (same_as, certain), a re-reported value is tied to the
original by same_result_as, the Yukon id is kept as alternate_identifier. With only one of day / hole depth: both boreholes stay and
same_as (probable) joins them. Same day and hole depth but no value fingerprint: nothing is asserted, the pair is listed in the summary.
Personal data are not loaded: PROJECT_ENGINEER (names, initials); e-mail addresses inside texts are replaced by a marker.
Licence: Open Government Licence - Yukon, licence_code OGL-Yukon-2.0 (vocabulary term added 2026-10-29); the terms are in licence_note.
Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_yukon.json: rows read and loaded per table, reconciliation of source rows against the database, 20 spot-checked
values re-read from the zip, identity assertions, frozen-state statistics. Exit code 3 and a PROBLEMS list when a bundle was rejected, a
reconciliation line is unbalanced, a spot check failed, the zip is missing or unreadable, or a helper of canada_adapter.py changed.
Run order: pangaea_adapter -> compilations_adapter -> canada_adapter -> soils_adapter -> THIS script -> hpc/jobs/scope_check.sbatch ->
dashboard/count_compilation.py (the identity matching needs the PIN and GSC boreholes of canada_adapter.py in the database).
  python hpc/yukon_adapter.py [--db PATH] [--zip PATH] [--summary PATH] [--limit N] [--chunk N] [--no-match] [--no-text-state]
Albedo:  sbatch -J psdb_yukon_adapter --dependency=afterok:<soils adapter job> hpc/jobs/fetch.sbatch hpc/yukon_adapter.py
"""
import argparse
import csv
import inspect
import io
import json
import math
import os
import re
import sqlite3
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(Path(__file__).resolve().parent))          # canada_adapter.py sits next to this file
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, validator  # noqa: E402
import material_cut  # noqa: E402  the MAT_SED / MAT_ORG cut (2026-11-04)
import canada_adapter as ca  # noqa: E402

COMP = "yukon"
SRC_ID = "src:yukon:permafrost-geotech"
ZIP_NAME = "Yukon_Permafrost_Geotech_Data.zip"
ZIP_DEFAULT = DATA / "raw" / "yukon" / ZIP_NAME
EXPECT_SHA_PREFIX = "c2f4b3069289646f"          # the export of 2025-09-21 this script was tested on (a different export only warns)
DB = PSDB / "db" / "psdb.gpkg"
OUT = PSDB / "hpc" / "out"
BUNDLES = DATA / "bundles" / "yukon"
RAISED_BY = "rule:yukon_adapter"
TODAY = time.strftime("%Y-%m-%d")
CHUNK = 250                                      # boreholes per bundle
SPOT_N = 20
LIMIT = 0
TEXT_STATE = True
MATCH = True
YUKON_URL = "https://service.yukon.ca/permafrost"
OPEN_URL = "https://open.yukon.ca/data/permafrost-database"
FILE_URL = "https://ygsftp.gov.yk.ca/PermafrostDB/Data/Yukon_Permafrost_Geotech_Data.zip"
LICENCE_URL = "https://yukon.ca/en/your-government/open-government/open-government-licence-yukon"
MATCH_SOURCE_PREFIXES = ("src:nrcan:", "src:gsc:")  # identity matching only against NRCan PIN and GSC Open File boreholes
UNKNOWN_RADIUS_M = 100.0                         # location accuracy class default 'precise_method_unstated' (vocabulary)
HEADERS_OF_TABLES = ("PF_LOCATIONS", "PF_SAMPLE", "PF_GEOTECH_TESTING", "PF_SOIL_DESC", "PF_PERMAFROST_DESC", "PF_GR_ICE_DESC",
                     "PF_PERMAFROST_TESTING", "PF_INSITU", "PF_RECOVERY", "PF_METHOD", "PF_USC", "PF_PLAS_LIMIT", "PF_IND_PLAS",
                     "PF_SURFACE_DESC", "PF_INSTALL_DESC", "PF_BACKFILL", "PF_ENVIRONMENTAL", "PF_GEOTECH_PRODUCTS")
SIDE_TABLES = ("PF_INSITU", "PF_RECOVERY", "PF_INSTALL_DESC", "PF_BACKFILL", "PF_ENVIRONMENTAL", "PF_SURFACE_DESC")   # verbatim in the borehole occurrence
PERSONAL_COLS = {"PROJECT_ENGINEER"}             # a person's name or initials: not loaded (the NTGS rule of canada_adapter.py)
USED_CODES = {"sampling_feature_type": ("borehole", "pit"),
              "material_type": ("MAT_SED", "MAT_ORG", "MAT_ROCK", "MAT_ICE", "MAT_CORE"),
              "location_accuracy": ("gps_survey", "gps_handheld_post_2000", "gps_handheld_pre_2000", "gps_handheld",
                                    "precise_method_unstated", "uncertainty_unknown"),
              "variable": ("water_content_gravimetric_dry", "wet_bulk_density", "dry_bulk_density", "specific_gravity", "liquid_limit",
                           "plastic_limit", "gravel_fraction", "sand_fraction", "silt_fraction", "clay_fraction", "organic_matter_content",
                           "visible_ice_content", "sample_temperature", "fines_fraction_uscs", "gravel_fraction_uscs", "sand_fraction_uscs"),
              "sampling_device": ("crrel_core",),
              "method": ("visual_cryostratigraphic_description", "atterberg_limits_test")}
# helpers of canada_adapter.py this script calls, with the keyword names it passes (checked at start: another agent may extend that file)
HELPER_CONTRACT = {
    "add_site_sf": ("b", "site_id", "sf_id", "name", "lat", "lon", "acc", "unc", "basis", "coords", "crs", "sf_type", "label", "region",
                    "country", "alt_names", "site_note"),
    "add_depth": ("b", "src", "sample_id", "interval_id", "top", "bottom", "value", "occ", "note", "basis", "derivation", "unit"),
    "add_measurement": ("b", "src", "subj", "var", "given", "raw", "unit", "locator", "loc", "occ", "stat", "unc", "method", "derived",
                        "derivation", "flag", "note", "comma", "censor"),
    "add_method": ("b", "src", "key", "name", "code", "description", "standard_ref", "instrument"),
    "iso_date": ("s", "pivot"), "usc_material": ("usc",), "of_flags": ("var", "x", "cfg"), "existing_ids": ("con", "table", "pk", "candidates"),
    "utm_to_latlon": ("zone", "easting", "northing", "datum"), "_bal": ("source_rows", "in_db", "skipped"),
    "per_source_counts": ("con", "sid"),
}
HELPER_NAMES = ("Bundle", "Ctx", "Runner", "NRCMap", "Table", "NRC_SCHEME", "digest", "rel_path", "decode", "fnum", "jdump", "canon",
                "haversine_m", "SPOT_N", "XW", "grain_classes", "man_made_fill", "SCOPE_FILL_TAG")


def top_confirmed(s, tt):
    """(R5, repository_300) True when a PF_GEOTECH_TESTING row of the sample gives the same TOP_DEPTH as its PF_SAMPLE row (two tables agree)."""
    if s.get("top") is None:
        return False
    for _n, r_ in s.get("tests") or ():
        t_ = num(tt.get(r_, "TOP_DEPTH"))
        if t_ is not None and abs(t_ - s["top"]) <= 0.005:
            return True
    return False


def sample_in_fill(s, fill_ivs):
    """(decision of the authors, 2026-10-27, R5 repository_380: 144-117 #1 at 1.0-1.2 m inside 0-1.3 m 'ROAD FILL') (interval, fill words) of the PF_SOIL_DESC unit that
    names man-made fill (canada_adapter.man_made_fill) and contains the sample depth, or None. The ground below the fill stays in scope."""
    top = s.get("top")
    if top is None:
        return None
    bot = s.get("bot") if (s.get("kind") == "pf" and s.get("bot") is not None and s["bot"] >= top) else top
    for iv, w in fill_ivs:
        if iv["top"] - 1e-6 <= top and bot <= iv["bot"] + 1e-6:
            return iv, w
    return None


# (source-complete review, 2026-10-27, repository_002; decision B 2026-10-27) waste rock and mine tailings count as man-made fill (out of scope): Clinton Creek
# PF_SAMPLE / PF_SOIL_DESC USC_CODE WRCK ('Waste Rock') and TAIL ('Tailings') of PF_USC, and soil units whose text names waste rock or
# tailings ('SAND (TAILINGS) - fine grained', 'WASTE ROCK- silty Gravel'); hedged mentions ('possibly tailings') do not count.
WASTE_USC = re.compile(r"^(?:WRCK|TAIL|TAILINGS)\b", re.I)
WASTE_WORD = re.compile(r"(?<![a-z])(?:waste\s*rock|mine\s+waste|tailings?)(?![a-z])", re.I)
WASTE_NOT = re.compile(r"\b(?:may|might|could)\s+be\s+(?:\w+\s+)?(?:tailings?|waste)|\b(?:possibly|probably|likely|maybe|possible)\s+(?:\w+\s+)?"
                       r"(?:tailings?|waste)|\bno\s+(?:\w+\s+)?tailings?\b|\bnot\s+tailings?\b", re.I)


def waste_words(usc, text):
    """(decision B 2026-10-27) 'waste rock' / 'tailings' when the USC code or the log text names them, else None."""
    found = set()
    u = (usc or "").strip().upper()
    if WASTE_USC.match(u):
        found.add("waste rock" if u.startswith("WRCK") else "tailings")
    for m in WASTE_WORD.finditer(WASTE_NOT.sub(" ", text or "")):
        found.add("tailings" if m.group(0).lower().startswith("tailing") else "waste rock")
    return ", ".join(sorted(found)) or None


def unit_fill_words(iv):
    """Fill words of a PF_SOIL_DESC unit: ca.man_made_fill (decision of the authors, 2026-10-27) plus waste rock / tailings (decision B, source-complete review, 2026-10-27)."""
    words = [w for w in (ca.man_made_fill(iv["row"]["description_as_given"]), waste_words(iv.get("usc"), iv["row"]["description_as_given"])) if w]
    return ", ".join(words) or None


# (source-complete review, 2026-10-27, repository_002) grain-size cells of PF_GEOTECH_TESTING that are not results:
# - Kudz Ze Kayah (KZK_) rows that print the same number in SILT and CLAY: GRAVEL + SAND + SILT = 100 on 56 of the 57 rows, so both cells hold
#   the fines (silt + clay); SILT is loaded once as fines_fraction_uscs (questionable where GRAVEL + SAND + fines exceeds 101 %), the CLAY copy
#   is not loaded (clay itself is unknown; the cell stays verbatim in the occurrence);
# - rows whose given grain classes are all 0 (40 rows, 105 cells: 370-306, GINT_10248-04 0/0/0/0): placeholders, the classes must sum to
#   100; not loaded (zero LL / PL / MOISTURE were already flagged by the zero rule).
GRAIN_COLS = ("GRAVEL", "SAND", "SILT", "CLAY", "FINES")
GRAIN_SUM_MAX = 101.0


def grain_cells(tt, row):
    """{column: number or None} of the grain-size cells of one test row (as the loader reads them)."""
    return {c: (yk_value(tt.get(row, c))["value_num"] if yk_loadable(tt.get(row, c)) else None) for c in GRAIN_COLS}


def fines_copy(site, gnum):
    """True on a KZK_ row whose SILT and CLAY print the same positive number (both hold the fines)."""
    si, cl = gnum.get("SILT"), gnum.get("CLAY")
    return bool((site or "").startswith("KZK_") and si is not None and cl is not None and si == cl and si > 0)


def grain_all_zero(gnum):
    v = [x for x in (gnum.get(c) for c in GRAIN_COLS) if x is not None]
    return bool(v) and all(x == 0 for x in v)


def grain_not_loaded(site, gnum):
    """{column: reason} of the grain cells of one test row that are not loaded as measurements (source-complete review, 2026-10-27, repository_002)."""
    if grain_all_zero(gnum):
        return {c: "every grain class of the row is 0 (a placeholder: the classes must sum to 100 %): no data" for c in GRAIN_COLS
                if gnum.get(c) is not None}
    if fines_copy(site, gnum):
        return {"CLAY": "CLAY prints the same number as SILT on a KZK row (GRAVEL + SAND + SILT = 100): a copy of the fines, clay unknown"}
    return {}


def fines_copy_entry(gnum):
    """grain_classes entry for SILT on a fines_copy row: (variable, note, questionable)."""
    g, s, f = gnum.get("GRAVEL") or 0.0, gnum.get("SAND") or 0.0, gnum["SILT"]
    tot = g + s + f
    note = (f"(SC 2026-10-27) SILT and CLAY print the same number ({f:g}) and GRAVEL + SAND + SILT = {tot:g} %: both cells hold the fines "
            "(silt + clay, < 0.075 mm), loaded once as fines; the CLAY copy is not loaded")
    q = tot > GRAIN_SUM_MAX
    if q:
        note += f"; GRAVEL + SAND + fines = {tot:g} % exceeds 100 %: the row is inconsistent, value kept as given"
    return "fines_fraction_uscs", note, q


# (source-complete review, 2026-10-27, repository_002; decision H 2026-10-27) DRY_DENSITY is printed for 20 samples only, all Kudz Ze Kayah test pits of one laboratory
# block (Knight Piesold), 2,097-2,260 kg/m3 at MOISTURE 5.5-11.7 % and GS 2.68-2.77: the signature of a Proctor maximum dry density near its
# optimum moisture, not of an in-situ dry bulk density. The export does not prove it: loaded, questionable, with the reason.
PROCTOR_SITE_PREFIX = "KZK_"
PROCTOR_NOTE = ("(SC 2026-10-27, PI H) Kudz Ze Kayah laboratory block: 2,097-2,260 kg/m3 at moisture near 6-12 % is the signature of a Proctor "
                "maximum dry density (compaction test), probably not the in-situ dry density of this sample; the export does not say: value kept "
                "as given")

# (source-complete review, 2026-10-27, repository_002) ELEVATION is often a project or site datum (GINT_0837-02 Whitehorse 55.351; GINT_3189-06 97.7): no ground of
# Yukon south of 67 N lies below 250 m above sea level (Whitehorse 640-700 m), so such values are not loaded as the surface elevation; they
# stay verbatim in the occurrence. Local datums above 250 m are not caught.
ELEV_MIN_SOUTH_M, ELEV_LAT_LIMIT = 250.0, 67.0


def local_datum_elevation(elev, lat):
    """True when ELEVATION cannot be a height above sea level (below 250 m south of 67 N)."""
    return elev is not None and lat is not None and lat < ELEV_LAT_LIMIT and elev < ELEV_MIN_SOUTH_M


# (source-complete review, 2026-10-27, repository_002) samples with a blank USC_CODE take their material from the PF_SOIL_DESC unit that contains them when every
# such unit is peat (USC PT / PEAT / ORGANICS by ca.usc_material, or a blank USC with text that starts with PEAT): MAT_ORG. (decision I 2026-10-27)
# the organic-carbon cut works both ways: a sample called peat whose organic carbon is below the cut is MAT_SED. ORGANICS is organic
# matter (basis not stated), read as organic C with material_cut.OM_TO_OC (30 % organic matter = 17 % C; hpc/corrections.py material_oc).
PEAT_TEXT = re.compile(r"^\W*peat\b", re.I)
OC_ORG_MIN = material_cut.ORG_OC_PCT
OM_TO_OC = material_cut.OM_TO_OC


def unit_is_peat(iv):
    usc = (iv.get("usc") or "").strip()
    if usc:
        return ca.usc_material(usc)[0] == "MAT_ORG"
    return bool(PEAT_TEXT.match(iv["row"]["description_as_given"] or ""))


def peat_unit_of(s, ivs):
    """The peat PF_SOIL_DESC unit that contains the sample when every lithological unit containing it is peat (else None)."""
    top = s.get("top")
    if top is None:
        return None
    bot = s["bot"] if (s.get("kind") == "pf" and s.get("bot") is not None and s["bot"] >= top) else top
    inside = [iv for iv in ivs if iv["kind"] == "lithological_unit" and iv["top"] is not None and iv["bot"] is not None and iv["top"] < iv["bot"]
              and iv["top"] - 1e-6 <= top and bot <= iv["bot"] + 1e-6]
    if inside and all(unit_is_peat(iv) for iv in inside):
        return min(inside, key=lambda iv: (iv["bot"] - iv["top"], iv["iid"]))
    return None


def organic_carbon_of(s, tt):
    """(median organic carbon %, n) of the sample from its ORGANICS cells (organic matter x OM_TO_OC), or (None, 0)."""
    v = sorted(x for x in (num(tt.get(r_, "ORGANICS")) for _n, r_ in s.get("tests") or ()) if x is not None)
    if not v:
        return None, 0
    k = len(v)
    med = v[k // 2] if k % 2 else (v[k // 2 - 1] + v[k // 2]) / 2
    return med * OM_TO_OC, k


# (source-complete review, 2026-10-27, repository_002) a test row that finds no PF_SAMPLE row by its number joins the PF_SAMPLE sample of the same hole whose depth
# range contains the test depth (GINT_0837-02 test '9.14 m' = PF_SAMPLE #6 9.1-9.6 m: the test depths are feet conversions, the PF_SAMPLE
# depths are printed to 0.1 m, hence the 0.05 m margin). Only when exactly one PF_SAMPLE sample contains it, that sample has no test row of its
# own, and the test's number does not name another PF_SAMPLE sample of the hole ('7' at 34.1 m inside SS6 while SS7 exists): no guessing.
CONTAIN_TOL_M = 0.05


def ints_of(x):
    return tuple(int(v) for v in re.findall(r"\d+", x or ""))


def containing_pf(t, pfs, tol=CONTAIN_TOL_M):
    """PF_SAMPLE samples whose range (or top, when the bottom is missing) contains the depth t within tol."""
    out = []
    for c in pfs:
        if c["top"] is None:
            continue
        b_ = c["bot"] if (c["bot"] is not None and c["bot"] >= c["top"]) else c["top"]
        if c["top"] - tol <= t <= b_ + tol:
            out.append(c)
    return out


# (source-complete review, 2026-10-27, repository_002; decision A 2026-10-27) a sample linked to an interval with a frozen state (by depth containment, its own depth)
# carries it in sample.frozen_state; sample.frozen_state_as_given keeps the source's own wording of that interval (ice code, PERMAFROST_DESC /
# SOIL_DESC text). physical_status stays a curation state.
FROZEN_STATES = ("frozen", "unfrozen", "partially_frozen")


# (R6 2026-10-29, repository_397/303) 'SILT (ML), brown, frozen (seasonal)': the log names seasonal frost. Such a layer is frozen at drilling but not
# permafrost; like the Alaska soils 'SF' (repos_adc, R3-05d) the sample's frozen_state is 'unknown', never plain 'frozen', and
# frozen_state_as_given starts with 'seasonal frost:' before the source's own wording (the interval keeps its state: scope_check reads its text)
SEASONAL_WORDING = re.compile(r"seasonal\w*\s*(?:ground\s+)?(?:frost|frozen)|seasonally\s*frozen|frozen\s*\(\s*seasonal", re.I)


def sample_frozen_state(iv):
    """(frozen_state, frozen_state_as_given) of a sample from the interval it is linked to (by depth containment), or from the point record at its
    depth (R6), or (None, None)."""
    if not iv or iv.get("state") not in FROZEN_STATES:
        return None, None
    row = iv.get("row") or {}
    given = row.get("ice_description_as_given") or row.get("description_as_given")
    src = (row.get("source_locator") or "").split(":")[0]
    txt = f"{src}: {given}"[:500] if given else (src or None)
    if iv["state"] in ("frozen", "partially_frozen") and SEASONAL_WORDING.search(" ".join(x for x in (row.get("ice_description_as_given"),
                                                                                                     row.get("description_as_given")) if x)):
        return "unknown", f"seasonal frost: {txt}"[:500]                  # (verification round 6, 2026-10-29)
    return iv["state"], txt


# (source-complete review, 2026-10-27, repository_002) a Yukon borehole merged into a PIN-only borehole: the PIN layer positions of these holes sit ~800 m from the
# Yukon ones (17500T32 790 m, T24 826 m: a systematic offset of the layer), while the Yukon latitude/longitude agrees with its own NAD83 UTM to
# a few metres. The sampling feature then takes the Yukon position (two fields of the Yukon row agree; the PIN radius is a 1000 m convention);
# the PIN position stays in the PIN occurrence. The stale 'known only from the PIN layer' wording of the note is corrected for every merge.
UTM_CONFIRM_M = 20.0
PIN_ONLY_NOTE = "borehole known only from the PIN layer"
POS_MARK = "(SC 2026-10-27) position from the Yukon Permafrost Database"


def adopt_yukon_position(loc, e_pos):
    """True when a merged borehole should take the Yukon position: the Yukon lat/lon is confirmed by its UTM (<= 20 m), the existing radius
    is larger than the Yukon one and the two positions are further apart than the Yukon radius."""
    if not loc or not loc.get("utm_used") or loc.get("conflict_m") is None or loc["conflict_m"] > UTM_CONFIRM_M or not e_pos:
        return False
    la, lo, unc = e_pos
    if la is None or lo is None or unc is None or unc <= loc["unc"]:
        return False
    return ca.haversine_m(loc["lat"], loc["lon"], la, lo) > loc["unc"]


def lon_txt(lo):
    return f"{lo:.6f}"


def apply_sf_updates(con, updates):
    """ (source-complete review, 2026-10-27) Applies the merged-borehole corrections to sampling features already in the database (the bundle loader only
    appends): the Yukon position (lat, lon, geom, radius; the site too when it holds only this feature) and the note. Idempotent: a note
    that already carries the mark is not changed again. Returns the number of features changed."""
    from gidb import gpkg
    n = 0
    for u in updates:
        r = con.execute("SELECT note, site_id FROM sampling_feature WHERE sf_id = ?", (u["sf_id"],)).fetchone()
        if r is None:
            continue
        note, site_id = r[0] or "", r[1]
        new = note
        if PIN_ONLY_NOTE in new:
            new = new.replace(PIN_ONLY_NOTE, f"borehole of the PIN layer, also in the Yukon Permafrost Database geotechnical export (site {u['site']}, "
                                             "merged; SC 2026-10-27)")
        p = u.get("position")
        if p and POS_MARK not in note:
            new = (new + "; " if new else "") + p["note"]
            geom = gpkg.point_blob(p["lon"], p["lat"])
            con.execute("UPDATE sampling_feature SET lat = ?, lon = ?, geom = ?, location_accuracy_code = ?, location_uncertainty_m = ?, "
                        "uncertainty_basis = ?, coords_as_given = ? WHERE sf_id = ?",
                        (p["lat"], p["lon"], geom, p["acc"], p["unc"], p["basis"], p["coords"], u["sf_id"]))
            if con.execute("SELECT COUNT(*) FROM sampling_feature WHERE site_id = ?", (site_id,)).fetchone()[0] == 1:
                con.execute("UPDATE site SET lat = ?, lon = ?, geom = ?, location_accuracy_code = ?, location_uncertainty_m = ?, uncertainty_basis = ?, "
                            "coords_as_given = ? WHERE site_id = ?", (p["lat"], p["lon"], geom, p["acc"], p["unc"], p["basis"], p["coords"], site_id))
        if new != note:
            con.execute("UPDATE sampling_feature SET note = ? WHERE sf_id = ?", (new[:4000], u["sf_id"]))
            n += 1
    con.commit()
    return n


def check_helpers():
    """Problems (list of text) when canada_adapter.py no longer offers what this script uses."""
    bad = [f"canada_adapter.{n} is missing" for n in HELPER_NAMES + tuple(HELPER_CONTRACT) if not hasattr(ca, n)]
    for fn, params in HELPER_CONTRACT.items():
        f = getattr(ca, fn, None)
        if f is None:
            continue
        have = set(inspect.signature(f).parameters)
        miss = [p for p in params if p not in have]
        if miss:
            bad.append(f"canada_adapter.{fn} has no parameter(s) {miss}")
    return bad


# ================================================================================================================
# small helpers
# ================================================================================================================
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")      # 'END HOLE@4.6m' (3,000+ soil notes use '@' for 'at') is not an address
MASK = "[e-mail address not loaded]"
num = ca.fnum
_bal = ca._bal


LEAD_DOT = re.compile(r"^[-+]?\.\d+$")


def yk_value(raw):
    """parse.parse_value plus the one number form it lacks: no leading zero ('.5', '-.5'; the Oracle export prints 0.5 so). 627 cells of the
    export (260 moisture, 202 gravel, 35 sand, 9 clay, 121 temperature) are written like that; the string itself stays as printed."""
    pv = parse.parse_value(raw)
    if pv["value_num"] is None and pv["censoring"] == "none" and pv["value_low"] is None and LEAD_DOT.match(pv["value_as_given"] or ""):
        pv["value_num"], pv["value_text"] = float(pv["value_as_given"]), None
    return pv


NO_DATA_CODES = {"MOISTURE": {"999.9", "999.90"}}     # (verification round 6, 2026-10-29) cells of PF_GEOTECH_TESTING that are no-data codes, not results


def yk_loadable(raw, var=None):
    """True when a source cell is a result (number, range, censored value) as this loader reads it."""
    raw = (raw or "").strip()
    if not raw:
        return False
    pv = yk_value(raw)
    return pv["value_num"] is not None or pv["censoring"] != "none" or pv["value_low"] is not None


def add_value(b, *, raw, **kw):
    """ca.add_measurement, then value_num from yk_value for the numbers the project's parser leaves as text (value_as_given is untouched)."""
    m = ca.add_measurement(b, SRC_ID, raw=raw, **kw)
    if m is not None and m["value_num"] is None and m["censoring"] == "none" and m["value_low"] is None:
        pv = yk_value(raw)
        if pv["value_num"] is not None:
            m["value_num"], m["value_text"] = pv["value_num"], None
    return m


def mask(s):
    return EMAIL.sub(MASK, s) if s else s


BUSINESS = re.compile(r"(?i)\b(ltd|inc|corp|co|drilling|contract\w*|holdings|construction|sales|moters|motors|backhoe|exploration|services|"
                      r"enterprises|associates|ass|consult\w*|engineering|geotech\w*|excavating|trucking|mining|resources|group|limited)\b|&|/")
PERSON = re.compile(r"^(?:[A-Z]\.\s?){1,2}[A-Z][a-z'’-]+$")          # 'J.Magun', 'K. Berdoe': initials and a surname, nothing else
# the CONTRACTOR values of the 2025-09-21 export that are a person's name (reviewed one by one, 2026-10-15); everything else is a company
PERSON_NAMES = {"J.Magun", "K. Berdoe", "Ken Berdoe", "Ken Roberts", "Ivan Thompson"}
PERSON_MARK = "[personal name removed]"


def contractor_text(v):
    """CONTRACTOR as given, unless it is only a person's name ('J.Magun', 'Ken Roberts'): authors' decision 8 (2026-10-13), company names stay."""
    s = (v or "").strip()
    return PERSON_MARK if s and (s in PERSON_NAMES or (PERSON.match(s) and not BUSINESS.search(s))) else v


def vrb(table, row, skip=()):
    """Verbatim non-empty cells of a row as {header: text}; personal columns are not loaded, e-mail addresses are replaced, and a CONTRACTOR
    that is only a person's name is replaced by a marker."""
    sk = tuple(skip) + tuple(PERSONAL_COLS)
    out = {k: mask(v) for k, v in table.verbatim(row, skip=sk).items()}
    if "CONTRACTOR" in out:
        out["CONTRACTOR"] = contractor_text(out["CONTRACTOR"])
    return out


class YTable(ca.Table):
    """A CSV of the export as a ca.Table. The files start with a blank line; rowno is the number of the data row (blank lines and
    the header excluded), the same convention as the tab-delimited Open File tables."""

    def __init__(self, name, data):
        text = ca.decode(data)
        rows = list(csv.reader(io.StringIO(text)))
        while rows and not any(c.strip() for c in rows[0]):
            rows.pop(0)
        self.path, self.name = Path(name), name
        self.unavailable = None
        if not rows:
            self.header, self.index, self.n_cols, self.malformed, self.short, self.rows, self.rowno = [], {}, 0, 0, 0, [], []
            return
        first = rows[0]
        if len(first) < 2 or not all(re.fullmatch(r"[A-Z][A-Z0-9_]*", c.strip()) for c in first if c.strip()):
            # an Oracle error message (the export of PF_PLAS_LIMIT) is not a table
            self.unavailable = " | ".join(" ".join(r).strip() for r in rows[:6] if any(c.strip() for c in r))[:300]
            self.header, self.index, self.n_cols, self.malformed, self.short, self.rows, self.rowno = [], {}, 0, 0, 0, [], []
            return
        self.header = [h.strip() for h in first]
        self.index = {}
        for j, h in enumerate(self.header):
            self.index.setdefault(ca.canon(h), j)
        self.n_cols = len(self.header)
        self.malformed = sum(1 for r in rows[1:] if len(r) > self.n_cols)
        self.short = sum(1 for r in rows[1:] if 0 < len(r) < self.n_cols)
        self.rows = [(r + [""] * self.n_cols)[:self.n_cols] for r in rows[1:] if any(c.strip() for c in r)]
        self.rowno = list(range(1, len(self.rows) + 1))


    @classmethod
    def empty(cls, name):
        """Stand-in for a table the zip does not contain (every read gives no rows and no column)."""
        t = cls.__new__(cls)
        t.path, t.name, t.unavailable = Path(name), name, "table not in the zip"
        t.header, t.index, t.n_cols, t.malformed, t.short, t.rows, t.rowno = [], {}, 0, 0, 0, [], []
        return t


class Export:
    """The zip, read in place."""

    def __init__(self, path):
        self.path = Path(path)
        self.z = zipfile.ZipFile(self.path)
        self.names = {n.upper(): n for n in self.z.namelist()}
        self.sha256 = ca.digest(self.path, "sha256")
        self.readme = self.z.read(self.names["README.TXT"]).decode("utf-8", "replace").strip() if "README.TXT" in self.names else ""
        self.cache = {}

    def table(self, name):
        if name not in self.cache:
            member = self.names.get(name + ".CSV")
            self.cache[name] = YTable(name + ".CSV", self.z.read(member)) if member else None
        return self.cache[name]

    def raw_rows(self, name):
        """The CSV re-read with the csv module alone (spot checks): the data rows, blank lines skipped, header first."""
        text = ca.decode(self.z.read(self.names[name + ".CSV"]))
        rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
        return rows


# ================================================================================================================
# dates
# ================================================================================================================
def yk_date(s):
    """(ISO date, problem) from '22-OCT-88 12.00.00 AM' (Oracle two-digit years: 00-25 = 20xx, 26-99 = 19xx; the export is of 2025).
    Dates before 1940 are not believed (a two-digit '31' is 1931 or a typing error): None and a problem text."""
    s = (s or "").strip()
    if not s:
        return None, None
    tok = s.split()[0]
    d = ca.iso_date(tok, pivot=26)
    if d is None:
        return None, f"date '{s}' not readable"
    if int(d[:4]) < 1940 or int(d[:4]) > 2025:
        return None, f"date '{s}' read as {d}: outside 1940-2025, not loaded as a date"
    return d, None


# ================================================================================================================
# ice codes and the wording of the descriptions -> frozen state
# ================================================================================================================
ICE_SYMBOLS = {"x": "X", "f": "F", "fx": "FX", "n": "N", "nf": "Nf", "nb": "Nb", "nbn": "Nbn", "nbe": "Nbe", "v": "V", "vx": "Vx",
               "vc": "Vc", "vr": "Vr", "vs": "Vs", "ice": "ICE"}
ICE_MEANING = {"X": "Material not frozen", "F": "Material frozen - type unknown", "FX": "Material partially frozen - type unknown",
               "N": "Ice not visible", "Nf": "Ice not visible - poorly bonded", "Nb": "Ice not visible - well bonded",
               "Nbn": "Ice not visible - well bonded - no excess ice", "Nbe": "Ice not visible - well bonded - excess ice",
               "V": "Visible ice", "Vx": "Visible ice - individual ice crystals or inclusions", "Vc": "Visible ice - ice coating on particles",
               "Vr": "Visible ice - random or irregular orientations", "Vs": "Visible ice - stratified or oriented ice", "ICE": "Ice"}


def parse_ice_code(text, nrc):
    """Reads the ICE_CODE field (codes of PF_GR_ICE_DESC, several separated by commas; the data also use '.', blanks, '-', any case,
    'ICE + silt'). dict(as_given, symbols, unknown, soil, state, code, targets, relation, note) or None when empty."""
    t = (text or "").strip()
    if not t:
        return None
    toks = re.findall(r"[A-Za-z]+|\+", t)
    syms, unknown, soil = [], [], []
    i = 0
    while i < len(toks):
        tk = toks[i]
        low = tk.lower()
        if low == "ice" and i + 2 < len(toks) and toks[i + 1] == "+":
            if "ICE+" not in syms:
                syms.append("ICE+")
            soil.append(toks[i + 2])
            i += 3
            continue
        if low in ICE_SYMBOLS:
            s = ICE_SYMBOLS[low]
            if s not in syms:
                syms.append(s)
        elif tk != "+":
            unknown.append(tk)
        i += 1
    real = [s for s in syms if s not in ("X", "F", "FX")]
    if not syms:
        state = None
    elif "X" in syms:
        state = "unfrozen" if (syms == ["X"] and not unknown) else None        # X together with anything else contradicts itself
    elif "FX" in syms:
        state = "partially_frozen" if (not real and "F" not in syms) else None
    else:
        state = "frozen"                                                        # F, N, Nf, Nb, Nbn, Nbe, V*, ICE: frozen ground
    targets, rels = [], []
    for s in real:
        key = "ICE + soil type" if s == "ICE+" else s
        if s in nrc.single:
            tg, rl = nrc.single[s]
            targets += [x for x in tg.split("|") if x and x not in targets]
            rels.append(rl)
        elif key in nrc.sym:
            row = nrc.sym[key]
            targets += [x for x in row["target"].split("|") if x and x not in targets]
            rels.append(row["relation"])
    rel = rels[0] if len(rels) == 1 else ("lossy" if rels else "no-equivalent")
    if len(real) > 1:
        rel = "lossy"
    code = targets[0] if (len(real) == 1 and len(targets) == 1) else None
    meaning = "; ".join(f"{s} = {ICE_MEANING.get(s, 'ICE + soil type' if s == 'ICE+' else s)}" for s in syms)
    note = (f"{ca.NRC_SCHEME} (PF_GR_ICE_DESC): '{t}' -> {meaning or 'no known symbol'}; cryostructure targets "
            f"{'|'.join(targets) or 'none'} ({rel})" + (f"; unrecognised text kept verbatim: {', '.join(unknown)}" if unknown else "") +
            (f"; soil named with the ice: {', '.join(soil)}" if soil else ""))
    return {"as_given": t, "symbols": syms, "unknown": unknown, "soil": soil, "state": state, "code": code, "targets": targets,
            "relation": rel, "note": note}


_DASH = str.maketrans({"–": "-", "—": "-", "−": "-", " ": " "})
WHEN_THAWED = re.compile(r"\b(?:when|once|if|after|upon|on)\s+(?:being\s+)?(?:thawed|thawing|thaws?|melted|melting|melts?)\b")
UNFROZEN_RX = re.compile(r"(?<![a-z-])(?:unfrozen|un-frozen|non-?\s?frozen|not\s+frozen|not\s+yet\s+frozen|thawed|thaw)\b")
FROZEN_RX = re.compile(r"(?<![a-z-])frozen\b")
HEDGE_RX = re.compile(r"\b(?:probably|possibly|likely|unlikely|may\s+be|might|perhaps|appears?|apparently|suspected|assumed|inferred|"
                      r"uncertain|presumed|questionable)\b|\?")
PARTLY_RX = re.compile(r"(?:(?:partially|partly)\s+|semi[-\s]?)frozen")
MIXED_RX = re.compile(r"(?<![a-z])part\s+frozen|frozen\s*(?:and|/|&|or)\s*(?:un|non)-?frozen|(?:un|non)-?frozen\s*(?:and|/|&|or)\s*frozen|"
                      r"frozen\s+lenses|(?:un|non)-?frozen\s+(?:lenses|zones?|layers?|pockets?|between|zone|sections?)|"
                      r"frozen\s+(?:layers?|zones?|pockets?|lumps?|seams?|inclusions?)")
# a depth named in the text: a number after below / above / from / to / at / @ / ~ (grain sizes in mm or cm and percentages are not depths), or a number in m / ft
QUAL_RX = re.compile(r"(?:\b(?:below|above|from|until|till|between|starting|beginning|down\s+to|up\s+to|to|at|@)\s*(?:approx\w*\s*|about\s*|~)?|~|\bapprox\w*\s*)"
                     r"(\d+(?:\.\d+)?)\s*([a-z]*)")
UNIT_RX = re.compile(r"(\d+(?:\.\d+)?)\s*(m|ft|feet|metres?|meters?|')(?![a-z])")
BELOW_RX = re.compile(r"(?<![a-z-])frozen\b[^0-9]{0,40}?\b(?:below|from|starting\s+at|at)\s+~?\s*(\d+(?:\.\d+)?)\s*(?:m\b)?")
NEAR_BEFORE, NEAR_AFTER = 14, 40                  # characters around a state word in which a named depth makes the statement positional
EXACT_FROZEN = {"frozen", "permafrost", "seasonal frost", "seasonally frozen", "frozen (seasonal frost)", "frozen at surface",
                "frozen, no visible ice", "ice lenses", "ice rich", "ice-rich", "ice rich clay", "frozen lenses observed",
                "very little visible ice", "relatively ice poor", "frozen ground", "frozen soil", "frozen material"}
EXACT_UNFROZEN = {"not frozen", "unfrozen", "thawed", "unfrozen material", "material not frozen", "no frost", "not frozen ground"}
EXACT_PARTIAL = {"partially frozen", "partly frozen"}
NO_PF_RX = re.compile(r"\bno\s+(?:sign\s+of\s+|evidence\s+of\s+)?(?:permafrost|frozen\s+(?:ground|soil|material)|frost|ground\s+ice)\b|"
                      r"\bpermafrost\s+(?:was\s+)?not\s+(?:encountered|observed|present|found|detected)\b|\bnon-?permafrost\b")
NRC_SYMBOL_RX = re.compile(r"(?<![A-Za-z])(?:Nbn|Nbe|Nb|Nf|Vx|Vs|Vr|Vc|ICE)(?![A-Za-z])")
MOIST_RX = re.compile(r"\b(dry|damp|moist|wet|saturated)\b", re.I)
PIT_RX = re.compile(r"test\s*-?\s*pit", re.I)
EXCAVATOR_RX = re.compile(r"excavator|backhoe|back\s*hoe", re.I)
CODES_ONLY = re.compile(r"^(?:(?:nbn|nbe|nb|nf|vx|vc|vr|vs|ice|n|v)\b[\s,;/.&+-]*(?:trace|\d+(?:\.\d+)?\s*(?:-\s*\d+(?:\.\d+)?)?\s*%)?[\s,;/.&+-]*)+$")


def depth_spans(s):
    out = [(m.start(), m.end()) for m in QUAL_RX.finditer(s)
           if m.group(2) not in ("mm", "cm") and not s[m.end(1):m.end(1) + 3].lstrip().startswith("%")]
    return out + [(m.start(), m.end()) for m in UNIT_RX.finditer(s)]


def qualifier_near(s, matches):
    sp = depth_spans(s)
    return any(a < m.end() + NEAR_AFTER and b > m.start() - NEAR_BEFORE for m in matches for a, b in sp)


def text_state(text, top=None, bot=None):
    """(state, why) from a description text: only plain statements count; hedged, positional or mixed wording gives (None, why).
    'not frozen' is not a mention of 'frozen'; a depth named next to the state word ('frozen to 1.3 m', 'unfrozen below 2.0 m') makes the
    statement positional; grain sizes and percentages do not; a note at one depth counts only as 'frozen below <that depth>'."""
    t = (text or "").translate(_DASH).lower()
    t = re.sub(r"\s+", " ", t).strip().lstrip("-* ").strip()
    if not t:
        return None, "empty"
    if t in EXACT_FROZEN:
        return "frozen", "phrase"
    if t in EXACT_UNFROZEN:
        return "unfrozen", "phrase"
    if t in EXACT_PARTIAL:
        return "partially_frozen", "phrase"
    if CODES_ONLY.match(t):
        return "frozen", "ice codes only"
    u = WHEN_THAWED.sub(" ", t)
    if HEDGE_RX.search(u):
        return None, "hedged"
    if MIXED_RX.search(u):
        return None, "mixed or partial"
    zero = top is not None and bot is not None and abs(top - bot) < 1e-9
    un_matches = list(UNFROZEN_RX.finditer(u))
    f_text = UNFROZEN_RX.sub(lambda m: " " * len(m.group(0)), u)
    f_matches = list(FROZEN_RX.finditer(f_text))
    has_f, has_u = bool(f_matches), bool(un_matches)
    partly = list(PARTLY_RX.finditer(f_text))
    if partly:
        if has_u or zero or FROZEN_RX.search(PARTLY_RX.sub(" ", f_text)) or qualifier_near(f_text, partly):
            return None, "mixed or partial"
        return "partially_frozen", "word partially frozen"
    if has_f and has_u:
        return None, "frozen and unfrozen"
    if has_f:
        if zero:
            xs = BELOW_RX.findall(f_text)
            if xs and top is not None and all(abs(float(x) - top) <= 0.05 for x in xs) and len(f_matches) == len(xs):
                return "frozen", "frozen below the depth of the note"
            return None, "note row with other frozen wording"
        if qualifier_near(f_text, f_matches):
            return None, "frozen with a depth qualifier"
        return "frozen", "word frozen"
    if has_u:
        if zero:
            return None, "note row with unfrozen wording"
        if qualifier_near(u, un_matches):
            return None, "unfrozen with a depth qualifier"
        return "unfrozen", "word unfrozen / thawed / not frozen"
    return None, "no state word"


# ================================================================================================================
# locations
# ================================================================================================================
HOLE_TYPES = {"B": ("borehole", "B = borehole (documentation)"), "P": ("borehole", "P = probe hole (documentation)"),
              "TH": ("borehole", "TH = testhole, a shallow borehole (documentation)"), "T": ("pit", "T = testpit (documentation)"),
              "BH": ("borehole", "BH is not in the documentation's list (B, P, T, TH); read as a borehole"),
              "TP": ("pit", "TP is not in the documentation's list (B, P, T, TH); read as a test pit"),
              "SNC": ("borehole", "SNC is not in the documentation's list (B, P, T, TH); sampling feature type borehole by default")}


def yk_location(t, row, start_iso):
    """dict(lat, lon, acc, unc, basis, coords, crs, notes, conflict_m) or (None, reason). Latitude and longitude as given; the UTM position
    (documented as NAD83) only cross-checks them. Where they disagree by more than the class radius the radius becomes the disagreement."""
    g = lambda c: t.get(row, c)
    lat_s, lon_s = g("LATITUDE"), g("LONGITUDE")
    lat, lon = num(lat_s), num(lon_s)
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, "latitude or longitude missing or out of range"
    acq = g("COORD_ACQ")
    key = acq.lower()
    notes = []
    if key in ("gps survey", "dgps", "survey"):
        acc, unc, basis = "gps_survey", 10.0, "inferred_from_method"
        notes.append(f"COORD_ACQ '{acq}' names a survey-grade method but no uncertainty: radius 10 m is the bound of the class (convention, PI to confirm)")
    elif key in ("gps", "avenza"):
        if key == "avenza" or (start_iso and start_iso >= "2000-05-01"):
            acc, unc = "gps_handheld_post_2000", 30.0
        elif start_iso:
            acc, unc = "gps_handheld_pre_2000", 100.0
        else:
            acc, unc = "gps_handheld", 100.0
        basis = "class_default_convention"
        notes.append(f"COORD_ACQ '{acq}': handheld receiver, precision not stated: class default radius {unc:g} m (convention, PI to confirm)")
    else:
        acc, unc, basis = "precise_method_unstated", UNKNOWN_RADIUS_M, "class_default_convention"
        notes.append((f"COORD_ACQ '{acq}' is not a method this script knows; " if acq else "COORD_ACQ is blank (the documentation lists the "
                      "method as an example field only): ") + f"coordinates given to many decimals, accuracy not stated; radius {unc:g} m is the "
                     "vocabulary's class default (convention, PI to confirm)")
    zone, northing, easting = g("UTMZONE"), g("NORTHING"), g("EASTING")
    z = re.sub(r"\D", "", zone)
    e_, n_ = num(easting), num(northing)
    conflict, flag, flag_rule, flag_sev, utm_used = None, None, "location_utm_vs_latlon", "warning", False
    if z and e_ is not None and n_ is not None and 1 <= int(z) <= 60:
        if not (100000 <= e_ <= 900000 and 0 <= n_ <= 9400000):
            flag, flag_rule = (f"the UTM fields (zone {zone}, easting {easting}, northing {northing}) do not hold a UTM position: not used as a cross-check "
                               "of latitude/longitude"), "location_utm_fields_unusable"
        else:
            res = ca.utm_to_latlon(int(z), easting, northing, "NAD83")
            if res:
                utm_used = True
                conflict = ca.haversine_m(lat, lon, res[0], res[1])
                if conflict > 20.0:
                    alt = []                                            # a wrong zone label? the Yukon lies in zones 7-9; try 6-11
                    for zz in range(6, 12):
                        q = ca.utm_to_latlon(zz, easting, northing, "NAD83")
                        if q:
                            alt.append((ca.haversine_m(lat, lon, q[0], q[1]), zz))
                    d_alt, z_alt = min(alt) if alt else (None, None)
                    if d_alt is not None and d_alt <= 5.0:
                        flag, flag_rule, flag_sev = (f"UTM zone {zone} as given puts the UTM position {conflict:.0f} m from latitude/longitude; with zone {z_alt} it "
                                                     f"agrees to {d_alt:.1f} m: the zone label is the error and latitude/longitude is confirmed"), "location_utm_zone_label", "info"
                        conflict = None
                    else:
                        flag = (f"latitude/longitude and the UTM position (zone {zone}, NAD83) are {conflict:.0f} m apart (the two agree to a few metres "
                                "in almost all rows; no other UTM zone reconciles them)")
                        if conflict > unc:
                            acc, unc, basis = "uncertainty_unknown", float(round(conflict, 1)), "inferred_from_conflicting_sources"
                            notes.append(f"radius = the disagreement between latitude/longitude and the UTM position ({conflict:.0f} m: one of the two is wrong, "
                                         "which one is not known); the position as given is loaded")
    utm_txt = f"; UTM zone {zone} northing {northing} easting {easting} (documented as NAD83) also given" if z and northing and easting else ""
    return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": f"{lat_s} {lon_s}",
            "crs": "latitude/longitude in decimal degrees as given (datum not stated by the documentation)" + utm_txt,
            "notes": notes, "conflict_m": conflict, "flag": flag, "flag_rule": flag_rule, "flag_sev": flag_sev, "utm_used": utm_used}, None


def yk_host(usc):
    """host_material_code of an interval from its USC code: only soils, peat, ice and rock; made ground and waste give None."""
    u = (usc or "").strip().upper()
    if not u or re.match(r"^(FILL|ASPH|ASPHALT|TAIL|TAILINGS|WRCK|GARB|RBLE|WATR|UNSP|BTTM|OB)\b", u):
        return None
    return ca.usc_material(usc)[0]


YEAR_ENTERED = re.compile(r"^Year entered: \d{4}$")


def norm_number(x):
    """A sample number without the zero padding of its digit runs: '002' -> '2', 'SA01' -> 'sa1', '0' -> '0'."""
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", (x or "").strip().lower())


# ================================================================================================================
# documented columns -> variables (PF_GEOTECH_TESTING: 'Geotechnical data fields, Dec 2021')
# ================================================================================================================
GEOT_VARS = [  # column, variable, unit as given, method key, wording of the documentation (basis only as stated there)
    ("MOISTURE", "water_content_gravimetric_dry", "%", "moisture", "gravimetric moisture content expressed as a percent of the dry weight"),
    ("BULK_DENSITY", "wet_bulk_density", "kg/m3", "density", "density of the sample at in situ (natural) moisture content (the documentation prints kg/m3 with a superscript)"),
    ("DRY_DENSITY", "dry_bulk_density", "kg/m3", "density", "density of the sample after drying (kg/m3)"),
    ("GS", "specific_gravity", None, "density", "specific gravity of the sample"),
    ("LL", "liquid_limit", "%", "atterberg", "liquid limit, based on Atterberg limits testing: the water content at which soil starts to exhibit plastic behaviour"),
    ("PL", "plastic_limit", "%", "atterberg", "plastic limit, based on Atterberg limits testing: the water content at which a soil starts to break apart and crumble when rolled"),
    ("GRAVEL", "gravel_fraction", "%", "grain", "percent gravel by weight of specimen (greater than #4 size sieve or 4 mm)"),
    ("SAND", "sand_fraction", "%", "grain", "percent sand by weight of specimen (from #4 to #200 size sieve or from 4 to 0.075 mm)"),
    ("SILT", "silt_fraction", "%", "grain", "percent silt by weight of specimen (from #200 to 2 micron sieve or from 0.075 to 0.002 mm)"),
    ("CLAY", "clay_fraction", "%", "grain", "percent clay by weight of specimen (less than 2 micron or 0.002 mm)"),
    ("FINES", "fines_fraction_uscs", "%", "grain", "percent fines, reported instead of silt when no hydrometer was run (passing the #200 sieve, "
                                                  "< 0.075 mm; R3-01)"),
    ("ORGANICS", "organic_matter_content", "%", "organic", "percent organic matter content (the documentation states no mass basis)"),
]
GEOT_VERBATIM = ("PI", "D50", "SOLUABLE_SULPH", "SALINITY")      # no variable that fits: kept in the occurrence, tallied (FINES loaded since R3-01)
# (R3-01, R3-02) GRAVEL / SAND are the USCS classes (documentation: '#4 size sieve', '#4 to #200 size sieve or from 4 to 0.075 mm'):
# gravel_fraction_uscs / sand_fraction_uscs. SILT with CLAY and FINES blank and GRAVEL + SAND + SILT = 100 (blanks 0; 9,289 of the 9,379
# such cells) is silt + clay, the case the documentation describes ('If hydrometers have not been completed on the sample, then % Fines
# should be reported instead of % Silt'): fines_fraction_uscs; the same for CLAY alone. The rule is ca.grain_classes (shared with the GSC
# Open Files). silt_fraction / clay_fraction stay where both are given.
GRAIN_BASE = {"GRAVEL": "gravel_fraction", "SAND": "sand_fraction", "SILT": "silt_fraction", "CLAY": "clay_fraction"}
YK_METHODS = {
    "visual": ("visual_cryostratigraphic_description", "Visual description of frozen ground (NRC / ASTM D4083 codes; visual estimate of ice content, percent by volume)",
               "PF_PERMAFROST_DESC: 'PERCENT ICE - Visual estimate of ice content, recorded in percent by volume'; ICE CODE: ground ice codes based on Pihlainen and Johnston (1963) and ASTM D4083-89(2016)"),
    "moisture": (None, "Gravimetric moisture content, % of dry weight (technique not named in the documentation)",
                 "Documentation: 'The gravimetric moisture content expressed as a percent of the dry weight.' Oven drying is not stated."),
    "grain": (None, "Grain-size results, % by weight of specimen (sieve, hydrometer or both not named)",
              "Documentation: 'Record of results from sieve testing in percent; Gravel + Sand + Silt + Clay (or Fines) should total 100 %'; without a hydrometer % Fines is reported instead of Silt and Clay."),
    "atterberg": ("atterberg_limits_test", "Atterberg limits (liquid limit, plastic limit)", "Documentation: 'based on Atterberg limits testing'."),
    "density": (None, "Soil density or specific gravity as reported (method not named)", "Documentation: bulk density at in situ moisture, dry density after drying, specific gravity of the sample."),
    "organic": (None, "Organic matter content, % (basis and method not stated)", None),
    "temperature": (None, "Ground temperature at the time of investigation (instrument not stated)",
                    "Documentation: 'Temperature measurement at the time of investigation, in degrees Celsius'."),
}
TYPE_DEVICE = {"CC": "crrel_core", "CRREL": "crrel_core"}      # PF_METHOD 'CC = CRREL Core'; 'CRREL' names the same barrel; the other TYPE codes stay verbatim

# ================================================================================================================
# record builders
# ================================================================================================================
class YBundle(ca.Bundle):
    def qc(self, kind, eid, rule, msg, severity="warning"):
        return self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid, "rule": rule,
                                     "severity": severity, "message": msg, "status": "open", "raised_by": RAISED_BY, "raised_on": TODAY})


def yk_occurrence(b, kind, eid, locator, *, label=None, lat=None, lon=None, elev=None, date=None, extra=None, note=None, match=None):
    oid = ids.stable("occ", kind, eid, SRC_ID, locator)
    b.add("occurrence", {"occurrence_id": oid, "entity_kind": kind, "entity_id": eid, "source_id": SRC_ID, "source_locator": locator,
                         "label_as_given": label, "lat_as_given": lat, "lon_as_given": lon, "elevation_as_given": elev,
                         "date_as_given": date, "extra_as_given": ca.jdump(extra) if extra else None, "match_assertion_id": match,
                         "note": note})
    return oid


def assertion(b, kind, a_id, b_id, relation, confidence, evidence, conflict=None):
    aid = ids.stable("asr", kind, a_id, b_id, relation)
    b.add("identity_assertion", {"assertion_id": aid, "entity_kind": kind, "a_id": a_id, "b_id": b_id, "relation": relation,
                                 "confidence": confidence, "evidence": ca.jdump(evidence), "conflict_note": conflict,
                                 "asserted_by": RAISED_BY, "asserted_on": TODAY})
    return aid


GROUPS = {"water_content_gravimetric_dry": "moisture", "water_content_gravimetric_wet": "moisture", "ice_content_unspecified": "moisture",
          "gravel_fraction": "gravel", "sand_fraction": "sand", "silt_fraction": "silt", "clay_fraction": "clay", "liquid_limit": "liquid_limit",
          "plastic_limit": "plastic_limit", "specific_gravity": "specific_gravity", "gravel_fraction_uscs": "gravel", "sand_fraction_uscs": "sand"}


def same_day(a, b):
    """Two ISO dates agree: equal when both give the day, the same month when one of them has month precision only (YYYY-MM)."""
    if len(a) == 10 and len(b) == 10:
        return a == b
    return len(a) >= 7 and len(b) >= 7 and a[:7] == b[:7]


def group_of(var, locator):
    """Laboratory group of an existing measurement for the identity fingerprint. fines_fraction_uscs (R3-01) is compared with the Yukon column
    it was printed in at the source (SILT or CLAY of the GSC / PIN tables), because the Yukon side compares raw columns."""
    if var == "fines_fraction_uscs":
        col = (locator or "").rsplit("column", 1)[-1].lower()
        return "clay" if "clay" in col else "silt" if "silt" in col else None
    return GROUPS.get(var)
GROUP_TOL = {"moisture": 0.011, "gravel": 0.011, "sand": 0.011, "silt": 0.011, "clay": 0.011, "liquid_limit": 0.051, "plastic_limit": 0.051,
             "specific_gravity": 0.0051}
COL_GROUP = {"MOISTURE": "moisture", "GRAVEL": "gravel", "SAND": "sand", "SILT": "silt", "CLAY": "clay", "LL": "liquid_limit",
             "PL": "plastic_limit", "GS": "specific_gravity"}
EPS = 1e-9
FRACTIONS = ("gravel", "sand", "silt", "clay")


class Loader:
    def __init__(self, rn, ex, C, db):
        self.rn, self.ex, self.C, self.con = rn, ex, C, db
        self.T, self.absent = {}, []
        for n in HEADERS_OF_TABLES:
            tb = ex.table(n)
            if tb is None:
                tb = YTable.empty(n + ".CSV")
                self.absent.append(n)
            self.T[n] = tb
        self.nrc = rn.nrc
        self.ecache = {}
        self.weak, self.weak_conflict = [], 0        # identity candidates that are listed but not asserted (see plan_matches)
        self.unloaded_sites = set()                  # PF_LOCATIONS rows that could not become a sampling feature (children skipped)
        self.scope = None                            # set of SITE_IDs loaded (None = every row of PF_LOCATIONS)
        self.meth = {}
        if self.T["PF_METHOD"] is not None and not self.T["PF_METHOD"].unavailable:
            t = self.T["PF_METHOD"]
            self.meth = {t.get(r, "CODE"): t.get(r, "SAMPLE_TYPE") for r in t.rows}
        self.by = {n: defaultdict(list) for n in ("PF_SAMPLE", "PF_GEOTECH_TESTING", "PF_SOIL_DESC", "PF_PERMAFROST_DESC",
                                                   "PF_PERMAFROST_TESTING") + SIDE_TABLES}
        for n, d in self.by.items():
            t = self.T[n]
            if t is None or t.unavailable:
                continue
            for rowno, row in zip(t.rowno, t.rows):
                d[t.get(row, "SITE_ID")].append((rowno, row))
        self.sf_updates = []             # (source-complete review, 2026-10-27) merged PIN boreholes: position / note corrections, applied after the bundle loads
        self.plan = {}                   # site -> identity decision (see plan_matches)
        self.sites_done = set()
        self.link_stats = Counter()
        self.sample_resolution = Counter()
        self.state_stats = Counter()
        # DRY_DENSITY (20 values, all of project KZK_TP-96, 1965-2260 kg/m3): the same dry density, moisture and grain sizes are printed
        # for samples of different test pits (2185 / 6.5 % / 18.3-45.1-36.6 in four pits): a laboratory result of a composite (probably
        # a Proctor maximum dry density and optimum moisture) copied to each sample, not an in-situ dry density (audit 2026-10-16)
        self.dry_groups = defaultdict(set)
        tt0 = self.T["PF_GEOTECH_TESTING"]
        if tt0 is not None and not tt0.unavailable:
            for row in tt0.rows:
                if tt0.get(row, "DRY_DENSITY"):
                    self.dry_groups[self.dry_key(tt0, row)].add(tt0.get(row, "SITE_ID"))

    @staticmethod
    def dry_key(tt, row):
        return tuple(tt.get(row, c) for c in ("DRY_DENSITY", "MOISTURE", "GRAVEL", "SAND", "SILT", "CLAY"))

    # ---------------------------------------------------------------- samples and tests of one borehole
    def site_samples(self, site, count=True):
        """(samples, test_map, ptest_map): sample dicts (PF_SAMPLE rows first, then samples known only from tests) and the sample of
        every PF_GEOTECH_TESTING / PF_PERMAFROST_TESTING row: rowno -> sample dict (None for a permafrost test with no sample)."""
        ts, tt, tp = self.T["PF_SAMPLE"], self.T["PF_GEOTECH_TESTING"], self.T["PF_PERMAFROST_TESTING"]
        samples, by_num, numberless = [], defaultdict(list), []
        for rowno, row in self.by["PF_SAMPLE"].get(site, []):
            s = {"kind": "pf", "ID": ts.get(row, "ID"), "number": ts.get(row, "SAMPLE_NUMBER"), "top": num(ts.get(row, "TOP_DEPTH")),
                 "bot": num(ts.get(row, "BOT_DEPTH")), "row": row, "rowno": rowno, "tests": [], "ptests": [], "sample_id": None,
                 "interval_id": None, "existing": None, "dup_key": False}
            samples.append(s)
            if s["number"]:
                by_num[s["number"]].append(s)
            else:
                numberless.append(s)
        for lst in by_num.values():
            if len(lst) > 1:
                for s in lst:
                    s["dup_key"] = True
        pseudo = {}

        def resolve(rowno, row, table, tests_key):
            number, top_s = table.get(row, "SAMPLE_NUMBER"), table.get(row, "TOP_DEPTH")
            top = num(top_s)
            cands = by_num.get(number, []) if number else []
            pick, why = None, None
            if not number:
                # a test row without a sample number belongs to the PF_SAMPLE row of this borehole that has no number either and the same top depth,
                # when there is exactly one (the same physical sample printed twice without its number)
                same = [c for c in numberless if top is not None and c["top"] is not None and abs(top - c["top"]) <= 0.005]
                if len(same) == 1:
                    pick, why = same[0], "matched_by_depth_both_without_number"
                else:
                    why = "no_sample_number"
            elif not cands:
                # '002' in the test table, '2' in PF_SAMPLE: the same number without its zero padding, at the same depth, exactly once
                nn = norm_number(number)
                z = [c for c in samples if c["kind"] == "pf" and c["number"] and norm_number(c["number"]) == nn and top is not None
                     and c["top"] is not None and abs(top - c["top"]) <= 0.005]
                if len(z) == 1:
                    pick, why = z[0], "matched_by_number_without_zero_padding_and_depth"
                else:
                    why = "number_not_in_PF_SAMPLE"
            elif len(cands) == 1:
                c = cands[0]
                if top is None or c["top"] is None or abs(top - c["top"]) <= 0.005:
                    pick, why = c, "matched_by_number"
                else:
                    why = "depth_differs_from_the_sample_of_that_number"
            else:
                near = [c for c in cands if top is not None and c["top"] is not None and abs(top - c["top"]) <= 0.005]
                if len(near) == 1:
                    pick, why = near[0], "matched_by_number_and_depth"
                else:
                    why = "number_not_unique_in_PF_SAMPLE"
            if pick is None:
                key = (number, top_s)
                if key not in pseudo:
                    pseudo[key] = {"kind": "test", "ID": None, "number": number, "top": top, "bot": None, "row": None, "rowno": None,
                                   "tests": [], "ptests": [], "sample_id": None, "interval_id": None, "existing": None, "dup_key": False,
                                   "why": why, "key": key}
                    samples.append(pseudo[key])
                pick = pseudo[key]
            return pick, why

        test_map, ptest_map = {}, {}
        if tt is not None and not tt.unavailable:
            for rowno, row in self.by["PF_GEOTECH_TESTING"].get(site, []):
                s, why = resolve(rowno, row, tt, "tests")
                s["tests"].append((rowno, row))
                test_map[rowno] = s
                if count:
                    self.sample_resolution[why] += 1
            # (source-complete review, 2026-10-27, repository_002) samples known only from test rows join the PF_SAMPLE sample whose depth range contains them
            pfs = [c for c in samples if c["kind"] == "pf"]
            free = {id(c) for c in pfs if not c["tests"]}             # PF_SAMPLE samples without a test row of their own (by number)
            for ps in [p for p in samples if p["kind"] == "test" and p["top"] is not None]:
                inside = containing_pf(ps["top"], pfs)
                if len(inside) != 1 or id(inside[0]) not in free:
                    continue
                c = inside[0]
                ti = ints_of(ps["number"])
                if ti and ints_of(c["number"]) != ti and any(o is not c and ints_of(o["number"]) == ti for o in pfs):
                    continue                                           # the test's number names another PF_SAMPLE sample of the hole
                c.setdefault("joined", []).append({"top": ps["top"], "why": ps["why"], "number": ps["number"],
                                                   "rows": [tt.get(r_, "ID") for _n, r_ in ps["tests"]]})
                for n_, r_ in ps["tests"]:
                    c["tests"].append((n_, r_))
                    test_map[n_] = c
                    if count:
                        self.sample_resolution[ps["why"]] -= 1
                        self.sample_resolution["matched_by_depth_containment"] += 1
                samples.remove(ps)
        if tp is not None and not tp.unavailable:
            for rowno, row in self.by["PF_PERMAFROST_TESTING"].get(site, []):
                number = tp.get(row, "SAMPLE_NUMBER")
                top = num(tp.get(row, "TOP_DEPTH"))
                cands = by_num.get(number, []) if number else []
                near = [c for c in cands if top is None or c["top"] is None or abs(top - c["top"]) <= 0.005]
                if len(near) == 1:
                    near[0]["ptests"].append((rowno, row))
                    ptest_map[rowno] = near[0]
                else:
                    ptest_map[rowno] = None
        return samples, test_map, ptest_map

    @staticmethod
    def sample_values(s, tt):
        """{group: value} of the laboratory values of a sample (from every test row); a group with two different values is dropped."""
        vals, bad = {}, set()
        for _rowno, row in s["tests"]:
            for col, grp in COL_GROUP.items():
                v = num(tt.get(row, col))
                if v is None:
                    continue
                if grp in vals and abs(vals[grp] - v) > GROUP_TOL[grp]:
                    bad.add(grp)
                vals.setdefault(grp, v)
        return {g: v for g, v in vals.items() if g not in bad}

    # ---------------------------------------------------------------- intervals of one borehole
    def soil_interval(self, b, fid, rowno, row):
        t = self.T["PF_SOIL_DESC"]
        g = lambda c: t.get(row, c)
        ident, top, bot = g("ID"), num(g("TOP_DEPTH")), num(g("BOT_DEPTH"))
        desc, com, usc, cls, bnd = mask(g("SOIL_DESC")), mask(g("COMMENTS")), g("USC_CODE"), g("CLASS"), g("BOUNDARY")
        thick = top is not None and bot is not None and top < bot
        kind = "lithological_unit" if (thick or (top is not None and bot is not None and top > bot)) else "other"
        st, why = text_state(desc, top, bot) if TEXT_STATE else (None, "text rules off")
        iid = ids.stable("int", fid, "yk_soil", ident)
        loc = f"PF_SOIL_DESC.CSV: row ID={ident} #{rowno}"
        notes = ["PF_SOIL_DESC row" + (" (a note at one depth, not a unit)" if kind == "other" and top is not None and top == bot else "")]
        if bnd:
            notes.append(f"BOUNDARY as given: {bnd}")
        if cls:
            notes.append(f"CLASS as given: {cls}")
        if com:
            notes.append(f"COMMENTS as given: {com}")
        if st:
            notes.append(f"frozen_state '{st}' from the wording of SOIL_DESC ({why})")
            self.state_stats[("soil_desc", st, why)] += 1
        iv = {"interval_id": iid, "sf_id": fid, "interval_kind": kind, "label_as_given": None,
              "description_as_given": (desc + (f" | {com}" if com and not YEAR_ENTERED.match(com) else "")) or None,
              "host_material_code": yk_host(usc), "texture_as_given": f"USC {usc}" if usc else None, "frozen_state": st,
              "source_id": SRC_ID, "source_locator": loc, "note": "; ".join(notes)[:1900]}
        b.add("interval", iv)
        if top is not None and bot is not None and top > bot:
            b.qc("interval", iid, "position_order", f"soil description depth {top} > {bot} (m, as given): no position row loaded")
            self.C.flags["soil_top_gt_bottom"] += 1
        elif top is not None or bot is not None:
            ca.add_depth(b, SRC_ID, interval_id=iid, top=top, bottom=bot)
        return {"iid": iid, "top": top, "bot": bot, "state": st, "kind": kind, "row": iv, "usc": usc}

    def perm_interval(self, b, fid, rowno, row, mids):
        t = self.T["PF_PERMAFROST_DESC"]
        g = lambda c: t.get(row, c)
        ident, top, bot = g("ID"), num(g("TOP_DEPTH")), num(g("BOT_DEPTH"))
        pdesc, com = mask(g("PERMAFROST_DESC")), mask(g("COMMENTS"))
        code = parse_ice_code(g("ICE_CODE"), self.nrc)
        iid = ids.stable("int", fid, "yk_perm", ident)
        loc = f"PF_PERMAFROST_DESC.CSV: row ID={ident} #{rowno}"
        votes = []                                              # (state, basis)
        if code and code["state"]:
            votes.append((code["state"], "ICE_CODE"))
        if TEXT_STATE and not (code and code["state"]):
            for col, txt in (("PERMAFROST_DESC", pdesc), ("COMMENTS", com)):
                st, why = text_state(txt, top, bot)
                if st:
                    votes.append((st, f"{col} wording ({why})"))
                    break
        thaw = num(g("SURFACE_THAW"))
        if thaw is not None and top is not None and abs(thaw - top) <= 0.05 and not (code and code["state"]):
            votes.append(("frozen", "SURFACE_THAW equals the top of the row (documentation: depth where frozen ground is first encountered)"))
        states = {v[0] for v in votes}
        st, basis = None, None
        if len(states) == 1:
            st, basis = votes[0]
        elif len(states) > 1:
            b.qc("interval", iid, "frozen_state_evidence", "ice code, wording and SURFACE_THAW disagree about the frozen state: no state loaded")
            self.C.flags["frozen_state_evidence_disagrees"] += 1
        notes = ["PF_PERMAFROST_DESC row (frozen ground observation; the documentation says seasonal frost may be included)"]
        if code:
            notes.append(code["note"])
        if g("CLASS"):
            notes.append(f"CLASS as given: {g('CLASS')} (the documentation: the classification system used)")
        if thaw is not None:
            notes.append(f"SURFACE_THAW {g('SURFACE_THAW')} m (documentation: depth below ground where frozen ground is first encountered at the time of investigation)")
        if st:
            notes.append(f"frozen_state '{st}' from {basis}")
            self.state_stats[("permafrost_desc", st, basis.split(" (")[0])] += 1
        desc = " | ".join(x for x in (pdesc, com) if x) or None
        icetxt = code["as_given"] if code else (pdesc or None)
        iv = {"interval_id": iid, "sf_id": fid, "interval_kind": "ice_description", "label_as_given": code["as_given"] if code else None,
              "description_as_given": desc, "cryostructure_code": code["code"] if code else None,
              "cryostructure_as_given": code["as_given"] if code else None,
              "ice_description_scheme": ca.NRC_SCHEME if code else None, "ice_description_as_given": icetxt,
              "frozen_state": st, "source_id": SRC_ID, "source_locator": loc, "note": "; ".join(notes)[:1900]}
        b.add("interval", iv)
        if top is not None and bot is not None and top > bot:
            b.qc("interval", iid, "position_order", f"permafrost description depth {top} > {bot} (m, as given): no position row loaded")
            self.C.flags["perm_top_gt_bottom"] += 1
        elif top is not None or bot is not None:
            ca.add_depth(b, SRC_ID, interval_id=iid, top=top, bottom=bot)
        # measurements of the row
        for col, var, unit, mkey, defn, bad_note in (
                ("PERCENT_ICE", "visible_ice_content", "%", "visual", "visual estimate of ice content, recorded in percent by volume", None),
                ("TEMPERATURE", "sample_temperature", "°C", "temperature", "temperature measurement at the time of investigation, in degrees Celsius", None)):
            raw = g(col)
            if not raw:
                continue
            pv = yk_value(raw)
            if not yk_loadable(raw):
                self.C.counts[f"not_a_result_{col}"] += 1
                self.C.skip(f"PF_PERMAFROST_DESC:{col}", 1, "non-numeric text (not a result)")
                continue
            flag, fnote, censor = ("unchecked", None, None)
            if col == "PERCENT_ICE" and pv["value_num"] is not None and (pv["value_num"] < 0 or pv["value_num"] > 100):
                flag, fnote = "questionable", "percent by volume outside 0-100; value kept as given"
            m = add_value(b, subj=("interval_id", iid), var=var, given=f"{col} (PF_PERMAFROST_DESC; {defn})", raw=raw,
                          unit=unit, locator=f'PF_PERMAFROST_DESC.CSV: column "{col}"', loc=loc, occ=None, method=mids[mkey],
                          flag=flag, note=fnote, censor=censor)
            if m:
                self.C.counts[f"measurements_{var}"] += 1
                self.rn.consider_spot(COMP, (m["measurement_id"], "PF_PERMAFROST_DESC", rowno, col, raw))
        return {"iid": iid, "top": top, "bot": bot, "state": st, "kind": "ice_description", "row": iv}

    def permafrost_evidence(self, g, ivs, site, sf_type):
        """(class, reason) of one site, from what the export itself says (audit 2026-10-16: the export holds every geotechnical hole of
        Yukon, not only permafrost ones). Classes: 'frozen_ground' (an ice code, frozen wording, NRC ice symbols in a soil note or a
        PF_PERMAFROST_DESC row that is not 'X = not frozen'); 'absent_stated' (no frozen evidence; the log states unfrozen / thawed / not
        frozen, or 'no permafrost', 'permafrost not encountered'); 'absent_open_pit' (no frozen evidence; a test pit, excavator or backhoe
        hole whose soil log describes the moisture condition of the material: dry, damp, moist, wet, saturated); 'no_information'."""
        st_soil = self.T["PF_SOIL_DESC"]
        texts = [g("COMMENTS")] + [f"{st_soil.get(r, 'SOIL_DESC')} {st_soil.get(r, 'COMMENTS')}" for _, r in self.by["PF_SOIL_DESC"].get(site, [])]
        texts = [x for x in texts if x and x.strip()]
        states = {iv["state"] for iv in ivs if iv["state"]}
        if states & {"frozen", "partially_frozen"}:
            return "frozen_ground", "frozen or partially frozen state recorded (ice code, wording or SURFACE_THAW)"
        if any(iv["kind"] == "ice_description" and iv["state"] != "unfrozen" for iv in ivs):
            return "frozen_ground", "a PF_PERMAFROST_DESC row (documentation: frozen ground observation) that is not 'not frozen'"
        for x in texts:
            lo = NO_PF_RX.sub(" ", UNFROZEN_RX.sub(" ", x.translate(_DASH).lower()))
            if (FROZEN_RX.search(lo) or re.search(r"\bpermafrost\b", lo) or NRC_SYMBOL_RX.search(x)
                    or re.search(r"\bice\b(?![- ]?(?:contact|age|sheet|cap|field|thrust|marginal|wedge cast))", lo)):
                return "frozen_ground", "frozen ground named in the log (hedged or positional wording, or NRC ice symbols)"
        m = next((NO_PF_RX.search(x.lower()) for x in texts if NO_PF_RX.search(x.lower())), None)
        if m:
            return "absent_stated", f"'{m.group(0)}' in the log"
        if "unfrozen" in states:
            return "absent_stated", "the log states unfrozen / thawed / not frozen and nothing frozen"
        pit = sf_type == "pit" or any(PIT_RX.search(x) for x in texts) or bool(EXCAVATOR_RX.search(g("EQUIPMENT") or ""))
        moist = sorted({w.lower() for x in texts for w in MOIST_RX.findall(x)})
        if pit and moist and any(iv["kind"] == "lithological_unit" for iv in ivs):
            return "absent_open_pit", (f"test pit logged to {g('HOLE_DEPTH') or '?'} m with the moisture condition of the material: "
                                       f"{', '.join(moist)}; no frozen ground")
        return "no_information", None

    @staticmethod
    def link_samples(samples, intervals, stats):
        """sample.interval_id: a sample with both depths lies inside the intervals whose frozen state is known. All of them agreeing:
        the narrowest one. Disagreeing (frozen against unfrozen): no link."""
        det = [iv for iv in intervals if iv["state"] and iv["top"] is not None and iv["bot"] is not None and iv["bot"] > iv["top"]]
        # (R6 2026-10-29, repository_334/363) point records (TOP = BOT, or no BOT) of PF_PERMAFROST_DESC ('Vs 20%' at 1.6 m inside sample
        # 1.52-1.83 m of GINT_2788-T5; 'Vs 50-65%' at 2.04 m of GINT_1847-77-22) state the frozen state at their depth: they give the
        # sample's frozen_state (s['state_iv']) when no interval links it; they are not intervals the sample belongs to (interval_id stays empty)
        pts = [iv for iv in intervals if iv["state"] and iv["top"] is not None and (iv["bot"] is None or abs(iv["bot"] - iv["top"]) < 1e-6)]
        if not det and not pts:
            return
        for s in samples:
            if s["existing"] is not None or s["top"] is None or (s["bot"] is not None and s["bot"] < s["top"]):
                continue
            s_bot = s["bot"] if s["bot"] is not None else s["top"]       # (R6) a sample known by one depth (test rows) is a point
            inside = [iv for iv in det if iv["top"] - EPS <= s["top"] and s_bot <= iv["bot"] + EPS]
            if not inside:
                at = [iv for iv in pts if s["top"] - CONTAIN_TOL_M <= iv["top"] <= s_bot + CONTAIN_TOL_M]
                if at and len({iv["state"] for iv in at}) == 1:
                    s["state_iv"] = min(at, key=lambda iv: (abs(iv["top"] - s["top"]), iv["iid"]))["iid"]
                    stats["state_from_a_point_record"] += 1
                    stats["state_from_a_point_record_" + at[0]["state"]] += 1
                elif at:
                    stats["point_records_disagree"] += 1
                else:
                    stats["no_interval_with_a_known_state"] += 1
                continue
            if len({iv["state"] for iv in inside}) > 1:
                stats["intervals_disagree"] += 1
                continue
            best = min(inside, key=lambda iv: (iv["bot"] - iv["top"], iv["iid"]))
            s["interval_id"] = best["iid"]
            stats["linked"] += 1
            stats["linked_" + best["state"]] += 1

    # ---------------------------------------------------------------- identity: is a Yukon borehole one that is already loaded?
    def existing_samples(self, sf):
        """{sample_id: dict(top, bot, vals {group: value}, mids {group: [(measurement_id, value, variable)]})} of an existing sampling
        feature: depth in m, values of the laboratory groups; rows of this source are left out (a second run must decide the same)."""
        if sf in self.ecache:
            return self.ecache[sf]
        out = {}
        k = {"m": 1.0, "cm": 0.01, "mm": 0.001}
        for sid, top, bot, val, unit in self.con.execute(
                "SELECT s.sample_id, p.top, p.bottom, p.value, p.unit FROM sample s LEFT JOIN position p ON p.sample_id = s.sample_id "
                "AND p.axis = 'depth_below_surface' WHERE s.sf_id = ?", (sf,)):
            f = k.get(unit)
            if f is None:
                continue
            t0, b0 = (top if top is not None else val), (bot if bot is not None else val)
            out[sid] = {"id": sid, "top": None if t0 is None else t0 * f, "bot": None if b0 is None else b0 * f, "vals": {},
                        "mids": defaultdict(list)}
        for sid, mid, var, v, mloc in self.con.execute(
                "SELECT m.sample_id, m.measurement_id, m.variable_code, m.value_num, m.source_locator FROM measurement m JOIN sample s ON s.sample_id = m.sample_id "
                "WHERE s.sf_id = ? AND m.source_id <> ? AND m.value_num IS NOT NULL AND m.statistic = 'value'", (sf, SRC_ID)):
            grp = group_of(var, mloc)
            if grp and sid in out:
                out[sid]["vals"].setdefault(grp, v)
                out[sid]["mids"][grp].append((mid, v, var))
        self.ecache[sf] = out
        return out

    def existing_occurrence(self, kind, eid):
        """An occurrence of the entity from the NRCan PIN or a GSC Open File (the original the Yukon record is tied to)."""
        like = " OR ".join("source_id LIKE ?" for _ in MATCH_SOURCE_PREFIXES)
        r = self.con.execute(f"SELECT occurrence_id FROM occurrence WHERE entity_kind = ? AND entity_id = ? AND ({like}) "
                             "ORDER BY occurrence_id LIMIT 1", (kind, eid) + tuple(p + "%" for p in MATCH_SOURCE_PREFIXES)).fetchone()
        return r[0] if r else None

    def existing_intervals(self, sf):
        """[(interval_id, interval_kind, top, bottom)] of an existing sampling feature (depth in m), rows of this source left out."""
        k = {"m": 1.0, "cm": 0.01, "mm": 0.001}
        out = []
        for iid, kind, top, bot, val, unit in self.con.execute(
                "SELECT i.interval_id, i.interval_kind, p.top, p.bottom, p.value, p.unit FROM interval i JOIN position p ON p.interval_id = i.interval_id "
                "AND p.axis = 'depth_below_surface' WHERE i.sf_id = ? AND i.source_id <> ?", (sf, SRC_ID)):
            f = k.get(unit)
            if f is None:
                continue
            t0, b0 = (top if top is not None else val), (bot if bot is not None else val)
            if t0 is not None and b0 is not None:
                out.append((iid, kind, t0 * f, b0 * f))
        return out

    def plan_matches(self):
        """self.plan[site]: {'relation': 'merge' | 'probable', 'sf_id', 'confidence', 'dist', 'evidence', 'conflict', 'smap'} against the boreholes
        of the NRCan PIN and the GSC Open Files that are already in the database. Evidence: a sample of the same depth with the same
        laboratory values (at least two, none different), the same day, the same hole depth, a position within the combined uncertainty.
        certain = sample fingerprint + same day + same hole depth + nothing contradicting: merged (no second copy). probable = fingerprint
        and one of the two: both boreholes stay, a same_as assertion joins them. A borehole of the database is merged with at most one."""
        self.ecache = {}
        t, tt = self.T["PF_LOCATIONS"], self.T["PF_GEOTECH_TESTING"]
        pts = []
        for rowno, row in zip(t.rowno, t.rows):
            lat, lon = num(t.get(row, "LATITUDE")), num(t.get(row, "LONGITUDE"))
            if lat is not None and lon is not None:
                pts.append((t.get(row, "SITE_ID"), lat, lon, row))
        if not pts or tt is None:
            return
        lo_lat, hi_lat = min(p[1] for p in pts) - 0.1, max(p[1] for p in pts) + 0.1
        lo_lon, hi_lon = min(p[2] for p in pts) - 0.1, max(p[2] for p in pts) + 0.1
        like = " OR ".join("o.source_id LIKE ?" for _ in MATCH_SOURCE_PREFIXES)
        feats = {}
        grid = defaultdict(list)
        CELL = 0.02
        for sf, la, lo, unc, label, d0, d1, ln in self.con.execute(
                f"SELECT f.sf_id, COALESCE(f.lat, s.lat), COALESCE(f.lon, s.lon), COALESCE(f.location_uncertainty_m, s.location_uncertainty_m, 0), "
                f"f.label_as_given, f.date_start, f.date_end, f.total_length_m FROM sampling_feature f JOIN site s ON s.site_id = f.site_id "
                f"WHERE EXISTS (SELECT 1 FROM occurrence o WHERE o.entity_kind = 'sampling_feature' AND o.entity_id = f.sf_id AND ({like})) "
                f"AND COALESCE(f.lat, s.lat) BETWEEN ? AND ? AND COALESCE(f.lon, s.lon) BETWEEN ? AND ?",
                tuple(p + "%" for p in MATCH_SOURCE_PREFIXES) + (lo_lat, hi_lat, lo_lon, hi_lon)):
            feats[sf] = (la, lo, unc, label, d0, d1, ln)
            grid[(int(math.floor(la / CELL)), int(math.floor(lo / CELL)))].append(sf)
        self.C.counts["identity_candidates_boreholes_of_nrcan_pin_and_gsc_in_the_area"] = len(feats)
        if not feats:
            return
        found = []
        for site, lat, lon, row in pts:
            ci, cj = int(math.floor(lat / CELL)), int(math.floor(lon / CELL))
            cands = []
            for i in range(ci - 1, ci + 2):
                for j in range(cj - 2, cj + 3):
                    cands += grid.get((i, j), ())
            if not cands:
                continue
            ys, test_map, _pm = self.site_samples(site, count=False)
            ys = [s for s in ys if s["tests"] and s["top"] is not None]
            if not ys:
                continue
            ydates = [d for d in (yk_date(t.get(row, "START_DATE"))[0], yk_date(t.get(row, "END_DATE"))[0]) if d]
            yhole = num(t.get(row, "HOLE_DEPTH"))
            if yhole is not None and yhole <= 0:
                yhole = None                                   # 0 is a placeholder in this table
            yunc = UNKNOWN_RADIUS_M
            for sf in cands:
                la, lo, unc, label, d0, d1, ln = feats[sf]
                if ln is not None and ln <= 0:
                    ln = None
                d = ca.haversine_m(lat, lon, la, lo)
                if d > unc + yunc + 500.0:
                    continue
                pairs = self.fingerprints(ys, tt, self.existing_samples(sf))
                if not pairs:
                    continue
                edates = [x for x in (d0, d1) if x]
                # OF 4924 dates with day '01' are stored at month precision ('1973-02': the report's placeholder day); such a date equals a
                # Yukon date of the same month, as the placeholder day '01' did before (R3, 2026-10-23)
                date_equal = any(same_day(a, b_) for a in ydates for b_ in edates)
                full = lambda ds: [x for x in ds if len(x) == 10]
                mon = lambda x: int(x[:4]) * 12 + int(x[5:7])
                date_conflict = bool(full(ydates) and full(edates) and not date_equal and
                                     min(abs(self.days(a) - self.days(b_)) for a in full(ydates) for b_ in full(edates)) > 31)
                part = [(a, b_) for a in ydates for b_ in edates if len(a) >= 7 and len(b_) >= 7 and (len(a) == 7 or len(b_) == 7)]
                if part and not date_equal and min(abs(mon(a) - mon(b_)) for a, b_ in part) > 1:
                    date_conflict = True
                hole_equal = yhole is not None and ln is not None and abs(yhole - ln) <= 0.05
                hole_conflict = yhole is not None and ln is not None and abs(yhole - ln) > 0.5
                if date_conflict or hole_conflict:
                    continue
                if date_equal and hole_equal:
                    conf = "certain"
                elif date_equal or hole_equal:
                    conf = "probable"
                else:
                    continue
                found.append({"site": site, "sf_id": sf, "confidence": conf, "pairs": pairs, "dist": d, "date_equal": date_equal,
                              "hole_equal": hole_equal, "label": label, "yukon_dates": ydates, "existing_dates": edates,
                              "yukon_hole": yhole, "existing_hole": ln, "e_pos": (la, lo, unc), "comb": unc + yunc})
        self.C.counts["identity_pairs_with_a_sample_fingerprint"] = len(found)
        own = set()
        if found:
            own = ca.existing_ids(self.con, "sampling_feature", "sf_id", sorted({ids.stable("sf", "yukon", f["site"]) for f in found}))
        taken_sf, decided = set(), set()
        order = sorted(found, key=lambda x: (x["confidence"] != "certain", -len(x["pairs"]), x["dist"], x["site"], x["sf_id"]))
        for it in order:
            site = it["site"]
            if site in decided:
                continue
            decided.add(site)
            relation = "merge" if (it["confidence"] == "certain" and it["sf_id"] not in taken_sf) else "probable"
            conflict = None
            if relation == "merge" and ids.stable("sf", "yukon", site) in own:
                # an earlier run loaded this borehole as its own sampling feature (before the match was possible): never a silent second merge
                relation = "probable"
                conflict = "this Yukon borehole was loaded as its own sampling feature by an earlier run: asserted as the same, not merged afterwards"
            elif relation == "merge":
                taken_sf.add(it["sf_id"])
            elif it["confidence"] == "certain":
                conflict = "the borehole of the database is already merged with another Yukon borehole (the same laboratory values): both kept"
                it["confidence"] = "probable"
            pr = it["pairs"]
            ev = [f"sample_fingerprint: {len(pr)} sample(s) with the same depth and the same laboratory values; first: Yukon sample "
                  f"{pr[0][0]['number'] or pr[0][0]['ID'] or 'from a test row'} at {pr[0][0]['top']} m = existing {pr[0][1]['id']} at "
                  f"{pr[0][1]['top']} m, values equal in {'+'.join(pr[0][2])}"]
            if it["dist"] <= it["comb"]:
                ev.append(f"position: {it['dist']:.0f} m apart, within the combined location uncertainty of {it['comb']:.0f} m (not used as the evidence)")
            else:
                ev.append(f"position: {it['dist']:.0f} m apart, BEYOND the combined location uncertainty of {it['comb']:.0f} m (not used as the evidence)")
            if it["date_equal"]:
                ev.append(f"same day: Yukon {it['yukon_dates']} against {it['existing_dates']}")
            if it["hole_equal"]:
                ev.append(f"same hole depth: {it['yukon_hole']} m against {it['existing_hole']} m")
            diffs = []
            if not it["date_equal"]:
                diffs.append("no date to compare")
            if not it["hole_equal"]:
                diffs.append("no equal hole depth")
            if it["dist"] > it["comb"]:
                diffs.append(f"the two positions are {it['dist']:.0f} m apart, more than the combined stated uncertainty of {it['comb']:.0f} m "
                             "(the older record may be in NAD27 or located less precisely)")
            elif it["dist"] > 20:
                diffs.append(f"the two positions are {it['dist']:.0f} m apart (the older record may be in NAD27 or located less precisely)")
            smap = {}
            for ys_, x, agree in pr:
                key = (ys_["kind"], ys_["ID"] if ys_["kind"] == "pf" else ys_["key"])
                if key not in smap and x["id"] not in {v["id"] for v in smap.values()}:
                    smap[key] = {"id": x["id"], "agree": agree, "x": x}
            self.plan[site] = {"relation": relation, "sf_id": it["sf_id"], "confidence": it["confidence"], "dist": it["dist"],
                               "evidence": ev, "conflict": "; ".join(([conflict] if conflict else []) + diffs) or None, "smap": smap,
                               "e_pos": it["e_pos"], "label": it["label"]}
        self.C.counts["identity_merged_boreholes_certain"] = sum(1 for p in self.plan.values() if p["relation"] == "merge")
        self.C.counts["identity_same_as_probable_boreholes_kept_separate"] = sum(1 for p in self.plan.values() if p["relation"] == "probable")
        # candidates that are NOT asserted: the same end day and the same hole depth within reach, but no sample of the same depth with
        # the same laboratory values (the PIN keeps one sample record per borehole, often without values). Listed for the authors, nothing is loaded.
        by_dh = defaultdict(list)
        for sf, (la, lo, unc, label, d0, d1, ln) in feats.items():
            if d1 and ln is not None and ln > 0:
                by_dh[(d1, round(ln, 1))].append(sf)
        for site, lat, lon, row in pts:
            if site in self.plan:
                continue
            yd, yh = yk_date(t.get(row, "END_DATE"))[0], num(t.get(row, "HOLE_DEPTH"))
            if not yd or yh is None or yh <= 0:
                continue
            ys = None
            for dk in (-0.1, 0.0, 0.1):
                for sf in by_dh.get((yd, round(yh + dk, 1)), []):
                    la, lo, unc, label, d0, d1, ln = feats[sf]
                    d = ca.haversine_m(lat, lon, la, lo)
                    if abs(ln - yh) > 0.05 or d > unc + UNKNOWN_RADIUS_M + 500.0:
                        continue
                    if ys is None:
                        ys = [s for s in self.site_samples(site, count=False)[0] if s["tests"] and s["top"] is not None]
                    if self.values_differ(ys, tt, self.existing_samples(sf)):
                        self.weak_conflict += 1
                        continue
                    self.weak.append({"yukon_site": site, "existing_sf_id": sf, "existing_label": label, "distance_m": round(d, 1),
                                      "same_end_day": yd, "same_hole_depth_m": yh,
                                      "why_not_asserted": "no sample of the same depth with the same laboratory values (at least two) in both records"})
        self.C.counts["identity_candidates_not_asserted_same_day_same_hole_depth_no_value_fingerprint"] = len(self.weak)
        self.C.counts["identity_candidates_dropped_because_values_at_the_same_depth_differ"] = self.weak_conflict

    def values_differ(self, ysamples, tt, esamples):
        """True when a Yukon sample and an existing sample of the same depth (+-0.05 m) disagree in a laboratory value they both have."""
        for s in ysamples:
            sv = self.sample_values(s, tt)
            for x in esamples.values():
                if x["top"] is None or abs(s["top"] - x["top"]) > 0.05:
                    continue
                if any(grp in x["vals"] and abs(v - x["vals"][grp]) > GROUP_TOL[grp] for grp, v in sv.items()):
                    return True
        return False

    @staticmethod
    def days(iso):
        y, m, d = (int(x) for x in iso.split("-"))
        return y * 372 + m * 31 + d

    def fingerprints(self, ysamples, tt, esamples):
        pairs = []
        for s in ysamples:
            sv = self.sample_values(s, tt)
            if len(sv) < 2:
                continue
            for x in esamples.values():
                if x["top"] is None or abs(s["top"] - x["top"]) > 0.05:
                    continue
                if s["bot"] is not None and x["bot"] is not None and abs(s["bot"] - x["bot"]) > 0.05:
                    continue
                agree, differ = [], []
                for grp, v in sv.items():
                    xv = x["vals"].get(grp)
                    if xv is None:
                        continue
                    if abs(v - xv) > GROUP_TOL[grp]:
                        differ.append(grp)
                    elif v != 0 and not (v == 100 and grp in FRACTIONS):         # 0 and 100 % are what many samples have: no fingerprint
                        agree.append(grp)
                if len(agree) >= 2 and not differ:
                    pairs.append((s, x, agree))
        return pairs

    # ---------------------------------------------------------------- one borehole
    @staticmethod
    def occ_id(kind, eid, locator):
        return ids.stable("occ", kind, eid, SRC_ID, locator)

    @staticmethod
    def skey(s):
        return (s["kind"], s["ID"] if s["kind"] == "pf" else s["key"])

    @staticmethod
    def alt_id(b, kind, eid, scheme, identifier):
        return b.add("alternate_identifier", {"entity_kind": kind, "entity_id": eid, "scheme": scheme, "identifier": str(identifier),
                                              "issuer": "Yukon Geological Survey (Yukon Permafrost Database)"})

    def build_site(self, b, C, mids, rowno, row):
        """Everything of one PF_LOCATIONS row: sampling feature (or the attachment to the existing one), samples, intervals, tests."""
        t, ts, tt, tpt = self.T["PF_LOCATIONS"], self.T["PF_SAMPLE"], self.T["PF_GEOTECH_TESTING"], self.T["PF_PERMAFROST_TESTING"]
        g = lambda c: t.get(row, c)
        site, ident = g("SITE_ID"), g("ID")
        plan = self.plan.get(site)
        merged = bool(plan and plan["relation"] == "merge")
        start, p_start = yk_date(g("START_DATE"))
        end, p_end = yk_date(g("END_DATE"))
        loc, why = yk_location(t, row, start or end)
        if loc is None:
            C.skip("PF_LOCATIONS row", 1, why)
            self.unloaded_sites.add(site)
            return
        locator = f"PF_LOCATIONS.CSV: row ID={ident} #{rowno}"
        hk = g("HOLE_TYPE").upper()
        if hk in HOLE_TYPES:
            sf_type, hnote = HOLE_TYPES[hk]
        elif hk:
            sf_type, hnote = "borehole", f"HOLE_TYPE '{g('HOLE_TYPE')}' is not in the documentation's list (B, P, T, TH): sampling feature type borehole by default"
        else:
            sf_type = "borehole"
            hnote = ("HOLE_TYPE is blank (the documentation: a site is a borehole, test pit, surface observation, active layer measurement ...): "
                     "sampling feature type borehole is this loader's default")
        C.counts[f"sites_hole_type_{hk or 'blank'}"] += 1
        bits = [hnote]
        elev, hole = num(g("ELEVATION")), num(g("HOLE_DEPTH"))
        if g("ELEVATION") and elev is None:
            bits.append(f"ELEVATION '{g('ELEVATION')}' is not a number: not loaded as an elevation")
        elif elev == 0:
            elev = None
            bits.append("ELEVATION 0 is read as a placeholder (point mass at zero) and is not loaded as an elevation; the value stays in the occurrence")
            C.flags["elevation_zero_not_loaded"] += 1
        elif local_datum_elevation(elev, loc["lat"]):                  # (source-complete review, 2026-10-27, repository_002)
            bits.append(f"ELEVATION {g('ELEVATION')} m is a local site / project datum, not a height above sea level (no ground of Yukon south of "
                        f"67 N lies below 250 m; Whitehorse is at 640-700 m): not loaded as the surface elevation, kept verbatim in the occurrence "
                        "(SC 2026-10-27)")
            elev = None
            C.flags["elevation_local_datum_not_loaded"] += 1
        if g("HOLE_DEPTH") and hole is None:
            bits.append(f"HOLE_DEPTH '{g('HOLE_DEPTH')}' is not a number: not loaded as a depth")
        elif hole is not None and hole <= 0:
            hole = None
            bits.append("HOLE_DEPTH 0 is read as a placeholder (point mass at zero) and is not loaded as a hole depth; the value stays in the occurrence")
            C.flags["hole_depth_zero_not_loaded"] += 1
        if g("AZIMUTH") == "-999":
            C.flags["azimuth_minus999_placeholder_kept_verbatim_only"] += 1
        for pr in (p_start, p_end):
            if pr:
                C.flags["date_not_loaded"] += 1
        # ---- the sampling feature (new, or the existing one this borehole is the same as)
        if merged:
            fid = plan["sf_id"]
            self.rn.known["sampling_feature"].add(fid)
            C.counts["boreholes_attached_to_an_existing_sampling_feature"] += 1
        else:
            sid = ids.stable("site", "yukon", site)
            fid = ids.stable("sf", "yukon", site)
            note = "; ".join([f"site {site} of the Yukon Permafrost Database geotechnical export"] + bits + loc["notes"])
            sbits = [f"PROJECT_NAME: {mask(g('PROJECT_NAME'))}" if g("PROJECT_NAME") else None,
                     f"LOCATION_DESC: {mask(g('LOCATION_DESC'))}" if g("LOCATION_DESC") else None]
            ca.add_site_sf(b, site_id=sid, sf_id=fid, name=site, lat=loc["lat"], lon=loc["lon"], acc=loc["acc"], unc=loc["unc"],
                           basis=loc["basis"], coords=loc["coords"], crs=loc["crs"], sf_type=sf_type, label=site, region="Yukon", country="CA",
                           site_note=" | ".join(x for x in sbits if x) or None, surface_elevation_m=elev,
                           depth_zero_ref="ground surface (the documentation gives depths from the ground surface; no further zero point is stated)",
                           total_length_m=hole, date_start=start, date_end=end, device_as_given=mask(g("EQUIPMENT")) or None, note=note[:1900])
            C.counts["boreholes_new_sampling_features"] += 1
        if loc["flag"]:
            b.qc("sampling_feature", fid, loc["flag_rule"], loc["flag"], loc["flag_sev"])
            C.flags[loc["flag_rule"]] += 1
        for pr in (p_start, p_end):
            if pr:
                b.qc("sampling_feature", fid, "adapter_date", pr)
        # ---- the occurrence of the PF_LOCATIONS row, with the small tables verbatim
        extra = vrb(t, row)
        for name in SIDE_TABLES:
            rows_ = self.by[name].get(site, [])
            if rows_:
                tab = self.T[name]
                extra[name] = [dict(vrb(tab, r_, skip=("SITE_ID",)), csv_row=n_) for n_, r_ in rows_]
                C.kept_verbatim[name] += len(rows_)
        occ_b = self.occ_id("sampling_feature", fid, locator)
        match = None
        if plan:
            ev, conflict = list(plan["evidence"]), plan["conflict"]
            if merged:
                eo = self.existing_occurrence("sampling_feature", fid)
                if eo:
                    match = assertion(b, "occurrence", occ_b, eo, "same_as", plan["confidence"], ev, conflict)
                    self.rn.known["occurrence"].add(eo)
                else:
                    b.qc("sampling_feature", fid, "identity_no_original_occurrence",
                         "attached to an existing sampling feature that has no occurrence of the NRCan PIN or a GSC Open File: no assertion could be written")
                self.alt_id(b, "sampling_feature", fid, "yukon_site_id", site)
                C.counts[f"identity_borehole_attached_{plan['confidence']}"] += 1
                # (source-complete review, 2026-10-27, repository_002) the Yukon position where its UTM confirms it; the stale 'PIN-only' wording in any case
                upd = {"sf_id": fid, "site": site, "position": None}
                if adopt_yukon_position(loc, plan.get("e_pos")):
                    la, lo, unc = plan["e_pos"]
                    d = ca.haversine_m(loc["lat"], loc["lon"], la, lo)
                    upd["position"] = {"lat": loc["lat"], "lon": loc["lon"], "acc": loc["acc"], "unc": loc["unc"], "basis": loc["basis"],
                                       "coords": loc["coords"],
                                       "note": (f"{POS_MARK} site {site} ({loc['coords']}; its NAD83 UTM agrees to {loc['conflict_m']:.1f} m), "
                                                f"{d:.0f} m from the position of the first source ({la:.6f} {lon_txt(lo)}, radius {unc:g} m), "
                                                "which stays in that source's occurrence")}
                    b.qc("sampling_feature", fid, "position_from_yukon_utm_confirmed",
                         f"position replaced by the Yukon one ({d:.0f} m away; Yukon latitude/longitude and UTM agree to {loc['conflict_m']:.1f} m; "
                         f"previous radius {unc:g} m) (SC 2026-10-27)", "info")
                    C.counts["merged_boreholes_position_from_yukon"] += 1
                self.sf_updates.append(upd)
            else:
                assertion(b, "sampling_feature", fid, plan["sf_id"], "same_as", plan["confidence"], ev, conflict)
                self.rn.known["sampling_feature"].add(plan["sf_id"])
                C.counts[f"identity_borehole_same_as_{plan['confidence']}_kept_separate"] += 1
        dates = "; ".join(x for x in (f"START_DATE {g('START_DATE')}" if g("START_DATE") else None,
                                      f"END_DATE {g('END_DATE')}" if g("END_DATE") else None) if x) or None
        yk_occurrence(b, "sampling_feature", fid, locator, label=site, lat=g("LATITUDE") or None, lon=g("LONGITUDE") or None,
                      elev=g("ELEVATION") or None, date=dates, extra=extra, match=match,
                      note=("attached to the sampling feature of the NRCan PIN / GSC Open File borehole that this borehole is the same as "
                            "(see match_assertion_id); the sampling feature keeps the coordinates of its first source" if merged else None))
        # ---- intervals (soil log, frozen-ground log)
        ivs = [self.soil_interval(b, fid, n_, r_) for n_, r_ in self.by["PF_SOIL_DESC"].get(site, [])]
        ivs += [self.perm_interval(b, fid, n_, r_, mids) for n_, r_ in self.by["PF_PERMAFROST_DESC"].get(site, [])]
        if merged and ivs:
            ex_iv = self.existing_intervals(fid)
            for iv in ivs:
                if iv["top"] is None or iv["bot"] is None:
                    continue
                for e_id, e_kind, e_top, e_bot in ex_iv:
                    if e_kind == iv["kind"] and abs(e_top - iv["top"]) <= 0.005 and abs(e_bot - iv["bot"]) <= 0.005:
                        assertion(b, "interval", iv["iid"], e_id, "same_as", "probable",
                                  ["same_sampling_feature: the borehole is asserted the same (certain)",
                                   f"same_kind_and_depth_range: {iv['kind']} {iv['top']:g}-{iv['bot']:g} m"], None)
                        self.rn.known["interval"].add(e_id)
                        C.counts["identity_interval_same_as_probable"] += 1
                        break
        # ---- samples
        samples, test_map, ptest_map = self.site_samples(site)
        smap = plan["smap"] if plan else {}
        for s in samples:
            xm = smap.get(self.skey(s))
            s["existing"] = xm if (xm is not None and merged) else None
            if s["existing"] is not None:
                s["sample_id"] = s["existing"]["id"]
            elif s["kind"] == "pf":
                s["sample_id"] = ids.stable("smp", fid, "yk", s["ID"])
            else:
                s["sample_id"] = ids.stable("smp", fid, "yk_test", s["key"][0] or "", s["key"][1] or "")
        # ---- permafrost evidence of the site (audit 2026-10-16): explicit absence -> frozen_state 'unfrozen' and a scope tag on the samples
        pf_cls, pf_why = self.permafrost_evidence(g, ivs, site, sf_type)
        C.counts[f"sites_permafrost_evidence_{pf_cls}"] += 1
        scope_tag = None
        if pf_cls.startswith("absent"):
            scope_tag = f"[scope:out:other: permafrost absent per source ({pf_why})]"
            if pf_cls == "absent_open_pit":
                for iv in ivs:
                    if iv["kind"] == "lithological_unit" and iv["state"] is None:
                        iv["state"] = "unfrozen"
                        iv["row"]["frozen_state"] = "unfrozen"
                        iv["row"]["note"] = (iv["row"]["note"] + f"; frozen_state 'unfrozen' from the site: {pf_why}")[:1900]
                        self.state_stats[("soil_desc", "unfrozen", "open test pit without frozen ground")] += 1
        self.link_samples(samples, ivs, self.link_stats)
        fill_ivs = [(iv, unit_fill_words(iv)) for iv in ivs if iv["kind"] == "lithological_unit"          # (decision B, source-complete review, 2026-10-27: + waste rock / tailings)
                    and iv["top"] is not None and iv["bot"] is not None and iv["top"] < iv["bot"]]
        fill_ivs = [(iv, w) for iv, w in fill_ivs if w]
        iv_state = {iv["iid"]: iv for iv in ivs if iv["state"]}
        for s in samples:
            ex_, sid_ = s["existing"], s["sample_id"]
            if s["kind"] == "pf":
                loc_s = f"PF_SAMPLE.CSV: row ID={s['ID']} #{s['rowno']}"
            else:
                n0, r0 = s["tests"][0]
                loc_s = f"PF_GEOTECH_TESTING.CSV: row ID={tt.get(r0, 'ID')} #{n0}"
            first_occ = self.occ_id("sample", sid_, loc_s)
            s["asr"] = None
            xm = smap.get(self.skey(s))
            if xm is not None:
                x_id = xm["id"]
                ev = [f"sample_fingerprint: same depth ({s['top']:g} m in the Yukon export, {xm['x']['top']:g} m in the database) and the same "
                      f"laboratory values in {'+'.join(xm['agree'])}", f"the borehole assertion ({plan['confidence']})"]
                self.rn.known["sample"].add(x_id)
                if ex_ is not None:                                    # merged: the Yukon records join the existing sample
                    eo = self.existing_occurrence("sample", x_id)
                    if eo:
                        s["asr"] = assertion(b, "occurrence", first_occ, eo, "same_as", plan["confidence"], ev, None)
                        self.rn.known["occurrence"].add(eo)
                    if s["kind"] == "pf":
                        self.alt_id(b, "sample", x_id, "yukon_pf_sample_id", s["ID"])
                    if s["number"]:
                        self.alt_id(b, "sample", x_id, "yukon_sample_number", f"{site}#{s['number']}")
                    C.counts["identity_samples_attached_to_an_existing_sample"] += 1
                else:                                                  # kept separate: the two samples are asserted the same
                    assertion(b, "sample", sid_, x_id, "same_as", plan["confidence"], ev, None)
                    C.counts["identity_samples_same_as_kept_separate"] += 1
            if ex_ is None:
                usc = ts.get(s["row"], "USC_CODE") if s["row"] else ""
                typ = ts.get(s["row"], "TYPE") if s["row"] else ""
                mat, rule = ca.usc_material(usc)
                if not (usc or "").strip():                            # (source-complete review, 2026-10-27, repository_002) material of the peat unit
                    pu = peat_unit_of(s, ivs)
                    if pu is not None:
                        mat = "MAT_ORG"
                        rule = (f"no USC_CODE; the PF_SOIL_DESC unit {pu['top']:g}-{pu['bot']:g} m that contains the sample is peat "
                                f"({('USC ' + pu['usc'] + ', ') if pu.get('usc') else ''}{(pu['row']['description_as_given'] or '')[:60]!r}; SC 2026-10-27)")
                        C.counts["samples_material_from_peat_unit"] += 1
                if mat == "MAT_ORG":                                   # (decision I 2026-10-27) the organic-carbon cut, both ways
                    oc, n_oc = organic_carbon_of(s, tt)
                    if oc is not None and oc < OC_ORG_MIN:
                        rule += (f"; but its organic carbon is {oc:.3g} % (the median ORGANICS of {n_oc} test row(s) x {OM_TO_OC:.3g}) "
                                 f"< {OC_ORG_MIN:g} %: mineral material, MAT_SED ({material_cut.CUT_REF}; PI I 2026-10-27)")
                        mat = "MAT_SED"
                        C.counts["samples_peat_by_name_mat_sed_by_organic_carbon"] += 1
                if s["number"]:
                    label = f"{site} #{s['number']}"
                elif s["top"] is not None:
                    label = f"{site} @ {s['top']:g} m"
                else:
                    label = f"{site} (sample without number or depth)"
                dev = None
                if typ:
                    dev = typ + (f" = {self.meth[typ]} (PF_METHOD)" if typ in self.meth else "")
                snote = [f"material: {rule} (adapter rule" + (f", USC_CODE '{usc}'" if usc else "") + ")"]
                if s["kind"] == "test":
                    snote.append("sample known only from PF_GEOTECH_TESTING (no PF_SAMPLE row of that sample number and depth: "
                                 f"{s['why'].replace('_', ' ')})")
                    C.counts[f"samples_from_tests_only_{s['why']}"] += 1
                if s["dup_key"]:
                    snote.append("SAMPLE_NUMBER is used by more than one PF_SAMPLE row of this site (the documentation says it is unique)")
                    C.flags["sample_number_not_unique_in_site"] += 1
                C.counts[f"samples_permafrost_evidence_{pf_cls}"] += 1
                if scope_tag:
                    snote.append(scope_tag)
                for j_ in s.get("joined") or ():                       # (source-complete review, 2026-10-27, repository_002)
                    snote.append(f"PF_GEOTECH_TESTING row(s) ID={', '.join(j_['rows'])} at {j_['top']:g} m"
                                 + (f" (number '{j_['number']}')" if j_["number"] else " (no number)")
                                 + f" joined to this sample by depth containment (no PF_SAMPLE row by number: {j_['why'].replace('_', ' ')}; "
                                 f"the test depth lies inside {s['top']:g}-{(s['bot'] if s['bot'] is not None else s['top']):g} m within "
                                 f"{CONTAIN_TOL_M:g} m; SC 2026-10-27)")
                    C.counts["samples_from_tests_joined_by_depth_containment"] += 1
                fill = sample_in_fill(s, fill_ivs)                     # (decision of the authors, 2026-10-27, R5 repository_380) man-made fill is out of scope
                own_waste = waste_words(usc, None)                     # (decision B 2026-10-27) sample USC WRCK / TAIL
                if own_waste and not fill:
                    snote.append(f"man-made fill: USC_CODE '{usc}' = {own_waste} (PI B 2026-10-27: waste rock and tailings count as fill) "
                                 f"{ca.SCOPE_FILL_TAG}")
                    C.counts["samples_in_man_made_fill_tagged_out_of_scope"] += 1
                    C.counts[f"samples_in_man_made_fill_wording:{own_waste}"] += 1
                if fill:
                    iv_, w_ = fill
                    snote.append(f"man-made fill: the sample depth lies inside the PF_SOIL_DESC unit {iv_['top']:g}-{iv_['bot']:g} m, which names "
                                 f"{w_} ({(iv_['row']['description_as_given'] or '')[:80]!r}) {ca.SCOPE_FILL_TAG}")
                    C.counts["samples_in_man_made_fill_tagged_out_of_scope"] += 1
                    for w1 in w_.split(", "):
                        C.counts[f"samples_in_man_made_fill_wording:{w1}"] += 1
                fstate, fgiven = sample_frozen_state(iv_state.get(s["interval_id"]) if s["interval_id"] else None)
                if fstate:                                             # (source-complete review, 2026-10-27, decision A) the state of the interval at the sample's depth
                    liv = iv_state[s["interval_id"]]
                    snote.append(f"frozen state: {fstate} (from the {liv['kind'].replace('_', ' ')} {liv['top']:g}-{liv['bot']:g} m that contains "
                                 "the sample" + ("; the log names seasonal frost, not permafrost: R6 2026-10-29" if fstate == "unknown" else "")
                                 + "; PI A 2026-10-27)")
                    C.counts[f"samples_frozen_state_from_interval:{fstate}"] += 1
                elif s.get("state_iv") in iv_state:                    # (R6 2026-10-29, repository_334/363) a point record at the sample's depth
                    fstate, fgiven = sample_frozen_state(iv_state[s["state_iv"]])
                    if fstate:
                        liv = iv_state[s["state_iv"]]
                        snote.append(f"frozen state: {fstate} (from the {liv['kind'].replace('_', ' ')} point record at {liv['top']:g} m inside the "
                                     "sample's depth range; R6 2026-10-29, PI A 2026-10-27)")
                        C.counts[f"samples_frozen_state_from_point_record:{fstate}"] += 1
                b.add("sample", {"sample_id": sid_, "label": label, "sf_id": fid, "interval_id": s["interval_id"], "sample_kind": "field_sample",
                                 "material_type_code": mat, "material_as_given": usc or None, "physical_status": "unknown",
                                 "frozen_state": fstate, "frozen_state_as_given": fgiven,
                                 "existence_evidence": "listed_in_dataset", "collection_device_code": TYPE_DEVICE.get(typ.upper()) if typ else None,
                                 "collection_device_as_given": dev, "note": "; ".join(snote)})
                C.counts["samples_new"] += 1
                top, bot = s["top"], (s["bot"] if s["kind"] == "pf" else None)
                if top is not None or bot is not None:
                    if top is not None and bot is not None and top > bot and top_confirmed(s, tt):
                        # (R5, batch 3, repository_300: GINT_10585-18 TOP 1.3 BOT .5) the bottom is the typo when PF_GEOTECH_TESTING gives the same
                        # top: the top is kept as the position (a point), the bottom stays in the occurrence
                        b.qc("sample", sid_, "position_order", f"sample depth top {top:g} > bottom {bot:g} (m, as given): bottom not loaded, the top "
                                                               f"(the same in PF_GEOTECH_TESTING) is the position (R5)")
                        ca.add_depth(b, SRC_ID, sample_id=sid_, value=top, occ=first_occ,
                                     note=f"TOP_DEPTH {top:g} m (PF_SAMPLE and PF_GEOTECH_TESTING); BOT_DEPTH {bot:g} m lies above it (source typo): "
                                          "only the top is loaded (R5)")
                        C.flags["sample_top_gt_bottom_top_kept_as_point"] += 1
                    elif top is not None and bot is not None and top > bot:
                        b.qc("sample", sid_, "position_order", f"sample depth top {top:g} > bottom {bot:g} (m, as given): no position row loaded")
                        C.flags["sample_top_gt_bottom"] += 1
                    else:
                        ca.add_depth(b, SRC_ID, sample_id=sid_, top=top, bottom=bot, occ=first_occ)
                if s["kind"] == "pf":
                    for col in ("CORE_DIA", "N_VALUES", "LPT_N"):
                        if ts.get(s["row"], col):
                            C.kept_verbatim[f"PF_SAMPLE.{col}"] += 1
            if s["kind"] == "pf":
                yk_occurrence(b, "sample", sid_, loc_s, label=s["number"] or None, extra=vrb(ts, s["row"]), match=s["asr"])
        # ---- laboratory tests: one occurrence per row, one measurement per documented value
        for n_t, r_t in self.by["PF_GEOTECH_TESTING"].get(site, []):
            s = test_map[n_t]
            sid_ = s["sample_id"]
            loc_t = f"PF_GEOTECH_TESTING.CSV: row ID={tt.get(r_t, 'ID')} #{n_t}"
            occ_t = yk_occurrence(b, "sample", sid_, loc_t, label=tt.get(r_t, "SAMPLE_NUMBER") or None, extra=vrb(tt, r_t), match=s["asr"])
            made = {}
            gnum = grain_cells(tt, r_t)
            grain = ca.grain_classes(gnum["GRAVEL"], gnum["SAND"], gnum["SILT"], gnum["CLAY"], scheme="uscs", fines=gnum["FINES"])
            gskip = grain_not_loaded(site, gnum)                         # (source-complete review, 2026-10-27, repository_002)
            if fines_copy(site, gnum):
                grain["silt_fraction"] = fines_copy_entry(gnum)
                C.counts["kzk_silt_equals_clay_rows_silt_as_fines"] += 1
            for col, var, unit, mkey, defn in GEOT_VARS:
                raw = tt.get(r_t, col)
                if not raw:
                    continue
                if not yk_loadable(raw, var):
                    C.counts[f"not_a_result_{col}"] += 1
                    C.skip(f"PF_GEOTECH_TESTING:{col}", 1, "non-numeric text (not a result)")
                    continue
                if col in NO_DATA_CODES and raw.strip() in NO_DATA_CODES[col]:
                    # (verification round 6, 2026-10-29) MOISTURE 999.9 (GINT_1847-77-09, GINT_1847-77-22): the export's no-data code, not a moisture of 999.9 %
                    C.counts[f"no_data_code_not_loaded_{col}"] += 1
                    C.skip(f"PF_GEOTECH_TESTING:{col}", 1, f"{raw.strip()} is a no-data code (R6 2026-10-29; kept verbatim in the occurrence)")
                    continue
                if col in gskip:
                    C.counts[f"grain_cell_not_loaded_{col}"] += 1
                    C.skip(f"PF_GEOTECH_TESTING:{col}", 1, gskip[col] + " (SC 2026-10-27; kept verbatim in the occurrence)")
                    continue
                pv = yk_value(raw)
                flag, fnote, censor = ca.of_flags(var, pv["value_num"], {"cap999": False})
                if col == "ORGANICS":
                    fnote = "; ".join(x for x in (fnote, "mass basis of the percentage is not stated by the documentation") if x)
                if GRAIN_BASE.get(col) in grain:                                  # (R3-01, R3-02)
                    var, gnote, gq = grain[GRAIN_BASE[col]]
                    fnote = "; ".join(x for x in (gnote, fnote) if x) or None
                    if gq and flag == "unchecked":
                        flag = "questionable"
                    C.counts[f"r3_{GRAIN_BASE[col]}_to_{var}"] += 1
                if col in ("DRY_DENSITY", "MOISTURE") and tt.get(r_t, "DRY_DENSITY"):
                    n_sites = len(self.dry_groups.get(self.dry_key(tt, r_t), ()))
                    if n_sites >= 2:
                        flag = "questionable"
                        fnote = "; ".join(x for x in (fnote, f"the same DRY_DENSITY, MOISTURE and grain sizes are printed for samples of {n_sites} "
                                                             "different sites: a laboratory test of a composite (probably a Proctor maximum dry density "
                                                             "with its optimum moisture content) copied to each sample, not the in-situ value of this "
                                                             "sample; value kept as given") if x)
                        C.flags[f"{col}_replicated_composite_test"] += 1
                if col == "DRY_DENSITY" and site.startswith(PROCTOR_SITE_PREFIX):   # (source-complete review, 2026-10-27, decision H)
                    flag = "questionable"
                    fnote = "; ".join(x for x in (fnote, PROCTOR_NOTE) if x)
                    C.flags["DRY_DENSITY_kzk_probable_proctor"] += 1
                m = add_value(b, subj=("sample_id", sid_), var=var, given=f"{col} (PF_GEOTECH_TESTING; {defn})", raw=raw, unit=unit,
                              locator=f'PF_GEOTECH_TESTING.CSV: column "{col}"', loc=loc_t, occ=occ_t, method=mids[mkey],
                              flag=flag, note=fnote or None, censor=censor)
                if m:
                    made[col] = m
                    C.counts[f"measurements_{var}"] += 1
                    if flag == "questionable":
                        C.flags[f"questionable_{var}"] += 1
                    self.rn.consider_spot(COMP, (m["measurement_id"], "PF_GEOTECH_TESTING", n_t, col, raw))
            for col in GEOT_VERBATIM:
                if tt.get(r_t, col):
                    C.kept_verbatim[f"PF_GEOTECH_TESTING.{col}"] += 1
            xm = smap.get(self.skey(s))
            if xm is not None:                                          # the same result as a value already in the database
                for col, m in made.items():
                    grp = COL_GROUP.get(col)
                    if not grp or grp not in xm["agree"]:
                        continue
                    v_new = num(tt.get(r_t, col))
                    cand = [c for c in xm["x"]["mids"].get(grp, []) if abs(c[1] - v_new) <= GROUP_TOL[grp]]
                    if not cand:
                        continue
                    e_mid, e_v, e_var = cand[0]
                    if e_var == m["variable_code"]:
                        cf = None
                    elif e_var == "ice_content_unspecified":
                        cf = ("the database record states no mass basis (ice_content_unspecified); the Yukon documentation states percent of the dry "
                              "weight (water_content_gravimetric_dry): same number, the basis is known from the Yukon documentation only")
                    else:
                        cf = f"the database holds this value as {e_var}, the Yukon export as {m['variable_code']}: the two sources state the variable differently"
                    assertion(b, "measurement", m["measurement_id"], e_mid, "same_result_as", plan["confidence"],
                              [f"same_sample: {'attached to the existing sample' if s['existing'] is not None else 'same_as asserted'}",
                               f"value_equal: {col} {m['value_as_given']} against {e_v:g} in the database"], cf)
                    self.rn.known["measurement"].add(e_mid)
                    C.counts["identity_values_same_result_as"] += 1
        # ---- frozen-ground tests: occurrences only (the documentation names no basis or unit that fits a variable)
        for n_p, r_p in self.by["PF_PERMAFROST_TESTING"].get(site, []):
            s = ptest_map.get(n_p)
            loc_p = f"PF_PERMAFROST_TESTING.CSV: row ID={tpt.get(r_p, 'ID')} #{n_p}"
            pnote = ("values kept verbatim, no measurement: UNFROZEN_WATER (%) is documented as unfrozen water content and, for analyses of thawed "
                     "samples, as gravimetric ice content in percent of the dry weight; the row does not say which, and no variable of the vocabulary "
                     "fits both (PI decision)")
            if s is not None:
                kind, eid, mt = "sample", s["sample_id"], s["asr"]
            else:
                kind, eid, mt = "sampling_feature", fid, None
                pnote += ("; the sample number or depth does not identify one PF_SAMPLE row of this site, so the record hangs on the sampling feature")
            yk_occurrence(b, kind, eid, loc_p, label=tpt.get(r_p, "SAMPLE_NUMBER") or None, extra=vrb(tpt, r_p), match=mt, note=pnote)
            C.kept_verbatim["PF_PERMAFROST_TESTING rows"] += 1



# ================================================================================================================
# runner, source record, chunk loop
# ================================================================================================================
class YRunner(ca.Runner):
    """ca.Runner that also keeps alternate_identifier rows from going in twice (the loader inserts them with a plain INSERT)."""

    def __init__(self, con, known, vocab):
        super().__init__(con, known, vocab)
        self.alt_known = set(con.execute("SELECT entity_kind, entity_id, scheme, identifier FROM alternate_identifier "
                                         "WHERE scheme LIKE 'yukon\\_%' ESCAPE '\\'"))

    def load(self, comp, name, b):
        rows = b.d.get("alternate_identifier", [])
        if rows:
            seen, keep = set(), []
            for r in rows:
                k = (r["entity_kind"], r["entity_id"], r["scheme"], r["identifier"])
                if k not in self.alt_known and k not in seen:
                    seen.add(k)
                    keep.append(r)
            self.stats[comp]["already_in_db"]["alternate_identifier"] += len(rows) - len(keep)
            b.d["alternate_identifier"] = keep
        ok = super().load(comp, name, b)
        if ok:
            self.alt_known.update((r["entity_kind"], r["entity_id"], r["scheme"], r["identifier"]) for r in b.d.get("alternate_identifier", []))
        return ok


CITATION = ("Yukon Geological Survey (2025): Yukon permafrost geotechnical data. In: Yukon Permafrost Database. Government of Yukon, "
            f"{YUKON_URL}. Geotechnical data export of 2025-09-21 (18 tables) with the field documentation 'Geotechnical data fields, "
            "December 2021'. Open data page: " + OPEN_URL)
LICENCE_NOTE = (
    "Yukon Government open data under the Open Government Licence - Yukon, version 2.0 (licence page read by the PI on 2026-10-14). The Yukon "
    "open data portal page of this file (open.yukon.ca/data/permafrost-database, resource 'Geotechnical Borehole - Dataset', "
    "Yukon_Permafrost_Geotech_Data.zip, listed as updated 2025-07-02) names this licence and no other terms. Licence page "
    f"({LICENCE_URL}): worldwide, royalty-free, perpetual, non-exclusive licence to copy, modify, publish, translate, adapt and distribute the "
    "Information in any medium, including for commercial purposes; users must acknowledge the source with the attribution statement the "
    "Information Provider specifies and, where possible, link to the licence; without a specific statement, or with several providers: "
    "'Contains information licensed under the Open Government Licence - Yukon.' Not licensed: personal information, information not accessible "
    "under the Access to Information and Protection of Privacy Act (Yukon), third-party rights the provider cannot license, official names, "
    "crests and marks, and information under other IP rights; no endorsement may be implied; no warranty. Personal contractor names are "
    "dropped (PI decision 8, 2026-10-13). The downloaded zip names no licence (its readme "
    "says only: 'Empty files indicate no publicly available data in that table'; 'Export performed on 2025-09-21'). The documentation asks "
    f"for this citation: 'Yukon Geological Survey, current year. Yukon permafrost geotechnical data. In: Yukon Permafrost Database. Government "
    f"of Yukon, {YUKON_URL}, accessed [month day, year].' licence_code OGL-Yukon-2.0. "
    "The data are compiled from several contributors (listed as source citations); third-party rights are not examined beyond the licence's "
    "own exemption. A release carries the citation above and the attribution statement.")
TABLE1 = (("HPW - Alaska Highway Borehole Database", "8,818 sites"), ("HPW - Transportation Engineering Branch", "1,743 sites"),
          ("Tetra Tech EBA gINT database (NCE & YG-CS)", "4,408 sites"), ("Assessment and Abandoned Mines (YG): Clinton Creek Mine", "36 sites"),
          ("Mineral Industry", "344 sites"))


def add_yukon_source(rn, ex):
    """The source row (and the contributors of Table 1 of the documentation as source citations) as its own bundle."""
    b = YBundle(f"{COMP}_source", "source record of the Yukon Permafrost Database geotechnical export", "yukon_source",
                ["built by hpc/yukon_adapter.py"])
    if rn.con.execute("SELECT 1 FROM source WHERE source_id = ?", (SRC_ID,)).fetchone():
        rn.known["source"].add(SRC_ID)
    else:
        b.add("source", {
            "source_id": SRC_ID, "source_type": "database", "doi": None, "handle_or_url": YUKON_URL, "citation": CITATION, "year": 2025,
            "language": "en", "licence_code": "OGL-Yukon-2.0", "licence_note": LICENCE_NOTE, "is_compilation": 1,
            "retrieved_on": None, "local_copy": ca.rel_path(ex.path), "local_copy_md5": ca.digest(ex.path, "md5"),
            "note": ("Yukon Permafrost Database: ground thermal and geotechnical data of Yukon (permafrost, ground ice, active layer, boreholes, test "
                     "pits), compiled by the Yukon Geological Survey from government, industry and other contributors; about 15,000 sites as of "
                     "November 2021. This source is the geotechnical export (18 CSV tables, export of 2025-09-21; sha256 "
                     f"{ex.sha256}); download page {OPEN_URL}; file {FILE_URL}. The date the PI downloaded the zip is not recorded: retrieved_on "
                     "is empty, the export date is the one printed in the zip's readme. PF_PLAS_LIMIT.CSV holds an Oracle error message instead "
                     "of a table; PF_GEOTECH_PRODUCTS.CSV is empty. The temperature sensor data of the Yukon Permafrost Database are a separate "
                     "download that this source does not contain.")})
    for cited, cnote in TABLE1:
        b.add("source_citation", {"citing_source_id": SRC_ID, "cited_source_id": None, "cited_as_given": cited,
                                  "note": f"contributor of geotechnical data listed in Table 1 of the documentation (as of November 2021): {cnote}"})
    return SRC_ID if rn.load(COMP, f"{COMP}_source", b) else None


def run_chunks(ld):
    t = ld.T["PF_LOCATIONS"]
    pairs = list(zip(t.rowno, t.rows))
    if LIMIT:
        pairs = pairs[:LIMIT]
        ld.scope = {t.get(r, "SITE_ID") for _n, r in pairs}
    for c0 in range(0, len(pairs), CHUNK):
        part = pairs[c0:c0 + CHUNK]
        name = f"yukon_{c0 // CHUNK + 1:04d}"
        b = YBundle(name, f"Yukon geotechnical sites {c0 + 1}-{c0 + len(part)} of {len(pairs)}", "yukon_geotech_export",
                    ["built by hpc/yukon_adapter.py", "one occurrence per source row; values as printed; frozen state only from the ice codes and plain statements"])
        mids = {k: ca.add_method(b, SRC_ID, k, v[1], code=v[0], description=v[2],
                                 standard_ref="ASTM D4083-89(2016); Pihlainen and Johnston (1962), NRC Technical Memorandum 79" if k == "visual" else None)
                for k, v in YK_METHODS.items()}
        ld.sf_updates = []
        for rowno, row in part:
            ld.build_site(b, ld.C, mids, rowno, row)
        if ld.rn.load(COMP, name, b) and ld.sf_updates:            # (source-complete review, 2026-10-27) merged PIN boreholes: Yukon position / note
            ld.C.counts["merged_sampling_features_updated"] += apply_sf_updates(ld.rn.con, ld.sf_updates)
        if (c0 // CHUNK) % 10 == 0:
            print(f"  {name}: sites {c0 + 1}-{c0 + len(part)} of {len(pairs)}", flush=True)


def load_yukon(rn, ex):
    C = rn.ctx(COMP)
    src = add_yukon_source(rn, ex)
    if not src:
        C.notes.append("source bundle rejected: nothing loaded")
        return None
    C.extra["source_id"] = src
    ld = Loader(rn, ex, C, rn.con)
    for n in HEADERS_OF_TABLES:
        C.read[n] = len(ld.T[n].rows)
    if ld.T["PF_LOCATIONS"].unavailable:
        raise RuntimeError(f"PF_LOCATIONS.CSV is not usable: {ld.T['PF_LOCATIONS'].unavailable}")
    for n in ld.absent:
        C.notes.append(f"{n}.CSV is not in the zip")
    for n in HEADERS_OF_TABLES:
        if ld.T[n].unavailable and n not in ld.absent:
            C.notes.append(f"{n}.CSV holds no table: {ld.T[n].unavailable}")
    if MATCH:
        ld.plan_matches()
    else:
        C.notes.append("--no-match: the identity matching against the NRCan PIN and GSC boreholes was switched off")
    run_chunks(ld)
    return ld


# ================================================================================================================
# reconciliation, spot checks
# ================================================================================================================
def usable_depth(top, bot):
    return (top is not None or bot is not None) and not (top is not None and bot is not None and top > bot)


def recon_yukon(rn, ld):
    """Source rows against rows found in the database, recomputed from the tables (not from loader counters)."""
    con, T, scope = rn.con, ld.T, ld.scope
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    t = T["PF_LOCATIONS"]
    ok_sites, bad, n_loc = set(), 0, 0
    for r in t.rows:
        site = t.get(r, "SITE_ID")
        if scope is not None and site not in scope:
            continue
        n_loc += 1
        loc, _why = yk_location(t, r, yk_date(t.get(r, "START_DATE"))[0] or yk_date(t.get(r, "END_DATE"))[0])
        if loc is None:
            bad += 1
        else:
            ok_sites.add(site)
    out = {"PF_LOCATIONS rows (sampling feature occurrences)": _bal(
        n_loc, q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' AND source_locator GLOB 'PF_LOCATIONS.CSV: row *'",
                 SRC_ID), bad)}

    def counts(name):
        tb = T[name]
        in_scope = sum(1 for r in tb.rows if scope is None or tb.get(r, "SITE_ID") in scope)
        return in_scope, [(n, r) for n, r in zip(tb.rowno, tb.rows) if tb.get(r, "SITE_ID") in ok_sites]

    for name, sql in (
            ("PF_SAMPLE", "SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sample' AND source_locator GLOB 'PF_SAMPLE.CSV: row *'"),
            ("PF_GEOTECH_TESTING", "SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sample' AND source_locator GLOB 'PF_GEOTECH_TESTING.CSV: row *'"),
            ("PF_PERMAFROST_TESTING", "SELECT COUNT(*) FROM occurrence WHERE source_id=? AND source_locator GLOB 'PF_PERMAFROST_TESTING.CSV: row *'"),
            ("PF_SOIL_DESC", "SELECT COUNT(*) FROM interval WHERE source_id=? AND source_locator GLOB 'PF_SOIL_DESC.CSV: row *'"),
            ("PF_PERMAFROST_DESC", "SELECT COUNT(*) FROM interval WHERE source_id=? AND source_locator GLOB 'PF_PERMAFROST_DESC.CSV: row *'")):
        in_scope, rows_ok = counts(name)
        out[f"{name} rows (" + ("intervals" if "DESC" in name else "occurrences") + ")"] = _bal(in_scope, q(sql, SRC_ID), in_scope - len(rows_ok))
    # small tables: rows inside the verbatim extra of the borehole occurrences
    side = Counter()
    for (js,) in con.execute("SELECT extra_as_given FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' AND extra_as_given IS NOT NULL "
                             "AND source_locator GLOB 'PF_LOCATIONS.CSV: row *'", (SRC_ID,)):
        d = json.loads(js)
        for name in SIDE_TABLES:
            if isinstance(d.get(name), list):
                side[name] += len(d[name])
    for name in SIDE_TABLES:
        in_scope, rows_ok = counts(name)
        out[f"{name} rows (verbatim in the borehole occurrences)"] = _bal(in_scope, side[name], in_scope - len(rows_ok))
    # samples and their depths, recomputed with the same grouping rule
    n_samples = n_pos = 0
    for site in ok_sites:
        samples, _tm, _pm = ld.site_samples(site, count=False)
        plan = ld.plan.get(site)
        merged = bool(plan and plan["relation"] == "merge")
        n_samples += len(samples)
        for s in samples:
            if merged and plan["smap"].get(ld.skey(s)) is not None:
                continue
            if usable_depth(s["top"], s["bot"] if s["kind"] == "pf" else None) or (s["kind"] == "pf" and top_confirmed(s, T["PF_GEOTECH_TESTING"])
                                                                                     and None not in (s["top"], s["bot"])):
                n_pos += 1                                                 # (R5) top > bottom with a confirmed top: the top is loaded as a point
    out["samples (PF_SAMPLE rows + samples known only from tests)"] = _bal(
        n_samples, q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id=? AND entity_kind='sample'", SRC_ID), 0)
    out["sample depth positions (samples that are new in the database)"] = _bal(
        n_pos, q("SELECT COUNT(*) FROM position WHERE source_id=? AND sample_id IS NOT NULL", SRC_ID), 0)
    n_ipos = 0
    for name in ("PF_SOIL_DESC", "PF_PERMAFROST_DESC"):
        tb = T[name]
        n_ipos += sum(1 for _n, r in counts(name)[1] if usable_depth(num(tb.get(r, "TOP_DEPTH")), num(tb.get(r, "BOT_DEPTH"))))
    out["interval depth positions"] = _bal(n_ipos, q("SELECT COUNT(*) FROM position WHERE source_id=? AND interval_id IS NOT NULL", SRC_ID), 0)
    # measurements by documented column
    for table, cols in (("PF_GEOTECH_TESTING", [(c, v) for c, v, *_ in GEOT_VARS]),
                        ("PF_PERMAFROST_DESC", [("PERCENT_ICE", "visible_ice_content"), ("TEMPERATURE", "sample_temperature")])):
        tb = T[table]
        rows_ok = counts(table)[1]
        for col, var in cols:
            cells = sum(1 for _n, r in rows_ok if tb.get(r, col))
            loadable = sum(1 for _n, r in rows_ok if yk_loadable(tb.get(r, col), var) and not (                # (source-complete review, 2026-10-27) grain skips
                table == "PF_GEOTECH_TESTING" and col in GRAIN_COLS and col in grain_not_loaded(tb.get(r, "SITE_ID"), grain_cells(tb, r)))
                and (tb.get(r, col) or "").strip() not in NO_DATA_CODES.get(col, ()))      # (verification round 6, 2026-10-29) MOISTURE 999.9: no data
            n_db = q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND source_locator=?", SRC_ID, f'{table}.CSV: column "{col}"')
            e = _bal(cells, n_db, cells - loadable)
            e["variable"] = var
            out[f'{table}.CSV: column "{col}"'] = e
    # identity: every merged borehole has its assertion
    n_merge = sum(1 for site, p in ld.plan.items() if p["relation"] == "merge" and site in ok_sites)
    out["boreholes attached to an existing sampling feature (occurrences with a match assertion)"] = _bal(
        n_merge, q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' AND match_assertion_id IS NOT NULL "
                   "AND source_locator GLOB 'PF_LOCATIONS.CSV: row *'", SRC_ID), 0)
    return out


def verify_spots(rn, ex):
    """The measurements picked while loading, re-read from the zip with the csv module alone and compared with the database."""
    res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
    cache = {}
    for mid, table, rowno, col, raw in rn.spot.get(COMP, []):
        res["checked"] += 1
        try:
            if table not in cache:
                cache[table] = ex.raw_rows(table)
            rows = cache[table]
            hdr = [h.strip() for h in rows[0]]
            r = rows[rowno]
            cell, site_f, id_f = r[hdr.index(col)].strip(), r[hdr.index("SITE_ID")].strip(), r[hdr.index("ID")].strip()
            m = rn.con.execute("SELECT m.value_as_given, m.unit_as_given, m.variable_code, m.sample_id, m.interval_id, m.source_locator, "
                               "COALESCE(o.source_locator, i.source_locator) FROM measurement m LEFT JOIN occurrence o ON o.occurrence_id = m.occurrence_id "
                               "LEFT JOIN interval i ON i.interval_id = m.interval_id WHERE m.measurement_id = ?", (mid,)).fetchone()
            if m is None:
                res["failed"].append({"measurement_id": mid, "problem": "not in database"})
                continue
            sf = rn.con.execute("SELECT COALESCE((SELECT sf_id FROM sample WHERE sample_id = ?), (SELECT sf_id FROM interval WHERE interval_id = ?))",
                                (m[3], m[4])).fetchone()[0]
            lab = rn.con.execute("SELECT label_as_given FROM occurrence WHERE entity_kind='sampling_feature' AND entity_id=? AND source_id=? "
                                 "AND source_locator GLOB 'PF_LOCATIONS.CSV: row *'", (sf, SRC_ID)).fetchone()
            ok = (m[0] == cell and m[5] == f'{table}.CSV: column "{col}"' and lab is not None and lab[0] == site_f
                  and (m[6] or "").startswith(f"{table}.CSV: row ID={id_f} #{rowno}"))
            if ok:
                res["passed"] += 1
            else:
                res["failed"].append({"measurement_id": mid, "db_value": m[0], "file_cell": cell, "db_borehole": lab[0] if lab else None,
                                      "file_borehole": site_f, "db_row_locator": m[6], "file_row_id": id_f})
            res["examples"].append({"file": f"{table}.CSV", "row": rowno, "column": col, "file_cell": cell, "database_value": m[0], "unit": m[1],
                                    "variable": m[2], "borehole": site_f, "row_id": id_f})
        except Exception as e:                                  # a re-read problem is a failed check, not a crash
            res["failed"].append({"measurement_id": mid, "problem": f"{type(e).__name__}: {e}"[:300]})
    return res


# ================================================================================================================
# main
# ================================================================================================================
def table_info(ex):
    info = {}
    for n in HEADERS_OF_TABLES:
        t = ex.table(n)
        if t is None:
            info[n] = {"in_zip": False}
            continue
        info[n] = {"in_zip": True, "data_rows": len(t.rows), "columns": t.n_cols, "rows_with_more_fields_than_the_header": t.malformed,
                   "rows_with_fewer_fields_than_the_header": t.short}
        if t.unavailable:
            info[n]["not_a_table"] = t.unavailable
    return info


def conventions():
    return {
        "unknown_coordinate_method_radius_m": UNKNOWN_RADIUS_M,
        "unknown_coordinate_method_basis": "COORD_ACQ is blank for 15,312 of 15,436 sites: location class 'precise_method_unstated', radius 100 m (the class default of the "
                                           "vocabulary; the NTGS loader uses 10 m where the source states a precision, this export states none)",
        "survey_grade_radius_m": "10 (COORD_ACQ 'GPS survey', 'DGPS', 'Survey': the class bound, no uncertainty is stated)",
        "handheld_gps_radius_m": "30 (COORD_ACQ 'GPS' dated from May 2000, or 'Avenza'); 100 (before May 2000, or undated)",
        "coordinate_conflict_rule": "latitude/longitude as given; the UTM position (NAD83, documented) only cross-checks it. Over 20 m apart: a qc_issue; if another UTM zone "
                                    "(6-11) reproduces latitude/longitude to 5 m the zone label is the error (info qc_issue, position confirmed); if the UTM fields are not a UTM "
                                    "position (easting outside 100,000-900,000 or northing outside 0-9,400,000) they are ignored; otherwise, and more than the class radius, "
                                    "uncertainty_unknown with the disagreement as radius (one of the two coordinates is wrong, which one is not known)",
        "frozen_state_rules": "ICE_CODE (X unfrozen; F, Fx, N, Nf, Nb, Nbn, Nbe, V*, ICE frozen or partially frozen), else a plain statement in PERMAFROST_DESC / "
                              "COMMENTS / SOIL_DESC (hedged, positional or mixed wording gives none), else SURFACE_THAW equal to the top of the row; "
                              "--no-text-state switches the wording rules off",
        "test_row_to_sample": "SAMPLE_NUMBER equal (or equal but for zero padding, '002' = '2') and, where both rows have a top depth, the same depth within 5 mm; "
                              "a row with no number joins the PF_SAMPLE row with no number at the same top depth when there is exactly one; anything else "
                              "(a lab number against a field number, a number that is not unique) joins the PF_SAMPLE sample whose depth range "
                              "contains the test depth (within 0.05 m) when exactly one does and it has no test row of its own (SC 2026-10-27); "
                              "otherwise the row gets a sample of its own: no guessing",
        "elevation_local_datum": "ELEVATION below 250 m south of 67 N is a local datum: not loaded as surface elevation, kept verbatim (SC 2026-10-27)",
        "grain_not_loaded": "KZK rows with SILT = CLAY: SILT loaded as fines_fraction_uscs, CLAY copy not loaded; rows whose grain classes are all 0: "
                            "not loaded (SC 2026-10-27)",
        "unfrozen_water_of_PF_PERMAFROST_TESTING": "183 values in 20 boreholes (AAM_ClintonCk_BH18-xx and YGS_* research boreholes), documented as unfrozen water content (%) and, for thawed samples, as gravimetric "
                                                   "ice content in percent of dry weight; the rows do not say which: kept verbatim, not loaded as a measurement (PI decision)",
        "sample_to_interval_link": "only where the sample lies inside one interval, or several that agree, with a known frozen state",
        "identity_merge_rule": "merged (no second sampling feature) only when a sample of the same depth (+-0.05 m) has the same laboratory values (>= 2 that are "
                               "not 0 or 100 %, none different), the same end date and the same hole depth (+-0.05 m) as a PIN / GSC Open File borehole; one of the two missing: "
                               "both boreholes kept, same_as (probable) between them; a borehole of the database is merged with at most one Yukon borehole",
        "sampling_feature_type_when_hole_type_blank": "borehole (HOLE_TYPE is blank for 13,941 of 15,436 sites)",
        "placeholders_not_loaded": "ELEVATION 0, HOLE_DEPTH 0, AZIMUTH -999 (point mass at zero): kept verbatim in the occurrence only",
        "dates": "Oracle two-digit years: 00-25 = 20xx, 26-99 = 19xx; a year outside 1940-2025 is not loaded as a date",
        "personal_data": "PROJECT_ENGINEER (names, initials) is not loaded; e-mail addresses in texts are replaced by a marker",
        "licence_code": "OGL-Yukon-2.0 (term added 2026-10-29); the terms found are in the source's licence_note"}


def main():
    global LIMIT, CHUNK, TEXT_STATE, MATCH
    ap = argparse.ArgumentParser(description="Load the Yukon Permafrost Database geotechnical export into the PSDB GeoPackage")
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--zip", default=str(ZIP_DEFAULT), help="the zip downloaded from the Yukon portal")
    ap.add_argument("--summary", default=str(OUT / "summary_yukon.json"))
    ap.add_argument("--limit", type=int, default=0, help="first N rows of PF_LOCATIONS (smoke tests only)")
    ap.add_argument("--chunk", type=int, default=CHUNK, help="boreholes per bundle")
    ap.add_argument("--no-match", action="store_true", help="do not look for boreholes that are already in the database")
    ap.add_argument("--no-text-state", action="store_true", help="frozen state from the ice codes and SURFACE_THAW only, not from the wording")
    a = ap.parse_args()
    LIMIT, CHUNK, TEXT_STATE, MATCH, db, t0 = a.limit, a.chunk, not a.no_text_state, not a.no_match, Path(a.db), time.time()
    ca.BUNDLES = BUNDLES                                          # ca.Runner.load writes the bundle JSON there
    summary_path = Path(a.summary)
    for p in (BUNDLES, db.parent, summary_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    problems = []

    def finish(summary):
        summary["problems"] = problems
        summary_path.write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        if problems:
            print("PROBLEMS (exit code 3, so that a job chained with --dependency=afterok does not start):\n  " + "\n  ".join(problems), flush=True)
            sys.exit(3)

    bad = check_helpers()
    if bad:
        problems += [f"hpc/canada_adapter.py changed, this script cannot rely on it: {x}" for x in bad]
        finish({"run": {"database": str(db), "seconds": round(time.time() - t0)}})
    zpath = Path(a.zip)
    if not zpath.is_file():
        problems.append(f"{zpath} not found: the PI downloads the zip in a browser (Cloudflare check) and copies it to $DATA/raw/yukon/")
        finish({"run": {"database": str(db), "zip": str(zpath), "seconds": round(time.time() - t0)}})
    try:
        ex = Export(zpath)
        if "PF_LOCATIONS.CSV" not in ex.names:
            raise KeyError("PF_LOCATIONS.CSV is not in the zip")
    except Exception as e:
        problems.append(f"{zpath} cannot be read as the Yukon export: {type(e).__name__}: {e}"[:400])
        finish({"run": {"database": str(db), "zip": str(zpath), "seconds": round(time.time() - t0)}})
    existed = db.exists()
    if existed:                                                   # append to the existing database, never recreate it
        con = sqlite3.connect(db)
        con.execute("PRAGMA foreign_keys = ON")
    else:
        con = loader.create_db(db)
    vocab = loader.vocab_of(con)
    refreshed = 0
    if any(c not in vocab.get(slot, set()) for slot, codes in USED_CODES.items() for c in codes):
        refreshed = loader.load_vocab(con)                        # INSERT OR REPLACE from nomenclature/vocab: only adds or updates terms
        con.commit()
        vocab = loader.vocab_of(con)
    missing = [(slot, c) for slot, codes in USED_CODES.items() for c in codes if c not in vocab.get(slot, set())]
    if missing:
        sys.exit(f"vocabulary terms missing in nomenclature/vocab: {missing}")
    known = {t: set() for t in validator.PK}                      # filled lazily: Runner.load asks the database per bundle
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    rn = YRunner(con, known, vocab)
    if not rn.nrc.loaded:
        sys.exit(f"NRC crosswalks not found under {ca.XW}")
    failed, ld = {}, None
    try:
        ld = load_yukon(rn, ex)
    except Exception as e:                                        # a changed input: log and report, do not crash silently
        import traceback
        failed[COMP] = f"{type(e).__name__}: {e}"[:600]
        print(traceback.format_exc()[-2500:], flush=True)
    loader.finalize(con)
    C, st = rn.ctx(COMP), rn.stats[COMP]
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    sha_ok = ex.sha256.startswith(EXPECT_SHA_PREFIX)
    summary = {"run": {"database": str(db), "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": LIMIT,
                       "identity_matching": MATCH, "frozen_state_from_wording": TEXT_STATE, "chunk": CHUNK,
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"), "seconds": round(time.time() - t0),
                       "build_failed": failed, "zip": {"path": str(zpath), "bytes": zpath.stat().st_size, "sha256": ex.sha256,
                                                      "sha256_is_the_export_this_script_was_tested_on": sha_ok, "readme": ex.readme,
                                                      "members": sorted(ex.z.namelist())},
                       "tables": table_info(ex), "conventions_for_pi_sign_off": conventions()},
               "sources": {}, "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in
                                            ("site", "sampling_feature", "interval", "sample", "aggregate", "measurement", "occurrence",
                                             "position", "method", "source", "source_citation", "qc_issue", "identity_assertion", "alternate_identifier")}}
    if not sha_ok:
        C.notes.append(f"the zip's sha256 {ex.sha256[:16]} differs from the export this script was tested on ({EXPECT_SHA_PREFIX}): the tables are read "
                       "by header name, but check the summary before trusting a new export")
    sid = C.extra.get("source_id")
    recon, spots = None, None
    if ld is not None and sid:
        try:
            recon = recon_yukon(rn, ld)
        except Exception as e:
            recon = {"error": f"{type(e).__name__}: {e}"[:300]}
            problems.append(f"reconciliation could not be computed: {recon['error']}")
        spots = verify_spots(rn, ex)
        C.extra["frozen_state_of_the_intervals_in_the_database"] = {
            f"{k} / {s}": n for k, s, n in con.execute("SELECT interval_kind, COALESCE(frozen_state, '(none)'), COUNT(*) FROM interval WHERE source_id=? "
                                                       "GROUP BY 1, 2 ORDER BY 1, 2", (SRC_ID,))}
        C.extra["frozen_state_basis_of_the_loaded_intervals"] = {" / ".join(k): v for k, v in sorted(ld.state_stats.items())}
        C.extra["samples_linked_to_an_interval_by_depth_containment"] = dict(ld.link_stats)
        C.extra["samples_linked_in_the_database"] = q(
            "SELECT COUNT(*) FROM sample s WHERE s.interval_id IS NOT NULL AND EXISTS (SELECT 1 FROM occurrence o WHERE o.entity_kind='sample' "
            "AND o.entity_id = s.sample_id AND o.source_id=?)", SRC_ID)
        C.extra["how_a_test_row_found_its_sample"] = dict(ld.sample_resolution)
        C.extra["identity_assertions_in_the_database"] = [
            {"entity_kind": k, "relation": r, "confidence": c, "count": n} for k, r, c, n in con.execute(
                "SELECT entity_kind, relation, confidence, COUNT(*) FROM identity_assertion WHERE asserted_by=? GROUP BY 1, 2, 3 ORDER BY 1, 2, 3", (RAISED_BY,))]
        def decision(s_, p):
            return {"yukon_site": s_, "existing_sf_id": p["sf_id"], "existing_label": p["label"], "confidence": p["confidence"],
                    "distance_m": round(p["dist"], 1), "samples_matched": len(p["smap"]), "evidence": p["evidence"], "conflict": p["conflict"]}
        C.extra["identity_decisions"] = {
            "boreholes_merged_into_an_existing_sampling_feature": [decision(s_, p) for s_, p in sorted(ld.plan.items()) if p["relation"] == "merge"],
            "boreholes_kept_separate_with_same_as": [decision(s_, p) for s_, p in sorted(ld.plan.items()) if p["relation"] != "merge"]}
        C.extra["identity_candidates_not_asserted"] = {
            "count": len(ld.weak), "first_80": ld.weak[:80],
            "note": "a PIN / GSC borehole with the same end day and the same hole depth within reach, but no sample of the same depth with the same laboratory "
                    "values in both records; two boreholes of a campaign often share day and depth, so nothing is asserted and both stay as they are"}
        C.extra["PF_PLAS_LIMIT_and_the_empty_tables"] = {n: (ld.T[n].unavailable or "empty") for n in HEADERS_OF_TABLES if not ld.T[n].rows}
    summary["sources"][COMP] = {
        "source_id": sid, "build_failed": failed.get(COMP), "rows_read": dict(C.read), "loaded_this_run": dict(st["loaded"]),
        "already_in_db_dropped": dict(st["already_in_db"]),
        "bundles": {"loaded": st["bundles_loaded"], "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
        "rejected": st["rejected"], "measurements_by_variable": dict(st["measurements_by_variable"]), "skipped": C.skipped,
        "columns_kept_verbatim_not_loaded_as_measurements": dict(C.kept_verbatim), "flags_on_loaded_rows": dict(C.flags),
        "counts": dict(C.counts), "notes": C.notes, "extra": C.extra,
        "in_database_for_this_source": ({
            "sampling_features_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
            "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
            "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
            "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
            "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
            "measurements_with_method": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND method_id IS NOT NULL", sid),
            "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid)} if sid else None),
        "counts_from_database": ca.per_source_counts(con, sid) if sid else None, "reconciliation": recon}
    summary["spot_checks_values_reread_from_the_source_files"] = {COMP: spots} if spots else {}
    unbalanced = [f"{k}" for k, e in (recon or {}).items() if isinstance(e, dict) and "balanced" in e and not e["balanced"]]
    summary["reconciliation_all_balanced"] = bool(recon) and not unbalanced and "error" not in (recon or {})
    summary["reconciliation_unbalanced_items"] = unbalanced
    summary["run"]["rejected_bundles_total"] = st["bundles_rejected"]
    print(json.dumps({"db_counts": summary["db_counts"], "failed": failed, "seconds": summary["run"]["seconds"],
                      "bundles": summary["sources"][COMP]["bundles"],
                      "spot_checks": [spots["checked"], spots["passed"]] if spots else None,
                      "reconciliation_all_balanced": summary["reconciliation_all_balanced"]}, indent=1), flush=True)
    if failed:
        problems.append(f"the load failed: {failed}")
    if sid is None and not failed:
        problems.append("the source bundle was rejected: nothing loaded")
    if st["bundles_rejected"]:
        problems.append(f"{st['bundles_rejected']} bundles rejected (see sources.{COMP}.rejected)")
    if unbalanced:
        problems.append(f"unbalanced reconciliation items: {unbalanced}")
    if spots and spots["failed"]:
        problems.append(f"{len(spots['failed'])} spot checks failed (see spot_checks_values_reread_from_the_source_files)")
    if spots is not None and spots["checked"] < SPOT_N and ca.SPOT_N <= SPOT_N and rn.spot_seen[COMP] >= SPOT_N:
        problems.append("fewer spot checks than planned")
    con.close()
    finish(summary)


if __name__ == "__main__":
    main()
