"""column check, round 4b (2026-10-24): a 30-minute set in the style of the helpers' kind B questions (one column of a repository or
PANGAEA file mapped to a PROBE variable; one answer covers every value of the column), for expert judgement on the meaning and basis.
Draws the highest-volume mappings of the risky families (water and ice basis, densities, carbon kinds, grain size, C/N, ages, isotopes,
ions) that nobody has checked: not in round 1 (audit_key.csv), not in round 4 (audit_key_r4.csv),
at most 3 per source. Each card adds what the source itself says about the column: the PANGAEA parameter line (method, comment) or the
Arctic Data Center EML attribute definition. Writes $PSDB/PROBE_columns_Hugues.html and columns_key_r4b.csv.
Run on Albedo (psdb env): python hpc/audit_build_r4b_pi.py [--n 70]
"""
import argparse
import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

import audit_build as AB
from audit_build_r4 import RISKY

PSDB = AB.PSDB


def pangaea_param(sid, vag):
    m = re.match(r"src:pangaea:(\d+)$", sid)
    f = PSDB / "harvest_databases" / "raw" / "pangaea" / (m.group(1) if m else "-") / "data.tab"
    if not f.exists() or not vag:
        return ""
    head = f.read_text(encoding="utf-8", errors="replace").split("*/", 1)[0]
    blk = re.search(r"\nParameter\(s\):(.*?)\n(?:License|Size|Status|Comment)", head, re.S)
    name = re.split(r"\s*[\[(]", vag)[0].strip().lower()
    for line in (blk.group(1) if blk else "").split("\n"):
        if name and line.strip().lower().startswith(name):
            return re.sub(r"\s+", " ", line.strip())[:500]
    return ""


def eml_attr(local, vag):
    if not (local or "").endswith(".xml") or not vag:
        return ""
    try:
        t = (PSDB / local).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    name = re.split(r"\s+\(", vag)[0].strip()
    for a in re.findall(r"<attribute\b.*?</attribute>", t, re.S):
        n = re.search(r"<attributeName>\s*(.*?)\s*</attributeName>", a, re.S)
        if n and n.group(1).strip().lower() == name.lower():
            d = re.search(r"<attributeDefinition>(.*?)</attributeDefinition>", a, re.S)
            u = re.search(r"<(?:standardUnit|customUnit)>(.*?)</", a, re.S)
            return (re.sub(r"\s+", " ", d.group(1)).strip() if d else "") + (f" [unit: {u.group(1).strip()}]" if u else "")
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(PSDB / "db" / "psdb.gpkg"))
    ap.add_argument("--n", type=int, default=70)
    ap.add_argument("--out", default=str(PSDB / "outgoing" / "audit_r4"))
    a = ap.parse_args()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    vocab = {r[0]: (r[1], r[2], r[3]) for r in c.execute("SELECT code, label, definition, canonical_unit FROM vocab_term WHERE slot = 'variable'")}
    done = {r["key"] for r in csv.DictReader(open(PSDB / "outgoing" / "audit" / "audit_key.csv", encoding="utf-8"))}
    done |= {r["key"] for r in csv.DictReader(open(PSDB / "outgoing" / "audit_r4" / "audit_key_r4.csv", encoding="utf-8"))}
    scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open(PSDB / "hpc" / "out" / "scope_sources.csv", encoding="utf-8"))}
    groups = c.execute("""SELECT m.source_id, m.variable_as_given, coalesce(m.unit_as_given, ''), m.variable_code, count(*), s.citation,
                                 s.handle_or_url, s.local_copy
                          FROM measurement m JOIN source s USING(source_id)
                          WHERE m.source_locator NOT LIKE '%row % col %' GROUP BY 1, 2, 3, 4""").fetchall()
    groups = [g for g in groups if scope.get(g[0]) == "permafrost_or_active_layer" and RISKY.match(g[3] or "")
              and f"{g[0]}|{g[1]}|{g[2]}|{g[3]}" not in done]
    groups.sort(key=lambda g: -g[4])
    per_src, items = Counter(), []
    for src, vag, unit, var, n, cite, url, local in groups:
        if len(items) >= a.n:
            break
        if per_src[src] >= 3:
            continue
        per_src[src] += 1
        ex = [r[0] for r in c.execute("""SELECT value_as_given FROM measurement WHERE source_id = ? AND variable_as_given IS ? AND
                                         coalesce(unit_as_given, '') = ? AND variable_code = ? AND value_as_given IS NOT NULL LIMIT 8""",
                                      (src, vag, unit, var))]
        lab, d, vu = vocab.get(var, (var, "", ""))
        sdef = pangaea_param(src, vag) if src.startswith("src:pangaea:") else eml_attr(local, vag)
        items.append({"kind": "B", "key": f"{src}|{vag}|{unit}|{var}", "var": var, "cite": AB.short_cite(cite), "url": url or "",
                      "header": vag or "(no header)", "unit": unit, "unit_note": "", "examples": ex, "n_values": n, "var_label": lab,
                      "var_def": re.split(r"\s*Basis/notes:", d or "")[0].strip(), "var_unit": vu or "", "risky": True, "src_def": sdef})
    out = Path(a.out)
    shown = []
    for i, it in enumerate(items, 1):
        shown.append(dict(AB.item_json(dict(it, id=f"HC{i:03d}")), src_def=it["src_def"], n_values=it["n_values"], expected=None))
    data = json.dumps({"helper": "Hugues", "practice": [], "items": shown}, ensure_ascii=False)
    minutes = round(len(shown) * 25 / 60)
    page = AB.TEMPLATE.replace("__DATA__", data.replace("</", "<\\/")).replace("__NAME__", "Hugues (columns)").replace("__N__", str(len(shown))) \
                      .replace("__MIN__", str(minutes)).replace("__HOURS__", f"{minutes / 60:.1f}".rstrip("0").rstrip("."))
    page = page.replace('const KEY = "probe_check_" + D.helper;', 'const KEY = "probe_check_cols_r4b";')
    (out / "PROBE_columns_Hugues.html").write_text(page, encoding="utf-8")
    with open(out / "columns_key_r4b.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["item", "key", "n_values", "has_source_definition"])
        w.writerows([x["id"], it["key"], it["n_values"], int(bool(it["src_def"]))] for x, it in zip(shown, items))
    print(json.dumps({"items": len(shown), "values_covered": sum(x["n_values"] for x in items), "with_source_definition":
                      sum(bool(x["src_def"]) for x in items), "sources": len(per_src), "minutes": minutes,
                      "by_variable": Counter(x["var"] for x in items).most_common(12)}, default=str))


if __name__ == "__main__":
    main()
