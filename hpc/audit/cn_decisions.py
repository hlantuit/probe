"""One decision per C/N column (source, column as given), from the C/N pass of 2026-10-27 (cn_record_check.py, cn_text_pass.py,
cn_llm.py), written to hpc/cn_column_decisions.csv for corrections.cn_decided.
Precedence, per part of the definition:
  basis   the column's own records (a definite form, or 'TOC = TC' with one basis) > molar/atomic/weight in the heading or the
          parameter comment > the documentation read by the local model (quote verified) > by mass, by convention (decision of the authors, 2026-10-27:
          a ratio whose basis is never stated is taken as by mass, the usual reading, and the paper says so)
  carbon  the column's own records (a 2/3 majority) > TOC or TC named in the heading or parameter > the only carbon the source measured > the
          documentation (local model) > 'TOC = TC' on every record (the same numbers either way) > unknown
Code: atomic -> cn_ratio_atomic; mass + TOC -> toc_tn_ratio_mass; mass + TC -> tc_tn_ratio_mass; carbon unknown -> cn_ratio_unspecified.
Run (laptop): python hpc/audit/cn_decisions.py cn_check
"""
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

D = Path(sys.argv[1])
OUT = Path(__file__).resolve().parents[1] / "cn_column_decisions.csv"
DEF = {"toc_tn_ratio_mass": ("TOC", "mass"), "tc_tn_ratio_mass": ("TC", "mass"), "cn_ratio_atomic": (None, "atomic")}

recs = defaultdict(list)
for r in csv.DictReader(open(D / "cn_records.csv", encoding="utf-8")):
    recs[(r["source_id"], r["variable_as_given"])].append(r)
text = {(r["source_id"], r["variable_as_given"]): r for r in csv.DictReader(open(D / "cn_text_pass.csv", encoding="utf-8"))}
llm = {}
for r in csv.DictReader(open(D / "cn_llm_decisions.csv", encoding="utf-8")):
    llm[(r["source_id"], r["variable_as_given"])] = r

rows = []
for key, rs in sorted(recs.items()):
    stored = Counter(r["stored_code"] for r in rs)
    carb, bas = Counter(), Counter()
    for r in rs:
        v = r["verdict"]
        if r["suggested_code"] and not v.startswith(("ambiguous", "inverted")):
            c0, b0 = v.split()[0].split("/")[0], v.split()[1]
            carb["TOC" if c0 == "LOI-C" else c0] += 1
            bas[b0] += 1
        elif v.startswith("ambiguous: TOC = TC"):
            bas["atomic" if "atomic" in v else "mass"] += 1
    t, l = text.get(key, {}), llm.get(key, {})
    head = (key[1] + " " + t.get("parameter_line", "")).lower()
    why = t.get("why", "")
    if bas:
        basis, hb = bas.most_common(1)[0][0], f"basis from the records ({bas.most_common(1)[0][1]}/{len(rs)})"
    elif any(k in head for k in ("molar", "atomic", "mol/mol")):
        basis, hb = "atomic", "basis stated atomic/molar in the heading or parameter"
    elif any(k in head for k in ("weight ratio", "mass ratio", "wt/wt")):
        basis, hb = "mass", "basis stated by mass in the heading or parameter"
    elif l.get("basis") in ("mass", "atomic"):
        basis, hb = l["basis"], "basis from the documentation (local model, quote verified)"
    else:
        basis, hb = "mass", "basis never stated: by mass by convention (PI 2026-10-27)"
    allsame = all(r["verdict"].startswith("ambiguous: TOC = TC") for r in rs)
    if carb and carb.most_common(1)[0][1] >= 2 / 3 * sum(carb.values()):
        carbon, hc = carb.most_common(1)[0][0], f"carbon from the records ({carb.most_common(1)[0][1]}/{len(rs)})"
    elif "carbon from the heading/parameter: " in why:
        carbon, hc = why.split("carbon from the heading/parameter: ")[1].split(";")[0].strip(), "carbon named in the heading or parameter"
    elif "measured TOC and no TC" in why:
        carbon, hc = "TOC", "the source measured TOC and no TC"
    elif "measured TC and no TOC" in why:
        carbon, hc = "TC", "the source measured TC and no TOC"
    elif l.get("carbon") in ("TOC", "TC"):
        carbon, hc = l["carbon"], "carbon from the documentation (local model, quote verified)"
    elif allsame:
        carbon, hc = "TOC", "TOC = TC on every sample (no carbonate): TOC/TN and TC/TN are the same numbers"
    else:
        carbon, hc = None, "carbon unknown"
    if basis == "atomic":
        code = "cn_ratio_atomic"
    elif carbon in ("TOC", "TC"):
        code = "toc_tn_ratio_mass" if carbon == "TOC" else "tc_tn_ratio_mass"
    else:
        code = "cn_ratio_unspecified"
    rows.append({"source_id": key[0], "variable_as_given": key[1], "n_records": len(rs), "stored": ";".join(f"{k}:{v}" for k, v in stored.items()),
                 "code": code, "carbon": carbon or "", "basis": basis, "evidence": f"{hc}; {hb}",
                 "changes": sum(v for k, v in stored.items() if k != code)})
with open(OUT, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
    w.writeheader(); w.writerows(rows)
ch = [r for r in rows if r["changes"]]
print(f"{len(rows)} columns; {len(ch)} change, {sum(r['changes'] for r in ch)} records")
for r in sorted(ch, key=lambda r: -r["changes"]):
    print(f"  {r['source_id']:34s} {r['variable_as_given'][:38]:38s} {r['stored']:40s} -> {r['code']:20s} {r['evidence']}")
print(Counter(r["evidence"].split("; ")[1] for r in rows))
