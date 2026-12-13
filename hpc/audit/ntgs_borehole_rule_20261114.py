"""(2026-11-14, read-only) Which NTGS 2022-002 boreholes the borehole rule would mark (Eirini's Q1: apply it), with the same pre/post
logic as scope_check.feature_rule_rows, and the first logged intervals of each."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scope_check as sc  # noqa: E402

db = sys.argv[1]
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
src = "src:ntgs:2022-002"
pre, post = sc.borehole_rule(c, src, r6=False), sc.borehole_rule(c, src, r6=True)
print("boreholes judged:", len(set(pre) | set(post)))
for sf in sorted(set(pre) | set(post)):
    scope, why = pre[sf] if sf in pre and (pre[sf][0] == "other" or sf not in post) else post[sf]
    if scope == "permafrost_or_active_layer":
        continue
    lab = c.execute("SELECT label_as_given FROM sampling_feature WHERE sf_id = ?", (sf,)).fetchone()
    print("\n", sf, lab, scope, "|", why[:220])
    for r in c.execute("""SELECT i.frozen_state, substr(COALESCE(i.description_as_given, i.label_as_given, ''), 1, 90),
                                 MIN(COALESCE(p.top, p.value)), MAX(COALESCE(p.bottom, p.value))
                          FROM interval i LEFT JOIN position p ON p.interval_id = i.interval_id
                          WHERE i.sf_id = ? GROUP BY i.interval_id ORDER BY 3 LIMIT 6""", (sf,)):
        print("     ", r)
