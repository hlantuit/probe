"""Offline tests of the literature fixes of the human-audit adjudication (R8 2026-10-29, adjudication_proposed_2026-10-29.csv,
error_open rows): Henkemans 2016 Appendix B (headings in a grid of their own: r6_heading_from; mis-mapped data grids not loaded), Tondu 2012
Table E2 moisture content, Schirrmeister 2025 Table 5 calculated water d18O. No database, no network, no model.

    python -B hpc/tests/run_all.py hpc/tests/test_r8_lit.py"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hpc" / "tests"), str(ROOT / "hpc"), str(ROOT / "schema")]
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables as X                 # noqa: E402
import extract_tables_load as L            # noqa: E402
from test_r6_literature import R6          # noqa: E402
from test_round5_literature import col, mapping, table, yes     # noqa: E402
from test_sc_literature_load import rules                       # noqa: E402

HK = "lit:LIT-0beb613bef"


def test_henkemans_overrides():
    o = L.MAPPING_OVERRIDES
    assert o[f"{HK}|p240t1"]["table_type"] == "other" and o[f"{HK}|p258t2"]["table_type"] == "other"
    assert o[f"{HK}|p289t2"]["table_type"] == "other"
    for tid in ("p288t2", "p290t2", "p291t2"):
        v = o[f"{HK}|{tid}"]
        cols = {e["col"]: e["variable"] for e in v["columns"]}
        assert cols == {3: "d18o_water", 4: "d18o_water", 5: "d2h_water", 6: "d2h_water", 7: "tritium"}, cols   # col 6 = 'δ2H Rpt'
        assert v["r6_heading_from"] == tid[:-1] + "1" and v["material"] == "MAT_WATER_REF" and v["scope"].startswith("water:")
    assert "r6_heading_from" in X.DocBuilderR6.R6_FIELDS and "r6_heading_from" in L.OVERRIDE_EXTRA


def test_heading_grid_of_its_own_keeps_the_person_columns():
    """Henkemans 2016 p290: the heading grid p290t1 sits above the data grid p290t2, which has no heading row."""
    head = table("p290t1", 290, [["Lake", "Name Sample", "δ18O", "δ18O Rpt", "δ2H", "δ2H Rpt"], ["Type", "Date", "", "", "", ""],
                                 ["", "", "‰ VSMOW", "", "", ""]])
    data = table("p290t2", 290, [["L29-2", "2010-09-04", "-6.5", "-6.5", "-96", "-96"], ["L47", "2012-09-01", "-8.5", "-8.5", "-95", "-94"],
                                 ["L17 2", "2010-09-05", "-8.0", "-7.7", "-100", "-100"]])
    cols = [{"col": 3, "header": "δ18O", "variable": "d18o_water", "unit": None}, {"col": 4, "header": "δ18O Rpt", "variable": "d18o_water", "unit": None},
            {"col": 5, "header": "δ2H", "variable": "d2h_water", "unit": None}, {"col": 6, "header": "δ2H Rpt", "variable": "d2h_water", "unit": None}]
    base = {"table_type": "sample_data", "header_rows": [], "id_col": 1, "feature_col": None, "fill_down_cols": [], "depth": {}, "lat_col": None,
            "lon_col": None, "material": "MAT_WATER_REF", "feature_kind": "grab", "columns": cols,
            "verify": {str(c): {"verdict": "yes", "why": "test"} for c in (3, 4, 5, 6)}}
    d = R6("lit:LIT-r8hk", [(head, None, None), (data, None, None)], overrides={"p290t2": dict(base, r6_heading_from="p290t1")})
    vals = sorted((m["source_locator"][-5:], m["variable_code"], m["value_as_given"]) for m in d.meas_list("L47"))
    assert ("col 6", "d2h_water", "-94") in vals and ("col 4", "d18o_water", "-8.5") in vals, vals
    d2 = R6("lit:LIT-r8hk2", [(head, None, None), (data, None, None)], overrides={"p290t2": base})
    assert not d2.labels()                                    # without the heading grid the columns are dropped ('no printed heading')


def test_tondu_moisture_and_schirrmeister_derived_rules():
    r = {(d, t, f): v for d, t, f, v, w in L.SC_RULES if "R8 2026-10-29" in w}
    tv = r[("lit:lit-a347176315", "p179t2", "column_vars")][0]
    assert tv["col"] == 3 and tv["variable"] == "water_content_unspecified"
    dv = r[("10.5194/cp-21-1143-2025", "p20t1", "derived_cols")][0]
    assert dv["variable"] == "d18o_water" and "clumped" in dv["why"]


def test_moisture_column_rule_and_derived_water_on_tables():
    t = table("p179t2", 179, [["depth (cm)", "", "content (%)", "(%)"], ["0.25", "2008.53", "62.56", "18.46"], ["0.75", "2005.24", "56.93", "16.61"],
                              ["1.25", "2002.20", "57.12", "15.91"]], caption="Table E2. Loss-on-ignition data. Mid-point Moisture Organic matter")
    m = mapping([1], [col(3, "content (%)", "loss_on_ignition", "%"), col(4, "(%)", "organic_matter_content", "%")], id_col=2,
                depth={"value_col": 1, "unit": "cm", "axis": "depth_below_surface"}, material="MAT_SED", feature_kind="core")
    with rules(("lit:LIT-r8ton", "p179t2", "column_vars", [{"col": 3, "variable": "water_content_unspecified"}], "Moisture content")):
        d = R6("lit:LIT-r8ton", [(t, m, yes(3, 4))])
    assert {x["variable_code"] for x in d.rows("measurement")} == {"water_content_unspecified", "organic_matter_content"}
    t2 = table("p20t1", 20, [["Sample", "δ18Occ measured (‰ VPDB)", "δ18OW (‰ VSMOW)"], ["Candona candida", "−14.12±0.02", "−18.6±0.7"],
                             ["Cytherissa lacustris", "−14.31±0.02", "−17.8±0.6"], ["Pisidium casertanum", "−14.65±0.02", "−18.9±0.3"]])
    m2 = mapping([1], [col(3, "δ18OW (‰ VSMOW)", "d18o_water", "‰ VSMOW")], id_col=1, material="MAT_REMAINS")
    with rules(("lit:LIT-r8sch", "p20t1", "derived_cols", [{"head": "(?i)δ\\s*18\\s*O\\s*W", "variable": "d18o_water", "why": "calculated"}], "R8")):
        d2 = R6("lit:LIT-r8sch", [(t2, m2, yes(3))])
    ms = d2.rows("measurement")
    assert len(ms) == 3 and all(x["is_derived"] == 1 and x["derivation"] for x in ms) and {x["variable_code"] for x in ms} == {"d18o_water"}
