#!/bin/bash
# (2026-11-07) test load of the three ADC packages changed today (A2H12V928 depth columns, A24B2X68B and A2251FM9P hand transcriptions)
# on a COPY of the database; never the live file.
#   sbatch -J psdb_repos_test -o $DATA/test_em_20261107/%x_%j.out -A perm_ag_coas.perm_ag_coas -p smp --qos=12h -t 01:00:00 -c 4 --mem=48G hpc/jobs/test_em_20261107.sh
source /path/to/psdb/hpc/common.sh
cd "$PSDB"
T=$DATA/test_em_20261107
mkdir -p "$T/out" "$T/b"
rm -f "$T/copy.gpkg"
"$PY" -c "import sqlite3,sys; s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True,timeout=900); d=sqlite3.connect(sys.argv[2]); s.backup(d,pages=2000); d.close()" db/psdb.gpkg "$T/copy.gpkg"
PYTHONPATH=$DATA/pylibs "$PY" -W ignore hpc/repos_adapter.py --only adc --adc-only A2H12V928,A24B2X68B,A2251FM9P --db "$T/copy.gpkg" \
    --out-dir "$T/out" --summary "$T/out/summary.json" --bundles "$T/b"
