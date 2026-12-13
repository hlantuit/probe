"""Offline tests of the changes from E. Makopoulou's comments (2026-11-05): hpc/corrections.py method_fill (the method of every excess-ice
value, per row for the Alaska permafrost soils database, the Grinter column relabelled) and the impossible bounds on excess ice and
wet-basis contents. No database file, no network.

    python -B hpc/tests/run_all.py hpc/tests/test_em_20261105.py"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hpc"), str(ROOT / "schema")]
sys.dont_write_bytecode = True

import corrections as K                    # noqa: E402


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript((ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8"))
    c.execute("PRAGMA foreign_keys = OFF")
    return c


def _m(c, mid, src, var, v, vag=None, extra=None):
    c.execute("INSERT OR IGNORE INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence) "
              "VALUES (?, 'sf', 'field_sample', 'MAT_SED', 'listed_in_dataset')", ("s" + mid,))
    occ = None
    if extra is not None:
        occ = "occ" + mid
        c.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator, extra_as_given) "
                  "VALUES (?, 'sample', ?, ?, 'row', ?)", (occ, "s" + mid, src, json.dumps(extra)))
    c.execute("INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, value_num, "
              "unit_norm, value_norm, normalisation, is_derived, source_id, source_locator, qc_flag, occurrence_id) "
              "VALUES (?,?,?,?, 'value', ?,?, 'percent', ?, 'identity', 0, ?, 'col', 'unchecked', ?)",
              (mid, "s" + mid, var, vag or var, str(v), v, v, src, occ))


def _meth(c, mid):
    return c.execute("SELECT t.name_as_given FROM measurement m LEFT JOIN method t ON t.method_id = m.method_id "
                     "WHERE m.measurement_id = ?", (mid,)).fetchone()[0]


def test_method_fill():
    c = _db()
    _m(c, "k", "src:adc:A2H12V928", "excess_ice_content", 25.0, "EIC, %")
    _m(c, "g", "src:gsc:of4924", "excess_ice_content", 19.0, "EXCESS_MC")
    _m(c, "am", "src:adc:A27P8TG0G", "excess_ice_content", 12.0, "ExcessIcePct", {"ExcessIceMeth": "M"})
    _m(c, "ac", "src:adc:A27P8TG0G", "excess_ice_content", 8.0, "ExcessIcePct", {"ExcessIceMeth": "C"})
    _m(c, "a0", "src:adc:A27P8TG0G", "excess_ice_content", 5.0, "ExcessIcePct", {"SampleType": "grav"})
    _m(c, "gr", "src:doi:10.20381/ruor-20145", "excess_ice_content", 98.0, "VWC (%)")
    _m(c, "x", "src:unknown", "excess_ice_content", 10.0)
    out = {}
    K.method_fill(c, out)
    assert "Shur" in _meth(c, "k")
    assert _meth(c, "g") == "not stated by the source"
    assert _meth(c, "am").startswith("measured") and _meth(c, "ac").startswith("calculated")
    assert _meth(c, "a0") == "not stated for this sample"
    assert c.execute("SELECT variable_code FROM measurement WHERE measurement_id = 'gr'").fetchone()[0] == "water_content_volumetric"
    assert _meth(c, "x") is None and out["method_fill"]["excess_ice_methods"]["no method known: src:unknown"] == 1
    n_meth = c.execute("SELECT COUNT(*) FROM method").fetchone()[0]
    K.method_fill(c, out)                                          # idempotent: no new method rows, nothing relabelled again
    assert c.execute("SELECT COUNT(*) FROM method").fetchone()[0] == n_meth
    assert out["method_fill"]["relabelled"] == {}


def test_bounds_excess_and_wet():
    c = _db()
    _m(c, "e1", "src:a", "excess_ice_content", 119.6)
    _m(c, "e2", "src:a", "excess_ice_content", 85.8)
    _m(c, "w1", "src:a", "water_content_gravimetric_wet", 179.8)
    _m(c, "w2", "src:a", "water_content_gravimetric_wet", 100.0)    # all water: possible
    K.impossible(c, {})
    flagged = {m for (m,) in c.execute("SELECT measurement_id FROM measurement WHERE qc_flag = 'questionable'")}
    assert {"e1", "w1"} <= flagged and not {"e2", "w2"} & flagged, flagged


def test_no_permafrost_logged_column():
    """(decision of the authors, 2026-11-06) samples of features and sources kept in the scope without permafrost carry the reason; others stay empty"""
    import pandas as pd
    sys.path.insert(0, str(ROOT / "release"))
    import build_release as R
    c = _db()
    c.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator) VALUES ('o1', 'sample', 's3', 'src:fin', 'r')")
    keep = R.no_pf_features
    R.no_pf_features = lambda: ({"sf_unf": "borehole rule: unfrozen to 6.1 m"}, {"src:fin": "D05 seasonally frozen ground"})
    try:
        smp = pd.DataFrame({"sample_id": ["s1", "s2", "s3"], "sf_id": ["sf_unf", "sf_ok", "sf_other"]})
        v = R.no_permafrost_logged(c, smp).tolist()
    finally:
        R.no_pf_features = keep
    assert v[0].startswith("borehole rule") and pd.isna(v[1]) and v[2].startswith("D05"), v
