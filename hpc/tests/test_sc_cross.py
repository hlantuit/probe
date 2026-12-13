"""Tests of the source-complete review fixes in the cross-source rules (source-complete review, 2026-10-27):
hpc/corrections.py (impossible: C > 60 %, TN >= C, C/N < 3, negative concentrations, wet basis > 100 %, TOC > TC, C > LOI, grain-size
sums > 100 %; nodata_codes; material_oc both ways, authors' decision I), hpc/adapter_kit.py (padded coordinate decimals) and
hpc/audit/source_complete_packets.py (raw column matcher of 967494, in-scope samples minus the Obu extent). Synthetic rows taken from the
verdicts; an in-memory database built from schema/ddl/schema.sql; no network.

  python -B hpc/tests/run_all.py hpc/tests/test_sc_cross.py      (or: python -B hpc/tests/test_sc_cross.py)
"""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="sc_cross_test_"))
sys.path[:0] = [str(ROOT / "hpc"), str(ROOT / "hpc" / "audit")]
import corrections as K  # noqa: E402
import adapter_kit as AK  # noqa: E402
import source_complete_packets as SCP  # noqa: E402


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript((ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8"))
    c.execute("PRAGMA foreign_keys = OFF")
    c.execute("INSERT INTO site (site_id, name, lat, lon, location_accuracy_code, location_uncertainty_m, uncertainty_basis) "
              "VALUES ('st', 'x', 70, 130, 'precise_method_unstated', 10, 'stated_by_source')")
    c.execute("INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given) VALUES ('sf', 'st', 'core', 'c')")
    return c


def _smp(c, s, mat="MAT_SED"):
    c.execute("INSERT OR IGNORE INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence) "
              "VALUES (?, 'sf', 'field_sample', ?, 'listed_in_dataset')", (s, mat))


def _m(c, mid, s, var, vag, norm=None, unit="percent", src="src:a", stat="value", note=None, num=None):
    _smp(c, s)
    x = float(vag.replace(",", "."))
    c.execute("INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, value_num, "
              "unit_norm, value_norm, normalisation, source_id, source_locator, qc_flag, qc_note) VALUES (?,?,?,?,?,?,?,?,?, 'identity', ?, 'col', "
              "'unchecked', ?)", (mid, s, var, var, stat, vag, x if num is None else num, unit, x if norm is None else norm, src, note))


def _flags(c):
    return {m: (f, n) for m, f, n in c.execute("SELECT measurement_id, qc_flag, qc_note FROM measurement")}


def test_impossible_carbon_nitrogen_loi():
    c = _db()
    _m(c, "c60", "s1", "total_carbon", "88.82")                           # ADC KFDB1-300
    _m(c, "toc_caha", "s2", "total_organic_carbon", "44.96")             # ADC CAHA-T1-07: TN copied from OC
    _m(c, "tn_caha", "s2", "total_nitrogen", "44.96")
    _m(c, "tc_oks", "s3", "total_carbon", "1.00")                        # 863695 OKS-ROG-02
    _m(c, "tn_oks", "s3", "total_nitrogen", "1.59")
    _m(c, "toc_dam", "s4", "total_organic_carbon", "33.51", norm=3.351, num=33.51)    # 936570 Damxung (g/kg): C/N 1.39
    _m(c, "tn_dam", "s4", "total_nitrogen", "24.19", norm=2.419, num=24.19)
    _m(c, "toc_ok", "s5", "total_organic_carbon", "2.0")
    _m(c, "tn_ok", "s5", "total_nitrogen", "0.15")
    _m(c, "toc_low", "s6", "total_organic_carbon", "0.05")                # detection-limit noise: not tested
    _m(c, "tn_low", "s6", "total_nitrogen", "0.06")
    _m(c, "toc_bbg", "s7", "total_organic_carbon", "1.59")               # 963940 Bbg 10: TOC > TC, TIC < 0
    _m(c, "tc_bbg", "s7", "total_carbon", "1.11")
    _m(c, "tic_bbg", "s7", "total_inorganic_carbon", "-0.48")
    _m(c, "toc_eq", "s8", "total_organic_carbon", "0.52")                # within rounding: not flagged
    _m(c, "tc_eq", "s8", "total_carbon", "0.5")
    _m(c, "tc_var", "s9", "total_carbon", "22.33")                       # 863695 VAR-BB-01: TC > LOI, no TIC
    _m(c, "loi_var", "s9", "loss_on_ignition", "3.77")
    _m(c, "tc_cal", "s10", "total_carbon", "5.0")                        # calcareous: TC - TIC = 1.0 < LOI 3.0
    _m(c, "tic_cal", "s10", "total_inorganic_carbon", "4.0")
    _m(c, "loi_cal", "s10", "loss_on_ignition", "3.0")
    _m(c, "r_low", "s11", "toc_tn_ratio_mass", "2.5", unit="dimensionless")
    _m(c, "r_inv", "s12", "toc_tn_ratio_mass", "0.081", unit="dimensionless", note="[audit-fix:cn_inverted] N/C printed")
    _m(c, "r_ok", "s13", "cn_ratio_atomic", "14.2", unit="dimensionless")
    _m(c, "si_neg", "s14", "element_concentration", "-19311", unit="ug_per_g")   # 922724 KY T2-2 pXRF Si
    _m(c, "d13c", "s14", "d13c_toc", "-27.1", unit="permil_VPDB")
    _m(c, "ice_wet", "s15", "ice_content_gravimetric_wet", "103.935")           # 922724 Bal-b4-28
    _m(c, "ice_ok", "s16", "ice_content_gravimetric_wet", "99.0")
    _m(c, "toc_rep", "s17", "total_organic_carbon", "2.15")              # 7.5 % above TC: reproducibility of two analyses
    _m(c, "tc_rep", "s17", "total_carbon", "2.0")
    _m(c, "soc_hg", "s18", "total_organic_carbon", "14.323")             # PermHg: LOI printed 0 = no value
    _m(c, "loi_hg", "s18", "loss_on_ignition", "0")
    _m(c, "r_zero", "s19", "toc_tn_ratio_mass", "0.0", unit="dimensionless")    # 880942: a blank
    _m(c, "r_neg", "s20", "toc_tn_ratio_mass", "-5.7", unit="dimensionless")    # 832973
    out = {}
    K.impossible(c, out)
    f = _flags(c)
    q = {m for m, (fl, _) in f.items() if fl == "questionable"}
    # (critique 2026-11-04) a printed C/N of 0 is flagged too, so that the blank leaves the analysis layer (5 values of 880942 were released)
    assert q == {"c60", "tn_caha", "tn_oks", "tn_dam", "toc_bbg", "tc_bbg", "tic_bbg", "tc_var", "loi_var", "r_low", "r_neg", "si_neg", "ice_wet",
                 "r_zero"}, q
    assert "C/N below 3" in f["tn_dam"][1] and "TN at or above TOC" in f["tn_caha"][1] and "TN at or above TC" in f["tn_oks"][1]
    assert "no TIC" in f["tc_var"][1] and "carbon above 60 %" in f["c60"][1] and "[audit-fix:cn_inverted]" in f["r_inv"][1]
    assert f["r_inv"][0] == "unchecked"                                   # flagged by cn_basis, not twice
    vals = dict(c.execute("SELECT measurement_id, value_norm FROM measurement"))
    assert vals["c60"] == 88.82 and vals["tic_bbg"] == -0.48              # values never change
    before = dict(c.execute("SELECT measurement_id, qc_note FROM measurement"))
    K.impossible(c, {})                                                   # idempotent
    assert before == dict(c.execute("SELECT measurement_id, qc_note FROM measurement"))
    assert out["impossible_flags"]["carbon above 60 %"] == 1


def test_grain_sums_and_fraction_pct():
    c = _db()
    for v, x in (("sand_fraction", "40"), ("silt_fraction", "40"), ("clay_fraction", "21")):      # 101 from integer prints: rounding
        _m(c, f"a_{v}", "g1", v, x)
    for v, x in (("sand_fraction", "50.2"), ("silt_fraction", "40.1"), ("clay_fraction", "12.0")):  # 102.3
        _m(c, f"b_{v}", "g2", v, x)
    for v, x in (("sand_fraction", "0.3"), ("silt_fraction", "0.5"), ("clay_fraction", "0.2")):    # fractions: x100, not flagged
        _m(c, f"c_{v}", "g3", v, x)
        c.execute("UPDATE measurement SET unit_as_given = '%' WHERE measurement_id = ?", (f"c_{v}",))
    for v, x in (("sand_fraction", "48.00"), ("silt_fraction", "44.00"), ("clay_fraction", "9.00")):  # ADC: integers padded, 101
        _m(c, f"e_{v}", "g5", v, x)
    for v, x in (("gravel_fraction_uscs", "10"), ("sand_fraction_uscs", "60"), ("fines_fraction_uscs", "30")):
        _m(c, f"d_{v}", "g4", v, x)
    out = {}
    K.fraction_pct(c, out)
    K.impossible(c, out)
    q = {m for m, (fl, _) in _flags(c).items() if fl == "questionable"}
    assert q == {"b_sand_fraction", "b_silt_fraction", "b_clay_fraction"}, q
    assert out["fraction_pct"]["samples_scaled"] == 1


def test_nodata_codes():
    c = _db()
    c.execute("INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given, surface_elevation_m) VALUES ('sf9', 'st', 'pit', '05Sagwon', 9999)")
    c.execute("INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given, surface_elevation_m) VALUES ('sf8', 'st', 'pit', 'p', 999)")
    _smp(c, "p1")
    _smp(c, "p2")
    c.execute("INSERT INTO position (position_id, sample_id, axis, top, unit, basis, source_id) VALUES ('pos1', 'p1', 'depth_below_surface', 9999, 'cm', 'as_given', 'src:a')")
    c.execute("INSERT INTO position (position_id, sample_id, axis, top, bottom, unit, basis, source_id) VALUES ('pos2', 'p2', 'depth_below_surface', 9999, 50, 'cm', 'as_given', 'src:a')")
    _m(c, "age_err", "p1", "radiocarbon_age_error", "99999", unit="yr")
    _m(c, "age_ok", "p1", "radiocarbon_age_error", "999", unit="yr")
    _m(c, "toc_unc", "p2", "total_organic_carbon", "2.0")
    c.execute("UPDATE measurement SET uncertainty = -9999, uncertainty_kind = 'unknown' WHERE measurement_id = 'toc_unc'")
    out = {}
    K.nodata_codes(c, out)
    assert c.execute("SELECT surface_elevation_m FROM sampling_feature WHERE sf_id = 'sf9'").fetchone()[0] is None
    assert c.execute("SELECT surface_elevation_m FROM sampling_feature WHERE sf_id = 'sf8'").fetchone()[0] == 999
    assert c.execute("SELECT COUNT(*) FROM position WHERE position_id = 'pos1'").fetchone()[0] == 0
    assert "position removed" in c.execute("SELECT note FROM sample WHERE sample_id = 'p1'").fetchone()[0]
    assert c.execute("SELECT top, bottom FROM position WHERE position_id = 'pos2'").fetchone() == (None, 50)
    r = c.execute("SELECT value_num, value_norm, value_text, value_as_given FROM measurement WHERE measurement_id = 'age_err'").fetchone()
    assert r == (None, None, "99999", "99999"), r
    assert c.execute("SELECT value_num FROM measurement WHERE measurement_id = 'age_ok'").fetchone()[0] == 999
    assert c.execute("SELECT uncertainty FROM measurement WHERE measurement_id = 'toc_unc'").fetchone()[0] is None
    assert out["nodata_codes"] == {"surface_elevation": 1, "positions_removed": 1, "position_ends_emptied": 1,
                                   "measurement radiocarbon_age_error": 1, "measurement uncertainty": 1}, out
    K.nodata_codes(c, {})
    assert c.execute("SELECT note FROM sampling_feature WHERE sf_id = 'sf9'").fetchone()[0].count("nodata_codes") == 1


def test_material_oc_both_ways():
    c = _db()
    _smp(c, "peat_low", "MAT_ORG")
    _m(c, "a", "peat_low", "total_organic_carbon", "5.0")                # authors' decision I: MAT_SED
    _smp(c, "peat_loi", "MAT_ORG")
    _m(c, "b", "peat_loi", "loss_on_ignition", "10.0")                   # (decision of the authors, 2026-10-29) LOI < 20.7 %: mineral at any factor
    _smp(c, "sed_high", "MAT_SED")
    _m(c, "d", "sed_high", "total_organic_carbon", "20.0")               # MAT_ORG
    _smp(c, "sed_bad", "MAT_SED")
    _m(c, "e", "sed_bad", "total_organic_carbon", "70.0")                # flagged > 60 %: does not decide
    K.impossible(c, {})
    out = {}
    K.material_oc(c, out)
    mat = dict(c.execute("SELECT sample_id, material_type_code FROM sample"))
    assert (mat["peat_low"], mat["peat_loi"], mat["sed_high"], mat["sed_bad"]) == ("MAT_SED", "MAT_SED", "MAT_ORG", "MAT_SED"), mat
    assert out["material_oc"]["MAT_ORG -> MAT_SED"] == 1 and out["material_oc"]["MAT_SED -> MAT_ORG"] == 1


def test_padded_coordinates():
    assert AK.strip_padding("56.630") == "56.63" and AK.strip_padding("73.000000") == "73" and AK.strip_padding("-160.500") == "-160.5"
    assert AK.strip_padding("68.616667") == "68.616667" and AK.strip_padding("69,50") == "69,50" and AK.strip_padding("70") == "70"
    assert AK.strip_padding("68°30'N") == "68°30'N" and AK.strip_padding(None) == ""
    plain = AK.implied_radius_m("56.630", "-160.500", 56.63)
    padded = AK.implied_radius_m("56.630", "-160.500", 56.63, padded=True)
    assert plain < 100 and padded > 3000, (plain, padded)                # 0.01 / 0.1 deg, not 0.001 deg
    assert AK.implied_radius_m("73.000000", "120.000000", 73.0, padded=True) > 50000      # whole degrees
    assert AK.implied_radius_m("73.000000", "120.000000", 73.0) < 2000   # not padded: the minute cell of a precise print stays
    assert AK.significant_decimals("69.5000", "69.5120") == 3 and AK.significant_decimals("", None) is None
    ev = AK.implied_radius_m("69.5000", "130.2000", 69.5, decimals=AK.significant_decimals("69.5000", "69.5120"))
    assert 30 < ev < 100, ev                                              # the event's rows print 3 decimals
    cls, unc, basis = AK.decimal_location("56.630", "-160.500", 56.63, padded=True)
    assert cls == "rounded_coordinates" and unc == padded and basis == "inferred_from_decimal_precision"
    assert AK.decimal_location("56.630", "-160.500", 56.63)[0] == "precise_method_unstated"


COLS_967494 = ["Event (Name of the coring location)", "Samp dm [g] (after freeze-drying)",
               "Water loss dry wgt [g] (wet weight minus dry weight)", "Water loss dry wgt [%] (the difference between the we...)",
               "Grav ice cont [%] (the ice content (water loss) ...)", "Vol ice cont [%] (the volume of ice in a sample...)",
               "DBD [g/cm**3] (dry weight divided by the vol...)"]
INV_967494 = [
    {"column_as_given": "Ice content, gravimetric (Grav ice cont) [the ice content (water loss) ...]", "variable_code": "ice_content_gravimetric"},
    {"column_as_given": "Water loss per dry weight (Water loss dry wgt) [the difference between the we...] {COMMENT: the difference between "
                        "the wet weight and the dry weight divided by the wet weight}", "variable_code": "water_content_gravimetric_wet"},
    {"column_as_given": "Ice content, volumetric (Vol ice cont) [the volume of ice in a sample...]", "variable_code": "ice_content_volumetric"},
    {"column_as_given": "Density, dry bulk (DBD) [dry weight divided by the vol...]", "variable_code": "dry_bulk_density"}]


def test_match_raw_967494():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE measurement (source_id TEXT, source_locator TEXT, variable_code TEXT)")
    for col, var in ((COLS_967494[3], "water_content_gravimetric_wet"), (COLS_967494[4], "ice_content_gravimetric"),
                     (COLS_967494[5], "ice_content_volumetric"), (COLS_967494[6], "dry_bulk_density")):
        c.execute("INSERT INTO measurement VALUES ('src:pangaea:967494', ?, ?)", (f'column "{col}"', var))
    st = {r["column"]: r["status"] for r in SCP.match_raw(COLS_967494, INV_967494, SCP.locator_columns(c, "src:pangaea:967494"))}
    assert st[COLS_967494[2]] == "NOT LOADED", st
    assert st[COLS_967494[3]] == "loaded as water_content_gravimetric_wet"
    assert st[COLS_967494[4]] == "loaded as ice_content_gravimetric"
    assert st[COLS_967494[1]] == "NOT LOADED" and st[COLS_967494[0]] == "position / metadata column"
    st = {r["column"]: r["status"] for r in SCP.match_raw(COLS_967494, INV_967494)}          # name match alone (no locators)
    assert st[COLS_967494[4]] == "loaded as ice_content_gravimetric" and st[COLS_967494[6]] == "loaded as dry_bulk_density", st


def test_outside_extent_samples():
    c = _db()
    c.execute("INSERT INTO site (site_id, name, lat, lon, location_accuracy_code, location_uncertainty_m, uncertainty_basis) "
              "VALUES ('out', 'Suriname', 5, -55, 'precise_method_unstated', 10, 'stated_by_source')")
    c.execute("INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given) VALUES ('sfo', 'out', 'pit', 'o')")
    for s, sf in (("a", "sf"), ("b", "sfo"), ("c", "sfo"), ("d", "sfo")):
        c.execute("INSERT INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence) "
                  "VALUES (?, ?, 'field_sample', 'MAT_SED', 'listed_in_dataset')", (s, sf))
        c.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id) VALUES (?, 'sample', ?, 'src:ena')", ("o" + s, s))
    c.execute("UPDATE sample SET parent_sample_id = 'b' WHERE sample_id = 'd'")              # a subsample is not counted by the sizes
    per = SCP.outside_extent_samples(c, {"out"}, set(), {"c"})                               # c already out of scope by sample
    assert per["src:ena"] == {"b"}, per
    assert SCP.outside_extent_samples(c, set(), set(), set()) == {}


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        try:
            fn()
            print("PASS", name)
        except Exception as e:  # noqa: BLE001
            fails += 1
            print("FAIL", name, type(e).__name__, str(e)[:300])
    sys.exit(1 if fails else 0)
