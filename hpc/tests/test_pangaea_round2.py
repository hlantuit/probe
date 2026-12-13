"""Round-2 audit fixes of hpc/pangaea_adapter.py, tested on the real PANGAEA tables (harvest_databases/raw/pangaea/<id>/data.tab).

Each test builds one dataset's bundle with build_bundle() (no database is written: the vocabulary comes from a throw-away
database in a temporary folder) or calls the column / row rules directly, and checks the fault of the round-2 fix list
named in its docstring.

    python -m pytest hpc/tests/test_pangaea_round2.py      (or: python -B hpc/tests/test_pangaea_round2.py)

PSDB defaults to the project root (laptop); DATA to a temporary folder. Datasets missing locally are skipped.
"""
import functools
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.gettempdir())
sys.path.insert(0, str(ROOT / "hpc"))
import pangaea_adapter as pa  # noqa: E402
from gidb import loader  # noqa: E402

try:
    import pytest
    skip = pytest.skip
except ImportError:                       # plain-python run
    pytest = None

    class Skipped(Exception):
        pass

    def skip(msg):
        raise Skipped(msg)


@functools.lru_cache(maxsize=None)
def env():
    con = loader.create_db(Path(tempfile.mkdtemp()) / "vocab.gpkg")
    canon = dict(con.execute("SELECT code, canonical_unit FROM vocab_term WHERE slot='variable'").fetchall())
    con.close()
    mapping, rules = pa.load_mapping()
    return mapping, rules, canon


@functools.lru_cache(maxsize=None)
def bundle(pid):
    if not (pa.RAW / pid / "data.tab").exists():
        skip(f"PANGAEA {pid} not harvested here")
    mapping, rules, canon = env()
    unmapped, skipped = Counter(), Counter()
    b, _, _ = pa.build_bundle(pid, mapping, rules, canon, unmapped, skipped, {})
    return b, unmapped, skipped


def msr(pid, loc_part):
    return [m for m in bundle(pid)[0].get("measurement", []) if loc_part in m["source_locator"]]


def by_col(pid, loc):
    """measurements of exactly one column locator"""
    return [m for m in bundle(pid)[0].get("measurement", []) if m["source_locator"] == loc]


def skipped_reasons(pid, col):
    return [r for (p, c, r) in bundle(pid)[2] if c == col]


def samples(pid):
    return bundle(pid)[0].get("sample", [])


# --- 1. spread columns (R2-12, R2-97, R2-83) ---------------------------------------------------------------------
def test_spread_follows_the_column_before_it_965375():
    """R2-12/R2-83: Fe/Mn sd of dissolved values are dissolved; 'NO3 std dev' after [NO2]- is the (unloaded) NO2 sd"""
    fe = by_col("965375", 'column "Fe std dev [±]"')
    assert fe and {(m["variable_code"], m["statistic"]) for m in fe} == {("element_concentration_dissolved", "sd")}
    assert not by_col("965375", 'column "NO3 std dev [±]"')                 # first one: belongs to nitrite
    assert any("[NO2]-" in r for r in skipped_reasons("965375", "NO3 std dev [±]"))
    no3 = by_col("965375", 'column "NO3 std dev [±]" #2')
    assert no3 and {(m["variable_code"], m["statistic"]) for m in no3} == {("no3", "sd")}
    # one no3 sd per sample, not two
    assert max(Counter(m["sample_id"] for m in msr("965375", "NO3 std dev")).values()) == 1


def test_spread_is_sd_not_a_second_value_952469_868978():
    """R2-12/R2-97: F14C std dev -> f14c sd; 14C age error -> radiocarbon_age_error; a non-14C age's sd -> its age, sd"""
    f = by_col("952469", 'column "F14C std dev [±]"')
    assert f and {(m["variable_code"], m["statistic"]) for m in f} == {("f14c", "sd")}
    a = [m for m in msr("952469", "Age dated std dev") if m["variable_code"] != "radiocarbon_age_error"]
    assert not a
    s = [m for m in msr("868978", "Age dated std dev") if m["variable_code"] == "age_unspecified"]
    assert s and all(m["statistic"] == "sd" for m in s)


def test_spread_of_a_qualified_column_853625():
    """'Density, standard deviation' after 'Density, dry bulk' is the DBD sd; after 'Density, substance' it is not loaded"""
    d = by_col("853625", 'column "Density std dev [±] (mean bulk density (n=3))"')
    assert d and {(m["variable_code"], m["statistic"]) for m in d} == {("dry_bulk_density", "sd")}
    assert not msr("853625", "mean substance density in hor")


def test_standard_error_and_error_columns():
    """'F14C e [±]' (error) -> sd; 'Calendar age, standard error' -> se of the calendar age (945355)"""
    f = by_col("855102", 'column "F14C e [±]"')
    assert f and {m["statistic"] for m in f} == {"sd"} and {m["variable_code"] for m in f} == {"f14c"}
    c = by_col("945355", 'column "Cal age std e [±]"')
    assert c and {(m["variable_code"], m["statistic"]) for m in c} == {("calibrated_age", "se")}


# --- 2. 'Ice [%]' told apart by COMMENT (R2-42/57/70, R2-37) -----------------------------------------------------
def test_ice_content_by_comment():
    v = lambda pid, loc: {m["variable_code"] for m in by_col(pid, loc)}
    assert v("858646", 'column "Ice [%] (vol%)"') == {"ice_content_volumetric"}
    assert v("858646", 'column "Ice [%] (gravimetric wt%)"') == {"ice_content_gravimetric"}
    assert v("858646", 'column "Ice [%] (absolute wt%)"') == {"ice_content_gravimetric_wet"}   # R3 P3-04 (was unspecified)
    for pid in ("727662", "727676"):
        assert v(pid, 'column "Ice [%] (gravimetric)"') == {"ice_content_gravimetric"}
        assert v(pid, 'column "Ice [%] (absolute)"') == {"ice_content_gravimetric_wet"}   # R3 P3-04 (was unspecified)
    assert v("868912", 'column "Ice [%]"') == {"ice_content_volumetric"}          # COMMENT 'vol %' (R2-37)
    g = by_col("877880", 'column "Ice [%]"')                                     # comment only in the header block
    assert {m["variable_code"] for m in g} == {"ice_content_gravimetric"}
    assert all("COMMENT: The gravimetric ice content" in m["variable_as_given"] for m in g)


# --- 3. cumulative grain size (R2-41/R2-101) -----------------------------------------------------------------------
def test_cumulative_size_columns_are_differenced_877880():
    first = by_col("877880", 'column "<2 µm [%]"')
    assert first and all(m["is_derived"] == 0 for m in first)
    m = by_col("877880", 'column "20-2 µm [%]"')
    row1 = next(x for x in m if x["value_as_given"] == "46.4")                    # source row 1: 7.65, 46.4, 73.8 ...
    assert row1["is_derived"] == 1 and abs(row1["value_num"] - 38.75) < 1e-9
    assert "46.4" in row1["derivation"] and "7.65" in row1["derivation"]
    # per sample the classes now sum to ~100 (they summed to ~400)
    tot = Counter()
    for x in bundle("877880")[0]["measurement"]:
        if x["variable_code"] in ("clay_fraction", "grain_size_class_fraction") and x["value_num"] is not None:
            tot[x["sample_id"]] += x["value_num"]
    assert tot and all(abs(t - 100) < 1.5 for t in tot.values())


def test_cumulative_series_closing_column_877343_877882():
    gt = by_col("877343", 'column ">200 µm [%]"')
    assert gt and all(m["is_derived"] == 1 and m["value_as_given"] == "100" for m in gt)
    assert all(m["is_derived"] == 1 for m in by_col("877882", 'column "20-2 µm [%]"'))


def test_class_fractions_left_alone_945355():
    """non-cumulative phi classes (40.6, 40.8, 7.7 ...) are not differenced"""
    m = by_col("945355", 'column "1-0.5 mm [%]"')
    assert m and all(x["is_derived"] == 0 for x in m)


def test_second_toc_column_is_tic_877343():
    m = by_col("877343", 'column "TOC [%] (Carbon and nitrogen and sulfu...)" #2')
    assert m and {x["variable_code"] for x in m} == {"total_inorganic_carbon"}
    assert all("TC - TOC" in x["qc_note"] for x in m)
    assert {x["variable_code"] for x in by_col("877343", 'column "TOC [%] (Carbon and nitrogen and sulfu...)"')} == \
        {"total_organic_carbon"}


# --- 4. ion short name with a solid unit (R2-14) -------------------------------------------------------------------
def test_ion_name_with_solid_unit_is_an_element_922724():
    m = by_col("922724", 'column "Ca2+ [mg/kg]"')
    assert m and {x["variable_code"] for x in m} == {"element_concentration"}


# --- 5. per-row material (R2-84/26/27/72/76/33/37/69) ------------------------------------------------------------
def test_row_material_rules():
    rm = pa.row_material
    assert rm("massive pingo ice", "Comment 2 (continued)")[0] == "MAT_ICE"
    assert rm("sedimentary water extract", "Comment 2 (continued)") is None
    assert rm("Wood", "Sample type")[0] == "MAT_REMAINS"
    assert rm("Needles of larch", "Sample type")[0] == "MAT_REMAINS"
    assert rm("scattered plant remains", "Comment") is None
    assert rm("Sedge-moss-wood", "Lithology/composition/facies") is None
    assert rm("peat", "Sediment type")[0] == "MAT_ORG"
    assert rm("Mineral", "Peat")[0] == "MAT_SED"
    assert rm("River ice", "Sample type")[0] == "MAT_WATER_REF"
    assert rm("permafrost meltwater", "Sample type")[0] == "MAT_WATER_MELT"
    assert rm("seawater", "Sample type")[0] == "MAT_WATER_REF"
    assert rm("Mineral permafrost + Seawater", "Sample type") is None
    assert rm("ice wedge cast", "Sediment type") is None
    mp = rm("moss polster", "Sample type")
    assert mp[0] == "MAT_ORG" and mp[2] == "[scope:out:other: moss polster]"
    w = rm("Water", "Lithology/composition/facies")                          # authors' decision 5b (Treat 863695)
    assert w[0] == "MAT_WATER_REF" and "PI decision 5b" in w[2]
    assert rm("Water", "Peat")[0] == "MAT_WATER_REF"
    assert rm("water-saturated peat", "Lithology/composition/facies") is None
    assert pa.ice_from_text("Non-massive intrasedimental ice") == (None, None)
    assert pa.ice_from_text("Ice-cement") == ("FORM_PORE", "GEN_PORE")


def test_row_ice_form_overrides_title():
    s = Counter((x["material_type_code"], x.get("ice_form_code")) for x in samples("907525"))
    assert s[("MAT_ICE", "FORM_MASSIVE_IRREG")] == 40 and s[("MAT_ICE", "FORM_LENS")] == 1
    s = Counter((x["material_type_code"], x.get("ice_form_code")) for x in samples("939382"))
    assert s[("MAT_ICE", "FORM_LENS")] >= 12 and s[("MAT_ICE", "FORM_PORE")] >= 1      # 'Ice lens', 'Ice-cement'
    nm = [x for x in samples("868912") if (x.get("ice_type_as_given") or "").startswith("Non-massive")]
    assert len(nm) == 69 and all(x.get("ice_form_code") is None for x in nm)              # R2-37


def test_peat_wood_river_ice_water_materials():
    assert {x["material_type_code"] for x in samples("890407")} == {"MAT_ORG"}
    treat = Counter(x["material_type_code"] for x in samples("863695"))
    assert treat["MAT_ORG"] > 15000 and treat["MAT_SED"] > 1000                     # 'Mineral' / 'Limnic' rows
    assert {x["material_type_code"] for x in samples("919176")} == {"MAT_REMAINS"}
    assert {x["material_type_code"] for x in samples("913279")} == {"MAT_WATER_REF"}
    m960 = Counter(x["material_type_code"] for x in samples("960986"))
    assert m960["MAT_WATER_REF"] == 48 and m960["MAT_WATER_MELT"] == 10 and m960["MAT_ICE"] == 1
    assert "MAT_WATER_PORE" not in {x["material_type_code"] for x in samples("881468")}  # 1:25 extract of the sediment (decision R06 2026-10-29)


def test_moss_polster_out_of_scope_965425():
    moss = [x for x in samples("965425") if "moss polster" in x["note"]]
    assert len(moss) == 67 and all(x["material_type_code"] == "MAT_ORG" and "[scope:out:other: moss polster]" in x["note"]
                                   for x in moss)


def test_ground_ice_method_makes_ph_water_945355():
    assert {x["variable_code"] for x in by_col("945355", 'column "pH"')} == {"ph_water"}


# --- 6.-11. depths, labels, dates, δ13C, brGDGT, age models, coordinates -------------------------------------------
def test_two_to_depth_columns_921394():
    pos = [p for p in bundle("921394")[0]["position"] if p["axis"] == "depth_below_surface"]
    assert pos and all(p["top"] is not None and p["bottom"] is not None and p["top"] <= p["bottom"] for p in pos)
    assert any(p["top"] == 0.9 and p["bottom"] == 1.5 for p in pos)


def test_id_label_and_collection_date_984509():
    s = samples("984509")
    assert len(s) == 49 and all(x["label"].startswith("B-VV/") for x in s)
    assert all(x["collection_date"] and x["collection_date"].startswith("2019-08-") for x in s)


def test_d13c_of_total_carbon_not_toc_895163():
    assert not msr("895163", "δ13C")
    assert any("C total" in r for r in skipped_reasons("895163", "δ13C [‰ PDB]"))


def test_brgdgt_per_toc_skipped_892309():
    assert not msr("892309", "/TOC")
    assert any("per unit mass TOC" in r for r in skipped_reasons("892309", "brGDGT III/TOC [ng/g]"))


def test_age_depth_model_856780():
    m = by_col("856780", 'column "Age [ka BP]"')
    assert m and {x["variable_code"] for x in m} == {"age_unspecified"}
    assert all(x["is_derived"] == 1 and "age-depth model" in x["derivation"] for x in m)


def test_zero_depth_placeholder_611394_but_not_surface_samples_875623():
    b = bundle("611394")[0]
    assert not [p for p in b.get("position", []) if p["axis"] == "depth_below_surface"]
    assert all("placeholder" in (o["extra_as_given"] or "") for o in b["occurrence"])
    assert [p for p in bundle("875623")[0]["position"] if p["axis"] == "depth_below_surface" and p["value"] == 0]


def test_coordinate_uncertainty_from_printed_decimals():
    site = bundle("904086")[0]["site"][0]          # 73.300000 141.500000: 0.1 deg, not 10 m
    assert site["location_uncertainty_m"] > 1000 and site["location_accuracy_code"] == "rounded_coordinates"
    assert pa.coord_uncertainty_m("67.583444", "134.764556", 67.58) < 1
    assert 50 < pa.coord_uncertainty_m("69.571000", "-138.867000", 69.57) < 60


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        try:
            fn()
            print("PASS", name)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ in ("Skipped", "Skipped_"):
                print("SKIP", name, e)
                continue
            fails += 1
            print("FAIL", name, type(e).__name__, e)
    sys.exit(1 if fails else 0)
