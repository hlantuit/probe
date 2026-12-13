#!/bin/bash
# Submits the whole extraction as a chain: tables (CPU) -> map (GPU) -> load (CPU). Prints the job ids. Run on a login node:
#   bash /path/to/psdb/hpc/jobs/extract_tables_chain.sh [SOILS_JOB_ID]
# SOILS_JOB_ID (optional): the load job also waits for that job (the soils adapter), as the run order of the database requires.
# Corpora: every document that hpc/out/screen_fulltext.jsonl marks yes or likely, in lit, harvest_ipa_reports, harvest_icop, bzpm and ru.
#   CORPORA=ru,bzpm bash .../extract_tables_chain.sh      only those corpora (a later pass, after their screening jobs have finished)
# The stages are resumable and only take what is screened and not done yet, so the chain can simply be submitted again whenever the
# screening of another corpus has finished. Nothing else is touched: scope_check.sbatch is submitted by hand afterwards with
# --dependency=afterok:<load job id>.
J=/path/to/psdb/hpc/jobs
[ -n "$CORPORA" ] && export EXTRACT_ARGS="--corpora-only $CORPORA $EXTRACT_ARGS"
j1=$(sbatch --parsable "$J/extract_tables_cpu.sbatch") || exit 1
j2=$(sbatch --parsable --dependency=afterok:$j1 "$J/extract_tables_gpu.sbatch") || exit 1
dep="afterok:$j2"
[ -n "$1" ] && dep="$dep,afterany:$1"          # the previous writer only has to have ended (2026-10-14; was afterok)
j3=$(sbatch --parsable --dependency=$dep "$J/extract_tables_load.sbatch") || exit 1
echo "tables (CPU): $j1"
echo "map    (GPU): $j2   afterok $j1"
echo "load   (CPU): $j3   $dep"
echo "then:  sbatch --dependency=afterok:$j3 $J/scope_check.sbatch"
