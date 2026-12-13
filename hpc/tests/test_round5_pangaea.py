"""Round-5 audit fixes: PANGAEA loader (hpc/pangaea_adapter.py,
hpc/pangaea_param_map_extra.csv) and central units (schema/gidb/units.py). Adapter tests run on the real PANGAEA tables
(harvest_databases/raw/pangaea/<id>/data.tab), as in test_round4_pangaea.py; units tests use small dicts.

    python -B hpc/tests/test_round5_pangaea.py      (or: python hpc/tests/run_all.py hpc/tests/test_round5_pangaea.py)

PSDB defaults to the project root (laptop); DATA to a temporary folder. Datasets missing locally are skipped.
"""
import functools
import json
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
    return b, unmapped, skipped


def meas(pid):
    return bundle(pid)[0].get("measurement", [])


def by_col(pid, loc):
    return [m for m in meas(pid) if m["source_locator"] == loc]


def samples(pid):
    return bundle(pid)[0].get("sample", [])


def skipped_reasons(pid, col):
    return [r for (p, c, r), n in bundle(pid)[2].items() if c == col and n]


def apply(m, canonical, others=()):
    m = dict(m)
    units.apply(m, canonical=canonical, bundle_measurements=[m, *others])
    return m


# --- item 1: columns never loaded -----------------------------------------------------------------------------------------
def test_dissolved_ion_columns_847262_881465():
    """Ba2+, Sr2+, F-, TP -> element_concentration_dissolved; Si(OH)4 -> si_dissolved; 0.00 -> not detected"""
    for loc in ('column "Ba2+ [µg/l]"', 'column "Sr2+ [µg/l]"', 'column "F- [µg/l]"', 'column "TP [mg/l]"'):
        ms = by_col("847262", loc)
        assert ms and {m["variable_code"] for m in ms} == {"element_concentration_dissolved"}, loc
    si = by_col("881465", 'column "Si(OH)4 [µg/l]"')
    assert len(si) == 24 and {m["variable_code"] for m in si} == {"si_dissolved"}
    no3 = [m for m in by_col("881465", 'column "[NO3]- [mg/l]"') if m["value_as_given"] == "0.00"]
    assert no3 and all(m["value_num"] is None and m["censoring"] == "not_detected" for m in no3)


def test_clay_om_and_water_loss_basis():
    assert len(by_col("988280", 'column "Clay [%]"')) == 26 and \
        {m["variable_code"] for m in by_col("988280", 'column "Clay [%]"')} == {"clay_fraction"}
    om = by_col("890490", 'column "OM [%]"')
    assert om and {m["variable_code"] for m in om} == {"organic_matter_content"}
    wl = [m for m in meas("967494") if m["source_locator"].startswith('column "Water loss dry wgt [%]')]
    assert len(wl) == 346 and {m["variable_code"] for m in wl} == {"water_content_gravimetric_wet"}
    assert not [m for m in meas("967494") if m["source_locator"].startswith('column "Water loss dry wgt [g]')]


def test_cpeat_carbon_is_loi_based_927763():
    c = by_col("927763", 'column "C [%]"')
    assert len(c) == 27 and {m["variable_code"] for m in c} == {"organic_carbon_from_loi"}
    assert all(m["is_derived"] == 1 and "x LOI" in m["derivation"] for m in c)


def test_d13c_of_dated_fraction_and_sampling_year_919524():
    d = by_col("919524", 'column "δ13C [‰ PDB]"')
    assert len(d) == 26 and {m["variable_code"] for m in d} == {"d13c_toc"} and all("dated" in m["qc_note"] for m in d)
    assert "1985" in {s["collection_date"] for s in samples("919524")}       # 'Sampling date' = '1985' (sampling year)


def test_sulfate_as_s_937334():
    s = by_col("937334", 'column "S in SO4*2- [mg/l]"')
    assert len(s) == 55 and {m["variable_code"] for m in s} == {"so4"}
    m = apply({"variable_code": "so4", "unit_as_given": "mg/l", "value_num": 3.3,
               "variable_as_given": "Sulfur in sulfate (S in SO4*2-)"}, "mg_per_L")
    assert m["unit_norm"] == "mg_per_L" and abs(m["value_norm"] - 3.3 * 96.06 / 32.06) < 1e-9


# --- item 2: 804606 errors of the age on their row ------------------------------------------------------------------------
def test_calendar_age_other_than_radiocarbon_804606():
    v = Counter((m["variable_code"], m["statistic"]) for m in meas("804606") if "Age" in m["source_locator"])
    assert v[("age_unspecified", "value")] == 3704 and v[("age_unspecified", "sd")] == 3704
    assert v[("radiocarbon_age_error", "value")] == 4114 and not v[("calibrated_age", "sd")]


# --- item 3: replicates merged on Event + depth ---------------------------------------------------------------------------
def test_rows_told_apart_by_a_column_979905_873764_927867():
    assert len(samples("979905")) == 43                     # Palsa 2 / Palsa 8 at one depth: own samples
    assert len(samples("873764")) == 16                     # five moss species with Sample ID '2'
    iw7 = [s for s in samples("927867") if s["label"] == "Ice wedge 7"]
    assert len(iw7) == 4                                    # four lab samples
    # several dates of one sample in a dating table stay one sample (lab number not used there)
    assert len(samples("919524")) == 18


def test_core_id_before_bare_core_863692():
    sfs = {s["label_as_given"] for s in bundle("863692")[0]["sampling_feature"]}
    assert any(x.endswith("/ HOL-JLB-02") for x in sfs) and any(x.endswith("/ HOL-JLB-08") for x in sfs)


# --- item 4: 880718 carbon stock ------------------------------------------------------------------------------------------
def test_carbon_stock_not_loaded_880718():
    assert not by_col("880718", 'column "TOC [kg/m**3]"')
    assert any("stock" in r for r in skipped_reasons("880718", "TOC [kg/m**3]"))
    assert not [p for p in bundle("880718")[0].get("position", []) if p["axis"] == "depth_below_surface"]
    occ = json.loads(bundle("880718")[0]["occurrence"][0]["extra_as_given"])
    assert "thickness" in occ["note"]


# --- item 5: GEOCODE AGE holding 14C ages ---------------------------------------------------------------------------------
def test_geocode_age_with_error_is_14c_921472():
    v = Counter(m["variable_code"] for m in meas("921472"))
    assert v["radiocarbon_age"] == 62 and v["radiocarbon_age_error"] == 62
    assert {s["material_type_code"] for s in samples("921472")} >= {"MAT_ORG"}      # 'Black peat', 'Brown peat'


# --- item 6: YMCA computed BD ---------------------------------------------------------------------------------------------
def test_ymca_bd_from_absolute_ice_and_toc_922724():
    bd = by_col("922724", 'column "BD perma [g/cm**3]"')
    der = Counter(("abs" if "1 - " in (m["derivation"] or "") else "toc" if "0.007526" in (m["derivation"] or "") else
                   "other") for m in bd if m["is_derived"])
    assert der["abs"] >= 79 and der["toc"] >= 300


# --- item 7: material from the row ----------------------------------------------------------------------------------------
def test_dated_material_and_mineral_base():
    mats = Counter(s["material_type_code"] for s in samples("863692"))
    assert mats["MAT_ORG"] > 500                            # 'bulkPeat'
    base = [s for s in samples("927975") if s["material_type_code"] == "MAT_SED"]
    assert base and all("loss on ignition" in s["note"] for s in base)   # (decision of the authors, 2026-10-29) LOI < 20.7 %: mineral at any factor


# --- item 8: variables and units ------------------------------------------------------------------------------------------
def test_skips_810041_846274_887781():
    assert not by_col("810041", 'column "Shear str [kPa]"')
    assert not by_col("846274", 'column "CO2 [µmol/l]"') and not by_col("846274", 'column "[SO4]2- [mmol/l]"')
    assert len(by_col("846274", 'column "[SO4]2- [mg/l]"')) == 80
    assert not [m for m in meas("887781") if "per mass TOC" in m["source_locator"] and m["variable_code"] == "brgdgt_concentration"]
    dbd = [m for m in by_col("846274", 'column "DBD [g/cm**3]"') if m["qc_flag"] == "questionable"]
    assert len(dbd) == 16


def test_model_age_hpd_se_and_old_210pb():
    assert {m["variable_code"] for m in by_col("933102", 'column "Age [ka BP]"')} == {"age_unspecified"}
    assert {m["statistic"] for m in by_col("873563", 'column "Age e [±]"')} == {"range"}
    pb = [m for m in meas("863692") if m["variable_code"] == "pb210_age"]
    assert {m["statistic"] for m in pb if m["source_locator"].startswith('column "Age std e')} == {"se"}
    assert sum(m["qc_flag"] == "questionable" for m in pb) == 13


def test_units_ad_psu_pci_kpa_uncertainty():
    m = apply({"variable_code": "calibrated_age", "unit_as_given": "a AD/CE", "value_num": 451.0, "statistic": "value",
               "sample_id": "s", "occurrence_id": "o"}, "cal_yr_BP")
    assert m["unit_norm"] == "cal_yr_BP" and m["value_norm"] == 1499.0
    e = apply({"variable_code": "calibrated_age", "unit_as_given": "±", "value_num": 112.0, "statistic": "range",
               "sample_id": "s", "occurrence_id": "o"}, "cal_yr_BP",
              [{"variable_code": "calibrated_age", "unit_as_given": "a AD/CE", "value_num": 451.0, "statistic": "value",
                "sample_id": "s", "occurrence_id": "o"}])
    assert e["value_norm"] == 112.0
    assert apply({"variable_code": "salinity", "unit_as_given": "PSU", "value_num": 29.2}, "g_per_kg")["value_norm"] == 29.2
    assert abs(apply({"variable_code": "cs137_activity", "unit_as_given": "pCi/gm", "value_num": 1.0}, None)["value_norm"] - 37) < 1e-9
    assert apply({"variable_code": "shear_strength_frozen", "unit_as_given": "kPa", "value_num": 3.0}, None)["unit_norm"] == "kPa"
    f = apply({"variable_code": "f14c", "unit_as_given": "pmC", "value_num": 105.06, "uncertainty": 0.51}, "dimensionless")
    assert abs(f["value_norm"] - 1.0506) < 1e-9 and "uncertainty 0.0051" in f["normalisation"]
    s = apply({"variable_code": "si_dissolved", "unit_as_given": "µg/l", "value_num": 1001,
               "variable_as_given": "Silicate (Si(OH)4)"}, "mg_per_L")
    assert s.get("value_norm") is None and "Si(OH)4" in s["normalisation"]


def test_flagged_cells_882619():
    fl = [m for m in meas("882619") if m["value_as_given"].startswith(("#", "?"))]
    assert fl and all(m["qc_flag"] == "questionable" and m["value_num"] is not None for m in fl)
    assert any(m["value_as_given"] == "#50" and m["value_num"] == 50 for m in fl)


# --- item 9: derived or non-field rows ------------------------------------------------------------------------------------
def test_derived_rows_987813_927717_968906_847262():
    hg = [m for m in meas("987813") if m["source_locator"] == 'column "Hg [µg/kg]"' and m["is_derived"]]
    assert len(hg) == 36
    rep = [m for m in by_col("927717", 'column "DBD [g/cm**3]"') if m["is_derived"]]
    assert len(rep) >= 184                                  # 184 rows repeat the row above (+ assigned densities)
    fill = [m for m in by_col("968906", 'column "DBD [g/cm**3]"') if m["value_as_given"] == "1.55"]
    assert len(fill) == 28 and all(m["is_derived"] and m["qc_flag"] == "questionable" for m in fill)
    wd = [m for m in by_col("847262", 'column "Water dm [%]"') if m["qc_flag"] == "questionable"]
    assert len(wd) == 19


# --- item 10: area coordinates --------------------------------------------------------------------------------------------
def test_area_centre_radius_968906():
    sf = [s for s in bundle("968906")[0]["sampling_feature"] if s["label_as_given"].startswith("Mackenzie_12-84-3")]
    assert sf and all(s["location_uncertainty_m"] >= 50_000 and s["uncertainty_basis"] == "stated_by_source" for s in sf)


# --- the authors scope decisions 2026-10-27 ----------------------------------------------------------------------------------------
def test_pi_scope_tags_53300_905905():
    tags = Counter((s["note"].split("[scope:out:other: ")[1].split(" (PI")[0] if "[scope:out:other: " in s["note"] else "in")
                   for s in samples("53300"))
    assert tags["living plant"] > 50 and tags["river sediment"] > 5 and tags["in"] > 20
    kinds = Counter(s["note"].split("[scope:out:")[1].split("]")[0] for s in samples("53300") if "[scope:out:" in s["note"])
    assert kinds["lake: lake sediment"] == 5 and kinds["marine: fjord sediment"] == 1 and kinds["other: coal"] == 4
    assert kinds["water: snow / surface meltwater"] == 2 and kinds["other: animal droppings"] == 3
    assert not [s for s in samples("905911") if "laboratory incubation" not in s["note"]]       # same PSI incubations
    a517 = [s for s in samples("53300") if s["label"] == "Notholt_A/517"]
    assert len(a517) == 2 and sum("river sediment" in s["note"] for s in a517) == 1
    inc = [s for s in samples("905905") if "laboratory incubation" in s["note"]]
    assert len(inc) == 40 and all(s["label"].startswith("PSI-") for s in inc)


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("pass", name)
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ in ("Skipped", "Skipped"):
                    print("skip", name, e)
                    continue
                fails += 1
                print("FAIL", name, type(e).__name__, str(e)[:300])
    sys.exit(1 if fails else 0)
