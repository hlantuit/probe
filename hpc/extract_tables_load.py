"""Stage 3 of hpc/extract_tables.py: tables + verified mappings -> record bundles (CPU, no model).

Every number comes from a table cell, copied by code. The mapping only says which column is what. Per document:
  source        DOI (an existing source row with that DOI wins), citation, licence_code publisher_copyright, licence_note
  site          named locality; coordinates read by code from the cited sentence, from a coordinates table of the same document,
                from lat/lon columns, or from hpc/extract_site_coordinates.csv (kept by a person). No coordinates -> the table is
                NOT loaded (site.lat/lon are NOT NULL in the schema) and is listed in extract_tables_unplaced.csv
  sampling_feature  one per core / profile / site name found in the feature column (else one per table)
  sample        one per row (label from the id column; key = label, else depth, else row); the same label in two tables of one
                paper is one sample
  position      depth below surface (or the axis the mapping states), unit as verified; top > bottom is never loaded
  measurement   value_as_given = the cell as printed; parse_value reads the number; locator "p<page> table <t> row <r> col <c>"
  occurrence    one per sample row with every non-empty cell of the row as printed (extra_as_given)
Mass basis is never assumed: gravimetric water / ice content and bulk density take the basis the document states (a verified
quote); unstated -> ice_content_unspecified / bulk_density_unspecified with a qc_note; water content has no unspecified
variable, so an unstated basis keeps the column verbatim in extra_as_given and tallies it.
Duplicates: when the paper's DOI is linked to a dataset that is already in the database (DataCite 'IsSupplementTo' etc.,
inventory repository_dois, or the DOI in a source citation), a row that matches an existing sample (label + depth, or values)
gets an occurrence on that sample and an identity assertion (same_as, occurrence level), and its values are NOT loaded again.
A different feature or depth disqualifies a candidate; when only label and depth agree and the numbers contradict, it is another
sample; when feature, label and depth agree but a number differs, the match is kept and the difference is the assertion's
conflict_note (the paper's row stays complete in the occurrence's extra_as_given). A row of a group WITHOUT coordinates that matches an
existing sample needs no place of its own (the sample has one): it is matched, the rest of the group is listed as unplaced.
The matched sample must be in the target database itself (foreign keys): with --ref-db another database is only READ for the check and
such matches are ignored and counted.
"""
import csv
import fnmatch
import json
import math
import random
import re
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

from extract_tables_common import (VERSION, coordinate_from_cell, detect_comma_decimal, find_coordinate_pairs, guess_printed_unit, jdump, norm_number,
                                   psdb, radius_m, safe_name, squash, unit_class, unit_compatible, utm_frame, utm_pair_from_cells, ws)
from extract_tables_llm import (AGGREGATE_LABELS, AXES, CATEGORICAL, FEATURE_KINDS, TextIndex, rejection_key, validate_mapping)

TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = "rule:extract_tables"
PLAIN = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
LABEL_PLACE_M = 100.0       # radius convention for a feature placed at the place its label names ('H044 US SW' -> H044)
# rows of guideline or reference values, not samples (Abakumov 2023: 'ПДК/ОДК*' permissible limits, 'Фон**' background), 2026-10-14
REFERENCE_LABELS = re.compile(r"^\s*(?:пдк|одк|фон|кларк|background\s+(?:value|level|concentration)s?|mpc|guideline\s+values?|reference\s+values?)(?![а-яa-z])",
                              re.I)
MIN_ABS_LAT = 25.0         # no permafrost sample of this database lies within 25 deg of the equator: such 'coordinates' are codes (bzpm:0802 had 0/0 and 2/3)
# corrections a person made to a model's table mapping, "doc_id|table_id" -> fields that replace the model's (2026-10-15)
_OVR = Path(__file__).resolve().parent / "extract_mapping_overrides.json"
MAPPING_OVERRIDES = {k: v for k, v in json.load(open(_OVR, encoding="utf-8")).items() if not k.startswith("_")} if _OVR.exists() else {}
# override fields that are not fields of the model's mapping (read by the load step itself, 2026-10-16): verdicts a person gives, the scope of
# the table, rules for row ranges (scope, material), places for row ranges read from named cells, a stated depth zero point
OVERRIDE_EXTRA = {"verify", "scope", "rows", "row_sites", "depth_offset", "basis_cols", "label_scope",
                  "duplicate_of", "depth_axis", "label_depth", "column_vars", "unit_cols", "depth_unit", "positions"}     # round 2 (2026-10-20)
# (source-complete review, 2026-10-27) the person-kept rules of the load side, hpc/literature_load_rules.csv: doc (doc_id or DOI), table (table_id or a glob,
# '*' = the whole document), field, value (JSON), why. They are merged into the document's overrides (override_for), so that the existing
# override fields (scope, label_scope, column_vars, derived_cols ...) apply, plus the fields of the source-complete review:
#   sc_row_scope  [{rx, scope}]          scope of the rows whose joined text matches (a water-type cell, a profile name)
#   sc_place      [{rx, place}]          rows whose label (or feature) matches belong to this place of the document (its coordinates table)
#   sc_point      [{rx, lat, lon, unc, name, quote, page}]   features whose label (or site name) matches lie at this published point
#   sc_radius     [{rx, unc}]            the place the document gives is an area point: the radius covers the area (rx '' = every feature)
#   sc_link       [source_id, ...]       datasets already in the database that publish this document's samples (duplicates are linked)
#   sc_unit_head  [{head, unit}]         a unit the document states for a column whose heading prints none (methods, another table)
SC_FIELDS = {"sc_row_scope", "sc_place", "sc_point", "sc_radius", "sc_link", "sc_unit_head"}
# (verification round 6, 2026-10-29) person fields of the round-6 builder (extract_tables.DocBuilderR6) that hpc/literature_load_rules.csv may hold as well
SC_FIELDS |= {"r6_alias", "r6_form", "r6_fixed_position", "r6_basis_note"}
OVERRIDE_EXTRA |= SC_FIELDS
_SC_RULES_PATH = Path(__file__).resolve().parent / "literature_load_rules.csv"
_LIT_LICENCES_PATH = Path(__file__).resolve().parent / "data" / "literature_licences.csv"
_LIT_LICENCES = None


def literature_licences(path=_LIT_LICENCES_PATH):
    """hpc/data/literature_licences.csv -> {doi (lower case): (licence_code, evidence)}: articles whose own licence is open"""
    global _LIT_LICENCES
    if _LIT_LICENCES is None:
        _LIT_LICENCES = {}
        if path.exists():
            for r in csv.DictReader(open(path, encoding="utf-8")):
                _LIT_LICENCES[r["doi"].strip().lower()] = (r["licence_code"].strip(), r["evidence"].strip())
    return _LIT_LICENCES


def load_sc_rules(path=_SC_RULES_PATH):
    """hpc/literature_load_rules.csv -> [(doc, table glob, field, value, why)]; a row whose value is not JSON is refused loudly."""
    out = []
    p = Path(path)
    if not p.exists():
        return out
    with open(p, encoding="utf-8-sig", newline="") as f:
        for n, r in enumerate(csv.DictReader(f), start=2):
            doc = (r.get("doc") or "").strip()
            if not doc or doc.startswith("#"):
                continue
            try:
                val = json.loads(r["value"])
            except (KeyError, ValueError) as e:
                raise SystemExit(f"{p} line {n}: value is not JSON ({e})")
            out.append((doc.lower(), (r.get("table") or "*").strip() or "*", r["field"].strip(), val, (r.get("why") or "").strip()))
    return out


SC_RULES = load_sc_rules()


def merge_override(base, extra):
    """Two override dicts: lists are joined, dicts merged (the second wins per key), a scalar of the first is kept."""
    out = dict(base or {})
    for k, v in (extra or {}).items():
        if k not in out:
            out[k] = v
        elif isinstance(out[k], list) and isinstance(v, list):
            out[k] = out[k] + v
        elif isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = {**out[k], **v}
    return out

# ---------------------------------------------------------------------------------------------------------------
# units, ranges, basis
# ---------------------------------------------------------------------------------------------------------------
_U = str.maketrans({"−": "-", "–": "-", "—": "-", "µ": "u", "μ": "u", "·": "", "⋅": "", "^": "", " ": "",
                    " ": "", "⁻": "-", "¹": "1", "²": "2", "³": "3"})
UNIT_CANON = {
    "%": ("percent", 1.0), "wt%": ("percent", 1.0), "wt.%": ("percent", 1.0), "%wt": ("percent", 1.0), "mass%": ("percent", 1.0),
    "vol%": ("percent", 1.0), "%vol": ("percent", 1.0), "g/cm3": ("g_per_cm3", 1.0), "gcm-3": ("g_per_cm3", 1.0), "g/cc": ("g_per_cm3", 1.0),
    "kg/m3": ("g_per_cm3", 0.001), "kgm-3": ("g_per_cm3", 0.001), "mg/l": ("mg_per_L", 1.0), "mgl-1": ("mg_per_L", 1.0),
    "ug/l": ("ug_per_L", 1.0), "ugl-1": ("ug_per_L", 1.0), "ug/g": ("ug_per_g", 1.0), "ugg-1": ("ug_per_g", 1.0), "mg/kg": ("ug_per_g", 1.0),
    "mgkg-1": ("ug_per_g", 1.0), "ng/g": ("ng_per_g", 1.0), "nggg-1": ("ng_per_g", 1.0), "ug/kg": ("ng_per_g", 1.0), "ugkg-1": ("ng_per_g", 1.0),
    "mg/g": ("mg_per_g", 1.0), "mgg-1": ("mg_per_g", 1.0), "‰": ("permil", 1.0), "permil": ("permil", 1.0),
    "‰vpdb": ("permil_VPDB", 1.0), "‰pdb": ("permil_VPDB", 1.0), "‰vsmow": ("permil_VSMOW", 1.0), "‰smow": ("permil_VSMOW", 1.0),
    "us/cm": ("uS_per_cm", 1.0), "uscm-1": ("uS_per_cm", 1.0), "ms/cm": ("uS_per_cm", 1000.0), "ms/m": ("uS_per_cm", 10.0),
    "°c": ("degC", 1.0), "degc": ("degC", 1.0), "ph": ("pH", 1.0), "yrbp": ("yr_BP", 1.0), "yearsbp": ("yr_BP", 1.0), "ybp": ("yr_BP", 1.0),
    "calyrbp": ("cal_yr_BP", 1.0), "calbp": ("cal_yr_BP", 1.0), "g/kg": ("g_per_kg", 1.0), "ppt": ("g_per_kg", 1.0),
    # (R6 2026-10-29, literature_687, Mahony 2015 'cal yrs BP'): calendar years, never the 14C yr_BP
    "calyrsbp": ("cal_yr_BP", 1.0), "calyearsbp": ("cal_yr_BP", 1.0), "calibratedyrbp": ("cal_yr_BP", 1.0), "calibratedyearsbp": ("cal_yr_BP", 1.0),
    # (R7 2026-10-29, fixcheck_016/017, Semenov 2020 'PO43- mkg/L'): 'mkg' is the transliterated Russian 'мкг', a microgram
    "mkg/l": ("ug_per_L", 1.0), "mkgl-1": ("ug_per_L", 1.0), "mkg/dm3": ("ug_per_L", 1.0), "мкг/л": ("ug_per_L", 1.0), "мкг/дм3": ("ug_per_L", 1.0),
    "calibratedyrsbp": ("cal_yr_BP", 1.0), "cal.yrbp": ("cal_yr_BP", 1.0), "cal.yrsbp": ("cal_yr_BP", 1.0), "cal.bp": ("cal_yr_BP", 1.0),
    "um": ("um", 1.0), "mm": ("um", 1000.0), "m": ("m", 1.0), "cm": ("m", 0.01),
    # (source-complete review, 2026-10-27) a conventional 14C age printed under '14C years' (Vonk 2017 Table 1) is in 14C yr BP by definition
    "14cyears": ("yr_BP", 1.0), "14cyrs": ("yr_BP", 1.0), "14cyr": ("yr_BP", 1.0), "14cyearsbp": ("yr_BP", 1.0), "14cyrbp": ("yr_BP", 1.0),
    "14cyrsbp": ("yr_BP", 1.0),
    # (source-complete review, 2026-10-27, literature_028) mass-specific magnetic susceptibility: the canonical scale is 10^-6 m3/kg (PANGAEA); 10^-8 is x0.01
    "10-8m3/kg": ("1e-6_m3_per_kg", 0.01), "10-8m3kg-1": ("1e-6_m3_per_kg", 0.01), "10-6m3/kg": ("1e-6_m3_per_kg", 1.0),
    "10-6m3kg-1": ("1e-6_m3_per_kg", 1.0), "10e-8m3/kg": ("1e-6_m3_per_kg", 0.01), "×10-8m3/kg": ("1e-6_m3_per_kg", 0.01)}

RANGES = {   # canonical unit: (lo, hi); a value outside is loaded and flagged, never changed
    "ice_content_gravimetric": (0, 3000), "ice_content_unspecified": (0, 3000), "ice_content_volumetric": (0, 100),
    "excess_ice_content": (0, 100), "visible_ice_content": (0, 100), "water_content_gravimetric_dry": (0, 3000),
    "water_content_gravimetric_wet": (0, 100), "water_content_volumetric": (0, 100), "dry_bulk_density": (0.02, 2.8),
    "wet_bulk_density": (0.2, 3.2), "bulk_density_unspecified": (0.02, 3.2), "frozen_bulk_density": (0.2, 3.2),
    "sand_fraction": (0, 100), "silt_fraction": (0, 100), "clay_fraction": (0, 100), "gravel_fraction": (0, 100),
    "total_carbon": (0, 100), "total_organic_carbon": (0, 100), "total_inorganic_carbon": (0, 15), "total_nitrogen": (0, 6),
    "toc_tn_ratio_mass": (1, 200), "loss_on_ignition": (0, 100), "organic_matter_content": (0, 100), "d13c_toc": (-50, -5),
    "d15n_bulk": (-20, 25), "d18o_water": (-60, 10), "d2h_water": (-480, 60), "d_excess": (-60, 60), "ph_water": (2, 12),
    "ph_sediment": (2, 12), "electrical_conductivity_water": (0, 300000), "sample_temperature": (-45, 35), "porosity": (0, 100),
    "specific_gravity": (1.5, 3.5), "grain_density": (1.5, 3.5), "radiocarbon_age": (-100, 60000), "calibrated_age": (-100, 60000),
    "f14c": (0, 1.6), "osl_age": (0, 1500000), "liquid_limit": (0, 300), "plastic_limit": (0, 200), "unfrozen_water_fraction": (0, 100),
    "salinity": (0, 400), "calcium_carbonate": (0, 100)}
RANGE_UNIT = {"ice_content_gravimetric": "percent", "ice_content_unspecified": "percent", "ice_content_volumetric": "percent",
              "excess_ice_content": "percent", "visible_ice_content": "percent", "water_content_gravimetric_dry": "percent",
              "water_content_gravimetric_wet": "percent", "water_content_volumetric": "percent", "sand_fraction": "percent",
              "silt_fraction": "percent", "clay_fraction": "percent", "gravel_fraction": "percent", "total_carbon": "percent",
              "total_organic_carbon": "percent", "total_inorganic_carbon": "percent", "total_nitrogen": "percent",
              "loss_on_ignition": "percent", "organic_matter_content": "percent", "porosity": "percent",
              "unfrozen_water_fraction": "percent", "calcium_carbonate": "percent", "dry_bulk_density": "g_per_cm3",
              "wet_bulk_density": "g_per_cm3", "bulk_density_unspecified": "g_per_cm3", "frozen_bulk_density": "g_per_cm3"}
WATER_BY_BASIS = {"dry": "water_content_gravimetric_dry", "wet": "water_content_gravimetric_wet", "total": "water_content_gravimetric_wet",
                  "volume": "water_content_volumetric"}
ICE_BY_BASIS = {"dry": "ice_content_gravimetric", "volume": "ice_content_volumetric"}
DENS_BY_BASIS = {"dry": "dry_bulk_density", "wet": "wet_bulk_density", "total": "wet_bulk_density"}
WATER_VARS = {"water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_volumetric"}
ICE_VARS = {"ice_content_gravimetric", "ice_content_unspecified", "ice_content_volumetric"}
DENS_VARS = {"dry_bulk_density", "wet_bulk_density", "bulk_density_unspecified"}
FIXED_DRY = {"total_organic_carbon", "total_carbon", "total_nitrogen", "loss_on_ignition", "organic_matter_content", "hg_total",
             "element_concentration", "total_sulfur", "calcium_carbonate", "total_inorganic_carbon"}
GRAIN = ("sand_fraction", "silt_fraction", "clay_fraction", "gravel_fraction")


def unit_norm_of(unit):
    """(unit code, factor, note) for a unit as printed, or None. Exact conversions only."""
    if not unit:
        return None
    key = unit.strip().lower().translate(_U).replace("°", "°")
    key = re.sub(r"[()\[\]]", "", key)
    hit = UNIT_CANON.get(key)
    if hit:
        return hit[0], hit[1], "identity" if hit[1] == 1.0 else f"x{hit[1]:g}"
    return None


# exact conversions to the canonical unit of a variable (a pure change of scale, no assumption)
CONV = {("ug_per_L", "mg_per_L"): 0.001, ("mg_per_L", "ug_per_L"): 1000.0, ("ng_per_g", "ug_per_g"): 0.001, ("ug_per_g", "ng_per_g"): 1000.0,
        ("mg_per_g", "ug_per_g"): 1000.0, ("ug_per_g", "mg_per_g"): 0.001, ("ng_per_g", "mg_per_g"): 1e-6, ("mg_per_g", "ng_per_g"): 1e6,
        # (R6 2026-10-29, literature_589/636, Liebmann 2024 'Clay [mg g−1]', 'OC [mg g−1]'): a mass fraction in mg/g or g/kg is a percent / 10
        ("mg_per_g", "percent"): 0.1, ("g_per_kg", "percent"): 0.1}


# a basis printed in the column heading itself needs no quote from the text (2026-10-20, R2-51/64): 'Ice volume content (%)', 'Water content
# [vol.%]', 'vol.%' are volumetric; 'Dry Bulk Density (g/cm3)' is a dry bulk density (Leins 2019, R2-07)
_HEAD_VOLUME = re.compile(r"(?i)\bvol(?:ume|umetric)?\.?\s*-?\s*%|%\s*vol\b|[\[(]\s*vol\b|\b(?:ice|water|moisture)\s+volume\s+content|"
                          r"\bvolum(?:e|etric)\s+(?:ice|water|moisture)\s+content|\bvolumetric\b")
_HEAD_DRY_DENS = re.compile(r"(?i)\bdry\s+(?:bulk\s+)?density\b|\bdry\s+BD\b")
_HEAD_WET_DENS = re.compile(r"(?i)\bwet\s+(?:bulk\s+)?density\b")


def heading_basis(var, head):
    """The basis a heading prints for a water, ice or density column: 'volume', 'dry', 'wet', else None."""
    h = ws(head)
    if not h:
        return None
    if var in WATER_VARS | ICE_VARS | {"water_content_unspecified"} and _HEAD_VOLUME.search(h):
        return "volume"
    if var in DENS_VARS:
        if _HEAD_DRY_DENS.search(h):
            return "dry"
        if _HEAD_WET_DENS.search(h):
            return "wet"
    return None


def resolve_variable(var, basis, header_blob):
    """-> (final variable or None, note or None, reason_not_loaded or None). The basis is the VERIFIED one (a quote was found), else the one
    the heading prints (heading_basis)."""
    if basis is None:
        hb = heading_basis(var, header_blob)
        if hb:
            f, note, why = resolve_variable(var, hb, header_blob)
            return f, f"basis {hb} printed in the heading {ws(header_blob)[:60]!r}" + (f"; {note}" if note else ""), why
    if var in WATER_VARS or var == "water_content_unspecified":
        if basis in WATER_BY_BASIS:
            f = WATER_BY_BASIS[basis]
            return f, (None if f == var else f"variable set by the stated basis ({basis}); the mapping had {var}"), None
        return "water_content_unspecified", "basis not stated in the document: dry mass, wet mass or volume unknown (PI decision 12)", None
    if var in ICE_VARS:
        if basis in ICE_BY_BASIS:
            return ICE_BY_BASIS[basis], None, None
        note = "basis not stated in the document: dry mass, wet mass or volume unknown"
        if basis in ("wet", "total"):
            note = f"document states a {basis}-mass basis; the vocabulary has no wet-basis ice-content variable"
        return "ice_content_unspecified", note, None
    if var in DENS_VARS:
        if basis in DENS_BY_BASIS:
            return DENS_BY_BASIS[basis], None, None
        return "bulk_density_unspecified", "basis (dry, wet, frozen) not stated in the document", None
    if var in FIXED_DRY and basis in ("wet", "total", "volume"):
        return None, None, f"the document states a {basis} basis, the variable {var} is defined on dry mass"
    return var, None, None


_DASH_BETWEEN = re.compile(r"(?<=\d)\s*(?:[‐‑‒–—−-]|\bto\b|…)\s*(?=[\d.])")
_RANGE_ANY = re.compile(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)")
_APPROX_LEAD = re.compile(r"^(?:ca\.?|c\.|~|≈|около|ок\.)\s*", re.I)


def parse_depth_text(cell, comma=False):
    """Depth cell -> dict(top, bottom, value) via norm_number + parse_value; units after the number are ignored.
    2026-10-16 (audit F7): a range in parentheses ('(65-70)'), any dash or 'to' between the numbers ('6−12', '65‐70', '0,34–0,4'),
    'ca. 11', a decimal comma in a single cell, and a height interval written high-low ('17.0-16.5' m a.s.l.) are read; the order check of the
    position decides per axis whether such an interval is loaded."""
    from gidb import parse
    s = ws(cell)
    s = re.sub(r"^\((.*)\)$", r"\1", s).strip()                     # '(65-70)': the depth column of the Pumple theses
    approx = bool(_APPROX_LEAD.match(s))
    s = _APPROX_LEAD.sub("", s)
    s = re.sub(r"\s*(?:cm|mm|m|ft|см|м)\.?\s*$", "", s, flags=re.I)
    s = _DASH_BETWEEN.sub("-", s)
    if not comma and re.fullmatch(r"\d+,\d{1,2}(?:-\d+,\d{1,2})?", s):   # '0,34-0,4', '5,5': a decimal comma (never 3 digits: thousands)
        comma = True
    if comma:
        s = re.sub(r"(\d),(\d)", r"\1.\2", s)
    m = _RANGE_ANY.fullmatch(s)
    if m:                                                           # a from-to pair; the order is checked against the axis later
        return {"top": float(m.group(1)), "bottom": float(m.group(2)), "value": None}
    n = norm_number(s, comma_decimal=comma)
    if n["kind"] != "value":
        return None
    pv = parse.parse_value(n["text"])
    if pv["censoring"] == "range" and pv["value_low"] is not None:
        return {"top": pv["value_low"], "bottom": pv["value_high"], "value": None}
    if pv["value_num"] is not None and pv["censoring"] in ("none", "approx"):
        return {"top": None, "bottom": None, "value": pv["value_num"], **({"approx": True} if approx else {})}
    return None


def sigma_of(text):
    """'1-sigma' / '2-sigma' when a heading or caption prints the confidence level of a range ('1-σ', '2σ', '1 sigma', '68 %', '95.4 %'),
    else None (both printed: None). (source-complete review, 2026-10-27)"""
    s = ws(text)
    one = re.search(r"(?i)(?<![\d.])1\s*[-‐]?\s*(?:σ|sigma|s\.?d\.?)(?![a-z])|\b68(?:\.\d)?\s*%", s)
    two = re.search(r"(?i)(?<![\d.])2\s*[-‐]?\s*(?:σ|sigma|s\.?d\.?)(?![a-z])|\b95(?:\.\d)?\s*%", s)
    return "1-sigma" if one and not two else ("2-sigma" if two and not one else None)


# ---------------------------------------------------------------------------------------------------------------
# (source-complete review, 2026-10-27) number forms of the literature tables that norm_number (extract_tables_common) does not read: the cell is rewritten to a
# form it reads, and the rewrite is noted on the value. Ages only where the form is ambiguous elsewhere.
# ---------------------------------------------------------------------------------------------------------------
AGE_VARS = {"radiocarbon_age", "calibrated_age", "radiocarbon_age_error", "age_unspecified", "osl_age", "irsl_age"}
_SPACED_SIGN = re.compile(r"^\s*([-−–‒])\s+(\d+(?:[.,]\d+)?)\s*$")                     # '− 0.3' (Liebmann 2024)
_GROUP = re.compile(r"(?<![\d.,])(\d{1,3})(?:[   ](\d{3}))+(?![\d])")                      # '11 350', '2 040'
_PERIOD_THOUS_PM = re.compile(r"^\s*(\d{1,3})\.(\d{3})\s*(±|\+/-|\+-)\s*(\d[\d\s]*)\s*$")      # '45.200 ± 1100' (Vasil'chuk 2001)
_ASYM = re.compile(r"^\s*([<>]?\s*\d[\d\s,.]*?)\s*\+\s*(\d[\d\s,.]*?)\s*/?\s*[-−–]\s*(\d[\d\s,.]*?)\s*$")   # '24910 +540/-500'
_MODERN = re.compile(r"(?i)^\s*([<>])?\s*(?:modern|recent|rezent|современн\w*)\s*$")


_OCR_DIGIT = str.maketrans({"S": "5", "s": "5", "O": "0", "o": "0", "l": "1", "I": "1"})
_OCR_NUMBER = re.compile(r"[-‐−–]?\s*[\dSsOolI]+[.,][\dSsOolI]+|[\dSsOolI]+\s*[-‐−–]\s*[\dSsOolI]+\.?")


def ocr_digits(g):
    """(R6 2026-10-29, GSC Paper 85-11, a typewritten scan read by Tesseract) a number in which the OCR read 5 as S, 0 as O, 1 as l or I
    ('-22.s', '-27.S', '2S0-260', 'lS0-160', '-30.l') -> (repaired text, note) or (g, None). Only cells that are a number or a from-to pair
    apart from those letters, with at least one digit, are repaired; a word is never touched."""
    if not g or not re.search(r"\d", g) or not re.search(r"[SsOolI]", g) or not _OCR_NUMBER.fullmatch(g):
        return g, None
    r = g.translate(_OCR_DIGIT).rstrip(".")
    return r, f"OCR text {g!r} read as {r!r} (S = 5, O = 0, l / I = 1 in the typewritten scan)"


def sc_cell(cell, var, unit=None, ocr=False):
    """-> (cell to read, [notes], extra) for one measurement cell. extra: {'unc': larger of an asymmetric +a/-b} or {'modern': '<' | ''}."""
    s, notes, extra = cell or "", [], {}
    g = ws(s)
    if ocr:                                                         # (verification round 6, 2026-10-29) letters for digits in an OCR table
        r, why = ocr_digits(g)
        if why:
            return r, [why], extra
    m = _SPACED_SIGN.match(g)
    if m:
        return f"-{m.group(2)}", [f"printed {g!r}: a minus sign separated from its number"], extra
    if re.match(r"^\s*[∼〜～]\s*\d", g):                             # '∼1.60' (CRREL SR 90-1): the tilde 'approximately', never a minus
        return re.sub(r"^\s*[∼〜～]\s*", "~", g), [f"printed {g!r}: approximate"], extra
    if var not in AGE_VARS:
        return s, notes, extra
    if re.search(r"(?i)\bk(?:a|yr)\b", unit or ""):
        return s, notes, extra                                  # ages in ka: a comma or period is a decimal mark
    m = _MODERN.match(g)
    if m and var in ("radiocarbon_age", "calibrated_age"):
        extra["modern"] = m.group(1) or ""
        return s, [f"printed {g!r}: younger than the 14C reference year (modern); no number"], extra
    m = _PERIOD_THOUS_PM.match(g)
    if m and float(m.group(4).replace(" ", "")) >= 100:
        s2 = f"{m.group(1)}{m.group(2)} ± {m.group(4).replace(' ', '')}"
        return s2, [f"printed {g!r}: the period is a thousands separator (its uncertainty {m.group(4)} shows the scale)"], extra
    m = _ASYM.match(g)
    if m:
        v, a, b = (re.sub(r"[\s,]", "", x) for x in m.groups())
        try:
            hi = max(float(a), float(b))
        except ValueError:
            hi = None
        if hi is not None:
            extra["unc"] = f"{hi:g}"
            return v, [f"printed {g!r}: asymmetric uncertainty +{a}/-{b}; the larger one is stored"], extra
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+\s*[-–—−]\s*\d{1,3}(?:,\d{3})+", g):              # '33,691-34,683': a calibrated range
        return re.sub(r",", "", g), [f"printed {g!r}: commas are thousands separators of a calibrated range"], extra
    s2 = _GROUP.sub(lambda mm: re.sub(r"[   ]", "", mm.group(0)), g)
    if s2 != g:
        return s2, [f"printed {g!r}: spaces between digit groups are thousands separators"], extra
    return s, notes, extra


# ---------------------------------------------------------------------------------------------------------------
# repairs of a stored mapping, from the stored cells (2026-10-16, audit F7: no re-extraction needed for these)
#   merged-cell copies   pdfplumber repeats a merged cell in every slot it spans; on the other rows the value sits in one slot only. A mapping
#                        that points at a copy slot loses every second row (Pumple: dD, label and depth of half the samples) -> the full slot
#   data rows in header  the model counted the first data row(s) as headings (continuation pages, 'header_rows [1, 2]' over one heading row):
#                        the heading became 'd18O (permil) -20.75' and the first sample was lost -> those rows are data again
#   no heading at all    a page whose table continues the previous page's table without repeating its headings -> the first page's mapping
#   positions            depth, height and altitude columns found by their printed heading and unit (the mapping often had none, the verifier
#                        rejects heights by design, a unit was not verified); heights a.s.l. are elevations, heights in a section heights above base
# ---------------------------------------------------------------------------------------------------------------
_DATE_CELL = re.compile(r"^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}$|^\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4}$")


def _shape(s):
    """Shape of a label: digits -> 9, letters -> a, runs collapsed ('BH12F-74-1-1top' -> 'a9a-9-9-9a')."""
    s = re.sub(r"\d+", "9", ws(s).casefold())
    return re.sub(r"[^\W\d_]+", "a", s)


def _is_value_cell(c):
    c = ws(c)
    return bool(c) and not _DATE_CELL.match(c) and norm_number(c)["kind"] == "value"


def shadow_columns(t):
    """{column: full column} (1-based) for the slots that only hold copies of a merged cell: every filled cell of the column equals the cell of a
    neighbouring column (within two) in the same row, and that neighbour is filled on more rows. Only for tables with merged cells."""
    cells = t.get("cells") or []
    if not t.get("merged") or not cells:
        return {}
    nc = len(cells[0])
    filled = [sum(1 for row in cells if ws(row[c])) for c in range(nc)]
    out = {}
    for c in range(nc):
        if not filled[c]:
            continue
        best = None
        for j in (c - 1, c + 1, c - 2, c + 2):
            if not 0 <= j < nc or filled[j] <= filled[c]:
                continue
            if sum(1 for row in cells if ws(row[c]) and ws(row[c]) == ws(row[j])) == filled[c] >= 2:
                if best is None or filled[j] > filled[best]:
                    best = j
        if best is not None:
            out[c + 1] = best + 1
    for k in list(out):                                 # a copy of a copy -> the full column
        v, seen = out[k], {k}
        while v in out and v not in seen:
            seen.add(v)
            v = out[v]
        out[k] = v
    return out


def _col(x):
    """A column number of the model's answer (4, '4', 'C4'), else None."""
    try:
        return int(re.sub(r"^[Cc]", "", str(x).strip())) if x is not None and not isinstance(x, bool) else None
    except ValueError:
        return None


def remap_mapping(m, cmap):
    """The model's mapping with every column number that points at a merged-cell copy moved to its full column. -> (mapping, n moved, n dropped)
    A measurement column that lands on a column already mapped is dropped (the copies of one merged cell are one column)."""
    if not cmap:
        return m, 0, 0
    m = json.loads(json.dumps(m))
    moved = dropped = 0

    def mv(x):
        nonlocal moved
        c = _col(x)
        if c in cmap:
            moved += 1
            return cmap[c]
        return x
    for k in ("id_col", "feature_col", "lat_col", "lon_col"):
        if m.get(k) is not None:
            m[k] = mv(m[k])
    if isinstance(m.get("fill_down_cols"), list):
        m["fill_down_cols"] = sorted({mv(x) for x in m["fill_down_cols"] if _col(x)}, key=lambda x: _col(x) or 0)
    if isinstance(m.get("depth"), dict):
        for k in ("top_col", "bottom_col", "value_col"):
            if m["depth"].get(k) is not None:
                m["depth"][k] = mv(m["depth"][k])
    if isinstance(m.get("columns"), list):
        out, seen = [], set()
        for e in m["columns"]:
            if not isinstance(e, dict):
                continue
            e = dict(e, col=mv(e.get("col")))
            c = _col(e["col"])
            if c in seen:
                dropped += 1
                continue
            seen.add(c)
            out.append(e)
        m["columns"] = out
    return m, moved, dropped


def remap_verify(ver, cmap):
    """Verdicts are keyed by column number: move them with their column (the first verdict per column wins)."""
    if not cmap or not isinstance(ver, dict):
        return ver
    out = {}
    for k, v in ver.items():
        c = _col(k)
        nk = str(cmap.get(c, c)) if c is not None else k
        out.setdefault(nk, v)
    return out


def repair_header_rows(m, t):
    """-> (header rows, rows given back to the data). A trailing heading row is a data row when it looks like the data rows below it: its id cell
    has the shape of the data rows' id cells (or, without an id column, its depth cell reads as a depth) and most measurement columns hold numbers
    there, as they do in the data rows. Heading rows of sieve sizes, years or detection limits do not pass (their id cell is a heading word)."""
    cells = t.get("cells") or []
    nr = len(cells)
    hr = sorted({h for h in (_col(x) for x in (m.get("header_rows") or [])) if h and 1 <= h <= nr})
    if not hr:
        return hr, []
    nc = len(cells[0])
    idc = _col(m.get("id_col"))
    idc = idc if idc and 1 <= idc <= nc else None
    d = m.get("depth") if isinstance(m.get("depth"), dict) else {}
    dc = next((c for c in (_col(d.get(k)) for k in ("value_col", "top_col", "bottom_col")) if c and 1 <= c <= nc), None)
    vcols = [c for c in (_col(e.get("col")) for e in (m.get("columns") or []) if isinstance(e, dict)) if c and 1 <= c <= nc and c not in (idc, dc)]
    if not vcols:
        return hr, []
    removed = []
    while hr:
        h = hr[-1]
        data = [r for r in range(nr) if (r + 1) not in set(hr)]
        if len(data) < 2:
            break
        row = cells[h - 1]
        if len(hr) > 1 and is_title_row(row) and not any(_is_value_cell(row[c - 1]) for c in vcols):
            hr.pop()                                       # a section title under the headings (BzPM 489/550: 'Mak-1; 73.6074 N ...'): it names the
            removed.append(h)                              # profile of the rows below, it is no part of any column's heading
            continue
        numeric_cols = [c for c in vcols if sum(1 for r in data if _is_value_cell(cells[r][c - 1])) >= 0.6 * max(1, sum(1 for r in data if ws(cells[r][c - 1])))]
        if not numeric_cols or (idc is None and dc is None):
            break
        n_val = sum(1 for c in numeric_cols if _is_value_cell(row[c - 1]))
        n_filled = sum(1 for c in numeric_cols if norm_number(row[c - 1])["kind"] not in ("missing",))      # '-' and 'n.d.' cells say nothing
        if n_val < max(1, 0.6 * n_filled):
            break
        if idc is not None:
            lab = ws(row[idc - 1])
            shapes = Counter(_shape(cells[r][idc - 1]) for r in data if ws(cells[r][idc - 1]))
            if not lab or AGGREGATE_LABELS.match(lab) or shapes.get(_shape(lab), 0) < 1 or re.search(r"(?i)sample|number|label|\bno\.?$|\bid\b|depth|detection|limit|blank|standard", lab):
                break
        else:
            if parse_depth_text(row[dc - 1]) is None:
                break
        hr.pop()
        removed.append(h)
    return hr, sorted(removed)


def heading_of(cells, hr, c):
    """The printed heading of column c (1-based): the cells of the heading rows only, repeats of a spanning cell once."""
    parts = []
    for h in hr:
        if h - 1 < len(cells) and c - 1 < len(cells[h - 1]):
            v = ws(cells[h - 1][c - 1])
            if v and (not parts or parts[-1] != v):
                parts.append(v)
    return " ".join(parts)


_PURE_NUM = re.compile(r"^[‐‑−–-]?\d+[.,]\d+$")


def heading_is_data(head):
    """True when a 'heading' is data: a number or a run of numbers and missing-value marks ('-20.75', '7.5 NA 5.4 7.3'), or a heading with two or
    more decimal numbers in it ('dC13 [permil vs. VPDB] -25.88 NA -25.96', 'SOC wt.% 0.82 0.66'): data rows were read as the heading."""
    toks = [x for x in re.split(r"[\s/;]+", ws(head)) if x]
    if not toks:
        return False
    num = sum(1 for x in toks if _is_value_cell(x) or re.fullmatch(r"[‐‑−-]?\d+(?:[.,]\d+)?", x))
    miss = sum(1 for x in toks if x.casefold() in ("na", "nm", "nd", "n.d.", "-", "–", "—", "n/a"))
    return (num >= 1 and num + miss == len(toks)) or sum(1 for x in toks if _PURE_NUM.match(x)) >= 2


def is_title_row(row, min_len=12):
    """A row that is one text spanning the table or standing alone in its first cell (a section title: 'Mak-1; 73.6074 N, 117.189 E;
    12.08.2003', 'LOG', 'Precipitation'): every filled cell holds the same text, of min_len characters or more, and it is no number."""
    vals = [ws(x) for x in row if ws(x)]
    if not vals or len(set(vals)) != 1 or len(vals[0]) < min_len or _is_value_cell(vals[0]):
        return False
    return len(vals) >= 2 or ws(row[0]) == vals[0]


# position headings: what the column measures and in which unit (a heading must name both; nothing is assumed)
_POS_EXCLUDE = re.compile(r"(?i)water\s*depth|depth\s+of\s+(?:the\s+)?(?:water|lake|sea|snow|thaw|borehole|hole|well|pit|core|frost|permafrost)|"
                          r"глубин\w*\s+(?:воды|озера|моря|скважин|протаивани|сезонн)|snow|thaw\s*depth|active[\s-]*layer|\bALT\b|"
                          r"max(?:imum)?\.?\s*depth|total\s+depth|hole\s+depth|depth\s+to\b|borehole\s+depth|thickness|мощност|core\s+length|length|"
                          r"boulder|валун|width|ширин|station|corrected\s+for\s+elevation|tree|vegetation|"
                          r"height\s+of\s+(?:the\s+)?(?:wedge|ice|boulder|tree|plant|sample|mound|palsa|bank|cliff|scarp|headwall)|"
                          r"(?:frost|permafrost)\s+table|water\s+level|уров\w*\s+вод|\bslope\b|gradient")
_POS_ELEV = re.compile(r"(?i)a\.?\s?s\.?\s?l\.?|\basl\b|above\s+(?:mean\s+)?sea|altitude|elevation|\belev\b|\bн\.?\s?у\.?\s?м|"
                       r"абс\w*\.?\s*(?:высот|отм)|absolute\s+height|над\s+уровнем\s+моря")
_POS_HAB = re.compile(r"(?i)a\.?\s?r\.?\s?l\.?|above\s+(?:the\s+)?(?:river|water|lake|base|beach|bottom)|height\s+in\s+(?:the\s+)?section|"
                      r"над\s+урез\w*|\bheight\b|\bhigth\b|высот")
_POS_DEPTH = re.compile(r"(?i)depth|глубин|tiefe|teufe|cm[\s-]?b?gl\b|below\s+(?:the\s+)?(?:ground|surface)|\bb\.?g\.?s\.?\b|\bbgs\b|интервал\s+отбора")
_POS_UNIT = re.compile(r"(?<![A-Za-zА-Яа-я])(cm|mm|m|ft|CM|MM|FT|\(M\)|см|мм|м)(?![A-Za-zА-Яа-я])")


def classify_position_heading(head):
    """-> (axis, unit or None) for a heading that names a sample position, else None. 'Height (m asl)' is an elevation, 'Height in section (m)'
    and 'height [m a.r.l.]' heights above a base, 'Depth, m' / 'cm-gl' a depth below the surface. A water depth, a thickness, a borehole depth,
    the height of a boulder are not sample positions."""
    h = ws(head)
    if not h or _POS_EXCLUDE.search(h):
        return None
    if _POS_ELEV.search(h):
        axis = "elevation_asl"
    elif _POS_DEPTH.search(h):
        axis = "depth_below_surface"
    elif _POS_HAB.search(h):
        axis = "height_above_base"
    else:
        return None
    m = _POS_UNIT.search(re.sub(r"(?i)\bcm[\s-]?b?gl\b", "cm", h))
    unit = {"см": "cm", "мм": "mm", "м": "m", "(M)": "m"}.get(m.group(1), m.group(1).lower()) if m else None
    return axis, unit


def split_position_heading(head):
    """A heading that names two positions in one cell: 'Height (asl)/ depth (m)' -> two parts split at '/', 'Depth, m (absolute height, m,
    a.s.l.)' -> the outer text and the bracketed one. -> [(axis, unit, how)] in the order of the parts of a cell, or [] for a simple heading."""
    h = ws(head)
    if "/" in h:
        parts = [p for p in h.split("/") if p.strip()]
        if len(parts) == 2:
            cl = [classify_position_heading(p) for p in parts]
            if all(cl) and cl[0][0] != cl[1][0]:
                unit = next((u for _, u in cl if u), None)
                return [(a, u or unit, "slash") for a, u in cl]
    m = re.fullmatch(r"(.*?)\((.*)\)\s*", h)
    if m and m.group(1).strip() and re.search(r"(?i)depth|height|altitude|elevation|глубин|высот", m.group(2)):   # '(m asl)' is a unit, not a position
        a, b = classify_position_heading(m.group(1)), classify_position_heading(m.group(2))
        if a and b and a[0] != b[0]:
            unit = a[1] or b[1]
            return [(a[0], a[1] or unit, "paren"), (b[0], b[1] or unit, "paren")]
    return []


def position_part(cell, how, i):
    """Part i of a cell that holds two positions ('21.4/0.6', '27.4 (306.6)')."""
    s = ws(cell)
    if how == "slash":
        p = s.split("/")
        return p[i] if len(p) == 2 else ""
    m = re.fullmatch(r"(.*?)\((.*)\)\s*", s)
    if not m:
        return s if i == 0 else ""
    return m.group(1) if i == 0 else m.group(2)


def position_tail(cell):
    """The position at the end of a cell that also names something else ('T7, 125-150', 'USI 1 / 40-50 cm'): (text, unit printed in the cell)."""
    m = re.search(r"([\d.,]+\s*[‐‑‒–—−-]\s*[\d.,]+|[\d.,]+)\s*(cm|mm|m|см|м)?\s*$", ws(cell))
    if not m:                                           # or at its start: '110-119 silt' (a depth cell merged with the material cell, GSC 85-11)
        m = re.match(r"\s*([\d.,]+\s*[‐‑‒–—−-]\s*[\d.,]+|[\d.,]+)\s*(cm|mm|m|см|м)?(?=\s+[^\W\d_])", ws(cell))
    if not m:
        return None, None
    return m.group(1), ({"см": "cm", "м": "m"}.get(m.group(2), m.group(2)) if m.group(2) else None)


_LABEL_RANGE = re.compile(r"\((\d+(?:\.\d+)?)\s*[‐‑‒–—−-]\s*(\d+(?:\.\d+)?)\)\s*$")
# a depth interval at the end of a sample label, after a space, '_' or '/' ('Bbg 19 4.2-4.4', 'GD-1_0.66-0.67', 'PG 2108 34-34.5 cm'); without a
# unit in the label both numbers need decimals, so that ids ('BH12-193', '1006-03', '15-M-11') are never read as depths (2026-10-20, R2-32/108)
_LABEL_TAIL = re.compile(r"(?:^|[\s_/])(\d+(?:[.,]\d+)?)\s*[‐‑‒–—−-]\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|m)?\.?\s*$")
_DASHES_ALL = re.compile(r"[‐‑‒–—−]")
_UNIT_M = {"m": 1.0, "cm": 0.01, "mm": 0.001, "ft": 0.3048}
# a sieve class as a column heading ('>425um (%)', '<45um (%)'): one class of a full distribution, not the whole sand or silt fraction (R2-06)
_SIEVE = re.compile(r"(?:[<>]=?|≥|≤)\s*\d+(?:[.,]\d+)?\s*(?:µm|μm|um|mm)(?![A-Za-z])")
_FRACTION_WORD = re.compile(r"(?i)\b(sand|silt|clay|gravel)\b")
# the unit of an age printed in the heading without brackets ('14C age BP', 'Cal yrs. BP', 'Calibrated age BP', R2-63): kept as printed
_AGE_UNIT = re.compile(r"(?<![A-Za-z])((?:cal(?:ibrated)?\.?\s+)?(?:(?:yrs?|years?|a|ka|kyr)\.?\s+)?(?:cal\.?\s+)?BP)(?![A-Za-z])", re.I)
_LUMINESCENCE = re.compile(r"(?i)^\s*(?:(?P<ir>IRSL|p-?IRIR\w*|IR-?RF)|TL|OSL|thermo-?luminescence|optically\s+stimulated\s+luminescence)\s*$")
_METHOD_HEAD = re.compile(r"(?i)type\s+of\s+(?:analysis|dating|age)|dating\s+method|^\s*method\s*$")
# two numbers in one extracted cell ('21.44 3.49'): two printed cells merged by the extraction (Eickmeyer 2013 Table 2.2, R2-104)
_TWO_NUM = re.compile(r"\s*([-−–]?\d+(?:[.,]\d+)?)\s+([-−–]?\d+(?:[.,]\d+)?)\s*")
_DITTO = re.compile(r"^\s*(?:\"|〃|”|“|''|ditto|do\.?|-\s*\"\s*-)\s*$", re.I)
# the OCR of a ditto mark in a column that also prints real ones: 'n', 'u', '11', and (R7 2026-10-29, fixcheck_000-003, GSC 85-11 Table 2.5
# HER 4 'F Centre', 'O', 'Q' and HER 5A) 'If', 'II', 'lf', 'n-'
_DITTO_OCR = re.compile(r"^(?:n|u|11|[Il1]f|II|ll|It|tt)-?$")
# 'n.d. = not determined' in a footnote: a missing value, not a value below detection (Liebmann 2024 Table 1, R2-81)
_ND_NOT_DETERMINED = re.compile(r"(?i)\bn\.?\s?d\.?\s*(?:[=:–—-]|means|stands\s+for)?\s*,?\s*(?:not\s+(?:determined|measured|analy[sz]ed|available)|no\s+data)")
_ZERO_POINT = re.compile(r"(?i)zero\s*point")
_ZERO_AT = re.compile(r"(?i)zero\s*point.{0,120}?\bat\s+(\d+(?:\.\d+)?)\s*(cm|m)\b(?:\s+depth)?|zero\s*point.{0,80}?\((\d+(?:\.\d+)?)\s*(cm|m)\s+thick\)")


# ---------------------------------------------------------------------------------------------------------------
# bundle + runner (same conventions as hpc/compilations_adapter.py and hpc/canada_adapter.py)
# ---------------------------------------------------------------------------------------------------------------
class Bundle:
    def __init__(self, bid, description, shape, notes):
        from gidb import validator
        self.validator = validator
        self.d = {"bundle_id": bid, "description": description[:300], "shape": shape, "curation_notes": list(notes)}
        self.seen = defaultdict(set)

    def add(self, table, row):
        pk = self.validator.PK.get(table)
        if pk:
            if row[pk] in self.seen[table]:
                return False
            self.seen[table].add(row[pk])
        self.d.setdefault(table, []).append(row)
        return True

    def n(self, table):
        return len(self.d.get(table, []))

    def qc(self, kind, eid, rule, msg, severity="warning"):
        from gidb import ids
        return self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid, "rule": rule,
                                     "severity": severity, "message": msg, "status": "open", "raised_by": RAISED_BY, "raised_on": TODAY})


def existing_ids(con, table, pk, candidates):
    out = set()
    for i in range(0, len(candidates), 500):
        chunk = candidates[i:i + 500]
        out.update(r[0] for r in con.execute(f"SELECT {pk} FROM {table} WHERE {pk} IN ({','.join('?' * len(chunk))})", chunk))
    return out


# ---------------------------------------------------------------------------------------------------------------
# duplicates against the existing database
# ---------------------------------------------------------------------------------------------------------------
# (source-complete review, 2026-10-27) Cyrillic and Greek letters that look like Latin ones, as the text layers print field numbers ('С12' for 'C12', 'ЕР-941555'
# for 'EP-941555'): compared as Latin
_HOMO = str.maketrans("АВСЕНІЈКМОРЅТХУаеіјорсхуԁԛԜΑΒΕΖΗΙΚΜΝΟΡΤΥΧονρ", "ABCEHIJKMOPSTXYaeijopcxydqWABEZHIKMNOPTYXovp")


def norm_homoglyphs(s):
    return (s or "").translate(_HOMO)


def _norm_label(s):
    """Comparison form of a sample label: homoglyphs to Latin, then letters and digits only ('YuV-16S/ 25' = 'YuV-16S/25'; source-complete review, 2026-10-27)."""
    return squash(norm_homoglyphs(s))


def find_linked_sources(con, doi, links):
    """Source ids of datasets already in the database that are linked to this paper's DOI: a DataCite relation (harvest_literature/data/
    datacite_links.csv) whose dataset is a source, or a PANGAEA source whose citation names the paper's DOI ('Supplement to: ...')."""
    out = set()
    if not doi or con is None:
        return out
    for d in {x.lower() for x in links.get(doi, [])}:
        for r in con.execute("SELECT source_id FROM source WHERE lower(doi)=?", (d,)):
            out.add(r[0])
    for r in con.execute("SELECT source_id FROM source WHERE doi IS NOT NULL AND lower(doi) LIKE '10.1594/pangaea.%' AND lower(citation) LIKE ?",
                         (f"%{doi}%",)):
        out.add(r[0])
    return out


class SampleCache:
    """The samples of every dataset that a paper is linked to, read ONCE for all papers (occurrence has no index on source_id, so one
    scan per paper would be slow): {source_id: {sample_id: dict(occ, label, feat, depth (m), values {variable: [numbers]})}}."""

    def __init__(self, con):
        self.con = con
        self.by_src = {}

    def prefetch(self, source_ids):
        con = self.con
        todo = sorted(s for s in source_ids if s not in self.by_src)
        for i in range(0, len(todo), 200):
            ch = todo[i:i + 200]
            for s in ch:
                self.by_src[s] = {}
            rows = con.execute(f"""SELECT o.source_id, o.occurrence_id, o.entity_id, o.label_as_given, s.label, sf.label_as_given
                                   FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id AND o.entity_kind = 'sample'
                                   JOIN sampling_feature sf ON sf.sf_id = s.sf_id WHERE o.source_id IN ({','.join('?' * len(ch))})""", ch).fetchall()
            where = defaultdict(list)                      # sample_id -> sources it occurs in
            for src, occ, sid, lab_g, lab, feat in rows:
                self.by_src[src].setdefault(sid, {"occ": occ, "label": lab_g or lab or "", "feat": feat or "", "depth": None, "values": {}})
                where[sid].append(src)
            sids = list(where)
            for j in range(0, len(sids), 800):
                sc = sids[j:j + 800]
                ph = ",".join("?" * len(sc))
                for sid, top, bot, val, unit in con.execute(
                        f"SELECT sample_id, top, bottom, value, unit FROM position WHERE axis='depth_below_surface' AND sample_id IN ({ph})", sc):
                    f = {"m": 1.0, "cm": 0.01, "mm": 0.001}.get(unit, 1.0)
                    lo = top if top is not None else val
                    hi = bot if bot is not None else val
                    for src in where[sid]:
                        self.by_src[src][sid]["depth"] = (None if lo is None else lo * f, None if hi is None else hi * f)
                for (sid,) in con.execute(f"SELECT DISTINCT sample_id FROM position WHERE sample_id IN ({ph})", sc):
                    for src in where[sid]:              # (verification round 6, 2026-10-29) a sample with any position at all (depth, height, elevation)
                        self.by_src[src][sid]["has_pos"] = True
                for sid, var, v, vn, un in con.execute(
                        f"SELECT sample_id, variable_code, value_num, value_norm, unit_norm FROM measurement WHERE sample_id IN ({ph})", sc):
                    for src in where[sid]:
                        if v is None:                  # (source-complete review, 2026-10-27) a censored or text value: the variable is there, no number
                            self.by_src[src][sid].setdefault("vars_any", set()).add(var)
                            continue
                        self.by_src[src][sid]["values"].setdefault(var, []).append(v)
                        if vn is not None and vn != v:  # the value in its canonical unit too (an age in ka is compared in yr)
                            self.by_src[src][sid]["values"][var].append(vn)


class LinkedIndex:
    """Samples of datasets that are already in the database and linked to this paper's DOI (from a SampleCache)."""

    def __init__(self, cache, sources):
        self.sources = set(sources)
        self.by_label = defaultdict(list)
        self.by_depth = defaultdict(list)
        self.values = defaultdict(dict)               # sample_id -> {variable: [value_num]}
        self.occ = {}                                 # sample_id -> occurrence_id (first occurrence in a linked source)
        self.vars_any = defaultdict(set)              # sample_id -> variables held without a number (censored, text; source-complete review, 2026-10-27)
        self.has_pos = set()                          # (verification round 6, 2026-10-29) samples with a position of any axis in the database
        self.relaxed_feature = False                  # (R6) set for datasets a person links (sc_link): see sc_linked
        self.n_samples = 0
        seen = set()
        for src in sorted(self.sources):
            for sid, d in cache.by_src.get(src, {}).items():
                self.occ.setdefault(sid, d["occ"])
                if d.get("has_pos") or d.get("depth"):
                    self.has_pos.add(sid)
                self.vars_any[sid] |= d.get("vars_any") or set()
                for var, vs in d["values"].items():
                    self.values[sid].setdefault(var, []).extend(vs)
                if sid in seen:
                    continue
                seen.add(sid)
                dep = d["depth"]
                self.by_label[_norm_label(d["label"])].append((sid, d["feat"], dep))
                if dep and dep[0] is not None:
                    self.by_depth[(round(dep[0], 3), round(dep[1] if dep[1] is not None else dep[0], 3))].append((sid, d["feat"]))
        self.n_samples = len(seen)

    def _same_values(self, sid, values):
        """Number of variables whose value in the paper equals the dataset's value to the precision the paper prints."""
        same = 0
        for var, (v, dec) in values.items():
            tol = 0.5 * 10 ** (-dec) + 1e-9
            for w in self.values.get(sid, {}).get(var, []):
                if v is not None and w is not None and abs(v - w) <= tol:
                    same += 1
                    break
        return same

    def _conflicts(self, sid, values):
        """Variables that the paper and the dataset both have for this sample and whose numbers differ by more than the printed precision."""
        out = []
        for var, (v, dec) in values.items():
            ws_ = [w for w in self.values.get(sid, {}).get(var, []) if w is not None]
            if v is not None and ws_ and all(abs(v - w) > 0.5 * 10 ** (-dec) + 1e-9 for w in ws_):
                out.append((var, v, ws_[0]))
        return out

    def match(self, label, feature, depth_m, values):
        """An existing sample of a linked dataset that is this row. -> (sample_id, confidence, evidence, conflict note) or None.
        values = {variable: (number, decimals printed)}; depth_m = (top, bottom) in metres or None; feature = the feature the TABLE names
        (None when it names none: then a label that repeats in several profiles is told apart by its depth and its numbers).
        A different feature or a different depth DISQUALIFIES a candidate (a wrong merge would put values on the wrong sample), and so does a
        candidate whose every shared number contradicts the paper when feature and depth do not both confirm it; if feature, label and depth
        agree but numbers differ, the match is kept and the difference goes into the assertion's conflict_note.
        Accepted: probable (label + depth, label + feature + value, or two equal values at the same depth) and certain."""
        def depth_equal(a, b):
            return (abs(a[0] - b[0]) <= 0.005 and abs((a[1] if a[1] is not None else a[0]) - (b[1] if b[1] is not None else b[0])) <= 0.005)

        best = None
        cands = self.by_label.get(_norm_label(label), []) if label else []
        # (source-complete review, 2026-10-27, Vasil'chuk 2019/2001/Kotelny, Morgenstern 2012) a field number that only ONE sample of the linked datasets carries is
        # that sample whatever the paper calls the feature ('K2-9' on 'K2-5 (Table 3-1)' vs 'Lena2009_K2'): the feature then does not
        # disqualify, but at least one number must agree and none may contradict
        unique = len(cands) == 1 and len(_norm_label(label)) >= 3 and bool(re.search(r"[a-z]", _norm_label(label))) \
            and bool(re.search(r"\d", _norm_label(label)))
        for sid, feat, dep in cands:
            ev = ["label_match"]
            if feature and feat:
                fa, fb = squash(norm_homoglyphs(feature)), squash(norm_homoglyphs(feat))
                if fa == fb or fa in fb or fb in fa:
                    ev.append("feature_match")
                elif unique and self._same_values(sid, values) and not self._conflicts(sid, values):
                    ev.append("unique_field_number")
                else:
                    continue                                   # same label in another core or profile: a different sample
            elif unique and not feature:
                ev.append("unique_field_number")
            if depth_m and dep and depth_m[0] is not None and dep[0] is not None:
                if depth_equal(depth_m, dep):
                    ev.append("depth_match")
                else:
                    continue
            same = self._same_values(sid, values)
            if same:
                ev.append(f"value_match:{same}")
            strong = "depth_match" in ev or (("feature_match" in ev or "unique_field_number" in ev) and same)
            if not strong:
                continue
            note = None
            if not same:
                diff = self._conflicts(sid, values)
                if diff:
                    if not ("feature_match" in ev and "depth_match" in ev):
                        continue                               # only a label (and a depth) agree and the numbers contradict: another sample
                    note = "values differ from the dataset (paper vs dataset): " + "; ".join(f"{v_} {a:g} vs {b:g}" for v_, a, b in diff[:4])
            conf = "certain" if ("depth_match" in ev and same) else "probable"
            score = (conf == "certain", note is None, len(ev), same)
            if best is None or score > best[0]:
                best = (score, sid, ev, conf, note)
        if best:
            return best[1], best[3], best[2], best[4]
        if depth_m and depth_m[0] is not None and len(values) >= 2:        # no usable label: the same depth and two equal values
            key = (round(depth_m[0], 3), round(depth_m[1] if depth_m[1] is not None else depth_m[0], 3))
            for sid, feat in self.by_depth.get(key, []):
                if feature and feat and not (squash(feature) in squash(feat) or squash(feat) in squash(feature)) and not self.relaxed_feature:
                    continue
                same = self._same_values(sid, values)
                if same >= 2:
                    return sid, "probable", ["depth_match", f"value_match:{same}"], None
        return None


def load_links(path):
    """{paper doi: [dataset dois]} from harvest_literature/data/datacite_links.csv (relation IsSupplementTo / IsReferencedBy / ...)."""
    out = defaultdict(list)
    p = Path(path)
    if not p.exists():
        return out
    with open(p, encoding="utf-8-sig", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            rel = (r.get("relation") or "")
            a, b = (r.get("dataset_doi") or "").strip().lower(), (r.get("related_doi") or "").strip().lower()
            if not a or not b:
                continue
            if rel in ("IsSupplementTo", "IsReferencedBy", "IsDescribedBy", "IsCitedBy", "IsSupplementedBy", "References", "IsPartOf",
                       "IsDerivedFrom", "IsSourceOf"):
                out[b].append(a)
            elif rel in ("Supplements", "IsSupplementedBy"):
                out[b].append(a)
    return out


# ---------------------------------------------------------------------------------------------------------------
# the document builder
# ---------------------------------------------------------------------------------------------------------------
SOURCE_TYPE = {"autoreferat": "thesis", "monograph": "report", "article": "journal_article", "journalarticle": "journal_article", "review": "journal_article", "preprint": "journal_article",
               "journal-article": "journal_article", "dissertation": "thesis", "thesis": "thesis", "report": "report",
               "book-chapter": "book_chapter", "bookchapter": "book_chapter", "book": "book_chapter", "conference-paper": "other",
               "proceedings-article": "other"}


def citation_of(meta):
    au = [a.strip() for a in (meta.get("authors") or "").split(";") if a.strip()]
    a = ", ".join(au[:3]) + (" et al." if len(au) > 3 else "")
    bits = [a or "Unknown author", f"({meta.get('year') or 'n.d.'})", ws(meta.get("title") or "Untitled") + ".", ws(meta.get("journal") or "")]
    if meta.get("doi"):
        bits.append(f"doi:{meta['doi']}")
    return " ".join(b for b in bits if b)[:2000]


class Ctx:
    """Counters and lists of one build run: everything the summary reports."""

    def __init__(self):
        c = Counter
        self.tables_found = self.tables_mapped = self.tables_sample_data = self.tables_continued = 0
        self.tables_loaded = self.tables_unplaced = self.tables_no_loadable_column = self.tables_no_data_rows = 0
        self.site_tables = 0
        self.tables_without_mapping, self.mappings_rejected, self.claims_rejected, self.table_types = c(), c(), c(), c()
        self.tables_filtered = c()
        self.cols_kept_verbatim, self.rows_skipped, self.flags, self.cells_not_numeric = c(), c(), c(), c()
        self.qa_flags, self.values_by_variable = c(), c()
        self.claim_examples, self.not_numeric_examples, self.unplaced, self.built_measurements, self.qa_flag_rows = [], [], [], [], []
        self.cells_missing = self.rows_unplaced = self.rows_matched_existing = self.values_already_in_linked_dataset = self.rows_matched_conflict = 0
        self.internal_errors = []                                    # tables whose validation or build raised: a bug to look at, never silent
        self.columns_dropped_by_verifier, self.mappings_corrected = c(), c()
        self.columns_verified_yes = self.columns_verified_close = self.columns_unverified = self.tables_placed_by_sample_label = self.rows_placed_by_sample_label = 0
        self.verifier_examples = []
        self.link_target, self.matches_not_in_target = None, 0      # link_target: the target database, set only when the duplicate check reads another one
        self.rows_loaded = self.positions = self.values_built = 0
        self.tables_ocr = self.values_from_ocr = self.values_text_table = self.qa_flagged_n = self.mappings_with_rejected_claim = 0
        self.known_extra = defaultdict(set)         # ids of EXISTING entities that bundles refer to
        self.gazetteer = {}
        self.columns_dropped_by_guard, self.positions_by_axis = c(), c()       # load-step repairs (2026-10-16)
        self.reextract = set()                      # (doc_id, table_id, page, why): tables whose headings the stored cells do not hold
        self.doc_md5 = {}                           # md5 of the document file -> (doc_id, doi): a byte-identical copy is loaded once (R2-65)


def load_gazetteer(path):
    """hpc/extract_site_coordinates.csv kept by a person: doc_id, site_name, lat, lon, uncertainty_m, basis_note.
    -> {(doc_id, squash(name)): dict(lat, lon, lat_s, lon_s, name, accuracy, unc, basis)}"""
    out = {}
    p = Path(path)
    if not p.exists():
        return out
    with open(p, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            try:
                lat, lon = float(r["lat"]), float(r["lon"])
                unc = float(r.get("uncertainty_m") or 0) or None
            except (KeyError, ValueError):
                continue
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or unc is None:
                continue
            out[(r["doc_id"].strip(), squash(r.get("site_name", "")))] = {
                "lat": lat, "lon": lon, "lat_s": str(r["lat"]).strip(), "lon_s": str(r["lon"]).strip(), "name": ws(r.get("site_name", "")),
                "accuracy": "place_name_only" if unc > 1000 else ("rounded_coordinates" if unc > 100 else "precise_method_unstated"),
                "unc": unc, "basis": "class_default_convention" if "convention" in (r.get("basis_note") or "").lower() else "stated_by_source"}
    return out


REVIEW_APPLY = ("document_table", "document_text", "document_figure")


def load_site_review(review_path, rows_path):
    """The coordinate review of the literature sites (agent E 2026-10-16: hpc/literature_site_corrections.csv) by table row
    (hpc/extract_site_corrections_rows.csv, written by 'extract_tables.py sitefix'): {(source_id, part, page, grid, row): review dict}."""
    out = {}
    rp, wp = Path(review_path), Path(rows_path)
    if not (rp.exists() and wp.exists()):
        return out
    with open(rp, encoding="utf-8-sig", newline="") as f:
        rev = {i + 2: r for i, r in enumerate(csv.DictReader(f))}
    with open(wp, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            v = rev.get(int(r["review_line"]))
            if v is None:
                continue
            v = dict(v, review_line=int(r["review_line"]))
            out[(r["source_id"], r["part"] or "", int(r["page"]) if r["page"] else None, int(r["grid"]), int(r["row"]))] = v
    return out


def review_place_name(v):
    """A place name for one place of a stored site that the review splits: its label ('Ebe-1 (Ebe-1-*)' -> 'Ebe-1', 'sample 12 (lake 12)' ->
    'lake 12'), else the stored name."""
    lab = ws(v.get("site_label_as_given") or "").split(";")[0].strip()
    m = re.match(r"(?i)^sample \S+\s*\((.+)\)$", lab)
    if m:
        return m.group(1)[:120]
    base = re.sub(r"\s*\(.*\)\s*$", "", lab).strip()
    return (base or ws(v.get("site_name_as_stored") or ""))[:120]


def _km(a, b, c, d):
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(min(1.0, h)))


def _sep_norm(s):
    """Lower case, every run of characters that are not letters or digits one space: 'GPH1 GW#1' -> 'gph1 gw 1', 'W02- SW' -> 'w02 sw'."""
    return re.sub(r"[\W_]+", " ", (s or "").casefold()).strip()


def table_text(t):
    """Caption, notes and preamble of a table as one string (the preamble is a list of lines in some extractions)."""
    parts = []
    for k in ("caption", "notes", "preamble"):
        v = t.get(k)
        parts.extend(str(x) for x in v) if isinstance(v, (list, tuple)) else parts.append(str(v or ""))
    return " ".join(parts)


class DocBuilder:
    def __init__(self, ctx, meta, tables_json, pages, mapping_recs):
        from gidb import ids
        self.ids = ids
        self.ctx, self.meta, self.tj, self.pages = ctx, meta, tables_json, pages
        self.recs = mapping_recs                      # {mapping key: record}
        self.doc_id = meta["doc_id"]
        self.doi = meta.get("doi") or ""
        self.idx = TextIndex(pages)
        self.report = {"doc_id": self.doc_id, "doi": self.doi, "route": tables_json.get("route"), "tables": len(tables_json["tables"]),
                       "tables_mapped": 0, "tables_sample_data": 0, "tables_loaded": 0, "rows_loaded": 0, "measurements": 0,
                       "rows_matched_existing": 0, "tables_unplaced": 0, "wiley_local_only": bool(meta.get("wiley_local_only"))}
        self.src = None
        self.canon = {}
        self.src_exists = False
        self.accepted = {}                            # table_id -> clean mapping (sample_data)
        self.site_points = {}                         # squash(name) -> dict(lat, lon, ...)
        self.utm_doc = utm_frame("\n".join(pages))    # (zone, datum) when the whole document names exactly one UTM zone

    # ---- helpers ----
    _CAPTION_NO = re.compile(r"(?m)^\s*(Table|TABLE|Tab\.|Tabelle|Таблица|Табл\.)\s*([A-Z]?\d+(?:[.\-]\d+)*[a-z]?)\b")

    def printed_label(self, t):
        """The table number as printed ('Table 2', 'Table 2.5'): the caption's, else the first part's (a continuation page), else the one caption
        line of the page text when the page has as many caption lines as tables (in order). None when unknown. 2026-10-16 (audit F7: the
        locator said 'table 1', the page's first table, for the printed Table 2, 4 or 6)."""
        cache = self.__dict__.setdefault("_printed", {})
        if t["table_id"] in cache:
            return cache[t["table_id"]]
        lab = ws(t.get("label") or "")
        origin = t.get("continues") or (self.accepted.get(t["table_id"]) or {}).get("inherited_from")
        if not lab and origin and origin in getattr(self, "by_id", {}) and origin != t["table_id"]:
            lab = self.printed_label(self.by_id[origin]) or ""
        if not lab and t.get("page") and 1 <= t["page"] <= len(self.pages):
            caps = []
            for m in self._CAPTION_NO.finditer(self.pages[t["page"] - 1]):
                c = f"{m.group(1)} {m.group(2)}"
                if c not in caps:
                    caps.append(c)
            same_page = sorted(x["index"] for x in self.tj["tables"] if x.get("page") == t["page"] and not x.get("continues"))
            if caps and len(caps) == len(same_page) and t["index"] in same_page and not t.get("continues"):
                lab = caps[same_page.index(t["index"])]
        cache[t["table_id"]] = lab or None
        return lab or None

    def locator(self, t, r, c=None):
        """'p7 Table 2 [grid 1] row 3 col 4': the page, the table number as printed ('unnumbered table' when none is known), the grid (n-th table
        found on the page: the key of the tables file), row and column of the grid. Before 2026-10-16: 'p7 table 1 row 3 col 4'."""
        lab = self.printed_label(t) or "unnumbered table"
        base = f"p{t['page']} {lab} [grid {t['index']}]" if t.get("page") else f"xml {lab} [grid {t['index']}]"
        if self.tj.get("part"):                          # a further document of a report volume (d2, d3 ...): its pages restart at 1
            base = f"{self.tj['part']} {base}"
        return f"{base} row {r + 1}" + (f" col {c + 1}" if c is not None else "")

    def override_for(self, t):
        """The person's corrections for this table: 'doc_id|*' (the whole document) under 'doc_id|table_id' (hpc/extract_mapping_overrides.json)."""
        a = MAPPING_OVERRIDES.get(f"{self.doc_id}|*") or {}
        b = MAPPING_OVERRIDES.get(f"{self.doc_id}|{t['table_id']}") or {}
        c = self.sc_rules_for(t)                     # (source-complete review, 2026-10-27) hpc/literature_load_rules.csv
        out = merge_override({**a, **b}, c)
        return out if out else None

    def sc_rules_for(self, t):
        """The rules of hpc/literature_load_rules.csv for this document (doc_id or DOI) and table (table_id glob) as override fields."""
        keys = {self.doc_id.lower(), (self.doi or "").lower()} - {""}
        out = {}
        for doc, tab, field, val, why in SC_RULES:
            if doc not in keys or not (tab == "*" or fnmatch.fnmatchcase(t.get("table_id") or "", tab)):
                continue
            if isinstance(val, list):
                val = [dict(x, why=x.get("why") or why) if isinstance(x, dict) else x for x in val]
            elif isinstance(val, dict) and field not in ("label_scope", "rows"):
                val = [dict(val, why=val.get("why") or why)] if field in SC_FIELDS | {"column_vars", "derived_cols", "fraction_cols", "row_vars"} else val
            out = merge_override(out, {field: val})
        return out

    def continuation_origin(self, t, mapping):
        """The table that a page without headings continues: the last accepted table before it in the document, on the same or the previous page,
        with as many columns, whose measurement columns hold numbers on this page too. None when there is none."""
        nc = len(t["cells"][0]) if t.get("cells") else 0
        if not t.get("page") or not nc:
            return None
        cand = None
        for x in self.tj["tables"]:
            if x["table_id"] == t["table_id"]:
                break
            if x["table_id"] in self.accepted and x.get("page") in (t["page"], t["page"] - 1) and len(x["cells"][0]) == nc:
                cand = x["table_id"]
        if cand is None:
            return None
        cols = [e["col"] for e in self.accepted[cand]["columns"] if e["final" if "final" in e else "variable"] not in CATEGORICAL]
        if not cols:
            return None
        ok = 0
        for c in cols:
            vals = [ws(row[c - 1]) for row in t["cells"] if ws(row[c - 1])]
            if vals and sum(1 for v in vals if norm_number(v)["kind"] in ("value", "nd")) >= 0.6 * len(vals):
                ok += 1
        return cand if ok >= max(1, 0.6 * len(cols)) else None

    def source_id(self):
        return f"src:doi:{self.doi}" if self.doi else f"src:doc:{safe_name(self.doc_id)}"

    # ---- mappings ----
    def collect_mappings(self, vocab):
        """Validate every mapping of the document and count everything in ctx. Fills self.accepted and self.site_points."""
        from extract_tables_llm import mapping_key
        ctx = self.ctx
        self.canon = {c: u for c, (lab, u) in vocab["variables"].items()}
        by_id = {t["table_id"]: t for t in self.tj["tables"]}
        self.by_id = by_id
        if self.duplicate_document():
            return
        for t in self.tj["tables"]:
            ctx.tables_found += 1
            if t.get("continues") and t["continues"] in self.accepted:
                origin = self.accepted[t["continues"]]
                clean = dict(origin)
                hr = origin["header_rows"]
                first = [squash(c) for c in t["cells"][0]]
                oh = [squash(c) for c in by_id[t["continues"]]["cells"][0]]
                hr_c = list(range(1, len(hr) + 1)) if hr and first == oh else []
                if hr_c:                                            # the repeated heading of the first page, but no data row with it
                    hr_c, back = repair_header_rows(dict(origin.get("raw_mapping") or {}, header_rows=hr_c), t)
                    if back:
                        ctx.mappings_corrected["continuation page: data rows read as its repeated heading given back to the data"] += 1
                clean["header_rows"] = hr_c
                clean["inherited_from"] = t["continues"]
                self.accepted[t["table_id"]] = clean
                ctx.tables_continued += 1
                ctx.tables_sample_data += 1
                continue
            rec = self.recs.get(mapping_key(self.doc_id, t))
            if rec is None:
                from extract_tables_llm import candidate_for_llm
                ok, why = candidate_for_llm(t)
                if t.get("continues"):
                    ctx.tables_filtered["continuation of a table that is not sample data"] += 1
                elif not ok:
                    ctx.tables_filtered[why] += 1                      # never sent to the model: cannot be a sample table
                else:
                    ctx.tables_without_mapping["no mapping yet: not reached by the mapping stage or over the per-document cap"] += 1
                continue
            if rec.get("error") or rec.get("mapping") is None:
                ctx.mappings_rejected["the model's answer was not valid JSON"] += 1
                continue
            ctx.tables_mapped += 1
            self.report["tables_mapped"] += 1
            mapping = rec["mapping"]
            verify = rec.get("verify")
            ovr = self.override_for(t)
            person_verify = None
            if ovr:                                                 # a person corrected the model's mapping (hpc/extract_mapping_overrides.json)
                mapping = {**mapping, **{k: v for k, v in ovr.items() if not k.startswith("_") and k not in OVERRIDE_EXTRA}}
                if isinstance(ovr.get("verify"), dict):             # verdicts a person gave replace the verifier's for the columns named
                    verify = {**(verify if isinstance(verify, dict) else {}), **ovr["verify"]}
                    person_verify = ovr["verify"]
                if isinstance(ovr.get("basis_cols"), dict) and isinstance(mapping.get("columns"), list):   # a basis a person found in the methods
                    mapping = dict(mapping, columns=[dict(e, **ovr["basis_cols"][str(_col(e.get("col")))]) if isinstance(e, dict)
                                                     and str(_col(e.get("col"))) in ovr["basis_cols"] else e for e in mapping["columns"]])
            # repairs from the stored cells (2026-10-16): merged-cell copies, data rows read as headings, a page without headings
            cmap = shadow_columns(t)
            mapping, n_moved, n_dropped = remap_mapping(mapping, cmap)
            verify = remap_verify(verify, cmap)
            if person_verify and cmap:
                # (R6 2026-10-29, literature_657/590, Jongejans 2017 p77 'Clay [vol%]' at grid columns 18-20) the first verdict per moved column
                # won, so the model's 'no' of a merged-cell copy hid the person's 'yes' of the full column: a person's verdict always wins
                verify = {**verify, **remap_verify(person_verify, cmap)}
            if n_moved:
                ctx.mappings_corrected["column numbers moved from a merged-cell copy to the full column"] += 1
            if n_dropped:
                ctx.mappings_corrected["measurement columns dropped: a merged-cell copy of a column already mapped"] += n_dropped
            back = []
            if not (ovr and "header_rows" in ovr):
                hr_new, back = repair_header_rows(mapping, t)
                if back:
                    mapping = dict(mapping, header_rows=hr_new)
                    ctx.mappings_corrected["data rows read as headings given back to the data"] += 1
                if not hr_new and not t.get("preamble") and mapping.get("table_type") == "sample_data":
                    origin = self.continuation_origin(t, mapping)
                    if origin is not None:                          # a page that continues a table without repeating its headings
                        self.accepted[t["table_id"]] = dict(self.accepted[origin], header_rows=[], inherited_from=origin)
                        ctx.tables_continued += 1
                        ctx.tables_sample_data += 1
                        self.report["tables_sample_data"] += 1
                        ctx.mappings_corrected["page without headings: the mapping of the table it continues is used"] += 1
                        continue
            try:
                clean, rej = validate_mapping(mapping, t, self.idx.with_table(t), vocab)
            except Exception as e:                                  # an answer the validator cannot read is a rejected mapping, not a failed document
                ctx.mappings_rejected[f"mapping not usable: internal error {type(e).__name__}"] += 1
                ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: validate_mapping {type(e).__name__}: {str(e)[:120]}")
                continue
            for r in rej:
                ctx.claims_rejected[rejection_key(r)] += 1
                if len(ctx.claim_examples) < 40 and not self.meta.get("wiley_local_only"):
                    ctx.claim_examples.append({"doc_id": self.doc_id, "table": t["table_id"], **r})
            if rej:
                ctx.mappings_with_rejected_claim += 1
            if clean is None:
                if any(r.get("cited") for r in rej):
                    ctx.mappings_rejected["rejected: a cited sentence is not in the text"] += 1
                else:
                    ctx.mappings_rejected["mapping not usable: " + "; ".join(r["why"] for r in rej)[:100]] += 1
                continue
            for note in clean.get("corrections") or []:
                ctx.mappings_corrected[note] += 1
            clean = self.apply_verdicts({**rec, "verify": verify}, clean, t, void=bool(back))
            clean["raw_mapping"], clean["override"], clean["header_repaired"] = mapping, (ovr or {}), back
            if clean["table_type"] == "sample_data":
                self.post_validate(t, clean)                        # positions, column guards, scope (2026-10-16)
            ctx.table_types[clean["table_type"]] += 1
            if clean["table_type"] == "sample_data":
                self.accepted[t["table_id"]] = clean
                ctx.tables_sample_data += 1
                self.report["tables_sample_data"] += 1
                if clean.get("lat_col") and clean.get("lon_col") and (clean.get("id_col") or clean.get("feature_col")):
                    self.register_site_table(t, clean, sample_table=True)       # another table of the paper may list the same samples without coordinates
            elif clean["table_type"] == "site_coordinates":
                self.register_site_table(t, clean)
        self.register_utm_header_tables()
        self.register_gazetteer_points()

    def duplicate_document(self):
        """True when this document is a copy of another one and is not built (2026-10-20, R2-65: the Pumple 2016 thesis was loaded twice, as
        LIT-a3c17d4fba with its DOI and as LIT-9b8585af68 without, byte-identical PDFs). A person's 'duplicate_of' override first; else the md5 of
        the file: the second copy is skipped unless it alone has a DOI (then both are built and the pair is listed as an internal error, so that
        a 'duplicate_of' override is added for the copy without a DOI)."""
        ctx = self.ctx
        dup = (MAPPING_OVERRIDES.get(f"{self.doc_id}|*") or {}).get("duplicate_of")
        md5 = self.tj.get("md5")
        if dup:
            self.report["duplicate_of"] = dup
            ctx.flags["documents not built: a copy of another document (override duplicate_of)"] += 1
            return True
        if not md5:
            return False
        prev = ctx.doc_md5.get(md5)
        if prev is None or prev[0] == self.doc_id:
            ctx.doc_md5[md5] = (self.doc_id, self.doi)
            return False
        if self.doi and not prev[1]:
            ctx.internal_errors.append(f"{self.doc_id}: byte-identical to {prev[0]} (md5 {md5}), which was built first without a DOI: add "
                                       f"'{prev[0]}|*': {{'duplicate_of': '{self.doc_id}'}} to extract_mapping_overrides.json")
            return False
        self.report["duplicate_of"] = prev[0]
        ctx.flags["documents not built: byte-identical to a document built before (md5)"] += 1
        return True

    def register_gazetteer_points(self):
        """Places of this document kept by a person (hpc/extract_site_coordinates.csv) are known places for sample labels too, so that
        'MW04 GW' finds the approved place MW04 (2026-10-14). A position the document itself gives for the same name wins."""
        for (doc, key), g in (getattr(self.ctx, "gazetteer", None) or {}).items():
            if doc == self.doc_id and key and key not in self.site_points:
                self.site_points[key] = {"name": g["name"], "lat": g["lat"], "lon": g["lon"], "lat_as_given": g["lat_s"], "lon_as_given": g["lon_s"],
                                         "lat_half_deg": None, "lon_half_deg": None, "locator": "extract_site_coordinates.csv",
                                         "how": "hpc/extract_site_coordinates.csv (kept by a person)", "gaz": g}

    def register_utm_header_tables(self):
        """A table whose header names Easting and Northing columns is a coordinates table when the table or the document states the UTM zone,
        whatever the mapping said: a continuation page with another layout, a table the model did not take for one (Wicke 2021,
        Table A-2 p181: W02, W08, GPH2 ... were lost; 2026-10-14). Names already known with another position become ambiguous, as always."""
        for t in self.tj["tables"]:
            cells = t.get("cells") or []
            frame = utm_frame(table_text(t)) or self.utm_doc
            if not frame or not cells:
                continue
            for hi, row in enumerate(cells[:4]):
                low = [ws(c).casefold() for c in row]
                ec = next((i for i, c in enumerate(low) if re.match(r"east(?:ings?)?\b", c)), None)
                nc = next((i for i, c in enumerate(low) if re.match(r"north(?:ings?)?\b", c)), None)
                if ec is None or nc is None:
                    continue
                namec = next((i for i, c in enumerate(low) if re.search(r"\b(?:site|station|sample|well|borehole|hole|point|location|name|id)\b", c)), 0)
                self.register_site_table(t, {"header_rows": list(range(1, hi + 2)), "id_col": namec + 1, "feature_col": None,
                                             "lat_col": nc + 1, "lon_col": ec + 1}, sample_table=True)
                self.ctx.flags["tables read as UTM coordinates tables by their Easting / Northing header"] += 1
                break

    def apply_verdicts(self, rec, clean, t, void=False):
        """Keep the measurement columns that the verifier (stage 2, a second narrow question to the model) confirmed as exactly their variable.
        A record without verdicts (stage 2 run with --no-verify) keeps its columns and counts them as unverified.
        void (2026-10-16): the verifier saw a data row as the heading (the heading rows were repaired): its 'no' is not about the printed heading,
        so the column is kept and flagged (verifier_void) instead of dropped."""
        ctx = self.ctx
        if clean["table_type"] != "sample_data":
            return clean
        ver = rec.get("verify") if isinstance(rec.get("verify"), dict) else {}
        dv = ver.get("depth")
        clean["depth_verdict"] = dict(dv, void=bool(void)) if isinstance(dv, dict) else None
        if dv is not None and dv.get("verdict") != "yes" and any(clean["depth"].get(x) for x in ("top_col", "bottom_col", "value_col")):
            ctx.columns_dropped_by_verifier["depth column: verifier answered " + ("no" if dv.get("verdict") == "no" else "nothing usable")] += 1
            if len(ctx.verifier_examples) < 60 and not self.meta.get("wiley_local_only"):
                ctx.verifier_examples.append({"doc_id": self.doc_id, "table": t["table_id"], "column": "depth", "heading": "", "variable": "depth",
                                              "unit": clean["depth"].get("unit"), "why": dv.get("why") or ""})
            clean["depth"] = {"top_col": None, "bottom_col": None, "value_col": None, "unit": None, "axis": None, "unit_source": None}
        keep = []
        for e in clean["columns"]:
            v = ver.get(str(e["col"]))
            if v is None:
                ctx.columns_unverified += 1
                keep.append(e)
            elif v.get("verdict") == "yes":
                ctx.columns_verified_yes += 1
                keep.append(e)
            elif v.get("verdict") == "close":
                ctx.columns_verified_close += 1
                e["verifier_close"] = v.get("why") or "the heading is less specific than the definition"
                keep.append(e)
            elif void:
                ctx.columns_verified_close += 1
                e["verifier_close"] = (f"the verifier answered {v.get('verdict')!r} ({v.get('why') or ''}) after seeing a data row as the heading; "
                                       "the heading was repaired, the verdict does not apply to it")
                keep.append(e)
            else:
                ctx.columns_dropped_by_verifier["verifier answered no" if v.get("verdict") == "no" else "verifier gave no usable verdict"] += 1
                if len(ctx.verifier_examples) < 60 and not self.meta.get("wiley_local_only"):
                    ctx.verifier_examples.append({"doc_id": self.doc_id, "table": t["table_id"], "column": e["col"], "heading": (e["header"] or "")[:70],
                                                  "variable": e["variable"], "unit": e["unit"], "why": v.get("why") or ""})
        clean["columns"] = keep
        if not keep:
            clean["table_type"] = "other"
            clean["reason"] = "no column survived the verifier: " + clean["reason"]
        return clean

    # ---- after validation: positions, column guards, summary tables, scope (2026-10-16, audit F7) ----
    def post_validate(self, t, clean):
        ctx = self.ctx
        cells, hr = t["cells"], clean["header_rows"]
        ovr = clean.get("override") or {}
        # a table of statistics per group (min / mean / max / s.d. and a count column) is not sample data (Meyer 2002 Tab. 2: N = 36 ...)
        head_all = " ".join(" ".join(cells[h - 1]) for h in hr if h - 1 < len(cells)).casefold()
        stats = {w for w in ("min", "max", "mean", "s.d", "s. d", "std", "median", "average", "range") if re.search(rf"(?<![a-z]){re.escape(w)}", head_all)}
        n_col = any(re.fullmatch(r"(?i)n|n\s*=?|number of samples|count", heading_of(cells, hr, c)) for c in range(1, len(cells[0]) + 1))
        if len(stats) >= 3 and n_col and "table_type" not in ovr:
            clean["table_type"] = "summary_statistics"
            clean["reason"] = "headings min / mean / max / s.d. and a count column: statistics per group, not samples (load step)"
            ctx.mappings_corrected["table of statistics per group (min, mean, max, s.d., n): not loaded as samples"] += 1
            return
        self.add_sieve_columns(t, clean)
        self.guard_columns(t, clean)
        if not clean["columns"]:
            clean["table_type"] = "other"
            clean["reason"] = "no usable measurement column after the load-step guards: " + clean["reason"]
            return
        self.guard_coordinate_columns(t, clean)
        self.split_paired(t, clean)
        clean["positions"] = self.resolve_positions(t, clean)
        self.guard_feature(t, clean)
        clean["scope_tag"] = self.table_scope(t, clean)

    def guard_columns(self, t, clean):
        """Measurement columns whose heading is a data value (a data row read as the heading) or that have no heading at all (a page whose
        headings were not extracted) are not loaded: their variable was guessed from numbers. They are listed for a re-extraction."""
        ctx = self.ctx
        keep = []
        no_heading_ok = bool(t.get("preamble")) or bool(clean.get("inherited_from"))
        for e in clean["columns"]:
            head = ws(e.get("header") or "")
            if head and heading_is_data(head):
                why = "heading is a data value (the first data row was read as the heading)"
            elif not head and not clean["header_rows"] and not no_heading_ok:
                why = "no printed heading in the extracted grid"
            else:
                keep.append(e)
                continue
            ctx.columns_dropped_by_guard[why] += 1
            ctx.reextract.add((self.doc_id, t["table_id"], t.get("page"), why))
        clean["columns"] = self.guard_variables(t, clean, keep)

    _DELTA_VARS = {"d18o_water", "d2h_water", "d_excess", "d13c_toc", "d15n_bulk", "d13c_doc", "d13c_ch4", "d13c_co2", "d13c_n_alkane", "delta14c_om"}
    # the permil sign as printed or as OCR reads it ('( 0 /oo SMOW)', '%o', 'o/oo', '0 t_oo SMOW', '!..oo SMOW'), with the standard after it
    # (R7 2026-10-29, fixcheck_005, GSC 85-11 p78/p120) also '0 t...oo SMOW', '0 /..00 SMOW', '0 !...oo SMOW'
    _PERMIL = re.compile(r"(‰|per\s?mil+e?|(?<![\w])[%0o]\s*/\s*[o0]{1,2}|%[o0](?![\w])|(?<![\w])0\s*t_oo|!\.\.oo|(?<![\w])0\s*[t/][_.…]{1,4}\s*[o0]{2}|!\.{2,4}\s*[o0]{2}|[o0]/oo)(\s*(?:V?-?SMOW|V?-?PDB|vs\.?\s*V?-?(?:SMOW|PDB)))?", re.I)
    _ANIONS = {"cl": re.compile(r"(?i)^\s*(?:cl\s*[-−⁻]?|chloride)(?:\s|\(|\[|,|$)"), "so4": re.compile(r"(?i)^\s*(?:so4\s*(?:2?[-−⁻])*|so₄|sulph?ate)(?:\s|\(|\[|,|$)"),
               "no3": re.compile(r"(?i)^\s*(?:no3\s*[-−⁻]?|no₃|nitrate)(?:\s|\(|\[|,|$)")}
    _LOW = re.compile(r"(?i)\bfrom\b|\bmin(?:imum)?\b|\byoung(?:er|est)?\b|\blower\b")
    _HIGH = re.compile(r"(?i)\bto\b|\bmax(?:imum)?\b|\bold(?:er|est)?\b|\bupper\b")

    def split_paired(self, t, clean):
        """A table that prints two samples side by side in each row (Grewer 2017 Table 4.3: '2011 Sediment Samples | Sample No. | 14C age' and
        '2014 ...' to its right): a second column with the id column's heading (years and numbers aside) starts a second sample. The columns to
        its right belong to it -> clean['parts'] = [(id column, [measurement columns]), ...]; each part is built as a table of its own."""
        idc = clean.get("id_col")
        if not idc:
            return
        cells, hr = t["cells"], clean["header_rows"]
        key = lambda c: squash(re.sub(r"\d+", "", heading_of(cells, hr, c)))
        k0 = key(idc)
        fc = clean.get("feature_col")
        fc_is_id = bool(fc and fc > idc and k0 and key(fc) == k0)      # the right-hand id column taken for the feature (Vasil'chuk 2019 Table 2, R2-04)
        mapped = {e["col"] for e in clean["columns"]} | {c for c in (None if fc_is_id else fc, clean.get("lat_col"), clean.get("lon_col")) if c}
        others = [c for c in range(idc + 1, len(cells[0]) + 1) if c not in mapped and k0 and key(c) == k0]
        if not others:
            return
        bounds = [idc] + others + [len(cells[0]) + 1]
        parts = []
        for a, b in zip(bounds, bounds[1:]):
            cols = [e["col"] for e in clean["columns"] if a < e["col"] < b]
            if cols:
                parts.append((a, cols))
        if len(parts) >= 2 and len({tuple(sorted(e["variable"] for e in clean["columns"] if e["col"] in p[1])) for p in parts}) == 1:
            clean["parts"] = parts
            if fc_is_id and fc in [p[0] for p in parts]:
                clean["feature_col"] = None
                clean["fill_down_cols"] = [c for c in clean["fill_down_cols"] if c != fc]
            self.ctx.mappings_corrected["two samples side by side in a row: one part per id column"] += 1

    def table_parts(self, t, clean):
        """[(table, clean)] to build: the table itself, or one pseudo table per side-by-side sample (split_paired). A position column of the first
        part ('Absolute altitude, m' left of the first δ18O) is moved to the column with the same heading in each other part (2026-10-20); a
        position column outside every part (left of the first id) is shared."""
        if not clean.get("parts"):
            return [(t, clean)]
        out = []
        nc = len(t["cells"][0])
        starts = [p[0] for p in clean["parts"]]
        bounds = list(zip(starts, starts[1:] + [nc + 1]))
        head = lambda c: squash(heading_of(t["cells"], clean["header_rows"], c))
        for i, (idc, cols) in enumerate(clean["parts"]):
            lo, hi = bounds[i]
            specs = []
            for s_ in clean.get("positions") or []:
                pc = [s_[k] for k in ("top_col", "bottom_col", "value_col") if s_.get(k)]
                if all(c < starts[0] for c in pc) or all(lo < c < hi for c in pc):
                    specs.append(s_)                        # shared, or the part's own
                    continue
                if i and all(bounds[0][0] < c < bounds[0][1] for c in pc):
                    moved = {k: next((c2 for c2 in range(lo + 1, hi) if head(c2) == head(s_[k])), None) for k in ("top_col", "bottom_col", "value_col")
                             if s_.get(k)}
                    if all(moved.values()):
                        specs.append(dict(s_, **moved))
            c2 = dict(clean, id_col=idc, columns=[e for e in clean["columns"] if e["col"] in cols], parts=None, positions=specs)
            out.append((dict(t, table_id=f"{t['table_id']}" if i == 0 else f"{t['table_id']}s{i + 1}"), c2))
        return out

    def unit_from_context(self, t, clean, e):
        """-> (unit as printed, how) for a column whose heading has no bracketed unit: the last comma segment of the heading ('14C age, yrs'),
        else a unit printed in brackets by a spanning heading over the neighbouring columns ('Concentration (ppm)' over Cl, SO4, NO3; 'Grain
        Size Fraction [%]' over Clay, Silt, Sand: pdfplumber puts a spanning cell in one slot only). (None, None) when there is none."""
        head = ws(e.get("header") or "")
        segs = [s_.strip() for s_ in head.split(",") if s_.strip()]
        if len(segs) >= 2 and unit_class(segs[-1]) is not None and len(segs[-1]) <= 12:
            return segs[-1], f"unit {segs[-1]!r}: the last segment of the heading"
        cells = t["cells"]
        first_data = min([r for r in range(len(cells)) if (r + 1) not in set(clean["header_rows"])] or [0])
        c = e["col"] - 1
        span_word = r"(?i)concentration|fraction|content|composition|grain|size|\bions?\b|anions?|cations?|содержание"
        for h in range(first_data):
            row = cells[h]
            if ws(row[c]):
                if (h + 1) not in set(clean["header_rows"]):        # a spanning title row above the headings, in this column's own slot (2026-10-20)
                    u = guess_printed_unit(row[c])
                    if u and re.search(span_word, row[c]):
                        return u, f"unit {u!r} from the spanning heading {ws(row[c])[:40]!r} (row {h + 1})"
                continue
            for d in (1, -1, 2, -2):
                j = c + d
                if not 0 <= j < len(row) or not ws(row[j]):
                    continue
                if any(ws(row[k]) for k in range(min(c, j) + 1, max(c, j))):
                    break                                   # a filled cell in between: another heading
                u = guess_printed_unit(row[j])
                if u and re.search(span_word, row[j]):
                    return u, f"unit {u!r} from the spanning heading {ws(row[j])[:40]!r} (row {h + 1})"
                break
        pre = t.get("preamble") or []                       # 'Concentration (ppm)' printed over Cl, SO4, NO3 above the grid (Frappier 2017 Table A2, R2-63)
        lines = (list(pre) if isinstance(pre, (list, tuple)) else [pre]) + [t.get("caption") or ""]
        hits = {guess_printed_unit(str(x)) for x in lines if re.search(span_word, str(x)) and guess_printed_unit(str(x))}
        if len(hits) == 1:
            u = hits.pop()
            return u, f"unit {u!r} from the spanning heading printed above the table"
        return None, None

    def guard_variables(self, t, clean, cols):
        """Variable meaning checked against the printed heading (2026-10-16, audit F7):
          pH columns must say pH (a temperature column was stored as ph_water, Stotler 2008);
          Cl, SO4, NO3 of water are cl, so4, no3, not element_concentration (Utting 2012);
          f14c_toc of water (pmC of DOC, DIC or CO2: Dean 2017) is the generic f14c;
          several sand (silt, clay, gravel) sub-class columns are grain_size_class_fraction, not one fraction each (Kanevskiy 2011);
          a printed permil sign that the unit check could not read ('( 0 /oo SMOW)') is kept as unit_as_given;
          two calibrated-age columns that are the from / to (min / max, young / old) bounds of the 2-sigma range are one range value."""
        ctx = self.ctx
        cap = ws(t.get("caption") or "")
        ovr = clean.get("override") or {}
        out = []
        for e in cols:
            head, var = ws(e.get("header") or ""), e["variable"]
            rule = self.column_rule(ovr, e, head)
            if rule is not None:                          # a person's variable for this column (override 'column_vars', 2026-10-20)
                why = ws(rule.get("why") or "")
                if not rule.get("variable"):
                    ctx.cols_kept_verbatim[f"{var}: not loaded by a person's rule: {why[:80]}"] += 1
                    continue
                # (R6 2026-10-29, literature_589/636) person_var: the basis rule of build_table (resolve_variable) must not undo a person's
                # variable (Liebmann 2024 'BD' -> dry_bulk_density went back to bulk_density_unspecified, the qc_note still saying 'set by a person')
                e = dict(e, variable=rule["variable"], person_var=True,
                         var_note=f"variable {rule['variable']} set by a person (extract_mapping_overrides.json / literature_load_rules.csv): "
                                  f"{why[:200]} (mapping: {var})")
                var = e["variable"]
                ctx.mappings_corrected["variable set by a person's column rule (override column_vars)"] += 1
            unit_rule = (ovr.get("unit_cols") or {}).get(str(e["col"]))
            if unit_rule and not e.get("unit"):           # a unit the text states for a column whose heading prints none (Frank-Fahle 2013 'TOC')
                q, pg = str(unit_rule.get("quote") or ""), unit_rule.get("page")
                if q and self.idx.has_quote(q, pg)[0]:
                    e = dict(e, unit=unit_rule["unit"], var_note=((e.get("var_note") + "; ") if e.get("var_note") else "")
                             + f"unit {unit_rule['unit']!r} stated in the text (p{pg or '?'}: {q[:120]!r}), not in the heading")
                    ctx.mappings_corrected["unit stated in the text for a heading without unit (override unit_cols)"] += 1
                else:
                    ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: unit_cols C{e['col']}: quote not found in the document: not applied")
            if var in GRAIN or var == "grain_size_class_fraction":
                e = self.guard_grain(t, e, head)
                if e is None:
                    continue
                var = e["variable"]
            if var == "radiocarbon_age_error" and re.search(r"(?i)\bcal(?:ibrated|\.|\b)", head):
                e = dict(e, variable="calibrated_age", var_note=f"variable calibrated_age: the heading {head[:50]!r} names a calibrated age (a bound of "
                                                                "its range), not the 1-sigma of the 14C age (mapping: radiocarbon_age_error)")
                var = "calibrated_age"
                ctx.mappings_corrected["radiocarbon_age_error with a calibrated-age heading -> calibrated_age"] += 1
            if var in ("radiocarbon_age", "calibrated_age", "osl_age", "irsl_age") and not e.get("unit"):
                m = _AGE_UNIT.search(head)
                if m:
                    e = dict(e, unit=ws(m.group(1)), var_note=((e.get("var_note") + "; ") if e.get("var_note") else "")
                             + f"unit {ws(m.group(1))!r} as printed in the heading {head[:50]!r} (no brackets)")
                    ctx.mappings_corrected["age unit printed in the heading without brackets kept as unit_as_given"] += 1
                else:
                    m = re.search(r"(?i)14\s*C\s*(?:years|yrs?\.?)(?:\s*BP)?", head) if var in ("radiocarbon_age", "radiocarbon_age_error") else None
                    if m:                                 # (source-complete review, 2026-10-27, literature_021) the heading '14C years' is the unit
                        e = dict(e, unit=ws(m.group(0)), var_note=((e.get("var_note") + "; ") if e.get("var_note") else "")
                                 + f"unit {ws(m.group(0))!r}: the heading names conventional 14C years (yr BP)")
                        ctx.mappings_corrected["'14C years' heading read as the unit of a 14C age (SC)"] += 1
            for rule in ovr.get("sc_unit_head") or []:    # (source-complete review, 2026-10-27) a unit the document states elsewhere (methods, another table)
                if not e.get("unit") and rule.get("head") and re.search(rule["head"], head):
                    e = dict(e, unit=rule["unit"], var_note=((e.get("var_note") + "; ") if e.get("var_note") else "")
                             + f"unit {rule['unit']!r} stated by the document elsewhere, not in this heading: {ws(rule.get('why') or '')[:200]}")
                    ctx.mappings_corrected["unit stated elsewhere in the document (literature_load_rules sc_unit_head)"] += 1
            if var in ("ph_water", "ph_sediment") and not re.search(r"(?i)\bph\b|рн\b", head):
                why = "temperature" if re.search(r"(?i)temp|°\s?c\b|\(\s*c\s*\)", head) else "no pH"
                ctx.columns_dropped_by_guard[f"{var}: the heading {('names a ' + why) if why == 'temperature' else 'does not name pH'}"] += 1
                continue
            if var == "element_concentration":
                for code, rx in self._ANIONS.items():
                    if rx.search(head) and code in self.canon and not re.search(r"(?i)\bmg\s*/\s*kg|\bug\s*/\s*g|µg\s*/\s*g|\bmg\s*/\s*g|%", head + " " + (e.get("unit") or "")):
                        e = dict(e, variable=code, var_note=f"variable {code}: the heading {head[:30]!r} names the dissolved ion (the mapping had element_concentration)")
                        ctx.mappings_corrected[f"element_concentration with an ion heading -> {code}"] += 1
                        break
            if e["variable"] == "f14c_toc" and re.search(r"(?i)\bDOC\b|\bDIC\b|\bCO2\b|\bCH4\b|water|pmC", head + " " + cap):
                e = dict(e, variable="f14c", var_note="variable f14c: the column is the 14C of dissolved carbon or gas of a water sample, not of TOC (mapping: f14c_toc)")
                ctx.mappings_corrected["f14c_toc of water (DOC, DIC, CO2, pmC) -> f14c"] += 1
            if e["variable"] in self._DELTA_VARS and not e.get("unit"):
                m = self._PERMIL.search(head) or self._PERMIL.search(cap)
                if m:
                    e = dict(e, unit=ws(m.group(0)))
                    ctx.mappings_corrected["permil sign printed in an OCR form kept as unit_as_given"] += 1
            if not e.get("unit"):
                u, how = self.unit_from_context(t, clean, e)
                ppm_water = bool(u) and bool(re.fullmatch(r"(?i)pp[mb]", u)) and self.canon.get(e["variable"]) in ("mg_per_L", "ug_per_L")
                if u and (unit_compatible(u, self.canon.get(e["variable"]) or "") or ppm_water):
                    e = dict(e, unit=u, var_note=((e.get("var_note") + "; ") if e.get("var_note") else "") + how)
                    ctx.mappings_corrected["unit read from the heading's last segment or a spanning heading"] += 1
            out.append(e)
        by_var = defaultdict(list)
        for e in out:
            by_var[e["variable"]].append(e)
        for g in GRAIN:
            if len(by_var.get(g, [])) >= 2:
                for e in by_var[g]:
                    e["variable"] = "grain_size_class_fraction"
                    e["var_note"] = f"variable grain_size_class_fraction: one of {len(by_var[g])} {g.split('_')[0]} sub-class columns (mapping: {g})"
                ctx.mappings_corrected["several sub-class columns of one grain fraction -> grain_size_class_fraction"] += 1
        ages = [e for e in out if e["variable"] == "calibrated_age"]
        hi_only = [e for e in ages if self._HIGH.search(e["header"] or "")]
        if len(hi_only) == 1 and not any(self._LOW.search(e["header"] or "") for e in ages):
            low = self.sibling_bound(t, clean, hi_only[0], {e["col"] for e in out})
            if low is not None:                          # 'Calibrated age BP 1-σ max' mapped, its '1-σ min' column not (Oksanen 2005, R2-05)
                out.append(low)
                ages.append(low)
        if len(ages) >= 2:
            low = [e for e in ages if self._LOW.search(e["header"] or "")]
            high = [e for e in ages if self._HIGH.search(e["header"] or "") and e not in low]
            if len(low) == 1 and len(high) == 1:
                lo_e, hi_e = low[0], high[0]
                lo_e["pair_high_col"] = hi_e["col"]
                # (source-complete review, 2026-10-27, literature_044) the confidence level is the one the headings or the caption print ('1-σ max', '2σ',
                # '68 %', '95.4 %'), not 2-sigma by default (Oksanen 2005 printed 1-σ ranges)
                lv = sigma_of(" ".join([lo_e["header"] or "", hi_e["header"] or ""])) or sigma_of(table_text(t))
                lo_e["var_note"] = (f"{lv or 'calibrated'} range: from column {lo_e['col']} ({lo_e['header'][:30]!r}) to column {hi_e['col']} "
                                    f"({hi_e['header'][:30]!r}), stored as one range (value_low, value_high)"
                                    + ("" if lv else "; the confidence level is not printed"))
                out = [e for e in out if e is not hi_e]
                ctx.mappings_corrected["calibrated-age bound columns (from / to, min / max) -> one range value"] += 1
        return out

    @staticmethod
    def column_rule(ovr, e, head):
        """The override rule for a column: 'column_vars': [{'col': 7} or {'head': '<regex on the printed heading>'}, 'variable': code or null,
        'why': ...]. variable null = not loaded (the cell stays in the occurrence). None when no rule names the column."""
        for rule in ovr.get("column_vars") or []:
            if rule.get("col") is not None and _col(rule["col"]) == e["col"]:
                return rule
            if rule.get("head") and re.search(rule["head"], head):
                return rule
        return None

    def guard_grain(self, t, e, head):
        """Grain-size columns checked against the printed heading (2026-10-20):
          a heading that names one fraction ('Clay (%) (<3.9um)') sets it: Grinter 2017 Table 5 had the clay column as sand_fraction (R2-103);
          a heading that is one sieve class ('>425um (%)', '<45um (%)') is grain_size_class_fraction, never the whole sand or silt fraction
          (Pumple 2016, R2-06); '>2mm' is the gravel fraction by definition and stays;
          a heading with two sieve classes ('>45um (%) >75um (%)': two heading cells merged) is not loaded and listed for a re-extraction.
        -> the column entry, or None when it is not loaded."""
        ctx, var = self.ctx, e["variable"]
        words = {w.lower() for w in _FRACTION_WORD.findall(head)}
        cls = _SIEVE.findall(head)
        if len(words) == 1 and var in GRAIN:
            named = f"{next(iter(words))}_fraction"
            if named != var:
                ctx.mappings_corrected[f"grain fraction set by the fraction the heading names ({var} -> {named})"] += 1
                return dict(e, variable=named, var_note=f"variable {named}: the heading {head[:50]!r} names it (mapping: {var})")
            return e
        if words:
            return e
        if len(cls) >= 2:
            ctx.columns_dropped_by_guard["grain-size heading with two sieve classes (merged heading cells)"] += 1
            ctx.reextract.add((self.doc_id, t["table_id"], t.get("page"), "grain-size heading with two sieve classes (merged heading cells)"))
            return None
        if len(cls) == 1 and var != "grain_size_class_fraction":
            if var == "gravel_fraction" and re.fullmatch(r">\s*2\s*mm", cls[0]):
                return e
            ctx.mappings_corrected[f"one sieve class in the heading: {var} -> grain_size_class_fraction"] += 1
            return dict(e, variable="grain_size_class_fraction",
                        var_note=f"variable grain_size_class_fraction: the heading {head[:40]!r} is one sieve class ({cls[0]}), not the whole "
                                 f"{var.split('_')[0]} fraction (mapping: {var})")
        return e

    def sibling_bound(self, t, clean, hi_e, used):
        """The unmapped column printed beside a calibrated-age upper bound whose heading is the same with 'min' for 'max' (or 'from' for 'to'):
        a new calibrated_age column entry, else None."""
        cells, hr = t["cells"], clean["header_rows"]
        want = squash(re.sub(r"(?i)\bmax(imum)?\b", "min", re.sub(r"(?i)\bto\b", "from", hi_e["header"] or "")))
        for c in range(1, len(cells[0]) + 1):
            if c in used or c == hi_e["col"]:
                continue
            if squash(re.sub(r"(?i)\bminimum\b", "min", heading_of(cells, hr, c))) == want:
                self.ctx.mappings_corrected["lower bound column of a calibrated range added beside its mapped upper bound"] += 1
                return dict(hi_e, col=c, header=heading_of(cells, hr, c), var_note="calibrated-age lower bound beside the mapped upper bound (load step)")
        return None

    def add_sieve_columns(self, t, clean):
        """All sieve classes of a grain-size table (2026-10-20, R2-06): when a mapped column is one sieve class, the other columns whose heading
        is one sieve class in % (and that are not merged-cell copies) are added as grain_size_class_fraction. Pumple 2016 had only '>425um'
        (as sand) and '<45um' of six classes."""
        cells, hr = t["cells"], clean["header_rows"]
        if not any(len(_SIEVE.findall(e.get("header") or "")) == 1 for e in clean["columns"]):
            return
        d = clean.get("depth") or {}
        taken = {e["col"] for e in clean["columns"]} | {c for c in (clean.get("id_col"), clean.get("feature_col"), clean.get("lat_col"),
                                                                    clean.get("lon_col"), d.get("top_col"), d.get("bottom_col"), d.get("value_col")) if c}
        copies = set(shadow_columns(t))
        data = [r for r in range(len(cells)) if (r + 1) not in set(hr)]
        for c in range(1, len(cells[0]) + 1):
            if c in taken or c in copies:
                continue
            head = heading_of(cells, hr, c)
            if len(_SIEVE.findall(head)) != 1 or _FRACTION_WORD.search(head) or "%" not in head:
                continue
            vals = [cells[r][c - 1] for r in data if ws(cells[r][c - 1])]
            if len(vals) < 2 or sum(1 for v in vals if _is_value_cell(v)) < 0.6 * len(vals):
                continue
            clean["columns"].append({"col": c, "variable": "grain_size_class_fraction", "unit": "%", "header": head, "basis": None, "basis_quote": None,
                                     "basis_page": None, "method": None, "method_quote": None, "method_page": None,
                                     "var_note": "sieve-class column not in the mapping, added by the load step (heading one sieve class in %)"})
            self.ctx.mappings_corrected["sieve-class columns added beside a mapped sieve class"] += 1

    def resolve_positions(self, t, clean):
        """The sample positions of a table: [{axis, unit, top_col, bottom_col, value_col, part, tail, how, note}], at most one per axis.
        The model's depth column (its verdict, axis and unit checked against the printed heading), then every other column whose heading names a
        depth, a height or an altitude WITH its unit (code; nothing assumed). A verifier 'no' is overruled only by a heading that names the
        position and its unit; a water depth, a thickness or a borehole depth is never a sample position.
        2026-10-20 (R2-35/39/82/96, audit round 2):
          a person's position columns first (override 'positions': heading regex or column, unit, axis, quote);
          two columns are a from-to interval only when neither heading names a distance ('Depth, m' + 'Distance from left margin' of Vasil'chuk
          2019 Kotelny was read as 0.57-2.1 m);
          a text table without heading cells takes the depth unit from the heading line printed above it ('Depth (m)', Subedi 2017 App. E);
          columns headed TOP and BOTTOM (FROM / TO) are an interval when the heading or a person's 'depth_unit' (with a quote) gives the unit
          (Duguay 2013 Table K6);
          the model's axis depth_below_core_top is kept only when the heading, caption or notes speak of a core top; a person's 'depth_axis'
          sets the axis of every depth (Pumple 2016: the bracketed range is the depth below the ground surface)."""
        ctx = self.ctx
        cells, hr = t["cells"], clean["header_rows"]
        nr, nc = len(cells), len(cells[0])
        data = [r for r in range(nr) if (r + 1) not in set(hr)]
        ovr = clean.get("override") or {}
        raw = clean.get("raw_mapping") or {}
        dp = raw.get("depth") if isinstance(raw.get("depth"), dict) else {}
        top, bot, val = [c if c and 1 <= c <= nc else None for c in (_col(dp.get(k)) for k in ("top_col", "bottom_col", "value_col"))]
        if top and top == bot:
            val, top, bot = top, None, None
        if val and val in (top, bot):
            top, bot = (None if top == val else top), (None if bot == val else bot)
        if top and bot and val:
            val = None
        if (top or bot) and not (top and bot) and not val:
            val, top, bot = top or bot, None, None
        model_cols = [c for c in (top, bot, val) if c]
        meas = {e["col"] for e in clean["columns"]} | {c for c in (clean.get("lat_col"), clean.get("lon_col")) if c}
        roles = {c for c in (clean.get("id_col"), clean.get("feature_col")) if c}
        comma = detect_comma_decimal([cells[r][c - 1] for r in data for c in range(1, nc + 1)], self.meta.get("language"))
        specs = self.override_positions(t, clean, data, comma)
        pre = t.get("preamble") or []
        pre = " | ".join(str(x) for x in pre) if isinstance(pre, (list, tuple)) else str(pre)
        extra_text = " ".join([t.get("caption", "") or "", t.get("notes", "") or ""])
        depth_unit = self.override_depth_unit(t, clean)
        attempts = [(top, bot, val)] + ([(None, None, top), (None, None, bot)] if top and bot else [])
        used_model = set()
        for a_top, a_bot, a_val in (attempts if model_cols and not any(s_["axis"].startswith("depth") for s_ in specs) else []):
            cols_a = [c for c in (a_top, a_bot, a_val) if c]
            head = " ".join(dict.fromkeys(h for h in (heading_of(cells, hr, c) for c in cols_a) if h))
            if split_position_heading(head):
                continue                                    # 'Height (asl)/ depth (m)': two positions in one cell, read by the heading scan
            if a_top and a_bot and re.search(r"(?i)distance|from\s+(?:the\s+)?(?:left|right|edge|margin|cent(?:re|er)|wedge)|\bmargin\b", head):
                ctx.flags["two columns of the mapping are not a depth interval: a heading names a distance"] += 1
                continue                                    # each column alone is tried next
            cl = classify_position_heading(head)
            v = clean.get("depth_verdict") or {}
            tail = any(c in roles for c in cols_a) or bool(re.search(r"(?i)horizon|profile|sample|layer|material|горизонт|разрез|образ", head))
            spec = {"top_col": a_top, "bottom_col": a_bot, "value_col": a_val, "part": None, "tail": tail, "how": "mapping", "heading": head, "note": None}
            if cl is None and _POS_EXCLUDE.search(head):
                ctx.flags["depth column of the mapping is a water depth, thickness or borehole depth by its heading: no position"] += 1
                break
            model_axis = dp.get("axis") if dp.get("axis") in AXES else "depth_below_surface"
            if model_axis == "depth_below_core_top" and not re.search(r"(?i)\bcores?\b|below\s+(?:the\s+)?top|\btop\s+of\b|section", head + " " + extra_text):
                model_axis = "depth_below_surface"
                ctx.flags["axis depth_below_core_top of the mapping not stated by the table: depth_below_surface"] += 1
            # a heading that names a height or an altitude sets the axis; a plain 'Depth' keeps the model's (more specific) depth axis
            axis = cl[0] if cl and cl[0] != "depth_below_surface" else (model_axis if model_axis.startswith("depth") else "depth_below_surface")
            u = (str(dp.get("unit") or "")).strip().lower()
            unit = cl[1] if cl and cl[1] else None
            if unit is None and u in ("m", "cm", "mm", "ft"):
                blob = head + " " + extra_text
                if re.search(rf"(?<![A-Za-z]){u}(?![A-Za-z])", blob) or (dp.get("unit_quote") and self.idx.has_quote(str(dp["unit_quote"]))[0]
                                                                        and re.search(rf"(?<![A-Za-z]){u}(?![A-Za-z])|metres|meters|centimet", str(dp["unit_quote"]), re.I)):
                    unit = u
                elif not head and pre and re.search(rf"(?i)depth\w*\s*[(\[,]?\s*{u}\s*[)\]]?(?![A-Za-z])", pre):
                    unit = u                                # a text table: the heading line above the grid names the depth and its unit
                    spec["note"] = f"unit {u} from the heading line printed above the table ({ws(pre)[:60]!r})"
                elif depth_unit and depth_unit["unit"] == u:
                    unit = u
                    spec["note"] = depth_unit["note"]
            if unit is None and depth_unit and not cl:
                unit = depth_unit["unit"]
                spec["note"] = depth_unit["note"]
            if v.get("verdict") not in (None, "yes") and not v.get("void"):
                if cl and cl[1] and not re.search(r"(?i)\bmean\b|\baverage\b", head):
                    spec["note"] = (f"the verifier answered {v.get('verdict')!r} ({v.get('why') or ''}); the printed heading {head[:60]!r} names the "
                                    f"{axis.replace('_', ' ')} and its unit")
                    ctx.flags["position kept against the verifier: the heading names the position and its unit"] += 1
                else:
                    unit = None
            if not unit:
                continue
            spec.update(axis=axis, unit=unit)
            if self.readable(spec, cells, data, comma) >= 0.6:
                if axis != "depth_below_surface" and (dp.get("axis") or "depth_below_surface") != axis:
                    ctx.flags[f"axis set by the printed heading: {axis}"] += 1
                specs.append(spec)
                used_model = set(cols_a)
                break
            ctx.flags["depth column of the mapping: fewer than 60% of its cells read as a position"] += 1
        vd = clean.get("depth_verdict") or {}
        refused = set(model_cols) - used_model if (vd.get("verdict") not in (None, "yes") and not vd.get("void")) else set()
        model_cols = list(used_model | refused)              # the other columns the mapping named are open to the heading scan
        own = {c for s_ in specs for c in (s_["top_col"], s_["bottom_col"], s_["value_col"]) if c}
        for c in range(1, nc + 1):                            # columns whose heading names a position and its unit
            if c in model_cols or c in meas or c in own:
                continue
            head = heading_of(cells, hr, c)
            if not head:
                continue
            tail = c in roles or bool(re.search(r"(?i)horizon|profile|sample|layer|горизонт|разрез|образ", head))
            parts = split_position_heading(head)
            cands = [(a, u, (how, i)) for i, (a, u, how) in enumerate(parts)] if parts else []
            if not parts:
                cl = classify_position_heading(head)
                if cl:
                    cands = [(cl[0], cl[1], None)]
            for axis, unit, part in cands:
                if not unit and tail and not part and axis == "depth_below_surface":
                    unit = self.tail_unit(cells, data, c)       # 'Profile/depth' = 'USI 1 / 40-50 cm': the unit printed in the cells (Oksanen 2005)
                if not unit or any(s["axis"] == axis for s in specs):
                    continue
                spec = {"axis": axis, "unit": unit, "top_col": None, "bottom_col": None, "value_col": c, "part": part, "tail": tail, "how": "heading",
                        "heading": head, "note": f"position column found by its printed heading {head[:60]!r} (load step)"}
                if self.readable(spec, cells, data, comma) >= 0.6:
                    specs.append(spec)
                    ctx.flags[f"position columns found by their heading: {axis}"] += 1
        if not any(s_["axis"].startswith("depth") for s_ in specs):
            pair = self.top_bottom_columns(t, clean, meas | roles, depth_unit, data, comma)
            if pair:
                specs.append(pair)
        if ovr.get("depth_axis") in ("depth_below_surface", "depth_below_core_top"):
            for s_ in specs:
                if s_["axis"].startswith("depth") and s_["axis"] != ovr["depth_axis"]:
                    s_["axis"] = ovr["depth_axis"]
                    s_["note"] = ((s_["note"] + "; ") if s_.get("note") else "") + f"axis {ovr['depth_axis']} set by a person (override depth_axis)"
                    ctx.flags["depth axis set by a person (override depth_axis)"] += 1
        specs.sort(key=lambda s: s["axis"] != "depth_below_surface")
        for s in specs:
            s["comma"] = comma
        return specs

    @staticmethod
    def tail_unit(cells, data, c):
        """The one length unit printed at the end of most cells of a column ('USI 1 / 40-50 cm'), else None (2026-10-20)."""
        units = [position_tail(cells[r][c - 1])[1] for r in data if ws(cells[r][c - 1])]
        got = Counter(u for u in units if u)
        if len(got) == 1 and sum(got.values()) >= 0.6 * max(1, len(units)):
            return next(iter(got))
        return None

    def override_depth_unit(self, t, clean):
        """A person's depth unit for a table or document whose depth headings print none: override 'depth_unit': {'unit': 'm', 'quote': ...,
        'page': ..., 'why': ...}; the quote (when given) must be in the document. -> {'unit', 'note'} or None."""
        z = (clean.get("override") or {}).get("depth_unit")
        if not isinstance(z, dict) or z.get("unit") not in ("m", "cm", "mm", "ft"):
            return None
        if z.get("quote") and not self.idx.has_quote(str(z["quote"]), z.get("page"))[0]:
            self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: depth_unit quote not found in the document: not applied")
            return None
        return {"unit": z["unit"], "note": f"depth unit {z['unit']} stated by a person: {ws(z.get('why') or '')[:120]}"
                                           + (f" (p{z.get('page') or '?'}: {ws(z['quote'])[:100]!r})" if z.get("quote") else "")}

    _TOP_HEAD = re.compile(r"(?i)^\s*(?:depth\s*)?(?:top|from|upper(?:\s+depth)?)(?:\s*depth)?\s*(?:[(\[,]?\s*(?:cm|mm|m|ft)\s*[)\]]?)?\s*$")
    _BOT_HEAD = re.compile(r"(?i)^\s*(?:depth\s*)?(?:bottom|base|to|lower(?:\s+depth)?)(?:\s*depth)?\s*(?:[(\[,]?\s*(?:cm|mm|m|ft)\s*[)\]]?)?\s*$")

    def top_bottom_columns(self, t, clean, taken, depth_unit, data, comma):
        """Two neighbouring columns headed TOP and BOTTOM (FROM / TO): a depth interval, unit from the headings or a person's depth_unit."""
        cells, hr = t["cells"], clean["header_rows"]
        nc = len(cells[0])
        for c in range(1, nc):
            h1, h2 = heading_of(cells, hr, c), heading_of(cells, hr, c + 1)
            if c in taken or (c + 1) in taken or not (self._TOP_HEAD.match(h1) and self._BOT_HEAD.match(h2)):
                continue
            m = _POS_UNIT.search(h1 + " " + h2)
            unit = {"(M)": "m"}.get(m.group(1), m.group(1).lower()) if m else (depth_unit or {}).get("unit")
            if not unit:
                self.ctx.flags["TOP / BOTTOM columns without a unit: no position"] += 1
                return None
            spec = {"axis": "depth_below_surface", "unit": unit, "top_col": c, "bottom_col": c + 1, "value_col": None, "part": None, "tail": False,
                    "how": "heading", "heading": f"{h1} / {h2}",
                    "note": f"interval from the columns {h1!r} and {h2!r} (load step)" + ("" if m else f"; {depth_unit['note']}")}
            if self.readable(spec, cells, data, comma) >= 0.6:
                self.ctx.flags["depth interval from TOP / BOTTOM columns"] += 1
                return spec
        return None

    def override_positions(self, t, clean, data, comma):
        """A person's position columns: override 'positions': [{'value_head' | 'top_head' + 'bottom_head': '<regex on the printed heading>' (or
        'value_col' ...), 'unit', 'axis', 'quote', 'page', 'why'}] (Murton 2021 Table 5: the heading 'Depth (m below ground surface)' was
        extracted as 'Depth surface)'). The quote, when given, must be in the document; the column must read as positions."""
        out = []
        cells, hr = t["cells"], clean["header_rows"]
        for z in (clean.get("override") or {}).get("positions") or []:
            if z.get("unit") not in ("m", "cm", "mm", "ft") or (z.get("axis") or "depth_below_surface") not in AXES:
                continue
            if z.get("quote") and not self.idx.has_quote(str(z["quote"]), z.get("page"))[0]:
                self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: positions override quote not found in the document: not applied")
                continue
            cols = {}
            for k in ("top", "bottom", "value"):
                if z.get(f"{k}_col"):
                    cols[k] = _col(z[f"{k}_col"])
                elif z.get(f"{k}_head"):
                    cols[k] = next((c for c in range(1, len(cells[0]) + 1) if re.search(z[f"{k}_head"], heading_of(cells, hr, c))), None)
            if not cols or not all(cols.values()):
                continue
            spec = {"axis": z.get("axis") or "depth_below_surface", "unit": z["unit"], "top_col": cols.get("top"), "bottom_col": cols.get("bottom"),
                    "value_col": cols.get("value"), "part": None, "tail": False, "how": "person",
                    "heading": " / ".join(heading_of(cells, hr, c) for c in cols.values()),
                    "note": f"position column named by a person: {ws(z.get('why') or '')[:120]}"
                            + (f" (p{z.get('page') or '?'}: {ws(z['quote'])[:80]!r})" if z.get("quote") else "")}
            if self.readable(spec, cells, data, comma) >= 0.6:
                out.append(spec)
                self.ctx.flags["position columns named by a person (override positions)"] += 1
        return out

    def read_position(self, spec, row, comma):
        """One position of a row by its spec -> dict(top, bottom, value[, unit]) or None."""
        if spec.get("label"):
            return None
        if spec["top_col"] and spec["bottom_col"]:
            a, z = parse_depth_text(row[spec["top_col"] - 1], comma), parse_depth_text(row[spec["bottom_col"] - 1], comma)
            if a and z and a["value"] is not None and z["value"] is not None:
                return {"top": a["value"], "bottom": z["value"], "value": None}
            if a and a["value"] is not None and not ws(row[spec["bottom_col"] - 1]):
                return {"top": None, "bottom": None, "value": a["value"]}
            return None
        txt = row[spec["value_col"] - 1]
        if spec.get("part"):
            txt = position_part(txt, *spec["part"])
        d = parse_depth_text(txt, comma)
        if d is None and spec.get("tail"):
            tt, u = position_tail(txt)
            d = parse_depth_text(tt, comma) if tt else None
            if d is not None and u:
                d["unit"] = u
        return d

    def readable(self, spec, cells, data, comma):
        cols = [c for c in (spec["top_col"], spec["value_col"]) if c]
        n = ok = 0
        for r in data:
            if not any(ws(cells[r][c - 1]) for c in cols):
                continue
            n += 1
            ok += 1 if self.read_position(spec, cells[r], comma) else 0
        return ok / n if n >= 2 else 0.0

    def label_depth_unit(self):
        """The unit of a depth printed in brackets at the end of the sample labels ('BH11-100 (65-70)'), learnt from a table of the document whose
        depth column holds the same range as the label on at least three rows (Pumple: 'Depth (cm)' = '(65-70)'). None when no table shows it."""
        if "_label_unit" in self.__dict__:
            return self._label_unit
        self._label_unit = None
        for tid, clean in self.accepted.items():
            t = self.by_id.get(tid)
            idc = clean.get("id_col")
            if t is None or not idc:
                continue
            for s in clean.get("positions") or []:
                if not s["axis"].startswith("depth") or not s.get("value_col"):
                    continue
                agree = 0
                for row in t["cells"]:
                    m = _LABEL_RANGE.search(ws(row[idc - 1]))
                    d = parse_depth_text(row[s["value_col"] - 1])
                    if m and d and d["top"] is not None and (float(m.group(1)), float(m.group(2))) == (d["top"], d["bottom"]):
                        agree += 1
                if agree >= 3:
                    self._label_unit = (s["unit"], f"{self.printed_label(t) or t['table_id']} p{t.get('page')}", s["axis"])
                    return self._label_unit
        return None

    def table_depth_unit(self, t, clean):
        """The depth unit a table prints: its depth position's unit, else a heading that names a depth with its unit, even one the position
        step did not use ('mean depth (m)' whose cells lost their decimal points, Schirrmeister 2026 Table 2). None when it prints none."""
        for s_ in clean.get("positions") or []:
            if s_["axis"].startswith("depth"):
                return s_["unit"], s_["axis"]
        cells, hr = t["cells"], clean["header_rows"]
        for c in range(1, len(cells[0]) + 1):
            cl = classify_position_heading(heading_of(cells, hr, c))
            if cl and cl[0] == "depth_below_surface" and cl[1]:
                return cl[1], cl[0]
        return None

    def label_rules(self, t, clean):
        """A person's rule for depths printed in the sample labels of a document: override 'label_depth': {'rules': [{'rx': regex with groups
        top + bottom (an interval) or run_bottom (the bottom of the core run the sample was cut from)}], 'unit', 'axis', 'quote', 'page', 'why'}.
        The quote must be in the document. -> the rule dict or None."""
        z = (clean.get("override") or {}).get("label_depth")
        if not isinstance(z, dict) or z.get("unit") not in ("m", "cm", "mm") or not z.get("rules"):
            return None
        key = "_label_rule_ok"
        if key not in self.__dict__:
            ok = not z.get("quote") or self.idx.has_quote(str(z["quote"]), z.get("page"))[0]
            if not ok:
                self.ctx.internal_errors.append(f"{self.doc_id}: label_depth quote not found in the document: not applied")
            self.__dict__[key] = ok
        return z if self.__dict__[key] else None

    def label_depth(self, t, clean, label):
        """The depth a sample label prints (2026-10-20, R2-06/31/32/36/108) -> (spec, position dict) or None:
          a person's label rule for the document (Pumple 2016: 'BH12-74-65-70' = 65-70 cm; 'BH12-193', 'BH12E-286-8-Top' = cut from the core run
            whose bottom is at 193 / 286 cm: an inferred bottom only);
          a bracketed range at the end ('BH11-100 (65-70)') in the unit a table of the document shows for it (label_depth_unit) or the table's;
          a range at the end after a space, '_' or '/' with its unit or with decimals ('Bbg 19 4.2-4.4', 'GD-1_0.66-0.67', 'PG 2108 34-34.5 cm')
            in the unit printed in the label, else the unit of the table's depth heading."""
        lab = _DASHES_ALL.sub("-", ws(label))
        if not lab:
            return None
        z = self.label_rules(t, clean)
        if z:
            axis = z.get("axis") or "depth_below_surface"
            src = f"(p{z.get('page') or '?'}: {ws(z.get('quote') or '')[:90]!r})" if z.get("quote") else ""
            for rule in z["rules"]:
                m = re.search(rule["rx"], lab)
                if not m:
                    continue
                g = m.groupdict()
                if g.get("top") is not None and g.get("bottom") is not None:
                    top, bot = float(g["top"]), float(g["bottom"])
                    run = float(g["run_bottom"]) if g.get("run_bottom") else None
                    if top >= bot or (run is not None and bot > run):
                        continue
                    return ({"axis": axis, "unit": z["unit"], "how": "label", "heading": "",
                             "note": f"depth interval read from the sample label {label!r} by the document's label convention {src}"},
                            {"top": top, "bottom": bot, "value": None})
                if g.get("run_bottom") is not None:
                    return ({"axis": axis, "unit": z["unit"], "how": "label", "heading": "", "note": None},
                            {"top": None, "bottom": float(g["run_bottom"]), "value": None, "basis": "inferred",
                             "derivation": (f"label {label!r}: the number is the bottom of the depth range of the core run the sample was cut from "
                                            f"{src}; the sample lies at or above it, its own top and bottom are not printed")})
        m = _LABEL_RANGE.search(lab)
        if m:
            lu = self.label_depth_unit()
            tu = None if lu else self.table_depth_unit(t, clean)
            unit, axis, how = (lu[0], lu[2], f"as in {lu[1]}, where the label range equals the depth column") if lu else \
                ((tu[0], tu[1], "the unit of the table's depth heading") if tu else (None, None, None))
            if unit:
                return ({"axis": axis, "unit": unit, "how": "label", "heading": "", "note": f"depth read from the sample label {label!r}: in {unit} {how}"},
                        {"top": float(m.group(1)), "bottom": float(m.group(2)), "value": None})
        m = _LABEL_TAIL.search(lab)
        if m and (m.group(3) or ("." in m.group(1) + m.group(2) or "," in m.group(1) + m.group(2))):
            top, bot = (float(x.replace(",", ".")) for x in (m.group(1), m.group(2)))
            if top < bot:
                if m.group(3):
                    unit, axis, how = m.group(3), "depth_below_surface", "printed in the label"
                else:
                    tu = self.table_depth_unit(t, clean)
                    unit, axis, how = (tu[0], tu[1], "the unit of the table's depth heading") if tu else (None, None, None)
                if unit:
                    return ({"axis": axis, "unit": unit, "how": "label", "heading": "", "note": f"depth interval read from the sample label {label!r} ({how})"},
                            {"top": top, "bottom": bot, "value": None})
        return None

    @staticmethod
    def depth_contradicts(printed, lab_d, unit_p, unit_l):
        """True when a printed depth (value or interval) lies outside the interval the label prints (both in metres, 0.5 % tolerance)."""
        if lab_d.get("top") is None or lab_d.get("bottom") is None:
            return False
        fp, fl = _UNIT_M.get(unit_p), _UNIT_M.get(unit_l)
        if fp is None or fl is None:
            return False
        lo, hi = lab_d["top"] * fl, lab_d["bottom"] * fl
        tol = 0.005 * max(abs(hi), 1e-9)
        pts = [x * fp for x in (printed.get("value"), printed.get("top"), printed.get("bottom")) if x is not None]
        return bool(pts) and any(x < lo - tol or x > hi + tol for x in pts)

    _ATTRIBUTE_HEAD = re.compile(r"(?i)^\s*(?:soil\s+)?(?:horizon|material|sample\s+material|dated\s+material|unit|cryolithological\s+unit|"
                                 r"stratigraphic\s+unit|genetic\s+unit|facies|lithology|lithofacies|sediment|sediment\s+type|type|description|"
                                 r"layer|stratum|epoch|period|age|cryostructure|cryotexture|горизонт|материал|отложени\w*|описание|слой|"
                                 r"sample\s+pre-?\s*treatment|pre-?\s*treatment|treatment|(?:iw|wedge|ice[\s-]wedge|sample)\s+position|position\s+in\b|method|"
                                 r"remarks?|comments?|notes?|water\s+type|type\s+of\s+(?:water|material|sample))\b")   # (source-complete review, 2026-10-27, Strauss 2010 'Remarks')
    _ID_HEAD = re.compile(r"(?i)\bsample\b|\bID\b|\bno\.|#|\bname\b|\blabel\b")

    def guard_feature(self, t, clean):
        """A 'feature' column that holds an attribute of each sample (a horizon, a dated material, a stratigraphic unit, a description; 2026-10-20:
        a pre-treatment code, Wolter 2017; a position in the wedge, Campbell-Heaton 2020) is not the core, profile or section: grouping on it
        merged profiles or split one core. The table's rows then stay together on one feature.
        An id column whose heading names a distance or a depth while the 'feature' column is the sample id column, filled and distinct on every
        row (Grinter 2017 Table 5: 'Horizontal Distance (cm)' became the label, 'Sample ID' the feature): the two are swapped back."""
        fc = clean.get("feature_col")
        if not fc or (clean.get("override") or {}).get("feature_col"):
            return
        head = heading_of(t["cells"], clean["header_rows"], fc)
        idc = clean.get("id_col")
        if idc and idc != fc and not (clean.get("override") or {}).get("id_col"):
            id_head = heading_of(t["cells"], clean["header_rows"], idc)
            rows_ = [r for i, r in enumerate(t["cells"]) if (i + 1) not in set(clean["header_rows"])]
            fvals = [ws(r[fc - 1]) for r in rows_]
            if (re.search(r"(?i)distance|depth|height|elevation|altitude", id_head) and self._ID_HEAD.search(head) and rows_
                    and sum(1 for v in fvals if v) >= 0.9 * len(rows_) and len(set(v for v in fvals if v)) >= 0.9 * len(rows_)):
                clean["id_col"], clean["feature_col"] = fc, None
                clean["fill_down_cols"] = [c for c in clean["fill_down_cols"] if c != fc]
                self.ctx.mappings_corrected["id column was a distance or depth, the 'feature' column the sample ids: swapped"] += 1
                return
        vals = [ws(r[fc - 1]) for i, r in enumerate(t["cells"]) if (i + 1) not in set(clean["header_rows"]) and ws(r[fc - 1])]
        attr = bool(self._ATTRIBUTE_HEAD.match(head)) and bool(vals)
        if attr:
            clean["feature_col_attribute"] = fc
            clean["feature_col"] = None
            if fc in clean["fill_down_cols"] and fc != clean.get("id_col"):
                clean["fill_down_cols"] = [c for c in clean["fill_down_cols"] if c != fc]
            self.ctx.mappings_corrected["feature column is an attribute of each sample (horizon, material, unit ...): not used to group the rows"] += 1

    # scope words: what the samples of a table are when they are not permafrost material (the coding assistant's central scope step reads the tag)
    _SCOPE_CUES = (
        ("water", re.compile(r"(?i)\b(?:stream|river|creek|runoff|run-off|surface|lake|pond|spring|sump|ponded|mine|ground|deep|borehole|well|"
                             r"rain|snow|precipitation|sea|tap)\s*-?\s*waters?\b|\bgroundwaters?\b|\brunoff\b|\bprecipitation\b|\bsnow\s*(?:pack|melt|patch)"
                             r"|\b(?:stream|river|creek|lake|pond|spring)\s+(?:water\s+)?samples?\b|\bYSI\b|\bsondes?\b")),
        ("marine", re.compile(r"(?i)\b(?:marine|shelf|offshore|sea[\s-]?floor|seabed|sub-?sea)\s+(?:surface\s+)?sediments?\b|\b(?:shelf|marine)\s+(?:cores?|samples?)\b")),
        ("lake", re.compile(r"(?i)\b(?:lake|lacustrine|thermokarst[\s-]+lake|alas[\s-]+lake|pond)\s+(?:sediments?|cores?|deposits?)\b|\blimnic\b")),
        ("other", re.compile(r"(?i)\bthermistors?\b|\bground\s+temperatures?\b(?!.*\bsample)")))

    def table_scope(self, t, clean):
        """'<kind>: <reason>' when the whole table is out of scope (a person's override first; else a caption that names water, marine, lake or
        thermistor data), else None. Never deletes anything: the samples are tagged [scope:out:...] in sample.note."""
        ovr = clean.get("override") or {}
        if ovr.get("scope"):
            return ws(ovr["scope"])
        if {e["variable"] for e in clean["columns"]} == {"sample_temperature"} and not clean.get("id_col"):
            return "other: a table of depths and ground temperatures only (a thermistor or cable profile), not samples"   # GSC OF8492, OF7231 (R2-34)
        cap = ws(" ".join([t.get("caption") or "", self.printed_label(t) or ""]))
        pf = bool(re.search(r"(?i)ground[\s-]?ice|ice[\s-]?wedges?|massive\s+ice|permafrost|frozen|yedoma|ice\s+complex|active\s+layer", cap))
        for kind, rx in self._SCOPE_CUES:
            if pf or (kind == "water" and re.search(r"(?i)\bcores?\b|sediments?|soils?\b", cap)):
                continue                                      # the caption also names permafrost material: the rows decide
            m = rx.search(cap)
            if m:
                return f"{kind}: caption names {m.group(0)!r}"
        return None

    @staticmethod
    def _row_range(spec):
        """'4-10' / '7' / [4, 10] -> set of row numbers (1-based)."""
        if isinstance(spec, (list, tuple)) and len(spec) == 2:
            return set(range(int(spec[0]), int(spec[1]) + 1))
        a, _, b = str(spec).partition("-")
        return set(range(int(a), int(b or a) + 1))

    def review_rows(self, t):
        """{row index: review dict} of this table from the coordinate review; a row the review does not name (a row given back to the data by
        the heading repair, 2026-10-16) takes the review entry of the row above it in the table (or below it for the first rows)."""
        rv = getattr(self.ctx, "site_review", None) or {}
        if not rv:
            return {}
        part = self.tj.get("part") or ""
        got = {r: rv.get((self.src, part, t.get("page"), t["index"], r + 1)) for r in range(len(t["cells"]))}
        if not any(got.values()):
            return {}
        last, out = None, {}
        for r in range(len(t["cells"])):
            last = got[r] or last
            out[r] = last
        first = next(v for v in got.values() if v)
        return {r: (v or first) for r, v in out.items()}

    @staticmethod
    def review_pattern(v, label):
        """The part of a review entry's site label that names this row's sample ('OC-A-*' of 'LC-1-*; LC-2-*; OC-A-*; OC-B *' for OC-A-12), when
        the entry lists several places to split (2026-10-20, R2-74: OC-A outcrop samples were filed under the lake core LC-1). None otherwise."""
        if not v or not (v.get("split_needed") or "").startswith("yes") or ";" not in (v.get("site_label_as_given") or "") or not label:
            return None
        norm = lambda x: re.sub(r"\s*\*", "*", re.sub(r"\s+", " ", x.strip().casefold()))
        lab = norm(label)
        for pt in (x.strip() for x in v["site_label_as_given"].split(";")):
            if pt and "*" in pt and fnmatch.fnmatchcase(lab, norm(pt)):     # a list of single labels ('K2-5; K2-9') is one place: no split
                return pt
        return None

    def apply_review(self, v, loc, flabel, pattern=None):
        """The place of a group of rows after the coordinate review. Review bases document_table / document_text / document_figure: the reviewed
        point and radius (a stored site that held several places becomes one site per place). gazetteer_needs_PI and document_none: the
        loader's point (else the stored one) is kept, its radius widened to reach the proposed point, and the site note says why."""
        ctx = self.ctx
        try:
            pl, po = float(v["proposed_lat"]), float(v["proposed_lon"])
            pu = float(v["proposed_unc_m"] or 0) or 10.0
        except (TypeError, ValueError):
            pl = po = pu = None
        line = v["review_line"]
        quote = (re.findall(r"'([^']*\d[^']*)'", v.get("evidence") or "") or [""])[0][:120]
        split = (v.get("split_needed") or "").startswith("yes")
        if v["basis"] in REVIEW_APPLY and pl is not None:
            ctx.flags[f"positions from the coordinate review ({v['basis']})"] += 1
            name = (re.sub(r"[-\s]*\*$", "", pattern).strip() or pattern) if (split and pattern) else (
                review_place_name(v) if split else ((loc or {}).get("site_name") or v["site_name_as_stored"]))
            acc = "place_name_only" if pu > 1000 else ("rounded_coordinates" if pu > 100 else "precise_method_unstated")
            # (source-complete review, 2026-10-27, Tam 2009, Schirrmeister 2025, Duguay 2013) coords_as_given: the printed position when the evidence quotes one, else
            # the review's numbers as written in the review file; f'{x:g}' cut them to 6 digits ('73.34055' -> '73.3405') and the precision
            # check then reported false 'stated uncertainty < implied' issues
            if quote and not re.search(r"°|º|[NSEW]\b|\d+\.\d+\s*[,;/ ]\s*-?\d+\.\d+|\b\d{2}\s+\d{2}\s", quote):
                quote = ""
            return {"lat": pl, "lon": po, "lat_as_given": quote or ws(v["proposed_lat"]), "lon_as_given": "" if quote else ws(v["proposed_lon"]),
                    "site_name": name,
                    "how": f"coordinate review, hpc/literature_site_corrections.csv line {line} ({v['basis']}; {ws(v.get('note'))[:90]})",
                    "locator": f"p{v.get('page') or '?'}: {ws(v.get('evidence'))[:150]}", "review": line,
                    "gaz": {"accuracy": acc, "unc": pu, "basis": "inferred_from_decimal_precision" if pu <= 100 else "class_default_convention"}}
        base = loc
        if base is None:
            try:
                cl, co, cu = float(v["current_lat"]), float(v["current_lon"]), float(v["current_unc_m"] or 10)
            except (TypeError, ValueError):
                return None
            base = {"lat": cl, "lon": co, "lat_as_given": f"{cl:g}", "lon_as_given": f"{co:g} (as stored before the review; not printed)",
                    "site_name": v["site_name_as_stored"], "how": "the stored point", "locator": "", "gaz": {"accuracy": "rounded_coordinates", "unc": cu,
                                                                                                         "basis": "class_default_convention"}}
        unc0 = (base.get("gaz") or {}).get("unc") or max(radius_m(base["lat"], base.get("lat_half_deg") or 0, base.get("lon_half_deg") or 0), 10.0)
        unc = unc0
        if pl is not None:
            unc = max(unc0, _km(base["lat"], base["lon"], pl, po) * 1000.0 + pu)
        ctx.flags[f"coordinate review {v['basis']}: point kept, radius widened, PI to decide"] += 1
        return dict(base, how=f"{base['how']}; coordinate review line {line} ({v['basis']}, {ws(v.get('note'))[:90]}): the radius covers the proposed "
                              f"point {('%.4f %.4f' % (pl, po)) if pl is not None else '(none)'}; waits for the PI", review=line,
                    gaz={"accuracy": "place_name_only" if unc > 1000 else "rounded_coordinates", "unc": round(unc, 1),
                         "basis": "inferred_from_conflicting_sources"})

    def row_overrides(self, clean):
        """{row: {scope, material}} from the override's 'rows': {'2-5': {'scope': 'water: precipitation', 'material': 'MAT_WATER_REF'}}."""
        out = {}
        for rng, rule in ((clean.get("override") or {}).get("rows") or {}).items():
            for r in self._row_range(rng):
                out[r] = rule
        return out

    def row_sites(self, t, clean):
        """{row: place} from the override's 'row_sites': [{'rows': '4-10', 'name': ..., 'lat_cell': 'R7C1', 'lon_cell': 'R8C1'}]: a person says
        which rows belong to which place and which cells of the table print its coordinates; the numbers are read from those cells by code."""
        out = {}
        for rs in (clean.get("override") or {}).get("row_sites") or []:
            pt = {"name": ws(rs.get("name") or "")[:120]}
            try:
                (lr, lc), (orow, oc) = [map(int, re.fullmatch(r"R(\d+)C(\d+)", rs[k]).groups()) for k in ("lat_cell", "lon_cell")]
                la = coordinate_from_cell(t["cells"][lr - 1][lc - 1], "lat")
                lo = coordinate_from_cell(t["cells"][orow - 1][oc - 1], "lon")
            except (KeyError, TypeError, AttributeError, IndexError, ValueError):
                la = lo = None
            if la and lo:
                pt.update(lat=la["value"], lon=lo["value"], lat_as_given=la["as_given"], lon_as_given=lo["as_given"], lat_half_deg=la["half_deg"],
                          lon_half_deg=lo["half_deg"], how="coordinates printed in the table, rows assigned by a person (extract_mapping_overrides.json)",
                          locator=f"{self.locator(t, lr - 1, lc - 1)} / {self.locator(t, orow - 1, oc - 1)}")
            else:
                self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: row_sites override: no coordinates read from {rs.get('lat_cell')} {rs.get('lon_cell')}")
            for r in self._row_range(rs.get("rows", "0")):
                out[r] = pt
        return out

    def table_zero_offset(self, t, clean):
        """A depth zero point a person stated for this table (a continuation page whose statement is on the previous page):
        override 'depth_offset': {'add': 111, 'unit': 'cm', 'quote': '...', 'page': 49}. The quote must be in the document."""
        z = (clean.get("override") or {}).get("depth_offset")
        if not isinstance(z, dict) or z.get("add") is None:
            return None
        if z.get("quote") and not self.idx.has_quote(str(z["quote"]), z.get("page"))[0]:
            self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: depth_offset quote not found in the document: not applied")
            return None
        return {"add": float(z["add"]), "unit": z.get("unit") or "cm", "text": ws(z.get("quote") or "")[:240], "page": z.get("page")}

    def hemisphere_of(self, t, clean, which):
        """'W' / 'S' when the heading of the longitude / latitude column prints the hemisphere ('Long. (°W)', 'Longitude W'), else None."""
        c = clean.get("lon_col" if which == "lon" else "lat_col")
        if not c:
            return None
        head = heading_of(t["cells"], clean.get("header_rows") or [], c)
        if which == "lon" and re.search(r"(?i)\(\s*°?\s*W\s*\)|°\s*W\b|\bW(?:est)?\s*$|\blong\w*\.?\s*W\b|west", head):
            return "W"
        if which == "lat" and re.search(r"(?i)\(\s*°?\s*S\s*\)|°\s*S\b|south", head):
            return "S"
        return None

    def cell_coord(self, t, clean, cell, which):
        """coordinate_from_cell plus the hemisphere the heading prints: '139.323' under 'Long. (°W)' is -139.323 (Utting 2012 p121)."""
        v = coordinate_from_cell(cell, which)
        if v and v["value"] > 0 and not re.search(r"[NSEW]", ws(cell)) and self.hemisphere_of(t, clean, which):
            v = dict(v, value=-v["value"], as_given=f"{v['as_given']} ({self.hemisphere_of(t, clean, which)} by the column heading)")
        return v

    def guard_coordinate_columns(self, t, clean):
        """lat/lon columns must be coordinates: a heading that names them (lat, lon, coordinates, N, E, °) or cells with a hemisphere or degree
        sign, and not a measurement column. Frank-Fahle 2013 Table 2: 'water content' and 'N (%)' were read as latitude and longitude and put
        11 of 12 sites in the Greenland Sea."""
        la, lo = clean.get("lat_col"), clean.get("lon_col")
        if not (la and lo):
            return
        meas = {e["col"] for e in clean["columns"]}
        hr = clean["header_rows"]
        ok = True
        for c in (la, lo):
            head = heading_of(t["cells"], hr, c)
            cells = [ws(r[c - 1]) for i, r in enumerate(t["cells"]) if (i + 1) not in set(hr) and ws(r[c - 1])]
            named = re.search(r"(?i)\blat|\blon|coord|northing|easting|°|широт|долгот|^\s*[NSEW]\s*$|\([NSEW]\)", head)
            marked = cells and sum(1 for x in cells if re.search(r"[°º˚◦′'NSEW]", x)) >= 0.5 * len(cells)
            if c in meas or not (named or marked):
                ok = False
        if not ok:
            clean["lat_col"] = clean["lon_col"] = None
            self.ctx.mappings_corrected["lat/lon columns that are not coordinates (no coordinate heading, or a measurement column): ignored"] += 1

    def register_site_table(self, t, clean, sample_table=False):
        """Coordinates by name: a site table, or a sample table that has lat/lon columns (its sample labels are then known places for the other
        tables of the paper). A label with two different positions is ambiguous and is not used."""
        hr = set(clean["header_rows"])
        name_col = (clean.get("id_col") or clean.get("feature_col") or 1) - 1
        bad = getattr(self, "ambiguous_points", None)
        if bad is None:
            bad = self.ambiguous_points = set()
        # UTM: the zone stated by the table (caption, notes) or else by the document as a whole (exactly one zone named)
        frame = utm_frame(table_text(t)) or self.utm_doc
        for r, row in enumerate(t["cells"]):
            if r + 1 in hr:
                continue
            la = self.cell_coord(t, clean, row[clean["lat_col"] - 1], "lat")
            lo = self.cell_coord(t, clean, row[clean["lon_col"] - 1], "lon")
            if not (la and lo):
                u = utm_pair_from_cells(row[clean["lat_col"] - 1], row[clean["lon_col"] - 1], frame)
                if u:
                    la, lo = u
                    self.ctx.flags["positions read from UTM eastings / northings (zone stated in the document)"] += 1
            nm = ws(row[name_col])
            if la and lo and abs(la["value"]) < MIN_ABS_LAT:
                self.ctx.flags[f"coordinates-table rows below {MIN_ABS_LAT:g} deg latitude ignored (codes or ids read as coordinates)"] += 1
                continue
            if la and lo and nm:
                key = squash(nm)
                pt = {"name": nm, "lat": la["value"], "lon": lo["value"], "lat_as_given": la["as_given"], "lon_as_given": lo["as_given"],
                      "lat_half_deg": la["half_deg"], "lon_half_deg": lo["half_deg"], "locator": self.locator(t, r), "table_id": t["table_id"],
                      "how": "coordinates table of the same document" + (" (a sample table with lat/lon columns)" if sample_table else "")}
                if la.get("crs"):
                    pt.update(crs_as_given=la["crs"], unc_floor_m=la["unc_floor_m"], how=pt["how"] + f" (UTM; {la['method']})")
                prev = self.site_points.get(key)
                if key in bad:
                    continue
                if prev is not None and (abs(prev["lat"] - pt["lat"]) > 1e-6 or abs(prev["lon"] - pt["lon"]) > 1e-6):
                    del self.site_points[key]
                    bad.add(key)
                    continue
                self.site_points.setdefault(key, pt)
        if not sample_table:
            self.ctx.site_tables += 1

    @staticmethod
    def _token_boundary(longer, n):
        """True when longer[n:] starts a new token: a separator, or a letter after a digit ('H044|GW', 'W08|GW', 'H046|D'; not 'H044|1', 'MW09B|D')."""
        return not longer[n].isalnum() or (longer[n - 1].isdigit() and longer[n].isalpha())

    def point_of_label(self, label):
        """The known place a sample label names (2026-10-14): the label itself; else the longest known name that begins the label at a token
        boundary ('GL1 SW', 'H044b GW', 'H044GW', 'BH-3 / 2.5 m' -> GL1, H044b, H044, BH-3; 'H0441' is not H044, 'MW04' is not W04);
        else the one place whose name begins with the label at a token boundary ('GL3' -> GL3GW; two such places at different positions:
        none). None when no known place matches. A name met only inside a label never counts: it placed MW04 and WW04A at W04."""
        lab = ws(label or "")
        if not lab or not self.site_points:
            return None
        p = self.site_points.get(squash(lab))
        if p is not None:
            return p
        low, best, longer = _sep_norm(lab), None, []          # 'Bannoe-2 Lake' and 'Bannoe 2' compare alike
        for p in self.site_points.values():
            nm = _sep_norm(p["name"])
            if 2 <= len(nm) < len(low) and low.startswith(nm) and self._token_boundary(low, len(nm)):
                if best is None or len(nm) > len(best[0]):
                    best = (nm, p)
            elif 3 <= len(low) < len(nm) and nm.startswith(low) and self._token_boundary(nm, len(low)):
                longer.append(p)
        if best:
            return best[1]
        if longer and len({(round(q["lat"], 5), round(q["lon"], 5)) for q in longer}) == 1:
            return longer[0]
        return None

    # ---- the source row ----
    def source_bundle(self, con, ref_con):
        """The source row as its own bundle (None when the DOI is already a source: its id is used and nothing is added)."""
        row = None
        if self.doi:
            row = (ref_con or con).execute("SELECT source_id FROM source WHERE lower(doi)=lower(?)", (self.doi,)).fetchone()
        self.src, self.src_exists = (row[0] if row else self.source_id()), bool(row)
        self._sc_con = ref_con or con                 # (source-complete review, 2026-10-27) read for the datasets literature_load_rules.csv links (sc_link)
        if row:
            return None
        b = Bundle(f"extract_{safe_name(self.doc_id)}_source", f"source record of {self.doc_id}", "paper_source",
                   ["built by hpc/extract_tables.py: tables found with pdfplumber / XML / text, mapped by the local LLM, values copied by code"])
        dt = SOURCE_TYPE.get((self.meta.get("doctype") or "").lower().replace(" ", ""), "journal_article" if self.doi else "report")
        paths = self.tj.get("paths", {})
        local = paths.get("pdf") or paths.get("xml") or paths.get("text") or ""
        lang = (self.meta.get("language") or "").strip()
        # (decision of the authors, 2026-11-12) an article whose own licence is open (CC BY, open government) is recorded with it, from the evidence in
        # hpc/data/literature_licences.csv (Crossref licence records); every other article stays publisher_copyright
        lic = literature_licences().get((self.doi or "").lower())
        note = (self.meta.get("licence_note") or "facts (table values) extracted from the article")
        if lic:
            note = f"article published under {lic[0]} ({lic[1]}); {note}"
        b.add("source", {"source_id": self.src, "source_type": dt, "doi": self.doi or None,
                         "handle_or_url": f"https://doi.org/{self.doi}" if self.doi else None, "citation": citation_of(self.meta),
                         "year": int(self.meta["year"]) if str(self.meta.get("year") or "").isdigit() else None,
                         "language": lang if len(lang) == 2 else None, "licence_code": lic[0] if lic else "publisher_copyright",
                         "licence_note": note[:400],
                         "is_compilation": 0, "retrieved_on": TODAY,
                         "local_copy": ("$DATA/" + local.split("/psdb/", 1)[-1]) if "/psdb/" in local else (local or None),
                         "local_copy_md5": self.tj.get("md5"),
                         "note": f"tables extracted by hpc/extract_tables.py v{VERSION} (route {self.tj.get('route')}); the article is a source of facts, its text is not stored"})
        return b

    # ---- location ----
    def doc_sites_located(self):
        uniq = {}
        for cm in self.accepted.values():
            s = cm["site"]
            if s.get("lat") is not None:
                uniq[(s["lat"], s["lon"])] = {"lat": s["lat"], "lon": s["lon"], "lat_as_given": s["lat_as_given"], "lon_as_given": s["lon_as_given"],
                                              "lat_half_deg": s["lat_half_deg"], "lon_half_deg": s["lon_half_deg"], "site_name": s["name"],
                                              "how": "sentence of the text (another table of the same document)", "locator": f"sentence: {s['coord_quote'][:120]}"}
        return list(uniq.values())

    def location_for(self, t, clean, flabel, grp, row_sites=None):
        """Where is this feature? Order: cells a person pointed at for these rows (overrides 'row_sites'), lat/lon columns of the table,
        a coordinates table of the document, the cited sentence, the gazetteer file, the single located site of the document. None -> the rows
        are not loaded."""
        rs = (row_sites or {}).get(grp[0][0] + 1) if grp else None
        if rs and rs.get("lat"):
            return dict(rs, site_name=rs["name"])
        fl = squash(flabel or "")
        if clean.get("lat_col") and clean.get("lon_col"):
            for r, row in grp:
                la = self.cell_coord(t, clean, row["cells"][clean["lat_col"] - 1], "lat")
                lo = self.cell_coord(t, clean, row["cells"][clean["lon_col"] - 1], "lon")
                if la and lo and abs(la["value"]) >= MIN_ABS_LAT:
                    return {"lat": la["value"], "lon": lo["value"], "lat_as_given": la["as_given"], "lon_as_given": lo["as_given"],
                            "lat_half_deg": la["half_deg"], "lon_half_deg": lo["half_deg"], "site_name": flabel or clean["site"]["name"],
                            "how": "lat/lon columns of the same table", "locator": self.locator(t, r, clean["lat_col"] - 1)}
        if fl and fl in self.site_points and self.usable_point(self.site_points[fl], flabel, t):
            p = self.site_points[fl]
            return dict(p, site_name=p["name"])
        p = self.point_of_label(flabel) if fl else None          # 'GL1 SW' -> the place GL1 (2026-10-14; replaces 'name contained anywhere')
        if p is not None and self.usable_point(p, flabel, t):
            return dict(p, site_name=p["name"], by_prefix=True, how=p["how"] + " (the label begins with or is the beginning of this place name)")
        pairs = find_coordinate_pairs(flabel) if flabel and len(flabel) >= 12 else []
        if len(pairs) == 1 and abs(pairs[0]["lat"]) >= MIN_ABS_LAT:     # a section title that prints its profile's coordinates (2026-10-16)
            p = pairs[0]
            return {"lat": p["lat"], "lon": p["lon"], "lat_as_given": p["lat_as_given"], "lon_as_given": p["lon_as_given"],
                    "lat_half_deg": p["lat_half_deg"], "lon_half_deg": p["lon_half_deg"], "site_name": flabel.split(";")[0].split(",")[0][:120],
                    "how": "coordinates printed in the section title of the table", "locator": f"{self.locator(t, grp[0][0])} (title above)"}
        s = clean["site"]
        if s.get("lat") is not None and not self.sentence_fits(t, s):
            self.ctx.flags["sentence coordinates not used: the place is not named by the table and the sentence is far from it"] += 1
            s = {}
        if s.get("lat") is not None:
            return {"lat": s["lat"], "lon": s["lon"], "lat_as_given": s["lat_as_given"], "lon_as_given": s["lon_as_given"],
                    "lat_half_deg": s["lat_half_deg"], "lon_half_deg": s["lon_half_deg"], "site_name": s["name"],
                    "how": "sentence of the text", "locator": f"p{s['coord_page'] or '?'} sentence: {s['coord_quote'][:120]}"}
        gz = self.ctx.gazetteer
        g = gz.get((self.doc_id, fl)) or gz.get((self.doc_id, squash(s.get("name") or "")))
        if g is None:                                    # '(whole document: one site)' in the review sheet (empty name): every feature is there.
            g = gz.get((self.doc_id, ""))                # Before 2026-10-14 the document's only entry, whatever its name, took every feature
        if g:
            return {"lat": g["lat"], "lon": g["lon"], "lat_as_given": g["lat_s"], "lon_as_given": g["lon_s"], "lat_half_deg": None,
                    "lon_half_deg": None, "site_name": g["name"], "how": "hpc/extract_site_coordinates.csv (kept by a person)",
                    "locator": "extract_site_coordinates.csv", "gaz": g}
        located = self.doc_sites_located()
        if len(located) == 1 and not flabel and self.names_place(t, located[0].get("site_name")):
            return located[0]                            # another table's sentence point only for a table that names that place (2026-10-16)
        return None

    def usable_point(self, p, label, t):
        """A bare number ('1', '12a') names a place only in the table that lists it: Campbell-Heaton 2020 placed Eureka wedge EU18-W1 at Mokka
        Fjord wedge '1' of another table, 52 km off (2026-10-20, R2-58)."""
        if re.fullmatch(r"\d{1,3}[A-Za-z]?", ws(label or "")) and p.get("table_id") and p["table_id"] != t.get("table_id"):
            self.ctx.flags["a bare number as a feature or sample label: a place of another table not used"] += 1
            return False
        return True

    def names_place(self, t, name):
        """True when the table (caption, notes, cells) names the place: its name, or a word of 5 letters or more of it."""
        if not name:
            return False
        blob = squash(table_text(t) + " " + " ".join(" ".join(r) for r in t.get("cells") or []))
        if squash(name) and squash(name) in blob:
            return True
        return any(len(w) >= 5 and squash(w) in blob for w in re.findall(r"[^\W\d_]+", name) if w.casefold() not in ("island", "river", "creek", "valley", "peninsula", "region", "station", "north", "south", "delta"))

    def sentence_fits(self, t, s):
        """The model's coordinate sentence for this table is used only when the table names its place, or the sentence is within 15 pages of the
        table (agent E, 2026-10-16: the one coordinate sentence of a thesis was handed to every table; 3 of 5 checked were wrong)."""
        q = {"caption": s.get("coord_quote") or ""}
        if self.names_place(t, s.get("name")) and self.names_place(q, s.get("name")):    # the table names the place the sentence locates
            return True
        try:
            return bool(t.get("page") and s.get("coord_page") and abs(int(t["page"]) - int(s["coord_page"])) <= 15)
        except (TypeError, ValueError):
            return False

    # ---- one table -> one bundle ----
    def build_table(self, t, clean, linked):
        """-> (Bundle or None, rows loaded). The bundle holds site, feature, sample, position, measurement, occurrence rows."""
        from gidb import ids, parse
        ctx, src = self.ctx, self.src
        linked = self.sc_linked(linked)
        b = Bundle(f"extract_{safe_name(self.doc_id)}_{t['table_id']}", f"{self.doc_id} {t.get('label') or t['table_id']}", "paper_table",
                   ["built by hpc/extract_tables.py: every value is a table cell copied by code; the mapping model never wrote a number"])
        cells = t["cells"]
        hr = set(clean["header_rows"])
        fill = {c - 1 for c in clean["fill_down_cols"]}
        if "positions" not in clean:                        # a mapping built before the load-step repairs (never: post_validate sets it)
            clean["positions"] = []
        dcols = [c for s in clean["positions"] for c in (s["top_col"], s["bottom_col"], s["value_col"]) if c]
        comma = detect_comma_decimal([cells[r][c - 1] for c in dcols + [e["col"] for e in clean["columns"]]
                                      for r in range(len(cells)) if (r + 1) not in hr], self.meta.get("language"))
        rows, last = [], {}
        skip = set(clean.get("skip_rows") or [])
        vcols = [e["col"] - 1 for e in clean["columns"]]
        zero = self.table_zero_offset(t, clean)            # a depth offset a person stated for this table (a continuation page), or None
        section, row_rules, statement_rows = None, self.row_overrides(clean), set()
        ditto_cols, ditto_used = {}, {c for c in range(len(cells[0])) if any(_DITTO.match(row[c] or "") for row in cells)}
        modal = Counter(tuple(bool(ws(x)) for x in cells[r_]) for r_ in range(len(cells)) if (r_ + 1) not in hr).most_common(1)
        modal = modal[0][0] if modal and modal[0][1] >= 2 else None       # the usual filled-cell pattern of a data row
        for r in range(len(cells)):
            if (r + 1) in hr:
                section = None
                continue
            raw_row = cells[r]
            has_value = any(norm_number(raw_row[c])["kind"] in ("value", "nd") for c in vcols if c < len(raw_row))
            text = ws(" ".join(x for x in raw_row if ws(x)))
            if _ZERO_POINT.search(text):                    # 'Zero point for following samples from this section is at 111 cm depth ...'
                j, blob = r, text                           # the statement may run over the next rows without values (GSC 85-11 p49)
                while j + 1 < len(cells) and (j + 2) not in hr and not any(norm_number(cells[j + 1][c])["kind"] == "value" for c in vcols):
                    j += 1
                    blob += " " + ws(" ".join(x for x in cells[j] if ws(x)))
                statement_rows.update(range(r, j + 1))
                m = _ZERO_AT.search(blob)
                zero = {"text": blob[:240], "page": t.get("page"),
                        "add": float(m.group(1) or m.group(3)) if m else None, "unit": (m.group(2) or m.group(4)) if m else None}
                ctx.flags["depth zero point stated in the table: " + ("offset applied" if m else "recorded, no offset stated")] += 1
            if not has_value and is_title_row(raw_row, 3) and r not in statement_rows:
                section = ws(next(x for x in raw_row if ws(x)))                            # a section title row ('Precipitation', 'LOG', 'ALAS', 'Mak-1; 73.6074 N ...')
            if (r + 1) in skip:
                ctx.rows_skipped["row listed by the model as not a sample (reference value, mean, section title ...)"] += 1
                continue
            row = list(raw_row)
            for c in fill:
                if row[c].strip():
                    if r not in statement_rows:             # a statement row never names the group of the rows below it
                        last[c] = row[c]
                elif c in last:
                    row[c] = last[c]
            for c in range(len(row)):                        # ditto marks repeat the text above them (GSC 85-11 'TYPE OF MATERIAL', R2-17)
                if c in vcols:
                    continue
                if ditto_cols.get(c) and (_DITTO.match(row[c]) or (_DITTO_OCR.match(ws(row[c])) and c in ditto_used)):
                    row[c] = ditto_cols[c]
                    ditto_used.add(c)
                    ctx.flags["ditto marks resolved to the text above them"] += 1
                elif ws(row[c]) and not _DITTO.match(row[c]):
                    ditto_cols[c] = row[c]
            entry = {"cells": row, "raw": raw_row, "zero": zero, "section": section, "rule": row_rules.get(r + 1)}
            merged = self.split_merged_cells(t, entry, vcols, r, modal)
            if merged is False:
                continue
            rows.append((r, entry))
        cols = []
        ocr = bool(t.get("ocr_text"))
        no_head = not clean["header_rows"] and bool(t.get("preamble")) and not clean.get("inherited_from")      # columns assigned from the lines above the grid (text tables; grids without headings)
        for e in clean["columns"]:
            if e.get("person_var"):                         # (verification round 6, 2026-10-29) a person's variable is final: no basis rule after it
                var, note, why = e["variable"], None, None
                ctx.mappings_corrected["person's column variable kept as set (no basis rule after it; R6)"] += 1
            else:
                var, note, why = resolve_variable(e["variable"], e["basis"], e["header"])
            if var is None:
                ctx.cols_kept_verbatim[f"{e['variable']}: {why}"] += 1
                continue
            cols.append(dict(e, final=var, basis_note=note, ocr=ocr, no_head=no_head))
        if ocr:
            ctx.tables_ocr += 1
        if not cols:
            ctx.tables_no_loadable_column += 1
            return None, 0
        id_col = (clean.get("id_col") or 0) - 1
        feat_col = (clean.get("feature_col") or 0) - 1
        own_coords = bool(clean.get("lat_col") and clean.get("lon_col") and feat_col < 0)

        data = []
        # (R6 2026-10-29, GSC 85-11 p51 'N'): in a column of single-letter sample labels (A, B, C ... Q) the letter N is a sample, not 'n'
        letters = [ws(row["cells"][id_col]) for r, row in rows] if id_col >= 0 else []
        letter_ids = len(letters) >= 5 and sum(1 for x in letters if re.fullmatch(r"[A-Za-z](?:\s+\w+)?", x)) >= 0.8 * len(letters)
        for r, row in rows:
            c = row["cells"]
            lab = ws(c[id_col]) if id_col >= 0 else ""
            if lab and AGGREGATE_LABELS.match(lab) and not re.search(r"\d", lab[:3]) and not (letter_ids and len(lab) == 1):
                ctx.rows_skipped["aggregate label (mean, total, n ...)"] += 1
                continue
            lead = [ws(x) for x in c[:3] if ws(x)][:2]      # 'Mean', 'N = 36', 'min-max' in the first cells of a row without a label column (2026-10-16)
            if any(AGGREGATE_LABELS.match(x) and not re.search(r"\d", x[:3]) and (len(x) <= 24 or re.match(r"(?i)n\s*=", x))
                   and not (letter_ids and x == lab and len(x) == 1) for x in lead):
                ctx.rows_skipped["aggregate label (mean, total, n ...)"] += 1
                continue
            if any(REFERENCE_LABELS.match(x) for x in (lab, ws(c[feat_col]) if feat_col >= 0 else "") if x):
                ctx.rows_skipped["reference-value row (permissible limit, background, Clarke value ...)"] += 1
                continue
            if not any(((e["final"] in CATEGORICAL and c[e["col"] - 1].strip()) or norm_number(c[e["col"] - 1])["kind"] in ("value", "nd")
                        or ((e.get("ocr") or e.get("r6_ocr_digits")) and ocr_digits(ws(c[e["col"] - 1]))[1])      # (R6) '-22.s' of an OCR scan
                        or (e["final"] in AGE_VARS and (_MODERN.match(ws(c[e["col"] - 1])) or sc_cell(c[e["col"] - 1], e["final"], e.get("unit"))[0] != c[e["col"] - 1])))
                       for e in cols):                    # (source-complete review, 2026-10-27) 'modern', '11 350 ± 70', '24910 +540/-500' are values
                ctx.rows_skipped["no value in any mapped column (header remnant, unit row, blank)"] += 1
                continue
            data.append((r, row))
        if not data:
            ctx.tables_no_data_rows += 1
            return None, 0
        # a row without a sample id in a table whose rows have ids is the second line of the row above it (Stotler 2008: a row per sampling date
        # under one borehole label). Its values are kept on the sample above when they fill cells that row left empty; otherwise it is not a sample.
        if id_col >= 0 and (id_col + 1) not in clean["fill_down_cols"]:
            n_id = sum(1 for r, row in data if ws(row["cells"][id_col]))
            if n_id >= 0.8 * len(data) and n_id < len(data):
                kept, prev = [], None
                for r, row in data:
                    if ws(row["cells"][id_col]):
                        kept.append((r, row))
                        prev = (r, row)
                        continue
                    filled = [e["col"] - 1 for e in cols if ws(row["raw"][e["col"] - 1])]
                    if prev is not None and filled and all(not ws(prev[1]["raw"][k]) for k in filled):
                        row["attach_to"] = prev[0]
                        kept.append((r, row))
                        ctx.rows_skipped["row without an id: its values kept on the sample of the row above (wrapped row)"] += 1
                    else:
                        ctx.rows_skipped["row without an id under labelled rows: not a sample of its own, not loaded"] += 1
                data = kept
        rowwise = False
        if id_col >= 0 and id_col != feat_col and not own_coords and self.site_points:     # the sample labels are places listed with coordinates in another table
            labs = [ws(row["cells"][id_col]) for r, row in data]
            rowwise = sum(1 for x in labs if self.point_of_label(x) and self.usable_point(self.point_of_label(x), x, t)) >= max(2, 0.6 * len(labs))
            if rowwise and feat_col >= 0:
                # a 'feature' column that names no known place (season, date, water type ...): the rows are placed by their own labels and the
                # column's value is kept with each row (2026-10-14; before, such tables were not loaded). Not for a table with lat/lon columns
                # of its own: it may give the position once per feature, and its feature grouping carries it to the other rows.
                if (clean.get("lat_col") and clean.get("lon_col")) or any(self.point_of_label(ws(row["cells"][feat_col])) for r, row in data):
                    rowwise = False
                else:
                    for r, row in data:
                        row["group_label"] = ws(row["cells"][feat_col])
                    feat_col = -1
                    ctx.flags["feature column names no known place: rows placed by their sample labels"] += 1
            if rowwise:
                own_coords = True
                ctx.tables_placed_by_sample_label += 1
        water_depth = False
        prim = clean["positions"][0] if clean["positions"] else None
        if own_coords and prim and prim["axis"] == "depth_below_surface" and prim["unit"] == "m":
            dvals = []
            for r, row in data:
                d_ = self.read_position(prim, row["cells"], comma)
                if d_ and (d_.get("value") is not None or d_.get("top") is not None):
                    dvals.append(d_["value"] if d_.get("value") is not None else d_["top"])
            if dvals and max(dvals) >= 5:
                water_depth = True
                ctx.flags["depth in metres of samples at distinct places (> 5 m): taken as water depth, no position loaded"] += 1
        groups = defaultdict(list)
        row_sites = self.row_sites(t, clean)                # places a person assigned to row ranges, read from cells of the table
        review = self.review_rows(t)                        # the coordinate review of the stored sites (agent E, 2026-10-16)
        heading_words = {squash(x) for h in clean["header_rows"] if h - 1 < len(cells) for x in cells[h - 1] if ws(x)}
        heading_words |= {squash(heading_of(cells, clean["header_rows"], c)) for c in range(1, len(cells[0]) + 1)}
        heading_words |= {"sample", "samples", "sediment", "sediments", "profile", "profiledeposit", "deposit", "ti", "составотложений", "site",
                          "location", "type", "description", "material", "unit", "horizon"}
        heading_words.discard("")
        last_coord = {}
        n_sections = len({row["section"] for r, row in data if row.get("section")})
        if feat_col < 0 and not own_coords and n_sections >= 2:
            ctx.flags["section titles of a table (two or more) used as its features"] += 1
        for r, row in data:
            key = ws(row["cells"][feat_col]) if feat_col >= 0 else (ws(row["cells"][id_col]) or f"row {r + 1}" if own_coords and id_col >= 0 else "")
            if feat_col < 0 and not own_coords and row.get("section") and (len(row["section"]) >= 12 or n_sections >= 2):
                key = row["section"]                        # a section title over the rows names their profile (BzPM 489/550 exposure tables; 2026-10-20:
                                                            # 'Rim', 'Centre', 'Flood-plain' of Morozova 2007 Tab. 8.1, R2-21)
            if key and squash(key) in heading_words:          # a feature named after a column word or a header row ('sediment', 'Sample')
                key = ""
                ctx.flags["feature label is a heading word of the table: not used as a feature"] += 1
            if r + 1 in row_sites:
                key = row_sites[r + 1]["name"]
            key = self.sc_group_key(t, clean, row, key, id_col, rowwise)       # (source-complete review, 2026-10-27) the borehole / profile, never the sample
            coord = None
            if clean.get("lat_col") and clean.get("lon_col") and feat_col >= 0:
                la = self.cell_coord(t, clean, row["cells"][clean["lat_col"] - 1], "lat")
                lo = self.cell_coord(t, clean, row["cells"][clean["lon_col"] - 1], "lon")
                coord = (round(la["value"], 6), round(lo["value"], 6)) if la and lo else last_coord.get(key)
                last_coord[key] = coord                     # coordinates printed once per feature carry to its next rows
            rv_ = review.get(r)
            pat = self.review_pattern(rv_, ws(row["cells"][id_col]) if id_col >= 0 else "") if rv_ else None
            groups[(key, coord, rv_["review_line"] if rv_ else None, pat)].append((r, row))   # rows at different printed or reviewed places are different places
        if any(k[1] for k in groups) and len({k[0] for k in groups}) < len(groups):
            ctx.flags["feature groups split by the coordinates printed on their rows"] += 1
        s = clean["site"]
        self._water_depth = water_depth
        n_loaded, placed = 0, False
        for (flabel, _coord, rline, pat), grp in groups.items():
            loc = self.location_for(t, clean, flabel, grp, row_sites)
            sc_placed = flabel in (self.__dict__.get("_sc_placed") or set())       # a person's sc_place rule: it wins over the review (SC)
            if rline is not None and not (grp[0][0] + 1) in row_sites and not sc_placed:
                loc = self.apply_review(review[grp[0][0]], loc, flabel, pattern=pat)
            loc = self.sc_location(t, clean, flabel, loc)
            if loc is None:
                rest = grp
                if linked is not None and linked.sources:       # rows that are existing samples need no place: occurrence + assertion
                    rest = []
                    n_hit = self.build_rows(b, t, clean, cols, comma, None, flabel, grp, id_col, linked, feat_label=flabel or None, unmatched=rest)
                    n_loaded += n_hit
                    placed = placed or n_hit > 0
                if rest:
                    ctx.unplaced.append({"doc_id": self.doc_id, "doi": self.doi, "table_id": t["table_id"], "page": t.get("page"), "label": t.get("label"),
                                         "feature": flabel, "site_name": s.get("name"), "rows": len(rest), "variables": "|".join(sorted({e["final"] for e in cols})),
                                         "reason": "no coordinates in the text, the tables of the document or extract_site_coordinates.csv",
                                         "wiley_local_only": int(bool(self.meta.get("wiley_local_only")))})
                    ctx.rows_unplaced += len(rest)
                continue
            placed = True
            own_site = loc["how"].startswith(("lat/lon columns", "coordinates table"))      # a point of its own, named after the feature
            site_name = (flabel if (own_site and flabel and not loc.get("by_prefix")) else (loc.get("site_name") or s.get("name") or flabel
                         or f"{(self.meta.get('authors') or 'paper').split(';')[0].split(',')[0].strip()} {self.meta.get('year', '')}".strip()))[:120]
            lat, lon = loc["lat"], loc["lon"]
            if "gaz" in loc:
                acc, unc, basis = loc["gaz"]["accuracy"], loc["gaz"]["unc"], loc["gaz"]["basis"]
            else:
                unc = max(math.ceil(radius_m(lat, loc["lat_half_deg"], loc["lon_half_deg"]) * 10) / 10.0, 10.0)
                ls, os_ = loc["lat_as_given"], loc["lon_as_given"]
                if PLAIN.match(ls) and PLAIN.match(os_):
                    unc = max(unc, parse.precision_uncertainty_m(ls, os_, lat) or 0, parse.dms_minute_cell_m(ls, os_, lat) or 0)
                unc = max(unc, loc.get("unc_floor_m") or 0)       # UTM without a stated datum
                acc, basis = ("rounded_coordinates" if unc > 100 else "precise_method_unstated"), "inferred_from_decimal_precision"
            acc, unc, basis, r_note = self.sc_radius(clean, site_name, acc, unc, basis)
            coords = f"{loc['lat_as_given']} {loc['lon_as_given']}"
            site_id = ids.stable("site", "paper", src, squash(site_name), round(lat, 5), round(lon, 5))
            # (source-complete review, 2026-10-27) a table that names no feature: its rows are on the feature of the place, one per place of the document, not
            # one per table or page ('BAL16-B4 (Table 4.5)' beside 'BAL16-B4-* (p76/p77 table 1)'; Vonk, Mahony, Lupachev); the table is in
            # the feature note and in every occurrence's locator
            sf_label = flabel or site_name
            sf_id = ids.stable("sf", "paper", src, site_id, squash(sf_label))
            kind = clean.get("feature_kind")
            sf_type = FEATURE_KINDS.get(kind) if kind else None
            if not sf_type:
                sf_type = "grab_locality"
                ctx.flags["feature type not stated: grab_locality"] += 1
            b.add("site", {"site_id": site_id, "name": site_name, "alt_names": None, "country_code": None, "region": None, "lat": lat, "lon": lon,
                           "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords,
                           "crs_as_given": loc.get("crs_as_given") or "as printed in the paper; datum not stated", "known_only_from_literature": 1,
                           "note": (f"coordinates: {loc['how']} ({loc.get('locator', '')})" + (f"; {r_note}" if r_note else ""))[:400]})
            sf_acc, sf_unc, sf_basis = acc, unc, basis
            if loc.get("by_prefix"):                    # known only through the place its label names: 'H044 US SW' is somewhere upstream of H044
                sf_acc, sf_unc, sf_basis = "place_name_only", max(unc, LABEL_PLACE_M), "class_default_convention"
                ctx.flags[f"features placed at the place their label names (radius >= {LABEL_PLACE_M:g} m)"] += 1
            b.add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": sf_label, "lat": lat, "lon": lon,
                                       "location_accuracy_code": sf_acc, "location_uncertainty_m": sf_unc, "uncertainty_basis": sf_basis, "coords_as_given": coords,
                                       "note": f"{self.printed_label(t) or ('p' + str(t.get('page')) + ' table ' + str(t['index']))}; feature type "
                                               + (f"from the mapping ({kind})" if kind else "not stated (default grab_locality)")})
            n_loaded += self.build_rows(b, t, clean, cols, comma, sf_id, sf_label, grp, id_col, linked, feat_label=flabel or None)
        if placed:
            self.report["tables_loaded"] += 1
            ctx.tables_loaded += 1
        else:
            self.report["tables_unplaced"] += 1
            ctx.tables_unplaced += 1
        self.post_checks(b)
        return (b if (n_loaded > 0 or b.n("site")) else None), n_loaded

    _SUBSAMPLE_TAIL = re.compile(r"(?:\s*(?:\d+(?:\s\d+)?[a-z]?|[a-d]|top|bot|bottom|mid|middle|upper|lower|dup|rep)\b)*\s*")

    def sc_group_key(self, t, clean, row, key, id_col, rowwise):
        """ (source-complete review, 2026-10-27) The feature of a row: a person's place rule (sc_place: the first BH13 rows of Pumple p217 sat on BH12F; Candona on
        L14-12), else, for rows placed by their own labels, the borehole or profile the label begins with when the rest of the label only numbers
        the sample ('BH12B-62-1 (top)' -> BH12B; Pumple 2016, Subedi 2017: one feature per sample before). 'H044 US SW' (a sample upstream of
        H044) keeps its own feature."""
        lab = ws(row["cells"][id_col]) if id_col >= 0 else ""
        for rule in (clean.get("override") or {}).get("sc_place") or []:
            if rule.get("rx") and (re.search(rule["rx"], lab) or re.search(rule["rx"], key or "")):
                if squash(rule["place"]) not in self.site_points and rule.get("lat") is not None and rule.get("lon") is not None:
                    # (source-complete review, 2026-10-28) the place with the point the rule states (the document prints it where no coordinates table is read:
                    # Schirrmeister 2025 Table A1 prints latitude and longitude on two lines of one cell)
                    self.site_points[squash(rule["place"])] = {
                        "name": rule["place"], "lat": float(rule["lat"]), "lon": float(rule["lon"]),
                        "lat_as_given": str(rule.get("lat_as_given") or rule["lat"]), "lon_as_given": str(rule.get("lon_as_given") or rule["lon"]),
                        "lat_half_deg": None, "lon_half_deg": None, "locator": ws(rule.get("why") or "")[:150],
                        "how": "place and point named by a person (hpc/literature_load_rules.csv sc_place)",
                        "gaz": {"accuracy": "place_name_only" if float(rule.get("unc") or 10) > 1000 else
                                ("rounded_coordinates" if float(rule.get("unc") or 10) > 100 else "precise_method_unstated"),
                                "unc": float(rule.get("unc") or 10), "basis": "stated_by_source"}}
                if squash(rule["place"]) in self.site_points:
                    self.ctx.flags["rows assigned to a place of the document by a person's rule (sc_place)"] += 1
                    self.__dict__.setdefault("_sc_placed", set()).add(rule["place"])
                    return rule["place"]
                # (source-complete review, 2026-10-28) a rule that cannot be applied leaves the row at its default place, with a qc note on its sample
                row["sc_place_note"] = (f"a person's rule (hpc/literature_load_rules.csv sc_place) puts this row at {rule['place']!r}, which is no "
                                        f"place of the document: the row stays at its default place, which may be wrong")
                self.ctx.flags["sc_place rules naming no place of the document: rows left at their default place, qc note"] += 1
                break
        if rowwise and key and key == lab:
            p = self.point_of_label(lab)
            if p is not None and squash(p["name"]) != squash(lab):
                low, nm = _sep_norm(_DASHES_ALL.sub("-", lab)), _sep_norm(p["name"])
                if low.startswith(nm) and self._SUBSAMPLE_TAIL.fullmatch(low[len(nm):]):
                    self.ctx.flags["rows grouped on the borehole or profile their label begins with (SC)"] += 1
                    return p["name"]
        return key

    def sc_location(self, t, clean, flabel, loc):
        """ (source-complete review, 2026-10-27) A person's published point for a feature (sc_point: OC-B, 15-M, Buo-04 from the data publication or the companion
        paper; MAK 1, MAK-2 from their own profile headers; C-3 units) replaces the place found. -> loc."""
        name = ws(flabel or (loc or {}).get("site_name") or "")
        for rule in (clean.get("override") or {}).get("sc_point") or []:
            rx = rule.get("rx") or ""
            if rx and not re.search(rx, name):
                continue
            q = f"p{rule.get('page') or '?'}: {ws(rule.get('quote') or '')[:150]}" if rule.get("quote") else ws(rule.get("why") or "")[:150]
            unc = float(rule["unc"])
            self.ctx.flags["features placed at a published point named by a person (sc_point)"] += 1
            return {"lat": float(rule["lat"]), "lon": float(rule["lon"]), "lat_as_given": str(rule.get("lat_as_given") or rule["lat"]),
                    "lon_as_given": str(rule.get("lon_as_given") or rule["lon"]), "site_name": rule.get("name") or name or (loc or {}).get("site_name"),
                    "how": f"published point named by a person (hpc/literature_load_rules.csv): {ws(rule.get('why') or '')[:160]}", "locator": q,
                    "gaz": {"accuracy": "place_name_only" if unc > 1000 else ("rounded_coordinates" if unc > 100 else "precise_method_unstated"),
                            "unc": unc, "basis": "stated_by_source"}}
        return loc

    def sc_radius(self, clean, name, acc, unc, basis):
        """ (source-complete review, 2026-10-27) The document gives an area or slump point, not the sampling place (sc_radius: Oksanen 2005 '~65°45'N 57°30'E', 12 km2,
        a 6 km transect; Murton 2017 megaslump up to 800 m wide): the radius covers the area. -> (accuracy, radius, basis, note or None)."""
        for rule in (clean.get("override") or {}).get("sc_radius") or []:
            if rule.get("rx") and not re.search(rule["rx"], name or ""):
                continue
            r = float(rule["unc"])
            if r > unc:
                self.ctx.flags["radius widened to the area the document's point stands for (sc_radius)"] += 1
                return ("place_name_only" if r > 1000 else "rounded_coordinates"), r, "class_default_convention", \
                    f"radius {r:g} m: the printed point stands for an area ({ws(rule.get('why') or '')[:160]})"
        return acc, unc, basis, None

    def sc_linked(self, linked):
        """ (source-complete review, 2026-10-27) The linked datasets plus those hpc/literature_load_rules.csv names for this document (sc_link): papers whose data
        publication has no DataCite link to them (Vasil'chuk 2019 -> PANGAEA 933094, Kotelny -> 915947, Morgenstern 2012 -> 848489, which
        has no DOI at all). Built once per document from the database the source step read."""
        want = set((self.sc_rules_for({"table_id": "*"}).get("sc_link") or []))
        want = {x for x in want if isinstance(x, str)}
        if not want or (linked is not None and want <= linked.sources):
            return linked
        if "_sc_linked" not in self.__dict__:
            con = self.__dict__.get("_sc_con")
            if con is None:
                self.ctx.internal_errors.append(f"{self.doc_id}: sc_link rules but no database connection: duplicates not checked")
                self._sc_linked = linked
            else:
                cache = SampleCache(con)
                srcs = set(want) | (linked.sources if linked is not None else set())
                cache.prefetch(srcs)
                self._sc_linked = LinkedIndex(cache, srcs)
                # (R6 2026-10-29, literature_645/643/657: Zimmermann 2016 'Buor Khaya Peninsula' = Schirrmeister BK-8, Liebner 2008 rim =
                # Morozova 2007 'Rim'): a person says this document reprints those samples, so another feature NAME does not disqualify a
                # row that has the same depth and two equal numbers
                self._sc_linked.relaxed_feature = True
                self.ctx.flags["documents linked to their data publication by literature_load_rules.csv (SC)"] += 1
        return self._sc_linked

    def split_merged_cells(self, t, entry, vcols, r, modal=None):
        """A cell that holds two numbers ('21.44 3.49': two printed cells merged by the extraction, Eickmeyer 2013 Table 2.2) shifts every cell to
        its right one column left (R2-104). When splitting it and moving the cells right of it back one column gives the row the filled-cell
        pattern of the other data rows (modal), the row is repaired; it keeps a map logical column -> extracted cell, so each value is checked
        against the cell it comes from. A two-number cell in a measurement column that cannot be repaired so refuses the row (not loaded, listed
        for a re-extraction). -> None (nothing merged), True (repaired), False (row refused)."""
        row, raw = entry["cells"], entry["raw"]
        hits = [c for c in range(1, len(raw)) if _TWO_NUM.fullmatch(raw[c] or "") and not re.fullmatch(r"\s*\d{1,3}(?:\s\d{3})+\s*", raw[c])]
        if not hits:
            return None
        ctx = self.ctx
        if len(hits) == 1 and not ws(raw[-1]) and modal is not None:
            k = hits[0]
            m = _TWO_NUM.fullmatch(raw[k])
            new = raw[:k] + [m.group(1), m.group(2)] + raw[k + 1:-1]
            if tuple(bool(ws(x)) for x in new) == modal:      # the pattern of the extracted cells, before any fill-down
                phys = {k: k, k + 1: k}
                phys.update({c: c - 1 for c in range(k + 2, len(raw))})
                entry["cells"] = row[:k] + [m.group(1), m.group(2)] + row[k + 1:-1]
                entry["raw"] = new
                entry["phys"] = phys
                entry["phys_note"] = (f"the extracted cell {ws(raw[k])!r} (col {k + 1}) held two printed cells: split, and the cells to its right moved "
                                      "one column right (cells merged by the extraction)")
                ctx.flags["merged numeric cells split, the row's cells moved back to their columns"] += 1
                return True
        if any(c in vcols for c in hits) or any(c > min(hits) for c in vcols):
            ctx.rows_skipped["a cell holds two numbers (cells merged by the extraction) and the row cannot be repaired: row not loaded"] += 1
            ctx.reextract.add((self.doc_id, t["table_id"], t.get("page"), "cells merged by the extraction (two numbers in one cell)"))
            return False
        return None

    def headings_for(self, t, clean):
        """{column index (0-based): printed heading} for the occurrence's cells: the heading rows of the table, or of the table a page without
        headings continues ('C<n>' when a column has none). Before 2026-10-16 the first rows were used whatever they were (data values as keys)."""
        src_t, hr = t, clean["header_rows"]
        origin = clean.get("inherited_from")
        if not hr and origin and origin in getattr(self, "by_id", {}):
            src_t, hr = self.by_id[origin], (self.accepted.get(origin) or {}).get("header_rows") or []
        nc = len(t["cells"][0])
        return {c: (heading_of(src_t["cells"], hr, c + 1) if c < len(src_t["cells"][0]) else "")[:80] or f"C{c + 1}" for c in range(nc)}

    _ROW_WATER = re.compile(r"(?i)\b(?:stream|river|creek|lake|pond|spring|rain|snow|melt|sea|surface|ground|tap|mine|sump|ponded|runoff|drip)\s*-?\s*waters?\b"
                            r"|^\s*(?:precipitation|rain|snow|sea\s*ice|snow\s*patch(?:es)?|runoff|run-off|river|stream|creek|lake|pond|spring)\s*$")
    _ROW_ICE = re.compile(r"(?i)\b(?:ice[\s-]?wedges?|wedge[\s-]ice|segregated\s+ice|massive\s+(?:ground\s+)?ice|texture\s+ice|ground\s+ice|pore\s+ice|"
                          r"ice\s+lens\w*|buried\s+ice|tabular\s+ice|pingo\s+ice|vein\s+ice|ice\s+veins?|pure\s+ice|banded\s+ice|clear\s+ice)\b|^\s*ice\s*$")
    # a cell that is a surface water body ('downstream lake', 'borrow pit ponds', 'camp sump ponds'); read only on rows without solid variables
    _WATER_BODY = re.compile(r"(?i)\s*(?:[\w-]+\s+){0,3}(?:lakes?|ponds?|rivers?|streams?|creeks?|sumps?|lagoons?|puddles?)\s*")
    SOLID = set(GRAIN) | FIXED_DRY | ICE_VARS | DENS_VARS | WATER_VARS | {"grain_size_class_fraction", "d13c_toc", "d15n_bulk", "ph_sediment",
                                                                         "radiocarbon_age", "calibrated_age", "water_content_unspecified"}
    WATERISH = {"d18o_water", "d2h_water", "d_excess", "ph_water", "electrical_conductivity_water", "cl", "so4", "na", "ca", "no3", "dic",
                "doc_concentration", "d13c_doc"}

    def material_and_scope(self, t, clean, row, cols):
        """-> (material code, note or None, scope tag body or None) of one row. A person's row rule first, then the table's scope, then the row's
        own text: a water-type cell or section title ('stream water', 'Precipitation', 'Sea Ice') makes reference water (MAT_WATER_REF) out of
        scope; an ice cell ('segregated ice', 'ice wedge') on a row of only water / isotope variables makes ground ice (MAT_ICE)."""
        rule = row.get("rule") or {}
        mat0 = clean.get("material")
        meas = {e["col"] - 1 for e in cols}
        texts = [ws(x) for i, x in enumerate(row["cells"]) if i not in meas and ws(x) and not _is_value_cell(x)]   # dittos resolved (2026-10-20)
        if len(texts) > 1:
            texts.append(" ".join(texts))                   # 'Sea' | 'Ice' in two cells
        scope = rule.get("scope") or clean.get("scope_tag")
        lab_ = ws(row["cells"][clean["id_col"] - 1]) if clean.get("id_col") else ""
        for rx, why in ((clean.get("override") or {}).get("label_scope") or {}).items():    # {'^LC-': 'lake: alas-lake cores LC-1..3'}
            if lab_ and re.search(rx, lab_):
                scope = why
        blob = " | ".join(ws(x) for x in row["cells"] if ws(x))
        # (verification round 6, 2026-10-29) the loop variable is no longer 'rule': it replaced the row's own rule, so a person's row material ('rows') was lost
        # on a table that also has sc_row_scope rules (BzPM 0550 Appendix 5-3, literature_542/626)
        for srule in (clean.get("override") or {}).get("sc_row_scope") or []:   # (source-complete review, 2026-10-27) a person's scope for rows by their text
            if srule.get("rx") and re.search(srule["rx"], blob):
                scope = srule["scope"]
                break
        solid =any(e["final"] in self.SOLID for e in cols)
        if not scope:
            hit = next((x for x in texts + ([row["section"]] if row.get("section") else []) if self._ROW_WATER.search(x)), None)
            if hit is None and not solid:                   # 'downstream lake', 'borrow pit ponds' on a row of water readings (0802 Tab. A3.5-3, R2-61)
                hit = next((x for x in texts if self._WATER_BODY.fullmatch(x)), None)
            if hit:
                scope = f"water: the row says {hit[:40]!r}"
        if rule.get("material"):
            return rule["material"], f"material set by a person (override): {rule['material']}", scope
        if scope and scope.startswith("water"):
            return "MAT_WATER_REF", f"material MAT_WATER_REF (reference water, not permafrost; mapping: {mat0 or 'none'})", scope
        waterish = cols and all(e["final"] in self.WATERISH or self.canon.get(e["final"]) in ("mg_per_L", "ug_per_L") for e in cols)
        if waterish and mat0 in (None, "MAT_SED", "MAT_CORE"):
            hit = next((x for x in texts if self._ROW_ICE.search(x)), None)
            if hit is None and mat0 is None and self._ROW_ICE.search(ws(t.get("caption") or "")):
                hit = "caption: " + ws(t.get("caption"))[:60]
            if hit:
                return "MAT_ICE", f"material MAT_ICE: the row names {hit[:50]!r} and every value is a water / isotope variable (mapping: {mat0 or 'none'})", scope
            if clean.get("feature_kind") == "ice_body":     # an ice wedge or ice body sampled for its isotopes (Campbell-Heaton 2020, R2-47)
                return "MAT_ICE", f"material MAT_ICE: the feature is an ice body (mapping) and every value is a water / isotope variable (mapping: {mat0 or 'none'})", scope
        if mat0:
            return mat0, None, scope
        return "MAT_SED", "material_type_code defaulted to MAT_SED: the mapping gave no valid material code", scope

    def add_position(self, b, sid, occ, spec, d, zero):
        """One position row of a sample. Feet become metres (derived); a depth below a stated zero point gets the offset (derived, the printed
        values in the derivation); out-of-order intervals are not loaded (qc issue)."""
        from gidb import ids
        ctx = self.ctx
        axis, unit = spec["axis"], d.get("unit") or spec["unit"]
        top, bot, val = d["top"], d["bottom"], d["value"]
        basis, derivation, reference = d.get("basis") or "as_given", d.get("derivation"), None
        note = [f"unit {unit} read from the {'printed heading' if spec.get('how') == 'heading' else spec.get('how') or 'mapping'}"]
        if spec.get("note"):
            note.append(spec["note"])
        if d.get("approx"):
            note.append("approximate as printed ('ca.')")
        printed = f"{top:g}-{bot:g}" if top is not None and bot is not None else (f"{val:g}" if val is not None else "")
        if unit == "ft":
            f = 0.3048
            top, bot, val = [None if x is None else round(x * f, 4) for x in (top, bot, val)]
            unit, basis, derivation = "m", "derived", f"printed {printed} ft; x 0.3048 m/ft"
        if axis == "depth_below_surface" and zero:
            if zero.get("add") is not None:
                f = {("cm", "cm"): 1, ("m", "m"): 1, ("cm", "m"): 0.01, ("m", "cm"): 100, ("mm", "mm"): 1, ("cm", "mm"): 10, ("m", "mm"): 1000}.get((zero["unit"], unit))
                if f is not None:
                    add = zero["add"] * f
                    top, bot, val = [None if x is None else round(x + add, 6) for x in (top, bot, val)]
                    basis = "derived"
                    derivation = ((derivation + "; ") if derivation else "") + (
                        f"printed {printed} {spec['unit']} below a zero point; the zero point is at {zero['add']:g} {zero['unit']} depth "
                        f"(p{zero.get('page') or '?'}: {zero['text'][:150]!r}): offset added")
                    ctx.flags["depths below a stated zero point: offset added (derived)"] += 1
            else:
                reference = f"zero point as stated in the table (p{zero.get('page') or '?'}): {zero['text'][:200]}"
                ctx.flags["depths below a stated zero point without an offset: reference recorded"] += 1
        height_like = axis in ("elevation_asl", "height_above_base")
        if top is not None and bot is not None and ((not height_like and top > bot) or (height_like and top < bot)):
            if height_like:                                 # a height interval printed low-high: the higher end is the top
                top, bot = bot, top
            else:
                b.qc("sample", sid, "position_order", f"{axis}: first value {top} vs second {bot} {unit} out of order: no position row loaded; both are in the occurrence")
                ctx.flags["depth order wrong: no position loaded"] += 1
                return
        b.add("position", {"position_id": ids.stable("pos", sid, axis, basis, val, top, bot), "sample_id": sid, "interval_id": None,
                           "axis": axis, "value": val, "top": top, "bottom": bot, "unit": unit, "reference": reference, "uncertainty": None,
                           "basis": basis, "derivation": derivation, "source_id": self.src, "occurrence_id": occ, "note": "; ".join(note)[:400]})
        ctx.positions += 1
        ctx.positions_by_axis[axis] += 1
        if axis.startswith("depth"):
            self.__dict__.setdefault("_sc_has_depth", {})[sid] = True

    def build_rows(self, b, t, clean, cols, comma, sf_id, sf_label, grp, id_col, linked, feat_label=None, unmatched=None):
        """Rows of one feature group -> samples, occurrences, positions, measurements. A row that is an existing sample of a linked dataset gets
        an occurrence + identity assertion instead. unmatched (a list) switches to 'matched rows only' (a group without coordinates): rows that
        match nothing are appended to it and nothing else is built for them. Returns the number of rows built."""
        from gidb import ids, parse
        ctx, src = self.ctx, self.src
        specs = clean.get("positions") or []
        labels = Counter(ws(row["cells"][id_col]) for r, row in grp) if id_col >= 0 else Counter()
        short = self.headings_for(t, clean)
        method_col = next((ci for ci, h in short.items() if _METHOD_HEAD.search(h) and (ci + 1) not in {e["col"] for e in cols}), None)
        nd_missing = self.nd_is_not_determined(t)
        sid_of_row = {}
        n_loaded = 0
        for r, row in grp:
            c = row["cells"]
            label = ws(c[id_col]) if id_col >= 0 else ""
            reads = []                                       # [(spec, position read from the row)], the depth first
            for s_ in specs:
                d_ = self.read_position(s_, c, comma)
                if d_:
                    reads.append((s_, d_))
            lab_d = self.label_depth(t, clean, label) if label else None
            if lab_d is None and feat_label:                 # the label column was taken for the feature: 'Bbg 19 4.2-4.4' (Schirrmeister 2026 Table 2,
                lab_d = self.label_depth(t, clean, feat_label)       # where the lab number is the sample label)
            if lab_d:                                        # the depth the label prints (2026-10-20: also 'Bbg 19 4.2-4.4', 'PG 2108 34-34.5 cm', rules)
                k_ = next((i for i, (s_, _) in enumerate(reads) if s_["axis"].startswith("depth")), None)
                if k_ is None:
                    reads.insert(0, lab_d)
                    ctx.flags["depth read from the sample label"] += 1
                elif self.depth_contradicts(reads[k_][1], lab_d[1], reads[k_][1].get("unit") or reads[k_][0]["unit"], lab_d[0]["unit"]):
                    s_p, d_p = reads.pop(k_)
                    printed = " - ".join(ws(c[x - 1]) for x in (s_p.get("top_col"), s_p.get("bottom_col"), s_p.get("value_col")) if x)
                    why = (f"the printed depth {printed!r} {s_p.get('unit') or ''} ({(s_p.get('heading') or '')[:30]!r}) lies outside the interval the label "
                           "prints: the label is used (a lost decimal point or a typo in the source)")
                    reads.insert(0, (dict(lab_d[0], note="; ".join(x for x in (lab_d[0].get("note"), why) if x)), lab_d[1]))
                    ctx.flags["printed depth outside the label's interval: the label's interval used"] += 1
            dep, dunit = (reads[0][1], reads[0][1].get("unit") or reads[0][0]["unit"]) if reads else (None, None)
            mrows, row_vals = [], {}
            lum = _LUMINESCENCE.match(ws(row["raw"][method_col])) if method_col is not None else None
            for e in cols:
                cell = row["raw"][e["col"] - 1]
                var = e["final"]
                cell2, sc_notes, sc_x = (cell, [], {}) if var in CATEGORICAL else sc_cell(cell, var, e.get("unit"),
                                                                                       ocr=bool(e.get("ocr") or e.get("r6_ocr_digits")))
                nn = norm_number(cell2, comma_decimal=comma)
                if cell2 != cell:                            # (source-complete review, 2026-10-27) read from a rewritten form; the printed cell stays as given
                    nn = dict(nn, given=ws(cell), notes=list(nn["notes"]) + sc_notes)
                    ctx.flags["number forms of the literature rewritten before reading (SC)"] += 1
                if sc_x.get("unc") and nn.get("unc") is None:
                    nn = dict(nn, unc=sc_x["unc"])
                if sc_x.get("modern") is not None:           # (source-complete review, 2026-10-27, Myers-Smith 2008, Windirsch 2021) 'modern', '< modern': censored
                    pvm = dict(parse.parse_value("<0"), value_as_given=ws(cell), value_text=ws(cell))
                    mrows.append((e, var, pvm, None, sc_notes))
                    ctx.flags["'modern' 14C ages stored censored (< 0 yr BP; SC)"] += 1
                    continue
                if nn["kind"] == "missing":
                    ctx.cells_missing += 1
                    if e.get("pair_high_col") and var == "calibrated_age":       # (SC) only the upper bound printed: an open range
                        hn = norm_number(row["raw"][e["pair_high_col"] - 1], comma_decimal=comma)
                        hv = parse.parse_value(hn["text"]) if hn["kind"] == "value" else None
                        if hv and hv["value_num"] is not None:
                            mrows.append((e, var, {"value_as_given": f"{nn['given']} | {hn['given']}", "value_num": None, "value_low": None,
                                                   "value_high": hv["value_num"], "value_text": None, "censoring": "lt", "detection_limit": hv["value_num"],
                                                   "statistic": "range", "_checks": [(e["pair_high_col"] - 1, hn["given"])]}, None,
                                          ["range with its lower bound not printed: stored as its upper bound only (censoring lt)"]))
                    continue
                xnotes = list(sc_notes) if cell2 != cell else []
                if var == "radiocarbon_age" and self.pmc_cell(t, cell):
                    # (source-complete review, 2026-10-27, Jongejans 2017 Table 4.4 '105.7 a', footnote a: 'Modern sample, ... percent modern carbon (pMC)'): not an
                    # age; the number is pMC, stored as f14c (pMC / 100 by the round-4 F14C step)
                    var, e = "f14c", dict(e, unit="pMC")
                    xnotes.append(f"printed {ws(cell)!r} in the 14C age column; its footnote says the sample is modern and the number is pMC: stored "
                                  "as F14C (pMC / 100), not as an age")
                    ctx.mappings_corrected["pMC of a modern sample in a 14C age column -> f14c (SC)"] += 1
                if var == "radiocarbon_age_error" and any(self.pmc_cell(t, row["raw"][x["col"] - 1]) for x in cols if x["final"] == "radiocarbon_age"):
                    ctx.cols_kept_verbatim["radiocarbon_age_error of a pMC row (the +- is pMC): not loaded as an age error (SC)"] += 1
                    continue
                if row.get("phys", {}).get(e["col"] - 1) is not None:       # a value from a cell the extraction merged or shifted (R2-104)
                    xnotes.append(row["phys_note"])
                if lum and var in ("radiocarbon_age", "calibrated_age", "radiocarbon_age_error"):
                    if var == "radiocarbon_age_error":
                        ctx.cols_kept_verbatim["radiocarbon_age_error on a luminescence row: not loaded"] += 1
                        continue
                    new = "irsl_age" if lum.group("ir") else "osl_age"
                    xnotes.append(f"variable {new}: the row's {short[method_col][:30]!r} is {ws(row['raw'][method_col])!r}, a luminescence age, not a 14C age "
                                  f"(column mapped as {var}; the vocabulary has no TL variable, TL and OSL ages are osl_age)")
                    ctx.mappings_corrected[f"luminescence row ({ws(row['raw'][method_col])}) under an age column: {var} -> {new}"] += 1
                    var = new
                if var in CATEGORICAL:
                    if ws(cell):
                        mrows.append((e, var, {"value_as_given": ws(cell), "value_num": None, "value_low": None, "value_high": None,
                                               "value_text": ws(cell), "censoring": "none", "detection_limit": None}, None, []))
                    continue
                if nn["kind"] == "nd":
                    if nd_missing:                          # 'n.d = not determined' (a footnote): no value, the mark kept (R2-81)
                        mrows.append((e, var, {"value_as_given": nn["given"], "value_num": None, "value_low": None, "value_high": None,
                                               "value_text": nn["given"], "censoring": "none", "detection_limit": None}, None,
                                      xnotes + [f"{nn['given']!r} = {nd_missing}: no value (not a value below detection)"]))
                        ctx.flags["'n.d.' defined as not determined: no value, not censored"] += 1
                        continue
                    mrows.append((e, var, {"value_as_given": nn["given"], "value_num": None, "value_low": None, "value_high": None,
                                           "value_text": None, "censoring": "not_detected", "detection_limit": None}, None, xnotes))
                    continue
                pv = parse.parse_value(nn["text"]) if nn["kind"] == "value" else None
                if pv is None or (pv["value_num"] is None and pv["censoring"] == "none"):
                    ctx.cells_not_numeric[var] += 1
                    if len(ctx.not_numeric_examples) < 25 and not self.meta.get("wiley_local_only"):
                        ctx.not_numeric_examples.append({"doc_id": self.doc_id, "locator": self.locator(t, r, e["col"] - 1), "cell": nn["given"][:40], "variable": var})
                    continue
                pv["value_as_given"] = nn["given"]
                if var.startswith("d13c") and pv["value_num"] == -25 and nn["unc"] is None and self.assumed_d13c(t, e):
                    pv = dict(pv, value_num=None, value_text=nn["given"])
                    xnotes.append("-25 permil printed without an uncertainty in a table of the d13C values used for the fractionation correction: the "
                                  "conventional assumed value, not a measurement (no value; R2-54)")
                    ctx.flags["assumed d13C of -25 (fractionation correction): no value"] += 1
                if row.get("phys", {}).get(e["col"] - 1) is not None:
                    pc = row["phys"][e["col"] - 1]
                    pv["_checks"] = [(pc, ws(t["cells"][r][pc]))]
                if e.get("pair_high_col"):                  # the 2-sigma range printed in two columns: one value, low and high bound
                    hi_cell = row["raw"][e["pair_high_col"] - 1]
                    hn = norm_number(hi_cell, comma_decimal=comma)
                    hv = parse.parse_value(hn["text"]) if hn["kind"] == "value" else None
                    if pv["value_num"] is not None and hv and hv["value_num"] is not None:
                        lo_v, hi_v = sorted((pv["value_num"], hv["value_num"]))
                        pv = dict(pv, value_as_given=f"{nn['given']} | {hn['given']}", value_num=None, value_low=lo_v, value_high=hi_v,
                                  censoring="range", statistic="range",
                                  _checks=[(e["col"] - 1, nn["given"]), (e["pair_high_col"] - 1, hn["given"])])
                    elif pv["value_num"] is not None and hn["kind"] == "missing":
                        # (source-complete review, 2026-10-27, Mahony 2015 MM12-158 'min 46,615, max -'): an open range, its lower bound only; before, a second
                        # calibrated age 'value' beside the mean
                        pv = dict(pv, value_as_given=f"{nn['given']} | {hn['given']}", value_num=None, value_low=pv["value_num"], censoring="gt",
                                  detection_limit=pv["value_num"], statistic="range",
                                  _checks=[(e["col"] - 1, nn["given"])])
                        xnotes.append("range with its upper bound not printed: stored as its lower bound only (censoring gt)")
                mrows.append((e, var, pv, nn["unc"], list(nn["notes"]) + xnotes))
                if pv["value_num"] is not None and pv["censoring"] in ("none", "approx"):
                    t_ = nn["text"]
                    row_vals.setdefault(var, (pv["value_num"], len(t_.split(".")[1]) if "." in t_ else 0))
            if not mrows:
                continue
            loc_row = self.locator(t, r)
            extra = {short[ci]: ws(cell) for ci, cell in enumerate(row["raw"]) if ws(cell)}
            if row.get("group_label"):                  # the value of a column the mapping took for the feature (season, date, water type ...)
                extra["group"] = row["group_label"]
            hit = None
            if linked is not None and linked.sources:
                dm = None
                if dep and dunit and reads[0][0]["axis"] == "depth_below_surface":
                    f = {"m": 1.0, "cm": 0.01, "mm": 0.001, "ft": 0.3048}[dunit]
                    dm = (dep["top"] * f, dep["bottom"] * f) if dep["top"] is not None else ((dep["value"] * f,) * 2 if dep["value"] is not None else None)
                hit = linked.match(label, feat_label, dm, row_vals)
                if not hit and feat_label and feat_label != label:
                    # (source-complete review, 2026-10-27, Schirrmeister 2026 Table 2) the label is a lab number, the field number stands in the feature column
                    # ('Bbg 8/17', 'Bbg 19 4.2-4.4'): the feature label (without its depth) is tried as the field number
                    for fl in dict.fromkeys([feat_label, _LABEL_TAIL.sub("", _DASHES_ALL.sub("-", ws(feat_label))).strip()]):
                        hit = linked.match(fl, None, dm, row_vals) if fl else None
                        if hit:
                            break
                if hit and ctx.link_target is not None and ctx.link_target.execute("SELECT 1 FROM sample WHERE sample_id=?", (hit[0],)).fetchone() is None:
                    ctx.matches_not_in_target += 1             # a --ref-db test run: the matched sample lives in the reference database only
                    hit = None
            if hit:                                     # an existing sample of a linked dataset: occurrence + assertion, no second copy
                sid, conf, ev, conflict = hit
                occ = ids.stable("occ", "sample", sid, src, loc_row)
                b_occ = linked.occ[sid]
                asid = ids.stable("asr", "occurrence", occ, b_occ)
                ctx.rows_matched_existing += 1
                ctx.rows_matched_conflict += 1 if conflict else 0
                self.report["rows_matched_existing"] += 1
                ctx.known_extra["occurrence"].add(b_occ)
                ctx.known_extra["sample"].add(sid)
                b.add("identity_assertion", {"assertion_id": asid, "entity_kind": "occurrence", "a_id": occ, "b_id": b_occ, "relation": "same_as",
                                             "confidence": conf, "evidence": json.dumps(ev), "conflict_note": conflict, "asserted_by": RAISED_BY,
                                             "asserted_on": TODAY})
                b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src, "source_locator": loc_row,
                                     "label_as_given": label or None, "lat_as_given": None, "lon_as_given": None, "elevation_as_given": None,
                                     "date_as_given": None, "extra_as_given": jdump({"table": self.printed_label(t), "cells": extra}),
                                     "match_assertion_id": asid, "note": "this row of the paper is an existing sample of a dataset already in the database; "
                                                                         "values that dataset has are not loaded again"})
                if reads and sid not in getattr(linked, "has_pos", {sid}) and not getattr(self, "_water_depth", False) \
                        and sid not in self.__dict__.setdefault("_r6_hit_pos", set()):
                    # (R6 2026-10-29, literature_522, BzPM 0550 Kha-1-5 'height [m]' 1.5): the matched sample of the dataset has no position at
                    # all: the paper's printed position is added with this row's occurrence (its source is the paper)
                    self._r6_hit_pos.add(sid)
                    for s_, d_ in reads:
                        self.add_position(b, sid, occ, s_, d_, row.get("zero"))
                    ctx.flags["positions of the paper added to a matched sample that has none in its dataset (R6)"] += 1
                for e, var, pv, unc, notes in mrows:
                    # (source-complete review, 2026-10-27, Vasil'chuk 2020 Batagay '>55000'): a censored value of the dataset (no value_num) counts as well
                    if var in linked.values.get(sid, {}) or var in linked.vars_any.get(sid, set()):
                        ctx.values_already_in_linked_dataset += 1
                        continue
                    self.add_measurement(b, t, r, e, var, pv, unc, notes, sid, occ, loc_row)
                n_loaded += 1
                continue
            if unmatched is not None:                   # no place and no existing sample: the caller lists the row as unplaced
                unmatched.append((r, row))
                continue
            if row.get("attach_to") is not None and row["attach_to"] in sid_of_row:     # the second line of the row above: its sample
                sid, occ = sid_of_row[row["attach_to"]]
                for e, var, pv, unc, notes in mrows:
                    self.add_measurement(b, t, r, e, var, pv, unc, list(notes) + [f"value on the line below the sample's labelled row (row {row['attach_to'] + 1})"],
                                         sid, occ, loc_row)
                continue
            if label:
                key = ["label", squash(label)]
                if labels[label] > 1:
                    key += ["depth", dep and dep["top"], dep and dep["bottom"], dep and dep["value"]]
                    if not dep:
                        key += ["row", t["table_id"], r]
            elif dep:
                key = ["depth", dep["top"], dep["bottom"], dep["value"]]
            else:
                key = ["row", t["table_id"], r]
            sid = ids.stable("smp", sf_id, *key)
            prev = self.sc_same_sample(t, label, labels, feat_label, dep, dunit, reads, vals=row_vals)
            if prev is None and self.__dict__.get("_sc_conflict"):
                sid = ids.stable("smp", sf_id, *key, "table", t["table_id"])     # the same label, another number: another sample (SC)
                ctx.flags["same label as a sample of an earlier table but another value: kept apart (SC)"] += 1
            if prev is not None:
                # (source-complete review, 2026-10-27: Mahony, Vonk, Jongejans, Lupachev, Morozova) the same field sample printed in an earlier table of this document:
                # its sample gets this row's occurrence, position and values (values it already has from the earlier table are not repeated)
                sid, sf_prev = prev
                occ = ids.stable("occ", "sample", sid, src, loc_row)
                sid_of_row[r] = (sid, occ)
                if row.get("sc_place_note"):
                    b.qc("sample", sid, "sc_place_not_applied", row["sc_place_note"])
                ctx.known_extra["sample"].add(sid)
                self.__dict__.setdefault("_sc_merged_sf", set()).add(sf_id)
                ctx.flags["rows that are a sample of an earlier table of the same document: merged onto it (SC)"] += 1
                b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src, "source_locator": loc_row,
                                     "label_as_given": label or None, "lat_as_given": None, "lon_as_given": None, "elevation_as_given": None,
                                     "date_as_given": None, "extra_as_given": jdump({"table": self.printed_label(t), "caption": ws(t.get("caption", ""))[:160],
                                                                                     "cells": extra}),
                                     "match_assertion_id": None, "note": "the same sample as in an earlier table of this document (same label, or the same "
                                                                         "feature and depth)"})
                if not getattr(self, "_water_depth", False) and not self.__dict__.get("_sc_has_depth", {}).get(sid):
                    for s_, d_ in reads:
                        self.add_position(b, sid, occ, s_, d_, row.get("zero"))
                for e, var, pv, unc, notes in mrows:
                    self.add_measurement(b, t, r, e, var, pv, unc, notes, sid, occ, loc_row)
                n_loaded += 1
                continue
            if label:
                slabel = label
            elif dep and dep["top"] is not None:
                slabel = f"{sf_label} {dep['top']:g}-{dep['bottom']:g}" + (f" {dunit}" if dunit else "")
            elif dep and dep["value"] is not None:
                slabel = f"{sf_label} {dep['value']:g}" + (f" {dunit}" if dunit else "")
            else:
                slabel = f"{sf_label} row {r + 1}"
            mat, mat_note, scope = self.material_and_scope(t, clean, row, cols)
            mat, mat_note, form = self.sc_material(t, clean, row, cols, mat, mat_note, scope, label)          # (source-complete review, 2026-10-27)
            fstate, mrows = self.sc_frozen_state(mrows)                                                     # (source-complete review, 2026-10-27, decision A)
            note_bits = [x for x in (mat_note, f"[scope:out:{scope}]" if scope else None) if x]
            if fstate:                                  # sample.frozen_state (decision A; physical_status stays the curation state)
                note_bits.append(f"frozen state from the column {fstate[2]!r} (PI decision A 2026-10-27)")
                ctx.flags[f"frozen state printed per sample: {fstate[0]} (PI A)"] += 1
            b.add("sample", {"sample_id": sid, "label": slabel[:200], "sf_id": sf_id, "sample_kind": "field_sample",
                             "material_type_code": mat, "material_as_given": None, "physical_status": "unknown",
                             "existence_evidence": "described_in_literature",
                             "frozen_state": fstate[0] if fstate else None, "frozen_state_as_given": fstate[1][:200] if fstate else None,
                             "ice_form_code": form[0] if form else None, "ice_type_as_given": form[1][:200] if form else None,
                             "note": " | ".join(note_bits) or None})
            self.sc_register(t, clean, row, sid, sf_id, label, labels, feat_label, dep, dunit, reads, vals=row_vals)
            if scope:
                ctx.flags[f"samples tagged out of scope: {scope.split(':')[0]}"] += 1
            occ = ids.stable("occ", "sample", sid, src, loc_row)
            sid_of_row[r] = (sid, occ)
            if row.get("sc_place_note"):
                b.qc("sample", sid, "sc_place_not_applied", row["sc_place_note"])
            b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src, "source_locator": loc_row,
                                 "label_as_given": label or None, "lat_as_given": None, "lon_as_given": None, "elevation_as_given": None,
                                 "date_as_given": None, "extra_as_given": jdump({"table": self.printed_label(t), "caption": ws(t.get("caption", ""))[:160], "cells": extra}),
                                 "match_assertion_id": None, "note": None})
            if not getattr(self, "_water_depth", False):
                for s_, d_ in reads:
                    self.add_position(b, sid, occ, s_, d_, row.get("zero"))
            for e, var, pv, unc, notes in mrows:
                self.add_measurement(b, t, r, e, var, pv, unc, notes, sid, occ, loc_row)
            n_loaded += 1
        self.report["rows_loaded"] += n_loaded
        ctx.rows_loaded += n_loaded
        return n_loaded

    # ---- (source-complete review, 2026-10-27) one sample per field sample of the document, whatever table prints it ----
    _ALIAS_HEAD = re.compile(r"(?i)\bsample\s*code\b|\bfield\s*(?:no\.?|number|id|code|label)\b|^\s*code\b")

    @staticmethod
    def sc_label_key(label):
        """Comparison form of a field number: homoglyphs to Latin, dashes alike, spaces and separators dropped ('BTG−23−08' = 'BTG-23-08',
        'YuV-16S/ 25' = 'YuV-16S/25'). None for a label that is no field number (no letter and digit, or under three characters).
        (R6 2026-10-29, literature_595/671/682/689, BzPM 0489) a separator BETWEEN two digit groups is kept as '-': 'Mak 121' (methane series,
        p144) is not 'Mak-12-1' (Appendix 4-5); squashing both to 'mak121' merged about 23 samples of two series."""
        s = norm_homoglyphs(_DASHES_ALL.sub("-", ws(label)))
        k = "-".join(squash(p) for p in re.split(r"(?<=\d)[^0-9A-Za-zА-Яа-яЁё]+(?=\d)", s))
        return k if len(k) >= 3 and re.search(r"[a-z]", k) and re.search(r"\d", k) else None

    @staticmethod
    def _sc_depth_m(dep, dunit):
        f = _UNIT_M.get(dunit or "")
        if not dep or f is None:
            return None
        lo = dep["top"] if dep.get("top") is not None else dep.get("value")
        hi = dep["bottom"] if dep.get("bottom") is not None else dep.get("value")
        return None if lo is None else (round(lo * f, 4), round((hi if hi is not None else lo) * f, 4))

    def _sc_keys(self, t, clean, row, label, labels, feat_label, dep, dunit, reads):
        """The keys under which a row's sample is known in the document: its label (unique in its table), the codes of a 'Sample code'
        column of its row (Vonk 2017 Table 1 'TS-6' is the 'TS-6' of Tables 2 and 5), and for an unlabelled row its named feature and depth."""
        keys = []
        lk = self.sc_label_key(label) if label and labels[label] == 1 else None
        if lk:
            keys.append(("L", lk))
        if row is not None and clean is not None:
            hr = clean.get("header_rows") or []
            id_head = squash(heading_of(t["cells"], hr, clean["id_col"])) if clean.get("id_col") else ""
            for c in range(1, len(row["cells"]) + 1):
                h = heading_of(t["cells"], hr, c) or ""
                if c == clean.get("id_col") or not self._ALIAS_HEAD.search(h) or squash(h) == id_head:
                    continue                    # a second 'Sample ID' column is the second sample of a side-by-side row, no alias
                for tok in re.split(r"[,;]\s*", ws(row["cells"][c - 1])):
                    k = self.sc_label_key(tok)
                    if k:
                        keys.append(("L", k))
        dm = self._sc_depth_m(dep, dunit) if reads and reads[0][0]["axis"].startswith("depth") else None
        fk = self.sc_label_key(feat_label) or (squash(norm_homoglyphs(feat_label)) if feat_label else None)
        if not label and fk and dm:
            keys.append(("D", fk, dm))
        return keys, dm

    def sc_same_sample(self, t, label, labels, feat_label, dep, dunit, reads, clean=None, row=None, vals=None):
        """(sample_id, sf_id) of the sample an EARLIER table of this document built for the same field sample, else None. A match is refused
        when both tables print a depth and the depths differ, or a variable both print differs (Vasil'chuk 2001 Table 2 'GIN-4016' is a
        misprinted lab number of another date)."""
        reg = self.__dict__.get("_sc_samples") or {}
        self._sc_conflict = False
        keys, dm = self._sc_keys(t, clean, row, label, labels, feat_label, dep, dunit, reads)
        for k in keys:
            hit = reg.get(k)
            if hit is None or hit["table"] == t["table_id"]:
                continue
            if k[0] == "L" and dm and hit["depth"] and (abs(dm[0] - hit["depth"][0]) > 0.011 or abs(dm[1] - hit["depth"][1]) > 0.011):
                continue
            if any(var in hit["vals"] and abs(v - hit["vals"][var][0]) > 0.5 * 10 ** (-min(dec, hit["vals"][var][1])) + 1e-9
                   for var, (v, dec) in (vals or {}).items()):
                self._sc_conflict = True
                continue
            return hit["sid"], hit["sf"]
        return None

    def sc_register(self, t, clean, row, sid, sf_id, label, labels, feat_label, dep, dunit, reads, vals=None):
        reg = self.__dict__.setdefault("_sc_samples", {})
        keys, dm = self._sc_keys(t, clean, row, label, labels, feat_label, dep, dunit, reads)
        for k in keys:
            reg.setdefault(k, {"sid": sid, "sf": sf_id, "table": t["table_id"], "depth": dm, "vals": dict(vals or {})})
        if dm:
            self.__dict__.setdefault("_sc_has_depth", {})[sid] = True

    # ---- (source-complete review, 2026-10-27) material of the sample, ice form, frozen state ----
    _DATING_VARS = {"radiocarbon_age", "radiocarbon_age_error", "calibrated_age", "f14c", "f14c_toc", "delta14c_om", "d13c_toc", "dated_material",
                    "age_unspecified", "osl_age", "irsl_age"}
    _DATED_HEAD = re.compile(r"(?i)^\s*(?:dated\s+)?material\b|^\s*sample\s+(?:material|type)\b|^\s*dated\s+(?:fraction|object)")
    _OWN_MAT_HEAD = re.compile(r"(?i)^\s*(?:sample\s+)?(?:material|type|sample\s+type|lithology)\b")
    _REMAINS = re.compile(r"(?i)\b(?:plant|moss|wood|woody|shrub|grass|leaf|leaves|twigs?|seeds?|needles?|bark|stems?|roots?|rootlets?|branch\w*|"
                          r"macro\w*|bones?|teeth|tooth|insects?|charcoal|coprolit\w*|pellets?|sphagnum\s+(?:fuscum|leaves|stems))\b")
    _BULK = re.compile(r"(?i)\bbulk\b|\bsoil\b|\bsediment\b|\bdaopm\b|dispersed\s+(?:amorphous\s+)?organic|\bsilt\b|\bclay\b|\bloam\b|\bsand\b")
    _PEAT = re.compile(r"(?i)\bpeat\w*\b|\bgyttja\b")
    _ROCK = re.compile(r"(?i)\b(?:mudstone|bedrock|sandstone|siltstone|limestone|shale|claystone|granite|basalt)\b")
    # (R6 2026-10-29, literature_663, Strauss 2010 p119 'Fissure ice': the translation of the Russian 'жильный лёд', wedge ice)
    _FORMS = (("FORM_WEDGE", re.compile(r"(?i)ice[\s-]*wedges?|wedge[\s-]*ice|\bIW\b|\bRIW\b|fissure[\s-]+ice")),
              ("FORM_TABULAR", re.compile(r"(?i)tabular\s+(?:ground\s+)?ice|\bTGI\b")),
              ("FORM_LENS", re.compile(r"(?i)segregat\w*\s+ice|ice\s+lens\w*|\blense\b")),
              ("FORM_VEIN", re.compile(r"(?i)ice\s+veins?|vein\s+ice")),
              ("FORM_PORE", re.compile(r"(?i)pore\s+ice")),
              ("FORM_MASSIVE", re.compile(r"(?i)massive\s+(?:ground\s+)?ice|\bMI\b")))
    _FROZEN_WORDS = re.compile(r"(?i)\b(?:half[\s-]?frozen|partially\s+frozen|partly\s+frozen|unfrozen|not\s+frozen|thawed|frozen|ice[\s-]?bonded)\b")
    _CRYO_WORDS = re.compile(r"(?i)lens|lense|reticul|layer|vein|band|crust|porous|ataxit|massive|cement|belt|basal|lenticul|ice\s+(?!bonded)|"
                             r"structure|visible|\bV[xsrc]\b|\bNb")

    def sc_dating_table(self, clean):
        return bool(clean.get("columns")) and all(e.get("variable") in self._DATING_VARS for e in clean["columns"])

    def sc_own_materials(self):
        """{label key: (material, cell, table)} from the 'Material' columns of the tables of this document that are NOT dating tables: the
        sample's own material (Mahony 2015 Appendix D 'hand sample', 'core sample', 'ice wedge')."""
        if "_sc_own_mat" in self.__dict__:
            return self._sc_own_mat
        out = {}
        for tid, cl in self.accepted.items():
            t = self.by_id.get(tid) if hasattr(self, "by_id") else None
            idc = cl.get("id_col")
            if t is None or not idc or self.sc_dating_table(cl):
                continue
            hr = cl.get("header_rows") or []
            mc = next((c for c in range(1, len(t["cells"][0]) + 1) if self._OWN_MAT_HEAD.search(heading_of(t["cells"], hr, c) or "")
                       and not re.search(r"(?i)dated", heading_of(t["cells"], hr, c) or "")), None)
            if not mc:
                continue
            for i, rw in enumerate(t["cells"]):
                k = self.sc_label_key(rw[idc - 1]) if (i + 1) not in set(hr) else None
                cell = ws(rw[mc - 1])
                if not k or not cell:
                    continue
                mat = self.sc_material_of_cell(cell, own=True)
                if mat:
                    out.setdefault(k, (mat, cell, self.printed_label(t) or tid))
        self._sc_own_mat = out
        return out

    def sc_material_of_cell(self, cell, own=False):
        """Material code a 'Material' cell names, else None. own: the cell describes the sample itself (a bulk sample is a frozen core)."""
        c = ws(cell)
        if re.fullmatch(r"(?i)(?:hand|core|bulk\s+frozen)\s+samples?", c) and own:
            return "MAT_CORE"
        if re.search(r"(?i)\bice\b", c) and not re.search(r"(?i)sediment|soil|silt|sand|peat", c):
            return "MAT_ICE"
        if self._PEAT.search(c) and not self._REMAINS.search(re.sub(r"(?i)sphagnum\s+peat", "", c)):
            return "MAT_ORG"
        if self._REMAINS.search(c) and not re.search(r"(?i)\bbulk\b|\bsoil\b|\bdaopm\b", c):
            return "MAT_REMAINS"
        if self._BULK.search(c):
            return "MAT_SED"
        return None

    def sc_material(self, t, clean, row, cols, mat, note, scope, label):
        """-> (material, note, (ice form, text) or None) after the base and round-4/5 rules:
          a dating table (only ages, d13C, dated material): the sample's own material from another table of the document wins (Mahony 2015:
            the dated twig is a fraction, the sample a hand or core sample); else the dated material decides: picked plant remains, wood, bone
            -> MAT_REMAINS (Meyer 2002, Grosse 2005, Oksanen 2005, Strauss 2015), peat -> MAT_ORG, bulk sediment / soil / DAOPM -> MAT_SED
            (Vasil'chuk 2001, Morgenstern 2012, Windirsch 2021); a caption 'plant macro remains' / 'picked plant material' for rows that name
            nothing (Schirrmeister 2016/2026, Strauss 2015);
          bedrock words -> MAT_ROCK (Niu 2023 'Mudstone');
          ground ice: its form from the row, its feature or section, else the caption (wedge, tabular, segregated / lens, vein, pore, massive;
            Vasil'chuk 2018/2019/2020, Grinter 2017/2018, Semenov 2020 '*' = tabular ground ice).
        The organic-carbon cut (hpc/material_cut.py; authors' decision I) is applied after loading by corrections.py material_oc, not here."""
        if (row.get("rule") or {}).get("material") or (scope and scope.startswith("water")):
            return mat, note, None
        new, why = None, None
        cells, hr = t["cells"], clean.get("header_rows") or []
        if mat in ("MAT_SED", "MAT_ORG", "MAT_CORE", "MAT_REMAINS") and self.sc_dating_table(clean):
            own = self.sc_own_materials().get(self.sc_label_key(label) or "") if label else None
            if own:
                new, why = own[0], f"the sample's own material in {own[2]} ({own[1][:40]!r}); this table dates a fraction of it"
            else:
                for c in range(1, len(cells[0]) + 1):
                    if not self._DATED_HEAD.search(heading_of(cells, hr, c) or "") or c - 1 >= len(row["cells"]):
                        continue
                    cell = ws(row["cells"][c - 1])
                    got = self.sc_material_of_cell(cell) if cell else None
                    if got:
                        new, why = got, f"the dated material {cell[:40]!r}"
                        break
                if new is None and (not note or "defaulted" in note or mat == "MAT_CORE"):
                    cap = ws(table_text(t))
                    if re.search(r"(?i)plant\s+macro\s*-?\s*(?:remains|fossils)|picked\s+plant|plant\s+remains|macrofossils", cap) \
                            and not re.search(r"(?i)\bbulk\b", " ".join(ws(x) for x in row["cells"])):
                        new, why = "MAT_REMAINS", f"the caption: {cap[:80]!r}"
        if new is None and mat in ("MAT_SED", "MAT_CORE") and not (note and re.search(r"carbon of the row", note)):
            txt = " ".join(ws(x) for x in row["cells"] if ws(x))
            m = self._ROCK.search(txt)
            if m:
                new, why = "MAT_ROCK", f"the row says {m.group(0)!r} (bedrock)"
        if new and new != mat:
            self.ctx.flags[f"material from the dated material, the sample's own table or bedrock words: {mat} -> {new} (SC)"] += 1
            note = f"material {new}: {why} (before: {mat})"
            mat = new
        form = None
        if mat in ("MAT_ICE", "MAT_WATER_MELT"):
            lab = ws(label)
            texts = [ws(x) for x in row["cells"] if ws(x) and not _is_value_cell(x)] + [row.get("section") or ""]
            star = re.search(r"\*\s*$", lab)
            blob_t = ws(table_text(t))
            if star and re.search(r"(?i)\*[^.]{0,80}tabular\s+(?:ground\s+)?ice", blob_t + " " + (self.pages[t["page"] - 1] if t.get("page") and
                                                                                               1 <= t["page"] <= len(self.pages) else "")):
                form = ("FORM_TABULAR", f"'{lab}': '*' marks tabular ground ice in the table's footnote")
            for src_txt in ([" ".join(texts)] if form is None else []) + ([blob_t] if form is None else []):
                hits = [(code, m.group(0)) for code, rx in self._FORMS for m in [rx.search(src_txt)] if m]
                if len({c for c, _ in hits}) == 1:
                    form = (hits[0][0], f"{hits[0][1]!r} ({'the row' if src_txt != blob_t else 'the caption'})")
                    break
                if hits:
                    break                                   # two forms named: none chosen
            if form:
                self.ctx.flags[f"ice form from the row or caption: {form[0]} (SC)"] += 1
        return mat, note, form

    def sc_frozen_state(self, mrows):
        """(authors' decision A, 2026-10-27) A cryostructure or ice-description cell that states the frozen state ('frozen', 'unfrozen', 'half frozen',
        'Frozen, ice-bonded', NRC 'Unfrozen'; BzPM 0725 / 0550, Duguay 2013) -> ((state, cell, column heading) or None, mrows). A cell that says
        nothing but the state is no cryostructure and is not loaded as one (the occurrence keeps it)."""
        state, keep = None, []
        for item in mrows:
            e, var, pv = item[0], item[1], item[2]
            cell = ws(pv.get("value_text") or "") if var in ("cryostructure", "ice_type", "cryotexture", "ice_description") else ""
            words = [w.lower() for w in self._FROZEN_WORDS.findall(cell)] if cell else []
            if not words:
                keep.append(item)
                continue
            half = any(re.match(r"half|partial|partly", w) for w in words)
            unf = any(re.match(r"unfrozen|not|thawed", w) for w in words)
            fro = any(re.match(r"frozen|ice", w) for w in words)
            st = "partially_frozen" if half or (unf and fro) else ("unfrozen" if unf else "frozen")
            if state is None:
                state = (st, cell, ws(e.get("header") or var)[:60])
            elif state[0] != st:
                state = ("partially_frozen", f"{state[1]}; {cell}", state[2])
            rest = self._FROZEN_WORDS.sub(" ", cell)
            if self._CRYO_WORDS.search(rest):
                keep.append(item)                       # a cryostructure with the state ('frozen, ice lenses'): kept as printed
            else:
                self.ctx.cols_kept_verbatim[f"{var}: a frozen-state statement, not a {var} (stored as the frozen state; PI A)"] += 1
        return state, keep

    def nd_is_not_determined(self, t):
        """What 'n.d.' means in this table when a footnote (notes, caption or the text of its page) defines it as not determined / not measured /
        no data: the definition as printed, else None (then 'n.d.' stays a value below detection)."""
        blob = " ".join([table_text(t)] + ([self.pages[t["page"] - 1]] if t.get("page") and 1 <= t["page"] <= len(self.pages) else []))
        m = _ND_NOT_DETERMINED.search(blob)
        return ws(m.group(0))[:60] if m else None

    def pmc_cell(self, t, cell):
        """True when a 14C-age cell carries a footnote mark whose footnote (caption, notes, the page text) says the sample is modern / given in
        percent modern carbon: '105.7 a' with 'a Modern sample, uncertainty given in percent modern carbon (pMC)' (source-complete review, 2026-10-27)."""
        m = re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*([a-h*†‡])\s*", ws(cell))
        if not m:
            return False
        blob = " ".join([table_text(t)] + ([self.pages[t["page"] - 1]] if t.get("page") and 1 <= t["page"] <= len(self.pages) else []))
        mk = re.escape(m.group(1))
        return bool(re.search(rf"(?:^|[\s(\[]){mk}\s*[):.]?\s+[^.\n]{{0,80}}?(?:pMC|percent\s+modern|modern\s+sample)", blob, re.I))

    def assumed_d13c(self, t, e):
        """True when a d13C column holds the values used for the 14C fractionation correction (the caption or notes say so, or other cells of
        the column carry a +-): there -25 without +- is the conventional assumed value (Myers-Smith 2008 Table 1, R2-54)."""
        if re.search(r"(?i)fractionation|assumed|estimated\s+\S*13C", table_text(t)):
            return True
        return any("±" in str(row[e["col"] - 1]) or "+/-" in str(row[e["col"] - 1]) for row in t["cells"] if len(row) >= e["col"])

    def add_measurement(self, b, t, r, e, var, pv, unc, notes, sid, occ, loc_row):
        from gidb import ids
        ctx, src = self.ctx, self.src
        locator = f"{loc_row} col {e['col']}" + (f"-{e['pair_high_col']}" if pv.get("censoring") == "range" and e.get("pair_high_col") else "")
        mid = ids.stable("msr", "sample_id", sid, var, "value", src, locator)
        mnote = ([e["basis_note"]] if e.get("basis_note") else []) + ([e["var_note"]] if e.get("var_note") else []) + list(notes)
        checks = pv.pop("_checks", None) or [(e["col"] - 1, pv["value_as_given"])]
        method_id = None
        if e.get("method"):
            method_id = ids.stable("mth", src, squash(e["method"]))
            b.add("method", {"method_id": method_id, "method_code": None, "name_as_given": e["method"][:300], "instrument": None, "standard_ref": None,
                             "description": f"as stated in the paper (p{e.get('method_page') or '?'}): {e['method_quote'][:300]}", "source_id": src})
        unit = e.get("unit")
        if unc not in (None, ""):
            try:
                unc = float(unc)
            except ValueError:                          # never lose the table for an unreadable uncertainty
                mnote.append(f"uncertainty {unc!r} not read as a number: not loaded")
                unc = None
        row = {"measurement_id": mid, "sample_id": sid, "variable_code": var, "variable_as_given": (e["header"] or None) and e["header"][:300],
               "statistic": pv.get("statistic") or "value", "value_as_given": pv["value_as_given"], "unit_as_given": unit, "value_num": pv["value_num"],
               "value_low": pv["value_low"], "value_high": pv["value_high"], "value_text": pv["value_text"], "censoring": pv["censoring"],
               "detection_limit": pv["detection_limit"], "uncertainty": unc,
               "uncertainty_kind": "unknown" if unc is not None else None, "method_id": method_id, "is_derived": 0, "derivation": None,
               "source_id": src, "source_locator": locator, "occurrence_id": occ, "digitised_from_figure": 0, "qc_flag": "unchecked", "qc_note": None}
        un = unit_norm_of(unit)
        if un:
            code, factor, note = un
            want = self.canon.get(var)
            if want and code != want and (code, want) in CONV:          # e.g. ug/L -> mg/L for a variable whose canonical unit is mg/L
                factor *= CONV[(code, want)]
                code, note = want, f"x{factor:g} (exact change of scale from {unit} to {want})"
            row["unit_norm"], row["normalisation"] = code, note
            for a, c in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
                if row[a] is not None:
                    row[c] = float(f"{row[a] * factor:.12g}")           # no binary noise (0.0248299999999 for 24.83 x 0.001)
        flags = qa_value(var, row)
        if e.get("ocr"):                                   # numbers from OCR text are checked against the page before use
            flags.append(("ocr_text", "value read from OCR text (Tesseract); decimal marks and digits of old scans are unreliable: check against the page image"))
            ctx.values_from_ocr += 1
        if e.get("verifier_close"):
            flags.append(("verifier_close", f"the verifier found the column close to, not exactly, the variable: {e['verifier_close']}"))
        if e.get("no_head"):
            flags.append(("text_table", "table read from plain text: the column was assigned from the text lines above the table, not from a heading cell"))
            ctx.values_text_table += 1
        for code, msg in flags:
            ctx.qa_flags[code if code in ("ocr_text", "text_table", "verifier_close") else f"{var}:{code}"] += 1
        # (source-complete review, 2026-10-27, about 600 values: Pumple, BzPM 0489, Morgenstern, Frappier NO3, GSC 85-11) the verifier's 'close' is about the
        # heading, not the value, which is checked against its cell: noted, but it does not make the value questionable on its own
        if any(c != "verifier_close" for c, _ in flags):
            ctx.qa_flagged_n += 1
            row["qc_flag"] = "questionable"
        if flags:
            mnote += [f"[{c}] {m}" for c, m in flags]
        if e.get("basis"):
            mnote.append(f"basis {e['basis']} stated on p{e.get('basis_page') or '?'}: {e['basis_quote'][:160]}")
        if mnote:
            row["qc_note"] = " | ".join(mnote)[:900]
        # (source-complete review, 2026-10-27, Mahony 2015 117 values, Morozova 2007 72) the same value of the same sample printed again by another table of the document
        # (Appendices A, C and D; Tab. 1 = Tab. 8.1): loaded once, the other table's cell stays in its occurrence
        vkey = (sid, var, row["statistic"], row["value_num"], row["value_low"], row["value_high"], row["value_text"], row["censoring"])
        seen_v = self.__dict__.setdefault("_sc_vals", {})
        if seen_v.get(vkey, t["table_id"]) != t["table_id"]:
            ctx.flags["values repeated by another table of the same document for the same sample: not loaded twice (SC)"] += 1
            return
        seen_v.setdefault(vkey, t["table_id"])
        if b.add("measurement", row):
            ctx.values_built += 1
            ctx.values_by_variable[var] += 1
            for c_, g_ in checks:                            # every printed cell the value comes from is checked against the table
                ctx.built_measurements.append((mid, self.doc_id, t["table_id"], r, c_, g_))
            self.report["measurements"] += 1
            if row["qc_flag"] == "questionable" and len(ctx.qa_flag_rows) < 20000:
                ctx.qa_flag_rows.append(mid)

    def post_checks(self, b):
        """Whole-table checks after the rows are built: grain-size sums, dry vs wet density."""
        merged = self.__dict__.get("_sc_merged_sf") or set()
        if merged:                                   # (source-complete review, 2026-10-27) a feature whose every row went onto the sample of an earlier table: no feature
            used = {s["sf_id"] for s in b.d.get("sample", [])} | {i["sf_id"] for i in b.d.get("interval", [])}
            drop = {f["sf_id"] for f in b.d.get("sampling_feature", []) if f["sf_id"] in merged and f["sf_id"] not in used}
            if drop:
                b.d["sampling_feature"] = [f for f in b.d["sampling_feature"] if f["sf_id"] not in drop]
                keep_sites = {f["site_id"] for f in b.d["sampling_feature"]}
                b.d["site"] = [s for s in b.d.get("site", []) if s["site_id"] in keep_sites]
                self.ctx.flags["features left empty by merged rows not built (SC)"] += len(drop)
        ms = b.d.get("measurement", [])
        if not ms:
            return
        bad = grain_size_check(ms)
        by_sample = defaultdict(dict)
        for m in ms:
            if m["variable_code"] in ("dry_bulk_density", "wet_bulk_density") and m["value_num"] is not None:
                by_sample[m["sample_id"]][m["variable_code"]] = m
        for sid, d in by_sample.items():
            if len(d) == 2 and d["dry_bulk_density"]["value_num"] > d["wet_bulk_density"]["value_num"]:
                for m in d.values():
                    bad[m["measurement_id"]] = "dry bulk density exceeds wet bulk density of the same sample"
        for m in ms:
            if m["measurement_id"] in bad:
                if m["qc_flag"] != "questionable":
                    self.ctx.qa_flagged_n += 1
                m["qc_flag"] = "questionable"
                m["qc_note"] = ((m["qc_note"] + " | ") if m["qc_note"] else "") + f"[row_check] {bad[m['measurement_id']]}"
                self.ctx.qa_flags["row_check"] += 1
                if len(self.ctx.qa_flag_rows) < 20000:
                    self.ctx.qa_flag_rows.append(m["measurement_id"])


def qa_value(var, row):
    """Plausibility of one measurement in its canonical unit. -> [(rule, message)]. The value is never changed."""
    out = []
    x = row.get("value_num")
    if x is None:
        return out
    rg = RANGES.get(var)
    if not rg:
        return out
    want = RANGE_UNIT.get(var)
    if want is not None:
        if row.get("unit_norm") == want and row.get("value_norm") is not None:
            v = row["value_norm"]
        else:
            return out                                     # unit unknown or not the canonical one: no range test
    else:
        v = x
    if v < rg[0] or v > rg[1]:
        out.append(("range", f"{v:g} outside the plausible range {rg[0]:g}..{rg[1]:g} for {var}"))
    if x < 0 and var not in ("d13c_toc", "d15n_bulk", "d18o_water", "d2h_water", "d_excess", "sample_temperature", "radiocarbon_age", "calibrated_age"):
        out.append(("negative", "negative value"))
    return out


def grain_size_check(bundle_rows):
    """Sand + silt + clay (+ gravel) of one sample must add up to 100 +- 4 %. -> {measurement_id: message}."""
    by = defaultdict(dict)
    for m in bundle_rows:
        if m["variable_code"] in GRAIN and m.get("value_norm") is not None and m.get("unit_norm") == "percent":
            by[m["sample_id"]][m["variable_code"]] = m
    flagged = {}
    for sid, d in by.items():
        if len(d) >= 3:
            tot = sum(m["value_norm"] for m in d.values())
            if tot < 96.0 or tot > 104.0:
                for m in d.values():
                    flagged[m["measurement_id"]] = f"grain-size fractions of this sample sum to {tot:.1f} % ({', '.join(sorted(d))})"
    return flagged
