#!/bin/bash
#SBATCH -J psdb_extract_load
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 06:00:00
#SBATCH -c 4
#SBATCH --mem=48G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Stage 3 of hpc/extract_tables.py: verifies every mapping (a cited sentence must be in the text), copies the numbers from the cells, builds
# record bundles, validates them with gidb and APPENDS to db/psdb.gpkg (idempotent: a second run adds nothing). A paper whose DOI is linked to a
# dataset already in the database gets occurrences and identity assertions for the rows that match, no second copy.
# Writes hpc/out/summary_extract_tables.json, extraction_qa_sample.csv (+ _non_wiley.csv), extract_tables_unplaced.csv, extract_tables_docs.csv.
# Exit code 3 when a bundle was rejected, a value differs from its cell or a reconciliation line is unbalanced.
# RUN ORDER: after hpc/jobs soils_adapter (pangaea_adapter -> compilations_adapter -> canada_adapter -> soils_adapter -> THIS), BEFORE
# hpc/jobs/scope_check.sbatch. pangaea_adapter.py rebuilds db/psdb.gpkg, so this job has to be run again after every rebuild.
#   sbatch --dependency=afterok:<soils job>:<map job> /path/to/psdb/hpc/jobs/extract_tables_load.sbatch
#   sbatch /path/to/psdb/hpc/jobs/scope_check.sbatch    (afterok this job)
# Test runs: cp /path/to/psdb/db/psdb.gpkg /path/to/psdb_data/extract_test/test.gpkg (a few seconds), then
#            EXTRACT_ARGS="--db /path/to/psdb_data/extract_test/test.gpkg --docs LIT-a,LIT-b" with EXTRACT_WORK and PSDB_OUT
#            pointing at a scratch folder (the production database and hpc/out stay untouched; the copy holds the linked datasets, so the
#            duplicate check really runs). --ref-db only READS another database: its matches are ignored (foreign keys), do not use it.
source /path/to/psdb/hpc/common.sh
space_guard
cd "$PSDB"
"$PY" "${EXTRACT_CODE:-$PSDB/hpc}/extract_tables.py" build $EXTRACT_ARGS
rc=$?
"$PY" - <<'EOF'
import json, os
out = os.environ.get("PSDB_OUT") or os.path.join(os.environ["PSDB"], "hpc", "out")
s = json.load(open(os.path.join(out, "summary_extract_tables.json")))
keys = ("documents_processed", "tables_found", "tables_mapped_as_sample_level", "tables_loaded", "tables_not_placed_no_coordinates", "rows_loaded",
        "values_built", "rows_matched_to_an_existing_sample", "rejected_bundles", "values_checked_against_their_cell", "qa_flagged_values", "problems")
print(json.dumps({k: s.get(k) for k in keys}, indent=1))
for e in s.get("tables_with_internal_error") or []:      # the list itself, in the log: a later pass rewrites the summary (2026-10-22)
    print("INTERNAL ERROR:", e)
EOF
# each pass keeps its own copy: the forced-documents pass of a rebuild writes the same summary file right after the main pass
OUTD="${PSDB_OUT:-$PSDB/hpc/out}"
[ -n "$SLURM_JOB_ID" ] && cp -p "$OUTD/summary_extract_tables.json" "$OUTD/summary_extract_tables_${SLURM_JOB_NAME:-run}_${SLURM_JOB_ID}.json"
space_guard
exit $rc
