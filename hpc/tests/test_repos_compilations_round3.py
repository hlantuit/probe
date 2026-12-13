"""Tests of the audit round 3 fixes in hpc/repos_adc.py (R3-05 ADC Alaska soils, R3-03e permafrost absent) and hpc/compilations_adapter.py
(R3-04 Palmtag UTM pedons). Synthetic rows taken from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/test_repos_compilations_round3.py        (prints PASS / FAIL per check, exit code 1 on any failure; no pytest needed)
Also collected by pytest (test_* functions). Needs the schema and nomenclature folders of the project (gidb and the vocabulary are imported).
R3-06 (PermHg SOC from LOI -> organic_carbon_from_loi) and the end-to-end counts are checked on a test build (see the round-3 fix report).
"""
import math
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r3_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402
import compilations_adapter as CA  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


def cells(**kw):
    """{normalised header: (header, value)} as process_table builds it."""
    return {A.L.norm_key(k): (k, v) for k, v in kw.items()}


def hav_km(a, b, c, d):
    p = math.radians
    h = math.sin(p(c - a) / 2) ** 2 + math.cos(p(a)) * math.cos(p(c)) * math.sin(p(d - b) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


# ---------------------------------------------------------------- R3-05a material from the stratigraphy columns
def test_strat_material():
    # repository_386: PB-DI1-100 TextFld/TextNRCS ice, HrznSpcl icewdg, HrznFnl Wf, CryostratFnl MWE
    r = A.strat_material(cells(TextFld="ice", TextNRCS="ice", TextAgg1="I", TextAgg2="I", HrznFnl="Wf", HrznSpcl="icewdg", CryostratFnl="MWE"))
    check("ice wedge layer -> MAT_ICE", r and r[0] == "MAT_ICE", r)
    check("ice wedge layer -> FORM_WEDGE, GEN_WEDGE stated, TIM_EPI", r and r[1].get("ice_form_code") == "FORM_WEDGE" and r[1].get("ice_genesis_code") == "GEN_WEDGE"
          and r[1].get("ice_genesis_basis") == "stated_by_source" and r[1].get("ice_timing_code") == "TIM_EPI", r and r[1])
    r = A.strat_material(cells(TextFld="ice wedge", TextNRCS="Wf", TextAgg1="I", CryostratFnl="Mwe"))
    check("'ice wedge' / Wf / Mwe -> MAT_ICE wedge", r and r[0] == "MAT_ICE" and r[1]["ice_form_code"] == "FORM_WEDGE", r)
    r = A.strat_material(cells(TextFld="ice+oe", TextNRCS="ice+mp", TextAgg1="I", HrznSpcl="caveice-inwdg", CryostratFnl="PEC"))
    check("cave ice -> MAT_ICE, thermokarst-cave genesis", r and r[0] == "MAT_ICE" and r[1]["ice_genesis_code"] == "GEN_TKCAVE", r)
    r = A.strat_material(cells(TextFld="grsl", TextNRCS="grsl", TextAgg1="IG", CryostratFnl="MG"))
    check("buried glacial ice with gravel (TextAgg1 IG, MG) -> MAT_ICE GEN_BUR_GLAC", r and r[0] == "MAT_ICE" and r[1]["ice_genesis_code"] == "GEN_BUR_GLAC", r)
    r = A.strat_material(cells(TextFld="ice", TextNRCS="ice", TextAgg1="I", CryostratFnl="PQ"))
    check("ice layer of an intermediate layer: MAT_ICE, no form invented", r and r[0] == "MAT_ICE" and r[1] == {}, r)
    r = A.strat_material(cells(TextFld="vgrms", TextNRCS="vgrcos", TextAgg1="GS", CryostratFnl="Mwe"))
    check("sand inside a wedge unit (TextAgg1 GS) is not ice", r and r[0] == "MINERAL", r)
    r = A.strat_material(cells(TextFld="ice", TextAgg1="I", CryostratFnl="SW"))
    check("frozen surface water (CryostratFnl SW) -> MAT_WATER_REF", r and r[0] == "MAT_WATER_REF", r)
    # repository_300 / 393 / 416: peat by the source's texture classes
    r = A.strat_material(cells(TextFld="pt", TextNRCS="pt", TextAgg1="PT", TextAgg2="O", HrznFnl="Oi"))
    check("peat (pt / PT / O) -> MAT_ORG", r and r[0] == "MAT_ORG", r)
    r = A.strat_material(cells(TextFld="Si w/s Oi", TextNRCS="sil+pt", TextAgg1="LO", TextAgg2="OM", PeatTypeFnl="Gf"))
    check("silt with some peat (OM) stays mineral although a peat type is given", r and r[0] == "MINERAL", r)
    r = A.strat_material(cells(TextFld="moss", TextNRCS="PM", TextAgg1="PM", TextAgg2="O"))
    check("live moss (PM) -> MAT_ORG", r and r[0] == "MAT_ORG", r)
    # A2CP5C (2013 workbook): other headers
    r = A.strat_material(cells(**{"Texture_crs+fn": "ice", "TextAggr1": "Wf", "TextAggr2": "W", "HOrizOn": "Wf"}))
    check("A2CP5C TextAggr1 Wf -> MAT_ICE", r and r[0] == "MAT_ICE", r)
    r = A.strat_material(cells(**{"Texture_crs+fn": "Oe", "TextAggr1": "Oe", "TextAggr2": "O", "HOrizOn": "Oe"}))
    check("A2CP5C TextAggr1 Oe / O -> MAT_ORG", r and r[0] == "MAT_ORG", r)
    r = A.strat_material(cells(**{"Texture_crs+fn": "mksil", "TextAggr1": "OL", "TextAggr2": "OM", "HOrizOn": "A"}))
    check("A2CP5C OL / OM -> mineral", r and r[0] == "MINERAL", r)
    # no texture classes: texture word, horizon, peat type
    check("no classes, texture 'pt+sil' -> MAT_ORG", (A.strat_material(cells(TextNRCS="pt+sil")) or [None])[0] == "MAT_ORG")
    check("no classes, horizon 'Oef/Cg' -> MAT_ORG", (A.strat_material(cells(TextNRCS="", HrznFnl="Oef/Cg")) or [None])[0] == "MAT_ORG")
    check("no classes, horizon 'Cg/Oejj' -> not organic", (A.strat_material(cells(TextNRCS="sil", HrznFnl="Cg/Oejj")) or [None])[0] == "MINERAL")
    check("no classes, peat type 'Ms' -> MAT_ORG", (A.strat_material(cells(PeatTypeFnl="Ms")) or [None])[0] == "MAT_ORG")
    check("peat type 'na' alone -> no decision", A.strat_material(cells(PeatTypeFnl="na")) is None)
    check("no stratigraphy columns -> None", A.strat_material({}) is None)


class _Pkg:
    def __init__(self, dirname="doi_10.18739_A21V5BG5T", base=None, title="Alaska Permafrost Soils Inventory permafrost cryostratigraphy"):
        self.dirname = dirname
        self.ctxd = {"title": title, "keywords": "permafrost"}
        self.eml = {"bbox": {"west": -164.26, "east": -74.12, "north": 83.097, "south": 58.67}, "geo_descriptions": ["Alaska"]}
        self.dir = Path(base or tempfile.gettempdir()) / dirname


def _sm(label, meas, extra=None, strat=None):
    return {"label": label, "sample_type": None, "meas": [{"var": v} for v in meas], "rows": [{"extra": extra or {}}], "strat": strat}


def test_sample_material():
    pkg, f = _Pkg(), {"label": "PB-DI1"}
    ice = A.strat_material(cells(TextFld="ice", TextAgg1="I", HrznSpcl="icewdg", CryostratFnl="MWE"))
    mat, rule, given = A.sample_material(pkg, _sm("PB-DI1-100", ["visible_ice_content"], strat=ice), f, None, ice)
    check("ice-wedge layer with visible ice -> MAT_ICE (not MAT_CORE)", mat == "MAT_ICE", (mat, rule))
    mat, rule, _ = A.sample_material(pkg, _sm("PB-DI1-O18", ["d18o_water", "d2h_water"]), f, None, ice)
    check("d18O sample named by an ice-wedge layer -> MAT_ICE (not pore water)", mat == "MAT_ICE", (mat, rule))
    mat, rule, _ = A.sample_material(pkg, _sm("X-010", ["d18o_water"]), f, None, None)
    check("d18O sample without an ice layer stays MAT_WATER_PORE", mat == "MAT_WATER_PORE", (mat, rule))
    om = A.strat_material(cells(TextFld="Si w/s Oi", TextAgg1="LO", TextAgg2="OM"))
    mat, rule, _ = A.sample_material(pkg, _sm("S-1", ["total_organic_carbon"], extra={"HrznFld": "Oi"}, strat=om), f, None, om)
    check("organic-mineral class wins over an 'Oi' hint elsewhere in the row", mat == "MAT_SED", (mat, rule))
    peat = A.strat_material(cells(TextFld="pt", TextAgg1="PT", TextAgg2="O"))
    mat, rule, _ = A.sample_material(pkg, _sm("KFUY-2-124", ["dry_bulk_density", "ice_content_volumetric"]), f, "frozen status as given: FrozenStatus=U", peat)
    check("lab sample named by a peat layer -> MAT_ORG", mat == "MAT_ORG", (mat, rule))
    # the stratigraphy link (strat_by_id) from the layers that name a sample
    plan = A.Plan(pkg)
    plan.strat_by_id["KFUY2124"] = [(*peat, "KFUY-2-124")]
    check("strat_of_sample finds the layer by sample id", (A.strat_of_sample(plan, {"label": "KFUY-2-124", "strat": None}) or [None])[0] == "MAT_ORG")
    plan.strat_by_id["KFUY2124"].append((*om, "KFUY-2-130"))
    check("two layers of different material name the sample -> no link", A.strat_of_sample(plan, {"label": "KFUY-2-124", "strat": None}) is None)


def test_ice_of_type():
    check("'wdg-ice-Hol' -> wedge", A.ice_of_type("wdg-ice-Hol").get("ice_form_code") == "FORM_WEDGE")
    check("'cavwdg-ice' -> thermokarst-cave ice", A.ice_of_type("cavwdg-ice").get("ice_genesis_code") == "GEN_TKCAVE")
    check("'glac-ice-Pleis' -> buried glacier ice", A.ice_of_type("glac-ice-Pleis").get("ice_genesis_code") == "GEN_BUR_GLAC")
    d = A.ice_of_type("wdg-ice-Pleis_glac-ice?")
    check("a '?' keeps the form, states no genesis", d.get("ice_form_code") == "FORM_WEDGE" and d.get("ice_genesis_code") is None, d)
    check("'Ice-rich till' -> nothing", A.ice_of_type("Ice-rich till") == {})


# ---------------------------------------------------------------- R3-05b gap-filled values
def test_gapfill():
    g = A.gapfill_of("total_organic_carbon", [("DataTypeChem", "ave"), ("SampleIDChem", "Ave_PM")])
    check("DataTypeChem 'ave' -> class average", g and g[0][0] == "ave", g)
    check("chemistry flag does not concern the bulk density", A.gapfill_of("dry_bulk_density", [("DataTypeChem", "ave")]) == [])
    g = A.gapfill_of("dry_bulk_density", [("DataTypePhys", "Sub_AbvBlw")])
    check("DataTypePhys 'Sub_AbvBlw' -> another sample's value", g and g[0][0] == "sub", g)
    check("Sub_Nearby -> sub", (A.gapfill_of("total_carbon", [("DataTypeChem", "Sub_Nearby")]) or [("",)])[0][0] == "sub")
    check("SampleIDChem 'Ave_PM' alone -> class average", (A.gapfill_of("total_carbon", [("SampleIDChem", "Ave_PM")]) or [("",)])[0][0] == "ave")
    check("A2CP5C Sample_obs PhysChem_AbvBlw on TC -> sub", (A.gapfill_of("total_carbon", [("Sample_obs", "PhysChem_AbvBlw")]) or [("",)])[0][0] == "sub")
    check("A2CP5C Sample_obs PhysAve does not concern TC", A.gapfill_of("total_carbon", [("Sample_obs", "PhysAve")]) == [])
    check("A2CP5C Sample_obs PhysAve on the density -> ave", (A.gapfill_of("dry_bulk_density", [("Sample_obs", "PhysAve")]) or [("",)])[0][0] == "ave")
    check("'meas' / 'moisture' -> nothing", A.gapfill_of("total_carbon", [("DataTypeChem", "meas"), ("DataTypePhys", "moisture")]) == [])
    check("visible ice (a field observation) is never gap-filled", A.gapfill_of("visible_ice_content", [("DataTypePhys", "ave")]) == [])


# ---------------------------------------------------------------- R3-05d frost status
def test_frost_status():
    st, txt = A.frozen_of([{"extra": {"FrostStatus": "SF"}}])
    check("SF -> seasonal, not frozen", st == "seasonal", (st, txt))
    check("F -> frozen", A.frozen_of([{"extra": {"FrostStatus": "F"}}])[0] == "frozen")
    rows = [{"extra": {"FrostStatus": "F", "NotesFld": "Color matrix: yellow. Unfrozen"}}]
    check("F with notes 'Unfrozen' (repository_289) -> contradicted", bool(A.frost_contradiction(rows, 100, "cm", None)))
    rows = [{"extra": {"FrostStatus": "F", "NotesFld": "Unfrozen above, frozen from 130cm"}}]
    check("notes that also say frozen -> not contradicted", A.frost_contradiction(rows, 100, "cm", None) is None)
    rows = [{"extra": {"FrostStatus": "F"}}]
    check("F layer wholly above the thaw depth (80-100 cm, thaw 130) -> contradicted", bool(A.frost_contradiction(rows, 100, "cm", (130.0, "SoilThawDep_cm=130"))))
    check("F layer reaching below the thaw depth -> not contradicted", A.frost_contradiction(rows, 150, "cm", (130.0, "SoilThawDep_cm=130")) is None)
    f = {"key": "BSC06", "attr_rows": [], "loc": (70.89, -156.0, 10.0)}
    plan = A.Plan(_Pkg())
    plan.site_by_id["BSC06"] = [{"lat_s": "70.89", "lon_s": "-156.00", "cells": {"soilthawdepcm": ("SoilThawDep_cm", "130")}}]
    check("thaw depth of the site", A.thaw_depth(f, plan) == (130.0, "SoilThawDep_cm=130"), A.thaw_depth(f, plan))
    plan.site_by_id["BSC06"].append({"lat_s": "70.89", "lon_s": "-156.00", "cells": {"soilthawdepcm": ("SoilThawDep_cm", "999")}})
    check("999 (no data) is ignored", A.thaw_depth(f, plan) == (130.0, "SoilThawDep_cm=130"))
    plan.site_by_id["BSC06"].append({"lat_s": "70.89", "lon_s": "-156.00", "cells": {"soilthawdepcm": ("SoilThawDep_cm", "45")}})
    check("two visits with other thaw depths -> none", A.thaw_depth(f, plan) is None)


# ---------------------------------------------------------------- R3-03e / R3-05h permafrost absent
def test_permafrost_absent():
    # repository_282: YKDE-T3-025 (SoilPFrost A) shares the short id 'T3-025' with BAIS-T3-025 (p) of another study area
    plan = A.Plan(_Pkg())
    plan.site_by_id["T3025"] = [{"lat_s": "70.13", "lon_s": "-143.66", "cells": {"soilpfrost": ("SoilPFrost", "p")}},
                                {"lat_s": "61.25", "lon_s": "-165.54", "cells": {"soilpfrost": ("SoilPFrost", "A")}}]
    f = {"key": "T3025", "attr_rows": [], "loc": (61.25, -165.54, 617.0)}
    check("absent at the feature's own place although the short id also names a 'p' site", A.permafrost_absent(f, plan) == "SoilPFrost=A", A.permafrost_absent(f, plan))
    f2 = {"key": "T3025", "attr_rows": [], "loc": (70.13, -143.66, 600.0)}
    check("the BAIS site of the same short id is not absent", A.permafrost_absent(f2, plan) is None)
    plan.site_by_id["T3025"].append({"lat_s": "61.26", "lon_s": "165.54", "cells": {"soilpfrost": ("SoilPFrost", "p")}})
    check("a 'p' row at the same place (longitude sign missing) makes the site mixed", A.permafrost_absent(f, plan) is None)


# ---------------------------------------------------------------- R3-05g region
def test_region():
    check("Alaska point is in Alaska", A.in_alaska(70.23, -148.42) and A.in_alaska(52.0, 175.0))
    check("Bylot Island is not in Alaska", not A.in_alaska(73.15, -79.96))
    check("Bylot Island -> Nunavut, Canada", A.region_from_coords(73.15, -79.96, "Bylot Island") == "Bylot Island, Nunavut, Canada", A.region_from_coords(73.15, -79.96, "Bylot Island"))
    check("Kangerlussuaq -> Greenland", A.region_from_coords(67.0, -50.7, "Kangerlussuaq") == "Kangerlussuaq, Greenland", A.region_from_coords(67.0, -50.7, "Kangerlussuaq"))
    check("Ward Hunt Island -> Canada", "Canada" in (A.region_from_coords(83.1, -74.1, "Ward Hunt Isl") or ""), A.region_from_coords(83.1, -74.1, "Ward Hunt Isl"))


# ---------------------------------------------------------------- R3-05e truncated coordinates, R3-05f depth from another release
def test_truncated_and_depths():
    pkg = _Pkg("doi_10.18739_A27P8TG0G")
    f = {"lat_s": "69.56", "lon_s": "-150.86", "lon_conv": None}
    loc = A.locate_feature(pkg, f)
    check("2024 truncated coordinates without full precision: radius = one whole unit (~1.18 km)", loc and 1100 < loc[2] < 1250 and f.get("trunc_note"), (loc, f.get("trunc_note")))
    f = {"lat_s": "69.56946", "lon_s": "-150.867371", "lon_conv": None, "coord_refined": "full precision from the 2023 workbook"}
    loc = A.locate_feature(pkg, f)
    check("refined coordinates keep their own radius", loc and loc[2] < 100 and not f.get("trunc_note"), loc)
    loc = A.locate_feature(_Pkg("doi_10.18739_A21V5BG5T"), {"lat_s": "69.57", "lon_s": "-150.87", "lon_conv": None})
    check("2026 (rounded) keeps the half-unit radius", loc and loc[2] < 700, loc)
    base = Path(tempfile.mkdtemp(prefix="r3_rel_"))
    for d in ("doi_10.18739_A21V5BG5T", "doi_10.18739_A27P8TG0G", "doi_10.18739_A2PR7MW2P"):
        (base / d).mkdir()
    A.RELEASE_DEPTHS["doi_10.18739_A27P8TG0G"] = defaultdict(set, {"KFUY2124": {(118.0, 124.0, "tbl_Soil_Physical_2024.csv row 5419", True)}, "KFUW2179": {(150.0, 179.0, "strat", False), (174.6, 179.0, "phys", True)}})
    A.RELEASE_DEPTHS["doi_10.18739_A2PR7MW2P"] = defaultdict(set)
    sm = {"label": "KFUY-2-124", "top": None, "bottom": 124.0, "value": None, "unit": "cm", "how": None}
    sm2 = {"label": "OTHER-1", "top": None, "bottom": 50.0, "value": None, "unit": "cm", "how": None}
    sm3 = {"label": "KFUY-2-124", "top": None, "bottom": 130.0, "value": None, "unit": "cm", "how": None}
    sm4 = {"label": "KFUW-2-179", "top": None, "bottom": 179.0, "value": None, "unit": "cm", "how": None}
    fam = A.release_family(_Pkg("doi_10.18739_A21V5BG5T", base))
    n = A.complete_depths(_Pkg("doi_10.18739_A21V5BG5T", base), fam, [{"samples": {"a": sm, "b": sm2, "c": sm3, "d": sm4}}], {}, {})
    check("bottom-only 2026 sample gets the 2024 interval (repository_262)", n == 2 and (sm["top"], sm["bottom"]) == (118.0, 124.0), (n, sm))
    check("the lab sample's interval wins over the stratigraphy layer of the same id", (sm4["top"], sm4["bottom"]) == (174.6, 179.0), sm4)
    check("no other release -> unchanged", sm2["top"] is None)
    check("other bottom -> unchanged", sm3["top"] is None)


# ---------------------------------------------------------------- R3-05i one sample per physical sample (decision of the authors, 2026-10-23)
class _T:
    """A table stub: table_type() reads only the header names."""
    def __init__(self, names, label):
        self.layout, self.label = {"names": names}, label


STRAT_T = _T(["SiteLayerID", "SiteIDYear", "DepthTop_cm", "DepthBot_cm", "TC_lyr_pct"], "Tbl_Soil_Stratigraphy_2026.csv")
CHEM_T = _T(["SampleIDChem", "SiteID", "DepthTop_cm", "DepthBot_cm", "TotalC_pct"], "Tbl_Soil_Chemical_2026.csv")
PHYS_T = _T(["SampleIDFnl", "SiteID", "DepthTop_cm", "DepthBot_cm", "DensDry_gcm3"], "tbl_Soil_Physical_2024.csv")


def _row(t, i, top, bot):
    return {"tbl": t, "i": i, "extra": {}, "dtop": top, "dbot": bot, "dunit": "cm", "locator": f"{t.label} row {i}"}


def _smp(label, top, bot, rows, meas=()):
    return {"key": f"ID:{A.norm_id(label)}", "label": label, "top": top, "bottom": bot, "value": None, "unit": "cm", "dtext": f"{top}|{bot}", "how": None,
            "rows": rows, "meas": [{"var": v, "layer": lay} for v, lay in meas], "strat": None}


def test_depth_rules():
    check("overlapping intervals", A.depths_overlap((150, 179), (174.6, 179)))
    check("touching intervals do not overlap", not A.depths_overlap((45, 51), (40, 45)))
    check("a bottom inside the layer overlaps", A.depths_overlap((None, 124), (118, 124)))
    check("disjoint intervals", not A.depths_overlap((0, 10), (20, 30)))
    check("same depth across releases: 174.6-179 vs 175-179", A.depths_same((174.6, 179), (175, 179)))
    check("same depth: bottom only vs full interval with that bottom", A.depths_same((None, 124), (118, 124)))
    check("other depth: 7-25 vs 20-25", not A.depths_same((7, 25), (20, 25)))
    check("same value within rounding", A._same_value("25.84", "25.8400") and A._same_value("0.40", "0.4") and not A._same_value("3.0275", "3.10"))
    check("A2CP5C chemistry sheet is a chemistry table", A.table_type(_T(["SampleID-Chem", "C-tot%", "N-tot%"], "x")) == "chem")
    check("A2CP5C is the oldest release of the Jorgenson family",
          A.release_family(_Pkg("doi_10.18739_A2CP5C"))[2] == len(A.RELEASE_FAMILIES["alaska_permafrost_soils_jorgenson"]) - 1)


def test_unify_layer_and_lab():
    # KFUY-2-124: layer under SiteIDYear 'KFUY2-2008', lab sample under SiteID 'KFUY-2' (bottom only in the 2026 chemistry table)
    layer = _smp("KFUY-2-124", 118, 124, [_row(STRAT_T, 1, 118, 124)], [("total_carbon", True)])
    lab = _smp("KFUY-2-124", None, 124, [_row(CHEM_T, 2, None, 124)], [("total_carbon", False)])
    # KFUW-2-179: layer 150-179 and lab sample 174.6-179 under the same feature (the layer row became its own sample: other depth)
    lab2 = _smp("KFUW-2-179", 174.6, 179, [_row(PHYS_T, 3, 174.6, 179)])
    layer2 = _smp("KFUW-2-179", 150, 179, [_row(STRAT_T, 4, 150, 179)])
    layer2["key"] = "ID:KFUW2179|150|179"
    # TMW4-2-025: the chemistry row (bottom 25) took the layer's interval 7-25 in process_table: the lab interval is the bottom only
    tmw = _smp("TMW4-2-025", 7, 25, [_row(CHEM_T, 5, None, 25), _row(STRAT_T, 6, 7, 25)])
    # a layer whose lab sample of the same id lies at another depth: kept apart
    far = _smp("X-1-010", 0, 10, [_row(STRAT_T, 7, 0, 10)])
    far_lab = _smp("X-1-010", 40, 45, [_row(CHEM_T, 8, 40, 45)])
    plan = A.Plan(_Pkg())
    for label, sms in (("KFUY2-2008", [layer]), ("KFUY-2", [lab]), ("KFUW-2", [lab2, layer2, tmw]), ("X-1-2008", [far]), ("X-1", [far_lab])):
        f = plan.feature(A.norm_id(label), label)
        f["lat_s"], f["lon_s"] = "65.20", "-156.64"
        for sm in sms:
            f["samples"][sm["key"]] = sm
    del A.SAME_ID_ROWS[:]
    n = A.unify_layer_and_lab_samples(plan)
    check("two layer samples merged into the lab samples they name", n == 2, n)
    check("KFUY-2-124: layer sample gone from KFUY2-2008", not plan.features["KFUY22008"]["samples"])
    check("KFUY-2-124: the lab sample holds both rows and both values", len(lab["rows"]) == 2 and len(lab["meas"]) == 2)
    check("KFUY-2-124: the lab depth stays (bottom only), the layer interval is kept as information", (lab["top"], lab["bottom"]) == (None, 124)
          and lab.get("layer_iv")[:2] == (118, 124), (lab["top"], lab["bottom"], lab.get("layer_iv")))
    check("KFUW-2-179: one sample, depth 174.6-179 (the lab interval)", "ID:KFUW2179|150|179" not in plan.features["KFUW2"]["samples"]
          and (lab2["top"], lab2["bottom"]) == (174.6, 179))
    check("TMW4-2-025: the depth goes back to the lab end (bottom 25), not the layer 7-25", (tmw["top"], tmw["bottom"]) == (None, 25), (tmw["top"], tmw["bottom"]))
    check("X-1-010: layer and lab sample at other depths are kept apart and listed", far["key"] in plan.features["X12008"]["samples"]
          and any(r["label"] == "X-1-010" for r in A.SAME_ID_ROWS), A.SAME_ID_ROWS)


def test_unify_tie_break():
    # BEAU-T1-EXP-2001-055: chemistry sample 50-55 cm and a 14C subsample 52-53 cm of the same id overlap the layer 48-55 cm: the one sharing the
    # layer's bottom is its sample
    C14_T = _T(["SampleIDC14", "SiteID", "DepthTop_cm", "DepthBot_cm", "AgeText", "FracModern"], "Tbl_Soil_C14_2026.csv")
    chem = _smp("BEAU-T1-EXP-2001-055", 50, 55, [_row(CHEM_T, 1, 50, 55)])
    c14 = _smp("BEAU-T1-EXP-2001-055", 52, 53, [_row(C14_T, 2, 52, 53)])
    c14["key"] += "|52|53"
    lay = _smp("BEAU-T1-EXP-2001-055", 48, 55, [_row(STRAT_T, 3, 48, 55)])
    lay["key"] += "|48|55"
    plan = A.Plan(_Pkg())
    f = plan.feature("BEAUT1EXP2001", "BEAU-T1-EXP-2001")
    f["lat_s"], f["lon_s"] = "70.1", "-143.9"
    for sm in (chem, c14, lay):
        f["samples"][sm["key"]] = sm
    n = A.unify_layer_and_lab_samples(plan)
    check("layer merged into the lab sample that shares its bottom; the 14C subsample stays apart",
          n == 1 and lay["key"] not in f["samples"] and len(chem["rows"]) == 2 and len(c14["rows"]) == 1, (n, list(f["samples"])))


def test_unify_lab_samples_and_layer_depths():
    # A2CP5C: the chemistry and physics sheets key one sample under two features ('Ok2-E2' / 'NOAT-OK2-E2'): same id and depth -> one sample
    chem = _smp("Ok2-E2-550", 550, 555, [_row(CHEM_T, 1, 550, 555)], [("calcium_carbonate", False)])
    phys = _smp("Ok2-E2-550", 550, 555, [_row(PHYS_T, 2, 550, 555)], [("dry_bulk_density", False)])
    other = _smp("Ok2-E2-350", 350, 355, [_row(CHEM_T, 3, 350, 355)])
    other2 = _smp("Ok2-E2-350", 400, 405, [_row(PHYS_T, 4, 400, 405)])
    plan = A.Plan(_Pkg("doi_10.18739_A2CP5C"))
    for label, sms in (("Ok2-E2", [chem, other]), ("NOAT-OK2-E2", [phys, other2])):
        f = plan.feature(A.norm_id(label), label)
        f["lat_s"], f["lon_s"] = ("68.1", "-149.1") if label == "NOAT-OK2-E2" else ("", "")
        for sm in sms:
            f["samples"][sm["key"]] = sm
    del A.SAME_ID_ROWS[:]
    n = A.unify_layer_and_lab_samples(plan)
    left = [sm for f in plan.features.values() for sm in f["samples"].values() if sm["label"] == "Ok2-E2-550"]
    check("lab samples of one id and depth under two features -> one sample with both values", n == 1 and len(left) == 1 and len(left[0]["meas"]) == 2, (n, left))
    check("same id at another depth -> kept apart and listed", sum(1 for f in plan.features.values() for sm in f["samples"].values() if sm["label"] == "Ok2-E2-350") == 2
          and any(r["label"] == "Ok2-E2-350" for r in A.SAME_ID_ROWS))
    # a layer-only sample of the 2026 release takes the lab interval of the same id in the 2024 release (FC-E4-1-055: layer 40-55, lab 50-55)
    base = Path(tempfile.mkdtemp(prefix="r3_rel2_"))
    for d in ("doi_10.18739_A21V5BG5T", "doi_10.18739_A27P8TG0G", "doi_10.18739_A2PR7MW2P", "doi_10.18739_A2CP5C"):
        (base / d).mkdir()
    for d in ("doi_10.18739_A27P8TG0G", "doi_10.18739_A2PR7MW2P", "doi_10.18739_A2CP5C"):
        A.RELEASE_DEPTHS[d] = defaultdict(set)
    A.RELEASE_DEPTHS["doi_10.18739_A27P8TG0G"]["FCE41055"] = {(50.0, 55.0, "tbl_Soil_Physical_2024.csv row 3256", True), (40.0, 55.0, "tbl_Soil_Stratigraphy_2024.csv", False)}
    A.RELEASE_DEPTHS["doi_10.18739_A27P8TG0G"]["FCE41099"] = {(200.0, 210.0, "tbl_Soil_Physical_2024.csv row 9", True)}
    lay = _smp("FC-E4-1-055", 40, 55, [_row(STRAT_T, 1, 40, 55)])
    lay2 = _smp("FC-E4-1-099", 90, 99, [_row(STRAT_T, 2, 90, 99)])
    pkg = _Pkg("doi_10.18739_A21V5BG5T", base)
    n = A.complete_depths(pkg, A.release_family(pkg), [{"label": "FC-E4-1-2001", "samples": {"a": lay, "b": lay2}}], {}, {})
    check("layer-only sample gets the lab interval of another release (50-55)", n == 1 and (lay["top"], lay["bottom"]) == (50.0, 55.0) and lay["layer_iv"][:2] == (40, 55),
          (n, lay["top"], lay["bottom"]))
    check("no overlapping lab interval -> the layer keeps its interval", (lay2["top"], lay2["bottom"]) == (90, 99))


# ---------------------------------------------------------------- R3-04 Palmtag UTM
def test_palm_utm():
    u = CA.palm_utm("513031", "8263973", "UTM zone 27N", "Zackenberg")
    check("Zackenberg Site 6B 27N converts", u and "fail" not in u and u["zone"] == 27, u)
    u = CA.palm_utm("513273", "8266222", "UTM zone 27N", "Zackenberg")
    check("Z3-4 -> 74.4852 -20.5555 (repository_421)", u and abs(u["lat"] - 74.4852) < 2e-4 and abs(u["lon"] + 20.5555) < 2e-4, u)
    u = CA.palm_utm("609071", "7708067", "UTM zone 57N", "Shalaurovo")
    check("CH T1-4 -> 69.459 161.786 (repository_306)", u and abs(u["lat"] - 69.459) < 1e-3 and abs(u["lon"] - 161.786) < 1e-3, u)
    v = CA.palm_utm("7708067", "609071", "UTM zone 57N", "Shalaurovo")
    check("northing in the latitude column is detected by magnitude", v and abs(v["lat"] - u["lat"]) < 1e-9 and abs(v["lon"] - u["lon"]) < 1e-9, v)
    u = CA.palm_utm("596967", "8043050", "UTM 47X", "Taymyr, Arymas")
    check("'UTM 47X' = zone 47 north (Arymas 72.47 101.9)", u and u["zone"] == 47 and hav_km(u["lat"], u["lon"], 72.47, 101.9) < 15, u)
    u = CA.palm_utm("580998", "7720991", "", "HE")
    check("Herschel (no system): zone 7 inferred, on the island", u and u["zone"] == 7 and hav_km(u["lat"], u["lon"], 69.58, -139.09) < 10, u)
    check("Herschel conversion says the zone is inferred", u and "zone 7N assumed" in u["how"], u and u["how"])
    check("HE-T1-5 easting 2581051 -> not converted", "fail" in (CA.palm_utm("2581051", "7720934", "", "HE") or {}))
    check("HE-C3-1 northing 77205 -> not converted", "fail" in (CA.palm_utm("579499", "77205", "", "HE") or {}))
    check("no system and not Herschel -> not converted", "fail" in (CA.palm_utm("513031", "8263973", "", "Zackenberg") or {}))
    check("no numbers (Seida 'UTM40') -> None", CA.palm_utm("", "", "UTM40", "Seida") is None)
    check("integer metres -> 10 m floor radius", CA.palm_utm("513031", "8263973", "UTM zone 27N", "Zackenberg")["unc"] == 10.0)
    # transect check and study-site circle
    sites = {"Herschel Island, Canada": (69.58, -139.09), "Cherskiy, Russia": (68.45, 161.3), "Shalaurovo, Russia": (69.3, 161.5)}
    P = {}
    for name, e, n in (("HE-T3-1", "579471", "7720191"), ("HE-T3-2", "579498", "7720239"), ("HE-T3-3", "581044", "7720942"), ("HE-T1-3", "581044", "7720942"),
                       ("HE-T1-2", "581031", "7720954")):
        P[name] = {"area": "HE", "study": "Herschel Island, Canada", "d": {"Pedon name": name, "Standardized latitude": "", "Standardized longitude": "",
                                                                          "Field coordinates, latitude": e, "Field coordinates, longitude": n, "Coordinate sytem": ""}}
    P["CH T3-1"] = {"area": "Shalaurovo/Cherskii", "study": "Cherskiy, Russia", "d": {"Pedon name": "CH T3-1", "Standardized latitude": "", "Standardized longitude": "",
                                                                                     "Field coordinates, latitude": "605775", "Field coordinates, longitude": "7688806",
                                                                                     "Coordinate sytem": "UTM zone 57N"}}
    CA.palm_utm_checks(P, sites)
    fl = P["HE-T3-3"]["utm"].get("flags", [])
    check("HE-T3-3 flagged: far from its transect and the same numbers as HE-T1-3", len(fl) == 2, fl)
    check("HE-T3-1 not flagged", not P["HE-T3-1"]["utm"].get("flags"), P["HE-T3-1"]["utm"].get("flags"))
    u = P["CH T3-1"]["utm"]
    check("'Shalaurovo/Cherskii' pedon checked against both study sites (Shalaurovo is near)", "fail" not in u and u["site"] == "Shalaurovo, Russia", u)


def main():
    for f in (test_strat_material, test_sample_material, test_ice_of_type, test_gapfill, test_frost_status, test_permafrost_absent, test_region, test_truncated_and_depths, test_depth_rules, test_unify_layer_and_lab, test_unify_lab_samples_and_layer_depths, test_unify_tie_break,
              test_palm_utm):
        try:
            f()
        except AssertionError:
            pass
        except Exception as e:                                       # a crash is a failure too
            import traceback
            traceback.print_exc()
            check(f"{f.__name__} ran", False, f"{type(e).__name__}: {e}")
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + str(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
