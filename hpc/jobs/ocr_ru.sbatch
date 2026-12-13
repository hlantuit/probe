#!/bin/bash
#SBATCH -J psdb_ru_ocr
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 12:00:00
#SBATCH -c 32
#SBATCH --mem=64G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Russian OCR with Tesseract (CPU) for the Russian corpus: scanned documents (hpc/out/needs_ocr_ru.csv) and image-only pages of
# otherwise digital documents. Needs jobs/setup_ocr.sbatch once. Arguments go to hpc/ocr_ru.py:
#   sbatch hpc/jobs/ocr_ru.sbatch --mode all                      (the normal run; resumable)
#   sbatch hpc/jobs/ocr_ru.sbatch --test PDF:PAGE[@clip] ... --ref ... --numbers ...   (quality test, see the docstring of ocr_ru.py)
source /path/to/psdb/hpc/common.sh
space_guard
export PATH="/path/to/conda_envs/ocr/bin:$PATH" TESSDATA_PREFIX="$DATA/models/tessdata"
cd "$PSDB"
"$PY" hpc/ocr_ru.py --procs "${SLURM_CPUS_PER_TASK:-8}" "$@"
rc=$?
space_guard
exit $rc
