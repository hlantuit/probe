"""Round-4 audit fixes: PANGAEA loader
(hpc/pangaea_adapter.py, hpc/pangaea_param_map_extra.csv), central units (schema/gidb/units.py) and central corrections
(hpc/corrections.py). Adapter tests run on the real PANGAEA tables (harvest_databases/raw/pangaea/<id>/data.tab), as in
test_pangaea_round3.py; units and corrections tests use small dicts and an in-memory database.

    python -m pytest hpc/tests/test_round4_pangaea.py      (or: python -B hpc/tests/test_round4_pangaea.py)

PSDB defaults to the project root (laptop); DATA to a temporary folder. Datasets missing locally are skipped.
"""
import functools
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.gettempdir())
sys.path.insert(0, str(ROOT / "hpc"))
import corrections  # noqa: E402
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


def apply(m, canonical, others=()):
    m = dict(m)
    units.apply(m, canonical=canonical, bundle_measurements=[m, *others])
    return m


# --- B1 units (schema/gidb/units.py) ------------------------------------------------------------------------------------
def test_asymmetric_age_error_ka_plus_minus():
    """877882 'Age e + [ka +]' 0.25 -> 250 yr (pangaea_011/038/152)"""
    for u in ("ka +", "ka -", "ka+"):
        m = apply({"variable_code": "radiocarbon_age_error", "unit_as_given": u, "value_num": 0.25}, None)
        assert m["unit_norm"] == "yr" and abs(m["value_norm"] - 250) < 1e-9, m
    m = apply({"variable_code": "irsl_age", "statistic": "sd", "unit_as_given": "ka -", "value_num": 1.2}, "yr_BP")
    assert abs(m["value_norm"] - 1200) < 1e-9


def test_pm_error_takes_the_age_of_its_row():
    """804606: 'Age e [±]' after a 14C [ka] and a calibrated [ka BP] age, only one filled per row"""
    age = {"sample_id": "s", "occurrence_id": "o", "variable_code": "radiocarbon_age", "statistic": "value", "unit_as_given": "ka",
           "value_num": 1.69}
    err = {"sample_id": "s", "occurrence_id": "o", "variable_code": "calibrated_age", "statistic": "sd", "unit_as_given": "±",
           "value_num": 0.06}
    m = apply(err, "cal_yr_BP", [age])
    assert abs(m["value_norm"] - 60) < 1e-9 and "'ka'" in m["normalisation"]
    other_row = dict(age, occurrence_id="o2")
    assert apply(err, "cal_yr_BP", [other_row]).get("value_norm") is None


def test_pm_error_of_a_value_without_unit():
    """F14C, BIT, C/N std dev [±]: the value has no unit -> dimensionless; a percent variable is not reached that way"""
    f = {"sample_id": "s", "variable_code": "f14c", "statistic": "value", "unit_as_given": None, "value_num": 0.5}
    e = {"sample_id": "s", "variable_code": "f14c", "statistic": "sd", "unit_as_given": "±", "value_num": 0.004}
    m = apply(e, "dimensionless", [f])
    assert m["unit_norm"] == "dimensionless" and m["value_norm"] == 0.004
    t = {"sample_id": "s", "variable_code": "total_organic_carbon", "statistic": "value", "unit_as_given": None, "value_num": 2}
    e2 = {"sample_id": "s", "variable_code": "total_organic_carbon", "statistic": "sd", "unit_as_given": "±", "value_num": 0.1}
    assert apply(e2, "percent", [t]).get("value_norm") is None


def test_ka_age_error_pm_still_x1000():
    """Treat 863692 0.12 ka -> 120 yr (HC005): unchanged"""
    a = {"sample_id": "s", "variable_code": "radiocarbon_age", "statistic": "value", "unit_as_given": "ka", "value_num": 4.32}
    e = {"sample_id": "s", "variable_code": "radiocarbon_age_error", "statistic": "value", "unit_as_given": "±", "value_num": 0.12}
    assert abs(apply(e, None, [a])["value_norm"] - 120) < 1e-9


def test_volume_fraction_to_percent():
    """969456 'VWC [cm**3/cm**3]' 0.40 = 40 % (pangaea_029)"""
    for u in ("cm**3/cm**3", "m**3/m**3", "cm3/cm3"):
        m = apply({"variable_code": "water_content_volumetric", "unit_as_given": u, "value_num": 0.40}, "percent")
        assert m["unit_norm"] == "percent" and abs(m["value_norm"] - 40) < 1e-9
    assert apply({"variable_code": "total_organic_carbon", "unit_as_given": "cm**3/cm**3", "value_num": 0.4},
                 "g_per_cm3").get("value_norm") is None


def test_per_soc_mass_ratio():
    """970422 'CO2-C/SOC aerob [mg/g]' and its '±' sd (864820) -> mg_per_g_SOC (pangaea_157); without SOC in the name: no"""
    v = {"sample_id": "s", "variable_code": "co2_production_aerobic", "statistic": "value", "unit_as_given": "mg/g", "value_num": 0.758,
         "variable_as_given": "Carbon dioxide, production, aerobic, CO2-C per mass soil organic carbon (CO2-C/SOC aerob)"}
    m = apply(v, "mg_per_g_SOC")
    assert m["unit_norm"] == "mg_per_g_SOC" and m["value_norm"] == 0.758
    sd = {"sample_id": "s", "variable_code": "co2_production_aerobic", "statistic": "sd", "unit_as_given": "±", "value_num": 0.05,
          "variable_as_given": "Carbon dioxide, production, aerobic, standard deviation (CO2 prod aerob std dev)"}
    assert apply(sd, "mg_per_g_SOC", [v])["value_norm"] == 0.05
    plain = dict(v, variable_as_given="CO2 production per dry soil")
    assert apply(plain, "mg_per_g_SOC")["unit_norm"] != "mg_per_g_SOC"


def test_censored_bound_when_adapter_normalised():
    """literature '>49,000' with unit_norm set by the extractor: the bound is normalised (B11, literature_545/556/617/640)"""
    m = apply({"variable_code": "radiocarbon_age", "unit_as_given": "yr BP", "unit_norm": "yr_BP", "normalisation": "identity",
               "value_as_given": ">49,000", "censoring": "gt", "detection_limit": 49000.0}, "yr_BP")
    assert m["value_low_norm"] == 49000.0 and m.get("value_norm") is None
    m = apply({"variable_code": "radiocarbon_age", "unit_as_given": "ka BP", "unit_norm": "yr_BP", "normalisation": "x1000",
               "censoring": "gt", "detection_limit": 45.0}, "yr_BP")
    assert m["value_low_norm"] == 45000.0


# --- B1, B5 adapter: incubation day, unit kept for the SOC rule -----------------------------------------------------------
def test_incubation_day_is_the_time_axis_970422():
    b = bundle("970422")[0]
    assert not b.get("measurement")
    lab = {s["sample_id"]: s["label"] for s in b["sample"]}
    ser = [s for s in b["series"] if lab[s["sample_id"]] == "1-C-A3"]
    assert len(ser) == 1 and ser[0]["is_cumulative"] == 1 and ser[0]["x_variable"] == "days_of_incubation"
    pts = [p for p in b["series_point"] if p["series_id"] == ser[0]["series_id"]]
    assert len(pts) == 18 and {12.0, 30.0, 48.0} <= {p["x"] for p in pts}      # repeated cumulative values kept


# --- B2 organic N --------------------------------------------------------------------------------------------------------
def test_organic_nitrogen_loaded_818008():
    m = by_col("818008", 'column "N org [mg/kg]"')
    assert len(m) == 10 and {x["variable_code"] for x in m} == {"organic_nitrogen"}


# --- B3 YMCA 922724 ----------------------------------------------------------------------------------------------------
def test_ymca_profiles_fills_and_basis_922724():
    b = bundle("922724")[0]
    sf = {s["label_as_given"]: s for s in b["sampling_feature"]}
    assert "Profile_74_Kytalyk" in sf and "Profile_41_Kytalyk" in sf
    assert (sf["Profile_74_Kytalyk"]["lat"], sf["Profile_74_Kytalyk"]["lon"]) == (70.835, 147.44)     # pangaea_137
    bd = [m for m in b["measurement"] if m["source_locator"] == 'column "BD perma [g/cm**3]"']
    fills = [m for m in bd if m["value_as_given"] in ("0.88000", "0.93000") and m["is_derived"]]
    assert len(fills) >= 70 and all(m["qc_flag"] == "questionable" and "constant fill" in m["derivation"] for m in fills)
    assert all(m["qc_flag"] == "unchecked" for m in bd if m["value_as_given"] == "0.99490")
    # authors' decision 1b: basis not stated, with this table's own evidence in the note
    assert {m["variable_code"] for m in bd} == {"bulk_density_unspecified"}
    note = bd[0]["qc_note"]
    assert "PI decision 1b" in note and "below 0.85 g/cm3" in note and "exceed the dry density" in note
    low = by_col("919059", 'column "BD perma [g/cm**3]"') if (pa.RAW / "919059" / "data.tab").exists() else []
    assert not low or {m["variable_code"] for m in low} == {"bulk_density_unspecified"}
    g = by_col("922724", 'column "Grav ice cont [%] (wt%)"')
    assert g and {m["variable_code"] for m in g} == {"ice_content_gravimetric"} and "dry-mass basis confirmed" in g[0]["qc_note"]


# --- B4 borrowed values 987813 --------------------------------------------------------------------------------------------
def test_borrowed_toc_dbd_987813():
    toc = by_col("987813", 'column "TOC [%]"')
    dbd = by_col("987813", 'column "DBD [g/cm**3]"')
    # R4 rule: borrowed from the reference column (R5, 2026-10-27, adds 'no sample' events and repeated Hg: counted apart)
    r4 = lambda ms: sum(1 for m in ms if m["is_derived"] and "borrowed from another terrain unit" in (m["derivation"] or ""))
    assert r4(toc) == 242 and r4(dbd) == 236
    assert all(m["qc_flag"] == "questionable" for m in toc + dbd if m["is_derived"])
    assert not any("borrowed from another" in (m["derivation"] or "") for m in by_col("987813", 'column "Hg [µg/kg]"'))


# --- B6 finest class 823389 ----------------------------------------------------------------------------------------------
def test_finest_lt_class_823389():
    m = by_col("823389", 'column "<32 µm [%]"')
    assert len(m) == 159 and {x["variable_code"] for x in m} == {"grain_size_class_fraction"}
    assert "finest class" in m[0]["qc_note"]


# --- B7 commented Sample ID 947819 ---------------------------------------------------------------------------------------
def test_replicates_with_their_own_sample_id_947819():
    labs = {s["label"] for s in samples("947819")}
    assert {"Sii_2_Bog_0-5", "Sii_3_Bog_0-5", "Sii_7_Bog_0-5", "Sii_10_Bog_0-5"} <= labs


# --- B8 continuation rows 919524 -----------------------------------------------------------------------------------------
def test_continuation_rows_919524():
    b = bundle("919524")[0]
    assert len(b["sample"]) == 18
    lab = {m["value_as_given"]: m["sample_id"] for m in b["measurement"] if m["variable_code"] == "lab_code"}
    assert lab["GrA-19202"] == lab["GrA-19166"] == lab["SNU02-146"]               # three dates of 377-YuV/l
    assert lab["SNU02-126"] == lab["GrA-19181"]                                       # 377-YuV/35 (pangaea_089)
    occ = [o for o in b["occurrence"] if o.get("extra_as_given") and "continuation" in o["extra_as_given"]]
    assert len(occ) == 9
    assert len(bundle("919522")[0]["sample"]) == 1                    # four dated fractions of the one sample 316-YuV/9
    nolab = bundle("927867")[0]                      # a closing row of literature values (no Lab label) is no continuation
    assert not [o for o in nolab["occurrence"] if o.get("extra_as_given") and "continuation" in o["extra_as_given"]]


# --- B12 qualitative HCl test 611415 --------------------------------------------------------------------------------------
def test_hcl_reaction_not_a_carbonate_content_611415():
    assert not [m for m in meas("611415") if m["variable_code"] == "calcium_carbonate"]
    assert any("HCl reaction" in r for (_, c, r) in bundle("611415")[2] if c.startswith("Carb"))


# --- age error of the row's own age 804606 ------------------------------------------------------------------------------
def test_age_error_pairs_with_the_age_on_its_row_804606_56565():
    e = by_col("804606", 'column "Age e [±]"')
    assert Counter(m["variable_code"] for m in e)["radiocarbon_age_error"] > 4000
    two = [m for m in meas("56565") if m["qc_note"] and "only age on this row" in m["qc_note"]]
    assert not two                                   # two errors after two ages pair by position


def test_method_comment_gives_the_row_dating_method_863692():
    """Treat 863692 'Method comm' '210Pb' rows (ages -0.023 ka ...) are 210Pb ages, not 14C (new in R4)"""
    c = Counter((m["variable_code"], m["statistic"]) for m in meas("863692") if "age" in m["variable_code"])
    # 'Age std e' = 'Age, dated standard error': statistic se since R5 (2026-10-27; was sd)
    assert c[("pb210_age", "value")] >= 180 and c[("pb210_age", "se")] >= 180 and c[("radiocarbon_age", "value")] > 1000


# --- authors' decision 2c: ice / pore water under the Sample ID of a sediment sample = its child -----------------------------------
def build_seq(pids):
    """build datasets in order with one registry, as main() does -> {pid: bundle}, child -> parent links"""
    mapping, rules, canon = env()
    reg, out, links = {}, {}, {}
    for pid in pids:
        if not (pa.RAW / pid / "data.tab").exists():
            skip(f"PANGAEA {pid} not harvested here")
        b, _, r = pa.build_bundle(pid, mapping, rules, canon, Counter(), Counter(), reg)
        reg.update(r)
        out[pid] = b
        for ch, par in b.get("_parent_links", {}).items():
            links.setdefault(ch, (par, pid))
    return out, links


def test_ice_record_is_child_of_the_sediment_sample_either_order():
    # peat (919169) loads before its segregated ice (919173, 937334): the ice is one sample, child of the peat
    bs, links = build_seq(["919169", "919173", "937334"])
    peat = {s["label"]: s for s in bs["919169"]["sample"]}["363-YuV/186"]
    ice = [s for pid in ("919173", "937334") for s in bs[pid]["sample"] if s["label"] == "363-YuV/186"]
    assert ice and {s["material_type_code"] for s in ice} == {"MAT_ICE"} and len({s["sample_id"] for s in ice}) == 1
    assert links[ice[0]["sample_id"]][0] == peat["sample_id"] and peat["material_type_code"] == "MAT_ORG"
    # ice (926031) loads before the deposit (926036): the link is made by the later dataset (pangaea_107)
    bs, links = build_seq(["926031", "926036"])
    i43 = {s["label"]: s for s in bs["926031"]["sample"]}["43"]
    s43 = {s["label"]: s for s in bs["926036"]["sample"]}["43"]
    assert i43["sample_id"] != s43["sample_id"] and links[i43["sample_id"]] == (s43["sample_id"], "926036")


def test_apply_parent_links_inherits_the_position():
    c = sqlite3.connect(":memory:")
    c.executescript("""
      CREATE TABLE sample (sample_id TEXT, sf_id TEXT, label TEXT, parent_sample_id TEXT, sample_kind TEXT, preparation_as_given TEXT,
        note TEXT);
      CREATE TABLE position (position_id TEXT, sample_id TEXT, axis TEXT, value REAL, top REAL, bottom REAL, unit TEXT);
      INSERT INTO sample VALUES ('sed', 'f', '43', NULL, 'field_sample', NULL, NULL), ('ice', 'f', '43', NULL, 'field_sample', NULL, 'x'),
                                ('far', 'g', '43', NULL, 'field_sample', NULL, NULL);
      INSERT INTO position VALUES ('p1', 'sed', 'depth_below_surface', 13.5, NULL, NULL, 'm'),
                                  ('p2', 'ice', 'depth_below_surface', 13.5, NULL, NULL, 'm'),
                                  ('p3', 'ice', 'height_above_base', 1.0, NULL, NULL, 'm');""")
    res = pa.apply_parent_links(c, {"ice": ("sed", "926036"), "far": ("sed", "x")})
    assert res == {"children": 1, "positions_inherited": 1, "not_linked": 1}       # another feature: not linked
    assert c.execute("SELECT parent_sample_id, sample_kind FROM sample WHERE sample_id='ice'").fetchone() == ("sed", "subsample")
    assert {r[0] for r in c.execute("SELECT axis FROM position WHERE sample_id='ice'")} == {"height_above_base"}
    assert "own position as given: depth_below_surface 13.5 m" in c.execute("SELECT note FROM sample WHERE sample_id='ice'").fetchone()[0]


# --- literature cells: decimal comma beside a decimal-comma uncertainty (ru:msu_2309 p179 Table 1) -------------------------
def test_norm_number_decimal_comma_from_the_uncertainty():
    import extract_tables_common as C
    n = C.norm_number("0,724± 0,026")
    assert (n["text"], n["unc"]) == ("0.724", "0.026")
    n = C.norm_number("30,929 ±0,026")
    assert (n["text"], n["unc"]) == ("30.929", "0.026")
    n = C.norm_number("24,800 ± 1,300")                       # both thousands groups (the uncertainty was read as 1.3)
    assert (n["text"], n["unc"]) == ("24800", "1300")
    assert C.norm_number("27,914±98")["text"] == "27914" and C.norm_number(">50,000")["text"] == ">50000"
    assert C.norm_number("1,234")["text"] == "1234" and C.norm_number("0,345")["text"] == "0.345"


# --- B2 / B9 / B10 corrections.py -----------------------------------------------------------------------------------------
def _db():
    c = sqlite3.connect(":memory:")
    c.executescript("""
      CREATE TABLE measurement (measurement_id TEXT, sample_id TEXT, source_id TEXT, variable_code TEXT, variable_as_given TEXT,
        value_num REAL, value_norm REAL, aggregate_id TEXT, qc_note TEXT, qc_flag TEXT, normalisation TEXT, censoring TEXT);
      CREATE TABLE site (site_id TEXT, lat REAL, lon REAL, location_uncertainty_m REAL, note TEXT, geom BLOB);
      CREATE TABLE sampling_feature (sf_id TEXT, site_id TEXT, lat REAL, lon REAL, location_uncertainty_m REAL, note TEXT, geom BLOB);
      CREATE TABLE sample (sample_id TEXT, sf_id TEXT);
      CREATE TABLE occurrence (occurrence_id TEXT, entity_kind TEXT, entity_id TEXT, source_id TEXT, lat_as_given TEXT, lon_as_given TEXT);""")
    return c


def _ins(c, mid, s, src, var, vag, x):
    c.execute("INSERT INTO measurement (measurement_id, sample_id, source_id, variable_code, variable_as_given, value_num, value_norm, "
              "qc_flag, normalisation) VALUES (?,?,?,?,?,?,?, 'unchecked', 'identity')", (mid, s, src, var, vag, x, x))


def test_cn_basis_tc_partner_organic_n_and_inverted_rows():
    c = _db()
    for k, (tc, tn) in enumerate([(5.0, 0.4), (3.0, 0.2), (8.0, 0.5), (2.0, 0.2)]):     # HC057 832973: TC and TN only
        _ins(c, f"a{k}", f"s{k}", "src:a", "total_carbon", "TC", tc)
        _ins(c, f"an{k}", f"s{k}", "src:a", "total_nitrogen", "TN", tn)
        _ins(c, f"ar{k}", f"s{k}", "src:a", "toc_tn_ratio_mass", "C/N", round(tc / tn, 2))
    for k, (toc, n) in enumerate([(0.414, 0.0182), (0.447, 0.0287), (0.396, 0.0211)]):    # 818008: TOC / N org
        _ins(c, f"b{k}", f"t{k}", "src:b", "total_organic_carbon", "TOC", toc)
        _ins(c, f"bn{k}", f"t{k}", "src:b", "organic_nitrogen", "N org", n)
        _ins(c, f"br{k}", f"t{k}", "src:b", "cn_ratio_atomic", "C/N", round(toc / n, 1))     # as the adapter loads 'C/N'
    for k in range(4):                                                                     # 877882: one row prints TN/TOC
        _ins(c, f"c{k}", f"u{k}", "src:c", "total_organic_carbon", "TOC", 5.68)
        _ins(c, f"cn{k}", f"u{k}", "src:c", "total_nitrogen", "TN", 0.462)
        _ins(c, f"cr{k}", f"u{k}", "src:c", "toc_tn_ratio_mass", "TOC/TN", 0.081 if k == 0 else 12.3)
    out = {}
    corrections.cn_basis(c, out)
    v = dict(c.execute("SELECT measurement_id, variable_code FROM measurement").fetchall())
    assert {v[f"ar{k}"] for k in range(4)} == {"tc_tn_ratio_mass"}
    assert {v[f"br{k}"] for k in range(3)} == {"toc_tn_ratio_mass"}
    flag = dict(c.execute("SELECT measurement_id, qc_flag FROM measurement WHERE measurement_id LIKE 'cr%'").fetchall())
    assert flag == {"cr0": "questionable", "cr1": "unchecked", "cr2": "unchecked", "cr3": "unchecked"}
    assert v["cr1"] == "toc_tn_ratio_mass"
    corrections.cn_basis(c, {})                                                           # idempotent
    assert c.execute("SELECT COUNT(*) FROM measurement WHERE qc_note LIKE '%cn_inverted%cn_inverted%'").fetchone()[0] == 0


def test_row_points_widen_the_radius_968906():
    c = _db()
    c.execute("INSERT INTO site VALUES ('st', 72.369833, 126.476833, 10, NULL, NULL)")
    c.execute("INSERT INTO sampling_feature VALUES ('sf', 'st', 72.369833, 126.476833, 10, NULL, NULL)")
    c.execute("INSERT INTO sample VALUES ('s1', 'sf')")
    c.execute("INSERT INTO occurrence VALUES ('o1', 'sample', 's1', 'src:pangaea:968906', '72.37194', '126.48361')")
    c.execute("INSERT INTO site VALUES ('st2', 70.0, 100.0, 10, NULL, NULL)")
    c.execute("INSERT INTO sampling_feature VALUES ('sf2', 'st2', 70.0, 100.0, 10, NULL, NULL)")
    c.execute("INSERT INTO sample VALUES ('s2', 'sf2')")
    c.execute("INSERT INTO occurrence VALUES ('o2', 'sample', 's2', 'src:x', '71.0', '100.0')")       # 111 km: listed only
    res = corrections.row_points(c)
    r = c.execute("SELECT location_uncertainty_m, note FROM sampling_feature WHERE sf_id='sf'").fetchone()
    assert 330 <= r[0] <= 400 and "[audit-fix:site_widen]" in r[1]
    assert c.execute("SELECT location_uncertainty_m FROM site WHERE site_id='st'").fetchone()[0] == r[0]
    assert c.execute("SELECT location_uncertainty_m FROM sampling_feature WHERE sf_id='sf2'").fetchone()[0] == 10
    assert res["row_points_beyond_5km_not_changed"] == 1
    corrections.row_points(c)
    assert c.execute("SELECT note FROM sampling_feature WHERE sf_id='sf'").fetchone()[0].count("site_widen") == 1


def test_identity_check_reports_only():
    c = _db()
    _ins(c, "m1", "s", "src:a", "x", "x", 2.0)
    c.execute("UPDATE measurement SET value_norm = 20 WHERE measurement_id = 'm1'")
    _ins(c, "m2", "s", "src:a", "x", "x", 3.0)
    c.execute("UPDATE measurement SET value_norm = NULL WHERE measurement_id = 'm2'")
    out = {}
    corrections.identity_check(c, out)
    assert out["identity_check"]["value_norm_differs"] == 1 and out["identity_check"]["value_norm_empty"] == 1
    assert c.execute("SELECT value_norm FROM measurement WHERE measurement_id = 'm1'").fetchone()[0] == 20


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
