#!/bin/bash
# Test loads of the datasets E. Makopoulou found missing (2026-11-05), on scratch files only (never db/psdb.gpkg):
#   1. PANGAEA 939395 alone into a fresh test database (pangaea_adapter.py recreates the file it is given)
#   2. the two new Arctic Data Center packages (A2XK84S4B Cape Espenberg, A24B2X68B Bethel) appended to a COPY of the live database
#      (online backup API: a reader, safe while nothing writes)
#   sbatch -A perm_ag_coas.perm_ag_coas -p smp --qos=12h -t 01:30:00 -c 4 --mem=48G -J psdb_emtest_load -o $DATA/test_em_datasets/load_%j.out hpc/audit/em_datasets_test.sh
source /path/to/psdb/hpc/common.sh
cd "$PSDB" || exit 1
T=$DATA/test_em_datasets
mkdir -p "$T/pg_out" "$T/repos_out" "$T/repos_bundles"
echo "== 1. PANGAEA 939395"
"$PY" -W ignore hpc/pangaea_adapter.py --db "$T/pg.gpkg" --only 939395 --out "$T/pg_out" || echo "pangaea_adapter exit $?"
echo "== 2. ADC packages on a copy of the live database"
rm -f "$T/copy.gpkg"
"$PY" -c "import sqlite3,sys; s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True,timeout=900); d=sqlite3.connect(sys.argv[2]); s.backup(d,pages=2000); d.close()" db/psdb.gpkg "$T/copy.gpkg"
cp -p hpc/out/colmap_adc_llm.jsonl "$T/repos_out/" 2>/dev/null
[ -d "$DATA/pylibs/xlrd" ] && export PYTHONPATH="$DATA/pylibs${PYTHONPATH:+:$PYTHONPATH}"
"$PY" -W ignore hpc/repos_adapter.py --only adc --adc-only A2XK84S4B,A24B2X68B --db "$T/copy.gpkg" --out-dir "$T/repos_out" \
      --summary "$T/repos_out/summary.json" --bundles "$T/repos_bundles" || echo "repos_adapter exit $?"
echo "== second run: must load nothing"
"$PY" -W ignore hpc/repos_adapter.py --only adc --adc-only A2XK84S4B,A24B2X68B --db "$T/copy.gpkg" --out-dir "$T/repos_out" \
      --summary "$T/repos_out/summary2.json" --bundles "$T/repos_bundles" || echo "repos_adapter (2nd) exit $?"
