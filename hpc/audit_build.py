"""Human verification test for PROBE: one self-contained HTML file per helper (no installation, works offline in any browser).

Two kinds of items, drawn at random from the database (seeded, reproducible):
  A  a value copied from a table of a paper: the helper sees the page crop with the cell boxed in red and the value as PROBE stores it
  B  a column of a repository or database file mapped to a PROBE variable: header, unit and example values against the PROBE variable
Design (decision of the authors, 2026-10-14, helpers Sophia and Suzann): 250 A values and 150 B mappings in all; 50 A + 50 B are given to BOTH helpers
(agreement); each helper also gets 12 + 12 check items with a deliberate error (attention) and 6 practice items with feedback.
Items are keyed by source, locator and variable (not by database ids), so the answers stay valid after a rebuild.

Writes $PSDB/audit/: PROBE_check_<Name>.html (send to the helper), audit_key.csv (never send), audit_summary.json.
Run on Albedo (psdb env): python hpc/audit_build.py [--db db/psdb.gpkg] [--helpers Sophia,Suzann] [--seed 20261014]
"""
import argparse
import base64
import csv
import html
import json
import os
import random
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
NUMLIKE = re.compile(r"^[-+‐−–<>~±.,\d\s]+$")
# literature locators: "p49 table 1 row 13 col 4" (before 2026-10-16) or "p7 Table 2 [grid 1] row 3 col 4" (printed table number,
# then the grid index of the page; a range value spans "col 6-7")
LOC = re.compile(r"^(?:(d\d+) )?p(\d+) (?:table (\d+)|.*?\[grid (\d+)\]) row (\d+) col (\d+)(?:-\d+)?$")
N_A_SHARED, N_A_OWN, N_B_SHARED, N_B_OWN, N_GOLD_A, N_GOLD_B = 50, 100, 50, 50, 12, 12
SECONDS_A, SECONDS_B = 15, 25
NOT_CUE = {"d13c_toc": ("cc", "carb", "dic", "co2", "ch4"), "d18o_water": ("cc", "carb", "co2"), "radiocarbon_age": ("cal",)}
# header words that make a practice item clear-cut (lower case)
CUE = {"total_organic_carbon": ("toc", "organic carbon", "c org", "corg"), "total_nitrogen": ("tn", "nitrogen", "n tot"),
       "total_carbon": ("tc", "total carbon"), "radiocarbon_age": ("14c", "age"), "d18o_water": ("18o",), "d2h_water": ("2h", "δd", "dd ", "deuterium"),
       "dry_bulk_density": ("bulk density", "dbd", "bd"), "water_content_gravimetric_dry": ("water content", "moisture", "wc"),
       "ice_content_gravimetric": ("ice content", "gic"), "ice_content_volumetric": ("ice content", "vic"), "ph_sediment": ("ph",),
       "total_inorganic_carbon": ("tic",), "d13c_toc": ("13c",), "sand_fraction": ("sand",), "silt_fraction": ("silt",), "clay_fraction": ("clay",)}


def short_cite(c):
    c = re.sub(r"\s+", " ", c or "").strip()
    return c if len(c) <= 220 else c[:217] + "..."


def pdf_path(local_copy):
    p = (local_copy or "").replace("$DATA/", str(DATA) + "/")
    return Path(p) if p.lower().endswith(".pdf") and Path(p).exists() else None


def tables_of(local_copy, cache):
    """the extraction's tables file of a document: $DATA/pdf/<corpus>/<id>.pdf -> extract_tables/tables/<corpus>__<id>.json"""
    m = re.search(r"/pdf/([^/]+)/([^/]+)\.pdf$", local_copy or "")
    if not m:
        return None
    f = DATA / "extract_tables" / "tables" / f"{m.group(1)}__{m.group(2)}.json"
    if f not in cache:
        cache[f] = json.load(open(f, encoding="utf-8")) if f.exists() else None
    return cache[f]


def crop_jpeg(pdf, page_no, bbox, cell_text, row_cells):
    """JPEG (base64) of the table region with the target cell boxed in red; None when the page cannot be rendered."""
    doc = pymupdf.open(pdf)
    if not (1 <= page_no <= doc.page_count):
        return None, False
    page = doc[page_no - 1]
    x0, y0, x1, y1 = bbox if bbox else (0, 0, page.rect.width, page.rect.height)
    clip = pymupdf.Rect(max(x0 - 12, 0), max(y0 - 46, 0), min(x1 + 12, page.rect.width), min(y1 + 12, page.rect.height))
    found = False
    target = (cell_text or "").strip()
    if target:
        hits = page.search_for(target, clip=clip)
        if hits:
            ys = []                                        # the row: where its other cells sit
            for t in row_cells:
                t = (t or "").strip()
                if t and t != target and len(t) >= 2:
                    ys += [h.y0 for h in page.search_for(t, clip=clip)]
            if ys:
                ymed = sorted(ys)[len(ys) // 2]
                hits = sorted(hits, key=lambda h: abs(h.y0 - ymed))[:1]
            elif len(hits) > 1:
                hits = hits[:0]                           # several places, no row to choose by: box nothing rather than guess
            digits = re.sub(r"^[−\-–+<>~≤≥]+\s*", "", target)
            for h in hits:
                r = pymupdf.Rect(h)
                if digits and digits != target:              # sign and digits stored as separate pieces of text: take both
                    for d in page.search_for(digits, clip=clip):
                        if abs(d.y0 - h.y0) < 4 and h.x0 - 2 <= d.x0 <= h.x1 + 25:
                            r |= d
                r = pymupdf.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2)
                page.draw_rect(r, color=(0.85, 0, 0), width=1.6)
                found = True
    zoom = min(2.2, 1100 / max(clip.width, 1))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip)
    return base64.b64encode(pix.tobytes("jpg", jpg_quality=72)).decode(), found


def corrupt_value(v, rng):
    """a visibly different number of the same shape (one digit changed) for a check item"""
    digits = [i for i, ch in enumerate(v) if ch.isdigit()]
    if not digits:
        return v + "0"
    i = rng.choice(digits)
    return v[:i] + str((int(v[i]) + rng.choice([2, 3, 4, 5, 6])) % 10) + v[i + 1:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(PSDB / "db" / "psdb.gpkg"))
    ap.add_argument("--helpers", default="Sophia,Suzann")
    ap.add_argument("--seed", type=int, default=20261014)
    ap.add_argument("--out", default=str(PSDB / "outgoing" / "audit"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    vocab = {r[0]: (r[1], r[2], r[3]) for r in c.execute("SELECT code, label, definition, canonical_unit FROM vocab_term WHERE slot = 'variable'")}

    def var_text(code):
        lab, d, unit = vocab.get(code, (code, "", ""))
        d = re.split(r"\s*Basis/notes:", d or "")[0].strip()
        return lab, d, unit

    # ---------------- A: values from paper tables ----------------
    rows = c.execute("""SELECT m.measurement_id, m.source_id, m.source_locator, m.variable_code, m.variable_as_given, m.value_as_given,
                               m.unit_as_given, s.citation, s.local_copy, s.source_type, o.label_as_given
                        FROM measurement m JOIN source s USING(source_id) LEFT JOIN occurrence o ON o.occurrence_id = m.occurrence_id
                        WHERE m.source_locator LIKE '%table % row % col %' AND m.value_as_given IS NOT NULL""").fetchall()
    by_stratum = defaultdict(list)
    for r in rows:
        corpus = (re.search(r"/pdf/([^/]+)/", r[8] or "") or [None, "other"])[1]
        by_stratum[corpus].append(r)
    need_a = N_A_SHARED + 2 * N_A_OWN + 2 * N_GOLD_A + 6
    total = sum(len(v) for v in by_stratum.values())
    alloc = {k: max(15, round(need_a * 1.6 * len(v) / total)) for k, v in by_stratum.items()}   # oversample: some cannot be rendered
    cache, items_a, skipped = {}, [], Counter()
    for corpus, pool in by_stratum.items():
        rng.shuffle(pool)
        taken, seen_tables = 0, Counter()
        for (mid, src, loc, var, vag, val, unit, cite, lc, stype, lab) in pool:
            if taken >= alloc[corpus]:
                break
            m = LOC.match(loc or "")
            pdf = pdf_path(lc)
            tj = tables_of(lc, cache) if pdf else None
            if not (m and pdf and tj):
                skipped["no pdf or tables file"] += 1
                continue
            part, page_no, t_index, row, col = m.group(1), int(m.group(2)), int(m.group(3) or m.group(4)), int(m.group(5)), int(m.group(6))
            if part:
                skipped["part of a report volume"] += 1
                continue
            t = next((t for t in tj["tables"] if t.get("page") == page_no and t.get("index") == t_index), None)
            if t is None or row > len(t["cells"]) or col > len(t["cells"][row - 1]):
                skipped["table not found"] += 1
                continue
            key = (src, page_no, t_index)
            if seen_tables[key] >= 2:                     # spread the sample over many tables
                continue
            cells = t["cells"][row - 1]
            img, found = crop_jpeg(pdf, page_no, t.get("bbox"), cells[col - 1], cells)
            if not img:
                skipped["page not rendered"] += 1
                continue
            seen_tables[key] += 1
            taken += 1
            vl, vd, vu = var_text(var)
            head = vag or " ".join(dict.fromkeys(x.strip() for x in (r_[col - 1] for r_ in t["cells"][:max(t.get("header_rows_hint") or 2, 2)]
                                                                       if col - 1 < len(r_)) if x.strip() and not NUMLIKE.match(x.strip())))
            items_a.append({"kind": "A", "key": f"{src}|{loc}|{var}", "corpus": corpus, "img": img, "boxed": found,
                            "cite": short_cite(cite), "page": page_no, "table": t.get("label") or f"table {t_index} on page {page_no}",
                            "row_label": lab or cells[0], "header": head, "value": val, "unit": unit or "", "var": var,
                            "cell": (cells[col - 1] or "").strip(),
                            "var_label": vl, "var_def": vd, "truth_value": val})
    rng.shuffle(items_a)

    # ---------------- B: column mappings of repository and database files ----------------
    groups = c.execute("""SELECT m.source_id, m.variable_as_given, coalesce(m.unit_as_given, ''), m.variable_code, count(*),
                                 max(m.qc_note), s.citation, s.handle_or_url
                          FROM measurement m JOIN source s USING(source_id)
                          WHERE m.source_locator NOT LIKE '%table % row % col %'
                          GROUP BY 1, 2, 3, 4""").fetchall()
    by_repo = defaultdict(list)
    for g in groups:
        by_repo[g[0].split(":")[1] if ":" in g[0] else g[0]].append(g)
    need_b = N_B_SHARED + 2 * N_B_OWN + 2 * N_GOLD_B + 6
    nval = {k: sum(g[4] for g in v) for k, v in by_repo.items()}
    tot = sum(nval.values())
    alloc_b = {k: min(len(v), max(6, round(need_b * 1.2 * nval[k] / tot))) for k, v in by_repo.items()}
    items_b = []
    for repo, pool in by_repo.items():
        for g in rng.sample(pool, alloc_b[repo]):
            src, vag, unit, var, n, note, cite, url = g
            ex = [r[0] for r in c.execute("""SELECT value_as_given FROM measurement WHERE source_id = ? AND variable_as_given IS ? AND
                                             coalesce(unit_as_given, '') = ? AND variable_code = ? AND value_as_given IS NOT NULL LIMIT 6""",
                                          (src, vag, unit, var))]
            vl, vd, vu = var_text(var)
            items_b.append({"kind": "B", "key": f"{src}|{vag}|{unit}|{var}", "repo": repo, "var": var, "cite": short_cite(cite), "url": url or "",
                            "header": vag or "(no header)", "unit": unit, "unit_note": "unit read from the dataset's metadata"
                            if note and "EML" in note.upper() else "", "examples": ex, "n_values": n, "var_label": vl, "var_def": vd,
                            "var_unit": vu or ""})
    rng.shuffle(items_b)

    # ---------------- split: shared, own, check items, practice ----------------
    helpers = [h.strip() for h in a.helpers.split(",") if h.strip()]
    pool_a, pool_b = list(items_a), list(items_b)
    def take(pool, n):
        got = pool[:n]
        del pool[:n]
        return got
    def clear_a(x):                                       # the boxed cell reads exactly the stored value and the header names the variable
        hd = x["header"].lower()
        return (x["boxed"] and x["cell"] == x["value"] and any(k in hd for k in CUE.get(x["var"], ()))
                and not any(k in hd for k in NOT_CUE.get(x["var"], ())))
    def clear_b(x):
        hd = (x["header"] or "").lower()
        return any(k in hd for k in CUE.get(x["var"], ())) and not any(k in hd for k in NOT_CUE.get(x["var"], ()))
    def take_where(pool, n, ok):
        got = [x for x in pool if ok(x)][:n]
        for x in got:
            pool.remove(x)
        return got
    practice = take_where(pool_a, 3, clear_a) + take_where(pool_b, 3, clear_b)
    for k, it in enumerate(practice):                      # one check item per kind in the practice
        it["id"], it["expected"] = f"P{k + 1}", "correct"
    practice[2]["shown_value"] = corrupt_value(practice[2]["value"], rng); practice[2]["expected"] = "value_differs"
    others = [v for v in vocab if v != practice[5].get("key", "").split("|")[-1]]
    practice[5]["gold_var"] = rng.choice(others); practice[5]["expected"] = "wrong_variable"
    shared = take(pool_a, N_A_SHARED) + take(pool_b, N_B_SHARED)
    key_rows, files = [], {}
    by_helper = {}
    for h in helpers:
        own = take(pool_a, N_A_OWN) + take(pool_b, N_B_OWN)
        gold = []
        for it in take(pool_a, N_GOLD_A):
            it = dict(it, shown_value=corrupt_value(it["value"], rng), expected="value_differs", gold=True); gold.append(it)
        for it in take(pool_b, N_GOLD_B):
            alt = rng.choice([v for v in vocab if v != it["key"].split("|")[-1] and vocab[v][0] != it["var_label"]])
            it = dict(it, gold_var=alt, expected="wrong_variable", gold=True); gold.append(it)
        lst = [dict(x, share="both") for x in shared] + [dict(x, share="own") for x in own] + gold
        rng.shuffle(lst)
        by_helper[h] = lst
    for h, lst in by_helper.items():
        shown = []
        for i, it in enumerate(lst, 1):
            iid = f"{h[:2].upper()}{i:03d}"
            x = dict(it, id=iid)
            if x.get("gold_var"):
                gl, gd, gu = var_text(x["gold_var"])
                x["var_label"], x["var_def"], x["var_unit"] = gl, gd, gu
            key_rows.append({"helper": h, "item": iid, "kind": x["kind"], "share": x.get("share", ""), "check_item": int(bool(x.get("gold"))),
                             "expected_if_check": x.get("expected", ""), "key": x["key"],
                             "value_in_probe": x.get("value", ""), "value_shown": x.get("shown_value", x.get("value", "")),
                             "variable_shown": x["var_label"], "boxed_in_red": int(bool(x.get("boxed", False)))})
            shown.append(x)
        prac = []
        for x in practice:
            x = dict(x)
            if x.get("gold_var"):
                gl, gd, gu = var_text(x["gold_var"])
                x["var_label"], x["var_def"], x["var_unit"] = gl, gd, gu
            prac.append(x)
        page = render_html(h, prac, shown)
        f = out / f"PROBE_check_{h}.html"
        f.write_text(page, encoding="utf-8")
        files[h] = {"file": str(f), "items": len(shown), "MB": round(f.stat().st_size / 1e6, 1),
                    "minutes": round((sum(SECONDS_A if x["kind"] == "A" else SECONDS_B for x in shown) + 6 * 30) / 60)}
    with open(out / "audit_key.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(key_rows[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(key_rows)
    summary = {"seed": a.seed, "helpers": files, "paper_values_available": len(rows), "A_items_built": len(items_a),
               "B_mappings_available": len(groups), "B_items_built": len(items_b), "A_by_corpus": Counter(x["corpus"] for x in items_a),
               "B_by_repository": Counter(x["repo"] for x in items_b), "A_skipped": skipped,
               "A_cell_boxed_share": round(sum(1 for x in items_a if x["boxed"]) / max(len(items_a), 1), 3)}
    (out / "audit_summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))


def item_json(x):
    keep = {k: x.get(k) for k in ("id", "kind", "img", "boxed", "cite", "page", "table", "row_label", "header", "unit", "var_label",
                                  "var_def", "var_unit", "url", "unit_note", "examples", "expected")}
    keep["value"] = x.get("shown_value", x.get("value"))
    return keep


def render_html(helper, practice, items):
    data = json.dumps({"helper": helper, "practice": [item_json(x) for x in practice],
                       "items": [dict(item_json(x), expected=None) for x in items]}, ensure_ascii=False)
    n = len(items)
    minutes = round((sum(SECONDS_A if x["kind"] == "A" else SECONDS_B for x in items) + 180) / 60)
    return TEMPLATE.replace("__DATA__", data.replace("</", "<\\/")).replace("__NAME__", html.escape(helper)) \
                   .replace("__N__", str(n)).replace("__MIN__", str(minutes)).replace("__HOURS__", f"{minutes / 60:.1f}".rstrip("0").rstrip("."))


TEMPLATE = (Path(__file__).with_name("audit_template.html")).read_text(encoding="utf-8")

if __name__ == "__main__":
    main()
