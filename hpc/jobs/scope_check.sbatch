#!/bin/bash
#SBATCH -J psdb_scope
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:30:00
#SBATCH -c 2
#SBATCH --mem=8G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Scope check: classifies every source (and, where a mixed dataset's events differ, the sampling feature) as
# permafrost_or_active_layer | lake | marine | other | unclear. Reads db/psdb.gpkg and the raw PANGAEA headers, deletes nothing.
# Run it AFTER hpc/pangaea_adapter.py and hpc/compilations_adapter.py, BEFORE dashboard/count_compilation.py.
#   sbatch /path/to/psdb/hpc/jobs/scope_check.sbatch
source /path/to/psdb/hpc/common.sh
cd "$PSDB"
"$PY" hpc/scope_check.py
rc=$?
"$PY" - <<'EOF'
import json, os
s = json.load(open(os.path.join(os.environ["PSDB"], "hpc", "out", "summary_scope_check.json")))
print(json.dumps({k: s[k] for k in ("sources", "by_scope", "by_scope_and_confidence", "samples_by_scope_source_level",
                                      "sampling_feature_rows", "unclear_sources", "overrides_applied")}, indent=1))
EOF
exit $rc
