"""Download open-access PDFs for the literature inventory (tiers A and B) to $DATA/pdf/lit/.

Resumable (skips files already on disk), polite (>= 2 s between requests to one host), and
fully logged: $PSDB/hpc/out/pdf_manifest.csv (doc_id, url_tried, status, bytes, sha256, source).
A landing page is searched for <meta name="citation_pdf_url">; failing that, Unpaywall is asked.
Never logs in, never retries a 403/CAPTCHA page.
"""
import csv
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import requests

PSDB, DATA, MAILTO = Path(os.environ["PSDB"]), Path(os.environ["DATA"]), os.environ["MAILTO"]
OUT_DIR = DATA / "pdf" / "lit"
MANIFEST = PSDB / "hpc" / "out" / "pdf_manifest.csv"
OA = {"gold", "green", "hybrid", "bronze", "diamond"}
UA = {"User-Agent": f"AWI-permafrost-sample-db/0.1 (research; mailto:{MAILTO})"}
_last, _lock = {}, threading.Lock()


def polite(url):
    host = urlparse(url).netloc
    with _lock:
        wait = 2.0 - (time.time() - _last.get(host, 0))
        _last[host] = time.time() + max(wait, 0)
    if wait > 0:
        time.sleep(wait)


def get(url):
    polite(url)
    return requests.get(url, headers=UA, timeout=60, allow_redirects=True)


def pdf_from(url):
    """(bytes, final_url) if url leads to a PDF, else (None, reason)."""
    try:
        r = get(url)
    except requests.RequestException as e:
        return None, f"error:{type(e).__name__}"
    if r.status_code != 200:
        return None, f"http_{r.status_code}"
    if r.content[:5] == b"%PDF-":
        return r.content, r.url
    m = re.search(rb'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)', r.content, re.I)
    if m:
        try:
            r2 = get(m.group(1).decode("utf-8", "ignore"))
            if r2.status_code == 200 and r2.content[:5] == b"%PDF-":
                return r2.content, r2.url
        except requests.RequestException:
            pass
    return None, "not_pdf"


def bad(v):
    return (v or "").strip().lower() in ("", "nan", "none", "null")


def unpaywall(doi):
    try:
        polite("https://api.unpaywall.org")
        j = requests.get(f"https://api.unpaywall.org/v2/{doi}?email={MAILTO}", timeout=30).json()
        return [l.get("url_for_pdf") for l in (j.get("oa_locations") or []) if l.get("url_for_pdf")]
    except Exception:
        return []


def fetch(row):
    did = row["inventory_id"]
    doi = "" if bad(row["doi"]) else row["doi"].strip()
    dest = OUT_DIR / f"{did}.pdf"
    if dest.exists() and dest.stat().st_size > 1000:
        return {"doc_id": did, "status": "already_on_disk", "bytes": dest.stat().st_size}
    tried, last = [], "no_url"
    cands = [u for u in (row["pdf_url"], row["oa_url"]) if not bad(u)]
    cands += (unpaywall(doi) + [f"https://doi.org/{doi}"]) if doi else []   # DOI landing page last
    for url in cands:
        if not url or url in tried:
            continue
        tried.append(url)
        content, info = pdf_from(url)
        if content:
            dest.write_bytes(content)
            return {"doc_id": did, "status": "ok", "bytes": len(content), "url": info,
                    "sha256": hashlib.sha256(content).hexdigest(), "source": "unpaywall" if len(tried) > 2 else "inventory"}
        last = info
    return {"doc_id": did, "status": last, "url": " | ".join(tried)[:500]}


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(PSDB / "harvest_literature" / "inventory.csv", encoding="utf-8", errors="replace")))
    todo = [r for r in rows if r["relevance_tier"] in ("A_likely_sample_data", "B_possible")
            and (r["open_access"] in OA or r["pdf_url"]) and r["doctype"] != "dataset"]
    todo.sort(key=lambda r: r["relevance_tier"])  # tier A first
    if MANIFEST.exists():  # rerun: skip papers already fetched or refused by the publisher (401/403/404/405)
        last = {r["doc_id"]: r["status"] for r in csv.DictReader(open(MANIFEST, encoding="utf-8"))}
        final = {"ok", "already_on_disk", "http_401", "http_403", "http_404", "http_405"}
        todo = [r for r in todo if last.get(r["inventory_id"]) not in final]
    print(f"{len(todo)} candidate papers")
    stats, done = {}, 0
    new = not MANIFEST.exists()
    with open(MANIFEST, "a", newline="", encoding="utf-8") as mf, ThreadPoolExecutor(max_workers=8) as ex:
        w = csv.DictWriter(mf, fieldnames=["doc_id", "status", "bytes", "sha256", "url", "source"], extrasaction="ignore")
        if new:
            w.writeheader()
        for res in ex.map(fetch, todo):
            w.writerow(res)
            stats[res["status"]] = stats.get(res["status"], 0) + 1
            done += 1
            if done % 250 == 0:
                mf.flush()
                print(done, stats, flush=True)
                if subprocess.run([os.environ["PY"], str(PSDB / "hpc" / "space_guard.py"), "--tag", "fetch_pdfs"]).returncode:
                    print("space guard stop")
                    break
    summary = {"candidates": len(todo), "processed": done, "by_status": stats,
               "pdf_dir": str(OUT_DIR), "finished": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (PSDB / "hpc" / "out" / "summary_fetch_pdfs.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
