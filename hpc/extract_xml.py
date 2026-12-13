"""Turn XML full texts into plain text for the screening and extraction steps.

Input   $DATA/fulltext/<doc_id>.xml   Elsevier article API responses (full-text-retrieval-response) and JATS or
                                      other article XML (publisher TDM links)
Output  $DATA/text/lit/<doc_id>.txt   same place and name as extract_text.py writes PDF text
        $PSDB/hpc/out/summary_extract_xml.json

What is kept: title, journal, year, DOI, keywords, abstract, section headings, paragraphs, figure captions and EVERY
table. A table is its caption line ("Table 2. Stable isotope ...") followed by a TSV block and its footnotes:

    Table 2. Stable isotope composition of ground ice
    #TABLE label="Table 2" id=tbl2 rows=12 cols=5 header_rows=1
    Sample<TAB>Depth (m)<TAB>d18O (permil)<TAB>dD (permil)<TAB>d-excess
    IW-1<TAB>1.2<TAB>-31.2<TAB>-241<TAB>8.6
    #ENDTABLE
    Table note: a, ice wedge ice; b, ...

Merged cells (CALS namest/nameend/morerows, HTML colspan/rowspan) are expanded and their text repeated in every cell
they span, so every row has the same number of columns and is readable on its own. A table that is only an image has
no cells: its block reads "#TABLE ... cells=none (image only)" and the caption is still there. Tabs and line breaks
inside a cell become spaces. Dropped: references, author affiliations, acknowledgements, copyright and publisher
boilerplate, display equations.

XML has no pages: the text is one chunk without form feeds (screen_fulltext.py cites [p1] for all of it; the table
labels are the locators). Resumable: an existing .txt is skipped (--overwrite redoes it). Run: python hpc/extract_xml.py
"""
import argparse
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

HEADS = {"title", "article-title", "section-title", "subtitle"}
PARAS = {"p", "para", "simple-para"}
FIGS = {"fig", "figure"}
FLOATS = {"table-wrap", "table", "fig", "figure", "display", "table-wrap-group", "fig-group", "boxed-text", "textbox"}
SKIP = {"ref-list", "bibliography", "bib-reference", "biography", "ack", "acknowledgment", "acknowledgement",
        "author-group", "contrib-group", "aff", "affiliation", "author-notes", "funding-group", "permissions",
        "copyright-statement", "rawtext", "meta", "item-info", "ref-info", "attachment", "attachments", "fn-group",
        "disp-formula", "formula", "article-id", "history", "journal-meta", "correspondence", "glossary", "tail",
        "doc-properties", "self-uri", "custom-meta-group", "counts", "pub-date", "elocation-id", "volume", "issue"}
FOOT = {"table-wrap-foot", "table-footnote", "legend", "table-wrap-footer"}


def ln(el):
    t = el.tag
    return t.rsplit("}", 1)[-1] if isinstance(t, str) else ""


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def flat(el, skip=None):
    """Text of an element, inline children flattened; subtrees for which skip(child) is true are left out."""
    parts = [el.text or ""]
    for c in el:
        if not (skip and skip(c)):
            parts.append(flat(c, skip))
        parts.append(c.tail or "")
    return "".join(parts)


def text_of(el):
    return norm(flat(el)) if el is not None else ""


BLOCKS = {"title", "p", "para", "simple-para", "label", "note-para", "fn", "caption", "table-wrap-foot", "table-footnote",
          "legend"}


def block_text(el):
    """Like text_of, but child blocks (caption title and paragraphs, footnote label and note) are kept apart by a space."""
    if el is None:
        return ""
    if not any(ln(c) in BLOCKS for c in el):
        return text_of(el)
    parts = [el.text or ""]
    for c in el:
        parts += [block_text(c) if ln(c) in BLOCKS else text_of(c), c.tail or ""]
    return norm(" ".join(parts))


def child(el, *names):
    return next((c for c in el if ln(c) in names), None)


def parse(path):
    data = Path(path).read_bytes().lstrip(b"\xef\xbb\xbf \t\r\n")
    if b"<!ENTITY" in data[:50000]:
        raise ValueError("entity declaration refused")
    return ET.fromstring(data)


# ------------------------------------------------------------------------------------------------ tables
def attr_int(cell, name, default=1):
    v = (cell.get(name) or "").strip()
    return max(int(v), 1) if v.isdigit() else default


def cals_grid(tg):
    """CALS tgroup -> (rows of cell dicts, number of header rows)."""
    names = {}
    for i, cs in enumerate(c for c in tg if ln(c) == "colspec"):
        num = (cs.get("colnum") or "").strip()
        names[cs.get("colname") or f"c{i + 1}"] = int(num) - 1 if num.isdigit() else i
    rows, header_rows = [], 0
    for part in tg:
        if ln(part) not in ("thead", "tbody", "tfoot"):
            continue
        for row in (r for r in part if ln(r) == "row"):
            cells = []
            for e in (e for e in row if ln(e) == "entry"):
                st = names.get(e.get("namest") or e.get("colname"))
                en = names.get(e.get("nameend") or e.get("namest") or e.get("colname"))
                span = (en - st + 1) if st is not None and en is not None and en >= st else 1
                more = (e.get("morerows") or "").strip()
                cells.append({"text": text_of(e), "c0": st, "cs": span, "rs": 1 + (int(more) if more.isdigit() else 0)})
            rows.append(cells)
            if ln(part) == "thead":
                header_rows += 1
    return rows, header_rows


def html_grid(tb):
    """HTML/JATS table -> (rows, header rows)."""
    rows = [[{"text": text_of(c), "c0": None, "cs": attr_int(c, "colspan"), "rs": attr_int(c, "rowspan")}
             for c in tr if ln(c) in ("td", "th")] for tr in tb.iter() if ln(tr) == "tr"]
    header_rows = sum(1 for sec in tb.iter() if ln(sec) == "thead" for r in sec.iter() if ln(r) == "tr")
    return rows, header_rows


def expand(rows):
    """Cells with spans -> rectangular list of lists; spanned cells repeat the text."""
    grid, ncols = {}, 0
    for r, cells in enumerate(rows):
        c = 0
        for cell in cells:
            if cell["c0"] is not None:
                c = cell["c0"]
            while (r, c) in grid:
                c += 1
            for dr in range(cell["rs"]):
                for dc in range(cell["cs"]):
                    grid.setdefault((r + dr, c + dc), cell["text"])
            c += cell["cs"]
            ncols = max(ncols, c)
    nrows = max((k[0] for k in grid), default=-1) + 1
    return [[grid.get((r, c), "") for c in range(ncols)] for r in range(nrows)]


def table_block(el, st):
    """Container (JATS table-wrap, Elsevier ce:table) or bare table -> list of output lines."""
    label = text_of(child(el, "label"))
    caption = block_text(child(el, "caption"))
    tid = el.get("id") or ""
    rows, header_rows = [], 0
    tgs = [g for g in el.iter() if ln(g) == "tgroup"]
    if tgs:
        for g in tgs:
            r, h = cals_grid(g)
            rows += r
            header_rows += h
    else:
        for t in ([el] if ln(el) == "table" else [t for t in el.iter() if ln(t) == "table"]):
            r, h = html_grid(t)
            rows += r
            header_rows += h
    grid = expand([r for r in rows if r])
    st["tables"] += 1
    lab = label.rstrip(". ").strip()
    head = f"{lab}. {caption}" if lab and caption else (lab or caption or f"Table (unlabelled, id {tid or '-'})")
    out = ["", head]
    if grid and any(any(c for c in r) for r in grid):
        st["tables_with_cells"] += 1
        out.append(f'#TABLE label="{lab}" id={tid or "-"} rows={len(grid)} cols={len(grid[0])} header_rows={header_rows}')
        out += ["\t".join(c.replace("\t", " ").replace("\n", " ") for c in r) for r in grid]
    else:
        out.append(f'#TABLE label="{lab}" id={tid or "-"} cells=none (image only)')
    out.append("#ENDTABLE")
    notes = [block_text(f) for f in el.iter() if ln(f) in FOOT and block_text(f)]
    out += [f"Table note: {n}" for n in notes[:20]]
    return out


def figure_line(el):
    label, caption = text_of(child(el, "label")), block_text(child(el, "caption"))
    lab = label.rstrip(". ").strip()
    line = f"{lab}. {caption}" if lab and caption else (lab or caption)
    return ["", line] if line else []


# --------------------------------------------------------------------------------------------- the walker
def walk(el, out, st, label=None):
    """Emit the readable parts of el in document order. label: the section number found just before a heading."""
    name = ln(el)
    if name in SKIP:
        return
    if name in ("table-wrap", "table"):
        out.extend(table_block(el, st))
        return
    if name in FIGS:
        out.extend(figure_line(el))
        return
    if name in ("kwd-group", "keywords"):
        kws = [text_of(k) for k in el if ln(k) in ("kwd", "keyword")]
        if any(kws):
            out.append("KEYWORDS: " + "; ".join(k for k in kws if k))
        return
    if name == "abstract":
        st["abstract"] = True
        out += ["", "ABSTRACT"]
        for c in el:
            walk(c, out, st)
        return
    if name in HEADS:
        t = text_of(el)
        if not t or t.lower() in ("abstract", "highlights") or (t == st.get("title") and not st.get("title_skipped")):
            st["title_skipped"] = st.get("title_skipped") or t == st.get("title")
            return
        out += ["", f"{label} {t}" if label else t]
        return
    if name in PARAS:
        floats = []

        def is_float(c):
            if ln(c) in FLOATS:
                floats.append(c)
                return True
            return ln(c) in SKIP

        t = norm(flat(el, is_float))
        if t:
            out.append(t)
        for f in floats:
            walk(f, out, st)
        return
    if name == "supplementary-material":
        t = text_of(el)
        if t:
            out += ["", f"Supplementary material: {t}"]
        return
    lab = None
    for c in el:
        if ln(c) == "label":
            lab = text_of(c)
            continue
        walk(c, out, st, lab if ln(c) in HEADS else None)


def meta_lines(root):
    first = lambda *ns: next((text_of(e) for e in root.iter() if ln(e) in ns and text_of(e)), "")
    if ln(root) == "full-text-retrieval-response":
        cd = child(root, "coredata")
        g = lambda n: next((text_of(e) for e in (cd if cd is not None else []) if ln(e) == n and text_of(e)), "")
        title, journal, date, doi = g("title"), g("publicationName"), g("coverDate"), g("doi")
    else:
        title, journal = first("article-title", "title"), first("journal-title")
        date = first("year")
        doi = next((text_of(e) for e in root.iter() if ln(e) == "article-id" and e.get("pub-id-type") == "doi"), "")
    return [f"TITLE: {title}", f"JOURNAL: {journal} | DATE: {date} | DOI: {doi}"], title


def extract(root):
    lines, title = meta_lines(root)
    st = {"tables": 0, "tables_with_cells": 0, "abstract": False, "title": title}
    body = []
    if ln(root) == "full-text-retrieval-response":
        ot = next((e for e in root.iter() if ln(e) == "originalText"), None)
        if ot is not None:
            roots = [e for e in ot.iter() if ln(e) in ("head", "body")]
            # Elsevier keeps most tables in ce:floats, a sibling of head and body: walk it after the body
            roots = roots + [e for e in ot.iter() if ln(e) == "floats"] if roots else [ot]
            for r in roots:
                walk(r, body, st)
        if not any(len(b) > 80 for b in body):                  # no structured body: fall back to the raw text
            raw = next((e for e in root.iter() if ln(e) == "rawtext"), None)
            if raw is not None:
                body = ["", norm(flat(raw))]
        cd = child(root, "coredata")
        if cd is not None:
            if not st["abstract"]:
                d = next((text_of(e) for e in cd if ln(e) == "description"), "")
                if d:
                    body = ["", "ABSTRACT", d] + body
            subj = [text_of(e) for e in cd if ln(e) == "subject" and text_of(e)]
            if subj and not any(b.startswith("KEYWORDS:") for b in body):
                lines.append("KEYWORDS: " + "; ".join(subj))
    else:
        walk(root, body, st)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines + body)).strip() + "\n"
    return text, st


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", help="default $DATA/fulltext")
    ap.add_argument("--dst", help="default $DATA/text/lit")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    psdb, data = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
    src, dst = Path(a.src) if a.src else data / "fulltext", Path(a.dst) if a.dst else data / "text" / "lit"
    dst.mkdir(parents=True, exist_ok=True)
    stats, failures = Counter(), []
    files = sorted(src.glob("*.xml")) if src.exists() else []
    if a.limit:
        files = files[:a.limit]
    for f in files:
        out = dst / f"{f.stem}.txt"
        if out.exists() and not a.overwrite:
            stats["skipped_existing"] += 1
            continue
        try:
            text, st = extract(parse(f))
        except Exception as e:                                   # noqa: BLE001
            stats["unreadable"] += 1
            failures.append([f.stem, type(e).__name__, str(e)[:120]])
            continue
        if len(text) < 500:
            stats["too_short"] += 1
            failures.append([f.stem, "too_short", len(text)])
            continue
        tmp = out.with_suffix(".txt.part")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, out)
        stats["done"] += 1
        stats["tables"] += st["tables"]
        stats["tables_with_cells"] += st["tables_with_cells"]
        stats["documents_without_tables"] += st["tables"] == 0
    summary = dict(stats)
    summary.update({"failures": failures[:30], "source_dir": str(src), "text_dir": str(dst),
                    "finished": time.strftime("%Y-%m-%dT%H:%M:%S")})
    (psdb / "hpc" / "out").mkdir(parents=True, exist_ok=True)
    (psdb / "hpc" / "out" / "summary_extract_xml.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "failures"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
