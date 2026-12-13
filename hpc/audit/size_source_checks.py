"""Sizing of source-complete checks (2026-10-27): in-scope physical samples per source and stratum, and how many sources cover
50 / 80 / 90 % of each stratum. Read-only. Run on Albedo from $PSDB."""
import csv, sqlite3
from collections import Counter, defaultdict
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
src_in = {r["source_id"] for r in csv.DictReader(open("hpc/out/scope_sources.csv", encoding="utf-8")) if r["scope"] == "permafrost_or_active_layer"}
sf_out = {r["sf_id"] for r in csv.DictReader(open("hpc/out/scope_sampling_features.csv", encoding="utf-8")) if r["scope"] != "permafrost_or_active_layer"}
smp_out = {r["sample_id"] for r in csv.DictReader(open("hpc/out/scope_samples.csv", encoding="utf-8"))}
per = Counter()
for smp, src, sf in c.execute("""SELECT DISTINCT s.sample_id, o.source_id, s.sf_id FROM sample s JOIN occurrence o ON o.entity_id = s.sample_id
                             WHERE s.parent_sample_id IS NULL"""):
    if src in src_in and sf not in sf_out and smp not in smp_out:
        per[src] += 1
local = dict(c.execute("SELECT source_id, local_copy FROM source"))
def stratum(s):                        # as hpc/audit/agentic_packets.stratum_of
    if s.startswith("src:pangaea:"):
        return "pangaea"
    return "literature" if (local.get(s) or "").lower().endswith(".pdf") or s.startswith("src:doc:") else "repository"
by = defaultdict(list)
for s, n in per.items():
    by[stratum(s)].append((n, s))
out = []
for k, lst in by.items():
    lst.sort(reverse=True)
    tot = sum(n for n, _ in lst)
    cum, marks = 0, {}
    for i, (n, s) in enumerate(lst, 1):
        cum += n
        for q in (0.5, 0.8, 0.9):
            if q not in marks and cum >= q * tot:
                marks[q] = i
        out.append({"stratum": k, "rank": i, "source_id": s, "samples": n, "cum_share": round(cum / tot, 3)})
    print(f"{k:11s} sources {len(lst):5d} samples {tot:7d}  sources for 50/80/90 %: {marks.get(0.5)}/{marks.get(0.8)}/{marks.get(0.9)}")
    print("   top 12:", ", ".join(f"{s.split(':',2)[-1][:22]} {n}" for n, s in lst[:12]))
with open("/path/to/psdb_data/audit/source_sizes.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0].keys()), lineterminator="\n"); w.writeheader(); w.writerows(out)
