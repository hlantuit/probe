"""Read-only checks of the database rebuilt with the source-complete fixes (2026-10-28) against the snapshot taken before it.
  $PY hpc/audit/sc_rebuild_check.py [--old _snapshots/db_before_rebuild_20261028_1103.gpkg]"""
import argparse, csv, json, sqlite3
from collections import Counter
ap = argparse.ArgumentParser()
ap.add_argument("--old", default="_snapshots/db_before_rebuild_20261028_1103.gpkg")
a = ap.parse_args()
new = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
old = sqlite3.connect(f"file:{a.old}?mode=ro", uri=True)
def q(c, s, *p):
    return c.execute(s, p).fetchall()
out = {}
for t in ("source", "site", "sampling_feature", "sample", "measurement", "series", "qc_issue"):
    try:
        out[t] = (q(old, f"SELECT count(*) FROM {t}")[0][0], q(new, f"SELECT count(*) FROM {t}")[0][0])
    except sqlite3.OperationalError:
        out[t] = (None, q(new, f"SELECT count(*) FROM {t}")[0][0])
print("rows old -> new:", json.dumps(out))
print("frozen_state:", dict(q(new, "SELECT COALESCE(frozen_state,'(null)'), count(*) FROM sample GROUP BY 1")))
print("material:", dict(q(new, "SELECT material_type_code, count(*) FROM sample GROUP BY 1 ORDER BY 2 DESC LIMIT 8")))
# values per source family, old vs new, biggest changes
def per_src(c):
    return dict(q(c, "SELECT source_id, count(*) FROM measurement GROUP BY 1"))
po, pn = per_src(old), per_src(new)
d = sorted(((pn.get(s, 0) - po.get(s, 0), s) for s in set(po) | set(pn)), key=lambda x: -abs(x[0]))
print("largest value changes per source:", [(s, po.get(s, 0), pn.get(s, 0)) for _, s in d[:20]])
# scope
sc = Counter(r["scope"] for r in csv.DictReader(open("hpc/out/scope_samples.csv", encoding="utf-8")))
print("scope_samples (taken-out samples by scope):", dict(sc.most_common(12)))
reasons = Counter()
for r in csv.DictReader(open("hpc/out/scope_samples.csv", encoding="utf-8")):
    reasons[(r["source_id"].split(":")[1] if ":" in r["source_id"] else r["source_id"], r["scope"])] += 1
print("taken out by source family:", dict(reasons.most_common(15)))
sfo = [r for r in csv.DictReader(open("hpc/out/scope_sampling_features.csv", encoding="utf-8")) if "863692" in (r.get("evidence") or "") or "Treat compilation" in (r.get("evidence") or "")]
print("Treat duplicate-core features out:", len(sfo))
# OF 4924 position rules
for lab in ("BP24A", "156", "3089", "N74-B30", "TEMR10", "N74-61", "686C6", "254DH2"):
    r = q(new, """SELECT f.label_as_given, round(f.lat,4), round(f.lon,4), f.location_uncertainty_m FROM sampling_feature f
                  JOIN occurrence o ON o.entity_id = f.sf_id AND o.source_id = 'src:gsc:of4924' WHERE f.label_as_given = ?""", lab)
    print("  OF4924", r[:1])
print("OF4924 samples tagged position-unresolved:", q(new, "SELECT count(*) FROM sample s JOIN occurrence o ON o.entity_id=s.sample_id "
      "AND o.source_id='src:gsc:of4924' WHERE s.note LIKE '%position unresolved%'")[0][0])
