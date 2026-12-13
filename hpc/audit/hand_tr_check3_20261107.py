"""(2026-11-07, read-only) A2H12V928: are the samples positioned at the unit depth ('Depth, cm') or the sample depth ('Sample depth, cm')?"""
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
q = lambda s, *a: con.execute(s, a).fetchall()
print([r[1] for r in q("PRAGMA table_info(position)")])
for r in q("""SELECT s.label, s.sample_id, COUNT(m.measurement_id), GROUP_CONCAT(m.variable_code||'='||m.value_as_given, ' ')
              FROM sample s JOIN measurement m USING(sample_id) WHERE s.sf_id='sf:SRPW23JP695M' AND m.source_id='src:adc:A2H12V928' GROUP BY s.sample_id"""): print(r)
for r in q("SELECT * FROM position WHERE entity_id IN (SELECT sample_id FROM sample WHERE sf_id='sf:SRPW23JP695M') LIMIT 12"): print(r)
n = q("""SELECT COUNT(*), SUM(c > 1) FROM (SELECT s.sample_id, COUNT(*) c FROM sample s JOIN measurement m USING(sample_id)
         WHERE m.source_id='src:adc:A2H12V928' AND m.variable_code='excess_ice_content' GROUP BY s.sample_id)""")
print("A2H12V928 samples with EIC, of which with >1 EIC value:", n)
for r in q("""SELECT occ.extra_as_given FROM occurrence occ WHERE occ.entity_id IN (SELECT sample_id FROM sample WHERE sf_id='sf:SRPW23JP695M') LIMIT 3"""): print(str(r)[:400])
