"""Print what the borehole rule sees for named holes, and the water-text matches of the Yukon logs (read-only)."""
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scope_check as SC
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
dep = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'ft' THEN 0.3048 END"
for name in sys.argv[1:]:
    for sf, lab, d in c.execute("SELECT sf_id, label_as_given, date_start FROM sampling_feature WHERE label_as_given LIKE ?", (name + "%",)):
        print(f"== {lab} date {d}")
        for fs, cryo, il, desc, note, top, bot in c.execute(f"""SELECT i.frozen_state, i.cryostructure_code, i.label_as_given, i.description_as_given,
                i.note, MIN(COALESCE(p.top, p.value) * {dep}), MAX(COALESCE(p.bottom, p.value) * {dep}) FROM interval i
                LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface' WHERE i.sf_id = ? GROUP BY i.interval_id
                ORDER BY 6""", (sf,)):
            print(f"   iv {top}-{bot} fs={fs} cryo={cryo} lab={il!r} | {(desc or '')[:90]!r} | note {(note or '')[:50]!r}")
        for v, val, smp, mt, form in c.execute("""SELECT m.variable_code, m.value_norm, m.sample_id, s.material_type_code, s.ice_form_code
                FROM sample s LEFT JOIN measurement m ON m.sample_id = s.sample_id AND m.variable_code IN ('visible_ice_content','excess_ice_content')
                WHERE s.sf_id = ?""", (sf,)):
            if v or mt == "MAT_ICE" or form:
                print(f"   ice {v}={val} mat={mt} form={form} smp={smp}")
if "--water" in sys.argv[0:1] or True:
    hits = Counter()
    for (t,) in c.execute("SELECT lower(coalesce(label_as_given,'') || ' ' || coalesce(description_as_given,'') || ' ' || coalesce(note,'')) FROM interval WHERE source_id = 'src:yukon:permafrost-geotech'"):
        for m in SC.WATER_RX.finditer(t):
            hits[t[max(0, m.start() - 30): m.end() + 25]] += 1
    print("most common water contexts:")
    for k, v in hits.most_common(25):
        print(f"  {v:5d}  {k!r}")
