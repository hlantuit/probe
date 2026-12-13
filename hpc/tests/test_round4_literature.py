"""Offline tests of the round-4 repairs of the literature table loader (DocBuilderR4 in hpc/extract_tables.py, extract_mapping_overrides.json) for the
faults of audit round 4. Every fixture is a
few rows of the round-4 packet's table (the cells as stored); the model's mapping is re-created as the stored mapping record has it. Each table goes
through collect_mappings and build_table of the round-4 builder; where the fault is the base loader's, the base DocBuilder is run too and shown
to have it. No database, no network.

    python -B hpc/tests/test_round4_literature.py          (PASS / FAIL per check, exit code 1 on any failure)
The quotes of the round-4 overrides are checked against the stored page texts when $DATA/extract_tables is there (Albedo), else skipped."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hpc"))
sys.path.insert(0, str(ROOT / "schema"))
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables as X                 # noqa: E402
import extract_tables_llm as LL            # noqa: E402
import extract_tables_load as L            # noqa: E402

VOCAB = LL.load_vocab()
GAZ_POINT = {"lat": 69.0, "lon": -139.0, "lat_s": "69.0", "lon_s": "-139.0", "name": "test place", "accuracy": "place_name_only", "unc": 5000.0,
             "basis": "class_default_convention"}


# ---------------------------------------------------------------------------------------------------------------
# harness (as test_literature_round2.py, with the builder class as a parameter)
# ---------------------------------------------------------------------------------------------------------------
def table(tid, page, cells, caption="", notes="", preamble=None, merged=False, label="", continues=None):
    nr, nc = len(cells), max(len(r) for r in cells)
    cells = [list(r) + [""] * (nc - len(r)) for r in cells]
    return {"table_id": tid, "page": page, "index": int(tid.split("t")[-1]), "cells": cells, "caption": caption, "notes": notes, "label": label,
            "preamble": preamble or [], "merged": merged, "kind": "pdf", "continues": continues,
            "stats": {"n_rows": nr, "n_cols": nc, "n_nonempty": sum(1 for r in cells for c in r if c)}}


def col(c, header, variable, unit=None, **kw):
    return dict({"col": c, "header": header, "variable": variable, "unit": unit}, **kw)


def mapping(header_rows, columns, id_col=None, feature_col=None, depth=None, material=None, feature_kind="core", ttype="sample_data", **kw):
    return dict({"table_type": ttype, "reason": "test", "header_rows": header_rows, "id_col": id_col, "feature_col": feature_col, "fill_down_cols": [],
                 "depth": depth or {}, "columns": columns, "material": material, "feature_kind": feature_kind, "site": {}}, **kw)


class Doc:
    """One document through collect_mappings and build_table. tables: [(table, mapping, verify or None)]."""

    def __init__(self, doc_id, tables, pages=None, builder=None, review=None, gazetteer=True):
        self.ctx = L.Ctx()
        if gazetteer:
            self.ctx.gazetteer[(doc_id, "")] = GAZ_POINT
        if review:
            self.ctx.site_review = review
        tj = {"tables": [t for t, m, v in tables], "route": "pdf", "md5": None}
        recs = {LL.mapping_key(doc_id, t): {"mapping": m, "verify": v} for t, m, v in tables}
        meta = {"doc_id": doc_id, "doi": "", "language": "en", "authors": "Test, A.", "year": "2020", "title": "test"}
        self.db = (builder or X.DocBuilderR4)(self.ctx, meta, tj, pages or [""] * 400, recs)
        self.db.collect_mappings(VOCAB)
        self.db.src = "src:test"
        self.bundles = []
        for t, m, v in tables:
            clean = self.db.accepted.get(t["table_id"])
            if not clean:
                continue
            for tt, cl in self.db.table_parts(t, clean):
                b, n = self.db.build_table(tt, cl, None)
                if b is not None:
                    self.bundles.append(b)

    def rows(self, kind):
        return [x for b in self.bundles for x in b.d.get(kind, [])]

    def sample(self, label):
        hit = [s for s in self.rows("sample") if s["label"] == label]
        assert len(hit) == 1, f"{len(hit)} samples labelled {label!r}: {[s['label'] for s in self.rows('sample')]}"
        return hit[0]

    def positions(self, label):
        sid = self.sample(label)["sample_id"]
        return [p for p in self.rows("position") if p["sample_id"] == sid]

    def meas(self, label):
        sid = self.sample(label)["sample_id"]
        return {m["variable_code"]: m for m in self.rows("measurement") if m["sample_id"] == sid}

    def meas_list(self, label):
        sid = self.sample(label)["sample_id"]
        return [m for m in self.rows("measurement") if m["sample_id"] == sid]

    def feature(self, label):
        sf = {f["sf_id"]: f["label_as_given"] for f in self.rows("sampling_feature")}
        return sf[self.sample(label)["sf_id"]]


def pages_with(quotes):
    pages = [""] * 400
    for pg, q in quotes:
        pages[pg - 1] += " " + q
    return pages


# ---------------------------------------------------------------------------------------------------------------
# C1 depths
# ---------------------------------------------------------------------------------------------------------------
def test_c1_sample_intervals_are_not_water_depths():
    """Subedi 2017 Appendix E (literature_502/511/524/612/628): samples at distinct places with depth intervals in metres deeper than 5 m. The
    base loader takes such depths for water depths and drops them; an interval is never a water depth."""
    t = table("p178t1", 178, [["Sample ID", "Latitude", "Longitude", "Depth (m)", "Sand (%)"],
                              ["2012-01", "64.70175 N", "110.44756 W", "0.97–1.25", "70"],
                              ["1004-10", "64.62544 N", "110.73542 W", "3.96–4.08", "74"],
                              ["2005-07", "64.59986 N", "110.23554 W", "5.60–5.80", "77"]])
    m = mapping([1], [col(5, "Sand (%)", "sand_fraction", "%")], id_col=1, depth={"value_col": 4, "unit": "m"}, lat_col=2, lon_col=3)
    base = Doc("lit:LIT-r4c1a", [(t, m, None)], builder=L.DocBuilder)
    assert not base.rows("position"), base.rows("position")                      # the fault
    d = Doc("lit:LIT-r4c1a", [(t, m, None)])
    p = d.positions("2005-07")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["unit"]) == (5.6, 5.8, "m"), p
    assert len(d.rows("position")) == 3


def test_c1_open_end_and_about_depths():
    """Liebmann 2024 Table 1 (literature_537): '73–100+' and '45+' depths; Vasil'chuk 1997 Table 2 'about 51'; Murton 2021 '∼49.5'."""
    t = table("p6t1", 6, [["Horizon", "Depth [cm]", "pH [H2O]"],
                          ["Cr@", "73–100+", "6.10"], ["Cf@", "45+", "6.13"], ["Bw", "14–44", "5.97"], ["Ab", "about 51", "6.0"], ["Ac", "∼49.5", "6.2"]])
    m = mapping([1], [col(3, "pH [H2O]", "ph_sediment", "pH")], id_col=1, depth={"value_col": 2, "unit": "cm"})
    d = Doc("lit:LIT-r4c1b", [(t, m, None)])
    p = d.positions("Cr@")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"]) == (73.0, 100.0) and "continues below 100" in p[0]["note"], p
    p = d.positions("Cf@")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["value"]) == (45.0, None, None) and "bottom is not printed" in p[0]["note"], p
    p = d.positions("Ab")
    assert len(p) == 1 and p[0]["value"] == 51.0 and "approximate" in p[0]["note"], p
    assert d.positions("Ac")[0]["value"] == 49.5
    assert not L.DocBuilder.read_position(d.db, {"top_col": None, "bottom_col": None, "value_col": 2, "part": None, "tail": False},
                                          ["Cr@", "73–100+", "6.10"], False)          # the base loader reads none of them


def test_c1_glued_altitude_unit():
    """Vasil'chuk 2019 Table 1 (literature_563): heading 'Altitude, ma.s.l.' (unit glued to 'a.s.l.'); the verifier refused the model's depth."""
    t = table("p2t1", 2, [["", "Altitude,", "", ""], ["Sample ID", "ma.s.l.", "14C age, yrs", "Lab ID"],
                          ["YuV-16S/ 76", "+5.0", "23300 ± 640", "Le-11406"], ["YuV-16S/ 77", "+3.0", "24100 ± 300", "Le-11407"]])
    m = mapping([1, 2], [col(3, "14C age, yrs", "radiocarbon_age", "yr_BP")], id_col=1,
                depth={"value_col": 2, "unit": "m", "axis": "elevation_asl"})
    v = {"3": {"verdict": "yes"}, "depth": {"verdict": "no", "why": "It is an altitude above sea level, not sample depth."}}
    assert not Doc("lit:LIT-r4c1c", [(t, m, v)], builder=L.DocBuilder).rows("position")
    p = Doc("lit:LIT-r4c1c", [(t, m, v)]).positions("YuV-16S/ 77")
    assert len(p) == 1 and (p[0]["axis"], p[0]["value"], p[0]["unit"]) == ("elevation_asl", 3.0, "m"), p


def test_c1_title_only_grid_continues_the_table():
    """Murton 2021 Table 5 p11 (literature_556): a grid whose only heading row is a section title ('Woody debris above lower sand') got its own
    mapping (F14C as lab code, 14C age as OSL age, no depth); it continues the table of the page before."""
    head = [["Sample ID", "Depth (m)", "Lab ID", "F14C", "14C age (14C yr BP)"]]
    t1 = table("p10t1", 10, head + [["19.6/A/4/1.15", "1.15", "Poz-78149", "n/r", "295 ± 30"], ["22.6/C/2/8.5", "8.5", "Poz-79756", "n/r", "12,660 ± 50"]],
               label="Table 5")
    t2 = table("p11t2", 11, [["Woody debris above lower sand", "Woody debris above lower sand", "", "", ""],
                             ["21.6/B/3/2", "18.5", "Poz-66024", "n/r", ">49,000"], ["Р-8-13", "46-47", "MAG-2047", "n/r", "49,320 ± 3150"]])
    m1 = mapping([1], [col(5, "14C age (14C yr BP)", "radiocarbon_age", "yr_BP")], id_col=1, depth={"value_col": 2, "unit": "m"})
    m2 = mapping([1], [col(4, "", "lab_code"), col(5, "", "osl_age")], id_col=1, feature_col=8)
    base = Doc("lit:LIT-r4c1d", [(t1, m1, None), (t2, m2, None)], builder=L.DocBuilder)
    assert "osl_age" in {m["variable_code"] for m in base.rows("measurement")}       # the fault
    d = Doc("lit:LIT-r4c1d", [(t1, m1, None), (t2, m2, None)])
    me = d.meas("21.6/B/3/2")
    assert set(me) == {"radiocarbon_age"} and me["radiocarbon_age"]["censoring"] == "gt", me
    assert d.positions("21.6/B/3/2")[0]["value"] == 18.5
    assert d.feature("21.6/B/3/2") == "Woody debris above lower sand"
    assert d.db.printed_label(t2) == "Table 5"


# ---------------------------------------------------------------------------------------------------------------
# C2 F14C printed as pMC; C3 garbled per-mil units
# ---------------------------------------------------------------------------------------------------------------
def test_c2_pmc_under_f14c_and_mixed_age_column():
    """Halaś 2025 Table 1 (literature_565/595/624/641): '108.5±0.39' under '14C age or F14C*' is pMC (F14C 1.085); '105±30' in the same column is
    a 14C age; the dated Sphagnum stems make it f14c, not f14c_toc."""
    t = table("p5t1", 5, [["Core", "Depth", "Lab", "14C age", "Material"], ["", "(cm)", "Number", "or F14C*", "dated"],
                          ["Kh-K1", "14–15", "Poz-150728", "108.5±0.39", "Sphagnum steams"], ["Kh-K2", "10–11", "Poz-150665", "105±30", "Sphagnum steams"]])
    m = mapping([1, 2], [col(4, "14C age or F14C*", "f14c_toc", "F14C")], feature_col=1, depth={"value_col": 2, "unit": "cm"}, material="MAT_ORG")
    d = Doc("lit:LIT-r4c2", [(t, m, None)])
    me = d.meas("Kh-K1 14-15 cm")
    f = me["f14c"]
    assert f["value_num"] == 108.5 and f["value_norm"] == 1.085 and f["unit_norm"] == "dimensionless" and f["normalisation"].startswith("x0.01"), f
    assert f["qc_flag"] == "questionable" and "[pmc_scale]" in f["qc_note"] and "[range]" not in f["qc_note"], f["qc_note"]
    a = d.meas("Kh-K2 10-11 cm")["radiocarbon_age"]
    assert a["value_num"] == 105.0 and a["unit_norm"] == "yr_BP" and a["unit_as_given"] is None, a


def test_c3_garbled_permil_units():
    """GSC Paper 85-11 Table 2.4 '!..oo SMOW' (literature_539/544/622) and Semenov 2020 Table 3 '%(cid:24)' are per-mil signs."""
    t = table("p36t1", 36, [["SAMPLE", "DEPTH (CM)", "180 (0 !..oo SMOW)"], ["1", "170-180", "-25.0"], ["2", "185-195", "-28.3"]])
    m = mapping([1], [col(3, "180 (0 !..oo SMOW)", "d18o_water")], id_col=1, depth={"value_col": 2, "unit": "cm"})
    me = Doc("gsc:r4c3", [(t, m, None)]).meas("2")["d18o_water"]
    assert (me["unit_as_given"], me["unit_norm"], me["value_norm"]) == ("!..oo SMOW", "permil_VSMOW", -28.3), me
    t = table("p8t1", 8, [["Sample #", "δD1, %(cid:24)"], ["30", "−378"], ["6 *", "−369"]])
    m = mapping([1], [col(2, "δD1, %(cid:24)", "d2h_ch4")], id_col=1, material="MAT_ICE")
    me = Doc("lit:LIT-r4c3", [(t, m, None)]).meas("30")["d2h_ch4"]
    assert (me["unit_norm"], me["value_norm"]) == ("permil_VSMOW", -378.0), me


# ---------------------------------------------------------------------------------------------------------------
# C4 spanning-header units, C5 cell marks, C6 Cyrillic look-alikes
# ---------------------------------------------------------------------------------------------------------------
def test_c4_spanning_unit_above_the_headings():
    """Frappier 2017 Table A2 (literature_530/603): 'Concentration (ppm)' in row 1 over Cl, SO4, NO3 headed in row 2; the verifier's 'no' for NO3
    was only about the missing unit."""
    t = table("p91t1", 91, [["", "", "", "Concentration (ppm)", ""], ["Sample ID", "Sample Unit", "Cl−", "SO4−", "NO3−"],
                            ["RS2-16-MI-5", "Unit 1", "1.45", "42.22", "0.04"], ["RS2-16-MI-31", "Unit 2", "0.56", "452.54", "0.03"]])
    m = mapping([2], [col(3, "Cl−", "cl", "ppm"), col(4, "SO4−", "so4", "ppm"), col(5, "NO3−", "no3", "ppm")], id_col=1, feature_col=2, material="MAT_ICE")
    v = {"3": {"verdict": "yes"}, "4": {"verdict": "yes"}, "5": {"verdict": "no", "why": "unit missing, cannot confirm NO3- concentration"}}
    base = Doc("lit:LIT-r4c4", [(t, m, v)], builder=L.DocBuilder).meas("RS2-16-MI-5")
    assert base["cl"]["unit_as_given"] is None and "no3" not in base                  # the fault
    me = Doc("lit:LIT-r4c4", [(t, m, v)]).meas("RS2-16-MI-5")
    assert me["cl"]["unit_as_given"] == "ppm" and me["so4"]["unit_as_given"] == "ppm", me
    # (source-complete review, 2026-10-27) a verifier 'close' is noted, it no longer makes the value questionable on its own
    assert me["no3"]["unit_as_given"] == "ppm" and me["no3"]["qc_flag"] == "unchecked" and "only for the unit" in me["no3"]["qc_note"], me["no3"]


def test_c5_cell_marks_grey_and_italic():
    """Frappier 2017 grey = below LOD (literature_603), Schirrmeister 2026 italics = below the reliability (literature_644): override cell_marks."""
    doc = "lit:LIT-r4c5"
    L.MAPPING_OVERRIDES[f"{doc}|p91t1"] = {"cell_marks": [
        {"mark": "grey", "meaning": "below_lod", "quote": "Grayed values are below LOD", "page": 92, "cells": [["RS2-16-MI-31", 3]]},
        {"mark": "italic", "meaning": "below_reliability", "quote": "Grayed values are below LOD", "page": 92, "cells": [["RS2-16-MI-5", "*"]]}]}
    try:
        t = table("p91t1", 91, [["Sample ID", "NO3 (mg/L)", "Cl (mg/L)"], ["RS2-16-MI-5", "0.04", "1.45"], ["RS2-16-MI-31", "0.80", "0.03"]])
        m = mapping([1], [col(2, "NO3 (mg/L)", "no3", "mg/L"), col(3, "Cl (mg/L)", "cl", "mg/L")], id_col=1, material="MAT_ICE")
        d = Doc(doc, [(t, m, None)], pages=pages_with([(92, "Note: Grayed values are below LOD")]))
        g = d.meas("RS2-16-MI-31")
        assert g["cl"]["censoring"] == "not_detected" and g["cl"]["value_num"] == 0.03 and "[source_mark]" in g["cl"]["qc_note"], g["cl"]
        assert g["no3"]["censoring"] == "none" and g["no3"]["qc_flag"] == "unchecked"
        i = d.meas("RS2-16-MI-5")
        assert all(x["qc_flag"] == "questionable" and x["censoring"] == "none" for x in i.values()), i
        d = Doc(doc, [(t, m, None)])                                                  # the legend is not in the document: not applied
        assert d.meas("RS2-16-MI-31")["cl"]["censoring"] == "none" and any("cell_marks quote" in e for e in d.ctx.internal_errors)
    finally:
        del L.MAPPING_OVERRIDES[f"{doc}|p91t1"]


def test_c6_cyrillic_lookalike_heading():
    """Vasil'chuk 2020 Table 1 (literature_541/647): 'δ18О, ‰' with a Cyrillic О (U+041E); the verifier answered no and every d18O was lost."""
    t = table("p2t1", 2, [["Sample ID", "δ18О, ‰", "δ2H, ‰"], ["18-B-VV/80", "–33.21", "–260.1"], ["18-B-VV/195", "–35.01", "–274.6"]])
    m = mapping([1], [col(2, "δ18О, ‰", "d18o_water", "‰"), col(3, "δ2H, ‰", "d2h_water", "‰")], id_col=1, material="MAT_ICE")
    v = {"2": {"verdict": "no", "why": "d18O of water/ice not specified"}, "3": {"verdict": "yes"}}
    assert "d18o_water" not in Doc("lit:LIT-r4c6", [(t, m, v)], builder=L.DocBuilder).meas("18-B-VV/80")
    me = Doc("lit:LIT-r4c6", [(t, m, v)]).meas("18-B-VV/80")["d18o_water"]
    assert me["value_num"] == -33.21 and me["qc_flag"] == "unchecked" and "U+041E" in me["qc_note"], me      # (source-complete review, 2026-10-27) noted, not questionable
    assert X.r4_cyrillic_tokens("Глубина, м") == []                                 # Russian words stay


# ---------------------------------------------------------------------------------------------------------------
# C7 Grinter, C8 Liebner / Myers-Smith
# ---------------------------------------------------------------------------------------------------------------
def test_c7_distance_label_swapped_and_sand_added():
    """Grinter 2017 Table 5 (literature_577/620/630/645): label = 'Horizontal Distance (cm)', Sample ID = feature (the 'average:' and title rows
    hid the swap); 'Sand (%)' was the model's depth column and not loaded."""
    t = table("p77t2", 77, [["", "Horizontal", "Sand (%)", "Silt (%)", "Clay (%)"],
                            ["Sample ID", "Distance (cm)", "(2mm-≥62.5um)a", "(62.5-≥3.9um)a", "(<3.9um)a"],
                            ["IW1 - Holocene", "", "", "", ""], ["14-MG-1", "115.5", "28.63", "66.06", "5.31"], ["14-MG-24", "4.5", "15.55", "79.63", "4.82"],
                            ["", "average:", "19.28", "75.40", "5.32"], ["IW3 - Holocene", "", "", "", ""],
                            ["14-MG-152", "44.85", "28.35", "63.22", "8.43"], ["14-MG-172", "122.85", "20.91", "67.09", "12"]])
    m = mapping([1, 2], [col(4, "Silt (%) (62.5-≥3.9um)a", "silt_fraction", "%"), col(5, "Clay (%) (<3.9um)a", "clay_fraction", "%")],
                id_col=2, feature_col=1, depth={"value_col": 3, "unit": "cm"}, fill_down_cols=[1], feature_kind="ice_body", skip_rows=[6])
    v = {"4": {"verdict": "yes"}, "5": {"verdict": "close", "why": "cutoff"}, "depth": {"verdict": "no", "why": "column shows sand percentage"}}
    base = Doc("lit:LIT-r4c7", [(t, m, v)], builder=L.DocBuilder)
    assert "4.5" in {s["label"] for s in base.rows("sample")}                        # the fault
    d = Doc("lit:LIT-r4c7", [(t, m, v)])
    me = d.meas("14-MG-24")
    assert me["sand_fraction"]["value_num"] == 15.55 and me["silt_fraction"]["value_num"] == 79.63, me
    assert d.feature("14-MG-172") == "IW3 - Holocene" and not d.positions("14-MG-172")


def test_c7_c8_overrides_grinter_basis_liebner_ph():
    """Grinter Table 4 'Wet-GWC' is dry basis (eq. 8), 'VWC' the volumetric excess-ice content (eq. 7: excess water poured off; authors' decision 4b);
    Liebner 2008 pH is pore-water pH (Rhizons)."""
    o = L.MAPPING_OVERRIDES["lit:LIT-1f630f073c|p77t1"]
    rule, vol = o["column_vars"]
    assert (rule["col"], rule["variable"], rule["basis"]) == (3, "water_content_gravimetric_dry", "dry")
    assert (vol["col"], vol["variable"], vol["basis"]) == (5, "excess_ice_content", "volume") and "basis_cols" not in o
    t = table("p77t1", 77, [["Ice Wedge", "Age", "Wet-GWC (%)", "Dry-GWC (%)", "VWC (%)"], ["IW7", "Pleistocene", "9193", "98.63", "97.04"],
                            ["IW8", "Holocene", "47076", "99.60", "99.46"]])
    m = mapping([1], [col(3, "Wet-GWC (%)", "water_content_gravimetric_wet", "%", basis="wet", basis_page=59,
                          basis_quote="samples were initially weighed (wet weight) prior to removal of water"),
                      col(5, "VWC (%)", "water_content_volumetric", "%")], id_col=1, material="MAT_ICE")
    pages = pages_with([(59, rule["basis_quote"] + " " + vol["basis_quote"] + " samples were initially weighed (wet weight) prior to removal of water")])
    me = Doc("lit:LIT-1f630f073c", [(t, m, None)], pages=pages).meas("IW8")
    assert "water_content_gravimetric_dry" in me and me["water_content_gravimetric_dry"]["value_num"] == 47076.0, me
    assert "basis dry stated on p59" in me["water_content_gravimetric_dry"]["qc_note"], me
    assert "water_content_volumetric" not in me and me["excess_ice_content"]["value_num"] == 99.46, me
    assert "PI decision 4b" in me["excess_ice_content"]["qc_note"] and "basis volume stated on p59" in me["excess_ice_content"]["qc_note"], me
    t = table("p4t1", 4, [["Depth (cm)", "pH", "TOC (%)"], ["0–6", "6.5", "3.0"], ["6–11", "6.5", "2.1"]], caption="Table 2 soil properties")
    m = mapping([1], [col(2, "pH", "ph_sediment", "pH"), col(3, "TOC (%)", "total_organic_carbon", "%")], depth={"value_col": 1, "unit": "cm"},
                material="MAT_ORG")
    d = Doc("lit:LIT-08509ac6a4", [(t, m, None)])
    s = [x for x in d.rows("sample") if x["label"].endswith("6-11 cm")][0]
    vars_ = {x["variable_code"] for x in d.rows("measurement") if x["sample_id"] == s["sample_id"]}
    assert "ph_water" in vars_ and "ph_sediment" not in vars_, vars_
    assert s["material_type_code"] == "MAT_SED", s                                   # C11: TOC 2.1 % < 12 %


def test_c8_categorical_takes_no_context_unit():
    """Myers-Smith 2008 Table 1 (literature_572): the caption's 'bulk peat (bp)' became the unit of dated_material."""
    t = table("p5t1", 5, [["Smpl. ID", "Depth (cm)", "Smpl. Mat.", "14C age (BP)"], ["P2.60", "60", "bp", "165±15"], ["P1.65", "65", "bp", "270±15"]],
              caption="Table 1. Radiocarbon results and the d13C values used to correct for isotopic fractionation. The sample material included Sphagnum fruiting bodies (fb), bulk peat (bp), and charcoal (c).")
    m = mapping([1], [col(3, "Smpl. Mat.", "dated_material"), col(4, "14C age (BP)", "radiocarbon_age", "BP")], id_col=1, depth={"value_col": 2, "unit": "cm"})
    assert Doc("lit:LIT-r4c8", [(t, m, None)], builder=L.DocBuilder).meas("P2.60")["dated_material"]["unit_as_given"] == "bp"
    assert Doc("lit:LIT-r4c8", [(t, m, None)]).meas("P2.60")["dated_material"]["unit_as_given"] is None


# ---------------------------------------------------------------------------------------------------------------
# C10 Pumple merged cells
# ---------------------------------------------------------------------------------------------------------------
def test_c10_merged_copy_columns_and_garbled_sieve_heading():
    """Pumple 2016 (literature_527/535/569/592): Appendix E counted the copy slots of merged cells ('% N' at a copy of 'Sample weight' -> dropped);
    p202 '>>7455uumm ((%%))> 75' for '>45um (%)' (its continuation p203 prints it); '>2mm' is gravel_fraction wherever it stands."""
    r = lambda lab, *v: [lab, lab, lab] + [x for val in v for x in (val, val, val)]
    r2 = lambda lab, *v: ["", lab, ""] + [x for val in v for x in ("", val, "")]
    head = [["Sample", "Sample", "Sample", "", "Sample", "", "% N", "% N", "% N", "", "δ 15N", ""],
            ["Sample", "Sample", "Sample", "", "weight (mg)", "", "% N", "% N", "% N", "", "(‰)", ""]]
    t = table("p220t2", 220, head + [r("BH12B‐62‐1‐BOT", "39.202", "0.26", "2.41"), r2("BH12B‐121‐3‐Bot", "46.801", "0.21", "1.71"),
                                     r("BH12B‐191‐5‐Bot", "29.070", "0.13", "2.35")], merged=True)
    m = mapping([1, 2], [col(6, "% N", "total_nitrogen", "percent"), col(10, "δ 15N", "d15n_bulk", "‰")], id_col=1, lat_col=11, lon_col=12)
    v = {"6": {"verdict": "no", "why": "Values are too high for total nitrogen in sediment."}, "10": {"verdict": "no", "why": "no unit or definition provided"}}
    assert not Doc("lit:LIT-r4c10", [(t, m, v)], builder=L.DocBuilder).rows("measurement")          # the fault
    d = Doc("lit:LIT-r4c10", [(t, m, v)])
    me = d.meas("BH12B‐121‐3‐Bot")
    assert me["total_nitrogen"]["value_num"] == 0.21 and me["d15n_bulk"]["value_num"] == 1.71, me
    assert "merged-cell copy" in me["total_nitrogen"]["qc_note"]
    s1 = ["Sample #", ">2mm (%)", ">75um (%)", ">>7455uumm ((%%))> 75", "<45um (%)"]
    t1 = table("p202t1", 202, [s1, ["BH11‐100", "0", "11", "13", "56"], ["BH11‐104", "3", "11", "11", "54"]])
    t2 = table("p203t1", 203, [["Sample #", ">2mm (%)", ">75um (%)", ">45um (%)", "<45um (%)"], ["BH12‐74", "1", "9", "9", "61"],
                               ["BH12‐141", "5", "9", "1", "0"]], continues="p202t1")
    m1 = mapping([1], [col(2, ">2mm (%)", "grain_size_class_fraction", "%"), col(3, ">75um (%)", "grain_size_class_fraction", "%"),
                       col(5, "<45um (%)", "grain_size_class_fraction", "%")], id_col=1)
    d = Doc("lit:LIT-r4c10b", [(t1, m1, None), (t2, None, None)])
    me = [x for x in d.rows("measurement") if x["sample_id"] == d.sample("BH11‐100")["sample_id"]]
    assert {(x["variable_as_given"], x["value_num"]) for x in me if x["variable_code"] == "grain_size_class_fraction"} >= {(">45um (%)", 13.0)}, me
    assert [x["value_num"] for x in me if x["variable_code"] == "gravel_fraction"] == [0.0], me
    assert any(x["variable_as_given"] == ">45um (%)" and x["value_num"] == 9.0 for x in d.meas_list("BH12‐74"))      # the continuation


# ---------------------------------------------------------------------------------------------------------------
# C11 materials
# ---------------------------------------------------------------------------------------------------------------
def test_c11_material_from_the_row():
    """Liebmann 2024 (OC in mg/g; MAT_ORG on a mineral Cr horizon), Pumple p196 'ICE' rows (MAT_CORE -> MAT_ICE), GSC 85-11 Table 2.4 ditto marks
    of a material printed over two lines (literature_544), Tam 2009 (the site description of another table, literature_582)."""
    t = table("p6t1", 6, [["Horizon", "Depth [cm]", "pH [H2O]", "OC [mg g−1]"], ["Oe", "1–7", "3.77", "413.31"], ["Cr@", "73–100", "6.10", "3.83"]])
    m = mapping([1], [col(3, "pH [H2O]", "ph_sediment", "pH")], id_col=1, depth={"value_col": 2, "unit": "cm"}, material="MAT_ORG")
    d = Doc("lit:LIT-r4c11a", [(t, m, None)])
    assert d.sample("Oe")["material_type_code"] == "MAT_ORG" and d.sample("Cr@")["material_type_code"] == "MAT_SED", d.rows("sample")
    assert "organic carbon of the row 0.383 %" in d.sample("Cr@")["note"]
    t = table("p196t1", 196, [["Sample", "Ice Volume (cm3)", "Ice volume content (%)"], ["BH13‐303", "261", "64"], ["BH13‐344", "ICE", "99"]])
    m = mapping([1], [col(3, "Ice volume content (%)", "ice_content_volumetric", "%")], id_col=1, material="MAT_CORE")
    d = Doc("lit:LIT-r4c11b", [(t, m, None)])
    assert d.sample("BH13‐344")["material_type_code"] == "MAT_ICE" and d.sample("BH13‐303")["material_type_code"] == "MAT_CORE"
    t = table("p36t1", 36, [["SAMPLE", "DEPTH (CM)", "TYPE OF", "", "", "180 (0 /oo SMOW)"],
                            ["1", "170-180", "clay & ice", "", "", "-25.0"],
                            ["3", "200-210", "banded ice", "&", "", "-28.9"], ["", "", "10-15%", "", "sediment", ""],
                            ["4", "250-260", "", "", "", "-27.9"], ["5", "300-310", '"', "", "", "-27.4"], ["6", "350-360", "n", "", "", "-28.2"]])
    m = mapping([1], [col(6, "180 (0 /oo SMOW)", "d18o_water")], id_col=1, depth={"value_col": 2, "unit": "cm"})
    base = Doc("gsc:r4c11c", [(t, m, None)], builder=L.DocBuilder)
    assert base.sample("5")["material_type_code"] == "MAT_SED"                       # the fault: the ditto copied '10-15%'
    d = Doc("gsc:r4c11c", [(t, m, None)])
    assert d.sample("5")["material_type_code"] == "MAT_ICE" and d.sample("6")["material_type_code"] == "MAT_ICE", d.rows("sample")
    sites = table("p62t1", 62, [["Sample ID", "Latitude", "Longitude", "Soil & Site Characteristics"],
                                ["8C4", "55°02.715 N", "82°51.658 W", "Site was located on a beach ridge dominated by gravelly and sandy soils. No presence of organic matter."],
                                ["G5a", "55°41.102 N", "86°51.325 W", "Fen field at the centre of an emerging palsa. Soil was primarily organic matter."]])
    ms = mapping([1], [], id_col=1, ttype="site_coordinates", lat_col=2, lon_col=3)
    t = table("p67t1", 67, [["SID", "θm (%)", "pH Average"], ["8C4 137", "10.8", "7.08"], ["G5a 20", "250.1", "5.1"]])
    m = mapping([1], [col(3, "pH Average", "ph_sediment", "pH")], id_col=1, material="MAT_ORG")
    d = Doc("lit:LIT-r4c11d", [(sites, ms, None), (t, m, None)], gazetteer=False)
    assert d.sample("8C4 137")["material_type_code"] == "MAT_SED" and "gravel" in d.sample("8C4 137")["note"], d.sample("8C4 137")
    assert d.sample("G5a 20")["material_type_code"] == "MAT_ORG"


# ---------------------------------------------------------------------------------------------------------------
# C12 features and sites
# ---------------------------------------------------------------------------------------------------------------
def test_c12_borehole_names_in_the_depth_column():
    """GSC 85-11 Table 3.2 (literature_513): 'ER 83-1 65-73' ... 'ER 83-2 70-80': two boreholes, not one feature."""
    t = table("p77t1", 77, [["DEPTH (CM) MATERIAL", "TYPE OF MATERIAL", "δ2H (0/oo SMOW)"], ["ER 83-1 65-73", "organic silt", "-160"], ["81-90", '"', "-162"],
                            ["ER 83-2 70-80", "organic silt", "-174"], ["90-100", '"', "-175"]], label="Table 3.2")
    m = mapping([1], [col(3, "δ2H (0/oo SMOW)", "d2h_water")], depth={"value_col": 1, "unit": "cm"}, material="MAT_CORE")
    assert len(Doc("gsc:r4c12", [(t, m, None)], builder=L.DocBuilder).rows("sampling_feature")) == 1        # the fault
    d = Doc("gsc:r4c12", [(t, m, None)])
    assert {f["label_as_given"] for f in d.rows("sampling_feature")} == {"ER 83-1 (Table 3.2)", "ER 83-2 (Table 3.2)"}, d.rows("sampling_feature")
    assert d.feature("ER 83-2 (Table 3.2) 90-100 cm") == "ER 83-2 (Table 3.2)"


def test_c12_profile_index_column():
    """Lupachev 2025 Table 2 (literature_547/570): 'R−4-M−10' / 'Histic' / 'Spodic' / 'Cryosol' in one column: profiles R−4-M−10 and R−7-M−10."""
    t = table("p7t1", 7, [["Index", "Soil horizon", "Depth, cm", "<0.001 mm, %"], ["R−4-M−10", "hi", "6−12", "no data"], ["Histic", "", "", ""],
                          ["Spodic", "sd", "12−33", "1.74"], ["Cryosol", "", "", ""], ["", "cm", "38−77", "2.27"], ["R−7-M−10", "hi", "2−4", "no data"],
                          ["Histic", "", "", ""], ["Spodic", "sd", "4−16", "4.40"], ["Cryosol", "", "", ""], ["", "cm", "16−36", "2.60"]])
    m = mapping([1], [col(4, "<0.001 mm, %", "grain_size_class_fraction", "%")], id_col=1, feature_col=2, depth={"value_col": 3, "unit": "cm"},
                fill_down_cols=[2], material="MAT_SED")
    d = Doc("lit:LIT-r4c12b", [(t, m, None)])
    assert d.feature("R−7-M−10 16-36 cm") == "R−7-M−10" and d.feature("R−4-M−10 38-77 cm") == "R−4-M−10", [s["label"] for s in d.rows("sample")]
    assert len(d.rows("sample")) == 4                                                   # the 'sd' horizon rows too (no s.d. rows)


def test_c12_review_place_named_after_an_ice_type():
    """Malone 2013 Appendix A (literature_580/588): the review's place for 'Reticulate ice, interspersed with silt' rows is the Charas headwall."""
    t = table("p83t1", 83, [["Sample name", "Type of Ice", "Cl (mg/L)"], ["C26", "Reticulate ice, interspersed with silt", "5.1"],
                            ["C36", "Reticulate ice, interspersed with silt", "4.2"]])
    m = mapping([1], [col(3, "Cl (mg/L)", "cl", "mg/L")], id_col=1, feature_col=2, material="MAT_ICE", feature_kind="grab")
    v = {"proposed_lat": "67.25415", "proposed_lon": "-135.23106", "proposed_unc_m": "500", "review_line": 150, "basis": "document_table", "page": "83",
         "evidence": "Appendix A p83 header 'CHARAS' over these samples", "split_needed": "yes: ice types", "note": "",
         "site_label_as_given": "Reticulate ice, interspersed with silt", "site_name_as_stored": "Stony Creek Watershed", "current_lat": "67.4",
         "current_lon": "-134.8", "current_unc_m": "993"}
    review = {("src:test", "", 83, 1, r): v for r in (2, 3)}
    base = Doc("lit:LIT-r4c12c", [(t, m, None)], builder=L.DocBuilder, review=review, gazetteer=False)
    assert base.rows("site")[0]["name"] == "Reticulate ice, interspersed with silt"                          # the fault
    d = Doc("lit:LIT-r4c12c", [(t, m, None)], review=review, gazetteer=False)
    assert [s["name"] for s in d.rows("site")] == ["CHARAS"], d.rows("site")


# ---------------------------------------------------------------------------------------------------------------
# C13 repeated rows
# ---------------------------------------------------------------------------------------------------------------
def test_c13_rows_repeated_from_an_earlier_table():
    """Vasil'chuk 1997 Table 2 repeats dates of Table 1 (literature_596): a row with the same label and the same printed values is not loaded
    again; a row whose value differs (a misprint: GIN-4016) and a new row stay."""
    h = ["Date (BP)", "Laboratory N", "Height (m asl)"]
    t1 = table("p6t1", 6, [h, ["29,900 ± 400", "GIN-4588", "10.0"], ["27,600 ± 1000", "GIN-4016", "39.0"]])
    t2 = table("p7t1", 7, [h, ["29,900 ± 400", "GIN-4588", "10.0"], ["19,480 ± 100", "GIN-4016", "40.8"], ["13,080 ±140", "ÅÐ-941555", "about 51"]])
    m = mapping([1], [col(1, "Date (BP)", "radiocarbon_age", "BP")], id_col=2, depth={"value_col": 3, "unit": "m", "axis": "elevation_asl"})
    d = Doc("lit:LIT-r4c13", [(t1, m, None), (t2, m, None)])
    labels = sorted(s["label"] for s in d.rows("sample"))
    assert labels.count("GIN-4588") == 1 and labels.count("GIN-4016") == 2 and "ÅÐ-941555" in labels, labels
    assert sum(1 for b in d.bundles for x in b.d.get("measurement", []) if x["value_as_given"] == "29,900 ± 400") == 1


# ---------------------------------------------------------------------------------------------------------------
# override quotes against the stored page texts (Albedo)
# ---------------------------------------------------------------------------------------------------------------
def test_round4_override_quotes_in_the_documents():
    work = Path(os.environ.get("DATA", "")) / "extract_tables" / "tables"
    want = [("lit__LIT-1f630f073c", 59, L.MAPPING_OVERRIDES["lit:LIT-1f630f073c|p77t1"]["column_vars"][0]["basis_quote"]),
            ("lit__LIT-1f630f073c", 59, L.MAPPING_OVERRIDES["lit:LIT-1f630f073c|p77t1"]["column_vars"][1]["basis_quote"]),
            ("lit__LIT-1f630f073c", 59, L.MAPPING_OVERRIDES["lit:LIT-1f630f073c|p77t1"]["column_vars"][1]["def_quote"]),
            ("lit__LIT-1f630f073c", 70, L.MAPPING_OVERRIDES["lit:LIT-1f630f073c|p77t1"]["column_vars"][1]["def_quote_2"]),
            ("lit__LIT-26bd431939", 92, L.MAPPING_OVERRIDES["lit:LIT-26bd431939|p91t1"]["cell_marks"][0]["quote"]),
            ("lit__LIT-bf553defe7", 20, L.MAPPING_OVERRIDES["lit:LIT-bf553defe7|p20t1"]["cell_marks"][0]["quote"])]
    for stem, page, quote in want:
        f = work / f"{stem}.json"
        if not f.exists():
            print(f"SKIP quote check {stem}: tables file not here")
            continue
        tp = json.load(open(f, encoding="utf-8")).get("text_path")
        pages = Path(tp).read_text(encoding="utf-8", errors="replace").split("\f")
        ok, pg = LL.TextIndex(pages).has_quote(quote, page)
        assert ok, (stem, page, quote)


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:                                       # noqa: BLE001
                import traceback
                fails += 1
                print(f"FAIL {name}: {type(e).__name__}: {str(e)[:600]}")
                traceback.print_exc(limit=3)
    print(f"{fails} failed")
    sys.exit(1 if fails else 0)
