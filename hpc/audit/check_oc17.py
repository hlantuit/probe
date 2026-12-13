"""Read-only: how many samples would change material class if the MAT_SED / MAT_ORG cut moved from 12 % organic C (Soil Taxonomy
minimum) to 17 % (Canadian System of Soil Classification; LOI equivalent 17 x 1.724 = 29.3 %). Suggested by G. Hugelius, 2026-11-04.
Counts use the inputs of hpc/corrections.py material_oc: the median measured TOC (else TC), else a carbon computed from LOI, else
LOI / 2 or organic matter / 2; questionable values and LOI at 950 C excluded."""
import sqlite3, statistics, sys
from collections import Counter, defaultdict
sys.path.insert(0, "hpc")
from corrections import LOI_950, _OC_FROM_LOI, loi_factor

db = sys.argv[1] if len(sys.argv) > 1 else "db/psdb.gpkg"
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
vals = defaultdict(lambda: defaultdict(list))
for smp, mat, var, v, vag, der in c.execute(f"""SELECT s.sample_id, s.material_type_code, m.variable_code, m.value_norm,
        COALESCE(m.variable_as_given, ''), COALESCE(m.derivation, '') FROM sample s JOIN measurement m ON m.sample_id = s.sample_id
        WHERE m.unit_norm = 'percent' AND m.value_norm IS NOT NULL AND COALESCE(m.qc_flag, '') <> 'questionable'
        AND COALESCE(m.statistic, 'value') IN ('value', 'mean') AND s.material_type_code IN ('MAT_SED', 'MAT_ORG', 'MAT_CORE')
        AND m.variable_code IN ('total_organic_carbon', 'total_carbon', 'organic_carbon_from_loi', 'organic_matter_content', 'loss_on_ignition')
        AND NOT {LOI_950}"""):
    if var == "organic_carbon_from_loi" or (var in ("total_organic_carbon", "total_carbon") and (_OC_FROM_LOI.search(vag) or _OC_FROM_LOI.search(der))):
        kind = "oc_est"
    else:
        kind = {"total_organic_carbon": "toc", "total_carbon": "tc", "loss_on_ignition": "loi", "organic_matter_content": "om"}[var]
    vals[(smp, mat)][kind].append(v)

n, srcs, by_src = Counter(), defaultdict(set), Counter()
src_of = dict(c.execute("SELECT DISTINCT sample_id, source_id FROM measurement"))
for (smp, mat), k in vals.items():
    med = {x: statistics.median(vs) for x, vs in k.items()}
    if "toc" in med or "tc" in med:
        x = "toc" if "toc" in med else "tc"
        key = f"measured {x.upper()}"
        oc = med[x]
    elif "oc_est" in med:
        key, oc = "C computed from LOI", med["oc_est"]
    elif "loi" in med or "om" in med:
        key, oc = "LOI/OM only", statistics.median([v for x in ("loi", "om") for v in k.get(x, [])]) / 1.724
    else:
        continue
    n[(mat, key, "all with carbon")] += 1
    if 12 <= oc < 17:
        n[(mat, key, "12-17 %")] += 1
        srcs[(mat, key)].add(src_of.get(smp))
        if mat == "MAT_ORG":
            by_src[src_of.get(smp)] += 1

print("material | carbon basis | n with carbon | n in 12-17 % | sources in 12-17 %")
for (mat, key, b) in sorted(k for k in n if k[2] == "all with carbon"):
    print(f"{mat} | {key} | {n[(mat, key, b)]} | {n[(mat, key, '12-17 %')]} | {len(srcs[(mat, key)])}")
tot_org = sum(v for (m, k, b), v in n.items() if m == "MAT_ORG" and b == "all with carbon")
mov = sum(v for (m, k, b), v in n.items() if m == "MAT_ORG" and b == "12-17 %")
print(f"MAT_ORG with carbon: {tot_org}; in 12-17 % (would become sediment at 17 %, measured or estimated): {mov}")
print("all MAT_ORG samples:", c.execute("SELECT count(*) FROM sample WHERE material_type_code = 'MAT_ORG'").fetchone()[0])
print("sources with most MAT_ORG samples in 12-17 %:", by_src.most_common(12))
