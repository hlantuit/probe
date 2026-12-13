#!/bin/bash
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 12:00:00
#SBATCH -c 8
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Generic runner for the download scripts: sbatch -J psdb_<name> fetch.sbatch <script.py> [args]
source /path/to/psdb/hpc/common.sh
[ "${WAIT_TRANSFER:-0}" = 1 ] && wait_for_transfer
space_guard
cd "$PSDB"
"$PY" "$@"
rc=$?
space_guard
exit $rc
