"""Source-complete review fixes (P1-P5.md, ; decisions of the authors of 2026-10-27): PANGAEA loader
(hpc/pangaea_adapter.py, hpc/pangaea_param_map_extra.csv). Tests run on the real PANGAEA tables (harvest_databases/raw/pangaea/<id>/
data.tab), as in test_round5_pangaea.py; datasets missing locally are skipped.

    python -B hpc/tests/run_all.py hpc/tests/test_sc_pangaea.py      (PSDB defaults to the project root, DATA to a temporary folder)
"""
import functools
import os
import re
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


def build(pid, registry=None):
    if not (pa.RAW / pid / "data.tab").exists():
        skip(f"PANGAEA {pid} not harvested here")
    mapping, rules, canon = env()
    unmapped, skipped = Counter(), Counter()
    b, _, reg = pa.build_bundle(pid, mapping, rules, canon, unmapped, skipped, registry if registry is not None else {})
    return b, unmapped, skipped, reg


@functools.lru_cache(maxsize=None)
def bundle(pid):
    return build(pid)


def meas(pid):
    return bundle(pid)[0].get("measurement", [])


def samples(pid):
    return bundle(pid)[0].get("sample", [])


def features(pid):
    return bundle(pid)[0].get("sampling_feature", [])


def by_col(pid, prefix):
    return [m for m in meas(pid) if m["source_locator"].startswith(f'column "{prefix}')]


def skipped_reasons(pid, col_prefix):
    return {r: n for (p, c, r), n in bundle(pid)[2].items() if c.startswith(col_prefix) and n}


# --- 1. frozen state (authors' decision A) ---------------------------------------------------------------------------------------------
def test_frozen_state_columns():
    st = Counter(s["frozen_state"] for s in samples("863695"))           # Code (Frozen/Unfrozen): F 1878 / U 6602
    assert st["frozen"] == 1878 and st["unfrozen"] == 6602
    assert all(s["physical_status"] == "unknown" for s in samples("863695"))     # curation state untouched
    assert any(s["frozen_state_as_given"] == "Code (Frozen/Unfrozen): F" for s in samples("863695"))
    st = Counter(s["frozen_state"] for s in samples("968906"))           # Samp type 1=active layer, 2=permafrost, 3=undefined
    assert st["frozen"] == 934 and st["unfrozen"] == 693 and st[None] == 13
    st = Counter(s["frozen_state"] for s in samples("967494"))           # Comment 'Active layer' / 'Permafrost'
    assert st["frozen"] == 264 and st["unfrozen"] == 84
    st = Counter(s["frozen_state"] for s in samples("987813"))           # al / p
    assert st["frozen"] == 398 and st["unfrozen"] == 110


def test_frozen_state_from_event_comment_845551():
    rng = pa.frozen_ranges("SIPRE permafrost corer for frozen section (0-268 cm); piston hammer corer for unfrozen section (268-393 cm)")
    assert [(a, b, s) for a, b, s, _ in rng] == [(0.0, 2.68, "frozen"), (2.68, 3.93, "unfrozen")]
    st = Counter(s["frozen_state"] for s in samples("845551"))
    assert st["frozen"] > 250 and st["unfrozen"] > 240 and st["frozen"] + st["unfrozen"] == len(samples("845551"))
    assert pa.frozen_word("Thawed") == "unfrozen" and pa.frozen_word("half-frozen") == "partially_frozen"
    assert pa.frozen_word("2", {"2": "permafrost"}) == "frozen" and pa.frozen_word("Lacustrine") is None


# --- 2. positions --------------------------------------------------------------------------------------------------------------
def test_padded_decimals():
    assert 500 < pa.coord_uncertainty_m("56.630", "-76.130", 56.63) < 1000            # Treat: 0.01 deg, not 0.001 deg
    assert 500 < pa.coord_uncertainty_m("74.0600", "136.0800", 74.06) < 1000         # YMCA
    assert pa.coord_uncertainty_m("72.57278", "127.18639", 72.57) < 5                # 5 real decimals unchanged
    radii = [f["location_uncertainty_m"] for f in features("863695")]
    assert sum(r < 100 for r in radii) < 20                                       # was >= 629 features at 56-66 m


def test_header_and_data_rows_disagree():
    f = [x for x in features("968906") if x["label_as_given"].startswith("LD98-D08")]
    assert f and f[0]["location_uncertainty_m"] > 1000 and f[0]["uncertainty_basis"] == "inferred_from_conflicting_sources"
    f = {x["label_as_given"]: x for x in features("987813")}
    assert f["Herschel_Island_E_10"]["location_uncertainty_m"] > 1400 and f["Herschel_Island_N_6"]["location_uncertainty_m"] > 10000


def test_rows_with_another_events_coordinates_863692():
    f = {x["label_as_given"]: x for x in features("863692")}
    assert "La_Grande_Riviere-LG3 / BEA-LG1-1" not in f and "La_Grande_Riviere-LG3 / BEA-LG2-1" not in f   # rows #102/103
    assert "La_Grande_Riviere-LG1 / BEA-LG1-1" in f and "La_Grande_Riviere-LG2 / BEA-LG2-1" in f
    assert (round(f["NOVO-USP / BLY-NVU-03"]["lat"], 3), round(f["NOVO-USP / BLY-NVU-03"]["lon"], 3)) == (56.617, 84.167)
    kuk = [x for x in features("863692") if x["label_as_given"].startswith("Kukjuk / VAR-KUK")]
    assert kuk and all(abs(x["lat"] - 69.49) < 0.01 for x in kuk)                       # not the Thelon-Kazan point
    fixed = [o for o in bundle("863692")[0]["occurrence"] if "position_fix" in (o["extra_as_given"] or "")]
    assert len(fixed) >= 9


def test_shared_site_point_615810():
    r = Counter(f["location_uncertainty_m"] for f in features("615810"))
    assert r[2000.0] == 35


def test_bbg2_joins_963940():
    a = {x["sf_id"] for x in features("963940") if x["label_as_given"] == "Bbg_2"}
    b = {x["sf_id"] for x in features("963953") if x["label_as_given"] == "Bbg_2"}
    assert a and a == b
    sa = {s["sample_id"] for s in samples("963940")}
    assert sum(s["sample_id"] in sa for s in samples("963953") if s["sf_id"] in a) == 20


def test_event_cell_shuffled_936570():
    assert len(features("936570")) == 61                                          # was 119 features for 61 events
    assert len(samples("936570")) >= 360                                          # rows of other studies are not merged


# --- 3. columns not loaded -----------------------------------------------------------------------------------------------------
def test_new_columns():
    ec = by_col("615810", "Cond soil/sed")
    assert len(ec) == 416 and {m["variable_code"] for m in ec} == {"electrical_conductivity_water"}
    tp, tk = by_col("936570", "TP [g/kg]"), by_col("936570", "TK [g/kg]")
    assert len(tp) + len(tk) == 150 and {m["variable_code"] for m in tp + tk} == {"element_concentration"}
    assert {m["value_as_given"] for m in tk if m["qc_flag"] == "questionable"} >= {"219.7000000", "182.2000000", "133.6000000"} or \
        sum(m["qc_flag"] == "questionable" for m in tk) >= 3
    wi = by_col("919059", "Ice wedge")
    assert len(wi) == 5 and {m["variable_code"] for m in wi} == {"wedge_ice_content"}
    c = by_col("880718", "C [%]")
    assert len(c) == 328 and all(m["is_derived"] == 1 and m["qc_flag"] == "questionable" for m in c)
    pos = [p for p in bundle("927621")[0]["position"] if p["axis"] == "distance_along_transect"]
    assert len(pos) == 359 and pos[0]["reference"].startswith("Distance (lateral)")


# --- 4. flags and derived values -----------------------------------------------------------------------------------------------
def test_ymca_computed_bd_and_impossible_values_922724():
    bd = by_col("922724", "BD perma")
    assert not [m for m in bd if m["is_derived"] and m["qc_flag"] != "questionable"]
    si = [m for m in meas("922724") if m["value_num"] is not None and m["value_num"] < 0 and m["variable_code"] == "element_concentration"]
    assert len(si) == 2 and all(m["qc_flag"] == "questionable" for m in si)
    ice = [m for m in meas("922724") if m["value_as_given"] == "103.935"]
    assert ice and ice[0]["qc_flag"] == "questionable"


def test_negative_tic_963940_and_modern_results():
    tic = [m for m in meas("963940") if m["variable_code"] == "total_inorganic_carbon" and m["value_num"] is not None and m["value_num"] < 0]
    assert len(tic) == 1 and tic[0]["qc_flag"] == "questionable"
    modern = [m for m in meas("963940") if m["value_text"] == "modern"]
    assert len(modern) == 3 and {m["variable_code"] for m in modern} == {"radiocarbon_age"}
    m = [m for m in meas("919469") if m["value_as_given"] == "#0.000"]
    assert m and m[0]["value_text"] == "modern" and m[0]["qc_flag"] != "questionable"


def test_redating_row_919469():
    labels = [s["label"] for s in samples("919469")]
    assert "SOB14-IW4-8-10*" not in labels and "SOB14-IW4-8-10" in labels
    sid = next(s["sample_id"] for s in samples("919469") if s["label"] == "SOB14-IW4-8-10")
    c = Counter(m["variable_code"] for m in meas("919469") if m["sample_id"] == sid)
    assert c["d18o_water"] == 1 and c["radiocarbon_age"] == 2


def test_impossible_carbon_rows_863695():
    q = [m for m in meas("863695") if "SC 2026-10-27" in (m["qc_note"] or "")]
    tc = [m for m in q if m["variable_code"] == "total_carbon"]
    assert 10 <= len(tc) <= 17 and [m for m in q if m["variable_code"] == "total_nitrogen"]


def test_interpolated_series_927717():
    for col, n in (("DBD", 340), ("C [%]", 340), ("LOI", 250)):   # LOI is printed in whole percent: fewer exact ramps
        ms = by_col("927717", col)
        bad = [m for m in ms if m["is_derived"] and m["qc_flag"] == "questionable"]
        assert len(bad) > n, (col, len(bad))                  # was 184 exact repeats per column
    assert (pa.RAW / "890536" / "data.tab").exists()             # the measured series is harvested (not loaded: see report)


def test_no_sample_comment_987813():
    toc = [m for m in by_col("987813", "TOC") if m["is_derived"]]
    assert len(toc) == 242                                        # only the borrowed values (was 289)
    assert sum(1 for s in samples("987813") if s["label"]) == 508


def test_tephra_863692():
    t = [m for m in meas("863692") if "tephra age" in (m["qc_note"] or "")]
    assert len(t) == 58 and {m["variable_code"] for m in t} == {"age_unspecified"}
    assert not [m for m in meas("863692") if m["variable_code"] == "lab_code" and re.search(r"tephra|ash", m["value_as_given"], re.I)]


def test_dated_objects_and_material_863692():
    assert pa.dated_material_of("Sphagnum_stems")[0] == "MAT_REMAINS" and pa.dated_material_of("PLANT DEBRIS")[0] == "MAT_REMAINS"
    assert pa.dated_material_of("bulk", peat=True)[0] == "MAT_ORG" and pa.dated_material_of("bulk") is None
    assert pa.dated_material_of("Mazama-Tephra") is None
    mats = Counter(s["material_type_code"] for s in samples("863692"))
    assert mats["MAT_SED"] < 150 and mats["MAT_REMAINS"] > 550
    occ = [o["source_locator"] for o in bundle("863692")[0]["occurrence"] if "Dated material=" in o["source_locator"]]
    assert len(occ) >= 20                                          # dated objects of one depth are their own samples


# --- 5. material -------------------------------------------------------------------------------------------------------------
def test_pi_decision_i_both_ways():
    ymca = [s for s in samples("922724") if "PI decision I" in (s["note"] or "") and "below 17 %" in s["note"]]
    assert ymca and {s["material_type_code"] for s in ymca} == {"MAT_SED"}
    kh = Counter(s["material_type_code"] for s in samples("880718"))
    assert kh["MAT_ORG"] == 300                                    # predicted C >= 17 % (321 at the 12 % cut)
    nk = [s for s in samples("927975") if s["material_type_code"] == "MAT_SED"]
    assert len(nk) == 102                                          # only an LOI < 30 % moves down (cut of 2026-11-04; 69 at 20.7 %)


def test_ice_sample_comment_and_texture_ice():
    assert [s["material_type_code"] for s in samples("967494") if s["label"] == "KOB16-T7-3-6"] == ["MAT_ICE"]
    tex = [s for s in samples("615810") if (s.get("ice_type_as_given") or "") == "texture ice"]
    assert len(tex) == 50 and all(s["ice_form_code"] is None for s in tex)
    assert pa.ice_from_text("texture ice") == (None, None) and pa.ice_from_text("pore ice")[0] == "FORM_PORE"


def test_ice_rows_on_sediment_depth_keys_823392():
    reg = {}
    for pid in ("823388", "823389"):
        b, _, _, r = build(pid, reg)
        reg.update(r)
    sed = set()
    for pid in ("823388", "823389"):
        sed |= {s["sample_id"] for s in build(pid)[0]["sample"]}
    b, _, _, _ = build("823392", reg)
    assert {s["material_type_code"] for s in b["sample"]} == {"MAT_ICE"}
    assert not [s for s in b["sample"] if s["sample_id"] in sed]
    links = b.get("_parent_links", {})
    assert len(links) == 156 and set(links.values()) <= sed


# --- 6. duplicates -----------------------------------------------------------------------------------------------------------
def test_double_publication_936570():
    n = sum(v for (p, c, r), v in bundle("936570")[2].items() if "published twice" in r)
    assert n >= 9
    c = Counter((m["sample_id"], m["variable_code"], m["variable_as_given"]) for m in meas("936570"))
    assert not [k for k, v in c.items() if v > 1]
