"""Tests for icecontent/ice_content.py.

Real-data checks:
 * Kanevskiy et al. Arctic Data Center files (Jago River 2018, drained-lake basins 2019): every derived column is
   recomputed from the raw masses/volumes in the same row.
 * Karjalainen et al. (2022) Supplementary_Data_1.xlsx: grid cells with method 'sg' that appear in both the VIC and
   GIC sheets are recomputed from the GIC with Eq. (2) and the Gs of their material class. Statistics are written to
   tests/out/karjalainen_reproduction.csv.
Run:  .venv/Scripts/python -m pytest -q tests
"""
import csv
import math
import os
import statistics
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from icecontent import ice_content as ic  # noqa: E402

OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)


def pct(s):
    s = s.strip().replace("%", "")
    return float(s) / 100.0


def num(s):
    return float(s.strip())


# ------------------------------------------------------------------------------------------------ identities
@pytest.mark.parametrize("w", [0.0, 0.05, 0.3, 1.0, 2.5, 8.1])
def test_wet_dry_roundtrip(w):
    assert ic.gic_dry_from_wet(ic.gic_wet_from_dry(w)) == pytest.approx(w, rel=1e-12, abs=1e-12)


def test_known_pairs():
    # 100 % dry basis = 50 % wet basis; STR2014 quotes 70->100 wt% gravimetric vs 30->60 wt% absolute ranges
    assert ic.gic_wet_from_dry(1.0) == pytest.approx(0.5)
    assert ic.gic_dry_from_wet(0.5) == pytest.approx(1.0)
    assert ic.gic_wet_from_dry(0.70) == pytest.approx(0.4118, abs=1e-4)


def test_masses():
    assert ic.gic_dry_from_masses(150.0, 100.0) == pytest.approx(0.5)
    assert ic.gic_wet_from_masses(150.0, 100.0) == pytest.approx(1 / 3)
    with pytest.raises(ValueError):
        ic.gic_dry_from_masses(90.0, 100.0)
    with pytest.raises(ValueError):
        ic.gic_dry_from_wet(1.0)


def test_vic_methods_consistent():
    # a saturated mineral sample: Gs 2.65, w = 0.40 -> dry density from phase relations with rho_i = 0.9
    w, gs, ri = 0.40, 2.65, 0.9
    v_s = 1.0 / gs                      # per gram of solids
    v_i = w / ri
    rho_d = 1.0 / (v_s + v_i)
    assert ic.vic_karjalainen_sg(w, gs, ri) == pytest.approx(ic.vic_karjalainen_dbd(w, rho_d, ri), rel=1e-12)
    rho_wet = rho_d * (1 + w)
    assert ic.vic_nieer_wet_density(w, rho_wet, ri) == pytest.approx(ic.vic_nieer_dry_density(w, rho_d, ri), rel=1e-12)
    assert ic.dry_density_from_bulk(rho_wet, w) == pytest.approx(rho_d)


def test_vic_bounds():
    for w in (0.0, 0.5, 2.0, 50.0):
        v = ic.vic_karjalainen_sg(w, 2.5)
        assert 0.0 <= v < 1.0
    with pytest.raises(ValueError):
        ic.vic_from_volumes(2.0, 1.0)


def test_shur_jorgenson_factor():
    assert ic.vic_from_vwc_shur_jorgenson(0.5) == pytest.approx(0.545)


def test_visible_ice_and_gost_index():
    assert ic.visible_ice_fraction_from_thickness(3, 7) == pytest.approx(0.3)
    idx = ic.gostr58325_iciness_index(3, 7)
    assert idx == pytest.approx(3 / 7)
    assert ic.gostr58325_index_to_fraction(idx) == pytest.approx(0.3)


def test_gost_classes():
    assert ic.gost_iciness_class(0.03, "clayey", "i_i")[1] == "non-icy"      # upper limits inclusive
    assert ic.gost_iciness_class(0.031, "clayey", "i_i")[1] == "slightly icy"
    assert ic.gost_iciness_class(0.81, "clayey", "i_i")[1] == "ice soil"
    assert ic.gost_iciness_class(0.70, "sand", "i_tot")[1] == "very icy"
    with pytest.raises(ValueError):
        ic.gost_iciness_class(0.1, "peat", "i_i")


def test_mf1994_cryofacies():
    assert ic.mf1994_cryofacies(1.0, "sand") == "I"
    assert ic.mf1994_cryofacies(0.80, "sand") == "SPI"
    assert ic.mf1994_cryofacies(0.60, "aggregate") == "ARI"
    assert ic.mf1994_cryofacies(0.40, "mud") == "IRM"
    assert ic.mf1994_cryofacies(0.10, "peat") == "IPP"
    assert ic.mf1994_cryofacies(0.40, "peat") is None


def test_derive_vic_provenance():
    d = ic.derive_vic("KAR2022_sg", 0.4, "wet", specific_gravity=2.5)
    rec = d.as_record()
    assert rec["inputs"]["gic_raw"] == 0.4 and rec["inputs"]["gic_basis"] == "wet"
    assert rec["inputs"]["gic_dry_used"] == pytest.approx(0.4 / 0.6)
    # project convention 0.917 is the default and is recorded (authors' decision 2026-10-06)
    assert rec["inputs"]["rho_ice"] == 0.917 and rec["method_code"] == "KAR2022_sg" and rec["source"] == "KAR2022"
    assert d.value == pytest.approx(ic.vic_karjalainen_sg(0.4 / 0.6, 2.5, 0.917))
    # reproducing the source needs its own constant, passed explicitly and recorded
    k = ic.derive_vic("KAR2022_sg", 0.4, "wet", specific_gravity=2.5, rho_ice=ic.RHO_ICE_CONVENTION)
    assert k.inputs["rho_ice"] == 0.9 and k.value > d.value
    n = ic.derive_vic("NIEER2026_dry", 1.2, "dry", dry_density=0.8, rho_ice=0.917)
    assert n.verified is False and n.inputs["dry_density"] == 0.8
    with pytest.raises(ValueError):
        ic.derive_vic("NIEER2026_dry", 1.2, "dry", dry_density=0.8)   # rho_ice must be explicit


P847262 = os.path.join(os.path.dirname(ROOT), "schema", "sources", "pangaea", "PANGAEA_847262.tab")


def test_basis_check_rules():
    assert ic.basis_check([120, 80], "wet")
    assert not ic.basis_check([120, 80], "dry")
    assert ic.basis_check([100, 100, 70], "dry")
    assert not ic.basis_check([], "dry")


@pytest.mark.skipif(not os.path.exists(P847262), reason="schema copy of PANGAEA.847262 not present")
def test_basis_check_pangaea_847262():
    t = open(P847262, encoding="utf-8").read().split("*/\n", 1)[1]
    rd = list(csv.reader(t.splitlines(), delimiter="\t"))
    i = rd[0].index("Water dm [%]")
    vals = [r[i] for r in rd[1:] if len(r) > i and r[i]]
    assert len(vals) == 43 and sum(1 for v in vals if float(v) == 100.0) == 19
    w = ic.basis_check(vals, "dry")
    assert w and "WET" in w[0]


# ------------------------------------------------------------------------------------------------ ADC (Kanevskiy)
JAGO = os.path.join(ROOT, "raw_strings", "arcticdata", "Jago_2018_Moisture_content.csv")
DTLB = os.path.join(ROOT, "raw_strings", "arcticdata", "DTLB_2019_Moisture_contents.csv")


def _rows(path):
    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:              # DTLB file contains a cp1252 en dash
        text = raw.decode("cp1252")
    import io
    with io.StringIO(text, newline="") as f:
        r = csv.DictReader(f)
        rows = []
        for row in r:
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            first = list(row.values())[0]
            if first:
                rows.append(row)
        return rows


@pytest.mark.skipif(not os.path.exists(JAGO), reason="ADC Jago file not present")
def test_adc_jago_reproduction():
    rows = _rows(JAGO)
    assert len(rows) >= 20
    worst = {}
    n_full = 0
    for row in rows:
        water = num(row["Mass of Water, g"]); dry = num(row["Dry Soil Mass, g"]); wet = num(row["Wet Soil Mass, g"])
        checks = {"gmc": (ic.gic_dry_from_masses(wet, dry), pct(row["Gravimetric Moisture Content, %"]), 6e-4)}
        if row["Total Volume, cm3"] and row["Volumetric Moisture Content, %"]:
            vol = num(row["Total Volume, cm3"])
            checks["ice_volume"] = (water / 0.9, num(row["Ice Volume, cm3"]), 0.06)
            checks["vmc"] = (ic.vic_from_ice_mass(water, vol, 0.9), pct(row["Volumetric Moisture Content, %"]), 6e-4)
            checks["dry_density"] = (ic.dry_density_from_masses(dry, vol), num(row["Dry Density, g/cm3"]), 6e-3)
            if row["Excess ice, g."] and row["Excess ice content, %."]:
                ex = num(row["Excess ice, g."])
                bag = num(row["Bag(s) Mass, g"])
                m_wo = num(row["Wet Soil Mass without excess ice + bags, g"]) - bag
                checks["excess_mass"] = (ic.excess_ice_mass_supernatant(wet, m_wo), ex, 0.11)
                eic_rep = pct(row["Excess ice content, %."]) if "%" in row["Excess ice content, %."] else num(row["Excess ice content, %."]) / 100
                checks["eic"] = (ic.eic_from_excess_ice_mass(ex, vol, 0.9), eic_rep, 6e-4)
                checks["gmc_wo_ei"] = (ic.gic_dry_without_excess(water, ex, dry), pct(row["GMC without EI"]), 6e-4)
                n_full += 1
        for k, (calc, rep, tol) in checks.items():
            d = abs(calc - rep)
            worst[k] = max(worst.get(k, 0), d)
            assert d <= tol, f"{row['Borehole']} {row['layer']} {k}: calc {calc} vs reported {rep}"
    assert n_full >= 20
    with open(os.path.join(OUT, "adc_jago_worst_abs_diff.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["quantity", "max_abs_diff", "n_rows_all_columns"])
        [w.writerow([k, v, n_full]) for k, v in worst.items()]


@pytest.mark.skipif(not os.path.exists(DTLB), reason="ADC DTLB file not present")
def test_adc_dtlb_reproduction():
    rows = [r for r in _rows(DTLB) if r.get("Gravimetric Moisture Content, %")]
    assert len(rows) >= 50
    n_checked = 0
    for row in rows:
        try:
            water = num(row["Mass of Water, g"]); dry = num(row["Dry Soil Mass, g"]); wet = num(row["Wet Soil Mass, g"])
        except ValueError:
            continue
        assert ic.gic_dry_from_masses(wet, dry) == pytest.approx(pct(row["Gravimetric Moisture Content, %"]), abs=6e-4)
        assert water / 0.9 == pytest.approx(num(row["Ice Volume, cm3"]), abs=0.06)
        if row.get("Sample volume, cm3") and row.get("Excess ice, g."):
            try:
                vol = num(row["Sample volume, cm3"]); ex = num(row["Excess ice, g."])
            except ValueError:
                continue
            # the ADC files use 0.9: reproducing them needs that constant explicitly
            assert ic.vic_from_ice_mass(water, vol, ic.RHO_ICE_CONVENTION) == pytest.approx(pct(row["Volumetric Moisture Content, %"]), abs=6e-4)
            assert ic.eic_from_excess_ice_mass(ex, vol, ic.RHO_ICE_CONVENTION) == pytest.approx(pct(row["Excess ice content, %."]), abs=6e-4)
            assert ic.gic_dry_without_excess(water, ex, dry) == pytest.approx(pct(row["GMC without EI"]), abs=6e-4)
        n_checked += 1
    assert n_checked >= 50


# ------------------------------------------------------------------------------------------------ Karjalainen 2022
KARJ = os.path.join(ROOT, "sources", "karjalainen_2022_Supplementary_Data_1.xlsx")


def _karj():
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(KARJ, data_only=True)
    V = {r[0]: r for r in wb["VIC n=437"].iter_rows(min_row=2, values_only=True) if r[0] is not None}
    G = {r[0]: r for r in wb["GIC n=380"].iter_rows(min_row=2, values_only=True) if r[0] is not None}
    return V, G


@pytest.mark.skipif(not os.path.exists(KARJ), reason="Karjalainen supplement not present")
def test_karjalainen_sg_reproduction():
    V, G = _karj()
    both = sorted(set(V) & set(G))
    assert len(both) == 187                      # as stated by the coding assistant; computed here
    rows, diffs = [], []
    for cid in both:
        v, g = V[cid], G[cid]
        method, vic, mat, cores = v[7], v[6], v[12], v[8]
        gic = g[6]
        pred = 100 * ic.vic_karjalainen_sg(gic / 100.0, ic.KARJALAINEN_GS[mat], ic.RHO_ICE_CONVENTION)
        d = pred - vic
        rows.append([cid, method or "", mat, cores, gic, vic, round(pred, 6), round(d, 6)])
        if method == "sg":
            diffs.append((abs(d), cores))
    with open(os.path.join(OUT, "karjalainen_reproduction.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "method", "material", "cores", "GIC_pct", "VIC_reported_pct", "VIC_recomputed_pct", "diff_pct_points"])
        w.writerows(rows)
    absd = [a for a, _ in diffs]
    n = len(absd)
    exact = sum(a <= 0.01 for a in absd)
    stats = dict(n_sg=n, n_exact_0p01=exact, n_within_0p5=sum(a <= 0.5 for a in absd), n_within_2=sum(a <= 2 for a in absd),
                 median=statistics.median(absd), mean=statistics.mean(absd), max=max(absd),
                 n_not_exact_multicore=sum(1 for a, c in diffs if a > 0.01 and (c or 1) > 1),
                 n_not_exact=sum(1 for a in absd if a > 0.01))
    with open(os.path.join(OUT, "karjalainen_reproduction_stats.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(list(stats)); w.writerow(list(stats.values()))
    assert n == 181
    # Eq. (2) with Gs 2.5/2.0/1.5 and Gi 0.9 reproduces the reported VIC to <=0.01 %VIC in most cells; the rest are
    # (almost all) multi-core cells, where the paper converted per sample/core before averaging.
    assert exact >= 140
    assert stats["n_not_exact_multicore"] >= stats["n_not_exact"] - 2


@pytest.mark.skipif(not os.path.exists(KARJ), reason="Karjalainen supplement not present")
def test_karjalainen_specific_cells():
    V, G = _karj()
    for cid in (30, 60, 331, 355, 356, 617):    # single-core cells, reported VIC reproduced exactly
        v, g = V[cid], G[cid]
        pred = 100 * ic.vic_karjalainen_sg(g[6] / 100.0, ic.KARJALAINEN_GS[v[12]], ic.RHO_ICE_CONVENTION)
        assert pred == pytest.approx(v[6], abs=1e-6), cid
