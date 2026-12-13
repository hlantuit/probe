#!/bin/bash
#SBATCH -J psdb_discover
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 10:00:00
#SBATCH -c 4
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Repository discovery on public catalogues (hpc/discover_repos.py): CPU job, internet on the compute node, no logins.
#   sbatch hpc/jobs/discover.sbatch discover            query the catalogues, de-duplicate, write hpc/out/discovery_candidates.csv (default)
#   sbatch hpc/jobs/discover.sbatch download            after the GPU screening: fetch open CSV/TSV/XLSX/zip of the yes/likely records,
#                                                       profile them, write summary_discovery.json and discovery_for_pi.csv
#   sbatch -J psdb_dryad_dl hpc/jobs/discover.sbatch download --only dryad
#                                                       only the Dryad files, after the Dryad credentials were stored (see below)
#   sbatch hpc/jobs/discover.sbatch assemble | profile | summarize     (no new queries)
# Extra options are passed on, e.g.  sbatch hpc/jobs/discover.sbatch discover --only pdc,nwt --refresh
#
# Dryad files can only be fetched with the authors' Dryad credentials (the API answers HTTP 401 to anonymous scripts). They live in
# ~/.config/psdb/tdm_keys.env (mode 600, written by hpc/set_tdm_key.sh dryad | dryad-id | dryad-secret): EITHER DRYAD_TOKEN OR
# DRYAD_CLIENT_ID + DRYAD_CLIENT_SECRET. For the download stage only those three names are read from the file, without echoing, and
# they are removed from the environment again after the run; discover_repos.py pops them from its own environment, sends them in
# a header to the Dryad host only (never on a redirect to S3) and never prints or logs them. Without them the job still runs and the
# Dryad records stay on hpc/out/discovery_for_pi.csv; `download --only dryad` can be run again once the credentials exist.
source /path/to/psdb/hpc/common.sh
[ "${WAIT_TRANSFER:-0}" = 1 ] && wait_for_transfer      # the de-duplication reads harvest_databases/raw (copied agent data)
if [ "${1:-discover}" = download ] && [ -f ~/.config/psdb/tdm_keys.env ]; then
  case "$(stat -c %a ~/.config/psdb/tdm_keys.env 2>/dev/null)" in ""|600|400) ;; *) echo "WARNING: ~/.config/psdb/tdm_keys.env is readable by others; run chmod 600 on it";; esac
  while IFS= read -r line; do
    case "$line" in
      DRYAD_TOKEN=*|DRYAD_CLIENT_ID=*|DRYAD_CLIENT_SECRET=*) export "${line%%=*}=${line#*=}" ;;
    esac
  done < ~/.config/psdb/tdm_keys.env 2>/dev/null
  echo "keys loaded: DRYAD_TOKEN=$([ -n "$DRYAD_TOKEN" ] && echo yes || echo no) DRYAD_CLIENT_ID=$([ -n "$DRYAD_CLIENT_ID" ] && echo yes || echo no) DRYAD_CLIENT_SECRET=$([ -n "$DRYAD_CLIENT_SECRET" ] && echo yes || echo no)"
fi
space_guard
cd "$PSDB"
"$PY" hpc/discover_repos.py "${@:-discover}"
rc=$?
unset DRYAD_TOKEN DRYAD_CLIENT_ID DRYAD_CLIENT_SECRET
space_guard
exit $rc
