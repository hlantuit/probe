#!/bin/bash
# Test of the rebuild order for the datasets of 2026-11-05 on a scratch COPY (never db/psdb.gpkg): the forced-documents extraction pass
# (the borehole-log PDFs LIT-f74a5279b7 Bethel and LIT-89a2a06723 Anaktuvuk River Fire) first, then the repository adapter for the two new
# Arctic Data Center packages, as hpc/jobs/rebuild_chain.sh runs them. Tables and mappings come from $DATA/test_em_datasets/work.
#   sbatch -A perm_ag_coas.perm_ag_coas -p smp --qos=12h -t 01:30:00 -c 4 --mem=48G -J psdb_emtest_load2 -o $DATA/test_em_datasets/load2_%j.out hpc/audit/em_datasets_test2.sh
source /path/to/psdb/hpc/common.sh
cd "$PSDB" || exit 1
T=$DATA/test_em_datasets
mkdir -p "$T/out2" "$T/repos_out2" "$T/repos_bundles2"
rm -f "$T/copy2.gpkg"
"$PY" -c "import sqlite3,sys; s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True,timeout=900); d=sqlite3.connect(sys.argv[2]); s.backup(d,pages=2000); d.close()" db/psdb.gpkg "$T/copy2.gpkg"
echo "== 1. extraction build (forced documents)"
EXTRACT_WORK=$T/work PSDB_OUT=$T/out2 "$PY" hpc/extract_tables.py build --db "$T/copy2.gpkg" --docs LIT-f74a5279b7,LIT-89a2a06723 || echo "extract build exit $?"
echo "== 2. repository adapter, the two packages"
cp -p hpc/out/colmap_adc_llm.jsonl "$T/repos_out2/" 2>/dev/null
[ -d "$DATA/pylibs/xlrd" ] && export PYTHONPATH="$DATA/pylibs${PYTHONPATH:+:$PYTHONPATH}"
"$PY" -W ignore hpc/repos_adapter.py --only adc --adc-only A2XK84S4B,A24B2X68B --db "$T/copy2.gpkg" --out-dir "$T/repos_out2" \
      --summary "$T/repos_out2/summary.json" --bundles "$T/repos_bundles2" || echo "repos_adapter exit $?"
echo "== 3. extraction build again: must add nothing"
EXTRACT_WORK=$T/work PSDB_OUT=$T/out2 "$PY" hpc/extract_tables.py build --db "$T/copy2.gpkg" --docs LIT-f74a5279b7,LIT-89a2a06723 || echo "extract build (2nd) exit $?"
