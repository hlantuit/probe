#!/bin/bash
#SBATCH -J psdb_link_test
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:30:00
#SBATCH -c 2
#SBATCH --mem=12G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Synthetic tests of hpc/linkage.py (every detector, every identity rule, idempotency, unique counts, a generated-truth benchmark). Builds its own
# throw-away databases in a temp directory; never touches db/psdb.gpkg.
#   sbatch /path/to/psdb/hpc/jobs/linkage_test.sbatch
source /path/to/psdb/hpc/common.sh
cd "$PSDB"
"$PY" -u hpc/tests/test_linkage.py
