"""Tests of the audit round 3 fixes in hpc/canada_adapter.py and hpc/yukon_adapter.py (R3-01 fines, R3-02 USCS classes, R3-06 NTGS date and
moisture basis, bedrock material of OF 4924 point records, authors' decision 2026-10-23 on
assumed fines for the PIN layer and the NTGS template). Synthetic rows taken from the audit packets; no database, no network.

  python -B hpc/tests/test_canada_yukon_round3.py        (prints PASS / FAIL per check, exit code 1 on any failure; no pytest needed)
Also collected by pytest (test_* functions). Needs the schema folder of the project (gidb is imported by the adapters).
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r3_canada_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import canada_adapter as ca  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


def vars_of(d):
    return {k: v[0] for k, v in d.items()}


# ---------------------------------------------------------------- R3-02 sieve evidence
def test_sieve_scheme():
    assert check("GRAVEL = 100 - NO_4 -> uscs", ca.sieve_scheme(40, 45, 60, 52, 15) == "uscs")
    assert check("GRAVEL = 100 - NO_10, not 100 - NO_4 -> mm2 (49-1619 #7)", ca.sieve_scheme(24, 36, 87, 76, 50) == "mm2")
    assert check("GRAVEL equal to both (NO_4 = NO_10) -> undecided", ca.sieve_scheme(2, 50, 98, 98, 40) is None)
    assert check("no GRAVEL, SAND = NO_4 - NO_200 -> uscs", ca.sieve_scheme(None, 70, 100, 95, 30) == "uscs")
    assert check("missing-value code -99 is no evidence", ca.sieve_scheme(-99, 40, 60, 50, 10) is None)


# ---------------------------------------------------------------- R3-01 / R3-02 classes
def test_grain_classes_of4924():
    # repository_275 DH-R295: SILT 23 = NO_200 23, CLAY blank
    d = ca.grain_classes(30, 47, 23, None, scheme="uscs", n200=23)
    assert check("SILT = NO_200 with CLAY blank -> fines_fraction_uscs; GRAVEL/SAND -> USCS", vars_of(d) == {
        "gravel_fraction": "gravel_fraction_uscs", "sand_fraction": "sand_fraction_uscs", "silt_fraction": "fines_fraction_uscs"}, d)
    # repository_321 972-2-11: SILT 100 alone
    d = ca.grain_classes(None, None, 100, None, scheme="uscs")
    assert check("SILT 100 alone -> fines", vars_of(d) == {"silt_fraction": "fines_fraction_uscs"}, d)
    # 88 New90 holes with the note
    d = ca.grain_classes(10, 20, 40, None, scheme="uscs", hole_note=True)
    assert check("hole note 'Clay and Silt were entered as one percentage' -> fines", d["silt_fraction"][0] == "fines_fraction_uscs", d)
    # repository_372: CLAY 16, SILT blank, G + S + CLAY = 100
    d = ca.grain_classes(60, 24, None, 16, scheme="uscs")
    assert check("CLAY with SILT blank, G + S + CLAY = 100 -> fines", d["clay_fraction"][0] == "fines_fraction_uscs", d)
    d = ca.grain_classes(5, 20, 50, 25, scheme="uscs", n200=75)
    assert check("SILT and CLAY both given -> real split kept", (d["silt_fraction"][:1], d["clay_fraction"][:1]) == (("silt_fraction",), ("clay_fraction",))
                 and not d["silt_fraction"][2], d)
    d = ca.grain_classes(60, 22, 6, None, scheme="uscs", n200=7)          # 1041-1: no proof either way
    assert check("single SILT without proof -> kept, questionable", d["silt_fraction"][0] == "silt_fraction" and d["silt_fraction"][2], d)
    d = ca.grain_classes(10, 50, 40, None, scheme="mit")
    assert check("M.I.T. hole: gravel_fraction kept, silt+clay kept as silt_fraction and flagged",
                 vars_of(d) == {"gravel_fraction": "gravel_fraction", "sand_fraction": "sand_fraction", "silt_fraction": "silt_fraction"}
                 and d["silt_fraction"][2], d)
    d = ca.grain_classes(10, 50, 40, None, scheme="unknown")
    assert check("no sieve named (NTGS, PIN INAC): classes kept, silt+clay flagged", d["silt_fraction"][0] == "silt_fraction" and d["silt_fraction"][2]
                 and d["gravel_fraction"][0] == "gravel_fraction", d)


def test_grain_classes_assumed_fines():
    # authors' decision 2026-10-23: PIN layer (INAC_GSC_DB, no NO_4) and NTGS template rows name no sieve; proven silt + clay -> fines
    d = ca.grain_classes(10, 50, 40, None, scheme="unknown", fines_assumed=True)
    assert check("PIN/NTGS: SILT with CLAY blank, G + S + SILT = 100 -> fines_fraction_uscs, not flagged",
                 d["silt_fraction"][0] == "fines_fraction_uscs" and not d["silt_fraction"][2], d)
    assert check("PIN/NTGS: the note states the ASTM / USCS assumption and the PI decision",
                 "No. 200 sieve = 0.075 mm" in d["silt_fraction"][1] and "PI decision 2026-10-23" in d["silt_fraction"][1], d)
    # audit R4 (repository_302/446, 2026-10-24): gravel and sand follow the fines' USCS assumption
    assert check("PIN/NTGS: gravel and sand -> USCS with the fines", (d["gravel_fraction"][0], d["sand_fraction"][0]) == ("gravel_fraction_uscs", "sand_fraction_uscs"), d)
    d = ca.grain_classes(None, 30, None, 70, scheme="unknown", fines_assumed=True)
    assert check("PIN/NTGS: CLAY with SILT blank, S + CLAY = 100 -> fines", d["clay_fraction"][0] == "fines_fraction_uscs", d)
    d = ca.grain_classes(10, 50, 30, None, scheme="unknown", fines_assumed=True)
    assert check("PIN/NTGS: no proof (sum 90) -> kept, questionable", d["silt_fraction"][0] == "silt_fraction" and d["silt_fraction"][2], d)
    d = ca.grain_classes(10, 50, 25, 15, scheme="unknown", fines_assumed=True)
    assert check("PIN/NTGS: silt and clay both given -> real split kept", (d["silt_fraction"][0], d["clay_fraction"][0]) == ("silt_fraction", "clay_fraction"), d)
    d = ca.grain_classes(10, 50, 40, None, scheme="mit", fines_assumed=True)
    assert check("M.I.T. hole is not covered by the assumption: silt kept, flagged", d["silt_fraction"][0] == "silt_fraction" and d["silt_fraction"][2], d)


def test_ntgs_template_site_fines():
    rows = [["Site ID", "Depth (m)", "Bottom of Sample (m)", "Sample Number", "Moisture Content (%)", "USC", "Gravel  (%)", "Sand (%)", "Silt (%)", "Clay (%)"],
            ["", "legend", "", "", "Recorded in %", "", "Record the results of sieve testing in %", "", "", ""],
            ["S1", "1.0", "1.2", "1", "327.3", "ML", "0", "20", "80", ""],
            ["S1", "2.0", "2.2", "2", "30", "ML", "0", "20", "70", ""]]
    t = ca.Table.from_sheet("w.xlsx", "Test Results", rows)
    T = {"tr": t}
    by = {"tr": {"S1": [(t.rowno[k], r) for k, r in enumerate(t.rows) if t.get(r, "siteid") == "S1"]}}
    b, C = ca.Bundle("t", "t", "t", []), ca.Ctx("ntgs_2022_002")
    mids = {k: None for k in ca.NTGS_METHODS}
    ca.ntgs_template_site(_RN(), b, C, "src:test", "ntgs_2022_002", Path("w.xlsx"), "w.xlsx", T, by, "S1", "sf:x", mids, _NRC(),
                          dry_cols=ca.ntgs_dry_basis_columns(C, "w.xlsx", T))
    got = sorted((m["variable_as_given"].split(" (NTGS")[0], m["value_as_given"], m["variable_code"], m["qc_flag"]) for m in b.d["measurement"])
    want = sorted([("Moisture Content (%)", "327.3", "water_content_gravimetric_dry", "unchecked"), ("Moisture Content (%)", "30", "water_content_gravimetric_dry", "unchecked"),
                   ("Gravel (%)", "0", "gravel_fraction_uscs", "unchecked"), ("Sand (%)", "20", "sand_fraction_uscs", "unchecked"), ("Silt (%)", "80", "fines_fraction_uscs", "unchecked"),
                   ("Gravel (%)", "0", "gravel_fraction_uscs", "unchecked"), ("Sand (%)", "20", "sand_fraction_uscs", "unchecked"), ("Silt (%)", "70", "silt_fraction", "questionable")])
    # (verification round 4, repository_446, 2026-10-24: NTGS gravel and sand are USCS classes on every row; the report classes by ASTM D2487)
    assert check("NTGS template row: silt+clay -> fines, unproven silt flagged, moisture column dry", got == want, got)


def test_grain_classes_yukon():
    d = ca.grain_classes(0, 20, 80, None, scheme="uscs", fines=None)
    assert check("Yukon SILT with CLAY and FINES blank, sum 100 -> fines", d["silt_fraction"][0] == "fines_fraction_uscs", d)
    d = ca.grain_classes(0, 20, None, None, scheme="uscs", fines=80)
    assert check("Yukon FINES row: gravel/sand USCS, no silt entry", vars_of(d) == {"gravel_fraction": "gravel_fraction_uscs", "sand_fraction": "sand_fraction_uscs"}, d)


def test_yukon_tables():
    os.environ.setdefault("PSDB", str(ROOT))
    import yukon_adapter as yk
    cols = {c: v for c, v, *_ in yk.GEOT_VARS}
    assert check("Yukon FINES is loaded as fines_fraction_uscs and no longer kept verbatim", cols.get("FINES") == "fines_fraction_uscs" and "FINES" not in yk.GEOT_VERBATIM, cols)
    assert check("Yukon helper check passes (grain_classes present in canada_adapter)", not yk.check_helpers(), yk.check_helpers())
    assert check("fingerprint group of a GSC fines value follows its source column",
                 (yk.group_of("fines_fraction_uscs", 'basic_geotechnical.txt: column "SILT"'), yk.group_of("fines_fraction_uscs", 'basic_geotechnical.txt: column "CLAY"'),
                  yk.group_of("gravel_fraction_uscs", "x"), yk.group_of("sand_fraction_uscs", "x")) == ("silt", "clay", "gravel", "sand"))
    for c in ("fines_fraction_uscs", "gravel_fraction_uscs", "sand_fraction_uscs"):
        assert check(f"{c} in both adapters' vocabulary checks", c in ca.SLOT_VARIABLES and c in yk.USED_CODES["variable"])


# ---------------------------------------------------------------- R3-06 NTGS dates and moisture basis
def test_ntgs_dates():
    meta = ["Date drilling began in YYYY-MM-DD.", "22/03/2012", "31/03/2012", "41156", "41003", "40980"]
    assert check("Metadata-like column (day-first text, all serials day <= 12) -> exchange", ca.day_first_serial_column(meta))
    iso, sw = ca.swapped_serial_date("41156", True)           # repository_369 2.45-1-14: serial 41156 = 2012-09-04
    assert check("41156 (2012-09-04) read back as 2012-04-09", (iso, sw) == ("2012-04-09", True), (iso, sw))
    assert check("2012-04-04 (day = month) unchanged, not counted", ca.swapped_serial_date("41003", True) == ("2012-04-04", False))
    assert check("text dates are never exchanged", ca.swapped_serial_date("22/03/2012", True) == ("2012-03-22", False))
    appg = ["14/04/2013", "42805", "41156"]                    # 42805 = 2017-03-11, 42807 = 2017-03-13 (a real serial, day 13)
    assert check("a column with a serial whose day exceeds 12 holds real dates -> no exchange", not ca.day_first_serial_column(appg + ["42807"]))
    assert check("no day-first text -> no exchange", not ca.day_first_serial_column(["41156", "41003"]))


def test_ntgs_dry_basis():
    rows = [["Site ID", "Depth (m)", "Moisture Content (%)", "Natural Moisture Content (%)"], ["", "legend", "Recorded in %", "Recorded in %"],
            ["309-33", "2.1", "327.3", "20"], ["309-33", "3.0", "45", "22"]]
    t = ca.Table.from_sheet("x.xlsx", "Test Results", rows)
    C = ca.Ctx("t")
    out = ca.ntgs_dry_basis_columns(C, "x.xlsx", {"tr": t})
    assert check("a moisture column with 327.3 % is dry basis; a column without values > 100 stays unspecified",
                 list(out) == ["Moisture Content (%)"] and "327.3" in out["Moisture Content (%)"] and "ASTM D2216" in out["Moisture Content (%)"], out)


# ---------------------------------------------------------------- bedrock material of a point record (TEM257 seq 12)
class _RN:
    def __init__(self):
        self.sf_xy, self.spots = {}, []

    def consider_spot(self, comp, rec):
        self.spots.append(rec)


class _NRC:
    def lookup(self, text):
        return None


def _write(d, name, text):
    p = Path(d) / name
    p.write_text(text, encoding="utf-8")
    return ca.Table(p)


def test_of4924_borehole():
    d = tempfile.mkdtemp(prefix="r3_of_")
    T = {"location": _write(d, "location.txt", "BOREHOLE\tZONE\tEASTING\tNORTHING\tORIGINAL_DB\nTEM257\t9\t500000\t7600000\tMV\n"),
         "sample": _write(d, "sample.txt", "ID\tBOREHOLE\tRECORD_SEQ\tTOP\tBOTTOM\tSAMPLE_NO\tUSC\tTYPE\tCOMMENTS\n"
                                           "1\tTEM257\t11\t4.57\t4.88\t6\tSHLE\t5\t\n2\tTEM257\t12\t4.72\t\t\t\t\t\n3\tTEM257\t3\t0.91\t1.22\t2\tCL\t3\t\n"
                                           "4\tTEM257\t4\t1.07\t\t\t\t\t\n"),
         "geot": _write(d, "basic_geotechnical.txt", "ID\tBOREHOLE\tRECORD_SEQ\tGRAVEL\tSAND\tSILT\tCLAY\tORGANIC\tMAX_SIZE\tNO_4\tNO_10\tNO_40\tNO_200\tM_C\n"
                                                    "1\tTEM257\t3\t5\t25\t70\t\t\t\t95\t90\t80\t70\t20\n"),
         "soil": _write(d, "soil.txt", "ID\tBOREHOLE\tTOP\tBOTTOM\tSOIL_TYPE\tDESCRIPT\tCOMMENTS\tUSC\n"
                                       "1\tTEM257\t0.46\t3.35\tClay\tClay - Sandy\t\tCI\n2\tTEM257\t3.35\t4.34\tBedrock\tShale - soft\t\tBR\n"
                                       "3\tTEM257\t4.34\t6.1\tBedrock\tShale - grey\t\tBR\n4\tTEM257\t6.1\t\t\tEnd of hole\t\tBottom\n")}
    cfg = dict(ca.OF["of4924"], key="of4924")
    ix = {r: ca.of_group(T.get(r), "borehole") for r in ("sample", "ground_ice", "geot", "soil", "strength", "who", "misc", "meta", "comments", "site")}
    b = ca.Bundle("t", "t", "t", [])
    C = ca.Ctx("gsc_of4924")
    mids = {k: None for k in ca.OF_METHODS}
    br = {"fid": "sf:x", "sid": "site:x", "site": {"site_id": "site:x"}, "sf": {"sf_id": "sf:x"}, "extra": {}, "depth": None,
          "loc": {"lat": 68.5, "lon": -135.0, "acc": "rounded_coordinates"}}
    ca.of_borehole_content(_RN(), b, C, cfg, T, ix, ca.of_samples_index(T), _NRC(), "src:test", mids, "TEM257", 1, T["location"].rows[0], br)
    mat = {s["label"]: s["material_type_code"] for s in b.d["sample"]}
    assert check("TEM257 #12 (no USC, 4.72 m inside 'Bedrock, Shale' 4.34-6.1 m) -> MAT_ROCK", mat.get("TEM257 #12") == "MAT_ROCK", mat)
    assert check("TEM257 #4 (no USC, 1.07 m inside the clay unit) stays MAT_SED", mat.get("TEM257 #4") == "MAT_SED", mat)
    mv = {m["variable_as_given"].split(" ")[0]: m["variable_code"] for m in b.d["measurement"]}
    assert check("OF 4924 row: GRAVEL/SAND USCS, SILT = NO_200 with CLAY blank -> fines; M_C dry",
                 mv == {"GRAVEL": "gravel_fraction_uscs", "SAND": "sand_fraction_uscs", "SILT": "fines_fraction_uscs", "M_C": "water_content_gravimetric_dry"}, mv)


def test_of_dates():
    """who.txt END_DATE -> date_start = date_end; OF 4924 day '01' (the report's placeholder) at month precision; two-digit years 19xx."""
    d = tempfile.mkdtemp(prefix="r3_of_dates_")
    loc = _write(d, "location.txt", "BOREHOLE\tZONE\tEASTING\tNORTHING\tORIGINAL_DB\nA\t9\t500000\t7600000\tMV\nB\t9\t500100\t7600000\tNew90\nC\t9\t500200\t7600000\tMV\n")
    who = _write(d, "who.txt", "BOREHOLE\tSPONSOR\tEND_DATE\nA\tDPW\t01-Feb-73\nB\tGSC\t16-Mar-82\n")
    misc = _write(d, "miscellaneous.txt", "ID\tBOREHOLE\tLOC_PREC\tELEV_PREC\n1\tA\t2\t0\n")
    T = {"location": loc, "who": who, "misc": misc}
    ix = {r: ca.of_group(T.get(r), "borehole") for r in ("who", "misc", "meta", "comments", "site")}
    got = {}
    for key in ("of4924", "of6041"):
        cfg = dict(ca.OF[key], key=key)
        for i, row in enumerate(loc.rows, 1):
            bh = loc.get(row, "borehole")
            res = ca.of_borehole_rows(cfg, T, ix, bh, i, row, ca.Ctx("t"), (68.5, -135.0))
            got[(key, bh)] = (res["sf"]["date_start"], res["sf"]["date_end"]) if res else "no result"
    assert check("OF 4924 '01-Feb-73' -> 1973-02 (month precision) in date_start and date_end", got[("of4924", "A")] == ("1973-02", "1973-02"), got)
    assert check("OF 4924 '16-Mar-82' -> 1982-03-16", got[("of4924", "B")] == ("1982-03-16", "1982-03-16"), got)
    assert check("no Who row -> no date", got[("of4924", "C")] == (None, None), got)
    assert check("other Open Files keep day 01 (no placeholder statement in their reports)", got[("of6041", "A")] == ("1973-02-01", "1973-02-01"), got)
    import yukon_adapter as yk
    assert check("Yukon identity: '1973-02-01' equals a month-precision '1973-02'; full dates must match exactly",
                 yk.same_day("1973-02-01", "1973-02") and not yk.same_day("1973-02-01", "1973-03") and not yk.same_day("1973-02-01", "1973-02-02"))


def main():
    for f in (test_sieve_scheme, test_grain_classes_of4924, test_grain_classes_assumed_fines, test_ntgs_template_site_fines, test_grain_classes_yukon, test_yukon_tables, test_ntgs_dates, test_ntgs_dry_basis,
              test_of4924_borehole, test_of_dates):
        try:
            f()
        except AssertionError:
            pass
        except Exception as e:                                       # a crash is a failure too
            check(f"{f.__name__} ran", False, f"{type(e).__name__}: {e}")
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + str(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
