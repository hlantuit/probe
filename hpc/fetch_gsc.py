"""GSC (Geological Survey of Canada) publications about permafrost / ground ice / boreholes / cores / geotechnics, from the Open Science and
Technology Repository (OSTR, DSpace 7.3: the successor of GEOSCAN, whose host no longer resolves). Anonymous REST API only
(https://ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca/server/api); robots.txt of the front end disallows only /search and admin pages, the
back end has none. All requests go through hpc/polite_fetch.py (project User-Agent without any contact address, >= 2.5 s between requests,
robots.txt obeyed, bot-check pages stop the host).

Sub-commands (each resumable; run as Albedo jobs, sbatch lines in hpc/jobs/gsc_crrel.sbatch and in the report):
  enumerate   discover/search/objects for the topical queries -> $DATA/raw/gsc/_api/items.jsonl (OSTR metadata of every hit) + hits.jsonl (query per hit)
  stats       field and value statistics of items.jsonl                                                                      [no network]
  select      score and classify every item, decide series / kind / selected -> hpc/out/gsc_inventory.csv. Uses gsc_files.csv (file-name prefixes
              of_, cr_, sp_, mr_ ... settle the series) and gsc_parents.csv when they exist. Ids are sticky once a download exists  [no network]
  parents     selected chapters whose record has no file: fetch the parent (volume) record that carries the PDF -> items.jsonl, gsc_parents.csv
  files       bundles / bitstreams of the selected items -> hpc/out/gsc_files.csv; members of the zip archives (HTTP Range on the central
              directory) -> hpc/out/gsc_zip_members.csv
  download    PDFs -> $DATA/pdf/gsc/<id>.pdf (further PDFs <id>_d2.pdf ...), data appendices -> $DATA/raw/gsc/<id>/..., manifest hpc/out/gsc_manifest.csv
  lists       hpc/extract_doc_lists/gsc.csv, hpc/out/helpers_gsc.csv, hpc/out/summary_gsc.json                                [no network]
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import polite_fetch as PF  # noqa: E402

PSDB = Path(os.environ.get("PSDB") or Path(__file__).resolve().parent.parent)
DATA = Path(os.environ.get("DATA") or (PSDB / "_local_data"))
OUT = Path(os.environ.get("PSDB_OUT") or (PSDB / "hpc" / "out"))
API = "https://ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca/server/api"
GEOSCAN_COLLECTION = "c55ee05e-a198-489d-b9b4-8de8615afbb2"        # OSTR collection 'GEOSCAN' (handle 1845/60977), found 2026-10-13
RAW = DATA / "raw" / "gsc"
APID = RAW / "_api"
OGL = "Open Government Licence - Canada (https://open.canada.ca/en/open-government-licence-canada), as stated in the OSTR record (dc.rights.license)"

QUERIES = {
    "strong": ('permafrost OR "frozen ground" OR "frozen soil" OR "ground ice" OR "ice wedge" OR "ice wedges" OR "massive ice" OR cryostratigraphy OR '
               'cryostructure OR thermokarst OR pingo OR pingos OR palsa OR talik OR "thaw slump" OR "thaw slumps" OR "thaw settlement" OR '
               '"ice-rich" OR "ice rich" OR periglacial OR "active layer" OR "ground temperature" OR "ground temperatures" OR cryogenic OR '
               '"excess ice" OR "segregated ice" OR "ground-ice" OR "frost heave" OR "frost action" OR "seasonal frost"'),
    "fr": ('pergélisol OR pergelisol OR "glace de sol" OR "coin de glace" OR "sol gelé" OR "glace massive" OR cryostratigraphie OR '
           '"couche active" OR "sol gelés" OR "terrain gelé"'),
    "borehole_north": ('(borehole OR boreholes OR "drill hole" OR "drill holes" OR "drill core" OR "drill cores" OR geotechnical OR geotechnique OR '
                       '"core samples" OR "soil samples" OR "sediment core" OR "sediment cores" OR "test hole" OR "test holes") AND '
                       '(Arctic OR Mackenzie OR Yukon OR Nunavut OR "Northwest Territories" OR Beaufort OR "Hudson Bay" OR Labrador OR Nunavik OR '
                       'Baffin OR Ellesmere OR "Banks Island" OR Tuktoyaktuk OR Inuvik OR Dempster OR "Richardson Mountains" OR "Norman Wells" OR '
                       'Keewatin OR Kivalliq OR Ungava OR "Peel Plateau" OR Herschel OR Yellowknife OR Alaska)'),
    "ice_north": ('(ice OR frozen OR freezing OR thaw OR "terrain sensitivity" OR "terrain analysis") AND (Mackenzie OR Beaufort OR Yukon OR Nunavut OR '
                  'Labrador OR "Hudson Bay" OR Nunavik OR Tuktoyaktuk OR Inuvik) AND (borehole OR boreholes OR core OR cores OR sample OR samples OR '
                  'geotechnical OR stratigraphy OR sediments)'),
}


def first(md, *keys, sep=" | "):
    for k in keys:
        v = [str(x.get("value") if isinstance(x, dict) else x) for x in md.get(k, []) if (x.get("value") if isinstance(x, dict) else x)]
        if v:
            return sep.join(v)
    return ""


def slim_md(md, max_values=40, max_chars=6000):
    """Metadata as {key: [values]} with the number of values and the length of each value capped (volume items carry thousands of
    dc.relation.contains links); the true number of values is kept under key + '#n'."""
    out = {}
    for k, v in md.items():
        vals = [str(x.get("value") or "")[:max_chars] for x in v[:max_values]]
        out[k] = vals
        if len(v) > max_values:
            out[k + "#n"] = [str(len(v))]
    return out


def jl_read(path):
    out = []
    if Path(path).exists():
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    out.append(json.loads(line))
    return out


def jl_append(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_csv_rows(path):
    p = Path(path)
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write_csv(path, cols, rows, bom=False):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig" if bom else "utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, p)


def append_csv(path, cols, rows):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        if new:
            w.writeheader()
        w.writerows(rows)


# --------------------------------------------------------------------------------------------------------------- enumerate
def cmd_enumerate(args):
    P = PF.Polite(delay=args.delay)
    APID.mkdir(parents=True, exist_ok=True)
    path, hpath = APID / "items.jsonl", APID / "hits.jsonl"
    have = {r["uuid"] for r in jl_read(path)}
    hits = {(r["uuid"], r["q"]) for r in jl_read(hpath)}
    qsel = [q for q in QUERIES if not args.only or q in args.only.split(",")]
    log = {"requests": 0, "queries": {}}
    for qn in qsel:
        page, total, n_hits = args.start_page, None, 0
        while True:
            params = {"query": QUERIES[qn], "dsoType": "ITEM", "size": 100, "page": page}
            if args.scope_geoscan:
                params["scope"] = GEOSCAN_COLLECTION
            st, j, note = P.get_json(API + "/discover/search/objects", params, max_bytes=400_000_000)
            log["requests"] += 1
            if st == "too_big":                      # a page with a monster item (volume with thousands of related links): read it in small pages
                objs_all, ok_all = [], True
                for k in range(10):
                    st2, j2, note2 = P.get_json(API + "/discover/search/objects", dict(params, size=10, page=page * 10 + k), max_bytes=400_000_000)
                    log["requests"] += 1
                    if st2 != "ok" or not j2:
                        ok_all = False
                        print(f"query {qn} page {page} part {k}: {st2} {note2}", flush=True)
                        break
                    objs_all += j2["_embedded"]["searchResult"].get("_embedded", {}).get("objects", [])
                if ok_all:
                    st, j = "ok", {"_embedded": {"searchResult": {"page": {"totalElements": total or 0, "totalPages": 10 ** 6},
                                                                  "_embedded": {"objects": objs_all}}}}
            if st != "ok" or not j:
                print(f"query {qn} page {page}: {st} {note}", flush=True)
                log["queries"][qn] = {"error": st, "page": page, "note": note}
                break
            sr = j["_embedded"]["searchResult"]
            total = sr["page"]["totalElements"] or total
            objs = sr.get("_embedded", {}).get("objects", [])
            new_items, new_hits = [], []
            for o in objs:
                it = o["_embedded"]["indexableObject"]
                u = it["uuid"]
                n_hits += 1
                if u not in have:
                    have.add(u)
                    new_items.append({"uuid": u, "handle": it.get("handle", ""), "name": it.get("name", ""), "lastModified": it.get("lastModified", ""),
                                      "metadata": slim_md(it.get("metadata") or {})})
                if (u, qn) not in hits:
                    hits.add((u, qn))
                    new_hits.append({"uuid": u, "q": qn})
            jl_append(path, new_items)
            jl_append(hpath, new_hits)
            page += 1
            if page % 10 == 0:
                print(f"  {qn} page {page}/{sr['page']['totalPages']}, items known {len(have)}", flush=True)
            if not objs or page >= sr["page"]["totalPages"] or (args.max_pages and page >= args.max_pages):
                break
        log["queries"].setdefault(qn, {}).update({"total_elements": total, "hits_read": n_hits, "pages": page})
        print(f"query {qn}: total {total}, read {n_hits}, items known {len(have)}", flush=True)
    log.update({"items": len(have), "hosts_stopped": P.stopped(), "robots": P.robots_log, "finished": time.strftime("%Y-%m-%dT%H:%M:%S")})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "gsc_enumerate_log.json").write_text(json.dumps(log, indent=1))
    print(json.dumps(log))


def cmd_stats(args):
    rows = jl_read(APID / "items.jsonl")
    print("items", len(rows))
    keys = collections.Counter()
    vals = collections.defaultdict(collections.Counter)
    for r in rows:
        for k, v in r["metadata"].items():
            keys[k] += 1
            for x in v[:6]:
                vals[k][str(x or "")[:70]] += 1
    for k, n in sorted(keys.items()):
        distinct = len(vals[k])
        top = vals[k].most_common(12) if (distinct <= 60 or k in args.show.split(",")) else []
        print(f"{k:42s} {n:6d} items, {distinct:6d} distinct", ("| " + "; ".join(f"{a} ({b})" for a, b in top)) if top else "")


# ------------------------------------------------------------------------------------------------------------------ select
CORE = [  # (category, regex): what counts as 'about permafrost / ground ice / cryostratigraphy'
    ("permafrost", r"permafrost|perg[ée]lisol"),
    ("ground_ice", r"ground[- ]ice|glace de sol|ice[- ]wedges?|coins? de glace|massive (ground )?ice|glace massive|ice[- ]rich|excess ice|segregated ice|"
                   r"pingos?|palsas?|lithalses?"),
    ("frozen_ground", r"frozen (ground|soils?|sediments?|terrain|earth|core|cores)|sols? gel[ée]s?|terrains? gel[ée]s?"),
    ("cryostrat", r"cryostratigraph\w+|cryostructur\w+|cryofacies|cryogenic|cryosol\w*|cryoturbat\w+"),
    ("thermokarst", r"thermokarst|thaw[- ](slump\w*|settlement|subsidence|depression\w*|lakes?|landforms?|flow\w*|failure\w*)|retrogressive thaw|thermo-?erosion|"
                    r"active[- ]layer detachment|ground[- ]ice slump\w*"),
    ("active_layer", r"active[- ]layer|couche active|seasonal frost|frost (heave|heaving|action|susceptib\w+|boil\w*)|periglacial|p[ée]riglaciaire|"
                     r"talik|patterned ground|solifluction"),
    ("ground_temp", r"ground temperatures?|geothermal|thermistor\w*|temperature (profiles?|cables?|logs?)|borehole temperatures?|thermal regime"),
]
BORE = re.compile(r"bore ?holes?|drill ?holes?|drill(ing)? cores?|test holes?|\bcores?\b|coring|core samples?|sediment cores?|monitoring sites?|soil samples?|"
                  r"boring|sondages?|forages?", re.I)
GEOT = re.compile(r"geotechnic\w+|engineering geology|g[ée]otechnique|foundation|terrain (sensitivity|analysis|evaluation|conditions)|soil (properties|mechanics)|"
                  r"pipeline|highway|infrastructure|ice content|moisture content|grain size", re.I)
NORTH = re.compile(r"arctic|arctique|mackenzie|beaufort|yukon|nunavut|northwest territories|\bnwt\b|territoires du nord-ouest|hudson bay|baie d'hudson|labrador|"
                   r"nunavik|baffin|ellesmere|banks island|victoria island|devon island|melville|prince patrick|axel heiberg|bylot|somerset island|keewatin|"
                   r"kivalliq|ungava|tuktoyaktuk|inuvik|norman wells|herschel|richards island|dempster|richardson mountains|peel plateau|great bear|"
                   r"great slave|yellowknife|rankin inlet|iqaluit|churchill|schefferville|james bay|hudson bay lowland|alaska highway|whitehorse|dawson|"
                   r"old crow|fort mcpherson|aklavik|inuvialuit|sachs harbour|resolute|cambridge bay|coppermine|kugluktuk|bathurst|kitikmeot|barren (lands|grounds)|"
                   r"northern (canada|quebec|manitoba|ontario|alberta|british columbia|saskatchewan)|subarctic|tundra|polar|canadian shield|"
                   r"north slope|fort simpson|fort good hope|tulita|wrigley|norman|liard|kluane|haines junction|carmacks|ross river|"
                   r"eureka|thule|clyde river|pangnirtung|pond inlet|arctic bay|igloolik|hall beach|coral harbour|chesterfield|baker lake|"
                   r"arviat|whale cove|kuujjuaq|salluit|inukjuak|kuujjuarapik|nain|hopedale|goose bay|churchill falls|thompson|flin flon", re.I)
SAMPLE_TITLE = re.compile(r"geotechn\w*\s+(data|database|investigation\w*|stud\w+|propert\w+|design|performance|bank|report|site|survey\w*)|data ?bank|ditch ?wall|"
                          r"bore ?hole (data|log\w*|database|record\w*)|(core|soil|ice) (specimens?|samples?)\b|ground[- ]temperature (data|file|record\w*)|"
                          r"thermal (data|propert\w+)|monitoring sites?|permafrost monitoring|test (holes?|pits?)|shot ?holes?|terrain (performance|sensitivity)", re.I)
NOT_PERMAFROST_TITLE = re.compile(r"petroleum|gas hydrate|hydrate|seismic|mineral|\bgold\b|kimberlite|till geochem|rock-eval|bedrock|diamond|groundwater|"
                                  r"\bzone noyau|core zone|forest", re.I)


def norm_text(t):
    """The 1970s GEOSCAN titles print 'Ice - Wedges', 'Ground - Ice': a hyphen with spaces between two words becomes a plain hyphen."""
    return re.sub(r"\s+", " ", re.sub(r"(?<=\w)\s+-\s+(?=\w)", "-", t or ""))


DATA_EXT = {"txt", "csv", "tsv", "xls", "xlsx", "xlsm", "ods", "mdb", "accdb", "dbf", "dat", "asc", "zip", "7z", "gz", "tar", "json"}
GIS_EXT = {"shp", "gdb", "e00", "mxd", "lyr", "tif", "tiff", "jpeg2000", "kmz", "kml", "gpkg", "geojson", "mif"}
KIND_OF_TYPE = {"report": "report", "map": "map", "article": "journal_article", "image": "photo", "conference material": "conference", "abstract": "conference",
                "book chapter": "chapter", "book": "book", "thesis": "thesis", "web resource": "web", "article de périodique": "journal_article",
                "rapport": "report"}
OF_ANCHORS = [(1984, 1150), (1986, 1450), (1988, 1800), (1990, 2250), (1992, 2500), (1994, 2850), (1996, 3300), (1998, 3600), (2000, 3900), (2002, 4350),
              (2004, 4650), (2006, 5300), (2008, 5800), (2010, 6500), (2012, 7000), (2014, 7600), (2016, 8050), (2018, 8450), (2020, 8730), (2022, 8900),
              (2024, 9190), (2026, 9400)]
# prefix of the bitstream file name (of_4924.zip, cr_2008_20.pdf ...) -> (series, id abbreviation); the OSTR records carry no series field
FILE_SERIES = {"of": ("Open File", "of"), "gscof": ("Open File", "of"), "epbof": ("Earth Physics Branch Open File", "epbof"), "cr": ("Current Research", "cr"),
               "sp": ("Scientific Presentation", "sp"), "mr": ("Miscellaneous Report", "mr"), "bull": ("Bulletin", "b"), "bu": ("Bulletin", "b"),
               "gscbul": ("Bulletin", "b"), "bulletin": ("Bulletin", "b"), "mem": ("Memoir", "mem"), "me": ("Memoir", "mem"), "memoir": ("Memoir", "mem"),
               "pa": ("Paper", "p"), "paper": ("Paper", "p"), "pap": ("Paper", "p")}


def of_expected(year):
    pts = OF_ANCHORS
    if year <= pts[0][0]:
        return pts[0][1]
    for (y0, n0), (y1, n1) in zip(pts, pts[1:]):
        if y0 <= year <= y1:
            return n0 + (n1 - n0) * (year - y0) / (y1 - y0)
    return pts[-1][1]


def slugnum(n):
    return re.sub(r"[^0-9a-z]+", "-", n.lower()).strip("-")


def series_of(md, kind, year, fname=""):
    """(series label, basis, number, id). The OSTR records of GSC reports carry only nrcan.reportnumber, not the series name. Order of evidence:
    1. the name of the first file of the record (of_4924.zip, cr_2008_20.pdf, mr_64_e.pdf, sp_0101_gsc.pdf), once the files stage has run;
    2. the parent title (Current Research, Report of Activities);
    3. a number that fits the Open File numbering of the year (anchors fitted to the 2,300 numbered OSTR records of 2026-10-13);
    4. the pattern of the number (YYYY-N = Current Research, YY-N = Paper); else 'numbered report'."""
    num = first(md, "nrcan.reportnumber").split(" | ")[0].strip()
    parent = (first(md, "nrcan.monographic.title") + " " + first(md, "dc.relation.ispartof")).lower()
    m = re.match(r"^([a-z]+)_(\d[\d_a-z\-]*?)(?:_[ef])?\.(?:pdf|zip)$", fname, re.I) if fname else None
    if m and m.group(1).lower() in FILE_SERIES:
        label, abbr = FILE_SERIES[m.group(1).lower()]
        n = num or m.group(2).replace("_", "-")
        return label, "name of the file in the record", n, abbr + slugnum(n)
    if not num:
        return "", "none", "", ""
    if "current research" in parent or "recherches en cours" in parent:
        return "Current Research", "parent title", num, "cr" + slugnum(num)
    if "report of activities" in parent or "rapport d'activit" in parent:
        return "Report of Activities (GSC Paper)", "parent title", num, "roa" + slugnum(num)
    if re.fullmatch(r"\d+", num) and year and int(num) >= 1000 and abs(int(num) - of_expected(year)) <= 800 and kind in ("report", "map", "web", "book"):
        return "Open File", "inferred from number and year", num, "of" + num
    if re.fullmatch(r"(19|20)\d{2}-[A-Za-z]?\d+[A-Za-z]?\d*", num):
        return "Current Research", "inferred from the number pattern YYYY-N", num, "cr" + slugnum(num)
    if re.fullmatch(r"\d{2}-\d+[A-Za-z]?\d*", num):
        return "Paper (GSC YY-N)", "inferred from the number pattern YY-N", num, "p" + slugnum(num)
    return "numbered report (series not stated)", "number only", num, "n" + slugnum(num)


def bbox_lat(md):
    m = re.search(r"ENVELOPE\(\s*([-\d.]+),\s*([-\d.]+),\s*([-\d.]+),\s*([-\d.]+)\)", first(md, "geospatial.bbox"))
    if not m:
        return None
    w, e, n, so = (float(x) for x in m.groups())
    return {"w": w, "e": e, "n": n, "s": so}


def parent_handles(md):
    out = []
    for v in md.get("dc.relation.ispartof", []):
        for h in re.findall(r"handle/(1845/\d+)", str(v)):
            if h not in out:
                out.append(h)
    return out


def classify(it, fname="", forced=False):
    md = it["metadata"]
    title = norm_text(first(md, "dc.title"))
    abstract = norm_text(first(md, "dc.description.abstract", "dc.description", sep=" "))
    subj = norm_text(" ; ".join(sum([md.get(k, []) for k in ("dc.subject.geoscan_en", "dc.subject.other", "dc.subject.descriptor_en", "dc.subject.gc_en", "dc.subject.broad_en")], [])))
    area = " ; ".join(md.get("nrcan.area", []))
    dtype = (md.get("dc.type_en") or md.get("dc.type") or [""])[0]
    kind = KIND_OF_TYPE.get(dtype.lower(), "other")
    year = first(md, "dc.date.issued")[:4]
    year = int(year) if year.isdigit() else 0
    series, basis, num, sid = series_of(md, kind, year, fname)
    ft = {x.lower() for x in md.get("nrcan.filetype", [])}
    cats_t = {c for c, rx in CORE if re.search(rx, title, re.I)}
    cats_s = {c for c, rx in CORE if re.search(rx, subj, re.I)}
    cats_a = {c for c, rx in CORE if re.search(rx, abstract, re.I)}
    bb = bbox_lat(md)
    north = bool(NORTH.search(title + " " + area + " " + subj + " " + abstract[:1500])) or \
        bool(bb and (bb["n"] >= 58 or (bb["s"] >= 52 and bb["n"] >= 55)))
    bore_t, geot_t = bool(BORE.search(title)), bool(GEOT.search(title))
    bore_a = bool(BORE.search(abstract + " " + subj))
    data_ext = sorted(ft & DATA_EXT)
    gis_ext = sorted((ft & GIS_EXT) - DATA_EXT)
    score = 3 * len(cats_t) + 2 * len(cats_s - cats_t) + min(len(cats_a - cats_t - cats_s), 3) + (2 if bore_t else 0) + (1 if bore_a else 0) + \
        (1 if north else 0) + (1 if data_ext else 0)
    core_zone = bool(re.search(r"core zone|zone noyau", title, re.I))
    perm_any = bool(cats_t or cats_s or cats_a)
    rules = []
    if cats_t:
        rules.append("S1 title:" + "+".join(sorted(cats_t)))
    if len(cats_a) >= 2 or len(cats_a | cats_t | cats_s) >= 3:
        rules.append("S3 abstract/subjects>=2-3 categories")
    if len(cats_s) >= 2 and (cats_a or bore_a or bore_t):
        rules.append("S2 subjects>=2 categories with abstract support")
    if bore_t and north and perm_any and not core_zone:
        rules.append("S4 borehole/core in title, northern, permafrost terms")
    if north and cats_a and bore_a:
        rules.append("S7 northern, permafrost terms and borehole/core/sample words in the abstract")
    if north and perm_any and data_ext:
        rules.append("S5 northern, permafrost terms and data files")
    if geot_t and north and bore_a and perm_any:
        rules.append("S6 geotechnical title, northern, borehole in abstract")
    if SAMPLE_TITLE.search(title) and north and not core_zone and not NOT_PERMAFROST_TITLE.search(title):
        rules.append("S8 title names a geotechnical / borehole / core / ground-temperature data product, northern")
    scope = kind in ("report", "book", "web") or (kind == "chapter" and bool(num))
    selected = bool(rules and scope)
    if forced:
        rules.append("P parent record (volume) that carries the file of a selected chapter")
        selected = True
    return {
        "id": sid, "gid": first(md, "dc.identifier.gid"), "handle": it["handle"], "uuid": it["uuid"],
        "doi": first(md, "dc.identifier.doi").replace("https://doi.org/", ""), "title": title[:300], "authors": first(md, "dc.contributor.author")[:200],
        "year": year or "", "dc_type": dtype, "kind": kind, "series": series, "series_basis": basis, "report_number": num,
        "parent": first(md, "nrcan.monographic.title")[:150], "parent_handles": "|".join(parent_handles(md)),
        "filetypes": ",".join(sorted(ft)), "media": ",".join(md.get("nrcan.media", [])),
        "areas": area[:160], "subjects": subj[:200], "north": "yes" if north else "no", "lat_max": bb["n"] if bb else "",
        "licence": first(md, "dc.rights.license"), "openaccess": first(md, "nrcan.openaccess"), "in_geoscan": "yes" if first(md, "dc.identifier.gid") else "no",
        "data_files_hint": ("data:" + ",".join(data_ext)) if data_ext else (("gis:" + ",".join(gis_ext)) if gis_ext else ("pdf/doc only" if ft else "unknown")),
        "score": score, "rules": "; ".join(rules), "in_series_scope": "yes" if scope else "no",
        "selected": "yes" if selected else "no", "abstract": re.sub(r"\s+", " ", abstract)[:500],
    }


def remap_ids(new_by_uuid):
    """After the series was refined from the file names, rewrite the ids in gsc_files.csv and gsc_zip_members.csv (by uuid). -> number of ids changed."""
    fl = read_csv_rows(OUT / "gsc_files.csv")
    old2new = {}
    for r in fl:
        n = new_by_uuid.get(r.get("uuid", ""))
        if n and n != r["id"]:
            old2new[r["id"]] = n
    if not old2new:
        return 0
    for r in fl:
        r["id"] = old2new.get(r["id"], r["id"])
    write_csv(OUT / "gsc_files.csv", FILES_COLS, fl)
    for name, cols in (("gsc_zip_members.csv", ZIP_COLS), ("gsc_zip_errors.csv", ["id", "zip", "error"])):
        rows = read_csv_rows(OUT / name)
        for r in rows:
            if r["id"] in old2new:
                new = old2new[r["id"]]
                r["zip"] = new + r["zip"][len(r["id"]):]
                r["id"] = new
        if rows:
            write_csv(OUT / name, cols, rows)
    return len(old2new)


def cmd_select(args):
    items = jl_read(APID / "items.jsonl")
    qs = collections.defaultdict(set)
    for h in jl_read(APID / "hits.jsonl"):
        qs[h["uuid"]].add(h["q"])
    first_file = {}
    for r in read_csv_rows(OUT / "gsc_files.csv"):
        if r["bundle"] == "ORIGINAL" and r.get("uuid") and r["uuid"] not in first_file and r["ext"] in ("pdf", "zip"):
            first_file[r["uuid"]] = r["name"]
    forced = {r["parent_uuid"] for r in read_csv_rows(OUT / "gsc_parents.csv") if r.get("parent_uuid")}
    prev = {r["uuid"]: r["id"] for r in read_csv_rows(OUT / "gsc_inventory.csv")}
    started = {r["uuid"] for r in read_csv_rows(OUT / "gsc_manifest.csv") if r.get("uuid")}      # ids of records with downloads never change
    rows = []
    for it in items:
        r = classify(it, first_file.get(it["uuid"], ""), it["uuid"] in forced)
        r["queries"] = ",".join(sorted(qs.get(it["uuid"], [])))
        rows.append(r)
    keep = {r["uuid"]: prev[r["uuid"]] for r in rows if r["uuid"] in started and r["uuid"] in prev}
    cnt = collections.Counter(r["id"] for r in rows if r["id"] and r["uuid"] not in keep)
    for r in rows:
        if r["uuid"] in keep:
            r["id"] = keep[r["uuid"]]
        elif not r["id"]:
            r["id"] = "g" + (r["gid"] or r["handle"].replace("/", "-"))
        elif cnt[r["id"]] > 1:
            r["id"] = f'{r["id"]}_g{r["gid"] or r["handle"].replace("/", "-")}'
    rows.sort(key=lambda r: (-r["score"], r["year"] or 0, r["id"]))
    write_csv(OUT / "gsc_inventory.csv", list(rows[0].keys()), rows)
    changed = remap_ids({r["uuid"]: r["id"] for r in rows}) if not started else 0
    c = collections.Counter
    sel = [r for r in rows if r["selected"] == "yes"]
    print("found (all OSTR hits):", len(rows), "| ids remapped in files/zip lists:", changed)
    print("by kind:", dict(c(r["kind"] for r in rows)))
    print("in GEOSCAN (have a GEOSCAN id):", sum(r["in_geoscan"] == "yes" for r in rows))
    print("selected:", len(sel), "| by series:", dict(c(r["series"] or "-" for r in sel)), "| series basis:", dict(c(r["series_basis"] for r in sel)))
    print("selected by rule:", dict(c(x.split(" ")[0] for r in sel for x in r["rules"].split("; "))))
    print("selected with data files in metadata:", sum(r["data_files_hint"].startswith("data") for r in sel), "gis only:", sum(r["data_files_hint"].startswith("gis") for r in sel))
    print("selected by decade:", sorted(c((r["year"] // 10 * 10) if r["year"] else 0 for r in sel).items()))
    print("selected north=yes:", sum(r["north"] == "yes" for r in sel))
    print("kinds with rules but out of series scope (not selected):", dict(c(r["kind"] for r in rows if r["rules"] and r["in_series_scope"] == "no")))


# ------------------------------------------------------------------------------------------------------------------ parents
def cmd_parents(args):
    """A chapter record without any file (the chapter is a page range of a volume) points to its volume through dc.relation.ispartof; the volume record
    carries the PDF. The volumes are fetched (metadata only), added to items.jsonl and marked selected by `select`."""
    P = PF.Polite(delay=args.delay)
    inv = {r["uuid"]: r for r in read_csv_rows(OUT / "gsc_inventory.csv")}
    files = collections.defaultdict(list)
    for r in read_csv_rows(OUT / "gsc_files.csv"):
        files[r["uuid"]].append(r)
    by_handle = {r["handle"]: r for r in inv.values()}
    have_pr = {(r["child_uuid"], r["parent_handle"]) for r in read_csv_rows(OUT / "gsc_parents.csv")}
    new_rows, fetched = [], 0
    for uuid, r in inv.items():
        if r["selected"] != "yes" or uuid not in files:
            continue
        if any(f["bundle"] == "ORIGINAL" for f in files[uuid]):
            continue
        for h in [x for x in r["parent_handles"].split("|") if x]:
            if (uuid, h) in have_pr:
                continue
            par = by_handle.get(h)
            puid = par["uuid"] if par else ""
            if not par:
                st, j, note = P.get_json(f"{API}/pid/find", {"id": f"hdl:{h}"}, retries=3)
                if st != "ok" or not j or not j.get("uuid"):
                    print(f"parent {h} of {r['id']}: {st} {note}", flush=True)
                    new_rows.append({"child_uuid": uuid, "child_id": r["id"], "parent_handle": h, "parent_uuid": "", "note": f"not fetched: {st}"})
                    continue
                puid = j["uuid"]
                jl_append(APID / "items.jsonl", [{"uuid": puid, "handle": j.get("handle", h), "name": j.get("name", ""), "lastModified": j.get("lastModified", ""),
                                                   "metadata": slim_md(j.get("metadata") or {})}])
                jl_append(APID / "hits.jsonl", [{"uuid": puid, "q": "parent"}])
                by_handle[h] = {"uuid": puid, "handle": h}
                fetched += 1
            new_rows.append({"child_uuid": uuid, "child_id": r["id"], "parent_handle": h, "parent_uuid": puid, "note": ""})
    if new_rows:
        append_csv(OUT / "gsc_parents.csv", ["child_uuid", "child_id", "parent_handle", "parent_uuid", "note"], new_rows)
    print(f"parents: {len(new_rows)} child-parent links written, {fetched} parent records fetched, hosts stopped: {P.stopped()}")


# ------------------------------------------------------------------------------------------------------------------ files
EXT_KIND = {}
for _k, _exts in (("pdf", {"pdf"}), ("archive", {"zip", "7z", "tar", "gz", "tgz", "rar"}),
                  ("data", {"txt", "csv", "tsv", "xls", "xlsx", "xlsm", "ods", "mdb", "accdb", "dbf", "dat", "asc", "json"}),
                  ("doc", {"doc", "docx", "rtf", "odt", "htm", "html", "xml", "md"}),
                  ("gis", {"shp", "shx", "gdb", "e00", "mxd", "lyr", "kmz", "kml", "gpkg", "geojson", "mif", "prj", "tif", "tiff", "jp2", "ecw", "sid"}),
                  ("image", {"jpg", "jpeg", "png", "gif", "bmp", "svg"})):
    for _e in _exts:
        EXT_KIND[_e] = _k
FILES_COLS = ["id", "uuid", "handle", "bundle", "bitstream_uuid", "name", "bytes", "checksum", "ext", "kind", "description", "n_in_bundle"]
ZIP_COLS = ["id", "uuid", "zip", "member", "bytes", "compressed", "ext", "kind"]
MAP_NAME = re.compile(r"(^|[_\- ])(maps?|plates?|sheets?|poster|carte|figure|fig)s?[_\-. 0-9]", re.I)
LICENCE_MEMBER = re.compile(r"licen[cs]e|agreement|terms|readme|read_me|lisez|copyright", re.I)


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def selected_items(args):
    rows = read_csv_rows(OUT / "gsc_inventory.csv")
    if args.ids:
        want = set(args.ids.split(","))
        sel = [r for r in rows if r["id"] in want]
    else:
        sel = [r for r in rows if r["selected"] == "yes"]
    sel.sort(key=lambda r: (-int(r["score"] or 0), r["id"]))
    return sel[:args.limit] if args.limit else sel


def cmd_files(args):
    P = PF.Polite(delay=args.delay)
    sel = selected_items(args)
    done = {r["uuid"] for r in read_csv_rows(OUT / "gsc_files.csv")}
    todo = [r for r in sel if r["uuid"] not in done]
    print(f"{len(sel)} selected items, {len(todo)} without a bitstream listing yet", flush=True)
    stats = collections.Counter()
    for k, r in enumerate(todo, 1):
        st, j, note = P.get_json(f"{API}/core/items/{r['uuid']}/bundles", {"embed": "bitstreams", "embed.size": "bitstreams=100", "size": 20}, retries=3)
        if st != "ok" or not j:
            stats["error:" + st] += 1
            print(f"{r['id']}: {st} {note}", flush=True)
            if P.stopped():
                print("host stopped:", P.stopped())
                break
            continue
        rows = []
        for b in (j.get("_embedded") or {}).get("bundles", []):
            emb = (b.get("_embedded") or {}).get("bitstreams") or {}
            bs = (emb.get("_embedded") or {}).get("bitstreams", [])
            n_all = (emb.get("page") or {}).get("totalElements", len(bs))
            for x in bs:
                md = x.get("metadata") or {}
                rows.append({"id": r["id"], "uuid": r["uuid"], "handle": r["handle"], "bundle": b.get("name", ""), "bitstream_uuid": x.get("uuid", ""),
                             "name": x.get("name", ""), "bytes": x.get("sizeBytes", ""), "checksum": (x.get("checkSum") or {}).get("value", ""),
                             "ext": ext_of(x.get("name", "")), "kind": EXT_KIND.get(ext_of(x.get("name", "")), "other"),
                             "description": ((md.get("dc.description") or [{}])[0].get("value") or "")[:120], "n_in_bundle": n_all})
        if not rows:                                         # an item without any bitstream is recorded, so that it is not asked again
            rows.append({"id": r["id"], "uuid": r["uuid"], "handle": r["handle"], "bundle": "-", "name": "(no bitstreams)", "kind": "none"})
        append_csv(OUT / "gsc_files.csv", FILES_COLS, rows)
        stats["items"] += 1
        if k % 50 == 0:
            print(f"{k}/{len(todo)} {dict(stats)}", flush=True)
    print("files listing:", dict(stats))
    zip_listing(args, P)


def zip_listing(args, P):
    """Members of every ORIGINAL archive (central directory through HTTP Range) -> gsc_zip_members.csv. An archive that cannot be listed is noted."""
    files = [r for r in read_csv_rows(OUT / "gsc_files.csv") if r["bundle"] == "ORIGINAL" and r["kind"] == "archive" and r["ext"] == "zip"]
    done = {r["zip"] for r in read_csv_rows(OUT / "gsc_zip_members.csv")} | {r["zip"] for r in read_csv_rows(OUT / "gsc_zip_errors.csv")}
    todo = [r for r in files if f'{r["id"]}/{r["name"]}' not in done]
    print(f"{len(files)} zip archives, {len(todo)} to list", flush=True)
    for r in todo:
        key = f'{r["id"]}/{r["name"]}'
        url = f'{API}/core/bitstreams/{r["bitstream_uuid"]}/content'
        try:
            rf = PF.RangeFile(P, url)
            zf = zipfile.ZipFile(rf)
            rows = []
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                e = ext_of(zi.filename)
                rows.append({"id": r["id"], "uuid": r["uuid"], "zip": key, "member": zi.filename, "bytes": zi.file_size, "compressed": zi.compress_size,
                             "ext": e, "kind": EXT_KIND.get(e, "other")})
            append_csv(OUT / "gsc_zip_members.csv", ZIP_COLS, rows or [{"id": r["id"], "uuid": r["uuid"], "zip": key, "member": "(empty)", "kind": "none"}])
        except Exception as e:                                   # noqa: BLE001
            append_csv(OUT / "gsc_zip_errors.csv", ["id", "zip", "error"], [{"id": r["id"], "zip": key, "error": f"{type(e).__name__}: {str(e)[:200]}"}])
            print(f"zip listing failed {key}: {type(e).__name__}: {str(e)[:150]}", flush=True)
        if P.stopped():
            print("host stopped:", P.stopped())
            break


# -------------------------------------------------------------------------------------------------------------- download
MAN_COLS = ["id", "uuid", "kind", "name", "member_of", "bytes", "sha256", "status", "http", "url", "dest", "licence", "note", "utc"]
SKIP_MEMBER_EXT = {"exe", "dll", "bat", "cmd", "com", "jar", "msi", "ocx", "cab", "scr", "vbs", "ps1", "sh", "so", "app"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(n):
    return re.sub(r"[^\w.\- ()\[\],+]", "_", n.replace("\\", "/").split("/")[-1])[:150]


def safe_member_path(root, name):
    """A member name as a relative path under root, or None (absolute, drive letter or '..' components are refused)."""
    n = name.replace("\\", "/").lstrip("/")
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or re.match(r"^[A-Za-z]:", parts[0]):
        return None
    return Path(root).joinpath(*parts)


def extract_zip(zpath, dest_dir, id_, uuid, now, man_rows, max_member_mb=500, max_total_gb=4.0):
    """Unpack the data-like members of a downloaded archive (never executes anything; refuses unsafe names and unreasonable sizes).
    -> ([(size, path, member name) of PDFs], n_extracted, [licence/readme files], note)"""
    pdfs, n, notes, lic = [], 0, [], []
    with zipfile.ZipFile(zpath) as zf:
        infos = [zi for zi in zf.infolist() if not zi.is_dir()]
        bomb = sum(zi.file_size for zi in infos)
        if bomb > max_total_gb * 1e9:
            return [], 0, [], f"archive unpacks to {bomb / 1e9:.1f} GB: not extracted"
        for zi in infos:
            e = ext_of(zi.filename)
            kind = EXT_KIND.get(e, "other" if e else "noext")
            if e in SKIP_MEMBER_EXT or kind in ("gis", "image") or zi.file_size > max_member_mb * 1e6 or ((zi.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            if kind == "other" and not LICENCE_MEMBER.search(zi.filename):
                continue
            target = safe_member_path(dest_dir, zi.filename)
            if target is None:
                notes.append(f"unsafe member name refused: {zi.filename[:80]}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(zi) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            if e == "pdf":
                pdfs.append((zi.file_size, target, zi.filename))
            if LICENCE_MEMBER.search(zi.filename) and e in ("txt", "", "htm", "html", "rtf"):
                lic.append(str(target))
            n += 1
            man_rows.append({"id": id_, "uuid": uuid, "kind": "member", "name": zi.filename, "member_of": Path(zpath).name, "bytes": zi.file_size,
                             "sha256": sha256_file(target), "status": "ok", "dest": str(target), "licence": OGL, "utc": now()})
    return pdfs, n, lic, "; ".join(notes[:3])


def copy_pdfs_from_zip(zp, iid, uid, zip_name, args, PDFD, now, man, stats):
    """PDFs found inside an archive become $DATA/pdf/gsc/<id>.pdf (largest first), further ones <id>_d2.pdf ... (record without a stand-alone PDF)."""
    junk = re.compile(r"licen[cs]e|trademark|copyright|citation|acknowledg|photo|arcreader|install|readme|manual|metadata|abstract", re.I)
    zp = [t for t in zp if not junk.search(Path(t[2]).name)] or list(zp)             # the report and its sections first, not the licence texts of the viewer
    zp = sorted(zp, key=lambda t: -t[0])
    j = 0
    for sz, path_, nm in zp:
        if j >= args.max_pdfs or sz > args.max_pdf_mb * 1e6:
            continue
        d2 = PDFD / (f"{iid}.pdf" if j == 0 else f"{iid}_d{j + 1}.pdf")
        shutil.copyfile(path_, d2)
        man.append({"id": iid, "uuid": uid, "kind": "pdf_from_archive", "name": nm, "member_of": zip_name, "bytes": d2.stat().st_size,
                    "sha256": sha256_file(d2), "status": "ok", "dest": str(d2), "licence": OGL, "utc": now()})
        stats["pdf_ok"] += 1
        j += 1


def partial_extract(P, url, iid, uid, dest_dir, now, man, args):
    """An archive above the size cap: read only the members that matter (PDFs, data-like files, licence / readme texts) through HTTP Range requests of
    --partial-block-mb each, within --max-partial-mb of compressed bytes, nothing above --max-member-mb. GIS layers, images, executables and nested archives
    are not read. -> ([(size, path, member)] of PDFs, n extracted, n skipped, bytes fetched, note)"""
    rf = PF.RangeFile(P, url, block=int(args.partial_block_mb * (1 << 20)))
    zf = zipfile.ZipFile(rf)
    want, skipped, notes = [], 0, []
    for zi in zf.infolist():
        if zi.is_dir():
            continue
        e = ext_of(zi.filename)
        kind = EXT_KIND.get(e, "other" if e else "noext")
        if e in SKIP_MEMBER_EXT or kind in ("gis", "image", "archive") or ((zi.external_attr >> 16) & 0o170000) == 0o120000:
            continue
        if kind in ("other", "noext") and not LICENCE_MEMBER.search(zi.filename):
            continue
        if zi.file_size > args.max_member_mb * 1e6:
            skipped += 1
            notes.append(f"{Path(zi.filename).name} {zi.file_size / 1e6:.0f} MB above the member cap")
            continue
        want.append(zi)
    pdfs, n, budget, chosen = [], 0, 0, []
    for zi in sorted(want, key=lambda z: (EXT_KIND.get(ext_of(z.filename)) != "pdf", z.file_size)):      # PDFs first, then small files first, within the budget
        if budget + zi.compress_size > args.max_partial_mb * 1e6:
            skipped += 1
            notes.append(f"{Path(zi.filename).name} left out: partial budget of {args.max_partial_mb:.0f} MB reached")
            continue
        budget += zi.compress_size
        chosen.append(zi)
    for zi in sorted(chosen, key=lambda z: z.header_offset):                                              # read in archive order: every Range block once
        target = safe_member_path(dest_dir, zi.filename)
        if target is None:
            skipped += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(zi) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        n += 1
        if ext_of(zi.filename) == "pdf":
            pdfs.append((zi.file_size, target, zi.filename))
        man.append({"id": iid, "uuid": uid, "kind": "member", "name": zi.filename, "member_of": Path(url).name, "bytes": zi.file_size, "sha256": sha256_file(target),
                    "status": "ok", "dest": str(target), "licence": OGL, "utc": now()})
    return pdfs, n, skipped, rf.bytes_fetched, "; ".join(notes[:4])


JUNK_PDF = re.compile(r"licen[cs]e|trademark|copyright|citation|acknowledg|photo|arcreader|install|readme|lisez|manual|metadata|abstract|cover[_ -]?letter", re.I)
FIGURE_PDF = re.compile(r"(^|[/_\- ])(fig|figs|figure|figures|plate|plates|plot|plots|overlay|overlays|image|images|logo|map|maps)([/_\-. 0-9]|$)", re.I)
PARTS_COLS = ["doc_id", "id", "part", "source_member", "archive", "bytes", "sha256"]


def cmd_adopt(args):
    """The PDFs inside the unpacked archives are documents too: a Bulletin volume on CD holds every chapter as a PDF, the Mackenzie Valley Geotechnical Data Bank
    holds its borehole-log microfiches (scanned) as PDFs. download keeps the 6 largest of a record without a stand-alone PDF (<id>.pdf, <id>_d2.pdf ...); this adds
    the others (not named like a licence text or a figure / plate / map / image, at least --min-kb, at most --max-per-record largest first) as further <id>_dN.pdf of
    $DATA/pdf/gsc (hard links: no second copy on disk), so that extract_text, OCR and the screening see them. hpc/out/gsc_pdf_parts.csv tells which archive member
    every <id>_dN is. No network."""
    sel = selected_items(args)
    PDFD = DATA / "pdf" / "gsc"
    PDFD.mkdir(parents=True, exist_ok=True)
    now = lambda: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    parts_done = {(r["id"], r["source_member"]) for r in read_csv_rows(OUT / "gsc_pdf_parts.csv")}
    tot = collections.Counter()
    new_parts, man = [], []
    per_rec = {}
    for r in sel:
        base = RAW / r["id"]
        if not base.is_dir():
            continue
        cands = []
        for p in base.rglob("*.pdf"):
            rel = p.relative_to(base).as_posix()
            sz = p.stat().st_size
            if JUNK_PDF.search(p.name) or FIGURE_PDF.search(rel) or sz < args.min_kb * 1024 or sz > args.max_pdf_mb * 1e6:
                continue
            cands.append((sz, rel, p))
        cands.sort(key=lambda t: (-t[0], t[1]))
        cands = cands[:args.max_per_record]
        if not cands:
            continue
        have = {}
        if not args.dry_run:
            have = {sha256_file(f): f for f in PDFD.glob(f"{r['id']}*.pdf") if re.fullmatch(re.escape(r["id"]) + r"(_d\d+)?\.pdf", f.name)}
        nums = [int(m.group(1)) for f in PDFD.glob(f"{r['id']}_d*.pdf") for m in [re.search(r"_d(\d+)\.pdf$", f.name)] if m]
        nxt = max(nums + [1]) + 1
        has_main = (PDFD / f"{r['id']}.pdf").exists()
        n_new = 0
        for sz, rel, p in cands:
            if (r["id"], rel) in parts_done:
                continue
            if args.dry_run:
                tot["candidates"] += 1
                tot["bytes"] += sz
                n_new += 1
                continue
            h = sha256_file(p)
            if h in have:                                              # the same file was copied by download
                parts_done.add((r["id"], rel))
                continue
            name = f"{r['id']}.pdf" if not has_main else f"{r['id']}_d{nxt}.pdf"
            dest = PDFD / name
            try:
                os.link(p, dest)
            except OSError:
                shutil.copyfile(p, dest)
            if not has_main:
                has_main = True
            else:
                nxt += 1
            have[h] = dest
            new_parts.append({"doc_id": f"gsc:{dest.stem}", "id": r["id"], "part": dest.stem, "source_member": rel, "archive": rel.split("/")[0], "bytes": sz, "sha256": h})
            man.append({"id": r["id"], "uuid": r["uuid"], "kind": "pdf_from_archive", "name": rel, "member_of": rel.split("/")[0], "bytes": sz, "sha256": h, "status": "ok",
                        "dest": str(dest), "licence": OGL, "note": "adopted from the unpacked archive", "utc": now()})
            tot["adopted"] += 1
            tot["bytes"] += sz
            n_new += 1
        if n_new:
            per_rec[r["id"]] = n_new
    if args.dry_run:
        print("adopt (dry run):", dict(tot), "records:", len(per_rec), "largest:", sorted(per_rec.items(), key=lambda t: -t[1])[:15])
        return
    if new_parts:
        append_csv(OUT / "gsc_pdf_parts.csv", PARTS_COLS, new_parts)
        append_csv(OUT / "gsc_manifest.csv", MAN_COLS, man)
    print("adopt:", dict(tot), "records:", len(per_rec), "largest:", sorted(per_rec.items(), key=lambda t: -t[1])[:15])


def cmd_download(args):
    P = PF.Polite(delay=args.delay)
    now = lambda: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    sel = selected_items(args)
    byuuid = collections.defaultdict(list)
    for r in read_csv_rows(OUT / "gsc_files.csv"):
        byuuid[r["uuid"]].append(r)
    prior = {(r["uuid"], r["name"], r["kind"]): r for r in read_csv_rows(OUT / "gsc_manifest.csv")}
    PDFD, RAWD = DATA / "pdf" / "gsc", RAW
    PDFD.mkdir(parents=True, exist_ok=True)
    stats = collections.Counter()
    t0 = time.time()
    for k, item in enumerate(sel, 1):
        iid, uid = item["id"], item["uuid"]
        files = [f for f in byuuid.get(uid, []) if f["bundle"] == "ORIGINAL"]
        man = []
        if not files:
            if uid in byuuid and (uid, "(none)", "item") not in prior:
                man.append({"id": iid, "uuid": uid, "kind": "item", "name": "(none)", "status": "no_digital_file_in_ostr", "licence": OGL,
                            "note": "the OSTR record has no ORIGINAL bitstream (the chapter is part of a volume, or paper / CD-ROM copy only)", "utc": now()})
                stats["no_digital_file"] += 1
            append_csv(OUT / "gsc_manifest.csv", MAN_COLS, man)
            continue
        pdfs = sorted([f for f in files if f["kind"] == "pdf"], key=lambda f: -int(f["bytes"] or 0))
        main = [f for f in pdfs if not MAP_NAME.search(f["name"])] or pdfs
        extra_pdfs = [f for f in pdfs if f not in main[:1]][:args.max_pdfs - 1]
        todo = []
        for j, f in enumerate(main[:1] + extra_pdfs):
            todo.append((f, PDFD / (f"{iid}.pdf" if j == 0 else f"{iid}_d{j + 1}.pdf"), "pdf"))
        for f in files:
            if f["kind"] == "data":
                todo.append((f, RAWD / iid / safe_name(f["name"]), "data"))
            elif f["kind"] == "archive":
                todo.append((f, RAWD / iid / safe_name(f["name"]), "archive"))
        planned = {id(f) for f, _d, _k in todo}
        for f in files:
            if id(f) not in planned and (uid, f["name"], "bitstream") not in prior:
                man.append({"id": iid, "uuid": uid, "kind": "bitstream", "name": f["name"], "bytes": f["bytes"], "status": f"skipped_policy:{f['kind']}",
                            "url": f'{API}/core/bitstreams/{f["bitstream_uuid"]}/content', "licence": OGL, "utc": now(),
                            "note": {"gis": "GIS data (map layers), not sample tables", "image": "image", "doc": "document/metadata file", "other": "other file type",
                                     "pdf": "further PDF beyond the cap per record"}.get(f["kind"], "")})
        for f, dest, kind in todo:
            key = (uid, f["name"], "bitstream")
            if key in prior and prior[key]["status"] in ("ok", "ok_extract_failed", "partial") and Path(prior[key]["dest"]).exists():
                stats["already_done"] += 1
                continue
            size = int(f["bytes"] or 0)
            cap = args.max_pdf_mb if kind == "pdf" else (args.max_zip_mb if kind == "archive" else args.max_data_mb)
            url = f'{API}/core/bitstreams/{f["bitstream_uuid"]}/content'
            row = {"id": iid, "uuid": uid, "kind": "bitstream", "name": f["name"], "bytes": size, "url": url, "dest": str(dest), "licence": OGL, "utc": now()}
            if size > cap * 1e6 and not (kind == "archive" and ext_of(f["name"]) == "zip"):
                row.update(status="too_big", note=f"{size / 1e6:.0f} MB > cap {cap:.0f} MB ({kind})")
                man.append(row)
                stats["too_big"] += 1
                continue
            if args.dry_run:
                print("would fetch", iid, f["name"], size, "->", dest, "(partial)" if size > cap * 1e6 else "")
                continue
            if size > cap * 1e6:                                       # a large zip: only its PDFs and data-like members, through HTTP Range
                ddir = RAWD / iid / safe_name(Path(f["name"]).stem)
                try:
                    zp, n, skipped, fetched, note = partial_extract(P, url, iid, uid, ddir, now, man, args)
                    row.update(status="partial", bytes=fetched, dest=str(ddir),
                               note=f"archive of {size / 1e6:.0f} MB above the cap: {n} members read through HTTP Range ({fetched / 1e6:.0f} MB fetched), {skipped} left out" +
                                    (f"; {note}" if note else ""))
                    stats["archives_partial"] += 1
                    stats["zip_members_extracted"] += n
                    if zp and not pdfs:
                        copy_pdfs_from_zip(zp, iid, uid, f["name"], args, PDFD, now, man, stats)
                except Exception as e:                                 # noqa: BLE001
                    row.update(status="too_big", note=f"{size / 1e6:.0f} MB > cap {cap:.0f} MB; partial read failed: {type(e).__name__}: {str(e)[:120]}")
                    stats["too_big"] += 1
                man.append(row)
                if P.stopped():
                    break
                continue
            res = P.get(url, accept="*/*", max_bytes=int(cap * 1e6) + 1000, magic=b"%PDF-" if kind == "pdf" else None, dest=dest, retries=2)
            row.update(status=res.status, http=res.http, sha256=res.get("sha256", ""), note=res.note or "")
            if res.status == "ok":
                row["bytes"] = res.get("bytes", size)
                stats["files_ok"] += 1
                stats["pdf_ok" if kind == "pdf" else "data_ok" if kind == "data" else "archive_ok"] += 1
                if kind == "archive" and ext_of(f["name"]) == "zip":
                    try:
                        zp, n, lic, note = extract_zip(dest, RAWD / iid / safe_name(Path(f["name"]).stem), iid, uid, now, man)
                        row["note"] = f"{n} members extracted" + (f"; {note}" if note else "") + (f"; licence/readme files: {len(lic)}" if lic else "")
                        stats["zip_members_extracted"] += n
                        if zp and not pdfs:                          # the report is only inside the archive
                            copy_pdfs_from_zip(zp, iid, uid, f["name"], args, PDFD, now, man, stats)
                    except Exception as e:                           # noqa: BLE001
                        row["status"] = "ok_extract_failed"
                        row["note"] = f"{type(e).__name__}: {str(e)[:150]}"
            else:
                stats[res.status] += 1
            man.append(row)
            if P.stopped():
                break
        append_csv(OUT / "gsc_manifest.csv", MAN_COLS, man)
        if k % 25 == 0:
            print(f"{k}/{len(sel)} items, {dict(stats)}, {time.time() - t0:.0f} s", flush=True)
        if P.stopped():
            print("host stopped:", P.stopped(), flush=True)
            break
    print("download:", dict(stats), "hosts stopped:", P.stopped())


# --------------------------------------------------------------------------------------------------------------------- lists
DOC_COLS = ["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty"]
HELPER_COLS = ["priority", "doc_id", "doi", "title", "authors", "year", "journal", "language", "abstract_screen", "families", "why_not_retrieved",
               "url_tried", "save_as", "tdm_attempts"]


def series_label(r):
    s, n = r.get("series", ""), r.get("report_number", "")
    if s and n and not s.startswith("numbered"):
        return f"Geological Survey of Canada, {s} {n}"
    return f"Geological Survey of Canada, report {n}" if n else "Geological Survey of Canada (OSTR)"


def cmd_lists(args):
    inv = {r["uuid"]: r for r in read_csv_rows(OUT / "gsc_inventory.csv")}
    sel = [r for r in inv.values() if r["selected"] == "yes"]
    files = collections.defaultdict(list)
    for r in read_csv_rows(OUT / "gsc_files.csv"):
        files[r["uuid"]].append(r)
    members = collections.defaultdict(list)
    for r in read_csv_rows(OUT / "gsc_zip_members.csv"):
        members[r["id"]].append(r)
    man = read_csv_rows(OUT / "gsc_manifest.csv")
    last = {}
    for m in man:
        last[(m["uuid"], m["name"], m["kind"])] = m
    pdf_dir = DATA / "pdf" / "gsc"
    on_disk = {p.stem for p in pdf_dir.glob("*.pdf") if p.stat().st_size > 1000} if pdf_dir.exists() else set()
    app = {}
    for r in sel:
        fs = [f for f in files.get(r["uuid"], []) if f["bundle"] == "ORIGINAL"]
        ms = members.get(r["id"], [])
        data_ext = sorted({f["ext"] for f in fs if f["kind"] == "data"} | {m["ext"] for m in ms if m["kind"] == "data"})
        gis_ext = sorted({f["ext"] for f in fs if f["kind"] == "gis"} | {m["ext"] for m in ms if m["kind"] == "gis"})
        names = {Path(m["member"]).stem.lower() for m in ms if m["kind"] == "data"} | {Path(f["name"]).stem.lower() for f in fs if f["kind"] == "data"}
        tableset = {"location", "sample"} <= names and bool(names & {"ground ice", "ground_ice", "basic geotechnical", "basic_geotechnical", "soil"})
        listed = r["uuid"] in files
        tables_ext = [e for e in data_ext if e != "dbf"]                 # a .dbf next to shapefiles is the attribute table of a map layer, not a data table
        app[r["id"]] = {"data_ext": data_ext, "gis_ext": gis_ext, "tableset": tableset, "listed": listed, "n_files": len(fs),
                        "kind": "data" if tables_ext else ("gis_only" if (gis_ext or data_ext) else ("pdf_only" if fs else ("no_file" if listed else "unknown")))}
    child_of = collections.defaultdict(list)
    for p in read_csv_rows(OUT / "gsc_parents.csv"):
        child_of[p["child_uuid"]].append(p)
    docs = []
    for r in sel:
        if r["id"] in on_disk:
            docs.append({"doc_id": f"gsc:{r['id']}", "corpus": "gsc", "inventory_id": r["id"], "doi": r["doi"], "title": r["title"], "authors": r["authors"],
                         "year": r["year"], "journal": series_label(r), "language": "fr" if re.search(r"[éèàç]| des | du | de la ", r["title"]) else "en",
                         "doctype": "report", "institution": "Geological Survey of Canada, Natural Resources Canada", "specialty": ""})
    part_member = {Path(m["dest"]).stem: m["name"] for m in man if m["kind"] == "pdf_from_archive" and m["status"] == "ok"}
    by_id = {r["id"]: r for r in sel}
    for stem in sorted(on_disk):                       # further documents of a record: <id>_d2 ... (stand-alone PDFs of the record, or PDFs found in its archive)
        mt = re.fullmatch(r"(.+)_d(\d+)", stem)
        if not mt or mt.group(1) not in by_id:
            continue
        base = by_id[mt.group(1)]
        mem = part_member.get(stem, "")
        docs.append({"doc_id": f"gsc:{stem}", "corpus": "gsc", "inventory_id": stem, "doi": base["doi"],
                     "title": (re.sub(r"[_\s]+", " ", Path(mem).stem) + " [part of: " + base["title"] + "]") if mem else base["title"], "authors": base["authors"],
                     "year": base["year"], "journal": series_label(base), "language": "fr" if re.search(r"[éèàç]| des | du | de la ", base["title"]) else "en", "doctype": "report",
                     "institution": "Geological Survey of Canada, Natural Resources Canada", "specialty": ""})
    DL = PSDB / "hpc" / "extract_doc_lists" / "gsc.csv"
    write_csv(DL, DOC_COLS, docs)
    pdf_bytes = collections.Counter()
    for m in man:
        if m["kind"] in ("bitstream", "pdf_from_archive") and m["status"] in ("ok", "ok_extract_failed") and str(m["dest"]).endswith(".pdf"):
            pdf_bytes[m["id"]] += int(m["bytes"] or 0)
    rep = []
    for r in sorted(sel, key=lambda r: (r["series"], int(r["year"] or 0), r["id"])):
        a = app[r["id"]]
        fs = [f for f in files.get(r["uuid"], []) if f["bundle"] == "ORIGINAL" and f["kind"] in ("data", "archive", "gis")]
        via = [inv[p["parent_uuid"]]["id"] for p in child_of.get(r["uuid"], []) if p["parent_uuid"] in inv and inv[p["parent_uuid"]]["id"] in on_disk]
        rep.append({"id": r["id"], "series": r["series"], "series_basis": r["series_basis"], "report_number": r["report_number"], "year": r["year"],
                    "title": r["title"], "authors": r["authors"], "doi": r["doi"], "areas": r["areas"], "northern": r["north"], "rules": r["rules"],
                    "appendices": a["kind"], "appendix_file_types": ",".join(a["data_ext"] or a["gis_ext"]), "ascii_table_set_layout": "yes" if a["tableset"] else "no",
                    "data_files_in_record": "; ".join(f"{f['name']} ({int(f['bytes'] or 0) / 1e6:.1f} MB)" for f in fs)[:300],
                    "pdf_downloaded": "yes" if r["id"] in on_disk else ("via volume " + via[0] if via else "no"), "pdf_bytes": pdf_bytes.get(r["id"], ""),
                    "handle_url": f"https://ostrnrcan-dostrncan.canada.ca/handle/{r['handle']}"})
    write_csv(OUT / "gsc_selected_report.csv", ["id", "series", "series_basis", "report_number", "year", "title", "authors", "doi", "areas", "northern", "rules", "appendices",
                                                 "appendix_file_types", "ascii_table_set_layout", "data_files_in_record", "pdf_downloaded", "pdf_bytes", "handle_url"], rep, bom=True)
    helpers, why_count = [], collections.Counter()
    for r in sel:
        if r["id"] in on_disk:
            continue
        fs = [f for f in files.get(r["uuid"], []) if f["bundle"] == "ORIGINAL"]
        statuses = sorted({m["status"] for (u, _n, _k), m in last.items() if u == r["uuid"] and not m["status"].startswith("skipped_policy")})
        parent_ok = any(p["parent_uuid"] in inv and inv[p["parent_uuid"]]["id"] in on_disk for p in child_of.get(r["uuid"], []))
        if parent_ok:
            continue                                            # a chapter whose volume PDF was retrieved
        if r["uuid"] not in files:
            why, prio = "not yet listed (files step not run for this record)", 3
        elif not fs and child_of.get(r["uuid"]):
            why, prio = "chapter without its own file; the volume record has no retrievable PDF either", 2
        elif not fs:
            why, prio = "no digital file in OSTR: the record has no PDF (paper or CD-ROM copy only); ask the GSC library or the PI's contacts", 2
        elif any(s == "http_401" for s in statuses):
            why, prio = "OSTR asks for a login for this record; no login was attempted: ask the GSC library", 2
        elif any(s.startswith(("http_403", "robots", "bot_check")) for s in statuses):
            why, prio = f"OSTR refused the script ({', '.join(statuses)}): download in a browser", 1
        elif not any(f["kind"] == "pdf" for f in fs) and any(s in ("ok", "partial") for s in statuses):
            why, prio = "data release only: the archive was retrieved but holds no report PDF (the report may be a separate record)", 3
        elif "too_big" in statuses:
            big = max((int(f["bytes"] or 0) for f in fs if f["kind"] in ("pdf", "archive")), default=0)
            why, prio = f"file above the size cap ({big / 1e6:.0f} MB): download by hand or raise --max-pdf-mb / --max-zip-mb", 3
        elif not any(f["kind"] in ("pdf", "archive") for f in fs):
            why, prio = "the record has data files only (no report PDF)", 3
        else:
            why, prio = f"not retrieved ({', '.join(statuses) or 'not attempted yet'})", 3
        why_count[why.split(" (")[0].split(":")[0]] += 1
        helpers.append({"priority": prio, "doc_id": f"gsc:{r['id']}", "doi": r["doi"], "title": r["title"], "authors": r["authors"], "year": r["year"],
                        "journal": series_label(r), "language": "en", "abstract_screen": "not screened (selected by metadata rules)",
                        "families": "", "why_not_retrieved": why, "url_tried": f"https://ostrnrcan-dostrncan.canada.ca/handle/{r['handle']}" if r["handle"] else "",
                        "save_as": f"gsc_{r['id']}.pdf", "tdm_attempts": ";".join(statuses)})
    helpers.sort(key=lambda h: (h["priority"], h["year"] or 0))
    write_csv(OUT / "helpers_gsc.csv", HELPER_COLS, helpers, bom=True)
    c = collections.Counter
    inv_rows = list(inv.values())
    scope_rows = [r for r in inv_rows if r["in_series_scope"] == "yes"]
    mrows = [m for m in last.values() if m["kind"] in ("bitstream", "pdf_from_archive")]                 # one (the latest) row per file
    ok_pdf = [m for m in mrows if m["status"] in ("ok", "ok_extract_failed") and str(m["dest"]).endswith(".pdf")]
    ok_data = [m for m in mrows if m["status"] in ("ok", "ok_extract_failed", "partial") and not str(m["dest"]).endswith(".pdf")]
    legacy = []
    if RAW.exists():
        for p in sorted(RAW.glob("*/**/*")):
            if p.is_file() and LICENCE_MEMBER.search(p.name) and p.suffix.lower() in (".txt", ".htm", ".html", ".rtf", "") and "_api" not in p.parts:
                try:
                    head = re.sub(r"\s+", " ", p.read_text(encoding="utf-8", errors="replace"))[:260]
                except OSError:
                    continue
                if re.search(r"licen[cs]e|agreement|end[- ]user", head, re.I):
                    legacy.append({"file": str(p.relative_to(DATA)), "head": head})
    text_dir, ocr_man = DATA / "text" / "gsc", read_csv_rows(OUT / "ocr_gsc_manifest.csv")
    needs = read_csv_rows(OUT / "needs_ocr_gsc.csv")
    ext_sum = json.loads((OUT / "summary_extract_text_gsc.json").read_text()) if (OUT / "summary_extract_text_gsc.json").exists() else {}
    summary = {
        "source": "GSC publications in the Open Science and Technology Repository (OSTR, DSpace 7.3; GEOSCAN's successor)",
        "found": {"ostr_items_matching_the_topic_queries": len(inv_rows), "by_kind": dict(c(r["kind"] for r in inv_rows)),
                  "in_gsc_series_scope (report, book, web, numbered chapter)": len(scope_rows),
                  "series_of_those (inferred, see series_basis)": dict(c(r["series"] or "-" for r in scope_rows)),
                  "with_a_GEOSCAN_id": sum(r["in_geoscan"] == "yes" for r in inv_rows)},
        "selected": {"items": len(sel), "by_series": dict(c(r["series"] or "-" for r in sel)), "by_rule": dict(c(x.split(" ")[0] for r in sel for x in r["rules"].split("; "))),
                     "northern": sum(r["north"] == "yes" for r in sel), "by_decade": dict(sorted(c(str((int(r["year"]) // 10 * 10) if r["year"] else "n/a") for r in sel).items()))},
        "with_digital_appendices": {
            "records_listed_in_the_files_step": sum(a["listed"] for a in app.values()),
            "data_files_present (txt/csv/xls/xlsx/mdb/dbf, or a zip with such members)": sum(a["kind"] == "data" for a in app.values()),
            "gis_only (shapefiles, geodatabases, rasters: map layers, not sample tables)": sum(a["kind"] == "gis_only" for a in app.values()),
            "pdf_only": sum(a["kind"] == "pdf_only" for a in app.values()),
            "no_file_in_record": sum(a["kind"] == "no_file" for a in app.values()),
            "not_listed_yet": sum(a["kind"] == "unknown" for a in app.values()),
            "by_data_extension": dict(c(e for a in app.values() for e in a["data_ext"])),
            "ASCII_table_set_layout_like_OF4924_6041_6677 (Location + Sample + Ground Ice/Soil .txt)": sorted(i for i, a in app.items() if a["tableset"]),
            "ids_with_data_files": sorted(i for i, a in app.items() if a["kind"] == "data")},
        "downloaded": {"records_with_a_pdf": len(on_disk & {r["id"] for r in sel}), "pdf_files_ok": len(ok_pdf), "pdf_bytes": sum(int(m["bytes"] or 0) for m in ok_pdf),
                       "data_files_ok (stand-alone files and archives)": len(ok_data), "data_bytes": sum(int(m["bytes"] or 0) for m in ok_data),
                       "archive_members_extracted": sum(1 for m in man if m["kind"] == "member"),
                       "records_with_data_downloaded": len({m["uuid"] for m in ok_data}),
                       "pdfs_adopted_from_unpacked_archives": len(read_csv_rows(OUT / "gsc_pdf_parts.csv")),
                       "by_status": dict(c(m["status"].split(":")[0] for m in mrows))},
        "text": {"documents_with_text": len(list(text_dir.glob("*.txt"))) if text_dir.exists() else 0, "extract_text_summary": ext_sum},
        "ocr": {"documents_needing_ocr (no text layer)": len(needs), "ocr_manifest_rows": len(ocr_man),
                "ocr_pages": sum(int(m.get("pages_ocr") or 0) for m in ocr_man)},
        "blocked_to_helpers_list": {"file": "hpc/out/helpers_gsc.csv", "rows": len(helpers), "by_reason": dict(why_count)},
        "licence": "Open Government Licence - Canada (OSTR record, dc.rights.license); PDFs and data are public documents of the Government of Canada",
        "legacy_end_user_agreements_found_in_archives": legacy[:12],
        "access": {"geoscan_host": "geoscan.nrcan.gc.ca does not resolve from Albedo (2026-10-13); OSTR carries the GEOSCAN collection",
                   "api": API, "oai_pmh": "https://ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca/server/oai/request (works: Identify, ListSets, ListMetadataFormats)",
                   "robots": "front end disallows /search, /admin etc.; back end has no robots.txt (404)", "user_agent": PF.UA, "email_in_requests": False},
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (OUT / "summary_gsc.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: summary[k] for k in ("found", "selected", "downloaded", "blocked_to_helpers_list")}, indent=1, ensure_ascii=False)[:3500])
    print("doc list rows:", len(docs), "->", DL)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enumerate")
    e.add_argument("--only", default="", help="comma list of query names (%s)" % ",".join(QUERIES))
    e.add_argument("--max-pages", type=int, default=0)
    e.add_argument("--start-page", type=int, default=0, help="first page (0-based) of every query run (resume after a failed page)")
    e.add_argument("--delay", type=float, default=2.5)
    e.add_argument("--scope-geoscan", action="store_true", help="restrict to the GEOSCAN collection")
    e.set_defaults(fn=cmd_enumerate)
    s = sub.add_parser("stats")
    s.add_argument("--show", default="nrcan.filetype,nrcan.media,dc.type,nrcan.area,dc.rights.license,nrcan.openaccess,dc.language.iso")
    s.set_defaults(fn=cmd_stats)
    sl = sub.add_parser("select")
    sl.set_defaults(fn=cmd_select)
    q = sub.add_parser("adopt")
    q.add_argument("--ids", default="")
    q.add_argument("--limit", type=int, default=0)
    q.add_argument("--min-kb", type=float, default=100.0)
    q.add_argument("--max-per-record", type=int, default=150)
    q.add_argument("--max-pdf-mb", type=float, default=250.0)
    q.add_argument("--dry-run", action="store_true")
    q.set_defaults(fn=cmd_adopt)
    for name, fn in (("parents", cmd_parents), ("files", cmd_files), ("download", cmd_download)):
        q = sub.add_parser(name)
        q.add_argument("--ids", default="", help="comma list of inventory ids (tests); default = every selected record")
        q.add_argument("--limit", type=int, default=0)
        q.add_argument("--delay", type=float, default=2.5, help="seconds between two requests to the same host")
        if name == "download":
            q.add_argument("--max-pdf-mb", type=float, default=150.0)
            q.add_argument("--max-zip-mb", type=float, default=400.0, help="a zip above this is read member by member through HTTP Range (PDFs and data-like files only)")
            q.add_argument("--max-member-mb", type=float, default=200.0, help="largest member read from an oversized zip")
            q.add_argument("--max-partial-mb", type=float, default=1200.0, help="compressed bytes read from one oversized zip")
            q.add_argument("--partial-block-mb", type=float, default=8.0, help="size of one HTTP Range request when reading an oversized zip")
            q.add_argument("--max-data-mb", type=float, default=200.0)
            q.add_argument("--max-pdfs", type=int, default=6, help="PDFs kept per record (the report and its appendices)")
            q.add_argument("--dry-run", action="store_true")
        q.set_defaults(fn=fn)
    q = sub.add_parser("lists")
    q.set_defaults(fn=cmd_lists)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
