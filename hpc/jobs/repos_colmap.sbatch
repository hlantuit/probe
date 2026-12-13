#!/bin/bash
#SBATCH -J psdb_colmap
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p gpu
#SBATCH --gpus=a100:2
#SBATCH --qos=12h
#SBATCH -t 02:00:00
#SBATCH -c 16
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# LLM column mapping for the repository tables (Arctic Data Center first): the local model (Qwen3-32B in the vLLM container, as psdb_screen_abs) maps
# the columns the rules of hpc/repos_colmap.py could not decide to variables of nomenclature/vocab/slot_variable.csv. It only maps columns; code
# copies every value and takes every unit from the header / EML. Output: hpc/out/colmap_adc_llm.jsonl (resumable: a rerun asks only for the columns without an
# answer, in rounds of up to 30, 8 and 3 columns), hpc/out/colmap_adc.json (reviewable merge: proposal, passed the gate or not, why not). The adapter uses a proposal
# only when it passes the gate (variable with a text-evidence rule, no veto, unit fits; see validate_llm_why in hpc/repos_colmap.py); hand-made entries in
# hpc/repos_colmap_overrides.json win. Review hpc/out/colmap_adc.json (accepted entries) BEFORE the adapter run that uses it; write proposals first to a scratch
# directory with REPOS_OUT_DIR and copy the reviewed colmap_adc_llm.jsonl to hpc/out/. After this job, rerun hpc/jobs/repos_adapter.sbatch (idempotent: new columns add
# measurements).
#   P=$(sbatch --parsable /path/to/psdb/hpc/jobs/repos_colmap_prompts.sbatch) && sbatch --dependency=afterok:$P /path/to/psdb/hpc/jobs/repos_colmap.sbatch
# Test with a few prompts first:  sbatch --qos=30min -t 00:30:00 -J psdb_colmap_test hpc/jobs/repos_colmap.sbatch --limit 5
source /path/to/psdb/hpc/common.sh
module load apptainer/1.3.6
cd "$PSDB"
[ -d "$DATA/pylibs/xlrd" ] || "$PY" -m pip install --quiet --disable-pip-version-check --target "$DATA/pylibs" "xlrd==2.0.1"
# 1. prompts for the undecided columns (CPU, psdb env); skipped when hpc/jobs/repos_colmap_prompts.sbatch has just made them
P="${REPOS_OUT_DIR:-hpc/out}/colmap_adc_prompts.jsonl"        # REPOS_OUT_DIR: write the proposals somewhere else first (review before the adapter uses them)
if [ ! -s "$P" ] || [ hpc/repos_colmap.py -nt "$P" ] || [ hpc/repos_adc.py -nt "$P" ]; then
  "$PY" -W ignore hpc/repos_adc.py prompts || exit 3
fi
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
export TP=2
# 2. the model (container python: only the standard library is imported by hpc/repos_colmap_llm.py besides vllm)
apptainer exec --nv --bind "$PSDB","$DATA" --env PSDB="$PSDB",DATA="$DATA",TP=$TP,HF_HOME="$HF_HOME" \
  "$VLLM_SIF" python3 "$PSDB/hpc/repos_colmap_llm.py" --repo adc "$@"
rc=$?
# 3. reviewable merge (CPU)
"$PY" hpc/repos_colmap_llm.py --repo adc --merge
exit $rc
