"""Russian OCR for scanned PDFs with Tesseract (CPU, no GPU), plus a quality test on chosen pages.

Why Tesseract and not a vision-language model: nothing to download but one conda package and the Russian language data, it needs no
GPU (2-9 s per page and core, measured on the WebAssembly build of the same engine, so a 32-core job does roughly 4-15 pages per
second), it never invents text (its errors are wrong characters, not made-up rows), and the text is only needed to SCREEN documents
(table captions, sample words, numbers). A VLM is the later tool for the few pages whose tables are to be extracted (step 6 of
HPC_PLAN.md).  Quality measured on three scans (2026-10-13, tessdata_best-class models, 300 dpi, rus+eng): clean modern scans
CER 0.4-0.9 %, WER 2.7-4.9 %, all numbers exact; a 1932 book table 96 % of the digit strings but only 55 % with the decimal mark
(small printed points are lost), so numbers from old scans must be checked against the page before they are loaded.
Setup: sbatch hpc/jobs/setup_ocr.sbatch  (conda-forge tesseract + tessdata_best rus/eng, once). Run: sbatch hpc/jobs/ocr_ru.sbatch --mode all

Modes (the text files are $DATA/text/ru/<id>.txt, pages separated by form feeds exactly like hpc/extract_text.py)
  --mode scans  documents listed in hpc/out/needs_ocr_ru.csv (extract_text.py found no text layer): every page is OCRed and the .txt written.
  --mode mixed  documents that HAVE a .txt but contain image-only pages (a thesis whose appendices were pasted in as scans: msu_2469 has
                60 of 394 pages like that), scans pasted under their own header (25-200 characters of text, a picture over 35 % of the page, not
                a 'Рис.' caption: OCR text is APPENDED), or pages with a garbled text layer (private-use glyphs, cp1251 read as Latin-1): only those
                pages are OCRed and patched into the .txt. Blank pages (no text, no picture) and figure pages are left alone.
  --mode all    both.
Resumable: hpc/out/ocr_ru_manifest.csv has one row per finished document (pages OCRed, characters, mean word confidence, seconds).
Test:   python hpc/ocr_ru.py --test a.pdf:340@0,0,1,0.69 b.pdf:100 --ref ref_a.txt textlayer --numbers - nums_b.txt
        (PDF:PAGE with a 1-based page, optional @x0,y0,x1,y1 = clip as fractions of the page)
        prints and writes hpc/out/ocr_ru_test.json: characters, words, mean confidence, seconds, character error rate and word error rate
        against the reference (a typed transcription, or 'textlayer' = the PDF's own text for born-digital pages), and the share of the
        reference's numbers that the OCR text contains exactly (the number that matters for tables).
Needs the tesseract binary on PATH (setup_ocr.sbatch adds $DATA/envs/ocr/bin) and TESSDATA_PREFIX or --tessdata with rus.traineddata.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ru_common as C  # noqa: E402

PSDB = Path(os.environ.get("PSDB") or C.ROOT)
DATA = Path(os.environ.get("DATA") or (C.ROOT / "_local_data"))
OUT = PSDB / "hpc" / "out"
MANIFEST_COLS = ["id", "mode", "pages", "pages_ocr", "pages_replaced", "chars", "mean_conf", "seconds", "engine", "utc", "note"]
CYR = re.compile(r"[А-Яа-яЁё]")
LAT = re.compile(r"[A-Za-z]")


# ---------------------------------------------------------------------------------------------- page triage
def garbled(text):
    """True when a text layer is not Russian/English text: private-use or replacement characters, or many letters that are neither
    Cyrillic nor ASCII Latin (the signature of cp1251 text decoded as Latin-1)."""
    t = text.strip()
    if len(t) < 150:
        return False
    letters = [c for c in t if c.isalpha()]
    odd = sum(1 for c in t if "" <= c <= "" or c == "�")
    if len(letters) + odd < 80:
        return False
    good = sum(1 for c in letters if CYR.match(c) or LAT.match(c))
    greek = sum(1 for c in letters if "Ͱ" <= c <= "Ͽ")             # δ18O, α, β are normal in this literature
    bad = odd + (len(letters) - good - greek)
    # a page of equations has a few private-use glyphs among normal words (msu_2469 pp. 112-119): not garbled;
    # a font whose letters map to private-use or Latin-1 code points has most of its letters in 'bad'
    return bad / max(good + bad, 1) > 0.35


FIG_CAPTION = re.compile(r"^\s*\d{0,4}\s*(рис\b|рис\.|рисунок|fig\b|fig\.|figure)", re.I)


def triage(doc, page_texts):
    """-> (image_only, image_heavy, garbled): 0-based page indexes.
    image_only  = under 25 characters of text AND a picture over 15 % of the page (a scan; blank pages are left alone);
    image_heavy = 25-200 characters (a header or caption) AND a picture over 35 % of the page AND not a figure caption ('Рис. 4.2'):
                  a scan pasted under its own header, e.g. an appendix page; its OCR text is APPENDED to the text layer;
    garbled     = a text layer that is not Russian/English text."""
    img, heavy, bad = [], [], []
    for i, txt in enumerate(page_texts):
        if i >= len(doc):
            break
        t = txt.strip()
        if len(t) < 200 and not (len(t) >= 25 and FIG_CAPTION.search(t)):
            p = doc[i]
            area = p.rect.width * p.rect.height
            cover = sum((b[2] - b[0]) * (b[3] - b[1]) for b in (x["bbox"] for x in p.get_image_info())) / max(area, 1)
            if len(t) < 25 and cover > 0.15:
                img.append(i)
            elif 25 <= len(t) and cover > 0.35:
                heavy.append(i)
        elif garbled(txt):
            bad.append(i)
    return img, heavy, bad


# ------------------------------------------------------------------------------------------------ OCR core
def tesseract_page(png, lang, tessdata, cmd, psm):
    """-> (text, mean_conf, n_words). One page image in, plain text out; mean_conf from the TSV of the same pass."""
    with tempfile.TemporaryDirectory() as td:
        img, base = Path(td) / "p.png", Path(td) / "o"
        img.write_bytes(png)
        args = [cmd, str(img), str(base), "-l", lang, "--oem", "1", "--psm", str(psm), "-c", "preserve_interword_spaces=1",
                "-c", "tessedit_create_txt=1", "-c", "tessedit_create_tsv=1"]
        if tessdata:
            args[3:3] = ["--tessdata-dir", str(tessdata)]          # inserted in front of '-l'
        env = dict(os.environ, OMP_THREAD_LIMIT="1")
        r = subprocess.run(args, env=env, capture_output=True, timeout=600)
        if r.returncode != 0 or not (Path(td) / "o.txt").exists():
            raise RuntimeError(f"tesseract failed ({r.returncode}): {r.stderr.decode('utf-8', 'replace')[:200]}")
        text = (Path(td) / "o.txt").read_text(encoding="utf-8", errors="replace")
        confs = []
        tsv = Path(td) / "o.tsv"
        if tsv.exists():
            for line in tsv.read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
                f = line.split("\t")
                if len(f) >= 12 and f[0] == "5" and f[11].strip():
                    try:
                        c = float(f[10])
                    except ValueError:
                        continue
                    if c >= 0:
                        confs.append(c)
        return text.replace("\r", "").rstrip(), (sum(confs) / len(confs) if confs else 0.0), len(confs)


def render(page, dpi, clip=None):
    """Grey PNG of a page. clip = (x0, y0, x1, y1) as fractions of the page, or None."""
    import pymupdf
    rect = None
    if clip:
        r = page.rect
        rect = pymupdf.Rect(r.x0 + clip[0] * r.width, r.y0 + clip[1] * r.height, r.x0 + clip[2] * r.width, r.y0 + clip[3] * r.height)
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False, clip=rect)
    return pix.tobytes("png")


def work(task):
    """task = (doc_id, pdf, [page indexes], opts) -> (doc_id, [(index, text, conf, words, seconds)])"""
    import pymupdf
    doc_id, pdf, pages, o = task
    out = []
    try:
        doc = pymupdf.open(pdf)
    except Exception as e:                                    # noqa: BLE001
        return doc_id, [(i, "", 0.0, 0, 0.0, f"open:{type(e).__name__}") for i in pages]
    for i in pages:
        t0 = time.time()
        try:
            text, conf, n = tesseract_page(render(doc[i], o["dpi"]), o["lang"], o["tessdata"], o["cmd"], o["psm"])
            out.append((i, text, conf, n, time.time() - t0, ""))
        except Exception as e:                                # noqa: BLE001
            out.append((i, "", 0.0, 0, time.time() - t0, f"{type(e).__name__}:{str(e)[:80]}"))
    return doc_id, out


def chunks(seq, n):
    for k in range(0, len(seq), n):
        yield seq[k:k + n]


# ------------------------------------------------------------------------------------------------ quality
def edit_distance(a, b):
    try:
        from rapidfuzz.distance import Levenshtein
        return Levenshtein.distance(a, b)
    except ImportError:
        pass
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def numbers_of(s):
    """Numeric tokens with the decimal comma folded to a point (Soviet tables print 3,89 where the OCR may give 3.89)."""
    return [x.replace(",", ".") for x in re.findall(r"\d+(?:[.,]\d+)?", s)]


def quality(ocr, ref, nums_ref=None):
    """Character error rate (white space ignored) and word error rate (case-folded) against a text reference, and the recall of the
    reference's numbers (the numbers of `ref`, or the list `nums_ref` when a table is checked against typed numbers only).
    ref None -> only the numbers are scored."""
    out = {}
    if ref is not None:
        a, b = re.sub(r"\s+", "", ocr), re.sub(r"\s+", "", ref)
        wa, wb = C.fold(ocr).split(), C.fold(ref).split()
        out.update({"cer": round(edit_distance(a, b) / max(len(b), 1), 4), "wer": round(edit_distance(wa, wb) / max(len(wb), 1), 4),
                    "ref_chars": len(b), "ref_words": len(wb)})
    ref_nums = collections.Counter(nums_ref if nums_ref is not None else numbers_of(ref or ""))
    got = collections.Counter(numbers_of(ocr))
    hit = sum(min(n, got.get(k, 0)) for k, n in ref_nums.items())
    digits = collections.Counter(x.replace(".", "") for x in ref_nums.elements())
    got_d = collections.Counter(x.replace(".", "") for x in got.elements())
    hit_d = sum(min(n, got_d.get(k, 0)) for k, n in digits.items())
    out.update({"numbers_in_ref": sum(ref_nums.values()), "numbers_found_exactly": hit,
                "numbers_recall": round(hit / max(sum(ref_nums.values()), 1), 4),
                "digit_strings_recall_ignoring_decimal_mark": round(hit_d / max(sum(digits.values()), 1), 4)})
    return out


def run_test(specs, refs, nums, o):
    import pymupdf
    results = []
    for k, spec in enumerate(specs):
        spec_page, _, clip_s = spec.partition("@")                 # PDF:PAGE or PDF:PAGE@x0,y0,x1,y1 (fractions of the page)
        pdf, pg = spec_page.rsplit(":", 1)
        clip = tuple(float(x) for x in clip_s.split(",")) if clip_s else None
        doc = pymupdf.open(pdf)
        page = doc[int(pg) - 1]
        t0 = time.time()
        text, conf, n = tesseract_page(render(page, o["dpi"], clip), o["lang"], o["tessdata"], o["cmd"], o["psm"])
        sec = time.time() - t0
        res = {"page": spec, "dpi": o["dpi"], "lang": o["lang"], "chars": len(text), "words": n, "mean_word_conf": round(conf, 1), "seconds": round(sec, 1)}
        ref = refs[k] if k < len(refs) else "-"
        ref_text = None
        if ref == "textlayer":
            ref_text, res["reference"] = page.get_text(clip=None if not clip else pymupdf.Rect(
                page.rect.x0 + clip[0] * page.rect.width, page.rect.y0 + clip[1] * page.rect.height,
                page.rect.x0 + clip[2] * page.rect.width, page.rect.y0 + clip[3] * page.rect.height)), "PDF text layer (born-digital page)"
        elif ref != "-":
            ref_text, res["reference"] = Path(ref).read_text(encoding="utf-8"), f"typed transcription {Path(ref).name}"
        nlist = None
        if k < len(nums) and nums[k] != "-":
            nlist = numbers_of(Path(nums[k]).read_text(encoding="utf-8"))
            res["numbers_reference"] = Path(nums[k]).name
        if ref_text is not None or nlist is not None:
            res.update(quality(text, ref_text, nlist))
        res["text_head"] = text[:300]
        results.append(res)
        print(json.dumps({x: y for x, y in res.items() if x != "text_head"}, ensure_ascii=False))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "ocr_ru_test.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


# ----------------------------------------------------------------------------------------------- main run
def read_needs(path):
    if not Path(path).exists():
        return []
    return [r["doc_id"] for r in C.read_csv(path) if r.get("reason") in ("no_text_layer",)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["scans", "mixed", "all"], default="all")
    ap.add_argument("--pdf-dir", default=str(DATA / "pdf" / "ru"))
    ap.add_argument("--text-dir", default=str(DATA / "text" / "ru"))
    ap.add_argument("--needs", default=str(OUT / "needs_ocr_ru.csv"))
    ap.add_argument("--manifest", default=str(OUT / "ocr_ru_manifest.csv"))
    ap.add_argument("--procs", type=int, default=int(os.environ.get("SLURM_CPUS_PER_TASK", "8")))
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--lang", default="rus+eng")
    ap.add_argument("--psm", type=int, default=3, help="tesseract page segmentation mode (3 = automatic)")
    ap.add_argument("--tessdata", default=os.environ.get("TESSDATA_PREFIX", ""))
    ap.add_argument("--tesseract-cmd", default="tesseract")
    ap.add_argument("--chunk", type=int, default=8, help="pages per task")
    ap.add_argument("--limit", type=int, default=0, help="at most N documents (tests)")
    ap.add_argument("--ids", default="", help="comma list of document ids (tests)")
    ap.add_argument("--max-pages", type=int, default=2000, help="skip documents with more pages than this (recorded)")
    ap.add_argument("--dry-run", action="store_true", help="list what would be OCRed, run nothing")
    ap.add_argument("--test", nargs="+", metavar="PDF:PAGE", help="quality test on these pages (1-based), see the module doc")
    ap.add_argument("--ref", nargs="*", default=[], help="reference per test page: a text file, 'textlayer', or '-'")
    ap.add_argument("--numbers", nargs="*", default=[], help="numbers reference per test page: a text file or '-'")
    args = ap.parse_args()
    opts = {"dpi": args.dpi, "lang": args.lang, "tessdata": args.tessdata, "cmd": args.tesseract_cmd, "psm": args.psm}
    if not args.dry_run and shutil.which(args.tesseract_cmd) is None:
        sys.exit(f"{args.tesseract_cmd} not found on PATH: run hpc/jobs/setup_ocr.sbatch and put $DATA/envs/ocr/bin first on PATH")
    if args.test:
        run_test(args.test, args.ref, args.numbers, opts)
        return
    import pymupdf
    pdfdir, txtdir = Path(args.pdf_dir), Path(args.text_dir)
    txtdir.mkdir(parents=True, exist_ok=True)
    mpath = Path(args.manifest)
    mpath.parent.mkdir(parents=True, exist_ok=True)
    done = {r["id"] for r in C.read_csv(mpath)} if mpath.exists() else set()
    want = set(args.ids.split(",")) if args.ids else None
    jobs = []                                                 # (id, pdf path, mode, [page indexes], n_pages, existing page texts or None)
    if args.mode in ("scans", "all"):
        for rid in read_needs(args.needs):
            if rid in done or (want and rid not in want) or not (pdfdir / f"{rid}.pdf").exists():
                continue
            pdf = pdfdir / f"{rid}.pdf"
            try:
                n = len(pymupdf.open(pdf))
            except Exception:                                 # noqa: BLE001
                continue
            if n <= args.max_pages:
                jobs.append((rid, pdf, "scans", list(range(n)), n, None, {}))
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
            img, heavy, bad = triage(doc, pages)
            if img or heavy or bad:
                kinds = {**{i: "append" for i in heavy}, **{i: "replace" for i in img}, **{i: "garbled" for i in bad}}
                jobs.append((rid, pdf, "mixed", sorted(kinds), len(doc), pages, kinds))
    if args.limit:
        jobs = jobs[:args.limit]
    total_pages = sum(len(j[3]) for j in jobs)
    print(f"{len(jobs)} documents, {total_pages} pages to OCR ({sum(1 for j in jobs if j[2] == 'scans')} scans, "
          f"{sum(1 for j in jobs if j[2] == 'mixed')} mixed) with {args.procs} processes", flush=True)
    if args.dry_run or not jobs:
        for j in jobs[:30]:
            print(" ", j[0], j[2], f"{len(j[3])}/{j[4]} pages")
        return
    tasks = [(j[0], str(j[1]), chunk, opts) for j in jobs for chunk in chunks(j[3], args.chunk)]
    state = {j[0]: {"job": j, "got": {}, "t0": time.time(), "left": len(j[3])} for j in jobs}
    new = not mpath.exists()
    t_start, done_pages, fail = time.time(), 0, collections.Counter()
    with open(mpath, "a", newline="", encoding="utf-8") as mf, mp.Pool(args.procs) as pool:
        w = csv.DictWriter(mf, fieldnames=MANIFEST_COLS, extrasaction="ignore", lineterminator="\n")
        if new:
            w.writeheader()
        for doc_id, res in pool.imap_unordered(work, tasks):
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
                replaced = 0
            else:
                texts = list(old) + [""] * (npages - len(old))
                replaced = 0
                for i in pages_idx:
                    new_text = st["got"][i][0]
                    if not new_text.strip():
                        continue
                    if kinds[i] == "append":                       # header / caption stays, the scan's text follows it
                        texts[i] = texts[i].rstrip() + "\n" + new_text
                        replaced += 1
                    elif len(texts[i].strip()) < 25 or not garbled(new_text):
                        texts[i] = new_text
                        replaced += 1
            tmp = txtdir / f"{rid}.txt.part"                     # written whole, then renamed: a killed job never leaves half a text
            tmp.write_text("\f".join(texts), encoding="utf-8")
            tmp.replace(txtdir / f"{rid}.txt")
            confs = [(st["got"][i][1], st["got"][i][2]) for i in pages_idx if st["got"][i][2]]
            mean = sum(c * n for c, n in confs) / max(sum(n for _, n in confs), 1)
            nerr = sum(1 for i in pages_idx if st["got"][i][4])
            w.writerow({"id": rid, "mode": mode, "pages": npages, "pages_ocr": len(pages_idx), "pages_replaced": replaced if mode == "mixed" else len(pages_idx),
                        "chars": sum(len(t) for t in texts), "mean_conf": round(mean, 1), "seconds": round(time.time() - st["t0"], 1),
                        "engine": f"tesseract {args.lang} oem1 psm{args.psm} {args.dpi}dpi", "utc": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                        "note": f"{nerr} pages failed" if nerr else ""})
            mf.flush()
            print(f"{rid} {mode} {len(pages_idx)} pages, mean conf {mean:.0f}; {done_pages}/{total_pages} pages, {time.time() - t_start:.0f} s", flush=True)
    summary = {"finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "documents": len(jobs), "pages": total_pages, "seconds": round(time.time() - t_start),
               "failed_pages": dict(fail), "mode": args.mode, "engine": f"tesseract {args.lang}"}
    (OUT / "summary_ocr_ru.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
