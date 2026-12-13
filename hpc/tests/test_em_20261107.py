"""Tests of 2026-11-07 (authors: do the open points of E. Makopoulou's review now):
  - depth ranges a spreadsheet turned into dates ('21-Nov' = 11-21 cm; ADC A2H12V928) are read as ranges (repos_adc.parse_depth_cell);
  - a cryostratigraphy table with 'Depth, cm' (unit) and 'Sample depth, cm' positions its samples at the sample depth (repos_adc.resolve_table);
  - the hand transcriptions of hpc/data/hand_transcriptions are tables of their package (repos_adc.Pkg.path_of) and match their column maps;
  - corrections.dry_from_wet derives a dry-basis water content from a wet-basis one, once, and only where the sample has none.
No network; the database test uses an in-memory SQLite.

  python -B hpc/tests/run_all.py hpc/tests/test_em_20261107.py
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
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="em_20261107_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402
import corrections as K  # noqa: E402

HAND = ROOT / "hpc" / "data" / "hand_transcriptions"
OV = json.loads((ROOT / "hpc" / "repos_colmap_overrides.json").read_text(encoding="utf-8"))


def test_excel_date_ranges():
    assert A.parse_depth_cell("21-Nov")[:2] == (11.0, 21.0)
    assert A.parse_depth_cell("Nov-52")[:2] == (11.0, 52.0)
    assert A.parse_depth_cell("Dec-38")[:2] == (12.0, 38.0)
    assert A.parse_depth_cell("9-Apr")[:2] == (4.0, 9.0)
    assert "spreadsheet" in A.parse_depth_cell("24-Sep")[3]
    assert A.parse_depth_cell("39-48")[:2] == (39.0, 48.0) and A.parse_depth_cell("39-48")[3] is None      # unchanged
    assert A.parse_depth_cell("30")[2] == 30.0
    assert A.parse_depth_cell("Foo-12") is None and A.parse_depth_cell(">60") is None


class _Pkg:
    def __init__(self, d, dirname="doi_10.18739_TEST"):
        self.dirname, self.dir = dirname, Path(d)
        self.ctxd = {"title": "Cryostratigraphy and ground-ice content", "keywords": "permafrost", "abstract": ""}
        self.eml = {"methods": "", "bbox": None, "entities": []}

    def entity_of(self, fname):
        return None


def _table(rows, fname="t.csv"):
    d = tempfile.mkdtemp()
    with open(Path(d) / fname, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    pkg = _Pkg(d)
    tbl = next(A.read_tables(pkg, fname))
    return A.prepare_table(tbl, {}, {})


def test_sample_depth_beats_unit_depth():
    hdr = ["Borehole", "Date", "Latitude", "Longitude", "Depth, cm", "Cryostratigraphic units", "Sample depth, cm", "GMC, %", "VMC, %", "EIC, %", "Notes"]
    rows = [hdr,
            ["AF-1", "6/24/2021", "69.2519", "-150.7339", "0-3", "ALU/moss", "", "", "", "", "Burned area"],
            ["AF-1", "6/24/2021", "69.2519", "-150.7339", "60-170", "IL-WD/silt", "60-66", "109.95", "73.75", "38.43", ""],
            ["AF-1", "6/24/2021", "69.2519", "-150.7339", "60-170", "IL-WD/silt", "73-80", "244.65", "86.21", "65.38", ""]]
    t = _table(rows)
    role = {t.cols[j]["name"]: s["role"] for j, s in t.specs.items()}
    assert role["Sample depth, cm"] == "depth", role
    assert role["Depth, cm"] == "interval_depth", role
    # without a unit-label column nothing changes (two depth columns of another kind of table: the old ranking decides)
    rows2 = [[c for c in r if c is not None] for r in rows]
    for r in rows2:
        del r[5]
    t2 = _table(rows2)
    role2 = {t2.cols[j]["name"]: s["role"] for j, s in t2.specs.items()}
    assert "interval_depth" not in role2.values(), role2


def test_hand_transcriptions_are_package_tables():
    for dirname, fname, n_rows, n_bh in (
            ("doi_10.18739_A2251FM9P", "HAND_TRANSCRIPTION_AR_Fire_Borehole_Logs_Table_S1_2010.csv", 53, 8),
            ("doi_10.18739_A24B2X68B", "HAND_TRANSCRIPTION_Bethel_Borehole_Logs_Table_1_2023_2024.csv", 231, 52)):
        p = HAND / dirname / fname
        assert p.exists(), p
        rows = list(csv.DictReader(open(p, encoding="utf-8")))
        assert len(rows) == n_rows and len({r["Borehole"] for r in rows}) == n_bh
        assert all(r["PDF page"].isdigit() for r in rows)
        ov = OV[f"{dirname}/{fname}"]
        assert set(ov["columns"]) == set(rows[0].keys())                      # every column mapped, no column of another file
        assert ov["columns"]["GMC, %"]["variable"] == "water_content_gravimetric_dry"
        assert ov["columns"]["Sample depth, cm"]["role"] == "depth" and ov["columns"]["Unit Depth, cm"]["role"] == "interval_depth"
        pkg = A.Pkg(dirname, tempfile.mkdtemp())
        assert pkg.path_of(fname) == p and pkg.path_of("x.csv") == pkg.dir / "x.csv"
    bet = list(csv.DictReader(open(HAND / "doi_10.18739_A24B2X68B" / "HAND_TRANSCRIPTION_Bethel_Borehole_Logs_Table_1_2023_2024.csv", encoding="utf-8")))
    for bh in ("BET-7", "BET-21", "BET-31", "BET-32"):                       # the boreholes of Bethel_Radiocarbon_Dating_Results.csv
        assert any(r["Borehole"] == bh and r["Latitude"] for r in bet), bh
    assert sum(1 for r in bet if r["GMC, %"]) == 44
    assert [r["EIC, %"] for r in bet if r["Borehole"] == "BET-7" and r["Sample depth, cm"] == "175-185"] == ["16.96"]
    assert "A24B2X68B" in "".join(K.EXCESS_ICE_METHODS)


def _db():
    c = sqlite3.connect(":memory:")
    c.execute("""CREATE TABLE measurement (measurement_id TEXT PRIMARY KEY, sample_id TEXT, interval_id TEXT, sf_id TEXT, aggregate_id TEXT,
                 variable_code TEXT, variable_as_given TEXT, statistic TEXT, value_as_given TEXT, unit_as_given TEXT, value_num REAL, unit_norm TEXT,
                 value_norm REAL, normalisation TEXT, censoring TEXT, method_id TEXT, is_derived INTEGER, derivation TEXT, source_id TEXT,
                 source_locator TEXT, occurrence_id TEXT, qc_flag TEXT, qc_note TEXT)""")
    rows = [("m1", "s1", "water_content_gravimetric_wet", "50", 50.0, None, None),          # -> 100 % dry
            ("m2", "s2", "water_content_gravimetric_wet", "20", 20.0, None, None),          # s2 has its own dry value
            ("m3", "s2", "water_content_gravimetric_dry", "25", 25.0, None, None),
            ("m4", "s3", "water_content_gravimetric_wet", "100", 100.0, None, None),        # no dry mass
            ("m5", "s4", "water_content_gravimetric_wet", "<5", 5.0, "lt", None),           # censored
            ("m6", "s5", "water_content_gravimetric_wet", "120", 120.0, None, "questionable"),
            ("m7", None, "water_content_gravimetric_wet", "30", 30.0, None, None)]          # no sample
    for mid, smp, var, vag, x, cen, fl in rows:
        c.execute("""INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, unit_as_given,
                     value_num, unit_norm, value_norm, normalisation, censoring, is_derived, source_id, source_locator, qc_flag)
                     VALUES (?, ?, ?, 'Water loss', 'value', ?, '%', ?, 'percent', ?, 'identity', ?, 0, 'src:x', 'col W', ?)""",
                  (mid, smp, var, vag, x, x, cen, fl))
    return c


def test_dry_from_wet():
    c, out = _db(), {}
    K.dry_from_wet(c, out)
    r = out["dry_from_wet"]
    assert r["derived"] == 1 and r["sample_has_a_dry_value_not_derived"] == 1 and r["wet_100_or_more_not_derived"] == 1, r
    assert r["check_pairs"] == 1 and r["check_within_2pct"] == 1                     # 100 x 20 / 80 = 25: the measured 25 %
    new = c.execute("""SELECT sample_id, value_norm, value_as_given, is_derived, derivation, source_locator, qc_note FROM measurement
                       WHERE variable_code = 'water_content_gravimetric_dry' AND is_derived = 1""").fetchall()
    assert len(new) == 1
    smp, v, vag, der, deriv, loc, qn = new[0]
    assert smp == "s1" and abs(v - 100.0) < 1e-9 and vag == "50" and der == 1 and "100 x 50" in deriv and loc == "col W"
    assert "[audit-fix:dry_from_wet]" in qn
    out2 = {}
    K.dry_from_wet(c, out2)                                                           # idempotent
    assert out2["dry_from_wet"]["derived"] == 0
    assert c.execute("SELECT COUNT(*) FROM measurement WHERE variable_code = 'water_content_gravimetric_dry'").fetchone()[0] == 2


def test_external_package_reader():
    """(2026-11-07) a dataset downloaded through another repository's page (ORNL DAAC): ExtPkg reads metadata.json and its tables"""
    sys.path.insert(0, str(ROOT / "hpc" / "data" / "external_packages"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("stage", ROOT / "hpc" / "data" / "external_packages" / "stage_2026-11-07.py")
    st = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(st)
    base = Path(tempfile.mkdtemp())
    d = base / "doi_10.3334_ORNLDAAC_1759"
    d.mkdir()
    (d / "metadata.json").write_text(json.dumps(st.ORNL_1759), encoding="utf-8")
    (d / "NSlope_soil_physical_properties.csv").write_text("soil_pit_number,min_depth\nFB-1,0\n", encoding="utf-8")
    p = A.ExtPkg("doi_10.3334_ORNLDAAC_1759", base).load()
    assert p.doi == "10.3334/ornldaac/1759" and p.short == "ORNLDAAC_1759" and p.files == ["NSlope_soil_physical_properties.csv"]
    assert p.eml["licence_code"] == "CC-BY-4.0" and p.eml["creators"][0]["surname"] == "Bakian-Dogaheh" and p.eml["pub_date"] == "2020"
    assert A.pkg_url(p) == st.ORNL_1759["url"]
    assert set(OV["doi_10.3334_ORNLDAAC_1759/NSlope_soil_physical_properties.csv"]["columns"]) == set(st.CM)
    assert {"ornldaac", "sciencebase"} <= set(A.REPOS)


def test_material_ice_ignores_derived_values():
    """(2026-11-07) a sample coded as ice keeps its material when only a PROBE-derived dry-basis value is below 50 %"""
    c = _db()
    c.execute("CREATE TABLE sample (sample_id TEXT PRIMARY KEY, material_type_code TEXT, note TEXT)")
    c.execute("INSERT INTO sample VALUES ('s1', 'MAT_ICE', NULL)")                     # wet 50 % -> derived dry 100 %: not below 50 anyway
    c.execute("INSERT INTO sample VALUES ('s9', 'MAT_ICE', NULL)")
    c.execute("""INSERT INTO measurement (measurement_id, sample_id, variable_code, statistic, value_as_given, value_num, unit_norm, value_norm,
                 normalisation, is_derived, source_id, qc_flag) VALUES ('d9', 's9', 'water_content_gravimetric_dry', 'value', '10', 10, 'percent',
                 11.1, 'derived', 1, 'src:x', NULL)""")
    out = {}
    K.material_ice(c, out)
    assert out["material_ice"]["MAT_ICE -> MAT_SED"] == 0
    c.execute("""INSERT INTO measurement (measurement_id, sample_id, variable_code, statistic, value_as_given, value_num, unit_norm, value_norm,
                 normalisation, is_derived, source_id, qc_flag) VALUES ('m9', 's9', 'water_content_gravimetric_dry', 'value', '12', 12, 'percent',
                 12, 'identity', 0, 'src:x', NULL)""")
    K.material_ice(c, out)
    assert out["material_ice"]["MAT_ICE -> MAT_SED"] == 1                             # a measured value below 50 % still decides
