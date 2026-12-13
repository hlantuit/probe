#!/bin/bash
# Stage 2 of the candidates fetched by hpc/fetch_new_candidates.py (2026-10-15): the open-access PDFs it saved go through the
# literature route (text, tables, GPU mapping, load, after-load) and into hpc/forced_docs.txt; then a full rebuild is queued
# behind them, which also loads the new PANGAEA datasets (pangaea_adapter.py reads harvest_databases/raw/pangaea).
# Submitted as a job:  sbatch --dependency=afterany:<fetch>:<last atlas> -J psdb_candidates_stage2 hpc/jobs/fetch.sbatch-like wrapper
# or run on a login node when nothing else writes the database:  bash hpc/jobs/candidates_stage2.sh [YYYYMMDD]
source /path/to/psdb/hpc/common.sh
cd "$PSDB" || exit 1
D=${1:-$(date +%Y%m%d)}
SRC=$DATA/pdf/candidates_$D
NEW=$(for f in "$SRC"/LIT-*.pdf; do [ -f "$f" ] || continue; i=$(basename "$f" .pdf); grep -q "^lit:$i " hpc/forced_docs.txt || echo "$i"; done | sort -u | tr '\n' ' ')
LAST=$(squeue -u "$USER" -h -o '%i %j' | awk '$2=="psdb_atlas" {print $1}' | sort -n | tail -1)
if [ -n "$NEW" ]; then
  echo "$(echo $NEW | wc -w) fetched papers: $NEW"
  for i in $NEW; do cp -n "$SRC/$i.pdf" "$DATA/pdf/lit/"; done
  $PY hpc/extract_text.py --corpus lit --src "$SRC" --dst "$DATA/text/lit" 2>&1 | tail -1 | cut -c1-200
  docs=$(for i in $NEW; do printf 'lit:%s,' "$i"; done); docs=${docs%,}
  OUT=$(EXTRACT_ARGS="--docs $docs" bash hpc/jobs/extract_tables_chain.sh $LAST) && echo "$OUT" | head -3
  J3=$(echo "$OUT" | awk '/^load/ {print $3}')
  A=$(bash hpc/jobs/after_load.sh "$J3" "Open-access candidates from the Perplexity and China searches ($D), linkage, Obu extent and scope check" | tail -1 | awk '{print $NF}')
  for i in $NEW; do echo "lit:$i candidates searches ($(date +%Y-%m-%d))"; done >> hpc/forced_docs.txt
  LAST=$A
else
  echo "no new fetched papers"
fi
# the rebuild, behind everything queued so far (rebuild_chain.sh snapshots the database first)
R=$(sbatch --parsable ${LAST:+--dependency=afterany:$LAST} -J psdb_rebuild_launcher -A perm_ag_coas.perm_ag_coas -p smp -q 30min -t 00:20:00 \
    -o "$DATA/logs/psdb_rebuild_launcher_%j.out" --wrap "bash $PSDB/hpc/jobs/rebuild_chain.sh")
echo "rebuild launcher $R (after ${LAST:-nothing})"
