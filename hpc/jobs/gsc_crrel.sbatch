#!/bin/bash
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 12:00:00
#SBATCH -c 4
#SBATCH --mem=8G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Runner for the GSC (hpc/fetch_gsc.py) and CRREL (hpc/fetch_crrel.py) harvesters and their text steps. Same as fetch.sbatch, except that
# MAILTO is removed from the environment: the authors has not decided about sending a contact address, so no script may put it into a request.
#   sbatch -J psdb_gsc_enum  hpc/jobs/gsc_crrel.sbatch hpc/fetch_gsc.py enumerate
#   test jobs: add  --qos=30min -t 00:25:00 -c 1 --mem=4G  before the script name
source /path/to/psdb/hpc/common.sh
unset MAILTO
space_guard
cd "$PSDB"
"$PY" "$@"
rc=$?
space_guard
exit $rc
