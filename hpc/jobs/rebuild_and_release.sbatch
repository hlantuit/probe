#!/bin/bash
#SBATCH -J psdb_rb_launch
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH -t 00:20:00
#SBATCH -c 1
#SBATCH --mem=2G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# (2026-11-12) A full rebuild followed by the release, in one submission: starts hpc/jobs/rebuild_chain.sh, reads the id of its
# last job (export_atlas) and queues hpc/jobs/release_after_rebuild.sh behind it (afterok). Usage:
#   sbatch [--dependency=afterany:<job>] hpc/jobs/rebuild_and_release.sbatch <release tag, e.g. 20261029>
TAG=${1:?release tag}
cd /path/to/psdb || exit 1
LOG=$(mktemp)
bash hpc/jobs/rebuild_chain.sh 2>&1 | tee "$LOG"
E=$(grep -o "export_atlas [0-9]*" "$LOG" | awk '{print $2}' | tail -1)
[ -n "$E" ] || { echo "no export_atlas job id: the rebuild did not start, no release queued"; exit 1; }
REL=$(sbatch --parsable --dependency=afterok:"$E" -A perm_ag_coas.perm_ag_coas -p smp --qos=12h -t 03:00:00 -c 4 --mem=64G \
      -J psdb_release -o /path/to/psdb_data/logs/%x_%j.out --wrap "bash hpc/jobs/release_after_rebuild.sh $TAG")
echo "release $REL queued after export_atlas $E"
