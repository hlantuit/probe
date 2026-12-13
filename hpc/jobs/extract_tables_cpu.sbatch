#!/bin/bash
#SBATCH -J psdb_extract_tables
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 12:00:00
#SBATCH -c 16
#SBATCH --mem=48G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Stage 1 of hpc/extract_tables.py: find the tables of every screened document (yes / likely in hpc/out/screen_fulltext.jsonl) and keep
# every cell verbatim: pdfplumber on born-digital PDFs (pages named by the screening first, then all pages), '#TABLE' blocks of XML-derived
# texts, aligned plain-text tables. Output $DATA/extract_tables/tables/<doc>.json. Resumable (finished documents are skipped); needs no GPU.
#   sbatch /path/to/psdb/hpc/jobs/extract_tables_cpu.sbatch
#   EXTRACT_ARGS="--docs LIT-594861dc5d,LIT-42b82bbba4" sbatch .../extract_tables_cpu.sbatch     a small test (sbatch passes the environment on)
#   EXTRACT_ARGS="--corpus grey_ru=/path/text:/path/pdf" sbatch ...    a corpus that is coming (name=text_dir:pdf_dir[:xml_dir])
#   EXTRACT_ARGS="--redo" sbatch ...                                   redo finished documents
# Tests: EXTRACT_CODE (a folder with a changed copy of extract_tables*.py), EXTRACT_WORK and PSDB_OUT point a test run to a scratch folder instead of $DATA/extract_tables and hpc/out.
source /path/to/psdb/hpc/common.sh
space_guard
cd "$PSDB"
"$PY" "${EXTRACT_CODE:-$PSDB/hpc}/extract_tables.py" tables --workers "${WORKERS:-14}" $EXTRACT_ARGS
rc=$?
space_guard
exit $rc
