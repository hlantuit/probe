#!/bin/bash
#SBATCH -J psdb_scope_llm
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 02:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# OPTIONAL second opinion on the sources hpc/scope_check.py left 'unclear' (needs hpc/out/scope_unclear.jsonl).
# Same container and model as psdb_screen_abs. The model's answers are proposals: they go to hpc/out/scope_llm.jsonl and
# to scope_sources_with_llm.csv (high-confidence answers only); scope_sources.csv is never changed.
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
apptainer exec --nv --bind "$PSDB","$DATA" --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME" \
  "$VLLM_SIF" python3 "$PSDB/hpc/scope_llm.py"
rc=$?
"$PY" "$PSDB/hpc/scope_llm.py" --merge --min-confidence high
exit $rc
