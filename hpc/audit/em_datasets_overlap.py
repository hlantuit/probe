"""Which boreholes of the datasets E. Makopoulou found missing (2026-11-05) are already in PROBE? Read-only.
Run from PSDB:  python -B hpc/audit/em_datasets_overlap.py [db]
"""
import sqlite3
import sys

db = sys.argv[1] if len(sys.argv) > 1 else "db/psdb.gpkg"
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()


def hdr(t):
    print(f"\n== {t}", flush=True)


SF = """SELECT f.sf_id, f.label_as_given, f.lat, f.lon, f.date_start, GROUP_CONCAT(DISTINCT o.source_id)
        FROM sampling_feature f LEFT JOIN occurrence o ON o.entity_id = f.sf_id AND o.entity_kind = 'sampling_feature' WHERE {w}
        GROUP BY f.sf_id ORDER BY f.label_as_given"""
hdr("Anaktuvuk fire: features labelled AL1/AL2 (2010), AF-*, ARF23-*, ARFU*")
for r in q(SF.format(w="f.label_as_given LIKE 'AL1%' OR f.label_as_given LIKE 'AL2%' OR f.label_as_given LIKE 'ARF%'")):
    print("  ", r)
print("   AF-* features by source:", q("""SELECT o.source_id, COUNT(DISTINCT f.sf_id), MIN(f.date_start), MAX(f.date_start) FROM sampling_feature f
                                        JOIN occurrence o ON o.entity_id = f.sf_id AND o.entity_kind = 'sampling_feature'
                                        WHERE f.label_as_given LIKE 'AF-%' GROUP BY 1"""))
hdr("Anaktuvuk fire area (69.2-69.32 N, 150.5-150.85 W): every feature not labelled AF-/ARF")
for r in q(SF.format(w="f.lat BETWEEN 69.2 AND 69.32 AND f.lon BETWEEN -150.85 AND -150.5 AND f.label_as_given NOT LIKE 'AF-%' "
                       "AND f.label_as_given NOT LIKE 'ARF%'")):
    print("  ", r)
hdr("Bethel (60.75-60.85 N, 161.6-162.0 W): every feature")
for r in q(SF.format(w="f.lat BETWEEN 60.75 AND 60.85 AND f.lon BETWEEN -162.0 AND -161.6")):
    print("  ", r)
print("   features labelled BET-*:", q(SF.format(w="f.label_as_given LIKE 'BET-%' OR f.label_as_given LIKE 'BET %'")))
hdr("Cape Espenberg (66.4-66.7 N, 163.3-164.0 W): every feature")
for r in q(SF.format(w="f.lat BETWEEN 66.4 AND 66.7 AND f.lon BETWEEN -164.0 AND -163.3")):
    print("  ", r)
hdr("Vasil'chuk 939395: lab numbers and sites")
for lab in ("GIN-4967", "KIA-32235", "MAG-559", "KIA-36688", "LU-1666", "SNU02-143", "KIA 33155", "KIA-33155", "SNU02-130", "MAG-137", "Hel-3942",
            "Hel-3943", "GIN-"):
    rows = q("""SELECT m.source_id, m.sample_id, m.value_as_given, m.variable_code FROM measurement m JOIN sample s USING(sample_id)
                WHERE (s.label LIKE ? OR m.lab_sample_code LIKE ?) AND m.variable_code LIKE '%age%' LIMIT 4""",
             f"%{lab}%", f"%{lab}%") if lab != "GIN-" else []
    rows2 = q("SELECT * FROM alternate_identifier WHERE identifier LIKE ? LIMIT 4", f"%{lab}%") if lab != "GIN-" else []
    print(f"   {lab}: measurements {rows} | alt ids {rows2}")
