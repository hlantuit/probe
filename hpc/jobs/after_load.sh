#!/bin/bash
# The steps that follow every database load, in the order of HPC_PLAN.md: central corrections (hpc/corrections.py, audit 2026-10-16) ->
# site flags (hpc/site_location_flags.csv) -> 4e linkage -> 4g obu_extent
# -> 5 scope_check -> 6 counts -> 7 export_atlas.
# Submitted as a chain after the load job LOADID has ended (afterany: a loader that stopped with a PROBLEMS list must not block them). Run on a login node:
#   bash /path/to/psdb/hpc/jobs/after_load.sh LOADID "stage label for the counts"
# Prints the job ids on stderr and the id of the last job (export_atlas) on stdout, so that the next writer can wait for it.
cd /path/to/psdb || exit 1
[ -n "$1" ] && [ -n "$2" ] || { echo "usage: after_load.sh LOADID STAGE" >&2; exit 2; }
X=$(sbatch --parsable --dependency=afterany:$1 -J psdb_corrections hpc/jobs/fetch.sbatch hpc/corrections.py) || exit 1
F=$(sbatch --parsable --dependency=afterany:$X -J psdb_site_flags hpc/jobs/fetch.sbatch hpc/apply_site_flags.py) || exit 1
V=$(sbatch --parsable --dependency=afterany:$F -J psdb_db_versions hpc/jobs/fetch.sbatch hpc/link_db_versions.py) || exit 1
K=$(sbatch --parsable --dependency=afterany:$V hpc/jobs/linkage.sbatch) || exit 1
O=$(sbatch --parsable --dependency=afterok:$K -J psdb_obu_extent hpc/jobs/obu_extent.sbatch) || exit 1
S=$(sbatch --parsable --dependency=afterok:$O hpc/jobs/scope_check.sbatch) || exit 1
C=$(sbatch --parsable --dependency=afterok:$S -J psdb_counts hpc/jobs/fetch.sbatch dashboard/count_compilation.py --db db/psdb.gpkg --stage "$2") || exit 1
E=$(sbatch --parsable --dependency=afterok:$C -J psdb_atlas hpc/jobs/fetch.sbatch hpc/export_atlas.py) || exit 1
echo "corrections $X | site flags $F | db versions $V | linkage $K | obu_extent $O | scope_check $S | counts $C | export_atlas $E" >&2
echo "$E"
