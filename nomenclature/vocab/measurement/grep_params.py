"""grep_params.py REGEX [REGEX...] -> matching rows of sources/pangaea_param_harvest.csv"""
import csv, re, sys
from pathlib import Path
rows = list(csv.DictReader(open(Path(__file__).parent / "sources" / "pangaea_param_harvest.csv", encoding="utf-8")))
for pat in sys.argv[1:]:
    rx = re.compile(pat, re.I)
    print(f"## {pat}")
    for r in rows:
        if rx.search(r["name"]):
            print(f"  {r['param_id']:<14} n={r['n_datasets']:<4} {r['name']} [{r['units_seen(count)'][:60]}]")
