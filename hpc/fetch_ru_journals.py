#!/usr/bin/env python3
"""Open-access Russian journals on their OWN websites: enumerate the articles, keep the ones that match the Russian prefilter stems, download their PDFs
into $DATA/pdf/ru so that the existing Russian chain (hpc/extract_text.py --corpus ru, hpc/ocr_ru.py, hpc/screen_fulltext.py) picks them up.
Same rules as hpc/fetch_ru.py, whose Robots / fetch_bytes / politeness code it uses: robots.txt (RFC 9309, '*' and '$') is read once per
host and obeyed; >= 2.5 s between two requests to one host; honest User-Agent with the project name and MAILTO; never a login; a CAPTCHA / bot-check page
stops the host for the run and is never retried; HTTP 401 / 403 / 404 are final; 429 and 5xx count towards a circuit breaker; a PDF must start with %PDF-
and stay under --max-mb.

Journals (registry JOURNALS below; checked with small Albedo jobs on 2026-10-13, see the 'checked' field and `python hpc/fetch_ru_journals.py probe`)
  icesnow           Лёд и Снег / Ice and Snow            ice-snow.igras.ru/jour      Elpub OJS 2.4: OAI-PMH (oai_dc) lists every article, the article page carries
                                                         citation_pdf_url                                   robots.txt: /cache/*, */search/search*, */index.php/*
  resar             Природные ресурсы Арктики и Субарктики  resar.elpub.ru/jour       same platform; the most frequent journal of the inventory that has an open site
  vestnik_geol_msu  Вестник МГУ. Серия 4. Геология        vestnik.geol.msu.ru/jour    same platform
  earthcryosphere   Криосфера Земли / Earth's Cryosphere  earthcryosphere.ru          WordPress, no OJS: /arch/ lists 208 issue pages (110 Russian, 98 English); every issue page lists
                                                         its articles with a direct PDF link; robots.txt allows everything but /wp-admin/
  not harvested (reason in the registry, written to the summary): Арктика и Антарктика (nbpublish.com answers with a CAPTCHA page, not bypassed), Горный
  информационно-аналитический бюллетень (giab-online.ru serves the issue archive as an empty page to scripts), Вестник МГУ. Серия 5 (TLS certificate of the host does not
  match), Записки Горного института (robots.txt disallows */index.php/* and */index*), Известия ТПУ (earchive.tpu.ru, robots.txt could not be read by this client), journals on
  journals.rcsi.science (the platform names GPTBot, ClaudeBot and other AI crawlers in robots.txt and the journals are largely subscription), and the journals without an own website.

Stages  python hpc/fetch_ru_journals.py <stage> [options]
  probe      robots.txt, home page, OAI Identify of every registry journal -> hpc/out/ru_journals_probe.csv (what is reachable TODAY)
  enumerate  every article of the enabled journals (OAI / archive pages) -> harvest_grey_ru/inventory_journals.csv (columns of inventory_all.csv plus file_id, inventory_match,
             journal_key, native_id, doi), harvest_grey_ru/data/inventory_journals_text.jsonl (abstract and keywords for the LLM screening), hpc/extract_doc_lists/ru_journals.csv
             (bibliographic rows for hpc/extract_tables_*.py, only for documents that are not already in the inventory)
  download   PDFs of the rows whose prefilter tier is strong (or weak, --min-tier weak, the default) -> $DATA/pdf/ru/<file_id>.pdf, log hpc/out/ru_journals_manifest.csv
             (append-only, the resume state; retryable statuses are tried again), summary hpc/out/summary_fetch_ru_journals.json
  all        enumerate + download
Document ids  doc_id = ru:<file_id>. file_id is the id of the SAME work in harvest_grey_ru/inventory_all.csv when the title (70 letters / digits), the year (+-2) and the first
surname match (typically the CyberLeninka record), so that one work is one document; otherwise jr_<journal key>_<native id>. A matched PDF gets an 'adopted' row in
hpc/out/ru_pdf_manifest.csv, which tells hpc/fetch_ru.py (and its wanted list) that the file exists.
Options  --journals a,b  --min-tier weak|strong  --limit N (articles per journal, tests)  --kz-english (also the English issue pages of Earth's Cryosphere = translations)
         --max-mb 100  --delay 2.5  --workers 4  --dry-run  --cache-days 7  --selftest
Re-runs  enumerate over some journals (--journals) or with a journal that failed keeps the earlier rows of the others; one PDF listed twice (Earth's Cryosphere: the Russian and
the English issue page of 2006 link the same file) is one document; the ids of Earth's Cryosphere end in a 6-character hash of the PDF url (two papers of one first author in one
issue share their first 44 characters); download skips every id whose manifest status is final (404, 403, not a PDF, bot check ...), tries error:* / 429 / 5xx again.
Elpub author names come as 'Е. Казакова Н.', 'Г. А. Челноков' or 'Вадим Борисович Черненко'; they are written surname first ('Казакова Е.Н.') and the match to
inventory_all.csv compares every non-initial word of the author lists (the inventory has both orders).
Run:  sbatch -J psdb_ru_journals hpc/jobs/fetch.sbatch hpc/fetch_ru_journals.py all          (CPU job; resumable)
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ru_common as C  # noqa: E402
import fetch_ru as FR  # noqa: E402

PSDB, DATA = FR.PSDB, FR.DATA
GREY = C.GREY
OUT = PSDB / "hpc" / "out"
INV_COLS = ["id", "channel", "title", "authors", "year", "doc_type", "institution", "urls", "fulltext", "channels_all", "src_ids", "access_note", "language", "journal",
            "specialty", "degree", "pages", "page_url", "file_url", "file_kind", "prefilter", "prefilter_hits", "lit_match", "paper_key",
            "file_id", "inventory_match", "journal_key", "native_id", "doi"]
MAN_COLS = FR.MANIFEST_COLS + ["journal", "native_id"]
FINAL = set(FR.FINAL) | {"no_pdf_link"}
OK = set(FR.OK)
NS = {"oai": "http://www.openarchives.org/OAI/2.0/", "dc": "http://purl.org/dc/elements/1.1/", "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/"}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
KZ = "https://earthcryosphere.ru"

JOURNALS = [
    dict(key="icesnow", platform="elpub", base="https://ice-snow.igras.ru/jour", name="Лёд и Снег", name_en="Ice and Snow", issn="2076-6734 / 2412-3765", enabled=True,
         inventory_names=("Лёд и Снег", "Лед и Снег", "Лёд и снег"), checked="2026-10-13: robots.txt 200 (Disallow /cache/*, */search/search*, */index.php/*), OAI 862 records, PDF via citation_pdf_url 200"),
    dict(key="resar", platform="elpub", base="https://resar.elpub.ru/jour", name="Природные ресурсы Арктики и Субарктики", name_en="Natural Resources of the Arctic and Subarctic",
         issn="2618-9712 / 2686-9683", enabled=True, inventory_names=("Природные ресурсы Арктики и Субарктики", "Наука и образование"),
         checked="2026-10-13: robots.txt 200 (same rules), OAI 1008 records, PDF 200 (1.7 MB)"),
    dict(key="vestnik_geol_msu", platform="elpub", base="https://vestnik.geol.msu.ru/jour", name="Вестник Московского университета. Серия 4. Геология",
         name_en="Moscow University Bulletin. Series 4. Geology", issn="0579-9406", enabled=True,
         inventory_names=("Вестник Московского университета. Серия 4. Геология",), checked="2026-10-13: robots.txt 200 (same rules), OAI 802 records"),
    dict(key="earthcryosphere", platform="wp_kz", base=KZ, name="Криосфера Земли", name_en="Earth's Cryosphere", issn="1560-7496 / 2541-9994", enabled=True,
         inventory_names=("Криосфера Земли",), checked="2026-10-13: robots.txt 200 (only /wp-admin/ disallowed), /arch/ 208 issues, article PDF 200"),
    dict(key="arktika_antarktika", platform="none", base="https://nbpublish.com", name="Арктика и Антарктика", enabled=False, inventory_names=("Арктика и Антарктика",),
         reason="nbpublish.com redirects to a CAPTCHA page (captcha.php); not bypassed. The CyberLeninka records of this journal (222) are in the inventory."),
    dict(key="miab", platform="none", base="https://giab-online.ru", name="Горный информационно-аналитический бюллетень", enabled=False,
         inventory_names=("Горный информационно-аналитический бюллетень (научно-технический журнал)",),
         reason="robots.txt allows everything, but the archive index /catalog/archives and the issue pages before 2026 answer HTTP 200 with an empty body to scripts; only the five current issues are listed."),
    dict(key="vestnik_geogr_msu", platform="none", base="https://vestnik5.geogr.msu.ru", name="Вестник Московского университета. Серия 5. География", enabled=False,
         inventory_names=("Вестник Московского университета. Серия 5. География",), reason="the TLS certificate of vestnik5.geogr.msu.ru does not match the host name; certificate checks are not switched off."),
    dict(key="zapiski_gorn_inst", platform="none", base="https://pmi.spmi.ru", name="Записки Горного института", enabled=False, inventory_names=("Записки Горного института",),
         reason="robots.txt of pmi.spmi.ru disallows */index.php/* and */index*, which covers the OAI endpoint and the article pages."),
    dict(key="tpu_bulletin", platform="none", base="https://earchive.tpu.ru", name="Известия Томского политехнического университета. Инжиниринг георесурсов", enabled=False,
         inventory_names=("Известия Томского политехнического университета. Инжиниринг георесурсов",),
         reason="earchive.tpu.ru: the robots.txt request of this client was treated as 'disallow all' (non-200 answer to the browser-like User-Agent); the journal is also on journals.rcsi.science."),
    dict(key="rcsi", platform="none", base="https://journals.rcsi.science", name="journals.rcsi.science (Nauka / RCSI platform)", enabled=False, inventory_names=(),
         reason="robots.txt names GPTBot, ClaudeBot, CCBot and other AI crawlers with Disallow: / and most journals are subscription; not used."),
    dict(key="nit_yakutia", platform="none", base="", name="Наука и техника в Якутии", enabled=False, inventory_names=("Наука и техника в Якутии",),
         reason="no own website found by web search (only CyberLeninka records in the inventory)."),
    dict(key="relief_arctic", platform="none", base="", name="Рельеф и четвертичные образования Арктики, Субарктики и Северо-Запада России", enabled=False,
         inventory_names=("Рельеф и четвертичные образования Арктики, Субарктики и Северо-Запада России",), reason="a conference collection, volumes only as PDFs on third-party pages; no index to follow."),
    dict(key="quaternary_bulletin", platform="none", base="http://www.ginras.ru", name="Бюллетень Комиссии по изучению четвертичного периода", enabled=False,
         inventory_names=("Бюллетень Комиссии по изучению четвертичного периода",),
         reason="whole-issue PDFs on ginras.ru/library/pdf (open, robots.txt allows /library/) but the library page lists no links to them; Crossref knows only issues 77 and 78 (2019, 2020)."),
]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(str(s or ""))).strip()


def strip_tags(s):
    return clean(re.sub(r"<[^>]+>", " ", s or ""))


# ------------------------------------------------------------------------------------------------ cached page fetch
class Cache:
    def __init__(self, root, days):
        self.root, self.days = Path(root), days

    def path(self, url):
        return self.root / (hashlib.sha1(url.encode("utf-8")).hexdigest()[:2]) / hashlib.sha1(url.encode("utf-8")).hexdigest()

    def get(self, url):
        p = self.path(url)
        if p.exists() and self.days >= 0 and (time.time() - p.stat().st_mtime) / 86400 <= self.days:
            return p.read_bytes()
        return None

    def put(self, url, data):
        p = self.path(url)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


CHALLENGE_TITLE = re.compile(r"<title[^>]*>[^<]*(captcha|just a moment|ddos[- ]guard|are you (a )?human|вы не робот|не робот)", re.I)


def is_challenge(text):
    """A bot-check page, as opposed to a normal page that merely carries a reCAPTCHA / SmartCaptcha script in a login or comment form (the Elpub journals do): the markers of
    hpc/fetch_ru.py AND either a small page or a challenge-like title. -> list of markers, empty when the page is normal."""
    cap = FR.looks_like_bot_check(text)
    if cap and (len(text) < 12000 or CHALLENGE_TITLE.search(text[:6000])):
        return cap
    return []


def fetch_page(url, args, accept="text/html,*/*;q=0.5", cache=None, maxb=8_000_000):
    """-> (status, text, note). Robots-checked and polite (fr.fetch_bytes); successful answers are cached on disk for --cache-days. A bot-check page stops the host for the run
    (as in hpc/fetch_ru.py): never retried, never worked around, not cached."""
    if cache is not None:
        c = cache.get(url)
        if c is not None:
            return "ok", c.decode("utf-8", "replace"), "cache"
    st, data, http, final, note = FR.fetch_bytes(url, args.delay, maxb, want_pdf=False, accept=accept)
    if st == "ok":
        text = data.decode("utf-8", "replace")
        cap = is_challenge(text)
        if cap:
            FR.host_of(url, args.delay).blocked = "bot_check"
            return "bot_check", "", "|".join(cap)[:100]
        if cache is not None:
            cache.put(url, data)
        return "ok", text, ""
    return st, "", note


# ------------------------------------------------------------------------------------------------ OAI-PMH (Elpub OJS)
def oai_records(xml_text):
    """-> (records, resumption token or ''). A record = {id, datestamp, fields: {tag: [(lang, text)]}}; deleted records are left out."""
    root = ET.fromstring(xml_text)
    out = []
    for rec in root.iter("{%s}record" % NS["oai"]):
        hdr = rec.find("oai:header", NS)
        if hdr is None or hdr.get("status") == "deleted":
            continue
        md = rec.find("oai:metadata/oai_dc:dc", NS)
        fields = collections.defaultdict(list)
        if md is not None:
            for el in md:
                fields[el.tag.split("}")[1]].append((el.get(XML_LANG, ""), clean(el.text)))
        out.append({"id": hdr.findtext("oai:identifier", "", NS), "datestamp": hdr.findtext("oai:datestamp", "", NS), "fields": fields})
    tok = root.find(".//oai:resumptionToken", NS)
    return out, (tok.text or "").strip() if tok is not None and tok.text else ""


def pick(fields, tag, lang_prefix):
    return [t for lg, t in fields.get(tag, []) if t and lg.lower().startswith(lang_prefix)]


PATRONYMIC = re.compile(r"(ович|евич|ьич|ична|овна|евна|ьевна|инична|кызы|оглы)$", re.I)


def surname_first(name):
    """The Elpub journals print three orders: 'Е. Казакова Н.' (first-name initial, surname, patronymic initial), 'Г. А. Челноков' (initials, surname) and 'Вадим Борисович Черненко'
    (given name, patronymic, surname). The inventories write the surname first ('Казакова Е.Н.', 'Черненко Вадим Борисович') and ru_common.surname_of takes the first token, which the
    shared paper key relies on. Reordered: a name with exactly one token that is not an initial; a name of two or three full words that ends in a surname (not in a patronymic).
    Any other form is returned as printed."""
    toks = C.norm_author(name).split()
    ini = [t for t in toks if re.fullmatch(r"(?:[А-ЯЁA-Z]\.)+", t)]
    rest = [t for t in toks if t not in ini]
    if ini and len(rest) == 1:
        i = toks.index(rest[0])
        return rest[0] + " " + "".join(toks[:i] + toks[i + 1:])
    if not ini and 2 <= len(toks) <= 3 and all(len(t) > 1 for t in toks) and not PATRONYMIC.search(toks[-1]) and (len(toks) == 2 or PATRONYMIC.search(toks[1])):
        return toks[-1] + " " + " ".join(toks[:-1])
    return " ".join(toks)


def oai_to_rec(j, r):
    f = r["fields"]
    m = re.search(r"article/(\d+)$", r["id"])
    if not m:
        return None
    nid = m.group(1)
    t_ru, t_en = pick(f, "title", "ru"), pick(f, "title", "en")
    title = (t_ru or t_en or [""])[0]
    title_en = (t_en or [""])[0]
    creators = pick(f, "creator", "ru") or pick(f, "creator", "en") or [t for _, t in f.get("creator", [])]
    authors = "; ".join(dict.fromkeys(surname_first(c.split(";")[0]) for c in creators if c.split(";")[0].strip()))
    desc = " ".join(dict.fromkeys(t for _, t in f.get("description", []) if t))
    subj = "; ".join(dict.fromkeys(x.strip() for _, t in f.get("subject", []) for x in t.split(";") if x.strip()))
    date = (f.get("date") or [("", "")])[0][1]
    ym = re.search(r"(1[89]\d\d|20[0-3]\d)", date or "") or re.search(r"(1[89]\d\d|20[0-3]\d)", " ".join(t for _, t in f.get("source", [])))
    ids_ = [t for _, t in f.get("identifier", [])]
    doi = next((re.search(r"10\.\d{4,9}/\S+", x).group(0).rstrip(".") for x in ids_ if re.search(r"10\.\d{4,9}/\S+", x)), "")
    galley = next((re.search(r"/article/view/(\d+)/(\d+)$", t) for _, t in f.get("relation", []) if re.search(r"/article/view/\d+/\d+$", t)), None)
    lang = ((f.get("language") or [("", "ru")])[0][1] or "ru").lower()
    return {"journal_key": j["key"], "native": nid, "title": title, "title_en": title_en, "authors": authors, "year": int(ym.group(1)) if ym else None,
            "language": {"rus": "ru", "eng": "en"}.get(lang, lang[:5]), "abstract": desc, "keywords": subj, "doi": doi,
            "page_url": f"{j['base']}/article/view/{nid}",
            "pdf_url": f"{j['base']}/article/download/{galley.group(1)}/{galley.group(2)}" if galley else "",          # the galley named in dc:relation; else resolve_pdf() reads the article page
            "pages": "", "source_line": " | ".join(t for _, t in f.get("source", []))[:200]}


def enumerate_elpub(j, args, cache):
    url = f"{j['base']}/oai?verb=ListRecords&metadataPrefix=oai_dc"
    recs, pages = [], 0
    while url:
        st, text, note = fetch_page(url, args, "text/xml,application/xml,*/*;q=0.5", cache, 20_000_000)
        if st != "ok":
            raise RuntimeError(f"OAI page {pages + 1} of {j['key']}: {st} {note}")
        got, tok = oai_records(text)
        pages += 1
        recs += [x for x in (oai_to_rec(j, g) for g in got) if x]
        url = f"{j['base']}/oai?verb=ListRecords&resumptionToken={urllib.parse.quote(tok)}" if tok else ""
        if args.limit and len(recs) >= args.limit:
            recs = recs[:args.limit]
            break
    return recs, {"oai_pages": pages}


# ------------------------------------------------------------------------------------------------ Earth's Cryosphere (WordPress)
def kz_issue_urls(arch_html, english):
    urls = sorted(set(re.findall(r'href="https?://earthcryosphere\.ru/arch/([^"#?/]+)/?"', arch_html)))
    keep = []
    for slug in urls:
        is_en = slug.lower().startswith("eng")
        if is_en and not english:
            continue
        if re.search(r"\d{4}", slug):
            keep.append(slug)
    return keep


def kz_parse_issue(slug, page_html):
    """Articles of one issue page of earthcryosphere.ru. Every article is an <li> with a direct PDF link (whole-issue PDFs sit outside the list items and are not
    articles). Three page variants have been seen (2026-10-13):
      2017-type   <strong><a href=PDF><img></a>Authors</strong> Title <br> DOI: ... | <a href=child>данные статьи</a>          (abstract only on the child page)
      2005-type   <strong>Authors</strong> Title with the PDF icon inside the text <br> <span class=collapseomatic>АННОТАЦИЯ</span><div class=collapseomatic_content>...
      English     <strong><a href=PDF><img></a></strong> <a href=child><strong>Authors</strong> Title</a> <br> ... <div class=collapseomatic_content>Abstract ...
    -> [{native, title, authors, year, doi, pdf_url, page_url, abstract, language, ...}]"""
    y = re.search(r"(19|20)\d\d", slug)
    year = int(y.group(0)) if y else None
    english = slug.lower().startswith("eng")
    out = []
    for li in re.findall(r"<li[^>]*>(.*?)</li>", page_html, re.S | re.I):
        m_pdf = re.search(r'href="([^"]+\.pdf)"', li, re.I)
        if not m_pdf:
            continue
        pdf = urllib.parse.urljoin(KZ + "/", re.sub(r"^(https?://[^/]+)//", r"\1/", m_pdf.group(1)))
        abstract = ""
        m_abs = re.search(r'<div[^>]*class="collapseomatic_content[^"]*"[^>]*>(.*?)</div>', li, re.S)
        if m_abs:
            abstract = strip_tags(m_abs.group(1))
            li = li[:m_abs.start()] + li[m_abs.end():]
        li = re.sub(r'<span[^>]*class="collapseomatic[^"]*"[^>]*>.*?</span>', " ", li, flags=re.S)       # the 'Abstract' / 'АННОТАЦИЯ' toggle
        li2 = re.sub(r"<a\b[^>]*>\s*(?:<img\b[^>]*>\s*)+</a>", " ", li, flags=re.S)                       # PDF icons
        authors, rest = "", li2
        strongs = list(re.finditer(r"<strong[^>]*>(.*?)</strong>", li2, re.S))
        k = next((i for i, m in enumerate(strongs) if strip_tags(m.group(1))), None)
        if k is not None:
            parts, end = [strip_tags(strongs[k].group(1))], strongs[k].end()
            for m in strongs[k + 1:]:             # 2004-type: <strong>Мельников В.П.,</strong><span><strong> Смульский И.И.</strong> Title - one author list in two elements
                if strip_tags(li2[end:m.start()]):
                    break
                parts.append(strip_tags(m.group(1)))
                end = m.end()
            authors, rest = " ".join(parts), li2[end:]
        title = strip_tags(re.split(r"<br\s*/?>", rest, maxsplit=1)[0])
        text = strip_tags(li2)
        doi = (re.search(r"DOI:\s*(10\.[^\s<|]+)", text) or [None, ""])[1]
        children = [c for c in re.findall(r'href="(https?://earthcryosphere\.ru/arch/[^"]+/[^"/]+/)"', li) if not c.rstrip("/").endswith(slug)]
        if not title or len(title) < 8:
            continue
        stem = re.sub(r"\.pdf$", "", pdf.rsplit("/", 1)[-1], flags=re.I)
        out.append({"native": C.sanitize_id(f"{slug}_{stem}", 44) + "_" + C.short_hash(pdf, 6), "title": title, "authors": "; ".join(C.norm_author(a) for a in C.split_authors(authors) if C.norm_author(a)),
                    "year": year, "doi": doi, "pdf_url": pdf, "page_url": children[0] if children else f"{KZ}/arch/{slug}/", "abstract": abstract, "keywords": "",
                    "language": "en" if english else "ru", "pages": "", "title_en": title if english else ""})
    return out


def enumerate_kz(j, args, cache):
    st, arch, note = fetch_page(f"{KZ}/arch/", args, cache=cache)
    if st != "ok":
        raise RuntimeError(f"/arch/ of earthcryosphere.ru: {st} {note}")
    slugs = kz_issue_urls(arch, args.kz_english)
    linked = set(slugs)
    slugs += [f"{y}_{n}" for y in range(1997, 2004) for n in range(1, 7) if f"{y}_{n}" not in linked]        # not linked from /arch/, but the pages exist (1999_1 answered 200)
    recs, stats, failed = [], {"issue_pages": 0, "issue_pages_failed": 0, "issue_pages_without_articles": 0}, {}
    for slug in slugs:
        st, page, note = fetch_page(f"{KZ}/arch/{slug}/", args, cache=cache)
        if st != "ok":
            stats["issue_pages_failed"] += 1
            failed[slug] = st
            continue
        stats["issue_pages"] += 1
        if "pdf" not in page.lower():
            stats["issue_pages_without_articles"] += 1
        for r in kz_parse_issue(slug, page):
            r.update({"journal_key": j["key"]})
            recs.append(r)
        if args.limit and len(recs) >= args.limit:
            recs = recs[:args.limit]
            break
    stats["issues_listed"] = len(slugs)
    stats["failed_slugs"] = dict(list(failed.items())[:70])
    return recs, stats


# ------------------------------------------------------------------------------------------------ matching, selection
def load_inventory(path):
    idx = collections.defaultdict(list)
    rows = C.read_csv(path) if Path(path).exists() else []
    for r in rows:
        tk = C.title_key(r["title"])
        if len(tk) >= 25:
            idx[tk[:25]].append((tk, r))
    return idx, len(rows)


def name_tokens(authors):
    """Every word of an author list that is not an initial, compacted: the inventory writes 'Дроздов Александр Викторович' and 'Елена Александровна Данченко' alike, so the first
    token is not always the surname; one shared word (with ru_common.same_surname's 4-letter rule) plus the same title key and a year within 2 identifies the work."""
    out = set()
    for a in C.split_authors(authors):
        for t in C.norm_author(a).split():
            if len(t) > 1 and not re.fullmatch(r"(?:[А-ЯЁA-Z]\.)+", t):
                out.add(C.compact(t))
    return {t for t in out if len(t) >= 3}


def match_inventory(idx, rec):
    tk = C.title_key(rec["title"])
    if len(tk) < 25:
        return None
    fa = name_tokens(rec["authors"])
    for other, r in idx.get(tk[:25], []):
        k = min(len(tk), len(other), 70)
        if tk[:k] != other[:k] or r["doc_type"] != "article":
            continue
        try:
            yr = int(r["year"]) if r["year"] else None
        except ValueError:
            yr = None
        if rec["year"] and yr and abs(rec["year"] - yr) > 2:
            continue
        a2 = name_tokens(r["authors"])
        if not fa or not a2 or any(C.same_surname(x, y) for x in fa for y in a2):
            return r["id"]
    return None


def classify(rec):
    text = " ".join(x for x in (rec["title"], rec.get("title_en", "")) if x)
    abstract = " ".join(x for x in (rec.get("abstract", ""), rec.get("keywords", "")) if x)
    return C.prefilter(text, abstract)


def tier_ok(tier, min_tier):
    return tier == "strong" or (tier == "weak" and min_tier == "weak")


# ------------------------------------------------------------------------------------------------ stages
def journals_selected(args):
    keys = set(args.journals.split(",")) if args.journals else None
    return [j for j in JOURNALS if (keys is None and j["enabled"]) or (keys is not None and j["key"] in keys)]


def stage_probe(args):
    rows = []
    FR.SESSION.headers.update({"Accept-Language": "ru,en;q=0.8"})
    for j in JOURNALS:
        row = {"journal_key": j["key"], "name": j["name"], "platform": j["platform"], "base": j["base"], "enabled": int(j["enabled"]), "reason_not_harvested": j.get("reason", ""),
               "checked_note": j.get("checked", "")}
        if j["base"]:
            host = FR.host_of(j["base"], args.delay)
            rb = FR.get_robots(j["base"] + "/", host)
            row["robots_reachable"] = int(not rb.disallow_all)
            row["robots_allows_root"] = int(rb.can_fetch(j["base"] + "/"))
            st, text, note = fetch_page(j["base"] + ("/" if j["platform"] != "elpub" else ""), args)
            row["home_status"] = st
            row["home_title"] = strip_tags(re.search(r"<title[^>]*>(.*?)</title>", text, re.S).group(1))[:100] if st == "ok" and re.search(r"<title", text) else note
            row["bot_check"] = note if st == "bot_check" else ""
            if j["platform"] == "elpub":
                st, text, note = fetch_page(f"{j['base']}/oai?verb=Identify", args, "text/xml,*/*;q=0.5")
                row["oai_identify"] = st
                if st == "ok":
                    row["oai_repository"] = (re.search(r"<repositoryName>(.*?)</repositoryName>", text) or [None, ""])[1]
                    row["oai_earliest"] = (re.search(r"<earliestDatestamp>(.*?)</earliestDatestamp>", text) or [None, ""])[1]
                    st2, t2, _ = fetch_page(f"{j['base']}/oai?verb=ListRecords&metadataPrefix=oai_dc", args, "text/xml,*/*;q=0.5", maxb=20_000_000)
                    row["oai_records"] = (re.search(r'completeListSize="(\d+)"', t2) or [None, ""])[1] if st2 == "ok" else st2
            elif j["platform"] == "wp_kz":
                st, text, note = fetch_page(f"{KZ}/arch/", args)
                row["archive_issue_pages"] = len(kz_issue_urls(text, True)) if st == "ok" else st
        rows.append(row)
        log("probe", j["key"], {k: row.get(k) for k in ("robots_reachable", "home_status", "oai_identify", "oai_records", "archive_issue_pages", "bot_check")})
    cols = ["journal_key", "name", "platform", "base", "enabled", "robots_reachable", "robots_allows_root", "home_status", "home_title", "bot_check", "oai_identify",
            "oai_repository", "oai_earliest", "oai_records", "archive_issue_pages", "reason_not_harvested", "checked_note"]
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "ru_journals_probe.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    log("wrote", OUT / "ru_journals_probe.csv")


def stage_enumerate(args):
    cache = Cache(DATA / "ru_journals_cache", args.cache_days)
    inv_idx, n_inv = load_inventory(Path(args.inventory))
    all_rows, side, doc_rows, per = [], [], [], {}
    for j in journals_selected(args):
        t0 = time.time()
        try:
            recs, stats = (enumerate_elpub if j["platform"] == "elpub" else enumerate_kz if j["platform"] == "wp_kz" else None)(j, args, cache)
        except Exception as e:                                       # noqa: BLE001  (one journal must not stop the others)
            per[j["key"]] = {"error": f"{type(e).__name__}: {e}"[:300]}
            log("ENUMERATE FAILED", j["key"], per[j["key"]])
            continue
        tiers, matched, dup_url = collections.Counter(), 0, 0
        seen, seen_url = set(), {}
        for r in recs:
            own = f"jr_{j['key']}_{C.sanitize_id(r['native'], 60)}"
            if own in seen:
                continue
            if r["pdf_url"] and r["pdf_url"] in seen_url:        # one PDF listed twice (the Russian and the English issue page of 2006 link the same file): one document
                dup_url += 1
                kept = seen_url[r["pdf_url"]]
                if r["language"] == "en" and not kept["title_en"]:
                    kept["title_en"] = r["title"]
                continue
            tier, hits = classify(r)
            tiers[tier] += 1
            seen.add(own)
            m = match_inventory(inv_idx, r)
            matched += bool(m)
            fid = m or own
            fa = C.surname_of((C.split_authors(r["authors"]) or [""])[0])
            row = {"id": own, "channel": "journal_site", "title": r["title"], "authors": r["authors"], "year": r["year"] or "", "doc_type": "article", "institution": "",
                   "urls": " | ".join(x for x in (r["page_url"], r["pdf_url"]) if x), "fulltext": "open PDF", "channels_all": "journal_site", "src_ids": f"journal_site:{j['key']}:{r['native']}",
                   "access_note": f"the journal's own site {j['base']}; robots.txt obeyed by hpc/fetch_ru_journals.py", "language": r["language"], "journal": j["name"], "specialty": "",
                   "degree": "", "pages": r.get("pages", ""), "page_url": r["page_url"], "file_url": r["pdf_url"], "file_kind": "article", "prefilter": tier,
                   "prefilter_hits": ";".join(hits), "lit_match": "", "paper_key": C.paper_key(fa, r["year"], r["title"]), "file_id": fid, "inventory_match": m or "",
                   "journal_key": j["key"], "native_id": r["native"], "doi": r["doi"]}
            all_rows.append(row)
            side.append({"id": own, "file_id": fid, "title": r["title"], "title_en": r.get("title_en", ""), "authors": r["authors"], "year": r["year"], "doc_type": "article",
                         "journal": j["name"], "abstract": r.get("abstract", "")[:3000], "keywords": r.get("keywords", ""), "route": ""})
            if r["pdf_url"]:
                seen_url[r["pdf_url"]] = side[-1]
            if tier != "none" and not m:
                doc_rows.append([f"ru:{own}", "ru", own, r["doi"], r["title"], r["authors"], r["year"] or "", j["name"], r["language"], "article", "", ""])
        per[j["key"]] = {"records": len(recs), "unique": len(seen), "same_pdf_listed_twice": dup_url, "prefilter": dict(tiers), "matched_to_inventory_all": matched,
                         "seconds": round(time.time() - t0), **stats}
        log("enumerated", j["key"], per[j["key"]])
    GREY.mkdir(parents=True, exist_ok=True)
    (GREY / "data").mkdir(parents=True, exist_ok=True)
    # a run over some journals (--journals) or with a journal that failed must not delete the rows of the others: keep the earlier rows of every journal not enumerated now
    ok_keys = {k for k, v in per.items() if "error" not in v}
    kept = collections.Counter()
    inv_path, side_path, dl_path = GREY / "inventory_journals.csv", GREY / "data" / "inventory_journals_text.jsonl", PSDB / "hpc" / "extract_doc_lists" / "ru_journals.csv"
    if inv_path.exists():
        old_rows = [r for r in C.read_csv(inv_path) if r["journal_key"] not in ok_keys]
        kept_ids = {r["id"] for r in old_rows}
        for r in old_rows:
            kept[r["journal_key"]] += 1
        old_side = [json.loads(x) for x in side_path.read_text(encoding="utf-8").splitlines() if x.strip()] if side_path.exists() else []
        side = [x for x in old_side if x["id"] in kept_ids] + side
        if dl_path.exists():
            doc_rows = [[r[c] for c in ("doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty")]
                        for r in C.read_csv(dl_path) if r["doc_id"][3:] in kept_ids] + doc_rows
        all_rows = old_rows + all_rows
    if all_rows:
        with open(GREY / "inventory_journals.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=INV_COLS, extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(all_rows)
        with open(GREY / "data" / "inventory_journals_text.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for s in side:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        dl = dl_path.parent
        dl.mkdir(parents=True, exist_ok=True)
        with open(dl_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty"])
            w.writerows(doc_rows)
    summary = {"stage": "enumerate", "finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "inventory_all_rows_read": n_inv, "per_journal": per,
               "not_harvested": {j["key"]: j["reason"] for j in JOURNALS if not j["enabled"]},
               "kept_from_earlier_runs": dict(kept), "rows_total": len(all_rows), "rows_prefilter_pass": sum(1 for r in all_rows if r["prefilter"] != "none"),
               "rows_matched_to_inventory_all": sum(1 for r in all_rows if r["inventory_match"])}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary_enumerate_ru_journals.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("rows_total", "rows_prefilter_pass", "rows_matched_to_inventory_all", "per_journal")}, ensure_ascii=False))


def resolve_pdf(row, args, cache):
    """The PDF url of an Elpub article: citation_pdf_url of the article page (else the first article/download/<id>/<galley> link)."""
    if row["file_url"]:
        return row["file_url"], ""
    st, text, note = fetch_page(row["page_url"], args, cache=cache)
    if st != "ok":
        return "", st
    m = re.search(r'<meta name="citation_pdf_url" content="([^"]+)"', text) or re.search(r'href="([^"]*article/download/\d+/\d+)"', text)
    return (urllib.parse.urljoin(row["page_url"], html.unescape(m.group(1))) if m else ""), "" if m else "no_pdf_link"


def process(row, args, dirs, cache):
    fid = row["file_id"]
    base = {"doc_id": f"ru:{fid}", "id": fid, "channel": "journal_site", "kind": "article", "route": "pdf", "url": row["file_url"] or row["page_url"], "journal": row["journal_key"],
            "native_id": row["native_id"]}
    dest = dirs["pdf"] / f"{fid}.pdf"
    if dest.exists() and dest.stat().st_size > 1000 and dest.read_bytes()[:5] == b"%PDF-":
        return {**base, "status": "already_on_disk", "bytes": dest.stat().st_size, "sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}
    url, why = resolve_pdf(row, args, cache)
    if not url:
        return {**base, "status": why or "no_pdf_link", "note": "the article page names no PDF galley (no full text on the site)" if why in ("", "no_pdf_link") else f"article page not fetched: {why}"}
    base["url"] = url
    st, data, http, final, note = FR.fetch_bytes(url, args.delay, int(args.max_mb * 1e6))
    if st == "not_pdf" and row["file_url"] and row["page_url"] and row["page_url"] != row["file_url"]:
        # the galley named in the OAI record may be the HTML one: the article page says which download is the PDF (citation_pdf_url)
        url2, _ = resolve_pdf({**row, "file_url": ""}, args, cache)
        if url2 and url2 != url:
            base["url"] = url = url2
            st, data, http, final, note = FR.fetch_bytes(url, args.delay, int(args.max_mb * 1e6))
    if st != "ok":
        return {**base, "status": st, "http": http, "final_url": final, "note": note}
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return {**base, "status": "ok", "http": http, "final_url": final, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def safe_process(row, args, dirs, cache):
    try:
        return process(row, args, dirs, cache)
    except Exception as e:                                           # noqa: BLE001  (one broken record must not stop a long job)
        return {"doc_id": f"ru:{row['file_id']}", "id": row["file_id"], "channel": "journal_site", "kind": "article", "route": "pdf", "status": f"error:{type(e).__name__}",
                "url": row["page_url"], "note": str(e)[:150], "journal": row["journal_key"], "native_id": row["native_id"]}


def adopt_into_ru_manifest(rows):
    """'adopted' rows in hpc/out/ru_pdf_manifest.csv for PDFs placed under an id of inventory_all.csv: fetch_ru.py and its wanted list then skip those ids."""
    path = OUT / "ru_pdf_manifest.csv"
    have = {m["id"] for m in C.read_csv(path) if m.get("status") in OK} if path.exists() else set()
    new = path.exists()
    n = 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FR.MANIFEST_COLS, extrasaction="ignore", lineterminator="\n")
        if not new:
            w.writeheader()
        for r in rows:
            if r["id"] in have:
                continue
            w.writerow({**r, "channel": "journal_site", "route": "adopt", "status": "adopted", "note": f"PDF from the journal's own site ({r.get('journal')}), hpc/fetch_ru_journals.py; "
                        f"same work as inventory_all.csv id {r['id']}"})
            n += 1
    return n


def stage_download(args):
    inv_path = GREY / "inventory_journals.csv"
    if not inv_path.exists():
        sys.exit(f"{inv_path} not found: run the 'enumerate' stage first")
    rows = [r for r in C.read_csv(inv_path) if tier_ok(r["prefilter"], args.min_tier)]
    keys = set(args.journals.split(",")) if args.journals else None
    if keys:
        rows = [r for r in rows if r["journal_key"] in keys]
    man_path = OUT / "ru_journals_manifest.csv"
    prior = C.read_csv(man_path) if man_path.exists() else []
    final_prior = {m["id"]: m["status"] for m in prior if m["status"] in FINAL}
    todo, seen = [], set()
    for r in rows:
        if r["file_id"] in seen:
            continue
        seen.add(r["file_id"])
        if r["file_id"] in final_prior:
            continue
        todo.append(r)
    if args.limit:
        todo = todo[:args.limit]
    byhost = collections.defaultdict(list)
    for r in todo:
        byhost[urllib.parse.urlparse(r["file_url"] or r["page_url"]).netloc].append(r)
    import itertools
    order = [x for tup in itertools.zip_longest(*byhost.values()) for x in tup if x is not None]
    log(f"{len(rows)} rows pass the prefilter ({args.min_tier}+); {len(todo)} to process now; hosts {{{', '.join(f'{k}: {len(v)}' for k, v in byhost.items())}}}")
    if args.dry_run:
        for r in order[:30]:
            print(r["file_id"], r["journal_key"], r["prefilter"], (r["file_url"] or r["page_url"])[:100])
        return
    dirs = {"pdf": DATA / "pdf" / "ru"}
    cache = Cache(DATA / "ru_journals_cache", args.cache_days)
    stats = collections.Counter()
    new = not man_path.exists()
    OUT.mkdir(parents=True, exist_ok=True)
    done_rows = []
    with open(man_path, "a", newline="", encoding="utf-8") as mf, ThreadPoolExecutor(max_workers=args.workers) as ex:
        w = csv.DictWriter(mf, fieldnames=MAN_COLS, extrasaction="ignore", lineterminator="\n")
        if new:
            w.writeheader()
        futs = {ex.submit(safe_process, r, args, dirs, cache): r for r in order}
        n = 0
        for fut in as_completed(futs):
            res = fut.result()
            res["utc"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            w.writerow(res)
            stats[res["status"]] += 1
            n += 1
            r = futs[fut]
            if res["status"] in OK and r["inventory_match"]:
                done_rows.append({**res, "id": r["file_id"]})
            if n % 25 == 0:
                mf.flush()
                log(n, dict(stats))
        mf.flush()
    adopted = adopt_into_ru_manifest(done_rows)
    summary = {"stage": "download", "finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "rows_passing_prefilter": len(rows), "processed": len(order), "by_status": dict(stats),
               "adopted_rows_written_to_ru_pdf_manifest": adopted, "hosts_stopped_this_run": {h.name: h.blocked for h in FR.HOSTS.values() if h.blocked},
               "pdf_dir": str(dirs["pdf"]), "options": {k: v for k, v in vars(args).items() if k in ("min_tier", "limit", "max_mb", "delay", "workers", "journals")}}
    (OUT / "summary_fetch_ru_journals.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


# ------------------------------------------------------------------------------------------------------ self test
OAI_SAMPLE = """<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords>
<record><header><identifier>oai:oai.x.elpub.ru:article/592</identifier><datestamp>2026-02-26T14:30:02Z</datestamp><setSpec>jour:geol</setSpec></header><metadata>
<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xml="http://www.w3.org/XML/1998/namespace">
<dc:title xml:lang="en-US">Ground ice in the Yana lowland</dc:title><dc:title xml:lang="ru-RU">Подземные льды Яно-Индигирской низменности</dc:title>
<dc:creator xml:lang="ru-RU">Е. Казакова Н.; Институт мерзлотоведения СО РАН</dc:creator><dc:subject xml:lang="ru-RU">подземные льды;мерзлота</dc:subject>
<dc:description xml:lang="ru-RU">Изучены льдистость и изотопный состав.</dc:description><dc:date>2024-12-26</dc:date><dc:identifier>https://x.elpub.ru/jour/article/view/592</dc:identifier>
<dc:identifier>10.31242/2618-9712-2024-29-4-527-534</dc:identifier><dc:relation>https://x.elpub.ru/jour/article/view/592/466</dc:relation><dc:language>rus</dc:language></oai_dc:dc></metadata></record>
<record><header status="deleted"><identifier>oai:oai.x.elpub.ru:article/593</identifier><datestamp>2026-02-26T14:30:02Z</datestamp></header></record>
<resumptionToken completeListSize="2" cursor="0">tok123</resumptionToken></ListRecords></OAI-PMH>"""
KZ_SAMPLE = """<ul><li><span><strong><a title="pdf" href="https://earthcryosphere.ru//archive/2017_4/01.Alekseeva_4_2017.pdf"><img src="x.png" alt="скачать"/></a>Алексеева О.И.</strong> Инженерно-геокриологическая тематика
в исследованиях якутских ученых-мерзлотоведов</span><br /><span>DOI: 10.21782/KZ1560-7496-2017-4(3-11)<b class="doi"> | <a href="https://earthcryosphere.ru/arch/2017-4/Alekseeva_2017-4/">данные статьи</a></b></span></li>
<li>no pdf here</li></ul>"""
KZ_SAMPLE_B = """<ul><li><strong>Брушков А.В., Кондратьев В.Г.</strong> Подземные льды Центральной Якутии и методы их изучения <a title="pdf" href="https://earthcryosphere.ru//archive/2005_1/03.Brushkov_1_2005.pdf"><img src="x.png"/></a> <br/><span><span class="collapseomatic" title="АННОТАЦИЯ" id="target-id3">АННОТАЦИЯ</span><div id="target-id3" class="collapseomatic_content ">Рассмотрены повторно-жильные льды и их изотопный состав.</div></span></li>
<li><strong>Автор А.А.</strong> Статья без файла <br/></li></ul>"""
KZ_SAMPLE_D = """<ul><li><strong><a href="https://earthcryosphere.ru//archive/2004_1/2004_1_3-14.pdf"><img decoding="async" src="x.png" alt="" /></a><span style="font-size: 14px;">Мельников В.П.,</span></strong><span style="font-size: 14px;"><strong> Смульский И.И.</strong> Астрономические факторы воздействия на криосферу Земли и проблемы их исследования<br />
</span><span><span class="collapseomatic " id="id8552" title="АННОТАЦИЯ">АННОТАЦИЯ</span><div id="target-id8552" class="collapseomatic_content ">Рассматривается астрономическая теория ледниковых периодов.</div></span></li></ul>"""
KZ_SAMPLE_C = """<ul><li><strong><span><a title="download full text pdf" href="https://earthcryosphere.ru//archive/eng2025_1/01.Smith_1_2025.pdf"><img src="x.png"/></a></span></strong><span><a href="https://earthcryosphere.ru/arch/eng2025-1/Smith_2025-1/"><strong>Smith J.A., Ivanov P.</strong> Ice wedges in Siberia: a review</a></span><br/><span><span class="collapseomatic" title="Abstract">Abstract</span><div class="collapseomatic_content ">Ground ice in Siberia is reviewed.</div></span></li></ul>"""


def selftest():
    bad = []
    recs, tok = oai_records(OAI_SAMPLE)
    if len(recs) != 1 or tok != "tok123":
        bad.append(("oai", len(recs), tok))
    j = {"key": "x", "base": "https://x.elpub.ru/jour"}
    r = oai_to_rec(j, recs[0])
    if not r or r["native"] != "592" or r["year"] != 2024 or r["doi"] != "10.31242/2618-9712-2024-29-4-527-534" or r["authors"] != "Казакова Е.Н."  \
            or r["page_url"] != "https://x.elpub.ru/jour/article/view/592" or r["title"] != "Подземные льды Яно-Индигирской низменности":
        bad.append(("oai_to_rec", r))
    if classify(r)[0] != "strong":
        bad.append(("prefilter", classify(r)))
    k = kz_parse_issue("2017-4", KZ_SAMPLE)
    if len(k) != 1 or k[0]["pdf_url"] != "https://earthcryosphere.ru/archive/2017_4/01.Alekseeva_4_2017.pdf" or k[0]["doi"] != "10.21782/KZ1560-7496-2017-4(3-11)" or \
            k[0]["authors"] != "Алексеева О.И." or not k[0]["title"].startswith("Инженерно-геокриологическая") or k[0]["year"] != 2017:
        bad.append(("kz_parse_issue", k))
    if r["pdf_url"] != "https://x.elpub.ru/jour/article/download/592/466" or r["language"] != "ru":
        bad.append(("oai pdf_url/language", r["pdf_url"], r["language"]))
    kb = kz_parse_issue("2005-1", KZ_SAMPLE_B)
    if len(kb) != 1 or kb[0]["pdf_url"] != "https://earthcryosphere.ru/archive/2005_1/03.Brushkov_1_2005.pdf" or kb[0]["authors"] != "Брушков А.В.; Кондратьев В.Г." or             kb[0]["title"] != "Подземные льды Центральной Якутии и методы их изучения" or not kb[0]["abstract"].startswith("Рассмотрены повторно-жильные") or kb[0]["year"] != 2005:
        bad.append(("kz_parse_issue 2005-type", kb))
    kd = kz_parse_issue("2004-1", KZ_SAMPLE_D)
    if len(kd) != 1 or kd[0]["authors"] != "Мельников В.П.; Смульский И.И." or not kd[0]["title"].startswith("Астрономические факторы") or kd[0]["title"].endswith("<br") or kd[0]["year"] != 2004:
        bad.append(("kz_parse_issue 2004-type", kd))
    names = ("Е. Казакова Н.", "Т. Папина С.", "Ю. Е. Штоль", "Иванов И.И.", "Smith J. A.", "Вадим Борисович Черненко", "Алексей Иванов", "Иванов Иван Иванович")
    if [surname_first(x) for x in names] != ["Казакова Е.Н.", "Папина Т.С.", "Штоль Ю.Е.", "Иванов И.И.", "Smith J.A.", "Черненко Вадим Борисович", "Иванов Алексей", "Иванов Иван Иванович"]:
        bad.append(("surname_first", [surname_first(x) for x in names]))
    kc = kz_parse_issue("eng2025-1", KZ_SAMPLE_C)
    if len(kc) != 1 or kc[0]["language"] != "en" or kc[0]["title"] != "Ice wedges in Siberia: a review" or kc[0]["page_url"] != "https://earthcryosphere.ru/arch/eng2025-1/Smith_2025-1/" or             kc[0]["abstract"] != "Ground ice in Siberia is reviewed." or kc[0]["year"] != 2025 or not kc[0]["authors"].startswith("Smith"):
        bad.append(("kz_parse_issue English", kc))
    if kz_issue_urls('<a href="https://earthcryosphere.ru/arch/2017-4/">x</a><a href="http://earthcryosphere.ru/arch/2026-4">y</a><a href="https://earthcryosphere.ru/arch/eng2025-1/">z</a>'
                     '<a href="https://earthcryosphere.ru/arch/#1997">w</a>', False) != ["2017-4", "2026-4"]:
        bad.append(("kz_issue_urls", kz_issue_urls('<a href="https://earthcryosphere.ru/arch/2017-4/">', False)))
    big = "<html><head><title>Журнал</title><script src='https://www.google.com/recaptcha/api.js'></script></head><body>" + "<p>статья</p>" * 1500 + "</body></html>"
    small = "<html><head><title>Проверка</title></head><body>Please complete the CAPTCHA to continue (hCaptcha)</body></html>"
    if is_challenge(big) or not is_challenge(small):
        bad.append(("is_challenge", is_challenge(big), is_challenge(small)))
    idx = collections.defaultdict(list)
    tk = C.title_key("Инженерно-геокриологическая тематика в исследованиях якутских ученых-мерзлотоведов")
    idx[tk[:25]].append((tk, {"id": "cl_abc", "doc_type": "article", "year": "2017", "authors": "Алексеева Олга Ивановна", "title": "x"}))
    if match_inventory(idx, {"title": "Инженерно-геокриологическая тематика в исследованиях якутских ученых-мерзлотоведов", "year": 2017, "authors": "Алексеева О.И."}) != "cl_abc":
        bad.append(("match_inventory", None))
    if match_inventory(idx, {"title": "Инженерно-геокриологическая тематика в исследованиях якутских ученых-мерзлотоведов", "year": 2005, "authors": "Алексеева О.И."}):
        bad.append(("match_inventory year", None))
    print("selftest:", "OK" if not bad else f"{len(bad)} FAILED {bad}")
    return not bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", nargs="?", default="all", choices=("probe", "enumerate", "download", "all"))
    ap.add_argument("--journals", default="", help="comma list of registry keys (default: every enabled journal)")
    ap.add_argument("--min-tier", default="weak", choices=("weak", "strong"))
    ap.add_argument("--limit", type=int, default=0, help="articles per journal (enumerate) or documents (download): tests")
    ap.add_argument("--kz-english", action="store_true", help="also the English issue pages of Earth's Cryosphere (translations of the Russian articles)")
    ap.add_argument("--inventory", default=str(GREY / "inventory_all.csv"))
    ap.add_argument("--max-mb", type=float, default=100.0)
    ap.add_argument("--delay", type=float, default=2.5)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--cache-days", type=float, default=7.0, help="reuse fetched listing pages for this many days")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(0 if selftest() else 1)
    if args.stage == "probe":
        stage_probe(args)
        return
    if args.stage in ("enumerate", "all"):
        stage_enumerate(args)
    if args.stage in ("download", "all"):
        stage_download(args)


if __name__ == "__main__":
    main()
