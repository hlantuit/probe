"""Repository connectors for hpc/discover_repos.py.

Each connector is a generator `conn_<name>(ctx)` yielding normalised records (see mk()). It talks to one public API only
(no logins, no CAPTCHA / bot-check workarounds, polite rate limits through discovery_lib.Http). Connectors for small
regional catalogues (Polar Data Catalogue, NWT Discovery Portal, Yukon, APGC) read the WHOLE catalogue once and keep the
records that match the permafrost / sample vocabulary; connectors for large repositories send keyword queries.

Record = dict with the 13 columns of discovery_candidates.csv (repo, id, doi, title, url, region, bbox, formats, licence,
access, n_files, keywords, abstract) plus x_* extras (x_files, x_year, x_authors, x_kind, x_force, x_note, x_query, ...).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, OrderedDict, defaultdict

import discovery_lib as L
from discovery_lib import (BotCheck, HttpFail, RateLimited, bbox_str, clip, fmt_of, norm_doi, region_from_text, region_of,
                           relevance, strip_html)

# ------------------------------------------------------------------------------------------------ query terms
TERMS_CORE = ["permafrost", "ground ice", "ice wedge", "active layer", "thaw slump", "thermokarst", "cryostratigraphy",
              "pingo", "frozen ground", "frozen soil", "yedoma", "massive ice", "talik", "palsa", "periglacial", "cryosol"]
# regional catalogues are read completely; these words (plus the strong vocabulary) select the records to keep
TERMS_NOTE = ("permafrost, ground ice, active layer, borehole, core, soil, thaw slump, pingo, ice wedge, cryostratigraphy, "
              "geotechnical (lexical filter on the whole catalogue)")


def phrase(t):
    """Multi-word terms are sent as phrases (the search engines would otherwise OR the words)."""
    return f'"{t}"' if " " in t and not t.startswith('"') else t


class Ctx:
    """What a connector needs: the HTTP client, the options and the counters."""

    def __init__(self, http, args):
        self.http, self.args = http, args
        self.limit = int(getattr(args, "limit", 0) or 0)           # stop a connector after this many raw hits (tests)
        self.raw = Counter()                                       # repo -> raw hits read
        self.kept = Counter()
        self.notes = defaultdict(list)
        self.extra = defaultdict(dict)                             # repo -> free-form numbers for the summary

    def note(self, repo, msg):
        self.notes[repo].append(msg)
        L.log(f"  [{repo}] {msg}")

    def cap(self, repo, it):
        for x in it:
            self.raw[repo] += 1
            yield x
            if self.limit and self.raw[repo] >= self.limit:
                return

    def max_per_query(self, default=1000):
        return int(getattr(self.args, "max_per_query", 0) or default)

    def guard(self, repo, label, it):
        """Iterate `it`; a failing query is noted and skipped so that the other queries still run (BotCheck / RateLimited
        are not caught: they stop the connector)."""
        try:
            yield from it
        except (HttpFail, ValueError, KeyError, TypeError) as e:
            self.note(repo, f"{label} failed, skipped: {L.short_exc(e, 160)}")


def mk(repo, rid, title, url="", doi="", abstract="", keywords=(), region="", bbox="", formats=(), licence="",
       access="open", n_files="", **extra):
    kw = []
    for k in keywords or []:
        k = strip_html(str(k))
        if k and k not in kw:
            kw.append(k)
    rec = {"repo": repo, "id": str(rid), "doi": norm_doi(doi) if doi else "", "title": clip(strip_html(title), 500),
           "url": url or "", "region": region or "", "bbox": bbox or "",
           "formats": ";".join(sorted({f for f in formats if f})), "licence": clip(licence, 240), "access": access,
           "n_files": n_files, "keywords": clip("; ".join(kw), 1200), "abstract": clip(strip_html(abstract), 7000)}
    for k, v in extra.items():
        rec["x_" + k] = v
    return rec


def file_entry(name, url, size=None, declared="", md5="", sha256="", note=""):
    return {"name": name, "url": url, "size": size, "fmt": fmt_of(name or url, declared), "md5": md5, "sha256": sha256,
            "note": note}


TERRESTRIAL_RX = re.compile(r"\bsoils?\b|tundra|terrestrial|thaw|frost|peat|catchment|watershed|hillslope|polygon|wetland|"
                            r"ground|geotech|active layer|lowland|upland|periglacial|coastal (?:erosion|bluff|cliff)|bluff|"
                            r"retrogressive", re.I)
NEG_TITLE_RX = re.compile(r"sea[\s-]?ice|ice[\s-]cap|icefield|ice[\s-]field|glacier|ice core|phyto|zooplankton|plankton|bacteri|virus|"
                          r"viral|archaea|pigment|\bfish\b|whale|\bseals?\b|\bbirds?\b|water column|ocean|seawater|\bctd\b|mooring|"
                          r"polynya|aerosol|radiosonde|weather|climate station|\bsnow\b|sea level|atmospher|chlorophyll|nutrient|"
                          r"\bshelf\b|benth|fjord|\bbay\b|marine|sea water|brine", re.I)


def regional_keep(text, title=""):
    """Regional catalogues (polar by construction): keep a record when it has the strong permafrost vocabulary, or a sample-type
    word together with a terrestrial word and no marine / glacier / atmosphere word in the title. -> (keep, strong)"""
    strong, weak = relevance(text)
    if strong:
        return True, True
    if weak and TERRESTRIAL_RX.search(text) and not NEG_TITLE_RX.search(title or ""):
        return True, False
    return False, False


def local(e, name):
    return [c for c in e.iter() if c.tag.split("}")[-1] == name]


def first_text(e, name):
    for c in e.iter():
        if c.tag.split("}")[-1] == name and c.text and c.text.strip():
            return c.text.strip()
    return ""


# ================================================================================================ Polar Data Catalogue
PDC_NS = {"gmd": "http://www.isotc211.org/2005/gmd", "gco": "http://www.isotc211.org/2005/gco"}
PDC_BASE = "https://polardata.ca/api/metadata/xml"
PDC_TERMS = "https://www.polardata.ca/pdcinput/public/termsofuse"


def _pt(e, path):
    x = e.find(path, PDC_NS) if e is not None else None
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_pdc_xml(body):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        root = ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", body))
    for e in root.iter("{%s}MD_Metadata" % PDC_NS["gmd"]):
        fid = _pt(e, "gmd:fileIdentifier/gco:CharacterString")
        m = re.match(r"(\d+)", fid)
        if not m:
            continue
        pid = m.group(1)
        ident = e.find("gmd:identificationInfo/gmd:MD_DataIdentification", PDC_NS)
        if ident is None:
            continue
        title = _pt(ident, "gmd:citation/gmd:CI_Citation/gmd:title/gco:CharacterString")
        abstract, purpose = _pt(ident, "gmd:abstract/gco:CharacterString"), _pt(ident, "gmd:purpose/gco:CharacterString")
        themes, places = [], []
        for kw in ident.findall("gmd:descriptiveKeywords/gmd:MD_Keywords", PDC_NS):
            typ = first_text(kw.find("gmd:type", PDC_NS), "MD_KeywordTypeCode") if kw.find("gmd:type", PDC_NS) is not None else ""
            words = [(x.text or "").strip() for x in kw.findall("gmd:keyword/gco:CharacterString", PDC_NS)]
            (places if typ == "place" else themes).extend(w for w in words if w)
        boxes = []
        for bb in local(ident, "EX_GeographicBoundingBox"):
            vals = [_pt(bb, f"gmd:{n}/gco:Decimal") for n in ("westBoundLongitude", "southBoundLatitude", "eastBoundLongitude", "northBoundLatitude")]
            try:
                boxes.append([float(v) for v in vals])
            except ValueError:
                pass
        bbox = ""
        if boxes:
            bbox = bbox_str(min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        lat, lon = L.bbox_center(bbox)
        cit = _pt(ident, "gmd:citation/gmd:CI_Citation/gmd:otherCitationDetails/gco:CharacterString")
        doi = ""
        for d in L.dois_in(cit + " " + " ".join(e.itertext())):
            if re.match(rf"10\.(5884|21963)/{pid}$", d):
                doi = d
                break
        authors = [(x.text or "").strip() for x in ident.findall(
            "gmd:citation/gmd:CI_Citation/gmd:citedResponsibleParty/gmd:CI_ResponsibleParty/gmd:individualName/gco:CharacterString",
            PDC_NS)]
        cons = " ".join((x.text or "") for x in local(ident, "otherConstraints") + local(ident, "useLimitation") if x.text)
        restricted = bool(re.search(r"restrict|confidential|not (?:publicly )?available|embargo|upon request|on request|permission", cons, re.I))
        begin, end = first_text(ident, "beginPosition"), first_text(ident, "endPosition")
        year = (begin or end or "")[:4]
        yield mk("Polar Data Catalogue", pid, title, url=f"https://www.polardata.ca/pdcsearch/?doi_id={pid}", doi=doi,
                 abstract=" ".join(x for x in (abstract, ("Purpose: " + purpose) if purpose else "") if x),
                 keywords=themes + places, region=("; ".join(places[:3]) or (region_of(lat, lon) if lat is not None else "")),
                 bbox=bbox, formats=[], licence=f"PDC Terms of Use ({PDC_TERMS})",
                 access="request" if restricted else "registration", n_files="",
                 year=year or first_text(e, "dateStamp")[:4], authors="; ".join(a for a in authors if a)[:300],
                 kind="dataset", lat=lat, lon=lon, temporal=f"{begin}/{end}",
                 access_note=("PDC data download needs the PDC Terms of Use click-through (no login); "
                              "not automated here because accepting terms is the PI's decision"
                              + ("; the record's constraints mention a restriction: " + clip(cons, 160) if restricted else "")))


def conn_pdc(ctx):
    """Polar Data Catalogue: the whole ISO-19115 catalogue through its Metadata API (pages of 20, 500 requests a day)."""
    repo, p, n_pages = "Polar Data Catalogue", 0, 0
    max_pages = int(getattr(ctx.args, "pdc_pages", 0) or 0)

    def all_records():
        nonlocal p, n_pages
        while True:
            if max_pages and p >= max_pages:
                return
            try:
                r = ctx.http.get(f"{PDC_BASE}?page={p}", repo="pdc", accept=(200, 404), timeout=120, max_age_days=365)
            except RateLimited as e:
                ctx.note(repo, f"daily quota reached after page {p} ({e}); rerun tomorrow, cached pages are kept")
                return
            if r.status == 404:
                return
            n_pages += 1
            yield from parse_pdc_xml(r.body)
            p += 1

    for rec in ctx.cap(repo, all_records()):
        txt = " ".join([rec["title"], rec["abstract"], rec["keywords"]])
        keep, strong = regional_keep(txt, rec["title"])
        rec["x_strong"] = strong
        if keep:
            yield rec
    ctx.extra[repo]["catalogue_pages"] = n_pages
    ctx.extra[repo]["catalogue_records"] = ctx.raw[repo]


# ================================================================================================ NWT Discovery Portal
CSWNS = {"csw": "http://www.opengis.net/cat/csw/2.0.2", "dc": "http://purl.org/dc/elements/1.1/",
         "dct": "http://purl.org/dc/terms/", "ows": "http://www.opengis.net/ows"}
NWT_BASE = "https://nwtdiscoveryportal.enr.gov.nt.ca/geoportal"


def conn_nwt(ctx):
    """NWT Discovery Portal (Esri Geoportal Server): every record through CSW GetRecords (Dublin Core, full), 100 per page."""
    repo = "NWT Discovery Portal"
    start, total = 1, None

    def all_records():
        nonlocal start, total
        while total is None or start <= total:
            r = ctx.http.get(NWT_BASE + "/csw", repo="nwt", timeout=180, max_age_days=60,
                             params={"service": "CSW", "version": "2.0.2", "request": "GetRecords", "typeNames": "csw:Record",
                                     "resultType": "results", "elementSetName": "full", "maxRecords": 100, "startPosition": start})
            root = ET.fromstring(r.body)
            sr = root.find("csw:SearchResults", CSWNS)
            if sr is None:
                return
            total = int(sr.get("numberOfRecordsMatched", "0"))
            recs = sr.findall("csw:Record", CSWNS)
            if not recs:
                return
            for e in recs:
                yield e
            start += len(recs)

    for e in ctx.cap(repo, all_records()):
        ids = {x.get("scheme", ""): (x.text or "").strip() for x in e.findall("dc:identifier", CSWNS)}
        fid = next((v for k, v in ids.items() if k.endswith("FileID")), "") or next(iter(ids.values()), "")
        uuid = fid.strip("{}").lower()
        if not uuid:
            continue
        title = (e.findtext("dc:title", "", CSWNS) or "").strip()
        abstract = (e.findtext("dct:abstract", "", CSWNS) or "").strip()
        subjects = [(x.text or "").strip() for x in e.findall("dc:subject", CSWNS) if x.text]
        ctype = (e.findtext("dc:type", "", CSWNS) or "").strip()
        refs = {x.get("scheme", "").split(":")[-1]: (x.text or "").strip() for x in e.findall("dct:references", CSWNS)}
        res_url = refs.get("Server", "")
        lc = e.find("ows:WGS84BoundingBox/ows:LowerCorner", CSWNS)
        uc = e.find("ows:WGS84BoundingBox/ows:UpperCorner", CSWNS)
        bbox, lat, lon = "", None, None
        if lc is not None and uc is not None and lc.text and uc.text:
            try:
                (w, s), (e2, n) = [float(x) for x in lc.text.split()], [float(x) for x in uc.text.split()]
                bbox = bbox_str(w, s, e2, n)
                lat, lon = (s + n) / 2, (w + e2) / 2
            except ValueError:
                pass
        txt = " ".join([title, abstract, " ".join(subjects)])
        keep, strong = regional_keep(txt, title)
        if not keep:
            continue
        fmt = fmt_of(res_url) if res_url else ""
        files = [file_entry(res_url.rsplit("/", 1)[-1], res_url)] if res_url and fmt else []
        kind = "document" if (ctype == "document" or fmt in ("pdf", "doc", "docx")) else "dataset"
        yield mk(repo, uuid, title, url=f"{NWT_BASE}/catalog/search/resource/details.page?uuid=%7B{uuid.upper()}%7D",
                 abstract=abstract, keywords=subjects, region="Northwest Territories, Canada", bbox=bbox,
                 formats=[fmt] if fmt else [], licence="GNWT / NWT Discovery Portal terms (see record; NTGS/CIMP products "
                 "carry their own use conditions)", access="open", n_files=len(files) if files else "",
                 year=(e.findtext("dct:modified", "", CSWNS) or "")[:4], kind=kind, strong=strong, lat=lat, lon=lon,
                 files=files, ctype=ctype, resource_url=res_url)
    ctx.extra[repo]["catalogue_records"] = ctx.raw[repo]


# ================================================================================================ CKAN (Yukon, APGC)
def ckan_catalogue(ctx, repo, base, page_url, region, licence_note, keep_all=False):
    start, rows, total = 0, 100, None

    def packages():
        nonlocal start, total
        while total is None or start < total:
            r = ctx.http.get(f"{base}/api/3/action/package_search", repo=repo.split()[0].lower(), timeout=120, max_age_days=60,
                             params={"q": "*:*", "rows": rows, "start": start, "sort": "id asc"})
            res = r.json()["result"]
            total = res["count"]
            if not res["results"]:
                return
            for p in res["results"]:
                yield p
            start += len(res["results"])

    for p in ctx.cap(repo, packages()):
        title, notes = p.get("title") or p.get("name"), p.get("notes") or ""
        tags = [t.get("name") if isinstance(t, dict) else str(t) for t in p.get("tags") or []]
        txt = " ".join([title, notes, " ".join(tags)])
        keep, strong = regional_keep(txt, title)
        if not (keep or keep_all):
            continue
        files, fmts = [], set()
        for res in p.get("resources") or []:
            u = res.get("url") or ""
            f = fmt_of(u, res.get("format") or "") or fmt_of(res.get("name") or "", "")     # CKAN says HTML for .zip / .xlsx links
            fmts.add(f)
            files.append(file_entry(res.get("name") or u.rsplit("/", 1)[-1], u, res.get("size"), res.get("format") or ""))
            files[-1]["fmt"] = f
        bbox = ""
        for ex in p.get("extras") or []:
            if ex.get("key") == "spatial":
                try:
                    g = json.loads(ex["value"])
                    xs = [c[0] for ring in g.get("coordinates", [[]]) for c in (ring if isinstance(ring[0], list) else [ring])]
                    ys = [c[1] for ring in g.get("coordinates", [[]]) for c in (ring if isinstance(ring[0], list) else [ring])]
                    bbox = bbox_str(min(xs), min(ys), max(xs), max(ys))
                except Exception:
                    pass
        doi = norm_doi(p.get("doi") or "") or next(iter(L.dois_in(" ".join([p.get("url") or "", notes]))), "")
        org = (p.get("organization") or {}).get("title") or ""
        yield mk(repo, p.get("name"), title, url=page_url.format(name=p.get("name")), doi=doi, abstract=notes,
                 keywords=tags + ([org] if org else []), region=region, bbox=bbox, formats=fmts,
                 licence=p.get("license_title") or p.get("license_id") or licence_note,
                 access="request" if re.search(r"restrict|closed|proprietary|confidential|embargo",
                                               " ".join([p.get("license_title") or "", p.get("license_id") or ""]), re.I) or p.get("private") else "open",
                 n_files=len(files), year=(p.get("metadata_created") or "")[:4], authors=p.get("author") or org, kind="dataset",
                 strong=strong, files=files)
    ctx.extra[repo]["catalogue_records"] = ctx.raw[repo]


def conn_yukon(ctx):
    """Yukon open data (CKAN 2.12 at open.yukon.ca/api/3, 3.9 k packages): the whole catalogue, lexical filter. Resource
    'format' is HTML for zip/xlsx links, so formats come from the file extension of the resource URL."""
    yield from ckan_catalogue(ctx, "Yukon open data", "https://open.yukon.ca", "https://open.yukon.ca/data/{name}",
                              "Yukon, Canada", "Open Government Licence - Yukon")


def conn_apgc(ctx):
    """AWI Arctic Permafrost Geospatial Centre (CKAN). Datasets mostly point to PANGAEA and drop out in the DOI de-duplication."""
    yield from ckan_catalogue(ctx, "AWI APGC", "https://apgc.awi.de", "https://apgc.awi.de/dataset/{name}", "", "see record",
                              keep_all=True)


# ================================================================================================ TPDC
TPDC_API = "https://data.tpdc.ac.cn/view/metadataView/page"
TPDC_EN = ["permafrost", "frozen soil", "frozen ground", "ground ice", "ice content", "active layer", "thermokarst", "borehole",
           "ground temperature", "freeze-thaw", "thaw", "periglacial", "soil temperature", "soil organic carbon", "ice core"]
TPDC_ZH = ["冻土", "多年冻土", "季节冻土", "活动层", "地下冰", "热喀斯特", "钻孔", "冻融", "地温"]


def conn_tpdc(ctx):
    """National Tibetan Plateau / Third Pole Data Center: metadata through the public search call of the site itself
    (anonymous POST /view/metadataView/page, the same one the web page uses). Downloads need registration."""
    repo = "TPDC"
    seen = {}

    def one(q, english):
        page, got = 1, 0
        while True:
            r = ctx.http.get(TPDC_API, repo="tpdc", method="POST", timeout=90, max_age_days=60,
                             json_body={"title": q, "pageNum": page, "pageSize": 100, "isEnglish": english})
            j = r.json()
            pg = ((j.get("context") or {}).get("metadataViewVOPage") or {})
            recs = pg.get("records") or []
            for rec in recs:
                got += 1
                rec["_q"] = q
                yield rec
            total = int(pg.get("total") or 0)
            if not recs or page * 100 >= total or got >= ctx.max_per_query(1500):
                return
            page += 1

    def hits():
        for terms, english in ((TPDC_EN, True), (TPDC_ZH, False)):
            for q in terms:
                yield from ctx.guard(repo, f"query {q!r}", one(q, english))

    for rec in ctx.cap(repo, hits()):
        rid = rec["id"]
        if rid in seen:
            seen[rid]["x_query"] += ";" + rec["_q"]
            continue
        title, desc = rec.get("title") or "", rec.get("description") or ""
        keep, strong = regional_keep(title + " " + desc, title)
        if not keep:
            continue
        pol, status = rec.get("sharePolicy"), rec.get("status")
        access = "registration" if (pol == "A" and status != 5) else "request"
        note = ("TPDC: download needs a registered account; share policy 'A' = open access after registration"
                if access == "registration" else
                f"TPDC: share policy '{pol}' / status {status}: apply for access or wait for the end of the protection period")
        r2 = mk(repo, rid, title, url=f"https://data.tpdc.ac.cn/en/data/{rid}", doi=rec.get("doi") or "", abstract=desc,
                keywords=[rec.get("abbreviate") or ""], region=region_from_text(title + desc) or "Tibetan Plateau / China",
                formats=[], licence="TPDC data-sharing policy (see record)", access=access, n_files="",
                year=(rec.get("tsCreated") or "")[:4], authors=(rec.get("authorNameEn") or rec.get("authorName") or "")[:300],
                kind="dataset", strong=strong, query=rec["_q"], access_note=note, share_policy=pol, status=status,
                file_size_mb=rec.get("fileSize"), downloads=rec.get("download"))
        seen[rid] = r2
        yield r2


# ================================================================================================ ESS-DIVE
ESSDIVE = "https://api.ess-dive.lbl.gov/packages"


def _ess_geo(ds):
    pts = []
    for sc in ds.get("spatialCoverage") or []:
        geo = sc.get("geo")
        for g in (geo if isinstance(geo, list) else [geo] if geo else []):
            if "latitude" in g and "longitude" in g:
                pts.append((float(g["latitude"]), float(g["longitude"])))
            elif g.get("box"):
                v = [float(x) for x in str(g["box"]).split()]
                if len(v) == 4:
                    pts += [(v[0], v[1]), (v[2], v[3])]
    if not pts:
        return "", None, None
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    return bbox_str(min(lons), min(lats), max(lons), max(lats)), sum(lats) / len(lats), sum(lons) / len(lons)


def conn_essdive(ctx):
    """ESS-DIVE (NGEE Arctic and others): public package search (anonymous), then the package record for abstract, keywords,
    coverage and the file list (contentUrl)."""
    repo = "ESS-DIVE"
    queries = TERMS_CORE[:8] + ["NGEE Arctic", "soil core", "borehole", "Barrow", "Seward Peninsula"]
    seen = set()

    def one(q):
        row, got = 1, 0
        while True:
            r = ctx.http.get(ESSDIVE, repo="essdive", max_age_days=30, accept=(200, 404),      # 404 = no dataset for this query
                             params={"text": phrase(q), "rowStart": row, "pageSize": 100})
            if r.status == 404:
                return
            j = r.json()
            res = j.get("result") or []
            for p in res:
                got += 1
                p["_q"] = q
                yield p
            if not res or row + len(res) > int(j.get("total") or 0) or got >= ctx.max_per_query(1000):
                return
            row += len(res)

    def hits():
        for q in queries:
            yield from ctx.guard(repo, f"query {q!r}", one(q))

    for p in ctx.cap(repo, hits()):
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        ds = p.get("dataset") or {}
        desc = ds.get("description")
        desc = " ".join(desc) if isinstance(desc, list) else (desc or "")
        doi = norm_doi(str(ds.get("@id") or "")) or norm_doi((p.get("viewUrl") or "").split("/view/")[-1])
        # the listing carries title, abstract, DOI and provider; keywords, coverage, licence and the file list come from the
        # package record, fetched only for the records that are new to the project (enrich_essdive)
        yield mk(repo, p["id"], ds.get("name") or "", url=p.get("viewUrl") or "", doi=doi, abstract=desc,
                 keywords=[ds.get("providerName") or ""], region=region_from_text(desc), formats=[], licence="",
                 access="open" if p.get("isPublic", True) else "request", n_files="", year=str(ds.get("datePublished") or "")[:4],
                 kind="dataset", query=p["_q"], needs_detail=True)


def enrich_essdive(ctx, rec):
    d = ctx.http.get(f"{ESSDIVE}/{rec['id']}", repo="essdive", max_age_days=60).json()
    ds = d.get("dataset") or {}
    desc = ds.get("description")
    desc = " ".join(desc) if isinstance(desc, list) else (desc or "")
    files = []
    for f in ds.get("distribution") or []:
        sz = f.get("contentSize")
        files.append(file_entry(f.get("name"), f.get("contentUrl"), int(float(sz) * 1024) if sz not in (None, "") else None,
                                f.get("encodingFormat") or ""))
    bbox, lat, lon = _ess_geo(ds)
    rec["abstract"] = clip(strip_html(desc), 7000) or rec["abstract"]
    kws = list(ds.get("keywords") or []) + [(ds.get("provider") or {}).get("name") or ""]
    rec["keywords"] = clip("; ".join(k for k in dict.fromkeys(kws) if k), 1200)
    rec["bbox"], rec["licence"] = bbox, ds.get("license") or ""
    rec["region"] = region_of(lat, lon) if lat is not None else rec["region"]
    rec["x_lat"], rec["x_lon"] = lat, lon
    rec["x_files"], rec["n_files"] = files, len(files)
    rec["formats"] = ";".join(sorted({f["fmt"] for f in files if f["fmt"]}))
    rec["x_authors"] = "; ".join(" ".join(x for x in (c.get("givenName"), c.get("familyName")) if x) for c in (ds.get("creator") or [])
                                 if isinstance(c, dict))[:300]
    rec["access"] = "open" if d.get("isPublic", True) else "request"


# ================================================================================================ Dryad
DRYAD = "https://datadryad.org"
DRYAD_LICENCE = "CC0-1.0 (https://spdx.org/licenses/CC0-1.0.html)"


def dryad_licence(lic=""):
    """Dryad data are CC0 (Dryad's terms); a licence the record states explicitly is kept."""
    lic = (lic or "").strip()
    return DRYAD_LICENCE if (not lic or "cc0" in lic.lower() or "publicdomain" in lic.lower()) else lic


def conn_dryad(ctx):
    repo = "Dryad"
    seen = set()

    def one(q):
        page, got = 1, 0
        while True:
            r = ctx.http.get(DRYAD + "/api/v2/search", repo="dryad", params={"q": phrase(q), "per_page": 100, "page": page},
                             max_age_days=30)
            j = r.json()
            ds = (j.get("_embedded") or {}).get("stash:datasets") or []
            for d in ds:
                got += 1
                d["_q"] = q
                yield d
            if not ds or page * 100 >= int(j.get("total") or 0) or got >= ctx.max_per_query(1000):
                return
            page += 1

    def hits():
        for q in TERMS_CORE:
            yield from ctx.guard(repo, f"query {q!r}", one(q))

    for d in ctx.cap(repo, hits()):
        doi = norm_doi(d.get("identifier") or "")
        if not doi or doi in seen:
            continue
        seen.add(doi)
        locs = d.get("locations") or []
        lat = lon = None
        bbox = ""
        pts = [(l["point"]["latitude"], l["point"]["longitude"]) for l in locs if isinstance(l.get("point"), dict)]
        if pts:
            lat, lon = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            bbox = bbox_str(min(p[1] for p in pts), min(p[0] for p in pts), max(p[1] for p in pts), max(p[0] for p in pts))
        kws = d.get("keywords") or []
        yield mk(repo, doi, d.get("title") or "", url=d.get("sharingLink") or f"{DRYAD}/dataset/doi:{doi}", doi=doi,
                 abstract=" ".join([d.get("abstract") or "", d.get("methods") or ""]), keywords=kws,
                 region=region_of(lat, lon) if lat is not None else region_from_text((d.get("abstract") or "") + " ".join(
                     l.get("place", "") for l in locs)),
                 bbox=bbox, formats=[], licence=dryad_licence(d.get("license")), access="open", n_files="",
                 year=(d.get("publicationDate") or "")[:4],
                 authors="; ".join(f"{a.get('lastName', '')}, {a.get('firstName', '')}" for a in (d.get("authors") or []))[:300],
                 kind="dataset", query=d["_q"], version_href=((d.get("_links") or {}).get("stash:version") or {}).get("href"),
                 size_bytes=d.get("storageSize"), lat=lat, lon=lon)


def enrich_dryad(ctx, rec):
    href = rec.get("x_version_href")
    if not href:
        return
    r = ctx.http.get(DRYAD + href + "/files", repo="dryad", max_age_days=60)
    fl = (r.json().get("_embedded") or {}).get("stash:files") or []
    files = []
    for f in fl:
        dl = ((f.get("_links") or {}).get("stash:download") or {}).get("href")
        files.append(file_entry(f.get("path"), DRYAD + dl if dl else "", f.get("size"), f.get("mimeType") or "",
                                sha256=f.get("digest") if f.get("digestType") == "sha-256" else ""))
    rec["x_files"] = files
    rec["n_files"] = len(files)
    rec["formats"] = ";".join(sorted({f["fmt"] for f in files if f["fmt"]}))
    # Dryad file downloads answer HTTP 401 without an API token (checked 2026-10-13: /api/v2/files/<id>/download -> 401, the
    # web download link -> 403 for scripts). With the authors' Dryad credentials the download stage fetches them with a bearer
    # token (hpc/discover_repos.py download --only dryad); without them the records stay listed for the authors.
    rec["access"] = "registration"
    rec["licence"] = dryad_licence(rec.get("licence"))
    rec["x_auth"] = "dryad"
    rec["x_access_note"] = ("Dryad serves the files only to an API token or a logged-in user (HTTP 401 for anonymous scripts): fetched "
                            "by 'discover_repos.py download --only dryad' when Dryad credentials are in ~/.config/psdb/tdm_keys.env; "
                            "otherwise download them by hand from the dataset page")


# ================================================================================================ Figshare
FIGSHARE = "https://api.figshare.com/v2"


def conn_figshare(ctx):
    repo = "Figshare"
    seen = set()

    def one(q):
        page, got = 1, 0
        while True:
            r = ctx.http.get(FIGSHARE + "/articles/search", repo="figshare", method="POST", max_age_days=30,
                             json_body={"search_for": q, "page": page, "page_size": 100, "item_type": 3})
            arts = r.json()
            for a in arts:
                got += 1
                a["_q"] = q
                yield a
            if len(arts) < 100 or got >= ctx.max_per_query(3000):
                return
            page += 1

    def hits():
        for q in [f'"{t}"' if " " in t else t for t in TERMS_CORE]:
            yield from ctx.guard(repo, f"query {q!r}", one(q))

    for a in ctx.cap(repo, hits()):
        aid = a["id"]
        if aid in seen:
            continue
        seen.add(aid)
        yield mk(repo, aid, a.get("title") or "", url=a.get("url_public_html") or "", doi=a.get("doi") or "",
                 abstract="", kind="dataset", year=(a.get("published_date") or "")[:4], query=a["_q"], needs_detail=True)


def enrich_figshare(ctx, rec):
    d = ctx.http.get(f"{FIGSHARE}/articles/{rec['id']}", repo="figshare", max_age_days=60).json()
    files = [file_entry(f.get("name"), f.get("download_url"), f.get("size"), f.get("mimetype") or "", md5=f.get("computed_md5") or "")
             for f in d.get("files") or []]
    rec["abstract"] = clip(strip_html(d.get("description") or ""), 7000)
    rec["keywords"] = clip("; ".join(list(d.get("tags") or []) + [c.get("title", "") for c in d.get("categories") or []]), 1200)
    rec["licence"] = (d.get("license") or {}).get("name") or ""
    emb = bool(d.get("is_embargoed")) or bool(d.get("is_confidential"))
    rec["access"] = "request" if emb else "open"
    rec["x_files"], rec["n_files"] = files, len(files)
    rec["formats"] = ";".join(sorted({f["fmt"] for f in files if f["fmt"]}))
    rec["x_authors"] = "; ".join(a.get("full_name", "") for a in d.get("authors") or [])[:300]
    rec["region"] = region_from_text(rec["title"] + " " + rec["abstract"])
    if emb:
        rec["x_access_note"] = "Figshare item is embargoed / confidential"


# ================================================================================================ Borealis (Dataverse)
BOREALIS = "https://borealisdata.ca"


def conn_borealis(ctx):
    repo = "Borealis"
    seen = set()

    def one(q):
        start, got = 0, 0
        while True:
            r = ctx.http.get(BOREALIS + "/api/search", repo="borealis", max_age_days=30,
                             params={"q": phrase(q), "type": "dataset", "per_page": 100, "start": start})
            j = r.json().get("data") or {}
            items = j.get("items") or []
            for it in items:
                got += 1
                it["_q"] = q
                yield it
            start += len(items)
            if not items or start >= int(j.get("total_count") or 0) or got >= ctx.max_per_query(1000):
                return

    def hits():
        for q in TERMS_CORE + ["borehole", "geotechnical"]:
            yield from ctx.guard(repo, f"query {q!r}", one(q))

    for it in ctx.cap(repo, hits()):
        gid = it.get("global_id") or ""
        if not gid or gid in seen:
            continue
        seen.add(gid)
        desc = it.get("description") or ""
        txt = " ".join([it.get("name") or "", desc, " ".join(it.get("keywords") or [])])
        geo = it.get("geographicCoverage") or []
        place = ", ".join(" ".join(x for x in (g.get("country"), g.get("state"), g.get("city"), g.get("otherGeographicCoverage")) if x)
                          for g in geo if isinstance(g, dict))
        yield mk(repo, gid, it.get("name") or "", url=it.get("url") or "", doi=gid, abstract=desc,
                 keywords=(it.get("keywords") or []) + (it.get("subjects") or []),
                 region=place.strip() or region_from_text(txt), formats=[], licence="see record (Borealis / Dataverse)",
                 access="open", n_files=it.get("fileCount", ""), year=(it.get("published_at") or "")[:4],
                 authors="; ".join(it.get("authors") or [])[:300], kind="dataset", query=it["_q"])


def enrich_borealis(ctx, rec):
    gid = rec["id"]
    r = ctx.http.get(BOREALIS + "/api/datasets/:persistentId/versions/:latest-published/files", repo="borealis",
                     params={"persistentId": gid}, max_age_days=60, accept=(200, 404))
    if r.status != 200:
        return
    files, restricted = [], 0
    for f in r.json().get("data") or []:
        df = f.get("dataFile") or {}
        fid = df.get("id")
        orig = df.get("originalFileName")
        name = orig or df.get("filename") or f.get("label")
        ct = df.get("originalFileFormat") or df.get("contentType") or ""
        url = f"{BOREALIS}/api/access/datafile/{fid}" + ("?format=original" if (df.get("tabularData") and orig) else "")
        if f.get("restricted"):
            restricted += 1
        files.append(file_entry(name, url, df.get("originalFileSize") or df.get("filesize"), ct, md5=(df.get("md5") or ""),
                                note="restricted" if f.get("restricted") else ""))
    rec["x_files"], rec["n_files"] = files, len(files)
    rec["formats"] = ";".join(sorted({f["fmt"] for f in files if f["fmt"]}))
    if files and restricted == len(files):
        rec["access"] = "request"
        rec["x_access_note"] = "all files restricted: request access through Borealis"


# ================================================================================================ DataCite based (SESAR, EarthChem, USGS)
DATACITE = "https://api.datacite.org/dois"


def datacite_iter(ctx, repo, params, limit=None):
    url, p, got = DATACITE, dict(params), 0
    if p.get("query"):
        p["query"] = phrase(p["query"])
    p.setdefault("page[size]", 500)
    p["page[cursor]"] = 1
    while url:
        r = ctx.http.get(url, repo="datacite", params=p if url == DATACITE else None, max_age_days=30)
        j = r.json()
        for it in j.get("data") or []:
            got += 1
            yield it
            if limit and got >= limit:
                return
        url = (j.get("links") or {}).get("next")
        p = None


def datacite_rec(repo, it, **extra):
    a = it["attributes"]
    title = ((a.get("titles") or [{}])[0] or {}).get("title") or ""
    desc = " ".join((d.get("description") or "") for d in a.get("descriptions") or [] if isinstance(d, dict))
    subj = [(s.get("subject") or "") for s in a.get("subjects") or [] if isinstance(s, dict)]
    pts, boxes = [], []
    place = ""
    for g in a.get("geoLocations") or []:
        if not isinstance(g, dict):
            continue
        place = place or g.get("geoLocationPlace") or ""
        pt = g.get("geoLocationPoint")
        if pt and pt.get("pointLatitude") not in (None, ""):
            try:
                pts.append((float(pt["pointLatitude"]), float(pt["pointLongitude"])))
            except (TypeError, ValueError):
                pass
        b = g.get("geoLocationBox")
        if b and b.get("southBoundLatitude") not in (None, ""):
            try:
                boxes.append([float(b[k]) for k in ("westBoundLongitude", "southBoundLatitude", "eastBoundLongitude", "northBoundLatitude")])
            except (TypeError, ValueError):
                pass
    xs = [p[1] for p in pts] + [b[0] for b in boxes] + [b[2] for b in boxes]
    ys = [p[0] for p in pts] + [b[1] for b in boxes] + [b[3] for b in boxes]
    bbox = bbox_str(min(xs), min(ys), max(xs), max(ys)) if xs else ""
    lat, lon = (sum(ys) / len(ys), sum(xs) / len(xs)) if xs else (None, None)
    rights = "; ".join(r.get("rightsIdentifier") or r.get("rights") or "" for r in a.get("rightsList") or [])
    closed = bool(re.search(r"closed|restricted|embargo", rights, re.I))
    return mk(repo, it["id"], title, url=a.get("url") or f"https://doi.org/{it['id']}", doi=it["id"], abstract=desc, keywords=subj,
              region=(region_of(lat, lon) if lat is not None else region_from_text(title + desc + place)),
              bbox=bbox, formats=[fmt_of("", f) or f for f in (a.get("formats") or [])], licence=rights,
              access="request" if closed else "open", n_files="", year=str(a.get("publicationYear") or ""),
              authors="; ".join(c.get("name", "") for c in (a.get("creators") or [])[:6])[:300], kind="dataset",
              lat=lat, lon=lon, place=place, publisher=a.get("publisher") or "", sizes="; ".join(a.get("sizes") or []), **extra)


def conn_earthchem(ctx):
    """EarthChem Library / PetDB: the Library registers its datasets with DataCite (prefixes 10.26022 IEDA and 10.60520)."""
    repo, seen = "EarthChem", set()
    terms = TERMS_CORE[:10] + ["borehole", "permafrost soil"]

    def hits():
        for pref in ("10.26022", "10.60520"):
            for q in terms:
                yield from ctx.guard(repo, f"{pref} {q!r}", datacite_iter(
                    ctx, repo, {"query": q, "prefix": pref, "resource-type-id": "dataset"}, limit=ctx.max_per_query(500)))
    for it in ctx.cap(repo, hits()):
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        yield datacite_rec(repo, it)


def conn_sciencebase(ctx):
    """USGS ScienceBase catalogue API; when the site answers with a bot-check page (Cloudflare) it is NOT bypassed and the
    USGS DOIs (10.5066) are listed through DataCite instead."""
    repo, seen = "USGS ScienceBase", set()
    try:
        r = ctx.http.get("https://www.sciencebase.gov/catalog/items", repo="sciencebase", max_age_days=30,
                         params={"q": "permafrost", "format": "json", "max": 1, "fields": "title"})
        ctx.note(repo, "ScienceBase API reachable")
        use_api = True
    except BotCheck as e:
        ctx.note(repo, f"BLOCKED by bot-check, not bypassed: {e}; falling back to DataCite for prefix 10.5066")
        ctx.extra[repo]["blocked"] = True
        use_api = False
    if use_api:
        for q in TERMS_CORE[:12]:
            start = 0
            while True:
                r = ctx.http.get("https://www.sciencebase.gov/catalog/items", repo="sciencebase", max_age_days=30,
                                 params={"q": phrase(q), "format": "json", "max": 100, "offset": start,
                                         "fields": "title,summary,body,webLinks,files,spatial,tags,dates,identifiers,contacts"})
                j = r.json()
                items = j.get("items") or []
                for it in ctx.cap(repo, items):
                    if it["id"] in seen:
                        continue
                    seen.add(it["id"])
                    doi = next((i.get("key") for i in it.get("identifiers") or [] if i.get("type") == "doi"), "")
                    files = [file_entry(f.get("name"), f.get("url") or f.get("downloadUri"), f.get("size"), f.get("contentType") or "")
                             for f in it.get("files") or []]
                    sp = (it.get("spatial") or {}).get("boundingBox") or {}
                    bbox = bbox_str(sp.get("minX"), sp.get("minY"), sp.get("maxX"), sp.get("maxY")) if sp else ""
                    yield mk(repo, it["id"], it.get("title") or "", url=f"https://www.sciencebase.gov/catalog/item/{it['id']}", doi=doi,
                             abstract=(it.get("summary") or "") + " " + (it.get("body") or ""),
                             keywords=[t.get("name", "") for t in it.get("tags") or []], bbox=bbox,
                             formats=[f["fmt"] for f in files if f["fmt"]], licence="USGS public domain unless stated (see record)",
                             access="open", n_files=len(files), kind="dataset", files=files, query=q)
                start += len(items)
                if not items or start >= int(j.get("total") or 0) or start >= ctx.max_per_query(1000):
                    break
        return
    for q in TERMS_CORE:
        for it in ctx.cap(repo, ctx.guard(repo, f"10.5066 {q!r}", datacite_iter(
                ctx, repo, {"query": q, "prefix": "10.5066", "resource-type-id": "dataset"}, limit=ctx.max_per_query(500)))):
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            yield datacite_rec(repo, it, query=q, via="datacite (ScienceBase blocked)")


def conn_sesar(ctx):
    """SESAR / IGSN: IGSN IDs are DataCite DOIs (resourceTypeGeneral PhysicalObject). Sample-level records are grouped by
    (publisher, title pattern, place, year) so that one candidate = one sampling campaign; the IGSNs are kept in x_igsns."""
    repo = "SESAR (IGSN)"
    groups = OrderedDict()
    terms = ["permafrost", "thermokarst", "frozen", "tundra", "ice wedge", "active layer", "ground ice", "yedoma"]
    seen = set()

    def hits():
        for q in terms:
            yield from ctx.guard(repo, f"query {q!r}", datacite_iter(
                ctx, repo, {"query": q, "resource-type-id": "physical-object"}, limit=ctx.max_per_query(3000)))

    for it in ctx.cap(repo, hits()):
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        a = it["attributes"]
        title = ((a.get("titles") or [{}])[0] or {}).get("title") or ""
        pattern = re.sub(r"\d+(?:\.\d+)?", "#", title)
        place = ((a.get("geoLocations") or [{}])[0] or {}).get("geoLocationPlace") or ""
        contrib = ((a.get("contributors") or [{}])[0] or {}).get("name") or ""
        key = (a.get("publisher") or "", pattern, place, str(a.get("publicationYear") or ""), contrib[:40])
        g = groups.setdefault(key, {"recs": []})
        g["recs"].append(datacite_rec(repo, it))
    for key, g in groups.items():
        rs = g["recs"]
        r0 = rs[0]
        lats = [r["x_lat"] for r in rs if r.get("x_lat") is not None]
        lons = [r["x_lon"] for r in rs if r.get("x_lon") is not None]
        bbox = bbox_str(min(lons), min(lats), max(lons), max(lats)) if lats else ""
        gid = L.slug("_".join([key[1][:40], key[2][:20], key[3], hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:8]]))
        types = Counter(k for r in rs for k in r["keywords"].split("; ") if k)
        rec = mk(repo, gid, f"{key[1]} [{len(rs)} IGSN samples, {key[3]}]", url=r0["url"], doi="",
                 abstract=(f"{len(rs)} IGSN-registered samples (SESAR, DataCite resource type PhysicalObject) found with the permafrost "
                           f"vocabulary. Example: '{r0['title']}'. Place: {key[2] or 'n/a'}. Contributor: {key[4] or 'n/a'}. "
                           f"Sample types: {', '.join(f'{k} ({v})' for k, v in types.most_common(6))}. "
                           f"Example IGSN DOIs: {', '.join(r['doi'] for r in rs[:4])}. "
                           f"Metadata only (sampling position, material, depth in the sample name); measurements are held elsewhere."),
                 keywords=[k for k, _ in types.most_common(12)], region=r0["region"], bbox=bbox, formats=["igsn-metadata"],
                 licence=r0["licence"], access="open", n_files=len(rs), year=key[3], authors=r0.get("x_authors", ""),
                 kind="sample_group", igsns=[r["doi"] for r in rs], derived="igsn",
                 igsn_rows=[{"igsn_doi": r["doi"], "title": r["title"], "lat": r.get("x_lat"), "lon": r.get("x_lon"),
                             "place": r.get("x_place"), "year": r.get("x_year"), "sample_types": r["keywords"],
                             "contributor": key[4], "url": r["url"], "licence": r["licence"]} for r in rs])
        yield rec


# ================================================================================================ NCBI BioProject / BioSample
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def conn_ncbi(ctx):
    """NCBI: BioProjects whose text mentions permafrost, plus the BioProjects that own BioSamples mentioning permafrost
    (biome / env_medium / any field). One candidate = one BioProject; sample attributes are exported at download time."""
    repo, seen, seen_uids = "NCBI BioProject", set(), set()

    def esearch(db, term):
        r = ctx.http.get(EUTILS + "/esearch.fcgi", repo="ncbi", max_age_days=14,
                         params={"db": db, "term": term, "retmax": 0, "retmode": "json", "usehistory": "y"})
        e = r.json()["esearchresult"]
        return int(e["count"]), e.get("webenv"), e.get("querykey")

    def summaries(webenv, qk, count):
        got, start = 0, 0
        while start < count:
            r = ctx.http.get(EUTILS + "/esummary.fcgi", repo="ncbi", max_age_days=14,
                             params={"db": "bioproject", "query_key": qk, "WebEnv": webenv, "retstart": start, "retmax": 200,
                                     "retmode": "json"})
            res = r.json().get("result") or {}
            uids = res.get("uids") or []
            if not uids:
                break
            for u in uids:
                seen_uids.add(str(u))
                yield res[u]
            start += len(uids)

    def hits():
        n, we, qk = esearch("bioproject", "permafrost[All Fields]")
        ctx.extra[repo]["bioprojects_text_hits"] = n
        for s in summaries(we, qk, min(n, ctx.max_per_query(3000))):
            s["_via"] = "bioproject text"
            yield s
        # BioProjects that own BioSamples mentioning permafrost (biome / env_medium / any field): BioSample ids by publication year
        # (each slice is below the 10 000 esearch limit), linked to BioProject with elink (POST, 300 ids per call)
        n2, _, _ = esearch("biosample", "permafrost[All Fields]")
        ctx.extra[repo]["biosamples_permafrost"] = n2
        per_project = Counter()
        def slice_year(year):
            r = ctx.http.get(EUTILS + "/esearch.fcgi", repo="ncbi", max_age_days=14,
                             params={"db": "biosample", "term": f"permafrost[All Fields] AND {year}[PDAT]", "retmax": 10000,
                                     "retmode": "json"})
            ids = r.json()["esearchresult"].get("idlist") or []
            for i in range(0, len(ids), 300):
                # a comma list returns the UNION of the linked BioProjects in one fast call (repeated id= parameters give one
                # linkset per BioSample but take 0.1 s per id and fail above ~150 ids), so only the set of projects is known here
                lk = ctx.http.get(EUTILS + "/elink.fcgi", repo="ncbi", method="POST", max_age_days=14, timeout=120,
                                  data={"dbfrom": "biosample", "db": "bioproject", "cmd": "neighbor", "retmode": "json",
                                        "id": ",".join(ids[i:i + 300])})
                for ls in lk.json().get("linksets") or []:
                    for d in ls.get("linksetdbs") or []:
                        for pid in d.get("links") or []:
                            per_project[str(pid)] += 1

        for year in range(2010, int(time.strftime("%Y")) + 1):
            try:
                slice_year(year)
            except (HttpFail, ValueError, KeyError) as e:               # a failed year slice must not drop the other years
                ctx.note(repo, f"BioSample year {year} failed, skipped: {L.short_exc(e, 160)}")
            if ctx.limit and len(per_project) >= ctx.limit:
                break
        ctx.extra[repo]["bioprojects_via_biosample"] = len(per_project)
        extra = [u for u in per_project if u not in seen_uids]
        ctx.extra[repo]["bioprojects_via_biosample_not_in_text_hits"] = len(extra)
        for i in range(0, len(extra), 200):
            r = ctx.http.get(EUTILS + "/esummary.fcgi", repo="ncbi", method="POST", max_age_days=14, timeout=120,
                             data={"db": "bioproject", "id": ",".join(extra[i:i + 200]), "retmode": "json"})
            res = r.json().get("result") or {}
            for u in res.get("uids") or []:
                res[u]["_via"] = "biosample permafrost"
                yield res[u]

    for s in ctx.cap(repo, hits()):
        acc = s.get("project_acc") or ""
        if not acc or acc in seen:
            continue
        seen.add(acc)
        title, desc = s.get("project_title") or s.get("project_name") or "", s.get("project_description") or ""
        yield mk(repo, acc, title, url=f"https://www.ncbi.nlm.nih.gov/bioproject/{acc}", abstract=desc,
                 keywords=[s.get("project_data_type") or "", s.get("project_target_material") or "", s.get("organism_name") or "",
                           s.get("keyword") or "", s.get("submitter_organization") or ""],
                 region=region_from_text(title + " " + desc), formats=["biosample-attributes"],
                 licence="INSDC / NCBI open data", access="open", n_files="", year=(s.get("registration_date") or "")[:4],
                 kind="project", via=s.get("_via"), derived="biosample", organisation=s.get("submitter_organization") or "",
                 uid=str(s.get("uid") or s.get("project_id") or ""))


# ================================================================================================ wiDB
WIDB = "https://wateriso.utah.edu/api/v1"
WIDB_RX = re.compile(r"permafrost|ground[\s-]?ice|ice[\s-]?wedge|wedge[\s-]?ice|massive[\s-]?ice|active[\s-]?layer|thermokarst|"
                     r"thaw[\s-]?(?:slump|pond|lake|front)|taliks?\b|pingo|palsa|frozen[\s-]?(?:ground|soil)|polygonal|yedoma", re.I)


def widb_table(ctx):
    r = ctx.http.get(WIDB + "/download.php", repo="widb", params={"minLat": 25}, timeout=300, max_age_days=60)
    z = zipfile.ZipFile(io.BytesIO(r.body))
    names = z.namelist()
    dn = next(n for n in names if n.endswith("data.csv"))
    pn = next((n for n in names if n.endswith("project.csv")), None)
    rows = list(csv.DictReader(io.StringIO(z.read(dn).decode("utf-8", "replace"))))
    projects = {}
    if pn:
        for p in csv.DictReader(io.StringIO(z.read(pn).decode("utf-8", "replace"))):
            projects[p.get("Project_ID")] = p
    return rows, projects, r.body


def conn_widb(ctx):
    """Water isotopes database (waterisotopes.org / wateriso.utah.edu API used by the isoWater R package). wiDB has NO ground-ice or
    permafrost sample type (types: Ground = groundwater, Soil, Ice_core, Snow_pit ...), so the samples north of 25 N are
    filtered on permafrost words in Sample_Comments / Site_Name / project name; one candidate = one project with matches."""
    repo = "wiDB"
    rows, projects, _ = widb_table(ctx)
    ctx.extra[repo]["samples_scanned_north_of_25N"] = len(rows)
    by = defaultdict(list)
    for r in rows:
        ctx.raw[repo] += 1
        pj = projects.get(r.get("Project_ID"), {})
        text = " ".join([r.get("Sample_Comments") or "", r.get("Site_Name") or "", r.get("Site_ID") or "", pj.get("Project_Name") or ""])
        if WIDB_RX.search(text):
            by[r.get("Project_ID")].append(r)
    ctx.extra[repo]["projects_with_matches"] = len(by)
    ctx.extra[repo]["matching_samples"] = sum(len(v) for v in by.values())
    for pid, rs in by.items():
        pj = projects.get(pid, {})
        types = Counter(r.get("Type") for r in rs)
        lats = [float(r["Latitude"]) for r in rs if r.get("Latitude")]
        lons = [float(r["Longitude"]) for r in rs if r.get("Longitude")]
        comments = Counter((r.get("Sample_Comments") or "").strip() for r in rs if WIDB_RX.search(r.get("Sample_Comments") or ""))
        yield mk(repo, pid, f"wiDB project {pid}: {pj.get('Project_Name') or ''} (permafrost-related samples)",
                 url=pj.get("URL") or "https://wateriso.utah.edu/waterisotopes/", doi=norm_doi(pj.get("URL") or ""),
                 abstract=(f"{len(rs)} water-isotope samples (d2H, d18O) of project '{pj.get('Project_Name')}' mention permafrost / "
                           f"ground-ice vocabulary in the sample comments or site name. Sample types: "
                           f"{', '.join(f'{k} ({v})' for k, v in types.most_common())}. Examples of comments: "
                           f"{' | '.join(c for c, _ in comments.most_common(5) if c)}. Citation: {pj.get('Citation') or 'n/a'}."),
                 keywords=["water isotopes", "d18O", "d2H"] + [k for k in types],
                 region=region_of(sum(lats) / len(lats), sum(lons) / len(lons)) if lats else "",
                 bbox=bbox_str(min(lons), min(lats), max(lons), max(lats)) if lats else "", formats=["csv"],
                 licence="wiDB data use policy: public data only; embargoed values are returned as 9999", access="open",
                 n_files=1, kind="dataset", derived="widb", force=True, project_id=pid, n_samples=len(rs),
                 note="global database filtered to permafrost words; no permafrost sample type exists in wiDB")


# ================================================================================================ MEGA14C
def conn_mega14c(ctx):
    """MEGA14C (megafauna radiocarbon, Herrando-Perez et al. 2026, Sci Data): the data file is on Figshare; the authors asked for
    the permafrost-region subset of this global database, so it is always downloaded (x_force) and profiled by latitude."""
    repo = "MEGA14C"
    arts = ctx.http.get(FIGSHARE + "/articles/search", repo="figshare", method="POST", max_age_days=30,
                        json_body={"search_for": "MEGA14C", "page_size": 20}).json()
    for a in ctx.cap(repo, [a for a in arts if (a.get("title") or "").upper().startswith("MEGA14C")][:1]):
        d = ctx.http.get(f"{FIGSHARE}/articles/{a['id']}", repo="figshare", max_age_days=60).json()
        files = [file_entry(f.get("name"), f.get("download_url"), f.get("size"), f.get("mimetype") or "", md5=f.get("computed_md5") or "")
                 for f in d.get("files") or []]
        yield mk(repo, a["id"], d.get("title") or a["title"], url=d.get("figshare_url") or a.get("url_public_html") or "",
                 doi=d.get("doi") or a.get("doi") or "", abstract=strip_html(d.get("description") or ""),
                 keywords=d.get("tags") or [], region="Holarctic", formats=[f["fmt"] for f in files if f["fmt"]],
                 licence=(d.get("license") or {}).get("name") or "", access="open", n_files=len(files),
                 year=(d.get("published_date") or "")[:4], kind="dataset", files=files, force=True,
                 note="global radiocarbon database of Holarctic mammal collagen dates; permafrost-region subset to be cut by "
                      "latitude / locality in the adapter (profile stage reports the share north of 55 N)")


# ================================================================================================ JGI GOLD / IMG
def conn_gold(ctx):
    """JGI GOLD / IMG: the public site and the web-service API sit behind a bot-check / JGI login. Nothing is bypassed: the
    connector only tests whether the site answers and otherwise reports it for the authors (manual export of 'ecosystem
    permafrost')."""
    repo = "JGI GOLD/IMG"
    try:
        r = ctx.http.get("https://gold.jgi.doe.gov/", repo="gold", max_age_days=7, accept=(200, 301, 302, 403, 404))
        ctx.note(repo, f"site answered HTTP {r.status}; the GOLD API needs a JGI login, so only the public Excel export could be used; "
                       "not implemented without a login")
    except BotCheck as e:
        ctx.note(repo, f"BLOCKED by bot-check, not bypassed: {e}")
        ctx.extra[repo]["blocked"] = True
    ctx.extra[repo]["manual"] = True
    return
    yield                                                                    # pragma: no cover  (generator marker)


# ================================================================================================ IODP / Bremen Core Repository
def conn_iodp_bcr(ctx):
    """Bremen Core Repository (MARUM): marine ODP/IODP/DSDP cores; the inventory is an interactive web interface
    (xdis.marum.de) without a public API. Only the public page 'Cores at the BCR' is scanned for permafrost vocabulary."""
    repo = "IODP Bremen Core Repository"
    try:
        r = ctx.http.get("https://www.marum.de/en/Cores-at-the-BCR.html", repo="iodp_bcr", max_age_days=30, accept=(200, 404))
    except (BotCheck, HttpFail) as e:
        ctx.note(repo, f"page not readable: {L.short_exc(e)}")
        return
    txt = strip_html(r.text()) if r.status == 200 else ""
    hit = L.STRONG_RX.search(txt)
    ctx.note(repo, f"'Cores at the BCR' page read ({len(txt)} chars); permafrost vocabulary: {'FOUND ' + hit.group(0) if hit else 'none'}; "
                   "inventory (xdis.marum.de) is a web interface without an API: sample requests go to bcr@marum.de")
    ctx.extra[repo]["manual"] = True
    if hit:
        i = hit.start()
        yield mk(repo, "bcr-cores-page", "Cores at the Bremen Core Repository (page mentions permafrost vocabulary)",
                 url="https://www.marum.de/en/Cores-at-the-BCR.html", abstract=txt[max(0, i - 400):i + 800],
                 region="Arctic Ocean / Atlantic", access="request", kind="document",
                 access_note="BCR sample and data requests: bcr@marum.de")
    return


# ================================================================================================ OpenAIRE (aggregator, last)
OPENAIRE = "https://api.openaire.eu/graph/v1/researchProducts"


def conn_openaire(ctx):
    """OpenAIRE Graph research products of type dataset (aggregates DataCite, Zenodo, Figshare, PANGAEA, institutional
    repositories): keyword queries; known DOIs drop out in the de-duplication."""
    repo, seen = "OpenAIRE", set()

    def one(q):
        page, got = 1, 0
        while True:
            r = ctx.http.get(OPENAIRE, repo="openaire", max_age_days=30,
                             params={"search": phrase(q), "type": "dataset", "pageSize": 100, "page": page})
            j = r.json()
            res = j.get("results") or []
            for x in res:
                got += 1
                x["_q"] = q
                yield x
            if not res or page * 100 >= int((j.get("header") or {}).get("numFound") or 0) or got >= ctx.max_per_query(6000):
                return
            page += 1

    def hits():
        for q in TERMS_CORE:
            yield from ctx.guard(repo, f"query {q!r}", one(q))

    for x in ctx.cap(repo, hits()):
        if x["id"] in seen:
            continue
        seen.add(x["id"])
        dois = [p["value"] for p in x.get("pids") or [] if p.get("scheme") == "doi"]
        urls = [u for i in x.get("instances") or [] for u in i.get("urls") or []]
        lic = next((i.get("license") for i in x.get("instances") or [] if i.get("license")), "")
        title = x.get("mainTitle") or ""
        desc = " ".join(x.get("descriptions") or [])
        subj = [s["subject"]["value"] for s in x.get("subjects") or [] if s.get("subject")]
        ar = ((x.get("bestAccessRight") or {}).get("label") or "").lower()
        pts = []
        for g in x.get("geoLocations") or []:
            if isinstance(g, dict) and g.get("point"):
                pts.append(g["point"])
        rec = mk(repo, dois[0] if dois else x["id"], title, url=urls[0] if urls else "", doi=dois[0] if dois else "",
                 abstract=desc, keywords=subj, region=region_from_text(title + " " + desc + " " + " ".join(subj)),
                 formats=[fmt_of("", f) for f in (x.get("formats") or []) if isinstance(f, str)], licence=lic or "",
                 access="open" if ar in ("open", "") else ("request" if ar in ("embargo", "restricted", "closed") else "open"),
                 n_files="", year=(x.get("publicationDate") or "")[:4], authors="; ".join(a.get("fullName", "") for a in (x.get("authors") or [])[:6])[:300],
                 kind="dataset", query=x["_q"], all_dois=dois, publisher=x.get("publisher") or "",
                 acc=sorted(set(re.findall(r"PRJ[NED][A-Z]\d+", " ".join(x.get("originalIds") or []) + " " + " ".join(urls)))))
        yield rec


# ================================================================================================ registry
CONNECTORS = OrderedDict([
    ("pdc", (conn_pdc, "Polar Data Catalogue: full metadata catalogue (ISO XML through the PDC Metadata API)")),
    ("nwt", (conn_nwt, "NWT Discovery Portal incl. CIMP: full CSW harvest, lexical filter")),
    ("yukon", (conn_yukon, "Yukon open data (CKAN): full catalogue, lexical filter")),
    ("apgc", (conn_apgc, "AWI Arctic Permafrost Geospatial Centre (CKAN)")),
    ("tpdc", (conn_tpdc, "Tibetan Plateau Data Center: metadata search only (downloads need registration)")),
    ("essdive", (conn_essdive, "ESS-DIVE (NGEE Arctic): package search; package records for the new ones")),
    ("dryad", (conn_dryad, "Dryad: search API")),
    ("figshare", (conn_figshare, "Figshare: search API + article records")),
    ("borealis", (conn_borealis, "Borealis (Dataverse): search + file lists")),
    ("ncbi", (conn_ncbi, "NCBI BioProject / BioSample (permafrost)")),
    ("sciencebase", (conn_sciencebase, "USGS ScienceBase (DataCite fallback when blocked)")),
    ("earthchem", (conn_earthchem, "EarthChem Library via DataCite prefixes")),
    ("sesar", (conn_sesar, "SESAR / IGSN samples via DataCite (grouped by campaign)")),
    ("widb", (conn_widb, "wiDB water isotopes filtered on permafrost words")),
    ("mega14c", (conn_mega14c, "MEGA14C megafauna radiocarbon (Figshare file)")),
    ("gold", (conn_gold, "JGI GOLD / IMG (reported for the PI when blocked)")),
    ("iodp_bcr", (conn_iodp_bcr, "IODP / Bremen Core Repository (page scan, no API)")),
    ("openaire", (conn_openaire, "OpenAIRE Graph datasets (aggregator, last)")),
])
# repo labels (the 'repo' column) written by each connector, for `discover_repos.py download --only <connector>`
CONNECTOR_REPOS = {"pdc": ["Polar Data Catalogue"], "nwt": ["NWT Discovery Portal"], "yukon": ["Yukon open data"],
                   "apgc": ["AWI APGC"], "tpdc": ["TPDC"], "essdive": ["ESS-DIVE"], "dryad": ["Dryad"], "figshare": ["Figshare"],
                   "borealis": ["Borealis"], "ncbi": ["NCBI BioProject"], "sciencebase": ["USGS ScienceBase"],
                   "earthchem": ["EarthChem"], "sesar": ["SESAR (IGSN)"], "widb": ["wiDB"], "mega14c": ["MEGA14C"],
                   "gold": ["JGI GOLD/IMG"], "iodp_bcr": ["IODP Bremen Core Repository"], "openaire": ["OpenAIRE"]}
ENRICHERS = {"Dryad": enrich_dryad, "Figshare": enrich_figshare, "Borealis": enrich_borealis, "ESS-DIVE": enrich_essdive}
