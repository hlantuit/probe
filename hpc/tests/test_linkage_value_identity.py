"""Tests of the sample-value rules of hpc/linkage.py (2026-11-04): the value-identity channel links two samples of different sources at the
same place and depth that share identical non-integer values, and the contradiction check holds at possible any same_as (of any rule) whose
two samples share a variable that differs by more than 10 %. A small database with the real DDL (linkage_fixture), then hpc/linkage.py.

  python -B hpc/tests/run_all.py hpc/tests/test_linkage_value_identity.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PSDB = HERE.parents[1]
sys.path.insert(0, str(PSDB / "hpc"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids  # noqa: E402

import linkage  # noqa: E402
import linkage_lib as L  # noqa: E402
from linkage_fixture import Fixture  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="psdb_value_identity_"))
SA, SB, SC_, SD = "src:pangaea:111", "src:bolin:compilation-1", "src:adc:VERSION1", "src:adc:VERSION2"


def row(x, given=None, unit="percent", as_given="v", src="s"):
    """One comparable value as linkage_io.load_sample_values gives it."""
    g = float(given if given is not None else x)
    return (x, L.tolerance_of_text(given if given is not None else repr(x)) + 1e-9, unit, as_given, g, src)


# =================================================================================================================
# the rules on their own
# =================================================================================================================
def test_identity_needs_three_non_integer_values_or_all_identical():
    a = {"toc": [row(1.26, "1.26")], "tn": [row(0.17, "0.170")], "dbd": [row(0.106, "0.106", "g_per_cm3")], "ph": [row(7.0, "7", "")]}
    b = {"toc": [row(1.26, "1.260")], "tn": [row(0.17, "0.17")], "dbd": [row(0.106, "0.1060", "g_per_cm3")], "ph": [row(7.0, "7", "")]}
    ok, n = L.value_identity(L.compare_values(a, b))
    assert ok and n == 3
    # two identical values, one of them non-integer, nothing else shared: identified
    ok, n = L.value_identity(L.compare_values({"toc": a["toc"], "ph": a["ph"]}, {"toc": b["toc"], "ph": b["ph"]}))
    assert ok and n == 1
    # two identical values and one that agrees only within rounding (95.7 / 95.73): not every shared value is identical
    a2 = {"toc": a["toc"], "tn": a["tn"], "loi": [row(95.7, "95.7")]}
    b2 = {"toc": b["toc"], "tn": b["tn"], "loi": [row(95.73, "95.73")]}
    cmp = L.compare_values(a2, b2)
    assert cmp["agree"] == ["loi"] and not L.value_identity(cmp)[0]
    # three identical and one that disagrees beyond rounding: never
    a3 = dict(a, loi=[row(96.04, "96.04")])
    b3 = dict(b, loi=[row(95.7, "95.7")])
    cmp = L.compare_values(a3, b3)
    assert [d[0] for d in cmp["differ"]] == ["loi"] and not L.value_identity(cmp)[0]
    # whole numbers do not count as identifying values
    ok, n = L.value_identity(L.compare_values({"x": [row(19.0, "19.0")], "y": [row(100.0, "100")], "z": [row(3.0, "3")]},
                                              {"x": [row(19.0, "19")], "y": [row(100.0, "100")], "z": [row(3.0, "3")]}))
    assert not ok and n == 0


def test_ratios_neither_veto_nor_count():
    a = {"toc": [row(1.26, "1.26")], "tn": [row(0.17, "0.170")], "dbd": [row(0.106, "0.106", "g_per_cm3")]}
    b = {"toc": [row(1.26, "1.260")], "tn": [row(0.17, "0.17")], "dbd": [row(0.106, "0.1060", "g_per_cm3")]}
    # a C/N ratio recomputed from rounded TOC and TN (14.84 against 14.92) does not veto the copy
    ra = dict(a, toc_tn_ratio_mass=[row(14.84, "14.84", "")], cn_ratio_atomic=[row(17.3, "17.3", "")])
    rb = dict(b, toc_tn_ratio_mass=[row(14.92, "14.92", "")], cn_ratio_atomic=[row(21.0, "21.0", "")])
    cmp = L.compare_values(ra, rb)
    assert not cmp["differ"] and not cmp["contradict"] and L.value_identity(cmp) == (True, 3), cmp
    # identical ratios do not count toward the threshold: two measured values plus two identical ratios is not enough
    two_a = {"toc": a["toc"], "tn": a["tn"], "toc_tn_ratio_mass": [row(7.41, "7.41", "")], "tc_tn_ratio_mass": [row(7.9, "7.9", "")]}
    two_b = {"toc": b["toc"], "tn": b["tn"], "toc_tn_ratio_mass": [row(7.41, "7.41", "")], "tc_tn_ratio_mass": [row(7.9, "7.9", "")],
             "dbd": [row(0.5, "0.5", "g_per_cm3")]}
    two_a["dbd"] = [row(0.52, "0.52", "g_per_cm3")]
    cmp = L.compare_values(two_a, two_b)
    assert [x[0] for x in cmp["identical"]] == ["tn", "toc"] and not L.value_identity(cmp)[0], cmp
    # and a ratio alone never contradicts (cn_ratio_unspecified 10 against 20)
    assert L.compare_values({"cn_ratio_unspecified": [row(10.0, "10.0", "")]}, {"cn_ratio_unspecified": [row(20.0, "20.0", "")]}) == \
        {"identical": [], "agree": [], "differ": [], "contradict": []}


def test_tiny_values_and_units():
    assert L.values_identical(0.106, 0.1060) and L.values_identical(106.0, 106.00000000001)
    assert not L.values_identical(0.0009, 0.0) and not L.values_identical(1.26, 1.27)
    # another unit is never compared
    cmp = L.compare_values({"dbd": [row(0.106, "0.106", "g_per_cm3")]}, {"dbd": [row(106.0, "106", "kg_per_m3")]})
    assert cmp == {"identical": [], "agree": [], "differ": [], "contradict": []}


def test_contradiction_and_columns():
    cmp = L.compare_values({"ph": [row(5.1, "5.1", "")]}, {"ph": [row(6.3, "6.3", "")]})
    assert [c[0] for c in cmp["contradict"]] == ["ph"]
    # 5 % apart: a difference, not a contradiction
    cmp = L.compare_values({"toc": [row(10.0, "10.0")]}, {"toc": [row(10.5, "10.5")]})
    assert cmp["differ"] and not cmp["contradict"]
    # 20 % apart but within the rounding of the coarser value ('1' is 0.5 wide): agree
    cmp = L.compare_values({"toc": [row(1.0, "1")]}, {"toc": [row(1.2, "1.2")]})
    assert cmp["agree"] == ["toc"]
    # grain-size classes: compared only column against the same column
    a = {"gs": [row(45.7, "45.7", as_given="63-200 um"), row(12.0, "12.0", as_given="20-63 um")]}
    b = {"gs": [row(0.0, "0.0", as_given="> 1660 um"), row(3.0, "3.0", as_given="> 200 um")]}
    assert L.compare_values(a, b)["contradict"]                                   # every class against every class: 12 against 3
    assert L.compare_values(a, b, by_column={"gs"}) == {"identical": [], "agree": [], "differ": [], "contradict": []}
    b["gs"].append(row(45.7, "45.70", as_given="63-200 um"))
    cmp = L.compare_values(a, b, by_column={"gs"})
    assert not cmp["contradict"] and cmp["identical"] == [("gs[63-200 um]", 45.7)]


def test_place_and_depth():
    assert L.same_place(70.0, 130.0, 10, 70.009, 130.009, 10) == "within_0.01_deg"
    assert L.same_place(70.0, 179.995, 10, 70.0, -179.998, 10) == "within_0.01_deg"
    assert L.same_place(70.0, 130.0, 3000, 70.02, 130.0, 3000) == "within_location_radii"
    assert L.same_place(70.0, 130.0, 10, 70.02, 130.0, 10) is None
    assert L.same_depth((1.45, 1.46), (1.455, 1.455)) and L.same_depth((0.10, 0.20), (0.11, 0.21))
    assert not L.same_depth((0.10, 0.20), (0.10, 0.25))


# =================================================================================================================
# end to end: a small database, hpc/linkage.py twice
# =================================================================================================================
def _meas(fx, sid, src, var, given, as_given=None, stat="value", qc="unchecked", unit="%"):
    fx.con.execute(
        "INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, unit_as_given, value_num, "
        "source_id, source_locator, qc_flag) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (ids.stable("msr", sid, var, as_given, stat, src, given), sid, var, as_given or var, stat, given, unit, float(given), src, "t", qc))


def _assert_pair(fx, a, b, conf, by="rule:test_adapter"):
    x, y = sorted((a, b))
    fx.con.execute("INSERT INTO identity_assertion VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (ids.stable("asr", "test", x, y), "sample", x, y, "same_as", conf, '["test"]', None, by, "2026-11-01"))


def _build(path):
    fx = Fixture(path)
    for s in (SA, SB, SC_, SD):
        fx.source(s)
    fx.feature("P1", "P1-2001", 70.0, 130.0, SA, unc=10.0)
    fx.feature("C17", "Compilation site 17", 70.004, 130.006, SB, unc=10.0)        # another name, 400 m off: the features stay apart
    fx.feature("P2", "P2-2001", 70.5, 131.0, SA, unc=10.0)                          # a second feature of SA at the same values (same source)
    fx.feature("K1", "K1", 66.0, -150.0, SC_, unc=10.0)
    fx.feature("K1b", "K1", 66.0, -150.0, SD, unc=10.0)
    S = {}
    # (1) a sample copied into a compilation: 3 identical non-integer values, one whole number
    S["a1"] = fx.sample("P1", "P1-10", SA, (0.10, 0.20), meas={"total_organic_carbon": ("1.26", "%"), "total_nitrogen": ("0.170", "%"),
                                                              "dry_bulk_density": ("0.106", "g/cm**3"), "ph_sediment": ("7", "")})
    S["b1"] = fx.sample("C17", "c17/10", SB, (0.105, 0.20), meas={"total_organic_carbon": ("1.260", "%"), "total_nitrogen": ("0.17", "%"),
                                                                 "dry_bulk_density": ("0.1060", "g/cm**3"), "ph_sediment": ("7", "")})
    # (2) the same values at another depth: not the same sample
    S["a2"] = fx.sample("P1", "P1-50", SA, (0.50, 0.60), meas={"total_organic_carbon": ("2.31", "%"), "total_nitrogen": ("0.214", "%"),
                                                              "dry_bulk_density": ("0.871", "g/cm**3")})
    S["b2"] = fx.sample("C17", "c17/50", SB, (0.55, 0.65), meas={"total_organic_carbon": ("2.31", "%"), "total_nitrogen": ("0.214", "%"),
                                                                "dry_bulk_density": ("0.871", "g/cm**3")})
    # (3) three identical values but one disagrees beyond rounding: not linked
    S["a3"] = fx.sample("P1", "P1-90", SA, (0.90, 1.00), meas={"total_organic_carbon": ("3.11", "%"), "total_nitrogen": ("0.301", "%"),
                                                              "dry_bulk_density": ("0.655", "g/cm**3"), "loss_on_ignition": ("96.04", "%")})
    S["b3"] = fx.sample("C17", "c17/90", SB, (0.90, 1.00), meas={"total_organic_carbon": ("3.11", "%"), "total_nitrogen": ("0.301", "%"),
                                                                "dry_bulk_density": ("0.655", "g/cm**3"), "loss_on_ignition": ("95.7", "%")})
    # (4) one source holds both: never linked (P2 is 55 km away, so it is a far pair anyway; the source rule decides first)
    S["c4"] = fx.sample("P2", "P2-10", SA, (0.10, 0.20), meas={"total_organic_carbon": ("1.26", "%"), "total_nitrogen": ("0.170", "%"),
                                                              "dry_bulk_density": ("0.106", "g/cm**3")})
    # (5) database versions held as one by another rule; pH contradicts (5.1 against 6.3)
    S["v1"] = fx.sample("K1", "K1-1", SC_, (0.30, 0.40), meas={"ph_sediment": ("5.1", ""), "total_organic_carbon": ("4.52", "%")})
    S["v2"] = fx.sample("K1b", "K1-1", SD, (0.30, 0.40), meas={"ph_sediment": ("6.3", ""), "total_organic_carbon": ("4.52", "%")})
    # (6) grain-size classes of two columns each, only one column shared and identical; a contradicting class row of another column
    S["g1"] = fx.sample("K1", "K1-2", SC_, (0.50, 0.60), meas={})
    S["g2"] = fx.sample("K1b", "K1-2", SD, (0.50, 0.60), meas={})
    _meas(fx, S["g1"], SC_, "grain_size_class_fraction", "45.7", "Size fraction 0.200-0.063 mm")
    _meas(fx, S["g1"], SC_, "grain_size_class_fraction", "12.17", "Size fraction 0.020-0.002 mm")
    _meas(fx, S["g2"], SD, "grain_size_class_fraction", "45.7", "Size fraction 0.200-0.063 mm")
    _meas(fx, S["g2"], SD, "grain_size_class_fraction", "0.0", "Size fraction > 1660 um")
    # (7) a questionable value and a standard deviation that disagree: not compared
    S["q1"] = fx.sample("K1", "K1-3", SC_, (0.70, 0.80), meas={})
    S["q2"] = fx.sample("K1b", "K1-3", SD, (0.70, 0.80), meas={})
    _meas(fx, S["q1"], SC_, "total_organic_carbon", "1.0")
    _meas(fx, S["q2"], SD, "total_organic_carbon", "5.0", qc="questionable")
    _meas(fx, S["q1"], SC_, "d13c_toc", "1.0", stat="sd", unit="permil")
    _meas(fx, S["q2"], SD, "d13c_toc", "0.2", stat="sd", unit="permil")
    # (8) a copy whose C/N ratio one source recomputed from rounded TOC and TN: the ratio does not veto
    fx.feature("P3", "P3-2005", 71.0, 140.0, SA, unc=10.0)
    fx.feature("C18", "Compilation site 18", 71.003, 140.004, SB, unc=10.0)
    S["r1"] = fx.sample("P3", "P3-120", SA, (1.20, 1.30), meas={"total_organic_carbon": ("5.43", "%"), "total_nitrogen": ("0.366", "%"),
                                                               "dry_bulk_density": ("0.512", "g/cm**3"), "toc_tn_ratio_mass": ("14.84", "")})
    S["r2"] = fx.sample("C18", "c18/120", SB, (1.20, 1.30), meas={"total_organic_carbon": ("5.43", "%"), "total_nitrogen": ("0.366", "%"),
                                                                 "dry_bulk_density": ("0.512", "g/cm**3"), "toc_tn_ratio_mass": ("14.92", "")})
    # (9) a linked pair whose only disagreement is a C/N ratio (12 against 20): no contradiction
    S["w1"] = fx.sample("K1", "K1-4", SC_, (0.90, 1.00), meas={"total_organic_carbon": ("2.15", "%"), "cn_ratio_atomic": ("12.0", "")})
    S["w2"] = fx.sample("K1b", "K1-4", SD, (0.90, 1.00), meas={"total_organic_carbon": ("2.15", "%"), "cn_ratio_atomic": ("20.0", "")})
    for x, y in (("v1", "v2"), ("g1", "g2"), ("q1", "q2"), ("w1", "w2")):
        _assert_pair(fx, S[x], S[y], "probable")
    fx.close()
    return S


def _latest(con, a, b):
    """{asserter: (confidence, evidence, conflict_note)} of the latest same_as row per asserter for the pair."""
    out = {}
    x, y = sorted((a, b))
    for by, conf, ev, note in con.execute("SELECT asserted_by, confidence, evidence, conflict_note FROM identity_assertion WHERE entity_kind = 'sample' "
                                          "AND relation = 'same_as' AND a_id = ? AND b_id = ? ORDER BY asserted_on, rowid", (x, y)):
        out[by] = (conf, json.loads(ev), note)
    return out


def _merged(con, a, b):
    r = con.execute("SELECT COUNT(DISTINCT physical_id), COUNT(*) FROM physical_entity WHERE entity_kind = 'sample' AND entity_id IN (?, ?)", (a, b)).fetchone()
    return r == (1, 2)


def test_end_to_end():
    import sqlite3
    db = WORK / "t.gpkg"
    S = _build(db)
    rc = linkage.main(["--db", str(db), "--out-dir", str(WORK / "out"), "--pangaea-raw", str(WORK / "no_raw"), "--landmask", str(WORK / "no.npz")])
    assert rc == 0, rc
    con = sqlite3.connect(db)
    # (a) the copy is linked probable by the value channel, with the evidence in words; the features are not linked
    la = _latest(con, S["a1"], S["b1"])
    assert la["rule:linkage"][0] == "probable", la
    assert la["rule:linkage"][1][0] == "value_identity:4 identical values (dry_bulk_density, ph_sediment, total_nitrogen...)", la
    assert "identical_non_integer_values:3" in la["rule:linkage"][1], la
    assert _merged(con, S["a1"], S["b1"])
    assert not con.execute("SELECT COUNT(*) FROM identity_assertion WHERE entity_kind = 'sampling_feature' AND ? IN (a_id, b_id)",
                           (ids.stable("sf", "P1"),)).fetchone()[0]
    for x, y in (("a2", "b2"), ("a3", "b3"), ("a1", "c4"), ("b1", "c4")):
        assert not _latest(con, S[x], S[y]), (x, y)
    # (b) the contradicting pair of another rule is held at possible under that rule's name, with the contradiction in words
    lv = _latest(con, S["v1"], S["v2"])
    conf, ev, note = lv["rule:test_adapter"]
    assert conf == "possible" and "downgraded_by:rule:linkage" in ev and "ph_sediment 5.1 against 6.3" in note, lv
    assert not _merged(con, S["v1"], S["v2"])
    # grain-size classes of other columns, a questionable value and a standard deviation do not contradict
    # neither does a C/N ratio
    for x, y in (("g1", "g2"), ("q1", "q2"), ("w1", "w2")):
        assert _latest(con, S[x], S[y])["rule:test_adapter"][0] == "probable" and _merged(con, S[x], S[y]), (x, y)
    # a recomputed ratio does not veto the copy, and does not count among its identical values
    lr = _latest(con, S["r1"], S["r2"])
    assert lr["rule:linkage"][0] == "probable" and lr["rule:linkage"][1][0].startswith("value_identity:3 identical values"), lr
    assert _merged(con, S["r1"], S["r2"])
    summary = json.loads((WORK / "out" / "summary_linkage.json").read_text(encoding="utf-8"))
    assert summary["contradictions"]["counts"]["contradiction_sample_pairs_held_at_possible"] == 1
    assert sum(summary["value_identity"]["asserted_sample_pairs_by_source_pair"].values()) == 2
    # a rerun adds nothing and keeps both decisions
    n = con.execute("SELECT COUNT(*) FROM identity_assertion").fetchone()[0]
    con.close()
    rc = linkage.main(["--db", str(db), "--out-dir", str(WORK / "out2"), "--pangaea-raw", str(WORK / "no_raw"), "--landmask", str(WORK / "no.npz")])
    con = sqlite3.connect(db)
    assert rc == 0 and con.execute("SELECT COUNT(*) FROM identity_assertion").fetchone()[0] == n
    assert _merged(con, S["a1"], S["b1"]) and not _merged(con, S["v1"], S["v2"])
    con.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
