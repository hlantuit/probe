"""(2026-11-07, read-only) what the test load of A2H12V928 / A24B2X68B / A2251FM9P put into the database copy (or the rebuilt database)."""
import sqlite3
import sys

con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
q = lambda s, *a: con.execute(s, a).fetchall()
for src in ("src:adc:A2H12V928", "src:adc:A24B2X68B", "src:adc:A2251FM9P"):
    print(src, "values by variable:", q("SELECT variable_code, COUNT(*) FROM measurement WHERE source_id = ? GROUP BY 1 ORDER BY 2 DESC", src))
    print("   intervals:", q("SELECT COUNT(*) FROM interval WHERE source_id = ?", src)[0][0],
          " samples (occurrences):", q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id = ? AND entity_kind = 'sample'", src)[0][0])
# AF-1: one sample per sample depth now (6 in the IL-WD unit 60-170)
for r in q("""SELECT s.label, p.top, p.bottom, p.unit, COUNT(m.measurement_id) FROM sample s JOIN sampling_feature sf ON sf.sf_id = s.sf_id
              JOIN measurement m ON m.sample_id = s.sample_id AND m.source_id = 'src:adc:A2H12V928'
              LEFT JOIN position p ON p.sample_id = s.sample_id
              WHERE sf.label_as_given = 'AF-1' GROUP BY s.sample_id ORDER BY p.top"""):
    print("   AF-1", r)
print("A2H12V928 samples with more than one value of a variable:",
      q("""SELECT COUNT(*) FROM (SELECT sample_id, variable_code FROM measurement WHERE source_id = 'src:adc:A2H12V928' AND sample_id IS NOT NULL
           GROUP BY 1, 2 HAVING COUNT(*) > 1)""")[0][0])
print("positions noting a spreadsheet date:", q("SELECT COUNT(*) FROM position WHERE note LIKE '%spreadsheet%'")[0][0])
for r in q("""SELECT sf.label_as_given, sf.lat, sf.lon, sf.location_uncertainty_m, s.label, m.value_as_given, p.value, p.top
              FROM measurement m JOIN sample s USING(sample_id) JOIN sampling_feature sf ON sf.sf_id = s.sf_id LEFT JOIN position p ON p.sample_id = s.sample_id
              WHERE m.source_id = 'src:adc:A24B2X68B' AND m.variable_code = 'radiocarbon_age' ORDER BY 1"""):
    print("   14C", r)
for r in q("""SELECT sf.label_as_given, sf.lat, sf.lon, COUNT(DISTINCT s.sample_id) FROM sampling_feature sf JOIN sample s ON s.sf_id = sf.sf_id
              JOIN measurement m ON m.sample_id = s.sample_id WHERE m.source_id = 'src:adc:A2251FM9P' GROUP BY 1"""):
    print("   AL", r)
print("excess-ice methods A24B2X68B:", q("SELECT method_id, COUNT(*) FROM measurement WHERE source_id='src:adc:A24B2X68B' AND variable_code='excess_ice_content' GROUP BY 1"))
