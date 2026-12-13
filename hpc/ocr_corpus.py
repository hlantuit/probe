"""English OCR (Tesseract, CPU) for the scanned PDFs of one corpus of the GSC / CRREL harvest: $DATA/pdf/<corpus> -> $DATA/text/<corpus>/<id>.txt.

A thin wrapper around the engine of hpc/ocr_ru.py (which stays untouched; its page triage, rendering and Tesseract call are imported), with what that script fixes
to Russian made a parameter: corpus folders, language (default eng), the lists it reads and writes. It never overwrites the Russian files:
  reads    hpc/out/needs_ocr_<corpus>.csv       (written by hpc/extract_text.py --corpus <corpus>: PDFs without a text layer)
  writes   $DATA/text/<corpus>/<id>.txt         pages separated by form feeds, exactly like extract_text.py
           hpc/out/ocr_<corpus>_manifest.csv    one row per finished document (pages OCRed, characters, mean word confidence, seconds)
           hpc/out/summary_ocr_<corpus>.json
Modes: scans (documents listed in needs_ocr_<corpus>.csv: every page), mixed (documents that HAVE a text file but contain image-only pages, scans pasted under a
header, or a garbled text layer: only those pages are OCRed and patched in), all (both; the normal run). Resumable: documents with a manifest row are skipped.
Needs the tesseract binary on PATH and TESSDATA_PREFIX with eng.traineddata (hpc/jobs/setup_ocr.sbatch did this once; hpc/jobs/gsc_crrel_text.sbatch sets both).
  python hpc/ocr_corpus.py --corpus crrel --mode all [--procs 16] [--dpi 300] [--lang eng] [--limit N] [--ids a,b] [--dry-run]
Numbers read from OCR text of old scans can be wrong (decimal marks of small print are lost): a table taken from such a text must be checked against the page.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import multiprocessing as mp
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_ru as R  # noqa: E402  (tesseract_page, render, work, triage, garbled, chunks)

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
OUT = PSDB / "hpc" / "out"
MANIFEST_COLS = ["id", "mode", "pages", "pages_ocr", "pages_replaced", "chars", "mean_conf", "seconds", "engine", "utc", "note"]


def read_csv(path):
    if not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", required=True, help="gsc | crrel (any folder under $DATA/pdf)")
    ap.add_argument("--mode", choices=["scans", "mixed", "all"], default="all")
    ap.add_argument("--procs", type=int, default=int(os.environ.get("SLURM_CPUS_PER_TASK", "8")))
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--lang", default="eng")
    ap.add_argument("--psm", type=int, default=3)
    ap.add_argument("--tessdata", default=os.environ.get("TESSDATA_PREFIX", ""))
    ap.add_argument("--tesseract-cmd", default="tesseract")
    ap.add_argument("--chunk", type=int, default=8, help="pages per task")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--max-pages", type=int, default=2000)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    corpus = args.corpus
    opts = {"dpi": args.dpi, "lang": args.lang, "tessdata": args.tessdata, "cmd": args.tesseract_cmd, "psm": args.psm}
    if not args.dry_run and shutil.which(args.tesseract_cmd) is None:
        sys.exit(f"{args.tesseract_cmd} not found on PATH (hpc/jobs/gsc_crrel_text.sbatch puts the OCR environment first on PATH)")
    import pymupdf
    pdfdir, txtdir = DATA / "pdf" / corpus, DATA / "text" / corpus
    txtdir.mkdir(parents=True, exist_ok=True)
    mpath = OUT / f"ocr_{corpus}_manifest.csv"
    done = {r["id"] for r in read_csv(mpath)}
    want = set(args.ids.split(",")) if args.ids else None
    jobs = []                                                 # (id, pdf, mode, [page indexes], n_pages, existing page texts or None, kinds)
    skipped_big = []
    if args.mode in ("scans", "all"):
        for r in read_csv(OUT / f"needs_ocr_{corpus}.csv"):
            rid = r["doc_id"]
            if r.get("reason") != "no_text_layer" or rid in done or (want and rid not in want) or not (pdfdir / f"{rid}.pdf").exists():
                continue
            try:
                n = len(pymupdf.open(pdfdir / f"{rid}.pdf"))
            except Exception:                                 # noqa: BLE001
                continue
            if n > args.max_pages:
                skipped_big.append((rid, n))
                continue
            jobs.append((rid, pdfdir / f"{rid}.pdf", "scans", list(range(n)), n, None, {}))
    if args.mode in ("mixed", "all"):
        for t in sorted(txtdir.glob("*.txt")):
            rid = t.stem
            pdf = pdfdir / f"{rid}.pdf"
            if rid in done or (want and rid not in want) or not pdf.exists() or any(j[0] == rid for j in jobs):
                continue
            pages = t.read_text(encoding="utf-8", errors="replace").split("\f")
            try:
                doc = pymupdf.open(pdf)
            except Exception:                                 # noqa: BLE001
                continue
            if len(doc) > args.max_pages or abs(len(doc) - len(pages)) > 1:
                continue
            img, heavy, bad = R.triage(doc, pages)
            if img or heavy or bad:
                kinds = {**{i: "append" for i in heavy}, **{i: "replace" for i in img}, **{i: "garbled" for i in bad}}
                jobs.append((rid, pdf, "mixed", sorted(kinds), len(doc), pages, kinds))
    if args.limit:
        jobs = jobs[:args.limit]
    total_pages = sum(len(j[3]) for j in jobs)
    print(f"{corpus}: {len(jobs)} documents, {total_pages} pages to OCR ({sum(1 for j in jobs if j[2] == 'scans')} scans, "
          f"{sum(1 for j in jobs if j[2] == 'mixed')} mixed), {len(skipped_big)} skipped as longer than {args.max_pages} pages; {args.procs} processes", flush=True)
    if args.dry_run or not jobs:
        for j in jobs[:30]:
            print(" ", j[0], j[2], f"{len(j[3])}/{j[4]} pages")
        return
    tasks = [(j[0], str(j[1]), chunk, opts) for j in jobs for chunk in R.chunks(j[3], args.chunk)]
    state = {j[0]: {"job": j, "got": {}, "t0": time.time(), "left": len(j[3])} for j in jobs}
    new = not mpath.exists()
    t_start, done_pages, fail = time.time(), 0, collections.Counter()
    with open(mpath, "a", newline="", encoding="utf-8") as mf, mp.Pool(args.procs) as pool:
        w = csv.DictWriter(mf, fieldnames=MANIFEST_COLS, extrasaction="ignore", lineterminator="\n")
        if new:
            w.writeheader()
        for doc_id, res in pool.imap_unordered(R.work, tasks):
            st = state[doc_id]
            for i, text, conf, n, sec, err in res:
                st["got"][i] = (text, conf, n, sec, err)
                st["left"] -= 1
                done_pages += 1
                if err:
                    fail[err.split(":")[0]] += 1
            if st["left"] > 0:
                continue
            rid, pdf, mode, pages_idx, npages, old, kinds = st["job"]
            if mode == "scans":
                texts = [st["got"][i][0] if i in st["got"] else "" for i in range(npages)]
                replaced = len(pages_idx)
            else:
                texts = list(old) + [""] * (npages - len(old))
                replaced = 0
                for i in pages_idx:
                    new_text = st["got"][i][0]
                    if not new_text.strip():
                        continue
                    if kinds[i] == "append":
                        texts[i] = texts[i].rstrip() + "\n" + new_text
                        replaced += 1
                    elif len(texts[i].strip()) < 25 or not R.garbled(new_text):
                        texts[i] = new_text
                        replaced += 1
            tmp = txtdir / f"{rid}.txt.part"                     # written whole, then renamed: a killed job never leaves half a text
            tmp.write_text("\f".join(texts), encoding="utf-8")
            tmp.replace(txtdir / f"{rid}.txt")
            confs = [(st["got"][i][1], st["got"][i][2]) for i in pages_idx if st["got"][i][2]]
            mean = sum(c * n for c, n in confs) / max(sum(n for _, n in confs), 1)
            nerr = sum(1 for i in pages_idx if st["got"][i][4])
            w.writerow({"id": rid, "mode": mode, "pages": npages, "pages_ocr": len(pages_idx), "pages_replaced": replaced, "chars": sum(len(t) for t in texts),
                        "mean_conf": round(mean, 1), "seconds": round(time.time() - st["t0"], 1),
                        "engine": f"tesseract {args.lang} oem1 psm{args.psm} {args.dpi}dpi", "utc": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                        "note": f"{nerr} pages failed" if nerr else ""})
            mf.flush()
            print(f"{rid} {mode} {len(pages_idx)} pages, mean conf {mean:.0f}; {done_pages}/{total_pages} pages, {time.time() - t_start:.0f} s", flush=True)
    summary = {"corpus": corpus, "finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "documents": len(jobs), "pages": total_pages, "seconds": round(time.time() - t_start),
               "failed_pages": dict(fail), "mode": args.mode, "engine": f"tesseract {args.lang}", "skipped_too_many_pages": skipped_big}
    (OUT / f"summary_ocr_{corpus}.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
