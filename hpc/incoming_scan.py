"""One line per PDF in incoming/ (the authors' drop folder): what it is and what it needs, without reading it.

For each PDF: pages, text (or a scan), DOI, a title guess, the literature id when the inventory already has it (by DOI, else
by title), the rows and samples it would unlock in unplaced_sites_review.csv, and how many coordinate-like strings
(degrees, decimal degrees, UTM) its text holds. New documents then get a row in hpc/incoming_docs.csv (hpc/incoming_docs.py).
Run with the PDFs as untrusted input:  python -E -P hpc/incoming_scan.py [incoming/*.pdf ...]
"""
import csv
import re
import sys
import unicodedata
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
DOI = re.compile(r"\b10\.\d{4,9}/[^\s\"<>,;)\]]+", re.I)
COORD = re.compile(r"\d{2,3}\s*[°º]\s*\d{1,2}(?:[.,]\d+)?\s*['′’]?\s*(?:\d{1,2}(?:[.,]\d+)?\s*[\"″”])?\s*[NSEW]|\b[4-8]\d\.\d{3,}\s*°?\s*[NS]?\b|UTM", re.I)


def norm_title(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)[:60]


def main():
    files = [Path(a) for a in sys.argv[1:]] or sorted((ROOT / "incoming").glob("*.pdf"))
    inv = list(csv.DictReader(open(ROOT / "harvest_literature" / "inventory.csv", encoding="utf-8")))
    by_doi = {(r.get("doi") or "").strip().lower(): r for r in inv if (r.get("doi") or "").strip()}
    by_title = {norm_title(r.get("title")): r for r in inv if len(norm_title(r.get("title"))) >= 25}
    review = list(csv.DictReader(open(ROOT / "outgoing" / "unplaced_sites_review.csv", encoding="utf-8-sig")))
    known = {r["file"] for r in csv.DictReader(open(ROOT / "hpc" / "incoming_docs.csv", encoding="utf-8"))}
    sys.stdout.reconfigure(encoding="utf-8")
    print("file | pages | text | doi | inventory id (how) | review rows / samples | coordinate strings | title guess")
    for f in files:
        try:
            doc = pymupdf.open(f)
        except Exception as e:                       # noqa: BLE001  an unreadable file is reported, not fatal
            print(f"{f.name} | unreadable: {type(e).__name__}")
            continue
        head = " ".join(doc[i].get_text() for i in range(min(3, doc.page_count)))
        full = "\n".join(p.get_text() for p in doc)
        m = DOI.search((doc.metadata or {}).get("subject", "") + " " + head)
        doi = m.group(0).rstrip(".").lower() if m else ""
        lines = [ln.strip() for ln in doc[0].get_text().splitlines() if len(ln.strip()) > 25][:12]
        meta_title = ((doc.metadata or {}).get("title") or "").strip()
        title = meta_title if len(meta_title) > 25 else (max(lines, key=len) if lines else "")
        hit, how = by_doi.get(doi), "doi"
        if not hit:
            for cand in [meta_title] + lines:
                hit = by_title.get(norm_title(cand))
                if hit:
                    how = "title"
                    break
        iid = hit.get("inventory_id") if hit else ""
        rows = [r for r in review if iid and iid in r["doc_id"]]
        waiting = sum(int(r["samples_waiting"] or 0) for r in rows)
        text = "scan" if len(full.strip()) < 200 * max(doc.page_count, 1) else f"{len(full) // 1000}k chars"
        status = f"{iid} ({how})" if iid else ("registered" if f.name in known else "NEW")
        print(f"{f.name} | {doc.page_count} | {text} | {doi or '-'} | {status} | {len(rows)} / {waiting} | {len(COORD.findall(full))} | {title[:90]}")


if __name__ == "__main__":
    main()
