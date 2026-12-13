"""Look-up for the round-5 the authors scope decisions (2026-10-27): sampling features of the split sources. Read-only."""
import sqlite3, sys
from collections import Counter
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
def q(sql, *a):
    return c.execute(sql, a).fetchall()
for src in ("src:pangaea:53300", "src:pangaea:905905", "src:pangaea:941930", "src:pangaea:951122"):
    print("==", src)
    for r in q("""SELECT f.sf_id, f.label_as_given, s.material_type_code, COUNT(*), MIN(COALESCE(s.material_as_given,'')), MIN(COALESCE(s.label,'')), MAX(COALESCE(s.label,''))
                  FROM sample s JOIN sampling_feature f ON f.sf_id = s.sf_id JOIN measurement m ON m.sample_id = s.sample_id
                  WHERE m.source_id = ? GROUP BY 1, 2, 3 ORDER BY 1 LIMIT 40""", src):
        print("  ", r)
print("== PFThaw A27M0427G sites")
cols = [r[1] for r in q("PRAGMA table_info(sampling_feature)")]
print("  sf cols:", cols)
for r in q("""SELECT DISTINCT f.sf_id, f.label_as_given, f.lat, f.lon FROM measurement m JOIN sample s ON s.sample_id = m.sample_id
              JOIN sampling_feature f ON f.sf_id = s.sf_id JOIN site si ON si.site_id = f.site_id WHERE m.source_id = 'src:adc:A27M0427G' ORDER BY f.lat"""):
    print("  ", r)
print("== ELSN")
for r in q("""SELECT DISTINCT f.sf_id, f.label_as_given, m.source_id FROM sampling_feature f JOIN sample s ON s.sf_id = f.sf_id JOIN measurement m ON m.sample_id = s.sample_id
              WHERE f.label_as_given LIKE 'ELSN%' OR f.label_as_given LIKE '%Elson%'"""):
    print("  ", r)
print("== fill in Yukon/Canada material")
for r in q("""SELECT m.source_id, COUNT(DISTINCT s.sample_id), COUNT(DISTINCT s.sf_id) FROM sample s JOIN measurement m ON m.sample_id = s.sample_id
              WHERE (lower(s.material_as_given) LIKE '%fill%' ) GROUP BY 1 ORDER BY 2 DESC LIMIT 15"""):
    print("  ", r)
