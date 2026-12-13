"""Tests of hpc/link_db_versions.py (2026-11-03): records of two versions of one database with the same label, depth and place are
linked probable when their shared values agree or they share none, possible when a value disagrees; records of one version, records
more than 100 m apart and records at another depth are not linked; a rerun adds nothing. A small SQLite file, no database.

  python -B hpc/tests/run_all.py hpc/tests/test_link_db_versions.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hpc"))
import link_db_versions as L  # noqa: E402

V26, V25 = "src:adc:A21V5BG5T", "src:adc:A27P8TG0G"


def _db(samples):
    """samples: (sample_id, source, sf_label, lat, lon, top_cm, bottom_cm, {variable: value})"""
    d = Path(tempfile.mkdtemp(prefix="dbv_")) / "t.gpkg"
    c = sqlite3.connect(d)
    c.executescript("""
      CREATE TABLE site (site_id TEXT, lat REAL, lon REAL);
      CREATE TABLE sampling_feature (sf_id TEXT, site_id TEXT, label_as_given TEXT, lat REAL, lon REAL);
      CREATE TABLE sample (sample_id TEXT, sf_id TEXT);
      CREATE TABLE occurrence (entity_kind TEXT, entity_id TEXT, source_id TEXT);
      CREATE TABLE position (sample_id TEXT, axis TEXT, top REAL, bottom REAL, value REAL, unit TEXT);
      CREATE TABLE measurement (sample_id TEXT, variable_code TEXT, value_norm REAL, statistic TEXT);
      CREATE TABLE identity_assertion (assertion_id TEXT PRIMARY KEY, entity_kind TEXT, a_id TEXT, b_id TEXT, relation TEXT,
        confidence TEXT, evidence TEXT, conflict_note TEXT, asserted_by TEXT, asserted_on TEXT);""")
    for sid, src, label, lat, lon, top, bot, vals in samples:
        c.execute("INSERT INTO site VALUES (?,?,?)", (f"site:{sid}", lat, lon))
        c.execute("INSERT INTO sampling_feature VALUES (?,?,?,?,?)", (f"sf:{sid}", f"site:{sid}", label, lat, lon))
        c.execute("INSERT INTO sample VALUES (?,?)", (sid, f"sf:{sid}"))
        c.execute("INSERT INTO occurrence VALUES ('sample',?,?)", (sid, src))
        c.execute("INSERT INTO position VALUES (?,?,?,?,NULL,'cm')", (sid, "depth_below_surface", top, bot))
        for v, x in vals.items():
            c.execute("INSERT INTO measurement VALUES (?,?,?,'value')", (sid, v, x))
    c.commit()
    return d


def _links(d):
    c = sqlite3.connect(d)
    return {(a, b): conf for a, b, conf in c.execute("SELECT a_id, b_id, confidence FROM identity_assertion")}


def _run(d):
    L.main(["--db", str(d), "--summary", str(d.with_suffix(".json"))])


def test_agreeing_or_disjoint_versions_are_probable():
    d = _db([("smp:a1", V26, "P1", 70.0, -150.0, 10, 20, {"total_carbon": 1.38}),
             ("smp:b1", V25, "p1 ", 70.0, -150.0, 10, 20, {"total_carbon": 1.38}),
             ("smp:a2", V26, "P2", 70.1, -150.0, 0, 5, {"ph_sediment": 6.0}),
             ("smp:b2", V25, "P2", 70.1, -150.0, 0, 5, {"total_carbon": 2.0})])
    _run(d)
    assert _links(d) == {("smp:a1", "smp:b1"): "probable", ("smp:a2", "smp:b2"): "probable"}


def test_conflicting_values_are_possible():
    d = _db([("smp:a", V26, "P1", 70.0, -150.0, 10, 20, {"ph_sediment": 7.6}),
             ("smp:b", V25, "P1", 70.0, -150.0, 10, 20, {"ph_sediment": 6.2})])
    _run(d)
    assert _links(d) == {("smp:a", "smp:b"): "possible"}


def test_same_version_far_apart_or_other_depth_not_linked():
    d = _db([("smp:a", V26, "P1", 70.0, -150.0, 10, 20, {}),
             ("smp:b", V26, "P1", 70.0, -150.0, 10, 20, {}),                    # one version
             ("smp:c", V25, "P1", 70.01, -150.0, 10, 20, {}),                   # ~1.1 km away
             ("smp:e", V25, "P1", 70.0, -150.0, 10, 30, {})])                   # another depth
    _run(d)
    assert _links(d) == {}


def test_rerun_adds_nothing():
    d = _db([("smp:a", V26, "P1", 70.0, -150.0, 10, 20, {}), ("smp:b", V25, "P1", 70.0, -150.0, 10, 20, {})])
    _run(d)
    _run(d)
    assert len(_links(d)) == 1
