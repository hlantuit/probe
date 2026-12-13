"""Offline tests of the fixes for the two independent reviews of release probe_20261029 (critique_2026-11-04/):
hpc/corrections.py variable_split, impossible BOUNDS, consistency, material_ice, ena_depths and the Palmtag 'C ea (%) and LOI' column of
material_oc; release/build_release.py class_bounds and analyte_of. No database file, no network.

    python -B hpc/tests/run_all.py hpc/tests/test_critique_20261104.py"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hpc"), str(ROOT / "schema"), str(ROOT / "release")]
sys.dont_write_bytecode = True

import build_release as R                  # noqa: E402
import corrections as K                    # noqa: E402


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript((ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8"))
    c.execute("PRAGMA foreign_keys = OFF")
    return c


def _m(c, mid, s, mat, var, v, vag=None, unit="percent", stat="value", der=None, derived=0):
    c.execute("INSERT OR IGNORE INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence) "
              "VALUES (?, 'sf', 'field_sample', ?, 'listed_in_dataset')", (s, mat))
    c.execute("INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, value_num, "
              "unit_norm, value_norm, normalisation, derivation, is_derived, source_id, source_locator, qc_flag) "
              "VALUES (?,?,?,?,?,?,?,?,?, 'identity', ?, ?, 'src:a', 'col', 'unchecked')",
              (mid, s, var, vag or var, stat, str(v), v, unit, v, der, derived))


def _row(c, mid):
    return c.execute("SELECT variable_code, qc_flag, COALESCE(qc_note, '') FROM measurement WHERE measurement_id = ?", (mid,)).fetchone()


def test_variable_split():
    c = _db()
    _m(c, "a", "s1", "MAT_SED", "loss_on_ignition", 8.5, "LOI550 (additional-data file)")
    _m(c, "b", "s1", "MAT_SED", "loss_on_ignition", 0.9, "LOI950 (additional-data file)")
    _m(c, "p1", "s1", "MAT_SED", "ph_sediment", 5.1, "ph_cacl2 | pH of a 1:2 soil:0.01 M CaCl2 suspension (<2 mm)", unit="pH")
    _m(c, "p2", "s1", "MAT_SED", "ph_sediment", 5.0, "ph_kcl | pH of a 1:1 soil:1 N KCl suspension (<2 mm)", unit="pH")
    _m(c, "p3", "s1", "MAT_SED", "ph_sediment", 6.0, "SOIL PH  PASTE", unit="pH")
    _m(c, "p4", "s1", "MAT_SED", "ph_sediment", 5.8, "ph_h2o | pH of a 1:1 soil:water suspension (<2 mm)", unit="pH")
    out = {}
    K.variable_split(c, out)
    assert [_row(c, x)[0] for x in ("a", "b", "p1", "p2", "p3", "p4")] == [
        "loss_on_ignition", "loss_on_ignition_950", "ph_cacl2", "ph_kcl", "ph_paste", "ph_sediment"]
    assert "[audit-fix:variable_split]" in _row(c, "b")[2]
    K.variable_split(c, out)                                      # idempotent
    assert out["variable_split"] == {}


def test_bounds_and_constants():
    c = _db()
    _m(c, "r1", "s1", "MAT_ORG", "radiocarbon_age", 2980000.0, unit="yr_BP")
    _m(c, "r2", "s2", "MAT_ORG", "radiocarbon_age", 42000.0, unit="yr_BP")
    _m(c, "d1", "s3", "MAT_ORG", "d13c_toc", 21.4, unit="permil_VPDB")
    _m(c, "d2", "s4", "MAT_ORG", "d13c_toc", -27.0, unit="permil_VPDB")
    _m(c, "h1", "s5", "MAT_ICE", "d2h_water", 172.0, unit="permil_VSMOW")
    _m(c, "ph", "s6", "MAT_WATER_MELT", "ph_water", 0.0, unit="pH")
    _m(c, "w1", "s7", "MAT_SED", "water_content_gravimetric_dry", 37350.0)
    _m(c, "w2", "s8", "MAT_ICE", "water_content_gravimetric_dry", 37350.0)      # ice: possible
    _m(c, "g1", "s9", "MAT_SED", "grain_size_class_fraction", -3.0, derived=1)
    for i in range(12):
        _m(c, f"gd{i}", f"gd{i}", "MAT_SED", "grain_density", 2.65, unit="g_per_cm3")
    out = {}
    K.impossible(c, out)
    flagged = {m for (m,) in c.execute("SELECT measurement_id FROM measurement WHERE qc_flag = 'questionable'")}
    assert {"r1", "d1", "h1", "ph", "w1", "g1", "gd0", "gd11"} <= flagged, flagged
    assert not {"r2", "d2", "w2"} & flagged, flagged


def test_consistency_notes_only():
    c = _db()
    _m(c, "rho", "s1", "MAT_SED", "dry_bulk_density", 1.6, unit="g_per_cm3")
    _m(c, "w", "s1", "MAT_SED", "water_content_gravimetric_dry", 60.0)          # 0.60 + 0.96 = 1.56 of the volume
    _m(c, "rho2", "s2", "MAT_SED", "dry_bulk_density", 1.4, unit="g_per_cm3")
    _m(c, "w2", "s2", "MAT_SED", "water_content_gravimetric_dry", 25.0)         # 0.53 + 0.35: fine
    out = {}
    K.consistency(c, out)
    assert "[audit-fix:consistency]" in _row(c, "rho")[2] and "[audit-fix:consistency]" in _row(c, "w")[2]
    assert _row(c, "rho")[1] == "unchecked"                       # a note, not a flag
    assert "[audit-fix:consistency]" not in _row(c, "w2")[2]


def test_material_ice():
    c = _db()
    _m(c, "a", "ice_low", "MAT_ICE", "water_content_gravimetric_dry", 35.0)
    _m(c, "b", "ice_ok", "MAT_ICE", "water_content_gravimetric_dry", 420.0)
    out = {}
    K.material_ice(c, out)
    mat = dict(c.execute("SELECT sample_id, material_type_code FROM sample"))
    assert mat == {"ice_low": "MAT_SED", "ice_ok": "MAT_ICE"}, mat


def test_palmtag_ea_column_is_measured():
    c = _db()
    # 'C ea (%) and LOI' coded TOC by the adapter: an elemental-analyser carbon, not an LOI estimate; it keeps the sample organic
    _m(c, "c", "pt", "MAT_ORG", "total_organic_carbon", 17.4, "C ea (%) and LOI")
    _m(c, "l", "pt", "MAT_ORG", "loss_on_ignition", 29.7, "LOI550 (additional-data file)")
    out = {}
    K.material_oc(c, out)
    assert c.execute("SELECT material_type_code FROM sample WHERE sample_id = 'pt'").fetchone()[0] == "MAT_ORG"


def test_ena_depths():
    c = _db()
    c.execute("INSERT INTO sample (sample_id, sf_id, sample_kind, material_type_code, existence_evidence) VALUES "
              "('e1', 'sf', 'field_sample', 'MAT_SED', 'listed_in_dataset'), ('e2', 'sf', 'field_sample', 'MAT_SED', 'listed_in_dataset')")
    for o, s in (("o1", "e1"), ("o2", "e2")):
        c.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id) VALUES (?, 'sample', ?, ?)", (o, s, K.ENA_SOURCE))
    c.execute("INSERT INTO position (position_id, sample_id, axis, value, unit, basis, source_id) VALUES "
              "('p1', 'e1', 'depth_below_surface', 5421, 'm', 'as_given', ?), ('p2', 'e2', 'depth_below_surface', 2.5, 'm', 'as_given', ?)",
              (K.ENA_SOURCE, K.ENA_SOURCE))
    out = {}
    K.ena_depths(c, out)
    assert [r[0] for r in c.execute("SELECT position_id FROM position")] == ["p2"]
    assert "[audit-fix:ena_depths]" in c.execute("SELECT note FROM sample WHERE sample_id = 'e1'").fetchone()[0]


def test_release_parsers():
    assert R.class_bounds("Size fraction 0.063-0.125 mm") == (63.0, 125.0)
    assert R.class_bounds("Grain size, 63-125 µm [%]") == (63.0, 125.0)
    assert R.class_bounds("clay <2 µm") == (0.0, 2.0)
    lo, hi = R.class_bounds("phi 2-3")
    assert lo is None and hi is None or (round(lo), round(hi)) == (125, 250)
    assert R.class_bounds("Weight recovery") == (None, None)
    assert R.analyte_of("element_concentration", "Manganese (Mn) [ICP-OES]") == "Mn"
    assert R.analyte_of("element_concentration_dissolved", "Barium 2+ (Ba2+) [ICP-OES, Perkin-Elmer, Optima...]") == "Ba"
    assert R.analyte_of("pollen_count", "Betula [#]") == "Betula"
