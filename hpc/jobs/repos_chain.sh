#!/bin/bash
# Production chain of the repository load (hpc/repos_adapter.py): run it ON albedo0, once, after the test on a copy of the database has passed.
#   bash /path/to/psdb/hpc/jobs/repos_chain.sh [JOBIDS]
# JOBIDS = the ids of the database writers still in the queue, colon-separated (e.g. 48447495:48447499); empty when none is queued or running.
# The load starts only when ALL of them have ended (afterany: a writer that stopped with a PROBLEMS list must not block it), so that two jobs never write
# db/psdb.gpkg at the same time. Then, one after the other, in the order of HPC_PLAN.md:
#   repos_adapter (load)  ->  linkage (afterany the load)  ->  scope_check (afterok)  ->  counts (afterok)  ->  export_atlas (afterok)
# Check before: squeue -u $USER (never touch or cancel a job that is not yours to touch); `ls -l hpc/out/colmap_adc_llm.jsonl` (the reviewed model proposals the load
# will use, or no file: the load then runs on the rules only).
# After: hpc/out/summary_repos.json must say rejected_bundles_total 0, reconciliation_all_balanced true, problems [] (the sbatch prints the headline).
cd /path/to/psdb || exit 1
PREV="$1"
DEP=""
[ -n "$PREV" ] && DEP="--dependency=afterany:$PREV"
L=$(sbatch --parsable $DEP hpc/jobs/repos_adapter.sbatch) || exit 1
echo "load $L"
# linkage -> obu_extent (added 2026-10-14: new sites need their Obu extent before the counts) -> scope_check -> counts -> export_atlas
bash hpc/jobs/after_load.sh $L "After the repository adapter (Arctic Data Center, NCSCD pedons, ENA / MG-RAST biosamples), linkage, Obu extent and scope check" || exit 1
