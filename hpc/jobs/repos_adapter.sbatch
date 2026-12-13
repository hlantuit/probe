#!/bin/bash
#SBATCH -J psdb_repos
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 04:00:00
#SBATCH -c 4
#SBATCH --mem=48G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Loads the repositories that were harvested to harvest_databases/raw/ but are not in the database yet: Arctic Data Center packages (Kanevskiy's
# cryostratigraphy / ground-ice sets first), the NCSCD pedon table, ENA / MG-RAST biosamples; inventories (and reports) for NCDC, NSIDC, GBIF,
# DataCite. Appends to db/psdb.gpkg (idempotent), writes hpc/out/summary_repos.json. Exit code 3 + a PROBLEMS list when a repository failed, a
# bundle was rejected, a reconciliation line is unbalanced or a spot check failed, so that --dependency=afterok stops the chain.
# Run order: pangaea -> compilations -> canada -> soils -> yukon -> THIS -> scope_check -> counts. Rerun after every pangaea rebuild.
# It writes to db/psdb.gpkg, so it never runs in parallel with another database writer: chain it behind the previous writer (afterany: a
# soils / yukon problem list must not stop it, they are independent), and let scope_check follow it with afterany.
#   sbatch --dependency=afterany:<previous writer job id> /path/to/psdb/hpc/jobs/repos_adapter.sbatch [--only adc,ncscd,biosamples,ncdc,nsidc,datacite]
#   sbatch --dependency=afterany:<this job id> /path/to/psdb/hpc/jobs/scope_check.sbatch
# The whole production chain (load, linkage, scope_check, counts, export_atlas) in one go:  bash hpc/jobs/repos_chain.sh <previous writer job ids, colon-separated>
# Test on a COPY first (30 min per shard, never the live database): see the notes at the top of hpc/repos_adapter.py (--db COPY --out-dir DIR --adc-only ...).
# xlrd (reads the old .xls files of the Kanevskiy 2015 sets) is installed once into $DATA/pylibs, not into the conda env.
source /path/to/psdb/hpc/common.sh
space_guard
[ -d "$DATA/pylibs/xlrd" ] || "$PY" -m pip install --quiet --disable-pip-version-check --target "$DATA/pylibs" "xlrd==2.0.1"
cd "$PSDB"
"$PY" -W ignore hpc/repos_adapter.py "$@"
rc=$?
"$PY" - <<'EOF'
import json, os
p = os.path.join(os.environ["PSDB"], "hpc", "out", "summary_repos.json")
if os.path.exists(p):
    s = json.load(open(p))
    out = {"problems": s.get("problems"), "rejected_bundles_total": s["run"].get("rejected_bundles_total"), "reconciliation_all_balanced": s.get("reconciliation_all_balanced"),
           "db_counts": s.get("db_counts"), "repositories": {}}
    for k, v in s["repositories"].items():
        out["repositories"][k] = {"loaded": {t: n for t, n in v["loaded_this_run"].items() if n and t in ("source", "site", "sampling_feature", "interval", "sample", "measurement", "external_record", "identity_assertion")},
                                  "bundles_rejected": v["bundles"]["rejected"], "needs_a_person": len(v["mappings_that_need_a_person"])}
    print(json.dumps(out, indent=1))
EOF
space_guard
exit $rc
