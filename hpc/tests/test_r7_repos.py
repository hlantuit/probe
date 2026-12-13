"""Tests of the round-7 fixes (R7 2026-10-29, fix check of round 6, repositories and PANGAEA items) in hpc/repos_adc.py (Ludwig YKD frozen peat rows,
Jago integer densities beside 999 codes, PFThaw dated plant macrofossils and the Cussac-Medoc latitude, Gunther 'Bulk density:' methods),
hpc/repos_colmap.py ('g-soil cm-3') and hpc/pangaea_adapter.py (757270 TN in mg/g printed as %, its C/N a mass ratio). Synthetic rows from the
packets plus the local raw copies (harvest_databases/raw/...); tests whose raw file is missing here are skipped. No database, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_r7_repos.py        (PSDB and DATA default to the project root / a temp folder)
"""
import csv
import functools
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r7_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402
import repos_colmap as M  # noqa: E402
import repos_core as RC  # noqa: E402
import pangaea_adapter as pa  # noqa: E402

ADC = ROOT / "harvest_databases" / "raw" / "arcticdata"
FAILS = []

try:
    import pytest
    skip = pytest.skip
except ImportError:                       # plain-python run
    pytest = None

    class Skipped(Exception):
        pass

    def skip(msg):
        raise Skipped(msg)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    assert ok, name
    return ok


def _tbl(fname, names, rows, specs, kind="sample", pkg=None):
    t = SimpleNamespace(fname=fname, sheet=None, label=fname, key=f"pkg/{fname}", kind=kind, reason=None, specs=specs, ov={},
                        layout={"names": names}, data_rows=list(enumerate(rows)), rows=rows, pkg=pkg)
    t.cols = [{"index": j, "name": n, "n_numeric": 0, "vmin": None} for j, n in enumerate(names)]
    return t


class _Pkg:
    def __init__(self, dirname, title="permafrost soils", methods=""):
        self.dirname = dirname
        self.ctxd = {"title": title, "keywords": "permafrost", "abstract": ""}
        self.eml = {"methods": methods}


def _m(var, raw="1", unit="%", header=None):
    return {"var": var, "raw": raw, "unit": unit, "header": header or var, "tbl": None, "i": 0, "j": 0}


def _sm(label, meas, extra=None):
    return {"label": label, "sample_type": None, "meas": meas, "rows": [{"extra": extra or {}}], "strat": None, "unit": "cm", "top": None,
            "bottom": None, "value": None}


# ---------------------------------------------------------------- item 1: Ludwig 2018 YKD frozen peat rows
def test_ludwig_frozen_peat():
    ykd = _Pkg("doi_10.18739_A2TQ5RD9K", "Yukon-Kuskokwim Delta permafrost soils")
    row = [_m("water_content_gravimetric_dry", "4.706004427", "g/g", "GWC"), _m("loss_on_ignition", "75.71942446", "%", "SOM"),
           _m("dry_bulk_density", "0.158387417", "g/cm3", "BD")]
    mat, rule, _ = A.sample_material(ykd, _sm("6_2_0-9_2016-11-28", row, {"Phase": "Frozen", "Horizon": "M"}), {"label": "6"})
    check("1 Ludwig Phase Frozen, SOM 75.7 % -> MAT_ORG, not 'bulk frozen' (fixcheck_058)", mat == "MAT_ORG" and "R7" in rule, (mat, rule))
    low = [_m("water_content_gravimetric_dry", "0.4", "g/g", "GWC"), _m("loss_on_ignition", "8.1", "%", "SOM")]
    mat, _r, _ = A.sample_material(ykd, _sm("6_2_60-70", low, {"Phase": "Frozen"}), {"label": "6"})
    check("1 Ludwig frozen mineral row (SOM 8 %) stays MAT_CORE", mat == "MAT_CORE", mat)
    other = _Pkg("doi_10.18739_A2XP6V496", "Jago River permafrost soils")
    mat, _r, _ = A.sample_material(other, _sm("x", [_m("water_content_gravimetric_dry", "80"), _m("total_organic_carbon", "30")]), {"label": "x"})
    check("1 frozen peat is MAT_ORG in every ADC package (PI 2026-10-29)", mat == "MAT_ORG", mat)


# ---------------------------------------------------------------- item 2: Jago 2022 integer densities
def test_jago_whole_density_with_999():
    col = [x for x in ["0", "1", "1", "2", "1", "0", "1", "1", "1", "1", "1"]] + ["999", "999", ""]
    t = _tbl("Jago_Soils_data_archive_2022.csv", ["DensDry_gcm3"], [[x] for x in col], {0: {"role": "variable", "variable": "dry_bulk_density"}})
    check("2 a whole-number density column with two '999' codes is still whole-number (fixcheck_062)", A.whole_density_column(t, 0))
    t2 = _tbl("x.csv", ["DensDry_gcm3"], [[x] for x in ["0.53", "1", "1.2", "2", "1", "0.9", "1", "1", "1", "1", "999"]], {0: {"role": "variable"}})
    check("2 a density column with decimals is still not flagged", not A.whole_density_column(t2, 0))
    f = ADC / "doi_10.18739_A2XP6V496" / "Jago_Soils_data_archive_2022.csv"
    if not f.exists():
        skip("Jago 2022 not harvested here")
    with open(f, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    j = rows[0].index("DensDry_gcm3")
    vals = Counter(r[j] for r in rows[1:] if len(r) > j)
    t3 = _tbl(f.name, rows[0], [r for r in rows[1:]], {j: {"role": "variable", "variable": "dry_bulk_density"}})
    check("2 the real Jago 2022 column (0/1/2 and 999) is detected", A.whole_density_column(t3, j) and vals["999"] == 2 and vals["1"] > 300, vals)


# ---------------------------------------------------------------- item 4: PFThaw dated macrofossils and the Cussac-Medoc latitude
def test_pfthaw_dated_plants_and_latitude():
    pkg, f = _Pkg("doi_10.18739_A27M0427G", "Permafrost thaw database"), {"label": "Alaska, USA"}
    for md in ("Salix", "Populus", "Populus log", "Equisetum", "Rhizomes", "Trunk fragment", "Salix wood"):
        sm = _sm("Beta-222489", [_m("radiocarbon_age", "9230", "yr"), _m("radiocarbon_age_error", "60", "yr"), _m("calibrated_age", "10400", "cal yr BP")],
                 {"Material Dated": md})
        mat, rule, given = A.sample_material(pkg, sm, f)
        check(f"4 PFThaw 'Material Dated' {md!r} -> MAT_REMAINS (fixcheck_068)", mat == "MAT_REMAINS", (mat, rule))
    for md in ("Peat", "bulk sediment", "Quartz", '"fluvial sediments"', "DOC"):
        sm = _sm("x", [_m("radiocarbon_age", "9230", "yr")], {"Material Dated": md})
        check(f"4 {md!r} is not a macrofossil", A.sample_material(pkg, sm, f)[0] != "MAT_REMAINS")
    row = ["Lenoble et al.", "2012", "Cussac-Medoc", "France", "BDX-14593", "", "Quartz", "26600", "1800", "26600", "OSL", "41.115", "-0.75"]
    note = A.source_coord_typo(pkg, row, "41.115", "-0.75")
    check("4 Cussac-Medoc 41.115 is flagged as a source typo, kept as given (fixcheck_069)", note and "45.1" in note and "kept as given" in note, note)
    check("4 the same place at another latitude is not flagged", A.source_coord_typo(pkg, row, "45.115", "-0.75") is None)
    check("4 another package is not flagged", A.source_coord_typo(_Pkg("doi_10.18739_A2XXXXXXX"), row, "41.115", "-0.75") is None)


# ---------------------------------------------------------------- item 6: Gunther 2024 bulk density
def test_gunther_bulk_density():
    d = ("Bulk density (g-soil cm-3) was measured differently for mineral soils (polar desert and mesic tundra bottom) than organic soils "
         "(wet meadow and mesic tundra top). Mineral soil bulk density was measured on the <2mm fraction to exclude rock content.")
    r = M.rule_column({"name": "Bulk Density (g-soil cm-3)", "definition": d, "unit_eml": "gramsPerCubicCentimeter", "index": 0},
                      {"title": "South Baffin soil carbon", "keywords": "soil", "entity": "Geochemistry_Data.csv"})
    check("6 'Bulk Density (g-soil cm-3)' is read as a density variable (fixcheck_059/060)", r["role"] == "variable" and r["variable"] ==
          "bulk_density_unspecified" and r["unit"] == "g cm-3", r)
    check("6 'g cm-3' normalises to g_per_cm3", RC.normalize_unit("g_per_cm3", r["unit"])[0] == "g_per_cm3")
    check("6 other qualified units", M.resolve_unit({"unit_hdr": "g dry soil/cm3"})[0] == "g/cm3" and M.resolve_unit({"unit_hdr": "mg-C g-1"})[0] == "mg-C g-1")
    methods = ("Bulk density: Soil samples were shipped to Bowdoin College and stored at 4 Celsius (C) until analysis. We measured fine fraction bulk "
               "density of the mineral soils to exclude rock content from the calculations. Soil samples were dried and sieved to measure the mass of "
               "the material less than 2 mm. Percent Carbon (C) and Nitrogen (N): ...")
    t = _tbl("Geochemistry_Data.csv", ["Bulk Density (g-soil cm-3)"], [["0.1140"]], {0: {**r, "index": 0}},
             pkg=_Pkg("doi_10.18739_A2PR7MW35", methods=methods))
    A.bd_basis_from_methods(t)
    check("6 Gunther methods 'Bulk density: ... dried' -> dry_bulk_density, fine-fraction note", t.specs[0]["variable"] == "dry_bulk_density"
          and "fine fraction" in t.specs[0]["definition_note"], t.specs[0])
    beil = _tbl("x.csv", ["bd"], [["0.02"]], {0: {"role": "variable", "variable": "bulk_density_unspecified"}},
                pkg=_Pkg("doi_10.18739_A2HD7NS94", methods="Bulk_density_method: 1-5cc known-volume subsamples, dried 95C"))
    A.bd_basis_from_methods(beil)
    check("6 Beilman 'Bulk_density_method' still works (R6)", beil.specs[0]["variable"] == "dry_bulk_density" and
          "fine fraction" not in beil.specs[0]["definition_note"])
    nod = _tbl("x.csv", ["bd"], [["1.2"]], {0: {"role": "variable", "variable": "bulk_density_unspecified"}},
               pkg=_Pkg("x", methods="Bulk density: field cores of known volume were weighed."))
    A.bd_basis_from_methods(nod)
    check("6 a 'Bulk density:' step without drying keeps the basis unspecified", nod.specs[0]["variable"] == "bulk_density_unspecified")
    if (ADC / "doi_10.18739_A2PR7MW35" / "eml.xml").exists():
        pk = A.Pkg("doi_10.18739_A2PR7MW35", ADC).load()
        check("6 the real Gunther EML methods match", bool(A.BD_METHOD_DRY.search(pk.eml["methods"])))


# ---------------------------------------------------------------- item 5: PANGAEA 757270 TN mg/g
@functools.lru_cache(maxsize=None)
def bundle757():
    if not (pa.RAW / "757270" / "data.tab").exists():
        skip("PANGAEA 757270 not harvested here")
    from gidb import loader, units
    con = loader.create_db(Path(tempfile.mkdtemp()) / "vocab.gpkg")
    canon = dict(con.execute("SELECT code, canonical_unit FROM vocab_term WHERE slot='variable'").fetchall())
    con.close()
    mapping, rules = pa.load_mapping()
    b, _, _ = pa.build_bundle("757270", mapping, rules, canon, Counter(), Counter(), {})
    ms = b.get("measurement", [])
    for m in ms:
        units.apply(m, canon.get(m["variable_code"]), ms)
    return ms


def test_757270_tn_permil():
    ms = bundle757()
    tn = [m for m in ms if m["variable_code"] == "total_nitrogen"]
    fixed = [m for m in tn if m["value_norm"] is not None and m["value_num"] is not None and abs(m["value_norm"] - m["value_num"] / 10) < 1e-9]
    kept = [m for m in tn if m["qc_flag"] == "questionable" and "unit of this row uncertain" in (m["qc_note"] or "")]
    check("5 757270 TN / 10 on the rows whose C/N = TOC/(TN/10) (fixcheck_033/034)", len(fixed) == 42 and all("x0.1" in m["normalisation"] for m in fixed),
          (len(tn), len(fixed)))
    check("5 TN 1.20 (TNW-99_8m Ah2) -> 0.12 %", any(m["value_as_given"] == "1.20" and abs(m["value_norm"] - 0.12) < 1e-9 for m in fixed))
    check("5 the two TNW-99_9d rows that fit TN as % are kept and flagged", len(kept) == 2 and all(m["value_norm"] == m["value_num"] for m in kept),
          [(m["value_as_given"], m["value_norm"]) for m in kept])
    cn = [m for m in ms if (m["variable_as_given"] or "").startswith("Carbon/Nitrogen ratio")]
    check("5 757270 C/N -> toc_tn_ratio_mass", cn and {m["variable_code"] for m in cn} == {"toc_tn_ratio_mass"}, Counter(m["variable_code"] for m in cn))


def test_tn_check_needs_the_ratio():
    roles = [{"kind": "var", "name": "Nitrogen, total", "unit": "%", "idx": 0}, {"kind": "var", "name": "Carbon, organic, total", "unit": "%", "idx": 1},
             {"kind": "var", "name": "Carbon/Nitrogen ratio", "unit": None, "idx": 2}]
    pct = [[f"{n:.2f}", f"{c:.1f}", f"{c / n:.0f}"] for n, c in [(0.1 + 0.02 * k, 1.0 + 0.3 * k) for k in range(15)]]
    check("5 a TN column that is % (C/N = TOC/TN) is left alone", pa.tn_permil_check(roles, pct) == {})
    mg = [[f"{n * 10:.2f}", f"{c:.1f}", f"{c / n:.0f}"] for n, c in [(0.1 + 0.02 * k, 1.0 + 0.3 * k) for k in range(15)]]
    got = pa.tn_permil_check(roles, mg)
    check("5 a TN column in mg/g (C/N = TOC/(TN/10)) is found", got and got["tn"] == 0 and got["cn"] == 2 and got["n"] == 15, got)
    check("5 fewer than 10 rows decide nothing", pa.tn_permil_check(roles, mg[:8]) == {})


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "Skipped":
                    print(f"SKIP {name}: {e}")
                elif not isinstance(e, AssertionError):
                    print(f"ERROR {name}: {type(e).__name__}: {e}")
                    FAILS.append(name)
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)
