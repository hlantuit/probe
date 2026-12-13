"""(2026-11-07, read-only) the A2H12V928 Anaktuvuk 2021 rows as loaded: features, intervals, samples; and the AL2 boreholes of A21V5BG5T."""
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
q = lambda s, *a: con.execute(s, a).fetchall()
sf = q("""SELECT DISTINCT sf.sf_id, sf.label_as_given, sf.lat, sf.lon, sf.location_uncertainty_m, sf.date_start FROM sampling_feature sf JOIN sample s ON s.sf_id=sf.sf_id
          JOIN occurrence o ON o.entity_id=s.sample_id WHERE o.source_id='src:adc:A2H12V928' AND (sf.label_as_given LIKE '%ARFU%' OR sf.label_as_given LIKE '%AF-1%') LIMIT 6""")
for r in sf: print(r)
sid = sf[0][0]
for r in q("SELECT interval_kind, label_as_given, substr(description_as_given,1,50), frozen_state, source_locator, strat_unit_as_given FROM interval WHERE sf_id=? LIMIT 10", sid): print(r)
for r in q("SELECT label, material_type_code, frozen_state, frozen_state_as_given, interval_id FROM sample WHERE sf_id=? LIMIT 6", sid): print(r)
for r in q("""SELECT m.variable_code, m.value_as_given, m.method_id, m.source_locator, substr(m.qc_note,1,160) FROM measurement m JOIN sample s USING(sample_id)
              WHERE s.sf_id=? LIMIT 4""", sid): print(r)
for r in q("""SELECT sf.label_as_given, sf.lat, sf.lon, s.label, m.variable_code, m.value_as_given FROM sampling_feature sf JOIN sample s ON s.sf_id=sf.sf_id
              JOIN measurement m ON m.sample_id=s.sample_id WHERE m.source_id='src:adc:A21V5BG5T' AND sf.label_as_given LIKE 'AL%' LIMIT 12"""): print(r)
