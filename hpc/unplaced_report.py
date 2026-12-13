"""Which sample-level literature tables did not load, across all extraction runs (extract_tables_unplaced.csv only keeps the last).

A table counts as sample data when its stored mapping says table_type 'sample_data'; it loaded when a bundle
<doc>_<table>.json exists. Prints one line per sample-level table that did not load, with the variables it maps, and writes
hpc/out/unplaced_tables_all.csv. Run (any python): python3 hpc/unplaced_report.py [--since 2026-10-15] [--docs lit:LIT-x,...]
"""
import argparse
import csv
import json
import os
from pathlib import Path

PSDB = Path(os.environ.get("PSDB", "/path/to/psdb"))
E = Path(os.environ.get("DATA", "/path/to/psdb_data")) / "extract_tables"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="only documents added to hpc/forced_docs.txt on or after this date (YYYY-MM-DD)")
    ap.add_argument("--docs", help="comma-separated doc ids")
    a = ap.parse_args()
    if a.docs:
        docs = a.docs.split(",")
    else:
        docs = []
        for ln in open(PSDB / "hpc/forced_docs.txt", encoding="utf-8"):
            p = ln.split()
            if not p or p[0].startswith("#"):
                continue
            date = ln.rsplit("(", 1)[-1].rstrip(")\n") if "(" in ln else ""
            if not a.since or date >= a.since:
                docs.append(p[0])
    rows = []
    for d in docs:
        stem = d.replace(":", "__")
        f = E / "mappings" / f"{stem}.jsonl"
        if not f.exists():
            continue
        for ln in open(f, encoding="utf-8"):
            r = json.loads(ln)
            m = r.get("mapping") or {}
            if m.get("table_type") != "sample_data":
                continue
            loaded = (E / "bundles" / f"{stem}_{r['table_id']}.json").exists()
            vs = sorted({c.get("variable") for c in m.get("columns", []) if c.get("variable")})
            rows.append({"doc_id": d, "table_id": r["table_id"], "loaded": int(loaded), "feature_kind": m.get("feature_kind"),
                         "feature_col": m.get("feature_col"), "variables": "|".join(vs)})
    with open(PSDB / "hpc/out/unplaced_tables_all.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["doc_id", "table_id", "loaded", "feature_kind", "feature_col", "variables"])
        w.writeheader()
        w.writerows(rows)
    print(f"{len(docs)} documents, {len(rows)} sample-level tables, {sum(r['loaded'] for r in rows)} loaded")
    for r in rows:
        if not r["loaded"]:
            print(r["doc_id"], r["table_id"], r["feature_kind"], "|", r["variables"][:120])


if __name__ == "__main__":
    main()
