"""Are the successive versions of the Alaska permafrost soils database (Jorgenson and Kanevskiy, Arctic Data Center) double-counted?

For the sources below: distinct sample rows, samples whose one record carries occurrences of several versions, same_as links between
sample rows of different versions, and candidate duplicates that are neither: distinct sample rows of two versions with the same
sampling-feature label, the same depth (top, bottom, to the cm) and positions within 100 m. Read-only.

  $PY hpc/audit/check_jk_versions.py [--db db/psdb.gpkg]
"""
import argparse
import math
import sqlite3
from collections import Counter, defaultdict

SRC = {"src:adc:A21V5BG5T": "2026", "src:adc:A27P8TG0G": "2025 (2024 update)", "src:adc:A2PR7MW2P": "2024 (2023)",
       "src:adc:A2XP6V496": "Jago 2022"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="db/psdb.gpkg")
    a = ap.parse_args()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    q = ",".join("?" * len(SRC))
    occ = defaultdict(set)
    for smp, src in c.execute(f"SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'sample' AND source_id IN ({q})", list(SRC)):
        occ[smp].add(src)
    print("sample rows per source:", {SRC[s]: sum(1 for v in occ.values() if s in v) for s in SRC})
    print("distinct sample rows over all versions:", len(occ), "| sum of per-source counts:", sum(len(v) for v in occ.values()))
    print("sample rows carrying occurrences of 1/2/3/4 versions:", dict(sorted(Counter(len(v) for v in occ.values()).items())))

    # same_as links between distinct sample rows of these sources
    ids = set(occ)
    links = [(x, y, conf) for x, y, conf in c.execute(
        "SELECT a_id, b_id, confidence FROM identity_assertion WHERE entity_kind = 'sample' AND relation = 'same_as'")
        if x in ids and y in ids]
    print("same_as links between these sample rows:", Counter(conf for _, _, conf in links))
    linked = {x for x, _, conf in links if conf in ("certain", "probable")} | {y for _, y, conf in links if conf in ("certain", "probable")}

    # candidate unlinked duplicates: same sf label, same depth to the cm, positions within 100 m, different sample rows, different versions
    info = {}
    for smp, sf, label, lat, lon in c.execute(
            "SELECT s.sample_id, s.sf_id, f.label_as_given, COALESCE(f.lat, si.lat), COALESCE(f.lon, si.lon) FROM sample s "
            "JOIN sampling_feature f ON f.sf_id = s.sf_id JOIN site si ON si.site_id = f.site_id"):
        if smp in ids:
            info[smp] = (sf, (label or "").strip().lower(), lat, lon)
    dep = {}
    for smp, top, bot, val, unit in c.execute("SELECT sample_id, top, bottom, value, unit FROM position WHERE axis = 'depth_below_surface' "
                                              "AND sample_id IS NOT NULL"):
        if smp in ids and smp not in dep:
            f = {"m": 1, "cm": 0.01, "mm": 0.001}.get(unit, 1)
            dep[smp] = tuple(None if v is None else round(v * f, 2) for v in (top, bot, val))
    groups = defaultdict(list)
    for smp, (sf, label, lat, lon) in info.items():
        if label and smp in dep:
            groups[(label, dep[smp])].append(smp)
    cand, cand_unlinked, by_pair, pairs = 0, 0, Counter(), []
    for (label, d), smps in groups.items():
        for i in range(len(smps)):
            for j in range(i + 1, len(smps)):
                x, y = smps[i], smps[j]
                if occ[x] & occ[y]:
                    continue                                   # same version: not a cross-version duplicate
                lx, ly = info[x][2:], info[y][2:]
                if None in lx or None in ly:
                    continue
                dkm = math.hypot((lx[0] - ly[0]) * 111.2, (lx[1] - ly[1]) * 111.2 * math.cos(math.radians(lx[0])))
                if dkm <= 0.1:
                    cand += 1
                    if not (x in linked and y in linked):
                        cand_unlinked += 1
                        by_pair[(min(SRC[s] for s in occ[x]), min(SRC[s] for s in occ[y]))] += 1
                        pairs.append((x, y, round(dkm * 1000)))
    print("cross-version candidate duplicates (same label, depth, within 100 m):", cand, "| of which not linked:", cand_unlinked)
    print("unlinked candidates by version pair:", dict(by_pair.most_common()))

    # do the values of an unlinked candidate pair agree? shared variables, value_norm equal within 1 % (or 0.01 absolute)
    vals = defaultdict(dict)
    need = {s for p in pairs for s in p[:2]}
    for smp, var, v in c.execute("SELECT sample_id, variable_code, value_norm FROM measurement WHERE sample_id IS NOT NULL "
                                 "AND value_norm IS NOT NULL AND statistic IN ('value', 'mean')"):
        if smp in need:
            vals[smp].setdefault(var, v)
    verdict = Counter()
    examples = defaultdict(list)
    for x, y, dm in pairs:
        shared = set(vals[x]) & set(vals[y])
        if not shared:
            k = "no shared variable"
        else:
            agree = sum(1 for v in shared if abs(vals[x][v] - vals[y][v]) <= max(0.01, 0.01 * abs(vals[x][v])))
            k = "all shared values agree" if agree == len(shared) else ("some agree" if agree else "none agree")
        verdict[k] += 1
        if len(examples[k]) < 4:
            examples[k].append((x, y, dm, sorted(shared)[:4], [(vals[x][v], vals[y][v]) for v in sorted(shared)[:4]]))
    print("value agreement of the unlinked candidates:", dict(verdict))
    for k, ex in examples.items():
        print(" ", k)
        for e in ex:
            print("    ", e)


if __name__ == "__main__":
    main()
