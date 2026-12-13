"""Shared helpers for hpc/discover_repos.py and hpc/harvest_bzpm.py.

  * Http        polite client: per-host minimum interval, retries with back-off, Retry-After, on-disk cache of every
                response, and a hard stop (BotCheck) when a site answers with a CAPTCHA / bot-check page. It never logs
                in, never tries to get round a challenge and never accepts terms of use.
  * Holdings    what the project already has (inventories, manifests, PANGAEA ids, colleague leads) as a set of keys
                (DOI, URL, repository id, normalised title) so that discovery only reports what is new.
  * text / lexical helpers, region_of(), format guessing, CSV helpers.

Paths follow the other hpc scripts: PSDB (code, outputs on work) and DATA (bulk data on scratch) from the environment
(hpc/common.sh sets both on Albedo). PSDB_OUT overrides hpc/out (used for local tests).
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import html
import http.client
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

csv.field_size_limit(2 ** 31 - 1)          # sys.maxsize overflows the C long on Windows

HERE = Path(__file__).resolve().parent
PSDB = Path(os.environ.get("PSDB") or HERE.parent)
DATA = Path(os.environ.get("DATA") or (PSDB / ".psdb_data"))
OUT = Path(os.environ.get("PSDB_OUT") or (PSDB / "hpc" / "out"))


def utf8_console():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------------------------- secrets
# Values of credentials loaded by this process (see DryadAuth). They are only ever used by redact(): every log line passes
# through it, and so do the notes that go into manifests.
SECRETS = []
# explicit secret shapes that are masked even when the value is unknown to this process (a server may echo a key)
_SECRET_PATTERNS = re.compile(
    r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}|(client_secret=)[^&\s\"']+|(access_token[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9._~+/=-]{8,}"
    r"|(DRYAD_(?:TOKEN|CLIENT_ID|CLIENT_SECRET)\s*=\s*)\S+")
# stricter shapes (32-hex keys, UUIDs, long base64url strings) for text that could echo a credential: the Dryad auth path
_KEYSHAPE = re.compile(r"\b[0-9A-Fa-f]{32}\b|\b[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\b|\b[A-Za-z0-9_-]{40,}\b")


def redact(s, strict=False):
    """Mask credentials in a text: the values loaded by this process, explicit Bearer / client_secret / access_token shapes,
    and (strict) anything shaped like a key."""
    s = str(s)
    for k in SECRETS:
        if k and len(k) >= 6 and k in s:
            s = s.replace(k, "***")
    s = _SECRET_PATTERNS.sub(lambda m: next(g for g in m.groups() if g) + "***", s)
    return _KEYSHAPE.sub("***", s) if strict else s


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {redact(msg)}", flush=True)


DRYAD_KEY_NAMES = ("DRYAD_TOKEN", "DRYAD_CLIENT_ID", "DRYAD_CLIENT_SECRET")
KEYS_FILE = "~/.config/psdb/tdm_keys.env"           # the authors' key file on Albedo (mode 600), written by hpc/set_tdm_key.sh


def read_env_file(path, names):
    """Values of `names` from a KEY=VALUE file (the authors' key file). Nothing else is read out of it and nothing is printed.
    {} when the file is missing or unreadable."""
    out = {}
    try:
        p = Path(os.path.expanduser(str(path)))
        if not p.is_file():
            return out
        if os.name == "posix" and (p.stat().st_mode & 0o077):
            print(f"WARNING: {p} is readable by others; run chmod 600 on it", flush=True)
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            k, sep, v = line.partition("=")
            k = k.strip()
            if sep and k in names:
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                out[k] = v
    except OSError:
        return {}
    return out


def host_allowed(url, hosts):
    """True when url is on one of `hosts` (or a subdomain) and travels over https; plain http only to a loopback test server."""
    p = urllib.parse.urlparse(url)
    host = (p.hostname or "").lower()
    loopback = host in ("127.0.0.1", "localhost", "::1")
    if p.scheme != "https" and not (p.scheme == "http" and loopback):
        return False
    return any(host == h.lower() or host.endswith("." + h.lower()) for h in hosts if h)


# --------------------------------------------------------------------------------------------- HTTP
class BotCheck(Exception):
    """The site answered with a CAPTCHA / bot-check / challenge page. Not retried, never bypassed."""


class RateLimited(Exception):
    """Daily or hard rate limit reached (HTTP 429 on a host that documents a daily quota)."""


class HttpFail(Exception):
    def __init__(self, status, url, msg=""):
        super().__init__(f"HTTP {status} {url} {msg}")
        self.status, self.url = status, url


class Resp:
    __slots__ = ("status", "headers", "body", "url", "from_cache")

    def __init__(self, status, headers, body, url, from_cache=False):
        self.status, self.headers, self.body, self.url, self.from_cache = status, headers, body, url, from_cache

    def text(self, encoding=None):
        enc = encoding
        if not enc:
            m = re.search(r"charset=([\w-]+)", self.headers.get("content-type", ""), re.I)
            enc = m.group(1) if m else "utf-8"
        try:
            return self.body.decode(enc, "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.body.decode("utf-8", "replace"))


def user_agent():
    mail = os.environ.get("MAILTO", "")          # set by hpc/common.sh on Albedo, as for fetch_pdfs.py
    return ("psdb-discovery/1.0 (AWI Potsdam permafrost sample database; research use, open metadata only"
            + (f"; mailto:{mail}" if mail else "") + ")")


BOT_MARKERS = (b"just a moment", b"cf-chl", b"captcha", b"attention required", b"are you a robot", b"verify you are human",
               b"request blocked", b"_incapsula_", b"perimeterx")


def looks_like_bot_check(status, headers, body):
    h = {k.lower(): v for k, v in headers.items()}
    if h.get("cf-mitigated") or (h.get("x-amzn-waf-action") or "").lower() in ("challenge", "captcha"):
        return True
    if status in (403, 429, 503) and body:
        head = body[:6000].lower()
        if any(m in head for m in BOT_MARKERS):
            return True
    return False


class _KeyedRedirect(urllib.request.HTTPRedirectHandler):
    """Follows redirects but takes the secret headers (Authorization ...) off every request that leaves the allowed hosts:
    urllib would otherwise copy them to the redirect target, e.g. the S3 URL a Dryad file download redirects to."""

    def __init__(self, secret_headers, secret_hosts):
        super().__init__()
        self.names = {k.lower() for k in (secret_headers or {})}
        self.hosts = tuple(secret_hosts or ())

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not host_allowed(newurl, self.hosts):
            for store in (new.headers, new.unredirected_hdrs):
                for k in list(store):
                    if k.lower() in self.names:
                        del store[k]
        return new


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The token endpoint never redirects: a redirect would be an error, not something to follow with a client secret."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Http:
    """Polite, caching HTTP client (standard library only)."""

    # seconds between two requests to the same host
    INTERVALS = {"polardata.ca": 2.0, "www.polardata.ca": 2.0, "data.tpdc.ac.cn": 2.0, "epic.awi.de": 2.0,
                 "eutils.ncbi.nlm.nih.gov": 0.4, "api.datacite.org": 0.4, "api.figshare.com": 1.0,
                 "datadryad.org": 1.0, "borealisdata.ca": 1.0, "api.openaire.eu": 1.2, "api.ess-dive.lbl.gov": 0.6,
                 "wateriso.utah.edu": 2.0, "open.yukon.ca": 1.0, "apgc.awi.de": 1.5,
                 "nwtdiscoveryportal.enr.gov.nt.ca": 0.8, "ndownloader.figshare.com": 1.0}
    DAILY_QUOTA_HOSTS = ("polardata.ca", "www.polardata.ca")      # PDC API: 500 requests per day; a 429 is final

    def __init__(self, cache_dir, default_interval=1.0, refresh=False, max_age_days=30):
        self.cache_dir = Path(cache_dir)
        self.default_interval = default_interval
        self.refresh = refresh
        self.max_age_days = max_age_days
        self.last = {}
        self.stats = Counter()              # "<host>:net", "<host>:cache"
        self.ua = user_agent()

    # -- cache -------------------------------------------------------------------------------
    def _cpath(self, repo, key):
        h = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return self.cache_dir / repo / h[:2] / h

    def _cache_get(self, repo, key, max_age_days):
        p = self._cpath(repo, key)
        meta, body = Path(str(p) + ".json"), Path(str(p) + ".bin")
        if self.refresh or not (meta.exists() and body.exists()):
            return None
        age = (time.time() - meta.stat().st_mtime) / 86400
        limit = self.max_age_days if max_age_days is None else max_age_days
        if limit is not None and limit >= 0 and age > limit:
            return None
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            return Resp(m["status"], m["headers"], body.read_bytes(), m["url"], True)
        except Exception:
            return None

    def _cache_put(self, repo, key, r):
        p = self._cpath(repo, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        Path(str(p) + ".bin").write_bytes(r.body)
        keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-disposition", "etag", "last-modified")}
        Path(str(p) + ".json").write_text(json.dumps({"status": r.status, "headers": keep, "url": r.url, "fetched": now_utc(),
                                                      "key": key[:500]}), encoding="utf-8")

    # -- politeness --------------------------------------------------------------------------
    def _wait(self, host):
        gap = self.INTERVALS.get(host, self.default_interval)
        dt = time.time() - self.last.get(host, 0)
        if dt < gap:
            time.sleep(gap - dt)
        self.last[host] = time.time()

    # -- request -----------------------------------------------------------------------------
    def get(self, url, params=None, repo="misc", method="GET", json_body=None, data=None, headers=None, timeout=60,
            tries=4, accept=(200,), cache=True, max_age_days=None, cache_key=None):
        """Return a Resp. HTTP statuses in `accept` are returned (and cached when 200); other statuses raise HttpFail
        after retrying 429/5xx. BotCheck / RateLimited are raised immediately."""
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True, quote_via=urllib.parse.quote)
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
        elif data is not None:
            body = data if isinstance(data, bytes) else urllib.parse.urlencode(data).encode("utf-8")
        key = cache_key or f"{method} {url} " + (hashlib.sha1(body).hexdigest() if body else "")
        host = urllib.parse.urlparse(url).netloc.lower()
        if cache:
            c = self._cache_get(repo, key, max_age_days)
            if c is not None:
                self.stats[f"{host}:cache"] += 1
                return c
        hdrs = {"User-Agent": self.ua, "Accept": "*/*", "Accept-Encoding": "gzip"}
        if json_body is not None:
            hdrs["Content-Type"] = "application/json"
            hdrs["Accept"] = "application/json"
        if headers:
            hdrs.update(headers)
        last_err = None
        for attempt in range(tries):
            self._wait(host)
            self.stats[f"{host}:net"] += 1
            req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
                    h = {k.lower(): v for k, v in resp.headers.items()}
                    if h.get("content-encoding", "").lower() == "gzip":
                        raw = gzip.decompress(raw)
                    r = Resp(resp.status, h, raw, resp.geturl())
            except urllib.error.HTTPError as e:
                raw = e.read() or b""
                h = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
                if h.get("content-encoding", "").lower() == "gzip":
                    try:
                        raw = gzip.decompress(raw)
                    except Exception:
                        pass
                r = Resp(e.code, h, raw, url)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as e:
                last_err = e
                time.sleep(min(60, 4 * 2 ** attempt))
                continue
            if looks_like_bot_check(r.status, r.headers, r.body):
                raise BotCheck(f"{host}: bot-check / challenge page (HTTP {r.status}); not bypassed")
            if r.status in accept:
                if r.status == 200 and cache:
                    self._cache_put(repo, key, r)
                return r
            if r.status == 429 and host in self.DAILY_QUOTA_HOSTS:
                raise RateLimited(f"{host}: HTTP 429 (documented daily quota)")
            if r.status in (429, 500, 502, 503, 504):
                ra = r.headers.get("retry-after", "")
                wait = min(180, int(ra)) if ra.isdigit() else min(90, 5 * 2 ** attempt)
                last_err = HttpFail(r.status, url)
                time.sleep(wait)
                continue
            raise HttpFail(r.status, url, r.body[:200].decode("utf-8", "replace"))
        raise HttpFail(0, url, f"gave up after {tries} tries: {last_err}")

    def json(self, url, **kw):
        return self.get(url, **kw).json()

    # -- file download (streamed, size-capped, sha256) ---------------------------------------
    def download(self, url, dest, max_bytes, headers=None, timeout=180, secret=None):
        """Stream url to dest (see _download). Notes are redacted; with secret headers the redirect target (a signed URL) is not kept."""
        out = self._download(url, dest, max_bytes, headers, timeout, secret)
        keyed = bool(secret and secret[0])
        out["note"] = redact(out.get("note", ""), strict=keyed)
        if keyed:
            out["final_url"] = ""
        return out

    def _download(self, url, dest, max_bytes, headers=None, timeout=180, secret=None):
        """Stream url to dest (via dest.part). Returns dict(status, bytes, sha256, final_url, content_type, note).
        secret = (headers_dict, hosts): those headers (a bearer token) are sent only to the listed hosts, only over https
        (plain http only to a loopback test server), and are taken off any redirect that leaves them."""
        host = urllib.parse.urlparse(url).netloc.lower()
        hdrs = {"User-Agent": self.ua, "Accept": "*/*"}
        if headers:
            hdrs.update(headers)
        sec_headers, sec_hosts = secret if secret else ({}, ())
        keyed = bool(sec_headers) and host_allowed(url, sec_hosts)
        if keyed:
            hdrs.update(sec_headers)
        opener = urllib.request.build_opener(_KeyedRedirect(sec_headers, sec_hosts)) if sec_headers else None
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        out = {"status": 0, "bytes": 0, "sha256": "", "final_url": url, "content_type": "", "note": ""}
        for attempt in range(3):
            self._wait(host)
            self.stats[f"{host}:net"] += 1
            try:
                req = urllib.request.Request(url, headers=hdrs)
                with (opener.open(req, timeout=timeout) if opener else urllib.request.urlopen(req, timeout=timeout)) as resp:
                    out["status"] = resp.status
                    out["final_url"] = resp.geturl()
                    out["content_type"] = resp.headers.get("Content-Type", "")
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit() and int(cl) > max_bytes:
                        out["note"] = f"skipped: Content-Length {cl} over cap {max_bytes}"
                        out["bytes"] = int(cl)
                        return out
                    h, n = hashlib.sha256(), 0
                    with open(tmp, "wb") as f:
                        while True:
                            chunk = resp.read(1 << 20)
                            if not chunk:
                                break
                            n += len(chunk)
                            if n > max_bytes:
                                f.close()
                                tmp.unlink(missing_ok=True)
                                out["note"] = f"aborted: over cap {max_bytes}"
                                out["bytes"] = n
                                return out
                            f.write(chunk)
                            h.update(chunk)
                    head = tmp.read_bytes()[:4096].lower()
                    if head.lstrip().startswith((b"<!doctype", b"<html")) and any(m in head for m in BOT_MARKERS):
                        tmp.unlink(missing_ok=True)
                        raise BotCheck(f"{host}: bot-check page instead of the file")
                    os.replace(tmp, dest)
                    out["bytes"], out["sha256"] = n, h.hexdigest()
                    return out
            except urllib.error.HTTPError as e:
                out["status"] = e.code
                body = b""
                try:
                    body = e.read()[:2000]
                except Exception:
                    pass
                if looks_like_bot_check(e.code, dict(e.headers.items()) if e.headers else {}, body):
                    raise BotCheck(f"{host}: bot-check (HTTP {e.code})")
                if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(10 * (attempt + 1))
                    continue
                out["note"] = f"HTTP {e.code}"
                return out
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as e:
                out["note"] = f"{type(e).__name__}: {e}"[:200]
                time.sleep(5 * (attempt + 1))
        tmp.unlink(missing_ok=True)
        return out


# --------------------------------------------------------------------------------------------- Dryad credentials
class DryadAuthError(Exception):
    """The Dryad credentials could not be turned into a token (the message never contains a credential)."""


class DryadAuth:
    """Bearer-token credentials for the Dryad API: a ready token (DRYAD_TOKEN) and / or an API account (DRYAD_CLIENT_ID +
    DRYAD_CLIENT_SECRET), exchanged for a token with the OAuth2 client-credentials grant at <base>/oauth/token (Dryad API
    accounts documentation: POST client_id, client_secret, grant_type=client_credentials; tokens last 10 hours; an expired
    token answers HTTP 401). The values are popped from os.environ when loaded (or read from the authors' key file when the
    environment has none), never printed or logged (log() redacts them), sent in headers only, and only to the Dryad host:
    Http.download takes them off any redirect that leaves it (the S3 URL of a file download). The token request itself is
    never cached and never followed through a redirect."""

    def __init__(self, token="", client_id="", client_secret="", base="https://datadryad.org", ua=None):
        self.token, self.client_id, self.client_secret = (token or "").strip(), (client_id or "").strip(), (client_secret or "").strip()
        self.base = base.rstrip("/")
        p = urllib.parse.urlparse(self.base)
        self.hosts = ((p.hostname or "").lower(),)
        if p.scheme != "https" and not (p.scheme == "http" and (p.hostname or "") in ("127.0.0.1", "localhost", "::1")):
            raise ValueError("the Dryad base URL must be https (plain http only for a loopback test server)")
        self.ua = ua or user_agent()
        self._minted, self._expires, self._token_rejected = "", 0.0, False
        self._mint_refused = ""                       # set when the token endpoint refused the API account: not asked again
        for v in (self.token, self.client_id, self.client_secret):
            if v:
                SECRETS.append(v)

    @classmethod
    def from_environment(cls, keys_file=KEYS_FILE, base="https://datadryad.org"):
        """The credentials of this process, or None. os.environ is emptied of the DRYAD_* names; names missing there are read
        from the key file (only those three names, nothing printed)."""
        vals = {k: os.environ.pop(k, "").strip() for k in DRYAD_KEY_NAMES}
        missing = [k for k in DRYAD_KEY_NAMES if not vals[k]]
        if missing and keys_file:
            for k, v in read_env_file(keys_file, missing).items():
                vals[k] = v.strip()
        if not (vals["DRYAD_TOKEN"] or (vals["DRYAD_CLIENT_ID"] and vals["DRYAD_CLIENT_SECRET"])):
            for v in vals.values():
                if v:
                    SECRETS.append(v)                      # a lone id or secret is still never printed
            return None
        return cls(vals["DRYAD_TOKEN"], vals["DRYAD_CLIENT_ID"], vals["DRYAD_CLIENT_SECRET"], base)

    def kinds(self):
        """Which credentials are present (booleans only: safe to print)."""
        return {"token": bool(self.token), "api_account": bool(self.client_id and self.client_secret)}

    def _mint(self):
        body = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self.client_secret,
                                       "grant_type": "client_credentials"}).encode("utf-8")
        req = urllib.request.Request(self.base + "/oauth/token", data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                                              "Accept": "application/json", "User-Agent": self.ua})
        try:
            with urllib.request.build_opener(_NoRedirect()).open(req, timeout=60) as r:
                j = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            self._mint_refused = f"Dryad token request refused (HTTP {e.code}): the API account was not accepted"
            raise DryadAuthError(self._mint_refused) from None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
            raise DryadAuthError(f"Dryad token request failed ({type(e).__name__})") from None
        tok = str(j.get("access_token") or "") if isinstance(j, dict) else ""
        if not tok:
            raise DryadAuthError("Dryad token request answered without an access_token")
        SECRETS.append(tok)
        self._minted = tok
        self._expires = time.time() + max(60, int((j.get("expires_in") or 36000)) - 300)

    def current(self):
        """The bearer token to use now ('' when none can be had)."""
        if self.token and not self._token_rejected:
            return self.token
        if self.client_id and self.client_secret:
            if self._mint_refused:
                raise DryadAuthError(self._mint_refused)
            if not self._minted or time.time() >= self._expires:
                self._mint()
            return self._minted
        return ""

    def headers(self):
        t = self.current()
        if not t:
            raise DryadAuthError("no usable Dryad credential left (the ready token was rejected and no API account is stored)")
        return {"Authorization": f"Bearer {t}"}

    def refresh(self):
        """After an HTTP 401 (expired or rejected token): move to a different credential. True when one can be tried: a
        freshly minted token, or the API account after a rejected ready token. False when nothing new is left."""
        if self.token and not self._token_rejected:
            self._token_rejected = True
            return bool(self.client_id and self.client_secret)
        if self.client_id and self.client_secret:
            self._minted, self._expires = "", 0.0
            return True
        return False


# --------------------------------------------------------------------------------------------- text helpers
def strip_html(s):
    if not s:
        return ""
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def ascii_fold(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii")


_TITLE_PREFIX = re.compile(r"^(data from|data for|dataset for|dataset|data set|supplement to|supplementary data (?:for|to)|"
                           r"data supporting|data underlying|source data for)[:\s]+", re.I)


def norm_title(t):
    t = _TITLE_PREFIX.sub("", (t or "").strip())
    t = ascii_fold(t).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def title_key(t):
    n = norm_title(t)
    return n if (len(n.split()) >= 5 and len(n) >= 28) else ""     # short generic titles are never used for matching


DOI_RX = re.compile(r"10\.\d{4,9}/[^\s\"'<>\]\)]+", re.I)


def norm_doi(s):
    s = (s or "").strip()
    s = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", s, flags=re.I)
    m = DOI_RX.match(s)
    return m.group(0).rstrip(".,;)").lower() if m else ""


def dois_in(text):
    return [d.rstrip(".,;)").lower() for d in DOI_RX.findall(text or "")]


def norm_url(u):
    u = (u or "").strip()
    if not u:
        return ""
    u = re.sub(r"^https?://", "", u, flags=re.I)
    u = re.sub(r"^www\.", "", u, flags=re.I)
    u = u.split("#")[0].rstrip("/")
    return u.lower()


def slug(s, maxlen=80):
    s = ascii_fold(str(s))
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._")
    return (s or "x")[:maxlen]


_EXT_RX = re.compile(r"\.(csv|tsv|tab|txt|dat|xlsx|xlsm|xls|ods|zip|gz|tgz|7z|rar|json|geojson|gpkg|shp|kml|kmz|nc|nc4|cdf|h5|hdf|"
                     r"hdf5|tif|tiff|png|jpg|jpeg|pdf|doc|docx|html?|xml|rdf|rds|rdata|py|sql|mdb|accdb|sqlite|db|fasta|fastq|"
                     r"fa|bam|mat|sav|dta|parquet|feather|las|laz|xyz|asc|prn|ppt|pptx|r)$")


def ext_of(name_or_url):
    p = urllib.parse.urlparse(name_or_url).path if "://" in (name_or_url or "") else (name_or_url or "")
    p = p.lower().rstrip("/")
    if p.endswith(".csv.gz"):
        return "csv.gz"
    if p.endswith(".tsv.gz"):
        return "tsv.gz"
    m = _EXT_RX.search(p)
    return m.group(1) if m else ""


TABULAR_EXT = {"csv", "tsv", "tab", "xlsx", "xlsm", "xls", "ods", "csv.gz", "tsv.gz"}
ARCHIVE_EXT = {"zip"}
FORMAT_ALIASES = {"text/csv": "csv", "text/tab-separated-values": "tsv", "application/vnd.ms-excel": "xls",
                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
                  "application/zip": "zip", "application/pdf": "pdf", "application/json": "json", "text/plain": "txt",
                  "application/x-netcdf": "nc", "application/netcdf": "nc", "text/html": "html", "application/xml": "xml",
                  "text/xml": "xml", "application/vnd.oasis.opendocument.spreadsheet": "ods",
                  "application/octet-stream": ""}


def fmt_of(name_or_url, declared=""):
    """Format label from the file name / URL extension first (CKAN calls zip files 'HTML'), else the declared type."""
    e = ext_of(name_or_url or "")
    if e:
        return e
    d = (declared or "").strip().lower()
    d = FORMAT_ALIASES.get(d, "" if "/" in d else d)          # unknown mime types (x-msdownload, x-tex ...) are not formats
    d = re.sub(r"^\.", "", d)
    return d if d and d not in ("html", "web page", "url", "link") else ""


# --------------------------------------------------------------------------------------------- lexical relevance
STRONG_RX = re.compile(
    r"permafrost|pergelisol|perg[eé]lisol|cryosol|gelisol|ground[\s-]?ice|ice[\s-]?wedge|wedge[\s-]?ice|ice[\s-]?complex|"
    r"massive[\s-]?(?:ground[\s-]?)?ice|segregat\w*[\s-]?ice|pore[\s-]?ice|excess[\s-]?ice|ice[\s-]?rich|active[\s-]?layer|"
    r"thaw[\s-]?(?:slump|depth|pond|front|settlement|subsidence|unconformity|lake)|retrogressive|thermokarst|thermo-?erosion|"
    r"yedoma|taliks?\b|pingos?\b|palsas?\b|lithalsas?|periglacial|frost[\s-]?(?:heave|mound|boil|polygon|crack|table|susceptib)|"
    r"frozen[\s-]?(?:ground|soils?|sediments?|cores?|debris|peat|earth)|cryo(?:stratigraph|litholog|structur|turbat|genic)\w*|"
    r"polygonal[\s-]?(?:ground|terrain|tundra)|seasonally[\s-]?frozen|subsea[\s-]?permafrost|ground[\s-]?freez|"
    r"dauerfrost|bodeneis|eiskeil|glace[\s-]de[\s-]sol|мерзл|криолит|термокарст|"
    "冻土|多年冻土|活动层|热喀斯特|地下冰|季节冻土|冻融", re.I)

# Weak vocabulary = sample-level evidence next to ground material. A record counts when it names a permafrost-adjacent
# sample type directly (WEAK_DIRECT_RX) or mentions a ground material together with sampling evidence.
WEAK_DIRECT_RX = re.compile(
    r"geotech\w*|test[\s-]?pits?|ground[\s-]?temperature|grain[\s-]?size|bulk[\s-]?density|water[\s-]?content|ice[\s-]?content|"
    r"soil[\s-](?:samples?|profiles?|pits?|cores?|moisture|carbon|chemistry|properties|organic)|organic[\s-]soil|"
    r"sediment[\s-](?:cores?|samples?)|\bpeat[\s-](?:cores?|samples?|profiles?)|total[\s-]?organic[\s-]?carbon", re.I)
GROUND_MATERIAL_RX = re.compile(r"\bsoils?\b|\bpeat\w*|\bsediments?\b|\bground\b|\bfrost\w*|\bthaw\w*|\bfrozen\b|geotech\w*", re.I)
SAMPLE_EVIDENCE_RX = re.compile(
    r"\bsamples?\b|\bsampl(?:ing|ed)\b|\bcores?\b|\bcored\b|\bcoring\b|bore[\s-]?holes?|\bdrill\w*|\bpits?\b|\bprofiles?\b|"
    r"laborator\w+|radiocarbon|\b14c\b|pollen|macrofossil|isotop\w*|organic carbon|\btoc\b|\bdoc\b|dissolved organic|"
    r"metagenom\w*|sedadna|ancient dna|δ18o|d18o", re.I)

REGION_WORDS = [
    (r"\byukon\b|whitehorse|dawson|old crow|haines junction|alaska highway|klondike", "Yukon, Canada"),
    (r"northwest territories|\bnwt\b|inuvik|tuktoyaktuk|mackenzie|yellowknife|norman wells|beaufort|peel plateau|herschel",
     "Northwest Territories / Beaufort, Canada"),
    (r"nunavut|baffin|ellesmere|devon island|resolute|cape bounty|ward hunt|axel heiberg|melville island|banks island|"
     r"high arctic|canadian arctic", "Nunavut / Canadian Arctic"),
    (r"nunavik|nunatsiavut|labrador|northern qu[eé]bec|umiujaq|kuujjuaq", "Quebec-Labrador, Canada"),
    (r"\balaska\b|north slope|barrow|utqia|prudhoe|toolik|seward peninsula|kobuk|noatak|colville|fairbanks", "Alaska"),
    (r"siberia|yakut\w*|sakha|lena\b|laptev|kolyma|chukot\w*|taymyr|taimyr|bykovsky|samoylov|yamal|gydan|kotelny|"
     r"new siberian|wrangel|indigirka", "Siberia"),
    (r"svalbard|spitsbergen|longyearbyen", "Svalbard"), (r"greenland", "Greenland"),
    (r"tibet\w*|qinghai|xizang|qilian|kunlun|hoh xil", "Tibetan Plateau"), (r"mongolia", "Mongolia"),
    (r"\bcanada\b|canadian", "Canada"), (r"fennoscandia|lapland|norway|sweden|finland|abisko", "Fennoscandia"),
    (r"antarctic", "Antarctica"), (r"\balps\b|alpine|swiss|switzerland|austria", "Alps")]


def region_from_text(text):
    t = (text or "").lower()
    for rx, label in REGION_WORDS:
        if re.search(rx, t):
            return label
    return ""


def relevance(text):
    """(strong, weak) lexical flags for a block of text."""
    t = text or ""
    weak = bool(WEAK_DIRECT_RX.search(t)) or bool(GROUND_MATERIAL_RX.search(t) and SAMPLE_EVIDENCE_RX.search(t))
    return bool(STRONG_RX.search(t)), weak


# --------------------------------------------------------------------------------------------- geography
def region_of(lat, lon):
    """Coarse region label from a point (decimal degrees); same rules as harvest_databases/scripts/common.py."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return "unknown"
    if lat < 0:
        return "Southern Hemisphere"
    if 25 <= lat <= 40 and 70 <= lon <= 105:
        return "Tibetan Plateau"
    if 41 <= lat < 52 and 87 <= lon <= 122:
        return "Mongolia/Transbaikalia"
    if -170 <= lon < -141:
        return "Alaska" if lat > 50 else "other"
    if -141 <= lon < -60 and lat > 45:
        return "Canada"
    if -75 <= lon < -10 and lat > 59:
        return "Greenland"
    if -60 <= lon < -10 and lat > 45:
        return "Canada" if lon < -52 else "Greenland"
    if -25 <= lon < -12 and 62 < lat < 67:
        return "Iceland"
    if 8 <= lon <= 35 and 74 <= lat <= 81:
        return "Svalbard"
    if -10 <= lon < 32 and lat > 55:
        return "Scandinavia/Europe"
    if -10 <= lon < 30 and 40 < lat <= 55:
        return "Europe (Alps/other)"
    if 30 <= lon < 60 and lat > 50:
        return "European Russia"
    if 60 <= lon < 90 and lat > 50:
        return "West Siberia (Yamal/Gydan)"
    if 90 <= lon < 112 and lat > 50:
        return "Central Siberia (Taymyr)"
    if 112 <= lon < 142 and lat > 55:
        return "Yakutia/Lena-Laptev"
    if (142 <= lon <= 180 or -180 <= lon < -170) and lat > 55:
        return "NE Siberia/Chukotka"
    return "other"


def bbox_str(w, s, e, n):
    try:
        w, s, e, n = float(w), float(s), float(e), float(n)
    except (TypeError, ValueError):
        return ""
    return f"{min(w, e):g},{min(s, n):g},{max(w, e):g},{max(s, n):g}"


def bbox_center(bbox):
    try:
        w, s, e, n = [float(x) for x in bbox.split(",")]
        return (s + n) / 2, (w + e) / 2
    except (ValueError, AttributeError):
        return None, None


# --------------------------------------------------------------------------------------------- CSV helpers
CAND_FIELDS = ["repo", "id", "doi", "title", "url", "region", "bbox", "formats", "licence", "access", "n_files", "keywords",
               "abstract"]


def read_csv(path, encoding="utf-8-sig"):
    with open(path, newline="", encoding=encoding, errors="replace") as f:
        return list(csv.DictReader(f))


def iter_csv(path, encoding="utf-8-sig"):
    with open(path, newline="", encoding=encoding, errors="replace") as f:
        yield from csv.DictReader(f)


def write_csv(path, rows, fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fields})
    os.replace(tmp, path)


def append_csv(path, rows, fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fields})


def clip(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def short_exc(e, n=300):
    return clip(f"{type(e).__name__}: {e}", n)


# --------------------------------------------------------------------------------------------- holdings
def id_keys_from_doi(d):
    """Repository-specific id keys derivable from a (normalised) DOI."""
    keys = []
    for rx, tag in ((r"10\.1594/pangaea\.(\d+)", "pangaea"), (r"10\.5281/zenodo\.(\d+)", "zenodo"),
                    (r"10\.6084/m9\.figshare\.(\d+)", "figshare"), (r"10\.(?:5884|21963)/(\d+)$", "pdc"),
                    (r"10\.15485/(\d+)", "essdive")):
        m = re.match(rx, d)
        if m:
            keys.append(f"{tag}:{m.group(1)}")
    return keys


def id_keys_from_url(url):
    """Repository-specific id keys derivable from a landing-page URL."""
    keys, u = [], url or ""
    for rx, tag, low in ((r"polardata\.ca/.*doi_id=(\d+)", "pdc", False), (r"open\.yukon\.ca/data/([^/?#]+)", "yukon", True),
                         (r"apgc\.awi\.de/dataset/([^/?#]+)", "apgc", True), (r"zenodo\.org/(?:record|records)/(\d+)", "zenodo", False),
                         (r"data\.tpdc\.ac\.cn/[\w-]+/data/([0-9a-f-]{36})", "tpdc", True),
                         (r"figshare\.com/.*?/(\d{6,9})(?:/\d+)?$", "figshare", False), (r"(PRJ[NED][A-Z]\d+)", "ncbi", False),
                         (r"pangaea\.de/(?:doi/)?(?:10\.1594/PANGAEA\.)?(\d{4,7})(?:\D|$)", "pangaea", False)):
        m = re.search(rx, u, re.I)
        if m:
            keys.append(f"{tag}:{m.group(1).lower() if low else m.group(1)}")
    m = re.search(r"uuid=(?:%7B|\{)([0-9A-F-]{36})", u, re.I)
    if m:
        keys.append("nwt:" + m.group(1).lower())
    return keys


class Holdings:
    """What the project already holds. Keys: 'doi:<doi>', 'url:<host/path>', '<repo>:<id>', 'title:<normalised>'.

    kind 'held'        data / metadata files are in the project (manifests, PANGAEA raw ids)
         'inventoried' listed in a harvest_databases inventory or candidate table (searched and classified)
         'lead'        colleague / Perplexity lead in workpackages/chat/returns_master.csv (nothing fetched for it yet)
    """
    RANK = {"held": 3, "inventoried": 2, "lead": 1}

    def __init__(self, psdb=PSDB, data=DATA, out=OUT):
        self.psdb, self.data, self.out = Path(psdb), Path(data), Path(out)
        self.index = {}                 # key -> (kind, source)
        self.counts = Counter()

    def _add(self, key, kind, source):
        if not key:
            return
        old = self.index.get(key)
        if old is None or self.RANK[kind] > self.RANK[old[0]]:
            self.index[key] = (kind, source)

    @staticmethod
    def keys_for(doi="", url="", title="", ids=(), extra_text=""):
        keys = []
        d = norm_doi(doi)
        for x in ([d] if d else []) + dois_in(url) + dois_in(extra_text):
            keys.append("doi:" + x)
            keys += id_keys_from_doi(x)
        u = norm_url(url)
        if u:
            keys.append("url:" + u)
            keys += id_keys_from_url(url)
        t = title_key(title)
        if t:
            keys.append("title:" + t)
        keys += [i for i in ids if i]
        return keys

    def add_record(self, kind, source, **kw):
        for k in self.keys_for(**kw):
            self._add(k, kind, source)

    def match(self, **kw):
        """Best (kind, source, key) among the keys of one candidate, or None."""
        best = None
        for k in self.keys_for(**kw):
            hit = self.index.get(k)
            if hit and (best is None or self.RANK[hit[0]] > self.RANK[best[0]]):
                best = (hit[0], hit[1], k)
        return best

    def load(self):
        hd = self.psdb / "harvest_databases"
        specs = [("pangaea_candidates.csv", dict(doi="doi", title="title")),
                 ("datacite_candidates.csv", dict(doi="doi", url="url", title="title")),
                 ("adc_candidates.csv", dict(doi="doi", url="url", title="title")),
                 ("ncdc_candidates.csv", dict(doi="doi", url="url", title="title_en")),
                 ("nsidc_candidates.csv", dict(url="url", title="title"))]
        for name, cols in specs:
            p = hd / name
            if not p.exists():
                continue
            n = 0
            for r in iter_csv(p):
                ids = []
                if r.get("pangaea_id"):
                    ids.append(f"pangaea:{r['pangaea_id'].strip()}")
                if r.get("pid"):
                    ids.append("adc:" + norm_doi(r["pid"]))
                    ids.append("doi:" + norm_doi(r["pid"]))
                if r.get("uuid"):
                    ids.append("ncdc:" + r["uuid"].strip().lower())
                self.add_record("inventoried", name, doi=r.get(cols.get("doi", ""), ""), url=r.get(cols.get("url", ""), ""),
                                title=r.get(cols.get("title", ""), ""), ids=ids, extra_text=r.get("cstr", ""))
                n += 1
            self.counts[name] = n
        raw = hd / "raw"
        if raw.exists():
            pg = raw / "pangaea"
            if pg.exists():
                ids = [d for d in os.listdir(pg) if d.isdigit()]
                for d in ids:
                    self._add(f"pangaea:{d}", "held", "harvest_databases/raw/pangaea")
                self.counts["raw/pangaea ids"] = len(ids)
            for repo in sorted(os.listdir(raw)):
                rp = raw / repo
                if not rp.is_dir():
                    continue
                for d in os.listdir(rp):
                    m = re.match(r"(?:doi_)?(10\.\d{4,9})_(.+)$", d)
                    if m:
                        self.add_record("held", f"raw/{repo}", doi=f"{m.group(1)}/{m.group(2)}")
                if (rp / "manifest.csv").exists():
                    self._load_manifest(rp / "manifest.csv", f"raw/{repo}/manifest.csv")
        extra = []
        if self.out.exists():
            extra += [m for m in self.out.glob("manifest*.csv") if "discovery" not in m.name]
        if (self.data / "raw").exists():
            extra += [m for m in (self.data / "raw").glob("*/manifest*.csv") if "discovery" not in str(m)]
        for mf in extra:
            self._load_manifest(mf, mf.name)
        ena = raw / "ena" / "samples_permafrost.tsv"                       # ENA permafrost samples (INSDC mirror of NCBI BioSample)
        if ena.exists():
            studies = set()
            with open(ena, newline="", encoding="utf-8", errors="replace") as f:
                for row in csv.DictReader(f, delimiter="\t"):
                    if row.get("study_accession"):
                        studies.add(row["study_accession"].strip())
            for s in studies:
                self._add("ncbi:" + s, "held", "raw/ena/samples_permafrost.tsv")
            self.counts["ena study accessions (held as samples)"] = len(studies)
        rm = self.psdb / "workpackages" / "chat" / "returns_master.csv"
        if rm.exists():
            n = 0
            for r in iter_csv(rm):
                self.add_record("lead", "returns_master.csv:" + (r.get("task") or ""), doi=r.get("doi", ""),
                                url=r.get("url", ""), title=r.get("title", "") or r.get("registry_title", ""))
                n += 1
            self.counts["returns_master.csv"] = n
        return self

    def _load_manifest(self, path, label):
        n = 0
        try:
            for r in iter_csv(path):
                did = (r.get("dataset_id") or r.get("source_id") or r.get("id") or "").strip()
                ids = [f"pangaea:{did}"] if (did.isdigit() and "pangaea" in label) else []
                self.add_record("held", label, doi=did if did.startswith("10.") else "", url=(r.get("url") or "").strip(), ids=ids)
                n += 1
        except Exception:
            return
        self.counts[label] = n


def pi_note_for_access(access):
    return {"registration": "download needs registration / a click-through; list for the PI",
            "request": "data are available on request or under embargo; list for the PI"}.get(access, "")
