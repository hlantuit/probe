"""Values per source, old snapshot vs current database (read-only): every source that lost values, and the new ones. Run after every
rebuild or re-map (lesson of 2026-10-29: a retry run replaced verified mappings and ~1,000 literature values were lost unnoticed).
  $PY hpc/audit/per_source_diff.py --old _snapshots/db_before_rebuild_<time>.gpkg [--min 1]
"""
import argparse
import sqlite3

ap = argparse.ArgumentParser()
ap.add_argument("--old", required=True)
ap.add_argument("--new", default="db/psdb.gpkg")
ap.add_argument("--min", type=int, default=1, help="report losses of at least this many values")
a = ap.parse_args()
old = sqlite3.connect(f"file:{a.old}?mode=ro", uri=True)
new = sqlite3.connect(f"file:{a.new}?mode=ro", uri=True)
q = "SELECT source_id, count(*) FROM measurement GROUP BY 1"
po, pn = dict(old.execute(q)), dict(new.execute(q))
cit = dict(new.execute("SELECT source_id, substr(citation, 1, 70) FROM source")) | dict(old.execute("SELECT source_id, substr(citation, 1, 70) FROM source"))
lost = sorted(((pn.get(s, 0) - n, s) for s, n in po.items() if po[s] - pn.get(s, 0) >= a.min))
added = sorted(((n, s) for s, n in pn.items() if s not in po), reverse=True)
print(f"values {sum(po.values())} -> {sum(pn.values())}; sources {len(po)} -> {len(pn)}")
print(f"{len(lost)} sources lost values ({sum(d for d, _ in lost)} in all):")
for d, s in lost:
    print(f"  {po[s]:>7} -> {pn.get(s, 0):>7}  {s}  {cit.get(s, '')}")
print(f"{len(added)} new sources ({sum(n for n, _ in added)} values); largest:")
for n, s in added[:30]:
    print(f"  {n:>7}  {s}  {cit.get(s, '')}")
