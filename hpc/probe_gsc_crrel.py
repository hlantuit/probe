"""Small probe job for the GSC (OSTR) and CRREL (ERDC, DTIC, archive.org, HathiTrust) harvesters: what answers, what robots.txt says.

Reads only: robots.txt files, one DSpace item, a few API listings and landing pages. Every request except the robots.txt files goes through
hpc/polite_fetch.py (robots.txt obeyed, >= 1.5 s between two requests to one host, User-Agent = project name only, no e-mail address).
Answers (<= 300 KB each) are kept under $DATA/probe/gsc_crrel/; stdout carries one line per request plus the interesting fields.
  sbatch -J psdb_gsc_probe --qos=30min -t 00:20:00 -c 1 --mem=2G hpc/jobs/fetch.sbatch hpc/probe_gsc_crrel.py [group ...]
Groups: ostr erdc dtic ia hathi (default: all).
"""
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import polite_fetch as PF  # noqa: E402

DATA = Path(os.environ.get("DATA", "."))
OUTD = DATA / "probe" / "gsc_crrel"
OUTD.mkdir(parents=True, exist_ok=True)
P = PF.Polite(delay=1.5)
OSTR_B = "https://ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca/server"
OSTR_F = "https://ostrnrcan-dostrncan.canada.ca"


def show_body(label, res, grep, show):
    body = res.data.decode("utf-8", "replace") if res.data else ""
    (OUTD / f"{label}.txt").write_text(body[:300000], encoding="utf-8")
    print(f"## {label}: {res.status} HTTP {res.http} {len(res.data)} bytes final={str(res.final_url)[:110]} {res.note or ''}", flush=True)
    if grep:
        for m in list(re.finditer(grep, body, re.I))[:12]:
            a = max(0, m.start() - 160)
            print("   >>", body[a:m.end() + 220].replace("\n", " "), flush=True)
    elif show:
        print("   ", body[:show].replace("\n", " | "), flush=True)
    return body


def g(label, url, params=None, grep=None, show=500, accept="*/*"):
    res = P.get(url, params=params, accept=accept, max_bytes=5_000_000)
    return res, show_body(label, res, grep, show)


def robots(label, host):
    """The robots.txt itself is always fetched (it is the rule file); it is shown in full."""
    time.sleep(1.5)
    try:
        r = requests.get(f"https://{host}/robots.txt", headers={"User-Agent": PF.UA}, timeout=(20, 40))
        (OUTD / f"{label}.txt").write_text(r.text[:100000], encoding="utf-8")
        print(f"## {label} ({host}/robots.txt): HTTP {r.status_code} {len(r.content)} bytes", flush=True)
        if r.status_code == 200:
            print("   " + r.text[:2500].replace("\n", " | "), flush=True)
    except Exception as e:                                                       # noqa: BLE001
        print(f"## {label}: ERROR {type(e).__name__}: {str(e)[:200]}", flush=True)


def jg(label, url, params=None):
    res, body = g(label, url, params, show=0, accept="application/json")
    try:
        return json.loads(body) if res.status == "ok" else None
    except ValueError:
        return None


def ostr():
    robots("ostr_front_robots", "ostrnrcan-dostrncan.canada.ca")
    robots("ostr_back_robots", "ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca")
    robots("geoscan_robots", "geoscan.nrcan.gc.ca")
    g("geoscan_root", "https://geoscan.nrcan.gc.ca/", show=300)
    j = jg("ostr_api_root", OSTR_B + "/api")
    if j:
        print("   dspace", j.get("dspaceVersion"), j.get("dspaceServer"))
    it = jg("ostr_item_of4924", OSTR_B + "/api/pid/find", {"id": "hdl:1845/184185"})
    if it:
        print("   item uuid", it.get("uuid"), "type", it.get("type"), "name", it.get("name"))
        for k, v in sorted((it.get("metadata") or {}).items()):
            print("   md", k, "=", json.dumps([x.get("value", "")[:110] for x in v][:3], ensure_ascii=False))
        uid = it.get("uuid")
        bj = jg("ostr_item_bundles", f"{OSTR_B}/api/core/items/{uid}/bundles", {"embed": "bitstreams", "size": 20})
        if bj:
            for b in (bj.get("_embedded") or {}).get("bundles", []):
                bs = ((b.get("_embedded") or {}).get("bitstreams") or {}).get("_embedded", {}).get("bitstreams", [])
                print("   bundle", b.get("name"), "n bitstreams", len(bs) if bs else "(none embedded)")
                for x in bs:
                    print("     bs", x.get("name"), x.get("sizeBytes"), (x.get("checkSum") or {}).get("value", "")[:12], x.get("uuid"),
                          json.dumps((x.get("metadata") or {}).get("dc.description", [{}])[0].get("value", "")[:60]))
    sj = jg("ostr_search_permafrost", OSTR_B + "/api/discover/search/objects", {"query": "permafrost", "dsoType": "ITEM", "size": 2})
    if sj:
        sr = sj["_embedded"]["searchResult"]
        print("   total", sr["page"]["totalElements"])
        for o in sr["_embedded"]["objects"][:2]:
            io = o["_embedded"]["indexableObject"]
            print("   hit", io.get("handle"), io.get("uuid"), json.dumps(sorted((io.get("metadata") or {}).keys())))
    fj = jg("ostr_search_facets", OSTR_B + "/api/discover/facets")
    if fj:
        print("   facet names", [f.get("name") for f in fj.get("_embedded", {}).get("facets", [])])
    cj = jg("ostr_communities", OSTR_B + "/api/core/communities", {"size": 100})
    if cj:
        for c in cj["_embedded"]["communities"]:
            print("   community", c.get("uuid"), c.get("handle"), c.get("name"))
    kj = jg("ostr_collections", OSTR_B + "/api/core/collections", {"size": 100})
    if kj:
        print("   collections total", kj["page"]["totalElements"])
        for c in kj["_embedded"]["collections"]:
            print("   collection", c.get("uuid"), c.get("handle"), c.get("name"), "| archivedItemsCount:", c.get("archivedItemsCount"))
    g("ostr_oai_identify", OSTR_B + "/oai/request", {"verb": "Identify"}, show=900)
    g("ostr_oai_sets", OSTR_B + "/oai/request", {"verb": "ListSets"}, show=1200)
    g("ostr_oai_formats", OSTR_B + "/oai/request", {"verb": "ListMetadataFormats"}, show=900)


def erdc():
    base = "https://erdc-library.erdc.dren.mil"
    robots("erdc_robots", "erdc-library.erdc.dren.mil")
    g("erdc_root", base + "/", show=400)
    g("erdc_server_api", base + "/server/api", show=500)
    g("erdc_oai_identify_jspui", base + "/jspui/oai/request", {"verb": "Identify"}, show=900)
    g("erdc_oai_identify", base + "/oai/request", {"verb": "Identify"}, show=900)
    g("erdc_oai_identify_server", base + "/server/oai/request", {"verb": "Identify"}, show=900)
    g("erdc_oai_sets", base + "/jspui/oai/request", {"verb": "ListSets"}, show=1500)
    g("erdc_hdl", "https://hdl.handle.net/11681/13763", show=300)


def erdc2():
    """ERDC Knowledge Core through its DSpace 7 REST API (the front end sits behind a reCAPTCHA page; the API answered without one)."""
    B = "https://erdc-library.erdc.dren.mil/server"
    cj = jg("erdc_communities", B + "/api/core/communities", {"size": 100})
    if cj:
        print("   communities total", cj["page"]["totalElements"])
        for c in cj["_embedded"]["communities"]:
            print("   community", c.get("uuid"), c.get("handle"), c.get("name"))
    nxt, page, allc = True, 0, []
    while nxt and page < 8:
        kj = jg(f"erdc_collections_{page}", B + "/api/core/collections", {"size": 100, "page": page})
        if not kj:
            break
        allc += kj["_embedded"]["collections"]
        page += 1
        nxt = page < kj["page"]["totalPages"]
    print("   collections total", len(allc))
    for c in allc:
        if re.search(r"report|monograph|crrel|cold|special|technical|paper|note|bulletin|translation", c.get("name", ""), re.I):
            print("   collection", c.get("uuid"), c.get("handle"), c.get("name"))
    g("erdc_oai_sets2", B + "/oai/request", {"verb": "ListSets"}, grep=r"<set><setSpec>[^<]*</setSpec><setName>[^<]*(CRREL|Cold Regions|Research Report|Special Report|Monograph|Technical Report)[^<]*</setName>", show=0)
    sj = jg("erdc_search_permafrost", B + "/api/discover/search/objects", {"query": "permafrost", "dsoType": "ITEM", "size": 3})
    if sj:
        sr = sj["_embedded"]["searchResult"]
        print("   permafrost total", sr["page"]["totalElements"])
        objs = sr["_embedded"]["objects"]
        for o in objs[:3]:
            io = o["_embedded"]["indexableObject"]
            print("   hit", io.get("handle"), io.get("uuid"), io.get("name", "")[:80])
        if objs:
            io = objs[0]["_embedded"]["indexableObject"]
            for k, v in sorted((io.get("metadata") or {}).items()):
                print("   md", k, "=", json.dumps([str(x.get("value", ""))[:100] for x in v][:3], ensure_ascii=False))
            uid = io["uuid"]
            bj = jg("erdc_item_bundles", f"{B}/api/core/items/{uid}/bundles", {"embed": "bitstreams", "size": 20})
            if bj:
                for b in (bj.get("_embedded") or {}).get("bundles", []):
                    bs = ((b.get("_embedded") or {}).get("bitstreams") or {}).get("_embedded", {}).get("bitstreams", [])
                    print("   bundle", b.get("name"), "n bitstreams", len(bs))
                    for x in bs:
                        print("     bs", x.get("name"), x.get("sizeBytes"), x.get("uuid"))
                        if b.get("name") == "ORIGINAL" and str(x.get("name", "")).lower().endswith(".pdf") and not globals().get("_TESTED"):
                            globals()["_TESTED"] = True
                            res = P.get(f"{B}/api/core/bitstreams/{x['uuid']}/content", accept="application/pdf", headers={"Range": "bytes=0-2047"}, max_bytes=100000)
                            print("   RANGE TEST first 2 KB of the PDF:", res.status, res.http, (res.data or b"")[:8], res.note, res.get("final_url"))


def erdc3():
    """ERDC: the CRREL / ACFEL / SIPRE communities, OAI-PMH ListRecords for one community set, and a retry of the discover search."""
    import xml.etree.ElementTree as ET
    B = "https://erdc-library.erdc.dren.mil/server"
    CRREL = "81b728f7-b5ed-4ef8-e053-411ac80adeb3"
    for lbl, uid in (("crrel", CRREL), ("acfel", "713fe4fa-f8ed-4e15-820c-1ecd9a6184a5")):
        kj = jg(f"erdc_{lbl}_collections", f"{B}/api/core/communities/{uid}/collections", {"size": 100})
        if kj:
            print(f"   {lbl}: collections total", kj["page"]["totalElements"])
            for c in kj["_embedded"]["collections"]:
                print("   ", lbl, "collection", c.get("uuid"), c.get("handle"), c.get("name"))
        sj = jg(f"erdc_{lbl}_subcommunities", f"{B}/api/core/communities/{uid}/subcommunities", {"size": 100})
        if sj:
            print(f"   {lbl}: subcommunities total", sj["page"]["totalElements"])
            for c in sj["_embedded"]["subcommunities"]:
                print("   ", lbl, "subcommunity", c.get("uuid"), c.get("handle"), c.get("name"))
    top = jg("erdc_search_top", B + "/api/core/communities/search/top", {"size": 300})
    if top:
        for c in top["_embedded"]["communities"]:
            if re.search(r"snow|sipre|permafrost|arctic|cold|frost|crrel", c.get("name", ""), re.I):
                print("   top community", c.get("uuid"), c.get("handle"), c.get("name")[:100])
    g("erdc_oai_formats", B + "/oai/request", {"verb": "ListMetadataFormats"}, grep=r"<metadataPrefix>[^<]*</metadataPrefix>", show=0)
    res, body = g("erdc_oai_crrel_p1", B + "/oai/request", {"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": "com_11681_1447"}, show=0)
    if res.status == "ok":
        n = body.count("<record>")
        tok = re.search(r"<resumptionToken[^>]*>([^<]*)</resumptionToken>", body)
        tag = re.search(r"<resumptionToken([^>]*)>", body)
        print("   records on page 1:", n, "| resumptionToken attrs:", tag.group(1) if tag else None, "| token:", (tok.group(1)[:80] if tok else None))
        i = body.find("<record>")
        print("   FIRST RECORD:", body[i:i + 1800].replace(chr(10), " "))
    sj = jg("erdc_search_permafrost2", B + "/api/discover/search/objects", {"query": "permafrost", "dsoType": "ITEM", "size": 3, "scope": CRREL})
    if sj:
        sr = sj["_embedded"]["searchResult"]
        print("   permafrost in CRREL community: total", sr["page"]["totalElements"])
        objs = sr["_embedded"]["objects"]
        if objs:
            io = objs[0]["_embedded"]["indexableObject"]
            print("   hit", io.get("handle"), io.get("uuid"), io.get("name", "")[:90])
            for k, v in sorted((io.get("metadata") or {}).items()):
                print("   md", k, "=", json.dumps([str(x.get("value", ""))[:100] for x in v][:3], ensure_ascii=False))
            uid = io["uuid"]
            bj = jg("erdc_item_bundles", f"{B}/api/core/items/{uid}/bundles", {"embed": "bitstreams", "size": 20})
            if bj:
                for b in (bj.get("_embedded") or {}).get("bundles", []):
                    bs = ((b.get("_embedded") or {}).get("bitstreams") or {}).get("_embedded", {}).get("bitstreams", [])
                    print("   bundle", b.get("name"), "n bitstreams", len(bs))
                    for x in bs:
                        print("     bs", x.get("name"), x.get("sizeBytes"), x.get("uuid"))
                        if b.get("name") == "ORIGINAL" and str(x.get("name", "")).lower().endswith(".pdf") and not globals().get("_TESTED"):
                            globals()["_TESTED"] = True
                            r2 = P.get(f"{B}/api/core/bitstreams/{x['uuid']}/content", accept="application/pdf", headers={"Range": "bytes=0-2047"}, max_bytes=100000)
                            print("   RANGE TEST first 2 KB of the PDF:", r2.status, r2.http, (r2.data or b"")[:8], r2.note, r2.get("final_url"))


def dtic():
    for h in ("apps.dtic.mil", "discover.dtic.mil", "www.dtic.mil"):
        robots("dtic_robots_" + h.split(".")[0], h)
    g("dtic_apps_root", "https://apps.dtic.mil/sti/", show=300)
    g("dtic_discover_root", "https://discover.dtic.mil/", show=300)


def ia():
    robots("ia_robots", "archive.org")
    q = '(crrel OR "cold regions research and engineering laboratory")'
    res, body = g("ia_search", "https://archive.org/advancedsearch.php",
                  {"q": q, "fl[]": ["identifier", "title", "year", "mediatype", "collection"], "rows": 8, "output": "json"}, show=1500)
    try:
        print("   numFound", json.loads(body)["response"]["numFound"])
    except Exception:                                                              # noqa: BLE001
        pass


def ia2():
    """archive.org: how many CRREL / SIPRE / ACFEL reports, what their metadata and files look like (the DTIC mirror, collection dticarchive)."""
    qs = {
        "creator_crrel": 'creator:("Cold Regions Research and Engineering") AND mediatype:texts',
        "title_crrel": '(title:CRREL OR title:SIPRE OR title:ACFEL) AND mediatype:texts',
        "dtic_crrel": 'collection:dticarchive AND (creator:("Cold Regions") OR description:CRREL)',
        "permafrost_cold_regions": '(permafrost OR "frozen ground" OR "ground ice") AND (creator:("Cold Regions") OR CRREL OR SIPRE) AND mediatype:texts',
    }
    first_ids = {}
    for k, q in qs.items():
        res, body = g("ia_q_" + k, "https://archive.org/advancedsearch.php",
                      {"q": q, "fl[]": ["identifier", "title", "creator", "year", "collection"], "rows": 6, "output": "json"}, show=0)
        try:
            d = json.loads(body)["response"]
            print(f"   {k}: numFound {d['numFound']}")
            for x in d["docs"][:6]:
                print("     ", x.get("identifier"), "|", str(x.get("title"))[:70], "|", str(x.get("creator"))[:50], "|", x.get("year"), "|", x.get("collection"))
            first_ids[k] = [x["identifier"] for x in d["docs"][:2]]
        except Exception as e:                                                       # noqa: BLE001
            print("   ", k, "parse error", type(e).__name__, body[:200])
    seen = set()
    for k, ids in first_ids.items():
        for ident in ids[:1]:
            if ident in seen:
                continue
            seen.add(ident)
            res, body = g("ia_meta_" + ident[:40], f"https://archive.org/metadata/{ident}", show=0, accept="application/json")
            try:
                m = json.loads(body)
                md = m.get("metadata", {})
                print("   META", ident, json.dumps({kk: (str(vv)[:100]) for kk, vv in md.items() if kk not in ("description",)}, ensure_ascii=False)[:1500])
                print("   DESC", str(md.get("description"))[:300])
                for f in m.get("files", [])[:12]:
                    print("     file", f.get("name"), f.get("format"), f.get("size"))
            except Exception as e:                                                   # noqa: BLE001
                print("   meta error", ident, type(e).__name__)


def hathi():
    for h in ("babel.hathitrust.org", "catalog.hathitrust.org", "www.hathitrust.org"):
        robots("hathi_robots_" + h.split(".")[0], h)
    g("hathi_terms", "https://www.hathitrust.org/terms-of-use", grep=r"(automat|robot|crawl|scrap|bulk|systematic)", show=0)


if __name__ == "__main__":
    groups = sys.argv[1:] or ["ostr", "erdc", "dtic", "ia", "hathi"]
    for gr in groups:
        print(f"==== {gr} {time.strftime('%H:%M:%S')}", flush=True)
        {"ostr": ostr, "erdc": erdc, "erdc2": erdc2, "erdc3": erdc3, "dtic": dtic, "ia": ia, "ia2": ia2, "hathi": hathi}[gr]()
    print("hosts stopped:", P.stopped(), "requests:", P.n_requests)
    print("probe finished", time.strftime("%Y-%m-%dT%H:%M:%S"))
