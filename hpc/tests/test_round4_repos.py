"""Tests of the audit round 4 fixes in the repository and agency loaders (2026-10-24): hpc/compilations_adapter.py (A1 Palmtag LOI carbon,
A2 Palmtag placeholder zeros, A3 PermHg class values), hpc/canada_adapter.py (A4 PIN / A5 NTGS gravel and sand on the USCS assumption, PIN clay
placeholder, A6 OF 4924 missing-value codes and negative prints) and hpc/repos_adc.py (A7 Ludwig wet-basis formula, GWC in g/g, row-spread radius;
A8 Jorgenson / Kanevskiy: coordinate restore by every site id, thaw-depth override, extended layers, lab date; A9 Walker two-layer rows and the
bulk-density basis; A10 dry density against the row's masses). Synthetic rows taken from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/test_round4_repos.py        (prints PASS / FAIL per check, exit code 1 on any failure; no pytest needed)
Also collected by pytest (test_* functions). Needs the schema and nomenclature folders of the project (gidb and the vocabulary are imported).
"""
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r4_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402
import compilations_adapter as CA  # noqa: E402
import canada_adapter as ca  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


class _B:
    """A bundle that only collects rows."""
    def __init__(self):
        self.rows = defaultdict(list)

    def add(self, table, row):
        self.rows[table].append(row)
        return True

    def qc(self, *a):
        self.rows["qc"].append(a)


def _ctx():
    return SimpleNamespace(counts=Counter(), flags=Counter(), kept_verbatim=Counter())


def _palm_row(name, c, n="", vol="", dbd=""):
    tex = "Texture  1 = Sand;    1.5 = Sandy clay;     2 = Clay;    2.5 = Silty clay;       3 = Silt;    3.5 = Medum loam    4 = Bedrock;      5 = Org,peat"
    d = {"Sample name with depth": name, "Upper sample depth": "70", "Lower sample depth": "80", "Land cover": "Tundra", tex: "3",
         "Sample volume (cm3)": vol, "C ea (%) and LOI": c, "N %": n, "C/N weight ratio": "", "Wet bulk density (g/cm3)": "", "Dry bulk density  (g/cm3)": dbd}
    return d


def _palm_meas(d, cands):
    got = []
    orig = CA.add_measurement
    CA.add_measurement = lambda b, src, **kw: got.append(kw)
    try:
        b = _B()
        CA.palm_sample(b, _ctx(), "src:bolin:palmtag-2022-pedon-1", 1, d, "sf:x", "test", None, {CA.name_key(d["Sample name with depth"]): cands})
    finally:
        CA.add_measurement = orig
    return got, b


# ---------------------------------------------------------------- A1 / A2 Palmtag carbon
def test_palmtag_carbon():
    # repository_444: SP-T3-09 70 - 80, 'C ea (%) and LOI' 2.58, additional-data C (EA) empty, C_loi 0.03 (a fraction rounded to 0.01)
    got, _ = _palm_meas(_palm_row("SP-T3-09 70 - 80", "2.58"), [(None, 0.03)])
    c = [m for m in got if m["given"] == "C ea (%) and LOI"]
    check("A1 LOI-derived carbon (EA empty) -> organic_carbon_from_loi, derived", c and c[0]["var"] == "organic_carbon_from_loi" and c[0]["derived"] == 1, c)
    got, _ = _palm_meas(_palm_row("HE T1-1 36-45", "12.4"), [(12.4, None)])
    c = [m for m in got if m["given"] == "C ea (%) and LOI"]
    check("A1 EA carbon stays total_organic_carbon", c and c[0]["var"] == "total_organic_carbon" and c[0]["derived"] == 0, c)
    check("A2 placeholder: 0 with no EA value", CA.palm_c_placeholder("0", [(None, 0.0)]))
    check("A2 placeholder: 0 without an additional-data row (bedrock layer)", CA.palm_c_placeholder("0", []))
    check("A2 not a placeholder: 0 with 'C (EA)' = 0 (SP-T2-07)", not CA.palm_c_placeholder("0", [(0.0, 0.0)]))
    check("A2 not a placeholder: a value above 0", not CA.palm_c_placeholder("2.5", []))
    # repository_323: KY-T1-06 45-50, 'not collected', C_loi 0, volume NoData
    got, b = _palm_meas(_palm_row("KY-T1-06 45-50", "0"), [(None, 0.0)])
    check("A2 the 0 of an unsampled layer is not loaded", not [m for m in got if m["given"] == "C ea (%) and LOI"], got)
    occ = [r for r in b.rows["occurrence"]]
    check("A2 ... and stays in extra_as_given", occ and '"C ea (%) and LOI": "0"' in (occ[0]["extra_as_given"] or ""), occ and occ[0]["extra_as_given"])
    check("A2 ... the sample row is still built", len(b.rows["sample"]) == 1)


# ---------------------------------------------------------------- A3 PermHg class values
def test_permhg_class_values():
    rows = []
    ser = {"a": ("2.7", "2.7", "1.8", "1.3", "1.1"), "b": ("1.5", "1.5", "1", "0.7", "0.6")}
    for k in range(14):
        s = ser["a" if k % 3 else "b"]
        for (d0, d1), v in zip(((0, 10), (10, 20), (20, 30), (30, 40), (40, 50)), s):
            rows.append({"Paper_code": "Gu_2020", "Site_ID": f"Q{k:03d}", "Location_ID": "QTP", "Latitude": f"37.{k}", "Longitude": "98.9", "D_min": str(d0),
                         "D_max": str(d1), "STHg": f"{20 + k + d0 / 10:.2f}", "SOC": v, "LOI": "NA", "Bulk_den": "0", "VWC": "NA"})
    for k in range(12):
        for d0 in (0, 10):
            rows.append({"Paper_code": "Other_2019", "Site_ID": f"S{k}", "Location_ID": "X", "Latitude": f"68.{k}", "Longitude": "18.8", "D_min": str(d0),
                         "D_max": str(d0 + 10), "STHg": "30", "SOC": f"{5 + k * 0.7 + d0:.1f}", "LOI": "NA", "Bulk_den": "0", "VWC": "NA"})
    cc = CA.permhg_class_columns(rows)
    check("A3 Gu_2020 SOC: two series over 14 sites -> class values", cc.get(("Gu_2020", "SOC")) == (14, 2), cc)
    check("A3 STHg of the same paper varies: not class values", ("Gu_2020", "STHg") not in cc, cc)
    check("A3 Bulk_den 0 (blank) is not a class", not any(c == "Bulk_den" for _, c in cc), cc)
    check("A3 a paper whose sites differ is not flagged", ("Other_2019", "SOC") not in cc, cc)


# ---------------------------------------------------------------- A4 / A5 PIN and NTGS grain classes, PIN clay placeholder
def test_grain_uscs_assumed():
    g = ca.grain_classes(5, 13, 72, None, scheme="unknown", fines_assumed=True)
    check("A4 PIN 'unknown' sieve: gravel -> gravel_fraction_uscs (assumed)", g["gravel_fraction"][0] == "gravel_fraction_uscs" and "assumed" in g["gravel_fraction"][1], g)
    check("A4 PIN 'unknown' sieve: sand -> sand_fraction_uscs", g["sand_fraction"][0] == "sand_fraction_uscs", g)
    g = ca.grain_classes(7, 58, 36, None, scheme="unknown", fines_assumed=True)          # repository_446 NTGS AH90.3N G5
    check("A5 NTGS: gravel / sand / fines all USCS", (g["gravel_fraction"][0], g["sand_fraction"][0], g["silt_fraction"][0]) ==
          ("gravel_fraction_uscs", "sand_fraction_uscs", "fines_fraction_uscs"), g)
    g = ca.grain_classes(24, 36, None, None, scheme="mm2")
    check("2 mm rows keep gravel_fraction / sand_fraction", (g["gravel_fraction"][0], g["sand_fraction"][0]) == ("gravel_fraction", "sand_fraction"), g)
    g = ca.grain_classes(24, 36, None, None, scheme="unknown")
    check("'unknown' without the fines assumption keeps the generic codes", (g["gravel_fraction"][0], g["sand_fraction"][0]) == ("gravel_fraction", "sand_fraction"), g)
    check("A4 PIN clay 0 beside silt 72 is a placeholder (repository_302)", ca.pin_clay_placeholder(72.0, 0.0))
    check("A4 PIN clay 0 without silt is not", not ca.pin_clay_placeholder(None, 0.0))
    check("A4 PIN clay 12 is a value", not ca.pin_clay_placeholder(60.0, 12.0))
    g = ca.grain_classes(5, 23, 72, None, scheme="unknown", fines_assumed=True)
    check("A4 with the clay placeholder dropped, silt with gravel+sand+silt = 100 becomes fines", g["silt_fraction"][0] == "fines_fraction_uscs", g)


# ---------------------------------------------------------------- A6 OF 4924 missing-value codes and negative prints
def test_of_missing_codes():
    check("A6 GRAVEL -99 is not loadable (HC049)", not ca.loadable("-99", "gravel_fraction"))
    check("A6 LIQ_LIMIT -10 is not loadable", not ca.loadable("-10", "liquid_limit"))
    check("A6 DENS_DRY -1599984 is not loadable", not ca.loadable("-1599984", "dry_bulk_density"))
    check("A6 -9999 is not loadable", not ca.loadable("-9999", "water_content_gravimetric_dry"))
    check("A6 a plain value stays loadable", ca.loadable("35", "gravel_fraction"))
    check("A6 a negative temperature stays loadable", ca.loadable("-1.5", "sample_temperature"))
    check("A6 a plasticity code stays loadable", ca.loadable("NS", "plastic_limit"))


# ---------------------------------------------------------------- A7 Ludwig 2018 YKD
def _col(j, name, definition="", unit_eml=None, n_numeric=10, vmax=None):
    return {"index": j, "name": name, "definition": definition, "unit_eml": unit_eml, "unit_hdr": None, "unit_sub": None, "n_numeric": n_numeric,
            "n_nonempty": n_numeric, "vmax": vmax, "vmin": 0.0, "pct_format_cells": 0, "examples": []}


def test_ludwig():
    check("A7 '(wet - dry weight)/wet weight * 100' -> wet", A.formula_basis("Percent moisture in the soil: (wet - dry weight)/wet weight * 100") == "wet")
    check("A7 '(wet-dry weight)/dry weight' -> dry", A.formula_basis("Gravimetric water content in the sediment: (wet-dry weight)/dry weight") == "dry")
    check("A7 no formula -> None", A.formula_basis("Gravimetric water content, % of dry weight") is None)
    cols = [_col(0, "Soil_moisture", "Percent moisture in the soil: (wet - dry weight)/wet weight * 100", "percent", vmax=90.8),
            _col(1, "GWC", "Gravimetric water content in the sediment: (wet-dry weight)/dry weight", "gramsPerGram", vmax=9.89),
            _col(2, "VIC", "Volumetric ice content: GWC * bulk density * 0.9167 g/cm3", "cubicCentimetersPerCubicCentimeter")]
    specs = {0: {"role": "variable", "variable": "water_content_gravimetric", "pending": "basis", "basis": "dry", "evidence": ["rule"]},
             1: {"role": "extra", "variable": None, "evidence": ["'GWC' unit 'gramsPerGram' is not a percent"]},
             2: {"role": "extra", "variable": None, "evidence": []}}
    A.formula_gravimetric(cols, specs)
    check("A7 Soil_moisture: the formula's wet denominator wins over the keyword 'dry weight'", specs[0]["basis"] == "wet", specs[0])
    check("A7 GWC (g/g) loaded as a gravimetric water content, dry basis, unit g/g",
          specs[1]["role"] == "variable" and specs[1]["basis"] == "dry" and specs[1]["unit"] == "g/g" and specs[1]["pending"] == "basis", specs[1])
    check("A7 VIC (not a water-content formula) untouched", specs[2]["role"] == "extra", specs[2])
    # site 1: first row 61.273606 -163.229998; another row 61.274249 -163.230039 (~72 m)
    f = {"row_coords": {("61.274249", "-163.230039"), ("61.273778", "-163.230714")}}
    unc, acc, basis = A.widen_to_rows(f, 61.273606, -163.229998, 10.0, "precise_method_unstated", "inferred_from_decimal_precision")
    check("A7 radius widened to cover the rows' own points (~72 m + 10 m)", 75 < unc < 90 and basis == "inferred_from_conflicting_sources", (unc, basis))
    f = {"row_coords": {("61.9", "-163.2")}}
    unc, acc, basis = A.widen_to_rows(f, 61.273606, -163.229998, 10.0, "x", "inferred_from_decimal_precision")
    check("A7 rows 70 km away: not widened (other places, qc stays)", unc == 10.0, unc)


# ---------------------------------------------------------------- A8 Alaska permafrost soils
def test_alaska_soils():
    # (a) repository_308 / 465: NOAT-SLOP-E1-2010, 2024 truncated 67.92 -161.41, full precision in the other release under SiteIDFld 'Slop-E1'
    tmp = Path(tempfile.mkdtemp(prefix="r4_rel_"))
    for d in ("doi_10.18739_A27P8TG0G", "doi_10.18739_A2PR7MW2P"):
        (tmp / d).mkdir()
    f = {"key": A.norm_id("NOAT-SLOP-E1-2010"), "lat_s": "67.92", "lon_s": "-161.41", "intervals": {}, "samples": {},
         "attr_rows": [{"extra": {"SiteIDYear": "NOAT-SLOP-E1-2010", "SiteIDFld": "Slop-E1"}}]}
    check("A8a feature_site_ids gives the field id", A.norm_id("Slop-E1") in A.feature_site_ids(f), A.feature_site_ids(f))
    orig = A.release_coords
    A.release_coords = lambda base, d, o, l: ({A.norm_id("Slop-E1"): [("67.92554", "-161.41993", "2023 xls Site row 1924")]} if d.endswith("A2PR7MW2P") else {})
    try:
        pkg = SimpleNamespace(dir=tmp / "doi_10.18739_A27P8TG0G", dirname="doi_10.18739_A27P8TG0G")
        n = A.refine_coordinates(pkg, ("alaska_permafrost_soils_jorgenson", ["A21V5BG5T", "A27P8TG0G", "A2PR7MW2P", "A2CP5C"]), [f], {}, {})
    finally:
        A.release_coords = orig
    check("A8a full precision restored through the field site id", n == 1 and f["lat_s"] == "67.92554" and f["lon_s"] == "-161.41993", (n, f["lat_s"], f["lon_s"]))
    # the production case: feature 'SLOP-E1' (SiteIDFld of tbl_Site_2024, located through the alias), no site row of its own; the site row
    # (an attribute-only feature 'NOAT-SLOP-E1-2010') names both ids; the key SLOPE1 gives disagreeing points in A2CP5C (rows 31-33)
    site = {"key": A.norm_id("NOAT-SLOP-E1-2010"), "attr_rows": [{"extra": {"SiteIDYear": "NOAT-SLOP-E1-2010", "SiteID": "NOAT-SLOP-E1", "SiteIDFld": "Slop-E1"}}]}
    g = A.site_row_id_groups([site])
    check("A8a site-row id groups: 'Slop-E1' -> SiteID first, then SiteIDYear", g.get(A.norm_id("Slop-E1")) == [A.norm_id("NOAT-SLOP-E1"), A.norm_id("NOAT-SLOP-E1-2010")], g)
    f2 = {"key": A.norm_id("Slop-E1"), "lat_s": "67.92", "lon_s": "-161.41", "intervals": {}, "samples": {}, "attr_rows": []}
    rc = {A.norm_id("Slop-E1"): [("67.92554", "-161.41993", "A2CP5C row 31"), ("67.92586", "-161.41903", "A2CP5C row 33")],
          A.norm_id("NOAT-SLOP-E1"): [("67.92554", "-161.41993", "2023 xls row 1924")]}
    A.release_coords = lambda base, d, o, l: rc if d.endswith("A2PR7MW2P") else {}
    try:
        n = A.refine_coordinates(pkg, ("alaska_permafrost_soils_jorgenson", ["A27P8TG0G", "A2PR7MW2P"]), [f2], {}, {}, g)
    finally:
        A.release_coords = orig
    check("A8a key with disagreeing points -> the site row's SiteID restores it (repository_308)", n == 1 and f2["lat_s"] == "67.92554", (n, f2["lat_s"]))
    # (b) repository_423: Boot-T1-186 65-68 cm F, 70 % visible ice, Bhl+Vul, site thaw depth 72 cm
    thaw = (72.0, "SoilThawDep_cm=72")
    rows = [{"extra": {"FrostStatus": "F", "IceStructPrim": "Bhl", "IceVisPct": "70"}}]
    check("A8b F layer with visible ice above the thaw depth: not overridden", A.frost_contradiction(rows, 68, "cm", thaw, [40.0, 50.0, 59.0, 65.0, 68.0]) is None)
    rows = [{"extra": {"FrostStatus": "F", "IceStructPrim": "nd", "IceVisPct": ""}}]
    check("A8b F layer, no ice, a deeper F layer starts above the thaw depth: not overridden", A.frost_contradiction(rows, 50, "cm", thaw, [38.0, 50.0]) is None)
    check("A8b F layer, no ice, nothing frozen until the thaw depth: overridden", bool(A.frost_contradiction(rows, 50, "cm", thaw, [38.0, 72.0])))
    check("A8b round-3 call without frozen tops still works", bool(A.frost_contradiction(rows, 50, "cm", thaw)))
    check("A8b ice evidence read from IceStructAgg1 'BV'", A.layer_ice_evidence([{"extra": {"IceStructAgg1": "BV"}}]) == "IceStructAgg1=BV")
    check("A8b 'U' ice structure is no ice", A.layer_ice_evidence([{"extra": {"IceStructPrim": "U", "IceVisPct": "0"}}]) is None)
    # (c) repository_382: MULD5-2-2005-100 DataTypeLayer 'ext', IceVisPct 0
    g = A.gapfill_of("visible_ice_content", [("DataTypeLayer", "ext")])
    check("A8c extended layer -> 'ext' gap, also for the field-observed visible ice", g and g[0][0] == "ext", g)
    for v in ("extend", "Extend", "es", "el", "e", "est"):
        check(f"A8c DataTypeLayer {v!r} is an extended layer", bool(A.gapfill_of("total_organic_carbon", [("DataTypeLayer", v)])))
    for v in ("meas", "SplitDup", "split/dup", "need"):
        check(f"A8c DataTypeLayer {v!r} is not", not A.gapfill_of("total_organic_carbon", [("DataTypeLayer", v)]))
    # (d) repository_394: Tbl_WaterIce_O18 'Date_lab' = 'Date results reported by lab'
    cols = [_col(0, "Date_lab", "Date results reported by lab"), _col(1, "Date collected", "Sample collection date"), _col(2, "DateTime", "")]
    specs = {0: {"role": "date", "evidence": []}, 1: {"role": "date", "evidence": []}, 2: {"role": "date", "evidence": []}}
    A.lab_dates(cols, specs)
    check("A8d Date_lab is not a collection date", specs[0]["role"] == "extra", specs[0])
    check("A8d 'Date collected' and 'DateTime' stay dates", specs[1]["role"] == "date" and specs[2]["role"] == "date")


# ---------------------------------------------------------------- A9 Walker 2021 two-layer rows, bulk-density basis
def _walker_table():
    names = ["Plot ID", "Mineral layer thickness", "Organic layer thickness", "Water depth at collection site", "Mineral layer Gravimetric soil moisture",
             "Mineral layer Volumetric soil moisture", "Mineral Layer Bulk Density", "Organic layer Gravimetric soil moisture",
             "Organic layer Volumetric soil moisture", "Organic Layer Bulk Density", "% Sand (mineral layer)"]
    units = [None, "centimeter", "centimeter", "centimeter", "percent", "percent", "gramsPerCubicCentimeter", "percent", "percent", "gramsPerCubicCentimeter", "percent"]
    rows = [["21A-01", "7", "19", "54", "169.95", "81.27", "0.48", "172.91", "73.49", "0.43", "54.18"],
            ["21A-02", "6", "16", "45", "96.76", "63.42", "0.66", "104.29", "64.01", "0.61", "36.16"],
            ["21A-05", "8", "24", "51", "120.5", "72.1", "0.6", "310.2", "55.9", "0.18", "40.0"]]
    cols = [_col(j, n, unit_eml=u, vmax=max(float(r[j]) for r in rows) if j else None) for j, (n, u) in enumerate(zip(names, units))]
    specs = {j: {"role": "extra", "variable": None, "evidence": []} for j in range(len(names))}
    specs[0] = {"role": "feature", "evidence": []}
    for j in (4, 7):
        specs[j] = {"role": "variable", "variable": "water_content_gravimetric", "pending": "basis", "basis": None, "evidence": [], "unit": "%"}
    for j in (6, 9):
        specs[j] = {"role": "variable", "variable": "bulk_density_unspecified", "evidence": [], "unit": "g/cm3"}
    specs[10] = {"role": "extra", "variable": None, "evidence": ["name '% Sand' looks like sand_fraction but its unit 'mineral layer' does not fit"]}
    return SimpleNamespace(cols=cols, specs=specs, data_rows=list(enumerate(rows)), notes=[])


def test_walker_layers():
    t = _walker_table()
    A.split_layers(t)
    check("A9 two-layer table recognised", getattr(t, "layer_split", None) and set(t.layer_split) == {"organic", "mineral"}, getattr(t, "layer_split", None))
    check("A9 '% Sand (mineral layer)' becomes the sand fraction of the mineral layer", t.specs[10]["role"] == "variable" and t.specs[10]["variable"] == "sand_fraction", t.specs[10])
    rows = A.layer_rows(t)
    check("A9 three rows -> six layer rows", len(rows) == 6, len(rows))
    lays = [t.layer_of[id(r)] for _, r in rows]
    o, m = lays[4], lays[5]                                                   # 21A-05: organic 24 cm over mineral 8 cm (repository_402)
    check("A9 organic layer 0-24 cm, mineral 24-32 cm", (o["name"], o["top"], o["bottom"], m["name"], m["top"], m["bottom"]) == ("organic", 0.0, 24.0, "mineral", 24.0, 32.0),
          (o, m))
    check("A9 depth below the pond bottom, order stated as an assumption", "pond bottom" in o["deriv"] and "not stated" in o["deriv"], o["deriv"])
    r_org = rows[4][1]
    check("A9 the organic layer row holds no mineral value", r_org[4] == "" and r_org[6] == "" and r_org[10] == "" and r_org[7] == "310.2", r_org)
    A.bd_basis_from_moisture(t)
    check("A9 'Bulk Density' x gravimetric = volumetric -> dry_bulk_density (both layers)",
          t.specs[6]["variable"] == "dry_bulk_density" and t.specs[9]["variable"] == "dry_bulk_density", (t.specs[6], t.specs[9]))
    t2 = _walker_table()
    for _, r in t2.data_rows:
        r[5] = str(round(float(r[5]) * 1.6, 2))                              # volumetric no longer equals w x BD
    A.bd_basis_from_moisture(t2)
    check("A9 no proof -> bulk_density_unspecified stays", t2.specs[6]["variable"] == "bulk_density_unspecified", t2.specs[6])


# ---------------------------------------------------------------- A10 MTJ grab samples
def test_density_vs_masses():
    names = ["SampleID-Phys", "Vol-ml", "DryWt&Cnt-g", "DryWt-g", "IceVol-ml", "DensDry-gcm3"]
    t = SimpleNamespace(cols=[_col(j, n) for j, n in enumerate(names)])
    r = ["GT2-E2-300", "248.82", "190.1", "167.4", "120", "1.444106"]
    note = A.density_vs_masses(t, r, 5, r[5])
    check("A10 GT2-E2-300 DensDry 1.444 vs 167.4 / 248.82 = 0.673 -> questionable note", note and "0.673" in note and "DryWt-g" in note, note)
    r = ["GT2-E2-100", "248.82", "190.1", "167.4", "120", "0.68"]
    check("A10 a density that matches its masses -> no note", A.density_vs_masses(t, r, 5, r[5]) is None)
    t = SimpleNamespace(cols=[_col(j, n) for j, n in enumerate(["ID", "BD"])])
    check("A10 no mass / volume columns -> no check", A.density_vs_masses(t, ["x", "1.2"], 1, "1.2") is None)
    # 2024 release: 'DensDryCrsFrg_gcm3' is the density without coarse fragments, and its values are truncated (0.02 for 11.00 / 393.75 = 0.028)
    t = SimpleNamespace(cols=[_col(j, n) for j, n in enumerate(["Vol_cm3", "WtDry_g", "DensDryCrsFrg_gcm3", "DensDry_gcm3"])])
    check("A10 coarse-fragment-free density is not compared", A.density_vs_masses(t, ["303.04", "230.00", "1.08", ""], 2, "1.08") is None)
    check("A10 within one unit of the last decimal (truncated print) -> no note", A.density_vs_masses(t, ["393.75", "11.00", "", "0.02"], 3, "0.02") is None)


def main():
    for f in (test_palmtag_carbon, test_permhg_class_values, test_grain_uscs_assumed, test_of_missing_codes, test_ludwig, test_alaska_soils,
              test_walker_layers, test_density_vs_masses):
        try:
            f()
        except AssertionError:
            pass
        except Exception as e:                                       # a crash is a failure too
            import traceback
            traceback.print_exc()
            check(f"{f.__name__} ran", False, f"{type(e).__name__}: {e}")
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + str(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
