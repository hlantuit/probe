"""US Army CRREL reports (Cold Regions Research and Engineering Laboratory 1961-, and its predecessors SIPRE and ACFEL): the open full texts that scripts may
fetch. Routes (tested with small Albedo jobs on 2026-10-13, answers in hpc/out/summary_crrel.json):
  erdc   ERDC Knowledge Core (DSpace 7.6.1): https://erdc-library.erdc.dren.mil/server/api and /server/oai/request. The human front end sits behind a reCAPTCHA
         page ('Verifying Session'), the REST API and OAI-PMH answer without one. robots.txt: Crawl-delay 10 for every robot, /search /browse/* /jspui /xmlui
         disallowed, /server/ not; the AI-training crawlers are named and refused there, this fetcher is none of them and is not a crawler of a third party. It waits
         the Crawl-delay (hpc/polite_fetch.py reads it), identifies itself with the project User-Agent without any contact address, never solves or bypasses the
         reCAPTCHA: a bot-check page would stop the host for the run.
  ia     archive.org: advancedsearch + /metadata + /download, robots.txt allows all but /control/ and /report/. The DTIC mirror (collection dticarchive: US
         Government reports with the public-release distribution statement) carries the CRREL / SIPRE / ACFEL reports that ERDC does not hold.
  dtic   apps.dtic.mil: HTTP 403 to scripts (robots.txt included): blocked, no workaround. discover.dtic.mil allows crawling but links only to apps.dtic.mil PDFs.
  hathi  HathiTrust (babel / catalog / www): Cloudflare 'Just a moment' bot check on every URL including robots.txt: blocked, no workaround.
Sub-commands (resumable; Albedo jobs, sbatch lines in the report):
  communities  list the ERDC communities that hold CRREL / ACFEL / SIPRE                                                      (network, 3 requests)
  enumerate    every item of those communities -> $DATA/raw/crrel/_api/erdc_items.jsonl; archive.org queries -> ia_items.jsonl   [--only erdc|ia]
  select       classify, score, de-duplicate ERDC against archive.org (normalised title + year) -> hpc/out/crrel_inventory.csv      (no network)
  files        ERDC: bundles / bitstreams of the selected items; archive.org: /metadata of the selected items -> hpc/out/crrel_files.csv
  download     PDFs -> $DATA/pdf/crrel/<id>.pdf, manifest hpc/out/crrel_manifest.csv (a 128-byte MacBinary header of some ERDC files is removed)
  lists        hpc/extract_doc_lists/crrel.csv, hpc/out/helpers_crrel.csv, hpc/out/summary_crrel.json                          (no network)
US Government works are public domain (17 U.S.C. 105); every ERDC record states 'Approved for public release; distribution is unlimited'; DTIC items on archive.org
are publicly released reports. A report written by a contractor or a university may carry its own copyright: the manifest repeats what the record says.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import polite_fetch as PF  # noqa: E402
from fetch_gsc import (append_csv, first, jl_append, jl_read, read_csv_rows, sha256_file, slim_md, write_csv)  # noqa: E402

PSDB = Path(os.environ.get("PSDB") or Path(__file__).resolve().parent.parent)
DATA = Path(os.environ.get("DATA") or (PSDB / "_local_data"))
OUT = Path(os.environ.get("PSDB_OUT") or (PSDB / "hpc" / "out"))
ERDC = "https://erdc-library.erdc.dren.mil/server"
ERDC_API = ERDC + "/api"
IA = "https://archive.org"
RAWC = DATA / "raw" / "crrel"
APIC = RAWC / "_api"
WANT_COMMUNITIES = [("crrel", r"^Cold Regions Research Engineering Laboratory \(CRREL\)"),
                    ("acfel", r"Arctic Construction and Frost Effects"),
                    ("sipre", r"Snow,? Ice,? and Permafrost Research Establishment|\bSIPRE\b")]
PUBLIC = "US Government work (17 U.S.C. 105), public domain"
IA_FIELDS = ["identifier", "title", "creator", "date", "year", "subject", "collection", "description", "publisher", "mediatype", "licenseurl"]
IA_QUERIES = {
    "dtic_crrel": 'collection:dticarchive AND subject:("COLD REGIONS RESEARCH AND ENGINEERING LAB")',
    "dtic_sipre": 'collection:dticarchive AND subject:("SNOW ICE AND PERMAFROST RESEARCH ESTABLISHMENT")',
    "dtic_acfel": 'collection:dticarchive AND subject:("ARCTIC CONSTRUCTION AND FROST EFFECTS LAB")',
    "title_marks": 'mediatype:texts AND (title:CRREL OR title:SIPRE OR title:ACFEL)',
    "publisher_crrel": 'mediatype:texts AND (publisher:("Cold Regions Research and Engineering Laboratory") OR creator:("Cold Regions Research and Engineering Laboratory"))',
}

# ------------------------------------------------------------------------------------------------------------- topic rules
CORE = [("permafrost", r"permafrost|perennially frozen|perg[ée]lisol"),
        ("frozen_ground", r"frozen (ground|soils?|earth|sediments?|silts?|gravels?|clays?|sands?|cores?|terrain)|ground freezing|frozen-ground"),
        ("ground_ice", r"ground[- ]ice|ice wedges?|massive ice|ice[- ]rich|ice lens\w*|segregated ice|pingos?|palsas?"),
        ("thaw", r"thermokarst|thaw (settlement|consolidation|slump\w*|depth|bulb|subsidence)|active layer|depth of thaw|talik"),
        ("tunnel", r"permafrost tunnel|frozen[- ]ground tunnel|tunnel in permafrost")]
SUPPORT = [("frost", r"frost (heave|heaving|action|susceptib\w+|penetration|depth|boil\w*|mound)|seasonal frost|freeze[- ]thaw|freezing and thawing|cryo\w+")]
DRILL = re.compile(r"\bdrill\w*|\bcores?\b|\bcoring\b|bore ?holes?|\bboring\b|\baugers?\b|core barrel|\bsampler\b|\bsampling\b", re.I)
PLACE = re.compile(r"barrow|fairbanks|north slope|prudhoe|alaska\w*|greenland|camp century|thule|canad\w+|yukon|mackenzie|northwest territories|labrador|"
                   r"arctic|subarctic|kotzebue|nome\b|anchorage|resolute|devon island|ellesmere|baffin|svalbard|siberia|antarctic\w*|ross ice shelf|byrd", re.I)
ICEWORDS = re.compile(r"\bice\b|frozen|freez\w+|glacier|ice sheet|ice cap|firn|snow", re.I)
SERIES_ABBR = [(r"^crrel monograph", "mono", "CRREL Monograph"), (r"^crrel report", "cr", "CRREL Report"), (r"^research report", "rr", "Research Report"), (r"^special report", "sr", "Special Report"),
               (r"^technical report", "tr", "Technical Report"), (r"^monograph", "mono", "Monograph"), (r"^miscellaneous paper", "mp", "Miscellaneous Paper"),
               (r"^technical note", "tn", "Technical Note"), (r"^technical translation", "tt", "Technical Translation"), (r"^contract report", "ctr", "Contract Report"),
               (r"^sipre report", "sipre", "SIPRE Report"), (r"^sipre technical report", "siprett", "SIPRE Technical Report"), (r"^cold regions technical digest", "ctd", "Cold Regions Technical Digest"),
               (r"^internal report", "ir", "Internal Report"), (r"^acfel", "acfel", "ACFEL report"), (r"^arctic construction and frost effects", "acfel", "ACFEL report"),
               (r"^snow, ice and permafrost research establishment", "sipre", "SIPRE Report")]


def slugnum(n):
    return re.sub(r"[^0-9a-z]+", "-", n.lower()).strip("-")


def norm_title(t):
    t = re.sub(r"^DTIC\s+[A-Z]*\d+\s*:\s*", "", t or "")
    return re.sub(r"[^a-z0-9]", "", t.lower())[:70]


def classify_topic(title, abstract, subjects):
    cats_t = {c for c, rx in CORE if re.search(rx, title, re.I)}
    cats_s = {c for c, rx in CORE if re.search(rx, subjects, re.I)}
    cats_a = {c for c, rx in CORE if re.search(rx, abstract, re.I)}
    sup_t = {c for c, rx in SUPPORT if re.search(rx, title, re.I)}
    sup_a = {c for c, rx in SUPPORT if re.search(rx, abstract + " " + subjects, re.I)}
    place_t, place_any = bool(PLACE.search(title)), bool(PLACE.search(title + " " + abstract + " " + subjects))
    drill_t = bool(DRILL.search(title))
    ice_any = bool(ICEWORDS.search(title + " " + abstract + " " + subjects))
    rules = []
    if cats_t:
        rules.append("R1 title:" + "+".join(sorted(cats_t)))
    if cats_s or len(cats_a | sup_a) >= 2 and cats_a:
        rules.append("R2 subjects or abstract:" + "+".join(sorted(cats_s | cats_a)))
    if drill_t and (cats_a or cats_s or sup_a or (place_any and ice_any)):
        rules.append("R3 drilling/coring in title with permafrost, ice or a polar place")
    if place_t and cats_a:
        rules.append("R4 polar place in title, permafrost terms in the abstract")
    if "tunnel" in (cats_t | cats_s | cats_a):
        rules.append("R5 permafrost tunnel")
    if sup_t and place_any and ice_any and not rules:
        rules.append("R6 frost action in title with a polar place")
    score = 3 * len(cats_t) + 2 * len(cats_s - cats_t) + min(len(cats_a - cats_t - cats_s), 3) + (2 if drill_t else 0) + (1 if place_any else 0) + len(sup_t | sup_a)
    return rules, score


ERDC_CODES = {"TR": ("Technical Report", "tr"), "SR": ("Special Report", "sr"), "TN": ("Technical Note", "tn"), "MP": ("Miscellaneous Paper", "mp"),
              "CR": ("CRREL Report", "cr"), "RR": ("Research Report", "rr"), "SP": ("Special Publication", "sp"), "CTR": ("Contract Report", "ctr")}
NOT_SAMPLE_TITLE = re.compile(r"bibliograph|finding aid|\bindex to\b|catalog(ue)? of|list of publications|technical publications", re.I)


def parse_series(val):
    """'CRREL report ; 95-08.' -> ('CRREL Report', 'cr', '95-08'); 'ERDC/CRREL ; TR-19-3' -> ('Technical Report', 'tr', '19-3');
    'Special report (Cold Regions ... (U.S.)) ; 204.' -> ('Special Report', 'sr', '204')"""
    v = (val or "").strip()
    m = re.match(r"^(.*?)\s*;\s*([^;]+?)\s*\.?\s*$", v)
    name, num = (m.group(1).strip(), m.group(2).strip()) if m else (v, "")
    num = re.sub(r"^(no\.?|nr\.?|number)\s*", "", num, flags=re.I).rstrip(".").strip()
    if re.search(r"ERDC\s*/?\s*CRREL", name + " " + num, re.I):
        mc = re.search(r"\b(TR|SR|TN|MP|CR|RR|SP|CTR)\b[-\s.]*", (name + " " + num).upper().replace("ERDC/CRREL", " "))
        digits = re.search(r"\d[\d\-]*\d|\d", num.replace("ERDC/CRREL", ""))
        if mc and digits:
            label, abbr = ERDC_CODES[mc.group(1)]
            return label, abbr, digits.group(0)
    for rx, abbr, label in SERIES_ABBR:
        if re.search(rx, name, re.I):
            return label, abbr, num
    return name.rstrip(".")[:40], "", num


def rec_erdc(it, communities):
    md = it["metadata"]
    title = first(md, "dc.title")
    descs = md.get("dc.description", [])
    abstract = " ".join(d for d in descs if len(d) > 60) or first(md, "dc.description.abstract")
    subjects = " ; ".join(md.get("dc.subject", []))
    series_raw = first(md, "dc.relation.ispartofseries")
    label, abbr, num = parse_series(series_raw.split(" | ")[0] if series_raw else "")
    handle = it["handle"]
    hnum = handle.split("/")[-1]
    sid = (abbr + slugnum(num)) if (abbr and num) else f"h{hnum}"
    for lab in ("acfel", "sipre"):                       # the predecessors had their own numbering: keep their ids apart from CRREL's
        if lab in communities and not sid.startswith(lab):
            sid = f"{lab}-{sid}"
    year = first(md, "dc.date.issued")[:4]
    rules, score = classify_topic(title, abstract, subjects)
    if NOT_SAMPLE_TITLE.search(title):
        rules = []
    return {"id": sid, "source": "erdc", "native_id": handle, "uuid": it["uuid"], "title": title[:300],
            "authors": "; ".join(md.get("dc.contributor.author", []) + md.get("dc.creator", []))[:200], "year": year if year.isdigit() else "",
            "series": label, "report_number": num, "series_raw": series_raw[:80], "doi": first(md, "dc.identifier.doi").replace("https://doi.org/", ""),
            "ad_number": next((re.search(r"AD[A-Z]?\d{5,8}", x).group(0) for x in md.get("dc.identifier.other", []) + md.get("dc.identifier", []) + md.get("dc.relation", [])
                               if re.search(r"AD[A-Z]?\d{5,8}", str(x))), ""),
            "subjects": subjects[:200], "communities": ",".join(communities), "dc_type": first(md, "dc.type"), "rights": first(md, "dc.rights")[:120],
            "publisher": first(md, "dc.publisher")[:100], "score": score, "rules": "; ".join(rules), "abstract": re.sub(r"\s+", " ", abstract)[:500],
            "url": f"https://hdl.handle.net/{handle}"}


def rec_ia(d):
    ident = d["identifier"]
    title = re.sub(r"^DTIC\s+([A-Z]*\d+)\s*:\s*", "", d.get("title") or "")
    ad = (re.match(r"^DTIC_([A-Z]*\d+)$", ident) or [None, ""])[1]
    subj = d.get("subject")
    subjects = "; ".join(subj) if isinstance(subj, list) else (subj or "")
    desc = d.get("description")
    abstract = " ".join(desc) if isinstance(desc, list) else (desc or "")
    abstract = re.sub(r"<[^>]+>", " ", abstract)
    rules, score = classify_topic(title, abstract, subjects)
    if NOT_SAMPLE_TITLE.search(title):
        rules = []                                                    # bibliographies, finding aids, publication lists: no sample tables
    sid = ("dtic-" + ad.lower()) if ad else ("ia-" + re.sub(r"[^0-9a-z]+", "-", ident.lower())[:60])
    crrel_author = bool(re.search(r"COLD REGIONS RESEARCH AND ENGINEERING LAB|SNOW ICE AND PERMAFROST|ARCTIC CONSTRUCTION AND FROST|\bCRREL\b|\bSIPRE\b|\bACFEL\b", subjects + " " + (d.get("publisher") or "") + str(d.get("creator") or ""), re.I))
    year = str(d.get("year") or (d.get("date") or "")[:4])
    return {"id": sid, "source": "ia", "native_id": ident, "uuid": ident, "title": title[:300], "authors": "", "year": year if year.isdigit() else "",
            "series": "DTIC report" if ad else "", "report_number": ad, "series_raw": "", "doi": "", "ad_number": ad, "subjects": subjects[:200],
            "communities": "", "dc_type": d.get("mediatype", ""), "rights": str(d.get("licenseurl") or "")[:120], "publisher": str(d.get("publisher") or "")[:100],
            "score": score, "rules": "; ".join(rules), "abstract": re.sub(r"\s+", " ", abstract)[:500], "url": f"{IA}/details/{ident}", "crrel_author": "yes" if crrel_author else "no"}


# ------------------------------------------------------------------------------------------------------------ communities
def find_communities(P):
    out, page, total = [], 0, 1
    while page * 100 < total:
        st, j, note = P.get_json(ERDC_API + "/core/communities", {"size": 100, "page": page}, retries=3)
        if st != "ok" or not j:
            print("communities:", st, note, flush=True)
            break
        total = j["page"]["totalElements"]
        out += j["_embedded"]["communities"]
        page += 1
    found = {}
    for label, rx in WANT_COMMUNITIES:
        for c in out:
            if re.search(rx, c.get("name", ""), re.I):
                found.setdefault(label, []).append({"uuid": c["uuid"], "handle": c.get("handle", ""), "name": c.get("name", "")})
    return out, found


def cmd_communities(args):
    P = PF.Polite(delay=args.delay)
    allc, found = find_communities(P)
    print("communities total:", len(allc))
    for label, lst in found.items():
        for c in lst:
            print(label, c["uuid"], c["handle"], c["name"])
    for c in allc:
        if re.search(r"snow|permafrost|frost|cold region|arctic|sipre|crrel", c.get("name", ""), re.I):
            print("  candidate:", c["uuid"], c["handle"], c["name"][:110])
    (OUT / "crrel_communities.json").write_text(json.dumps({"found": found, "n_communities": len(allc), "robots": P.robots_log}, indent=1))


# ------------------------------------------------------------------------------------------------------------- enumerate
def enum_erdc(args, log):
    P = PF.Polite(delay=args.delay)
    APIC.mkdir(parents=True, exist_ok=True)
    allc, found = find_communities(P)
    log["erdc_communities_found"] = {k: [c["name"] for c in v] for k, v in found.items()}
    path, hpath = APIC / "erdc_items.jsonl", APIC / "erdc_hits.jsonl"
    have = {r["uuid"] for r in jl_read(path)}
    hits = {(r["uuid"], r["community"]) for r in jl_read(hpath)}
    for label, lst in found.items():
        for c in lst:
            page, total, n = 0, None, 0
            while True:
                st, j, note = P.get_json(ERDC_API + "/discover/search/objects", {"dsoType": "ITEM", "scope": c["uuid"], "size": 100, "page": page}, retries=4, max_bytes=300_000_000)
                log["requests"] += 1
                if st != "ok" or not j:
                    print(f"erdc {label} page {page}: {st} {note}", flush=True)
                    log.setdefault("erdc_errors", []).append(f"{label} page {page}: {st} {note}")
                    break
                sr = j["_embedded"]["searchResult"]
                total = sr["page"]["totalElements"]
                objs = sr.get("_embedded", {}).get("objects", [])
                new_items, new_hits = [], []
                for o in objs:
                    it = o["_embedded"]["indexableObject"]
                    n += 1
                    if it["uuid"] not in have:
                        have.add(it["uuid"])
                        new_items.append({"uuid": it["uuid"], "handle": it.get("handle", ""), "name": it.get("name", ""), "metadata": slim_md(it.get("metadata") or {})})
                    if (it["uuid"], label) not in hits:
                        hits.add((it["uuid"], label))
                        new_hits.append({"uuid": it["uuid"], "community": label})
                jl_append(path, new_items)
                jl_append(hpath, new_hits)
                page += 1
                if page % 5 == 0:
                    print(f"  erdc {label}: page {page}/{sr['page']['totalPages']}, items known {len(have)}", flush=True)
                if not objs or page >= sr["page"]["totalPages"] or (args.max_pages and page >= args.max_pages):
                    break
            log.setdefault("erdc_communities", {})[f'{label}:{c["handle"]}'] = {"discover_total": total, "read": n}
            # cross-check with OAI-PMH (the number of records of the community set)
            spec = "com_" + c["handle"].replace("/", "_")
            st, txt, note = P.get_text(ERDC + "/oai/request", {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "set": spec}, retries=2)
            m = re.search(r'completeListSize="(\d+)"', txt)
            log["erdc_communities"][f'{label}:{c["handle"]}']["oai_completeListSize"] = int(m.group(1)) if m else None
            print(f"erdc {label} {c['name'][:50]}: discover {total}, read {n}, OAI completeListSize {m.group(1) if m else note}", flush=True)
    log["erdc_items"] = len(have)
    log["erdc_stopped"] = P.stopped()
    log["erdc_robots"] = P.robots_log


def enum_ia(args, log):
    P = PF.Polite(delay=args.delay)
    APIC.mkdir(parents=True, exist_ok=True)
    path = APIC / "ia_items.jsonl"
    have = {r["identifier"]: r for r in jl_read(path)}
    log["ia_queries"] = {}
    for qn, q in IA_QUERIES.items():
        page, n, total = 1, 0, None
        while True:
            st, j, note = P.get_json(IA + "/advancedsearch.php", {"q": q, "fl[]": IA_FIELDS, "rows": 500, "page": page, "output": "json", "sort[]": "identifier asc"}, retries=3)
            log["requests"] += 1
            if st != "ok" or not j:
                print(f"ia {qn} page {page}: {st} {note}", flush=True)
                log["ia_queries"][qn] = {"error": f"{st} {note}"}
                break
            resp = j["response"]
            total = resp["numFound"]
            docs = resp["docs"]
            new = []
            for d in docs:
                n += 1
                if d["identifier"] not in have:
                    d["queries"] = [qn]
                    have[d["identifier"]] = d
                    new.append(d)
                elif qn not in have[d["identifier"]].get("queries", []):
                    have[d["identifier"]].setdefault("queries", []).append(qn)
            jl_append(path.with_suffix(".new"), new)
            if len(docs) < 500 or n >= total or (args.max_pages and page >= args.max_pages):
                break
            page += 1
        log["ia_queries"].setdefault(qn, {}).update({"numFound": total, "read": n})
        print(f"ia {qn}: numFound {total}, read {n}, unique so far {len(have)}", flush=True)
    with open(path, "w", encoding="utf-8") as f:
        for d in have.values():
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    path.with_suffix(".new").unlink(missing_ok=True)
    log["ia_items"] = len(have)
    log["ia_stopped"] = P.stopped()
    log["ia_robots"] = P.robots_log


def cmd_enumerate(args):
    log = {"requests": 0}
    if args.only in ("", "erdc"):
        enum_erdc(args, log)
    if args.only in ("", "ia"):
        enum_ia(args, log)
    log["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    OUT.mkdir(parents=True, exist_ok=True)
    old = json.loads((OUT / "crrel_enumerate_log.json").read_text()) if (OUT / "crrel_enumerate_log.json").exists() else {}
    old.update(log)
    (OUT / "crrel_enumerate_log.json").write_text(json.dumps(old, indent=1))
    print(json.dumps(log)[:3000])


# ---------------------------------------------------------------------------------------------------------------- select
INV_COLS = ["id", "source", "native_id", "uuid", "title", "authors", "year", "series", "report_number", "series_raw", "doi", "ad_number", "subjects", "communities",
            "dc_type", "rights", "publisher", "score", "rules", "selected", "dup_of", "crrel_author", "abstract", "url"]


def cmd_select(args):
    erdc_items = jl_read(APIC / "erdc_items.jsonl")
    comm = collections.defaultdict(list)
    for h in jl_read(APIC / "erdc_hits.jsonl"):
        comm[h["uuid"]].append(h["community"])
    rows = [rec_erdc(it, sorted(set(comm[it["uuid"]]))) for it in erdc_items]
    for d in jl_read(APIC / "ia_items.jsonl"):
        rows.append(rec_ia(d))
    prev = {(r["source"], r["uuid"]): r["id"] for r in read_csv_rows(OUT / "crrel_inventory.csv")}
    started = {r["uuid"] for r in read_csv_rows(OUT / "crrel_manifest.csv") if r.get("uuid")}
    # unique ids (a clash gets the handle number or the source appended); ids of records with a download stay as they are
    cnt = collections.Counter(r["id"] for r in rows if not ((r["source"], r["uuid"]) in prev and r["uuid"] in started))
    for r in rows:
        if r["uuid"] in started and (r["source"], r["uuid"]) in prev:
            r["id"] = prev[(r["source"], r["uuid"])]
        elif cnt[r["id"]] > 1:
            r["id"] = f'{r["id"]}_{r["native_id"].split("/")[-1] if r["source"] == "erdc" else "ia"}'
    # de-duplicate: an archive.org record whose normalised title and year match an ERDC record is not downloaded again
    erdc_key = {}
    for r in rows:
        if r["source"] == "erdc":
            erdc_key.setdefault(norm_title(r["title"]), []).append(r)
    for r in rows:
        r["dup_of"], r["crrel_author"] = "", r.get("crrel_author", "yes")
        if r["source"] == "ia":
            for e in erdc_key.get(norm_title(r["title"]), []):
                if not r["year"] or not e["year"] or abs(int(r["year"]) - int(e["year"])) <= 1:
                    r["dup_of"] = e["id"]
                    break
    for r in rows:
        ok_author = r["source"] == "erdc" or r["crrel_author"] == "yes"
        r["selected"] = "yes" if (r["rules"] and ok_author and not r["dup_of"]) else "no"
    rows.sort(key=lambda r: (-r["score"], r["source"], r["id"]))
    write_csv(OUT / "crrel_inventory.csv", INV_COLS, rows)
    c = collections.Counter
    sel = [r for r in rows if r["selected"] == "yes"]
    print("found:", len(rows), "by source:", dict(c(r["source"] for r in rows)))
    print("archive.org records that duplicate an ERDC record:", sum(1 for r in rows if r["dup_of"]))
    print("selected:", len(sel), "by source:", dict(c(r["source"] for r in sel)), "by series:", dict(c(r["series"] or "-" for r in sel)))
    print("selected by rule:", dict(c(x.split(" ")[0] for r in sel for x in r["rules"].split("; "))))
    print("selected by decade:", sorted(c((int(r["year"]) // 10 * 10) if r["year"] else 0 for r in sel).items()))
    print("archive.org records without CRREL / SIPRE / ACFEL as author, not selected:", sum(1 for r in rows if r["source"] == "ia" and r["crrel_author"] == "no"))


# ----------------------------------------------------------------------------------------------------------------- files
FILES_COLS = ["id", "source", "uuid", "bundle", "bitstream_uuid", "name", "bytes", "format", "kind", "url", "md5", "note"]


def selected_rows(args):
    rows = read_csv_rows(OUT / "crrel_inventory.csv")
    if args.ids:
        want = set(args.ids.split(","))
        sel = [r for r in rows if r["id"] in want]
    else:
        sel = [r for r in rows if r["selected"] == "yes"]
        if args.source:
            sel = [r for r in sel if r["source"] == args.source]
    sel.sort(key=lambda r: (-int(r["score"] or 0), r["id"]))
    return sel[:args.limit] if args.limit else sel


def cmd_files(args):
    sel = selected_rows(args)
    done = {r["uuid"] for r in read_csv_rows(OUT / "crrel_files.csv")}
    todo = [r for r in sel if r["uuid"] not in done]
    print(f"{len(sel)} selected records, {len(todo)} without a file listing", flush=True)
    Pe, Pi = PF.Polite(delay=args.delay), PF.Polite(delay=args.ia_delay)
    stats = collections.Counter()
    for k, r in enumerate(todo, 1):
        rows = []
        if r["source"] == "erdc":
            st, j, note = Pe.get_json(f"{ERDC_API}/core/items/{r['uuid']}/bundles", {"embed": "bitstreams", "embed.size": "bitstreams=100", "size": 20}, retries=3)
            if st != "ok" or not j:
                stats["error:" + st] += 1
                print(f"{r['id']}: {st} {note}", flush=True)
                if Pe.stopped():
                    print("ERDC host stopped:", Pe.stopped())
                    break
                continue
            for b in (j.get("_embedded") or {}).get("bundles", []):
                bs = (((b.get("_embedded") or {}).get("bitstreams") or {}).get("_embedded") or {}).get("bitstreams", [])
                for x in bs:
                    nm = x.get("name", "")
                    rows.append({"id": r["id"], "source": "erdc", "uuid": r["uuid"], "bundle": b.get("name", ""), "bitstream_uuid": x.get("uuid", ""), "name": nm,
                                 "bytes": x.get("sizeBytes", ""), "kind": "pdf" if nm.lower().endswith(".pdf") else ("text" if nm.lower().endswith(".txt") else "other"),
                                 "url": f'{ERDC_API}/core/bitstreams/{x.get("uuid", "")}/content', "md5": (x.get("checkSum") or {}).get("value", "")})
        else:
            st, j, note = Pi.get_json(f"{IA}/metadata/{r['native_id']}", retries=3)
            if st != "ok" or not j:
                stats["error:" + st] += 1
                print(f"{r['id']}: {st} {note}", flush=True)
                if Pi.stopped():
                    print("archive.org host stopped:", Pi.stopped())
                    break
                continue
            md = j.get("metadata") or {}
            restricted = str(md.get("access-restricted-item", "")).lower() == "true" or j.get("is_dark")
            for f in j.get("files", []):
                nm = f.get("name", "")
                if nm.lower().endswith(".pdf") and f.get("source") in ("original", "derivative", None):
                    rows.append({"id": r["id"], "source": "ia", "uuid": r["uuid"], "bundle": "ORIGINAL" if f.get("source") == "original" else "DERIVATIVE", "name": nm,
                                 "bytes": f.get("size", ""), "format": f.get("format", ""), "kind": "pdf", "url": f"{IA}/download/{r['native_id']}/{nm}",
                                 "md5": f.get("md5", ""), "note": "access-restricted item (lending)" if restricted else ""})
        if not rows:
            rows.append({"id": r["id"], "source": r["source"], "uuid": r["uuid"], "bundle": "-", "name": "(no files)", "kind": "none"})
        append_csv(OUT / "crrel_files.csv", FILES_COLS, rows)
        stats["records"] += 1
        if k % 50 == 0:
            print(f"{k}/{len(todo)} {dict(stats)}", flush=True)
    print("files listing:", dict(stats))


# ------------------------------------------------------------------------------------------------------------- download
MAN_COLS = ["id", "source", "uuid", "name", "bytes", "sha256", "status", "http", "url", "dest", "licence", "note", "utc"]


def pick_pdf(files, source):
    pdfs = [f for f in files if f["kind"] == "pdf" and "restricted" not in (f.get("note") or "")]
    if source == "erdc":
        pdfs = [f for f in pdfs if f["bundle"] == "ORIGINAL"]
        return sorted(pdfs, key=lambda f: -int(f["bytes"] or 0))[:1]
    order = {"Text PDF": 0, "Image Container PDF": 1}
    pdfs.sort(key=lambda f: (order.get(f.get("format"), 2), int(f["bytes"] or 0)))
    return pdfs[:1]


def cmd_download(args):
    now = lambda: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    sel = selected_rows(args)
    byu = collections.defaultdict(list)
    for r in read_csv_rows(OUT / "crrel_files.csv"):
        byu[r["uuid"]].append(r)
    prior = {r["uuid"]: r for r in read_csv_rows(OUT / "crrel_manifest.csv") if r["status"] in ("ok", "ok_unwrapped")}
    inv = {r["uuid"]: r for r in read_csv_rows(OUT / "crrel_inventory.csv")}
    PDFD = DATA / "pdf" / "crrel"
    PDFD.mkdir(parents=True, exist_ok=True)
    Pe, Pi = PF.Polite(delay=args.delay), PF.Polite(delay=args.ia_delay)
    stats = collections.Counter()
    t0 = time.time()
    for k, r in enumerate(sel, 1):
        if r["uuid"] not in byu or r["uuid"] in prior and Path(prior[r["uuid"]]["dest"]).exists():
            stats["skipped_no_listing_or_done"] += 1
            continue
        P = Pe if r["source"] == "erdc" else Pi
        if P.stopped():
            continue
        pick = pick_pdf(byu[r["uuid"]], r["source"])
        licence = (f"ERDC Knowledge Core record: '{r['rights']}'; {PUBLIC}" if r["source"] == "erdc"
                   else f"archive.org DTIC mirror (publicly released report); {PUBLIC}; licenseurl: {r['rights'] or 'not given'}")
        if not pick:
            append_csv(OUT / "crrel_manifest.csv", MAN_COLS, [{"id": r["id"], "source": r["source"], "uuid": r["uuid"], "name": "(none)", "status": "no_pdf_in_record",
                                                              "licence": licence, "note": "no PDF bitstream readable by scripts", "utc": now()}])
            stats["no_pdf"] += 1
            continue
        f = pick[0]
        dest = PDFD / f"{r['id']}.pdf"
        size = int(f["bytes"] or 0)
        row = {"id": r["id"], "source": r["source"], "uuid": r["uuid"], "name": f["name"], "bytes": size, "url": f["url"], "dest": str(dest), "licence": licence, "utc": now()}
        if size > args.max_pdf_mb * 1e6:
            row.update(status="too_big", note=f"{size / 1e6:.0f} MB > cap {args.max_pdf_mb:.0f} MB")
            stats["too_big"] += 1
        elif args.dry_run:
            print("would fetch", r["id"], f["url"], size)
            continue
        else:
            res = P.get(f["url"], accept="application/pdf,*/*;q=0.5", max_bytes=int(args.max_pdf_mb * 1e6) + 1000, magic=b"%PDF-", dest=dest, retries=2)
            row.update(status=res.status, http=res.http, sha256=res.get("sha256", ""), note=res.note or "")
            if res.status == "ok":
                row["bytes"] = res.get("bytes", size)
                if PF.strip_macbinary(dest):
                    row.update(status="ok_unwrapped", note="128-byte MacBinary header removed", bytes=dest.stat().st_size, sha256=sha256_file(dest))
                stats["pdf_ok"] += 1
            else:
                stats[res.status] += 1
        append_csv(OUT / "crrel_manifest.csv", MAN_COLS, [row])
        if k % 25 == 0:
            print(f"{k}/{len(sel)} {dict(stats)} {time.time() - t0:.0f} s", flush=True)
    print("download:", dict(stats), "stopped:", Pe.stopped(), Pi.stopped())


# --------------------------------------------------------------------------------------------------------------------- lists
DOC_COLS = ["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty"]
HELPER_COLS = ["priority", "doc_id", "doi", "title", "authors", "year", "journal", "language", "abstract_screen", "families", "why_not_retrieved",
               "url_tried", "save_as", "tdm_attempts"]


def label_of(r):
    if r["source"] == "erdc" and r["series"] and r["report_number"]:
        return f"{r['series']} {r['report_number']} (U.S. Army CRREL; ERDC Knowledge Core)"
    if r["source"] == "ia":
        return f"DTIC {r['ad_number']} (U.S. Army CRREL report; archive.org DTIC mirror)"
    return "U.S. Army CRREL report (ERDC Knowledge Core)"


def cmd_lists(args):
    inv = read_csv_rows(OUT / "crrel_inventory.csv")
    sel = [r for r in inv if r["selected"] == "yes"]
    files = collections.defaultdict(list)
    for r in read_csv_rows(OUT / "crrel_files.csv"):
        files[r["uuid"]].append(r)
    man = read_csv_rows(OUT / "crrel_manifest.csv")
    last = {}
    for m in man:
        last[m["uuid"]] = m
    pdf_dir = DATA / "pdf" / "crrel"
    on_disk = {p.stem for p in pdf_dir.glob("*.pdf") if p.stat().st_size > 1000} if pdf_dir.exists() else set()
    docs = [{"doc_id": f"crrel:{r['id']}", "corpus": "crrel", "inventory_id": r["id"], "doi": r["doi"], "title": r["title"], "authors": r["authors"], "year": r["year"],
             "journal": label_of(r), "language": "en", "doctype": "report", "institution": "U.S. Army Cold Regions Research and Engineering Laboratory (and predecessors SIPRE, ACFEL)",
             "specialty": ""} for r in sel if r["id"] in on_disk]
    DL = PSDB / "hpc" / "extract_doc_lists" / "crrel.csv"
    write_csv(DL, DOC_COLS, docs)
    size_ok = {m["uuid"]: int(m["bytes"] or 0) for m in man if m["status"] in ("ok", "ok_unwrapped")}
    rep = [{"id": r["id"], "source": r["source"], "series": r["series"], "report_number": r["report_number"], "year": r["year"], "title": r["title"], "authors": r["authors"],
            "doi": r["doi"], "ad_number": r["ad_number"], "communities": r["communities"], "rules": r["rules"],
            "pdf_downloaded": "yes" if r["id"] in on_disk else "no", "pdf_bytes": size_ok.get(r["uuid"], ""), "url": r["url"]}
           for r in sorted(sel, key=lambda r: (r["source"], r["series"], int(r["year"] or 0), r["id"]))]
    write_csv(OUT / "crrel_selected_report.csv", ["id", "source", "series", "report_number", "year", "title", "authors", "doi", "ad_number", "communities", "rules",
                                                   "pdf_downloaded", "pdf_bytes", "url"], rep, bom=True)
    helpers, why_count = [], collections.Counter()
    for r in sel:
        if r["id"] in on_disk:
            continue
        m = last.get(r["uuid"], {})
        st = m.get("status", "")
        if r["uuid"] not in files:
            why, prio = "not yet listed (files step not run for this record)", 3
        elif st == "no_pdf_in_record" or not any(f["kind"] == "pdf" for f in files[r["uuid"]]):
            why, prio = "no PDF in the repository record (paper copy; ask the ERDC library or the CRREL library)", 2
        elif st == "http_401":
            why, prio = "the repository asks for a login for this record (restricted or embargoed item); no login was attempted: ask the ERDC library or CRREL", 2
        elif st.startswith(("http_403", "robots", "bot_check")):
            why, prio = f"the repository refused the script ({st}): download in a browser", 1
        elif st == "too_big":
            why, prio = f"file above the size cap ({m.get('note')}): download by hand", 3
        else:
            why, prio = f"not retrieved ({st or 'not attempted yet'})", 3
        why_count[why.split(" (")[0].split(":")[0]] += 1
        helpers.append({"priority": prio, "doc_id": f"crrel:{r['id']}", "doi": r["doi"], "title": r["title"], "authors": r["authors"], "year": r["year"],
                        "journal": label_of(r), "language": "en", "abstract_screen": "not screened (selected by metadata rules)", "families": "",
                        "why_not_retrieved": why, "url_tried": r["url"], "save_as": f"crrel_{r['id']}.pdf", "tdm_attempts": st})
    helpers.sort(key=lambda h: (h["priority"], h["year"] or 0))
    write_csv(OUT / "helpers_crrel.csv", HELPER_COLS, helpers, bom=True)
    c = collections.Counter
    text_dir = DATA / "text" / "crrel"
    ocr_man, needs = read_csv_rows(OUT / "ocr_crrel_manifest.csv"), read_csv_rows(OUT / "needs_ocr_crrel.csv")
    ext_sum = json.loads((OUT / "summary_extract_text_crrel.json").read_text()) if (OUT / "summary_extract_text_crrel.json").exists() else {}
    elog = json.loads((OUT / "crrel_enumerate_log.json").read_text()) if (OUT / "crrel_enumerate_log.json").exists() else {}
    ok = [m for m in last.values() if m["status"] in ("ok", "ok_unwrapped")]                         # the latest row of every record
    app_rec = {}
    for r in sel:
        ex = sorted({f["name"].rsplit(".", 1)[-1].lower() for f in files.get(r["uuid"], []) if f["bundle"] == "ORIGINAL" and f["kind"] == "other" and "." in f["name"]})
        if ex:
            app_rec[r["uuid"]] = ex
    summary = {
        "source": "US Army CRREL / SIPRE / ACFEL reports",
        "found": {"records_total": len(inv), "by_source": dict(c(r["source"] for r in inv)),
                  "erdc_communities": elog.get("erdc_communities"), "archive_org_queries": elog.get("ia_queries"),
                  "archive_org_records_that_duplicate_an_erdc_record": sum(1 for r in inv if r["dup_of"])},
        "selected": {"records": len(sel), "by_source": dict(c(r["source"] for r in sel)), "by_series": dict(c(r["series"] or "-" for r in sel)),
                     "by_rule": dict(c(x.split(" ")[0] for r in sel for x in r["rules"].split("; "))),
                     "by_decade": dict(sorted(c(str((int(r["year"]) // 10 * 10) if r["year"] else "n/a") for r in sel).items()))},
        "with_digital_appendices": {
            "note": "CRREL reports are PDF documents; an ERDC record can carry further files (data sets, spreadsheets, archives) in its ORIGINAL bundle, the record's TEXT bundle is DSpace's own text copy of the PDF",
            "selected_records_with_a_non_pdf_original_file": len(app_rec), "by_extension": dict(c(e for v in app_rec.values() for e in v)),
            "selected_records_with_a_dspace_text_copy": sum(1 for r in sel if any(f["bundle"] == "TEXT" for f in files.get(r["uuid"], []))),
            "ids_with_non_pdf_files": sorted(r["id"] for r in sel if r["uuid"] in app_rec)},
        "downloaded": {"pdfs_ok": len(ok), "bytes": sum(int(m["bytes"] or 0) for m in ok), "macbinary_headers_removed": sum(m["status"] == "ok_unwrapped" for m in man),
                       "by_status": dict(c(m["status"] for m in last.values())), "by_source": dict(c(m["source"] for m in ok))},
        "text": {"documents_with_text": len(list(text_dir.glob("*.txt"))) if text_dir.exists() else 0, "extract_text_summary": ext_sum},
        "ocr": {"documents_needing_ocr (no text layer)": len(needs), "ocr_manifest_rows": len(ocr_man), "ocr_pages": sum(int(m.get("pages_ocr") or 0) for m in ocr_man)},
        "blocked_to_helpers_list": {"file": "hpc/out/helpers_crrel.csv", "rows": len(helpers), "by_reason": dict(why_count)},
        "routes": {"erdc": "ERDC Knowledge Core REST API + OAI-PMH usable (Crawl-delay 10 s obeyed); front end behind reCAPTCHA, not used",
                   "archive_org": "usable (advancedsearch, metadata, download); robots.txt allows",
                   "dtic": "apps.dtic.mil answers HTTP 403 to scripts (robots.txt included): blocked, not worked around; the DTIC mirror on archive.org is used instead",
                   "hathitrust": "babel / catalog / www.hathitrust.org answer with a Cloudflare 'Just a moment' bot check (robots.txt included): automated download not possible, not worked around"},
        "licence": PUBLIC + "; ERDC records state 'Approved for public release; distribution is unlimited'; works of contractors or universities may carry their own copyright (not checked per record)",
        "access": {"user_agent": PF.UA, "email_in_requests": False, "erdc_crawl_delay_s": (elog.get("erdc_robots") or {}).get("erdc-library.erdc.dren.mil", {}).get("crawl_delay")},
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (OUT / "summary_crrel.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: summary[k] for k in ("found", "selected", "downloaded", "blocked_to_helpers_list")}, indent=1, ensure_ascii=False)[:3500])
    print("doc list rows:", len(docs), "->", DL)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("communities", cmd_communities), ("enumerate", cmd_enumerate), ("select", cmd_select), ("files", cmd_files), ("download", cmd_download),
                     ("lists", cmd_lists)):
        q = sub.add_parser(name)
        q.add_argument("--delay", type=float, default=2.5, help="seconds between two requests to one host (the ERDC Crawl-delay of 10 s overrides it)")
        q.add_argument("--ia-delay", type=float, default=2.5)
        q.add_argument("--only", default="", help="enumerate: erdc | ia")
        q.add_argument("--source", default="", help="files / download: erdc | ia")
        q.add_argument("--ids", default="")
        q.add_argument("--limit", type=int, default=0)
        q.add_argument("--max-pages", type=int, default=0, help="enumerate: at most this many pages per community / query (tests and small probes)")
        q.add_argument("--max-pdf-mb", type=float, default=150.0)
        q.add_argument("--dry-run", action="store_true")
        q.set_defaults(fn=fn)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
