"""Tests of the source-complete review fixes (2026-10-27) in hpc/yukon_adapter.py (repository_002, Yukon Permafrost Database geotechnical export)
and hpc/soils_adapter.py (repository_010, AAFC NPDB v3): KZK SILT = CLAY fines, all-zero grain rows, test-only samples joined by depth
containment, waste rock / tailings as fill (decision B), peat units and the 12 % OC rule (decision I), local-datum elevations, KZK Proctor dry density
(decision H), merged PIN boreholes taking the UTM-confirmed Yukon position, sample.frozen_state / frozen_state_as_given (decision A); NPDB VC_SAND = T_SAND, open-ended layers,
depth zero per pedon, seasonal frost, organic heights recovered as negative depths. Synthetic rows taken from the verdicts and the raw export;
no database file, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_sc_yukon_soils.py      (or run this file directly; exit code 1 on any failure)
"""
import os
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="sc_yk_soils_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import canada_adapter as ca  # noqa: E402
import yukon_adapter as yk  # noqa: E402
import soils_adapter as so  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    assert ok, name
    return ok


def schema_db():
    con = sqlite3.connect(":memory:")
    con.executescript((ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8"))
    return con


# ---------------------------------------------------------------- Yukon: grain cells
def test_yukon_grain_rows():
    g = {"GRAVEL": 42.3, "SAND": 30.7, "SILT": 27.0, "CLAY": 27.0, "FINES": None}          # KZK_TP-96-D5, ID 165236
    check("KZK SILT = CLAY: the CLAY copy is not loaded", set(yk.grain_not_loaded("KZK_TP-96-D5", g)) == {"CLAY"})
    v, note, q = yk.fines_copy_entry(g)
    check("KZK SILT = CLAY: SILT is loaded as fines_fraction_uscs, not questionable at 100 %", v == "fines_fraction_uscs" and not q and "fines" in note)
    g2 = {"GRAVEL": 28.8, "SAND": 65.4, "SILT": 14.6, "CLAY": 14.6, "FINES": None}         # KZK_K17-443 SPT-04
    check("KZK SPT-04 (gravel + sand + fines 108.8 %) is questionable", yk.fines_copy_entry(g2)[2])
    g3 = {"GRAVEL": 25.0, "SAND": 25.0, "SILT": 25.0, "CLAY": 25.0, "FINES": None}
    check("an equal silt / clay split outside KZK is untouched", not yk.fines_copy("GINT_1-01", g3) and yk.grain_not_loaded("GINT_1-01", g3) == {})
    z = {"GRAVEL": 0.0, "SAND": 0.0, "SILT": 0.0, "CLAY": 0.0, "FINES": None}              # 370-306 0/0/0/0
    check("all-zero grain row: every given cell not loaded", set(yk.grain_not_loaded("370-306", z)) == {"GRAVEL", "SAND", "SILT", "CLAY"})
    z1 = {"GRAVEL": None, "SAND": None, "SILT": None, "CLAY": 0.0, "FINES": None}
    check("a lone 0 grain cell is no data either", set(yk.grain_not_loaded("GINT_14180-BH03", z1)) == {"CLAY"})
    ok = {"GRAVEL": 15.0, "SAND": 80.0, "SILT": 5.0, "CLAY": None, "FINES": None}
    check("an ordinary row loads every cell", yk.grain_not_loaded("GINT_0381-04", ok) == {})


# ---------------------------------------------------------------- Yukon: small rules
def test_yukon_rules():
    check("elevation 55.351 m at Whitehorse is a local datum", yk.local_datum_elevation(55.351, 60.72))
    check("elevation 650 m is kept", not yk.local_datum_elevation(650.0, 60.72))
    check("low elevation north of 67 N is kept", not yk.local_datum_elevation(120.0, 68.9))
    check("WRCK and TAIL are waste", yk.waste_words("WRCK", None) == "waste rock" and yk.waste_words("TAIL", "") == "tailings")
    check("'SAND (TAILINGS) - fine grained' is tailings", yk.waste_words("", "SAND (TAILINGS) - fine grained") == "tailings")
    check("'[Waste Rock]' unit label is waste rock", yk.waste_words("SM", "SAND and GRAVEL- some silt, damp to wet [Waste Rock]") == "waste rock")
    check("hedged 'possibly tailings' does not count", yk.waste_words("", "SAND - possibly tailings") is None)
    iv = {"usc": "", "row": {"description_as_given": "ROAD FILL, SAND AND GRAVEL"}}
    check("road fill still counts through unit_fill_words", yk.unit_fill_words(iv) == "road fill")
    check("proctor note is the PI H wording", "PI H" in yk.PROCTOR_NOTE)


def _iv(top, bot, usc, desc, iid="i"):
    return {"iid": iid, "top": top, "bot": bot, "kind": "lithological_unit", "usc": usc, "state": None, "row": {"description_as_given": desc}}


class _T:
    def get(self, row, col):
        return row.get(col, "")


def test_yukon_peat_and_oc():
    ivs = [_iv(6.0, 8.0, "PT", "PEAT with ICE, Blackbrown, frozen", "a"), _iv(8.0, 8.5, "", "PEAT with ICE, Brown, hard", "b"),
           _iv(0.0, 6.0, "ML", "SILT", "c")]
    check("sample 6.4-6.6 m in a PT unit takes the peat unit", yk.peat_unit_of({"top": 6.4, "bot": 6.6, "kind": "pf"}, ivs)["iid"] == "a")
    check("blank USC unit 'PEAT ...' is peat", yk.peat_unit_of({"top": 8.1, "bot": 8.3, "kind": "pf"}, ivs)["iid"] == "b")
    check("sample in the silt unit: no peat", yk.peat_unit_of({"top": 1.0, "bot": 1.5, "kind": "pf"}, ivs) is None)
    check("sample straddling silt / peat: no peat", yk.peat_unit_of({"top": 5.8, "bot": 6.4, "kind": "pf"}, ivs) is None)
    s = {"tests": [(1, {"ORGANICS": "10"}), (2, {"ORGANICS": "14"})]}
    oc, n = yk.organic_carbon_of(s, _T())
    check("PI I: organic carbon = the median ORGANICS x 17/30", n == 2 and abs(oc - 12.0 * 17 / 30) < 1e-9 and oc < yk.OC_ORG_MIN == 17.0)
    check("no ORGANICS: no organic carbon", yk.organic_carbon_of({"tests": [(1, {"MOISTURE": "20"})]}, _T()) == (None, 0))


def _csv(header, rows):
    return ("\n" + ",".join(header) + "\n" + "\n".join(",".join(r) for r in rows) + "\n").encode("utf-8")


def test_yukon_test_only_join():
    ts = _csv(["ID", "SITE_ID", "SAMPLE_NUMBER", "TOP_DEPTH", "BOT_DEPTH", "USC_CODE", "TYPE"], [
        ["136094", "GINT_0837-02", "5", "7.6", "8.1", "ML", "D"], ["136095", "GINT_0837-02", "6", "9.1", "9.6", "ML", "D"],
        ["136096", "GINT_0837-02", "3", "4.6", "5.1", "SM", "D"],
        ["1", "CC_BH12", "SS6", "34.14", "34.75", "", ""], ["2", "CC_BH12", "SS7", "40.0", "40.6", "", ""],
        ["3", "AMB", "1", "1.0", "1.5", "", ""], ["4", "AMB", "2", "1.5", "2.0", "", ""]])
    tt = _csv(["ID", "SITE_ID", "SAMPLE_NUMBER", "TOP_DEPTH", "MOISTURE"], [
        ["10", "GINT_0837-02", "5", "7.6", "12"], ["11", "GINT_0837-02", "", "9.14", "20"], ["12", "GINT_0837-02", "", "4.57", "18"],
        ["13", "CC_BH12", "7", "34.1", "9"], ["14", "CC_BH12", "6-LPT-M", "34.14", "10"], ["15", "AMB", "", "1.5", "11"]])
    tabs = {"PF_SAMPLE": yk.YTable("PF_SAMPLE.CSV", ts), "PF_GEOTECH_TESTING": yk.YTable("PF_GEOTECH_TESTING.CSV", tt)}
    ex = SimpleNamespace(table=lambda n: tabs.get(n))
    ld = yk.Loader(SimpleNamespace(nrc=None), ex, SimpleNamespace(flags=Counter(), counts=Counter()), None)
    samples, tmap, _ = ld.site_samples("GINT_0837-02")
    by_id = {s["ID"]: s for s in samples if s["kind"] == "pf"}
    check("9.14 m test joins PF_SAMPLE #6 9.1-9.6 m", tmap[2]["ID"] == "136095" and by_id["136095"]["joined"][0]["top"] == 9.14)
    check("4.57 m test (15 ft) joins #3 4.6-5.1 m within 0.05 m", tmap[3]["ID"] == "136096")
    check("no sample is left known only from the tests", not [s for s in samples if s["kind"] == "test"])
    check("the number match is untouched", tmap[1]["ID"] == "136094" and not by_id["136094"].get("joined"))
    samples, tmap, _ = ld.site_samples("CC_BH12")
    check("'6-LPT-M' at 34.14 joins SS6", tmap[5]["number"] == "SS6")
    check("'7' at 34.1 inside SS6 while SS7 exists stays on its own", tmap[4]["kind"] == "test")
    samples, tmap, _ = ld.site_samples("AMB")
    check("a test depth on the boundary of two samples stays on its own", tmap[6]["kind"] == "test")
    check("resolution counter records the joins", ld.sample_resolution["matched_by_depth_containment"] == 3, dict(ld.sample_resolution))


def test_yukon_frozen_status_and_position():
    con = schema_db()
    cols = {r[1] for r in con.execute("PRAGMA table_info(sample)")}
    check("schema has sample.frozen_state and frozen_state_as_given", {"frozen_state", "frozen_state_as_given"} <= cols, cols)
    iv = {"state": "frozen", "row": {"ice_description_as_given": "Vx, Vr", "description_as_given": "15% ice",
                                     "source_locator": "PF_PERMAFROST_DESC.CSV: row ID=5 #9"}}
    check("PI A: sample takes the interval's state and its verbatim ice code", yk.sample_frozen_state(iv) == ("frozen", "PF_PERMAFROST_DESC.CSV: Vx, Vr"),
          yk.sample_frozen_state(iv))
    iv2 = {"state": "unfrozen", "row": {"description_as_given": "SILT, not frozen", "source_locator": "PF_SOIL_DESC.CSV: row ID=1 #1"}}
    check("PI A: soil-log wording kept verbatim", yk.sample_frozen_state(iv2) == ("unfrozen", "PF_SOIL_DESC.CSV: SILT, not frozen"))
    check("no linked interval: no state", yk.sample_frozen_state(None) == (None, None) and yk.sample_frozen_state({"state": None}) == (None, None))
    loc = {"lat": 61.2989473, "lon": -138.88654, "unc": 100.0, "utm_used": True, "conflict_m": 0.2, "acc": "precise_method_unstated",
           "basis": "class_default_convention", "coords": "61.2989473 -138.88654"}
    e_pos = (61.2944797, -138.8750393, 1000.0)                                                 # 17500T32_INAC, 790 m away
    check("030-32: the UTM-confirmed Yukon position replaces the PIN one", yk.adopt_yukon_position(loc, e_pos))
    check("UTM not confirming (30 m): no change", not yk.adopt_yukon_position(dict(loc, conflict_m=30.0), e_pos))
    check("existing radius not larger: no change", not yk.adopt_yukon_position(loc, (e_pos[0], e_pos[1], 100.0)))
    check("positions within the Yukon radius: no change", not yk.adopt_yukon_position(loc, (61.2990, -138.8866, 1000.0)))
    con.execute("INSERT INTO site (site_id, name, country_code, lat, lon, location_accuracy_code, location_uncertainty_m, uncertainty_basis, "
                "known_only_from_literature) VALUES ('s1', 'T32', 'CA', ?, ?, 'uncertainty_unknown', 1000, 'class_default_convention', 0)", e_pos[:2])
    con.execute("INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given, lat, lon, location_accuracy_code, location_uncertainty_m, "
                "uncertainty_basis, note) VALUES ('f1', 's1', 'borehole', '17500T32_INAC', ?, ?, 'uncertainty_unknown', 1000, 'class_default_convention', ?)",
                e_pos[:2] + (yk.PIN_ONLY_NOTE + " (origin INAC); radius 1000 m",))
    upd = [{"sf_id": "f1", "site": "030-32", "position": dict(loc, note=f"{yk.POS_MARK} site 030-32")}]
    n1 = yk.apply_sf_updates(con, upd)
    r = con.execute("SELECT lat, lon, location_uncertainty_m, geom IS NOT NULL, note FROM sampling_feature WHERE sf_id='f1'").fetchone()
    s = con.execute("SELECT lat, location_uncertainty_m FROM site WHERE site_id='s1'").fetchone()
    check("merged feature takes the Yukon position, radius and geometry", n1 == 1 and abs(r[0] - loc["lat"]) < 1e-9 and r[2] == 100.0 and r[3], r)
    check("the stale 'known only from the PIN layer' note is corrected", yk.PIN_ONLY_NOTE not in r[4] and "030-32" in r[4], r[4])
    check("the one-feature site follows", abs(s[0] - loc["lat"]) < 1e-9 and s[1] == 100.0)
    check("a second run changes nothing", yk.apply_sf_updates(con, upd) == 0)


# ---------------------------------------------------------------- NPDB
def _layers(*rows):
    hz = [{"LAYER_ID": str(i + 1), "HZN_MAS": m, "HZN_SUF": s, "U_DEPTH": None if u is None else str(u), "L_DEPTH": None if l_ is None else str(l_)}
          for i, (m, s, u, l_) in enumerate(rows)]
    return so.npdb_layers(hz, [])


def test_npdb_vc_sand():
    r = {"VC_SAND": "57", "T_SAND": "57", "C_SAND": "10", "M_SAND": "12", "F_SAND": "15", "VF_SAND": "8.6"}   # 0300022-5
    check("VC_SAND = T_SAND with the other classes filled is flagged", "filled" in (so.vc_sand_is_total(r) or ""))
    check("VC_SAND = T_SAND with the others blank is flagged", "blank" in (so.vc_sand_is_total({"VC_SAND": "15", "T_SAND": "15"}) or ""))
    check("an ordinary VC_SAND is not flagged", so.vc_sand_is_total({"VC_SAND": "5", "T_SAND": "57"}) is None)
    check("zero VC_SAND = zero T_SAND is not flagged", so.vc_sand_is_total({"VC_SAND": "0", "T_SAND": "0"}) is None)


def test_npdb_depth_zero_and_flips():
    org0 = _layers(("O", "f", 0, 10), ("O", "f", 10, 40), ("O", "mz", 40, 55), ("C", "z", 190, 195))         # 0043802
    check("organic horizons from 0 downwards: depth zero = ground surface", so.npdb_organic_surface(org0))
    lfh = _layers(("LFH", None, -5, 0), ("B", "m", 0, 20))
    check("mineral pedon with LFH -5-0: mineral-top zero", not so.npdb_organic_surface(lfh))
    up = _layers(("O", "f", 35, 15), ("O", "f", 15, 0), ("B", "m", 0, 20))                                 # 0150079
    check("0150079 Of 35-15, Of 15-0 recovered as -35..-15, -15..0", so.npdb_height_flips(up) == {"1": (-35.0, -15.0), "2": (-15.0, 0.0)},
          so.npdb_height_flips(up))
    check("0500099 Of 31-6, Omz 6-0 recovered", so.npdb_height_flips(_layers(("O", "f", 31, 6), ("O", "mz", 6, 0), ("C", "z", 0, 30))) ==
          {"1": (-31.0, -6.0), "2": (-6.0, 0.0)})
    check("0290017 Omz 85-12 (stack does not reach 0) is not recovered", so.npdb_height_flips(_layers(("O", "mz", 85, 12), ("B", "m", 12, 40))) == {})
    check("a mineral layer with U > L is not recovered", so.npdb_height_flips(_layers(("B", "m", 20, 10), ("C", None, 20, 40))) == {})
    check("gap between flipped layers: not recovered", so.npdb_height_flips(_layers(("O", "f", 35, 20), ("O", "f", 15, 0))) == {})


def test_npdb_seasonal_frost():
    check("0500141 Gray Luvisol Aez 5-16, Bmz 16-45, Btj 45-50: seasonal frost",
          so.npdb_seasonal_frost("Luvisol", _layers(("A", "ez", 5, 16), ("B", "mz", 16, 45), ("B", "tj", 45, 50))) is not None)
    check("0500145 Rego Gleysol Cgz 0-8, Cg 8-20: seasonal frost", so.npdb_seasonal_frost("Gleysol", _layers(("C", "gz", 0, 8), ("C", "g", 8, 20))))
    check("0500148 Fibrisol Ofz 28-60, Of 60-130: seasonal frost",
          so.npdb_seasonal_frost("Organic", _layers(("O", "f", 0, 28), ("O", "fz", 28, 60), ("O", "f", 60, 130))))
    check("0500136 Mesisol frozen again at 120-125: kept",
          so.npdb_seasonal_frost("Organic", _layers(("O", "mz", 20, 40), ("O", "m", 40, 120), ("O", "mz", 120, 125))) is None)
    check("0500090 Luvisol with the z layer at the bottom of the log: kept (doubtful, not decided)",
          so.npdb_seasonal_frost("Luvisol", _layers(("A", "e", 0, 33), ("B", "tgjz", 33, 44))) is None)
    check("Cryosolic pedon: kept", so.npdb_seasonal_frost("Cryosolic", _layers(("A", "hz", 0, 8), ("B", "m", 8, 20))) is None)
    check("no order given (0150093): kept", so.npdb_seasonal_frost(None, _layers(("A", "hz", 0, 8), ("B", "m", 8, 20))) is None)


def _npdb_run(info, hz, chem, phys, con=None):
    by = {nm: defaultdict(list) for nm in ("Sites", "Profiles", "Horizons", "Morphology", "Chemical", "Physical")}
    for nm, rows in (("Horizons", hz), ("Chemical", chem), ("Physical", phys)):
        for i, x in enumerate(rows):
            by[nm][info["PEDON_ID"]].append(dict(x, PEDON_ID=info["PEDON_ID"], _row=i + 1))
    K = {"src": "src:test:npdb", "T": {}, "by": by, "projects": {}, "meth_rows": {}, "hdr": {}, "zpath": None}
    rn = SimpleNamespace(vocab={"variable": {"ph_sediment"}}, consider_spot=lambda *a: None, con=con or schema_db())
    b, C = so.Bundle("t", "t", "t", []), so.Ctx("npdb")
    so.npdb_pedon(rn, b, C, K, dict(info, _row=1), 60.0, -135.0, ["frozen_horizon_suffix_z"])
    return b.d, C


def test_npdb_pedon_build():
    info = {"PEDON_ID": "0500141", "DATASET_ID": "050", "CSSC_ORDER": "Luvisol", "DD_LAT_N": "57.5000000", "DD_LONG_N": "-115.0000000",
            "CONF_METRS": "100"}
    hz = [{"LAYER_ID": "1", "HZN_MAS": "A", "HZN_SUF": "ez", "U_DEPTH": "5", "L_DEPTH": "16"},
          {"LAYER_ID": "2", "HZN_MAS": "B", "HZN_SUF": "mz", "U_DEPTH": "16", "L_DEPTH": "45"},
          {"LAYER_ID": "3", "HZN_MAS": "B", "HZN_SUF": "tj", "U_DEPTH": "45", "L_DEPTH": "50"}]
    chem = [{"LAYER_ID": l_["LAYER_ID"], "U_DEPTH": l_["U_DEPTH"], "L_DEPTH": l_["L_DEPTH"], "CARB_ORG": "2.1"} for l_ in hz]
    d, C = _npdb_run(info, hz, chem, [])
    tagged = [s for s in d["sample"] if "[scope:out:other: seasonal frost" in s["note"]]
    check("0500141: every sample tagged seasonal frost", len(tagged) == 3, [s["note"] for s in d["sample"]])
    zs = [s for s in d["sample"] if "frozen state: frozen" in s["note"]]
    check("PI A: the z-horizon samples carry frozen_state 'frozen' and the designation", len(zs) == 2 and all(
        s["physical_status"] == "unknown" and s["frozen_state"] == "frozen" and "HZN_SUF" in s["frozen_state_as_given"] for s in zs), zs)
    check("PI A: the non-z sample has no frozen state", [s["frozen_state"] for s in d["sample"] if s["label"] == "0500141-3"] == [None])
    con = schema_db()
    con.execute("INSERT INTO source (source_id, source_type, citation, is_compilation) VALUES ('src:test:npdb', 'database', 'test', 0)")
    for t in ("site", "sampling_feature", "interval", "sample"):
        for row in d[t]:
            row = {k: v for k, v in row.items()}
            con.execute(f"INSERT INTO {t} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    check("the NPDB rows insert into the schema (frozen_state CHECK)", con.execute("SELECT COUNT(*) FROM sample WHERE frozen_state = 'frozen'").fetchone()[0] == 2)
    # organic-surface pedon with an open-ended bottom layer
    info2 = {"PEDON_ID": "0043802", "DATASET_ID": "004", "CSSC_ORDER": "Cryosolic", "DD_LAT_N": "68.0", "DD_LONG_N": "-133.0", "CONF_METRS": "100"}
    hz2 = [{"LAYER_ID": "1", "HZN_MAS": "O", "HZN_SUF": "f", "U_DEPTH": "0", "L_DEPTH": "10"},
           {"LAYER_ID": "6", "HZN_MAS": "C", "HZN_SUF": "z", "U_DEPTH": "190", "L_DEPTH": None}]
    chem2 = [{"LAYER_ID": "1", "U_DEPTH": "0", "L_DEPTH": "10", "CARB_ORG": "40"}, {"LAYER_ID": "6", "U_DEPTH": "190", "L_DEPTH": None, "CARB_ORG": "1"}]
    phys2 = [{"LAYER_ID": "6", "U_DEPTH": "190", "L_DEPTH": None, "T_SAND": "57", "VC_SAND": "57", "C_SAND": "10", "T_SILT": "30", "T_CLAY": "13"}]
    d, C = _npdb_run(info2, hz2, chem2, phys2)
    sf = d["sampling_feature"][0]
    check("organic-from-0 pedon: depth_zero_ref = ground surface", sf["depth_zero_ref"].startswith("ground surface"), sf["depth_zero_ref"])
    sid6 = [s["sample_id"] for s in d["sample"] if s["label"] == "0043802-6"][0]
    pos6 = [p for p in d["position"] if p["sample_id"] == sid6]
    check("open-ended layer 190- keeps a one-sided position", len(pos6) == 1 and pos6[0]["top"] == 190.0 and pos6[0]["bottom"] is None, pos6)
    s6 = [s for s in d["sample"] if s["sample_id"] == sid6][0]
    check("the open-ended z sample is linked to its horizon", s6["interval_id"] is not None and "frozen state: frozen" in s6["note"])
    vc = [m for m in d["measurement"] if m["source_locator"] == 'Physical.csv: column "VC_SAND"']
    check("VC_SAND = T_SAND with other classes filled is questionable", vc and vc[0]["qc_flag"] == "questionable", vc)
    # organic heights
    info3 = {"PEDON_ID": "0150079", "DATASET_ID": "015", "CSSC_ORDER": "Cryosolic", "DD_LAT_N": "64.0", "DD_LONG_N": "-138.0", "CONF_METRS": "100"}
    hz3 = [{"LAYER_ID": "1", "HZN_MAS": "O", "HZN_SUF": "f", "U_DEPTH": "35", "L_DEPTH": "15"},
           {"LAYER_ID": "2", "HZN_MAS": "O", "HZN_SUF": "f", "U_DEPTH": "15", "L_DEPTH": "0"},
           {"LAYER_ID": "3", "HZN_MAS": "B", "HZN_SUF": "mz", "U_DEPTH": "0", "L_DEPTH": "20"}]
    chem3 = [{"LAYER_ID": l_["LAYER_ID"], "U_DEPTH": l_["U_DEPTH"], "L_DEPTH": l_["L_DEPTH"], "CARB_ORG": "30"} for l_ in hz3]
    d, C = _npdb_run(info3, hz3, chem3, [])
    der = [p for p in d["position"] if p["basis"] == "derived"]
    check("0150079: organic heights loaded as negative depths (intervals and samples)", len(der) == 4 and
          {(p["top"], p["bottom"]) for p in der} == {(-35.0, -15.0), (-15.0, 0.0)}, der)
    check("0150079: no position_order issue left for the recovered layers", not [q for q in d.get("qc_issue", []) if q["rule"] == "position_order"])
    check("0150079: mineral-top depth zero kept", d["sampling_feature"][0]["depth_zero_ref"].startswith("top of the mineral"))


def main():
    for f in (test_yukon_grain_rows, test_yukon_rules, test_yukon_peat_and_oc, test_yukon_test_only_join, test_yukon_frozen_status_and_position,
              test_npdb_vc_sand, test_npdb_depth_zero_and_flips, test_npdb_seasonal_frost, test_npdb_pedon_build):
        try:
            f()
        except AssertionError:
            pass
        except Exception as e:                                       # a crash is a failure too
            import traceback
            traceback.print_exc()
            FAILS.append(f"{f.__name__}: {type(e).__name__}: {e}")
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + str(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
