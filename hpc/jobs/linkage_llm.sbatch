#!/bin/bash
#SBATCH -J psdb_linkage_llm
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 03:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# OPTIONAL metadata-only second opinion on the 'possible' pairs of hpc/out/linkage_review.csv (needs hpc/jobs/linkage.sbatch to have run). Same
# container and model as psdb_screen_abs / psdb_scope_llm (vLLM, Qwen3-32B, tensor parallel 2, 0.82, eager). The model sees labels, sites,
# titles, positions, dates, depth ranges and variable NAMES, never a measured value; its verdicts go to hpc/out/linkage_llm.jsonl and to the extra
# columns of hpc/out/linkage_review_llm.csv. Nothing is asserted from the model alone; linkage_review.csv is never changed.
#   sbatch --dependency=afterok:<linkage job> /path/to/psdb/hpc/jobs/linkage_llm.sbatch
# Does not touch db/psdb.gpkg, so it may run beside other jobs. A small test on the output of a test run (30 min, 40 pairs):
#   sbatch -J psdb_link_llmtest --qos=30min -t 00:30:00 --export=ALL,LINKAGE_OUT=$DATA/linkage/out_test,LINKAGE_LLM_MAX=40 hpc/jobs/linkage_llm.sbatch
source /path/to/psdb/hpc/common.sh
export LINKAGE_OUT="${LINKAGE_OUT:-$PSDB/hpc/out}"            # where linkage.py wrote linkage_review.csv (a test run writes elsewhere)
module load apptainer/1.3.6
"$PY" "$PSDB/hpc/linkage_llm.py" --selftest || exit 3
"$PY" "$PSDB/hpc/linkage_llm.py" --prepare --max "${LINKAGE_LLM_MAX:-20000}"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
apptainer exec --nv --bind "$PSDB","$DATA","$LINKAGE_OUT" --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME",LINKAGE_OUT="$LINKAGE_OUT" \
  "$VLLM_SIF" python3 "$PSDB/hpc/linkage_llm.py" --run
rc=$?
"$PY" "$PSDB/hpc/linkage_llm.py" --merge
exit $rc
