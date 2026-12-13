#!/bin/bash
#SBATCH -J psdb_bzpm_text
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 04:00:00
#SBATCH -c 4
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# AWI report series (BzPM): text of the downloaded PDFs ($DATA/pdf/bzpm -> $DATA/text/bzpm), then the hand-over counts.
# Order:  harvest_bzpm.py list -> screen_discovery.sbatch --task bzpm -> harvest_bzpm.py download -> THIS JOB -> screen_fulltext.sbatch
# (screen_fulltext.sbatch has $DATA/text/bzpm in SCREEN_DIRS; doc_id bzpm:<volume>) -> harvest_bzpm.py summary
source /path/to/psdb/hpc/common.sh
space_guard
cd "$PSDB"
"$PY" hpc/extract_text.py --corpus bzpm       # writes hpc/out/needs_ocr_bzpm.csv and summary_extract_text_bzpm.json
rc=$?
"$PY" hpc/harvest_bzpm.py summary
space_guard
exit $rc
