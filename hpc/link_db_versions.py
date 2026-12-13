"""Identity links between the successive versions of one database (2026-11-03).

The Alaska permafrost soils inventory and thermokarst monitoring database of Jorgenson and Kanevskiy is published on the Arctic Data
Center in successive versions (and the Jago data as a related package). The repository adapter joins most of a sample's versions on
one sample record, but some 850 records of one version stay apart from their twin in another (hpc/audit/check_jk_versions.py,
2026-11-03): same sampling-feature label, same depth to the centimetre, positions within 100 m. This step writes an identity assertion
for each such pair:
  probable  every variable the two records share agrees (within 1 % or 0.01), or they share none (one sample whose variables the
            versions split): the pair collapses in the unique counts
  possible  a shared value disagrees: listed for review, the counts are unchanged (the linkage policy: contradicting values never
            make a pair probable)
asserted_by 'rule:db_versions'; deterministic ids and INSERT OR IGNORE, so a rerun adds nothing. Runs after the correction pass and
before the linkage (hpc/jobs/after_load.sh), which keeps the links of other rules.

  $PY hpc/link_db_versions.py [--db db/psdb.gpkg] [--dry-run]
"""
import argparse
import hashlib
import json
import math
import sqlite3
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

FAMILIES = {"jorgenson_kanevskiy_alaska": ("src:adc:A21V5BG5T", "src:adc:A27P8TG0G", "src:adc:A2PR7MW2P", "src:adc:A2XP6V496")}
MAX_M = 100.0
RULE = "rule:db_versions"


def agree(a, b):
    return abs(a - b) <= max(0.01, 0.01 * abs(a))


def pairs_of(c, sources):
    q = ",".join("?" * len(sources))
    occ = defaultdict(set)
    for smp, src in c.execute(f"SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'sample' AND source_id IN ({q})", sources):
        occ[smp].add(src)
    info = {}
    for smp, label, lat, lon in c.execute(
            "SELECT s.sample_id, f.label_as_given, COALESCE(f.lat, si.lat), COALESCE(f.lon, si.lon) FROM sample s "
            "JOIN sampling_feature f ON f.sf_id = s.sf_id JOIN site si ON si.site_id = f.site_id"):
        if smp in occ and label and lat is not None and lon is not None:
            info[smp] = (label.strip().lower(), lat, lon)
    dep = {}
    for smp, top, bot, val, unit in c.execute("SELECT sample_id, top, bottom, value, unit FROM position "
                                              "WHERE axis = 'depth_below_surface' AND sample_id IS NOT NULL"):
        if smp in info and smp not in dep:
            f = {"m": 1, "cm": 0.01, "mm": 0.001}.get(unit, 1)
            dep[smp] = tuple(None if v is None else round(v * f, 2) for v in (top, bot, val))
    groups = defaultdict(list)
    for smp, (label, _, _) in info.items():
        if smp in dep:
            groups[(label, dep[smp])].append(smp)
    out = []
    for (label, d), smps in groups.items():
        for i in range(len(smps)):
            for j in range(i + 1, len(smps)):
                x, y = sorted((smps[i], smps[j]))
                if occ[x] & occ[y]:
                    continue                                   # one version: two samples of one record set, not versions
                (_, la, lo), (_, lb, lob) = info[x], info[y]
                m = 1000 * math.hypot((la - lb) * 111.2, (lo - lob) * 111.2 * math.cos(math.radians(la)))
                if m <= MAX_M:
                    out.append((x, y, round(m), label, d, sorted(occ[x]), sorted(occ[y])))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="db/psdb.gpkg")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--summary", default=str(Path(__file__).resolve().parent / "out" / "summary_link_db_versions.json"))
    a = ap.parse_args(argv)
    c = sqlite3.connect(a.db)
    summary = {"rule": RULE, "families": {}}
    for fam, sources in FAMILIES.items():
        pairs = pairs_of(c, list(sources))
        need = {s for p in pairs for s in p[:2]}
        vals = defaultdict(dict)
        for smp, var, v in c.execute("SELECT sample_id, variable_code, value_norm FROM measurement WHERE sample_id IS NOT NULL "
                                     "AND value_norm IS NOT NULL AND statistic IN ('value', 'mean')"):
            if smp in need:
                vals[smp].setdefault(var, v)
        rows, conf_n = [], Counter()
        for x, y, m, label, d, sx, sy in pairs:
            shared = sorted(set(vals[x]) & set(vals[y]))
            bad = [v for v in shared if not agree(vals[x][v], vals[y][v])]
            conf = "possible" if bad else "probable"
            conf_n[conf] += 1
            ev = ["label_match", "depth_match_cm", f"within_{int(MAX_M)}_m", f"dataset_versions:{fam}",
                  "value_fingerprint_agrees" if shared and not bad else ("no_shared_variable" if not shared else "value_conflict")]
            note = "; ".join(f"{v}: {vals[x][v]:g} vs {vals[y][v]:g}" for v in bad[:4]) or None
            aid = "ia:dbv:" + hashlib.sha1(f"{x}|{y}|same_as".encode()).hexdigest()[:16]
            rows.append((aid, "sample", x, y, "same_as", conf, json.dumps(ev), note, RULE, date.today().isoformat()))
        if not a.dry_run:
            c.executemany("INSERT OR IGNORE INTO identity_assertion (assertion_id, entity_kind, a_id, b_id, relation, confidence, evidence, "
                          "conflict_note, asserted_by, asserted_on) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            c.commit()
        summary["families"][fam] = {"pairs": len(pairs), "by_confidence": dict(conf_n)}
    print(json.dumps(summary, indent=1))
    if not a.dry_run:
        Path(a.summary).write_text(json.dumps(summary, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
