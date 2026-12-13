"""Look up ENVO terms via the EBI OLS4 API and verify id/label pairs.
  search : https://www.ebi.ac.uk/ols4/api/search?q=<q>&ontology=envo&rows=15
  verify : https://www.ebi.ac.uk/ols4/api/ontologies/envo/terms?obo_id=<ENVO:nnnnnnn>
  version: https://www.ebi.ac.uk/ols4/api/ontologies/envo
Usage: envo_lookup.py search Q [Q...]   |   envo_lookup.py verify ENVO:x [ENVO:y ...]
All raw responses appended to sources/loader_sources/envo_ols4_log.jsonl
"""
import json, sys, time
from pathlib import Path
import requests
LOG = Path(__file__).parent / "sources" / "loader_sources" / "envo_ols4_log.jsonl"
BASE = "https://www.ebi.ac.uk/ols4/api"

def log(kind, q, data):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"date": time.strftime("%Y-%m-%d"), "kind": kind, "query": q, "response": data}, ensure_ascii=False) + "\n")

def search(q):
    r = requests.get(f"{BASE}/search", params={"q": q, "ontology": "envo", "rows": 15}, timeout=60)
    r.raise_for_status(); d = r.json(); log("search", q, d)
    print(f"## search {q!r}: numFound={d['response']['numFound']}")
    for doc in d["response"]["docs"]:
        if doc.get("ontology_name") != "envo" or not str(doc.get("obo_id", "")).startswith("ENVO:"):
            continue
        print(f"   {doc.get('obo_id')} | {doc.get('label')} | defining={doc.get('is_defining_ontology')}")

def verify(oid):
    r = requests.get(f"{BASE}/ontologies/envo/terms", params={"obo_id": oid}, timeout=60)
    r.raise_for_status(); d = r.json(); log("verify", oid, d)
    terms = d.get("_embedded", {}).get("terms", [])
    for t in terms:
        desc = (t.get("description") or [""])[0] if isinstance(t.get("description"), list) else t.get("description")
        print(f"OK {t.get('obo_id')} | {t.get('label')} | obsolete={t.get('is_obsolete')} | defining={t.get('is_defining_ontology')} | {str(desc)[:200]}")
    if not terms:
        print(f"!! {oid}: not found")

ROOTS = {"ENVO:00000428": "biome", "ENVO:00010483": "environmental material",
         "ENVO:01000254": "environmental system", "ENVO:01000813": "astronomical body part"}

def verify_full(oid, out_rows):
    """label/obsolete + whether biome / environmental material are among hierarchical ancestors."""
    from urllib.parse import quote
    r = requests.get(f"{BASE}/ontologies/envo/terms", params={"obo_id": oid}, timeout=60); r.raise_for_status()
    d = r.json(); log("verify", oid, d)
    terms = d.get("_embedded", {}).get("terms", [])
    if not terms:
        print(f"!! {oid}: not found"); out_rows.append({"obo_id": oid, "label": "", "obsolete": "", "roots": "NOT FOUND"}); return
    t = terms[0]
    iri = t["iri"]
    a = requests.get(f"{BASE}/ontologies/envo/terms/{quote(quote(iri, safe=''), safe='')}/hierarchicalAncestors",
                     params={"size": 500}, timeout=60)
    anc = a.json().get("_embedded", {}).get("terms", []) if a.ok else []
    log("ancestors", oid, {"status": a.status_code, "obo_ids": [x.get("obo_id") for x in anc]})
    roots = [ROOTS[x.get("obo_id")] for x in anc if x.get("obo_id") in ROOTS]
    desc = t.get("description"); desc = desc[0] if isinstance(desc, list) and desc else (desc or "")
    print(f"OK {oid} | {t.get('label')} | obsolete={t.get('is_obsolete')} | n_anc={len(anc)} | roots={roots} | {str(desc)[:120]}")
    out_rows.append({"obo_id": oid, "label": t.get("label"), "obsolete": t.get("is_obsolete"),
                     "roots": "; ".join(roots), "n_ancestors": len(anc), "definition": str(desc)})

def version():
    r = requests.get(f"{BASE}/ontologies/envo", timeout=60); r.raise_for_status(); d = r.json(); log("version", "envo", d)
    cfg = d.get("config", {})
    print("ENVO version:", cfg.get("version"), "| versionIri:", cfg.get("versionIri"), "| loaded:", d.get("loaded"), "| numberOfTerms:", d.get("numberOfTerms"))

if __name__ == "__main__":
    mode, args = sys.argv[1], sys.argv[2:]
    if mode == "version": version()
    if mode == "full":
        import csv
        rows = []
        for a in args:
            verify_full(a, rows); time.sleep(0.3)
        out = Path(__file__).parent / "sources" / "loader_sources" / "envo_verified_terms.csv"
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["obo_id", "label", "obsolete", "roots", "n_ancestors", "definition"])
            w.writeheader(); w.writerows(rows)
        sys.exit(0)
    for a in args:
        (search if mode == "search" else verify)(a)
        time.sleep(0.3)
