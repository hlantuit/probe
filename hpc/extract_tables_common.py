"""Shared helpers of hpc/extract_tables.py and its stage modules (standard library only: the mapping stage runs in
the vLLM container, which has no pdfplumber, pandas or jsonschema).

  corpora / documents     where the text, PDF and XML of a document live; DOI and citation from the document lists;
                          the screening answer (hpc/out/screen_fulltext.jsonl); the Wiley (local tools only) flag
  text helpers            squash() = the comparison form used to check that a quoted sentence is in the text
  page parsing            pages named by the screening ('Table 1 (p3)', 'p4-p10', '[p22]')
  number cells            norm_number(): the verbatim cell -> a string that gidb.parse.parse_value can read
                          (minus signs, scientific notation, thousands, decimal commas, +-, footnote marks)
  coordinates             find_coordinate_pairs(): degrees / degrees-minutes / DMS / signed decimals with hemisphere

Nothing here changes a number: every function returns the original string next to what it derived from it.
"""
import csv
import hashlib
import json
import math
import os
import re
import tempfile
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path

VERSION = "1"                                   # extractor version; stored in every tables / mappings file


def psdb():
    return Path(os.environ["PSDB"])


def data():
    return Path(os.environ["DATA"])


def out_dir():
    """hpc/out, or PSDB_OUT for test runs (a test never writes into the production hpc/out)."""
    return Path(os.environ.get("PSDB_OUT") or (psdb() / "hpc" / "out"))


def work_dir():
    """Where tables/, mappings/, bundles/ go. $DATA/extract_tables, or EXTRACT_WORK for test runs."""
    return Path(os.environ.get("EXTRACT_WORK") or (data() / "extract_tables"))


# ----------------------------------------------------------------------------------------------------------------
# generic helpers
# ----------------------------------------------------------------------------------------------------------------
def write_json_atomic(path, obj, indent=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=indent)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def file_md5(path, algo="md5"):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(doc_id):
    """doc_id -> a file name ('lit:LIT-ab12' -> 'lit__LIT-ab12')."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", doc_id.replace(":", "__"))[:150]


def squash(s):
    """Comparison form: NFKC, casefold, letters and digits only. A quoted sentence is 'in the text' when its squash is a
    substring of the squash of the text (robust to line breaks, hyphenation at line ends, spaces, quotes, dashes)."""
    s = unicodedata.normalize("NFKC", s or "").casefold()
    return re.sub(r"[\W_]+", "", s)


def squash_hyph(text):
    """squash() of a page text after joining words that were hyphenated at a line end ('sam-\\nples' -> 'samples')."""
    return squash(re.sub(r"(\w)[-­]\s*\n\s*(\w)", r"\1\2", text or ""))


def ws(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def jdump(d):
    return json.dumps(d, ensure_ascii=False)


# ----------------------------------------------------------------------------------------------------------------
# corpora and documents
# ----------------------------------------------------------------------------------------------------------------
def default_corpora():
    d = data()
    return {
        "lit": {"text": d / "text" / "lit", "pdf": d / "pdf" / "lit", "xml": d / "fulltext"},
        "harvest_icop": {"text": d / "data" / "harvest_icop" / "text", "pdf": d / "data" / "harvest_icop" / "pdf", "xml": None,
                         "pdf_recursive": True},
        "harvest_ipa_reports": {"text": d / "data" / "harvest_ipa_reports" / "text",
                                "pdf": d / "data" / "harvest_ipa_reports" / "raw", "xml": None, "pdf_recursive": True},   # raw/<series>/<file>.pdf
        "bzpm": {"text": d / "text" / "bzpm", "pdf": d / "pdf" / "bzpm", "xml": None},          # AWI report series, doc_id bzpm:<volume>
        "ru": {"text": d / "text" / "ru", "pdf": d / "pdf" / "ru", "xml": None},                # Russian grey literature, doc_id ru:<id>
    }


# Corpora whose text may come from OCR (hpc/ocr_ru.py, Tesseract): numbers read from a text table of such a document are flagged
# for a check against the page. The pages of any PDF that have no usable text layer are treated the same way, in every corpus.
OCR_CORPORA = ("ru", "crrel", "gsc")   # numbers read from OCR text are flagged for checking against the page


def parse_corpus_arg(spec):
    """'name=text_dir:pdf_dir[:xml_dir[:r]]' -> (name, {...}). A '-' or empty part means none; a last part 'r' searches the PDF folder
    recursively (PDFs in sub-folders). On Windows a drive letter is not split ('C:/x')."""
    name, _, rest = spec.partition("=")
    raw, parts = rest.split(":"), []
    for tok in raw:                                        # re-join a Windows drive letter ('C' + '/x') with its path
        if parts and len(parts[-1]) == 1 and parts[-1].isalpha() and tok[:1] in ("/", "\\"):
            parts[-1] = parts[-1] + ":" + tok
        else:
            parts.append(tok)
    parts += [""] * (4 - len(parts))
    p = lambda x: Path(x) if x and x != "-" else None
    return name.strip(), {"text": p(parts[0]), "pdf": p(parts[1]), "xml": p(parts[2]), "pdf_recursive": parts[3] in ("r", "recursive")}


class Doc:
    """One document: ids, paths, bibliographic data, licence flags. Plain attributes, JSON-able via .meta()."""

    def __init__(self, doc_id, corpus, stem, paths, row=None):
        self.doc_id, self.corpus, self.stem, self.paths = doc_id, corpus, stem, paths
        self.row = row or {}
        self.screen = {}
        self.part = ""                                     # 'd2' for <volume>_d2 (a further document of a report volume)
        self.wiley = False
        self.licence_note = ""
        self.licence_code = ""

    @property
    def doi(self):
        v = (self.row.get("doi") or "").strip().lower()
        v = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", v)
        return "" if v in ("", "nan", "none", "null") else v

    def meta(self):
        r = self.row
        return {"doc_id": self.doc_id, "corpus": self.corpus, "doi": self.doi, "title": r.get("title", ""),
                "authors": r.get("authors", ""), "year": r.get("year", ""), "journal": r.get("journal", ""),
                "language": r.get("language", ""), "doctype": r.get("doctype", ""), "wiley_local_only": self.wiley,
                "licence_code": self.licence_code, "licence_note": self.licence_note}


WILEY_PREFIXES = ("10.1002/", "10.1111/", "10.1029/", "10.1046/", "10.1034/")   # Wiley / AGU-Wiley DOI prefixes


def _read_csv(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def load_screening(path=None):
    path = Path(path) if path else out_dir() / "screen_fulltext.jsonl"
    if not path.exists():
        path = psdb() / "hpc" / "out" / "screen_fulltext.jsonl"
    out = {}
    if path.exists():
        for line in open(path, encoding="utf-8"):
            try:
                j = json.loads(line)
            except ValueError:
                continue
            out[j["doc_id"]] = j
    return out


def load_licences():
    """(wiley_ids, {doc_id: (licence_code, licence_note)}) from hpc/out/tdm_manifest.csv and tdm_local_only_ids.txt."""
    base = psdb() / "hpc" / "out"
    wiley, lic = set(), {}
    p = base / "tdm_local_only_ids.txt"
    if p.exists():
        wiley |= {x.strip() for x in p.read_text(encoding="utf-8").split() if x.strip()}
    for r in _read_csv(base / "tdm_manifest.csv"):
        if r.get("status") != "ok":
            continue
        lic[r["doc_id"]] = (r.get("licence_code", ""), r.get("licence_note", ""))
        if r.get("licence_code") == "wiley_tdm":
            wiley.add(r["doc_id"])
    return wiley, lic


def load_doc_rows(extra_lists=()):
    """Bibliographic rows keyed by BOTH 'corpus:id' and the bare id. Sources, in this order (later wins on empty fields only):
    harvest_literature/inventory.csv (inventory_id -> lit), $PSDB/hpc/extract_doc_lists/*.csv, --doc-list files.
    Columns used: doc_id (or inventory_id), corpus, doi, title, authors, year, journal, language, doctype."""
    rows = {}

    def put(corpus, rid, r):
        for key in (f"{corpus}:{rid}", rid):
            have = rows.setdefault(key, {})
            for k, v in r.items():
                if v not in (None, "") and not have.get(k):
                    have[k] = v

    for r in _read_csv(psdb() / "harvest_literature" / "inventory.csv"):
        put("lit", r["inventory_id"], r)
    series_name = {"BzPM": "Berichte zur Polar- und Meeresforschung", "BzP": "Berichte zur Polarforschung",
                   "BzP_SH": "Berichte zur Polarforschung, Sonderheft"}
    kind = {"phd": "dissertation", "habil": "dissertation", "diplom": "dissertation", "expReports": "report", "misc": "report"}
    for r in _read_csv(psdb() / "hpc" / "out" / "bzpm_volumes.csv"):          # AWI report series (hpc/harvest_bzpm.py): doc_id bzpm:<volume>
        if not r.get("volume"):
            continue
        r = dict(r, doctype=kind.get(r.get("report_type", ""), "report"),
                 journal=f"{series_name.get(r.get('series', ''), 'Berichte zur Polar- und Meeresforschung')} {r['volume']}")
        put("bzpm", r["volume"], r)
    lists = sorted((psdb() / "hpc" / "extract_doc_lists").glob("*.csv")) if (psdb() / "hpc" / "extract_doc_lists").exists() else []
    for p in list(lists) + [Path(x) for x in extra_lists]:
        for r in _read_csv(p):
            rid = r.get("doc_id") or r.get("inventory_id")
            if not rid:
                continue
            corpus = r.get("corpus") or (rid.split(":", 1)[0] if ":" in rid else "lit")
            put(corpus, rid.split(":", 1)[1] if rid.startswith(corpus + ":") else rid, r)
    return rows


_PDF_INDEX = {}


def _pdf_index(d):
    """{file name: path} of every PDF under d (one walk per folder and process; for corpora whose PDFs sit in sub-folders)."""
    if d not in _PDF_INDEX:
        _PDF_INDEX[d] = {}
        for f in sorted(Path(d).rglob("*.pdf")) if Path(d).exists() else []:
            _PDF_INDEX[d].setdefault(f.name, f)
    return _PDF_INDEX[d]


def find_doc_files(corpus_cfg, stem):
    """Paths of the text, PDF and XML of one document (None when absent)."""
    def first(d, names):
        if not d:
            return None
        for n in names:
            if (d / n).is_file():
                return d / n
        return None
    base = stem[:-4] if stem.lower().endswith(".pdf") else stem
    pdf = first(corpus_cfg.get("pdf"), [stem + ".pdf", base + ".pdf", stem])
    if pdf is None and corpus_cfg.get("pdf") and corpus_cfg.get("pdf_recursive"):
        idx = _pdf_index(corpus_cfg["pdf"])
        pdf = idx.get(stem + ".pdf") or idx.get(base + ".pdf") or idx.get(stem)
    return {"text": first(corpus_cfg.get("text"), [stem + ".txt", base + ".txt", stem + ".pdf.txt"]),
            "pdf": pdf, "xml": first(corpus_cfg.get("xml"), [stem + ".xml", base + ".xml"])}


def discover_docs(corpora, screen, answers=("yes", "likely"), only=None, include_all_texts=False, extra_lists=(),
                  limit=0):
    """The work list. Without `only`: every document of `corpora` whose screening answer is in `answers`.
    With `only` (doc ids, bare or 'corpus:id'): exactly those, whatever the screening said (the test sets)."""
    rows = load_doc_rows(extra_lists)
    wiley, lic = load_licences()
    docs, seen = [], set()

    def make(corpus, stem):
        did = f"{corpus}:{stem}"
        vol = re.sub(r"_(d\d+)$", "", stem)                 # a further document of a report volume shares its volume's record
        d = Doc(did, corpus, stem, find_doc_files(corpora[corpus], stem), rows.get(did) or rows.get(stem) or rows.get(f"{corpus}:{vol}") or rows.get(vol) or {})
        d.part = (re.search(r"_(d\d+)$", stem) or [None, ""])[1]
        d.screen = screen.get(did, {})
        bare = stem
        d.wiley = bare in wiley or did in wiley or d.doi.startswith(WILEY_PREFIXES)
        code, note = lic.get(bare) or lic.get(did) or ("", "")
        d.licence_code, d.licence_note = code, note
        if d.wiley and not d.licence_note:
            d.licence_note = "non-commercial research; process only with local tools, no external AI services without Wiley permission"
        return d

    if only:
        for o in only:
            corpus, stem = (o.split(":", 1) if ":" in o and o.split(":", 1)[0] in corpora else ("lit", o))
            if corpus in corpora and f"{corpus}:{stem}" not in seen:
                seen.add(f"{corpus}:{stem}")
                docs.append(make(corpus, stem))
    else:
        for did, s in screen.items():
            corpus, _, stem = did.partition(":")
            if corpus not in corpora or did in seen:
                continue
            if s.get("has_sample_tables") in answers:
                seen.add(did)
                docs.append(make(corpus, stem))
        if include_all_texts:                              # corpora whose documents were never screened (coming sources)
            for corpus, cfg in corpora.items():
                t = cfg.get("text")
                if t and t.exists():
                    for f in sorted(t.glob("*.txt")):
                        did = f"{corpus}:{f.stem}"
                        if did not in seen and did not in screen:
                            seen.add(did)
                            docs.append(make(corpus, f.stem))
    docs.sort(key=lambda d: d.doc_id)
    return docs[:limit] if limit else docs


# ----------------------------------------------------------------------------------------------------------------
# pages named by the screening
# ----------------------------------------------------------------------------------------------------------------
_PAGE = re.compile(r"(?<![A-Za-z])pp?\.?\s*(\d{1,4})(?:\s*[-–—]\s*p?p?\.?\s*(\d{1,4}))?", re.I)
_PAGE_WORD = re.compile(r"\bpages?\s+(\d{1,4})(?:\s*(?:[-–—]|to)\s*(\d{1,4}))?", re.I)


def parse_pages(where, npages=None):
    """Pages (1-based, sorted) named in the screening's free-text 'where' ('Table 1 (p6)', 'p4-p10', '[p22]', 'page 7')."""
    pages = set()
    text = where if isinstance(where, str) else json.dumps(where, ensure_ascii=False)
    for rx in (_PAGE, _PAGE_WORD):
        for m in rx.finditer(text or ""):
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) else a
            if b < a or b - a > 60:
                b = a
            pages.update(range(a, b + 1))
    if npages:
        pages = {p for p in pages if 1 <= p <= npages}
    return sorted(pages)


# ----------------------------------------------------------------------------------------------------------------
# number cells
# ----------------------------------------------------------------------------------------------------------------
_SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_DASHES = "−‒–—‐‑﹣－"
_NUM = r"\d+(?:[.,]\d+)?"
MISSING = {"", "-", "--", "---", "–", "—", "−", "n/a", "na", "n.a.", "n.a", "n/d", "not analysed", "not analyzed",
           "not measured", "nm", "n.m.", "no data", "nd.", "?", "x", "…", "...", "·", "none", "н/о",
           "н.о.", "н/д", "н.д.", "отс.", "не опр.", "n.c.", "n. c.", "n.c", "nc", "n/c", "not calculable", "not calculated", "not determined"}
NOT_DETECTED = {"nd", "n.d.", "n.d", "bdl", "b.d.l.", "bd", "<dl", "<lod", "<loq", "below detection", "below detection limit",
                "not detected", "не обн."}
_FOOT = re.compile(r"^(?P<core>.*?\d)\s*(?P<mark>[*†‡§#]+|\(?[a-h]\)?|[¹²³⁴-⁹]+)$")
_SGN = "[-+−‒–—]?"
_SCI1 = re.compile(rf"^(?P<m>[<>~≈≤≥]?\s*{_NUM})\s*(?:[·⋅∙×xX*]|\s)\s*10\s*(?:\^|\*\*)?\s*(?P<e>{_SGN}\s*\d{{1,2}})$")
_SCI2 = re.compile(rf"^(?P<m>[<>~≈≤≥]?\s*{_NUM})[eE](?P<e>{_SGN}\d{{1,3}})$")
_PM = re.compile(rf"^(?P<v>[<>~≈≤≥]?\s*[-+]?{_NUM})\s*(?:±|\+/-|\+-|\+\s*/\s*-)\s*(?P<u>{_NUM})$")
_THOUS_COMMA = re.compile(r"^[<>~≈≤≥]?\s*[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")    # '>50,000' too (2026-10-20, R2-18: the censored date was text)
_THOUS_SPACE = re.compile(r"^[<>~≈≤≥]?\s*[-+]?\d{1,3}(?:[    ]\d{3})+(?:[.,]\d+)?$")


def _dec_str(mant, exp):
    d = Decimal(mant).scaleb(int(exp))
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def norm_number(cell, comma_decimal=False):
    """Read one verbatim table cell.

    Returns {kind, text, unc, notes, given}:
      kind  'missing' (empty, dash, n/a)  |  'nd' (below detection)  |  'value' (text is for parse_value)  |  'text'
      text  the string to hand to gidb.parse.parse_value (minus signs, decimal commas, scientific notation, thousands
            separators, footnote marks and a trailing % are resolved); for kind 'text' the stripped cell
      unc   the number after '+-' as a string, else None
      notes what was resolved ('footnote mark stripped', 'scientific notation', ...) for the qc_note
      given the cell as extracted (whitespace collapsed), which is what value_as_given keeps."""
    given = ws(cell)
    notes = []
    s = given.translate(_SUP)
    low = s.casefold()
    if low in MISSING or re.fullmatch(rf"[{_DASHES}-]+\s*[a-h*†‡§]?", s):
        return {"kind": "missing", "text": s, "unc": None, "notes": notes, "given": given}
    if low in NOT_DETECTED or re.fullmatch(r"(?:bdl|b\.d\.l\.|n\.?d\.?|<\s*dl|<\s*lod)\s*[a-h*†‡§]?", low):
        return {"kind": "nd", "text": s, "unc": None, "notes": notes, "given": given}
    s = re.sub(rf"(^|[\s(<>~≈≤≥])[{_DASHES}](?=[\d.])", lambda m: m.group(1) + "-", s)
    m = _FOOT.match(s)
    if m and re.search(r"\d", m.group("core")) and not re.search(r"[eE]$", m.group("core")):
        s2 = m.group("core").strip()
        if s2 != s:
            notes.append(f"footnote mark {m.group('mark')!r} stripped from cell {given!r}")
            s = s2
    s = re.sub(r"\s*%$", "", s).strip()
    unc, unc_comma = None, False
    m = _PM.match(s)
    if m:
        s, unc = m.group("v").strip(), m.group("u")
        notes.append(f"printed as value +- uncertainty: {given!r}")
        if comma_decimal:
            unc = unc.replace(",", ".")
        elif re.fullmatch(r"\d+,\d+", unc):          # '12.3 +- 0,026' in a table not detected as decimal-comma (2026-10-14: crashed a table)
            if re.fullmatch(r"\d{1,3},\d{3}", unc) and _THOUS_COMMA.match(s) and not unc.startswith("0,"):
                unc = unc.replace(",", "")               # '24,800 ± 1,300': both thousands groups (R4, 2026-10-24; was read as 1.3)
                notes.append(f"thousands separator removed from the uncertainty: {given!r}")
            elif unc.startswith("0,") or re.fullmatch(r"[-+]?\d+,\d+", s):
                unc, unc_comma = unc.replace(",", "."), unc.startswith("0,")
                notes.append(f"decimal comma in the uncertainty read as a decimal point: {given!r}")
            else:
                notes.append(f"uncertainty {unc!r} not loaded: thousands separator or decimal comma cannot be told apart")
                unc = None
    m = _SCI1.match(s) or _SCI2.match(s)
    if m:
        mant = re.sub(r"^[<>~≈≤≥]\s*", "", m.group("m"))
        prefix = m.group("m")[: len(m.group("m")) - len(mant)].strip()
        try:
            exp = re.sub(r"[−‒–—]", "-", m.group("e")).replace(" ", "")
            val = _dec_str(mant.replace(",", "."), exp)
            s = f"{prefix}{val}"
            notes.append(f"scientific notation {given!r} read as {val}")
        except (InvalidOperation, ValueError):
            pass
    if comma_decimal and re.fullmatch(r"[<>~≈≤≥]?\s*[-+]?\d+,\d+", s):
        s = s.replace(",", ".")
    elif re.fullmatch(r"[<>~≈≤≥]?\s*[-+]?\d+,\d+", s) and (unc_comma or re.fullmatch(r"[<>~≈≤≥]?\s*[-+]?0,\d+", s)):
        # audit R4 (2026-10-24, ru:msu_2309 p179 Table 1): the value's comma is decimal when the uncertainty in the same cell uses a
        # decimal comma ('30,929 ±0,026', F14C beside 9,430 BP), and a leading zero is never a thousands group ('0,724± 0,026')
        s = s.replace(",", ".")
        notes.append(f"decimal comma in the value read as a decimal point (the cell's other number uses one, or a leading 0): {given!r}")
    elif _THOUS_COMMA.match(s):
        s = s.replace(",", "")
        notes.append("thousands separator removed")
    elif _THOUS_SPACE.match(s):
        s = re.sub(r"[    ]", "", s)
        notes.append("thousands separator removed")
    if comma_decimal:
        s = re.sub(rf"(\d),(\d)", r"\1.\2", s)           # ranges and censored values with decimal commas
    s = re.sub(r"^([<>]=?|≤|≥)\s+", r"\1", s)
    numeric_shape = bool(re.fullmatch(r"[<>~≈≤≥=]*\s*[-+]?\d[\d.]*(?:\s*(?:-|–|—|to)\s*[-+]?\d[\d.]*)?", s))
    return {"kind": "value" if numeric_shape else "text", "text": s, "unc": unc, "notes": notes, "given": given}


def is_numeric_like(cell):
    r = norm_number(cell)
    return r["kind"] == "value"


ENGLISH = {"en", "eng", "english"}


def detect_comma_decimal(cells, lang=None):
    """True when numeric-looking cells use decimal commas ('12,3') and none uses decimal points.
    2026-10-20 (R2-62): '27,914' or '31,595' (one to three digits, a comma, three digits) is a thousands separator as often as a decimal comma;
    such cells count as decimal commas only in a document whose language is known and not English (Grinter 2018 and Murton 2021: ages of
    ka BP read as 27.914 and 38.348). '0,345' (a leading zero) is always a decimal comma."""
    amb = re.compile(r"\s*[<>~]?\s*[-−]?[1-9]\d{0,2},\d{3}\s*[a-h*]?\s*")
    lang = (lang or "").strip().lower()
    count_amb = bool(lang) and lang not in ENGLISH
    comma = sum(1 for c in cells if re.fullmatch(r"\s*[<>~]?\s*[-−]?\d+,\d{1,3}\s*[a-h*]?\s*", c or "") and (count_amb or not amb.fullmatch(c or "")))
    point = sum(1 for c in cells if re.fullmatch(r"\s*[<>~]?\s*[-−]?\d+\.\d+\s*[a-h*]?\s*", c or ""))
    return comma >= 2 and point == 0


# ----------------------------------------------------------------------------------------------------------------
# coordinates
# ----------------------------------------------------------------------------------------------------------------
_N = r"\d{1,3}(?:[.,]\d+)?"
_DEG = r"[°º˚⁰∘゜◦]"          # ◦ U+25E6: the degree sign of Copernicus PDFs (BG, TC, ESSD), added 2026-10-14
_MIN = r"[′'’`´]"
_SEC = r"(?:″|\"|''|’’|′′|”)"
# 69 deg 34 min 12 sec N   |  69 deg 34.2 min N  |  69.57 deg N   (degree sign required; hemisphere letter required)
_DMS = re.compile(rf"(?P<deg>{_N})\s*{_DEG}\s*(?:(?P<min>\d{{1,2}}(?:[.,]\d+)?)\s*{_MIN}?\s*)?"
                  rf"(?:(?P<sec>\d{{1,2}}(?:[.,]\d+)?)\s*{_SEC}?\s*)?(?P<h>[NSEW](?![A-Za-z])|с\.?\s?ш\.?|ю\.?\s?ш\.?|в\.?\s?д\.?|з\.?\s?д\.?)")
# N 69 34.2  |  N69.57  |  W 139 05  |  N 69 34 43  |  W 139 03 56.8   (hemisphere first; needs a degree sign, a decimal or minutes;
# seconds after whole minutes, 2026-10-16: Frank-Fahle 2013 Table 2 prints 'N 69 34 43' / 'W 138 57 25')
_HFIRST = re.compile(rf"(?<![A-Za-z])(?P<h>[NSEW])\s*(?P<deg>{_N})\s*(?:{_DEG}\s*)?"
                     rf"(?:(?P<min>\d{{1,2}})\s*{_MIN}?\s+(?P<sec>\d{{1,2}}(?:[.,]\d+)?)\s*{_SEC}?(?![\d.,])|(?P<min2>\d{{1,2}}(?:[.,]\d+)?)\s*{_MIN}?\s*)?")
# 64 deg N 38.448 min  (the hemisphere letter between degrees and minutes, Copernicus style; 2026-10-16: Myers-Smith 2008 lost its minutes)
_DHM = re.compile(rf"(?P<deg>\d{{1,3}})\s*{_DEG}\s*(?P<h>[NSEW])\s*(?P<min>\d{{1,2}}(?:[.,]\d+)?)\s*{_MIN}(?:\s*(?P<sec>\d{{1,2}}(?:[.,]\d+)?)\s*{_SEC})?")
# degrees and decimal minutes without a degree sign:  69 34.2 N   139 05.1 W
_DM_PLAIN = re.compile(rf"(?<![\d.])(?P<deg>\d{{1,3}})\s+(?P<min>\d{{1,2}}\.\d+)\s*{_MIN}?\s*(?P<h>[NSEW])(?![A-Za-z])")
# 'latitude 69.57, longitude -139.12' | 'lat. 69.57 N lon. 139.12 W' (the words carry the axis; sign or hemisphere letter the sign)
_LATLON_WORDS = re.compile(r"(?i:\blat(?:itude)?\.?)\s*[:=]?\s*(?P<lat>[-+\u2212]?\d{1,2}(?:[.,]\d+)?)\s*(?:[\u00b0\u00ba\u02da\u309c])?\s*(?P<lh>[NS])?\b[^\d\-+\u2212]{0,25}?"
                           r"(?i:\blon(?:g|gitude)?\.?)\s*[:=]?\s*(?P<lon>[-+\u2212]?\d{1,3}(?:[.,]\d+)?)\s*(?:[\u00b0\u00ba\u02da\u309c])?\s*(?P<oh>[EW])?\b")
# signed decimal pair:  69.5712, -139.1234
_PAIR = re.compile(r"(?<![\d.])(?P<lat>[-+−]?\d{1,2}\.\d{2,})\s*(?:[,;/]|\s)\s*(?P<lon>[-+−]?\d{1,3}\.\d{2,})(?![\d.])")


def _f(x):
    return float(str(x).replace(",", "."))


def _elem(m, kind):
    deg = _f(m.group("deg"))
    gd = m.groupdict()
    min_s = gd.get("min") or gd.get("min2")
    minute = _f(min_s) if min_s else None
    sec = _f(m.group("sec")) if gd.get("sec") else None
    h = m.group("h") if m.groupdict().get("h") else None
    if h:                                                  # Russian: с.ш. N, ю.ш. S, в.д. E, з.д. W
        k = h.lower().replace(".", "").replace(" ", "")
        h = {"сш": "N", "юш": "S", "вд": "E", "зд": "W"}.get(k, h.upper())
    val = deg + (minute or 0) / 60.0 + (sec or 0) / 3600.0
    if h in ("S", "W"):
        val = -val
    # precision: decimals on the finest part given
    if sec is not None:
        dec = len(m.group("sec").replace(",", ".").split(".")[1]) if "." in m.group("sec").replace(",", ".") else 0
        half = 0.5 * 10 ** (-dec) / 3600.0
    elif minute is not None:
        dec = len(min_s.replace(",", ".").split(".")[1]) if "." in min_s.replace(",", ".") else 0
        half = 0.5 * 10 ** (-dec) / 60.0
    else:
        s = m.group("deg").replace(",", ".")
        dec = len(s.split(".")[1]) if "." in s else 0
        half = 0.5 * 10 ** (-dec)
    # minutes or seconds of 60 or more are not a coordinate ('71 deg 80 min N', the upper bound of a range in Meyer 2002): flagged, never converted
    invalid = (minute is not None and minute >= 60) or (sec is not None and sec >= 60) or (minute is not None and "." in m.group("deg"))
    return {"h": h, "value": val, "half_deg": half, "span": m.span(), "text": m.group(0).strip(), "kind": kind, "invalid": invalid}


def find_coordinate_pairs(text):
    """All (lat, lon) pairs written in `text`: [{lat, lon, lat_as_given, lon_as_given, radius_deg, span}].
    Hemisphere letters or signs decide the sign; a latitude (N/S) is paired with the next longitude (E/W) within 80 chars.
    Pure code: the mapping model only points at the sentence, the numbers are read here."""
    text = unicodedata.normalize("NFC", text or "")
    elems = []
    taken = []

    def free(span):
        return all(span[1] <= a or span[0] >= b for a, b in taken)

    for rx, kind in ((_DHM, "dhm"), (_DMS, "dms"), (_DM_PLAIN, "dm"), (_HFIRST, "hfirst")):
        for m in rx.finditer(text):
            if not free(m.span()):
                continue
            e = _elem(m, kind)
            if e["h"] is None:
                continue
            if kind == "hfirst" and not (re.search(_DEG, m.group(0)) or m.groupdict().get("min") or m.groupdict().get("min2") or "." in m.group("deg") or "," in m.group("deg")):
                continue
            if e["invalid"]:                                  # '71 deg 80 min': not a coordinate; its text is used up so that no part of it is read
                taken.append(m.span())
                continue
            lim = 90 if e["h"] in "NS" else 180
            if abs(e["value"]) > lim:
                continue
            taken.append(m.span())
            elems.append(e)
    elems.sort(key=lambda e: e["span"][0])
    pairs = []
    used = set()
    for i, a in enumerate(elems):
        if i in used or a["h"] not in ("N", "S"):
            continue
        for j in range(i + 1, min(i + 3, len(elems))):
            b = elems[j]
            if b["h"] in ("E", "W") and b["span"][0] - a["span"][1] <= 80 and j not in used:
                used.update({i, j})
                pairs.append({"lat": a["value"], "lon": b["value"], "lat_as_given": a["text"], "lon_as_given": b["text"],
                              "lat_half_deg": a["half_deg"], "lon_half_deg": b["half_deg"], "span": (a["span"][0], b["span"][1])})
                break
    for m in _LATLON_WORDS.finditer(text):                      # 'latitude 69.57 N, longitude 139.12 W'
        if not free(m.span()):
            continue
        lat, lon = _f(m.group("lat").replace("−", "-")), _f(m.group("lon").replace("−", "-"))
        if m.group("lh") == "S":
            lat = -abs(lat)
        if m.group("oh") == "W":
            lon = -abs(lon)
        if abs(lat) <= 90 and abs(lon) <= 180:
            la_s = text[m.start("lat"):(m.end("lh") if m.group("lh") else m.end("lat"))].strip()
            lo_s = text[m.start("lon"):(m.end("oh") if m.group("oh") else m.end("lon"))].strip()
            dl = len(m.group("lat").replace(",", ".").split(".")[1]) if "." in m.group("lat").replace(",", ".") else 0
            dn = len(m.group("lon").replace(",", ".").split(".")[1]) if "." in m.group("lon").replace(",", ".") else 0
            pairs.append({"lat": lat, "lon": lon, "lat_as_given": la_s, "lon_as_given": lo_s, "lat_half_deg": 0.5 * 10 ** (-dl),
                          "lon_half_deg": 0.5 * 10 ** (-dn), "span": m.span()})
    # a signed decimal pair is ambiguous ('0.84 0.11' is a table row): only with a coordinate word in the same text and |lat| >= 25
    ctx_ok = bool(re.search(r"(?i)coordinat|latitud|longitud|\blat\b|\blon\b|\bgps\b|wgs|located at|position|geograph|широт|долгот", text))
    for m in (_PAIR.finditer(text) if ctx_ok else ()):
        if not free(m.span()) or any(not (m.end() <= p["span"][0] or m.start() >= p["span"][1]) for p in pairs):
            continue
        lat, lon = _f(m.group("lat").replace("−", "-")), _f(m.group("lon").replace("−", "-"))
        if 25 <= abs(lat) <= 90 and abs(lon) <= 180:
            dl = len(m.group("lat").split(".")[1])
            dn = len(m.group("lon").split(".")[1])
            pairs.append({"lat": lat, "lon": lon, "lat_as_given": m.group("lat"), "lon_as_given": m.group("lon"),
                          "lat_half_deg": 0.5 * 10 ** (-dl), "lon_half_deg": 0.5 * 10 ** (-dn), "span": m.span()})
    pairs.sort(key=lambda p: p["span"][0])
    return pairs


def coordinate_from_cell(cell, hemisphere=None):
    """One coordinate value from a table cell ('69.5712', '69 deg 34 min N', '-139.2', '139.05 W'), or None.
    hemisphere 'lat' (N/S) or 'lon' (E/W) selects the matching coordinate when a cell holds both ('70 38 N 148 09 E') and fixes the
    plausible range. Returns {value, as_given, half_deg}."""
    s = ws(cell).replace("−", "-")
    if not s:
        return None
    letters = {"lat": "NS", "lon": "EW"}.get(hemisphere, "NSEW")
    lim = 90 if hemisphere == "lat" else 180
    found = []
    for rx, kind in ((_DHM, "dhm"), (_DMS, "dms"), (_DM_PLAIN, "dm"), (_HFIRST, "hfirst")):
        for m in rx.finditer(s):
            e = _elem(m, kind)
            if kind == "hfirst" and not (re.search(_DEG, m.group(0)) or m.groupdict().get("min") or m.groupdict().get("min2") or "." in m.group("deg")):
                continue
            if e["h"] in letters and abs(e["value"]) <= lim and not e["invalid"] and not any(a <= m.start() < b for a, b, in [(x[2].start(), x[2].end()) for x in found]):
                found.append((m.start(), e, m))
    if found:
        _, e, m = min(found, key=lambda t: t[0])
        return {"value": e["value"], "as_given": m.group(0).strip(), "half_deg": e["half_deg"]}
    # degrees and minutes without a hemisphere letter ('63° 30.769\'', '-85°12.394'), one or two per cell ('55°15.405 -85°12.394':
    # the first is the latitude, the second the longitude); the sign is the printed minus or the column heading's hemisphere (2026-10-16)
    dm = list(re.finditer(rf"(?<![\d.])([-+]?\d{{1,3}})\s*{_DEG}\s*(\d{{1,2}}(?:[.,]\d+)?)\s*{_MIN}?(?:\s*(\d{{1,2}}(?:[.,]\d+)?)\s*{_SEC})?", s))
    if dm and len(dm) <= 2 and not re.sub(r"[\s,;/]+", "", re.sub(rf"(?<![\d.])([-+]?\d{{1,3}})\s*{_DEG}\s*(\d{{1,2}}(?:[.,]\d+)?)\s*{_MIN}?(?:\s*(\d{{1,2}}(?:[.,]\d+)?)\s*{_SEC})?", "", s)):
        m = dm[0] if (len(dm) == 1 or hemisphere != "lon") else dm[1]
        if len(dm) == 2 and hemisphere is None:
            return None
        deg, mi, se = int(m.group(1)), _f(m.group(2)), (_f(m.group(3)) if m.group(3) else None)
        if mi >= 60 or (se is not None and se >= 60):
            return None                                     # '71°80\'': not a coordinate
        v = abs(deg) + mi / 60.0 + (se or 0) / 3600.0
        v = -v if m.group(1).startswith("-") else v
        dec = len((m.group(3) or m.group(2)).replace(",", ".").split(".")[1]) if "." in (m.group(3) or m.group(2)).replace(",", ".") else 0
        half = 0.5 * 10 ** (-dec) / (3600.0 if m.group(3) else 60.0)
        if abs(v) <= lim:
            return {"value": v, "as_given": m.group(0).strip(), "half_deg": half}
    m = re.fullmatch(r"\s*([-+]?\d{1,3}(?:[.,]\d+)?)\s*(?:[°º˚゜◦∘])?\s*([NSEW])?\s*", s)
    if m and (m.group(2) is None or m.group(2) in letters):
        v = float(m.group(1).replace(",", "."))
        if m.group(2) in ("S", "W"):
            v = -abs(v)
        if abs(v) <= lim:
            t = m.group(1).replace(",", ".")
            dec = len(t.split(".")[1]) if "." in t else 0
            return {"value": v, "as_given": s, "half_deg": 0.5 * 10 ** (-dec)}
    return None


# UTM eastings / northings (2026-10-14): a coordinates table in UTM is read when the document states the zone (Wicke 2021, Table A-2:
# 60 sampling points as NAD83 UTM zone 9 eastings / northings, all lost before because only latitude / longitude was read).
_UTM_ZONE = re.compile(r"(?i)\bUTM\b[^.;\n]{0,40}?\bzone\s*0?(\d{1,2})\s*([NS](?![a-z])|north\b|south\b)?"
                       r"|\bzone\s*0?(\d{1,2})\s*([NS](?![a-z]))?[^.;\n]{0,25}?\bUTM\b"
                       r"|\bUTM\s*0?(\d{1,2})\s*([NS])(?![a-z])")
_DATUM = re.compile(r"(?i)\b(NAD\s*-?\s*(?:19)?83|NAD\s*-?\s*(?:19)?27|WGS\s*-?\s*(?:19)?84)(?![\d])")
UTM_DATUM_UNSTATED_M = 300.0        # NAD27 / ED50 vs NAD83 / WGS84: up to ~200-300 m in the Arctic, so a position whose datum is not stated is not better


def utm_frame(text):
    """(zone, datum) when the text names exactly one UTM zone of the northern hemisphere and at most one datum (NAD83, NAD27, WGS84;
    None when none is named); else None."""
    zones, datums = set(), set()
    for m in _UTM_ZONE.finditer(text or ""):
        z = next(g for g in (m.group(1), m.group(3), m.group(5)) if g)
        h = next((g for g in (m.group(2), m.group(4), m.group(6)) if g), "N")
        if h.upper().startswith("S"):
            return None
        if 1 <= int(z) <= 60:
            zones.add(int(z))
    for m in _DATUM.finditer(text or ""):
        d = re.sub(r"[\s\-]", "", m.group(1).upper()).replace("1983", "83").replace("1927", "27").replace("1984", "84")
        datums.add(d)
    if len(zones) != 1 or len(datums) > 1:
        return None
    return zones.pop(), (datums.pop() if datums else None)


def _metres(cell):
    """'645799', '645 799', '645,799', '7193837.5' -> (value, decimals) or None."""
    s = re.sub(r"[\s   ]", "", ws(cell))
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        s = s.replace(",", "")
    if not re.fullmatch(r"\d{5,7}(?:\.\d+)?", s):
        return None
    return float(s), (len(s.split(".")[1]) if "." in s else 0)


def utm_pair_from_cells(a, b, frame):
    """Two table cells that hold an easting and a northing (either order) in the UTM frame (zone, datum) -> (lat, lon) as
    coordinate_from_cell dicts plus {crs, unc_floor_m, method}, or None. NAD27 needs pyproj (else None)."""
    if not frame:
        return None
    va, vb = _metres(a), _metres(b)
    if not (va and vb):
        return None
    (e, de), (n, dn) = (va, vb) if va[0] < vb[0] else (vb, va)
    if not (100000 <= e <= 900000 and 1000000 <= n <= 9400000):
        return None
    zone, datum = frame
    from canada_adapter import utm_to_latlon                  # pyproj when installed, else its own Krueger series (NAD83 / WGS84 only)
    r = utm_to_latlon(zone, e, n, "NAD27" if datum == "NAD27" else "NAD83")
    if r is None:
        return None
    lat, lon, method = r
    half_m = max(0.5 * 10 ** (-min(de, dn)), 0.5)
    lat_h = half_m / 111320.0
    lon_h = half_m / (111320.0 * max(math.cos(math.radians(lat)), 0.05))
    e_s, n_s = f"E {ws(a) if va[0] == e else ws(b)}", f"N {ws(b) if vb[0] == n else ws(a)}"
    crs = f"UTM zone {zone}N, {datum or 'datum not stated'} (eastings / northings as printed)"
    extra = {"crs": crs, "unc_floor_m": 0.0 if datum else UTM_DATUM_UNSTATED_M, "method": method}
    return ({"value": lat, "as_given": f"{n_s} (UTM {zone}N)", "half_deg": lat_h, **extra},
            {"value": lon, "as_given": f"{e_s} (UTM {zone}N, {datum or 'datum not stated'})", "half_deg": lon_h, **extra})


_UNIT_SUP =str.maketrans({"\u2212": "-", "\u2013": "-", "\u2014": "-", "\u00b5": "u", "\u03bc": "u", "\u00b7": " ", "\u22c5": " ", "*": " ", "\u00b9": "1",
                           "\u00b2": "2", "\u00b3": "3", "\u207b": "-", "^": ""})


def unit_signature(unit):
    """A unit as a set of (symbol, exponent): 'g cm-3', 'g/cm3', 'g cm\u22123' and 'g\u00b7cm^-3' are the same; 'mg L-1' = 'mg/L'.
    None when the text is not a plain product of units."""
    s = (unit or "").casefold().translate(_UNIT_SUP)
    s = re.sub(r"[()\[\]]", " ", s).replace(".", " ").strip()
    s = re.sub(r"(?<=[a-z%\u2030\u00b0])\s+(?=-\d)", "", s)                  # 'goc -1' is 'goc-1'
    if not s or len(s) > 30:
        return None
    parts = s.split("/")
    sig = {}
    for k, part in enumerate(parts):
        for tok in part.split():
            m = re.fullmatch(r"([a-z%\u2030\u00b0]+)(-?\d+)?", tok)
            if not m:
                return None
            e = int(m.group(2)) if m.group(2) else 1
            sig[m.group(1)] = sig.get(m.group(1), 0) + (-e if k else e)
    return frozenset(v for v in sig.items() if v[1] != 0) or None


_CANON_TEXT = {"percent": "%", "permil": "\u2030", "permil_vpdb": "\u2030", "permil_vsmow": "\u2030", "per_mil": "\u2030", "permille": "\u2030",
               "degc": "\u00b0C", "ph": "pH", "us_per_cm": "\u00b5S/cm", "yr_bp": "yr BP", "cal_yr_bp": "cal yr BP"}
DIMENSIONLESS_CLAIMS = {"dimensionless", "1", "-", "none", "null", "ratio", "n/a", "na", "unitless", "no unit", "count", "counts"}


def decode_claimed_unit(claimed):
    """A unit the model wrote as a vocabulary code ('mg_per_L', 'permil_VPDB', 'yr_BP') as the text such a unit is printed with ('mg/L', '\u2030')."""
    cl = ws(claimed)
    low = cl.casefold()
    if low in _CANON_TEXT:
        return _CANON_TEXT[low]
    if "_" in cl and " " not in cl:
        return cl.replace("_per_", "/").replace("_", " ")
    return cl


def _strip_lead_in(c):
    return re.sub(r"^(?:given\s+in|expressed\s+in|reported\s+in|measured\s+in|in|units?\s*:)\s+", "", ws(c), flags=re.I)


def find_printed_unit(claimed, text):
    """The unit as PRINTED in `text` (a heading, caption or notes) that the model's unit stands for: the model's own string when it occurs in
    the text, else a parenthesised or bracketed token or a whole heading cell with the same unit signature. None when nothing matches."""
    if not claimed:
        return None
    flat = ws(text)
    cl = decode_claimed_unit(claimed)
    tail = r"(?![A-Za-z])" if len(cl) < 4 else r"(?![A-Za-z]{2})(?![A-Z])"                # 'year cal BP' + footnote letter 'a' is still 'year cal BP'
    if re.search(r"(?<![A-Za-z0-9])" + re.escape(cl) + tail, flat, re.I if len(cl) < 4 else 0) or \
            re.search(r"(?<![A-Za-z0-9])" + re.escape(cl) + r"(?![A-Za-z])", flat, re.I):  # printed exactly, not as part of a longer word
        return cl
    sig = unit_signature(cl)
    if sig is None:
        return None
    cands = re.findall(r"[(\[]([^()\[\]]{1,30})[)\]]", flat)
    for seg in re.split(r"[,;|]", flat):                    # a heading cell, or its last one to three words ('CH4 ppm V' -> 'ppm V')
        words = seg.split()
        cands += [" ".join(words[-n:]) for n in (len(words), 1, 2, 3) if 0 < n <= len(words)]
    flat_sq = cl.casefold().translate(_UNIT_SUP).replace(" ", "")
    for c in cands:
        c = _strip_lead_in(c).strip(" ()[]{}.,;:")
        if c and (unit_signature(c) == sig or c.casefold().translate(_UNIT_SUP).replace(" ", "") == flat_sq):
            return c
    return None


# ----------------------------------------------------------------------------------------------------------------
# what kind of quantity a unit measures (dimension class): a mass is not a concentration, a concentration is not a share
# ----------------------------------------------------------------------------------------------------------------
_MASS = re.compile(r"^[npukm]?g$|^t$")
_MASS_BASIS = re.compile(r"^[npukm]?g(?:oc|soc|toc|c|n|p|s|dw|dm|ww|fw|sed|soil|dry)$")           # 'goc' = g of organic carbon, 'gdw' = g dry weight
_VOLUME = re.compile(r"^[mudc]?l$")
_LENGTH = re.compile(r"^(?:[nupmcdk]?m)$")
_AMOUNT = re.compile(r"^[nupm]?mol$")
_TIME = re.compile(r"^(?:s|sec|min|h|hr|hrs|d|day|days|yr|yrs|y|a|year|years|ka|kyr|ma)$")
_ELEMENT = {"c", "n", "p", "s", "oc", "soc", "toc", "doc", "poc", "dic", "tn", "tc", "dw", "dm", "ww", "fw", "co2-c", "ch4-c", "nh4-n", "no3-n",
            "po4-p", "n-nh4", "p-po4", "dry", "wet", "soil", "sediment", "sed", "co2", "ch4", "co", "nh4", "no3", "po4"}
CANON_CLASS = {"percent": "DIMLESS", "dimensionless": "DIMLESS", "ug_per_g": "DIMLESS", "ng_per_g": "DIMLESS", "mg_per_g": "DIMLESS", "g_per_kg": "DIMLESS",
               "permil": "DIMLESS", "permil_VPDB": "DIMLESS", "permil_VSMOW": "DIMLESS", "mg_per_g_SOC": "DIMLESS", "mg_per_L": "MASSVOL", "ug_per_L": "MASSVOL",
               "g_per_cm3": "MASSVOL", "m": "LENGTH", "um": "LENGTH", "yr_BP": "TIME", "cal_yr_BP": "TIME", "degC": "TEMP", "uS_per_cm": "COND", "pH": "PH",
               "count": "COUNT", "count_per_cm3": "COUNT"}


def unit_class(unit):
    """Dimension class of a printed unit: DIMLESS (%, \u2030, ppm, mass per mass), MASSVOL (mg L-1, g cm-3), MASS (\u00b5g, mg C), TIME (yr BP),
    LENGTH, TEMP, COND, PH, RATE (per time), OTHER. None when the text is not a plain unit."""
    if re.fullmatch(r"[\s(\[]*[nu\u00b5\u03bcmp]?M[\s)\]]*", unit or ""):             # 'uM', 'mM' (capital M): molar, not micro- or millimetre
        return "MASSVOL"
    if re.search(r"\b[cm]?mol\s*\(?\s*(?:c|\+)\s*\)?(?![a-z])|\bmeq\b|\b[cm]?eq\b|\bcmolc\b", (unit or "").casefold()):
        return "CHARGE"                                         # charge equivalents (exchangeable cations, CEC): no variable of the vocabulary has them
    s = (unit or "").casefold().translate(_UNIT_SUP)
    s = re.sub(r"[()\[\]]", " ", s).replace(".", " ").strip()
    s = re.sub(r"(?<=[a-z%\u2030\u00b0])\s+(?=-\d)", "", s)
    s = re.sub(r"\b([npukm]?g)\s+(?:oc|soc|toc|c|n|dw|dm|ww|fw|soil|sed|sediment)(-\d+)", r"\1\2", s)      # 'mg C g OC-1' = 'mg C g-1'
    s = re.sub(r"\s+", " ", s).strip()
    if not s or len(s) > 40:
        return None
    if re.search(r"%|\u2030|\bppm|\bppb|\bppt|per ?mil|\bwt ?%|mass ?%", s):
        return "DIMLESS"
    if s in ("ph", "ph units"):
        return "PH"
    if re.search(r"\u00b0\s?c|\bdeg ?c\b|\bcelsius", s):
        return "TEMP"
    if re.fullmatch(r"[mu]?s ?/ ?(?:cm|m)|[mu]?s ?(?:cm|m)-1", s):
        return "COND"
    if re.fullmatch(r"(?:cal(?:ibrated)? ?)?(?:yr|yrs|years?|ka|kyr|ma) ?(?:cal(?:ibrated)? ?)?(?:bp|b2k)?[a-z]?|(?:cal ?)?(?:bp|b2k)[a-z]?|ka ?bp|years? ?before ?present|a ?bp", s):
        return "TIME"
    dim = {"M": 0, "L": 0, "T": 0}
    saw = False
    for k, part in enumerate(s.split("/")):
        for tok in part.split():
            m = re.fullmatch(r"([a-z0-9\-]+?)(-?\d+)?", tok)
            if not m:
                return None
            sym, e = m.group(1), (int(m.group(2)) if m.group(2) else 1)
            e = -e if k else e
            if sym in _ELEMENT:
                continue
            if _MASS.match(sym) or _MASS_BASIS.match(sym) or _AMOUNT.match(sym):
                dim["M"] += e
            elif _VOLUME.match(sym):
                dim["L"] += 3 * e
            elif _TIME.match(sym):
                dim["T"] += e
            elif _LENGTH.match(sym):
                dim["L"] += e
            else:
                return None
            saw = True
    if not saw:
        return None
    if dim["T"] < 0:
        return "RATE"
    if dim["M"] == 0 and dim["L"] == 0:
        return "TIME" if dim["T"] > 0 else "DIMLESS"
    if dim["M"] == 0 and dim["L"] == 1 and dim["T"] == 0:
        return "LENGTH"
    if dim["M"] == 1 and dim["L"] == 0 and dim["T"] == 0:
        return "MASS"
    if dim["M"] == 1 and dim["L"] == -3 and dim["T"] == 0:
        return "MASSVOL"
    return "OTHER"


def unit_compatible(printed, canonical):
    """False only when both units are understood and measure different kinds of quantity (mass vs concentration vs share ...)."""
    a = unit_class(printed)
    b = CANON_CLASS.get(canonical or "")
    if a is None or b is None:
        return True
    if a == b:
        return True
    if a == "RATE" and b == "DIMLESS":                    # a production rate per day against 'mg per g SOC'
        return True
    return False


def caption_unit(caption):
    """The unit a table caption prints for its columns: '... concentrations (in \u00b5g gOC -1) of ...' -> '\u00b5g gOC -1'. None when it states none."""
    for m in re.finditer(r"[(\[]\s*(?:in|given in|expressed in|units?\s*:)\s+([^()\[\]]{1,30})[)\]]", ws(caption), re.I):
        c = ws(m.group(1))
        if unit_class(c) is not None:
            return c
    return None


def guess_printed_unit(heading):
    """The unit a column heading prints in brackets ('DOC (mg L-1)', 'Depth [cm]'): the LAST parenthesised or bracketed unit-like token, else None.
    A single letter (a footnote marker '(a)') is no unit, except 'm'."""
    cands = re.findall(r"[(\[]([^()\[\]]{1,30})[)\]]", ws(heading))
    for c in reversed(cands):
        c = _strip_lead_in(c)
        if len(c) < 2 and c not in ("m", "%", "\u2030"):
            continue
        if unit_class(c) is not None:
            return c
    return None


def radius_m(lat, lat_half_deg, lon_half_deg):
    """Half-diagonal (m) of the rounding cell of a coordinate given to the precision of its strings."""
    return math.hypot(lat_half_deg * 111320.0, lon_half_deg * 111320.0 * math.cos(math.radians(lat)))
