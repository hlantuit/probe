"""Profile the repositories harvested to harvest_databases/raw/ BEFORE (and independent of) loading them. Read-only: writes
CSV / JSON files under $PSDB/hpc/out/probe_repos/ and prints a short summary. Cheap enough for a 30-minute job:
  sbatch -J psdb_repos_probe --qos=30min -t 00:30:00 hpc/jobs/fetch.sbatch hpc/repos_probe.py [--only adc,ncdc,...]
modes
  adc       137 Arctic Data Center packages: EML (title, licence, entities, attribute lists), files, layout of every tabular file
  ncdc      NCDC (NIEER) records: what the harvest holds (metadata JSON only?), share type, formats, sizes, DOIs
  nsidc     NSIDC catalogue (OpenSearch XML): datasets, download links, what is on disk
  bio       ENA sample table, MG-RAST search results, GBIF dataset lists
  datacite  DataCite candidate metadata by repository (what is downloadable, what is already in the database)
  ncscd     Hugelius et al. 2013 pedon table (columns, rows, encodings)
"""
import argparse
import collections
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "hpc"))
import repos_lib as L  # noqa: E402

RAW = PSDB / "harvest_databases" / "raw"
OUT = PSDB / "hpc" / "out" / "probe_repos"
TAB = re.compile(r"\.(csv|tsv|txt|tab|dat|xlsx|xls|xlsm)(__[A-Za-z0-9_-]+)?$", re.I)

ROLE_RX = {
    "lat": re.compile(r"(^|[^a-z])lat(itude)?([^a-z]|$)", re.I),
    "lon": re.compile(r"(^|[^a-z])lon(g|gitude)?([^a-z]|$)", re.I),
    "depth": re.compile(r"depth|\bz\b|cm below|below surface|interval", re.I),
    "date": re.compile(r"date|time|\bday\b|\byear\b|\bdoy\b", re.I),
    "id": re.compile(r"sample|core|borehole|plot|\bsite\b|\bpit\b|profile|\bid\b|label", re.I),
}


def write_csv(path, rows, fields=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or sorted({k for r in rows for k in r})
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def sniff_file(p, entity=None):
    """Layout facts of one tabular file (first 60 rows only)."""
    p = Path(p)
    info = {"bytes": p.stat().st_size, "error": ""}
    low = re.sub(r"__[A-Za-z0-9_-]+$", "", p.name).lower()
    try:
        if low.endswith((".xlsx", ".xlsm", ".xls")):
            sheets = L.read_workbook(p, max_rows=60)
            info["kind"] = "workbook"
            info["sheets"] = {k: [len(v), max((len(r) for r in v), default=0)] for k, v in sheets.items()}
            rows = next(iter(sheets.values()), [])
            info["n_sheets"] = len(sheets)
        else:
            rows, meta = L.read_delimited(p, hint_delimiter=(entity or {}).get("delimiter"), max_rows=60)
            info.update(kind="text", encoding=meta["encoding"], delimiter=meta["delimiter"], n_lines=L.count_lines(p))
    except Exception as e:                                       # a probe never stops on one file
        info["error"] = f"{type(e).__name__}: {e}"[:200]
        return info, []
    names = [a["name"] for a in (entity or {}).get("attributes", [])]
    hi, how = L.header_candidates(rows, names)
    info["header_row"], info["header_how"] = hi, how
    hdr = rows[hi] if hi is not None else []
    info["columns"] = [c.strip() for c in hdr][:40]
    info["n_cols"] = len(hdr)
    return info, rows


def role_flags(cols, attrs):
    text = list(cols) + [a["name"] + " " + a["definition"] for a in attrs]
    return {k: int(any(rx.search(t) for t in text)) for k, rx in ROLE_RX.items()}


def probe_adc():
    base = RAW / "arcticdata"
    solr = json.loads((base / "_metadata" / "solr_docs.json").read_text(encoding="utf-8"))
    safe = lambda pid: re.sub(r"[^A-Za-z0-9._-]", "_", pid)
    by_dir = {safe(k): (k, v) for k, v in solr.items()}
    man = list(csv.DictReader(open(base / "manifest.csv", encoding="utf-8")))
    man_by = collections.defaultdict(list)
    for r in man:
        man_by[r["file"].split("/")[0]].append(r)
    pk_rows, file_rows, colfreq = [], [], collections.Counter()
    units_freq = collections.Counter()
    t0 = time.time()
    for d in sorted(x for x in os.listdir(base) if (base / x).is_dir() and not x.startswith("_")):
        pid, doc = by_dir.get(d, (None, {}))
        emlp = base / d / "eml.xml"
        eml, err = None, ""
        try:
            eml = L.eml_parse(emlp) if emlp.exists() else None
        except Exception as e:
            err = f"{type(e).__name__}: {e}"[:150]
        files = sorted(f for f in os.listdir(base / d) if f != "eml.xml")
        ents = {}
        if eml:
            for e in eml["entities"]:
                for nm in (e["object_name"], e["entity_name"]):
                    if nm:
                        ents.setdefault(nm.lower(), e)
        n_tab = tot = 0
        n_att = n_unit = n_def = 0
        for f in files:
            fp = base / d / f
            if not fp.is_file():
                continue
            tot += fp.stat().st_size
            is_tab = bool(TAB.search(f))
            n_tab += is_tab
            stripped = re.sub(r"__[A-Za-z0-9_-]+$", "", f).lower()
            ent = ents.get(f.lower()) or ents.get(stripped)
            row = {"pkg": d, "file": f, "ext": stripped.rsplit(".", 1)[-1] if "." in stripped else "", "tabular": int(is_tab),
                   "entity": int(ent is not None), "n_attrs": len(ent["attributes"]) if ent else 0,
                   "eml_header_lines": ent["n_header"] if ent else "", "eml_footer_lines": ent["n_footer"] if ent else "",
                   "eml_nrecords": ent["n_records"] if ent else ""}
            if is_tab:
                info, rows = sniff_file(fp, ent)
                row.update(bytes=info["bytes"], kind=info.get("kind", ""), encoding=info.get("encoding", ""), delimiter=info.get("delimiter", ""),
                           n_lines=info.get("n_lines", ""), n_sheets=info.get("n_sheets", ""), header_row=info.get("header_row", ""),
                           header_how=info.get("header_how", ""), n_cols=info.get("n_cols", ""), error=info.get("error", ""),
                           columns=" | ".join(info.get("columns", []))[:600])
                row.update({f"has_{k}": v for k, v in role_flags(info.get("columns", []), ent["attributes"] if ent else []).items()})
                for c in info.get("columns", []):
                    colfreq[L.norm_key(c)[:60] or "(blank)"] += 1
            else:
                row["bytes"] = fp.stat().st_size
            file_rows.append(row)
        if eml:
            for e in eml["entities"]:
                for a in e["attributes"]:
                    n_att += 1
                    n_unit += bool(a["unit"])
                    n_def += bool(a["definition"])
                    if a["unit"]:
                        units_freq[a["unit"]] += 1
        pk_rows.append({"pkg": d, "pid": pid or "", "title": (eml or {}).get("title") or doc.get("title", ""), "year": (eml or {}).get("pub_date", ""),
                        "licence": (eml or {}).get("licence_code") or "", "n_files": len(files), "n_tabular": n_tab, "mb": round(tot / 1e6, 2),
                        "n_entities": len((eml or {}).get("entities", [])), "n_attrs": n_att, "n_attrs_unit": n_unit, "n_attrs_def": n_def,
                        "solr_attrs": len(doc.get("attributeName") or []), "bbox": json.dumps((eml or {}).get("bbox")), "eml_error": err,
                        "creators": "; ".join(f"{c['surname']}, {c['given']}" for c in (eml or {}).get("creators", [])[:3])})
    write_csv(OUT / "adc_packages.csv", pk_rows)
    write_csv(OUT / "adc_files.csv", file_rows)
    write_csv(OUT / "adc_colfreq.csv", [{"column_key": k, "n_files": n} for k, n in colfreq.most_common()])
    write_csv(OUT / "adc_units.csv", [{"unit": k, "n": n} for k, n in units_freq.most_common()])
    tab = [r for r in file_rows if r["tabular"]]
    print(json.dumps({"packages": len(pk_rows), "files": len(file_rows), "tabular_files": len(tab),
                      "tabular_by_ext": dict(collections.Counter(r["ext"] for r in tab)),
                      "tabular_with_eml_entity": sum(r["entity"] for r in tab), "tabular_read_errors": sum(1 for r in tab if r.get("error")),
                      "tabular_by_kind": dict(collections.Counter(r.get("kind", "") for r in tab)),
                      "header_how": dict(collections.Counter(r.get("header_how", "") for r in tab)),
                      "packages_without_eml_attrs": sum(1 for p in pk_rows if not p["n_attrs"]),
                      "licences": dict(collections.Counter(p["licence"] or "unrecognised" for p in pk_rows)),
                      "tabular_MB": round(sum(r["bytes"] for r in tab) / 1e6, 1), "seconds": round(time.time() - t0)}, indent=1))


def probe_ncdc():
    base = RAW / "ncdc"
    recs = []
    for d in sorted(os.listdir(base)):
        p = base / d / "metadata.json"
        if p.is_file():
            recs.append(json.loads(p.read_text(encoding="utf-8")))
    files = [str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()]
    ext = collections.Counter(Path(f).suffix.lower() for f in files)
    cand = {}
    cp = PSDB / "harvest_databases" / "ncdc_candidates.csv"
    if cp.exists():
        cand = {r["uuid"]: r for r in csv.DictReader(open(cp, encoding="utf-8"))}
    rows = []
    for r in recs:
        c = cand.get(r["id"], {})
        rows.append({"uuid": r["id"], "title_en": r.get("title_en", ""), "title_cn": r.get("title_cn", ""), "category": r.get("category", ""),
                     "share_type": r.get("ds_share_type", ""), "format": r.get("ds_format", ""), "files": r.get("ds_files_count"),
                     "bytes": r.get("ds_total_size"), "doi": r.get("doi_value", ""), "cstr": r.get("cstr", ""), "licence": r.get("license_type", ""),
                     "decision": c.get("decision", ""), "data_kind": c.get("data_kind", ""), "bbox": c.get("bbox", ""),
                     "begin": r.get("ds_acq_start_time", ""), "end": r.get("ds_acq_end_time", "")})
    write_csv(OUT / "ncdc_records.csv", rows)
    inc = [r for r in rows if r["decision"].startswith("include")]
    print(json.dumps({"metadata_records": len(recs), "files_on_disk_by_extension": dict(ext), "data_files_on_disk": sum(v for k, v in ext.items() if k not in (".json", ".html")),
                      "share_type": dict(collections.Counter(r["share_type"] for r in rows)),
                      "include_candidates": len(inc), "include_by_share_type": dict(collections.Counter(r["share_type"] for r in inc)),
                      "with_doi": sum(1 for r in rows if r["doi"]), "with_cstr": sum(1 for r in rows if r["cstr"])}, indent=1, ensure_ascii=False))


def probe_nsidc():
    import xml.etree.ElementTree as ET
    ns = {"a": "http://www.w3.org/2005/Atom", "n": "https://nsidc.org/ns/opensearch/1.1/"}
    base = RAW / "nsidc"
    seen = {}
    for p in sorted((base / "_metadata").glob("q*_p*.xml")):
        for e in ET.parse(p).getroot().findall("a:entry", ns):
            i = e.findtext("a:id", "", ns)
            seen.setdefault(i, {"id": i, "version": e.findtext("n:datasetVersion", "", ns), "title": e.findtext("a:title", "", ns),
                                "links": {l.get("rel") or "": l.get("href") for l in e.findall("a:link", ns)}, "program": e.findtext("n:supportingProgram", "", ns)})
    files = [p for p in base.rglob("*") if p.is_file() and p.parent.name != "_metadata"]
    cand = {}
    cp = PSDB / "harvest_databases" / "nsidc_candidates.csv"
    if cp.exists():
        cand = {r["dataset_id"]: r for r in csv.DictReader(open(cp, encoding="utf-8"))}
    rows = [{"id": i, "version": v["version"], "title": v["title"], "program": v["program"], "download": v["links"].get("download-data", ""),
             "docs": v["links"].get("describedBy", ""), "decision": cand.get(i, {}).get("decision", ""), "bbox": cand.get(i, {}).get("bbox", "")}
            for i, v in seen.items()]
    write_csv(OUT / "nsidc_datasets.csv", rows)
    print(json.dumps({"datasets_in_catalogue_xml": len(seen), "data_files_on_disk": len(files),
                      "decisions": dict(collections.Counter(r["decision"] for r in rows)), "programs": dict(collections.Counter(r["program"] for r in rows))}, indent=1))


def probe_bio():
    out = {}
    p = RAW / "ena" / "samples_permafrost.tsv"
    csv.field_size_limit(10 ** 9)
    rows = list(csv.DictReader(open(p, encoding="utf-8", newline=""), delimiter="\t"))
    out["ena"] = {"rows": len(rows), "with_lat_lon": sum(1 for r in rows if r["lat"] and r["lon"]), "with_depth": sum(1 for r in rows if r["depth"]),
                  "studies": len({r["study_accession"] for r in rows if r["study_accession"]}),
                  "mag_bin_titles": sum(1 for r in rows if re.search(r"_bin_|\bbin\.\d|\bMAG\b", r["sample_title"] or "", re.I))}
    d = {}
    for f in sorted((RAW / "mgrast").glob("search_*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        d[f.name] = {"total_count": j.get("total_count"), "records": len(j.get("data", []))}
    out["mgrast"] = d
    g = {}
    for f in sorted((RAW / "gbif").glob("datasets_*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        g[f.name] = {"count": j.get("count"), "results": len(j.get("results", [])), "record_count_sum": sum(x.get("recordCount") or 0 for x in j.get("results", []))}
    out["gbif"] = g
    out["gbif_dataset_files"] = len(list((RAW / "gbif" / "datasets").glob("*.json")))
    print(json.dumps(out, indent=1))


def probe_datacite():
    n, by = 0, collections.Counter()
    for f in sorted((RAW / "datacite" / "_metadata").glob("q*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        data = j.get("data", j if isinstance(j, list) else [])
        n += len(data)
        by[f.name] = len(data)
    print(json.dumps({"files": len(by), "records_in_all_files": n, "per_file": dict(by)}, indent=1))


def probe_ncscd():
    import zipfile
    z = zipfile.ZipFile(RAW / "bolin" / "ncscd-pedons-hugelius2013" / "Hugelius_etal_2013_ESSDD_OSM.zip")
    names = [i.filename for i in z.infolist()]
    txt = next(n for n in names if n.endswith(".txt") and "database" in n)
    text, enc = L.decode_bytes(z.read(txt))
    rows = list(csv.reader(text.splitlines(), delimiter="\t"))
    print(json.dumps({"files": names, "txt": txt, "encoding": enc, "rows_with_header": len(rows), "columns": rows[0]}, indent=1, ensure_ascii=False))


MODES = {"adc": probe_adc, "ncdc": probe_ncdc, "nsidc": probe_nsidc, "bio": probe_bio, "datacite": probe_datacite, "ncscd": probe_ncscd}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for m in [x for x in (a.only.split(",") if a.only else MODES) if x]:
        print("=" * 30, m, flush=True)
        MODES[m]()
