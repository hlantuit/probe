"""Fetch the datasets E. Makopoulou found missing from PROBE (email of 2026-11-05; decision of the authors, 2026-11-05: "Load the missing datasets").

  Arctic Data Center  EML + the tabular data objects of each package to harvest_databases/raw/arcticdata/doi_10.18739_<ID>/, as
                      harvest_databases/scripts/harvest_adc.py (stage download) names them: hpc/repos_adapter.py loads them at the next
                      rebuild. PDFs of the package (borehole logs) go to $DATA/pdf/em_datasets/<ID>/ to be read, not loaded.
  PANGAEA             data.tab + metainfo_es.xml to harvest_databases/raw/pangaea/<id>/ (hpc/fetch_new_candidates.py): pangaea_adapter.py
                      loads it at the next rebuild.
Writes hpc/out/em_datasets_fetch.csv. Re-running skips what is on disk. Run on a login node (needs the internet):
  source hpc/common.sh && $PY hpc/fetch_em_datasets.py
"""
import csv
import os
import re
import sys
import urllib.parse
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "hpc"))
import fetch_pdfs  # noqa: E402
import fetch_new_candidates as fnc  # noqa: E402

SOLR = "https://arcticdata.io/metacat/d1/mn/v2/query/solr/"
OBJ = "https://arcticdata.io/metacat/d1/mn/v2/object/"
RAW_ADC = PSDB / "harvest_databases" / "raw" / "arcticdata"
PDF_DIR = DATA / "pdf" / "em_datasets"
TABULAR = re.compile(r"\.(csv|tsv|txt|tab|dat|xlsx|xls)$", re.I)
ADC = {
    "A2XK84S4B": "Maio et al. (2025), Cape Espenberg sediment cores 2018-2022",
    "A24B2X68B": "Jones et al. (2025), near-surface permafrost near Bethel and ice-wedge networks of the Yukon-Kuskokwim Delta "
                 "(Eirini's link A29Z90D9R pointed to Teshekpuk CALM data; this is the package her description names)",
    "A2251FM9P": "Jones et al. (2024), Anaktuvuk River fire 2009-2023: tables are ground temperatures, LiDAR and landforms (no samples); "
                 "the borehole logs are a PDF",
    "A2P55DJ80": "Wilson and Jones (2024), synthesis of near-surface permafrost borehole information from Bethel geotechnical reports "
                 "1967-2004 (PI 2026-11-05: load it; its report PDFs are kept, not loaded)",
}
PANGAEA = ["939395"]          # Vasil'chuk (2022), radiocarbon ages of the upper yedoma horizons


def safe(pid):
    return re.sub(r"[^A-Za-z0-9._-]", "_", pid)


def solr(q, fl, rows=1000):
    fetch_pdfs.polite(SOLR)
    r = fetch_pdfs.get(SOLR + "?" + urllib.parse.urlencode({"q": q, "fl": fl, "rows": rows, "wt": "json"}))
    return r.json()["response"]["docs"]


def save(url, dest):
    if dest.exists() and dest.stat().st_size > 0:
        return "already_on_disk"
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = fetch_pdfs.get(url)
    if r.status_code != 200:
        return f"http_{r.status_code}"
    dest.write_bytes(r.content)
    return "ok"


def adc(short, w):
    pid = f"doi:10.18739/{short}"
    d = RAW_ADC / safe(pid)
    fnc.log(w, kind="adc", id=pid, file="eml.xml", status=save(OBJ + urllib.parse.quote(pid, safe=""), d / "eml.xml"))
    rm = solr(f'id:"{pid}"', "resourceMap")[0]["resourceMap"]
    members = []
    for m in rm:
        members += solr(f'resourceMap:"{m}" AND formatType:DATA', "id,fileName,size,obsoletedBy")
    for m in members:
        if m.get("obsoletedBy"):
            continue
        fn = m.get("fileName") or safe(m["id"])
        url = OBJ + urllib.parse.quote(m["id"], safe="")
        if TABULAR.search(fn):
            fnc.log(w, kind="adc", id=pid, file=fn, status=save(url, d / safe(fn)))
        elif fn.lower().endswith(".pdf"):
            fnc.log(w, kind="adc_pdf", id=pid, file=fn, status=save(url, PDF_DIR / short / safe(fn)))
        else:
            fnc.log(w, kind="adc", id=pid, file=fn, status="not_tabular_skipped")


def main():
    out = PSDB / "hpc" / "out" / "em_datasets_fetch.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["kind", "id", "file", "status", "bytes"], extrasaction="ignore")
        w.writeheader()
        for short in ADC:
            adc(short, w)
        for p in PANGAEA:
            fnc.pangaea(p, w)


if __name__ == "__main__":
    main()
