"""Round-6 fixes, group P: PANGAEA loader
(hpc/pangaea_adapter.py, hpc/pangaea_param_map_extra.csv). Tests run on the real PANGAEA tables (harvest_databases/raw/pangaea/<id>/
data.tab), as in test_sc_pangaea.py; datasets missing locally are skipped.

    python -B hpc/tests/run_all.py hpc/tests/test_r6_pangaea.py      (PSDB defaults to the project root, DATA to a temporary folder)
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
from gidb import loader, units  # noqa: E402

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
    ms = b.get("measurement", [])
    for m in ms:                          # the loader's normalisation, on copies kept in the bundle
        units.apply(m, canon.get(m["variable_code"]), ms)
    return b, unmapped, skipped


def meas(pid):
    return bundle(pid)[0].get("measurement", [])


def samples(pid):
    return bundle(pid)[0].get("sample", [])


def by_col(pid, prefix):
    return [m for m in meas(pid) if m["source_locator"].startswith(f'column "{prefix}')]


def skipped_reasons(pid, col_prefix):
    return {r: n for (p, c, r), n in bundle(pid)[2].items() if c.startswith(col_prefix) and n}


# --- P1: 937334 'Sulfur in sulfate' already sulfate --------------------------------------------------------------------------------
def test_s_in_so4_not_converted_937334():
    so4 = by_col("937334", "S in SO4")
    assert len(so4) == 55 and all(m["variable_code"] == "so4" for m in so4)
    assert all(m["unit_norm"] == "mg_per_L" and m["value_norm"] == m["value_num"] for m in so4)          # no x2.99626
    assert all("already sulfate" in m["normalisation"] and not m["normalisation"].startswith("x2.99") for m in so4)


# --- P2: 873835 δD stays d2h_water (the packet's d18o_water was not the loader's), siblings too ----------------------------------------
def test_dd_is_d2h_873835_and_siblings():
    for pid in ("873835", "873834", "895289"):
        dd = by_col(pid, "δD H2O")
        assert dd and {m["variable_code"] for m in dd} == {"d2h_water"}
        assert not [m for m in meas(pid) if m["variable_code"] == "d18o_water" and (m["value_num"] or 0) < -100]


# --- P3: 210Pb model ages -----------------------------------------------------------------------------------------------------------
def test_pb210_ages_936500_937361_934281():
    assert not [m for m in meas("936500") if m["variable_code"] == "calibrated_age"]
    assert sum(skipped_reasons("936500", "Cal age").values()) == 17                  # the AD ages again, in ka BP
    assert {m["variable_code"] for m in by_col("937361", "Age")} == {"pb210_age"}    # 'Calendar age of layer' + Monte Carlo error
    sd = [m for m in by_col("937361", "Age unc") if m["statistic"] == "sd"]
    assert sd and all(m["variable_code"] == "pb210_age" for m in sd)
    # 934281: the ka BP column repeats the 210Pb AD ages (skipped) and alone holds the SCP / tephra rows (kept, flagged > 200 yr)
    cal = by_col("934281", "Cal age")
    assert len(cal) == 3 and all(m["variable_code"] == "pb210_age" for m in cal)
    assert any(m["qc_flag"] == "questionable" for m in cal)


# --- P4: b2k calibrated ages -----------------------------------------------------------------------------------------------------
def test_b2k_calibrated_ages_842166():
    cal = [m for m in by_col("842166", "Age dated [ka] (b2K = 2000 AD; Calibrated") if m["statistic"] == "value"]
    assert len(cal) == 42 and all(m["variable_code"] == "calibrated_age" for m in cal)
    for m in cal:
        assert m["unit_norm"] == "cal_yr_BP" and abs(m["value_norm"] - (m["value_num"] * 1000 - 50)) < 1e-6
    c14 = [m for m in by_col("842166", "Age dated [ka] (b2K = 2000 AD, Age, 14C") if m["value_num"] is not None]
    assert c14 and all(abs(m["value_norm"] - m["value_num"] * 1000) < 1e-6 for m in c14)       # conventional 14C: no shift


# --- P5: depths -------------------------------------------------------------------------------------------------------------------
def test_thin_slices_stay_apart_936500():
    pb = by_col("936500", "Age [a AD/CE]")
    assert len(pb) == 18 and len({m["sample_id"] for m in pb}) == 18                  # 0.005 / 0.015 m both print 0.01
    occ = [o for o in bundle("936500")[0]["occurrence"] if "(row #3)" in o["source_locator"]]
    assert occ and "separate slices" in occ[0]["extra_as_given"]


def test_rounded_top_bottom_757270():
    pos = [p for p in bundle("757270")[0]["position"] if p["axis"] == "depth_below_surface"]
    assert pos and all(p["value"] is not None and p["top"] is None for p in pos)
    assert all("whole metres" in p["note"] for p in pos)
    assert len(samples("757270")) == 60


# --- P6: rows told apart only by Location ------------------------------------------------------------------------------------------
def test_location_splits_profiles_924079():
    toc = [m for m in by_col("924079", "TOC") if m["value_as_given"] in ("1.8", "1.2")]
    assert len(toc) == 2 and len({m["sample_id"] for m in toc}) == 2                   # Kolhaugen trough / center, 0.30-0.60 m
    assert len(samples("924079")) == 14
    toc = [m for m in by_col("939379", "TOC") if m["value_as_given"] in ("1.780",)]
    assert toc


# --- P7: interpolated C-PEAT rows -------------------------------------------------------------------------------------------------
def test_interpolated_rows_928640_927763():
    occ = {o["occurrence_id"]: o["source_locator"] for o in bundle("928640")[0]["occurrence"]}
    row = lambda m: int(occ[m["occurrence_id"]].rsplit("#", 1)[1].split()[0])
    above = [m for m in meas("928640") if row(m) < 56]                          # row #56: 'Stopped interpolating here' (0.565 m)
    below = [m for m in meas("928640") if row(m) >= 56]
    assert above and all(m["is_derived"] == 1 and m["qc_flag"] == "questionable" and "interpolated" in m["derivation"] for m in above)
    assert below and not any("interpolated: the source" in (m["derivation"] or "") for m in below)
    assert sum("interpolated: the source" in (m["derivation"] or "") for m in meas("927763")) > 30


# --- P8: weather-station events --------------------------------------------------------------------------------------------------
def test_station_event_904084():
    assert pa.is_station_event({"full": "Batagay (RHM_ID24263)", "COMMENT": "river: NA; station: Batagay; area: NA"})
    assert not pa.is_station_event({"full": "Batagay_megaslump", "COMMENT": ""})
    f = bundle("904084")[0]["sampling_feature"]
    assert len(f) == 1 and (f[0]["lat"], f[0]["lon"]) == (67.58, 134.77) and f[0]["location_uncertainty_m"] >= 2000
    assert "weather station" in f[0]["note"] and f[0]["coords_as_given"] == "67.650000 134.680000"
    f = [x for x in bundle("904104")[0]["sampling_feature"] if x["label_as_given"] == "Batagay"]
    assert f and (f[0]["lat"], f[0]["lon"]) == (67.58, 134.77)


# --- P9: compilation twins -----------------------------------------------------------------------------------------------------------
def twins(pid):
    return bundle(pid)[0].get("identity_assertion", [])


def test_twin_assertions():
    for pid, n, conf in (("904084", 12, "certain"), ("919469", 16, "certain"), ("904092", 4, "certain"), ("904088", 35, "probable"),
                         ("963953", 35, "certain")):
        a = twins(pid)
        mine = {s["sample_id"] for s in samples(pid)}
        assert len(a) == n and {x["confidence"] for x in a} == {conf}, pid
        assert all(x["relation"] == "same_as" and x["entity_kind"] == "sample" and x["a_id"] in mine for x in a)
    other = {s["sample_id"] for s in samples("904083")}
    assert all(x["b_id"] in other for x in twins("904084"))
    assert not twins("904083") and not twins("907525")                         # written by the later dataset only


def test_twin_material_963953_pingo_ice():
    ice = [s for s in samples("963953") if s["material_type_code"] == "MAT_ICE"]
    assert len(ice) == 31 and all("PANGAEA 907525" in s["note"] for s in ice)
    ids_ = {s["sample_id"] for s in ice}
    assert {m["variable_code"] for m in by_col("963953", "pH") if m["sample_id"] in ids_} == {"ph_water"}


def test_twin_cpeat_928641_treat():
    a = twins("928641")
    assert len(a) > 100 and {x["confidence"] for x in a} == {"probable"}
    assert all("DBD/TC/TN" in x["evidence"] for x in a)


# --- P10: 907525 EC unit -------------------------------------------------------------------------------------------------------------
def test_ec_mscm_907525():
    ec = by_col("907525", "EC")
    assert ec and all(m["unit_as_given"] == "mS/m" and m["unit_norm"] == "uS_per_cm" for m in ec)
    assert all(abs(m["value_norm"] - m["value_num"] * 1000) < 1e-6 for m in ec)


# --- P11: material from labels and peat lenses ---------------------------------------------------------------------------------------
def test_material_from_label_and_lens():
    holz = [s for s in samples("884069") if "Holz" in (s["label"] or "")]
    assert len(holz) == 2 and {s["material_type_code"] for s in holz} == {"MAT_REMAINS"}
    lm = pa.litho_material
    assert lm("peat lens, light brown, surrounded by grey sandy silt")[0] == "MAT_ORG"
    assert lm("peat inclusion, palaeo-sol")[0] == "MAT_ORG"
    assert lm("peat lenses in a layer 5-10 cm in diameter each, surrounded by grey sandy silt") is None
    assert lm("greenish, silty sand, taberal Yedoma Suite, peat lenses (5-10 cm) and peat layers") is None     # head names no material
    m727 = Counter(s["material_type_code"] for s in samples("727666"))
    assert m727["MAT_ORG"] == 5


# --- P12: decision R05, LOI / 2 never moves a sample out of MAT_ORG ----------------------------------------------------------------------
def test_r05_no_loi_half_downgrade():
    # R05 as refined by the authors on 2026-10-29 (coding assistant's LOI_MINERAL_PCT): a sample leaves MAT_ORG on a measured TOC / TC below the cut, or
    # on an LOI below its organic-matter equivalent with nothing measured (17 % / 30 % since 2026-11-04, hpc/material_cut.py)
    import re
    for pid in ("863695", "927975"):
        for s in samples(pid):
            if s["material_type_code"] != "MAT_SED" or not re.search(r"below 17 %|below 30 %", s["note"] or ""):
                continue
            head = s["note"].split("was:")[0]
            m_ = re.search(r"loss on ignition ([\d.]+) %", head)
            assert "measured organic C" in head or (m_ and float(m_.group(1)) <= pa.LOI_MINERAL_PCT), s["note"][:200]   # note prints 3 digits
    n = Counter(s["material_type_code"] for s in samples("863695"))["MAT_SED"]
    assert n == 2819                                                                          # 17 % / 30 % cut (2026-11-04); 2149-2649 at 12 %
    assert any(s["material_type_code"] == "MAT_SED" for s in samples("922724"))                # measured TOC still applies


# --- P13: cumulative size columns with COMMENT bounds -------------------------------------------------------------------------------
def test_cumulative_sizes_with_comment_bounds_880941():
    sz = by_col("880941", "Size fraction")
    assert len(sz) == 96 and not bundle("880941")[0].get("series")
    clay = [m for m in sz if m["variable_code"] == "clay_fraction"]
    cls = [m for m in sz if m["variable_code"] == "grain_size_class_fraction"]
    assert len(clay) == 16 and len(cls) == 80
    assert all(m["is_derived"] == 1 and not m["normalisation"].startswith("identity") and m["value_norm"] == m["value_num"] for m in cls)
    first = [m for m in cls if m["value_as_given"] == "20.40"]
    assert first and abs(first[0]["value_num"] - 17.67) < 1e-9
    assert all(not m["normalisation"].startswith("identity") for m in by_col("884069", "<20 µm"))


# --- P14: censored counts keep their bound -------------------------------------------------------------------------------------------
def test_censored_count_bound_882619():
    gt = [m for m in meas("882619") if m["value_as_given"] == ">100"]
    assert gt and all(m["censoring"] == "gt" and m["value_low_norm"] == 100.0 and m["unit_norm"] == "count" for m in gt)


# --- P15: columns not loaded --------------------------------------------------------------------------------------------------------
def test_columns_now_loaded():
    hg = by_col("984854", "HgT")
    assert len(hg) == 333 and {m["variable_code"] for m in hg} == {"hg_total"} and {m["unit_norm"] for m in hg} == {"ng_per_g"}
    swc = by_col("984854", "SWC")
    assert len(swc) == 344 and {m["variable_code"] for m in swc} == {"water_content_gravimetric_wet"}
    assert all("basis from the masses" in m["qc_note"] for m in swc)
    assert {m["variable_code"] for m in by_col("983965", "HgT")} == {"hg_total"}
    assert {m["variable_code"] for m in by_col("983965", "SWC")} == {"water_content_unspecified"}
    assert {m["variable_code"] for m in by_col("941904", "SWC")} == {"water_content_unspecified"}
    mags = by_col("868982", "MAGS")
    assert len(mags) == 28 and {m["variable_code"] for m in mags} == {"magnetic_susceptibility_volume"}
    err = by_col("879455", "Error")
    assert len(err) == 66 and Counter(m["variable_code"] for m in err) == {"d2h_water": 33, "d18o_water": 33}
    assert all(m["statistic"] == "sd" and "analytical error" in m["qc_note"] for m in err)


# --- P16: frozen state from 'permafrost' / 'active layer' cells ------------------------------------------------------------------------
def test_frozen_state_more_columns():
    st = Counter(s["frozen_state"] for s in samples("864825"))
    assert st["frozen"] == 7 and st["unfrozen"] == 10 and st[None] == 4             # 'transition zone' not stated
    st = Counter(s["frozen_state"] for s in samples("892306"))
    assert st["frozen"] == 63 and st["unfrozen"] == 9 and st[None] == 9             # 'thermokarst lake' not stated
    assert any(s["frozen_state_as_given"] == "Sediment: permafrost" for s in samples("892306"))
    st = Counter(s["frozen_state"] for s in samples("968906"))                       # SC behaviour unchanged
    assert st["frozen"] == 934 and st["unfrozen"] == 693
    assert pa.frozen_word("bottom active layer") == "unfrozen" and pa.frozen_word("transition zone") is None


# --- P17: decision R06, AWI pore-water analyses are 1:25 sediment extracts -------------------------------------------------------------------
def test_r06_extracts_881465():
    assert pa.leachate_basis({"Comment": ["... at a soil:water ratio of 1:25 using an overhead shaker ..."]}, "Pore-water analyses of x")
    assert pa.leachate_basis({"Comment": ["Rhizon samplers"]}, "Pore water chemistry of core") is None
    assert {s["material_type_code"] for s in samples("881465")} == {"MAT_SED"}
    assert {m["variable_code"] for m in by_col("881465", "pH")} == {"ph_sediment"}
    assert all("1:25 water extract" in (m["qc_note"] or "") for m in meas("881465"))
    assert Counter(s["material_type_code"] for s in samples("881471"))["MAT_ORG"] == 3      # 'peat' in the Sediment column
    assert "MAT_WATER_PORE" not in {s["material_type_code"] for s in samples("881500")}    # same series, no Comment line
    assert all("1:25 water extract" in (m["qc_note"] or "") for m in meas("881500"))


# --- P18: YMCA 922724 permuted ice contents ------------------------------------------------------------------------------------------
def test_ymca_permuted_ice_922724():
    lab = {s["sample_id"]: s["label"] for s in samples("922724")}
    ice = [m for m in meas("922724") if m["variable_code"].startswith("ice_content") and lab.get(m["sample_id"]) in
           ("Kha-2-16", "Kha-2-18", "Kha-2-19", "Kha-2-20")]
    assert len(ice) == 8 and all(m["qc_flag"] == "questionable" and "permuted in the source" in m["qc_note"] for m in ice)
    ok = [m for m in meas("922724") if m["variable_code"].startswith("ice_content") and lab.get(m["sample_id"]) == "Kha-2-22"]
    assert ok and not any("PANGAEA 611535" in (m["qc_note"] or "") for m in ok)


# --- P19: Rhizon pH is the pore water's -----------------------------------------------------------------------------------------------
def test_rhizon_ph_974109():
    assert {m["variable_code"] for m in by_col("974109", "pH")} == {"ph_water"}


# --- decision R06 extended (coding assistant, 2026-10-29): 963953 (1:5) and 907527 sediment water extracts --------------------------------------
def test_r06_extended_963953_907527():
    assert pa.extract_ratio("About 20 g of the sediment were suspended in 100 ml de-ionised water and filtered") == "1:5"
    assert pa.extract_ratio("no ratio here") is None
    mat = {s["sample_id"]: s["material_type_code"] for s in samples("963953")}
    assert "MAT_WATER_PORE" not in mat.values()
    ext = [m for m in meas("963953") if "sediment-extract value: a 1:5 water extract" in (m["qc_note"] or "")]
    assert len(ext) > 2000 and {mat[m["sample_id"]] for m in ext} == {"MAT_SED"}
    ph = Counter((mat[m["sample_id"]], m["variable_code"]) for m in by_col("963953", "pH"))
    assert ph[("MAT_ICE", "ph_water")] == 30 and ph[("MAT_SED", "ph_sediment")] == 275       # pingo-ice twins of 907525 stay ice
    assert not [m for m in meas("963953") if mat[m["sample_id"]] == "MAT_ICE" and "sediment-extract" in (m["qc_note"] or "")]
    assert not [m for m in by_col("963953", "Grav ice cont") if "sediment-extract" in (m["qc_note"] or "")]
    m7 = {s["sample_id"]: s["material_type_code"] for s in samples("907527")}
    assert set(m7.values()) == {"MAT_SED"}
    chem = [m for m in meas("907527") if m["variable_code"] in ("cl", "ph_sediment", "electrical_conductivity_water")]
    assert chem and all("row says it is a sediment water extract" in m["qc_note"] for m in chem)
    assert {m["variable_code"] for m in by_col("907527", "pH")} == {"ph_sediment"}
    m5 = {s["sample_id"]: s["material_type_code"] for s in samples("907525")}                # unit V extract rows only
    noted = [m for m in meas("907525") if "sediment-extract" in (m["qc_note"] or "")]
    assert noted and {m5[m["sample_id"]] for m in noted} == {"MAT_SED"}
    assert Counter(m5.values())["MAT_ICE"] == 41
