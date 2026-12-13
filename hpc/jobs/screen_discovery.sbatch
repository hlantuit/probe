#!/bin/bash
#SBATCH -J psdb_screen_disc
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 03:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Local-LLM screening (Qwen3-32B in the vLLM container, same setup as screen_abstracts.sbatch), resumable:
#   sbatch hpc/jobs/screen_discovery.sbatch                  discovery candidates, then the BzPM volume titles (one model load)
#   sbatch hpc/jobs/screen_discovery.sbatch --task discovery | --task bzpm
# Reads hpc/out/discovery_candidates.csv (hpc/jobs/discover.sbatch discover) and hpc/out/bzpm_volumes.csv (harvest_bzpm.py list);
# writes hpc/out/discovery_screened.csv and hpc/out/bzpm_screen.jsonl.
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
apptainer exec --nv --bind "$PSDB","$DATA" --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME" \
  "$VLLM_SIF" python3 "$PSDB/hpc/screen_discovery.py" "$@"
