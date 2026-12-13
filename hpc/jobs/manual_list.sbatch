#!/bin/bash
#SBATCH -J psdb_manual_list
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:20:00
#SBATCH -c 1
#SBATCH --mem=4G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Builds the manual-retrieval list after the PDF retry and emails it to the authors (who asked for it).
source /path/to/psdb/hpc/common.sh
cd "$PSDB" && "$PY" hpc/manual_retrieval_list.py
F="$PSDB/hpc/out/manual_retrieval_list.csv"
{ echo "Documents the cluster could not fetch automatically, priority 1 = abstract screening says sample data."
  echo "Please save each retrieved file under the name in the save_as column."
  echo; cat "$PSDB/hpc/out/summary_manual_retrieval.json"; } | mail -s "PSDB: documents to retrieve by hand" -a "$F" contact@example.org
