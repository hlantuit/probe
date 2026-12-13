"""Source-complete check packets (2026-10-27): the largest sources are each checked as a whole, not by a random draw. One folder per
source with
  source.json   the source record and its scope; counts; the COLUMN INVENTORY (every raw column of the source: the variable, unit, basis
                and normalisation it became, or 'not loaded'); the units; the positions (location rules and radii of every sampling
                feature, the qc issues on them); depths; materials; the samples taken out of scope and why
  samples.json  sampled rows (agentic_packets.packet: the record as stored next to the raw cells it came from), spread over the
                sampling features and the variables of the source
  raw.txt       PANGAEA: the data.tab file; repository: the header lines of every raw file; literature: the PDF and the pages used
Selection: the top --repo repository and --pangaea PANGAEA sources by in-scope samples, and every literature source, from
$DATA/audit/source_sizes.csv (hpc/audit/size_source_checks.py, rerun after the rebuild). Elsevier sources are never written
(the authors' commitment of 2026-10-23: their content is processed only on AWI systems).
source-complete review, 2026-10-27: in_scope_samples subtracts the samples outside the Obu extent (source_sizes.csv does not); PANGAEA raw columns are
matched by the measurements' source_locator first.
  $PY hpc/audit/source_complete_packets.py [--repo 10] [--pangaea 20] [--rows 12] [--seed 27]
  -> $DATA/audit/source_complete/<stratum>_<rank>_<id>/, index.csv, pdfs.txt
"""
import argparse
import csv
import importlib.util
import json
import random
import re
import sqlite3
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agentic_packets import DATA, ROOT, packet, resolve, stratum_of  # noqa: E402

OUT = DATA / "audit" / "source_complete"
SUB = "(SELECT entity_id FROM occurrence WHERE source_id = ? AND entity_kind = 'sample')"        # the samples of one source
META = re.compile(r"^(event|label|sample label|sample id|date/time|latitude|longitude|elevation|depth|depth top|depth bot|optional label|"
                  r"campaign|station|site|core|profile|section|position|height)\b", re.I)
TEXTLIKE = (".csv", ".txt", ".tab", ".tsv", ".dat")


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def elsevier_set(c):
    """as agentic_packets.main: a 10.1016 DOI in the source id, its DOI or its literature-inventory DOI"""
    inv_p = ROOT / "harvest_literature/inventory.csv"
    inv = {r["inventory_id"]: r.get("doi") or "" for r in csv.DictReader(open(inv_p, encoding="utf-8"))} if inv_p.exists() else {}
    return {sid for sid, doi in c.execute("SELECT source_id, doi FROM source")
            if "10.1016/" in f"{sid} {doi or ''} {inv.get(sid.split('__')[-1], '')}".lower()}


def pangaea_columns(path):
    txt = path.read_text(encoding="utf-8", errors="replace")
    end = txt.find("*/")
    body = txt[end + 2:].lstrip("\n").splitlines() if end >= 0 else txt.splitlines()
    return (body[0].split("\t") if body else []), txt


def raw_headers(path, limit=80):
    """(file, first line) of the text-like files of a repository copy (dir, zip or single file)"""
    out = []
    try:
        if path.is_dir():
            for p in sorted(path.rglob("*")):
                if p.is_file() and p.suffix.lower() in TEXTLIKE:
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        out.append((str(p.relative_to(path)), fh.readline().rstrip("\n")[:3000]))
                elif p.is_file():
                    out.append((str(p.relative_to(path)), f"[{p.suffix or 'no extension'} file, {p.stat().st_size} bytes: header not read]"))
                if len(out) >= limit:
                    break
        elif path.suffix.lower() == ".zip":
            z = zipfile.ZipFile(path)
            for n in z.namelist()[:limit]:
                if n.lower().endswith(TEXTLIKE):
                    with z.open(n) as fh:
                        out.append((n, fh.readline().decode("utf-8", errors="replace").rstrip("\n")[:3000]))
                else:
                    out.append((n, "[not a text table: header not read]"))
        elif path.suffix.lower() in TEXTLIKE:
            with open(path, encoding="utf-8", errors="replace") as fh:
                out.append((path.name, fh.readline().rstrip("\n")[:3000]))
        else:
            out.append((path.name, f"[{path.suffix} file: header not read]"))
    except Exception as e:
        out.append((str(path), f"[error {type(e).__name__}: {e}]"))
    return out


def inventory(c, src):
    """one row per (column as given, unit as given, variable, unit_norm, statistic) of the source's measurements"""
    rows = c.execute("""SELECT variable_as_given, unit_as_given, variable_code, unit_norm, statistic, COUNT(*),
                               SUM(qc_flag = 'questionable'), MIN(value_norm), MAX(value_norm), MIN(normalisation), MIN(source_locator),
                               COUNT(DISTINCT sample_id), SUM(aggregate_id IS NOT NULL)
                        FROM measurement WHERE source_id = ? GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, 3""", (src,)).fetchall()
    keys = ["column_as_given", "unit_as_given", "variable_code", "unit_norm", "statistic", "values", "questionable", "min_norm", "max_norm",
            "normalisation_example", "locator_example", "samples", "on_intervals_or_aggregates"]
    return [dict(zip(keys, r)) for r in rows]


LOC_COL = re.compile(r'column "(.*)"(?:\s*#\d+)?\s*$')


def match_raw(cols, inv, by_locator=None):
    """PANGAEA: each raw column -> loaded variables, a position/metadata role, or 'not loaded'.
    (source-complete review, 2026-10-27, pangaea_015 967494) The source_locator of a measurement names the raw column it came from ('column "Grav ice cont
    [%] (the ice content ...)"'): by_locator {column header: variables} decides first. The name match is the fallback, and the
    abbreviation is taken only from the parentheses of the parameter name, before its '[...]' and '{...}' comment: 'Ice content,
    gravimetric (Grav ice cont) [the ice content (water loss) ...]' heads 'Grav ice cont', not 'water loss' (columns 15-17 of 967494
    were shifted by that)."""
    given = defaultdict(set)
    for r in inv:
        given[norm(r["column_as_given"])].add(r["variable_code"])
        name = re.split(r"\s*[\[{]", r["column_as_given"] or "", maxsplit=1)[0]
        ab = re.findall(r"\(([^()]+)\)", name)       # 'Density, dry bulk (DBD)' heads the column 'DBD [g/cm**3]'
        if ab:
            given[norm(ab[-1])].add(r["variable_code"])
    by_loc = {norm(k): set(v) for k, v in (by_locator or {}).items()}
    out = []
    for i, col in enumerate(cols):
        n = norm(col)
        head = norm(re.sub(r"\s*[\[(].*$", "", col))
        hit = by_loc.get(n)
        if not hit:
            hit = given.get(n) or next((v for k, v in given.items() if k and (k == head or k.startswith(head + " ") or n.startswith(k + " "))),
                                       None)
            located = set().union(*(by_loc.get(norm(c2), set()) for c2 in cols if c2 != col))
            if hit and hit <= located:
                hit = None                         # these variables are located in another raw column: not loaded from this one
        role = "loaded as " + ", ".join(sorted(hit)) if hit else "ages (see 'ages')" if re.match(r"age\b", col.strip(), re.I) else ("position / metadata column" if META.match(col.strip()) else "NOT LOADED")
        out.append({"index": i, "column": col, "status": role})
    return out


def locator_columns(c, src):
    """{raw column header: variables loaded from it}, from the measurements' source_locator 'column "<header>"' (a '#2' suffix marks a
    header printed twice)."""
    out = defaultdict(set)
    for loc, var in c.execute("SELECT DISTINCT source_locator, variable_code FROM measurement WHERE source_id = ?", (src,)):
        m = LOC_COL.search(loc or "")
        if m:
            out[m.group(1)].add(var)
    return out


def outside_extent_samples(c, ext_out, sf_out, smp_out):
    """(source-complete review, 2026-10-27, repository_005 ENA / repository_009 PermHg / repository_010 NPDB) Per source, the samples that
    hpc/audit/size_source_checks.py counts as in scope (top-level samples, feature and sample not out of scope) but whose site lies
    outside the Obu extent (count_compilation.read_outside_extent, as the counts and the release apply it). source_sizes.csv does
    not apply the extent rule, so its in-scope numbers were overstated (ENA 9985 with 826 outside, PermHg 2747 with 536)."""
    per = defaultdict(set)
    if not ext_out:
        return per
    for smp, src, sf, site in c.execute("""SELECT DISTINCT s.sample_id, o.source_id, s.sf_id, f.site_id FROM sample s
                                           JOIN occurrence o ON o.entity_id = s.sample_id AND o.entity_kind = 'sample'
                                           JOIN sampling_feature f ON f.sf_id = s.sf_id WHERE s.parent_sample_id IS NULL"""):
        if site in ext_out and sf not in sf_out and smp not in smp_out:
            per[src].add(smp)
    return per


def locations(c, src):
    sfs = c.execute("""SELECT DISTINCT f.sf_id, f.label_as_given, f.sf_type_code, f.lat, f.lon, f.location_uncertainty_m, f.location_accuracy_code,
                              f.uncertainty_basis, f.coords_as_given, f.note
                       FROM sampling_feature f JOIN sample s ON s.sf_id = f.sf_id JOIN occurrence o ON o.entity_id = s.sample_id
                       WHERE o.source_id = ?""", (src,)).fetchall()
    keys = ["sf_id", "label", "type", "lat", "lon", "radius_m", "accuracy", "basis", "coords_as_given", "note"]
    feats = [dict(zip(keys, r)) for r in sfs]
    qc = c.execute(f"""SELECT entity_id, rule, message FROM qc_issue WHERE entity_kind = 'sampling_feature'
                       AND entity_id IN (SELECT sf_id FROM sample WHERE sample_id IN {SUB})""", (src,)).fetchall()
    radii = sorted(f["radius_m"] or 0 for f in feats)
    return {"sampling_features": len(feats),
            "by_accuracy_and_basis": Counter(f"{f['accuracy']} / {f['basis']}" for f in feats).most_common(),
            "radius_m_quantiles": [radii[int(q * (len(radii) - 1))] for q in (0, .25, .5, .75, 1)] if radii else [],
            "qc_issues_by_rule": Counter(r[1] for r in qc).most_common(),
            "qc_issues": [{"sf_id": r[0], "rule": r[1], "message": r[2][:600]} for r in qc[:60]],
            "features": feats if len(feats) <= 150 else feats[:150],
            "features_listed": min(len(feats), 150)}


def scope_rows(src, sf_ids, smp_ids):
    sc = next((r for r in csv.DictReader(open(ROOT / "hpc/out/scope_sources.csv", encoding="utf-8")) if r["source_id"] == src), {})
    sf_out = Counter((r["scope"], (r.get("evidence") or "")[:200])
                     for r in csv.DictReader(open(ROOT / "hpc/out/scope_sampling_features.csv", encoding="utf-8"))
                     if r["sf_id"] in sf_ids and r["scope"] != "permafrost_or_active_layer")
    smp_out = Counter((r.get("scope", ""), (r.get("reason") or r.get("note") or "")[:200])
                      for r in csv.DictReader(open(ROOT / "hpc/out/scope_samples.csv", encoding="utf-8")) if r["sample_id"] in smp_ids)
    return {"source": sc, "sampling_features_out": [{"scope": k[0], "reason": k[1], "n": n} for k, n in sf_out.most_common()],
            "samples_out": [{"scope": k[0], "reason": k[1], "n": n} for k, n in smp_out.most_common()]}


def pick_rows(c, src, n, rnd):
    """samples spread over sampling features and variables: one per variable column first (rarest first), then one per feature"""
    pairs = c.execute("""SELECT m.sample_id, m.variable_as_given, s.sf_id FROM measurement m JOIN sample s ON s.sample_id = m.sample_id
                         WHERE m.source_id = ? AND m.aggregate_id IS NULL""", (src,)).fetchall()
    by_var, by_sf = defaultdict(list), defaultdict(list)
    for smp, var, sf in pairs:
        by_var[var].append(smp)
        by_sf[sf].append(smp)
    chosen = []
    for var in sorted(by_var, key=lambda v: len(by_var[v])):
        if len(chosen) >= n // 2:
            break
        s = rnd.choice(by_var[var])
        if s not in chosen:
            chosen.append(s)
    sfs = list(by_sf)
    rnd.shuffle(sfs)
    for sf in sfs:
        if len(chosen) >= n:
            break
        s = rnd.choice(by_sf[sf])
        if s not in chosen:
            chosen.append(s)
    return chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=int, default=10)
    ap.add_argument("--pangaea", type=int, default=20)
    ap.add_argument("--literature", type=int, default=10 ** 6, help="top N literature sources (default: all)")
    ap.add_argument("--db", default=str(ROOT / "db" / "psdb.gpkg"))
    ap.add_argument("--rows", type=int, default=12, help="sampled rows per source")
    ap.add_argument("--seed", type=int, default=27)
    ap.add_argument("--sizes", default=str(DATA / "audit" / "source_sizes.csv"))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    els = elsevier_set(c)
    spec = importlib.util.spec_from_file_location("count_compilation", ROOT / "dashboard" / "count_compilation.py")
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    ext_out = cc.read_outside_extent(c=c)          # the Obu extent rule, as the counts and the release apply it
    sizes = list(csv.DictReader(open(a.sizes, encoding="utf-8")))
    sf_out = {r["sf_id"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sampling_features.csv", encoding="utf-8"))
              if r["scope"] != "permafrost_or_active_layer"}
    smp_out = {r["sample_id"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_samples.csv", encoding="utf-8"))}
    ext_smp = outside_extent_samples(c, ext_out, sf_out, smp_out)
    for r in sizes:                                # (source-complete review, 2026-10-27) in scope = the size count minus the samples outside the extent
        r["samples_before_extent"] = int(r["samples"])
        r["samples"] = str(max(0, int(r["samples"]) - len(ext_smp.get(r["source_id"], ()))))
    total = sum(int(r["samples"]) for r in sizes)
    take = {"repository": a.repo, "pangaea": a.pangaea, "literature": a.literature}
    sel = [r for r in sizes if int(r["rank"]) <= take[r["stratum"]] and r["source_id"] not in els]
    print(f"selected {len(sel)} sources ({Counter(r['stratum'] for r in sel)}); Elsevier left out: "
          f"{sum(1 for r in sizes if r['source_id'] in els and int(r['rank']) <= take[r['stratum']])}", flush=True)
    idx, pdfs = [], set()
    for r in sel:
        src, st = r["source_id"], r["stratum"]
        name = f"{st}_{int(r['rank']):03d}_{re.sub(r'[^A-Za-z0-9]+', '_', src.split(':', 1)[-1])[:60]}"
        d = out / name
        d.mkdir(exist_ok=True)
        srow = dict(zip(["source_id", "source_type", "doi", "citation", "licence_code", "local_copy"],
                        c.execute("SELECT source_id, source_type, doi, citation, licence_code, local_copy FROM source WHERE source_id = ?",
                                  (src,)).fetchone()))
        smp_ids = {s for (s,) in c.execute("SELECT DISTINCT entity_id FROM occurrence WHERE source_id = ? AND entity_kind = 'sample'", (src,))}
        sf_ids = {f for (f,) in c.execute(f"SELECT DISTINCT sf_id FROM sample WHERE sample_id IN {SUB}", (src,))}
        inv = inventory(c, src)
        path = resolve(srow["local_copy"])
        raw_cols, raw_txt = [], ""
        if st == "pangaea" and path and path.is_file():
            cols, raw_txt = pangaea_columns(path)
            raw_cols = match_raw(cols, inv, locator_columns(c, src))
        elif st == "literature":
            pages = sorted({int(p) for (loc,) in c.execute("SELECT DISTINCT source_locator FROM measurement WHERE source_id = ?", (src,))
                            for p in re.findall(r"\bp(\d+)\b", loc or "")})
            raw_txt = f"PDF: {path}\npages with loaded values: {pages}\n"
            if path:
                pdfs.add(str(path))
        elif path:                                  # the local copy names one file of the source: list every file beside it
            base = path.parent if path.is_file() and path.suffix.lower() in TEXTLIKE else path
            raw_txt = f"local copy: {base}\n" + "\n".join(f"== {f}\n{h}" for f, h in raw_headers(base))
        depth = c.execute(f"""SELECT COUNT(*), SUM(depth_m IS NOT NULL OR depth_top_m IS NOT NULL), MIN(COALESCE(depth_top_m, depth_m)),
                              MAX(COALESCE(depth_bottom_m, depth_m)) FROM v_sample_position
                              WHERE sample_id IN {SUB}""", (src,)).fetchone()
        pos_basis = c.execute(f"""SELECT basis, derivation, COUNT(*) FROM position WHERE sample_id IN {SUB}
                                  GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 12""", (src,)).fetchall()
        ages = c.execute(f"""SELECT age_kind, unit, calibration, COUNT(*), MIN(value), MAX(value), MIN(source_locator) FROM age_assignment
                             WHERE sample_id IN {SUB} GROUP BY 1, 2, 3 ORDER BY 4 DESC""", (src,)).fetchall()
        status = c.execute(f"""SELECT physical_status, ice_form_code, cryostructure_code, COUNT(*) FROM sample WHERE sample_id IN {SUB}
                               GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 30""", (src,)).fetchall()
        mats = c.execute(f"""SELECT material_type_code, material_as_given, COUNT(*) FROM sample WHERE sample_id IN {SUB}
                             GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 40""", (src,)).fetchall()
        doc = {"source": srow, "stratum": st, "rank": int(r["rank"]), "in_scope_samples": int(r["samples"]),
               "in_scope_samples_before_extent_rule": r["samples_before_extent"],
               "samples_outside_permafrost_extent": len(ext_smp.get(src, ())),
               "share_of_all_in_scope_samples_pct": round(100 * int(r["samples"]) / total, 2),
               "counts": {"samples": len(smp_ids), "sampling_features": len(sf_ids),
                          "values": c.execute("SELECT COUNT(*) FROM measurement WHERE source_id = ?", (src,)).fetchone()[0]},
               "scope": scope_rows(src, sf_ids, smp_ids),
               "sampling_features_outside_permafrost_extent": sum(1 for (sid,) in c.execute(
                   f"SELECT site_id FROM sampling_feature WHERE sf_id IN (SELECT sf_id FROM sample WHERE sample_id IN {SUB})", (src,))
                   if sid in ext_out),
               "column_inventory": inv,
               "raw_columns": raw_cols,
               "raw_columns_not_loaded": [x["column"] for x in raw_cols if x["status"] == "NOT LOADED"],
               "positions": locations(c, src),
               "depths": dict(zip(["samples", "with_depth", "min_top_m", "max_bottom_m"], depth or ())),
               "depth_basis": [{"basis": b, "derivation": dv, "n": n} for b, dv, n in pos_basis],
               "materials": [{"code": m, "as_given": g, "n": n} for m, g, n in mats],
               "ages": [dict(zip(["age_kind", "unit", "calibration", "n", "min", "max", "locator_example"], x)) for x in ages],
               "sample_status": [dict(zip(["physical_status", "ice_form_code", "cryostructure_code", "n"], x)) for x in status]}
        (d / "source.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        rows = []
        for s in pick_rows(c, src, a.rows, rnd):
            try:
                rows.append(packet(c, s, src, st, "source-complete check"))
            except Exception as e:
                print("  packet failed", s, e, flush=True)
        (d / "samples.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        (d / "raw.txt").write_text(raw_txt, encoding="utf-8")
        idx.append({"packet": name, "stratum": st, "rank": r["rank"], "source_id": src, "in_scope_samples": r["samples"],
                    "outside_extent": len(ext_smp.get(src, ())),
                    "values": doc["counts"]["values"], "columns": len(inv), "raw_columns_not_loaded": len(doc["raw_columns_not_loaded"]),
                    "sampling_features": len(sf_ids), "rows": len(rows), "citation": (srow["citation"] or "")[:160]})
        print(f"{name}: {len(inv)} columns, {len(sf_ids)} features, {len(rows)} rows", flush=True)
    with open(out / "index.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(idx[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(idx)
    (out / "pdfs.txt").write_text("\n".join(sorted(pdfs)) + "\n", encoding="utf-8")
    covered = sum(int(x["in_scope_samples"]) for x in idx)
    print(f"{len(idx)} packets; {covered} of {total} in-scope samples ({100 * covered / total:.1f} %); {len(pdfs)} PDFs")


if __name__ == "__main__":
    main()
