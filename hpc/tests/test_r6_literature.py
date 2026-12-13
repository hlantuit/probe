"""Offline tests of the round-6 literature repairs (R6 2026-10-29,  group L; reports_r6/batch_*.md,
verdicts_r6/batch_*.csv): hpc/extract_tables_load.py (a person's variable is final, a person's verdict wins over a merged-cell copy, field numbers
keep the separator between digit groups, positions of a matched dataset sample, single-letter labels, OCR digits, 'cal yrs BP', mg/g in %, the row
rule of a table with scope rules), hpc/extract_tables_llm.py (section titles are no headings of a continuation page) and the builder DocBuilderR6
of hpc/extract_tables.py (table parts, a stated feature or position, aliases of another table, ice forms by label, extract notes, footnotes that
mark composites or reworked material, 14C ages without unit, dated fractions vs the sample's own material, coordinate-review entries of another
borehole, depths cut in a narrow cell). Every fixture is a few rows as the round-6 packets and PDFs print them. No database, no network, no model.

    python -B hpc/tests/run_all.py hpc/tests/test_r6_literature.py"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hpc" / "tests"), str(ROOT / "hpc"), str(ROOT / "schema")]
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables as X                 # noqa: E402
import extract_tables_llm as LL            # noqa: E402
import extract_tables_load as L            # noqa: E402
from test_round5_literature import Doc, col, mapping, table, yes      # noqa: E402
from test_sc_literature_load import rules                             # noqa: E402


class R6(Doc):
    """The round-5 harness with the round-6 builder; the table parts a person splits off (r6_parts) are built too."""

    def __init__(self, doc_id, tables, **kw):
        ovr = kw.get("overrides") or {}
        for tid, o in ovr.items():                      # kept for the parts, which are built after the harness removed them
            L.MAPPING_OVERRIDES[f"{doc_id}|{tid}"] = o
        try:
            super().__init__(doc_id, tables, builder=X.DocBuilderR6, **kw)
            have = {t["table_id"] for t, m, v in tables}
            for t in self.db.tj["tables"]:
                clean = self.db.accepted.get(t["table_id"])
                if t["table_id"] in have or not clean:
                    continue
                b, n = self.db.build_table(t, clean, None)
                if b is not None:
                    self.bundles.append(b)
        finally:
            for tid in ovr:
                L.MAPPING_OVERRIDES.pop(f"{doc_id}|{tid}", None)


# ---------------------------------------------------------------------------------------------------------------
# L1: a person's variable is final; a person's verdict wins over the model's verdict of a merged-cell copy
# ---------------------------------------------------------------------------------------------------------------
def test_person_variable_is_not_undone_by_the_basis_rule():
    """Liebmann 2024 Table 1 'BD' (literature_589/636): the person's dry_bulk_density went back to bulk_density_unspecified."""
    t = table("p6t1", 6, [["Horizon", "Depth [cm]", "BD [g cm−3]", "Water content [vol.%]"], ["Bw", "11–13", "1.09", "35.82"],
                          ["C2", "35–100", "1.30", "12.17"]])
    m = mapping([1], [col(3, "BD [g cm−3]", "dry_bulk_density", "g cm−3"), col(4, "Water content [vol.%]", "water_content_volumetric", "%")],
                id_col=1, depth={"top_col": 2, "bottom_col": 2, "unit": "cm", "axis": "depth_below_surface"}, material="MAT_SED", feature_kind="pit")
    with rules(("lit:LIT-r6bd", "*", "column_vars", [{"head": "^\\s*BD\\b", "variable": "dry_bulk_density"}], "dried 65 C")):
        d = R6("lit:LIT-r6bd", [(t, m, yes(3, 4))])
    bd = d.meas("Bw")
    assert "dry_bulk_density" in bd and "bulk_density_unspecified" not in bd, bd.keys()
    assert "set by a person" in bd["dry_bulk_density"]["qc_note"]


def test_person_verdict_wins_over_the_verdict_of_a_merged_copy():
    """Jongejans 2017 p77 (literature_590/657): 'Clay [vol%]' printed in three merged-cell slots (18-20); the model's 'no' on slot 18 moved
    onto slot 19 and hid the person's 'yes': clay, silt and sand were never loaded."""
    cells = [["Sample ID", "Depth", "Clay", "Clay", "Clay"], ["", "[cm]", "[vol%]", "[vol%]", "[vol%]"],
             ["BAL16-B4-20", "453", "0.0", "0.0", "0.0"], ["BAL16-B4-21", "488", "", "0.1", ""], ["BAL16-B4-22", "515", "", "0.2", ""]]
    t = table("p77t1", 77, cells)
    m = mapping([1, 2], [col(4, "Clay [vol%]", "clay_fraction", "vol%")], id_col=1,
                depth={"value_col": 2, "unit": "cm", "axis": "depth_below_surface"}, material="MAT_SED")
    ver = {"3": {"verdict": "no", "why": "vol% not mass %"}, "4": {"verdict": "no", "why": "vol% not mass %"}, "5": {"verdict": "no", "why": "x"}}
    d = R6("lit:LIT-r6vf", [(t, m, ver)], overrides={"p77t1": {"verify": {"4": {"verdict": "yes", "why": "person"}}}})
    assert "clay_fraction" in d.meas("BAL16-B4-21"), d.meas("BAL16-B4-21").keys()


# ---------------------------------------------------------------------------------------------------------------
# L5: BzPM 0489 field numbers; aliases of Appendix 4-4; a peat lens that is the sample
# ---------------------------------------------------------------------------------------------------------------
def test_field_numbers_keep_the_separator_between_digit_groups():
    k = L.DocBuilder.sc_label_key
    assert k("Mak 121") != k("Mak-12-1") and k("Mak 105") != k("Mak-10-5")
    assert k("Mak 1-12") == k("Mak-1-12") and k("BTG−23−08") == k("BTG-23-08") and k("YuV-16S/ 25") == k("YuV-16S/25")


def test_alias_table_merges_the_methane_sample_with_its_cryolithological_sample():
    """BzPM 0489: 'Mak 126' (Table 4.6.4-1 p144) = 'Mak 12-2' (Appendix 4-4 p182) = 'Mak-12-2' of Appendix 4-5 (p187, 0.75 m asl)."""
    t1 = table("p144t1", 144, [["Unit", "Methane [µmol/kg ice]", "Sample number"], ["Ice Complex", "429", "Mak 126"], ["Ice Complex", "98", "Mak 127"]])
    m1 = mapping([1], [col(2, "Methane [µmol/kg ice]", "ch4_content", "µmol/kg")], id_col=3, material="MAT_CORE")
    t2 = table("p182t1", 182, [["27", "Mak 126", "24.08.", "Mak 12-2", "Mak 12"], ["28", "Mak 127", "24.08.", "Mak 12-3", "Mak 12"]])
    t3 = table("p187t1", 187, [["No.", "sample", "Height m asl", "ice grav."], ["160", "Mak-12-2", "0.75", "86.0"], ["161", "Mak-12-4", "1.0", "70.1"]])
    m3 = mapping([1], [col(4, "ice grav.", "ice_content_gravimetric", "%")], id_col=2,
                 depth={"value_col": 3, "unit": "m", "axis": "elevation_asl"}, material="MAT_SED")
    with rules(("lit:LIT-r6mak", "*", "r6_alias", [{"table": "p182t1", "label_col": 2, "alias_col": 4}], "Appendix 4-4")):
        d = R6("lit:LIT-r6mak", [(t1, m1, yes(2)), (t2, None, None), (t3, m3, yes(4))])
    assert "Mak-12-2" not in d.labels() and "Mak-12-4" in d.labels(), d.labels()
    s = d.sample("Mak 126")
    assert {p["axis"] for p in d.rows("position") if p["sample_id"] == s["sample_id"]} == {"elevation_asl"}
    vals = {m["variable_code"] for m in d.rows("measurement") if m["sample_id"] == s["sample_id"]}
    assert "ch4_content" in vals and any(v.startswith("ice_content") for v in vals), vals


def test_peat_lens_that_is_the_sample_is_organic():
    """BzPM 0489 p190 'Mak-Ovrag-2 peat lens' (literature_646); 'lake deposit, peat inclusion' stays mineral."""
    t = table("p190t1", 190, [["No.", "sample", "lithology", "ice grav."], ["166", "Mak-Ovrag-2", "peat lens", "1248"],
                              ["167", "Bkh-05-2", "lake deposit, peat inclusion", "40"]])
    m = mapping([1], [col(4, "ice grav.", "ice_content_gravimetric", "%")], id_col=2, material="MAT_SED")
    d = R6("lit:LIT-r6peat", [(t, m, yes(4))])
    assert d.sample("Mak-Ovrag-2")["material_type_code"] == "MAT_ORG"
    assert d.sample("Bkh-05-2")["material_type_code"] == "MAT_SED"


def test_section_titles_are_no_headings_of_a_continuation_page():
    """BzPM 0489 Appendix 4-5 p184-190: every page prints another section title ('Mak-19; 73.6078°N ...') under the same headings."""
    head = ["No.", "sample", "Height m asl", "ice abs."]
    a = {"table_id": "p183t1", "cells": [head, ["Mak-1; 73.6074 N"] * 4, ["1", "Mak-1-1", "4.1", "20"], ["2", "Mak-1-2", "4.5", "22"]]}
    b = {"table_id": "p190t1", "continues": "p183t1", "cells": [head, ["Mak-19; 73.6078°N, 117.1638°E"] * 4, ["136", "Mak-19-1", "14,4", "30"],
                                                               ["137", "Mak-19-2", "14,8", "42"]]}
    c = {"table_id": "p95t1", "continues": "p183t1", "cells": [["No.", "sample", "TOC", "TN"], ["5", "X-1", "2", "0.1"], ["6", "X-2", "3", "0.2"]]}
    assert not LL.continuation_has_own_headings(b, [a, b]) and LL.continuation_has_own_headings(c, [a, c])


# ---------------------------------------------------------------------------------------------------------------
# L2: GSC Paper 85-11 Table 2.5: table parts, zero point, repeated heading, single-letter labels, OCR digits
# ---------------------------------------------------------------------------------------------------------------
GSC51 = [["DEPTH", "", "", "DEPTH", "TYPE OF", "", "6 180"], ["SECTION", "", "SAMPLE", "(CM)", "MATERIAL", "", "( 0 /oo SMOW)"],
         ["HER 40-50", "4", "A", "40-50", "ice wedge", "", "-21.3"], ["", "", "B", "75", '"', "", "-20.8"], ["", "", "C", "75", '"', "", "-21.1"],
         ["", "", "D", "75", "n", "", "-22.4"], ["", "", "F Centre", "360", "If", "", "-22.s"],
         ["", "", "M", "700", "n", "", "-30.6"], ["", "", "N", "-120", "ice wedge", "", "-23.7"], ["", "", "O", "200", '"', "", "-18.5"],
         ["", "", "P", "260", "peat", "", "-19.6"],
         ["TYPE", "", "DEPTH", "TYPE", "OF", "", "6 180"], ["SECTION MATERIAL", "", "(CM)", "MATERIAL", "", "", "( 0 /oo SMOW)"],
         ["HER", "SA", "Zero", "point is at", "base of", "unfrozen", "ground"], ["", "", "(50 cm", "thick)", "", "", ""],
         ["stoney", "", "0-10", "stoney", "silty clay", "& ice", "-18.7"], ["", "", "10-20", "", '"', "", "-18.4"], ["", "", "20-30", "", '"', "", "-18.7"],
         ["", "", "30-40", "", '"', "", "-18.6"], ["", "", "40-50", "", '"', "", "-18.7"], ["", "", "50-60", "", '"', "", "-19.3"],
         ["", "", "2S0-260", "", '"', "", "-18.4"], ["", "", "120-130", "", '"', "", "-24.4"]]


def test_gsc_two_sections_zero_point_and_ocr_digits():
    t = table("p51t1", 51, GSC51, caption="Table 2.5 Isotope data for Herschel Island sites (cont'd)", label="Table 2.5")
    m = mapping([1, 2], [col(7, "6 180 ( 0 /oo SMOW)", "d18o_water", "permil_VSMOW")], id_col=3, feature_col=1, fill_down_cols=[1, 2],
                depth={"top_col": 4, "bottom_col": 4, "unit": "cm", "axis": "depth_below_surface"}, feature_kind="exposure")
    ovr = {"*": {"r6_ocr_digits": True},
           "p51t1": {"header_rows": [1, 2], "id_col": 3, "feature_col": None, "fill_down_cols": [], "r6_feature": "HER 4",
                     "depth": {"top_col": None, "bottom_col": None, "value_col": 4, "unit": "cm", "axis": "depth_below_surface"},
                     "r6_parts": [{"id": "p51t1b", "rows": "12-23"}]},
           "p51t1b": {"table_type": "sample_data", "header_rows": [12, 13], "id_col": None, "feature_col": None, "fill_down_cols": [],
                      "feature_kind": "exposure", "material": None, "lat_col": None, "lon_col": None, "r6_feature": "HER 5A",
                      "depth": {"top_col": None, "bottom_col": None, "value_col": 3, "unit": "cm", "axis": "depth_below_surface"},
                      "columns": [{"col": 7, "header": "6 180 ( 0 /oo SMOW)", "variable": "d18o_water", "unit": "( 0 /oo SMOW)"}],
                      "verify": {"7": {"verdict": "yes", "why": "test"}, "depth": {"verdict": "yes", "why": "test"}}}}
    d = R6("gsc:r6test", [(t, m, yes(7))], overrides=ovr)
    labs = d.labels()
    assert {"A", "F Centre", "M", "N"} <= set(labs) and "DEPTH" not in labs, labs
    assert {f["label_as_given"] for f in d.rows("sampling_feature")} == {"HER 4", "HER 5A"}
    assert d.meas("F Centre")["d18o_water"]["value_num"] == -22.5 and "OCR text" in d.meas("F Centre")["d18o_water"]["qc_note"]
    n = d.positions("N")[0]
    assert n["value"] == 120.0 and "~" in (n["note"] or "")
    p = d.positions("HER 5A 120-130 cm")[0]
    assert (p["top"], p["bottom"], p["basis"]) == (170.0, 180.0, "derived")                 # 50 cm below the zero point
    p = d.positions("HER 5A 250-260 cm")[0]
    assert (p["top"], p["bottom"]) == (300.0, 310.0), p                                     # '2S0-260' was read as 0-260


def test_ocr_digits_only_numbers():
    assert L.ocr_digits("-22.s")[0] == "-22.5" and L.ocr_digits("lS0-160")[0] == "150-160" and L.ocr_digits("-30.l")[0] == "-30.1"
    assert L.ocr_digits("silt")[1] is None and L.ocr_digits("1.5")[1] is None and L.ocr_digits("Sand 12")[1] is None


# ---------------------------------------------------------------------------------------------------------------
# L3 / L4: positions stated outside the table, a feature column of places, the row rule beside scope rules
# ---------------------------------------------------------------------------------------------------------------
def test_fixed_position_and_distance_column():
    """Vasil'chuk 2018 Akkani p9: the horizontal block gives the along-ice distance; all its samples are 0.4 m below the top of the ice body."""
    t = table("p9t1", 9, [["Sample", "Distance, m", "d18O, ‰"], ["16-M-69", "0", "-17.69"], ["16-M-70", "2,3", "-17.68"], ["16-M-71", "4,0", "-17.48"]])
    m = mapping([1], [col(3, "d18O, ‰", "d18o_water", "‰")], id_col=1, material="MAT_ICE")
    ovr = {"p9t1": {"positions": [{"value_col": 2, "unit": "m", "axis": "distance_along_transect"}],
                    "r6_fixed_position": [{"rx": "", "axis": "depth_below_surface", "value": 0.4, "unit": "m",
                                           "reference": "the top of the ice body", "why": "test"}]}}
    d = R6("lit:LIT-r6akk", [(t, m, yes(3))], overrides=ovr)
    ps = {p["axis"]: p for p in d.positions("16-M-70")}
    assert ps["distance_along_transect"]["value"] == 2.3 and ps["depth_below_surface"]["value"] == 0.4
    assert "top of the ice body" in ps["depth_below_surface"]["reference"]


def test_row_material_rule_beside_scope_rules():
    """BzPM 0550 Appendix 5-3 (literature_542/626): the loop over sc_row_scope reused the name 'rule' and the row's material rule was lost."""
    t = table("p238t1", 238, [["Nr", "Sample", "type", "location", "pH"], ["32", "LD05-MI-10", "MI", "Arga Bylyr Areyta", "7,83"],
                              ["35", "LD05-SW-7", "SW", "Samoylov", "7,6"]])
    m = mapping([1], [col(5, "pH", "ph_water", "pH")], id_col=2, feature_col=4, material=None)
    ovr = {"p238t1": {"rows": {"2-2": {"material": "MAT_ICE"}}, "r6_no_wrap": True,
                      "sc_row_scope": [{"rx": "(?:^|\\|\\s*)(?:RW|SW)(?:\\s*\\||$)", "scope": "water: surface water"}]}}
    d = R6("lit:LIT-r6aba", [(t, m, yes(5))], overrides=ovr)
    assert d.sample("LD05-MI-10")["material_type_code"] == "MAT_ICE"
    assert "[scope:out:water" in (d.sample("LD05-SW-7")["note"] or "")


def test_positions_added_to_a_matched_sample_without_any():
    """BzPM 0550 Kha-1-5 'height [m]' 1.5 (literature_522): the row matched a dataset sample that has no position: the paper's height is added."""
    t = table("p168t1", 168, [["No", "sample", "height [m]", "ice grav."], ["165", "Kha-1-5", "1.5", "32.4"], ["166", "Kha-1-6", "1.6", "30.0"]])
    m = mapping([1], [col(4, "ice grav.", "ice_content_gravimetric", "%")], id_col=2,
                depth={"value_col": 3, "unit": "m", "axis": "height_above_base"}, material="MAT_SED")
    d = R6("lit:LIT-r6kha", [(t, m, yes(4))])

    class Cache:
        by_src = {"src:pangaea:1": {"smp:K15": {"occ": "occ:K15", "label": "Kha-1-5", "feat": "Kha-1", "depth": None,
                                                "values": {"ice_content_gravimetric": [32.4], "ice_content_unspecified": [32.4]}}}}
    linked = L.LinkedIndex(Cache(), {"src:pangaea:1"})
    db = d.db
    db.__dict__.pop("_sc_samples", None)
    b, n = db.build_table(t, db.accepted["p168t1"], linked)
    ps = [p for p in b.d.get("position", []) if p["sample_id"] == "smp:K15"]
    assert len(ps) == 1 and ps[0]["value"] == 1.5 and ps[0]["axis"] == "height_above_base", ps


# ---------------------------------------------------------------------------------------------------------------
# L6: Pumple 2016: a bracketed label range with decimals; a depth cut in a narrow cell
# ---------------------------------------------------------------------------------------------------------------
def test_pumple_label_rule_reads_decimal_bracket_and_cut_depth_contradicts():
    ov = L.MAPPING_OVERRIDES["lit:LIT-a3c17d4fba|*"]["label_depth"]["rules"][0]["rx"]
    import re
    g = re.search(ov, "BH20-359 (345.5-359)").groupdict()
    assert (g["top"], g["bottom"], g["run_bottom"]) == ("345.5", "359", "359")
    lab = {"top": None, "bottom": 545.0, "value": None, "basis": "inferred"}
    dc = X.DocBuilderR6.depth_contradicts
    assert dc({"top": None, "bottom": None, "value": 54.0}, lab, "cm", "cm")        # '545' cut to '54'
    assert dc({"top": None, "bottom": None, "value": 587.0}, dict(lab, bottom=583.0), "cm", "cm")     # below the run's bottom
    assert not dc({"top": None, "bottom": None, "value": 534.0}, lab, "cm", "cm")   # a subsample inside the run


# ---------------------------------------------------------------------------------------------------------------
# L7: Semenov 2020 ice forms; L8: Mahony 2015 dated fraction, bold dated rows, cal yrs BP
# ---------------------------------------------------------------------------------------------------------------
def test_asterisk_footnote_form_only_for_starred_rows():
    t = table("p8t1", 8, [["Sample #", "CH4, ng/g"], ["27", "5.77"], ["8 *", "7890.47"]],
              caption="Table 3. CH 4 concentrations", notes="* tabular ground ice samples are marked with an asterisk.")
    m = mapping([1], [col(2, "CH4, ng/g", "ch4_content", "ng/g")], id_col=1, material="MAT_ICE")
    d = R6("lit:LIT-r6sem", [(t, m, yes(2))])
    assert d.sample("8 *")["ice_form_code"] == "FORM_TABULAR" and d.sample("27")["ice_form_code"] is None
    with rules(("lit:LIT-r6sem2", "*", "r6_form", [{"rx": "^\\s*\\d+\\s*$", "form": "FORM_WEDGE"}], "unmarked = ice wedge")):
        d = R6("lit:LIT-r6sem2", [(t, m, yes(2))])
    assert d.sample("27")["ice_form_code"] == "FORM_WEDGE" and d.sample("8 *")["ice_form_code"] == "FORM_TABULAR"


def test_dated_fraction_is_not_the_material_of_the_sample():
    """Mahony 2015 Appendix A (literature_528): 'peat' is the dated fraction of the hand sample DF12-40 (%C 2.19): MAT_SED by authors' decision I."""
    ta = table("p193t1", 193, [["Site", "Sample", "14C date", "Lab ID", "Material"], ["Brimstone", "DF12-40", "3,595", "UCIAMS-114916", "peat"],
                               ["Brimstone", "DF12-35", "6,020", "UCIAMS-114915", "wood"], ["Brimstone", "DF12-30", "7,100", "UCIAMS-114914", "peat"]])
    ma = mapping([1], [col(3, "14C date", "radiocarbon_age", "14C yr BP"), col(4, "Lab ID", "lab_code"), col(5, "Material", "dated_material")],
                 id_col=2, feature_col=1, material=None)
    tc = table("p197t1", 197, [["Site", "Sample", "%C"], ["Brimstone", "DF12-40", "2.19"], ["Brimstone", "DF12-35", "1.80"], ["Brimstone", "DF12-30", "30.1"]])
    mc = mapping([1], [col(3, "%C", "total_carbon", "%")], id_col=2, feature_col=1, material=None)
    td = table("p203t1", 203, [["Site", "Sample", "Material", "δ18O (‰)"], ["Brimstone", "DF12-40", "hand sample", "-20.1"],
                               ["Brimstone", "DF12-35", "hand sample", "-21.0"], ["Brimstone", "DF12-30", "hand sample", "-22.0"]])
    md = mapping([1], [col(4, "δ18O (‰)", "d18o_water", "‰")], id_col=2, feature_col=1, material=None)
    d = R6("lit:LIT-r6mah", [(ta, ma, yes(3, 4, 5)), (tc, mc, yes(3)), (td, md, yes(4))])
    s = d.sample("DF12-40")
    assert s["material_type_code"] == "MAT_SED" and "PI decision I" in s["note"], s
    assert d.sample("DF12-30")["material_type_code"] == "MAT_CORE"          # carbon >= 12 %: the hand sample stays a frozen bulk sample


def test_units_cal_yrs_bp_and_mass_fractions():
    assert L.unit_norm_of("cal yrs BP")[0] == "cal_yr_BP" and L.unit_norm_of("Cal yr BP")[0] == "cal_yr_BP"
    assert L.CONV[("mg_per_g", "percent")] == 0.1


# ---------------------------------------------------------------------------------------------------------------
# L9 / L10: 14C ages without a unit; footnotes that mark composites or reworked material
# ---------------------------------------------------------------------------------------------------------------
def test_radiocarbon_age_without_unit_and_footnotes():
    t = table("p45t1", 45, [["Sample", "Radiocarbon Age", "Dry bulk density"], ["R14", "32540±270", "1.09b"], ["R15", "48940 ± 580c", "1.20"],
                            ["R16", "30100±250", "1.31"]],
              notes="a composite sample of Oe and Oa material b composite sample of AhE, AhBs, and Bw material. cinterpreted as relocated material by X.")
    m = mapping([1], [col(2, "Radiocarbon Age", "radiocarbon_age"), col(3, "Dry bulk density", "dry_bulk_density", "g/cm3")], id_col=1,
                material="MAT_SED")
    d = R6("lit:LIT-r6c14", [(t, m, yes(2, 3))])
    a = d.meas("R14")["radiocarbon_age"]
    assert a["unit_norm"] == "yr_BP" and a["value_norm"] == 32540.0
    bd = d.meas("R14")["dry_bulk_density"]
    assert bd["qc_flag"] == "questionable" and "[footnote_composite]" in bd["qc_note"], bd["qc_note"]
    c = d.meas("R15")["radiocarbon_age"]
    assert c["qc_flag"] == "questionable" and "[footnote_reworked]" in c["qc_note"], c["qc_note"]


# ---------------------------------------------------------------------------------------------------------------
# L12: a coordinate-review entry of one borehole is not given to the rows of another
# ---------------------------------------------------------------------------------------------------------------
def test_review_entry_of_another_borehole_not_carried():
    t = table("p354t1", 354, [["BOREHOLE", "TOP", "BOTTOM", "% ICE"], ["78-A-51", "0.3", "0.6", "15"], ["78-A-51", "1.5", "1.7", "50"],
                              ["78-A-40", "0.8", "1.1", "5"]])
    m = mapping([1], [col(4, "% ICE", "visible_ice_content", "%")], feature_col=1, fill_down_cols=[1],
                depth={"top_col": 2, "bottom_col": 3, "unit": "m", "axis": "depth_below_surface"}, material="MAT_CORE")
    entry = {"review_line": 224, "basis": "document_table", "proposed_lat": "61.506667", "proposed_lon": "-139.325556", "proposed_unc_m": "20",
             "site_label_as_given": "78-A-51", "site_name_as_stored": "x", "split_needed": "yes", "evidence": "", "note": "", "page": "81",
             "current_lat": "60.79", "current_lon": "-135.94", "current_unc_m": "17"}
    d = R6("lit:LIT-r6dug", [(t, m, yes(4))])
    d.db.ctx.site_review = {("src:test", "", 354, 1, 2): entry}
    got = d.db.review_rows(t)
    assert got[1] is entry and got[2] is entry and got[3] is None, got


# ---------------------------------------------------------------------------------------------------------------
# L14 / L15 and the files: the rules and overrides of the round
# ---------------------------------------------------------------------------------------------------------------
def test_round6_rules_and_overrides():
    r = [(d, t, f) for d, t, f, v, w in L.SC_RULES if "R6 2026-10-29" in w]
    assert ("10.2312/bzpm_0725_2018", "p217t*", "scope") in r and ("10.2312/bzpm_0653_2012", "p14[4-9]t*", "column_vars") in r
    assert any(f == "sc_link" and d == "lit:lit-818e1a9525" for d, t, f in r)
    for k in ("gsc:p85-11|p51t1b", "gsc:p85-11|p52t1b", "bzpm:0550|p238t1", "lit:LIT-2b847405ac|p6t1", "lit:LIT-375a20b10d|p7t2"):
        assert k in L.MAPPING_OVERRIDES, k
    assert X.DocBuilderR6.R6_FIELDS <= L.OVERRIDE_EXTRA
    fields = {f for _, _, f, _, _ in L.SC_RULES}
    assert fields <= L.SC_FIELDS | {"scope", "label_scope", "column_vars", "derived_cols"}, fields
    j = json.loads((ROOT / "hpc" / "extract_mapping_overrides.json").read_text(encoding="utf-8"))
    assert j["lit:LIT-818e1a9525|p77t1"]["columns"][-4]["variable"] == "clay_fraction"
    assert all(e["variable"] != "ice_content_gravimetric" for e in j["lit:LIT-818e1a9525|p75t1"]["columns"])


def test_extract_basis_note_on_the_extract_columns_only():
    """Heslop 2017 Table 2 (decision R06): DOC, NH4-N, PO4-P of a 1:10 soil-water extract get the basis note; the soil's own BD does not."""
    t = table("p5t1", 5, [["Site", "Depth (cm)", "Dry bulk density (g cm−3)", "DOC (mg L−1)"], ["Ridge", "15", "0.78", "27.85"],
                          ["Rodinka", "40", "0.67", "7.28"], ["Yar", "70", "0.22", "22.11"]])
    m = mapping([1], [col(3, "Dry bulk density (g cm−3)", "dry_bulk_density", "g cm−3"), col(4, "DOC (mg L−1)", "doc_concentration", "mg L−1")],
                id_col=1, depth={"value_col": 2, "unit": "cm", "axis": "depth_below_surface"}, material="MAT_SED")
    with rules(("lit:LIT-r6hes", "p5t1", "r6_basis_note", {"head": "(?i)\\bDOC\\b|NH4|PO4", "note": "1:10 soil-water extract"}, "R06")):
        d = R6("lit:LIT-r6hes", [(t, m, yes(3, 4))])
    mm = d.meas("Ridge")
    assert "[extract_basis]" in mm["doc_concentration"]["qc_note"] and "[extract_basis]" not in (mm["dry_bulk_density"]["qc_note"] or "")


# ---------------------------------------------------------------------------------------------------------------
# follow-up of the rebuild of 2026-10-29 10:56: answers of a --retry-truncated map run; continuation pages
# ---------------------------------------------------------------------------------------------------------------
def test_retry_answer_does_not_replace_a_verified_one():
    """Vonk 2017 p4t1 (lost 342 values): the retry of 08:05 appended an answer that failed the code checks (no verdicts) after the verified
    truncated one; the last record of a key used to win."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "mappings"
        p.mkdir()
        good = {"key": "k1", "mapping": {"table_type": "sample_data"}, "verify": {"8": {"verdict": "yes"}}, "truncated": True}
        bad = {"key": "k1", "mapping": {"table_type": "sample_data"}, "verify": None, "truncated": False}
        full = {"key": "k2", "mapping": {"table_type": "sample_data"}, "verify": {"3": {"verdict": "yes"}}, "truncated": True}
        full2 = {"key": "k2", "mapping": {"table_type": "sample_data", "x": 1}, "verify": {"3": {"verdict": "yes"}}, "truncated": False}
        (p / "doc.jsonl").write_text("\n".join(json.dumps(r) for r in (good, bad, full, full2)) + "\n", encoding="utf-8")
        recs = X.read_mappings(Path(d), "doc")
    assert recs["k1"]["verify"] and recs["k2"]["mapping"].get("x") == 1        # a complete verified retry still wins (Grinter)


def test_continuation_with_more_heading_lines_or_no_heading_is_the_same_table():
    """Tondu 2012 p180 (the first part kept only its last heading line) and Stotler 2008 p201 (no heading, rows '1130-176 | Not Sealed |
    22-May-2003 | - | NA | 25.9') continue their first part; Frappier Table A4 (other size classes) does not."""
    p179 = {"table_id": "p179t2", "cells": [["depth (cm)", "", "content (%)", "(%)"], ["0.25", "2008.53", "62.56", "18.46"], ["0.75", "2005.24", "56.93", "16.61"]]}
    p180 = {"table_id": "p180t1", "continues": "p179t2", "cells": [["Mid-point", "", "Moisture", "Organic matter"], ["", "CRS Date", "", ""],
                                                                   ["depth (cm)", "", "content (%)", "(%)"], ["23.75", "1808.42", "54.04", "19.50"]]}
    assert not LL.continuation_has_own_headings(p180, [p179, p180])
    p200 = {"table_id": "p200t1", "cells": [["Borehole", "Sealed", "Sampled", "Pressure", "Temperature", "Salinity"], ["890-188", "05-Dec-2002", "28-Oct-2000", "-", "7.5", "3.6"]]}
    p201 = {"table_id": "p201t1", "continues": "p200t1", "cells": [["1130-176", "Not Sealed", "22-May-2003", "-", "NA", "25.9"],
                                                                   ["", "", "28-Nov-2004", "-", "10.4", "15.7"]]}
    assert not LL.continuation_has_own_headings(p201, [p200, p201])
    a = {"table_id": "p94t1", "cells": [["Sample ID", "Unit", "2000 µm", "1670 µm"], ["RS1_16_5", "TL", "0.00", "0.00"]]}
    b = {"table_id": "p95t1", "continues": "p94t1", "cells": [["Sample ID", "Unit", "418.6 µm", "352.0 µm"], ["RS1_16_5", "TL", "0.00", "0.43"]]}
    assert LL.continuation_has_own_headings(b, [a, b])
