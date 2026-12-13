"""Token-free status of every harvest channel -> dashboard/pipeline.json, so the authors can SEE what is still being harvested.

One entry per channel (PANGAEA; other data repositories; published compilations; Canadian boreholes; soil-survey databases;
repository discovery; international literature; Russian grey literature; ICOP proceedings; IPA country reports; AWI report series;
engineering registries) with a count at each stage:

  found       records / datasets / documents catalogued for the channel
  relevant    judged relevant to permafrost SAMPLES (the harvest's own decision, or the LLM abstract screening: yes + likely)
  obtained    full text or data files on disk
  screened    documents whose FULL TEXT the LLM screened as having sample tables (yes + likely); not applicable to structured data
  extracted   tables / datasets converted to record bundles (adapter or table extraction)
  loaded      sources and samples of the channel in db/psdb.gpkg (read-only query; sources are assigned to a channel by the id
              prefix rules in SOURCE_RULES below; anything not matched is listed as 'unassigned', never dropped)

Every stage is {"n": number or null, "note": "how it was counted"}. null = the stage is not built for the channel, does not apply, or the
file that holds the number does not exist yet (the note says which). Nothing is estimated: every number is a count of rows, files or
records in a file named in "inputs". Missing inputs are never an error.

Run (login node is fine, no GPU, a few seconds):   python hpc/pipeline_status.py            [--print] [--no-squeue]
Job:  sbatch -J psdb_status hpc/jobs/fetch.sbatch hpc/pipeline_status.py
Local test against a synthetic tree:   python hpc/pipeline_status.py --root TESTDIR --data TESTDIR/data --out TESTDIR/pipeline.json
Reads: harvest_*/ inventories and manifests, hpc/out/* (summaries, manifests, screening files), $DATA/{pdf,text}/*, db/psdb.gpkg,
and `squeue` (the queue, to show what is running). Writes only the JSON.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

csv.field_size_limit(2 ** 31 - 1)
OKSET = {"ok", "ok_html", "ok_split", "adopted", "already_on_disk", "200"}
YL = ("yes", "likely")

STAGE_DEFS = {
    "found": "records, datasets or documents catalogued for the channel (after de-duplication within the channel)",
    "relevant": "judged relevant to permafrost samples: the harvest's own decision (include), or the LLM abstract screening (yes + likely)",
    "obtained": "full text or data files on disk (a PDF or text, or a dataset folder with data files)",
    "screened": "documents whose FULL TEXT the LLM screened as having sample tables (yes + likely); null for structured data",
    "extracted": "tables or datasets converted to record bundles by an adapter or by table extraction",
    "loaded_sources": "sources of the channel in db/psdb.gpkg (assignment by id prefix, see source_rules)",
    "loaded_samples": "distinct samples of the channel in db/psdb.gpkg (through occurrence rows of its sources)",
}

# source id -> channel, first match wins. The compilations are listed by id because two of them sit on repositories that are
# channels of their own (IRYP v2 on PANGAEA, PermHg on Zenodo). Prefixes of channels that have no adapter yet are declared here so that
# the first loaded source lands in the right row; a source matching nothing is counted as 'unassigned'.
SOURCE_RULES = [
    ("compilations", ("src:bolin:palmtag-2022-pedon-1", "src:zenodo:18483492", "src:pangaea:940078", "src:essd:essd-2022-144-supplement"), "exact"),
    ("canada_boreholes", ("src:gsc:", "src:ntgs:", "src:nrcan:", "src:cen:", "src:nordicana:"), "prefix"),
    ("soil_surveys", ("src:nrcs:", "src:aafc:", "src:nsidc:ggd601"), "prefix"),
    ("pangaea", ("src:pangaea:",), "prefix"),
    ("repository_discovery", ("src:discovery:",), "prefix"),
    ("other_repositories", ("src:adc:", "src:arcticdata:", "src:nsidc:", "src:ncdc:", "src:zenodo:", "src:dryad:", "src:figshare:",
                            "src:datacite:", "src:bolin:", "src:essd:", "src:ena:", "src:mgrast:", "src:gbif:"), "prefix"),
    # documents loaded by hpc/extract_tables_load.py are named src:doi:<doi>, or src:doc:<corpus>__<id> when the paper has no DOI;
    # a DOI cannot say which corpus the paper came from, so src:doi: counts as international literature
    ("russian_grey", ("src:doc:ru__", "src:ru:", "src:grey_ru:"), "prefix"),
    ("icop", ("src:doc:harvest_icop__", "src:icop:"), "prefix"),
    ("ipa_reports", ("src:doc:harvest_ipa_reports__", "src:ipa:"), "prefix"),
    ("awi_reports", ("src:doc:bzpm__", "src:bzpm:", "src:awi:"), "prefix"),
    ("engineering_registries", ("src:rgf:", "src:rosgeolfond:"), "prefix"),
    ("international_literature", ("src:doc:lit__", "src:doi:", "src:lit:", "src:paper:"), "prefix"),
]
JOB_RULES = [   # job-name pattern -> channels (a job may serve several)
    (r"^psdb_pangaea", ["pangaea"]), (r"^psdb_(adc|ncdc|nsidc|zenodo|datacite)", ["other_repositories"]),
    (r"^psdb_compil", ["compilations"]), (r"^psdb_canada", ["canada_boreholes"]), (r"^psdb_soils?", ["soil_surveys"]),
    (r"^psdb_(discover|screen_disc)", ["repository_discovery"]),
    (r"^psdb_(abstracts|screen_abs|pdfs|extract_text|snowball|tdm|fetch_tdm|manual)", ["international_literature"]),
    (r"^psdb_screen_full", ["international_literature", "icop", "ipa_reports", "awi_reports", "russian_grey"]),
    (r"^psdb_(ru_|dissercat)", ["russian_grey"]), (r"^psdb_icop", ["icop"]), (r"^psdb_ipa", ["ipa_reports"]), (r"^psdb_bzpm", ["awi_reports"]),
    (r"^psdb_(scope|counts|status|pangaea_adapter|setup)", ["all"]),
]


# ----------------------------------------------------------------------------------------------- readers
class Ctx:
    def __init__(self, root, data, out_dir):
        self.root, self.data, self.out = Path(root), Path(data), Path(out_dir)
        self.read = {}                                         # path -> mtime of every input that was opened
        self._cache = {}

    def f(self, *parts):
        return self.root.joinpath(*parts)

    def seen(self, p):
        p = Path(p)
        try:
            self.read[str(p)] = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except OSError:
            pass

    def rows(self, path, pred=None):
        """Rows of a CSV as dicts (None when the file does not exist). Cached; `pred` filters."""
        p = Path(path)
        if not p.exists():
            return None
        key = str(p)
        if key not in self._cache:
            with open(p, encoding="utf-8", errors="replace", newline="") as fh:
                self._cache[key] = list(csv.DictReader(fh))
            self.seen(p)
        rows = self._cache[key]
        return rows if pred is None else [r for r in rows if pred(r)]

    def jsonl(self, path):
        p = Path(path)
        if not p.exists():
            return None
        key = "j:" + str(p)
        if key not in self._cache:
            out = []
            with open(p, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass                                # a half-written last line
            self._cache[key] = out
            self.seen(p)
        return self._cache[key]

    def json(self, path):
        p = Path(path)
        if not p.exists():
            return None
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        self.seen(p)
        return j

    def screen_full(self, corpus):
        """Counter of full-text answers for one corpus label in hpc/out/screen_fulltext.jsonl (None if the file is missing)."""
        rows = self.jsonl(self.out / "screen_fulltext.jsonl")
        if rows is None:
            return None
        last = {}
        for r in rows:
            if r.get("corpus") == corpus or str(r.get("doc_id", "")).startswith(corpus + ":"):
                last[r["doc_id"]] = r.get("has_sample_tables", "")
        return collections.Counter(last.values())


def S(n=None, note=""):
    return {"n": n, "note": note}


def nfiles(d, pattern="*"):
    d = Path(d)
    return sum(1 for _ in d.glob(pattern)) if d.is_dir() else None


def ndirs_with_data(d, skip=("_metadata",), meta_suffix=(".xml", ".json")):
    """Subfolders of d holding at least one file that is not metadata (a dataset whose data were downloaded)."""
    d = Path(d)
    if not d.is_dir():
        return None
    n = 0
    for e in os.scandir(d):
        if e.is_dir() and e.name not in skip:
            try:
                if any(f.is_file() and not f.name.lower().endswith(meta_suffix) and not f.name.startswith("metainfo") for f in os.scandir(e.path)) or \
                        any(g.is_file() for s in os.scandir(e.path) if s.is_dir() for g in os.scandir(s.path)):
                    n += 1
            except OSError:
                pass
    return n


def yl(counter):
    return None if counter is None else sum(counter.get(k, 0) for k in YL)


def extracted_docs(X, corpus):
    """Documents of one corpus that went through hpc/extract_tables_*.py: (n, note), or (None, why). The stages write
    $DATA/extract_tables/tables/<corpus>__<id>.json (tables found) and mappings/<corpus>__<id>.jsonl (LLM column mapping, checked by code);
    the corpus is the prefix of the file name (safe_name of the doc_id 'corpus:id'). The mapped documents are counted when the
    mapping folder exists, else the documents with tables."""
    base = X.data / "extract_tables"
    if not base.is_dir():
        return None, "table extraction has not run (no $DATA/extract_tables folder)"
    def stems(sub):
        d = base / sub
        if not d.is_dir():
            return None
        return {p.stem for p in d.rglob("*") if p.is_file() and p.name.startswith(corpus + "__")}
    mapped, tables = stems("mappings"), stems("tables")
    if mapped is not None:
        return len(mapped), f"documents with a checked column mapping in $DATA/extract_tables/mappings ({len(tables or [])} have tables)"
    if tables is not None:
        return len(tables), "documents with tables found in $DATA/extract_tables/tables (mapping not run yet)"
    return None, "no tables/ or mappings/ folder in $DATA/extract_tables"


# --------------------------------------------------------------------------------------------- collectors
def c_pangaea(X):
    cand = X.rows(X.f("harvest_databases", "pangaea_candidates.csv"))
    raw = X.f("harvest_databases", "raw", "pangaea")
    got = None
    if raw.is_dir():
        got = sum(1 for e in os.scandir(raw) if e.is_dir() and any(f.name.lower().endswith(".tab") for f in os.scandir(e.path)))
    summ = X.json(X.out / "summary_pangaea_adapter.json")
    ex = (summ or {}).get("stats", {}).get("loaded")
    return {
        "found": S(None if cand is None else len(cand), "PANGAEA records evaluated by the search + classification (harvest_databases/pangaea_candidates.csv)"),
        "relevant": S(None if cand is None else sum(1 for r in cand if r.get("decision") == "include"),
                      "decision = include (context, parent and exclude records are not counted)"),
        "obtained": S(got, "dataset folders under harvest_databases/raw/pangaea with a .tab data file"),
        "screened": S(None, "not applicable: structured data, no document screening"),
        "extracted": S(ex, "datasets converted by hpc/pangaea_adapter.py (summary_pangaea_adapter.json: stats.loaded)" if ex is not None
                       else "hpc/out/summary_pangaea_adapter.json not found"),
    }


def c_repos(X):
    sets = {"Arctic Data Center": ("adc_candidates.csv", "arcticdata"), "NSIDC": ("nsidc_candidates.csv", "nsidc"),
            "NCDC/NIEER": ("ncdc_candidates.csv", "ncdc"), "DataCite (Zenodo and others)": ("datacite_candidates.csv", "datacite")}
    found = rel = obt = 0
    detail, any_found, any_raw = {}, False, False
    for name, (fn, rawdir) in sets.items():
        rows = X.rows(X.f("harvest_databases", fn))
        o = ndirs_with_data(X.f("harvest_databases", "raw", rawdir))
        d = {"found": None if rows is None else len(rows),
             "relevant": None if rows is None else sum(1 for r in rows if r.get("decision") in ("include", "include_undescribed")),
             "obtained": o}
        detail[name] = d
        if rows is not None:
            any_found = True
            found += len(rows)
            rel += d["relevant"]
        if o is not None:
            any_raw = True
            obt += o
    return {
        "found": S(found if any_found else None, "rows of the four candidate lists (ADC, NSIDC, NCDC, DataCite); DataCite overlaps PANGAEA and ADC and is not de-duplicated here"),
        "relevant": S(rel if any_found else None, "decision = include or include_undescribed"),
        "obtained": S(obt if any_raw else None, "dataset folders with downloaded data files under harvest_databases/raw/{arcticdata,nsidc,ncdc,datacite}"),
        "screened": S(None, "not applicable: structured data"),
        "extracted": S(None, "no adapter for these repositories yet (profiles only: harvest_databases/profiles)"),
        "detail": detail,
    }


def c_compilations(X):
    src = X.f("hpc", "compilations_adapter.py")
    names = None
    if src.exists():
        names = sorted(set(re.findall(r'^[A-Z]+_SRC(?:, [A-Z_]+)? = "(src:[^"]+)"', src.read_text(encoding="utf-8", errors="replace"), re.M)))
        X.seen(src)
    raws = ("bolin/10.17043_palmtag-2022-pedon-1", "zenodo/10.5281_zenodo.18483492", "karjalainen2022/essd-2022-144", "pangaea/940078")
    have = [(X.f("harvest_databases", "raw", *r.split("/")).exists()) for r in raws]
    summ = X.json(X.out / "summary_compilations.json")
    comps = (summ or {}).get("compilations")
    return {
        "found": S(None if names is None else len(names), "compilations named in hpc/compilations_adapter.py (Palmtag 2022, PermHg soil, IRYP v2, Karjalainen 2022)"),
        "relevant": S(None if names is None else len(names), "all four are sample-level or site-level compilations of permafrost material"),
        "obtained": S(sum(have), "raw folders present under harvest_databases/raw (of the four above)"),
        "screened": S(None, "not applicable: structured data"),
        "extracted": S(None if comps is None else len(comps), "compilations processed by the adapter (summary_compilations.json)" if comps is not None
                       else "hpc/out/summary_compilations.json not found"),
    }


def _manifest_stage(X, fn, label):
    m = X.rows(X.out / fn)
    if m is None:
        return None, None, f"hpc/out/{fn} not found"
    ids = {r.get("source_id") for r in m if r.get("source_id")}
    got = {r.get("source_id") for r in m if r.get("source_id") and (r.get("sha256") or r.get("status") in OKSET)}
    return len(ids), len(got), f"distinct source_id in hpc/out/{fn} ({label}); obtained = with a downloaded file"


def c_canada(X):
    found, got, note = _manifest_stage(X, "manifest_canada.csv", "GSC open files, NRCan PIN, NTGS reports")
    summ = X.json(X.out / "summary_canada.json")
    srcs = (summ or {}).get("sources")
    return {
        "found": S(found, note), "relevant": S(found, "all targeted Canadian sources are borehole / geotechnical permafrost data"),
        "obtained": S(got, "sources with at least one downloaded file"),
        "screened": S(None, "not applicable: structured data"),
        "extracted": S(None if srcs is None else sum(1 for v in srcs.values() if v.get("source_id")), "sources converted by hpc/canada_adapter.py (summary_canada.json)"
                       if srcs is not None else "hpc/out/summary_canada.json not found"),
    }


def c_soils(X):
    found, got, note = _manifest_stage(X, "manifest_soils.csv", "KSSL, CanSIS NPDB, IIASA Russia soils")
    summ = X.json(X.out / "summary_soils.json")
    srcs = (summ or {}).get("sources") if isinstance(summ, dict) else None
    return {
        "found": S(found, note if found is not None else note + " (being built: hpc/fetch_soils.py)"),
        "relevant": S(found, "targeted soil-survey databases"), "obtained": S(got, "sources with at least one downloaded file"),
        "screened": S(None, "not applicable: structured data"),
        "extracted": S(None if srcs is None else len(srcs), "sources converted by hpc/soils_adapter.py (summary_soils.json)" if srcs is not None
                       else "hpc/out/summary_soils.json not found (being built)"),
    }


def c_discovery(X):
    cand = X.rows(X.out / "discovery_candidates.csv")
    scr = X.rows(X.out / "discovery_screened.csv")
    man = X.rows(X.out / "manifest_discovery.csv")
    dl = None if man is None else len({(r.get("repo"), r.get("dataset_id")) for r in man if r.get("sha256")})
    return {
        "found": S(None if cand is None else len(cand), "new candidate datasets (not held by the project) in hpc/out/discovery_candidates.csv"
                   if cand is not None else "hpc/out/discovery_candidates.csv not found (being built)"),
        "relevant": S(None if scr is None else sum(1 for r in scr if (r.get("sample_data") or "").lower() in YL),
                      "LLM screening of the candidates: sample_data yes + likely (discovery_screened.csv)" if scr is not None
                      else "candidates not screened yet (hpc/screen_discovery.py)"),
        "obtained": S(dl, "datasets with downloaded files in hpc/out/manifest_discovery.csv" if dl is not None else "hpc/out/manifest_discovery.csv not found"),
        "screened": S(None, "not applicable: structured data (documents go to the text pipeline)"),
        "extracted": S(None, "no adapter yet: the profile stage only lists formats (discovery_formats.csv)"),
    }


def c_lit(X):
    inv = X.rows(X.f("harvest_literature", "inventory.csv"))
    sa = X.jsonl(X.out / "screen_abstracts.jsonl")
    rel = None
    note = "hpc/out/screen_abstracts.jsonl not found"
    if sa is not None:
        last = {r.get("doc_id"): r.get("sample_data") for r in sa}
        rel, note = sum(1 for v in last.values() if v in YL), "LLM abstract screening: sample_data yes + likely (screen_abstracts.jsonl)"
    elif inv is not None:
        rel, note = sum(1 for r in inv if r.get("relevance_tier") in ("A_likely_sample_data", "B_possible")), \
            "agent 4's inventory tiers A + B (the abstract screening file is not there yet)"
    ids = set()
    seen_any = False
    for fn, key in (("pdf_manifest.csv", "doc_id"), ("tdm_manifest.csv", "doc_id")):
        m = X.rows(X.out / fn)
        if m is not None:
            seen_any = True
            ids |= {r.get(key) or r.get("inventory_id") for r in m if (r.get("status") in OKSET) and (r.get(key) or r.get("inventory_id"))}
    texts = nfiles(X.data / "text" / "lit", "*.txt")
    obtained = len(ids) if seen_any else texts
    ext = X.f("harvest_literature", "extraction")
    nex, nex_note = extracted_docs(X, "lit")
    if nex is None and ext.is_dir():
        nex = sum(1 for e in os.scandir(ext) if e.is_dir())
        nex_note = "paper folders in harvest_literature/extraction (first-pass prototype extractions; hpc/extract_tables has not run)"
    return {
        "found": S(None if inv is None else len(inv), "rows of harvest_literature/inventory.csv (OpenAlex, Crossref, Semantic Scholar, seeds)"),
        "relevant": S(rel, note),
        "obtained": S(obtained, "distinct papers with a PDF/text in hpc/out/pdf_manifest.csv + tdm_manifest.csv (status ok)" if seen_any
                      else ("text files in $DATA/text/lit" if texts is not None else "no manifest and no text folder found")),
        "screened": S(yl(X.screen_full("lit")), "full-text screen, corpus lit: has_sample_tables yes + likely" if X.screen_full("lit") is not None
                      else "hpc/out/screen_fulltext.jsonl not found"),
        "extracted": S(nex, nex_note),
    }


def c_ru(X):
    g = X.f("harvest_grey_ru")
    inv = X.rows(g / "inventory_all.csv")
    summ = X.json(X.out / "summary_ru_inventory.json")
    if inv is None:
        raw = X.rows(g / "data" / "rgf_reports.csv")
        return {"found": S(None, "harvest_grey_ru/inventory_all.csv not built yet (python hpc/ru_inventory.py)"),
                "relevant": S(None, "needs the inventory"), "obtained": S(None, "needs the inventory"), "screened": S(None, "needs the texts"),
                "extracted": S(None, "needs the texts")}
    sa = X.jsonl(X.out / "screen_ru_abstracts.jsonl")
    passed = sum(1 for r in inv if r.get("prefilter") in ("strong", "weak"))
    if sa is not None:
        last = {r.get("id"): r.get("sample_data") for r in sa}
        rel = S(sum(1 for v in last.values() if v in YL), f"LLM abstract screening yes + likely ({len(last)} of {passed} prefilter-passed records screened)")
    else:
        rel = S(None, f"LLM abstract screening not run yet (keyword prefilter passed {passed} of {len(inv)})")
    man = X.rows(X.out / "ru_pdf_manifest.csv")
    ids = None if man is None else {r.get("id") for r in man if r.get("status") in OKSET}
    ex = X.f("harvest_grey_ru", "extract", "out")
    nb = nfiles(ex, "*.bundle.json")
    nex, nex_note = extracted_docs(X, "ru")
    if nex is None and nb:
        nex, nex_note = nb, "hand-checked prototype bundles P1-P3 in harvest_grey_ru/extract/out; hpc/extract_tables has not run on the ru corpus"
    sc = X.screen_full("ru")
    by = collections.Counter(r["channel"] for r in inv)
    return {
        "found": S(len(inv), "unique documents in harvest_grey_ru/inventory_all.csv after de-duplication across channels"
                   + (f" ({summ['source_records']} source records)" if summ and summ.get("source_records") else "")),
        "relevant": rel,
        "obtained": S(None if ids is None else len(ids), "PDFs fetched (or adopted) in hpc/out/ru_pdf_manifest.csv, plus CyberLeninka article texts (ok_html)"
                      if ids is not None else "hpc/out/ru_pdf_manifest.csv not found: downloads not run (python hpc/fetch_ru.py)"),
        "screened": S(yl(sc), "full-text screen, corpus ru: yes + likely" if sc is not None else "hpc/out/screen_fulltext.jsonl not found"),
        "extracted": S(nex, nex_note),
        "detail": {"found_by_primary_channel": dict(by),
                   "prefilter": dict(collections.Counter(r["prefilter"] for r in inv)),
                   "fulltext_availability": dict(collections.Counter(r["fulltext"] for r in inv)),
                   "abstract_screen_answers": None if sa is None else dict(collections.Counter(r.get("sample_data") for r in sa)),
                   "obtained_by_status": None if man is None else dict(collections.Counter(r.get("status") for r in man)),
                   "full_text_screen_answers": None if sc is None else dict(sc)},
    }


def c_icop(X):
    man = X.rows(X.f("harvest_icop", "data", "manifest.csv"))
    sc = X.screen_full("harvest_icop")
    ex = extracted_docs(X, "harvest_icop")
    return {
        "found": S(None if man is None else len(man), "PDF files listed in harvest_icop/data/manifest.csv (volumes and chunks of ICOP 1963-2024, EUCOP)"),
        "relevant": S(None, "no abstract-level screening: the volumes carry no abstracts; they are screened on full text"),
        "obtained": S(None if man is None else sum(1 for r in man if r.get("status") in ("ok", "ok_split")), "manifest rows with status ok / ok_split"),
        "screened": S(yl(sc), "full-text screen, corpus harvest_icop: yes + likely" if sc is not None else "hpc/out/screen_fulltext.jsonl not found"),
        "extracted": S(*ex),
    }


def c_ipa(X):
    fl = X.rows(X.f("harvest_ipa_reports", "logs", "fetch_log.csv"))
    sc = X.screen_full("harvest_ipa_reports")
    ex = extracted_docs(X, "harvest_ipa_reports")
    return {
        "found": S(None if fl is None else len(fl), "documents in harvest_ipa_reports/logs/fetch_log.csv (country, council and Frozen Ground reports)"),
        "relevant": S(None, "no abstract-level screening: the reports are screened on full text"),
        "obtained": S(None if fl is None else sum(1 for r in fl if (r.get("status") or "").lower() in OKSET or r.get("sha256")),
                      "fetch_log rows with a downloaded file (status ok or a sha256)"),
        "screened": S(yl(sc), "full-text screen, corpus harvest_ipa_reports: yes + likely" if sc is not None else "hpc/out/screen_fulltext.jsonl not found"),
        "extracted": S(*ex),
    }


def c_bzpm(X):
    vol = X.rows(X.out / "bzpm_volumes.csv")
    sel = X.rows(X.out / "bzpm_selected.csv")
    man = X.rows(X.out / "bzpm_pdf_manifest.csv")
    pdfs = nfiles(X.data / "pdf" / "bzpm", "*.pdf")
    sc = X.screen_full("bzpm")
    ex = extracted_docs(X, "bzpm")
    obt = pdfs if pdfs is not None else (None if man is None else len({r.get("volume") for r in man if r.get("sha256")}))
    return {
        "found": S(None if vol is None else len(vol), "volumes in hpc/out/bzpm_volumes.csv (EPIC OAI-PMH)" if vol is not None
                   else "hpc/out/bzpm_volumes.csv not found (being built: hpc/harvest_bzpm.py list)"),
        "relevant": S(None if sel is None else len(sel), "volumes selected by the lexical rules + LLM title screening (bzpm_selected.csv)" if sel is not None
                      else "selection not run yet"),
        "obtained": S(obt, "PDFs in $DATA/pdf/bzpm" if pdfs is not None else "volumes with a sha256 in bzpm_pdf_manifest.csv"),
        "screened": S(yl(sc), "full-text screen, corpus bzpm: yes + likely" if sc is not None else "not screened yet (screen_fulltext.sbatch lists $DATA/text/bzpm)"),
        "extracted": S(*ex),
    }


def c_eng(X):
    inv = X.rows(X.f("harvest_grey_ru", "inventory_all.csv"))
    raw = X.rows(X.f("harvest_grey_ru", "data", "rgf_reports.csv"))
    if inv is not None:
        rg = [r for r in inv if "rgf" in r["channels_all"].split(";")]
        found = S(len(rg), "Rosgeolfond report cards (reports.geologyscience.ru mirror) in harvest_grey_ru/inventory_all.csv")
        prefilter = sum(1 for r in rg if r["prefilter"] in ("strong", "weak"))
        sa = X.jsonl(X.out / "screen_ru_abstracts.jsonl")
        if sa is not None:
            ids = {r["id"] for r in rg}
            last = {r.get("id"): r.get("sample_data") for r in sa if r.get("id") in ids}
            rel = S(sum(1 for v in last.values() if v in YL), f"LLM title screening yes + likely ({len(last)} of {prefilter} prefilter-passed report titles screened)")
        else:
            rel = S(None, f"not screened yet (keyword prefilter passed {prefilter} of {len(rg)} report titles)")
    elif raw is not None:
        found = S(len({r.get("rgf_no") for r in raw}), "unique report numbers in harvest_grey_ru/data/rgf_reports.csv (inventory not built yet)")
        rel = S(None, "needs the inventory and the title screening")
    else:
        found, rel = S(None, "harvest_grey_ru/data/rgf_reports.csv not found"), S(None, "needs the catalogue")
    return {
        "found": found, "relevant": rel,
        "obtained": S(0 if (inv is not None or raw is not None) else None,
                      "Rosgeolfond copies are issued on official request only; the catalogue card server is unreachable from AWI. No file can be fetched by a script"),
        "screened": S(None, "no full text"), "extracted": S(None, "no full text"),
        "note": "NICA, GISOGD and the territorial geological funds were looked at (harvest_grey_ru/repositories.md section 4): request only or commercial.",
    }


COLLECTORS = [
    ("pangaea", "PANGAEA", "structured", c_pangaea),
    ("other_repositories", "Other data repositories (Arctic Data Center, Zenodo, NCDC, NSIDC, DataCite)", "structured", c_repos),
    ("compilations", "Published compilations", "structured", c_compilations),
    ("canada_boreholes", "Canadian boreholes", "structured", c_canada),
    ("soil_surveys", "Soil-survey databases (being built)", "structured", c_soils),
    ("repository_discovery", "Repository discovery (being built)", "structured", c_discovery),
    ("international_literature", "International literature", "documents", c_lit),
    ("russian_grey", "Russian grey literature", "documents", c_ru),
    ("icop", "ICOP proceedings", "documents", c_icop),
    ("ipa_reports", "IPA country reports", "documents", c_ipa),
    ("awi_reports", "AWI report series, BzPM (being built)", "documents", c_bzpm),
    ("engineering_registries", "Engineering registries", "documents", c_eng),
]


# -------------------------------------------------------------------------------------------------- database
def channel_of(sid):
    for ch, pats, mode in SOURCE_RULES:
        if (mode == "exact" and sid in pats) or (mode == "prefix" and any(sid.startswith(p) for p in pats)):
            return ch
    return "unassigned"


def db_counts(path):
    """-> (per-channel {sources, samples, measurements}, totals, unassigned examples) or (None, reason, None)."""
    p = Path(path)
    if not p.exists():
        return None, f"{p} not found", None
    try:
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=30)
        srcs = [r[0] for r in con.execute("SELECT source_id FROM source")]
        con.execute("CREATE TEMP TABLE t_map (source_id TEXT PRIMARY KEY, ch TEXT)")
        con.executemany("INSERT INTO t_map VALUES (?, ?)", [(s, channel_of(s)) for s in srcs])
        per = collections.defaultdict(lambda: {"sources": 0, "samples": 0, "measurements": 0})
        for s in srcs:
            per[channel_of(s)]["sources"] += 1
        for ch, n in con.execute("SELECT m.ch, COUNT(DISTINCT o.entity_id) FROM occurrence o JOIN t_map m ON m.source_id = o.source_id "
                                 "WHERE o.entity_kind = 'sample' GROUP BY m.ch"):
            per[ch]["samples"] = n
        for ch, n in con.execute("SELECT m.ch, COUNT(*) FROM measurement x JOIN t_map m ON m.source_id = x.source_id GROUP BY m.ch"):
            per[ch]["measurements"] = n
        tot = {"sources": len(srcs), "samples": con.execute("SELECT COUNT(*) FROM sample").fetchone()[0],
               "measurements": con.execute("SELECT COUNT(*) FROM measurement").fetchone()[0], "size_mb": round(p.stat().st_size / 1e6, 1),
               "modified": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        un = [s for s in srcs if channel_of(s) == "unassigned"]
        con.close()
        return dict(per), tot, un[:8]
    except sqlite3.Error as e:
        return None, f"{p}: {type(e).__name__}: {e}", None


def queue(user):
    try:
        out = subprocess.run(["squeue", "-u", user, "-h", "-o", "%j|%T|%M|%i"], capture_output=True, text=True, timeout=25)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    jobs = []
    for line in out.stdout.splitlines():
        parts = line.split("|")
        if len(parts) >= 4 and parts[0].startswith("psdb_"):
            chans = []
            for rx, ch in JOB_RULES:
                if re.search(rx, parts[0]):
                    chans = ch
                    break
            jobs.append({"name": parts[0], "state": parts[1], "elapsed": parts[2], "id": parts[3], "channels": chans})
    return jobs


# ----------------------------------------------------------------------------------------------------- main
def build(args):
    root = Path(args.root)
    data = Path(args.data) if args.data else Path(os.environ.get("DATA") or root / "_local_data")
    X = Ctx(root, data, root / "hpc" / "out")
    per, tot, unassigned = db_counts(args.db or root / "db" / "psdb.gpkg")
    jobs = None if args.no_squeue else queue(os.environ.get("USER") or os.environ.get("USERNAME") or "")
    only = set(args.channels.split(",")) if args.channels else None
    channels = []
    for cid, label, kind, fn in COLLECTORS:
        if only and cid not in only:
            continue
        before = set(X.read)
        try:
            c = fn(X)
            err = None
        except Exception as e:                                # noqa: BLE001 - one broken collector must not blank the dashboard
            c, err = {}, f"{type(e).__name__}: {e}"
        entry = {"id": cid, "label": label, "kind": kind}
        for st in ("found", "relevant", "obtained", "screened", "extracted"):
            entry[st] = c.get(st) or S(None, "collector failed" if err else "not available")
        if per is None:
            entry["loaded"] = {"sources": S(None, tot), "samples": S(None, tot)}
        else:
            d = per.get(cid, {"sources": 0, "samples": 0, "measurements": 0})
            entry["loaded"] = {"sources": S(d["sources"], f"sources in db/psdb.gpkg whose id matches the {cid} rules"),
                               "samples": S(d["samples"], "distinct samples with an occurrence in those sources"),
                               "measurements": S(d["measurements"], "measurement rows of those sources")}
        for k in ("detail", "note"):
            if k in c:
                entry[k] = c[k]
        if err:
            entry["error"] = err
        mine = [j for j in (jobs or []) if cid in j["channels"]]
        entry["jobs"] = None if jobs is None else mine
        entry["status"] = ("running" if any(j["state"] == "RUNNING" for j in mine) else "queued" if mine else "idle") if jobs is not None else "unknown"
        gaps = []
        rel, obt, scr = entry["relevant"]["n"], entry["obtained"]["n"], entry["screened"]["n"]
        if rel is not None and obt is not None and obt < rel:
            gaps.append(f"{rel - obt} judged relevant but not obtained")
        ls = entry["loaded"]["sources"]["n"]
        if ls == 0 and (obt or 0) > 0:
            gaps.append("data obtained, nothing loaded into the database yet")
        for st in ("found", "relevant", "obtained", "screened", "extracted"):
            if entry[st]["n"] is None and entry[st]["note"] and "not applicable" not in entry[st]["note"]:
                gaps.append(f"{st}: {entry[st]['note']}")
        entry["gaps"] = gaps
        new = [p for p in X.read if p not in before]
        entry["inputs"] = {Path(p).as_posix().replace(root.as_posix() + "/", ""): X.read[p] for p in new}
        channels.append(entry)
    out = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "generated_by": "hpc/pipeline_status.py",
        "root": str(root), "stage_definitions": STAGE_DEFS,
        "status_definition": "from squeue: running = a psdb_* job of the channel runs; queued = pending; idle = none in the queue; "
                             "unknown = squeue not available. 'gaps' are differences between the stages, never estimates.",
        "database": ({"path": str(args.db or root / "db" / "psdb.gpkg"), **tot, "unassigned_sources": per.get("unassigned", {}).get("sources", 0),
                      "unassigned_examples": unassigned}
                     if per is not None else {"path": str(args.db or root / "db" / "psdb.gpkg"), "present": False, "note": tot}),
        "source_rules": [{"channel": ch, "match": mode, "patterns": list(p)} for ch, p, mode in SOURCE_RULES],
        "jobs": jobs, "channels": channels,
    }
    return out


def show(out):
    rows = [["channel", "found", "relevant", "obtained", "screened", "extracted", "src", "samples", "status"]]
    f = lambda s: "-" if s["n"] is None else f"{s['n']:,}"
    for c in out["channels"]:
        rows.append([c["label"][:44], f(c["found"]), f(c["relevant"]), f(c["obtained"]), f(c["screened"]), f(c["extracted"]),
                     f(c["loaded"]["sources"]), f(c["loaded"]["samples"]), c["status"]])
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for k, r in enumerate(rows):
        print("  ".join(x.ljust(w[i]) if i == 0 else x.rjust(w[i]) for i, x in enumerate(r)))
        if k == 0:
            print("  ".join("-" * x for x in w))
    d = out["database"]
    print(f"\ndatabase: {d.get('sources', '-')} sources, {d.get('samples', '-')} samples, {d.get('measurements', '-')} measurements" if "sources" in d
          else f"\ndatabase: {d.get('note')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.environ.get("PSDB") or str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--data", default="", help="$DATA (bulk data: pdf/, text/); default env DATA")
    ap.add_argument("--db", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--channels", default="", help="comma list of channel ids (default all)")
    ap.add_argument("--no-squeue", action="store_true")
    ap.add_argument("--print", action="store_true", dest="show")
    args = ap.parse_args()
    out = build(args)
    path = Path(args.out) if args.out else Path(args.root) / "dashboard" / "pipeline.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    if args.show or sys.stdout.isatty():
        show(out)
    print("wrote", path)


if __name__ == "__main__":
    main()
