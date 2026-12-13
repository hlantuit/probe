#!/bin/bash
#SBATCH -J psdb_rb_launch
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH -t 00:20:00
#SBATCH -c 1
#SBATCH --mem=2G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Starts hpc/jobs/rebuild_chain.sh from a Slurm job, so that a full rebuild can wait for other work by a dependency (e.g. the table
# re-extraction of the source-complete fixes, 2026-10-28):
#   sbatch --dependency=afterok:<job> /path/to/psdb/hpc/jobs/rebuild_launch.sbatch
# rebuild_chain.sh skips its own launcher job in its "other psdb jobs" check (SLURM_JOB_ID).
bash /path/to/psdb/hpc/jobs/rebuild_chain.sh
