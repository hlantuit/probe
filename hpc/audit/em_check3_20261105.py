"""Sections 3-4 of em_check2_20261105.py (excess-ice sources, wet basis >= 100 %). Read-only. Run from PSDB."""
import sqlite3
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()
print("== 3. Excess-ice sources")
for s, n, vag in q("SELECT source_id, COUNT(*), MIN(variable_as_given) FROM measurement WHERE variable_code = 'excess_ice_content' GROUP BY 1 ORDER BY 2 DESC"):
    cit = q("SELECT substr(citation, 1, 170) FROM source WHERE source_id = ?", s)[0][0]
    rng = q("SELECT MIN(value_norm), AVG(value_norm), MAX(value_norm), SUM(value_norm < 0) FROM measurement WHERE source_id = ? AND variable_code = 'excess_ice_content'", s)[0]
    print(f"  {s} n={n} as_given={vag!r} min/mean/max/neg={tuple(round(x, 1) if isinstance(x, float) else x for x in rng)}\n     {cit}")
print("== 4. Wet-basis water contents >= 100 %")
for r in q("""SELECT source_id, COUNT(*), MIN(value_norm), MAX(value_norm), MIN(variable_as_given), MIN(qc_flag), MAX(qc_flag), SUM(value_norm = 100)
              FROM measurement WHERE variable_code = 'water_content_gravimetric_wet' AND value_norm >= 100 GROUP BY 1 ORDER BY 2 DESC"""):
    print("  ", r)
print("  wet-basis by source (top 10):", q("SELECT source_id, COUNT(*) FROM measurement WHERE variable_code = 'water_content_gravimetric_wet' GROUP BY 1 ORDER BY 2 DESC LIMIT 10"))
print("  samples with both wet and dry basis:", q("""SELECT COUNT(*) FROM (SELECT sample_id FROM measurement WHERE variable_code IN
      ('water_content_gravimetric_wet', 'water_content_gravimetric_dry') AND sample_id IS NOT NULL GROUP BY sample_id HAVING COUNT(DISTINCT variable_code) = 2)"""))
