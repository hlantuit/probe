"""Count how the AWI/PANGAEA terms of crosswalks/xw_awi_pangaea_patterns.csv are used in the harvested datasets.

Inputs: raw_strings/pangaea_strings.csv (descriptor values) and raw_strings/pangaea/*.tab headers.
Outputs:
  crosswalks/xw_awi_pangaea_observed.csv   pattern, canonical term, target, n_distinct_strings, n_datasets, examples
  crosswalks/pangaea_ice_content_parameter_usage.csv  how the parameter 'Ice content [%]' (and water-content parameters)
      are qualified (COMMENT / METHOD) per dataset - counts are datasets, computed here.
"""
import csv
import os
import re
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
import sys
sys.path.insert(0, HERE)
import data_crosswalks as XW  # noqa: E402

RAW = os.path.join(ROOT, "raw_strings")
KEEP = re.compile(r"cryostruct|cryotext|ice type|samp type|ice desc|ice content|sample comment|lithology|description|material", re.I)


def main():
    vals = defaultdict(set)
    with open(os.path.join(RAW, "pangaea_strings.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if KEEP.search(r["column"]):
                vals[r["value"]].add(r["pangaea_id"])
    out = []
    for pat, canon, target, rel, note in XW.AWI_TERMS:
        rx = re.compile(pat, re.I)
        hits = [(v, ds) for v, ds in vals.items() if rx.search(v)]
        dsets = set()
        for _, ds in hits:
            dsets |= ds
        out.append(dict(pattern=pat, canonical_term=canon, target=target, relation=rel, n_distinct_strings=len(hits), n_datasets=len(dsets),
                        examples=" || ".join(sorted(v for v, _ in hits)[:5])[:400]))
    with open(os.path.join(ROOT, "crosswalks", "xw_awi_pangaea_observed.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    # ice-content parameter qualifiers per dataset
    usage = defaultdict(set)
    pdir = os.path.join(RAW, "pangaea")
    for fn in os.listdir(pdir):
        if not fn.endswith(".tab"):
            continue
        head = open(os.path.join(pdir, fn), encoding="utf-8", errors="replace").read().split("*/", 1)[0]
        for line in head.splitlines():
            line = line.replace("Parameter(s):", "").strip()
            m = re.match(r"(Ice content|Water content, wet mass|Water content, dry mass|Ice content, gravimetric|Ice content, volumetric|Water content|Ground-ice) \[([^\]]*)\]", line)
            if not m:
                continue
            qual = []
            for k in ("METHOD/DEVICE", "COMMENT"):
                mm = re.search(k + r": ([^*]+)", line)
                if mm:
                    qual.append(f"{k}: {mm.group(1).strip()[:80]}")
            usage[(m.group(1), m.group(2), " | ".join(qual) or "(no qualifier)")].add(fn[:-4])
    with open(os.path.join(ROOT, "crosswalks", "pangaea_ice_content_parameter_usage.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["parameter", "unit", "qualifier", "n_datasets", "example_datasets"])
        for (p, u, q), ds in sorted(usage.items(), key=lambda x: (-len(x[1]), x[0])):
            w.writerow([p, u, q, len(ds), " ".join(sorted(ds)[:6])])
    print("patterns", len(out), "usage rows", len(usage))


if __name__ == "__main__":
    main()
