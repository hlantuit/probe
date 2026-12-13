"""Polite HTTP for the PSDB harvesters of grey-literature sources (GSC / OSTR, CRREL / ERDC, archive.org ...).

The approach of hpc/fetch_ru.py (robots.txt, per-host delay, circuit breaker, manifest-friendly status words), as a small module so that
several fetchers share it. Rules kept in code:
  * robots.txt (RFC 9309: groups by User-agent, longest match wins, Allow wins a tie, '*' and '$' wildcards, Crawl-delay) is read once
    per host and obeyed for EVERY hop of a redirect chain; 4xx on robots.txt = no restrictions, 5xx / unreachable = host closed for the run;
  * at least `delay` seconds between two requests to one host (more if robots.txt asks for it);
  * the User-Agent carries the PROJECT NAME ONLY: no e-mail address, no browser disguise (the authors has not decided on a contact address);
  * never logs in, never answers a CAPTCHA / bot check: such a page stops that host for the run (status 'bot_check');
  * 429 / 5xx / network errors count towards a circuit breaker (5 in a row stop the host for this run; the record stays retryable);
    a file must carry the expected magic bytes (%PDF-) within its first 1024 bytes (some ERDC PDFs have a 128-byte MacBinary header) and stay under max_bytes.
Status vocabulary (also used in the manifests): ok, robots_disallowed, http_<code>, bot_check, not_pdf, too_big, host_blocked, error:<Exc>.
"""
from __future__ import annotations

import collections
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path

import requests

UA_TOKEN = "AWI-permafrost-sample-db"
UA = f"{UA_TOKEN}/0.1 (research; respects robots.txt)"
CAPTCHA_MARKERS = ["captcha", "recaptcha", "hcaptcha", "ddos-guard", "cf-chl", "challenge-platform", "just a moment",
                   "attention required", "access denied", "request rejected", "the requested url was rejected", "bot detection",
                   "pardon our interruption", "unusual traffic"]
FINAL = {"ok", "robots_disallowed", "http_401", "http_403", "http_404", "http_410", "not_pdf", "bot_check"}


class Robots:
    """robots.txt per RFC 9309 (see the module docstring). `status` None = unreachable (everything disallowed)."""

    def __init__(self, text=None, status=200):
        self.allow_all = status is not None and 400 <= status < 500
        self.disallow_all = status is None or status >= 500
        self.groups = collections.defaultdict(list)
        self.delays = {}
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
                self.groups[v.lower()]
            elif k in ("allow", "disallow"):
                in_rules = True
                for a in agents:
                    if v:                                       # an empty Disallow allows everything: no rule
                        self.groups[a].append((k == "allow", v))
            elif k == "crawl-delay":
                in_rules = True
                try:
                    for a in agents:
                        self.delays[a] = float(v)
                except ValueError:
                    pass

    @staticmethod
    def _match(pat, path):
        rx = re.escape(pat).replace(r"\*", ".*")
        if rx.endswith(r"\$"):
            rx = rx[:-2] + "$"
        return re.match(rx, path) is not None

    def _key(self):
        return next((a for a in self.groups if a != "*" and a and a in UA_TOKEN.lower()), "*")

    def crawl_delay(self):
        return self.delays.get(self._key(), self.delays.get("*", 0.0))

    def can_fetch(self, url):
        if self.disallow_all:
            return False
        if self.allow_all:
            return True
        u = urllib.parse.urlparse(url)
        path = urllib.parse.unquote(u.path or "/") + (("?" + u.query) if u.query else "")
        best = None                                             # (specificity, allow)
        for allow, pat in self.groups.get(self._key(), []):
            if self._match(urllib.parse.unquote(pat), path):
                cand = (len(pat.replace("*", "")), allow)
                if best is None or cand[0] > best[0] or (cand[0] == best[0] and allow):
                    best = cand
        return True if best is None else best[1]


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


def looks_like_bot_check(text):
    t = text[:20000].lower()
    return [m for m in CAPTCHA_MARKERS if m in t]


class Result(dict):
    """status, http, data (bytes, empty for a streamed download), final_url, note, headers, bytes, sha256."""
    __getattr__ = dict.get


class Polite:
    def __init__(self, delay=2.5, ua=UA, timeout=(20, 120), accept_language="en"):
        self.delay, self.timeout = delay, timeout
        self.hosts, self.lock = {}, threading.Lock()
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": ua, "Accept-Language": accept_language})
        self.n_requests = 0
        self.robots_log = {}

    # ------------------------------------------------------------------------------------------------------ robots / hosts
    def host(self, url):
        h = urllib.parse.urlparse(url).netloc.lower()
        with self.lock:
            if h not in self.hosts:
                self.hosts[h] = Host(h, self.delay)
            return self.hosts[h]

    def robots(self, url, host=None):
        host = host or self.host(url)
        with host.lock:
            if host.robots is not None:
                return host.robots
        u = urllib.parse.urlparse(url)
        ru = f"{u.scheme}://{u.netloc}/robots.txt"
        host.wait()
        try:
            r = self.s.get(ru, timeout=(20, 40), headers={"Accept": "text/plain,*/*;q=0.5"})
            rb = Robots(r.text, r.status_code)
            self.robots_log[host.name] = {"http": r.status_code, "bytes": len(r.content), "crawl_delay": rb.crawl_delay()}
            self.n_requests += 1
        except requests.RequestException as e:
            rb = Robots(None, None)
            self.robots_log[host.name] = {"http": None, "error": type(e).__name__}
        with host.lock:
            host.robots = rb
            if rb.crawl_delay() > host.delay:
                host.delay = rb.crawl_delay()
        return rb

    def stopped(self):
        return {h.name: h.blocked for h in self.hosts.values() if h.blocked}

    # ----------------------------------------------------------------------------------------------------------- transfer
    def _hop(self, url, params, headers, stream):
        """One request with robots check. -> (Result-or-None, response-or-None)"""
        host = self.host(url)
        if host.blocked:
            return Result(status="host_blocked", http=0, data=b"", final_url=url, note=host.blocked), None
        if not self.robots(url, host).can_fetch(url if not params else url + "?" + urllib.parse.urlencode(params, doseq=True)):
            return Result(status="robots_disallowed", http=0, data=b"", final_url=url, note=f"robots.txt of {host.name}"), None
        host.wait()
        try:
            r = self.s.get(url, params=params, headers=headers, timeout=self.timeout, stream=stream, allow_redirects=False)
            self.n_requests += 1
        except requests.RequestException as e:
            host.fail("errors")
            return Result(status=f"error:{type(e).__name__}", http=0, data=b"", final_url=url, note=str(e)[:150]), None
        return None, r

    def get(self, url, params=None, accept="*/*", max_bytes=50_000_000, magic=None, dest=None, headers=None, retries=0):
        """GET with manual redirects (robots checked per hop). magic: required first bytes (b'%PDF-'). dest: stream into this file
        (via .part, atomic rename) and return no data. retries: extra tries for 429/5xx/network errors with 5, 20, 60 s back-off."""
        for attempt in range(retries + 1):
            res = self._get_once(url, params, accept, max_bytes, magic, dest, headers)
            retry = res.status in ("http_429", "http_500", "http_502", "http_503", "http_504") or res.status.startswith("error:")
            if not retry or attempt == retries:
                return res
            time.sleep((5, 20, 60)[min(attempt, 2)])
        return res

    def _get_once(self, url, params, accept, max_bytes, magic, dest, headers):
        h = {"Accept": accept, **(headers or {})}
        cur, p = url, params
        for _ in range(6):
            host = self.host(cur)
            res, r = self._hop(cur, p, h, stream=True)
            if res is not None:
                return res
            tmp = None
            try:
                code = r.status_code
                if code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    cur, p = urllib.parse.urljoin(r.url, r.headers["location"]), None
                    host.ok()
                    continue
                if code == 429 or code >= 500:
                    host.fail(f"http_{code}")
                    return Result(status=f"http_{code}", http=code, data=b"", final_url=r.url, note="retryable",
                                  retry_after=r.headers.get("retry-after", ""))
                if code not in (200, 206):                       # 206: a Range request answered
                    host.ok()
                    return Result(status=f"http_{code}", http=code, data=b"", final_url=r.url, note="", headers=dict(r.headers))
                clen = int(r.headers.get("content-length") or 0)
                if clen > max_bytes:
                    host.ok()
                    return Result(status="too_big", http=code, data=b"", final_url=r.url, note=f"{clen / 1e6:.0f} MB", bytes=clen,
                                  headers=dict(r.headers))
                sha, n, first, head, buf, too_big_n = hashlib.sha256(), 0, b"", b"", bytearray(), 0
                if dest is not None:
                    dest = Path(dest)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_name(dest.name + ".part")
                fh = open(tmp, "wb") if tmp else None
                try:
                    for chunk in r.iter_content(1 << 16):
                        if not first:
                            first, head = chunk[:2048], chunk[:20000]
                            if magic and magic not in chunk[:1024]:
                                break
                        n += len(chunk)
                        if n > max_bytes:
                            too_big_n = n
                            break
                        sha.update(chunk)
                        if fh:
                            fh.write(chunk)
                        else:
                            buf += chunk
                finally:
                    if fh:
                        fh.close()
                if too_big_n:                                    # more bytes than allowed without a Content-Length: the partial file is removed
                    if tmp and tmp.exists():
                        tmp.unlink()
                    host.ok()
                    return Result(status="too_big", http=code, data=b"", final_url=r.url, note=f">{max_bytes / 1e6:.0f} MB", bytes=too_big_n,
                                  headers=dict(r.headers))
                if magic and magic not in first[:1024]:
                    if tmp and tmp.exists():
                        tmp.unlink()
                    cap = looks_like_bot_check(head.decode("utf-8", "ignore"))
                    ctype = (r.headers.get("content-type") or "")[:60]
                    if cap:
                        host.fail("bot_check")
                        host.blocked = "bot_check"
                        return Result(status="bot_check", http=code, data=b"", final_url=r.url, note="|".join(cap)[:100])
                    host.ok()
                    return Result(status="not_pdf", http=code, data=b"", final_url=r.url, note=ctype)
                if tmp:
                    os.replace(tmp, dest)
                host.ok()
                return Result(status="ok", http=code, data=bytes(buf), final_url=r.url, note="", bytes=n, sha256=sha.hexdigest(),
                              headers=dict(r.headers))
            except requests.RequestException as e:
                host.fail("errors")
                if tmp is not None and Path(tmp).exists():       # a transfer cut off half way leaves no .part file behind
                    try:
                        Path(tmp).unlink()
                    except OSError:
                        pass
                return Result(status=f"error:{type(e).__name__}", http=0, data=b"", final_url=cur, note=str(e)[:150])
            finally:
                r.close()
        return Result(status="error:TooManyRedirects", http=0, data=b"", final_url=cur, note="more than 6 hops")

    def get_json(self, url, params=None, retries=3, max_bytes=60_000_000):
        """-> (status, object-or-None, note). A JSON answer that is a bot-check page stops the host."""
        res = self.get(url, params=params, accept="application/json", max_bytes=max_bytes, retries=retries)
        if res.status != "ok":
            return res.status, None, res.note
        try:
            return "ok", json.loads(res.data.decode("utf-8", "replace")), ""
        except ValueError:
            cap = looks_like_bot_check(res.data.decode("utf-8", "ignore"))
            if cap:
                h = self.host(url)
                h.blocked = "bot_check"
                return "bot_check", None, "|".join(cap)[:100]
            return "not_json", None, res.data[:120].decode("utf-8", "replace")

    def get_text(self, url, params=None, retries=2, max_bytes=20_000_000):
        res = self.get(url, params=params, accept="text/html,application/xml,text/xml,*/*;q=0.5", max_bytes=max_bytes, retries=retries)
        return res.status, res.data.decode("utf-8", "replace") if res.status == "ok" else "", res.note


class RangeUnsupported(Exception):
    pass


class RangeFile(io.RawIOBase):
    """Seekable read-only file over HTTP Range requests made through a Polite session (robots.txt, delay and breaker apply to every
    block), so that zipfile.ZipFile can list a remote archive from its central directory without downloading it. Blocks of 512 KB."""
    BLOCK = 1 << 19

    def __init__(self, polite, url, block=None):
        self.P, self.url, self.pos, self.cache, self.requests, self.bytes_fetched = polite, url, 0, collections.OrderedDict(), 0, 0
        if block:
            self.BLOCK = block
        res = polite.get(url, headers={"Range": "bytes=0-0"}, accept="*/*", max_bytes=1000)
        self.requests += 1
        cr = next((v for k, v in (res.headers or {}).items() if k.lower() == "content-range"), "")
        if res.status != "ok" or res.http != 206 or "/" not in cr:
            raise RangeUnsupported(f"{url}: {res.status} HTTP {res.http} content-range={cr!r}")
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
            res = self.P.get(self.url, headers={"Range": f"bytes={lo}-{hi}"}, accept="*/*", max_bytes=self.BLOCK * 2, retries=2)
            self.requests += 1
            if res.status != "ok" or res.http != 206 or len(res.data) != hi - lo + 1:
                raise RangeUnsupported(f"{self.url}: block {lo}-{hi}: {res.status} HTTP {res.http} {len(res.data or b'')} bytes")
            self.cache[i] = res.data
            self.bytes_fetched += len(res.data)
            while len(self.cache) > 4:
                self.cache.popitem(last=False)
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


def strip_macbinary(path):
    """Some ERDC PDFs are stored with a 128-byte MacBinary header (the file starts with 00 <len> <name>...). Rewrites such a file in place as a plain
    PDF (data fork only). -> True when the file was rewritten. A file that already starts with %PDF- is left alone."""
    p = Path(path)
    with open(p, "rb") as f:
        head = f.read(1024)
    if head.startswith(b"%PDF-") or head[:1] != b"\x00" or not (1 <= head[1] <= 63) or head[74:75] != b"\x00" or head[82:83] != b"\x00":
        return False
    if head[128:133] != b"%PDF-":
        return False
    dlen = int.from_bytes(head[83:87], "big")
    data = p.read_bytes()[128:]
    if 0 < dlen <= len(data):
        data = data[:dlen]
    tmp = p.with_name(p.name + ".unwrap")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return True


def selftest():
    rb = Robots("User-Agent: *\nDisallow: /article/n/*/pdf\nDisallow: /search?\nCrawl-delay: 4\n\nUser-Agent: Googlebot\nAllow: /article/n/*/pdf\n")
    own = Robots("User-agent: AWI-permafrost-sample-db\nDisallow: /private/\n\nUser-agent: *\nDisallow: /\n")
    msu = Robots("User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /*.pdf$\nDisallow: /download/\n")
    bad = []
    chk = [(rb, "https://x.org/article/n/s/pdf", False), (rb, "https://x.org/article/n/s", True), (rb, "https://x.org/search?q=a", False),
           (own, "https://x.org/a", True), (own, "https://x.org/private/a", False), (msu, "https://x.org/x/y.pdf", False),
           (msu, "https://x.org/file/abc", True), (msu, "https://x.org/api/d", False), (Robots("", 404), "http://x.org/a.pdf", True),
           (Robots(None, 503), "http://x.org/", False), (Robots(None, None), "http://x.org/", False)]
    for r, u, want in chk:
        if r.can_fetch(u) != want:
            bad.append((u, want))
    if rb.crawl_delay() != 4.0:
        bad.append(("crawl-delay", rb.crawl_delay()))
    print("polite_fetch selftest:", "OK" if not bad else f"{len(bad)} FAILED {bad}")
    return not bad


if __name__ == "__main__":
    raise SystemExit(0 if selftest() else 1)
