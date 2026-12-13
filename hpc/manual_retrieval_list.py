"""List every document the cluster could not fetch automatically, for a person to retrieve by hand.

Sources: the literature inventory + pdf_manifest.csv (publisher refusals, landing pages without a PDF, network
errors), closed-access papers rated likely/possible that were never attempted, and PANGAEA datasets that need
a login. Priority follows the abstract screening (yes, then likely); papers screened "no" are left out.
Writes $PSDB/hpc/out/manual_retrieval_list.csv (+ a summary). Save each retrieved file as <doc_id>.pdf.

Rerun after hpc/fetch_fulltext_tdm.py: a document whose file is on disk ($DATA/pdf/lit/<doc_id>.pdf or
$DATA/fulltext/<doc_id>.xml, whoever put it there) or whose tdm_manifest.csv row says ok is no longer listed, so the
list only holds what is still missing. The column tdm_attempts shows what the TDM job tried (route:status, last answer
per route). The script only writes files; it sends no mail (hpc/jobs/manual_list.sbatch does that).
"""
import csv
import json
import os
from pathlib import Path

PSDB = Path(os.environ["PSDB"])
OUT = PSDB / "hpc" / "out"
DATA = Path(os.environ["DATA"]) if os.environ.get("DATA") else None
OA = {"gold", "green", "hybrid", "bronze", "diamond"}
WHY = {"http_403": "publisher refused automated access (paywall or bot block)",
       "http_401": "login required", "not_pdf": "landing page only, no PDF link (often paywalled)",
       "closed_not_attempted": "closed access: needs an AWI subscription or interlibrary loan"}


def bad(v):
    return (v or "").strip().lower() in ("", "nan", "none", "null")


def files_on_disk():
    """doc ids that have a PDF or an XML full text on disk (empty set when $DATA is not set)."""
    have = set()
    if DATA:
        for d, ext in ((DATA / "pdf" / "lit", ".pdf"), (DATA / "fulltext", ".xml")):
            if d.is_dir():
                have |= {f.stem for f in d.iterdir() if f.suffix == ext and f.stat().st_size > 1000}
    return have


def read_tdm():
    """tdm_manifest.csv -> (doc ids with an ok row, {doc_id: 'route:status; ...'} from the last row per route)"""
    ok, last = set(), {}
    f = OUT / "tdm_manifest.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if r["status"] == "ok":
                ok.add(r["doc_id"])
            last.setdefault(r["doc_id"], {})[r["route"]] = r["status"]
    return ok, {d: "; ".join(f"{k}:{v}" for k, v in routes.items()) for d, routes in last.items()}


def main():
    inv = {r["inventory_id"]: r for r in csv.DictReader(open(PSDB / "harvest_literature" / "inventory.csv",
                                                            encoding="utf-8", errors="replace"))}
    status = {}
    if (OUT / "pdf_manifest.csv").exists():
        for r in csv.DictReader(open(OUT / "pdf_manifest.csv", encoding="utf-8")):
            status[r["doc_id"]] = (r["status"], r.get("url") or "")   # last attempt wins
    screen = {}
    if (OUT / "screen_abstracts.jsonl").exists():
        for line in open(OUT / "screen_abstracts.jsonl", encoding="utf-8"):
            j = json.loads(line)
            screen[j["doc_id"]] = j
    on_disk = files_on_disk()
    tdm_ok, tdm_attempts = read_tdm()
    # with $DATA known, a file on disk is the proof; without it the manifest has to do
    have = on_disk | (tdm_ok if not DATA else set())
    rows, excluded_by_files = [], 0
    for did, r in inv.items():
        if r["relevance_tier"] not in ("A_likely_sample_data", "B_possible") or r["doctype"] == "dataset":
            continue
        sc = screen.get(did, {}).get("sample_data", "not_screened")
        if sc == "no":
            continue
        st, url = status.get(did, (None, ""))
        if st in ("ok", "already_on_disk"):
            continue
        if did in have:
            excluded_by_files += 1
            continue
        if st is None:
            if r["open_access"] in OA:
                continue          # open access, simply not processed yet: the cluster will get it
            st = "closed_not_attempted"
        rows.append({"priority": {"yes": 1, "likely": 2}.get(sc, 3), "doc_id": did,
                     "doi": "" if bad(r["doi"]) else r["doi"], "title": r["title"][:250], "authors": r["authors"][:120],
                     "year": r["year"], "journal": r["journal"][:100], "language": r["language"],
                     "abstract_screen": sc, "families": "|".join(screen.get(did, {}).get("families", [])),
                     "why_not_retrieved": WHY.get(st, f"technical failure ({st}); worth one manual try"),
                     "url_tried": "" if bad(url) else url[:300], "save_as": f"{did}.pdf",
                     "tdm_attempts": tdm_attempts.get(did, "")})
    # PANGAEA datasets behind a login
    man = PSDB / "harvest_databases" / "raw" / "pangaea" / "manifest.csv"
    if man.exists():
        for r in csv.DictReader(open(man, encoding="utf-8", errors="replace")):
            st = next((v for v in r.values() if (v or "").lower().startswith("login")), "")
            if st:
                pid = r.get("dataset_id", "")
                rows.append({"priority": 2, "doc_id": f"PANGAEA.{pid}", "doi": f"10.1594/PANGAEA.{pid}", "title": r.get("title", "")[:250],
                             "authors": "", "year": "", "journal": "PANGAEA dataset", "language": "en", "abstract_screen": "",
                             "families": "", "why_not_retrieved": f"PANGAEA: {st} (ask the dataset PI or log in)",
                             "url_tried": f"https://doi.pangaea.de/10.1594/PANGAEA.{pid}", "save_as": f"PANGAEA_{pid}.tab",
                             "tdm_attempts": ""})
    rows.sort(key=lambda x: (x["priority"], x["why_not_retrieved"], x["year"] or "0"))
    with open(OUT / "manual_retrieval_list.csv", "w", newline="", encoding="utf-8-sig") as f:   # BOM: opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["doc_id"])
        w.writeheader()
        w.writerows(rows)
    summary = {"documents": len(rows), "by_priority": {p: sum(r["priority"] == p for r in rows) for p in (1, 2, 3)},
               "left_out_because_a_file_exists_or_tdm_ok": excluded_by_files,
               "waiting_for_a_publisher_token": sum("no token" in r.get("tdm_attempts", "") for r in rows),
               "by_reason": {}}
    for r in rows:
        summary["by_reason"][r["why_not_retrieved"]] = summary["by_reason"].get(r["why_not_retrieved"], 0) + 1
    (OUT / "summary_manual_retrieval.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
