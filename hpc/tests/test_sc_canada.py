"""Tests of the source-complete review fixes (source-complete review, 2026-10-27) in hpc/canada_adapter.py: GSC OF 4924 (repository_001: NO_200 fines, NO_4/10/40/200
sieve curve, thaw strain in the Soil descriptions, garbage / wood chips as fill, logged water columns, decision F EBA 1975 holes, 'I+ CL' codes, 167-3!
rows and repeated Sample rows, CYSN / MLSHL / Snow, TOP > BOTTOM 0, decision A frozen state) and NTGS OR 2022-002 (repository_006: salinity, wholly
unfrozen holes, position review, raw sites matched by UTM, material from the logged interval, MUDSTONE, decision A frozen state). Synthetic rows taken
from the audit packets and the raw files; no database, no network.

  python -B hpc/tests/test_sc_canada.py           (prints PASS / FAIL per check, exit code 1 on any failure; no pytest needed)
  python -B hpc/tests/run_all.py hpc/tests/test_sc_canada.py
Needs the schema and nomenclature folders of the project (gidb and the vocabulary are imported).
"""
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="sc_canada_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import canada_adapter as ca  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
        raise AssertionError(name)
    return ok


def _table(header, rows, name="sample.txt"):
    return ca.Table.from_sheet(Path(name), name, [header] + rows)


# ---------------------------------------------------------------- OF 4924 material codes and fill
def test_of4924_material_codes():
    for u in ("I+ CL", "I+ ML", "I+ML", "SM +I", "ML+I", "I+", "I+GM", "I+ PT"):
        check(f"'{u}' is ice + soil (MAT_CORE), as 'Ice + CL'", ca.usc_material(u)[0] == "MAT_CORE", ca.usc_material(u))
    check("'Ice + CL' stays MAT_CORE", ca.usc_material("Ice + CL")[0] == "MAT_CORE")
    check("'CI+ML' (clay + silt) is not ice", ca.usc_material("CI+ML")[0] == "MAT_SED")
    check("'I' alone stays MAT_ICE", ca.usc_material("I")[0] == "MAT_ICE")
    for u in ("CYSN", "MLSHL", "MUDSTONE", "SHLE"):
        check(f"'{u}' is bedrock", ca.usc_material(u)[0] == "MAT_ROCK", ca.usc_material(u))
    check("'Snow' is not ground material (MAT_WATER_REF)", ca.usc_material("Snow")[0] == "MAT_WATER_REF")
    check("'SM' stays MAT_SED", ca.usc_material("SM")[0] == "MAT_SED")
    for f in ("GARB", "Garbate", "Woodchips", "Woodschips"):
        check(f"'{f}' (whole field) is man-made", ca.of_fill_extra("", f) is not None)
    for f in ("Sand - Silty, occ. wood chips and Silty Organic layers", "Organic inclusions, wood chips", ""):
        check(f"'{f[:30]}' is not man-made", ca.of_fill_extra(f) is None)


# ---------------------------------------------------------------- OF 4924 water columns, decision F
def test_of4924_water_columns():
    u = lambda t, b, usc, st="", d="": {"top": t, "bot": b, "usc": usc, "stype": st, "desc": d}
    xa = [u(0, 1.37, "I", "Ice"), u(1.37, 13.72, "Water", "Water")]
    wc = ca.of_water_columns(xa)
    check("XA1-1: ice cover + water = one column 0-13.72 m", [(c[0], c[1]) for c in wc] == [(0, 13.72)], wc)
    emr = [u(0, 1.5, "PT", "Peat", "Woody, brown"), u(1.5, 5.7, "PT", "Peat", "Water")]
    check("EMR84-5B-T2: a Peat unit whose description is 'Water' is a water column 1.5-5.7 m",
          [(c[0], c[1]) for c in ca.of_water_columns(emr)] == [(1.5, 5.7)])
    check("no Water unit, no column", ca.of_water_columns([u(0, 1.2, "PT", "Peat"), u(1.2, 3, "ML", "Silt")]) == [])
    check("BP8-2: water below bedrock is no ice cover (column = the water unit only)",
          [(c[0], c[1]) for c in ca.of_water_columns([u(1.22, 4.57, "BR", "Bedrock"), u(4.57, 6.1, "", "Water")])] == [(4.57, 6.1)])
    check("PI F: EBA Engineering 1975 hole", ca.of_eba1975(("EBA Engineering Consultants Ltd.", "05-Feb-75")))
    check("PI F: Northern Engineering 1974 is not", not ca.of_eba1975(("Northern Engineering Services", "01-Mar-74")))
    check("PI F: EBA 1976 is not", not ca.of_eba1975(("EBA Engineering", "01-Mar-76")))
    check("PI F: no Who row is not", not ca.of_eba1975(None))
    check("tags are scope_check forms", ca.SCOPE_WATER_TAG.startswith("[scope:out:water:") and ca.SCOPE_SUBWATER_TAG.startswith("[scope:out:lake:"))


# ---------------------------------------------------------------- OF 4924 thaw strain, sieve, frozen state
def test_of4924_thaw_strain_and_sieve():
    t = ca.parse_thaw_strains("Clay - thaw settlement test on sample 2 at 1.1 to 1.3 m, thaw strain = 6.5 %")
    check("H82-110: sample 2, 1.1-1.3 m, 6.5 %", len(t) == 1 and t[0]["no"] == "2" and t[0]["top"] == 1.1 and t[0]["bot"] == 1.3 and t[0]["raw"] == "6.5", t)
    t = ca.parse_thaw_strains("Clay (Till)- thaw settlement test on sample 6 at 5.2 to 5.4 m, thaw strain = - 0.7 %")
    check("H82-121: negative strain '- 0.7' read as -0.7", t and t[0]["value"] == -0.7 and t[0]["raw"] == "-0.7", t)
    t = ca.parse_thaw_strains("Clay - thaw settlement test on sample 5a at 3.3 to 3.5 m, thaw strain = 2.4")
    check("H82-100: no % printed still read (5a)", t and t[0]["no"] == "5a" and not t[0]["printed"].endswith("%"), t)
    t = ca.parse_thaw_strains("Sand - fine grained, some Silt, occasional pebbles, brown on sample 2 at 2.3 to 2.6 m, interbedded Silt layers, "
                              "thaw settlement test thaw strain = 2.4 %,  2.3 m, revert to crrel")
    check("H82-103: test text after the depth", t and t[0]["no"] == "2" and t[0]["value"] == 2.4, t)
    check("no test, no value", ca.parse_thaw_strains("Trace twigs, oxide strainings, trace very fine sand") == [])
    pts = ca.sieve_points([("no200", "NO_200", "26"), ("no40", "NO_40", "70"), ("no10", "NO_10", "97"), ("no4", "NO_4", "-99")])
    check("sieve points sorted by size, -99 not a point", [(p[0], p[1]) for p in pts] == [(75.0, 26.0), (425.0, 70.0), (2000.0, 97.0)], pts)
    check("thaw_strain and the sieve-curve y variable are checked against the vocabulary",
          "thaw_strain" in ca.SLOT_VARIABLES and "grain_size_class_fraction" in ca.SLOT_VARIABLES)
    # NO_200 -> fines only where the row has no other fines value; the series carries all sieve points
    b, C = ca.Bundle("t", "t", "t", []), ca.Ctx("t")
    T = _table(["ID", "BOREHOLE", "RECORD_SEQ", "GRAVEL", "SAND", "SILT", "CLAY", "NO_4", "NO_10", "NO_40", "NO_200"],
               [["5", "PA-1", "5", "", "", "", "", "100", "99", "95", "85"], ["6", "X", "1", "3", "59", "38", "", "97", "", "", "38"]],
               "basic_geotechnical.txt")
    s = {"sid": "smp:A"}
    n, fines = ca.of_sieve_values(b, C, "src:x", {"grain": None}, T, T.rows[0], s, "row #1", None, {})
    check("PA-1 #5: NO_200 85 is the only fines value -> fines_fraction_uscs, and a 4-point sieve series",
          fines and n == 4 and [m["variable_code"] for m in b.d["measurement"]] == ["fines_fraction_uscs"] and len(b.d["series"]) == 1
          and b.d["series"][0]["series_kind"] == "sieve_passing_curve" and b.d["series"][0]["is_cumulative"] == 1, (n, fines, b.d.get("measurement")))
    b2 = ca.Bundle("t", "t", "t", [])
    grain = ca.grain_classes(3, 59, 38, None, scheme="uscs", n200=38)
    n2, fines2 = ca.of_sieve_values(b2, C, "src:x", {"grain": None}, T, T.rows[1], {"sid": "smp:B"}, "row #2", None, grain)
    check("SILT = NO_200 is already the fines: NO_200 not loaded twice", not fines2 and "measurement" not in b2.d and n2 == 2, (fines2, b2.d.get("measurement")))
    smp = {}
    check("PI A: set_frozen writes frozen_state + as given, physical_status untouched",
          ca.set_frozen(smp, "unfrozen", "Ground Ice 'Gr Ice Des' = 'Uf'") and smp == {"frozen_state": "unfrozen", "frozen_state_as_given": "Ground Ice 'Gr Ice Des' = 'Uf'"})
    check("PI A: an unknown word sets nothing", not ca.set_frozen({}, "thawed", "x"))


# ---------------------------------------------------------------- OF 4924 sample keys
def test_of4924_sample_keys():
    hdr = ["ID", "BOREHOLE", "RECORD_SEQ", "TOP", "BOTTOM", "SAMPLE_NO", "USC", "TYPE", "COMMENTS"]
    rows = [["7718", "167-3", "1", "0.53", "0.69", "", "", "", ""], ["7727", "167-3", "1", "3.28", "3.43", "", "", "", ""],
            ["7731", "167-3", "5", "0.23", "0.38", "", "", "", ""], ["7722", "167-3", "5", "4.8", "4.95", "", "", "", ""],
            ["44873", "710B5", "2", "0.69", "0.84", "", "CI", "0", ""], ["44878", "710B5", "2", "0.69", "0.84", "", "CI", "0", ""],
            ["67143", "P4-12", "2", "5.56", "5.72", "", "ML", "1", ""], ["67145", "P4-12", "2", "3.76", "3.92", "", "ML", "1", ""]]
    T = {"sample": _table(hdr, rows)}
    groups, copies = ca.of_sample_plan(T, "of4924")
    cnt = ca.of_samples_index(T, "of4924")
    check("167-3! rows (IDs 7727-7731) move to 167-3!", [r[1][0] for r in groups["167-3!"]] == ["7727", "7731"] and len(groups["167-3"]) == 2, dict(groups))
    check("167-3 #1 and #5 are unique again; 167-3! #1 and #5 exist", cnt[("167-3", "1")] == 1 and cnt[("167-3", "5")] == 1 and cnt[("167-3!", "1")] == 1)
    check("710B5 #2 printed twice is one sample (the copy gets an occurrence only)", cnt[("710B5", "2")] == 1 and copies == {6: 5}, (cnt, copies))
    check("P4-12 #2 at two depths stays ambiguous", cnt[("P4-12", "2")] == 2)
    check("the 167-3! remap is OF 4924 only", ca.of_samples_index(T, "of6041")[("167-3", "1")] == 2)


# ---------------------------------------------------------------- NTGS positions
def test_ntgs_position_review():
    meta = [("325-1-30", "68.74519", "-133.42302", ("8", "563793.4", "7626169.1")),
            ("312-1-05", "68.85425", "-133.59743", ("8", "556461.6", "7638754.9")),
            ("312-2-05", "68.85425", "-133.59742", ("8", "556461.6", "7638754.9")),
            ("177 South - 12", "69.25041", "-132.94363", ("8", "581293.4", "7683482.5")),
            ("177 South - 2", "69.23189", "-132.93674", ("8", "581635.3", "7681595")),
            ("I401A_Pit (NTGS 15)", "68.43451", "-133.726872", None), ("I401A_Upper (NTGS 16)", "68.43451", "-133.734145", None),
            ("ITH-11", "68.888", "-133.535", None)]
    w = "wb.xlsx [Project Details] row 1"
    raw = {"325-1-30": ("", "", ("", "563797", "7626173"), w, ""), "312-1-5": ("", "", ("", "556463", "7638753"), w, ""),
           "312-2-5": ("", "", ("", "558441", "7641421"), w, ""), "177 South - 12": ("", "", ("", "581293.4", "7683482.5"), w, "57"),
           "177 South - 2": ("", "", ("", "581635.3", "7683595"), w, "54.6"),
           "I401A_Pit": ("68.43451", "-133.726872", ("8", "552220.123837249", "7591849.16469959"), w, ""),
           "I401A_Upper": ("68.433693", "-133.730532", ("8", "552071.89587611", "7591754.99004254"), w, ""),
           "ITH-11": ("68.8926666", "-133.535", ("8", "558872.376064462", "7643096.26551625"), w, "")}
    raw.update({"key:" + ca.ntgs_key(k): v for k, v in list(raw.items())})
    if ca.utm_to_latlon("8", "563797", "7626173", "NAD83") is None:
        print("SKIP NTGS position review: no UTM conversion available")
        return
    rv = ca.ntgs_position_review(meta, raw)
    rules = {k: v["rule"] for k, v in rv.items()}
    check("325-1-30, 177 South - 12: raw UTM and Metadata UTM agree, lat/lon off -> UTM",
          rules.get("325-1-30") == "utm_two_printings" and rules.get("177 South - 12") == "utm_two_printings", rules)
    check("312-2-05 repeats 312-1-05: position from the raw UTM (3 km away)", rules.get("312-2-05") == "metadata_copied_raw_used"
          and abs(rv["312-2-05"]["lat"] - 68.8777) < 0.001, rv.get("312-2-05"))
    check("312-1-05 (raw agrees) keeps its position", "312-1-05" not in rv)
    check("177 South - 2: Metadata northing typo -> raw UTM", rules.get("177 South - 2") == "metadata_utm_typo_raw_used"
          and abs(rv["177 South - 2"]["lat"] - 69.2498) < 0.001, rv.get("177 South - 2"))
    check("I401A_Upper: latitude copied from I401A_Pit -> raw lat/lon", rules.get("I401A_Upper (NTGS 16)") == "raw_latlon_copied_coordinate"
          and rv["I401A_Upper (NTGS 16)"]["lat_s"] == "68.433693", rv.get("I401A_Upper (NTGS 16)"))
    check("I401A_Pit (raw agrees) keeps its position", "I401A_Pit (NTGS 15)" not in rv)
    check("ITH-11: 519 m apart without evidence -> radius widened, position kept", rules.get("ITH-11") == "radius_widened"
          and 500 < rv["ITH-11"]["radius"] < 540 and rv["ITH-11"]["lat"] is None, rv.get("ITH-11"))
    meta2 = [("307-8-02", "69.01824", "-133.444", ("8", "562173.8", "7657185")), ("I401A - P9", "68.42988", "-133.72895", ("8", "552145.5", "7591331")),
             ("312-1-05", "68.85425", "-133.59743", ("8", "556461.6", "7638754.9"))]
    raw2 = {"307-18-2": ("", "", ("", "562173", "7657183"), w, ""), "I401A - 9": ("", "", ("", "552145.5", "7591331"), w, "88.8"),
            "312-1-5": ("", "", ("", "556463", "7638753"), w, "")}
    al = ca.ntgs_utm_aliases(raw2, meta2, ["307-18-2", "I401A - 9", "312-1-5"])
    check("raw 307-18-2 = Metadata 307-8-02, I401A - 9 = I401A - P9 (UTM within 5 m)", al == {"307-18-2": "307-8-02", "I401A - 9": "I401A - P9"}, al)
    al2 = ca.ntgs_utm_aliases(raw2, meta2, ["307-18-2", "307-8-2"])
    check("no alias when the Metadata borehole has raw rows of its own", "307-18-2" not in al2, al2)
    old = {"HUS_H": ("69.0188333", "-133.2746", ("8", "568939.248393649", "7657431.42556798"), "RawData.xlsx [Project Details] row 9")}
    check("R5 HUS_H rule unchanged (4-tuple raw record)", ca.ntgs_raw_choice("HUS_H", "69.01883", "-133.02746", old) is not None)
    check("R5 rule ignores a raw row without lat/lon", ca.ntgs_raw_choice("325-1-30", "68.74519", "-133.42302", raw) is None)


# ---------------------------------------------------------------- NTGS scope, material, salinity
def test_ntgs_scope_material_salinity():
    iv = lambda t, b, mat, fz, astm="": {"top": t, "bot": b, "mat": mat, "astm": astm, "frozen": fz, "row": 1, "iid": "int:x", "site": "x"}
    a2 = {"f309-16": [iv(0, 7.6, "Gravel", "No"), iv(7.6, 10.7, "Coarse till", "No"), iv(10.7, 12.2, "Gravel", "No")],
          "f174-17": [iv(0, 0.05, "Organics", "No"), iv(0.05, 4.6, "Gravel", "No")],
          "f2.45": [iv(0, 2.7, "Organics", "No")], "fshallow": [iv(0, 1.5, "Organics", "No")],
          "fmix": [iv(0, 1, "Organics", "No"), iv(1, 5, "Clay", "Yes")]}
    un = ca.ntgs_unfrozen_holes(a2)
    check("309-16 (12.2 m), 174-17 (4.6 m), 2.45-1-10 (2.7 m) all Frozen = No, deeper than 2 m", set(un) == {"f309-16", "f174-17", "f2.45"}, un)
    check("2.45-1-10's log names ice: rescued", ca.NTGS_ICE_WORDS.search("PEAT, increased ice content with depth") is not None)
    check("'unfrozen gravel' names no ice", ca.NTGS_ICE_WORDS.search("GRAVEL, sandy, unfrozen, brown") is None)
    check("'Vx, 5%' names ice", ca.NTGS_ICE_WORDS.search("Vx, 5%") is not None)
    ivs = a2["fmix"] + [iv(5, 6, "Ice", "Yes", "ICE"), iv(6, 7, "Rock", "Yes")]
    at = ca.ntgs_interval_at(ivs, 5.2, 5.4)
    check("sample 5.2-5.4 m lies in the Ice interval", len(at) == 1 and at[0]["mat"] == "Ice")
    check("Ice interval -> MAT_ICE", ca.ntgs_material_from_log(at, [])[0] == "MAT_ICE")
    check("Organics interval -> MAT_ORG", ca.ntgs_material_from_log(ca.ntgs_interval_at(ivs, 0.2, None), [])[0] == "MAT_ORG")
    check("Rock interval -> MAT_ROCK", ca.ntgs_material_from_log(ca.ntgs_interval_at(ivs, 6.5, 6.6), [])[0] == "MAT_ROCK")
    check("a sample across two disagreeing intervals takes none", ca.ntgs_material_from_log(ca.ntgs_interval_at(ivs, 4.8, 5.3), []) is None)
    check("no Appendix 2 interval: the raw Soil Description 'PEAT ...' -> MAT_ORG",
          ca.ntgs_material_from_log([], [(0.0, 1.0, "PEAT, fibrous, frozen")])[0] == "MAT_ORG")
    check("no Appendix 2 interval, sediment description: nothing to change", ca.ntgs_material_from_log([], [(0.0, 1.0, "SAND (SP)")]) is None)
    sal = [v for v in ca.NTGS_TR_VARS if v[0] == "salinity"]
    check("Salinity (%) loaded as salinity in ppt (PI 2026-10-28: unit inferred)", sal and sal[0][1] == "salinity" and sal[0][2] == "ppt"
          and "salinity" not in ca.NTGS_TR_VERBATIM, sal)
    src = Path(ca.__file__).read_text(encoding="utf-8")
    check("salinity note says the unit is inferred", "read as ppt, the unit is inferred" in src)
    check("PI I: a MAT_ORG sample with Organics (%) below 30 is MAT_SED", "samples_org_to_sed_by_the_organic_cut" in src and "om < material_cut.ORG_OM_PCT" in src)
    check("series points without their series are dropped on a rerun (idempotent load)", 'd["series_point"] = [p for p in pts if p["series_id"] in kept]' in src)


def main():
    for f in (test_of4924_material_codes, test_of4924_water_columns, test_of4924_thaw_strain_and_sieve, test_of4924_sample_keys,
              test_ntgs_position_review, test_ntgs_scope_material_salinity):
        try:
            f()
        except AssertionError:
            pass
        except Exception as e:                                       # a crash is a failure too
            import traceback
            traceback.print_exc()
            FAILS.append(f"{f.__name__} ran: {type(e).__name__}: {e}")
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + str(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
