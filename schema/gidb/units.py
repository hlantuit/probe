"""Unit normalisation: unit_as_given -> canonical unit of the variable.

Only conversions that are exact (or a pure re-labelling) are applied. A
conversion that needs an assumption (e.g. g/cm3 of water -> volume %, which
assumes a density) is NOT applied here; it belongs in a derived measurement
with is_derived=1 and the assumption written in `derivation`.

Two steps (audit fixes 2026-10-16):
1. `normalise(unit)`: the unit string alone (the aliases below), as before.
2. `normalise_for(unit, canonical, variable)`: when the variable's canonical unit is known, a unit converts into it
   whenever both belong to the same dimension (ages, delta values, mass fractions, concentrations in water, densities,
   lengths, conductivities, dimensionless). Molar concentrations of water ions convert with the ion's molar mass,
   which is exact. A few conventions are applied and written into the normalisation note: a bare per-mil unit (or none)
   on a water d18O/dD is VSMOW, on d13C VPDB; pMC / 100 = F14C; ppm of a water ion = mg/L.

Round 4 (2026-10-24): the side of an asymmetric age error ('ka +', 'ka -') is
dropped before the age table is read; a '±' error takes the unit of the value it belongs to also when that value has no
unit (F14C, BIT, C/N: dimensionless) or, for an age error, when it is the other age of the same row; cm**3/cm**3 and
m**3/m**3 are volume fractions (x100 to percent); a mass ratio on a per-SOC variable converts when the column names soil
organic carbon as the reference mass; a censored value keeps its normalised bound also when the adapter set unit_norm.

Round 5 (2026-10-27): calendar ages in years AD/CE become yr BP as 1950 - x (an
error printed beside them stays a duration); practical salinity (PSU) is taken as g/kg; pCi/g and dpm/g convert to Bq/kg; kPa is
relabelled; sulfate given as S (the column name says 'Sulfur in sulfate') converts to SO4 with the molar masses; silicate whose
basis (as Si or as Si(OH)4) is not stated is not normalised; when an uncertainty sits on the row and the factor is not 1, the
normalisation note gives the uncertainty in the canonical unit (the uncertainty column stays in unit_as_given).

Canonical units are named by codes intended for vocab:unit.
"""
import re

# unit string as found in sources -> (canonical unit code, factor)
# value_norm = value * factor
_ALIASES = {
    # stable isotopes (SMOW/VSMOW are the same scale for reporting purposes; PANGAEA writes 'SMOW')
    "‰ SMOW": ("permil_VSMOW", 1.0), "‰ VSMOW": ("permil_VSMOW", 1.0),
    "permil SMOW": ("permil_VSMOW", 1.0), "‰ vs. VSMOW": ("permil_VSMOW", 1.0),
    "‰ PDB": ("permil_VPDB", 1.0), "‰ VPDB": ("permil_VPDB", 1.0),
    "‰": ("permil", 1.0),
    # electrical conductivity
    "µS/cm": ("uS_per_cm", 1.0), "uS/cm": ("uS_per_cm", 1.0),
    "mS/m": ("uS_per_cm", 10.0), "mS/cm": ("uS_per_cm", 1000.0),
    # concentrations in water
    "mg/l": ("mg_per_L", 1.0), "mg/L": ("mg_per_L", 1.0),
    "µg/l": ("ug_per_L", 1.0), "µg/L": ("ug_per_L", 1.0), "ug/l": ("ug_per_L", 1.0),
    # concentrations in solids
    "µg/kg": ("ng_per_g", 1.0), "ng/g": ("ng_per_g", 1.0),
    "µg/g": ("ug_per_g", 1.0), "ng/g C": ("ng_per_g_C", 1.0),
    "mg/g": ("mg_per_g", 1.0),
    # fractions
    "%": ("percent", 1.0), "wt%": ("percent", 1.0), "% dry weight": ("percent", 1.0),
    "%vol": ("percent", 1.0),
    "ppt": ("g_per_kg", 1.0),     # parts per thousand by weight (GSC OF6041 porewater salinity)
    # density
    "g/cm**3": ("g_per_cm3", 1.0), "g/cm3": ("g_per_cm3", 1.0), "kg/m3": ("g_per_cm3", 0.001),
    "kgm-3": ("g_per_cm3", 0.001),
    # magnetic susceptibility
    "10**-6 SI": ("1e-6_SI", 1.0),
    # lengths / sizes
    "µm": ("um", 1.0), "um": ("um", 1.0), "mm": ("um", 1000.0),
    "m": ("m", 1.0), "cm": ("m", 0.01),
    # counts, dimensionless
    "#": ("count", 1.0), "": ("dimensionless", 1.0), None: ("dimensionless", 1.0),
    # ages
    "yr BP": ("yr_BP", 1.0), "ka": ("yr_BP", 1000.0), "cal yr BP": ("cal_yr_BP", 1.0),
    # other
    "°C": ("degC", 1.0), "pH": ("pH", 1.0),
    "#/cm**3": ("count_per_cm3", 1.0), "grains/cm3": ("count_per_cm3", 1.0),
    "mg/g SOC": ("mg_per_g_SOC", 1.0), "day": ("day", 1.0),
    # mass susceptibility (no canonical unit in the vocabulary yet: relabelled only)
    "10**-6 m**3/kg": ("1e-6_m3_per_kg", 1.0), "10**-8 m**3/kg": ("1e-8_m3_per_kg", 1.0),
    "10**-9 m**3/kg": ("1e-9_m3_per_kg", 1.0), "10−8 m3/kg": ("1e-8_m3_per_kg", 1.0),
    "mol/mol": ("dimensionless", 1.0), "molar": ("dimensionless", 1.0),
    # relabelled only (no canonical unit in the vocabulary yet; round 2, R2-19/R2-60)
    "nmol g−1": ("nmol_per_g", 1.0), "nmol g-1": ("nmol_per_g", 1.0), "nmol/g": ("nmol_per_g", 1.0),
    "µmol/kg": ("umol_per_kg", 1.0), "umol/kg": ("umol_per_kg", 1.0), "Bq/kg": ("Bq_per_kg", 1.0), "Bq kg-1": ("Bq_per_kg", 1.0),
    "ppmv": ("ppmv", 1.0),
    # round 5: radioactivity per mass (Cs-137 'pCi/gm', unsupported 210Pb 'dpm/g'; R5 batch 17) and stress (810041 'kPa')
    "pCi/gm": ("Bq_per_kg", 37.0), "pCi/g": ("Bq_per_kg", 37.0), "dpm/g": ("Bq_per_kg", 1000.0 / 60.0),
    "kPa": ("kPa", 1.0),
    # round 5, literature: Jongejans 2017 p23 mass susceptibility as printed after _clean (hyphen minus); BzPM 0725 'µSm/cm' is a
    # misprint of µS/cm (conductivities 20-900 in ground-ice meltwater)
    "10-8 m3 kg-1": ("1e-8_m3_per_kg", 1.0), "10-8 m3/kg": ("1e-8_m3_per_kg", 1.0), "10-8 m**3/kg": ("1e-8_m3_per_kg", 1.0),
    "µSm/cm": ("uS_per_cm", 1.0), "uSm/cm": ("uS_per_cm", 1.0),
}

# ---------------------------------------------------------------- dimensions (step 2)
# canonical unit code -> (dimension, factor to the dimension's base unit)
_CANON_DIM = {
    "yr_BP": ("age", 1.0), "cal_yr_BP": ("age", 1.0), "yr": ("age", 1.0),
    "permil": ("delta", 1.0), "permil_VSMOW": ("delta", 1.0), "permil_VPDB": ("delta", 1.0),
    "percent": ("massfrac", 1e-2), "g_per_kg": ("massfrac", 1e-3), "mg_per_g": ("massfrac", 1e-3),
    "ug_per_g": ("massfrac", 1e-6), "ng_per_g": ("massfrac", 1e-9),
    "mg_per_L": ("masscon", 1.0), "ug_per_L": ("masscon", 1e-3),
    "g_per_cm3": ("density", 1.0),
    "um": ("length", 1e-6), "m": ("length", 1.0),
    "uS_per_cm": ("ec", 1.0),
    "pH": ("dimless", 1.0), "dimensionless": ("dimless", 1.0), "count": ("dimless", 1.0),
}


def _clean(u):
    if u is None:
        return None
    s = str(u).strip()
    s = s.replace("−", "-").replace("‐", "-").replace("‑", "-").replace("µ", "µ").replace("μ", "µ")
    s = re.sub(r"\s+", " ", s)
    # PDF text-layer artefacts (round 2, R2-89): '(cid:181)' is the micro sign, and a per-mil sign before a scale name can come out as 'h'
    s = s.replace("(cid:181)", "µ").replace("�", "µ") if "(cid:181)" in s or s.startswith("�") else s
    s = re.sub(r"^h ?(VPDB|VSMOW|SMOW|PDB|V-PDB|V-SMOW)$", lambda m: "‰ " + m.group(1), s, flags=re.I)
    return s


# unit string (cleaned, lower case) -> (dimension, factor to base, note or "")
_AGE = {u: 1.0 for u in ("yr", "yrs", "year", "years", "a", "yr bp", "yrs bp", "yr. bp", "yrs. bp", "yrbp", "a bp", "bp",
                         "yr cal bp", "yrs cal bp", "cal yr", "cal yrs", "a cal bp", "cal. yrs bp", "yr cal. bp",
                         "14c yr bp", "14c yrs bp", "14c a bp", "14c yr", "cal yr bp", "cal yrs bp", "cal bp", "cal a bp",
                         "cal. yr bp", "cal. bp", "calyr bp", "years bp", "лет назад", "л. н.", "лет", "л.н.",
                         "yrs b.p.", "yr b.p.", "yrs b p", "yr b p", "years b.p.", "a b.p.")}   # 'yrs B.P.' (R3, PANGAEA Comm column)
_AGE.update({u: 1000.0 for u in ("ka", "ka bp", "kyr", "kyr bp", "ky", "ka cal bp", "cal ka bp", "kyr cal bp", "cal kyr bp",
                                 "14c ka bp", "ka 14c", "тыс. лет", "тыс. лет назад")})
_AGE.update({"ma": 1e6})
# calendar years AD/CE (873563 'Age [a AD/CE]', R5 batch 27): yr BP = 1950 - x, not a factor (handled in normalise_for / apply)
_AD = {"a ad/ce", "a ad", "a ce", "yr ad", "yrs ad", "ad", "ce", "ad/ce", "yr ce", "years ad", "cal ad", "cal yr ad", "a.d."}
# practical salinity (PSS-78, 'PSU'): dimensionless, numerically about g/kg; the vocabulary's salinity is 'practical salinity or
# g/kg' (R5, batch 4)
_PSU = {"psu", "pss", "pss-78", "pss78", "practical salinity", "practical salinity scale", "practical salinity units"}
_DELTA = {"‰", "permil", "per mil", "per mille", "o/oo", "0/00", "%o", "‰ smow", "‰ vsmow", "‰ v-smow", "‰ pdb", "‰ vpdb",
          "‰ v-pdb", "permil smow", "permil vsmow", "permil vpdb", "permil pdb", "‰ vs. vsmow", "‰ vs vsmow", "‰ vs. vpdb",
          "‰ air", "‰ at-air", "‰ atm", "‰ (vsmow)", "‰ (vpdb)", "(‰)", "‰ smow)", "per mil vsmow", "per mil vpdb"}
_MASSFRAC = {"%": 1e-2, "wt%": 1e-2, "wt.%": 1e-2, "wt. %": 1e-2, "% wt": 1e-2, "% dry weight": 1e-2, "% dw": 1e-2,
             "mass %": 1e-2, "percent": 1e-2, "fraction": 1.0, "frac": 1.0, "g/g": 1.0, "g/kg": 1e-3, "mg/g": 1e-3,
             "‰ (mass)": 1e-3, "mg/kg": 1e-6, "ppm": 1e-6, "µg/g": 1e-6, "ug/g": 1e-6, "µg/kg": 1e-9, "ug/kg": 1e-9,
             "jug/kg": 1e-9, "ng/g": 1e-9, "ppb": 1e-9, "ng/kg": 1e-12, "pg/g": 1e-12,
             "mkg/g": 1e-6, "мкг/г": 1e-6, "mkg/kg": 1e-9, "мкг/кг": 1e-9}     # (verification round 7, 2026-10-29) 'mkg' = µg (transliterated 'мкг')
_MASSCON = {"mg/l": 1.0, "mg l-1": 1.0, "mg/dm3": 1.0, "g/l": 1000.0, "µg/l": 1e-3, "ug/l": 1e-3, "µg l-1": 1e-3,
            "ng/l": 1e-6, "мг/л": 1.0, "мг/дм3": 1.0,
            # (R7 2026-10-29, fixcheck_016/017, Semenov 2020 Table 4 'PO43- mkg/L'): 'mkg' is the Latin transliteration of the Russian
            # 'мкг' (microgram): mkg/L = µg/L
            "mkg/l": 1e-3, "mkg l-1": 1e-3, "mkg/dm3": 1e-3, "мкг/л": 1e-3, "мкг/дм3": 1e-3}
_DENSITY = {"g/cm3": 1.0, "g/cm**3": 1.0, "g cm-3": 1.0, "g/cc": 1.0, "g/cm³": 1.0, "g cm−3": 1.0, "kg/m3": 1e-3,
            "kg/m**3": 1e-3, "kgm-3": 1e-3, "kg m-3": 1e-3, "kg/m³": 1e-3, "t/m3": 1.0, "mg/m3": 1e-9,
            "mg/cm3": 1e-3, "103 kg m-3": 1.0, "10^3 kg/m^3": 1.0, "10**3 kg/m**3": 1.0}
_LENGTH = {"µm": 1e-6, "um": 1e-6, "mm": 1e-3, "cm": 1e-2, "m": 1.0}
_EC = {"µs/cm": 1.0, "us/cm": 1.0, "ms/m": 10.0, "ms/cm": 1000.0, "мксм/см": 1.0, "µs cm-1": 1.0, "s/m": 1e4,
       "µs.cm-1": 1.0, "us.cm-1": 1.0, "µs*cm-1": 1.0, "µs·cm-1": 1.0, "µs/cm-1": 1.0, "ms.cm-1": 1000.0}
_DIMLESS = {None, "", "dimensionless", "-", "unitless", "ratio", "mol/mol", "molar", "atomic", "g/g ratio", "#", "n", "number",
            "count", "ph", "ph units", "ph unit"}
# volume fractions (verification): to a percent canonical only
_VOLFRAC = {"cm**3/cm**3": 1.0, "cm3/cm3": 1.0, "cm³/cm³": 1.0, "m**3/m**3": 1.0, "m3/m3": 1.0, "m³/m³": 1.0,
            "cm3 cm-3": 1.0, "m3 m-3": 1.0}
# a column whose name gives soil organic carbon as the reference mass ('CO2-C per mass soil organic carbon', 'CO2-C/SOC')
_PER_SOC = re.compile(r"per (?:unit )?mass (?:of )?(?:soil )?organic carbon|/\s*soc\b|per g(?:ram)? (?:soc|organic carbon)", re.I)

# molar masses (g/mol) of the species a variable code stands for: mmol/l -> mg/L is exact
_MOLAR = {"ca": 40.078, "mg": 24.305, "na": 22.990, "k": 39.098, "cl": 35.453, "so4": 96.06, "no3": 62.004,
          "no2": 46.005, "hco3": 61.017, "co3": 60.008, "nh4": 18.038, "po4": 94.971, "br": 79.904, "f": 18.998,
          "si_dissolved": 28.086, "fe": 55.845, "mn": 54.938, "sr": 87.62, "doc_concentration": 12.011,
          "dic": 12.011, "dn": 14.007, "tdn": 14.007}
_CHARGE = {"ca": 2, "mg": 2, "na": 1, "k": 1, "cl": 1, "so4": 2, "no3": 1, "hco3": 1, "co3": 2, "nh4": 1, "po4": 3, "br": 1,
           "f": 1, "sr": 2, "fe": 2, "mn": 2}
_MOLAR_UNITS = {"mmol/l": 1.0, "mmol/l ": 1.0, "mm": 1.0, "mmol l-1": 1.0, "µmol/l": 1e-3, "umol/l": 1e-3, "µm": None,
                "µmol l-1": 1e-3, "nmol/l": 1e-6, "mol/l": 1000.0}
_EQ_UNITS = {"meq/l": 1.0, "mеq/l": 1.0, "µeq/l": 1e-3, "ueq/l": 1e-3, "мг-экв/л": 1.0}

# variables whose canonical mass unit must not be reached from a percent: a % there is a relative abundance
_NO_PERCENT = {"brgdgt_concentration", "n_alkane_concentration", "pollen_concentration", "diatom_concentration"}
_WATER_DELTA = {"d18o_water", "d2h_water", "d_excess", "d2h_n_alkane", "d2h_ch4", "d18o_ice", "dd_water", "d18o_porewater"}


def normalise(unit_as_given):
    """Return (unit_norm, factor, note) or (None, None, reason)."""
    key = unit_as_given.strip() if isinstance(unit_as_given, str) else unit_as_given
    if key in _ALIASES:
        u, f = _ALIASES[key]
        note = "identity" if f == 1.0 else f"x{f:g}"
        return u, f, note
    return None, None, f"unit not in normalisation table: {unit_as_given!r}"


def _standard_of(s):
    s = (s or "").lower()
    if "smow" in s:
        return "VSMOW"
    if "pdb" in s:
        return "VPDB"
    if "air" in s or "atm" in s:
        return "AIR"
    return None


def normalise_for(unit_as_given, canonical, variable=None, variable_as_given=None, spread=False):
    """(unit_norm, factor, note) converting unit_as_given into the variable's canonical unit, or (None, None, reason).
    Called only when the plain aliases do not already give the canonical unit. variable_as_given is read only by the
    per-SOC rule (the reference mass is in the column name, not in the unit)."""
    if not canonical:
        return None, None, "no canonical unit"
    raw = _clean(unit_as_given)
    s = raw.lower() if raw is not None else None
    if canonical == "mg_per_g_SOC" and s in _MASSFRAC and _PER_SOC.search(variable_as_given or ""):
        # audit R4 (pangaea_157), 2026-10-24: 'CO2-C/SOC aerob [mg/g]' (970422, 864820/1, 892947/9) is mg per g SOC
        f = _MASSFRAC[s] / 1e-3
        return canonical, f, (f"x{f:g} ({raw!r} -> {canonical}: the column names soil organic carbon as the reference mass)"
                              if abs(f - 1) > 1e-12 else f"identity ({raw!r} -> {canonical}: the column names soil organic "
                                                         "carbon as the reference mass)")
    cd = _CANON_DIM.get(canonical)
    if not cd:
        return None, None, f"canonical unit {canonical!r} has no dimension rule"
    dim, cf = cd
    if s:
        # OCR forms of per mil ("0 /oo SMOW", "%o", "0 t_oo SMOW", "( 0 /oo SMOW)") read as the per-mil sign
        s = re.sub(r"^\(?\s*(?:0|o)\s*(?:/|t_)\s*(?:oo|00)\s*", "‰ ", s).strip(" )")
        if dim == "delta":
            # (R7 2026-10-29, fixcheck_005, GSC 85-11 p78 '0 t...oo SMOW', p77 '0 !...oo SMOW', p120 '0 /..00 SMOW'): the slash of the
            # per-mil sign read as 't', '!' or '/' followed by dots; only on a delta variable
            s = re.sub(r"^\(?\s*(?:0|o)\s*[t!/|][_.…]{1,4}\s*(?:oo|00)\s*", "‰ ", s).strip(" )")
    var = (variable or "").lower()
    if dim == "age" and s and s not in _AGE:
        # audit R4 (pangaea_011/038/152), 2026-10-24: the side of an asymmetric error ('Age e + [ka +]', 'ka -'; 877882,
        # 879596 and 30 other Schirrmeister/Wetterich sets) is not part of the unit
        s = re.sub(r"\s*[+-]$", "", s)
        s = re.sub(r"\s+", " ", s.replace(".", " ").replace("(", " ").replace(")", " ")).strip()   # 'Cal yrs. BP', '(yr BP)'
    if dim == "age" and s in _AD:
        if var.endswith("_error") or spread:
            return canonical, 1.0, f"identity ({raw!r}: an error beside a calendar year AD is a duration in years)"
        return canonical, -1.0, f"1950 - x ({raw!r} calendar year AD/CE -> {canonical})"
    if dim == "age" and s in _AGE:
        f = _AGE[s] / cf
        return canonical, f, f"x{f:g} ({raw!r} -> {canonical})" if f != 1 else f"identity ({raw!r} -> {canonical})"
    if dim == "delta":
        if s in _DELTA or (s or "").startswith("‰") or s in (None, "", "dimensionless"):
            given, want = _standard_of(s), _standard_of(canonical)
            if given and want and given != want and not (given == "AIR" and want is None):
                return None, None, f"reference standard {given} differs from {canonical}"
            if s in (None, "", "dimensionless"):
                return canonical, 1.0, f"identity: no unit given, per mil on {canonical.replace('permil_', '') or 'the stated scale'} assumed (delta notation)"
            if given:
                return canonical, 1.0, f"identity ({raw!r})"
            scale = {"permil_VSMOW": "VSMOW", "permil_VPDB": "VPDB"}.get(canonical)
            return canonical, 1.0, (f"identity: bare per mil, {scale} assumed (the convention for {variable})" if scale else "identity")
        return None, None, f"unit {raw!r} is not a per-mil unit"
    if canonical == "g_per_kg" and s in _PSU:
        return canonical, 1.0, f"identity ({raw!r}: practical salinity taken as g/kg)"
    if dim == "massfrac" and s in _VOLFRAC and canonical == "percent":
        f = _VOLFRAC[s] / cf
        return canonical, f, f"x{f:g} ({raw!r} is a volume fraction -> {canonical})"
    if dim == "massfrac" and s in _MASSFRAC:
        if s in ("%", "wt%", "percent", "fraction", "frac") and var in _NO_PERCENT:
            return None, None, f"{raw!r} on {variable} is a relative abundance, not a mass fraction"
        f = _MASSFRAC[s] / cf
        return canonical, f, f"x{f:g} ({raw!r} -> {canonical})" if abs(f - 1) > 1e-12 else f"identity ({raw!r} -> {canonical})"
    if dim == "masscon":
        if var == "si_dissolved" and re.search(r"silicate|si\(oh\)4|sio2", variable_as_given or "", re.I):
            # 'Silicate [µg/l] (Si(OH)4)' (881465/71, R5): mass of Si or of Si(OH)4 not stated, a factor of 3.4 apart
            return None, None, "silicate: basis (as Si or as Si(OH)4) not stated, not normalised"
        if var == "so4" and re.search(r"sulfur in sulfate|so4-s|\bas s\b", variable_as_given or "", re.I) and s in _MASSCON:
            f = _MASSCON[s] * 96.06 / 32.06 / cf   # 937334 'S in SO4*2- [mg/l]' (R5, batch 4)
            return canonical, f, f"x{f:g}: {raw!r} of sulfate as S x 96.06/32.06 (molar masses of SO4 and S)"
        if s in _MASSCON:
            f = _MASSCON[s] / cf
            return canonical, f, f"x{f:g} ({raw!r} -> {canonical})" if f != 1 else f"identity ({raw!r} -> {canonical})"
        if s == "ppm" and var in _MOLAR:
            return canonical, 1.0 / cf, "identity: ppm of a dilute water taken as mg/L"
        if s in _MOLAR_UNITS and _MOLAR_UNITS[s] and var in _MOLAR:
            f = _MOLAR_UNITS[s] * _MOLAR[var] / cf
            return canonical, f, f"x{f:g}: {raw!r} x molar mass {_MOLAR[var]} g/mol" + (" (as C)" if var in ("doc_concentration", "dic") else "")
        if s in _EQ_UNITS and var in _MOLAR and var in _CHARGE:
            f = _EQ_UNITS[s] * _MOLAR[var] / _CHARGE[var] / cf
            return canonical, f, f"x{f:g}: {raw!r} x molar mass / charge"
        return None, None, f"unit {raw!r} is not a concentration in water"
    if dim == "density" and s in _DENSITY:
        f = _DENSITY[s] / cf
        return canonical, f, f"x{f:g} ({raw!r} -> {canonical})" if f != 1 else f"identity ({raw!r} -> {canonical})"
    if dim == "length" and s in _LENGTH:
        f = _LENGTH[s] / cf
        return canonical, f, f"x{f:g} ({raw!r} -> {canonical})"
    if dim == "ec" and s in _EC:
        f = _EC[s] / cf
        return canonical, f, f"x{f:g} ({raw!r} -> {canonical})" if f != 1 else f"identity ({raw!r} -> {canonical})"
    if dim == "dimless":
        if s in _DIMLESS:
            return canonical, 1.0, "identity" + ("" if s else ": no unit given (dimensionless quantity)")
        if s in ("pmc", "pmc ", "% modern", "pm c", "percent modern carbon", "% modern carbon") and var.startswith(("f14c", "fm")):
            return canonical, 0.01, "x0.01: pMC / 100 = F14C"
    return None, None, f"unit {raw!r} does not convert to {canonical}"


def _sibling(m, bundle_measurements):
    """the value an error belongs to ('±' columns carry no unit of their own): the <variable> of a <variable>_error, or the
    value of the same variable whose statistic is not a spread when the '±' row is a standard deviation or error.
    Audit R4 (2026-10-24): a value printed without a unit counts too (F14C, BIT, C/N: the caller accepts it only for a
    dimensionless variable), and an age error whose own age is not on the row takes the age of the same row (occurrence):
    804606 'Age e [±]' follows a 14C 'Age dated [ka]' and a calibrated 'Age dated [ka BP]', one of them filled per row."""
    var = m.get("variable_code", "")
    base = var.replace("_error", "")
    no_unit, row_age = None, None
    for o in bundle_measurements or ():
        if o is m or o.get("sample_id") != m.get("sample_id") or _is_pm(o.get("unit_as_given")):
            continue
        if o.get("variable_code") == base and (base != var or o.get("statistic") not in SPREAD_STATS):
            if o.get("unit_as_given"):
                return o
            no_unit = no_unit or o
        elif (base.endswith("_age") and o.get("unit_as_given") and (o.get("variable_code") or "").endswith("_age") and
              o.get("statistic") not in SPREAD_STATS and o.get("occurrence_id") and o.get("occurrence_id") == m.get("occurrence_id")):
            row_age = row_age or o
    return no_unit or row_age


SPREAD_STATS = {"sd", "se", "error", "uncertainty", "2sd", "1sd", "range_half", "range"}   # 'range': hpd half-width (R5); see _spread (R7)


def _is_pm(u):
    return isinstance(u, str) and u.strip() in ("±", "+/-", "+-", "�")


def apply(m, canonical=None, bundle_measurements=None):
    """Fill value_norm/value_low_norm/value_high_norm/unit_norm/normalisation on
    a measurement dict in place (only if unit_norm not already set). With `canonical` (the variable's canonical unit),
    a unit that the plain aliases do not bring to it is converted by dimension (normalise_for)."""
    given = m.get("unit_as_given")
    vag = m.get("variable_as_given")
    if not canonical and m.get("variable_code", "").endswith("_age_error"):
        canonical = "yr"           # the vocabulary gives age errors no unit; a duration in years (round 2, R2-45)
    canonical = calendar_scale(m, canonical)
    if m.get("unit_norm"):
        # an adapter that normalised already keeps its result, unless it stopped at a unit that is not the variable's
        # (e.g. the generic 'permil' of a bare per-mil sign on a VSMOW variable): then the dimension rules try again
        if not canonical or m["unit_norm"] == canonical:
            if m.get("detection_limit") is not None:
                _censored_bounds(m, _adapter_factor(m))
            _age_spread_unit(m)
            return m
        u2, f2, note2 = normalise_for(given, canonical, m.get("variable_code"), vag, _spread(m))
        if not u2:
            return m
        m["unit_norm"], m["normalisation"] = u2, f"{note2} (after the adapter's {m.get('normalisation') or m['unit_norm']!r})"
        _scale(m, f2)
        return m
    if _is_pm(given) and _spread(m):
        sib = _sibling(m, bundle_measurements)
        if sib is not None and (sib.get("unit_as_given") or _CANON_DIM.get(canonical or "", ("",))[0] == "dimless"):
            given = sib.get("unit_as_given") or None     # a sibling without a unit: only for a dimensionless variable (R4)
            vag = sib.get("variable_as_given") or vag      # the per-SOC rule reads the value's column name (864820 sd)
    u, f, note = normalise(given)
    basis = _BASIS.get(m.get("variable_code")) if canonical else None
    if canonical and (u != canonical or (basis and basis.search(vag or ""))):
        u2, f2, note2 = normalise_for(given, canonical, m.get("variable_code"), vag, _spread(m))
        if u2:
            u, f, note = u2, f2, note2
            if given != m.get("unit_as_given"):
                note += f" (unit of the value it belongs to: {given!r})"
        elif u is None or (basis and basis.search(vag or "")):
            u, note = None, (note2 if u else f"{note}; {note2}")    # silicate of unstated basis: no value_norm at all (R5)
    elif u is not None and given != m.get("unit_as_given"):
        note += f" (unit of the value it belongs to: {given!r})"          # also a sibling printed without a unit (R4)
    if u is None:
        m["normalisation"] = note
        return m
    m["unit_norm"] = u
    m["normalisation"] = note
    _scale(m, f)
    _age_spread_unit(m)
    return m


def _age_spread_unit(m):
    """(R6 2026-10-29, group P item 3) the spread of an age (sd, se, error) is a duration in years, not a date on the BP scale:
    unit_norm yr instead of the yr_BP / cal_yr_BP it takes from the age beside it (loader.load_bundle accepts it).
    (R7 2026-10-29, fixcheck_020) only a true uncertainty (_spread): a calibrated range printed as its two bounds (Mahony 2015 1-sigma
    '29,775 | 30,800' cal yr BP) is a pair of dates and keeps the age's own scale"""
    if _spread(m) and (m.get("variable_code") or "").endswith("_age") and m.get("unit_norm") in ("yr_BP", "cal_yr_BP"):
        m["normalisation"] = f"{m.get('normalisation') or ''} (a spread of an age: a duration in yr)".strip()
        m["unit_norm"] = "yr"


# a column name that changes the basis of a water concentration (R5): sulfate given as S, silicate of unstated basis
_BASIS = {"so4": re.compile(r"sulfur in sulfate|so4-s|\bas s\b", re.I), "si_dissolved": re.compile(r"silicate|si\(oh\)4|sio2", re.I)}


def _spread(m):
    """A true uncertainty: an *_error variable, or a statistic sd, se, error, uncertainty, 1sd, 2sd, range_half; 'range' only as a
    half-width. (R7 2026-10-29, fixcheck_020) The loaders use 'range' two ways: the PANGAEA adapter (err_stat) for the half-width of a
    highest-posterior-density range (873563 'Age e [±]', one number, a duration), the literature loader for a range printed as its
    two bounds (value_low / value_high, or one open bound with censoring: calibrated 1-sigma / 2-sigma ranges, dates on the age's
    scale). A range with bounds is no spread."""
    if (m.get("variable_code") or "").endswith("_error"):
        return True
    st = m.get("statistic")
    if st == "range":
        return not _range_bounds(m)
    return st in SPREAD_STATS


def _range_bounds(m):
    """the measurement is a range printed as its bounds (both, or one open bound), not one number"""
    return (m.get("value_low") is not None or m.get("value_high") is not None
            or (m.get("value_num") is None and m.get("censoring") in ("range", "gt", "ge", "lt", "le")))


def is_spread(m):
    """public form of _spread for loader.load_bundle (verification round 7, 2026-10-29)"""
    return _spread(m)


# (R7 2026-10-29, fixcheck_021/022, Mahony 2015 Appendices C/D 'Age (cal yr BP)', 'Age of organics / waters (cal yrs BP)'): an age of no
# stated method (age_unspecified, canonical yr_BP: interpolated, modelled or computed ages) printed in calibrated or calendar years BP stays
# on the calendar scale (cal_yr_BP); before, the dimension rule relabelled the adapter's cal_yr_BP as the 14C scale yr_BP (412 Mahony
# values, 165 Alaska A2X921M1C 'Age (cal yr BP)'). Only the unit as printed decides; a unit without 'cal' keeps yr_BP
_CAL_SCALE_VARS = {"age_unspecified"}
_CAL_UNIT = re.compile(r"(?<![a-z])cal(?:ib\w*|endar|\.)?(?=$|[\s.,)\]]|bp|yr|ka|kyr|a(?![a-z]))", re.I)


def calendar_scale(m, canonical):
    """the unit an age is normalised to: cal_yr_BP instead of the variable's canonical yr_BP for an age_unspecified printed in cal yr BP"""
    if canonical == "yr_BP" and m.get("variable_code") in _CAL_SCALE_VARS and _CAL_UNIT.search(str(m.get("unit_as_given") or "")):
        return "cal_yr_BP"
    return canonical


def _scale(m, f):
    """value_norm and its bounds from the factor; f = -1 is the AD/CE -> BP transform 1950 - x (the bounds swap). An uncertainty
    on the row stays in unit_as_given; with a factor other than 1 the note gives it in the canonical unit (R5: pMC +-0.51 = F14C
    +-0.0051)"""
    if f == -1.0:
        lo, hi = m.get("value_low"), m.get("value_high")
        if m.get("value_num") is not None:
            m["value_norm"] = 1950.0 - m["value_num"]
        m["value_low_norm"] = 1950.0 - hi if hi is not None else None
        m["value_high_norm"] = 1950.0 - lo if lo is not None else None
        dl, cens = m.get("detection_limit"), m.get("censoring")
        if dl is not None and cens in ("lt", "le") and m.get("value_low_norm") is None:
            m["value_low_norm"] = 1950.0 - dl          # before x AD = older than 1950 - x BP
        elif dl is not None and cens in ("gt", "ge") and m.get("value_high_norm") is None:
            m["value_high_norm"] = 1950.0 - dl
        return
    for a, b in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
        if m.get(a) is not None:
            m[b] = m[a] * f
    if m.get("uncertainty") is not None and f is not None and abs(f - 1) > 1e-12:
        m["normalisation"] = (m.get("normalisation") or "") + (f"; uncertainty {m['uncertainty'] * f:g} {m.get('unit_norm')} "
                                                                "(the uncertainty column stays in unit_as_given)")
    _censored_bounds(m, f)


def _censored_bounds(m, f):
    """censored values: the bound is kept normalised (value_norm stays empty, a censored value is not a point)"""
    dl, cens = m.get("detection_limit"), m.get("censoring")
    if f is None or dl is None:
        return
    if cens in ("lt", "le") and m.get("value_high_norm") is None:
        m["value_high_norm"] = dl * f
    elif cens in ("gt", "ge") and m.get("value_low_norm") is None:
        m["value_low_norm"] = dl * f


def _adapter_factor(m):
    """factor of a normalisation the adapter made itself (unit_norm set before apply), for the censored bound. Audit R4
    (literature_545/556/617/640), 2026-10-24: '>49,000', '>43,360' (thousands comma, read by the extractor) kept no bound."""
    given, un = m.get("unit_as_given"), m.get("unit_norm")
    if m.get("value_num") not in (None, 0) and m.get("value_norm") is not None:
        return m["value_norm"] / m["value_num"]
    u, f, _ = normalise(given)
    if u == un:
        return f
    u2, f2, _ = normalise_for(given, un, m.get("variable_code"), m.get("variable_as_given"))
    if u2:
        return f2
    return 1.0 if (m.get("normalisation") or "").startswith("identity") else None
