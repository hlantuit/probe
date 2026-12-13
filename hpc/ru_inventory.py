"""One de-duplicated inventory of the Russian/Soviet grey literature -> harvest_grey_ru/inventory_all.csv.

Reads what the earlier harvest left in harvest_grey_ru/data (symlinked to scratch on Albedo):
  cyberleninka_raw.jsonl, dissercat_list.csv + dissercat_list2.csv, rsl_raw.jsonl, councils_igras.jsonl,
  councils_mpi.jsonl, msu_dissovet_candidates.csv, archive_org_raw.jsonl + archive_org_dtic.jsonl, rgf_reports.csv
(rsl_raw and rgf_reports are used when present; a missing file is reported, never an error).
Standard library only. run it as a CPU job,
    sbatch -J psdb_ru_inventory hpc/jobs/fetch.sbatch hpc/ru_inventory.py

Columns (the first nine are the ones asked for; the rest help the later steps)
  id, channel, title, authors, year, doc_type, institution, urls, fulltext,
  channels_all, src_ids, access_note, language, journal, specialty, degree, pages,
  page_url, file_url, file_kind, prefilter, prefilter_hits, lit_match, paper_key
id        primary-channel native id (igras_4613, msu_2171, cl_<hash>, rsl_<RSL id>, dc_<hash>, rgf_<no>, ia_<identifier>)
            = the stem of the PDF and text files ($DATA/pdf/ru/<id>.pdf) and the screening doc_id 'ru:<id>'
channel   primary channel (priority igras > mpi > msu > cyberleninka > archive_org > rsl > dissercat > rgf);
            channels_all lists every channel the work was found in
doc_type  dissertation | autoreferat | article | monograph | report (a thesis found as thesis AND autoreferat is 'dissertation')
fulltext  open PDF | autoreferat only | paywalled | unknown   (best over the channels; access_note says why)
prefilter strong | weak | none from the Russian/English stems of ru_common.py; prefilter_hits names the stems
lit_match inventory_id of harvest_literature/inventory.csv when the same work (title60 + year) is already there
Side files: data/inventory_text.jsonl (abstract / snippets for the LLM), summary_ru_inventory.json (counts, dedup stats and
a random AUDIT sample of titles the prefilter rejected, so a human can check for misses), and hpc/extract_doc_lists/ru.csv (title,
authors, year, document type of the prefilter-passed records, in the format the table extraction reads: doc_id ru:<id>, corpus ru).
De-duplication: same normalised title prefix (70 letters/digits), compatible first-author surname (4-letter prefix, so the
genitive 'Чижовой' meets 'Чижова'), years within 2, never two records of one channel (except an RSL autoreferat and the
RSL thesis), never a thesis with an article.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import random
import re
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ru_common as C  # noqa: E402

PRIORITY = ["igras", "mpi", "msu", "cyberleninka", "archive_org", "rsl", "dissercat", "rgf"]
COLUMNS = ["id", "channel", "title", "authors", "year", "doc_type", "institution", "urls", "fulltext",
           "channels_all", "src_ids", "access_note", "language", "journal", "specialty", "degree", "pages",
           "page_url", "file_url", "file_kind", "prefilter", "prefilter_hits", "lit_match", "paper_key"]
FILE_ROLES = [("thesis_pdf", "dissertation"), ("article_pdf", "article"), ("item", "item"), ("autoreferat_pdf", "autoreferat")]
YEAR = re.compile(r"(1[89]\d\d|20[0-3]\d)")


def year_of(v):
    m = YEAR.search(str(v or ""))
    return int(m.group(1)) if m else None


def unshout(t):
    t = C.clean_html(t)
    return t[:1] + t[1:].lower() if len(t) > 12 and t == t.upper() and any(ch.isalpha() for ch in t) else t


def R(channel, native, title, **kw):
    """One source record. urls = list of (role, url); roles page | thesis_pdf | autoreferat_pdf | article_pdf | item | viewer."""
    r = {"channel": channel, "native": str(native), "title": unshout(title), "authors": "", "year": None,
         "doc_type": "article", "institution": "", "urls": [], "fulltext": "unknown", "note": "", "abstract": "",
         "journal": "", "specialty": "", "degree": "", "pages": "", "language": "ru", "route": "", "col": ""}
    r.update(kw)
    r["authors"] = "; ".join(C.norm_author(a) for a in C.split_authors(r["authors"]) if C.norm_author(a))
    r["year"] = year_of(r["year"])
    return r


# ------------------------------------------------------------------------------------------------ loaders
def load_cyberleninka(path, limit):
    groups, rows = {}, 0
    for k, r in enumerate(C.read_jsonl(path)):
        if limit and k >= limit:
            break
        rows += 1
        link = r.get("link") or ""
        if not link:
            continue
        g = groups.setdefault(link, r)
        if len(C.clean_html(r.get("annotation"))) > len(C.clean_html(g.get("annotation"))):
            groups[link] = r
    recs = []
    for link, r in groups.items():
        au = r.get("authors") or []
        if isinstance(au, str):
            try:
                au = json.loads(au)
            except json.JSONDecodeError:
                au = [au]
        page = "https://cyberleninka.ru" + link
        recs.append(R("cyberleninka", "cl_" + C.short_hash(link), r.get("name", ""), authors="; ".join(au), year=r.get("year"),
                      doc_type="article", urls=[("page", page), ("article_pdf", page + "/pdf")], fulltext="open PDF",
                      note="CyberLeninka open access for readers; robots.txt forbids robots to fetch /article/n/*/pdf (only the article page text is allowed)",
                      journal=C.clean_html(r.get("journal")),
                      abstract=C.clean_html(r.get("annotation"))))
    return recs, {"rows": rows, "unique": len(groups)}


def load_dissercat(paths, limit):
    groups, rows = {}, 0
    for p in paths:
        if not Path(p).exists():
            continue
        for k, r in enumerate(C.read_csv(p)):
            if limit and k >= limit:
                break
            rows += 1
            url = (r.get("url") or "").strip()
            if not url:
                continue
            g = groups.setdefault(url, {"r": r, "routes": set()})
            if r.get("route", "").startswith("catalog:"):
                g["routes"].add(r["route"])
    recs = []
    for url, g in groups.items():
        r = g["r"]
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        recs.append(R("dissercat", "dc_" + C.short_hash(slug), r.get("title", ""), authors=r.get("author", ""),
                      year=r.get("year"), doc_type="dissertation", urls=[("page", url)], fulltext="paywalled",
                      note="thesis sold on dissercat (RUB 700); TOC + introduction readable on the page; "
                           "robots.txt forbids the /read, .pdf and /download paths, so nothing is fetched there",
                      route=" ".join(sorted(g["routes"]))))
    return recs, {"rows": rows, "unique": len(groups)}


_KIND = r"(?:автореферат\s+дис\.?|диссертация)"


def parse_rsl_desc(desc):
    """'<preview>... Фамилия, Имя Отчество. Название : автореферат дис. ... кандидата географических наук : 25.00.31 /
    Фамилия И.О.; [Место защиты: Ин-т географии РАН]. - Москва, 2010. - 18 с.'  ->  dict (empty when it does not parse)."""
    d = C._WS.sub(" ", str(desc or "")).strip()
    last = None
    for m in re.finditer(r"\s:\s(" + _KIND + r")", d):
        last = m
    if not last:
        return {}
    head, rest = d[:last.start()], d[last.end():]
    i = head.rfind("... ")
    cit = head[i + 4:] if i != -1 else head
    a, title = "", cit
    for m in re.finditer(r"\.\s+(?=[А-ЯЁA-Z0-9«\"(])", cit):
        pre = cit[:m.start()]
        if re.search(r"(?:^|[\s,])[А-ЯЁA-Z]$", pre):          # the period belongs to an initial: 'Иванов, И.'
            continue
        a, title = pre, cit[m.end():]
        break
    out = {"author": C.norm_author(a), "title": title.strip(" .:"), "kind": "autoreferat" if "автореферат" in last.group(1) else "dissertation"}
    m = re.search(r"(доктора|кандидата)\s+([А-Яа-яЁё\- ,]+?)\s+наук", rest)
    if m:
        out["degree"] = f"{m.group(1)} {m.group(2).strip()} наук"
    m = re.search(r":\s*(\d{1,2}\.\d{1,2}\.\d{1,2})", rest)
    if m:
        out["specialty"] = m.group(1)
    m = re.search(r"\[Место защиты:\s*([^\]]+)\]", rest)
    if m:
        out["institution"] = m.group(1).strip()
    m = re.search(r"-\s*([А-ЯЁ][^,]{1,40}),\s*((?:19|20)\d\d)\b", rest)
    if m:
        out["year"] = m.group(2)
    m = re.search(r"(\d+)\s*с\.", rest)
    if m:
        out["pages"] = m.group(1)
    return out


def load_rsl(path, limit):
    groups, rows, junk = {}, 0, 0
    for k, r in enumerate(C.read_jsonl(path)):
        if limit and k >= limit:
            break
        rows += 1
        rid = str(r.get("rsl_id") or "").strip()
        if not rid or not (r.get("desc") or "").strip():
            junk += 1
            continue
        g = groups.setdefault(rid, {"r": r, "texts": []})
        g["texts"].append(r.get("text", ""))
    recs, failed = [], 0
    for rid, g in groups.items():
        r = g["r"]
        p = parse_rsl_desc(r["desc"])
        if not p.get("title"):
            failed += 1
            p = {"title": C._WS.sub(" ", r["desc"])[:200], "kind": "autoreferat" if r.get("_col") == "autoref" else "dissertation"}
        col = r.get("_col", "")
        kind = "autoreferat" if col == "autoref" else "dissertation"
        viewable = str(r.get("viewable")).lower() == "true"
        # catalogue topic ("Тема ...") and the quotes from the digitised text that matched the query (an abstract substitute)
        topic, quotes = "", []
        for t in g["texts"]:
            m = re.search(r"Тема\s+(.+?)\s+(?:больше|Цитаты из текста|Читать|К диссертации)", t)
            if m and not topic:
                topic = m.group(1)[:120]
            m = re.search(r"Цитаты из текста:\s*(.+?)(?:\s+Читать\b|$)", t)
            if m:
                quotes.append(m.group(1)[:600])
        ft = "autoreferat only" if (col == "autoref" and viewable) else "paywalled"
        note = ("RSL viewer: free online view, download needs an RSL account" if ft == "autoreferat only"
                else "RSL reading room / virtual reading room only")
        recs.append(R("rsl", f"rsl_{rid}", p["title"], authors=p.get("author", ""), year=p.get("year"), doc_type=kind,
                      institution=p.get("institution", ""), urls=[("viewer", f"https://viewer.rsl.ru/rsl{rid}")],
                      fulltext=ft, note=note, abstract=" | ".join(dict.fromkeys(quotes))[:2500],
                      specialty=p.get("specialty", ""), degree=p.get("degree", ""), pages=p.get("pages", ""),
                      route=("Тема " + topic) if topic else "", col=col))
    return recs, {"rows": rows, "unique": len(groups), "empty_or_boilerplate_rows": junk, "desc_not_parsed": failed}


_MONTH = r"(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)"


def load_igras(path, limit):
    recs, no_title = [], 0
    rows = list(C.read_jsonl(path))
    for k, r in enumerate(rows):
        if limit and k >= limit:
            break
        url = r.get("url", "")
        m = re.search(r"/(\d+)$", url)
        if not m:
            continue
        text = r.get("text", "")
        head = r.get("heading", "")
        mh = re.search(r"(докторской|кандидатской)\s+диссертации\s+(.+)$", head)
        author = mh.group(2).strip() if mh else ""
        degree = {"докторской": "доктор наук", "кандидатской": "кандидат наук"}.get(mh.group(1), "") if mh else ""
        title = (r.get("title") or "").strip()
        if not title:
            mt = re.search(r"принял[а]?\s+к\s+защите\s+диссертацию.{0,300}?«\s*([^»]{10,400}?)\s*»", text, re.S) or \
                 re.search(r"«\s*([^»]{25,400}?)\s*»", text)
            title = mt.group(1) if mt else ""
        spec = (r.get("specialty") or "").strip()
        if not spec:
            ms = re.search(r"по\s+специальности\s+(\d\.\d\.\d+\.?)\s*[–-]?\s*([^.;()]{5,90})", text)
            spec = f"{ms.group(1)} {ms.group(2).strip()}" if ms else ""
        my = re.search(r"(\d{1,2})\s+" + _MONTH + r"\s+(20\d\d)", text)
        urls = [("page", url)]
        ft = "unknown"
        for lab, u in r.get("pdfs", []):
            ll = lab.strip().lower()
            if re.match(r"(диссертация|полный текст|текст\s+(?:\w+\s+)?диссертации)", ll):
                urls.append(("thesis_pdf", u))
            elif ll.startswith("автореферат"):
                urls.append(("autoreferat_pdf", u))
        roles = {x[0] for x in urls}
        ft = "open PDF" if "thesis_pdf" in roles else ("autoreferat only" if "autoreferat_pdf" in roles else "unknown")
        note = "posted on the council page before the defence; names in the genitive as published"
        if not title:                                    # keep the record: the PDFs are open and the text will say what it is
            title = head
            note += "; thesis title not found on the page (title = page heading)"
            no_title += 1
        recs.append(R("igras", f"igras_{m.group(1)}", title, authors=author, year=my.group(2) if my else None,
                      doc_type="dissertation", institution="Институт географии РАН (диссертационный совет 24.1.049)",
                      urls=urls, fulltext=ft, note=note, specialty=spec, degree=degree))
    return recs, {"rows": len(rows), "title_missing": no_title}


def load_mpi(path, limit):
    rows = list(C.read_jsonl(path))
    by_title = {}
    for k, r in enumerate(rows):
        if limit and k >= limit:
            break
        t = (r.get("title") or "").strip()
        if len(t) < 15 or re.match(r"институт мерзлотоведения|диссертационн", C.fold(t)):
            continue                                              # council orders/reports, not a thesis
        url = urllib.parse.unquote(r.get("url", ""))
        m = re.search(r"/(\d{3,5})-", url)
        md = re.search(r"Опубликовано\s+(\d\d)\.(\d\d)\.(\d{4})", r.get("text", ""))
        key = C.title_key(t, 50)
        e = by_title.setdefault(key, {"title": t, "urls": [], "ids": [], "year": None})
        e["urls"].append(url)
        if m:
            e["ids"].append(m.group(1))
        if md and (e["year"] is None or int(md.group(3)) < e["year"]):
            e["year"] = int(md.group(3))
    recs = []
    for key, e in by_title.items():
        nid = sorted(e["ids"])[0] if e["ids"] else C.short_hash(key, 6)
        recs.append(R("mpi", f"mpi_{nid}", e["title"], year=e["year"], doc_type="dissertation",
                      institution="Институт мерзлотоведения им. П.И. Мельникова СО РАН (диссертационный совет)",
                      urls=[("page", e["urls"][0])], fulltext="unknown",
                      note="defence announced on the council page; no thesis file is linked on the harvested pages"))
    return recs, {"rows": len(rows), "thesis_titles": len(recs)}


def load_msu(path, limit):
    rows = C.read_csv(path)
    recs = []
    for k, r in enumerate(rows):
        if limit and k >= limit:
            break
        urls = [("page", r.get("page_url", ""))]
        if r.get("dissertation_pdf"):
            urls.append(("thesis_pdf", r["dissertation_pdf"]))
        if r.get("autoreferat_pdf"):
            urls.append(("autoreferat_pdf", r["autoreferat_pdf"]))
        roles = {x[0] for x in urls}
        ft = "open PDF" if "thesis_pdf" in roles else ("autoreferat only" if "autoreferat_pdf" in roles else "unknown")
        yr = re.search(r"(\d{4})$", r.get("date", ""))
        recs.append(R("msu", f"msu_{r.get('code')}", r.get("title", ""), authors=r.get("author", ""), year=yr.group(1) if yr else None,
                      doc_type="dissertation", institution=(r.get("place_of_work") or r.get("council") or "")[:200], urls=urls,
                      fulltext=ft, note="dissovet.msu.ru: council publishes thesis and autoreferat PDFs", specialty=r.get("specialty", ""),
                      degree=r.get("degree", "")))
    return recs, {"rows": len(rows)}


def _lang(v):
    v = v[0] if isinstance(v, list) and v else v
    v = str(v or "").lower()
    return {"rus": "ru", "russian": "ru", "ru": "ru", "eng": "en", "english": "en", "en": "en"}.get(v, v[:5])


def load_archive(paths, limit):
    items, rows, dropped = {}, 0, collections.Counter()
    for p in paths:
        if not Path(p).exists():
            continue
        for k, r in enumerate(C.read_jsonl(p)):
            if limit and k >= limit:
                break
            rows += 1
            ident = r.get("identifier")
            if not ident:
                continue
            if r.get("mediatype") != "texts":
                dropped["not a text: " + str(r.get("mediatype"))] += 1
                continue
            items.setdefault(ident, r)
    recs = []
    for ident, r in items.items():
        coll = r.get("collection") or []
        coll = [coll] if isinstance(coll, str) else coll
        cr = r.get("creator") or ""
        cr = "; ".join(cr) if isinstance(cr, list) else cr
        sub = r.get("subject") or ""
        sub = ", ".join(sub) if isinstance(sub, list) else sub
        desc = r.get("description") or ""
        desc = " ".join(desc) if isinstance(desc, list) else desc
        lending = bool({"inlibrary", "printdisabled"} & set(coll))
        if {"dticarchive", "ciareadingroom"} & set(coll):
            dt = "report"
        elif "journals" in coll or "journals_contributions" in coll:
            dt = "article"
        else:
            dt = "monograph"
        title = r.get("title")
        title = " ".join(title) if isinstance(title, list) else (title or "")
        pub = r.get("publisher") or ""
        pub = "; ".join(pub) if isinstance(pub, list) else pub
        recs.append(R("archive_org", "ia_" + C.sanitize_id(ident), title, authors=cr if ";" in cr or "," not in cr else cr,
                      year=r.get("year") or r.get("date"), doc_type=dt, institution=pub,
                      urls=[("item", f"https://archive.org/details/{ident}")],
                      fulltext="paywalled" if lending else "open PDF",
                      note=("archive.org lending library (borrow only, login needed)" if lending else "archive.org item; PDF presence checked at download"),
                      abstract=C.clean_html((desc + " | " + sub)[:2500]), language=_lang(r.get("language")) or "en"))
    return recs, {"rows": rows, "unique_texts": len(items), "dropped": dict(dropped)}


def load_rgf(path, limit):
    rows = C.read_csv(path)
    recs, seen = [], set()
    for k, r in enumerate(rows):
        if limit and k >= limit:
            break
        no = (r.get("rgf_no") or "").strip()
        if not no or no in seen:
            continue
        seen.add(no)
        recs.append(R("rgf", f"rgf_{no}", r.get("title", ""), authors=r.get("authors", ""), year=r.get("year"), doc_type="report",
                      institution=r.get("organisation", ""), urls=[("page", r.get("rgf_card_url", ""))], fulltext="paywalled",
                      note="Rosgeolfond report: copies on official request only (catalogue card unreachable from AWI)",
                      abstract=" | ".join(x for x in (r.get("section"), r.get("region"), r.get("minerals")) if x), specialty=r.get("section", "")))
    return recs, {"rows": len(rows), "unique": len(seen)}


# ------------------------------------------------------------------------------------------------- merging
def kind_group(r):
    return "thesis" if r["doc_type"] in ("dissertation", "autoreferat") else r["doc_type"]


def first_surname(r):
    a = C.split_authors(r["authors"])
    return C.surname_of(a[0]) if a else ""


def compatible(cluster, r):
    for m in cluster:
        if m["channel"] == r["channel"] and not (r["channel"] == "rsl" and m["col"] != r["col"]):
            return False
        if kind_group(m) != kind_group(r):
            return False
        if not C.same_surname(first_surname(m), first_surname(r)):
            return False
        if m["year"] and r["year"] and abs(m["year"] - r["year"]) > 2:
            return False
    return True


def cluster_records(recs):
    recs = sorted(recs, key=lambda r: (PRIORITY.index(r["channel"]), r["col"] != "dissertation" and r["col"] != "disser", r["native"]))
    clusters, index = [], collections.defaultdict(list)
    for r in recs:
        tk = C.title_key(r["title"])
        placed = False
        if len(tk) >= 25:
            for ci in index[tk[:25]]:
                other = clusters[ci]["key"]
                k = min(len(tk), len(other), 70)
                if tk[:k] == other[:k] and compatible(clusters[ci]["members"], r):
                    clusters[ci]["members"].append(r)
                    if len(tk) > len(other):
                        clusters[ci]["key"] = tk
                    placed = True
                    break
        if not placed:
            clusters.append({"key": tk, "members": [r]})
            if len(tk) >= 25:
                index[tk[:25]].append(len(clusters) - 1)
    return [c["members"] for c in clusters]


def pick_title(ms):
    cands = sorted(ms, key=lambda m: (m["title"] == m["title"].upper(), -len(m["title"])))
    return cands[0]["title"]


def merge_cluster(ms, lit_index):
    ms = sorted(ms, key=lambda r: (PRIORITY.index(r["channel"]), r["col"] not in ("disser", "dissertation"), r["native"]))
    p = ms[0]
    authors = next((m["authors"] for m in ms if m["authors"] and m["channel"] != "igras"), "") or next((m["authors"] for m in ms if m["authors"]), "")
    year = next((m["year"] for m in ms if m["year"]), None)
    types = {m["doc_type"] for m in ms}
    doc_type = "dissertation" if "dissertation" in types else (p["doc_type"] if len(types) == 1 else sorted(types, key=lambda t: C.DOC_TYPES.index(t))[0])
    ft = max((m["fulltext"] for m in ms), key=lambda f: C.ACCESS_RANK[f])
    urls, roles = [], {}
    for m in ms:
        for role, u in m["urls"]:
            if u and u not in [x[1] for x in urls]:
                urls.append((role, u))
            roles.setdefault(role, u)
    file_url, file_kind = "", ""
    for role, kind in FILE_ROLES:
        if role in roles:
            file_url, file_kind = roles[role], kind
            break
    if ft == "paywalled" or (ft == "unknown" and not file_url):
        file_url, file_kind = "", ""
    if ft == "autoreferat only" and file_kind not in ("autoreferat",):
        file_url, file_kind = (roles.get("autoreferat_pdf", ""), "autoreferat" if "autoreferat_pdf" in roles else "")
    page = next((u for role, u in urls if role == "page"), next((u for role, u in urls if role in ("viewer", "item")), ""))
    title = pick_title(ms)
    abstract = " || ".join(dict.fromkeys(m["abstract"] for m in ms if m["abstract"]))[:3000]
    route = " ".join(dict.fromkeys(m["route"] for m in ms if m["route"]))
    specs = " ".join(dict.fromkeys(m["specialty"] for m in ms if m["specialty"]))
    tier, hits = C.prefilter(title, abstract, route + " " + specs)     # catalogue topic / specialty = route evidence only
    fa = first_surname({"authors": authors})
    pk = C.paper_key(fa, year, title)
    lit = ""
    t60 = C.norm_title60(title)
    if len(t60) >= 25:
        for lid, ly in lit_index.get(t60, []):
            if not (year and ly) or abs(year - ly) <= 1:
                lit = lid
                break
    row = {
        "id": p["native"], "channel": p["channel"], "title": title, "authors": authors, "year": year or "", "doc_type": doc_type,
        "institution": next((m["institution"] for m in ms if m["institution"]), ""), "urls": " | ".join(u for _, u in urls),
        "fulltext": ft, "channels_all": ";".join(sorted({m["channel"] for m in ms}, key=PRIORITY.index)),
        "src_ids": ";".join(f"{m['channel']}:{m['native']}" for m in ms),
        "access_note": " ; ".join(dict.fromkeys(m["note"] for m in ms if m["note"]))[:400],
        "language": next((m["language"] for m in ms if m["language"]), "ru"),
        "journal": next((m["journal"] for m in ms if m["journal"]), ""),
        "specialty": next((m["specialty"] for m in ms if m["specialty"]), ""), "degree": next((m["degree"] for m in ms if m["degree"]), ""),
        "pages": next((m["pages"] for m in ms if m["pages"]), ""), "page_url": page, "file_url": file_url, "file_kind": file_kind,
        "prefilter": tier, "prefilter_hits": ";".join(hits), "lit_match": lit, "paper_key": pk,
    }
    side = {"id": p["native"], "title": title, "authors": authors, "year": year, "doc_type": doc_type, "institution": row["institution"],
            "journal": row["journal"], "specialty": row["specialty"], "degree": row["degree"], "pages": row["pages"],
            "abstract": abstract, "route": route}
    return row, side


def load_lit_index(path):
    idx = collections.defaultdict(list)
    if not Path(path).exists():
        return idx
    for r in C.read_csv(path):
        t = C.norm_title60(r.get("title", ""))
        if len(t) >= 25:
            idx[t].append((r.get("inventory_id", ""), year_of(r.get("year"))))
    return idx


# ----------------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default="", help="folder with the raw harvest files (default <PSDB>/harvest_grey_ru/data)")
    ap.add_argument("--out", default="", help="output base folder (default <PSDB>/harvest_grey_ru)")
    ap.add_argument("--limit", type=int, default=0, help="read only the first N raw records of every file (local tests)")
    ap.add_argument("--channels", default="", help="comma list to restrict, e.g. igras,msu (default all)")
    ap.add_argument("--lit-inventory", default="", help="harvest_literature/inventory.csv for the lit_match column")
    ap.add_argument("--seed", type=int, default=20261013)
    args = ap.parse_args()
    data = Path(args.data) if args.data else C.GREY / "data"
    out = Path(args.out) if args.out else C.GREY
    (out / "data").mkdir(parents=True, exist_ok=True)
    want = set(args.channels.split(",")) if args.channels else set(PRIORITY)
    t0 = time.time()
    recs, stats, missing = [], {}, []

    def run(name, files, fn):
        if name not in want:
            return
        files = [files] if isinstance(files, (str, Path)) else files
        if not any(Path(f).exists() for f in files):
            missing.append(name)
            stats[name] = {"missing_files": [str(f) for f in files]}
            return
        got, st = fn(files[0] if len(files) == 1 and fn not in (load_dissercat, load_archive) else files, args.limit)
        recs.extend(got)
        stats[name] = {**st, "records": len(got)}

    run("cyberleninka", data / "cyberleninka_raw.jsonl", load_cyberleninka)
    run("dissercat", [data / "dissercat_list.csv", data / "dissercat_list2.csv"], load_dissercat)
    run("rsl", data / "rsl_raw.jsonl", load_rsl)
    run("igras", data / "councils_igras.jsonl", load_igras)
    run("mpi", data / "councils_mpi.jsonl", load_mpi)
    run("msu", data / "msu_dissovet_candidates.csv", load_msu)
    run("archive_org", [data / "archive_org_raw.jsonl", data / "archive_org_dtic.jsonl"], load_archive)
    run("rgf", data / "rgf_reports.csv", load_rgf)

    lit_path = Path(args.lit_inventory) if args.lit_inventory else C.ROOT / "harvest_literature" / "inventory.csv"
    lit_index = load_lit_index(lit_path)
    clusters = cluster_records(recs)
    rows, side = [], []
    for ms in clusters:
        row, sd = merge_cluster(ms, lit_index)
        rows.append(row)
        side.append(sd)
    order = sorted(range(len(rows)), key=lambda i: (PRIORITY.index(rows[i]["channel"]), rows[i]["id"]))
    rows, side = [rows[i] for i in order], [side[i] for i in order]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "duplicate inventory ids"

    csv_path = out / "inventory_all.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    with open(out / "data" / "inventory_text.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for s in side:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    # bibliographic rows for hpc/extract_tables_*.py (it reads hpc/extract_doc_lists/*.csv: doc_id, corpus, doi, title, authors, year, ...);
    # only the records that passed the prefilter, which are the only ones that can reach the table extraction
    dl_dir = (out / "extract_doc_lists") if args.out else (C.ROOT / "hpc" / "extract_doc_lists")
    dl_dir.mkdir(parents=True, exist_ok=True)
    with open(dl_dir / "ru.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty"])
        for r in rows:
            if r["prefilter"] != "none":
                w.writerow([f"ru:{r['id']}", "ru", r["id"], "", r["title"], r["authors"], r["year"], r["journal"], r["language"], r["doc_type"],
                            r["institution"], r["specialty"]])

    # ---- summary: counts that the pipeline dashboard reads, plus an audit sample of what the prefilter rejected
    by_ch = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        by_ch[r["channel"]]["primary"] += 1
        by_ch[r["channel"]][f"prefilter_{r['prefilter']}"] += 1
        by_ch[r["channel"]][f"fulltext_{r['fulltext']}"] += 1
    found_in = collections.Counter(c for r in rows for c in r["channels_all"].split(";"))
    merges = collections.Counter(r["channels_all"] for r in rows if ";" in r["channels_all"])
    rnd = random.Random(args.seed)
    none_rows = [r for r in rows if r["prefilter"] == "none"]
    weak_rows = [r for r in rows if r["prefilter"] == "weak"]
    summary = {
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": round(time.time() - t0, 1), "limit": args.limit,
        "source_records": len(recs), "inventory_rows": len(rows), "merged_away": len(recs) - len(rows),
        "missing_inputs": missing, "per_source": stats, "json_lines_skipped": C.read_jsonl.skipped,
        "by_primary_channel": {k: dict(v) for k, v in by_ch.items()}, "found_in_channel": dict(found_in),
        "cross_channel_merges": dict(merges.most_common(20)),
        "by_doc_type": dict(collections.Counter(r["doc_type"] for r in rows)),
        "by_fulltext": dict(collections.Counter(r["fulltext"] for r in rows)),
        "by_prefilter": dict(collections.Counter(r["prefilter"] for r in rows)),
        "prefilter_pass_by_fulltext": dict(collections.Counter(r["fulltext"] for r in rows if r["prefilter"] != "none")),
        "lit_match": sum(1 for r in rows if r["lit_match"]),
        "audit_rejected_sample": [{"id": r["id"], "title": r["title"][:140], "hits": r["prefilter_hits"]}
                                  for r in rnd.sample(none_rows, min(40, len(none_rows)))],
        "audit_weak_sample": [{"id": r["id"], "title": r["title"][:140], "hits": r["prefilter_hits"]}
                              for r in rnd.sample(weak_rows, min(20, len(weak_rows)))],
        "csv": str(csv_path),
    }
    sp = (out / "summary_ru_inventory.json") if args.out else (C.ROOT / "hpc" / "out" / "summary_ru_inventory.json")
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("source_records", "inventory_rows", "merged_away", "by_primary_channel",
                                               "by_fulltext", "by_prefilter", "lit_match", "missing_inputs")}, ensure_ascii=False))
    print("wrote", csv_path, "and", sp)


if __name__ == "__main__":
    main()
