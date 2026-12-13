#!/bin/bash
#SBATCH -J psdb_gsc_harvest
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 10:00:00
#SBATCH -c 2
#SBATCH --mem=8G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# GSC harvest after `fetch_gsc.py enumerate` and a first `fetch_gsc.py files` (see the header of hpc/fetch_gsc.py):
#   select    series and ids settled from the names of the files in the records (of_4924.zip, cr_2008_20.pdf ...); ids stay sticky once a download exists
#   parents   chapters whose record has no file: fetch the volume record that carries the PDF
#   select    parents become selected
#   files     bitstreams of the parents (the records listed before are skipped); members of the zip archives
#   download  PDFs -> $DATA/pdf/gsc, data appendices -> $DATA/raw/gsc/<id>/ (2.5 s between requests, robots.txt obeyed, no contact address in the User-Agent;
#             PDFs up to 150 MB, zips up to 400 MB whole, larger zips member by member through HTTP Range)
#   download  second pass: PDFs up to 250 MB (whole Current Research volumes are 150-200 MB) and up to 20 PDFs per record
#   adopt     every report-like PDF inside the unpacked archives (chapters of a Bulletin CD, microfiche scans of the Mackenzie Valley Geotechnical Data Bank)
#             becomes a further document <id>_dN.pdf of $DATA/pdf/gsc (hard links)
#   lists     hpc/extract_doc_lists/gsc.csv, hpc/out/helpers_gsc.csv, hpc/out/gsc_selected_report.csv, hpc/out/summary_gsc.json
#   sbatch hpc/jobs/gsc_harvest.sbatch [--dependency=afterok:<job of the first files listing>]
# Every step is resumable: a job that ends early is submitted again unchanged.
source /path/to/psdb/hpc/common.sh
unset MAILTO
space_guard
cd "$PSDB"
for step in "select" "parents" "select" "files" "download" "download --max-pdf-mb 250 --max-pdfs 20" "adopt" "lists"; do
  echo "=== fetch_gsc.py $step  $(date +%H:%M:%S)"
  "$PY" hpc/fetch_gsc.py $step || { echo "STEP FAILED: $step"; exit 1; }
done
space_guard
