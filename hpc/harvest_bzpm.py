#!/usr/bin/env python3
"""Harvest the AWI report series "Berichte zur Polar- und Meeresforschung" (BzPM; until 1999 "Berichte zur Polarforschung",
BzP; about 770 volumes since 1981, open access on EPIC) for permafrost sample tables. No logins.

These are DOCUMENTS, so they go to the text pipeline (hpc/extract_text.py -> hpc/screen_fulltext.py), not to the dataset pipeline.

  list      EPIC OAI-PMH (https://epic.awi.de/cgi/oai2, metadataPrefix awi, set type = reports_on_polar_and_marine_research)
            -> hpc/out/bzpm_volumes.csv  (volume, doc_id, year, title, authors, abstract, keywords, report type, divisions,
            campaigns, EPIC id, DOI, PDF url(s), lexical selection flags)
  select    lexical selection + local-LLM title screening (python hpc/screen_discovery.py --task bzpm -> hpc/out/bzpm_screen.jsonl)
            -> hpc/out/bzpm_selected.csv (terrestrial permafrost / Arctic land / ground ice / coastal permafrost volumes)
  download  selected PDFs -> $DATA/pdf/bzpm/<volume>.pdf (further documents of a volume: <volume>_d2.pdf ...), manifest
            hpc/out/bzpm_pdf_manifest.csv, polite (>= 2 s between requests to epic.awi.de), resumable
  summary   counts for the hand-over: volumes, selected, downloaded, text extracted, screened with sample tables
            -> hpc/out/summary_bzpm.json, hpc/out/bzpm_fulltext_screen.csv

Next steps (Albedo):  hpc/jobs/bzpm_text.sbatch  (extract_text.py --corpus bzpm)  then  hpc/jobs/screen_fulltext.sbatch
(SCREEN_DIRS includes $DATA/text/bzpm; doc_id = bzpm:<volume>).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import discovery_lib as L                                       # noqa: E402
from discovery_lib import Http, log                             # noqa: E402

OAI = "https://epic.awi.de/cgi/oai2"
SET_BZPM = "747970653D7265706F7274735F6F6E5F706F6C61725F616E645F6D6172696E655F7265736561726368"   # hex of type=reports_on_polar_and_marine_research
EPIC = "https://epic.awi.de"
VOL_FIELDS = ["volume", "doc_id", "series", "year", "title", "authors", "abstract", "keywords", "report_type", "institution", "divisions",
              "campaigns", "platforms", "programs", "geo_locations", "pages", "doi", "epic_id", "epic_url", "handle", "n_documents",
              "pdf_url", "pdf_urls", "issn", "in_inventory", "lex_permafrost", "lex_arctic_land", "lex_marine", "lex_select", "lex_reason"]

PERM_RX = re.compile(
    r"permafrost|ground[\s-]?ice|ice[\s-]?wedge|thermokarst|periglacial|cryolith|cryogen|cryostrat|cryosol|active layer|"
    r"frozen (?:ground|soil)|dauerfrost|bodeneis|eiskeil|kryolith|kryogen|kryosol|kryoturb|tundra|\bthaw|coastal erosion|"
    r"k[uü]stenerosion|polygon|yedoma|ice complex|gefrorene|frostmuster|frost[\s-]?(?:heave|mound|crack)|permafrostb", re.I)
# permafrost signals in the catalogue metadata (AWI research section, programme, campaign codes such as RU-Land_2019_Batagay)
META_RX = re.compile(r"permafrost|periglacial|peta-?carb|terrestrial environmental systems|-land_\d{4}|carboperm|polygon|thermokarst", re.I)
CRUISE_RX = re.compile(r"cruise|\bRV\b|R/V|research vessel|polarstern|poseidon|akademik|\bark-[ivx]+|\bps\d{2,3}\b|merian|amundsen|triton|"
                       r"heincke|\bmeteor\b|\bsonne\b", re.I)
ARCTIC_LAND_RX = re.compile(
    r"siberia|sibirien|\blena\b|laptev|laptew|yakut\w*|jakut\w*|\bsakha\b|ta[iy]myr|tajmyr|kolyma|beringia|bykovsk\w*|samoy?lov|samoilov|"
    r"mackenzie|beaufort|herschel|yukon|alaska|svalbard|spitsbergen|spitzbergen|franz josef|novaya zemlya|nowaja|severnaya|"
    r"new siberian|neusibirisch\w*|kotelny|wrangel|chukot\w*|tschuktsch\w*|yamal|jamal|gydan|canadian arctic|banks island|"
    r"ellesmere|north slope|barrow|tiksi|khatanga|chatanga|olenek|anabar|indigirka|yenisei|jenissei|taiga|east siberian|"
    r"russian[\s-]german|russisch-deutsch\w*|deutsch-russisch\w*|arctic coast|arktische k[uü]ste|nunavut|northwest territories|"
    r"greenland|gr[oö]nland|iceland|island\b.*arctic|mongolia|tibet", re.I)
TERR_RX = re.compile(
    r"soil|sediment|geolog|geomorph|terrestrial|\bland\b|coast|k[uü]ste|lowland|delta|river|lake|\bsee\b|boden|b[oö]den|landscape|"
    r"landschaft|vegetation|pal(?:a)?eo|holocene|pleistocene|quaternary|quart[aä]r|environmental history|climate history|carbon|"
    r"methane|greenhouse|polygon|expedition|ecosystem|permafrost|ice", re.I)
MARINE_RX = re.compile(
    r"antarc\w*|weddell|bellingshausen|southern ocean|krill|zooplankton|phytoplankton|\bfish\b|benthi\w+|benthos|sea[\s-]?ice|meereis|"
    r"oceanograph\w*|hydrograph\w*|polynya|atmospher\w*|ozone|radiation|glacier|gletscher|ice[\s-]?core|ice sheet|neumayer|"
    r"seafloor|sea floor|magnet\w*|seismic|gravity|geophys\w*|bathymetr\w*|iron fertili\w*|coral|foraminifer\w*|diatom\w*|"
    r"plankton|whale|seal\b|seabird|penguin|stratosph\w*|troposph\w*|spurengas\w*|aerosol\w*|ozon\w*|amphipod\w*|kryopelag\w*|"
    r"tagebuch|diaries|diary", re.I)


# --------------------------------------------------------------------------------------------- EPIC OAI-PMH
def lname(e):
    return e.tag.split("}")[-1]


def kids(e, name):
    return [c for c in e if lname(c) == name]


def ctext(e, name):
    k = kids(e, name)
    return (k[0].text or "").strip() if k else ""


def values(e, group):
    out = []
    for g in kids(e, group):
        for item in g:
            out += [(x.text or "").strip() for x in item if lname(x) == "value" and x.text]
    return out


def parse_eprint(e):
    eid = ctext(e, "eprintid")
    doi = ctext(e, "doi")
    vol = ctext(e, "volume")
    year = ctext(e, "date")[:4]
    authors = []
    for cs in kids(e, "creators"):
        for c in cs:
            ln, fn = ctext(c, "lastName"), ctext(c, "firstName")
            if ln:
                authors.append(f"{ln}, {fn}".strip(", "))
    docs = []
    for ds in kids(e, "documents"):
        for d in ds:
            fp, fn = ctext(d, "filepath"), ctext(d, "filename")
            if fn:
                pos = fp.rstrip("/").rsplit("/", 1)[-1] if fp else "1"
                docs.append({"name": fn, "url": f"{EPIC}/id/eprint/{eid}/{pos}/{urllib.parse.quote(fn)}", "handle": ctext(d, "document_handle")})
    typ = kids(e, "type")
    series = "BzPM"
    m = re.search(r"BzP(M)?_(SH_)?", doi, re.I)
    if m:
        series = ("BzPM" if m.group(1) else "BzP") + ("_SH" if m.group(2) else "")
    elif re.search(r"Polarforschung \(", ctext(e, "publication")):
        series = "BzP"
    kw = ctext(e, "keywords") or "; ".join(values(e, "keywords"))
    return {"epic_id": eid, "doi": doi, "volume_raw": vol, "year": year, "title": re.sub(r"\s+", " ", ctext(e, "title")),
            "authors": "; ".join(authors), "abstract": re.sub(r"\s+", " ", ctext(e, "abstract")), "keywords": kw,
            "report_type": ctext(e, "reportType"), "institution": ctext(e, "institution"),
            "divisions": "; ".join(values(e, "divisions")), "campaigns": "; ".join(values(e, "campaigns")),
            "platforms": "; ".join(values(e, "platforms")), "programs": "; ".join(values(e, "programs")),
            "geo_locations": "; ".join(v for v in values(e, "geoLocations") if v != "N/A"), "pages": ctext(e, "pages"),
            "handle": ctext(e, "abstractHandle"), "issn": ctext(e, "issn"), "docs": docs, "series": series,
            "epic_url": f"{EPIC}/id/eprint/{eid}/"}


def harvest_oai(http, limit=0):
    recs, token, page = [], None, 0
    while True:
        params = {"verb": "ListRecords", "resumptionToken": token} if token else {"verb": "ListRecords", "metadataPrefix": "awi", "set": SET_BZPM}
        r = http.get(OAI, params=params, repo="bzpm", timeout=180, max_age_days=14)
        root = ET.fromstring(r.body)
        n = 0
        for rec in root.iter():
            if lname(rec) == "eprint":
                recs.append(parse_eprint(rec))
                n += 1
        page += 1
        m = re.search(rb"<resumptionToken[^>]*>([^<]+)</resumptionToken>", r.body)
        log(f"   page {page}: {n} records (total {len(recs)})")
        token = m.group(1).decode("utf-8") if m else None
        if not token or (limit and len(recs) >= limit):
            break
    return recs


def volume_key(rec):
    v = rec["volume_raw"]
    if v.isdigit():
        return f"{int(v):04d}"
    m = re.search(r"BzP(?:M)?_(\d{3,4})_(\d{4})", rec["doi"], re.I)
    if m:
        return f"{int(m.group(1)):04d}"
    m = re.search(r"BzP_SH_(\d+)_(\d{4})", rec["doi"], re.I)
    if m:
        return f"SH{int(m.group(1)):02d}"
    return f"E{rec['epic_id']}"


def lexical(rec):
    """(select, permafrost signal, arctic land, marine, reason). Inclusive on purpose: the full-text screening decides later."""
    title_abs = " ".join([rec["title"], rec["abstract"], rec["keywords"]])
    meta = " ".join([rec["divisions"], rec["programs"], rec["campaigns"], rec["geo_locations"], rec["institution"]])
    perm_text, perm_meta = bool(PERM_RX.search(title_abs)), bool(META_RX.search(meta))
    arctic = bool(ARCTIC_LAND_RX.search(title_abs + " " + rec["campaigns"] + " " + rec["geo_locations"]))
    marine = bool(MARINE_RX.search(rec["title"])) or bool(CRUISE_RX.search(rec["title"]))
    terr = bool(TERR_RX.search(title_abs))
    antarctic = bool(re.search(r"antarc|weddell|neumayer|\bANT-", title_abs + " " + rec["campaigns"], re.I)) and not arctic
    perm_in_title = bool(re.search(r"permafrost|ground ice|thermokarst|active layer|periglacial|tundra|polygon|frozen|\bthaw|yedoma|"
                                  r"dauerfrost|kryo|eiskeil|bodeneis", rec["title"], re.I))
    if perm_text and not antarctic and (perm_in_title or not marine or perm_meta):
        return True, True, arctic, marine, "permafrost / periglacial vocabulary in title, abstract or keywords"
    if perm_meta and not antarctic:
        return True, True, arctic, marine, "AWI permafrost division / programme / land campaign"
    if arctic and terr and not marine:
        return True, perm_text, arctic, marine, "Arctic land region + terrestrial vocabulary"
    if arctic and rec["report_type"] in ("expReports",) and not marine:
        return True, perm_text, arctic, marine, "Arctic expedition report"
    return False, perm_text or perm_meta, arctic, marine, ""


def inventory_dois(psdb):
    p = psdb / "harvest_literature" / "inventory.csv"
    out = {}
    if p.exists():
        for r in L.iter_csv(p):
            d = (r.get("doi") or "").lower()
            if "10.2312/bzp" in d or "10.48433/bzp" in d:
                out[d] = r.get("inventory_id", "")
    return out


# --------------------------------------------------------------------------------------------- stages
def paths(a):
    out = Path(a.out) if a.out else L.OUT
    data = Path(a.data) if a.data else L.DATA
    d = {"out": out, "data": data, "cache": data / "bzpm" / "cache", "pdf": data / "pdf" / "bzpm", "text": data / "text" / "bzpm"}
    for k in ("out", "cache", "pdf"):
        d[k].mkdir(parents=True, exist_ok=True)
    return d


def stage_list(a):
    P = paths(a)
    http = Http(cache_dir=P["cache"], refresh=a.refresh)
    log("harvesting EPIC OAI-PMH (awi format) for the BzPM set")
    recs = harvest_oai(http, a.limit)
    inv = inventory_dois(L.PSDB)
    seen, rows = Counter(), []
    for r in recs:
        v = volume_key(r)
        seen[v] += 1
        if seen[v] > 1:
            v = f"{v}_{r['epic_id']}"
        sel, perm, arctic, marine, why = lexical(r)
        urls = [d["url"] for d in r["docs"] if d["name"].lower().endswith(".pdf")] or [d["url"] for d in r["docs"]]
        rows.append({"volume": v, "doc_id": f"bzpm:{v}", "series": r["series"], "year": r["year"], "title": r["title"], "authors": r["authors"],
                     "abstract": r["abstract"], "keywords": r["keywords"], "report_type": r["report_type"], "institution": r["institution"],
                     "divisions": r["divisions"], "campaigns": r["campaigns"], "platforms": r["platforms"], "programs": r["programs"],
                     "geo_locations": r["geo_locations"], "pages": r["pages"], "doi": r["doi"], "epic_id": r["epic_id"],
                     "epic_url": r["epic_url"], "handle": r["handle"], "n_documents": len(r["docs"]), "pdf_url": urls[0] if urls else "",
                     "pdf_urls": " | ".join(urls), "issn": r["issn"], "in_inventory": inv.get((r["doi"] or "").lower(), ""),
                     "lex_permafrost": perm, "lex_arctic_land": arctic, "lex_marine": marine, "lex_select": sel, "lex_reason": why})
    rows.sort(key=lambda r: (r["year"], r["volume"]))
    L.write_csv(P["out"] / "bzpm_volumes.csv", rows, VOL_FIELDS)
    st = {"volumes": len(rows), "by_series": dict(Counter(r["series"] for r in rows)), "by_report_type": dict(Counter(r["report_type"] for r in rows)),
          "year_min": min(r["year"] for r in rows if r["year"]), "year_max": max(r["year"] for r in rows if r["year"]),
          "with_abstract": sum(1 for r in rows if r["abstract"]), "with_pdf": sum(1 for r in rows if r["pdf_url"]),
          "duplicate_volume_numbers": sum(1 for v, n in seen.items() if n > 1), "lexical_selected": sum(1 for r in rows if r["lex_select"]),
          "already_in_literature_inventory": sum(1 for r in rows if r["in_inventory"])}
    (P["out"] / "summary_bzpm_list.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    log(json.dumps(st))


def load_llm(P):
    out = {}
    p = P["out"] / "bzpm_screen.jsonl"
    if p.exists():
        for line in open(p, encoding="utf-8"):
            if line.strip():
                j = json.loads(line)
                out[j["key"]] = j
    return out


def stage_select(a):
    P = paths(a)
    rows = L.read_csv(P["out"] / "bzpm_volumes.csv")
    llm = load_llm(P)
    sel = []
    for r in rows:
        j = llm.get(r["volume"], {})
        lab = j.get("relevant", "")
        r["llm_relevant"], r["llm_reason"] = lab, j.get("reason", "")
        lex = r["lex_select"] in ("True", "true", True)
        r["selected"] = bool(lex or lab in ("yes", "likely"))
        r["selected_by"] = "+".join(x for x, ok in (("lexical", lex), ("llm_" + lab, lab in ("yes", "likely"))) if ok)
        if r["selected"]:
            sel.append(r)
    fields = VOL_FIELDS + ["llm_relevant", "llm_reason", "selected", "selected_by"]
    L.write_csv(P["out"] / "bzpm_selected.csv", sel, fields)
    L.write_csv(P["out"] / "bzpm_volumes.csv", rows, fields)
    st = {"volumes": len(rows), "selected": len(sel), "selected_by": dict(Counter(r["selected_by"] for r in sel)),
          "llm_screened": len(llm), "llm_answers": dict(Counter(j.get("relevant") for j in llm.values()))}
    (P["out"] / "summary_bzpm_select.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    log(json.dumps(st))


def stage_download(a):
    P = paths(a)
    stage_select(a)                       # merges the lexical selection with hpc/out/bzpm_screen.jsonl when the GPU screening has run
    sel_path = P["out"] / "bzpm_selected.csv"
    rows = L.read_csv(sel_path)
    if a.limit:
        rows = rows[: a.limit]
    http = Http(cache_dir=P["cache"])
    mf = P["out"] / "bzpm_pdf_manifest.csv"
    fields = ["volume", "doc_id", "file", "url", "status", "bytes", "sha256", "retrieved_utc", "note"]
    stats = Counter()
    max_bytes = a.max_mb * 1_000_000
    sha_seen = {}                         # sha256 -> file name: EPIC lists some volumes twice with the same PDF
    if mf.exists():
        for m in L.read_csv(mf):
            if m.get("sha256") and m.get("status") == "200" and (P["pdf"] / m["file"]).exists():
                sha_seen[m["sha256"]] = m["file"]
    for r in rows:
        urls = [u.strip() for u in (r["pdf_urls"] or "").split("|") if u.strip()]
        if not urls:
            stats["no_url"] += 1
            L.append_csv(mf, [{"volume": r["volume"], "doc_id": r["doc_id"], "status": "no_url", "retrieved_utc": L.now_utc()}], fields)
            continue
        for k, u in enumerate(urls[: a.max_docs]):
            name = f"{r['volume']}.pdf" if k == 0 else f"{r['volume']}_d{k + 1}.pdf"
            dest = P["pdf"] / name
            if dest.exists() and dest.stat().st_size > 1000:
                stats["already_on_disk"] += 1
                continue
            res = http.download(u, dest, max_bytes)
            row = {"volume": r["volume"], "doc_id": r["doc_id"] if k == 0 else f"bzpm:{r['volume']}_d{k + 1}", "file": name, "url": u,
                   "status": res["status"], "bytes": res["bytes"], "sha256": res["sha256"], "retrieved_utc": L.now_utc(), "note": res["note"]}
            if res["sha256"]:
                with open(dest, "rb") as f:
                    if f.read(5) != b"%PDF-":
                        dest.unlink(missing_ok=True)
                        row.update(status="not_pdf", sha256="", note="response was not a PDF")
            if row["sha256"] and row["sha256"] in sha_seen:
                dest.unlink(missing_ok=True)
                row.update(status="duplicate", note=f"same content as {sha_seen[row['sha256']]}; not kept")
                stats["duplicate"] += 1
                L.append_csv(mf, [row], fields)
                continue
            if row["sha256"]:
                sha_seen[row["sha256"]] = name
            stats["ok" if row["sha256"] else "failed"] += 1
            L.append_csv(mf, [row], fields)
            if stats["ok"] and stats["ok"] % 25 == 0:
                log(f"   {stats['ok']} PDFs downloaded")
    log(json.dumps(dict(stats)))
    (P["out"] / "summary_bzpm_download.json").write_text(json.dumps({"selected_volumes": len(rows), **stats}, indent=1), encoding="utf-8")


def stage_summary(a):
    P = paths(a)
    vols = L.read_csv(P["out"] / "bzpm_volumes.csv")
    sel = L.read_csv(P["out"] / "bzpm_selected.csv") if (P["out"] / "bzpm_selected.csv").exists() else []
    pdfs = sorted(p for p in P["pdf"].glob("*.pdf")) if P["pdf"].exists() else []
    txts = sorted(P["text"].glob("*.txt")) if P["text"].exists() else []
    ocr = []
    ocr_p = P["out"] / "needs_ocr_bzpm.csv"
    if ocr_p.exists():
        ocr = L.read_csv(ocr_p)
    screened = {}
    ft = P["out"] / "screen_fulltext.jsonl"
    if ft.exists():
        for line in open(ft, encoding="utf-8"):
            if line.strip():
                j = json.loads(line)
                if j.get("corpus") == "bzpm" or str(j.get("doc_id", "")).startswith("bzpm:"):
                    screened[j["doc_id"]] = j
    by = Counter(j.get("has_sample_tables") for j in screened.values())
    vmap = {r["doc_id"]: r for r in vols}
    out_rows = []
    for did, j in sorted(screened.items()):
        v = vmap.get(did) or vmap.get(did.rsplit("_d", 1)[0], {})
        out_rows.append({"doc_id": did, "volume": v.get("volume", ""), "year": v.get("year", ""), "title": v.get("title", ""),
                         "has_sample_tables": j.get("has_sample_tables"), "where": j.get("where"), "families": ";".join(j.get("families") or []),
                         "sites": j.get("sites"), "n_samples_approx": j.get("n_samples_approx"), "reason": j.get("reason"),
                         "epic_url": v.get("epic_url", ""), "doi": v.get("doi", "")})
    L.write_csv(P["out"] / "bzpm_fulltext_screen.csv", out_rows, ["doc_id", "volume", "year", "title", "has_sample_tables", "where", "families",
                                                                 "sites", "n_samples_approx", "reason", "epic_url", "doi"])
    st = {"volumes_in_series_listed": len(vols), "volumes_selected": len(sel), "pdfs_on_disk": len(pdfs), "texts_extracted": len(txts),
          "needs_ocr": len(ocr), "screened_fulltext": len(screened), "screened_has_sample_tables": dict(by),
          "sample_tables_yes_or_likely": by.get("yes", 0) + by.get("likely", 0), "generated_utc": L.now_utc()}
    (P["out"] / "summary_bzpm.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    log(json.dumps(st))


def main():
    L.utf8_console()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=("list", "select", "download", "summary"))
    ap.add_argument("--out", default="")
    ap.add_argument("--data", default="")
    ap.add_argument("--limit", type=int, default=0, help="tests: stop the listing after N records / download N volumes")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--max-mb", type=int, default=400, help="size cap per PDF")
    ap.add_argument("--max-docs", type=int, default=4, help="max documents downloaded per volume")
    a = ap.parse_args()
    {"list": stage_list, "select": stage_select, "download": stage_download, "summary": stage_summary}[a.stage](a)


if __name__ == "__main__":
    main()
