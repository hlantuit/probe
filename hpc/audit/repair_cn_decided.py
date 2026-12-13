"""One-off repair after the rebuild of 2026-10-27: corrections.cn_decided overrode C/N codes that cn_basis had just decided from the
column's own numbers (the Mahony thesis: 66 ratios that equal TC/TN by mass once its %C was loaded). corrections.py no longer does
this; this restores the cn_basis code on the rows that carry both marks and drops the cn_decided note. Run when no job writes the DB.
  $PY hpc/audit/repair_cn_decided.py [--db db/psdb.gpkg] [--dry-run]
"""
import argparse
import re
import sqlite3
from collections import Counter

ap = argparse.ArgumentParser()
ap.add_argument("--db", default="db/psdb.gpkg")
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()
c = sqlite3.connect(a.db, timeout=600)
n = Counter()
for mid, var, qn in c.execute("SELECT measurement_id, variable_code, qc_note FROM measurement WHERE qc_note LIKE '%[audit-fix:cn_basis]%' "
                              "AND qc_note LIKE '%[audit-fix:cn_decided]%'").fetchall():
    m = re.search(r"\s*\|?\s*\[audit-fix:cn_decided\] was (\w+):[^|]*", qn)
    if not m:
        continue
    c.execute("UPDATE measurement SET variable_code = ?, qc_note = ? WHERE measurement_id = ?", (m.group(1), qn.replace(m.group(0), ""), mid))
    n[f"{var} -> {m.group(1)}"] += 1
print(dict(n))
c.rollback() if a.dry_run else c.commit()
