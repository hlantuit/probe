"""Checks behind the comments of E. Makopoulou on the manuscript of 2026-11-02 (email of 2026-11-05). Read-only.
Run from PSDB:  python -B hpc/audit/em_check_20261105.py [release dir]
"""
import csv
import glob
import json
import sqlite3
import sys
from collections import Counter, defaultdict

sys.path.insert(0, "hpc")
REL = sys.argv[1] if len(sys.argv) > 1 else "/path/to/psdb_data/release/probe_20261029"
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()
PF = "permafrost_or_active_layer"
DEPTH = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'ft' THEN 0.3048 END"


def hdr(t):
    print(f"\n== {t}", flush=True)


scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open("hpc/out/scope_sources.csv", encoding="utf-8"))}

hdr("1. PANGAEA datasets: in the database, in the scope")
pg = [r[0] for r in q("SELECT source_id FROM source WHERE source_id LIKE 'src:pangaea:%'")]
with_meas = {r[0] for r in q("SELECT DISTINCT source_id FROM measurement WHERE source_id LIKE 'src:pangaea:%'")}
print("  in db:", len(pg), " with measurements:", len(with_meas), " scope:", Counter(scope.get(s) for s in pg))
print("  in scope with measurements:", sum(1 for s in pg if scope.get(s) == PF and s in with_meas))

hdr("2. Datasets Eirini lists")
for key in ("A2251FM9P", "A29Z90D9R", "A2XK84S4B", "939395"):
    rows = q("SELECT source_id, scope_note, citation FROM (SELECT source_id, '' AS scope_note, citation, doi, handle_or_url FROM source) "
             "WHERE source_id LIKE ? OR doi LIKE ? OR handle_or_url LIKE ?", *(f"%{key}%",) * 3)
    print(" ", key, "->", [(r[0], scope.get(r[0]), (r[2] or "")[:90]) for r in rows] or "not in source table")
for f in glob.glob("hpc/out/*.csv") + glob.glob("hpc/out/**/*.csv", recursive=True):
    try:
        t = open(f, encoding="utf-8", errors="replace").read()
    except OSError:
        continue
    hits = [k for k in ("A2251FM9P", "A29Z90D9R", "A2XK84S4B", "939395") if k in t]
    if hits:
        print("  mentioned in", f, hits)

hdr("3. NTGS sources and the borehole rule")
nt = q("""SELECT source_id, substr(citation, 1, 110) FROM source WHERE citation LIKE '%Northwest Territories Geological%'
          OR source_id LIKE '%ntgs%' OR citation LIKE '%NWT Open%'""")
for s, cit in nt:
    n_sf = q("SELECT COUNT(DISTINCT sf_id), COUNT(*), SUM(frozen_state IS NOT NULL) FROM interval WHERE source_id = ?", s)[0]
    n_smp = q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id = ? AND entity_kind = 'sample'", s)[0][0]
    fs = q("SELECT frozen_state, COUNT(*) FROM interval WHERE source_id = ? GROUP BY 1", s)
    print(f"  {s} scope={scope.get(s)} holes={n_sf[0]} intervals={n_sf[1]} with_state={n_sf[2]} samples={n_smp} states={fs}\n     {cit}")
try:
    import scope_check as sc
    for s, _ in nt:
        if not q("SELECT 1 FROM interval WHERE source_id = ? AND frozen_state IS NOT NULL LIMIT 1", s):
            continue
        res = {}
        for r6 in (False, True):
            for sf, v in sc.borehole_rule(c, s, r6=r6).items():
                if v[0] != PF:
                    res[sf] = v
        n_out = Counter(v[0] for v in res.values())
        smp = 0
        if res:
            ids = list(res)
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                smp += q(f"SELECT COUNT(*) FROM sample WHERE sf_id IN ({','.join('?' * len(part))})", *part)[0][0]
        print(f"  rule on {s}: would take out {dict(n_out)} holes, {smp} samples; reasons {Counter(v[1][:60] for v in res.values()).most_common(5)}")
except Exception as e:  # noqa: BLE001 - a diagnostic: report and go on
    print("  borehole_rule not run:", repr(e))

hdr("4. Winter holes and the evidence tiers")
import pandas as pd  # noqa: E402
smp = pd.read_parquet(f"{REL}/analysis/samples.parquet", columns=["sample_id", "permafrost_evidence"])
ev = dict(zip(smp.sample_id, smp.permafrost_evidence))
month = {sf: int(d[5:7]) for sf, d in q("SELECT sf_id, date_start FROM sampling_feature WHERE date_start IS NOT NULL")
         if len(d) >= 7 and d[5:7].isdigit()}
# the sample's own interval (sample.interval_id), its frozen state and depths
rows = q(f"""SELECT s.sample_id, s.sf_id, i.frozen_state, MIN(COALESCE(p.top, p.value) * {DEPTH}), MAX(COALESCE(p.bottom, p.value) * {DEPTH})
             FROM sample s JOIN interval i ON i.interval_id = s.interval_id
             LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
             GROUP BY s.sample_id""")
sdep = dict(q(f"""SELECT p.sample_id, MIN(COALESCE(p.top, p.value) * {DEPTH}) FROM position p
                  WHERE p.sample_id IS NOT NULL AND p.axis = 'depth_below_surface' GROUP BY 1"""))
tab = Counter()
for sid, sf, fs, top, bot in rows:
    e = ev.get(sid)
    if e not in ("frozen_stated", "frozen_in_log"):
        continue
    w = month.get(sf) in {10, 11, 12, 1, 2, 3, 4}
    shallow = bot is not None and bot <= 1.0 and (top or 0) <= 0.05
    tab[(e, "winter" if w else ("summer" if sf in month else "no date"), "frozen interval 0-<=1 m" if shallow and fs in ("frozen", "partially_frozen") else "other")] += 1
for k, v in sorted(tab.items()):
    print("  ", k, v)
src_of = dict(q("SELECT entity_id, MIN(source_id) FROM occurrence WHERE entity_kind = 'sample' GROUP BY 1"))
sh = Counter()
for sid, e in ev.items():
    if e not in ("frozen_stated", "frozen_in_log"):
        continue
    d = sdep.get(sid)
    sf = None
    if d is not None and d < 1.0:
        sh[(e, src_of.get(sid, "?"))] += 1
print("  samples with frozen evidence whose top is < 1 m, by source (top 12):")
for k, v in sh.most_common(12):
    print("    ", k, v)
sfm = dict(q("SELECT sample_id, sf_id FROM sample"))
wsh = Counter()
for sid, e in ev.items():
    if e in ("frozen_stated", "frozen_in_log") and (sdep.get(sid) is not None and sdep[sid] < 1.0) and month.get(sfm.get(sid)) in {10, 11, 12, 1, 2, 3, 4}:
        wsh[(e, src_of.get(sid, "?"))] += 1
print("  ... of those, in holes dated October-April:", sum(wsh.values()))
for k, v in wsh.most_common(12):
    print("    ", k, v)

hdr("5. Excess ice: method and derivation")
print("  ", q("""SELECT COUNT(*), SUM(method_id IS NOT NULL), SUM(is_derived = 1), SUM(derivation IS NOT NULL) FROM measurement
               WHERE variable_code = 'excess_ice_content'"""))
for r in q("""SELECT m.source_id, COUNT(*), SUM(m.method_id IS NOT NULL), MIN(m.variable_as_given), MIN(substr(m.derivation, 1, 80))
              FROM measurement m WHERE m.variable_code = 'excess_ice_content' GROUP BY 1 ORDER BY 2 DESC LIMIT 15"""):
    print("  ", r)
print("  method table columns:", [r[1] for r in q("PRAGMA table_info(method)")])
for r in q("""SELECT mt.*, COUNT(*) FROM measurement m JOIN method mt USING(method_id) WHERE m.variable_code = 'excess_ice_content'
              GROUP BY m.method_id ORDER BY COUNT(*) DESC LIMIT 10"""):
    print("  ", [str(x)[:70] for x in r])

hdr("6. Gravimetric contents by basis")
for r in q("""SELECT variable_code, COUNT(*), COUNT(DISTINCT source_id) FROM measurement WHERE variable_code IN
              ('ice_content_gravimetric', 'water_content_gravimetric_dry', 'water_content_gravimetric_wet', 'ice_content_unspecified',
               'water_content_unspecified', 'ice_content_volumetric', 'excess_ice_content', 'visible_ice_content') GROUP BY 1"""):
    print("  ", r)
print("  wet-basis values above 100 %:", q("SELECT COUNT(*) FROM measurement WHERE variable_code = 'water_content_gravimetric_wet' AND value_norm >= 100"))

hdr("7. Wedge-ice geometry variables in the vocabulary / database")
for r in q("""SELECT variable_code, COUNT(*) FROM measurement WHERE variable_code LIKE '%wedge%' OR variable_code LIKE '%polygon%'
              OR lower(variable_as_given) LIKE '%wedge%' GROUP BY 1 ORDER BY 2 DESC LIMIT 15"""):
    print("  ", r)
print("  samples with ice_form wedge:", q("SELECT ice_form_code, COUNT(*) FROM sample WHERE ice_form_code LIKE '%WEDGE%' OR ice_form_code LIKE '%wedge%' GROUP BY 1"))
