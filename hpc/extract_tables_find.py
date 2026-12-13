"""Stage 1 of hpc/extract_tables.py: find the tables of one document and keep every cell VERBATIM.

Three routes, tried in this order for a document:
  xml    the text came from XML (hpc/extract_xml.py): '#TABLE ... #ENDTABLE' TSV blocks with caption and notes
  pdf    born-digital PDF, pdfplumber:
           1. ruled tables (pdfplumber's own cell finder on drawn lines)
           2. rule-bounded tables: the three-line ('booktabs') tables of nearly every journal. The table is the block between
              its top and bottom rule; columns come from the empty vertical gutters of the BODY lines, and header words that
              span several columns are repeated in each (as extract_xml.py does for merged cells)
           3. caption-anchored tables without any rule (typed reports), accepted only when they look tabular
  text   plain-text tables (aligned columns in a .txt: OCR output, typed reports)
Pages named by the screening come first; then every other page (both passes happen in one run, named pages are flagged).

A table is a dict: table_id, kind, page, index, bbox, caption, label, continued, notes, header_rows_hint, cells (list of rows of
strings, rectangular), merged (list of [row, col] that repeat the text of a merged cell), numeric_fraction, named_page.
Locators used downstream:  p<page> table <index> row <r> col <c>   (1-based rows and columns of `cells`; xml: xml table <index> ...).
Nothing is cleaned beyond collapsing white space inside a cell; a table that looks wrong is dropped, never repaired.
"""
import bisect
import io
import math
import re
import time
from collections import Counter

from extract_tables_common import VERSION, file_md5, is_numeric_like, parse_pages, squash, ws

CAPTION_RE = re.compile(r"^\s*(?:(?:supplementary|supplemental|appendix|online|extended data)\s+)?"
                        r"(?:table|tab\.|tabelle|tableau|tabla|таблица|табл\.)\s*"
                        r"(?P<label>(?:[A-Z]{1,2}\s)?[A-Za-z]{0,2}\d+(?:[.\-]\d+)*[A-Za-z]?|[IVX]{1,5})\b[\s.:–—-]*", re.I)
# (source-complete review, 2026-10-27, literature_053) 'Tab. A 6-1:' (BzPM 0653 Appendix 6): a letter prefix printed with a space before the number; the label
# is stored without the space ('Table A6-1')


def caption_label(m):
    return "Table " + re.sub(r"\s+", "", m.group("label"))
_NOT_CAPTION = re.compile(r"^\s*\S+\s+\S+\s+(?:shows?|lists?|summari[sz]es?|gives?|presents?|displays?|compares?|contains?|provides?|"
                          r"reports?|indicates?|illustrates?|reveals?|and|or|are|is|was|were|has|have)\b", re.I)
_CONT_RE = re.compile(r"continued|cont\.|fortsetzung|продолжен", re.I)
MAX_COLS = 45
RULE_MAX_H = 1.3          # pt: a drawn object this flat is a rule
RULE_MIN_W = 18.0


# ----------------------------------------------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------------------------------------------
def cell_text(s):
    return ws(s)


def table_stats(cells):
    flat = [c for r in cells for c in r]
    nonempty = [c for c in flat if c.strip()]
    num = sum(1 for c in nonempty if is_numeric_like(c))
    return {"n_rows": len(cells), "n_cols": max((len(r) for r in cells), default=0), "n_cells": len(flat),
            "n_nonempty": len(nonempty), "numeric_fraction": round(num / len(nonempty), 3) if nonempty else 0.0,
            "fill": round(len(nonempty) / len(flat), 3) if flat else 0.0}


def clean_matrix(rows):
    """Rectangular matrix of cell strings; empty rows and empty columns dropped. Returns (cells, kept_rows, kept_cols)
    where kept_* are the original indices (so merged-cell positions can be remapped)."""
    rows = [[cell_text(c) for c in r] for r in rows]
    w = max((len(r) for r in rows), default=0)
    rows = [r + [""] * (w - len(r)) for r in rows]
    keep_r = [i for i, r in enumerate(rows) if any(c for c in r)]
    rows = [rows[i] for i in keep_r]
    keep_c = [j for j in range(w) if any(r[j] for r in rows)]
    rows = [[r[j] for j in keep_c] for r in rows]
    return rows, keep_r, keep_c


def acceptable(cells, min_rows=3, min_cols=2, min_nonempty=8, min_fill=0.25):
    st = table_stats(cells)
    if st["n_rows"] < min_rows or st["n_cols"] < min_cols or st["n_cols"] > MAX_COLS:
        return False
    if st["n_nonempty"] < min_nonempty or st["fill"] < min_fill:
        return False
    n_cid = sum(1 for r in cells for c in r if "(cid:" in c)
    if n_cid > 0.25 * max(st["n_nonempty"], 1):                  # unmapped glyphs everywhere: the text layer is garbage (a Sigma or Delta in a heading is not)
        return False
    return True


# ----------------------------------------------------------------------------------------------------------------
# PDF: lines of words, rules, captions
# ----------------------------------------------------------------------------------------------------------------
def cluster_lines(words):
    """Group pdfplumber words into text lines (words sorted by vertical centre). A word joins a line when its centre lies
    within 0.45 x the larger of the two heights of the line's centre; a smaller word (sub- or superscript) within 0.55 x the
    line height. The tolerance is local: tables use a smaller font than the body text of the same page."""
    if not words:
        return []
    lines = []
    for w in sorted(words, key=lambda w: (w["top"] + w["bottom"]) / 2):
        mid = (w["top"] + w["bottom"]) / 2
        h = max(w["bottom"] - w["top"], 1.0)
        best = None
        for L in lines[-4:]:
            tol = 0.55 * L["h"] if h < 0.8 * L["h"] else 0.45 * max(h, L["h"])
            d = abs(mid - L["mid"])
            if d <= tol and (best is None or d < best[0]):
                best = (d, L)
        if best:
            L = best[1]
            L["words"].append(w)
            L["hs"].append(h)
            L["h"] = max(L["h"], h)
            L["mid"] = (L["mid"] * (len(L["words"]) - 1) + mid) / len(L["words"])
            L["top"], L["bottom"] = min(L["top"], w["top"]), max(L["bottom"], w["bottom"])
        else:
            lines.append({"words": [w], "hs": [h], "h": h, "mid": mid, "top": w["top"], "bottom": w["bottom"]})
    for L in lines:
        L["words"].sort(key=lambda w: w["x0"])
        L["x0"], L["x1"] = L["words"][0]["x0"], max(w["x1"] for w in L["words"])
        L["text"] = " ".join(w["text"] for w in L["words"])
        hs = sorted(L["hs"])
        L["med_h"] = hs[len(hs) // 2]
    lines.sort(key=lambda L: L["mid"])
    return lines


def horizontal_rules(page, page_height):
    """Merged horizontal rules [{y, x0, x1}] from lines, rects and (thin filled) curves."""
    segs = []
    for coll in (page.lines, page.rects, page.curves):
        for o in coll:
            h = o["bottom"] - o["top"]
            w = o["x1"] - o["x0"]
            if h <= RULE_MAX_H and w >= RULE_MIN_W:
                y = (o["top"] + o["bottom"]) / 2
                if 0.045 * page_height < y < 0.955 * page_height:       # not the running head or foot rule
                    segs.append([y, o["x0"], o["x1"]])
    segs.sort()
    merged = []
    for y, x0, x1 in segs:
        for m in merged:
            if abs(m["y"] - y) <= 0.9 and x0 <= m["x1"] + 3.5 and x1 >= m["x0"] - 3.5:
                m["x0"], m["x1"] = min(m["x0"], x0), max(m["x1"], x1)
                break
        else:
            merged.append({"y": y, "x0": x0, "x1": x1})
    # a second pass: segments of one rule that were split into several pieces on the same y
    changed = True
    while changed:
        changed = False
        for i in range(len(merged)):
            for j in range(i + 1, len(merged)):
                a, b = merged[i], merged[j]
                if abs(a["y"] - b["y"]) <= 0.9 and b["x0"] <= a["x1"] + 3.5 and b["x1"] >= a["x0"] - 3.5:
                    a["x0"], a["x1"] = min(a["x0"], b["x0"]), max(a["x1"], b["x1"])
                    del merged[j]
                    changed = True
                    break
            if changed:
                break
    merged.sort(key=lambda m: m["y"])
    return merged


def find_captions(lines):
    """Caption lines of the page: [{line_index, label, text, top, bottom, x0, x1, continued}]. Consecutive caption lines of
    the same label (bilingual captions) and the wrapped lines that follow are joined."""
    caps = []
    for i, L in enumerate(lines):
        m = CAPTION_RE.match(L["text"])
        if not m or _NOT_CAPTION.match(L["text"]):
            continue
        rest = L["text"][m.end():].strip()
        if not rest and not m.group(0).strip().endswith((".", ":")):
            continue
        caps.append({"line_index": i, "label": caption_label(m), "top": L["top"], "bottom": L["bottom"],
                     "x0": L["x0"], "x1": L["x1"], "med_h": L["med_h"], "texts": [L["text"]]})
    out = []
    for c in caps:
        if out and out[-1]["label"] == c["label"] and c["line_index"] - out[-1]["last_line"] <= 2:
            out[-1]["texts"].append(lines[c["line_index"]]["text"])
            out[-1]["last_line"] = c["line_index"]
            out[-1]["bottom"] = c["bottom"]
            continue
        c["last_line"] = c["line_index"]
        out.append(c)
    for c in out:                                           # wrapped caption lines (until a gap or a long jump)
        # right margin of the caption's column: 75th percentile of the line ends of paragraph lines starting at the same x
        ends = sorted(L["x1"] for L in lines if abs(L["x0"] - c["x0"]) <= 8 and len(L["text"]) >= 40 and not CAPTION_RE.match(L["text"]))
        margin = ends[int(0.75 * (len(ends) - 1))] if len(ends) >= 3 else None
        j = c["last_line"] + 1
        while j < len(lines) and len(c["texts"]) < 8:
            L = lines[j]
            gap = L["top"] - c["bottom"]
            prev_end = lines[j - 1]["x1"]
            if gap > 0.9 * c["med_h"] or CAPTION_RE.match(L["text"]) or L["x0"] > c["x0"] + 60:
                break
            if margin is not None and prev_end < margin - 45:       # the previous line ended early: the caption is over
                break
            if len(L["words"]) >= 3 and len(real_numbers(L)) >= 2:
                break                                       # a header or data line, not caption text
            c["texts"].append(L["text"])
            c["bottom"] = L["bottom"]
            c["last_line"] = j
            j += 1
        c["text"] = " ".join(c["texts"])
        c["continued"] = bool(_CONT_RE.search(c["text"]))
    return out


def real_numbers(L):
    """Numeric words of a line, not counting a lone digit that follows a letter (a chemical subscript: 'NH 4', 'NO 3')."""
    out, prev = [], ""
    for w in L["words"]:
        t = w["text"]
        if is_numeric_like(t) and not (len(t) == 1 and t.isdigit() and prev[-1:].isalpha()):
            out.append(t)
        prev = t
    return out


def banner_line(L, table_w):
    """A line that is a section title inside a table (few groups, no numbers, nearly full width)."""
    if len(L["words"]) < 3 or (L["x1"] - L["x0"]) < 0.6 * table_w:
        return False
    if any(is_numeric_like(w["text"]) for w in L["words"]):
        return False
    gaps = [b["x0"] - a["x1"] for a, b in zip(L["words"], L["words"][1:])]
    return max(gaps, default=0) < 0.9 * L["med_h"] + 2.0


def line_groups(L, gsplit):
    """Cell candidates of a line: runs of words whose gaps are smaller than gsplit (a word space is about 0.25 em)."""
    groups, cur = [], [L["words"][0]]
    for a, b in zip(L["words"], L["words"][1:]):
        if b["x0"] - a["x1"] >= gsplit:
            groups.append(cur)
            cur = [b]
        else:
            cur.append(b)
    groups.append(cur)
    h = L["med_h"]

    def join(g):
        # letter-spaced fonts split into one-letter 'words' with gaps of ~0.13 em; a real word space is >= 0.22 em
        out = g[0]["text"]
        for a, b in zip(g, g[1:]):
            out += ("" if (b["x0"] - a["x1"]) < 0.18 * h else " ") + b["text"]
        return out

    return [{"x0": min(w["x0"] for w in g), "x1": max(w["x1"] for w in g), "text": join(g), "words": g,
             "top": min(w["top"] for w in g), "bottom": max(w["bottom"] for w in g)} for g in groups]


def grid_from_lines(lines, header_rule_ys=(), spans=(), info=None):
    """Columns from the empty gutters of the body lines; rows = lines. Returns (rows, merged, header_rows_hint, notes).
    Cell candidates are word groups (gap >= gsplit), so a long text that nearly touches the next column stays in its cell.
    A header group that sits above a short rule (cmidrule) spans the columns under that rule; a group that covers two or more
    column centres spans them too; spanning text is repeated in every column it spans (merged lists those positions).
    spans = [(x0, x1, y)] short rules; rows are lists of strings."""
    if not lines:
        return [], [], None, []
    med = lines[0]["med_h"]
    gsplit = max(3.2, 0.38 * med)
    table_w = max(L["x1"] for L in lines) - min(L["x0"] for L in lines)
    first_rule = min(header_rule_ys) if header_rule_ys else None
    head = [L for L in lines if first_rule is not None and L["mid"] < first_rule]
    body = [L for L in lines if L not in head]
    if not body:                                             # every line is above the header rule: the rule is not a header rule
        head, body = [], list(lines)
    groups = {id(L): line_groups(L, gsplit) for L in lines}
    ref = [L for L in body if not banner_line(L, table_w)] or body
    multi = [L for L in ref if len(groups[id(L)]) >= 2]      # a section title or a wrapped label (one group) says nothing about the columns
    ref = multi if len(multi) >= 3 else ref
    n = len(ref)
    tau = (0 if n <= 12 else (1 if n <= 30 else 2)) if first_rule is not None else max(1, min(3, int(0.12 * n)))
    lo = min(g["x0"] for L in ref for g in groups[id(L)])
    hi = max(g["x1"] for L in ref for g in groups[id(L)])
    step = 0.5
    nb = int((hi - lo) / step) + 3
    cov = [0] * nb
    for L in ref:
        mark = bytearray(nb)
        for g in groups[id(L)]:
            for k in range(int((g["x0"] - lo) / step), int((g["x1"] - lo) / step) + 1):
                mark[k] = 1
        for k in range(nb):
            cov[k] += mark[k]
    gmin = max(3.4, 0.42 * med)
    gutters, k = [], 0
    while k < nb:
        if cov[k] <= tau:
            j = k
            while j < nb and cov[j] <= tau:
                j += 1
            if k > 0 and j < nb and (j - k) * step >= gmin:
                gutters.append((lo + k * step, lo + j * step))
            k = j
        else:
            k += 1
    edges = [lo - 1.0] + [x for g in gutters for x in g] + [hi + 1.0]
    cols = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]

    def ov(a0, a1, b0, b1):
        return max(0.0, min(a1, b1) - max(a0, b0))

    def own_col(g):
        best = max(range(len(cols)), key=lambda i: ov(g["x0"], g["x1"], cols[i][0], cols[i][1]))
        if ov(g["x0"], g["x1"], cols[best][0], cols[best][1]) > 0:
            return best
        mid = (g["x0"] + g["x1"]) / 2
        return min(range(len(cols)), key=lambda i: abs((cols[i][0] + cols[i][1]) / 2 - mid))

    used = sorted({own_col(g) for L in ref for g in groups[id(L)]})
    if not used:
        return [], [], None, ["no columns"]
    cols = [cols[c] for c in used]
    ext = [[None, None] for _ in cols]                     # extents of the BODY groups in each column
    for L in ref:
        for g in groups[id(L)]:
            ci = min(range(len(cols)), key=lambda i: -ov(g["x0"], g["x1"], cols[i][0], cols[i][1]))
            e = ext[ci]
            e[0] = g["x0"] if e[0] is None else min(e[0], g["x0"])
            e[1] = g["x1"] if e[1] is None else max(e[1], g["x1"])
    centers = [((e[0] + e[1]) / 2 if e[0] is not None else (cols[i][0] + cols[i][1]) / 2) for i, e in enumerate(ext)]
    if info is not None:                                     # x extents of the columns (source-complete review, 2026-10-27): the template of a continuation page
        info["col_x"] = [[round(e[0] if e[0] is not None else cols[i][0], 1), round(e[1] if e[1] is not None else cols[i][1], 1)]
                         for i, e in enumerate(ext)]

    def seg_of(g):
        """The short rule (cmidrule) directly under a header group, as an index into spans, else None."""
        gm = (g["x0"] + g["x1"]) / 2
        for k, (sx0, sx1, sy) in enumerate(spans):
            if sx0 - 2 <= gm <= sx1 + 2 and 0 <= sy - g["bottom"] <= 9.0:
                return k
        return None

    def cols_of(g, L, siblings=()):
        """Columns of a group. A header over a short rule spans the columns under that rule; when several titles share one long rule
        (two titles over one line), each takes the columns nearest to its own centre."""
        hit = [i for i, cx in enumerate(centers) if g["x0"] - 1.0 <= cx <= g["x1"] + 1.0]
        if L in head:
            k = seg_of(g)
            if k is not None:
                sx0, sx1, _ = spans[k]
                under = [i for i, cx in enumerate(centers) if sx0 - 2 <= cx <= sx1 + 2]
                mates = [h for h in siblings if seg_of(h) == k]
                if len(mates) >= 2:
                    gm = (g["x0"] + g["x1"]) / 2
                    under = [i for i in under if min(mates, key=lambda h: abs((h["x0"] + h["x1"]) / 2 - centers[i])) is g]
                if len(under) >= 2:
                    return under, True
        if len(hit) >= 2:
            return hit, True
        best = max(range(len(cols)), key=lambda i: ov(g["x0"], g["x1"], cols[i][0], cols[i][1]))
        if ov(g["x0"], g["x1"], cols[best][0], cols[best][1]) > 0:
            return [best], False
        gm = (g["x0"] + g["x1"]) / 2
        return [min(range(len(centers)), key=lambda i: abs(centers[i] - gm))], False

    rows, merged = [], []
    for ri, L in enumerate(head + body):
        row = [[] for _ in cols]
        if banner_line(L, table_w):
            row[0] = [g["text"] for g in groups[id(L)]]
        else:
            gl = groups[id(L)]
            for g in gl:
                ws_ = g.get("words") or []
                if L in head and len(ws_) >= 3:
                    # packed headings ('C27 C29 C31 d13C ...' with gaps too small to split): one word per column. A title over a short
                    # rule ('Soil extract chemistry') is NOT split, unless it has six or more words.
                    wc = [max(range(len(cols)), key=lambda i: ov(w["x0"], w["x1"], cols[i][0], cols[i][1])) for w in ws_]
                    nd = len(set(wc))
                    under_rule = seg_of(g) is not None
                    if (nd >= 4 and (len(ws_) >= 6 or not under_rule)) or (nd >= 3 and not under_rule and wc == sorted(wc)):
                        for w, ci in zip(ws_, wc):
                            row[ci].append(w["text"])
                        continue
                idx, spanning = cols_of(g, L, gl)
                if L not in head and len(gl) == 1 and not any(is_numeric_like(w["text"]) for w in ws_):
                    idx, spanning = idx[:1], False                  # a section title or a wrapped label: one cell, not repeated
                for i in idx:
                    row[i].append(g["text"])
                    if spanning and i != idx[0]:
                        merged.append((ri, i))
        rows.append([" ".join(c) for c in row])
    return rows, merged, (len(head) if head else None), []


# ----------------------------------------------------------------------------------------------------------------
# PDF: ruled tables (pdfplumber's own finder) and rule-bounded tables
# ----------------------------------------------------------------------------------------------------------------
def _nearest_caption(caps, top, x0, x1, used, max_gap=140.0):
    best = None
    for c in caps:
        if id(c) in used:
            continue
        gap = top - c["bottom"]
        if -3.0 <= gap <= max_gap and not (c["x1"] < x0 - 20 or c["x0"] > x1 + 20):
            if best is None or gap < best[0]:
                best = (gap, c)
    return best[1] if best else None


def _notes_below(lines, bottom, x0, x1, caps, limit_lines=7):
    out, last = [], bottom
    cap_tops = [c["top"] for c in caps if c["top"] > bottom]
    for L in lines:
        if L["top"] < bottom - 1.0:
            continue
        if L["x1"] < x0 - 10 or L["x0"] > x1 + 10:
            continue
        if cap_tops and L["top"] >= min(cap_tops) - 2:
            break
        if L["top"] - last > 1.15 * L["med_h"] + (6 if not out else 0) or len(out) >= limit_lines:
            break
        out.append(L["text"])
        last = L["bottom"]
    return " ".join(out)


def ruled_tables(page, lines, caps, used_caps, tol_words):
    """Grid-ruled tables through pdfplumber's lines strategy; merged cells are expanded (text repeated)."""
    out = []
    try:
        found = page.find_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines", "snap_tolerance": 3,
                                  "join_tolerance": 3, "edge_min_length": 8, "min_words_vertical": 3,
                                  "intersection_tolerance": 3})
    except Exception:
        return out
    for tb in found:
        try:
            raw = tb.extract(x_tolerance=1.0, y_tolerance=5)      # 5: a superscript stays in the line of its base
        except Exception:
            continue
        if not raw or len(raw) < 2:
            continue
        # merged cells come back as None: copy the text of the cell that covers the slot
        spans = []
        cell_boxes = {}
        for ri, row in enumerate(tb.rows):
            for ci, bb in enumerate(row.cells):
                if bb is not None and ri < len(raw) and ci < len(raw[ri]):
                    cell_boxes[bb] = raw[ri][ci]
        grid = []
        for ri, row in enumerate(tb.rows):
            g = []
            for ci, bb in enumerate(row.cells):
                val = raw[ri][ci] if ri < len(raw) and ci < len(raw[ri]) else None
                if bb is None or val is None:
                    # centre of the slot: row band x column band
                    cx = None
                    cols_x = sorted({c[0] for r_ in tb.rows for c in r_.cells if c is not None} | {c[2] for r_ in tb.rows for c in r_.cells if c is not None})
                    cy = (row.bbox[1] + row.bbox[3]) / 2
                    if ci < len(cols_x) - 1:
                        cx = (cols_x[ci] + cols_x[ci + 1]) / 2
                    txt = None
                    if cx is not None:
                        for box, t in cell_boxes.items():
                            if box[0] - 0.5 <= cx <= box[2] + 0.5 and box[1] - 0.5 <= cy <= box[3] + 0.5:
                                txt = t
                                break
                    g.append(txt if txt is not None else "")
                    if txt:
                        spans.append((ri, ci))
                else:
                    g.append(val)
            grid.append(g)
        grid, spans = split_spanning_data_rows(raw, grid, spans)
        try:
            col_x = [[round(c.bbox[0], 1), round(c.bbox[2], 1)] for c in tb.columns]
        except Exception:
            col_x = None
        cells, kr, kc = clean_matrix(grid)
        if not acceptable(cells, min_rows=2, min_cols=2, min_nonempty=6, min_fill=0.3):
            continue
        merged = [(kr.index(r), kc.index(c)) for r, c in spans if r in kr and c in kc]
        x0, top, x1, bottom = tb.bbox
        inside = None
        while len(cells) > 2:                                # 'Table 1. Characteristics ...' as a row spanning every column
            first = [c for c in cells[0] if c.strip()]
            if first and len({squash(c) for c in first}) == 1 and CAPTION_RE.match(first[0]):
                inside = first[0]
                cells = cells[1:]
                merged = [(r - 1, c) for r, c in merged if r >= 1]
            else:
                break
        cap = _nearest_caption(caps, top, x0, x1, used_caps)
        if cap:
            used_caps.add(id(cap))
        caption, label, continued = (cap["text"], cap["label"], cap["continued"]) if cap else ("", None, False)
        if not cap and inside:
            m = CAPTION_RE.match(inside)
            caption, label, continued = inside, caption_label(m), bool(_CONT_RE.search(inside))
            for c in caps:                                   # the caption line of the page that sits inside the grid is used up
                if top - 2 <= c["top"] <= top + 60:
                    used_caps.add(id(c))
        t_ = {"kind": "pdf_ruled", "bbox": [round(v, 1) for v in tb.bbox], "cells": cells, "merged": merged,
              "caption": caption, "label": label, "continued": continued, "notes": _notes_below(lines, bottom, x0, x1, caps),
              "header_rows_hint": None}
        if col_x and grid and len(col_x) == len(grid[0]):
            t_["col_x"] = [col_x[i] for i in kc]
        out.append(t_)
    return out


def split_spanning_data_rows(raw, grid, spans):
    """(source-complete review, 2026-10-27, literature_023 Vasil'chuk 2018 Akkani Table 1) A section title printed as one cell over the whole row, with the first data
    row of its block inside the same ruled cell (no rule between them): 'Отбор по горизонтали ...\\n16-М-69 0 −17,69 −134 7,52'. The last line of
    the cell is a data row when it splits into exactly as many tokens as the row has columns and two or more of them are numbers: it becomes a
    row of its own under the title (before: the data row was part of the title and the sample was lost). -> (grid, spans)."""
    out, sp, shift = [], set(spans), 0
    new_spans = []
    for ri, g in enumerate(grid):
        rr = raw[ri] if ri < len(raw) else None
        lines = (rr[0] or "").split("\n") if rr and rr[0] else []
        toks = lines[-1].split() if lines else []
        if (rr and len(rr) >= 3 and len(lines) >= 2 and all(v is None for v in rr[1:]) and len(toks) == len(g)
                and sum(1 for x in toks if is_numeric_like(x)) >= 2):
            title = ws(" ".join(lines[:-1]))
            out.append([title] * len(g))
            new_spans += [(ri + shift, ci) for ci in range(1, len(g))]
            out.append(toks)
            shift += 1
            continue
        new_spans += [(ri + shift, ci) for (r_, ci) in sp if r_ == ri]
        out.append(g)
    return out, new_spans


def rule_groups(rules, lines, caps):
    """Sequences of full-width rules that belong to one table (top, [header], bottom): the same x extent, text between
    consecutive rules, no caption between. Shorter rules inside the extent (cmidrules) do not break the group; they are
    returned in g.partials. Returns [(full_rules, partial_rules)] with at least two full rules."""
    rules = sorted(rules, key=lambda r: r["y"])
    consumed, groups = set(), []
    for i, r0 in enumerate(rules):
        if i in consumed or r0["x1"] - r0["x0"] < 110:
            continue
        full, partial = [r0], []
        consumed.add(i)
        for j in range(i + 1, len(rules)):
            r = rules[j]
            if j in consumed:
                continue
            is_full = abs(r["x0"] - r0["x0"]) <= 14 and abs(r["x1"] - r0["x1"]) <= 14
            inside = r["x0"] >= r0["x0"] - 3 and r["x1"] <= r0["x1"] + 3
            if is_full:
                p = full[-1]
                between = [L for L in lines if p["y"] < L["mid"] < r["y"]]
                cap_between = any(p["y"] < c["top"] < r["y"] for c in caps)
                if not between or cap_between or (r["y"] - p["y"]) > 420:
                    break
                full.append(r)
                consumed.add(j)
            elif inside:
                partial.append(r)
                consumed.add(j)
        if len(full) >= 2:
            groups.append((full, partial))
    return groups


def _data_line(L):
    """A table body line: three or more cell groups and at least one real number (not a running text line, not a note)."""
    return len(line_groups(L, max(3.2, 0.38 * L["med_h"]))) >= 3 and bool(real_numbers(L))


def lines_below_rule(lines, bottom, x0, x1, page_h):
    """(source-complete review, 2026-10-27, literature_015 Strauss 2010 Appendices 1 and 3, literature_009 Frappier 2017 Table A6) The body lines that continue a table
    below what was taken for its bottom rule: a header block closed by a rule with the data printed under it and no rule below (a table that
    runs on to the next page), or a rule between two groups of rows (p117: the parser stopped there and the rows below were lost). The first
    line must start right under the rule and be a data line; the run ends at a gap of more than 2.5 line heights, a caption or the foot of the
    page. [] when the table ends at the rule."""
    out, last = [], bottom
    for L in lines:
        if L["top"] < bottom - 0.5 or L["x1"] < x0 - 2 or L["x0"] > x1 + 2:
            continue
        if L["bottom"] > 0.94 * page_h or CAPTION_RE.match(L["text"]):
            break
        gap = L["top"] - last
        if not out and (gap > 1.6 * L["med_h"] or not _data_line(L)):
            break
        if out and gap > 2.5 * L["med_h"]:
            break
        out.append(L)
        last = L["bottom"]
    return out


def rule_bounded_tables(page, lines, caps, used_caps, rules, page_size):
    out = []
    page_w, page_h = page_size
    taken_to = None                                          # the bottom of a table extended below its rule: rule groups inside it are its own
    for g, partial in rule_groups(rules, lines, caps):
        x0, x1 = min(r["x0"] for r in g), max(r["x1"] for r in g)
        top, bottom = g[0]["y"], g[-1]["y"]
        if taken_to is not None and top < taken_to:
            continue
        inner = [L for L in lines if top - 0.5 <= L["top"] and L["bottom"] <= bottom + 0.5 and L["x1"] >= x0 - 2 and L["x0"] <= x1 + 2]
        if len(inner) < 3:
            continue
        below = lines_below_rule(lines, bottom, x0, x1, page_h)
        header_only = bool(below) and not any(_data_line(L) for L in inner)
        if below:
            inner = inner + [L for L in below if L not in inner]
        sel = [dict(L, words=[w for w in L["words"] if w["x1"] >= x0 - 3 and w["x0"] <= x1 + 3]) for L in inner]
        sel = [L for L in sel if L["words"]]
        hs = sorted(w["bottom"] - w["top"] for L in sel for w in L["words"])
        if len(hs) < 6:
            continue
        med = hs[len(hs) // 2]
        for L in sel:
            L["x0"], L["x1"] = L["words"][0]["x0"], max(w["x1"] for w in L["words"])
            L["text"] = " ".join(w["text"] for w in L["words"])
            L["med_h"] = med
        # the header rule: the first full rule after the top rule, else the first short rule (cmidrule); a header block whose body runs
        # below its closing rule has that rule as its header rule (source-complete review, 2026-10-27)
        hdr = [bottom] if header_only else ([g[1]["y"]] if len(g) >= 3 else ([min(r["y"] for r in partial)] if partial else []))
        info = {}
        rows, merged, hint, _ = grid_from_lines(sel, hdr, spans=[(r["x0"], r["x1"], r["y"]) for r in partial], info=info)
        cells, kr, kc = clean_matrix(rows)
        if not acceptable(cells):
            continue
        merged = [(kr.index(r), kc.index(c)) for r, c in merged if r in kr and c in kc]
        if hint is not None:
            hint = sum(1 for i in kr if i < hint)
        if below:
            bottom = max(bottom, below[-1]["bottom"])
            taken_to = bottom
        cap = _nearest_caption(caps, top, x0, x1, used_caps)
        if cap:
            used_caps.add(id(cap))
        t_ = {"kind": "pdf_rules", "bbox": [round(x0, 1), round(top, 1), round(x1, 1), round(bottom, 1)], "cells": cells,
              "merged": merged, "caption": cap["text"] if cap else "", "label": cap["label"] if cap else None,
              "continued": bool(cap and cap["continued"]), "notes": _notes_below(lines, bottom, x0, x1, caps),
              "header_rows_hint": hint or None}
        if info.get("col_x") and rows and len(info["col_x"]) == len(rows[0]):
            t_["col_x"] = [info["col_x"][i] for i in kc]
        if below:
            t_["rows_below_rule"] = len(below)               # provenance: the body read below the rule (source-complete review, 2026-10-27)
        out.append(t_)
    return out


def caption_anchored_tables(page, lines, caps, used_caps, existing, page_size):
    """Tables with no drawn rule: the lines under a caption, until the next caption or a long gap; must look tabular."""
    out = []
    page_w, page_h = page_size
    for ci, c in enumerate(caps):
        if id(c) in used_caps:
            continue
        nxt = min([k["top"] for k in caps if k["top"] > c["bottom"]] + [0.94 * page_h])
        body = [L for L in lines if L["top"] >= c["bottom"] - 0.5 and L["bottom"] <= nxt + 0.5]
        # stop at a gap larger than 3 line heights once the block has started
        blk, last = [], c["bottom"]
        for L in body:
            if blk and L["top"] - last > 3.0 * L["med_h"]:
                break
            if not blk and L["top"] - last > 5.0 * L["med_h"]:
                break
            blk.append(L)
            last = L["bottom"]
        # caption lines that wrap below the caption's first lines (long single-group text) belong to the caption, not to the table
        extra = []
        while len(blk) > 4 and len(blk[0]["text"]) >= 35 and not real_numbers(blk[0]) and \
                len(line_groups(blk[0], max(3.2, 0.38 * blk[0]["med_h"]))) <= 1 and blk[0]["x0"] <= c["x0"] + 12:
            extra.append(blk.pop(0)["text"])
        if len(blk) < 4:
            continue
        x0, x1 = min(L["x0"] for L in blk), max(L["x1"] for L in blk)
        multi = sum(1 for L in blk if len(L["words"]) >= 3)
        if multi < 0.6 * len(blk):
            continue
        info = {}
        rows, merged, hint, _ = grid_from_lines(blk, (), info=info)
        cells, kr, kc = clean_matrix(rows)
        if not acceptable(cells, min_rows=4, min_cols=3, min_nonempty=10, min_fill=0.35):
            continue
        st = table_stats(cells)
        if st["numeric_fraction"] < 0.25:
            continue
        if any(_overlap(e["bbox"], [x0, blk[0]["top"], x1, blk[-1]["bottom"]]) > 0.5 for e in existing):
            continue
        used_caps.add(id(c))
        merged = [(kr.index(r), kc.index(cc)) for r, cc in merged if r in kr and cc in kc]
        out.append({"kind": "pdf_caption", "bbox": [round(x0, 1), round(blk[0]["top"], 1), round(x1, 1), round(blk[-1]["bottom"], 1)],
                    "cells": cells, "merged": merged, "caption": ws(" ".join([c["text"]] + extra)), "label": c["label"],
                    "continued": c["continued"], "notes": "", "header_rows_hint": None})
        if info.get("col_x") and rows and len(info["col_x"]) == len(rows[0]):
            out[-1]["col_x"] = [info["col_x"][i] for i in kc]
    return out


def _overlap(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max(1.0, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))
    return ix * iy / area


def heading_lines_above(tables, lines, caps):
    """A grid whose first row is already data (its headings were printed above the ruled area: Stotler 2008 Appendix B, Henkemans 2016,
    BzPM 550 Table 3-3) keeps the text lines between it and its caption (or the table above it), at most 6 lines and 90 pt, in
    t['preamble']: the mapping prompt shows them as 'TEXT LINES ABOVE THE TABLE' and the load step checks the copied headings against them
    (2026-10-16, audit F7: the variables of such grids were guessed from the numbers)."""
    for k, t in enumerate(tables):
        if t.get("kind") not in ("pdf_ruled", "pdf_rules") or t.get("preamble") or not t.get("cells"):
            continue
        first = [c for c in t["cells"][0] if c.strip()]
        if not first or (sum(1 for c in first if is_numeric_like(c)) < 0.5 * len(first)
                         and not (len(t["cells"]) >= 3 and is_data_row(t["cells"][0], t["cells"][1:]))):
            continue                                         # (source-complete review, 2026-10-27) a first row of labels, dates and words that is data counts too
        x0, top, x1, _ = t["bbox"]
        floor = max([tables[k - 1]["bbox"][3]] if k else [0.0])
        for c in caps:
            if c["bottom"] <= top + 1:
                floor = max(floor, c["bottom"])
        sel = [L for L in lines if floor - 0.5 <= L["top"] and L["bottom"] <= top + 1.5 and L["top"] >= top - 90 and L["x1"] > x0 and L["x0"] < x1]
        sel = recover_data_rows(t, sel)                      # (source-complete review, 2026-10-27) a data row printed above the ruled area is a row, not a heading
        if sel:
            t["preamble"] = [L["text"] for L in sel[-6:]]


# ----------------------------------------------------------------------------------------------------------------
# continuation pages, split tables, transposed tables (source-complete review, 2026-10-27, source-complete review of the literature tables)
# ----------------------------------------------------------------------------------------------------------------
def template_row(words, col_x):
    """The cells of one text line in the columns of another table (col_x: the x extents of its columns): each word goes to the column whose
    span (half way to the next column) holds its centre. Nothing is dropped or changed; the words of a cell are joined with a space."""
    bounds = [(col_x[i][1] + col_x[i + 1][0]) / 2.0 for i in range(len(col_x) - 1)]
    cells = [[] for _ in col_x]
    for w in sorted(words, key=lambda w: w["x0"]):
        cells[bisect.bisect_left(bounds, (w["x0"] + w["x1"]) / 2.0)].append(w["text"])
    return [" ".join(c) for c in cells]


def _filled(row):
    return {i for i, c in enumerate(row) if ws(c)}


def _has_digit(s):
    return bool(re.search(r"\d", s or ""))


def is_data_row(row, grid):
    """A row that looks like the data rows of grid: at least one number, a filled cell in the grid's first usual column that holds a digit
    (a label or a depth), and its filled columns among the columns the grid's rows fill."""
    if not grid or len(row) != len(grid[0]):
        return False
    common = Counter(i for r in grid for i in _filled(r))
    usual = {i for i, n in common.items() if n >= 0.5 * len(grid)}
    if not usual:
        return False
    lead = min(usual)
    f = _filled(row)
    return (bool(f) and f <= set(common) and len(f) >= max(2, 0.6 * len(usual))
            and any(is_numeric_like(ws(row[i])) for i in f) and _has_digit(row[lead]))


def recover_data_rows(t, sel):
    """(source-complete review, 2026-10-27, literature_014 Tam 2009 p66 'E10', literature_011 Duguay 2013 p354 '78-A-62 4.9 5 10-20 Vr-Vx') The lines just above a
    grid whose rule above them is missing on a continuation page: a line that splits into the grid's columns like a data row is the grid's
    first row, not a heading line (before: it went to the preamble, the model read it as the heading, the sample was lost). Lines are taken
    from the bottom up and the first heading-like line stops. Returns the lines left for the preamble."""
    cells = t.get("cells") or []
    if not sel or not cells:
        return sel
    nc = len(cells[0])
    rows = []
    while sel:
        L = sel[-1]
        if t.get("col_x") and len(t["col_x"]) == nc:
            row = template_row(L["words"], t["col_x"])
        else:
            toks = L["text"].split()
            row = toks if len(toks) == nc else None
        if row is None or not is_data_row(row, cells):
            break
        rows.insert(0, row)
        sel = sel[:-1]
    if rows:
        t["cells"] = rows + cells
        t["merged"] = [(r + len(rows), c) for r, c in t.get("merged") or []]
        t["rows_from_above"] = len(rows)
    return sel


def merge_split_tables(tables):
    """(source-complete review, 2026-10-27, literature_011 Duguay 2013 Table K5 p354) Tables that one table's internal rules cut into blocks on the same page: the next
    block starts right under the previous one (gap <= 14 pt), has the same x extent and number of columns, no caption of its own, and a data
    row first. They are one table (before: the blocks after the first had no heading and were not loaded)."""
    out = []
    for t in tables:
        p = out[-1] if out else None
        if (p is not None and t.get("kind") in ("pdf_rules", "pdf_ruled") and t.get("kind") == p.get("kind") and not t.get("label")
                and t.get("cells") and p.get("cells") and len(t["cells"][0]) == len(p["cells"][0])
                and 0 <= t["bbox"][1] - p["bbox"][3] <= 14 and abs(t["bbox"][0] - p["bbox"][0]) <= 6 and abs(t["bbox"][2] - p["bbox"][2]) <= 6
                and is_data_row(t["cells"][0], p["cells"])):
            n = len(p["cells"])
            p["merged"] = list(p.get("merged") or []) + [(r + n, c) for r, c in t.get("merged") or []]
            p["cells"] = p["cells"] + t["cells"]
            p["bbox"] = [min(p["bbox"][0], t["bbox"][0]), p["bbox"][1], max(p["bbox"][2], t["bbox"][2]), t["bbox"][3]]
            p["notes"] = t.get("notes") or ""
            p["joined_blocks"] = p.get("joined_blocks", 1) + 1
            continue
        out.append(t)
    return out


_SAMPLE_HEAD = re.compile(r"(?i)^\s*(?:sample|field|lab)\b")


def transpose_sample_columns(t):
    """(source-complete review, 2026-10-27, literature_050 Schirrmeister 2025 Table 1, IRSL) A table that prints its samples in COLUMNS: the top left cell is a sample
    heading ('Sample ID'), the rest of the first row names two or more samples (letters and digits), the first column below it names quantities
    (words, not ids) and the sample columns hold numbers. It is stored transposed (one row per sample; t['transposed'] = True, so a locator's
    'row r col c' is column r, row c of the printed table). No cell is changed."""
    cells = t.get("cells") or []
    if len(cells) < 4 or len(cells[0]) < 3 or not _SAMPLE_HEAD.match(cells[0][0] or ""):
        return False
    ids = [(j, ws(c)) for j, c in enumerate(cells[0]) if j > 0 and ws(c)]
    if len(ids) < 2 or not all(re.search(r"[^\W\d_]", c) and _has_digit(c) and len(c) >= 4 and "(" not in c for _, c in ids):
        return False
    lab = [ws(r[0]) for r in cells[1:] if ws(r[0])]
    if len(lab) < 3 or sum(1 for c in lab if _has_digit(c)) > 0.2 * len(lab):
        return False
    vals = [ws(r[j]) for r in cells[1:] for j, _ in ids if ws(r[j])]
    if not vals or sum(1 for v in vals if is_numeric_like(v) or re.match(r"^[<>~]?\s*[-−]?\d", v)) < 0.5 * len(vals):
        return False
    nr, nc = len(cells), len(cells[0])
    t["cells"] = [[cells[r][c] for r in range(nr)] for c in range(nc)]
    t["merged"] = [(c, r) for r, c in t.get("merged") or []]
    t["transposed"] = True
    t["notes"] = ws((t.get("notes") or "") + " [stored transposed: the printed table lists its samples in columns]")
    t.pop("col_x", None)
    return True


def template_regrid(page, t, prev):
    """(source-complete review, 2026-10-27, literature_015 Strauss 2010 Appendix 3 p117-118) A caption-less table at the top of a page that carries on the table of
    the page before, but whose columns were found otherwise: its body rows fill only some sub-columns (one value per sample under 'min mean
    median max s.d.'), so the empty gutters merged them ('Width Altitude' one column, 6 columns instead of 23). Its lines are read again in the
    columns of the table before (template_row). Kept only when no word is lost, there are as many rows, and nine in ten of its numbers fall in
    columns that hold numbers in the table before. -> True when t was re-read (t['regridded_from'] = prev table id)."""
    col_x = prev.get("col_x")
    if not col_x or prev.get("rotated_by") or t.get("rotated_by") or not t.get("bbox"):
        return False
    x0, top, x1, bottom = t["bbox"]
    allw = page.extract_words(x_tolerance=1.0, y_tolerance=3, keep_blank_chars=False, use_text_flow=False, extra_attrs=["upright"])
    words = [w for w in allw if w.get("upright", True) and w["top"] >= top - 0.5 and w["bottom"] <= bottom + 0.5 and w["x1"] >= x0 - 3 and w["x0"] <= x1 + 3]
    rows = [template_row(L["words"], col_x) for L in cluster_lines(words)]
    rows = [r for r in rows if any(ws(c) for c in r)]
    if len(rows) != len(t["cells"]):
        return False
    if sorted(" ".join(" ".join(r_) for r_ in rows).split()) != sorted(" ".join(" ".join(r_) for r_ in t["cells"]).split()):
        return False
    pcells = prev["cells"]
    num_cols = {j for j in range(len(col_x)) if sum(1 for r in pcells if j < len(r) and is_numeric_like(ws(r[j]))) >= 2}
    nums = [(j, c) for r in rows for j, c in enumerate(r) if is_numeric_like(ws(c))]
    if not nums or sum(1 for j, _ in nums if j in num_cols) < 0.9 * len(nums):
        return False
    t["cells"], t["merged"], t["col_x"] = [[ws(c) for c in r] for r in rows], [], col_x
    t["regridded_from"] = prev["table_id"]
    t["template_of"] = prev["table_id"]
    return True


def template_continuation(page, pno, prev):
    """(source-complete review, 2026-10-27, literature_009 Frappier 2017 p90, p92, p104; literature_053 BzPM 0653 Appendix 6 p145-148, p150) A page that carries on
    the table of the page before it with no caption and no rule: the finders see no table. The lines from the top of the page are read in the
    columns of that table (template_row) up to a gap of more than 3 line heights, a caption or the foot of the page; kept when it looks like a
    table body (three or more rows, numbers in a quarter of the cells, most rows fill two or more columns). Leading rows before the first data
    row are its repeated headings (header_rows_hint). The table continues prev (template_of)."""
    col_x = prev.get("col_x")
    if not col_x or prev.get("rotated_by"):
        return None
    allw = page.extract_words(x_tolerance=1.0, y_tolerance=3, keep_blank_chars=False, use_text_flow=False, extra_attrs=["upright"])
    words = [w for w in allw if w.get("upright", True)]
    if len(words) < 8:
        return None
    h = page.height
    lo, hi = col_x[0][0] - 25, col_x[-1][1] + 25
    lines = [L for L in cluster_lines(words) if 0.05 * h <= L["top"] and L["bottom"] <= 0.94 * h and L["x1"] >= lo and L["x0"] <= hi]
    blk, last = [], None
    for L in lines:
        if CAPTION_RE.match(L["text"]) and not _NOT_CAPTION.match(L["text"]):
            break
        row = template_row([w for w in L["words"] if lo <= (w["x0"] + w["x1"]) / 2 <= hi], col_x)
        if not blk and len(_filled(row)) < 2:
            continue                                         # a running head above the table
        if blk and L["top"] - last > 3.0 * L["med_h"]:
            break
        blk.append((L, row))
        last = L["bottom"]
    rows = [r for _, r in blk]
    if len(rows) < 3:
        return None
    st = table_stats(rows)
    if st["numeric_fraction"] < 0.25 or sum(1 for r in rows if len(_filled(r)) >= 2) < 0.6 * len(rows):
        return None
    first_data = next((i for i, r in enumerate(rows) if sum(1 for c in r if is_numeric_like(ws(c))) >= 2 and any(_has_digit(c) for c in r[:3])), None)
    if first_data is None:
        return None
    return {"kind": "pdf_template", "bbox": [round(col_x[0][0], 1), round(blk[0][0]["top"], 1), round(col_x[-1][1], 1), round(blk[-1][0]["bottom"], 1)],
            "cells": [[ws(c) for c in r] for r in rows], "merged": [], "caption": "", "label": None, "continued": False, "notes": "",
            "header_rows_hint": first_data or None, "col_x": col_x, "template_of": prev["table_id"],
            "page": pno, "index": 1, "table_id": f"p{pno}t1", "page_h": round(h, 1)}


def page_tables(page, pno, named=False):
    """All tables of one pdfplumber page + a diagnostics dict."""
    diag = {"page": pno, "words": 0, "scanned_like": False, "rotated": False}
    allwords = page.extract_words(x_tolerance=1.0, y_tolerance=3, keep_blank_chars=False, use_text_flow=False,
                                  extra_attrs=["upright"])
    words = [w for w in allwords if w.get("upright", True)]          # rotated labels would swallow the lines they cross
    bad = sum(1 for w in allwords if "(cid:" in w["text"] or any("" <= ch <= "" for ch in w["text"]))
    if len(allwords) >= 20 and bad >= 0.3 * len(allwords):
        diag["garbled"] = True                                              # an unusable text layer: the OCR-patched text takes over
        return [], diag
    diag["words"] = len(words)
    n_rot = len(allwords) - len(words)
    diag["rotated"] = n_rot >= 20 and n_rot > 0.4 * len(allwords)          # a landscape page: the text runs vertically
    if len(words) < 8:
        diag["scanned_like"] = bool(page.images) and len(allwords) < 15
        return [], diag
    lines = cluster_lines(words)
    caps = find_captions(lines)
    used = set()
    tables = []
    heavy = len(page.curves) > 6000 or len(page.rects) > 6000
    n_obj = len(page.lines) + len(page.rects) + len(page.curves)
    if not heavy and n_obj >= 2:
        if 6 <= n_obj <= 1500:                               # a drawn grid has some lines; a map or plot has thousands (slow, never a table)
            tables += ruled_tables(page, lines, caps, used, None)
        rules = horizontal_rules(page, page.height)
        for t in rule_bounded_tables(page, lines, caps, used, rules, (page.width, page.height)):
            if all(_overlap(e["bbox"], t["bbox"]) < 0.5 for e in tables):
                tables.append(t)
    for t in caption_anchored_tables(page, lines, caps, used, tables, (page.width, page.height)):
        tables.append(t)
    tables.sort(key=lambda t: t["bbox"][1])
    heading_lines_above(tables, lines, caps)
    tables = merge_split_tables(tables)                      # (source-complete review, 2026-10-27) blocks of one table cut by its internal rules
    for t in tables:
        transpose_sample_columns(t)                          # (source-complete review, 2026-10-27) samples printed in columns
    for i, t in enumerate(tables, 1):
        t["page"], t["index"], t["table_id"] = pno, i, f"p{pno}t{i}"
        t["named_page"] = named
        t["page_h"] = round(page.height, 1)
    return tables, diag


def _upright_score(pdf_bytes):
    """(words whose text runs left to right, words, words that read like text: more letters than a reversed word would give)."""
    import pdfplumber
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        ws = pdf.pages[0].extract_words(x_tolerance=1.0, y_tolerance=3, extra_attrs=["upright"])
    return sum(1 for w in ws if w.get("upright", True)), len(ws)


_DIR_TO_ANGLE = {(1, 0): 0, (0, -1): 270, (0, 1): 90, (-1, 0): 180}


def text_direction(sp):
    """Dominant writing direction of a pymupdf page, weighted by characters: (1, 0) left to right, (0, -1) bottom to top, (0, 1) top to
    bottom, (-1, 0) upside down. pdfplumber cannot tell upside-down text from upright text, pymupdf can."""
    from collections import Counter
    c = Counter()
    for blk in sp.get_text("dict").get("blocks", []):
        for ln in blk.get("lines", []):
            n = sum(len(sp_["text"]) for sp_ in ln["spans"])
            dx, dy = ln["dir"]
            c[(round(dx), round(dy))] += n
    return c.most_common(1)[0][0] if c else (1, 0)


def displayed_direction(sp):
    """Writing direction as DISPLAYED (content direction turned by the page's /Rotate, clockwise): upside-down text is (-1, 0)."""
    dx, dy = text_direction(sp)
    for _ in range((sp.rotation // 90) % 4):
        dx, dy = -dy, dx
    return (dx, dy)


def upright_copy(src, pno):
    """One-page PDF (bytes) in which the text of page pno of the pymupdf document `src` runs left to right. A page can be displayed rotated
    (/Rotate) or have its text drawn rotated; the angle comes from the writing direction of its lines (show_pdf_page ignores /Rotate).
    Returns (upright words, words, bytes, angle)."""
    import pymupdf
    sp = src[pno - 1]
    first = _DIR_TO_ANGLE.get(text_direction(sp), 0)
    order = [first] + [r for r in (0, 90, 270, 180) if r != first]
    best = None
    for r in order[:2]:                                      # the angle from the writing direction; one more try only if it fails
        w, h = sp.mediabox.width, sp.mediabox.height
        if r in (90, 270):
            w, h = h, w
        out = pymupdf.open()
        npg = out.new_page(width=w, height=h)
        npg.show_pdf_page(npg.rect, src, pno - 1, rotate=r)
        data = out.tobytes()
        up, n = _upright_score(data)
        if best is None or up > best[0]:
            best = (up, n, data, r)
        if n and up >= 0.9 * n:
            break
    return best


def pdf_tables(pdf_path, named_pages=(), max_pages=400, deadline=None, pages_only=None):
    """Tables of a PDF: named pages first (and the page after each), then the rest up to max_pages.
    Returns (tables, info). info: n_pages, pages_scanned, scanned_pages, rotated_pages, errors."""
    import pdfplumber
    info = {"route": "pdf", "n_pages": 0, "pages_scanned": [], "scanned_pages": [], "rotated_pages": [], "errors": []}
    tables = []
    src_mu = None                                           # pymupdf handle, opened only when a rotated page needs it
    with pdfplumber.open(pdf_path) as pdf:
        n = len(pdf.pages)
        info["n_pages"] = n
        named = [p for p in sorted(set(named_pages)) if 1 <= p <= n]
        near = sorted({p for p in named} | {p + 1 for p in named if p + 1 <= n})
        order = near + [p for p in range(1, n + 1) if p not in set(near)]
        if pages_only:
            order = [p for p in order if p in set(pages_only)]
        order = order[:max_pages]
        for pno in order:
            if deadline and time.time() > deadline:
                info["errors"].append(f"deadline reached after {len(info['pages_scanned'])} pages")
                break
            page = pdf.pages[pno - 1]
            try:
                ts, diag = page_tables(page, pno, named=pno in set(near))
            except Exception as e:                      # a page that cannot be read does not stop the document
                info["errors"].append(f"page {pno}: {type(e).__name__}: {str(e)[:120]}")
                ts, diag = [], {"page": pno, "scanned_like": False, "rotated": False}
            finally:
                try:
                    page.flush_cache()
                except Exception:
                    pass
            if ts and not diag.get("rotated"):                # upside-down text reads as left to right for pdfplumber: only pymupdf can tell
                try:
                    import pymupdf
                    src_mu = src_mu or pymupdf.open(str(pdf_path))
                    if displayed_direction(src_mu[pno - 1]) == (-1, 0):
                        diag["rotated"], ts = True, []
                except Exception:
                    pass
            if diag.get("rotated") and not ts:                # a landscape table: read the page again with its text turned upright
                try:
                    import pymupdf
                    src_mu = src_mu or pymupdf.open(str(pdf_path))
                    up, nw, data, ang = upright_copy(src_mu, pno)
                    if up >= 15 and up >= 0.6 * nw:
                        with pdfplumber.open(io.BytesIO(data)) as pdf2:
                            ts, diag2 = page_tables(pdf2.pages[0], pno, named=pno in set(near))
                        for t in ts:
                            t["rotated_by"] = ang
                        info.setdefault("rotated_pages_read", []).append(pno)
                        diag["words"] = diag2.get("words", 0)
                except Exception as e:
                    info["errors"].append(f"page {pno} rotated: {type(e).__name__}: {str(e)[:100]}")
            info["pages_scanned"].append(pno)
            if diag.get("scanned_like"):
                info["scanned_pages"].append(pno)
            if diag.get("rotated"):
                info["rotated_pages"].append(pno)
            if diag.get("garbled"):
                info.setdefault("garbled_pages", []).append(pno)
            tables += ts
        # (source-complete review, 2026-10-27) pages that carry on the table of the page before without a caption or a rule: read in that table's columns
        have = {t["page"] for t in tables}
        for pno in sorted(have):                             # a caption-less table at the top with other columns than the table before
            prev = [t for t in tables if t["page"] == pno - 1]
            first = [t for t in tables if t["page"] == pno]
            if not prev or not first:
                continue
            prev, u = max(prev, key=lambda t: t["bbox"][3]), min(first, key=lambda t: t["bbox"][1])
            if (u.get("label") and not u.get("continued")) or u.get("kind") not in ("pdf_rules", "pdf_caption") or not prev.get("col_x") \
                    or len(prev["col_x"]) == len(u["cells"][0]) or not prev.get("page_h") or prev["bbox"][3] < 0.6 * prev["page_h"] \
                    or u["bbox"][1] > 0.32 * (u.get("page_h") or 1e9):
                continue
            try:
                if template_regrid(pdf.pages[pno - 1], u, prev):
                    info.setdefault("pages_regridded_in_the_columns_before", []).append(pno)
            except Exception as e:
                info["errors"].append(f"page {pno} regrid: {type(e).__name__}: {str(e)[:100]}")
        for pno in sorted(set(info["pages_scanned"])):
            if pno in have or pno - 1 not in have or pno in set(info["scanned_pages"]):
                continue
            prev = max((t for t in tables if t["page"] == pno - 1), key=lambda t: t["bbox"][3])
            if not prev.get("page_h") or prev["bbox"][3] < 0.6 * prev["page_h"]:
                continue
            try:
                t = template_continuation(pdf.pages[pno - 1], pno, prev)
            except Exception as e:
                info["errors"].append(f"page {pno} continuation: {type(e).__name__}: {str(e)[:100]}")
                t = None
            finally:
                try:
                    pdf.pages[pno - 1].flush_cache()
                except Exception:
                    pass
            if t is not None:
                t["named_page"] = pno in set(near)
                tables.append(t)
                have.add(pno)
                info.setdefault("continuation_pages_read", []).append(pno)
    tables.sort(key=lambda t: (t["page"], t["index"]))
    link_continuations(tables)
    info["ocr_pages"] = sorted(set(info["scanned_pages"]) | set(info.get("garbled_pages", [])))
    return tables, info


def link_continuations(tables):
    """A table that continues the previous page's table carries continues=<table_id of the first part>. Evidence: its caption says
    'continued'; or it has no caption of its own, the same number of columns, and it starts at the top of the next page after a table that
    ends at the bottom of its page (or its first row is numeric and it has no caption at all)."""
    prev = None
    for t in tables:
        t["continues"] = None
        if prev is not None and t["page"] == prev["page"] + 1 and len(t["cells"][0]) == len(prev["cells"][0]):
            first = [c for c in t["cells"][0] if c.strip()]
            numeric_first = bool(first) and sum(1 for c in first if is_numeric_like(c)) >= 0.6 * len(first)
            own_caption = bool(t.get("label")) and not t.get("continued")
            bb, pb = t.get("bbox"), prev.get("bbox")
            at_top = bool(bb and t.get("page_h") and bb[1] <= 0.32 * t["page_h"])
            at_bottom = bool(pb and prev.get("page_h") and pb[3] >= 0.66 * prev["page_h"])
            if t.get("continued") or t.get("template_of") == prev["table_id"] or \
                    (not own_caption and ((at_top and at_bottom) or (not t["caption"] and numeric_first))):
                t["continues"] = prev.get("continues") or prev["table_id"]
        prev = t


# ----------------------------------------------------------------------------------------------------------------
# XML-derived text (#TABLE blocks) and plain-text tables
# ----------------------------------------------------------------------------------------------------------------
_TBL_HEAD = re.compile(r'^#TABLE\s+label="(?P<label>[^"]*)"\s+id=(?P<id>\S+)(?P<rest>.*)$')


def xml_text_tables(text):
    """Tables of a text written by hpc/extract_xml.py. The caption is the line before '#TABLE', notes follow '#ENDTABLE'."""
    lines = text.split("\n")
    out, image_only = [], []
    i = 0
    idx = 0
    while i < len(lines):
        m = _TBL_HEAD.match(lines[i])
        if not m:
            i += 1
            continue
        idx += 1
        rest = m.group("rest")
        caption = lines[i - 1].strip() if i > 0 and not lines[i - 1].startswith("#") else ""
        hr = re.search(r"header_rows=(\d+)", rest)
        if "cells=none" in rest:
            image_only.append({"label": m.group("label"), "caption": caption, "index": idx})
            while i < len(lines) and not lines[i].startswith("#ENDTABLE"):
                i += 1
            i += 1
            continue
        rows = []
        i += 1
        while i < len(lines) and not lines[i].startswith("#ENDTABLE"):
            rows.append(lines[i].split("\t"))
            i += 1
        i += 1
        notes = []
        while i < len(lines) and lines[i].startswith("Table note:"):
            notes.append(lines[i][len("Table note:"):].strip())
            i += 1
        cells, kr, kc = clean_matrix(rows)
        if len(cells) < 2 or len(cells[0]) < 1:
            continue
        out.append({"table_id": f"x{idx}", "kind": "xml", "page": None, "index": idx, "bbox": None, "cells": cells, "merged": [],
                    "caption": caption, "label": m.group("label"), "continued": False, "continues": None,
                    "notes": " ".join(notes), "header_rows_hint": int(hr.group(1)) if hr else None, "named_page": True})
    return out, image_only


_SPLIT = re.compile(r"\t+| {2,}")
_DASH_TOKENS = {"-", "–", "—", "−", "‒"}


def _num_token(tok):
    return tok in _DASH_TOKENS or is_numeric_like(tok)


def _aligned_block(lines, i):
    """Strategy 1: lines whose fields are separated by tabs or runs of spaces. -> (rows, end index) or (None, i + 1)."""
    f0 = [x for x in _SPLIT.split(lines[i].strip()) if x != ""]
    if len(f0) < 3:
        return None, i + 1
    j, block = i, []
    while j < len(lines):
        f = [x for x in _SPLIT.split(lines[j].strip()) if x != ""]
        if len(f) >= 2 or (not lines[j].strip() and block and j + 1 < len(lines)
                           and len([x for x in _SPLIT.split(lines[j + 1].strip()) if x]) >= 3):
            block.append(f)
            j += 1
        else:
            break
    rows = [r for r in block if r]
    if len(rows) < 4:
        return None, max(j, i + 1)
    mode, _ = Counter(len(r) for r in rows).most_common(1)[0]
    good = [r for r in rows if abs(len(r) - mode) <= 1]
    if mode < 3 or len(good) < 0.7 * len(rows):
        return None, max(j, i + 1)
    width = max(len(r) for r in good)
    return [r + [""] * (width - len(r)) for r in good], j


def _token_row(line):
    """Strategy 2: an optional text label followed by >= 3 numbers (or dashes) separated by single spaces: '1-2 4.9 5.64 13.74'."""
    toks = line.split()
    if len(toks) < 4:
        return None
    k = 0
    while k < len(toks) and not _num_token(toks[k]):
        k += 1
    if k > 5:
        return None
    nums = toks[k:]
    if len(nums) < 3 or any(not _num_token(t) for t in nums):
        return None
    return " ".join(toks[:k]), nums


def _token_block(lines, i):
    """-> (rows, end index, rows dropped) or (None, i + 1, 0). Rows with another number of columns than the common one are dropped,
    never padded: a missing number would shift the columns."""
    if _token_row(lines[i]) is None:
        return None, i + 1, 0
    j, rows = i, []
    while j < len(lines):
        r = _token_row(lines[j])
        if r is None:
            break
        rows.append(r)
        j += 1
    if len(rows) < 4:
        return None, max(j, i + 1), 0
    mode, cnt = Counter((bool(r[0]), len(r[1])) for r in rows).most_common(1)[0]
    if cnt < 0.7 * len(rows) or mode[1] < 3:
        return None, max(j, i + 1), 0
    keep = [r for r in rows if (bool(r[0]), len(r[1])) == mode]
    cells = [([r[0]] if mode[0] else []) + r[1] for r in keep]
    return cells, j, len(rows) - len(keep)


def plain_text_tables(text, named_pages=(), only_pages=None, ocr=False):
    """Tables in plain text (OCR output, typed reports): aligned columns (tabs or 2+ spaces), else rows of a label and single-space-separated
    numbers. `only_pages`: restrict to these pages (the pages of a PDF that have no text layer, whose text came from OCR). `ocr`: flag the tables
    so that every number read from them is marked for a check against the page. The text lines above a table (headings, which a text
    table cannot place over its columns) are kept as `preamble` for the mapping model."""
    pages = text.split("\f")
    out = []
    for pno, ptxt in enumerate(pages, 1):
        if only_pages is not None and pno not in set(only_pages):
            continue
        lines = ptxt.split("\n")
        i, k = 0, 0
        while i < len(lines):
            rows, j = _aligned_block(lines, i)
            dropped = 0
            kind_note = "aligned columns"
            if rows is None:
                rows, j, dropped = _token_block(lines, i)
                kind_note = "numbers separated by single spaces"
                j = max(j, i + 1)
            if rows is not None:
                cells, _, _ = clean_matrix(rows)
                st = table_stats(cells)
                if st["numeric_fraction"] >= 0.2 and acceptable(cells, min_rows=4, min_cols=3, min_nonempty=10):
                    cap, label = "", None
                    for back in range(i - 1, max(i - 14, -1), -1):
                        m = CAPTION_RE.match(lines[back])
                        if m and not _NOT_CAPTION.match(lines[back]):
                            cap, label = lines[back].strip(), caption_label(m)
                            break
                    pre = [x.strip() for x in lines[max(i - 8, 0):i] if x.strip()]
                    k += 1
                    out.append({"table_id": f"t{pno}t{k}", "kind": "text", "page": pno, "index": k, "bbox": None, "cells": cells, "merged": [],
                                "caption": cap, "label": label, "continued": False, "continues": None, "notes": "", "header_rows_hint": None,
                                "named_page": pno in set(named_pages), "preamble": pre, "ocr_text": bool(ocr), "split_by": kind_note,
                                "rows_dropped": dropped})
            i = max(j, i + 1)
    return out


# ----------------------------------------------------------------------------------------------------------------
# one document
# ----------------------------------------------------------------------------------------------------------------
def doc_tables(doc, max_pages=400, deadline=None):
    """Tables of a Doc (extract_tables_common.Doc). Returns the JSON-able dict written to <work>/tables/<doc>.json.
    XML tables first; else the PDF (pdfplumber); the text of pages that have no text layer in the PDF (OCR-patched by hpc/ocr_ru.py) is read as
    plain-text tables flagged ocr_text; a document with no PDF is read from its text (flagged when its corpus is an OCR corpus)."""
    from extract_tables_common import OCR_CORPORA
    t0 = time.time()
    text = ""
    tp = doc.paths.get("text")
    if tp:
        text = tp.read_text(encoding="utf-8", errors="replace")
    named = parse_pages(doc.screen.get("where", ""), None) if doc.screen else []
    res = {"version": VERSION, "doc": doc.meta(), "named_pages": named, "route": None, "tables": [], "image_only_tables": [],
           "info": {}, "notes": [], "seconds": 0, "text_path": str(tp) if tp else None, "part": doc.part,
           "paths": {k: str(v) for k, v in doc.paths.items() if v}, "md5": None}
    for k in ("pdf", "xml", "text"):                       # md5 of the copy the tables come from (source.local_copy_md5)
        if doc.paths.get(k) and doc.paths[k].stat().st_size < 120 * 1024 * 1024:
            res["md5"] = file_md5(doc.paths[k])
            break
    tables = []
    if text and "#TABLE" in text:
        tables, image_only = xml_text_tables(text)
        res["route"], res["image_only_tables"] = "xml", image_only
    pdf = doc.paths.get("pdf")
    pdf_ok = False
    if not tables and pdf:
        try:
            tables, info = pdf_tables(pdf, named, max_pages=max_pages, deadline=deadline)
            res["route"], res["info"] = "pdf", info
            res["info"]["pdf_bytes"] = pdf.stat().st_size
            pdf_ok = True
            ocr_pages = info.get("ocr_pages", [])
            if ocr_pages and text:                          # pages without a usable text layer: their text in the .txt is OCR output
                extra = plain_text_tables(text, named, only_pages=ocr_pages, ocr=True)
                if extra:
                    tables += extra
                    res["route"] = "pdf+ocr_text"
        except Exception as e:
            res["notes"].append(f"pdf unreadable: {type(e).__name__}: {str(e)[:160]}")
            tables = []
    if not tables and text and not pdf_ok:
        tables = plain_text_tables(text, named, ocr=doc.corpus in OCR_CORPORA)
        if tables:
            res["route"] = "text"
    elif not tables and text and pdf_ok and not res["info"].get("ocr_pages"):
        tables = plain_text_tables(text, named, ocr=doc.corpus in OCR_CORPORA)      # the PDF gave none: a last look at the text
        if tables:
            res["route"] = "pdf>text"
    if res["route"] is None:
        res["route"] = "none"
        res["notes"].append("no PDF, no XML tables, no text")
    for t in tables:
        t.setdefault("ocr_text", False)
        t["stats"] = table_stats(t["cells"])
    tables.sort(key=lambda t: (t["page"] or 0, t["index"]))
    res["tables"] = tables
    res["seconds"] = round(time.time() - t0, 1)
    return res


if __name__ == "__main__":                       # debug: python extract_tables_find.py file.pdf [pages comma separated]
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    pdf = sys.argv[1]
    pages = [int(x) for x in sys.argv[2].split(",")] if len(sys.argv) > 2 and sys.argv[2] else None
    ts, info = pdf_tables(pdf, pages or [], max_pages=400, pages_only=pages)
    print(json.dumps({k: v for k, v in info.items() if k != "pages_scanned"}, ensure_ascii=False))
    for t in ts:
        st = table_stats(t["cells"])
        print(f"--- {t['table_id']} {t['kind']} page {t['page']} bbox {t['bbox']} {st['n_rows']}x{st['n_cols']} num={st['numeric_fraction']} "
              f"hdr_hint={t['header_rows_hint']} cap={t['label']!r}: {t['caption'][:70]!r}")
        if t["notes"]:
            print("    notes:", t["notes"][:120])
        for r in t["cells"][: int(sys.argv[3]) if len(sys.argv) > 3 else 8]:
            print("   ", [c[:14] for c in r])
