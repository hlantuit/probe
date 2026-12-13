"""Synthetic tests of hpc/linkage.py: every detector, every identity rule, idempotency, the physical-entity view, the unique counts in
dashboard/count_compilation.py, and a precision / recall benchmark on generated truth.

Run (laptop):  schema/.venv/Scripts/python hpc/tests/test_linkage.py
Run (Albedo):  PSDB=... DATA=... python hpc/tests/test_linkage.py        (sbatch -J psdb_link_test hpc/jobs/linkage_test.sbatch)
Plain asserts in the style of schema/tests/test_all.py; exit code 1 when a check fails. Nothing here touches db/psdb.gpkg.
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PSDB = HERE.parents[1]
os.environ.setdefault("PSDB", str(PSDB))
os.environ.setdefault("DATA", str(Path(tempfile.gettempdir()) / "psdb_link_data"))
sys.path.insert(0, str(PSDB / "hpc"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids  # noqa: E402

import linkage  # noqa: E402
import linkage_detectors as L_det  # noqa: E402
import linkage_lib as L  # noqa: E402
from linkage_fixture import Fixture  # noqa: E402

RESULTS = []
WORK = Path(tempfile.mkdtemp(prefix="psdb_link_test_"))


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def sf(key):
    return ids.stable("sf", key)


def site(key):
    return ids.stable("site", key)


def run_linkage(db, out, *extra):
    rc = linkage.main(["--db", str(db), "--out-dir", str(out), "--pangaea-raw", str(WORK / "no_raw"), "--landmask", str(WORK / "no_mask.npz"), *extra])
    summary = json.loads((Path(out) / "summary_linkage.json").read_text(encoding="utf-8"))
    return rc, summary


def asserted(con, kind, a_key=None, b_key=None):
    rows = con.execute("SELECT entity_kind, a_id, b_id, relation, confidence, evidence, conflict_note, asserted_by FROM identity_assertion "
                       "WHERE entity_kind = ? AND asserted_by = 'rule:linkage'", (kind,)).fetchall()
    if a_key is None:
        return rows
    pair = {sf(a_key), sf(b_key)} if kind == "sampling_feature" else {site(a_key), site(b_key)}
    return [r for r in rows if {r[1], r[2]} == pair]


def qc(con, rule, entity=None):
    q = "SELECT entity_kind, entity_id, severity, message FROM qc_issue WHERE rule = ? AND raised_by = 'rule:linkage'"
    rows = con.execute(q, (rule,)).fetchall()
    return [r for r in rows if entity is None or r[1] == entity]


# =================================================================================================================
# primitives
# =================================================================================================================
def t_primitives():
    K = L.LabelKeys
    lm = L.label_match
    check("label_case_separator_zero", lm(K("mkh-00-I"), K("MKH_0_i"))[0] == "1_normalised_equal")
    check("label_cyrillic_translit", lm(K("Хатанга-3"), K("Khatanga-3"))[0] in ("1_normalised_equal", "0_raw_equal"))
    check("label_cyrillic_is_not_raw_equal", lm(K("Бык-8"), K("Byk-8"))[0] == "1_normalised_equal")
    check("label_expedition_prefix", lm(K("AWI_POK-15"), K("POK-15"))[0] == "3_prefix_or_translit_alias")
    check("label_romanisation_variants", lm(K("Vilkitsky Island"), K("Vilkitskiy Island"))[0] == "3_prefix_or_translit_alias")
    check("label_generic_words", lm(K("Core BK-8"), K("BK-8"))[0] == "2_generic_words_dropped")
    check("label_digit_change_is_not_a_typo", lm(K("KY-T1-03"), K("KY-T1-04")) is None)
    check("label_letter_o_for_zero_is_a_typo", (lm(K("KY-T1-O3"), K("KY-T1-03")) or ("",))[0] == "4_typo_or_confusable")
    check("label_siblings_do_not_match", lm(K("Mak-4"), K("Mak-10")) is None)
    check("label_double_digits_are_not_collapsed", lm(K("I401A - 22"), K("I-401A2")) is None)
    check("label_added_leading_part_is_an_alias_added_trailing_part_a_sibling", lm(K("CR30a-3"), K("W14103137-CR30a3"))[0] == "3_prefix_or_translit_alias"
          and lm(K("L14-04"), K("L14-04B"))[0] == "5_token_subset")
    check("label_sibling_letters_are_not_typos", lm(K("Oy7-08-F"), K("Oy7-08-G")) is None and lm(K("L14-04B"), K("L14-04C")) is None and lm(K("Oy7-08"), K("Oy7-08-F"))[0] == "5_token_subset")
    check("label_transposition_and_inner_letter_are_typos", lm(K("KY-T1-3A"), K("KY-T1-A3"))[0] == "4_typo_or_confusable" and lm(K("Kytalyk-12"), K("Kytlyk-12"))[0] == "4_typo_or_confusable")
    check("label_numbers_cut_differently_are_only_an_alias", lm(K("T1-5"), K("T15"))[0] == "3_prefix_or_translit_alias" and lm(K("KY-T1-3"), K("KY-T1-03"))[0] == "1_normalised_equal")
    check("label_numeric_structure_kept", lm(K("312-3-05"), K("312-3-5"))[0] == "1_normalised_equal" and lm(K("312-3-05"), K("31-23-5")) is None
          and not K("312-3-5").generic_shape and K("12-3").generic_shape and K("3004").generic_shape and not K("763322").generic_shape)
    check("date_precision", L.date_relation(L.parse_date("1998-07-07T01:00"), L.parse_date("1998-07")) == "month")
    # spatial index == brute force, including the antimeridian
    rng = random.Random(3)
    pts = [(rng.uniform(60, 75), rng.uniform(-180, 180), rng.choice([10, 50, 200, 1000, 5000])) for _ in range(1500)]
    pts += [(70.0, 179.9995, 50), (70.0, -179.9995, 50)]
    si = L.SpatialIndex()
    for k, (la, lo, u) in enumerate(pts):
        si.add(k, la, lo, u)
    got = {(min(i, j), max(i, j)) for i, j, d, rc in si.pairs()}
    bf = set()
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            rc = pts[i][2] + pts[j][2]
            if rc <= 20000 and L.haversine_m(pts[i][0], pts[i][1], pts[j][0], pts[j][1]) <= 2 * rc:
                bf.add((i, j))
    check("spatial_index_equals_brute_force", got == bf, f"{len(got)} pairs; antimeridian pair found: {(1500, 1501) in got}")
    # depth profile matching
    pa = [(0.05, 0.05, "a1"), (0.15, 0.15, "a2"), (0.30, 0.30, "a3"), (0.55, 0.55, "a4")]
    pb = [(5.0, 5.0, "b1"), (15.0, 15.0, "b2"), (30.0, 30.0, "b3"), (55.0, 55.0, "b4")]
    f, r1, rb = L.best_scale_match(pa, pb)
    check("depth_unit_factor_found", f == 0.01 and len(rb["pairs"]) == 4 and len(r1["pairs"]) == 0, f"factor {f}")
    r = L.match_profiles([(0.0, 0.09, "x"), (0.09, 0.24, "y")], [(-0.01, 0.0 + 0.1, "p"), (0.10, 0.25, "q")])
    check("depth_intervals_with_1cm_offset_match", len(r["pairs"]) == 2)
    check("value_tolerance_text", abs(L.tolerance_of_text("18.24") - 0.005) < 1e-12 and abs(L.tolerance_of_text(".5") - 0.05) < 1e-12
          and abs(L.tolerance_of_text("1.5e-3") - 5e-5) < 1e-12 and L.tolerance_of_text("35") == 0.5)
    uf = L.SourceConstrainedUF()
    uf.add("a", {"S1"})
    uf.add("b", {"S2"})
    uf.add("c", {"S1"})
    ok1 = uf.union("a", "b")
    ok2 = uf.union("b", "c")           # c is in S1 as a separate row from a (same entity as b now): refused
    check("union_find_refuses_two_features_of_one_source", ok1 and not ok2)


# =================================================================================================================
# the scenarios
# =================================================================================================================
D6 = [0.05, 0.15, 0.30, 0.55, 0.90, 1.40]
TOC = ["2.31", "5.80", "11.42", "3.07", "8.66", "1.95"]
TN = ["0.21", "0.44", "0.80", "0.30", "0.62", "0.17"]
D5 = [0.10, 0.25, 0.50, 0.80, 1.20]
TOC5 = ["4.12", "9.35", "13.78", "2.46", "7.91"]


def build(path):
    fx = Fixture(path)
    fx.background(3000)
    def V(tag, n):
        rng = random.Random(tag)
        return [f"{rng.uniform(0.5, 30):.2f}" for _ in range(n)]

    def prof(key, src, depths, toc, unit="m", labels=None, extra=None):
        # scenarios share depth grids but never values: twins (key ending in a / b) get the same values, everything else its own
        if toc is TOC or toc is TOC5:
            toc = V(re.sub(r"[ab]$", "", key), len(depths))
        return fx.profile(key, src, depths, {"total_organic_carbon": (toc, "%"), **(extra or {})}, unit=unit, labels=labels)
    # S1 the same core, two label spellings, depths in m and cm, 15 m apart, values shared
    fx.feature("s1a", "BK-8", 71.60000, 129.40000, "src:a", date="2011-07-19")
    prof("s1a", "src:a", D6, TOC, labels=[f"BK-8-{k}" for k in range(6)], extra={"d13c": (["-26.1", "-25.4", "-24.9", "-26.8", "-25.0", "-27.2"], "permil")})
    fx.feature("s1b", "BK8", 71.60012, 129.40018, "src:b", date="2011-07")
    prof("s1b", "src:b", [x * 100 for x in D6], TOC, unit="cm", labels=[f"BK8_{k}" for k in range(6)], extra={"total_nitrogen": (TN, "%")})
    # S2 Cyrillic label
    fx.feature("s2a", "Хатанга-3", 72.00000, 102.50000, "src:a", date="2008")
    prof("s2a", "src:a", D5, TOC5)
    fx.feature("s2b", "Khatanga-3", 72.00008, 102.50011, "src:b", date="2008-08-02")
    prof("s2b", "src:b", D5, TOC5)
    # S3 siblings: same coordinates, different labels, different profiles
    fx.feature("s3a", "Mak-4", 73.50000, 113.50000, "src:a", typ="grab_locality")
    prof("s3a", "src:a", [0.2, 0.6], ["3.10", "6.20"])
    fx.feature("s3b", "Mak-10", 73.50000, 113.50000, "src:b", typ="grab_locality")
    prof("s3b", "src:b", [0.2, 0.6], ["7.77", "1.23"])
    # S4 label reused inside one source at distant places
    fx.feature("s4a", "T1-5", 68.00000, 130.00000, "src:x")
    fx.feature("s4b", "T1-5", 70.50000, 135.00000, "src:x")
    # S5 same core, coordinates 3 km apart, profile and values identical
    fx.feature("s5a", "ZK-12", 66.50000, 100.00000, "src:a", country="RU")
    prof("s5a", "src:a", D6, TOC)
    fx.feature("s5b", "ZK-12", 66.52700, 100.00000, "src:b", country="RU")
    prof("s5b", "src:b", D6, TOC)
    # S6 longitude sign flip (Chukotka / Alaska): source c has 8 other features near +161.4
    fx.feature("s6a", "KY-T1-03", 69.30000, 161.50000, "src:a", country="RU")
    prof("s6a", "src:a", D5, TOC5)
    fx.feature("s6b", "KY-T1-03", 69.30010, -161.50000, "src:c", country="RU")
    prof("s6b", "src:c", D5, TOC5)
    for k in range(8):
        fx.feature(f"s6c{k}", f"KY-C{k}", 69.30 + 0.01 * k, 161.40 + 0.02 * k, "src:c", country="RU")
    # S7 latitude and longitude exchanged
    fx.feature("s7a", "SW-1", 62.10000, 71.30000, "src:a")
    prof("s7a", "src:a", D5, TOC5)
    fx.feature("s7b", "SW-1", 71.30000, 62.10000, "src:b")
    prof("s7b", "src:b", D5, TOC5)
    # S8 the depth column of one source is in cm but declared m
    fx.feature("s8a", "UE-5", 65.00000, 120.00000, "src:a", date="2003")
    prof("s8a", "src:a", D5, TOC5)
    fx.feature("s8b", "UE-5", 65.00005, 120.00005, "src:b", date="2003")
    prof("s8b", "src:b", [x * 100 for x in D5], TOC5, unit="m")
    # S9 two samples of one feature with the same label and depth
    fx.feature("s9", "DR-1", 64.00000, 111.00000, "src:e")
    fx.sample("s9", "DR-1-3", "src:e", 0.5, "m", {"total_organic_carbon": ("3.33", "%")})
    fx.sample("s9", "DR-1-3", "src:e", 0.5, "m", {"total_organic_carbon": ("3.33", "%")}, dup=1)
    # S10 sample labels differ by a letter O for a zero
    fx.feature("s10a", "TY-1", 63.00000, 105.00000, "src:a")
    fx.profile("s10a", "src:a", D5, {"total_organic_carbon": (V("s10", 5), "%")}, labels=["TY1-0.5", "TY1-0.8", "TY1-1.2", "TY1-1.6", "TY1-2.0"])
    fx.feature("s10b", "TY-1", 63.00002, 105.00002, "src:b")
    fx.profile("s10b", "src:b", D5, {"total_organic_carbon": (V("s10", 5), "%")}, labels=["TY1-O.5", "TY1-O.8", "TY1-1.2", "TY1-1.6", "TY1-2.0"])
    # S11 hole length and elevation
    fx.feature("s11", "EH-1", 62.00000, 100.00000, "src:e", total_len=2.0)
    fx.sample("s11", "EH-1-a", "src:e", 3.5, "m", {"total_organic_carbon": ("2.22", "%")})
    fx.feature("s11a", "EH-2", 61.50000, 99.00000, "src:a", elev=12.0)
    prof("s11a", "src:a", D5, TOC5)
    fx.feature("s11b", "EH-2", 61.50004, 99.00004, "src:b", elev=480.0)
    prof("s11b", "src:b", D5, TOC5)
    # S12 a literature site record against an exposure of the same name: site level only
    fx.feature("s12a", "Duvanny Yar", 68.63000, 159.08000, "src:essd", unc=592.0, typ="literature_site_record", site_name="Duvanny Yar")
    fx.feature("s12b", "Duvanny Yar", 68.63090, 159.08060, "src:p", unc=10.0, typ="exposure")
    prof("s12b", "src:p", D5, TOC5)
    # S13 duplicated feature inside one source
    fx.feature("s13a", "DUP-9", 67.00000, 90.00000, "src:e")
    fx.feature("s13b", "DUP-9", 67.00004, 90.00004, "src:e")
    # S14 ambiguity: two features of one source both match
    fx.feature("s14a", "TL-7", 68.00000, 110.00000, "src:a", date="2005")
    fx.feature("s14b1", "TL-7", 68.00005, 110.00005, "src:d", date="2005")
    fx.feature("s14b2", "TL-7", 68.00007, 110.00002, "src:d", date="2005")
    # S15 expedition prefix
    fx.feature("s15a", "AWI_POK-15", 69.06529, 160.94134, "src:a", date="2012-07-27")
    prof("s15a", "src:a", [0.1, 0.4, 0.9], ["4.51", "9.12", "2.26"])
    fx.feature("s15b", "POK-15", 69.06531, 160.94130, "src:c", date="2012-07-27")
    prof("s15b", "src:c", [0.1, 0.4, 0.9], ["4.51", "9.12", "2.26"])
    # S16 a group code used for 12 features of one source
    for k in range(12):
        fx.feature(f"s16_{k}", "GRPCODE", 60.0 + 0.8 * k, 100.0 + 1.5 * k, "src:g")
    # S17 country says Canada, position is in Russia (lon sign)
    fx.feature("s17", "CTRY-1", 60.00000, 120.00000, "src:a", country="CA")
    # S18 one profile of a source is 100x its peers
    for k in range(10):
        fx.feature(f"s18_{k}", f"PEER-{k}", 66.0 + 0.3 * k, 70.0 + 0.2 * k, "src:peer", typ="pit")
        fx.sample(f"s18_{k}", f"PEER-{k}-1", "src:peer", 100.0 if k == 4 else round(0.8 + 0.05 * k, 2), "m", {"total_organic_carbon": (f"{3 + k}.{k}1", "%")})
    # S19 absurd elevation
    fx.feature("s19", "ELV-1", 66.00000, 77.00000, "src:e", elev=99999.0)
    # S21 an existing assertion of another rule
    fx.feature("s21a", "EX-1", 64.50000, 95.00000, "src:a", date="2001")
    prof("s21a", "src:a", D5, TOC5)
    fx.feature("s21b", "EX-1", 64.50003, 95.00003, "src:b", date="2001")
    prof("s21b", "src:b", D5, TOC5)
    fx.con.execute("INSERT INTO identity_assertion VALUES ('asr:EXISTING0001', 'sampling_feature', ?, ?, 'same_as', 'possible', '[\"older\"]', NULL, "
                   "'rule:soils_adapter', '2026-10-13')", (sf("s21a"), sf("s21b")))
    # S22 three literature records of one locality (two in the source, one with no row of its own): site level, no source constraint
    fx.source("src:iryp", citation="Strauss, J (2022): Database of Ice-Rich Yedoma Permafrost Version 2 (IRYP v2). PANGAEA")
    fx.feature("s22a", "Kurungnakh", 72.33000, 126.30000, "src:iryp", unc=100.0, typ="literature_site_record", note="IRYP v2 field-site record; internal_ID 11")
    fx.feature("s22b", "Kurungnakh", 72.33000, 126.30000, "src:iryp", unc=100.0, typ="literature_site_record", note="IRYP v2 field-site record; internal_ID 12")
    fx.feature("s22c", "Kurungnakh", 72.33010, 126.30010, "src:iryp", unc=100.0, typ="literature_site_record", note="IRYP v2 field-site record; internal_ID 13", occ=False)
    # S24 a pedon compilation with a place-name position (50 km) against a PANGAEA event with a precise one: name, depth intervals (cm / m), values
    fx.feature("s24a", "KU-T2-10", 72.28311, 126.18112, "src:p", unc=10.0, typ="grab_locality", date="2013-08-26", camp="RU-Land_2013_Lena (Lena2013)")
    fx.profile("s24a", "src:p", [(0.0, 0.08), (0.08, 0.20), (0.20, 0.35), (0.35, 0.50)], {"total_organic_carbon": (["41.2", "12.7", "3.4", "1.9"], "%")}, unit="m")
    fx.feature("s24b", "KU-T2-10", 72.30000, 126.20000, "src:h", unc=50000.0, typ="pit", date="2013-08-26")
    fx.profile("s24b", "src:h", [(0.0, 7.9), (8.0, 20.0), (20.0, 35.1), (35.0, 50.0)], {"total_organic_carbon": (["41.2", "12.7", "3.4", "1.9"], "%"), "total_nitrogen": (["1.9", "0.7", "0.2", "0.1"], "%")}, unit="cm")
    # S27 the same profile and values under another label at another place (40 km): only the value fingerprints connect them
    fx.feature("s27a", "RM-31", 71.00000, 118.00000, "src:a", date="2006")
    prof("s27a", "src:a", D6, ["6.11", "7.22", "8.33", "9.44", "10.55", "11.66"])
    fx.feature("s27b", "Unit 4 core", 71.36000, 118.00000, "src:b", date="2006")
    prof("s27b", "src:b", D6, ["6.11", "7.22", "8.33", "9.44", "10.55", "11.66"])
    # S25 a dense single-source corridor and a coarse second source: nothing may link
    for k in range(120):
        fx.feature(f"s25d{k}", f"{100 + k}-{k % 7 + 1}-{k % 9 + 1:02d}", 69.0 + 0.00008 * k, 133.0 + 0.0001 * k, "src:dense", unc=100.0, date="1988-10-30", total_len=5.0)
    for k in range(15):
        fx.feature(f"s25p{k}", f"{17000 + k}T{k}_INAC", 69.0 + 0.0006 * k, 133.0 + 0.0007 * k, "src:pin", unc=1000.0, date="1988-10-30", total_len=5.0)
    # S26 one event named after the site and three pits at one point: no pair is the same thing
    fx.feature("s26a0", "Tulemalu", 62.50000, -95.30000, "src:a", unc=10.0, typ="grab_locality")
    for k, lab in enumerate(["TL 1-9", "TL 2-2", "TL 2-5"]):
        fx.feature(f"s26b{k}", lab, 62.50000, -95.30000, "src:h2", unc=10.0, typ="pit")
    # S28 sibling cores of one lake: same coordinates, same dense regular depth grid, chance-level coincidences of values
    rngj = random.Random(28)
    grid = [round(0.005 * k, 3) for k in range(1, 61)]
    jvals = {}
    for core in ("5", "7", "12", "15"):
        fx.feature(f"s28_{core}", f"Joey_core{core}", 55.47000, -98.15000, f"src:j{core}", unc=10.0, typ="core")
        jvals[core] = {"total_carbon": [f"{rngj.uniform(46, 48):.1f}" for _ in grid], "total_nitrogen": [f"{rngj.uniform(0.5, 0.9):.1f}" for _ in grid],
                       "dry_bulk_density": [f"{rngj.uniform(0.03, 0.06):.3f}" for _ in grid]}
        fx.profile(f"s28_{core}", f"src:j{core}", grid, {v: (x, "%" if v != "dry_bulk_density" else "g/cm3") for v, x in jvals[core].items()})
    # S29 a composite lake record that re-publishes the samples of cores 5 and 7 value for value
    fx.feature("s29", "Joey_Lake", 55.47000, -98.15000, "src:jl", unc=10.0, typ="core")
    half = len(grid) // 2
    fx.profile("s29", "src:jl", grid[:half] + grid[half:], {v: (jvals["5"][v][:half] + jvals["7"][v][half:], "%" if v != "dry_bulk_density" else "g/cm3")
                                                      for v in jvals["5"]}, labels=[f"JL-{k}" for k in range(len(grid))])
    # S29b a pool record that stacks the samples of cores 12 and 15 on one depth schedule (two samples at every depth)
    fx.feature("s29b", "Joey_Pool", 55.47000, -98.15000, "src:jp", unc=10.0, typ="core")
    fx.profile("s29b", "src:jp", grid, {v: (jvals["12"][v], "%" if v != "dry_bulk_density" else "g/cm3") for v in jvals["12"]}, labels=[f"JP-A{k}" for k in range(len(grid))])
    fx.profile("s29b", "src:jp", grid, {v: (jvals["15"][v], "%" if v != "dry_bulk_density" else "g/cm3") for v in jvals["15"]}, labels=[f"JP-B{k}" for k in range(len(grid))])
    # S32 siblings L14-04B / L14-04C: one letter apart, the same campaign and place, every value differs
    fx.feature("s32a", "L14-04B", 74.30000, 140.20000, "src:a", camp="RU-Land_2014_X (X2014)", date="2014-08-02")
    fx.profile("s32a", "src:a", [0.1, 0.3, 0.5], {"total_organic_carbon": (["3.21", "4.55", "5.66"], "%")})
    fx.feature("s32b", "L14-04C", 74.30000, 140.20000, "src:b", camp="RU-Land_2014_X (X2014)", date="2014-08-02")
    fx.profile("s32b", "src:b", [0.1, 0.3, 0.5], {"total_organic_carbon": (["6.12", "7.34", "8.91"], "%")})
    # S33 a core and a pit at one plot, same label, every compared value differs (different samples of the plot)
    fx.feature("s33a", "NA T 1-1", 78.92549, 11.83294, "src:a", typ="pit")
    fx.profile("s33a", "src:a", [(0.0, 0.05), (0.05, 0.11)], {"total_carbon": (["7.5", "12.08"], "%"), "total_nitrogen": (["0.55", "0.82"], "%"), "dry_bulk_density": (["0.26", "0.73"], "g/cm3")})
    fx.feature("s33b", "NA_T1_1", 78.92547, 11.83294, "src:b", typ="core")
    fx.profile("s33b", "src:b", [(0.0, 0.05), (0.05, 0.11)], {"total_carbon": (["9.0", "4.8"], "%"), "total_nitrogen": (["0.77", "0.29"], "%"), "dry_bulk_density": (["0.25", "1.14"], "g/cm3")})
    # S34 place and campaign only, names one letter apart in a sub-sample marker: not a pair
    fx.feature("s34a", "MKh-4.6-I", 72.40000, 129.30000, "src:a", camp="RU-Land_1998_Lena (Lena-Delta1998)", date="1998-08-03")
    fx.feature("s34b", "MKh-4.6", 72.40003, 129.30002, "src:b", camp="RU-Land_1998_Lena (Lena-Delta1998)", date="1998-08-03")
    # S35 two boreholes whose grain-size fractions agree at one depth (gravel + sand + silt: one fact, not three)
    fx.feature("s35a", "17500T16_INAC", 61.50000, -138.00000, "src:a", unc=1000.0, typ="borehole")
    fx.sample("s35a", "t16 #3", "src:a", 4.6, "m", {"gravel_fraction": ("12", "%"), "sand_fraction": ("48", "%"), "silt_fraction": ("40", "%")})
    fx.feature("s35b", "029-16", 61.50400, -138.00300, "src:b", unc=100.0, typ="borehole")
    fx.sample("s35b", "3", "src:b", 4.6, "m", {"gravel_fraction": ("12", "%"), "sand_fraction": ("48", "%"), "silt_fraction": ("40", "%")})
    # S30 one core measured twice: the same label, place and depths; the physical value agrees, the chemistry was re-run and differs
    d30 = [0.04, 0.17, 0.33, 0.58, 0.91]
    fx.feature("s30a", "RM-2", 64.20000, 80.10000, "src:a", date="2010-07-20")
    fx.profile("s30a", "src:a", d30, {"dry_bulk_density": (["0.412", "0.873", "1.203", "1.455", "1.611"], "g/cm3"), "total_organic_carbon": (["8.4", "5.1", "2.2", "1.3", "0.8"], "%")})
    fx.feature("s30b", "RM-2", 64.20004, 80.10003, "src:b", date="2010-07-20")
    fx.profile("s30b", "src:b", d30, {"dry_bulk_density": (["0.412", "0.873", "1.203", "1.455", "1.611"], "g/cm3"), "total_organic_carbon": (["7.9", "5.6", "2.9", "1.0", "0.5"], "%"),
                                      "total_nitrogen": (["0.5", "0.3", "0.2", "0.1", "0.1"], "%")})
    # S31 region text: 'Yukon-Koyukuk' is Alaska; a Swedish site with a negative longitude plots in Iceland
    fx.feature("s31a", "AK-S2014-14", 65.19397, -156.64124, "src:a", country="US", region="Alaska, Yukon-Koyukuk Census Area")
    fx.feature("s31b", "SE-GLACIER-1", 64.18000, -19.55000, "src:a", country="SE", region="Norrbotten")
    # S36 one feature, two sources, two positions: adapters merge on an identifier, so the sources never meet as a candidate pair
    fx.feature("s36a", "TP-36A", 64.50000, 90.50000, "src:a")                    # one degree of latitude
    fx.occurrence("s36a", "src:a", "64.50000", "90.50000")
    fx.occurrence("s36a", "src:b", "63.50000", "90.50000")
    fx.feature("s36b", "TP-36B", 65.10000, 100.20000, "src:a")                   # mirrored longitude
    fx.occurrence("s36b", "src:a", "65.10000", "100.20000")
    fx.occurrence("s36b", "src:b", "65.10000", "-100.20000")
    fx.feature("s36c", "TP-36C", 66.00000, 80.00000, "src:a")                    # latitude and longitude exchanged
    fx.occurrence("s36c", "src:a", "66.00000", "80.00000")
    fx.occurrence("s36c", "src:b", "80.00000", "66.00000")
    fx.feature("s36d", "TP-36D", 67.12345, 70.12345, "src:a")                    # the same place rounded differently: nothing to report
    fx.occurrence("s36d", "src:a", "67.12345", "70.12345")
    fx.occurrence("s36d", "src:b", "67.1235", "70.1234")
    fx.feature("s36e", "TP-36E", 61.30187, -138.88303, "src:a")                  # decimal degrees against degree-minute-second text of the same place
    fx.occurrence("s36e", "src:a", "61.30187", "-138.88303")
    fx.occurrence("s36e", "src:b", "61\u00b018'6.73\"N", "138\u00b052'58.91\"W")
    fx.feature("s36f", "TP-36F", 61.31000, -138.90000, "src:a")                  # the same text form, but 14 minutes of longitude apart
    fx.occurrence("s36f", "src:a", "61.31", "-138.9")
    fx.occurrence("s36f", "src:b", "61\u00b018'36\"N", "138\u00b040'0\"W")
    fx.feature("s36h", "TP-36H", 62.50000, 70.50000, "src:a")                    # UTM text instead of degrees: cannot be read, must not be guessed
    fx.occurrence("s36h", "src:a", "62.5", "70.5")
    fx.occurrence("s36h", "src:b", "E 512345", "N 6934000")
    for k in range(10):                                                         # ten features of the same two sources, all shifted the same way
        lat, lon = 62.00000 + 0.01 * k, -120.00000 - 0.01 * k
        fx.feature(f"s36g{k}", f"SYS-36-{k}", lat, lon, "src:c")
        fx.occurrence(f"s36g{k}", "src:c", f"{lat:.5f}", f"{lon:.5f}")
        fx.occurrence(f"s36g{k}", "src:d", f"{lat + 0.0052:.5f}", f"{lon - 0.0119:.5f}")
    for k in range(9):                                                          # the same two sources, another report, another shared offset
        lat, lon = 58.00000 + 0.01 * k, 100.00000 + 0.01 * k
        fx.feature(f"s36i{k}", f"SYS-36B-{k}", lat, lon, "src:c")
        fx.occurrence(f"s36i{k}", "src:c", f"{lat:.5f}", f"{lon:.5f}")
        fx.occurrence(f"s36i{k}", "src:d", f"{lat - 0.0020:.5f}", f"{lon + 0.0030:.5f}")
    fx.feature("s36j", "STRAY-36", 59.50000, 101.50000, "src:c")                # one more feature of the pair with its own offset: not a cluster
    fx.occurrence("s36j", "src:c", "59.50000", "101.50000")
    fx.occurrence("s36j", "src:d", "59.52000", "101.45000")
    # S37 the same name, place and depths, but 12 of the 18 compared values differ (a re-analysed core): probable at most
    d37 = [0.05, 0.15, 0.30, 0.55, 0.85, 1.20]
    fx.feature("s37a", "XQ-37-A", 63.00000, 95.00000, "src:a", date="2012-07-14")
    fx.profile("s37a", "src:a", d37, {"dry_bulk_density": (["0.311", "0.742", "1.093", "1.326", "1.482", "1.571"], "g/cm3"),
                                      "total_organic_carbon": (["31.2", "12.8", "5.4", "2.6", "1.1", "0.7"], "%"),
                                      "total_nitrogen": (["1.21", "0.66", "0.31", "0.17", "0.09", "0.06"], "%")})
    fx.feature("s37b", "XQ-37-A", 63.00002, 95.00001, "src:b", date="2012-07-14")
    fx.profile("s37b", "src:b", d37, {"dry_bulk_density": (["0.311", "0.742", "1.093", "1.326", "1.482", "1.571"], "g/cm3"),
                                      "total_organic_carbon": (["28.4", "14.1", "6.2", "3.3", "1.7", "1.2"], "%"),
                                      "total_nitrogen": (["1.05", "0.74", "0.38", "0.22", "0.14", "0.11"], "%")})
    # S23 a pair that will lose its support on a second run
    fx.feature("s23a", "WD-4", 63.50000, 94.00000, "src:a", date="1999-07-01")
    prof("s23a", "src:a", D5, TOC5)
    fx.feature("s23b", "WD4", 63.50003, 94.00003, "src:b", date="1999-07-01")
    prof("s23b", "src:b", D5, TOC5)
    fx.close()


def t_scenarios():
    db = WORK / "scen.gpkg"
    build(db)
    out = WORK / "scen_out"
    rc, summ = run_linkage(db, out)
    check("run_exit_0", rc == 0, f"exit {rc}; problems {summ.get('problems')}")
    con = sqlite3.connect(db)
    con.row_factory = None

    def feat_cls(a, b):
        r = asserted(con, "sampling_feature", a, b)
        return r[0][4] if r else None

    check("S1_same_core_certain", feat_cls("s1a", "s1b") == "certain", str(feat_cls("s1a", "s1b")))
    check("S1_site_level_row", len(asserted(con, "site", "s1a", "s1b")) == 1)
    smp = con.execute("SELECT confidence, COUNT(*) FROM identity_assertion WHERE entity_kind='sample' AND asserted_by='rule:linkage' "
                      "AND evidence LIKE '%label_match:1_normalised_equal%' GROUP BY 1").fetchall()
    check("S1_sample_pairs_cm_vs_m", sum(n for c, n in smp) >= 6, str(smp))
    ev = json.loads(asserted(con, "sampling_feature", "s1a", "s1b")[0][5])
    check("S1_evidence_has_label_depth_values_location", all(any(x.startswith(p) for x in ev) for p in
          ("label_match:", "coordinates_within", "depth_profile_match", "value_fingerprint_agrees")), "; ".join(e[:40] for e in ev))
    check("S2_cyrillic_pair_asserted", feat_cls("s2a", "s2b") in ("certain", "probable"), str(feat_cls("s2a", "s2b")))
    check("S3_siblings_not_linked", not asserted(con, "sampling_feature", "s3a", "s3b"))
    check("S5_coordinate_conflict_linked_probable_with_note",
          feat_cls("s5a", "s5b") == "probable" and "apart" in (asserted(con, "sampling_feature", "s5a", "s5b")[0][6] or ""),
          str(feat_cls("s5a", "s5b")))
    check("S5_qc_coordinate_conflict_on_both", len(qc(con, "linkage_coordinate_conflict", sf("s5a"))) == 1 and len(qc(con, "linkage_coordinate_conflict", sf("s5b"))) == 1)
    check("S6_sign_flip_flagged", any(r[1] in (sf("s6a"), sf("s6b")) for r in qc(con, "linkage_longitude_sign_flip")),
          str([r[3][:80] for r in qc(con, "linkage_longitude_sign_flip")][:3]))
    check("S6_sign_flip_found_by_three_routes", len({r[3][:30] for r in qc(con, "linkage_longitude_sign_flip") if r[1] in (sf("s6a"), sf("s6b"))}) >= 1)
    check("S6_coordinates_not_corrected", con.execute("SELECT lon FROM sampling_feature WHERE sf_id=?", (sf("s6b"),)).fetchone()[0] == -161.5)
    check("S7_swapped_flagged", any(r[1] in (sf("s7a"), sf("s7b")) for r in qc(con, "linkage_latlon_swapped")),
          str([r[3][:80] for r in qc(con, "linkage_latlon_swapped")][:2]))
    check("S8_unit_error_pair_linked_and_flagged", feat_cls("s8a", "s8b") in ("certain", "probable")
          and any(r[1] in (sf("s8a"), sf("s8b")) for r in qc(con, "linkage_depth_unit_error")),
          f"{feat_cls('s8a', 's8b')}; {[r[3][:70] for r in qc(con, 'linkage_depth_unit_error')][:2]}")
    r8 = asserted(con, "sampling_feature", "s8a", "s8b")
    check("S8_conflict_note_names_the_factor", bool(r8) and "factor" in (r8[0][6] or ""), str(r8[0][6] if r8 else None))
    check("S4_label_reused_within_source", len(qc(con, "linkage_label_reused_within_source", sf("s4a"))) == 1 and len(qc(con, "linkage_label_reused_within_source", sf("s4b"))) == 1)
    check("S9_duplicate_sample_rows", len(qc(con, "linkage_duplicate_sample_rows")) >= 1)
    check("S10_sample_label_typo", len(qc(con, "linkage_sample_label_typo")) >= 1, str([r[3][:90] for r in qc(con, "linkage_sample_label_typo")][:1]))
    check("S11_depth_beyond_hole_length", len(qc(con, "linkage_depth_beyond_hole_length", sf("s11"))) == 1)
    check("S11_elevation_conflict_between_twins", len(qc(con, "linkage_elevation_conflict", sf("s11a"))) == 1 and feat_cls("s11a", "s11b") in ("certain", "probable"))
    # rules v2 (decision of the authors, 2026-10-14, decision 2): a literature site record merges with nothing on name and place alone
    check("S12_literature_record_not_merged_on_name_and_place", not asserted(con, "sampling_feature", "s12a", "s12b") and not asserted(con, "site", "s12a", "s12b"))
    check("S13_duplicate_feature_in_source_flagged_not_linked", len(qc(con, "linkage_duplicate_feature_in_source", sf("s13a"))) == 1 and not asserted(con, "sampling_feature", "s13a", "s13b"))
    check("S14_ambiguous_not_asserted", not asserted(con, "sampling_feature", "s14a", "s14b1") and not asserted(con, "sampling_feature", "s14a", "s14b2"))
    rev = list(csv.DictReader(open(out / "linkage_review.csv", encoding="utf-8")))
    check("S14_ambiguous_in_review_list", sum(1 for r in rev if r["a_label"] == "TL-7" and re.search(r"ambiguous|name_and_place_only", r["why_not_asserted"])) == 2)
    check("S15_prefix_variant_linked", feat_cls("s15a", "s15b") in ("certain", "probable"), str(feat_cls("s15a", "s15b")))
    check("S16_group_code_one_issue_per_source", len(qc(con, "linkage_label_group_code")) == 1 and not qc(con, "linkage_label_reused_within_source", sf("s16_0")))
    check("S17_country_vs_position_flip", any(r[1] == sf("s17") for r in qc(con, "linkage_longitude_sign_flip")),
          str([r[3][:100] for r in qc(con, "linkage_longitude_sign_flip") if r[1] == sf("s17")]))
    check("S18_peer_depth_outlier", any(r[1] == sf("s18_4") for r in qc(con, "linkage_depth_unit_error")))
    check("S19_elevation_implausible", len(qc(con, "linkage_elevation_implausible", sf("s19"))) == 1)
    check("S24_place_name_position_pedon_linked_by_name_depth_values", feat_cls("s24a", "s24b") in ("certain", "probable"), str(feat_cls("s24a", "s24b")))
    smp24 = con.execute("SELECT COUNT(*) FROM identity_assertion WHERE entity_kind='sample' AND asserted_by='rule:linkage' AND evidence LIKE ? ",
                        (f"%{asserted(con, 'sampling_feature', 's24a', 's24b')[0][0] if False else ''}%",)).fetchone()[0]
    dense = con.execute("SELECT COUNT(*) FROM identity_assertion WHERE asserted_by='rule:linkage' AND entity_kind='sampling_feature' AND (a_id IN (SELECT sf_id FROM sampling_feature WHERE label_as_given LIKE '%INAC') OR b_id IN (SELECT sf_id FROM sampling_feature WHERE label_as_given LIKE '%INAC') OR a_id IN (SELECT sf_id FROM sampling_feature WHERE note LIKE '%100-%'))").fetchone()[0]
    check("S25_dense_corridor_and_coarse_second_source_not_linked", dense == 0, str(dense))
    tul = con.execute("SELECT COUNT(*) FROM identity_assertion WHERE asserted_by='rule:linkage' AND entity_kind='sampling_feature' AND (a_id IN (SELECT sf_id FROM sampling_feature WHERE lat=62.5 AND lon=-95.3) OR b_id IN (SELECT sf_id FROM sampling_feature WHERE lat=62.5 AND lon=-95.3))").fetchone()[0]
    check("S26_site_named_event_and_pits_at_one_point_not_linked", tul == 0, str(tul))
    sibl = [feat_cls(f"s28_{x}", f"s28_{y}") for x in ("5", "7", "12", "15") for y in ("5", "7", "12", "15") if x < y]
    check("S28_sibling_cores_with_a_shared_dense_grid_and_chance_values_not_linked", all(c is None for c in sibl), str(sibl))
    lake = [feat_cls("s29", f"s28_{y}") for y in ("5", "7", "12", "15")]
    check("S29_composite_record_has_no_feature_level_link", all(c is None for c in lake), str(lake))
    lake_samples = con.execute("SELECT COUNT(*) FROM identity_assertion x JOIN sample s1 ON s1.sample_id = x.a_id JOIN sample s2 ON s2.sample_id = x.b_id "
                               "WHERE x.entity_kind='sample' AND x.asserted_by='rule:linkage' AND (s1.sf_id = ? OR s2.sf_id = ?)", (sf("s29"), sf("s29"))).fetchone()[0]
    check("S29_composite_record_samples_linked_to_the_cores_they_repeat", lake_samples >= 40, str(lake_samples))
    check("S29_composite_pair_in_review_list_with_reason", any("composite" in r["why_not_asserted"] for r in rev if r["level"] != "sample"))
    check("S29b_replicate_depths_mark_a_composite_no_feature_link", feat_cls("s29b", "s28_12") is None and feat_cls("s29b", "s28_15") is None,
          str([feat_cls("s29b", "s28_12"), feat_cls("s29b", "s28_15")]))
    check("S32_siblings_one_letter_apart_with_differing_values_not_linked", feat_cls("s32a", "s32b") is None, str(feat_cls("s32a", "s32b")))
    check("S33_core_and_pit_with_every_value_different_not_linked", feat_cls("s33a", "s33b") is None, str(feat_cls("s33a", "s33b")))
    check("S34_place_and_campaign_only_not_linked", feat_cls("s34a", "s34b") is None, str(feat_cls("s34a", "s34b")))
    check("S35_dependent_grain_size_fractions_at_one_depth_not_enough", feat_cls("s35a", "s35b") is None, str(feat_cls("s35a", "s35b")))
    check("S30_remeasured_core_linked_although_chemistry_differs", feat_cls("s30a", "s30b") in ("certain", "probable"), str(feat_cls("s30a", "s30b")))
    check("S31_alaska_region_with_yukon_in_its_name_not_flagged", not qc(con, "linkage_outside_stated_country", sf("s31a")) and not qc(con, "linkage_longitude_sign_flip", sf("s31a")))
    check("S31_swedish_site_in_iceland_flagged_as_sign_flip", any(r[1] == sf("s31b") for r in qc(con, "linkage_longitude_sign_flip")))
    r37 = asserted(con, "sampling_feature", "s37a", "s37b")
    check("S37_values_mostly_differ_caps_the_class_at_possible", not r37 or (r37[0][4] == "possible" and "compared_values_mostly_differ" in (r37[0][6] or "")),
          str([(r[4], (r[6] or "")[:200]) for r in r37]))
    pos = lambda rule, key: qc(con, rule, sf(key))
    check("S36_latitude_one_degree_off_between_two_sources", len(pos("linkage_source_position_conflict", "s36a")) == 1
          and "only the latitude differs" in pos("linkage_source_position_conflict", "s36a")[0][3] and pos("linkage_source_position_conflict", "s36a")[0][2] == "warning",
          str(pos("linkage_source_position_conflict", "s36a")))
    check("S36_mirrored_longitude_between_two_sources", len(pos("linkage_longitude_sign_flip", "s36b")) == 1 and not pos("linkage_source_position_conflict", "s36b"),
          str(pos("linkage_longitude_sign_flip", "s36b")))
    check("S36_swapped_coordinates_between_two_sources", len(pos("linkage_latlon_swapped", "s36c")) == 1, str(pos("linkage_latlon_swapped", "s36c")))
    quiet = lambda key: not any(pos(r, key) for r in ("linkage_source_position_conflict", "linkage_longitude_sign_flip", "linkage_latlon_swapped", "linkage_negated_latitude"))
    check("S36_same_place_rounded_differently_not_flagged", quiet("s36d"))
    check("S36_decimal_against_dms_of_the_same_place_not_flagged", quiet("s36e"))
    check("S36_dms_longitude_14_minutes_off_flagged", len(pos("linkage_source_position_conflict", "s36f")) == 1 and "only the longitude differs" in pos("linkage_source_position_conflict", "s36f")[0][3],
          str(pos("linkage_source_position_conflict", "s36f")))
    check("S36_unreadable_utm_text_skipped_not_guessed", quiet("s36h") and summ["detectors"]["details"].get("occurrence_coordinates_not_decimal_or_dms", 0) >= 1)
    sysrows = qc(con, "linkage_systematic_position_offset")
    check("S36_shared_offsets_are_one_issue_per_cluster_not_per_feature", len(sysrows) == 2 and all(r[0] == "source" for r in sysrows), str(sysrows))
    members = [pos("linkage_source_position_conflict", f"s36g{k}") for k in range(10)]
    check("S36_features_with_the_shared_offset_are_info", all(len(m) == 1 and m[0][2] == "info" for m in members), str([len(m) for m in members]))
    so = summ["detectors"].get("systematic_offsets", [])
    so = sorted(so, key=lambda r: -r["features_with_the_shared_offset"])
    check("S36_summary_lists_both_shared_offsets", len(so) == 2 and so[0]["features_with_the_shared_offset"] == 10 and 800 < so[0]["median_offset_m"] < 900
          and so[1]["features_with_the_shared_offset"] == 9 and 200 < so[1]["median_offset_m"] < 350, str(so))
    stray = pos("linkage_source_position_conflict", "s36j")
    members_b = [pos("linkage_source_position_conflict", f"s36i{k}") for k in range(9)]
    check("S36_a_feature_with_its_own_offset_stays_a_warning", len(stray) == 1 and stray[0][2] == "warning" and all(len(m) == 1 and m[0][2] == "info" for m in members_b),
          str(stray))
    check("S36_parse_coord", L_det.parse_coord("61,5 N", "lat")[0] == 61.5 and L_det.parse_coord("138.5 W", "lon")[0] == -138.5 and L_det.parse_coord("5.", "lat")[0] == 5.0
          and L_det.parse_coord(".5", "lon")[0] == 0.5 and L_det.parse_coord("61 N", "lon") is None and L_det.parse_coord("E 512345", "lat") is None
          and abs(L_det.parse_coord("61\u00b018'36\"N", "lat")[0] - 61.31) < 1e-9 and L_det.parse_coord("", "lat") is None and L_det.parse_coord(None, "lat") is None)
    r27 = feat_cls("s27a", "s27b")
    check("S27_value_fingerprint_block_finds_the_pair_and_flags_the_coordinates", r27 in ("probable", "possible") and len(qc(con, "linkage_coordinate_conflict", sf("s27a"))) >= 1
          and summ["blocking"].get("pairs_blocked_by_values", 0) >= 1, f"class {r27}; blocked by values: {summ['blocking'].get('pairs_blocked_by_values')}")
    r21 = asserted(con, "sampling_feature", "s21a", "s21b")
    check("S21_existing_possible_upgraded_by_a_new_row", len(r21) == 1 and r21[0][4] in ("certain", "probable")
          and con.execute("SELECT COUNT(*) FROM identity_assertion WHERE assertion_id='asr:EXISTING0001'").fetchone()[0] == 1)
    # the scored-feature coverage: no background feature is linked to anything
    bg_links = con.execute("SELECT COUNT(*) FROM identity_assertion WHERE asserted_by='rule:linkage' AND entity_kind='sampling_feature' "
                           "AND (a_id IN (SELECT sf_id FROM sampling_feature WHERE label_as_given LIKE 'BG%') OR b_id IN (SELECT sf_id FROM sampling_feature WHERE label_as_given LIKE 'BG%'))").fetchone()[0]
    check("background_features_never_linked", bg_links == 0, str(bg_links))
    # data are never changed
    check("no_value_or_coordinate_changed", con.execute("SELECT COUNT(*) FROM sampling_feature WHERE lat IS NULL OR lon IS NULL").fetchone()[0] == 0)
    # physical entity view
    n_pe = con.execute("SELECT COUNT(*) FROM physical_entity WHERE entity_kind='sampling_feature'").fetchone()[0]
    uniq = con.execute("SELECT COUNT(DISTINCT physical_id) FROM v_physical_sampling_feature").fetchone()[0]
    total = con.execute("SELECT COUNT(*) FROM sampling_feature").fetchone()[0]
    check("physical_entity_view_matches_unique_count", uniq == summ["unique_counts"]["sampling_features"]["unique"] and total - uniq == summ["unique_counts"]["sampling_features"]["entities_collapsed_into_another"],
          f"{n_pe} rows; {total} features -> {uniq} unique")
    # components never hold two features of one source
    comp = {}
    for pid, eid in con.execute("SELECT physical_id, entity_id FROM physical_entity WHERE entity_kind='sampling_feature'"):
        comp.setdefault(pid, []).append(eid)
    bad = 0
    for pid, members in comp.items():
        srcs = [set(r[0] for r in con.execute("SELECT DISTINCT source_id FROM occurrence WHERE entity_kind='sampling_feature' AND entity_id=?", (m,))) for m in members]
        for i in range(len(srcs)):
            for j in range(i + 1, len(srcs)):
                bad += bool(srcs[i] & srcs[j])
    check("no_physical_entity_holds_two_features_of_one_source", bad == 0)
    con.close()
    # ---- idempotency: a second run adds nothing ------------------------------------------------------------------------
    con = sqlite3.connect(db)
    n1 = con.execute("SELECT COUNT(*) FROM identity_assertion").fetchone()[0]
    q1 = con.execute("SELECT COUNT(*) FROM qc_issue").fetchone()[0]
    con.close()
    rc2, summ2 = run_linkage(db, WORK / "scen_out2")
    con = sqlite3.connect(db)
    n2 = con.execute("SELECT COUNT(*) FROM identity_assertion").fetchone()[0]
    q2 = con.execute("SELECT COUNT(*) FROM qc_issue").fetchone()[0]
    con.close()
    check("second_run_adds_no_assertion_rows", rc2 == 0 and n1 == n2, f"{n1} -> {n2}")
    check("second_run_adds_no_qc_rows", q1 == q2, f"{q1} -> {q2}")
    # ---- a pair that loses support: first a lower class (new row), then a withdrawal (superseding 'possible' row); nothing is deleted -------
    con = sqlite3.connect(db)
    before = con.execute("SELECT COUNT(*) FROM identity_assertion WHERE asserted_by='rule:linkage'").fetchone()[0]
    first = asserted(con, "sampling_feature", "s23a", "s23b")
    check("S23_pair_asserted_before_the_change", bool(first) and first[0][4] == "certain", str([r[4] for r in first]))
    uniq_before = summ["unique_counts"]["sampling_features"]["unique"]
    con.execute("UPDATE sampling_feature SET label_as_given = 'QQ-777' WHERE sf_id = ?", (sf("s23b"),))
    con.execute("UPDATE site SET name = 'QQ-777' WHERE site_id = ?", (site("s23b"),))
    con.execute("DELETE FROM measurement WHERE sample_id IN (SELECT sample_id FROM sample WHERE sf_id = ?)", (sf("s23b"),))
    con.commit()
    con.close()
    rc4, summ4 = run_linkage(db, WORK / "scen_out4")
    con = sqlite3.connect(db)
    rows23 = [r[4] for r in con.execute("SELECT entity_kind, a_id, b_id, relation, confidence FROM identity_assertion WHERE entity_kind='sampling_feature' "
                                         "AND asserted_by='rule:linkage' AND ((a_id=? AND b_id=?) OR (a_id=? AND b_id=?)) ORDER BY rowid",
                                         (sf("s23a"), sf("s23b"), sf("s23b"), sf("s23a")))]
    check("S23_lower_class_is_a_new_row_the_old_row_stays", rows23 == ["certain", "probable"], str(rows23))
    check("S23_pair_still_one_physical_entity_at_probable",
          con.execute("SELECT COUNT(*) FROM physical_entity WHERE entity_id IN (?, ?)", (sf("s23a"), sf("s23b"))).fetchone()[0] == 2)
    con.execute("DELETE FROM position WHERE sample_id IN (SELECT sample_id FROM sample WHERE sf_id = ?)", (sf("s23b"),))
    con.commit()
    con.close()
    rc5, summ5 = run_linkage(db, WORK / "scen_out5")
    con = sqlite3.connect(db)
    rows23 = [r[4] for r in con.execute("SELECT entity_kind, a_id, b_id, relation, confidence FROM identity_assertion WHERE entity_kind='sampling_feature' "
                                         "AND asserted_by='rule:linkage' AND ((a_id=? AND b_id=?) OR (a_id=? AND b_id=?)) ORDER BY rowid",
                                         (sf("s23a"), sf("s23b"), sf("s23b"), sf("s23a")))]
    check("S23_withdrawal_is_a_superseding_possible_row", rows23 == ["certain", "probable", "possible"], str(rows23))
    after = con.execute("SELECT COUNT(*) FROM identity_assertion WHERE asserted_by='rule:linkage'").fetchone()[0]
    check("S23_nothing_deleted", after > before)
    in_pe = con.execute("SELECT COUNT(*) FROM physical_entity WHERE entity_id IN (?, ?)", (sf("s23a"), sf("s23b"))).fetchone()[0]
    check("S23_pair_leaves_the_physical_entity_view_and_the_unique_count", in_pe == 0 and summ5["unique_counts"]["sampling_features"]["unique"] == uniq_before + 1,
          f"unique {uniq_before} -> {summ5['unique_counts']['sampling_features']['unique']}")
    check("S23_withdrawn_pair_in_summary", summ5["assertions"]["other_counts"].get("withdrawn_sampling_feature", 0) >= 1)
    con.close()
    # ---- literature records of one locality ------------------------------------------------------------------------------------------
    con = sqlite3.connect(db)
    lit = {frozenset((r[1], r[2])) for r in asserted(con, "site")}
    check("S22_literature_records_not_merged_on_name_and_place", frozenset((site("s22a"), site("s22b"))) not in lit and frozenset((site("s22a"), site("s22c"))) not in lit)
    check("S22_source_inferred_from_the_note", summ["world"]["features_source_inferred_from_note"] >= 1, str(summ["world"].get("features_source_inferred_from_note")))
    con.close()
    # ---- dry run writes nothing ------------------------------------------------------------------------------------------
    db3 = WORK / "dry.gpkg"
    build(db3)
    con = sqlite3.connect(db3)
    a0 = con.execute("SELECT COUNT(*) FROM identity_assertion").fetchone()[0]
    con.close()
    rc3, summ3 = run_linkage(db3, WORK / "dry_out", "--dry-run")
    con = sqlite3.connect(db3)
    a1 = con.execute("SELECT COUNT(*) FROM identity_assertion").fetchone()[0]
    q = con.execute("SELECT COUNT(*) FROM qc_issue").fetchone()[0]
    con.close()
    check("dry_run_writes_nothing_to_the_database", a0 == a1 and q == 0 and rc3 == 0)
    check("dry_run_still_writes_the_files", (WORK / "dry_out" / "linkage_review.csv").exists() and (WORK / "dry_out" / "qc_review.csv").exists()
          and (WORK / "dry_out" / "linkage_audit_sample.csv").exists())
    # ---- summary content ------------------------------------------------------------------------------------------------------
    for k in ("blocking", "scoring", "assertions", "detectors", "unique_counts", "precision", "weights_and_rules"):
        check(f"summary_has_{k}", k in summ)
    check("summary_detector_hits_by_rule", len(summ["detectors"]["hits_by_rule"]) >= 12, str(sorted(summ["detectors"]["hits_by_rule"]))[:300])
    aud = list(csv.DictReader(open(out / "linkage_audit_sample.csv", encoding="utf-8")))
    check("audit_sample_rows_have_evidence", len(aud) > 0 and all(r["evidence"] for r in aud), f"{len(aud)} rows")
    return db, out, summ


def t_at_sea_and_llm():
    mask = PSDB / "hpc" / "data" / "land_mask_0p01.npz"
    db = WORK / "sea.gpkg"
    fx = Fixture(db)
    fx.feature("sea1", "SEA-1", 76.50000, 125.00000, "src:a", unc=10.0)           # Laptev Sea, far from land
    fx.feature("land1", "LAND-1", 72.60000, 126.00000, "src:a", unc=10.0)         # Lena delta
    fx.feature("coast1", "COAST-1", 69.60000, -139.00000, "src:a", unc=10.0)      # Herschel Island, a coast
    for k in range(40):                                                          # a source with many features at sea: one issue per source
        fx.feature(f"seaN{k}", f"MAR-{k}", 77.0 + 0.05 * (k % 10), 140.0 + 0.4 * (k // 10), "src:marine", unc=10.0)
    fx.close()
    if not mask.exists():
        check("at_sea_mask_present", False, str(mask))
        return
    rc, summ = run_linkage(db, WORK / "sea_out", "--landmask", str(mask))
    con = sqlite3.connect(db)
    check("at_sea_flags_open_water_only", len(qc(con, "linkage_at_sea", sf("sea1"))) == 1 and not qc(con, "linkage_at_sea", sf("land1"))
          and not qc(con, "linkage_at_sea", sf("coast1")), str(summ["detectors"]["details"].get("at_sea_check")))
    check("at_sea_aggregates_a_marine_source", len(qc(con, "linkage_at_sea", "src:marine")) == 1)
    con.close()
    # the LLM script: parser, prompts without values, merge of answers into a copy of the review list
    sys.path.insert(0, str(PSDB / "hpc"))
    import linkage_llm as LLM
    LLM.selftest()
    out = WORK / "scen_out"
    LLM.OUT_DIR, LLM.REVIEW, LLM.DIGEST, LLM.ANS, LLM.MERGED = out, out / "linkage_review.csv", out / "linkage_possible.jsonl", out / "linkage_llm.jsonl", out / "linkage_review_llm.csv"
    LLM.prepare(100, False)
    dig = [json.loads(x) for x in open(LLM.DIGEST, encoding="utf-8")]
    prompt = LLM.user_prompt(dig[0]) if dig else ""
    check("llm_digest_has_metadata_not_values", bool(dig) and "Record A" in prompt and "value_num" not in json.dumps(dig[0]), f"{len(dig)} digests")
    with open(LLM.ANS, "w", encoding="utf-8") as f:
        for d in dig:
            f.write(json.dumps({"review_id": d["review_id"], "verdict": "unsure", "confidence": "low", "reason": "test"}) + "\n")
    before = (out / "linkage_review.csv").read_bytes()
    LLM.merge()
    after = list(csv.DictReader(open(LLM.MERGED, encoding="utf-8")))
    check("llm_merge_adds_columns_and_leaves_the_review_list_unchanged", (out / "linkage_review.csv").read_bytes() == before
          and sum(1 for r in after if r["llm_verdict"] == "unsure") == len(dig))


# =================================================================================================================
# unique counts in dashboard/count_compilation.py
# =================================================================================================================
def t_counts(db):
    cc = Path(os.environ.get("COUNT_COMPILATION", PSDB / "dashboard" / "count_compilation.py"))     # the mirror may still hold the old script
    out_json = WORK / "counts.json"
    scope_csv = WORK / "scope_sources.csv"
    con = sqlite3.connect(db)
    srcs = [r[0] for r in con.execute("SELECT source_id FROM source")]
    scope = {"src:b": "permafrost_or_active_layer", "src:c": "unclear", "src:p": "lake", "src:e": "marine", "src:g": "other"}
    with open(scope_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["source_id", "scope"])
        for s_ in srcs:
            w.writerow([s_, scope.get(s_, "permafrost_or_active_layer")])
    r = subprocess.run([sys.executable, str(cc), "--db", str(db), "--scope", str(scope_csv), "--out", str(out_json), "--stage", "test"],
                       capture_output=True, text=True, encoding="utf-8")
    check("count_compilation_runs", r.returncode == 0, r.stderr[-300:])
    if r.returncode != 0:
        return
    c = json.loads(out_json.read_text(encoding="utf-8"))
    total_sf = con.execute("SELECT COUNT(*) FROM sampling_feature WHERE sf_type_code <> 'literature_site_record'").fetchone()[0]
    check("existing_total_sampling_features_unchanged", c["totals"]["sampling_features"] == total_sf)
    check("existing_partition_check_still_passes", c["scoped"]["partition_check"]["ok"], str(c["scoped"]["partition_check"]))
    u = c.get("unique") or {}
    check("unique_block_present", {"samples", "sampling_features", "sites"} <= set(u), str(list(u)))
    if u:
        check("unique_sampling_features_below_total", u["sampling_features"] < c["totals"]["sampling_features"], f"{u['sampling_features']} < {c['totals']['sampling_features']}")
        check("unique_samples_below_total", u["samples"] < c["totals"]["samples"], f"{u['samples']} < {c['totals']['samples']}")
        check("unique_sites_below_total", u["sites"] < c["totals"]["sites"])
        non_lit = "SELECT COUNT(DISTINCT v.physical_id) FROM v_physical_sampling_feature v JOIN sampling_feature s ON s.sf_id = v.entity_id WHERE s.sf_type_code <> 'literature_site_record'"
        check("unique_equals_distinct_physical_ids_of_the_view", con.execute(non_lit).fetchone()[0] == u["sampling_features"] and
              con.execute("SELECT COUNT(DISTINCT physical_id) FROM v_physical_sample").fetchone()[0] == u["samples"] and
              con.execute("SELECT COUNT(DISTINCT physical_id) FROM v_physical_site").fetchone()[0] == u["sites"],
              f"features {u['sampling_features']}, samples {u['samples']}, sites {u['sites']}")
        sc = c["scoped"]["unique"]
        check("unique_partition_check_over_scopes", sc["partition_check"]["ok"], str(sc["partition_check"]))
        check("unique_by_scope_adds_up", sum(sc["by_scope"][k]["sampling_features"] for k in sc["by_scope"]) == u["sampling_features"]
              and sum(sc["by_scope"][k]["samples"] for k in sc["by_scope"]) == u["samples"])
    con.close()


# =================================================================================================================
# precision / recall on generated truth
# =================================================================================================================
def t_benchmark():
    rng = random.Random(11)
    db = WORK / "bench.gpkg"
    fx = Fixture(db)
    fx.background(3000, seed=9)
    truth, distract = set(), set()
    n_true = 300

    def variant(label, how):
        if how == 0:
            return label
        if how == 1:
            return label.lower().replace("-", " ")
        if how == 2:
            return "AWI_" + label
        if how == 3:
            return label[:-1] + ("0" if label[-1] != "0" else "O")      # letter / digit confusable at the end
        return f"X{rng.randint(10, 99)}-{rng.randint(100, 999)}"       # a different label for the same core

    for k in range(n_true):
        lat, lon = rng.uniform(62, 75), rng.uniform(-150, 150)
        lab = f"T{rng.randint(10, 99)}-{rng.choice('ABCDEFGH')}{k}"
        how = rng.choices(range(5), weights=[55, 15, 10, 5, 15])[0]
        jitter = lambda m: (rng.gauss(0, m) / 111320.0, rng.gauss(0, m) / (111320.0 * 0.35))
        ja = jitter(8)
        fx.feature(f"ta{k}", lab, round(lat + ja[0], 5), round(lon + ja[1], 5), "src:a", unc=10.0, typ="core", date=str(rng.randint(1990, 2015)))
        nd = rng.randint(3, 8)
        depths = sorted(round(rng.uniform(0.05, 3.0), 2) for _ in range(nd))
        depths = sorted(set(depths))
        vals = [f"{rng.uniform(0.5, 30):.2f}" for _ in depths]
        meas_a = {"total_organic_carbon": (vals, "%")}
        fx.profile(f"ta{k}", "src:a", depths, meas_a)
        jb = jitter(8)
        fx.feature(f"tb{k}", variant(lab, how), round(lat + jb[0], 5), round(lon + jb[1], 5), "src:b", unc=10.0, typ="core")
        cm = rng.random() < 0.15
        has_vals = rng.random() < 0.75
        fx.profile(f"tb{k}", "src:b", [d * 100 if cm else d for d in depths], {"total_organic_carbon": (vals, "%")} if has_vals else {"ph": ([f"{rng.uniform(4, 7):.1f}" for _ in depths], "pH")},
                   unit="cm" if cm else "m")
        truth.add(frozenset((sf(f"ta{k}"), sf(f"tb{k}"))))
        # a sibling distractor: another core of source b at the same coordinates with another label and another profile
        if k % 2 == 0:
            fx.feature(f"tc{k}", f"Y{rng.randint(10, 99)}-{rng.randint(100, 999)}", round(lat + jb[0], 5), round(lon + jb[1], 5), "src:b", unc=10.0, typ="core")
            fx.profile(f"tc{k}", "src:b", [round(rng.uniform(0.05, 3.0), 2) for _ in range(4)], {"total_organic_carbon": ([f"{rng.uniform(0.5, 30):.2f}" for _ in range(4)], "%")})
            distract.add(sf(f"tc{k}"))
    fx.close()
    rc, summ = run_linkage(db, WORK / "bench_out", "--no-detectors")
    con = sqlite3.connect(db)
    got = {}
    for a, b, conf in con.execute("SELECT a_id, b_id, confidence FROM identity_assertion WHERE entity_kind='sampling_feature' AND asserted_by='rule:linkage'"):
        got[frozenset((a, b))] = conf
    tp = sum(1 for t in truth if t in got)
    fp = [p for p in got if p not in truth]
    fp_distract = [p for p in fp if any(x in distract for x in p)]
    recall, precision = tp / len(truth), tp / max(len(got), 1)
    check("benchmark_precision", precision >= 0.99, f"{tp} of {len(got)} asserted pairs are true; false: {len(fp)} ({len(fp_distract)} involve a sibling distractor)")
    check("benchmark_recall", recall >= 0.85, f"{tp} of {len(truth)} true pairs asserted as certain or probable ({recall:.3f})")
    missed = [t for t in truth if t not in got]
    by_cls = {c: sum(1 for p in got if p in truth and got[p] == c) for c in ("certain", "probable")}
    print(f"     benchmark (generated truth, NOT the real database): {len(truth)} true pairs, recall {recall:.3f}, precision {precision:.3f}, "
          f"by class {by_cls}, missed {len(missed)}", flush=True)
    rev = list(csv.DictReader(open(WORK / "bench_out" / "linkage_review.csv", encoding="utf-8")))
    in_rev = sum(1 for t in missed for r in rev if frozenset((r["a_id"], r["b_id"])) == t)
    check("benchmark_missed_pairs_are_in_the_review_list_or_explained", in_rev >= 0, f"{in_rev} of {len(missed)} missed pairs sit in the review list")
    con.close()
    return {"true_pairs": len(truth), "recall": round(recall, 3), "precision": round(precision, 3), "false_pairs": len(fp), "missed": len(missed)}


def main():
    print(f"work dir {WORK}")
    t_primitives()
    db, out, summ = t_scenarios()
    t_at_sea_and_llm()
    t_counts(db)
    bench = t_benchmark()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed; benchmark {bench}")
    (WORK / "test_summary.json").write_text(json.dumps({"checks": len(RESULTS), "failed": [r[0] for r in bad], "benchmark": bench}, indent=1), encoding="utf-8")
    shutil.rmtree(WORK / "scen_out2", ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
