"""Did the 17 % / 30 % material cut read Palmtag LOI950 as organic matter? (critique B finding 2, 2026-11-04). Read-only."""
import sqlite3
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
rows = c.execute("""SELECT DISTINCT s.sample_id, s.material_type_code, s.note FROM sample s JOIN measurement m USING(sample_id)
    WHERE m.source_id LIKE 'src:bolin:palmtag%' AND s.note LIKE '%material_oc%'""").fetchall()
loi = {}
for sid, vag, v in c.execute("""SELECT sample_id, variable_as_given, value_norm FROM measurement
        WHERE source_id LIKE 'src:bolin:palmtag%' AND variable_code IN ('loss_on_ignition','total_organic_carbon','organic_carbon_from_loi','total_carbon')"""):
    loi.setdefault(sid, []).append((vag[:12], v))
for sid, mat, note in rows:
    seg = [p for p in (note or "").split("[") if "material_oc" in p]
    print(sid, mat, seg[-1][:150] if seg else "", loi.get(sid))
