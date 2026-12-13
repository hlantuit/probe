#!/bin/bash
#SBATCH -J psdb_ru_screen_abs
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 04:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Title + abstract screening of the Russian grey-literature inventory (prefilter strong + weak) with the local Qwen3-32B.
# Needs harvest_grey_ru/inventory_all.csv and harvest_grey_ru/data/inventory_text.jsonl (job: ru_inventory.py).
# Output hpc/out/screen_ru_abstracts.jsonl (resumable: a rerun only screens what is missing).
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
apptainer exec --nv --bind "$PSDB","$DATA" --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME" \
  "$VLLM_SIF" python3 "$PSDB/hpc/screen_ru_abstracts.py"
