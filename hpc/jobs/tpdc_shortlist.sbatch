#!/bin/bash
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:10:00
#SBATCH -c 1
#SBATCH --mem=2G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Builds the TPDC short list from the local-model screening and mails it to the authors (the authors asked for it, 2026-10-13).
#   sbatch --dependency=afterok:<psdb_screen_disc job> hpc/jobs/tpdc_shortlist.sbatch
source /path/to/psdb/hpc/common.sh
cd "$PSDB"
"$PY" hpc/tpdc_shortlist.py > hpc/out/tpdc_shortlist.txt || exit 1
mail -s "PSDB: TPDC short list - $(tail -1 hpc/out/tpdc_shortlist.txt)" -a hpc/out/tpdc_shortlist.csv "$MAILTO" \
  < hpc/out/tpdc_shortlist.txt
