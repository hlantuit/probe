"""Verification packets for the agentic audit: random samples of the database, each with its record as stored and the
raw evidence it was loaded from, so that a reviewer (person or agent) can check every value against the source.

Strata (permafrost-scope sources only, hpc/out/scope_sources.csv):
  pangaea      samples drawn uniformly among the samples of PANGAEA datasets
  repository   samples drawn uniformly among the samples of repository and survey databases (GSC, Yukon, ADC, ...)
  literature   samples drawn uniformly among the samples extracted from papers, theses and reports (PDF tables)
  per_source   one random sample from each of N random sources (every source weighs the same)
  flagged      measurements flagged by scan_anomalies.py (high severity), to measure the scan's precision
A packet holds: the sample, its depth or position, its sampling feature and site with coordinates and coordinates as
given, every measurement of the sample (as given and normalised, with locator), its age assignments, the occurrences
(locators and the cells the loader read), and the raw excerpt (data.tab header and rows; csv/txt lines; the PDF path
and page for literature).
Run: $PY hpc/audit/agentic_packets.py [--n 50] [--sources 50] [--flagged 40] [--seed 16]
     -> $DATA/audit/packets/<stratum>_NNN.json, packets_index.csv, pdfs.txt (PDFs the literature packets need)
"""
import argparse
import csv
import io
import json
import os
import random
import re
import sqlite3
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OUT = DATA / "audit" / "packets"
MAX_HEADER = 15000


def resolve(local_copy):
    if not local_copy:
        return None
    p = local_copy.replace("$DATA", str(DATA))
    for base in (Path(p), ROOT / p, DATA / p):
        if base.exists():
            return base
    return None


def stratum_of(src, local_copy):
    if src.startswith("src:pangaea:"):
        return "pangaea"
    if (local_copy or "").lower().endswith(".pdf") or src.startswith("src:doc:"):
        return "literature"
    return "repository"


def pangaea_excerpt(path, locators, label):
    txt = path.read_text(encoding="utf-8", errors="replace")
    end = txt.find("*/")
    header = txt[:end + 2]
    body = txt[end + 2:].lstrip("\n").splitlines()
    cols, rows = body[0], body[1:]
    want = set()
    for loc in locators:
        m = re.match(r"row (\d+)", loc or "")
        if m:
            want.add(int(m.group(1)))
    picked = []
    for n in sorted(want):
        for i in range(max(0, n - 3), min(len(rows), n + 2)):
            picked.append((i, rows[i]))
    if label:
        for i, r in enumerate(rows):
            if label in r.split("\t"):
                picked.append((i, r))
    seen, lines = set(), []
    for i, r in sorted(picked):
        if i not in seen:
            seen.add(i)
            lines.append(f"[data line {i} (0-based) / {i + 1} (1-based)] {r}")
    if len(header) > MAX_HEADER:
        header = header[:MAX_HEADER] + "\n... [header truncated]"
    return {"kind": "pangaea_tab", "file": str(path), "header": header, "columns": cols, "rows": lines[:14],
            "n_data_rows": len(rows)}


def text_lines_matching(text, keys, limit=8):
    lines = text.splitlines()
    head = lines[0] if lines else ""
    hits = []
    for i, ln in enumerate(lines[1:], 1):
        if any(k and k in ln for k in keys):
            hits.append(f"[line {i}] {ln[:2000]}")
            if len(hits) >= limit:
                break
    return head[:3000], hits


def repository_excerpt(path, occs):
    """the raw lines of the file (or zip member) named in the locators, found by the key values of the loader's cells"""
    out = {"kind": "repository_file", "file": str(path), "excerpts": []}
    for o in occs[:4]:
        loc = o["source_locator"] or ""
        fname = loc.split(":")[0].strip() if ":" in loc else ""
        keys = []
        m = re.search(r"row ([A-Za-z_ ]+)=([^ #)]+)", loc)
        if m:
            keys.append(m.group(2))
        if o["label_as_given"]:
            keys.append(o["label_as_given"])
        try:
            extra = json.loads(o["extra_as_given"] or "{}")
        except ValueError:
            extra = {}
        for k in ("ID", "RECORD_SEQ", "SampleID", "Sample", "SAMPLE_ID"):
            if k in extra:
                keys.append(str(extra[k]))
        text = None
        try:
            if path.suffix.lower() == ".zip":
                z = zipfile.ZipFile(path)
                names = [n for n in z.namelist() if fname and Path(n).name.lower() == Path(fname).name.lower()]
                if names:
                    text = z.read(names[0]).decode("utf-8", errors="replace")
                    src_name = f"{path.name}!{names[0]}"
            elif path.is_dir():
                cand = [p for p in path.rglob("*") if fname and p.name.lower() == Path(fname).name.lower()]
                if cand:
                    text, src_name = cand[0].read_text(encoding="utf-8", errors="replace"), str(cand[0])
            elif path.suffix.lower() in (".csv", ".txt", ".tab", ".tsv"):
                sib = path.parent / Path(fname).name if fname else path
                use = sib if sib.exists() else path
                text, src_name = use.read_text(encoding="utf-8", errors="replace"), str(use)
            elif path.suffix.lower() in (".xml",):
                sib = [p for p in path.parent.rglob("*") if fname and p.name.lower() == Path(fname).name.lower()]
                if sib:
                    text, src_name = sib[0].read_text(encoding="utf-8", errors="replace"), str(sib[0])
        except Exception as e:  # an excerpt is best effort; the loader's cells remain in the packet
            out["excerpts"].append({"locator": loc, "error": f"{type(e).__name__}: {e}"})
            continue
        if text is None:
            out["excerpts"].append({"locator": loc, "error": "raw file not found for this locator (xlsx or nested archive?)"})
            continue
        head, hits = text_lines_matching(text, [k for k in keys if len(k) >= 2])
        out["excerpts"].append({"locator": loc, "file": src_name, "header": head, "matching_lines": hits, "keys": keys})
    return out


def packet(c, sample_id, src, stratum, scope_note=""):
    q1 = lambda sql, a=(): c.execute(sql, a).fetchone()
    qa = lambda sql, a=(): c.execute(sql, a).fetchall()
    s = q1("SELECT sample_id, label, sf_id, sample_kind, material_type_code, material_as_given, ice_form_code, "
           "ice_type_as_given, cryostructure_code, collection_date, note FROM sample WHERE sample_id = ?", (sample_id,))
    keys = ["sample_id", "label", "sf_id", "sample_kind", "material_type_code", "material_as_given", "ice_form_code",
            "ice_type_as_given", "cryostructure_code", "collection_date", "note"]
    rec = dict(zip(keys, s))
    rec["positions"] = [dict(zip(["axis", "value", "top", "bottom", "unit", "reference", "basis", "derivation", "source_id"], r))
                        for r in qa("SELECT axis, value, top, bottom, unit, reference, basis, derivation, source_id FROM position "
                                    "WHERE sample_id = ?", (sample_id,))]
    rec["depth_view"] = dict(zip(["depth_m", "depth_top_m", "depth_bottom_m", "elevation_m_asl"],
                                 q1("SELECT depth_m, depth_top_m, depth_bottom_m, elevation_m_asl FROM v_sample_position "
                                    "WHERE sample_id = ?", (sample_id,)) or (None,) * 4))
    sf = q1("SELECT sf_id, site_id, sf_type_code, label_as_given, lat, lon, location_uncertainty_m, coords_as_given, "
            "date_start, device_as_given, note FROM sampling_feature WHERE sf_id = ?", (rec["sf_id"],))
    rec["sampling_feature"] = dict(zip(["sf_id", "site_id", "type", "label_as_given", "lat", "lon", "location_uncertainty_m",
                                        "coords_as_given", "date_start", "device_as_given", "note"], sf or ()))
    site = q1("SELECT site_id, name, lat, lon, location_uncertainty_m, coords_as_given, region, note FROM site WHERE site_id = ?",
              (rec["sampling_feature"].get("site_id"),))
    rec["site"] = dict(zip(["site_id", "name", "lat", "lon", "location_uncertainty_m", "coords_as_given", "region", "note"], site or ()))
    mcols = ["measurement_id", "variable_code", "variable_as_given", "statistic", "value_as_given", "unit_as_given",
             "value_norm", "unit_norm", "normalisation", "censoring", "uncertainty", "source_locator", "qc_flag", "qc_note"]
    rec["measurements"] = [dict(zip(mcols, r)) for r in qa(
        f"SELECT {', '.join(mcols)} FROM measurement WHERE sample_id = ? AND source_id = ?", (sample_id, src))]
    rec["ages"] = [dict(zip(["age_kind", "value", "unit", "calibration", "value_as_given", "source_locator"], r)) for r in qa(
        "SELECT age_kind, value, unit, calibration, value_as_given, source_locator FROM age_assignment WHERE sample_id = ?",
        (sample_id,))]
    ocols = ["entity_kind", "source_id", "source_locator", "label_as_given", "lat_as_given", "lon_as_given", "date_as_given",
             "extra_as_given"]
    occs = [dict(zip(ocols, r)) for r in qa(f"SELECT {', '.join(ocols)} FROM occurrence WHERE entity_id IN (?, ?, ?) "
                                            "AND source_id = ?", (sample_id, rec["sf_id"], rec["sampling_feature"].get("site_id"), src))]
    rec["occurrences"] = occs
    srow = q1("SELECT source_id, source_type, doi, citation, local_copy FROM source WHERE source_id = ?", (src,))
    rec["source"] = dict(zip(["source_id", "source_type", "doi", "citation", "local_copy"], srow))
    path = resolve(rec["source"]["local_copy"])
    raw = {"kind": "none", "note": "local copy not found"}
    try:
        if (stratum_or(stratum) == "pangaea" or src.startswith("src:pangaea:")) and path:     # (fixcheck packets of PANGAEA sources)
            raw = pangaea_excerpt(path, [o["source_locator"] for o in occs if o["entity_kind"] == "sample"], rec["label"])
        elif path and path.suffix.lower() == ".pdf":
            pages = sorted({int(m) for o in occs for m in re.findall(r"\bp(\d+)\b", o["source_locator"] or "")})
            raw = {"kind": "pdf", "file": str(path), "pdf_name": path.name, "pages": pages}
        elif path:
            raw = repository_excerpt(path, [o for o in occs if o["entity_kind"] == "sample"] or occs)
    except Exception as e:
        raw = {"kind": "error", "note": f"{type(e).__name__}: {e}"}
    rec["raw"] = raw
    rec["stratum"] = stratum
    rec["scope_note"] = scope_note
    return rec


def stratum_or(s):
    return "pangaea" if s in ("pangaea",) or s.startswith("pangaea") else s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50, help="samples per stratum unless --per-stratum says otherwise")
    ap.add_argument("--per-stratum", default="", help="e.g. pangaea=250,repository=250,literature=150")
    ap.add_argument("--sources", type=int, default=50)
    ap.add_argument("--flagged", type=int, default=40)
    ap.add_argument("--seed", type=int, default=16)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--exclude", default="", help="packets_index.csv of earlier rounds (comma-separated): their samples are not drawn again")
    ap.add_argument("--targeted", default="", help="csv with sample_id, source_id, note: packets of stratum 'fixcheck' that check a fixed "
                                                   "pattern (round 5, 2026-10-24); kept out of the random strata and scored apart")
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    per = {k: int(v) for k, v in (x.split("=") for x in a.per_stratum.split(",") if x)}
    seen = {r["sample_id"] for f in a.exclude.split(",") if f for r in csv.DictReader(open(f, encoding="utf-8"))}
    targeted = list(csv.DictReader(open(a.targeted, encoding="utf-8"))) if a.targeted else []
    seen |= {r["sample_id"] for r in targeted}
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sources.csv", encoding="utf-8"))}
    lc = dict(c.execute("SELECT source_id, local_copy FROM source"))
    pairs = c.execute("SELECT DISTINCT sample_id, source_id FROM measurement WHERE sample_id IS NOT NULL "
                      "AND aggregate_id IS NULL").fetchall()
    pairs = [(s, src) for s, src in pairs if scope.get(src) == "permafrost_or_active_layer" and s not in seen]
    # samples taken out of scope one by one (reference water, tagged literature tables) are not in the population either
    smp_out_p = ROOT / "hpc/out/scope_samples.csv"
    if smp_out_p.exists():
        smp_out = {r["sample_id"] for r in csv.DictReader(open(smp_out_p, encoding="utf-8"))}
        pairs = [(s, src) for s, src in pairs if s not in smp_out]
    # nor are the samples of sampling features classed out or unclear (borehole rule, per-core scope, overrides: 2026-10-22)
    sf_out_p = ROOT / "hpc/out/scope_sampling_features.csv"
    if sf_out_p.exists():
        sf_out = {r["sf_id"] for r in csv.DictReader(open(sf_out_p, encoding="utf-8")) if r["scope"] != "permafrost_or_active_layer"}
        sf_of = dict(c.execute("SELECT sample_id, sf_id FROM sample"))
        pairs = [(s, src) for s, src in pairs if sf_of.get(s) not in sf_out]
    # Elsevier content never goes to the review agents (an external AI service): the authors' commitment to Elsevier for text and data
    # mining (2026-10-23): Elsevier full text is processed only on AWI systems; values from Elsevier sources are checked by people.
    # An Elsevier source is a 10.1016 DOI in its id, its DOI or its literature-inventory DOI (PANGAEA datasets citing one are not).
    inv = {r["inventory_id"]: r.get("doi") or "" for r in csv.DictReader(open(ROOT / "harvest_literature/inventory.csv", encoding="utf-8"))} \
        if (ROOT / "harvest_literature/inventory.csv").exists() else {}
    doi_col = "doi" if "doi" in [r[1] for r in c.execute("PRAGMA table_info(source)")] else "NULL"
    elsevier = {sid for sid, doi in c.execute(f"SELECT source_id, {doi_col} FROM source")
                if "10.1016/" in f"{sid} {doi or ''} {inv.get(sid.split('__')[-1], '')}".lower()}
    n0 = len(pairs)
    pairs = [(s, src) for s, src in pairs if src not in elsevier]
    print(f"Elsevier sources left out: {len(elsevier)} ({n0 - len(pairs)} samples)", flush=True)
    by_stratum, by_source = {}, {}
    for s, src in pairs:
        by_stratum.setdefault(stratum_of(src, lc.get(src)), []).append((s, src))
        by_source.setdefault(src, []).append(s)
    print({k: len(v) for k, v in by_stratum.items()}, "sources", len(by_source), flush=True)
    chosen = []
    for st in ("pangaea", "repository", "literature"):
        pool = by_stratum.get(st, [])
        for s, src in rnd.sample(pool, min(per.get(st, a.n), len(pool))):
            chosen.append((st, s, src, ""))
    for src in rnd.sample(sorted(by_source), min(a.sources, len(by_source))) if a.sources else []:
        chosen.append(("per_source", rnd.choice(by_source[src]), src, ""))
    flags = DATA / "audit" / "scan" / "flags.csv"
    if a.flagged and flags.exists():
        rows = [r for r in csv.DictReader(open(flags, encoding="utf-8")) if r["severity"] == "high" and r["sample_id"]
                and r["scope"] == "permafrost_or_active_layer"]
        by_check = {}
        for r in rows:
            by_check.setdefault(r["check"], []).append(r)
        k = max(1, a.flagged // max(1, len(by_check)))
        for ck, rr in by_check.items():
            for r in rnd.sample(rr, min(k, len(rr))):
                if r["source_id"] in elsevier:
                    continue
                chosen.append(("flagged", r["sample_id"], r["source_id"], f"scan flag {ck}: {r['detail']}"))
    chosen += [("fixcheck", r["sample_id"], r["source_id"], f"fix check: {r['note']}") for r in targeted if r["source_id"] not in elsevier]
    idx, pdfs = [], set()
    for i, (st, s, src, note) in enumerate(chosen):
        try:
            p = packet(c, s, src, st, note)
        except Exception as e:
            print("packet failed", s, src, e, flush=True)
            continue
        name = f"{st}_{i:03d}.json"
        (out_dir / name).write_text(json.dumps(p, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        if p["raw"].get("kind") == "pdf":
            pdfs.add(p["raw"]["file"])
        idx.append({"packet": name, "stratum": st, "sample_id": s, "source_id": src, "n_measurements": len(p["measurements"]),
                    "raw_kind": p["raw"].get("kind"), "note": note})
    with open(out_dir / "packets_index.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(idx[0].keys()))
        w.writeheader()
        w.writerows(idx)
    (out_dir / "pdfs.txt").write_text("\n".join(sorted(pdfs)) + "\n", encoding="utf-8")
    from collections import Counter
    print(len(idx), "packets", Counter(r["stratum"] for r in idx), Counter(r["raw_kind"] for r in idx), len(pdfs), "pdfs")


if __name__ == "__main__":
    main()
