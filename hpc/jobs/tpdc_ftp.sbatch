#!/bin/bash
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 12:00:00
#SBATCH -c 2
#SBATCH --mem=4G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Mirror the authors' TPDC FTP download account into $DATA/raw/tpdc (datasets over 1 GB are FTP-only at TPDC).
#   sbatch -J psdb_tpdc_ftp hpc/jobs/tpdc_ftp.sbatch [--list-only]
# Credentials: stored by the authors with hpc/send_tdm_key.sh tpdc-user / tpdc-password; loaded here without echoing,
# only the two TPDC names, and unset after the run.
source /path/to/psdb/hpc/common.sh
if [ -f ~/.config/psdb/tdm_keys.env ]; then
  set -a; . <(grep -E '^(TPDC_FTP_USER|TPDC_FTP_PASSWORD)=' ~/.config/psdb/tdm_keys.env) 2>/dev/null; set +a
fi
echo "TPDC credentials loaded: user=$([ -n "$TPDC_FTP_USER" ] && echo yes || echo no) password=$([ -n "$TPDC_FTP_PASSWORD" ] && echo yes || echo no)"
space_guard
cd "$PSDB"
"$PY" hpc/tpdc_ftp_fetch.py "$@"
rc=$?
unset TPDC_FTP_USER TPDC_FTP_PASSWORD
space_guard
exit $rc
