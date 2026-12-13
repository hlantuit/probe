"""Size the systematic patterns found by the agentic audit across the whole database (permafrost-scope sources unless
stated). Read-only. Prints one block per pattern and writes $DATA/audit/scan/pattern_sizes.json.
Run (Slurm): $PY hpc/audit/size_patterns.py
"""
import csv
import json
import os
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OUT = DATA / "audit" / "scan"


def main():
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sources.csv", encoding="utf-8"))}
    pf = {s for s, v in scope.items() if v == "permafrost_or_active_layer"}
    res = {}

    # P1 C/N: mass ratio stored as atomic. Per source: median of C/N / (TOC/TN) on the same sample
    print("== P1 cn_ratio_atomic vs TOC/TN", flush=True)
    v = defaultdict(dict)
    for s, src, var, x in c.execute("SELECT sample_id, source_id, variable_code, value_norm FROM measurement WHERE "
                                    "variable_code IN ('cn_ratio_atomic','total_organic_carbon','total_nitrogen','total_carbon') "
                                    "AND value_norm IS NOT NULL AND sample_id IS NOT NULL AND aggregate_id IS NULL"):
        v[(src, s)].setdefault(var, x)
    per = defaultdict(list)
    n_cn = Counter()
    for (src, s), d in v.items():
        if "cn_ratio_atomic" in d:
            n_cn[src] += 1
            tn = d.get("total_nitrogen")
            cc = d.get("total_organic_carbon") or d.get("total_carbon")
            if tn and cc and tn > 0.01:
                per[src].append(d["cn_ratio_atomic"] / (cc / tn))
    mass, atomic, unclear, untestable = [], [], [], []
    for src, n in n_cn.items():
        r = per.get(src, [])
        if len(r) < 3:
            untestable.append((src, n))
            continue
        m = statistics.median(r)
        (mass if 0.93 <= m <= 1.07 else atomic if 1.10 <= m <= 1.24 else unclear).append((src, n, round(m, 3)))
    res["P1"] = {"sources_mass_ratio": len(mass), "values_mass_ratio": sum(x[1] for x in mass),
                 "sources_atomic": len(atomic), "values_atomic": sum(x[1] for x in atomic),
                 "unclear": unclear, "untestable_sources": len(untestable), "untestable_values": sum(x[1] for x in untestable),
                 "in_scope_values_mass": sum(x[1] for x in mass if x[0] in pf)}
    print(json.dumps(res["P1"], default=str)[:1500])

    # P2 PANGAEA 'Age dated' columns with a non-14C method or calibrated: read each data.tab header
    print("== P2 radiocarbon_age from non-14C or calibrated PANGAEA columns", flush=True)
    srcs = [r[0] for r in c.execute("SELECT DISTINCT source_id FROM measurement WHERE variable_code = 'radiocarbon_age' "
                                    "AND source_id LIKE 'src:pangaea:%'")]
    lc = dict(c.execute("SELECT source_id, local_copy FROM source"))
    kinds = Counter()
    per_src = {}
    for src in srcs:
        p = ROOT / (lc.get(src) or "")
        if not p.is_file():
            continue
        head = p.read_text(encoding="utf-8", errors="replace").split("*/")[0]
        params = re.findall(r"^\s*(Age, dated[^\n]*?)(?=\n\s*[A-Z][^\n]*\[|\n[A-Z][a-z]+\(s\)|\Z)", head, re.M | re.S)
        lines = [ln for ln in head.splitlines() if ln.strip().startswith("Age, dated") and "std" not in ln.lower()]
        tags = set()
        for ln in lines:
            l = ln.lower()
            if re.search(r"calibrat|\bcal\b|intcal|calib ", l):
                tags.add("calibrated")
            if re.search(r"optical|osl|irsl|lumines|\btl\b|thermolum", l):
                tags.add("luminescence")
            if re.search(r"u/th|230th|uranium", l):
                tags.add("u_th")
            if re.search(r"210pb|pb-210|lead-210|137cs", l):
                tags.add("pb210_cs137")
            if re.search(r"14c|radiocarbon|ams", l) and not tags:
                tags.add("14c")
        n = c.execute("SELECT COUNT(*) FROM measurement WHERE source_id = ? AND variable_code = 'radiocarbon_age'", (src,)).fetchone()[0]
        key = "+".join(sorted(tags)) or "unstated"
        kinds[key] += n
        per_src[src] = (key, n, src in pf)
    res["P2"] = {"values_by_header_tags": dict(kinds),
                 "in_scope_non14c_sources": sorted(s for s, (k, n, inpf) in per_src.items() if inpf and k not in ("14c", "unstated")),
                 "in_scope_values_non14c_or_calibrated": sum(n for s, (k, n, inpf) in per_src.items() if inpf and k not in ("14c", "unstated"))}
    print(json.dumps(res["P2"])[:2500])

    # P3 typographic minus / hyphen in value_as_given with empty value_norm
    print("== P3 typographic minus", flush=True)
    rows = c.execute("SELECT source_id, variable_code, COUNT(*) FROM measurement WHERE value_norm IS NULL AND "
                     "(value_as_given LIKE '%' || char(8722) || '%' OR value_as_given LIKE '%' || char(8208) || '%' "
                     "OR value_as_given LIKE '%' || char(8211) || '%') GROUP BY 1, 2").fetchall()
    res["P3"] = {"values": sum(r[2] for r in rows), "in_scope": sum(r[2] for r in rows if r[0] in pf),
                 "by_variable": Counter({r[1]: 0 for r in rows}) and dict(Counter(dict(((r[1]), 0) for r in rows)))}
    byv = Counter()
    for s, var, n in rows:
        byv[var] += n
    res["P3"]["by_variable"] = dict(byv.most_common(15))
    print(res["P3"])

    # P4 GSC OF4924 DENS_DRY by ORIGINAL_DB: value_as_given distribution
    print("== P4 OF4924 DENS_DRY", flush=True)
    vals = [float(r[0]) for r in c.execute("SELECT value_num FROM measurement WHERE source_id = 'src:gsc:of4924' AND "
                                           "variable_as_given LIKE 'DENS_DRY%' AND value_num IS NOT NULL")]
    low = [x for x in vals if x < 300]
    res["P4"] = {"n": len(vals), "n_below_300": len(low), "median_below_300": statistics.median(low) if low else None,
                 "median_above": statistics.median([x for x in vals if x >= 300]) if len(vals) > len(low) else None}
    print(res["P4"])

    # P5 863695: samples holding more than one core ID (cells in occurrence extra)
    print("== P5 Treat 863695 merged cores", flush=True)
    ids = defaultdict(set)
    for ent, extra in c.execute("SELECT entity_id, extra_as_given FROM occurrence WHERE source_id = 'src:pangaea:863695' "
                                "AND entity_kind = 'sample'"):
        try:
            d = json.loads(extra or "{}")
        except ValueError:
            continue
        k = next((v for kk, v in d.items() if kk.startswith("ID")), None)
        if k:
            ids[ent].add(k)
    nsamp = c.execute("SELECT COUNT(DISTINCT sample_id) FROM measurement WHERE source_id = 'src:pangaea:863695'").fetchone()[0]
    res["P5"] = {"samples": nsamp, "with_core_id_cells": len(ids), "merged_multi_core": sum(1 for s in ids.values() if len(s) > 1)}
    print(res["P5"])

    # P6 PANGAEA datasets with both 'Depth ref' and 'Depth sed': which column became the position
    print("== P6 Depth ref vs Depth sed", flush=True)
    both = []
    for src in sorted(pf):
        if not src.startswith("src:pangaea:"):
            continue
        p = ROOT / (lc.get(src) or "")
        if not p.is_file():
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        end = t.find("*/")
        cols = t[end + 2:].lstrip("\n").split("\n", 1)[0]
        if "Depth ref" in cols and ("Depth sed" in cols or "Depth [m]" in cols):
            both.append(src)
    res["P6"] = {"datasets_with_depth_ref_and_depth": both,
                 "samples": c.execute(f"SELECT COUNT(DISTINCT sample_id) FROM measurement WHERE source_id IN "
                                      f"({','.join('?' * len(both))})", both).fetchone()[0] if both else 0}
    print(res["P6"])

    # P7 literature: variable_as_given starting with a number (header replaced by a data row)
    print("== P7 literature headers from data rows", flush=True)
    rows = c.execute("SELECT source_id, COUNT(*) FROM measurement WHERE (source_id LIKE 'src:doc:%' OR source_id LIKE 'src:doi:%') "
                     "AND (variable_as_given GLOB '[0-9-]*' OR variable_as_given GLOB '*[0-9].[0-9]*') GROUP BY 1").fetchall()
    tot = c.execute("SELECT COUNT(*) FROM measurement WHERE source_id LIKE 'src:doc:%' OR source_id LIKE 'src:doi:%'").fetchone()[0]
    res["P7"] = {"values": sum(r[1] for r in rows), "sources": len(rows), "of_literature_values": tot,
                 "top": sorted(rows, key=lambda r: -r[1])[:10]}
    print(res["P7"])

    # P8 A2PR7MW2P loaded from xls and csv
    print("== P8 A2PR7MW2P double load", flush=True)
    rows = c.execute("SELECT CASE WHEN source_locator LIKE '%.xls%' THEN 'xls' ELSE 'csv' END, COUNT(*) FROM measurement "
                     "WHERE source_id = 'src:adc:A2PR7MW2P' GROUP BY 1").fetchall()
    dup = c.execute("""SELECT COUNT(*) FROM (SELECT sample_id, variable_code, value_num, COUNT(*) n FROM measurement
                       WHERE source_id = 'src:adc:A2PR7MW2P' AND value_num IS NOT NULL GROUP BY 1, 2, 3 HAVING n > 1)""").fetchone()[0]
    res["P8"] = {"by_file_kind": rows, "sample_variable_value_triples_loaded_twice": dup}
    print(res["P8"])

    # P9 radiocarbon 99999 and other codes
    print("== P9 age codes", flush=True)
    res["P9"] = c.execute("SELECT source_id, value_as_given, COUNT(*) FROM measurement WHERE variable_code = 'radiocarbon_age' "
                          "AND value_num IN (99999, 9999, -9999, -999, 0) GROUP BY 1, 2").fetchall()
    print(res["P9"])

    # P10 out-of-scope material inside permafrost-scope sources: samples whose cells or labels say lake/marine/stream/runoff
    print("== P10 lake/marine/water words in sample cells of permafrost-scope sources", flush=True)
    pat = re.compile(r"\b(lake sediment|lacustrine|limnic|marine|offshore|stream water|river water|runoff|surface water|"
                     r"groundwater|seawater|sea water|gyttja|thermokarst lake|unfrozen)\b", re.I)
    hit = Counter()
    for src, extra in c.execute("SELECT source_id, extra_as_given FROM occurrence WHERE entity_kind = 'sample' AND extra_as_given IS NOT NULL"):
        if src in pf and pat.search(extra):
            hit[src] += 1
    res["P10"] = {"samples": sum(hit.values()), "sources": len(hit), "top": hit.most_common(20)}
    print(res["P10"])

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pattern_sizes.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
