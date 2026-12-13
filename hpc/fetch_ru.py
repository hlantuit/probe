"""Download the OPEN full texts of the Russian grey-literature records that the screening judged yes/likely.

  PDFs  -> $DATA/pdf/ru/<id>.pdf        (id = inventory id; hpc/extract_text.py --corpus ru then writes $DATA/text/ru/<id>.txt)
  HTML  -> $DATA/text/ru/<id>.txt       (CyberLeninka article pages only, see below)
  log   -> hpc/out/ru_pdf_manifest.csv  (one row per attempt; append-only; the resume state)
  list  -> hpc/out/ru_wanted.csv        (yes/likely records with no open file, for a person to order or download by hand)

What is fetched, per channel (decided from the robots.txt files read on 2026-10-13, and enforced at run time)
  igras.ru        council pages post thesis and autoreferat PDFs; no robots.txt (404)         -> fetched
  dissovet.msu.ru /file/dissovet-docs/<uuid> is allowed (only *.pdf$, /download/, /api/ are not)  -> fetched
  archive.org     /metadata/<id> and /download/<id>/<file> are allowed                         -> fetched (open items only, never lending)
  cyberleninka.ru robots.txt: 'Disallow: /article/n/*/pdf' for every robot except Googlebot  -> NO PDF is requested.
                  The article page /article/n/<slug> is allowed; with --cl-html its text is saved as $DATA/text/ru/<id>.txt.
                  (The page has not been checked against the live site: it answered Cloudflare 520 to every request on
                  2026-10-13. A page without a recognisable article body is recorded as html_no_body and nothing is written.)
  mpi.ysn.ru      'Disallow: /images/' holds the council files                                  -> robots_disallowed
  dissercat.com   '/content/*.pdf', '/content/*/read', '/download' disallowed; thesis is sold   -> nothing to fetch
  RSL, Rosgeolfond: login or request only                                                       -> never fetched
Rules kept in code: robots.txt (with * and $ wildcards, RFC 9309) is read once per host and obeyed; >= 2.5 s between two requests to one host;
identifies itself (User-Agent with the project name and MAILTO); never logs in; a Cloudflare / CAPTCHA / bot-check page stops that host for
the run (status bot_check) and is never retried; HTTP 401/403/404 are final; 429 and 5xx count towards a per-host circuit breaker (5 in a row
stop the host for this run, the records stay retryable); a file must start with %PDF- and stay under --max-mb (default 100).

  python hpc/fetch_ru.py [--ids a,b] [--channels igras,msu,archive_org,cyberleninka] [--all-prefiltered] [--limit N] [--cl-html]
  sbatch -J psdb_ru_fetch hpc/jobs/fetch.sbatch hpc/fetch_ru.py --cl-html          (CPU job; rerun = resume)
Selection: inventory rows with an open file (fulltext 'open PDF', or an autoreferat file) whose abstract screening answer is yes or likely
(hpc/out/screen_ru_abstracts.jsonl). --all-prefiltered ignores the screening and takes every prefilter strong/weak row (use it before the GPU
screening has run). PDFs of the earlier harvest (harvest_grey_ru/data/pdf/<id>_dissertation.pdf) are adopted, not fetched again.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import itertools
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ru_common as C  # noqa: E402

PSDB = Path(os.environ.get("PSDB") or C.ROOT)
DATA = Path(os.environ.get("DATA") or (C.ROOT / "_local_data"))
MAILTO = os.environ.get("MAILTO", "")
UA_TOKEN = "AWI-permafrost-sample-db"
UA = f"Mozilla/5.0 (compatible; {UA_TOKEN}/0.1; research" + (f"; mailto:{MAILTO}" if MAILTO else "") + ")"
IA_BASE = os.environ.get("RU_IA_BASE", "https://archive.org")
MANIFEST_COLS = ["doc_id", "id", "channel", "kind", "route", "status", "http", "bytes", "sha256", "url", "final_url", "utc", "note"]
FINAL = {"ok", "ok_html", "adopted", "already_on_disk", "robots_disallowed", "http_401", "http_403", "http_404", "http_410",
         "not_pdf", "restricted", "no_pdf_in_item", "bot_check", "html_no_body", "dup_of_lit_pdf"}
# retryable on the next run: error:*, http_429, http_5xx, host_blocked, too_big (a larger --max-mb may take it)
OK = {"ok", "ok_html", "adopted", "already_on_disk"}
CAPTCHA_MARKERS = ["captcha", "smartcaptcha", "recaptcha", "hcaptcha", "ddos-guard", "cf-chl", "challenge-platform",
                   "вы не робот", "подтвердите, что запросы отправляли вы", "servicepipe", "just a moment", "attention required"]
ALIASES = {"ia_gorodkov1932": "ia_vechnajamerzlotavsevernomkrae5"}      # the earlier harvest named this download by hand


# ------------------------------------------------------------------------------------------------ robots.txt
class Robots:
    """robots.txt per RFC 9309: groups by User-agent, longest matching Allow/Disallow wins (Allow on a tie), '*' and '$' wildcards.
    (urllib.robotparser does NOT understand '*' inside a path, so 'Disallow: /article/n/*/pdf' would pass unnoticed.)
    404 and other 4xx = no restrictions; 5xx or unreachable = everything disallowed for this run."""

    def __init__(self, text=None, status=200):
        self.allow_all = status is not None and 400 <= status < 500
        self.disallow_all = status is None or status >= 500
        self.groups = collections.defaultdict(list)
        if text and status == 200:
            self._parse(text)

    def _parse(self, text):
        agents, in_rules = [], False
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            k, v = (x.strip() for x in line.split(":", 1))
            k = k.lower()
            if k == "user-agent":
                if in_rules:
                    agents, in_rules = [], False
                agents.append(v.lower())
            elif k in ("allow", "disallow"):
                in_rules = True
                for a in agents:
                    if v:                                   # an empty Disallow allows everything: no rule
                        self.groups[a].append((k == "allow", v))
                    else:
                        self.groups[a]
    @staticmethod
    def _match(pat, path):
        rx = re.escape(pat).replace(r"\*", ".*")
        if rx.endswith(r"\$"):
            rx = rx[:-2] + "$"
        return re.match(rx, path) is not None

    def can_fetch(self, url):
        if self.disallow_all:
            return False
        if self.allow_all:
            return True
        u = urllib.parse.urlparse(url)
        path = urllib.parse.unquote(u.path or "/") + (("?" + u.query) if u.query else "")
        key = next((a for a in self.groups if a != "*" and a in UA_TOKEN.lower()), "*")
        best = None                                           # (specificity, allow)
        for allow, pat in self.groups.get(key, []):
            if self._match(urllib.parse.unquote(pat), path):
                cand = (len(pat.replace("*", "")), allow)
                if best is None or cand[0] > best[0] or (cand[0] == best[0] and allow):
                    best = cand
        return True if best is None else best[1]


# ------------------------------------------------------------------------------- per-host politeness + breaker
class Host:
    def __init__(self, name, delay):
        self.name, self.delay, self.next, self.fails, self.blocked = name, delay, 0.0, 0, ""
        self.lock = threading.Lock()
        self.robots = None

    def wait(self):
        with self.lock:
            now = time.time()
            t = max(self.next, now)
            self.next = t + self.delay
        if t > now:
            time.sleep(t - now)

    def ok(self):
        self.fails = 0

    def fail(self, why):
        self.fails += 1
        if self.fails >= 5:
            self.blocked = why


HOSTS, HOSTS_LOCK = {}, threading.Lock()
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"})


def host_of(url, delay):
    h = urllib.parse.urlparse(url).netloc.lower()
    with HOSTS_LOCK:
        if h not in HOSTS:
            HOSTS[h] = Host(h, delay)
        return HOSTS[h]


def get_robots(url, host):
    with host.lock:
        if host.robots is not None:
            return host.robots
    u = urllib.parse.urlparse(url)
    ru = f"{u.scheme}://{u.netloc}/robots.txt"
    host.wait()
    try:
        r = SESSION.get(ru, timeout=30)
        rb = Robots(r.text, r.status_code)
    except requests.RequestException:
        rb = Robots(None, None)
    with host.lock:
        host.robots = rb
    return rb


def looks_like_bot_check(text):
    t = text[:20000].lower()
    return [m for m in CAPTCHA_MARKERS if m in t]


# ------------------------------------------------------------------------------------------------ transfer
def fetch_bytes(url, delay, max_bytes, want_pdf=True, accept="application/pdf,*/*;q=0.8"):
    """-> (status, data, http, final_url, note). Status vocabulary in FINAL / retryable (error:*, http_5xx, http_429, host_blocked)."""
    host = host_of(url, delay)
    if host.blocked:
        return "host_blocked", b"", 0, url, host.blocked
    rb = get_robots(url, host)
    if not rb.can_fetch(url):
        return "robots_disallowed", b"", 0, url, f"robots.txt of {host.name}"
    host.wait()
    try:
        r = SESSION.get(url, headers={"Accept": accept}, timeout=(20, 120), stream=True, allow_redirects=True)
    except requests.RequestException as e:
        host.fail("errors")
        return f"error:{type(e).__name__}", b"", 0, url, str(e)[:150]
    try:
        code = r.status_code
        if code == 429 or code >= 500:
            host.fail(f"http_{code}")
            return f"http_{code}", b"", code, r.url, "retryable"
        if code != 200:
            host.ok()
            return f"http_{code}", b"", code, r.url, ""
        clen = int(r.headers.get("content-length") or 0)
        if clen > max_bytes:
            host.ok()
            return "too_big", b"", code, r.url, f"{clen / 1e6:.0f} MB"
        data = bytearray()
        for chunk in r.iter_content(1 << 16):
            data += chunk
            if len(data) > max_bytes:
                host.ok()
                return "too_big", b"", code, r.url, f">{max_bytes / 1e6:.0f} MB"
        data = bytes(data)
    except requests.RequestException as e:
        host.fail("errors")
        return f"error:{type(e).__name__}", b"", 0, url, str(e)[:150]
    finally:
        r.close()
    if want_pdf and data[:5] != b"%PDF-":
        cap = looks_like_bot_check(data.decode("utf-8", "ignore"))
        if cap:
            host.fail("bot_check")
            host.blocked = "bot_check"                      # never push on after a bot check
            return "bot_check", b"", code, r.url, "|".join(cap)[:100]
        host.ok()
        return "not_pdf", b"", code, r.url, (r.headers.get("content-type") or "")[:60]
    host.ok()
    return "ok", data, code, r.url, ""


# --------------------------------------------------------------------------------------- CyberLeninka HTML
class BodyText(HTMLParser):
    """Text of the first element that is itemprop=articleBody or has class 'ocr' (tables become 'a | b | c' lines)."""
    VOID = {"br", "hr", "img", "meta", "link", "input", "wbr", "col", "source"}
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth, self.cap, self.done = 0, None, False
        self.parts, self.title, self._in_title = [], "", False
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        if self.done:
            return
        if tag in ("script", "style"):
            self.skip += 1
        if self.cap is None:
            if a.get("itemprop") == "articleBody" or "ocr" in (a.get("class") or "").split():
                self.cap, self.depth = tag, 1
            return
        if tag not in self.VOID:
            self.depth += 1
        if tag == "br" or tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if self.cap is None or self.done or tag in self.VOID:
            return
        self.depth -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")
        if self.depth <= 0:
            self.done = True

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.cap is not None and not self.done and not self.skip:
            self.parts.append(data)

    def text(self):
        t = "".join(self.parts)
        t = re.sub(r"[ \t ]+", " ", t)
        return re.sub(r"\n\s*\n\s*\n+", "\n\n", t).strip()


def cl_html_text(raw):
    p = BodyText()
    p.feed(raw)
    return p.title.strip(), p.text()


# ------------------------------------------------------------------------------------------- record plan
def article_page(r):
    for u in r["urls"].split(" | "):
        if re.match(r"^https?://[^/]+/article/n/[^/?#]+$", u):         # the article page, not .../pdf or .../viewer
            return u
    return ""


def plan(r, args):
    """-> (route, url, kind). route: pdf | archive | cl_html | none."""
    url, kind = r["file_url"], r["file_kind"]
    page = article_page(r)
    if page and "cyberleninka" in r["channels_all"].split(";") and (not url or url == page + "/pdf"):
        # the PDF route is closed by robots.txt: with --cl-html the article page text is taken instead; without it the PDF url is
        # still planned so that the refusal is written to the manifest (nothing is requested but robots.txt)
        return ("cl_html", page, "article") if args.cl_html else ("pdf", page + "/pdf", "article")
    if url:
        host = urllib.parse.urlparse(url).netloc.lower()
        if host.endswith("archive.org"):
            return "archive", url, "item"
        return "pdf", url, kind
    return "none", "", ""


def archive_pdf_url(ident, delay, max_bytes):
    """Pick the PDF of an archive.org item from /metadata/<id>. -> (status, url, note)."""
    st, data, http, final, note = fetch_bytes(f"{IA_BASE}/metadata/{urllib.parse.quote(ident)}", delay, 20_000_000, want_pdf=False,
                                              accept="application/json")
    if st != "ok":
        return st, "", note
    try:
        meta = json.loads(data.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return "error:BadMetadata", "", ""
    md = meta.get("metadata") or {}
    if meta.get("is_dark") or str(md.get("access-restricted-item", "")).lower() == "true":
        return "restricted", "", "access-restricted item"
    pdfs = [f for f in meta.get("files", []) if str(f.get("name", "")).lower().endswith(".pdf")]
    order = {"Text PDF": 0, "Image Container PDF": 1}
    pdfs.sort(key=lambda f: (order.get(f.get("format"), 2), int(f.get("size") or 0)))
    pdfs = [f for f in pdfs if int(f.get("size") or 0) <= max_bytes] or []
    if not pdfs:
        return "no_pdf_in_item", "", "no PDF under the size cap" if meta.get("files") else "no files"
    return "ok", f"{IA_BASE}/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(pdfs[0]['name'])}", pdfs[0].get("format", "")


def process(r, args, dirs):
    rid, route, url, kind = r["id"], r["_route"], r["_url"], r["_kind"]
    base = {"doc_id": f"ru:{rid}", "id": rid, "channel": r["channel"], "kind": kind, "route": route, "url": url}
    dest = dirs["pdf"] / f"{rid}.pdf"
    txt = dirs["text"] / f"{rid}.txt"
    if route == "none":
        return {**base, "status": "no_open_file", "note": f"fulltext={r['fulltext']}"}
    if route != "cl_html" and dest.exists() and dest.stat().st_size > 1000 and dest.read_bytes()[:5] == b"%PDF-":
        return {**base, "status": "already_on_disk", "bytes": dest.stat().st_size,
                "sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}
    if route == "cl_html" and txt.exists() and txt.stat().st_size > 1000:
        return {**base, "status": "already_on_disk", "bytes": txt.stat().st_size}
    lit = r.get("lit_match")
    if lit and (dirs["lit"] / f"{lit}.pdf").exists():
        return {**base, "status": "dup_of_lit_pdf", "note": lit}
    maxb = int(args.max_mb * 1e6)
    if route == "archive":
        ident = urllib.parse.urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
        st, purl, note = archive_pdf_url(ident, args.delay, maxb)
        if st != "ok":
            return {**base, "status": st, "note": note}
        url = purl
        base["url"] = purl
    if route == "cl_html":
        st, data, http, final, note = fetch_bytes(url, args.cl_delay, 15_000_000, want_pdf=False, accept="text/html,*/*;q=0.5")
        if st != "ok":
            return {**base, "status": st, "http": http, "final_url": final, "note": note}
        raw = data.decode("utf-8", "replace")
        cap = looks_like_bot_check(raw)
        if cap and len(raw) < 30000:
            host_of(url, args.cl_delay).blocked = "bot_check"
            return {**base, "status": "bot_check", "http": http, "final_url": final, "note": "|".join(cap)[:100]}
        title, body = cl_html_text(raw)
        if len(body) < 1500:
            return {**base, "status": "html_no_body", "http": http, "final_url": final, "bytes": len(body),
                    "note": "no articleBody/ocr element with at least 1500 characters"}
        txt.parent.mkdir(parents=True, exist_ok=True)
        tmp = txt.with_suffix(".part")
        tmp.write_text(f"{r['title']}\n{r['authors']}\n{r['journal']} {r['year']}\n\n{body}\n", encoding="utf-8")
        tmp.replace(txt)
        return {**base, "status": "ok_html", "http": http, "final_url": final, "bytes": txt.stat().st_size,
                "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(), "note": "text of the article page (no PDF: robots.txt)"}
    st, data, http, final, note = fetch_bytes(url, args.delay, maxb)
    if st != "ok":
        return {**base, "status": st, "http": http, "final_url": final, "note": note}
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return {**base, "status": "ok", "http": http, "final_url": final, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def safe_process(r, args, dirs):
    """One broken record must not stop a 10-hour job: any exception becomes a retryable error row."""
    try:
        return process(r, args, dirs)
    except Exception as e:                                    # noqa: BLE001
        return {"doc_id": f"ru:{r['id']}", "id": r["id"], "channel": r["channel"], "kind": r.get("_kind", ""), "route": r.get("_route", ""),
                "status": f"error:{type(e).__name__}", "url": r.get("_url", ""), "note": str(e)[:150]}


# ------------------------------------------------------------------------------------------------ selection
def load_screen(path):
    out = {}
    if Path(path).exists():
        for j in C.read_jsonl(path):
            out[j.get("id") or str(j.get("doc_id", "")).split(":", 1)[-1]] = j
    return out


def adopt_old(rows, dirs):
    """Copy PDFs of the earlier harvest into $DATA/pdf/ru under their inventory id. -> list of manifest rows."""
    old = C.GREY / "data" / "pdf"
    got = []
    if not old.exists():
        return got
    ids = {r["id"] for r in rows}
    for f in sorted(old.glob("*.pdf")):
        stem = f.stem
        rid = ALIASES.get(stem) or re.sub(r"_(dissertation|autoreferat)$", "", stem)
        kind = "autoreferat" if stem.endswith("_autoreferat") else "dissertation"
        if rid not in ids or kind == "autoreferat":
            continue                                          # one file per inventory id: the thesis, never its autoreferat
        dest = dirs["pdf"] / f"{rid}.pdf"
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
        got.append({"doc_id": f"ru:{rid}", "id": rid, "channel": "earlier_harvest", "kind": kind, "route": "adopt", "status": "adopted",
                    "bytes": dest.stat().st_size, "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(), "url": str(f),
                    "note": "copied from harvest_grey_ru/data/pdf"})
    return got


def write_wanted(rows, screen, manifest_rows, path):
    """yes/likely records without an obtained text: what a person has to order, request or download by hand."""
    have = {m["id"] for m in manifest_rows if m["status"] in OK}
    last = {m["id"]: m for m in manifest_rows}
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "answer", "families", "channel", "doc_type", "year", "authors", "title", "institution", "fulltext", "why_not_fetched",
                    "urls"])
        for r in rows:
            s = screen.get(r["id"])
            if not s or s.get("sample_data") not in ("yes", "likely") or r["id"] in have:
                continue
            m = last.get(r["id"])
            why = m["status"] + (f" ({m['note']})" if m.get("note") else "") if m else f"not attempted ({r['fulltext']})"
            w.writerow([r["id"], s["sample_data"], ",".join(s.get("families") or []), r["channel"], r["doc_type"], r["year"], r["authors"],
                        r["title"], r["institution"], r["fulltext"], why, r["urls"]])
            n += 1
    return n


def selftest():
    rb = Robots("User-Agent: *\nDisallow: /article/n/*/pdf\nDisallow: /article/n/*.pdf\nDisallow: /search?\nDisallow: /api/\n\n"
                "User-Agent: Googlebot\nAllow: /article/n/*/pdf\nAllow: /article/n/*.pdf\n")     # the real file, 2026-10-13
    msu = Robots("User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /*.pdf$\nDisallow: /download/\n")
    dc = Robots("User-agent: *\nDisallow: /content/*.pdf\nDisallow: /content/*/read\nDisallow: /download\n")
    bad = []
    chk = [(rb, "https://cyberleninka.ru/article/n/slug-x/pdf", False), (rb, "https://cyberleninka.ru/article/n/slug-x", True),
           (rb, "https://cyberleninka.ru/article/n/slug-x.pdf", False), (rb, "https://cyberleninka.ru/search?q=a", False),
           (msu, "https://dissovet.msu.ru/file/dissovet-docs/abc-123", True), (msu, "https://dissovet.msu.ru/x/y.pdf", False),
           (msu, "https://dissovet.msu.ru/api/dissertations", False), (dc, "https://www.dissercat.com/content/slug", True),
           (dc, "https://www.dissercat.com/content/slug/read", False), (Robots("", 404), "http://igras.ru/a.pdf", True),
           (Robots(None, 503), "http://x.org/", False)]
    for rbt, u, want in chk:
        if rbt.can_fetch(u) != want:
            bad.append((u, want))
    t, body = cl_html_text('<html><title>T</title><body><div class="nav">menu</div><div class="ocr"><h2>Заголовок</h2><p>' + "Текст " * 400 +
                           '</p><table><tr><td>1</td><td>2,5</td></tr></table></div><div>footer</div></body></html>')
    if t != "T" or "menu" in body or "footer" in body or "1 | 2,5" not in body.replace("\n", " ").replace("  ", " "):
        bad.append(("html", body[:80]))
    print("selftest:", "OK" if not bad else f"{len(bad)} FAILED {bad}")
    return not bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inventory", default=str(C.GREY / "inventory_all.csv"))
    ap.add_argument("--screen", default=str(PSDB / "hpc" / "out" / "screen_ru_abstracts.jsonl"))
    ap.add_argument("--pdf-dir", default=str(DATA / "pdf" / "ru"))
    ap.add_argument("--text-dir", default=str(DATA / "text" / "ru"))
    ap.add_argument("--manifest", default=str(PSDB / "hpc" / "out" / "ru_pdf_manifest.csv"))
    ap.add_argument("--wanted", default=str(PSDB / "hpc" / "out" / "ru_wanted.csv"))
    ap.add_argument("--ids", default="", help="comma list of inventory ids (tests)")
    ap.add_argument("--channels", default="", help="restrict to primary channels, e.g. igras,msu,archive_org,cyberleninka")
    ap.add_argument("--all-prefiltered", action="store_true", help="ignore the LLM screening: every prefilter strong/weak record")
    ap.add_argument("--cl-html", action="store_true", help="save the TEXT of CyberLeninka article pages (the PDF route is closed by robots.txt)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-mb", type=float, default=100.0, help="skip files above this size (recorded as too_big)")
    ap.add_argument("--delay", type=float, default=2.5, help="seconds between two requests to one host")
    ap.add_argument("--cl-delay", type=float, default=3.0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--dry-run", action="store_true", help="print the plan, request nothing")
    ap.add_argument("--wanted-only", action="store_true", help="rewrite the wanted list from inventory + screening + manifest, no network")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(0 if selftest() else 1)
    dirs = {"pdf": Path(args.pdf_dir), "text": Path(args.text_dir), "lit": DATA / "pdf" / "lit"}
    rows = C.read_csv(args.inventory)
    screen = load_screen(args.screen)
    man_path = Path(args.manifest)
    man_path.parent.mkdir(parents=True, exist_ok=True)
    prior = C.read_csv(man_path) if man_path.exists() else []
    if args.wanted_only:
        print("wanted rows:", write_wanted(rows, screen, prior, args.wanted))
        return
    if not screen and not args.all_prefiltered and not args.ids:
        sys.exit(f"no screening results at {args.screen}: run the abstract screening first, or use --all-prefiltered")
    want_ids = set(args.ids.split(",")) if args.ids else None
    chans = set(args.channels.split(",")) if args.channels else None
    adopted = adopt_old(rows, dirs) if not args.dry_run else []
    final_prior = {m["id"]: m["status"] for m in prior if m["status"] in FINAL}
    todo, no_file = [], collections.Counter()
    for r in rows:
        if want_ids is not None and r["id"] not in want_ids:
            continue
        if want_ids is None:
            if r["prefilter"] == "none":
                continue
            if not args.all_prefiltered and screen.get(r["id"], {}).get("sample_data") not in ("yes", "likely"):
                continue
        if chans and r["channel"] not in chans:
            continue
        if r["id"] in final_prior and not args.ids:
            continue
        r["_route"], r["_url"], r["_kind"] = plan(r, args)
        if r["_route"] == "none":
            no_file[r["fulltext"]] += 1                       # nothing to request: it goes to the wanted list, not to the manifest
            continue
        todo.append(r)
    # interleave the hosts so that one slow host does not hold the others back
    byhost = collections.defaultdict(list)
    for r in todo:
        byhost[urllib.parse.urlparse(r["_url"]).netloc or "none"].append(r)
    order = [x for tup in itertools.zip_longest(*byhost.values()) for x in tup if x is not None]
    if args.limit:
        order = order[:args.limit]
    print(f"{len(rows)} inventory rows; {len(todo)} with a file to request; {len(order)} to process now; {len(adopted)} adopted; "
          f"no open file: {dict(no_file)}; hosts: { {k: len(v) for k, v in byhost.items()} }", flush=True)
    if args.dry_run:
        for r in order[:40]:
            print(r["id"], r["_route"], r["_kind"], r["_url"][:110])
        return
    new = not man_path.exists()
    stats = collections.Counter()
    with open(man_path, "a", newline="", encoding="utf-8") as mf, ThreadPoolExecutor(max_workers=args.workers) as ex:
        w = csv.DictWriter(mf, fieldnames=MANIFEST_COLS, extrasaction="ignore", lineterminator="\n")
        if new:
            w.writeheader()
        for a in adopted:
            w.writerow({**a, "utc": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())})
            stats[a["status"]] += 1
        done = 0
        futs = {ex.submit(safe_process, r, args, dirs): r for r in order}
        for fut in as_completed(futs):
            res = fut.result()
            res["utc"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            w.writerow(res)
            stats[res["status"]] += 1
            done += 1
            if done % 25 == 0:
                mf.flush()
                print(done, dict(stats), flush=True)
        mf.flush()
    allm = C.read_csv(man_path)
    n_wanted = write_wanted(rows, screen, allm, args.wanted)
    robots_blocked = sorted(h.name for h in HOSTS.values() if h.robots is not None and (h.robots.disallow_all))
    summary = {"finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "selected": len(todo), "processed": len(order), "by_status": dict(stats),
               "manifest_rows": len(allm), "wanted_rows": n_wanted, "hosts_stopped_this_run": {h.name: h.blocked for h in HOSTS.values() if h.blocked},
               "hosts_robots_unreachable": robots_blocked, "pdf_dir": str(dirs["pdf"]), "text_dir": str(dirs["text"]),
               "options": {k: v for k, v in vars(args).items() if k in ("all_prefiltered", "cl_html", "max_mb", "delay", "cl_delay", "channels")}}
    (PSDB / "hpc" / "out").mkdir(parents=True, exist_ok=True)
    (PSDB / "hpc" / "out" / "summary_fetch_ru.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
