"""Examples of the borehole rule (decisions of the authors 1A/2A, hpc/scope_check.py feature_rule_rows) for the authors: per class (out / unclear) and
source, a few boreholes or pits with their whole log (depth, description, frozen state) and the measurements that leave the headline.
Read-only. Run: $PY hpc/audit/borehole_rule_examples.py [--n 2] [--seed 7] > examples.md
"""
import argparse
import random
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scope_check as S  # noqa: E402

DB = Path(__file__).resolve().parents[2] / "db" / "psdb.gpkg"
PIT_RX = re.compile(r"test\s*-?\s*pit", re.I)           # as hpc/yukon_adapter.py
DEPTH = "CASE unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'ft' THEN 0.3048 END"


def kind_of(c, sf):
    t, dev, lab, note = c.execute("SELECT sf_type_code, device_as_given, label_as_given, note FROM sampling_feature WHERE sf_id = ?",
                                  (sf,)).fetchone()
    blob = " ".join(x or "" for x in (t, dev, lab, note)).lower()
    texts = " ".join(r[0] or "" for r in c.execute("SELECT description_as_given FROM interval WHERE sf_id = ?", (sf,))).lower()
    if PIT_RX.search(blob) or PIT_RX.search(texts) or "pit" in (t or "").lower():
        return "test pit"
    return "drilled hole" if any(w in blob for w in ("borehole", "drill", "auger", "bh")) or (t or "").lower().endswith("borehole") else (t or "?")


def show(c, sf, src, evidence):
    t, dev, lab, lat, lon, d0, tl, site = c.execute(
        "SELECT f.sf_type_code, f.device_as_given, f.label_as_given, f.lat, f.lon, f.date_start, f.total_length_m, s.name "
        "FROM sampling_feature f JOIN site s ON s.site_id = f.site_id WHERE f.sf_id = ?", (sf,)).fetchone()
    print(f"\n#### {lab}  ({kind_of(c, sf)})")
    print(f"- **Source:** `{src}`; feature type {t or '-'}; device {dev or '-'}; site {site}")
    print(f"- **Position:** {lat:.4f}, {lon:.4f}; date {d0 or '-'}; total depth {tl if tl is not None else '-'} m")
    print(f"- **Rule says:** {evidence}")
    print("\n| top (m) | bottom (m) | kind | log as given | frozen state |\n|---|---|---|---|---|")
    rows = c.execute(f"""SELECT i.interval_kind, i.label_as_given, i.description_as_given, i.frozen_state,
                                MIN(COALESCE(p.top, p.value) * {DEPTH.replace('unit', 'p.unit')}), MAX(COALESCE(p.bottom, p.value) * {DEPTH.replace('unit', 'p.unit')})
                         FROM interval i LEFT JOIN position p ON p.interval_id = i.interval_id
                         WHERE i.sf_id = ? AND i.source_id = ? GROUP BY i.interval_id ORDER BY 5, 6""", (sf, src)).fetchall()
    for k, labl, desc, fs, top, bot in rows[:14]:
        txt = " ".join(x for x in (labl, desc) if x).replace("|", "/")[:110]
        f = lambda v: "" if v is None else f"{v:.2f}"
        print(f"| {f(top)} | {f(bot)} | {k} | {txt} | {fs or '–'} |")
    if len(rows) > 14:
        print(f"| … | | | {len(rows) - 14} more intervals | |")
    ms = c.execute("""SELECT m.variable_code, COUNT(*), GROUP_CONCAT(DISTINCT m.value_as_given) FROM measurement m
                      JOIN sample s ON s.sample_id = m.sample_id WHERE s.sf_id = ? GROUP BY 1 ORDER BY 2 DESC""", (sf,)).fetchall()
    ns = c.execute("SELECT COUNT(*) FROM sample WHERE sf_id = ?", (sf,)).fetchone()[0]
    print(f"\n- **Samples:** {ns}; measurements: " +
          ("; ".join(f"{v} ×{n} ({(vals or '')[:40]})" for v, n, vals in ms[:6]) or "none"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rows = S.feature_rule_rows(DB)
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rnd = random.Random(a.seed)
    print("# Borehole rule: examples (read-only, live database)\n")
    for src in S.BOREHOLE_RULE_SOURCES:
        for sc in ("other", "unclear"):
            grp = [r for r in rows if r["source_ids"] == src and r["scope"] == sc]
            kinds = Counter(kind_of(c, r["sf_id"]) for r in grp)
            print(f"\n## {src}: {'OUT' if sc == 'other' else 'UNCLEAR'} ({len(grp)} features; {dict(kinds)})")
            by_kind = {}
            for r in grp:
                by_kind.setdefault(kind_of(c, r["sf_id"]), []).append(r)
            for k, lst in sorted(by_kind.items(), key=lambda kv: -len(kv[1]))[:2]:
                for r in rnd.sample(lst, min(a.n if len(by_kind) == 1 else 1, len(lst))):
                    show(c, r["sf_id"], src, r["evidence"])


if __name__ == "__main__":
    main()
