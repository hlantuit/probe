"""Fetch the soil-profile LABORATORY databases for hpc/soils_adapter.py (no logins, standard library only).

Everything lands under $DATA/raw/soils/<source>/ as plain files. A manifest with url, size, sha256 and md5 of every stored
file is written to
  $DATA/raw/soils/manifest.csv       (re-fetchable record, scratch)
  $PSDB/hpc/out/manifest_soils.csv   (copy on work)
  $PSDB/hpc/out/fetch_soils_summary.json
  $PSDB/hpc/out/ldm_schema_probe.json  (tables, columns and row counts of the NCSS database as downloaded: the adapter's
                                        column resolver is checked against it)
so that everything on scratch can be re-fetched after the 90-day purge.

Sources (all opened and verified 2026-10-13; see the terms in the manifest 'licence' column)
  kssl          USDA-NRCS National Cooperative Soil Survey Soil Characterization Database (NCSS-SCD, Kellogg Soil Survey
                Laboratory "Lab Data Mart"). Page https://ncsslabdatamart.sc.egov.usda.gov/database_download.aspx, button
                "Download SQLite File" (an ASP.NET postback, the form fields are read from the page) -> a zip stream holding
                NCSSLabDataMartSQLite.sqlite3 (about 5.4 GB unpacked, tabular only: lab_pedon, lab_layer, lab_chemical_properties,
                lab_physical_properties, ... with the coordinates of the sites). The files are rebuilt monthly by NRCS and no
                versioned archive is offered, so the manifest records the retrieval date and sha256. Terms: US Government
                public information (data.gov licence field https://www.usa.gov/publicdomain/label/1.0/); NRCS asks users to
                cite "National Cooperative Soil Survey, National Cooperative Soil Survey Soil Characterization Database,
                http://ncsslabdatamart.sc.egov.usda.gov/, Accessed <date>". Also stored: the LDM metadata API tables (table and
                column descriptions), the data-usage page, the NCSS-SCD Data Content Standard (pdf, Dec 2025).
  npdb          Agriculture and Agri-Food Canada National Pedon Database v3 (CanSIS NPDB, release Oct 2021): npdb_v3_csv.zip
                (8 tables: Info, Sites, Profiles, Horizons, Morphology, Chemical, Physical, Projects), 2 MB. Open Government
                Licence - Canada (open.canada.ca record 6457fad6-b6f5-47a3-9bd1-ad14aea4b9e0). Also stored: the ISO 19131 data
                product specification (pdf) and the open.canada.ca record (json).
  iiasa_russia  IIASA / Russian Academy of Sciences "Land Resources of Russia" (the Russia CD), soil reference profiles, as
                re-hosted by NSIDC (GGD601, doi 10.7265/vk5t-nh20): ggd601_profiles.dbf (measured values of 234 reference
                profiles, 67.5 MB, mostly empty padding rows), ggd601_soilchar.dbf (gap-filled table, NOT loaded),
                ggd601_soil_russia.dbf (soil map attributes: links the profile's RUS code to WRB / FAO / US names). Anonymous FTP
                ftp://sidads.colorado.edu/pub/DATASETS/fgdc/ggd601_russia_soil_maps/ (the https mirror needs an Earthdata
                login and is NOT used). IIASA's own site (previous.iiasa.ac.at) did not answer on 2026-10-13. Terms: data and
                documentation (c) 2002 IIASA and the Russian Academy of Sciences; NSIDC requires the citation Stolbovoi & Savin
                2002; no open licence is stated.

Run (Albedo):  sbatch -J psdb_soils_fetch hpc/jobs/fetch.sbatch hpc/fetch_soils.py
Options: --only a,b  --force  --check  --list  --out DIR  --max-file-mb N  --keep-zip  --no-docs  --timeout S
Exit code: 0 when at least one requested source is present afterwards, 1 when none is. A single failing source is written to
fetch_soils_summary.json (status 'failed') and does not stop the others.
"""
import argparse
import csv
import ftplib
import hashlib
import http.client
import http.cookiejar
import json
import os
import re
import shutil
import socket
import sqlite3
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

UA = "psdb-fetch-soils/1.0 (permafrost sample database; open data only)"
NO_UA_HOSTS = {"www.nrcs.usda.gov"}      # Akamai answers only the default urllib/curl user agent there (verified 2026-10-13)
PSDB = Path(os.environ.get("PSDB", "."))
DATA = Path(os.environ.get("DATA", "."))
TODAY = time.strftime("%Y-%m-%d")

KSSL_PAGE = "https://ncsslabdatamart.sc.egov.usda.gov/database_download.aspx"
KSSL_BASE = "https://ncsslabdatamart.sc.egov.usda.gov/"
KSSL_TARGET = "btnDownloadSQLiteFile"                  # "Download SQLite File", tabular only (the spatial buttons are other files)
KSSL_ZIP, KSSL_SQLITE = "NCSSLabDataMartSQLite.zip", "NCSSLabDataMartSQLite.sqlite3"
KSSL_META = ("lab_table_descriptions", "lab_column_descriptions", "lab_constraints", "lab_relationships")
KSSL_PAGES = (("datause.aspx", "ldm_datause.html"), ("database_download.aspx", "ldm_database_download.html"),
              ("faq.aspx", "ldm_faq.html"), ("knownIssues.aspx", "ldm_known_issues.html"))
KSSL_DOCS = (("https://www.nrcs.usda.gov/sites/default/files/2025-12/NCSS-SCD%20Data%20Content%20Standard.pdf",
              "NCSS-SCD_Data_Content_Standard_2025-12.pdf"),)
KSSL_LICENCE = ("US Government public information (data.gov licence field https://www.usa.gov/publicdomain/label/1.0/); the "
                "Lab Data Mart data-usage page asks for the citation 'National Cooperative Soil Survey, National Cooperative Soil "
                "Survey Soil Characterization Database, http://ncsslabdatamart.sc.egov.usda.gov/, Accessed <date>'; no warranty "
                "that the data are free of errors")
NPDB_BASE = "https://agriculture.canada.ca/atlas/data_donnees/nationalPedonDatabase/"
NPDB_ZIP = NPDB_BASE + "data_donnees/csv/npdb_v3_csv.zip"
NPDB_SPEC = NPDB_BASE + "supportdocument_documentdesupport/en/ISO_19131_National_Pedon_Data_Base_Product_Specifications.pdf"
NPDB_CKAN = "https://open.canada.ca/data/api/action/package_show?id=6457fad6-b6f5-47a3-9bd1-ad14aea4b9e0"
NPDB_MEMBERS = ("Info.csv", "Sites.csv", "Profiles.csv", "Horizons.csv", "Morphology.csv", "Chemical.csv", "Physical.csv", "Projects.csv")
NPDB_LICENCE = ("Open Government Licence - Canada (open.canada.ca record 6457fad6-b6f5-47a3-9bd1-ad14aea4b9e0, licence id "
                "ca-ogl-lgo); the NPDB release is 'a limited, vetted dataset' and 'only a subset of the core NPDB holdings'")
IIASA_FTP = ("sidads.colorado.edu", "/pub/DATASETS/fgdc/ggd601_russia_soil_maps/")
IIASA_FILES = ("ggd601_profiles.dbf", "ggd601_soilchar.dbf", "ggd601_soil_russia.dbf", "README.txt")
IIASA_DOCS = (("https://nsidc.org/data/ggd601/versions/1", "nsidc_ggd601_landing.html"),
              ("https://nsidc.org/sites/default/files/ggd601-v001-userguide.pdf", "ggd601-v001-userguide.pdf"),
              ("https://nsidc.org/sites/default/files/documents/technical-reference/russiansoils_.pdf", "russiansoils_description.pdf"))
IIASA_LICENCE = ("Data and documentation (c) 2002 International Institute for Applied Systems Analysis and the Russian Academy "
                 "of Sciences (NSIDC user guide); NSIDC: 'As a condition of using these data, you must cite' Stolbovoi, V. & "
                 "Savin, I. (2002), doi:10.7265/vk5t-nh20. No open licence is stated: internal use until the PI has checked it")


class TooBig(Exception):
    pass


class BadResponse(Exception):
    pass


# --------------------------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------------------------
def now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha_md5_file(path):
    h1, h2 = hashlib.sha256(), hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h1.update(chunk)
            h2.update(chunk)
    return h1.hexdigest(), h2.hexdigest()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Manifest:
    COLS = ["source_id", "file", "url", "bytes", "sha256", "md5", "retrieved_utc", "licence", "status", "note"]

    def __init__(self, path):
        self.path = Path(path)
        self.rows = {}
        if self.path.exists():
            for r in csv.DictReader(open(self.path, encoding="utf-8", newline="")):
                self.rows[(r["source_id"], r["file"])] = r

    def get(self, sid, name):
        return self.rows.get((sid, name))

    def put(self, sid, name, **kw):
        row = {c: "" for c in self.COLS}
        row.update({"source_id": sid, "file": name, "retrieved_utc": now_utc(), "status": "ok"})
        row.update({k: ("" if v is None else v) for k, v in kw.items()})
        self.rows[(sid, name)] = row
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=self.COLS)
            w.writeheader()
            for k in sorted(self.rows):
                w.writerow(self.rows[k])


# --------------------------------------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------------------------------------
def open_url(url, *, data=None, headers=None, timeout=120, opener=None, tries=3, method=None):
    """urlopen with retries on network errors. A host that hangs on our descriptive user agent is retried with the default one."""
    host = urllib.parse.urlsplit(url).netloc
    last = None
    for attempt in range(1, tries + 1):
        hdr = dict(headers or {})
        if host not in NO_UA_HOSTS and not (attempt == tries and tries > 1 and isinstance(last, (socket.timeout, TimeoutError))):
            hdr.setdefault("User-Agent", UA)
        req = urllib.request.Request(url, data=data, headers=hdr, method=method)
        try:
            return (opener.open(req, timeout=timeout) if opener else urllib.request.urlopen(req, timeout=timeout))
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code not in (408, 429):
                raise
            last = e
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            last = e
        log(f"  attempt {attempt}/{tries} failed for {url[:90]}: {type(last).__name__}: {str(last)[:100]}")
        time.sleep(4 * attempt)
    raise last


def stream_to(resp, part, max_bytes, expected=None):
    h1, h2, n = hashlib.sha256(), hashlib.md5(), 0
    t0, last_log = time.time(), time.time()
    with open(part, "wb") as f:
        while True:
            b = resp.read(1 << 20)
            if not b:
                break
            n += len(b)
            if max_bytes and n > max_bytes:
                raise TooBig(f"more than {max_bytes} bytes")
            f.write(b)
            h1.update(b)
            h2.update(b)
            if time.time() - last_log > 60:
                log(f"  {n / 1e6:,.0f} MB so far ({n / 1e6 / max(time.time() - t0, 1):.1f} MB/s)")
                last_log = time.time()
    if expected is not None and n != expected:
        raise BadResponse(f"received {n} bytes, Content-Length said {expected}")
    return n, h1.hexdigest(), h2.hexdigest()


def download(url, dest, *, max_bytes, timeout, data=None, headers=None, opener=None, expect_type=None, tries=3):
    """Stream url to dest (via dest.part), return {bytes, sha256, md5, content_type, last_modified}."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(1, tries + 1):
        try:
            resp = open_url(url, data=data, headers=headers, timeout=timeout, opener=opener, tries=1)
            ctype = resp.headers.get("Content-Type", "")
            if expect_type and expect_type not in ctype.lower():
                raise BadResponse(f"Content-Type {ctype!r}, expected {expect_type!r}")
            cl = resp.headers.get("Content-Length")
            cl = int(cl) if cl and cl.isdigit() else None
            if cl and max_bytes and cl > max_bytes:
                raise TooBig(f"Content-Length {cl} exceeds {max_bytes}")
            n, sha, md5 = stream_to(resp, part, max_bytes, cl)
            os.replace(part, dest)
            return {"bytes": n, "sha256": sha, "md5": md5, "content_type": ctype, "last_modified": resp.headers.get("Last-Modified")}
        except TooBig:
            part.unlink(missing_ok=True)
            raise
        except urllib.error.HTTPError as e:
            part.unlink(missing_ok=True)
            if 400 <= e.code < 500 and e.code not in (408, 429):
                raise
            last = e
        except (urllib.error.URLError, OSError, http.client.HTTPException, BadResponse) as e:
            part.unlink(missing_ok=True)
            last = e
        log(f"  download attempt {attempt}/{tries} failed: {type(last).__name__}: {str(last)[:120]}")
        time.sleep(8 * attempt)
    raise last


def fetch_file(man, sid, url, dest, a, *, licence="", note="", expect_type=None, min_bytes=1, verify=None, **kw):
    """One file: skipped when present and recorded in the manifest (unless --force); returns the manifest row."""
    dest = Path(dest)
    row = man.get(sid, dest.name)
    if dest.exists() and row and row.get("status") == "ok" and int(row["bytes"] or -1) == dest.stat().st_size and not a.force:
        log(f"  present, skipped: {dest.name} ({dest.stat().st_size:,} bytes)")
        return row
    log(f"  fetching {dest.name} <- {url[:100]}")
    info = download(url, dest, max_bytes=a.max_file_mb * 1_000_000, timeout=a.timeout, expect_type=expect_type, **kw)
    if info["bytes"] < min_bytes:
        raise BadResponse(f"{dest.name}: only {info['bytes']} bytes")
    if verify:
        verify(dest)
    man.put(sid, dest.name, url=url, bytes=info["bytes"], sha256=info["sha256"], md5=info["md5"], licence=licence,
            note="; ".join(x for x in (note, f"Last-Modified {info['last_modified']}" if info["last_modified"] else "") if x))
    return man.get(sid, dest.name)


def fetch_text(man, sid, url, dest, a, **kw):
    try:
        return fetch_file(man, sid, url, dest, a, **kw)
    except Exception as e:                      # documentation is helpful, never essential
        log(f"  documentation file not stored ({Path(dest).name}): {type(e).__name__}: {str(e)[:100]}")
        man.put(sid, Path(dest).name, url=url, status=f"failed: {type(e).__name__}: {str(e)[:150]}")
        return None


# --------------------------------------------------------------------------------------------------------------------
# KSSL / NCSS Lab Data Mart
# --------------------------------------------------------------------------------------------------------------------
def kssl_form(timeout):
    """(opener, hidden form fields) of the download page: the SQLite button is an ASP.NET __doPostBack."""
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    html = open_url(KSSL_PAGE, timeout=timeout, opener=opener).read().decode("utf-8", "replace")
    fields = {}
    for m in re.finditer(r'<input[^>]*type="hidden"[^>]*>', html):
        s = m.group(0)
        nm, val = re.search(r'name="([^"]+)"', s), re.search(r'value="([^"]*)"', s)
        if nm:
            fields[nm.group(1)] = val.group(1) if val else ""
    if "__VIEWSTATE" not in fields:
        raise BadResponse("the download page has no __VIEWSTATE field: its layout changed")
    if KSSL_TARGET not in html:
        raise BadResponse(f"the download page no longer offers {KSSL_TARGET}")
    return opener, fields


def probe_sqlite(path):
    """Tables, views, columns and row counts of the NCSS database (read-only, immutable)."""
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro&immutable=1", uri=True)
    out = {"file": str(path), "bytes": Path(path).stat().st_size, "tables": {}}
    for name, typ in con.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') ORDER BY name").fetchall():
        cols = [(r[1], r[2]) for r in con.execute(f'PRAGMA table_info("{name}")')]
        try:
            n = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        except sqlite3.Error as e:
            n = f"count failed: {e}"
        out["tables"][name] = {"type": typ, "rows": n, "columns": [c for c, _ in cols], "column_types": dict(cols)}
    con.close()
    return out


def fetch_kssl(a, man):
    sid, d = "kssl", a.out / "kssl"
    d.mkdir(parents=True, exist_ok=True)
    res = {"files": [], "notes": []}
    sq = d / KSSL_SQLITE
    row = man.get(sid, KSSL_SQLITE)
    have = sq.exists() and row and row.get("status") == "ok" and int(row["bytes"] or -1) == sq.stat().st_size
    if have and not a.force:
        log(f"  kssl: {KSSL_SQLITE} present ({sq.stat().st_size:,} bytes, retrieved {row['retrieved_utc']}); use --force to refresh")
    else:
        for page, name in KSSL_PAGES:
            fetch_text(man, sid, KSSL_BASE + page, d / name, a, licence=KSSL_LICENCE, note="page as downloaded (terms and citation text)")
        for cat in KSSL_META:
            fetch_text(man, sid, KSSL_BASE + "api/DatabaseDownload?category=" + cat, d / f"ldm_{cat}.json", a, licence=KSSL_LICENCE,
                       note="Lab Data Mart metadata API (definitions of tables and columns)")
        opener, fields = kssl_form(a.timeout)
        fields["__EVENTTARGET"], fields["__EVENTARGUMENT"] = KSSL_TARGET, ""
        zp = d / KSSL_ZIP
        log("  kssl: downloading the SQLite zip (about 1-2 GB; unpacked about 5.4 GB) ...")
        info = download(KSSL_PAGE, zp, max_bytes=a.max_file_mb * 1_000_000, timeout=max(a.timeout, 300), opener=opener,
                        data=urllib.parse.urlencode(fields).encode(), headers={"Content-Type": "application/x-www-form-urlencoded",
                                                                                "Referer": KSSL_PAGE},
                        expect_type="zip", tries=2)
        man.put(sid, KSSL_ZIP, url=KSSL_PAGE + " (postback " + KSSL_TARGET + ")", bytes=info["bytes"], sha256=info["sha256"],
                md5=info["md5"], licence=KSSL_LICENCE, note="zip stream as served; unpacked below; deleted afterwards unless --keep-zip")
        with zipfile.ZipFile(zp) as z:
            bad = z.testzip()
            if bad:
                raise BadResponse(f"zip member {bad} fails its CRC check")
            members = [m for m in z.namelist() if m.lower().endswith((".sqlite3", ".sqlite", ".db"))]
            if len(members) != 1:
                raise BadResponse(f"expected one sqlite file in the zip, found {z.namelist()}")
            log(f"  kssl: unpacking {members[0]} ...")
            part = d / (KSSL_SQLITE + ".part")
            with z.open(members[0]) as src, open(part, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 22)
        if members[0] != KSSL_SQLITE:
            res["notes"].append(f"the zip member is named {members[0]}, stored as {KSSL_SQLITE}")
        os.replace(part, sq)
        sha, md5 = sha_md5_file(sq)
        man.put(sid, KSSL_SQLITE, url=KSSL_PAGE + " (postback " + KSSL_TARGET + ")", bytes=sq.stat().st_size, sha256=sha, md5=md5,
                licence=KSSL_LICENCE, note=f"unpacked from {KSSL_ZIP} (sha256 {info['sha256'][:16]}...); NRCS rebuilds the file monthly")
        if not a.keep_zip:
            zp.unlink(missing_ok=True)
    if not a.no_docs:
        for url, name in KSSL_DOCS:
            fetch_text(man, sid, url, d / name, a, licence=KSSL_LICENCE, note="documentation", min_bytes=1000)
    probe = probe_sqlite(sq)
    (d / "schema_probe.json").write_text(json.dumps(probe, indent=1), encoding="utf-8")
    out = PSDB / "hpc" / "out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ldm_schema_probe.json").write_text(json.dumps(probe, indent=1), encoding="utf-8")
    res["tables"] = {k: v["rows"] for k, v in probe["tables"].items()}
    res["files"] = sorted(p.name for p in d.iterdir())
    return res


# --------------------------------------------------------------------------------------------------------------------
# AAFC NPDB
# --------------------------------------------------------------------------------------------------------------------
def verify_npdb_zip(path):
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad:
            raise BadResponse(f"zip member {bad} fails its CRC check")
        missing = [m for m in NPDB_MEMBERS if m not in z.namelist()]
        if missing:
            raise BadResponse(f"NPDB zip lacks {missing}: the release layout changed")


def fetch_npdb(a, man):
    sid, d = "npdb", a.out / "npdb"
    d.mkdir(parents=True, exist_ok=True)
    fetch_file(man, sid, NPDB_ZIP, d / "npdb_v3_csv.zip", a, licence=NPDB_LICENCE, expect_type="zip", min_bytes=10000,
               verify=verify_npdb_zip, note="pre-packaged CSV files, release Oct 2021")
    fetch_text(man, sid, NPDB_CKAN, d / "open_canada_record.json", a, licence=NPDB_LICENCE, note="open.canada.ca record (licence, dates)")
    if not a.no_docs:
        fetch_text(man, sid, NPDB_SPEC, d / "ISO_19131_NPDB_product_specification_en.pdf", a, licence=NPDB_LICENCE,
                   note="data product specification (definitions of the attributes)", min_bytes=10000)
    return {"files": sorted(p.name for p in d.iterdir())}


# --------------------------------------------------------------------------------------------------------------------
# IIASA Land Resources of Russia, via NSIDC anonymous FTP
# --------------------------------------------------------------------------------------------------------------------
def ftp_connect(timeout):
    ftp = ftplib.FTP(IIASA_FTP[0], timeout=timeout)
    ftp.login()
    ftp.set_pasv(True)
    ftp.cwd(IIASA_FTP[1])
    ftp.voidcmd("TYPE I")
    return ftp


def verify_dbf(path):
    b = Path(path).read_bytes()[:32]
    nrec, hlen, rlen = struct.unpack("<IHH", b[4:12])
    size = Path(path).stat().st_size
    if hlen + nrec * rlen not in (size, size - 1):
        raise BadResponse(f"{Path(path).name}: header says {nrec} records of {rlen} bytes (+{hlen} header) but the file has {size} bytes")


def ftp_get(ftp, name, dest, max_bytes):
    part = dest.with_name(dest.name + ".part")
    total = ftp.size(name)
    if max_bytes and total and total > max_bytes:
        raise TooBig(f"{name}: {total} bytes exceed {max_bytes}")
    h1, h2, n = hashlib.sha256(), hashlib.md5(), 0
    with open(part, "wb") as f:
        def cb(b):
            nonlocal n
            f.write(b)
            h1.update(b)
            h2.update(b)
            n += len(b)
        ftp.retrbinary("RETR " + name, cb, 1 << 20)
    if total is not None and n != total:
        raise BadResponse(f"{name}: received {n} of {total} bytes")
    os.replace(part, dest)
    return n, h1.hexdigest(), h2.hexdigest()


def fetch_iiasa(a, man):
    sid, d = "iiasa_russia", a.out / "iiasa_russia"
    d.mkdir(parents=True, exist_ok=True)
    todo = []
    for name in IIASA_FILES:
        row = man.get(sid, name)
        p = d / name
        if p.exists() and row and row.get("status") == "ok" and int(row["bytes"] or -1) == p.stat().st_size and not a.force:
            log(f"  present, skipped: {name}")
        else:
            todo.append(name)
    if todo:
        last = None
        for attempt in range(1, 4):
            try:
                ftp = ftp_connect(a.timeout)
                for name in todo:
                    log(f"  fetching {name} by FTP ({IIASA_FTP[0]})")
                    n, sha, md5 = ftp_get(ftp, name, d / name, a.max_file_mb * 1_000_000)
                    if name.endswith(".dbf"):
                        verify_dbf(d / name)
                    man.put(sid, name, url=f"ftp://{IIASA_FTP[0]}{IIASA_FTP[1]}{name}", bytes=n, sha256=sha, md5=md5, licence=IIASA_LICENCE,
                            note="anonymous FTP; the dbf header's record count matches the file size")
                ftp.quit()
                last = None
                break
            except TooBig:
                raise
            except (ftplib.Error, OSError, EOFError, BadResponse) as e:
                last = e
                log(f"  FTP attempt {attempt}/3 failed: {type(e).__name__}: {str(e)[:120]}")
                time.sleep(10 * attempt)
        if last:
            raise last
    if not a.no_docs:
        for url, name in IIASA_DOCS:
            fetch_text(man, sid, url, d / name, a, licence=IIASA_LICENCE, note="documentation", min_bytes=1000)
    return {"files": sorted(p.name for p in d.iterdir())}


# --------------------------------------------------------------------------------------------------------------------
# --check: can the compute node reach the sources? (no download beyond a few bytes)
# --------------------------------------------------------------------------------------------------------------------
def check_all(a, chosen):
    out = {}
    if "kssl" in chosen:
        try:
            opener, fields = kssl_form(30)
            fields["__EVENTTARGET"], fields["__EVENTARGUMENT"] = KSSL_TARGET, ""
            r = open_url(KSSL_PAGE, data=urllib.parse.urlencode(fields).encode(), opener=opener, timeout=60, tries=1,
                         headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": KSSL_PAGE})
            head = r.read(4)
            out["kssl"] = {"reachable": True, "content_type": r.headers.get("Content-Type"), "disposition": r.headers.get("Content-Disposition"),
                           "first_bytes_are_zip": head == b"PK\x03\x04"}
            r.close()
        except Exception as e:
            out["kssl"] = {"reachable": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}
    if "npdb" in chosen:
        try:
            r = open_url(NPDB_ZIP, timeout=30, tries=1, method="HEAD")
            out["npdb"] = {"reachable": True, "bytes": r.headers.get("Content-Length"), "last_modified": r.headers.get("Last-Modified")}
        except Exception as e:
            out["npdb"] = {"reachable": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}
    if "iiasa_russia" in chosen:
        try:
            ftp = ftp_connect(30)
            out["iiasa_russia"] = {"reachable": True, "ftp_listing_ok": True,
                                   "sizes": {n: ftp.size(n) for n in IIASA_FILES}}
            ftp.quit()
        except Exception as e:
            out["iiasa_russia"] = {"reachable": False, "error": f"{type(e).__name__}: {str(e)[:150]}",
                                   "alternative": "https://nsidc.org/data/ggd601/versions/1 (needs an Earthdata login: not automated)"}
    return out


SOURCES = {"kssl": fetch_kssl, "npdb": fetch_npdb, "iiasa_russia": fetch_iiasa}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list of: " + ",".join(SOURCES))
    ap.add_argument("--out", default=str(DATA / "raw" / "soils"))
    ap.add_argument("--force", action="store_true", help="fetch again even when the file is in the manifest")
    ap.add_argument("--check", action="store_true", help="only test that the sources can be reached from this node")
    ap.add_argument("--list", action="store_true", help="print what would be fetched")
    ap.add_argument("--max-file-mb", type=int, default=20000, help="refuse files larger than this (default 20 GB)")
    ap.add_argument("--keep-zip", action="store_true", help="keep the 1-2 GB KSSL zip after unpacking it")
    ap.add_argument("--no-docs", action="store_true", help="skip the pdf documentation files")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()
    a.out = Path(a.out)
    chosen = [s for s in (a.only.split(",") if a.only else SOURCES) if s]
    assert all(s in SOURCES for s in chosen), f"--only takes {list(SOURCES)}"
    if a.list:
        print(json.dumps({"kssl": [KSSL_PAGE + " (postback " + KSSL_TARGET + ")"] + [KSSL_BASE + p for p, _ in KSSL_PAGES] + [KSSL_DOCS[0][0]],
                          "npdb": [NPDB_ZIP, NPDB_CKAN, NPDB_SPEC],
                          "iiasa_russia": [f"ftp://{IIASA_FTP[0]}{IIASA_FTP[1]}{n}" for n in IIASA_FILES] + [u for u, _ in IIASA_DOCS]}, indent=1))
        return 0
    if a.check:
        print(json.dumps(check_all(a, chosen), indent=1))
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    man = Manifest(a.out / "manifest.csv")
    summary = {"started_utc": now_utc(), "host": socket.gethostname(), "out": str(a.out), "sources": {}}
    for sid in chosen:
        t0 = time.time()
        log(f"== {sid}")
        try:
            res = SOURCES[sid](a, man)
            summary["sources"][sid] = {"status": "ok", "seconds": round(time.time() - t0), **res}
        except Exception as e:
            log(f"  FAILED {sid}: {type(e).__name__}: {str(e)[:300]}")
            summary["sources"][sid] = {"status": "failed", "error": f"{type(e).__name__}: {str(e)[:400]}", "seconds": round(time.time() - t0)}
    summary["finished_utc"] = now_utc()
    summary["manifest_rows"] = len(man.rows)
    out = PSDB / "hpc" / "out"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(a.out / "manifest.csv", out / "manifest_soils.csv")
    (out / "fetch_soils_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({s: v["status"] for s, v in summary["sources"].items()}))
    return 0 if any(v["status"] == "ok" for v in summary["sources"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
