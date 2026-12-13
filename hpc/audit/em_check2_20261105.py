"""Details behind the decisions on E. Makopoulou's comments (2026-11-05). Read-only.
Run from PSDB:  python -B hpc/audit/em_check2_20261105.py [release dir]
"""
import csv
import sqlite3
import sys
from collections import Counter

import pandas as pd

sys.path.insert(0, "hpc")
REL = sys.argv[1] if len(sys.argv) > 1 else "/path/to/psdb_data/release/probe_20261029"
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()
DEPTH = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'ft' THEN 0.3048 END"
WINTER = {10, 11, 12, 1, 2, 3, 4}
ICE_ITSELF = ("ice_content_gravimetric", "ice_content_volumetric", "excess_ice_content", "visible_ice_content", "intrasedimentary_ice_content")


def hdr(t):
    print(f"\n== {t}", flush=True)


smp = pd.read_parquet(f"{REL}/analysis/samples.parquet")
print("analysis/samples columns:", list(smp.columns))
ev = dict(zip(smp.sample_id, smp.permafrost_evidence))
zone = dict(zip(smp.sample_id, smp.permafrost_zone)) if "permafrost_zone" in smp else {}
nval = dict(zip(smp.sample_id, smp.n_values)) if "n_values" in smp else {}
month = {sf: int(d[5:7]) for sf, d in q("SELECT sf_id, date_start FROM sampling_feature WHERE date_start IS NOT NULL")
         if len(d) >= 7 and d[5:7].isdigit()}
src_of = dict(q("SELECT entity_id, MIN(source_id) FROM occurrence WHERE entity_kind = 'sample' GROUP BY 1"))

if "--only34" not in sys.argv:
  hdr("1. Winter surface samples counted frozen_stated")
rows = q(f"""SELECT s.sample_id, s.sf_id, i.frozen_state, s.material_type_code, s.ice_form_code, s.cryostructure_code,
                    MIN(COALESCE(p.top, p.value) * {DEPTH}), MAX(COALESCE(p.bottom, p.value) * {DEPTH}), i.description_as_given
             FROM sample s JOIN interval i ON i.interval_id = s.interval_id
             LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
             GROUP BY s.sample_id""")
ice_val = {r[0] for r in q(f"SELECT DISTINCT sample_id FROM measurement WHERE sample_id IS NOT NULL AND variable_code IN ({','.join('?' * len(ICE_ITSELF))})", *ICE_ITSELF)}
ws = []
for sid, sf, fs, mat, form, cryo, top, bot, desc in rows:
    if ev.get(sid) == "frozen_stated" and month.get(sf) in WINTER and fs in ("frozen", "partially_frozen") and bot is not None and bot <= 1.0 and (top or 0) <= 0.05:
        ws.append(dict(sid=sid, sf=sf, src=src_of.get(sid, "?"), mat=mat, form=form, cryo=cryo, bot=bot, ice=sid in ice_val,
                       zone=zone.get(sid), nval=nval.get(sid, 0), m=month.get(sf), desc=(desc or "")[:70]))
w = pd.DataFrame(ws)
print("samples:", len(w), " boreholes:", w.sf.nunique())
print("by source:", w.src.value_counts().head(8).to_dict())
print("by zone:", w.zone.value_counts(dropna=False).to_dict())
print("by month:", w.m.value_counts().sort_index().to_dict())
print("interval base (m):", w.bot.describe()[["min", "25%", "50%", "75%", "max"]].round(2).to_dict())
print("other evidence: MAT_ICE/CORE", int(w.mat.isin(["MAT_ICE", "MAT_CORE"]).sum()), " ice form", int(w.form.notna().sum()),
      " cryostructure", int(w.cryo.notna().sum()), " ice-content value", int(w.ice.sum()), " any of these", int((w.mat.isin(["MAT_ICE", "MAT_CORE"]) | w.form.notna() | w.cryo.notna() | w.ice).sum()))
print("with values:", int((w.nval > 0).sum()))
# would the hole also be frozen deeper (a frozen interval starting below 1 m)?
deep = {sf for (sf,) in q(f"""SELECT DISTINCT i.sf_id FROM interval i JOIN position p ON p.interval_id = i.interval_id
                               AND p.axis = 'depth_below_surface' WHERE i.frozen_state IN ('frozen', 'partially_frozen')
                               AND COALESCE(p.top, p.value) * {DEPTH} > 1.0""")}
print("holes also frozen below 1 m:", w[w.sf.isin(deep)].sf.nunique(), "of", w.sf.nunique(), "; samples in them", int(w.sf.isin(deep).sum()))
print("examples:", w.sample(8, random_state=1)[["src", "bot", "m", "desc"]].to_dict("records"))
print("variables measured on them:", q(f"""SELECT variable_code, COUNT(*) FROM measurement WHERE sample_id IN ({','.join("'" + s + "'" for s in w.sid.head(5000))})
                                          GROUP BY 1 ORDER BY 2 DESC LIMIT 10"""))

hdr("2. NTGS 2022-002: the 5 holes the borehole rule takes out")
try:
    import scope_check as sc
    res = {}
    for r6 in (False, True):
        for sf, v in sc.borehole_rule(c, "src:ntgs:2022-002", r6=r6).items():
            if v[0] != "permafrost_or_active_layer":
                res[sf] = v
    for sf, v in res.items():
        print("  ", sf, month.get(sf), v[1][:200])
        for r in q(f"""SELECT MIN(COALESCE(p.top, p.value) * {DEPTH}), MAX(COALESCE(p.bottom, p.value) * {DEPTH}), i.frozen_state,
                              substr(COALESCE(i.description_as_given, i.label_as_given, ''), 1, 80)
                       FROM interval i LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
                       WHERE i.sf_id = ? GROUP BY i.interval_id ORDER BY 1 LIMIT 8""", sf):
            print("       ", r)
except Exception as e:  # noqa: BLE001
    print("  not run:", repr(e))

hdr("3. Excess-ice sources")
for s, n, vag in q("SELECT source_id, COUNT(*), MIN(variable_as_given) FROM measurement WHERE variable_code = 'excess_ice_content' GROUP BY 1 ORDER BY 2 DESC"):
    cit, ldoc = q("SELECT substr(citation, 1, 160), substr(COALESCE(note, ''), 1, 80) FROM source WHERE source_id = ?", s)[0]
    rng = q("SELECT MIN(value_norm), AVG(value_norm), MAX(value_norm), SUM(value_norm < 0) FROM measurement WHERE source_id = ? AND variable_code = 'excess_ice_content'", s)[0]
    print(f"  {s} n={n} as_given={vag!r} range={tuple(round(x, 1) if isinstance(x, float) else x for x in rng)}\n     {cit}")

hdr("4. Wet-basis water contents >= 100 %")
for r in q("""SELECT source_id, COUNT(*), MIN(value_norm), MAX(value_norm), MIN(variable_as_given), MIN(qc_flag), SUM(value_norm = 100)
              FROM measurement WHERE variable_code = 'water_content_gravimetric_wet' AND value_norm >= 100 GROUP BY 1 ORDER BY 2 DESC"""):
    print("  ", r)
print("  wet-basis by source (top 10):", q("""SELECT source_id, COUNT(*) FROM measurement WHERE variable_code = 'water_content_gravimetric_wet'
                                              GROUP BY 1 ORDER BY 2 DESC LIMIT 10"""))
print("  samples with both a wet and a dry basis value:", q("""SELECT COUNT(*) FROM (SELECT sample_id FROM measurement WHERE variable_code IN
              ('water_content_gravimetric_wet', 'water_content_gravimetric_dry') AND sample_id IS NOT NULL GROUP BY sample_id
              HAVING COUNT(DISTINCT variable_code) = 2)"""))
print("  consumers of the code ice_content_gravimetric (files):")
