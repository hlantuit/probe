"""Offline tests of the load-side repairs of the source-complete review (source-complete review, 2026-10-27; L1-L9.md,
verdicts_sc/literature_*.csv): hpc/extract_tables_load.py (number forms, ranges, verifier flags, one sample per field sample of a document,
materials, ice form, frozen state, person rules of hpc/literature_load_rules.csv, duplicates of data publications, borehole features) and
hpc/scope_check.py (partial out-of-scope notes of the coordinate review). Every fixture is a few rows as the packets show them; the tables go
through the round-5 builder (extract_tables.DocBuilderR5) with the harness of test_round5_literature.py. No database, no network.

    python -B hpc/tests/run_all.py hpc/tests/test_sc_literature_load.py"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hpc" / "tests"), str(ROOT / "hpc"), str(ROOT / "schema")]
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables_load as L            # noqa: E402
import scope_check as S                    # noqa: E402
from test_round5_literature import Doc, col, mapping, pages_with, table, yes      # noqa: E402


class rules:
    """Rules of hpc/literature_load_rules.csv for one test document, removed afterwards."""

    def __init__(self, *rows):
        self.rows = [(d.lower(), t, f, v, w) for d, t, f, v, w in rows]

    def __enter__(self):
        L.SC_RULES.extend(self.rows)

    def __exit__(self, *a):
        for r in self.rows:
            L.SC_RULES.remove(r)


# ---------------------------------------------------------------------------------------------------------------
# scope_check: the review note about a part of a group (literature_004)
# ---------------------------------------------------------------------------------------------------------------
def test_review_partial_note_is_not_applied_to_the_group():
    r = S.review_out_of_scope()
    keys = {k[1] for k in r if k[0] == "src:doi:10.4095/293531"}
    assert "Inuvik Airport" in keys                                   # the precipitation table stays out
    assert not keys & {"HER 5", "GRAB", "SAMPLES", "Herschel Island (Table 2.5)"}, keys       # 42 HER 5A/5B samples were wrongly out
    assert not any("Mayo" in k or k == "Herschel Island (Table 3.4)" for k in keys), keys        # 33 Mayo samples were wrongly out
    assert S.REVIEW_PARTIAL.search("2026-10-22: the rest of Table 2.5 (Herschel precipitation and sea ice, p49, out of scope")
    assert not S.REVIEW_PARTIAL.search("Groundwater/river/cave water: out of scope (F1)")


# ---------------------------------------------------------------------------------------------------------------
# number forms
# ---------------------------------------------------------------------------------------------------------------
def test_number_forms():
    assert L.sc_cell("− 0.3", "sample_temperature")[0] == "-0.3"                       # Liebmann 2024
    assert L.sc_cell("∼1.60", "dry_bulk_density")[0] == "~1.60"                        # CRREL SR 90-1 (read as -1.60)
    assert L.sc_cell("45.200 ± 1100", "radiocarbon_age")[0] == "45200 ± 1100"          # Vasil'chuk 2001
    assert L.sc_cell("45.200 ± 1100", "radiocarbon_age", "ka BP")[0] == "45.200 ± 1100"   # ka: a decimal point
    assert L.sc_cell("11 350 ± 70", "radiocarbon_age")[0] == "11350 ± 70"              # Oksanen 2005
    assert L.sc_cell("2 040–2 150", "calibrated_age")[0] == "2040–2150"
    assert L.sc_cell("33,691-34,683", "calibrated_age")[0] == "33691-34683"            # Schirrmeister bg-2016-283
    v, notes, x = L.sc_cell("24910 +540/-500", "radiocarbon_age")                       # Meyer 2002, Grosse 2005
    assert v == "24910" and x["unc"] == "540" and "asymmetric" in notes[0]
    assert L.sc_cell("< modern", "radiocarbon_age")[2] == {"modern": "<"}
    assert L.sc_cell("11 350", "total_organic_carbon")[0] == "11 350"                  # not an age: untouched
    assert L.sigma_of("Calibrated age BP 1-σ max") == "1-sigma" and L.sigma_of("2σ (95.4%)") == "2-sigma" and L.sigma_of("cal BP") is None
    assert L.unit_norm_of("10−8 m3/kg") == ("1e-6_m3_per_kg", 0.01, "x0.01")           # Lupachev 2025 magnetic susceptibility
    assert L.unit_norm_of("14C years")[0] == "yr_BP"                                   # Vonk 2017


def test_ages_modern_pmc_and_open_ranges():
    t = table("p42t1", 42, [["Sample", "14C ages [a BP]", "± [a]", "Cal BP min (1σ)", "Cal BP max (1σ)"],
                            ["B4-2a", "105.7 a", "0.33", "", ""], ["B4-6", "45.200 ± 1100", "", "46,615", "-"], ["B4-8", "1,700", "30", "1,560", "1,690"],
                            ["B4-7", "< modern", "", "", ""], ["B4-9", "11 350 ± 70", "", "13,100", "13,300"], ["B4-10", "2,125", "30", "2,040", "2,150"]],
              notes="a Modern sample, uncertainty given in percent modern carbon (pMC)")
    m = mapping([1], [col(2, "14C ages [a BP]", "radiocarbon_age", "a BP"), col(3, "± [a]", "radiocarbon_age_error", "a"),
                      col(4, "Cal BP min (1σ)", "calibrated_age", "cal BP"), col(5, "Cal BP max (1σ)", "calibrated_age", "cal BP")], id_col=1)
    d = Doc("lit:LIT-sctest1", [(t, m, yes(2, 3, 4, 5))])
    a = d.meas("B4-2a")
    assert "radiocarbon_age" not in a and a["f14c"]["value_norm"] == 1.057 and "radiocarbon_age_error" not in a, a
    b = d.meas("B4-6")
    assert b["radiocarbon_age"]["value_num"] == 45200 and b["radiocarbon_age"]["value_as_given"] == "45.200 ± 1100" and b["radiocarbon_age"]["uncertainty"] == 1100
    assert b["calibrated_age"]["censoring"] == "gt" and b["calibrated_age"]["value_low"] == 46615 and b["calibrated_age"]["value_num"] is None, b
    assert d.meas("B4-7")["radiocarbon_age"]["censoring"] == "lt" and d.meas("B4-7")["radiocarbon_age"]["value_text"] == "< modern"
    c = d.meas("B4-9")
    assert c["radiocarbon_age"]["value_num"] == 11350 and c["radiocarbon_age"]["uncertainty"] == 70
    assert (c["calibrated_age"]["value_low"], c["calibrated_age"]["value_high"]) == (13100, 13300) and "1-sigma" in c["calibrated_age"]["qc_note"], c


def test_verifier_close_alone_is_not_questionable():
    t = table("p54t1", 54, [["Sample", "Cal. AMS ages (ka BP)"], ["K2-9", "12.3"], ["K2-10", "200"]])
    m = mapping([1], [col(2, "Cal. AMS ages (ka BP)", "calibrated_age", "ka BP")], id_col=1)
    d = Doc("lit:LIT-sctest2", [(t, m, {"2": {"verdict": "close", "why": "not explicitly calendar years"}})])
    x = d.meas("K2-9")["calibrated_age"]
    assert x["qc_flag"] == "unchecked" and "[verifier_close]" in x["qc_note"], x


# ---------------------------------------------------------------------------------------------------------------
# one sample per field sample of a document (Mahony, Vonk, Jongejans, Lupachev, Morozova)
# ---------------------------------------------------------------------------------------------------------------
def test_same_sample_in_two_tables_is_one_sample():
    t1 = table("p76t1", 76, [["Sample", "Depth (cm)", "TOC (wt%)"], ["BAL16-B4-2", "8", "13.6"], ["BAL16-B4-4", "120", "2.1"]],
               caption="Table A.1 BAL16-B4 samples")
    t2 = table("p45t1", 45, [["Sample", "Depth (cm)", "TOC (wt%)", "BIT"], ["BAL16-B4-2", "8", "13.6", "0.91"], ["BAL16-B4-4", "120", "2.1", "0.88"]],
               caption="Table 4.5 BIT index")
    m1 = mapping([1], [col(3, "TOC (wt%)", "total_organic_carbon", "wt%")], id_col=1, depth={"value_col": 2, "unit": "cm"})
    m2 = mapping([1], [col(3, "TOC (wt%)", "total_organic_carbon", "wt%"), col(4, "BIT", "bit_index")], id_col=1, depth={"value_col": 2, "unit": "cm"})
    d = Doc("lit:LIT-sctest3", [(t1, m1, yes(3)), (t2, m2, yes(3, 4))])
    assert len({s["sample_id"] for s in d.rows("sample")}) == 2, d.labels()
    ms = d.meas_list("BAL16-B4-2")
    assert sorted(x["variable_code"] for x in ms) == ["bit_index", "total_organic_carbon"], ms        # TOC once, BIT on the same sample
    assert len({f["sf_id"] for f in d.rows("sampling_feature")}) == 1


def test_same_label_with_another_value_stays_apart():
    """Vasil'chuk 2001 Table 2 'GIN-4016' is a misprinted lab number: its age differs from Table 1 GIN-4016, so it is another sample."""
    t1 = table("p6t1", 6, [["Lab no.", "Date (BP)"], ["GIN-4016", "21300 ± 200"], ["GIN-4588", "29,900 ± 400"]])
    t2 = table("p7t1", 7, [["Lab no.", "Date (BP)"], ["GIN-4016", "19480 ± 100"], ["GIN-4588", "29,900 ± 400"]])
    m = mapping([1], [col(2, "Date (BP)", "radiocarbon_age", "BP")], id_col=1)
    d = Doc("lit:LIT-sctest4", [(t1, m, yes(2)), (t2, dict(m), yes(2))])
    assert len({s["sample_id"] for s in d.rows("sample") if s["label"] == "GIN-4016"}) == 2
    assert len({s["sample_id"] for s in d.rows("sample") if s["label"] == "GIN-4588"}) == 1             # the same date: one sample, one value
    assert sum(1 for x in d.rows("measurement") if x["value_as_given"] == "29,900 ± 400") == 1


def test_unlabelled_rows_same_feature_and_depth_merge():
    """Lupachev 2025: Table 2 repeats the horizons of Table 1 (same profile, same depth) under another site sentence."""
    t1 = table("p6t1", 6, [["Profile", "Depth (cm)", "pH"], ["BTG−23−08", "40", "6.1"], ["BTG−23−08", "20", "6.3"]])
    t2 = table("p7t1", 7, [["Profile", "Depth (cm)", "Clay (%)"], ["BTG-23-08", "40", "12"]])
    m1 = mapping([1], [col(3, "pH", "ph_sediment")], feature_col=1, depth={"value_col": 2, "unit": "cm"})
    m2 = mapping([1], [col(3, "Clay (%)", "clay_fraction", "%")], feature_col=1, depth={"value_col": 2, "unit": "cm"})
    d = Doc("lit:LIT-sctest5", [(t1, m1, yes(3)), (t2, m2, yes(3))])
    sids = {m["sample_id"] for m in d.rows("measurement")}
    assert len(sids) == 2, [(m["sample_id"], m["variable_code"]) for m in d.rows("measurement")]


# ---------------------------------------------------------------------------------------------------------------
# material, ice form, frozen state
# ---------------------------------------------------------------------------------------------------------------
def test_dated_material_and_own_material():
    td = table("p199t1", 199, [["Sample", "Material", "d2H (‰)"], ["MM12-74", "core sample", "-224.5"], ["MM12-75", "hand sample", "-210.9"],
                               ["MM12-76", "ice wedge", "-227.5"]])
    ta = table("p201t1", 201, [["Sample", "14C date", "Material"], ["MM12-74", "27,220", "twigs"], ["P-1", "3,410", "plant remains"],
                               ["P-2", "5,200", "bulk"], ["P-3", "6,100", "Peat"]])
    md = mapping([1], [col(3, "d2H (‰)", "d2h_water", "‰")], id_col=1)
    ma = mapping([1], [col(2, "14C date", "radiocarbon_age", "BP")], id_col=1)
    d = Doc("lit:LIT-sctest6", [(ta, ma, yes(2)), (td, md, yes(3))])            # the dating table first, as Mahony Appendix A
    assert d.sample("MM12-74")["material_type_code"] == "MAT_CORE"          # the dated twig does not make the core sample remains
    assert d.sample("P-1")["material_type_code"] == "MAT_REMAINS"
    assert d.sample("P-2")["material_type_code"] == "MAT_SED"
    assert d.sample("P-3")["material_type_code"] == "MAT_ORG"


def test_ice_form_from_caption_and_footnote():
    t = table("p2t1", 2, [["Sample", "δ18O (‰)"], ["YuV-16S/ 25", "-25.40"], ["YuV-16S/ 26", "-24.9"]],
              caption="Table 2. Oxygen isotope composition of samples of Late Pleistocene ice wedge")
    m = mapping([1], [col(2, "δ18O (‰)", "d18o_water", "‰")], id_col=1, material="MAT_ICE")
    d = Doc("lit:LIT-sctest7", [(t, m, yes(2))])
    assert d.sample("YuV-16S/ 25")["ice_form_code"] == "FORM_WEDGE", d.sample("YuV-16S/ 25")
    t2 = table("p7t1", 7, [["No.", "δ18O (‰)"], ["6 *", "-20.1"], ["7", "-25.2"]], caption="Ice samples", notes="* tabular ground ice samples are marked with an asterisk")
    d2 = Doc("lit:LIT-sctest8", [(t2, mapping([1], [col(2, "δ18O (‰)", "d18o_water", "‰")], id_col=1, material="MAT_ICE"), yes(2))])
    assert d2.sample("6 *")["ice_form_code"] == "FORM_TABULAR"


def test_frozen_state_from_cryostructure_column():
    """BzPM 0725 Appendix A.3 (authors' decision A): 'unfrozen', 'half frozen' in the 'Cryo- structure' column are the frozen state."""
    t = table("p247t1", 247, [["Sample", "Depth (cm)", "Cryo- structure", "TOC (%)"], ["PG2410-08", "800", "unfrozen", "1.1"],
                              ["PG2410-09", "900", "frozen, ice lenses", "1.2"], ["PG2410-10", "950", "half frozen", "1.3"], ["PG2410-11", "990", "", "1.0"]])
    m = mapping([1], [col(3, "Cryo- structure", "cryostructure"), col(4, "TOC (%)", "total_organic_carbon", "%")], id_col=1,
                depth={"value_col": 2, "unit": "cm"})
    d = Doc("bzpm:sctest0725", [(t, m, yes(3, 4))])
    a, b, c, z = (d.sample(x) for x in ("PG2410-08", "PG2410-09", "PG2410-10", "PG2410-11"))
    assert (a["frozen_state"], a["frozen_state_as_given"], a["physical_status"]) == ("unfrozen", "unfrozen", "unknown"), a
    assert b["frozen_state"] == "frozen" and c["frozen_state"] == "partially_frozen" and z["frozen_state"] is None
    assert "cryostructure" not in d.meas("PG2410-08") and d.meas("PG2410-09")["cryostructure"]["value_text"] == "frozen, ice lenses"


# ---------------------------------------------------------------------------------------------------------------
# person rules (hpc/literature_load_rules.csv)
# ---------------------------------------------------------------------------------------------------------------
def test_rules_scope_point_radius_and_units():
    t = table("p9t1", 9, [["Sample", "type", "EC", "pH"], ["UtC-7407", "USI 8 / 70-80 cm", "120", "6.1"], ["UtC-7402", "USI 1 / 40-50 cm", "110", "6.0"],
                          ["17", "RW", "25", "5.8"]])
    m = mapping([1], [col(3, "EC", "electrical_conductivity_water"), col(4, "pH", "ph_water")], id_col=1)
    with rules(("lit:LIT-sctest9", "*", "sc_row_scope", [{"rx": r"\bUSI\s*8\b", "scope": "other: USI 8 is a non-permafrost hummock"},
                                                         {"rx": r"(?:^|\|\s*)(?:RW|SW)(?:\s*\||$)", "scope": "water: rain water"}], "test"),
               ("lit:LIT-sctest9", "*", "sc_unit_head", [{"head": r"^\s*EC\s*$", "unit": "µS/cm", "why": "Appendix 7 prints EC (µS/cm)"}], "test"),
               ("lit:LIT-sctest9", "*", "sc_point", [{"rx": "", "lat": 65.75, "lon": 57.5, "unc": 50, "name": "Usinsk", "lat_as_given": "65° 45'",
                                                       "lon_as_given": "57° 30'", "why": "test point"}], "test"),
               ("lit:LIT-sctest9", "*", "sc_radius", [{"rx": "", "unc": 4000, "why": "a 12 km2 study area"}], "test")):
        d = Doc("lit:LIT-sctest9", [(t, m, yes(3, 4))])
    assert "[scope:out:other: USI 8" in d.sample("UtC-7407")["note"] and not (d.sample("UtC-7402")["note"] or "").count("scope:out")
    assert d.sample("17")["material_type_code"] == "MAT_WATER_REF" and "[scope:out:water" in d.sample("17")["note"]
    ec = d.meas("UtC-7402")["electrical_conductivity_water"]
    assert ec["unit_as_given"] == "µS/cm" and ec["unit_norm"] == "uS_per_cm" and ec["value_norm"] == 110, ec
    st = d.site("UtC-7402")
    assert (st["lat"], st["lon"], st["location_uncertainty_m"], st["coords_as_given"]) == (65.75, 57.5, 4000.0, "65° 45' 57° 30'"), st


def test_rules_table_scope_and_column_off():
    t = table("p155t1", 155, [["Soil", "Specific gravity", "Optimum water content (%)"], ["Fort Edwards", "2.69", "13.0"], ["Green River", "2.65", "15.0"],
                              ["Durango", "2.70", "25.0"]])
    m = mapping([1], [col(2, "Specific gravity", "specific_gravity"), col(3, "Optimum water content (%)", "water_content_unspecified", "%")], id_col=1)
    with rules(("crrel:sctest", "p155t*", "scope", "other: laboratory soils (PI decision H)", "test"),
               ("crrel:sctest", "*", "column_vars", [{"head": "(?i)optimum|proctor", "variable": None, "why": "Proctor optimum"}], "test")):
        d = Doc("crrel:sctest", [(t, m, yes(2, 3))])
    assert "[scope:out:other: laboratory soils" in d.sample("Fort Edwards")["note"]
    assert set(d.meas("Fort Edwards")) == {"specific_gravity"}


def test_borehole_feature_from_label_and_place_rule():
    """Pumple 2016: a feature per sample label at place_name_only / 100 m; the BH13 rows sat on BH12F."""
    site = table("p52t1", 52, [["Borehole", "Latitude", "Longitude"], ["BH12B", "62.55591", "-140.97339"], ["BH13", "62.34209", "-140.57761"]])
    ms = mapping([1], [], id_col=1, lat_col=2, lon_col=3, ttype="site_coordinates")
    t = table("p217t1", 217, [["Sample", "Borehole", "δ18O (‰)"], ["BH12B-62-1 (top)", "BH12F", "-20.1"], ["BH12B-83-2", "BH12F", "-21.0"],
                              ["BH13-68 (63-68)", "", "-22.0"]])
    m = mapping([1], [col(3, "δ18O (‰)", "d18o_water", "‰")], id_col=1, fill_down_cols=[2])
    with rules(("lit:LIT-sctest10", "*", "sc_place", [{"rx": r"^BH13(?![0-9A-Za-z])", "place": "BH13"}], "test")):
        d = Doc("lit:LIT-sctest10", [(site, ms, None), (t, m, yes(3))], gazetteer=False)
    sf = {f["sf_id"]: f for f in d.rows("sampling_feature")}
    a, c = sf[d.sample("BH12B-62-1 (top)")["sf_id"]], sf[d.sample("BH13-68 (63-68)")["sf_id"]]
    assert a["label_as_given"] == "BH12B" and a["location_accuracy_code"] == "precise_method_unstated", a
    assert sf[d.sample("BH12B-83-2")["sf_id"]]["sf_id"] == a["sf_id"]
    assert c["label_as_given"] == "BH13" and (c["lat"], c["lon"]) == (62.34209, -140.57761), c


# ---------------------------------------------------------------------------------------------------------------
# duplicates of data publications
# ---------------------------------------------------------------------------------------------------------------
class _Cache:
    def __init__(self, by_src):
        self.by_src = by_src


def test_linked_match_by_unique_field_number_and_censored_values():
    cache = _Cache({"src:pangaea:933094": {
        "smp:A": {"occ": "occ:A", "label": "YuV-16S/25", "feat": "Seyakha_terrace", "depth": None, "values": {"d18o_water": [-25.40]}},
        "smp:B": {"occ": "occ:B", "label": "K2-9", "feat": "Lena2009_K2", "depth": None, "values": {"calibrated_age": [6.674, 6674.0]},
                  "vars_any": {"radiocarbon_age"}}}})
    li = L.LinkedIndex(cache, {"src:pangaea:933094"})
    hit = li.match("YuV-16S/ 25", "YuV-16S (Table 2)", None, {"d18o_water": (-25.40, 2)})
    assert hit and hit[0] == "smp:A" and "unique_field_number" in hit[2], hit
    assert li.match("YuV-16S/ 25", "YuV-16S (Table 2)", None, {"d18o_water": (-21.0, 2)}) is None          # a contradicting number: no match
    assert li.match("К2-9", "K2-5 (Table 3-1)", None, {"calibrated_age": (6674.0, 0)})[0] == "smp:B"        # Cyrillic К, an age in ka
    assert "radiocarbon_age" in li.vars_any["smp:B"]


def test_rules_file_is_valid():
    assert L.SC_RULES and all(f in L.SC_FIELDS | {"scope", "label_scope", "column_vars", "derived_cols"} for _, _, f, _, _ in L.SC_RULES)
    docs = {d for d, *_ in L.SC_RULES}
    assert "10.5194/bg-2020-439" in docs and "lit:lit-0aa1cc410e" in docs


def _schirrmeister_table5():
    t = table("p20t1", 20, [["Sample", "N", "δ18OW (‰ VSMOW)"], ["Candona candida", "18 (1)", "−18.6±0.7"], ["Cytherissa lacustris", "21 (1)", "−17.8±0.6"],
                            ["Pisidium casertanum", "15 (2)", "−18.9±0.3"]])
    return t, mapping([1], [col(3, "δ18OW (‰ VSMOW)", "d18o_water", "‰ VSMOW")], id_col=1)


def test_sc_place_with_its_own_point():
    """Schirrmeister 2025 Table 5 (rebuild 2026-10-28): Table A1 prints Oya 5-1 on two lines of one cell, so the document has no place 'Oya 5-1';
    the rule gives its point and Candona is placed there."""
    t, m = _schirrmeister_table5()
    with rules(("lit:LIT-sctest11", "*", "sc_place", [{"rx": "(?i)candona", "place": "Oya 5-1", "lat": 72.68, "lon": 143.53, "unc": 600,
                                                       "lat_as_given": "72.68000", "lon_as_given": "143.53000", "why": "Table A1 p31"}], "test")):
        d = Doc("lit:LIT-sctest11", [(t, m, yes(3))])
    st = d.site("Candona candida")
    assert (st["lat"], st["lon"], st["location_uncertainty_m"], st["name"]) == (72.68, 143.53, 600.0, "Oya 5-1"), st
    assert sorted(d.labels()) == ["Candona candida", "Cytherissa lacustris", "Pisidium casertanum"] and not d.ctx.internal_errors


def test_failing_sc_place_keeps_the_rows_with_a_qc_note():
    t, m = _schirrmeister_table5()
    with rules(("lit:LIT-sctest12", "*", "sc_place", [{"rx": "(?i)candona", "place": "Nowhere 9", "why": "test"}], "test")):
        d = Doc("lit:LIT-sctest12", [(t, m, yes(3))])
    assert sorted(d.labels()) == ["Candona candida", "Cytherissa lacustris", "Pisidium casertanum"], d.labels()
    sid = d.sample("Candona candida")["sample_id"]
    q = [x for x in d.rows("qc_issue") if x["entity_id"] == sid and x["rule"] == "sc_place_not_applied"]
    assert len(q) == 1 and "Nowhere 9" in q[0]["message"] and not d.ctx.internal_errors, (q, d.ctx.internal_errors)
    assert d.site("Candona candida")["lat"] == 69.0                    # the default place (the test gazetteer point)
