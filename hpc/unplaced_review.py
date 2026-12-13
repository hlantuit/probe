"""Review sheet for the sample tables that could not be placed (no coordinates), to be filled BY A PERSON.

The authors decided (2026-10-13) that positions for these tables are found and checked manually, never filled
automatically. This script groups hpc/out/extract_tables_unplaced.csv by document and by site or feature, ranks the
documents by the number of samples waiting, and writes hpc/out/unplaced_sites_review.csv (UTF-8 with BOM, opens in
Excel) with empty columns for the reviewer: lat, lon, uncertainty_m, basis_note (where the position comes from, e.g.
"Fig. 1 map", "Table 1", "site description in <paper>"), decision (approve / skip).

  python hpc/unplaced_review.py                 -> writes the sheet
  python hpc/unplaced_review.py --import FILE   -> appends the rows marked 'approve' with lat and lon to
                                                   hpc/extract_site_coordinates.csv (the person-kept gazetteer that
                                                   hpc/extract_tables_load.py reads); then rerun extract_tables_load
Rows from Wiley papers are marked wiley=1: only people may read those papers, not an AI service.
"""
import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "hpc" / "out"
GAZ = ROOT / "hpc" / "extract_site_coordinates.csv"
FIELDS = ["rank", "doc_id", "doi_link", "title", "year", "site_or_feature_as_printed", "tables", "samples_waiting",
          "variables", "wiley", "lat", "lon", "uncertainty_m", "basis_note", "decision"]


def titles():
    """doc_id -> (title, year) from the document lists the extraction used (best effort)."""
    out = {}
    for p in list((ROOT / "hpc" / "extract_doc_lists").glob("*.csv")) + [ROOT / "harvest_literature" / "inventory.csv"]:
        if not p.exists():
            continue
        with open(p, newline="", encoding="utf-8-sig", errors="replace") as f:
            for r in csv.DictReader(f):
                did = r.get("doc_id") or (f"lit:{r[next(iter(r))]}" if p.name == "inventory.csv" else "")
                if did and did not in out:
                    out[did] = ((r.get("title") or "")[:200], r.get("year") or "")
    return out


def build():
    groups = defaultdict(lambda: {"rows": 0, "tables": [], "vars": set(), "doi": "", "wiley": 0})
    with open(OUT / "extract_tables_unplaced.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            key = (r["doc_id"], (r.get("feature") or r.get("site_name") or "").strip())
            g = groups[key]
            g["rows"] += int(r.get("rows") or 0)
            g["tables"].append(f"p{r.get('page')} {r.get('table_id')}")
            g["vars"].update(v for v in (r.get("variables") or "").split("|") if v)
            g["doi"] = r.get("doi") or g["doi"]
            g["wiley"] = max(g["wiley"], int(r.get("wiley_local_only") or 0))
    per_doc = defaultdict(int)
    for (doc, _), g in groups.items():
        per_doc[doc] += g["rows"]
    rank = {d: i for i, d in enumerate(sorted(per_doc, key=lambda d: -per_doc[d]), start=1)}
    t = titles()
    rows = []
    for (doc, key), g in sorted(groups.items(), key=lambda kv: (rank[kv[0][0]], -kv[1]["rows"])):
        title, year = t.get(doc, ("", ""))
        rows.append({"rank": rank[doc], "doc_id": doc, "doi_link": f"https://doi.org/{g['doi']}" if g["doi"] else "",
                     "title": title, "year": year,
                     "site_or_feature_as_printed": key or "(whole document: one site)",
                     "tables": "; ".join(sorted(set(g["tables"]))), "samples_waiting": g["rows"],
                     "variables": ", ".join(sorted(g["vars"]))[:200], "wiley": g["wiley"],
                     "lat": "", "lon": "", "uncertainty_m": "", "basis_note": "", "decision": ""})
    with open(OUT / "unplaced_sites_review.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} sites/features in {len(per_doc)} documents, {sum(per_doc.values()):,} samples waiting "
          f"-> {OUT / 'unplaced_sites_review.csv'}")


def num(s):
    s = (s or "").strip().replace(",", ".")
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def import_review(path):
    new, bad = [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r.get("decision") or "").strip().lower() != "approve":
                continue
            lat, lon, unc = num(r.get("lat")), num(r.get("lon")), num(r.get("uncertainty_m"))
            if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or unc is None:
                bad.append(r["doc_id"] + " / " + r["site_or_feature_as_printed"])
                continue
            name = "" if r["site_or_feature_as_printed"].startswith("(whole document") else r["site_or_feature_as_printed"]
            new.append({"doc_id": r["doc_id"], "site_name": name, "lat": r["lat"].strip(), "lon": r["lon"].strip(),
                        "uncertainty_m": r["uncertainty_m"].strip(),
                        "basis_note": "reviewed by a person: " + (r.get("basis_note") or "").strip()})
    have = set()
    if GAZ.exists():
        with open(GAZ, newline="", encoding="utf-8") as f:
            have = {(r["doc_id"], r["site_name"]) for r in csv.DictReader(f)}
    add = [r for r in new if (r["doc_id"], r["site_name"]) not in have]
    write_header = not GAZ.exists() or GAZ.stat().st_size == 0
    with open(GAZ, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["doc_id", "site_name", "lat", "lon", "uncertainty_m", "basis_note"])
        if write_header:
            w.writeheader()
        w.writerows(add)
    print(f"approved {len(new)}, added {len(add)} to {GAZ.name}, already there {len(new) - len(add)}; "
          f"refused (lat/lon/uncertainty missing or out of range) {len(bad)}" + (f": {bad[:10]}" if bad else ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--import", dest="imp", help="a reviewed copy of unplaced_sites_review.csv")
    a = ap.parse_args()
    import_review(a.imp) if a.imp else build()
