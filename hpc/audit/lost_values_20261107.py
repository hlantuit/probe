"""(2026-11-07, read-only) which values of A2H12V928 / A2445HF16 the rebuild of 7 November lost against its snapshot: per file x variable,
and the rows that are in the snapshot only (sample label, value as given, locator)."""
import sqlite3
import sys
from collections import Counter

old = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
new = sqlite3.connect(f"file:{sys.argv[2]}?mode=ro", uri=True)
Q = """SELECT m.variable_code, m.value_as_given, m.source_locator, s.label, sf.label_as_given FROM measurement m
       LEFT JOIN sample s USING(sample_id) LEFT JOIN sampling_feature sf ON sf.sf_id = s.sf_id WHERE m.source_id = ?"""
for src in ("src:adc:A2H12V928", "src:adc:A2445HF16"):
    a, b = old.execute(Q, (src,)).fetchall(), new.execute(Q, (src,)).fetchall()
    fa = Counter((r[0], (r[2] or "").split(":")[0]) for r in a)
    fb = Counter((r[0], (r[2] or "").split(":")[0]) for r in b)
    print("==", src, len(a), "->", len(b))
    for k in sorted(set(fa) | set(fb)):
        if fa[k] != fb[k]:
            print("  ", k, fa[k], "->", fb[k])
    ka = Counter((r[0], r[1], r[4]) for r in a)
    kb = Counter((r[0], r[1], r[4]) for r in b)
    lost = ka - kb
    print("   values in the snapshot only (variable, value, feature):", sum(lost.values()))
    for k, n in list(lost.items())[:25]:
        ex = next(r for r in a if (r[0], r[1], r[4]) == k)
        print("    ", n, k, "| sample", ex[3], "|", (ex[2] or "")[:90])
    gained = kb - ka
    print("   values in the new database only:", sum(gained.values()), list(gained.items())[:10])
