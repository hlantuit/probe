"""Fetch the candidates that hpc/perplexity_intake.py checked (perplexity_candidates_<date>.csv, copied to
hpc/out/candidates.csv) on the HPC. Run as a Slurm job (psdb env, after source hpc/common.sh):  $PY hpc/fetch_new_candidates.py

  papers    open-access PDFs to $DATA/pdf/candidates_<date>/<LIT-id>.pdf: the URL the search gave, then Unpaywall, then the DOI
            landing page (hpc/fetch_pdfs.py rules: polite, never logs in, never retries a 403 or a bot check). Each PDF fetched
            gets a row in hpc/extract_doc_lists/candidates.csv so that the table extraction can process it.
  PANGAEA   data.tab (format=textfile) and metainfo_es.xml (the record's xml in the PANGAEA search index) to
            harvest_databases/raw/pangaea/<id>/, as harvest_pangaea.py does: pangaea_adapter.py loads them at the next rebuild.
            A collection (no table) is expanded into its child datasets found in its metadata.
  Zenodo / figshare
            every file of the record to $DATA/raw/repositories/<repository>_<id>/ (no loading: a loader is still to be written).
Writes hpc/out/candidates_fetch.csv (one line per item and file, with its status). Re-running skips what is already on disk.
"""
import csv
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "hpc"))
import fetch_pdfs  # noqa: E402  (polite get, pdf_from, unpaywall, the user agent)

RAW_PANGAEA = PSDB / "harvest_databases" / "raw" / "pangaea"
PDF_DIR = DATA / "pdf" / f"candidates_{os.environ.get('CAND_DATE', f'{date.today():%Y%m%d}')}"
REPO_DIR = DATA / "raw" / "repositories"
DOC_LIST = PSDB / "hpc" / "extract_doc_lists" / "candidates.csv"
DOC_FIELDS = ["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution",
              "specialty"]
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"
MAX_FILE = 500_000_000


def log(w, **kv):
    w.writerow(kv)
    print(" | ".join(f"{k}={v}" for k, v in kv.items())[:300], flush=True)


def pangaea_xml(pid):
    fetch_pdfs.polite(ES)
    r = requests.post(ES, json={"query": {"ids": {"values": [str(pid)]}}}, headers=fetch_pdfs.UA, timeout=60)
    hits = r.json().get("hits", {}).get("hits", [])
    return hits[0]["_source"].get("xml", "") if hits else ""


def pangaea(pid, w, depth=0):
    d = RAW_PANGAEA / str(pid)
    if (d / "data.tab").exists():
        log(w, kind="pangaea", id=pid, status="already_on_disk")
        return
    d.mkdir(parents=True, exist_ok=True)
    xml = pangaea_xml(pid)
    if xml:
        (d / "metainfo_es.xml").write_text(xml, encoding="utf-8")
    r = fetch_pdfs.get(f"https://doi.pangaea.de/10.1594/PANGAEA.{pid}?format=textfile")
    if r.status_code == 200 and r.text.lstrip().startswith("/* DATA DESCRIPTION:") and "*/" in r.text:
        (d / "data.tab").write_text(r.text, encoding="utf-8")
        log(w, kind="pangaea", id=pid, status="ok", bytes=len(r.content))
        return
    # a collection or a login-only dataset: children from the metadata, else from the landing page (the index xml of a
    # collection does not list its children; the landing page does)
    kids = sorted({k for k in re.findall(r"PANGAEA\.(\d{5,7})", xml) if k != str(pid)})
    if not kids:
        page = fetch_pdfs.get(f"https://doi.pangaea.de/10.1594/PANGAEA.{pid}")
        if page.status_code == 200:
            kids = sorted({k for k in re.findall(r"PANGAEA\.(\d{5,7})", page.text) if k != str(pid)})
    if not xml and r.status_code != 200:
        log(w, kind="pangaea", id=pid, status=f"http_{r.status_code}")
        return
    log(w, kind="pangaea", id=pid, status=f"no table (collection or restricted); {len(kids)} linked datasets")
    if depth == 0:
        for k in kids:
            pangaea(k, w, depth=1)
    if not (d / "data.tab").exists() and not any(d.iterdir()):
        d.rmdir()


def zenodo(rec, w):
    j = fetch_pdfs.get(f"https://zenodo.org/api/records/{rec}").json()
    out = REPO_DIR / f"zenodo_{rec}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "record.json").write_text(json.dumps(j, indent=1), encoding="utf-8")
    for f in j.get("files", []):
        name, size = f.get("key"), f.get("size", 0)
        link = (f.get("links") or {}).get("self")
        dest = out / name
        if dest.exists():
            log(w, kind="zenodo", id=rec, file=name, status="already_on_disk")
        elif size > MAX_FILE:
            log(w, kind="zenodo", id=rec, file=name, status=f"too_big {size}")
        else:
            r = fetch_pdfs.get(link)
            dest.write_bytes(r.content)
            log(w, kind="zenodo", id=rec, file=name, status="ok" if r.status_code == 200 else f"http_{r.status_code}",
                bytes=len(r.content))


def figshare(art, w):
    j = fetch_pdfs.get(f"https://api.figshare.com/v2/articles/{art}").json()
    out = REPO_DIR / f"figshare_{art}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "record.json").write_text(json.dumps(j, indent=1), encoding="utf-8")
    for f in j.get("files", []):
        dest = out / f["name"]
        if dest.exists():
            log(w, kind="figshare", id=art, file=f["name"], status="already_on_disk")
        elif f.get("size", 0) > MAX_FILE:
            log(w, kind="figshare", id=art, file=f["name"], status=f"too_big {f.get('size')}")
        else:
            r = fetch_pdfs.get(f["download_url"])
            dest.write_bytes(r.content)
            log(w, kind="figshare", id=art, file=f["name"], status="ok" if r.status_code == 200 else f"http_{r.status_code}",
                bytes=len(r.content))


def main():
    rows = list(csv.DictReader(open(PSDB / "hpc" / "out" / "candidates.csv", encoding="utf-8")))
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    docs = {}
    if DOC_LIST.exists():
        docs = {r["doc_id"]: r for r in csv.DictReader(open(DOC_LIST, encoding="utf-8"))}
    with open(PSDB / "hpc" / "out" / "candidates_fetch.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["kind", "id", "file", "status", "bytes", "url"], extrasaction="ignore")
        w.writeheader()
        for r in rows:
            doi = r["doi"]
            try:
                if r["kind"] == "dataset":
                    m = re.match(r"10\.1594/pangaea\.(\d+)", doi, re.I)
                    if m:
                        pangaea(m.group(1), w)
                    elif doi.lower().startswith("10.5281/zenodo."):
                        zenodo(doi.split(".")[-1], w)
                    elif doi.lower().startswith("10.6084/m9.figshare."):
                        figshare(re.sub(r"\D.*$", "", doi.split("figshare.")[-1]), w)
                    else:
                        log(w, kind="dataset", id=doi, status="no fetcher for this repository (TPDC/NCDC: by login or application)")
                    continue
                lit = r["save_as"].removesuffix(".pdf")
                dest = PDF_DIR / f"{lit}.pdf"
                if not dest.exists() and not (DATA / "pdf" / "lit" / f"{lit}.pdf").exists():
                    cands = [u for u in (r["url_given"],) if u]
                    if doi:
                        cands += fetch_pdfs.unpaywall(doi) + [f"https://doi.org/{doi}"]
                    status, used = "no_url", ""
                    for u in dict.fromkeys(cands):
                        content, info = fetch_pdfs.pdf_from(u)
                        if content:
                            dest.write_bytes(content)
                            status, used = "ok", info
                            break
                        status = info
                    log(w, kind="paper", id=lit, status=status, url=used or " | ".join(cands)[:300],
                        bytes=dest.stat().st_size if dest.exists() else "")
                else:
                    log(w, kind="paper", id=lit, status="already_on_disk")
                if dest.exists() or (DATA / "pdf" / "lit" / f"{lit}.pdf").exists():
                    docs[f"lit:{lit}"] = {"doc_id": f"lit:{lit}", "corpus": "lit", "inventory_id": lit, "doi": doi,
                                          "title": r["title"], "authors": "", "year": r["year"], "journal": r.get("venue", ""),
                                          "language": "", "doctype": "article", "institution": "", "specialty": "candidates"}
            except Exception as e:                       # one bad item does not stop the run
                log(w, kind=r["kind"], id=doi or r["save_as"], status=f"error:{type(e).__name__}: {str(e)[:120]}")
            time.sleep(0.2)
    with open(DOC_LIST, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=DOC_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(docs.values())
    print(f"doc list: {len(docs)} documents in {DOC_LIST}")


if __name__ == "__main__":
    main()
