#!/usr/bin/env python3
"""Move the files that people retrieved BY HAND from the drop folder into the pipeline.

Drop folder   $PSDB/incoming/retrieved/          (override: --drop)
Written by    hpc/helpers_list.py  ->  hpc/out/helpers_list.csv; the column `save_as` is the file name to use.

The FILE NAME says where a file belongs (prefix = destination):

  LIT-<10 hex>.pdf               literature PDF                 -> $DATA/pdf/lit/<doc_id>.pdf
  ru_<inventory id>.pdf          Russian document (doc_id ru:)  -> $DATA/pdf/ru/<id>.pdf   (+ an 'adopted' row in hpc/out/ru_pdf_manifest.csv)
  bzpm_<volume>.pdf              AWI report series (bzpm:)      -> $DATA/pdf/bzpm/<volume>.pdf
  ds__<repo>__<id>__<file name>  dataset file                   -> $DATA/raw/discovery/<repo>/<id>/<file name>   (+ a row in the
                                 discovery manifest $DATA/raw/discovery/manifest.csv, so that the download stage skips it and the
                                 profile stage reads it)   <repo> and <id> are slug(repo), slug(id) of hpc/discovery_lib.py
Browser copies such as 'LIT-0123456789 (1).pdf' are understood. A file whose name carries only the DOI of a document in
hpc/out/manual_retrieval_list.csv is matched through the list (matched_by = doi). Anything else stays where it is.

Why that is all that is needed (checked 2026-10-13 in the existing scripts)
  hpc/fetch_pdfs.py, hpc/fetch_fulltext_tdm.py, hpc/manual_retrieval_list.py: a document counts as obtained when
  $DATA/pdf/lit/<doc_id>.pdf (or $DATA/fulltext/<doc_id>.xml) exists and is larger than 1000 bytes. So a placed PDF drops out of the
  manual list and is not fetched again.   hpc/extract_text.py (--corpus lit | ru | bzpm) turns every $DATA/pdf/<corpus>/*.pdf without a
  text file into $DATA/text/<corpus>/<id>.txt (scans -> needs_ocr*.csv -> hpc/ocr_ru.py for ru), hpc/screen_fulltext.py screens every .txt of
  $DATA/text/{lit,ru,bzpm}.   hpc/fetch_ru.py lists a Russian record as wanted until its manifest has an OK row: hence the 'adopted' row.

Checks before a file is placed: a PDF starts with %PDF- (byte 0), is larger than 1000 bytes and opens (pymupdf, when installed); a
dataset file is not empty, not an HTML page and, if a zip, not corrupt; the id is known (literature inventory, Russian inventory,
bzpm_volumes.csv, discovery_candidates.csv) when that file is available. A file that is still being copied (modified less than
--min-age seconds ago) is skipped. An existing destination is NEVER overwritten: identical content = duplicate (the copy in the drop
folder is removed), different content = conflict (left in place, reported). Archives are never unpacked here.

Writes   hpc/out/ingest_manifest.csv (append: every file seen with its outcome), hpc/out/ingest_unplaced.csv (rewritten: what stayed, why,
         what to do), hpc/out/summary_ingest_retrieved.json (counts, the commands to run next).
Exit codes  0 = ran (unplaced files are reported, not an error), 3 = a file could not be moved or a manifest could not be written.
Run:  python hpc/ingest_retrieved.py [--drop DIR] [--dry-run] [--min-age S] [--data DIR] [--out DIR]
      sbatch -J psdb_ingest hpc/jobs/fetch.sbatch hpc/ingest_retrieved.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import discovery_lib as L  # noqa: E402  (slug, read_csv, append_csv; standard library only)

PSDB, DATA = L.PSDB, L.DATA
DROP_REL = Path("incoming") / "retrieved"
INGEST_FIELDS = ["utc", "file", "kind", "doc_id", "dest", "status", "bytes", "sha256", "matched_by", "pages", "note"]
RU_MANIFEST_COLS = ["doc_id", "id", "channel", "kind", "route", "status", "http", "bytes", "sha256", "url", "final_url", "utc", "note"]   # hpc/fetch_ru.py
DISCOVERY_MANIFEST_FIELDS = ["repo", "dataset_id", "file", "url", "retrieved_utc", "sha256", "bytes", "http_status", "licence", "note"]   # hpc/discover_repos.py
SKIP_DIRS = {"_ingested", "_unplaced", "_duplicates"}
TEMP_SUFFIXES = (".part", ".crdownload", ".tmp", ".download", ".filepart", ".swp")
BROWSER_COPY = r"(?:\s*\(\d+\)|\s+-\s+Copy(?:\s*\(\d+\))?|\s+copy(?:\s*\d+)?)?"
RX_LIT = re.compile(r"^(LIT-[0-9a-f]{10})" + BROWSER_COPY + r"\.pdf$", re.I)
RX_RU = re.compile(r"^ru[_:]([A-Za-z0-9][A-Za-z0-9_.\-]*?)" + BROWSER_COPY + r"\.pdf$", re.I)
RX_BZPM = re.compile(r"^bzpm[_:](\d{3,4}(?:_d\d+)?)" + BROWSER_COPY + r"\.pdf$", re.I)
RX_DS = re.compile(r"^ds__([^_\s][^\s]*?)__([^_\s][^\s]*?)__(.+)$")


# --------------------------------------------------------------------------------------------- the naming contract
def save_as_lit(doc_id):
    return f"{doc_id}.pdf"


def save_as_ru(rid):
    return f"ru_{rid}.pdf"


def save_as_bzpm(volume):
    return f"bzpm_{volume}.pdf"


def save_as_ds(repo, did):
    """Template: the person appends the original file name after the last '__'."""
    return f"ds__{L.slug(repo)}__{L.slug(did)}__<original file name>"


def dest_dirs(data):
    data = Path(data)
    return {"lit": data / "pdf" / "lit", "ru": data / "pdf" / "ru", "bzpm": data / "pdf" / "bzpm", "ds": data / "raw" / "discovery"}


# ------------------------------------------------------------------------------------------------ known ids
def load_known(psdb, out):
    """Sets used only to catch typos; a missing file means 'not verified', never a failure."""
    known, note = {}, {}

    def col(path, column):
        try:
            return {r[column].strip() for r in L.read_csv(path) if r.get(column)}
        except (OSError, KeyError, csv.Error):
            return None

    k = col(psdb / "harvest_literature" / "inventory.csv", "inventory_id")
    known["lit"], note["lit"] = k, "harvest_literature/inventory.csv"
    ids = col(psdb / "harvest_grey_ru" / "inventory_all.csv", "id")
    extra = col(psdb / "harvest_grey_ru" / "inventory_journals.csv", "id")             # hpc/fetch_ru_journals.py
    known["ru"] = (ids or set()) | (extra or set()) if (ids is not None or extra is not None) else None
    note["ru"] = "harvest_grey_ru/inventory_all.csv (+ inventory_journals.csv)"
    known["bzpm"], note["bzpm"] = col(out / "bzpm_volumes.csv", "volume"), "hpc/out/bzpm_volumes.csv"
    ds = None
    p = out / "discovery_candidates.csv"
    if p.exists():
        try:
            ds = {(L.slug(r["repo"]), L.slug(r["id"])) for r in L.read_csv(p)}
        except (OSError, KeyError, csv.Error):
            ds = None
    known["ds"], note["ds"] = ds, "hpc/out/discovery_candidates.csv"
    return known, note


def load_doi_index(out):
    """normalised DOI -> doc_id from the manual list, for files named after their DOI."""
    idx = {}
    p = out / "manual_retrieval_list.csv"
    if p.exists():
        try:
            for r in L.read_csv(p):
                doi = re.sub(r"[^a-z0-9]", "", (r.get("doi") or "").lower())
                if doi and r.get("doc_id", "").startswith("LIT-"):
                    idx.setdefault(doi, r["doc_id"])
        except (OSError, csv.Error):
            pass
    return idx


# ---------------------------------------------------------------------------------------------------- file checks
def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def head_of(path, n=2048):
    with open(path, "rb") as f:
        return f.read(n)


def check_pdf(path):
    """-> (ok, reason, pages). Strict like the downstream scripts: %PDF- at byte 0 and more than 1000 bytes."""
    size = Path(path).stat().st_size
    if size <= 1000:
        return False, f"only {size} bytes (the pipeline ignores PDFs of 1000 bytes or less)", None
    h = head_of(path, 1024)
    if h[:5] != b"%PDF-":
        kind = "an HTML page (login / landing page saved instead of the PDF?)" if re.search(rb"<\s*(!doctype|html)", h, re.I) else "not a PDF"
        return False, f"{kind}: the file does not start with %PDF-", None
    try:
        import pymupdf                                                  # noqa: PLC0415
    except ImportError:
        return True, "", None
    try:
        doc = pymupdf.open(path)
        pages = len(doc)
        doc.close()
        return (pages > 0), ("" if pages > 0 else "the PDF has no pages"), pages
    except Exception as e:                                              # noqa: BLE001
        return False, f"the PDF does not open ({type(e).__name__}: {str(e)[:80]})", None


def check_data(path, name):
    size = Path(path).stat().st_size
    if size == 0:
        return False, "empty file"
    h = head_of(path, 2048)
    low = name.lower()
    if not low.endswith((".htm", ".html")) and re.search(rb"<\s*(!doctype html|html)", h, re.I):
        return False, "an HTML page (login / landing page saved instead of the data file?)"
    if low.endswith(".zip"):
        try:
            with zipfile.ZipFile(path) as z:
                bad = z.testzip()
            if bad:
                return False, f"corrupt zip (first bad member: {bad})"
        except zipfile.BadZipFile:
            return False, "not a valid zip file"
    return True, ""


# ------------------------------------------------------------------------------------------------------ the move
def move_into(src, dest, dry):
    """Copy src to dest via dest.part, verify the hash, remove src. -> (status, sha, note). Never overwrites a different file."""
    sha = sha256_of(src)
    if Path(dest).exists():
        if sha256_of(dest) == sha:
            if not dry:
                Path(src).unlink()
            return "duplicate_removed", sha, "identical file already placed; the copy in the drop folder was removed"
        return "conflict_left", sha, f"a DIFFERENT file is already at {dest}; nothing overwritten, the dropped file stays"
    if dry:
        return "would_place", sha, ""
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(dest) + ".part")
    shutil.copyfile(src, part)
    if sha256_of(part) != sha:
        part.unlink(missing_ok=True)
        raise OSError(f"hash mismatch after copying {src}")
    os.replace(part, dest)
    Path(src).unlink()
    return "placed", sha, ""


def manifest_has(path, test):
    """True when a row of the CSV at path satisfies test(row) (a missing or unreadable file: False)."""
    try:
        return Path(path).exists() and any(test(r) for r in L.read_csv(path))
    except (OSError, csv.Error):
        return False


def adopt_ru(out, rid, dest, sha, nbytes, name):
    """An 'adopted' row in the Russian manifest, as fetch_ru.adopt_old() writes it: the wanted list and the fetcher then skip the id."""
    if manifest_has(out / "ru_pdf_manifest.csv", lambda r: r.get("id") == rid and r.get("status") in ("ok", "adopted", "already_on_disk")):
        return
    L.append_csv(out / "ru_pdf_manifest.csv", [{
        "doc_id": f"ru:{rid}", "id": rid, "channel": "manual_drop", "kind": "", "route": "drop", "status": "adopted", "bytes": nbytes, "sha256": sha,
        "url": str(dest), "utc": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), "note": f"placed by hand (hpc/ingest_retrieved.py) from {name}"}],
        RU_MANIFEST_COLS)


def discovery_licences(out):
    lic = {}
    p = out / "discovery_candidates.csv"
    if p.exists():
        try:
            for r in L.read_csv(p):
                lic[(L.slug(r["repo"]), L.slug(r["id"]))] = (r.get("repo", ""), r.get("id", ""), r.get("licence", ""), r.get("url", ""))
        except (OSError, csv.Error):
            pass
    return lic


def classify(name, doi_index):
    """-> (kind, key, matched_by) or (None, None, reason)."""
    m = RX_LIT.match(name)
    if m:
        return "lit", m.group(1), "name"
    m = RX_RU.match(name)
    if m:
        return "ru", m.group(1), "name"
    m = RX_BZPM.match(name)
    if m:
        return "bzpm", m.group(1), "name"
    if name.startswith("ds__"):
        m = RX_DS.match(name)
        if m:
            return "ds", (m.group(1), m.group(2), m.group(3)), "name"
        return None, None, "dataset names need four parts: ds__<repo>__<id>__<original file name>"
    stem = re.sub(r"\.pdf$", "", name, flags=re.I)
    norm = re.sub(r"[^a-z0-9]", "", stem.lower())
    if name.lower().endswith(".pdf") and norm in doi_index:
        return "lit", doi_index[norm], "doi"
    return None, None, "the name does not follow the naming rule (LIT-<id>.pdf, ru_<id>.pdf, bzpm_<volume>.pdf or ds__<repo>__<id>__<file>)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--drop", default="", help="drop folder (default $PSDB/incoming/retrieved)")
    ap.add_argument("--data", default="", help="scratch tree (default $DATA)")
    ap.add_argument("--out", default="", help="outputs (default $PSDB/hpc/out)")
    ap.add_argument("--min-age", type=int, default=60, help="skip files modified less than this many seconds ago (still being copied)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    drop = Path(a.drop) if a.drop else PSDB / DROP_REL
    data = Path(a.data) if a.data else DATA
    out = Path(a.out) if a.out else PSDB / "hpc" / "out"
    dirs = dest_dirs(data)
    drop.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    known, known_note = load_known(PSDB, out)
    doi_index = load_doi_index(out)
    disc = discovery_licences(out)
    now = time.time()
    files = sorted(p for p in drop.rglob("*") if p.is_file() and not any(part in SKIP_DIRS for part in p.relative_to(drop).parts)
                   and not p.name.startswith((".", "~$")) and not p.name.endswith(TEMP_SUFFIXES))
    rows, unplaced, counts, problems = [], [], Counter(), []
    ds_manifest_rows = []
    for p in files:
        name = p.name
        rel = str(p.relative_to(drop)).replace("\\", "/")
        st = p.stat()
        row = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "file": rel, "kind": "", "doc_id": "", "dest": "", "status": "", "bytes": st.st_size,
               "sha256": "", "matched_by": "", "pages": "", "note": ""}

        def leave(status, why, hint=""):
            row.update(status=status, note=why)
            unplaced.append({"file": rel, "reason": why, "what_to_do": hint})
            counts[status] += 1
            rows.append(row)

        if now - st.st_mtime < a.min_age:
            counts["too_new_skipped"] += 1                              # not logged: it will be seen on the next run
            continue
        if name.lower().endswith((".zip", ".tar", ".gz", ".tgz", ".7z", ".rar")) and not name.startswith("ds__"):
            leave("unplaced_archive", "an archive; archives are never unpacked here (they are untrusted data)",
                  "unpack it on your own machine and drop the files one by one under their save_as names")
            continue
        kind, key, why = classify(name, doi_index)
        if kind is None:
            leave("unplaced_name", why, "rename it to the save_as name from hpc/out/helpers_list.csv")
            continue
        row["kind"], row["matched_by"] = kind, why
        try:
            if kind in ("lit", "ru", "bzpm"):
                doc_id = {"lit": key, "ru": f"ru:{key}", "bzpm": f"bzpm:{key}"}[kind]
                row["doc_id"] = doc_id
                base = re.sub(r"_d\d+$", "", key) if kind == "bzpm" else key          # bzpm: 0148_d2 is a further document of volume 0148
                if known.get(kind) is not None and base not in known[kind]:
                    leave("unplaced_unknown_id", f"{doc_id} is not in {known_note[kind]}", "check the id in the helpers list (typo?)")
                    continue
                ok, reason, pages = check_pdf(p)
                row["pages"] = pages if pages is not None else ""
                if not ok:
                    leave("unplaced_bad_file", reason, "download the PDF again (a browser may have saved a login page) and drop it under the same name")
                    continue
                dest = dirs[kind] / f"{key}.pdf"
                row["dest"] = str(dest)
                status, sha, note = move_into(p, dest, a.dry_run)
                row.update(status=status, sha256=sha, note=note)
                if status == "conflict_left":
                    unplaced.append({"file": rel, "reason": note, "what_to_do": "decide which of the two files is right; delete or rename one"})
                if status in ("placed", "duplicate_removed") and kind == "ru" and not a.dry_run:
                    adopt_ru(out, key, dest, sha, st.st_size, name)
            else:
                repo_s, id_s, fname = key
                row["doc_id"] = f"{repo_s}/{id_s}"
                if known["ds"] is not None and (repo_s, id_s) not in known["ds"]:
                    leave("unplaced_unknown_id", f"({repo_s}, {id_s}) is not in {known_note['ds']}", "check repo and id in the helpers list (typo?)")
                    continue
                ok, reason = check_data(p, fname)
                if not ok:
                    leave("unplaced_bad_file", reason, "download the file again and drop it under the same name")
                    continue
                fname = L.slug(fname, 120) if re.search(r"[^A-Za-z0-9._-]", fname) else fname          # same file-name rule as the download stage
                dest = dirs["ds"] / repo_s / id_s / fname
                row["dest"] = str(dest)
                status, sha, note = move_into(p, dest, a.dry_run)
                row.update(status=status, sha256=sha, note=note)
                if status == "conflict_left":
                    unplaced.append({"file": rel, "reason": note, "what_to_do": "decide which of the two files is right; delete or rename one"})
                if status in ("placed", "duplicate_removed") and not a.dry_run and not manifest_has(
                        dirs["ds"] / "manifest.csv", lambda r: L.slug(r.get("repo", "")) == repo_s and L.slug(r.get("dataset_id", "")) == id_s
                        and r.get("file") == fname and r.get("sha256")):
                    repo_name, did, licence, url = disc.get((repo_s, id_s), (repo_s, id_s, "", ""))
                    ds_manifest_rows.append({"repo": repo_name, "dataset_id": did, "file": fname, "url": url, "retrieved_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                             "sha256": sha, "bytes": st.st_size, "http_status": "manual", "licence": licence,
                                             "note": f"placed by hand (hpc/ingest_retrieved.py) from {name}; licence and terms as shown on the record page"})
            counts[row["status"]] += 1
            counts[f"{kind}_{row['status']}"] += 1
            rows.append(row)
        except OSError as e:                                           # a move or a manifest write failed: a real problem
            row.update(status="error", note=f"{type(e).__name__}: {str(e)[:200]}")
            problems.append(f"{rel}: {row['note']}")
            counts["error"] += 1
            rows.append(row)
    if not a.dry_run:
        try:
            if rows:
                L.append_csv(out / "ingest_manifest.csv", rows, INGEST_FIELDS)
            if ds_manifest_rows:
                L.append_csv(dirs["ds"] / "manifest.csv", ds_manifest_rows, DISCOVERY_MANIFEST_FIELDS)
            L.write_csv(out / "ingest_unplaced.csv", unplaced, ["file", "reason", "what_to_do"])
        except OSError as e:
            problems.append(f"manifest write failed: {e}")
    placed = {k: counts.get(f"{k}_placed", 0) + counts.get(f"{k}_would_place", 0) for k in ("lit", "ru", "bzpm", "ds")}
    nxt = []
    if placed["lit"]:
        nxt.append("sbatch -J psdb_txt_lit hpc/jobs/fetch.sbatch hpc/extract_text.py              # then hpc/jobs/screen_fulltext.sbatch")
    if placed["ru"]:
        nxt.append("sbatch -J psdb_txt_ru hpc/jobs/fetch.sbatch hpc/extract_text.py --corpus ru   # scans: hpc/jobs/ocr_ru.sbatch --mode all; then hpc/jobs/screen_ru_fulltext.sbatch; "
                   "python hpc/fetch_ru.py --wanted-only refreshes ru_wanted.csv")
    if placed["bzpm"]:
        nxt.append("sbatch -J psdb_txt_bzpm hpc/jobs/bzpm_text.sbatch                              # then hpc/jobs/screen_fulltext.sbatch")
    if placed["ds"]:
        nxt.append("python hpc/discover_repos.py profile   # layouts of the new files; then the discovery adapter (hpc/discovery_adapter.py)")
    summary = {"finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "drop_folder": str(drop), "dry_run": a.dry_run, "files_seen": len(files),
               "min_age_seconds": a.min_age, "skipped_too_new": counts.get("too_new_skipped", 0),
               "placed_by_kind": placed, "outcomes": {k: v for k, v in counts.items() if not k.startswith(("lit_", "ru_", "bzpm_", "ds_"))},
               "unplaced": len(unplaced), "unplaced_examples": unplaced[:15], "ids_verified_against": {k: (known_note[k] if known[k] is not None else "NOT AVAILABLE: ids not verified") for k in known},
               "doi_matches_possible": len(doi_index), "next_steps": nxt, "problems": problems}
    if not a.dry_run:
        (out / "summary_ingest_retrieved.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("files_seen", "skipped_too_new", "placed_by_kind", "outcomes", "unplaced", "next_steps")}, indent=1, ensure_ascii=False))
    for u in unplaced[:20]:
        print("UNPLACED", u["file"], "->", u["reason"])
    if problems:
        print("PROBLEMS (exit code 3):\n  " + "\n  ".join(problems), flush=True)
        sys.exit(3)


if __name__ == "__main__":
    main()
