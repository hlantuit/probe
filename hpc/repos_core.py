"""Shared infrastructure of hpc/repos_adapter.py (bundles, loader, identity matching, record builders, unit relabelling).
The same conventions as hpc/compilations_adapter.py, hpc/canada_adapter.py and hpc/soils_adapter.py; nothing here is specific to a
repository. Needs $PSDB and $DATA; imports gidb (schema/gidb, read in place, never edited).

  Bundle / Runner    bundles of record rows; Runner.load drops rows whose primary key exists (so a second run adds nothing), validates
                     with gidb.validator, loads with gidb.loader, counts and keeps the rejected ones
  Matcher            candidate matches of a new sampling feature against the features already in the database (shared id, or
                     coordinates + horizon depths + a value fingerprint); incremental, so features loaded earlier in the run count
  add_* helpers      site + sampling feature, depth positions, measurements (verbatim value, unit relabelled only when exact),
                     occurrences (everything the source said, as given), alternate identifiers, external records
"""
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, validator  # noqa: E402

TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = "rule:repos_adapter"
PLAIN = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
MAX_MATCH_UNC_M = 10000.0               # pairs with a combined location uncertainty above this are not examined (spatial candidates)
DEPTH_TOL_CM = 1.0                      # horizon boundaries agree when both top and bottom are within this many cm
SPOT_N = 20                             # values per repository re-read from the source file after loading
nfc = lambda s: unicodedata.normalize("NFC", s or "")


# =====================================================================================================================
# small helpers
# =====================================================================================================================
def jdump(d):
    return json.dumps(d, ensure_ascii=False, default=str)


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(s)).strip("_") or "x"


def norm_id(s):
    """Letters and digits only, upper case: ids compared across sources."""
    return re.sub(r"[^A-Z0-9]", "", nfc(str(s)).upper().replace("Å", "A"))


def digest(path, algo="md5"):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def rel_path(p):
    for base in (PSDB, DATA):
        try:
            return Path(p).relative_to(base).as_posix()
        except ValueError:
            continue
    return Path(p).as_posix()


def fnum(s):
    try:
        return float(str(s).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def existing_ids(con, table, pk, candidates):
    out = set()
    for i in range(0, len(candidates), 500):
        chunk = candidates[i:i + 500]
        out.update(r[0] for r in con.execute(f"SELECT {pk} FROM {table} WHERE {pk} IN ({','.join('?' * len(chunk))})", chunk))
    return out


# =====================================================================================================================
# coordinates and dates
# =====================================================================================================================
def implied_radius_m(lat_s, lon_s, lat):
    """Radius implied by the coordinate strings: decimals given, or one arc-minute when both are converted whole minutes."""
    return max(parse.precision_uncertainty_m(lat_s, lon_s, lat) or 0, parse.dms_minute_cell_m(lat_s, lon_s, lat) or 0)


def accuracy_class(unc):
    return "rounded_coordinates" if unc > 100 else "precise_method_unstated"


def half_cell_radius_m(lat, dlat_deg, dlon_deg):
    return math.hypot(0.5 * dlat_deg * 111320.0, 0.5 * dlon_deg * 111320.0 * math.cos(math.radians(lat)))


_HEMI = {"N": 1, "E": 1, "S": -1, "W": -1}


def parse_coord(s, axis):
    """Decimal degrees from a coordinate text. Returns (value, last_digit_in_degrees) or (None, None).
    Forms: '-143.60769', '68.35 N', '156.61 W', "69 44.468", "N 69° 44.468'", "69°44'28.1\"N", '69-44-28'. axis 'lat' | 'lon' sets the range."""
    t = (s or "").strip()
    if not t:
        return None, None
    t = t.replace("º", "°").replace("′", "'").replace("″", '"').replace("’", "'").replace("`", "'")
    sign = 1
    m = re.match(r"^([NSEWnsew])\s*(.*)$", t)
    if m:
        sign, t = _HEMI[m.group(1).upper()], m.group(2)
    else:
        m = re.match(r"^(.*?)\s*([NSEWnsew])$", t)
        if m:
            sign, t = _HEMI[m.group(2).upper()], m.group(1)
    if PLAIN.match(t.replace(",", ".")):
        t = t.replace(",", ".")
        v = float(t)
        dec = len(t.split(".")[1]) if "." in t else 0
        v = v * sign if sign == -1 and v > 0 else v
        lim = 90 if axis == "lat" else 180
        return (v, 10.0 ** -dec) if abs(v) <= lim else (None, None)
    m = re.match(r"^(-?\d+)\s*[°\s-]\s*(\d+(?:\.\d+)?)\s*(?:['m]|\s)?\s*(?:(\d+(?:\.\d+)?)\s*(?:\"|s)?)?$", t)
    if m:
        d, mi, sec = int(m.group(1)), float(m.group(2)), m.group(3)
        neg = m.group(1).startswith("-")
        v = abs(d) + mi / 60.0 + (float(sec) / 3600.0 if sec else 0.0)
        v = -v if neg else v * sign
        if sec:
            last = (10.0 ** -(len(sec.split(".")[1]) if "." in sec else 0)) / 3600.0
        else:
            last = (10.0 ** -(len(m.group(2).split(".")[1]) if "." in m.group(2) else 0)) / 60.0
        lim = 90 if axis == "lat" else 180
        return (v, last) if abs(v) <= lim else (None, None)
    return None, None


def location_from_coords(lat_s, lon_s):
    """(lat, lon, uncertainty_m, accuracy_class, basis, crs_text) from two coordinate strings, or None. Radius = half cell of the last
    digit given (decimals, minutes or seconds), at least 10 m; basis inferred_from_decimal_precision."""
    la, pa = parse_coord(lat_s, "lat")
    lo, po = parse_coord(lon_s, "lon")
    if la is None or lo is None:
        return None
    if la == 0:
        return None                                    # '0.00' is the usual no-data value of a coordinate column (a point mass at zero), never a position in the permafrost region
    plain = PLAIN.match((lat_s or "").strip()) and PLAIN.match((lon_s or "").strip())
    if plain:
        unc = max(implied_radius_m(lat_s.strip(), lon_s.strip(), la), 10.0)
        crs = "decimal degrees"
    else:
        unc = max(round(half_cell_radius_m(la, pa, po), 1), 10.0)
        crs = "degrees with hemisphere letters or minutes/seconds, converted by the adapter"
    return la, lo, unc, accuracy_class(unc), "inferred_from_decimal_precision", crs


def iso_date_any(v, fmt=None):
    """ISO date (or year, or year-month) from the usual forms. fmt = an EML-style format string ('MM/DD/YY', 'YYYY-MM-DD',
    'DD.MM.YYYY') settles day/month order; without it only unambiguous texts are read. None when the text cannot be read."""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else None
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None
    if re.fullmatch(r"\d{4}", s) and 1000 <= int(s) <= 2100:
        return s
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?:[T ].*)?", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000 if y < 50 else 1900
        order = (fmt or "").upper().replace("YYYY", "Y").replace("YY", "Y")
        if order.startswith("DD") or order.startswith("D"):
            d, mo = a, b
        elif order.startswith("MM") or order.startswith("M"):
            mo, d = a, b
        elif a > 12 and b <= 12:
            d, mo = a, b
        elif b > 12 and a <= 12:
            mo, d = a, b
        else:
            return None                                              # day/month order cannot be told: stays verbatim only
        return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else None
    return None


# =====================================================================================================================
# unit relabelling (exact conversions only; the unit as given always stays verbatim)
# =====================================================================================================================
FRACTION_PCT_UNIT = "fraction (xlsx cell formatted as %)"
FRACTION_DATA_UNIT = "fraction (header says %; the table's masses or volumes give the ratio)"
# powers of ten of the unit relative to g/g, mg/L, g/cm3 and uS/cm (every conversion here is an exact power of ten)
_MASS_RATIO = {"mg/g": -3, "ug/g": -6, "ng/g": -9, "g/kg": -3, "mg/kg": -6, "ug/kg": -9, "ng/kg": -12, "g/g": 0}
_CANON_MASS_RATIO = {"mg_per_g": -3, "ug_per_g": -6, "ng_per_g": -9, "g_per_kg": -3}
_VOL_CONC = {"mg/l": 0, "ug/l": -3, "ng/l": -6, "g/l": 3}
_DENS = {"g/cm3": 0, "g/cc": 0, "g/ml": 0, "kg/m3": -3, "mg/cm3": -3, "t/m3": 0}
_COND = {"us/cm": 0, "ms/cm": 3, "ms/m": 1, "us/m": -2, "s/m": 4}


def _ukey(u):
    """Canonical key of a unit text: lower case, no spaces, 'a b-1' -> 'a/b', 'g cm-3' -> 'g/cm3', ' per ' -> '/'."""
    s = unicodedata.normalize("NFKC", str(u or "")).lower().replace("µ", "u").replace("μ", "u")
    s = s.replace("^", "").replace("**", "").replace("·", " ").replace(" per ", "/")
    s = re.sub(r"\s+", " ", s).strip().strip("[]()").strip()
    m = re.fullmatch(r"([a-z]+) ?([a-z]+)-(\d)", s)
    if m:
        s = f"{m.group(1)}/{m.group(2)}{'' if m.group(3) == '1' else m.group(3)}"
    s = re.sub(r"\s*/\s*", "/", s)
    return s.replace(" ", "")


def normalize_unit(variable_canon, unit_text):
    """(unit_norm, exp10, note) when the unit text can be relabelled / converted EXACTLY (a power of ten) into the canonical unit of the
    variable (nomenclature slot_variable.canonical_unit); (None, None, None) otherwise (the value then stays in its own unit)."""
    if not unit_text or not variable_canon:
        return None, None, None
    c = variable_canon
    if str(unit_text).strip() == FRACTION_PCT_UNIT:
        return ("percent", 2, "xlsx percent-formatted cell: the stored fraction x 100 is the percent the cell displays") if c == "percent" else (None, None, None)
    if str(unit_text).strip() == FRACTION_DATA_UNIT:
        return ("percent", 2, "the values are fractions (value = mass or volume ratio in the same table): x 100 = percent") if c == "percent" else (None, None, None)
    k = _ukey(unit_text)
    e = None
    if c == "percent":
        if re.fullmatch(r"%|percent|percentage|pct|wt%|%wt|%dry|%vol|%volume|%dm|%dw|%w/w|%v/v|%bymass|%byweight|%byvolume|weightpercent|wtpercent|%water|%ice", k):
            return "percent", 0, "identity: percent as written"
    elif c == "g_per_cm3":
        e = _DENS.get(k)
    elif c in _CANON_MASS_RATIO and k in _MASS_RATIO:
        e = _MASS_RATIO[k] - _CANON_MASS_RATIO[c]
    elif c == "mg_per_L":
        e = _VOL_CONC.get(k)
    elif c == "uS_per_cm":
        e = _COND.get(k)
    elif c in ("permil_VSMOW", "permil_VPDB", "permil"):
        if re.search(r"permil|permille|‰|o/oo|0/00", k):
            scale = "vsmow" if "smow" in k else ("vpdb" if "pdb" in k else "")
            if c == "permil":
                return "permil", 0, "identity"
            if (scale == "vsmow" and c == "permil_VSMOW") or (scale == "vpdb" and c == "permil_VPDB"):
                return c, 0, f"identity (per mil vs {scale.upper()} as written)"
            return None, None, None                                          # no reference scale written: not assumed
    elif c == "degC" and k in ("degc", "°c", "c", "celsius", "degreescelsius", "degreec"):
        return "degC", 0, "identity"
    elif c == "yr_BP" and k in ("yrbp", "yearsbp", "14cyrbp", "yrsbp", "bp", "14cyearsbp", "ybp"):
        return "yr_BP", 0, "identity"
    elif c == "cal_yr_BP" and k in ("calyrbp", "calbp", "calyearsbp", "calyrsbp"):
        return "cal_yr_BP", 0, "identity"
    elif c == "pH" and k in ("ph", "phunits", "phunit"):
        return "pH", 0, "identity"
    if e is not None:
        return c, e, "identity" if e == 0 else f"x1e{e}"
    return None, None, None


def scaled(x, exp10):
    """x * 10**exp10 without binary noise (the decimal digits of repr(x) are shifted)."""
    if x is None:
        return None
    if exp10 == 0:
        return x
    return float((Decimal(repr(x)).scaleb(exp10)).normalize())


# =====================================================================================================================
# bundle builder and loader
# =====================================================================================================================
class Bundle:
    def __init__(self, bid, description, shape, notes):
        self.d = {"bundle_id": bid, "description": description[:300], "shape": shape, "curation_notes": list(notes)}
        self.seen = defaultdict(set)

    def add(self, table, row):
        pk = validator.PK.get(table)
        if pk:
            if row[pk] in self.seen[table]:
                return False
            self.seen[table].add(row[pk])
        elif table == "alternate_identifier":
            k = (row["entity_kind"], row["entity_id"], row["scheme"], row["identifier"])
            if k in self.seen[table]:
                return False
            self.seen[table].add(k)
        elif table == "source_citation":
            k = (row["citing_source_id"], row["cited_as_given"])
            if k in self.seen[table]:
                return False
            self.seen[table].add(k)
        self.d.setdefault(table, []).append(row)
        return True

    def n(self, table):
        return len(self.d.get(table, []))

    def qc(self, kind, eid, rule, msg, severity="warning"):
        return self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid,
                                     "rule": rule, "severity": severity, "message": msg, "status": "open",
                                     "raised_by": RAISED_BY, "raised_on": TODAY})


class Ctx:
    """What one repository (or one package) reports in the summary."""

    def __init__(self, name):
        self.name = name
        self.read, self.flags, self.kept_verbatim, self.counts = Counter(), Counter(), Counter(), Counter()
        self.skipped, self.notes, self.extra = [], [], {}
        self.expect = defaultdict(int)          # reconciliation: what the adapter meant to load, by item
        self.needs_person = []                  # mappings / decisions a person has to make
        self.source_ids = []

    def skip(self, what, count, why):
        for s in self.skipped:
            if s["what"] == what and s["why"] == why:
                s["count"] += count
                return
        self.skipped.append({"what": what, "count": count, "why": why})

    def need(self, what, detail):
        if len(self.needs_person) < 400:
            self.needs_person.append({"what": what, **detail} if isinstance(detail, dict) else {"what": what, "detail": detail})


class Runner:
    def __init__(self, con, known, vocab, bundles_dir):
        self.con, self.known, self.vocab, self.bundles_dir = con, known, vocab, Path(bundles_dir)
        self.ctxs = {}
        self.stats = defaultdict(lambda: {"loaded": Counter(), "already_in_db": Counter(), "bundles_loaded": 0, "bundles_unchanged": 0,
                                          "bundles_rejected": 0, "rejected": {}, "measurements_by_variable": Counter()})
        self.cited = set(con.execute("SELECT citing_source_id, cited_as_given FROM source_citation"))
        self.alt_known = set(con.execute("SELECT entity_kind, entity_id, scheme, identifier FROM alternate_identifier "
                                         "WHERE scheme LIKE 'adc\\_%' ESCAPE '\\' OR scheme LIKE 'ena\\_%' ESCAPE '\\' OR scheme LIKE 'mgrast\\_%' ESCAPE '\\' "
                                         "OR scheme LIKE 'ncscd\\_%' ESCAPE '\\' OR scheme LIKE 'gbif\\_%' ESCAPE '\\'"))
        self.spot = defaultdict(list)
        self.spot_seen = Counter()
        self.rng = random.Random(20261013)
        self.matcher = None
        self.identity = defaultdict(Counter)

    def ctx(self, name):
        return self.ctxs.setdefault(name, Ctx(name))

    def consider_spot(self, comp, rec):
        """Reservoir sampling of loaded values for the post-load re-read from the source file."""
        self.spot_seen[comp] += 1
        k = self.spot_seen[comp]
        if len(self.spot[comp]) < SPOT_N:
            self.spot[comp].append(rec)
        else:
            j = self.rng.randrange(k)
            if j < SPOT_N:
                self.spot[comp][j] = rec

    def ensure_known(self, table, id_list):
        """Make ids that exist in the database (but are not in this bundle) known to the validator's reference check."""
        pk = validator.PK[table]
        need = [i for i in set(id_list) if i not in self.known[table]]
        if need:
            self.known[table] |= existing_ids(self.con, table, pk, need)

    def load(self, comp, name, b):
        """Drop rows whose PK exists (in the database or in an earlier bundle), validate, load. True when accepted."""
        d, st = b.d, self.stats[comp]
        for t, pk in validator.PK.items():
            rows = d.get(t)
            if not rows:
                continue
            self.known[t] |= existing_ids(self.con, t, pk, [r[pk] for r in rows if r[pk] not in self.known[t]])
            keep = [r for r in rows if r[pk] not in self.known[t]]
            st["already_in_db"][t] += len(rows) - len(keep)
            d[t] = keep
        rows = d.get("source_citation", [])
        keep = [r for r in rows if (r["citing_source_id"], r["cited_as_given"]) not in self.cited]
        st["already_in_db"]["source_citation"] += len(rows) - len(keep)
        d["source_citation"] = keep
        rows = d.get("alternate_identifier", [])
        keep = [r for r in rows if (r["entity_kind"], r["entity_id"], r["scheme"], r["identifier"]) not in self.alt_known]
        st["already_in_db"]["alternate_identifier"] += len(rows) - len(keep)
        d["alternate_identifier"] = keep
        if not any(d.get(t) for t in validator.BUNDLE_TABLES):
            st["bundles_unchanged"] += 1
            return True
        (self.bundles_dir / f"{name}.json").write_text(jdump(d), encoding="utf-8")
        try:
            loader.load_bundle(self.con, d)
            self.con.commit()
        except (loader.BundleRejected, sqlite3.Error) as e:      # db constraints are a last line of defence
            self.con.rollback()
            st["bundles_rejected"] += 1
            st["rejected"][name] = f"{type(e).__name__}: {e}"[:1500]
            return False
        for t, pk in validator.PK.items():
            self.known[t].update(r[pk] for r in d.get(t, []))
        self.cited.update((r["citing_source_id"], r["cited_as_given"]) for r in d.get("source_citation", []))
        self.alt_known.update((r["entity_kind"], r["entity_id"], r["scheme"], r["identifier"]) for r in d.get("alternate_identifier", []))
        for t in validator.BUNDLE_TABLES:
            st["loaded"][t] += len(d.get(t, []))
        st["measurements_by_variable"].update(m["variable_code"] for m in d.get("measurement", []))
        st["bundles_loaded"] += 1
        return True

    def index_features(self, rows, owner_order=None):
        """Features of a source that has just been loaded become match candidates for the sources that follow (not for itself)."""
        if self.matcher:
            self.matcher.add_loaded(rows, owner_order=owner_order)


# =====================================================================================================================
# record builders
# =====================================================================================================================
def add_source(rn, comp, default_id, doi, citation, year, licence, licence_note, local_path, note, *, handle=None, source_type="dataset",
               retrieved_on=None, md5=None, is_compilation=0, language="en", citations=()):
    """Load the source row as its own bundle. An existing source row with the same DOI (or the same source_id) wins.
    Returns (source id, created) or (None, False) when the bundle was rejected."""
    row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi) = lower(?)", (doi,)).fetchone() if doi else None
    if not row:
        row = rn.con.execute("SELECT source_id FROM source WHERE source_id = ?", (default_id,)).fetchone()
    src = row[0] if row else default_id
    if row:
        rn.known["source"].add(src)
    b = Bundle(f"{comp}_{slug(default_id)}_source", f"source record for {default_id}", "repos_source", ["built by hpc/repos_adapter.py"])
    created = False
    if not row:
        p = Path(local_path) if local_path else None
        b.add("source", {"source_id": src, "source_type": source_type, "doi": doi.lower() if doi else None,
                         "handle_or_url": handle or (f"https://doi.org/{doi}" if doi else None), "citation": citation, "year": year,
                         "language": language, "licence_code": licence, "licence_note": licence_note, "is_compilation": is_compilation,
                         "retrieved_on": retrieved_on or TODAY, "local_copy": rel_path(p) if p else None,
                         "local_copy_md5": md5 or (digest(p) if p and p.is_file() else None), "note": note})
        created = True
    for cited, cnote in citations:
        b.add("source_citation", {"citing_source_id": src, "cited_source_id": None, "cited_as_given": cited, "note": cnote})
    ok = rn.load(comp, f"{comp}_{slug(default_id)}_source", b)
    return (src, created) if ok else (None, False)


def add_site_sf(b, *, site_id, sf_id, name, lat, lon, acc, unc, basis, coords, crs, sf_type, label, region=None, country=None,
                alt_names=None, site_note=None, **sf_fields):
    b.add("site", {"site_id": site_id, "name": name, "alt_names": alt_names, "country_code": country, "region": region,
                   "lat": lat, "lon": lon, "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis,
                   "coords_as_given": coords, "crs_as_given": crs, "known_only_from_literature": 0, "note": site_note})
    sf = {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": label, "lat": lat, "lon": lon,
          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords}
    sf.update(sf_fields)
    return b.add("sampling_feature", sf)


def pos_unit(u):
    u = (u or "").strip().lower()
    for k in ("cm", "mm", "m"):
        if u == k or u.startswith(k + " ") or u.startswith(k + "."):
            return k
    return None


def add_depth(b, src, *, sample_id=None, interval_id=None, top=None, bottom=None, value=None, occ=None, note=None, unit="cm",
              reference=None, basis="as_given", derivation=None, axis="depth_below_surface"):
    """depth_below_surface in the unit the source states. Returns False (nothing added) when top > bottom or no number / unit."""
    u = pos_unit(unit)
    if u is None or (top is None and bottom is None and value is None):
        return False
    if top is not None and bottom is not None and top > bottom:
        return False
    key = sample_id or interval_id
    return b.add("position", {"position_id": ids.stable("pos", key, axis, basis, value, top, bottom), "sample_id": sample_id,
                              "interval_id": interval_id, "axis": axis, "value": value, "top": top, "bottom": bottom, "unit": u,
                              "reference": reference, "uncertainty": None, "basis": basis, "derivation": derivation, "source_id": src,
                              "occurrence_id": occ, "note": note})


PCT_SUFFIX = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*%\s*$")


def add_measurement(b, src, *, subj, var, given, raw, unit, locator, loc, occ, canon=None, stat="value", unc=None, method=None, derived=0,
                    derivation=None, flag="unchecked", note=None, comma=False, lab_code=None, uncertainty_kind=None):
    """subj = ('sample_id', id) | ('interval_id', id) | ('sf_id', id) | ('aggregate_id', id). raw is the source text, never rounded or
    converted; a text such as '54.40%' keeps its text and gets the number 54.4 with unit '%'. canon = canonical unit of the variable
    (slot_variable.canonical_unit): the unit is relabelled into it only when exact (normalize_unit)."""
    raw = "" if raw is None else str(raw).strip()
    pv = parse.parse_value(raw, comma_decimal=comma)
    m = PCT_SUFFIX.match(raw)
    if m and pv["value_num"] is None and pv["censoring"] == "none":
        pv.update({"value_num": float(m.group(1)), "value_text": None})
        unit = unit or "%"
    skind, sid = subj
    row = {"measurement_id": ids.stable("msr", skind, sid, var, stat, src, locator, loc), skind: sid, "variable_code": var,
           "variable_as_given": given, "statistic": stat, "value_as_given": pv["value_as_given"], "unit_as_given": unit,
           "value_num": pv["value_num"], "value_low": pv["value_low"], "value_high": pv["value_high"], "value_text": pv["value_text"],
           "censoring": pv["censoring"], "detection_limit": pv["detection_limit"], "uncertainty": unc,
           "uncertainty_kind": uncertainty_kind or ("unknown" if unc is not None else None), "method_id": method, "is_derived": derived,
           "derivation": derivation, "source_id": src, "source_locator": locator, "occurrence_id": occ, "digitised_from_figure": 0,
           "qc_flag": flag, "qc_note": note}
    if lab_code:
        row["lab_sample_code"] = lab_code
    nu, e10, nnote = normalize_unit(canon, unit)
    if nu:
        row["unit_norm"], row["normalisation"] = nu, nnote
        for a, c in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
            if row[a] is not None:
                row[c] = scaled(row[a], e10)
    return row if b.add("measurement", row) else None


def add_method(b, src, key, name, *, code=None, description=None, standard_ref=None, instrument=None):
    mid = ids.stable("mth", "repos", src, key)
    b.add("method", {"method_id": mid, "method_code": code, "name_as_given": name[:500], "instrument": instrument,
                     "standard_ref": standard_ref[:500] if standard_ref else None, "description": description[:1500] if description else None,
                     "source_id": src})
    return mid


def add_occurrence(b, src, kind, eid, locator, *, label=None, lat=None, lon=None, elev=None, date=None, extra=None, note=None):
    oid = ids.stable("occ", kind, eid, src, locator)
    b.add("occurrence", {"occurrence_id": oid, "entity_kind": kind, "entity_id": eid, "source_id": src, "source_locator": locator,
                         "label_as_given": label, "lat_as_given": lat, "lon_as_given": lon, "elevation_as_given": elev,
                         "date_as_given": date, "extra_as_given": jdump(extra) if extra else None, "match_assertion_id": None, "note": note})
    return oid


def add_alt_id(b, kind, eid, scheme, identifier, issuer):
    if identifier in (None, ""):
        return False
    return b.add("alternate_identifier", {"entity_kind": kind, "entity_id": eid, "scheme": scheme, "identifier": str(identifier), "issuer": issuer})


def add_external(b, src, *, sample_id=None, sf_id=None, archive, accession_type, accession, url=None, content=None, standard=None):
    return b.add("external_record", {"external_id": ids.stable("ext", sample_id or sf_id, archive, accession_type, accession), "sample_id": sample_id,
                                     "sf_id": sf_id, "archive": archive, "accession_type": accession_type, "accession": accession, "url": url,
                                     "content": content, "metadata_standard": standard, "source_id": src})


PERCENT_VARS = {"total_carbon", "total_organic_carbon", "total_inorganic_carbon", "total_nitrogen", "total_sulfur", "calcium_carbonate", "clay_fraction",
                "silt_fraction", "sand_fraction", "gravel_fraction", "grain_size_class_fraction", "organic_matter_content", "porosity", "loss_on_ignition",
                "excess_ice_content", "ice_content_volumetric", "water_content_volumetric", "visible_ice_content"}
DENSITY_VARS = {"dry_bulk_density", "wet_bulk_density", "bulk_density_unspecified", "frozen_bulk_density", "grain_density"}


def plausibility(var, x):
    """[(rule, text)] for a parsed value x; the value is always loaded as given."""
    out = []
    if x is None:
        return out
    if x < 0 and not (var.startswith(("d13c", "d15n", "d18o", "d2h", "d34s", "delta14c")) or var in ("d_excess", "sample_temperature", "calibrated_age")):
        out.append(("negative", "negative value"))                 # isotope deltas, temperatures and calendar ages after 1950 are signed by nature
    if var in PERCENT_VARS and x > 100:
        out.append(("percent_gt_100", f"{x} exceeds 100 percent"))
    if var in DENSITY_VARS and x == 0:
        out.append(("density_zero", "a density of 0 g/cm3 is not physically possible (placeholder or rounding)"))
    if var in DENSITY_VARS and x > 3.5:
        out.append(("density_gt_3.5", f"{x} g/cm3 exceeds the density of mineral grains"))
    if var == "sample_temperature" and (x < -60 or x > 60):
        out.append(("temperature_out_of_range", f"{x} degC is outside -60..60 (Kelvin?)"))
    if var in ("ph_sediment", "ph_water") and (x < 2 or x > 11):
        out.append(("ph_out_of_range", f"pH {x} outside 2-11"))
    return out


# =====================================================================================================================
# identity: is a new sampling feature the same as one already in the database?
# =====================================================================================================================
# PROCESSING ORDER OF THIS ADAPTER. A package is compared only with what the database held when that package was first loaded: foreign sources (PANGAEA,
# compilations, soils ...) and the sources of this adapter that come EARLIER (ADC packages in package_order, then NCSCD, ENA, MG-RAST, NCDC, NSIDC). Without this
# a rerun would compare an early package with the features of later ones that are in the database by now: other assertions, other reuse, other counts.
ORDER_CONST = {"src:bolin:ncscd-pedons-hugelius2013": 1_000_000, "src:ena:permafrost_samples": 2_000_000, "src:mgrast:permafrost_searches": 3_000_000}
ORDER_PREFIX = (("src:ncdc:", 4_000_000), ("src:nsidc:", 5_000_000))


def is_adapter_source(src):
    """True for the sources this adapter creates (its own ids): their occurrence labels are not an id index for matching (they appear in the course of a run)."""
    return bool(src) and (src.startswith(("src:adc:", "src:ncdc:", "src:nsidc:")) or src in ORDER_CONST)


def order_of_source(src, adc_pos=None):
    """Position of a source of this adapter in its processing order, -1 for every other source (always a legitimate candidate)."""
    if adc_pos and src in adc_pos:
        return adc_pos[src]
    if src in ORDER_CONST:
        return ORDER_CONST[src]
    for pre, v in ORDER_PREFIX:
        if (src or "").startswith(pre):
            return v
    return -1


class Matcher:
    """Candidate matches of a new feature against the sampling features already in the database (other sources): by a shared id, or by
    coordinates plus horizon depths. It only proposes; the caller writes identity_assertion rows (nothing is merged)."""
    CELL = 0.05
    FINGERPRINT_VARS = ("total_carbon", "total_organic_carbon", "total_nitrogen", "clay_fraction", "silt_fraction", "sand_fraction",
                        "dry_bulk_density", "water_content_volumetric", "excess_ice_content")

    def __init__(self, con):
        self.con = con
        self.feat, self.grid, self.by_id = {}, defaultdict(list), defaultdict(set)
        self.exclude = set()
        self.cache = {}
        self.stats = Counter()
        for sf_id, label, typ, lat, lon, unc in con.execute(
                "SELECT f.sf_id, f.label_as_given, f.sf_type_code, COALESCE(f.lat, s.lat), COALESCE(f.lon, s.lon), "
                "COALESCE(f.location_uncertainty_m, s.location_uncertainty_m) FROM sampling_feature f JOIN site s ON s.site_id = f.site_id"):
            self._index(sf_id, label, typ, lat, lon, unc)
        for eid, ident in con.execute("SELECT entity_id, identifier FROM alternate_identifier WHERE entity_kind='sampling_feature'"):
            n = norm_id(ident)
            if len(n) >= 6 and eid in self.feat:
                self.by_id[n].add(eid)
        # labels under which OTHER databases (PANGAEA, compilations ...) name a feature; the labels that this adapter's own occurrences carry are left out: they come
        # into existence in the course of a run (a rerun would see more of them than the first run did)
        for eid, label, osrc in con.execute("SELECT entity_id, label_as_given, source_id FROM occurrence WHERE entity_kind='sampling_feature' AND label_as_given IS NOT NULL"):
            n = norm_id(label)
            if len(n) >= 6 and eid in self.feat and not is_adapter_source(osrc):
                self.by_id[n].add(eid)
        # who touched each sampling feature: the sources of its own occurrences, of the occurrences of its samples and of its intervals
        self.sf_sources = defaultdict(set)
        for eid, src in con.execute("SELECT entity_id, source_id FROM occurrence WHERE entity_kind='sampling_feature'"):
            self.sf_sources[eid].add(src)
        for sf, src in con.execute("SELECT s.sf_id, o.source_id FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id WHERE o.entity_kind='sample'"):
            self.sf_sources[sf].add(src)
        for sf, src in con.execute("SELECT sf_id, source_id FROM interval"):
            self.sf_sources[sf].add(src)
        self.order_of = lambda s: -1
        self.owner_order = {}
        self.cur_order = None                              # position of the source that is being loaded; None = no restriction

    def set_order(self, order_of):
        """order_of(source_id) -> position (see order_of_source). The owner of a feature is the earliest source that touched it."""
        self.order_of = order_of
        self.owner_order = {sf: min((order_of(s) for s in srcs), default=-1) for sf, srcs in self.sf_sources.items()}
        self.cache = {}

    def allowed(self, src):
        """True when a row of this source existed (in the order of this adapter) before the source that is being loaded."""
        if self.cur_order is None:
            return True
        o = self.order_of(src)
        return o < 0 or o < self.cur_order

    def too_late(self, sf_id):
        return self.cur_order is not None and self.owner_order.get(sf_id, -1) >= self.cur_order

    def _index(self, sf_id, label, typ, lat, lon, unc):
        if lat is None or lon is None:
            return
        self.feat[sf_id] = (lat, lon, unc if unc is not None else 0.0, label, typ)
        self.grid[self._cell(lat, lon)].append(sf_id)
        n = norm_id(label)
        if len(n) >= 6:
            self.by_id[n].add(sf_id)

    def add_loaded(self, rows, owner_order=None):
        """Index sampling feature rows (dicts with sf_id, label_as_given, sf_type_code, lat, lon, location_uncertainty_m) built in this run."""
        for r in rows:
            self._index(r["sf_id"], r["label_as_given"], r.get("sf_type_code"), r.get("lat"), r.get("lon"), r.get("location_uncertainty_m"))
            if owner_order is not None:
                self.owner_order[r["sf_id"]] = owner_order

    def _cell(self, lat, lon):
        return (int(math.floor(lat / self.CELL)), int(math.floor(lon / self.CELL)))

    def _near(self, lat, lon, radius_m):
        dl = int(radius_m / (111320.0 * self.CELL)) + 1
        co = max(math.cos(math.radians(lat)), 0.05)
        dn = int(radius_m / (111320.0 * self.CELL * co)) + 1
        ci, cj = self._cell(lat, lon)
        for i in range(ci - dl, ci + dl + 1):
            for j in range(cj - dn, cj + dn + 1):
                yield from self.grid.get((i, j), ())

    def depths(self, sf_id):
        """[(top_cm, bottom_cm, sample_id or None, interval_id or None)] of an existing sampling feature (depth_below_surface)."""
        key = (sf_id, self.cur_order)
        if key in self.cache:
            return self.cache[key]
        out = []
        f = {"m": 100.0, "cm": 1.0, "mm": 0.1}
        for top, bot, val, unit, sid, psrc in self.con.execute(
                "SELECT p.top, p.bottom, p.value, p.unit, s.sample_id, p.source_id FROM position p JOIN sample s ON s.sample_id = p.sample_id "
                "WHERE s.sf_id = ? AND p.axis = 'depth_below_surface'", (sf_id,)):
            k = f.get(unit)
            if k and (top is not None or bot is not None) and self.allowed(psrc):
                out.append((None if top is None else top * k, None if bot is None else bot * k, sid, None))
        for top, bot, val, unit, iid, psrc in self.con.execute(
                "SELECT p.top, p.bottom, p.value, p.unit, i.interval_id, p.source_id FROM position p JOIN interval i ON i.interval_id = p.interval_id "
                "WHERE i.sf_id = ? AND p.axis = 'depth_below_surface'", (sf_id,)):
            k = f.get(unit)
            if k and (top is not None or bot is not None) and self.allowed(psrc):
                out.append((None if top is None else top * k, None if bot is None else bot * k, None, iid))
        # a fixed order, SAMPLES BEFORE INTERVALS: a new horizon is paired with the first fitting entry, and only a pairing with an existing SAMPLE can say that the
        # sample is already in the database (an interval has no sample id); within each kind by depth and id, whatever order the database returns its rows in
        out.sort(key=lambda t: (0 if t[2] else 1, -1e18 if t[0] is None else t[0], -1e18 if t[1] is None else t[1], str(t[2] or ""), str(t[3] or "")))
        self.cache[key] = out
        return out

    def values_of(self, sample_ids):
        if not sample_ids:
            return {}
        out = defaultdict(dict)
        ph = ",".join("?" * len(self.FINGERPRINT_VARS))
        for i in range(0, len(sample_ids), 400):
            part = sample_ids[i:i + 400]
            for sid, var, x, msrc in self.con.execute(
                    f"SELECT sample_id, variable_code, value_num, source_id FROM measurement WHERE sample_id IN ({','.join('?' * len(part))}) "
                    f"AND variable_code IN ({ph}) AND statistic='value' AND value_num IS NOT NULL ORDER BY measurement_id", [*part, *self.FINGERPRINT_VARS]):
                if self.allowed(msrc):
                    out[sid].setdefault(var, x)
        return out

    def propose(self, new):
        """new = {sf_id, lat, lon, unc, ids: [feature ids], horizons: [(top_cm, bottom_cm, sample_id)], values: {sample_id: {var: x}}}.
        Returns [{sf_id, confidence, evidence, conflict, pairs, fingerprint, dist}], best first (at most 3)."""
        cands = {}
        for raw in new["ids"]:
            n = norm_id(raw)
            if len(n) >= 6:
                for sf in self.by_id.get(n, ()):
                    if sf not in self.exclude and sf != new["sf_id"] and not self.too_late(sf):
                        cands.setdefault(sf, {})["id"] = raw
        spatial_ok = new["unc"] is not None and new["unc"] <= MAX_MATCH_UNC_M
        if spatial_ok:
            for sf in set(self._near(new["lat"], new["lon"], MAX_MATCH_UNC_M)):
                if sf in self.exclude or sf == new["sf_id"] or self.too_late(sf):
                    continue
                lat, lon, unc, _, _ = self.feat[sf]
                if new["unc"] + unc > MAX_MATCH_UNC_M:
                    self.stats["pairs_skipped_combined_uncertainty_over_limit"] += 1
                    continue
                d = parse.haversine_m(new["lat"], new["lon"], lat, lon)
                if d <= new["unc"] + unc:
                    cands.setdefault(sf, {})["dist"] = d
        out = []
        for sf, c in cands.items():
            lat, lon, unc, label, typ = self.feat[sf]
            dist = c.get("dist", parse.haversine_m(new["lat"], new["lon"], lat, lon))
            tol_u = (new["unc"] or 0.0) + unc
            loc_ok = dist <= tol_u
            old = [d for d in self.depths(sf) if d[0] is not None and d[1] is not None]
            pairs, used = [], set()
            for (a, b, nsid) in new["horizons"]:
                if a is None or b is None:
                    continue
                for k, (c0, d0, osid, oiid) in enumerate(old):
                    if k not in used and abs(a - c0) <= DEPTH_TOL_CM and abs(b - d0) <= DEPTH_TOL_CM:
                        used.add(k)
                        pairs.append((nsid, osid, (a, b), (c0, d0)))
                        break
            n_new, n_old = len([h for h in new["horizons"] if h[0] is not None and h[1] is not None]), len(old)
            m = min(n_new, n_old)
            depth_ok = len(pairs) >= 2 and len(pairs) >= 0.7 * m
            depth_some = len(pairs) >= 1 and len(pairs) >= 0.5 * m if m else False
            fp = []
            if pairs:
                ov = self.values_of([p[1] for p in pairs if p[1]])
                for nsid, osid, _h, _o in pairs:
                    if not osid:
                        fp.append(None)
                        continue
                    agree, differ = [], []
                    for var, x in (new["values"].get(nsid) or {}).items():
                        y = (ov.get(osid) or {}).get(var)
                        if y is None:
                            continue
                        tol = 1.0 if var.endswith("_fraction") else max(0.06, 0.02 * abs(y))
                        (agree if abs(x - y) <= tol else differ).append(var)
                    fp.append((agree, differ))
            n_agree = sum(len(f[0]) for f in fp if f)
            n_differ = sum(len(f[1]) for f in fp if f)
            ev = []
            if "id" in c:
                ev.append(f"feature_id_match:{c['id']}")
            ev.append(f"coordinates_within_combined_uncertainty:{dist:.0f}_m_of_{tol_u:.0f}_m" if loc_ok
                      else f"coordinates_{dist:.0f}_m_apart_beyond_combined_uncertainty_{tol_u:.0f}_m")
            if pairs:
                ev.append(f"horizon_depth_intervals_match_within_{DEPTH_TOL_CM:g}_cm:{len(pairs)}_of_{n_new}_new_and_{n_old}_existing")
            if n_agree:
                ev.append(f"value_fingerprint_agrees:{n_agree}_values")
            conflict = []
            if "id" in c and not loc_ok:
                conflict.append(f"same feature id but the coordinates are {dist:.0f} m apart (combined uncertainty {tol_u:.0f} m)")
            if old and n_new and not pairs and loc_ok:
                conflict.append(f"no horizon boundary agrees within {DEPTH_TOL_CM:g} cm ({n_new} new, {n_old} existing horizons)")
            if n_differ:
                conflict.append(f"{n_differ} compared values differ")
            conf = None
            if "id" in c and loc_ok and (depth_ok or not old or not n_new):
                conf = "certain" if (depth_ok or not old) else "probable"
            elif "id" in c and loc_ok:
                conf = "probable"
            elif "id" in c:
                conf = "possible"
            elif loc_ok and depth_ok:
                conf = "probable"
            elif loc_ok and depth_some:
                conf = "possible"
            if conf:
                out.append({"sf_id": sf, "confidence": conf, "evidence": ev, "conflict": "; ".join(conflict) or None, "pairs": pairs,
                            "fingerprint": fp, "dist": dist, "n_new": n_new, "n_old": n_old})
        rank = {"certain": 0, "probable": 1, "possible": 2}
        out.sort(key=lambda x: (rank[x["confidence"]], x["dist"], x["sf_id"]))
        self.stats["features_examined"] += 1
        return out[:3]


def identity_rows(rn, b, comp, new, props):
    """Write the identity_assertion rows (feature level, and sample level for features asserted probable or certain)."""
    n = 0
    for p in props:
        rn.ensure_known("sampling_feature", [p["sf_id"]])
        aid = ids.stable("asr", "sampling_feature", new["sf_id"], p["sf_id"], "same_as")
        b.add("identity_assertion", {"assertion_id": aid, "entity_kind": "sampling_feature", "a_id": new["sf_id"], "b_id": p["sf_id"],
                                     "relation": "same_as", "confidence": p["confidence"], "evidence": jdump(p["evidence"]),
                                     "conflict_note": p["conflict"], "asserted_by": RAISED_BY, "asserted_on": TODAY})
        rn.identity[comp][f"sampling_feature_same_as_{p['confidence']}"] += 1
        n += 1
        if p["confidence"] in ("certain", "probable"):
            osids = [q[1] for q in p["pairs"] if q[1]]
            rn.ensure_known("sample", osids)
            for k, (nsid, osid, nh, oh) in enumerate(p["pairs"]):
                if not osid:
                    continue
                fp = p["fingerprint"][k] if k < len(p["fingerprint"]) else None
                ev = [f"parent_sampling_feature_same_as:{aid}", f"depth_interval_match_cm:new={nh[0]:g}-{nh[1]:g};existing={oh[0]:g}-{oh[1]:g}"]
                if fp and fp[0]:
                    ev.append("value_fingerprint_agrees:" + "+".join(fp[0]))
                b.add("identity_assertion", {"assertion_id": ids.stable("asr", "sample", nsid, osid, "same_as"), "entity_kind": "sample",
                                             "a_id": nsid, "b_id": osid, "relation": "same_as", "confidence": "probable", "evidence": jdump(ev),
                                             "conflict_note": ("compared values differ: " + "+".join(fp[1])) if fp and fp[1] else None,
                                             "asserted_by": RAISED_BY, "asserted_on": TODAY})
                rn.identity[comp]["sample_same_as_probable"] += 1
    return n


def per_source_counts(con, sid):
    q = lambda sql, *p: con.execute(sql, p).fetchone()[0]
    return {"sampling_features_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
            "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
            "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
            "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
            "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
            "measurements_by_variable": dict(con.execute("SELECT variable_code, COUNT(*) FROM measurement WHERE source_id=? GROUP BY 1 ORDER BY 2 DESC", (sid,)).fetchall()),
            "external_records": q("SELECT COUNT(*) FROM external_record WHERE source_id=?", sid),
            "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid)}
