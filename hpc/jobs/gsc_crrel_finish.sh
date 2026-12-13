#!/bin/bash
# Closing checks of the GSC / CRREL harvest, run ONCE on an Albedo login node in the work mirror, after the files that changed since 2026-10-14 00:10 were pushed
# (hpc/fetch_gsc.py, hpc/fetch_crrel.py, hpc/jobs/gsc_harvest.sbatch, hpc/jobs/gsc_crrel_chain.sh, hpc/jobs/gsc_crrel_finish.sh, hpc/tests/test_canada_of6041_datum.py).
#   bash hpc/jobs/gsc_crrel_finish.sh
# It only reads and rewrites summaries (no network, no job is submitted): job states, the logs of the second text pass and of the screening, the screening
# answers for gsc and crrel, the old-versus-new comparison of the Open File 6041 datum change (job psdb_canada_of6041_test), and the refreshed
# hpc/out/summary_gsc.json / summary_crrel.json / helpers_*.csv / extract_doc_lists/{gsc,crrel}.csv (python hpc/fetch_*.py lists). Finally it removes its test leftovers.
source /path/to/psdb/hpc/common.sh
unset MAILTO
cd "$PSDB"
echo "=== jobs of the chains (state, elapsed, exit code)"
sacct -u $USER -S 2026-10-13T20:00 -X -n -P -o JobID,JobName,State,Elapsed,ExitCode | grep -E "gsc|crrel|screen_ft|canada_of6041|export_mdb"
echo; echo "=== still queued or running"; squeue -u $USER -h -o "%.10i %.26j %.8T %.10M %R" | grep -E "gsc|crrel|screen_ft|canada" || echo "(none)"
echo; echo "=== second GSC text pass (psdb_gsc_text2): tail"; tail -n 4 $DATA/logs/psdb_gsc_text2_*.out 2>/dev/null | cut -c1-240
echo; echo "=== screening (psdb_screen_ft): tail"; tail -n 4 $(ls -t $DATA/logs/psdb_screen_ft_*.out 2>/dev/null | head -1) 2>/dev/null | cut -c1-240
echo; echo "=== screening answers per corpus"
"$PY" -I - <<'EOF'
import collections, json, os
out = os.path.join(os.environ["PSDB"], "hpc", "out", "screen_fulltext.jsonl")
c = collections.Counter()
for line in open(out, encoding="utf-8"):
    r = json.loads(line)
    c[(r["corpus"], r["has_sample_tables"])] += 1
for k in sorted(c):
    print(f"  {k[0]:22s} {k[1]:12s} {c[k]:6d}")
EOF
echo; echo "=== Open File 6041 datum change: old versus new build on scratch databases"
grep -v '^quota' $(ls -t $DATA/logs/psdb_canada_of6041_test_*.out 2>/dev/null | head -1) 2>/dev/null | cut -c1-400
echo; echo "=== refreshed lists and summaries"
"$PY" hpc/fetch_gsc.py lists | tail -n 3 | cut -c1-200
"$PY" hpc/fetch_crrel.py lists | tail -n 3 | cut -c1-200
ls -la hpc/out/summary_gsc.json hpc/out/summary_crrel.json hpc/out/helpers_gsc.csv hpc/out/helpers_crrel.csv hpc/extract_doc_lists/gsc.csv hpc/extract_doc_lists/crrel.csv | awk '{print $5, $9}'
echo; echo "=== cleanup of test leftovers"
rm -f hpc/_cmp_canada.py
rm -rf "$DATA/probe/canada_test" "$DATA/probe/gsc_partial_test"
echo done
