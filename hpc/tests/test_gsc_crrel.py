"""Offline tests of the GSC / CRREL harvesters (hpc/polite_fetch.py, fetch_gsc.py, fetch_crrel.py, check_gsc_tablesets.py, export_mdb.py, ocr_corpus.py): a loopback
mock server plays OSTR (DSpace 7), the ERDC Knowledge Core (DSpace 7, MacBinary-wrapped PDFs, Crawl-delay) and archive.org. FAKE records only, no network, nothing
outside a temporary folder (PSDB, DATA and PSDB_OUT are pointed there before the modules are imported).

What is checked
  polite_fetch   User-Agent without any e-mail address; robots.txt disallow, Crawl-delay and the per-hop check of redirects; %PDF- magic within 1024 bytes (MacBinary
                 header) and strip_macbinary; a bot-check page stops the host; 5 failures stop it; too-big files leave no .part; HTTP Range through RangeFile
  fetch_gsc      series from file names / numbers, selection rules, extract_zip (unsafe names, executables, images), partial_extract of an oversized zip through
                 Range, and the whole chain select -> files -> select -> parents -> select -> files -> download -> lists on a mock OSTR (zip with a PDF only inside,
                 a stand-alone PDF, a chapter whose volume carries the PDF, an oversized zip, a record without any file) incl. doc list, helpers list and summary
  fetch_crrel    series parser, topic rules, and enumerate -> select -> files -> download -> lists on a mock ERDC (three communities, OAI count, a MacBinary PDF, a record
                 without PDF) and a mock archive.org (a duplicate of an ERDC record, a DTIC-only record), incl. the de-duplication and the helpers list
  others         check_gsc_tablesets (layout test), export_mdb.column_types, ocr_corpus --dry-run
  python -B hpc/tests/test_gsc_crrel.py        (prints PASS / FAIL per check, exit code 1 on any failure; needs requests and pymupdf; not needed on Albedo)
"""
import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HPC = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, HPC)
sys.dont_write_bytecode = True
TMP = Path(tempfile.mkdtemp(prefix="gsc_crrel_test_"))
for k, v in (("PSDB", TMP / "psdb"), ("DATA", TMP / "data"), ("PSDB_OUT", TMP / "out")):
    os.environ[k] = str(v)
    Path(v).mkdir(parents=True, exist_ok=True)
(TMP / "psdb" / "hpc").mkdir(parents=True, exist_ok=True)
os.environ.pop("MAILTO", None)

import polite_fetch as PF          # noqa: E402
import fetch_gsc as G              # noqa: E402
import fetch_crrel as C            # noqa: E402
import check_gsc_tablesets as T    # noqa: E402
import export_mdb as X             # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:(2500 if "ran to the end" in name else 400)]) if (detail and not ok) else ""), flush=True)


# ------------------------------------------------------------------------------------------------------------ mock server
class Mock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    routes = {}                 # exact path -> (status, headers, body) | callable(handler, query) -> (status, headers, body)
    prefixes = []               # (prefix, callable)
    log = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        Mock.log.append({"t": time.time(), "path": u.path, "query": u.query, "ua": self.headers.get("User-Agent", ""), "range": self.headers.get("Range")})
        spec = Mock.routes.get(u.path)
        if spec is None:
            for pre, fn in Mock.prefixes:
                if u.path.startswith(pre):
                    spec = fn
                    break
        if spec is None:
            return self._send(404, {}, b"not found")
        status, headers, body = spec(self, q) if callable(spec) else spec
        headers = dict(headers)
        rng = self.headers.get("Range")
        if rng and status == 200 and isinstance(body, (bytes, bytearray)) and not headers.pop("X-No-Range", None):
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            a = int(m.group(1))
            b = min(int(m.group(2) or len(body) - 1), len(body) - 1)
            headers["Content-Range"] = f"bytes {a}-{b}/{len(body)}"
            return self._send(206, headers, bytes(body[a:b + 1]))
        headers.pop("X-No-Range", None)
        self._send(status, headers, body if isinstance(body, (bytes, bytearray)) else str(body).encode())

    def _send(self, status, headers, body):
        no_len = headers.pop("X-No-Length", None)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        if no_len:
            self.send_header("Connection", "close")
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def j(obj):
    return (200, {"Content-Type": "application/json"}, json.dumps(obj).encode())


SERVER = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
BASE = f"http://127.0.0.1:{SERVER.server_address[1]}"
threading.Thread(target=SERVER.serve_forever, daemon=True).start()


def reset_mock():
    Mock.routes, Mock.prefixes, Mock.log = {}, [], []


def make_pdf(text="hello", pages=1):
    import pymupdf
    d = pymupdf.open()
    for i in range(pages):
        pg = d.new_page()
        for k in range(30):
            pg.insert_text((72, 72 + 18 * k), f"{text} page {i + 1} line {k}: borehole 87-3 moisture content 48.3 percent of dry weight at 1.20 m")
    return d.tobytes()


def macbinary(data, name="REPORT.pdf"):
    hdr = bytearray(128)
    hdr[1] = len(name)
    hdr[2:2 + len(name)] = name.encode()
    hdr[83:87] = len(data).to_bytes(4, "big")
    return bytes(hdr) + data + b"\x00" * (-len(data) % 128) + b"RESOURCEFORK-DATA"


def make_zip(members, extra_infos=()):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in members.items():
            z.writestr(n, b)
        for n, b in extra_infos:
            z.writestr(zipfile.ZipInfo(n), b)
    return bio.getvalue()


def rows(path):
    p = Path(path)
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# ================================================================================================================= polite_fetch
def test_polite():
    check("User-Agent names the project and carries no e-mail address", "@" not in PF.UA and "mailto" not in PF.UA.lower() and PF.UA.startswith("AWI-"), PF.UA)
    check("polite_fetch selftest (robots matcher)", PF.selftest())
    pdf = make_pdf("a test report")
    reset_mock()
    Mock.routes = {
        "/robots.txt": (200, {}, b"User-agent: *\nCrawl-delay: 1\nDisallow: /private/\n"),
        "/private/x": (200, {}, b"secret"), "/ok": (200, {}, b"fine"),
        "/redir": (302, {"Location": "/private/y"}, b""), "/redir_ok": (302, {"Location": "/ok"}, b""),
        "/mac.pdf": (200, {}, macbinary(pdf)), "/plain.pdf": (200, {}, pdf),
        "/html.pdf": (200, {"Content-Type": "text/html"}, b"<html><title>Just a moment...</title>challenge-platform</html>"),
        "/notpdf": (200, {"Content-Type": "text/html"}, b"<html>an ordinary page</html>"),
        "/big": (200, {}, b"x" * 3_000_000), "/big_nolen": (200, {"X-No-Length": "1", "X-No-Range": "1"}, b"x" * 3_000_000),
        "/err503": (503, {}, b"busy"),
    }
    P = PF.Polite(delay=0.05)
    r = P.get(BASE + "/private/x")
    check("robots.txt disallow is obeyed (no request to the path)", r.status == "robots_disallowed" and not any(e["path"] == "/private/x" for e in Mock.log), r)
    r = P.get(BASE + "/redir")
    check("a redirect into a disallowed path is refused hop by hop", r.status == "robots_disallowed" and not any(e["path"] == "/private/y" for e in Mock.log), r)
    t0 = time.time()
    P.get(BASE + "/ok")
    P.get(BASE + "/ok")
    check("Crawl-delay of robots.txt overrides the configured delay (>= 1 s between two requests)", time.time() - t0 >= 1.0, f"{time.time() - t0:.2f} s")
    r = P.get(BASE + "/redir_ok")
    check("a harmless redirect is followed", r.status == "ok" and r.data == b"fine", r)
    check("every request carried the project User-Agent", all(e["ua"] == PF.UA for e in Mock.log), {e["ua"] for e in Mock.log})
    d = TMP / "dl"
    d.mkdir(exist_ok=True)
    r = P.get(BASE + "/mac.pdf", magic=b"%PDF-", dest=d / "mac.pdf")
    check("a MacBinary-wrapped PDF passes the %PDF- check (header within 1024 bytes) and is stored with its sha256",
          r.status == "ok" and (d / "mac.pdf").exists() and r.sha256 and not (d / "mac.pdf.part").exists(), r)
    check("strip_macbinary rewrites it as the plain PDF", PF.strip_macbinary(d / "mac.pdf") and (d / "mac.pdf").read_bytes() == pdf)
    r = P.get(BASE + "/plain.pdf", magic=b"%PDF-", dest=d / "plain.pdf")
    check("a plain PDF is left alone by strip_macbinary", r.status == "ok" and not PF.strip_macbinary(d / "plain.pdf") and (d / "plain.pdf").read_bytes() == pdf)
    r = P.get(BASE + "/notpdf", magic=b"%PDF-", dest=d / "np.pdf")
    check("an HTML page is not stored as a PDF", r.status == "not_pdf" and not (d / "np.pdf").exists() and not (d / "np.pdf.part").exists(), r)
    r = P.get(BASE + "/big", magic=None, dest=d / "big.bin", max_bytes=1_000_000)
    check("a file above max_bytes (Content-Length) is not fetched", r.status == "too_big" and not (d / "big.bin").exists(), r)
    r = P.get(BASE + "/big_nolen", magic=None, dest=d / "big2.bin", max_bytes=1_000_000)
    check("a file above max_bytes without Content-Length stops mid-stream and leaves no .part file",
          r.status == "too_big" and not (d / "big2.bin").exists() and not (d / "big2.bin.part").exists(), r)
    P2 = PF.Polite(delay=0.0)
    r1 = P2.get(BASE + "/html.pdf", magic=b"%PDF-", dest=d / "h.pdf")
    r2 = P2.get(BASE + "/ok")
    check("a bot-check page stops the host for the run and is never retried", r1.status == "bot_check" and r2.status == "host_blocked" and P2.stopped(), (r1, r2))
    P3 = PF.Polite(delay=0.0)
    st = [P3.get(BASE + "/err503").status for _ in range(7)]
    check("5 failures in a row stop the host (circuit breaker)", st[:5] == ["http_503"] * 5 and st[5] == "host_blocked", st)
    # Range through RangeFile
    z = make_zip({"a.txt": b"A" * 5000, "doc/report.pdf": pdf, "map.jpg": b"J" * 4000})
    Mock.routes["/z.zip"] = (200, {}, z)
    Mock.routes["/z_norange.zip"] = (200, {"X-No-Range": "1"}, z)
    P4 = PF.Polite(delay=0.0)
    rf = PF.RangeFile(P4, BASE + "/z.zip", block=2048)
    zf = zipfile.ZipFile(rf)
    check("RangeFile lets zipfile list a remote archive from its central directory", sorted(zf.namelist()) == ["a.txt", "doc/report.pdf", "map.jpg"] and rf.bytes_fetched < len(z) * 2,
          (zf.namelist(), rf.bytes_fetched, len(z)))
    check("a member read through Range is intact", zf.read("doc/report.pdf") == pdf)
    try:
        PF.RangeFile(PF.Polite(delay=0.0), BASE + "/z_norange.zip", block=2048)
        check("a server without Range support is refused by RangeFile (no full download by accident)", False)
    except PF.RangeUnsupported:
        check("a server without Range support is refused by RangeFile (no full download by accident)", True)


# ================================================================================================================= fetch_gsc
def osm(**kw):
    """OSTR-style metadata dict of lists of strings (as stored by slim_md)."""
    md = {k: (v if isinstance(v, list) else [v]) for k, v in kw.items() if v not in (None, "")}
    return md


def test_gsc_logic():
    md = osm(**{"nrcan.reportnumber": "4924", "dc.type": "Report", "dc.date.issued": "2005-04-01"})
    s = G.series_of(md, "report", 2005, "of_4924.zip")
    check("series from the file name of_4924.zip -> Open File 4924, id of4924", s[0] == "Open File" and s[3] == "of4924" and "file" in s[1], s)
    s = G.series_of(osm(**{"nrcan.reportnumber": "2008-20"}), "report", 2008, "cr_2008_20.pdf")
    check("cr_2008_20.pdf -> Current Research 2008-20", s[0] == "Current Research" and s[3] == "cr2008-20", s)
    s = G.series_of(osm(**{"nrcan.reportnumber": "83-11"}), "report", 1983, "epbof_83_11.zip")
    check("epbof_83_11.zip -> Earth Physics Branch Open File", s[0].startswith("Earth Physics") and s[3] == "epbof83-11", s)
    s = G.series_of(osm(**{"nrcan.reportnumber": "7392"}), "report", 2013, "")
    check("without a file name a number that fits the year is an Open File (inferred)", s[0] == "Open File" and "inferred" in s[1], s)
    s = G.series_of(osm(**{"nrcan.reportnumber": "2004-D1", "nrcan.monographic.title": "Current Research 2004"}), "report", 2004, "")
    check("the parent title settles Current Research", s[0] == "Current Research" and s[3] == "cr2004-d1", s)
    s = G.series_of(osm(**{"nrcan.reportnumber": "585"}), "report", 2005, "")
    check("a small number without evidence stays 'numbered report'", s[0].startswith("numbered") and s[3] == "n585", s)
    check("GEOSCAN spacing 'Ice - Wedges' is normalised", G.norm_text("Ice - Wedges As Indicators") == "Ice-Wedges As Indicators")

    def item(uuid, handle, title, **kw):
        base = {"dc.title": title, "dc.type": "Report", "dc.type_en": "Report", "dc.date.issued": "2009-05-01", "dc.identifier.gid": uuid[-4:].upper()}
        base.update(kw)
        return {"uuid": uuid, "handle": handle, "name": title, "lastModified": "", "metadata": {k: (v if isinstance(v, list) else [v]) for k, v in base.items()}}

    t1 = G.classify(item("u-0001", "1845/1", "Permafrost conditions along the Mackenzie Valley highway", **{"nrcan.area": "Mackenzie Valley", "nrcan.reportnumber": "6041"}))
    check("permafrost in the title of a northern report selects it (S1)", t1["selected"] == "yes" and t1["rules"].startswith("S1"), t1["rules"])
    t2 = G.classify(item("u-0002", "1845/2", "Gold grains in till samples from the southern Core Zone, Quebec", **{"dc.description.abstract": "Drill core permafrost mention"}))
    check("'Core Zone' is not a borehole core and a till-sample report is not selected", t2["selected"] == "no", t2["rules"])
    t3 = G.classify(item("u-0003", "1845/3", "Mackenzie valley geotechnical data bank, central Mackenzie valley", **{"nrcan.reportnumber": "423"}))
    check("a geotechnical data bank of the north is selected by the title rule S8", t3["selected"] == "yes" and "S8" in t3["rules"], t3["rules"])
    t4 = G.classify(item("u-0004", "1845/4", "Permafrost carbon and climate", **{"dc.type": "Article", "dc.type_en": "Article"}))
    check("a journal article is found but not selected (out of the GSC series scope)", t4["selected"] == "no" and t4["in_series_scope"] == "no", t4)
    t5 = G.classify(item("u-0005", "1845/5", "Rock-Eval/TOC data for boreholes in the Liard Basin, Yukon"))
    check("petroleum borehole data without permafrost terms are not selected", t5["selected"] == "no", t5["rules"])
    t6 = G.classify(item("u-0006", "1845/6", "Workshop chapter", **{"dc.relation.ispartof": ['<a href="https://ostrnrcan-dostrncan.canada.ca/handle/1845/9100">Volume</a>']}))
    check("parent handles are read from dc.relation.ispartof", t6["parent_handles"] == "1845/9100", t6["parent_handles"])


def test_zip_logic():
    pdf = make_pdf("report in zip")
    members = {"data/Location.txt": b"Borehole\tZone\n1\t9\n", "data/Sample.txt": b"Borehole\tRecord\n1\t1\n", "report/OF 9001.pdf": pdf,
               "viewer/setup.exe": b"MZ", "maps/pic.jpg": b"J" * 100, "maps/layer.shp": b"S" * 100, "licence_e.txt": b"END-USER AGREEMENT FOR DIGITAL DATA", "notes.xyz": b"zzz"}
    z = make_zip(members, extra_infos=[("../evil.txt", b"evil"), ("/abs/evil2.txt", b"evil2"), ("C:/evil3.txt", b"evil3")])
    zp = TMP / "t_extract.zip"
    zp.write_bytes(z)
    out = TMP / "ex1"
    man = []
    pdfs, n, lic, note = G.extract_zip(zp, out, "of9001", "u-9001", lambda: "t", man)
    names = {m["name"] for m in man}
    check("extract_zip keeps tables, PDF and licence text, skips executables, images, GIS and unknown types",
          names == {"data/Location.txt", "data/Sample.txt", "report/OF 9001.pdf", "licence_e.txt", "/abs/evil2.txt"} and n == 5, names)
    check("extract_zip never writes outside its folder ('..' and drive-letter names refused, an absolute name lands inside the folder)",
          not (TMP / "evil.txt").exists() and not (out / ".." / "evil.txt").resolve().exists() and not Path("/abs/evil2.txt").exists() and (out / "abs" / "evil2.txt").exists()
          and not list(out.rglob("evil3.txt")) and not list(out.rglob("evil.txt")) and "unsafe" in note, note)
    check("extract_zip reports the PDF and the licence file", len(pdfs) == 1 and pdfs[0][2] == "report/OF 9001.pdf" and len(lic) == 1, (pdfs, lic))
    # partial extraction of an 'oversized' archive through Range
    reset_mock()
    Mock.routes["/api/core/bitstreams/b-big/content"] = (200, {}, z)
    args = types.SimpleNamespace(partial_block_mb=0.002, max_member_mb=1.0, max_partial_mb=1.0, max_pdf_mb=10.0, max_pdfs=6)
    P = PF.Polite(delay=0.0)
    man2 = []
    pdfs2, n2, skipped, fetched, note2 = G.partial_extract(P, BASE + "/api/core/bitstreams/b-big/content", "of9001", "u-9001", TMP / "ex2", lambda: "t", man2, args)
    names2 = {m["name"] for m in man2}
    check("partial_extract reads only the PDF / table / licence members of an oversized zip through Range",
          names2 == names and n2 == 5 and len(pdfs2) == 1 and (TMP / "ex2" / "data" / "Location.txt").read_bytes() == members["data/Location.txt"], (names2, n2))
    blocks = [e["range"] for e in Mock.log if e["range"] and e["path"].endswith("/b-big/content")]
    check("partial_extract reads the archive in order: no Range block is requested twice", len(blocks) == len(set(blocks)), blocks)
    args.max_member_mb = 0.00005
    man3 = []
    G.partial_extract(P, BASE + "/api/core/bitstreams/b-big/content", "of9001", "u-9001", TMP / "ex3", lambda: "t", man3, args)
    check("a member above the member cap is left out and mentioned", not any(m["name"].endswith(".pdf") for m in man3), [m["name"] for m in man3])


def ostr_mock(files):
    """DSpace-7 API of a mock OSTR. files: item uuid -> list of (bundle, name, bytes) ; parent records via pid/find."""
    bits = {}
    for u, lst in files.items():
        for i, (bundle, name, body) in enumerate(lst):
            bits[f"{u}-b{i}"] = (bundle, name, body)

    def bundles(h, q, u):
        out = {}
        for bid, (bundle, name, body) in bits.items():
            if bid.startswith(u + "-b"):
                out.setdefault(bundle, []).append({"uuid": bid, "name": name, "sizeBytes": len(body), "checkSum": {"value": "md5x"}, "metadata": {}})
        bl = [{"name": b, "_embedded": {"bitstreams": {"page": {"totalElements": len(v)}, "_embedded": {"bitstreams": v}}}} for b, v in out.items()]
        return j({"_embedded": {"bundles": bl}})

    def route(h, q):
        path = urllib.parse.urlparse(h.path).path
        m = re.match(r"^/api/core/items/([^/]+)/bundles$", path)
        if m:
            return bundles(h, q, m.group(1))
        m = re.match(r"^/api/core/bitstreams/([^/]+)/content$", path)
        if m and m.group(1) in bits:
            return 200, {}, bits[m.group(1)][2]
        if path == "/api/pid/find":
            hdl = q.get("id", [""])[0].replace("hdl:", "")
            return j(PARENTS[hdl]) if hdl in PARENTS else (404, {}, b"{}")
        return 404, {}, b"{}"
    Mock.prefixes.append(("/api/", route))


PARENTS = {}


def test_gsc_chain():
    reset_mock()
    pdf_cr, pdf_par, pdf_zip = make_pdf("current research"), make_pdf("bulletin volume"), make_pdf("open file report inside a zip")
    z1 = make_zip({"OF 9001/txt/Location.txt": b"Borehole\tZone\tEasting\tNorthing\nB1\t9\t1\t2\n", "OF 9001/txt/Sample.txt": b"Borehole\tRecord Seq\nB1\t1\n",
                   "OF 9001/txt/Ground Ice.txt": b"Borehole\tRecord Seq\nB1\t1\n", "OF 9001/OF 9001.pdf": pdf_zip, "OF 9001/licence_e.txt": b"END-USER AGREEMENT FOR DIGITAL DATA ... licence"})
    z2 = make_zip({"doc/main_report.pdf": pdf_zip, "data/temps.xlsx": b"PK-fake-xlsx", "maps/big.jpg": b"J" * 50000})
    files = {"u-0001": [("ORIGINAL", "of_9001.zip", z1)],
             "u-0002": [("ORIGINAL", "of_9002.zip", z2)],
             "u-0003": [("ORIGINAL", "cr_2012_03.pdf", pdf_cr), ("THUMBNAIL", "cr_2012_03.jpg", b"jpg")],
             "u-par": [("ORIGINAL", "bull_585.pdf", pdf_par)]}
    ostr_mock(files)
    PARENTS["1845/9100"] = {"uuid": "u-par", "handle": "1845/9100", "name": "Scientific results volume", "metadata": {
        "dc.title": [{"value": "Scientific results from the Mallik 2002 permafrost gas hydrate research well program"}], "dc.type": [{"value": "Report"}],
        "dc.type_en": [{"value": "Report"}], "nrcan.reportnumber": [{"value": "585"}], "dc.date.issued": [{"value": "2005-01-01"}], "dc.identifier.gid": [{"value": "9100"}]}}
    G.API = BASE + "/api"

    def it(uuid, handle, title, **kw):
        base = {"dc.title": title, "dc.type": "Report", "dc.type_en": "Report", "dc.date.issued": "2009-05-01", "dc.identifier.gid": uuid[-4:].upper(), "nrcan.area": "Mackenzie Valley"}
        base.update({k: (v if isinstance(v, list) else [v]) for k, v in kw.items()})
        return {"uuid": uuid, "handle": handle, "name": title, "lastModified": "", "metadata": {k: v if isinstance(v, list) else [v] for k, v in base.items()}}

    items = [
        it("u-0001", "1845/1", "Geotechnical database and descriptions of permafrost monitoring sites in the Mackenzie Corridor", **{"nrcan.reportnumber": "9001", "nrcan.filetype": ["pdf", "txt", "zip"]}),
        it("u-0002", "1845/2", "Permafrost ground temperature data synthesis, Inuvik region", **{"nrcan.reportnumber": "9002", "nrcan.filetype": ["pdf", "xlsx"], "dc.date.issued": "2012-01-01"}),
        it("u-0003", "1845/3", "Thaw slump inventory, Peel Plateau", **{"nrcan.reportnumber": "2012-3", "nrcan.monographic.title": "Current Research 2012", "dc.date.issued": "2012-06-01"}),
        it("u-0004", "1845/4", "Ground ice in the Mallik volume (chapter)", **{"nrcan.reportnumber": "585", "dc.relation.ispartof": ['<a href="https://ostrnrcan-dostrncan.canada.ca/handle/1845/9100">Volume</a>'],
                                                                                   "dc.description.abstract": "Permafrost and ground ice in cores of the Mallik well, Mackenzie Delta; borehole samples."}),
        it("u-0005", "1845/5", "Permafrost map of nowhere", **{"nrcan.reportnumber": "9005"}),                                        # selected, no files, no parent
        it("u-0006", "1845/6", "Permafrost carbon", **{"dc.type": "Article", "dc.type_en": "Article"}),                               # article: not selected
        it("u-0007", "1845/7", "Surficial geology of the Peel map", **{"dc.type": "Map", "dc.type_en": "Map"}),                      # map: not selected
    ]
    G.APID.mkdir(parents=True, exist_ok=True)
    (G.APID / "items.jsonl").write_text("".join(json.dumps(x) + "\n" for x in items), encoding="utf-8")
    (G.APID / "hits.jsonl").write_text("".join(json.dumps({"uuid": x["uuid"], "q": "strong"}) + "\n" for x in items), encoding="utf-8")
    ns = lambda **kw: argparse.Namespace(**{"ids": "", "limit": 0, "delay": 0.0, "max_pdf_mb": 5.0, "max_zip_mb": 0.0001 if kw.get("small_cap") else 50.0, "max_data_mb": 5.0,
                                           "max_pdfs": 6, "dry_run": False, "max_member_mb": 5.0, "max_partial_mb": 5.0, "partial_block_mb": 0.002, **{k: v for k, v in kw.items() if k != "small_cap"}})
    G.cmd_select(ns())
    inv = {r["uuid"]: r for r in rows(G.OUT / "gsc_inventory.csv")}
    check("select: 5 records selected, the article and the map found but not", sum(r["selected"] == "yes" for r in inv.values()) == 5 and inv["u-0006"]["selected"] == "no" and inv["u-0007"]["selected"] == "no",
          {u: r["selected"] for u, r in inv.items()})
    G.cmd_files(ns())
    fl = rows(G.OUT / "gsc_files.csv")
    check("files: bundles and bitstreams listed, the thumbnail kept apart, the zip members listed through Range",
          {f["name"] for f in fl if f["bundle"] == "ORIGINAL"} == {"of_9001.zip", "of_9002.zip", "cr_2012_03.pdf"} and any(f["bundle"] == "THUMBNAIL" for f in fl)
          and len(rows(G.OUT / "gsc_zip_members.csv")) == 8, (len(rows(G.OUT / "gsc_zip_members.csv")), [(f["bundle"], f["name"]) for f in fl]))
    G.cmd_select(ns())
    inv = {r["uuid"]: r for r in rows(G.OUT / "gsc_inventory.csv")}
    check("select again: series settled from the file names (of_9001 -> of9001, cr_2012_03 -> cr2012-3), ids remapped in the lists",
          inv["u-0001"]["id"] == "of9001" and inv["u-0001"]["series"] == "Open File" and inv["u-0003"]["id"] == "cr2012-3" and
          all(f["id"] == inv[f["uuid"]]["id"] for f in rows(G.OUT / "gsc_files.csv")), {u: r["id"] for u, r in inv.items()})
    G.cmd_parents(ns())
    G.cmd_select(ns())
    inv = {r["uuid"]: r for r in rows(G.OUT / "gsc_inventory.csv")}
    check("parents: the volume record of the file-less chapter is fetched and selected", "u-par" in inv and inv["u-par"]["selected"] == "yes" and "P" in inv["u-par"]["rules"], inv.get("u-par"))
    G.cmd_files(ns())
    G.cmd_select(ns())
    inv = {r["uuid"]: r for r in rows(G.OUT / "gsc_inventory.csv")}
    check("the volume's file name bull_585.pdf makes it a Bulletin (id b585)", inv["u-par"]["id"] == "b585" and inv["u-par"]["series"] == "Bulletin", inv["u-par"]["id"])
    G.cmd_download(ns(small_cap=True))                     # every zip counts as oversized: the partial path for both archives
    man = rows(G.OUT / "gsc_manifest.csv")
    pdfd = G.DATA / "pdf" / "gsc"
    check("download: PDFs from the oversized zips, the stand-alone PDF and the volume PDF are on disk",
          {p.name for p in pdfd.glob("*.pdf")} >= {"of9001.pdf", "of9002.pdf", "cr2012-3.pdf", "b585.pdf"}, sorted(p.name for p in pdfd.glob("*")))
    check("download: data appendices extracted under raw/gsc/<id>/<zip stem>/ (tables, spreadsheet, licence text)",
          (G.RAW / "of9001" / "of_9001" / "OF 9001" / "txt" / "Location.txt").exists() and (G.RAW / "of9002" / "of_9002" / "data" / "temps.xlsx").exists() and
          (G.RAW / "of9001" / "of_9001" / "OF 9001" / "licence_e.txt").exists())
    check("download: the oversized zip rows are 'partial' and the image inside was not read", any(m["status"] == "partial" for m in man) and not list(G.RAW.rglob("big.jpg")),
          [(m["name"], m["status"]) for m in man if m["kind"] == "bitstream"])
    check("download: a chapter without file is noted, nothing was fetched for it", any(m["status"] == "no_digital_file_in_ostr" for m in man))
    before = len(rows(G.OUT / "gsc_manifest.csv"))
    G.cmd_download(ns(small_cap=True))
    check("download is resumable: a second run adds no bitstream row", len([m for m in rows(G.OUT / "gsc_manifest.csv") if m["kind"] == "bitstream"]) == len([m for m in man if m["kind"] == "bitstream"]),
          (before, len(rows(G.OUT / "gsc_manifest.csv"))))
    # adopt: report-like PDFs inside the unpacked archives become further documents of the corpus (hard links), figures and licence texts do not
    extra = G.RAW / "of9002" / "of_9002" / "doc"
    (extra / "chapter_two.pdf").write_bytes(make_pdf("chapter two", pages=2))
    (extra / "Figure 7.pdf").write_bytes(make_pdf("a figure"))
    (extra / "licence.pdf").write_bytes(make_pdf("licence text"))
    G.cmd_adopt(ns(min_kb=0.5, max_per_record=10))
    names_now = sorted(p.name for p in pdfd.glob("of9002*.pdf"))
    parts = rows(G.OUT / "gsc_pdf_parts.csv")
    check("adopt: chapter_two.pdf becomes of9002_d2.pdf, the copy already taken by download is not doubled, the figure and the licence text are left out",
          names_now == ["of9002.pdf", "of9002_d2.pdf"] and len(parts) == 1 and parts[0]["source_member"].endswith("chapter_two.pdf") and parts[0]["doc_id"] == "gsc:of9002_d2", (names_now, parts))
    G.cmd_adopt(ns(min_kb=0.5, max_per_record=10))
    check("adopt is idempotent", len(rows(G.OUT / "gsc_pdf_parts.csv")) == 1 and sorted(p.name for p in pdfd.glob("of9002*.pdf")) == names_now)
    G.cmd_lists(ns())
    docs = rows(G.PSDB / "hpc" / "extract_doc_lists" / "gsc.csv")
    check("doc list in the format of ru.csv (same columns, doc_id gsc:<id>)",
          list(docs[0].keys()) == ["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty"] and
          {d["doc_id"] for d in docs} >= {"gsc:of9001", "gsc:of9002", "gsc:cr2012-3", "gsc:b585"}, [d["doc_id"] for d in docs])
    check("doc list: an adopted part gets its own row (gsc:of9002_d2) titled after the archive member and the volume",
          any(d["doc_id"] == "gsc:of9002_d2" and d["title"].startswith("chapter two [part of: ") for d in docs), [d["title"] for d in docs if "_d" in d["doc_id"]])
    check("doc list: series label in 'journal'", any(d["journal"] == "Geological Survey of Canada, Open File 9001" for d in docs), [d["journal"] for d in docs])
    hp = rows(G.OUT / "helpers_gsc.csv")
    check("helpers list: only the record without any file, with the manual-list columns and a save_as name",
          [h["doc_id"] for h in hp] == ["gsc:" + inv["u-0005"]["id"]] and hp[0]["save_as"] == f"gsc_{inv['u-0005']['id']}.pdf" and "priority" in hp[0] and "why_not_retrieved" in hp[0], hp)
    summ = json.loads((G.OUT / "summary_gsc.json").read_text())
    check("summary_gsc.json has found / selected / with_digital_appendices / downloaded / text / ocr / blocked",
          all(k in summ for k in ("found", "selected", "with_digital_appendices", "downloaded", "text", "ocr", "blocked_to_helpers_list")) and summ["selected"]["items"] == 6,
          list(summ))
    check("summary: the table-set layout of OF 9001 is recognised, the spreadsheet record counts as data, the volume covers its chapter",
          "of9001" in summ["with_digital_appendices"]["ASCII_table_set_layout_like_OF4924_6041_6677 (Location + Sample + Ground Ice/Soil .txt)"] and
          "of9002" in summ["with_digital_appendices"]["ids_with_data_files"], summ["with_digital_appendices"])
    check("the report CSV lists every selected record with its appendix type", len(rows(G.OUT / "gsc_selected_report.csv")) == 6)
    check("legacy end-user agreement found in an archive is reported", any("END-USER AGREEMENT" in x["head"].upper() for x in summ["legacy_end_user_agreements_found_in_archives"]))
    # table-set checker on the extracted archive
    ref = T.read_tables(G.RAW / "of9001" / "of_9001" / "OF 9001" / "txt")
    check("check_gsc_tablesets reads the table files by role and sees the essential columns", set(ref) == {"location", "sample", "ground_ice"} and T.has_essentials(ref), ref.keys())
    check("check_gsc_tablesets: a folder without a Sample table does not have the essentials", not T.has_essentials({"location": ref["location"]}))


# ================================================================================================================ fetch_crrel
def test_crrel():
    tests = {"CRREL report ; 95-08.": ("CRREL Report", "cr", "95-08"), "ERDC/CRREL ; TR-19-3": ("Technical Report", "tr", "19-3"),
             "ERDC/CRREL SR ; 12-3.": ("Special Report", "sr", "12-3"), "Special report (Cold Regions Research and Engineering Laboratory (U.S.)) ; 204.": ("Special Report", "sr", "204"),
             "SIPRE report ; 9 pt.2.": ("SIPRE Report", "sipre", "9 pt.2"), "": ("", "", ""), "CRREL monograph ; II-A1.": ("CRREL Monograph", "mono", "II-A1"),
             "Technical Report (Engineer Research and Development Center (U.S.)) ; ERDC/CRREL TR-19-3": ("Technical Report", "tr", "19-3")}
    bad = {k: (C.parse_series(k), v) for k, v in tests.items() if C.parse_series(k) != v}
    check("series parser (ERDC dc.relation.ispartofseries forms)", not bad, bad)
    r, sc = C.classify_topic("Permafrost formation time", "The age of permafrost is closely linked to the time required for soil systems to freeze", "Permafrost")
    check("permafrost in the title selects a CRREL report (R1)", r and r[0].startswith("R1"), r)
    r, sc = C.classify_topic("Tests on snow beams", "snow arch tests", "Snow")
    check("a snow report is not selected", not r, r)
    r, sc = C.classify_topic("Coring of frozen ground, Barrow, Alaska, spring 1964", "ice cores", "")
    check("coring of frozen ground at Barrow is selected", bool(r), r)
    r, sc = C.classify_topic("Bibliography on cold regions science and technology", "permafrost frozen ground", "")
    check("topic rules alone would select a bibliography; rec_erdc / rec_ia exclude it by title", bool(r) and bool(C.NOT_SAMPLE_TITLE.search("Bibliography on cold regions science and technology")))

    pdf1, pdf2, pdf3 = make_pdf("permafrost formation"), make_pdf("coring"), make_pdf("tunnel")
    reset_mock()

    def md(**kw):
        return {k: [{"value": x} for x in (v if isinstance(v, list) else [v])] for k, v in kw.items()}

    def obj(uuid, handle, title, series, year, abstract="", subject="", **kw):
        return {"_embedded": {"indexableObject": {"uuid": uuid, "handle": handle, "name": title, "metadata": md(**{
            "dc.title": title, "dc.relation.ispartofseries": series, "dc.date.issued": year, "dc.description": ["CRREL Report", "Abstract: " + abstract],
            "dc.subject": subject or "x", "dc.type": "Report", "dc.rights": "Approved for public release; distribution is unlimited.", **kw})}}}
    db = {"cr": [obj("e1", "11681/9182", "Permafrost formation time", "CRREL report ; 95-08.", "1995-04", "The age of permafrost is closely linked to freezing", "Permafrost"),
                 obj("e2", "11681/2000", "Coring of frozen ground, Barrow, Alaska, spring 1964", "Special report ; 81", "1965", "Coring of frozen ground at Barrow", "Frozen ground"),
                 obj("e3", "11681/2001", "Tests on snow beams", "Special report ; 12", "1953", "snow beams", "Snow"),
                 obj("e4", "11681/2002", "Construction in muskeg", "Technical report ; 134", "1965", "permafrost and frozen ground in muskeg: construction practice", "Muskeg")],
          "ac": [obj("a1", "11681/3000", "Frost investigation: permafrost temperature at airfields", "Technical report ; 6", "1950", "permafrost temperatures", "Permafrost")],
          "si": [obj("s1", "11681/4000", "Permafrost tunnel, Camp TUTO, Greenland", "SIPRE report ; 73", "1960", "tunnel in permafrost at Thule", "Permafrost")]}
    comms = [{"uuid": "cr", "handle": "11681/1447", "name": "Cold Regions Research Engineering Laboratory (CRREL) - (2/1/1961 - present)"},
             {"uuid": "ac", "handle": "11681/46656", "name": "Arctic Construction and Frost Effects Laboratory (ACFEL) - (1953 - 1961)"},
             {"uuid": "si", "handle": "11681/46659", "name": "Snow, Ice and Permafrost Research Establishment (SIPRE) - (1947 - 1961)"},
             {"uuid": "ch", "handle": "11681/1348", "name": "Coastal and Hydraulics Laboratory (CHL)"}]
    bit = {"e1": [("ORIGINAL", "CRREL-95-8.pdf", macbinary(pdf1, "CR95_08.pdf")), ("TEXT", "CRREL-95-8.pdf.txt", b"text")], "e2": [("ORIGINAL", "SR-81.pdf", pdf2)],
           "e3": [("ORIGINAL", "SR-12.pdf", make_pdf("snow"))], "e4": [("TEXT", "x.pdf.txt", b"t")], "a1": [("ORIGINAL", "ACFEL-TR-6.pdf", make_pdf("frost"))],
           "s1": [("ORIGINAL", "SIPRE-73.pdf", pdf3)]}

    def erdc(h, q):
        path = urllib.parse.urlparse(h.path).path
        if path == "/server/api/core/communities":
            return j({"page": {"totalElements": len(comms), "totalPages": 1}, "_embedded": {"communities": comms}})
        if path == "/server/api/discover/search/objects":
            sc = q.get("scope", [""])[0]
            objs = db.get(sc, [])
            return j({"_embedded": {"searchResult": {"page": {"totalElements": len(objs), "totalPages": 1}, "_embedded": {"objects": objs}}}})
        if path == "/server/oai/request":
            return 200, {}, f'<OAI-PMH><ListIdentifiers><resumptionToken completeListSize="{len(db.get(q.get("set", [""])[0][4:].replace("11681_1447", "cr"), []))}" cursor="0">t</resumptionToken></ListIdentifiers></OAI-PMH>'.encode()
        m = re.match(r"^/server/api/core/items/([^/]+)/bundles$", path)
        if m:
            by = {}
            for i, (b, n, body) in enumerate(bit.get(m.group(1), [])):
                by.setdefault(b, []).append({"uuid": f"{m.group(1)}-{i}", "name": n, "sizeBytes": len(body), "checkSum": {"value": "x"}})
            return j({"_embedded": {"bundles": [{"name": b, "_embedded": {"bitstreams": {"_embedded": {"bitstreams": v}}}} for b, v in by.items()]}})
        m = re.match(r"^/server/api/core/bitstreams/([^/]+)-(\d+)/content$", path)
        if m:
            return 200, {}, bit[m.group(1)][int(m.group(2))][2]
        return 404, {}, b"{}"
    Mock.prefixes.append(("/server/", erdc))
    Mock.routes["/robots.txt"] = (200, {}, b"User-agent: *\nCrawl-delay: 0\nDisallow: /search\nDisallow: /jspui\n")
    ia_docs = [{"identifier": "DTIC_AD0111", "title": "DTIC AD0111: Permafrost tunnel, Camp TUTO, Greenland", "year": 1960, "subject": ["SNOW ICE AND PERMAFROST RESEARCH ESTABLISHMENT", "*PERMAFROST"],
                "description": "Tunnel in permafrost", "mediatype": "texts"},
               {"identifier": "DTIC_AD0222", "title": "DTIC AD0222: Thermal conductivity of frozen soil", "year": 1971, "subject": ["COLD REGIONS RESEARCH AND ENGINEERING LAB HANOVER NH", "*FROZEN GROUND"],
                "description": "Frozen ground measurements, Alaska", "mediatype": "texts"},
               {"identifier": "DTIC_AD0333", "title": "DTIC AD0333: Bibliography on snow and ice", "year": 1971, "subject": ["COLD REGIONS RESEARCH AND ENGINEERING LAB HANOVER NH"], "mediatype": "texts"}]

    def ia_search(h, q):
        qq = q.get("q", [""])[0]
        docs = ia_docs if "COLD REGIONS RESEARCH AND ENGINEERING LAB" in qq else []
        return j({"response": {"numFound": len(docs), "docs": docs}})
    Mock.routes["/advancedsearch.php"] = ia_search
    Mock.prefixes.append(("/metadata/", lambda h, q: j({"metadata": {}, "files": [{"name": h.path.split("/")[-1] + ".pdf", "format": "Text PDF", "size": "900", "source": "derivative", "md5": "m"}]})))
    Mock.prefixes.append(("/download/", lambda h, q: (200, {}, make_pdf("dtic " + h.path.split("/")[2]))))
    C.ERDC, C.ERDC_API, C.IA = BASE + "/server", BASE + "/server/api", BASE
    args = argparse.Namespace(delay=0.0, ia_delay=0.0, only="", source="", ids="", limit=0, max_pdf_mb=5.0, dry_run=False, max_pages=0)
    C.cmd_enumerate(args)
    elog = json.loads((C.OUT / "crrel_enumerate_log.json").read_text())
    check("enumerate: the three communities were found and all their items read, the OAI count agrees",
          sorted(elog["erdc_communities"]) == ["acfel:11681/46656", "crrel:11681/1447", "sipre:11681/46659"] and elog["erdc_items"] == 6 and
          elog["erdc_communities"]["crrel:11681/1447"]["read"] == 4 and elog["erdc_communities"]["crrel:11681/1447"]["oai_completeListSize"] == 4, elog.get("erdc_communities"))
    check("enumerate: archive.org records collected over the queries (3, one query matched)", elog["ia_items"] == 3 and elog["ia_queries"]["dtic_crrel"]["numFound"] == 3, elog.get("ia_queries"))
    C.cmd_select(args)
    inv = {r["id"]: r for r in rows(C.OUT / "crrel_inventory.csv")}
    check("select: ids from the series (cr95-08, sr81, acfel-tr6, sipre73) and DTIC numbers", {"cr95-08", "sr81", "acfel-tr6", "sipre73", "dtic-ad0222"} <= set(inv), sorted(inv))
    check("select: the IA copy of the SIPRE tunnel report is a duplicate of the ERDC record and not selected", inv["dtic-ad0111"]["dup_of"] == "sipre73" and inv["dtic-ad0111"]["selected"] == "no")
    check("select: snow beams and the bibliography are not selected, the IA-only frozen-ground record is",
          inv["sr12"]["selected"] == "no" and inv["dtic-ad0333"]["selected"] == "no" and inv["dtic-ad0222"]["selected"] == "yes", {k: v["selected"] for k, v in inv.items()})
    C.cmd_files(args)
    fl = rows(C.OUT / "crrel_files.csv")
    check("files: PDFs listed for ERDC and archive.org records; the record with only a text copy (e4) is listed without a PDF",
          {f["name"] for f in fl if f["kind"] == "pdf"} >= {"CRREL-95-8.pdf", "SR-81.pdf", "DTIC_AD0222.pdf"} and
          [f["kind"] for f in fl if f["uuid"] == "e4"] == ["text"], [(f["id"], f["name"], f["kind"]) for f in fl])
    C.cmd_download(args)
    man = rows(C.OUT / "crrel_manifest.csv")
    pdfd = C.DATA / "pdf" / "crrel"
    check("download: the MacBinary PDF of ERDC is stored as a plain PDF and its row says so",
          (pdfd / "cr95-08.pdf").read_bytes()[:5] == b"%PDF-" and any(m["id"] == "cr95-08" and m["status"] == "ok_unwrapped" for m in man), [(m["id"], m["status"]) for m in man])
    check("download: PDFs of every selected record that has one are on disk (ERDC and archive.org)", {p.name for p in pdfd.glob("*.pdf")} >= {"cr95-08.pdf", "sr81.pdf", "acfel-tr6.pdf", "sipre73.pdf", "dtic-ad0222.pdf"},
          sorted(p.name for p in pdfd.glob("*")))
    check("download: licence note names the public-domain rule", all("17 U.S.C. 105" in m["licence"] for m in man if m["status"].startswith("ok")))
    n1 = len(man)
    C.cmd_download(args)
    check("download is resumable: a second run adds no row for finished records", len([m for m in rows(C.OUT / "crrel_manifest.csv") if m["status"].startswith("ok")]) == len([m for m in man if m["status"].startswith("ok")]))
    C.cmd_lists(args)
    docs = rows(C.PSDB / "hpc" / "extract_doc_lists" / "crrel.csv")
    check("doc list (format of ru.csv): doc_id crrel:<id>", {d["doc_id"] for d in docs} >= {"crrel:cr95-08", "crrel:dtic-ad0222"} and list(docs[0].keys())[:3] == ["doc_id", "corpus", "inventory_id"], [d["doc_id"] for d in docs])
    hp = rows(C.OUT / "helpers_crrel.csv")
    check("helpers list: the record without a PDF, save_as crrel_<id>.pdf", [h["doc_id"] for h in hp] == ["crrel:tr134"] and hp[0]["save_as"] == "crrel_tr134.pdf", hp)
    summ = json.loads((C.OUT / "summary_crrel.json").read_text())
    check("summary_crrel.json has found / selected / with_digital_appendices / downloaded / text / ocr / blocked and the route decisions",
          all(k in summ for k in ("found", "selected", "with_digital_appendices", "downloaded", "text", "ocr", "blocked_to_helpers_list", "routes")) and summ["downloaded"]["macbinary_headers_removed"] == 1, list(summ))


# ===================================================================================================================== others
def test_others():
    sql = "CREATE TABLE [Borehole]\n (\n\t[BH_ID]\t\t\tText (20) NOT NULL,\n\t[Depth_m]\t\t\tSingle,\n\t[Date]\t\t\tDateTime\n);\n\nCREATE TABLE [Sample]\n (\n\t[BH_ID]\tText (20),\n\t[Moisture]\tDouble\n);\n"
    ct = X.column_types(sql)
    check("export_mdb.column_types reads mdb-schema output", ct.get("Borehole", {}).get("Depth_m") == "Single" and ct.get("Sample", {}).get("Moisture") == "Double", ct)
    d = TMP / "ocrtest"
    (d / "pdf" / "tst").mkdir(parents=True)
    import pymupdf
    doc = pymupdf.open()
    doc.new_page()
    doc.save(d / "pdf" / "tst" / "blank.pdf")
    (d / "hpc" / "out").mkdir(parents=True)
    (d / "hpc" / "out" / "needs_ocr_tst.csv").write_text("doc_id,reason,detail\nblank,no_text_layer,1\n")
    env = dict(os.environ, PSDB=str(d), DATA=str(d))
    r = subprocess.run([sys.executable, "-B", str(Path(HPC) / "ocr_corpus.py"), "--corpus", "tst", "--mode", "scans", "--dry-run"], env=env, capture_output=True, text=True, timeout=120)
    check("ocr_corpus.py --dry-run lists the scan without needing Tesseract", r.returncode == 0 and "1 documents" in r.stdout, (r.stdout[-300:], r.stderr[-300:]))
    r = subprocess.run([sys.executable, "-B", str(Path(HPC) / "polite_fetch.py")], capture_output=True, text=True, timeout=60)
    check("polite_fetch.py runs its own selftest", "OK" in r.stdout, r.stdout + r.stderr)


def main():
    try:
        for t in (test_polite, test_gsc_logic, test_zip_logic, test_gsc_chain, test_crrel, test_others):
            try:
                t()
            except Exception as e:                                        # a crashing test is a failed test, the others still run
                import traceback
                check(f"{t.__name__} ran to the end", False, traceback.format_exc()[-700:])
    finally:
        SERVER.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)
    bad = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed" + (f"; FAILED: {bad}" if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
