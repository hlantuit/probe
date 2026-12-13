#!/bin/bash
#SBATCH -J psdb_local_llm
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 06:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Run an audit prompt file through the local model (hpc/audit/local_llm.py): sbatch -J <name> hpc/jobs/local_llm.sbatch IN.jsonl OUT.jsonl
# Same container and model as psdb_scope_llm. Resumable: a second run skips the ids already in OUT.
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
apptainer exec --nv --bind "$PSDB","$DATA" --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME" \
  "$VLLM_SIF" python3 "$PSDB/hpc/audit/local_llm.py" "$1" "$2"
