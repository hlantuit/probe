#!/bin/bash
#SBATCH -J psdb_screen_full
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 10:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Full-text screening of literature, ICOP and IPA texts with the local model.
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
export TP=2
export SCREEN_DIRS="$DATA/text/lit:$DATA/data/harvest_icop/text:$DATA/data/harvest_ipa_reports/text:$DATA/text/bzpm:$DATA/text/ru:$DATA/text/gsc:$DATA/text/crrel"   # bzpm = AWI report series, doc_id bzpm:<volume>; ru = Russian grey literature, doc_id ru:<inventory id>; gsc = GSC publications from OSTR, doc_id gsc:<id>; crrel = US Army CRREL / SIPRE / ACFEL reports, doc_id crrel:<id>
apptainer exec --nv --bind "$PSDB","$DATA" \
  --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME",SCREEN_DIRS="$SCREEN_DIRS" \
  "$VLLM_SIF" python3 "$PSDB/hpc/screen_fulltext.py"
