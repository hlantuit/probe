#!/bin/bash
# Test load of ADC A2P55DJ80 (Bethel geotechnical reports, borehole_summary_layers) on a scratch COPY (never db/psdb.gpkg), 2026-11-05.
#   sbatch -A perm_ag_coas.perm_ag_coas -p smp --qos=12h -t 01:00:00 -c 4 --mem=48G -J psdb_emtest_load3 -o $DATA/test_em_datasets/load3_%j.out hpc/audit/em_datasets_test3.sh
source /path/to/psdb/hpc/common.sh
cd "$PSDB" || exit 1
T=$DATA/test_em_datasets
mkdir -p "$T/repos_out3" "$T/repos_bundles3"
rm -f "$T/copy3.gpkg"
"$PY" -c "import sqlite3,sys; s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True,timeout=900); d=sqlite3.connect(sys.argv[2]); s.backup(d,pages=2000); d.close()" db/psdb.gpkg "$T/copy3.gpkg"
cp -p hpc/out/colmap_adc_llm.jsonl "$T/repos_out3/" 2>/dev/null
[ -d "$DATA/pylibs/xlrd" ] && export PYTHONPATH="$DATA/pylibs${PYTHONPATH:+:$PYTHONPATH}"
for run in 1 2; do
  echo "== repository adapter, A2P55DJ80, run $run"
  "$PY" -W ignore hpc/repos_adapter.py --only adc --adc-only A2P55DJ80 --db "$T/copy3.gpkg" --out-dir "$T/repos_out3" \
        --summary "$T/repos_out3/summary_$run.json" --bundles "$T/repos_bundles3" || echo "repos_adapter exit $?"
done
"$PY" - "$T/copy3.gpkg" <<'PY'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
q = lambda s, *a: c.execute(s, a).fetchall()
S = "src:adc:A2P55DJ80"
print("source:", q("SELECT source_id, licence_code, substr(citation, 1, 120) FROM source WHERE source_id = ?", S))
print("features:", q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id = ? AND entity_kind = 'sampling_feature'", S),
      "intervals:", q("SELECT frozen_state, COUNT(*) FROM interval WHERE source_id = ? GROUP BY 1", S))
print("features with an interval:", q("SELECT COUNT(DISTINCT sf_id) FROM interval WHERE source_id = ?", S))
print("interval positions:", q("SELECT COUNT(*) FROM position p JOIN interval i USING(interval_id) WHERE i.source_id = ?", S))
print("ice in description:", q("SELECT SUM(description_as_given LIKE '%Visible_Ice_Presence=1%'), SUM(description_as_given LIKE '%Massive_Ice_Presence=1%') FROM interval WHERE source_id = ?", S))
print("sf types / dates:", q("""SELECT f.sf_type_code, COUNT(*), MIN(f.date_start), MAX(f.date_start), SUM(f.date_start IS NULL) FROM sampling_feature f
                                WHERE f.sf_id IN (SELECT sf_id FROM interval WHERE source_id = ?) GROUP BY 1""", S))
print("examples:", q("""SELECT f.label_as_given, f.lat, f.lon, f.date_start, i.frozen_state, p.top, p.bottom, p.unit, substr(i.description_as_given, 1, 120)
                        FROM interval i JOIN sampling_feature f ON f.sf_id = i.sf_id LEFT JOIN position p ON p.interval_id = i.interval_id
                        WHERE i.source_id = ? LIMIT 6""", S))
print("samples / measurements:", q("SELECT COUNT(*) FROM occurrence WHERE source_id = ? AND entity_kind = 'sample'", S), q("SELECT COUNT(*) FROM measurement WHERE source_id = ?", S))
# overlap: other sources' features within 30 m of these boreholes
fs = q("SELECT f.sf_id, f.lat, f.lon, f.label_as_given FROM sampling_feature f WHERE f.sf_id IN (SELECT sf_id FROM interval WHERE source_id = ?)", S)
near = {}
for sf, la, lo, lab in fs:
    for o in q("""SELECT DISTINCT o.source_id, f.label_as_given FROM sampling_feature f JOIN occurrence o ON o.entity_id = f.sf_id AND o.entity_kind = 'sampling_feature'
                  WHERE f.lat BETWEEN ? AND ? AND f.lon BETWEEN ? AND ? AND o.source_id <> ?""", la - 0.0003, la + 0.0003, lo - 0.0006, lo + 0.0006, S):
        near.setdefault(o[0], []).append((lab, o[1]))
print("other sources' features within ~30 m:", {k: (len(v), v[:3]) for k, v in near.items()})
print("other sources within 0.1 deg of Bethel (60.79, -161.76):", q("""SELECT o.source_id, COUNT(DISTINCT f.sf_id) FROM sampling_feature f
      JOIN occurrence o ON o.entity_id = f.sf_id AND o.entity_kind = 'sampling_feature' WHERE f.lat BETWEEN 60.69 AND 60.89 AND f.lon BETWEEN -161.96 AND -161.56
      AND o.source_id <> ? GROUP BY 1""", S))
PY
