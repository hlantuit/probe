#!/bin/bash
#SBATCH -J psdb_extract_map
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 10:00:00
#SBATCH -c 16
#SBATCH --mem=64G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Stage 2 of hpc/extract_tables.py: the local LLM (vLLM container, Qwen3-32B, tensor parallel 2, gpu_memory_utilization 0.82, enforce_eager)
# writes a MAPPING for every table that stage 1 found: sample-level or not, header rows, id / feature / depth columns, variable code and
# unit per column, mass basis and site coordinates only with a quoted sentence. It never writes a value. A second, narrow question per
# measurement column that survives the code checks asks whether the column is EXACTLY that variable (verdict yes / no, stored in the record;
# stage 3 loads only the 'yes' columns; EXTRACT_ARGS="--no-verify" skips it). Output
# $DATA/extract_tables/mappings/<doc>.jsonl, one line per table, appended chunk by chunk: resumable, submit it again to continue.
# Memory: the first test used 6 GB of host memory (MaxRSS), 64 GB is generous and starts on more nodes than 160 GB did.
# Stops starting new chunks after EXTRACT_MAX_MIN minutes (default 560) so that it ends cleanly inside the 10 h limit.
#   sbatch /path/to/psdb/hpc/jobs/extract_tables_gpu.sbatch
#   EXTRACT_MAX_MIN=15 EXTRACT_ARGS="--docs LIT-594861dc5d,LIT-42b82bbba4" sbatch -t 00:30:00 .../extract_tables_gpu.sbatch    a small test
#   EXTRACT_GUIDED=1 sbatch ...    JSON-schema constrained decoding when this vLLM supports it (default off: plain JSON, one repair pass)
#   EXTRACT_STRICT_QUOTES=0 ...    (stage 3) drop only the claim whose cited sentence is missing instead of the whole mapping
# Without a GPU (prompt sizes only): python3 hpc/extract_tables.py map --dry-run 50 inside the container on any node.
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
ENVS="PSDB=$PSDB,DATA=$DATA,TP=$TP,HF_HOME=$HF_HOME,EXTRACT_GUIDED=${EXTRACT_GUIDED:-0}"
[ -n "$EXTRACT_WORK" ] && ENVS="$ENVS,EXTRACT_WORK=$EXTRACT_WORK"
[ -n "$PSDB_OUT" ] && ENVS="$ENVS,PSDB_OUT=$PSDB_OUT"
# EXTRACT_CODE: a folder with a changed copy of the extract_tables*.py files, for a test (2026-10-16); default $PSDB/hpc
apptainer exec --nv --bind "$PSDB","$DATA" --env "$ENVS" \
  "$VLLM_SIF" python3 "${EXTRACT_CODE:-$PSDB/hpc}/extract_tables.py" map --max-minutes "${EXTRACT_MAX_MIN:-560}" $EXTRACT_ARGS
exit $?
