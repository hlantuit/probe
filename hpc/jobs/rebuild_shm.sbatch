#!/bin/bash
#SBATCH -J psdb_rebuild_shm
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 10:00:00
#SBATCH -c 8
#SBATCH --mem=160G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# (2026-11-19) The full rebuild and the release in ONE job, with the database in node memory. The chain of hpc/jobs/rebuild_chain.sh
# crawled on GPFS that day (the soils loader: 1.5 min on 11-14, stalled at 52 min with 70 s of CPU; random SQLite reads, see
# reference_gpfs_sqlite_random_read_crawl). Same steps and order as rebuild_chain.sh + after_load.sh + release_after_rebuild.sh, run one
# after the other: db/psdb.gpkg is a symlink to /dev/shm while the job runs, and the database is copied back at the end (also on failure).
# It does NOT take a new snapshot: the release compares with the newest one in _snapshots/, which must be the database before the rebuild.
#   sbatch hpc/jobs/rebuild_shm.sbatch 20261029
set -u
TAG=${1:?release tag, e.g. 20261029}
source /path/to/psdb/hpc/common.sh
cd "$PSDB" || exit 1
busy=$(squeue -u "$USER" -h -o "%i %j" | awk -v me="$SLURM_JOB_ID" '$1 != me {print $2}' | grep -E "^psdb_" | grep -v -E "^psdb_tpdc")
[ -z "$busy" ] || { echo "other psdb jobs are queued or running:"; echo "$busy"; exit 1; }
SHM=/dev/shm/psdb_$SLURM_JOB_ID
mkdir -p "$SHM"
LIVE=$PSDB/db/psdb.gpkg
MEM=$SHM/psdb.gpkg
restore() {                                     # the live path must never stay a dangling link
    if [ -L "$LIVE" ]; then
        if [ -f "$MEM" ]; then cp "$MEM" "$LIVE.tmp_$SLURM_JOB_ID" && rm -f "$LIVE" && mv "$LIVE.tmp_$SLURM_JOB_ID" "$LIVE" && echo "database copied back to $LIVE"
        else rm -f "$LIVE"; cp "$(ls -t _snapshots/db_before_rebuild_*.gpkg | head -1)" "$LIVE"; echo "NO DATABASE IN MEMORY: snapshot restored to $LIVE"; fi
    fi
    rm -rf "$SHM"
}
trap restore EXIT
rm -f "$LIVE" && ln -s "$MEM" "$LIVE" || exit 1
step() { local name=$1; shift; local t=$(date +%s); echo "== $(date +%H:%M:%S) $name"; "$@"; local rc=$?; echo "== $name rc=$rc $(( $(date +%s) - t )) s"; return $rc; }
must() { step "$@" || { echo "STOPPED at $1"; exit 1; }; }

# 1. loaders (afterany in the chain: a loader that stops with a problem list does not stop the next one)
must pangaea "$PY" hpc/pangaea_adapter.py --db "$MEM"
step compilations "$PY" hpc/compilations_adapter.py
step canada "$PY" hpc/canada_adapter.py
step soils "$PY" hpc/soils_adapter.py
step yukon "$PY" hpc/yukon_adapter.py
step msu "$PY" hpc/msu_tabular_adapter.py
step discovery "$PY" hpc/discovery_adapter.py --only widb,essdive
export EXTRACT_ARGS="--corpus gsc=$DATA/text/gsc:$DATA/pdf/gsc --corpus crrel=$DATA/text/crrel:$DATA/pdf/crrel"
step extract bash hpc/jobs/extract_tables_load.sbatch
HELD=$(grep -v -E "^\s*(#|$)" hpc/extract_hold_docs.txt 2>/dev/null | cut -d" " -f1)
FORCED=$(grep -v -E "^\s*(#|$)" hpc/forced_docs.txt | cut -d" " -f1 | grep -v -x -F -e "${HELD:-__none__}" | paste -sd, -)
if [ -n "$FORCED" ]; then export EXTRACT_ARGS="--docs $FORCED"; step extract_forced bash hpc/jobs/extract_tables_load.sbatch; fi
unset EXTRACT_ARGS
step repos bash hpc/jobs/repos_adapter.sbatch
# 2. after the load (after_load.sh: afterany up to the linkage, afterok from there)
step corrections "$PY" hpc/corrections.py
step site_flags "$PY" hpc/apply_site_flags.py
step db_versions "$PY" hpc/link_db_versions.py
must linkage bash hpc/jobs/linkage.sbatch
must obu_extent bash hpc/jobs/obu_extent.sbatch
must scope_check bash hpc/jobs/scope_check.sbatch
must counts "$PY" dashboard/count_compilation.py --db db/psdb.gpkg --stage "Full rebuild of $(date +%Y-%m-%d) (pangaea onwards), linkage, Obu extent and scope check"
must atlas "$PY" hpc/export_atlas.py
echo "REBUILD_DONE"
# 3. the release, its products and the supplement (reads the database in memory)
must release bash hpc/jobs/release_after_rebuild.sh "$TAG"
echo "ALL_DONE"
