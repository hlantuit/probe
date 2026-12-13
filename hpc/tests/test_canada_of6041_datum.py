"""Test of the authors' decision of 2026-10-13 in hpc/canada_adapter.py: GSC Open File 6041 is read as NAD27 although its report states NAD83 (the PIN positions fit
NAD27, 222 m apart as NAD83). Synthetic one-row Location table, no database, no network; the module is imported twice, with and without pyproj (CANADA_NO_PYPROJ=1,
the situation on Albedo), in a child process each.

  python -B hpc/tests/test_canada_of6041_datum.py        (prints PASS / FAIL per check, exit code 1 on any failure)
Needs the schema folder of the project (gidb is imported by the adapter) and, for the first child, pyproj; the second child needs neither.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHILD = r'''
import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.environ["PSDB"], "hpc"))
import canada_adapter as ca
out = {"pyproj": ca.pyproj is not None, "datums": {k: v["datum"] for k, v in ca.OF.items()}, "datum_text_6041": ca.OF["of6041"]["datum_text"]}
d = tempfile.mkdtemp()
p = os.path.join(d, "Location.txt")
open(p, "w", encoding="utf-8").write("Borehole\tZone\tEasting\tNorthing\nB1\t9\t500000\t7600000\n")
T = {"location": ca.Table(p)}
row = T["location"].rows[0]
for key in ("of6041", "of6677"):
    cfg = dict(ca.OF[key], key=key)
    loc, why = ca.of_location(cfg, T, row, None, (68.5, -135.25))
    out[key] = {"why": why, "lat": loc["lat"], "lon": loc["lon"], "note": loc["note"], "site_note": loc["site_note"], "crs": loc["crs"]}
print("RESULT " + json.dumps(out))
'''
STATEMENT = "report states NAD83; NAD27 used because the PIN positions fit it (PI decision 2026-10-13)"
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:300]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)


def run(no_pyproj):
    env = dict(os.environ, PSDB=str(ROOT), DATA=tempfile.mkdtemp(prefix="canada_datum_test_"))
    env.pop("MAILTO", None)
    if no_pyproj:
        env["CANADA_NO_PYPROJ"] = "1"
    r = subprocess.run([sys.executable, "-B", "-c", CHILD], env=env, capture_output=True, text=True, timeout=180)
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    if line is None:
        return None, (r.stdout[-400:] + r.stderr[-600:])
    return json.loads(line[7:]), ""


def main():
    for label, no_pp in (("with pyproj", False), ("without pyproj (as on Albedo)", True)):
        res, err = run(no_pp)
        if res is None:
            if not no_pp:
                print(f"SKIP {label}: child could not run ({err[-200:].strip()})")
                continue
            check(f"{label}: the adapter imports and runs", False, err)
            continue
        check(f"{label}: Open File datums are 4924 NAD27, 6041 NAD27 (changed), 6677 NAD83",
              res["datums"]["of4924"] == "NAD27" and res["datums"]["of6041"] == "NAD27" and res["datums"]["of6677"] == "NAD83", res["datums"])
        check(f"{label}: the datum text keeps the report's NAD83 statement and names the PI decision",
              "NAD83" in res["datum_text_6041"] and "PI decision 2026-10-13" in res["datum_text_6041"], res["datum_text_6041"])
        r1 = res["of6041"]
        check(f"{label}: OF 6041 location is converted (no skip)", r1["why"] is None and r1["lat"] is not None, r1)
        check(f"{label}: the report's statement is in the sampling-feature note and in the site note", STATEMENT in r1["note"] and r1["site_note"] == STATEMENT, (r1["note"], r1["site_note"]))
        check(f"{label}: crs_as_given says NAD27", "Datum NAD27" in r1["crs"], r1["crs"])
        if no_pp:
            check(f"{label}: the position is the PIN position (NRCan's NAD27 conversion)", (r1["lat"], r1["lon"]) == (68.5, -135.25) and "PIN layer" in r1["crs"], r1)
        else:
            check(f"{label}: the position comes from the NAD27 transformation (EPSG:26709), not from the PIN", "EPSG:26709" in r1["crs"], r1["crs"])
        r6 = res["of6677"]
        check(f"{label}: OF 6677 is untouched (NAD83, no datum statement)", r6["site_note"] is None and STATEMENT not in r6["note"] and "NAD83" in r6["crs"], r6)
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + str(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
