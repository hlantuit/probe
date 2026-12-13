"""Second pass of the per-record C/N check (2026-10-27): the records whose own numbers cannot decide TOC vs TC or mass vs atomic
(cn_records.csv verdicts 'ambiguous ...', 'untestable ...', 'no match') are decided per source and column from what the source says:
  1. the column heading and, for PANGAEA, the parameter line of data.tab (name, unit, comment): 'weight'/'mass' -> mass,
     'molar'/'atomic'/'mol' -> atomic; 'TOC'/'organic' -> TOC, 'TC'/'total carbon' -> TC;
  2. which carbon the source measured at all: a source with TOC and no TC (or TC and no TOC) can only have based its ratio on it.
Whatever stays open (neither rule decides) is listed for reading the methods. Read-only.
Writes $DATA/audit/cn_text_pass.csv (one row per source and column). Run on Albedo (psdb env): python hpc/audit/cn_text_pass.py
"""
import csv
import os
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OPEN = ("ambiguous", "untestable", "no match")


def pangaea_param(src, vag):
    m = re.match(r"src:pangaea:(\d+)$", src)
    f = ROOT / "harvest_databases" / "raw" / "pangaea" / (m.group(1) if m else "-") / "data.tab"
    if not f.exists():
        return ""
    head = f.read_text(encoding="utf-8", errors="replace").split("*/", 1)[0]
    name = re.split(r"\s*[\[(]", vag)[0].strip().lower()
    for line in head.split("\n"):
        if name and line.strip().lower().startswith(name):
            return re.sub(r"\s+", " ", line.strip())
    return ""


def basis_from(text):
    t = text.lower()
    if re.search(r"\bmolar\b|\batomic\b|mol/mol|\bmol\b", t):
        return "atomic"
    if re.search(r"\bweight\b|\bmass\b|w/w|wt", t):
        return "mass"
    return ""


def carbon_from(text):
    t = text.lower()
    if re.search(r"\btoc\b|organic|\bc ?org\b|\bsoc\b", t):
        return "TOC"
    if re.search(r"\btc\b|total carbon|carbon, total", t):
        return "TC"
    return ""


def main():
    recs = list(csv.DictReader(open(DATA / "audit" / "cn_records.csv", encoding="utf-8")))
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    has = defaultdict(set)
    for src, var in c.execute("""SELECT DISTINCT source_id, variable_code FROM measurement
                                 WHERE variable_code IN ('total_organic_carbon', 'total_carbon', 'organic_carbon_from_loi')"""):
        has[src].add({"total_organic_carbon": "TOC", "total_carbon": "TC", "organic_carbon_from_loi": "LOI-C"}[var])
    groups = defaultdict(list)
    for r in recs:
        if r["verdict"].startswith(OPEN):
            groups[(r["source_id"], r["variable_as_given"], r["stored_code"])].append(r["verdict"].split(" (")[0])
    out = []
    for (src, vag, stored), vs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        param = pangaea_param(src, vag) if src.startswith("src:pangaea:") else ""
        text = f"{vag} {param}"
        b, cb = basis_from(text), carbon_from(text)
        why = []
        if b:
            why.append(f"basis from the heading/parameter: {b}")
        if cb:
            why.append(f"carbon from the heading/parameter: {cb}")
        elif has[src] == {"TOC"} or has[src] == {"TOC", "LOI-C"}:
            cb, _ = "TOC", why.append("the source measured TOC and no TC")
        elif has[src] == {"TC"}:
            cb, _ = "TC", why.append("the source measured TC and no TOC")
        need_c = any(v.startswith("ambiguous: TOC") or "no carbon" in v or v == "no match" for v in vs)
        need_b = any("mass and atomic" in v or v == "no match" or "untestable" in v for v in vs)
        decided_c = cb or ("" if need_c else "n/a")
        decided_b = b or ("" if need_b else "n/a")
        if decided_c and decided_b:
            code = {"atomic": "cn_ratio_atomic"}.get(b) or {"TOC": "toc_tn_ratio_mass", "TC": "tc_tn_ratio_mass"}.get(cb) or stored
            status = "decided"
        else:
            code, status = "", "read the methods: " + ", ".join(x for x, y in (("carbon (TOC or TC)", decided_c), ("basis (mass or atomic)", decided_b)) if not y)
        out.append({"source_id": src, "variable_as_given": vag, "stored_code": stored, "n_records": len(vs),
                    "open_verdicts": "; ".join(f"{k}: {n}" for k, n in Counter(vs).most_common()), "carbon_in_source": "+".join(sorted(has[src])) or "none",
                    "parameter_line": param[:300], "status": status, "decided_code": code, "agrees": ("yes" if code == stored else "NO") if code else "",
                    "why": "; ".join(why)})
    with open(DATA / "audit" / "cn_text_pass.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(out)
    dec = [o for o in out if o["status"] == "decided"]
    print(f"{len(out)} source columns with open records ({sum(o['n_records'] for o in out)} records)")
    print(f"  decided from the source's own text or carbon: {len(dec)} columns, {sum(o['n_records'] for o in dec)} records; "
          f"of these the stored code disagrees in {sum(o['agrees'] == 'NO' for o in dec)} columns ({sum(o['n_records'] for o in dec if o['agrees'] == 'NO')} records)")
    rest = [o for o in out if o["status"] != "decided"]
    print(f"  still open (methods to read): {len(rest)} columns, {sum(o['n_records'] for o in rest)} records in {len({o['source_id'] for o in rest})} sources")
    for o in rest[:25]:
        print(f"    {o['n_records']:4d} {o['source_id']} | {o['variable_as_given'][:45]} | {o['status']} | C in source: {o['carbon_in_source']}")


if __name__ == "__main__":
    main()
