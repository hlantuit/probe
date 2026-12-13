"""Evidence for the four small data calls of the round-5 repository fixes (2026-10-27). Read-only."""
import sqlite3, re, statistics
from collections import Counter
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
print("== 1 Jago archive points")
cols = [r[1] for r in c.execute("PRAGMA table_info(qc_issue)")]
print("qc_issue cols", cols)
rows = c.execute("""SELECT f.label_as_given, f.lat, f.lon, f.location_uncertainty_m, f.coords_as_given,
                    (SELECT COUNT(*) FROM sample s WHERE s.sf_id = f.sf_id), substr(f.note, instr(f.note, 'Tbl_Site'), 200)
                    FROM sampling_feature f WHERE f.note LIKE '%wrong or unknown%' OR f.note LIKE '%wrong_or_unknown%'""").fetchall()
print(len(rows), "features;", sum(r[5] for r in rows), "samples")
for r in rows[:6]:
    print("  ", r[0], r[1], r[2], round((r[3] or 0) / 1000, 1), "km | given", r[4], "|", (r[6] or "")[:160])
print("== 2 OF 4924 self-check")
rows = c.execute("""SELECT f.label_as_given, f.lat, f.lon, f.location_uncertainty_m, substr(f.note, instr(f.note, 'NTS self-check'), 260),
                    (SELECT COUNT(*) FROM sample s WHERE s.sf_id = f.sf_id) FROM sampling_feature f WHERE f.note LIKE '%NTS self-check%'""").fetchall()
km = [(float(m.group(1)), r) for r in rows for m in [re.search(r"(\d+(?:\.\d+)?) km", r[4] or "")] if m]
print(len(rows), "with a self-check note;", Counter("moved" if "moved" in (r[4] or "") or "zone" in (r[4] or "") else "flagged" for r in rows))
for d, r in sorted(km, key=lambda x: -x[0])[:8]:
    print("  ", r[0], r[1], r[2], "radius", round((r[3] or 0) / 1000, 1), "km | samples", r[5], "|", (r[4] or "")[:230])
print("== 3 NPDB N_TOTAL against organic carbon on the same sample")
pairs = c.execute("""SELECT n.value_num, o.value_num, o.variable_as_given, o.unit_as_given FROM measurement n JOIN measurement o ON o.sample_id = n.sample_id
                     AND o.variable_code = 'total_organic_carbon' WHERE n.source_id = 'src:aafc:npdb-v3' AND n.variable_code = 'total_nitrogen'
                     AND n.value_num > 0 AND o.value_num IS NOT NULL""").fetchall()
print(len(pairs), "pairs; carbon column", Counter((p[2], p[3]) for p in pairs).most_common(2))
cn = sorted(o / n for n, o, _, _ in pairs)
if cn:
    print("TOC/N quantiles", [round(cn[int(q * (len(cn) - 1))], 2) for q in (.05, .1, .25, .5, .75, .9, .95)])
    print("share C/N < 3:", round(sum(x < 3 for x in cn) / len(cn), 2), " share 8-40:", round(sum(8 <= x <= 40 for x in cn) / len(cn), 2),
          " share 80-400 (N per mille?):", round(sum(80 <= x <= 400 for x in cn) / len(cn), 2))
print("== 4 Yukon '(may be fill)'")
rows = c.execute("""SELECT note FROM sample WHERE note LIKE '%may be fill%' LIMIT 5""").fetchall()
print("sample notes", len(rows))
for (d,) in rows:
    print("  ", (d or "")[:200])
