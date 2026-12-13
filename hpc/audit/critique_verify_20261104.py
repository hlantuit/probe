"""Spot-check the two independent critiques of 2026-11-04 (critique_2026-11-04/) against the DB. Read-only.
Run from PSDB:  python -B hpc/audit/critique_verify_20261104.py
"""
import sqlite3
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()

print("== 1. LOI as given in the Palmtag compilation")
for r in q("""SELECT variable_as_given, COUNT(*), ROUND(AVG(value_norm),2) FROM measurement
              WHERE variable_code='loss_on_ignition' AND source_id LIKE 'src:bolin:palmtag%' GROUP BY 1"""):
    print("  ", r)
print("  LOI as given, all sources, containing 950/900/1000:")
for r in q("""SELECT variable_as_given, source_id, COUNT(*) FROM measurement WHERE variable_code='loss_on_ignition'
              AND (variable_as_given LIKE '%950%' OR variable_as_given LIKE '%900%' OR variable_as_given LIKE '%1000%') GROUP BY 1,2"""):
    print("  ", r)
print("  material_oc notes on Palmtag samples:",
      q("""SELECT COUNT(DISTINCT s.sample_id) FROM sample s JOIN measurement m USING(sample_id)
           WHERE m.source_id LIKE 'src:bolin:palmtag%' AND s.note LIKE '%material_oc%'"""))

print("== 2. censoring in core")
for r in q("SELECT censoring, COUNT(*), SUM(value_norm IS NULL), SUM(detection_limit IS NOT NULL) FROM measurement GROUP BY 1"):
    print("  ", r)

print("== 3. statistic column")
for r in q("SELECT statistic, COUNT(*) FROM measurement GROUP BY 1 ORDER BY 2 DESC"):
    print("  ", r)

print("== 4. ph_sediment as given (top)")
for r in q("SELECT variable_as_given, COUNT(*) FROM measurement WHERE variable_code='ph_sediment' GROUP BY 1 ORDER BY 2 DESC LIMIT 12"):
    print("  ", r)

print("== 5. tables present")
print("  ", [r[0] for r in q("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('identity_assertion','physical_entity','aggregate','alternate_identifier','age_assignment')")])
for t in ("identity_assertion", "physical_entity", "aggregate", "age_assignment"):
    try:
        print("  ", t, q(f"SELECT COUNT(*) FROM {t}"))
    except Exception as e:
        print("  ", t, e)
