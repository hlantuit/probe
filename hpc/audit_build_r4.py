"""Manual verification, round 4 (2026-10-23): three self-contained HTML files, chosen to find SYSTEMATIC errors.

Helpers (Suzann Ohl, Sophia Libera), the same two kinds as round 1 (hpc/audit_build.py, template hpc/audit_template.html), so the
answers compare with Yiyang's and Jiaquan's:
  A  one value per TABLE COLUMN of a paper (not per value): a misread column (wrong variable, unit, one-row shift) repeats down the
     table, so one answer covers every row. Columns are drawn with weight sqrt(number of values loaded), at most 3 per document.
  B  one column of a repository or PANGAEA file mapped to a PROBE variable, drawn with weight n_values x risk, where the risk is 3 for
     the variable families in which rounds 2 and 3 found systematic faults (water and ice basis, densities, grain size, C/N, ages,
     ion units, isotopes, carbon), else 1.
  Columns and mappings checked in round 1 (audit_key.csv) are left out. Each helper gets shared items (agreement),
  own items, check items with a deliberate error (attention) and the 6 practice items.
decision of the authors (Hugues):
  C  the scope of a source the rules left 'unclear' (hpc/out/scope_sources.csv), largest first: one answer settles every sample of the
     source. Options: permafrost or active layer / lake / marine / other non-permafrost / can't tell.
  B  the highest-volume risky mappings not given to the helpers (expert judgement on basis and meaning).
Items are keyed by source, locator and variable (A), source|column|unit|variable (B) or source_id (C): stable across rebuilds.
Writes $PSDB/audit_r4/: PROBE_check_<Name>.html (send), audit_key_r4.csv (never send), summary_r4.json.
Run on Albedo (psdb env): python hpc/audit_build_r4.py [--seed 20261023]
"""
import argparse
import csv
import json
import math
import random
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import audit_build as AB

PSDB, DATA = AB.PSDB, AB.DATA
HELPERS = ("Suzann", "Sophia")
N_A_SHARED, N_A_OWN, N_B_SHARED, N_B_OWN, N_GOLD_A, N_GOLD_B = 40, 100, 30, 60, 10, 10
N_PI_C, N_PI_B = 60, 30
RISKY = re.compile(r"^(water_content|ice_content|excess_ice|visible_ice|.*bulk_density|.*_fraction|grain_size|cn_ratio|toc_tn|c_n_ratio|"
                   r".*_age|radiocarbon|calibrated|element_conc|.*_water$|d18o|d2h|d13c|d_excess|salinity|loss_on_ignition|total_.*carbon|"
                   r"total_nitrogen|organic_carbon|dry_|wet_)")


def weighted_order(items, weight, rng):
    """weighted sampling without replacement (Efraimidis-Spirakis): an order in which heavy items tend to come first"""
    return [x for _, x in sorted(((rng.random() ** (1.0 / max(weight(x), 1e-9)), x) for x in items), key=lambda t: -t[0])]


def pangaea_abstract(src):
    m = re.match(r"src:pangaea:(\d+)$", src or "")
    f = PSDB / "harvest_databases" / "raw" / "pangaea" / (m.group(1) if m else "-") / "data.tab"
    if not f.exists():
        return ""
    head = f.read_text(encoding="utf-8", errors="replace")[:8000]
    a = re.search(r"\nAbstract:\t([^\n]+)", head)
    return (a.group(1) if a else "")[:900]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(PSDB / "db" / "psdb.gpkg"))
    ap.add_argument("--seed", type=int, default=20261023)
    ap.add_argument("--out", default=str(PSDB / "outgoing" / "audit_r4"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    vocab = {r[0]: (r[1], r[2], r[3]) for r in c.execute("SELECT code, label, definition, canonical_unit FROM vocab_term WHERE slot = 'variable'")}

    def var_text(code):
        lab, d, unit = vocab.get(code, (code, "", ""))
        return lab, re.split(r"\s*Basis/notes:", d or "")[0].strip(), unit

    done_r1 = {r["key"] for r in csv.DictReader(open(PSDB / "outgoing" / "audit" / "audit_key.csv", encoding="utf-8"))}
    scope = {r["source_id"]: r for r in csv.DictReader(open(PSDB / "hpc" / "out" / "scope_sources.csv", encoding="utf-8"))}
    in_scope = lambda src: (scope.get(src) or {}).get("scope") == "permafrost_or_active_layer"

    # ---------------- A: one value per table column of a paper ----------------
    rows = c.execute("""SELECT m.measurement_id, m.source_id, m.source_locator, m.variable_code, m.variable_as_given, m.value_as_given,
                               m.unit_as_given, s.citation, s.local_copy, s.source_type, o.label_as_given
                        FROM measurement m JOIN source s USING(source_id) LEFT JOIN occurrence o ON o.occurrence_id = m.occurrence_id
                        WHERE m.source_locator LIKE '%row % col %' AND m.value_as_given IS NOT NULL""").fetchall()
    cols = defaultdict(list)                             # (source, part, page, grid, col, variable) -> rows
    for r in rows:
        m = AB.LOC.match(r[2] or "")
        if m and in_scope(r[1]) and f"{r[1]}|{r[2]}|{r[3]}" not in done_r1:
            cols[(r[1], m.group(1), int(m.group(2)), int(m.group(3) or m.group(4)), int(m.group(6)), r[3])].append((r, m))
    cache, items_a, per_doc, skipped = {}, [], Counter(), Counter()
    need_a = N_A_SHARED + 2 * N_A_OWN + 2 * N_GOLD_A + 3
    order = weighted_order(list(cols), lambda k: math.sqrt(len(cols[k])), rng)
    used = defaultdict(set)                              # column -> rows already drawn
    # pass 1: at most 3 columns per document; pass 2: 8; pass 3: a second row of the columns with 10 rows or more (a row shift shows
    # on any row, and the literature holds only a few hundred unchecked columns)
    plan = [(k, 3) for k in order] + [(k, 8) for k in order] + [(k, 99) for k in order if len(cols[k]) >= 10]
    for key, cap in plan:
        if len(items_a) >= need_a:
            break
        src, part, page_no, t_index, col, var = key
        if part or (cap < 99 and (used[key] or per_doc[src] >= cap)) or (cap == 99 and len(used[key]) != 1):
            continue
        free = [x for x in cols[key] if x[0][0] not in used[key]]
        if not free:
            continue
        (mid, src, loc, var, vag, val, unit, cite, lc, stype, lab), m = rng.choice(free)
        used[key].add(mid)
        pdf = AB.pdf_path(lc)
        tj = AB.tables_of(lc, cache) if pdf else None
        t = next((t for t in (tj or {}).get("tables", []) if t.get("page") == page_no and t.get("index") == t_index), None)
        row = int(m.group(5))
        if not (pdf and t) or row > len(t["cells"]) or col > len(t["cells"][row - 1]):
            skipped["no pdf, tables file or cell"] += 1
            continue
        cells = t["cells"][row - 1]
        img, found = AB.crop_jpeg(pdf, page_no, t.get("bbox"), cells[col - 1], cells)
        if not img:
            skipped["page not rendered"] += 1
            continue
        per_doc[src] += 1
        vl, vd, vu = var_text(var)
        head = vag or " ".join(dict.fromkeys(x.strip() for x in (r_[col - 1] for r_ in t["cells"][:max(t.get("header_rows_hint") or 2, 2)]
                                                                   if col - 1 < len(r_)) if x.strip() and not AB.NUMLIKE.match(x.strip())))
        items_a.append({"kind": "A", "key": f"{src}|{loc}|{var}", "img": img, "boxed": found, "cite": AB.short_cite(cite), "page": page_no,
                        "table": t.get("label") or f"table {t_index} on page {page_no}", "row_label": lab or cells[0], "header": head,
                        "value": val, "unit": unit or "", "var": var, "cell": (cells[col - 1] or "").strip(), "var_label": vl, "var_def": vd,
                        "n_rows_covered": len(cols[key]) if len(used[key]) == 1 else 0})   # a second row covers no new rows

    # ---------------- B: column mappings, weighted by values x risk ----------------
    groups = c.execute("""SELECT m.source_id, m.variable_as_given, coalesce(m.unit_as_given, ''), m.variable_code, count(*), max(m.qc_note),
                                 s.citation, s.handle_or_url
                          FROM measurement m JOIN source s USING(source_id)
                          WHERE m.source_locator NOT LIKE '%row % col %' GROUP BY 1, 2, 3, 4""").fetchall()
    groups = [g for g in groups if in_scope(g[0]) and f"{g[0]}|{g[1]}|{g[2]}|{g[3]}" not in done_r1]
    risk = lambda g: 3.0 if RISKY.match(g[3] or "") else 1.0

    def b_item(g):
        src, vag, unit, var, n, note, cite, url = g
        ex = [r[0] for r in c.execute("""SELECT value_as_given FROM measurement WHERE source_id = ? AND variable_as_given IS ? AND
                                         coalesce(unit_as_given, '') = ? AND variable_code = ? AND value_as_given IS NOT NULL LIMIT 6""",
                                      (src, vag, unit, var))]
        vl, vd, vu = var_text(var)
        return {"kind": "B", "key": f"{src}|{vag}|{unit}|{var}", "var": var, "cite": AB.short_cite(cite), "url": url or "",
                "header": vag or "(no header)", "unit": unit, "unit_note": "unit read from the dataset's metadata" if note and "EML" in note.upper()
                else "", "examples": ex, "n_values": n, "var_label": vl, "var_def": vd, "var_unit": vu or "", "risky": risk(g) > 1}
    # the authors gets the heaviest risky mappings (expert judgement); the helpers a weighted draw from the rest
    risky_sorted = sorted((g for g in groups if risk(g) > 1), key=lambda g: -g[4])
    pi_b = [b_item(g) for g in risky_sorted[:N_PI_B]]
    taken = {x["key"] for x in pi_b}
    need_b = N_B_SHARED + 2 * N_B_OWN + 2 * N_GOLD_B + 3
    per_src = Counter()
    items_b = []
    for g in weighted_order([g for g in groups if f"{g[0]}|{g[1]}|{g[2]}|{g[3]}" not in taken], lambda g: g[4] * risk(g), rng):
        if len(items_b) >= need_b:
            break
        if per_src[g[0]] >= 4:                            # spread over sources
            continue
        per_src[g[0]] += 1
        items_b.append(b_item(g))

    # ---------------- C (authors): scope of the unclear sources, largest first ----------------
    unclear = sorted((r for r in scope.values() if r.get("scope") == "unclear"), key=lambda r: -int(r.get("n_samples") or 0))
    cites = dict(c.execute("SELECT source_id, citation FROM source"))
    items_c = [{"kind": "C", "key": r["source_id"], "cite": AB.short_cite(cites.get(r["source_id"], "")), "abstract": pangaea_abstract(r["source_id"]),
                "n_samples": int(r.get("n_samples") or 0), "evidence": (r.get("evidence") or "")[:400],
                "url": ("https://doi.pangaea.de/10.1594/PANGAEA." + r["source_id"].split(":")[-1]) if r["source_id"].startswith("src:pangaea:") else ""}
               for r in unclear if int(r.get("n_samples") or 0) > 0][:N_PI_C]

    # ---------------- split as in round 1; the authors file has no practice or check items ----------------
    pool_a, pool_b = list(items_a), list(items_b)
    take = lambda pool, n: [pool.pop(0) for _ in range(min(n, len(pool)))]
    practice = [x for x in pool_a if x["boxed"] and x["cell"] == x["value"]][:3] + [x for x in pool_b if not x["risky"]][:3]
    for x in practice:
        (pool_a if x["kind"] == "A" else pool_b).remove(x)
    for k, it in enumerate(practice):
        it["id"], it["expected"] = f"P{k + 1}", "correct"
    practice[2]["shown_value"] = AB.corrupt_value(practice[2]["value"], rng); practice[2]["expected"] = "value_differs"
    practice[5]["gold_var"] = rng.choice([v for v in vocab if v != practice[5]["var"]]); practice[5]["expected"] = "wrong_variable"
    shared = take(pool_a, N_A_SHARED) + take(pool_b, N_B_SHARED)
    files, key_rows = {}, []
    lists = {}
    for h in HELPERS:
        own = take(pool_a, N_A_OWN) + take(pool_b, N_B_OWN)
        gold = [dict(it, shown_value=AB.corrupt_value(it["value"], rng), expected="value_differs", gold=True) for it in take(pool_a, N_GOLD_A)]
        gold += [dict(it, gold_var=rng.choice([v for v in vocab if v != it["var"] and vocab[v][0] != it["var_label"]]), expected="wrong_variable",
                      gold=True) for it in take(pool_b, N_GOLD_B)]
        lst = [dict(x, share="both") for x in shared] + [dict(x, share="own") for x in own] + gold
        rng.shuffle(lst)
        lists[h] = lst
    pi = [dict(x, share="pi") for x in items_c] + [dict(x, share="pi") for x in pi_b]
    lists["Hugues"] = pi
    for h, lst in lists.items():
        shown = []
        for i, it in enumerate(lst, 1):
            x = dict(it, id=f"{h[:2].upper()}{i:03d}")
            if x.get("gold_var"):
                x["var_label"], x["var_def"], x["var_unit"] = var_text(x["gold_var"])
            key_rows.append({"person": h, "item": x["id"], "kind": x["kind"], "share": x.get("share", ""), "check_item": int(bool(x.get("gold"))),
                             "expected_if_check": x.get("expected", ""), "key": x["key"], "value_in_probe": x.get("value", ""),
                             "value_shown": x.get("shown_value", x.get("value", "")), "variable_shown": x.get("var_label", ""),
                             "n_rows_covered": x.get("n_rows_covered", x.get("n_values", x.get("n_samples", ""))),
                             "boxed_in_red": int(bool(x.get("boxed", False)))})
            shown.append(x)
        prac = [] if h == "Hugues" else [dict(x, **dict(zip(("var_label", "var_def", "var_unit"), var_text(x["gold_var"])))) if x.get("gold_var")
                                          else dict(x) for x in practice]
        page = render(h, prac, shown)
        f = out / f"PROBE_check_{h}.html"
        f.write_text(page, encoding="utf-8")
        files[h] = {"file": str(f), "items": len(shown), "MB": round(f.stat().st_size / 1e6, 1),
                    "by_kind": dict(Counter(x["kind"] for x in shown))}
    with open(out / "audit_key_r4.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(key_rows[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(key_rows)
    summary = {"seed": a.seed, "files": files, "A_columns_available": len(cols), "A_built": len(items_a), "A_rows_covered": sum(x["n_rows_covered"] for x in items_a),
               "B_mappings_available": len(groups), "B_built": len(items_b) + len(pi_b), "B_values_covered": sum(x["n_values"] for x in items_b + pi_b),
               "C_sources": len(items_c), "C_samples_covered": sum(x["n_samples"] for x in items_c), "A_skipped": skipped}
    (out / "summary_r4.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))


def render(person, practice, items):
    data = json.dumps({"helper": person, "practice": [item_json(x) for x in practice],
                       "items": [dict(item_json(x), expected=None) for x in items]}, ensure_ascii=False)
    sec = {"A": AB.SECONDS_A, "B": AB.SECONDS_B, "C": 45}
    minutes = round((sum(sec[x["kind"]] for x in items) + (180 if practice else 0)) / 60)
    return AB.TEMPLATE.replace("__DATA__", data.replace("</", "<\\/")).replace("__NAME__", person).replace("__N__", str(len(items))) \
                      .replace("__MIN__", str(minutes)).replace("__HOURS__", f"{minutes / 60:.1f}".rstrip("0").rstrip("."))


def item_json(x):
    keep = AB.item_json(x)
    keep.update({k: x.get(k) for k in ("abstract", "n_samples", "evidence") if x.get(k) is not None})
    return keep


if __name__ == "__main__":
    main()
