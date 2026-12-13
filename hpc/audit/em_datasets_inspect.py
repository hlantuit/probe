"""What the test loads of 2026-11-05 put in the scratch databases (hpc/audit/em_datasets_test.sh). Read-only.
Run from PSDB:  python -B hpc/audit/em_datasets_inspect.py $DATA/test_em_datasets
"""
import sqlite3
import sys

T = sys.argv[1]
SRC = ("src:adc:A2XK84S4B", "src:adc:A24B2X68B", "src:pangaea:939395")
for db in (f"{T}/copy.gpkg", f"{T}/pg.gpkg"):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    q = lambda s, *a: c.execute(s, a).fetchall()
    for s in SRC:
        if not q("SELECT 1 FROM source WHERE source_id = ?", s):
            continue
        print(f"\n== {s} in {db.rsplit('/', 1)[-1]}")
        print("   source:", q("SELECT source_type, doi, licence_code, substr(citation, 1, 140) FROM source WHERE source_id = ?", s))
        print("   features:", q("""SELECT f.label_as_given, round(f.lat, 4), round(f.lon, 4), f.location_uncertainty_m, f.sf_type_code, COUNT(DISTINCT sm.sample_id)
                                 FROM occurrence o JOIN sample sm ON sm.sample_id = o.entity_id JOIN sampling_feature f ON f.sf_id = sm.sf_id
                                 WHERE o.source_id = ? AND o.entity_kind = 'sample' GROUP BY f.sf_id""", s))
        print("   samples by material:", q("""SELECT sm.material_type_code, sm.ice_form_code, COUNT(*) FROM sample sm JOIN occurrence o ON o.entity_id = sm.sample_id
                                           AND o.entity_kind = 'sample' WHERE o.source_id = ? GROUP BY 1, 2""", s))
        print("   samples with a depth:", q("""SELECT COUNT(DISTINCT p.sample_id) FROM position p JOIN occurrence o ON o.entity_id = p.sample_id
                                            AND o.entity_kind = 'sample' WHERE o.source_id = ? AND p.axis = 'depth_below_surface'""", s))
        print("   values by variable:", q("""SELECT variable_code, COUNT(*), MIN(value_norm), MAX(value_norm), MIN(unit_norm), SUM(is_derived), SUM(qc_flag <> 'unchecked')
                                          FROM measurement WHERE source_id = ? GROUP BY 1 ORDER BY 2 DESC""", s))
        print("   qc notes:", q("SELECT DISTINCT substr(qc_note, 1, 160) FROM measurement WHERE source_id = ? AND qc_note IS NOT NULL LIMIT 6", s))
        print("   feature notes:", q("""SELECT DISTINCT substr(f.note, 1, 200) FROM occurrence o JOIN sample sm ON sm.sample_id = o.entity_id
                                     JOIN sampling_feature f ON f.sf_id = sm.sf_id WHERE o.source_id = ? AND f.note IS NOT NULL LIMIT 6""", s))
        print("   example samples:", q("""SELECT sm.label, m.variable_code, m.value_as_given FROM measurement m JOIN sample sm USING(sample_id)
                                       WHERE m.source_id = ? LIMIT 8""", s))
