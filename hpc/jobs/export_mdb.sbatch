#!/bin/bash
#SBATCH -J psdb_export_mdb
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 01:00:00
#SBATCH -c 2
#SBATCH --mem=8G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# MS Access (.mdb) tables to CSV with mdbtools from conda-forge (CPU only, no database load). First run creates the environment
#   /path/to/conda_envs/mdbtools  with the micromamba that jobs/setup_ocr.sbatch left in $DATA/tools/bin (needs internet on the compute node).
# Default: GSC Open File 3912 (hpc/fetch_gsc.py download must have fetched $DATA/raw/gsc/of3912 first). Other files: pass --src / --dst.
#   sbatch -J psdb_export_mdb hpc/jobs/export_mdb.sbatch                       (of3912 -> $DATA/raw/gsc/of3912/csv, hpc/out/gsc_of3912_structure.json)
#   sbatch -J psdb_export_mdb hpc/jobs/export_mdb.sbatch --src DIR --dst DIR --summary FILE
source /path/to/psdb/hpc/common.sh
unset MAILTO
space_guard
ENV=/path/to/conda_envs/mdbtools
if [ ! -x "$ENV/bin/mdb-tables" ]; then
  MM=""
  for c in mamba micromamba conda; do
    if command -v "$c" >/dev/null 2>&1; then MM="$(command -v "$c")"; break; fi
  done
  [ -z "$MM" ] && [ -x "$DATA/tools/bin/micromamba" ] && MM="$DATA/tools/bin/micromamba"
  [ -z "$MM" ] && { echo "SETUP_FAILED: no installer (run jobs/setup_ocr.sbatch first)"; exit 1; }
  export MAMBA_ROOT_PREFIX="$DATA/tools/mamba_root"
  "$MM" create -y -p "$ENV" --override-channels -c conda-forge mdbtools || { echo "SETUP_FAILED: mdbtools env"; exit 1; }
fi
"$ENV/bin/mdb-ver" -h 2>&1 | head -2
cd "$PSDB"
if [ "$#" -eq 0 ]; then
  set -- --src "$DATA/raw/gsc/of3912" --dst "$DATA/raw/gsc/of3912/csv"
fi
"$PY" hpc/export_mdb.py --bin "$ENV/bin" "$@"
rc=$?
space_guard
exit $rc
