#!/bin/bash
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 10:00:00
#SBATCH -c 16
#SBATCH --mem=32G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Text of the downloaded PDFs of one corpus of the GSC / CRREL harvest ($DATA/pdf/<corpus> -> $DATA/text/<corpus>):
#   1. hpc/extract_text.py --corpus <corpus>   text layers; scans go to hpc/out/needs_ocr_<corpus>.csv
#   2. hpc/ocr_corpus.py --corpus <corpus>     Tesseract (eng, CPU) for the scans and for image-only pages of digital PDFs
#   3. hpc/fetch_<corpus>.py lists             extract_doc_lists/<corpus>.csv, helpers_<corpus>.csv, summary_<corpus>.json
#   sbatch -J psdb_gsc_text   hpc/jobs/gsc_crrel_text.sbatch gsc
#   sbatch -J psdb_crrel_text hpc/jobs/gsc_crrel_text.sbatch crrel
# Needs the OCR environment of hpc/jobs/setup_ocr.sbatch (done on 2026-10-13). Resumable: documents with a text file or an OCR manifest row are skipped.
source /path/to/psdb/hpc/common.sh
unset MAILTO
CORPUS="${1:?usage: sbatch -J psdb_<corpus>_text hpc/jobs/gsc_crrel_text.sbatch gsc|crrel}"
space_guard
cd "$PSDB"
"$PY" hpc/extract_text.py --corpus "$CORPUS"
rc1=$?
export PATH="/path/to/conda_envs/ocr/bin:$PATH" TESSDATA_PREFIX="$DATA/models/tessdata"
"$PY" hpc/ocr_corpus.py --corpus "$CORPUS" --procs "${SLURM_CPUS_PER_TASK:-8}" --mode all
rc2=$?
"$PY" "hpc/fetch_${CORPUS}.py" lists
rc3=$?
space_guard
[ $rc1 -eq 0 ] && [ $rc2 -eq 0 ] && [ $rc3 -eq 0 ]
exit $?
