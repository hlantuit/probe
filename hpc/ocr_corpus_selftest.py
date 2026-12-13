"""Self test of hpc/ocr_corpus.py on Albedo: builds a 2-page IMAGE-ONLY PDF (no text layer) from an English table of borehole data, runs the OCR wrapper on it
(corpus 'ocrtest', folders under $DATA/pdf|text/ocrtest, lists under a temporary PSDB_OUT) and compares the words and numbers of the OCR text with the original.
  sbatch -J psdb_ocr_selftest -A perm_ag_coas.perm_ag_coas -p smp --qos=30min -t 00:20:00 -c 4 --mem=4G -o /path/to/psdb_data/logs/%x_%j.out --wrap='source /path/to/psdb/hpc/common.sh; unset MAILTO; export PATH=/path/to/conda_envs/ocr/bin:$PATH TESSDATA_PREFIX=$DATA/models/tessdata; cd $PSDB; $PY hpc/ocr_corpus_selftest.py'
Prints OK / FAILED and the numbers; leaves nothing but $DATA/pdf/ocrtest and $DATA/text/ocrtest behind (removed at the end)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
TEXT = ("Borehole 87-3, Barrow, Alaska. Frozen silt with ice lenses 2.5 to 3.1 m. Moisture content 48.3 percent of dry weight at 1.20 m depth; "
        "ground temperature -4.6 C at 6.0 m. Sample 14 contained segregated ice 35 percent by volume, dry density 1.12 g/cm3.")


def main():
    pdfdir, txtdir = DATA / "pdf" / "ocrtest", DATA / "text" / "ocrtest"
    for d in (pdfdir, txtdir):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    out = Path(tempfile.mkdtemp(prefix="ocrtest_"))
    # a page with text -> picture -> a new PDF that holds only the picture
    src = pymupdf.open()
    page = src.new_page()
    page.insert_textbox(pymupdf.Rect(50, 60, 540, 400), TEXT, fontsize=13, fontname="helv")
    pix = page.get_pixmap(dpi=200)
    scan = pymupdf.open()
    for _ in range(2):
        p = scan.new_page(width=page.rect.width, height=page.rect.height)
        p.insert_image(p.rect, pixmap=pix)
    scan.save(pdfdir / "scan1.pdf")
    (out / "needs_ocr_ocrtest.csv").write_text("doc_id,reason,detail\nscan1,no_text_layer,2\n")
    env = dict(os.environ, PSDB=str(PSDB))
    # the wrapper reads $PSDB/hpc/out: point PSDB_OUT-free copy of the list to the real out dir under a unique corpus name
    real_out = PSDB / "hpc" / "out"
    shutil.copy(out / "needs_ocr_ocrtest.csv", real_out / "needs_ocr_ocrtest.csv")
    r = subprocess.run([sys.executable, str(PSDB / "hpc" / "ocr_corpus.py"), "--corpus", "ocrtest", "--mode", "scans", "--procs", "2"], env=env,
                       capture_output=True, text=True, timeout=900)
    print(r.stdout[-1500:], r.stderr[-800:])
    t = (txtdir / "scan1.txt").read_text(encoding="utf-8") if (txtdir / "scan1.txt").exists() else ""
    pages = t.split("\f")
    words = lambda s: re.findall(r"[A-Za-z]+", s.lower())
    nums = lambda s: re.findall(r"\d+(?:\.\d+)?", s)
    want_w, want_n = words(TEXT), nums(TEXT)
    got = pages[0] if pages else ""
    wr = sum(1 for w in want_w if w in words(got)) / len(want_w)
    nr = sum(1 for n in want_n if n in nums(got)) / len(want_n)
    print(f"pages in output: {len(pages)}; word recall {wr:.2f}; number recall {nr:.2f}")
    print("OCR page 1:", got[:300].replace("\n", " | "))
    ok = len(pages) == 2 and wr > 0.9 and nr > 0.9
    for f in (real_out / "needs_ocr_ocrtest.csv", real_out / "ocr_ocrtest_manifest.csv", real_out / "summary_ocr_ocrtest.json"):
        f.unlink(missing_ok=True)
    shutil.rmtree(pdfdir, ignore_errors=True)
    shutil.rmtree(txtdir, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)
    print("OCR SELFTEST", "OK" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
