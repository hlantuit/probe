"""Offline tests of the round-7 fix-check repairs, fix agent A (R7 2026-10-29, batch_*.md,
verdicts_r7/batch_*.csv; Suzann's round-4 check): schema/gidb/units.py and loader.py (an age_unspecified printed in cal yr BP stays on the
calendar scale; a calibrated range printed as two bounds is no duration; 'mkg/L'; the per-mil sign read as '0 t...oo'), hpc/corrections.py
material_oc (the PANGAEA row_oc rule: a carbon computed from LOI never demotes, an LOI < 20.7 % does), hpc/extract_tables_load.py and the
builder DocBuilderR6 of hpc/extract_tables.py (ditto marks read as 'If' / 'n-'; a second date 'DF10-37b' of a field sample 'DF10-37'),
hpc/extract_mapping_overrides.json (Utting 2012 noble-gas tables). No database file, no network, no model.

    python -B hpc/tests/run_all.py hpc/tests/test_r7_lit.py"""
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hpc" / "tests"), str(ROOT / "hpc"), str(ROOT / "schema")]
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import corrections as K                    # noqa: E402
import extract_tables_load as L            # noqa: E402
from gidb import loader, units, validator  # noqa: E402
from test_r6_literature import R6          # noqa: E402
from test_round5_literature import col, mapping, table, yes      # noqa: E402


# ---------------------------------------------------------------------------------------------------------------
# item 1 / 2: cal yr BP of an age_unspecified; ranges printed as two bounds vs true uncertainties
# ---------------------------------------------------------------------------------------------------------------
def test_age_unspecified_cal_yrs_bp_stays_calendar():
    """fixcheck_021/022 (Mahony 2015 Appendix D 'Age of organics (cal yrs BP)' 5,825): stored yr_BP 'after the adapter's identity'."""
    m = units.apply({"variable_code": "age_unspecified", "unit_as_given": "cal yrs BP", "value_num": 5825.0, "statistic": "value",
                     "unit_norm": "cal_yr_BP", "value_norm": 5825.0, "normalisation": "identity"}, "yr_BP")
    assert (m["unit_norm"], m["value_norm"]) == ("cal_yr_BP", 5825.0), m
    m = units.apply({"variable_code": "age_unspecified", "unit_as_given": "cal yr BP", "value_num": 14925.0, "statistic": "value"}, "yr_BP")
    assert (m["unit_norm"], m["value_norm"]) == ("cal_yr_BP", 14925.0), m
    m = units.apply({"variable_code": "age_unspecified", "unit_as_given": "ka cal BP", "value_num": 12.5, "statistic": "value"}, "yr_BP")
    assert (m["unit_norm"], m["value_norm"]) == ("cal_yr_BP", 12500.0), m
    m = units.apply({"variable_code": "age_unspecified", "unit_as_given": "yr BP", "value_num": 100.0, "statistic": "value"}, "yr_BP")
    assert m["unit_norm"] == "yr_BP"                                   # no 'cal' printed: the canonical scale
    m = units.apply({"variable_code": "radiocarbon_age", "unit_as_given": "cal yr BP", "value_num": 100.0, "statistic": "value"}, "yr_BP")
    assert m["unit_norm"] == "yr_BP"                                   # only age_unspecified is relabelled
    assert not units._CAL_UNIT.search("calc") and units._CAL_UNIT.search("calBP") and units._CAL_UNIT.search("Cal yrs. BP")


def test_calibrated_range_bounds_are_dates_not_durations():
    """fixcheck_020 (Mahony 2015 Appendix A DF10-37b 1-sigma 29,775 | 30,800 Cal yr BP): stored as unit yr ('a spread of an age')."""
    r = units.apply({"variable_code": "calibrated_age", "unit_as_given": "Cal yr BP", "value_num": None, "value_low": 29775.0,
                     "value_high": 30800.0, "censoring": "range", "statistic": "range"}, "cal_yr_BP")
    assert (r["unit_norm"], r["value_low_norm"], r["value_high_norm"]) == ("cal_yr_BP", 29775.0, 30800.0), r
    assert "duration" not in (r["normalisation"] or "")
    o = units.apply({"variable_code": "calibrated_age", "unit_as_given": "Cal yr BP", "value_num": None, "value_low": 46615.0,
                     "censoring": "gt", "detection_limit": 46615.0, "statistic": "range"}, "cal_yr_BP")
    assert o["unit_norm"] == "cal_yr_BP" and o["value_low_norm"] == 46615.0, o      # an open range (upper bound not printed)
    # the PANGAEA hpd half-width (873563, err_stat 'range', one number beside an AD age) and the true uncertainties stay durations
    h = units.apply({"variable_code": "calibrated_age", "unit_as_given": "±", "value_num": 112.0, "statistic": "range", "sample_id": "s",
                     "occurrence_id": "o"}, "cal_yr_BP",
                    [{"variable_code": "calibrated_age", "unit_as_given": "a AD/CE", "value_num": 451.0, "statistic": "value", "sample_id": "s",
                      "occurrence_id": "o"}])
    assert (h["unit_norm"], h["value_norm"]) == ("yr", 112.0), h
    for st in ("sd", "se", "error", "uncertainty", "1sd", "2sd", "range_half"):
        e = units.apply({"variable_code": "calibrated_age", "unit_as_given": "ka BP", "value_num": 0.12, "statistic": st}, "cal_yr_BP")
        assert (e["unit_norm"], round(e["value_norm"], 6)) == ("yr", 120.0), (st, e)
    assert units.is_spread({"variable_code": "radiocarbon_age_error", "statistic": "value"})
    assert not units.is_spread({"variable_code": "calibrated_age", "statistic": "range", "value_low": 1.0, "value_high": 2.0})


def _con():
    con = sqlite3.connect(":memory:")
    from gidb import gpkg
    gpkg.init(con)
    con.executescript(loader.DDL.read_text(encoding="utf-8"))
    con.execute("PRAGMA foreign_keys = OFF")
    loader.load_vocab(con)
    return con


def test_loader_keeps_cal_scale_and_range_bounds():
    """loader.load_bundle wiped value_norm of a unit other than the canonical one: its exemptions now follow units.apply."""
    con = _con()
    keep = validator.validate_bundle
    validator.validate_bundle = lambda *a, **k: []
    try:
        ms = [{"measurement_id": "m1", "sample_id": "s1", "variable_code": "age_unspecified", "variable_as_given": "Age of organics (cal yrs BP)",
               "statistic": "value", "value_as_given": "5,825", "value_num": 5825.0, "unit_as_given": "cal yrs BP", "unit_norm": "cal_yr_BP",
               "value_norm": 5825.0, "normalisation": "identity", "source_id": "src:x", "source_locator": "t"},
              {"measurement_id": "m2", "sample_id": "s1", "variable_code": "calibrated_age", "variable_as_given": "Cal yr BP max (1σ)",
               "statistic": "range", "value_as_given": "29,775 | 30,800", "value_num": None, "value_low": 29775.0, "value_high": 30800.0,
               "censoring": "range", "unit_as_given": "Cal yr BP", "source_id": "src:x", "source_locator": "t"},
              {"measurement_id": "m3", "sample_id": "s1", "variable_code": "osl_age", "variable_as_given": "Age dated std dev", "statistic": "sd",
               "value_as_given": "1.2", "value_num": 1.2, "unit_as_given": "ka", "source_id": "src:x", "source_locator": "t"}]
        loader.load_bundle(con, {"measurement": ms})
    finally:
        validator.validate_bundle = keep
    got = {r[0]: r[1:] for r in con.execute("SELECT measurement_id, unit_norm, value_norm, value_low_norm, value_high_norm FROM measurement")}
    assert got["m1"] == ("cal_yr_BP", 5825.0, None, None), got
    assert got["m2"] == ("cal_yr_BP", None, 29775.0, 30800.0), got
    assert got["m3"][0] == "yr" and abs(got["m3"][1] - 1200.0) < 1e-9, got


# ---------------------------------------------------------------------------------------------------------------
# item 5: units 'mkg/L' and the per-mil sign as '0 t...oo'
# ---------------------------------------------------------------------------------------------------------------
def test_mkg_per_litre_and_garbled_permil():
    m = units.apply({"variable_code": "po4", "unit_as_given": "mkg/L", "value_num": 3.6, "statistic": "value"}, "mg_per_L")
    assert m["unit_norm"] == "mg_per_L" and abs(m["value_norm"] - 0.0036) < 1e-12, m
    assert L.unit_norm_of("mkg/L")[0] == "ug_per_L" and L.unit_norm_of("мкг/л")[0] == "ug_per_L"
    for u in ("0 t...oo SMOW", "( 0 !...oo SMOW)", "( 0 /..00 SMOW)", "0 t..oo SMOW"):
        d = units.apply({"variable_code": "d2h_water", "unit_as_given": u, "value_num": -227.0, "statistic": "value"}, "permil_VSMOW")
        assert (d["unit_norm"], d["value_norm"]) == ("permil_VSMOW", -227.0), (u, d)
        assert L.DocBuilder._PERMIL.search(u), u
    assert units.apply({"variable_code": "total_carbon", "unit_as_given": "0 t...oo", "value_num": 1.0}, "percent").get("unit_norm") is None


# ---------------------------------------------------------------------------------------------------------------
# item 3: corrections.material_oc = pangaea_adapter.row_oc
# ---------------------------------------------------------------------------------------------------------------
def _db():
    c = sqlite3.connect(":memory:")
    c.executescript((ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8"))
    c.execute("PRAGMA foreign_keys = OFF")
    return c


def _m(c, mid, s, mat, var, v, vag=None, der=None, note=None):
    c.execute("INSERT OR IGNORE INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence, note) "
              "VALUES (?, 'sf', 'field_sample', ?, 'listed_in_dataset', ?)", (s, mat, note))
    c.execute("INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, value_num, "
              "unit_norm, value_norm, normalisation, derivation, source_id, source_locator, qc_flag) VALUES (?,?,?,?, 'value', ?,?, 'percent', ?, "
              "'identity', ?, 'src:a', 'col', 'unchecked')", (mid, s, var, vag or var, str(v), v, v, der))


def test_material_oc_follows_row_oc():
    c = _db()
    # (cut of 2026-11-04: 17 % organic C, 30 % LOI; the fixcheck_051 values are scaled up so that each case tests the same thing)
    _m(c, "a1", "p927975", "MAT_ORG", "loss_on_ignition", 32.0)                     # fixcheck_051: LOI >= 30, C < 17 computed from LOI
    _m(c, "a2", "p927975", "MAT_ORG", "organic_carbon_from_loi", 16.5, "Carbon [%] (C) Computed/Converted")
    _m(c, "b1", "loi_low", "MAT_ORG", "loss_on_ignition", 15.7)                     # LOI < 30 %, no measured C: mineral
    _m(c, "c1", "tc_low", "MAT_ORG", "total_carbon", 8.0)                           # measured TC < 17: an upper bound, mineral
    _m(c, "d1", "toc_hi", "MAT_ORG", "total_organic_carbon", 20.0)                  # TOC decides before TC
    _m(c, "d2", "toc_hi", "MAT_ORG", "total_carbon", 8.0)
    _m(c, "e1", "toc_loi", "MAT_ORG", "total_organic_carbon", 16.0, der="C = 0.518 x LOI")   # a TOC computed from LOI: an estimate
    _m(c, "e2", "toc_loi", "MAT_ORG", "loss_on_ignition", 33.0)
    _m(c, "f1", "sed_est", "MAT_SED", "organic_carbon_from_loi", 20.0)              # an estimate may make a sediment MAT_ORG
    _m(c, "g1", "old_demoted", "MAT_SED", "organic_carbon_from_loi", 16.5,
       note="[audit-fix:material_oc] was MAT_ORG: measured organic C 16.5 % < 17 %, mineral soil material (2026-10-29)")
    _m(c, "g2", "old_demoted", "MAT_SED", "loss_on_ignition", 32.0)
    # Heslop 2017: OC = 50 % of the organic matter by LOI, no LOI row: the LOI it implies (3 %) is below 30 %; no factor stated: kept
    _m(c, "h1", "heslop", "MAT_ORG", "organic_carbon_from_loi", 1.5, "Soil properties OC content (%)",
       der="Heslop 2017 p3 Methods: OC = 50 % of the organic matter by loss on ignition (400 C, 4 h; Pribyl 2010 factor)")
    _m(c, "i1", "palmtag", "MAT_ORG", "organic_carbon_from_loi", 1.5, "C ea (%) and LOI",
       der="soil organic carbon derived from loss on ignition (LOI550) by the data providers; the conversion is not given in the dataset")
    out = {}
    K.material_oc(c, out)
    mat = dict(c.execute("SELECT sample_id, material_type_code FROM sample"))
    assert mat == {"p927975": "MAT_ORG", "loi_low": "MAT_SED", "tc_low": "MAT_SED", "toc_hi": "MAT_ORG", "toc_loi": "MAT_ORG",
                   "sed_est": "MAT_ORG", "old_demoted": "MAT_ORG", "heslop": "MAT_SED", "palmtag": "MAT_ORG"}, mat
    assert K.loi_factor("C = 0.524 x LOI (column 'LOI [%]')") == 0.524
    assert f"< {K.LOI_MINERAL_PCT:g} %" in c.execute("SELECT note FROM sample WHERE sample_id = 'loi_low'").fetchone()[0]
    assert "material_oc_r7" in c.execute("SELECT note FROM sample WHERE sample_id = 'old_demoted'").fetchone()[0]
    K.material_oc(c, {})                                                             # a second run changes nothing
    assert dict(c.execute("SELECT sample_id, material_type_code FROM sample")) == mat


def test_loi_threshold_is_the_adapters():
    import pangaea_adapter as P
    import material_cut as MC
    assert K.LOI_MINERAL_PCT == P.LOI_MINERAL_PCT == MC.ORG_OM_PCT == 30.0 and MC.ORG_OC_PCT == 17.0
    # (2026-11-04) every consumer of the cut takes it from hpc/material_cut.py, none keeps its own number
    import re as _re
    here = Path(__file__).resolve().parent.parent
    for f in ("corrections.py", "pangaea_adapter.py", "compilations_adapter.py", "canada_adapter.py", "yukon_adapter.py", "repos_adc.py",
              "extract_tables.py"):
        src = (here / f).read_text(encoding="utf-8")
        assert "material_cut" in src, f
        assert not _re.search(r"(?:>=|<)\s*12(?:\.0)?", src.replace("14.007/12.011", "")), f


# ---------------------------------------------------------------------------------------------------------------
# item 4: ditto marks read as 'If', 'n-' (GSC 85-11 Table 2.5)
# ---------------------------------------------------------------------------------------------------------------
def test_gsc_ditto_read_as_if():
    t = table("p51t1", 51, [["SAMPLE", "DEPTH (CM)", "TYPE OF MATERIAL", "d18O ( 0 /oo SMOW)"], ["A", "40-50", "ice wedge", "-21.3"],
                            ["B", "75", '"', "-20.8"], ["F Centre", "360", "If", "-22.5"], ["F Left", "360", "n-", "-23.7"],
                            ["G", "200", "silty sand", "-23.7"], ["H", "300", "If", "-24.6"]],
              caption="Table 2.5 Isotope data for Herschel Island sites", label="Table 2.5")
    m = mapping([1], [col(4, "d18O ( 0 /oo SMOW)", "d18o_water", "( 0 /oo SMOW)")], id_col=1,
                depth={"value_col": 2, "unit": "cm", "axis": "depth_below_surface"}, feature_kind="exposure")
    d = R6("gsc:r7ditto", [(t, m, yes(4))])
    for lab in ("A", "B", "F Centre", "F Left"):
        s = d.sample(lab)
        assert (s["material_type_code"], s["ice_form_code"]) == ("MAT_ICE", "FORM_WEDGE"), (lab, s)
    assert d.sample("H")["material_type_code"] == "MAT_SED"                         # the ditto of 'silty sand'
    assert L._DITTO_OCR.match("If") and L._DITTO_OCR.match("n-") and not L._DITTO_OCR.match("ice")


# ---------------------------------------------------------------------------------------------------------------
# item 1: a second date 'DF10-37b' of the field sample 'DF10-37' (Mahony 2015)
# ---------------------------------------------------------------------------------------------------------------
def test_second_date_takes_the_field_samples_material_and_position():
    ta = table("p194t1", 194, [["Site", "Sample", "14C date", "Lab ID", "Material"],
                               ["Lower Quartz", "DF10-36", "26,500", "UCIAMS-101899", "twigs"],
                               ["Lower Quartz", "DF10-37", "26,000", "UCIAMS-101900", "peat"],
                               ["Lower Quartz", "DF10-37b", "26,070", "UCIAMS-101901", "grass"]])
    ma = mapping([1], [col(3, "14C date", "radiocarbon_age", "14C yr BP"), col(4, "Lab ID", "lab_code"), col(5, "Material", "dated_material")],
                 id_col=2, feature_col=1, material=None)
    tc = table("p198t1", 198, [["Site", "Sample", "%C"], ["Lower Quartz", "DF10-36", "1.20"], ["Lower Quartz", "DF10-37", "3.17"]])
    mc = mapping([1], [col(3, "%C", "total_carbon", "%")], id_col=2, feature_col=1, material=None)
    td = table("p200t1", 200, [["Site", "Sample", "Material", "Height in section (m)", "δ18O (‰)"],
                               ["Lower Quartz", "DF10-36", "hand sample", "8.00", "-24.1"],
                               ["Lower Quartz", "DF10-37", "hand sample", "8.50", "-24.4"]])
    md = mapping([1], [col(5, "δ18O (‰)", "d18o_water", "‰")], id_col=2, feature_col=1, material=None,
                 depth={"value_col": 4, "unit": "m", "axis": "height_above_base"})
    d = R6("lit:LIT-r7mah", [(ta, ma, yes(3, 4, 5)), (tc, mc, yes(3)), (td, md, yes(5))])
    s = d.sample("DF10-37b")
    assert s["material_type_code"] == "MAT_SED" and "second date of the field sample 'DF10-37'" in s["note"], s
    assert d.sample("DF10-37")["material_type_code"] == "MAT_SED"
    ps = d.positions("DF10-37b")
    assert len(ps) == 1 and (ps[0]["axis"], ps[0]["value"], ps[0]["basis"]) == ("height_above_base", 8.5, "derived"), ps
    assert "DF10-37" in ps[0]["derivation"]
    assert [p["value"] for p in d.positions("DF10-37")] == [8.5]


# ---------------------------------------------------------------------------------------------------------------
# item 6: SU057, Utting 2012 noble-gas tables are not loaded
# ---------------------------------------------------------------------------------------------------------------
def test_utting_noble_gas_tables_not_loaded():
    ov = json.loads((ROOT / "hpc" / "extract_mapping_overrides.json").read_text(encoding="utf-8"))
    for k in ("lit:LIT-4e959c35dd|p129t1", "lit:LIT-4e959c35dd|p130t2"):
        assert ov[k]["table_type"] == "other" and "SU057" in ov[k]["_why"]
