"""Fetch abstracts from OpenAlex for every inventory record with an openalex_id.

Writes $DATA/text/abstracts.jsonl ({doc_id, title, abstract, year, language}) for LLM screening.
50 ids per request, polite pool (mailto). Resumable.
"""
import csv
import json
import os
import time
from pathlib import Path

import requests

PSDB, DATA, MAILTO = Path(os.environ["PSDB"]), Path(os.environ["DATA"]), os.environ["MAILTO"]
OUT = DATA / "text" / "abstracts.jsonl"


def text_from_index(inv):
    if not inv:
        return ""
    pos = sorted((p, w) for w, ps in inv.items() for p in ps)
    return " ".join(w for _, w in pos)


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(PSDB / "harvest_literature" / "inventory.csv", encoding="utf-8", errors="replace")))
    done = set()
    if OUT.exists():
        done = {json.loads(l)["doc_id"] for l in open(OUT, encoding="utf-8")}
    todo = [r for r in rows if r["openalex_id"] and r["inventory_id"] not in done]
    by_oa = {r["openalex_id"].rsplit("/", 1)[-1]: r for r in todo}
    ids = list(by_oa)
    n_abs = 0
    with open(OUT, "a", encoding="utf-8") as f:
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            url = ("https://api.openalex.org/works?per-page=50&select=id,abstract_inverted_index"
                   f"&filter=openalex_id:{'|'.join(chunk)}&mailto={MAILTO}")
            for attempt in range(3):
                try:
                    res = requests.get(url, timeout=60).json().get("results", [])
                    break
                except Exception:
                    time.sleep(5 * (attempt + 1))
            else:
                res = []
            got = {w["id"].rsplit("/", 1)[-1]: text_from_index(w.get("abstract_inverted_index")) for w in res}
            for oid in chunk:
                r = by_oa[oid]
                ab = got.get(oid, "")
                n_abs += bool(ab)
                f.write(json.dumps({"doc_id": r["inventory_id"], "title": r["title"], "abstract": ab,
                                    "year": r["year"], "language": r["language"]}, ensure_ascii=False) + "\n")
            time.sleep(0.2)
    summary = {"records_requested": len(ids), "with_abstract": n_abs, "out": str(OUT),
               "finished": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (PSDB / "hpc" / "out" / "summary_fetch_abstracts.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
