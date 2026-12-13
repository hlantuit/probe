"""Create a PSDB GeoPackage and load validated record bundles into it.

Usage:
  python -m gidb.loader out/psdb_examples.gpkg examples/*.json
"""
import csv
import datetime as _dt
import json
import re
import sqlite3
import sys
from pathlib import Path

from . import SCHEMA_VERSION, gpkg, ids, parse, units, validator
from .jsonschema_gen import BUNDLE_TABLES

ROOT = Path(__file__).resolve().parents[1]
DDL = ROOT / "ddl" / "schema.sql"
VIEWS = ROOT / "ddl" / "views.sql"
PROVISIONAL_VOCAB = ROOT / "vocab_provisional" / "provisional_terms.csv"
NOMENCLATURE_VOCAB_DIR = ROOT.parent / "nomenclature" / "vocab"
# deposit_genesis = ArcSurf hclass codes (authors' decision 2026-10-08); ArcSurf delivers this file (integration brief 4.2, 5)
ARCSURF_DEPOSIT_GENESIS = ROOT.parent.parent / "arctic-surficial-geology" / "integration" / "deposit_genesis.csv"


class BundleRejected(Exception):
    pass


def create_db(path):
    path = Path(path)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    gpkg.init(con)
    con.executescript(DDL.read_text(encoding="utf-8"))
    con.execute("INSERT INTO psdb_meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    con.execute("INSERT INTO psdb_meta VALUES ('created', ?)", (_dt.datetime.now(_dt.timezone.utc).isoformat(),))
    load_vocab(con)
    con.commit()
    return con


def load_vocab(con):
    """Provisional terms first; official nomenclature/vocab/*.csv override
    them when present. Expected columns: slot, code, label[, definition, source_ref]."""
    n = 0
    files = [PROVISIONAL_VOCAB] + sorted(NOMENCLATURE_VOCAB_DIR.glob("*.csv")) if NOMENCLATURE_VOCAB_DIR.exists() else [PROVISIONAL_VOCAB]
    if ARCSURF_DEPOSIT_GENESIS.exists():      # owned by ArcSurf, read in place, never copied
        files.append(ARCSURF_DEPOSIT_GENESIS)
    for f in files:
        with open(f, encoding="utf-8-sig", newline="") as fh:
            rd = csv.DictReader(fh)
            if not rd.fieldnames or not {"slot", "code"} <= set(rd.fieldnames):
                continue
            for r in rd:
                con.execute("INSERT OR REPLACE INTO vocab_term (slot, code, label, definition, source_ref, "
                            "canonical_unit, family) VALUES (?,?,?,?,?,?,?)",
                            (r["slot"], r["code"], r.get("label"), r.get("definition") or r.get("note"),
                             r.get("source_ref") or f.name, r.get("canonical_unit") or None,
                             r.get("family") or None))
                n += 1
    return n


def vocab_of(con):
    v = {}
    for slot, code in con.execute("SELECT slot, code FROM vocab_term"):
        v.setdefault(slot, set()).add(code)
    return v


def known_ids(con):
    out = {}
    for t, pk in validator.PK.items():
        out[t] = {r[0] for r in con.execute(f"SELECT {pk} FROM {t}")}
    return out


def _columns(con, table):
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})") if r[1] != "fid"]


_NEW_PARSE = re.compile(r"[−‐‑‒﹣－±]|^\s*[–—]\s?[\d.]|\+/-|\d\s*\+-\s*\d")


def reparse(m):
    """A value an adapter left as text is parsed again with the current rules (typographic minus signs, 'x ± y'),
    so every source gains the same parsing without reloading through its own code. value_as_given is untouched.
    Only strings that the older rules could not read are touched: a plain number left without value_num is a code the adapter
    meant to keep as text (-99, 999 'non-plastic', a 0 blank), and an adapter can say so explicitly with value_is_code."""
    if m.get("value_is_code") or m.get("value_num") is not None or m.get("value_low") is not None             or m.get("censoring") not in (None, "none"):
        return m
    raw = m.get("value_as_given")
    if raw is None or not isinstance(raw, str) or not _NEW_PARSE.search(raw):
        return m
    if m.get("value_text") not in (None, raw, raw.strip()):
        return m
    p = parse.parse_value(raw)
    if p["value_num"] is None and p["value_low"] is None and p["censoring"] == "none":
        return m
    for k in ("value_num", "value_low", "value_high", "censoring", "detection_limit"):
        if p.get(k) is not None:
            m[k] = p[k]
    if p.get("uncertainty") is not None and m.get("uncertainty") is None:
        m["uncertainty"] = p["uncertainty"]
        m.setdefault("uncertainty_kind", None)
    if m.get("value_text") == raw:
        m["value_text"] = None
    return m


def load_bundle(con, bundle, force=False):
    issues = validator.validate_bundle(bundle, known_ids(con), vocab_of(con))
    errors = [i for i in issues if i["severity"] == "error"]
    if errors and not force:
        raise BundleRejected(json.dumps(errors[:20], indent=1, ensure_ascii=False))
    canon = dict(con.execute("SELECT code, canonical_unit FROM vocab_term WHERE slot='variable'").fetchall())
    meas = bundle.get("measurement", [])
    for m in meas:
        reparse(m)
        units.apply(m, canonical=canon.get(m.get("variable_code")), bundle_measurements=meas)
        # (R7 2026-10-29, fixcheck_020/021/022) the same exemptions as units.apply: an age_unspecified printed in cal yr BP is accepted on
        # the calendar scale (units.calendar_scale), and only a true uncertainty of an age (units.is_spread: not a range printed as its two
        # bounds) is accepted in yr
        want = units.calendar_scale(m, canon.get(m["variable_code"]))
        age_spread = m.get("unit_norm") == "yr" and m["variable_code"].endswith("_age") and units.is_spread(m)
        if want and m.get("unit_norm") and m["unit_norm"] != want and m.get("statistic") not in ("n",) and not age_spread:
            issues.append(validator._issue("warning", "unit_mismatch", "measurement", m["measurement_id"],
                f"unit as given {m.get('unit_as_given')!r} normalises to {m['unit_norm']!r}, "
                f"variable {m['variable_code']} expects {want!r}; value_norm left unset"))
            for k in ("value_norm", "value_low_norm", "value_high_norm"):
                m[k] = None
    for t in ("site", "sampling_feature"):
        for r in bundle.get(t, []):
            if r.get("lat") is not None and r.get("lon") is not None:
                r["geom"] = gpkg.point_blob(r["lon"], r["lat"])
    for t in BUNDLE_TABLES:
        rows = bundle.get(t, [])
        if not rows:
            continue
        cols = _columns(con, t)
        for r in rows:
            present = [c for c in cols if c in r]
            con.execute(f"INSERT INTO {t} ({','.join(present)}) VALUES ({','.join('?' * len(present))})",
                        [r[c] for c in present])
    today = _dt.date.today().isoformat()
    for i in issues:
        if i["severity"] in ("warning", "info"):
            con.execute("INSERT OR IGNORE INTO qc_issue (issue_id, entity_kind, entity_id, rule, severity, message, "
                        "status, raised_by, raised_on) VALUES (?,?,?,?,?,?,?,?,?)",
                        (ids.stable("qc", i["rule"], i["entity_id"], i["message"]), i["entity_kind"],
                         i["entity_id"] or "", i["rule"], i["severity"], i["message"], "open",
                         "rule:validator", today))
    # propagate warnings on measurements into their qc_flag (value is kept as given)
    for i in issues:
        if i["severity"] == "warning" and i["entity_kind"] == "measurement":
            con.execute("UPDATE measurement SET qc_flag='questionable', "
                        "qc_note = COALESCE(qc_note || ' | ', '') || ? WHERE measurement_id=? AND qc_flag='unchecked'",
                        (f"[{i['rule']}] {i['message']}", i["entity_id"]))
    return issues


def finalize(con):
    gpkg.register_feature_table(con, "site", description="PSDB sites (best point, EPSG:4326)")
    gpkg.register_feature_table(con, "sampling_feature", description="PSDB sampling features (events)")
    for t in BUNDLE_TABLES + ["vocab_term", "psdb_meta"]:
        if t not in ("site", "sampling_feature"):
            gpkg.register_attribute_table(con, t)
    if VIEWS.exists():
        con.executescript(VIEWS.read_text(encoding="utf-8"))
    con.commit()


def main(argv):
    out, files = argv[0], argv[1:]
    con = create_db(out)
    total = {}
    for f in files:
        b = json.loads(Path(f).read_text(encoding="utf-8"))
        iss = load_bundle(con, b)
        con.commit()
        total[b["bundle_id"]] = validator.summarize(iss)
    finalize(con)
    con.close()
    for k, v in total.items():
        print(k, v)


if __name__ == "__main__":
    main(sys.argv[1:])
