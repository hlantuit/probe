"""Build the Supplement of the PROBE ESSD data paper (authors' request 2026-10-29: a very comprehensive supplement).

Reads, read-only:
  db/psdb.gpkg (sqlite3 'file:...?mode=ro'), the release $DATA/release/probe_20261029 (analysis/, core/, dictionary/, products/,
  summary.json), hpc/out/* (scope_*.csv, site_obu_extent.csv, summary_*.json), hpc/scope_overrides.csv, hpc/extract_hold_docs.txt,
  dashboard/counts.json, nomenclature/vocab/*, schema/ddl/schema.sql, the code of the loaders (docstrings and constants only), and
  the verification records under --verif (audit/, audit_r4/, agentic/, pi_checks/,
   and paper/manual_numbers.json). The planted-error keys are used only to score recall and to keep the
  planted items out of the error tallies; nothing of them is written.
Writes $DATA/release/probe_20261029_supplement/:
  PROBE_ESSD_supplement.md      the document: one numbered section per supplement table (S1-S12)
  PROBE_ESSD_supplement.docx    the same as Word (python-docx; where it is missing, rerun with --docx-only on a machine that has it)
  supplement_sources.bib        BibTeX of every in-scope source (probe.Release.cite_text), supplement_sources.txt as a reference list
  tables/S*.csv                 the supplement tables (UTF-8)
  examples/probe_examples.py    the worked examples of S10, runnable against the release
  manifest.csv                  every file with its size and MD5
Never writes the database and starts no loader.

Run on Albedo (psdb env), then copy the folder to the laptop:
  source hpc/common.sh
  $PY release/build_supplement.py --verif /path/to/psdb_data/tmp_supplement/verif
Word only (laptop, python-docx):  python release/build_supplement.py --docx-only supplement_2026-10-29
"""
import argparse
import ast
import contextlib
import csv
import glob
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import statistics
import sys
import traceback
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOT_COMPUTED = []          # (section, what, why)
DOC = []                   # markdown lines of the document
MANIFEST = []
OUT = None
TAB = None

FAMILY_LABEL = {"organic_carbon": "carbon and nitrogen", "cryostratigraphy": "ground ice and cryostratigraphy",
                "sediment": "sediment properties", "water_chemistry_isotopes": "water chemistry and stable isotopes",
                "geochronology": "geochronology", "gases": "gases", "palaeoecology": "palaeoecology", "biology": "biology",
                "contaminants": "contaminants", "geotechnical_thermal": "geotechnical and thermal properties"}
ZONE_NAME = {4: "continuous", 3: "discontinuous", 2: "sporadic", 1: "isolated", 0: "outside the zones of the map"}
BINS = [(0.0, 0.3), (0.3, 1.0), (1.0, 2.0), (2.0, 5.0), (5.0, 10.0), (10.0, math.inf)]
BIN_LABEL = ["0-0.3 m", "0.3-1 m", "1-2 m", "2-5 m", "5-10 m", ">10 m"]
CHECKER = {"Jiaquan": "Jiaquan Zhuang", "Yiyang": "Yiyang Fan", "Suzann": "Suzann Ohl"}
PLANT_RX = re.compile(r"\bplant(?:s|ed)?\b(?![ _-](?:macrofossil|material|genera|remains|tissue|parts?\b|roots?\b|litter|matter))|plant key",
                      re.I)
PACKET_RX = re.compile(r"\b(?:pangaea|repository|literature|per_source|fixcheck|flagged)_\d{3}(?:_[A-Za-z0-9_]+)?\b|\b(?:SU|YI|JI|HC)\d{3}\b")


# ------------------------------------------------------------------------------------------------------------------ helpers
def fmt(x, d=1):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    if isinstance(x, (int,)) or (isinstance(x, float) and float(x).is_integer() and abs(x) >= 1000):
        return f"{int(x):,}"
    if isinstance(x, float):
        if x != 0 and abs(x) < 0.1:
            return f"{x:.3g}"
        return f"{x:,.{d}f}"
    try:
        import numpy as np
        if isinstance(x, np.integer):
            return f"{int(x):,}"
        if isinstance(x, np.floating):
            return fmt(float(x), d)
    except ImportError:
        pass
    return str(x)


def pct(k, n, d=1):
    return round(100.0 * k / n, d) if n else None


def wilson(k, n, z=1.96):
    if not n:
        return (None, None, None)
    p = k / n
    den = 1 + z * z / n
    cen = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round(100 * p, 1), round(100 * (cen - h) / den, 1), round(100 * (cen + h) / den, 1))


def ci_str(bounds):
    """'lo–hi' from two bounds; empty when they are missing"""
    b = [x for x in (bounds or []) if x is not None]
    return "–".join(str(x) for x in b) if len(b) == 2 else ""


def note_nc(section, what, why):
    NOT_COMPUTED.append((section, what, why))


def H(level, text):
    DOC.append("")
    DOC.append("#" * level + " " + text)
    DOC.append("")


def P(text):
    DOC.append(text.strip())
    DOC.append("")


def md_table(df, max_rows=None, cols=None):
    if df is None or len(df) == 0:
        return "(no rows)"
    d = df[cols] if cols else df
    if max_rows:
        d = d.head(max_rows)

    def cell(v):
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return ""
        try:
            import pandas as pd_
            if pd_.api.types.is_scalar(v) and pd_.isna(v):
                return ""
        except (ImportError, TypeError, ValueError):
            pass
        try:
            import numpy as np
            if isinstance(v, np.generic):
                v = v.item()
        except ImportError:
            pass
        if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
            v = int(v)
        s = fmt(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)
        return s.replace("|", "/").replace("\n", " ")
    lines = ["| " + " | ".join(str(c) for c in d.columns) + " |", "|" + "|".join("---" for _ in d.columns) + "|"]
    for r in d.itertuples(index=False):
        lines.append("| " + " | ".join(cell(v) for v in r) + " |")
    return "\n".join(lines)


NOT_COUNT = re.compile(r"pct|median|factor|p90|value_m|ratio|kappa|^value$|_m$|^q\d|^min$|^max$|^lat|^lon|ci95")


def write_csv(df, name):
    """CSV, UTF-8; float columns that only hold whole numbers (counts that pandas turned into floats) are written as integers"""
    df = df.copy()
    for col in df.columns:
        if df[col].dtype.kind == "f" and not NOT_COUNT.search(str(col)):
            s = df[col].dropna()
            if len(s) and (s == s.round()).all():
                df[col] = df[col].astype("Int64")
    p = TAB / f"{name}.csv"
    df.to_csv(p, index=False, encoding="utf-8")
    return p


def table(tid, title, df, intro, columns, show=None, show_rows=12, note=None):
    """write tables/<tid>.csv and the block of the document: title, 2-4 sentences, columns, key numbers (preview)."""
    name = tid if re.match(r"^S\d+[a-z]?_", tid) else tid
    write_csv(df, name)
    DOC.append(f"**Table {name.split('_')[0]}. {title}** (`tables/{name}.csv`, {fmt(len(df))} rows)")
    DOC.append("")
    P(intro)
    if columns:
        P("Columns: " + "; ".join(f"`{k}` {v}" for k, v in columns.items()) + ".")
    missing = [c for c in df.columns if c not in (columns or {})]
    if columns and missing:
        P("Further columns: " + ", ".join(f"`{c}`" for c in missing) + ".")
    if show is not None:
        P(md_table(show if isinstance(show, type(df)) else df, max_rows=show_rows))
    if note:
        P(note)


def jload(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_csv_rows(p):
    try:
        with open(p, encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return None


def region_of(lat, lon):
    """Coarse regions of the paper figures (figures/probe_style.py region_of)."""
    if lat is None or lon is None or (isinstance(lat, float) and math.isnan(lat)) or (isinstance(lon, float) and math.isnan(lon)):
        return "no position"
    lon = ((lon + 180) % 360) - 180
    if lat < 50 and 60 <= lon <= 125:
        return "High Asia"
    if -170 <= lon < -141 or lon < -170 and lat > 50:
        return "Alaska"
    if -141 <= lon < -60:
        return "Canada"
    if -60 <= lon < -10:
        return "Greenland & Iceland"
    if -10 <= lon < 60:
        return "Europe & Svalbard"
    if 60 <= lon < 90:
        return "West Siberia"
    if 90 <= lon < 125:
        return "Central Siberia"
    return "East Siberia & Chukotka"


COMPILATION_IDS = {"src:pangaea:940078", "src:zenodo:18483492"}
COMPILATION_PREFIX = ("src:bolin:", "src:essd:", "src:dataverse:", "src:msu:")
AGENCY_PREFIX = ("src:gsc:", "src:ntgs:", "src:nrcan:", "src:yukon:", "src:aafc:", "src:nrcs:", "src:kssl:", "src:nsidc:", "src:iiasa:")
LIT_PREFIX = ("src:doi:", "src:doc:", "src:lit", "src:icop:")
SOURCE_TYPE_RULE = ("compilation: published compilations loaded as their own source (src:bolin, src:essd, src:dataverse, src:msu, "
                    "PANGAEA 940078 (IRYP v2), Zenodo 18483492 (PermHg)); PANGAEA: every other src:pangaea dataset; agency database: "
                    "src:gsc, src:ntgs, src:nrcan, src:yukon, src:aafc, src:nrcs, src:nsidc; literature: tables extracted from papers, "
                    "theses and reports (src:doi, src:doc, src:icop); repository: everything else (Arctic Data Center, ESS-DIVE, wiDB, "
                    "ENA, MG-RAST and other repositories)")


def source_class(sid):
    if sid in COMPILATION_IDS or sid.startswith(COMPILATION_PREFIX):
        return "compilation"
    if sid.startswith("src:pangaea:"):
        return "PANGAEA"
    if sid.startswith(AGENCY_PREFIX):
        return "agency database"
    if sid.startswith(LIT_PREFIX):
        return "literature"
    return "repository"


def depth_bin(d):
    if d is None or (isinstance(d, float) and math.isnan(d)) or d < 0:
        return "no depth"
    for (t, b), lab in zip(BINS, BIN_LABEL):
        if t <= d < b:
            return lab
    return "no depth"


def year_of(s):
    if not isinstance(s, str):
        return None
    m = re.match(r"^\s*(\d{4})", s)
    if m and 1800 <= int(m.group(1)) <= 2030:
        return int(m.group(1))
    return None


def clean_text(s, n=500):
    s = re.sub(r"\*\*|`", "", s or "")
    s = PACKET_RX.sub("[packet]", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def ddl_comments(schema_sql):
    out, table_ = {}, None
    try:
        lines = Path(schema_sql).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        m = re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", line)
        if m:
            table_ = m.group(1)
            continue
        m = re.match(r"\s+(\w+)\s+(TEXT|REAL|INTEGER|BLOB)\b[^-]*(?:--\s*(.*))?$", line)
        if table_ and m and m.group(3):
            out[(table_, m.group(1))] = m.group(3).strip()
    return out


def docstring_of(path):
    try:
        return ast.get_docstring(ast.parse(Path(path).read_text(encoding="utf-8"))) or ""
    except (OSError, SyntaxError, ValueError):
        return ""


# ------------------------------------------------------------------------------------------------------------------ context
class Ctx:
    pass


def load_context(a):
    import pandas as pd
    X = Ctx()
    X.pd = pd
    X.psdb, X.data, X.rel, X.verif = Path(a.psdb), Path(a.data), Path(a.release), Path(a.verif)
    X.out_dir = X.psdb / "hpc" / "out"
    X.c = sqlite3.connect(f"file:{X.psdb / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    X.q = lambda s, p=(): X.c.execute(s, p).fetchall()
    X.summary = jload(X.rel / "summary.json") or {}
    an = X.rel / "analysis"
    X.samples = pd.read_parquet(an / "samples.parquet")
    X.var = pd.read_csv(X.rel / "dictionary" / "variables.csv")
    fams = sorted(X.summary.get("families", {}).keys()) or sorted(set(X.var.family.dropna()))
    parts = []
    for f in fams:
        p = an / f"{f}.parquet"
        if p.exists():
            d = pd.read_parquet(p)
            d["family"] = f
            parts.append(d)
    X.vals = pd.concat(parts, ignore_index=True)
    X.rel_sources = pd.read_parquet(an / "sources.parquet")
    X.inscope_smp = set(X.samples.sample_id)
    X.inscope_sites = set(X.samples.site_id)
    X.inscope_sf = set(X.samples.sf_id)
    X.inscope_src = set(X.rel_sources.source_id)
    X.src = pd.read_sql("SELECT * FROM source", X.c)
    X.src_ids = set(X.src.source_id)
    X.scope_src = pd.read_csv(X.out_dir / "scope_sources.csv", dtype=str, keep_default_na=False)
    X.overrides = [r for r in (read_csv_rows(X.psdb / "hpc" / "scope_overrides.csv") or []) if r.get("id") and not r["id"].startswith("#")]
    ext = pd.read_csv(X.out_dir / "site_obu_extent.csv")
    zp = ext.zone_at_point.fillna(0).astype(int)
    zb = ext.best_zone_within_tolerance.fillna(0).astype(int)
    X.site_zone = dict(zip(ext.site_id, zp.where(zp > 0, zb)))
    X.ext = ext
    # sample -> sources (in scope), long
    sp = X.samples[["sample_id", "site_id", "sf_id", "source_ids"]].copy()
    sp["source_id"] = sp.source_ids.fillna("").str.split("|")
    X.smp_src = sp.explode("source_id")
    X.smp_src = X.smp_src[X.smp_src.source_id.astype(bool)]
    X.counts = jload(X.psdb / "dashboard" / "counts.json") or {}
    X.ddl = ddl_comments(X.psdb / "schema" / "ddl" / "schema.sql")
    X.agentic = X.verif / "outgoing" / "audit" / "agentic"
    # sampling date of every in-scope sample: its collection date, else the start of its feature
    sfd = dict(X.q("SELECT sf_id, date_start FROM sampling_feature"))
    X.samples["year"] = [year_of(cd) or year_of(sfd.get(sf)) for cd, sf in zip(X.samples.collection_date, X.samples.sf_id)]
    X.samples["region"] = [region_of(la, lo) for la, lo in zip(X.samples.lat, X.samples.lon)]
    X.samples["zone"] = X.samples.site_id.map(X.site_zone).fillna(0).astype(int)
    X.samples["depth_bin"] = X.samples.depth_m.map(depth_bin)
    X.nval_smp = X.vals.groupby("sample_id").size()
    return X


# ------------------------------------------------------------------------------------------------------------------ S1 sources
def s1_sources(X):
    pd = X.pd
    H(2, "S1 Sources")
    sc = X.scope_src.set_index("source_id")
    ov = {r["id"]: r for r in X.overrides}
    smp_n = X.smp_src.groupby("source_id").sample_id.nunique()
    site_n = X.smp_src.groupby("source_id").site_id.nunique()
    val_n = X.vals.groupby("source_id").size()
    fam = X.vals.groupby("source_id").family.agg(lambda s: "|".join(sorted(set(s))))
    var_n = X.vals.groupby("source_id").variable_code.nunique()
    yrs = X.smp_src.merge(X.samples[["sample_id", "year"]], on="sample_id").groupby("source_id").year.agg(["min", "max"])
    db_vals = dict(X.q("SELECT source_id, COUNT(*) FROM measurement GROUP BY source_id"))
    db_smp = dict(X.q("SELECT source_id, COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind = 'sample' GROUP BY source_id"))
    rows = []
    s = X.src.set_index("source_id")
    for sid in sorted(X.inscope_src):
        r = s.loc[sid] if sid in s.index else None
        g = (lambda k: (None if r is None or (isinstance(r[k], float) and math.isnan(r[k])) else r[k]))
        scr = sc.loc[sid] if sid in sc.index else None
        y0, y1 = (yrs.loc[sid, "min"], yrs.loc[sid, "max"]) if sid in yrs.index else (None, None)
        rows.append({
            "source_id": sid, "citation": g("citation"), "doi": g("doi"), "url": g("handle_or_url"), "source_type": source_class(sid),
            "document_kind": g("source_type"), "is_compilation": int(g("is_compilation") or 0), "year": g("year"),
            "licence_code": g("licence_code"), "licence_note": g("licence_note"),
            "scope": scr["scope"] if scr is not None else None, "scope_confidence": scr["confidence"] if scr is not None else None,
            "scope_evidence": (ov[sid]["note"] if sid in ov else (scr["evidence"] if scr is not None else None)),
            "n_samples_in_scope": int(smp_n.get(sid, 0)), "n_sites_in_scope": int(site_n.get(sid, 0)),
            "n_values_in_scope": int(val_n.get(sid, 0)), "n_variables": int(var_n.get(sid, 0)), "families": fam.get(sid, ""),
            "sampling_years": (f"{int(y0)}-{int(y1)}" if y0 is not None and not (isinstance(y0, float) and math.isnan(y0)) else ""),
            "n_samples_database": int(db_smp.get(sid, 0)), "n_values_database": int(db_vals.get(sid, 0)),
            "parent_source_id": g("parent_source_id")})
    S = pd.DataFrame(rows).sort_values(["n_samples_in_scope", "source_id"], ascending=[False, True])
    X.S1 = S
    n = len(S)
    by = S.groupby("source_type").agg(sources=("source_id", "size"), samples=("n_samples_in_scope", "sum"),
                                       values=("n_values_in_scope", "sum")).reset_index().sort_values("samples", ascending=False)
    lic = S.licence_code.fillna("not recorded").value_counts().rename_axis("licence_code").reset_index(name="sources")
    tot_s = int(X.summary.get("samples_in_scope", len(X.samples)))
    top1 = S.n_samples_in_scope.iloc[0] if n else 0
    top10 = S.n_samples_in_scope.head(10).sum()
    P(f"The release of {X.summary.get('date', '')} holds {fmt(n)} sources in the permafrost scope: sources that report at least one "
      f"in-scope sample or value of the analysis layer. A sample reported by several sources counts once for each of them, so the "
      f"per-source sample counts add up to more than the {fmt(tot_s)} in-scope samples. The ten largest sources report "
      f"{fmt(pct(top10, tot_s))} % of the in-scope samples and the largest {fmt(pct(top1, tot_s))} %.")
    P("Source types follow one rule, applied to the source identifier: " + SOURCE_TYPE_RULE + ". The column `is_compilation` is the "
      "flag as the database stores it; it also marks agency and repository collections that bring many studies together.")
    P(md_table(by))
    P(md_table(lic))
    table("S01a_sources_in_scope", "Sources in the permafrost scope", S,
          "One row per in-scope source, sorted by the number of in-scope samples. The scope evidence is the rule evidence of the scope "
          "check (Sect. S6), or the note of the person's override where one decided the source. Values are those of the analysis layer "
          "(canonical units, questionable and bad values left out); the database columns count every record of the source.",
          {"source_id": "PROBE identifier", "citation": "citation as stored", "doi": "DOI", "url": "handle or URL",
           "source_type": "PANGAEA, repository, agency database, compilation or literature (rule above)",
           "document_kind": "dataset, database, journal_article, report, thesis, ...", "is_compilation": "flag in the database",
           "licence_code": "SPDX code or PROBE licence class", "licence_note": "licence note", "scope": "scope class of the source",
           "scope_confidence": "high, medium, low or override", "scope_evidence": "why", "n_samples_in_scope": "in-scope samples",
           "n_sites_in_scope": "sites of those samples", "n_values_in_scope": "values in the analysis layer",
           "n_variables": "distinct variables", "families": "variable families, '|'-separated",
           "sampling_years": "first and last year of sampling (collection date, else start of the feature)",
           "n_samples_database": "samples of the source in the whole database", "n_values_database": "measurements of the source in the "
           "whole database", "year": "publication year"}, show=S[["source_id", "source_type", "n_samples_in_scope",
                                                                               "n_sites_in_scope", "n_values_in_scope", "licence_code"]],
          show_rows=15)
    # out of scope
    agg_src = dict(X.q("SELECT source_id, COUNT(*) FROM aggregate GROUP BY source_id"))
    iv_src = dict(X.q("SELECT source_id, COUNT(*) FROM interval GROUP BY source_id"))
    rows = []
    for r in X.src.itertuples():
        if r.source_id in X.inscope_src:
            continue
        scr = sc.loc[r.source_id] if r.source_id in sc.index else None
        scope = scr["scope"] if scr is not None else "not classified"
        if scope != "permafrost_or_active_layer":
            reason = f"scope {scope}: " + (ov[r.source_id]["note"] if r.source_id in ov else (scr["evidence"] if scr is not None else ""))
        elif not db_smp.get(r.source_id):
            reason = ("permafrost scope, but no sample: " + ("summary values only" if agg_src.get(r.source_id) else
                      "logged intervals only" if iv_src.get(r.source_id) else "no sample, interval or summary value loaded"))
        else:
            reason = ("permafrost scope, but none of its samples is left after the feature, sample and map-extent rules "
                      "(Sect. S6), or its samples carry no value of the analysis layer and no in-scope occurrence")
        rows.append({"source_id": r.source_id, "citation": r.citation, "doi": r.doi, "source_type": source_class(r.source_id),
                     "document_kind": r.source_type, "scope": scope, "scope_confidence": scr["confidence"] if scr is not None else None,
                     "reason": clean_text(reason, 600), "n_samples_database": int(db_smp.get(r.source_id, 0)),
                     "n_values_database": int(db_vals.get(r.source_id, 0)), "n_summary_values": int(agg_src.get(r.source_id, 0)),
                     "n_intervals": int(iv_src.get(r.source_id, 0))})
    O = pd.DataFrame(rows).sort_values(["scope", "n_samples_database"], ascending=[True, False])
    bys = O.groupby("scope").agg(sources=("source_id", "size"), samples=("n_samples_database", "sum")).reset_index()
    table("S01b_sources_out_of_scope", "Sources in the database but not in the permafrost scope of the release", O,
          f"The database holds {fmt(len(X.src))} sources; {fmt(len(O))} are not in the release scope. They stay in the database and in "
          "core/ of the release, flagged by the scope files. The reason is the scope class and evidence of the scope check, or, for a "
          "permafrost source, why none of its records reached the analysis layer.",
          {"source_id": "PROBE identifier", "scope": "scope class of the source", "reason": "why it is not in the release scope",
           "n_samples_database": "samples in the database", "n_values_database": "measurements in the database",
           "n_summary_values": "summary values (aggregates)", "n_intervals": "logged intervals"}, show=bys)
    # BibTeX with the loader
    try:
        sys.path.insert(0, str(X.psdb / "release" / "probe_loader"))
        import probe
        R = probe.Release(X.rel)
        have = set(X.vals.source_id)
        extra = X.smp_src[~X.smp_src.source_id.isin(have)][["source_id"]]
        iv = R.intervals                                       # sources known only from logged intervals
        extra_iv = iv[~iv.source_id.isin(have | set(extra.source_id))][["source_id"]] if "source_id" in iv else extra.iloc[:0]
        sel = pd.concat([X.vals[["source_id"]], extra, extra_iv], ignore_index=True)
        bib = R.cite_text(sel, "bibtex")
        txt = R.cite_text(sel, "text")
        ncite = len(R.cite(sel))
        head = (f"% PROBE release {X.summary.get('date', '')}: the {ncite} sources of the permafrost scope, written by "
                f"release/build_supplement.py with probe.Release.cite_text (release/probe_loader/probe.py).\n"
                f"% Entries are @misc keyed on the PROBE source id; the citation as stored is in 'note': check authors and titles before use.\n"
                f"% Order: number of values (else samples) the source supports in the release, largest first.\n\n")
        (OUT / "supplement_sources.bib").write_text(head + bib + "\n", encoding="utf-8")
        (OUT / "supplement_sources.txt").write_text(txt + "\n", encoding="utf-8")
        P(f"`supplement_sources.bib` holds {fmt(ncite)} BibTeX entries, one per in-scope source, written with the release loader "
          f"(`probe.Release.cite_text`, format 'bibtex'): `@misc` entries keyed on the source identifier, with the stored citation in "
          f"`note`, the DOI and the year. `supplement_sources.txt` is the same list as plain references with DOI and licence. "
          f"{fmt(int(sum(1 for d in X.rel_sources.doi if isinstance(d, str) and d)))} of the sources carry a DOI.")
        if ncite != len(S):
            note_nc("S1", "BibTeX entry count", f"{ncite} entries against {len(S)} in-scope sources")
    except Exception as e:                                    # noqa: BLE001
        note_nc("S1", "BibTeX file", f"{type(e).__name__}: {e}")


# ------------------------------------------------------------------------------------------------------------------ S2 variables
def s2_variables(X):
    pd = X.pd
    H(2, "S2 Variables and units")
    v = X.var.copy()
    nsrc = X.vals.groupby("variable_code").source_id.nunique()
    dbn = dict(X.q("SELECT variable_code, COUNT(*) FROM measurement GROUP BY variable_code"))
    v["n_sources"] = v.code.map(nsrc).fillna(0).astype(int)
    v["n_values_database"] = v.code.map(dbn).fillna(0).astype(int)
    v = v.sort_values(["family", "n_values"], ascending=[True, False])
    used = v[v.n_values > 0]
    fam = used.groupby("family").agg(variables=("code", "size"), values=("n_values", "sum")).reset_index()
    P(f"The vocabulary defines {fmt(len(v))} variables in {fmt(v.family.nunique())} families (including the 'meta' family of "
      f"descriptors such as laboratory codes and dated material). {fmt(len(used))} variables carry values in the analysis layer of "
      f"the release, {fmt(int((v.n_values_database > 0).sum()))} in the whole database.")
    P(md_table(fam.sort_values("values", ascending=False)))
    table("S02a_variables", "Variable dictionary", v,
          "Every variable of the controlled vocabulary with its definition, family and canonical unit, and how often it is used. "
          "n_values and n_samples count the analysis layer (in scope, canonical unit, questionable and bad values left out); "
          "n_values_database counts every measurement row of the database, before the scope check.",
          {"code": "variable code", "label": "label", "definition": "definition", "canonical_unit": "canonical unit",
           "family": "family", "source_ref": "where the definition comes from", "n_values": "values in the analysis layer",
           "n_samples": "samples with a value in the analysis layer", "n_sources": "sources of those values",
           "n_values_database": "measurement rows in the database"},
          show=v.sort_values("n_values", ascending=False)[["code", "family", "canonical_unit", "n_values", "n_samples", "n_sources"]],
          show_rows=15)
    m = pd.read_sql("SELECT sample_id, variable_code, unit_as_given, unit_norm, value_num, value_norm, normalisation FROM measurement", X.c)
    m["in_scope"] = m.sample_id.isin(X.inscope_smp)
    ok = m.value_num.notna() & m.value_norm.notna() & (m.value_num != 0)
    m["ratio"] = (m.value_norm / m.value_num).where(ok)
    m["ua"] = m.unit_as_given.fillna("(none)")
    m["un"] = m.unit_norm.fillna("(not normalised)")

    def agg(g):
        r = g.ratio.dropna()
        return pd.Series({"n_values": len(g), "n_values_in_scope": int(g.in_scope.sum()), "n_variables": (g.variable_code.nunique() if "variable_code" in g else 1),
                          "factor_median": (round(float(r.median()), 6) if len(r) else None),
                          "factor_min": (round(float(r.min()), 6) if len(r) else None),
                          "factor_max": (round(float(r.max()), 6) if len(r) else None),
                          "normalisation_most_common": (g.normalisation.dropna().value_counts().index[0][:200]
                                                        if g.normalisation.notna().any() else None)})
    u = m.groupby(["ua", "un"]).apply(agg).reset_index().rename(columns={"ua": "unit_as_given", "un": "unit_norm"})
    u = u.sort_values("n_values", ascending=False)
    uv = m.groupby(["variable_code", "ua", "un"]).apply(agg).reset_index().rename(columns={"ua": "unit_as_given", "un": "unit_norm"})
    uv = uv.drop(columns=["n_variables"]).sort_values(["variable_code", "n_values"], ascending=[True, False])
    n_ident = int(m.normalisation.fillna("").str.startswith("identity").sum())
    n_not = int(m.unit_norm.isna().sum())
    P(f"The measurement table holds {fmt(len(m))} rows with {fmt(m.ua.nunique())} distinct units as given, normalised to "
      f"{fmt(m.unit_norm.nunique())} canonical units. {fmt(n_ident)} rows ({fmt(pct(n_ident, len(m)))} %) are relabelled without a "
      f"change of value ('identity'), and {fmt(n_not)} ({fmt(pct(n_not, len(m)))} %) carry no normalised unit (a unit the table does "
      f"not convert, a code or a text value). The factor is value_norm / value_num, computed row by row; where it varies within a "
      f"unit (molar masses of ions, variable-dependent scales) the minimum and maximum show it.")
    table("S02b_units", "Unit normalisation by unit as given", u,
          "Every unit as given in the measurement table, with the canonical unit it was normalised to, the factor that was applied and "
          "the number of values. Conversions are exact or relabelling only (Sect. 3.3 of the paper); a conversion that needs an "
          "assumption produces a separate derived value.",
          {"unit_as_given": "unit as the source prints it ('(none)': no unit)", "unit_norm": "canonical unit",
           "n_values": "measurement rows", "n_values_in_scope": "rows on in-scope samples", "n_variables": "variables with this unit",
           "factor_median": "median of value_norm / value_num", "factor_min": "smallest factor", "factor_max": "largest factor",
           "normalisation_most_common": "the normalisation note most rows carry"},
          show=u[["unit_as_given", "unit_norm", "n_values", "factor_median", "factor_min", "factor_max"]], show_rows=20)
    table("S02c_units_by_variable", "Unit normalisation by variable and unit as given", uv,
          "The same per variable: a unit as given can convert differently for different variables (a bare per mil read on the VSMOW "
          "scale for water isotopes and on VPDB for carbon, mmol/L converted with the molar mass of each ion).",
          {"variable_code": "variable", "unit_as_given": "unit as given", "unit_norm": "canonical unit", "n_values": "rows",
           "n_values_in_scope": "rows on in-scope samples", "factor_median": "median factor", "factor_min": "smallest factor",
           "factor_max": "largest factor", "normalisation_most_common": "most common normalisation note"})
    X.m = m


# ------------------------------------------------------------------------------------------------------------------ S3 vocabularies
SLOT_FIELDS = {
    "material_type": [("sample", "material_type_code"), ("interval", "host_material_code")],
    "sampling_feature_type": [("sampling_feature", "sf_type_code")],
    "ice_form": [("sample", "ice_form_code"), ("interval", "ice_form_code")],
    "ice_genesis": [("sample", "ice_genesis_code"), ("interval", "ice_genesis_code")],
    "ice_timing": [("sample", "ice_timing_code"), ("interval", "ice_timing_code")],
    "cryostructure": [("sample", "cryostructure_code"), ("interval", "cryostructure_code")],
    "location_accuracy": [("site", "location_accuracy_code"), ("sampling_feature", "location_accuracy_code")],
    "licence": [("source", "licence_code")],
    "permafrost_zone": [("site", "permafrost_zone_code")],
    "sampling_device": [("sampling_feature", "device_code"), ("sample", "collection_device_code")],
    "sediment_texture": [("interval", "texture_code")],
    "stratigraphic_unit": [("interval", "strat_unit_code")],
    "method": [("method", "method_code")],
}
OTHER_CODES = [("sample", "frozen_state"), ("interval", "frozen_state"), ("sample", "frozen_state_as_given"),
               ("position", "axis"), ("position", "unit"), ("sampling_feature", "depth_zero_ref"),
               ("site", "uncertainty_basis"), ("sampling_feature", "uncertainty_basis"), ("measurement", "censoring"),
               ("measurement", "statistic"), ("measurement", "qc_flag"), ("measurement", "uncertainty_kind"),
               ("sample", "sample_kind"), ("interval", "interval_kind"), ("sample", "ice_genesis_basis"),
               ("interval", "ice_genesis_basis"), ("identity_assertion", "relation"), ("identity_assertion", "confidence"),
               ("source", "source_type")]
FROZEN_DEF = {"frozen": "the source states the sample (or interval) was frozen", "unfrozen": "the source states it was not frozen",
              "partially_frozen": "the source states it was partly frozen", "unknown": "the source has a frozen-state field that says unknown",
              None: "the source says nothing about the frozen state"}


def scope_filter(X, tbl):
    if tbl == "sample":
        return "sample_id", X.inscope_smp
    if tbl in ("interval", "sampling_feature"):
        return "sf_id", X.inscope_sf
    if tbl == "site":
        return "site_id", X.inscope_sites
    if tbl == "source":
        return "source_id", X.inscope_src
    return None, None


def s3_vocab(X):
    pd = X.pd
    H(2, "S3 Vocabularies")
    vt = pd.read_sql("SELECT slot, code, label, definition, source_ref FROM vocab_term WHERE slot <> 'variable' ORDER BY slot, code", X.c)
    rows = []
    for slot, g in vt.groupby("slot"):
        fields = SLOT_FIELDS.get(slot, [])
        cnt_all, cnt_in = Counter(), Counter()
        for tbl, col in fields:
            key, keep = scope_filter(X, tbl)
            sel = f"SELECT {col}" + (f", {key}" if key else "") + f" FROM {tbl} WHERE {col} IS NOT NULL"
            for r in X.c.execute(sel):
                cnt_all[r[0]] += 1
                if key and r[1] in keep:
                    cnt_in[r[0]] += 1
        for r in g.itertuples():
            rows.append({"slot": slot, "code": r.code, "label": r.label, "definition": r.definition, "source_ref": r.source_ref,
                         "fields": "; ".join(f"{t}.{c}" for t, c in fields) or "(no coded field of the database uses this slot)",
                         "n_uses_database": cnt_all.get(r.code, 0) if fields else None,
                         "n_uses_in_scope": cnt_in.get(r.code, 0) if fields else None})
        for code in sorted(set(cnt_all) - set(g.code), key=str):
            rows.append({"slot": slot, "code": code, "label": None, "definition": "(code used in the database but not in the vocabulary)",
                         "source_ref": None, "fields": "; ".join(f"{t}.{c}" for t, c in fields), "n_uses_database": cnt_all[code],
                         "n_uses_in_scope": cnt_in.get(code, 0)})
    V = pd.DataFrame(rows)
    rows = []
    for tbl, col in OTHER_CODES:
        key, keep = scope_filter(X, tbl)
        cnt_all, cnt_in = Counter(), Counter()
        for r in X.c.execute(f"SELECT {col}" + (f", {key}" if key else "") + f" FROM {tbl}"):
            cnt_all[r[0]] += 1
            if key and r[1] in keep:
                cnt_in[r[0]] += 1
        top = cnt_all.most_common(25 if col == "depth_zero_ref" else 200)
        for code, n in top:
            d = FROZEN_DEF.get(code) if col == "frozen_state" else None
            rows.append({"field": f"{tbl}.{col}", "code": code if code is not None else "(empty)",
                         "field_definition": X.ddl.get((tbl, col), ""), "definition": d, "n_uses_database": n,
                         "n_uses_in_scope": cnt_in.get(code, 0) if key else None})
        if col == "depth_zero_ref" and len(cnt_all) > 25:
            rows.append({"field": f"{tbl}.{col}", "code": f"({len(cnt_all) - 25} further statements)", "field_definition": "",
                         "definition": None, "n_uses_database": sum(n for c, n in cnt_all.items()) - sum(n for _, n in top),
                         "n_uses_in_scope": None})
    O = pd.DataFrame(rows)
    by = V.groupby("slot").agg(codes=("code", "size"), used_codes=("n_uses_database", lambda s: int((s.fillna(0) > 0).sum()))).reset_index()
    P(f"Every coded field of PROBE is controlled by a vocabulary slot ({fmt(vt.slot.nunique())} slots and {fmt(len(vt))} terms besides "
      f"the variables of S2), or by a short list of codes defined in the schema. The tables give each code, its label and "
      f"definition, and how often it is used in the database and on the in-scope records of the release.")
    P(md_table(by))
    table("S03a_vocabulary_terms", "Vocabulary terms and their use", V,
          "Materials, sampling-feature types, ice form, ice genesis, ice timing and cryostructure, location-accuracy classes, licences, "
          "permafrost zones, sampling devices, sediment textures, stratigraphic units and methods. The cryostructures follow "
          "Andersen et al. (2026), the textures the USDA classes, the licences SPDX where one applies.",
          {"slot": "vocabulary slot", "code": "code", "label": "label", "definition": "definition", "source_ref": "reference",
           "fields": "database fields that hold the code", "n_uses_database": "rows using the code", "n_uses_in_scope":
           "rows on in-scope records (samples, their features and sites, in-scope sources)"},
          show=V[V.slot.isin(["material_type", "location_accuracy", "licence"])][["slot", "code", "label", "n_uses_database",
                                                                                   "n_uses_in_scope"]], show_rows=40)
    table("S03b_other_codes", "Codes defined by the schema: frozen state, depth axes and references, censoring, statistics, flags",
          O, "Coded fields that have no vocabulary slot: the frozen state of samples and intervals as the source states it, the "
          "axes and units of positions, the zero of the depth axis stated per sampling feature (the 25 most frequent statements), the "
          "basis of a location radius, censoring, statistics, QC flags, kinds of uncertainty and sample, the basis of an ice genesis "
          "and the identity relations. The field definition is the comment of the schema.",
          {"field": "table.column", "code": "code ('(empty)': no value)", "field_definition": "comment of schema/ddl/schema.sql",
           "definition": "definition of the code where the schema gives one", "n_uses_database": "rows",
           "n_uses_in_scope": "rows on in-scope records"},
          show=O[O.field.isin(["sample.frozen_state", "position.axis"])][["field", "code", "n_uses_database", "n_uses_in_scope"]])


# ------------------------------------------------------------------------------------------------------------------ S4 locations
def unc_bin(u):
    if u is None or (isinstance(u, float) and math.isnan(u)):
        return "not stated"
    for lim, lab in ((10, "<= 10 m"), (100, "10-100 m"), (1000, "100 m-1 km"), (5000, "1-5 km"), (10000, "5-10 km"), (50000, "10-50 km")):
        if u <= lim:
            return lab
    return "> 50 km"


UNC_ORDER = ["<= 10 m", "10-100 m", "100 m-1 km", "1-5 km", "5-10 km", "10-50 km", "> 50 km", "not stated"]


def s4_locations(X):
    pd = X.pd
    H(2, "S4 Locations and their uncertainty")
    site = pd.read_sql("SELECT site_id, lat, lon, location_accuracy_code, location_uncertainty_m, uncertainty_basis, "
                       "known_only_from_literature FROM site", X.c)
    site["in_scope"] = site.site_id.isin(X.inscope_sites)
    site["region"] = [region_of(a, b) for a, b in zip(site.lat, site.lon)]
    site["unc_bin"] = site.location_uncertainty_m.map(unc_bin)
    st = site[site.in_scope]
    types = X.smp_src.assign(t=X.smp_src.source_id.map(source_class))[["site_id", "t"]].drop_duplicates()
    stt = st.merge(types, on="site_id", how="left")

    def dist(df, by):
        tab = df.pivot_table(index=by, columns="unc_bin", values="site_id", aggfunc="nunique", fill_value=0)
        tab = tab.reindex(columns=[c for c in UNC_ORDER if c in tab.columns])
        q = df.groupby(by).location_uncertainty_m.describe(percentiles=[.5, .9])[["count", "50%", "90%"]]
        tab["sites"] = df.groupby(by).site_id.nunique()
        tab["median_m"] = q["50%"].round(0)
        tab["p90_m"] = q["90%"].round(0)
        return tab.reset_index()
    A = dist(stt, "t").rename(columns={"t": "source_type"})
    B = dist(st, "region")
    C = st.groupby(["location_accuracy_code", "uncertainty_basis"], dropna=False).agg(
        sites=("site_id", "size"), median_m=("location_uncertainty_m", "median")).reset_index().sort_values("sites", ascending=False)
    allC = site.groupby(["location_accuracy_code", "uncertainty_basis"], dropna=False).size().rename("sites_database").reset_index()
    C = C.merge(allC, on=["location_accuracy_code", "uncertainty_basis"], how="outer").fillna({"sites": 0})
    med = st.location_uncertainty_m.median()
    le1k = int((st.location_uncertainty_m <= 1000).sum())
    P(f"Every site carries a location radius: the distance within which its true position lies. Of the {fmt(len(st))} in-scope sites, "
      f"{fmt(le1k)} ({fmt(pct(le1k, len(st)))} %) have a radius of 1 km or less; the median radius is {fmt(med, 0)} m. "
      f"{fmt(int(st.known_only_from_literature.fillna(0).astype(int).sum()))} in-scope sites are known only from the literature "
      f"(placed from a document). A site is counted under every source type that reports one of its in-scope samples, so the rows "
      f"of the first table add up to more than the number of sites.")
    table("S04a_location_uncertainty_by_source_type", "Location radius of the in-scope sites by type of source", A,
          "Number of in-scope sites per class of location radius, by the type of source that reports them, with the median and 90th "
          "percentile of the radius.", {"source_type": "type of source (S1)", "sites": "sites", "median_m": "median radius, m",
                                         "p90_m": "90th percentile, m"}, show=A)
    table("S04b_location_uncertainty_by_region", "Location radius of the in-scope sites by region", B,
          "The same by region (the regions of the paper figures, from longitude and latitude).",
          {"region": "region", "sites": "sites", "median_m": "median radius, m", "p90_m": "90th percentile, m"}, show=B)
    table("S04c_location_accuracy_and_basis", "Location-accuracy class and basis of the radius", C,
          "How the radius was obtained: stated by the source, inferred from the decimals printed, from the method, a class default "
          "(a convention where the source gives nothing usable), or from conflicting sources.",
          {"location_accuracy_code": "class (vocabulary 'location_accuracy')", "uncertainty_basis": "basis of the radius",
           "sites": "in-scope sites", "median_m": "median radius of those sites, m", "sites_database": "sites in the database"}, show=C)
    # conventions from the code
    conv = [{"rule": "printed precision", "where": "schema/gidb/parse.py precision_uncertainty_m; hpc/adapter_kit.py implied_radius_m",
             "value_m": None, "text": clean_text(docstring_of_fn(X.psdb / "hpc" / "adapter_kit.py", "implied_radius_m") + " " +
                                                docstring_of_fn(X.psdb / "schema" / "gidb" / "parse.py", "precision_uncertainty_m"), 700)},
            {"rule": "class from the decimals", "where": "hpc/adapter_kit.py decimal_location", "value_m": 10.0,
             "text": clean_text(docstring_of_fn(X.psdb / "hpc" / "adapter_kit.py", "decimal_location") +
                                " The radius is at least 10 m; above 100 m the class is rounded_coordinates.", 500)},
            {"rule": "padded decimals", "where": "hpc/adapter_kit.py strip_padding",
             "value_m": None, "text": clean_text(docstring_of_fn(X.psdb / "hpc" / "adapter_kit.py", "strip_padding"), 500)},
            {"rule": "whole arc-minutes", "where": "schema/gidb/parse.py dms_minute_cell_m",
             "value_m": None, "text": clean_text(docstring_of_fn(X.psdb / "schema" / "gidb" / "parse.py", "dms_minute_cell_m"), 400)}]
    rx = re.compile(r"^([A-Z][A-Z0-9_]*(?:RADIUS|UNC|DATUM)[A-Z0-9_]*)\s*=\s*([0-9_.]+)\s*(?:#\s*(.*))?$")
    rx2 = re.compile(r"^([A-Z_]+), ([A-Z_]+), ([A-Z_]+)\s*=\s*([0-9.]+), ([0-9.]+), ([0-9.]+)\s*(?:#\s*(.*))?$")
    for f in sorted(glob.glob(str(X.psdb / "hpc" / "*.py"))):
        if "test" in Path(f).name:
            continue
        lines = Path(f).read_text(encoding="utf-8", errors="replace").splitlines()
        for i, ln in enumerate(lines):
            mm = rx.match(ln.strip())
            if mm and ("_M" in mm.group(1)):
                cm = mm.group(3) or ""
                j = i - 1
                while not cm and j >= 0 and lines[j].strip().startswith("#") and i - j <= 4:
                    cm = lines[j].strip("# ").strip() + " " + cm
                    j -= 1
                conv.append({"rule": mm.group(1), "where": f"hpc/{Path(f).name}:{i + 1}", "value_m": float(mm.group(2).replace("_", "")),
                             "text": clean_text(cm, 400)})
            m2 = rx2.match(ln.strip())
            if m2 and all("UNC" in m2.group(k) or "RADIUS" in m2.group(k) for k in (1, 2, 3)):
                for k in range(3):
                    conv.append({"rule": m2.group(1 + k), "where": f"hpc/{Path(f).name}:{i + 1}", "value_m": float(m2.group(4 + k)),
                                 "text": clean_text(m2.group(7) or "", 300)})
    CV = pd.DataFrame(conv)
    table("S04d_location_conventions", "How radii are assigned: rules and conventions in the code", CV,
          "The rules that turn printed coordinates into a radius, and every named radius constant of the loaders, with the comment the "
          "code gives for it. 'Convention' marks a value chosen where the source gives nothing usable (Sect. 3.4 of the paper: an "
          "unstated UTM datum adds 300 m; a place known only by name gets a radius that covers the named feature).",
          {"rule": "rule or constant", "where": "file and line", "value_m": "value, m", "text": "what the code says"},
          show=CV[["rule", "where", "value_m"]], show_rows=40)
    # coordinate corrections by kind
    rows = []
    for tbl, col in (("site", "note"), ("sampling_feature", "note"), ("sample", "note")):
        cnt = Counter()
        for (nt,) in X.c.execute(f"SELECT {col} FROM {tbl} WHERE {col} LIKE '%[audit-fix:%'"):
            for k in set(re.findall(r"\[audit-fix:([\w-]+)\]", nt or "")):
                cnt[k] += 1
        for k, n in cnt.items():
            if k in ("site_coords", "latlon_swap", "lon_sign", "site_widen", "row_points", "nodata_codes"):
                rows.append({"kind": f"correction pass: {k}", "entity": tbl, "n": n, "evidence": f"marker [audit-fix:{k}] in {tbl}.{col}"})
    loc_rules = [r for r in X.q("SELECT rule, COUNT(*) FROM qc_issue GROUP BY rule")
                 if re.search(r"location|utm|longitude|latlon|coordinate|gazetteer|at_sea|datum|country|vs_state|bbox|sheet|"
                              r"position_(?:from|vs)|source_position|systematic_position|study_area|shared_site_point",
                              r[0] or "", re.I)]
    for rule, n in sorted(loc_rules, key=lambda r: -r[1]):
        rows.append({"kind": f"QC issue: {rule}", "entity": "", "n": n, "evidence": "qc_issue rows"})
    for fn in ("site_coordinate_corrections.csv", "literature_site_corrections.csv", "extract_site_coordinates.csv",
               "site_location_flags.csv", "extract_site_corrections_rows.csv"):
        rr = read_csv_rows(X.psdb / "hpc" / fn)
        if rr is None:
            continue
        ap = sum(1 for r in rr if (r.get("apply") or "").strip().lower() == "yes")
        rows.append({"kind": f"correction file: hpc/{fn}", "entity": "", "n": len(rr),
                     "evidence": (f"{ap} rows with apply=yes" if any("apply" in r for r in rr[:1]) else "rows")})
    CC = pd.DataFrame(rows)
    table("S04e_coordinate_corrections", "Coordinate corrections and location checks, by kind", CC,
          "What changed or questioned a published position: the correction pass after every load (positions stated by the source "
          "replacing wrong published ones, latitude and longitude exchanged, longitude signs, radii widened where data rows print their "
          "own positions), the location checks of the loaders and of the linkage (QC issues), and the hand-checked correction and "
          "gazetteer files.", {"kind": "kind of correction or check", "entity": "table the marker sits on", "n": "rows",
                                "evidence": "how it is counted"}, show=CC, show_rows=40)


def docstring_of_fn(path, name):
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return ""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_docstring(node) or ""
    return ""


# ------------------------------------------------------------------------------------------------------------------ S5 linkage
def s5_linkage(X):
    pd = X.pd
    H(2, "S5 Records that appear in several sources")
    ia = pd.read_sql("SELECT assertion_id, entity_kind, a_id, b_id, relation, confidence, evidence, asserted_by FROM identity_assertion", X.c)

    def chan(ev):
        m = re.search(r"channels:([\w+]+)", ev or "")
        if m:
            return m.group(1)
        try:
            toks = json.loads(ev)
        except (ValueError, TypeError):
            toks = [ev or ""]
        return "+".join(sorted({re.split(r"[:=(]", str(t))[0] for t in toks if t and not str(t).startswith("linkage_rules")}))[:120]
    ia["evidence_kind"] = ia.evidence.map(chan)
    A = ia.groupby(["entity_kind", "relation", "confidence", "asserted_by"]).size().rename("assertions").reset_index()
    E = ia.groupby(["entity_kind", "asserted_by", "evidence_kind"]).size().rename("assertions").reset_index().sort_values(
        "assertions", ascending=False)
    # sources of each entity
    ent_src = defaultdict(set)
    for kind, eid, sid in X.c.execute("SELECT entity_kind, entity_id, source_id FROM occurrence"):
        ent_src[(kind, eid)].add(sid)
    for oid, sid in X.c.execute("SELECT occurrence_id, source_id FROM occurrence"):
        ent_src[("occurrence", oid)].add(sid)
    for mid, sid in X.c.execute("SELECT measurement_id, source_id FROM measurement WHERE measurement_id IN "
                                "(SELECT a_id FROM identity_assertion WHERE entity_kind = 'measurement' UNION "
                                "SELECT b_id FROM identity_assertion WHERE entity_kind = 'measurement')"):
        ent_src[("measurement", mid)].add(sid)
    for iid, sid in X.c.execute("SELECT interval_id, source_id FROM interval WHERE interval_id IN (SELECT a_id FROM identity_assertion "
                                "UNION SELECT b_id FROM identity_assertion)"):
        ent_src[("interval", iid)].add(sid)
    # sampling features and sites: the sources of their samples (occurrences) and of their logged intervals
    sf_site = dict(X.q("SELECT sf_id, site_id FROM sampling_feature"))
    for smp, sf in X.q("SELECT sample_id, sf_id FROM sample"):
        for s_ in ent_src.get(("sample", smp), ()):
            ent_src[("sampling_feature", sf)].add(s_)
    for sf, sid in X.q("SELECT DISTINCT sf_id, source_id FROM interval"):
        ent_src[("sampling_feature", sf)].add(sid)
    for sf, site in sf_site.items():
        for s_ in ent_src.get(("sampling_feature", sf), ()):
            ent_src[("site", site)].add(s_)
    rows = []
    for r in ia.itertuples():
        sa, sb = ent_src.get((r.entity_kind, r.a_id), set()), ent_src.get((r.entity_kind, r.b_id), set())
        ca = sorted({source_class(s) for s in sa}) or ["unknown"]
        cb = sorted({source_class(s) for s in sb}) or ["unknown"]
        rel = "same source" if sa & sb else ("different sources" if sa and sb else "source unknown")
        pair = " / ".join(sorted([ca[0], cb[0]]))
        ins = None
        if r.entity_kind == "sample":
            ins = int(r.a_id in X.inscope_smp) + int(r.b_id in X.inscope_smp)
        elif r.entity_kind == "sampling_feature":
            ins = int(r.a_id in X.inscope_sf) + int(r.b_id in X.inscope_sf)
        elif r.entity_kind == "site":
            ins = int(r.a_id in X.inscope_sites) + int(r.b_id in X.inscope_sites)
        rows.append((r.entity_kind, r.confidence, rel, pair, ins))
    pp = pd.DataFrame(rows, columns=["entity_kind", "confidence", "sources", "source_types", "members_in_scope"])
    B = pp.groupby(["entity_kind", "confidence", "sources", "source_types"]).agg(
        pairs=("entity_kind", "size"), both_in_scope=("members_in_scope", lambda s: int((s == 2).sum())),
        one_in_scope=("members_in_scope", lambda s: int((s == 1).sum()))).reset_index().sort_values("pairs", ascending=False)
    unscoped = ~B.entity_kind.isin(["sample", "sampling_feature", "site"])
    B["both_in_scope"] = B.both_in_scope.astype("Int64").mask(unscoped)
    B["one_in_scope"] = B.one_in_scope.astype("Int64").mask(unscoped)
    pe = pd.read_sql("SELECT entity_kind, physical_id, n_members, is_canonical FROM physical_entity", X.c)
    C = pe.groupby("entity_kind").agg(rows=("physical_id", "size"), physical_entities=("physical_id", "nunique"),
                                      largest=("n_members", "max")).reset_index()
    sizes = pe.drop_duplicates(["entity_kind", "physical_id"]).assign(
        members=lambda d: d.n_members.clip(upper=5).map(lambda k: "5 or more" if k >= 5 else str(int(k))))
    C2 = sizes.pivot_table(index="entity_kind", columns="members", values="physical_id", aggfunc="count", fill_value=0).reset_index()
    C = C.merge(C2, on="entity_kind", how="left")
    multi = X.samples.source_ids.fillna("").str.count(r"\|").gt(0)
    same_smp = ia[(ia.entity_kind == "sample") & ia.confidence.isin(["certain", "probable"]) & (ia.relation == "same_as")]
    linked = set()
    for a_, b_ in zip(same_smp.a_id, same_smp.b_id):
        if not (ent_src.get(("sample", a_), set()) & ent_src.get(("sample", b_), set())):
            linked.update([a_, b_])
    link_in = len(linked & X.inscope_smp)
    sl = jload(X.out_dir / "summary_linkage.json") or {}
    uq = sl.get("unique_counts", {})
    fun = sl.get("funnel", {})
    P(f"PROBE never merges records. The linkage step writes identity assertions between sites, sampling features, samples, "
      f"occurrences and measurements; the loaders write the ones they can prove from shared identifiers (asserted_by 'rule:<loader>'). "
      f"The database holds {fmt(len(ia))} assertions. {fmt(int(multi.sum()))} in-scope samples are reported by more than one source "
      f"within one sample record (one sample, several occurrences), and {fmt(link_in)} in-scope samples are linked by a certain or "
      f"probable same_as assertion to a sample of another source.")
    if uq:
        P("Collapsing every certain and probable same_as assertion into one physical entity gives the unique counts of the whole "
          "database: " + "; ".join(f"{k.replace('_', ' ')}: {fmt(v.get('total'))} records, {fmt(v.get('entities_collapsed_into_another'))} "
                                    f"collapsed into another, {fmt(v.get('unique'))} unique (largest group {fmt(v.get('largest_component'))})"
                                    for k, v in uq.items()) + ".")
    if fun:
        P(f"The last linkage run (rules {sl.get('run', {}).get('rules_version', '')}) blocked {fmt(fun.get('candidate_pairs_blocked'))} "
          f"candidate pairs of sampling features, scored {fmt(fun.get('scored_with_depth_profiles_and_values'))} of them on depth profiles "
          f"and values, and listed {fmt(fun.get('possible_pairs_listed_for_review'))} possible pairs for review "
          f"({fmt(fun.get('possible_sample_pairs_listed_for_review'))} of samples); possible pairs leave the counts unchanged.")
    table("S05a_identity_assertions", "Identity assertions by level, relation, confidence and origin", A,
          "Every identity assertion of the database, counted by the level it links, the relation (same_as: the same physical thing; "
          "same_result_as: the same measured value), its confidence and who asserted it (the linkage step or a loader rule).",
          {"entity_kind": "level", "relation": "relation", "confidence": "certain, probable or possible", "asserted_by": "origin",
           "assertions": "number"}, show=A)
    table("S05b_assertion_evidence", "Evidence channels of the assertions", E,
          "The channels that support each assertion: label, location within the combined uncertainty, depth profile, value fingerprint, "
          "dates, campaign, citation chain (linkage), or the identifier a loader matched.",
          {"entity_kind": "level", "asserted_by": "origin", "evidence_kind": "channels or evidence tokens", "assertions": "number"},
          show=E, show_rows=15)
    table("S05c_assertions_between_sources", "Assertions between sources and types of source", B,
          "Whether the two records of an assertion come from the same source or from different ones, the types of their sources (S1), "
          "and how many of the pairs lie in the release scope. Pairs between a compilation and the original dataset it copied are the "
          "'PANGAEA / compilation' and 'compilation / repository' rows. The source of a sampling feature or site is the source of "
          "its samples and logged intervals; the scope columns are empty for occurrences, measurements and intervals.",
          {"entity_kind": "level", "confidence": "confidence", "sources": "same or different sources", "source_types":
           "types of the two sources", "pairs": "assertions", "both_in_scope": "both records in scope", "one_in_scope": "one in scope"},
          show=B, show_rows=20)
    table("S05d_physical_entities", "Physical entities", C,
          "Groups of records that the certain and probable same_as assertions join into one physical sample, sampling feature or site, "
          "by the number of records in the group.", {"entity_kind": "level", "rows": "member rows", "physical_entities": "groups",
                                                     "largest": "largest group"}, show=C)
    w = sl.get("weights_and_rules", {})
    if w:
        W = pd.DataFrame([{"parameter": k, "value": json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}
                          for k, v in w.items()])
        table("S05e_linkage_parameters", "Weights and rules of the linkage (Fellegi-Sunter scores)", W,
              "The weights (in bits) and thresholds of the last linkage run, as hpc/out/summary_linkage.json records them.",
              {"parameter": "name in hpc/linkage_lib.py", "value": "value"})


# ------------------------------------------------------------------------------------------------------------------ S6 scope
def md_tables(text):
    """rows of every markdown table: (heading, [cells])"""
    out, head = [], ""
    for ln in text.splitlines():
        if ln.startswith("#"):
            head = ln.strip("# ").strip()
        if ln.startswith("|") and not re.match(r"^\|\s*-", ln):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            out.append((head, cells))
    return out


def s6_scope(X):
    pd = X.pd
    H(2, "S6 Scope")
    doc = docstring_of(X.psdb / "hpc" / "scope_check.py")
    ss = jload(X.out_dir / "summary_scope_check.json") or {}
    P("Not every source that mentions permafrost samples permafrost. The scope check (hpc/scope_check.py) classes each source, and "
      "where they differ each sampling feature and sample, as permafrost or active layer, lake, marine, other or unclear. Nothing is "
      "deleted: the classes are written to hpc/out/scope_sources.csv, scope_sampling_features.csv and scope_samples.csv, and the "
      "counts, the figures and the release read them.")
    P("**The classes** (from the code):")
    m = re.search(r"scope = .*?\n\n", doc, re.S)
    if m:
        DOC.append("```")
        DOC.extend(m.group(0).rstrip().splitlines())
        DOC.append("```")
        DOC.append("")
    P("**How the rules work.** Every rule is a named regular expression with a weight per field of the metadata. What the sample is "
      "(title, the first sentence of the abstract, parameter names, the device, the event's own comment, keywords that name the "
      "material) counts fully; what the study is about (the rest of the abstract, keywords, comment, the related paper) adds at most "
      "2 to a class, because almost every abstract from the Arctic mentions permafrost. Project names, journal names and words such as "
      "'permafrost region' are not evidence. Each event of a PANGAEA dataset is judged on the dataset cues plus its own; one class "
      "holding at least 80 % of the decided events wins, permafrost and non-permafrost events together make the source unclear, and "
      "an event that differs from its source gets its own row. A class needs a score of at least 3 and a lead of at least 1. "
      "Confidence is high for a winner of 5 or more with a lead of 3 or more, medium for 4 and 2, else low. Sources that are not "
      "PANGAEA datasets are judged on their citation and note. Decisions made by a person are kept in hpc/scope_overrides.csv and win "
      "over the rules on every run; the rule result stays in the column rule_scope.")
    P("**Sites on land and the permafrost map.** A site on land counts as permafrost only where the zones of Obu et al. (2019) show "
      "permafrost within a tolerance equal to the site's location radius, between 1 and 5 km (hpc/obu_extent.py); a site at sea keeps "
      "the scope of its source, so that subsea permafrost stays in.")
    P("**Boreholes classed one by one** (the Yukon permafrost database and GSC Open File 4924, function borehole_rule). A borehole with "
      "a frozen interval, an ice description or a cryostructure below any seasonal frost is in. Without one it is out when its log "
      "shows unfrozen ground reaching 2 m; when it names seasonal frost and continues below it without frozen ground; or, if it is at "
      "least 3 m deep, when it names saturated ground, a water table, free water, groundwater, H2O or seepage reaching 2 m ('wet' "
      "alone does not count). In holes drilled between October and April a frozen record that ends within 1 m of the surface is "
      "taken as seasonal frost, and such a hole is out only when its log continues at least 1 m below it without frozen ground. A "
      "row that names permafrost, possible frost or an ice code deeper in the log keeps the hole in. The thaw depths of Open File "
      "4924 are not used, a 'Material Not Frozen' record of the top 0.08 m is not a statement for the hole, logs that never state a "
      "frozen state stay in, as do taliks below permafrost and cores from the beds of shallow ice-wedge trough ponds, and a frozen "
      "interval reaching more than 1 m below the surface keeps a hole in even where unfrozen ground follows below 2 m.")
    P("**Samples with their own scope.** A sample whose material is reference water or surface ice (snow, rain, river, lake or sea "
      "water, glacier ice), or that a loader tagged out of scope (lake or channel water, laboratory incubations, man-made fill, "
      "living plants, the water layer of a core, sediment below a water column not logged frozen), is out whatever its source.")
    # counts by scope
    sc = X.scope_src
    sc_n = sc.assign(n_samples=pd.to_numeric(sc.n_samples, errors="coerce").fillna(0).astype(int),
                     n_measurements=pd.to_numeric(sc.n_measurements, errors="coerce").fillna(0).astype(int))
    A = sc_n.groupby(["scope", "confidence"]).agg(sources=("source_id", "size"), samples_source_level=("n_samples", "sum"),
                                                 measurements_source_level=("n_measurements", "sum")).reset_index()
    sfs = pd.read_csv(X.out_dir / "scope_sampling_features.csv", dtype=str, keep_default_na=False)
    smps = pd.read_csv(X.out_dir / "scope_samples.csv", dtype=str, keep_default_na=False)
    sf_smp = dict(X.q("SELECT sf_id, COUNT(*) FROM sample GROUP BY sf_id"))
    sfs["n_samples"] = sfs.sf_id.map(sf_smp).fillna(0).astype(int)

    def ev_kind(e):
        e = e or ""
        if e.startswith("borehole rule"):
            m_ = re.search(r":\s*(.*)$", e)
            return "borehole rule: " + re.sub(r"[0-9][0-9.,]*", "N", (m_.group(1) if m_ else ""))[:90]
        if e.startswith("override"):
            return "override (hpc/scope_overrides.csv)"
        if e.startswith("per-feature scope"):
            return "per-feature decision of the authors"
        if e.startswith("src:"):
            return "event rule of a multi-event dataset"
        m_ = re.match(r"(kept, no permafrost logged) \(inside the permafrost map, PI [0-9-]+\): (borehole rule|per-feature scope)", e)
        if m_:
            return f"{m_.group(1)} (inside the permafrost map, decision of 6 November 2026): {m_.group(2)}"
        return re.sub(r"[0-9][0-9.,]*", "N", e)[:80]
    sfs["kind"] = sfs.evidence.map(ev_kind)
    B = sfs.groupby(["scope", "kind"]).agg(sampling_features=("sf_id", "size"), samples=("n_samples", "sum")).reset_index().sort_values(
        "sampling_features", ascending=False)
    def reason_kind(r):
        r = re.sub(r"PI decision D\d+b? \([^)]*\):\s*", "decision of the authors (29 October 2026): ", r or "")
        r = re.sub(r"\((?:PI|SC)[^)]*\)", "", r)
        r = re.sub(r"\s*\(([A-Z]+)[^)]*;\s*PI[^)]*\)", "", r)
        if r.startswith("decision of the authors"):
            return re.sub(r"\s{2,}", " ", r).strip()
        return re.sub(r"\s{2,}", " ", re.sub(r"(?<!ENVO:)[0-9][0-9.,-]*", "N", r)).strip()
    smps["kind"] = smps.reason.map(reason_kind)
    Cs = smps.groupby(["scope", "kind"]).size().rename("samples").reset_index().sort_values("samples", ascending=False)
    bh = sfs[sfs.evidence.str.startswith("borehole rule")]
    P(f"The scope check classed {fmt(len(sc))} sources: " + ", ".join(f"{k} {fmt(v)}" for k, v in sc.scope.value_counts().items()) +
      f". It wrote {fmt(len(sfs))} sampling-feature rows and {fmt(len(smps))} sample rows. The borehole rule takes "
      f"{fmt(int((bh.scope != 'permafrost_or_active_layer').sum()))} boreholes and test pits with "
      f"{fmt(int(bh[bh.scope != 'permafrost_or_active_layer'].n_samples.sum()))} samples out of the scope. After the map-extent rule "
      f"the release keeps {fmt(len(X.samples))} samples at {fmt(len(X.inscope_sites))} sites from {fmt(len(X.inscope_src))} sources.")
    sco = (X.counts or {}).get("scoped", {})
    rows = []
    for k, v in sco.items():
        if isinstance(v, dict) and "totals" in v:
            rows.append({"class": k, **{f"{kk}": vv for kk, vv in v["totals"].items() if not isinstance(vv, dict)}})
    if rows:
        T = pd.DataFrame(rows)
        table("S06a_scope_totals", "Records per scope class (the counts of the paper)", T,
              "The totals of dashboard/counts.json per scope class, after the source, feature, sample and map-extent rules: the numbers "
              "the manuscript quotes. Unclear and excluded records stay in the database and in core/ of the release.",
              {"class": "scope class"}, show=T)
    table("S06b_scope_sources", "Sources by scope class and confidence", A,
          "The decision of the scope check per source, with its confidence ('override': a person decided), and the samples and "
          "measurements of those sources before the feature and sample rules.",
          {"scope": "class", "confidence": "high, medium, low, override, none", "sources": "sources",
           "samples_source_level": "samples of those sources", "measurements_source_level": "measurements of those sources"}, show=A,
          show_rows=30)
    table("S06c_scope_features", "Sampling features with their own scope, by kind of decision", B,
          "Sampling features whose scope differs from their source: the borehole rule (grouped by its reason, numbers replaced by N), "
          "decisions on single cores or sites, overrides and the event rules of multi-event datasets.",
          {"scope": "class", "kind": "kind of decision", "sampling_features": "features", "samples": "their samples"},
          show=B, show_rows=20)
    table("S06d_scope_samples", "Samples with their own scope, by reason", Cs,
          "Samples taken out whatever their source: their material or a loader's tag (dates and decision references removed from the "
          "reason).", {"scope": "class", "kind": "reason", "samples": "samples"}, show=Cs, show_rows=20)
    # rules list
    try:
        sys.path.insert(0, str(X.psdb / "hpc"))
        import importlib
        sck = importlib.import_module("scope_check")
        hits = ss.get("rule_hits", {})
        R = pd.DataFrame([{"rule": rid, "class": cat, "weights": json.dumps(w), "pattern": rx_.pattern[:400],
                           "skip_if": "|".join(sk), "sources_hit": hits.get(f"{cat}:{rid}", 0)} for rid, cat, w, rx_, sk in sck.RULES])
        table("S06e_scope_rules", "Rules of the scope check", R,
              "Every named rule: its class, the weight it carries in each metadata field, its regular expression, the rules it yields "
              "to, and the number of sources it hit in the last run.", {"rule": "rule id", "class": "class it votes for",
                                                                       "weights": "weight per field", "pattern": "regular expression",
                                                                       "skip_if": "rules that make it silent in the same field",
                                                                       "sources_hit": "sources hit"},
              show=R[["rule", "class", "sources_hit"]], show_rows=50)
    except Exception as e:                                    # noqa: BLE001
        note_nc("S6", "rule table of scope_check.py", f"{type(e).__name__}: {e}")
    # overrides
    sfset = set(sfs.sf_id)
    ov = pd.DataFrame([{"id": r["id"], "kind": ("source" if r["id"].startswith("src:") else "sampling feature" if r["id"].startswith("sf:")
                                                 else "other"), "scope": r["scope"], "reason": clean_text(r.get("note"), 800),
                        "in_database": int(r["id"] in X.src_ids or r["id"] in sfset or bool(X.q("SELECT 1 FROM sampling_feature WHERE sf_id = ?",
                                                                                                (r["id"],))))} for r in X.overrides])
    table("S06f_scope_overrides", "Every scope override", ov,
          f"The {fmt(len(ov))} decisions of the authors (taken by the first author, or, for clear cases such as pollen databases and "
          f"lake-water datasets, proposed by the coding assistant and accepted by the first author), recorded in hpc/scope_overrides.csv "
          f"with the reason, and applied on every run of the scope check.",
          {"id": "source or sampling feature", "kind": "level", "scope": "class decided", "reason": "note of the decision",
           "in_database": "1 when the id exists in the current database"},
          show=ov.groupby(["kind", "scope"]).size().rename("overrides").reset_index())
    # decisions of the authors
    rows = []
    v = X.verif
    pid = v / "outgoing" / "pi_checks" / "PI_decisions_r6_2026-10-29.md"
    ans = {r.get("item"): r for r in (read_csv_rows(v / "outgoing" / "pi_checks" / "PROBE_decisions_r6_answers_2026-10-29.csv") or [])}
    if pid.exists():
        for head, cells in md_tables(pid.read_text(encoding="utf-8")):
            if len(cells) >= 3 and re.match(r"^[DR]\d+b?$", cells[0]):
                a_ = ans.get(cells[0], {})
                rows.append({"date": "2026-10-29", "id": cells[0], "topic": clean_text(a_.get("title") or head, 200),
                             "decision": clean_text(cells[1], 60), "implementation": clean_text(cells[2], 600),
                             "n_samples": a_.get("n_samples"), "record": "outgoing/pi_checks/PI_decisions_r6_2026-10-29.md"})
    else:
        note_nc("S6", "PI decisions of 2026-10-29", "file not found under --verif")
    bf = v / "outgoing" / "audit" / "agentic" / "BRIEF_FIX_SC.md"
    if bf.exists():
        t = bf.read_text(encoding="utf-8")
        sec = t.split("## PI decisions", 1)[1].split("\n## ", 1)[0] if "## PI decisions" in t else ""
        for m_ in re.finditer(r"^- \*\*([A-I])\.\*\*\s*(.*?)(?=^- \*\*[A-I]\.\*\*|^Earlier|\Z)", sec, re.S | re.M):
            rows.append({"date": "2026-10-27", "id": m_.group(1), "topic": "source-complete review", "decision": "as recommended",
                         "implementation": clean_text(m_.group(2), 700), "n_samples": None,
                         "record": "outgoing/audit/agentic/BRIEF_FIX_SC.md"})
    bs = v / "outgoing" / "audit" / "agentic" / "BRIEF_SC.md"
    if bs.exists():
        t = bs.read_text(encoding="utf-8")
        sec = t.split("## Intended behaviour", 1)[1].split("\n## ", 1)[0] if "## Intended behaviour" in t else ""
        items = re.split(r"\n- ", "\n" + sec)
        for k, it in enumerate(items):
            if "PI decision" in it:
                rows.append({"date": "2026-10-27", "id": f"SC-{k}", "topic": "earlier decision restated for the source-complete review",
                             "decision": "", "implementation": clean_text(it, 600), "n_samples": None,
                             "record": "outgoing/audit/agentic/BRIEF_SC.md"})
    r4 = v / "outgoing" / "audit" / "agentic" / "AUDIT_REPORT_R4.md"
    if r4.exists():
        t = r4.read_text(encoding="utf-8")
        sec = t.split("## Decisions for the PI", 1)[1].split("\n## ", 1)[0] if "## Decisions for the PI" in t else ""
        for m_ in re.finditer(r"^(\d)\.\s+(.*?)(?=^\d\.\s|\Z)", sec, re.S | re.M):
            rows.append({"date": "2026-10-24", "id": f"R4-{m_.group(1)}", "topic": "round-4 scope questions", "decision":
                         "see the code comments of hpc/scope_check.py (PI 2026-10-24) below", "implementation": clean_text(m_.group(2), 500),
                         "n_samples": None, "record": "outgoing/audit/agentic/AUDIT_REPORT_R4.md"})
    pc = v / "outgoing" / "PI_checks_2026-10-22.md"
    if pc.exists():
        t = pc.read_text(encoding="utf-8")
        ovtxt = (X.psdb / "hpc" / "scope_overrides.csv").read_text(encoding="utf-8")
        for m_ in re.finditer(r"^## (\d)\. (.*)$", t, re.M):
            key = {"1": "Mayo", "2": "944158", "3": "LIT-dcf823c412"}.get(m_.group(1), "")
            hit = [ln for ln in ovtxt.splitlines() if key and key in ln]
            rows.append({"date": "2026-10-22", "id": f"PC-{m_.group(1)}", "topic": clean_text(m_.group(2), 200),
                         "decision": ("override: " + clean_text(hit[0], 300)) if hit else
                         "not recorded in the file; no scope override names it",
                         "implementation": "", "n_samples": None, "record": "outgoing/PI_checks_2026-10-22.md"})
    src = (X.psdb / "hpc" / "scope_check.py").read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(src):
        s_ = ln.strip()
        if s_.startswith("#") and re.search(r"PI (?:20\d\d-\d\d-\d\d|decision)|\(PI\b", s_):
            rows.append({"date": (re.search(r"20\d\d-\d\d-\d\d", s_).group(0) if re.search(r"20\d\d-\d\d-\d\d", s_) else ""),
                         "id": f"code:{i + 1}", "topic": "decision recorded in the code", "decision": "",
                         "implementation": clean_text(s_.lstrip("# "), 400), "n_samples": None, "record": f"hpc/scope_check.py:{i + 1}"})
    D = pd.DataFrame(rows)
    table("S06g_pi_decisions", "Decisions of the authors on scope and on the treatment of sources", D,
          "The decisions taken by the first author during the verification, each on a summary of the evidence of the case: the "
          "decisions of 29 October 2026 (D: datasets and sites, R: rules), those of the review of all sources of 27 October (A-I), the "
          "earlier decisions restated for the reviewers, the questions of the fourth verification round, the checks of 22 October, and "
          "every comment of the scope check that records a decision.",
          {"date": "date of the decision", "id": "item", "topic": "case", "decision": "answer",
           "implementation": "what was done", "n_samples": "samples concerned (decisions of 29 October)", "record": "where it is written"},
          show=__import__("s06g_display").display(D), show_rows=40)  # 2026-12-09: decisions in words, no internal codes


# ------------------------------------------------------------------------------------------------------------------ S7 verification
ROUNDS = [("1", "verdicts", "batches.csv", None, None, "rates.json"),
          ("2", "verdicts_r2", "batches_r2.csv", "audit_round2_key", "population_r2.json", "rates_r2.json"),
          ("3", "verdicts_r3_clean", "batches_r3.csv", "audit_round3_key", "population_r3.json", "rates_r3.json"),
          ("4", "verdicts_r4_clean", "batches_r4.csv", "audit_round4_key", "population_r4.json", "rates_r4.json"),
          ("5", "verdicts_r5_clean", "batches_r5.csv", "audit_round5_key", "population_r5.json", "rates_r5.json"),
          ("6", "verdicts_r6", "batches_r6.csv", "audit_round6_key", "population_r6.json", "rates_r6.json"),
          ("7", "verdicts_r7", "batches_r7.csv", "audit_round7_key", "population_r7.json", "rates_r7.json")]
VALUE = {"value_mismatch", "wrong_row", "wrong_variable", "wrong_unit_or_factor"}
CONTEXT = {"wrong_depth", "wrong_location", "out_of_scope", "lost_censoring"}


def read_verdicts(vdir):
    rows = defaultdict(lambda: defaultdict(list))
    for f in sorted(glob.glob(str(vdir / "*.csv"))):
        m = re.search(r"batch_(\d+)\.csv$", f)
        b = int(m.group(1)) if m else 0
        try:
            with open(f, encoding="utf-8", errors="replace", newline="") as fh:
                for r in csv.DictReader((ln.replace("\0", "") for ln in fh)):
                    pk = (r.get("packet") or "").strip().replace(".json", "")
                    if pk:
                        rows[pk][b].append({k: (v or "").strip() for k, v in r.items() if k})
        except (OSError, csv.Error):
            continue
    return rows


def s7_verification(X):
    pd = X.pd
    H(2, "S7 Verification")
    ag = X.agentic
    # ---- human audit
    H(3, "S7.1 Human audit")
    rows = []
    for rnd, d in (("1", X.verif / "outgoing" / "audit"), ("4", X.verif / "outgoing" / "audit_r4")):
        sc = jload(d / "audit_scores.json")
        if not sc:
            note_nc("S7", f"human audit round {rnd}", "audit_scores.json not found")
            continue
        for h, v in sc.get("per_helper", {}).items():
            name = CHECKER.get(h)
            if not name:
                continue
            for kind, lab in (("A", "values extracted from papers"), ("B", "repository column mappings")):
                k = v.get(kind, {})
                rows.append({"audit": f"round {rnd}", "checker": name, "items": kind + ": " + lab, "items_shown": k.get("items"),
                             "judged": k.get("judged"), "flagged": k.get("flagged"), "flagged_pct": k.get("rate"),
                             "ci95": ci_str((k.get("ci") or [])), "planted_caught": v.get("planted_caught"),
                             "planted_total": v.get("planted_total"), "answered": v.get("answered")})
        for kind, lab in (("A", "values extracted from papers"), ("B", "repository column mappings")):
            pu = sc.get("pooled_upper_bound", {}).get(kind, {})
            ag_ = sc.get("agreement", {}).get(kind, {})
            rows.append({"audit": f"round {rnd}", "checker": "pooled (flagged by any checker)", "items": kind + ": " + lab,
                         "items_shown": None, "judged": pu.get("judged"), "flagged": pu.get("flagged_by_any"), "flagged_pct": pu.get("rate"),
                         "ci95": ci_str((pu.get("ci") or [])),
                         "agreement_pct": (None if ag_.get("percent") is None or (isinstance(ag_.get("percent"), float) and math.isnan(ag_["percent"]))
                                           else ag_.get("percent")),
                         "kappa": (None if ag_.get("kappa") is None or (isinstance(ag_.get("kappa"), float) and math.isnan(ag_["kappa"]))
                                   else ag_.get("kappa")), "shared_items": ag_.get("n")})
    HA = pd.DataFrame(rows)
    adj = []
    for rnd, f in (("1", X.verif / "outgoing" / "audit" / "adjudication.csv"), ("4", X.verif / "outgoing" / "audit_r4" / "adjudication.csv")):
        rr = read_csv_rows(f)
        if rr is None:
            continue
        cnt = Counter((r.get("verdict") or "").strip() or "(not adjudicated)" for r in rr)
        for k, n in cnt.items():
            adj.append({"audit": f"round {rnd}", "items_to_adjudicate": len(rr), "verdict": k, "items": n})
    AD = pd.DataFrame(adj)
    if len(AD) and not AD[AD.verdict != "(not adjudicated)"].shape[0]:
        note_nc("S7", "confirmed error rates of the human audit", "no flagged item has been adjudicated yet (the verdict columns of "
                "adjudication.csv are empty), so only the upper bounds can be given")
    ac = (jload(X.verif / "paper" / "manual_numbers.json") or {}).get("audit_confirmed", {})
    s1 = jload(X.verif / "outgoing" / "audit" / "audit_summary.json") or {}
    hs = s1.get("helpers", {})
    ex = next(iter(hs.values()), {}) if hs else {}
    P(f"Protocol (Sect. 4.2 of the paper). People who did not build the database checked items drawn at random from it. Each "
      f"received a self-contained page: values extracted from papers (A items), shown next to a crop of the page with the source cell "
      f"boxed, and repository columns shown next to the variable they were mapped to (B items). For each item the checker answered "
      f"correct, wrong variable, value differs, wrong unit or can't tell. In the first round each page held {fmt(ex.get('items'))} items "
      f"(about {fmt(ex.get('minutes'))} minutes of work), drawn from {fmt(s1.get('paper_values_available'))} values extracted from "
      f"papers ({fmt(s1.get('A_items_built'))} A items built) and {fmt(s1.get('B_mappings_available'))} repository mappings "
      f"({fmt(s1.get('B_items_built'))} B items built); items were shared between the two checkers to measure agreement, items carrying "
      f"a planted error measured attention, and practice items with feedback came first. The checkers were Yiyang Fan and Jiaquan "
      f"Zhuang (round 1, October 2026) and Suzann Ohl (round 4, 23 October 2026). Counting an item as wrong when any checker flagged "
      f"it gives an upper bound: flagged items are adjudicated against the source before an error counts.")
    named = HA[HA.checker.isin(CHECKER.values())].drop_duplicates(["audit", "checker"])
    if len(named):
        P(f"The checkers caught {fmt(int(named.planted_caught.sum()))} of the {fmt(int(named.planted_total.sum()))} planted errors shown "
          f"to them (" + "; ".join(f"{r.checker} {int(r.planted_caught)} of {int(r.planted_total)}" for r in named.itertuples()) +
          "), which shows that they read the items rather than accepting them.")
    table("S07a_human_audit", "Human audit: items, flags and agreement", HA,
          "Scores only. Rates are the share of the judged items a checker flagged (Wilson 95 % interval); 'pooled' counts an item as "
          "flagged when any checker flagged it. Agreement and Cohen's kappa are computed on the items both checkers saw.",
          {"audit": "audit round", "checker": "checker", "items": "kind of item", "items_shown": "items of that kind on the page",
           "judged": "items not answered can't tell", "flagged": "items flagged as wrong", "flagged_pct": "share flagged, %",
           "ci95": "95 % interval, %", "planted_caught": "planted errors caught", "planted_total": "planted errors shown",
           "answered": "items answered", "agreement_pct": "agreement on shared items, %", "kappa": "Cohen's kappa",
           "shared_items": "items both saw"}, show=HA[["audit", "checker", "items", "judged", "flagged", "flagged_pct", "ci95"]])
    if ac:
        P(f"Adjudication. Every flagged item, and every item the two checkers answered differently, was checked against the source and "
          f"the database, and the verdicts were confirmed by the authors on 29 October 2026. In round 1, {fmt(ac.get('paper_errors'))} of "
          f"{fmt(ac.get('paper_checked'))} values extracted from papers were confirmed errors ({fmt(ac.get('paper_rate'))} %, 95 % interval "
          f"{ac.get('paper_ci')} %) and {fmt(ac.get('mapping_errors'))} of {fmt(ac.get('mapping_checked'))} repository mappings "
          f"({fmt(ac.get('mapping_rate'))} %, {ac.get('mapping_ci')} %); {fmt(ac.get('source_errors'))} flags traced to an error in the "
          f"source itself and {fmt(ac.get('needs_person'))} needs a person with access to the source. In round 4, "
          f"{fmt(ac.get('r4_paper_errors'))} of {fmt(ac.get('r4_paper_checked'))} paper values and {fmt(ac.get('r4_mapping_errors'))} of "
          f"{fmt(ac.get('r4_mapping_checked'))} mappings were confirmed errors. The confirmed errors have been fixed in the release.")
    if len(AD):
        table("S07b_human_audit_adjudication", "Human audit: adjudication verdicts", AD,
              "Items flagged by a checker, or answered differently by two checkers, adjudicated against the source and the database. "
              "not_an_error: the database matches the source; error_fixed / error_open: a database error, fixed before or after the "
              "audit (all are fixed in the release); source_error: the source itself is wrong; needs_person: not decidable without the source.",
              {"audit": "round", "items_to_adjudicate": "items", "verdict": "verdict", "items": "number"}, show=AD)
    # ---- agentic rounds
    H(3, "S7.2 Verification against the sources (agentic rounds)")
    rr_rows, st_rows, ec_rows, rec_rows = [], [], [], []
    for rnd, vd, bc, key, popf, ratef in ROUNDS:
        rates = jload(ag / ratef)
        if rates is None:
            note_nc("S7", f"round {rnd} rates", f"{ratef} not found")
            continue
        strata = rates.get("strata") or {k: v for k, v in rates.items() if isinstance(v, dict) and "n" in v}
        pop = jload(ag / popf) if popf else None
        verd = read_verdicts(ag / vd) if (ag / vd).exists() else {}
        plants = {r["packet"]: r for r in (read_csv_rows(X.verif / "_backups" / key / "plants.csv") or [])} if key else {}

        def is_plant(pk, r):
            pl = plants.get(pk)
            if not pl or r.get("item") != pl.get("item"):
                return False
            return pl.get("item") != "measurement" or r.get("measurement_id") == pl.get("measurement_id")
        nchecks = 0
        cls_rows, cls_pk = Counter(), defaultdict(set)
        for pk, bs in verd.items():
            first = min(bs)
            st = pk.rsplit("_", 1)[0]
            for r in bs[first]:
                if r.get("item") == "flag" or is_plant(pk, r):
                    continue
                nchecks += 1
                if r.get("verdict") == "error":
                    ec = r.get("error_class") or "unclassified"
                    cls_rows[(st, ec)] += 1
                    cls_pk[(st, ec)].add(pk)
            if pk in plants:
                for b, rs in bs.items():
                    hit = any(is_plant(pk, r) and r.get("verdict") in ("error", "doubtful") for r in rs)
                    rec_rows.append({"round": rnd, "kind": plants[pk].get("kind", ""), "caught": int(hit)})
        for (st, ec), n in cls_rows.items():
            ec_rows.append({"round": rnd, "stratum": st, "error_class": ec, "group": ("value" if ec in VALUE else "context" if ec in CONTEXT
                                                                                       else "duplicate" if ec == "duplicate" else "other"),
                            "checks_with_error": n, "samples_affected": len(cls_pk[(st, ec)])})
        # weighted rate and interval from the strata (score_round.py definitions)
        wsum, wv, wvc, varv, varvc = 0, 0.0, 0.0, 0.0, 0.0
        if pop:
            W = sum(pop.get(s, 0) for s in strata if s in pop)
            for s, d in strata.items():
                if s not in pop or not d.get("n"):
                    continue
                w = pop[s] / W
                n = d["n"]
                kv = d.get("k_value", round(d["value"][0] * n / 100))
                kvc = d.get("k_value_or_context", round(d["value_or_context"][0] * n / 100))
                pv, pvc = kv / n, kvc / n
                wv += w * pv
                wvc += w * pvc
                varv += w * w * pv * (1 - pv) / n
                varvc += w * w * pvc * (1 - pvc) / n
                wsum += pop[s]
        for s, d in strata.items():
            st_rows.append({"round": rnd, "stratum": s, "n": d.get("n"), "population": (pop or {}).get(s),
                            "value_pct": (d.get("value") or [None])[0], "value_ci95": ci_str((d.get("value") or [None, None, None])[1:]),
                            "value_or_context_pct": (d.get("value_or_context") or [None])[0],
                            "value_or_context_ci95": ci_str((d.get("value_or_context") or [None, None, None])[1:]),
                            "any_pct": (d.get("any") or [None])[0], "k_value": d.get("k_value"), "k_value_or_context": d.get("k_value_or_context")})
        pl = rates.get("planted") or {}
        dr = rates.get("double_review") or {}
        ndr = sum(dr.values()) if dr else 0
        nb = len({r["batch"] for r in (read_csv_rows(ag / bc) or [])})
        mt = datetime.fromtimestamp((ag / ratef).stat().st_mtime).date().isoformat()
        wp = rates.get("weighted_percent") or {}
        rr_rows.append({
            "round": rnd, "rates_file_date": mt, "samples": rates.get("packets_scored", sum(d.get("n", 0) for d in strata.values())),
            "strata": "; ".join(f"{s} {d.get('n')}" for s, d in strata.items()), "batches": nb, "checks": nchecks,
            "weighted_value_or_context_pct": wp.get("value_or_context"),
            "weighted_value_or_context_ci95": (f"{round(100 * (wvc - 1.96 * math.sqrt(varvc)), 1)}–{round(100 * (wvc + 1.96 * math.sqrt(varvc)), 1)}"
                                               if wsum else ""),
            "weighted_value_pct": wp.get("value"),
            "weighted_value_ci95": (f"{round(100 * (wv - 1.96 * math.sqrt(varv)), 1)}–{round(100 * (wv + 1.96 * math.sqrt(varv)), 1)}" if wsum else ""),
            "recall_adjusted_value_or_context_pct": (rates.get("weighted_percent_recall_adjusted") or {}).get("value_or_context"),
            "recall_adjusted_value_pct": (rates.get("weighted_percent_recall_adjusted") or {}).get("value"),
            "planted_reviews": pl.get("reviews"), "planted_caught": pl.get("caught"),
            "recall_pct": (pl.get("recall") or [None])[0], "recall_ci95": ci_str((pl.get("recall") or [None, None, None])[1:]),
            "double_reviewed": ndr or None, "double_agree_pct": (pct(dr.get("both_clean", 0) + dr.get("both_error", 0), ndr) if ndr else None),
            "both_clean": dr.get("both_clean"), "both_error": dr.get("both_error"), "disagree": dr.get("disagree"),
            "weighted_recomputed_value_or_context_pct": round(100 * wvc, 2) if wsum else None})
    RR = pd.DataFrame(rr_rows)
    ST = pd.DataFrame(st_rows)
    EC = pd.DataFrame(ec_rows).sort_values(["round", "checks_with_error"], ascending=[True, False]) if ec_rows else pd.DataFrame()
    RC = pd.DataFrame(rec_rows)
    mn = jload(X.verif / "paper" / "manual_numbers.json") or {}
    r1w = (mn.get("agent") or {})
    P("Language-model agents compared records drawn at random from the database with their sources (the PANGAEA table, the "
      "repository file, the rendered page of the paper) and reported discrepancies; they changed nothing. Each record (a 'packet': "
      "one sample with everything the database holds about it and its raw source) was reviewed by one agent; about one in ten was "
      "reviewed twice, blind, and from round 2 about one in fifteen carried an error planted on purpose to measure how many real "
      "errors the reviewers miss. A sample counts as an error of value when a value, its variable, unit or factor, or its row is "
      "wrong, and as an error of context when its depth, location, scope or censoring is; planted items are left out of the rates and "
      "scored as recall. Strata: PANGAEA, repository and agency files, literature; round 1 also drew one sample per random source "
      "(per_source) and values flagged by an automatic scan (flagged); rounds 5 and 7 checked the fixes of the round before "
      "(fixcheck); round 6 drew a per-source stratum again. The weighted rate weights the PANGAEA, repository and literature strata by "
      "their number of samples in the database at the time of the round (population files); its 95 % interval is the normal "
      "approximation of the stratified estimate, computed here from the stratum counts.")
    if r1w:
        P(f"Round 1 has no population file; the manuscript's weighted rate for it, about {r1w.get('weighted_value_or_context')} % "
          f"({r1w.get('weighted_value_or_context_ci')} %) of value or context and about {r1w.get('weighted_value')} % of value, is taken "
          f"from paper/manual_numbers.json and was not recomputed here. Round 1 made {fmt(r1w.get('checks'))} checks, of which "
          f"{fmt(r1w.get('transcription_mismatches'))} found a number that differs from its source (manual_numbers.json).")
        note_nc("S7", "weighted rate and its interval for round 1", "round 1 has no population file; the manuscript's value is quoted "
                "from paper/manual_numbers.json, not recomputed")
    else:
        note_nc("S7", "weighted rate of round 1", "no population file for round 1 and paper/manual_numbers.json not found")
    table("S07c_agentic_rounds", "Verification rounds 1-7: sample size, weighted rates, recall, double review", RR,
          "One row per round. Rates in % of samples; the recall is the share of the planted errors that the reviewers flagged (error or "
          "doubtful); 'recall adjusted' divides the weighted rate by the recall. Round 6 is the final random round of the paper (Table "
          "2); round 7 was a targeted check of the fixed clusters, not a random draw, and has no weighted rate.",
          {"round": "round", "rates_file_date": "date of the rates file", "samples": "packets scored", "strata": "samples per stratum",
           "batches": "reviewer batches", "checks": "checks made (verdict rows of the first review, planted items left out)",
           "weighted_value_or_context_pct": "weighted share with an error of value or context, %",
           "weighted_value_or_context_ci95": "95 % interval, %", "weighted_value_pct": "weighted share with an error of value, %",
           "weighted_value_ci95": "95 % interval, %", "recall_adjusted_value_or_context_pct": "the same divided by the recall, %",
           "recall_adjusted_value_pct": "value rate divided by the recall, %", "planted_reviews": "reviews of planted packets",
           "planted_caught": "of which caught", "recall_pct": "recall, %", "recall_ci95": "95 % interval, %",
           "double_reviewed": "packets reviewed twice", "double_agree_pct": "both reviews agree (both clean or both error), %",
           "both_clean": "both clean", "both_error": "both found an error", "disagree": "one did, one did not",
           "weighted_recomputed_value_or_context_pct": "weighted rate recomputed here from the strata (check)"},
          show=RR[["round", "samples", "weighted_value_or_context_pct", "weighted_value_or_context_ci95", "weighted_value_pct",
                   "planted_caught", "planted_reviews", "double_agree_pct"]])
    table("S07d_agentic_strata", "Verification rounds: rates per stratum", ST,
          "Share of the samples of each stratum with an error of value, of value or context, and of any kind (including duplicates and "
          "completeness), with Wilson 95 % intervals, as the rates files of each round give them.",
          {"round": "round", "stratum": "stratum", "n": "samples", "population": "samples of that kind in the database",
           "value_pct": "error of value, %", "value_ci95": "95 % interval", "value_or_context_pct": "error of value or context, %",
           "value_or_context_ci95": "95 % interval", "any_pct": "any error, %", "k_value": "samples with an error of value",
           "k_value_or_context": "samples with an error of value or context"},
          show=ST[["round", "stratum", "n", "value_pct", "value_or_context_pct", "value_or_context_ci95"]], show_rows=30)
    if len(EC):
        piv = EC.groupby(["round", "group"]).checks_with_error.sum().unstack(fill_value=0).reset_index()
        table("S07e_error_classes", "Error classes found per round", EC,
              "Tally of the verdict rows marked error, by error class and stratum, in the first review of each packet; planted items "
              "and the automatic-scan flags are left out. A sample with several errors counts in each class.",
              {"round": "round", "stratum": "stratum", "error_class": "class given by the reviewer",
               "group": "value, context, duplicate or other (completeness, flags, material)", "checks_with_error": "verdict rows",
               "samples_affected": "samples"}, show=piv)
    if len(RC):
        rk = RC.groupby("kind").caught.agg(["sum", "size"]).reset_index()
        rk["recall_pct"] = [wilson(a, b)[0] for a, b in zip(rk["sum"], rk["size"])]
        rk["ci95"] = [ci_str(wilson(a, b)[1:]) for a, b in zip(rk["sum"], rk["size"])]
        rk = rk.rename(columns={"sum": "caught", "size": "reviews"})
        tot = RC.caught.sum()
        P(f"Over rounds 2-7 the reviewers caught {fmt(int(tot))} of {fmt(len(RC))} reviews of planted packets "
          f"({fmt(pct(tot, len(RC)))} %). By kind of planted error:")
        P(md_table(rk))
        write_csv(rk, "S07f_planted_recall_by_kind")
        P("The same by kind is in `tables/S07f_planted_recall_by_kind.csv` (columns: `kind` what was changed in the planted item; "
          "`caught` reviews that flagged it; `reviews` reviews of planted packets; `recall_pct` and `ci95` recall and its Wilson 95 % "
          "interval). The planted items themselves are not part of this supplement.")
    # source-complete review
    sct = ag / "score_sc.txt"
    if sct.exists():
        t = sct.read_text(encoding="utf-8")
        mrow = re.findall(r"^(literature|pangaea|repository)\s+correct=(\d+)\s+error=(\d+)\s+doubtful=(\d+)", t, re.M)
        srm = re.search(r"sampled-row measurements: (.*)", t)
        rows = [{"stratum": s, "checks_correct": int(a), "checks_error": int(b), "checks_doubtful": int(c)} for s, a, b, c in mrow]
        if srm:
            d_ = dict(re.findall(r"(\w+/\w+)=(\d+)", srm.group(1)))
            for r in rows:
                cor = int(d_.get(f"{r['stratum']}/correct", 0))
                tot_ = cor + int(d_.get(f"{r['stratum']}/error", 0)) + int(d_.get(f"{r['stratum']}/doubtful", 0))
                r["row_measurements_checked"] = tot_
                r["row_measurements_match_pct"] = pct(cor, tot_)
        SCt = pd.DataFrame(rows)
        nsrc = len(glob.glob(str(ag / "verdicts_sc" / "*.csv")))
        errs = read_csv_rows(ag / "score_sc_errors.csv") or []
        ce = Counter()
        for r in errs:
            try:
                ce[r.get("error_class") or "unclassified"] += int(float(r.get("n_affected") or 0))
            except ValueError:
                pass
        P(f"Between rounds 5 and 6 the largest sources were each checked as a whole (the source-complete review): {fmt(nsrc)} sources, "
          f"every column with its variable, unit and basis, the scope and the positions, plus a sample of rows. Its verdicts are in "
          f"verdicts_sc/, its scores in score_sc.txt. Sum of the affected records by error class, as the reviewers reported them "
          f"(counts overlap and mix values, samples and features): " +
          "; ".join(f"{k.replace('_', ' ')} {fmt(v)}" for k, v in ce.most_common(10)) + ".")
        table("S07g_source_complete_review", "Source-complete review: checks by stratum", SCt,
              "Verdict rows of the source-complete review by stratum, and the share of the sampled-row measurements that match their "
              "source cell.", {"stratum": "stratum", "checks_correct": "correct", "checks_error": "error", "checks_doubtful": "doubtful",
                               "row_measurements_checked": "sampled-row measurements checked", "row_measurements_match_pct":
                               "share that matches the source, %"}, show=SCt)
    # fixes
    F = fixes_table(X)
    if len(F):
        g = F.groupby("round").size().rename("fixes").reset_index()
        table("S07h_fixes", "Fixes made after each round", F,
              "One row per fix item of the fix lists and fix reports of the rounds: the round, the document, the item, what was fixed "
              "(shortened to 500 characters, reviewer packet numbers removed), its status where the document states one, and the "
              "sources it names, matched to PROBE source identifiers (PANGAEA numbers, DOIs, repository package ids and named "
              "sources). Fixes were written as rules in a loader or in the correction pass and took effect at the next rebuild. The "
              "status is the one the document states when it was written: an item marked open or question in one round was often "
              "fixed, or decided by the authors, in a later one (S6).",
              {"round": "round (SC: source-complete review)", "document": "fix list or report", "group": "section of the document",
               "item": "item id", "fix": "the fault and its fix", "status": "status stated", "sources_affected": "PROBE source ids named",
               "n_sources": "number of those"}, show=g)
    else:
        note_nc("S7", "fix table", "no fix documents found under --verif")


FIX_DOCS = [("1", "AUDIT_REPORT.md"), ("1", "reports/fix_*.md"), ("2", "round2_fixlist.md"), ("3", "AUDIT_REPORT_R3.md"),
            ("3", "fixes_r3/*.md"), ("4", "fixes_r4/*.md"), ("5", "AUDIT_REPORT_R5.md"), ("SC", "FIXES_SC.md"), ("SC", "fixes_sc/*.md"),
            ("6", "FIXES_R6.md"), ("6", "fixes_r6/*.md"), ("7", "fixes_r7/*.md")]


def split_items(text):
    """(group, item id, text) from a fix document in any of the layouts used: tables with an id column, bold items, numbered
    headings, numbered lists, 'P3-01:' lines and run-on 'L1 ... L2 ...' / '1 ... 2 ...' lines."""
    items, group, cur = [], "", None

    def flush():
        nonlocal cur
        if cur:
            items.append(tuple(cur))
        cur = None
    for ln in text.splitlines():
        s = ln.rstrip()
        if re.match(r"^#{1,2}\s", s):
            flush()
            group = s.strip("# ").strip()
            continue
        m = re.match(r"^\|\s*((?:F|R2-|S)\d+[a-z]?)\s*\|(.*)$", s)
        if m:
            flush()
            items.append((group, m.group(1), " | ".join(c.strip() for c in m.group(2).strip().strip("|").split("|"))))
            continue
        m = re.match(r"^#{3,4}\s+(\d+)\.\s+(.*)$", s)
        if m:
            flush()
            cur = [group, m.group(1), m.group(2)]
            continue
        m = re.match(r"^\s*(?:[-*]\s+)?\*\*([A-Z]{0,2}\d+(?:-\d+)?[a-z]?)[.:]?\s+(.*?)\*\*(.*)$", s)
        if m:
            flush()
            cur = [group, m.group(1), m.group(2) + " " + m.group(3)]
            continue
        m = re.match(r"^([A-Z]\d-\d{2}[a-z]?):\s*(.*)$", s)
        if m:
            flush()
            cur = [group, m.group(1), m.group(2)]
            continue
        m = re.match(r"^(\d{1,2})\.\s+(.*)$", s)
        if m:
            flush()
            cur = [group, m.group(1), m.group(2)]
            continue
        m = re.match(r"^(L?)(\d{1,2})\s+(\S.*)$", s)
        if m and m.group(2) == "1" or (m and cur is None and m.group(1) == "L"):
            flush()
            pre = m.group(1)
            line = s
            nxt, pos, parts = int(m.group(2)), 0, []
            while True:
                mm = re.compile(rf"(?:^|(?<=[.;)] ))({pre}{nxt})\s(?=\S)").search(line, pos)
                if not mm:
                    break
                parts.append((mm.group(1), mm.start(), mm.end()))
                pos, nxt = mm.end(), nxt + 1
            for k, (iid, a, b) in enumerate(parts):
                end = parts[k + 1][1] if k + 1 < len(parts) else len(line)
                items.append((group, iid, line[b:end]))
            continue
        m2 = re.match(r"^(L?)(\d{1,2})\s+(\S.*)$", s)
        if m2 and items and items[-1][1].lstrip("L").isdigit() and int(m2.group(2)) == int(items[-1][1].lstrip("L")) + 1:
            flush()
            pre = m2.group(1)
            line = s
            nxt, pos, parts = int(m2.group(2)), 0, []
            while True:
                mm = re.compile(rf"(?:^|(?<=[.;)] ))({pre}{nxt})\s(?=\S)").search(line, pos)
                if not mm:
                    break
                parts.append((mm.group(1), mm.start(), mm.end()))
                pos, nxt = mm.end(), nxt + 1
            for k, (iid, a, b) in enumerate(parts):
                end = parts[k + 1][1] if k + 1 < len(parts) else len(line)
                items.append((group, iid, line[b:end]))
            continue
        if cur is not None:
            if not s.strip():
                flush()
            elif len(cur[2]) < 700:
                cur[2] += " " + s.strip()
    flush()
    return items


def sources_named(text, X):
    ids = set()
    for m in re.finditer(r"src:[a-z]+:[\w\-.:/]+", text):
        if m.group(0).rstrip(".,;:)") in X.src_ids:
            ids.add(m.group(0).rstrip(".,;:)"))
    for m in re.finditer(r"(?<![\d.])(\d{5,6})(?![\d.])", text):
        sid = f"src:pangaea:{m.group(1)}"
        if sid in X.src_ids:
            ids.add(sid)
    for m in re.finditer(r"\b(A2[0-9A-Z]{7})\b", text):
        if f"src:adc:{m.group(1)}" in X.src_ids:
            ids.add(f"src:adc:{m.group(1)}")
    for m in re.finditer(r"10\.\d{4,9}/[^\s,;)\]]+", text):
        sid = "src:doi:" + m.group(0).rstrip(".").lower()
        if sid in X.src_ids:
            ids.add(sid)
    for m in re.finditer(r"(?i)bzpm[ _]?(\d{4})", text):
        ids.update(s for s in X.src_ids if f"bzpm_{m.group(1)}" in s)
    for m in re.finditer(r"ruor-(\d+)", text):
        sid = f"src:doi:10.20381/ruor-{m.group(1)}"
        if sid in X.src_ids:
            ids.add(sid)
    for m in re.finditer(r"LIT-[0-9a-f]{10}", text):
        ids.update(s for s in X.src_ids if m.group(0) in s)
        ids.update(X.lit_local.get(m.group(0), set()))
    named = [(r"OF ?4924", "src:gsc:of4924"), (r"OF ?6041", "src:gsc:of6041"), (r"OF ?6677", "src:gsc:of6677"),
             (r"\bYukon\b", "src:yukon:permafrost-geotech"), (r"Palmtag", "src:bolin:palmtag-2022-pedon-1"),
             (r"PermHg", "src:zenodo:18483492"), (r"\bNPDB\b", "src:aafc:npdb-v3"), (r"KSSL|NCSS|Lab Data Mart", "src:nrcs:ncss-scd-lab-data-mart"),
             (r"\bENA\b", "src:ena:permafrost_samples"), (r"\bPIN\b", "src:nrcan:pin-borehole"), (r"\bIRYP\b", "src:pangaea:940078"),
             (r"Karjalainen", "src:essd:essd-2022-144-supplement"), (r"Davies", "src:dataverse:10.7939_DVN_P2NGU0"),
             (r"MG-?RAST", "src:mgrast:permafrost_searches"), (r"wiDB", "src:widb:database"), (r"NCSCD", "src:bolin:ncscd-pedons-hugelius2013"),
             (r"\bNTGS\b", "src:ntgs:2022-002"), (r"\bNTGS\b", "src:ntgs:2019-012"), (r"\bMSU\b", "src:msu:tabular-ground-ice-database"),
             (r"Stolbovoi|GGD ?601", "src:nsidc:ggd601")]
    for rx_, sid in named:
        if re.search(rx_, text) and sid in X.src_ids:
            ids.add(sid)
    return sorted(ids)


def fixes_table(X):
    pd = X.pd
    X.lit_local = defaultdict(set)
    for sid, lc in X.q("SELECT source_id, local_copy FROM source WHERE local_copy IS NOT NULL"):
        m = re.search(r"LIT-[0-9a-f]{10}", lc or "")
        if m:
            X.lit_local[m.group(0)].add(sid)
    rows, dropped = [], 0
    for rnd, pattern in FIX_DOCS:
        for f in sorted(glob.glob(str(X.agentic / pattern))):
            t = Path(f).read_text(encoding="utf-8", errors="replace")
            for group, iid, text in split_items(t):
                if PLANT_RX.search(text) or PLANT_RX.search(group):
                    dropped += 1
                    continue
                if re.match(r"^(?:Tests?|Sync|Rebuild|Files?|Backups?|Open|Sources?|Scratch)\b", text.strip(), re.I):
                    continue
                st = re.search(r"\b(FIXED in code|FIXED|fixed|done|not fixed|NOT fixed|open|partly|question|deferred)\b", text)
                srcs = sources_named(text + " " + group, X)
                rows.append({"round": rnd, "document": str(Path(f).relative_to(X.agentic)).replace("\\", "/"),
                             "group": clean_text(group, 120), "item": iid, "fix": clean_text(text, 500),
                             "status": st.group(1).lower() if st else "", "sources_affected": "|".join(srcs), "n_sources": len(srcs)})
    X.fixes_dropped = dropped
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------------------------------------ S8 literature
def latest(out_dir, pattern):
    fs = glob.glob(str(out_dir / pattern))
    if not fs:
        return None
    return max(fs, key=lambda f: int(re.search(r"_(\d+)\.json$", f).group(1)) if re.search(r"_(\d+)\.json$", f) else 0)


def s8_literature(X):
    pd = X.pd
    H(2, "S8 Literature extraction")
    o = X.out_dir
    main = latest(o, "summary_extract_tables_psdb_rb_extract_[0-9]*.json")
    forced = latest(o, "summary_extract_tables_psdb_rb_extract_forced_*.json")
    rows = []

    def add(stage, metric, value, f):
        rows.append({"stage": stage, "metric": metric, "value": value, "file": Path(f).name if f else ""})
    scr = [("1 candidate list", "summary_screen_abstracts.json", [("screened_this_run", "abstracts screened by the local model"),
                                                                    ("by_answer.yes", "answer yes"), ("by_answer.likely", "answer likely"),
                                                                    ("by_answer.no", "answer no")]),
           ("1 candidate list", "summary_screen_ru_abstracts.json", [("screened_this_run", "Russian-language abstracts screened"),
                                                                       ("by_answer.yes", "answer yes"), ("by_answer.likely", "answer likely")]),
           ("1 candidate list", "summary_fetch_abstracts.json", [("records_requested", "records whose abstract was requested"),
                                                                  ("with_abstract", "with an abstract")]),
           ("2 retrieval", "summary_fetch_pdfs.json", [("candidates", "documents tried by open retrieval"), ("by_status.ok", "PDF obtained")]),
           ("2 retrieval", "summary_manual_retrieval.json", [("documents", "documents listed for manual retrieval")]),
           ("2 retrieval", "summary_bzpm.json", [("volumes_in_series_listed", "Reports on Polar and Marine Research volumes listed"),
                                                  ("volumes_selected", "volumes selected"), ("sample_tables_yes_or_likely",
                                                                                             "volumes with sample tables (yes or likely)")]),
           ("3 full-text screening", "summary_screen_fulltext.json", [("screened_this_run", "full texts screened (last run)"),
                                                                       ("by_answer.yes", "answer yes"), ("by_answer.likely", "answer likely")]),
           ("4 text layer", "summary_extract_text_gsc.json", [("done", "GSC documents with a text layer"), ("needs_ocr", "needing OCR")]),
           ("5 tables found", "summary_extract_tables_cpu.json", [("documents_selected", "documents selected for table finding"),
                                                                  ("scanned_or_image_listed_for_vision_step", "scanned or image documents")])]
    for stage, fn, keys in scr:
        d = jload(o / fn)
        if d is None:
            note_nc("S8", fn, "file not found")
            continue
        for k, lab in keys:
            v = d
            for part in k.split("."):
                v = v.get(part) if isinstance(v, dict) else None
            add(stage, lab, v, o / fn)
    pdl = (X.counts or {}).get("pipeline", {})
    if pdl.get("papers_indexed"):
        add("1 candidate list", "candidate documents indexed (paper: 'screened')", pdl["papers_indexed"], X.psdb / "dashboard" / "counts.json")
    keys = [("documents_processed", "documents processed"), ("documents_with_a_sample_table", "documents with a sample table"),
            ("tables_found", "tables found"), ("tables_mapped_by_the_model", "tables mapped by the model"),
            ("tables_mapped_as_sample_level", "tables mapped as sample data"), ("columns_confirmed_by_the_verifier",
                                                                                 "columns confirmed by the yes/no verification"),
            ("columns_close_match_kept_flagged", "columns kept on a close match, flagged"), ("columns_kept_without_a_verdict",
                                                                                               "columns kept without a verdict"),
            ("tables_loaded", "tables loaded"), ("tables_not_placed_no_coordinates", "tables not placed (no coordinates)"),
            ("rows_not_loaded_no_coordinates", "rows not loaded (no coordinates)"), ("rows_loaded", "rows loaded"),
            ("values_built", "values built"), ("positions_built", "positions built"), ("rows_matched_to_an_existing_sample",
                                                                                         "rows matched to a sample already loaded"),
            ("values_not_loaded_already_in_a_linked_dataset", "values not loaded: already in a linked dataset"),
            ("tables_listed_for_a_re_extraction", "tables listed for re-extraction")]
    for f, lab in ((main, "6 extraction and load (main run)"), (forced, "6 extraction and load (documents added outside the screening)")):
        d = jload(f) if f else None
        if not d:
            note_nc("S8", lab, "summary not found")
            continue
        for k, l_ in keys:
            add(lab, l_, d.get(k), f)
        dr = d.get("columns_dropped_by_the_verifier") or {}
        add(lab, "columns dropped by the yes/no verification", sum(dr.values()) if isinstance(dr, dict) else dr, f)
        fl = (d.get("extraction_failures") or {}).get("n")
        add(lab, "tables that failed a check (listed in extract_tables_failures.csv)", fl, f)
        flt = d.get("tables_filtered_before_the_model") or {}
        add(lab, "tables filtered before the model", sum(flt.values()) if isinstance(flt, dict) else flt, f)
    # literature documents contributing values
    lit = X.S1[X.S1.source_type == "literature"].copy()
    loc = X.vals[X.vals.source_id.isin(set(lit.source_id))][["source_id", "source_locator"]]

    def tkey(s):
        m = re.match(r"^(p\d+\s.*?)(?:\s*\[grid|\s+row\b)", s or "")
        return m.group(1) if m else None
    loc = loc.assign(t=loc.source_locator.map(tkey))
    nt = loc.dropna(subset=["t"]).groupby("source_id").t.nunique()
    lc = dict(X.q("SELECT source_id, local_copy FROM source"))
    lit["doc_id"] = lit.source_id.map(lambda s: (re.search(r"LIT-[0-9a-f]{10}", s) or re.search(r"LIT-[0-9a-f]{10}", lc.get(s) or "") or
                                                 re.search(r"[^/]+$", (lc.get(s) or "").replace(".pdf", "")) or [None])[0])
    lit["n_tables"] = lit.source_id.map(nt).fillna(0).astype(int)
    L = lit[["source_id", "doc_id", "citation", "doi", "document_kind", "n_tables", "n_samples_in_scope", "n_values_in_scope",
             "n_values_database"]].sort_values("n_values_in_scope", ascending=False)
    add("7 in the release", "literature documents contributing in-scope samples or values", len(L), None)
    add("7 in the release", "their in-scope samples", int(L.n_samples_in_scope.sum()), None)
    add("7 in the release", "their in-scope values", int(L.n_values_in_scope.sum()), None)
    S = pd.DataFrame(rows).sort_values("stage", kind="stable")
    P("Many measurements exist only in the tables of papers, theses and reports. The pipeline screens a candidate list with a local "
      "model (Qwen3-32B) on the abstracts, retrieves the documents it can, screens the full texts, extracts the text layer and finds "
      "the tables (from the publisher XML where there is one, else from ruled, booktabs, caption-anchored and plain-text layouts); "
      "the model maps each column to a variable, a unit and a role, code verifies every mapping against the document and asks a "
      "second yes-or-no question per column, and code copies the values from the cells. Tables whose samples cannot be placed on a map "
      "are not loaded. The numbers below come from the summary files of each stage; the screening and retrieval stages ran once, in "
      "several corpora, so their counts are those of the run recorded in each file, not one funnel.")
    table("S08a_literature_pipeline", "Stages of the literature extraction and their counts", S,
          "One row per counted quantity of a stage, with the file it comes from. Stage 6 is the extraction load of the last rebuild "
          "(main corpora, then the theses and papers added outside the screening).",
          {"stage": "stage", "metric": "what is counted", "value": "number", "file": "summary file in hpc/out (empty: computed "
                                                                                       "from the release)"}, show=S, show_rows=60)
    table("S08b_literature_documents", "Literature documents contributing values to the release", L,
          f"The {fmt(len(L))} documents whose extracted tables contribute in-scope samples or values to the release, with the number of "
          f"distinct tables their in-scope values come from (from the source locator: page and table), samples and values.",
          {"source_id": "PROBE source", "doc_id": "document id of the literature inventory", "citation": "citation", "doi": "DOI",
           "document_kind": "journal_article, report, thesis, ...", "n_tables": "tables contributing in-scope values",
           "n_samples_in_scope": "in-scope samples", "n_values_in_scope": "values in the analysis layer",
           "n_values_database": "measurements in the database"},
          show=L[["source_id", "n_tables", "n_samples_in_scope", "n_values_in_scope"]], show_rows=15)
    hold = X.psdb / "hpc" / "extract_hold_docs.txt"
    if hold.exists():
        lines = [ln for ln in hold.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
        cnt = Counter((ln.split()[1] if len(ln.split()) > 1 else "unspecified") for ln in lines)
        desc = {"elsevier": "documents harvested through the Elsevier text-and-data-mining route (full text kept on AWI systems only; "
                            "extraction with the local model; held until vetted)",
                "backlog": "documents extracted after the main runs (the backlog), held after the round-7 fix check found errors in most "
                           "of their samples",
                "slipped": "documents loaded past the first hold list (partly loaded before; their new tables not vetted), held again"}
        Hd = pd.DataFrame([{"reason": k, "documents": v, "description": desc.get(k, "")} for k, v in cnt.most_common()])
        table("S08c_documents_held", "Documents held out of this release, by reason (counts only)", Hd,
              f"{fmt(len(lines))} documents extracted from the literature are held out of this release (hpc/extract_hold_docs.txt). "
              f"They are listed here as counts only; they enter a later release after their tables are vetted.",
              {"reason": "reason code of the hold list", "documents": "documents", "description": "what the reason means"}, show=Hd)
    fl = read_csv_rows(o / "extract_tables_failures.csv")
    if fl:
        F = pd.DataFrame(Counter(r.get("reason", "") for r in fl).most_common(), columns=["reason", "tables"])
        write_csv(F, "S08d_extraction_failures_by_reason")
        P(f"The last extraction run listed {fmt(len(fl))} tables that failed a check, by reason in `tables/S08d_extraction_failures_by_reason.csv`.")


# ------------------------------------------------------------------------------------------------------------------ S9 content
def s9_content(X):
    pd = X.pd
    H(2, "S9 Content statistics")
    smp = X.samples.copy()
    smp["n_values"] = smp.sample_id.map(X.nval_smp).fillna(0).astype(int)
    srcn = X.smp_src.groupby("sample_id").source_id.first()
    smp["first_source"] = smp.sample_id.map(srcn)

    def by(col, order=None):
        g = smp.groupby(col).agg(samples=("sample_id", "size"), sites=("site_id", "nunique"), values=("n_values", "sum"),
                                 samples_with_values=("n_values", lambda s: int((s > 0).sum()))).reset_index()
        ns = X.smp_src.merge(smp[["sample_id", col]], on="sample_id").groupby(col).source_id.nunique()
        g["sources"] = g[col].map(ns).fillna(0).astype(int)
        if order:
            g["_o"] = g[col].map({k: i for i, k in enumerate(order)}).fillna(99)
            g = g.sort_values("_o").drop(columns="_o")
        else:
            g = g.sort_values("samples", ascending=False)
        return g
    fam = X.vals.groupby("family").agg(values=("sample_id", "size"), samples=("sample_id", "nunique"), variables=("variable_code", "nunique"),
                                       sources=("source_id", "nunique")).reset_index()
    fs = X.vals[["sample_id", "family"]].drop_duplicates().merge(smp[["sample_id", "site_id"]], on="sample_id")
    fam["sites"] = fam.family.map(fs.groupby("family").site_id.nunique())
    fam["label"] = fam.family.map(FAMILY_LABEL)
    fam = fam.sort_values("values", ascending=False)
    smp["zone_name"] = smp.zone.map(ZONE_NAME)
    smp["decade"] = smp.year.map(lambda y: f"{int(y) // 10 * 10}s" if y is not None and not (isinstance(y, float) and math.isnan(y)) else "not dated")
    smp["frozen"] = smp.frozen_state.fillna("not stated")
    lab = dict(X.q("SELECT code, label FROM vocab_term WHERE slot = 'material_type'"))
    smp["material"] = smp.material_type_code.map(lambda c: f"{c} ({lab.get(c, '')})" if isinstance(c, str) else "not coded")
    smp["sf_type"] = smp.sf_type_code.fillna("not coded")
    tabs = [("S09a_by_family", "Values, samples and sites by family of variables", fam,
             "Families of variables in the analysis layer: values, samples with at least one value, variables, sources and sites.",
             {"family": "family code", "values": "values", "samples": "samples", "variables": "variables", "sources": "sources",
              "sites": "sites", "label": "family"}),
            ("S09b_by_region", "Samples by region", by("region"), "In-scope samples by region (the regions of the paper figures).", None),
            ("S09c_by_permafrost_zone", "Samples by permafrost zone", by("zone_name", [ZONE_NAME[k] for k in (4, 3, 2, 1, 0)]),
             "In-scope samples by the permafrost zone of their site (Obu et al., 2019; the zone at the point, else the best zone within "
             "the site's radius; sites at sea and on the margins can lie outside the zones of the map).", None),
            ("S09d_by_depth", "Samples by depth bin", by("depth_bin", BIN_LABEL + ["no depth"]),
             "In-scope samples by the depth of their middle (metres below the surface), in the bins of the products.", None),
            ("S09e_by_material", "Samples by material", by("material"), "In-scope samples by material code.", None),
            ("S09f_by_frozen_state", "Samples by frozen state as the source states it", by("frozen"),
             "The frozen state is stored only where the source states it for the sample.", None),
            ("S09g_by_decade", "Samples by decade of sampling", by("decade"),
             "Decade of the sample's collection date, else of the start of its sampling feature; 'not dated' where neither is known.", None),
            ("S09h_by_feature_type", "Samples by type of sampling feature", by("sf_type"), "Boreholes, cores, pits, exposures and others.",
             None)]
    P(f"The release holds {fmt(len(smp))} in-scope samples at {fmt(smp.site_id.nunique())} sites in {fmt(smp.sf_id.nunique())} sampling "
      f"features, with {fmt(len(X.vals))} values. {fmt(int((smp.n_values > 0).sum()))} samples carry at least one value of the analysis "
      f"layer; the others are described (material, ice, frozen state) or carry only values left out of the analysis layer. "
      f"{fmt(int(smp.depth_m.notna().sum()))} samples have a depth, {fmt(int(smp.frozen_state.notna().sum()))} a stated frozen state and "
      f"{fmt(int(smp.year.notna().sum()))} a sampling year.")
    cols = {"samples": "in-scope samples", "sites": "their sites", "values": "values of the analysis layer",
            "samples_with_values": "samples with at least one value", "sources": "sources reporting those samples"}
    for tid, title, df, intro, c in tabs:
        if tid == "S09g_by_decade":
            df = df.assign(_k=df.decade.map(lambda d: 9999 if d == "not dated" else int(d[:4]))).sort_values("_k").drop(columns="_k")
        table(tid, title, df, intro, c or cols, show=df, show_rows=25)
    rf = X.vals[["sample_id", "family"]].drop_duplicates().merge(smp[["sample_id", "region"]], on="sample_id")
    RF = rf.pivot_table(index="region", columns="family", values="sample_id", aggfunc="count", fill_value=0).reset_index()
    table("S09i_region_by_family", "Samples with values by region and family", RF,
          "Samples with at least one value of each family, per region.", {"region": "region"}, show=RF)
    cz = X.rel / "products" / "coverage_zones.csv"
    if cz.exists():
        Z = pd.read_csv(cz)
        write_csv(Z, "S09j_coverage_zones")
        piv = Z[Z.family == "any"].pivot_table(index="zone", columns="depth_bin", values="n_samples", aggfunc="sum", fill_value=0)
        piv = piv.reindex(columns=[c for c in BIN_LABEL + ["no depth"] if c in piv.columns]).reset_index()
        DOC.append(f"**Table S9j. Coverage by permafrost zone, depth bin and family** (`tables/S09j_coverage_zones.csv`, {fmt(len(Z))} rows)")
        DOC.append("")
        P("A copy of products/coverage_zones.csv of the release: samples and sites per permafrost zone, depth bin and family ('any': all "
          "samples). Columns: `zone` permafrost zone of the site; `depth_bin` standard depth bin; `family` family or 'any'; `n_samples` "
          "in-scope samples; `n_sites` sites. All samples by zone and depth bin:")
        P(md_table(piv))


# ------------------------------------------------------------------------------------------------------------------ S10 release
def s10_release(X):
    pd = X.pd
    H(2, "S10 Release and products")
    import pyarrow.parquet as pq
    rows = []
    for p in sorted(X.rel.rglob("*")):
        if p.is_file():
            rel = p.relative_to(X.rel).as_posix()
            nrow, ncol = None, None
            pp = p.with_suffix(".parquet")
            if pp.exists():
                try:
                    md = pq.ParquetFile(pp).metadata
                    nrow, ncol = md.num_rows, md.num_columns
                except Exception:                                   # noqa: BLE001
                    pass
            rows.append({"path": rel, "layer": rel.split("/")[0] if "/" in rel else "(top)", "format": p.suffix.lstrip("."),
                         "bytes": p.stat().st_size, "rows": nrow, "columns": ncol})
    RF = pd.DataFrame(rows)
    lay = RF.groupby("layer").agg(files=("path", "size"), megabytes=("bytes", lambda b: round(b.sum() / 1e6, 1))).reset_index()
    P(f"The release ({X.rel.name}) has four parts. analysis/ is the analysis layer: in-scope samples only, one long table per family "
      f"in canonical units (questionable and bad values left out, derived values marked), a wide table with one column per frequent "
      f"variable (at least 1,000 samples) and the sources. core/ is the provenance layer: every base table of the database, all rows, "
      f"with every value as given, its normalisation, flags and source locator. products/ holds the derived products. dictionary/ "
      f"describes every table and field (Frictionless data package) and holds the variables and the vocabulary. Every table is "
      f"written as CSV and as Parquet.")
    P(md_table(lay))
    table("S10a_release_files", "Files of the release", RF, "Every file of the release with its size and, for tables, rows and columns "
          "(from the Parquet metadata).", {"path": "path in the release", "layer": "analysis, core, dictionary, products",
                                           "format": "csv, parquet, json", "bytes": "size", "rows": "rows", "columns": "columns"})
    fr = []
    for pkg in (X.rel / "dictionary" / "datapackage.json", X.rel / "products" / "datapackage.json"):
        d = jload(pkg) or {}
        for res in d.get("resources", []):
            for fld in res.get("schema", {}).get("fields", []):
                fr.append({"package": pkg.parent.name + "/datapackage.json", "resource": res.get("name"), "path": res.get("path"),
                           "resource_title": res.get("title"), "field": fld.get("name"), "type": fld.get("type"),
                           "description": fld.get("description")})
    FR = pd.DataFrame(fr)
    nodesc = int((FR.description.fillna("") == "").sum()) if len(FR) else 0
    table("S10b_release_fields", "Every table and field of the release", FR,
          f"The field-by-field dictionary of the two data packages: {fmt(FR.resource.nunique() if len(FR) else 0)} resources and "
          f"{fmt(len(FR))} fields; {fmt(nodesc)} fields carry no description (columns of core/ whose schema comment is empty).",
          {"package": "data package", "resource": "table", "path": "file", "resource_title": "title", "field": "field",
           "type": "type", "description": "description"},
          show=FR.groupby(["package", "resource"]).size().rename("fields").reset_index() if len(FR) else None, show_rows=40)
    prod = jload(X.rel / "products" / "datapackage.json") or {}
    pr = [{"product": r.get("name"), "title": r.get("title"), "description": r.get("description"),
           "rows": int(RF[RF.path == f"products/{r.get('name')}.csv"].rows.iloc[0]) if len(RF[RF.path == f"products/{r.get('name')}.csv"])
           and pd.notna(RF[RF.path == f"products/{r.get('name')}.csv"].rows.iloc[0]) else None} for r in prod.get("resources", [])]
    PR = pd.DataFrame(pr)
    bp = docstring_of(X.psdb / "release" / "build_products.py")
    table("S10c_products", "The products of the release", PR,
          "Depth-binned profiles per sampling feature (profiles) and per site (site_profiles) in six standard bins (0-0.3, 0.3-1, 1-2, "
          "2-5, 5-10 and more than 10 m): the number of samples, median, quartiles and range of each profile variable, each on its own "
          "basis, and the shares of organic, ice and frozen samples; an index of the profiles; a 1° × 2° coverage grid north of 45° N "
          "with the area of each permafrost zone and the samples per family; and the coverage per zone, depth bin and family.",
          {"product": "table in products/", "title": "title", "description": "definition", "rows": "rows"}, show=PR)
    m = re.search(r"Bases are never merged.*?counted\.", bp, re.S)
    if m:
        P("Rules of the products (release/build_products.py): " + re.sub(r"\s+", " ", m.group(0)))
    # worked examples
    H(3, "S10.1 Worked examples with the loader")
    ex_out = examples(X)
    P("The loader (release/probe_loader/probe.py, pandas only) reads the release without a database. The examples below are the "
      "README examples of the code repository (release/build_readme.py) and of the loader, a reproduction of the numbers of Fig. 11 "
      "from the products, and a selection by region with its references. All are in `examples/probe_examples.py`; the outputs shown "
      "were produced by running them on the release.")
    for title, code, out in ex_out:
        P(f"**{title}**")
        DOC.append("```python")
        DOC.extend(code.strip("\n").splitlines())
        DOC.append("```")
        DOC.append("")
        if out:
            P(out)


def examples(X):
    """run the examples; return (title, code, markdown of the outcome)."""
    pd = X.pd
    res = []
    sys.path.insert(0, str(X.psdb / "release" / "probe_loader"))
    import probe
    rel = str(X.rel)
    readme = (X.psdb / "release" / "build_readme.py").read_text(encoding="utf-8")
    m = re.search(r"```python\n(.*?)```", readme, re.S)
    code_readme = m.group(1) if m else ""
    loader_doc = docstring_of(X.psdb / "release" / "probe_loader" / "probe.py")
    code_loader = "\n".join(ln[4:] for ln in loader_doc.splitlines() if ln.startswith("    "))
    code_fig11 = '''import statistics
import pandas as pd
import probe

db = probe.Release(RELEASE)
cells = db.product("coverage_cells")
pf = cells[cells.permafrost_km2 >= 1000]                     # cells with at least 1000 km2 of permafrost (Fig. 11a)
gap = pf[pf.n_samples == 0]
print(len(pf), "cells,", len(gap), "without a sample,", round(100 * gap.permafrost_km2.sum() / pf.permafrost_km2.sum(), 1), "% of their permafrost area")

# Fig. 11b, c: site medians per depth bin, summarised by permafrost zone (each site counts once)
sp = db.product("site_profiles")
zone = (db.samples.drop_duplicates("site_id").set_index("site_id").permafrost_zone   # zone of each site, as released
        .replace({"sporadic": "sporadic or isolated", "isolated": "sporadic or isolated"}))
sp = sp[sp.variable.isin(["water_content_gravimetric_dry", "total_organic_carbon"]) & sp["median"].notna()]
sp = sp.assign(zone=sp.site_id.map(zone)).dropna(subset=["zone"])
rows = []
for (zn, b, v), g in sp.groupby(["zone", "depth_bin", "variable"]):
    xs = list(g["median"])
    q = statistics.quantiles(xs, n=4) if len(xs) > 1 else [xs[0]] * 3   # the quartiles of the figure (exclusive method)
    rows.append([zn, b, v, len(xs), round(statistics.median(xs), 3), round(q[0], 3), round(q[2], 3)])
fig11 = pd.DataFrame(rows, columns=["zone", "depth_bin", "variable", "n_sites", "median", "q25", "q75"])
fig11 = fig11[fig11.n_sites >= 5]                            # combinations with fewer than five sites are not drawn
print(fig11)
'''
    code_region = '''import probe

db = probe.Release(RELEASE)
ice = db.values(["ice_content_volumetric", "ice_content_gravimetric", "excess_ice_content", "visible_ice_content"],
                bbox=(68, 70.5, -141, -132))                 # ground-ice values, Mackenzie Delta and corridor
ice = ice[~ice.censoring.isin(["lt", "le", "gt", "ge", "not_detected", "range"])]   # bounds and non-detects set aside
print(ice.groupby("variable_code").value.describe()[["count", "50%"]])
print(db.cite(ice)[["source_id", "n_in_selection", "licence_code"]].head(10))
print(db.cite_text(ice, "text").splitlines()[0])
'''
    out_lines = []
    script = ["\"\"\"Worked examples of the PROBE Supplement (S10.1), written by release/build_supplement.py.",
              "Set RELEASE to the folder of the release; probe.py must be importable.\"\"\"", "RELEASE = 'path/to/release'   # the unzipped release folder", ""]
    for title, code in (("README of the code repository", code_readme), ("Docstring of the loader", code_loader),
                        ("Fig. 11 from the products", code_fig11), ("Ground ice of a region, with its references", code_region)):
        ns = {"RELEASE": rel}
        run = code.replace('"path/to/release"', "RELEASE")
        buf = io.StringIO()
        outcome = ""
        try:
            with contextlib.redirect_stdout(buf):
                exec(compile(run, title, "exec"), ns)              # noqa: S102
            outcome = describe_ns(X, title, ns, buf.getvalue())
        except Exception as e:                                    # noqa: BLE001
            outcome = f"The example stopped with {type(e).__name__}: {e}"
            note_nc("S10", f"example '{title}'", f"{type(e).__name__}: {e}")
        res.append((title, run, outcome))
        script += [f"# ---- {title}", run.strip("\n"), ""]
    (OUT / "examples").mkdir(exist_ok=True)
    (OUT / "examples" / "probe_examples.py").write_text("\n".join(script) + "\n", encoding="utf-8")
    return res


def describe_ns(X, title, ns, printed):
    pd = X.pd
    if title.startswith("README"):
        fam, toc = ns.get("db").families(), ns.get("toc")
        cit = ns["db"].cite(toc)
        return (f"Outcome: families() lists {len(fam)} families; the selection holds {fmt(len(toc))} total-organic-carbon values between "
                f"65 and 75° N and 100 and 180° E from {fmt(toc.sample_id.nunique())} samples, supported by {fmt(len(cit))} sources "
                f"(the largest supports {fmt(int(cit.n_in_selection.iloc[0]) if len(cit) else 0)} values).")
    if title.startswith("Docstring"):
        toc, wide = ns.get("toc"), ns.get("wide")
        return (f"Outcome: {fmt(len(toc))} total-organic-carbon values in the whole release; the wide selection holds {fmt(len(wide))} samples "
                f"with total organic carbon or dry bulk density between 60 and 75° N and 100 and 180° E; the BibTeX of the "
                f"total-organic-carbon values has {fmt(printed.count('@misc{'))} entries.")
    if title.startswith("Fig. 11"):
        f11 = ns["fig11"]
        cells, pf, gap = ns["cells"], ns["pf"], ns["gap"]
        X.fig11 = f11
        txt = (f"Outcome: {fmt(len(pf))} cells hold at least 1000 km² of permafrost; {fmt(len(gap))} of them hold no sample, "
               f"{fmt(round(100 * gap.permafrost_km2.sum() / pf.permafrost_km2.sum(), 1))} % of their permafrost area (Fig. 11a). "
               f"The site profiles give {fmt(len(f11))} zone, depth-bin and variable combinations with five sites or more (Fig. 11b, c):\n\n"
               + md_table(f11))
        bundle = X.data / "figures" / "bundle" / "profile_zone.csv"
        if bundle.exists():
            b = pd.read_csv(bundle)
            mm = f11.merge(b, on=["zone", "depth_bin", "variable"], suffixes=("", "_fig"))
            d = (mm[["n_sites", "median", "q25", "q75"]].values - mm[["n_sites_fig", "median_fig", "q25_fig", "q75_fig"]].values)
            txt += (f"\n\nAgainst the figure bundle of the paper ($DATA/figures/bundle/profile_zone.csv): {fmt(len(mm))} of {fmt(len(f11))} "
                    f"combinations matched, largest absolute difference {fmt(float(abs(d).max()) if len(mm) else float('nan'), 3)}.")
        else:
            note_nc("S10", "comparison with the Fig. 11 bundle", "profile_zone.csv not found in $DATA/figures/bundle")
        txt += ("\n\nThe zone of each site is read from the release (analysis/samples, permafrost_zone), so Fig. 11 is reproduced from "
                "the release alone.")
        return txt
    if title.startswith("Ground ice"):
        ice = ns["ice"]
        cit = ns["db"].cite(ice)
        byv = ice.groupby("variable_code").size()
        niv = ice.interval_id.nunique() if "interval_id" in ice else 0
        return (f"Outcome: {fmt(len(ice))} ground-ice values (bounds and non-detects set aside) from {fmt(ice.sample_id.nunique())} samples "
                f"and {fmt(niv)} logged intervals of borehole logs between 68 and 70.5° N and 141 and 132° W (" + ", ".join(f"{k} {fmt(int(v))}" for k, v in byv.items()) +
                f"), supported by {fmt(len(cit))} source{'s' if len(cit) != 1 else ''}.")
    return ""


# ------------------------------------------------------------------------------------------------------------------ S11 processing
ADAPTERS = ["pangaea_adapter", "compilations_adapter", "canada_adapter", "soils_adapter", "yukon_adapter", "msu_tabular_adapter",
            "discovery_adapter", "extract_tables_load", "repos_adapter"]
SUMMARY_OF = {"pangaea_adapter": "summary_pangaea_adapter.json", "compilations_adapter": "summary_compilations.json",
              "canada_adapter": "summary_canada.json", "soils_adapter": "summary_soils.json", "yukon_adapter": "summary_yukon.json",
              "msu_tabular_adapter": "summary_msu_tabular.json", "discovery_adapter": "summary_discovery_adapter.json",
              "extract_tables_load": "summary_extract_tables_psdb_rb_extract_*.json", "repos_adapter": "summary_repos.json"}
PREFIX_ADAPTER = [("src:pangaea:940078", "compilations_adapter"), ("src:pangaea:", "pangaea_adapter"),
                  ("src:bolin:", "compilations_adapter"), ("src:zenodo:18483492", "compilations_adapter"), ("src:essd:", "compilations_adapter"),
                  ("src:dataverse:", "compilations_adapter"), ("src:gsc:", "canada_adapter"), ("src:ntgs:", "canada_adapter"),
                  ("src:nrcan:", "canada_adapter"), ("src:aafc:", "soils_adapter"), ("src:nrcs:", "soils_adapter"),
                  ("src:nsidc:", "soils_adapter"), ("src:yukon:", "yukon_adapter"), ("src:msu:", "msu_tabular_adapter"),
("src:widb:", "discovery_adapter"), ("src:essdive:", "discovery_adapter"),
                  ("src:doi:", "extract_tables_load"), ("src:doc:", "extract_tables_load")]


def s11_processing(X):
    pd = X.pd
    H(2, "S11 Processing and rebuild")
    # run order
    rows = []
    for fn, phase in (("rebuild_chain.sh", "load"), ("after_load.sh", "after load")):
        p = X.psdb / "hpc" / "jobs" / fn
        for ln in p.read_text(encoding="utf-8").replace("\\\n", " ").splitlines():
            s_ = ln.strip()
            if s_.startswith(("#", "sub()")) or not re.search(r"\bsub\s+psdb_|sbatch\s", s_) or "squeue" in s_:
                continue
            var = re.match(r"^(\w+)=", s_)
            jm = re.search(r"-J\s+\"?([\w-]+)", s_) or re.search(r"\bsub\s+(psdb_\w+)", s_)
            job = jm.group(1) if jm else ""
            dep = re.search(r"after(?:any|ok):\"?\$\{?(\w+)", s_) or re.search(r"\bsub\s+psdb_\w+\s+\"\$(\w+)\"", s_)
            dtype = re.search(r"after(any|ok)", s_)
            scripts = re.findall(r"(?:hpc|dashboard)/[\w/]+\.(?:py|sbatch)", s_)
            py = [x for x in scripts if x.endswith(".py")]
            sb = [x for x in scripts if x.endswith(".sbatch")]
            target = py[0] if py else (sb[0] if sb else "")
            if sb:
                try:
                    t = (X.psdb / sb[0]).read_text(encoding="utf-8")
                    run_ = [ln_ for ln_ in t.splitlines() if ln_.strip() and not ln_.lstrip().startswith("#")]
                    pys = [m_.group(1) for ln_ in run_ for m_ in [re.search(r"(\w+\.py)\"?(?:\s+(\w+))?", ln_)] if m_]
                    if not py and pys:
                        sub_cmd = re.search(rf"{re.escape(pys[0])}\"?\s+(build|load|map|tables)\b", " ".join(run_))
                        target = f"{sb[0]} -> {pys[0]}" + (f" {sub_cmd.group(1)}" if sub_cmd else "")
                    jn = re.search(r"#SBATCH\s+(?:-J|--job-name[= ])\s*(\S+)", t)
                    if jn and not job:
                        job = jn.group(1) + " (set in the job script)"
                except OSError:
                    pass
            args = ""
            m_ = re.search(r"\.py\s+([^)]*)\)", s_)
            if m_:
                args = m_.group(1).strip()
            if "EXTRACT_ARGS" in s_:
                args = re.search(r'EXTRACT_ARGS="([^"]*)"', s_).group(1) if re.search(r'EXTRACT_ARGS="([^"]*)"', s_) else ""
            rows.append({"phase": phase, "step": len(rows) + 1, "variable": var.group(1) if var else "", "job_name": job,
                         "script": target, "arguments": args, "waits_for": dep.group(1) if dep else "",
                         "dependency": ("afterany" if (dtype and dtype.group(1) == "any") or (not dtype and dep) else
                                        "afterok" if dtype else "")})
    RO = pd.DataFrame(rows)
    P("The database is rebuilt from the raw source files on the AWI high-performance computer (Albedo) by hpc/jobs/rebuild_chain.sh: "
      "a snapshot of the current database, then the loaders one after the other (the first recreates the database), each waiting "
      "for the previous one to end whatever its outcome (afterany), so that a loader that stops leaves the others running; then the "
      "steps of hpc/jobs/after_load.sh, each waiting for the success of the one before (afterok) from the linkage on.")
    table("S11a_run_order", "Run order of the rebuild", RO, "Every job of a full rebuild in the order it is submitted.",
          {"phase": "load or after-load step", "step": "order", "variable": "shell variable holding the job id", "job_name": "Slurm job name",
           "script": "script run", "arguments": "arguments", "waits_for": "job it waits for", "dependency": "afterany or afterok"},
          show=RO[["step", "phase", "job_name", "script", "dependency"]], show_rows=30)
    # adapters
    texts = {}
    for a in ADAPTERS:
        pat = SUMMARY_OF[a]
        f = latest(X.out_dir, pat) if "*" in pat else (X.out_dir / pat if (X.out_dir / pat).exists() else None)
        fs = [f] if f else []
        if a == "extract_tables_load":
            f2 = latest(X.out_dir, "summary_extract_tables_psdb_rb_extract_forced_*.json")
            if f2:
                fs.append(f2)
        texts[a] = (fs, " ".join(Path(x).read_text(encoding="utf-8", errors="replace") for x in fs))
    adapter_of = {}
    for sid in X.src.source_id:
        pref = next((ad for p_, ad in PREFIX_ADAPTER if sid.startswith(p_)), None)
        if pref is None:
            hit = [a for a in ADAPTERS if re.search(re.escape(sid) + r"(?![\w:.-])", texts[a][1])]
            pref = hit[0] if hit else "repos_adapter"
        adapter_of[sid] = pref
    smp_db = dict(X.q("SELECT source_id, COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind = 'sample' GROUP BY source_id"))
    val_db = dict(X.q("SELECT source_id, COUNT(*) FROM measurement GROUP BY source_id"))
    smp_in = X.smp_src.groupby("source_id").sample_id.nunique()
    val_in = X.vals.groupby("source_id").size()
    rows = []
    for a in ADAPTERS:
        doc = docstring_of(X.psdb / "hpc" / f"{a}.py")
        first = clean_text(doc.split("\n\n")[0], 700)
        inputs = [clean_text(ln, 200) for ln in doc.splitlines()
                  if re.search(r"raw/|https?://|\$DATA|\.csv|\.txt|\.tab|\.mdb|\.xlsx?|API|Elasticsearch|portal|zip", ln)][:6]
        srcs = [s for s, ad in adapter_of.items() if ad == a]
        fs = texts[a][0]
        rows.append({"adapter": ("hpc/extract_tables.py build (load code in hpc/extract_tables_load.py)" if a == "extract_tables_load"
                                 else f"hpc/{a}.py"), "what_it_loads": first, "inputs": " / ".join(inputs),
                     "sources_database": len(srcs), "sources_in_scope": len(set(srcs) & X.inscope_src),
                     "samples_database": sum(smp_db.get(s, 0) for s in srcs),
                     "samples_in_scope": int(sum(smp_in.get(s, 0) for s in srcs)),
                     "values_database": sum(val_db.get(s, 0) for s in srcs), "values_in_scope": int(sum(val_in.get(s, 0) for s in srcs)),
                     "summary_files": " ".join(Path(x).name for x in fs),
                     "summary_written": " ".join(datetime.fromtimestamp(Path(x).stat().st_mtime).strftime("%Y-%m-%d %H:%M") for x in fs)})
    AD = pd.DataFrame(rows)
    P("A sample reported by sources of two loaders counts for both, so the sample columns of S11b add up to more than the totals. "
      "Sources are assigned to a loader by their identifier prefix; a source whose prefix belongs to no single loader goes to the "
      "loader whose summary file names it, else to the repository adapter.")
    table("S11b_adapters", "What each loader reads and loads", AD,
          "One row per loader of the rebuild: the first paragraph of its documentation, the input files or interfaces it names, and the "
          "sources, samples and values it holds in the database and in the release scope.",
          {"adapter": "loader", "what_it_loads": "first paragraph of its docstring", "inputs": "inputs named in the docstring",
           "sources_database": "sources", "sources_in_scope": "in-scope sources", "samples_database": "samples",
           "samples_in_scope": "in-scope samples", "values_database": "measurements", "values_in_scope": "values of the analysis layer",
           "summary_files": "summary file(s) of the last run in hpc/out", "summary_written": "when it was written"},
          show=AD[["adapter", "sources_database", "sources_in_scope", "samples_in_scope", "values_in_scope"]])
    # corrections
    cd = docstring_of(X.psdb / "hpc" / "corrections.py")
    rules = []
    sec = cd.split("Rules", 1)[1] if "Rules" in cd else ""
    sec = re.split(r"\nRound 4", sec)[0]
    cur = None
    for ln in sec.splitlines():
        m = re.match(r"^\s{2}(\w+)\s{2,}(.*)$", ln)
        if m:
            cur = [m.group(1), m.group(2).strip()]
            rules.append(cur)
        elif cur and ln.strip():
            cur[1] += " " + ln.strip()
    later = re.findall(r"(Round 4.*?|Round 5.*?|Source-complete review.*?|Round 6.*?|Round 7.*?|Cut of 2026-11-04.*?|Review of the release.*?|Comments of a co-author.*?)"
                       r"(?=\n\s*\nCut of|\n\s*\nReview of|\n\s*\nComments of|\nRound \d|\nSource-complete|\nRun:|\Z)", cd, re.S)
    marks = Counter()
    for tbl in ("measurement", "sample", "site", "sampling_feature", "position", "interval"):
        col = "qc_note" if tbl == "measurement" else "note"
        try:
            for (nt,) in X.c.execute(f"SELECT {col} FROM {tbl} WHERE {col} LIKE '%[audit-fix:%'"):
                for k in set(re.findall(r"\[audit-fix:([\w-]+)\]", nt or "")):
                    marks[(tbl, k)] += 1
        except sqlite3.OperationalError:
            continue
    summ = jload(X.out_dir / "summary_corrections.json") or {}

    def short(v):
        if isinstance(v, dict):
            flat = {k: vv for k, vv in v.items() if isinstance(vv, (int, float))}
            return json.dumps(flat)[:300] if flat else (json.dumps(v)[:300] if v else "{}")
        return json.dumps(v)[:300]
    cr = []
    names = [r[0] for r in rules] + sorted({k for (_, k) in marks} - {r[0] for r in rules})
    for nm in names:
        desc = next((r[1] for r in rules if r[0] == nm), "")
        cr.append({"step": nm, "what_it_does": clean_text(desc, 600),
                   **{f"rows_marked_{t}": marks.get((t, nm), 0) for t in ("measurement", "sample", "site", "sampling_feature")},
                   "last_run_summary": short(summ.get(nm)) if nm in summ else ""})
    CR = pd.DataFrame(cr)
    P(f"After every load the correction pass (hpc/corrections.py, first step of after_load.sh) applies the rules that concern no "
      f"single source. Each correction keeps the value as given and writes what it did into the row's note with the marker "
      f"'[audit-fix:<step>]'; a row that already carries the marker is skipped, so the pass can run twice without effect. The counts "
      f"of S11c are the rows of the current database that carry each marker; the summary of the last run "
      f"(hpc/out/summary_corrections.json, {summ.get('date', '')}) counts only what that run changed, and most steps found nothing "
      f"left to change because the loaders now apply the same rules themselves.")
    for blk in later:
        P("- " + re.sub(r"\s+", " ", blk.strip()))
    table("S11c_corrections", "Steps of the correction pass", CR,
          "Every step of the correction pass with its documentation and the rows that carry its marker.",
          {"step": "step", "what_it_does": "documentation of the step", "rows_marked_measurement": "measurements with the marker",
           "rows_marked_sample": "samples", "rows_marked_site": "sites", "rows_marked_sampling_feature": "sampling features",
           "last_run_summary": "what the last run reports for the step"},
          show=CR[["step", "rows_marked_measurement", "rows_marked_sample", "rows_marked_site"]], show_rows=30)
    # language models
    H(3, "S11.1 Use of language models")
    main = jload(latest(X.out_dir, "summary_extract_tables_psdb_rb_extract_[0-9]*.json") or "") or {}
    sa = jload(X.out_dir / "summary_screen_abstracts.json") or {}
    model = Path(sa.get("model", "Qwen3-32B")).name
    llm_ia = X.q("SELECT COUNT(*) FROM identity_assertion WHERE evidence LIKE '%llm%'")[0][0]
    nb = {r: len({x["batch"] for x in (read_csv_rows(X.agentic / bc) or [])}) for r, _, bc, *_ in ROUNDS}
    P(f"Language models were used at two points, and neither produces a value (Sect. 3.7 of the paper). A model running locally on "
      f"the HPC ({model}) screened abstracts and full texts ({fmt(sa.get('screened_this_run'))} abstracts in the run recorded in "
      f"summary_screen_abstracts.json) and proposes, for each column of a literature table or a repository file, the variable, unit "
      f"and role it holds; code verifies each proposal against the document, asks a second yes-or-no question per column and copies "
      f"the values. In the last extraction load the model mapped {fmt(main.get('tables_mapped_by_the_model'))} tables; the "
      f"verification confirmed {fmt(main.get('columns_confirmed_by_the_verifier'))} columns, kept "
      f"{fmt(main.get('columns_close_match_kept_flagged'))} on a close match with a flag, and dropped "
      f"{fmt(sum((main.get('columns_dropped_by_the_verifier') or {}).values()))}; code corrected "
      f"{fmt(sum((main.get('mappings_corrected_by_code') or {}).values()))} mappings (column numbers, units, headings). In the linkage "
      f"a model may give a second opinion on a pair, recorded as metadata ({fmt(llm_ia)} assertions carry such evidence). "
      f"Language-model agents were used as verifiers (S7): they compared records with their sources and changed nothing; the rounds "
      f"used " + ", ".join(f"{fmt(v)} batches in round {k}" for k, v in nb.items() if v) + ". The same local model was tested as a "
      f"reviewer on the packets of round 5 and not used to measure error rates (Sect. 4.3 of the paper). The verifier agents and the "
      f"coding assistant with whose help the code was written were Claude models of Anthropic (mainly Claude Opus 5 and Claude Opus 5.5, "
      f"with Claude Sonnet 5.5 for some agent tasks), used through Claude Code; the local model is Qwen3-32B.")


# ------------------------------------------------------------------------------------------------------------------ S12 flags
def s12_flags(X):
    pd = X.pd
    H(2, "S12 Data quality flags")
    m = pd.read_sql("SELECT sample_id, variable_code, qc_flag, qc_note FROM measurement", X.c)
    fam = dict(X.q("SELECT code, family FROM vocab_term WHERE slot = 'variable'"))
    m["family"] = m.variable_code.map(fam).fillna("other")
    m["in_scope"] = m.sample_id.isin(X.inscope_smp)

    def reason(n):
        if not isinstance(n, str) or not n.strip():
            return "(no note)"
        mm = re.findall(r"\[audit-fix:([\w-]+)\]", n)
        if mm:
            return "correction pass: " + mm[-1]
        mm = re.search(r"\[([a-z][\w\- ]{1,40})\]", n)
        if mm:
            return "[" + mm.group(1) + "]"
        return re.sub(r"[0-9][0-9.,]*", "N", n.strip().lower())[:70]
    A = m.groupby(["family", "qc_flag"]).agg(values=("qc_flag", "size"), values_in_scope=("in_scope", "sum")).reset_index()
    A["values_in_scope"] = A.values_in_scope.astype(int)
    fl = m[m.qc_flag.isin(["questionable", "bad", "corrected"])].copy()
    fl["reason"] = fl.qc_note.map(reason)
    B = fl.groupby(["qc_flag", "family", "reason"]).agg(values=("reason", "size"), values_in_scope=("in_scope", "sum")).reset_index()
    B["values_in_scope"] = B.values_in_scope.astype(int)
    B = B.sort_values("values", ascending=False)
    tot = m.qc_flag.value_counts()
    P(f"Every value carries a QC flag: unchecked (the default: copied from the source and passed the automatic checks), corrected "
      f"(changed by a rule that keeps the value as given), questionable (kept, but a check says it cannot be right as stored) or bad. "
      f"The database holds " + ", ".join(f"{fmt(int(v))} {k}" for k, v in tot.items()) + " values. Questionable and bad values are "
      f"left out of the analysis layer of the release and stay in core/.")
    table("S12a_qc_flags_by_family", "QC flags by family", A, "Values per QC flag and family, in the database and on in-scope samples.",
          {"family": "family", "qc_flag": "flag", "values": "values in the database", "values_in_scope": "on in-scope samples"},
          show=A.pivot_table(index="family", columns="qc_flag", values="values", aggfunc="sum", fill_value=0).reset_index())
    table("S12b_qc_flag_reasons", "Reasons of the questionable and corrected values", B,
          "The reason of each questionable or corrected value, from its note: the step of the correction pass that set it, the bracket "
          "tag of a loader check (e.g. [verifier_close]: a column kept on a close match of the verification), or the text of the note "
          "with numbers replaced by N.", {"qc_flag": "flag", "family": "family", "reason": "reason", "values": "values",
                                          "values_in_scope": "on in-scope samples"},
          show=B.groupby(["qc_flag", "reason"]).values.sum().reset_index().sort_values("values", ascending=False), show_rows=25)
    qi = pd.read_sql("SELECT entity_kind, entity_id, rule, severity, status, raised_by, message FROM qc_issue", X.c)

    def ins(r):
        if r.entity_kind == "sample":
            return r.entity_id in X.inscope_smp
        if r.entity_kind == "sampling_feature":
            return r.entity_id in X.inscope_sf
        if r.entity_kind == "site":
            return r.entity_id in X.inscope_sites
        return False
    qi["in_scope"] = [ins(r) for r in qi.itertuples()]
    qi["pattern"] = qi.message.fillna("").map(lambda s: re.sub(r"[0-9][0-9.,]*", "N", s)[:160])
    C = qi.groupby(["rule", "severity", "status", "entity_kind", "raised_by"], dropna=False).agg(
        issues=("rule", "size"), on_in_scope_records=("in_scope", "sum"),
        most_common_message=("pattern", lambda s: s.value_counts().index[0] if len(s) else "")).reset_index()
    C["on_in_scope_records"] = C.on_in_scope_records.astype(int)
    C = C.sort_values("issues", ascending=False)
    P(f"The automatic checks of the loaders, the validator and the linkage detectors raised {fmt(len(qi))} QC issues on "
      f"{fmt(qi.entity_id.nunique())} records: " + ", ".join(f"{fmt(int(v))} {k}" for k, v in qi.severity.value_counts().items()) +
      ". Most are precision and plausibility warnings; an issue does not change a value.")
    table("S12c_qc_issues", "QC issues by rule", C,
          "Every QC issue rule with its severity, status, the kind of record it concerns, the step that raised it, the number of issues "
          "and of issues on in-scope records, and its most common message (numbers replaced by N).",
          {"rule": "rule", "severity": "info, warning or error", "status": "open or resolved", "entity_kind": "record kind",
           "raised_by": "step", "issues": "issues", "on_in_scope_records": "on in-scope samples, features or sites",
           "most_common_message": "message pattern"}, show=C[["rule", "severity", "entity_kind", "issues", "on_in_scope_records"]], show_rows=30)


# ------------------------------------------------------------------------------------------------------------------ docx
def md_to_docx(md_path, docx_path):
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    for name, size in (("Normal", 10), ("Heading 1", 14), ("Heading 2", 12.5), ("Heading 3", 11)):
        st = doc.styles[name]
        st.font.name, st.font.size = "Times New Roman", Pt(size)
    lines = Path(md_path).read_text(encoding="utf-8").splitlines()
    i = 0

    def runs(par, text):
        for k, part in enumerate(re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text)):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**"):
                par.add_run(part[2:-2]).bold = True
            elif part.startswith("`") and part.endswith("`"):
                r = par.add_run(part[1:-1])
                r.font.name = "Consolas"
            else:
                par.add_run(part)
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            j = i + 1
            block = []
            while j < len(lines) and not lines[j].startswith("```"):
                block.append(lines[j])
                j += 1
            p = doc.add_paragraph()
            r = p.add_run("\n".join(block))
            r.font.name, r.font.size = "Consolas", Pt(8)
            i = j + 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", ln)
        if m:
            doc.add_heading(m.group(2), level=min(len(m.group(1)), 3))
            i += 1
            continue
        if ln.startswith("|"):
            block = []
            while i < len(lines) and lines[i].startswith("|"):
                block.append(lines[i])
                i += 1
            rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in block if not re.match(r"^\|\s*-", r)]
            if rows:
                ncol = max(len(r) for r in rows)
                t = doc.add_table(rows=len(rows), cols=ncol)
                t.style = "Table Grid"
                for a, r in enumerate(rows):
                    for b, cval in enumerate(r):
                        cell = t.cell(a, b)
                        cell.text = cval
                        for par in cell.paragraphs:
                            for rr in par.runs:
                                rr.font.size = Pt(8)
                                rr.bold = (a == 0)
            doc.add_paragraph()
            continue
        if ln.startswith("- "):
            runs(doc.add_paragraph(style="List Bullet"), ln[2:])
            i += 1
            continue
        if ln.strip():
            runs(doc.add_paragraph(), ln)
        i += 1
    from datetime import datetime, timezone
    cp = doc.core_properties
    now = datetime.now(timezone.utc).replace(microsecond=0)
    cp.author = cp.last_modified_by = "Hugues Lantuit"
    cp.title, cp.subject, cp.keywords = "Supplement to: PROBE", "Supplement", "permafrost; ground ice; database"
    cp.comments = cp.category = cp.identifier = cp.content_status = ""
    cp.created = cp.modified = now
    cp.revision = 1
    doc.save(docx_path)


# ------------------------------------------------------------------------------------------------------------------ main
def main():
    global OUT, TAB
    ap = argparse.ArgumentParser()
    ap.add_argument("--psdb", default=os.environ.get("PSDB", str(ROOT)))
    ap.add_argument("--data", default=os.environ.get("DATA", "/path/to/psdb_data"))
    ap.add_argument("--release", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--verif", default=None, help="folder holding outgoing/, _backups/audit_round*_key/ and paper/ (default --psdb)")
    ap.add_argument("--docx-only", default=None, help="only write PROBE_ESSD_supplement.docx from the .md in this folder")
    a = ap.parse_args()
    if a.docx_only:
        d = Path(a.docx_only)
        md_to_docx(d / "PROBE_ESSD_supplement.md", d / "PROBE_ESSD_supplement.docx")
        print("docx ->", d / "PROBE_ESSD_supplement.docx")
        return
    a.release = a.release or str(Path(a.data) / "release" / "probe_20261029")
    a.out = a.out or a.release.rstrip("/") + "_supplement"
    a.verif = a.verif or a.psdb
    OUT = Path(a.out)
    TAB = OUT / "tables"
    TAB.mkdir(parents=True, exist_ok=True)
    t0 = datetime.now()
    X = load_context(a)
    DOC.extend([f"# Supplement to: PROBE, Permafrost Records Of Boreholes and Exposures, a sample-level database of the Northern "
                f"Hemisphere permafrost", "",
                f"Hugues Lantuit, Eirini Makopoulou, Gustaf Hugelius, Michael Fritz", "",
                f"Release {X.rel.name} (summary date {X.summary.get('date', '')}); database {X.q('SELECT value FROM psdb_meta WHERE key = ?', ('created',))[0][0][:19] if X.q('SELECT value FROM psdb_meta WHERE key = ?', ('created',)) else ''} UTC. "
                f"Written by release/build_supplement.py on {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC; every number "
                f"is computed by that script from the database, the release, the processing records and the verification records.", ""])
    P("This supplement documents the sources, the vocabularies, the locations, the linkage, the scope, the verification, the "
      "literature extraction, the content, the release and the processing of PROBE. Each section introduces its tables; the full "
      "tables are CSV files (UTF-8) in `tables/`, named after their number (S1a = `S01a_...csv`). 'In scope' means the permafrost "
      "scope of the release: the source is permafrost or active layer, its sampling feature and the sample are not taken out, and the "
      "site lies within the permafrost zones of Obu et al. (2019) within its location radius, or at sea. The analysis layer leaves out "
      "values flagged questionable or bad and values not in the canonical unit of their variable.")
    P(f"Key numbers of the release: {fmt(X.summary.get('samples_in_scope'))} samples, {fmt(X.summary.get('sites'))} sites, "
      f"{fmt(X.summary.get('sampling_features'))} sampling features, {fmt(X.summary.get('sources'))} sources and "
      f"{fmt(X.summary.get('values'))} values of {fmt(X.summary.get('variables'))} variables in the analysis layer; "
      f"{fmt(X.summary.get('samples_with_depth'))} samples have a depth. These are the numbers of the analysis layer; the headline "
      f"counts of the paper also count intervals and are taken before the analysis layer leaves values out, so they differ.")
    for fn in (s1_sources, s2_variables, s3_vocab, s4_locations, s5_linkage, s6_scope, s7_verification, s8_literature, s9_content,
               s10_release, s11_processing, s12_flags):
        t1 = datetime.now()
        try:
            fn(X)
        except Exception as e:                                    # noqa: BLE001
            traceback.print_exc()
            note_nc(fn.__name__.split("_")[0].upper(), "the whole section", f"{type(e).__name__}: {e}")
            P(f"*This section could not be completed: {type(e).__name__}: {e}*")
        print(f"{fn.__name__}: {(datetime.now() - t1).total_seconds():.0f} s", flush=True)
    H(2, "What could not be computed")
    if NOT_COMPUTED:
        for s_, w, why in NOT_COMPUTED:
            P(f"- {s_}: {w}. {why}")
    else:
        P("Everything listed in the sections above was computed.")
    if getattr(X, "fixes_dropped", 0):
        pass
    H(2, "Regenerating this supplement")
    P("In the folder of the code repository, with the Python environment of the build (the database is opened read-only; no loader is "
      "started):")
    DOC.append("```")
    DOC.append("source hpc/common.sh")
    DOC.append("$PY release/build_supplement.py --verif <folder of the verification records>")
    DOC.append("```")
    DOC.append("")
    P("The verification records (the audit samples, the keys of the planted errors and the reviewers' verdicts) are copied to the "
      "--verif folder before the run. The Word version is written with python-docx: "
      "`python release/build_supplement.py --docx-only <folder>`.")
    md = "\n".join(DOC).replace("\n\n\n", "\n\n") + "\n"
    (OUT / "PROBE_ESSD_supplement.md").write_text(md, encoding="utf-8")
    try:
        md_to_docx(OUT / "PROBE_ESSD_supplement.md", OUT / "PROBE_ESSD_supplement.docx")
    except ImportError:
        print("python-docx missing: run with --docx-only on a machine that has it", flush=True)
    banned = re.compile(r"\bInICE\b|plant key|planted value|\bSophia\b", re.I)      # names and details that must not be published
    for p in sorted(OUT.rglob("*")):
        if p.is_file() and p.suffix in (".md", ".csv", ".bib", ".txt", ".py"):
            hits = banned.findall(p.read_text(encoding="utf-8", errors="replace"))
            if hits:
                print(f"WARNING: {p.name} contains {sorted(set(hits))}", flush=True)
    rows = []
    for p in sorted(OUT.rglob("*")):
        if p.is_file() and p.name != "manifest.csv":
            rows.append({"path": p.relative_to(OUT).as_posix(), "bytes": p.stat().st_size,
                         "md5": hashlib.md5(p.read_bytes()).hexdigest()})
    X.pd.DataFrame(rows).to_csv(OUT / "manifest.csv", index=False)
    print(json.dumps({"out": str(OUT), "files": len(rows), "not_computed": NOT_COMPUTED,
                      "seconds": (datetime.now() - t0).total_seconds()}, indent=1, default=str))


if __name__ == "__main__":
    main()
