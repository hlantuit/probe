"""Dry run of an edited scope_check.feature_rule_rows against the current hpc/out/scope_sampling_features.csv (borehole rule rows only):
holes and samples newly out or back in, per source and reason, and the state of named holes. Read-only.
Run on Albedo (psdb env): python hpc/audit/compare_scope_rule.py [LABEL ...]"""
import csv
import sqlite3
import sys
from collections import Counter
from pathlib import Path

HPC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HPC))
import scope_check as SC

db = "db/psdb.gpkg"
cur = {r["sf_id"]: r for r in csv.DictReader(open(HPC / "out" / "scope_sampling_features.csv", encoding="utf-8")) if "borehole rule" in (r.get("evidence") or "")}
new = {r["sf_id"]: r for r in SC.feature_rule_rows(db) if "borehole rule" in r["evidence"]}
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
n = Counter(dict(c.execute("SELECT sf_id, count(*) FROM sample GROUP BY sf_id")))
lab = dict(c.execute("SELECT sf_id, label_as_given FROM sampling_feature"))
added, dropped = [s for s in new if s not in cur], [s for s in cur if s not in new]
why = lambda e: "water" if "water-bearing" in e else "unfrozen" if "unfrozen to" in e else "seasonal"
print(f"current {len(cur)} holes out; new {len(new)}; newly out {len(added)} holes / {sum(n[s] for s in added)} samples; back in {len(dropped)} / {sum(n[s] for s in dropped)}")
print("newly out by source and reason:", Counter((new[s]['source_ids'].split(':')[1], why(new[s]['evidence'])) for s in added))
wat = [s for s in added if why(new[s]["evidence"]) == "water"]
for s in wat[:8]:
    print("  water:", lab.get(s), n[s], new[s]["evidence"][-70:])
names = set(sys.argv[1:])
for s, l in lab.items():
    if l and l.split()[0] in names:
        print(f"{l}: {'OUT ' + new[s]['evidence'][-80:] if s in new else 'in'} (was {'out' if s in cur else 'in'}), {n[s]} samples")
