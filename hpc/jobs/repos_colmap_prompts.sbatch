#!/bin/bash
#SBATCH -J psdb_colmap_prompts
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:30:00
#SBATCH -c 4
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# CPU step in front of hpc/jobs/repos_colmap.sbatch (the GPU job): reads every table of the Arctic Data Center packages, applies the rules of
# hpc/repos_colmap.py and writes one prompt per group of at most 30 columns that no rule could decide (numeric columns only) to
# hpc/out/colmap_adc_prompts.jsonl. The GPU job skips this step when the file is newer than hpc/repos_colmap.py and hpc/repos_adc.py, so the 2 x A100
# are not held while the tables are read.
#   P=$(sbatch --parsable /path/to/psdb/hpc/jobs/repos_colmap_prompts.sbatch) && sbatch --dependency=afterok:$P /path/to/psdb/hpc/jobs/repos_colmap.sbatch
source /path/to/psdb/hpc/common.sh
[ -d "$DATA/pylibs/xlrd" ] || "$PY" -m pip install --quiet --disable-pip-version-check --target "$DATA/pylibs" "xlrd==2.0.1"
cd "$PSDB"
"$PY" -W ignore hpc/repos_adc.py prompts
