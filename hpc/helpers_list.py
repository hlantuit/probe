#!/usr/bin/env python3
"""One list of what only people can fetch: hpc/out/helpers_list.csv.

Merges three lists the pipeline writes itself:
  literature  hpc/out/manual_retrieval_list.csv   literature still missing after the PDF and TDM jobs (hpc/manual_retrieval_list.py)
  dataset     hpc/out/discovery_for_pi.csv        datasets that need registration, an agreement or a browser (hpc/discover_repos.py)
  russian     hpc/out/ru_wanted.csv               Russian documents without an open file (hpc/fetch_ru.py). A SEPARATE SECTION at the end of the
                                                  file, every row flagged 'Russian source: decide case by case' (the authors cannot contact Russian
                                                  institutions; a row is worth the effort only if someone with a legitimate route has the file)

Columns: list, priority, title, doi_or_id, url, why_blocked, what_to_do, save_as
  priority  1 = abstract / dataset screening says sample data, 2 = likely (or a whole repository), 3 = not screened or possible
  save_as   the file name that tells hpc/ingest_retrieved.py where the file belongs (see its docstring):
              literature  LIT-<id>.pdf        russian  ru_<id>.pdf        dataset  ds__<repo>__<id>__<original file name>
            For a dataset replace <original file name> by the name the repository gives the file; one record can have several files.
Hand the files back by copying them into the drop folder  $PSDB/incoming/retrieved/  (on Albedo /path/to/psdb/incoming/retrieved/),
then run  sbatch -J psdb_ingest hpc/jobs/fetch.sbatch hpc/ingest_retrieved.py .  A row whose file is already on disk (placed by hand or fetched since
the source list was written) is left out, so rerunning this script after an ingest gives the list of what is still missing.

Writes  hpc/out/helpers_list.csv (UTF-8 with BOM: opens cleanly in Excel) and hpc/out/summary_helpers_list.json (counts, inputs found or missing,
columns missing, rows dropped because the file is on disk).
Run:  python hpc/helpers_list.py [--out DIR] [--data DIR] [--manual CSV] [--discovery CSV] [--ru CSV] [--no-disk-check]
      sbatch -J psdb_helpers hpc/jobs/fetch.sbatch hpc/helpers_list.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import discovery_lib as L  # noqa: E402
import ingest_retrieved as I  # noqa: E402  (the naming contract: save_as_lit / save_as_ru / save_as_ds)

PSDB, DATA = L.PSDB, L.DATA
COLUMNS = ["list", "priority", "title", "doi_or_id", "url", "why_blocked", "what_to_do", "save_as"]
EXPECTED = {
    "manual_retrieval_list.csv": ["priority", "doc_id", "doi", "title", "authors", "year", "journal", "language", "why_not_retrieved", "url_tried", "save_as", "tdm_attempts"],
    "discovery_for_pi.csv": ["repo", "id", "doi", "title", "url", "access", "access_note", "sample_data", "how_to_get", "reason", "licence"],
    "ru_wanted.csv": ["id", "answer", "title", "authors", "year", "doc_type", "channel", "fulltext", "why_not_fetched", "urls"],
}
RU_FLAG = "Russian source: decide case by case."
LIST_ORDER = {"literature": 0, "dataset": 1, "russian": 2}


def clean(v):
    v = (v or "").strip()
    return "" if v.lower() in ("nan", "none", "null") else v


def read_rows(path, name, summary):
    """Rows of one input (a list of dicts); records whether the file exists and which expected columns it lacks."""
    info = {"path": str(path), "exists": Path(path).exists(), "rows": 0, "missing_columns": []}
    summary["inputs"][name] = info
    if not info["exists"]:
        return []
    try:
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            rd = csv.DictReader(f)
            rows = list(rd)
            have = set(rd.fieldnames or [])
    except (OSError, csv.Error) as e:
        info["error"] = f"{type(e).__name__}: {e}"
        return []
    info["rows"] = len(rows)
    info["missing_columns"] = [c for c in EXPECTED[name] if c not in have]
    return rows


# ----------------------------------------------------------------------------------------------------- literature
LIT_HINT = (("closed access", "Needs the AWI library subscription or an interlibrary loan."),
            ("landing page only", "Open the link; if the PDF is behind a paywall use the AWI library (subscription or interlibrary loan)."),
            ("refused automated access", "Download it in a normal browser (the publisher blocks scripts), or through the AWI library."),
            ("login required", "Download it after logging in through the AWI library."),
            ("technical failure", "The automatic download failed; try the link once in a browser."))


def lit_rows(rows):
    out = []
    for r in rows:
        did = clean(r.get("doc_id"))
        if not did:
            continue
        doi, why = clean(r.get("doi")), clean(r.get("why_not_retrieved"))
        cite = ", ".join(x for x in (clean(r.get("authors"))[:90], clean(r.get("year")), clean(r.get("journal"))[:60]) if x)
        hint = next((h for k, h in LIT_HINT if k in why.lower()), "Try the link in a browser or the AWI library.")
        save_as = clean(r.get("save_as")) or I.save_as_lit(did)
        if did.startswith("PANGAEA."):                                  # a PANGAEA dataset behind a login: a dataset file, not a PDF
            save_as = f"ds__PANGAEA__{L.slug(did.split('.', 1)[1])}__<original file name>"
        tdm = clean(r.get("tdm_attempts"))
        todo = f"Get: {cite}. {hint}" + (" Russian-language paper: only through open or library routes, no contact with Russian institutions." if clean(r.get("language")) == "ru" else "")
        todo += f" Save as {save_as} in the drop folder."
        try:
            pr = int(float(clean(r.get("priority")) or 3))
        except ValueError:
            pr = 3
        out.append({"list": "literature", "priority": pr, "title": clean(r.get("title"))[:300], "doi_or_id": doi or did,
                    "url": clean(r.get("url_tried")) or (f"https://doi.org/{doi}" if doi else ""),
                    "why_blocked": why + (f" | TDM: {tdm}" if tdm else ""), "what_to_do": todo, "save_as": save_as,
                    "_key": did, "_sort": (clean(r.get("year")) or "0")})
    return out


# ------------------------------------------------------------------------------------------------------- datasets
def ds_rows(rows):
    out = []
    for r in rows:
        repo, did = clean(r.get("repo")), clean(r.get("id"))
        if not repo:
            continue
        access, verdict = clean(r.get("access")), clean(r.get("sample_data")).lower()
        pr = {"yes": 1, "likely": 2}.get(verdict, 2 if (access == "manual" or did == "(repository)") else 3)
        why = clean(r.get("access_note")) or clean(r.get("reason")) or access
        how = clean(r.get("how_to_get")) or "open the record page and download the data file(s)"
        if did == "(repository)":
            save_as = ""
            todo = f"{how}. Not a single record: tell us what you could export (the pipeline cannot guess a file name)."
        else:
            save_as = I.save_as_ds(repo, did)
            todo = (f"{how[0].upper()}{how[1:]}. Do it yourself on the record page (registration, agreement or request is a human decision). "
                    f"Save each data file (CSV / XLSX / ZIP) as {save_as} (replace <original file name>) in the drop folder.")
        fam = clean(r.get("families"))
        out.append({"list": "dataset", "priority": pr, "title": clean(r.get("title"))[:300] + (f" [{repo}; {fam}]" if fam else f" [{repo}]"),
                    "doi_or_id": clean(r.get("doi")) or f"{repo}:{did}", "url": clean(r.get("url")), "why_blocked": why[:500], "what_to_do": todo,
                    "save_as": save_as, "_key": (L.slug(repo), L.slug(did)), "_sort": clean(r.get("year")) or "0"})
    return out


# ------------------------------------------------------------------------------------------------------- Russian
RU_HINT = {"paywalled": "behind a paywall or a reading-room / lending system", "autoreferat only": "only the summary (autoreferat) is open",
           "unknown": "no file is linked", "open PDF": "an open file exists but the automatic fetch failed (robots.txt, bot check or error)"}


def ru_rows(rows):
    out = []
    for r in rows:
        rid = clean(r.get("id"))
        if not rid:
            continue
        pr = {"yes": 1, "likely": 2}.get(clean(r.get("answer")).lower(), 3)
        ft = clean(r.get("fulltext"))
        cite = ", ".join(x for x in (clean(r.get("authors"))[:90], clean(r.get("year")), clean(r.get("doc_type"))) if x)
        save_as = I.save_as_ru(rid)
        urls = [u.strip() for u in clean(r.get("urls")).split(" | ") if u.strip()]
        out.append({"list": "russian", "priority": pr, "title": clean(r.get("title"))[:300] + (f" [{cite}]" if cite else ""), "doi_or_id": f"ru:{rid}",
                    "url": urls[0] if urls else "", "why_blocked": (clean(r.get("why_not_fetched")) + (f" | {RU_HINT.get(ft, ft)}" if ft else ""))[:500],
                    "what_to_do": f"{RU_FLAG} The PI cannot contact Russian institutions: only worth doing if a colleague with a legitimate route can get the file, "
                                  f"or it is open in a browser although the cluster was refused. Save as {save_as} in the drop folder.",
                    "save_as": save_as, "_key": rid, "_sort": clean(r.get("year")) or "0"})
    return out


# ----------------------------------------------------------------------------------------------- disk check
def on_disk(item, dirs, data):
    k = item["list"]
    try:
        if k == "literature":
            did = item["_key"]
            if did.startswith("PANGAEA."):
                return False
            pdf, xml = dirs["lit"] / f"{did}.pdf", Path(data) / "fulltext" / f"{did}.xml"
            return any(p.exists() and p.stat().st_size > 1000 for p in (pdf, xml))
        if k == "russian":
            rid = item["_key"]
            pdf, txt = dirs["ru"] / f"{rid}.pdf", Path(data) / "text" / "ru" / f"{rid}.txt"
            return any(p.exists() and p.stat().st_size > 1000 for p in (pdf, txt))
        repo_s, id_s = item["_key"]
        d = dirs["ds"] / repo_s / id_s
        return d.is_dir() and any(f.is_file() and f.stat().st_size > 0 and not f.name.endswith(".part") for f in d.rglob("*"))
    except OSError:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="", help="outputs (default $PSDB/hpc/out)")
    ap.add_argument("--data", default="", help="scratch tree for the disk check (default $DATA)")
    ap.add_argument("--manual", default="")
    ap.add_argument("--discovery", default="")
    ap.add_argument("--ru", default="")
    ap.add_argument("--no-disk-check", action="store_true", help="keep rows whose file is already on disk")
    a = ap.parse_args()
    out = Path(a.out) if a.out else PSDB / "hpc" / "out"
    data = Path(a.data) if a.data else DATA
    dirs = I.dest_dirs(data)
    out.mkdir(parents=True, exist_ok=True)
    summary = {"generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "inputs": {}}
    items = []
    items += lit_rows(read_rows(Path(a.manual) if a.manual else out / "manual_retrieval_list.csv", "manual_retrieval_list.csv", summary))
    items += ds_rows(read_rows(Path(a.discovery) if a.discovery else out / "discovery_for_pi.csv", "discovery_for_pi.csv", summary))
    items += ru_rows(read_rows(Path(a.ru) if a.ru else out / "ru_wanted.csv", "ru_wanted.csv", summary))
    dropped = Counter()
    kept = []
    for it in items:
        if not a.no_disk_check and on_disk(it, dirs, data):
            dropped[it["list"]] += 1
            continue
        kept.append(it)
    kept.sort(key=lambda it: (LIST_ORDER[it["list"]], it["priority"], str(it["_sort"]) == "0", -int(re.sub(r"\D", "", str(it["_sort"]))[:4] or 0), it["title"]))
    seen = Counter()
    for it in kept:                                                     # save_as must be unique inside the file
        key = it["save_as"]
        if key and not key.endswith("<original file name>"):
            seen[key] += 1
            if seen[key] > 1:
                stem, dot, ext = key.rpartition(".")
                it["save_as"] = f"{stem}_dup{seen[key]}{dot}{ext}" if dot else f"{key}_dup{seen[key]}"
    with open(out / "helpers_list.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(kept)
    by = {k: {"rows": sum(1 for it in kept if it["list"] == k), "by_priority": dict(sorted(Counter(it["priority"] for it in kept if it["list"] == k).items())),
              "dropped_file_already_on_disk": dropped.get(k, 0)} for k in LIST_ORDER}
    summary.update({"rows": len(kept), "sections": by, "duplicate_save_as_renamed": sum(1 for it in kept if "_dup" in it["save_as"]),
                    "drop_folder": str(PSDB / "incoming" / "retrieved"), "ingest": "sbatch -J psdb_ingest hpc/jobs/fetch.sbatch hpc/ingest_retrieved.py",
                    "csv": str(out / "helpers_list.csv")})
    (out / "summary_helpers_list.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("rows", "sections", "inputs")}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
