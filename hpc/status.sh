#!/bin/bash
# Compact PSDB status for scheduled check-ins: job states, quota, and the key numbers of each job summary.
source /path/to/psdb/hpc/common.sh >/dev/null 2>&1
echo "== jobs ($(date +%H:%M))"
sacct -u $USER -S 2026-10-08T15:00 -X -n -P -o JobName,JobID,State,Elapsed | grep "^psdb_" | sort | awk -F"|" '{printf "%-18s %-9s %-12s %s\n",$1,$2,$3,$4}'
echo "== psdb queue: $(squeue -u $USER -h -t PD -o %j | grep -c ^psdb_) pending, $(squeue -u $USER -h -t R -o %j | grep -c ^psdb_) running"
echo "== arcsurf jobs left in queue: $(squeue -u $USER -h -o %j | grep -vc ^psdb_)"
echo "== quota"; "$PY" "$PSDB/hpc/space_guard.py" --tag status 2>&1 | tail -1
echo "== transfer marker: $([ -f "$DATA/data/.transfer_verified" ] && echo present || echo MISSING)"
echo "== summaries"
for f in "$PSDB"/hpc/out/summary_*.json; do
  [ -f "$f" ] || continue
  "$PY" - "$f" <<'EOF'
import json, sys
s = json.load(open(sys.argv[1], encoding="utf-8"))
keep = {k: v for k, v in s.items() if k in ("stats", "db_counts", "by_status", "by_answer", "with_abstract",
        "records_requested", "samples_in_2plus_datasets", "unmapped_values", "screened_this_run", "processed")}
print(sys.argv[1].rsplit("/", 1)[-1], json.dumps(keep)[:400])
EOF
done
echo "== last log line of running psdb jobs"
for j in $(squeue -u $USER -h -t R -o "%j_%i" | grep ^psdb_); do
  echo "$j: $(tail -n 1 "$DATA/logs/$j.out" 2>/dev/null | cut -c1-160)"
done
