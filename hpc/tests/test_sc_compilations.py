"""Tests of the source-complete review fixes (source-complete review, 2026-10-27) in hpc/compilations_adapter.py: Palmtag et al. 2022 pedons (repository_007:
PF frozen state, water loss / volumetric water / d13C / d15N, additional-data LOI550 / LOI950 / 14C, gap-filled DBD and C, Ny-Alesund C on the
wrong row, Tulemalu shared point, bedrock / ice material, O-horizon suffixes, standing water, duplicates, decision I) and PermHg V1.0 (repository_009:
lake sediments and Golovatskaya out, borrowed SOC, VWC in percent, LOI 0 blank, decision I both ways, Horizon frozen state, Smith_2005 dropped '.0').
Synthetic rows taken from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/test_sc_compilations.py        (prints PASS / FAIL per check, exit code 1 on any failure; no pytest needed)
  python -B hpc/tests/run_all.py hpc/tests/test_sc_compilations.py
Also collected by pytest (test_* functions). Needs the schema and nomenclature folders of the project (gidb and the vocabulary are imported).
"""
import csv
import io
import os
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="sc_comp_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import compilations_adapter as CA  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


def done(n0):
    """Raise when a check of the calling test failed (run_all.py counts exceptions)."""
    assert len(FAILS) == n0, FAILS[n0:]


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
    return SimpleNamespace(counts=Counter(), flags=Counter(), kept_verbatim=Counter(), extra={})


TEX = "Texture  1 = Sand;    1.5 = Sandy clay;     2 = Clay;    2.5 = Silty clay;       3 = Silt;    3.5 = Medum loam    4 = Bedrock;      5 = Org,peat"


def _row(name, top, bot, tex="3", **cells):
    d = {"Sample name with depth": name, "Upper sample depth": str(top), "Lower sample depth": str(bot), "Land cover": "Tundra", TEX: tex,
         "Sample volume (cm3)": "", "C ea (%) and LOI": "", "N %": "", "C/N weight ratio": "", "Wet bulk density (g/cm3)": "",
         "Dry bulk density  (g/cm3)": "", "Water loss after drying": "", "Water volumetric content": "", CA.PALM_PF_COL: "",
         "Isotope data δ13C/12C": "", "Isotope data δ15N/14N": ""}
    for k, v in cells.items():
        d[{"vol": "Sample volume (cm3)", "c": "C ea (%) and LOI", "n": "N %", "wbd": "Wet bulk density (g/cm3)", "dbd": "Dry bulk density  (g/cm3)",
           "wl": "Water loss after drying", "vwc": "Water volumetric content", "pf": CA.PALM_PF_COL, "d13": "Isotope data δ13C/12C",
           "d15": "Isotope data δ15N/14N"}[k]] = v
    return d


def _arow(match, top="", bot="", **cells):
    """An additional-data row (42 columns) with the cells by PALM_ADD_COLS name."""
    r = [""] * 42
    r[1], r[2], r[3], r[12], r[13] = match.split()[0], match, match, str(top), str(bot)
    for k, v in cells.items():
        r[CA.PALM_ADD_COLS[k][0]] = v
    return r


def _sample(d, arow=None, gap=None, cands=None):
    b, C = _B(), _ctx()
    cmap = {CA.name_key(d["Sample name with depth"]): cands or []}
    CA.palm_sample(b, C, "src:bolin:palmtag-2022-pedon-1", 7, d, "sf:x", "test", None, cmap, arow=arow, gap=gap)
    return b, C


def _m(b, var, loc=None):
    return [m for m in b.rows["measurement"] if m["variable_code"] == var and (loc is None or loc in m["source_locator"])]


# ---------------------------------------------------------------- Palmtag: material
def test_palm_material():
    n0 = len(FAILS)
    check("bedrock texture 4 -> MAT_ROCK", CA.palm_material("4", "", "AB-T3-01 30 - 100")[0] == "MAT_ROCK")
    check("'ICE' label -> MAT_ICE (even with C 2.99)", CA.palm_material("", "", "HE C1-1 90-100 ICE", 2.99)[0] == "MAT_ICE")
    check("'Pure ice' label -> MAT_ICE", CA.palm_material("", "", "HE T3-3 28-30 Pure ice")[0] == "MAT_ICE")
    check("'pure ice' label -> MAT_ICE", CA.palm_material("", "", "HE T3-8 70-100 pure ice")[0] == "MAT_ICE")
    check("PI I: texture 5 Org,peat with OC 8.27 % -> MAT_SED", CA.palm_material("5", "", "HE C2-2 0-10 Oijj1", 8.27)[0] == "MAT_SED")
    check("PI I: texture 3 with OC 20 % -> MAT_ORG", CA.palm_material("3", "", "X 0-10", 20.0)[0] == "MAT_ORG")
    check("texture 5 without OC stays MAT_ORG", CA.palm_material("5", "", "X 0-10")[0] == "MAT_ORG")
    for nm in ("HE T2-4 28-40 Oejj2", "HE C3-2 35-50 Oif", "HE T2-2 23-29 Owi1", "HE T1-7 10-16 Oajj", "HE T3-4 70-80 Oef jj", "NA T 1-3 0-1 OL2"):
        check(f"O-horizon regex: '{nm}' (texture blank, no C) -> MAT_ORG", CA.palm_material("", "", nm)[0] == "MAT_ORG", CA.palm_material("", "", nm))
    check("B horizon with O inclusions 'BgOijj' is not an O horizon", CA.palm_material("", "", "HE T2-3 13-19 BgOijj")[0] == "MAT_SED")
    check("Oejj2 with OC 9.19 % -> MAT_SED (PI I)", CA.palm_material("", "", "HE T2-4 28-40 Oejj2", 9.19)[0] == "MAT_SED")
    done(n0)


# ---------------------------------------------------------------- Palmtag: gap-filled DBD and C
def test_palm_gapfill():
    n0 = len(FAILS)
    rows = [(1, _row("AB-T2-04 10 - 16", 10, 16, vol="100", wbd="0.5", dbd="0.12", c="40")),
            (2, _row("AB-T2-04 16 - 20", 16, 20, dbd="0.13")),                              # mean of 0.12 / 0.14
            (3, _row("AB-T2-04 20 - 26", 20, 26, vol="100", wbd="0.6", dbd="0.14", c="35")),
            (4, _row("AB-T2-04 26 - 30", 26, 30, dbd="0.14")),                              # copy of the layer above
            (5, _row("AB-T2-04 30 - 40", 30, 40, vol="100", wbd="0.6", dbd="0.20", c="20")),
            (6, _row("AB-BF-02 0.1 - 300", 0.1, 300, tex="4", vol="10", wbd="2.65", dbd="2.65", c="0")),
            (7, _row("AK T1-10 no sample, stones", 40, 50, dbd="", c="20")),                # C copied from the layer above (30-40)
            (8, _row("AB-T2-04 50 - 60", 50, 60, vol="100", wbd="1", dbd="0.9", c="2"))]
    g = CA.palm_gapfill(rows)
    check("16-20 DBD 0.13 = mean of neighbours -> gap-filled", "mean of the adjacent" in g.get(2, {}).get("Dry bulk density  (g/cm3)", ""), g.get(2))
    check("26-30 DBD 0.14 = copy -> gap-filled", "copy" in g.get(4, {}).get("Dry bulk density  (g/cm3)", ""), g.get(4))
    check("DBD 2.65 = assumed grain density (and WBD 2.65)", "grain" in g.get(6, {}).get("Dry bulk density  (g/cm3)", "") and
          "Wet bulk density (g/cm3)" in g.get(6, {}), g.get(6))
    check("C copied onto an unsampled layer", "copied" in g.get(7, {}).get("C ea (%) and LOI", ""), g.get(7))
    check("measured rows untouched", not any(i in g for i in (1, 3, 5, 8)), g)
    # in palm_sample: derived + questionable
    b, _ = _sample(rows[1][1], gap=g[2])
    m = _m(b, "dry_bulk_density")
    check("gap-filled DBD loaded is_derived + questionable", bool(m and m[0]["is_derived"] == 1 and m[0]["qc_flag"] == "questionable" and
                                                                  m[0]["derivation"]), m)
    done(n0)


# ---------------------------------------------------------------- Palmtag: duplicates, additional-data pairing, standing water
def test_palm_duplicates_and_pairing():
    n0 = len(FAILS)
    a = _row("LF-T1-03 0 - 3", 0, 3, tex="5", vol="198", pf="0")
    k1 = _row("KU-EXP1-4 0 - 4", 0, 4, vol="69.27", n="0.27", c="3.29", wbd="3.76", dbd="2.25", pf="1")
    k2 = _row("KU-EXP1-4 0 - 4", 0, 4, vol="69.27", n="0.27", wbd="3.76", dbd="2.25", pf="1")         # second copy: a subset of the first
    other = _row("KU-EXP1-4 0 - 4", 0, 4, vol="69.27", n="0.31", pf="1")                            # a different value: not a copy
    dup = CA.palm_duplicates([(1, a), (2, dict(a)), (3, k1), (4, k2), (5, other)])
    check("LF-T1-03 0 - 3 exact copy -> duplicate of the first", dup.get(2) == 1, dup)
    check("KU-EXP1-4 0 - 4 subset copy -> duplicate of the first", dup.get(4) == 3, dup)
    check("a row with a different value is not a duplicate", 5 not in dup and 1 not in dup and 3 not in dup, dup)
    add = [["1"], ["2"], ["3"],
           _arow("HE T1-1 0-10 Oi1", 0, 10, loi550="43.83"),
           _arow("KU-T1-06 0 - 10", 0, 10, loi550="12"), _arow("KU-T1-06 0 - 10", 0, 10, loi550="13"),
           _arow("SP-T1-05 0 - 4", 0, 4, loi550="50"), _arow("SP-T1-05 0 - 4", 4, 8, loi550="60")]
    s = [(1, _row("HE T1-1 0-10 Oi1", 0, 10)), (2, _row("KU-T1-06 0 - 10", 0, 10)), (3, _row("KU-T1-06 0 - 10", 0, 10)),
         (4, _row("SP-T1-05 0 - 4", 0, 4)), (5, _row("SP-T1-05 0 - 4", 4, 8))]
    asg = CA.palm_add_assign(s, add)
    check("one sample row + one additional-data row -> paired", CA.acell(asg.get(1), "loi550") == "43.83", asg.get(1))
    check("two rows of the same name and depths -> not paired (ambiguous)", 2 not in asg and 3 not in asg, asg)
    check("same name, depths single the rows out -> paired by depth", CA.acell(asg.get(4), "loi550") == "50" and CA.acell(asg.get(5), "loi550") == "60")
    check("'C14' / '#REF!' cells are missing values", CA.acell(_arow("X 1-2", loi550="C14", loi950="#REF!"), "loi550") == "" and
          CA.acell(_arow("X 1-2", loi950="#REF!"), "loi950") == "")
    check("standing water: Major Unit W is read", CA.acell(_arow("LF-T1-05 -5 - 0", -5, 0, major_unit="W"), "major_unit") == "W")
    done(n0)


# ---------------------------------------------------------------- Palmtag: 14C cells
def test_palm_14c():
    n0 = len(FAILS)
    P = CA.palm_14c
    check("'9970±60 BP' -> age 9970 +- 60", P("9970±60 BP") == [(None, "age", 9970.0, 60.0, "none", "9970±60 BP")], P("9970±60 BP"))
    check("'1730 ± 35' (units row yr BP) -> age", P("1730 ± 35")[0][1:4] == ("age", 1730.0, 35.0))
    check("'>49000' -> censored gt", P(">49000")[0][1:5] == ("age", 49000.0, None, "gt"))
    check("'150.84 ± 0.36 pMC' -> pmc", P("150.84 ± 0.36 pMC")[0][1:4] == ("pmc", 150.84, 0.36))
    check("'158.58' (Lena Delta) -> pmc (hundredths between 100 and 200)", P("158.58")[0][1] == "pmc")
    check("'820' (Spasskaya Pad) -> age", P("820")[0][1:3] == ("age", 820.0))
    check("'Modern' -> modern, censoring lt", P("Modern")[0][1] == "modern" and P("Modern")[0][4] == "lt")
    two = P("A: 9119 ± 79; B:14955 ± 298\n")
    check("two dates in one cell -> two dates A and B", [(x[0], x[2], x[3]) for x in two] == [("A", 9119.0, 79.0), ("B", 14955.0, 298.0)], two)
    check("unreadable text -> nothing", P("see notes") == [])
    done(n0)


# ---------------------------------------------------------------- Palmtag: frozen state (decision A) on the sample
def test_palm_state():
    n0 = len(FAILS)
    S = CA.palm_state
    check("PF 1 -> frozen", S(_row("X 1-2", 1, 2, pf="1"), None)[:2] == ("frozen", "1"))
    check("PF 0 -> unfrozen", S(_row("X 1-2", 1, 2, pf="0"), None)[0] == "unfrozen")
    check("PF '0(g)' -> unfrozen with a note", S(_row("X 1-2", 1, 2, pf="0(g)"), None)[0] == "unfrozen" and "(g)" in S(_row("X", 1, 2, pf="0(g)"), None)[4])
    st = S(_row("X 1-2", 1, 2, pf="0"), _arow("X 1-2", major_unit="frozen AL"))
    check("PF 0 but Major Unit 'frozen AL' -> frozen (seasonal frost), doubtful", st[0] == "frozen" and st[5], st)
    st = S(_row("X 1-2", 1, 2, pf="1"), _arow("X 1-2", major_unit="AL"))
    check("PF 1 against Major Unit 'AL' -> frozen, doubtful", st[0] == "frozen" and st[5], st)
    st = S(_row("X 1-2", 1, 2), _arow("X 1-2", major_unit="PF"))
    check("PF blank, Major Unit PF -> frozen from the Major Unit", st[0] == "frozen" and st[2].startswith("Major Unit"), st)
    check("PF blank, Major Unit 'AL/SI' -> no state", S(_row("X 1-2", 1, 2), _arow("X 1-2", major_unit="AL/SI")) is None)
    b, C = _sample(_row("HE C1-1 90-100 ICE", 90, 100, tex="", pf="1"))
    smp = b.rows["sample"][0]
    check("sample.frozen_state 'frozen', frozen_state_as_given 'PF (0=no; 1=yes) = 1'",
          smp["frozen_state"] == "frozen" and smp["frozen_state_as_given"] == "PF (0=no; 1=yes) = 1", smp)
    check("physical_status stays the curation state 'unknown'", smp["physical_status"] == "unknown")
    check("no permafrost_state measurement is written", not _m(b, "permafrost_state"))
    occ = b.rows["occurrence"][0]["extra_as_given"]
    check("PF stays out of extra_as_given once loaded", "PF (0=no" not in occ, occ)
    b, C = _sample(_row("X 1-2", 1, 2))
    check("no PF and no Major Unit -> frozen_state NULL", b.rows["sample"][0]["frozen_state"] is None)
    done(n0)


# ---------------------------------------------------------------- Palmtag: new columns and additional-data values
def test_palm_new_columns():
    n0 = len(FAILS)
    d = _row("AM T1-3 70-80", 70, 80, vol="125.66", wbd="1.5", dbd="0.87", c="2.4", wl="42.04", vwc="0.65", d13="-26.5", d15="3.2", pf="1")
    arow = _arow("AM T1-3 70-80", 70, 80, loi550="5.1", loi950="1.2", c14="9970±60 BP", major_unit="PF", dbd="0.88")
    b, C = _sample(d, arow=arow, cands=[(2.4, None)])
    wl = _m(b, "water_content_gravimetric_wet")
    check("'Water loss after drying' -> water_content_gravimetric_wet, unit %", wl and wl[0]["value_num"] == 42.04 and wl[0]["unit_as_given"] == "%", wl)
    check("... consistent with (WBD-DBD)/WBD x 100 = 42.0: not flagged", wl and wl[0]["qc_flag"] == "unchecked", wl)
    v = _m(b, "water_content_volumetric")
    check("'Water volumetric content' 0.65 -> 65 percent (x100)", v and v[0]["value_norm"] == 65.0 and v[0]["unit_norm"] == "percent", v)
    i13, i15 = _m(b, "d13c_toc"), _m(b, "d15n_bulk")
    check("d13C -> d13c_toc permil_VPDB, a negative value is not flagged", i13 and i13[0]["unit_norm"] == "permil_VPDB" and i13[0]["qc_flag"] == "unchecked", i13)
    check("d15N -> d15n_bulk permil", i15 and i15[0]["unit_norm"] == "permil", i15)
    loi = _m(b, "loss_on_ignition")
    check("LOI550 and LOI950 -> loss_on_ignition with their method", sorted(m["value_as_given"] for m in loi) == ["1.2", "5.1"] and
          all(m["method_id"] for m in loi) and len({m["method_id"] for m in loi}) == 2, loi)
    a = _m(b, "radiocarbon_age")
    check("14C '9970±60 BP' -> radiocarbon_age 9970, uncertainty 60, yr_BP", a and a[0]["value_num"] == 9970.0 and a[0]["uncertainty"] == 60.0 and
          a[0]["value_norm"] == 9970.0 and a[0]["value_as_given"] == "9970±60 BP", a)
    # wet-mass test, isotope range, DBD conflict
    d = _row("HE C1-1 27-33 Bg2", 27, 33, vol="100", wbd="2.04", dbd="2.0", wl="55.8", d13="-87.7")
    b, C = _sample(d, arow=_arow("HE C1-1 27-33 Bg2", 27, 33, dbd="0.9"))
    check("water loss far from (WBD-DBD)/WBD -> questionable", _m(b, "water_content_gravimetric_wet")[0]["qc_flag"] == "questionable")
    check("d13C -87.7 -> questionable (outside -40..-15)", _m(b, "d13c_toc")[0]["qc_flag"] == "questionable")
    check("Herschel DBD 2.0 vs additional-data 0.9 -> questionable", _m(b, "dry_bulk_density")[0]["qc_flag"] == "questionable" and
          "additional-data" in _m(b, "dry_bulk_density")[0]["qc_note"])
    # pMC, Modern, censored
    for raw, var, chk in (("150.84 ± 0.36 pMC", "f14c", lambda m: m["value_norm"] == 1.5084 and m["unit_norm"] == "dimensionless"),
                          ("158.58", "f14c", lambda m: m["qc_flag"] == "questionable" and abs(m["value_norm"] - 1.5858) < 1e-9),
                          ("Modern", "radiocarbon_age", lambda m: m["censoring"] == "lt" and m["detection_limit"] == 0.0 and m["value_num"] is None),
                          (">49000", "radiocarbon_age", lambda m: m["censoring"] == "gt" and m["detection_limit"] == 49000.0 and m["value_num"] is None)):
        b, C = _sample(_row("CH YED-1 180-185", 180, 185), arow=_arow("CH YED-1 180-185", c14=raw))
        m = _m(b, var)
        check(f"14C '{raw}' -> {var}", m and chk(m[0]), m)
    done(n0)


# ---------------------------------------------------------------- Palmtag: Ny-Alesund C on the wrong row
def test_palm_ny_alesund():
    n0 = len(FAILS)
    # NA T 4-5 OL2: sample file C 0.76 / water loss 13.63 belong to 80-90; the additional-data row of OL2 gives C_loi 24.17, no water loss
    d = _row("NA T 4-5 OL2", 0, 1, tex="", c="0.76", wl="13.63", dbd="0.08")
    arow = _arow("NA T 4-5 OL2", c_loi="24.17", loi550="77.04")
    b, C = _sample(d, arow=arow, cands=[(None, 24.17)])
    c = _m(b, "organic_carbon_from_loi")
    check("NA T 4-5 OL2: C 24.17 from the additional-data file as organic_carbon_from_loi", c and c[0]["value_as_given"] == "24.17" and
          c[0]["is_derived"] == 1 and "additional-data" in c[0]["source_locator"] and "wrong row" in c[0]["qc_note"], c)
    check("... no total_organic_carbon 0.76", not _m(b, "total_organic_carbon"))
    check("... no water loss (the additional-data row has none)", not _m(b, "water_content_gravimetric_wet"))
    check("... the sample-file values stay in extra_as_given", '"C ea (%) and LOI": "0.76"' in b.rows["occurrence"][0]["extra_as_given"])
    check("... material from the right C: MAT_ORG", b.rows["sample"][0]["material_type_code"] == "MAT_ORG")
    # a right row of the same pedon is untouched; another Ny-Alesund pedon is never touched
    b, C = _sample(_row("NA T 4-5 40-55", 40, 55, c="0.79", wl="18.44"), arow=_arow("NA T 4-5 40-55", c_loi="0.79", wl105="18.44"),
                   cands=[(None, 0.79)])
    check("a row whose value equals the additional-data row is loaded from the sample file", _m(b, "organic_carbon_from_loi")[0]["source_locator"] ==
          'column "C ea (%) and LOI"' and not C.counts.get("ny_alesund_wrong_row:C ea (%) and LOI"))
    b, C = _sample(_row("NA T 2-1 0-3", 0, 3, c="5.0"), arow=_arow("NA T 2-1 0-3", c_loi="7.0"), cands=[(None, 7.0)])
    check("pedon not in the misaligned list: sample-file value kept", _m(b, "total_organic_carbon")[0]["value_as_given"] == "5.0")
    done(n0)


# ---------------------------------------------------------------- Palmtag: pedons (shared point, elevation)
def test_palm_pedons():
    n0 = len(FAILS)
    ped = lambda n, tr, la, lo: {"d": {"Pedon name": n, "Transect": tr, "Standardized latitude": la, "Standardized longitude": lo}}
    P = {f"TL {t}-{k}": ped(f"TL {t}-{k}", f"TL {t}", "62.9016", "-99.1615") for t in (1, 2, 3) for k in (1, 5)}
    P["AB-T3-01"], P["AB-T3-01B"] = ped("AB-T3-01", "AB-T3", "68.33233606", "19.06120336"), ped("AB-T3-01B", "AB-T3", "68.33233606", "19.06120336")
    sh = CA.palm_shared_points(P)
    check("Tulemalu point shared by 3 transects -> site point", sh.get(("62.9016", "-99.1615")) == (6, 3), sh)
    check("two pits of one transect at one point are not a site point", ("68.33233606", "19.06120336") not in sh, sh)
    check("elevation: GPS before estimated", CA.palm_elevation({"GPS elevation": "25.60058594", "Estimated  elevation": "30"})[0] == 25.60058594)
    check("elevation: estimated when nothing else", CA.palm_elevation({"Estimated  elevation": "1558"})[0] == 1558.0)
    check("elevation: none", CA.palm_elevation({"GPS elevation": "na"}) == (None, None))
    done(n0)


# ---------------------------------------------------------------- PermHg
PERMHG_HDR = ("Site_ID,Location_ID,country,Sample_ID,Date,Laboratory,Contact_NAme,Contact_email,Paper_code,Latitude,Longitude,Soil_typ,Horizon,"
              "Veg_typ,D_min,D_max,D_ave,Bulk_den,Bulk_den_e,LOI,SOC_inst,SOC,SOC_err,STHg_inst,STHg,STHg_err,RHgC,RHgC_err,VWC,VWC_err,Notes,"
              "Extractor,Range Flag,Outlier Flag").split(",")


def _hg(site, loc, sample, paper, lat, lon, soil="NA", hor="NA", dmin="0", dmax="5", bd="-999", loi="-999", soc="-999", hg="50", vwc="-999",
        notes="NA", country="USA", inst="NA"):
    v = dict(zip(PERMHG_HDR, [site, loc, country, sample, "NA", "NA", "NA", "NA", paper, lat, lon, soil, hor, "NA", dmin, dmax, "-999", bd, "-999",
                              loi, inst, soc, "-999", "NA", hg, "-999", "-999", "-999", vwc, "-999", notes, "KS", "0", "0"]))
    return v


def _permhg(rows):
    d = tempfile.mkdtemp(prefix="sc_permhg_")
    zp = Path(d) / "PermHg-V1.0.zip"
    with zipfile.ZipFile(zp, "w") as z:
        s = io.StringIO()
        w = csv.DictWriter(s, PERMHG_HDR)
        w.writeheader()
        w.writerows(rows)
        z.writestr("IGE-mercury-PermHg-test/", "")                   # the adapter takes the first entry as the folder
        z.writestr("IGE-mercury-PermHg-test/soil_hg.csv", s.getvalue())
        for fn in ("sediment_hg.csv", "water_hg.csv", "vegetation_hg.csv"):
            z.writestr(f"IGE-mercury-PermHg-test/{fn}", "a,b\n1,2\n")

    class RN:
        def __init__(self):
            self.ctxs, self.bundles = {}, {}

        def ctx(self, name):
            return self.ctxs.setdefault(name, CA.Ctx(name))

        def load(self, comp, name, b):
            self.bundles[name] = b.d
            return True
    orig = CA.find, CA.add_source
    CA.find = lambda rels: zp
    CA.add_source = lambda rn, comp, default_id, *a, **k: default_id
    try:
        rn = RN()
        CA.permhg(rn)
    finally:
        CA.find, CA.add_source = orig
    return rn.bundles["permhg_soil"], rn.ctxs["permhg"]


def test_permhg():
    n0 = len(FAILS)
    rows = [_hg("H2", "Svalbard", "H2-1", "Jiang_2011", "78.916667", "11.933333", soc="5"),
            _hg("VM1", "Lake_Villasjn", "VM1-1", "Erikson_2014", "68.354689", "19.050129", soc="35", country="SWEDEN"),
            _hg("High_ryam", "Chainsky", "HR_0_10", "Golovatskaya_2009", "57.95", "82.5", soil="Histosol", soc="45", country="RUSSIA"),
            _hg("Vilkitsky_Island", "Kara_sea", "D1_0-5", "Yurtaev_2022", "73.441523", "75.707493", soc="0.092", country="RUSSIA"),
            _hg("Vilkitsky_Island", "Kara_sea", "ST1_0-5", "Yurtaev_2022", "73.448506", "75.672", soc="3.908", country="RUSSIA"),
            _hg("Bonanza_Creek", "Fairbanks", "B-11", "Schuster_2018", "64.7044", "-148.2969", soil="Peat", bd="0", loi="0", soc="38.2",
                notes="too_broken_to_get_V;_used_average_from_AL_to_est_BD;_used_avg_SOC_from_BZ-EK_cores_to_est_SOC"),
            _hg("Deadhorse1", "North_Slope", "87", "Schuster_2018", "70.2", "-148.4", soil="Peat", soc="0.95", loi="0"),
            _hg("Bonanza_Creek", "Fairbanks", "B-1", "Schuster_2018", "64.7044", "-148.2969", soil="Mineral", soc="15", loi="1"),
            _hg("King_Point", "NWT", "KB #1056", "Leitch_2006", "69.09188333", "-137.9456833", hor="Permafrost", vwc="84.79", country="CANADA"),
            _hg("King_Point", "NWT", "KP", "Leitch_2006", "69.09188333", "-137.9456833", hor="Active_layer", vwc="11.82", country="CANADA"),
            _hg("35-3-1", "Manitoba", "35-3-1", "Smith_2005", "52", "-98.8", country="CANADA"),
            _hg("35-3-2", "Manitoba", "35-3-2", "Smith_2005", "52.5", "-98.9", country="CANADA")]
    b, C = _permhg(rows)
    smp = {s["label"]: s for s in b["sample"]}
    import re
    scope_tag = re.compile(r"\[scope:out:(lake|marine|water|other)(?::\s*([^\]]*))?\]", re.I)    # hpc/scope_check.py SCOPE_TAG
    kind = lambda lab: (scope_tag.search(smp[lab]["note"] or "") or [None, None])[1] if lab in smp else "missing"
    check("Jiang_2011 loaded and tagged [scope:out:lake]", kind("H2-1") == "lake", smp.get("H2-1"))
    check("Erikson_2014 Lake Villasjon loaded and tagged [scope:out:lake]", kind("VM1-1") == "lake", smp.get("VM1-1"))
    check("Yurtaev D1 loaded and tagged [scope:out:lake]", kind("D1_0-5") == "lake", smp.get("D1_0-5"))
    check("Golovatskaya_2009 loaded and tagged [scope:out:other] (PI C)", kind("HR_0_10") == "other" and "PI decision C" in smp["HR_0_10"]["note"])
    check("Yurtaev ST1 (soil) not tagged", kind("ST1_0-5") is None, smp.get("ST1_0-5"))
    check("... and counted in the summary", C.counts["rows_tagged_out_of_scope:Yurtaev_2022"] == 1 and C.counts["rows_tagged_out_of_scope:Jiang_2011"] == 1)
    meas = defaultdict(list)
    for m in b["measurement"]:
        meas[(m["sample_id"], m["variable_code"])].append(m)
    soc = meas[(smp["B-11"]["sample_id"], "total_organic_carbon")]
    check("Schuster B-11 borrowed SOC -> is_derived + questionable", soc and soc[0]["is_derived"] == 1 and soc[0]["qc_flag"] == "questionable", soc)
    check("Schuster B-11 Bulk_den 0 stays a blank (no derived value)", meas[(smp["B-11"]["sample_id"], "bulk_density_unspecified")][0]["value_num"] is None)
    loi0 = meas[(smp["B-11"]["sample_id"], "loss_on_ignition")]
    check("LOI 0 -> no value (value_text '0')", loi0 and loi0[0]["value_num"] is None and loi0[0]["value_text"] == "0", loi0)
    check("PI I: Soil_typ Peat with SOC 0.95 % -> MAT_SED", smp["87"]["material_type_code"] == "MAT_SED", smp["87"])
    check("PI I: Soil_typ Mineral with SOC 15 % stays MAT_SED (below the 17 % cut of 2026-11-04)", smp["B-1"]["material_type_code"] == "MAT_SED", smp["B-1"])
    check("borrowed SOC does not decide the material (Peat stays MAT_ORG)", smp["B-11"]["material_type_code"] == "MAT_ORG")
    v = meas[(smp["KB #1056"]["sample_id"], "water_content_volumetric")]
    check("Leitch VWC 84.79 (unit '-') -> normalised as percent", v and v[0]["unit_as_given"] == "-" and v[0]["unit_norm"] == "percent" and
          v[0]["value_norm"] == 84.79, v)
    check("Horizon Permafrost -> frozen_state frozen", smp["KB #1056"]["frozen_state"] == "frozen" and
          smp["KB #1056"]["frozen_state_as_given"] == "Horizon = Permafrost", smp["KB #1056"])
    check("Horizon Active_layer -> frozen_state unfrozen", smp["KP"]["frozen_state"] == "unfrozen")
    check("no Horizon -> frozen_state NULL", smp["ST1_0-5"]["frozen_state"] is None)
    sites = {s["coords_as_given"]: s for s in b["site"]}
    check("Smith_2005 '52 -98.8': radius of 0.1 deg (CSV dropped '.0'), not 1 deg", sites["52 -98.8"]["location_uncertainty_m"] < 10000,
          sites["52 -98.8"]["location_uncertainty_m"])
    check("Smith_2005 '52.5 -98.9' unchanged", abs(sites["52.5 -98.9"]["location_uncertainty_m"] - 6516.2) < 1, sites["52.5 -98.9"])
    done(n0)


def main():
    for f in (test_palm_material, test_palm_gapfill, test_palm_duplicates_and_pairing, test_palm_14c, test_palm_state, test_palm_new_columns,
              test_palm_ny_alesund, test_palm_pedons, test_permhg):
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
