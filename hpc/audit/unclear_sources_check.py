"""Unclear-scope sources (2026-10-27, the authors found a mud-volcano paper at the Kerch Strait): per source, samples, sites, the share of
sites inside the Obu et al. (2019) extent, latitude range and citation. Read-only."""
import csv, sqlite3
from collections import defaultdict
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
obu = {r["site_id"]: r["in_extent"] for r in csv.DictReader(open("hpc/out/site_obu_extent.csv", encoding="utf-8"))}
unc = [r for r in csv.DictReader(open("hpc/out/scope_sources.csv", encoding="utf-8")) if r["scope"] == "unclear"]
cit = dict(c.execute("SELECT source_id, citation FROM source"))
for r in sorted(unc, key=lambda r: -int(r["n_samples"] or 0)):
    s = r["source_id"]
    sites = c.execute("""SELECT DISTINCT si.site_id, si.lat FROM site si JOIN sampling_feature f ON f.site_id = si.site_id
                         JOIN sample sm ON sm.sf_id = f.sf_id JOIN occurrence o ON o.entity_id = sm.sample_id WHERE o.source_id = ?""", (s,)).fetchall()
    n_in = sum(obu.get(x) == "1" for x, _ in sites)
    lats = [la for _, la in sites if la is not None]
    print(f"{s[:40]:40s} smp {r['n_samples']:>5s} sites {len(sites):4d} in_extent {n_in:4d} lat {min(lats) if lats else '':>7} - {max(lats) if lats else ''} | {(cit.get(s) or '')[:90]}")
