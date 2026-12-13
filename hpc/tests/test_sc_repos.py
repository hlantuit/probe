"""Tests of the source-complete review fixes (source-complete review, 2026-10-27) in the repository loaders: hpc/repos_adapter.py (ENA BioSamples, reviewer packet
repository_005: record-level scope screen, genome bins in the alias, longitude sign against the country, depth = elevation, the PRJEB4022 swap,
negative and decimal-comma depths, per-study depth unit) and hpc/repos_adc.py (Alaska permafrost soils releases A21V5BG5T 2026, A27P8TG0G 2024,
A2PR7MW2P 2023, packets repository_003 / 004 / 008: 'ND' rows, YKD LTEM TotalN / TotalC swap, assigned 14C ages, 'Assumed' d13C, 14C C%, estimated
moisture / density, YK- 14C rows, '14C Organic carbon' material, Colville Delta cores under water, site ids of the family's site tables, study-area
placement). Synthetic rows taken from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_sc_repos.py        (PSDB and DATA default to the project root / a temp folder)
"""
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="sc_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adapter as R  # noqa: E402
import repos_adc as A  # noqa: E402
from repos_core import Bundle, Ctx  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    assert ok, name
    return ok


def _rec(**kw):
    r = {k: "" for k in ("sample_accession", "study_accession", "sample_title", "sample_alias", "description", "scientific_name", "environment_biome",
                         "environment_feature", "environment_material", "broad_scale_environmental_context", "local_environmental_context",
                         "environmental_medium", "isolation_source", "country", "lat", "lon", "depth", "elevation")}
    r.update(kw)
    return r


TERMS = ["permafrost", "yedoma", "ice+wedge", "ice-wedge", "ground+ice", "pingo", "cryopeg", "palsa", "thermokarst", "active+layer"]


# ---------------------------------------------------------------- ENA
def test_ena_genome_bins():
    check("ENA bin in the alias ('S6_bin.4')", R.ena_is_derived(_rec(sample_title="TP.T20_1", sample_alias="S6_bin.4")))
    check("ENA 'Permafrost MAG16' / '... Region MAGs' / MISAG / maxbin2 / metabat", all(R.ena_is_derived(_rec(sample_title=t)) for t in
          ("Permafrost MAG16", "NSF Dimensions Siberian Kolyma Indgirkia Lowland Region MAGs", "MISAG Single Amplified Genome", "maxbin2.071_sub", "metabat.119")))
    check("ENA 'Kolyma_..._Bin08_7.2m' alias", R.ena_is_derived(_rec(sample_alias="Kolyma_AL3-15_SIPES_LLOYD_Bin08_7.2m")))
    check("ENA a field sample is not a bin ('Magadan soil', 'Palsa_AWI_4')", not R.ena_is_derived(_rec(sample_title="Magadan soil core 3", sample_alias="Palsa_AWI_4")))


def test_ena_scope_screen():
    # every record of the search holds a search word somewhere: a broad context 'permafrost region' unless the case says otherwise
    S = lambda **kw: (R.ena_scope(_rec(**{"broad_scale_environmental_context": "permafrost region", **kw}), TERMS) or (None, None, "in"))[2]
    check("water: thermokarst lake surface water", S(environment_material="surface water", environment_feature="thermokarst lake",
                                                    scientific_name="aquatic metagenome") == "water")
    check("water: water-body-derived ice of a seep", S(environment_material="water-body-derived ice [ENVO:01001557]", environment_feature="seep") == "water")
    check("water: snow on a pingo", S(environment_material="snow [ENVO:01000406]", environment_feature="pingo") == "water")
    check("lake sediment ('themokarst lake sediment', PRJEB49195)", S(environment_material="themokarst lake sediment", scientific_name="metagenome") == "lake_sediment")
    check("PRJEB49195 sub-lagoon 'permafrost' stays", S(environment_material="permafrost", environment_feature="nearly-closed thermokarst lagoon",
                                                       description="sediment cores of permafrost") == "in")
    check("Vault Creek permafrost tunnel lake sediment stays", S(sample_title="Vault Creek Permafrost Tunnel", environment_material="lake sediment, ENVO:00000546") == "in")
    check("plant: Leaf / Root of a palsa", S(environment_material="Leaf", scientific_name="plant metagenome") == "plant")
    check("'Non-permafrost' isolation source", S(isolation_source="Non-permafrost", scientific_name="metagenome") == "non_permafrost")
    check("culture: MIGS Cultured ... Marinobacter", S(sample_title="MIGS Cultured Bacterial/Archaeal sample from Marinobacter sp. M2C",
                                                       scientific_name="Marinobacter sp. M2C", environment_material="Cryopeg brine water") == "culture")
    check("false hit: Salpingoeca (*pingo* inside a word)", S(sample_title="Salpingoeca rosetta Px1", isolation_source="Shallow lagoon",
                                                               scientific_name="Salpingoeca rosetta", broad_scale_environmental_context="") == "false_hit")
    check("rice 'NP168-pingo' is a single-organism sample", S(sample_title="NP168-pingo", scientific_name="Oryza sativa Japonica Group",
                                                                 broad_scale_environmental_context="") == "organism")
    check("'ppermafrost' typo is not a false hit", S(sample_title="Metagenome or environmental sample from ppermafrost", scientific_name="permafrost metagenome",
                                                          broad_scale_environmental_context="") == "in")
    check("PI E: microcosm, incubated, treated is out", S(sample_title="cDNA_palsa_1_t0", description="microcosm, incubated, treated",
                                                         environment_material="soil") == "experiment")
    check("PI E: 'Post_incubation' is out", S(description="Intact palsa-Depth_48_50- Post_incubation-Treatmean_None", environment_material="soil") == "experiment")
    check("PI E: 'Pre_incubation' field state stays", S(description="Intact palsa-Depth_87-112- Pre_incubation-Treatmean_None", environment_material="soil") == "in")
    check("PI E: '9 m control, 0 day incubation' stays", S(sample_title="9m_C_Initial_NAdeg", description="9 m control, 0 day incubation",
                                                          environment_material="soil", environment_feature="permafrost") == "in")
    check("PI E: cryopeg brine stays", S(isolation_source="Permafrost cryopeg brine", scientific_name="brine metagenome") == "in")
    check("melt water of massive ice stays", S(environment_material="water", environment_feature="Massive ice", scientific_name="aquatic metagenome") == "in")
    check("sea water", S(environment_material="sea water [ENVO:00002149]", scientific_name="seawater metagenome") == "sea")
    check("chemostat of seawater + permafrost is an experiment", S(isolation_source="seawater (chemostat with addition of Moraine permafrost)",
                                                                   scientific_name="seawater metagenome") == "experiment")
    check("active layer soil stays", S(environment_material="active layer soil", scientific_name="soil metagenome") == "in")
    kind = R.ena_scope(_rec(environment_material="lake water", scientific_name="freshwater metagenome"), TERMS)
    check("the tag kind is one scope_check reads (water / lake / marine / other)", kind[0] in ("water", "lake", "marine", "other"), kind)


def test_ena_longitude_sign():
    check("PRJEB42267 'Greenland' at 50.26 E -> -50.26", R.ena_lon_sign_fix(67.09394, 50.26298, "Greenland")[0] == -50.26298)
    check("PRJEB8005 'USA' at 149.22556 E -> W", R.ena_lon_sign_fix(63.88305, 149.22556, "USA")[0] == -149.22556)
    check("PRJEB102566 'Canada' at 77.69575 E -> W", R.ena_lon_sign_fix(55.22657, 77.69575, "Canada")[0] == -77.69575)
    check("Russia 72.5 N 128.3 E unchanged", R.ena_lon_sign_fix(72.53743, 128.28635, "Russia") is None)
    check("USA Aleutians (52 N 175 E) unchanged", R.ena_lon_sign_fix(52.9, 173.2, "USA: Attu") is None)
    check("Yukon point 60.98 N 130.50 W 'USA' unchanged (no false flip)", R.ena_lon_sign_fix(60.9853, -130.5013, "USA") is None)
    fx = R.ena_lon_sign_fix(63.878361, 149.252, "", neighbours=["usa", "usa"])
    check("PRJEB4022 (no country) -> W from the country of other studies at the place", fx and fx[0] == -149.252 and "no country" in fx[1], fx)
    check("no country and no neighbour: unchanged", R.ena_lon_sign_fix(63.878361, 149.252, "", neighbours=[]) is None)


def _depth(text, rec=None, study_unit=None, study_big=False):
    b = Bundle("t", "t", "t", [])
    C = Ctx("t")
    ok = R.bio_depth(b, "src:x", C, "smp:1", "occ:1", text, rec=rec, study_unit=study_unit, study_big=study_big)
    return ok, (b.d.get("position") or [None])[0], C, [q["rule"] for q in b.d.get("qc_issue", [])]


def test_ena_depths():
    ok, p, C, q = _depth("6,07", _rec(sample_title="Initial Marine Isotope Stage (MIS) 2 607-647cm rep 1"))
    check("decimal comma '6,07' read as 6.07 m (title 607-647cm says metres)", ok and p["value"] == 6.07 and p["unit"] == "m" and "decimal comma" in p["note"], p)
    ok, p, C, q = _depth("-9", _rec(sample_title="9m_C_Initial_NAdeg", description="9 m control, 0 day incubation"))
    check("negative '-9' with title '9m_...' -> 9 m below the surface, derived", ok and p["value"] == 9.0 and p["unit"] == "m" and p["basis"] == "derived", p)
    ok, p, C, q = _depth("-6", _rec(sample_title="s-PFSW14", description="solid phase: seawater + permafrost"))
    check("negative '-6' without a stated depth stays as written and is flagged", ok and p["value"] == -6.0 and "depth_negative_sign" in q, (p, q))
    ok, p, C, q = _depth("30-40", _rec(sample_alias="44.LPE.Core.4.HR.30.40.cm.23.03.23"))
    check("'30-40' with alias '...30.40.cm' -> cm", ok and p["unit"] == "cm" and p["top"] == 30.0, p)
    ok, p, C, q = _depth("2.5", _rec(sample_title="AK07"), study_big=True)
    check("unitless 2.5 in a study with unitless values above 10 is flagged too", ok and "depth_unit_doubtful" in q, q)
    ok, p, C, q = _depth("0.5", _rec(sample_title="x"), study_unit="cm")
    check("the study's stated unit is used for a unitless value", ok and p["unit"] == "cm" and p["basis"] == "inferred", p)
    check("Tree of Life: depth '506' beside elevation '504.0' is the elevation", R.ena_depth_is_elevation(_rec(depth="506", elevation="504.0")))
    check("a depth of 1.2 m is not an elevation", not R.ena_depth_is_elevation(_rec(depth="1.2", elevation="1.0")))
    rows = [_rec(study_accession="PRJEB4022", depth="700", elevation=e) for e in ("0.3", "0.51", "0.1")] + \
           [_rec(study_accession="PRJEB8005", depth="0.2", elevation="675.0")] * 3
    check("PRJEB4022: depth and elevation swapped (constant 700, elevations 0.1-0.51)", R.ena_swapped_studies(rows) == {"PRJEB4022"})
    units, big = R.ena_study_depth_units([_rec(study_accession="S1", depth="0.95--1.07", description="core samples from 95-107 cm"),
                                          _rec(study_accession="S1", depth="1.42", description="sampled at 142 cm depth"),
                                          _rec(study_accession="S2", depth="12.5"), _rec(study_accession="S2", depth="2.5"),
                                          _rec(study_accession="S3", depth="43.05"), _rec(study_accession="S3", depth="0.23")])
    check("study units: S1 metres from its descriptions; S2 one cm-like scale; S3 mixed (not flagged)", units == {"S1": "m"} and big == {"S2"}, (units, big))


# ---------------------------------------------------------------- ADC helpers
def _tbl(fname, names, rows, specs, kind="sample", release_type=None):
    t = SimpleNamespace(fname=fname, sheet=None, label=fname, key=f"pkg/{fname}", kind=kind, reason=None, specs=specs, ov={}, entity=None, fmts=None,
                        layout={"names": names, "unit_sub": {}}, data_rows=list(enumerate(rows)), rows=rows)
    t.cols = A.build_columns(t, t.data_rows)
    if release_type:
        t.release_type = release_type
    return t


def _plan():
    pkg = SimpleNamespace(dirname="doi_10.18739_TEST", eml={}, ctxd={"title": "permafrost soils", "keywords": ""})
    return A.Plan(pkg)


V = lambda var, unit="%": {"role": "variable", "variable": var, "unit": unit}


def _meas(plan):
    return [(sm["label"], m["var"], m["raw"], m.get("note"), m.get("est"), m.get("age")) for f in plan.features.values() for sm in f["samples"].values() for m in sm["meas"]]


def test_adc_cn_swap_block():
    names = ["SampleIDChem", "Project", "SiteID", "LOI_pct", "TotalN_pct", "TotalC_pct"]
    specs = {0: {"role": "sample"}, 1: {"role": "extra"}, 2: {"role": "feature"}, 3: V("loss_on_ignition"), 4: V("total_nitrogen"), 5: V("total_carbon")}
    good = [["A-01", "Other", "A", "10", "0.3", "5.1"]]
    ykd = [[f"YKDE-Kash-Exp2-{k:03d}", "YKD LTEM", "YKDE-Kash-Exp2", loi, tn, tc] for k, (loi, tn, tc) in enumerate(
        [("61.9", "42.7", "0.624"), ("58.5", "43", "1.01"), ("8.7", "4.76", "0.298"), ("6.5", "3.14", "0.204"), ("5.2", "2.48", "0.17"), ("6", "2.89", "0.198"),
         ("6.7", "3.04", "0.209"), ("4.8", "2.36", "0.171"), ("5.1", "2.8", "0.173"), ("5.1", "2.07", "0.155"), ("4.1", "1.72", "0.114")])]
    t = _tbl("Tbl_Soil_Chemical_2026.csv", names, good + ykd + good, specs, release_type="chem")
    sw = A.swapped_cn_rows(t)
    check("YKD LTEM block of 11 rows TN > TC with LOI support: swapped; the normal rows not", sw == set(range(1, 12)), sw)
    t2 = _tbl("x.csv", names, [[f"S{k}", "P", "S", "0.5", "2", "1"] for k in range(12)], specs, release_type="chem")
    check("TN > TC without LOI support (TN / LOI 4): not swapped", A.swapped_cn_rows(t2) == set())
    t3 = _tbl("y.csv", names, ykd[:6], specs, release_type="chem")
    check("a run shorter than 10 rows: not swapped (single HL-YMA1-187-like rows stay)", A.swapped_cn_rows(t3) == set())
    plan = _plan()
    A.process_table(plan, t, t.rows, {}, Ctx("adc"))
    got = {(lab, var): raw for lab, var, raw, *_ in _meas(plan)}
    check("Kash-Exp2-000: 'TotalN' 42.7 loaded as total_carbon, 'TotalC' 0.624 as total_nitrogen",
          got.get(("YKDE-Kash-Exp2-000", "total_carbon")) == "42.7" and got.get(("YKDE-Kash-Exp2-000", "total_nitrogen")) == "0.624", got)
    check("the normal row keeps its variables", got.get(("A-01", "total_nitrogen")) == "0.3")


def test_adc_ages_d13c_c14_carbon_nd():
    names = ["RC_SampleID", "SiteID", "Age", "AgeError", "AgeText", "d13C", "d13C_Source", "C%", "Notes"]
    specs = {0: {"role": "sample"}, 1: {"role": "feature"}, 2: V("radiocarbon_age", "yr BP"), 3: V("radiocarbon_age_error", "yr"), 4: {"role": "extra"},
             5: V("d13c_toc", "permil"), 6: {"role": "extra"}, 7: V("total_carbon"), 8: {"role": "extra"}}
    rows = [["TF-R5-020", "TF-R5", "100", "", "RC lab age=modern", "", "", "", "105 pMC, Assigned Age of 100 based on distance from TK edge"],
            ["TF-T1-191-059", "TF-T1-191", "50", "45", "RC lab age=-725", "", "", "", "age assigned to 50 based on distance to collapse edge"],
            ["K1-P1-062", "K1-P1", "1230", "30", "", "-25.00", "Assumed", "", ""],
            ["BSC18_009r", "BSC18", "3400", "25", "", "-27.1", "MEASURED", "38.44", ""],
            ["ND", "ND", "0", "0", "", "", "", "", "No data"],
            ["YK-T3-025-61", "T3-025", "2710", "30", "", "", "", "", ""]]
    t = _tbl("Data_Tables_Alaska_Permafrost_Soils_SoilC14_2023.csv", names, rows, specs, release_type="c14")
    plan = _plan()
    A.process_table(plan, t, t.rows, {}, Ctx("adc"))
    ms = _meas(plan)
    ages = {lab: (raw, age) for lab, var, raw, n, e, age in ms if var == "radiocarbon_age"}
    check("assigned age 100: the lab's age 'modern' from AgeText is loaded instead", ages.get("TF-R5-020", (None,))[0] == "modern" and ages["TF-R5-020"][1]["assigned"], ages)
    check("assigned age 50: the lab's age -725 is loaded", ages.get("TF-T1-191-059", (None,))[0] == "-725", ages)
    check("d13C_Source 'Assumed' -25 not loaded; MEASURED -27.1 loaded",
          not any(lab == "K1-P1-062" and var.startswith("d13c") for lab, var, *_ in ms) and any(lab == "BSC18_009r" and var == "d13c_toc" for lab, var, *_ in ms), ms)
    check("14C table C% not loaded as total_carbon", not any(var == "total_carbon" for _, var, *_ in ms))
    check("the 'ND' placeholder row is not a sample and builds no feature 'ND'", "ND" not in plan.features and not any(lab == "ND" for lab, *_ in ms))
    check("YK- 14C row of SiteID 'T3-025' goes to the YKD site 'YKDE-T3-025'", "YKDET3025" in plan.features and "T3025" not in plan.features, list(plan.features))
    sm = next(iter(plan.features["YKDET3025"]["samples"].values()))
    sm["rows"][0]["extra"]["Type"] = "Sediment Organic carbon"
    mat = A.sample_material(plan.pkg, sm, plan.features["YKDET3025"])
    check("14C Type 'Sediment Organic carbon' (the dated fraction) does not make the sample MAT_ORG", mat[0] != "MAT_ORG", mat)


def test_adc_estimated_moisture_density():
    names = ["SampleIDFnl", "SiteID", "DensDry_gcm3", "DensMethod", "Moist_volpct", "MoistMethod", "Ice_volpct"]
    specs = {0: {"role": "sample"}, 1: {"role": "feature"}, 2: V("dry_bulk_density", "g/cm3"), 3: {"role": "extra"}, 4: V("water_content_volumetric"),
             5: {"role": "extra"}, 6: V("ice_content_volumetric")}
    rows = [["JG-DA2-2011-046", "JG-DA2", "0.91", "meas", "78.87", "Wt-Vol corr", "85.97"],
            ["AUTC08-2-2008-624", "AUTC08-2", "1.2", "vol estim", "40", "Grav-Vol Corr; 20.224*LN(x)-24.1", "43.6"],
            ["TF-C06-2023-000", "TF-C06", "0.3", "meas", "16.41", "meas", "17.9"]]
    t = _tbl("tbl_Soil_Physical_2024.csv", names, rows, specs, release_type="phys")
    plan = _plan()
    A.process_table(plan, t, t.rows, {}, Ctx("adc"))
    est = {(lab, var): bool(e) for lab, var, raw, n, e, age in _meas(plan)}
    check("Moist_volpct 'Wt-Vol corr' and the Ice_volpct computed from it are estimates", est[("JG-DA2-2011-046", "water_content_volumetric")]
          and est[("JG-DA2-2011-046", "ice_content_volumetric")] and not est[("JG-DA2-2011-046", "dry_bulk_density")], est)
    check("DensMethod 'vol estim' is an estimate", est[("AUTC08-2-2008-624", "dry_bulk_density")], est)
    check("measured rows are not touched", not any(v for (lab, _), v in est.items() if lab == "TF-C06-2023-000"), est)


def test_adc_colville_and_family_location():
    f = {"key": "COLVT132005", "label": "COLV-T1-3-2005", "attr_rows": [], "intervals": {}, "samples": {}}
    check("Colville Delta COLV-T1-3-2005 is a core under coastal water (PI D)", A.colville_under_water(f))
    check("COLV-T1-1-2005 is not", not A.colville_under_water(dict(f, key="COLVT112005", label="COLV-T1-1-2005")))
    plan = _plan()
    site = plan.feature("ATQ12019", "ATQ1-2019")
    site.update({"lat_s": "70.0368", "lon_s": "-157.08142", "coord_from": "tbl_Site_2024.csv row 2160"})
    f = plan.feature("ATQ1", "ATQ1")
    f["samples"] = {"ID:x": {"rows": [{"extra": {"SiteIDYear": "ATQ1-2019"}}]}}
    n = A.locate_unlocated_in_family(SimpleNamespace(dir=Path(tempfile.mkdtemp()) / "pkg", dirname="pkg"), ("fam", [], 0), [f], plan)
    check("ATQ1 (no site row) located through its rows' SiteIDYear 'ATQ1-2019'", n == 1 and f["lat_s"] == "70.0368" and "ATQ12019" in f["family_site_note"], f)


def test_adc_frozen_state_column():
    src = Path(A.__file__).read_text(encoding="utf-8")
    check("ADC samples carry frozen_state / frozen_state_as_given (PI A, corrected); physical_status untouched",
          '"frozen_state": fz' in src and '"frozen_state_as_given"' in src and '"physical_status": "unknown"' in src)


if __name__ == "__main__":
    for n_, fn in sorted((k, v) for k, v in globals().items() if k.startswith("test_") and callable(v)):
        try:
            fn()
        except AssertionError:
            pass
    print(f"{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)
