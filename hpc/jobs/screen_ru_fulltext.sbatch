#!/bin/bash
#SBATCH -J psdb_ru_screen_full
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 06:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Full-text screening of ONLY the Russian corpus ($DATA/text/ru, doc_id ru:<inventory id>) with hpc/screen_fulltext.py.
# Same script, same output file (hpc/out/screen_fulltext.jsonl, resumable) as jobs/screen_fulltext.sbatch, which also lists
# $DATA/text/ru. Do not run the two at the same time: both append to the same JSONL.
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
export TP=2
export SCREEN_DIRS="$DATA/text/ru"
apptainer exec --nv --bind "$PSDB","$DATA" \
  --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME",SCREEN_DIRS="$SCREEN_DIRS" \
  "$VLLM_SIF" python3 "$PSDB/hpc/screen_fulltext.py"
