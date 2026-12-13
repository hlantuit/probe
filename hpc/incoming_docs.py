"""Documents the authors drops in incoming/ that are not in the literature inventory: give them a literature id and a row in
hpc/extract_doc_lists/incoming.csv, so that the table extraction treats them like every other literature document.

Kept by hand: hpc/incoming_docs.csv (file, doi, title, authors, year, journal, language, doctype, institution, note).
The id follows harvest_literature/scripts/build_inventory.py iid(): 'LIT-' + sha1 of the DOI, or of 'T:' + title + year when
there is no DOI, so a document that later enters the inventory keeps the same id.
Run: python hpc/incoming_docs.py   -> writes the doc list and prints 'file -> doc_id' (the PDF goes to $DATA/pdf/lit/<doc_id>.pdf)
"""
import csv
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["doc_id", "corpus", "inventory_id", "doi", "title", "authors", "year", "journal", "language", "doctype", "institution", "specialty"]


def iid(doi, title, year):
    k = doi if doi else "T:" + str(title) + str(year)
    return "LIT-" + hashlib.sha1(k.lower().encode("utf-8")).hexdigest()[:10]


def main():
    rows = list(csv.DictReader(open(ROOT / "hpc" / "incoming_docs.csv", encoding="utf-8")))
    out = ROOT / "hpc" / "extract_doc_lists" / "incoming.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        for r in rows:
            doc = iid(r["doi"].strip().lower(), r["title"].strip(), r["year"].strip())
            w.writerow({"doc_id": f"lit:{doc}", "corpus": "lit", "inventory_id": doc, "doi": r["doi"].strip(), "title": r["title"].strip(),
                        "authors": r["authors"].strip(), "year": r["year"].strip(), "journal": r["journal"].strip(),
                        "language": r["language"].strip(), "doctype": r["doctype"].strip(), "institution": r["institution"].strip(),
                        "specialty": ""})
            print(f"{r['file']} -> {doc}")


if __name__ == "__main__":
    main()
