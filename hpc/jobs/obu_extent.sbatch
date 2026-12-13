#!/bin/bash
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:30:00
#SBATCH -c 2
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Sites inside / outside the Obu et al. (2019) permafrost extent (authors' decision 2026-10-13: exclude everything outside).
# Reads db/psdb.gpkg (read-only); run after the last loader and before dashboard/count_compilation.py.
#   sbatch -J psdb_obu_extent hpc/jobs/obu_extent.sbatch
source /path/to/psdb/hpc/common.sh
cd "$PSDB"
/path/to/conda_envs/arcticbeach/bin/python hpc/obu_extent.py "$@"
