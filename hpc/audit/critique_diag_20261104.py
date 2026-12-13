"""Diagnostics for the fixes of the two critiques of 2026-11-04 (critique_2026-11-04/). Read-only.
Run from PSDB:  python -B hpc/audit/critique_diag_20261104.py
"""
import sqlite3
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()


def hdr(t):
    print(f"\n== {t}")


hdr("lt rows: how the bound is stored")
for r in q("""SELECT variable_code, value_as_given, value_num, value_norm, value_low, value_high, value_low_norm, value_high_norm,
              detection_limit, unit_as_given, unit_norm, normalisation FROM measurement WHERE censoring='lt' LIMIT 6"""):
    print("  ", r)
print("  lt with value_high_norm:", q("SELECT COUNT(*), SUM(value_high_norm IS NOT NULL), SUM(value_high IS NOT NULL), SUM(value_num IS NOT NULL) FROM measurement WHERE censoring='lt'"))
hdr("gt rows")
for r in q("SELECT variable_code, value_as_given, value_num, value_norm, value_low_norm, detection_limit, unit_norm FROM measurement WHERE censoring='gt' LIMIT 3"):
    print("  ", r)

hdr("schemas")
for t in ("identity_assertion", "physical_entity", "aggregate", "alternate_identifier", "position", "site"):
    print("  ", t, [r[1] for r in q(f"PRAGMA table_info({t})")])
print("  identity_assertion sample:", q("SELECT * FROM identity_assertion LIMIT 2"))
print("  physical_entity sample:", q("SELECT * FROM physical_entity LIMIT 2"))
print("  position axes:", q("SELECT axis, COUNT(*) FROM position GROUP BY 1"))
print("  depth_zero_ref:", q("SELECT depth_zero_ref, COUNT(*) FROM sampling_feature GROUP BY 1 ORDER BY 2 DESC LIMIT 15"))

hdr("ENA depths")
for r in q("""SELECT o.source_id, COUNT(*), MAX(p.value), MAX(p.bottom), p.unit FROM position p JOIN occurrence o ON o.entity_kind='sample' AND o.entity_id=p.sample_id
              WHERE o.source_id LIKE '%ena%' AND p.axis='depth_below_surface' GROUP BY 1, 5 ORDER BY 2 DESC LIMIT 8"""):
    print("  ", r)

hdr("huge dry-basis water / ice contents")
for r in q("""SELECT m.source_id, m.variable_code, s.material_type_code, COUNT(*), MAX(m.value_norm) FROM measurement m JOIN sample s USING(sample_id)
              WHERE m.variable_code IN ('water_content_gravimetric_dry','ice_content_gravimetric','ice_content_gravimetric_dry','ice_content_unspecified','water_content_unspecified')
              AND m.value_norm > 1000 GROUP BY 1,2,3 ORDER BY 4 DESC LIMIT 15"""):
    print("  ", r)
print("  variable codes with 'ice' or 'water_content':", [r[0] for r in q("SELECT DISTINCT variable_code FROM measurement WHERE variable_code LIKE '%ice%' OR variable_code LIKE 'water_content%'")])

hdr("pH as given -> medium")
for r in q("SELECT variable_code, variable_as_given, COUNT(*) FROM measurement WHERE variable_code LIKE 'ph%' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 40"):
    print("  ", r)

hdr("statistics datasets")
for r in q("""SELECT source_id, substr(citation,1,160) FROM source WHERE citation LIKE '%statistic%' OR citation LIKE '%Descriptive%' OR citation LIKE '%summary%' LIMIT 20"""):
    print("  ", r)

hdr("variable definitions with internal notes")
for r in q("""SELECT code, definition FROM vocab_term WHERE slot='variable' AND (definition LIKE '%units.py%' OR definition LIKE '%loader%' OR definition LIKE '%TODO%'
              OR definition LIKE '%alias%' OR definition LIKE '%adapter%' OR definition LIKE '%.py%') LIMIT 8"""):
    print("  ", r[0], "|", (r[1] or "")[:300])
print("  n:", q("""SELECT COUNT(*) FROM vocab_term WHERE slot='variable' AND (definition LIKE '%units.py%' OR definition LIKE '%loader%' OR definition LIKE '%TODO%'
              OR definition LIKE '%alias%' OR definition LIKE '%adapter%' OR definition LIKE '%.py%')"""))

hdr("radiocarbon error variable, lab codes")
print("  ", q("SELECT variable_code, COUNT(*), SUM(lab_sample_code IS NOT NULL), SUM(uncertainty IS NOT NULL) FROM measurement WHERE variable_code LIKE 'radiocarbon%' OR variable_code LIKE '%age%' GROUP BY 1"))

hdr("other descriptive / error variables named *_error or *_sd")
print("  ", q("SELECT variable_code, COUNT(*) FROM measurement WHERE variable_code LIKE '%error%' OR variable_code LIKE '%_sd' OR variable_code LIKE '%uncert%' GROUP BY 1"))

hdr("sorting, d13C, grain density, pH 0")
print("  ", q("SELECT variable_code, COUNT(*), MIN(value_norm), MAX(value_norm) FROM measurement WHERE variable_code LIKE '%sort%' OR variable_code LIKE 'd13c%' OR variable_code LIKE 'd2h%' OR variable_code LIKE 'd18o%' OR variable_code='grain_density' GROUP BY 1"))
print("  grain_density by source:", q("SELECT source_id, COUNT(*), MIN(value_norm), MAX(value_norm) FROM measurement WHERE variable_code='grain_density' GROUP BY 1"))

hdr("negative grain-size fractions")
for r in q("""SELECT source_id, variable_code, statistic, censoring, is_derived, qc_flag, COUNT(*) FROM measurement WHERE value_norm < 0
              AND (variable_code LIKE '%fraction%') GROUP BY 1,2,3,4,5,6"""):
    print("  ", r)

hdr("Palmtag MAT_SED with TOC >= 17")
for r in q("""SELECT s.sample_id, m.variable_as_given, m.value_norm, m.qc_flag, m.is_derived, substr(s.note, 1, 200) FROM sample s JOIN measurement m USING(sample_id)
              WHERE m.source_id LIKE 'src:bolin:palmtag%' AND s.material_type_code='MAT_SED' AND m.variable_code='total_organic_carbon' AND m.value_norm >= 17 LIMIT 5"""):
    print("  ", r)

hdr("source parent / Palmtag reference columns")
print("  ", q("SELECT COUNT(*), SUM(parent_source_id IS NOT NULL) FROM source"))
print("  ", [r[1] for r in q("PRAGMA table_info(source)")])
