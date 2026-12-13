"""Tests of the round-6 fixes (R6 2026-10-29, group R: repositories) in hpc/repos_adc.py (Alaska soils negated organic words, peat layers by depth,
low dry density, dated macro-remains, Ludwig 'Phase', Gunther plots and total carbon, Jago integer densities, Beilman MRB13 dry density, Healy
age-model rows, Marshall 14C age, PFThaw region ids), hpc/yukon_adapter.py (point records, seasonal frost, MOISTURE 999.9), hpc/canada_adapter.py
(PIN > 100 %, NTGS 'ICE and SILT'), hpc/compilations_adapter.py (PermHg Schuster_2018 pairs, Palmtag rotated water loss, LOI qualifier) and
hpc/soils_adapter.py (NPDB position reference, N_TOTAL 9). Synthetic rows taken from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_r6_repos.py        (PSDB and DATA default to the project root / a temp folder)
"""
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r6_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402
import yukon_adapter as yk  # noqa: E402
import canada_adapter as ca  # noqa: E402
import compilations_adapter as co  # noqa: E402
import soils_adapter as so  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    assert ok, name
    return ok


def _tbl(fname, names, rows, specs, kind="sample", pkg=None):
    t = SimpleNamespace(fname=fname, sheet=None, label=fname, key=f"pkg/{fname}", kind=kind, reason=None, specs=specs, ov={},
                        layout={"names": names}, data_rows=list(enumerate(rows)), rows=rows, pkg=pkg)
    t.cols = []
    for j, n in enumerate(names):
        nums = [A.fnumber(A.cell(r, j)) for r in rows if A.fnumber(A.cell(r, j)) is not None]
        t.cols.append({"index": j, "name": n, "n_numeric": len(nums), "vmin": min(nums, default=None)})
    return t


class _Pkg:
    def __init__(self, dirname="doi_10.18739_A27P8TG0G", title="Alaska Permafrost Soils Database permafrost cryostratigraphy", methods=""):
        self.dirname = dirname
        self.ctxd = {"title": title, "keywords": "permafrost", "abstract": ""}
        self.eml = {"methods": methods}


def _m(var, raw="1", unit="%", header=None, tbl=None, i=0, j=0):
    return {"var": var, "raw": raw, "unit": unit, "header": header or var, "tbl": tbl, "i": i, "j": j}


def _sm(label, meas, extra=None, strat=None, **kw):
    d = {"label": label, "sample_type": None, "meas": meas, "rows": [{"extra": extra or {}}], "strat": strat, "unit": "cm", "top": None,
         "bottom": None, "value": None}
    d.update(kw)
    return d


# ---------------------------------------------------------------- ADC material
def test_negated_organic_words():
    pkg, f = _Pkg("doi_10.18739_A2H12V928", "Kanevskiy permafrost cryostratigraphy"), {"label": "B1-CHRONO-CPW-7"}
    no_peat = {"Cryostratigraphic units / soils": "IL-WD (QSP?): Ice-rich silt, no peat inclusions; ataxitic cryostructure"}
    mat, rule, _ = A.sample_material(pkg, _sm("B1-CHRONO-CPW-7 191-199", [_m("water_content_gravimetric_dry", "60")], no_peat), f)
    check("1a 'no peat inclusions' is no organic hint (repository_268)", mat != "MAT_ORG", (mat, rule))
    peat = {"Cryostratigraphic units / soils": "IL-PD: Same silt, with peat inclusions (~30%)"}
    mat, _r, _ = A.sample_material(pkg, _sm("B1-CHRONO-CPW-7 50-60", [_m("water_content_gravimetric_dry", "141")], peat), f)
    check("1a 'with peat inclusions' keeps the organic hint", mat == "MAT_ORG", mat)
    check("1a NEGATED_ORGANIC strips 'without organics' / 'non-organic'",
          not A.ORGANIC_HINT.search(A.NEGATED_ORGANIC.sub(" ", "silt without organics, non-organic clay")))


def test_strat_layer_by_depth():
    names = ["SiteID", "SampleIDFnl", "DepthTop_cm", "DepthBot_cm", "IceVisPct", "TextFld", "TextAgg1", "TextAgg2", "HrznFnl"]
    specs = {0: {"role": "feature"}, 1: {"role": "sample"}, 2: {"role": "depth_top", "unit": "cm"}, 3: {"role": "depth_bottom", "unit": "cm"},
             **{j: {"role": "extra"} for j in range(4, 9)}}
    rows = [["WTCR-U2", "WTCR-U2-015-2011", "0", "15", "0", "pt", "PT", "O", "Oi"],
            ["WTCR-U2", "WTCR-U2-030-2011", "15", "30", "0", "sil", "SL", "M", "Bw"]]
    t = _tbl("tbl_Soil_Stratigraphy_2024.csv", names, rows, specs)
    plan = SimpleNamespace(tables=[t], strat_by_id={})
    f = {"key": "WTCRU2", "label": "WTCR-U2"}
    sm = _sm("WTCR-U2-2011-010", [_m("dry_bulk_density", "0.01", "g/cm3")], {"SiteID": "WTCR-U2"}, top=5.0, bottom=10.0)
    st = A.strat_of_sample(plan, sm, f)
    check("1b lab sample 5-10 cm inside the peat layer 0-15 cm (PT, Oi) -> MAT_ORG (repository_414)", st and st[0] == "MAT_ORG", st)
    sm2 = _sm("WTCR-U2-2011-020", [_m("dry_bulk_density", "1.2", "g/cm3")], {"SiteID": "WTCR-U2"}, top=18.0, bottom=22.0)
    check("1b a sample inside a mineral layer gets no layer material", A.strat_of_sample(plan, sm2, f) is None)
    sm3 = _sm("WTCR-U2-2011-012", [], {"SiteID": "WTCR-U2"}, top=10.0, bottom=20.0)
    check("1b a sample across two layers gets none", A.strat_of_sample(plan, sm3, f) is None)
    check("1b without the feature the old behaviour holds", A.strat_of_sample(plan, sm) is None)


def test_low_density_organic():
    pkg, f = _Pkg(), {"label": "WTCR-U2"}
    mat, rule, _ = A.sample_material(pkg, _sm("WTCR-U2-2011-010", [_m("dry_bulk_density", "0.01", "g/cm3"),
                                                                     _m("ice_content_volumetric", "18.65")]), f, "frozen status as given: FrozenStatus=U")
    check("1b dry density 0.01 g/cm3, not ice-rich -> MAT_ORG", mat == "MAT_ORG", (mat, rule))
    mat, rule, _ = A.sample_material(pkg, _sm("BSC11-165v", [_m("dry_bulk_density", "0.02", "g/cm3"), _m("ice_content_volumetric", "99.88")]), f)
    check("1b dry density 0.02 at 99.9 % ice (ice lens) stays not organic", mat != "MAT_ORG", (mat, rule))
    other = _Pkg("doi_10.18739_A2XXXXXXX", "Some soil study")
    mat, _r, _ = A.sample_material(other, _sm("X-1", [_m("dry_bulk_density", "0.05", "g/cm3")]), f)
    check("1b the density rule is limited to the Alaska soils packages", mat == "MAT_SED", mat)


def test_dated_remains():
    pkg, f = _Pkg("doi_10.18739_A21V5BG5T"), {"label": "BSC47"}
    sm = _sm("BSC47-100r", [_m("radiocarbon_age", "9560", "yr"), _m("d13c_toc", "-23.8", "permil")], {"Kind": "OC", "Description": "dead roots"})
    mat, rule, given = A.sample_material(pkg, sm, f)
    check("1c 14C row 'dead roots' -> MAT_REMAINS (repository_329)", mat == "MAT_REMAINS", (mat, rule))
    sm = _sm("194.1.1", [_m("radiocarbon_age", "7723", "yr"), _m("calibrated_age", "8493", "cal yr BP")],
             {"Material type and number of fragments dated": "multiple charcoal"})
    check("7 Marshall 'multiple charcoal' -> MAT_REMAINS (repository_285)", A.sample_material(pkg, sm, f)[0] == "MAT_REMAINS")
    sm = _sm("AUTC-3-540", [_m("radiocarbon_age", "32100", "yr")], {"Type": "Sediment Organic carbon", "Description": "organic-rich silt (loess)"})
    check("1c bulk sediment date is not macro-remains", A.sample_material(pkg, sm, f)[0] != "MAT_REMAINS")
    sm = _sm("S-1", [_m("radiocarbon_age", "500", "yr"), _m("total_nitrogen", "0.3")], {"Description": "roots"})
    check("1c a soil sample with a date and soil chemistry is not the dated fraction", A.sample_material(pkg, sm, f)[0] != "MAT_REMAINS")


def test_carbon_and_phase():
    pkg, f = _Pkg("doi_10.18739_A2PR7MW35", "South Baffin Island soil carbon"), {"label": "17 wet meadow"}
    mat, rule, _ = A.sample_material(pkg, _sm("17 wet meadow 16-18", [_m("total_carbon", "42.32"), _m("total_nitrogen", "0.95")]), f)
    check("3 Gunther %C 42.3 (TC, no carbonate) -> MAT_ORG (repository_259)", mat == "MAT_ORG", (mat, rule))
    mat, _r, _ = A.sample_material(pkg, _sm("17 wet meadow 22-24", [_m("total_carbon", "8.95")]), f)
    check("3 %C 8.95 stays MAT_SED", mat == "MAT_SED")
    mat, _r, _ = A.sample_material(pkg, _sm("x", [_m("total_carbon", "13"), _m("calcium_carbonate", "90")]), f)
    check("3 TC with carbonate reported does not decide", mat == "MAT_SED")
    mat, _r, _ = A.sample_material(pkg, _sm("x", [_m("total_carbon", "40"), _m("total_organic_carbon", "5")]), f)
    check("3 a measured TOC < 12 wins over TC", mat == "MAT_SED")
    mat, _r, _ = A.sample_material(_Pkg("doi_10.18739_A2GX44W4K", "Other soils"), _sm("x", [_m("total_carbon", "40")]), f)
    check("3 TC decides in every ADC package (PI 2026-10-29)", mat == "MAT_ORG")
    mat, _r, _ = A.sample_material(_Pkg("doi_10.18739_A2GX44W4K", "Other soils"), _sm("x", [_m("total_organic_carbon", "30")]), f)
    check("3 a measured TOC >= 12 decides in any package (as corrections.material_oc)", mat == "MAT_ORG")
    st, txt = A.frozen_of([{"extra": {"Phase": "Thawed"}}])
    check("2 Ludwig 'Phase' Thawed -> unfrozen (repository_355)", st == "unfrozen" and txt == "Phase=Thawed", (st, txt))
    check("2 'Phase' Frozen -> frozen", A.frozen_of([{"extra": {"Phase": "Frozen"}}])[0] == "frozen")
    check("2 'Phase 1' of a project is no frost status", A.frozen_of([{"extra": {"Phase": "Phase 1"}}]) == (None, None))
    check("2 'Phase' F (one letter) is not read", A.frozen_of([{"extra": {"Phase": "F"}}]) == (None, None))
    ykd = _Pkg("doi_10.18739_A2TQ5RD9K", "Yukon-Kuskokwim Delta permafrost soils")
    sm = _sm("3_2-0_0-18_2017-02-15", [_m("water_content_gravimetric_dry", "5.06", "g/g"), _m("loss_on_ignition", "85.5"),
                                        _m("dry_bulk_density", "0.10", "g/cm3")], {"Phase": "Thawed", "Horizon_A": "F"})
    mat, rule, _ = A.sample_material(ykd, sm, {"label": "3"}, "frozen status as given: Phase=Thawed")
    check("2 thawed fibric layer, SOM 85.5 % -> MAT_ORG, not 'bulk frozen'", mat == "MAT_ORG", (mat, rule))


# ---------------------------------------------------------------- ADC columns
def test_column_rules():
    names = ["Core ID", "ACE Lab ID", "Top Depth (cm)", "14C age", "±", "Median age (cal yr BP)"]
    rows = [["EML20-6", "205.1.1", "5", "-2468", "14", "-20"], ["EML20-1", "194.1.1", "66", "7723", "21", "8493"]]
    specs = {0: {"role": "feature"}, 1: {"role": "sample"}, 2: {"role": "depth_top", "unit": "cm"}, 3: {"role": "extra", "unit": "dimensionless"},
             4: {"role": "extra", "unit": "dimensionless"}, 5: {"role": "variable", "variable": "calibrated_age", "unit": "cal yr BP"}}
    t = _tbl("Radiocarbon_EML_watershed.csv", names, rows, specs)
    A.c14_age_columns(t)
    A.age_error_columns(t)
    check("7 Marshall '14C age' (EML unit dimensionless) -> radiocarbon_age in yr", t.specs[3].get("variable") == "radiocarbon_age"
          and t.specs[3]["unit"] == "yr", t.specs[3])
    check("7 its '±' -> radiocarbon_age_error", t.specs[4].get("variable") == "radiocarbon_age_error", t.specs[4])
    t2 = _tbl("x.csv", ["14C age"], [["100"]], {0: {"role": "extra", "unit": "months"}})
    A.c14_age_columns(t2)
    check("7 a 14C-age column with another stated unit is left alone", t2.specs[0]["role"] == "extra")
    pkg = _Pkg("doi_10.18739_A2HD7NS94", "Beilman MRB13 peat", methods="Bulk_density_method: 1-5cc known-volume subsamples, dried 95C "
                                                                      "Organic_matter_method: loss-on-ignition, 550C, 4hr")
    t3 = _tbl("MRB13_03_Beretta.csv", ["bulk_density_g_cm-3"], [["0.02"]], {0: {"role": "variable", "variable": "bulk_density_unspecified",
                                                                                   "unit": "g/cm3"}}, pkg=pkg)
    A.bd_basis_from_methods(t3)
    check("5 Beilman 'dried 95C' -> dry_bulk_density (repository_378/495)", t3.specs[0]["variable"] == "dry_bulk_density", t3.specs[0])
    t4 = _tbl("x.csv", ["bd"], [["1.2"]], {0: {"role": "variable", "variable": "bulk_density_unspecified"}}, pkg=_Pkg(methods="field cores"))
    A.bd_basis_from_methods(t4)
    check("5 without a drying method the basis stays unspecified", t4.specs[0]["variable"] == "bulk_density_unspecified")
    jago = _tbl("Jago_Soils_data_archive_2022.csv", ["DensDry_gcm3"], [[x] for x in ["0", "1", "1", "2", "1", "0", "1", "1", "1", "1", "1"]],
                {0: {"role": "variable", "variable": "dry_bulk_density"}})
    check("4 Jago DensDry only 0/1/2 -> whole-number density column (repository_369)", A.whole_density_column(jago, 0))
    real = _tbl("x.csv", ["DensDry_gcm3"], [[x] for x in ["0.53", "1", "1.2", "2", "1", "0.9", "1", "1", "1", "1", "1"]], {0: {"role": "variable"}})
    check("4 a density column with decimals is not flagged", not A.whole_density_column(real, 0))


# ---------------------------------------------------------------- ADC features
def test_region_ids_split_across_tables():
    sp = {0: {"role": "feature"}, 1: {"role": "lat"}, 2: {"role": "lon"}, 3: {"role": "variable", "variable": "radiocarbon_age"}}
    tk = _tbl("PFThaw_DB_Thermokarst.csv", ["Location", "Lat", "Long", "Age"],
              [["Alaska, USA", "70.328", "-161.017", "8460"], ["Alaska, USA", "66.461", "-164.139", "230"], ["Alaska, USA", "", "", "8110"]], sp)
    gm = _tbl("PFThaw_DB_Geomorph.csv", ["Location", "Lat", "Long", "Age"], [["Alaska, USA", "69.85", "-154.85", "9510"]], sp)
    got = A.row_point_features([tk, gm])
    k = A.norm_id("Alaska, USA")
    check("12 PFThaw 'Alaska, USA' in two tables: split per row point in both (per_source_714)",
          k in got.get(tk.key, {}) and k in got.get(gm.key, {}) and len(got[tk.key][k]) == 3, got)
    ft = _tbl("sites.csv", ["Location", "x"], [["Alaska, USA", "1"]], {0: {"role": "feature"}, 1: {"role": "extra"}}, kind="feature")
    tk2 = _tbl("t.csv", ["Location", "Lat", "Long", "Age"], [["Alaska, USA", "70.3", "-161.0", "1"], ["Alaska, USA", "66.4", "-164.1", "2"]], sp)
    got2 = A.row_point_features([tk2, ft])
    check("12 not split when a feature table without points names the id", k not in got2.get(tk2.key, {}), got2)


def test_gunther_plots():
    fspec = {0: {"role": "feature"}, 1: {"role": "extra"}, 2: {"role": "lat"}, 3: {"role": "lon"}}
    meta = _tbl("Metadata.csv", ["Site name", "Vegetation Type", "Latitude", "Longitude"],
                [["14", "polar desert", "63.81255", "-69.04280"], ["14", "mesic tundra", "68.81258", "-69.04352"],
                 ["14", "wet meadow", "63.81182", "-69.04582"], ["17", "polar desert", "63.78514", "-69.77867"],
                 ["17", "mesic tundra", "63.78515", "-69.77872"], ["17", "wet meadow", "63.78471", "-69.77858"]], fspec, kind="feature")
    geo = _tbl("Geochemistry_Data.csv", ["Site name", "Vegetation Type", "Sample Depth (cm)", "% C"],
               [["17", "wet meadow", "16-18", "42.32"], ["14", "mesic", "0-5", "41.76"]],
               {0: {"role": "feature"}, 1: {"role": "extra"}, 2: {"role": "depth"}, 3: {"role": "variable", "variable": "total_carbon"}})
    out = A.plot_columns([meta, geo])
    check("3 Gunther: 'Vegetation Type' keys the features with the site (repository_259)", getattr(geo, "plot_col", None) == 1
          and getattr(meta, "plot_col", None) == 1, out)
    check("3 the sample table's 'mesic' is the site table's 'mesic tundra'", geo.plot_map.get("mesic") == "mesic tundra", geo.plot_map)
    doubt = getattr(meta, "plot_doubts", {}).get(A.norm_id("14 mesic tundra"), "")
    check("3 the 68.81 latitude typo of site 14 (Metadata row 44) is noted", "typo" in doubt and "556 km" in doubt, doubt)
    check("3 no doubt on the plots that agree", A.norm_id("17 wet meadow") not in meta.plot_doubts)


def test_healy_age_model_rows():
    am = _tbl("AgeModels.csv", ["Site ID", "Depth (cm)", "Med Age (yr)"], [["HLY21-5", "174", "7000"], ["HLY21-5", "175", "7171"]],
              {0: {"role": "feature"}, 1: {"role": "depth", "unit": "cm"}, 2: {"role": "extra"}}, kind="feature")
    am.cols[1]["unit_hdr"] = "cm"
    f = {"samples": {"D:175": {"unit": "cm", "value": 175.0, "top": None, "bottom": None}}, "smp_ids": {"D:175": "smp:X"}}
    sk, d = A.attr_row_sample(f, {"tbl": am, "i": 1})
    check("6 Healy AgeModels row at 175 cm -> the sample at 175 cm (repository_433)", sk == "D:175" and d == 175.0, (sk, d))
    sk, d = A.attr_row_sample(f, {"tbl": am, "i": 0})
    check("6 the row at 174 cm stays on the feature", sk is None and d == 174.0, (sk, d))
    f["xmerge"] = {"smp:X": "smp:OTHER"}
    check("6 a merged sample is not a target", A.attr_row_sample(f, {"tbl": am, "i": 1})[0] is None)


# ---------------------------------------------------------------- Yukon
def test_yukon_point_records_and_seasonal():
    s_rng = {"existing": None, "top": 1.52, "bot": 1.83, "interval_id": None}
    s_pt = {"existing": None, "top": 2.0, "bot": None, "interval_id": None}
    pt = {"iid": "int:P", "top": 1.6, "bot": 1.6, "state": "frozen", "kind": "ice_description", "row": {"ice_description_as_given": "Vs 20%",
                                                                                                         "source_locator": "PF_PERMAFROST_DESC.CSV: row ID=81998"}}
    unit = {"iid": "int:U", "top": 1.9, "bot": 3.0, "state": "unfrozen", "kind": "lithological_unit", "row": {}}
    stats = Counter()
    yk.Loader.link_samples([s_rng, s_pt], [pt, unit], stats)
    check("8 point record 'Vs 20%' at 1.6 m inside sample 1.52-1.83 m gives its state (repository_334)", s_rng.get("state_iv") == "int:P"
          and s_rng["interval_id"] is None, s_rng)
    check("8 a sample known by one depth (2.0 m) links to the interval that contains it", s_pt["interval_id"] == "int:U", s_pt)
    st, given = yk.sample_frozen_state(pt)
    check("8 state of the point record: frozen, as given 'Vs 20%'", st == "frozen" and "Vs 20%" in given, (st, given))
    seas = {"state": "frozen", "row": {"description_as_given": "SILT (ML), brown, frozen (seasonal)", "source_locator": "PF_SOIL_DESC.CSV: row ID=1"}}
    st, given = yk.sample_frozen_state(seas)
    check("8 'frozen (seasonal)' is not plain frozen; the qualifier is kept (repository_397)", st == "unknown" and given.startswith("seasonal frost:")
          and "frozen (seasonal)" in given, (st, given))
    check("8 'seasonally frozen' too", yk.sample_frozen_state({"state": "frozen", "row": {"description_as_given": "SILT, seasonally frozen"}})[0]
          == "unknown")
    check("8 plain 'frozen' unchanged", yk.sample_frozen_state({"state": "frozen", "row": {"description_as_given": "SILT (ML), frozen"}})[0] == "frozen")
    check("8 MOISTURE 999.9 is a no-data code", "999.9" in yk.NO_DATA_CODES["MOISTURE"])


# ---------------------------------------------------------------- Canada
def test_pin_and_ntgs():
    got = ca.pin_gmc_dry_above_100("111.1", "OF 1234")
    check("10 PIN gmc 111.1 % without a basis -> water_content_gravimetric_dry (repository_302)", got and got[0] == "water_content_gravimetric_dry", got)
    check("10 PIN gmc 45 % stays unspecified", ca.pin_gmc_dry_above_100("45", "x") is None)
    rule = ("no USC on the sample record and no Appendix 2 interval; raw Soil Description 0.6-1.5 m 'ICE and SILT JW-SILT' contains the sample "
            "depth (SC 2026-10-27)")
    check("11 NTGS 'ICE and SILT' at 40 % moisture -> sediment (repository_434)", bool(ca.ntgs_ice_and_soil_sed(rule, 40.0)))
    check("11 'ICE and SILT' at 250 % moisture stays ice", ca.ntgs_ice_and_soil_sed(rule, 250.0) is None)
    pure = "no USC on the sample record and no Appendix 2 interval; raw Soil Description 1.0-2.0 m 'ICE' contains the sample depth"
    check("11 a pure 'ICE' unit ('Soil Description' in the rule text is no soil word) stays ice", ca.ntgs_ice_and_soil_sed(pure, 40.0) is None)


# ---------------------------------------------------------------- compilations
def test_permhg_pairs():
    base = {"Paper_code": "Schuster_2018", "Site_ID": "Nome_Creek", "Location_ID": "North_Slope", "Latitude": "65.3", "Longitude": "-147.5",
            "D_min": "-999", "D_max": "-999", "Bulk_den": "1", "LOI": "na", "SOC": "2.307", "STHg": "37.71", "VWC": "-999", "Horizon": "NA",
            "Soil_typ": "NA", "Date": "NA"}
    rows = [dict(base, Sample_ID="1", D_ave="57.9"), dict(base, Sample_ID="1", D_ave="59.4"),
            dict(base, Sample_ID="2", D_ave="59.6", STHg="44.72"), dict(base, Sample_ID="2", D_ave="60.8", STHg="44.72"),
            dict(base, Sample_ID="3", D_ave="61.1", STHg="43.2"), dict(base, Sample_ID="3", D_ave="62.4", STHg="50.0"),
            dict(base, Paper_code="Other_2020", Sample_ID="9", D_ave="1"), dict(base, Paper_code="Other_2020", Sample_ID="9", D_ave="2")]
    miss = lambda v: (v or "").strip() in co.PERMHG_MISSING
    first, second = co.permhg_dave_pairs(rows, miss)
    check("13 Schuster_2018 Sample_ID 1: rows 1 + 2 = one sample 57.9-59.4 cm (repository_382)", first.get(1) == (57.9, 59.4, 2) and second.get(2) == 1,
          (first, second))
    check("13 Sample_ID 2 paired too", first.get(3) == (59.6, 60.8, 4))
    check("13 a pair whose values differ stays two samples", 5 not in first and 6 not in second)
    check("13 other papers untouched", 7 not in first and 8 not in second)


def test_palmtag_rotation_and_loi():
    def arow(wl):
        r = [""] * 40
        r[co.PALM_ADD_COLS["wl105"][0]] = wl
        return r
    items = [(1, {"Sample name with depth": "NA T 2-8 0-1 OL2", "Water loss after drying": "69.68"}, arow("67.5")),
             (2, {"Sample name with depth": "NA T 2-8 0-3,5", "Water loss after drying": "67.5"}, arow("23.74")),
             (3, {"Sample name with depth": "NA T 2-8 0-6 OL1", "Water loss after drying": "23.74"}, arow("69.68")),
             (4, {"Sample name with depth": "AK T1-8 12-16", "Water loss after drying": "7.909108641"}, arow("7.91")),
             (5, {"Sample name with depth": "AK T1-8 16-21", "Water loss after drying": "12.0"}, arow("13.0"))]
    rot = co.palm_wl_rotated(items)
    check("16 NA T 2-8: water loss rotated among the pedon's rows (repository_456)", ("NA", "T", "2", "8") in rot, rot)
    check("16 a pedon with one differing row is not a rotation", ("AK", "T", "1", "8") not in rot, rot)
    co.PALM_WL_ROTATED.clear()
    co.PALM_WL_ROTATED.update(rot)
    fix = co.palm_na_fix("NA T 2-8 0-3,5", items[1][1], items[1][2], [])
    check("16 the additional-data value of the sample replaces the rotated one", fix.get("Water loss after drying", (None,))[0] == "23.74", fix)
    co.PALM_WL_ROTATED.clear()


def test_soils_npdb():
    check("14 NPDB position reference constants name the mineral top and the ground surface",
          "mineral" in so.NPDB_REF_MINERAL and "ground surface" in so.NPDB_REF_GROUND)
    b = SimpleNamespace(rows=[], add=lambda t, row: b.rows.append((t, row)) or True)
    so.add_depth(b, "src:x", sample_id="smp:1", top=0, bottom=5, reference=so.NPDB_REF_MINERAL)
    check("14 add_depth writes position.reference", b.rows and b.rows[0][1]["reference"] == so.NPDB_REF_MINERAL, b.rows)
    check("14 N_TOTAL 9 is the fill value noted", so.NPDB_N_FILL == 9.0)


if __name__ == "__main__":
    for n, fn in sorted(globals().items()):
        if n.startswith("test_") and callable(fn):
            try:
                fn()
            except AssertionError:
                pass
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)
