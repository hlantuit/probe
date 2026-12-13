#!/bin/bash
#SBATCH -J psdb_repos_probe
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=30min
#SBATCH -t 00:30:00
#SBATCH -c 4
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Read-only profile of the harvested repositories (Arctic Data Center, NCDC, NSIDC, ENA / MG-RAST / GBIF, DataCite, NCSCD).
# Writes $PSDB/hpc/out/probe_repos/*.csv and prints a summary. Also installs xlrd (reads the old .xls files) once into
# $DATA/pylibs (scratch, not the conda env); hpc/repos_lib.py adds that folder to sys.path.
#   sbatch /path/to/psdb/hpc/jobs/repos_probe.sbatch [--only adc,ncdc,nsidc,bio,datacite,ncscd]
source /path/to/psdb/hpc/common.sh
space_guard
[ -d "$DATA/pylibs/xlrd" ] || "$PY" -m pip install --quiet --disable-pip-version-check --target "$DATA/pylibs" "xlrd==2.0.1"
cd "$PSDB"
"$PY" hpc/repos_probe.py "$@"
rc=$?
space_guard
exit $rc
