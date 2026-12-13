"""Apply hpc/site_location_flags.csv to the database after a load (first step of hpc/jobs/after_load.sh).

A site flagged location_doubtful keeps its coordinates and their verbatim form; its location_uncertainty_m is raised to
unc_m_widened (never lowered), and the reason is appended to site.note once. Re-running changes nothing. Sites that are not in
the database (yet) are listed and skipped.
Run: $PY hpc/apply_site_flags.py [--db db/psdb.gpkg]
"""
import argparse
import csv
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
TAG = "[location doubtful]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(HERE.parent / "db" / "psdb.gpkg"))
    a = ap.parse_args()
    flags = list(csv.DictReader(open(HERE / "site_location_flags.csv", encoding="utf-8")))
    con = sqlite3.connect(a.db)
    done = missing = 0
    for f in flags:
        row = con.execute("SELECT location_uncertainty_m, note FROM site WHERE site_id = ?", (f["site_id"],)).fetchone()
        if row is None:
            missing += 1
            continue
        unc, note = row
        new_unc = max(float(unc or 0), float(f["unc_m_widened"]))
        new_note = note or ""
        if TAG not in new_note:
            new_note = (new_note + " " if new_note else "") + f"{TAG} {f['note']}"
        con.execute("UPDATE site SET location_uncertainty_m = ?, note = ? WHERE site_id = ?", (new_unc, new_note, f["site_id"]))
        done += 1
    con.commit()
    print(f"site location flags: {done} applied, {missing} not in the database")


if __name__ == "__main__":
    main()
