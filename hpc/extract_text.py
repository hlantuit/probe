"""Extract text from every downloaded PDF of one corpus ($DATA/pdf/<corpus>/*.pdf -> $DATA/text/<corpus>/<id>.txt).

Default corpus 'lit' (the literature PDFs: unchanged behaviour, files needs_ocr.csv and summary_extract_text.json).
  python hpc/extract_text.py                  literature, as before
  python hpc/extract_text.py --corpus bzpm    AWI report series: $DATA/pdf/bzpm -> $DATA/text/bzpm; the lists go to
                                              needs_ocr_bzpm.csv / summary_extract_text_bzpm.json so that the 'lit' lists are kept
  --src DIR / --dst DIR override the folders.
Pages are separated by form feeds so later steps can cite page numbers. A PDF whose text layer is (almost)
empty is listed in $PSDB/hpc/out/needs_ocr*.csv instead (scanned; OCR is a later GPU step). Resumable.
"""
import argparse
import csv
import json
import os
import time
from pathlib import Path

import pymupdf

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
OUT = Path(os.environ.get("PSDB_OUT") or (PSDB / "hpc" / "out"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", default="lit", help="folder name under $DATA/pdf and $DATA/text (default lit)")
    ap.add_argument("--src", default="", help="PDF folder (default $DATA/pdf/<corpus>)")
    ap.add_argument("--dst", default="", help="text folder (default $DATA/text/<corpus>)")
    args = ap.parse_args()
    SRC = Path(args.src) if args.src else DATA / "pdf" / args.corpus
    DST = Path(args.dst) if args.dst else DATA / "text" / args.corpus
    SUFFIX = "" if args.corpus == "lit" else "_" + args.corpus      # keeps the literature lists untouched by other corpora
    DST.mkdir(parents=True, exist_ok=True)
    stats, ocr = {"done": 0, "skipped_existing": 0, "needs_ocr": 0, "unreadable": 0}, []
    for pdf in sorted(SRC.glob("*.pdf")):
        out = DST / (pdf.stem + ".txt")
        if out.exists():
            stats["skipped_existing"] += 1
            continue
        try:
            doc = pymupdf.open(pdf)
            pages = [p.get_text() for p in doc]
        except Exception as e:
            stats["unreadable"] += 1
            ocr.append([pdf.stem, "unreadable", type(e).__name__])
            continue
        chars = sum(len(t.strip()) for t in pages)
        if chars < 200 * max(len(pages), 1) * 0.1:   # under ~20 characters per page: a scan
            stats["needs_ocr"] += 1
            ocr.append([pdf.stem, "no_text_layer", len(pages)])
            continue
        out.write_text("\f".join(pages), encoding="utf-8")
        stats["done"] += 1
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / f"needs_ocr{SUFFIX}.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["doc_id", "reason", "detail"]] + ocr)
    stats["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (OUT / f"summary_extract_text{SUFFIX}.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
