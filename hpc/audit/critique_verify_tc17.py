"""Samples moved out of MAT_ORG on an LOI < 30 % while a measured total C >= 17 % exists on the same sample (2026-11-04). Read-only."""
import sqlite3
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
print("variable_code of Palmtag 'C ea':", c.execute("SELECT DISTINCT variable_code, variable_as_given FROM measurement WHERE source_id LIKE 'src:bolin:palmtag%' AND variable_as_given LIKE 'C ea%'").fetchall())
r = c.execute("""SELECT m.source_id, COUNT(DISTINCT s.sample_id) FROM sample s JOIN measurement m USING(sample_id)
    WHERE s.note LIKE '%material_oc] was MAT_ORG: loss on ignition%' AND m.variable_code='total_carbon' AND m.value_norm >= 17
    GROUP BY 1 ORDER BY 2 DESC""").fetchall()
print("demoted on LOI with TC >= 17, by source:", r, "total", sum(x[1] for x in r))
print("all demoted on LOI:", c.execute("SELECT COUNT(*) FROM sample WHERE note LIKE '%material_oc] was MAT_ORG: loss on ignition%'").fetchone())
