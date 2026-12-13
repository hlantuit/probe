"""(2026-11-07, read-only) how the Kanevskiy-format borehole CSVs of ADC A2H12V928 were loaded, as the model for the hand transcriptions."""
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
q = lambda s, *a: con.execute(s, a).fetchall()
print([r[1] for r in q("PRAGMA table_info(interval)")])
print([r[1] for r in q("PRAGMA table_info(sampling_feature)")])
for r in q("""SELECT sf.label_as_given, COUNT(DISTINCT i.interval_id) FROM interval i JOIN sampling_feature sf USING(sf_id)
              WHERE i.source_id='src:adc:A2H12V928' AND sf.label_as_given LIKE 'ARFU%' GROUP BY 1"""): print(r)
for r in q("""SELECT i.interval_kind, i.label_as_given, substr(i.description_as_given,1,60), i.frozen_state, i.source_locator FROM interval i JOIN sampling_feature sf USING(sf_id) WHERE i.source_id='src:adc:A2H12V928' AND sf.label_as_given='ARFU' LIMIT 4"""): print(r)
for r in q("""SELECT m.variable_code, m.value_as_given, m.method_id, substr(m.qc_note,1,200) FROM measurement m JOIN sample s USING(sample_id)
              JOIN sampling_feature sf ON sf.sf_id=s.sf_id WHERE m.source_id='src:adc:A2H12V928' AND sf.label_as_given='ARFU' LIMIT 4"""): print(r)
for r in q("""SELECT s.label, s.material_type_code, s.frozen_state, s.frozen_state_as_given, s.interval_id FROM sample s JOIN sampling_feature sf ON sf.sf_id=s.sf_id JOIN occurrence o ON o.entity_id=s.sample_id
              WHERE o.source_id='src:adc:A2H12V928' AND sf.label_as_given='ARFU' LIMIT 2"""): print(r)
for r in q("SELECT source_id, variable_code, COUNT(*) FROM measurement WHERE source_id IN ('src:adc:A2251FM9P','src:adc:A24B2X68B','src:adc:A2H12V928') GROUP BY 1,2"): print(r)
for r in q("SELECT sf.label_as_given, sf.sf_id FROM sampling_feature sf JOIN occurrence o ON o.entity_id=sf.sf_id WHERE o.source_id='src:adc:A24B2X68B' LIMIT 20"): print(r)
for r in q("""SELECT DISTINCT o.source_id, sf.label_as_given FROM sampling_feature sf JOIN sample s ON s.sf_id=sf.sf_id JOIN occurrence o ON o.entity_id=s.sample_id
              WHERE sf.label_as_given IN ('AL2-1','AL2-DOT','AL1-DOT','AL2-5','AL2-4')"""): print(r)
