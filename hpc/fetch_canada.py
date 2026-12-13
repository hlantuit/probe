"""Fetch the open Canadian permafrost-borehole sources for hpc/canada_adapter.py (no logins).

Everything lands under $DATA/raw/canada/<source_id>/ as plain files (zip archives are opened remotely with HTTP Range
requests and only the members the adapter needs are stored; the whole archive is downloaded only if the server ignores
Range). A manifest with url, sha256, bytes and licence of every stored file is written to
  $DATA/raw/canada/manifest.csv      (re-fetchable record, scratch)
  $PSDB/hpc/out/manifest_canada.csv  (copy on work)
  $PSDB/hpc/out/fetch_canada_summary.json
so that everything on scratch can be re-fetched after the 90-day purge.

Sources (all verified 2026-10-13, see the report that came with this script):
  pin             NRCan Permafrost Information Network geotechnical borehole database (GeoPackage, 14,745 boreholes), OGL-Canada 2.0
  gsc_of4924      GSC Open File 4924, Mackenzie Valley/Delta borehole database (ASCII tables), doi 10.4095/220383
  gsc_of6041      GSC Open File 6041, central/southern Mackenzie Corridor sites (ASCII tables), doi 10.4095/226435
  gsc_of6677      GSC Open File 6677, northern Mackenzie Corridor sites (ASCII tables), doi 10.4095/287167
  ntgs_of8652     NWT Open Report 2019-012 = GSC Open File 8652, Ensom et al. 2020, Appendix G workbook, doi 10.4095/321869
  ntgs_2022_002   NWT Open Report 2022-002, Castagner et al. 2022, appendices + raw data workbooks, doi 10.46887/2022-002
  nordicana       Nordicana D25 / D40 / D75 landing pages. The DATA ZIPS are only fetched with --accept-nordicana-terms:
                  the download page asks the user to click 'I accept the terms of use' (Nordicana D terms of use +
                  CEN data policy). The script never accepts them by itself.
Not fetched on purpose: GSC Open File 3912 (MS Access .mdb only; see report), OF 8652 appendices A-F, I (Word) and H (pile
forms), the 100 MB OF 8652 pdf; the big report pdfs of OF 6041 / 6677 (use --with-docs).

Run (Albedo):  sbatch -J psdb_canada_fetch fetch.sbatch hpc/fetch_canada.py
Options: --only a,b  --with-docs  --accept-nordicana-terms  --force  --check  --list  --out DIR  --max-file-mb N
"""
import argparse
import csv
import hashlib
import html
import http.cookiejar
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

UA = "psdb-fetch-canada/1.0 (permafrost sample database; open data only)"
OSTR_FILE = "https://ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca/server/api/core/bitstreams/{}/content"
OSTR_ITEM = "https://ostr-backend-prod.azure.cloud.nrcan-rncan.gc.ca/server/api/pid/find?id=hdl:{}"
CROSSREF = "https://api.crossref.org/works/{}"
DOC_AUTO_MAX = 5_000_000          # report pdfs up to this size are fetched without --with-docs
OGL = "OGL-Canada-2.0"
OGL_NOTE = ("Open Government Licence - Canada version 2.0 (https://open.canada.ca/en/open-government-licence-canada): the licence "
            "stated by the Crossref/OSTR records of the publication. The archive also holds the legacy GSC end-user agreement "
            "for CD-ROM data (licence file stored beside the data); the PI should confirm which governs redistribution.")
NTGS_NOTE = ("NTGS terms of use (verbatim, workbook sheet Disclaimer-Copyright / report p. 2): 'All rights in this publication are "
             "reserved. Use of any data, graphs, tables, maps or other products obtained through this publication, whether direct "
             "or indirect, must be fully acknowledged and/or cited.' Not an open licence; the GSC co-publication (OF 8652) is "
             "listed under OGL-Canada by Crossref. PI decision needed before any public release.")
NORDICANA_NOTE = ("Nordicana D terms of use https://nordicana.cen.ulaval.ca/en/terms-of-use (attribution, disclaimer) and the "
                  "Nordicana D and CEN Data Policy (2013-02-14): 'freely and openly accessible'. The download page requires a "
                  "click on 'I accept the terms of use'.")

# member rule: (regex on the member path, kind) kind 'data' always, 'doc' only if small or --with-docs
SOURCES = {
    "pin": {
        "title": "Permafrost information network, geotechnical borehole database (NRCan, GSC)",
        "licence": OGL, "licence_note": "CKAN record ac1d5677-6b30-58b8-bbcc-c509d1ad7ba1: licence ca-ogl-lgo (Open Government Licence - Canada 2.0)",
        "items": [
            {"kind": "zip", "url": "https://ftp.maps.canada.ca/pub/nrcan_rncan/Geology_Geologie/permafrost_pergelisol/borehole_forage/pin_borehole_rip_forage.zip",
             "members": [(r"pin_borehole_rip_forage\.gpkg$", "data")]},
            {"kind": "file", "name": "ckan_package.json",
             "url": "https://open.canada.ca/data/api/3/action/package_show?id=ac1d5677-6b30-58b8-bbcc-c509d1ad7ba1"},
            {"kind": "file", "name": "esri_layer0.json",
             "url": "https://maps-cartes.services.geo.ca/server_serveur/rest/services/NRCan/pin_en/MapServer/0?f=json"},
        ]},
    "gsc_of4924": {
        "title": "Digital borehole geotechnical database for the Mackenzie Valley/Delta region (Smith et al. 2005, GSC OF 4924)",
        "licence": OGL, "licence_note": OGL_NOTE,
        "items": [
            {"kind": "zip", "url": OSTR_FILE.format("5dc70073-bb8e-4214-967c-ab2fa275acba"),
             "members": [(r"txt files/(basic_geotechnical|comments|ground_ice|location|metatable|miscellaneous|sample|soil|strength|who)\.txt$", "data"),
                         (r"^readme\.txt$", "data"), (r"^licence agreement\.txt$", "data"), (r"^OF 4924\.pdf$", "doc")]},
            {"kind": "file", "name": "ostr_item.json", "url": OSTR_ITEM.format("1845/184185")},
            {"kind": "file", "name": "crossref.json", "url": CROSSREF.format("10.4095/220383")},
        ]},
    "gsc_of6041": {
        "title": "Geotechnical database and descriptions of permafrost monitoring sites established 2006-07 in the central and southern Mackenzie Corridor (Smith et al. 2009, GSC OF 6041)",
        "licence": OGL, "licence_note": OGL_NOTE,
        "items": [
            {"kind": "zip", "url": OSTR_FILE.format("15996c8c-6e11-4bf8-bb8f-2e38f99443c4"),
             "members": [(r"^txt/[^/]+\.txt$", "data"), (r"^readme\.txt$", "data"), (r"^licence_e\.txt$", "data"), (r"^GSC OF6041\.pdf$", "doc")]},
            {"kind": "file", "name": "ostr_item.json", "url": OSTR_ITEM.format("1845/178319")},
            {"kind": "file", "name": "crossref.json", "url": CROSSREF.format("10.4095/226435")},
        ]},
    "gsc_of6677": {
        "title": "Geotechnical database and descriptions of permafrost monitoring sites established 2006-2010 in the northern Mackenzie Corridor (Wolfe et al. 2010, GSC OF 6677)",
        "licence": OGL, "licence_note": OGL_NOTE,
        "items": [
            {"kind": "zip", "url": OSTR_FILE.format("d6892a0a-339d-4c50-a196-2a3999ffa181"),
             "members": [(r"^txt/[^/]+\.txt$", "data"), (r"^readme_of6677_e\.txt$", "data"), (r"^licence_agreement_e\.txt$", "data"),
                         (r"^GSC_OF6677\.pdf$", "doc")]},
            {"kind": "file", "name": "ostr_item.json", "url": OSTR_ITEM.format("1845/159868")},
            {"kind": "file", "name": "crossref.json", "url": CROSSREF.format("10.4095/287167")},
        ]},
    "ntgs_of8652": {
        "title": "Permafrost geotechnical borehole data synthesis: 2013-2017 Inuvik-Tuktoyaktuk region (Ensom et al. 2020; NWT Open Report 2019-012 = GSC Open File 8652)",
        "licence": None, "licence_label": "NTGS terms of use (all rights reserved, citation required)", "licence_note": NTGS_NOTE,
        "items": [
            {"kind": "zip", "url": OSTR_FILE.format("9eceae2e-e3f7-4d2b-b7c3-2f9d9565383f"),
             "members": [(r"^AppG/[^/]+\.xlsx$", "data"), (r"^of_8652_readme\.rtf$", "data")]},
            {"kind": "file", "name": "ostr_item.json", "url": OSTR_ITEM.format("1845/140736")},
            {"kind": "file", "name": "crossref.json", "url": CROSSREF.format("10.4095/321869")},
        ]},
    "ntgs_2022_002": {
        "title": "A cryostratigraphic synthesis of Inuvik to Tuktoyaktuk Highway corridor geotechnical boreholes (2012-2017) (Castagner et al. 2022; NWT Open Report 2022-002)",
        "licence": None, "licence_label": "NTGS terms of use (all rights reserved, citation required)", "licence_note": NTGS_NOTE,
        "items": [
            {"kind": "aspnet_zip", "url": "https://app.nwtgeoscience.ca/Journal.aspx?refnum=2022-002", "button": "btnDownload",
             "members": [(r".*", "data")]},
            {"kind": "file", "name": "crossref.json", "url": CROSSREF.format("10.46887/2022-002")},
        ]},
    "nordicana": {
        "title": "Nordicana D (Centre d'etudes nordiques, Universite Laval): D25 ADAPT permafrost cores, D40 Bylot ground-ice isotopes, D75 Bylot radiocarbon",
        "licence": None, "licence_label": "Nordicana D terms of use and CEN data policy (attribution, click-through)",
        "licence_note": NORDICANA_NOTE,
        "items": [
            {"kind": "file", "name": "d25_landing.html", "url": "https://nordicana.cen.ulaval.ca/en/publication?doi=10.5885%2F45427AD-06F05740704B4CA3"},
            {"kind": "file", "name": "d40_landing.html", "url": "https://nordicana.cen.ulaval.ca/en/publication?doi=10.5885%2F45564CE-8A9A55185FBD4283"},
            {"kind": "file", "name": "d75_landing.html", "url": "https://nordicana.cen.ulaval.ca/en/publication?doi=10.5885%2F45651CE-C6FD628F45E44578"},
            {"kind": "file", "name": "terms_of_use.html", "url": "https://nordicana.cen.ulaval.ca/en/terms-of-use"},
            {"kind": "file", "name": "en_datapolicy.pdf", "url": "https://nordicana.cen.ulaval.ca/document/en_datapolicy.pdf"},
            {"kind": "nordicana_data", "landing": ["d25_landing.html", "d40_landing.html", "d75_landing.html"]},
        ]},
}
MANIFEST_COLS = ["source_id", "file", "url", "retrieved_utc", "http_status", "bytes", "sha256", "licence", "licence_note",
                 "container_url", "container_bytes", "note"]


# ------------------------------------------------------------------------------------------------------------------
# HTTP helpers
# ------------------------------------------------------------------------------------------------------------------
class RangeUnsupported(Exception):
    pass


def http_get(url, *, headers=None, data=None, opener=None, timeout=120, attempts=4):
    """(status, headers, body bytes); retries on network errors and 5xx/429. 4xx other than 429 raise at once."""
    last = None
    for k in range(attempts):
        req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
        try:
            r = (opener.open(req, timeout=timeout) if opener else urllib.request.urlopen(req, timeout=timeout))
            with r:
                return r.getcode(), r.headers, r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, OSError) as e:
            last = e
        time.sleep(2 ** k)
    raise last


class RangeFile(io.RawIOBase):
    """Seekable read-only file over HTTP Range requests, with a block cache (zipfile.ZipFile can open it)."""
    BLOCK = 1 << 19

    def __init__(self, url):
        self.url, self.pos, self.cache, self.bytes_fetched = url, 0, {}, 0
        status, hdr, _ = http_get(url, headers={"Range": "bytes=0-0"})
        cr = hdr.get("Content-Range")
        if status != 206 or not cr:
            raise RangeUnsupported(f"{url}: status {status}, no Content-Range")
        self.size = int(cr.split("/")[1])

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def _block(self, i):
        if i not in self.cache:
            lo, hi = i * self.BLOCK, min((i + 1) * self.BLOCK, self.size) - 1
            status, _, body = http_get(self.url, headers={"Range": f"bytes={lo}-{hi}"}, timeout=300)
            if status != 206 or len(body) != hi - lo + 1:
                raise RangeUnsupported(f"{self.url}: short or non-206 answer for bytes {lo}-{hi}")
            self.cache[i] = body
            self.bytes_fetched += len(body)
            if len(self.cache) > 12:                      # keep memory flat for big members
                self.cache.pop(next(iter(self.cache)))
        return self.cache[i]

    def read(self, n=-1):
        if n < 0 or self.pos + n > self.size:
            n = self.size - self.pos
        out, end = [], self.pos + n
        while self.pos < end:
            i = self.pos // self.BLOCK
            blk = self._block(i)
            off = self.pos - i * self.BLOCK
            take = blk[off:off + (end - self.pos)]
            out.append(take)
            self.pos += len(take)
        return b"".join(out)

    def readinto(self, b):
        d = self.read(len(b))
        b[:len(d)] = d
        return len(d)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ------------------------------------------------------------------------------------------------------------------
# manifest
# ------------------------------------------------------------------------------------------------------------------
class Manifest:
    def __init__(self, path):
        self.path, self.rows = Path(path), {}
        if self.path.exists():
            for r in csv.DictReader(open(self.path, encoding="utf-8", newline="")):
                self.rows[(r["source_id"], r["file"])] = r

    def get(self, source_id, rel):
        return self.rows.get((source_id, rel))

    def put(self, row):
        row = {c: row.get(c, "") for c in MANIFEST_COLS}
        self.rows[(row["source_id"], row["file"])] = row

    def write(self, *paths):
        for p in (self.path,) + tuple(Path(x) for x in paths):
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=MANIFEST_COLS)
                w.writeheader()
                for k in sorted(self.rows):
                    w.writerow(self.rows[k])


class Fetcher:
    def __init__(self, root, manifest, args):
        self.root, self.man, self.a = Path(root), manifest, args
        self.rf_ok = True
        self.stats = {"fetched": 0, "skipped_unchanged": 0, "failed": 0, "bytes": 0, "http_bytes": 0, "not_fetched": []}
        self.log = []

    # -- storing a file ------------------------------------------------------------------------------------------
    def store(self, sid, rel, data, *, url, status, src, container_url="", container_bytes="", note=""):
        dest = self.root / sid / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, dest)
        self.man.put({"source_id": sid, "file": rel, "url": url, "retrieved_utc": utc_now(), "http_status": status,
                      "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "licence": src["licence"] or src.get("licence_label", ""),
                      "licence_note": src["licence_note"], "container_url": container_url, "container_bytes": container_bytes,
                      "note": note})
        self.stats["fetched"] += 1
        self.stats["bytes"] += len(data)

    def unchanged(self, sid, rel):
        row = self.man.get(sid, rel)
        p = self.root / sid / rel
        return bool(row and p.exists() and not self.a.force and sha256_of(p) == row["sha256"])

    def fail(self, sid, what, err):
        self.stats["failed"] += 1
        self.log.append(f"FAILED {sid} {what}: {type(err).__name__}: {err}"[:500])
        print(self.log[-1], flush=True)

    # -- item kinds ------------------------------------------------------------------------------------------------
    def do_file(self, sid, src, it):
        if self.unchanged(sid, it["name"]):
            self.stats["skipped_unchanged"] += 1
            return
        status, _, body = http_get(it["url"])
        self.store(sid, it["name"], body, url=it["url"], status=status, src=src)
        self.stats["http_bytes"] += len(body)

    def pick_members(self, infos, rules):
        out = []
        for i in infos:
            if i.is_dir():
                continue
            for rx, kind in rules:
                if re.search(rx, i.filename):
                    out.append((i, kind))
                    break
        return out

    def extract(self, sid, src, z, url, size, picked):
        for info, kind in picked:
            if kind == "doc" and not (self.a.with_docs or info.file_size <= DOC_AUTO_MAX):
                self.stats["not_fetched"].append(f"{sid}/{info.filename} ({info.file_size} bytes): documentation pdf, use --with-docs")
                continue
            if self.unchanged(sid, info.filename):
                self.stats["skipped_unchanged"] += 1
                continue
            data = z.read(info)                          # zipfile checks the CRC-32 of the member
            self.store(sid, info.filename, data, url=url + "#" + info.filename, status=206 if self.rf_ok else 200, src=src,
                       container_url=url, container_bytes=size, note=f"member of the archive, uncompressed {info.file_size} bytes, crc32 {info.CRC:08x}")

    def do_zip(self, sid, src, it):
        url, self.rf_ok = it["url"], True
        try:
            rf = RangeFile(url)
            z = zipfile.ZipFile(rf)
            picked = self.pick_members(z.infolist(), it["members"])
            unwanted = [i.filename for i in z.infolist() if not i.is_dir() and not any(i.filename == p.filename for p, _ in picked)]
            self.stats["not_fetched"].append(f"{sid}: {len(unwanted)} other archive members not needed by the adapter (listing only)")
            self.extract(sid, src, z, url, rf.size, picked)
            self.stats["http_bytes"] += rf.bytes_fetched
        except RangeUnsupported as e:
            print(f"{sid}: range requests not supported ({e}); downloading the whole archive", flush=True)
            self.rf_ok = False
            cap = int(self.a.max_file_mb * 1e6)
            status, hdr, body = http_get(url, timeout=900)
            if len(body) > cap:
                raise RuntimeError(f"archive {len(body)} bytes exceeds --max-file-mb")
            z = zipfile.ZipFile(io.BytesIO(body))
            self.extract(sid, src, z, url, len(body), self.pick_members(z.infolist(), it["members"]))
            self.stats["http_bytes"] += len(body)

    def do_aspnet_zip(self, sid, src, it):
        """NTGS landing page: a form with one 'Download' button (ASP.NET postback, no login, no data entered)."""
        url = it["url"]
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        _, _, page = http_get(url, opener=opener)
        page = page.decode("utf-8", "replace")
        fields = {m.group(1): html.unescape(m.group(2)) for m in re.finditer(r'<input type="hidden" name="(\w+)" id="\w+" value="([^"]*)"', page)}
        if "__VIEWSTATE" not in fields or it["button"] not in page:
            raise RuntimeError("landing page has no ASP.NET form with the expected download button")
        fields[it["button"]] = "Download"
        status, hdr, body = http_get(url, data=urllib.parse.urlencode(fields).encode(), opener=opener, timeout=600)
        if not body[:2] == b"PK":
            raise RuntimeError(f"download button did not return a zip (first bytes {body[:8]!r}, type {hdr.get('Content-Type')})")
        name = re.search(r'filename="?([^";]+)', hdr.get("Content-Disposition", "") or "")
        zname = name.group(1) if name else "download.zip"
        self.stats["http_bytes"] += len(body)
        if not self.unchanged(sid, zname):
            self.store(sid, zname, body, url=url + "  [POST btnDownload]", status=status, src=src, note="archive as returned by the Download button")
        z = zipfile.ZipFile(io.BytesIO(body))
        self.rf_ok = False
        self.extract(sid, src, z, url + "  [POST btnDownload]", len(body), self.pick_members(z.infolist(), it["members"]))

    def do_nordicana_data(self, sid, src, it):
        """Data zips of the Nordicana landing pages. Only with --accept-nordicana-terms (see module docstring)."""
        found = []
        for name in it["landing"]:
            p = self.root / sid / name
            if not p.exists():
                continue
            page = p.read_text(encoding="utf-8", errors="replace")
            for fid in sorted(set(re.findall(r"/en/download\?id=(\d+)", page))):
                m = re.search(r"download\?id=%s.{0,3000}?File:\s*(?:<[^>]+>\s*)*([\w.\-]+\.zip)" % fid, page, re.S)
                found.append((name.split("_")[0], fid, m.group(1) if m else f"nordicana_{fid}.zip"))
        if not found:
            self.stats["not_fetched"].append("nordicana: no download links found on the landing pages")
            return
        if not self.a.accept_nordicana_terms:
            for ds, fid, fn in found:
                self.stats["not_fetched"].append(
                    f"nordicana/{ds}/{fn} (download id {fid}): the page asks to accept the terms of use; run with "
                    f"--accept-nordicana-terms only after the PI has read https://nordicana.cen.ulaval.ca/en/terms-of-use")
            return
        for ds, fid, fn in found:
            rel = f"{ds}/{fn}"
            if self.unchanged(sid, rel):
                self.stats["skipped_unchanged"] += 1
                continue
            url = f"https://nordicana.cen.ulaval.ca/en/download?id={fid}&accept=1"
            status, hdr, body = http_get(url, timeout=900)
            if body[:2] != b"PK":
                raise RuntimeError(f"Nordicana download id {fid} did not return a zip (type {hdr.get('Content-Type')}, first bytes {body[:8]!r})")
            self.store(sid, rel, body, url=url, status=status, src=src,
                       note="downloaded with --accept-nordicana-terms (terms of use accepted by the person who ran the job)")
            self.stats["http_bytes"] += len(body)

    def run(self, only):
        for sid, src in SOURCES.items():
            if only and sid not in only:
                continue
            for it in src["items"]:
                try:
                    {"file": self.do_file, "zip": self.do_zip, "aspnet_zip": self.do_aspnet_zip,
                     "nordicana_data": self.do_nordicana_data}[it["kind"]](sid, src, it)
                except Exception as e:                   # one broken source must not stop the others
                    self.fail(sid, it.get("name") or it["url" if "url" in it else "kind"], e)
            print(sid, "done", flush=True)


def check(root, manifest):
    bad, ok = [], 0
    for (sid, rel), r in sorted(manifest.rows.items()):
        p = Path(root) / sid / rel
        if not p.exists():
            bad.append((sid, rel, "missing"))
        elif sha256_of(p) != r["sha256"]:
            bad.append((sid, rel, "sha256 differs"))
        else:
            ok += 1
    return ok, bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", default="", help="comma list of: " + ",".join(SOURCES))
    ap.add_argument("--out", default="", help="raw directory (default $DATA/raw/canada)")
    ap.add_argument("--with-docs", action="store_true", help="also fetch large report pdfs")
    ap.add_argument("--accept-nordicana-terms", action="store_true",
                    help="download the Nordicana D data zips; the person running the job thereby accepts the Nordicana D terms of use")
    ap.add_argument("--force", action="store_true", help="fetch again even if the stored file matches the manifest")
    ap.add_argument("--check", action="store_true", help="only verify the stored files against the manifest")
    ap.add_argument("--list", action="store_true", help="list sources and exit")
    ap.add_argument("--max-file-mb", type=float, default=300.0, help="cap for a whole-archive fallback download")
    a = ap.parse_args()
    if a.list:
        for sid, s in SOURCES.items():
            print(sid, "|", s["title"], "|", s["licence"] or "no open licence code")
        return 0
    data = Path(os.environ["DATA"]) if "DATA" in os.environ else None
    psdb = Path(os.environ["PSDB"]) if "PSDB" in os.environ else None
    root = Path(a.out) if a.out else (data / "raw" / "canada" if data else None)
    if root is None:
        sys.exit("set $DATA (and $PSDB) or pass --out")
    only = {x for x in a.only.split(",") if x}
    assert only <= set(SOURCES), f"--only takes {list(SOURCES)}"
    root.mkdir(parents=True, exist_ok=True)
    man = Manifest(root / "manifest.csv")
    if a.check:
        ok, bad = check(root, man)
        print(json.dumps({"files_ok": ok, "problems": bad}, indent=1))
        return 1 if bad else 0
    t0 = time.time()
    f = Fetcher(root, man, a)
    f.run(only)
    outdir = (psdb / "hpc" / "out") if psdb else root
    man.write(outdir / "manifest_canada.csv")
    ok, bad = check(root, man)
    summary = {"run": {"utc": utc_now(), "seconds": round(time.time() - t0), "raw_dir": str(root), "with_docs": a.with_docs,
                       "accept_nordicana_terms": a.accept_nordicana_terms},
               "stats": {k: v for k, v in f.stats.items() if k != "not_fetched"}, "not_fetched_on_purpose": f.stats["not_fetched"],
               "failures": f.log, "manifest_files": len(man.rows), "files_verified_against_manifest": ok, "problems": bad,
               "per_source": {sid: sum(1 for k in man.rows if k[0] == sid) for sid in SOURCES}}
    (outdir / "fetch_canada_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("stats", "failures", "files_verified_against_manifest", "per_source")}, indent=1))
    return 1 if (f.stats["failed"] or bad) else 0


if __name__ == "__main__":
    sys.exit(main())
