#!/bin/bash
# Fetch the dataset the current TPDC login holds into $DATA/raw/tpdc/tpdc_<id>/ as a Slurm job that retries while the servers are full.
# The login is copied to a file of its own (mode 600) for the job, so a new login sent meanwhile cannot replace it; the copy is removed after success.
#   bash hpc/tpdc_get.sh <tpdc dataset id>
set -e
id="$1"; [ -n "$id" ] || { echo "usage: tpdc_get.sh ID"; exit 2; }
umask 077
K=~/.config/psdb/tpdc_${id:0:8}.env
grep -E "^TPDC_FTP_(USER|PASSWORD)=" ~/.config/psdb/tdm_keys.env > "$K"
cd /path/to/psdb
sbatch --parsable -J "psdb_tpdc_${id:0:8}" -A perm_ag_coas.perm_ag_coas -p smp --qos=12h -t 04:00:00 -c 2 --mem=8G \
  -o /path/to/psdb_data/logs/%x_%j.out --wrap "source hpc/common.sh; cd \$PSDB; set -a; . $K; set +a; \
for i in \$(seq 1 60); do for h in ftp3.tpdc.ac.cn ftp2.tpdc.ac.cn; do \$PY hpc/tpdc_ftp_fetch.py --host \$h --dataset $id > /tmp/tpdc_\$SLURM_JOB_ID.log 2>&1; \
tail -3 /tmp/tpdc_\$SLURM_JOB_ID.log; grep -q downloaded_gb /tmp/tpdc_\$SLURM_JOB_ID.log && { rm -f $K; exit 0; }; done; sleep 120; done; exit 1"
