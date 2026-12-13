"""Shared building blocks of the adapters written on 2026-10-13: hpc/msu_tabular_adapter.py and hpc/discovery_adapter.py.

Copied from hpc/compilations_adapter.py and hpc/canada_adapter.py with the same behaviour (those two scripts stay untouched), so that the
conventions are the same everywhere:
  - ids come from gidb.ids.stable, values go through gidb.parse.parse_value, nothing is rounded or converted (value_as_given, unit_as_given);
  - locators: `<file>: row <key column>=<value> #<i>` and `<file>: column "<header as printed>"`;
  - one Bundle per chunk of records, written to $DATA/bundles/<name>/<bundle>.json, validated and loaded by gidb.loader;
  - rows whose primary key is already in the database are dropped before loading, so a second run adds nothing;
  - the database is APPENDED to (created with loader.create_db only when the file is absent);
  - a run ends with a summary JSON, a list of PROBLEMS and exit code 3 when something failed (so that `--dependency=afterok` stops).
Needs PSDB and DATA in the environment (hpc/common.sh). Standard library plus the project's gidb package.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import random
import re
import sqlite3
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, validator  # noqa: E402,F401

DB = PSDB / "db" / "psdb.gpkg"
OUT = PSDB / "hpc" / "out"
TODAY = time.strftime("%Y-%m-%d")
SUMMARY_TABLES = ("site", "sampling_feature", "interval", "sample", "aggregate", "measurement", "occurrence", "position", "method", "source",
                  "source_citation", "qc_issue")

nfc = lambda s: unicodedata.normalize("NFC", s or "")


# ================================================================================================================
# small helpers
# ================================================================================================================
def fnum(s):
    """The number in a cell, read by gidb.parse.parse_value (the one place that decides what a number is: '.5', '5.', '1.2E-05' included); None for anything
    that is not a plain number (a censored value, a range, text, an empty cell). A decimal comma needs parse_value(raw, comma_decimal=True) at the call site."""
    pv = parse.parse_value(s)
    return pv["value_num"] if pv["censoring"] == "none" and pv["value_num"] is not None else None


def jdump(d):
    return json.dumps(d, ensure_ascii=False)


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(s)).strip("_") or "x"


def canon(h):
    """Header key: 'Sample ID', 'sample_id' and 'SampleID' all give 'sampleid'."""
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel_path(p):
    for base in (PSDB, DATA):
        try:
            return Path(p).relative_to(base).as_posix()
        except ValueError:
            pass
    return Path(p).as_posix()


def decode(raw):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def read_csv_rows(path, delimiter=","):
    """(header as printed, rows as lists of strings) of a delimited text file; blank lines dropped."""
    text = decode(Path(path).read_bytes()).replace("\r\n", "\n").replace("\r", "\n")   # bare CR line ends break csv
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    return ([h.strip() for h in rows[0]], rows[1:]) if rows else ([], [])


def read_xlsx(data):
    """{sheet name: rows of strings} from .xlsx bytes. Numbers come back as repr(float), integers as written."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    z = zipfile.ZipFile(io.BytesIO(data))
    sst = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            sst.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    sheets = {}
    for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", ns):
        path = "xl/" + rels[s.get("{%s}id" % ns["r"])].lstrip("/").replace("xl/", "")
        rows = []
        for row in ET.fromstring(z.read(path)).find("m:sheetData", ns):
            cells = {}
            for c in row:
                t, v = c.get("t"), c.find("m:v", ns)
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
                elif v is None or v.text is None:
                    val = ""
                elif t == "s":
                    val = sst[int(v.text)]
                elif t in ("str", "b", "e"):
                    val = v.text
                else:
                    val = v.text
                    if not re.fullmatch(r"-?\d+", val):
                        try:
                            val = repr(float(val))
                        except ValueError:
                            pass
                col = 0
                for ch in re.match(r"[A-Z]+", c.get("r")).group(0):
                    col = col * 26 + ord(ch) - 64
                cells[col - 1] = val
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
        sheets[s.get("name")] = rows
    return sheets


def haversine_m(lat1, lon1, lat2, lon2):
    return parse.haversine_m(lat1, lon1, lat2, lon2)


# ================================================================================================================
# bundle builder, loader runner
# ================================================================================================================
class Bundle:
    def __init__(self, bid, description, shape, notes, raised_by):
        self.d = {"bundle_id": bid, "description": description[:300], "shape": shape, "curation_notes": list(notes)}
        self.seen = defaultdict(set)
        self.raised_by = raised_by

    def add(self, table, row):
        pk = validator.PK.get(table)
        if pk:
            if row[pk] in self.seen[table]:
                return False
            self.seen[table].add(row[pk])
        self.d.setdefault(table, []).append(row)
        return True

    def n(self, table):
        return len(self.d.get(table, []))

    def qc(self, kind, eid, rule, msg, severity="warning"):
        return self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid,
                                     "rule": rule, "severity": severity, "message": msg, "status": "open",
                                     "raised_by": self.raised_by, "raised_on": TODAY})


class Ctx:
    """What one source reports in the summary."""

    def __init__(self, name):
        self.name = name
        self.read, self.flags, self.kept_verbatim, self.counts = Counter(), Counter(), Counter(), Counter()
        self.skipped, self.notes, self.extra = [], [], {}
        self.expect = defaultdict(int)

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
    def __init__(self, con, known, vocab, bundles_dir, seed=20261013):
        self.con, self.known, self.vocab = con, known, vocab
        self.bundles_dir = Path(bundles_dir)
        self.ctxs = {}
        self.stats = defaultdict(lambda: {"loaded": Counter(), "already_in_db": Counter(), "bundles_loaded": 0,
                                          "bundles_unchanged": 0, "bundles_rejected": 0, "rejected": {},
                                          "measurements_by_variable": Counter(), "validator_issues": Counter()})
        self.cited = set(con.execute("SELECT citing_source_id, cited_as_given FROM source_citation"))
        self.spot = defaultdict(list)
        self.spot_seen = Counter()
        self.rng = random.Random(seed)
        self.loaded_sources = {}

    def ctx(self, name):
        return self.ctxs.setdefault(name, Ctx(name))

    def consider_spot(self, comp, rec, n=20):
        """Reservoir sampling of loaded values for the post-load re-read from the source file."""
        self.spot_seen[comp] += 1
        k = self.spot_seen[comp]
        if len(self.spot[comp]) < n:
            self.spot[comp].append(rec)
        else:
            j = self.rng.randrange(k)
            if j < n:
                self.spot[comp][j] = rec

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
        if not any(d.get(t) for t in validator.BUNDLE_TABLES):
            st["bundles_unchanged"] += 1
            return True
        self.bundles_dir.mkdir(parents=True, exist_ok=True)
        (self.bundles_dir / f"{name}.json").write_text(jdump(d), encoding="utf-8")
        try:
            issues = loader.load_bundle(self.con, d)
            self.con.commit()
            for i in issues:
                st["validator_issues"][f"{i['severity']}:{i['rule']}"] += 1
        except (loader.BundleRejected, sqlite3.Error) as e:      # db constraints are a last line of defence
            self.con.rollback()
            st["bundles_rejected"] += 1
            st["rejected"][name] = f"{type(e).__name__}: {e}"[:1500]
            return False
        for t, pk in validator.PK.items():
            self.known[t].update(r[pk] for r in d.get(t, []))
        self.cited.update((r["citing_source_id"], r["cited_as_given"]) for r in d.get("source_citation", []))
        for t in validator.BUNDLE_TABLES:
            st["loaded"][t] += len(d.get(t, []))
        st["measurements_by_variable"].update(m["variable_code"] for m in d.get("measurement", []))
        st["bundles_loaded"] += 1
        return True


def open_db(db, used_codes):
    """Open (or create) the database, refresh the vocabulary when a code this script writes is missing, make the loader use a lazily
    filled id cache. -> (con, vocab, known, existed, refreshed). Missing vocabulary terms are fatal (sys.exit with the list)."""
    db = Path(db)
    existed = db.exists()
    if existed:                                                 # append to the existing database, never recreate it
        con = sqlite3.connect(db)
        con.execute("PRAGMA foreign_keys = ON")
    else:
        con = loader.create_db(db)
    vocab = loader.vocab_of(con)
    refreshed = 0
    if any(c not in vocab.get(slot, set()) for slot, codes in used_codes.items() for c in codes):
        refreshed = loader.load_vocab(con)                      # INSERT OR REPLACE from nomenclature/vocab: only adds or updates terms
        con.commit()
        vocab = loader.vocab_of(con)
    missing = [(slot, c) for slot, codes in used_codes.items() for c in codes if c not in vocab.get(slot, set())]
    if missing:
        sys.exit(f"vocabulary terms missing in nomenclature/vocab: {missing}")
    known = {t: set() for t in validator.PK}                    # filled lazily: Runner.load asks the database per bundle
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    return con, vocab, known, existed, refreshed


# ================================================================================================================
# shared record builders
# ================================================================================================================
def add_source(rn, comp, default_id, *, doi=None, citation, year, licence, licence_note=None, local_path=None, note=None, handle=None,
               source_type="dataset", citations=(), shape_note="", is_compilation=0, language="en", retrieved_on=None,
               supplement_to=None, parent=None, raised_by="rule:adapter"):
    """Load the source row (and the cited-original rows) as its own bundle. An existing source row with the same DOI (or the same
    source_id) wins. Returns the source id, or None when the bundle was rejected."""
    row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi) = lower(?)", (doi,)).fetchone() if doi else None
    if not row:
        row = rn.con.execute("SELECT source_id FROM source WHERE source_id = ?", (default_id,)).fetchone()
    src = row[0] if row else default_id
    if row:
        rn.known["source"].add(src)
    b = Bundle(f"{comp}_source", f"source record for {comp}", "adapter_source", [f"built by {raised_by} {shape_note}".strip()], raised_by)
    if src == default_id and not row:
        lp = Path(local_path) if local_path else None
        b.add("source", {"source_id": src, "source_type": source_type, "doi": doi.lower() if doi else None,
                         "handle_or_url": handle or (f"https://doi.org/{doi}" if doi else None), "citation": citation,
                         "year": year, "language": language, "licence_code": licence, "licence_note": licence_note,
                         "supplement_to_source_id": supplement_to, "parent_source_id": parent,
                         "is_compilation": is_compilation, "retrieved_on": retrieved_on or TODAY, "local_copy": rel_path(lp) if lp else None,
                         "local_copy_md5": digest(lp, "md5") if lp and lp.is_file() else None, "note": note})
    for cited, cnote, cited_id in citations:
        b.add("source_citation", {"citing_source_id": src, "cited_source_id": cited_id, "cited_as_given": cited, "note": cnote})
    ok = rn.load(comp, f"{comp}_source", b)
    if ok:
        rn.loaded_sources[(doi or default_id).lower()] = src
    return src if ok else None


def add_site_sf(b, *, site_id, sf_id, name, lat, lon, acc, unc, basis, coords, crs, sf_type, label, region=None, country=None,
                alt_names=None, site_note=None, known_lit=0, **sf_fields):
    b.add("site", {"site_id": site_id, "name": name, "alt_names": alt_names, "country_code": country, "region": region,
                   "lat": lat, "lon": lon, "location_accuracy_code": acc, "location_uncertainty_m": unc,
                   "uncertainty_basis": basis, "coords_as_given": coords, "crs_as_given": crs,
                   "known_only_from_literature": known_lit, "note": site_note})
    sf = {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": label, "lat": lat, "lon": lon,
          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords}
    sf.update(sf_fields)
    return b.add("sampling_feature", sf)


def add_depth(b, src, *, sample_id=None, interval_id=None, top=None, bottom=None, value=None, occ=None, note=None,
              basis="as_given", derivation=None, unit="m", axis="depth_below_surface"):
    """A position on a declared axis. Returns False (nothing added) when top > bottom or there is no number."""
    if top is None and bottom is None and value is None:
        return False
    if top is not None and bottom is not None and top > bottom and axis in validator.DEPTH_AXES:
        return False                                   # validator: depth top > bottom is an encoding error
    key = sample_id or interval_id
    return b.add("position", {"position_id": ids.stable("pos", key, axis, basis, value, top, bottom),
                              "sample_id": sample_id, "interval_id": interval_id, "axis": axis,
                              "value": value, "top": top, "bottom": bottom, "unit": unit, "reference": None,
                              "uncertainty": None, "basis": basis, "derivation": derivation, "source_id": src,
                              "occurrence_id": occ, "note": note})


def add_measurement(b, src, *, subj, var, given, raw, unit, locator, loc, occ, stat="value", unc=None, unc_kind=None, method=None,
                    derived=0, derivation=None, flag="unchecked", note=None, comma=False, extra_units=None, lab_sample_code=None,
                    analysis_date=None, censor=None):
    """subj = ('sample_id', id) | ('interval_id', id) | ('aggregate_id', id). raw is the source string; nothing is rounded or
    converted. extra_units = {unit label: (canonical unit, factor, note)} for exact relabellings that gidb.units does not know."""
    pv = parse.parse_value(raw, comma_decimal=comma)
    if censor:
        pv.update({"censoring": censor[0], "detection_limit": censor[1], "value_num": None, "value_low": None, "value_high": None})
    skind, sid = subj
    row = {"measurement_id": ids.stable("msr", skind, sid, var, stat, src, locator, loc), skind: sid, "variable_code": var,
           "variable_as_given": given, "statistic": stat, "value_as_given": pv["value_as_given"], "unit_as_given": unit,
           "value_num": pv["value_num"], "value_low": pv["value_low"], "value_high": pv["value_high"],
           "value_text": pv["value_text"], "censoring": pv["censoring"], "detection_limit": pv["detection_limit"],
           "uncertainty": unc, "uncertainty_kind": (unc_kind or "unknown") if unc is not None else None, "method_id": method,
           "lab_sample_code": lab_sample_code, "analysis_date": analysis_date,
           "is_derived": derived, "derivation": derivation, "source_id": src, "source_locator": locator,
           "occurrence_id": occ, "digitised_from_figure": 0, "qc_flag": flag, "qc_note": note}
    nu = (extra_units or {}).get(unit)
    if nu:
        row["unit_norm"], factor, row["normalisation"] = nu
        for a, c in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
            if row[a] is not None:
                row[c] = row[a] * factor
    return row if b.add("measurement", row) else None


def add_method(b, src, key, name, *, code=None, description=None, standard_ref=None, instrument=None, scope="adapter"):
    mid = ids.stable("mth", scope, src, key)
    b.add("method", {"method_id": mid, "method_code": code, "name_as_given": name[:500], "instrument": instrument,
                     "standard_ref": standard_ref, "description": description[:1000] if description else None, "source_id": src})
    return mid


def add_occurrence(b, src, kind, eid, locator, *, label=None, lat=None, lon=None, elev=None, date=None, extra=None, note=None):
    oid = ids.stable("occ", kind, eid, src, locator)
    b.add("occurrence", {"occurrence_id": oid, "entity_kind": kind, "entity_id": eid, "source_id": src, "source_locator": locator,
                         "label_as_given": label, "lat_as_given": lat, "lon_as_given": lon, "elevation_as_given": elev,
                         "date_as_given": date, "extra_as_given": jdump(extra) if extra else None, "match_assertion_id": None,
                         "note": note})
    return oid


PLAIN_DECIMAL = re.compile(r"^\s*[-+]?\d+\.\d+\s*$")


def strip_padding(s):
    """(source-complete review, 2026-10-27, Treat 863695 / 863692, YMCA) A coordinate printed in a fixed format pads its decimals with zeros: '56.630' is
    56.63 (0.01 deg), '73.000000' is 73 (1 deg), '-160.500' is -160.5. The zeros after the last significant decimal are dropped; a
    string that is not a plain decimal number (DMS, a comma decimal, text) is returned unchanged. Use it ONLY on coordinates of a
    source that pads (the caller knows: PANGAEA prints every value of a column with the column's format): '68.10' measured to
    0.01 deg and printed by a source that does not pad must keep its two decimals."""
    s = "" if s is None else str(s)
    if not PLAIN_DECIMAL.match(s):
        return s
    s = s.strip().rstrip("0")
    return s[:-1] if s.endswith(".") else s


def significant_decimals(*coord_strings, padded=True):
    """The most decimals among the strings given, padding zeros not counted when padded: the precision of an event whose rows print
    the same point ('69.5000', '69.5120' -> 3). None when no string has a number."""
    ds = [parse.decimals_of(strip_padding(s) if padded else s) for s in coord_strings if s is not None and str(s).strip() != ""]
    return max(ds) if ds else None


def implied_radius_m(lat_s, lon_s, lat, padded=False, decimals=None):
    """Radius implied by the coordinate strings: decimals given, or one arc-minute when both are converted whole minutes.
 (source-complete review, 2026-10-27) padded=True: the source pads its coordinates with zeros (the caller signals it), trailing zeros are not
    precision ('56.630' -> 0.01 deg). decimals=(lat decimals, lon decimals) or one int: a count the caller established, e.g.
    significant_decimals() over all rows of an event; it replaces the count of the strings (the whole-minute test reads them without
    their padding)."""
    if decimals is not None:
        dla, dlo = decimals if isinstance(decimals, (tuple, list)) else (decimals, decimals)
        la_s, lo_s = ("1." + "0" * dla) if dla else "1", ("1." + "0" * dlo) if dlo else "1"
        return max(parse.precision_uncertainty_m(la_s, lo_s, lat) or 0,           # padding zeros never make a whole-minute print
                   parse.dms_minute_cell_m(strip_padding(lat_s), strip_padding(lon_s), lat) or 0)
    if padded:
        lat_s, lon_s = strip_padding(lat_s), strip_padding(lon_s)
    return max(parse.precision_uncertainty_m(lat_s, lon_s, lat) or 0, parse.dms_minute_cell_m(lat_s, lon_s, lat) or 0)


def decimal_location(lat_s, lon_s, lat, padded=False, decimals=None):
    """Location class from the decimals given (rule of hpc/pangaea_adapter.py and compilations_adapter.py); padded / decimals as
    implied_radius_m."""
    unc = max(implied_radius_m(lat_s, lon_s, lat, padded=padded, decimals=decimals), 10.0)
    return ("rounded_coordinates" if unc > 100 else "precise_method_unstated"), unc, "inferred_from_decimal_precision"


def iso_date(s, pivot=40):
    """'2015-08-23 00:00:00' -> '2015-08-23'; '2015-08' and '2015' kept; anything else -> None (the verbatim string stays in occurrence)."""
    s = (s or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    if re.fullmatch(r"\d{4}-\d{2}", s) or re.fullmatch(r"\d{4}", s):
        return s
    return None


# ================================================================================================================
# run bookkeeping
# ================================================================================================================
def db_counts(con):
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    return {t: q(f"SELECT COUNT(*) FROM {t}") for t in SUMMARY_TABLES}


def bal(source_rows, in_db, skipped):
    return {"source_rows": source_rows, "in_database": in_db, "skipped": skipped, "balanced": source_rows == in_db + skipped}


def source_stats(rn, comp, C, sid, failed):
    st = rn.stats[comp]
    return {"source_id": sid, "build_failed": failed.get(comp), "rows_read": dict(C.read), "loaded_this_run": dict(st["loaded"]),
            "already_in_db_dropped": dict(st["already_in_db"]),
            "bundles": {"loaded": st["bundles_loaded"], "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
            "rejected": st["rejected"], "measurements_by_variable": dict(st["measurements_by_variable"]),
            "validator_issues_this_run": dict(st["validator_issues"]), "skipped": C.skipped,
            "columns_kept_verbatim_not_loaded_as_measurements": dict(C.kept_verbatim), "flags_on_loaded_rows": dict(C.flags),
            "counts": dict(C.counts), "notes": C.notes, "extra": C.extra}


def per_source_counts(con, sid):
    q = lambda sql, *p: con.execute(sql, p).fetchone()[0]
    return {
        "sites_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='site' AND source_id=?", sid),
        "sampling_features_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
        "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
        "aggregates": q("SELECT COUNT(*) FROM aggregate WHERE source_id=?", sid),
        "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
        "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
        "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
        "measurements_by_variable": dict(con.execute("SELECT variable_code, COUNT(*) FROM measurement WHERE source_id=? GROUP BY 1 ORDER BY 2 DESC", (sid,)).fetchall()),
        "measurements_with_method": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND method_id IS NOT NULL", sid),
        "measurements_flagged_questionable": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND qc_flag='questionable'", sid),
        "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid),
        "qc_issues_by_rule": dict(con.execute("SELECT rule, COUNT(*) FROM qc_issue WHERE raised_by LIKE 'rule:%' AND entity_id IN "
                                              "(SELECT entity_id FROM occurrence WHERE source_id=?) GROUP BY 1", (sid,)).fetchall())}


def finish(summary_path, summary, problems):
    """Write the summary, print the PROBLEMS list and exit 3 when there is one (so that a job chained with afterok does not start)."""
    Path(summary_path).write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    if problems:
        print("PROBLEMS (exit code 3, so that a job chained with --dependency=afterok does not start):\n  " + "\n  ".join(problems), flush=True)
        sys.exit(3)
