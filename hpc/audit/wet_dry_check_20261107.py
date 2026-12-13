"""(2026-11-07, read-only) wet- vs dry-basis gravimetric water contents of the same sample: does w_dry = 100 w_wet / (100 - w_wet) hold?"""
import sqlite3, sys, statistics as st
from collections import Counter, defaultdict
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print(con.execute("SELECT measurement_id, normalisation FROM measurement LIMIT 2").fetchall())
d = defaultdict(lambda: defaultdict(list))
for smp, src, var, x in con.execute("""SELECT sample_id, source_id, variable_code, value_norm FROM measurement WHERE sample_id IS NOT NULL AND aggregate_id IS NULL
        AND value_norm IS NOT NULL AND COALESCE(qc_flag,'') NOT IN ('questionable','bad') AND COALESCE(censoring,'none') IN ('none','approx')
        AND COALESCE(statistic,'value') IN ('value','mean','median') AND variable_code IN ('water_content_gravimetric_wet','water_content_gravimetric_dry')"""):
    d[smp][var].append((src, x))
both = {k: v for k, v in d.items() if len(v) == 2}
wet_only = sum(1 for v in d.values() if list(v) == ["water_content_gravimetric_wet"])
print("samples with wet only:", wet_only, " with both:", len(both))
rel, by_src = [], defaultdict(list)
for smp, v in both.items():
    w = v["water_content_gravimetric_wet"][0][1]; dm = v["water_content_gravimetric_dry"][0][1]
    if w < 100 and dm > 0:
        r = (100 * w / (100 - w)) / dm
        rel.append(r); by_src[(v["water_content_gravimetric_wet"][0][0], v["water_content_gravimetric_dry"][0][0])].append(r)
rel.sort()
print("ratio derived/measured: n", len(rel), "median", round(st.median(rel), 4), "p5", round(rel[len(rel)//20], 3), "p95", round(rel[-len(rel)//20], 3),
      "within 2%:", sum(abs(r-1) <= .02 for r in rel), "within 5%:", sum(abs(r-1) <= .05 for r in rel))
for k, v in sorted(by_src.items(), key=lambda kv: -len(kv[1]))[:15]:
    print(k, len(v), "median", round(st.median(v), 3), "within 5%:", sum(abs(r-1) <= .05 for r in v))
wet_src = Counter(v["water_content_gravimetric_wet"][0][0] for v in d.values() if list(v) == ["water_content_gravimetric_wet"])
print("wet-only by source:", wet_src.most_common(12))
