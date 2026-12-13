#!/bin/bash
#SBATCH -J psdb_linkage
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 02:00:00
#SBATCH -c 2
#SBATCH --mem=24G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Identity linkage and error detection (hpc/linkage.py): candidate pairs by space / names / campaign / citation, evidence scoring, identity_assertion
# rows (same_as, certain and probable, at feature, sample and site level), possible pairs in hpc/out/linkage_review.csv, qc_issue rows and
# hpc/out/qc_review.csv, the physical_entity view, hpc/out/summary_linkage.json and hpc/out/linkage_audit_sample.csv. Nothing is merged or deleted.
#
# It APPENDS to db/psdb.gpkg, so it must never run while a loader job writes to it: chain it behind the last loader (afterany, so that a
# loader that stopped with a PROBLEMS list does not block it):
#   sbatch --dependency=afterany:<last loader or counts job> /path/to/psdb/hpc/jobs/linkage.sbatch
# (measured 2026-10-13 on a copy of the database with 42,000 features and 341,000 samples: 2 minutes, 0.7 GB)
# Run order: loaders -> THIS -> hpc/jobs/scope_check.sbatch -> dashboard/count_compilation.py -> hpc/export_atlas.py
# Test on a COPY (30 min, reads the copy, writes beside it):
#   sbatch -J psdb_link_test --qos=30min -t 00:30:00 --mem=24G hpc/jobs/linkage.sbatch --db $DATA/linkage/psdb_copy.gpkg --out-dir $DATA/linkage/out_test
# Any argument is passed on to hpc/linkage.py (--dry-run, --no-detectors, --limit-features N, ...).
source /path/to/psdb/hpc/common.sh
space_guard
cd "$PSDB"
"$PY" hpc/linkage.py "$@"
rc=$?
OUT=$PSDB/hpc/out
for i in "$@"; do [ "$prev" = "--out-dir" ] && OUT=$i; prev=$i; done
OUT="$OUT" "$PY" - <<'EOF'
import json, os
p = os.path.join(os.environ["OUT"], "summary_linkage.json")
if os.path.exists(p):
    s = json.load(open(p))
    print(json.dumps({"blocking": s["blocking"], "scoring": s["scoring"], "assertions": s["assertions"], "detectors": s["detectors"]["hits_by_rule"],
                      "unique_counts": s["unique_counts"], "precision": s["precision"]["heldout_value_agreement"], "problems": s["problems"]}, indent=1))
EOF
space_guard
exit $rc
