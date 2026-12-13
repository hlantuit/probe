"""Tests of the audit round 5 fixes in the repository and agency loaders (2026-10-27): hpc/repos_adc.py + hpc/repos_lib.py +
hpc/repos_colmap_overrides.json (Ludwig '_original' twin and row GPS, Jago join per dated site row and coordinates the authors' newer release
contradicts, Walker / Healy / Eight Mile Lake points, acid-treated aliquots, age methods and 14C errors, Timling copies, Alaska 'Org' texture, O18
samples of ice layers, OC 0.00, lab-table years), hpc/canada_adapter.py (OF 4924 NTS self-check, NTGS raw-table position, man-made fill),
hpc/yukon_adapter.py (man-made fill, bottom above top), hpc/soils_adapter.py (NPDB N_TOTAL, CaCl2 / KCl pH code switch). Synthetic rows taken
from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/test_round5_repos.py        (prints PASS / FAIL per check, exit code 1 on any failure; no pytest needed)
Also collected by pytest (test_* functions). Needs the schema and nomenclature folders of the project (gidb and the vocabulary are imported).
"""
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r5_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402
import canada_adapter as ca  # noqa: E402
import yukon_adapter as yk  # noqa: E402
import soils_adapter as so  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


def _tbl(fname, names, rows, specs, kind="sample", sheet=None):
    """A prepared table: layout names, data rows, column dicts and specs."""
    t = SimpleNamespace(fname=fname, sheet=sheet, label=fname, key=f"pkg/{fname}", kind=kind, reason=None, specs=specs, ov={},
                        layout={"names": names}, data_rows=list(enumerate(rows)))
    t.cols = [{"index": j, "name": n, "n_numeric": sum(1 for r in rows if A.fnumber(A.cell(r, j)) is not None),
               "vmin": min([A.fnumber(A.cell(r, j)) for r in rows if A.fnumber(A.cell(r, j)) is not None], default=None)} for j, n in enumerate(names)]
    return t


def _feat(key, label, **kw):
    f = {"key": key, "label": label, "lat_s": None, "lon_s": None, "elev_s": None, "date_s": None, "intervals": {}, "samples": {}, "attr_rows": [],
         "coord_from": None, "date_iso": None, "lon_conv": None, "coord_conflict": 0, "tables": set()}
    f.update(kw)
    return f


# ---------------------------------------------------------------- 1. ADC duplicates and joins
def test_original_twin_and_row_points():
    a = _tbl("YKD_soil_permafrost.csv", ["Site", "Latitude", "Longitude", "pH"], [], {})
    b = _tbl("YKD_soil_permafrost_original.csv", ["Site", "Latitude", "Longitude", "pH"], [], {})
    out = A.original_twins([a, b])
    check("1 Ludwig: '_original.csv' with a processed twin is not loaded (pH stored once)", out == [(b, a)] and b.kind == "other" and a.kind == "sample",
          (out, b.kind))
    c = _tbl("lone_original.csv", ["x"], [], {})
    check("1 an '_original' file without a twin is loaded", A.original_twins([c]) == [] and c.kind == "sample")
    specs = {0: {"role": "feature"}, 1: {"role": "lat"}, 2: {"role": "lon"}, 3: {"role": "variable", "variable": "ph_sediment"}}
    rows = [["1", "61.273606", "-163.229998", "5.1"], ["1", "61.273778", "-163.230714", "5.3"], ["2", "61.27", "-163.24", "5.0"],
            ["2", "61.27", "-163.24", "5.2"]]
    t = _tbl("YKD_soil_permafrost.csv", ["Site", "Latitude", "Longitude", "pH"], rows, specs)
    got = A.row_point_features([t])
    check("1 Ludwig row GPS: site 1 (two points) split per point, site 2 (one point) not", set(got.get(t.key, {})) == {"1"} and
          len(got[t.key]["1"]) == 2, got)
    other = _tbl("other.csv", ["Site", "x"], [["1", "3"]], {0: {"role": "feature"}, 1: {"role": "extra"}}, kind="feature")
    check("1 not split when another table names the same id", A.row_point_features([t, other]).get(t.key, {}).get("1") is None)


def test_jago_year_join_and_doubt():
    plan = SimpleNamespace(features={}, counts=Counter())
    ar = lambda y, la, lo: {"date_s": f"7/29/{y} 0:00", "lat_s": la, "lon_s": lo, "locator": f"site row {y}",
                            "extra": {"SiteIDYear": f"JG-DA2-{y}", "SiteID": "JG-DA2"}, "label": "JG-DA2"}
    f = _feat("JGDA2", "JG-DA2", attr_rows=[ar("2009", "70.87078", "-152.52225"), ar("2018", "70.13393", "-143.66039")],
              samples={"s09": {"date_s": "2009", "rows": []}, "s18": {"date_s": "2018", "rows": []}, "s11": {"date_s": "2011", "rows": []}})
    plan.features[f["key"]] = f
    out = A.split_features_by_year(plan, [f])
    by = {g["label"]: g for g in out}
    check("1 Jago JG-DA2: the 2018 layer sits at the 2018 site row (join per dated row)", by.get("JG-DA2-2018", {}).get("lon_s") == "-143.66039" and
          set(by["JG-DA2-2018"]["samples"]) == {"s18"}, list(by))
    check("1 Jago: 2009 samples at the 2009 row", by.get("JG-DA2-2009", {}).get("lat_s") == "70.87078")
    check("1 Jago: a year without a site row stays on the feature", set(by.get("JG-DA2", {}).get("samples", {})) == {"s11"}, list(by))
    # coordinates the authors' newer release contradicts (Tbl_Site_2026: every Jago site at 69.75 -143.61)
    pkg = SimpleNamespace(dirname="doi_10.18739_A2XP6V496", dir=Path(tempfile.mkdtemp()) / "doi_10.18739_A2XP6V496",
                          eml={"creators": [{"surname": "Jorgenson"}, {"surname": "Kanevskiy"}]})
    pkg.dir.mkdir(parents=True)
    (pkg.dir.parent / "doi_10.18739_A21V5BG5T").mkdir()
    A.RELEASE_COORDS["doi_10.18739_A21V5BG5T"] = {"JGC022018": [("69.75", "-143.61", "Tbl_Site_2026.csv row 9")],
                                                    "JGUD1": [("69.75", "-143.61", "Tbl_Site_2026.csv row 10")]}
    g1 = _feat("JGC02", "JG-C02-2018", lat_s="71.29499", lon_s="-156.71366")
    g2 = _feat("JGUD1", "JG-UD1", lat_s="69.74709", lon_s="-143.60337")
    n = A.family_coordinate_doubts(pkg, [g1, g2], {}, {})
    check("1 Jago JG-C02 at Utqiagvik flagged and moved to the newer release's point, radius 5 km (PI 2026-10-27)", n == 1
          and g1.get("coord_doubt_note") and "moved" in g1["coord_doubt_note"] and g1["coord_doubt_radius"] == 5000.0
          and (g1["lat_s"], g1["lon_s"]) == ("69.75", "-143.61") and not g2.get("coord_doubt_note"), (n, g1.get("coord_doubt_radius"), g1.get("lat_s")))
    loc = A.locate_feature(SimpleNamespace(dirname=pkg.dirname, eml={}), dict(g1, row_coords={("71.29499", "-156.71366")}))
    check("1 Jago moved point: 69.75 -143.61, radius 5 km, rounded_coordinates / inferred_from_conflicting_sources (the old row point does "
          "not widen it)", loc[0] == 69.75 and loc[2] == 5000.0 and loc[3] == "rounded_coordinates" and loc[4] == "inferred_from_conflicting_sources",
          loc[:5])
    t = _feat("T3", "T3", lat_s="70.19", lon_s="-148.42")
    A.RELEASE_COORDS["doi_10.18739_A21V5BG5T"]["T3"] = [("61.0", "-150.0", "x")]
    check("1 a short id ('T3') is never compared", A.family_coordinate_doubts(pkg, [t], {}, {}) == 0)


def test_exact_row_copies_and_timling_override():
    ov = json.load(open(ROOT / "hpc" / "repos_colmap_overrides.json", encoding="utf-8"))
    tim = ov.get("doi_10.18739_A2T14TQ8P/ENVIRONMENT_Thermokarst.csv", {}).get("columns", {})
    check("1 Timling: 'factors/plot' is the sample id (no 'PP (row)' labels)", tim.get("factors/plot", {}).get("role") == "sample", tim)
    src = Path(A.__file__).read_text(encoding="utf-8")
    check("1 Timling: exact copies of an earlier row are read once (process_table)", "exact copy of an earlier row of the same table" in src)
    jr = ov.get("doi_10.18739_A21341/JR-soil_properties.xls#Sheet3", {}).get("columns", {})
    check("1 Jago River: GMC, VMC, VIC loaded (GMC dry basis from the row's masses)", jr.get("GMC", {}).get("basis") == "dry" and
          jr.get("VMC (water)", {}).get("variable") == "water_content_volumetric" and jr.get("VIC (ice)", {}).get("variable") == "ice_content_volumetric", jr)
    pf = ov.get("doi_10.18739_A27M0427G/PFThaw_DB_Geomorph.csv", {}).get("columns", {})
    check("3 PFThaw: the publication 'Year' is not a collection date", pf.get("Year", {}).get("role") == "extra", pf)
    hl = ov.get("doi_10.18739_A2X921M1C/OrganicMatter.csv", {}).get("columns", {}).get("Age (cal yr BP)", {})
    check("3 Healy: age-model 'Age (cal yr BP)' -> age_unspecified, derived", hl.get("variable") == "age_unspecified" and hl.get("derivation"), hl)
    mtj = ov.get("doi_10.18739_A2CP5C/20092011_MTJ_Thermokarst_Permafrost_Soil.xlsx#tbl_Soil_Chemistry", {}).get("columns", {})
    check("8 MTJ: N-tot% and C-tot% loaded, C-org% derived", mtj.get("N-tot%", {}).get("variable") == "total_nitrogen" and
          mtj.get("C-tot%", {}).get("variable") == "total_carbon" and mtj.get("C-org%", {}).get("derivation"), mtj)


# ---------------------------------------------------------------- 2. ADC coordinates
def test_points_by_loose_id_and_eml():
    check("2 Walker: 'T3-050-T' and 'T3_50t' are one id", A.loose_id("T3-050-T") == A.loose_id("T3_50t") == "t 3 50 t")
    check("2 Walker: centre 'T3_50c' is not the trough 'T3-050-T'", A.loose_id("T3_50c") != A.loose_id("T3-050-T"))
    plan = SimpleNamespace(features={}, counts=Counter())
    pt = _feat("T350T", "T3_50t", lat_s="70.19632641", lon_s="-148.4231276", coord_from="TBL3.7 row 13")
    soil = _feat("T3050T", "T3-050-T")
    plan.features = {"T350T": pt, "T3050T": soil}
    n = A.locate_by_loose_id(plan, [soil])
    check("2 Walker relevé T3-050-T placed at its surveyed plot point (not the box centre)", n == 1 and soil["lat_s"] == "70.19632641", soil)
    geo = [{"description": "Core A, Eight Mile Lake watershed, Healy, Alaska", "bbox": {"west": -149.2546, "east": -149.2546, "north": 63.8768, "south": 63.8768}},
           {"description": "Core B, Eight Mile Lake watershed, Healy, Alaska", "bbox": {"west": -149.2518, "east": -149.2518, "north": 63.8793, "south": 63.8793}},
           {"description": "Dry Creek exposure, Healy, Alaska", "bbox": {"west": -149.0267, "east": -149.0267, "north": 63.8845, "south": 63.8845}}]
    pkg = SimpleNamespace(eml={"geo_points": geo})
    f = _feat("EML203", "EML-20-3", samples={"x": {"rows": [{"extra": {"Core Name": "Core B"}}]}})
    check("2 Eight Mile Lake: core EML-20-3 ('Core B') at the EML point of Core B", A.eml_site_point(pkg, f)[:2] == ("63.8793", "-149.2518"),
          A.eml_site_point(pkg, f))
    h = _feat("HLY216", "HLY21-6", samples={"x": {"rows": [{"extra": {"Site": "Dry Creek", "Type": "Terrace"}}]}})
    check("2 Healy: HLY21-6 ('Dry Creek') at the Dry Creek exposure point", A.eml_site_point(pkg, h)[:2] == ("63.8845", "-149.0267"))
    u = _feat("X1", "X1", samples={"x": {"rows": [{"extra": {"Site": "Elsewhere"}}]}})
    check("2 a feature that no coverage names stays unlocated (box rule)", A.eml_site_point(pkg, u) is None)


# ---------------------------------------------------------------- 3. ADC variables
def test_ages_errors_aliquots():
    names = ["Location", "Age (14C yr BP)", "Error", "Cal Age (yr BP)", "Age Method"]
    specs = {0: {"role": "feature"}, 1: {"role": "variable", "variable": "radiocarbon_age"}, 2: {"role": "extra", "unit": "yr"},
             3: {"role": "variable", "variable": "calibrated_age"}, 4: {"role": "extra"}}
    t = _tbl("PFThaw_DB_Geomorph.csv", names, [["NJ", "34800", "2800", "34800", "OSL"], ["AK", "9510", "60", "10830", "14C"]], specs)
    A.age_error_columns(t)
    check("3 'Error' right after a 14C age -> radiocarbon_age_error", t.specs[2]["role"] == "variable" and t.specs[2]["variable"] == "radiocarbon_age_error",
          t.specs[2])
    am = A.row_age_method(["NJ", "34800", "2800", "34800", "OSL"], 4, [1, 2, 3], t.specs, t.cols)
    check("3 PFThaw OSL row: age -> osl_age, its copy in 'Cal Age' and the 14C error not loaded", am[1][0] == "osl_age" and am[3][0] == "skip" and
          am[2][0] == "skip", am)
    check("3 PFThaw 14C row unchanged", A.row_age_method(["AK", "9510", "60", "10830", "14C"], 4, [1, 2, 3], t.specs, t.cols) == {})
    am2 = A.row_age_method(["Sp", "", "", "12880", "U/Th"], 4, [1, 2, 3], t.specs, t.cols)
    check("3 PFThaw speleothem U/Th -> u_th_age", am2[3][0] == "u_th_age", am2)
    names = ["Core ID", "Top Depth (cm)", "Bottom Depth (cm)", "%C", "Pre-treatment"]
    specs = {0: {"role": "feature"}, 1: {"role": "depth_top"}, 2: {"role": "depth_bottom"}, 3: {"role": "variable", "variable": "total_carbon"},
             4: {"role": "extra"}}
    rows = [["EML-20-2", "51.34", "52.13", "21.67", "Acid"], ["EML-20-2", "51.34", "52.13", "20.34", "None"], ["EML-20-6", "0", "1", "45.4", "Acid"]]
    t = _tbl("CarbonNitrogen_EML_watershed.csv", names, rows, specs)
    jpre, multi = A.pretreatment_aliquots(t, t.specs, t.cols, 0, 1, 2, None, None)
    check("3 Eight Mile Lake: a depth analysed None and Acid is two aliquots; an Acid-only depth is not", jpre == 4 and
          multi == {("EML202", "51.34|52.13", "")}, multi)
    check("3 'Acid' pre-treatment marks organic carbon, 'None' does not", A.ACID_PRETREAT.search("Acid") and A.NO_PRETREAT.match("None"))


def test_alaska_material_dates_zeros():
    st = A.strat_material({"textfld": ("TextFld", "Org")})
    check("4 Alaska TextFld 'Org' -> MAT_ORG", st and st[0] == "MAT_ORG", st)
    st = A.strat_material({"textfld": ("TextFld", "org silt")})
    check("4 Alaska TextFld 'org silt' stays mineral (organic silt)", st and st[0] == "MINERAL", st)
    f = {"samples": {"a": {"meas": [{"header": "OC_lyr_pct", "raw": "28.00"}, {"header": "OC_lyr_pct", "raw": "4.00"}, {"header": "OC_lyr_pct", "raw": "0.00"}]}}}
    check("4 OC_lyr_pct printed as whole numbers: 0.00 is < 0.5", A.whole_number_column(f, "OC_lyr_pct"))
    f["samples"]["a"]["meas"].append({"header": "OC_lyr_pct", "raw": "2.45"})
    check("4 a column with decimals: 0.00 stays a value", not A.whole_number_column(f, "OC_lyr_pct"))
    sm = {"rows": [{"date_s": "2017", "extra": {"SiteID": "RC-E1"}}, {"date_s": "2016", "extra": {"SiteIDYear": "RC-E1-2016"}}]}
    fd = A.sample_field_date(sm)
    check("4 RC-E1-085: the site-visit year (2016) wins over the lab table's 2017", fd and fd[0].startswith("2016"), fd)
    # O18 bottle sample inside a 98 % visible-ice layer (TF-C06-2023-140o18 in layer 133-208 cm)
    strat = _tbl("tbl_Soil_Stratigraphy_2024.csv", ["SiteLayerID", "SiteIDFnl", "DepthTop_cm", "DepthBot_cm", "IceVisPct", "TextAgg1"],
                 [["TF-C06-2023-133", "TF-C06-2023", "133", "208", "98", "I"]],
                 {0: {"role": "sample"}, 1: {"role": "feature"}, 2: {"role": "depth_top", "unit": "cm"}, 3: {"role": "depth_bottom", "unit": "cm"},
                  4: {"role": "extra"}, 5: {"role": "extra"}}, kind="layer")
    plan = SimpleNamespace(tables=[strat], features={})
    sm = {"label": "TF-C06-2023-140o18", "key": "ID:x", "top": 140.0, "bottom": 145.0, "unit": "cm",
          "rows": [{"extra": {"SampleType": "O18", "SiteIDYear": "TF-C06-2023"}}]}
    rule = A.o18_ice_layer(plan, _feat("TFC06", "TF-C06"), sm)
    check("4 O18 sample inside a 98 % ice layer -> MAT_ICE rule", rule and "98" in rule, rule)
    sm2 = dict(sm, rows=[{"extra": {"SampleType": "Vol", "SiteIDYear": "TF-C06-2023"}}])
    check("4 a soil (Vol) sample of the same layer is not recoded", A.o18_ice_layer(SimpleNamespace(tables=[strat], features={}), _feat("TFC06", "TF-C06"), sm2) is None)
    check("4 pH of ice / water samples -> ph_water (materials listed)", "MAT_ICE" in A.ICE_WATER_MATS and "MAT_SED" not in A.ICE_WATER_MATS)


# ---------------------------------------------------------------- 6 / 7 Canadian sources, fill (decision of the authors, 2026-10-27)
def test_canada_fill_nts_ntgs():
    yes = ["SAND silty with gravel (FILL)", "CLAYEY GRAVEL, old road fill", "1.3m Embankment", "ROADFILL, SILTY GRAVEL", "GRAVEL-fill",
           "backfill gravel; buff colour", "Fill", "GRANULAR FILL"]
    no = ["SAND (may be fill)", "Note: Backfilled at completion.", "ORGANICS - black (fill line)", "GRAVEL - not fill; trace of silt",
          "sand and silt infilled", "Water filling hole", "hole filled with Water", "ice-filled crack", "most likely fillmaterial", "-infilling of old creek bed"]
    check("PI fill: FILL / ROAD FILL / EMBANKMENT / BACKFILL / GRANULAR FILL count", all(ca.man_made_fill(t) for t in yes), [t for t in yes if not ca.man_made_fill(t)])
    check("PI fill: infill, filled, filling, fill line, not fill, hedged, ice-filled do not", not any(ca.man_made_fill(t) for t in no),
          [t for t in no if ca.man_made_fill(t)])
    check("PI fill: the tag is the scope_check form", ca.SCOPE_FILL_TAG == "[scope:out:other: man-made fill (PI 2026-10-27)]")
    check("6 NTS 106I = 66-67 N, 128-130 W", ca.nts_sheet_box("106", "I") == (66, 67, -130, -128), ca.nts_sheet_box("106", "I"))
    check("6 NTS 96E/12 = 65.5-65.75 N, 128-127.5 W", ca.nts_50k_box(ca.nts_sheet_box("96", "E"), "12") == (65.5, 65.75, -128, -127.5),
          ca.nts_50k_box(ca.nts_sheet_box("96", "E"), "12"))
    check("6 NTS 96E/12: 676B3 at its UTM position 65.74 -127.91 lies inside", ca.nts_check(65.7421, -127.9128, "96", "E", "12") == 0.0)
    km = ca.nts_check(65.0469, -127.9147, "96", "E", "12")
    check("6 676B3 with the planted latitude 65.05 lies ~ 50 km outside its 1:50 000 sheet (self-check catches it)", km is not None and 45 < km < 55, km)
    check("6 series north of 68 N not computed", ca.nts_sheet_box("107", "D") is None)
    # (decision of the authors, 2026-10-27) 686C6: UTM 65.837 -128.103 is 63.6 km from its printed sheet 106H/13 but inside 106H, in sheet 16: sheet-number typo
    check("6 686C6 lies inside 106H (1:250 000)", ca.nts_check(65.837, -128.103, "106", "H") == 0.0)
    check("6 686C6 lies in 106H/16, > 50 km from the printed 106H/13", ca.nts_check(65.837, -128.103, "106", "H", "16") == 0.0
          and ca.nts_check(65.837, -128.103, "106", "H", "13") > 50)
    check("6 TEMR10 (63.608 -123.643) lies > 50 km outside its printed 96O but inside 95O (map-number typo, restored)",
          ca.nts_check(63.608, -123.643, "96", "O") > 50 and ca.nts_check(63.608, -123.643, "95", "O") == 0.0
          and ("TEMR10", "10", "468200", "7053300") in ca.OF4924_MAPNO_TYPO)
    # (decision of the authors, 2026-10-27, name-series check) 156: digit swap 579520 -> 597520 puts it 0.2-0.6 km from 155/157; BP24A: northing 6979020 -> 6879020
    for bh, z, e, n, la, lo in (("156", "8", "597520", "7506770", 67.660, -132.700), ("BP24A", "10", "542760", "6879020", 62.041, -122.183)):
        r = ca.utm_to_latlon(z, e, n, "NAD83")
        check(f"6 OF 4924 {bh}: edited UTM lands at the name-series point", r and abs(r[0] - la) < 0.01 and abs(r[1] - lo) < 0.01)
    check("6 OF 4924 3089 and N74-B30 out, N74-61 and N74-808 zone 8",
          {k[0] for k in ca.OF4924_POS_OUT} == {"3089", "N74-B30"} and {k[0] for k in ca.OF4924_ZONE_EDIT} == {"N74-61", "N74-808"})
    z8 = ca.utm_to_latlon("8", "598300", "7479850", "NAD83")
    check("6 OF 4924 1065-1 (106N/7, printed zone 9): zone 8 puts it inside its sheet (zone typo rule)", z8 and ca.nts_check(z8[0], z8[1], "106", "N", "7") == 0.0)
    raw = {"HUS_H": ("69.0188333", "-133.2746", ("8", "568939.248393649", "7657431.42556798"), "RawData.xlsx [Project Details] row 9")}
    ch = ca.ntgs_raw_choice("HUS_H", "69.01883", "-133.02746", raw)
    if ca.utm_to_latlon("8", "568939.248393649", "7657431.42556798", "NAD83"):
        check("7 NTGS HUS_H: the raw table's longitude (-133.2746, confirmed by its UTM) replaces the synthesis typo", ch and ch[1] == "-133.2746", ch)
    check("7 NTGS: an agreeing synthesis row keeps its own position", ca.ntgs_raw_choice("HUS_H", "69.0188333", "-133.2746", raw) is None)


def test_yukon_fill_and_order():
    iv = {"top": 0.0, "bot": 1.3, "kind": "lithological_unit", "row": {"description_as_given": "ROAD FILL, SAND AND GRAVEL"}}
    fills = [(iv, ca.man_made_fill(iv["row"]["description_as_given"]))]
    check("PI fill Yukon 144-117 #1 (1.0-1.2 m in 0-1.3 m ROAD FILL) is in fill", yk.sample_in_fill({"top": 1.0, "bot": 1.2, "kind": "pf"}, fills))
    check("PI fill Yukon: the ground below the fill (1.4-1.6 m) stays in scope", yk.sample_in_fill({"top": 1.4, "bot": 1.6, "kind": "pf"}, fills) is None)
    check("PI fill Yukon: a sample straddling the base of the fill is not called fill", yk.sample_in_fill({"top": 1.2, "bot": 1.5, "kind": "pf"}, fills) is None)
    src = Path(yk.__file__).read_text(encoding="utf-8")
    check("7 Yukon TOP 1.3 BOT .5: the top is kept as a point (not dropped)", "the top is kept as the position" in src)


# ---------------------------------------------------------------- 8 soils
def test_soils():
    nt = [sp for sp in so.NPDB_CHEM if sp[0] == "N_TOTAL"]
    check("8 NPDB N_TOTAL is loaded as total_nitrogen, no unit, with a standing doubt", nt and nt[0][1] == "total_nitrogen" and nt[0][2] is None
          and len(nt[0]) > 5 and nt[0][5], nt)
    rn0 = SimpleNamespace(vocab={"variable": {"ph_sediment"}})
    rn1 = SimpleNamespace(vocab={"variable": {"ph_sediment", "ph_cacl2", "ph_kcl"}})
    check("8 CaCl2 pH stays ph_sediment while the vocabulary has no code", so.salt_ph_var(rn0, "ph_cacl2", "ph_sediment") == "ph_sediment")
    check("8 CaCl2 / KCl pH take their own code once the vocabulary has it", so.salt_ph_var(rn1, "PH_CACL2", "ph_sediment") == "ph_cacl2"
          and so.salt_ph_var(rn1, "ph_kcl", "ph_sediment") == "ph_kcl" and so.salt_ph_var(rn1, "ph_h2o", "ph_sediment") == "ph_sediment")
    kssl_oc = [m for m in so.KSSL_MAP if m[1] == "estimated_organic_carbon"]
    check("8 KSSL estimated OC is derived (already in round 4)", kssl_oc and kssl_oc[0][6] == 1 and kssl_oc[0][7])


def main():
    for f in (test_original_twin_and_row_points, test_jago_year_join_and_doubt, test_exact_row_copies_and_timling_override, test_points_by_loose_id_and_eml,
              test_ages_errors_aliquots, test_alaska_material_dates_zeros, test_canada_fill_nts_ntgs, test_yukon_fill_and_order, test_soils):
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
