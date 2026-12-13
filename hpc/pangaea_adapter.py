"""Convert every downloaded PANGAEA dataset (harvest_databases/raw/pangaea/<id>/data.tab) into record
bundles and load them into one database: $PSDB/db/psdb.gpkg (or --db, for tests).

One adapter for the FORMAT, not per dataset. Rules (recorded in the bundles' curation notes):
- An event (core, exposure...) is keyed by its PANGAEA label + coordinates rounded to 0.01 deg. The same
  event in several datasets becomes ONE sampling feature; the same sample label (or depth interval) in it
  becomes ONE sample. That is the cross-dataset join. Every appearance is kept as an occurrence.
  A core column that varies within one event (Treat et al. 863695: "ID (Auth-Site-CoreID)") is part of the
  sampling-feature key. A label is never the whole key when one label covers several depths (audit F9).
- A dataset whose header says "Replaced by: ... PANGAEA.<new>" is skipped when <new> is harvested (audit F3).
- Each column is matched to its own "Parameter(s)" line BY POSITION, so repeated column names (two "Age dated
  std dev") keep their own method and comment and never overwrite each other (audit F5).
- Parameters map to nomenclature variables via measurement_variables.csv (PANGAEA name, then abbreviation; one
  name can carry several variables, chosen by unit), then hpc/pangaea_param_map_extra.csv (its rules with a unit
  pattern or override=1 come FIRST), then family rules (ages by METHOD/COMMENT, elements and ions by unit and
  material, brGDGTs, bare isotope names, range-named size fractions). A unit that cannot belong to the variable
  (a mass in g for a content in %, XRF counts for a dissolved ion) leaves the column unloaded. Unmapped and
  skipped parameters are NOT loaded; they are tallied (out/unmapped_parameters.csv, out/skipped_parameters.csv).
- Positions: "Depth sed" (below surface / sea floor) is preferred over "Depth ref" (below sea level, stored
  only as a derived elevation); a per-sample Height a.s.l. is the sample elevation; "Elevation of event" and a
  constant Altitude describe the feature, never the sample; "HEIGHT above ground/level" is height_above_base.
  Water samples get no depth below surface.
- Incubation and other time-step tables (a DOE / incubation-time column): sample properties are stored once;
  the variables that change with time go to series/series_point (x = time), one series per sample, column and
  experimental condition. A value repeated on several rows of one sample is stored once in every dataset.
- Values, units and labels are kept verbatim; the validator runs on every bundle before loading.
- Material and feature type are inferred from the dataset title and the event device; a row whose own type or
  description names ice or surface water overrides the title (rule recorded). Round 3: layer descriptions, the
  'Ice type' cell, the dated material of an ice-wedge dating table and solid-phase values in a pore-water table
  also decide the row's material; column checks on the table's own values (basis > 100 %, basis from the masses,
  BD from ice, δ14C holding δ13C, swapped min/max, depths in cm) are recorded in qc_note / derivation.
- Round 4 (2026-10-24): continuation rows inherit label and position; a commented 'Sample ID (...)'
  column keys samples when it tells rows apart; a 'Profile ID' keys features of a table without events; 'Day' is an incubation time; borrowed values (Reference column) and constant
  density fills are derived + questionable; the finest '< x' class of a class table is loaded.
- Round 5 (2026-10-27): a column that tells apart rows of one event, label and depth (sample comment, species,
  lab label outside dating tables, transect, date) keys separate samples; dissolved Ba2+/Sr2+/F-/TP/silicate, plain 'Clay', 'OM',
  water loss, S in SO4 and C-PEAT LOI-based carbon are loaded; GEOCODE 14C ages without method, model ages, hpd and se statistics;
  dated material decides the row material in every dating table; carbon stocks, thawed shear strength, per-TOC brGDGT, molar
  duplicates and dissolved CO2 are skipped; resampled series, constant runs, density fills, repeated borrowed values, 'no sample'
  events, flagged '#'/'?' cells, impossible 210Pb ages and DBD > WBD are flagged; area-centre coordinates get a wide radius;
  the authors scope tags of 2026-10-27 (53300, 905905/905911).
- Round 6 (2026-10-29,  group P; decision R05 / R06): S in SO4 already sulfate (ion balance), b2k calibrated ages -50 yr, 210Pb
  chronologies as pb210_age, EC mS/m that is mS/cm (ion balance), cumulative size columns with COMMENT bounds as class fractions (conversions
  said in the normalisation), interpolated C-PEAT rows derived + questionable, weather-station events moved to the study site, Location splits
  profiles, thin dating slices at one printed depth kept apart, whole-metre top/bottom replaced by 'Depth sed', wood labels and single peat
  lenses decide the material, frozen state from 'permafrost' / 'active layer' cells, HgT / SWC / MAGS / isotope 'Error' loaded, YMCA ice
  contents permuted against the AWI originals flagged, same_as assertions to the datasets a compilation re-publishes (TWIN_DATASETS);
  R05: only a measured TOC / TC moves a sample out of MAT_ORG; R06: AWI 'Pore-water analyses' are 1:25 sediment extracts (MAT_SED, basis note).
Writes <out>/summary_pangaea_adapter.json. Run: python hpc/pangaea_adapter.py [--db PATH] [--only id,id] [--limit N]
"""
import argparse
import sqlite3
import csv
import io
import json
import math
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, units, validator  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import adapter_kit  # noqa: E402  shared coordinate-precision helpers (source-complete review, 2026-10-27)
from material_cut import ORG_OC_PCT, ORG_OM_PCT, OM_TO_OC, CUT_REF  # noqa: E402  the MAT_SED / MAT_ORG cut (2026-11-04)

RAW = PSDB / "harvest_databases" / "raw" / "pangaea"
DB = PSDB / "db" / "psdb.gpkg"
OUT = PSDB / "hpc" / "out"
BUNDLES = DATA / "bundles" / "pangaea"
MAP_EXTRA = Path(__file__).resolve().parent / "pangaea_param_map_extra.csv"   # beside this script: a test copy reads its own
STRUCT = {"event", "latitude", "longitude", "elevation", "date/time", "sample label", "sample id",
          "sample code/label", "label", "sample", "height", "distance", "comment", "comm", "comm 2", "comm 3",
          "event label", "core", "site"}
META = {"identification", "reference/source", "author(s)", "country", "area/locality", "location", "code",
        "campaign", "lake", "data source", "persistent identifier", "sample comment", "method comment",
        "sample number", "number", "ordinal number", "profile id", "id (auth-site-coreid)", "position",
        "type of study", "sampling date", "replicate", "sample type", "sample position", "sample thickness",
        "layer thickness", "uncertainty class", "reference", "species", "taxon/taxa", "region", "state",
        "age, comment"}
LABEL_COLS = ("Sample label", "Sample ID", "Sample code/label", "Label", "Sample")
ELEMENTS = {"aluminium", "aluminum", "arsenic", "barium", "calcium", "chromium", "cobalt", "copper", "iron", "lead",
            "magnesium", "manganese", "nickel", "phosphorus", "potassium", "rubidium", "silicon", "sodium",
            "strontium", "sulfur", "titanium", "vanadium", "zinc", "zirconium", "yttrium", "lithium", "cadmium",
            "molybdenum", "uranium", "thorium", "scandium", "bromine", "chlorine", "gallium", "niobium"}
# dissolved-ion variables (canonical mg/L): a solid-phase or %-given element is not one of them (audit 2026-10-16)
IONS = {"ca", "na", "k", "mg", "si_dissolved", "cl", "so4", "hco3", "no3", "nh4", "po4", "br"}
WATERY = ("MAT_ICE", "MAT_WATER_MELT", "MAT_WATER_PORE", "MAT_WATER_REF", "MAT_WATER_CRYOPEG", "MAT_GAS_ICE")
# material class of the sample join (authors' decision 2c, 2026-10-24): an ice / meltwater / pore-water record and a sediment / peat record
# published under one Sample ID are two samples, the first a child of the second (sample.parent_sample_id). Other materials join either.
MAT_CLASS = {"MAT_ICE": "water", "MAT_WATER_MELT": "water", "MAT_WATER_PORE": "water", "MAT_GAS_ICE": "water",
             "MAT_SED": "solid", "MAT_ORG": "solid", "MAT_REMAINS": "solid", "MAT_ROCK": "solid"}
FRACTIONS = {"clay_fraction", "silt_fraction", "sand_fraction", "gravel_fraction", "grain_size_class_fraction"}
# measured on the solid phase: a row with one of these is a sediment sample, whatever a pore-water title says (R3, P3-02)
SOLID = FRACTIONS | {"total_carbon", "total_organic_carbon", "total_nitrogen", "total_inorganic_carbon", "total_sulfur",
                     "calcium_carbonate", "grain_size_mean", "grain_size_sorting", "magnetic_susceptibility_volume",
                     "magnetic_susceptibility_mass", "dry_bulk_density", "wet_bulk_density", "bulk_density_unspecified",
                     "water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_volumetric",
                     "ice_content_gravimetric", "ice_content_gravimetric_wet", "ice_content_volumetric",
                     "ice_content_unspecified", "d13c_toc", "toc_tn_ratio_mass", "cn_ratio_atomic", "loss_on_ignition",
                     "hg_total"}
WATER_ISO = {"d18o_water", "d2h_water", "d_excess"}
# contents and concentrations that cannot be negative (source-complete review, 2026-10-27: negative Si / TIC flagged questionable)
NONNEG = re.compile(r"(?<!radio)carbon|nitrogen|sulfur|^element_concentration|oxide|_fraction$|content|density|^(ca|na|k|mg|cl|so4|hco3|no3|nh4|"
                    r"po4|br|si_dissolved|hg_total|loss_on_ignition|doc)$")
HYPHENS = str.maketrans({c: "-" for c in "‐‑‒–−"})   # 917712 'ice‐wedges' (U+2010)


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").translate(HYPHENS).lower().strip()
    return re.sub(r"\s+", " ", s)


def split_col(col):
    """'TOC [%] (wt%)' -> ('TOC', '%', 'wt%');  'Depth soil [m] (Layer Top)' -> ('Depth soil', 'm', 'Layer Top')"""
    m = re.match(r"^(.*?)(?: \[([^\]]*)\])?(?: \((.*)\))?$", col.strip())
    return (m.group(1).strip(), m.group(2), m.group(3)) if m else (col.strip(), None, None)


def load_mapping():
    """norm(key) -> [variable codes] (one PANGAEA name can stand for several variables that differ by unit or method:
    'Carbon, organic, total' is TOC % or SOC density kg/m**3; the unit chooses), and the rules of the extra file
    (rows with a unit/comment pattern or override=1: checked before everything else)."""
    m, rules = {}, []
    for r in csv.DictReader(open(PSDB / "nomenclature" / "vocab" / "measurement" / "measurement_variables.csv",
                                 encoding="utf-8")):
        if r["pangaea_status"] in ("exact", "narrower", "broader") and r["variable_code"]:
            for k in (r["pangaea_parameter_name"], r["pangaea_parameter_abbreviation"]):
                if k and r["variable_code"] not in m.get(norm(k), []):
                    m.setdefault(norm(k), []).append(r["variable_code"])
    for r in csv.DictReader(open(MAP_EXTRA, encoding="utf-8")):
        if (r.get("unit") or r.get("comment") or r.get("override") or "").strip():
            rules.append({"key": norm(r["key"]), "code": r["variable_code"], "unit": (r.get("unit") or "").strip(),
                          "comment": (r.get("comment") or "").strip(), "note": r.get("note") or ""})
        elif r["variable_code"] not in m.get(norm(r["key"]), []):
            m.setdefault(norm(r["key"]), []).append(r["variable_code"])
    return m, rules


# --- unit dimension: a mapping guard only (normalisation itself is central, schema/gidb/units.py) ---------------
_P = r"(?:p|n|µ|μ|u|m|k)?"


def unit_dim(u):
    s = norm(u).replace(" ", "")
    if not s:
        return None
    if s in ("%", "wt%", "vol%", "%dm", "%wt", "%vol", "perc", "percent"):
        return "percent"
    if re.fullmatch(r"#|cts|counts?|cps|cts/s|counts/s", s):      # cps: XRF scanner counts per second (945355)
        return "count"
    if re.fullmatch(r"#/(cm\*\*3|cm3|ml)", s):
        return "count_per_volume"
    if re.fullmatch(rf"{_P}g/(cm\*\*3|cm3|m\*\*3|m3|dm\*\*3)", s):
        return "density"
    if re.fullmatch(rf"{_P}(g|mol|eq)/(l|dm\*\*3)", s):
        return "per_volume_liquid"
    if re.fullmatch(rf"{_P}(g|mol|eq)/{_P}g|ppm|ppb", s):
        return "mass_ratio"
    if re.fullmatch(rf"{_P}g", s):
        return "mass"
    return None


CANON_DIM = {"percent": "percent", "ug_per_g": "mass_ratio", "ng_per_g": "mass_ratio", "mg_per_g": "mass_ratio",
             "mg_per_g_SOC": "mass_ratio", "g_per_kg": "mass_ratio", "mg_per_L": "per_volume_liquid",
             "ug_per_L": "per_volume_liquid",
             "g_per_cm3": "density", "count": "count", "count_per_cm3": "count_per_volume"}


def unit_fits(unit, code, canon, watery):
    """False only when the unit given cannot belong to the variable (unknown units pass: central rules decide)."""
    d, c = unit_dim(unit), CANON_DIM.get(canon.get(code) or "")
    if not d or not c or d == c or {d, c} in ({"percent", "mass_ratio"}, {"density", "per_volume_liquid"}):
        return True                                                   # g/m**3 of DOC = mg/l
    # ng/g of ice = a concentration in the melt, for the dissolved-ion variables only (not a bulk-sediment element)
    return {d, c} == {"per_volume_liquid", "mass_ratio"} and watery and code in IONS


# --- ages: the variable follows the parameter's METHOD/DEVICE and COMMENT (audit F5) -----------------------------
def age_kind(text, method=""):
    t, m = norm(text), norm(method)
    if re.search(r"u/th|uranium|230th|th/u|\bu-th\b", t):
        return "u_th_age"
    if re.search(r"210pb|pb-210|lead-210|137cs|cs-137|caesium|cesium", t):
        return "pb210_age"
    if re.search(r"irsl|ir-osl|infrared|pirir|feldspar", t):
        return "irsl_age"
    if re.search(r"\bosl\b|optical|lumines|thermolum|\btl\b", t):
        return "osl_age"
    if re.search(r"^tephra|tephrochron", t):
        # (source-complete review, 2026-10-27, P3 863692) 'Method comm' = 'Tephra' (29 rows): an age assigned by correlation with a dated eruption (White
        # River Ash, Mazama), not a radiocarbon measurement of the sample
        return "age_unspecified"
    if re.search(r"uncalibrat|\buncal\b|conventional|raw ages?\b", t):
        return "radiocarbon_age"
    # 804606 'Age expressed in calendar kilo years BP, usually date other than radiocarbon' (up to 423 ka): not a calibrated 14C
    # age; 933102 'Modelled median calibrated age': an age-depth model output, not a dated sample (R5, batches 2/23)
    if re.search(r"other than radiocarbon|non-?radiocarbon|modell?ed|interpolat|age[- ]depth|age model", t):
        return "age_unspecified"
    if re.search(r"calibrat|intcal|\bcalib\b|calendar|\bcal\.? ?(yr|bp|ka|a)\b|marine\d\d|shcal|oxcal|bchron|bacon", t):
        return "calibrated_age"
    if "b2k" in t and not re.search(r"14c|radiocarbon|\bams\b|micadas", m):
        return "calibrated_age"
    if re.search(r"14c|radiocarbon|\bams\b|micadas|accelerator|scintillation|gas decay|gas proportional", t):
        return "radiocarbon_age"
    return None


AGE_VALUE = {"age, dated", "age", "age model"}
AGE_ERROR = {"age, dated, standard deviation", "age, dated standard deviation", "age, dated, error", "age, error",
             "age, uncertainty", "age, dated standard error", "age, dated, standard error"}
STAT_SUFFIX = re.compile(r"(?:,\s*range)?(?:,\s*|\s+)(minimum(?:/young)?|maximum(?:/old)?|mean|median|standard deviation)$")
STAT_OF = {"minimum": "min", "minimum/young": "min", "maximum": "max", "maximum/old": "max", "mean": "mean",
           "median": "median", "standard deviation": "sd", "min": "min", "max": "max", "average": "mean"}
# a spread column ('Iron, standard deviation [±]', 'Fraction modern carbon, error [±]') is the sd/se of the value column
# just before it (round 2, R2-12/R2-83: 965375 'NO3 std dev' follows [NO2]- and is its sd; 811366 'Carbon, organic,
# standard deviation' follows 'Carbon, organic, mass per area', not TOC %). Range bounds (min/max/median) in between
# are skipped (422500: δ18O, min, max, std dev). Ages keep their own rule (age_codes).
SPREAD = re.compile(r"(?:,\s*|\s+)(standard deviation|standard error|error|uncertainty)$")
RANGE_SUFFIX = re.compile(r"(?:,\s*range)?(?:,\s*|\s+)(minimum(?:/young)?|maximum(?:/old)?|median)$")


def err_stat(r):
    """statistic of an age error column of a non-14C age: 'se' when the name says standard error (863692 'Age std e' = 'Age, dated
    standard error'), 'range' for the half-width of a highest-posterior-density range (873563 'Range of highest posterior density
    (hpd) in years'), else 'sd' (R5, batches 17/18/25/26)"""
    if "standard error" in norm(r["name"]):
        return "se"
    if re.search(r"highest posterior density|\bhpd\b", norm(r.get("pcomment") or r.get("comment") or "")):
        r.setdefault("qc_note", "half-width of the highest-posterior-density (hpd) range of the calibration (COMMENT), not a "
                                "standard deviation (R5, batch 27)")
        return "range"
    return "sd"


def comment_stat(comment):
    """'mean' / 'min' / 'max' as the comment's first word (809990, 962300) -> statistic"""
    first = re.split(r"[,;]", norm(comment))[0].strip()
    return STAT_OF.get(first)


def dataset_title(meta):
    """data.tab headers have no Title line: the title sits in the citation, between '(YEAR): ' and
    '. PANGAEA' (2026-10-13 fix: before it, every title was empty and the title rules never fired)."""
    cit = (meta.get("Citation") or [""])[0]
    m = re.search(r"\(\d{4}[a-z]?\):\s*(.+?)\.?\s*PANGAEA\b", cit) or re.search(r"\(\d{4}[a-z]?\):\s*(.+)", cit)
    return m.group(1).strip() if m else ""


def read_tab(path):
    """meta, column headers, rows as LISTS (a dict would merge repeated column names)"""
    text = path.read_text(encoding="utf-8", errors="replace")
    head, body = text.split("*/\n", 1)
    meta, key = {}, None
    for line in head.splitlines()[1:]:
        if line.startswith("\t") and key:
            meta[key].append(line.strip())
        elif ":\t" in line:
            key, val = line.split(":\t", 1)
            meta[key] = [val.strip()]
    rdr = list(csv.reader(io.StringIO(body), delimiter="\t"))
    n = len(rdr[0])
    return meta, rdr[0], [(r + [""] * n)[:n] for r in rdr[1:] if any(c.strip() for c in r)]


def parse_events(meta):
    ev = {}
    for e in meta.get("Event(s)", []):
        parts = [p.strip() for p in e.split(" * ")]
        label = re.sub(r"\s*\(.*\)$", "", parts[0]).strip()
        d = {"label": label, "full": parts[0]}
        for p in parts[1:]:
            if ": " in p:
                k, v = p.split(": ", 1)
                d[k.strip().upper()] = v.strip()
        ev[label] = d
    return ev


def param_list(meta):
    """one dict per 'Parameter(s)' line, in column order: name, unit, abbr, METHOD/DEVICE and COMMENT as given"""
    out = []
    for p in meta.get("Parameter(s)", []):
        parts = [x.strip() for x in p.split(" * ")]
        m = re.match(r"^(.*?)(?: \[([^\]]*)\])? \(((?:[^()]|\([^()]*\))+)\)$", parts[0])
        kv = {k.strip().upper(): v.strip() for k, v in (x.split(": ", 1) for x in parts[1:] if ": " in x)}
        name, unit, abbr = (m.group(1), m.group(2), m.group(3)) if m else (parts[0], None, parts[0])
        out.append({"name": name.strip(), "unit": unit, "abbr": abbr.strip(), "method": kv.get("METHOD/DEVICE"),
                    "comment": kv.get("COMMENT"), "geocode": any(x.upper() == "GEOCODE" for x in parts[1:])})
    return out


def column_params(cols, plist):
    """column i -> its parameter. PANGAEA writes one column per parameter line, in order (all but 2 of 1141
    harvested datasets); otherwise the n-th column with an abbreviation takes the n-th parameter with it."""
    if len(plist) == len(cols):
        return plist
    by_abbr, seen, out = defaultdict(list), Counter(), []
    for p in plist:
        by_abbr[p["abbr"]].append(p)
    for col in cols:
        abbr, unit, comment = split_col(col)
        k = seen[abbr]
        seen[abbr] += 1
        lst = by_abbr.get(abbr) or []
        out.append(lst[k] if k < len(lst) else {"name": abbr, "unit": unit, "abbr": abbr, "method": None,
                                                 "comment": comment, "geocode": False})
    return out


def licence_code(meta):
    t = " ".join(meta.get("License", [])).replace("-", "").replace(" ", "").lower()
    for code in ("CC-BY-NC-ND-3.0", "CC-BY-NC-SA-3.0", "CC-BY-NC-3.0", "CC-BY-ND-3.0", "CC-BY-3.0", "CC-BY-4.0", "CC0-1.0"):
        if code.replace("-", "").lower() in t:
            return code
    return "licensing_unknown"


def pos_unit(u):
    """'m a.s.l.' -> 'm' (the axis already says a.s.l.); cm, mm kept; anything else -> None"""
    u = (u or "m").strip().lower()
    for k in ("cm", "mm", "m"):
        if u == k or u.startswith(k + " "):
            return k
    return None


def to_m(v, unit):
    x = fnum(v)
    u = pos_unit(unit)
    return None if x is None or u is None else round(x * {"m": 1, "cm": 0.01, "mm": 0.001}[u], 4)


# Ice form (descriptive) and genesis (only where the source names it), authors' decision 2026-10-06/13.
# First match wins on a sample's own ice-type text; a dataset TITLE is used only when it names one form.
ICE_RULES = [
    (r"non[- ]massive", None, None),   # Couture 'Non-massive intrasedimental ice' (868912) is not massive ice (R2-37)
    (r"tabular", "FORM_TABULAR", None),
    (r"buried (basal )?glacier|basal glacier", "FORM_MASSIVE", "GEN_BUR_GLAC"),
    (r"intrasedimental|segregated[- ]intrusive", "FORM_MASSIVE", "GEN_SEGINTR"),
    (r"buried lake", "FORM_MASSIVE", "GEN_BUR_LAKE"),
    (r"pingo", "FORM_MASSIVE_IRREG", "GEN_PINGO"),
    (r"buried snow|firn", "FORM_MASSIVE", "GEN_BUR_SNOW"),
    (r"thermokarst[- ]cave|pool ice", "FORM_MASSIVE_IRREG", "GEN_TKCAVE"),
    (r"massive", "FORM_MASSIVE", None),
    (r"ice[- ]wedge|wedge[- ]ice|wedges?", "FORM_WEDGE", "GEN_WEDGE"),
    (r"veins?", "FORM_VEIN", "GEN_VEIN"),
    (r"ice lens|segregat", "FORM_LENS", "GEN_SEG"),
    # (source-complete review, 2026-10-27, P2 615810) 'texture ice' (texturnyi led) is the cryostructure-forming ice of the frozen sediment, mostly segregated
    # lenses and reticulate ice at Mamontovy Khayata: not pore ice. No form code; ice_type_as_given keeps the source's term
    (r"texture ice", None, None),
    (r"pore ice|ice[- ]cement", "FORM_PORE", "GEN_PORE"),   # 939382 'Ice-cement'
]


def ice_from_text(text):
    text = (text or "").translate(HYPHENS)
    for rx, form, gen in ICE_RULES:
        if re.search(rx, text, re.I):
            return form, gen
    return None


def title_forms(title):
    return {form for rx, form, _ in ICE_RULES if form and re.search(rx, (title or "").translate(HYPHENS), re.I)}


def coord_uncertainty_m(lat_s, lon_s, lat):
    """PANGAEA pads event coordinates to 6 decimals ('73.300000 141.500000', 904086): the decimals that count are the
    printed ones without the padding zeros (3 or more trailing zeros), or whole minutes ('68.616667' = 68°37').
    R2-25: before, every such event got the 6-decimal cell (< 1 m), floored at 10 m.
    (source-complete review, 2026-10-27, P1/P3/P4) every trailing zero is padding, not only a run of 3 or more: Treat 863695/863692 '56.630 -76.130' and YMCA
    '74.0600 136.0800' are 0.01 deg values (radius ~60 m / 10 m before). The decimals of each coordinate are counted alone (shared
    hpc/adapter_kit.py helpers): a whole-degree print beside a decimal one stays whole-degree (P3-07)."""
    d =(adapter_kit.significant_decimals(lat_s, padded=True), adapter_kit.significant_decimals(lon_s, padded=True))
    unc = adapter_kit.implied_radius_m(lat_s, lon_s, lat, padded=True, decimals=d) if None not in d else 0
    if all(re.fullmatch(r"-?\d+\.\d{5,}", s) and parse._is_minute_value(s) for s in (lat_s.strip(), lon_s.strip())):
        half = 0.5 / 60 * 111_320.0                                   # half a minute of arc, in m
        unc = max(unc, round(math.hypot(half, half * math.cos(math.radians(lat))), 1))
    return unc


def fnum(s):
    try:
        return float(str(s).replace(",", "."))
    except (TypeError, ValueError):
        return None


def sf_type(title, device):
    t, d = title.translate(HYPHENS).lower(), (device or "").lower()
    if any(w in t for w in ("ice wedge", "ice-wedge", "massive ice", "tabular")):
        return "ice_body"
    if any(w in d for w in ("drill", "core", "corer", "sipre", "auger")):
        return "core"
    if "pit" in d or "soil pit" in t:
        return "pit"
    if any(w in t for w in ("exposure", "outcrop", "cliff", "bluff", "section", "yedoma", "headwall", "slump")):
        return "exposure"
    return "grab_locality"


ICE_BODY_WORDS = ("ice wedge", "ice-wedge", "wedge ice", "massive ice", "tabular ice", "buried ice", "pingo ice")
ENCLOSING = re.compile(r"enclosing|host sediment|and (?:the )?(?:surrounding )?sediments?\b|\bsediments? and|deposits? and|and deposits?")
# "ground ice" alone is ambiguous: "ground ice content" describes sediment samples, "isotopes of ground ice"
# describes ice samples. Only measurements made ON the ice make the samples ice.
ICE_CHEM = re.compile(r"isotop|hydrochem|chemi|\bions?\b|dissolved|\bdoc\b|trace element|heavy metal|composition|methane|\bgas")
NOT_ICE_SAMPLES = re.compile(r"ice content|soil organic|sediment content")
SURFACE_WATER = re.compile(r"\b(surface|terrestrial|inland|lake|river|pond|stream|rain|snow)[- ]?waters?\b|\brainwater\b")
# a title that says the samples are water or ice: pH is the water's pH, a bare δ18O is the water's (mapping only)
TITLE_WATER = re.compile(r"\b(pore[- ]?waters?|waters?|meltwater|hydrochem\w*|limnolog\w*|ground[- ]ice|ice[- ]cores?|"
                         r"ice[- ]wedges?|wedge ice|massive ice|segg?regated ice)\b")
WATER_METHOD = re.compile(r"^(ground ice|ice|melt ?water|pore ?water|supernatant)\b")
NOT_TITLE_WATER = re.compile(r"water[- ]soluble|water extracts?|water content|water[- ]ice|ground[- ]ice content")
NOT_WATER_ISO = re.compile(r"carbonat|\bcarb\b|ostracod|shell|stalagm|speleothem|calcite|foram|methane|\bch4\b|\bco2\b|"
                           r"\bgas\b|diatom|cellulose|bone|tooth|collagen|n-alkane|lipid|nitrate|sulfate|phosphate")
NOT_WATER_TITLE = re.compile(r"carbonat|ostracod|shell|stalagm|speleothem|calcite|foram|diatom|cellulose|bone|tooth|collagen")
NAMED_ICE = re.compile(r"\b(segg?regat\w*|massive|wedge|vein|texture|intrasedimental|buried|tabular|lens|pingo|cave) ice\b")


TITLE_PEAT = re.compile(r"\bpeat\b")
NOT_TITLE_PEAT = re.compile(r"sediment|mineral|soil|humus|yedoma|peat plateau|\bice\b|water|\blakes?\b")   # 'Lake785_core4
# peat core' (890437) is a peat core (R3, P3-02)
# an 'ice core' whose abstract says the ice covers a river or lake is river/lake ice, not ground ice (913279, R2-72)
# (2026-11-05) 'Radiocarbon dating of organic material from the upper yedoma horizons of the Pleistocene polygonal ice wedge complexes'
# (939395), 'Compiled radiocarbon ages of different types of organic material collected from the Siberian ice-wedge complex' (933667):
# an ice-wedge complex is the deposit (yedoma); organic material dated from it is not ice
DATED_ORGANIC_IN_COMPLEX = re.compile(r"organic (?:material|matter)\b.*\bice[- ]wedge complex")
ABSTRACT_SURFACE_ICE = re.compile(r"\b(river|lake)[- ]ice\b|ice (?:that )?covers? the (river|lake)")


def material(title, abstract=""):
    t = title.translate(HYPHENS).lower()
    if re.search(r"pore[- ]?water", t):          # also 'Pore-water analyses' (881465 and 13 siblings)
        return "MAT_WATER_PORE", "title mentions pore water"
    if re.search(r"\bice cores?\b", t) and ABSTRACT_SURFACE_ICE.search((abstract or "").lower()) and \
            not re.search(r"ground[- ]ice|permafrost|wedge|massive|pingo|segreg", t):
        return "MAT_WATER_REF", "ice core of river/lake ice (abstract: ice covering the river/lake), not from permafrost"
    if SURFACE_WATER.search(t) and not re.search(r"\bice\b|sediment|soil|peat|permafrost|core", t):
        return "MAT_WATER_REF", "title names surface water (water not from permafrost)"
    if DATED_ORGANIC_IN_COMPLEX.search(t):
        return "MAT_SED", ("title dates organic material of an ice-wedge complex, a deposit: the samples are its sediment, not "
                           "wedge ice (939395, 933667; 2026-11-05)")
    if any(w in t for w in ICE_BODY_WORDS):
        if ENCLOSING.search(t):
            return "MAT_SED", ("title names an ice body and its enclosing sediments; per-sample material not "
                               "resolved, left at the sediment default")
        return "MAT_ICE", "title names an ice body"
    if re.search(r"ground[- ]ice", t) and ICE_CHEM.search(t) and not NOT_ICE_SAMPLES.search(t):
        return "MAT_ICE", "title names measurements made on ground ice"
    if NAMED_ICE.search(t) and ICE_CHEM.search(t) and not NOT_ICE_SAMPLES.search(t) and not ENCLOSING.search(t):
        return "MAT_ICE", "title names measurements made on a named ground-ice type"   # 809990 'seggregated ice'
    if TITLE_PEAT.search(t) and not NOT_TITLE_PEAT.search(t):     # 'peat core', 'peat properties' (863695, 890407)
        return "MAT_ORG", "title names peat (and no sediment, soil, ice or water)"
    return "MAT_SED", "default: sediment (title names no ice body, ground-ice chemistry or water)"


# A row's own type/material/description cell overrides the title material when it plainly names ice or surface
# water (967485 Type 'Ice'; 615810 'surface water', 'rain water', 'snow patch'; 951024 'Intrapolygon pond').
ROW_MAT_COLS = re.compile(r"^(sample type|type|sample material|material|polygon type|description|sample description|"
                          r"type of sample|habitat|water body|lithology/composition/facies|sediment type|peat)$")
# comment columns name the material only in a short cell (907525 Comm 2 'massive pingo ice', 'segregation ice')
ROW_COMMENT_COLS = re.compile(r"^comment(?: \d)?(?: \(continued\))?$")
ROW_ICE = re.compile(r"\bice\b")
ROW_WATER = re.compile(r"\b(water|pond|lake|river|stream|creek|rain|snow|spring|seawater|sea water|groundwater)\b")
NOT_PLAIN = re.compile(r"\b(sediments?|sedimentary|sand|silt|clay|gravel|peat|soil|mud|loam|deposits?|rich|poor|content|"
                       r"bearing|cemented|with|organic|bank|exposure|terrace|shore|bluff|cliff|outcrop|bottom|bed|core|pore|"
                       r"plant|moss|inclusions?|lichen|sphagnum|sedges?|wood|roots?|detritus|table|submerged|extracts?|"
                       r"leachate|cast|pseudom\w*|complex|outside|near|below|above|under|paleosol|permafrost|mineral|"
                       r"moraines?|till|outwash|thrust)\b")   # 922724 'ice wedge cast', 'alevrit, ice complex' are sediment;
# 'Ice-thrust moraine' (884689, 987813 lithology of a terrain unit) is a glacial deposit, not ice (R3, P3-02)
ROW_SURFACE_ICE = re.compile(r"\b(river|lake|sea|pond|lagoon)[- ]ice\b")      # 913279-type river ice (R2-72)
ROW_MELT = re.compile(r"\bmelt ?water\b")                                     # 960986 'permafrost meltwater'
ROW_PEAT = re.compile(r"\bpeat\b")
ROW_REMAINS = re.compile(r"\b(wood|twigs?|roots?|rootlets?|stems?|branch(es)?|bark|leaf|leaves|leave|needles?|seeds?|"
                         r"ramules?|cones?|charcoal|bones?|tooth|teeth|tusks?|insects?|macro ?fossils?|plant remains|"
                         r"birch|larch|willow|alder|spruce|pine|betula|larix|salix|alnus|picea|pinus)\b")
# (verification round 6, 2026-10-29) a sample LABEL naming wood ('Bkh 4 Holz alder', 884069): German 'Holz', 'wood', twigs, bone, tusk
LABEL_REMAINS = re.compile(r"\b(holz|wood|twigs?|bones?|tusks?)\b")
MIXED = re.compile(r"\b(with|rich|poor|bearing|inclusions?|content|cemented|layer|lenses|fragments?|pieces?)\b")
MINERAL_WORDS = re.compile(r"\b(sand|silt|clay|gravel|soil|paleosol|humus|mud|loam|sediments?|ice|water|deposits?|"
                           r"detritus)\b")
ROW_MINERAL = re.compile(r"^(mineral|limnic|lacustrine)$")                   # Treat 863695 peat type / lithology


def row_material(text, column=""):
    """-> (material, rule, scope tag or '') when the row's own cell plainly names its material, else None (R2-84/26/27/
    72/33/69: ice form, peat, wood, river ice, meltwater and moss polster from the row, overriding the title)"""
    t, col = norm(text), norm(column)
    if not t or (ROW_COMMENT_COLS.match(col) and len(t.split()) > 4):
        return None
    said = f"row says {text.strip()[:80]!r}"
    if re.search(r"moss polsters?|moss cushions?", t):   # 965425: modern vegetation (pollen/testate trap), not permafrost
        return "MAT_ORG", f"{said} (modern vegetation sample)", "[scope:out:other: moss polster]"
    if ROW_SURFACE_ICE.search(t):
        return "MAT_WATER_REF", f"{said} (surface ice, not from permafrost)", ""
    if ROW_MELT.search(t) and not re.search(r"extract|leachate", t):
        if re.search(r"snow|glacier|surface|rain", t):
            return "MAT_WATER_REF", f"{said} (water not from permafrost)", ""
        return "MAT_WATER_MELT", f"{said} (meltwater of ground ice)", ""
    if not NOT_PLAIN.search(t) and "+" not in t:          # 905905 'Mineral permafrost + Seawater' is a mixture
        # a comment must name the ice type (945285), or say 'Ice sample' (967494 KOB16-T7-3-6, source-complete review, 2026-10-27)
        if ROW_ICE.search(t) and (not ROW_COMMENT_COLS.match(col) or ice_from_text(t) or t == "ice sample"):
            return "MAT_ICE", said, ""
        # a 'Water' layer inside a core's lithology or peat-type column (Treat 863695: 475 layers) is water, out of scope;
        # the core itself stays (authors' decision 5b, 2026-10-21)
        if t == "water" and (col.startswith("lithology") or col == "peat"):
            return ("MAT_WATER_REF", f"{said} (water layer of a core: PI decision 5b)",
                    "[scope:out:water: water layer of a core (PI decision 5b, 2026-10-21)]")
        if ROW_WATER.search(t) and not col.startswith("lithology") and col != "peat":
            return "MAT_WATER_REF", f"{said} (water not from permafrost)", ""
    if MIXED.search(t) or MINERAL_WORDS.search(t):
        return None
    if ROW_PEAT.search(t):
        return "MAT_ORG", f"{said} (peat)", ""
    # 'Wood', 'Needles of larch' as a sample type (919176); in a lithology or peat-type column 'Sedge-moss-wood' and
    # 'Wood' are peat types (Treat 863695), left to the dataset default
    # Only a sample-type/material column says what the sample IS ('scattered plant remains' in a comment or
    # description column describes a sediment: 859305, 727705)
    if ROW_REMAINS.search(t) and len(t.split()) <= 3 and "," not in t and \
            re.fullmatch(r"sample type|type|sample material|material|type of sample", col):
        return "MAT_REMAINS", f"{said} (macro-remains: wood, plant parts, bone)", ""
    if ROW_MINERAL.match(t):
        return "MAT_SED", f"{said} (mineral or limnic layer)", ""
    return None


# the authors scope decisions of 2026-10-27, per dataset, as sample-level tags (read by scope_check SCOPE_TAG):
# - 53300 (Notholt, NE Greenland and Svalbard): the German 'Comment' names the material first ('Pflanze, Salix polaris/Rand des
#   Plateaus/Blatt', 'Sediment/Kleiner Fluß/1,2 % Corg', 'Boden/Plateau/0 % Corg'); a part row ('b, Blatt', '/aus Kalk .../b, Blatt')
#   names it last. Living plants, mosses, lichens -> out; river / stream sediment -> out; soil ('Boden') stays in. Other material
#   (lake or beach sediment, coal, dung, snow) is left to the dataset scope
# - 905905 (Tanski): the 'PSI-xx' rows are laboratory incubations of permafrost with seawater -> out; SlpD14-PS* field samples stay
NOTHOLT_PLANT = re.compile(r"^(?:pflanze\w*|moos\w*|flechte\w*|stein mit flechte|gras\w*|blatt|stengel\w*|algen?)\b|^\w+ fl\.")
NOTHOLT_RIVER = re.compile(r"flu(ß|ss)|flü(ß|ss)chen|\bbach\b|elva\b|strömend|fließend")


# source errors found by the audit that the loader cannot correct: the value is kept and flagged (R5, batch 28)
SOURCE_FLAGS = {("927867", "Sr [mg/kg]"): "probably Sn, not Sr (source error): 0.9-14 mg/kg is far below soil Sr (about 100-300 "
                                          "mg/kg), and the column sits between Cd and Cs in an order of atomic mass, where Sn "
                                          "belongs; value and name kept (R5)"}


def pi_scope_tag(pid, row, cols):
    """-> (tag, term) for a row under a the authors scope decision of 2026-10-27, else None"""
    get = lambda name: row[cols.index(name)].strip() if name in cols else ""
    if pid == "53300":
        cell = get("Comment")
        parts = [p.strip() for p in cell.split("/")]
        what = parts[0] if parts and parts[0] and not re.match(r"^[a-e], ", parts[0]) else parts[-1] if parts else ""
        what = re.sub(r"^[a-e],\s*", "", what).lower()
        if re.search(r"\bboden", what):
            return None                                               # soil stays in
        if NOTHOLT_PLANT.match(what):
            return "[scope:out:other: living plant (PI 2026-10-27)]", what
        if what.startswith("sediment") and NOTHOLT_RIVER.search(cell.lower()):
            return "[scope:out:other: river sediment (PI 2026-10-27)]", what
        # the remaining materials by the existing scope kinds (coding assistant, 2026-10-27); mire ('Moor') and beach ('Strand') stay in
        if what.startswith("sediment") and re.search(r"see\b|binnensee|vatnet", cell.lower()):
            return "[scope:out:lake: lake sediment]", what
        if what.startswith("sediment") and "fjord" in cell.lower():
            return "[scope:out:marine: fjord sediment]", what
        if re.match(r"schnee|oberflächenschmelzwasser", what):
            return "[scope:out:water: snow / surface meltwater]", what
        if re.match(r"gänsekot|rentierkot", what):
            return "[scope:out:other: animal droppings]", what
        if what.startswith("kohle"):
            return "[scope:out:other: coal]", what
        return None
    if pid in ("905905", "905911") and re.match(r"PSI-\d", get("Sample ID")):   # 905911: gas of the same PSI incubations
        return "[scope:out:other: laboratory incubation (PI 2026-10-27)]", get("Sample ID")
    return None


# A layer description ('Peat, frozen from a depth of 0.45 m...', 'Peaty sand with admixture of silt', 'Organic rich silt'):
# the material is the head of its first phrase. A mineral noun makes it sediment, 'peat' alone makes it peat; a phrase
# headed by an inclusion/lens word ('peat inclusion', 'peat lens') or naming nothing is left to the dataset (R3, P3-02:
# 962276 Maj comp, 919602 Soil comp, 890490 Peat type)
LITHO_COLS = re.compile(r"^(soil composition|major components/lithology|peat type|layer description)$")
LITHO_MINERAL = re.compile(r"\b(sand|silt|clay|loam|gravel|pebbles?|sediments?|mud|alevrit\w*|aleurit\w*|diamicton|"
                           r"gyttja|paleosol|soil|deposits?|clayey|loess)\b")   # not 'humus' (a peat-core layer, 863695)
LITHO_MINOR = re.compile(r"\b(inclusions?|lens(es)?|lenses|schlieren|interbeds?|interlayers?|bands?|spots?|fragments?|"
                         r"pieces?|remains|detritus|patch(es)?)\b")


def litho_material(text, column=""):
    t = norm(text)
    if not t or re.fullmatch(r"[\d.\s]+", t):
        return None                                                  # Loisel peat-type class numbers ('5')
    phrase = re.split(r"[,;(:]| with | containing | (?:at|near|under|over|above|below|beneath|on) ", t)[0].strip()
    if re.search(r"\bice\b", phrase):   # ('Peat frozen brown at the contact of loam' is peat: 919184)
        return None                    # 'Segregation ice from peat', 'Ice soil': ice is read by the ice rules
    said = f"layer description {text.strip()[:80]!r}"
    if LITHO_MINERAL.search(phrase):
        return "MAT_SED", f"{said} (mineral layer)", ""
    if re.search(r"\bpeat\b", phrase) and not LITHO_MINOR.search(phrase):
        return "MAT_ORG", f"{said} (peat layer)", ""
    if re.fullmatch(r"peat (lens|inclusion)", phrase):
        # (R6 2026-10-29, FIXES_R6 P11, 727666) a description headed by ONE peat lens / inclusion ('peat lens, light brown, surrounded by
        # grey sandy silt', 'peat inclusion, palaeo-sol') is the sample itself; 'peat lenses in a layer', 'silty sand ... peat inclusions'
        # describe a sediment holding them and stay with the dataset
        return "MAT_ORG", f"{said} (the sample is the peat {phrase.split()[1]} the description names first, R6)", ""
    return None


# 'Ice type' cell naming an ice body or ice type makes the row ice (868912 Tanski 'Ice wedge', 'Massive ice bed';
# 915032, 915947, 915953 'Ice wedge'; 809989): the titles name only the measurements. A sediment description of the
# same row is read first (858695 'net-like, ice veins' beside 'silty fine sand'); 'cryotexture' columns describe
# sediment (858642) and are not used (R3, P3-02)
ICE_TYPE_CELL = re.compile(r"\bice\b|wedge|veinlets?")


def ice_type_material(text):
    t = norm(text)
    if not t or not ICE_TYPE_CELL.search(t) or re.search(r"\b(unfrozen|no ice|without ice|ice[- ]free)\b", t):
        return None
    return "MAT_ICE", f"ice type {text.strip()[:80]!r} (row's own ice type)", ""


# 'Age, dated material' of a dating table under an ice-wedge title: the dated object is the sample (933667 'Peat',
# 'Roots'; 925563 'Bone'; 937733 'organic matter (host sediments)'); organic matter 'from ice' / microinclusions stays
# ice; unclear material ('Dispersed plant material') keeps the title material (R3, P3-02)
# (source-complete review, 2026-10-27, P3 863692) the plant macrofossils of a peat-core dating table: 'Sphagnum', 'Sphagnum_stems', 'moss', 'macro', 'PLANT
# DEBRIS', 'woody fragments', 'Carex achenes', 'Cyperaceae fragment', 'cellulose' (131 samples stayed MAT_SED); tephra / volcanic ash is a
# marker layer dated by correlation, not an organic object (left to the row)
DATED_REMAINS = re.compile(r"\b(sphagnum|sphag|sph|mosses|moss|macros?|macro ?fossils?|macro ?remains|plant debris|plant remains|"
                           r"woody|wood|fragments?|frags?|remains|carex|cyperac\w*|sedges?|achenes?|nuts?|fronds?|stems?|lichen|"
                           r"equisetum|potamogeton|ericace\w*|ericales|polytrichum|log|cellulose|vasc)\b")
DATED_BULK = re.compile(r"^(bulk|humic acids?|humin|bulk organics?|bulk sediment organics?)$")


def dated_material_of(text, peat=False):
    """peat: the dataset is a peat-core synthesis (title or abstract names peat), where a 'bulk' / 'humic acids' date is of bulk peat"""
    t = norm(re.sub(r"[_;]+", " ", text or "")).strip()
    said = f"dated material {text.strip()[:80]!r} (dating table: the dated object is the sample)"
    if not t or re.search(r"tephra|volcanic ash|\bash\b", t):
        return None
    # the head of the phrase decides: 'Frozen peat with ice lens' (979905), 'Brown peat near ice wedge' (921472) are peat (R5)
    if re.search(r"\bice\b|ice[- ]wedge|microinclusion", re.split(r" with | near | around ", t)[0]):
        return "MAT_ICE", said, ""
    if re.search(r"host sediments?|\bsoil\b|\bsediments?\b", t) or LITHO_MINERAL.search(t):
        return "MAT_SED", said, ""
    if re.search(r"\b(bulk ?)?peat\b", t):              # 863692 'bulkPeat' (R5)
        return "MAT_ORG", said, ""
    if ROW_REMAINS.search(t) or re.search(r"\b(ramules|tusk|bone|twig\w*|rootlets?|steems?)\b", t):
        return "MAT_REMAINS", said, ""
    if DATED_REMAINS.search(t):
        return "MAT_REMAINS", said + " (plant macrofossils, SC 2026-10-27)", ""
    if peat and (DATED_BULK.match(t) or "bulk" in t.split()):
        return "MAT_ORG", said + " (bulk fraction of a peat core, SC 2026-10-27)", ""
    return None


def classify_columns(cols, cps, rows):
    """col index -> role dict: depth | depth_ref | elev | event_elev | height | time | struct | meta | var | unmapped.
    Variable columns are resolved later (resolve_var), because pH, isotopes and ions depend on the row material."""
    roles = []
    for i, col in enumerate(cols):
        p = cps[i]
        abbr, unit = split_col(col)[0], p["unit"] if p["unit"] is not None else split_col(col)[1]
        name, comment = p["name"], p["comment"] if p["comment"] is not None else split_col(col)[2]
        a, n, c = norm(abbr), norm(name), norm(comment or "")
        r = {"col": col, "name": name, "abbr": abbr, "unit": unit, "comment": comment, "hdr_comment": split_col(col)[2],
             "method": p["method"], "pcomment": p["comment"], "geocode": p["geocode"]}
        if (a.startswith("depth") or n.startswith("depth")) and "water" not in a + n:
            textual = re.search(r"description|comment|zone|categor|class", n)
            if textual and not re.fullmatch(r"(from|to|top|bottom)\b.*", c):
                r["kind"] = "meta"           # 'Depth comment' = 'none' (812222) is no position
            elif n.startswith("depth, reference") or a == "depth ref":
                r["kind"] = "depth_ref"      # below sea level: never a depth below surface (audit F9)
            else:
                r["kind"] = "depth"
                # the comment counts only by its first two words: 'Layer Top', 'from', 'to' (915100), not
                # 'Depth below cliff top ...' (892306)
                r["role"] = "top" if re.search(r"top|min|upper", a + " " + n) or \
                    re.match(r"(?:\w+ )?(top|min|upper|from)\b", c) else \
                    "bottom" if re.search(r"bot|max|lower", a + " " + n) or \
                    re.match(r"(?:\w+ )?(bot\w*|max\w*|lower|to)\b", c) else "value"
                r["prio"] = 0 if "sediment/rock" in n else 1 if "soil" in n or n in ("depth", "depth, top/min",
                                                                                     "depth, bottom/max") else 2
        elif n == "elevation of event":
            r["kind"] = "event_elev"
        elif n.startswith("height above sea level") or n in ("altitude", "elevation") or \
                n.startswith("height above sea floor/altitude") or a == "elevation":
            r["kind"] = "elev"
        elif n.startswith("height above"):
            r["kind"] = "height"             # HEIGHT above ground (884357), above lake level (884363)
        elif re.fullmatch(r"doe|t incubation|inc time", a) or re.search(r"day of experiment|time, incubation|"
                                                                        r"incubation time", n) or (a == n == "day"):
            r["kind"] = "time"           # 'Day (Day)' of the Mu & Mu incubations (970422, 970398; audit R4 pangaea_157, 2026-10-24)
        elif n == "age, comment" and re.match(r">\s*\[[^\]]+\]", c):
            # 'Comm (> [yrs B.P.])' holds infinite 14C ages, written without the '>' (880929, 880947; R3, P3-10)
            r["kind"], r["inf_age_unit"] = "var", re.match(r">\s*\[([^\]]+)\]", (comment or "").strip()).group(1)
        elif a in STRUCT or n in STRUCT:
            r["kind"] = "struct"
        elif a in META or n in META or "water" in n and ("depth" in n or "temperature" in n or "pressure" in n):
            r["kind"] = "meta"
        else:
            r["kind"] = "var"
        roles.append(r)
    # two depth columns of one name both labelled '(to)' (Vasil'chuk 921394 and siblings): the first is the top when
    # its values never exceed the second's (R2-91)
    by_name = defaultdict(list)
    for r in roles:
        if r["kind"] == "depth" and r["role"] in ("top", "bottom"):
            by_name[norm(r["name"])].append(r)
    for same in by_name.values():
        if len(same) == 2 and same[0]["role"] == same[1]["role"]:
            i1, i2 = roles.index(same[0]), roles.index(same[1])
            pairs = [(fnum(x[i1]), fnum(x[i2])) for x in rows]
            pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
            if pairs and all(a <= b for a, b in pairs):
                same[0]["role"], same[1]["role"] = "top", "bottom"
                same[0]["role_note"] = same[1]["role_note"] = "two depth columns with the same label: first = top, second = bottom"
    return roles


def size_bounds(base):
    """'size fraction > 10 mm, gravel' -> (10.0, None); '... 2.000-0.063 mm, sand' -> (0.063, 2.0); bounds in mm"""
    f = {"mm": 1.0, "µm": 0.001, "μm": 0.001, "um": 0.001}
    m = re.match(r"size fraction\s*([<>])\s*([\d.]+)\s*(mm|µm|μm|um)\b", base)
    if m:
        x = float(m.group(2)) * f[m.group(3)]
        return (x, None) if m.group(1) == ">" else (None, x)
    m = re.match(r"size fraction\s*([\d.]+)\s*-\s*([\d.]+)\s*(mm|µm|μm|um)\b", base)
    if m:
        lo, hi = sorted(float(m.group(i)) * f[m.group(3)] for i in (1, 2))
        return lo, hi
    return None


def total_fraction_ok(cls, b, has_coarse):
    """a named class column is the total fraction only when its bounds are the class's own (R3, P3-03): gravel >2 mm;
    sand 0.05/0.063-2 mm, or '>0.063 mm' when no coarser column exists; clay below <=4 µm; silt 0.002/0.004-0.05/0.063"""
    if b is None:
        return True
    lo, hi = b
    near = lambda x, v: x is not None and abs(x - v) <= 1e-6
    if cls == "gravel":
        return near(lo, 2.0) and hi is None
    if cls == "sand":
        return (near(lo, 0.063) or near(lo, 0.05)) and (near(hi, 2.0) or (hi is None and not has_coarse))
    if cls == "clay":
        return lo is None and hi is not None and hi <= 0.004 + 1e-9
    return (near(lo, 0.002) or near(lo, 0.004)) and (near(hi, 0.063) or near(hi, 0.05))


def resolve_var(r, watery, mapping, rules, canon, ctx):
    """resolve_var_base, plus the round-3 dataset checks: tephra shards, infinite 14C ages, plain C/N, macrofossil
    counts, δ14C holding δ13C (before the mapping); basis from >100 % or from the masses, inverted min/max (after)"""
    n, unit = norm(r["name"]), r["unit"]
    i = r["idx"]
    if ctx.get("tephra"):
        return None, None, "tephra glass-shard microprobe analysis: one volcanic-glass grain, not a sample of the deposit (R3, P3-10)"
    if r.get("inf_age_unit"):
        # radiocarbon: the table has 14C ages, or every limit lies at the 14C range limit (30-70 ka; 880937 'KIA')
        if "radiocarbon_age" not in ctx["age_codes"].values() and not ctx.get("inf_14c_range", {}).get(i):
            return None, None, "infinite age column of a table without radiocarbon ages"
        return "radiocarbon_age", "value", None
    if (ctx.get("r7_tn") or {}).get("cn") == i:
        # (R7 2026-10-29, fixcheck_033/034) 757270 C/N = TOC / (TN read as mg/g): a TOC/TN ratio by mass
        r.setdefault("qc_note", f"C/N equals TOC / TN by mass once TN is read as mg/g (median C/N / (TOC / (TN/10)) {ctx['r7_tn']['med']:.3f}, "
                                f"n={ctx['r7_tn']['n']}): a mass ratio (R7 2026-10-29)")
        return "toc_tn_ratio_mass", "value", None
    if i in ctx.get("plain_cn", {}):
        if watery:            # C / N of the organic inclusions dated in an ice-wedge sample (918538) is not the ice's
            return None, None, "plain C / N on an ice or water sample: of the extracted organic matter, not the sample"
        return ctx["plain_cn"][i], "value", None
    if i in ctx.get("d14c_d13c", ()):
        return "d13c_toc", "value", None
    if ctx.get("macro") and norm(unit) == "#" and not re.search(r"number of taxa|^sample|^n$", n):
        return "plant_macrofossil_count", "value", None           # 887928 'Salix [#] (periderm)' is no pollen (P3-10)
    if n == "conductivity of soil/sediment" and watery and unit_dim(unit) is None and re.fullmatch(r"[mµμu]s/(m|cm)", norm(unit)):
        # (source-complete review, 2026-10-27, P2 615810) 'Cond soil/sed [mS/m]' under the title 'pH and electrical conductivity of water and ice samples': the
        # EC of the ice / water samples, filed by PANGAEA under the soil parameter (360 in-scope values; mS/m x10 = uS/cm in units.py)
        r.setdefault("qc_note", "PANGAEA parameter 'Conductivity of soil/sediment', but the samples are ice and water (title, sample type): "
                                "electrical conductivity of the meltwater (SC 2026-10-27)")
        return "electrical_conductivity_water", "value", None
    if n == "carbon" and re.search(r"predict", norm(r["pcomment"] or "")) and unit_dim(unit) == "percent" and i not in ctx.get("plain_cn", {}):
        # (source-complete review, 2026-10-27, P2 880718) 'C [%]' COMMENT 'Predicted' of the organic-layer samples (328 values): a modelled carbon content,
        # loaded as derived and questionable (per value, in build_bundle); it also decides the material by the organic-carbon cut (authors' decision I)
        r["derivation"] = "carbon content predicted by the authors (parameter COMMENT 'Predicted'), not measured on this sample"
        r["sc_questionable"] = True
        return "total_carbon", "value", None
    code, stat, why = resolve_var_base(r, watery, mapping, rules, canon, ctx)
    if code in ("calibrated_age", "radiocarbon_age", "age_unspecified") and \
            age_kind(f"{r['method'] or ''} | {r['pcomment'] or ''}") == "pb210_age":
        # (R6 2026-10-29, FIXES_R6 P3) 936500 'Calendar age [ka BP]' METHOD 'Age, 210Pb' mapped by its name to calibrated_age: the METHOD
        # makes it a 210Pb age
        code = "pb210_age"
        r.setdefault("qc_note", f"METHOD {r['method']!r}: a 210Pb age, not a calibrated 14C age (R6 2026-10-29, pangaea_164)")
    if code == "shear_strength_frozen" and re.search(r"active layer|thaw", ctx["title"]):
        # 810041 vane shear of the thawed active layer of thaw slumps: not frozen shear strength (R5, batch 7, pangaea_129)
        return None, None, "shear strength of thawed active-layer material: no unfrozen shear-strength variable"
    if code and i in ctx.get("r5_skip", {}):
        return None, None, ctx["r5_skip"][i]
    if code is None and i in ctx.get("c_from_loi", {}):
        r["derivation"] = ctx["c_from_loi"][i]       # C-PEAT 'Carbon [%]' computed as ~0.52 x LOI (R5, batch 1/25: 927717)
        return "organic_carbon_from_loi", "value", None
    if code == "water_content_gravimetric_wet" and i in ctx.get("wet_over_100", {}):
        code = "water_content_gravimetric_dry"
        r["qc_note"] = (f"PANGAEA labels this column wet mass, but it reaches {ctx['wet_over_100'][i]:g} % in this dataset: "
                        "a water content per wet mass cannot exceed 100 %, so the column is per dry mass (R3, P3-04)")
    if code and i in ctx.get("mass_basis", {}):
        fam = "ice" if code.startswith("ice_content") else "water" if code.startswith("water_content_gravimetric") or \
            code == "water_content_unspecified" else None     # 959782 'Water loss dry wgt [%]' (R5)
        basis, note = ctx["mass_basis"][i]
        new = {("ice", "wet"): "ice_content_gravimetric_wet", ("ice", "dry"): "ice_content_gravimetric",
               ("water", "wet"): "water_content_gravimetric_wet", ("water", "dry"): "water_content_gravimetric_dry"}.get((fam, basis))
        if new and new != code:
            code, r["qc_note"] = new, note
    if code and i in ctx.get("minmax_swap", ()) and stat in ("min", "max"):
        stat = "min" if stat == "max" else "max"
        r["qc_note"] = ("maximum/old below minimum/young in every row of this pair: the two columns are swapped in the "
                        "source; stored with the statistic the values show (R3, P3-10)")
    return code, stat, why


def resolve_var_base(r, watery, mapping, rules, canon, ctx):
    """-> (variable_code, statistic, None) or (None, None, reason). ctx: dataset facts (has_toc, age codes...)"""
    name, abbr, unit, comment = r["name"], r["abbr"], r["unit"], r["comment"] or ""
    n, a, c = norm(name), norm(abbr), norm(comment)
    base, stat = n, "value"
    m = STAT_SUFFIX.search(n)
    # a column measured on the ice or its meltwater (945355: METHOD/DEVICE 'Ground ice' on pH, EC, ions) is watery
    # whatever the row material (R2-76); also a COMMENT 'Porewater' (959782 pH, EC; R3)
    watery = watery or WATER_METHOD.search(norm(r["method"])) is not None or re.match(r"pore ?water", c) is not None
    # (R6 2026-10-29, FIXES_R6 P19) 974109 pH / EC COMMENT 'measured in water extracted with ... Rhizon samplers': the pore water's pH
    watery = watery or re.search(r"\brhizon", f"{c} {norm(r['method'])}") is not None
    if n == "error" and re.search(r"delta deuterium|δ ?d\b|delta 18 ?o|δ18o", c):
        # (R6 2026-10-29, FIXES_R6 P15) 879455 'Error' COMMENT 'delta Deuterium' / 'delta 18O': the analytical error of the water isotope
        # value of the row, beside its 'std dev' column
        code = "d2h_water" if re.search(r"deuterium|δ ?d\b", c) else "d18o_water"
        if code not in ctx["named_water_iso"]:
            return None, None, "isotope error column without its water-isotope value column"
        r.setdefault("qc_note", f"analytical error of the {'δD' if code == 'd2h_water' else 'δ18O'} value (column 'Error', COMMENT "
                                f"{comment!r}); stored as sd; the 'std dev' column beside it is the replicate spread (R6 2026-10-29)")
        return code, "sd", None
    if r["idx"] in ctx.get("spread_of", {}):      # sd/se of the value column before it: that column's variable
        pr = ctx["roles"][ctx["spread_of"][r["idx"]]]
        code, _, why = resolve_var(pr, watery, mapping, rules, canon, ctx)
        if not code:
            return None, None, f"spread of column {pr['col']!r}, which is not loaded"
        return code, "se" if SPREAD.search(n).group(1) == "standard error" else "sd", None
    if r["idx"] in ctx.get("tic_twin", ()):
        return "total_inorganic_carbon", "value", None
    if r["idx"] in ctx.get("age_model", ()):
        return "age_unspecified", "value", None
    for rule in rules:                 # unit/comment-specific rules and overrides first
        if rule["key"] in (n, a) and (not rule["unit"] or re.fullmatch(rule["unit"], norm(unit), re.I)) and \
                (not rule["comment"] or re.search(rule["comment"], c, re.I)):
            if rule["code"] == "SKIP":
                return None, None, f"skipped by rule: {rule['note']}"
            return rule["code"], comment_stat(comment) or "value", None
    if m and n not in mapping:
        base, stat = n[:m.start()].strip(), STAT_OF[m.group(1)]
    if stat == "value":
        stat = comment_stat(comment) or stat
    if r["idx"] in ctx["age_codes"]:
        code = ctx["age_codes"][r["idx"]]
        if r["idx"] in ctx["age_err"]:
            stat = "value" if code == "radiocarbon_age_error" else err_stat(r)
        return code, stat, None
    if base in AGE_VALUE or base in AGE_ERROR:
        return None, None, "age without a dating method"
    code = None
    if base in ("δ18o", "δ deuterium", "δd", "δ2h"):              # bare names (847262, 962300, 968951)
        code = "d18o_water" if base == "δ18o" else "d2h_water"
        twin = code in ctx["named_water_iso"] and stat == "value"   # 'δ18O, standard deviation' beside 'δ18O, water' is its sd
        if twin or NOT_WATER_ISO.search(f"{c} {norm(r['method'])}") or NOT_WATER_TITLE.search(ctx["title"]):
            return None, None, "bare isotope name that is not of water (carbonate, gas, or a named water column exists)"
    elif base == "δ13c":                                          # bare δ13C [‰ PDB] (880951, 880932, 895163)
        if re.search(r"\bc total\b|total carbon|\btc\b", c):
            return None, None, "δ13C of total carbon (COMMENT 'C total'): no total-carbon δ13C variable (R2-56)"
        carb = re.search(r"carbonat|\bcarb\b|co2|ch4|methane|\bdic\b|ostracod|shell|calcite|collagen|bone|tooth",
                         c + " " + norm(r["method"]))
        if ctx.get("dating_14c") and not carb and (watery or not ctx["has_toc"]) and \
                (ctx.get("dated_col") is not None or re.search(r"radiocarbon|14c|\bdat(es|ing)\b|\bages\b", ctx["title"])):
            # a bare δ13C in a radiocarbon dating table is the δ13C of the dated organic fraction (919524 'Organic microinclusions'
            # of an ice wedge, 919182 palsa peat): stored as δ13C of organic carbon, said in qc_note (R5, batches 4/6/12/24)
            r.setdefault("qc_note", "δ13C of the radiocarbon-dated organic fraction (dating table" +
                         (f", dated material in column {ctx['roles'][ctx['dated_col']]['col']!r}" if ctx.get("dated_col") is not None
                          else "") + "), not necessarily of the bulk sample (R5)")
            return "d13c_toc", stat, None
        if watery or not ctx["has_toc"] or re.search(r"carbonat|\bcarb\b|co2|ch4|methane|\bdic\b|ostracod|shell|"
                                                     r"calcite|collagen|bone|tooth", c + " " + norm(r["method"])):
            return None, None, "bare δ13C: not identifiable as δ13C of organic carbon"
        code = "d13c_toc"
    elif re.fullmatch(r"size fraction .*, (clay|silt|sand|gravel)", base) and base not in mapping:
        cls = base.rsplit(", ", 1)[1]                             # 'Size fraction 0.063-0.002 mm, silt'
        # a partial class ('> 10 mm, gravel' 823389, '> 1 mm, gravel' 846274/983965) is a class fraction (R3, P3-03)
        ok = total_fraction_ok(cls, size_bounds(base), ctx.get("has_coarse", False))
        code = cls + "_fraction" if ok else "grain_size_class_fraction"
    elif r["idx"] in ctx.get("cum_sizes", ()) and base == "size fraction":
        # (R6 2026-10-29, FIXES_R6 P13) a cumulative 'Size fraction [%] (<x µm)' (880941): the finest (< 2 µm) is the clay fraction, the
        # others become class fractions (cumulative minus the finer one, in build_bundle)
        b_ = re.fullmatch(r"<\s*([\d.]+)\s*(µm|μm|um|mm)", c)
        x_ = float(b_.group(1)) * (1.0 if b_.group(2) == "mm" else 0.001)
        code = "clay_fraction" if r["idx"] == ctx["cum_sizes"][0] and x_ <= 0.002 + 1e-9 else "grain_size_class_fraction"
    elif r["idx"] in ctx.get("cum_sizes", ()) and base not in mapping:
        code = "grain_size_class_fraction"      # '>200 µm' closing a cumulative series: its class is derived (R2-41)
    elif r["idx"] in ctx.get("finest_lt", {}) and base not in mapping:
        code = "grain_size_class_fraction"      # the finest class of a class table (823389 '<32 µm'; R4 pangaea_005)
        r["qc_note"] = ctx["finest_lt"][r["idx"]]
    elif re.match(r"size fraction\s*[<>]", base) and base not in mapping:
        return None, None, "'< x' / '> x' size column: percent finer / coarser (cumulative), not a class fraction"
    elif base.startswith("size fraction ") and base not in mapping:
        code = "grain_size_class_fraction"                        # range-named sub-class ('0.020-0.006 mm')
    if code is None:
        cands = mapping.get(n) or mapping.get(base) or mapping.get(a) or \
            (mapping.get(norm(f"{abbr} ({comment})")) if comment else None) or []
        ion_el = re.fullmatch(r"([a-z]+) \d?[+-]", base)            # 'Barium 2+', 'Strontium 2+' (847262, 873835, 881465/71)
        if not cands and unit_dim(unit) == "per_volume_liquid" and \
                ((ion_el and ion_el.group(1) in ELEMENTS) or base in ("fluoride", "phosphorus, total")):
            # dissolved element of a water / pore-water analysis, named as its ion (Ba2+, Sr2+, F-) or as total P (TP): the
            # element is kept in variable_as_given (R5, batches 12/14/19/26)
            cands = ["element_concentration_dissolved"]
        elif not cands and base == "silicate" and unit_dim(unit) == "per_volume_liquid":
            cands = ["si_dissolved"]                              # 'Silicate [µg/l] (Si(OH)4)': basis (as Si / Si(OH)4) in units.py
        if not cands:
            if base in ELEMENTS:
                cands = ["element_concentration"]
            elif base.endswith(" oxide") or re.fullmatch(r"(al2o3|sio2|tio2|fe2o3|cao|mgo|k2o|na2o|mno|p2o5)", a):
                cands = ["major_oxide_content"]
            elif base.startswith("branched glycerol dialkyl glycerol tetraether") or a.startswith("brgdgt"):
                cands = ["brgdgt_concentration"]
        if not cands:
            return None, None, None
        d = unit_dim(unit)
        if (set(cands) & IONS or base in ELEMENTS) and d == "percent" and re.search(r"\beq\b|equival", c):
            return None, None, "ion share in equivalent %, not a concentration (921509)"
        if "brgdgt_concentration" in cands and d == "percent":
            return None, None, "brGDGT given in % (fractional abundance), not a concentration"
        # also when only the COMMENT names the reference mass (887781 'brGDGT Ia [µg/g] (per mass TOC)'; R5, batch 15)
        if "brgdgt_concentration" in cands and re.search(r"per (?:unit )?mass (?:total organic carbon|toc)\b|/toc\b", f"{n} {a} {c}"):
            return None, None, "brGDGT per unit mass TOC: no per-TOC brGDGT variable (R2-100)"
        if "pollen_taxon_count" in cands and d == "percent":
            cands = ["pollen_percentage"]                         # 884363 Salix 1.59 %
        ionic = re.search(r"\d?[+-]$", a) is not None             # 'Na+', 'Ca2+', '[SO4]2-': an ion, not an element
        if (set(cands) & IONS or "element_concentration" in cands) and d == "count":
            if re.search(r"log-ratio|log ratio|clr|normali", c):
                return None, None, "XRF counts transformed (log-ratio), not counts"
            cands = ["xrf_scanner_counts"]                        # 881811: XRF counts are not concentrations
        elif set(cands) & IONS and (not watery or re.search(r"\bxrf\b|x-ray fluor", norm(r["method"]))) and \
                d in ("mass_ratio", "percent") and base in ELEMENTS:
            cands = ["element_concentration"]                     # solid-phase element given per mass, also under an
            ionic = False                                         # ion short name (922724 pXRF 'Ca2+ [mg/kg]', R2-14)
        elif "element_concentration" in cands and d == "per_volume_liquid":
            cands = ["element_concentration_dissolved"]           # element in water/melt/pore water, µg/l or mg/l
                                                                  # (847262, 881465-71, 884360-62); element in variable_as_given
        fit = [x for x in cands if unit_fits(unit, x, canon, watery or (ionic and d == "mass_ratio"))]
        if not fit:
            return None, None, f"unit {unit!r} cannot belong to {'/'.join(cands)}"
        code = fit[0]
    if code == "ph_water" and not watery:
        code = "ph_sediment"                                      # soil pH (858641)
    if code in FRACTIONS and re.search(r"\bsum\b", c):
        return None, None, "cumulative 'sum' column, not a class fraction (963940)"
    if not unit_fits(unit, code, canon, watery or (code in IONS and unit_dim(unit) == "mass_ratio" and
                                                   re.search(r"\d?[+-]$", a) is not None)):
        return None, None, f"unit {unit!r} cannot belong to {code}"
    return code, stat, None


def age_codes(roles, rows, title=""):
    """'Age dated' (and an AGE geocode or 'Age model' that names a method) -> its variable; error columns -> the
    variable of the nearest age column before them (14C: radiocarbon_age_error; others: <age> with statistic sd)."""
    out, err, last, group, after_err = {}, set(), None, [], False
    ctx_14c = re.search(r"radiocarbon|14[cс]", norm(title)) is not None      # '¹⁴С' (Cyrillic С, 919521) after NFKC
    for r in roles:
        if r["kind"] != "var":
            continue
        n = norm(r["name"])
        m = STAT_SUFFIX.search(n)
        base = n[:m.start()].strip() if m else n
        is_err = n in AGE_ERROR or (m and m.group(1) == "standard deviation" and base == "age, dated")
        side = re.fullmatch(r"age, dated, error to (older|younger)", n)
        if side:          # asymmetric error 'Age e +' / 'Age e -' (880947): both kept, the side in qc_note (R3, P3-10)
            is_err = True
            r["qc_note"] = (f"asymmetric age error, {'+' if side.group(1) == 'older' else '-'} side (error to "
                            f"{side.group(1)}); the other side is the neighbouring 'error to "
                            f"{'younger' if side.group(1) == 'older' else 'older'}' column")
        if base in AGE_VALUE and not is_err:
            k = age_kind(f"{r['method'] or ''} | {r['pcomment'] or ''}", r["method"] or "")
            vals = [fnum(re.sub(r"^[<>~]", "", row[r["idx"]].strip())) for row in rows]
            vals = [v for v in vals if v is not None]
            scale = 1000 if norm(r["unit"]).startswith(("ka", "kyr")) else 1
            if k is None and base == "age, dated":   # no method: radiocarbon if the values can be 14C
                k = "radiocarbon_age" if not vals or max(vals) * scale <= 60000 else "age_unspecified"
            # R5 (batches 2/10, pangaea_049/199): a GEOCODE 'AGE [ka BP]' without method, directly followed by its 'Age, error', in a
            # table that names radiocarbon or carries calendar ages or lab numbers (921472 Seyakha, 917728, 917733, 919521, 925563,
            # 937496: Vasil'chuk bundles) holds conventional 14C ages; an age-depth model has no error column (age_model_cols)
            nxt = next((q for q in roles if q["idx"] > r["idx"] and q["kind"] == "var"), None)
            if k is None and base == "age" and nxt is not None and norm(nxt["name"]) in AGE_ERROR and vals and \
                    max(vals) * scale <= 60000 and (ctx_14c or any(re.match(r"calendar age|sample, optional label/labor no|"
                                                                             r"laboratory code", norm(q["name"])) for q in roles)):
                k = "radiocarbon_age"
                r["qc_note"] = ("AGE column without a dating method, followed by its 'Age, error', in a radiocarbon table (title, "
                                "calendar ages or lab numbers): conventional 14C age (adapter rule R5)")
            if k:
                out[r["idx"]] = k
            last = k or "skipped"         # the error of an age that is not loaded is not loaded either (847262)
            group = ([] if after_err else group) + ([r["idx"]] if k else [])
            after_err = False
        elif is_err and last == "skipped":
            continue
        elif is_err:
            out[r["idx"]] = "radiocarbon_age_error" if last in (None, "radiocarbon_age") else last
            err.add(r["idx"])
            # the age columns this error follows: ONE error column after a 14C and a calibrated age, one of them filled per
            # row (804606 'Age dated [ka]', 'Age dated [ka BP]', 'Age e [±]'), belongs to the age of its row (R4, 2026-10-24).
            # Two error columns after two ages (56565: humic, macro, std dev humic, std dev macro) pair by position: not used.
            if after_err:
                for q in roles:
                    if q.get("err_ages") == group:
                        q["err_ages"] = []
            r["err_ages"], after_err = ([] if after_err else list(group)), True
    return out, err


def spread_pairs(roles, codes):
    """spread column idx -> idx of the value column it belongs to: the nearest var column before it, skipping other
    spread columns and range bounds (R2-12/R2-83). No pairing when a non-variable column comes first."""
    out, own = {}, set()
    base_of = lambda n: n[:SPREAD.search(n).start()].strip()
    for a, b in zip(roles, roles[1:]):       # value columns directly followed by their own, correctly named spread
        nb = norm(b["name"])
        if SPREAD.search(nb) and norm(a["name"]) == base_of(nb):
            own.add(norm(a["name"]))
    for r in roles:
        n = norm(r["name"])
        m = SPREAD.search(n)
        if r["kind"] != "var" or not m or r["idx"] in codes or base_of(n).startswith("age"):
            continue
        j = r["idx"] - 1
        while j >= 0 and roles[j]["kind"] == "var" and (SPREAD.search(norm(roles[j]["name"])) or
                                                        RANGE_SUFFIX.search(norm(roles[j]["name"]))):
            j -= 1
        if j < 0 or roles[j]["kind"] != "var":
            continue
        prev = norm(roles[j]["name"])
        # the column before is the same quantity ('Density, dry bulk' for 'Density, standard deviation'), or the
        # name is a mislabel: its base already has its own value + spread pair elsewhere (965375 second 'NO3 std dev').
        # Otherwise (933445 'δ13C TOC std dev' after TOC, no δ13C TOC column) the old name rule decides.
        if prev.startswith(base_of(n)) or base_of(n) in own:
            out[r["idx"]] = j
    return out


def tic_twins(roles, rows):
    """a repeated 'Carbon, organic, total' column whose values are TC minus the first TOC column is TIC, mislabelled
    (877343: 'Total inorganic carbon (TIC) content was calculated by subtracting TOC from TC'; R2-101)"""
    tocs = [r for r in roles if r["kind"] == "var" and norm(r["name"]) == "carbon, organic, total" and unit_dim(r["unit"]) == "percent"]
    tc = next((r for r in roles if r["kind"] == "var" and norm(r["name"]) == "carbon, total"), None)
    out = set()
    if tc is None or len(tocs) < 2:
        return out
    for r2 in tocs[1:]:
        trip = [(fnum(x[tc["idx"]]), fnum(x[tocs[0]["idx"]]), fnum(x[r2["idx"]])) for x in rows]
        trip = [t for t in trip if None not in t]
        hits = sum(abs(a - b - c) <= 0.011 for a, b, c in trip)
        if len(trip) >= 3 and hits >= 0.8 * len(trip):
            out.add(r2["idx"])
            r2["qc_note"] = (f"PANGAEA labels this column TOC, but its values equal TC - TOC (column {tc['col']!r} minus the "
                             f"first {tocs[0]['col']!r}) on {hits} of {len(trip)} rows: total inorganic carbon (adapter rule)")
    return out


def cumulative_sizes(roles, rows):
    """range-named size-fraction columns (in table order) that are cumulative: in nearly every row they never
    decrease and end at ~100 %, summing far above 100 (Schirrmeister 877880, 877882, 877343) -> their idx list"""
    # (R6 2026-10-29, FIXES_R6 P13) also 'Size fraction [%]' whose bound is only in the COMMENT ('<2 µm' ... '<2000 µm': 880941 and the
    # other Lyakhovsky / Schirrmeister tables), loaded before as a sieve-passing series only
    cand = [r["idx"] for r in roles if r["kind"] == "var" and (norm(r["name"]).startswith("size fraction ") or (
            norm(r["name"]) == "size fraction" and re.fullmatch(r"<\s*[\d.]+\s*(µm|μm|um|mm)", norm(r["comment"] or ""))))
            and unit_dim(r["unit"]) == "percent"]
    if len(cand) < 3:
        return []
    tested = good = 0
    for x in rows:
        v = [fnum(x[i]) for i in cand if fnum(x[i]) is not None]
        if len(v) < 3:
            continue
        tested += 1
        good += all(b >= a - 0.05 for a, b in zip(v, v[1:])) and 98 <= v[-1] <= 101.5 and sum(v) > 120
    return cand if tested and good >= 0.9 * tested else []


def age_model_cols(roles, rows):
    """an 'AGE' (geocode) / 'Age model' column with an age on every depth, never decreasing downcore, is an
    age-depth model, not dated samples (856780/856777: 0.01 m = -0.029 ka)"""
    dcol = next((r["idx"] for r in roles if r["kind"] == "depth"), None)
    out = set()
    if dcol is None:
        return out
    for r in roles:
        if r["kind"] != "var" or norm(r["name"]) not in ("age", "age model"):
            continue
        pts = [(fnum(x[dcol]), fnum(x[r["idx"]])) for x in rows if fnum(x[dcol]) is not None]
        if len(pts) < 5 or any(a is None for _, a in pts):
            continue
        ages = [a for _, a in sorted(pts)]
        if all(b >= a for a, b in zip(ages, ages[1:])):
            out.add(r["idx"])
            r["derivation"] = ("age-depth model age: every depth of the table carries an age, increasing downcore"
                               + (" (negative ages at the surface)" if min(ages) < 0 else "") + "; not a dated sample")
    return out


def round3_context(ctx, title, roles, rows):
    """dataset facts of the round-3 rules (R3, P3-01/03/04/09/10); each rule is tested on the table's own values"""
    var = [r for r in roles if r["kind"] == "var"]
    col = lambda r: [fnum(re.sub(r"^[<>~]", "", x[r["idx"]].strip())) for x in rows]
    nm = lambda r: norm(r["name"])
    # tephra glass-shard microprobe tables (845555 label COMMENT 'Glass shard', 859550-52 'glass shard no.', titles)
    ctx["tephra"] = bool(re.search(r"glass[- ]shards?", norm(title)) or any(
        re.search(r"glass shard", norm(r["comment"] or "")) for r in roles if r["kind"] in ("struct", "meta")))
    # plain 'Carbon [%] (C)' / 'Nitrogen [%] (N)' of an elemental analyser: total C / total N, unless a TC / TN column
    # exists, the method says computed/converted/predicted/literature, or C falls below TOC (P3-01: 969002, 969006,
    # 868978-84, 845554 C = TOC + TIC, 934054 N)
    names = {nm(r) for r in var}
    toc = next((r for r in var if nm(r) == "carbon, organic, total" and unit_dim(r["unit"]) == "percent"), None)
    ctx["plain_cn"] = {}
    for r in var:
        if nm(r) not in ("carbon", "nitrogen") or unit_dim(r["unit"]) != "percent" or \
                re.search(r"comput|convert|predict|literature|calculat", norm(f"{r['method']} {r['pcomment']}")):
            continue
        code, twin = ("total_carbon", "carbon, total") if nm(r) == "carbon" else ("total_nitrogen", "nitrogen, total")
        if twin in names:
            continue
        if code == "total_carbon" and toc is not None:
            pairs = [(a, b) for a, b in zip(col(r), col(toc)) if a is not None and b is not None]
            if pairs and sum(a >= b - 0.05 for a, b in pairs) < 0.9 * len(pairs):
                continue
        ctx["plain_cn"][r["idx"]] = code
    # 'Size fraction > 0.063 mm, sand' is the sand total only when no coarser column exists (P3-03)
    ctx["has_coarse"] = any(re.search(r"gravel|pebble", nm(r)) or ((size_bounds(nm(r)) or (0, 0))[0] or 0) >= 2.0
                            for r in var if nm(r).startswith(("size fraction", "gravel")))
    # a class header with lower bound 0.630 mm that sums to 100 with clay and silt is the 0.063 mm class (983965)
    clay = next((r for r in var if nm(r) == "size fraction < 0.002 mm, clay"), None)
    silt = next((r for r in var if nm(r) == "size fraction 0.063-0.002 mm, silt"), None)
    for r in var:
        b = size_bounds(nm(r)) if nm(r).startswith("size fraction") else None
        if not (b and b[0] and abs(b[0] - 0.63) < 1e-6 and clay and silt):
            continue
        coarser = [x for x in var if (size_bounds(nm(x)) or (0, 0))[0] and (size_bounds(nm(x)) or (0, 0))[0] >= (b[1] or 99)]
        sums = []
        for x in rows:
            v = [fnum(x[k["idx"]]) for k in [clay, silt, r] + coarser]
            if all(y is not None for y in v[:3]):
                sums.append(sum(y or 0 for y in v))
        if sums and sum(abs(s - 100) <= 1.0 for s in sums) >= 0.9 * len(sums):
            r["qc_note"] = (f"header says {b[0]:g}-{b[1]:g} mm, but clay + silt + this column (+ coarser) = 100 % in "
                            f"{sum(abs(s - 100) <= 1.0 for s in sums)} of {len(sums)} rows: the class is 0.063-{b[1]:g} mm "
                            "(sand finer than 1 mm), 0.630 is a typo for 0.063 (R3, P3-03)")
    # 'Water content, wet mass' above 100 % somewhere in the dataset is per dry mass (880929-880951, 926471; P3-04)
    ctx["wet_over_100"] = {}
    for r in var:
        if nm(r) == "water content, wet mass" and unit_dim(r["unit"]) == "percent":
            v = [x for x in col(r) if x is not None]
            if v and max(v) > 100:
                ctx["wet_over_100"][r["idx"]] = max(v)
    # basis of a gravimetric ice/water content checked against the wet and dry masses of the same rows (959782 'Grav
    # ice cont' = water loss / wet mass; P3-04)
    ctx["mass_basis"] = {}
    wet = next((r for r in var + [x for x in roles if x["kind"] == "meta"] if nm(r) in ("wet mass", "mass, wet", "sample, wet mass")
                and norm(r["unit"]) == "g"), None)
    dry = next((r for r in var + [x for x in roles if x["kind"] == "meta"] if nm(r) in ("dry mass", "mass, dry", "sample, dry mass")
                and norm(r["unit"]) == "g"), None)
    if wet and dry:
        for r in var:
            # (R6 2026-10-29, FIXES_R6 P15) also 'Soil water content [%] (absolute SWC)' (984854: (wet - dry) / wet on every row)
            if not (re.match(r"(ice content|water content|water loss|soil water content)", nm(r)) and unit_dim(r["unit"]) == "percent"):
                continue
            hit, n_ = Counter(), 0
            for w, d, y in zip(col(wet), col(dry), col(r)):
                if None in (w, d, y) or w <= 0 or d <= 0 or w < d:
                    continue
                n_ += 1
                tol = max(0.6, 0.01 * y)
                hit["wet"] += abs((w - d) / w * 100 - y) <= tol
                hit["dry"] += abs((w - d) / d * 100 - y) <= tol
            for basis in ("wet", "dry"):
                if n_ >= 5 and hit[basis] >= 0.8 * n_ and hit[basis] > hit["wet" if basis == "dry" else "dry"]:
                    ctx["mass_basis"][r["idx"]] = (basis, (
                        f"basis from the masses of the same rows: the values equal (wet - dry) / {basis} mass x 100 "
                        f"(columns {wet['col']!r}, {dry['col']!r}) in {hit[basis]} of {n_} rows (R3, P3-04)"))
    # 'BD perma' computed from the ice content: 2.65 / (1 + ice/100) (922724 in 268 rows; P3-09). Per row in the loop
    ctx["bd_formula"] = {}
    for r in var:
        if nm(r) != "density, bulk, permafrost":
            continue
        for k in var:
            if not re.match(r"ice content|water content", nm(k)) or unit_dim(k["unit"]) != "percent":
                continue
            pairs = [(y, x) for y, x in zip(col(r), col(k)) if y is not None and x is not None and x > -100]
            hits = sum(abs(2.65 / (1 + x / 100) - y) <= 0.006 for y, x in pairs)
            if hits >= 10:
                ctx["bd_formula"][r["idx"]] = k["idx"]
                break
    # a 'δ14C' column whose values are -40..-10 on rows with 14C ages above 1 ka holds δ13C (919169; P3-10): δ14C of
    # material older than 1 ka is below -110 ‰
    ctx["d14c_d13c"] = set()
    ages = [r for r in var if ctx["age_codes"].get(r["idx"]) == "radiocarbon_age"]
    for r in var:
        if nm(r) not in ("δ14c", "δ14c, organic matter") or not ages:
            continue
        scale = 1000 if norm(ages[0]["unit"]).startswith(("ka", "kyr")) else 1
        pairs = [(v, a) for v, a in zip(col(r), col(ages[0])) if v is not None and a is not None]
        if len(pairs) >= 3 and all(-40 <= v <= -10 and a * scale > 1000 for v, a in pairs):
            ctx["d14c_d13c"].add(r["idx"])
            r["qc_note"] = (f"PANGAEA heads this column δ14C, but its values ({min(v for v, _ in pairs):g} to "
                            f"{max(v for v, _ in pairs):g} ‰) on samples with 14C ages above 1 ka are δ13C values "
                            "(δ14C would be below -110 ‰): stored as δ13C of the dated organic matter (R3, P3-10)")
    # maximum/old below minimum/young in every row of a pair: the columns are swapped (963940; P3-10)
    ctx["minmax_swap"] = set()
    for r in var:
        mx = STAT_SUFFIX.search(nm(r))
        if not mx or STAT_OF[mx.group(1)] != "max":
            continue
        b = nm(r)[:mx.start()]
        mn = next((k for k in var if k["idx"] > r["idx"] and STAT_SUFFIX.search(nm(k)) and
                   STAT_OF[STAT_SUFFIX.search(nm(k)).group(1)] == "min" and nm(k)[:STAT_SUFFIX.search(nm(k)).start()] == b
                   and norm(k["pcomment"] or "") == norm(r["pcomment"] or "")), None)
        if mn is None:
            continue
        pairs = [(a, c) for a, c in zip(col(r), col(mn)) if a is not None and c is not None]
        if pairs and all(a < c for a, c in pairs):
            ctx["minmax_swap"].update((r["idx"], mn["idx"]))
    ctx["inf_14c_range"] = {}
    for r in roles:
        if r.get("inf_age_unit"):
            v = [fnum(re.sub(r"(?<=\d)[.,](?=\d{3}$)", "", x[r["idx"]].strip().lstrip(">").strip())) for x in rows
                 if x[r["idx"]].strip()]
            ctx["inf_14c_range"][r["idx"]] = bool(v) and all(x is not None and 30000 <= x <= 70000 for x in v)
    # plant macrofossil tables: every taxon count column [#] is a macrofossil count (887928, 856778, 880228, 882619)
    ctx["macro"] = bool(re.search(r"macro ?fossils?|macro-?remains|macroremains", norm(title)))
    round4_context(ctx, roles, rows)
    round5_context(ctx, roles, rows)


def round4_context(ctx, roles, rows):
    """dataset facts of the round-4 rules, each tested on the table's
    own values: the finest '< x' class of a sieve table, constant density fills, borrowed values named in a Reference column,
    and the dry basis of 'Grav ice cont' beside an 'absolute' ice content"""
    var = [r for r in roles if r["kind"] == "var"]
    col = lambda r: [fnum(re.sub(r"^[<>~]", "", x[r["idx"]].strip())) for x in rows]
    nm = lambda r: norm(r["name"])
    # audit R4 (pangaea_005): an unnamed 'Size fraction < 0.032 mm' closing a class table (823389: the 10 classes of each row sum to
    # 100 %) is its finest class, not a percent-finer value: its bound is the lowest lower bound of the range-named classes
    ctx["finest_lt"] = {}
    sizes = [r for r in var if nm(r).startswith("size fraction") and unit_dim(r["unit"]) == "percent"
             and not SPREAD.search(nm(r)) and not RANGE_SUFFIX.search(nm(r))]
    lows = [b[0] for b in (size_bounds(nm(r)) for r in sizes) if b and b[0] is not None and b[1] is not None]
    for r in sizes:
        m_ = re.fullmatch(r"size fraction\s*<\s*([\d.]+)\s*(mm|µm|μm|um)", nm(r))
        if not m_ or not lows or len(sizes) < 3:
            continue
        x = float(m_.group(1)) * (1.0 if m_.group(2) == "mm" else 0.001)
        if abs(x - min(lows)) > 1e-6:
            continue
        sums = []
        for row in rows:
            v = [y for y in (fnum(row[k["idx"]]) for k in sizes) if y is not None]
            if len(v) >= 3:
                sums.append(sum(v))
        ok = sum(abs(s - 100) <= 3 for s in sums)       # whole percents of 10 classes: rounding reaches +-2 (823389)
        if sums and ok >= 0.9 * len(sums):
            ctx["finest_lt"][r["idx"]] = (f"'{r['col']}' is the finest class of a class table (the size columns of a row sum to 100 +- 3 % "
                                          f"in {ok} of {len(sums)} rows): fraction below {x:g} mm, "
                                          "not a percent-finer value (R4, pangaea_005)")
    # audit R4 (pangaea_108/129/137): a density that repeats on 20 or more rows lacking an ice content (and on 2 % of the column),
    # printed with two or more padding zeros in a column of 3+ decimals, is a constant fill (922724 'BD perma' 0.88000 on 62 rows,
    # 0.93000 on 59, beside measured values such as 0.99490), not a measurement. Repeats of a value printed to its full precision
    # (Treat 863695 0.110 on 198 rows; per-sample repeats of time-step tables, 972634) are not fills.
    ice_cols = ctx["ice_cols"] = [r["idx"] for r in var if re.match(r"ice content|water content", nm(r)) and
                                  unit_dim(r["unit"]) == "percent"]
    ctx["density_fill"] = {}

    def padded(v):
        dec = (v.split(".") + [""])[1]
        return len(dec) >= 3 and len(dec) - len(dec.rstrip("0")) >= 2 and fnum(v) not in (None, 0)
    for r in var:
        if not nm(r).startswith("density") or unit_dim(r["unit"]) != "density":
            continue
        n_all = sum(bool(x[r["idx"]].strip()) for x in rows)
        seen = Counter(x[r["idx"]].strip() for x in rows if x[r["idx"]].strip() and
                       not any(x[j].strip() for j in ice_cols))
        fills = {v: n for v, n in seen.items() if n >= 20 and n >= 0.02 * n_all and padded(v)}
        if fills:
            ctx["density_fill"][r["idx"]] = fills
    # authors' decision 1b (2026-10-24): 'BD perma' is bulk_density_unspecified (extra CSV). The note gives this table's own evidence: values
    # below 0.85 g/cm3 cannot be frozen bulk densities; values above 1 / (1/2.65 + w/0.917), the dry density of a saturated sample
    # with the row's ice content w (dry basis: G/100 of 'Grav ice cont', or A/(100 - A) of an absolute ice content), cannot be dry ones
    grav_ = next((k for k in var if nm(k) == "ice content, gravimetric" and unit_dim(k["unit"]) == "percent"), None)
    abs_ = next((k for k in var if re.match(r"ice content", nm(k)) and re.search(r"absolut", norm(k["comment"] or ""))), None)
    for r in var:
        if nm(r) != "density, bulk, permafrost":
            continue
        ys = col(r)
        gs, as_ = (col(grav_) if grav_ else [None] * len(ys)), (col(abs_) if abs_ else [None] * len(ys))
        low = sum(y is not None and y < 0.85 for y in ys)
        high = n_ice = 0
        for y, g, a in zip(ys, gs, as_):
            w = g / 100 if g is not None and g >= 0 else a / (100 - a) if a is not None and 0 <= a < 100 else None
            if y is None or w is None:
                continue
            n_ice += 1
            high += y > 1 / (1 / 2.65 + w / 0.917) + 0.02
        r["qc_note"] = (f"basis not stated (PI decision 1b, 2026-10-24): {low} of {sum(y is not None for y in ys)} values of this "
                        f"column are below 0.85 g/cm3, which no frozen sample has" +
                        (f"; {high} of {n_ice} values with an ice content on the row exceed the dry density a saturated sample "
                         "with that ice content can have" if n_ice else "") + " (R4)")
    # audit R4 (pangaea_053/160): a 'Reference/source' column whose COMMENT reads 'Source for <X> value' and that says 'Field sample'
    # for the values measured on the row names where the others come from (987813 TOC, DBD: another terrain unit, another event,
    # the literature). 987813's Hg column lists the sample IDs the Hg was measured on, never 'Field sample': not used.
    ctx["ref_of"] = {}
    for r in roles:
        if nm(r) == "reference/source" and re.search(r"source for .+ value", norm(r["pcomment"] or "")) and \
                any(norm(x[r["idx"]]) == "field sample" for x in rows):
            j = r["idx"] - 1
            while j >= 0 and roles[j]["kind"] != "var":
                j -= 1
            if j >= 0:
                ctx["ref_of"][j] = r["idx"]
    # audit R4 (pangaea_108): 'Grav ice cont' beside an 'absolute' (wet-mass) ice content A = 100 G / (100 + G) is per dry mass
    grav = next((r for r in var if nm(r) == "ice content, gravimetric" and unit_dim(r["unit"]) == "percent"), None)
    absl = next((r for r in var if re.match(r"ice content", nm(r)) and re.search(r"absolut", norm(r["comment"] or ""))), None)
    if grav and absl and grav is not absl:
        pairs = [(g, a) for g, a in zip(col(grav), col(absl)) if g is not None and a is not None and g > -100]
        hits = sum(abs(100 * g / (100 + g) - a) <= 0.05 for g, a in pairs)
        if len(pairs) >= 5 and hits >= 0.8 * len(pairs):
            grav["qc_note"] = (f"dry-mass basis confirmed by the table: the absolute (wet-mass) ice content {absl['col']!r} equals "
                               f"100 G / (100 + G) of this column in {hits} of {len(pairs)} rows (R4, pangaea_108)")


# coordinates that the source says are the centre of an area, or approximate (R5, batches 4/28: 968905/968906, 919986)
AREA_POINT = re.compile(r"coordinates? (?:only )?give[ns]? (?:the )?cent(?:er|re) point|coordinates? not from the point|"
                        r"cent(?:er|re) point of (?:the )?[\w' -]*(?:delta|region|area|island|basin|valley|bay|plain)", re.I)
APPROX_POINT = re.compile(r"\bposition approximate\b|approximate (?:position|location|coordinates)|(?:position|coordinates) "
                          r"(?:are |is )?approximate", re.I)
FLAG_CELL = re.compile(r"^([#?])\s*(-?\d[\d.,]*)\s*$")            # PANGAEA cell flagged '#50', '?1', '#-29.9' (R5, batch 22)
FLAG_DEF = re.compile(r"^([#?]-?\d[\d.]*)\s*(?:=|:|stands for)\s*(.+)$", re.I)   # '#999: below detection limit', '#0 stands for n.d.'


def round5_context(ctx, roles, rows):
    """dataset facts of the round-5 rules, each tested on the table's own values"""
    var = [r for r in roles if r["kind"] == "var"]
    col = lambda r: [fnum(re.sub(r"^[<>~#?]", "", x[r["idx"]].strip())) for x in rows]
    nm = lambda r: norm(r["name"])
    ctx["dating_14c"] = "radiocarbon_age" in ctx["age_codes"].values()
    ctx["dated_col"] = next((r["idx"] for r in roles if nm(r) == "age, dated material"), None)
    ctx["r5_skip"], ctx["c_from_loi"], ctx["row_flags"] = {}, {}, defaultdict(dict)   # row_flags[col idx][row idx] = (derived, note)
    # C-PEAT 'Carbon [%] (C)', METHOD 'Computed/Converted': C = 0.524 x LOI on the rows (927717, 927763 ... 928629): an LOI-based
    # organic-carbon estimate (provisional organic_carbon_from_loi), not a measured C (R5, batches 1/25; S1 'C [%]' 20 datasets)
    loi = next((r for r in var if nm(r) == "loss on ignition" and unit_dim(r["unit"]) == "percent"), None)
    for r in var:
        if nm(r) != "carbon" or unit_dim(r["unit"]) != "percent" or loi is None or \
                not re.search(r"comput|convert", norm(f"{r['method']} {r['pcomment']}")):
            continue
        ratios = sorted(c / l for c, l in zip(col(r), col(loi)) if c is not None and l)
        if len(ratios) >= 3:
            med = ratios[len(ratios) // 2]
            hits = sum(abs(x / med - 1) <= 0.01 for x in ratios)
            if hits >= 0.8 * len(ratios):
                ctx["c_from_loi"][r["idx"]] = (f"C = {med:.3f} x LOI (column {loi['col']!r}) on {hits} of {len(ratios)} rows; METHOD "
                                               f"{r['method']!r}: organic carbon estimated from loss on ignition, not measured (R5)")
    # the same quantity twice, in a mass and a molar unit (846274 '[SO4]2- [mg/l]' and '[SO4]2- [mmol/l]'): the molar column is
    # skipped, the mass column (as measured by the same method) is kept (R5, batch 14/19)
    for r in var:
        if re.fullmatch(r"(p|n|µ|μ|u|m)?mol/l", norm(r["unit"])):
            twin = next((k for k in var if k is not r and nm(k) == nm(r) and unit_dim(k["unit"]) == "per_volume_liquid" and
                         not re.search(r"mol|eq", norm(k["unit"]))), None)
            if twin is not None:
                ctx["r5_skip"][r["idx"]] = f"same quantity as column {twin['col']!r}, given again in a molar unit"
    # 880718 'TOC [kg/m**3]': its values equal C % x DBD x 'Depth sed' x 10 (327 of 342 rows): an organic-carbon STOCK per area
    # (kg/m2) of a layer whose THICKNESS is the 'Depth sed' column. No stock variable: not loaded; the depth is no depth below the
    # surface (R5, batches 11/15, pangaea_060)
    ctx["layer_thickness"] = None
    dep = next((r for r in roles if r["kind"] == "depth" and r["role"] == "value"), None)
    cpc = next((r for r in var if nm(r) in ("carbon", "carbon, organic, total") and unit_dim(r["unit"]) == "percent"), None)
    dbd = next((r for r in var if nm(r) == "density, dry bulk"), None)
    for r in var:
        if nm(r) != "carbon, organic, total" or not re.fullmatch(r"kg/m\*\*[23]", norm(r["unit"])) or None in (dep, cpc, dbd):
            continue
        quad = [(y, c * b * d * 10) for y, c, b, d in zip(col(r), col(cpc), col(dbd), col(dep)) if None not in (y, c, b, d)]
        # within 15 %: the thickness is printed to 1 cm (0.07 m), which alone moves the product by up to 7 %
        rel = sorted(y / s for y, s in quad if s)
        hits = sum(abs(x - 1) <= 0.15 for x in rel)
        if len(quad) >= 10 and hits >= 0.8 * len(quad) and abs(rel[len(rel) // 2] - 1) <= 0.03:
            ctx["r5_skip"][r["idx"]] = (f"organic-carbon stock per area: the values equal C x DBD x {dep['col']} x 10 on {hits} of "
                                        f"{len(quad)} rows (kg/m2 of a layer; no stock variable)")
            ctx["layer_thickness"] = (dep["idx"], f"'{dep['col']}' is the thickness of the sampled organic layer, not a depth below "
                                                  f"the surface: {r['col']!r} = C x DBD x thickness x 10 on {hits} of {len(quad)} rows "
                                                  "(R5, pangaea_060)")
    # dry bulk density above the wet bulk density of the same row (846274: 16 of 77 rows) cannot be: flagged, value kept (R5, batch 14)
    wbd = next((r for r in var if nm(r) == "density, wet bulk"), None)
    if dbd is not None and wbd is not None:
        for k, (d, w) in enumerate(zip(col(dbd), col(wbd))):
            if d is not None and w is not None and d > w:
                ctx["row_flags"][dbd["idx"]][k] = (0, "questionable", f"dry bulk density {d:g} above the wet bulk density {w:g} of the same row "
                                                      "(impossible: a source or transcription error; value kept, R5)")
    # mass susceptibility in 10**-6 m**3/kg whose median exceeds 100 (963940 Barentsburg: 909-1119): two to three orders above
    # sediment values; the unit is probably 10**-8 or 10**-9 m**3/kg. Flagged, value and unit as given (R5, batches 6/10)
    for r in var:
        v = sorted(x for x in col(r) if x is not None)
        if nm(r) == "magnetic susceptibility, mass" and re.search(r"10\*\*-6", r["unit"] or "") and v and v[len(v) // 2] > 100:
            for k, x in enumerate(col(r)):
                if x is not None:
                    ctx["row_flags"][r["idx"]][k] = (0, "questionable", f"median {v[len(v) // 2]:g} x 10**-6 m**3/kg in this column is far above "
                                                        "sediment values (< 10): the unit is probably 10**-8 or 10**-9 m**3/kg; "
                                                        "value and unit as given (R5)")
    # YMCA 922724 'BD perma' computed in two more ways than 2.65 / (1 + G/100) (R3): through the absolute ice content,
    # 2.65 x (1 - A/100) (79 rows with no gravimetric ice), and from TOC on rows without ice content, 1 / (0.99893 + 0.007526 TOC)
    # (428 of 499 rows). Each formula is used only when it holds on 10 or more rows of the table (R5, batches 11/16/22)
    ctx["bd_r5"] = {}
    absl = next((k for k in var if re.match(r"ice content", nm(k)) and re.search(r"absolut", norm(k["comment"] or ""))), None)
    toc = next((k for k in var if nm(k) == "carbon, organic, total" and unit_dim(k["unit"]) == "percent"), None)
    ice_cols = [k["idx"] for k in var if re.match(r"ice content|water content", nm(k)) and unit_dim(k["unit"]) == "percent"]
    for r in var:
        if nm(r) != "density, bulk, permafrost":
            continue
        f_abs = lambda y, a: abs(2.65 * (1 - a / 100) - y) <= 0.006
        f_toc = lambda y, t: abs(1 / (0.99893 + 0.007526 * t) - y) <= 0.006
        n_abs = sum(f_abs(y, a) for y, a in zip(col(r), col(absl)) if None not in (y, a)) if absl else 0
        n_toc = sum(f_toc(fnum(x[r["idx"]]), fnum(x[toc["idx"]])) for x in rows if toc and fnum(x[r["idx"]]) is not None and
                    fnum(x[toc["idx"]]) is not None and not any(x[j].strip() for j in ice_cols)) if toc else 0
        ctx["bd_r5"][r["idx"]] = (absl["idx"] if n_abs >= 10 else None, toc["idx"] if n_toc >= 10 else None, ice_cols)
    # codes defined in the table's own cells ('#999: below detection limit', '#1 = pollen ... present', '#0 stands for n.d.')
    ctx["flag_defs"] = {}
    for x in rows:
        for v in x:
            m_ = FLAG_DEF.match(v.strip())
            if m_:
                ctx["flag_defs"][m_.group(1)] = m_.group(2).strip()[:120]
    # (source-complete review, 2026-10-27, P1 919469) also a code defined in a parameter COMMENT: 'Age dated [ka]' COMMENT '#0 = modern' (F14C > 1) made
    # '#0.000' a doubtful-flagged 0 yr BP; Treat 863695 'Sph' COMMENT '#1 = present'
    for r in roles:
        for m_ in re.finditer(r"([#?]-?\d[\d.]*)\s*(?:=|:|stands for)\s*([^;,]+)", r["pcomment"] or ""):
            ctx["flag_defs"].setdefault(m_.group(1), m_.group(2).strip()[:120])


def runs_and_fills(ctx, roles, rows, ev_of, depth_of):
    """per-row flags of round 5 that need the events and depths: repeated (resampled) rows, constant runs, density fills
    (R5, batches 1/2/25/28: 927717, 847262, 968906)"""
    var = [r for r in roles if r["kind"] == "var"]
    nm = lambda r: norm(r["name"])
    flags = ctx["row_flags"]
    # a resampled series: a regular depth grid on which >= 30 % of the rows repeat every value of the row above (C-PEAT 1-cm
    # series: 927717 184 of 464 rows, 928559, 928622 ...). The repeating rows are derived + questionable, the others noted
    numv = [r for r in var if sum(fnum(x[r["idx"]]) is not None for x in rows) > 0.5 * len(rows)]
    deps = [depth_of(x) for x in rows]
    steps = Counter(round(b - a, 4) for a, b in zip(deps, deps[1:]) if a is not None and b is not None)
    rep = [k for k in range(1, len(rows)) if ev_of(rows[k]) == ev_of(rows[k - 1]) and None not in (deps[k], deps[k - 1]) and
           deps[k] != deps[k - 1] and
           [rows[k][r["idx"]] for r in numv] == [rows[k - 1][r["idx"]] for r in numv] and any(rows[k][r["idx"]].strip() for r in numv)]
    if len(rows) >= 25 and len(numv) >= 2 and steps and steps.most_common(1)[0][1] >= 0.9 * sum(steps.values()) and \
            len(rep) >= 0.3 * (len(rows) - 1):
        share = f"{len(rep)} of {len(rows) - 1} rows of this regular depth series repeat every value of the row above"
        ctx["resampled"] = {r["idx"] for r in numv}        # (source-complete review, 2026-10-27) its linear ramps: sc_row_flags
        for r in numv:
            for k in range(len(rows)):
                flags[r["idx"]].setdefault(k, (1, "questionable", f"value repeated from the row above (depth {deps[k - 1]:g} m): {share}, a "
                                                  "gap-filled or resampled series, not a measurement of this slice (R5)")
                                           if k in rep else (0, "unchecked", f"{share}: a resampled series, this value may be interpolated (R5)"))
    # one value of a content or density column on >= 10 consecutive rows of one event at different depths (847262 BK-8 'Water dm'
    # = 100 on 19 rows): a constant run, flagged questionable (not derived: it may be real, e.g. an ice body)
    for r in var:
        if unit_dim(r["unit"]) not in ("percent", "density"):
            continue
        # only a run of a water / ice content at 100 % or at the column's lowest value (a cap or a detection-limit placeholder: YMCA TOC 0.100 / 0.070);
        # a run of any other value can be a block value of the source (Treat 863695 TC/TN), left alone
        lowest = min((x for x in (fnum(y[r["idx"]]) for y in rows) if x is not None), default=None)
        k = 0
        while k < len(rows):
            v, e = rows[k][r["idx"]].strip(), ev_of(rows[k])
            j = k
            while j + 1 < len(rows) and rows[j + 1][r["idx"]].strip() == v and ev_of(rows[j + 1]) == e:
                j += 1
            if v and fnum(v) not in (None, 0) and (fnum(v) == 100 and re.match(r"(water|ice) content", nm(r)) or
                                                   fnum(v) == lowest) and j - k + 1 >= 10 and \
                    None not in deps[k:j + 1] and len({deps[t] for t in range(k, j + 1)}) == j - k + 1:
                for t in range(k, j + 1):
                    flags[r["idx"]].setdefault(t, (0, "questionable", f"{v} on {j - k + 1} consecutive rows of this event (depths {deps[k]:g}-"
                                                      f"{deps[j]:g} m): a constant run, possibly a placeholder; value kept (R5)"))
            k = j + 1
    # a density value assigned to whole cores: on >= 3 consecutive layers of one event while the TOC of those layers varies by
    # x1.5 or more (968906 synthesis: DBD 1.55 on the Mackenzie cores, TOC 3.09-10.52). Every row of the column with that value
    # is derived + questionable, as the R4 constant fills (R5, batch 28)
    toc = next((r for r in var if nm(r) in ("carbon, organic, total", "carbon, total") and unit_dim(r["unit"]) == "percent"), None)
    for r in var:
        if not nm(r).startswith("density") or unit_dim(r["unit"]) != "density" or toc is None or r["idx"] in ctx["density_fill"]:
            continue
        fills = {}
        k = 0
        while k < len(rows):
            v, e = rows[k][r["idx"]].strip(), ev_of(rows[k])
            j = k
            while j + 1 < len(rows) and rows[j + 1][r["idx"]].strip() == v and ev_of(rows[j + 1]) == e:
                j += 1
            t = [fnum(rows[q][toc["idx"]]) for q in range(k, j + 1) if fnum(rows[q][toc["idx"]])]
            if v and j - k + 1 >= 3 and len(t) >= 3 and max(t) >= 1.5 * min(t):
                lo, hi = fills.get(v, (min(t), max(t)))
                fills[v] = (min(lo, min(t)), max(hi, max(t)))
            k = j + 1
        for v, (lo, hi) in fills.items():
            n_ = sum(x[r["idx"]].strip() == v for x in rows)
            for k, x in enumerate(rows):
                if x[r["idx"]].strip() == v:
                    flags[r["idx"]][k] = (1, "questionable", f"assigned value: {v} is printed on {n_} rows of this column and on 3 or more successive "
                                             f"layers of a core whose TOC varies {lo:g}-{hi:g} %; not a density measured on this "
                                             "sample (R5)")
    return flags


def dataset_context(title, roles, rows, abstract=""):
    """dataset facts the variable rules need -> (ctx, title material, its rule, samples are water/ice by title)"""
    codes, err = age_codes(roles, rows, title)
    ctx = {"has_toc": any(norm(r["abbr"]) in ("toc", "tc") for r in roles), "age_codes": codes, "age_err": err,
           "title": norm(title), "roles": roles,
           "named_water_iso": {v for r in roles for k, v in (("δ18o, water", "d18o_water"),
                                                             ("δ deuterium, water", "d2h_water")) if norm(r["name"]) == k}}
    ctx["age_model"] = age_model_cols(roles, rows)
    for i in ctx["age_model"]:
        codes.pop(i, None)
    ctx["spread_of"] = spread_pairs(roles, codes)
    ctx["tic_twin"] = tic_twins(roles, rows)
    ctx["cum_sizes"] = cumulative_sizes(roles, rows)
    round3_context(ctx, title, roles, rows)
    mat, mat_rule = material(title, abstract)
    title_water = mat in WATERY or (TITLE_WATER.search(norm(title)) is not None and not NOT_TITLE_WATER.search(norm(title)))
    return ctx, mat, mat_rule, title_water


# --- source-complete review fixes (source-complete review, 2026-10-27, P1-P5.md) ------------------------------------------
# authors' decision A (2026-10-27): a source column that states frozen / unfrozen per sample sets the sample's frozen state: sample.frozen_state
# (frozen / unfrozen / partially_frozen) and sample.frozen_state_as_given (the source's wording), added by the coding assistant on 2026-10-28;
# physical_status is the curation state and stays 'unknown'. The evidence is repeated in the sample note. Columns: Treat 863695 'Code' (COMMENT Frozen/Unfrozen: F / U), Fuchs 968906 'Samp type' (COMMENT 1=active
# layer, 2=permafrost, 3=undefined), 967494 / 895541 / 959782 / 919788 'Active layer or permafrost (layer)', Jaspers 987813 'al/p', 969456
# 'In-situ sample state (frozen ...)', and a cryostructure cell that is only 'Thawed' / 'frozen' / 'unfrozen'. An active-layer sample is
# stored unfrozen (thawed when sampled in summer), a permafrost sample frozen; the note keeps which the source said.
FROZEN_COL = re.compile(r"frozen|active layer or permafrost|in-situ sample state")
FROZEN_WORD = [(re.compile(r"^(half[- ]?frozen|partially frozen|partly frozen)$"), "partially_frozen"),
               # (R6 2026-10-29, FIXES_R6 P16) 864825 Layer 'surface active layer' / 'bottom active layer'
               (re.compile(r"^(u|unfrozen|thawed|active layer|al|active layer layer|seasonally thawed|"
                           r"(?:surface|bottom|upper|lower|top|base of the|base of) active layer)$"), "unfrozen"),
               (re.compile(r"^(f|frozen|p|pf|permafrost|permafrost layer)$"), "frozen")]
# 845551 and siblings, event COMMENT 'SIPRE permafrost corer for frozen section (0-268 cm); piston hammer corer for unfrozen section (268-393
# cm)'; 898743 'unfrozen conditions from ~1,6 to ~7,5 m'
FROZEN_RANGE = re.compile(r"\b(un)?frozen (?:section|part|sediments?|conditions|interval|ground)\s*\(?\s*(?:from\s*)?~?(\d+(?:[.,]\d+)?)\s*"
                          r"(?:-|–|to)\s*~?(\d+(?:[.,]\d+)?)\s*(cm|m)\b", re.I)


def sc_row_flags(ctx, roles, rows, ev_of):
    """ (source-complete review, 2026-10-27) per-row flags of the source-complete review, each tested on the row's own values; written into ctx['row_flags']
    without overwriting an earlier flag:
    - total carbon above the loss on ignition of the row (Treat 863695: VAR-BB-01 LOI 3.77 / TC 22.33; 16 rows): carbon cannot exceed
      the organic matter burnt off (TC >= 2 %, so a carbonate-only sediment with LOI ~ TC is not flagged); TN above TC (OKS-ROG-02);
      LOI 0.00 beside TC > 1 % (HOL-JLB-02/04/06 Sphagnum peat): a missing value printed as 0;
    - a linear ramp in a resampled 1 cm series (C-PEAT 927717: C 52.380, 52.328, 52.275 ... between measured depths): rows whose value
      lies on the straight line between the rows above and below, in a table runs_and_fills found resampled, are interpolated"""
    var = [r for r in roles if r["kind"] == "var" and unit_dim(r["unit"]) == "percent"]
    nm = lambda r: norm(r["name"])
    tc = next((r for r in var if nm(r) == "carbon, total" or ctx["plain_cn"].get(r["idx"]) == "total_carbon"), None)
    loi = next((r for r in var if nm(r) == "loss on ignition"), None)
    tn = next((r for r in var if nm(r) == "nitrogen, total" or ctx["plain_cn"].get(r["idx"]) == "total_nitrogen"), None)
    flags = ctx["row_flags"]
    put = lambda j, k, note: flags[j].setdefault(k, (0, "questionable", note))
    for k, x in enumerate(rows):
        c_ = fnum(x[tc["idx"]]) if tc else None
        l_ = fnum(x[loi["idx"]]) if loi else None
        n_ = fnum(x[tn["idx"]]) if tn else None
        if c_ is not None and l_ is not None and l_ > 0 and c_ >= 2 and c_ > l_:
            note = f"total carbon {c_:g} % above the loss on ignition {l_:g} % of the same row: impossible, a source error (SC 2026-10-27)"
            put(tc["idx"], k, note)
            put(loi["idx"], k, note)
        if l_ == 0 and c_ is not None and c_ > 1 and x[loi["idx"]].strip():
            put(loi["idx"], k, f"loss on ignition printed {x[loi['idx']].strip()} beside total carbon {c_:g} %: a missing value written as 0, "
                               "not a measurement (SC 2026-10-27)")
        if n_ is not None and c_ is not None and c_ > 0 and n_ > c_:
            put(tn["idx"], k, f"total nitrogen {n_:g} % above total carbon {c_:g} % of the same row: impossible in soil, a source error "
                              "(SC 2026-10-27)")
    if ctx.get("resampled"):
        for r in [r for r in roles if r["kind"] == "var" and r["idx"] in ctx["resampled"]]:
            j = r["idx"]
            for k in range(1, len(rows) - 1):
                a, b, c = (fnum(rows[q][j]) for q in (k - 1, k, k + 1))
                if None in (a, b, c) or len({ev_of(rows[q]) for q in (k - 1, k, k + 1)}) > 1 or a == b == c:
                    continue
                dec = max(len((rows[q][j].strip().split(".") + [""])[1]) for q in (k - 1, k, k + 1))
                if abs((b - a) - (c - b)) <= 1.5 * 10 ** -dec and abs(b - a) > 0:
                    prev = flags[j].get(k)
                    if prev is None or not prev[0]:
                        flags[j][k] = (1, "questionable", f"{rows[k][j].strip()} lies on the straight line between the rows above ({rows[k - 1][j].strip()}) "
                                                          f"and below ({rows[k + 1][j].strip()}): linearly interpolated in a resampled series, not "
                                                          "measured on this slice (SC 2026-10-27)")


def frozen_word(cell, codes=None):
    t = norm(cell)
    if codes and t in codes:
        t = codes[t]
    return next((state for rx, state in FROZEN_WORD if rx.match(t)), None)


def frozen_cols(roles, rows):
    """col idx -> code map ({'1': 'active layer', ...}, may be empty) of the columns that state the frozen state of each row"""
    out = {}
    for r in roles:
        if r["kind"] == "depth":
            continue
        cells = [x[r["idx"]].strip() for x in rows if x[r["idx"]].strip()]
        if not cells:
            continue
        said = norm(f"{r['name']} {r['pcomment'] or ''} {r['hdr_comment'] or ''}")
        codes = {k: norm(v) for k, v in re.findall(r"(\d+)\s*=\s*([^,;=]+?)(?=\s*(?:[,;]|\d+\s*=|$))", r["pcomment"] or "")}
        cryo = re.search(r"cryostruct|cryotext", norm(r["name"]))
        # (R6 2026-10-29, FIXES_R6 P16) a column of any name whose cells are mostly the words 'permafrost' / 'active layer' (Jongejans
        # 892306-8 'Sediment type' = permafrost / active layer / thermokarst lake; 864825 'Layer description'); one- and two-letter codes
        # (F, U, P, AL, PF) count only in a column whose name or comment says so
        words = sum(frozen_word(v) is not None and not re.fullmatch(r"[a-z]{1,2}", norm(v)) for v in cells)
        if not (FROZEN_COL.search(said) or cryo or any(frozen_word(v) for v in codes.values())) and \
                not (words >= 0.5 * len(cells) and r["kind"] != "struct"):
            continue
        hits = sum(frozen_word(v, codes) is not None for v in cells)
        if cryo and hits:                       # a cryostructure column: only its cells that are a frozen-state word ('Thawed', 915100)
            out[r["idx"]] = codes
        elif not cryo and hits >= 0.5 * len(cells):
            out[r["idx"]] = codes
    return out


def frozen_ranges(comment):
    """[(top m, bottom m, state, text)] from an event COMMENT naming frozen / unfrozen depth ranges"""
    out = []
    for m in FROZEN_RANGE.finditer(comment or ""):
        f = 0.01 if m.group(4).lower() == "cm" else 1.0
        a, b = (float(m.group(i).replace(",", ".")) * f for i in (2, 3))
        out.append((min(a, b), max(a, b), "unfrozen" if m.group(1) else "frozen", m.group(0)))
    return out


def same_point(la, lo, la2, lo2, la_s="", lo_s=""):
    """two positions equal at the printed precision of the first (half its last digit, at least 0.0005 deg)"""
    d = max(parse.decimals_of(str(la_s).strip()), parse.decimals_of(str(lo_s).strip()), 0) if la_s else 3
    tol = max(0.5 * 10 ** -min(d, 3), 0.0005) + 1e-9
    return None not in (la, lo, la2, lo2) and abs(la - la2) <= tol and abs(lo - lo2) <= tol


# --- round-6 fixes (R6 2026-10-29,  group P; decisions of the authors R05 / R06 of 2026-10-29) ----------------------
# (decision of the authors, 2026-10-29, refining R05; cut of 2026-11-04) an LOI below this, with no measured carbon, is mineral: the organic-matter
# equivalent of the cut (hpc/material_cut.py, 30 %; 20.7 % before)
LOI_MINERAL_PCT = ORG_OM_PCT
# (R6, per_source_709) an event that is a weather station (PANGAEA label '(RHM_ID...)' = Roshydromet station id, COMMENT 'station: ...')
# is the climate station of a study, not where the samples were taken. A station with a known study site takes that site's point and
# radius; any other keeps its point with a place-name radius
STATION_EVENT = re.compile(r"\(RHM_ID\d+\)|\bstation:\s*\w", re.I)
STATION_SITES = {"Batagay (RHM_ID24263)": (67.58, 134.77, 2000.0, "the Batagay megaslump (event Batagay_megaslump of PANGAEA 904083, "
                                                                   "67.58 N 134.77 E), where the B17 ice wedges were sampled")}
STATION_RADIUS_M = 30_000.0
# (R6, FIXES_R6 P9) compilation datasets that re-publish the samples of an original dataset (Opel et al. 2019 'Spatial comparison' tables,
# Barentsburg 963953, the C-PEAT 1 cm resampling of a Treat et al. core): each sample of the later-loaded dataset that matches one of the
# other is linked same_as (identity_assertion, sample level), with the evidence. Matching: 'label' = same sample label (and, when both
# give them, the same water-isotope values); 'depth' = same feature and top depth, ion values equal; 'values' = the 1 cm row lies in the
# other's interval and DBD / TC / TN agree at their printed precision (points within 0.1 deg). Pairs as (dataset, other dataset, match)
TWIN_DATASETS = [("904083", "904084", "label"), ("904099", "919469", "label"), ("615810", "904088", "label"),
                 ("884612", "904092", "label"), ("907525", "963953", "depth"), ("863695", "928641", "values")]
# (R6, FIXES_R6 P18) YMCA 922724 compiles the AWI exposure profiles; its ice contents are permuted against the original datasets in the
# Kha-2 profile (Kha-2-18 holds Kha-2-20's, Kha-2-16 holds Kha-2-17's ...). Compared by Sample ID with the AWI originals that give both
# the absolute and the gravimetric ice content
YMCA_ICE_REFS = ("611410", "611412", "611413", "611414", "611415", "611416", "611417", "611419", "611422", "611423", "611425", "611426",
                 "611427", "611429", "611535", "727665")
R6_DATE = "2026-10-29"


def is_station_event(e):
    return bool(STATION_EVENT.search(e.get("full") or "") or STATION_EVENT.search(e.get("COMMENT") or ""))


def so4_as_sulfate(roles, rows):
    """(R6 2026-10-29, FIXES_R6 P1, 937334) 'Sulfur in sulfate [mg/l] (S in SO4*2-)': units.py converts S to SO4 (x 2.99626) from the column
    name. When the table has a mineralization (sum of ions), the sum with the values as printed is compared with the sum after that factor;
    if the printed values close the ion balance (median ion sum / mineralization near 1) and the converted ones do not, the values are
    already sulfate. -> {col idx: note}"""
    var = [r for r in roles if r["kind"] == "var"]
    s_col = [r for r in var if norm(r["name"]) == "sulfur in sulfate" and unit_dim(r["unit"]) == "per_volume_liquid"]
    mnz = next((r for r in var if norm(r["name"]) == "mineralization" and unit_dim(r["unit"]) == "per_volume_liquid"), None)
    if not s_col or mnz is None:
        return {}
    fm = 1000.0 if norm(mnz["unit"]) == "g/l" else 1.0
    ions = [r for r in var if r is not mnz and norm(r["unit"]) == "mg/l" and norm(r["name"]) != "ph"]
    nak = next((r for r in ions if norm(r["name"]) == "sodium and potassium ions"), None)
    out = {}
    for s in s_col:
        r0, r1 = [], []
        for x in rows:
            m_ = fnum(x[mnz["idx"]])
            if not m_ or m_ <= 0:
                continue
            tot = 0.0
            for r in ions:
                if nak is not None and fnum(x[nak["idx"]]) is not None and norm(r["name"]) in ("sodium", "potassium"):
                    continue                      # '[Na+]+[K+]' printed on the row: Na+ and K+ are not added again
                tot += fnum(x[r["idx"]]) or 0.0
            sv = fnum(x[s["idx"]]) or 0.0
            r0.append(tot / (m_ * fm))
            r1.append((tot + sv * (96.06 / 32.06 - 1)) / (m_ * fm))
        if len(r0) < 5:
            continue
        med = lambda v: sorted(v)[len(v) // 2]
        if abs(med(r0) - 1) <= 0.15 and abs(med(r0) - 1) < abs(med(r1) - 1):
            out[s["idx"]] = (f"values already sulfate: the ions as printed sum to {med(r0):.2f} x the mineralization ({mnz['col']!r}, median "
                             f"of {len(r0)} rows), {med(r1):.2f} x with the S -> SO4 factor 2.99626; stored as SO4 without the factor "
                             "(R6 2026-10-29, pangaea_005)")
    return out


def ec_unit_check(roles, rows):
    """(R6 2026-10-29, FIXES_R6 P10, 907525) an EC column headed mS/m whose values are 100 x too low for the ions of the same rows (TDS / EC
    about 0.5-0.9 mg/l per uS/cm in natural waters): 907525 'EC [mS/m]' 0.01-0.06 beside Cl- 22 mg/l; 963953 prints the same samples as
    61.8 uS/cm. The unit is mS/cm. -> {col idx: (factor to uS/cm, note)}"""
    var = [r for r in roles if r["kind"] == "var"]
    ions = [r for r in var if norm(r["unit"]) == "mg/l" and norm(r["name"]) in (
        "chloride", "sulfate", "bicarbonate ion", "sodium", "potassium", "magnesium", "calcium", "nitrate")]
    out = {}
    for r in var:
        if not norm(r["name"]).startswith("conductivity") or norm(r["unit"]) != "ms/m" or len(ions) < 3:
            continue
        ratio = []
        for x in rows:
            ec, v = fnum(x[r["idx"]]), [fnum(x[k["idx"]]) for k in ions if fnum(x[k["idx"]]) is not None]
            if ec and ec > 0 and len(v) >= 3:
                ratio.append(sum(v) / (ec * 10))          # mg/l per uS/cm if the unit were mS/m
        if len(ratio) < 5:
            continue
        med = sorted(ratio)[len(ratio) // 2]
        if med >= 20 and 0.2 <= med / 100 <= 2.0:
            out[r["idx"]] = (1000.0, f"unit printed mS/m, but the ion sum of the same rows is {med:.0f} x the EC read as mS/m (median of "
                                     f"{len(ratio)} rows; natural waters 0.5-0.9) and {med / 100:.2f} x read as mS/cm: the values are mS/cm "
                                     "(x1000 -> uS/cm); unit_as_given kept as printed (R6 2026-10-29, pangaea_205)")
    return out


def size_class_scale(roles, rows, cum=()):
    """(R8 2026-10-29, the authors approved; 883538 Hohberg) a table of size-class columns headed '%' whose class fractions of one sample sum to a power of
    ten times 100 (883538: 92 laser classes, every row sums to 965,998-966,882 = 96.6 % x 10^4). -> {} or {"cols": {col idx}, "exp": k,
    "all_rows": bool, "lo": min sum, "hi": max sum, "n": rows}: when EVERY row with class values sums to 90-105 % after dividing by 10^k the
    columns are divided ('all_rows'); when only the median row does, the columns are flagged questionable instead. Only tables with >= 10
    non-cumulative 'Size fraction' columns in %, only k = 1-6."""
    cols_ = [r["idx"] for r in roles if r["kind"] == "var" and norm(r["name"]) == "size fraction" and unit_dim(r["unit"]) == "percent"
             and r["idx"] not in set(cum)]
    if len(cols_) < 10:
        return {}
    sums = []
    for x in rows:
        v = [fnum(x[j]) for j in cols_]
        v = [y for y in v if y is not None]
        if len(v) >= 5:
            sums.append(sum(v))
    if len(sums) < 1:
        return {}
    med = sorted(sums)[len(sums) // 2]
    for k in range(1, 7):
        if 90 <= med / 10 ** k <= 105:
            ok = all(90 <= s / 10 ** k <= 105 for s in sums)
            return {"cols": set(cols_), "exp": k, "all_rows": ok, "lo": min(sums), "hi": max(sums), "n": len(sums)}
    return {}


TN_PERMIL_TOL = math.log(1.6)       # (R7) a printed integer C/N beside a one-decimal TOC agrees with TOC/TN to within ~25 % on small TOC


def tn_permil_check(roles, rows):
    """(R7 2026-10-29, fixcheck_033/034, 757270) a 'Nitrogen, total [%]' column whose values are mg/g (per mil) printed as %: the dataset's own
    C/N column equals TOC / (TN / 10) on the rows, not TOC / TN (757270: TOC 0.9, TN '1.20', C/N 8 = 0.9 / 0.12; median of C/N / (TOC/TN)
    9.97). Tested on the table's own values; the column is read as mg/g only when at least 10 rows test, the median of
    C/N / (TOC / (TN/10)) lies within 0.85-1.15 and 80 % of the rows fit /10 better than as printed. -> {} or
    {"tn": col idx, "cn": col idx, "rows": {row idx: "fix" | "keep" | "col"}, "med": median, "n": rows tested}. A row whose C/N fits TN as
    printed ('keep') is not divided, it is flagged; a row without C/N is decided by its TOC / TN where one reading only is a soil C/N
    ('fix_toc' / 'keep_toc'), else ('col') it follows the column."""
    var = [r for r in roles if r["kind"] == "var"]
    tn = next((r for r in var if norm(r["name"]) == "nitrogen, total" and unit_dim(r["unit"]) == "percent"), None)
    toc = next((r for r in var if norm(r["name"]) == "carbon, organic, total" and unit_dim(r["unit"]) == "percent"), None)
    cn = next((r for r in var if norm(r["name"]) in ("carbon/nitrogen ratio", "c/n ratio") and not r["unit"]), None)
    if not (tn and toc and cn):
        return {}
    dec, r10s = {}, []
    for k, x in enumerate(rows):
        n_, c_, q_ = fnum(x[tn["idx"]]), fnum(x[toc["idx"]]), fnum(x[cn["idx"]])
        if n_ is None:
            continue
        if not (n_ > 0 and c_ and c_ > 0 and q_ and q_ > 0):
            # no C/N on the row: its TOC / TN decides when only one reading gives a soil C/N (3-60); 757270 TNW-99_17d TOC 1.5 / TN 0.74
            # (2.0 as printed, 20 as mg/g) -> fix; TNW-99_9d TOC 0.7 / TN 0.10 (7 as printed, 70 as mg/g) -> keep
            ok_ = lambda v: 3 <= v <= 60
            if n_ > 0 and c_ and c_ > 0 and ok_(c_ / (n_ / 10)) != ok_(c_ / n_):
                dec[k] = "fix_toc" if ok_(c_ / (n_ / 10)) else "keep_toc"
            else:
                dec[k] = "col"
            continue
        l10, l1 = abs(math.log(q_ * n_ / 10 / c_)), abs(math.log(q_ * n_ / c_))
        if l10 <= TN_PERMIL_TOL and l10 < l1:
            dec[k] = "fix"
            r10s.append(q_ * n_ / 10 / c_)
        elif l1 <= TN_PERMIL_TOL:
            dec[k] = "keep"
        else:
            dec[k] = "col"
    tested = sum(1 for v in dec.values() if v in ("fix", "keep")) + sum(1 for k, v in dec.items() if v == "col" and fnum(rows[k][cn["idx"]]))
    if len(r10s) < 10 or len(r10s) < 0.8 * tested:
        return {}
    med = sorted(r10s)[len(r10s) // 2]
    if not 0.85 <= med <= 1.15:
        return {}
    return {"tn": tn["idx"], "cn": cn["idx"], "rows": dec, "med": med, "n": len(r10s)}


def pb210_twin(roles, rows, codes):
    """(R6 2026-10-29, FIXES_R6 P3, 936500) a 210Pb 'Calendar age [ka BP]' column that repeats the 'Age [a AD/CE]' column of the same method
    ((1950 - AD) / 1000 on the rows that have both): the same age given twice -> {col idx: (reason, row idxs with the AD value)}. Rows
    of the ka BP column without an AD value (934281 'SCP', 'Kebister Tephra') stay"""
    ad = [r for r in roles if codes.get(r["idx"]) == "pb210_age" and re.search(r"\bad\b", norm(r["unit"]))]
    out = {}
    for r in roles:
        if r["kind"] != "var" or not re.fullmatch(r"ka bp", norm(r["unit"])) or \
                age_kind(f"{r['method'] or ''} | {r['pcomment'] or ''}") != "pb210_age":
            continue
        for a in ad:
            pairs = [(fnum(x[a["idx"]]), fnum(x[r["idx"]])) for x in rows]
            pairs = [(p, q) for p, q in pairs if p is not None and q is not None]
            if len(pairs) >= 3 and sum(abs((1950 - p) / 1000 - q) <= 0.0006 for p, q in pairs) >= 0.9 * len(pairs):
                out[r["idx"]] = (f"same 210Pb age as column {a['col']!r}, given again in ka BP ((1950 - AD) / 1000) (R6 2026-10-29)",
                                 {k for k, x in enumerate(rows) if fnum(x[a["idx"]]) is not None and fnum(x[r["idx"]]) is not None})
    return out


def interp_flags(ctx, roles, rows, ev_of):
    """(R6 2026-10-29, FIXES_R6 P7) rows the source says are interpolated: a row comment 'Stopped interpolating here - millenium reached'
    (C-PEAT 928640, 927537, 928638 ...) closes a 1 cm series resampled from the measured slices: every row of the event above it is
    interpolated; a comment 'Missing 1 cm - interpolated' marks its own row. Values derived + questionable, as Usinsk 927717"""
    comm = [r["idx"] for r in roles if ROW_COMMENT_COLS.match(norm(r["name"]))]
    var = [r["idx"] for r in roles if r["kind"] == "var"]
    flags, done = ctx["row_flags"], set()
    for j in comm:
        for k, x in enumerate(rows):
            t = norm(x[j])
            if re.search(r"stopped interpolat", t):
                ks = [q for q in range(k) if ev_of(rows[q]) == ev_of(x) and q not in done]
                note = (f"interpolated: the source's comment {x[j].strip()!r} on row #{k + 1} says the rows above it are a series interpolated "
                        "to 1 cm, not measured slices (R6 2026-10-29)")
            elif re.search(r"\binterpolat", t):
                ks, note = [k], f"interpolated: the source's comment on this row says {x[j].strip()!r} (R6 2026-10-29)"
            else:
                continue
            for q in ks:
                done.add(q)
                for c in var:
                    if not rows[q][c].strip():
                        continue
                    prev = flags[c].get(q)
                    flags[c][q] = (1, "questionable", note if prev is None else f"{prev[2]}; {note}")


def ymca_ice_check(rows, cols):
    """(R6 2026-10-29, FIXES_R6 P18) 922724 ice contents compared by Sample ID with the AWI original datasets. -> {row idx: note} for rows
    whose absolute AND gravimetric ice contents both differ from the original's (> 0.6 %)"""
    def rd(p):
        f = RAW / p / "data.tab"
        if not f.exists():
            return None, []
        _, c, r = read_tab(f)
        return c, r
    lab = cols.index("Sample ID") if "Sample ID" in cols else None
    ig = next((i for i, c in enumerate(cols) if c.startswith("Grav ice cont")), None)
    ia = next((i for i, c in enumerate(cols) if c.startswith("Ice [%]")), None)
    if None in (lab, ig, ia):
        return {}
    ref, by_val, labels = {}, {}, {}
    for p in YMCA_ICE_REFS:
        c2, r2 = rd(p)
        if not c2:
            continue
        l2 = next((i for i, c in enumerate(c2) if split_col(c)[0] in ("Sample label", "Sample ID", "Sample code/label")), None)
        a2 = next((i for i, c in enumerate(c2) if c.startswith("Ice [%]") and re.search(r"absolut", c)), None)
        g2 = next((i for i, c in enumerate(c2) if c.startswith("Ice [%]") and re.search(r"gravimetric", c)), None)
        if None in (l2, a2, g2):
            continue
        for x in r2:
            a, g = fnum(x[a2]), fnum(x[g2])
            if x[l2].strip():
                labels.setdefault(x[l2].strip(), p)
            if x[l2].strip() and a is not None and g is not None:
                ref[x[l2].strip()] = (a, g, p)
                by_val[(round(a, 1), round(g, 1))] = x[l2].strip()
    out = {}
    for k, x in enumerate(rows):
        L, a, g = x[lab].strip(), fnum(x[ia]), fnum(x[ig])
        if L not in labels or a is None or g is None:
            continue
        other = by_val.get((round(a, 1), round(g, 1)))
        other = other if other and other != L else None
        if L in ref and abs(a - ref[L][0]) > 0.6 and abs(g - ref[L][1]) > 0.6:
            ra, rg, p = ref[L]
            said = f"PANGAEA {p}, which gives {ra:g} / {rg:g} % for sample {L}"
        elif L not in ref and other:
            said = f"PANGAEA {labels[L]}, which gives no ice content for sample {L}"      # Kha-2-19 holds Kha-2-16's values
        else:
            continue
        out[k] = (f"ice contents {a:g} / {g:g} % (absolute / gravimetric) differ from {said}" +
                  (f"; this row's values are those of sample {other} there: permuted in the source" if other else "") +
                  "; value kept, a source error (R6 2026-10-29)")
    return out


def leachate_basis(meta, title):
    """(decision R06, 2026-10-29) AWI 'Pore-water analyses of permafrost deposits' (Schirrmeister & Siegert 2017, 881465-881506): the dataset
    comment describes a water extract of the freeze-dried sediment (soil:water 1:25), not pore water. -> basis note or None"""
    said = " ".join(meta.get("Comment", []) + meta.get("Abstract", []))
    series = re.match(r"pore-water analyses of permafrost deposits from", norm(title))   # 881500 has no Comment: the series' method
    if not re.search(r"pore[- ]?water", norm(title)) or not (series or re.search(r"water[- ]extracts?|soil ?: ?water ratio|leachate", said, re.I)):
        return None
    m_ = re.search(r"(?:soil|sediment|solid) ?: ?(?:water|liquid) ratio of (1 ?: ?\d+)", said, re.I)
    ratio = m_.group(1).replace(" ", "") if m_ else "1:25" if series else "water"
    return (f"sediment-extract value: a {ratio} water extract (leachate) of the freeze-dried "
            "sediment, not in-situ pore water (dataset comment; PI decision R06, 2026-10-29)")


# (decision of the authors, 2026-10-29, R06 extended by the coding assistant) water extracts of SEDIMENT in other tables: a title naming 'water extracts' (963953
# Barentsburg 'Hydrochemistry of water extracts and of ground ice': '20 g of the sediment were suspended in 100 ml', 1:5), or a row whose
# comment says 'sedimentary water extract' (907527 Grondalen_10 on every row, 907525 unit V). Ground-ice rows of those tables stay ice
EXTRACT_ROW = re.compile(r"\b(sedimentary|sediment|soil) water extracts?\b")


def extract_ratio(said):
    """'1:5' from 'soil:water ratio of 1:5' or 'About 20 g of the sediment were suspended in 100 ml', else None"""
    m_ = re.search(r"(?:soil|sediment|solid) ?: ?(?:water|liquid) ratio of (1 ?: ?\d+)", said, re.I)
    if m_:
        return m_.group(1).replace(" ", "")
    m_ = re.search(r"(\d+(?:\.\d+)?) ?g of (?:the )?(?:dried |dry )?(?:sediments?|samples?|soil)\b[^.]{0,40}?\b(?:suspended|mixed|shaken|"
                   r"dissolved)\b[^.]{0,20}?\bin (\d+(?:\.\d+)?) ?ml\b", said, re.I)
    if m_ and float(m_.group(1)) > 0:
        r = float(m_.group(2)) / float(m_.group(1))
        return f"1:{r:g}"
    return None


def extract_basis(meta, title):
    """-> (note for a dataset whose title names water extracts, or None; note for a row that says it is a sediment water extract)"""
    said = " ".join(meta.get("Comment", []) + meta.get("Abstract", []))
    ratio = extract_ratio(said)
    how = f"a {ratio} water extract of the sediment" if ratio else "a water extract of the sediment (extraction ratio not stated in this dataset)"
    ds = (f"sediment-extract value: {how}, not in-situ pore water (dataset text; PI decision R06, extended 2026-10-29)"
          if re.search(r"\bwater extracts?\b", norm(title)) else None)
    row = (f"sediment-extract value: the row says it is a sediment water extract; {how}, not in-situ pore water or ice (PI decision R06, "
           "extended 2026-10-29)")
    return ds, row


def build_bundle(pid, mapping, rules, canon, unmapped, skipped, registry, _r6=None):
    if _r6 is None and any(pid == later for _, later, _ in TWIN_DATASETS):
        # (R6 2026-10-29, FIXES_R6 P9) a dataset that re-publishes another: a trial build finds its twin samples; a twin the original names
        # ice (907525 Comm 2 'massive pingo ice') while this table leaves it at the title default takes the original's material (963953
        # Bbg 9: same values, pH of the ice); the final build carries the same_as assertions
        b0, _, _ = build_bundle(pid, mapping, rules, canon, Counter(), Counter(), registry, _r6={"trial": True})
        if b0 is None:
            return build_bundle(pid, mapping, rules, canon, unmapped, skipped, registry, _r6={})
        _, twin = twin_assertions(pid, b0, mapping, rules, canon)
        rows_of_sid, ov = b0.pop("_r6_rows", {}), {}
        for s in b0.get("sample", []):
            o = twin.get(s["sample_id"])
            if o and o[1] in WATERY and s["material_type_code"] not in WATERY and "(adapter rule)" in (s["note"] or "") and \
                    re.search(r"material: (default|title)", s["note"] or ""):
                for i in rows_of_sid.get(s["sample_id"], ()):
                    ov[i] = (o[1], f"material of the same sample in PANGAEA {o[2]} ({o[0]}, same values; that dataset names it in its own "
                                   "row cells) (R6 2026-10-29, pangaea_033)")
        b, n, reg = build_bundle(pid, mapping, rules, canon, unmapped, skipped, registry, _r6={"mat": ov})
        if b is not None:
            b.pop("_r6_rows", None)
            asr, _ = twin_assertions(pid, b, mapping, rules, canon)
            if asr:
                b["identity_assertion"] = asr
        return b, n, reg
    _r6 = _r6 or {}
    meta, cols, rows = read_tab(RAW / pid / "data.tab")
    repl = re.findall(r"PANGAEA\.(\d+)", " ".join(meta.get("Replaced by", [])))
    newer = [x for x in repl if (RAW / x / "data.tab").exists()]
    if newer:
        return None, newer, {}           # superseded: the replacement is harvested and is loaded instead (audit F3)
    doi = f"10.1594/PANGAEA.{pid}"
    title = dataset_title(meta)
    src = f"src:pangaea:{pid}"
    b = {"bundle_id": f"pangaea_{pid}", "description": title[:300], "shape": "pangaea_dataset",
         "curation_notes": ["built by hpc/pangaea_adapter.py; events keyed by label + 0.01 deg; "
                            "material and feature type inferred from title/device"]}
    if repl:
        b["curation_notes"].append(f"header says replaced by PANGAEA.{', '.join(repl)}, which is not harvested")
    add = lambda t, r: b.setdefault(t, []).append(r)
    cit = " ".join(meta.get("Citation", [title]))
    yr = re.search(r"\((\d{4})\)", cit)
    add("source", {"source_id": src, "source_type": "dataset", "doi": doi, "handle_or_url": f"https://doi.org/{doi}",
                   "citation": cit[:2000], "year": int(yr.group(1)) if yr else None, "language": "en",
                   "licence_code": licence_code(meta), "is_compilation": 0,
                   "retrieved_on": time.strftime("%Y-%m-%d"), "local_copy": f"harvest_databases/raw/pangaea/{pid}/data.tab"})
    events = parse_events(meta)
    roles = classify_columns(cols, column_params(cols, param_list(meta)), rows)
    for i, r in enumerate(roles):
        r["idx"] = i
    hdr = {}
    for i, c in enumerate(cols):
        hdr.setdefault(c, i)
    nth = Counter()
    for r in roles:                      # a repeated column name gets ' #2', ' #3' in its locator (and id)
        nth[r["col"]] += 1
        r["loc"] = f'column "{r["col"]}"' + (f" #{nth[r['col']]}" if nth[r["col"]] > 1 else "")
    get = lambda row, name: row[hdr[name]] if name in hdr else ""
    ev_col = next((i for i, c in enumerate(cols) if norm(split_col(c)[0]) == "event"), None)
    # audit R4 (pangaea_089), 2026-10-24: continuation rows. A row whose sample label and every depth/elevation cell are blank,
    # below a labelled row (Vasil'chuk 919524, 919522: a second and third date of the sample above, other Lab no), is that sample:
    # it takes the label, depth and elevation of the row above (noted on its occurrence). Only in tables labelled on most rows or
    # holding one labelled sample (919522: four dated fractions of 316-YuV/9), and only rows with their own lab number (a dating):
    # 927867 closes with a row of literature reference values, which is no sample.
    cont = {}
    lab0 = next((hdr[c] for c in LABEL_COLS if c in hdr), None)
    pos_idx = [r["idx"] for r in roles if r["kind"] in ("depth", "elev")]
    labno = [r["idx"] for r in roles if re.fullmatch(r"lab (?:no|label|code)\.?|laboratory code/label", norm(r["abbr"]))]
    labelled = [x[lab0].strip() for x in rows if x[lab0].strip()] if lab0 is not None else []
    if pos_idx and labno and labelled and (len(labelled) >= 0.5 * len(rows) or len(set(labelled)) == 1):
        last = None
        for k, row in enumerate(rows):
            if row[lab0].strip():
                last = k
            elif last is not None and not any(row[j].strip() for j in pos_idx) and any(row[j].strip() for j in labno) and \
                    (ev_col is None or row[ev_col].strip() in ("", rows[last][ev_col].strip())):
                for j in [lab0] + pos_idx + ([ev_col] if ev_col is not None else []):
                    row[j] = rows[last][j]
                cont[k + 1] = last + 1
    # audit R4 (pangaea_137): a table without events whose 'Profile ID' column names each profile (YMCA 922724: 75 profiles, own
    # coordinates per row) is keyed by that profile: one site and sampling feature per profile, not one for the whole dataset
    prof_col = next((r["idx"] for r in roles if norm(r["name"]) == "profile id" and
                     len({x[r["idx"]].strip() for x in rows if x[r["idx"]].strip()}) > 1), None) \
        if ev_col is None and not events else None
    ev_of = lambda row: (row[ev_col] if ev_col is not None else row[prof_col].strip() if prof_col is not None else "") or \
        (next(iter(events)) if len(events) == 1 else "")
    ctx, mat, mat_rule, title_water = dataset_context(title, roles, rows, " ".join(meta.get("Abstract", [])))
    # (R6 2026-10-29, FIXES_R6 group P) dataset facts of the round-6 fixes, each tested on the table's own values
    ctx["r6_so4"] = so4_as_sulfate(roles, rows)               # P1: 937334 'S in SO4' already sulfate
    ctx["r6_ec"] = ec_unit_check(roles, rows)                 # P10: 907525 EC 'mS/m' = mS/cm
    ctx["r7_tn"] = tn_permil_check(roles, rows)               # (R7 2026-10-29, fixcheck_033/034) 757270 TN [%] is mg/g
    ctx["r8_sizes"] = size_class_scale(roles, rows, ctx.get("cum_sizes") or ())   # (R8 2026-10-29, the authors) 883538 size classes in % x 10^4
    if "radiocarbon_age" not in ctx["age_codes"].values() and \
            any(re.match(r"(lead-210|caesium-137|cesium-137)\b", norm(r["name"])) for r in roles if r["kind"] == "var"):
        # P3: a 210Pb / 137Cs chronology (937361 'Age [a AD/CE]' COMMENT 'Calendar age of layer', and its Monte Carlo error) is a 210Pb
        # model age, not a calibrated 14C age
        for k, v in list(ctx["age_codes"].items()):
            if v in ("calibrated_age", "age_unspecified"):
                ctx["age_codes"][k] = "pb210_age"
                roles[k].setdefault("qc_note", "age of the 210Pb / 137Cs chronology of this table (activity columns, no 14C): a 210Pb model "
                                               "age, not a calibrated 14C age (R6 2026-10-29, pangaea_164)")
    ctx["r6_skip"] = pb210_twin(roles, rows, ctx["age_codes"])  # P3: 936500 'Cal age [ka BP]' = the AD column again
    leach = leachate_basis(meta, title)                      # decision R06: 881465-881506 are 1:25 water extracts of the sediment
    if leach:
        mat, mat_rule, title_water = "MAT_SED", f"title names pore water, but the values are of {leach.split(': ', 1)[1]}", False
    ext_ds, ext_row = extract_basis(meta, title)            # decision R06 extended (2026-10-29): 963953, 907527 sediment water extracts
    fcols = frozen_cols(roles, rows)                     # (source-complete review, 2026-10-27, decision A) columns that state the frozen state per row
    peat_ctx = re.search(r"\bpeat", norm(title + " " + " ".join(meta.get("Abstract", [])))) is not None
    same_name = Counter(norm(r["name"]) for r in roles)
    age_comm = next((r["idx"] for r in roles if norm(r["name"]) == "age, comment"), None)
    # Treat 863692 'Method comm' = '210Pb' / 'AMS' per row: its 210Pb ages were stored as 14C (R4, 2026-10-24). A method comment
    # only turns a 14C column into another method; it never relabels a calibrated column (812223 'AMS' / 'conventional')
    method_comm = next((r["idx"] for r in roles if norm(r["name"]) == "method comment" and ctx["age_codes"] and
                        any(age_kind(x[r["idx"]]) for x in rows)), None) if age_comm is None else None
    ice_col = next((i for i, c in enumerate(cols) if re.fullmatch(r"ice( type| descr\w*|)", norm(split_col(c)[0]))), None)
    title_ice = ice_from_text(title) if len(title_forms(title)) == 1 else None
    var_cache = {}

    def var_of(r, watery):
        k = (r["idx"], watery)
        if k not in var_cache:
            var_cache[k] = resolve_var(r, watery, mapping, rules, canon, ctx)
        return var_cache[k]

    # row material columns, in this order: type/material and layer-description columns, the 'Ice type' column,
    # the dated material of a dating table under an ice-wedge title, comment columns (R2-84, R3 P3-02)
    litho_idx = {r["idx"] for r in roles if LITHO_COLS.match(norm(r["name"]))}
    ice_type_idx = next((r["idx"] for r in roles if norm(r["name"]) == "ice type" and
                         "cryotexture" not in norm(r["hdr_comment"] or "")), None)
    dating = {"radiocarbon_age", "radiocarbon_age_error", "calibrated_age", "age_unspecified", "osl_age", "irsl_age",
              "u_th_age", "pb210_age", "dated_material", "lab_code", "f14c", "delta14c_om", "d13c_toc", None}
    dated_idx = next((r["idx"] for r in roles if norm(r["name"]) == "age, dated material"), None)
    # R5 (batches 2/18/24): in every dating table, not only under an ice-wedge title, the dated object is the sample (863692 'bulkPeat',
    # 921472 'Black peat' were stored MAT_SED from the title default)
    if dated_idx is not None and not all(var_of(r, False)[0] in dating for r in roles if r["kind"] == "var"):
        dated_idx = None
    host_abs = re.search(r"dates? of the host sediments?", norm(" ".join(meta.get("Abstract", []))))
    group1 = [r["idx"] for r in roles if ROW_MAT_COLS.match(norm(r["name"])) or r["idx"] in litho_idx]
    mat_cols = group1 + [j for j in (ice_type_idx, dated_idx) if j is not None] + \
        [r["idx"] for r in roles if ROW_COMMENT_COLS.match(norm(r["name"]))]

    def mat_hit(j, row):
        cell, name = row[j], roles[j]["name"]
        litho = lambda: (litho_material(cell) or ()) + ("litho",)      # flagged: a description that agrees with the
        if j in litho_idx:                                              # current material only stops the search
            return litho() if litho_material(cell) else None
        if j == ice_type_idx:
            return ice_type_material(cell)
        if j == dated_idx:
            return dated_material_of(cell, peat_ctx) or (("MAT_SED", f"dated material {cell.strip()[:80]!r}; abstract: the dates "
                                                "are of the host sediments", "") if host_abs and cell.strip() else None)
        hit = row_material(cell, name)
        if hit is None and not ROW_COMMENT_COLS.match(norm(name)) and litho_material(cell):
            hit = litho()
        return hit
    # ice named in a parameter COMMENT of a water-isotope / ion column, or in the dataset comment (R3, P3-02)
    ice_param = {r["idx"]: r["pcomment"] for r in roles if r["kind"] == "var" and r["pcomment"] and
                 ice_from_text(r["pcomment"]) and re.search(r"\bice\b|wedge|veinlet", norm(r["pcomment"])) and
                 var_of(r, True)[0] in WATER_ISO | IONS}
    m_ = re.search(r"isotop\w* composition (?:\([^)]*\) )?of (?:the )?(?:(?:modern|recent|syngenetic|holocene|late "
                   r"pleistocene) )*(ice[- ]wedges?|ice veinlets?)", norm(" ".join(meta.get("Comment", []))))
    ice_comment = m_.group(0) if m_ else None
    split_col_ = next((r["idx"] for r in roles if norm(r["name"]) == "soil degradation stage"), None)

    # depth columns: per role the best one ('Depth sed' first); 'Depth ref' kept apart
    depth = {}
    for r in roles:
        if r["kind"] == "depth" and (r["role"] not in depth or r["prio"] < depth[r["role"]]["prio"]):
            depth[r["role"]] = r
    dref = next((r for r in roles if r["kind"] == "depth_ref" and re.search(r"sea level|b\.?s\.?l", norm(r["comment"]))), None)
    # (R6 2026-10-29, FIXES_R6 P5, 757270) top / bottom columns printed as whole metres ('0', '1') beside a 'Depth sed' with decimals, the
    # interval empty (top = bottom) on most rows: the rounding hides the sample depth, so 'Depth sed' is the sample's depth
    depth_note = None
    if {"top", "bottom", "value"} <= set(depth):
        tb = [(x[depth["top"]["idx"]].strip(), x[depth["bottom"]["idx"]].strip(), x[depth["value"]["idx"]].strip()) for x in rows]
        tb = [t for t in tb if fnum(t[0]) is not None and fnum(t[1]) is not None and fnum(t[2]) is not None]
        if len(tb) >= 3 and all(re.fullmatch(r"-?\d+", a) and re.fullmatch(r"-?\d+", b_) for a, b_, _ in tb) and \
                sum("." in v for _, _, v in tb) >= 0.5 * len(tb) and sum(fnum(a) == fnum(b_) for a, b_, _ in tb) >= 0.5 * len(tb):
            depth_note = (f"columns {depth['top']['col']!r} / {depth['bottom']['col']!r} are printed as whole metres (top = bottom on "
                          f"{sum(fnum(a) == fnum(b_) for a, b_, _ in tb)} of {len(tb)} rows): the depth is {depth['value']['col']!r} "
                          "(R6 2026-10-29, FIXES_R6 P5)")
            for k_ in ("top", "bottom"):
                depth.pop(k_)

    # facts that need the whole table: per-event constancy of label, core, elevation columns
    by_event = defaultdict(list)
    for row in rows:
        by_event[ev_of(row)].append(row)

    zero_depth = {"on": False}
    # depths printed in 'm' that are cm: on every event the deepest depth is >= 10 x the core RECOVERY, and on most
    # it equals 100 x RECOVERY (983965: 142 'm' for a 1.42 m core; R3, P3-05)
    unit_fix = {}

    def rec_m(e):
        m_ = re.match(r"([\d.]+)\s*(m|cm)\b", str(e.get("RECOVERY", "")).strip())
        return float(m_.group(1)) * (0.01 if m_.group(2) == "cm" else 1) if m_ else None
    if depth and all(pos_unit(r["unit"]) == "m" for r in depth.values()):
        deep = defaultdict(float)
        for row in rows:
            for r in depth.values():
                if fnum(row[r["idx"]]) is not None:
                    deep[ev_of(row)] = max(deep[ev_of(row)], fnum(row[r["idx"]]))
        test = [(deep[k], rec_m(e)) for k, e in events.items() if rec_m(e) and k in deep]
        if len(test) >= 2 and all(d >= 10 * rc for d, rc in test) and \
                sum(abs(d - 100 * rc) <= 0.02 * 100 * rc + 0.5 for d, rc in test) >= 0.5 * len(test):
            unit_fix["note"] = (f"depth columns headed 'm' are cm: the deepest depth per core equals 100 x the event "
                                f"RECOVERY ({'; '.join(f'{d:g} vs {rc:g} m' for d, rc in test)}) (adapter rule, R3 P3-05)")
            for r in depth.values():
                r["unit"] = "cm"
    alt_depth = sorted((r for r in roles if r["kind"] == "depth" and r not in depth.values()), key=lambda r: r["prio"])

    def num_depth(row):
        """chosen depth cells (strings as given, numbers only) and the key in metres. A row whose preferred depth
        columns are empty takes the next ones that hold a number (962276: 'Depth ice/snow' rows beside 'Depth sed'
        rows; R3, P3-08). Units of the cells used: '_tu' (top/bottom), '_vu' (point)"""
        if zero_depth["on"]:             # a 0 m placeholder on every row is no depth (611394, R2-94)
            return {"top": "", "bottom": "", "value": "", "_tu": None, "_vu": None}, None
        use = dict(depth)
        if not any(fnum(row[r["idx"]]) is not None for r in depth.values()):
            for r in alt_depth:
                if r["role"] not in use or fnum(row[use[r["role"]]["idx"]]) is None:
                    if fnum(row[r["idx"]]) is not None:
                        use[r["role"]] = r
        cells = {k: (row[use[k]["idx"]].strip() if k in use else "") for k in ("top", "bottom", "value")}
        cells = {k: (v if fnum(v) is not None else "") for k, v in cells.items()}
        cells["_tu"] = (use.get("top") or use.get("bottom") or {}).get("unit")
        cells["_vu"] = (use.get("value") or {}).get("unit")
        if cells["top"] or cells["bottom"]:
            return cells, (to_m(cells["top"], cells["_tu"]), to_m(cells["bottom"], cells["_tu"]))
        if cells["value"]:
            return cells, (to_m(cells["value"], cells["_vu"]),)
        return cells, None

    def varies(idx):
        for evrows in by_event.values():
            vals = {r_[idx].strip() for r_ in evrows if r_[idx].strip()}
            if len(vals) > 1:
                return True
        return False

    def constant_label(idx):
        """one label for several depths within an event (968951: 'Batagay_IW-5' on 53 samples)"""
        for evrows in by_event.values():
            labs = {r_[idx].strip() for r_ in evrows if r_[idx].strip()}
            dks = {num_depth(r_)[1] for r_ in evrows if num_depth(r_)[1]}
            if len(labs) == 1 and len(dks) > 1:
                return True
        return False

    def per_row(idx):
        """a non-empty value on every row, never repeated within an event"""
        return all(len({x[idx].strip() for x in ev}) == len(ev) and all(x[idx].strip() for x in ev)
                   for ev in by_event.values())

    lab_cands = [hdr[c] for c in LABEL_COLS if c in hdr and any(r_[hdr[c]].strip() for r_ in rows)]
    # a bare 'ID' (Identification) column names the sample when it differs on every row (984509, 969002).
    # 'Sample ID (GFZ ID)' / 'Sample label (AMS ID No.)' with a header comment are lab numbers: not used (923293)
    lab_cands += [r["idx"] for r in roles if r["col"] == "ID" and norm(r["name"]) == "identification" and per_row(r["idx"])]

    def tells_apart(idx):
        """two rows of one event at one depth with different values in this column"""
        for evrows in by_event.values():
            seen = {}
            for r_ in evrows:
                dk_, v = num_depth(r_)[1], r_[idx].strip()
                if dk_ and v and seen.setdefault(dk_, v) != v:
                    return True
        return False
    # audit R4 (pangaea_244), 2026-10-24: a sample label column with a header comment that does not name a lab number ('Sample ID
    # (Sii_[No]_[site]_[depth])', 947819) is used when it tells apart rows of one event and depth (field replicates Sii_2/3/7/10
    # were merged into one sample); lab numbers ('Sample ID (GFZ ID)', 'Sample label (AMS ID No.)') stay unused
    lab_cands += [i for i, c in enumerate(cols) if split_col(c)[0] in LABEL_COLS and split_col(c)[2] and c not in LABEL_COLS and
                  not re.search(r"\blab\b|\bams\b|gfz|accession|\bid no\b", norm(split_col(c)[2])) and tells_apart(i)]
    # depth 0 on every row of a profile/core/permafrost table whose rows are labelled samples is a placeholder
    # (611390-611400 MAK subprofiles, 3.6 m recovery; 758208 OSL profile); surface samples keep their real 0 (R2-94)
    dvals = [row[depth[k]["idx"]].strip() for row in rows for k in depth if fnum(row[depth[k]["idx"]]) is not None]
    recovery = [fnum(str(e.get("RECOVERY", "")).split(" ")[0]) for e in events.values()]
    if len(rows) >= 2 and len(dvals) >= len(rows) and all(fnum(v) == 0 for v in dvals) and \
            any(per_row(i) for i in lab_cands) and not re.search(r"surface|topsoil|moss|litter", title.lower()) and \
            (any(x and x >= 0.1 for x in recovery) or re.search(r"permafrost samples?|dating|profile|core", title.lower())):
        zero_depth["on"] = True
    lab_order = [i for i in lab_cands if not constant_label(i)] + [i for i in lab_cands if constant_label(i)]
    # an 'ID' whose comment names the core id ('Auth-Site-CoreID') before a bare 'Core' column: Treat 863692 'Core' is '2014' for
    # both HOL-JLB-02 and HOL-JLB-08 of one event, whose dates at 1.255 m were merged (R5, S4)
    core_col = next((r["idx"] for r in sorted(roles, key=lambda r: norm(r["abbr"]) != "id") if (norm(r["abbr"]) == "core" or
                     (norm(r["abbr"]) == "id" and "core" in norm(r["comment"]))) and varies(r["idx"])), None)
    # 'Site' names a sample only when it is unique per row within each event (812222 'palsa 1', 'fen 2')
    site_col = hdr.get("Site") if "Site" in hdr and varies(hdr["Site"]) and all(
        len([x for x in ev if x[hdr["Site"]].strip()]) == len({x[hdr["Site"]].strip() for x in ev if x[hdr["Site"]].strip()})
        for ev in by_event.values()) else None
    by_feature = defaultdict(list)       # event + core: an elevation constant within it is the feature's, not a sample's
    for row in rows:
        by_feature[(ev_of(row), row[core_col].strip() if core_col is not None else "")].append(row)
    elev_cols = [r for r in roles if r["kind"] == "elev"]
    elev_cols = [r for r in elev_cols if norm(r["name"]).startswith("height above sea level") or any(
        len({x[r["idx"]].strip() for x in fr if x[r["idx"]].strip()}) > 1 for fr in by_feature.values())]
    event_elev = next((r for r in roles if r["kind"] in ("event_elev", "elev") and r not in elev_cols), None)
    height_cols = [r for r in roles if r["kind"] == "height"]
    time_col = next((r for r in roles if r["kind"] == "time"), None)

    site_cache, ev_cache, n_meas, seen_samples, methods_seen = set(), {}, 0, set(), set()
    comm_cols = [r["idx"] for r in roles if ROW_COMMENT_COLS.match(norm(r["name"])) or norm(r["name"]) == "comment of event"]

    # (source-complete review, 2026-10-27, P1-P4) event headers, the events and positions each core id is printed with, and header points shared by many events
    ev_hdr = {k: (fnum(v.get("LATITUDE")), fnum(v.get("LONGITUDE")), fnum(str(v.get("ELEVATION", "")).split(" ")[0]))
              for k, v in events.items() if fnum(v.get("LATITUDE")) is not None and fnum(v.get("LONGITUDE")) is not None}
    core_seen = defaultdict(set)
    if core_col is not None:
        for x in rows:
            if x[core_col].strip():
                core_seen[x[core_col].strip()].add((ev_of(x), fnum(get(x, "Latitude")), fnum(get(x, "Longitude"))))
    site_seen = defaultdict(set)
    if "Site" in hdr:
        for x in rows:
            site_seen[ev_of(x)].add(norm(x[hdr["Site"]]))
    # 615810: 35 of 36 events (ice-wedge cores along the 2 km Mamontovy Khayata cliff, waters over the peninsula) print one 6-decimal
    # point: a site reference point, not each event's position. Ten or more events on one point (0.001 deg) get a site-level radius
    pt_n = Counter((round(v[0], 3), round(v[1], 3)) for v in ev_hdr.values())
    shared_pt = {p: n for p, n in pt_n.items() if n >= 10}
    SHARED_PT_M = 2000.0
    ev_npos = Counter()
    for k_, pts in {k: {(round(fnum(get(x, "Latitude")), 3), round(fnum(get(x, "Longitude")), 3)) for x in v
                        if fnum(get(x, "Latitude")) is not None and fnum(get(x, "Longitude")) is not None}
                    for k, v in by_event.items()}.items():
        ev_npos[k_] = len(pts)
    row_fix = {}

    def event_ids(label, row):
        e = events.get(label) or (next(iter(events.values())) if len(events) == 1 else {"label": label or pid, "full": label})
        lat = fnum(get(row, "Latitude")) if get(row, "Latitude") else fnum(e.get("LATITUDE"))
        lon = fnum(get(row, "Longitude")) if get(row, "Longitude") else fnum(e.get("LONGITUDE"))
        if lat is None or lon is None:
            return None
        core = row[core_col].strip() if core_col is not None else ""
        lat_s, lon_s = get(row, "Latitude") or e.get("LATITUDE", ""), get(row, "Longitude") or e.get("LONGITUDE", "")
        hl, ho = fnum(e.get("LATITUDE")), fnum(e.get("LONGITUDE"))
        fix, far = "", 0.0
        station = is_station_event(e)
        if station:
            # (R6 2026-10-29, per_source_709) 904084 / 904104 event 'Batagay (RHM_ID24263)' (COMMENT 'station: Batagay') is the Roshydromet
            # weather station at 67.65 N 134.68 E, ~9 km from the megaslump where the ice wedges were sampled: the study site's point is used
            site_pt = STATION_SITES.get(e.get("full") or "")
            st_note = (f"; event {e.get('full')!r} is a weather station ({e.get('LATITUDE')} {e.get('LONGITUDE')}; COMMENT "
                       f"{(e.get('COMMENT') or '')[:80]!r}), not the sampling point: " +
                       (f"position of {site_pt[3]}, radius {site_pt[2]:g} m" if site_pt else
                        f"no study site known, station point kept with a {STATION_RADIUS_M:g} m radius") + " (R6 2026-10-29)")
            if site_pt:
                lat, lon = site_pt[0], site_pt[1]           # coords_as_given keep the station point the source prints
                hl, ho = lat, lon
        if get(row, "Latitude") and get(row, "Longitude") and hl is not None and ho is not None and not station and \
                not same_point(lat, lon, hl, ho, lat_s, lon_s):
            # (source-complete review, 2026-10-27, P3/P2) data-row coordinates that are not the event header's. When they are another event's header point:
            # - the row's core id is also printed at its own event's header point (Treat 863692 Kukjuk VAR-KUK-B/G rows #1285-1286 carry
            #   the Thelon-Kazan point, 1197 km off), or its Site cell is none of that other event's (NOVO-USP 'Novo-Upsenka' rows carry
            #   Burgistoye's point, 190 km): the coordinates were copied, the event's own header point is used;
            # - the row's core id is printed under the other event (863692 La_Grande_Riviere-LG3 rows #102/103 are cores BEA-LG1-1 /
            #   BEA-LG2-1 at the LG1 / LG2 points), or the table has no core / site column and the row's elevation is also the other
            #   event's (936570: the Event column is shuffled against coordinates and elevation in 226 rows): the Event cell is wrong;
            # - otherwise the two positions disagree: the row point is kept and the radius widened to reach the header (below).
            other = [k for k, v in ev_hdr.items() if k != e["label"] and same_point(lat, lon, v[0], v[1], lat_s, lon_s)]
            if len(other) == 1:
                o = other[0]
                own_core = bool(core) and any(k == e["label"] and same_point(a, b, hl, ho) for k, a, b in core_seen[core])
                o_core = bool(core) and any(k == o for k, _, _ in core_seen[core])
                site = norm(get(row, "Site")) if "Site" in hdr else ""
                re_elev = elev_cols[0] if elev_cols else None
                r_elev = fnum(row[re_elev["idx"]]) if re_elev is not None else None
                if own_core or (not o_core and site and site not in site_seen.get(o, ())):
                    fix = (f"; data row coordinates {lat_s} {lon_s} are those of event {o!r} (copied in the source: "
                           f"{'core ' + repr(core) + ' is printed at this event' if own_core else 'Site ' + repr(get(row, 'Site'))}); "
                           f"the event header {e.get('LATITUDE')} {e.get('LONGITUDE')} is used (SC 2026-10-27)")
                    lat, lon, lat_s, lon_s = hl, ho, e.get("LATITUDE", ""), e.get("LONGITUDE", "")
                elif o_core or (core_col is None and "Site" not in hdr and r_elev is not None and ev_hdr[o][2] is not None and
                                abs(r_elev - ev_hdr[o][2]) <= 0.5):
                    fix = (f"; filed under event {e['label']!r} in the source, but its coordinates {lat_s} {lon_s}" +
                           (f" and core {core!r} are" if o_core else f" and elevation {r_elev:g} m are") +
                           f" those of event {o!r}: the Event cell is wrong, the row joins {o!r} (SC 2026-10-27)")
                    e = events[o]
                    hl, ho = ev_hdr[o][0], ev_hdr[o][1]
            if not fix:
                far = parse.haversine_m(lat, lon, hl, ho)
        # Bbg_2 (963953 rows 78.0950 14.2410, header and 963940 rows 78.09504 14.24096): a row point within 0.001 deg of its header
        # takes the header's 0.01 deg key, so that a .xx5 boundary does not split one event into two features (source-complete review, 2026-10-27, P5)
        klat, klon = (hl, ho) if hl is not None and ho is not None and abs(lat - hl) <= 0.001 and abs(lon - ho) <= 0.001 else (lat, lon)
        key = (e["label"], round(klat, 2), round(klon, 2))
        if fix:
            row_fix[id(row)] = fix.lstrip("; ")         # said on the row's occurrence, not on the feature it joins
        if key + (core,) in ev_cache:
            return ev_cache[key + (core,)]
        site_id = ids.stable("site", "pangaea_event", *key)
        sf_id = ids.stable("sf", "pangaea_event", *key, "core", core) if core else ids.stable("sf", "pangaea_event", *key)
        unc = max(coord_uncertainty_m(str(lat_s), str(lon_s), lat), 10.0)
        acc = "rounded_coordinates" if unc > 100 else "precise_method_unstated"
        said, ubasis, unote = " ".join([e.get("COMMENT") or ""] + [row[j] for j in comm_cols]), "inferred_from_decimal_precision", ""
        if far > max(3 * unc, 200.0) and ev_npos.get(e["label"], 0) == 1:
            # (source-complete review, 2026-10-27, P1/P2) event header and data rows disagree (Fuchs 968906 LD98-D08 1.0 km, Jaspers 987813 20 events 0.2-10 km
            # with permuted header / row points): the row point is kept, the radius reaches the header point. Only for an event whose
            # rows all print one point: rows at several points (831765 LenaDelta2009, 884689 Yukon_Coastal_Soils, 913580) are per-sample
            # positions under a campaign-level header, which is not the event's position
            unc, acc, ubasis = round(far + unc, 0), "rounded_coordinates", "inferred_from_conflicting_sources"
            unote += (f"; the event header gives {e.get('LATITUDE')} {e.get('LONGITUDE')}, {far / 1000:.2f} km from the data rows: row point "
                      f"kept, radius widened to {unc:g} m (SC 2026-10-27)")
        n_sh = shared_pt.get((round(lat, 3), round(lon, 3)))
        if n_sh and unc < SHARED_PT_M:
            unc, acc = SHARED_PT_M, "rounded_coordinates"
            unote += (f"; {n_sh} events of this dataset print this one point: a site reference point, not the position of each event, "
                      f"radius {SHARED_PT_M:g} m (SC 2026-10-27)")
        m_area = AREA_POINT.search(said) or APPROX_POINT.search(said)
        if m_area:
            # 968906 Mackenzie_12-84-3 'Coordinates only give center point of Mackenzie delta' was stored with 10 m (R5, batches 4/28):
            # the centre of an area -> 50 km, an approximate position (919986) -> 1 km, as the source states it
            area = AREA_POINT.search(said) is not None
            unc, acc = max(unc, 50_000.0 if area else 1_000.0), "place_name_only" if area else "rounded_coordinates"
            ubasis, unote = "stated_by_source", unote + f"; radius {unc:g} m: the source says {m_area.group(0)!r} (adapter rule R5)"
        if station:
            site_pt = STATION_SITES.get(e.get("full") or "")
            unc = max(unc, site_pt[2] if site_pt else STATION_RADIUS_M)
            acc = "rounded_coordinates" if site_pt else "place_name_only"
            ubasis, unote = "inferred_from_conflicting_sources", unote + st_note
        if site_id not in site_cache:
            site_cache.add(site_id)
            add("site", {"site_id": site_id, "name": e.get("full") or e["label"], "lat": lat, "lon": lon,
                         "location_accuracy_code": acc, "location_uncertainty_m": unc,
                         "uncertainty_basis": ubasis, "coords_as_given": f"{lat_s} {lon_s}",
                         "crs_as_given": "WGS84 (PANGAEA)", "known_only_from_literature": 0})
        elev = fnum(str(e.get("ELEVATION", "")).split(" ")[0])
        if elev is None and event_elev is not None:   # the event elevation given as a column, not in the header
            elev = to_m(row[event_elev["idx"]], event_elev["unit"])
        add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type(title, e.get("METHOD/DEVICE")),
                                 "label_as_given": f"{e['label']} / {core}" if core else e["label"], "lat": lat, "lon": lon,
                                 "location_accuracy_code": acc,
                                 "location_uncertainty_m": unc, "uncertainty_basis": ubasis,
                                 "coords_as_given": f"{lat_s} {lon_s}",
                                 "surface_elevation_m": elev,
                                 "date_start": (e.get("DATE/TIME") or "")[:10] or None, "device_as_given": e.get("METHOD/DEVICE"),
                                 "note": f"event as given: {e.get('full')}; campaign {e.get('CAMPAIGN')}" +
                                         (f"; core {core!r} (column {cols[core_col]!r})" if core else "") + unote})
        ev_cache[key + (core,)] = (site_id, sf_id, e["label"])
        return ev_cache[key + (core,)]

    def compatible(d1, d2):
        """two depth keys (m) can be one sample: equal within 5 mm, or a point inside an interval"""
        if d1 is None or d2 is None:
            return True
        iv = lambda d: (d[0], d[1]) if len(d) == 2 else (d[0], d[0])
        (t1, b1), (t2, b2) = iv(d1), iv(d2)
        if None in (t1, b1, t2, b2):
            return d1 == d2
        if len(d1) == 2 and len(d2) == 2:
            return abs(t1 - t2) <= 0.005 and abs(b1 - b2) <= 0.005
        return t1 - 0.005 <= t2 and b2 <= b1 + 0.005 or t2 - 0.005 <= t1 and b1 <= b2 + 0.005

    local_reg, parent_links = {}, {}

    def sample_for(sf_id, slabel, dk, mcls=None):
        """same label + compatible depth = one sample (also across datasets); a label at an incompatible depth is
        another sample. The first sample of a label keeps the id it always had.
        authors' decision 2c (2026-10-24): a water-class record (ice, meltwater, pore water) and a solid one (sediment, peat) of one label
        are never one sample (Kular 926031 ice lens 43 / 926036 deposit 43; 919173 segregated ice / 919169 peat 363-YuV/186; AWI
        sediment + ground-ice hydrochemistry 880929-51 / 883615). The water record gets its own id (tagged with its class when the
        label is taken) and becomes the child of the solid sample at a compatible depth: parent_links child -> parent, written
        after the load (apply_parent_links), whichever of the two datasets loads first. Registry entries: [sid, depth key, class]."""
        key = (sf_id, slabel)
        entries = local_reg.get(key) or [list(e) for e in registry.get(key, [])]
        cls = lambda e: e[2] if len(e) > 2 else None
        same = [e for e in entries if not mcls or not cls(e) or cls(e) == mcls]
        other = [e for e in entries if mcls and cls(e) and cls(e) != mcls]
        tag = ("material", mcls) if other else ()          # the label is taken by the other class
        if dk is None:
            sid = same[0][0] if len(same) == 1 else ids.stable("smp", sf_id, "label", slabel, *tag)
        else:
            hit = sorted((e for e in same if compatible(e[1], dk)), key=lambda e: e[1] != dk)
            if hit:
                sid = hit[0][0]
                if hit[0][1] is None:
                    hit[0][1] = dk            # the sample now has a depth: other depths are other samples
                if mcls and not cls(hit[0]):
                    hit[0][2:] = [mcls]       # the sample now has a material class
            else:
                sid = ids.stable("smp", sf_id, "label", slabel, *tag) if not same else \
                    ids.stable("smp", sf_id, "label", slabel, *tag, "depth", *dk)
        if not any(e[0] == sid for e in entries):
            entries.append([sid, dk, mcls])
        partners = sorted((e for e in other if compatible(e[1], dk)), key=lambda e: e[1] != dk)
        if mcls == "water" and partners:
            parent_links.setdefault(sid, partners[0][0])
        elif mcls == "solid":
            for e in partners:
                parent_links.setdefault(e[0], sid)
        local_reg[key] = entries
        return sid

    def depth_sample(sf_id, base, mcls):
        """(source-complete review, 2026-10-27, P3 823392) authors' decision 2c for unlabelled, depth-keyed samples: the ground-ice hydrochemistry rows of ICDP5011-3
        (823392) took the depth ids of the sediment samples of 823388 / 823389 and became those sediment samples (156 samples, ~1275 ice
        values on MAT_SED). A depth id already taken by a record of the other material class (this or an earlier loaded dataset) gets a
        material-tagged id, and the water record becomes the child of the solid one. Registry entries: [depth id, sample id, class]."""
        key = (sf_id, "\x00depth")
        entries = local_reg.get(key) or [list(e) for e in registry.get(key, [])]
        here = [e for e in entries if e[0] == base]
        same = next((e for e in here if not mcls or not e[2] or e[2] == mcls), None)
        other = next((e for e in here if mcls and e[2] and e[2] != mcls), None)
        if same is not None:
            sid = same[1]
            if mcls and not same[2]:
                same[2] = mcls
        else:
            sid = ids.stable("smp", base, "material", mcls) if other is not None else base
            entries.append([base, sid, mcls])
        if other is not None and mcls == "water":
            parent_links.setdefault(sid, other[1])
        elif other is not None and mcls == "solid":
            parent_links.setdefault(other[1], sid)
        local_reg[key] = entries
        return sid

    # R5 (batches 18/27/28, S4 merged rows): rows of one event, core, label and depth that another column tells apart are different
    # samples: 979905 Palsa 2 / Palsa 8 at one depth ('Sample comment'), 873764 five moss species with Sample ID '2' ('Species'),
    # 927867 'Ice wedge 7' with four lab samples ('Lab label'), 880718 'Transect'/'Distance', 838952 'Horizon', 943843 'Date/Time'.
    # Not used: positions, coordinates, references, method comments and, in dating tables, the lab number and the dated material
    # (several dates of one sample: 919524, 863692, 921472); time-step (incubation) tables keep their own rule
    def key_of(row):
        lab_ = next((j for j in lab_order if row[j].strip()), None)
        return (ev_of(row), row[core_col].strip() if core_col is not None else "", row[lab_].strip() if lab_ is not None else None,
                num_depth(row)[1])
    dating_table = bool(ctx["age_codes"])
    no_split = {"event label", "latitude", "longitude", "location", "area/locality", "region", "country", "state", "reference/source",
                "reference", "author(s)", "data source", "persistent identifier", "campaign", "age, comment", "method comment",
                "profile id", "sample thickness", "layer thickness", "comment of event", "position", "reference/source, language",
                "uncertainty class", "type of study", "code"}
    # (R6 2026-10-29, FIXES_R6 P6, 924079) a 'Location' column that tells apart rows of one event, label and depth names two profiles
    # (Kolhaugen trough / Kolhaugen center KH 0.30-0.60 m were one sample): it splits them, except in a compilation (Reference column),
    # where it can be the same place spelt by two studies
    if not any(norm(r["name"]) in ("reference/source", "reference") for r in roles):
        no_split = no_split - {"location"}
    split_cols, split_rows, obj_rows = [], set(), {}      # obj_rows: rows a dated-object column splits (source-complete review, 2026-10-27)
    if time_col is None:
        groups = defaultdict(list)
        for k, row in enumerate(rows):
            kk = key_of(row)
            if kk[2] is not None or kk[3] is not None:
                groups[kk].append(k)
        # continuation rows are, by the R4 rule, more datings of the sample above (919522: four dated fractions of 316-YuV/9)
        groups = [g for g in groups.values() if len(g) > 1 and not any(k + 1 in cont for k in g)]
        for r in roles:
            j, n_ = r["idx"], norm(r["name"])
            if j in lab_order or j in (ev_col, core_col, split_col_) or n_ in no_split or r["kind"] in ("depth", "depth_ref", "elev", "event_elev",
                                                                                          "height", "time"):
                continue
            if dating_table and (n_ in ("age, dated material", "sample, optional label/labor no", "laboratory code/label") or
                                 j in ctx["age_codes"]):
                continue
            if r["kind"] == "var":
                cells_ = [x[j].strip() for x in rows if x[j].strip()]
                numeric = sum(fnum(v) is not None for v in cells_) > 0.8 * len(cells_)
                if var_of(r, False)[0] not in (None, "lab_code") or var_of(r, True)[0] not in (None, "lab_code") or                         (numeric and not re.search(r"distance|replicate|repl|number|subsample|plot|transect", n_ + " " + norm(r["abbr"]))):
                    continue
            hit = [g for g in groups if len({rows[k][j].strip() for k in g if rows[k][j].strip()}) > 1]
            if re.match(r"date|season|month", n_) and any(len({rows[k][j].strip() for k in g}) > 10 for g in hit):
                continue     # one label measured on many dates (905911 headspace of an incubation, daily): a series, not samples
            if hit:
                split_cols.append(j)
                split_rows.update(k for g in hit for k in g)
        # (source-complete review, 2026-10-27, P3 863692) in a dating table without sample labels the dated object is the only identity: rows of one core and
        # depth (after the splits above) whose dated material is of another material class ('bulkPeat' MAT_ORG and 'Amblystegiaceae stems'
        # MAT_REMAINS at HOL-JLB-01 2.855 m) or whose dating method differs ('14C' and '210Pb' at MYS-TFB-P26 0.20 m) are different dated
        # samples (28 samples / 59 rows were merged, their age-error pairs lost). Two dates of one material at one depth stay one sample;
        # labelled tables keep the R5 reading (several dates of one named sample: 919524, 921472)
        if dating_table and not lab_order:
            for r in roles:
                j, n_ = r["idx"], norm(r["name"])
                if n_ not in ("age, dated material", "method comment") or (n_ == "method comment" and j != method_comm):
                    continue
                val = (lambda v: (dated_material_of(v, peat_ctx) or [None])[0]) if n_ == "age, dated material" else age_kind
                g2 = defaultdict(list)
                for k, row in enumerate(rows):
                    kk = key_of(row)
                    if (kk[2] is not None or kk[3] is not None) and k + 1 not in cont:
                        g2[kk + tuple(row[c].strip() for c in split_cols if k in split_rows)].append(k)
                hit = [g for g in g2.values() if len({val(rows[k][j]) for k in g if rows[k][j].strip()} - {None}) > 1]
                if hit:
                    split_cols.append(j)
                    obj_rows[j] = {k for g in hit for k in g}

    # authors' decision I (2026-10-27): the organic-carbon cut (ORG_OC_PCT, 17 % since 2026-11-04) works both ways. The row's own organic carbon: TOC, LOI-based C (C-PEAT), a
    # predicted C (880718); else LOI x OM_TO_OC. Total carbon bounds it from above (TC >= TOC: Treat 863695 has only TC). Replaces the R5 rule
    # (LOI < 20 % or TOC < 10 % on title-peat rows)
    oc_cols = []
    for r in roles:
        if r["kind"] != "var" or unit_dim(r["unit"]) != "percent":
            continue
        n_ = norm(r["name"])
        if n_ == "carbon, organic, total":
            oc_cols.append((r["idx"], "oc"))
        elif r["idx"] in ctx["c_from_loi"] or \
                (n_ == "carbon" and re.search(r"predict", norm(r["pcomment"] or "")) and r["idx"] not in ctx["plain_cn"]):
            oc_cols.append((r["idx"], "oc_est"))          # (R05) an estimate: never moves a sample out of MAT_ORG
        elif n_ == "loss on ignition":
            oc_cols.append((r["idx"], "loi"))
        elif n_ == "carbon, total" or ctx["plain_cn"].get(r["idx"]) == "total_carbon":
            oc_cols.append((r["idx"], "tc"))

    def row_oc(row):
        """-> (organic C %, (upper bound %, column, measured) or None) of the row; zeros are no data (LOI 0.00 on peat, Treat 863695).
        (decision R05, 2026-10-29) the upper bound that may move a sample out of MAT_ORG is a measured TOC or TC only; the organic C that may move
        a default sediment into MAT_ORG is still TOC, an LOI-based or predicted C, or LOI x OM_TO_OC (authors' decision I)"""
        got = {}
        for j, k in oc_cols:
            refc = ctx["ref_of"].get(j)
            if refc is not None and row[refc].strip() and norm(row[refc]) != "field sample":
                continue                 # a value borrowed from another unit or the literature (987813) says nothing of this sample
            v = fnum(row[j])
            if v is not None and v > 0 and k not in got:
                got[k] = (v * OM_TO_OC if k == "loi" else v, cols[j])
        oc = got.get("oc") or got.get("oc_est") or got.get("loi")
        meas = got.get("oc") or got.get("tc")
        up = (meas[0], meas[1], True) if meas else None
        if up is None and "loi" in got and got["loi"][0] / OM_TO_OC < LOI_MINERAL_PCT:
            # (decision of the authors, 2026-10-29, refining R05; cut of 2026-11-04) an LOI below the organic-matter equivalent of the cut, with no measured
            # carbon: mineral (927975 Nuikluk base, LOI 3.1-15.7 %)
            up = (got["loi"][0] / OM_TO_OC, got["loi"][1], "loi")
        return (oc[0] if oc else None), up

    # (source-complete review, 2026-10-27, P1 919469) a label ending in '*' beside the same label without it (SOB14-IW4-8-10* / 8-10, lab AWI1328.1.2 / .1.1):
    # a second date of that sample, not a new sample; its repeated cells (the isotope values of 8-10) are not stored again
    lab_at = {}
    for x in rows:
        j_ = next((j for j in lab_order if x[j].strip()), None)
        if j_ is not None:
            lab_at.setdefault((ev_of(x), x[j_].strip()), x)
    star_of = {}
    for k, x in enumerate(rows, start=1):
        j_ = next((j for j in lab_order if x[j].strip()), None)
        if j_ is not None and x[j_].strip().endswith("*") and (ev_of(x), x[j_].strip().rstrip("*").strip()) in lab_at:
            star_of[k] = lab_at[(ev_of(x), x[j_].strip().rstrip("*").strip())]

    # (source-complete review, 2026-10-27, P3 936570) a compilation (a 'Reference' column naming several studies) whose rows of one event, depth and stage
    # come from two publications with the same values (Wang et al. 2010 rows #118-120 = Wang et al. 2009 rows #546-548, SOC 25.8436 /
    # 25.75; Wang et al. 2007 English #72 = Chinese #338): the later row is the same data published twice, its values are not stored again.
    # Rows of ONE study at one key with other values (Li et al. 2015 plots / replicates) are different samples. Only numeric cells shared
    # by both rows are compared (within 2 %)
    dup_of, rep_sfx = {}, {}
    refcol = next((r["idx"] for r in roles if norm(r["name"]) == "reference/source" and not re.search(r"source for", norm(r["pcomment"] or ""))), None)
    if refcol is not None and time_col is None and len({x[refcol].strip() for x in rows if x[refcol].strip()}) > 1:
        grp = defaultdict(list)
        for k, x in enumerate(rows, start=1):
            kk = key_of(x)
            if kk[2] is not None or kk[3] is not None:      # rows the split columns tell apart are not compared
                grp[kk + ((x[split_col_].strip(),) if split_col_ is not None else ()) +
                    tuple(x[c].strip() for c in split_cols if (k - 1 in obj_rows[c] if c in obj_rows else k - 1 in split_rows))].append(k)
        numc = [r["idx"] for r in roles if r["kind"] == "var"]
        for ks in grp.values():
            if len(ks) < 2:
                continue
            for n_, b_ in enumerate(ks):
                xb = rows[b_ - 1]
                for a_ in ks[:n_]:
                    xa = rows[a_ - 1]
                    if a_ in dup_of:
                        continue
                    sh = [(fnum(xa[j]), fnum(xb[j])) for j in numc if fnum(xa[j]) is not None and fnum(xb[j]) is not None]
                    if (len(sh) >= 2 and all(abs(p - q) <= 0.02 * max(abs(p), abs(q), 1e-9) for p, q in sh)) or                             (len(sh) == 1 and sh[0][0] == sh[0][1]):
                        dup_of[b_] = a_
                        break
            same_ref = defaultdict(list)
            for k in ks:
                if k not in dup_of:
                    same_ref[rows[k - 1][refcol].strip()].append(k)
            for lst in same_ref.values():
                for n_, k in enumerate(lst[1:], start=2):
                    xa, xb = rows[lst[0] - 1], rows[k - 1]
                    if any(fnum(xa[j]) is not None and fnum(xb[j]) is not None and fnum(xa[j]) != fnum(xb[j]) for j in numc):
                        rep_sfx[k] = f"{cols[refcol]}={xb[refcol].strip()} row {n_}"   # other values: another plot / replicate

    # (R6 2026-10-29, FIXES_R6 P5, 936500) unlabelled rows of a dating table at one printed depth, whose values differ, were merged into one
    # sample: thin slices whose depth is printed no finer than the slice ('Samp thick' 1 cm, 'Depth sed' 0.01 m: the 210Pb slices 0.005 and
    # 0.015 m both print 0.01), consecutive rows, are separate slices. The second and later rows get their own sample (row number in the
    # key). Dating tables without a slice thickness (863692: several dates of one material at one depth), labelled rows and other tables
    # keep their rules: rows that no column tells apart can be repeat analyses (984752 'duplicate analysis', 55793 susceptibility scans),
    # so they are not split without such evidence (924079 UDA (0-20cm) twice stays one sample)
    r6_sfx = {}
    if time_col is None and refcol is None and dating_table:
        thick = next((r for r in roles if norm(r["name"]) == "sample thickness" and pos_unit(r["unit"])), None)
        numc = [r["idx"] for r in roles if r["kind"] == "var"]
        grp = defaultdict(list)
        for k, x in enumerate(rows, start=1):
            kk = key_of(x)
            if kk[2] is not None or kk[3] is None or k in cont:
                continue
            grp[kk + tuple(x[c].strip() for c in split_cols if (k - 1 in obj_rows[c] if c in obj_rows else k - 1 in split_rows))].append(k)
        for ks in grp.values():
            if len(ks) < 2 or not any(len({fnum(rows[k - 1][j]) for k in ks if fnum(rows[k - 1][j]) is not None}) > 1 for j in numc):
                continue
            if thick is None or ks != list(range(ks[0], ks[0] + len(ks))):
                continue
            cells_ = [num_depth(rows[k - 1])[0] for k in ks]
            dec = min(parse.decimals_of(c_["top"] or c_["value"] or "") for c_ in cells_)
            ts = [to_m(rows[k - 1][thick["idx"]], thick["unit"]) for k in ks]
            if any(t is None or 10 ** -dec < t - 1e-9 for t in ts):
                continue
            why = (f"rows #{', #'.join(map(str, ks))}: consecutive {ts[0] * 100:g} cm slices whose depth is printed to {10 ** -dec:g} m "
                   "(the same printed depth), with different values: separate slices (R6 2026-10-29, FIXES_R6 P5)")
            for k in ks[1:]:
                r6_sfx[k] = (f"row #{k}", why)

    def frozen_of(row, ev_label, cells):
        """(authors' decision A) -> (state, as given, locator, variable as given, note) of the row, or None: a frozen-state column first, then the
        frozen / unfrozen depth ranges of the event COMMENT (845551 PG-Kit-64: 0-268 cm frozen, 268-393 cm unfrozen)"""
        for j, codes in fcols.items():
            st = frozen_word(row[j], codes)
            if st:
                said = row[j].strip() + (f" = {codes[norm(row[j])]}" if norm(row[j]) in codes else "")
                return (st, f"{cols[j]}: {said}", roles[j]["loc"], f"{roles[j]['name']} ({roles[j]['abbr']})" +
                        (f" {{COMMENT: {roles[j]['pcomment'][:200]}}}" if roles[j]["pcomment"] else ""),
                        f"frozen state as the source states it per sample ({said!r}); active layer = unfrozen, permafrost = frozen "
                        "(PI decision A, 2026-10-27)")
        rng = frozen_ranges((events.get(ev_label) or {}).get("COMMENT"))
        top = to_m(cells["top"], cells["_tu"]) if cells["top"] else to_m(cells["value"], cells["_vu"]) if cells["value"] else None
        bot = to_m(cells["bottom"], cells["_tu"]) if cells["bottom"] else top
        if rng and top is not None and bot is not None:
            for a, b, st, txt in rng:
                if a - 0.005 <= top and bot <= b + 0.005:
                    return (st, f"event comment: {txt}", "event COMMENT", "event COMMENT (frozen / unfrozen depth ranges)",
                            f"sample at {top:g}-{bot:g} m lies in the {st} range the event COMMENT gives ({txt!r}) (PI decision A, 2026-10-27)")
        return None
    # display labels of a table keyed without them (987813 'Sample ID (Sample ID from Couture et al....)', then 'Sample no')
    disp_cols = [i for i, c in enumerate(cols) if (split_col(c)[0] in LABEL_COLS or norm(roles[i]["name"]) == "sample number")
                 and i not in lab_order and any(x[i].strip() for x in rows)]
    disp_cols.sort(key=lambda i: norm(roles[i]["name"]) == "sample number")
    # lateral / along-transect distance of each sample (source-complete review, 2026-10-27): a 'Distance' column in m or cm that varies within an event and
    # is no distance 'to' something (956039 'to nearest road')
    dist_cols = [r for r in roles if norm(r["name"]) == "distance" and pos_unit(r["unit"]) and
                 not re.match(r"to\b", norm(r["comment"] or "")) and varies(r["idx"])]
    transect_col = next((r["idx"] for r in roles if norm(r["name"]) == "transect"), None)

    # (decision R06 extended, 2026-10-29) rows whose comment says they are a water extract of sediment (907527, 907525 unit V)
    ext_rows = {k for k, x in enumerate(rows, start=1) if any(EXTRACT_ROW.search(norm(x[j])) for j in comm_cols)}
    # pass 1: each row -> its sample, material and occurrence
    plan = []
    for i, row in enumerate(rows, start=1):
        label = ev_of(row)
        e = event_ids(label, row)
        if not e:
            continue
        site_id, sf_id, ev_label = e
        lab_i = next((j for j in lab_order if row[j].strip()), None)
        slabel = row[lab_i] if lab_i is not None else None      # verbatim, as the ids have always been made
        cells, dk = num_depth(row)
        dtop, dbot, dval = cells["top"] or None, cells["bottom"] or None, cells["value"] or None
        rmat, rrule, mcell = mat, mat_rule, None
        # a row of a pore-water title that carries solid-phase values (TOC, grain size, susceptibility...) is the
        # sediment sample whose pore water was analysed (983965, 895287-90, 846274, 847262, 55806; R3, P3-02); its
        # pore-water columns keep their water variables (watery below)
        pore_sed = mat == "MAT_WATER_PORE" and any(
            r["kind"] == "var" and row[r["idx"]].strip() and var_of(r, True)[0] in SOLID for r in roles)
        if pore_sed:
            solid = sorted({var_of(r, True)[0] for r in roles if r["kind"] == "var" and row[r["idx"]].strip() and
                            var_of(r, True)[0] in SOLID})
            rmat, rrule = "MAT_SED", ("title names pore water, but the row carries solid-phase measurements (" +
                                      ", ".join(solid[:4]) + (", ..." if len(solid) > 4 else "") +
                                      "): the sediment sample whose pore water was analysed (R3)")
        base_mat, cand = rmat, []
        for j in mat_cols:
            hit = mat_hit(j, row)
            if hit and hit[0] in ("MAT_ORG", "MAT_REMAINS", "MAT_SED") and base_mat in ("MAT_WATER_PORE", "MAT_WATER_MELT") \
                    and not hit[2]:
                continue          # pore water of a 'peat' layer (881468) is still pore water: the cell names its host
            if hit:
                cand.append((j, hit))
        # type/material cells first (as before), then layer descriptions, then the ice type, dated material, comments
        first = [c for c in cand if c[0] in group1]
        pick = next((c for c in first if len(c[1]) == 3), None) or (first or cand or [None])[0]
        if pick and len(pick[1]) > 3 and pick[1][0] == rmat:
            mcell = (pick[0], row[pick[0]].strip(), "")   # the description agrees with the material: nothing to override
        elif pick:
            j, hit = pick
            rmat, rrule = hit[0], f"{hit[1]} in column {cols[j]!r} (adapter rule, overrides the title)"
            mcell = (j, row[j].strip(), hit[2])
        if mcell is None and rmat == mat and mat_rule.startswith("default") and not pore_sed:
            # an ice name in the parameter COMMENT of a water-isotope / ion column (934081 'ice wedge veinlet') or in
            # the dataset comment (918541 'oxygen isotope composition of the ice wedge') makes a row with such a value
            # ice (R3, P3-02)
            j = next((r["idx"] for r in roles if r["idx"] in ice_param and row[r["idx"]].strip()), None)
            if j is not None:
                rmat, rrule = "MAT_ICE", f"parameter comment {ice_param[j]!r} of column {cols[j]!r} names the ice measured (R3)"
                mcell = (j, ice_param[j], "")
            elif ice_comment and any(r["kind"] == "var" and row[r["idx"]].strip() and var_of(r, True)[0] in WATER_ISO
                                     for r in roles):
                rmat, rrule = "MAT_ICE", f"dataset comment: {ice_comment!r} (the isotope values are of that ice; R3)"
                mcell = (None, ice_comment, "")
        if mcell is None and slabel and LABEL_REMAINS.search(norm(slabel)):
            # (R6 2026-10-29, FIXES_R6 P11, per_source_734) the sample label names wood: 884069 'Bkh 4 Holz alder', 'Bkh 4 Holz- birch' (dated
            # wood pieces, no sediment values) were MAT_SED from the title
            rmat, rrule = "MAT_REMAINS", f"sample label {slabel.strip()!r} names wood / plant or animal remains (R6 2026-10-29; title default overridden)"
            mcell = (lab_i, slabel.strip(), "")
        oc, up = row_oc(row)
        if rmat == "MAT_ORG" and up is not None and up[2] == "loi":
            rmat, rrule = "MAT_SED", (f"the row's own loss on ignition {up[0]:g} % (column {up[1]!r}) is below {LOI_MINERAL_PCT:g} %: under "
                                      f"the organic-matter equivalent of {ORG_OC_PCT:g} % organic C, a mineral layer, not peat ({CUT_REF}; "
                                      f"PI decision I; R05 refined 2026-10-29; was: {rrule})")
        elif rmat == "MAT_ORG" and up is not None and up[0] < ORG_OC_PCT and up[2]:
            # the mineral base of a peat core (927975 Nuikluk LOI 3.1-15.7 % below 2.6 m; R5, batch 13), Treat 863695 peat-default rows with
            # TC < 12 % (521), YMCA 922724 'Silty peat' with TOC 1.5 % (28): authors' decision I, organic C below 12 % is mineral soil whatever the
            # title or the description says. (authors' decision R05, 2026-10-29) only a MEASURED TOC or TC moves a sample out of MAT_ORG: never an
            # LOI / 2, LOI-based (C-PEAT) or predicted carbon (about 500 Treat 863695 samples moved on LOI / 2 are reverted)
            rmat, rrule = "MAT_SED", (f"the row's own measured organic C {up[0]:.3g} % (column {up[1]!r}) is below {ORG_OC_PCT:g} %: that of a "
                                      f"mineral layer, not peat ({CUT_REF}; PI decision I, 2026-10-27; R05, 2026-10-29; was: {rrule})")
        elif rmat == "MAT_SED" and mcell is None and rrule.startswith("default") and oc is not None and oc >= ORG_OC_PCT:
            # 880718 organic-layer samples, predicted C 12-48 % (321): organic soil material by the same rule (authors' decision I)
            rmat, rrule = "MAT_ORG", (f"the row's own organic C {oc:.3g} % is {ORG_OC_PCT:g} % or more: organic soil material "
                                      f"({CUT_REF}; PI decision I, 2026-10-27; title default overridden)")
        if i in _r6.get("mat", {}):
            rmat, rrule = _r6["mat"][i]           # (R6, FIXES_R6 P9) the twin sample's material in the original dataset (963953 Bbg 9)
        if rmat == "MAT_WATER_PORE" and (ext_ds or i in ext_rows):
            rmat, rrule = "MAT_SED", f"{rrule}; a water extract of the sediment, not pore water (PI decision R06, extended 2026-10-29)"
        # the sample after the material: its class keeps water and solid records of one label apart (authors' decision 2c)
        suffix = tuple(f"{cols[j]}={row[j].strip()}" for j in split_cols if row[j].strip() and
                       (i - 1 in obj_rows[j] if j in obj_rows else i - 1 in split_rows))
        if i in r6_sfx:
            suffix += (r6_sfx[i][0],)             # (R6, FIXES_R6 P5/P6) a row of its own
        if ev_label != label and label in events and ev_col is not None:
            # (source-complete review, 2026-10-27) a row moved to another event (Event cell wrong, see event_ids) keeps the event it was filed under in its
            # sample key: 936570 rows of several studies filed under 7 labels at the Maqin_County_06 point stay separate samples
            suffix += (f"{cols[ev_col]}={label}",)
        if i in rep_sfx and i - 1 not in split_rows and not any(i - 1 in v for v in obj_rows.values()):
            suffix += (rep_sfx[i],)      # another row of one study at the same key: its own sample (936570 Li et al. 2015)
        if slabel:
            klabel = slabel.strip().rstrip("*").strip() if i in star_of else slabel     # (source-complete review, 2026-10-27) '*' = second date
            sid = sample_for(sf_id, klabel + (" {" + "; ".join(suffix) + "}" if suffix else ""), dk, MAT_CLASS.get(rmat))
            loc = f"row {cols[lab_i]}={slabel} #{i}" + (f" ({'; '.join(suffix)})" if suffix else "")
        elif dtop or dbot or dval:       # ids and locators as before 2026-10-16
            sid = depth_sample(sf_id, ids.stable("smp", sf_id, "depth", dtop, dbot, dval, *suffix), MAT_CLASS.get(rmat))
            loc = f"row Depth={dval or f'{dtop}-{dbot}'} #{i}" + (f" ({'; '.join(suffix)})" if suffix else "")
        elif site_col is not None and row[site_col].strip():
            slabel = row[site_col].strip()       # no label, no depth: the varying Site cell names the sample (812222)
            sid, loc = sample_for(sf_id, slabel, None, MAT_CLASS.get(rmat)), f"row Site={slabel} #{i}"
        else:
            sid, loc = ids.stable("smp", sf_id, "row", pid, i), f"row {i}"
        if split_col_ is not None and row[split_col_].strip():
            # rows of one place and depth that differ in their degradation stage are different samples (936570; R3)
            sid = ids.stable("smp", sid, "stage", row[split_col_].strip())
            loc += f" {cols[split_col_]}={row[split_col_].strip()}"
        plan.append((i, row, sid, slabel, ev_label, sf_id, cells, rmat, rrule, loc, mcell, pore_sed))
        b.setdefault("_r6_rows", {}).setdefault(sid, []).append(i)     # popped by the caller (R6 twin rebuild) or below

    # time-step tables: which variable columns change within a sample, and which condition columns split series
    rows_of = defaultdict(list)
    for p_ in plan:
        rows_of[p_[2]].append(p_[1])
    varying_vars, cond_cols = set(), []
    if time_col is not None:
        for r in roles:
            if r["kind"] in ("depth", "depth_ref", "time", "elev", "event_elev", "height", "struct"):
                continue
            if any(len({x[r["idx"]].strip() for x in rr if x[r["idx"]].strip()}) > 1 for rr in rows_of.values()):
                if r["kind"] == "var" and var_of(r, title_water)[0]:
                    varying_vars.add(r["idx"])
                elif r["idx"] not in (lab_order + [ev_col, core_col]):
                    cond_cols.append(r["idx"])   # temperature, treatment, replicate: they split the series
    # cumulative '<x µm' size columns (880931): a sieve-passing curve, not class fractions
    sieve = {r["idx"]: float(m_.group(1)) * (1000 if m_.group(2) == "mm" else 1) for r in roles if r["kind"] == "var"
             for m_ in [re.fullmatch(r"<\s*([\d.]+)\s*(µm|μm|um|mm)", norm(r["comment"] or ""))] if m_ and
             norm(r["name"]) == "size fraction" and r["idx"] not in ctx["cum_sizes"]}   # (R6) cumulative ones: class fractions
    if len(sieve) < 2:
        sieve = {}

    # per-row sampling date (984509 'Date/time start', 960986 'Date/Time local'), not in time-step tables
    # also a sampling YEAR alone (919524 'Sampling date' = '1985', COMMENT 'sampling year'; R5, batches 4/6/12)
    date_col = next((r["idx"] for r in roles if norm(r["name"]) in ("date/time", "date/time start", "sampling date",
                                                                    "date/time local", "date") and
                     (any(re.match(r"\d{4}-\d{2}", x[r["idx"]].strip()) for x in rows) or
                      (norm(r["name"]) in ("sampling date", "date") and any(x[r["idx"]].strip() for x in rows) and
                       all(re.fullmatch(r"(18|19|20)\d\d", x[r["idx"]].strip()) for x in rows if x[r["idx"]].strip())))),
                    None) if time_col is None else None
    # per-row flags of round 5 that need events and depths (resampled series, constant runs, density fills)
    runs_and_fills(ctx, roles, rows, ev_of, lambda x: next((d for d in (num_depth(x)[1] or ()) if d is not None), None))
    sc_row_flags(ctx, roles, rows, ev_of)
    interp_flags(ctx, roles, rows, ev_of)              # (R6 2026-10-29, FIXES_R6 P7) rows the source says are interpolated
    if pid == "922724":
        # (R6 2026-10-29, FIXES_R6 P18) YMCA ice contents permuted against the AWI originals: both ice columns of the row questionable
        ice_j = [i_ for i_, c in enumerate(cols) if c.startswith(("Grav ice cont", "Ice [%]"))]
        for k, note in ymca_ice_check(rows, cols).items():
            for j in ice_j:
                if rows[k][j].strip():
                    prev = ctx["row_flags"][j].get(k)
                    ctx["row_flags"][j][k] = (prev[0] if prev else 0, "questionable", f"{prev[2]}; {note}" if prev else note)
    # 987813 (R5, batches 12/18): a value whose 'Reference (Source for Hg value)' names the field sample it was measured on, printed
    # on several layers of one event with the same sample id (14 groups, 36 rows), is one sample's value spread over the layers; and
    # an event whose COMMENT says 'no sample' has no sample of its own: every value there is borrowed
    ref_any = {}
    for r in roles:
        if norm(r["name"]) == "reference/source" and re.search(r"source for .+ value", norm(r["pcomment"] or "")):
            j = r["idx"] - 1
            while j >= 0 and roles[j]["kind"] != "var":
                j -= 1
            while j >= 0 and SPREAD.search(norm(roles[j]["name"])):
                j -= 1                                   # 'Hg std dev' sits between 'Hg' and its reference column
            if j >= 0 and j not in ctx["ref_of"]:
                ref_any[j] = r["idx"]
    for j, rc in ref_any.items():
        grp = defaultdict(list)
        for k, x in enumerate(rows):
            if x[j].strip() and x[rc].strip():
                grp[(ev_of(x), x[j].strip(), x[rc].strip())].append(k)
        for (e_, v_, ref_), ks in grp.items():
            if len(ks) > 1:
                for k in ks:
                    ctx["row_flags"][j][k] = (1, "questionable", f"{v_} with source sample {ref_!r} is printed on {len(ks)} layers of this event: one field "
                                                 "sample's value assigned to each layer, not measured on this one (R5)")
    no_sample = {k for k, e in events.items() if re.search(r"\bno sample", norm(e.get("COMMENT") or ""))}

    series, stored = {}, set()
    for i, row, sid, slabel, ev_label, sf_id, cells, rmat, rrule, loc, mcell, pore_sed in plan:
        # for pH, bare isotopes and ions; the pore-water columns of a sediment row stay water (R3)
        watery = rmat in WATERY or (title_water and (rmat == mat or pore_sed))
        dtop, dbot, dval = cells["top"] or None, cells["bottom"] or None, cells["value"] or None
        if sid not in seen_samples:
            seen_samples.add(sid)
            ice, row_txt = {}, (row[ice_col] or "").strip() if ice_col is not None else ""
            hit = ice_from_text(row_txt) if row_txt else None
            src_note = f"ice type as given in column {cols[ice_col]!r}: {row_txt}" if hit else "named in the dataset title"
            if not hit and rmat == "MAT_ICE" and mcell and ice_from_text(mcell[1]):
                row_txt, hit = mcell[1], ice_from_text(mcell[1])    # 939382 'Ice lens', 907525 'segregation ice' (R2-26/84)
                src_note = (f"ice type as given in column {cols[mcell[0]]!r}: {row_txt}" if mcell[0] is not None else
                            f"ice type as given in the dataset comment: {row_txt}")
            if not hit and rmat == "MAT_ICE":
                hit = title_ice
            if hit:
                form, gen = hit
                ice = {"ice_form_code": form, "ice_genesis_code": gen,
                       "ice_genesis_basis": "stated_by_source" if gen else None,
                       "ice_genesis_note": src_note if gen else None,
                       "ice_type_as_given": (row_txt or title)[:300]}
            fz = frozen_of(row, ev_label, cells)
            # (source-complete review, 2026-10-27, P2 987813) a table keyed by event and depth whose 'Sample ID (Sample ID from Couture et al. 2018)' / 'Sample
            # no' columns were not used as keys left all 508 samples unlabelled: the display label is taken from them (ids unchanged)
            dlabel = slabel or next((row[j].strip() for j in disp_cols if row[j].strip()), None)
            add("sample", {"sample_id": sid, "label": dlabel, "sf_id": sf_id, "sample_kind": "field_sample",
                           "material_type_code": rmat, "material_as_given": None, "physical_status": "unknown",
                           # (authors' decision A, coding assistant 2026-10-28) the frozen state the source states for this sample
                           "frozen_state": fz[0] if fz else None, "frozen_state_as_given": fz[1][:300] if fz else None,
                           "existence_evidence": "listed_in_dataset", **ice,
                           "collection_date": (re.match(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", row[date_col].strip()) or [None])[0]
                           if date_col is not None else None,
                           "note": f"material: {rrule} (adapter rule)" + (f"; ice form {src_note}" if ice else "") +
                                   (f" {mcell[2]}" if mcell and mcell[2] else "") +
                                   (f" {pi_tag[0]} (row says {pi_tag[1]!r})" if (pi_tag := pi_scope_tag(pid, row, cols)) else "") +
                                   (f"; frozen state: {fz[4]}" if fz else "") +
                                   (f"; label from column {cols[next(j for j in disp_cols if row[j].strip())]!r} (not a key)"
                                    if dlabel and not slabel else "")})
            pos = []                      # (axis, value, top, bottom, unit, basis, derivation, reference)
            # a surface-water sample's depth (951024 pond 0.07 m) is no depth below surface; nor is a layer thickness (880718, R5)
            if rmat != "MAT_WATER_REF" and not ctx["layer_thickness"]:
                if cells["top"] or cells["bottom"]:
                    pos.append(("depth_below_surface", None, fnum(cells["top"]), fnum(cells["bottom"]), cells["_tu"],
                                "as_given", None, None))
                elif cells["value"]:
                    pos.append(("depth_below_surface", fnum(cells["value"]), None, None, cells["_vu"], "as_given", None, None))
            if dref is not None and fnum(row[dref["idx"]]) is not None:
                pos.append(("elevation_asl", -fnum(row[dref["idx"]]), None, None, dref["unit"], "derived",
                            f"elevation = -({cols[dref['idx']]}), depth below sea level as given", None))
            for r in elev_cols:
                if fnum(row[r["idx"]]) is not None:
                    pos.append(("elevation_asl", fnum(row[r["idx"]]), None, None, r["unit"], "as_given", None, None))
                    break
            for r in height_cols:
                if fnum(row[r["idx"]]) is not None:
                    ref = r["name"] + (f" ({r['comment']})" if r["comment"] else "")
                    pos.append(("height_above_base", fnum(row[r["idx"]]), None, None, r["unit"], "as_given", None, ref))
            for r in dist_cols:
                # (source-complete review, 2026-10-27, P4 927621) 'Distance [m] (lateral)': the position of each sample across the ice-wedge profile, the only
                # coordinate that orders them (359 values); 880718 'Distance' 0/15/30 m along transect A/B/C (identity of the 9 points)
                if fnum(row[r["idx"]]) is not None:
                    ref = f"{r['name']}" + (f" ({r['comment']})" if r["comment"] else "") + \
                        (f", transect {row[transect_col].strip()}" if transect_col is not None and row[transect_col].strip() else "")
                    pos.append(("distance_along_transect", fnum(row[r["idx"]]), None, None, r["unit"], "as_given", None, ref))
            for axis, v, t, bo, u, basis, deriv, ref in pos:
                u = pos_unit(u)
                if u is None or (v is None and t is None and bo is None):
                    continue  # not a length unit, or no parseable number: never guessed
                add("position", {"position_id": ids.stable("pos", sid, axis, basis, v, t, bo, *((ref,) if axis ==
                                                                                                  "distance_along_transect" else ())),
                                 "sample_id": sid,
                                 "axis": axis, "value": v, "top": t, "bottom": bo, "unit": u, "basis": basis,
                                 "derivation": deriv, "reference": ref, "source_id": src,
                                 **({"note": unit_fix["note"]} if unit_fix and axis == "depth_below_surface" else
                                    {"note": depth_note} if depth_note and axis == "depth_below_surface" else {})})
        occ = ids.stable("occ", "sample", sid, src, loc)
        extra = {}
        if rmat == "MAT_WATER_REF" and (dtop or dbot or dval):
            extra["depth_as_given"] = dval or f"{dtop}-{dbot}"
            extra["note"] = "water sample: depth not stored as a depth below surface"
        if ctx["layer_thickness"] and row[ctx["layer_thickness"][0]].strip():
            extra["depth_as_given"] = row[ctx["layer_thickness"][0]].strip()
            extra["note"] = ctx["layer_thickness"][1]
        if zero_depth["on"]:
            extra["depth_as_given"] = "; ".join(row[depth[k]["idx"]].strip() for k in depth)
            extra["note"] = "depth 0 on every row of the table: a placeholder, not stored as a depth (adapter rule)"
        if row_fix.get(id(row)):
            extra["position_fix"] = row_fix[id(row)]
        if i in r6_sfx:
            extra["separate_sample"] = r6_sfx[i][1]
        if i in dup_of:
            extra["duplicate_publication"] = (f"the values of this row repeat row #{dup_of[i]} ({rows[dup_of[i] - 1][refcol].strip()}) within "
                                              "2 %: the same data published twice, the shared values are not stored again (SC 2026-10-27)")
        if i in cont:
            extra["continuation"] =(f"label, depth and elevation blank in the source: taken from row #{cont[i]} above "
                                     "(continuation row of the same sample, adapter rule R4)")
        add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src,
                           "source_locator": loc, "label_as_given": slabel or ev_label,
                           "lat_as_given": get(row, "Latitude") or None, "lon_as_given": get(row, "Longitude") or None,
                           "extra_as_given": json.dumps(extra, ensure_ascii=False) if extra else None})
        rowcomm = age_kind(row[age_comm]) if age_comm is not None else None   # per-row method: '210Pb' / '14C' (890433)
        if rowcomm in ("calibrated_age", "age_unspecified"):
            rowcomm = None     # 873563 'post-bomb age, ..., calibrated with CALIBomb' names no dating method of the 14C column (R5)
        rowmeth = age_kind(row[method_comm]) if method_comm is not None else None
        if age_comm is not None and norm(row[age_comm]) == "modern":
            # (source-complete review, 2026-10-27, P1 963940) 'Comm (analysis 1, AMS ...)' = 'modern' with an empty 'Age dated' cell (Bbg 2/2, 2/9, 10 C14?): the
            # radiocarbon result itself (post-1950 carbon); stored as an age 'modern' without a number, beside its lab code
            j = max((k for k in ctx["age_codes"] if k < age_comm and k not in ctx["age_err"]), default=None)
            if j is not None and not row[j].strip():
                add("measurement", {"measurement_id": ids.stable("msr", "sample", sid, ctx["age_codes"][j], "modern", src, roles[age_comm]["loc"], loc),
                                    "sample_id": sid, "variable_code": ctx["age_codes"][j],
                                    "variable_as_given": f"{roles[j]['name']} ({roles[j]['abbr']}) [{cols[age_comm]}]", "statistic": "value",
                                    "value_as_given": row[age_comm].strip(), "unit_as_given": roles[j]["unit"], "value_num": None,
                                    "value_low": None, "value_high": None, "value_text": "modern", "censoring": "none",
                                    "detection_limit": None, "is_derived": 0, "derivation": None, "source_id": src,
                                    "source_locator": roles[age_comm]["loc"], "occurrence_id": occ, "method_id": None,
                                    "digitised_from_figure": 0, "qc_flag": "unchecked",
                                    "qc_note": f"the age cell is empty and {cols[age_comm]!r} says 'modern': a post-1950 (modern) radiocarbon "
                                               "result, no number (SC 2026-10-27)"})
                n_meas += 1
        for r in roles:
            raw = row[r["idx"]]
            if r["kind"] != "var" or not raw.strip():
                continue
            var, stat, why = var_of(r, watery)
            if var and rowmeth not in (None, "radiocarbon_age") and var in ("radiocarbon_age", "radiocarbon_age_error") and \
                    r["idx"] in ctx["age_codes"]:
                var, stat = (rowmeth, err_stat(r)) if r["idx"] in ctx["age_err"] else (rowmeth, stat)   # 863692 'Age std e': se (R5)
            if var and rowcomm and r["idx"] in ctx["age_codes"]:
                if r["idx"] in ctx["age_err"]:
                    var, stat = ("radiocarbon_age_error", "value") if rowcomm == "radiocarbon_age" else (rowcomm, err_stat(r))
                else:
                    var = rowcomm
            pair_note = None
            ages_ = r.get("err_ages") or []
            if var and r["idx"] in ctx["age_err"] and len(ages_) > 1 and not row[ages_[-1]].strip() and not rowcomm:
                # an error column after two age columns belongs to the age filled on its row (804606; R4, 2026-10-24)
                filled = [j for j in ages_[:-1] if row[j].strip() and j in ctx["age_codes"]]
                if len(filled) == 1:
                    k_ = ctx["age_codes"][filled[0]]
                    var, stat = ("radiocarbon_age_error", "value") if k_ == "radiocarbon_age" else (k_, err_stat(r))
                    pair_note = (f"error of the age in column {cols[filled[0]]!r}, the only age on this row (the column follows "
                                 f"{', '.join(repr(cols[j]) for j in ages_)}; adapter rule R4)")
            if not var:
                if why:
                    skipped[(pid, r["col"], why)] += 1
                else:
                    unmapped[(r["name"], r["col"])] += 1
                continue
            if r["idx"] in ctx["r6_skip"] and i - 1 in ctx["r6_skip"][r["idx"]][1]:
                skipped[(pid, r["col"], ctx["r6_skip"][r["idx"]][0])] += 1        # (R6, FIXES_R6 P3) 936500 / 934281 the AD age again
                continue
            if i in dup_of and fnum(rows[dup_of[i] - 1][r["idx"]]) is not None:      # a value the first publication also gives
                skipped[(pid, r["col"], "same data published twice: value of a row repeating another publication's row (SC 2026-10-27)")] += 1
                continue
            if i in star_of and star_of[i][r["idx"]].strip() == raw.strip():
                # (source-complete review, 2026-10-27, P1 919469) the '*' row's repeat of its own sample's value (isotopes of SOB14-IW4-8-10)
                skipped[(pid, r["col"], "value repeated on the '*' row of a second date of the same sample (SC 2026-10-27)")] += 1
                continue
            tephra_row = method_comm is not None and re.search(r"tephra|\bash\b", norm(row[method_comm])) is not None
            if var == "lab_code" and (tephra_row or re.search(r"tephra|\bash\b", norm(raw))):
                # (source-complete review, 2026-10-27, P3 863692) 'Lab label' = 'Tephra', 'White-River-Ash' on the tephra rows (23): the name of the marker
                # layer, not a laboratory code
                skipped[(pid, r["col"], "tephra name in the lab-label column, not a laboratory code (SC 2026-10-27)")] += 1
                continue
            mid = None
            method = r["method"]
            if method:   # the measurement method as PANGAEA states it, verbatim (decision of the authors, 2026-10-09)
                mid = ids.stable("mth", "pangaea", method, r["pcomment"] or "")
                if mid not in methods_seen:
                    methods_seen.add(mid)
                    add("method", {"method_id": mid, "name_as_given": method[:500],
                                   "description": (r["pcomment"] or None) and r["pcomment"][:1000], "source_id": src})
            if r["idx"] in varying_vars or r["idx"] in sieve:
                cond = tuple(row[j].strip() for j in cond_cols) if r["idx"] in varying_vars else ()
                sk = (sid, r["idx"] if r["idx"] in varying_vars else "sieve", cond)
                s = series.setdefault(sk, {"r": r, "var": var, "mid": mid, "rows": [], "pts": []})
                x = fnum(row[time_col["idx"]]) if r["idx"] in varying_vars else sieve[r["idx"]]
                s["rows"].append(i)
                s["pts"].append((x, raw.strip(), r))
                continue
            dkey = (sid, r["idx"], raw.strip())
            if time_col is not None and dkey in stored:
                continue      # a sample property repeated on every time step: stored once (only in time-step tables:
            stored.add(dkey)  # elsewhere equal values on two rows can be two observations, e.g. glass shards of 859552)
            pv = parse.parse_value(raw)
            derived, derivation = (1 if r.get("derivation") else 0), r.get("derivation")   # age-depth model (R2-68)
            unit_given, qc_note, qc_flag = r["unit"], r.get("qc_note"), "questionable" if r.get("sc_questionable") else "unchecked"
            if pair_note:
                qc_note = f"{qc_note}; {pair_note}" if qc_note else pair_note
            if r["idx"] in ctx["density_fill"] and raw.strip() in ctx["density_fill"][r["idx"]] and \
                    not any(row[j].strip() for j in ctx["ice_cols"]):
                # a constant fill on a row without ice content (922724 BD perma 0.88000 / 0.93000; R4 pangaea_108/129/137)
                derived, qc_flag = 1, "questionable"
                derivation = (f"constant fill: {raw.strip()} is printed on {ctx['density_fill'][r['idx']][raw.strip()]} rows of this "
                              "column that have no ice content, an assigned value, not a density measured on this sample "
                              "(adapter check, R4)")
            ref = ctx["ref_of"].get(r["idx"])
            if ref is not None and row[ref].strip() and norm(row[ref]) != "field sample":
                # value borrowed from another terrain unit, event or the literature (987813 Jaspers et al. 2026; R4 pangaea_053/160)
                derived, qc_flag = 1, "questionable"
                derivation = (f"not measured on this sample: column {cols[ref]!r} gives the value's source as {row[ref].strip()!r} "
                              "(borrowed from another terrain unit, event or the literature; adapter rule R4)")
            if r.get("inf_age_unit"):
                # infinite 14C age: '43900', '44,160', '>53.110' = more than 43,900 / 44,160 / 53,110 yr BP (the COMMENT
                # '> [yrs B.P.]' gives the sign and unit; ',' and '.' before 3 digits are thousands separators)
                num = re.sub(r"(?<=\d)[.,](?=\d{3}$)", "", raw.strip().lstrip(">").strip())
                pv = dict(parse.parse_value(">" + num), value_as_given=raw.strip())
                unit_given = r["inf_age_unit"]
                qc_note = (f"infinite radiocarbon age from column {r['col']!r} (COMMENT '> [{r['inf_age_unit']}]'): "
                           f"stored as > {num} {r['inf_age_unit']} (R3, P3-10)")
            if r["idx"] in ctx["bd_formula"]:
                k = ctx["bd_formula"][r["idx"]]
                x, y = fnum(row[k]), fnum(raw)
                if x is not None and y is not None and x > -100 and abs(2.65 / (1 + x / 100) - y) <= 0.006:
                    derived = 1      # 922724 'BD perma' = 2.65 / (1 + ice/100) in this row: computed, not measured (P3-09)
                    derivation = (f"BD perma = 2.65 / (1 + {row[k].strip()}/100) = {2.65 / (1 + x / 100):.3f}: "
                                  f"computed from the row's {cols[k]!r} (particle density 2.65 g/cm3), not a measured "
                                  f"density; value_as_given as in the source (adapter check, R3 P3-09)")
            bd5 = ctx["bd_r5"].get(r["idx"])
            if bd5 and not derived and fnum(raw) is not None:
                y, (ka, kt, icc) = fnum(raw), bd5
                a_, t_ = (fnum(row[ka]) if ka is not None else None), (fnum(row[kt]) if kt is not None else None)
                if a_ is not None and abs(2.65 * (1 - a_ / 100) - y) <= 0.006:
                    derived, derivation = 1, (f"BD perma = 2.65 x (1 - {row[ka].strip()}/100) = {2.65 * (1 - a_ / 100):.3f}: computed from "
                                              f"the row's {cols[ka]!r} (particle density 2.65 g/cm3), not a measured density (R5)")
                elif t_ is not None and not any(row[j].strip() for j in icc) and \
                        abs(1 / (0.99893 + 0.007526 * t_) - y) <= 0.006:
                    derived, derivation = 1, (f"BD perma = 1 / (0.99893 + 0.007526 x {row[kt].strip()}) = "
                                              f"{1 / (0.99893 + 0.007526 * t_):.3f}: computed from the row's TOC (a regression), "
                                              "not a measured density; the row has no ice content (R5)")
            if derived and (r["idx"] in ctx["bd_formula"] or bd5) and (derivation or "").startswith("BD perma ="):
                # (source-complete review, 2026-10-27, P4 922724) a density computed from the ice content or TOC is not a measurement: questionable as the
                # R4 fills (771 values were is_derived but unchecked)
                qc_flag = "questionable"
            elif r["idx"] in ctx["density_fill"] and raw.strip() in ctx["density_fill"][r["idx"]] and not derived:
                # the same constant fill on a row that has an ice content (Bkh-02-4 0.88000, Bel8-1/-2/-c 0.93000 beside ice 0.000)
                # flagged, not marked derived: the row has an ice content, so a measured density of exactly the fill value cannot be ruled out
                qc_flag = "questionable"
                qc_note = "; ".join(x for x in (qc_note, f"probably a constant fill: {raw.strip()} is printed on "
                                                          f"{ctx['density_fill'][r['idx']][raw.strip()]} rows of this column without an ice "
                                                          "content and is not computed from this row's ice content (SC 2026-10-27)") if x)
            fl = FLAG_CELL.match(raw.strip())
            if fl:
                # a PANGAEA cell flagged '#' or '?' ('#50' 882619, '#-29.9' 915102): a code the table defines in its own cells
                # ('#999: below detection limit') stays a code (no value); any other flagged number is kept, flagged (R5, batch 22)
                defn = next((d for c_, d in ctx["flag_defs"].items() if c_[0] == fl.group(1) and
                             fnum(c_[1:]) == fnum(fl.group(2))), None)
                if defn:
                    pv = dict(pv, value_num=None, value_low=None, value_high=None,     # 919469 '#0 = modern' (source-complete review, 2026-10-27)
                              value_text="modern" if re.match(r"modern\b", norm(defn)) else raw.strip())
                    qc_note = f"cell code {raw.strip()!r}, defined in the table as {defn!r}: no value (R5)"
                else:
                    pv = dict(parse.parse_value(fl.group(2)), value_as_given=raw.strip())
                    qc_flag, qc_note = "questionable", (f"the source flags this cell with {fl.group(1)!r} (a PANGAEA quality flag: "
                                                        "doubtful value); the number is kept and flagged (R5)")
            elif FLAG_DEF.match(raw.strip()):
                pv = dict(pv, value_num=None, value_low=None, value_high=None, value_text=raw.strip())
            if var in IONS | {"element_concentration_dissolved", "si_dissolved"} and pv["value_num"] == 0 and \
                    pv["censoring"] == "none":
                # 881465 '[NO3]- 0.00' was a value 0 while the source prints 0.00 for everything below its reporting precision
                # (TP, Sr2+, F- of the same rows): stored as not detected, the printed cell kept (R5, batch 14)
                pv = dict(pv, value_num=None, value_text=raw.strip(), censoring="not_detected")
                qc_note = "; ".join(x for x in (qc_note, f"printed {raw.strip()}: below the reporting precision, stored as not "
                                                          "detected (R5)") if x)
            rf = ctx["row_flags"].get(r["idx"], {}).get(i - 1)
            if rf:
                if rf[0]:
                    derived, derivation = 1, "; ".join(x for x in (derivation, rf[2]) if x)
                else:
                    qc_note = "; ".join(x for x in (qc_note, rf[2]) if x)
                qc_flag = rf[1] if rf[1] != "unchecked" else qc_flag
            if (pid, r["col"]) in SOURCE_FLAGS:
                qc_flag = "questionable"
                qc_note = "; ".join(x for x in (qc_note, SOURCE_FLAGS[(pid, r["col"])]) if x)
            refc = ctx["ref_of"].get(r["idx"])
            if ev_label in no_sample and not (refc is not None and norm(row[refc]) == "field sample"):
                # (source-complete review, 2026-10-27, P2 987813) the event COMMENT 'no sample' is about the Hg sample: a value whose own Reference column says
                # 'Field sample' was measured on a sample of this event (47 TOC, 137 DBD were wrongly derived + questionable)
                derived, qc_flag = 1, "questionable"
                derivation = "; ".join(x for x in (derivation, f"event {ev_label!r}: COMMENT 'no sample', the value is borrowed, not "
                                                                "measured on a sample of this event (R5)") if x)
            v_ = pv["value_num"]
            if v_ is not None and v_ < 0 and stat in ("value", "mean") and NONNEG.search(var):
                # (source-complete review, 2026-10-27, P4/P1) a negative content or concentration: 922724 pXRF Si -19311 / -605 mg/kg on organic layers, 963940
                # TIC -0.48 (TC < TOC)
                qc_flag = "questionable"
                qc_note = "; ".join(x for x in (qc_note, f"negative {var} {v_:g}: impossible, a calibration or source error; value kept "
                                                          "(SC 2026-10-27)") if x)
            if v_ is not None and v_ > 100 and var in ("ice_content_gravimetric_wet", "water_content_gravimetric_wet", "ice_content_volumetric",
                                                      "water_content_volumetric"):
                qc_flag = "questionable"          # 922724 Bal-b4-28 absolute (wet-basis) ice content 103.935 %
                qc_note = "; ".join(x for x in (qc_note, f"{v_:g} % on a wet-mass or volume basis cannot exceed 100 %: a source error; value "
                                                          "kept (SC 2026-10-27)") if x)
            if v_ is not None and var == "element_concentration" and norm(r["name"]) == "potassium, total" and \
                    norm(unit_given) == "g/kg" and v_ > 50:
                qc_flag = "questionable"          # 936570 Fenghuoshan TK 133.6-219.7 g/kg (soil total K is about 10-25 g/kg)
                qc_note = "; ".join(x for x in (qc_note, f"total K {v_:g} g/kg is far above soil values (about 10-25 g/kg): probably a unit or "
                                                          "transcription error in the source; value kept (SC 2026-10-27)") if x)
            if tephra_row and var == "age_unspecified" and r["idx"] in ctx["age_codes"]:
                qc_note = "; ".join(x for x in (qc_note, f"tephra age: method {row[method_comm].strip()!r}" +
                                                (f", layer {row[labno[0]].strip()!r}" if labno and row[labno[0]].strip() else "") +
                                                ": an age assigned by correlation with a dated eruption, not a radiocarbon date of the "
                                                "sample (SC 2026-10-27)") if x)
            if var == "pb210_age" and stat == "value" and pv["value_num"] is not None and \
                    re.fullmatch(r"ka(?: bp)?|k?yrs?(?: bp)?|a bp", norm(unit_given)):
                yrs = pv["value_num"] * (1000 if norm(unit_given).startswith("k") else 1)
                if yrs > 200:
                    # Treat 863692 '210Pb' rows of 1.86-2.68 ka (Aero_1: calendar years AD / 1000?): 210Pb reaches about 150 years
                    qc_flag = "questionable"
                    qc_note = "; ".join(x for x in (qc_note, f"{yrs:g} years cannot be a 210Pb age (the method reaches about 150 years): "
                                                             "the row's method label is probably wrong in the source; value kept (R5)") if x)
            if r["unit"] is None and re.match(r"salinity", norm(r["name"])):
                m_ = re.search(r"\bpsu\b|practical salinity(?: scale)?", r["pcomment"] or "", re.I)
                unit_given = m_.group(0) if m_ else None   # unit only in the parameter COMMENT ('psu'; R3, P3-10)
            cum = ctx["cum_sizes"]
            if r["idx"] in cum and r["idx"] != cum[0]:
                # cumulative size columns: the class is this cumulative value minus the finer one before it (R2-41)
                prev = next((j for j in reversed(cum[:cum.index(r["idx"])]) if fnum(row[j]) is not None), None)
                if prev is None or pv["value_num"] is None:
                    skipped[(pid, r["col"], "cumulative size column without a numeric finer class in the row")] += 1
                    continue
                dec = max(len((x.strip().split(".") + [""])[1]) for x in (raw, row[prev]))
                pv = dict(pv, value_num=round(pv["value_num"] - fnum(row[prev]), dec), value_low=None, value_high=None)
                derived = 1
                derivation = (f"class fraction = {raw.strip()} (cumulative, column {cols[r['idx']]!r}) - {row[prev].strip()} "
                              f"(cumulative, column {cols[prev]!r}); the size columns of this dataset are cumulative "
                              f"(each row never decreases and ends at ~100 %), value_as_given is the cumulative value")
                if pv["value_num"] == 0 and re.match(r"size fraction\s*>", norm(r["name"])):
                    # 846274 '>1 mm [%]' = 100 beside '<1000 µm [%]' = 100: as a class the printed 100 contradicts the row (R5, batch 14)
                    qc_flag = "questionable"
                    qc_note = (f"the source prints {raw.strip()} % for {r['col']!r} and {row[prev].strip()} % for {cols[prev]!r}: read "
                               "as cumulative the class is 0 %, read as a class fraction the row would exceed 100 % (R5)")
                # (R6 2026-10-29, FIXES_R6 P13) the conversion is said in the normalisation too, never 'identity' (884069, 877882)
                preset = ("percent", lambda v: v, f"class fraction derived from the cumulative values (see derivation): value_norm = "
                                                  f"{raw.strip()} - {row[prev].strip()} %, value_as_given is the cumulative value (R6)")
            else:
                preset = None
            # (R6 2026-10-29, FIXES_R6 group P) normalisations the adapter makes itself; units.apply keeps a preset unit_norm
            if var == "so4" and r["idx"] in ctx["r6_so4"]:
                u_, f_, _ = units.normalise(unit_given)                  # 937334: values already SO4, the S -> SO4 factor is not applied
                if u_ == canon.get("so4"):
                    preset = (u_, lambda v, f_=f_: v * f_, f"identity ({unit_given!r} -> {u_}): {ctx['r6_so4'][r['idx']]}")
                    qc_note = "; ".join(x for x in (qc_note, ctx["r6_so4"][r["idx"]]) if x)
            if var == "calibrated_age" and stat == "value" and re.search(r"\bb2k\b", norm(f"{r['method'] or ''} {r['pcomment'] or ''}")):
                # P4 (842166 Meyer et al. 2015, COMMENT 'b2K = 2000 AD'): calibrated ages counted from 2000 AD; cal BP counts from 1950
                sc_ = {"ka": 1000.0, "kyr": 1000.0, "a": 1.0, "yr": 1.0, "yrs": 1.0, "years": 1.0}.get(norm(unit_given or ""))
                if sc_:
                    preset = ("cal_yr_BP", lambda v, s=sc_: v * s - 50.0,
                              f"x{sc_:g} - 50 yr: calibrated age before 2000 AD (b2k, COMMENT 'b2K = 2000 AD') -> cal yr BP (before 1950 AD) "
                              "(R6 2026-10-29, pangaea_184)")
            sz8 = ctx.get("r8_sizes") or {}
            if r["idx"] in sz8.get("cols", ()) and canon.get(var) == "percent" and preset is None:
                # (R8 2026-10-29, the authors approved) 883538: class fractions headed '%' are % x 10^4 (each sample sums to ~966,000); value_as_given kept
                k_ = sz8["exp"]
                why8 = (f"the {len(sz8['cols'])} size-class columns headed '%' sum to {sz8['lo']:,.0f}-{sz8['hi']:,.0f} per sample ({sz8['n']} samples): "
                        f"% x 10^{k_}")
                if sz8["all_rows"]:
                    preset = ("percent", lambda v, k_=k_: v / 10 ** k_, f"x1e-{k_} ('%' as printed is % x 10^{k_} -> percent): {why8} (R8 2026-10-29)")
                    qc_note = "; ".join(x for x in (qc_note, f"{why8}: value / 10^{k_} (R8 2026-10-29)") if x)
                else:
                    qc_flag = "questionable"
                    qc_note = "; ".join(x for x in (qc_note, f"{why8} on most samples, but not on all: the scale of this column cannot be established "
                                                              "for every row; value kept as given (R8 2026-10-29)") if x)
            tn7 = ctx.get("r7_tn") or {}
            if var == "total_nitrogen" and tn7.get("tn") == r["idx"] and canon.get(var) == "percent":
                # (R7 2026-10-29, fixcheck_033/034) 757270: TN printed as % is mg/g (the dataset's C/N = TOC / (TN/10)); value_as_given kept
                how = tn7["rows"].get(i - 1, "col")
                why_ = (f"TN printed as % is mg/g: the dataset's own C/N equals TOC / (TN/10) (median {tn7['med']:.3f}, n={tn7['n']} rows)")
                if how in ("keep", "keep_toc"):
                    qc_flag = "questionable"
                    qc_note = "; ".join(x for x in (qc_note, f"{why_}, but on this row " + ("the C/N" if how == "keep" else "TOC / TN (no C/N printed)")
                                                    + " fits TN as printed (%): unit of this row uncertain, value kept as given (R7 2026-10-29)") if x)
                else:
                    preset = ("percent", lambda v: v / 10.0, f"x0.1 ('%' as printed, really mg/g -> percent): {why_}"
                                                             + {"fix": "", "fix_toc": "; no C/N on this row: its TOC / TN is a soil C/N only "
                                                                "when TN is mg/g"}.get(how, "; this row cannot be tested, the column decides")
                                                             + " (R7 2026-10-29)")
                    qc_note = "; ".join(x for x in (qc_note, f"{why_}: value / 10 (R7 2026-10-29)") if x)
            if r["idx"] in ctx["r6_ec"] and canon.get(var) == "uS_per_cm":
                f_, note_ = ctx["r6_ec"][r["idx"]]                         # P10: 907525 'EC [mS/m]' is mS/cm
                preset = ("uS_per_cm", lambda v, f_=f_: v * f_, f"x{f_:g} ('mS/cm' -> uS_per_cm): {note_}")
                qc_note = "; ".join(x for x in (qc_note, note_) if x)
            if leach:
                qc_note = "; ".join(x for x in (qc_note, leach) if x)    # decision R06: 881465-881506 extract chemistry, basis note
            elif (ext_ds or i in ext_rows) and rmat not in WATERY and                     (unit_dim(unit_given) == "per_volume_liquid" or var.startswith(("ph_", "electrical_conductivity"))):
                # decision R06 extended (2026-10-29): the water chemistry of a sediment row of 963953 (1:5) / 907527 is an extract value; the
                # ground-ice rows (963953 twins of 907525 'massive pingo ice', MAT_ICE) keep their water reading
                qc_note = "; ".join(x for x in (qc_note, ext_row if i in ext_rows else ext_ds) if x)
            pre = {}
            if preset:
                u_, fn_, note_ = preset
                pre = {"unit_norm": u_, "normalisation": note_,
                       "value_norm": fn_(pv["value_num"]) if pv["value_num"] is not None else None,
                       "value_low_norm": fn_(pv["value_low"]) if pv["value_low"] is not None else
                       (fn_(pv["detection_limit"]) if pv["detection_limit"] is not None and pv["censoring"] in ("gt", "ge") else None),
                       "value_high_norm": fn_(pv["value_high"]) if pv["value_high"] is not None else
                       (fn_(pv["detection_limit"]) if pv["detection_limit"] is not None and pv["censoring"] in ("lt", "le") else None)}
            vag = f"{r['name']} ({r['abbr']})" + (f" [{r['hdr_comment']}]" if r["hdr_comment"] else "")
            if r["pcomment"] and norm(r["pcomment"]) != norm(r["hdr_comment"] or "") and \
                    (same_name[norm(r["name"])] > 1 or norm(r["name"]) == "ice content"):
                vag += f" {{COMMENT: {r['pcomment'][:300]}}}"     # columns told apart only by their COMMENT (R2-70)
            add("measurement", {"measurement_id": ids.stable("msr", "sample", sid, var, "value", src, r["loc"], loc),
                                "sample_id": sid, "variable_code": var,
                                "variable_as_given": vag,
                                "statistic": stat, "value_as_given": pv["value_as_given"], "unit_as_given": unit_given,
                                "value_num": pv["value_num"], "value_low": pv["value_low"], "value_high": pv["value_high"],
                                "value_text": pv["value_text"], "censoring": pv["censoring"],
                                "detection_limit": pv["detection_limit"], "is_derived": derived, "derivation": derivation,
                                "source_id": src,
                                "source_locator": r["loc"], "occurrence_id": occ, "method_id": mid,
                                "digitised_from_figure": 0, "qc_flag": qc_flag, "qc_note": qc_note, **pre})
            n_meas += 1
    for (sid, key, cond), s in series.items():
        r = s["r"]
        sieve_s = key == "sieve"
        ser_id = ids.stable("ser", sid, src, key, *cond)
        note = "; ".join(f"{cols[j]}={v}" for j, v in zip(cond_cols, cond) if v)
        add("series", {"series_id": ser_id, "sample_id": sid,
                       "series_kind": "sieve_passing_curve" if sieve_s else "incubation_time_series",
                       "x_variable": "grain_diameter" if sieve_s else "days_of_incubation",
                       "x_unit": "um" if sieve_s else (time_col["unit"] or "day"),
                       "y_variable": s["var"], "y_unit": r["unit"] or "unitless",
                       # a title 'Cumulative CO2 release ...' (970422) also makes the series cumulative (R4, 2026-10-24)
                       "is_cumulative": 1 if sieve_s or re.search(r"\bcum", norm(r["name"] + " " + r["abbr"])) or
                       (not sieve_s and re.search(r"\bcumulative\b", norm(title))) else 0,
                       "method_id": s["mid"], "source_id": src,
                       "source_locator": ("size columns '<x' (percent finer)" if sieve_s else
                                          f'{r["loc"]} against column "{time_col["col"]}"') +
                                         f"; rows #{min(s['rows'])}-#{max(s['rows'])}",
                       "note": (f"conditions: {note}; " if note else "") + f"variable as given: {r['name']} ({r['abbr']})"
                               + ("" if sieve_s else " (time-varying column of an incubation table, adapter rule)")})
        pts = sorted(((x, v, rr) for x, v, rr in s["pts"] if parse.parse_value(v)["value_num"] is not None),
                     key=lambda p_: (p_[0] is None, p_[0] or 0))
        skipped[(pid, r["col"], "series point not a plain number (kept out of series_point)")] += len(s["pts"]) - len(pts)
        for k, (x, v, rr) in enumerate(pts, 1):
            add("series_point", {"series_id": ser_id, "seq": k, "x": x, "y": parse.parse_value(v)["value_num"],
                                 "y_as_given": v + (f" ({rr['col']})" if sieve_s else "")})
    skipped_keys = [k for k, v in skipped.items() if v == 0]
    for k in skipped_keys:
        del skipped[k]
    if parent_links:
        b["_parent_links"] = dict(parent_links)   # popped by main() before validation; applied after the load (authors' decision 2c)
    if not _r6.get("trial"):
        b.pop("_r6_rows", None)
    return b, n_meas, local_reg


_TWIN_CACHE = {}


def twin_assertions(pid, b, mapping, rules, canon):
    """(R6 2026-10-29, FIXES_R6 P9) same_as identity assertions from the samples of this bundle to those of the dataset it re-publishes
    (TWIN_DATASETS; written by the later of the two in load order). The other dataset is rebuilt here, read-only, for its sample ids,
    labels, depths and values. -> (assertions, {sample id: (other sample id, other material)})"""
    out, mat_of = [], {}
    for first, later, how in TWIN_DATASETS:
        if pid != later or not (RAW / first / "data.tab").exists():
            continue
        if first not in _TWIN_CACHE:
            ob, _, _ = build_bundle(first, mapping, rules, canon, Counter(), Counter(), {})
            _TWIN_CACHE[first] = ob or {}
        ob = _TWIN_CACHE[first]
        if not ob:
            continue
        osf = {f["sf_id"]: f for f in ob.get("sampling_feature", [])}
        mine_sf = {f["sf_id"]: f for f in b.get("sampling_feature", [])}

        def facts(bb):
            vals, dep = defaultdict(dict), {}
            for m in bb.get("measurement", []):
                if m["statistic"] == "value" and m["value_num"] is not None:
                    vals[m["sample_id"]].setdefault(m["variable_code"], (m["value_num"], m["value_as_given"]))
            for p in bb.get("position", []):
                if p["axis"] == "depth_below_surface":
                    f = {"m": 1, "cm": 0.01, "mm": 0.001}.get(p["unit"], 1)
                    dep[p["sample_id"]] = tuple(None if v is None else round(v * f, 4) for v in (p["top"], p["bottom"], p["value"]))
            return vals, dep
        ov, od = facts(ob)
        mv, md = facts(b)
        omat = {s["sample_id"]: s["material_type_code"] for s in ob.get("sample", [])}
        olab = defaultdict(list)
        for s in ob.get("sample", []):
            if s.get("label"):
                olab[norm(s["label"])].append(s)

        def agree(a, b_, codes):
            """the shared variables of two samples agree at the coarser printed precision; -> (n shared, all agree)"""
            sh = [c for c in codes if c in a and c in b_]
            ok = all(abs(a[c][0] - b_[c][0]) <= 10 ** -min(parse.decimals_of(a[c][1]), parse.decimals_of(b_[c][1])) + 1e-9 for c in sh)
            return len(sh), ok
        for s in b.get("sample", []):
            hits = []
            if how == "label" and s.get("label"):
                for o in olab.get(norm(s["label"]), []):
                    n_, ok = agree(mv[s["sample_id"]], ov[o["sample_id"]], WATER_ISO)
                    if ok:
                        hits.append((o["sample_id"], "certain" if n_ else "probable",
                                     [f"label_match:{s['label']}"] + ([f"value_fingerprint_agrees:{n_} water isotope values"] if n_ else
                                                                      ["no shared values to compare"])))
            elif how == "depth":
                for o in ob.get("sample", []):
                    if o["sf_id"] != s["sf_id"] or s["sample_id"] not in md or o["sample_id"] not in od:
                        continue
                    t1 = next((v for v in md[s["sample_id"]] if v is not None), None)
                    t2 = next((v for v in od[o["sample_id"]] if v is not None), None)
                    n_, ok = agree(mv[s["sample_id"]], ov[o["sample_id"]], IONS)
                    if t1 is not None and t2 is not None and abs(t1 - t2) <= 0.005 and n_ >= 3 and ok:
                        hits.append((o["sample_id"], "certain", [f"same_feature_and_top_depth:{t1:g} m", f"value_fingerprint_agrees:{n_} ions"]))
            elif how == "values":
                f1 = mine_sf.get(s["sf_id"])
                d1 = md.get(s["sample_id"])
                for o in ob.get("sample", []):
                    f2, d2 = osf.get(o["sf_id"]), od.get(o["sample_id"])
                    if not (f1 and f2 and d1 and d2) or abs(f1["lat"] - f2["lat"]) > 0.1 or abs(f1["lon"] - f2["lon"]) > 0.1:
                        continue
                    z, (t2, b2) = next((v for v in d1 if v is not None), None), d2[:2]
                    if z is None or t2 is None or b2 is None or not (t2 - 0.0005 <= z < b2 - 0.0005):
                        continue
                    n_, ok = agree(mv[s["sample_id"]], ov[o["sample_id"]], ("dry_bulk_density", "total_carbon", "total_nitrogen"))
                    if n_ >= 2 and ok:
                        hits.append((o["sample_id"], "probable", [f"depth_{z:g}_m_inside_{t2:g}-{b2:g}_m", f"value_fingerprint_agrees:{n_} of "
                                                                  "DBD/TC/TN", "points_within_0.1_deg"]))
            for osid, conf, ev in hits[:1]:
                out.append({"assertion_id": ids.stable("asr", "sample", s["sample_id"], osid, "same_as"), "entity_kind": "sample",
                            "a_id": s["sample_id"], "b_id": osid, "relation": "same_as", "confidence": conf,
                            "evidence": json.dumps(ev + [f"twin_datasets:{later}~{first}"], ensure_ascii=False),
                            "conflict_note": None, "asserted_by": "rule:pangaea_adapter_r6_twins", "asserted_on": R6_DATE})
                mat_of[s["sample_id"]] = (osid, omat.get(osid), first)
    return out, mat_of


def apply_parent_links(con, links):
    """authors' decision 2c (2026-10-24): an ice / meltwater / pore-water sample published under the Sample ID of a sediment or peat sample
    (sample_for) becomes that sample's child: parent_sample_id, sample_kind 'subsample'. Its own depth and elevation positions are
    dropped where the parent has the same axis: v_sample_position gives the child the parent's (position_inherited = 1), and the
    feature's depth profile (linkage) does not count one depth twice; what the child's dataset printed stays in the sample note
    and in the occurrence. links: child -> (parent, dataset). Run after every bundle is loaded, before loader.finalize."""
    n = Counter()
    for child, (parent, pid) in sorted(links.items()):
        ch = con.execute("SELECT sf_id, parent_sample_id, note FROM sample WHERE sample_id = ?", (child,)).fetchone()
        pa = con.execute("SELECT sf_id, parent_sample_id, label FROM sample WHERE sample_id = ?", (parent,)).fetchone()
        if child == parent or not ch or not pa or ch[1] or pa[1] or ch[0] != pa[0] or \
                con.execute("SELECT 1 FROM sample WHERE parent_sample_id = ?", (child,)).fetchone():
            n["not_linked"] += 1
            continue
        par_axes = {r[0] for r in con.execute("SELECT DISTINCT axis FROM position WHERE sample_id = ?", (parent,))}
        own = con.execute("SELECT position_id, axis, value, top, bottom, unit FROM position WHERE sample_id = ? AND axis IN "
                          "('depth_below_surface', 'elevation_asl')", (child,)).fetchall()
        drop = [p for p in own if p[1] in par_axes]
        given = "; ".join(f"{a} {v if v is not None else f'{t}-{b}'} {u}" for _, a, v, t, b, u in drop)
        for p in drop:
            con.execute("DELETE FROM position WHERE position_id = ?", (p[0],))
        note = (f"child of sample {parent} ({pa[2]!r}): ice / water record published under the Sample ID of a sediment or peat "
                f"sample (PI decision 2c, 2026-10-24; linked while loading PANGAEA {pid})" +
                (f"; position inherited from the parent, own position as given: {given}" if drop else ""))
        con.execute("UPDATE sample SET parent_sample_id = ?, sample_kind = 'subsample', preparation_as_given = ?, "
                    "note = COALESCE(note || ' | ', '') || ? WHERE sample_id = ?",
                    (parent, "ice, meltwater or pore water of the parent sample (same Sample ID in the source datasets)", note, child))
        n["children"] += 1
        n["positions_inherited"] += bool(drop)
    return dict(n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--db", default=str(DB), help="database to (re)create; default the live db/psdb.gpkg")
    ap.add_argument("--only", default="", help="comma-separated PANGAEA dataset ids (test runs)")
    ap.add_argument("--out", default="", help="summary/bundle folder; default hpc/out + $DATA/bundles/pangaea for the "
                                              "live db, <db folder>/out for any other db")
    a = ap.parse_args()
    db = Path(a.db)
    out, bundles = (OUT, BUNDLES) if db.resolve() == DB.resolve() and not a.out else \
        (Path(a.out or db.parent / "out"), Path(a.out or db.parent / "out") / "bundles")
    for p in (out, bundles, db.parent):
        p.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()  # derived and recomputable: rebuilt from the raw files on every run
    (mapping, rules), unmapped, skipped = load_mapping(), Counter(), Counter()
    con = loader.create_db(db)
    canon = dict(con.execute("SELECT code, canonical_unit FROM vocab_term WHERE slot='variable'").fetchall())
    known = {t: set() for t in validator.PK}          # cached ids: avoids re-reading the whole db per bundle
    vocab = loader.vocab_of(con)
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    pids = sorted(p.name for p in RAW.iterdir() if (p / "data.tab").exists())
    if a.only:
        only = {x.strip() for x in a.only.split(",") if x.strip()}
        pids = [p for p in pids if p in only]
    if a.limit:
        pids = pids[:a.limit]
    stats, rejected, joined, superseded, registry, t0 = Counter(), {}, Counter(), {}, {}, time.time()
    links = {}                                        # child sample -> (parent sample, dataset that made the link): authors' decision 2c
    for k, pid in enumerate(pids, 1):
        try:
            b, n, reg = build_bundle(pid, mapping, rules, canon, unmapped, skipped, registry)
        except Exception as e:  # unreadable file: log and continue
            rejected[pid] = f"build: {type(e).__name__}: {e}"[:300]
            stats["build_failed"] += 1
            continue
        if b is None:
            superseded[pid] = n
            stats["superseded_skipped"] += 1
            continue
        if not b.get("measurement") and not b.get("series"):
            stats["no_mapped_measurements"] += 1
            continue
        for t, pk in (("site", "site_id"), ("sampling_feature", "sf_id"), ("sample", "sample_id"), ("position", "position_id"),
                      ("method", "method_id")):
            rows = b.get(t, [])
            b[t] = [r for r in rows if r[pk] not in known[t]]
            joined[t] += len(rows) - len(b[t])
        plinks = b.pop("_parent_links", {})
        if b.get("identity_assertion"):
            # (verification round 6, 2026-10-29) a same_as assertion to a sample the other dataset did not load (rejected, superseded, other id) is dropped, so
            # that it cannot reject this bundle
            have = known["sample"] | {s["sample_id"] for s in b.get("sample", [])}
            keep = [a for a in b["identity_assertion"] if a["a_id"] in have and a["b_id"] in have and a["assertion_id"] not in
                    known["identity_assertion"]]
            stats["twin_assertions_dropped"] += len(b["identity_assertion"]) - len(keep)
            b["identity_assertion"] = keep
        (bundles / f"{pid}.json").write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
        try:
            loader.load_bundle(con, b)
            con.commit()
            for t, pk in validator.PK.items():
                known[t].update(r[pk] for r in b.get(t, []))
            registry.update(reg)          # label/depth samples of a LOADED bundle only
            for ch, par in plinks.items():
                links.setdefault(ch, (par, pid))
            stats["loaded"] += 1
            stats["measurements"] += n
        except (loader.BundleRejected, sqlite3.Error) as e:   # db constraints are a last line of defence
            rejected[pid] = f"{type(e).__name__}: {e}"[:600]
            stats["rejected"] += 1
            con.rollback()
        if k % 100 == 0:
            print(k, dict(stats), f"{time.time() - t0:.0f} s", flush=True)
    child_stats = apply_parent_links(con, links)
    con.commit()
    loader.finalize(con)
    q = lambda s: con.execute(s).fetchone()[0]
    summary = {"datasets_with_data": len(pids), "stats": dict(stats), "child_samples": child_stats,
               "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in
                             ("site", "sampling_feature", "sample", "measurement", "occurrence", "source", "series",
                              "series_point")},
               "rows_joined_to_existing": dict(joined),
               "superseded_skipped": superseded,
               "samples_in_2plus_datasets": q("SELECT COUNT(*) FROM (SELECT entity_id FROM occurrence WHERE entity_kind='sample' "
                                              "GROUP BY entity_id HAVING COUNT(DISTINCT source_id) > 1)"),
               # the same, with a child (ice / pore water of a sediment sample) counted as its parent (authors' decision 2c)
               "physical_samples_in_2plus_datasets": q(
                   "SELECT COUNT(*) FROM (SELECT COALESCE(s.parent_sample_id, s.sample_id) FROM occurrence o JOIN sample s ON "
                   "s.sample_id = o.entity_id WHERE o.entity_kind='sample' GROUP BY 1 HAVING COUNT(DISTINCT o.source_id) > 1)"),
               "measurements_by_variable": dict(con.execute("SELECT variable_code, COUNT(*) FROM measurement GROUP BY 1 "
                                                            "ORDER BY 2 DESC LIMIT 40").fetchall()),
               "unmapped_parameter_columns": len(unmapped), "unmapped_values": sum(unmapped.values()),
               "top_unmapped": [[n, c, v] for (n, c), v in unmapped.most_common(40)],
               "skipped_values_by_reason": dict(Counter(r.split(":")[0] if r.startswith("skipped by rule") else
                                                        re.sub(r"'.*?'", "'x'", r) for (_, _, r) in skipped.elements())),
               "rejected_examples": dict(list(rejected.items())[:15]), "seconds": round(time.time() - t0)}
    with open(out / "unmapped_parameters.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pangaea_parameter_name", "column", "values"])
        w.writerows([[n, c, v] for (n, c), v in unmapped.most_common()])
    with open(out / "skipped_parameters.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dataset", "column", "reason", "values"])
        w.writerows([[p, c, r, v] for (p, c, r), v in sorted(skipped.items())])
    (out / "summary_pangaea_adapter.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "rejected_pangaea.json").write_text(json.dumps(rejected, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("stats", "db_counts", "samples_in_2plus_datasets", "unmapped_values", "seconds")}, indent=1))


if __name__ == "__main__":
    main()
