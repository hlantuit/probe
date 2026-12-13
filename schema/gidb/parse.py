"""Parse verbatim values into (number, range, censoring) without losing the original.

Rules (each one is exercised by the example records):
  '-31.2'      -> value_num=-31.2, censoring='none'
  '<0.10'      -> value_num=None, censoring='lt', detection_limit=0.10
  '>54.5'      -> censoring='gt'
  '20-30'      -> value_low=20, value_high=30, censoring='range'
  '~5', 'ca. 5'-> value_num=5, censoring='approx'
  '50,00'      -> 50.0 only when comma_decimal=True (IRYP v2 style)
  anything else-> value_text (categorical), value_num None
"""
import re

# also ".5", "-.5", "5." and scientific notation ("1.2E-05"): before 2026-10-13 these fell through to value_text
# and were silently lost as numbers (627 Yukon values printed without a leading zero)
_NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_RANGE = re.compile(rf"^({_NUM})\s*(?:-|–|—|to)\s*({_NUM})$")
_CENS = re.compile(rf"^(<=|>=|<|>|≤|≥)\s*({_NUM})$")
_APPROX = re.compile(rf"^(?:~|ca\.?\s*|c\.\s*|≈)\s*({_NUM})$")
_PLAIN = re.compile(rf"^{_NUM}$")

_CENS_MAP = {"<": "lt", "<=": "le", "≤": "le", ">": "gt", ">=": "ge", "≥": "ge"}

# typographic minus signs (U+2212 minus, U+2010/2011 hyphens, U+2012 figure dash) are read as '-'; an en or em dash only
# when it opens the number. Before 2026-10-16 such values fell through to value_text (716 literature values, mostly delta values)
_MINUS = str.maketrans({"−": "-", "‐": "-", "‑": "-", "‒": "-", "﹣": "-", "－": "-"})
_LEAD_DASH = re.compile(r"^[–—]\s?(?=[\d.])")
# '25200 ± 420', '25200 +/- 420', '-26.5±0.2': value and its uncertainty
_PM = re.compile(rf"^({_NUM})\s*(?:±|\+/-|\+-)\s*({_NUM})$")


def clean_number_text(s):
    """the string with typographic minus signs replaced (used before matching)"""
    s = str(s).strip().translate(_MINUS)
    return _LEAD_DASH.sub("-", s)


def parse_value(raw, comma_decimal=False):
    """Return dict with value_as_given, value_num, value_low, value_high,
    value_text, censoring, detection_limit. Never raises on odd input."""
    out = {"value_as_given": raw, "value_num": None, "value_low": None,
           "value_high": None, "value_text": None, "censoring": "none",
           "detection_limit": None}
    if raw is None:
        return out
    s = str(raw).strip()
    out["value_as_given"] = s
    t = clean_number_text(s)
    t = t.replace(",", ".") if comma_decimal else t
    if _PLAIN.match(t):
        out["value_num"] = float(t)
        return out
    m = _PM.match(t)
    if m:
        out["value_num"], out["uncertainty"] = float(m.group(1)), float(m.group(2))
        return out
    m = _CENS.match(t)
    if m:
        out["censoring"] = _CENS_MAP[m.group(1)]
        out["detection_limit"] = float(m.group(2))
        return out
    m = _RANGE.match(t)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        # '-5-3' style is ambiguous; only accept ranges with lo <= hi
        if lo <= hi:
            out["censoring"] = "range"
            out["value_low"], out["value_high"] = lo, hi
            return out
    m = _APPROX.match(t)
    if m:
        out["censoring"] = "approx"
        out["value_num"] = float(m.group(1))
        return out
    out["value_text"] = s
    return out


def decimals_of(coord_string):
    """Number of decimals in a coordinate string as given ('69.60' -> 2)."""
    s = str(coord_string).strip()
    if "." not in s:
        return 0
    return len(s.split(".")[1])


def precision_uncertainty_m(lat_string, lon_string, lat):
    """Half-width (m) of the rounding cell implied by the decimals given.
    A coordinate given to d decimals is known to +-0.5*10^-d degrees.
    Returned as the radius of that cell (conservative, larger axis)."""
    import math
    dlat = 0.5 * 10 ** (-decimals_of(lat_string))
    dlon = 0.5 * 10 ** (-decimals_of(lon_string))
    m_lat = dlat * 111_320.0
    m_lon = dlon * 111_320.0 * math.cos(math.radians(lat))
    return round(math.hypot(m_lat, m_lon), 1)


def haversine_m(lat1, lon1, lat2, lon2):
    import math
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _is_minute_value(x):
    """True if a decimal-degree value with >=3 decimals is an exact whole-minute
    conversion (e.g. 68.616667 = 68 deg 37 min), which means minute precision."""
    frac = abs(float(x)) % 1 * 60
    return abs(frac - round(frac)) < 0.002


def dms_minute_cell_m(lat_string, lon_string, lat):
    """If both coordinates look like converted whole minutes, return the half-cell
    radius (m) of a 1-arcminute grid; else None."""
    import math
    if decimals_of(lat_string) < 3 or decimals_of(lon_string) < 3:
        return None
    if not (_is_minute_value(lat_string) and _is_minute_value(lon_string)):
        return None
    d = 0.5 / 60.0
    return round(math.hypot(d * 111_320.0, d * 111_320.0 * math.cos(math.radians(lat))), 1)
