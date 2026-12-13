#!/bin/bash
# Full rebuild of db/psdb.gpkg in the run order of HPC_PLAN.md (written 2026-10-15). Run on a login node when no other job writes the database:
#   bash /path/to/psdb/hpc/jobs/rebuild_chain.sh
# 0. a snapshot of the current database (_snapshots/db_before_rebuild_<time>.gpkg)
# 1. pangaea_adapter.py (deletes and recreates the database), then every other loader one after the other: compilations (Palmtag, PermHg,
#    IRYP, Karjalainen, Davies), canada, soils, yukon, msu_tabular, discovery (wiDB, ESS-DIVE; MEGA14C left out by authors' decision), the table
#    extraction load (screened corpora + GSC + CRREL), a second load pass for the documents extracted outside the screening
#    (hpc/forced_docs.txt: theses and papers the authors dropped in incoming), the repository adapter
# 2. linkage -> obu_extent -> scope_check -> counts -> export_atlas (hpc/jobs/after_load.sh)
# afterany between loaders: one that stops with a problem does not block the next one; its summary in hpc/out says so.
source /path/to/psdb/hpc/common.sh
cd "$PSDB" || exit 1
# only PROBE's own jobs block it (2026-10-22: ArcSurf / ERA5 chains of the same account write nothing of PROBE)
busy=$(squeue -u "$USER" -h -o "%i %j" | awk -v me="${SLURM_JOB_ID:-none}" '$1 != me {print $2}' | grep -E "^psdb_" | grep -v -E "^psdb_tpdc")   # a launcher job does not block itself
[ -z "$busy" ] || { echo "other psdb jobs are queued or running, wait for them:"; echo "$busy"; exit 1; }
SNAP="_snapshots/db_before_rebuild_$(date +%Y%m%d_%H%M).gpkg"
mkdir -p _snapshots && cp -p db/psdb.gpkg "$SNAP" && echo "snapshot $SNAP"
sub() { local name=$1 dep=$2; shift 2; sbatch --parsable ${dep:+--dependency=afterany:$dep} -J "$name" hpc/jobs/fetch.sbatch "$@"; }
P=$(sub psdb_rb_pangaea "" hpc/pangaea_adapter.py) || exit 1
C=$(sub psdb_rb_compilations "$P" hpc/compilations_adapter.py) || exit 1
CA=$(sub psdb_rb_canada "$C" hpc/canada_adapter.py) || exit 1
S=$(sub psdb_rb_soils "$CA" hpc/soils_adapter.py) || exit 1
Y=$(sub psdb_rb_yukon "$S" hpc/yukon_adapter.py) || exit 1
M=$(sub psdb_rb_msu "$Y" hpc/msu_tabular_adapter.py) || exit 1
D=$(sub psdb_rb_discovery "$M" hpc/discovery_adapter.py --only widb,essdive) || exit 1
X1=$(EXTRACT_ARGS="--corpus gsc=$DATA/text/gsc:$DATA/pdf/gsc --corpus crrel=$DATA/text/crrel:$DATA/pdf/crrel" \
     sbatch --parsable --dependency=afterany:"$D" -J psdb_rb_extract hpc/jobs/extract_tables_load.sbatch) || exit 1
# (2026-10-29) a forced document on the hold list (hpc/extract_hold_docs.txt) stays out too: --docs would bypass the hold
HELD=$(grep -v -E "^\s*(#|$)" hpc/extract_hold_docs.txt 2>/dev/null | cut -d" " -f1)
FORCED=$(grep -v -E "^\s*(#|$)" hpc/forced_docs.txt | cut -d" " -f1 | grep -v -x -F -e "${HELD:-__none__}" | paste -sd, -)
X2=$X1
if [ -n "$FORCED" ]; then
  X2=$(EXTRACT_ARGS="--docs $FORCED" sbatch --parsable --dependency=afterany:"$X1" -J psdb_rb_extract_forced hpc/jobs/extract_tables_load.sbatch) || exit 1
fi
R=$(sbatch --parsable --dependency=afterany:"$X2" -J psdb_rb_repos hpc/jobs/repos_adapter.sbatch) || exit 1
echo "pangaea $P | compilations $C | canada $CA | soils $S | yukon $Y | msu $M | discovery $D | extract $X1 | extract forced $X2 | repos $R"
bash hpc/jobs/after_load.sh "$R" "Full rebuild of $(date +%Y-%m-%d) (pangaea onwards), linkage, Obu extent and scope check"
