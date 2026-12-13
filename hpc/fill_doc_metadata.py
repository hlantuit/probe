"""Bibliographic data for the literature sources the loader built without them ('Unknown author (n.d.) Untitled.', 60 sources on
2026-10-27: 52 GSC open files, 5 CRREL reports, 3 papers). With a DOI, the record comes from doi.org (CSL JSON, content negotiation);
without one, from the PDF's own metadata and first page (printed for review, written only when --accept-pdf is given).
Writes hpc/extract_doc_lists/metadata_fill_2026-10-27.csv (doc_id, corpus, doi, title, authors, year, journal, doctype, language,
basis), which load_doc_rows reads on every rebuild, and, with --apply, the citation of the sources in the live database.
  $PY hpc/fill_doc_metadata.py [--apply] [--accept-pdf]
"""
import argparse
import csv
import json
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hpc"))
from extract_tables_load import citation_of  # noqa: E402

OUT = ROOT / "hpc" / "extract_doc_lists" / "metadata_fill_2026-10-27.csv"
UA = "PROBE-metadata/1.0 (AWI permafrost database; bibliographic lookup)"
TYPE = {"report": "report", "journal-article": "article", "book-chapter": "book-chapter", "dataset": "report", "book": "book",
        "thesis": "thesis", "dissertation": "thesis", "proceedings-article": "proceedings-article"}


def csl(doi):
    req = urllib.request.Request(f"https://doi.org/{doi}", headers={"Accept": "application/vnd.citationstyles.csl+json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def from_csl(j):
    au = []
    for a in j.get("author") or []:
        if a.get("family"):
            au.append(f"{a['family']}, {a.get('given', '')}".strip(", "))
        elif a.get("literal") or a.get("name"):
            au.append(a.get("literal") or a.get("name"))
    if not au:
        au = [p.get("literal") or p.get("name") for p in (j.get("publisher-person") or []) if isinstance(p, dict)]
    y = None
    for k in ("issued", "published-print", "published-online", "created"):
        dp = (j.get(k) or {}).get("date-parts") or [[None]]
        if dp and dp[0] and dp[0][0]:
            y = dp[0][0]
            break
    title = j.get("title") or ""
    title = title[0] if isinstance(title, list) and title else title
    cont = j.get("container-title") or j.get("publisher") or ""
    cont = cont[0] if isinstance(cont, list) and cont else cont
    num = j.get("number") or ""
    if num and "open file" not in str(cont).lower() and str(j.get("publisher", "")).lower().startswith("natural resources canada"):
        cont = f"{cont}, {num}".strip(", ")
    return {"title": re.sub(r"\s+", " ", str(title)).strip(), "authors": "; ".join(a for a in au if a), "year": y or "",
            "journal": str(cont), "doctype": TYPE.get(j.get("type", ""), j.get("type", "")), "language": j.get("language", "")}


def from_pdf(path):
    info = subprocess.run(["pdfinfo", path], capture_output=True, text=True).stdout
    first = subprocess.run(["pdftotext", "-q", "-l", "2", "-layout", path, "-"], capture_output=True, text=True).stdout
    meta = {k.strip(): v.strip() for k, v in (ln.split(":", 1) for ln in info.splitlines() if ":" in ln)}
    return meta, "\n".join(ln for ln in first.splitlines() if ln.strip())[:1500]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "db" / "psdb.gpkg"))
    ap.add_argument("--apply", action="store_true", help="also rewrite the citation of these sources in the database")
    ap.add_argument("--accept-pdf", default="", help="json file {source_id: {title, authors, year, journal}} reviewed from the PDFs")
    a = ap.parse_args()
    c = sqlite3.connect(a.db, timeout=600)
    rows = c.execute("SELECT source_id, doi, local_copy FROM source WHERE citation LIKE 'Unknown author%'").fetchall()
    reviewed = json.loads(Path(a.accept_pdf).read_text(encoding="utf-8")) if a.accept_pdf else {}
    out, todo = [], []
    for sid, doi, local in rows:
        p = Path((local or "").replace("$DATA", "/path/to/psdb_data"))
        corpus, stem = p.parent.name, p.stem
        rec = {"doc_id": f"{corpus}:{stem}", "corpus": corpus, "doi": doi or "", "source_id": sid}
        if doi:
            try:
                rec.update(from_csl(csl(doi)), basis=f"doi.org CSL JSON for {doi}")
            except Exception as e:
                rec.update(basis=f"doi.org lookup failed: {type(e).__name__}")
            time.sleep(1.0)
        elif sid in reviewed and reviewed[sid].get("doi") and not reviewed[sid].get("title"):
            d = reviewed[sid]["doi"]                    # a DOI printed in the document (for an Elsevier copy: matched by pattern, not read)
            try:
                rec.update(from_csl(csl(d)), doi=d, basis=f"doi.org CSL JSON for {d}, the DOI printed in the document")
            except Exception as e:
                rec.update(reviewed[sid].get("_fb") or {}, doi=d,
                           basis=f"title page (doi.org lookup of {d} failed: {type(e).__name__})")
            time.sleep(1.0)
        elif sid in reviewed:
            rec.update(reviewed[sid], basis=reviewed[sid].get("basis") or "PDF title page, read and checked")
        else:
            meta, first = from_pdf(str(p))
            todo.append(sid)
            print(f"=== {sid} ({p.name})\n  pdfinfo: Title={meta.get('Title')!r} Author={meta.get('Author')!r} Created={meta.get('CreationDate')!r}\n{first}\n")
            continue
        out.append(rec)
    fields = ["doc_id", "corpus", "doi", "title", "authors", "year", "journal", "doctype", "language", "basis", "source_id"]
    good = [r for r in out if r.get("title")]
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader(); w.writerows(good)
    print(f"{len(good)} records written to {OUT.name}; {len(out) - len(good)} lookups without a title; {len(todo)} PDFs to review")
    for r in out:
        if not r.get("title"):
            print("  no title:", r["source_id"], r.get("basis"))
    if a.apply:
        n = 0
        for r in good:
            cit = citation_of(r)
            c.execute("UPDATE source SET citation = ?, year = COALESCE(year, ?) WHERE source_id = ?",
                      (cit, int(r["year"]) if str(r.get("year")).isdigit() else None, r["source_id"]))
            n += 1
        c.commit()
        print(f"citations updated in the database: {n}")
    for r in good[:6]:
        print("  ", citation_of(r)[:200])


if __name__ == "__main__":
    main()
