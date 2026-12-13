"""Column mapping for hpc/repos_adapter.py: which column of a repository table is a feature id, a depth, a coordinate, a measured
variable of nomenclature/vocab/slot_variable.csv, or something that stays verbatim in occurrence.extra_as_given.

Three layers, strongest first (the adapter merges them; every entry says who decided and why):
  1. overrides   hpc/repos_colmap_overrides.json     written by a person; wins over everything
  2. rules       this module                          the header decides (name + unit); when it does not, the head of the EML definition does;
                                                         regular expressions, exclusion words, vetoes ('derived', 'adjusted', 'per layer', 'sigma', respired
                                                         CO2 ...) and unit gates. Every decision records its evidence (hpc/out/repos_adc_columns.csv).
  3. llm cache   $PSDB/hpc/out/colmap_<repo>_llm.jsonl  proposals of the local LLM (hpc/repos_colmap_llm.py); only for columns the
                                                         rules left undecided. The model maps columns to variables, nothing else:
                                                         units and values are copied by code, never by the model.
A proposal is accepted only when the variable exists in slot_variable.csv AND the unit of the column fits the variable (unit gate).
Variables whose mass basis matters (gravimetric water / ice content) are never assigned here: they carry the pseudo code
'water_content_gravimetric' / 'ice_content_gravimetric' and the adapter resolves dry or wet from evidence in the data (masses in
the same row, or values above 100 %) or leaves the column unloaded and lists it for a person. Mass bases are never assumed.

CLI (CPU):  python hpc/repos_colmap.py selftest                         the rules on the cases found in the reviews of the real tables
            python hpc/repos_adc.py prompts [--repo adc|ncdc|nsidc]        writes colmap_<repo>_prompts.jsonl (the numeric columns no rule could decide)
            python hpc/repos_colmap_llm.py --repo adc [--merge|--dry-run N|--selftest]   the model step (GPU) / the reviewable merge colmap_<repo>.json
"""
import csv
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

PSDB = Path(os.environ.get("PSDB", "/path/to/psdb"))
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OUT = Path(os.environ["REPOS_OUT_DIR"]) if os.environ.get("REPOS_OUT_DIR") else PSDB / "hpc" / "out"      # REPOS_OUT_DIR: tests write elsewhere

ROLES = ("feature", "site", "sample", "lat", "lon", "elev", "date", "year", "depth_top", "depth_bottom", "depth", "interval_depth", "interval_label",
         "interval_texture", "interval_cryostructure", "interval_horizon", "interval_description", "variable", "extra")
PSEUDO = {"water_content_gravimetric": "gravimetric water content: dry or wet basis decided from evidence in the data",
          "ice_content_gravimetric": "gravimetric ice content (vocabulary basis: dry mass): confirmed from evidence in the data"}
# variables an LLM or a rule may only propose for tables that are not time series (the adapter checks); never from the model alone
NOT_FOR_TIME_SERIES = {"sample_temperature", "water_content_volumetric", "ph_sediment", "ph_water", "electrical_conductivity_water"}


# =====================================================================================================================
# vocabulary
# =====================================================================================================================
_VOCAB = {}


def load_vocab(psdb=None):
    """{code: {label, definition, unit, family}} of the 'variable' slot (nomenclature/vocab/slot_variable.csv)."""
    if _VOCAB:
        return _VOCAB
    p = Path(psdb or PSDB) / "nomenclature" / "vocab" / "slot_variable.csv"
    for r in csv.DictReader(open(p, encoding="utf-8-sig", newline="")):
        _VOCAB[r["code"]] = {"label": r["label"], "definition": (r.get("definition") or "")[:300], "unit": r.get("canonical_unit") or "",
                             "family": r.get("family") or ""}
    return _VOCAB


# =====================================================================================================================
# units
# =====================================================================================================================
# EML standardUnit / customUnit text -> the symbol used in headers and in gidb/units.py (exact relabelling only)
EML_UNITS = {
    "percent": "%", "dimensionless": "dimensionless", "centimeter": "cm", "meter": "m", "millimeter": "mm", "micrometer": "um",
    "kilometer": "km", "celsius": "degC", "degree": "degree", "gram": "g", "milligram": "mg", "microgram": "ug", "kilogram": "kg",
    "gramsPerCubicCentimeter": "g/cm3", "gramPerCubicCentimeter": "g/cm3", "kilogramPerCubicMeter": "kg/m3",
    "milligramPerLiter": "mg/L", "microgramPerLiter": "ug/L", "nanogramPerLiter": "ng/L", "milligramPerKilogram": "mg/kg",
    "milligramPerGram": "mg/g", "microgramPerGram": "ug/g", "nanogramPerGram": "ng/g", "gramPerKilogram": "g/kg",
    "partsPerMillion": "ppm", "partsPerBillion": "ppb", "partsPerThousand": "ppt", "permil": "permil", "microsiemenPerCentimeter": "uS/cm",
    "microSiemensPerCentimeter": "uS/cm", "microsiemens": "uS/cm", "microSiemens": "uS/cm", "millisiemenPerCentimeter": "mS/cm",
    "milliSiemensPerCentimeter": "mS/cm", "micromolePerLiter": "umol/L", "uM": "uM", "millimolePerLiter": "mmol/L", "mole": "mol",
    "centimeterCubed": "cm3", "CentimeterCubed": "cm3", "cubicCentimeter": "cm3", "nominalYear": "yr", "year": "yr", "yearBeforePresent": "yr BP",
    "kilogramPerMeterSquared": "kg/m2", "gramPerMeterSquared": "g/m2", "practicalSalinityUnit": "PSU", "pH": "pH",
}
_UC = [  # (class, regex on the normalised unit text)
    ("percent", r"^(%|percent(age)?|pct|perc|wt ?%|% ?wt|% ?(dry|wet|vol|volume|by (weight|volume|mass)|w/w|v/v|dw|dm)|wt percent|weight percent|% of .+)$"),
    ("permil", r"^(.*(permil|per mil(le)?|‰|o/oo|0/00|permille).*|‰? ?(vsmow|vpdb|smow|pdb)|per mil (vsmow|vpdb))$"),
    ("density", r"^(g ?/ ?cm ?\^?-?3|g ?cm ?\^?-3|g/cc|g ?/ ?ml|kg ?/ ?m ?\^?-?3|kg ?m ?\^?-3|mg ?/ ?cm3|t ?/ ?m3|g cm-3|gcm-3|g/cm3|"
                 r"grams? per cubic cent\w+|gramspercubiccentimeter|g/cm\*\*3)$"),
    ("mass_per_mass", r"^(mg ?/ ?g|ug ?/ ?g|ng ?/ ?g|g ?/ ?kg|mg ?/ ?kg|ug ?/ ?kg|ng ?/ ?kg|mg ?g-1|ug ?g-1|ng ?g-1|g ?kg-1|mg ?kg-1|"
                      r"umol ?/ ?g|mmol ?/ ?kg|umol ?g-1|\w+ ?/ ?g soil|ug c ?/ ?g|mg c ?/ ?g|umol ?g\^-1)$"),
    ("conc_vol", r"^(mg ?/ ?l|ug ?/ ?l|ng ?/ ?l|g ?/ ?l|umol ?/ ?l|mmol ?/ ?l|nmol ?/ ?l|um|mm|mol ?/ ?l|mg ?l-1|ug ?l-1|umol ?l-1|meq ?/ ?l|"
                 r"mg c ?/ ?l|ug c ?/ ?l|mg ?/ ?dm3|mg ?/ ?ml|ug ?/ ?ml)$"),
    ("mass_per_area", r"^(g ?/ ?m ?\^?-?2|kg ?/ ?m ?\^?-?2|kg c ?m-2|g c ?m-2|kg c ?/ ?m2|g ?m-2|kg ?m-2)$"),
    ("conductivity", r"^(us ?/ ?cm|ms ?/ ?cm|ms ?/ ?m|us|ms|us ?cm-1|ms ?cm-1|microsiemens?( per cm| ?/ ?cm)?|microsiemenpercentimeter|us ?/ ?m|\?s ?/ ?cm)$"),
    ("length", r"^(cm|m|mm|um|km|centimet\w+|met(er|re)s?|millimet\w+|in|inch(es)?|ft|feet)$"),
    ("temperature", r"^(deg ?c|degc|°c|c|celsius|degrees? c(elsius)?|k)$"),
    ("age", r"^(yr ?bp|years? bp|cal ?\.? ?(yr|years?)? ?bp|ka|ka bp|yr|years?|14c yr bp|bp|cal bp|yrs? bp|a bp|calbp)$"),
    ("count", r"^(n|count|counts|#|number|no|cells?|copies|reads|individuals|grains)(\s?/\s?.+)?$"),
    ("mixing_ratio", r"^(ppm|ppb|ppmv|ppbv|ppt|umol ?/ ?mol|nmol ?/ ?mol|%\s?v)$"),
    ("ph", r"^(ph|ph units?)$"),
    ("salinity", r"^(psu|pss-?78?|g ?/ ?kg|ppt|practical salinity.*|g ?kg-1)$"),
    ("volume", r"^(cm3|cm\^3|ml|l|m3|cubic cent\w+|cm ?\*\*3|cc|centimetercubed)$"),
    ("mass", r"^(g|mg|kg|ug|gram\w*|milligram\w*|kilogram\w*)$"),
    ("dimensionless", r"^(dimensionless|unitless|ratio|fraction|-|none|na|n/a|1)$"),
]
_UCR = [(k, re.compile(rx, re.I)) for k, rx in _UC]


def norm_unit(u):
    s = unicodedata.normalize("NFKC", str(u or "")).strip()
    s = s.replace("µ", "u").replace("μ", "u").replace("−", "-").replace("·", " ").replace("⁻¹", "-1").replace("⁻²", "-2").replace("³", "3").replace("²", "2")
    return re.sub(r"\s+", " ", s).strip().strip("[]()").strip()


def unit_class(u):
    """Class of a unit text: percent, permil, density, mass_per_mass, conc_vol, mass_per_area, conductivity, length, temperature, age,
    count, mixing_ratio, ph, salinity, volume, mass, dimensionless; 'none' when empty; 'other' when not recognised."""
    s = norm_unit(u)
    if not s:
        return "none"
    for k, rx in _UCR:
        if rx.match(s):
            return k
    return "other"


# classes a variable's unit may have; empty set = the unit is free (categorical or no canonical unit)
_CANON_OK = {"percent": {"percent"}, "g_per_cm3": {"density"}, "mg_per_L": {"conc_vol"}, "ug_per_g": {"mass_per_mass"}, "ng_per_g": {"mass_per_mass"},
             "permil_VPDB": {"permil"}, "permil_VSMOW": {"permil"}, "permil": {"permil"}, "uS_per_cm": {"conductivity"}, "um": {"length"},
             "m": {"length"}, "degC": {"temperature"}, "yr_BP": {"age"}, "cal_yr_BP": {"age"}, "pH": {"ph", "none", "dimensionless"}, "count": {"count"},
             "count_per_cm3": {"count"}, "g_per_kg": {"salinity", "mass_per_mass", "mixing_ratio"}, "mg_per_g": {"mass_per_mass"}, "mg_per_g_SOC": {"mass_per_mass"},
             "dimensionless": {"dimensionless", "none"}, "1e-6_SI": {"other", "none", "dimensionless"}}


def unit_fits(variable, unit_text, vocab=None):
    """True when the unit of a column is plausible for the variable (the unit gate). An empty unit fits only variables without a
    canonical unit (categorical, accession, free) and pH / dimensionless ones."""
    v = (vocab or load_vocab()).get(variable)
    if v is None:
        return False
    canon = v["unit"]
    cls = unit_class(unit_text)
    if not canon:
        return True
    ok = _CANON_OK.get(canon)
    if ok is None:
        return True
    if cls == "none":
        return canon in ("pH", "dimensionless", "1e-6_SI")
    if cls == "dimensionless" and canon == "percent":
        return False                                                        # a percent column must say percent somewhere
    if canon == "permil" and cls == "other":
        return True
    return cls in ok


# =====================================================================================================================
# header parsing
# =====================================================================================================================
# unit suffixes that researchers join to the name with an underscore, a hyphen or a blank ('bulk_density_g_cm-3', 'TOC_g_kg', 'NO3_umol_L', 'd13C_per_mil'):
# lower-case suffix as printed -> the same unit written with '/' (unit_class and normalize_unit read that); a closed list, nothing else is taken for a unit
_USUF = {
    "g_cm-3": "g/cm3", "g_cm3": "g/cm3", "g_cm^-3": "g/cm3", "gcm-3": "g/cm3", "gcm3": "g/cm3", "g_cc": "g/cc", "g_ml": "g/ml", "kg_m-3": "kg/m3", "kg_m3": "kg/m3",
    "mg_cm3": "mg/cm3", "t_m3": "t/m3",
    "g_kg": "g/kg", "gkg": "g/kg", "g_kg-1": "g/kg", "mg_kg": "mg/kg", "mgkg": "mg/kg", "mg_kg-1": "mg/kg", "ug_g": "ug/g", "ugg": "ug/g", "ug_g-1": "ug/g",
    "mg_g": "mg/g", "mg_g-1": "mg/g", "g_g": "g/g", "ng_g": "ng/g", "ug_kg": "ug/kg", "umol_g": "umol/g", "mmol_kg": "mmol/kg",
    "mg_l": "mg/L", "mgl": "mg/L", "mg_per_l": "mg/L", "mg_l-1": "mg/L", "ug_l": "ug/L", "ugl": "ug/L", "g_l": "g/L", "ng_l": "ng/L", "umol_l": "umol/L", "mmol_l": "mmol/L",
    "us_cm": "uS/cm", "uscm": "uS/cm", "ms_cm": "mS/cm", "ms_m": "mS/m",
    "kg_m2": "kg/m2", "kg_m-2": "kg/m2", "g_m2": "g/m2",
    "cm": "cm", "mm": "mm", "m": "m", "km": "km",
    "pct": "%", "percent": "%", "perc": "%", "wt_pct": "%", "pct_wt": "%", "wt_percent": "%", "vol_pct": "%", "vol_percent": "%", "volpct": "%", "wtpct": "%",
    "permil": "permil", "per_mil": "permil", "permille": "permil", "per_mille": "permil",
    "degc": "degC", "deg_c": "degC", "degrees_c": "degC", "celsius": "degC",
    "yr_bp": "yr BP", "yrs_bp": "yr BP", "cal_bp": "cal yr BP", "ka": "ka",
}
_USUF_RX = re.compile(r"^(.*?[A-Za-z0-9])[_\- ](" + "|".join(re.escape(k) for k in sorted(_USUF, key=len, reverse=True)) + r")$", re.I)


def split_header_unit(h):
    """'GMC, %' -> ('GMC', '%'); 'Dry Bulk Density (g cm-3)' -> (..., 'g cm-3'); '%N' -> ('N', '%'); 'Sample depth, cm' -> ('Sample depth', 'cm').
    The name is returned stripped of the unit text; the caller keeps the header as printed for every locator."""
    s = (h or "").strip()
    m = re.match(r"^(.*?)[\s,;:]*[\[(]([^\[\]()]{1,24})[\])]\s*$", s)
    if m and m.group(1).strip():
        return m.group(1).strip(), m.group(2).strip()
    m = re.match(r"^(.*\S)\s*,\s*([^,]{1,20})$", s)
    if m and unit_class(m.group(2)) not in ("other", "none"):
        return m.group(1).strip(), m.group(2).strip()
    m = _USUF_RX.match(s)
    if m and unit_class(_USUF[m.group(2).lower()]) not in ("other", "none"):
        return m.group(1).strip(), _USUF[m.group(2).lower()]
    m = re.match(r"^(%)\s*([A-Za-z].*)$", s)
    if m:
        return m.group(2).strip(), "%"
    m = re.match(r"^(.*[a-z0-9])(Pct|Percent)$", s)                       # CamelCase headers: ClayPct, IceVisPct, ExcessIcePct
    if m and len(m.group(1)) >= 2:
        return m.group(1), "%"
    m = re.match(r"^(.*\S)\s*(%|‰|permil)$", s)
    if m:
        return m.group(1).strip(), m.group(2)
    return s, None


def camel_split(s):
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return s


def norm_text(*parts):
    """Lower-case text for the regular expressions: the plain lower-case form AND the camel-case-split form, both with punctuation
    turned into blanks (so 'DepthTop_cm' is found as 'depth top cm' and 'pH-fnl' as 'ph fnl')."""
    out = []
    for p in parts:
        p = unicodedata.normalize("NFKC", str(p or ""))
        a = re.sub(r"[^\w%‰°]+", " ", p.lower().replace("_", " ")).strip()
        b = re.sub(r"[^\w%‰°]+", " ", camel_split(p).lower().replace("_", " ")).strip()
        out.append(a)
        if b != a:
            out.append(b)
    return " | ".join(x for x in out if x)


def eml_unit_symbol(u):
    if not u:
        return None
    return EML_UNITS.get(u, EML_UNITS.get(u[:1].lower() + u[1:], u))


def percent_word(*texts):
    return any(re.search(r"percent|per ?cent|\bpct\b|%", t or "", re.I) for t in texts)


# (verification round 7, 2026-10-29) a mass unit qualified by the material weighed: 'g-soil cm-3', 'g soil/cm3', 'g dry soil cm-3', 'g-dw cm-3' -> 'g cm-3'
UNIT_MASS_QUAL = re.compile(r"^(k?g|mg)[- ](?:dry[- ])?(?:soil|sed|sediment|dw|dm|solids?)(\s*/?\s*(?:cm|m|dm)\s*-?\s*3|\s+(?:cm|m|dm)-3)$", re.I)


def resolve_unit(col):
    """(unit text, source) for a column: header unit > sub-header unit > EML unit (mapped to a symbol) > unit named in the definition."""
    if col.get("unit_hdr"):
        q = UNIT_MASS_QUAL.match(norm_unit(col["unit_hdr"]))
        if q and unit_class(q.group(1) + q.group(2)) != "other":
            # (R7 2026-10-29, fixcheck_059/060) Gunther 2024 'Bulk Density (g-soil cm-3)': the mass names what is weighed (soil); the unit is
            # g cm-3. The header as printed stays in variable_as_given
            return q.group(1) + q.group(2), "header"
        return col["unit_hdr"], "header"
    if col.get("unit_sub"):
        return col["unit_sub"], "subheader"
    u = eml_unit_symbol(col.get("unit_eml"))
    if u and u != "dimensionless":
        return u, "eml"
    if percent_word(col.get("definition"), col.get("label")):
        return "%", "definition"
    if u:
        return u, "eml"
    d = col.get("definition") or ""
    m = re.search(r"\b(?:in|expressed in|measured in|units? of)\s+(centimet\w+|met(?:er|re)s?|millimet\w+|feet|inches|grams?)\b", d, re.I)
    if m:
        return {"centimeters": "cm", "centimeter": "cm", "meters": "m", "meter": "m", "metres": "m", "millimeters": "mm"}.get(m.group(1).lower(), m.group(1)), "definition"
    return None, None


# =====================================================================================================================
# rules
# =====================================================================================================================
NOT_SAMPLE_DEPTH = r"thaw|active layer|\balt\b|water (table )?(depth|level|height)|snow|permafrost table|borehole depth|bore ?hole depth|total depth|max(imum)? depth|basal|" \
                   r"depth to\b|rock ?depth|bedrock|(lake|pond|river|stream) ?depth|depth units?|sand ?grav\w* ?depth|permafrost depth|frost depth|root(ing)?|tree|well depth|depth of (the )?(borehole|water|snow|thaw|permafrost)|sediment depth|seddep|sed dep|depth range|diameter|depth_?mid|mid ?depth|\bmid\b"
RX = {k: re.compile(v, re.I) for k, v in {
    "lat": r"(^|\s)(lat|latitude|lat ?wgs\d*|lat ?dd|lat ?deg|lat ?n|y ?coord(inate)?|northing)(\s|$)",
    "lon": r"(^|\s)(lon|long|longitude|lng|lon ?wgs\d*|lon ?dd|lon ?deg|lon ?w|x ?coord(inate)?|easting)(\s|$)",
    "elev": r"(^|\s)(elev|elevation|elev ?asl|altitude|asl|m a ?s ?l|elev ?ellip\w*|height a ?s ?l)(\s|$)",
    "date": r"(^|\s)(date|dates|datetime|date ?time|sampling date|collection date|sample date|date sampled|date collected|observation date|field date)(\s|$)",
    "year": r"^(year|yr|sampling year|collection year)$",
    "depth_top": r"(level|layer|horizon|interval|slice|segment|section|increment)\s*(top|upper|start)(\s|$)|(top|upper|start|from|begin|min)\s*(sample )?depth|depth\s*(top|upper|from|start|min|begin)|^top( \(?(cm|m)\)?)?$|^upper( \(?(cm|m)\)?)?$|depth\s*t\b|dpth ?top|top ?depth|upper depth|depth upper",
    "depth_bottom": r"(level|layer|horizon|interval|slice|segment|section|increment)\s*(bottom|bot|lower|base|end)(\s|$)|(bottom|lower|base|end|to|max|bot)\s*(sample )?depth|depth\s*(bottom|bot|lower|to|end|base|max)|^bottom( \(?(cm|m)\)?)?$|^lower( \(?(cm|m)\)?)?$|depth\s*b\b|dpth ?bot|bottom depth|lower depth|depth lower|depth bot",
    "depth": r"^(sample )?depth( ?\(?(cm|m|mm)\)?| cm| m)?$|^depth[ ,]?\s*(cm|m|mm)?$|sample depth|depth interval|interval depth|depth range|unit depth|layer depth|horizon depth|depth of (the )?sample|^depth\b|\bdepth ?cm$|\bdepth ?m$",
    "feature": r"(^|\s)(core|core ?id|core ?name|cores?|borehole|bore ?hole|boring|drill ?hole|hole|pit|profile|profile ?id|plot|plot ?id|plot ?name|site ?id|siteid|site ?id ?\w+|"
               r"site ?name|site|station|stn|transect|trans ?id|exposure|location|loc ?code|locality|point|monolith|coring ?site)(\s|$)",
    "sample": r"(^|\s)(sample ?id\w*|sample ?name|sample ?label|sample ?code|sample ?number|sample ?no|sample ?num|sample|samp ?id|lab ?id|lab ?number|lab ?code|specimen|"
              r"physical ?samp\w*|container ?(id|no|number|#)|bag ?id|sampleid\w*|id ?samp\w*|sample ?id ?\w+|layer ?id|site ?layer ?id|horizon ?id|sampleidlab|sampleidfld|sampleidfnl|sample ?id ?chem)(\s|$)",
}.items()}
FEATURE_RANK = ["core", "borehole", "bore hole", "boring", "drill", "pit", "profile", "monolith", "plot", "site id", "siteid", "site name", "site", "station", "transect", "exposure", "locality", "location", "point", "hole"]


FEATURE_EXACT = ("core id", "core name", "core", "borehole id", "borehole name", "borehole", "bore hole", "boring", "drill hole", "hole", "pit id", "pit", "profile id", "profile",
                 "monolith", "plot id", "plot name", "plot", "site id", "siteid", "site name", "site", "station id", "station", "stn", "transect id", "transect", "exposure",
                 "locality", "location", "location id", "point")


def feature_rank(text):
    """Rank of a feature-id column (lower wins): 0-99 exact id-like names in FEATURE_EXACT order, 100+ names that only contain a word of FEATURE_RANK."""
    for part in str(text).split(" | "):
        part = part.strip()
        if part in FEATURE_EXACT:
            return FEATURE_EXACT.index(part)
    for i, w in enumerate(FEATURE_RANK):
        if w in text:
            return 100 + i
    return 200


# (variable, name regex (on the camel-split + plain text), exclusion regex or None, minimum evidence note)
VAR_RULES = [
    ("excess_ice_content", r"(^|\s)(eic|excess ice( content)?|excess ice \(?%\)?)(\s|$)", r"mass|volume|\bg\b|cm3|without", 0),
    ("visible_ice_content", r"(^|\s)(visible ice( content)?|ice ?vis\w*|percent visible ice|vis ice)(\s|$)", r"thick|depth|length|lens|bubble", 0),
    ("ice_content_volumetric", r"(^|\s)(vic|volumetric ice( content)?|ice content vol\w*|ice vol\w*)(\s|$)", r"adjust", 0),
    ("ice_content_gravimetric", r"(^|\s)(gic|gravimetric ice( content)?)(\s|$)", None, 0),
    ("ice_content_unspecified", r"(^|\s)(ice content|ice ?%|% ?ice|total ice|percent ice|ice by (volume|weight|mass))(\s|$)", r"excess|volumetric|gravimetric|mass|cm3|volume,? cm|(^|\s)g(\s|$)|wedge|thickness|depth", 0),
    ("water_content_volumetric", r"(^|\s)(vmc|volumetric (moisture|water)( content)?|vol\w* (moisture|water) content|vwc|moist(ure)? vol\w*)(\s|$)|(moisture|water)( \(water\))? content,? (is )?volumetric",
     r"without|\bei\b|excess|decant|adjust", 0),
    ("water_content_gravimetric", r"(^|\s)(gmc|gravimetric (moisture|water)( content)?|gravimetric|water content|moisture content|gwc|moisture|moist(ure)? wt\w*)(\s|$)",
     r"without|\bei\b|excess|volumetric|vol\b|volpct|snow|soil moisture sensor|decant|adjust|crs ?frag", 0),
    ("frozen_bulk_density", r"frozen (bulk )?density|density,? frozen", None, 0),
    ("dry_bulk_density", r"dry (bulk )?(density|bd)|(^|\s)dbd(\s|$)|bulk density,? dry|dry density|bulk ?dens\w* dry|(^|\s)dens(ity)? dry", r"crs ?frg|coarse|adjust|unfr", 0),
    ("wet_bulk_density", r"wet (bulk )?(density|bd)|wbd|bulk density,? wet|moist (bulk )?density", None, 0),
    ("bulk_density_unspecified", r"bulk ?dens\w*|(^|\s)bd(\s|$)|(^|\s)bulk ?density(\s|$)", r"snow|water|ice density|particle|grain|solid", 0),
    ("grain_density", r"(grain|particle|solids?) density", None, 0),
    ("specific_gravity", r"specific gravity", None, 0),
    ("porosity", r"(^|\s)porosity(\s|$)", None, 0),
    ("total_organic_carbon", r"(^|\s)(toc|total organic carbon|organic carbon|org c|c org|corg|oc|soc|organic c|c organic|oc ?%|% ?oc|soil organic carbon)(\s|$)",
     r"dissolved|doc\b|density|stock|storage|flux|respir|d13|δ13|13c|14c|n alkane|microb|ratio|/tc|tc ratio", 0),
    ("total_inorganic_carbon", r"(^|\s)(tic|total inorganic carbon|inorganic carbon|c inorg)(\s|$)", r"dissolved|dic", 0),
    ("total_carbon", r"(^|\s)(tc|total carbon|total c|c total|carbon total|c ?%|% ?c|c percent|carbon content|%c)(\s|$)", r"organic|inorganic|dissolved|density|stock|flux|13|14|respir|microb|ratio", 0),
    ("total_nitrogen", r"(^|\s)(tn|total nitrogen|total n|n total|nitrogen total|n ?%|% ?n|n percent|nitrogen content|%n)(\s|$)", r"dissolved|density|stock|flux|15|nitrate|ammonium|mineral|inorganic|\bon\b", 0),
    ("total_sulfur", r"(^|\s)(ts|total sulfur|total sulphur|% ?s|s ?%)(\s|$)", r"flux", 0),
    ("toc_tn_ratio_mass", r"(c ?[:/] ?n|c n ratio|c to n)\b.*(mass|weight)|(mass|weight).*(c ?[:/] ?n)", None, 0),
    ("cn_ratio_atomic", r"(c ?[:/] ?n|c n ratio|c to n)\b.*(atomic|molar)|(atomic|molar).*(c ?[:/] ?n)", None, 0),
    ("loss_on_ignition", r"(^|\s)(loi|loss on ignition)(\s|$)", None, 0),
    ("organic_matter_content", r"(organic matter|(^|\s)om(\s|$)|% ?om|org matter)", r"dissolved|dom|microb|flux|respir|leach|pool|stock|storage", 0),
    ("calcium_carbonate", r"(caco3|calcium carbonate|carbonate content|% ?carbonate)", None, 0),
    ("sand_fraction", r"(^|\s)(sand|sand ?%|% ?sand|sand fraction|sand percent)(\s|$)", r"fine sand|medium sand|coarse sand|very", 0),
    ("silt_fraction", r"(^|\s)(silt|silt ?%|% ?silt|silt fraction|silt percent)(\s|$)", r"fine silt|medium silt|coarse silt|very", 0),
    ("clay_fraction", r"(^|\s)(clay|clay ?%|% ?clay|clay fraction|clay percent)(\s|$)", r"mineral", 0),
    ("gravel_fraction", r"(^|\s)(gravel|grav|gravel ?%|% ?gravel|gravel fraction|coarse fragments?)(\s|$)", None, 0),
    ("d13c_toc", r"((d|δ|delta) ?13 ?c|d13c|δ13c|13c ?/ ?12c|c ?13)", r"co2|ch4|doc|n alkane|alkane|dic|respir|dissolved|methane|carbon dioxide|cellulose|lipid", 0),
    ("d15n_bulk", r"((d|δ|delta) ?15 ?n|d15n|δ15n|15n ?/ ?14n)", r"nitrate|no3|nh4|ammon|tdn|dissolved|std|stdev|\bsd\b", 0),
    ("delta14c_om", r"((Δ|delta|d) ?14 ?c|d14c|Δ14c)", r"co2|ch4|doc|dic|respir|dissolved|methane", 0),
    ("f14c", r"(f14c|fraction modern|frac ?mod(ern)?|(^|\s)f modern|(^|\s)fm(\s|$))", r"co2|ch4|doc|dic|respir|dissolved|error|err\b", 0),
    ("radiocarbon_age", r"(14c|c14|radiocarbon)\s*(age|date|yr|years)|(age|date).*(14c|c14|radiocarbon)|conventional age|13c normalized age|c14 age", r"cal|±|error|uncert|std|sigma", 0),
    ("calibrated_age", r"((^|\s)cal(ibrated)? ?(age|yr|years|date)|median age|age cal)", r"range|min|max|±|error|lower|upper|uncal|plus|minus|sigma|\bsd\b|cal cal", 0),
    ("osl_age", r"(^|\s)osl( ?age)?(\s|$)", None, 0),
    ("lab_code", r"((ams )?lab(oratory)? ?(id|number|no|code|#|sample)|ams lab|c14 lab number|14c lab number)", r"sample name|field", 0),
    ("dry_density_placeholder_never", r"^$", None, 0),
    ("ph_sediment", r"(^|\s)ph(\s|$)", r"cacl|kcl|buffer|ph meter|probe|water ph|stream|river|dissolved|lbc|capacity|ppm|/ ?ph|ph ?/|pond|lake|puddle", 0),
    ("salinity", r"(pore ?water|porewater|melt|soil|sediment|ground ?ice|permafrost|extract|thawed|core) (salinity|sal)(\s|$)|(^|\s)(salinity|sal)(\s|$).*(pore ?water|porewater|melt|soil|sediment|ground ?ice|thawed)", None, 0),
    ("sample_temperature", r"(sample|soil|ground|core) temp(erature)?", r"air|surface|logger|mean|average|annual|daily|hourly|incubation", 0),
    ("hg_total", r"(^|\s)(thg|total mercury|hg total|hg|mercury)(\s|$)", r"methyl|mehg|flux|air", 0),
    ("doc_concentration", r"(^|\s)(doc|dissolved organic carbon)(\s|$)", r"d13|δ13|14c|flux", 0),
    ("dic", r"(^|\s)(dic|dissolved inorganic carbon)(\s|$)", r"d13|δ13|14c", 0),
    ("d18o_water", r"((d|δ|delta) ?18 ?o|d18o|δ18o|18o ?/ ?16o)", r"cellulose|carbonate|calcite|speleothem|tooth|bone|wood|tree|plant|leaf|sulfate|nitrate|no3|so4|po4|phosphate|nh4|ammon", 0),
    ("d2h_water", r"((d|δ|delta) ?(2h|d)\b|d2h|δ2h|deuterium|dd\b|d ?2h/1h)", r"n alkane|lipid|cellulose|excess", 0),
    ("d_excess", r"d[- ]?excess|deuterium excess", None, 0),
    ("microbial_biomass", r"(microbial biomass|biomass c|mbc|biomass carbon)", r"plant|above ?ground|vegetation|moss|shrub", 0),
]
VAR_RX = [(v, re.compile(rx, re.I), (re.compile(ex, re.I) if ex else None)) for v, rx, ex, _ in VAR_RULES if v != "dry_density_placeholder_never"]
EXTRA_NAMES = re.compile(r"^(notes?|comments?|remarks?|description|desc|observations?|obs|flag|flags|qc|quality|method|methods|reference|ref|source|citation|"
                         r"investigator|analyst|operator|project|study ?area|treatment|trtmnt|row|row ?id|line|index|number|n|nr|no|id)(\s|$)|notes|comment|remark", re.I)
WATER_CTX = re.compile(r"\bwater|\bice\b|ice wedge|wedge|melt|pore ?water|permafrost ice|groundwater|supernatant", re.I)
NONWATER_CTX = re.compile(r"cellulose|carbonate|calcite|speleothem|bone|tooth|wood|tree ring|leaf|plant|collagen|shell|bulk soil|sediment core isotopes", re.I)


# Chinese column names (NCDC / NIEER portal tables). Unanchored: CJK text is not separated by blanks from the unit ('含水量(%)', '采样深度cm').
# (role | variable, regex, exclusion regex or None). The first match wins; units are taken from the header ('(%)', 'cm', 'g/cm3') as for any other table.
CN_RULES = [
    ("lat", r"纬度|北纬|^lat", None), ("lon", r"经度|东经|^lon", None), ("elev", r"海拔|高程", None),
    ("date", r"采样日期|调查日期|观测日期|采集日期|采样时间|日期|时间", r"间隔|时间序列|年"), ("year", r"^年$|^年份$|调查年份|采样年份", None),
    ("depth_top", r"上限|顶深|起始深度|深度上限|上界|层顶", None), ("depth_bottom", r"下限|底深|终止深度|深度下限|下界|层底", None),
    ("depth", r"采样深度|取样深度|土层深度|样品深度|^深度|深度\(|深度cm|深度m|埋深", r"冻结深度|融化深度|活动层|水位|积雪|雪深|最大|总深|钻孔深|孔深"),
    ("feature", r"钻孔编号|钻孔号|钻孔|孔号|剖面编号|剖面|样地编号|样地|样点编号|样点|采样点|站点|站名|点位|样方", r"深度|日期|类型|位置描述|数量|个数"),
    ("sample", r"样品编号|样品号|样品名称|样品代码|样号|样本编号|标本", None),
    ("interval_label", r"层位|土层|土壤层次|地层|层次|发生层|土壤类型", None), ("interval_texture", r"质地|岩性|粒度类别", None),
    ("interval_cryostructure", r"冷生构造|冰结构|冰类型|冰层类型", None),
    ("variable:total_organic_carbon", r"有机碳|soc|toc", r"密度|储量|碳库|通量|溶解|可溶|同位素|δ|13c|14c"),
    ("variable:total_carbon", r"全碳|总碳", r"有机|无机|密度|储量"), ("variable:total_nitrogen", r"全氮|总氮", r"铵|硝|溶解|同位素|15n"),
    ("variable:organic_matter_content", r"有机质", r"溶解"),
    ("variable:dry_bulk_density", r"干容重|干密度|干体积质量", None), ("variable:bulk_density_unspecified", r"容重|土壤密度|体积质量", r"干|湿|冻结|冰"),
    ("variable:water_content_volumetric", r"体积含水量|体积含水率|体积水分|体积湿度", None),
    ("variable:water_content_gravimetric", r"质量含水量|重量含水量|质量含水率|重量含水率|含水量|含水率|水分含量", r"体积|液态|未冻|土壤水分传感|冻结前"),
    ("variable:ice_content_volumetric", r"体积含冰量|体积冰含量|体积含冰率", None), ("variable:ice_content_gravimetric", r"质量含冰量|重量含冰量|质量含冰率", None),
    ("variable:ice_content_unspecified", r"含冰量|含冰率|冰含量", r"体积|质量|重量|超冰"), ("variable:excess_ice_content", r"超冰量|超冰含量|超量冰", None),
    ("variable:ph_sediment", r"^ph|酸碱度|土壤ph", None), ("variable:sand_fraction", r"砂粒|沙粒|砂含量|砂\(", r"粉"),
    ("variable:silt_fraction", r"粉粒|粉砂含量|粉粒含量", None), ("variable:clay_fraction", r"黏粒|粘粒|黏土含量|粘土含量", None), ("variable:gravel_fraction", r"砾石|砾含量|石砾", None),
    ("variable:d18o_water", r"δ18o|d18o|氧同位素|18o", None), ("variable:d2h_water", r"δd|δ2h|d2h|氢同位素|氘", r"过量"), ("variable:d_excess", r"氘盈余|氘过量|d-excess|dexcess", None),
    ("variable:d13c_toc", r"δ13c|d13c|碳同位素|13c", r"二氧化碳|甲烷|co2|ch4"), ("variable:radiocarbon_age", r"14c年龄|碳十四年龄|放射性碳年龄|测年", r"校正"),
    ("variable:hg_total", r"总汞|全汞", r"甲基"),
]
CN_RX = [(tag, re.compile(rx, re.I), (re.compile(ex, re.I) if ex else None)) for tag, rx, ex in CN_RULES]
HAS_CJK = re.compile(r"[\u3400-\u9fff]")


def cn_rule(name, col, unit, usrc):
    """Role / variable of a column with Chinese words in its header, or None."""
    t = unicodedata.normalize("NFKC", name or "")
    if not HAS_CJK.search(t):
        return None
    t = t.replace("（", "(").replace("）", ")")
    for tag, rx, ex in CN_RX:
        if rx.search(t) and not (ex and ex.search(t)):
            out = {"role": "variable" if tag.startswith("variable:") else tag, "variable": tag.split(":", 1)[1] if tag.startswith("variable:") else None, "unit": unit, "unit_src": usrc,
                   "evidence": [f"Chinese header '{name}' matches the {tag} word list"], "by": "rule:cn", "confidence": "medium"}
            if out["variable"] in PSEUDO:
                out.update({"pending": "basis", "basis": None, "basis_evidence": None})
                if not unit_fits("water_content_volumetric", unit):
                    return None
            elif out["variable"] and not unit_fits(out["variable"], unit):
                out.update({"role": "extra", "variable": None, "confidence": "none", "evidence": [f"Chinese header '{name}' looks like {tag.split(':', 1)[1]} but the unit {unit!r} does not fit"]})
            return out
    return None


def rule_column(col, ctx):
    """Decide the role (and variable) of one column from its name, EML definition and unit. Returns
    {role, variable, unit, unit_src, evidence, by, confidence, pending (optional)}. role 'extra' means: no decision (verbatim extra)."""
    name, label, df = col.get("name") or "", " ".join(col.get("labels") or []), col.get("definition") or ""
    base, unit_h = split_header_unit(name)
    col = dict(col)
    if unit_h and not col.get("unit_hdr"):
        col["unit_hdr"] = unit_h
    unit, usrc = resolve_unit(col)
    nt = norm_text(name)                                       # the header decides (unit text included); the definition only confirms
    dt = norm_text(df, label)
    out = {"role": "extra", "variable": None, "unit": unit, "unit_src": usrc, "evidence": [], "by": "rule", "confidence": "none"}
    scale = (col.get("scale") or "").lower()

    def done(role, ev, conf="high", variable=None, **kw):
        out.update({"role": role, "variable": variable, "evidence": [ev], "confidence": conf})
        out.update(kw)
        return out
    if not nt:
        return out
    cn = cn_rule(name, col, unit, usrc)
    if cn is not None:
        return cn
    # --- coordinates, elevation, dates --------------------------------------------------------------------------
    if RX["lat"].search(nt) and not re.search(r"flat|plate|lateral|latent", nt):
        return done("lat", f"name '{base}' is a latitude")
    if RX["lon"].search(nt) and not re.search(r"long term|longev|lng term|along|belong", nt):
        return done("lon", f"name '{base}' is a longitude")
    if RX["elev"].search(nt) and not re.search(r"elevated|elevation change|snow", nt):
        return done("elev", f"name '{base}' is an elevation")
    if RX["date"].search(nt) and not re.search(r"sent|report|receiv|analy|process|update|deploy|installed|download|reading|run date|\bams\b|14c|c14|radiocarbon|calib|cal ?yr|\bage\b", nt):
        return done("date", f"name '{base}' is a date")
    if RX["year"].search(nt) and scale not in ("nominal",):
        return done("year", f"name '{base}' is a year", conf="medium")
    # --- depths ------------------------------------------------------------------------------------------------------
    if re.search(NOT_SAMPLE_DEPTH, nt, re.I) and re.search(r"depth|dpth", nt):
        out["evidence"] = [f"'{base}' is a depth of something else (thaw, water, snow, borehole, root, mid-point...)"]
    else:
        if re.search(r"(^|\s)(unit|layer|horizon|interval|stratum|strata|zone) ?depth(\s|$)|(^|\s)depth of (the )?(unit|layer|horizon|interval)", nt) and not RX["depth_top"].search(nt) and not RX["depth_bottom"].search(nt):
            return done("interval_depth", f"name '{base}' is the depth range of a unit / layer / horizon", conf="medium")
        if RX["depth_top"].search(nt):
            return done("depth_top", f"name '{base}' is the upper depth")
        if RX["depth_bottom"].search(nt):
            return done("depth_bottom", f"name '{base}' is the lower depth")
        if RX["depth"].search(nt) and not re.search(r"diameter|width|length", nt):
            return done("depth", f"name '{base}' is a sample depth (point or range text)", conf="medium")
    # --- identifiers -----------------------------------------------------------------------------------------------
    if (RX["sample"].search(nt) or nt in ("container", "bag", "vial", "tube")) and not re.search(
            r"sample (type|size|mass|weight|volume|date|depth|temp)|sampled? by|mass|weight|volume|\bvol\b|diameter|length|temp|method|handling|descript|source|information|orientation|rationale|"
            r"count|number of|quality|comment|\bnotes?\b|storage|prep|treatment|status|origin", nt):
        return done("sample", f"name '{base}' is a sample identifier")
    if RX["feature"].search(nt) and not unit_h and not re.search(
            r"type|class|code ?name|description|desc|depth|date|dist|elev|temp|flux|slope|aspect|area|size|count|status|origin|weight|\bwt\b|length|pressure|mass|volume|\bvol\b|"
            r"diameter|thick|level|\btop\b|bottom|speed|direction|density|\bage\b|accuracy|rationale|photo|wind|scale|moisture|method|comment|\bnotes?\b|nearest|relative|"
            r"position|hdop|gps|uncertain|error|precision|number of|\bto\b|within|adjacent|distance|orientation|aspect", nt):
        return done("feature", f"name '{base}' is a core / borehole / plot / site identifier", conf="medium", rank=feature_rank(nt))
    # --- interval descriptions (layer tables) ---------------------------------------------------------------------
    if re.search(r"cryostrat\w+ ?unit|cryostrat\w+|permafrost layer|layer ?(code|name)|horizon ?(code|name|desig\w*)|soil horizon|^horizon$|^layer$", nt) and scale != "ratio":
        return done("interval_label", f"name '{base}' labels a layer / horizon / cryostratigraphic unit", conf="medium")
    if re.search(r"cryostructure|ice ?struct\w*|ice ?type|ice description", nt):
        return done("interval_cryostructure", f"name '{base}' describes cryostructure or ice", conf="medium")
    if re.search(r"(^|\s)(texture|text ?nrcs|text ?agg\w*|soil texture|grain size class|lithology|lithofacies)(\s|$)", nt):
        return done("interval_texture", f"name '{base}' is a texture / lithology description", conf="medium")
    if EXTRA_NAMES.search(nt) and not RX["sample"].search(nt):
        return done("extra", f"name '{base}' is a note, flag or administrative field", conf="medium")
    if (re.search(r"std\.? ?dev|stdev|(^|\s)std(\s|$)|\u03c3|\bsigma\b|standard dev|(^|\s)sd(\s|$)|(^|\s)se(\s|$)|std\.? ?err|standard error|uncertainty|(^|\s)error(\s|$)|±|precision|replicates?$", nt)
            or re.search(r"±|\+/-|\+-|plus[- ]?minus", name, re.I)) and not RX["sample"].search(nt):
        return done("extra", f"name '{base}' is a spread / uncertainty column: kept verbatim (never a second variable)", conf="medium", uncertainty_column=True)
    # --- variables: the header decides; when it does not, the head of the EML definition ('IC_pct' = 'Inorganic Carbon, %wt') ----------------------------------
    vocab = load_vocab()

    def try_variable(var, full, by, what):
        """The result dict when `var` (matched in the text `full`) may be used for this column, else None (a unit that does not fit leaves a note in out['evidence'])."""
        if var in ("d18o_water", "d2h_water", "d_excess"):
            ctxt = " ".join([ctx.get("title", ""), ctx.get("keywords", ""), ctx.get("entity", ""), dt])
            if NONWATER_CTX.search(ctxt) and not WATER_CTX.search(" ".join([ctx.get("entity", ""), dt])):
                out["evidence"] = [f"'{base}' looks like an isotope column but the package context is not water or ice"]
                return None
            if not WATER_CTX.search(ctxt):
                out["evidence"] = [f"'{base}' looks like a water isotope column but nothing in the context says water or ice"]
                return None
        if var == "ph_sediment" and re.search(r"water|river|stream|lake|pond|porewater|leachate", " ".join([ctx.get("entity", ""), dt]) + " " + ctx.get("title", ""), re.I) \
                and not re.search(r"soil|sediment|peat|core", ctx.get("title", "") + " " + ctx.get("entity", ""), re.I):
            var = "ph_water"
        if var in ("water_content_gravimetric", "ice_content_gravimetric"):
            if not unit_fits("water_content_volumetric", unit):
                out["evidence"] = [f"'{base}' unit {unit!r} is not a percent"]
                return None
            dhead = norm_text(df.strip()[:120], label)
            if dhead and re.search(r"\bvolumetric|by volume|per (unit )?volume|vol ?%|% ?vol", dhead) and not re.search(r"gravimetr|by (weight|mass)|wt ?%|% ?wt|dry (mass|weight)", dhead) \
                    and not re.search(r"grav|wt", nt) and unit_fits("water_content_volumetric", unit):
                v_ = "water_content_volumetric" if var == "water_content_gravimetric" else "ice_content_volumetric"
                r_ = done("variable", f"{what}: the EML definition / label says volumetric ({(df or label).strip()[:80]!r})", conf="medium", variable=v_, unit=unit,
                          unit_src=usrc, by=by)
                r_["definition_note"] = f"volumetric per the EML definition / label: {(df or label).strip()[:100]!r}"
                return r_
            basis = None
            both = norm_text(base, df, label)
            if re.search(r"dry (mass|weight|soil|basis|matter)|(of|per) dry|% dry|dry weight basis|dw\b", both):
                basis = "dry"
            elif re.search(r"wet (mass|weight|basis)|(of|per) wet|% wet|fresh weight", both):
                basis = "wet"
            return done("variable", f"{what} is a gravimetric water/ice content", conf="medium", variable=var, pending="basis", basis=basis, by=by,
                        basis_evidence=(f"the definition says {basis} basis: {df[:120]}" if basis else None))
        unit_l, usrc_l, note_l = unit, usrc, None
        if var == "f14c" and unit_class(unit) == "percent" and usrc in ("eml", "definition") and col.get("vmax") is not None and col["vmax"] <= 2.0:
            # the Jorgenson databases define 'Frac-Modern' as 'Fraction modern, %' (EML unit percent) but the cells hold fractions (1.0349, 0.0019)
            unit_l, usrc_l = "dimensionless", "data"
            note_l = f"EML says {col.get('unit_eml') or '%'} ({df[:40]!r}) but every value is <= {col['vmax']:g}: a fraction, not a percent"
        if not unit_fits(var, unit_l):
            out["evidence"] = [f"{what} looks like {var} but its unit {unit!r} does not fit ({vocab[var]['unit'] or 'free'})"]
            out["rejected_variable"] = var
            return None
        if var == "bulk_density_unspecified" and re.search(r"dry", full):
            var = "dry_bulk_density"
        elif var == "bulk_density_unspecified" and dt:
            # the EML definition (or label) states the basis the header leaves out ('Bulk density' defined as 'Dry bulk density ... weight of the dry soil')
            dhead = norm_text(df.strip()[:120], label)
            for v_, rx_ in (("dry_bulk_density", r"\bdry (bulk )?density|oven[- ]?dry|dry (soil )?(mass|weight)"),
                            ("wet_bulk_density", r"\b(wet|moist|field[- ]moist) (bulk )?density|wet (soil )?(mass|weight)"),
                            ("frozen_bulk_density", r"\bfrozen (bulk )?density|density of (the )?frozen")):
                if re.search(rx_, dhead) and unit_fits(v_, unit_l):
                    var = v_
                    note_l = f"basis from the EML definition / label: {(df or label).strip()[:100]!r}"
                    break
        elif var == "ice_content_unspecified" and dt:
            dhead = norm_text(df.strip()[:120], label)
            if re.search(r"\bvolum\w*|by volume|vol ?%", dhead) and not re.search(r"gravimetr|by (weight|mass)", dhead):
                var, note_l = "ice_content_volumetric", f"volumetric per the EML definition / label: {(df or label).strip()[:100]!r}"
        if note_l:
            r_ = done("variable", f"{what} matches {var} and the unit {unit_l!r} fits; {note_l}", conf="medium", variable=var, unit=unit_l, unit_src=usrc_l, by=by)
            r_["definition_note"] = note_l
            return r_
        conf = "high" if (by == "rule" and re.search(r"(^|\s)(" + re.escape(var.split("_")[0]) + r")", full)) else "medium"
        return done("variable", f"{what} matches {var} and the unit {unit_l!r} fits", conf=conf, variable=var, unit=unit_l, unit_src=usrc_l, by=by)

    head = norm_text(df.strip()[:90]) if df.strip() else ""
    for var, rx, ex in VAR_RX:
        if rx.search(nt) and not (ex and ex.search(nt)):
            if NOT_A_VARIABLE.search(nt):
                out["evidence"] = [f"'{base}' names {var} but is a difference between quantities: kept verbatim"]
                continue
            if head and DEF_VETO_ANY.search(head):
                out["evidence"] = [f"'{base}' looks like {var} but its EML definition says otherwise ({df.strip()[:70]!r}): kept verbatim"]
                continue
            if var in DEF_VETO and ((head and DEF_VETO_RX.search(head)) or DEF_VETO_RX.search(nt)):
                out["evidence"] = [f"'{base}' looks like {var} but its EML definition names another material ({df.strip()[:70]!r})"]
                continue
            r = try_variable(var, nt, "rule", f"name '{base}'")
            if r is not None:
                return r
    if head and not DEF_SKIP.search(head):
        for var, rx, ex in VAR_RX:
            if var in DEF_NEVER or not rx.search(head) or (ex and ex.search(head)) or DEF_EXCL.search(head) or NOT_A_VARIABLE.search(head) \
                    or (var in DEF_VETO and (DEF_VETO_RX.search(nt) or DEF_VETO_RX.search(head))):
                continue
            r = try_variable(var, head, "rule:definition", f"EML definition '{df.strip()[:60]}'")
            if r is not None:
                return r
    return out


DEF_VETO_ANY = re.compile(r"hydrolyz|amino acid|ratioed|contained within|\bplfa\b|lipid|1 ?sigma|\bsigma\b|uncertaint|standard deviation|\bstd\b|detection limit|\bflag\b", re.I)
NOT_A_VARIABLE = re.compile(r"differen\w*|\bbetween\b|\bminus\b|\bdiff\b", re.I)
DEF_VETO = {"delta14c_om", "d13c_toc", "f14c", "radiocarbon_age", "d15n_bulk", "d18o_water", "d2h_water", "calibrated_age"}
DEF_VETO_RX = re.compile(r"co2|ch4|respir|dissolved|\bdoc\b|\bdic\b|methane|lipid|plfa|alkane|\btdn\b|leachate|incubation|headspace|gas\b", re.I)
# a definition names the quantity of a column only when it is not about a derived / adjusted / layer value, a method, a flag, a spread or a container weight
DEF_EXCL = re.compile(r"\blayer\b|adjust|substitut|derived|decant|container|cntr|\+|ratio|stock|storage|per unit area|\bn alkane|dissolved|flux", re.I)
DEF_SKIP = re.compile(r"standard dev|std\b|uncertaint|error|precision|detection limit|replicate|method|\bflag|quality|comment|\bnote|date of|analys(is|ed) (date|method)|lab(oratory)? (request|id|number)", re.I)
# variables whose words occur in many descriptive contexts: only the header may decide them
DEF_NEVER = {"d18o_water", "d2h_water", "d_excess", "ph_sediment", "hg_total", "doc_concentration", "dic", "microbial_biomass", "lab_code", "sample_temperature", "salinity",
             "organic_matter_content", "bulk_density_unspecified", "total_carbon", "calibrated_age", "osl_age"}


# =====================================================================================================================
# merge of the three layers
# =====================================================================================================================
def load_overrides(path=None):
    p = Path(path or PSDB / "hpc" / "repos_colmap_overrides.json")
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def load_llm_cache(repo):
    """{(table key, column name): proposal} from colmap_<repo>_llm.jsonl, validated by validate_llm()."""
    p = OUT / f"colmap_{repo}_llm.jsonl"
    cache = {}
    if p.exists():
        for line in open(p, encoding="utf-8"):
            try:
                j = json.loads(line)
            except json.JSONDecodeError:
                continue
            cache[(j["table"], j["column"])] = j
    return cache


# What a proposal of the model must pass before the adapter uses it. The model only maps columns to variables (the authors' rule); the authors' second rule is that a
# wrong label is worse than an unmapped column (the cells of an unmapped column stay verbatim in occurrence.extra_as_given). Review of the first full run (2026-10-14: 445
# proposals accepted by the unit gate alone, about half of them wrong: nitrite as nitrate, extractable Fe as element concentration, bone collagen as TOC, wide-by-depth
# temperature columns, "percent carbon" as organic carbon ...) gave this gate: a proposal is used only when
#   1. its role is "variable" (every other role is decided by the rules),
#   2. the variable has an evidence rule below (a whitelist) and the header or the definition of the column matches it (header only for the variables in DEF_NEVER),
#   3. no veto applies (generic header, depth or statistic in the header, bound / derived / extracted / adjusted value, other material in the table, ion reported
#      as its element, isotope or age of another material),
#   4. the unit of the column (from the header or the EML, never from the model) fits the variable.
LLM_EVIDENCE = {
    "total_organic_carbon": r"organic carbon|\btoc\b|\bsoc\b|\bcorg\b|\bc org\b|\borg c\b|\boc\b",
    "total_carbon": r"total carbon|\btc\b",
    "total_inorganic_carbon": r"inorganic carbon|\btic\b",
    "total_nitrogen": r"total nitrogen|\btn\b|\bnitrogen\b",
    "organic_matter_content": r"organic matter|\bsom\b|\bom\b|organic material",
    "loss_on_ignition": r"loss on ignition|\bloi\b",
    "doc_concentration": r"dissolved organic carbon|\bdoc\b",
    "cn_ratio_atomic": r"molar|atomic",
    "toc_tn_ratio_mass": r"\bmass\b|weight|w w",
    "sand_fraction": r"\bsand\b", "silt_fraction": r"\bsilt\b", "clay_fraction": r"\bclay\b",
    "grain_size_class_fraction": r"(coarse|medium|fine)\s+(sand|silt|clay)|\bgrain size\b|\bparticle size\b",
    "dry_bulk_density": r"dry.{0,15}density|dry bulk|\bdbd\b",
    "wet_bulk_density": r"wet.{0,15}density|wet bulk|\bwbd\b",
    "bulk_density_unspecified": r"bulk density|\bbd\b",
    "frozen_bulk_density": r"frozen.{0,30}density|density.{0,30}frozen",
    "total_sulfur": r"total sulfur|total sulphur|\bts\b",
    "calcium_carbonate": r"calcium carbonate|caco3",
    "bulk_mineral_content": r"quartz|feldspar|plagioclase|calcite|dolomite|\bmica\b|illite|smectite|kaolinite|chlorite|pyrite|siderite|amphibole|pyroxene|gypsum|halite",
    "water_content_gravimetric": r"gravimetric|\bgmc\b|\bwt ?%|weight (percent|%)|mass (percent|%)",
    "water_content_volumetric": r"volumetric|\bvmc\b|\bvwc\b|\bvol ?%",
    "liquid_limit": r"liquid limit", "plastic_limit": r"plastic limit", "thaw_strain": r"thaw strain",
    "specific_gravity": r"specific gravity", "grain_density": r"grain density|particle density", "porosity": r"\bporosity\b",
    "salinity": r"\bsalinity\b",
    "porewater_conductivity": r"pore ?water|interstitial",
    "sample_temperature": r"\btemperature\b|\btemp\b",
    "excess_ice_content": r"excess ice", "visible_ice_content": r"visible ice",
    "radiocarbon_age": r"radiocarbon|\b14c\b|\bc14\b|uncalibrated|conventional age",
    "calibrated_age": r"\bcalib\w*|calendar|\bcal ?(age|yr|bp)\b|\bmedprob\b",
    "f14c": r"fraction modern|\bf14c\b|\bfmodern\b|\bf modern\b|modern fraction",
    "dated_material": r"dated material|material dated|material type|dated.{0,20}material|material.{0,20}dated|dating material",
    "hg_total": r"total mercury|\bthg\b|\bhg\b|mercury", "methylmercury": r"methyl ?mercury|\bmehg\b",
    "electrical_conductivity_water": r"conductivity|conductance|\bec\b",
    "na": r"sodium|\bna\b", "k": r"potassium|\bk\b", "ca": r"calcium|\bca\b", "mg": r"magnesium|\bmg\b", "cl": r"chloride|\bcl\b",
    "so4": r"sulfate|sulphate|\bso4\b", "hco3": r"bicarbonate|\bhco3\b", "no3": r"nitrate|\bno3\b", "nh4": r"ammon|\bnh4\b", "po4": r"phosphate|\bpo4\b",
    "br": r"bromide|\bbr\b", "si_dissolved": r"dissolved silic|\bdsi\b", "dic": r"dissolved inorganic carbon|\bdic\b",
    "element_concentration": r".", "trace_metal_concentration": r".",             # decided by the element named in the header (see llm_veto)
}
LLM_EV = {v: re.compile(rx) for v, rx in LLM_EVIDENCE.items()}
LLM_GENERIC_HEADER = re.compile(r"^(value|values|result|results|data|val|measurement|measure|measured|var\d*|x|y|z|v|n|amount|conc|concentration|mean|average|count|number|age|"
                                r"percent|percentage|pct|perc|per cent|comp|sample|samples)(\s+\d+)?$")
LLM_STAT_WORDS = re.compile(r"\b(mean|average|avg|annual|daily|monthly|seasonal|std|stdev|sd|cv|variance|min|minimum|max|maximum|sum)\b")
LLM_BOUND_WORDS = re.compile(r"\b(lower|upper|bound|bounds|range|interval)\b|\u00b1|\+/-|\bplus minus\b")
LLM_DEPTH_IN_HEADER = re.compile(r"\d+(?:\.\d+)?\s?(?:cm|mm|m)\b")
LLM_EXCL = re.compile(r"\blayer\b|adjust|substitut|derived|decant|container|cntr|per unit area|\bstock\b|storage|n alkane|flux|kg ?m-?2|per m2|extract|leachat|exchangeable|"
                      r"crystalline|pyrophosph|oxalate|citrate|dithionit|sequential|without|excluding|\bcorrected\b|\bcorrection\b|estimated|modeled|modelled|predicted|interpolat|"
                      r"normali[sz]ed|saturated paste|\bpaste\b")
LLM_CTX_BULK = re.compile(r"plfa|incubation|\bbones?\b|collagen|tusk|tooth|\bleaf\b|\bleaves\b|foliage|\bbiomass\b|\blitter\b|lipid|respiration")
LLM_CTX_AGE = re.compile(r"age ?models?|age depth|chronolog|\bbacon\b|\bclam\b|oxcal")
LLM_ION_AS_ELEMENT = re.compile(r"(?:milligrams?|micrograms?|mg|ug|mmol|umol|mol)\s+(?:of\s+)?(?:n|s|p|c)\b|\bas (?:n|s|p|c)\b|\b(?:no3|nh4|no2)[ -]n\b|\bpo4[ -]p\b|\bso4[ -]s\b")
LLM_ION_COMPOSITE = re.compile(r"\+|\bplus\b|\band\b|nitrite|\bno2\b")
LLM_NOT_TN = re.compile(r"organic nitrogen|\bnorg\b|dissolved|nitrate|nitrite|ammon|isotop|15n|\bratio\b|\btdn\b|\bton\b")
LLM_UNIT_PHRASE = re.compile(r"\b(?:mg|ug|ng|g|kg|mmol|umol|mol)\s*(?:/|per\s+)\s*(?:l|kg|g|ml|cm3|m3|dm3)\b", re.I)
ELEMENT_SYMBOLS = set(s_.lower() for s_ in ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Ru Rh Pd Ag Cd In Sn Sb "
                                            "Te I Xe Cs Ba La Ce Pr Nd Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Th U").split())
ELEMENT_NAMES = {"silicon": "si", "aluminium": "al", "aluminum": "al", "iron": "fe", "calcium": "ca", "magnesium": "mg", "sodium": "na", "potassium": "k", "titanium": "ti",
                 "manganese": "mn", "phosphorus": "p", "sulfur": "s", "sulphur": "s", "zinc": "zn", "copper": "cu", "lead": "pb", "nickel": "ni", "chromium": "cr",
                 "cobalt": "co", "arsenic": "as", "cadmium": "cd", "barium": "ba", "strontium": "sr", "zirconium": "zr", "rubidium": "rb", "vanadium": "v",
                 "molybdenum": "mo", "antimony": "sb", "selenium": "se", "uranium": "u", "thorium": "th", "boron": "b", "lithium": "li", "yttrium": "y",
                 "gallium": "ga", "tin": "sn", "silver": "ag", "thallium": "tl", "beryllium": "be"}
CONTAM_METALS = {"as", "cd", "cr", "cu", "ni", "pb", "zn", "co", "mo", "sb", "se", "tl", "sn", "ag", "v"}      # Hg has its own variable (hg_total)


def element_of(head):
    """The chemical element a header names and nothing else ('Si', 'Total Fe', 'Silicon'), or None ('Fe_ox', 'exchangeable Fe' name a fraction, not the element)."""
    h = head.split(" | ")[0].strip()
    h = re.sub(r"^(total|tot|t)\s+", "", h)
    h = re.sub(r"\s+(total|tot|concentration|conc|content)$", "", h).strip()
    if h in ELEMENT_NAMES:
        return ELEMENT_NAMES[h]
    return h if h in ELEMENT_SYMBOLS else None


def llm_veto(var, col, vocab):
    """Why a model's proposal `var` for this column must not be used (text), or None."""
    name = col.get("name") or col.get("column") or ""
    base = split_header_unit(name)[0]
    head, df = norm_text(base), norm_text(LLM_UNIT_PHRASE.sub(" ", (col.get("definition") or "")[:160]))
    both, ctx = head + " | " + df, norm_text(col.get("table_text") or "")
    rx = LLM_EV.get(var)
    if rx is None:
        return f"no text-evidence rule for {var}: the rules decide this variable, a model proposal is not used"
    if LLM_GENERIC_HEADER.match(head.split(" | ")[0]):
        return "the header is generic: the quantity is named only outside the column (file name, table title)"
    if NOT_A_VARIABLE.search(both) or DEF_VETO_ANY.search(both):
        return "the header or the definition names a difference, a spread, a flag or a compound class"
    if LLM_DEPTH_IN_HEADER.search(name):
        return "a depth is part of the header (wide-by-depth columns cannot be placed at their depth)"
    if LLM_STAT_WORDS.search(head):
        return "a statistic (mean, annual, minimum ...) of other values"
    if LLM_BOUND_WORDS.search(head) or LLM_BOUND_WORDS.search(df[:60]):
        return "a bound or range of another quantity"
    if LLM_EXCL.search(both):
        return "a derived, adjusted, extracted, per-layer or per-area value, a stock or a flux"
    if var != "dated_material" and LLM_CTX_BULK.search(ctx):
        return "the table is about another material (plant, bone, lipid, incubation ...), not the bulk sample"
    if var in ("radiocarbon_age", "calibrated_age") and LLM_CTX_AGE.search(ctx + " | " + both):
        return "an age-model output, not the age of a dated sample"
    if var in ("element_concentration", "trace_metal_concentration"):
        el = element_of(head)
        if el is None:
            return "the header does not name one element alone (a fraction, a compound or a derived quantity)"
        if (var == "trace_metal_concentration") != (el in CONTAM_METALS):
            return f"the element {el} belongs to {'trace_metal_concentration' if el in CONTAM_METALS else 'element_concentration'} in the vocabulary"
    else:
        text = head if var in DEF_NEVER else both
        if not rx.search(text):
            return f"nothing in the {'header' if var in DEF_NEVER else 'header or definition'} says it is {var}"
    if var == "porewater_conductivity" and not re.search(r"conductiv|conductance|\bec\b", both):
        return "no conductivity in the header or the definition"
    if var == "electrical_conductivity_water" and not re.search(r"water|lake|river|stream|ground ?water", both):
        return "the header or the definition does not say it is the conductivity of a water"
    if var == "total_nitrogen" and LLM_NOT_TN.search(both):
        return "organic, dissolved or extracted nitrogen, or an isotope or ratio: not total nitrogen"
    if var in ("no3", "nh4", "so4", "cl", "br", "po4", "hco3", "na", "k", "ca", "mg", "si_dissolved") and LLM_ION_AS_ELEMENT.search(both):
        return "reported as its element (as N, as S ...): a different mass basis from the ion"
    if var in ("no3", "nh4", "so4", "po4") and LLM_ION_COMPOSITE.search(both):
        return "a sum or another nitrogen species in the same column"
    if var == "ca" and re.search(r"carbonate|caco3|calcite", both):
        return "calcium carbonate, not dissolved calcium"
    if var == "cn_ratio_atomic" and not re.search(r"\bc n\b|\bc to n\b|carbon.{0,12}nitrogen|\bcn\b|\bc:n\b", both):
        return "not a C/N ratio"
    if var in DEF_VETO and (DEF_VETO_RX.search(both)):
        return "an isotope or age of another material (CO2, DOC, lipids, a gas ...)"
    return None


def validate_llm_why(prop, col, unit, vocab=None):
    """(spec, None) when the proposal may be used, else (None, (code, text)). The unit is NOT taken from the model: it is the column's unit (header or EML)."""
    vocab = vocab or load_vocab()
    role, var = (prop.get("role") or "").strip(), (prop.get("variable") or None)
    if role not in ROLES:
        return None, ("role_unknown", f"role {role!r} is not one of the roles")
    if role == "extra":
        return None, ("extra", "the model says: not a variable")
    if role != "variable":
        return None, ("role_not_used", f"role {role!r} proposed: the model maps variables only, the rules decide every other role")
    if var in ("water_content_gravimetric_dry", "water_content_gravimetric_wet"):
        var = "water_content_gravimetric"                                   # the model never chooses a mass basis: the evidence ladder does
    if var != "water_content_gravimetric" and var not in vocab:
        return None, ("not_in_vocabulary", f"{var!r} is not in slot_variable.csv")
    if not unit_fits("water_content_volumetric" if var == "water_content_gravimetric" else var, unit):
        return None, ("unit_gate", f"unit {unit!r} does not fit {var}")
    why = llm_veto(var, col, vocab)
    if why:
        return None, ("vetoed", why)
    spec = {"role": "variable", "variable": var, "unit": unit, "evidence": [f"LLM: {prop.get('reason', '')[:80]}"], "by": "llm", "confidence": "low"}
    if var == "water_content_gravimetric":
        spec.update({"pending": "basis", "basis": None, "evidence": [f"LLM: {prop.get('reason', '')[:80]} (mass basis left to the evidence ladder)"]})
    return spec, None


def validate_llm(prop, col, unit, vocab=None):
    """The spec the adapter may use for a model proposal, or None (see validate_llm_why)."""
    return validate_llm_why(prop, col, unit, vocab)[0]


def resolve_columns(table_key, cols, ctx, overrides, llm_cache):
    """cols: list of dicts (name, labels, definition, unit_eml, unit_hdr, unit_sub, scale, examples...). Returns {index: spec}.
    overrides[table_key]['columns'][name] (a spec dict) wins; then the rules; then a validated LLM proposal for undecided columns."""
    ov = (overrides.get(table_key) or {}).get("columns", {})
    out = {}
    for c in cols:
        spec = None
        if c["name"] in ov:
            spec = dict(ov[c["name"]])
            spec.setdefault("by", "override")
            spec.setdefault("evidence", ["set by a person in hpc/repos_colmap_overrides.json"])
            unit, usrc = resolve_unit({**c, "unit_hdr": c.get("unit_hdr") or split_header_unit(c["name"])[1]})
            spec.setdefault("unit", unit)
            spec.setdefault("unit_src", usrc)
        else:
            spec = rule_column(c, ctx)
            if spec["role"] == "extra" and spec["confidence"] in ("none",):
                prop = llm_cache.get((table_key, c["name"]))
                if prop:
                    unit, usrc = resolve_unit({**c, "unit_hdr": c.get("unit_hdr") or split_header_unit(c["name"])[1]})
                    v = validate_llm(prop, {**c, "table_text": " ".join(str(x or "") for x in (table_key, ctx.get("title"), ctx.get("keywords"), ctx.get("entity")))}, unit)
                    if v:
                        v["unit_src"] = usrc
                        spec = v
                    else:
                        spec["llm_rejected"] = {k: prop.get(k) for k in ("role", "variable", "reason")}
        spec["index"] = c["index"]
        out[c["index"]] = spec
    return out


def selftest():
    cases = [
        ("GMC, %", "Gravimetric moisture content, % water", "percent", ("variable", "water_content_gravimetric")),
        ("VMC, %", "Volumetric moisture content, % volume", "percent", ("variable", "water_content_volumetric")),
        ("EIC, %", "Excess-ice content, % volume", "percent", ("variable", "excess_ice_content")),
        ("Excess ice, g.", "excess ice mass in grams", "gram", ("extra", None)),
        ("Ice content (%)", "", None, ("variable", "ice_content_unspecified")),
        ("Ice volume, cm3", "", None, ("extra", None)),
        ("Dry Density, g/cm3", "Dry density of sample soil", "gramsPerCubicCentimeter", ("variable", "dry_bulk_density")),
        ("Coordinates - Latitude", "Latitude of measurement", "degree", ("lat", None)),
        ("LatWGS84", "", None, ("lat", None)),
        ("DepthTop_cm", "", None, ("depth_top", None)),
        ("DepthBot-cm", "", None, ("depth_bottom", None)),
        ("Sample depth, cm", "Sample depth in centimeters", None, ("depth", None)),
        ("Thaw depth (ALT), cm", "Active layer thickness", "centimeter", ("extra", None)),
        ("%N", "", None, ("variable", "total_nitrogen")),
        ("%C", "", None, ("variable", "total_carbon")),
        ("d13C", "", "permil", ("variable", "d13c_toc")),
        ("SOCC 0-30 cm (kg C m-2)", "", None, ("extra", None)),
        ("Core ID", "", None, ("feature", None)),
        ("SampleIDChem", "", None, ("sample", None)),
        ("Borehole", "Name of borehole", None, ("feature", None)),
        ("Notes", "", None, ("extra", None)),
        ("d18O", "d18O of ice wedge melt water", "permil", ("variable", "d18o_water")),
        ("Dry Bulk Density (g cm-3)", "", None, ("variable", "dry_bulk_density")),
        ("Density", "", "gramsPerCubicCentimeter", ("extra", None)),
        ("Bulk density", "", "gramsPerCubicCentimeter", ("variable", "bulk_density_unspecified")),
        ("Container", "", None, ("sample", None)),
        ("Container Mass, g", "", None, ("extra", None)),
        ("Salinity (PSU)", "", None, ("extra", None)),
        ("Pore water salinity, ppt", "", None, ("variable", "salinity")),
        ("Unit Depth, cm", "Depth of borehole, in centimeters", None, ("interval_depth", None)),
        ("钻孔编号", "", None, ("feature", None)), ("经度", "", None, ("lon", None)), ("纬度(°)", "", None, ("lat", None)),
        ("采样深度(cm)", "", None, ("depth", None)), ("有机碳(%)", "", None, ("variable", "total_organic_carbon")),
        ("容重(g/cm3)", "", None, ("variable", "bulk_density_unspecified")), ("干容重(g/cm3)", "", None, ("variable", "dry_bulk_density")),
        ("体积含水量(%)", "", None, ("variable", "water_content_volumetric")), ("含水量(%)", "", None, ("variable", "water_content_gravimetric")),
        ("含冰量(%)", "", None, ("variable", "ice_content_unspecified")), ("备注", "", None, ("extra", None)), ("样品编号", "", None, ("sample", None)),
        ("采样日期", "", None, ("date", None)), ("活动层厚度(cm)", "", None, ("extra", None)),
        ("Water Content (g)", "", "gram", ("extra", None)),
        ("Moist_volpct", "Moisture (water) content, volumetric, %", "percent", ("variable", "water_content_volumetric")),
        ("Moist_wtpct", "Moisture (water) content, gravimetric< %", "percent", ("variable", "water_content_gravimetric")),
        ("MoistCrsFrag_volpct", "Moisture (water) content, volumetric, %, after adjustment for removed coarse fragments", "percent", ("extra", None)),
        ("MoistDecant_wtpct", "Moisture (water) content, gravimetric< %, after decanting excess water after thawing", "percent", ("extra", None)),
        ("MoistLyr_volpct", "Moisture (%vol) for layer, Derived from qry-soil-strat-Phys-chem after sample substitution", "percent", ("extra", None)),
        ("Ice_volpct", "Ice volume % = moisture-%vol X 1.09", "percent", ("variable", "ice_content_volumetric")),
        ("IceVisPct", "Percent visible ice, estimated", "percent", ("variable", "visible_ice_content")),
        ("ExcessIcePct", "", None, ("variable", "excess_ice_content")),
        ("DensDry_gcm3", "Dry or Bulk Density, gm/cm3", "gramPerCentimeterCubed", ("variable", "dry_bulk_density")),
        ("DensDryCrsFrg_gcm3", "Dry or Bulk Density, gm/cm3 after adjustment if coarse fraction removed", "gramPerCentimeterCubed", ("extra", None)),
        ("DensLyr_gcc", "Density for layer (g/cc), Derived from qry_soil-strat-Phys-chem after sample substitution", "gramPerCubicCentimeter", ("extra", None)),
        ("IC_pct", "Inorganic Carbon, %wt, calculated from CaCO3-equiv%, Step 1 CaCO3 X 0.12 to get the CO3-C", "percent", ("variable", "total_inorganic_carbon")),
        ("TotalS_pct", "Total Sulfur, %", "percent", ("variable", "total_sulfur")),
        ("OC_TC_RatioPct", "Ratio of OC/TC, percent", "percent", ("extra", None)),
        ("CNratio", "C to N ratio, %", "percent", ("extra", None)),
        ("SandPct", "", None, ("variable", "sand_fraction")),
        ("GravPct", "", None, ("variable", "gravel_fraction")),
        ("TextGrav_Pct", "Percent wt of gravel >2 mm fraction", "percent", ("variable", "gravel_fraction")),
        ("FragPct", "Fragment percent volume occupied by fragments > 2 mm", "percent", ("extra", None)),
        ("Age", "14C radiocarbon age", "nominalYear", ("variable", "radiocarbon_age")),
        ("EC_uScm", "electrical conductivity (uS/cm) by saturated paste", "microSiemensPerCentimeter", ("extra", None)),
        ("WtDry_g", "Weight of dry soil after subtracting container wt, gm", "gram", ("extra", None)),
        ("OCStore_lyr_kgm2", "OC-stock (kg/m2) calculated for layer, see calculation query", "kilogramPerMeterSquared", ("extra", None)),
        ("core_level_top_cm", "", None, ("depth_top", None)),
        ("core_level_bottom_cm", "", None, ("depth_bottom", None)),
        ("SNOW CORE WEIGHT (G), GRAMS", "", None, ("extra", None)),
        ("Weight of core+ [g]", "", None, ("extra", None)),
        ("Total Core Length cm", "", None, ("extra", None)),
        ("StationPressure_mbar", "", None, ("extra", None)),
        ("Uncalibrated age", "", None, ("extra", None)),
        ("Cal ±       (cal yr BP)", "", None, ("extra", None)),
        ("14C ±     (yr)", "", None, ("extra", None)),
        ("Organic matter pool", "", None, ("extra", None)),
        ("d15N-TDN (permil)", "", None, ("extra", None)),
        ("Median age (cal yr BP)", "", None, ("variable", "calibrated_age")),
        ("Cal Age (yr BP)", "", None, ("variable", "calibrated_age")),
        ("init_D14C", "Delta 14C of respired CO2 at the start of the incubation", "perMille", ("extra", None)),
        ("Site_name_unofficial", "", None, ("feature", None)),
        ("d18O-NO3- (permil)", "", "permil", ("extra", None)),
        ("d18O-NO3- std (permil)", "", "permil", ("extra", None)),
        ("pH at pond bottom", "", "dimensionless", ("extra", None)),
        ("Rock_depth [cm]", "", None, ("extra", None)),
        ("2023 Lake Depth (m)", "", None, ("extra", None)),
        ("Depth Units", "", None, ("extra", None)),
        ("AA:C%", "total mass of carbon contained within total hydrolyzable amino acids (THAA) ratioed against total sediment carbon", "percent", ("extra", None)),
        ("d13C 1s*, permil VPDB", "1 sigma uncertainty for carbon stable isotope ratio of distinct RPO fractions", "permil", ("extra", None)),
        ("Location accuracy", "", None, ("extra", None)),
        ("Plot photo number", "", None, ("extra", None)),
        ("Exposure to wind", "", None, ("extra", None)),
        ("Nearest plot or transect location", "", None, ("extra", None)),
        ("Sample Method", "", None, ("extra", None)),
        ("Sample Orientation", "", None, ("extra", None)),
        ("AMS date", "", None, ("extra", None)),
        ("LBC - ppm CaCO3/pH", "", None, ("extra", None)),
        ("Mineral layer Gravimetric soil moisture", "", "percent", ("variable", "water_content_gravimetric")),
        ("Age, CH4 (years)", "Radiocarbon age, in years before present (BP)", "nominalYear", ("extra", None)),
        ("Difference between Porosity and Volumetric Moisture Content", "", "percent", ("extra", None)),
        ("bulk_density_g_cm-3", "", None, ("variable", "bulk_density_unspecified")),
        ("dry_bulk_density_g_cm3", "", None, ("variable", "dry_bulk_density")),
    ]
    bad = 0
    for name, df, unit, (role, var) in cases:
        r = rule_column({"name": name, "definition": df, "unit_eml": unit, "index": 0}, {"title": "ground ice water", "keywords": "ice wedge water", "entity": "ice wedge water isotopes"})
        got = (r["role"], r["variable"])
        if got != (role, var):
            bad += 1
            print("MISMATCH", name, "->", got, "expected", (role, var), r["evidence"])
    soil = {"title": "Alaska permafrost soils", "keywords": "soil permafrost", "entity": "soil chemistry"}
    r = rule_column({"name": "pH", "definition": "pH by saturated paste", "unit_eml": "dimensionless", "index": 0}, soil)
    assert (r["role"], r["variable"]) == ("variable", "ph_sediment"), r
    assert unit_class("g/cm3") == "density" and unit_class("‰") == "permil" and unit_class("% wt") == "percent" and unit_class("mg/L") == "conc_vol"
    assert split_header_unit("bulk_density_g_cm-3") == ("bulk_density", "g/cm3") and split_header_unit("TOC_g_kg") == ("TOC", "g/kg")
    assert split_header_unit("NO3_umol_L") == ("NO3", "umol/L") and split_header_unit("d13C_per_mil") == ("d13C", "permil") and split_header_unit("DOC_mg_per_L") == ("DOC", "mg/L")
    assert split_header_unit("DepthTop_cm") == ("DepthTop", "cm") and split_header_unit("EC_uScm") == ("EC", "uS/cm") and split_header_unit("Site_ID") == ("Site_ID", None)
    assert split_header_unit("GMC, %") == ("GMC", "%") and split_header_unit("Dry Bulk Density (g cm-3)")[1] == "g cm-3" and split_header_unit("%N") == ("N", "%")
    assert not unit_fits("total_organic_carbon", "kg C m-2") and unit_fits("total_organic_carbon", "%") and unit_fits("soc_density", "g/cm3")
    v = load_vocab()
    gate = [  # (variable proposed, header, definition, unit, expected: accepted?, table text)
        ("element_concentration", "Value", "Result value for a given sample", "mg/kg", False, ""),
        ("total_organic_carbon", "AA:C%", "total mass of carbon contained within total hydrolyzable amino acids (THAA) ratioed against total sediment carbon", "%", False, ""),
        ("delta14c_om", "PLFA_delta14C_permille", "Radiocarbon content of the phospholipid fatty acids in parts per thousand", "permil", False, ""),
        ("calibrated_age", "Lower Cal. Range", "Lower bound of age range", "yr", False, ""),
        ("calibrated_age", "Calib-Age_MedProb", "Median probability of calibrated age", "yr", True, "Data_Tables_Alaska_Permafrost_Soils.xlsx"),
        ("calibrated_age", "Med Age (yr)", "median calibrated age in years", "yr", False, "AgeModels.csv"),
        ("radiocarbon_age", "Uncalibrated age", "Conventional, uncalibrated age in years", "yr", True, "c14_dates_basal_peat.csv"),
        ("radiocarbon_age", "Age, CO2 (years)", "Radiocarbon age, in years before present (BP)", "yr", False, ""),
        ("total_organic_carbon", "perC", "percent Carbon of soil", "%", False, ""),
        ("total_organic_carbon", "TOC_pct", "Total organic carbon content of the sample", "%", True, ""),
        ("total_organic_carbon", "C", "The amount of carbon (in percent) in the samples before incubation.", "%", False, "PLFA_CO2_comparison_shrub.csv"),
        ("total_carbon", "Percent_C", "Percent of carbon measured", "%", False, ""),
        ("water_content_volumetric", "MoistCrsFrag_volpct", "Moisture (water) content, volumetric, %, after adjustment for removed coarse fragments", "%", False, ""),
        ("water_content_volumetric", "Volumetric soil moisture", "Volumetric soil moisture percentage.", "%", True, ""),
        ("water_content_gravimetric_dry", "GMC without EI", "gravimetric moisture content without excess ice as a percent", "%", False, ""),
        ("cn_ratio_atomic", "CNratio", "C to N ratio, %", "%", False, ""),
        ("cn_ratio_atomic", "OC:N - molar ratio", "Molar ratio of organic carbon to nitrogen", "dimensionless", True, ""),
        ("amplicon_other_marker", "Otu01", "number of OTU1 sequences in each sample", "number", False, ""),
        ("d15n_bulk", "d15N-NO3- (permil)", "The isotopic composition (d15N) of nitrate in permil.", "permil", False, ""),
        ("d13c_toc", "13C/12C (0/00)", "13C/12C carbon isotope ratio", "permil", False, "West_North_Slope_Alaska_Bones.csv"),
        ("total_nitrogen", "perN", "percent Nitrogen of soil", "%", True, ""),
        ("total_nitrogen", "Norg (% wt)", "Total organic nitrogen concentrations as measured in the soil section.", "%", False, ""),
        ("total_nitrogen", "Pct_Nitrogen", "Percent organic nitrogen in soil sample", "%", False, ""),
        ("no3", "Nitrite concentration (umol/L)", "Nitrite concentration in umol per liter.", "umol/L", False, ""),
        ("no3", "Nitrate + Nitrite concentration (umol/L)", "Nitrate + Nitrite concentration in umol per liter.", "umol/L", False, ""),
        ("no3", "Nitrate concentration (umol/L)", "Nitrate concentration in umol per liter", "umol/L", True, ""),
        ("no3", "NO3_mg_L", "Porewater nitrate concentration in milligrams N per liter.", "mg/L", False, ""),
        ("nh4", "TN_mg_L", "Nitrogen content in water extractions from soil", "mg/L", False, ""),
        ("so4", "SO4 (mM)", "Sulfate concentrations in downcore sections (milliMolar).", "mM", True, ""),
        ("so4", "SO4_mg_L", "Porewater sulfate concentration in milligrams S per liter.", "mg/L", False, ""),
        ("cl", "Cl_mg_L", "Porewater chloride concentration.", "mg/L", True, ""),
        ("element_concentration", "Fe_ox", "Iron oxide measured", "mg/g", False, ""),
        ("element_concentration", "exchangeable_Fe_mg_g", "Exchangeable Fe (mg/g) sampled via sequential extraction on soil", "mg/g", False, ""),
        ("element_concentration", "Si, g/kg", "Silicon concentration in soil (g/kg)", "g/kg", True, ""),
        ("trace_metal_concentration", "Si, g/kg", "Silicon concentration in soil (g/kg)", "g/kg", False, ""),
        ("trace_metal_concentration", "Zn_ug_g", "Zinc concentration", "ug/g", True, ""),
        ("sample_temperature", "Temp_20cm", "Soil temperature at 20cm below the surface", "degC", False, ""),
        ("sample_temperature", "MEAN ANNUAL TEMPERATTURE", "Mean annual surface and soil temperatures were recorded using iButtons", "degC", False, ""),
        ("sample_temperature", "Temp", "Temperature of the core at sampling", "degC", True, ""),
        ("porewater_conductivity", "EC_uScm", "field EC measurement in saturated paste, microS/cm", "uS/cm", False, ""),
        ("porewater_conductivity", "Teshekpuk EC, uS/cm", "Electrical conductivity", "uS/cm", False, ""),
        ("electrical_conductivity_water", "conductivity_uS_cm", "Conductivity of water sample", "uS/cm", True, ""),
        ("grain_size_class_fraction", "Coarse Silt (%)", "percent coarse silt (%) analyzed using laser diffraction", "%", True, ""),
        ("grain_size_class_fraction", "Percent", "Percentage of sample at a grain size", "%", False, ""),
        ("bulk_mineral_content", "comp_sample1", "Mineral percentage from phase in sample 1 from site and depth", "%", False, ""),
        ("dated_material", "Dated material", "The type of material dated", None, True, ""),
        ("frozen_bulk_density", "Total density of frozen soil, g/cm3", "Total density, measured in g/cm3, ratio of the weight of a frozen sample", "g/cm3", True, ""),
        ("f14c_toc", "Fmodern", "The fraction of modern carbon is defined as the deviation of the 14-C/12C", "dimensionless", False, ""),
        ("total_organic_carbon", "perC_unitless", "percent organic carbon of soil", None, False, ""),
    ]
    for var, hdr, df, unit, want, tt in gate:
        spec, why = validate_llm_why({"role": "variable", "variable": var, "reason": "test"}, {"name": hdr, "definition": df, "table_text": tt}, unit, v)
        if bool(spec) != want:
            bad += 1
            print("MISMATCH llm gate", var, hdr, "->", spec and spec["variable"], why, "expected accepted =", want)
    spec, why = validate_llm_why({"role": "depth", "variable": None}, {"name": "ThawDep-cm", "definition": "Thaw depth"}, "cm", v)
    if spec is not None or why[0] != "role_not_used":
        bad += 1
        print("MISMATCH llm gate: a non-variable role must never be used", spec, why)
    print("selftest:", "ok" if not bad else f"{bad} mismatches")
    return bad


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        sys.exit(1 if selftest() else 0)
    print(__doc__)
