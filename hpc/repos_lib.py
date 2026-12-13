"""Shared readers for hpc/repos_adapter.py, hpc/repos_probe.py and hpc/repos_colmap_llm.py (standard library, openpyxl, xlrd).

Nothing here touches the database. What it offers:
  eml_parse(path)            EML 2.x metadata -> dict (title, creators, licence, bounding box, entities with attribute lists:
                             names, labels, definitions, units, missing-value codes, header/footer line counts, delimiter)
  licence_of_rights(text)    intellectualRights text -> (vocabulary licence code or None, note)
  decode_bytes(b)            text and the encoding used (utf-8-sig, utf-16, cp1252 ... never fails)
  read_delimited(path)       rows of strings of a csv/tsv/txt/dat file (delimiter sniffed, encoding detected, quotes honoured)
  read_workbook(path)        {sheet: rows of strings} of .xlsx (openpyxl) or .xls (xlrd, if installed under $DATA/pylibs or the env)
  header_candidates(rows, names)  which row is the header: by overlap with names (EML attributes) or by shape
  jdump / norm helpers used by several scripts
Cells are returned as the text the file holds: numbers keep their written digits (spreadsheet floats use repr, which is the
shortest string that round-trips), dates of spreadsheet cells are rendered ISO and marked with a trailing '|date' tag only in
the structure returned by read_workbook(..., with_types=True).
"""
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
for _p in (DATA / "pylibs",):                       # pip install --target $DATA/pylibs xlrd (hpc/jobs/repos_adapter.sbatch does it once)
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.append(str(_p))

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))
nfc = lambda s: unicodedata.normalize("NFC", s or "")


def jdump(d):
    return json.dumps(d, ensure_ascii=False, default=str)


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def norm_key(s):
    """Lower case, letters and digits only (any script): used to compare headers, ids and titles."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(s or "")).lower())


# =====================================================================================================================
# EML
# =====================================================================================================================
def _text(el):
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


def _first(el, *names):
    """First descendant whose local tag is one of names (document order)."""
    for e in el.iter():
        if local(e.tag) in names:
            return e
    return None


def _children(el, name):
    return [c for c in el if local(c.tag) == name]


def licence_of_rights(text):
    """(licence code of nomenclature/vocab/slot_licence.csv or None, note). The text is kept in the note either way."""
    t = (text or "").lower()
    code = None
    if re.search(r"publicdomain/zero|\bcc0\b|universal 1\.0 public domain|cc-zero|cc zero", t):
        code = "CC0-1.0"
    elif re.search(r"licenses/by/4\.0|attribution 4\.0|cc[- ]by[- ]4\.0", t) and "noncommercial" not in t.replace("-", "").replace(" ", ""):
        code = "CC-BY-4.0"
    elif re.search(r"licenses/by/3\.0|attribution 3\.0|cc[- ]by[- ]3\.0", t):
        code = "CC-BY-3.0"
    return code, (text or "").strip()[:600] or None


def eml_parse(path):
    """Parse an EML 2.x file. Returns a dict; absent things are None / []. Raises only if the XML cannot be parsed."""
    root = ET.parse(path).getroot()
    ds = _first(root, "dataset") or root
    out = {"package_id": root.get("packageId"), "title": _text(_first(ds, "title")), "pub_date": _text(_first(ds, "pubDate")),
           "alternate_ids": [_text(e) for e in ds if local(e.tag) == "alternateIdentifier"],
           "short_name": _text(_first(ds, "shortName")), "language": _text(_first(ds, "language")),
           "abstract": _text(_first(ds, "abstract")), "keywords": [_text(k) for k in ds.iter() if local(k.tag) == "keyword"],
           "creators": [], "contacts": [], "rights_text": "", "licence_code": None, "licence_note": None,
           "bbox": None, "bboxes": [], "geo_descriptions": [], "temporal": None, "methods": "", "project": "", "entities": []}
    for c in ds:
        if local(c.tag) in ("creator", "metadataProvider", "associatedParty", "contact"):
            sn, gn, org = (_text(_first(c, n)) for n in ("surName", "givenName", "organizationName"))
            orcid = next((_text(u) for u in c.iter() if local(u.tag) == "userId" and "orcid" in (u.get("directory") or "").lower()), "")
            who = {"surname": sn, "given": gn, "organization": org, "orcid": orcid}
            if local(c.tag) == "creator":
                out["creators"].append(who)
    out["rights_text"] = _text(_first(ds, "intellectualRights"))
    out["licence_code"], out["licence_note"] = licence_of_rights(out["rights_text"])
    cov = _first(ds, "coverage")
    if cov is not None:
        for g in cov.iter():
            if local(g.tag) == "geographicCoverage":
                d = _text(_first(g, "geographicDescription"))
                if d:
                    out["geo_descriptions"].append(d)
                bb = _first(g, "boundingCoordinates")
                box = None
                if bb is not None:
                    try:
                        box = {k: float(_text(_first(bb, f"{k}BoundingCoordinate"))) for k in ("west", "east", "north", "south")}
                        out["bboxes"].append(box)
                    except ValueError:
                        pass
                # (R5, batch 6/17) each coverage with its own description: 'Core B, Eight Mile Lake watershed' / 'Dry Creek exposure, Healy' give one
                # point per core / site, which locates features that the tables give no coordinates (hpc/repos_adc.eml_site_point)
                out.setdefault("geo_points", []).append({"description": d or "", "bbox": box})
        # a package may state several geographic coverages (one per region or lake group): the bounding box of the package is their UNION; with a box that
        # crosses the antimeridian among several, no single box is stated at all
        bxs = out["bboxes"]
        if len(bxs) == 1:
            out["bbox"] = bxs[0]
        elif len(bxs) > 1 and all(b["west"] <= b["east"] for b in bxs):
            out["bbox"] = {"west": min(b["west"] for b in bxs), "east": max(b["east"] for b in bxs), "north": max(b["north"] for b in bxs), "south": min(b["south"] for b in bxs)}
        tc = _first(cov, "temporalCoverage")
        if tc is not None:
            cds = [_text(e) for e in tc.iter() if local(e.tag) == "calendarDate"]
            out["temporal"] = {"begin": cds[0] if cds else None, "end": cds[1] if len(cds) > 1 else None}
    meth = _first(ds, "methods")
    if meth is not None:
        out["methods"] = _text(meth)[:6000]
    prj = _first(ds, "project")
    if prj is not None:
        out["project"] = _text(_first(prj, "title"))
    for ent in ds:
        k = local(ent.tag)
        if k not in ("dataTable", "otherEntity"):
            continue
        phys = _first(ent, "physical")
        tf = _first(ent, "textFormat")
        e = {"kind": k, "entity_name": _text(_first(ent, "entityName")), "description": _text(_first(ent, "entityDescription")),
             "object_name": _text(_first(phys, "objectName")) if phys is not None else "",
             "size": _text(_first(phys, "size")) if phys is not None else "", "entity_type": _text(_first(ent, "entityType")),
             "md5": _text(_first(phys, "authentication")) if phys is not None else "",
             "n_header": None, "n_footer": None, "delimiter": None, "quote": None, "orientation": None,
             "n_records": _text(_first(ent, "numberOfRecords")) or None, "attributes": []}
        if tf is not None:
            for key, tag in (("n_header", "numHeaderLines"), ("n_footer", "numFooterLines")):
                v = _text(_first(tf, tag))
                e[key] = int(v) if v.isdigit() else None
            e["delimiter"] = _first(tf, "fieldDelimiter").text if _first(tf, "fieldDelimiter") is not None else None
            e["quote"] = _text(_first(tf, "quoteCharacter")) or None
            e["orientation"] = _text(_first(tf, "attributeOrientation")) or None
        for att in ent.iter():
            if local(att.tag) != "attribute":
                continue
            a = {"name": _text(_first(att, "attributeName")), "labels": [_text(x) for x in att if local(x.tag) == "attributeLabel"],
                 "definition": _text(_first(att, "attributeDefinition")), "storage_type": _text(_first(att, "storageType")),
                 "scale": None, "unit": None, "number_type": None, "format_string": None, "text_domain": None,
                 "missing": [], "annotations": []}
            ms = next((c for c in att if local(c.tag) == "measurementScale"), None)
            if ms is not None and len(ms):
                a["scale"] = local(ms[0].tag)
                u = _first(ms, "standardUnit", "customUnit")
                a["unit"] = _text(u) or None
                a["number_type"] = _text(_first(ms, "numberType")) or None
                a["format_string"] = _text(_first(ms, "formatString")) or None
                td = _first(ms, "textDomain")
                if td is not None:
                    a["text_domain"] = _text(_first(td, "definition")) or None
            for m in att.iter():
                if local(m.tag) == "missingValueCode":
                    a["missing"].append({"code": _text(_first(m, "code")), "explanation": _text(_first(m, "codeExplanation"))})
                elif local(m.tag) == "valueURI" and m.get("label"):
                    a["annotations"].append(m.get("label"))
            e["attributes"].append(a)
        out["entities"].append(e)
    return out


# =====================================================================================================================
# text decoding and delimited files
# =====================================================================================================================
def decode_bytes(b):
    """(text, encoding). BOMs first, then utf-8, then cp1252 (the usual Windows-Excel export), finally latin-1 (cannot fail).
    charset-normalizer is used for files that are neither utf-8 nor plausibly cp1252 (GBK, Shift-JIS, KOI8-R, UTF-16 without BOM)."""
    if b.startswith(b"\xef\xbb\xbf"):
        return b[3:].decode("utf-8", "replace"), "utf-8-sig"
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16", "replace"), "utf-16"
    try:
        return b.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    sample = b[:400000]
    if b"\x00" in sample[:4000]:                                    # UTF-16 without BOM
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                t = sample.decode(enc)
                if t.count("\x00") == 0 and re.search(r"[A-Za-z]{3}", t):
                    return b.decode(enc, "replace"), enc
            except UnicodeDecodeError:
                continue
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(sample).best()
        if best is not None and best.encoding and best.encoding.lower() not in ("ascii", "utf_8", "utf-8", "windows-1252", "cp1252", "iso-8859-1", "latin_1"):
            if re.search(r"[一-鿿぀-ヿ가-힯Ѐ-ӿ]", str(best)):
                return b.decode(best.encoding, "replace"), best.encoding
    except Exception:
        pass
    try:
        return b.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        return b.decode("latin-1"), "latin-1"


def sniff_delimiter(lines, hint=None):
    """Delimiter of the first lines: the candidate with the most consistent, largest field count. hint wins when it splits >1 field."""
    cands = [hint] if hint else []
    cands += [",", "\t", ";", "|", " "]
    best, best_score = ",", 0
    sample = [l for l in lines[:60] if l.strip()]
    for d in cands:
        if d is None:
            continue
        counts = []
        for l in sample:
            try:
                counts.append(len(next(csv.reader([l], delimiter=d))))
            except Exception:
                counts.append(1)
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        if mode <= 1:
            continue
        score = mode * counts.count(mode) / len(counts)
        if hint and d == hint:
            return d
        if score > best_score:
            best, best_score = d, score
    return best


def count_lines(path):
    """Number of line terminators of a (possibly large) file, streamed."""
    n, last = 0, b""
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            n += chunk.count(b"\n")
            last = chunk[-1:]
    return n + (1 if last not in (b"\n", b"") else 0)


def read_delimited(path, hint_delimiter=None, max_rows=None):
    """(rows, info) of a text table. rows = list of lists of strings, nothing stripped except line terminators and, for a
    space-delimited file, runs of spaces. info = {encoding, delimiter, n_lines, truncated}. Embedded newlines inside quotes are
    honoured. With max_rows only the first 8 MB are read (a probe of a large file); the encoding is then judged on that part."""
    size = Path(path).stat().st_size
    with open(path, "rb") as f:
        b = f.read(8 * 1024 * 1024) if max_rows and size > 8 * 1024 * 1024 else f.read()
    truncated = len(b) < size
    if truncated:                                                   # cut at the last line end so no multi-byte character is split
        b = b[:b.rfind(b"\n") + 1] or b
    text, enc = decode_bytes(b)
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.splitlines()
    d = sniff_delimiter(lines, hint_delimiter)
    rows = []
    if d == " ":
        for l in lines:
            rows.append(re.split(r" +", l.strip()) if l.strip() else [])
            if max_rows and len(rows) >= max_rows:
                break
    else:
        rd = csv.reader(io.StringIO(text, newline=""), delimiter=d)
        for r in rd:
            rows.append(r)
            if max_rows and len(rows) >= max_rows:
                break
    return rows, {"encoding": enc, "delimiter": d, "n_lines": len(lines), "truncated": truncated}


# =====================================================================================================================
# workbooks
# =====================================================================================================================
def _cell_text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v == v and abs(v) < 1e15 and v == int(v) else repr(v)      # 7.0 -> '7'; 54.4 -> '54.4' (shortest round trip)
    if isinstance(v, dt.datetime):
        return v.isoformat(sep="T") if (v.hour or v.minute or v.second) else v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.isoformat()
    return str(v)


EXCEL_EPOCH = dt.datetime(1899, 12, 30)


def _year_serial(serial):
    """'2009' when an Excel date serial is a whole number between 1000 and 2100: a year typed into a date-formatted cell (2009 shows as
    1905-07-01). No real sampling date of these databases falls in 1902-1905, so the number as typed is returned; else None."""
    try:
        s = float(serial)
    except (TypeError, ValueError):
        return None
    return str(int(s)) if s == int(s) and 1000 <= s <= 2100 else None


def _is_percent_format(fmt):
    f = re.sub(r'"[^"]*"', "", str(fmt or ""))
    return "%" in f


def read_workbook(path, max_rows=None, formats=False):
    """{sheet name: rows of strings}. .xlsx via openpyxl (read-only, values not formulas), .xls via xlrd. With formats=True the result is
    {sheet: (rows, fmts)} where fmts[i][j] is 'percent' for a numeric cell whose number format shows a percent sign (the stored value is then a
    fraction), else ''. Raises ImportError with a clear message when xlrd is missing (the caller counts the file as 'not read')."""
    p = str(path)
    low = p.lower()
    sheets = {}
    if low.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        for ws in wb.worksheets:
            rows, fm = [], []
            for r in ws.iter_rows():
                vals = [c.value for c in r]
                rows.append([(_year_serial((v - EXCEL_EPOCH).total_seconds() / 86400.0) if isinstance(v, dt.datetime) and v.year < 1906 else None) or _cell_text(v)
                             for v in vals])
                if formats:
                    fm.append(["percent" if isinstance(c.value, (int, float)) and not isinstance(c.value, bool) and _is_percent_format(getattr(c, "number_format", "")) else "" for c in r])
                if max_rows and len(rows) >= max_rows:
                    break
            while rows and not any(c != "" for c in rows[-1]):
                rows.pop()
                if formats:
                    fm.pop()
            sheets[ws.title] = (rows, fm) if formats else rows
        wb.close()
    elif low.endswith(".xls"):
        import xlrd                                              # not in the psdb env: pip install --target $DATA/pylibs xlrd
        wb = xlrd.open_workbook(p, on_demand=True, formatting_info=bool(formats))
        for name in wb.sheet_names():
            sh = wb.sheet_by_name(name)
            rows, fm = [], []
            for i in range(sh.nrows):
                row, frow = [], []
                for j in range(sh.ncols):
                    c = sh.cell(i, j)
                    f = ""
                    if c.ctype == xlrd.XL_CELL_EMPTY:
                        row.append("")
                    elif c.ctype == xlrd.XL_CELL_DATE and _year_serial(c.value):
                        row.append(_year_serial(c.value))                   # a year typed into a date-formatted cell
                    elif c.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(_cell_text(xlrd.xldate_as_datetime(c.value, wb.datemode)))
                        except Exception:
                            row.append(repr(c.value))
                    elif c.ctype == xlrd.XL_CELL_NUMBER:
                        row.append(_cell_text(c.value))
                        if formats:
                            try:
                                xf = wb.xf_list[sh.cell_xf_index(i, j)]
                                f = "percent" if _is_percent_format(wb.format_map[xf.format_key].format_str) else ""
                            except Exception:
                                f = ""
                    elif c.ctype == xlrd.XL_CELL_BOOLEAN:
                        row.append("TRUE" if c.value else "FALSE")
                    elif c.ctype == xlrd.XL_CELL_ERROR:
                        row.append(xlrd.error_text_from_code.get(c.value, "#ERR"))
                    else:
                        row.append(str(c.value))
                    frow.append(f)
                rows.append(row)
                fm.append(frow)
                if max_rows and len(rows) >= max_rows:
                    break
            while rows and not any(c != "" for c in rows[-1]):
                rows.pop()
                fm.pop()
            sheets[name] = (rows, fm) if formats else rows
        wb.release_resources()
    else:
        raise ValueError(f"not a workbook: {p}")
    return sheets


# =====================================================================================================================
# table shape
# =====================================================================================================================
NUM = re.compile(r"^[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?$")


def is_num(s):
    return bool(NUM.match((s or "").strip()))


def header_candidates(rows, names=None, scan=40):
    """Index of the header row among the first `scan` rows.
    With names (EML attribute names): the row sharing the most normalised names with them (needs at least 40 % of the names, at
    least 2). Without: the first row with >= 2 non-empty cells, mostly text, that is followed by a row holding a number.
    Returns (index or None, how)."""
    if names:
        want = {norm_key(n) for n in names if norm_key(n)}
        best, best_i = 0, None
        for i, r in enumerate(rows[:scan]):
            have = {norm_key(c) for c in r if norm_key(c)}
            k = len(want & have)
            if k > best:
                best, best_i = k, i
        if best_i is not None and best >= max(2, int(0.4 * len(want))):
            return best_i, f"eml_names_overlap_{best}_of_{len(want)}"
    for i, r in enumerate(rows[:scan]):
        cells = [c for c in r if (c or "").strip()]
        if len(cells) >= 2 and sum(is_num(c) for c in cells) <= 0.3 * len(cells):
            nxt = rows[i + 1] if i + 1 < len(rows) else []
            if any(is_num(c) for c in nxt):
                return i, "shape"
            nxt2 = rows[i + 2] if i + 2 < len(rows) else []
            if any(is_num(c) for c in nxt2):                       # a units row sits between header and data
                return i, "shape_with_units_row"
    return None, "none"
