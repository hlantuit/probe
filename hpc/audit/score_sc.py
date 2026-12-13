"""Score the source-complete review: verdict counts per stratum and item, and errors weighted by n_affected against the values of each source.
  python hpc/audit/score_sc.py  ->  score_sc.txt, score_sc_errors.csv"""
import csv, re, sys
from collections import Counter, defaultdict
from pathlib import Path
A = Path(__file__).resolve().parents[2] / "outgoing" / "audit" / "agentic"
idx = {r["packet"]: r for r in csv.DictReader(open(A / "source_complete" / "index.csv", encoding="utf-8"))}
by_item, by_stratum, errs, rowv = Counter(), defaultdict(Counter), [], Counter()
bad = []
for f in sorted((A / "verdicts_sc").glob("*.csv")):
    pk = f.stem
    try:
        rows = list(csv.DictReader(open(f, encoding="utf-8-sig")))
    except Exception as ex:
        bad.append((pk, str(ex))); continue
    st = idx.get(pk, {}).get("stratum", "?")
    for r in rows:
        v = (r.get("verdict") or "").strip().lower()
        it = (r.get("item") or "").strip()
        by_item[(it, v)] += 1
        by_stratum[st][v] += 1
        if it == "row_measurement":
            rowv[(st, v)] += 1
        if v == "error":
            n = re.match(r"\s*~?(\d[\d,]*)", r.get("n_affected") or "")
            errs.append({"packet": pk, "stratum": st, "item": it, "target": r.get("target", ""), "error_class": r.get("error_class", ""),
                         "n_affected": int(n.group(1).replace(",", "")) if n else 0, "note": (r.get("note") or "")[:200]})
lines = [f"verdict files: {len(list((A / 'verdicts_sc').glob('*.csv')))}; unreadable: {bad}"]
for st, c in sorted(by_stratum.items()):
    lines.append(f"{st:11} " + "  ".join(f"{k}={c[k]}" for k in ("correct", "error", "doubtful", "unverifiable")))
lines.append("sampled-row measurements: " + "  ".join(f"{s}/{v}={n}" for (s, v), n in sorted(rowv.items())))
items = sorted({i for i, _ in by_item})
for i in items:
    lines.append(f"  {i:16} " + "  ".join(f"{v}={by_item[(i, v)]}" for v in ("correct", "error", "doubtful", "unverifiable") if by_item[(i, v)]))
per_src = defaultdict(int)
for e in errs:
    per_src[e["packet"]] += e["n_affected"]
lines.append("\nerrors by packet (sum of n_affected, as reported; overlapping counts not removed) vs values in the packet:")
for pk, n in sorted(per_src.items(), key=lambda x: -x[1]):
    lines.append(f"  {pk:60} {n:7d}  values {idx.get(pk, {}).get('values', '?')}")
cls = Counter()
for e in errs:
    cls[e["error_class"]] += e["n_affected"]
lines.append("\nn_affected by error class: " + ", ".join(f"{k}={v}" for k, v in cls.most_common()))
(A / "score_sc.txt").write_text("\n".join(lines), encoding="utf-8")
with open(A / "score_sc_errors.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(errs[0])); w.writeheader(); w.writerows(sorted(errs, key=lambda e: -e["n_affected"]))
print("\n".join(lines))
