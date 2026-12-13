"""Tests of the round-6 fixes of group S (R6 2026-10-29,  and pi_checks/
): hpc/scope_check.py (R01 water spellings and GW_TABLE, R02 seasonal layer, R03 surface 'Material Not
Frozen', R04 October, the pf_hint guard, the feature splits D03/D08/D10/D12/D13/D16, the sample splits D04/D06/D09/D15),
hpc/scope_overrides.csv (whole-source decisions) and hpc/corrections.py (LOI > 100 %, identity_flag, wet density > 2.7, grain classes).
Holes are built from the logs the reviewers and the authors cards quote (Yukon 543-1340, 610-11, BH17-01; OF 4924 681S1-type records).
A temporary database built from schema/ddl/schema.sql; no network.

  python -B hpc/tests/run_all.py hpc/tests/test_r6_scope.py      (or: python -B hpc/tests/test_r6_scope.py)
"""
import csv
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r6_scope_test_"))
sys.path[:0] = [str(ROOT / "hpc")]
import scope_check as S  # noqa: E402
import corrections as K  # noqa: E402

Y, G = S.YUKON_SRC, S.OF4924_SRC
PFD = "PF_PERMAFROST_DESC row (frozen ground observation; the documentation says seasonal frost may be included)"
SOIL, NOTE = "PF_SOIL_DESC row", "PF_SOIL_DESC row (a note at one depth, not a unit)"


def _schema(c):
    c.executescript((ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8"))
    c.execute("PRAGMA foreign_keys = OFF")
    for site in ("st", "sA", "sB", "sC"):
        c.execute("INSERT INTO site (site_id, name, lat, lon, location_accuracy_code, location_uncertainty_m, uncertainty_basis) "
                  "VALUES (?, ?, 64, -135, 'precise_method_unstated', 10, 'stated_by_source')", (site, site))


def _sf(c, sf, label, date=None, site="st"):
    c.execute("INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given, date_start) VALUES (?, ?, 'borehole', ?, ?)",
              (sf, site, label, date))


def _hole(c, sf, label, date, src, rows, gw=None):
    """rows: (top, bottom, frozen_state, label, description, ice_description, note, cryostructure_code)"""
    _sf(c, sf, label, date)
    for k, (top, bot, fs, lab, desc, ice, note, cryo) in enumerate(rows):
        iid = f"{sf}_iv{k}"
        c.execute("INSERT INTO interval (interval_id, sf_id, interval_kind, label_as_given, description_as_given, ice_description_as_given, "
                  "cryostructure_code, frozen_state, source_id, note) VALUES (?, ?, 'other', ?, ?, ?, ?, ?, ?, ?)",
                  (iid, sf, lab, desc, ice, cryo, fs, src, note))
        c.execute("INSERT INTO position (position_id, interval_id, axis, top, bottom, unit, basis, source_id) "
                  "VALUES (?, ?, 'depth_below_surface', ?, ?, 'm', 'as_given', ?)", (iid + "_p", iid, top, bot, src))
    if gw is not None:
        c.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator, extra_as_given) "
                  "VALUES (?, 'sampling_feature', ?, ?, ?, ?)", (sf + "_occ", sf, src, f"PF_LOCATIONS.CSV: row ID=1 #{sf}",
                                                                 json.dumps({"SITE_ID": label, "GW_TABLE": gw})))


def _smp(c, smp, sf, src, label=None, locator="row", extra=None, fs=None, mat="MAT_SED"):
    c.execute("INSERT OR IGNORE INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence, frozen_state, label) "
              "VALUES (?, ?, 'field_sample', ?, 'listed_in_dataset', ?, ?)", (smp, sf, mat, fs, label))
    c.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator, label_as_given, extra_as_given) "
              "VALUES (?, 'sample', ?, ?, ?, ?, ?)", ("o_" + smp + src, smp, src, locator, label, json.dumps(extra) if extra else None))


def _boreholes(c):
    # Yukon 543-1340 (10 May 2000, card R02): the only frozen layer is the one the soil log calls 'frozen (seasonal)', unfrozen below
    _hole(c, "y1340", "543-1340", "2000-05-10", Y, [
        (0.0, 0.2, None, None, "ORGANIC", None, SOIL, None),
        (0.2, 1.2, "frozen", None, "SILT (ML), brown, frozen (seasonal)", None, SOIL, None),
        (0.2, 1.2, "frozen", "N", None, "N", PFD, "CS_NS"),
        (1.2, 4.7, "unfrozen", None, "SILTY SAND WITH GRAVEL (SM), brown, moist, not frozen", None, SOIL, None),
        (4.7, 4.7, None, None, "END HOLE @ 4.7m", None, NOTE, None)])
    # Yukon 543-1341: the same hole without the word 'seasonal': the frozen layer counts, the hole stays
    _hole(c, "y1341", "543-1341", "2000-05-10", Y, [
        (0.1, 1.2, "frozen", None, "SILTY SAND (SM), frozen, olive", None, SOIL, None),
        (0.1, 1.2, "frozen", "N", None, "N", PFD, "CS_NS"),
        (1.2, 4.7, None, None, "SANDY SILT (SM), brown, damp to moist", None, SOIL, None)])
    # Yukon 610-11 (card R01): 'H20 @ 3.4m, wet below 3.8m'
    _hole(c, "y61011", "610-11", "2001-07-21", Y, [
        (0.0, 0.2, None, None, "SURFICAL ORGANICS", None, SOIL, None),
        (0.2, 4.2, None, None, "POORLY GRADED GRAVEL WITH SAND (GP), brown, dry, loose", None, SOIL, None),
        (3.4, 3.4, None, None, "H20 @ 3.4m, wet below 3.8m", None, NOTE, None),
        (4.2, 4.2, None, None, "END HOLE @ 4.2m", None, NOTE, None)])
    # GW_TABLE (PF_LOCATIONS) at 2.5 m: water-bearing; at 1.5 m: not deep enough; at 2.5 m with an NRC ice code deeper: kept (guard)
    _hole(c, "ygw1", "GW-1", "2001-07-02", Y, [(0.0, 3.5, None, None, "SAND, damp", None, SOIL, None)], gw="2.5")
    _hole(c, "ygw2", "GW-2", "2001-07-02", Y, [(0.0, 3.5, None, None, "SAND, damp", None, SOIL, None)], gw="1.5")
    _hole(c, "ygw3", "GW-3", "2001-07-02", Y, [(0.0, 3.5, None, None, "SAND, damp", None, SOIL, None),
                                              (2.0, 2.5, None, None, "SILT, Vx", None, SOIL, None)], gw="2.5")
    # 'wet' alone does not count (decision R01)
    _hole(c, "ywet", "WET", "2001-07-02", Y, [(0.0, 3.5, None, None, "SILT, wet below 3.0 m", None, SOIL, None)])
    # Yukon GINT_W14103567-24//BH17-01 (card R02): 'Seasonally Frozen' 0-1.8 m, soil unit 0.5-3.4 m 'frozen', 'Unfrozen' 1.8-6.1 m
    _hole(c, "ybh17", "GINT_W14103567-24//BH17-01", "2017-01-20", Y, [
        (0.0, 0.5, "frozen", None, "SAND and GRAVEL (FILL) - trace silt, well graded, frozen", None, SOIL, None),
        (0.0, 1.8, "frozen", "F", "Seasonally Frozen", "F", PFD, None),
        (0.5, 3.4, "frozen", None, "SILT - some clay, some sand, trace gravel, frozen", None, SOIL, None),
        (1.8, 6.1, "unfrozen", "X", "Unfrozen", "X", PFD, None),
        (6.1, 6.1, None, None, "END OF HOLE at 6.1 m (Target Depth).", None, NOTE, None)])
    # a seasonal layer with frozen ground below it and no unfrozen record: stays
    _hole(c, "ynounf", "SEAS-NOUNF", "2001-07-02", Y, [
        (0.0, 1.0, "frozen", None, "SILT, seasonally frozen", None, SOIL, None),
        (0.5, 3.0, "frozen", None, "SAND, frozen", None, SOIL, None),
        (3.0, 3.0, None, None, "END OF HOLE", None, NOTE, None)])
    ice_note = "ground-ice description of RECORD_SEQ 1; NRC (Pihlainen & Johnston 1963)"
    host = "host material: default: mineral soil material"
    # OF 4924, October (R04): frozen only near the surface, log 2 m deep -> out; the same hole in September stays
    for sf, date in (("g_oct", "1974-10"), ("g_sep", "1974-09")):
        _hole(c, sf, sf, date, G, [(0.0, 0.5, "frozen", "Visible ice", None, "Visible ice", ice_note, None),
                                   (0.0, 2.0, None, "Silt", "Inorganic Silts", None, host, None)])
    # October with an NRC ice code at 1.4-1.6 m: the guard keeps it (below SURFACE_M, as the R04 card)
    _hole(c, "g_oct_vx", "g_oct_vx", "1974-10", G, [(0.0, 0.5, "frozen", "Visible ice", None, "Visible ice", ice_note, None),
                                                   (0.0, 2.0, None, "Silt", "Inorganic Silts", None, host, None),
                                                   (1.4, 1.6, None, None, None, "Vx", ice_note, None)])
    # R03: a surface 'Material Not Frozen' only: not a frozen-state statement; the hole stays
    _hole(c, "g_mnf", "g_mnf", "1975-07", G, [(0.0, 0.08, "unfrozen", "Material Not Frozen", None, "Material Not Frozen", ice_note, None),
                                             (0.0, 5.0, None, "Silt", "Inorganic Silts", None, host, None)])
    # out under the earlier decisions (February, frozen at the surface only) with an ice word deeper: stays out (the guard is R6 only)
    _hole(c, "g_feb", "g_feb", "1975-02", G, [(0.0, 0.3, "frozen", "Visible ice", None, "Visible ice", ice_note, None),
                                             (0.0, 3.0, None, "Silt", "Inorganic Silts", None, host, None),
                                             (2.0, 2.5, None, None, "Ice lens noted", None, host, None)])


def _features(c):
    for sf, lab, src in (("hly", "HLY21-5", "src:adc:A2X921M1C"), ("eml", "EML22-1", "src:adc:A2X921M1C"),
                         ("b5", "B5", "src:doc:lit__LIT-15dab63c89"), ("b1", "B1", "src:doc:lit__LIT-15dab63c89"),
                         ("b50", "B50", "src:doc:lit__LIT-15dab63c89"), ("yc18", "YC18_PB_SCO1", "src:pangaea:999999"),
                         ("bf2", "KUJU_BF2", "src:pangaea:936503"), ("pd2", "KUJU_PD2", "src:pangaea:936502")):
        _sf(c, sf, lab)
        _smp(c, "s_" + sf, sf, src, lab)
    # D12 Blair Lakes: unfrozen throughout -> out; a hole with a frozen layer stays
    _hole(c, "tfbl1", "TF-BL-50M02-1993", "1993-08", "src:adc:A21V5BG5T",
          [(0, 1.0, "unfrozen", None, "U", None, None, None), (1.0, 5.8, "unfrozen", None, "U", None, None, None)])
    _smp(c, "s_tfbl1", "tfbl1", "src:adc:A21V5BG5T", fs="unfrozen")
    _hole(c, "tfbl3", "TF-BL-WSW-1990", "1990-08", "src:adc:A21V5BG5T",
          [(0, 1.0, "unfrozen", None, "U", None, None, None), (1.0, 3.0, "frozen", None, "F", None, None, None)])
    _smp(c, "s_tfbl3", "tfbl3", "src:adc:A21V5BG5T", fs="unknown")
    # D10 Maqin: zone 0 with no zone within tolerance -> out; a zone within tolerance or a site not mapped stays
    for sf, site in (("m1", "sA"), ("m2", "sB"), ("m3", "sC")):
        _sf(c, sf, sf.upper(), site=site)
        _smp(c, "s_" + sf, sf, "src:pangaea:936570", sf)


def _tmpdb():
    d = Path(tempfile.mkdtemp(prefix="r6_scope_db_"))
    p = d / "t.gpkg"
    c = sqlite3.connect(p)
    _schema(c)
    _boreholes(c)
    _features(c)
    c.commit()
    with open(d / "site_obu_extent.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["site_id", "zone_at_point", "best_zone_within_tolerance", "tolerance_m", "in_extent", "at_sea"])
        w.writerows([["sA", "0", "0", "1000", "0", "0"], ["sB", "0", "2", "1000", "1", "0"]])
    return c, p, d


# ----------------------------------------------------------------------------------------------- scope_check: words
def test_r6_words():
    assert all(S.names_water(t) for t in ("h20 @ 3.4m, wet below 3.8m", "h2o at 2.1 m", "water @ 3 m", "water at 2.5m", "slight seepage"))
    assert not S.names_water("silt, wet below 3.8m") and not S.names_water("no h2o observed") and not S.names_water("groundwater was not observed")
    assert not S.names_water("h20 @ 3.4m", S.WATER_RX_PRE)                        # the earlier words did not see it
    assert S.SEASONAL_RX.search("silt (ml), brown, frozen (seasonal)") and not S.SEASONAL_RX_PRE.search("silt (ml), brown, frozen (seasonal)")
    assert S.WINTER_MONTHS == {10, 11, 12, 1, 2, 3, 4} and S.WINTER_MONTHS_PRE == {11, 12, 1, 2, 3, 4}
    assert S.pf_hint("becoming permafrost below 3.2 m (Vc<5%, Nbe)") and S.pf_hint("Visible ice") and S.pf_hint("SILT, Vx")
    for t in ("no permafrost encountered", "Seasonally Frozen", "Material Not Frozen", "SILT, not frozen, no ice", "Unfrozen", "frozen vs thawed",
              "SAND, damp", None, ""):
        assert not S.pf_hint(t), t
    assert not S.pf_hint("frozen vs unfrozen ground") and not S.pf_hint("SILT, vs sand")      # 'vs' is not an NRC code
    assert S.surface_mnf(G, "unfrozen", 0.08, "material not frozen") and not S.surface_mnf(G, "unfrozen", 3.12, "material not frozen")
    assert not S.surface_mnf(Y, "unfrozen", 0.08, "material not frozen")
    assert S.same_layer(0.5, 3.4, 1.8) and S.same_layer(0.2, 1.2, 1.2) and not S.same_layer(1.8, 6.1, 1.8) and not S.same_layer(None, 1.0, 1.8)


# ----------------------------------------------------------------------------------------------- scope_check: borehole rule
def test_r6_borehole_rule():
    c, p, d = _tmpdb()
    pre_y, post_y = S.borehole_rule(c, Y, r6=False), S.borehole_rule(c, Y, r6=True)
    pre_g, post_g = S.borehole_rule(c, G, r6=False), S.borehole_rule(c, G, r6=True)
    out = lambda res: {k for k, v in res.items() if v[0] == "other"}
    assert out(pre_y) == set(), pre_y                                              # none of these holes was out before 2026-10-29
    assert out(post_y) == {"y1340", "y61011", "ygw1", "ybh17"}, post_y
    assert "R02" in post_y["y1340"][1] and "R02" in post_y["ybh17"][1] and "R01: water words" in post_y["y61011"][1]
    assert "GW_TABLE" in post_y["ygw1"][1] and "2.5 m" in post_y["ygw1"][1]
    # (decision of the authors, 2026-11-05) option (ii) of decision 1a withdrawn: winter holes frozen only at the surface (g_feb, g_oct) stay in
    assert out(pre_g) == set(), pre_g
    assert out(post_g) == set(), post_g
    rows = {r["sf_id"]: r for r in S.feature_rule_rows(p.as_posix(), d / "site_obu_extent.csv")}
    S.WINTER_SURFACE_OUT = True                                                     # the rule of 2026-10-23, still available
    try:
        assert out(S.borehole_rule(c, G, r6=False)) == {"g_feb"} and out(S.borehole_rule(c, G, r6=True)) == {"g_oct"}
    finally:
        S.WINTER_SURFACE_OUT = False
    for sf in ("y1341", "ygw2", "ygw3", "ywet", "ynounf", "g_sep", "g_oct_vx", "g_mnf", "g_feb", "g_oct"):
        assert sf not in rows, (sf, rows.get(sf))
    c.close()


def test_r6_feature_splits():
    c, p, d = _tmpdb()
    # (decision of the authors, 2026-11-06) features out for the absence of permafrost (D13 hly, D16 b5, D08 bf2, D12 tfbl1) stay in, marked; the rules of
    # 2026-10-29 are checked with KEEP_NO_PERMAFROST_IN_EXTENT off, the marking with it on
    kept = S.feature_rule_rows(p.as_posix(), d / "site_obu_extent.csv")
    for sf in ("hly", "b5", "bf2", "tfbl1"):
        r = next(r for r in kept if r["sf_id"] == sf)
        assert r["scope"] == S.PF and r["evidence"].startswith(S.NO_PF_MARK), r
    assert next(r for r in kept if r["sf_id"] == "m1")["scope"] == "other"            # outside the map (D10): still out
    assert next(r for r in kept if r["sf_id"] == "yc18")["scope"] == "marine"
    S.KEEP_NO_PERMAFROST_IN_EXTENT = False
    try:
        rows = {r["sf_id"]: r for r in S.feature_rule_rows(p.as_posix(), d / "site_obu_extent.csv")}
    finally:
        S.KEEP_NO_PERMAFROST_IN_EXTENT = True
    want = {"hly": "other", "b5": "other", "yc18": "marine", "bf2": "other", "tfbl1": "other", "m1": "other"}
    for sf, sc in want.items():
        assert rows.get(sf, {}).get("scope") == sc, (sf, rows.get(sf))
    for sf in ("eml", "b1", "b50", "pd2", "tfbl3", "m2", "m3"):
        assert sf not in rows, (sf, rows[sf])
    assert "D13" in rows["hly"]["evidence"] and "D10" in rows["m1"]["evidence"] and "D12" in rows["tfbl1"]["evidence"]
    assert all(r["evidence"].startswith("per-feature scope: PI decision") for k, r in rows.items() if k in want)
    # without the Obu file D10 is not applied (and says so), the rest is unchanged
    rows2 = {r["sf_id"] for r in S.feature_rule_rows(p.as_posix(), d / "missing.csv")}
    assert "m1" not in rows2 and "hly" in rows2
    c.close()


def test_r6_sample_splits():
    c, p, d = _tmpdb()
    _sf(c, "permhg", "Degero")
    _smp(c, "hg_ost", "permhg", "src:zenodo:18483492", "x", extra={"Paper_code": "Osterwalder_2017", "Soil_typ": "peat"})
    _smp(c, "hg_other", "permhg", "src:zenodo:18483492", "y", extra={"Paper_code": "Schuster_2018"})
    _sf(c, "pft", "Botovskaya")
    _smp(c, "pft_sp", "pft", "src:adc:A27M0427G", extra={"Material Dated": "Speleothem", "Study Site": "Botovskaya Cave"})
    _smp(c, "pft_ccc", "pft", "src:adc:A27M0427G", extra={"Material Dated": "Cryogenic Cave Carbonate"})
    _smp(c, "pft_peat", "pft", "src:adc:A27M0427G", extra={"Material Dated": "Peat", "Study Site": "Cave Creek"})
    _sf(c, "bz", "Lena 2017")
    _smp(c, "bz_217", "bz", "src:doi:10.2312/bzpm_0725_2018", "6", locator="p217 unnumbered table [grid 1] row 7")
    _smp(c, "bz_216", "bz", "src:doi:10.2312/bzpm_0725_2018", "6", locator="p216 Table A.2-11 row 7")
    _sf(c, "inc", "KUR18-P15-YED-4")
    for lab in ("A-P15-A", "C-P15-A.1.4", "D-P16-A.1.20", "G-P17-A.2.20"):
        _smp(c, "inc_" + lab, "inc", "src:pangaea:945680", lab)
    c.execute("UPDATE sample SET note = '[scope:out:lake: loader tag first]' WHERE sample_id = 'hg_ost'")
    c.commit()
    hits = S.sample_rule_hits(c)
    assert set(hits) == {"hg_ost", "pft_sp", "pft_ccc", "bz_217", "inc_C-P15-A.1.4", "inc_D-P16-A.1.20", "inc_G-P17-A.2.20"}, set(hits)
    assert hits["pft_ccc"][1].startswith("PI decision D09 (2026-10-29)") and hits["bz_217"][0] == "other"
    rows = {r["sample_id"]: r for r in S.sample_scope_rows(p.as_posix())}
    assert rows["hg_ost"]["scope"] == "lake" and rows["hg_ost"]["reason"].startswith("loader tag")    # a loader tag wins
    assert rows["inc_C-P15-A.1.4"]["reason"].startswith("PI decision D15") and "inc_A-P15-A" not in rows and "hg_other" not in rows
    c.close()


def test_r6_overrides():
    o = S.load_overrides(ROOT / "hpc" / "scope_overrides.csv")
    # (decision of the authors, 2026-11-06) 941904, 941930 (D05) and 928624 (D08): no permafrost, kept and marked
    for k in ("src:pangaea:941904", "src:pangaea:941930", "src:pangaea:928624"):
        assert o[k][0] == S.PF and o[k][1].startswith(S.NO_PF_MARK) and "2026-10-29" in o[k][1], (k, o.get(k))
    want = {"src:pangaea:869614": "other", "src:pangaea:994161": "marine", "src:pangaea:937361": "marine",
            "src:pangaea:763322": "other", "src:pangaea:927715": "other",
            "src:pangaea:934167": "other", "src:adc:A2FQ9Q664": "other", "src:pangaea:974109": "other",
            **{f"src:pangaea:{i}": "marine" for i in (965371, 965375, 965377, 965391, 974231, 974859)}}
    for k, sc in want.items():
        assert o.get(k, ("missing",))[0] == sc, (k, o.get(k))
    assert o["src:adc:A2X921M1C"][0] == S.PF and "D13" in o["src:adc:A2X921M1C"][1]       # split by feature, the source stays
    for k in want:
        if k not in ("src:pangaea:965375", "src:pangaea:965377", "src:pangaea:965391", "src:pangaea:974231"):
            assert "2026-10-29" in o[k][1], k
    ids = [r["id"] for r in csv.DictReader(open(ROOT / "hpc" / "scope_overrides.csv", encoding="utf-8-sig", newline=""))]
    assert len(ids) == len(set(ids))


# ----------------------------------------------------------------------------------------------- corrections
def _cdb():
    c = sqlite3.connect(":memory:")
    _schema(c)
    _sf(c, "sf", "c")
    return c


def _m(c, mid, s, var, vag, norm=None, unit="percent", src="src:a", num=None, derived=0, note=None, cens="none", rg=None):
    c.execute("INSERT OR IGNORE INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence) "
              "VALUES (?, 'sf', 'field_sample', 'MAT_SED', 'listed_in_dataset')", (s,))
    x = float(vag.replace(",", ".")) if num is None else num
    c.execute("INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, value_num, "
              "unit_norm, value_norm, normalisation, source_id, source_locator, qc_flag, qc_note, is_derived, censoring, replicate_group) "
              "VALUES (?,?,?,?, 'value', ?,?,?,?, 'identity', ?, 'col', 'unchecked', ?, ?, ?, ?)",
              (mid, s, var, var, vag, x, unit, x if norm is None else norm, src, note, derived, cens, rg))


def _q(c):
    return {m for (m,) in c.execute("SELECT measurement_id FROM measurement WHERE qc_flag = 'questionable'")}


def test_r6_impossible():
    c = _cdb()
    _m(c, "loi_bad", "s1", "loss_on_ignition", "107.9")                  # batch 24 pangaea_006 (plant-style), Palmtag 801 %
    _m(c, "loi_ok", "s2", "loss_on_ignition", "100.00")
    _m(c, "dbd_z", "s3", "dry_bulk_density", "1.18", unit="g_per_cm3")   # 968906 Zackenberg: 1.18 / (1 - 0.7772) = 5.3
    _m(c, "w_z", "s3", "water_content_gravimetric_wet", "77.72")
    _m(c, "dbd_ok", "s4", "dry_bulk_density", "1.20", unit="g_per_cm3")  # 1.2 / 0.6 = 2.0
    _m(c, "w_ok", "s4", "water_content_gravimetric_wet", "40.0")
    _m(c, "gs_big", "s5", "grain_size_class_fraction", "1642.710")       # 883538
    for k, (vag, der) in enumerate((("10.2", 1), ("40.2", 1), ("26.8", 1), ("171.0", 1), ("3.2", 1))):   # 877882: 253.4 % derived
        _m(c, f"cum{k}", "s6", "grain_size_class_fraction", vag, derived=der)
    for k, vag in enumerate(("0", "35", "16", "22", "27", "65")):        # MSU: printed classes with a '<0,01' summary class, 165 %
        _m(c, f"msu{k}", "s7", "grain_size_class_fraction", vag)
    for k, vag in enumerate(("10.0", "40.0", "26.8", "17.1", "3.2")):   # the same curve, right: 97.1 %
        _m(c, f"ok{k}", "s8", "grain_size_class_fraction", vag, derived=1)
    for v, x in (("sand_fraction", "50.4"), ("silt_fraction", "40.1"), ("clay_fraction", "10.1")):   # 100.6 %: the > 100.5 % flag exists
        _m(c, "g_" + v, "s9", v, x)
    out = {}
    K.impossible(c, out)
    q = _q(c)
    want = {"loi_bad", "dbd_z", "w_z", "gs_big", "g_sand_fraction", "g_silt_fraction", "g_clay_fraction"} | {f"cum{k}" for k in range(5)}
    assert q == want, (q - want, want - q)
    notes = dict(c.execute("SELECT measurement_id, qc_note FROM measurement"))
    assert "loss on ignition above 100 %" in notes["loi_bad"] and "wet density above 2.7 g/cm3" in notes["w_z"]
    assert "derived grain-size classes" in notes["cum3"] and "grain-size class above 100 %" in notes["cum3"]
    assert out["impossible_flags"]["wet density above 2.7 g/cm3"] == 2
    before = dict(c.execute("SELECT measurement_id, qc_note FROM measurement"))
    K.impossible(c, {})                                                   # idempotent
    assert before == dict(c.execute("SELECT measurement_id, qc_note FROM measurement"))
    assert dict(c.execute("SELECT measurement_id, value_norm FROM measurement"))["loi_bad"] == 107.9      # values kept


def test_r6_identity_flag():
    c = _cdb()
    _m(c, "x10", "s1", "loss_on_ignition", "20.00", norm=200.0)          # pangaea_048: 20.00 stored as 200.0 under 'identity'
    _m(c, "num10", "s2", "water_content_gravimetric_dry", "39", norm=390.0, num=390.0)   # repository_432: value_num changed as well
    _m(c, "same", "s3", "loss_on_ignition", "20.00")
    _m(c, "der", "s4", "grain_size_class_fraction", "52.90", norm=42.3, derived=1)      # cumulative -> class, derived
    _m(c, "fpct", "s5", "sand_fraction", "0.3", norm=30.0, note="[audit-fix:fraction_pct] x100")
    _m(c, "comma", "s6", "total_carbon", "1,5", norm=1.5, num=1.5)
    _m(c, "cens", "s7", "total_carbon", "<0.1", norm=1.0, num=0.1, cens="lt")
    _m(c, "float", "s8", "total_carbon", "0.1", norm=0.1 + 1e-12)
    out = {}
    K.identity_flag(c, out)
    assert _q(c) == {"x10", "num10"}, _q(c)
    assert out["identity_flag"]["rows_flagged"] == 2
    note = c.execute("SELECT qc_note FROM measurement WHERE measurement_id = 'x10'").fetchone()[0]
    assert "[audit-fix:identity_flag]" in note and "'20.00'" in note and "10 x" in note
    K.identity_flag(c, {})
    assert c.execute("SELECT qc_note FROM measurement WHERE measurement_id = 'x10'").fetchone()[0].count("identity_flag") == 1
    assert c.execute("SELECT value_norm FROM measurement WHERE measurement_id = 'x10'").fetchone()[0] == 200.0


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        try:
            fn()
            print("PASS", name)
        except Exception as e:  # noqa: BLE001
            fails += 1
            print("FAIL", name, type(e).__name__, str(e)[:300])
    sys.exit(1 if fails else 0)
