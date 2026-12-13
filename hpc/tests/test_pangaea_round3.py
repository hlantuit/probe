"""Round-3 audit fixes of hpc/pangaea_adapter.py, tested on
the real PANGAEA tables (harvest_databases/raw/pangaea/<id>/data.tab), as in test_pangaea_round2.py.

    python -m pytest hpc/tests/test_pangaea_round3.py      (or: python -B hpc/tests/test_pangaea_round3.py)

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


def meas(pid):
    return bundle(pid)[0].get("measurement", [])


def by_col(pid, loc):
    return [m for m in meas(pid) if m["source_locator"] == loc]


def codes(pid, loc):
    return {m["variable_code"] for m in by_col(pid, loc)}


def samples(pid):
    return bundle(pid)[0].get("sample", [])


def skipped_reasons(pid, col):
    return [r for (p, c, r) in bundle(pid)[2] if c == col]


def sample_of(pid):
    return {s["sample_id"]: s for s in samples(pid)}


def positions(pid):
    out = {}
    for p in bundle(pid)[0].get("position", []):
        out.setdefault(p["sample_id"], []).append(p)
    return out


# --- P3-01: plain Carbon / Nitrogen [%], SOC g/kg -------------------------------------------------------------------
def test_plain_carbon_nitrogen_of_elemental_analyser_969002():
    c = by_col("969002", 'column "C [%] (CHSN Elemental Analyser, Elem...)"')
    n = by_col("969002", 'column "N [%] (CHSN Elemental Analyser, Elem...)"')
    assert c and {m["variable_code"] for m in c} == {"total_carbon"}
    assert n and {m["variable_code"] for m in n} == {"total_nitrogen"}
    assert codes("969006", 'column "C [%] (CHSN Elemental Analyser, Elem...)"') == {"total_carbon"}
    assert not by_col("969002", 'column "C [mol] (CHSN Elemental Analyser, Elem...)"')     # mol: no variable


def test_plain_carbon_beside_toc_is_total_carbon_868978_845554():
    assert codes("868978", 'column "C [%]"') == {"total_carbon"}          # C >= TOC in every row
    assert codes("868978", 'column "TOC [%]"') == {"total_organic_carbon"}
    assert codes("845554", 'column "C [%]"') == {"total_carbon"}          # C = TOC + TIC


def test_soc_g_per_kg_is_toc_971270():
    m = by_col("971270", 'column "SOC [g/kg]"')
    assert m and {x["variable_code"] for x in m} == {"total_organic_carbon"} and {x["unit_as_given"] for x in m} == {"g/kg"}


def test_plain_carbon_not_loaded_when_computed_or_on_ice():
    # C-PEAT 'Computed/Converted' from LOI: R5 (2026-10-27) loads it as the LOI-based estimate, never as total carbon
    assert {m["variable_code"] for m in by_col("927717", 'column "C [%]"')} <= {"organic_carbon_from_loi"}
    assert not [m for m in meas("918538") if m["variable_code"] in ("total_carbon", "total_nitrogen")]  # ice-wedge
    assert not [m for m in meas("969007") if m["variable_code"] == "total_carbon"]   # literature min/max of sites


# --- P3-02: material from the row --------------------------------------------------------------------------------------
def test_litho_material_rules():
    lm = pa.litho_material
    assert lm("Peat, frozen from a depth of 0.45 m, the ice content increases")[0] == "MAT_ORG"
    assert lm("Peaty sand with admixture of silt")[0] == "MAT_SED"
    assert lm("Horizontal layering of peat and sandy loam")[0] == "MAT_SED"
    assert lm("Organic rich silt")[0] == "MAT_SED"
    assert lm("Dicranum elongatum peat")[0] == "MAT_ORG"
    assert lm("Peat frozen brown at the contact of loam")[0] == "MAT_ORG"
    assert lm("peat inclusion")[0] == "MAT_ORG"                                        # (R6 2026-10-29, P11) a single peat inclusion
    assert lm("5") is None and lm("Humus") is None
    assert lm("Segregation ice from peat") is None
    assert pa.row_material("Ice-thrust moraine", "Lithology/composition/facies") is None
    assert pa.dated_material_of("Organic microinclusions from ice")[0] == "MAT_ICE"
    assert pa.dated_material_of("organic matter (host sediments)")[0] == "MAT_SED"
    assert pa.dated_material_of("Rootlets (possibly in situ)")[0] == "MAT_REMAINS"
    assert pa.dated_material_of("Dispersed plant material") is None


def test_ice_wedge_title_dating_table_933667():
    s = Counter(x["material_type_code"] for x in samples("933667"))
    assert s["MAT_ORG"] == 13 and s["MAT_REMAINS"] >= 15 and s["MAT_ICE"] >= 17
    peat = [x for x in samples("933667") if "'Peat'" in x["note"]]
    assert peat and all(x["material_type_code"] == "MAT_ORG" and not x.get("ice_form_code") for x in peat)


def test_host_sediment_layers_962276_and_zero_top_kept():
    s = samples("962276")
    assert len(s) == 24 and "MAT_ICE" not in {x["material_type_code"] for x in s}
    pos = positions("962276")
    assert all(pos.get(x["sample_id"]) for x in s)                       # every layer has its interval (P3-08)
    first = [x for x in s if x["note"].startswith("material: layer description 'Peat, frozen")]
    assert first and first[0]["material_type_code"] == "MAT_ORG"
    p = pos[first[0]["sample_id"]][0]
    assert (p["top"], p["bottom"], p["unit"]) == (0.0, 5.8, "m")


def test_ice_named_in_parameter_or_dataset_comment_934081_918541():
    ice = [x for x in samples("934081") if x["material_type_code"] == "MAT_ICE"]
    iso_sids = {m["sample_id"] for m in meas("934081") if m["variable_code"] == "d18o_water"}
    assert ice and {x["sample_id"] for x in ice} == iso_sids and {x["ice_form_code"] for x in ice} == {"FORM_WEDGE"}
    assert {x["material_type_code"] for x in samples("918541")} == {"MAT_ICE"}


def test_ice_type_column_makes_rows_ice_868912_858695():
    assert {x["material_type_code"] for x in samples("868912")} == {"MAT_ICE"}     # Tanski 'Ice wedge', 'Massive ice bed'
    s = {x["label"]: x["material_type_code"] for x in samples("858695")}
    assert s["12-AA-1007-2-7-IW"] == "MAT_ICE" and s["12-AA-1007-2-1"] == "MAT_SED"   # sediment description read first


def test_peat_core_and_peat_type_rows_890437_890490_919602():
    # R5 (2026-10-27): in a dating table the dated material decides ('Picea needles, ericaceous leaves': macro-remains)
    assert {x["material_type_code"] for x in samples("890437")} <= {"MAT_ORG", "MAT_REMAINS"}       # 'Lake785_core4 peat core'
    silt = [x for x in samples("890490") if "Organic rich silt" in x["note"]]
    assert len(silt) == 110 and {x["material_type_code"] for x in silt} == {"MAT_SED"}
    peat = [x for x in samples("919602") if "peat" in x["note"].lower() and "layer description" in x["note"]]
    assert peat and {x["material_type_code"] for x in peat} == {"MAT_ORG"}


def test_pore_water_title_with_sediment_rows_983965_895288():
    for pid in ("983965", "895288"):
        assert {x["material_type_code"] for x in samples(pid)} == {"MAT_SED"}
    assert codes("983965", 'column "pH (WTW MultiLab 540)"') == {"ph_water"}         # the pore water's pH
    assert codes("895288", 'column "δ18O H2O [‰ SMOW] (Mass spectrometer Finnigan MA...)"') == {"d18o_water"}
    assert "MAT_WATER_PORE" not in {x["material_type_code"] for x in samples("881465")}  # 1:25 extracts: sediment (decision R06 2026-10-29)
    assert codes("959782", 'column "pH (Porewater, Multi-parameter me...)"') == {"ph_water"}


def test_ice_thrust_moraine_is_not_ice_987813_884689():
    for pid in ("987813", "884689"):
        assert "MAT_ICE" not in {x["material_type_code"] for x in samples(pid)}


# --- P3-03: partial grain-size classes ---------------------------------------------------------------------------------
def test_partial_gravel_classes_are_class_fractions():
    assert codes("823389", 'column ">10 mm [%]"') == {"grain_size_class_fraction"}
    assert codes("983965", 'column ">1 mm [%] (Grain size, Malvern Instrumen...)"') == {"grain_size_class_fraction"}
    assert codes("845554", 'column ">2 mm [%]"') == {"gravel_fraction"}
    assert codes("895288", 'column ">63 µm [%] (Beckman Coulter Laser diffrac...)"') == {"sand_fraction"}  # no coarser column
    assert not pa.total_fraction_ok("gravel", (1.0, None), False) and pa.total_fraction_ok("gravel", (2.0, None), False)
    assert pa.total_fraction_ok("sand", (0.063, None), False) and not pa.total_fraction_ok("sand", (0.063, None), True)
    assert not pa.total_fraction_ok("clay", (None, 0.008), False)


def test_mislabelled_sand_class_983965():
    m = by_col("983965", 'column "1-0.63 mm [%] (Grain size, Malvern Instrumen...)"')
    assert m and all("0.063-1 mm" in x["qc_note"] for x in m)


# --- P3-04: basis of water and ice content -----------------------------------------------------------------------------
def test_wet_mass_water_above_100_is_dry_basis():
    for pid in ("880931", "880947", "880950"):
        m = by_col(pid, 'column "Water wm [%] (wt%)"')
        assert m and {x["variable_code"] for x in m} == {"water_content_gravimetric_dry"}
        assert all("cannot exceed 100" in x["qc_note"] for x in m)


def test_grav_ice_content_basis_from_masses_959782():
    m = by_col("959782", 'column "Grav ice cont [%] (Weighing before and after fre...)"')
    assert m and {x["variable_code"] for x in m} == {"ice_content_gravimetric_wet"}
    assert all("wet mass" in x["qc_note"] for x in m)


def test_absolute_ice_content_is_wet_basis():
    assert codes("922724", 'column "Ice [%] (Absolute ice content wt%)"') == {"ice_content_gravimetric_wet"}
    assert codes("884357", 'column "Ice [%]"') == {"ice_content_gravimetric_wet"}
    assert codes("963953", 'column "Grav ice cont [%]"') == {"ice_content_gravimetric_wet"}


# --- P3-05: 983965 depths in cm ----------------------------------------------------------------------------------------
def test_depth_unit_cm_983965():
    pos = [p for ps in positions("983965").values() for p in ps if p["axis"] == "depth_below_surface"]
    assert pos and {p["unit"] for p in pos} == {"cm"} and all("RECOVERY" in p["note"] for p in pos)
    assert max(p["bottom"] for p in pos) == 204.0                          # UL_001: RECOVERY 2.04 m


# --- P3-09: BD perma computed from the ice content ---------------------------------------------------------------------
def test_bd_perma_computed_rows_are_derived_922724():
    m = by_col("922724", 'column "BD perma [g/cm**3]"')
    # R5 (2026-10-27): rows computed through the absolute ice (2.65 x (1 - A/100)) or from TOC are derived too; counted apart
    der = [x for x in m if x["is_derived"] and "(R5)" not in (x["derivation"] or "")]
    calc = [x for x in der if "2.65 / (1 +" in (x["derivation"] or "")]
    # audit R4 (2026-10-24): the constant fills 0.88/0.93 on rows without ice content are derived too (71 rows), not computed from ice
    assert 250 <= len(calc) <= 268 and len(der) <= len(calc) + 75 and len(der) < len(m)
    # authors' decision 1b (2026-10-24): basis not stated (values < 0.85 cannot be frozen, computed values exceed dry-density limits)
    assert {x["variable_code"] for x in m} == {"bulk_density_unspecified"}
    assert "PI decision 1b" in m[0]["qc_note"]


# --- P3-10 -------------------------------------------------------------------------------------------------------------
def test_infinite_radiocarbon_ages_880947_880929():
    m = by_col("880947", 'column "Comm (> [yrs B.P.])"')
    assert len(m) == 3 and all(x["variable_code"] == "radiocarbon_age" and x["censoring"] == "gt" for x in m)
    assert sorted(x["detection_limit"] for x in m) == [44160, 53110, 54050]
    assert {x["unit_as_given"] for x in m} == {"yrs B.P."}
    assert [x["detection_limit"] for x in by_col("880929", 'column "Comm (> [yrs B.P.])"')] == [43900]


def test_asymmetric_age_errors_kept_880947():
    plus = by_col("880947", 'column "Age e + [ka +] (BP, radiocarbon)"')
    minus = by_col("880947", 'column "Age e - [ka -] (BP, radiocarbon)"')
    assert plus and minus and {x["variable_code"] for x in plus + minus} == {"radiocarbon_age_error"}
    assert all("+ side" in x["qc_note"] for x in plus) and all("- side" in x["qc_note"] for x in minus)
    osl = by_col("880947", 'column "Age e + [ka +] (IR-OSL age)"')
    assert osl and {(x["variable_code"], x["statistic"]) for x in osl} == {("irsl_age", "sd")}


def test_d14c_column_holding_d13c_919169():
    m = by_col("919169", 'column "δ14C [‰]"')
    assert len(m) == 35 and {x["variable_code"] for x in m} == {"d13c_toc"} and all("δ13C" in x["qc_note"] for x in m)
    real = {m["variable_code"] for m in meas("959782") if m["source_locator"].startswith('column "δ14C [‰]')}
    assert real == {"delta14c_om"}                                        # real δ14C (MICADAS, 959782) untouched


def test_macrofossil_counts_887928():
    sal = by_col("887928", 'column "Sal [#] (periderm)"')
    assert sal and {x["variable_code"] for x in sal} == {"plant_macrofossil_count"}
    assert codes("887928", 'column "Cax.rootl [#]"') == {"plant_macrofossil_count"}
    assert not [m for m in meas("887928") if m["variable_code"] == "pollen_taxon_count"]


def test_calibrated_min_max_swapped_963940():
    m = [x for x in meas("963940") if x["variable_code"] == "calibrated_age" and x["statistic"] in ("min", "max")]
    by = {}
    for x in m:
        by.setdefault((x["sample_id"], x["source_locator"].split("#")[-1] if "#" in x["source_locator"] else "1"), {})[
            x["statistic"]] = x["value_num"]
    pairs = [d for d in by.values() if "min" in d and "max" in d]
    assert pairs and all(d["min"] <= d["max"] for d in pairs)
    assert all("swapped" in x["qc_note"] for x in m)


def test_psu_unit_from_parameter_comment():
    assert {x["unit_as_given"] for x in by_col("895288", 'column "Sal (psu, WTW MultiLab 540)"')} == {"psu"}


def test_degradation_stages_are_separate_samples_936570():
    s = samples("936570")
    assert len(s) > 300                                                     # 194 before: S0-S5 rows merged
    stages = {}
    for o in bundle("936570")[0]["occurrence"]:                            # no sample mixes two degradation stages
        stages.setdefault(o["entity_id"], set()).add(o["source_locator"].rsplit("DS=", 1)[-1])
    assert all(len(v) == 1 for v in stages.values())   # (one stage reported by two papers stays one sample)


def test_tephra_glass_shards_not_loaded():
    for pid in ("845555", "859552"):
        assert not meas(pid)
    assert any("glass" in r for r in skipped_reasons("845555", "SiO2 [%]"))


def test_terrain_unit_ice_shares_not_loaded():
    assert not [m for m in meas("987813") if m["variable_code"].startswith("ice_content")]
    assert not [m for m in meas("884689") if m["variable_code"].startswith("ice_content")]


def test_whole_degree_coordinates_keep_their_precision():
    """Treat 863695: 23 of 478 coordinate pairs end in '.000' (expected about 0.5 by chance at 0.001 deg), so a
    whole-degree print is a real whole-degree (+-0.5 deg) coordinate; the rule is unchanged (P3-07 point)"""
    assert pa.coord_uncertainty_m("62.720", "-121.000", 62.72) > 20000
    assert pa.coord_uncertainty_m("62.720", "-121.150", 62.72) < 2000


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
