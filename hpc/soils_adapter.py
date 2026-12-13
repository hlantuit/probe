"""Load soil-profile LABORATORY databases of permafrost-affected soils into the EXISTING database $PSDB/db/psdb.gpkg
(append only; the file is never deleted, it is created with loader.create_db only when it is absent).

One sub-adapter per source, one source row each (licence + date retrieved), inputs written by hpc/fetch_soils.py under
$DATA/raw/soils/<source>/:
  kssl          USDA-NRCS NCSS Soil Characterization Database (Kellogg Soil Survey Laboratory "Lab Data Mart"), SQLite snapshot
                (about 5.4 GB). Selected pedons: Gelisols (any of the three classification columns), Alaska pedons with a
                permafrost horizon (horizon suffix f / ff) or 'frozen' / 'permafrost' in the layer text; Southern-Hemisphere
                pedons and pedons without coordinates are counted and not loaded. One site + one sampling feature (pit) per
                pedon, one interval (soil_horizon) + one sample + positions per lab layer, measurements per mapped column.
  npdb          Agriculture and Agri-Food Canada National Pedon Database v3 (CanSIS NPDB, 8 CSV tables, open licence). Selected
                pedons: permafrost evidence, i.e. Cryosolic order or a horizon with suffix z (frozen layer). Since 2026-10-16 the
                regions (Yukon / NWT / Nunavut, Labrador, north of 55 N) alone no longer select a pedon. VC_SAND copied from
                T_SAND is flagged.
  iiasa_russia  IIASA / Russian Academy of Sciences "Land Resources of Russia" (Russia CD) soil reference profiles, as hosted by
                NSIDC (GGD601): the table of MEASURED values (ggd601_profiles.dbf). Selected profiles: those whose soil class
                (RUS code -> soil map table) is a WRB Cryosol or carries 'Gelic' in its WRB / FAO / US name. The gap-filled
                table (ggd601_soilchar.dbf: default values where measured data are lacking) is NOT loaded.

Rules (also written into the bundles' curation notes), as in hpc/compilations_adapter.py and hpc/canada_adapter.py:
- Values and labels are kept as given; ids come from gidb.ids.stable; values go through gidb.parse.parse_value; locators are
  `<table>: row <key>=<value>` and `<table>: column "<header>"`. Missing-value codes of a source (blank, -1, 9.0 where documented)
  are not loaded as values; they are counted in the summary. A zero that the source says means 'not measurable' or 'not
  determined' is not loaded as a zero (see the per-source notes). Suspected source errors are never corrected: the value is loaded
  and flagged (measurement qc_flag/qc_note, or a qc_issue row).
- MASS BASES ARE STATED, NEVER ASSUMED. Each measurement's variable_as_given carries the base the source states for it (KSSL: SSIR 42
  v6 p.72 'unless otherwise specified, all data are reported on the basis of the <2-mm material' and 'on an oven-dry weight or
  volume basis'; bulk density by water state, p.167). Where a source states no basis the label says so, and where the vocabulary
  has a holding variable for it (bulk_density_unspecified) that one is used. Water retention at stated suctions is NOT loaded as a
  water content (it is not an in-situ water content, and the KSSL column descriptions contradict themselves on its base).
- COORDINATES ARE STATED HONESTLY. coords_as_given and crs_as_given keep what the source says (decimal degrees, degrees and
  minutes, datum text); the radius comes from the source's own statement where there is one (NPDB CONF_METRS), else from the
  precision of the coordinates (seconds, minutes, decimals), and from the disagreement between two coordinate sets of one pedon
  where the source carries two (KSSL). Conventions are listed under run.conventions_for_pi_sign_off in the summary.
- Methods go through the method table (measurement.method_id): KSSL method codes (e.g. 4H2a) with the procedure name and the SSIR
  42 page from lab_method_code; NPDB methods exist only where the data product specification states one (field pH meter);
  IIASA method codes (A3 Turin wet combustion ...) with the definitions of the attribute list. A measurement without a stated
  method has method_id NULL and is counted in the summary.
- Columns that have no variable in nomenclature/vocab/slot_variable.csv are NOT loaded as measurements. They stay verbatim in
  occurrence.extra_as_given and are tallied in the summary.
- IDENTITY. A pedon plausibly the same as one already in the database (joined on a pedon id, or on coordinates plus the horizon
  depths) gets an identity_assertion row (relation same_as; confidence certain / probable / possible; the evidence and the conflict
  stated). Nothing is merged. Pairs are only examined when the combined location uncertainty is at most 10 km.
- Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_soils.json: per source the rows available and selected, what was loaded, rejected bundles (must be 0),
reconciliation of the source rows against the database, 20 spot-checked values re-read from the source files, identity assertions.
Run order: hpc/pangaea_adapter.py -> hpc/compilations_adapter.py -> hpc/canada_adapter.py -> hpc/fetch_soils.py (any time before) -> THIS
script -> hpc/jobs/scope_check.sbatch -> dashboard/count_compilation.py. pangaea_adapter.py rebuilds the database, so this script has to
be run again after every rebuild. Exit code 3 (and a PROBLEMS list) when a source failed, a bundle was rejected, a reconciliation line is
unbalanced (a --limit run does not balance, by design), a spot check failed, or an input file differs from the fetch manifest; a missing
input of the optional Russian profiles in a default run is only a WARNING. Same convention as hpc/canada_adapter.py.
  python hpc/soils_adapter.py [--only kssl,npdb,iiasa] [--db PATH] [--summary PATH] [--raw DIR] [--limit N] [--chunk N] [--no-match]
Albedo:  sbatch -J psdb_soils_fetch hpc/jobs/fetch.sbatch hpc/fetch_soils.py
         sbatch -J psdb_soils_adapter --dependency=afterok:<fetch job>[:<canada adapter job>] hpc/jobs/fetch.sbatch hpc/soils_adapter.py
"""
import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import random
import re
import sqlite3
import struct
import sys
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, validator  # noqa: E402

DB = PSDB / "db" / "psdb.gpkg"
OUT = PSDB / "hpc" / "out"
RAW = DATA / "raw" / "soils"
BUNDLES = DATA / "bundles" / "soils"
TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = "rule:soils_adapter"
LIMIT = 0                                   # --limit N: first N selected pedons / profiles of each source (smoke tests only)
CHUNK = 100                                 # pedons per bundle
SPOT_N = 20                                 # values per source re-read from the source file after loading
MATCH = True                                # --no-match: no identity assertions
PLAIN = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
MAX_MATCH_UNC_M = 10000.0                   # pairs with a combined location uncertainty above this are not examined
DEPTH_TOL_CM = 1.0                          # horizon boundaries agree when both top and bottom are within this many cm

KSSL_SRC = "src:nrcs:ncss-scd-lab-data-mart"
NPDB_SRC, NPDB_HANDLE = "src:aafc:npdb-v3", "https://open.canada.ca/data/en/dataset/6457fad6-b6f5-47a3-9bd1-ad14aea4b9e0"
IIASA_SRC, IIASA_DOI = "src:nsidc:ggd601", "10.7265/vk5t-nh20"
SSIR42 = "Soil Survey Staff (2022) Kellogg Soil Survey Laboratory Methods Manual, Soil Survey Investigations Report No. 42, Version 6.0, Part One"

nfc = lambda s: unicodedata.normalize("NFC", s or "")


# ================================================================================================================
# small helpers
# ================================================================================================================
def fnum(s):
    try:
        return float(str(s).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def jdump(d):
    return json.dumps(d, ensure_ascii=False, default=str)


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(s)).strip("_") or "x"


def norm_name(s):
    """Lower case, letters and digits only; a trailing 'vw' (the _vw views of the Lab Data Mart file) is dropped."""
    t = re.sub(r"[^a-z0-9]", "", str(s).lower())
    return t[:-2] if t.endswith("vw") and len(t) > 4 else t


def norm_id(s):
    return re.sub(r"[^A-Z0-9]", "", nfc(str(s)).upper().replace("Å", "A"))


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def rel_path(p):
    try:
        return Path(p).relative_to(DATA).as_posix()
    except ValueError:
        try:
            return Path(p).relative_to(PSDB).as_posix()
        except ValueError:
            return Path(p).as_posix()


def lim(xs):
    return xs[:LIMIT] if LIMIT else xs


def fmt_num(v):
    """Text of a stored number as the source file shows it: integers without '.0', floats with repr (shortest round trip)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        r = repr(v)
        return format(Decimal(r), "f") if ("e" in r or "E" in r) else r        # no scientific notation: gidb.parse reads plain numbers only
    return str(v).strip()


def sval(v):
    """Stripped text of a cell, or None when it is empty (NPDB writes a single blank for 'no value')."""
    if v is None:
        return None
    s = fmt_num(v) if not isinstance(v, str) else v.strip(" \x00")
    return s if s not in ("", None) else None


def iso_date_any(v):
    """ISO date (or year) from the forms in the three sources: 'm/d/yyyy [h:mm:ss AM]' (NCSS), 'yyyy-mm-dd[ T...]', a year,
    an Excel day number (only 20000-60000). None when the text cannot be read as one of them."""
    if v is None:
        return None
    s = str(v).strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)?", s, re.I)
    if m:
        mo, d, y = (int(x) for x in m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else None
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    if re.fullmatch(r"\d{4}", s):
        return s
    if re.fullmatch(r"\d{5}(?:\.0+)?", s) and 20000 <= float(s) <= 60000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(s)))).isoformat()
    return None


def half_cell_radius_m(lat, dlat_deg, dlon_deg):
    """Radius of the half cell of a coordinate given to a grid of dlat x dlon degrees (hypot of the two half widths)."""
    return math.hypot(0.5 * dlat_deg * 111320.0, 0.5 * dlon_deg * 111320.0 * math.cos(math.radians(lat)))


def implied_radius_m(lat_s, lon_s, lat):
    return max(parse.precision_uncertainty_m(lat_s, lon_s, lat) or 0, parse.dms_minute_cell_m(lat_s, lon_s, lat) or 0)


def accuracy_class(unc):
    """location_accuracy_code from the radius alone (the sources do not state a positioning method): the rule of
    hpc/compilations_adapter.py, radius above 100 m = limited by the precision of the coordinates."""
    return "rounded_coordinates" if unc > 100 else "precise_method_unstated"


# ----------------------------------------------------------------------------------------------------------------
# dBase III reader (IIASA / NSIDC files): the profile file is padded with empty records up to 65535
# ----------------------------------------------------------------------------------------------------------------
def dbf_fields(b):
    nrec, hlen, rlen = struct.unpack("<IHH", b[4:12])
    fields, pos = [], 32
    while b[pos] != 0x0D:
        fields.append((b[pos:pos + 11].split(b"\0")[0].decode("ascii", "replace"), chr(b[pos + 11]), b[pos + 16], b[pos + 17]))
        pos += 32
    return fields, nrec, hlen, rlen


def dbf_records(path, enc="cp1251"):
    """Yield (record index from 0, dict of stripped strings) for every non-deleted record that holds at least one character.
    Reads at most the records the file really contains (the header of ggd601_profiles.dbf declares 65535)."""
    b = Path(path).read_bytes()
    fields, nrec, hlen, rlen = dbf_fields(b)
    for i in range(min(nrec, (len(b) - hlen) // rlen)):
        rec = b[hlen + i * rlen: hlen + (i + 1) * rlen]
        if rec[:1] == b"*" or not rec[1:].strip(b" \x00"):
            continue
        off, row = 1, {}
        for name, typ, ln, dec in fields:
            row[name] = rec[off:off + ln].decode(enc, "replace").strip(" \x00")
            off += ln
        yield i, row


def dbf_counts(path):
    b = Path(path).read_bytes()
    fields, nrec, hlen, rlen = dbf_fields(b)
    return {"declared_records": nrec, "records_in_file": (len(b) - hlen) // rlen, "fields": len(fields), "bytes": len(b)}


# ================================================================================================================
# bundle builder and loader
# ================================================================================================================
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
        self.d.setdefault(table, []).append(row)
        return True

    def n(self, table):
        return len(self.d.get(table, []))

    def qc(self, kind, eid, rule, msg, severity="warning"):
        return self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid,
                                     "rule": rule, "severity": severity, "message": msg, "status": "open",
                                     "raised_by": RAISED_BY, "raised_on": TODAY})


class Ctx:
    """What one source reports in the summary."""

    def __init__(self, name):
        self.name = name
        self.read, self.flags, self.kept_verbatim, self.counts = Counter(), Counter(), Counter(), Counter()
        self.skipped, self.notes, self.extra = [], [], {}
        self.expect = defaultdict(int)       # reconciliation: what the loader meant to load, by item
        self.loaded = set()                  # ids of the pedons / profiles built in this run (recounts)

    def skip(self, what, count, why):
        for s in self.skipped:
            if s["what"] == what and s["why"] == why:
                s["count"] += count
                return
        self.skipped.append({"what": what, "count": count, "why": why})


def existing_ids(con, table, pk, candidates):
    out = set()
    for i in range(0, len(candidates), 500):
        chunk = candidates[i:i + 500]
        out.update(r[0] for r in con.execute(f"SELECT {pk} FROM {table} WHERE {pk} IN ({','.join('?' * len(chunk))})", chunk))
    return out


class Runner:
    def __init__(self, con, known, vocab):
        self.con, self.known, self.vocab = con, known, vocab
        self.ctxs = {}
        self.stats = defaultdict(lambda: {"loaded": Counter(), "already_in_db": Counter(), "bundles_loaded": 0,
                                          "bundles_unchanged": 0, "bundles_rejected": 0, "rejected": {},
                                          "measurements_by_variable": Counter()})
        self.cited = set(con.execute("SELECT citing_source_id, cited_as_given FROM source_citation"))
        self.alt_known = set(con.execute("SELECT entity_kind, entity_id, scheme, identifier FROM alternate_identifier "
                                         "WHERE scheme LIKE 'kssl\\_%' ESCAPE '\\' OR scheme LIKE 'npdb\\_%' ESCAPE '\\' "
                                         "OR scheme LIKE 'iiasa\\_%' ESCAPE '\\'"))
        self.spot = defaultdict(list)        # comp -> reservoir of (measurement_id, kind, key..., column, raw)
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
        (BUNDLES / f"{name}.json").write_text(jdump(d), encoding="utf-8")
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
        if self.matcher:
            self.matcher.exclude.update(r["sf_id"] for r in d.get("sampling_feature", []))
        return True


_MANIFEST = {}


def manifest_row(sid, name):
    """Row of $DATA/raw/soils/manifest.csv (written by fetch_soils.py) for one file, or None."""
    if not _MANIFEST:
        _MANIFEST["rows"] = {}
        mp = RAW / "manifest.csv"
        if mp.exists():
            for r in csv.DictReader(open(mp, encoding="utf-8", newline="")):
                _MANIFEST["rows"][(r["source_id"], r["file"])] = r
    return _MANIFEST["rows"].get((sid, name))


# ================================================================================================================
# shared record builders
# ================================================================================================================
def add_source(rn, comp, default_id, doi, citation, year, licence, licence_note, local_path, note, *, handle=None,
               source_type="dataset", manifest_key=None, shape_note="", is_compilation=0):
    """Load the source row as its own bundle. An existing source row with the same DOI (or the same source_id) wins.
    Returns the source id, or None when the bundle was rejected."""
    row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi) = lower(?)", (doi,)).fetchone() if doi else None
    if not row:
        row = rn.con.execute("SELECT source_id FROM source WHERE source_id = ?", (default_id,)).fetchone()
    src = row[0] if row else default_id
    if row:
        rn.known["source"].add(src)
    mrow = manifest_row(*manifest_key) if manifest_key else None
    b = Bundle(f"{comp}_source", f"source record for {comp}", "soils_source", [f"built by hpc/soils_adapter.py {shape_note}".strip()])
    if src == default_id and not row:
        p = Path(local_path)
        b.add("source", {"source_id": src, "source_type": source_type, "doi": doi.lower() if doi else None,
                         "handle_or_url": handle or (f"https://doi.org/{doi}" if doi else None), "citation": citation,
                         "year": year, "language": "en", "licence_code": licence, "licence_note": licence_note,
                         "is_compilation": is_compilation, "retrieved_on": (mrow["retrieved_utc"][:10] if mrow else TODAY),
                         "local_copy": rel_path(p),
                         "local_copy_md5": (mrow["md5"] if mrow and mrow.get("md5") else (digest(p, "md5") if p.is_file() else None)),
                         "note": note})
    ok = rn.load(comp, f"{comp}_source", b)
    return src if ok else None


def add_site_sf(b, *, site_id, sf_id, name, lat, lon, acc, unc, basis, coords, crs, sf_type, label, region=None, country=None,
                alt_names=None, site_note=None, **sf_fields):
    b.add("site", {"site_id": site_id, "name": name, "alt_names": alt_names, "country_code": country, "region": region,
                   "lat": lat, "lon": lon, "location_accuracy_code": acc, "location_uncertainty_m": unc,
                   "uncertainty_basis": basis, "coords_as_given": coords, "crs_as_given": crs,
                   "known_only_from_literature": 0, "note": site_note})
    sf = {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": label, "lat": lat, "lon": lon,
          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords}
    sf.update(sf_fields)
    return b.add("sampling_feature", sf)


def add_depth(b, src, *, sample_id=None, interval_id=None, top=None, bottom=None, occ=None, note=None, unit="cm", reference=None,
              basis="as_given", derivation=None):
    """depth_below_surface in cm. Returns False (nothing added) when top > bottom or there is no number. basis / derivation: (source-complete review, 2026-10-27)
    'derived' for organic heights recovered as negative depths."""
    if top is None and bottom is None:
        return False
    if top is not None and bottom is not None and top > bottom:
        return False                                   # validator: depth top > bottom is an encoding error
    key = sample_id or interval_id
    return b.add("position", {"position_id": ids.stable("pos", key, "depth_below_surface", basis, top, bottom),
                              "sample_id": sample_id, "interval_id": interval_id, "axis": "depth_below_surface",
                              "value": None, "top": top, "bottom": bottom, "unit": unit, "reference": reference,
                              "uncertainty": None, "basis": basis, "derivation": derivation, "source_id": src,
                              "occurrence_id": occ, "note": note})


# unit text of the source -> (canonical unit, factor, note): exact relabelling only, the unit as given stays verbatim
EXTRA_UNITS = {"% wt": ("percent", 1.0, "identity: '% wt' = percent by weight (the Lab Data Mart analyte unit); the mass base is in variable_as_given"),
               "% H2O": ("percent", 1.0, "identity: '% H2O' = percent water content on a dry-weight basis (Atterberg limit)"),
               "g/cc": ("g_per_cm3", 1.0, "identity: 1 g/cc = 1 g/cm3")}


def add_measurement(b, src, *, subj, var, given, raw, unit, locator, loc, occ, stat="value", unc=None, method=None,
                    derived=0, derivation=None, flag="unchecked", note=None, comma=False, censor=None, lab_code=None, code=None):
    """subj = ('sample_id', id). raw is the source text; nothing is rounded or converted. censor = (censoring, detection_limit)
    overrides the parse (a documented placeholder of a source). lab_code = the laboratory's own sample number. code = text: the
    cell is a code, not a number (value_num empty, value_text = the text; value_as_given keeps the cell)."""
    pv = parse.parse_value(raw, comma_decimal=comma)
    if censor:
        pv.update({"censoring": censor[0], "detection_limit": censor[1], "value_num": None, "value_low": None, "value_high": None})
    if code is not None:
        pv.update({"value_num": None, "value_low": None, "value_high": None, "value_text": code})
    skind, sid = subj
    row = {"measurement_id": ids.stable("msr", skind, sid, var, stat, src, locator, loc), skind: sid, "variable_code": var,
           "variable_as_given": given, "statistic": stat, "value_as_given": pv["value_as_given"], "unit_as_given": unit,
           "value_num": pv["value_num"], "value_low": pv["value_low"], "value_high": pv["value_high"],
           "value_text": pv["value_text"], "censoring": pv["censoring"], "detection_limit": pv["detection_limit"],
           "uncertainty": unc, "uncertainty_kind": "unknown" if unc is not None else None, "method_id": method,
           "is_derived": derived, "derivation": derivation, "source_id": src, "source_locator": locator,
           "occurrence_id": occ, "digitised_from_figure": 0, "qc_flag": flag, "qc_note": note}
    if lab_code:
        row["lab_sample_code"] = lab_code
    nu = EXTRA_UNITS.get(unit)
    if nu:
        row["unit_norm"], factor, row["normalisation"] = nu
        for a, c in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
            if row[a] is not None:
                row[c] = row[a] * factor
    return row if b.add("measurement", row) else None


def add_method(b, src, key, name, *, code=None, description=None, standard_ref=None, instrument=None):
    mid = ids.stable("mth", "soils", src, key)
    b.add("method", {"method_id": mid, "method_code": code, "name_as_given": name[:500], "instrument": instrument,
                     "standard_ref": standard_ref[:500] if standard_ref else None, "description": description[:1500] if description else None,
                     "source_id": src})
    return mid


def add_occurrence(b, src, kind, eid, locator, *, label=None, lat=None, lon=None, elev=None, date=None, extra=None, note=None):
    oid = ids.stable("occ", kind, eid, src, locator)
    b.add("occurrence", {"occurrence_id": oid, "entity_kind": kind, "entity_id": eid, "source_id": src, "source_locator": locator,
                         "label_as_given": label, "lat_as_given": lat, "lon_as_given": lon, "elevation_as_given": elev,
                         "date_as_given": date, "extra_as_given": jdump(extra) if extra else None, "match_assertion_id": None,
                         "note": note})
    return oid


def add_alt_id(b, kind, eid, scheme, identifier, issuer):
    if identifier in (None, ""):
        return False
    return b.add("alternate_identifier", {"entity_kind": kind, "entity_id": eid, "scheme": scheme, "identifier": str(identifier),
                                          "issuer": issuer})


# (R5, batch 10/26, repository_373/316) KSSL ph_cacl2 / ph_kcl and NPDB PH_CACL2 share ph_sediment ('Sediment pH (water)') with the water pH of
# the same sample (0.5-0.6 units apart by method; told apart only by variable_as_given and the method). They take their own variable as soon as
# the vocabulary has it (requested: ph_cacl2, ph_kcl); until then they stay ph_sediment with the suspension named in variable_as_given.
SALT_PH = {"ph_cacl2": "ph_cacl2", "ph_kcl": "ph_kcl"}


def salt_ph_var(rn, col, var):
    code = SALT_PH.get((col or "").lower())
    return code if (code and var == "ph_sediment" and code in (getattr(rn, "vocab", None) or {}).get("variable", set())) else var


# ---- plausibility of loaded values: flag, never correct --------------------------------------------------------------
PERCENT_VARS = {"total_carbon", "total_organic_carbon", "total_nitrogen", "total_sulfur", "calcium_carbonate", "clay_fraction",
                "silt_fraction", "sand_fraction", "grain_size_class_fraction", "gravel_fraction", "organic_matter_content", "porosity"}
DENSITY_VARS = {"dry_bulk_density", "wet_bulk_density", "bulk_density_unspecified"}


def plausibility(var, x):
    """[(rule, text)] for a parsed value x; the value is always loaded as given."""
    out = []
    if x is None:
        return out
    if x < 0:
        out.append(("negative", "negative value"))
    if var in PERCENT_VARS and x > 100:
        out.append(("percent_gt_100", f"{x} exceeds 100 percent"))
    if var in DENSITY_VARS and x == 0:
        out.append(("density_zero", "a bulk density of 0 g/cm3 is not physically possible (placeholder or rounding)"))
    if var in DENSITY_VARS and x > 2.7:
        out.append(("density_gt_2.7", f"{x} g/cm3 exceeds the density of mineral grains (about 2.65 g/cm3)"))
    if var in ("ph_sediment",) and (x < 2 or x > 11):
        out.append(("ph_out_of_range", f"pH {x} outside 2-11"))
    return out


# ================================================================================================================
# identity: is a new pedon the same as one already in the database?
# ================================================================================================================
class Matcher:
    """Candidate matches of a new pedon against the sampling features already in the database (other sources): by a shared
    pedon id, or by coordinates plus horizon depths. It only proposes; the caller writes identity_assertion rows."""
    CELL = 0.05
    FINGERPRINT_VARS = ("total_carbon", "total_organic_carbon", "total_nitrogen", "clay_fraction", "silt_fraction", "sand_fraction")

    def __init__(self, con):
        self.con = con
        self.feat, self.grid, self.by_id = {}, defaultdict(list), defaultdict(set)
        self.exclude = set()
        self.cache = {}
        self.stats = Counter()
        for sf_id, label, typ, lat, lon, unc in con.execute(
                "SELECT f.sf_id, f.label_as_given, f.sf_type_code, COALESCE(f.lat, s.lat), COALESCE(f.lon, s.lon), "
                "COALESCE(f.location_uncertainty_m, s.location_uncertainty_m) FROM sampling_feature f JOIN site s ON s.site_id = f.site_id"):
            if lat is None or lon is None:
                continue
            self.feat[sf_id] = (lat, lon, unc if unc is not None else 0.0, label, typ)
            self.grid[self._cell(lat, lon)].append(sf_id)
            n = norm_id(label)
            if len(n) >= 6:
                self.by_id[n].add(sf_id)
        for eid, ident in con.execute("SELECT entity_id, identifier FROM alternate_identifier WHERE entity_kind='sampling_feature'"):
            n = norm_id(ident)
            if len(n) >= 6 and eid in self.feat:
                self.by_id[n].add(eid)
        for eid, label in con.execute("SELECT entity_id, label_as_given FROM occurrence WHERE entity_kind='sampling_feature' AND label_as_given IS NOT NULL"):
            n = norm_id(label)
            if len(n) >= 6 and eid in self.feat:
                self.by_id[n].add(eid)

    def _cell(self, lat, lon):
        return (int(math.floor(lat / self.CELL)), int(math.floor(lon / self.CELL)))

    def exclude_source(self, source_id):
        for (eid,) in self.con.execute("SELECT entity_id FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", (source_id,)):
            self.exclude.add(eid)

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
        if sf_id in self.cache:
            return self.cache[sf_id]
        out = []
        f = {"m": 100.0, "cm": 1.0, "mm": 0.1}
        for top, bot, val, unit, sid in self.con.execute(
                "SELECT p.top, p.bottom, p.value, p.unit, s.sample_id FROM position p JOIN sample s ON s.sample_id = p.sample_id "
                "WHERE s.sf_id = ? AND p.axis = 'depth_below_surface'", (sf_id,)):
            k = f.get(unit)
            if k and (top is not None or bot is not None):
                out.append((None if top is None else top * k, None if bot is None else bot * k, sid, None))
        for top, bot, val, unit, iid in self.con.execute(
                "SELECT p.top, p.bottom, p.value, p.unit, i.interval_id FROM position p JOIN interval i ON i.interval_id = p.interval_id "
                "WHERE i.sf_id = ? AND p.axis = 'depth_below_surface'", (sf_id,)):
            k = f.get(unit)
            if k and (top is not None or bot is not None):
                out.append((None if top is None else top * k, None if bot is None else bot * k, None, iid))
        self.cache[sf_id] = out
        return out

    def values_of(self, sample_ids):
        if not sample_ids:
            return {}
        out = defaultdict(dict)
        ph = ",".join("?" * len(self.FINGERPRINT_VARS))
        for i in range(0, len(sample_ids), 400):
            part = sample_ids[i:i + 400]
            for sid, var, x in self.con.execute(
                    f"SELECT sample_id, variable_code, value_num FROM measurement WHERE sample_id IN ({','.join('?' * len(part))}) "
                    f"AND variable_code IN ({ph}) AND statistic='value' AND value_num IS NOT NULL", [*part, *self.FINGERPRINT_VARS]):
                out[sid].setdefault(var, x)
        return out

    def propose(self, new):
        """new = {sf_id, lat, lon, unc, ids: [pedon ids], horizons: [(top_cm, bottom_cm, sample_id)], values: {sample_id: {var: x}}}.
        Returns [{sf_id, confidence, evidence, conflict, pairs: [(new_sample, old_sample, new_h, old_h, fp_text)]}], best first."""
        cands = {}
        for raw in new["ids"]:
            n = norm_id(raw)
            if len(n) >= 6:
                for sf in self.by_id.get(n, ()):
                    if sf not in self.exclude:
                        cands.setdefault(sf, {})["id"] = raw
        spatial_ok = new["unc"] is not None and new["unc"] <= MAX_MATCH_UNC_M
        if spatial_ok:
            for sf in set(self._near(new["lat"], new["lon"], MAX_MATCH_UNC_M)):
                if sf in self.exclude:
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
                ev.append(f"pedon_id_match:{c['id']}")
            ev.append(f"coordinates_within_combined_uncertainty:{dist:.0f}_m_of_{tol_u:.0f}_m" if loc_ok
                      else f"coordinates_{dist:.0f}_m_apart_beyond_combined_uncertainty_{tol_u:.0f}_m")
            if pairs:
                ev.append(f"horizon_depth_intervals_match_within_{DEPTH_TOL_CM:g}_cm:{len(pairs)}_of_{n_new}_new_and_{n_old}_existing")
            if n_agree:
                ev.append(f"value_fingerprint_agrees:{n_agree}_values")
            conflict = []
            if "id" in c and not loc_ok:
                conflict.append(f"same pedon id but the coordinates are {dist:.0f} m apart (combined uncertainty {tol_u:.0f} m)")
            if old and not pairs and loc_ok:
                conflict.append(f"no horizon boundary agrees within {DEPTH_TOL_CM:g} cm ({n_new} new, {n_old} existing horizons)")
            if n_differ:
                conflict.append(f"{n_differ} compared values differ")
            conf = None
            if "id" in c and loc_ok and (depth_ok or not old):
                conf = "certain"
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
                            "fingerprint": fp, "dist": dist})
        rank = {"certain": 0, "probable": 1, "possible": 2}
        out.sort(key=lambda x: (rank[x["confidence"]], x["dist"]))
        self.stats["pedons_examined"] += 1
        return out[:3]


def identity_rows(rn, b, comp, new, props):
    """Write the identity_assertion rows (pedon level, and horizon level for pedons asserted probable or certain)."""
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
                                             "a_id": nsid, "b_id": osid, "relation": "same_as", "confidence": "probable",
                                             "evidence": jdump(ev), "conflict_note": ("compared values differ: " + "+".join(fp[1])) if fp and fp[1] else None,
                                             "asserted_by": RAISED_BY, "asserted_on": TODAY})
                rn.identity[comp]["sample_same_as_probable"] += 1
    return n


# ================================================================================================================
# 1. USDA-NRCS NCSS Soil Characterization Database (KSSL Lab Data Mart)
# ================================================================================================================
KSSL_FILE = "NCSSLabDataMartSQLite.sqlite3"
KSSL_BASE_NOTE = ("KSSL reports all results on the <2 mm basis and on an oven-dry (110 C) weight or volume basis unless a method says "
                  "otherwise (SSIR 42 v6 p.72, 'Sample Weight Base for Reporting Data', methods 2C and 2D)")
KSSL_STATES_NOTE = ("the source's state_key is kept as given; for pedons sampled in Canada it can name a province far from the "
                    "coordinates (observed: Prince Edward Island for pedons at 73-76 N)")
KSSL_COUNTRY_ISO = {"united states": "US", "canada": "CA", "russia": "RU", "russian federation": "RU", "greenland": "GL",
                    "svalbard": "SJ", "norway": "NO", "sweden": "SE", "finland": "FI", "iceland": "IS", "mongolia": "MN",
                    "china": "CN", "japan": "JP", "kazakhstan": "KZ", "denmark": "DK", "antarctica": "AQ", "peru": "PE",
                    "chile": "CL", "argentina": "AR", "switzerland": "CH", "austria": "AT", "italy": "IT", "france": "FR",
                    "united kingdom": "GB", "germany": "DE", "poland": "PL", "ukraine": "UA", "mexico": "MX", "nepal": "NP"}
FROZEN_TEXT = re.compile(r"permafrost|permanently frozen|\bfrozen\b", re.I)

# (table, column, variable, unit as the source states it, label, method column (base name) or None, derived, derivation)
KSSL_MAP = [
    ("chem", "total_carbon_ncs", "total_carbon", "% wt",
     "total carbon (organic + inorganic) by dry combustion, NCS analyser; percent of the <2 mm fraction, oven-dry", "total_carbon_ncs", 0, None),
    ("chem", "total_nitrogen_ncs", "total_nitrogen", "% wt",
     "total nitrogen by dry combustion, NCS analyser; percent of the <2 mm fraction, oven-dry", "total_nitrogen_ncs", 0, None),
    ("chem", "total_sulfur_ncs", "total_sulfur", "% wt",
     "total sulfur by dry combustion, NCS analyser; gravimetric percent on a <2 mm base (LDM description), oven-dry", "total_sulfur_ncs", 0, None),
    ("chem", "organic_carbon_walkley_black", "total_organic_carbon", "% wt",
     "organic carbon by Walkley-Black wet oxidation (not dry combustion); percent of the <2 mm fraction, oven-dry",
     "oc_walkley_black", 0, None),
    ("chem", "estimated_organic_carbon", "total_organic_carbon", "% wt",
     "estimated organic carbon (KSSL calculated analyte); percent of the <2 mm fraction, oven-dry", None, 1,
     "KSSL calculated analyte, not measured: lab_analyte lists the algorithm 'c_tot_ncs - .12 * caco3' for the S-prep variant "
     "(analyte_code eoctotc_d-1_S, <2 mm base); other variants of the analyte say 'to be added'"),
    ("chem", "ph_h2o", "ph_sediment", "pH", "pH of a 1:1 soil:water suspension (<2 mm)", "ph_h2o", 0, None),
    ("chem", "ph_cacl2", "ph_sediment", "pH", "pH of a 1:2 soil:0.01 M CaCl2 suspension (<2 mm)", "ph_cacl2", 0, None),
    ("chem", "ph_kcl", "ph_sediment", "pH", "pH of a 1:1 soil:1 N KCl suspension (<2 mm)", "ph_kcl", 0, None),
    ("chem", "caco3_lt_2_mm", "calcium_carbonate", "% wt",
     "carbonate as CaCO3 equivalent by CO2 evolution after acid treatment; gravimetric percent on a <2 mm base, oven-dry", "caco3_lt_2_mm", 0, None),
    ("phys", "clay_total", "clay_fraction", "% wt",
     "total clay <0.002 mm; gravimetric percent of the <2 mm fraction (oven-dry, pipette/PSDA)", "particle_size", 0, None),
    ("phys", "silt_total", "silt_fraction", "% wt",
     "total silt 0.002-0.05 mm; gravimetric percent of the <2 mm fraction (oven-dry)", "particle_size", 0, None),
    ("phys", "sand_total", "sand_fraction", "% wt",
     "total sand 0.05-2 mm; gravimetric percent of the <2 mm fraction (oven-dry)", "particle_size", 0, None),
    ("phys", "clay_fine", "grain_size_class_fraction", "% wt",
     "fine clay <0.0002 mm (class limits as stated by the LDM); gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "silt_fine", "grain_size_class_fraction", "% wt",
     "fine silt 0.002-0.02 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "silt_coarse", "grain_size_class_fraction", "% wt",
     "coarse silt 0.02-0.05 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "sand_very_fine", "grain_size_class_fraction", "% wt",
     "very fine sand 0.05-0.10 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "sand_fine", "grain_size_class_fraction", "% wt",
     "fine sand 0.10-0.25 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "sand_medium", "grain_size_class_fraction", "% wt",
     "medium sand 0.25-0.50 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "sand_coarse", "grain_size_class_fraction", "% wt",
     "coarse sand 0.5-1.0 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "sand_very_coarse", "grain_size_class_fraction", "% wt",
     "very coarse sand 1.0-2.0 mm; gravimetric percent of the <2 mm fraction", "particle_size", 0, None),
    ("phys", "total_frag_wt_pct_gt_2_mm_ws", "gravel_fraction", "% wt",
     "fragments >2 mm: best estimate of the total horizon fragment weight, percent on a whole-soil, oven-dry weight basis "
     "(LDM description; SSIR 42 v6 'the total >2-mm fraction is reported on a whole-soil, oven-dry weight percentage base')", None, 0, None),
    ("phys", "bulk_density_field_moist", "dry_bulk_density", "g/cc",
     "bulk density, field state (Dbf): oven-dry mass of the <2 mm fraction per volume at the field-sampled water state "
     "(SSIR 42 v6 p.167: the subscript names the water state at which the volume was measured); whether the sample was frozen when its "
     "volume was taken is not stated", "bulk_density_field_moist", 0, None),
    ("phys", "bulk_density_third_bar", "bulk_density_unspecified", "g/cc",
     "bulk density at 33 kPa (Db33): oven-dry mass of the <2 mm fraction per volume at 33 kPa water tension, NOT the field volume "
     "(LDM description; SSIR 42 v6 p.167)", "bulk_density_third_bar", 0, None),
    ("phys", "bulk_density_oven_dry", "bulk_density_unspecified", "g/cc",
     "bulk density, oven-dry (DbOD): oven-dry mass of the <2 mm fraction per oven-dry clod volume excluding desiccation cracks, NOT "
     "the field volume (LDM description; SSIR 42 v6 p.167)", "bulk_density_oven_dry", 0, None),
    ("phys", "bulk_density_tenth_bar", "bulk_density_unspecified", "g/cc",
     "bulk density at 10 kPa: oven-dry mass of the <2 mm fraction per volume at 10 kPa water tension, NOT the field volume (LDM description)",
     "bulk_density_tenth_bar", 0, None),
    ("phys", "particle_density_less_than_2mm", "grain_density", "g/cc",
     "particle density of the <2 mm fraction (also known as specific gravity, LDM description); g per cubic centimetre of particles",
     "particle_density_lt_2mm", 0, None),
    ("phys", "atterberg_liquid_limit", "liquid_limit", "% H2O",
     "Atterberg liquid limit (ASTM D 4318): gravimetric percent water content on a <0.4 mm base; the LDM says values below 14 cannot "
     "be measured and are stored as 0 (non-plastic)", "atterberg_liquid_limit", 0, None),
    ("phys", "plastic_limit", "plastic_limit", "% H2O",
     "Atterberg plastic limit: water content on a dry-weight basis at the change between the semisolid and plastic states",
     "plastic_limit", 0, None),
    ("phys", "estimated_organic_matter", "organic_matter_content", "% wt",
     "estimated organic matter based on total C (KSSL calculated analyte); percent of the <2 mm fraction", None, 1,
     "KSSL calculated analyte, not measured: lab_analyte lists '(c_tot_ncs - .12 * caco3) * 1.724' (analyte_code eom_d-1_S, <2 mm base)"),
]
PSD_VARS = {"clay_fraction", "silt_fraction", "sand_fraction", "grain_size_class_fraction"}
KSSL_KEYCOLS = {"objectid", "layerkey", "labsampnum", "resultsourcekey"}
KSSL_METHOD_VOCAB = ((r"\bpH\b", "potentiometric_ph"), (r"^Total (Carbon|Nitrogen|Sulfur)(?!.*Kjeldahl)", "elemental_analysis_combustion"),
                     (r"^Bulk Density", "bulk_density_mass_volume"))      # by procedure name: the old and new KSSL code schemes differ
KSSL_LAYER_COLS = ("layer_key", "labsampnum", "pedon_key", "site_key", "layer_sequence", "layer_type", "layer_field_label_1",
                   "layer_field_label_2", "layer_field_label_3", "hzn_top", "hzn_bot", "hzn_desgn_old", "hzn_desgn", "hzn_master",
                   "hzn_desgn_other", "non_hzn_desgn", "texture_description")


class LDM:
    """Read-only view of the Lab Data Mart SQLite file with tolerant table and column names: the file names some tables with a _vw
    suffix and spells some column names out where the LDM metadata truncates them (e.g. fe_dithionite_citrate_extractable)."""

    def __init__(self, path):
        self.path = Path(path)
        self.con = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro&immutable=1", uri=True)
        self.con.text_factory = lambda b: b.decode("utf-8", "replace")
        self.tables = {}
        for (name,) in self.con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')"):
            self.tables.setdefault(norm_name(name), name)
        self._cols = {}

    def table(self, *alts):
        for a in alts:
            if norm_name(a) in self.tables:
                return self.tables[norm_name(a)]
        return None

    def columns(self, tname):
        if tname not in self._cols:
            self._cols[tname] = {}
            for r in self.con.execute(f'PRAGMA table_info("{tname}")'):
                self._cols[tname].setdefault(re.sub(r"[^a-z0-9]", "", r[1].lower()), r[1])
        return self._cols[tname]

    def col(self, tname, *alts):
        if not tname:
            return None
        cols = self.columns(tname)
        for a in alts:
            k = re.sub(r"[^a-z0-9]", "", a.lower())
            if k in cols:
                return cols[k]
        return None

    def need(self, tname, *alts):
        c = self.col(tname, *alts)
        if not c:
            raise RuntimeError(f"{tname}: column {alts[0]} not found; columns: {sorted(self.columns(tname).values())}")
        return c

    def method_col(self, tname, base):
        """The column holding the method code of `base` (spelled _method, _methd, _metho ... in different places)."""
        if not base or not tname:
            return None
        b = re.sub(r"[^a-z0-9]", "", base.lower())
        cols = self.columns(tname)
        for suf in ("method", "methd", "metho", "meth", "met"):
            if b + suf in cols:
                return cols[b + suf]
        hit = [v for k, v in cols.items() if k.startswith(b) and "meth" in k[len(b):] and len(k) - len(b) <= 8]
        return hit[0] if len(hit) == 1 else None

    def iterate(self, tname, cols=None):
        """Yield dicts of the rows (all columns, or the named actual columns)."""
        sel = ", ".join(f'"{c}"' for c in cols) if cols else "*"
        cur = self.con.execute(f'SELECT {sel} FROM "{tname}"')
        names = [d[0] for d in cur.description]
        for row in cur:
            yield dict(zip(names, row))

    def iterate_where(self, tname, keycol, keys, altcol=None, altkeys=None):
        """Dict rows whose keycol value is in keys (or, when keycol is empty, whose altcol value is in altkeys). One pass, no dict
        is built for the other rows."""
        cur = self.con.execute(f'SELECT * FROM "{tname}"')
        names = [d[0] for d in cur.description]
        ki = names.index(keycol) if keycol else None
        ai = names.index(altcol) if altcol else None
        for row in cur:
            hit = ki is not None and row[ki] in keys
            if not hit and (ki is None or row[ki] is None) and ai is not None and altkeys is not None:
                hit = row[ai] in altkeys
            if hit:
                yield dict(zip(names, row))

    def count(self, tname):
        return self.con.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]


def suffix_f(desgn):
    """True when a horizon designation carries the Soil Survey Manual suffix f (frozen soil or water: permanent ice) or ff (dry
    permafrost). The designation is split at '/' (mixed horizons); letters after the capital master letters are suffixes; a
    lower-case 'wf' is a layer of ice."""
    if not desgn:
        return False
    for comp in str(desgn).split("/"):
        c = re.sub(r"[0-9']+", "", comp.strip())
        m = re.match(r"^([A-Z]{1,3}|[a-z](?=f))([a-z]*)$", c)
        if m and "f" in m.group(2):
            return True
    return False


def kssl_material(desgn, master, texture):
    """(material_type_code, rule): organic horizon designation or peat/muck texture -> MAT_ORG; a W (water/ice) layer -> MAT_ICE."""
    comps = [re.sub(r"^\d+", "", c.strip()) for c in (desgn or "").split("/") if c.strip()]
    soil = [c for c in comps if not re.match(r"^[Ww][a-z]*$", c)]
    if comps and not soil:
        return "MAT_ICE", "the whole designation is a W (water / ice) layer"
    first = soil[0] if soil else ""
    mas = (master or "").strip()
    if first[:1] == "O" or (mas == "O" and not soil):
        return "MAT_ORG", "organic master horizon O in the designation" + ("; an ice component (W) of the mixed designation is not the sample" if len(soil) < len(comps) else "")
    if texture and re.search(r"\b(peat|muck|mucky peat|highly decomposed plant material|slightly decomposed plant material|moderately decomposed plant material)\b", texture, re.I):
        return "MAT_ORG", "layer texture names peat or muck"
    return "MAT_SED", "default: mineral soil material (no organic designation, texture not peat or muck)" +         ("; an ice component (W) of the mixed designation is not the sample" if len(soil) < len(comps) else "")


def kssl_dms(srow, s_cols):
    """(lat, lon, half-cell radius m, text) from the degree / minute / second fields of lab_site, or None."""
    def g(*alts):
        for a in alts:
            k = s_cols.get(re.sub(r"[^a-z0-9]", "", a.lower()))
            if k and srow.get(k) not in (None, ""):
                return srow[k]
        return None
    ld_, lm, ls = g("latitude_degrees", "latitudedegrees"), g("latitude_minutes", "latitudeminutes"), g("latitude_seconds", "latitudeseconds")
    od, om, os_ = g("longitude_degrees", "longitudedegrees"), g("longitude_minutes", "longitudeminutes"), g("longitude_seconds", "longitudeseconds")
    if ld_ is None or od is None:
        return None
    ldir = str(g("latitude_direction", "latdir") or "N").strip().upper()[:1]
    odir = str(g("longitude_direction", "longdir") or "E").strip().upper()[:1]
    try:
        lat = abs(float(ld_)) + float(lm or 0) / 60.0 + float(ls or 0) / 3600.0
        lon = abs(float(od)) + float(om or 0) / 60.0 + float(os_ or 0) / 3600.0
    except ValueError:
        return None
    lat, lon = (-lat if ldir == "S" else lat), (-lon if odir == "W" else lon)
    dec = lambda x: len(fmt_num(x).split(".")[1]) if x is not None and "." in fmt_num(x) else 0
    if ls is not None and os_ is not None:
        dlat, dlon, kind = 10.0 ** -dec(ls) / 3600.0, 10.0 ** -dec(os_) / 3600.0, "seconds given"
    elif lm is not None and om is not None:
        dlat = dlon = 1.0 / 60.0
        kind = "minutes given, seconds not"
    else:
        dlat = dlon = 1.0
        kind = "degrees given, minutes not"
    text = f"{kind}: lat {fmt_num(ld_)} deg {fmt_num(lm) or '-'} min {fmt_num(ls) or '-'} sec {ldir}, lon {fmt_num(od)} deg {fmt_num(om) or '-'} min {fmt_num(os_) or '-'} sec {odir}"
    return lat, lon, half_cell_radius_m(lat, dlat, dlon), text


def kssl_location(e, s, s_cols, comb_cols, C):
    """Honest location of a KSSL pedon: the standardized coordinates of lab_site (labelled WGS 84 by the data steward) else the NASIS
    coordinates of lab_combine_nasis_ncss. The radius is the precision of the recorded coordinates (seconds / minutes of the lab_site
    DMS fields, else the decimals); where both coordinate sets exist and disagree by more than that, the disagreement is the radius
    (datum shift or entry error: inferred_from_conflicting_sources). None when the pedon has no usable coordinates (the NCSS standard
    says they may be withheld)."""
    def gs(*alts):
        if not s:
            return None
        for a in alts:
            k = s_cols.get(re.sub(r"[^a-z0-9]", "", a.lower()))
            if k and s.get(k) not in (None, ""):
                return s[k]
        return None

    def gc(*alts):
        for a in alts:
            k = comb_cols.get(re.sub(r"[^a-z0-9]", "", a.lower()))
            if k and e.get(k) not in (None, ""):
                return e[k]
        return None

    def pair(a, b):
        x, y = fnum(a), fnum(b)
        return (x, y) if x is not None and y is not None and -90 <= x <= 90 and -180 <= y <= 180 and not (x == 0 and y == 0) else None
    sla, slo = gs("latitude_std_decimal_degrees", "latitudestddecimaldegrees"), gs("longitude_std_decimal_degrees", "longitudestddecimaldegrees")
    nla, nlo = gc("latitude_decimal_degrees"), gc("longitude_decimal_degrees")
    std, nas = pair(sla, slo), pair(nla, nlo)
    dms = kssl_dms(s, s_cols) if s else None
    if dms and not (-90 <= dms[0] <= 90 and -180 <= dms[1] <= 180):
        dms = None
    prim = std or nas or ((dms[0], dms[1]) if dms else None)
    if not prim:
        return None
    lat, lon = prim
    if std:
        src_txt = "standardized coordinates of lab_site (latitude/longitude_std_decimal_degrees)"
        raw = (fmt_num(sla), fmt_num(slo))
    elif nas:
        src_txt = "NASIS coordinates of lab_combine_nasis_ncss (latitude/longitude_decimal_degrees): no standardized pair in the file"
        raw = (fmt_num(nla), fmt_num(nlo))
    else:
        src_txt = "degrees / minutes / seconds of lab_site converted to decimals by this adapter: no decimal pair in the file"
        raw = (repr(round(lat, 7)), repr(round(lon, 7)))
    r_dec = implied_radius_m(raw[0], raw[1], lat)               # what the stored decimals allow (a float drops trailing zeros)
    r_p, dms_note = (max(dms[2], r_dec), dms[3]) if dms else (r_dec, None)
    r_p = max(r_p, 10.0)
    dist = parse.haversine_m(std[0], std[1], nas[0], nas[1]) if std and nas else None
    notes = []
    if dist is not None and dist > r_p:
        unc, basis = round(dist, 1), "inferred_from_conflicting_sources"
        acc = "uncertainty_unknown" if dist > 5000 else accuracy_class(unc)
        notes.append(f"the standardized coordinates and the NASIS coordinates of this pedon are {dist:.0f} m apart (recorded precision "
                     f"{r_p:.0f} m): the radius is that distance (a datum shift or an entry error)")
        C.flags["coordinate_sets_disagree_over_precision"] += 1
        if dist > 5000:
            C.flags["coordinate_sets_disagree_over_5_km"] += 1
    else:
        unc, basis = round(r_p, 1), "inferred_from_decimal_precision"
        acc = accuracy_class(unc)
    datum = gs("horizontal_datum_name", "horizdatnm")
    crs = ("decimal degrees; " + src_txt + ", described by the NCSS data steward as WGS 84 'standard' coordinates; datum recorded for the "
           f"site: {datum if datum else 'not recorded (the steward assumes NAD 27 before 1990 and WGS 84 after 1995, not verified per pedon)'}")
    if nas and std:
        crs += f"; NASIS coordinates as recorded: {fmt_num(nla)} {fmt_num(nlo)}"
    if dms_note:
        crs += f"; lab_site DMS ({dms_note})"
    return {"lat": lat, "lon": lon, "unc": unc, "basis": basis, "acc": acc, "coords": f"{raw[0]} {raw[1]}", "crs": crs, "notes": notes,
            "raw": raw, "dist_between_sets_m": dist, "datum": datum, "dms": dms_note}


def kssl_area_maps(ld):
    t = ld.table("labarea")
    areas = {}
    if t:
        ck = {k: ld.col(t, k) for k in ("area_key", "area_type", "area_code", "area_name", "parent_area_key")}
        for r in ld.iterate(t, [v for v in ck.values() if v]):
            if ck["area_key"]:
                areas[r[ck["area_key"]]] = (r.get(ck["area_type"]), r.get(ck["area_code"]), r.get(ck["area_name"]), r.get(ck["parent_area_key"]))
    return areas


def kssl_method_info(ld):
    """KSSL method code -> procedure names, requested analyte names, SSIR references, source systems (lab_method_code)."""
    t = ld.table("labmethodcode")
    out = {}
    if not t:
        return out
    cc = {k: ld.col(t, k) for k in ("proced_code", "proced_name", "requested_anal_name", "proced_desc", "source_system_name")}
    if not cc["proced_code"]:
        return out
    for r in ld.iterate(t, [v for v in cc.values() if v]):
        code = sval(r.get(cc["proced_code"]))
        if not code:
            continue
        e = out.setdefault(code, {"names": [], "analytes": [], "refs": [], "systems": []})
        for key, col in (("names", "proced_name"), ("analytes", "requested_anal_name"), ("refs", "proced_desc"), ("systems", "source_system_name")):
            v = sval(r.get(cc[col])) if cc[col] else None
            if v and v not in e[key]:
                e[key].append(v)
    return out


def kssl_method(b, K, code, col):
    """Method row of a KSSL method code, with the procedure name and SSIR 42 page of lab_method_code; added to the bundle."""
    row = K["meth_rows"].get(code)
    if row is None:
        info = K["method_info"].get(code)
        name = (info["names"][0] if info and info["names"] else None) or f"KSSL method code {code}"
        vocab = next((v for rx, v in KSSL_METHOD_VOCAB if info and info["names"] and re.search(rx, info["names"][0], re.I)), None)
        if info:
            desc = (f"KSSL method code {code}: requested analyte {'; '.join(info['analytes'][:3])}; procedure {'; '.join(info['names'][:3])}; "
                    f"reference {'; '.join(info['refs'][:3])}; laboratories using the code (lab_method_code.source_system_name): "
                    f"{'; '.join(info['systems'][:12])}. The database does not say which laboratory ran an individual analysis.")
        else:
            desc = f"KSSL method code {code} as given in column {col}; no entry for the code in lab_method_code"
        row = {"method_id": ids.stable("mth", "soils", K["src"], f"kssl:{code}"), "method_code": vocab, "name_as_given": name[:500],
               "instrument": None, "standard_ref": f"KSSL method code {code}; {(info['refs'][0] if info and info['refs'] else SSIR42)}"[:500],
               "description": desc[:1500], "source_id": K["src"]}
        K["meth_rows"][code] = row
    b.add("method", row)
    return row["method_id"]


def kssl(rn):
    C = rn.ctx("kssl")
    path = RAW / "kssl" / KSSL_FILE
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: run hpc/fetch_soils.py first")
    ld = LDM(path)
    t_comb, t_layer = ld.table("labcombinenasisncss"), ld.table("lablayer")
    if not (t_comb and t_layer):
        raise RuntimeError(f"required tables missing in {path.name}: lab_combine_nasis_ncss -> {t_comb}, lab_layer -> {t_layer}; "
                           f"tables found: {sorted(ld.tables.values())}")
    t_site, t_pedon, t_prep = ld.table("labsite"), ld.table("labpedon"), ld.table("labpreparation")
    res_tables = {"chem": ld.table("labchemicalproperties"), "phys": ld.table("labphysicalproperties"),
                  "calc": ld.table("labcalculationsincludingestimatesanddefaultvalues", "labcalculationsandestimates")}
    C.extra["tables_used"] = {"combine": t_comb, "layer": t_layer, "site": t_site, "pedon": t_pedon, **res_tables}
    comb_cols, s_cols = ld.columns(t_comb), (ld.columns(t_site) if t_site else {})
    k_ped = ld.need(t_comb, "pedon_key")
    k_site, k_state, k_country, k_county = (ld.col(t_comb, n) for n in ("site_key", "state_key", "country_key", "county_key"))
    k_ord = [ld.col(t_comb, f"{p}_taxorder") for p in ("corr", "SSL", "samp")]
    k_sub = [ld.col(t_comb, f"{p}_taxsubgrp") for p in ("corr", "SSL", "samp")]
    k_lat, k_lon = ld.col(t_comb, "latitude_decimal_degrees"), ld.col(t_comb, "longitude_decimal_degrees")
    areas = kssl_area_maps(ld)
    # ------------------------------------------------------------------ pass 1: pedons (selection columns only)
    ped = {}
    for r in ld.iterate(t_comb, [c for c in [k_ped, k_site, *k_ord, *k_sub, k_lat, k_lon, k_state] if c]):
        tax = [sval(r.get(c)) if c else None for c in k_ord]
        sub = [sval(r.get(c)) if c else None for c in k_sub]
        a = areas.get(r.get(k_state)) if k_state else None
        ped[r[k_ped]] = {"tax": tax, "gel": any(t and t.lower().startswith("gelisol") for t in tax),
                         "gelic_sub": any(x and re.search(r"gelic", x, re.I) for x in sub),
                         "alaska": bool(a and ((a[2] or "").strip().lower() == "alaska" or (a[1] or "").strip().upper() == "AK")),
                         "lat": fnum(r.get(k_lat)) if k_lat else None}
    C.read["pedons_in_file"] = len(ped)
    # ------------------------------------------------------------------ pass 2: layers of the candidate pedons
    kl = {n: ld.col(t_layer, n) for n in KSSL_LAYER_COLS}
    for must in ("layer_key", "pedon_key", "labsampnum"):
        if not kl[must]:
            raise RuntimeError(f"{t_layer}: column {must} not found; columns: {sorted(ld.columns(t_layer).values())}")
    cand = {pk for pk, p in ped.items() if p["gel"] or p["alaska"]}
    layers, f_ped, text_ped, n_layers = defaultdict(list), set(), set(), 0
    for r in ld.iterate(t_layer):
        n_layers += 1
        pk = r[kl["pedon_key"]]
        if pk not in cand:
            continue
        layers[pk].append(r)
        d1, d2 = (r.get(kl[n]) if kl[n] else None for n in ("hzn_desgn", "hzn_desgn_old"))
        if suffix_f(d1) or (not d1 and suffix_f(d2)):
            f_ped.add(pk)
        txt = " ".join(str(r.get(kl[n])) for n in ("texture_description", "non_hzn_desgn", "hzn_desgn_other", "layer_field_label_1") if kl[n] and r.get(kl[n]))
        if FROZEN_TEXT.search(txt):
            text_ped.add(pk)
    C.read["layers_in_file"] = n_layers
    # ------------------------------------------------------------------ selection
    reasons = {}
    for pk in cand:
        p, why = ped[pk], []
        if p["gel"]:
            why.append("gelisols_taxonomic_order")
        if p["alaska"] and pk in f_ped:
            why.append("alaska_horizon_suffix_f_or_ff")
        if p["alaska"] and pk in text_ped:
            why.append("alaska_layer_text_frozen_or_permafrost")
        if why:
            reasons[pk] = why
    sel = sorted(reasons)
    C.counts.update({"available_pedons": len(ped), "available_layers": n_layers,
                     "available_gelisols_any_classification_column": sum(1 for p in ped.values() if p["gel"]),
                     "available_alaska_pedons": sum(1 for p in ped.values() if p["alaska"]),
                     "available_alaska_pedons_with_f_or_ff_horizon": len({pk for pk in f_ped if ped[pk]["alaska"]}),
                     "available_alaska_pedons_with_frozen_text": len({pk for pk in text_ped if ped[pk]["alaska"]}),
                     "selected_pedons_before_location_checks": len(sel)})
    for pk in sel:
        for w in reasons[pk]:
            C.counts[f"selected_by:{w}"] += 1
    C.counts["not_selected_non_Gelisols_with_a_gelic_or_pergelic_name"] = sum(1 for pk, p in ped.items() if p["gelic_sub"] and pk not in reasons)
    C.counts["not_selected_Alaska_pedons_without_f_ff_or_frozen_text_and_not_Gelisol"] = sum(1 for pk, p in ped.items() if p["alaska"] and pk not in reasons)
    # ------------------------------------------------------------------ the full rows of the selected pedons: combine, site, pedon
    sel_set = set(sel)
    extras = {r[k_ped]: r for r in ld.iterate_where(t_comb, k_ped, sel_set)}
    site_keys = {extras[pk].get(k_site) for pk in sel if k_site and extras.get(pk)} - {None}
    sites, peds_row = {}, {}
    if t_site:
        ks = ld.need(t_site, "site_key")
        sites = {r[ks]: r for r in ld.iterate_where(t_site, ks, site_keys)}
    if t_pedon:
        kp = ld.need(t_pedon, "pedon_key")
        peds_row = {r[kp]: r for r in ld.iterate_where(t_pedon, kp, sel_set)}
    # ------------------------------------------------------------------ result rows of the selected layers
    layer_of_key, layer_of_lab = {}, {}
    for pk in sel:
        for r in layers[pk]:
            layer_of_key[r[kl["layer_key"]]] = pk
            layer_of_lab[r[kl["labsampnum"]]] = r[kl["layer_key"]]
    results, res_cols, prep_col = {}, {}, {}
    for tk, tname in res_tables.items():
        results[tk] = defaultdict(list)
        if not tname:
            C.notes.append(f"result table '{tk}' not found in the file: its columns are not loaded")
            continue
        res_cols[tk] = ld.columns(tname)
        prep_col[tk] = ld.col(tname, "prep_code")
        kk, kb = ld.col(tname, "layer_key"), ld.col(tname, "labsampnum")
        if not kk and not kb:
            C.notes.append(f"{tname}: has neither a layer_key nor a labsampnum column, its rows cannot be linked to layers and are not loaded")
            continue
        n_sel = 0
        for r in ld.iterate_where(tname, kk, set(layer_of_key), kb, set(layer_of_lab)):
            lk = r.get(kk) if kk and r.get(kk) is not None else layer_of_lab.get(r.get(kb))
            results[tk][lk].append(r)
            n_sel += 1
        C.read[f"{tname}_rows_for_selected_layers"] = n_sel
    # ------------------------------------------------------------------ resolve the mapped columns once
    mapped, unresolved = [], []
    for tk, col, var, unit, label, mbase, derived, deriv in KSSL_MAP:
        tname = res_tables.get(tk)
        actual = ld.col(tname, col) if tname else None
        if not actual:
            unresolved.append(f"{tk}.{col}")
            continue
        var = salt_ph_var(rn, col, var)                                  # (R5) CaCl2 / KCl pH under their own code once the vocabulary has one
        mapped.append({"tk": tk, "tname": tname, "col": actual, "var": var, "unit": unit, "label": label,
                       "mcol": ld.method_col(tname, mbase) if mbase else None, "derived": derived, "deriv": deriv, "mbase": mbase})
    C.extra["mapped_columns_not_found_in_this_file"] = unresolved
    C.extra["mapped_columns_with_no_method_column_found"] = [m["col"] for m in mapped if m["mbase"] and not m["mcol"]]
    mapped_cols = {(m["tk"], m["col"].lower()) for m in mapped}
    mcols = {(m["tk"], m["mcol"].lower()) for m in mapped if m["mcol"]}
    t_an = ld.table("labanalyte")
    if t_an and ld.col(t_an, "column_name") and ld.col(t_an, "uom_abbrev"):
        au = {}
        ccn, cu, cb = ld.col(t_an, "column_name"), ld.col(t_an, "uom_abbrev"), ld.col(t_an, "analyte_size_frac_base")
        for r in ld.iterate(t_an, [c for c in (ccn, cu, cb) if c]):
            cn = sval(r.get(ccn))
            if cn:
                au.setdefault(cn.lower(), (sval(r.get(cu)), sval(r.get(cb)) if cb else None))
        C.extra["unit_check_against_lab_analyte"] = [{"column": m["col"], "our_unit": m["unit"], "lab_analyte_uom": au[m["col"].lower()][0],
                                                      "lab_analyte_size_fraction_base": au[m["col"].lower()][1]} for m in mapped if m["col"].lower() in au]
    else:
        C.extra["unit_check_against_lab_analyte"] = "lab_analyte.column_name / uom_abbrev not present in this file: units are the ones verified against the Soil Data Access lab_analyte table on 2026-10-13"
    # ------------------------------------------------------------------ source row
    mrow = manifest_row("kssl", KSSL_FILE) or {}
    got = str(mrow.get("retrieved_utc", TODAY))
    src = add_source(
        rn, "kssl", KSSL_SRC, None,
        "National Cooperative Soil Survey (NCSS) Soil Characterization Database, Kellogg Soil Survey Laboratory (KSSL) Lab Data Mart, "
        "USDA-NRCS National Soil Survey Center: permafrost-affected pedons (Gelisols, and Alaska pedons with frozen permafrost soil "
        f"horizons). SQLite snapshot retrieved {got[:10]}. http://ncsslabdatamart.sc.egov.usda.gov/", int(got[:4]), "US-Gov-public-domain",
        "US Government public information: the data.gov record gives the licence field https://www.usa.gov/publicdomain/label/1.0/ (US "
        "Government public domain label); NRCS asks users to cite 'National Cooperative Soil Survey, National Cooperative Soil Survey Soil "
        "Characterization Database, http://ncsslabdatamart.sc.egov.usda.gov/, Accessed <date>'. licence_code US-Gov-public-domain (added to "
        "the vocabulary 2026-10-29). NRCS does not warrant that the data "
        "are free of errors; the accuracy of the coordinates 'has not been quantified' (NCSS-SCD Data Content Standard, Dec 2025, p.10).",
        path,
        "Only permafrost-affected pedons are loaded: Gelisols (any of the corrected, SSL or sampled classification columns) and Alaska pedons "
        "with a permafrost horizon (suffix f / ff, Soil Survey Manual 2017 pp.100-101) or 'frozen' / 'permafrost' in the layer text; Southern "
        "Hemisphere pedons and pedons without coordinates are not loaded. Loaded per lab layer: horizon interval, sample, depths, and the "
        "measurements the vocabulary can hold (carbon, nitrogen, sulfur, pH, CaCO3, particle size, bulk density, Atterberg limits) with "
        "KSSL method codes; the other columns stay verbatim in occurrence.extra_as_given. Mass bases follow SSIR 42 v6 (<2 mm, oven-dry unless "
        "stated). The NCSS-SCD is rebuilt monthly: retrieval date and sha256 are in the fetch manifest.",
        handle="https://ncsslabdatamart.sc.egov.usda.gov/database_download.aspx", source_type="database", manifest_key=("kssl", KSSL_FILE),
        shape_note="(NCSS-SCD permafrost pedons)")
    C.extra["source_id"] = src
    if not src:
        C.notes.append("source bundle rejected: source not loaded")
        return
    C.notes += [KSSL_BASE_NOTE, KSSL_STATES_NOTE,
                "selection (task): Gelisols; Alaska pedons with horizon suffix f / ff or 'frozen' / 'permafrost' in the layer text; Gelisols north "
                "of 50 N are a subset of the first rule and counted separately. Gelisols of the Northern Hemisphere are loaded at any latitude "
                "(alpine Gelisols included); the 'gelisol_north_of_50N' reason in occurrence.extra_as_given lets the PI drop the others",
                "the NASIS morphological descriptions (free text such as 'permafrost' in horizon notes) are not part of the lab database and are "
                "not used: the text rule reads texture_description, non_hzn_desgn, hzn_desgn_other and layer_field_label_1 of lab_layer",
                "water-retention columns (water_retention_*: 6 to 1500 kPa and field state) are NOT loaded as water contents: they are values at a "
                "stated suction, not in-situ water contents, and the LDM column descriptions call them 'volumetric ... percentage of the whole "
                "soil' while the analyte unit is '% wt' and SSIR 42 method 3C defines gravimetric water content: the base is contradictory in the "
                "source. They stay verbatim in occurrence.extra_as_given",
                "bulk densities: only the field-state value (Dbf) is loaded as dry_bulk_density; Db33, DbOD and Db at 10 kPa are volumes at other "
                "water states and go to bulk_density_unspecified with the base in variable_as_given",
                "particle-size fractions of an all-zero clay/silt/sand triple (organic horizons) are not loaded: zero here means not determined",
                "liquid limit 0 is stored by the LDM for 'cannot be measured, below 14' (non-plastic): loaded as censored '<14', not as 0",
                "layer_type 'reporting layer' rows with no thickness are LIMS reporting rows, not samples: not loaded"]
    if not MATCH:
        C.notes.append("--no-match: no identity assertions written")
    # ------------------------------------------------------------------ prepare and build the bundles
    matcher = rn.matcher if MATCH else None
    if matcher:
        matcher.exclude_source(src)
    preps = {}
    if t_prep:
        cp, cm, co, cf = (ld.col(t_prep, n) for n in ("prep_code", "moisture_state", "orig_size_frac", "final_size_frac"))
        for r in ld.iterate(t_prep):
            preps.setdefault(sval(r.get(cp)), set()).add(str(sval(r.get(cm))))
    K = {"src": src, "ld": ld, "method_info": kssl_method_info(ld), "meth_rows": {}, "mapped": mapped, "mapped_cols": mapped_cols, "mcols": mcols,
         "kl": kl, "comb_cols": comb_cols, "s_cols": s_cols, "results": results, "res_cols": res_cols, "prep_col": prep_col, "areas": areas,
         "k": {"site": k_site, "state": k_state, "country": k_country, "county": k_county}, "res_tables": res_tables, "preps": preps,
         "t_pedon": t_pedon, "psd_cols": [ld.col(res_tables["phys"], n) for n in ("clay_total", "silt_total", "sand_total")] if res_tables["phys"] else [None] * 3}
    loadable = []
    for pk in sel:
        e = extras.get(pk) or {}
        s = sites.get(e.get(k_site)) if k_site else None
        loc = kssl_location(e, s, s_cols, comb_cols, C)
        if loc is None:
            C.skip("selected pedon", 1, "no usable coordinates (the NCSS standard says coordinates may be withheld)")
            C.counts["selected_pedons_without_coordinates"] += 1
        elif loc["lat"] < 0:
            C.skip("selected pedon", 1, "south of the equator (outside the Northern Hemisphere permafrost region of the database)")
            C.counts["selected_pedons_southern_hemisphere"] += 1
        else:
            if ped[pk]["gel"] and loc["lat"] > 50:                 # the task's third rule, on the final coordinates (a subset of the first rule)
                reasons[pk] = reasons[pk] + ["gelisol_north_of_50N"]
                C.counts["selected_by:gelisol_north_of_50N"] += 1
            loadable.append((pk, loc, e, s))
    C.read["pedons_selected_and_loadable"] = len(loadable)
    todo = lim(loadable)
    for ch in range(0, len(todo), CHUNK):
        part = todo[ch: ch + CHUNK]
        bn = f"kssl_pedons_{ch // CHUNK:04d}"
        b = Bundle(bn, f"NCSS-SCD permafrost-affected pedons {ch + 1}-{ch + len(part)}", "pedon_compilation",
                   ["built by hpc/soils_adapter.py", KSSL_BASE_NOTE, "samples = lab layers; intervals = their horizon rows; one sampling feature (pit) per pedon",
                    "coordinates: standardized WGS 84 pair of lab_site, radius from the recorded precision or from the disagreement with the NASIS pair",
                    "methods: KSSL method codes via lab_method_code; values as stored in the file"])
        news = [kssl_pedon(rn, b, C, K, pk, loc, e, s, peds_row.get(pk), layers[pk], reasons[pk]) for pk, loc, e, s in part]
        if matcher:
            for new in news:
                C.counts["identity_pedons_examined"] += 1
                props = matcher.propose(new)
                if props:
                    identity_rows(rn, b, "kssl", new, props)
        rn.load("kssl", bn, b)


def kssl_pedon(rn, b, C, K, pk, loc, e, s, prow, layer_rows, why):
    src, ld, kl, comb_cols, s_cols, res_cols, results = K["src"], K["ld"], K["kl"], K["comb_cols"], K["s_cols"], K["res_cols"], K["results"]
    def gv(*alts):
        for a in alts:
            k = comb_cols.get(re.sub(r"[^a-z0-9]", "", a.lower()))
            if k and e.get(k) not in (None, ""):
                return sval(e[k])
        return None
    upid, plab = gv("upedonid"), gv("pedlabsampnum")
    site_key = e.get(K["k"]["site"]) if K["k"]["site"] else None
    fid = ids.stable("sf", "kssl", pk)
    sid_ = ids.stable("site", "kssl", site_key if site_key is not None else f"pedon{pk}")
    areas = K["areas"]
    st = areas.get(e.get(K["k"]["state"])) if K["k"]["state"] else None
    ct = areas.get(e.get(K["k"]["country"])) if K["k"]["country"] else None
    cn = areas.get(e.get(K["k"]["county"])) if K["k"]["county"] else None
    country = KSSL_COUNTRY_ISO.get((ct[2] or "").strip().lower()) if ct else None
    region = ", ".join(x for x in ((st[2] if st else None), (cn[2] if cn else None)) if x) or None
    pcol = ld.col(K["t_pedon"], "observation_date") if K["t_pedon"] else None
    date_raw = gv("site_obsdate") or (sval(prow.get(pcol)) if prow and pcol else None)
    date = iso_date_any(date_raw)
    usite = sval(s.get(s_cols["usersiteid"])) if s and s_cols.get("usersiteid") else None
    name = upid or plab or f"NCSS pedon {pk}"
    tax = {"sampled_as": [gv(f"samp_tax{x}") for x in ("order", "suborder", "grtgroup", "subgrp")],
           "correlated_as": [gv(f"corr_tax{x}") for x in ("order", "suborder", "grtgroup", "subgrp")],
           "ssl_assigned": [gv(f"ssl_tax{x}") for x in ("order", "suborder", "grtgroup", "subgrp")]}
    taxtxt = "; ".join(f"{k}: {' / '.join(x for x in v if x) or '-'}" for k, v in tax.items())
    lat, lon = loc["lat"], loc["lon"]
    note = (f"NCSS-SCD pedon_key {pk}; user pedon id {upid}; lab pedon number {plab}; {taxtxt}; selected by: {', '.join(why)}. Depth zero = the "
            "ground surface at the top of the uppermost layer for pedons whose depths run from 0 downwards; some older pedons record their organic "
            "horizons as inverted ranges (top greater than bottom: heights above the mineral surface), which get no depth position here (flagged on "
            "the sample). Sampling device not stated by the database: feature type pit is the soil-pedon default. " + " ".join(loc["notes"]))
    add_site_sf(b, site_id=sid_, sf_id=fid, name=(usite or name), lat=lat, lon=lon, acc=loc["acc"], unc=loc["unc"], basis=loc["basis"],
                coords=loc["coords"], crs=loc["crs"], sf_type="pit", label=name, region=region, country=country,
                site_note=f"NCSS-SCD site_key {site_key}; user site id {usite}" + (f"; {KSSL_STATES_NOTE}" if st and st[2] else ""),
                date_start=date, depth_zero_ref="ground surface (top of the uppermost layer); organic horizons of some older pedons are recorded as heights above the mineral surface and carry no position row", note=note)
    C.expect["pedons"] += 1
    C.loaded.add(pk)
    loc_row = f"lab_combine_nasis_ncss: row pedon_key={pk}"
    extra = {k: v for k, v in e.items() if v not in (None, "")}
    extra.update({"psdb_selected_by": why, "psdb_coordinate_notes": loc["notes"],
                  "lab_site": {k: v for k, v in (s or {}).items() if v not in (None, "")},
                  "lab_pedon": {k: v for k, v in (prow or {}).items() if v not in (None, "")}})
    add_occurrence(b, src, "sampling_feature", fid, loc_row, label=name, lat=loc["raw"][0], lon=loc["raw"][1], date=date_raw, extra=extra)
    for scheme, val in (("kssl_pedon_key", pk), ("kssl_user_pedon_id", upid), ("kssl_pedlabsampnum", plab)):
        add_alt_id(b, "sampling_feature", fid, scheme, val, "USDA-NRCS KSSL")
    for w in why:
        C.counts[f"pedons_built_by:{w}"] += 1
    if st and st[2] and st[2].strip().lower() == "prince edward island" and not (45.5 <= lat <= 47.5 and -64.7 <= lon <= -61.8):
        b.qc("sampling_feature", fid, "coordinate_vs_state", f"the source names the state/province 'Prince Edward Island' but the coordinates are "
             f"{lat:.2f}, {lon:.2f}; coordinates and state kept as given")
        C.flags["coordinate_vs_state"] += 1
    if country == "US" and not (17 <= lat <= 72.5 and (lon <= -64 or lon >= 144)):
        b.qc("sampling_feature", fid, "coordinate_vs_country", f"country United States but the coordinates are {lat:.2f}, {lon:.2f}; kept as given")
        C.flags["coordinate_vs_country"] += 1
    horizons, values = [], {}
    seq = lambda r: (fnum(r.get(kl["layer_sequence"])) if kl["layer_sequence"] and fnum(r.get(kl["layer_sequence"])) is not None else 1e9, r[kl["layer_key"]])
    interval_cols = {kl[n] for n in ("layer_type", "layer_sequence", "layer_field_label_1", "layer_field_label_2", "layer_field_label_3",
                                     "hzn_desgn_old", "hzn_desgn_other", "non_hzn_desgn") if kl[n]}
    for L in sorted(layer_rows, key=seq):
        lk, lab = L[kl["layer_key"]], sval(L[kl["labsampnum"]])
        ltype = sval(L.get(kl["layer_type"])) if kl["layer_type"] else None
        top = fnum(L.get(kl["hzn_top"])) if kl["hzn_top"] else None
        bot = fnum(L.get(kl["hzn_bot"])) if kl["hzn_bot"] else None
        C.read["layers_of_selected_pedons"] += 1
        if (ltype or "").lower() == "reporting layer" and (top is None or bot is None or top == bot):
            C.skip("layer", 1, "reporting layer without thickness (a LIMS reporting row, not a sample)")
            continue
        desgn = sval(L.get(kl["hzn_desgn"])) if kl["hzn_desgn"] else None
        desgn_old = sval(L.get(kl["hzn_desgn_old"])) if kl["hzn_desgn_old"] else None
        master = sval(L.get(kl["hzn_master"])) if kl["hzn_master"] else None
        tex = sval(L.get(kl["texture_description"])) if kl["texture_description"] else None
        flab = [sval(L.get(kl[f"layer_field_label_{i}"])) for i in (1, 2, 3) if kl[f"layer_field_label_{i}"]]
        label_h = desgn or desgn_old or next((x for x in flab if x), None) or lab
        mat, rule = kssl_material(desgn or desgn_old, master, tex)
        has_f, txt_f = suffix_f(desgn or desgn_old), bool(tex and FROZEN_TEXT.search(tex))
        iid, sid = ids.stable("int", fid, "layer", lk), ids.stable("smp", fid, "layer", lk)
        loc_l = f"lab_layer: row layer_key={lk} labsampnum={lab}"
        why_f = ("designation carries the suffix f or ff (permafrost, Soil Survey Manual 2017)" if has_f else "") + \
                ("; " if has_f and txt_f else "") + ("layer text says frozen / permafrost" if txt_f else "")
        b.add("interval", {"interval_id": iid, "sf_id": fid, "interval_kind": "soil_horizon", "label_as_given": label_h,
                           "description_as_given": "; ".join(f"{k}={sval(v)}" for k, v in L.items() if sval(v) is not None and k in interval_cols) or None,
                           "texture_as_given": tex, "soil_horizon_as_given": desgn or desgn_old, "host_material_code": mat,
                           "frozen_state": "frozen" if (has_f or txt_f) else "unknown", "source_id": src, "source_locator": loc_l,
                           "note": (why_f + "; " if why_f else "") + "layers not marked frozen are 'unknown': the database does not say whether a horizon was frozen when sampled"})
        C.expect["intervals"] += 1
        pcodes = sorted({c for tk in ("chem", "phys", "calc") if K["prep_col"].get(tk) for r_ in results[tk].get(lk, [])
                         for c in [sval(r_.get(K["prep_col"][tk]))] if c})
        prep_txt = ("prep_code " + ", ".join(pcodes) + " (lab_preparation moisture state: " + ", ".join(sorted({x for c in pcodes for x in K["preps"].get(c, ())})) + "; "
                    "size fractions as listed in lab_preparation)") if pcodes else None
        b.add("sample", {"sample_id": sid, "label": lab, "sf_id": fid, "interval_id": iid, "sample_kind": "field_sample", "material_type_code": mat,
                         "material_as_given": tex, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                         "preparation_as_given": prep_txt, "collection_date": date,
                         "note": f"material: {rule} (adapter rule); layer_type={ltype}; one lab layer = one sample (labsampnum {lab}); the layer is a "
                                 "horizon or a depth increment as described in lab_layer"})
        C.expect["samples"] += 1
        occ = ids.stable("occ", "sample", sid, src, loc_l)
        add_alt_id(b, "sample", sid, "kssl_labsampnum", lab, "USDA-NRCS KSSL")
        add_alt_id(b, "sample", sid, "kssl_layer_key", lk, "USDA-NRCS KSSL")
        add_depth(b, src, interval_id=iid, top=top, bottom=bot)
        if add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
            C.counts["position_rows_loaded"] += 2
        elif top is not None and bot is not None:
            b.qc("sample", sid, "position_order", f"hzn_top {fmt_num(top)} > hzn_bot {fmt_num(bot)} (cm, as given): no position row loaded; for organic "
                 "horizons this is often a height above the mineral surface; both values are in the occurrence extra_as_given")
            C.flags["depth_top_gt_bottom"] += 1
        horizons.append((top, bot, sid))
        # ---- measurements
        extra_l = {"lab_layer": {k: v for k, v in L.items() if v not in (None, "")}}
        tri = []
        for r_ in results["phys"].get(lk, [])[:1]:
            tri = [fnum(r_.get(c)) if c else None for c in K["psd_cols"]]
        psd_zero = len(tri) == 3 and all(x is not None for x in tri) and sum(tri) == 0
        vals = {}
        for m in K["mapped"]:
            for n_r, r_ in enumerate(results[m["tk"]].get(lk, [])):
                raw_v = r_.get(m["col"])
                if raw_v is None or (isinstance(raw_v, str) and not raw_v.strip()):
                    continue
                raw = fmt_num(raw_v)
                if psd_zero and m["var"] in PSD_VARS:
                    C.counts["psd_all_zero_values_not_loaded"] += 1
                    extra_l.setdefault(m["tk"], {})[m["col"]] = raw_v
                    continue
                x = fnum(raw)
                if x is None and not re.match(r"^[<>]", raw):
                    C.counts[f"non_numeric_value_not_loaded:{m['col']}"] += 1
                    extra_l.setdefault(m["tk"], {})[m["col"]] = raw_v
                    continue
                code = sval(r_.get(m["mcol"])) if m["mcol"] else None
                mid = kssl_method(b, K, code, m["col"]) if code else None
                if not code:
                    C.counts["measurements_without_a_method_code"] += 1
                flags, censor, extra_note, vcode = plausibility(m["var"], x), None, [], None
                if m["col"].lower() == "atterberg_liquid_limit" and x == 0:
                    censor, flags = ("lt", 14.0), []
                    extra_note = ["stored as 0 by the LDM for 'below 14, cannot be measured' (non-plastic): censored '<14' here"]
                    C.counts["liquid_limit_zero_loaded_as_censored_lt_14"] += 1
                elif m["col"].lower() == "plastic_limit" and (x == 999 or sval(r_.get("atterberg_plasticity_index")) == "NP"):
                    # audit 2026-10-16 (F10): 999 is the LDM code for non-plastic; all 1717 rows with 999 (and one with 992) have
                    # atterberg_plasticity_index 'NP'. No value; value_as_given keeps the cell.
                    vcode, flags = "NP (non-plastic)", []
                    extra_note = [f"plastic_limit {raw} is the Lab Data Mart code for non-plastic (atterberg_plasticity_index "
                                  f"'{sval(r_.get('atterberg_plasticity_index'))}' in the same row): no value"]
                    C.counts["plastic_limit_code_non_plastic_no_value"] += 1
                elif x == 0:
                    C.counts[f"zero_values_loaded_as_given:{m['var']}"] += 1      # visibility only: a zero may be a real zero or a missing-value code
                for code_, _t in flags:
                    C.flags[f"{m['var']}:{code_}"] += 1
                note_q = "; ".join([t for _, t in flags] + extra_note) + ("; value kept as given" if flags else "")
                row = add_measurement(b, src, subj=("sample_id", sid), var=m["var"], given=f"{m['col']} | {m['label']}", raw=raw, unit=m["unit"],
                                      locator=f'{m["tname"]}: column "{m["col"]}"', loc=f"row layer_key={lk} labsampnum={lab} #{n_r}", occ=occ,
                                      method=mid, derived=m["derived"], derivation=m["deriv"], flag="questionable" if flags else "unchecked",
                                      censor=censor, note=note_q or None, lab_code=lab, code=vcode)
                if row:
                    C.expect["measurements"] += 1
                    if x is not None and vcode is None and m["var"] in Matcher.FINGERPRINT_VARS:
                        vals.setdefault(m["var"], x)
                    rn.consider_spot("kssl", (row["measurement_id"], m["tname"], m["col"], lk, lab, m["unit"], m["var"]))
        if psd_zero:
            C.counts["samples_with_all_zero_clay_silt_sand_not_loaded"] += 1
        values[sid] = vals
        for tk in ("chem", "phys", "calc"):
            for r_ in results[tk].get(lk, []):
                for k_, v_ in r_.items():
                    nk = re.sub(r"[^a-z0-9]", "", k_.lower())
                    if v_ in (None, "") or (tk, k_.lower()) in K["mapped_cols"] or (tk, k_.lower()) in K["mcols"] or nk in KSSL_KEYCOLS:
                        continue
                    extra_l.setdefault(tk, {})[k_] = v_
                    if nk != "prepcode":
                        C.kept_verbatim[f"{tk}.{k_}"] += 1
        add_occurrence(b, src, "sample", sid, loc_l, label=lab, extra=extra_l)
    return {"sf_id": fid, "lat": lat, "lon": lon, "unc": loc["unc"], "ids": [x for x in (upid, plab) if x], "horizons": horizons, "values": values}


# ================================================================================================================
# 2. Agriculture and Agri-Food Canada National Pedon Database (CanSIS NPDB) v3
# ================================================================================================================
NPDB_ZIP = "npdb_v3_csv.zip"
NPDB_TERRITORIES = {"yukon territories", "northern territories", "nunavut", "yukon", "northwest territories"}
NPDB_BLANK_CONF_RADIUS_M = 10000.0          # CONVENTION: the largest radius the NPDB itself states (CONF_METRS 10000)
# (R6 2026-10-29, repository_470) position.reference of the NPDB depths: the specification's zero (4.2.1.59) is the top of the mineral soil; pedons
# whose organic horizons start at 0 and go down are measured from the ground surface (npdb_organic_surface, source-complete review, 2026-10-27)
NPDB_REF_MINERAL = "top of the mineral soil (NPDB specification 4.2.1.59): organic horizons above it have negative depths"
NPDB_REF_GROUND = "ground surface (the pedon's organic horizons start at 0 and are measured downwards)"
# (R6 2026-10-29, repository_345) N_TOTAL = 9 is the most frequent value of the column (119 rows; next 0.9 x32), repeated on layers of one pedon beside
# OC of ~1 % (pedon 0150085 layers 3, 4, 7, 8): a fill, not a nitrogen content. Already questionable with every N_TOTAL; the note says why
NPDB_N_FILL = 9.0
NPDB_SPEC = "AAFC NPDB v3 Data Product Specification (ISO 19131), feature catalogue 4.2.1"
# (column, variable, unit, label, method key or None)
NPDB_CHEM = (
    ("CARB_ORG", "total_organic_carbon", "%", "Organic Carbon (CARB_ORG): percentage (%) of organic carbon by weight [spec 4.2.1.91]; the mass basis "
     "(dry, air-dry or field-moist; size fraction) and the analytical method are NOT stated", None),
    ("CACO3_EQ", "calcium_carbonate", "%", "CaCO3 Equivalent (CACO3_EQ): calcium carbonate equivalent in percent (%) [spec 4.2.1.92]; the mass basis and "
     "the method are NOT stated", None),
    ("PH_H2O", "ph_sediment", "pH", "Field pH, 1:1 H2O (PH_H2O): field pH determined using a pH meter (1:1 H2O) [spec 4.2.1.93]", "ph_h2o"),
    ("PH_CACL2", "ph_sediment", "pH", "Field pH, 0.1 M CaCl2 (PH_CACL2): field pH determined using a pH meter (0.1 M CaCl2) [spec 4.2.1.94]", "ph_cacl2"),
    # (R5, batch 12/24/28, repository_368/293/499) N_TOTAL was read into extra_as_given only. Spec 4.2.1.108: 'Element nitrogen, as a fraction of a
    # soil sample', no unit. The values are not on one scale (0-45.46, median 0.84; CARB_ORG / N_TOTAL < 3 on 8,597 of 23,027 rows, as for a
    # g/kg or x10 print): loaded with no unit (no value_norm), questionable, so that the C/N check and a person can decide
    ("N_TOTAL", "total_nitrogen", None, "Total Nitrogen (N_TOTAL): element nitrogen, as a fraction of a soil sample [spec 4.2.1.108]; the unit is NOT stated", None,
     "unit not stated by the specification ('as a fraction of a soil sample') and the column is not on one scale: CARB_ORG / N_TOTAL is below 3 on "
     "37 % of the NPDB rows that give both (percent and g/kg prints mixed?); no unit, no normalised value (R5)"),
)
NPDB_PHYS = (
    ("T_SAND", "sand_fraction", "%", "Total Sand (T_SAND): total percentage (%) of sand, by weight [spec 4.2.1.112]; the size limits and the mass basis are NOT stated"),
    ("T_SILT", "silt_fraction", "%", "Total Silt (T_SILT): total percentage (%) of silt, by weight [spec 4.2.1.113]; the size limits and the mass basis are NOT stated"),
    ("T_CLAY", "clay_fraction", "%", "Total Clay (T_CLAY): total percentage (%) of clay, by weight [spec 4.2.1.114]; the size limits and the mass basis are NOT stated"),
    ("VC_SAND", "grain_size_class_fraction", "%", "Very Coarse Sand (VC_SAND): percentage (%) of very coarse sand (1-2 mm), by weight [spec 4.2.1.115]"),
    ("C_SAND", "grain_size_class_fraction", "%", "Coarse Sand (C_SAND): percentage (%) of coarse sand (0.5-1 mm), by weight [spec 4.2.1.116]"),
    ("M_SAND", "grain_size_class_fraction", "%", "Medium Sand (M_SAND): percentage (%) of medium sand (0.25-0.5 mm), by weight [spec 4.2.1.117]"),
    ("F_SAND", "grain_size_class_fraction", "%", "Fine Sand (F_SAND): percentage (%) of fine sand (0.25-0.1 mm as printed), by weight [spec 4.2.1.118]"),
    ("VF_SAND", "grain_size_class_fraction", "%", "Very Fine Sand (VF_SAND): percentage (%) of very fine sand, by weight [spec 4.2.1.119]; the specification prints the "
     "limits as 0.1-0.25 mm, the same range as fine sand (the Canadian very fine sand class is 0.05-0.1 mm): printed limits not used, not corrected"),
    ("BULK_DEN", "bulk_density_unspecified", "g/cm3", "Bulk Density (BULK_DEN): bulk density of the fine earth fraction, excluding coarse fragment content (g/cm3) "
     "[spec 4.2.1.121]; whether the mass is dry, moist or field-state is NOT stated", None),
)
NPDB_PSD_VARS = {"sand_fraction", "silt_fraction", "clay_fraction", "grain_size_class_fraction"}
NPDB_METHODS = {"ph_h2o": ("Field pH determined using pH meter (1:1 H2O)", "AAFC NPDB v3 Data Product Specification, 4.2.1.93 PH_H2O"),
                "ph_cacl2": ("Field pH determined using pH meter (0.1 M CaCl2)", "AAFC NPDB v3 Data Product Specification, 4.2.1.94 PH_CACL2")}


def npdb_table(z, name):
    text = z.read(name).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    hdr = [h.strip() for h in rows[0]]
    out = []
    for i, r in enumerate(rows[1:], start=1):
        d = {h: (v.strip() or None) for h, v in zip(hdr, r)}
        d["_row"] = i
        out.append(d)
    return hdr, out


def npdb_pedon_id(r):
    return r.get("PEDON_ID") or r.get("pedon_id")


def npdb_material(mas, suf):
    """(material_type_code, rule) from the master horizon (HZN_MAS) and suffix (HZN_SUF)."""
    m = mas or ""
    if m in ("O", "L", "F", "H", "LF", "LH", "FH", "LFH"):
        return "MAT_ORG", "organic layer designation (O, L, F, H, LFH) in HZN_MAS"
    if m == "R":
        return "MAT_ROCK", "master layer R (bedrock)"
    if m == "W" and suf and "z" in suf:
        return "MAT_ICE", "frozen water layer (Wz)"
    return "MAT_SED", "default: mineral soil material (no organic, bedrock or ice designation)"


NPDB_ORG_MAS = ("O", "L", "F", "H", "LF", "LH", "FH", "LFH")
NPDB_SEASONAL_M_CM = 100.0
NPDB_CRYOSOLIC = ("cryosol", "cryosolic")


def npdb_layers(hz_rows, lab_rows):
    """(source-complete review, 2026-10-27, repository_010) {LAYER_ID: dict(mas, suf, top, bot)} of one pedon: the Horizons row's designation and depths, the depths of
    the first lab row where the Horizons row has none."""
    out = {}
    for x in list(hz_rows) + list(lab_rows):
        lid = x.get("LAYER_ID")
        if not lid:
            continue
        d = out.setdefault(lid, {"mas": None, "suf": None, "top": None, "bot": None})
        if x.get("HZN_MAS") is not None or x.get("HZN_SUF") is not None:
            d["mas"], d["suf"] = d["mas"] or x.get("HZN_MAS"), d["suf"] or x.get("HZN_SUF")
        if d["top"] is None and d["bot"] is None:
            d["top"], d["bot"] = fnum(x.get("U_DEPTH")), fnum(x.get("L_DEPTH"))
    return out


def npdb_is_org(d):
    return (d.get("mas") or "") in NPDB_ORG_MAS


def npdb_organic_surface(layers):
    """(source-complete review, 2026-10-27, repository_010; spec 4.2.1.59 sets the mineral-top zero 'for mineral soils') True when organic horizons start at 0 and run
    downwards (0043802 Of 0-10, Of 10-40, Omz 40-55 ...) and no layer has a negative depth: depth zero is the ground surface."""
    neg = any((d["top"] is not None and d["top"] < 0) or (d["bot"] is not None and d["bot"] < 0) for d in layers.values())
    down = any(npdb_is_org(d) and d["top"] == 0 and d["bot"] is not None and d["bot"] > 0 for d in layers.values())
    return down and not neg


def npdb_height_flips(layers):
    """(source-complete review, 2026-10-27, repository_010) {LAYER_ID: (top, bottom)} for organic layers written as positive heights above the mineral surface
    (U_DEPTH > L_DEPTH >= 0; 0150079 Of 35-15, Of 15-0 over a B from 0), recovered as negative depths (-35..-15, -15..0) only where that is
    unambiguous: every such layer is organic, the flipped layers stack without gap or overlap down to 0, no other layer lies above 0 and no organic
    layer of the pedon runs downward from 0 (0290017 Omz 85-12 stays unresolved: its stack does not reach 0)."""
    up = {lid: d for lid, d in layers.items() if d["top"] is not None and d["bot"] is not None and d["top"] > d["bot"]}
    if not up or not all(npdb_is_org(d) and d["bot"] >= 0 for d in up.values()):
        return {}
    if npdb_organic_surface(layers):
        return {}
    rest = [d for lid, d in layers.items() if lid not in up]
    if any((d["top"] is not None and d["top"] < 0) or (d["bot"] is not None and d["bot"] < 0) for d in rest):
        return {}
    st = sorted(((-d["top"], -d["bot"], lid) for lid, d in up.items()))
    if abs(st[-1][1]) > 1e-9:
        return {}
    for (t0, b0, _), (t1, b1, _) in zip(st, st[1:]):
        if abs(b0 - t1) > 1e-9:
            return {}
    return {lid: (t, b) for t, b, lid in st}


def npdb_seasonal_frost(order, layers):
    """(source-complete review, 2026-10-27, repository_010) Reason text when a pedon the surveyors classified outside the Cryosolic order (no permafrost within 1 m)
    has its frozen (z) layers within 1 m only, with unfrozen ground logged below them (ECOSYS 0500141 Aez 5-16, Bmz 16-45, Btj 45-50): seasonal
    frost, out of scope. None otherwise (no order given; a z layer at or below 1 m; nothing logged below the frozen layer)."""
    o = (order or "").strip().lower()
    if not o or o in NPDB_CRYOSOLIC:
        return None
    z = [d for d in layers.values() if d["suf"] and "z" in d["suf"] and d["top"] is not None and d["bot"] is not None and 0 <= d["top"] <= d["bot"]]
    if not z or any(d["top"] >= NPDB_SEASONAL_M_CM for d in z):
        return None
    zb = max(d["bot"] for d in z)
    below = [d for d in layers.values() if not (d["suf"] and "z" in d["suf"]) and d["top"] is not None and d["top"] >= zb - 1e-9
             and (d["bot"] is None or d["bot"] >= d["top"])]
    if not below:
        return None
    nxt = min(below, key=lambda d: d["top"])
    return (f"seasonal frost: CSSC order '{order}' (not Cryosolic: no permafrost within 1 m) while the frozen z layer(s) end at {zb:g} cm and an "
            f"unfrozen layer ({(nxt['mas'] or '') + (nxt['suf'] or '')} from {nxt['top']:g} cm) is logged below")


def flip_text(top, bot, ft, fb):
    return (f"U_DEPTH {fmt_num(top)} > L_DEPTH {fmt_num(bot)} cm as given: an organic layer written as a height above the mineral surface "
            f"(specification 4.2.1.59: organic layers above the mineral top have negative depths), recovered as {fmt_num(ft)} to {fmt_num(fb)} cm; "
            "the organic layers of the pedon stack down to 0 without gap or overlap (SC 2026-10-27)")


def vc_sand_is_total(row):
    """(source-complete review, 2026-10-27, repository_010: Tarnocai 2018 datasets 029 / 030 / 031) VC_SAND equal to a positive T_SAND is total sand copied into the
    very-coarse column, whatever the other sand classes hold. Returns the note text or None."""
    vc, ts = fnum(row.get("VC_SAND")), fnum(row.get("T_SAND"))
    if vc is None or vc <= 0 or vc != ts:
        return None
    others = any(row.get(c) for c in ("C_SAND", "M_SAND", "F_SAND", "VF_SAND"))
    return ("VC_SAND equals T_SAND" + (" while the other sand classes are filled too" if others else " and the other sand classes are blank")
            + ": total sand copied into the very-coarse sand column (source error)")


def npdb(rn):
    C = rn.ctx("npdb")
    zpath = RAW / "npdb" / NPDB_ZIP
    if not zpath.exists():
        raise FileNotFoundError(f"{zpath} not found: run hpc/fetch_soils.py first")
    z = zipfile.ZipFile(zpath)
    T, H = {}, {}
    for nm in ("Info", "Sites", "Profiles", "Horizons", "Morphology", "Chemical", "Physical", "Projects"):
        H[nm], T[nm] = npdb_table(z, nm + ".csv")
        C.read[f"{nm}_rows_in_file"] = len(T[nm])
    rn.npdb_tables = T
    by = {nm: defaultdict(list) for nm in ("Sites", "Profiles", "Horizons", "Morphology", "Chemical", "Physical")}
    for nm in by:
        for r in T[nm]:
            by[nm][npdb_pedon_id(r)].append(r)
    projects = {r["DATASET_ID"]: r for r in T["Projects"]}
    # ------------------------------------------------------------------ selection
    # region (territories, Labrador, north of 55 N) AND permafrost evidence: Cryosolic order, or a horizon with suffix z (a frozen
    # layer). The release has no other permafrost field (Profiles TABLE_KIND is apparent / perched / other water tables). Audit
    # 2026-10-16 (repository_094: an Orthic Eutric Brunisol selected by region only): region alone no longer selects a pedon.
    z_hzn = {npdb_pedon_id(x) for x in T["Horizons"] if x.get("HZN_SUF") and "z" in x["HZN_SUF"]}
    sel, reasons = [], {}
    dropped = Counter()
    for r in T["Info"]:
        lat, lon = fnum(r.get("DD_LAT_N")), fnum(r.get("DD_LONG_N"))
        prov = (r.get("PROVINCE") or "").lower()
        why = []
        if (r.get("CSSC_ORDER") or "").lower() in ("cryosol", "cryosolic"):
            why.append("cryosolic_order")
        if r["PEDON_ID"] in z_hzn:
            why.append("frozen_horizon_suffix_z")
        if prov in NPDB_TERRITORIES:
            why.append("yukon_nwt_nunavut")
        if prov == "labrador":
            why.append("labrador")
        if lat is not None and lat > 55:
            why.append("north_of_55N")
            if prov == "quebec":
                why.append("northern_quebec_north_of_55N")
        if why and not {"cryosolic_order", "frozen_horizon_suffix_z"} & set(why):
            dropped[(r.get("CSSC_ORDER") or "blank").lower()] += 1          # region only, no permafrost evidence
            continue
        if why:
            sel.append(r)
            reasons[r["PEDON_ID"]] = why
    C.counts["not_selected_region_only_no_permafrost_evidence"] = sum(dropped.values())
    C.extra["not_selected_region_only_no_permafrost_evidence_by_CSSC_order"] = dict(dropped.most_common())
    C.counts.update({"available_pedons": len(T["Info"]), "available_horizon_rows": len(T["Horizons"]),
                     "available_chemical_rows": len(T["Chemical"]), "available_physical_rows": len(T["Physical"]),
                     "available_cryosolic_pedons": sum(1 for r in T["Info"] if (r.get("CSSC_ORDER") or "").lower() in ("cryosol", "cryosolic")),
                     "selected_pedons_before_location_checks": len(sel)})
    for pid, why in reasons.items():
        for w in why:
            C.counts[f"selected_by:{w}"] += 1
    C.counts["selected_without_cryosolic_order_kept_by_suffix_z"] = sum(1 for w in reasons.values() if "cryosolic_order" not in w)
    # facts computed from the file, used in the notes
    blank_conf = [r for r in sel if not (fnum(r.get("CONF_METRS")) or 0) > 0]
    blank_sets = sorted({r.get("DATASET_ID") or "none" for r in blank_conf})
    C.extra["selected_pedons_with_blank_or_zero_CONF_METRS"] = len(blank_conf)
    C.extra["DATASET_ID_of_those_pedons"] = blank_sets
    n_tot = [fnum(r.get("N_TOTAL")) for r in T["Chemical"] if r.get("N_TOTAL")]
    n_nine = sum(1 for x in n_tot if x == 9.0)
    C.extra["N_TOTAL_values"] = len(n_tot)
    C.extra["N_TOTAL_values_equal_to_exactly_9"] = n_nine
    C.extra["N_TOTAL_range"] = [min(n_tot), max(n_tot)] if n_tot else None
    mrow = manifest_row("npdb", NPDB_ZIP) or {}
    src = add_source(
        rn, "npdb", NPDB_SRC, None,
        "Agriculture and Agri-Food Canada, Canadian Soil Information Service (CanSIS): National Pedon Database (NPDB), version 3, release "
        "October 2021: pedons of the Canadian permafrost regions (Cryosolic order, Yukon, Northwest Territories, Nunavut, Labrador, and north of "
        f"55 N). Open Government Licence - Canada. {NPDB_HANDLE}",
        2021, "OGL-Canada-2.0",
        "Open Government Licence - Canada (open.canada.ca record 6457fad6-b6f5-47a3-9bd1-ad14aea4b9e0, licence id ca-ogl-lgo; the data product "
        "specification says the data are 'subject to the Government of Canada Open Data Licence Agreement'). The release is 'a limited, vetted "
        "dataset' and 'only a subset of the information contained within the core NPDB holdings'. Which version of the licence applies is not "
        "stated: the vocabulary term OGL-Canada-2.0 is used.",
        zpath,
        "8 CSV tables (Info, Sites, Profiles, Horizons, Morphology, Chemical, Physical, Projects). Loaded: pedons with permafrost evidence "
        "(Cryosolic order, or a horizon with suffix z = frozen layer), with their horizons (intervals), lab layers (samples) and the values the vocabulary can hold. Location radius = the "
        "NPDB's own CONF_METRS where it is given. The release has no method column: methods exist only where the specification names one "
        "(field pH meter). N_TOTAL is loaded as total_nitrogen without a unit and questionable (unit and base not stated, scale inconsistent, "
        "placeholder 9.0; R5, PI).",
        handle=NPDB_HANDLE, source_type="database", manifest_key=("npdb", NPDB_ZIP), shape_note="(NPDB v3 permafrost-region pedons)")
    C.extra["source_id"] = src
    if not src:
        C.notes.append("source bundle rejected: source not loaded")
        return
    C.notes += [
        "selection: Cryosolic order, or a horizon with suffix z (a frozen layer); since the audit of 2026-10-16 the regions (Yukon / NWT / Nunavut, "
        f"northern Quebec / Labrador, north of 55 N) no longer select a pedon by themselves: {sum(dropped.values())} pedons of those regions without "
        "permafrost evidence (Brunisols, Luvisols, Gleysols, ...) are not loaded. 'northern territories' is the NPDB's name for the Northwest "
        "Territories. occurrence.extra_as_given.psdb_selected_by lists the reason(s)",
        "VC_SAND equal to T_SAND is a source error (total sand copied into the very-coarse column), whether or not the other sand classes are filled "
        "(Tarnocai 2018 datasets 029-031; SC 2026-10-27): such "
        "VC_SAND values are loaded as given with qc_flag questionable",
        "mass basis: the specification says 'by weight' (CARB_ORG, T_SAND, T_SILT, T_CLAY, sand classes) or 'in percent' (CACO3_EQ) without "
        "naming dry / air-dry / field-moist or a size fraction: each variable_as_given says so; nothing was assumed",
        "BULK_DEN is loaded as bulk_density_unspecified: 'values are for the fine earth fraction ... (g/cm3)', the water / mass state is not stated",
        f"N_TOTAL is loaded as total_nitrogen with no unit, no normalised value and qc_flag questionable (R5, PI): the specification gives no unit ('as a fraction of a soil sample'), the values run from {min(n_tot) if n_tot else '-'} to "
        f"{max(n_tot) if n_tot else '-'} and {n_nine} of {len(n_tot)} equal exactly 9.0 (a placeholder in whole project datasets): "
        "each value carries that doubt in its qc_note",
        "water retention (RETN_*: percent by total soil volume), exchangeable cations, CEC, base saturation, FIBRE and the other columns without a "
        "variable stay verbatim in occurrence.extra_as_given",
        "depth zero: top of the mineral material; organic layers (LFH, O) above it have negative depths in U_DEPTH / L_DEPTH (specification 4.2.1.59). "
        "(SC 2026-10-27) Pedons whose organic horizons start at 0 and run downwards (no negative depth) have depth zero at the ground surface "
        "(sampling_feature.depth_zero_ref per pedon). Organic rows with U_DEPTH > L_DEPTH (heights written as positive numbers) are loaded as "
        "negative depths (basis derived) where the organic layers stack down to 0 without gap or overlap; the others get no position row and a "
        "qc_issue. Open-ended layers (only U_DEPTH or only L_DEPTH) keep a one-sided position",
        "(SC 2026-10-27) seasonal frost: pedons classified outside the Cryosolic order whose z layers lie within 1 m with unfrozen ground "
        "logged below are tagged out of scope ([scope:out:other: seasonal frost ...] in sample.note); samples of a z horizon carry "
        "sample.frozen_state 'frozen' with the designation in frozen_state_as_given (PI A)",
        "all-zero sand / silt / clay of one layer (organic layers) are not loaded: zero here means not determined",
        "horizon suffix z = 'a frozen layer' (Canadian System of Soil Classification, 3rd ed., chapter 2, lowercase suffixes, "
        "https://sis.agr.gc.ca/cansis/taxa/cssc3/chpt02_a.html): such horizons get frozen_state 'frozen'; the others 'unknown' (the suffix f in the "
        "Canadian system means Al/Fe-enriched, not frozen)",
        "location: DD_LAT_N / DD_LONG_N (7 decimals, WGS 84 per the specification section 5.1; the datum of the original field coordinates is not "
        "stated); radius = CONF_METRS ('estimated location accuracy of pedon, metres') as stated; pedons with a blank CONF_METRS "
        f"({len(blank_conf)} of the {len(sel)} selected; DATASET_ID {', '.join(blank_sets) if blank_sets else '-'}) get the convention radius "
        f"{NPDB_BLANK_CONF_RADIUS_M:.0f} m (the largest value NPDB states), basis class_default_convention"]
    matcher = rn.matcher if MATCH else None
    if matcher:
        matcher.exclude_source(src)
    K = {"src": src, "T": T, "by": by, "projects": projects, "meth_rows": {}, "hdr": H, "zpath": zpath}
    loadable = []
    for r in sel:
        lat, lon = fnum(r.get("DD_LAT_N")), fnum(r.get("DD_LONG_N"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            C.skip("selected pedon", 1, "no usable coordinates")
            continue
        loadable.append((r, lat, lon))
    C.read["pedons_selected_and_loadable"] = len(loadable)
    todo = lim(loadable)
    for ch in range(0, len(todo), CHUNK):
        part = todo[ch: ch + CHUNK]
        bn = f"npdb_pedons_{ch // CHUNK:04d}"
        b = Bundle(bn, f"AAFC NPDB v3 permafrost-region pedons {ch + 1}-{ch + len(part)}", "pedon_compilation",
                   ["built by hpc/soils_adapter.py", "one site + one pit sampling feature per pedon; horizons = intervals; lab layers = samples",
                    "values and labels as given; the mass basis the specification states (none) is in variable_as_given",
                    "location radius = CONF_METRS as stated by the source", "N_TOTAL loaded without a unit, questionable (unit, base and scale not usable)"])
        news = [npdb_pedon(rn, b, C, K, r, lat, lon, reasons[r["PEDON_ID"]]) for r, lat, lon in part]
        if matcher:
            for new in news:
                C.counts["identity_pedons_examined"] += 1
                props = matcher.propose(new)
                if props:
                    identity_rows(rn, b, "npdb", new, props)
        rn.load("npdb", bn, b)


def npdb_method(b, K, key):
    row = K["meth_rows"].get(key)
    if row is None:
        name, ref = NPDB_METHODS[key]
        row = {"method_id": ids.stable("mth", "soils", K["src"], f"npdb:{key}"), "method_code": "potentiometric_ph", "name_as_given": name,
               "instrument": "pH meter", "standard_ref": ref, "description": "method as named by the NPDB data product specification; the specification "
               "calls the values 'field pH'. The release has no method column.", "source_id": K["src"]}
        K["meth_rows"][key] = row
    b.add("method", row)
    return row["method_id"]


def npdb_pedon(rn, b, C, K, r, lat, lon, why):
    src, by, T = K["src"], K["by"], K["T"]
    pid = r["PEDON_ID"]
    fid, sid_ = ids.stable("sf", "npdb", pid), ids.stable("site", "npdb", pid)
    conf = fnum(r.get("CONF_METRS"))
    lat_s, lon_s = r["DD_LAT_N"], r["DD_LONG_N"]
    r_p = implied_radius_m(lat_s, lon_s, lat)           # what the decimals allow (a converted whole-minute pair counts as minute precision)
    if conf is not None and conf > 0 and conf >= r_p:
        unc, basis, acc = conf, "stated_by_source", accuracy_class(conf)
        unc_note = f"radius = CONF_METRS {r['CONF_METRS']} m (estimated location accuracy of the pedon, as stated)"
    elif conf is not None and conf > 0:
        unc, basis, acc = round(r_p, 1), "inferred_from_decimal_precision", accuracy_class(r_p)
        unc_note = (f"CONF_METRS is {r['CONF_METRS']} m but the coordinates are rounded to whole minutes (radius {r_p:.0f} m): the larger value is the radius")
        C.counts["pedons_with_CONF_METRS_below_the_rounding_of_the_coordinates"] += 1
    else:
        unc, basis, acc = NPDB_BLANK_CONF_RADIUS_M, "class_default_convention", "uncertainty_unknown"
        unc_note = f"CONF_METRS is blank: convention radius {NPDB_BLANK_CONF_RADIUS_M:.0f} m (PI to confirm)"
        C.counts["pedons_with_blank_CONF_METRS_convention_radius"] += 1
    crs = ("decimal degrees (DD_LAT_N, DD_LONG_N, 7 decimals as given); horizontal CRS WGS 84 according to the data product specification 5.1; "
           "the datum of the original field coordinates is not stated")
    prj = K["projects"].get(r.get("DATASET_ID"))
    year = r.get("CAL_YEAR") if r.get("CAL_YEAR") and re.fullmatch(r"\d{4}", r["CAL_YEAR"]) else None
    elev = fnum(r.get("ELEVATION"))
    taxon = " / ".join(x for x in (r.get("CSSC_ORDER"), r.get("CSSC_GTGRP"), r.get("CSSC_SBGRP"), r.get("CSSC_NAME")) if x)
    # (source-complete review, 2026-10-27, repository_010) facts of the whole pedon: depth zero, organic heights to recover, seasonal frost
    layers = npdb_layers(by["Horizons"].get(pid, []), by["Chemical"].get(pid, []) + by["Physical"].get(pid, []))
    org_surface = npdb_organic_surface(layers)
    flips = npdb_height_flips(layers)
    seasonal = npdb_seasonal_frost(r.get("CSSC_ORDER"), layers)
    if org_surface:
        zero_txt = ("ground surface: the organic horizons start at 0 and are measured downwards, no layer has a negative depth (the specification's "
                    "mineral-top zero, 4.2.1.59, is for mineral soils; SC 2026-10-27)")
        C.counts["pedons_depth_zero_ground_surface_organic_from_0"] += 1
    else:
        zero_txt = "top of the mineral material (organic layers above it have negative depths in U_DEPTH / L_DEPTH)"
    # (R6 2026-10-29, repository_470) the zero point goes on every position row too (position.reference), not only in the feature's depth_zero_ref
    # and note: a reader of the sample's depth sees that 0-5 cm lies below 13 cm of F horizons when the zero is the mineral top
    pos_ref = NPDB_REF_GROUND if org_surface else NPDB_REF_MINERAL
    note = (f"NPDB pedon {pid}; project dataset {r.get('DATASET_ID')}: {prj['PROJECT_TITLE'] if prj else 'not in Projects.csv'}; Canadian System of Soil "
            f"Classification: {taxon or 'not given'}; calendar year {r.get('CAL_YEAR') or 'not given'}; locality {r.get('LOCALITY') or 'not given'}; selected by: "
            f"{', '.join(why)}. {unc_note}. Depth zero = {zero_txt}.")
    if seasonal:
        note += f" {seasonal} (SC 2026-10-27): the samples are out of scope."
    add_site_sf(b, site_id=sid_, sf_id=fid, name=(r.get("LOCALITY") or f"NPDB pedon {pid}"), lat=lat, lon=lon, acc=acc, unc=unc, basis=basis,
                coords=f"{lat_s} {lon_s}", crs=crs, sf_type="pit", label=pid, region=r.get("PROVINCE"), country="CA", alt_names=f"NPDB {pid}",
                site_note=f"NPDB pedon {pid}; {unc_note}", date_start=year, surface_elevation_m=elev, elevation_datum=None,
                depth_zero_ref=zero_txt, note=note)
    if seasonal:
        C.counts["pedons_seasonal_frost_samples_tagged_out"] += 1
    C.expect["pedons"] += 1
    C.loaded.add(pid)
    extra = {k: v for k, v in r.items() if v is not None and not k.startswith("_")}
    extra["psdb_selected_by"] = why
    for nm in ("Sites", "Profiles"):
        for x in by[nm].get(pid, [])[:1]:
            extra[nm] = {k: v for k, v in x.items() if v is not None and not k.startswith("_") and k.lower() != "pedon_id"}
    if prj:
        extra["Projects"] = {k: v for k, v in prj.items() if v is not None and not k.startswith("_")}
    add_occurrence(b, src, "sampling_feature", fid, f"Info.csv: row PEDON_ID={pid} #{r['_row']}", label=pid, lat=lat_s, lon=lon_s,
                   elev=r.get("ELEVATION"), date=r.get("CAL_YEAR"), extra=extra)
    add_alt_id(b, "sampling_feature", fid, "npdb_pedon_id", pid, "AAFC CanSIS NPDB")
    for w in why:
        C.counts[f"pedons_built_by:{w}"] += 1
    # ---- layers: the union of the layer ids of the five per-layer tables
    hz = {x.get("LAYER_ID"): x for x in by["Horizons"].get(pid, []) if x.get("LAYER_ID")}
    chem, phys, morph = defaultdict(list), defaultdict(list), {}
    blank_rows = []
    for x in by["Chemical"].get(pid, []):
        (chem[x["LAYER_ID"]] if x.get("LAYER_ID") else blank_rows).append(x)
    for x in by["Physical"].get(pid, []):
        (phys[x["LAYER_ID"]] if x.get("LAYER_ID") else blank_rows).append(x)
    for x in by["Morphology"].get(pid, []):
        if x.get("LAYER_ID"):
            morph.setdefault(x["LAYER_ID"], x)
        else:
            C.counts["morphology_rows_without_LAYER_ID_not_joined"] += 1
    def order(k):
        d = fnum((hz.get(k) or (chem.get(k) or phys.get(k) or [{}])[0]).get("U_DEPTH"))
        return (d if d is not None else 1e9, fnum(k) if fnum(k) is not None else 1e9)
    lids = sorted(set(hz) | set(chem) | set(phys) | set(morph), key=order)
    horizons, values = [], {}
    for lid in lids:
        h = hz.get(lid)
        crow, prow = (chem.get(lid) or [None])[0], (phys.get(lid) or [None])[0]
        mrow = morph.get(lid)
        depth_src = h or crow or prow or mrow
        top, bot = fnum(depth_src.get("U_DEPTH")), fnum(depth_src.get("L_DEPTH"))
        loc_h = f"Horizons.csv: row PEDON_ID={pid} LAYER_ID={lid} #{h['_row']}" if h else None
        ls = crow or prow
        loc_l = f"{'Chemical' if crow else 'Physical'}.csv: row PEDON_ID={pid} LAYER_ID={lid} #{ls['_row']}" if ls else None
        iid = None
        mas, suf, mod, lit = (h.get(k) if h else None for k in ("HZN_MAS", "HZN_SUF", "HZN_MOD", "HZN_LIT"))
        desgn = ((mas or "") + (suf or "") + (mod or "")) or None
        mat, mat_rule = npdb_material(mas, suf)
        if h:
            iid = ids.stable("int", fid, "layer", lid)
            frozen = bool(suf and "z" in suf)
            desc = "; ".join(f"{k}={v}" for k, v in [(k, h.get(k)) for k in ("MIN_THICK", "MAX_THICK", "BNDRY_DIST", "BNDRY_FORM", "HZN_LIT")] if v)
            if mrow:
                desc += ("; " if desc else "") + "morphology: " + "; ".join(f"{k}={v}" for k, v in mrow.items() if v and not k.startswith("_")
                                                                             and k not in ("OID_", "PEDON_ID", "LAYER_ID", "U_DEPTH", "L_DEPTH"))
            b.add("interval", {"interval_id": iid, "sf_id": fid, "interval_kind": "soil_horizon", "label_as_given": desgn or f"layer {lid}",
                               "description_as_given": desc or None, "texture_as_given": (mrow or {}).get("FIELD_TEXT"), "soil_horizon_as_given": desgn,
                               "host_material_code": mat, "frozen_state": "frozen" if frozen else "unknown", "source_id": src, "source_locator": loc_h,
                               "note": ("suffix z = a frozen layer (CSSC 3rd ed.); " if frozen else "") + "layers without z are 'unknown': the release does not say whether they were frozen"})
            C.expect["intervals"] += 1
            if frozen:
                C.counts["intervals_with_suffix_z_frozen"] += 1
            if lid in flips and top is not None and bot is not None and top > bot:      # (source-complete review, 2026-10-27) organic height -> negative depth
                ft, fb = flips[lid]
                if add_depth(b, src, interval_id=iid, top=ft, bottom=fb, basis="derived", derivation=flip_text(top, bot, ft, fb), reference=pos_ref):
                    C.counts["position_rows_loaded"] += 1
                    C.counts["organic_heights_recovered_as_negative_depths_intervals"] += 1
            elif add_depth(b, src, interval_id=iid, top=top, bottom=bot, reference=pos_ref):
                C.counts["position_rows_loaded"] += 1
        if crow or prow:
            sid = ids.stable("smp", fid, "layer", lid)
            # depth of the sample: the Chemical row, else the Physical row, else (both blank) the Horizons row of the same layer id
            # (Chemical and Horizons agree on every layer they share: 39576 of 39576; a Physical row often has blank depths)
            pairs = [(fnum(x.get("U_DEPTH")), fnum(x.get("L_DEPTH"))) for x in (crow, prow) if x]
            pairs = [p_ for p_ in pairs if p_[0] is not None and p_[1] is not None]
            depth_note = ""
            if pairs:
                stop, sbot = pairs[0]
                if len(set(pairs)) > 1:
                    C.flags["chemical_and_physical_rows_of_a_layer_give_different_depths"] += 1
                    depth_note = "; the Chemical and Physical rows of this layer give different depths: the Chemical row's depths are used"
            elif h and top is not None and bot is not None:
                stop, sbot = top, bot
                depth_note = "; the lab rows have no depths: taken from the Horizons row of the same layer id"
                C.counts["sample_depths_taken_from_the_horizon_row_lab_rows_blank"] += 1
            else:
                # (source-complete review, 2026-10-27, repository_010) an open-ended layer (only U_DEPTH, e.g. 0043430-6 450-, or only L_DEPTH) keeps its one-sided
                # position: lab rows first, then the Horizons row
                one = [(fnum(x.get("U_DEPTH")), fnum(x.get("L_DEPTH"))) for x in (crow, prow, h) if x]
                one = [p_ for p_ in one if (p_[0] is None) != (p_[1] is None)]
                if one:
                    stop, sbot = one[0]
                    depth_note = ("; open-ended layer: only " + ("U_DEPTH" if sbot is None else "L_DEPTH") + " is given, the position is one-sided "
                                  "(SC 2026-10-27)")
                    C.counts["sample_open_ended_layer_one_sided_position"] += 1
                else:
                    stop = sbot = None
            member = bool(h and iid and stop == top and sbot == bot)
            if h and not member:
                C.flags["lab_layer_depth_differs_from_horizon_row"] += 1
            snote_x = []
            if seasonal:                                       # (source-complete review, 2026-10-27, repository_010) seasonal frost: out of scope
                snote_x.append(f"[scope:out:other: {seasonal} (SC 2026-10-27)]")
                C.counts["samples_seasonal_frost_tagged_out"] += 1
            fstate = fgiven = None
            if member and h and suf and "z" in suf:            # (source-complete review, 2026-10-27, decision A) the sample is its own z horizon (same layer id and depths)
                fstate, fgiven = "frozen", f"HZN_MAS {mas or ''} HZN_SUF {suf}" + (f" HZN_MOD {mod}" if mod else "") + f" ({desgn})"
                snote_x.append("frozen state: frozen (horizon suffix z = a frozen layer, CSSC 3rd ed.; PI A 2026-10-27)")
                C.counts["samples_frozen_state_from_suffix_z"] += 1
            b.add("sample", {"sample_id": sid, "label": f"{pid}-{lid}", "sf_id": fid, "interval_id": iid if member else None, "sample_kind": "field_sample",
                             "material_type_code": mat, "material_as_given": (mrow or {}).get("FIELD_TEXT"), "physical_status": "unknown",
                             "frozen_state": fstate, "frozen_state_as_given": fgiven,
                             "existence_evidence": "listed_in_dataset", "collection_date": year,
                             "note": f"material: {mat_rule} (adapter rule)"
                                     + (f"; lab layer {lid} of pedon {pid}; interval membership asserted because the layer id and both depths equal the Horizons row"
                                        if member else f"; lab layer {lid} of pedon {pid}; no Horizons row with the same layer id and depths: not linked to an interval")
                                     + depth_note + "".join("; " + x for x in snote_x)})
            C.expect["samples"] += 1
            occ = ids.stable("occ", "sample", sid, src, loc_l)
            ex = {}
            for nm, row_ in (("Chemical", crow), ("Physical", prow)):
                if row_:
                    ex[nm] = {k: v for k, v in row_.items() if v is not None and not k.startswith("_") and k not in ("OID_", "PEDON_ID", "LAYER_ID")}
            used = {c for c, *_ in NPDB_CHEM} | {c for c, *_ in NPDB_PHYS}
            for nm in ex:
                for k in list(ex[nm]):
                    if k in used and k not in ("U_DEPTH", "L_DEPTH"):
                        ex[nm].pop(k)
                    elif k not in ("U_DEPTH", "L_DEPTH"):
                        C.kept_verbatim[f"{nm}.{k}"] += 1
            add_alt_id(b, "sample", sid, "npdb_pedon_layer", f"{pid}-{lid}", "AAFC CanSIS NPDB")
            if (lid in flips and stop is not None and sbot is not None and stop > sbot          # (source-complete review, 2026-10-27) organic height -> negative
                    and (stop, sbot) == (layers[lid]["top"], layers[lid]["bot"])):              # depth, only for the depths that were checked
                ft, fb = flips[lid]
                if add_depth(b, src, sample_id=sid, top=ft, bottom=fb, occ=occ, basis="derived", derivation=flip_text(stop, sbot, ft, fb), reference=pos_ref):
                    C.counts["position_rows_loaded"] += 1
                    C.counts["organic_heights_recovered_as_negative_depths_samples"] += 1
                    stop, sbot = ft, fb
            elif add_depth(b, src, sample_id=sid, top=stop, bottom=sbot, occ=occ, reference=pos_ref):
                C.counts["position_rows_loaded"] += 1
            elif stop is not None and sbot is not None:
                b.qc("sample", sid, "position_order", f"U_DEPTH {fmt_num(stop)} > L_DEPTH {fmt_num(sbot)} (cm, as given): no position row loaded; for organic "
                     "layers this is often a height above the mineral surface written as positive numbers")
                C.flags["depth_top_gt_bottom"] += 1
            horizons.append((stop, sbot, sid))
            tri = [fnum((prow or {}).get(c)) for c in ("T_SAND", "T_SILT", "T_CLAY")]
            psd_zero = all(x is not None for x in tri) and sum(tri) == 0
            if all(x is not None for x in tri) and not psd_zero and abs(sum(tri) - 100) > 2:
                b.qc("sample", sid, "psd_sum_not_100", f"T_SAND + T_SILT + T_CLAY = {sum(tri):g} (expected about 100); values kept as given", "info")
                C.flags["psd_sum_not_100_plus_minus_2"] += 1
            vals = {}
            for tab_name, rows_, spec in (("Chemical", crow, NPDB_CHEM), ("Physical", prow, NPDB_PHYS)):
                if not rows_:
                    continue
                for sp in spec:
                    col, var, unit, label = sp[0], sp[1], sp[2], sp[3]
                    var = salt_ph_var(rn, col, var)                      # (R5)
                    mkey = sp[4] if len(sp) > 4 else None
                    raw = rows_.get(col)
                    if raw is None:
                        continue
                    if psd_zero and var in NPDB_PSD_VARS:
                        C.counts["psd_all_zero_values_not_loaded"] += 1
                        ex.setdefault(tab_name, {})[col] = raw
                        continue
                    x = fnum(raw)
                    if x is None and not re.match(r"^[<>]", raw):
                        C.counts[f"non_numeric_value_not_loaded:{col}"] += 1
                        continue
                    fl = plausibility(var, x)
                    if len(sp) > 5 and sp[5]:
                        fl = fl + [("unit_not_stated", sp[5])]               # (R5) a column loaded with a standing doubt (N_TOTAL)
                    if col == "N_TOTAL" and x is not None and x == NPDB_N_FILL:
                        fl = fl + [("n_total_fill_9", "N_TOTAL 9 is the column's most frequent value (119 rows, repeated on layers of one pedon beside "
                                                      "~1 % organic C): probably a fill code, not a nitrogen content (R6 2026-10-29)")]
                    vc_txt = vc_sand_is_total(rows_) if col == "VC_SAND" else None   # (source-complete review, 2026-10-27) whatever the other sand classes hold
                    if vc_txt:
                        fl = fl + [("vc_sand_equals_t_sand", vc_txt)]
                    if x == 0:
                        C.counts[f"zero_values_loaded_as_given:{var}"] += 1      # visibility only: a zero may be a real zero or a missing-value code
                    for code_, _t in fl:
                        C.flags[f"{var}:{code_}"] += 1
                    mid = npdb_method(b, K, mkey) if mkey else None
                    if not mkey:
                        C.counts["measurements_without_a_method"] += 1
                    row = add_measurement(b, src, subj=("sample_id", sid), var=var, given=label, raw=raw, unit=unit,
                                          locator=f'{tab_name}.csv: column "{col}"', loc=f"row PEDON_ID={pid} LAYER_ID={lid} #{rows_['_row']}", occ=occ,
                                          method=mid, flag="questionable" if fl else "unchecked",
                                          note=("; ".join(t for _, t in fl) + "; value kept as given") if fl else None)
                    if row:
                        C.expect["measurements"] += 1
                        if x is not None and var in Matcher.FINGERPRINT_VARS:
                            vals.setdefault(var, x)
                        rn.consider_spot("npdb", (row["measurement_id"], f"{tab_name}.csv", col, pid, lid, rows_["_row"], raw, unit, var))
            values[sid] = vals
            add_occurrence(b, src, "sample", sid, loc_l, label=f"{pid}-{lid}", extra=ex)
        elif mrow and not h:
            C.counts["morphology_rows_without_horizon_row_not_loaded"] += 1
    if blank_rows:
        C.skip("lab layer row", len(blank_rows), "Chemical / Physical row without a LAYER_ID: the layer cannot be keyed")
    return {"sf_id": fid, "lat": lat, "lon": lon, "unc": unc, "ids": [pid], "horizons": horizons, "values": values}


# ================================================================================================================
# 3. IIASA / Russian Academy of Sciences "Land Resources of Russia" soil reference profiles (NSIDC GGD601)
# ================================================================================================================
IIASA_DIR = "iiasa_russia"
IIASA_PROFILES, IIASA_MAP, IIASA_SOILCHAR = "ggd601_profiles.dbf", "ggd601_soil_russia.dbf", "ggd601_soilchar.dbf"
# field -> label printed in the header record of the file (checked at run time: a changed layout stops the adapter)
IIASA_LABELS = {"N1": "rus", "N2": "lat", "N3": "long", "N4": "altitud", "N5": "gwl-up", "N6": "gwl-down", "N7": "d_rock", "N8": "d_oth_obs",
                "N9": "pm", "N10": "land use", "N11": "sorce", "N12": "horizon", "N13": "depth", "N14": "clay", "N16": "silt", "N24": "stones",
                "N27": "c%", "N29": "n", "N31": "caco3%", "N35": "ph(h2o)", "N62": "total porosi", "N64": "bulk densit"}
IIASA_MISSING = {"-1", "-1.0", "-1.00", "-1.000"}
IIASA_PSD_FIELDS = (("N14", "clay", None, "N15"), ("N16", "silt", "N15", "N17"), ("N18", "sand fraction 1", "N17", "N19"),
                    ("N20", "sand fraction 2", "N19", "N21"), ("N22", "sand fraction 3", "N21", "N23"))
# (field, variable, unit, label, method field, derived, derivation)
IIASA_VARS = (
    ("N27", "total_organic_carbon", "%", "C% | carbon content (%) of the horizon [Attribute 26 of the source's attribute list]; the mass basis (oven-dry or air-dry soil, "
     "<1 mm or <2 mm) is NOT stated; mineral soils by the Turin (Tyurin) wet-combustion method (carbon recovery 70-84 % per the source), organic soils by dry combustion",
     "N28", 0, None),
    ("N29", "total_nitrogen", "%", "N | nitrogen content (%) [Attribute 28]; the mass basis is NOT stated; code A4 = wet digestion after Kjeldahl", "N30", 0, None),
    ("N31", "calcium_carbonate", "%", "CaCO3% | total CaCO3 content (%) [Attribute 30]; the mass basis is NOT stated; the attribute list names the "
     "calcimeter method (measures the CO2 emitted) as A6, the data carry A7", "N32", 0, None),
    ("N35", "ph_sediment", "pH", "pH(H2O) | acidity, pH of a 1:5 soil:water solution [Attribute 34]", "N36", 0, None),
    ("N62", "porosity", "%", "Total Porosity | total porosity (%) [Attribute 51]", "N63", 1,
     "calculated by the compilers as (1 - bulk density / particle density) %, per the code's description in the source; the particle density is not given"),
    ("N64", "bulk_density_unspecified", "(unit not stated)", "Bulk Density | bulk density [Attribute 53]; neither the unit nor the mass state is stated (the codes say "
     "'wet measurements in the field'); the magnitudes read like g/cm3 but that is not asserted", "N65", 0, None),
)
IIASA_METHOD_TEXT = {
    "A3": "Turin (Tyurin) method of wet combustion (carbon by oxidation with K2Cr2O7; source attribute list)",
    "A31": "ignition loss (source attribute list)",
    "A4": "wet digestion after Kjeldahl (source attribute list)",
    "A6": "calcimeter method, measures the CO2 emitted (source attribute list)",
}
IIASA_NOT_LOADED = ("N15, N17, N19, N21, N23 (upper size limits, used in the particle-size labels), N24 stones (% of soil volume), N25 soil colour, N26 structure, "
                    "N33 gypsum, N37 EC, N39 ESP, N40-N47 exchangeable Ca, Mg, K, Na, N48 CEC, N50 base saturation, N52-N61 water contents at 1, 10, 100, 1500 kPa "
                    "and field capacity (retention at stated suctions, not in-situ water contents), N2-N11 profile attributes")


def iiasa_minutes(s):
    """Minutes of a 'dd,m' / 'dd,mm' coordinate text: two digits are minutes; one nonzero digit is read as tens of minutes (the file looks
    like a number with its trailing zero dropped: '157,3' = 157 deg 30 min). Returns (degrees, minutes, kind) or None."""
    m = re.fullmatch(r"(\d{1,3}),(\d{1,2})", (s or "").strip())
    if not m:
        return None
    deg, frac = int(m.group(1)), m.group(2)
    if len(frac) == 1:
        return deg, (int(frac) * 10 if frac != "0" else 0), ("one digit read as tens of minutes" if frac != "0" else "whole degree")
    return deg, int(frac), "minutes"


def iiasa_location(lat_s, lon_s, as_minutes):
    """(lat, lon, radius m, accuracy class, note). The source calls the values 'grad' (degrees) but writes them 'dd,mm': no fractional part
    above 59 occurs in the file (checked at run time), so they are degrees and minutes. The radius is the half cell of the coarsest grid that
    both coordinates fit: whole degrees, half degrees (minutes 0 / 30), else one minute."""
    if as_minutes:
        a, o = iiasa_minutes(lat_s), iiasa_minutes(lon_s)
        if not a or not o or a[1] > 59 or o[1] > 59:
            return None
        lat, lon = a[0] + a[1] / 60.0, o[0] + o[1] / 60.0
        if a[1] == 0 and o[1] == 0:
            cell, grid = 1.0, "both coordinates are whole degrees: radius of a 1 degree cell"
        elif a[1] in (0, 30) and o[1] in (0, 30):
            cell, grid = 0.5, "both coordinates are multiples of 30 minutes: radius of a 0.5 degree cell"
        else:
            cell, grid = 1.0 / 60.0, "minute precision: radius of a 1 minute cell"
        kinds = sorted({a[2], o[2]} - {"minutes"})
        note = "read as degrees and minutes" + (f" ({'; '.join(kinds)})" if kinds else "") + f"; {grid}"
    else:
        lat, lon = fnum(lat_s), fnum(lon_s)
        if lat is None or lon is None:
            return None
        cell = 10.0 ** -min(len(lat_s.split(",")[1]) if "," in lat_s else 0, len(lon_s.split(",")[1]) if "," in lon_s else 0)
        note = "read as decimal degrees with a decimal comma (fractional parts above 59 occur in the file)"
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon, max(half_cell_radius_m(lat, cell, cell), 10.0), "rounded_coordinates", note


def iiasa_blocks(path, C):
    """Profile blocks of the measured table: a record with a latitude starts a profile, the records without one are its further
    horizons. Returns (labels of the header record, blocks [ {start, rows: [(record index, dict)]} ])."""
    labels, blocks, cur = None, [], None
    for i, r in dbf_records(path):
        if labels is None:
            if (r.get("N2") or "").strip().lower() == "lat":
                labels = {k: (v or "").strip().lower() for k, v in r.items()}
                continue
            raise RuntimeError(f"{path.name}: the first non-empty record is not the header record (N2 = {r.get('N2')!r})")
        if r.get("N2"):
            cur = {"start": i, "rows": []}
            blocks.append(cur)
        if cur is None:
            C.counts["records_before_the_first_profile_start"] += 1
            continue
        cur["rows"].append((i, r))
    return labels, blocks


def iiasa_class(c):
    """Permafrost-affected by the soil class the profile's RUS code points to in the soil map table: (reasons, text)."""
    if not c:
        return [], None
    names = " | ".join(f"{k}: {c[k]}" for k in ("RUS_TNAME", "ENG_NAME", "WRB_TNAME", "WRB_NAME", "FAO_NAME", "US_TNAME", "US_NAME") if c.get(k))
    why = []
    if re.search(r"cryosol|gryosol", (c.get("WRB_TNAME") or "") + " " + (c.get("WRB_NAME") or ""), re.I):
        why.append("wrb_cryosols")
    if re.search(r"gelic", " ".join(c.get(k) or "" for k in ("WRB_TNAME", "WRB_NAME", "FAO_NAME")), re.I):
        why.append("gelic_in_wrb_or_fao_name")
    if re.search(r"gelic|gelisol", (c.get("US_TNAME") or "") + " " + (c.get("US_NAME") or ""), re.I):
        why.append("gelic_or_pergelic_in_us_taxonomy_name")
    return why, names


def iiasa(rn):
    C = rn.ctx("iiasa_russia")
    d = RAW / IIASA_DIR
    prof, smap = d / IIASA_PROFILES, d / IIASA_MAP
    for p in (prof, smap):
        if not p.exists():
            raise FileNotFoundError(f"{p} not found: run hpc/fetch_soils.py first")
    labels, blocks = iiasa_blocks(prof, C)
    rn.iiasa_blocks = blocks
    for fld, want in IIASA_LABELS.items():
        got = labels.get(fld, "")
        if not got.startswith(want):
            raise RuntimeError(f"{prof.name}: field {fld} is labelled {got!r} in the header record, expected {want!r}: the layout changed")
    cls = {}
    for _i, r in dbf_records(smap):
        cls.setdefault(r.get("RUS_CODE"), r)
    C.read["profile_blocks_in_file"] = len(blocks)
    C.read["horizon_records_in_file"] = sum(len(b["rows"]) for b in blocks)
    C.read.update({f"profiles_dbf_{k}": v for k, v in dbf_counts(prof).items()})
    fr_lat = [iiasa_minutes(b["rows"][0][1].get("N2")) for b in blocks]
    fr_lon = [iiasa_minutes(b["rows"][0][1].get("N3")) for b in blocks]
    mins = [x[1] for x in fr_lat + fr_lon if x]
    unparsed = sum(1 for x in fr_lat + fr_lon if not x)
    as_minutes = bool(mins) and max(mins) <= 59
    C.extra["coordinate_check"] = {"values_checked": len(mins), "values_not_in_dd_comma_form": unparsed, "largest_fractional_part": max(mins) if mins else None,
                                   "fractional_parts_above_59": sum(1 for x in mins if x > 59), "read_as": "degrees and minutes" if as_minutes else "decimal degrees"}
    # ------------------------------------------------------------------ selection
    reasons, texts, unclassified = {}, {}, 0
    for k, b in enumerate(blocks):
        code = b["rows"][0][1].get("N1")
        why, txt = iiasa_class(cls.get(code))
        if code not in cls:
            unclassified += 1
        texts[k] = txt
        if why:
            reasons[k] = why
    sel = sorted(reasons)
    C.counts.update({"available_profile_blocks": len(blocks), "available_horizon_records": C.read["horizon_records_in_file"],
                     "profile_blocks_whose_RUS_code_is_not_in_the_soil_map_unclassified": unclassified,
                     "selected_profile_blocks_before_location_checks": len(sel)})
    for k in sel:
        for w in reasons[k]:
            C.counts[f"selected_by:{w}"] += 1
    try:
        C.extra["soilchar_table_not_loaded"] = dbf_counts(d / IIASA_SOILCHAR) if (d / IIASA_SOILCHAR).exists() else "file not present"
    except Exception as e:                                          # the gap-filled table is only reported
        C.extra["soilchar_table_not_loaded"] = f"unreadable: {e}"
    src = add_source(
        rn, "iiasa_russia", IIASA_SRC, IIASA_DOI,
        "Stolbovoi, V. and Savin, I. (2002): Land Resources of Russia -- Maps of Soil Characteristics, Version 1 (GGD601), soil reference profile "
        "database (234 measured soil profiles, compiled for the Land Resources of Russia CD-ROM by the International Institute for Applied Systems "
        "Analysis and the Russian Academy of Sciences); the Cryosol (permafrost-affected, WRB / Gelic) profiles are loaded. Boulder, Colorado USA: "
        f"NSIDC. https://doi.org/{IIASA_DOI}",
        2002, "licensing_unknown",
        "Data and documentation (c) 2002 copyright International Institute for Applied Systems Analysis and the Russian Academy of Sciences (NSIDC user "
        "guide). NSIDC: 'As a condition of using these data, you must cite' Stolbovoi & Savin (2002). No open licence is stated: treat as internal until "
        "the PI has checked it with IIASA (RELEASE GATE). IIASA's own pages for the Russia CD were not reachable on 2026-10-13; the data come from NSIDC.",
        prof,
        "Table 1 of the source (measured values; -1 = missing) loaded for the profiles whose soil class (RUS code -> soil map table) is a WRB Cryosol or "
        "carries 'Gelic' in its WRB / FAO / US name. Table 2 (ggd601_soilchar.dbf: values with defaults where measured data are lacking) is NOT loaded. "
        "Coordinates are degrees,minutes. Mass bases and most units are not stated by the source.",
        handle="https://nsidc.org/data/ggd601/versions/1", source_type="dataset", manifest_key=("iiasa_russia", IIASA_PROFILES),
        shape_note="(Land Resources of Russia soil reference profiles)")
    C.extra["source_id"] = src
    if not src:
        C.notes.append("source bundle rejected: source not loaded")
        return
    cc = C.extra["coordinate_check"]
    C.notes += [
        "the source describes Lat / Long as 'grad' (degrees) but writes 'dd,mm' with a decimal comma: "
        f"{cc['values_checked']} values checked, the largest fractional part is {cc['largest_fractional_part']} and {cc['fractional_parts_above_59']} exceed 59, "
        f"so they are read as {cc['read_as']}. A single digit after the comma (e.g. '157,3') is read as tens of minutes (the trailing zero looks dropped): unverified. "
        "Coordinates are as given, datum not stated ('Datum: None' for the map projection in the user guide); the radius is a convention from the coarsest grid both "
        "coordinates fit (whole degrees, 30 minutes, else 1 minute): PI to confirm",
        "Table 2 (default-filled) is not loaded; Table 1 holds measured values only: -1 and blank mean missing and are counted, not loaded",
        f"profile blocks: a record with a latitude starts a profile; the file has {len(blocks)} such blocks and the documentation names 234 profiles"
        f"{' (more blocks than profiles)' if len(blocks) > 234 else ''}: repeated blocks (same soil code and coordinates) are reported by an identity "
        "assertion / qc_issue, nothing is dropped",
        "organic horizons whose five size fractions are all 0 (sum 0): not determined, not loaded as 0",
        "particle-size classes follow the source's own upper limits per row (clay <1 micrometre, silt to 10, sand fractions to 50, 250, 1000 micrometres; esd columns) and are "
        "loaded as grain_size_class_fraction with those limits in variable_as_given (they are not the USDA/WRB clay, silt and sand)",
        "mass bases: none stated by the source for any value; carbon, nitrogen, CaCO3 and the size fractions are 'percent' of an unstated soil mass; the size "
        "fractions sum to 100 where all five are present",
        "bulk density has no unit in the source: loaded with the placeholder unit '(unit not stated)' (no normalised value) into bulk_density_unspecified",
        "method codes are the source's (A3, A31, A4, A7 ...); only the ones the attribute list defines have a description; a leading '?' in the data is kept in "
        "the method name (uncertain code)",
        f"not loaded as measurements (kept verbatim in occurrence.extra_as_given): {IIASA_NOT_LOADED}"]
    matcher = rn.matcher if MATCH else None
    if matcher:
        matcher.exclude_source(src)
    K = {"src": src, "meth_rows": {}, "as_minutes": as_minutes, "cls": cls, "labels": labels, "path": prof, "sigs": {}}
    todo = []
    for k in sel:
        b0 = blocks[k]["rows"][0][1]
        loc = iiasa_location(b0.get("N2"), b0.get("N3"), as_minutes)
        if loc is None:
            C.skip("selected profile block", 1, "coordinates cannot be read")
            continue
        todo.append((k, loc))
    C.read["profile_blocks_selected_and_loadable"] = len(todo)
    todo = lim(todo)
    for ch in range(0, len(todo), CHUNK):
        part = todo[ch: ch + CHUNK]
        bn = f"iiasa_russia_profiles_{ch // CHUNK:04d}"
        b = Bundle(bn, f"IIASA Land Resources of Russia Cryosol reference profiles {ch + 1}-{ch + len(part)}", "pedon_compilation",
                   ["built by hpc/soils_adapter.py", "Table 1 (measured values) only; -1 = missing; coordinates are degrees,minutes; no mass basis stated by the source",
                    "profile = a record with a latitude plus the records below it without one; one sampling feature (pit) per profile"])
        news = [iiasa_profile(rn, b, C, K, blocks[k], loc, reasons[k], texts[k]) for k, loc in part]
        iiasa_duplicates(rn, b, C, K, news)
        if matcher:
            for new in news:
                C.counts["identity_pedons_examined"] += 1
                props = matcher.propose(new)
                if props:
                    identity_rows(rn, b, "iiasa_russia", new, props)
        rn.load("iiasa_russia", bn, b)


def iiasa_method(b, K, code):
    row = K["meth_rows"].get(code)
    if row is None:
        base = code.lstrip("?")
        text = IIASA_METHOD_TEXT.get(base)
        row = {"method_id": ids.stable("mth", "soils", K["src"], f"iiasa:{code}"), "method_code": None,
               "name_as_given": (f"{code}: {text}" if text and code == base else f"{code}" + (f": {text} (uncertain code, '?' in the data)" if text else "")),
               "instrument": None, "standard_ref": "Land Resources of Russia soil reference profiles, attribute list (NSIDC GGD601 'Description of Russian Soils', Appendix)",
               "description": "method code as given in the 'cod' column that follows the value; " + (f"the attribute list defines it as {text}" if text else
                              "the attribute list does not define this code (the doc names other codes for some attributes)"), "source_id": K["src"]}
        K["meth_rows"][code] = row
    b.add("method", row)
    return row["method_id"]


def iiasa_profile(rn, b, C, K, block, loc, why, cls_text):
    src = K["src"]
    start, rows = block["start"], block["rows"]
    b0 = rows[0][1]
    lat, lon, unc, acc, lnote = loc
    code = b0.get("N1")
    fid, sid_ = ids.stable("sf", "iiasa", start), ids.stable("site", "iiasa", start)
    label = f"RUS {code}, record {start}"
    crs = ("degrees,minutes written 'dd,mm' with a decimal comma (the source calls them 'grad'); " + lnote + "; datum not stated")
    elev = fnum(b0.get("N4"))
    note = (f"Land Resources of Russia soil reference profile (record {start} of ggd601_profiles.dbf, soil code {code}); soil class: {cls_text or 'RUS code not in the soil map'}; "
            f"selected by: {', '.join(why)}; land use {b0.get('N10') or 'not given'}; parent material {b0.get('N9') or 'not given'}. {lnote}.")
    add_site_sf(b, site_id=sid_, sf_id=fid, name=label, lat=lat, lon=lon, acc=acc, unc=round(unc, 1), basis="inferred_from_decimal_precision",
                coords=f"{b0.get('N2')} {b0.get('N3')}", crs=crs, sf_type="pit", label=label, region=None, country="RU",
                site_note="coordinates and radius: " + lnote, surface_elevation_m=elev, elevation_datum=None,
                depth_zero_ref="soil surface (the source gives horizon depth ranges in cm and does not say where depth 0 is)", note=note)
    C.expect["pedons"] += 1
    C.loaded.add(start)
    profile_fields = {k: b0.get(k) for k in ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11") if b0.get(k)}
    extra = {"profile_fields_as_printed": {K["labels"].get(k, k): v for k, v in profile_fields.items()}, "psdb_selected_by": why, "soil_class": cls_text}
    add_occurrence(b, src, "sampling_feature", fid, f"ggd601_profiles.dbf: record {start}", label=label, lat=b0.get("N2"), lon=b0.get("N3"),
                   elev=b0.get("N4"), extra=extra)
    for w in why:
        C.counts[f"profiles_built_by:{w}"] += 1
    horizons, values, sig = [], {}, []
    for rec, r in rows:
        C.read["horizon_records_of_selected_profiles"] += 1
        hname = r.get("N12") or None
        dep = (r.get("N13") or "").strip()
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)-(\d+(?:[.,]\d+)?)", dep)
        top, bot = (fnum(m.group(1)), fnum(m.group(2))) if m else (None, None)
        iid, sid = ids.stable("int", fid, "rec", rec), ids.stable("smp", fid, "rec", rec)
        loc_r = f"ggd601_profiles.dbf: record {rec}"
        mat = "MAT_ORG" if (hname or "") in ("O", "H", "T") else "MAT_SED"
        b.add("interval", {"interval_id": iid, "sf_id": fid, "interval_kind": "soil_horizon", "label_as_given": hname or f"record {rec}",
                           "description_as_given": f"Depth={dep}" if dep else None, "soil_horizon_as_given": hname, "host_material_code": mat,
                           "frozen_state": "unknown", "source_id": src, "source_locator": loc_r,
                           "note": "horizon name in the Russian national nomenclature as given ('?' = unknown); the source does not say whether the horizon was frozen"})
        C.expect["intervals"] += 1
        b.add("sample", {"sample_id": sid, "label": f"{label} / {hname or '?'} {dep}", "sf_id": fid, "interval_id": iid, "sample_kind": "field_sample",
                         "material_type_code": mat, "material_as_given": None, "physical_status": "unknown", "existence_evidence": "described_in_literature",
                         "note": "horizon-level values compiled from the literature by the Land Resources of Russia authors (column 'Sorce' holds the source code); "
                                 "material: " + ("organic horizon name (O, H, T)" if mat == "MAT_ORG" else "default: mineral soil material")})
        C.expect["samples"] += 1
        occ = ids.stable("occ", "sample", sid, src, loc_r)
        if m:
            add_depth(b, src, interval_id=iid, top=top, bottom=bot)
            if add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
                C.counts["position_rows_loaded"] += 2
            else:
                b.qc("sample", sid, "position_order", f"depth range {dep}: top > bottom (cm, as given): no position row loaded")
                C.flags["depth_top_gt_bottom"] += 1
        else:
            C.counts["horizon_records_with_unreadable_depth"] += 1
            b.qc("sample", sid, "depth_unreadable", f"the Depth field is {dep!r}, not 'top-bottom' (cm): no position row loaded; the record may be misaligned", "info")
        horizons.append((top, bot, sid))
        vals, used = {}, set()
        # ---- particle-size classes
        psd_vals = [r.get(f) for f, *_ in IIASA_PSD_FIELDS]
        nums = [fnum(x) for x in psd_vals]
        psd_zero = all(x is not None for x in nums) and all(x == 0 for x in nums)
        for (f, nm, lo_f, hi_f), raw in zip(IIASA_PSD_FIELDS, psd_vals):
            used.add(f)
            if raw in (None, "") or raw in IIASA_MISSING:
                C.counts["missing_values_not_loaded"] += 1
                continue
            if psd_zero:
                C.counts["psd_all_zero_values_not_loaded"] += 1
                continue
            lo = (r.get(lo_f) or "").strip() if lo_f else "0"
            hi = (r.get(hi_f) or "").strip()
            lim_txt = f"{lo or '?'}-{hi or '?'} micrometre (esd upper limits as given in the row)" if lo_f else f"<{hi or '?'} micrometre (esd upper limit as given in the row)"
            x = fnum(raw)
            fl = plausibility("grain_size_class_fraction", x)
            if x == 0:
                C.counts["zero_values_loaded_as_given:grain_size_class_fraction"] += 1      # visibility only
            row = add_measurement(b, src, subj=("sample_id", sid), var="grain_size_class_fraction",
                                  given=f"{K['labels'].get(f, f).upper()} | {nm} content (%), size class {lim_txt}; the mass basis is NOT stated (the five classes sum to 100)",
                                  raw=raw, unit="%", locator=f'ggd601_profiles.dbf: column "{K["labels"].get(f, f)}" (field {f})', loc=f"record {rec}", occ=occ,
                                  flag="questionable" if fl else "unchecked", note=("; ".join(t for _, t in fl) + "; value kept as given") if fl else None)
            if row:
                C.expect["measurements"] += 1
                rn.consider_spot("iiasa_russia", (row["measurement_id"], rec, f, raw, "%", "grain_size_class_fraction", hname))
        if psd_zero:
            C.counts["horizons_with_all_zero_size_fractions_not_loaded"] += 1
        # ---- the other mapped values
        for f, var, unit, label_t, mf, derived, deriv in IIASA_VARS:
            used.add(f)
            raw = r.get(f)
            if raw in (None, ""):
                continue
            if raw in IIASA_MISSING:
                C.counts["missing_values_not_loaded"] += 1
                continue
            x = fnum(raw)
            if x is None:
                C.counts[f"non_numeric_value_not_loaded:{K['labels'].get(f, f)}"] += 1
                continue
            code_m = (r.get(mf) or "").strip()
            mid = iiasa_method(b, K, code_m) if code_m else None
            if not code_m:
                C.counts["measurements_without_a_method_code"] += 1
            fl = plausibility(var, x)
            if x == 0:
                C.counts[f"zero_values_loaded_as_given:{var}"] += 1      # visibility only: a zero may be a real zero or a missing-value code
            for c_, _t in fl:
                C.flags[f"{var}:{c_}"] += 1
            row = add_measurement(b, src, subj=("sample_id", sid), var=var, given=label_t, raw=raw, unit=unit,
                                  locator=f'ggd601_profiles.dbf: column "{K["labels"].get(f, f)}" (field {f})', loc=f"record {rec}", occ=occ, method=mid, derived=derived,
                                  derivation=deriv, flag="questionable" if fl else "unchecked", note=("; ".join(t for _, t in fl) + "; value kept as given") if fl else None)
            if row:
                C.expect["measurements"] += 1
                if var in Matcher.FINGERPRINT_VARS:
                    vals.setdefault(var, x)
                rn.consider_spot("iiasa_russia", (row["measurement_id"], rec, f, raw, unit, var, hname))
        used |= {"N15", "N17", "N19", "N21", "N23"}                   # the upper size limits are used in the labels of the size classes
        for f, v in r.items():
            if f not in used and v and f not in ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11", "N12", "N13") and not (v in IIASA_MISSING):
                C.kept_verbatim[f"{f} ({K['labels'].get(f, f)})"] += 1
        extra_l = {"record_fields_as_printed": {K["labels"].get(k, k): v for k, v in r.items()
                                                if v and k not in used and k not in ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11")}}
        add_occurrence(b, src, "sample", sid, loc_r, label=f"{hname or '?'} {dep}", extra=extra_l)
        values[sid] = vals
        sig.append((hname, dep, tuple(r.get(f) for f in ("N27", "N29", "N31", "N35", "N14", "N16", "N64"))))
    return {"sf_id": fid, "lat": lat, "lon": lon, "unc": unc, "ids": [], "horizons": horizons, "values": values,
            "_sig": (code, b0.get("N2"), b0.get("N3"), tuple(sig)), "_coord": (code, b0.get("N2"), b0.get("N3"))}


def iiasa_duplicates(rn, b, C, K, news):
    """Profile blocks of the file that repeat an earlier one (same soil code and coordinates): identical horizon values -> same_as
    (probable), else co_located_sibling (possible). Within this source only; nothing is dropped."""
    for new in news:
        sf = new["sf_id"]
        for key, store, relation, conf, text in (("_sig", K["sigs"], "same_as", "probable",
                                                 "identical soil code, coordinates, horizon names, depths and values in two profile blocks of the same file"),
                                                ("_coord", K.setdefault("coords", {}), "co_located_sibling", "possible",
                                                 "same soil code and coordinates but different horizon values in two profile blocks of the same file")):
            prev = store.get(new[key])
            if prev is None:
                store[new[key]] = sf
                continue
            if key == "_coord" and K["sigs"].get(new["_sig"]) not in (None, sf):
                continue                                           # already asserted as identical
            aid = ids.stable("asr", "sampling_feature", sf, prev, relation)
            b.add("identity_assertion", {"assertion_id": aid, "entity_kind": "sampling_feature", "a_id": sf, "b_id": prev, "relation": relation,
                                         "confidence": conf, "evidence": jdump([text]), "conflict_note": None, "asserted_by": RAISED_BY, "asserted_on": TODAY})
            rn.identity["iiasa_russia"][f"within_source_{relation}_{conf}"] += 1
            b.qc("sampling_feature", sf, "possible_duplicate_profile", f"{text} (the other block is {prev}); both loaded", "info")
            C.flags["profile_blocks_repeating_an_earlier_block"] += 1


# ================================================================================================================
# vocabulary, post-load spot checks, reconciliation, main
# ================================================================================================================
USED_CODES = {
    "licence": ("OGL-Canada-2.0", "licensing_unknown"),
    "sampling_feature_type": ("pit",),
    "material_type": ("MAT_SED", "MAT_ORG", "MAT_ICE", "MAT_ROCK"),
    "location_accuracy": ("rounded_coordinates", "precise_method_unstated", "uncertainty_unknown"),
    "method": ("elemental_analysis_combustion", "potentiometric_ph", "bulk_density_mass_volume"),
    "variable": tuple(sorted({m[2] for m in KSSL_MAP} | {v[1] for v in NPDB_CHEM} | {v[1] for v in NPDB_PHYS} | {v[1] for v in IIASA_VARS}
                             | {"grain_size_class_fraction"})),
}


def _bal(source_rows, in_db, skipped):
    return {"source_rows": source_rows, "in_database": in_db, "skipped": skipped, "balanced": source_rows == in_db + skipped}


def _one(con, sql, *p):
    return con.execute(sql, p).fetchone()[0]


def recon_kssl(rn, C, sid):
    con = rn.con
    skip = lambda what: sum(s["count"] for s in C.skipped if s["what"] == what)
    return {"selected_pedons": _bal(C.counts["selected_pedons_before_location_checks"],
                                    _one(con, "SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid), skip("selected pedon")),
            "layers_of_loaded_pedons": _bal(C.read["layers_of_selected_pedons"],
                                            _one(con, "SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid), skip("layer")),
            "intervals_built": _bal(C.expect["intervals"], _one(con, "SELECT COUNT(*) FROM interval WHERE source_id=?", sid), 0),
            "measurements_built": _bal(C.expect["measurements"], _one(con, "SELECT COUNT(*) FROM measurement WHERE source_id=?", sid), 0),
            "note": "a --limit run does not balance, by design"}


def recon_npdb(rn, C, sid, T):
    con, loaded = rn.con, C.loaded
    skip = lambda what: sum(s["count"] for s in C.skipped if s["what"] == what)
    hz = sum(1 for r in T["Horizons"] if r["PEDON_ID"] in loaded)
    lab = len({(r["PEDON_ID"], r["LAYER_ID"]) for nm in ("Chemical", "Physical") for r in T[nm] if r["PEDON_ID"] in loaded and r.get("LAYER_ID")})
    return {"selected_pedons": _bal(C.counts["selected_pedons_before_location_checks"],
                                    _one(con, "SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid), skip("selected pedon")),
            "horizon_rows_of_loaded_pedons_recounted_from_Horizons_csv": _bal(hz, _one(con, "SELECT COUNT(*) FROM interval WHERE source_id=?", sid), 0),
            "lab_layers_of_loaded_pedons_recounted_from_Chemical_and_Physical_csv": _bal(
                lab, _one(con, "SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid), 0),
            "measurements_built": _bal(C.expect["measurements"], _one(con, "SELECT COUNT(*) FROM measurement WHERE source_id=?", sid), 0),
            "note": "a --limit run does not balance, by design"}


def recon_iiasa(rn, C, sid, blocks):
    con, loaded = rn.con, C.loaded
    skip = lambda what: sum(s["count"] for s in C.skipped if s["what"] == what)
    hz = sum(len(b["rows"]) for b in blocks if b["start"] in loaded)
    return {"selected_profile_blocks": _bal(C.counts["selected_profile_blocks_before_location_checks"],
                                            _one(con, "SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
                                            skip("selected profile block")),
            "horizon_records_of_loaded_profiles_recounted_from_the_dbf": _bal(hz, _one(con, "SELECT COUNT(*) FROM interval WHERE source_id=?", sid), 0),
            "samples": _bal(hz, _one(con, "SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid), 0),
            "measurements_built": _bal(C.expect["measurements"], _one(con, "SELECT COUNT(*) FROM measurement WHERE source_id=?", sid), 0),
            "note": "a --limit run does not balance, by design"}


def dbf_cell(path, rec, field):
    """Independent re-read of one cell of a dBase III file (own parser, for the post-load spot check)."""
    b = Path(path).read_bytes()
    nrec, hlen, rlen = struct.unpack("<IHH", b[4:12])
    pos, off = 32, 1
    while b[pos] != 0x0D:
        name, ln = b[pos:pos + 11].split(b"\0")[0].decode("ascii"), b[pos + 16]
        if name == field:
            raw = b[hlen + rec * rlen + off: hlen + rec * rlen + off + ln]
            return raw.decode("cp1251", "replace").strip(" \x00")
        off += ln
        pos += 32
    return None


def verify_spots(rn):
    out, cache = {}, {}
    for comp, recs in rn.spot.items():
        res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
        for rec in recs:
            res["checked"] += 1
            mid = rec[0]
            try:
                m = rn.con.execute("SELECT value_as_given, unit_as_given, variable_code, sample_id FROM measurement WHERE measurement_id=?", (mid,)).fetchone()
                if m is None:
                    res["failed"].append({"measurement_id": mid, "problem": "not in database"})
                    continue
                lab = rn.con.execute("SELECT label FROM sample WHERE sample_id=?", (m[3],)).fetchone()
                lab = lab[0] if lab else None
                if comp == "kssl":
                    _m, table, col, lk, labsamp, unit, var = rec
                    con2 = cache.setdefault("kssl", sqlite3.connect(f"file:{(RAW / 'kssl' / KSSL_FILE).as_posix()}?mode=ro&immutable=1", uri=True))
                    cols = [r[1] for r in con2.execute(f'PRAGMA table_info("{table}")')]
                    kc = "layer_key" if "layer_key" in cols else "labsampnum"
                    vals = [fmt_num(v[0]) for v in con2.execute(f'SELECT "{col}" FROM "{table}" WHERE "{kc}" = ? AND "{col}" IS NOT NULL', (lk if kc == "layer_key" else labsamp,))]
                    ok = m[0] in vals and m[1] == unit and m[2] == var and lab == labsamp
                    ex = {"file": KSSL_FILE, "table": table, "key": f"{kc}={lk if kc == 'layer_key' else labsamp}", "column": col, "file_cells": vals, "database_value": m[0],
                          "unit": m[1], "variable": m[2], "sample_label_in_database": lab, "labsampnum_in_file": labsamp}
                elif comp == "npdb":
                    _m, fname, col, pid, lid, row_no, raw, unit, var = rec
                    if fname not in cache:
                        cache[fname] = list(csv.reader(io.StringIO(zipfile.ZipFile(RAW / "npdb" / NPDB_ZIP).read(fname).decode("utf-8-sig"), newline="")))
                    rows = cache[fname]
                    hdr = [h.strip() for h in rows[0]]
                    r = rows[row_no]
                    cell = r[hdr.index(col)].strip()
                    ok = cell == m[0] and r[hdr.index("PEDON_ID")].strip() == pid and r[hdr.index("LAYER_ID")].strip() == lid and m[1] == unit and m[2] == var and lab == f"{pid}-{lid}"
                    ex = {"file": fname, "row": row_no, "pedon_id": pid, "layer_id": lid, "column": col, "file_cell": cell, "database_value": m[0], "unit": m[1],
                          "variable": m[2], "sample_label_in_database": lab}
                else:
                    _m, recno, field, raw, unit, var, hname = rec
                    cell = dbf_cell(RAW / IIASA_DIR / IIASA_PROFILES, recno, field)
                    hz = rn.con.execute("SELECT i.soil_horizon_as_given FROM sample s JOIN interval i ON i.interval_id = s.interval_id WHERE s.sample_id=?", (m[3],)).fetchone()
                    ok = cell == m[0] and m[1] == unit and m[2] == var and (hz[0] if hz else None) == hname
                    ex = {"file": IIASA_PROFILES, "record": recno, "field": field, "file_cell": cell, "database_value": m[0], "unit": m[1], "variable": m[2],
                          "horizon_in_file": hname, "horizon_in_database": hz[0] if hz else None}
                res["passed"] += bool(ok)
                if not ok:
                    res["failed"].append(ex)
                res["examples"].append(ex)
            except Exception as e:                              # a re-read problem is a failed check, not a crash
                res["failed"].append({"measurement_id": mid, "problem": f"{type(e).__name__}: {e}"[:300]})
        out[comp] = res
    for c in cache.values():
        if isinstance(c, sqlite3.Connection):
            c.close()
    return out


def per_source_counts(con, sid):
    q = lambda sql, *p: con.execute(sql, p).fetchone()[0]
    return {"sampling_features_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
            "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
            "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
            "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
            "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
            "measurements_by_variable": dict(con.execute("SELECT variable_code, COUNT(*) FROM measurement WHERE source_id=? GROUP BY 1 ORDER BY 2 DESC", (sid,)).fetchall()),
            "measurements_with_method": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND method_id IS NOT NULL", sid),
            "measurements_derived": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND is_derived=1", sid),
            "measurements_flagged_questionable": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND qc_flag='questionable'", sid),
            "methods": q("SELECT COUNT(*) FROM method WHERE source_id=?", sid),
            "qc_issues_of_this_adapter_on_its_entities": q("SELECT COUNT(*) FROM qc_issue WHERE raised_by=? AND entity_id IN (SELECT sf_id FROM sampling_feature WHERE sf_id IN "
                                                           "(SELECT entity_id FROM occurrence WHERE source_id=?) UNION SELECT sample_id FROM sample WHERE sample_id IN "
                                                           "(SELECT entity_id FROM occurrence WHERE source_id=?))", RAISED_BY, sid, sid),
            "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid),
            "location_accuracy_classes": dict(con.execute("SELECT s.location_accuracy_code, COUNT(*) FROM sampling_feature f JOIN site s ON s.site_id=f.site_id WHERE f.sf_id IN "
                                                          "(SELECT entity_id FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?) GROUP BY 1", (sid,)).fetchall()),
            "uncertainty_basis": dict(con.execute("SELECT f.uncertainty_basis, COUNT(*) FROM sampling_feature f WHERE f.sf_id IN "
                                                  "(SELECT entity_id FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?) GROUP BY 1", (sid,)).fetchall())}


def manifest_check(raw):
    """Do the files under $DATA/raw/soils match the size (and, below 200 MB, the sha256) of the fetch manifest?"""
    mp = Path(raw) / "manifest.csv"
    if not mp.exists():
        return {"manifest": "not found: inputs not verified against fetch_soils.py's manifest"}
    rows = [r for r in csv.DictReader(open(mp, encoding="utf-8", newline="")) if r.get("status") == "ok"]
    bad, checked_hash = [], 0
    for r in rows:
        p = Path(raw) / r["source_id"] / r["file"]
        if not p.exists():
            if r["file"] != KSSL_FILE.replace(".sqlite3", ".zip"):          # the 1-2 GB zip is deleted after unpacking
                bad.append(f"{r['source_id']}/{r['file']}: missing")
        elif p.stat().st_size != int(r["bytes"]):
            bad.append(f"{r['source_id']}/{r['file']}: {p.stat().st_size} bytes, the manifest says {r['bytes']}")
        elif p.stat().st_size < 200_000_000:
            checked_hash += 1
            if digest(p, "sha256") != r["sha256"]:
                bad.append(f"{r['source_id']}/{r['file']}: sha256 differs from the manifest")
    return {"manifest_rows_ok": len(rows), "sha256_checked_for_files_below_200_MB": checked_hash, "problems": bad}


SOURCES = {"kssl": ("kssl", kssl), "npdb": ("npdb", npdb), "iiasa": ("iiasa_russia", iiasa)}
SRC_ID = {"kssl": KSSL_SRC, "npdb": NPDB_SRC, "iiasa_russia": IIASA_SRC}


def main():
    global LIMIT, RAW, BUNDLES, CHUNK, MATCH
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list of: " + ",".join(SOURCES))
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--summary", default=str(OUT / "summary_soils.json"))
    ap.add_argument("--raw", default=str(RAW), help="directory written by hpc/fetch_soils.py")
    ap.add_argument("--limit", type=int, default=0, help="first N selected pedons of each source (smoke tests only)")
    ap.add_argument("--chunk", type=int, default=CHUNK, help="pedons per bundle")
    ap.add_argument("--no-match", action="store_true", help="write no identity assertions")
    a = ap.parse_args()
    LIMIT, RAW, CHUNK, MATCH, db, t0 = a.limit, Path(a.raw), a.chunk, not a.no_match, Path(a.db), time.time()
    chosen = [c for c in (a.only.split(",") if a.only else SOURCES) if c]
    assert all(c in SOURCES for c in chosen), f"--only takes {list(SOURCES)}"
    for p in (BUNDLES, db.parent, Path(a.summary).parent):
        p.mkdir(parents=True, exist_ok=True)
    existed = db.exists()
    if existed:                                                 # append to the existing database, never recreate it
        con = sqlite3.connect(db)
        con.execute("PRAGMA foreign_keys = ON")
    else:
        con = loader.create_db(db)
    vocab = loader.vocab_of(con)
    refreshed = 0
    if any(c not in vocab.get(slot, set()) for slot, codes in USED_CODES.items() for c in codes):
        refreshed = loader.load_vocab(con)                      # INSERT OR REPLACE from nomenclature/vocab: only adds or updates terms
        con.commit()
        vocab = loader.vocab_of(con)
    missing = [(slot, c) for slot, codes in USED_CODES.items() for c in codes if c not in vocab.get(slot, set())]
    if missing:
        sys.exit(f"vocabulary terms missing in nomenclature/vocab: {missing}")
    known = {t: set() for t in validator.PK}                    # filled lazily: Runner.load asks the database per bundle
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    rn = Runner(con, known, vocab)
    failed, no_input = {}, {}
    for key in chosen:
        comp, fn = SOURCES[key]
        t1 = time.time()
        rn.matcher = Matcher(con) if MATCH else None            # re-read: the sources loaded earlier in this run are candidates too
        try:
            fn(rn)
        except FileNotFoundError as e:                          # the fetch job did not deliver this source
            no_input[comp] = str(e)[:400]
            print(comp, "NOT RUN, input missing:", no_input[comp], flush=True)
        except Exception as e:                                  # changed input or a bug: log and carry on with the next
            import traceback
            failed[comp] = f"{type(e).__name__}: {e}"[:700]
            print(traceback.format_exc()[-1800:], flush=True)
        print(comp, "done" if comp not in failed and comp not in no_input else ("FAILED " + failed[comp] if comp in failed else "not run"),
              f"{time.time() - t1:.0f} s", dict(rn.stats[comp]["loaded"]), flush=True)
    loader.finalize(con)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    summary = {"run": {"database": str(db), "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": LIMIT,
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"), "seconds": round(time.time() - t0),
                       "build_failed": failed, "not_run_input_missing": no_input, "raw_dir": str(RAW),
                       "identity_matching": "on" if MATCH else "off (--no-match)",
                       "conventions_for_pi_sign_off": {
                           "kssl_radius_floor_m": 10.0,
                           "kssl_radius": "precision of the lab_site DMS fields (seconds, minutes, degrees) or of the decimals, whichever applies; where the standardized and the NASIS "
                                          "coordinates of a pedon differ by more than that, the radius is the distance (basis inferred_from_conflicting_sources; above 5 km the class is uncertainty_unknown)",
                           "kssl_gelisols": "Northern Hemisphere Gelisols at every latitude are loaded; 'gelisol_north_of_50N' is recorded as a reason so the others can be filtered",
                           "kssl_licence": "licence_code left empty: the vocabulary has no public-domain term (the note states the US Government public-domain label)",
                           "npdb_radius": "CONF_METRS as stated; blank = convention radius %.0f m (the largest value NPDB states), basis class_default_convention; how many pedons and which DATASET_ID: "
                                          "sources.npdb.extra (selected_pedons_with_blank_or_zero_CONF_METRS, DATASET_ID_of_those_pedons)" % NPDB_BLANK_CONF_RADIUS_M,
                           "npdb_selection": "pedons selected only by latitude (north of 55 N) are boreal soils that need not be permafrost-affected: filter on psdb_selected_by",
                           "iiasa_radius": "half cell of the coarsest grid both coordinates fit: whole degrees (1 degree), minutes 0/30 (0.5 degree), else 1 minute",
                           "iiasa_licence": "licensing_unknown: (c) IIASA and the Russian Academy of Sciences, citation required by NSIDC, no open licence stated (release gate)",
                           "identity_matching": f"pairs examined only when the combined location uncertainty is at most {MAX_MATCH_UNC_M:.0f} m; horizon boundaries agree within {DEPTH_TOL_CM:g} cm; "
                                                "certain = shared pedon id + location (+ depths where the other pedon has them), probable = location + depths, possible = weaker"}},
               "sources": {}, "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in
                                            ("site", "sampling_feature", "interval", "sample", "aggregate", "measurement", "occurrence", "position", "method", "source",
                                             "source_citation", "qc_issue", "identity_assertion", "alternate_identifier")}}
    for key in chosen:
        comp = SOURCES[key][0]
        st, C = rn.stats[comp], rn.ctxs.get(comp) or Ctx(comp)
        sid = C.extra.get("source_id")
        try:
            if sid and comp == "kssl":
                recon = recon_kssl(rn, C, sid)
            elif sid and comp == "npdb":
                recon = recon_npdb(rn, C, sid, rn.npdb_tables)
            elif sid and comp == "iiasa_russia":
                recon = recon_iiasa(rn, C, sid, rn.iiasa_blocks)
            else:
                recon = None
        except Exception as e:
            recon = {"error": f"{type(e).__name__}: {e}"[:300]}
        avail = {k: v for k, v in C.counts.items() if k.startswith("available_") or k.startswith("selected_") or k.startswith("not_selected") or k.startswith("profile_blocks_whose")}
        summary["sources"][comp] = {
            "source_id": sid, "build_failed": failed.get(comp), "not_run_input_missing": no_input.get(comp),
            "available_vs_selected": avail,
            "rows_read": dict(C.read), "loaded_this_run": dict(st["loaded"]), "already_in_db_dropped": dict(st["already_in_db"]),
            "bundles": {"loaded": st["bundles_loaded"], "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
            "rejected": st["rejected"], "measurements_by_variable": dict(st["measurements_by_variable"]), "skipped": C.skipped,
            "columns_kept_verbatim_not_loaded_as_measurements": dict(C.kept_verbatim), "flags_on_loaded_rows": dict(C.flags),
            "counts": dict(C.counts), "notes": C.notes, "extra": C.extra,
            "identity_assertions_written_this_run": dict(rn.identity.get(comp, {})),
            "counts_from_database": per_source_counts(con, sid) if sid else None, "reconciliation": recon}
    summary["spot_checks_values_reread_from_the_source_files"] = verify_spots(rn)
    summary["totals_per_source"] = {
        comp: {"available": {k: v for k, v in s["available_vs_selected"].items() if k.startswith("available_") or k.startswith("profile_blocks_whose")},
               "selected_before_location_checks": next((v for k, v in s["available_vs_selected"].items() if k.startswith("selected_") and "before_location_checks" in k), None),
               "loaded_in_database": ({"sampling_features": s["counts_from_database"]["sampling_features_with_occurrence"],
                                       "samples": s["counts_from_database"]["samples_with_occurrence"], "intervals": s["counts_from_database"]["intervals"],
                                       "measurements": s["counts_from_database"]["measurements"], "methods": s["counts_from_database"]["methods"]}
                                      if s["counts_from_database"] else None),
               "bundles_rejected": s["bundles"]["rejected"], "not_loaded_with_reason": s["skipped"]}
        for comp, s in summary["sources"].items()}
    summary["identity"] = {"assertions_in_database_by_this_adapter": dict(con.execute(
        "SELECT entity_kind || ' ' || relation || ' ' || confidence, COUNT(*) FROM identity_assertion WHERE asserted_by=? GROUP BY 1", (RAISED_BY,)).fetchall()),
        "matcher_stats_of_the_last_source": dict(rn.matcher.stats) if rn.matcher else None}
    unbalanced = [f"{c}: {k}" for c, v in summary["sources"].items() for k, e in (v["reconciliation"] or {}).items() if isinstance(e, dict) and "balanced" in e and not e["balanced"]]
    summary["reconciliation_all_balanced"] = not unbalanced
    summary["reconciliation_unbalanced_items"] = unbalanced
    summary["run"]["inputs_checked_against_the_fetch_manifest"] = manifest_check(RAW)
    summary["run"]["rejected_bundles_total"] = sum(v["bundles"]["rejected"] for v in summary["sources"].values())
    bad_spots = {c: v["failed"][:3] for c, v in summary["spot_checks_values_reread_from_the_source_files"].items() if v["failed"]}
    problems, warnings = [], []                                 # what the authors asked to see: nothing failed, nothing rejected, everything balanced
    if failed:
        problems.append(f"sources failed: {failed}")
    for comp, msg in no_input.items():
        # the Russian profiles are optional ("if it can still be downloaded"): a missing input is only a warning when it is the default run
        (warnings if comp == "iiasa_russia" and not a.only else problems).append(f"{comp}: input missing ({msg})")
    if summary["run"]["rejected_bundles_total"]:
        problems.append(f"{summary['run']['rejected_bundles_total']} bundles rejected (see sources.<name>.rejected)")
    if unbalanced:
        problems.append(f"unbalanced reconciliation items: {unbalanced}")
    if bad_spots:
        problems.append(f"spot checks failed: {bad_spots}")
    if summary["run"]["inputs_checked_against_the_fetch_manifest"].get("problems"):
        problems.append(f"input files differ from the fetch manifest: {summary['run']['inputs_checked_against_the_fetch_manifest']['problems']}")
    summary["problems"], summary["warnings"] = problems, warnings
    Path(a.summary).write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    con.close()
    print(json.dumps({"db_counts": summary["db_counts"], "failed": failed, "not_run_input_missing": no_input, "seconds": summary["run"]["seconds"],
                      "bundles_rejected": {c: v["bundles"]["rejected"] for c, v in summary["sources"].items()},
                      "reconciliation_all_balanced": summary["reconciliation_all_balanced"],
                      "spot_checks": {c: f"{v['passed']}/{v['checked']}" for c, v in summary["spot_checks_values_reread_from_the_source_files"].items()}}, indent=1))
    if warnings:
        print("WARNINGS:\n  " + "\n  ".join(warnings), flush=True)
    if problems:
        print("PROBLEMS (exit code 3, so that a job chained with --dependency=afterok does not start):\n  " + "\n  ".join(problems), flush=True)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
