"""Screened documents -> samples and measurements in $PSDB/db/psdb.gpkg. Resumable per document.

Documents: every document that hpc/out/screen_fulltext.jsonl marks yes or likely, in the corpora lit (international papers), harvest_ipa_reports,
harvest_icop, bzpm (AWI report series, doc_id bzpm:<volume>) and ru (Russian grey literature, doc_id ru:<id>); more corpora with
--corpus name=text_dir:pdf_dir[:xml_dir[:r]] (engineering registry reports ...). DOI, citation and language come from the document lists:
harvest_literature/inventory.csv, hpc/extract_doc_lists/*.csv (ru.csv ...), hpc/out/bzpm_volumes.csv, --doc-list FILE.

Stages (sbatch scripts hpc/jobs/extract_tables_cpu.sbatch, _gpu.sbatch, _load.sbatch; hpc/jobs/extract_tables_chain.sh submits all three):
  tables   CPU, psdb env     find every table of every document and keep every cell VERBATIM (white space collapsed, nothing else): pdfplumber for
                             born-digital PDFs (ruled grids, three-line tables, caption-anchored typed tables; pages named by the screening first,
                             then all pages; tables that continue on the next page are linked), '#TABLE' blocks of XML-derived texts, aligned
                             or number-row tables in plain text. Pages of a PDF without a text layer (scans, garbled glyphs) are read from the
                             OCR-patched text (hpc/ocr_ru.py) and every number from them is flagged for a check against the page.
                             Scanned PDFs are listed in hpc/out/extract_scanned_pdfs.csv for the later vision step. -> $DATA/extract_tables/tables/<doc>.json
  map      GPU, vLLM sif     the local LLM writes a MAPPING per table: sample-level or not, header rows, id / feature / depth columns, variable code
                             and unit per column, mass basis, method and site coordinates only with a quoted sentence. It never writes a value.
                             A second, narrow question per measurement column that survives the code checks (and one for the depth column) asks
                             whether it is EXACTLY that variable / the depth of the sample; the verdict is stored in the record (--no-verify skips it).
                             -> $DATA/extract_tables/mappings/<doc>.jsonl
  build    CPU, psdb env     verifies every mapping by code (a cited sentence must be in the text, else the mapping is rejected; coordinates are read
                             from that sentence by code; the heading the model copied must be the heading of its column; the unit must be printed and
                             must measure the kind of quantity of the variable; one role per column), keeps only the columns the verifier confirmed,
                             copies the numbers from the cells, builds record bundles, validates them with gidb and appends to db/psdb.gpkg (idempotent).
                             A paper whose DOI is linked to a dataset already in the database gets occurrences and identity assertions, no second
                             copy. Writes hpc/out/summary_extract_tables.json, extraction_qa_sample.csv (+ _non_wiley.csv), extract_tables_unplaced.csv,
                             extract_tables_docs.csv
  status   anywhere          counts of what exists

  python hpc/extract_tables.py tables [--docs LIT-a,ru:b] [--corpora-only ru,bzpm] [--workers 8] [--redo] [--screen-answers yes,likely] [--limit N]
  python hpc/extract_tables.py map    [--docs ...] [--model PATH] [--dry-run N]       (inside the container; --dry-run needs no GPU)
  python hpc/extract_tables.py build  [--docs ...] [--db PATH] [--ref-db PATH]
Files kept by a person: hpc/extract_site_coordinates.csv (doc_id, site_name, lat, lon, uncertainty_m, basis_note): coordinates for tables whose paper
gives none; without them (or coordinates in the text or a table of the paper) a table is NOT loaded and is listed in extract_tables_unplaced.csv.
Run order of the database: pangaea_adapter -> compilations_adapter -> canada_adapter -> soils_adapter -> THIS (build) -> scope_check ->
count_compilation -> export_atlas. Exit code 3 and a PROBLEMS list when a bundle was rejected, a value differs from its cell, or a reconciliation
line is unbalanced (so --dependency=afterok stops the chain).
Wiley documents (licence_code wiley_tdm in hpc/out/tdm_manifest.csv) are processed by the local tools only; every output that could carry their
content flags them (human_only_wiley=1) and the summaries quote nothing from them.
Test runs: set PSDB_OUT (summaries) and EXTRACT_WORK (tables, mappings, bundles) elsewhere, and --db to a scratch file.
"""
import argparse
import csv
import json
import os
import random
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from material_cut import ORG_OC_PCT, CUT_REF  # noqa: E402  the MAT_SED / MAT_ORG cut (2026-11-04)
import extract_tables_common as C  # noqa: E402
import extract_tables_load as B  # noqa: E402  (the round-4 builder below extends its DocBuilder)

CORPUS_HELP = "extra corpus 'name=text_dir:pdf_dir[:xml_dir[:r]]' (repeatable; r = PDFs in sub-folders) for sources that are coming (engineering reports ...)"


# ================================================================================================================
# stage 1: tables
# ================================================================================================================
class DocTimeout(Exception):
    pass


def _alarm(signum, frame):
    raise DocTimeout()


def _tables_worker(job):
    import signal
    import extract_tables_find as F
    doc, out_path, max_pages, per_doc = job
    t0 = time.time()
    res = None
    try:
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, _alarm)
            signal.alarm(int(per_doc * 1.6))
        res = F.doc_tables(doc, max_pages=max_pages, deadline=t0 + per_doc)
    except DocTimeout:
        res = {"version": C.VERSION, "doc": doc.meta(), "route": "timeout", "tables": [], "image_only_tables": [], "info": {},
               "notes": [f"stopped after {per_doc * 1.6:.0f} s"], "named_pages": [], "text_path": None, "paths": {}, "md5": None}
    except Exception as e:                                  # one bad document never stops the run
        res = {"version": C.VERSION, "doc": doc.meta(), "route": "error", "tables": [], "image_only_tables": [], "info": {},
               "notes": [f"{type(e).__name__}: {str(e)[:200]}"], "named_pages": [], "text_path": None, "paths": {}, "md5": None}
    finally:
        if hasattr(signal, "SIGALRM"):
            signal.alarm(0)
    res["seconds"] = round(time.time() - t0, 1)
    C.write_json_atomic(out_path, res)
    return doc.doc_id, res["route"], len(res["tables"]), res["seconds"], res.get("info", {}).get("scanned_pages", []), res.get("info", {}).get("n_pages", 0)


def build_corpora(args):
    corpora = C.default_corpora()
    for spec in (args.corpus or []):
        name, cfg = C.parse_corpus_arg(spec)
        corpora[name] = cfg
    return corpora


def select_docs(args):
    corpora = build_corpora(args)
    screen = C.load_screening(args.screening)
    only = [d.strip() for d in args.docs.split(",") if d.strip()] if args.docs else None
    docs = C.discover_docs(corpora, screen, answers=tuple(args.screen_answers.split(",")), only=only,
                           include_all_texts=args.include_unscreened, extra_lists=args.doc_list or [], limit=args.limit)
    if args.corpora_only:
        keep = set(args.corpora_only.split(","))
        docs = [d for d in docs if d.corpus in keep]
    return docs


def cmd_tables(args):
    import multiprocessing as mp
    work, out = C.work_dir(), C.out_dir()
    docs = select_docs(args)
    todo, skipped = [], 0
    for d in docs:
        p = work / "tables" / (C.safe_name(d.doc_id) + ".json")
        old = C.read_json(p)
        if old and old.get("version") == C.VERSION and not args.redo:
            same = True
            for k in ("pdf", "xml", "text"):
                f = d.paths.get(k)
                if f and str(f) not in old.get("paths", {}).values():
                    same = False
            if same:
                skipped += 1
                continue
        todo.append((d, p, args.max_pages, args.doc_seconds))
    print(f"{len(docs)} documents selected, {len(todo)} to do, {skipped} already done (version {C.VERSION})", flush=True)
    t0, routes, ntab, scanned, errors, seen = time.time(), Counter(), 0, [], [], 0
    if todo:
        with mp.Pool(args.workers, maxtasksperchild=25) as pool:
            for doc_id, route, nt, sec, scan, npg in pool.imap_unordered(_tables_worker, todo, chunksize=1):
                seen += 1
                routes[route] += 1
                ntab += nt
                if route in ("timeout", "error"):
                    errors.append(doc_id)
                if scan and npg and len(scan) >= 0.5 * npg:
                    scanned.append([doc_id, npg, len(scan)])
                if seen % 50 == 0 or seen == len(todo):
                    print(f"{seen}/{len(todo)} documents, {ntab} tables, {dict(routes)}, {time.time() - t0:.0f} s", flush=True)
    # the list for the later vision step: scanned PDFs (no text layer) and the OCR list of extract_text.py
    rows = []
    for f in sorted((work / "tables").glob("*.json")):
        j = C.read_json(f)
        info = (j or {}).get("info", {})
        sp, npg = info.get("scanned_pages", []), info.get("n_pages", 0)
        if sp and npg and len(sp) >= 0.5 * npg:
            rows.append([j["doc"]["doc_id"], (j.get("paths") or {}).get("pdf", ""), npg, len(sp), "no text layer on most pages (scanned)"])
        elif sp:
            rows.append([j["doc"]["doc_id"], (j.get("paths") or {}).get("pdf", ""), npg, len(sp), "some pages are images without text: " + ",".join(map(str, sp[:12]))])
        if j and j.get("image_only_tables"):
            rows.append([j["doc"]["doc_id"], (j.get("paths") or {}).get("xml", ""), 0, len(j["image_only_tables"]), "tables that are only images in the XML"])
    for name in ("needs_ocr.csv", "needs_ocr_bzpm.csv"):
        p = C.psdb() / "hpc" / "out" / name
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8")):
                rows.append([r["doc_id"], "", r.get("detail", ""), "", f"listed by extract_text.py ({r.get('reason')})"])
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "extract_scanned_pdfs.csv", "w", newline="", encoding="utf-8") as fo:
        csv.writer(fo).writerows([["doc_id", "file", "n_pages", "n_scanned_or_image_only", "why"]] + rows)
    summary = {"stage": "tables", "version": C.VERSION, "documents_selected": len(docs), "documents_done_this_run": seen,
               "documents_already_done": skipped, "by_route": dict(routes), "tables_found_this_run": ntab, "failed_documents": errors[:50],
               "scanned_or_image_listed_for_vision_step": len(rows), "seconds": round(time.time() - t0)}
    C.write_json_atomic(out / "summary_extract_tables_cpu.json", summary, indent=1)
    print(json.dumps(summary))
    return 0


# ================================================================================================================
# stage 2: map (GPU)
# ================================================================================================================
def cmd_map(args):
    import extract_tables_llm as L
    out = C.out_dir()
    summary = L.run_mapping(args)
    summary["stage"] = "map"
    C.write_json_atomic(out / "summary_extract_tables_map.json", summary, indent=1)
    print(json.dumps(summary))
    return 0


# ================================================================================================================
# stage 3: build, validate, load
# ================================================================================================================
KEEP_KNOWN = {"source", "site", "sampling_feature", "sample", "method", "campaign", "person", "organization", "interval", "aggregate"}


class Runner:
    """Drop rows whose primary key exists, validate with gidb, load. Same behaviour as the adapters' Runner."""

    def __init__(self, con, known, bundles_dir, ctx):
        from gidb import validator
        self.con, self.known, self.dir, self.ctx = con, known, bundles_dir, ctx
        self.validator = validator
        self.stats = {"loaded": Counter(), "already_in_db": Counter(), "bundles_loaded": 0, "bundles_unchanged": 0, "bundles_rejected": 0,
                      "rejected": {}}

    def load(self, name, b, write_json=True):
        from gidb import loader
        from extract_tables_load import existing_ids
        d, st, validator = b.d, self.stats, self.validator
        for t, s in self.ctx.known_extra.items():           # existing entities that this bundle points at
            self.known[t] |= s
        for t, pk in validator.PK.items():
            rows = d.get(t)
            if not rows:
                continue
            self.known[t] |= existing_ids(self.con, t, pk, [r[pk] for r in rows if r[pk] not in self.known[t]])
            keep = [r for r in rows if r[pk] not in self.known[t]]
            st["already_in_db"][t] += len(rows) - len(keep)
            d[t] = keep
        if not any(d.get(t) for t in validator.BUNDLE_TABLES):
            st["bundles_unchanged"] += 1
            return True
        if write_json:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / f"{C.safe_name(name)}.json").write_text(C.jdump(d), encoding="utf-8")
        try:
            loader.load_bundle(self.con, d)
            self.con.commit()
        except (loader.BundleRejected, sqlite3.Error) as e:      # db constraints are a last line of defence
            self.con.rollback()
            st["bundles_rejected"] += 1
            st["rejected"][name] = f"{type(e).__name__}: {e}"[:1500]
            return False
        for t, pk in validator.PK.items():
            if t in KEEP_KNOWN:                              # only what later bundles refer to; measurements need not be remembered
                self.known[t].update(r[pk] for r in d.get(t, []))
        for t in validator.BUNDLE_TABLES:
            st["loaded"][t] += len(d.get(t, []))
        st["bundles_loaded"] += 1
        return True


def _mapping_rank(r):
    """(verification round 6, 2026-10-29) How usable a stored answer is: a mapping the verifier answered (it passed the code checks of the map stage) beats one it
    never saw (the answer failed those checks or was not sample data); then a complete answer beats one cut by the token limit."""
    return (isinstance(r.get("mapping"), dict), bool(isinstance(r.get("verify"), dict) and r["verify"]), not r.get("truncated"))


def read_mappings(work, safe):
    """{key: record}. Several records of one key (a map run with --retry-truncated appends a new answer): the later one replaces the earlier
    one only when it is at least as usable (_mapping_rank). (R6 2026-10-29, coding-assistant follow-up: the retry run of 2026-10-29 08:05, job
    48605342, re-asked 438 truncated answers; many new answers failed the code checks (no verdicts) and replaced verified ones: Vonk 2017,
    BzPM 0653 / 0725 / 0802, Tondu 2012, Leins 2019, Stotler 2008, ruor-23378 lost whole tables in the rebuild of 10:56)"""
    recs = {}
    p = work / "mappings" / f"{safe}.jsonl"
    if p.exists():
        for line in open(p, encoding="utf-8"):
            try:
                r = json.loads(line)
                k = r["key"]
            except (ValueError, KeyError):
                continue
            if k not in recs or _mapping_rank(r) >= _mapping_rank(recs[k]):
                recs[k] = r
    return recs


def cmd_build(args):
    sys.path.insert(0, str(C.psdb() / "schema"))
    from gidb import loader, validator
    import extract_tables_llm as L
    import extract_tables_load as B

    t0 = time.time()
    work, out = C.work_dir(), C.out_dir()
    db = Path(args.db) if args.db else C.psdb() / "db" / "psdb.gpkg"
    for p in (out, work / "bundles", db.parent):
        p.mkdir(parents=True, exist_ok=True)
    existed = db.exists()
    con = sqlite3.connect(db, timeout=900) if existed else loader.create_db(db)      # wait for a reader of the database instead of failing
    con.execute("PRAGMA foreign_keys = ON")
    ref_con = sqlite3.connect(f"file:{args.ref_db}?mode=ro", uri=True, timeout=900) if args.ref_db else None
    refreshed = loader.load_vocab(con)                        # INSERT OR REPLACE from nomenclature/vocab: adds or updates terms only
    con.commit()
    vocab_db = loader.vocab_of(con)
    known = {t: set() for t in validator.PK}
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab_db)
    ctx = B.Ctx()
    if ref_con is not None:
        ctx.link_target = con        # a match is only usable when the sample is in the target database itself (foreign keys)
    ctx.gazetteer = B.load_gazetteer(os.environ.get("EXTRACT_GAZETTEER") or (C.psdb() / "hpc" / "extract_site_coordinates.csv"))
    ctx.site_review = B.load_site_review(C.psdb() / "hpc" / "literature_site_corrections.csv", C.psdb() / "hpc" / "extract_site_corrections_rows.csv")
    rn = Runner(con, known, work / "bundles", ctx)
    vocab = L.load_vocab()
    missing = sorted({c for c in B.RANGES if c not in vocab["variables"]})
    links = B.load_links(C.psdb() / "harvest_literature" / "data" / "datacite_links.csv")
    files = sorted((work / "tables").glob("*.json"))
    if args.docs:
        want = {C.safe_name(d if ":" in d else f"lit:{d}") for d in args.docs.split(",")}
        files = [f for f in files if f.stem in want]
    else:
        # (2026-10-29) documents held back from the full load until they are vetted: the Elsevier harvest of 2026-10-28 and the backlog of
        # screened documents mapped for the first time that night (hpc/extract_hold_docs.txt, one doc id per line); an explicit --docs loads them
        hold_p = C.psdb() / "hpc" / "extract_hold_docs.txt"
        if hold_p.exists():
            hold = {C.safe_name(d if ":" in d else f"lit:{d}") for d in (x.split()[0] for x in hold_p.read_text(encoding="utf-8").splitlines()
                                                                        if x.strip() and not x.startswith("#"))}
            n0 = len(files)
            files = [f for f in files if f.stem not in hold]
            print(f"held back (hpc/extract_hold_docs.txt): {n0 - len(files)} documents", flush=True)
    if args.limit:
        files = files[: args.limit]
    wiley_now, lic_now = C.load_licences()
    cache = B.SampleCache(ref_con or con)
    linked_of, all_linked = {}, set()
    for f in files:                                           # which datasets already in the database belong to which paper
        j0 = C.read_json(f)
        doi0 = ((j0 or {}).get("doc") or {}).get("doi", "")
        if doi0:
            ls = B.find_linked_sources(ref_con or con, doi0, links)
            if ls:
                linked_of[f.stem] = ls
                all_linked |= ls
    cache.prefetch(all_linked)
    docs_report, problems, failed, failures = [], [], {}, []
    src_of_doc, wiley_docs, doc_meta = {}, set(), {}
    cell_checks = Counter()
    n_docs = 0
    for f in files:
        tj = C.read_json(f)
        if not tj or tj.get("version") != C.VERSION:
            failed[f.stem] = "tables file missing or from another version"
            continue
        meta = tj["doc"]
        if args.corpora_only and meta.get("corpus") not in set(args.corpora_only.split(",")):
            continue
        bare = meta["doc_id"].split(":", 1)[-1]                     # the licence lists may have grown since stage 1: ask them again
        if not meta.get("wiley_local_only") and (bare in wiley_now or meta["doc_id"] in wiley_now or (meta.get("doi") or "").startswith(C.WILEY_PREFIXES)):
            meta["wiley_local_only"] = True
        if meta.get("wiley_local_only") and not meta.get("licence_note"):
            meta["licence_note"] = (lic_now.get(bare) or lic_now.get(meta["doc_id"]) or ("", ""))[1] or \
                "non-commercial research; process only with local tools, no external AI services without Wiley permission"
        n_docs += 1
        doc_meta[meta["doc_id"]] = meta
        if meta.get("wiley_local_only"):
            wiley_docs.add(meta["doc_id"])
        try:
            tp = tj.get("text_path")
            pages = Path(tp).read_text(encoding="utf-8", errors="replace").split("\f") if tp and Path(tp).exists() else []
            recs = read_mappings(work, f.stem)
            db_ = DocBuilderR6(ctx, meta, tj, pages, recs)                 # the loader with the round-4, round-5, SC and R6 repairs (2026-10-29)
            db_.collect_mappings(vocab)
            rep = db_.report
            if not db_.accepted:
                failures.extend(db_.sce_failures({}))                       # (source-complete review, 2026-10-27) a mapped sample table that builds nothing is reported
                docs_report.append(rep)
                continue
            sb = db_.source_bundle(con, ref_con)
            if sb is not None and not rn.load(f"{f.stem}_source", sb):
                failed[f.stem] = "source bundle rejected"
                continue
            known["source"].add(db_.src)
            src_of_doc[meta["doc_id"]] = db_.src
            linked = B.LinkedIndex(cache, linked_of[f.stem]) if f.stem in linked_of else None
            if linked is not None and linked.sources:
                rep["linked_dataset_sources"] = sorted(linked.sources)[:6]
                rep["linked_dataset_samples"] = linked.n_samples
            built_ids = []
            built = {}                                                     # (SC) table_id -> (rows built, why not) for the guard
            for tbl0 in db_.tj["tables"]:                                  # (R6) db_.tj: with the table parts of r6_parts
                clean0 = db_.accepted.get(tbl0["table_id"])
                if not clean0:
                    continue
                for t, clean in db_.table_parts(tbl0, clean0):          # a table that prints two samples per row is built per side (2026-10-16)
                    before = len(ctx.built_measurements)
                    c0 = (ctx.tables_no_loadable_column, ctx.tables_no_data_rows, ctx.tables_unplaced)
                    try:
                        bundle, n = db_.build_table(t, clean, linked)
                    except Exception as e:                                         # one table that cannot be built must not stop the others
                        del ctx.built_measurements[before:]
                        ctx.internal_errors.append(f"{meta['doc_id']} {t['table_id']}: build_table {type(e).__name__}: {str(e)[:120]}")
                        sc_built(built, tbl0["table_id"], 0, f"internal error {type(e).__name__}: {str(e)[:100]}")
                        continue
                    sc_built(built, tbl0["table_id"], n if bundle is not None else 0, sc_why_no_bundle(c0, ctx, bundle) or ("" if n else "bundle without rows (rows not placed or all skipped)"))
                    if bundle is None:
                        continue
                    differs, tbl_ids = 0, []
                    for mid, doc_id, tid, r, c, given in ctx.built_measurements[before:]:   # every value must equal its cell
                        cell_checks["checked"] += 1
                        if C.ws(t["cells"][r][c]) != given:
                            cell_checks["differs"] += 1
                            differs += 1
                            if differs <= 3:
                                problems.append(f"value differs from its cell: {doc_id} {tid} row {r + 1} col {c + 1}: {given!r} vs {t['cells'][r][c]!r}")
                        tbl_ids.append(mid)
                    del ctx.built_measurements[before:]                           # checked: nothing to keep in memory
                    if differs:                                                    # never load a table in which a value is not the printed cell
                        problems.append(f"{f.stem} {t['table_id']}: {differs} values differ from their cell: table NOT loaded")
                        sc_built(built, tbl0["table_id"], 0, f"{differs} values differ from their cell: not loaded", replace=True)
                        continue
                    built_ids.extend(tbl_ids)
                    if not rn.load(f"{f.stem}_{t['table_id']}", bundle):
                        sc_built(built, tbl0["table_id"], 0, "bundle rejected by the validator", replace=True)
            failures.extend(db_.sce_failures(built))
            built_ids = list(dict.fromkeys(built_ids))                         # a range value is checked against two cells: one id
            if built_ids:                                                       # reconciliation: every built value is in the database
                have = set()
                for i in range(0, len(built_ids), 500):
                    ch = built_ids[i:i + 500]
                    have.update(r[0] for r in con.execute(f"SELECT measurement_id FROM measurement WHERE measurement_id IN ({','.join('?' * len(ch))})", ch))
                rep["reconciliation"] = {"built": len(built_ids), "in_database": len(have), "balanced": len(have) == len(built_ids)}
                if len(have) != len(built_ids):
                    problems.append(f"{meta['doc_id']}: {len(built_ids) - len(have)} built values are not in the database (bundle rejected?)")
            docs_report.append(rep)
        except Exception as e:                                                   # a document that fails is logged, the rest continues
            import traceback
            failed[f.stem] = f"{type(e).__name__}: {e}"[:300]
            print(traceback.format_exc()[-1200:], flush=True)
    loader.finalize(con)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    # ---- QA sample ----
    qa_n = write_qa_sample(con, out, rn, ctx, src_of_doc, wiley_docs, doc_meta, args.qa_n, args.seed)
    write_unplaced(out, ctx)
    with open(out / "extract_tables_reextract.csv", "w", newline="", encoding="utf-8") as fo:     # headings the stored cells do not hold (2026-10-16)
        w = csv.writer(fo)
        w.writerow(["doc_id", "table_id", "page", "why"])
        w.writerows(sorted(ctx.reextract, key=lambda x: (x[0], str(x[2]), x[1])))
    write_failures(out, failures)                                      # (source-complete review, 2026-10-27) the guard: mapped sample tables that built nothing
    if failures and args.fail_on_extraction_failures:
        problems.append(f"{len(failures)} extraction failures (see extract_tables_failures.csv)")
    with open(out / "extract_tables_docs.csv", "w", newline="", encoding="utf-8") as fo:
        w = csv.writer(fo)
        w.writerow(["doc_id", "doi", "route", "tables", "mapped", "sample_data", "tables_loaded", "tables_unplaced", "rows_loaded", "measurements",
                    "rows_matched_existing", "wiley_local_only"])
        for r in docs_report:
            w.writerow([r["doc_id"], r["doi"], r["route"], r["tables"], r["tables_mapped"], r["tables_sample_data"], r["tables_loaded"],
                        r["tables_unplaced"], r["rows_loaded"], r["measurements"], r["rows_matched_existing"], int(r["wiley_local_only"])])
    st = rn.stats
    if st["bundles_rejected"]:
        problems.append(f"{st['bundles_rejected']} bundles rejected (see rejected)")
    if failed:
        problems.append(f"documents failed: {len(failed)}")
    if ctx.internal_errors:
        problems.append(f"{len(ctx.internal_errors)} tables raised an internal error (see tables_with_internal_error)")
    summary = {
        "run": {"database": str(db), "database_existed": existed, "ref_database": args.ref_db, "vocab_terms_refreshed": refreshed,
                "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"), "seconds": round(time.time() - t0),
                "extractor_version": C.VERSION, "prompt_version": L.PROMPT_VERSION, "work_dir": str(work),
                "failed_documents": failed, "vocabulary_codes_in_RANGES_missing": missing},
        "documents_processed": n_docs,
        "documents_with_a_sample_table": sum(1 for r in docs_report if r["tables_sample_data"]),
        "tables_found": ctx.tables_found,
        "tables_mapped_by_the_model": ctx.tables_mapped + ctx.tables_continued,
        "tables_mapped_as_sample_level": ctx.tables_sample_data,
        "table_types_by_the_model": dict(ctx.table_types),
        "tables_continued_reusing_the_first_part": ctx.tables_continued,
        "coordinates_tables_used": ctx.site_tables,
        "tables_without_a_mapping": dict(ctx.tables_without_mapping),
        "tables_filtered_before_the_model": dict(ctx.tables_filtered),
        "tables_loaded": ctx.tables_loaded, "tables_not_placed_no_coordinates": ctx.tables_unplaced,
        "rows_not_loaded_no_coordinates": ctx.rows_unplaced,
        "tables_no_loadable_column": ctx.tables_no_loadable_column, "tables_no_data_rows": ctx.tables_no_data_rows,
        "rows_loaded": ctx.rows_loaded, "values_built": ctx.values_built, "positions_built": ctx.positions,
        "positions_by_axis": dict(ctx.positions_by_axis),
        "coordinate_review_rows_known": len(ctx.site_review),
        "columns_dropped_by_the_load_guards": dict(ctx.columns_dropped_by_guard),
        "tables_listed_for_a_re_extraction": len(ctx.reextract),
        "extraction_failures": {"n": len(failures), "by_reason": dict(Counter(r["reason"] for r in failures)),
                                "tables": [{k: v for k, v in r.items() if k != "detail" or not r.get("wiley_local_only")} for r in failures[:300]],
                                "file": "extract_tables_failures.csv"},
        "values_by_variable": dict(ctx.values_by_variable.most_common()),
        "rows_matched_to_an_existing_sample": ctx.rows_matched_existing,
        "rows_matched_with_a_value_conflict": ctx.rows_matched_conflict,
        "tables_with_internal_error": ctx.internal_errors[:30],
        "columns_confirmed_by_the_verifier": ctx.columns_verified_yes,
        "columns_close_match_kept_flagged": ctx.columns_verified_close,
        "columns_dropped_by_the_verifier": dict(ctx.columns_dropped_by_verifier),
        "columns_kept_without_a_verdict": ctx.columns_unverified,
        "verifier_examples_dropped_columns": ctx.verifier_examples[:30],
        "mappings_corrected_by_code": dict(ctx.mappings_corrected),
        "tables_placed_by_sample_label_from_another_table": ctx.tables_placed_by_sample_label,
        "matches_ignored_sample_not_in_target_database": ctx.matches_not_in_target,
        "values_not_loaded_already_in_a_linked_dataset": ctx.values_already_in_linked_dataset,
        "rejected_bundles": st["bundles_rejected"], "rejected": st["rejected"],
        "bundles": {"loaded": st["bundles_loaded"], "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
        "loaded_this_run": dict(st["loaded"]), "already_in_db_dropped": dict(st["already_in_db"]),
        "mappings_rejected": dict(ctx.mappings_rejected),
        "mappings_with_at_least_one_rejected_claim": ctx.mappings_with_rejected_claim,
        "strict_quotes": L.STRICT_QUOTES,
        "claims_rejected_by_code": dict(ctx.claims_rejected.most_common(60)), "claim_examples": ctx.claim_examples,
        "columns_kept_verbatim_not_loaded_as_measurements": dict(ctx.cols_kept_verbatim.most_common(40)),
        "rows_skipped": dict(ctx.rows_skipped), "cells_empty_or_na": ctx.cells_missing,
        "cells_not_numeric_in_a_numeric_column": dict(ctx.cells_not_numeric.most_common(40)), "not_numeric_examples": ctx.not_numeric_examples,
        "flags_on_loaded_rows": dict(ctx.flags), "qa_flags": dict(ctx.qa_flags.most_common(60)),
        "qa_flagged_values": ctx.qa_flagged_n,
        "values_checked_against_their_cell": dict(cell_checks),
        "tables_from_ocr_text": ctx.tables_ocr, "values_from_ocr_text_flagged_for_a_page_check": ctx.values_from_ocr,
        "values_with_columns_assigned_from_text_lines_above_the_table": ctx.values_text_table,
        "qa_sample": qa_n,
        "wiley_local_only_documents": len(wiley_docs),
        "documents_in_database_with_extracted_values": len(src_of_doc),
        "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in ("site", "sampling_feature", "sample", "measurement", "occurrence", "position",
                                                                   "method", "source", "identity_assertion", "qc_issue")},
        "stage_summaries": {n: C.read_json(out / n) for n in ("summary_extract_tables_cpu.json", "summary_extract_tables_map.json")},
        "problems": problems[:50],
    }
    C.write_json_atomic(out / "summary_extract_tables.json", summary, indent=1)
    con.close()
    print(json.dumps({k: summary[k] for k in ("documents_processed", "tables_found", "tables_mapped_as_sample_level", "tables_loaded", "rows_loaded",
                                              "values_built", "rejected_bundles", "values_checked_against_their_cell", "tables_not_placed_no_coordinates")}, indent=1))
    if failures:
        print(f"EXTRACTION FAILURES: {len(failures)} mapped sample tables built nothing or were cut by the token limit "
              f"(hpc/out/extract_tables_failures.csv): {dict(Counter(r['reason'] for r in failures))}", flush=True)
    if problems:
        print("PROBLEMS (exit code 3, so that a job chained with --dependency=afterok does not start):\n  " + "\n  ".join(problems[:30]), flush=True)
        return 3
    return 0


def sc_built(built, tid, n, why, replace=False):
    """Rows built per table (all parts summed); the reason of the first part that built nothing is kept."""
    n0, w0 = built.get(tid, (0, ""))
    built[tid] = (0, why) if replace else ((n0 or 0) + (n or 0), w0 or ("" if n else why))


def sc_why_no_bundle(c0, ctx, bundle):
    """Why build_table returned no bundle, from the counters it moved (source-complete review, 2026-10-27)."""
    if bundle is not None:
        return ""
    names = ("no loadable column (variables kept verbatim)", "no data rows (no value in any mapped column)", "not placed: no coordinates")
    now = (ctx.tables_no_loadable_column, ctx.tables_no_data_rows, ctx.tables_unplaced)
    hit = [nm for nm, a, b in zip(names, c0, now) if b > a]
    return "; ".join(hit) or "no bundle"


def write_failures(out, failures):
    cols = ["doc_id", "table_id", "page", "label", "reason", "detail", "wiley_local_only"]
    with open(out / "extract_tables_failures.csv", "w", newline="", encoding="utf-8") as fo:
        w = csv.DictWriter(fo, fieldnames=cols)
        w.writeheader()
        for r in failures:
            w.writerow({k: ("" if (k == "detail" and r.get("wiley_local_only")) else r.get(k)) for k in cols})


def write_unplaced(out, ctx):
    cols = ["doc_id", "doi", "table_id", "page", "label", "feature", "site_name", "rows", "variables", "reason", "wiley_local_only"]
    with open(out / "extract_tables_unplaced.csv", "w", newline="", encoding="utf-8") as fo:
        w = csv.DictWriter(fo, fieldnames=cols)
        w.writeheader()
        for r in ctx.unplaced:
            w.writerow(r)


def write_qa_sample(con, out, rn, ctx, src_of_doc, wiley_docs, doc_meta, n, seed):
    """A random sample of loaded values with their locators, for human spot checks. Wiley-licensed documents (local tools only,
    no external AI services) are flagged human_only=1; the same sample without them is written to extraction_qa_sample_non_wiley.csv."""
    rng = random.Random(seed)
    doc_of = {src: d for d, src in src_of_doc.items()}
    per_doc, ocr_of = defaultdict(list), defaultdict(list)
    srcs = list(doc_of)
    for i in range(0, len(srcs), 400):                      # measurement has no index on source_id: a few scans, not one per document
        ch = srcs[i:i + 400]
        for mid, src, note in con.execute(f"SELECT measurement_id, source_id, qc_note FROM measurement WHERE source_id IN ({','.join('?' * len(ch))}) "
                                          "AND source_locator LIKE '% row % col %'", ch):
            (ocr_of if (note and "[ocr_text]" in note) else per_doc)[doc_of[src]].append(mid)
    pool = []
    for doc_id in sorted(set(per_doc) | set(ocr_of)):
        a_, b_ = per_doc.get(doc_id, []), ocr_of.get(doc_id, [])
        rng.shuffle(a_)
        rng.shuffle(b_)
        pool += [(doc_id, i) for i in b_[:6]]               # numbers from OCR text: more of them, they are checked against the page
        pool += [(doc_id, i) for i in a_[:3]]               # at most 3 others per document: breadth over depth
    rng.shuffle(pool)
    pool = pool[:n]
    header = ["doc_id", "doi", "human_only_wiley", "licence_note", "source_id", "measurement_id", "variable_code", "variable_as_given", "value_as_given",
              "unit_as_given", "source_locator", "sample_label", "feature_label", "depth", "qc_flag", "qc_note", "from_ocr_text", "pdf_or_xml"]
    rows = []
    for doc_id, mid in pool:
        r = con.execute("""SELECT m.source_id, m.variable_code, m.variable_as_given, m.value_as_given, m.unit_as_given, m.source_locator, s.label,
                                  sf.label_as_given, m.qc_flag, m.qc_note, so.local_copy,
                                  (SELECT group_concat(COALESCE(p.value, p.top) || COALESCE('-' || p.bottom, ''), ';') FROM position p WHERE p.sample_id = s.sample_id
                                       AND p.axis='depth_below_surface')
                           FROM measurement m JOIN sample s ON s.sample_id = m.sample_id JOIN sampling_feature sf ON sf.sf_id = s.sf_id
                           JOIN source so ON so.source_id = m.source_id WHERE m.measurement_id=?""", (mid,)).fetchone()
        if not r:
            continue
        meta = doc_meta.get(doc_id, {})
        w = doc_id in wiley_docs
        rows.append([doc_id, meta.get("doi", ""), int(w), meta.get("licence_note", "") if w else "", r[0], mid, r[1], r[2], r[3], r[4], r[5], r[6], r[7],
                     r[11] or "", r[8], r[9] or "", int("[ocr_text]" in (r[9] or "")), r[10] or ""])
    for name, sel in (("extraction_qa_sample.csv", rows), ("extraction_qa_sample_non_wiley.csv", [x for x in rows if not x[2]])):
        with open(out / name, "w", newline="", encoding="utf-8") as fo:
            wr = csv.writer(fo)
            wr.writerow(header)
            wr.writerows(sel)
    return {"rows": len(rows), "wiley_human_only_rows": sum(x[2] for x in rows), "files": ["extraction_qa_sample.csv", "extraction_qa_sample_non_wiley.csv"],
            "note": "rows with human_only_wiley=1 may be spot-checked by a person only; extraction_qa_sample_non_wiley.csv is safe for an assistant"}


# ================================================================================================================
# round-4 repairs of the loader (audit round 4,  'Literature', 2026-10-24)
#   DocBuilderR4 is extract_tables_load.DocBuilder with the faults of the round-4 verification repaired; cmd_build uses it. Every rule reads the
#   stored cells and mapping (no re-extraction, no new model answer) and is keyed on a heading, a unit or a cell pattern; a person's
#   per-source corrections stay in extract_mapping_overrides.json ('cell_marks' is new: cells a document marks by type style).
# ================================================================================================================
# override fields read by the round-4 builder itself (not fields of the model's mapping): cells printed grey or in italics, with their meaning
B.OVERRIDE_EXTRA.update({"cell_marks"})
# a depth printed with an open end or an approximation word: '73-100+', '45+' (Liebmann 2024 Table 1), 'about 51' (Vasil'chuk 1997 Table 2)
_R4_OPEN_END = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(?:[‐‑‒–—−-]\s*(\d+(?:[.,]\d+)?))?\s*\+\s*$")
_R4_ABOUT = re.compile(r"^\s*(?:(?:about|approx\.?|approximately)\s+|[∼≈~]\s*)(?=\d)", re.I)       # '∼49.5' (U+223C, Murton 2021)
# a unit glued to the position words by the extraction: 'Altitude, ma.s.l.' (Vasil'chuk 2019 Table 1)
_R4_GLUED_UNIT = re.compile(r"(?<![A-Za-z])(m|cm)(?=a\.\s?s\.\s?l)")
# a borehole or section name in front of the first depth of its rows: 'ER 83-1 65-73' then '81-90' ... 'ER 83-2 70-80' (GSC Paper 85-11 Table 3.2)
_R4_DEPTH_PREFIX = re.compile(r"^\s*(?P<lab>[A-Z][A-Za-z]{0,5}[\s-]?\d[\w]*(?:[-/.]\w+)*)\s+(?P<depth>\d+(?:[.,]\d+)?\s*[‐‑‒–—−-]\s*\d+(?:[.,]\d+)?)(?:\s|$)")
# ditto marks as the OCR of old reports prints them ('"', '\' "', '〃')
_R4_DITTO = re.compile(r"^\s*(?:[\"'“”〃\s]+|ditto|do\.?|-\s*\"\s*-)\s*$", re.I)
_R4_DITTO_LEAD = re.compile(r"^\s*'?\s*(?:[\"“”〃]|'')[\"'“”〃\s.,…·]*(.*?)\s*$")      # a ditto mark and what follows it: '" (brecciated)', '"...'
# Cyrillic letters that look like Latin ones: 'δ18О' with U+041E (Vasil'chuk 2020 Table 1)
_R4_CYR_LOOKALIKE = set("АВЕКМНОРСТХаеорсух")
# a verifier 'no' that only says the unit is not printed (the load step may find it in a spanning heading)
_R4_UNIT_ONLY = re.compile(r"(?i)unit\s+(?:is\s+)?missing|missing\s+unit|without\s+(?:a\s+)?unit|lacks?\s+(?:a\s+)?unit|"
                           r"unit\s+(?:is\s+)?not\s+(?:given|stated|shown|printed|provided|specified)|"
                           r"\bno\s+unit\s+(?:given|provided|stated|printed|specified|shown|or\s+(?:label|definition|description)\b)")
# organic carbon headings and their units -> factor to percent (mineral / organic material by the cut of hpc/material_cut.py: 17 % OC)
_R4_OC_HEAD = re.compile(r"(?i)^\s*(?:TOC|SOC|OC|C\s*org|Corg|org(?:anic)?\.?\s*C|organic\s+carbon|total\s+organic\s+carbon)\b")
_R4_TC_HEAD = re.compile(r"(?i)^\s*(?:%\s*C|C\s*\(\s*%\s*\)|TC|C\s*tot|total\s+carbon)\b")
_R4_OC_UNIT = ((re.compile(r"(?i)mg\s*/?\s*g|mg\s*g\s*[-−]\s*1|g\s*/?\s*kg|g\s*kg\s*[-−]\s*1"), 0.1), (re.compile(r"%"), 1.0))
_R4_ORG_STRONG = re.compile(r"\bpeat\w*|\bhumus\b|\bmoss(?:es)?\b|\blitter\b|\bfibric\b|\bhemic\b|\bsapric\b|\bmuck\b|"
                            r"\borganic\s+(?:soil|layer|horizon|mat)\b|\bprimarily\s+organic\b", re.I)
_R4_ORG_WORDS = re.compile(r"\borganic\b|" + _R4_ORG_STRONG.pattern, re.I)
_R4_NO_ORG = re.compile(r"(?i)\bno\s+(?:presence\s+of\s+|detectable\s+)?organic\s+(?:matter|material)(?:\s+content)?(?:\s+was\s+observed)?|\bno\s+organics?\b|"
                        r"\b(?:peat|peaty|organic)\s+(?:inclusions?|lens(?:es)?|fragments?|pieces?|remains|detritus|bands?|streaks?)\b|"
                        r"\bwith\s+(?:peat|organics?)\b")          # 'lake deposit, peat inclusion' is no peat sample
_R4_MIN_WORDS = re.compile(r"(?i)\bsilt\w*|\bsand\w*|\bclay\w*|\bgravel\w*|\btill\b|\bdiamict\w*|\bloam\w*|\bpebbl\w*")
_R4_ICE_CELL = re.compile(r"(?i)^\s*(?:pure\s+|clear\s+|massive\s+)?ice\s*$")
# a 14C sample of plant macrofossils (not of TOC): Halaś 2025 'Sphagnum steams'
_R4_MACROFOSSIL = re.compile(r"(?i)sphagnum|stems?\b|steams?\b|leaf|leaves|twigs?|seeds?|needles?|macrofossil|wood|charcoal|bark|moss\b|plant\s+remains")


def r4_pmc(value, unc):
    """True when a number printed as F14C is percent modern carbon: above 2 (an F14C of a natural sample stays below ~1.6) and below 200, with a
    sub-unit uncertainty (Halaś 2025 Table 1: '108.5±0.39' = F14C 1.085)."""
    return value is not None and 2.0 < value < 200.0 and (unc is None or unc < 5.0)


def r4_cyrillic_tokens(text):
    """Words of a heading that are Latin or Greek words with a Cyrillic look-alike letter ('δ18О'): [(word, letter)]. A word with other Cyrillic
    letters is Russian ('мгС·м-2·ч-1'), not a misspelt Latin one."""
    out = []
    for w in re.findall(r"\S+", text or ""):
        cyr = [ch for ch in w if "Ѐ" <= ch <= "ӿ"]
        if cyr and all(ch in _R4_CYR_LOOKALIKE for ch in cyr) and re.search(r"[A-Za-z0-9Ͱ-Ͽ]", w):
            out.append((w, cyr[0]))
    return out


def r4_open_depth(cell, comma=False):
    """A depth with an open end or an approximation word -> position dict (with an 'r4_note') or None. '73-100+': 73-100, the layer continues
    below; '45+': top 45, bottom not printed; 'about 51': 51, approximate."""
    s = C.ws(cell)
    m = _R4_ABOUT.match(s)
    if m:
        d = B.parse_depth_text(s[m.end():], comma)
        if d:
            return dict(d, approx=True)
        return None
    m = _R4_OPEN_END.match(s)
    if not m:
        return None
    num = lambda x: float(x.replace(",", ".")) if x else None
    a, z = num(m.group(1)), num(m.group(2))
    if z is not None:
        return {"top": a, "bottom": z, "value": None,
                "r4_note": f"printed {s!r}: the '+' says the layer continues below {z:g}; the interval is stored as printed without it"}
    return {"top": a, "bottom": None, "value": None, "r4_note": f"printed {s!r}: the layer begins at {a:g}, its bottom is not printed"}


class DocBuilderR4(B.DocBuilder):
    """extract_tables_load.DocBuilder with the round-4 repairs (verification round 4, 2026-10-24). Per table (build_table) it prepares row sections, ditto
    material texts and repeated rows; per row and value it repairs depths, materials, F14C scale, per-mil units and cell marks."""

    _R4_DELTA = B.DocBuilder._DELTA_VARS | {"d2h_ch4", "d13c_ch4", "d18o_ice", "d18o_porewater"}

    # ---- mappings ----
    def collect_mappings(self, vocab):
        """Two repairs of the stored mappings before they are validated (2026-10-24):
          a merged-cell table (pdfplumber repeats a merged cell in every slot) whose model counted the copy slots: a measurement column whose
            number lands on a copy of ANOTHER column is moved to the one full column that prints the heading the model copied, and the verifier's
            answer (about the copy it was shown) becomes 'close' with the reason (audit R4 literature_569: Pumple 2016 Appendix E p220 '% N' and
            the lat/lon claims on the d15N column dropped %N, d15N);
          a grid whose only heading rows are section titles ('Woody debris above lower sand', 'Lower ice complex') under a table of the page before
            or the same page with as many columns is a continuation: its own mapping (guessed from the numbers) is replaced by the first part's
            (audit R4 literature_556: Murton 2021 p11, F14C stored as lab code, 14C age as OSL age, depth lost).
        Afterwards a continuation of a continuation points at the first part (headings and the printed table number come from it)."""
        from extract_tables_llm import mapping_key
        recs = dict(self.recs)
        for t in self.tj["tables"]:
            key = mapping_key(self.doc_id, t)
            rec = recs.get(key)
            if not rec or not isinstance(rec.get("mapping"), dict):
                continue
            rec = self._r4_merged_columns(t, rec)
            rec = self._r4_title_only_heading(t, rec)
            recs[key] = rec
        self.recs = recs
        super().collect_mappings(vocab)
        for tid, cl in self.accepted.items():
            seen = {tid}
            while cl.get("inherited_from") and (self.accepted.get(cl["inherited_from"]) or {}).get("inherited_from") \
                    and cl["inherited_from"] not in seen:
                seen.add(cl["inherited_from"])
                cl["inherited_from"] = self.accepted[cl["inherited_from"]]["inherited_from"]

    def _r4_merged_columns(self, t, rec):
        cmap = B.shadow_columns(t)
        m = rec["mapping"]
        if not cmap or not isinstance(m.get("columns"), list):
            return rec
        cells = t["cells"]
        nc = len(cells[0])
        hr = [h for h in (B._col(x) for x in (m.get("header_rows") or [])) if h and 1 <= h <= len(cells)]
        flat = lambda s: re.sub(r"\s+", "", C.ws(s).casefold())
        head = lambda c: flat(B.heading_of(cells, hr, c))
        full = [c for c in range(1, nc + 1) if c not in cmap]
        m = json.loads(json.dumps(m))
        ver = dict(rec.get("verify") or {}) if isinstance(rec.get("verify"), dict) else {}
        moved = {}
        for e in m["columns"]:
            c, es = B._col(e.get("col") if isinstance(e, dict) else None), flat((e or {}).get("header") if isinstance(e, dict) else "")
            if not c or c not in cmap or len(es) < 2 or head(cmap[c]).startswith(es):
                continue
            cand = [x for x in full if head(x).startswith(es)]
            if len(cand) == 1 and cand[0] != cmap[c]:
                moved[c] = cand[0]
                e["col"] = cand[0]
        if not moved:
            return rec
        used = {cmap.get(B._col(e.get("col")), B._col(e.get("col"))) for e in m["columns"] if isinstance(e, dict)}
        for k in ("id_col", "feature_col", "lat_col", "lon_col"):
            c = B._col(m.get(k))
            if c and cmap.get(c, c) in used:
                m[k] = None
        if isinstance(m.get("depth"), dict):
            for k in ("top_col", "bottom_col", "value_col"):
                c = B._col(m["depth"].get(k))
                if c and cmap.get(c, c) in used:
                    m["depth"][k] = None
        for old, new in moved.items():
            v = ver.pop(str(old), None)
            ver[str(new)] = {"verdict": "close", "why": f"the verifier was shown column {old}, a merged-cell copy of column {cmap[old]} "
                                                        f"({B.heading_of(cells, hr, cmap[old])[:40]!r}); the heading the model copied is the heading "
                                                        f"of column {new}" + (f" (its answer: {v.get('verdict')!r})" if isinstance(v, dict) else "")}
            self.ctx.mappings_corrected["merged-cell table: column moved from a copy of another column to the column of its heading (round 4)"] += 1
        return dict(rec, mapping=m, verify=ver)

    def _r4_title_only_heading(self, t, rec):
        m = rec["mapping"]
        cells = t.get("cells") or []
        hr = [h for h in (B._col(x) for x in (m.get("header_rows") or [])) if h and 1 <= h <= len(cells)]
        if not hr or not all(B.is_title_row(cells[h - 1]) for h in hr) or not t.get("page"):
            return rec
        nc = len(cells[0])
        before = []
        for x in self.tj["tables"]:
            if x["table_id"] == t["table_id"]:
                break
            before.append(x)
        if not any(x.get("page") in (t["page"], t["page"] - 1) and x.get("cells") and len(x["cells"][0]) == nc for x in before):
            return rec
        self.ctx.mappings_corrected["heading rows that are only section titles under a table of as many columns: read as its continuation (round 4)"] += 1
        return dict(rec, mapping=dict(m, header_rows=[]))

    def apply_verdicts(self, rec, clean, t, void=False):
        """Two kinds of 'no' that are not about the column (2026-10-24):
          the heading prints a Cyrillic look-alike letter in a Latin or Greek word ('δ18О' with U+041E): the verifier read another spelling
            (audit R4 literature_541/647: Vasil'chuk 2020 Table 1 lost every d18O);
          the verifier only missed the unit ('unit missing, cannot confirm'): kept when the load step finds the unit (a spanning heading,
            guard_variables), else dropped there (audit R4 literature_530/603: Frappier 2017 NO3; literature_569 Pumple d15N).
        Both are kept as 'close' (flagged verifier_close, the reason in the note)."""
        ver = rec.get("verify") if isinstance(rec.get("verify"), dict) else None
        if ver and clean.get("table_type") == "sample_data":
            ver = dict(ver)
            for e in clean["columns"]:
                v = ver.get(str(e["col"]))
                if not isinstance(v, dict) or v.get("verdict") in ("yes", "close"):
                    continue
                # only a delta symbol spelt with a Cyrillic letter ('δ18О', 'δ13С') on a delta variable: a 'no' about a unit or another quantity
                # ('Са2+ ммоль/100 г', 'σ13С' a standard deviation) stays a 'no'
                cyr = [(w, ch) for w, ch in r4_cyrillic_tokens(e.get("header") or "")
                       if re.match(r"[δΔ]\s*(?:\d{1,2}\s*[OCHNSОСН]|D)", w) and e["variable"].startswith(("d18o", "d2h", "d13c", "d15n", "d34s", "d_excess"))]
                if cyr:
                    w, ch = cyr[0]
                    ver[str(e["col"])] = {"verdict": "close", "why": f"the heading prints a Cyrillic look-alike letter ({ch!r} U+{ord(ch):04X} in {w!r}); "
                                                                     f"the verifier's answer {v.get('verdict')!r} ({v.get('why') or ''}) is about that spelling"}
                    self.ctx.mappings_corrected["verifier 'no' on a heading with a Cyrillic look-alike letter: kept, flagged (round 4)"] += 1
                elif _R4_UNIT_ONLY.search(v.get("why") or "") and not void:      # void: the base keeps the column anyway
                    ver[str(e["col"])] = {"verdict": "close", "why": f"R4UNIT the verifier answered {v.get('verdict')!r} only for the unit: {v.get('why') or ''}"}
            rec = dict(rec, verify=ver)
        clean = super().apply_verdicts(rec, clean, t, void)
        for e in clean.get("columns") or []:
            if (e.get("verifier_close") or "").startswith("R4UNIT "):
                e["verifier_close"] = e["verifier_close"][7:]
                e["r4_unit_only"] = True
        return clean

    # ---- columns ----
    def unit_from_context(self, t, clean, e):
        """A categorical column takes no unit from the context: 'bp' of 'bulk peat (bp)' in a caption became the unit of dated_material (audit R4
        literature_572, Myers-Smith 2008). A spanning heading printed in a title row ABOVE the heading rows is read too: 'Concentration (ppm)'
        over Cl, SO4, NO3 sits in row 1 while the headings are row 2, and the first data row was taken to be row 1 (audit R4 literature_530/603,
        Frappier 2017 Tables A1-A3)."""
        from extract_tables_llm import CATEGORICAL
        if e.get("variable") in CATEGORICAL:
            return None, None
        u, how = super().unit_from_context(t, clean, e)
        if u or not clean.get("header_rows"):
            return u, how
        cells, hr = t["cells"], set(clean["header_rows"])
        c = e["col"] - 1
        span_word = r"(?i)concentration|fraction|content|composition|grain|size|\bions?\b|anions?|cations?|содержание"
        for h in range(max(hr)):
            if (h + 1) in hr:
                continue
            row = cells[h]
            for j in (c, c + 1, c - 1, c + 2, c - 2):
                if not 0 <= j < len(row) or not C.ws(row[j]):
                    continue
                if j != c and any(C.ws(row[k]) for k in range(min(c, j) + 1, max(c, j))):
                    break
                u = C.guess_printed_unit(row[j])
                if u and re.search(span_word, row[j]):
                    return u, f"unit {u!r} from the spanning heading {C.ws(row[j])[:40]!r} printed above the headings (row {h + 1})"
                break
        return None, None

    def guard_variables(self, t, clean, cols):
        """After the base guards: a column kept against a verifier 'no' that was only about the unit is dropped when no unit was found. A person's
        column rule (override 'column_vars') may also give the basis with its quote ('basis', 'basis_quote', 'basis_page'): for a basis stated
        only in an equation whose text layer is garbled (Grinter 2017 eq. 8, audit R4 literature_532); the quote must be in the document."""
        out = []
        ovr = clean.get("override") or {}
        for e in super().guard_variables(t, clean, cols):
            rule = self.column_rule(ovr, e, C.ws(e.get("header") or ""))
            if rule and rule.get("basis") in ("dry", "wet", "volume", "total"):
                q, pg = str(rule.get("basis_quote") or ""), rule.get("basis_page")
                if q and self.idx.has_quote(q, pg)[0]:
                    e = dict(e, basis=rule["basis"], basis_quote=C.ws(q)[:300], basis_page=pg)
                    self.ctx.mappings_corrected["basis set by a person's column rule with its quote (round 4)"] += 1
                else:
                    self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: column_vars basis quote not found in the document: not applied")
            if e.get("r4_unit_only") and not e.get("unit"):
                self.ctx.columns_dropped_by_verifier["verifier answered no for the unit and no unit is printed (round 4)"] += 1
                continue
            if e.get("r4_unit_only") and C.guess_printed_unit(e.get("header") or ""):
                # the column's own heading prints the unit: the verifier's only objection is not true, no flag
                e = dict(e, var_note="; ".join(x for x in (e.get("var_note"), f"the verifier's 'no' was only about the unit, which the heading "
                                                                           f"prints ({e['verifier_close'][:80]})") if x))
                e.pop("verifier_close", None)
            out.append(e)
        return out

    def guard_grain(self, t, e, head):
        """'>2mm' is the gravel fraction by definition wherever it stands: the same Pumple column was gravel_fraction in one table and
        grain_size_class_fraction in another (verification round 4, C10)."""
        e = super().guard_grain(t, e, head)
        if e is not None and e["variable"] == "grain_size_class_fraction":
            cls = B._SIEVE.findall(head)
            if len(cls) == 1 and re.fullmatch(r">\s*2\s*mm", cls[0]) and not B._FRACTION_WORD.search(head):
                self.ctx.mappings_corrected["'>2mm' sieve class -> gravel_fraction (round 4)"] += 1
                return dict(e, variable="gravel_fraction", var_note=f"variable gravel_fraction: the heading {head[:40]!r} is everything coarser than 2 mm, "
                                                                    "the gravel fraction (mapping: grain_size_class_fraction)")
        return e

    def add_sieve_columns(self, t, clean):
        """After the base step (2026-10-24):
          a sieve-class column whose heading the extraction garbled on this page ('>>7455uumm ((%%))> 75' for '>45um (%)', Pumple 2016 p202)
            takes the heading its continuation prints in the same column (audit R4 literature_527/535/592);
          in a grain-size table that maps two or more of sand / silt / clay / gravel, an unmapped column whose heading names the remaining fraction
            in % is added (Grinter 2017 Table 5: 'Sand (%) (2mm-≥62.5um)' was the model's 'depth', audit R4 literature_577/620/630/645)."""
        super().add_sieve_columns(t, clean)
        cells, hr = t["cells"], clean["header_rows"]
        d = clean.get("depth") or {}
        copies = set(B.shadow_columns(t))
        data = [r for r in range(len(cells)) if (r + 1) not in set(hr)]

        def taken():
            return {e["col"] for e in clean["columns"]} | {c for c in (clean.get("id_col"), clean.get("feature_col"), clean.get("lat_col"),
                                                                       clean.get("lon_col"), d.get("top_col"), d.get("bottom_col"), d.get("value_col")) if c}

        def numeric(c):
            vals = [cells[r][c - 1] for r in data if C.ws(cells[r][c - 1])]
            return len(vals) >= 2 and sum(1 for v in vals if B._is_value_cell(v)) >= 0.6 * len(vals)
        if any(len(B._SIEVE.findall(e.get("header") or "")) == 1 for e in clean["columns"]):
            conts = [x for x in self.tj["tables"] if x.get("continues") == t["table_id"] and x.get("cells") and len(x["cells"][0]) == len(cells[0])]
            for c in range(1, len(cells[0]) + 1):
                head = B.heading_of(cells, hr, c)
                if c in taken() or c in copies or len(B._SIEVE.findall(head)) == 1 or not numeric(c):
                    continue
                for x in conts:
                    top = []
                    for row in x["cells"]:
                        if any(B._is_value_cell(v) for v in row):
                            break
                        top.append(row)
                    h2 = B.heading_of(top, list(range(1, len(top) + 1)), c)
                    if len(B._SIEVE.findall(h2)) == 1 and "%" in h2 and not B._FRACTION_WORD.search(h2):
                        clean["columns"].append({"col": c, "variable": "grain_size_class_fraction", "unit": "%", "header": h2, "basis": None,
                                                 "basis_quote": None, "basis_page": None, "method": None, "method_quote": None, "method_page": None,
                                                 "var_note": f"sieve-class column: heading {h2!r} as its continuation prints it on p{x.get('page')} "
                                                             f"(garbled on this page: {head[:40]!r}); added by the load step"})
                        self.ctx.mappings_corrected["sieve-class column with a garbled heading: the continuation's heading used (round 4)"] += 1
                        break
        mapped = {e["variable"] for e in clean["columns"]}
        if sum(1 for g in B.GRAIN if g in mapped) >= 2:
            for c in range(1, len(cells[0]) + 1):
                head = B.heading_of(cells, hr, c)
                words = {w.lower() for w in B._FRACTION_WORD.findall(head)}
                if len(words) != 1 or "%" not in head or c in taken() or c in copies or not numeric(c):
                    continue
                var = f"{next(iter(words))}_fraction"
                if var in mapped:
                    continue
                clean["columns"].append({"col": c, "variable": var, "unit": "%", "header": head, "basis": None, "basis_quote": None, "basis_page": None,
                                         "method": None, "method_quote": None, "method_page": None,
                                         "var_note": f"{var}: the heading {head[:50]!r} names it beside the mapped fractions; added by the load step"})
                mapped.add(var)
                self.ctx.mappings_corrected["grain fraction column beside mapped fractions added by its heading (round 4)"] += 1

    # ---- positions ----
    def resolve_positions(self, t, clean):
        """After the base step: a heading whose unit the extraction glued to the position words ('Altitude, ma.s.l.', Vasil'chuk 2019 Table 1;
        audit R4 literature_563) is read with the unit separated, also when it is the model's depth column the verifier refused."""
        specs = super().resolve_positions(t, clean)
        cells, hr = t["cells"], clean["header_rows"]
        data = [r for r in range(len(cells)) if (r + 1) not in set(hr)]
        busy = {e["col"] for e in clean["columns"]} | {c for c in (clean.get("id_col"), clean.get("feature_col"), clean.get("lat_col"),
                                                                   clean.get("lon_col")) if c}
        busy |= {c for s_ in specs for c in (s_["top_col"], s_["bottom_col"], s_["value_col"]) if c}
        comma = specs[0]["comma"] if specs else C.detect_comma_decimal([cells[r][c] for r in data for c in range(len(cells[0]))], self.meta.get("language"))
        for c in range(1, len(cells[0]) + 1):
            head = B.heading_of(cells, hr, c)
            if c in busy or not _R4_GLUED_UNIT.search(head):
                continue
            cl = B.classify_position_heading(_R4_GLUED_UNIT.sub(r"\1 ", head))
            if not cl or not cl[1] or any(s_["axis"] == cl[0] for s_ in specs):
                continue
            spec = {"axis": cl[0], "unit": cl[1], "top_col": None, "bottom_col": None, "value_col": c, "part": None, "tail": False, "how": "heading",
                    "heading": head, "note": f"position column found by its printed heading {head[:60]!r} (unit glued to the next word, read as "
                                             f"{cl[1]!r}; round 4)", "comma": comma}
            if self.readable(spec, cells, data, comma) >= 0.6:
                specs.append(spec)
                self.ctx.flags[f"position columns with a glued unit found by their heading: {cl[0]} (round 4)"] += 1
        specs.sort(key=lambda s: s["axis"] != "depth_below_surface")
        return specs

    def read_position(self, spec, row, comma):
        """The base reading, then a depth with an open end or an approximation word ('73-100+', '45+', 'about 51'; audit R4 literature_537)."""
        d = super().read_position(spec, row, comma)
        if d is not None or spec.get("label") or (spec.get("top_col") and spec.get("bottom_col")) or not spec.get("value_col"):
            return d
        txt = row[spec["value_col"] - 1]
        if spec.get("part"):
            txt = B.position_part(txt, *spec["part"])
        d = r4_open_depth(txt, comma)
        if d and d["top"] is not None and d["bottom"] is None:
            # a top without a bottom ('45+') only for a row with a label of its own and no linked dataset: the base names an unlabelled sample
            # and matches a linked one by its top-bottom interval
            _t, cl = self.__dict__.get("_r4_table") or (None, None)
            idc = (cl or {}).get("id_col")
            if self.__dict__.get("_r4_linked") or not idc or not C.ws(row[idc - 1]):
                return None
        return d

    def add_position(self, b, sid, occ, spec, d, zero):
        if d.get("r4_note"):
            spec = dict(spec, note="; ".join(x for x in (spec.get("note"), d["r4_note"]) if x))
            self.ctx.flags["depth with an open end read ('73-100+', '45+'; round 4)"] += 1
        return super().add_position(b, sid, occ, spec, d, zero)

    # the base build_table sets self._water_depth when the samples of a table stand at distinct places and their depth in metres exceeds 5 m;
    # the property vetoes it when the depths are sample intervals: a water depth is never printed as an interval (audit R4 literature_502/511/
    # 524/612/628: Subedi 2017 Appendix E, 66 borehole samples placed by their labels, every interval dropped as a 'water depth')
    @property
    def _water_depth(self):
        return self.__dict__.get("_r4_water_depth", False)

    @_water_depth.setter
    def _water_depth(self, value):
        t, clean = self.__dict__.get("_r4_table") or (None, None)
        if value and t is not None and clean.get("positions"):
            prim = clean["positions"][0]
            cells, hr = t["cells"], set(clean["header_rows"])
            reads = [self.read_position(prim, cells[r], prim.get("comma", False)) for r in range(len(cells)) if (r + 1) not in hr]
            reads = [x for x in reads if x]
            if reads and sum(1 for x in reads if x.get("top") is not None and x.get("bottom") is not None) >= 0.6 * len(reads):
                value = False
                self.ctx.flags["depths in metres at distinct places are sample intervals, not water depths: positions kept (round 4)"] += 1
        self.__dict__["_r4_water_depth"] = value

    # ---- features ----
    def post_validate(self, t, clean):
        """After the base step: an id column that holds a profile index on the first row of each profile and the words of the soil name on the
        rows below ('R−4-M−10' / 'Histic' / 'Spodic' / 'Cryosol', Lupachev 2025 Table 2; audit R4 literature_547/570) is no sample id: the
        index names the profile of the rows below it (a section, read in build_table) and the samples are labelled by profile and depth."""
        super().post_validate(t, clean)
        idc = clean.get("id_col")
        if clean.get("table_type") != "sample_data" or not idc or (clean.get("override") or {}).get("id_col"):
            return
        cells, hr = t["cells"], set(clean["header_rows"])
        meas = [e["col"] for e in clean["columns"]]
        below = [r for r in range(max(hr) if hr else 0, len(cells)) if (r + 1) not in hr]       # the rows under the headings only
        rows_ = [r for r in below if C.ws(cells[r][idc - 1])]
        vals = [C.ws(cells[r][idc - 1]) for r in rows_]
        codes = [v for v in vals if re.fullmatch(r"[^\W_][\w./\-−–]*\d[\w./\-−–]*", v)]      # 'R−4-M−10', 'BTG−23−08': one token
        words = [v for v in vals if re.fullmatch(r"[^\W\d_]+", v)]
        if len(set(codes)) < 2 or not words or len(codes) + len(words) != len(vals):
            return
        valued = [r for r in below if any(B._is_value_cell(cells[r][c - 1]) for c in meas)]
        if not valued or sum(1 for r in valued if re.search(r"\d", C.ws(cells[r][idc - 1]))) >= 0.5 * len(valued):
            return
        clean["r4_profile_col"], clean["id_col"] = idc, None
        clean["fill_down_cols"] = [c for c in clean["fill_down_cols"] if c != idc]
        self.ctx.mappings_corrected["id column holds profile indexes and wrapped profile names: profiles are the features (round 4)"] += 1

    def guard_feature(self, t, clean):
        """The base swap of an id column that is a distance (Grinter 2017 Table 5: 'Horizontal Distance (cm)' as the label, 'Sample ID' as the
        feature) counted the 'average:' and the ice-wedge title rows and missed its 90 % (audit R4 literature_577/620/630/645): the rows are
        the rows with values that are no aggregate."""
        fc, idc, ovr = clean.get("feature_col"), clean.get("id_col"), clean.get("override") or {}
        if fc and idc and fc != idc and not ovr.get("feature_col") and not ovr.get("id_col"):
            from extract_tables_llm import AGGREGATE_LABELS
            cells, hr = t["cells"], set(clean["header_rows"])
            id_head, f_head = B.heading_of(cells, clean["header_rows"], idc), B.heading_of(cells, clean["header_rows"], fc)
            meas = [e["col"] for e in clean["columns"]]
            rows_ = [row for i, row in enumerate(cells) if (i + 1) not in hr and any(B._is_value_cell(row[c - 1]) for c in meas)
                     and not any(AGGREGATE_LABELS.match(C.ws(x).rstrip(":")) for x in row if C.ws(x))]
            fvals = [C.ws(r[fc - 1]) for r in rows_]
            if (re.search(r"(?i)distance|depth|height|elevation|altitude", id_head) and self._ID_HEAD.search(f_head) and rows_
                    and sum(1 for v in fvals if v) >= 0.9 * len(rows_) and len(set(v for v in fvals if v)) >= 0.9 * len(rows_)):
                clean["id_col"], clean["feature_col"] = fc, None
                clean["fill_down_cols"] = [c for c in clean["fill_down_cols"] if c != fc]
                self.ctx.mappings_corrected["id column was a distance or depth, the 'feature' column the sample ids: swapped (round 4: aggregate rows ignored)"] += 1
                return
        super().guard_feature(t, clean)

    def apply_review(self, v, loc, flabel, pattern=None):
        """A place of the coordinate review that is named after a value of the table's attribute column (an ice type: Malone 2013 Appendix A
        'Reticulate ice, interspersed with silt'; audit R4 literature_580/588) takes the block header its evidence quotes ('header 'CHARAS''),
        else the stored site name."""
        out = super().apply_review(v, loc, flabel, pattern)
        t, clean = self.__dict__.get("_r4_table") or (None, None)
        ac = (clean or {}).get("feature_col_attribute")
        if out and ac:
            vals = {C.squash(r[ac - 1]) for r in t["cells"] if C.ws(r[ac - 1])}
            if C.squash(out.get("site_name") or "") in vals:
                m = re.search(r"header '([^']{2,60})'", v.get("evidence") or "")
                name = m.group(1) if m else v.get("site_name_as_stored")
                if name:
                    self.ctx.flags["review place named after an attribute value (ice type ...): the block header of its evidence used (round 4)"] += 1
                    out = dict(out, site_name=name)
        return out

    # ---- one table ----
    def build_table(self, t, clean, linked):
        """The base build with the round-4 preparation of the table (row sections, ditto material texts, rows repeated from another table)."""
        self._r4_table, self._r4_linked = (t, clean), bool(linked is not None and linked.sources)
        self._r4_prep = self._r4_prepare(t, clean)
        try:
            return super().build_table(t, clean, linked)
        finally:
            self._r4_remember(t, clean)
            self._r4_table, self._r4_prep = None, None

    def _r4_prepare(self, t, clean):
        cells, hr = t["cells"], set(clean["header_rows"])
        data = [r for r in range(len(cells)) if (r + 1) not in hr]
        meas = {e["col"] - 1 for e in clean["columns"]}
        prep = {"sections": {}, "material_text": {}, "repeats": {},
                "comma": C.detect_comma_decimal([cells[r][c] for r in data for c in range(len(cells[0]))], self.meta.get("language")),
                "horizon_cols": [c - 1 for c in range(1, min(3, len(cells[0])) + 1) if re.search(r"(?i)horizon", B.heading_of(cells, clean["header_rows"], c))]}
        # (1) a borehole name in front of the first depth of its rows (GSC 85-11 Table 3.2 'ER 83-1 65-73' ... 'ER 83-2 70-80'; audit R4
        #     literature_513): two or more such names in the depth column name the boreholes of the rows below them; the last one carries
        #     to the continuation of the table on the next page
        prim = next((s_ for s_ in clean.get("positions") or [] if s_["axis"].startswith("depth") and s_.get("value_col")), None)
        if prim is not None:
            key = self.printed_label(t)
            labs = {r: _R4_DEPTH_PREFIX.match(C.ws(cells[r][prim["value_col"] - 1])) for r in data}
            labs = {r: f"{m.group('lab')} ({key})" if key else m.group("lab") for r, m in labs.items() if m}   # 'ER 83-1 (Table 3.2)'
            carry = self.__dict__.setdefault("_r4_carry", {})
            page0, cur = carry.get(key, (None, None)) if key else (None, None)
            if not (t.get("continues") or (page0 and t.get("page") == page0 + 1)):
                cur = None                                              # only the table's continuation on the next page inherits the last name
            if len(set(labs.values())) >= 2 or cur:
                for r in data:
                    cell = C.ws(cells[r][prim["value_col"] - 1])
                    if r in labs:
                        cur = labs[r]
                    elif cell and (not re.match(r"\(?\d", cell) or re.match(r"\d+(?:[.,]\d+)?\s+\d", cell)):
                        cur = None                                      # another kind of row ('1588 109.94-111.10': a core sample after the pits)
                    if cur:
                        prep["sections"][r] = cur
                if key:
                    carry[key] = (t.get("page"), cur)
                self.ctx.flags["borehole names printed before the first depth of their rows: one feature each (round 4)"] += 1
        # (2) profile indexes of an id column that also holds the wrapped profile names (post_validate: r4_profile_col)
        pc = clean.get("r4_profile_col")
        if pc:
            cur = None
            for r in data:
                v = C.ws(cells[r][pc - 1])
                if re.search(r"\d", v):
                    cur = v
                if cur:
                    prep["sections"][r] = cur
        # (3) ditto marks in the material cells: the whole material text of the sample above (its wrapped lines included), not the last cell of
        #     the column ('banded ice & 10-15% sediment' printed over two lines, then '"' on the rows below; GSC 85-11 Table 2.4, literature_544)
        roles = meas | {c - 1 for c in (clean.get("id_col"), clean.get("feature_col"), clean.get("lat_col"), clean.get("lon_col")) if c}
        roles |= {c - 1 for s_ in clean.get("positions") or [] for c in (s_["top_col"], s_["bottom_col"], s_["value_col"]) if c}
        text_cols = [c for c in range(len(cells[0])) if c not in roles]
        ditto_cols = {c for c in text_cols if any(_R4_DITTO.match(cells[r][c] or "") for r in data)}

        def ditto_of(c, x):
            """(is a ditto mark, text printed after it): '"', '\' "', '"...', '" (brecciated)'; 'n', 'u', '11' (OCR of '"') in a column with dittos."""
            m = _R4_DITTO_LEAD.match(x)
            if m:
                return True, m.group(1)
            # (R7 2026-10-29, fixcheck_000-003, GSC 85-11 Table 2.5) also 'If', 'II', 'n-' (B._DITTO_OCR)
            return (bool(B._DITTO_OCR.match(x)) and c in ditto_cols) or bool(_R4_DITTO.match(x)), ""
        idc = clean.get("id_col")
        last = None
        for r in data:
            row = cells[r]
            sample_row = any(B._is_value_cell(row[c]) for c in meas) or bool(idc and C.ws(row[idc - 1]))
            txt = [(c, C.ws(row[c])) for c in text_cols if C.ws(row[c])]
            dit = [ditto_of(c, x) for c, x in txt]
            if not sample_row:
                if last and txt and not any(d for d, _ in dit):         # a wrapped line of the sample above ('10-15% sediment')
                    last = " ".join(dict.fromkeys(last.split(" ") + " ".join(x for _, x in txt).split(" ")))
                continue
            if any(d for d, _ in dit):
                if last:
                    tail = " ".join(s for d, s in dit if d and s) + " " + " ".join(x for (c, x), (d, _) in zip(txt, dit) if not d)
                    prep["material_text"][r] = (last + " " + tail.strip()).strip()
                    self.ctx.flags["ditto marks in the material cells: the material text of the sample above (round 4)"] += 1
            elif txt:
                last = " ".join(x for _, x in txt)
        # (4) rows repeated from an earlier table of the document: same label and the same printed value in every variable both tables have
        #     (Vasil'chuk 1997 Table 2 'The youngest ... 14C dates' repeats rows of Table 1; audit R4 literature_596)
        seen = self.__dict__.get("_r4_seen") or {}
        if idc and seen:
            for r in data:
                lab = self._r4_key(cells[r][idc - 1])
                if not lab or lab not in seen:
                    continue
                mine = {e["variable"]: self._r4_key(cells[r][e["col"] - 1]) for e in clean["columns"] if B._is_value_cell(cells[r][e["col"] - 1])}
                for tid, vals in seen[lab]:
                    # every value of the row is printed in the other table: a row with a variable of its own (tritium beside repeated
                    # isotopes) is loaded, so that nothing is lost
                    if tid != t["table_id"] and mine and all(k in vals and mine[k] == vals[k] for k in mine):
                        prep["repeats"][r] = tid
                        break
        return prep

    @staticmethod
    def _r4_key(cell):
        """Comparison form of a label or value: white space and dash variants removed, case folded; a label needs a letter and a digit and four
        characters ('GIN-4588'), so that row numbers ('15') of two tables never meet."""
        return re.sub(r"\s+", "", B._DASHES_ALL.sub("-", C.ws(cell))).casefold()

    def _r4_remember(self, t, clean):
        idc = clean.get("id_col")
        if not idc:
            return
        seen = self.__dict__.setdefault("_r4_seen", {})
        hr = set(clean["header_rows"])
        for r, row in enumerate(t["cells"]):
            lab = self._r4_key(row[idc - 1]) if (r + 1) not in hr else ""
            if len(lab) >= 4 and re.search(r"[^\W\d_]", lab) and re.search(r"\d", lab):
                vals = {e["variable"]: self._r4_key(row[e["col"] - 1]) for e in clean["columns"] if B._is_value_cell(row[e["col"] - 1])}
                if vals:
                    seen.setdefault(lab, []).append((t["table_id"], vals))

    def split_merged_cells(self, t, entry, vcols, r, modal=None):
        """Called by the base build for every row before it is used: the round-4 row preparation is applied here (a section = the feature of
        the row; a repeated row is not loaded again) and the row index is kept for the material rule."""
        prep = self.__dict__.get("_r4_prep") or {}
        if r in prep.get("repeats", {}):
            self.ctx.rows_skipped["row repeats a row of an earlier table of the document (same label and values; round 4)"] += 1
            return False
        if r in prep.get("sections", {}):
            entry["section"] = prep["sections"][r]
        for c in prep.get("horizon_cols", []):
            # the soil horizon 'sd' (spodic) in one of the first cells made the base take the row for a standard-deviation row (Lupachev 2025
            # Table 2: every 'sd' horizon lost); the working copy of the cell is bracketed, the occurrence keeps the printed cell
            if re.fullmatch(r"sd(?:\s*\(\d+\))?", C.ws(entry["cells"][c])):
                entry["cells"][c] = f"({C.ws(entry['cells'][c])})"
                self.ctx.flags["soil horizon 'sd' in a horizon column is no standard-deviation row (round 4)"] += 1
        entry["r4_row"] = r
        return super().split_merged_cells(t, entry, vcols, r, modal)

    # ---- material ----
    def material_and_scope(self, t, clean, row, cols):
        """The base rule (a person's row rule, scope, water and ice cells), with the ditto material of the row resolved; then the row's own
        evidence (2026-10-24, audit R4 C11) for a sediment, organic or bulk-core default that came from a caption or the mapping:
          a cell that says pure ice ('ICE', Pumple 2016 p196) or a volumetric ice content of 90 % or more (our vocabulary: MAT_ICE = ice with
            <= 10 % admixtures by volume) -> MAT_ICE;
          the row's organic carbon (TOC, OC, Corg in %, mg/g or g/kg) >= ORG_OC_PCT -> MAT_ORG, below -> MAT_SED (the vocabulary's cut,
            17 % since 2026-11-04); a total carbon below the cut proves a mineral sample too (Pumple Appendix E '% C');
          without a carbon value: the row's words (peat, organic, moss / silt, sand, clay, gravel, till, diamicton, loam), one kind only."""
        r = row.get("r4_row")
        extra = ((self.__dict__.get("_r4_prep") or {}).get("material_text") or {}).get(r)
        if extra:
            row = dict(row, cells=list(row["cells"]) + [extra])
        mat, note, scope = super().material_and_scope(t, clean, row, cols)
        if (row.get("rule") or {}).get("material") or (scope and scope.startswith("water")) or mat not in ("MAT_SED", "MAT_ORG", "MAT_CORE"):
            return mat, note, scope
        new, why = self._r4_row_material(t, clean, row, cols, mat)
        if new and new != mat:
            self.ctx.flags[f"material from the row's own evidence: {mat} -> {new} (round 4)"] += 1
            return new, f"material {new}: {why} (mapping or default: {mat})", scope
        return mat, note, scope

    def _r4_row_material(self, t, clean, row, cols, mat):
        cells, hr = t["cells"], clean["header_rows"]
        comma = ((self.__dict__.get("_r4_prep") or {}).get("comma")) or False        # '3,934' is 3.934 in a table with decimal commas
        meas = {e["col"] - 1 for e in cols}
        texts = [C.ws(x) for i, x in enumerate(row["cells"]) if i not in meas and C.ws(x) and not B._is_value_cell(x)]
        hit = next((x for x in texts if _R4_ICE_CELL.match(x)), None)
        if hit:
            return "MAT_ICE", f"the row says {hit!r}"
        for e in cols:
            if e["final"] in ("ice_content_volumetric", "visible_ice_content"):
                n = C.norm_number(row["raw"][e["col"] - 1], comma_decimal=comma)
                try:
                    v = float(n["text"]) if n["kind"] == "value" else None
                except (TypeError, ValueError):
                    v = None
                if v is not None and 90.0 <= v <= 100.0:
                    return "MAT_ICE", f"{e['header'][:30]!r} {v:g} % (ice with at most 10 % admixtures by volume)"
        if mat == "MAT_CORE":
            return None, None
        for c in range(1, len(cells[0]) + 1):
            head = B.heading_of(cells, hr, c)
            oc, tc = bool(_R4_OC_HEAD.match(head)), bool(_R4_TC_HEAD.match(head))
            if not (oc or tc):
                continue
            f = next((fac for rx, fac in _R4_OC_UNIT if rx.search(head)), None)
            n = C.norm_number(row["raw"][c - 1], comma_decimal=comma)
            try:
                v = float(n["text"]) if n["kind"] == "value" else None
            except (TypeError, ValueError):
                v = None
            if f is None or v is None:
                continue
            pct = v * f
            if oc:
                return ("MAT_ORG" if pct >= ORG_OC_PCT else "MAT_SED"), f"organic carbon of the row {pct:g} % ({head[:30]!r}; the cut is {ORG_OC_PCT:g} % OC, {CUT_REF})"
            if pct < ORG_OC_PCT:
                return "MAT_SED", f"total carbon of the row {pct:g} % < {ORG_OC_PCT:g} %: mineral ({head[:30]!r})"
        blob = _R4_NO_ORG.sub(" ", " ".join(texts + ([row["section"]] if row.get("section") else [])))
        org, mn = bool(_R4_ORG_WORDS.search(blob)), bool(_R4_MIN_WORDS.search(blob))
        if org != mn:
            w = (_R4_ORG_WORDS if org else _R4_MIN_WORDS).search(blob).group(0)
            return ("MAT_ORG" if org else "MAT_SED"), f"the row says {w!r}"
        if org or mn:
            return None, None
        # no words in the row: the description of the place its label names, in the site table of the document (Tam 2009 Table 7 '8C4 137' ->
        # Table 5 '8C4': 'beach ridge dominated by gravelly and sandy soils. No presence of organic matter'; audit R4 literature_558/561/581/
        # 582/618). 'Presence of organic matter (fine roots)' in a mineral soil is no organic material: only peat, humus, moss, an organic
        # soil or layer count as organic there
        lab = C.ws(row["cells"][clean["id_col"] - 1]) if clean.get("id_col") else ""
        p = self.point_of_label(lab) if lab else None
        name = (p or {}).get("name") or (lab.split(" ")[0] if lab else "")       # '8C4 137' -> the site '8C4'
        if not (re.search(r"[^\W\d_]", name) and re.search(r"\d", name)):
            return None, None
        x = desc = None
        for x0 in ([self.by_id.get(p.get("table_id"))] if p and p.get("table_id") else []) + list(self.tj["tables"]):
            if x0 is None or x0["table_id"] == t["table_id"]:
                continue
            hit = next((rw for rw in x0.get("cells") or [] if name in (C.ws(v) for v in rw)), None)
            d0 = max((C.ws(v) for v in hit or []), key=len, default="")
            if len(d0) >= 40:
                x, desc = x0, d0
                break
        if x is None:
            return None, None
        d2 = _R4_NO_ORG.sub(" ", desc)
        org, mn = bool(_R4_ORG_STRONG.search(d2)), bool(_R4_MIN_WORDS.search(d2))
        if org != mn:
            w = (_R4_ORG_STRONG if org else _R4_MIN_WORDS).search(d2).group(0)
            return ("MAT_ORG" if org else "MAT_SED"), (f"the description of {name!r} ({self.printed_label(x) or 'p' + str(x.get('page'))}) "
                                                       f"says {w!r}: {desc[:120]!r}")
        return None, None

    # ---- values ----
    def add_measurement(self, b, t, r, e, var, pv, unc, notes, sid, occ, loc_row):
        """The base measurement, with three round-4 repairs (2026-10-24):
          F14C columns: in a column headed '14C age or F14C' a value with an uncertainty of 5 or more is a conventional 14C age; a value above 2
            under an F14C heading is percent modern carbon (pMC / 100 = F14C, value_norm divided, flagged); the 14C of plant macrofossils
            ('Sphagnum stems') is f14c, not f14c_toc (audit R4 literature_565/595/624/641, Halaś 2025 Table 1);
          a per-mil sign that the OCR or the PDF text layer garbled ('!..oo SMOW', '%(cid:24)') on a delta variable normalises to its per-mil
            unit (audit R4 literature_539/544/622, GSC Paper 85-11 Table 2.4, Semenov 2020 Table 3);
          cells a person listed as printed grey or in italics with the meaning the document gives (override 'cell_marks', audit R4
            literature_603/644)."""
        fix, notes = None, list(notes)
        if var in ("f14c", "f14c_toc") and pv.get("value_num") is not None:
            var, fix = self._r4_f14c(t, r, e, var, pv, unc, notes)
        n0 = len(b.d.get("measurement", []))
        super().add_measurement(b, t, r, e, var, pv, unc, notes, sid, occ, loc_row)
        ms = b.d.get("measurement", [])
        if len(ms) > n0:
            self._r4_after_measurement(ms[-1], t, r, e, var, fix)

    def _r4_f14c(self, t, r, e, var, pv, unc, notes):
        head = C.ws(e.get("header") or "")
        try:
            u = float(unc) if unc not in (None, "") else None
        except ValueError:
            u = None
        mixed = re.search(r"(?i)14\s*C\s*age\b.*\bF\s*14\s*C|F\s*14\s*C\b.*\b14\s*C\s*age", head)
        if mixed and u is not None and u >= 5.0:
            notes.append(f"the column {head[:40]!r} holds 14C ages and F14C values: '{pv['value_as_given']}' (uncertainty {u:g}) is a conventional 14C age")
            self.ctx.mappings_corrected["14C age in a column of 14C ages or F14C values: radiocarbon_age (round 4)"] += 1
            return "radiocarbon_age", "age"
        fix = "pmc" if r4_pmc(pv["value_num"], u) else None
        if fix and re.search(r"(?i)pm\s*c|%\s*modern|percent\s+modern", (e.get("unit") or "") + " " + head):
            fix = "pmc_printed"                                         # the unit says pMC: no error in the source, only the scale
        if var == "f14c_toc":
            _t, clean = self.__dict__.get("_r4_table") or (t, None)
            hr = (clean or {}).get("header_rows") or []
            row = t["cells"][r]
            for c in range(1, len(row) + 1):
                if c == e["col"] or not re.search(r"(?i)material|dated", B.heading_of(t["cells"], hr, c)):
                    continue
                m = _R4_MACROFOSSIL.search(C.ws(row[c - 1]))
                if m:
                    notes.append(f"variable f14c: the dated material is {C.ws(row[c - 1])!r} (plant macrofossils), not TOC (mapping: f14c_toc)")
                    self.ctx.mappings_corrected["f14c_toc of plant macrofossils -> f14c (round 4)"] += 1
                    var = "f14c"
                    break
        return var, fix

    def _r4_after_measurement(self, m, t, r, e, var, fix):
        ctx = self.ctx
        unit = m.get("unit_as_given") or ""
        bits = []
        if fix in ("pmc", "pmc_printed"):
            m["unit_norm"], m["normalisation"] = "dimensionless", (("x0.01: printed under an F14C heading, but a value above 2 is percent modern "
                                                                     "carbon (pMC / 100 = F14C)") if fix == "pmc" else "x0.01: pMC / 100 = F14C")
            for a, z in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
                m[z] = float(f"{m[a] / 100.0:.12g}") if m.get(a) is not None else None
        if fix == "pmc":
            if m.get("uncertainty") is not None:
                bits.append(f"[pmc_scale] printed {m['value_as_given']!r} under {C.ws(e.get('header'))[:30]!r}: the magnitude is pMC; F14C = value / 100 "
                            f"(uncertainty {m['uncertainty']:g} pMC = {m['uncertainty'] / 100:g} F14C, kept as printed)")
            else:
                bits.append(f"[pmc_scale] printed {m['value_as_given']!r} under {C.ws(e.get('header'))[:30]!r}: the magnitude is pMC; F14C = value / 100")
            ctx.flags["F14C printed as percent modern carbon: value_norm = value / 100, flagged (round 4)"] += 1
        elif fix == "age":
            m["unit_as_given"] = None
            m["unit_norm"], m["normalisation"] = "yr_BP", "identity: a conventional 14C age is in 14C yr BP (the heading prints no unit for it)"
            for a, z in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
                m[z] = m.get(a)
        elif m.get("unit_norm") is None and var in self._R4_DELTA and unit and (B.DocBuilder._PERMIL.search(unit) or re.search(r"%\s*\(cid:\d+\)", unit)):
            want = self.canon.get(var) or ""
            named = "VSMOW" if re.search(r"(?i)smow", unit) else ("VPDB" if re.search(r"(?i)pdb", unit) else None)
            scale = {"permil_VSMOW": "VSMOW", "permil_VPDB": "VPDB"}.get(want)
            if want.startswith("permil") and (named is None or named == scale):
                m["unit_norm"] = want
                m["normalisation"] = (f"identity: {unit!r} is the per-mil sign as the OCR or the PDF text layer prints it"
                                      + (f" ({named} printed)" if named else f" ({scale} by the convention for {var})" if scale else ""))
                for a, z in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
                    m[z] = m.get(a)
                ctx.flags["per-mil sign garbled by the OCR or the text layer: normalised (round 4)"] += 1
        mark = self._r4_cell_mark(t, r, e["col"])
        if mark is not None:
            meaning, why = mark
            if meaning == "below_lod":
                m["censoring"] = "not_detected"
                bits.append(f"[source_mark] {why}: below the detection limit; the printed number is kept, the value is censored")
            else:
                bits.append(f"[source_mark] {why}")
            ctx.flags[f"cells marked by type style in the source: {meaning} (round 4)"] += 1
        if fix in ("pmc", "pmc_printed") and m.get("qc_note"):          # the base range test read the pMC number as F14C
            m["qc_note"] = " | ".join(x for x in m["qc_note"].split(" | ") if not x.startswith("[range]")) or None
            if fix == "pmc_printed" and "[" not in (m["qc_note"] or ""):
                m["qc_flag"] = "unchecked"
        if bits:
            if m["qc_flag"] != "questionable":
                ctx.qa_flagged_n += 1
            m["qc_flag"] = "questionable"
            m["qc_note"] = " | ".join([x for x in (m.get("qc_note"),) if x] + bits)[:900]

    def _r4_cell_mark(self, t, r, col):
        """(meaning, explanation) for a cell a person listed in the override 'cell_marks': [{'mark': 'grey' | 'italic', 'meaning': 'below_lod' |
        'below_reliability' | 'contradicts_legend', 'quote': the legend as printed, 'page': n, 'cells': [[row label, column or '*'], ...]}]; the
        row is the one with a cell equal to the label, the column a grid column (1-based), '*' every column. The quote must be in the document."""
        ovr = (self.__dict__.get("_r4_table") or (None, {}))[1]
        ovr = (ovr or {}).get("override") or {}
        row = [C.ws(x) for x in t["cells"][r]]
        for z in ovr.get("cell_marks") or []:
            for lab, c in z.get("cells") or []:
                if C.ws(lab) in row and (c == "*" or B._col(c) == col):
                    if z.get("quote") and not self.idx.has_quote(str(z["quote"]), z.get("page"))[0]:
                        self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: cell_marks quote not found in the document: not applied")
                        return None
                    return z.get("meaning") or "marked", (f"printed {z.get('mark') or 'marked'} in the source; legend (p{z.get('page') or '?'}): "
                                                          f"{C.ws(z.get('quote') or '')[:120]!r}" + (f" - {C.ws(z['why'])[:160]}" if z.get("why") else ""))
        return None


# ================================================================================================================
# round-5 repairs of the loader (audit round 5,  'Literature', 2026-10-27)
#   DocBuilderR5 is DocBuilderR4 with the faults of the round-5 verification repaired; cmd_build uses it. As in round 4, every rule reads the
#   stored cells and mapping; per-source facts (a basis, a unit, an age model) come from extract_mapping_overrides.json with their quote.
# ================================================================================================================
# override fields read by the round-5 builder itself:
#   derived_cols   [{head | col, variable (optional new code), why, quote, page, dated_in [table ids], dated_id_head, dated_value_head}]: values
#                  computed by the source (an age-depth model, a formula); a row whose label and value are printed in a table of dated samples
#                  (dated_in) keeps its variable and is not derived
#   fraction_cols  [{head | col, why}]: a % column that prints fractions of 1 (value_norm x100, flagged)
#   depth_reference {text, quote, page}: what the depths of the table count from (position.reference)
#   subsample_cols {no, from, to, run_from, run_to}: a sub-sample number and its own from/to columns beside the core-run columns
#   hemisphere     {lat: 'S' | lon: 'W', quote, page}: a coordinates table that prints no hemisphere (the quote states it)
#   row_vars       [{head | col, label_rx, variable, unit (optional), why}]: another variable for the rows whose label matches (a lake core
#                  among exposure samples); derived_cols also takes a label_rx
B.OVERRIDE_EXTRA.update({"derived_cols", "fraction_cols", "depth_reference", "subsample_cols", "hemisphere", "row_vars"})
# an ice-content heading of the AWI report tables: 'ice abs.' (absolute = per wet mass) and 'ice grav.' (gravimetric = per dry mass)
_R5_ICE_ABS = re.compile(r"(?i)\bice\s*abs\b|\babs(?:olute)?\.?\s+ice\b")
_R5_ICE_GRAV = re.compile(r"(?i)\bice\s*grav\b|\bgrav(?:imetric)?\.?\s+ice\b")
# a heading that is only a '±' (with at most a sigma or a unit word): the uncertainty of the value column to its left
_R5_PM = re.compile(r"(?i)^\s*(?:±|Â±|\+\s*/?\s*-)\s*(?:\(?\s*(?:[12]\s*[σs](?:igma)?|a|yrs?|years?)\s*\)?)?\s*$")
_R5_AGES = ("radiocarbon_age", "calibrated_age", "osl_age", "irsl_age")
# the cell of a 'Material' column that names the sample: ground ice, picked macro-remains, a bulk frozen sample (Mahony 2015 Appendices A, D)
_R5_MAT_HEAD = re.compile(r"(?i)^\s*(?:dated\s+)?material\b|^\s*lithology\b")
_R5_ICE_WORDS = re.compile(r"(?i)^\s*(?:segregat\w*|texture|pore|massive|pure|buried|wedge|vein|clear)?\s*ice(?:[\s-]?(?:wedges?|lens\w*|veins?|body))?\s*$|"
                           r"^\s*ice[\s-]?wedges?\s*$")
_R5_REMAINS = re.compile(r"(?i)^\s*(?:shrub\s+)?(?:wood(?:\s+bits)?|twigs?|grass(?:es)?|leaves|leaf|needles?|seeds?|plant\s+macros?|plant\s+macrofossils?|"
                         r"macrofossils?|fecal\s+pellets|faecal\s+pellets|arctic\s+ground\s+squirrel\s+nest|agsn|bones?|charcoal|insects?)\s*$")
_R5_BULK = re.compile(r"(?i)^\s*(?:hand|core|bulk)\s+sample\s*$")
# a heading whose characters are two headings interleaved by the PDF text layer: '( m S g O /4L )' = 'SO4' + '(mg/L)' (Malone 2013)
_R5_UNITS_INTERLEAVED = ("(mg/L)", "(µg/L)", "(ug/L)", "(ppm)", "(ppb)", "(%)")
_R5_ION = re.compile(r"^(?:SO4|NO3|NO2|PO4|NH4|HCO3|CO3|Cl|F|Br|Ca|Mg|Na|K|Fe|Mn|Al|Si|Sr|Ba|Zn|As|S|DOC|DIC|TOC)$")


def r5_deinterleave(head):
    """(name, unit) when a heading is a short name and a bracketed unit whose characters the text layer interleaved ('( m S g O /4L )' ->
    ('SO4', '(mg/L)')); None otherwise. The unit's characters are taken in order, the rest must be an ion or element name."""
    s = re.sub(r"\s+", "", head or "")
    if not s or len(s) > 16:
        return None
    for u in _R5_UNITS_INTERLEAVED:
        i, rest = 0, []
        for ch in s:
            if i < len(u) and ch == u[i]:
                i += 1
            else:
                rest.append(ch)
        name = "".join(rest)
        if i == len(u) and _R5_ION.match(name) and not s.startswith(name):
            return name, u.strip("()")
    return None


def r5_label_deinterleave(cell):
    """A sample label whose characters the text layer interleaved with a bracketed word of the rows around it ('BH1(b2oBt‐)3 85' = 'BH12B-385'
    + '(bot)'): the decoded label, else None. Only labels of the form letters + digits [+ letter] - digits are accepted."""
    s = re.sub(r"\s+", "", C.ws(cell))
    if "(" not in s or ")" not in s or s.startswith("("):
        return None
    for word in ("(bot)", "(top)", "(mid)"):
        i, rest = 0, []
        for ch in s:
            if i < len(word) and ch.lower() == word[i]:
                i += 1
            else:
                rest.append(ch)
        lab = B._DASHES_ALL.sub("-", "".join(rest))
        if i == len(word) and re.fullmatch(r"[A-Z]{1,4}\d+[A-Z]?-\d+", lab) and not re.search(re.escape(word), s, re.I):
            return lab
    return None


def r5_age_unit_word(unit):
    """The time unit of an age column's unit ('a BP' -> 'a', '14C yrs BP' -> 'yrs', 'cal yr BP' -> 'yr'): the unit of its '±'. None if none."""
    m = re.search(r"(?i)(?<![A-Za-z])(ka|kyr|a|yrs?|years?)(?![A-Za-z])", unit or "")
    return m.group(1) if m else None


class DocBuilderR5(DocBuilderR4):
    """DocBuilderR4 with the round-5 repairs (verification): spanning profile headings and stacked rows are no samples; ice 'abs.' and
    'grav.' get their basis from their own arithmetic; a '±' belongs to the value column to its left; ages of an age model or a formula are
    derived; the row's 'Material' cell names ice, macro-remains and bulk samples; spanning units reach every column under the span; garbled
    interleaved headings are read; sub-sample numbers and depth references of core logs are kept."""

    # ---- mappings ----
    def collect_mappings(self, vocab):
        """A table the model did not map (no answer, or an unreadable one) is built from a person's complete mapping in the overrides (table_type
        and columns given): Mahony 2015 Appendix D p199 grid 2, p206 grid 2 had no mapping, so Lower/Upper Hunker and part of Lucky Lady II were
        never loaded (R5, batches 3/8/15/20)."""
        from extract_tables_llm import mapping_key
        recs = dict(self.recs)
        for t in self.tj["tables"]:
            ovr = self.override_for(t) or {}
            key = mapping_key(self.doc_id, t)
            rec = recs.get(key)
            if ovr.get("table_type") and isinstance(ovr.get("columns"), list) and (rec is None or not isinstance(rec.get("mapping"), dict)):
                recs[key] = {"key": key, "mapping": {}, "verify": None}
                self.ctx.mappings_corrected["table without a model mapping built from a person's complete mapping (round 5)"] += 1
        self.recs = recs
        super().collect_mappings(vocab)

    def apply_verdicts(self, rec, clean, t, void=False):
        """A column of a person's complete mapping (override 'columns') that the validator refused because under 60 % of its cells are numbers
        is kept when its heading is the one the person names and at least a third of its cells are numbers: the words are the source's own
        ('mixing btwn units', 'unclear', 'non-finite' in Mahony 2015 Appendix D 'Age of waters'; R5 literature_531/643). The words stay unloaded."""
        ovr = self.override_for(t) or {}
        if clean.get("table_type") == "sample_data" and isinstance(ovr.get("columns"), list):
            have = {e["col"] for e in clean["columns"]}
            copies = B.shadow_columns(t)                 # a merged-cell copy of a column already mapped is that column
            have |= set(copies) | {c for c, f in copies.items() if f in have}
            cells, hr = t["cells"], clean.get("header_rows") or []
            data = [r for r in range(len(cells)) if (r + 1) not in set(hr)]
            for oc in ovr["columns"]:
                c = B._col(oc.get("col"))
                if not c or c in have or not oc.get("variable") or C.squash(oc.get("header") or "") != C.squash(B.heading_of(cells, hr, c)):
                    continue
                vals = [cells[r][c - 1] for r in data if C.ws(cells[r][c - 1]) and C.ws(cells[r][c - 1]) not in ("-", "–")]
                share = sum(1 for v in vals if B._is_value_cell(v)) / len(vals) if vals else 0
                if share < 1 / 3:
                    continue
                unit = oc.get("unit") if oc.get("unit") and C.squash(oc["unit"]) in C.squash(oc.get("header") or "") else None
                clean["columns"].append({"col": c, "variable": oc["variable"], "unit": unit, "header": B.heading_of(cells, hr, c), "basis": None, "basis_quote": None,
                                         "basis_page": None, "method": None, "method_quote": None, "method_page": None,
                                         "var_note": f"column of a person's mapping kept although {share:.0%} of its cells are numbers (the others are words of the source)"})
                self.ctx.mappings_corrected["person's column kept below the validator's numeric share (round 5)"] += 1
        return super().apply_verdicts(rec, clean, t, void)

    def cell_coord(self, t, clean, cell, which):
        """A coordinates table that prints no hemisphere: override 'hemisphere' {lon: 'W'} with a quote of the document (Mahony 2015 Table 3-1
        p47: '138° 55.794'' is 138° W, p15 'Dawson City, Yukon (64° 3' 35.8" N, 139° 24' 39.02" W)'; R5 batch 28: features named after a
        locality were placed by the coordinate review only)."""
        v = super().cell_coord(t, clean, cell, which)
        hs = ((clean or {}).get("override") or {}).get("hemisphere") or {}
        want = hs.get(which)
        if v and want in ("W", "S") and v["value"] > 0 and not re.search(r"[NSEW]", C.ws(cell)):
            if hs.get("quote") and not self.idx.has_quote(str(hs["quote"]), hs.get("page"))[0]:
                self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: hemisphere quote not found in the document: not applied")
                return v
            v = dict(v, value=-v["value"], as_given=f"{v['as_given']} ({want} stated on p{hs.get('page') or '?'})")
            self.ctx.flags["coordinates without a hemisphere: W/S as the document states it (override hemisphere; round 5)"] += 1
        return v

    def apply_review(self, v, loc, flabel, pattern=None):
        """A review label cut at its ';' leaves an unclosed bracket in the place name ('Lucky Lady II (feature or sample label; 'Lucky Lady 2' in
        Unit tables)' -> 'Lucky Lady II (feature or sample label'): the bracket is dropped, so one locality is one site (Mahony 2015)."""
        out = super().apply_review(v, loc, flabel, pattern)
        nm = (out or {}).get("site_name") or ""
        if "(" in nm and ")" not in nm[nm.rfind("("):]:
            out = dict(out, site_name=re.sub(r"\s*\([^)]*$", "", nm).strip() or nm)
        return out

    def review_rows(self, t):
        """The base fills a row the coordinate review does not name with the entry of the row above; a spanning profile heading ('T 021, Turakh
        Island, sand profile, 73.00 °N, ...') starts another profile, so the fill stops there and the rows below are placed by their own heading
        (BzPM 0550: Kha samples under the Ebe-4 entry, 66 km off; R5 literature_570)."""
        out = super().review_rows(t)
        if not out:
            return out
        rv = getattr(self.ctx, "site_review", None) or {}
        part = self.tj.get("part") or ""
        named = {r for r in range(len(t["cells"])) if rv.get((self.src, part, t.get("page"), t["index"], r + 1))}
        cut = False
        for r, row in enumerate(t["cells"]):
            vals = [C.ws(x) for x in row if C.ws(x)]
            if len(vals) >= 3 and len(set(vals)) == 1 and len(vals) >= 0.6 * len(row) and len(vals[0]) >= 8 and re.search(r"[^\W\d_]{3}", vals[0]):
                cut = True                                   # a profile heading: the entry above does not carry over it
            if r in named:
                cut = False
            elif cut and out.get(r) is not None:
                out[r] = None
                self.ctx.flags["coordinate review not carried over a profile heading (round 5)"] += 1
        return out

    # ---- columns ----
    def unit_from_context(self, t, clean, e):
        """After the round-4 reading: (1) a heading whose name and unit the text layer interleaved ('( m S g O /4L )' = 'SO4 (mg/L)', Malone 2013
        Appendices A, B; R5 fixcheck_076/081/083); (2) a spanning unit cell ('Concentrations in ppm' copied into the slots of its merged cell)
        reaches the neighbouring columns of the same heading row whose cells there are empty and whose own headings print no unit (Utting 2012
        Table 4-3: Ca2+, K+, Mg2+, NO3-, SO42-, DIC lost 'ppm'; R5 fixcheck_029/073/108/114, C4 incomplete)."""
        from extract_tables_llm import CATEGORICAL
        u, how = super().unit_from_context(t, clean, e)
        if u or e.get("variable") in CATEGORICAL:
            return u, how
        m = re.search(r"\[\s*([µu]S\s*m\s*/\s*cm)\s*\]", e.get("header") or "")
        if m and e.get("variable") in ("electrical_conductivity_water", "porewater_conductivity"):
            # 'Conductivity [µSm/cm]' (BzPM 0725 p217-218): the printed unit with its typo, kept for the central unit step (R5 fixcheck_012)
            return m.group(1), f"unit {m.group(1)!r} as printed in the heading (a typo of µS/cm; the same report prints µS/cm on p211) (round 5)"
        di = r5_deinterleave(e.get("header") or "")
        if di:
            return di[1], f"unit {di[1]!r} read from the heading {C.ws(e.get('header'))!r}, whose characters are {di[0]!r} and {'(' + di[1] + ')'!r} interleaved by the text layer (round 5)"
        cells, hr = t["cells"], sorted(clean.get("header_rows") or [])
        c = e["col"] - 1
        span_word = r"(?i)concentration|fraction|content|composition|\bions?\b|anions?|cations?|содержание"
        top = next((r for r, row in enumerate(cells) if sum(1 for x in row if B._is_value_cell(x)) >= 2), len(cells))
        for h in sorted(set(hr) | set(range(1, top + 1))):          # the heading rows and any unit row the heading repair gave to the data
            row = cells[h - 1]
            if not 0 <= c < len(row) or C.ws(row[c]):
                continue
            for step in (1, -1):
                j = c + step
                while 0 <= j < len(row) and not C.ws(row[j]):
                    if C.guess_printed_unit(B.heading_of(cells, hr, j + 1)):       # a column with its own unit ends the span
                        break
                    j += step
                if 0 <= j < len(row) and C.ws(row[j]) and re.search(span_word, row[j]):
                    run = [k for k in range(len(row)) if C.ws(row[k]) == C.ws(row[j])]
                    m = re.search(r"(?i)\bin\s+(ppm|ppb|mg\s*/\s*l|[µu]g\s*/\s*l)\b", row[j])        # 'Concentrations in ppm' (no brackets)
                    u = C.guess_printed_unit(row[j]) or (m.group(1) if m else None)
                    if u and len(run) >= 2 and run == list(range(run[0], run[-1] + 1)):
                        return u, f"unit {u!r} from the spanning heading {C.ws(row[j])[:40]!r} (row {h}, merged over columns {run[0] + 1}-{run[-1] + 1}), " \
                                  f"which spans the columns of its row without a unit of their own (round 5)"
                    break
        return None, None

    def guard_variables(self, t, clean, cols):
        """After the round-4 guards (2026-10-27, audit R5):
          'ice abs.' and 'ice grav.' of one table: when abs = 100 grav / (100 + grav) on (nearly) every row, abs is ice per wet mass
            (ice_content_gravimetric_wet) and grav ice per dry mass (BzPM 0489/0550/0636; R5 batches 3/8/13/14/21/23/24/26: 338 values left
            unspecified);
          an ice content whose stated basis is wet mass is ice_content_gravimetric_wet (Jongejans 2017 eq. 1; before: unspecified);
          a '±' column is the uncertainty of the value column to its left: of a 14C age it is radiocarbon_age_error with that column's time
            unit; of a calibrated age it is that age's uncertainty, not a second 14C error (Strauss 2015 Table 4-1, R5 literature_629/630/642;
            Mahony, Pumple '±' without unit: sweep S5_pm_no_unit);
          person rules 'derived_cols' and 'fraction_cols' are attached to their columns (quotes checked)."""
        out = super().guard_variables(t, clean, cols)
        ovr = clean.get("override") or {}
        cells, hr = t["cells"], clean.get("header_rows") or []
        ctx = self.ctx
        for e in out:                                    # the base calls every from/to pair a 2-sigma range: a 1-sigma heading says otherwise
            if e.get("pair_high_col") and re.search(r"1\s*[σs]|1-sigma", e.get("header") or "") and "2-sigma range" in (e.get("var_note") or ""):
                e["var_note"] = e["var_note"].replace("2-sigma range", "1-sigma range (as headed)")
        # (1) ice abs. / ice grav. by their own arithmetic
        # (verification round 6, 2026-10-29) a column whose variable a person set (person_var) keeps it: the arithmetic does not overrule a person
        a_e = next((e for e in out if _R5_ICE_ABS.search(e.get("header") or "") and e["variable"] in B.ICE_VARS and not e.get("person_var")), None)
        g_e = next((e for e in out if _R5_ICE_GRAV.search(e.get("header") or "") and e["variable"] in B.ICE_VARS and not e.get("person_var")), None)
        if a_e and g_e:
            n, ok = self._r5_abs_grav(t, clean, a_e["col"], g_e["col"])
            if n >= 3 and ok >= 0.9 * n:
                why = (f"ice abs. = 100 x ice grav. / (100 + ice grav.) on {ok} of {n} rows of this table (within rounding): abs. is ice per wet "
                       f"(total) mass, grav. ice per dry mass")
                out = [dict(e, variable="ice_content_gravimetric_wet", basis=None, var_note="; ".join(x for x in (e.get("var_note"), "variable ice_content_gravimetric_wet: " + why) if x))
                       if e is a_e else (dict(e, variable="ice_content_gravimetric", basis="dry", basis_quote=why, basis_page=t.get("page")) if e is g_e else e)
                       for e in out]
                ctx.mappings_corrected["ice abs. / ice grav. basis from their arithmetic (round 5)"] += 1
            elif n:
                ctx.flags["ice abs. / ice grav. pair whose arithmetic does not prove the basis: left as mapped (round 5)"] += 1
        # (2) an ice content with a stated wet-mass basis
        out = [dict(e, variable="ice_content_gravimetric_wet", var_note="; ".join(x for x in (e.get("var_note"), f"variable ice_content_gravimetric_wet: the document "
                                                                                                          f"states a {e['basis']}-mass basis (mapping: {e['variable']})") if x))
               if e["variable"] in B.ICE_VARS and e.get("basis") in ("wet", "total") and e.get("basis_quote") else e for e in out]
        # (3) '±' columns
        by_col = {e["col"]: e for e in out}
        keep = []
        for e in out:
            head = C.ws(B.heading_of(cells, hr, e["col"]))
            if not (_R5_PM.match(head) or (_R5_PM.match(C.ws(e.get("header") or "")) and not head)):
                keep.append(e)
                continue
            # the nearest mapped column to the left (merged-cell copies lie between: Pumple Table 3.2 '14C yrs. BP' col 8, '±' col 11)
            left = max((x for x in out if x["col"] < e["col"] and x["col"] >= e["col"] - 3), key=lambda x: x["col"], default=None)
            lhead = C.ws(B.heading_of(cells, hr, left["col"] if left else e["col"] - 1))
            sig = "2sigma" if re.search(r"2\s*[σs]", head + " " + lhead) else ("sd_1sigma" if re.search(r"1\s*[σs]", head + " " + lhead) else "unknown")
            if left is not None and left["variable"] == "calibrated_age" or (left is None and re.search(r"(?i)\bcal(?:ibrated|\.|\b)", lhead)):
                if left is not None:
                    by_col[left["col"]] = dict(left, r5_unc=(e["col"], sig))
                ctx.mappings_corrected["'±' of a calibrated age: its uncertainty, not a 14C age error (round 5)"] += 1
                continue
            if left is not None and left["variable"] == "radiocarbon_age":
                uw = r5_age_unit_word(left.get("unit"))
                e = dict(e, variable="radiocarbon_age_error", unit=e.get("unit") or uw,
                         var_note="; ".join(x for x in (e.get("var_note"), f"'±' of the 14C age in column {left['col']} ({lhead[:30]!r})"
                                                        + (f": unit {uw!r} of that column" if uw and not e.get("unit") else "")) if x))
                ctx.mappings_corrected["'±' of a 14C age: radiocarbon_age_error with the age's unit (round 5)"] += 1
            keep.append(e)
        out = [by_col.get(e["col"], e) if by_col.get(e["col"]) is not None and by_col[e["col"]].get("r5_unc") else e for e in keep]
        # (4) person rules: derived values, fractions printed under a % heading
        for rule in ovr.get("row_vars") or []:            # a variable for the rows whose label matches (one column, two kinds of sample)
            for i, e in enumerate(out):
                if (rule.get("col") is not None and B._col(rule["col"]) == e["col"]) or (rule.get("head") and re.search(rule["head"], C.ws(e.get("header") or ""))):
                    out[i] = dict(e, r5_row_vars=(e.get("r5_row_vars") or []) + [rule])
        for key, flag in (("derived_cols", "r5_derived"), ("fraction_cols", "r5_fraction")):
            for rule in ovr.get(key) or []:
                for i, e in enumerate(out):
                    head = C.ws(e.get("header") or "")
                    if not ((rule.get("col") is not None and B._col(rule["col"]) == e["col"]) or (rule.get("head") and re.search(rule["head"], head))):
                        continue
                    if rule.get("quote") and not self.idx.has_quote(str(rule["quote"]), rule.get("page"))[0]:
                        ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: {key} quote not found in the document: not applied")
                        continue
                    out[i] = dict(e, **{flag: rule})
        return out

    def _r5_abs_grav(self, t, clean, ca, cg):
        """(rows with both values, rows where abs = 100 g / (100 + g)) over the table and its continuations."""
        hr = set(clean.get("header_rows") or [])
        tabs = [(t, hr)] + [(x, set()) for x in self.tj["tables"] if x.get("continues") == t["table_id"]]
        n = ok = 0
        for x, h in tabs:
            for i, row in enumerate(x.get("cells") or []):
                if (i + 1) in h or len(row) < max(ca, cg):
                    continue
                vals = []
                for c in (ca, cg):
                    nn = C.norm_number(row[c - 1], comma_decimal=True)
                    try:
                        vals.append(float(nn["text"]) if nn["kind"] == "value" else None)
                    except (TypeError, ValueError):
                        vals.append(None)
                a, g = vals
                if a is None or g is None or g <= 0:
                    continue
                n += 1
                ok += abs(a - 100.0 * g / (100.0 + g)) <= max(0.6, 0.01 * a)
        return n, ok

    # ---- rows ----
    def split_merged_cells(self, t, entry, vcols, r, modal=None):
        """Before the round-4 row preparation (2026-10-27):
          a spanning profile heading ('Mak-7; 73.6075°N, 117.1824°E; 16.08.2003', 'Ebe-4: exposure below the camp site, ...') copied into every
            slot of the row is no sample: it had a categorical column (cryostructure) filled with its text (R5 literature_538/602; it still
            names the profile of the rows below it, as before);
          a row whose id cell repeats one label ('PG2411-03 PG2411-03 PG2411-03 PG2411-03') is several printed rows stacked into one cell
            block: not loaded, listed for a re-extraction (BzPM 0725 Appendix A.3, R5 literature_575);
          a sub-sample number column (override 'subsample_cols') joins the label ('PG2410-05' + '-1') and a core-run row without sub-sample
            takes its run depths into the sample's from/to (R5 literature_624/646)."""
        raw = entry["raw"]
        vals = [C.ws(x) for x in raw if C.ws(x)]
        if len(vals) >= 3 and len(set(vals)) == 1 and len(vals) >= 0.6 * len(raw) and len(vals[0]) >= 8 and re.search(r"[^\W\d_]{3}", vals[0]) \
                and not B._is_value_cell(vals[0]):
            self.ctx.rows_skipped["spanning heading copied into every slot of its row: not a sample (round 5)"] += 1
            return False
        _t, clean = self.__dict__.get("_r4_table") or (None, None)
        if (self.__dict__.get("_r4_prep") or {}).get("comma"):
            # the base keeps a row only when a value cell reads as a number WITHOUT the table's decimal comma: a row of comma values and no
            # categorical cell was dropped ('Mak-4-1 ... 33,2 49,8', BzPM 0489 Appendix 4-5; R5 batch 3 '127,3 not parsed'). The working copy
            # gets a point; the values are read from the printed cells with the comma, as before
            for c in vcols:
                if c < len(entry["cells"]) and re.fullmatch(r"\s*[<>~]?\s*[-−]?\d+,\d+\s*", entry["cells"][c] or ""):
                    entry["cells"][c] = entry["cells"][c].replace(",", ".")
        idc = (clean or {}).get("id_col")
        if idc:
            toks = C.ws(raw[idc - 1]).split(" ")
            if len(toks) >= 2 and len(set(toks)) == 1 and re.search(r"\d", toks[0]):
                self.ctx.rows_skipped["printed rows stacked into one cell block (the id repeated in one cell): not loaded, re-extraction (round 5)"] += 1
                self.ctx.reextract.add((self.doc_id, t["table_id"], t.get("page"), "printed rows stacked into one cell block (id repeated in one cell)"))
                return False
        if idc:
            lab = r5_label_deinterleave(entry["cells"][idc - 1])
            if lab:
                # 'BH1(b2oBt‐)3 85' is 'BH12B-385' with the '(bot)' of the rows above interleaved by the rotated page's text layer (Pumple 2016
                # p204; R5 literature_627: feature 'BH1', depth lost): the working label is decoded, the occurrence keeps the printed cell
                entry["cells"][idc - 1] = lab
                self.ctx.flags["sample label garbled by the text layer decoded (round 5)"] += 1
        prim = next((s_ for s_ in (clean or {}).get("positions") or [] if s_["axis"].startswith("depth") and (s_.get("value_col") or s_.get("top_col"))), None)
        if prim is not None and r >= 2:
            # a depth cell printed over three lines ('9−50' / '(20' / 'cm)', the values on the last line; Lupachev 2025 Table 1, R5 literature_537):
            # the working copy joins them as '9−50 (20 cm)', read by read_position
            pc = (prim.get("value_col") or prim.get("top_col")) - 1
            a, b = C.ws(t["cells"][r - 2][pc]), C.ws(t["cells"][r - 1][pc])
            if C.ws(entry["cells"][pc]) == "cm)" and re.fullmatch(r"\(\d+(?:[.,]\d+)?", b) and re.fullmatch(r"\d+(?:[.,]\d+)?\s*[‐‑‒–—−-]\s*\d+(?:[.,]\d+)?", a):
                entry["cells"][pc] = f"{a} {b} cm)"
                self.ctx.flags["depth cell printed over three lines joined (round 5)"] += 1
        sub = ((clean or {}).get("override") or {}).get("subsample_cols")
        if isinstance(sub, dict) and idc:
            cells = entry["cells"]
            no = C.ws(cells[sub["no"] - 1])
            no = "" if no.casefold() in ("na", "n.a.", "-", "–") else no         # 'na': the run was not sub-sampled
            if not no and C.ws(cells[sub["from"] - 1]).casefold() in ("na", "n.a."):
                cells[sub["from"] - 1] = cells[sub["to"] - 1] = ""
            if no and C.ws(cells[idc - 1]):
                cells[idc - 1] = f"{C.ws(cells[idc - 1])}{no if no.startswith(('-', '–')) else '-' + no}"
                self.ctx.flags["sub-sample number joined to the core-run label (round 5)"] += 1
            elif not no and not C.ws(cells[sub["from"] - 1]) and sub.get("run_from"):
                cells[sub["from"] - 1], cells[sub["to"] - 1] = cells[sub["run_from"] - 1], cells[sub["run_to"] - 1]
        return super().split_merged_cells(t, entry, vcols, r, modal)

    # ---- material ----
    def material_and_scope(self, t, clean, row, cols):
        """After the round-4 rule: the row's 'Material' (or 'Dated material', 'lithology') cell names the sample: ground ice ('ice wedge',
        'segregated ice'), picked macro-remains ('wood', 'twigs/grass', 'arctic ground squirrel nest', 'fecal pellets', 'plant macros') or a
        bulk frozen sample ('hand sample', 'core sample'). Mahony 2015 had these as MAT_SED or MAT_REMAINS by default (R5 literature_514/524/
        594/637/638/648). Not over a person's rule or a water scope; peat stays with the round-4 word rule."""
        mat, note, scope = super().material_and_scope(t, clean, row, cols)
        if (row.get("rule") or {}).get("material") or (scope and scope.startswith("water")) or mat not in ("MAT_SED", "MAT_ORG", "MAT_CORE", "MAT_REMAINS"):
            return mat, note, scope
        cells, hr = t["cells"], clean.get("header_rows") or []
        for c in range(1, len(cells[0]) + 1):
            head = C.ws(B.heading_of(cells, hr, c))
            if not _R5_MAT_HEAD.search(head) or c - 1 >= len(row["cells"]):
                continue
            cell = C.ws(row["cells"][c - 1])
            parts = [p for p in re.split(r"\s*[/,]\s*|\s+and\s+", cell) if p]
            new = None
            if parts and all(_R5_ICE_WORDS.match(p) for p in parts):
                new = "MAT_ICE"
            elif parts and all(_R5_REMAINS.match(p) for p in parts):
                new = "MAT_REMAINS"
            elif _R5_BULK.match(cell):
                new = "MAT_CORE"
            elif mat in ("MAT_SED", "MAT_ORG") and not re.search(r"(?:organic|total) carbon of the row", note or ""):   # carbon decides first
                # the row's own lithology decides over a profile heading that names both ('peat, moss' under 'Kha-2: ..., lower sand to Ice
                # Complex': the round-4 word rule saw sand and peat and left MAT_SED; BzPM 0550, R5 literature_521/549/570)
                own = B._DASHES_ALL.sub("-", _R4_NO_ORG.sub(" ", cell))
                org, mn = bool(_R4_ORG_STRONG.search(own)), bool(_R4_MIN_WORDS.search(own))
                if org != mn:
                    new = "MAT_ORG" if org else "MAT_SED"
            if new and new != mat:
                self.ctx.flags[f"material from the row's {head[:20]!r} cell: {mat} -> {new} (round 5)"] += 1
                return new, f"material {new}: the row's {head[:30]!r} says {cell[:40]!r} (before: {mat})", scope
            if new:
                return mat, note, scope
        return mat, note, scope

    def _r4_row_material(self, t, clean, row, cols, mat):
        """The round-4 evidence without numbers the text layer split ('71. 0' for 1.0, '74. 2' for 4.2 in Pumple 2016 Appendix E '% C': the
        stray first digit made 71 % carbon and MAT_ORG; R5 literature_565/634): such a cell is unreadable, not a carbon value."""
        raw = [("" if re.fullmatch(r"\s*\d+\.\s+\d+\s*", x or "") else x) for x in row["raw"]]
        if raw != list(row["raw"]):
            self.ctx.flags["number split by a space in the text layer: not used for the material (round 5)"] += 1
            row = dict(row, raw=raw)
        return super()._r4_row_material(t, clean, row, cols, mat)

    # ---- positions ----
    def readable(self, spec, cells, data, comma):
        """The share of rows whose position cell reads, without the rows whose cell is only a dash (no position printed): 11 river-water rows
        printing '-' kept Strauss 2010 p119 'altitude m a.r.l.' under the 60 % (R5 literature_520/563/641)."""
        cols = [c for c in (spec["top_col"], spec["value_col"]) if c]
        data = [r for r in data if not all(re.fullmatch(r"[-–—]?", C.ws(cells[r][c - 1])) for c in cols)]
        return super().readable(spec, cells, data, comma)

    def read_position(self, spec, row, comma):
        """'9−50 (20 cm)': a horizon interval and the depth of the sample in it (joined from three lines by split_merged_cells): the sample's own
        depth is the position, the horizon goes into the note (Lupachev 2025 Table 1, R5 literature_537)."""
        c = spec.get("value_col") or spec.get("top_col")
        if c and not spec.get("label") and c - 1 < len(row):
            m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*[‐‑‒–—−-]\s*(\d+(?:[.,]\d+)?)\s*\((\d+(?:[.,]\d+)?)\s*cm\)", C.ws(row[c - 1]))
            if m:
                v = float(m.group(3).replace(",", "."))
                return {"top": None, "bottom": None, "value": v, "unit": "cm",
                        "r5_note": f"printed over three lines {C.ws(row[c - 1])!r}: horizon {m.group(1)}-{m.group(2)} cm, the sample at {v:g} cm"}
        return super().read_position(spec, row, comma)

    def add_position(self, b, sid, occ, spec, d, zero):
        """A depth reference a person states for the table (override 'depth_reference': the BzPM 0725 cores count their depths from the lake or
        lagoon ice surface; R5 literature_562/624) goes into position.reference."""
        n0 = len(b.d.get("position", []))
        if d.get("r5_note"):
            spec = dict(spec, note="; ".join(x for x in (spec.get("note"), d["r5_note"]) if x))
        super().add_position(b, sid, occ, spec, d, zero)
        _t, clean = self.__dict__.get("_r4_table") or (None, None)
        ref = ((clean or {}).get("override") or {}).get("depth_reference")
        ps = b.d.get("position", [])
        if isinstance(ref, dict) and len(ps) > n0 and ps[-1]["axis"].startswith("depth") and not ps[-1].get("reference"):
            if ref.get("quote") and not self.idx.has_quote(str(ref["quote"]), ref.get("page"))[0]:
                self.ctx.internal_errors.append(f"{self.doc_id}: depth_reference quote not found in the document: not applied")
                return
            ps[-1]["reference"] = (f"{C.ws(ref.get('text') or '')} (p{ref.get('page') or '?'}: {C.ws(ref.get('quote') or '')[:160]!r})")[:400]
            self.ctx.flags["depth reference stated by the document recorded (round 5)"] += 1

    # ---- values ----
    def add_measurement(self, b, t, r, e, var, pv, unc, notes, sid, occ, loc_row):
        """The round-4 measurement, with three round-5 repairs (2026-10-27):
          a value of a 'derived_cols' column is derived (is_derived, derivation with the document's quote), and takes the rule's variable
            (age_unspecified for an age-depth model age), unless its row is a dated sample of a 'dated_in' table (Mahony 2015 Appendices C, D, G:
            interpolated and pore-water ages were calibrated_age; R5 literature_531/533/547/615/637/638/643);
          the '±' of a calibrated age (guard_variables) becomes that age's uncertainty;
          a 'fraction_cols' value printed as a fraction of 1 under a % heading gets value_norm x100, flagged (Jongejans 2017 vol% fractions)."""
        rule = e.get("r5_derived")
        notes = list(notes)
        dated = False
        lab = self._r5_row_label(t, r)
        if rule and rule.get("label_rx") and not re.search(rule["label_rx"], lab):
            rule = None                                  # the rule names other rows (Jongejans: exposures, not the lake core)
        for rv in e.get("r5_row_vars") or []:
            if re.search(rv["label_rx"], lab):
                notes.append(f"variable {rv['variable']} for this row ({lab!r}): {C.ws(rv.get('why') or '')[:160]} (column: {var})")
                var = rv["variable"]
                if "unit" in rv:
                    e = dict(e, unit=rv["unit"])
                self.ctx.mappings_corrected["variable set for the rows a person's rule names (override row_vars; round 5)"] += 1
                break
        if rule:
            dated = self._r5_is_dated(t, r, e, rule)
            if not dated and rule.get("variable") and rule["variable"] != var:
                notes.append(f"variable {rule['variable']}: {C.ws(rule.get('why') or '')[:160]} (mapping: {var})")
                var = rule["variable"]
            elif dated:
                notes.append("a dated sample: its row and value are printed in the table of dated samples, so the value is a calibrated date")
        if e.get("r5_unc") and unc in (None, ""):
            c, kind = e["r5_unc"]
            nn = C.norm_number(t["cells"][r][c - 1], comma_decimal=False)
            if nn["kind"] == "value":
                unc = nn["text"]
                notes.append(f"uncertainty ({kind}) from the '±' column {c}")
        n0 = len(b.d.get("measurement", []))
        super().add_measurement(b, t, r, e, var, pv, unc, notes, sid, occ, loc_row)
        ms = b.d.get("measurement", [])
        if len(ms) <= n0:
            return
        m = ms[-1]
        if e.get("r5_unc") and m.get("uncertainty") is not None:
            m["uncertainty_kind"] = e["r5_unc"][1]
        if rule and not dated:
            m["is_derived"] = 1
            m["derivation"] = (f"{C.ws(rule.get('why') or 'computed by the source')}" + (f" (p{rule.get('page') or '?'}: {C.ws(rule['quote'])[:200]!r})" if rule.get("quote") else ""))[:600]
            self.ctx.flags["values derived by the source (age model, formula) marked derived (round 5)"] += 1
        fr = e.get("r5_fraction")
        if fr and m.get("value_norm") is not None and m.get("unit_norm") == "percent" and 0.0 <= m["value_num"] <= 1.0:
            for a, z in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
                if m.get(a) is not None:
                    m[z] = float(f"{m[a] * 100.0:.12g}")
            m["normalisation"] = f"x100: {C.ws(fr.get('why') or 'the column prints fractions of 1 under a percent heading')[:200]}"
            if m["qc_flag"] != "questionable":
                self.ctx.qa_flagged_n += 1
            m["qc_flag"] = "questionable"
            m["qc_note"] = " | ".join([x for x in (m.get("qc_note"),) if x] + [f"[fraction_pct] printed {m['value_as_given']!r} under a % heading: a fraction of 1, value_norm x100"])[:900]
            self.ctx.flags["fractions of 1 printed under a % heading: value_norm x100 (round 5)"] += 1

    def _r5_row_label(self, t, r):
        _t, clean = self.__dict__.get("_r4_table") or (None, None)
        idc = (clean or {}).get("id_col")
        return C.ws(t["cells"][r][idc - 1]) if idc and r < len(t["cells"]) else ""

    def _r5_is_dated(self, t, r, e, rule):
        """True when the row's label and printed value appear together in a row of a table of dated samples ('dated_in')."""
        if not rule.get("dated_in"):
            return False
        cache = self.__dict__.setdefault("_r5_dated", {})
        key = tuple(rule["dated_in"])
        if key not in cache:
            got = set()
            for x in self.tj["tables"]:
                if x["table_id"] not in rule["dated_in"] and x.get("continues") not in rule["dated_in"]:
                    continue
                for row in x.get("cells") or []:
                    toks = {re.sub(r"[\s,]", "", C.ws(v)) for v in row if C.ws(v)}
                    labs = {C.squash(v) for v in row if re.search(r"[^\W\d_]", C.ws(v)) and re.search(r"\d", C.ws(v))}
                    got.update((lab, tok) for lab in labs for tok in toks if re.fullmatch(r">?\d+(?:\.\d+)?", tok))
            cache[key] = got
        _t, clean = self.__dict__.get("_r4_table") or (None, None)
        idc = (clean or {}).get("id_col")
        if not idc:
            return False
        lab = C.squash(t["cells"][r][idc - 1])
        val = re.sub(r"[\s,]", "", C.ws(t["cells"][r][e["col"] - 1]))
        return (lab, val) in cache[key]


# ================================================================================================================
# source-complete review repairs (source-complete review, 2026-10-27, L1-L9.md,  'Measured columns not loaded')
#   DocBuilderSC is DocBuilderR5 with the extraction faults of the literature review repaired; cmd_build uses it. Every rule reads the stored cells
#   and mapping. The guard (sce_failures) lists every mapped sample table that gives no bundle, and every mapping the token limit cut, in
#   hpc/out/extract_tables_failures.csv and the summary ('extraction_failures'): nothing of a mapped sample table is skipped silently.
# ================================================================================================================
_SC_HEAD_WORD = re.compile(r"(?i)sample|number|label|\bno\.?$|\bid\b|depth|detection|limit|blank|standard|size|\bµm\b|\bmm\b|year|unit|mesh|sieve")
# an id column that is a running number or a laboratory number, beside a column of field sample names (Frappier 2017 Table A3, BzPM 0550 App. 5-3)
_SC_RUNNING_ID = re.compile(r"(?i)^\s*(?:nr\.?|no\.?|#|n°|№|lab\.?\s*(?:id|no\.?|code|number)|laboratory\s+(?:id|no\.?|code|number))\s*$")
_SC_SAMPLE_COL = re.compile(r"(?i)^\s*(?:field\s+)?sample\s*(?:id|no\.?|name|label|code|number)?\s*$")
_SC_GROUP_COL = re.compile(r"(?i)\b(?:unit|site|core|profile|borehole|section|exposure|outcrop)\b")


class DocBuilderSC(DocBuilderR5):
    """DocBuilderR5 with the source-complete review repairs (2026-10-27): a numeric first data row is never a heading; a page that continues a
    table keeps the section heading of the rows before the page break; a group cell printed over several lines is one name; a running or
    laboratory number beside the field sample names is not the sample id; and every mapped sample table that builds nothing is reported."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.sce_fate = {}                                  # table_id -> (table_type, reason) after the verdicts and the load-step guards
        self.sce_last_section = {}                          # first part's table_id -> the section heading in force at the end of a part
        self._sce_carry, self._sce_seen_own, self._sce_cur = None, False, None

    # ---- mappings ----
    def collect_mappings(self, vocab):
        """Before the round-5 step: trailing heading rows of the model's mapping that are data rows are given back to the data (sce_header_rows).
        After it: a continuation page read in the columns of the page before (extract_tables_find.template_continuation) keeps its own repeated
        heading rows (header_rows_hint) as heading rows."""
        from extract_tables_llm import continuation_has_own_headings, mapping_key
        recs = dict(self.recs)
        for t in self.tj["tables"]:
            # a continuation page with other headings than its first part (Frappier Table A4: other size classes on every page) is built from
            # its own mapping, never from the first part's (source-complete review, 2026-10-27)
            if t.get("continues") and continuation_has_own_headings(t, self.tj["tables"]):
                own = recs.get(mapping_key(self.doc_id, t))
                if own and isinstance(own.get("mapping"), dict):
                    t["sce_continues_dropped"], t["continues"] = t["continues"], None
                    self.ctx.mappings_corrected["continuation page with headings of its own: its own mapping, not the first part's (SC)"] += 1
                else:                                       # mapped before this rule: it keeps the first part's mapping, and is reported
                    t["sce_own_headings_unmapped"] = True
        for t in self.tj["tables"]:
            key = mapping_key(self.doc_id, t)
            rec = recs.get(key)
            if not rec or not isinstance(rec.get("mapping"), dict) or "header_rows" in (self.override_for(t) or {}):
                continue
            hr, back = self.sce_header_rows(t, rec["mapping"])
            if back:
                recs[key] = dict(rec, mapping=dict(rec["mapping"], header_rows=hr), sce_header_back=back)
                self.ctx.mappings_corrected["numeric first data row read as a heading row: given back to the data (SC)"] += 1
        self.recs = recs
        super().collect_mappings(vocab)
        by_id = {t["table_id"]: t for t in self.tj["tables"]}
        for tid, cl in self.accepted.items():
            t = by_id.get(tid) or {}
            hint = t.get("header_rows_hint")
            if cl.get("inherited_from") and t.get("template_of") and hint and not cl.get("header_rows") and hint < len(t.get("cells") or []):
                cl["header_rows"] = list(range(1, int(hint) + 1))
                self.ctx.mappings_corrected["continuation page read in the columns before it: its repeated heading rows kept as headings (SC)"] += 1

    def sce_header_rows(self, t, m):
        """-> (heading rows, rows given back). The last heading row of the mapping is a data row (and so are the ones above it, in turn, while
        a heading is left) when: its id cell holds a digit and no heading word, at least 60 % of its mapped measurement cells are numbers, and
        those numbers lie within a factor of 3 of their column's data (same sign), half of them within its range (widened by half the range or 15 % of its largest magnitude). Sieve sizes, years or
        detection limits in a heading row lie outside the range of the percentages, depths or concentrations below them. (source-complete review, 2026-10-27,
        literature_001 Pumple 2016 p218 'd-excess (‰) 1.98'; literature_003 BzPM 0550 Appendix 5-3 'Conductivity 25', 'pH 5,78')."""
        cells = t.get("cells") or []
        nr = len(cells)
        hr = sorted({h for h in (B._col(x) for x in (m.get("header_rows") or [])) if h and 1 <= h <= nr})
        if len(hr) < 2 or not cells:
            return hr, []
        nc = len(cells[0])
        idc = B._col(m.get("id_col"))
        idc = idc if idc and 1 <= idc <= nc else None
        vcols = sorted({c for c in (B._col(e.get("col")) for e in (m.get("columns") or []) if isinstance(e, dict)) if c and 1 <= c <= nc and c != idc})
        if not vcols:
            return hr, []
        comma = C.detect_comma_decimal([cells[r][c - 1] for r in range(nr) for c in vcols if (r + 1) not in set(hr)], self.meta.get("language"))

        def num(x):
            n = C.norm_number(x, comma_decimal=comma)
            try:
                return float(n["text"]) if n["kind"] == "value" else None
            except (TypeError, ValueError):
                return None
        back = []
        while len(hr) >= 2:
            h = hr[-1]
            row = cells[h - 1]
            lab = C.ws(row[idc - 1]) if idc else next((C.ws(x) for x in row if C.ws(x)), "")
            if not lab or not re.search(r"\d", lab) or _SC_HEAD_WORD.search(re.sub(r"[\d.,\s()‐‑–—−-]+", " ", lab)):
                break
            data = [r for r in range(nr) if (r + 1) not in set(hr)]
            filled = [c for c in vcols if C.norm_number(row[c - 1], comma_decimal=comma)["kind"] not in ("missing",)]
            vals = [(c, num(row[c - 1])) for c in filled]
            vals = [(c, v) for c, v in vals if v is not None]
            if not filled or len(vals) < max(1, 0.6 * len(filled)):
                break
            ok, near, checked = 0, 0, 0
            for c, v in vals:
                col = [x for x in (num(cells[r][c - 1]) for r in data) if x is not None]
                if len(col) < 3:
                    continue
                lo, hi = min(col), max(col)
                pad = max(0.5 * (hi - lo), 0.15 * max(abs(lo), abs(hi))) + 1e-9
                checked += 1
                strict = lo - pad <= v <= hi + pad
                ok += strict
                # within a factor of 3 of the column's values, same sign: a rain-water conductivity of 25 beside ice of 50-69 uS/cm
                near += strict or (lo > 0 and lo / 3.0 <= v <= hi * 3.0) or (hi < 0 and lo * 3.0 <= v <= hi / 3.0)
            if not checked or near < checked or ok < 0.5 * checked:
                break
            hr.pop()
            back.append(h)
        return hr, sorted(back)

    def apply_verdicts(self, rec, clean, t, void=False):
        """A verifier that saw a data row as part of the heading (sce_header_rows gave it back) answered about another heading: its 'no' is void,
        as for the base's own heading repair. The fate of every table is kept for the guard."""
        clean = super().apply_verdicts(rec, clean, t, void or bool(rec.get("sce_header_back")))
        self.sce_fate[t["table_id"]] = (clean.get("table_type"), clean.get("reason"))
        return clean

    def post_validate(self, t, clean):
        super().post_validate(t, clean)
        self.sce_fate[t["table_id"]] = (clean.get("table_type"), clean.get("reason"))

    # ---- features ----
    def _sce_wrapped_groups(self, t, clean):
        """(source-complete review, 2026-10-27, literature_055 Meisel 2020 Table 2) A group cell printed over several lines ('E3' / 'Emaiksoun' / 'Lake', the core and
        its lake) lands one line per row; filled down, it made the features 'Emaiksoun' and 'Lake' without a position and 9 of 11 rows were
        dropped. In the feature column (or a filled-down column), a run of consecutive filled cells whose first cell holds a digit and whose
        next cells (at most three) are words without digits is one name: 'E3 Emaiksoun Lake' on every row of the run. -> {(row, col): name} of
        THIS grid: computed in build_table for the table being built, never kept in the mapping (a continuation page inherits the mapping of
        its first part, and row numbers of the first part are not its rows: IndexError in the rebuild of 2026-10-28, LIT-be47025d2a p61,
        Mahony p198, msu_3236 p265)."""
        cells, hr = t["cells"], set(clean.get("header_rows") or [])
        nc = len(cells[0]) if cells else 0
        cols = {c for c in [clean.get("feature_col")] + list(clean.get("fill_down_cols") or []) if c and c != clean.get("id_col") and 1 <= c <= nc}
        joined = {}
        for c in cols:
            r = 0
            while r < len(cells):
                v = C.ws(cells[r][c - 1]) if (r + 1) not in hr else ""
                if not v or not re.search(r"\d", v):
                    r += 1
                    continue
                run = [r]
                while (len(run) < 4 and run[-1] + 1 < len(cells) and (run[-1] + 2) not in hr
                       and re.fullmatch(r"[^\W\d_][^\W\d_ .'-]*(?:[ .'-][^\W\d_]+)*", C.ws(cells[run[-1] + 1][c - 1]))):
                    run.append(run[-1] + 1)
                if len(run) >= 2:
                    name = " ".join(C.ws(cells[x][c - 1]) for x in run)
                    for x in run:
                        joined[(x, c - 1)] = name
                r = run[-1] + 1
        if joined:
            self.ctx.mappings_corrected["group name printed over several lines joined (SC)"] += 1
        return joined

    def guard_feature(self, t, clean):
        """(source-complete review, 2026-10-27, literature_009 Frappier 2017 Table A3: id 'Lab ID', feature 'Sample ID'; literature_003 BzPM 0550 Appendix 5-3: id 'Nr')
        An id column headed as a running or laboratory number, beside a column headed 'Sample (ID)' whose cells name the samples (distinct, with
        letters and digits): the sample column is the id; the feature is a column headed unit / site / core / profile, else none."""
        idc, ovr = clean.get("id_col"), clean.get("override") or {}
        if idc and not ovr.get("id_col") and not ovr.get("feature_col"):
            cells, hr = t["cells"], clean.get("header_rows") or []
            head = lambda c: C.ws(B.heading_of(cells, hr, c))
            if _SC_RUNNING_ID.match(head(idc)):
                meas = {e["col"] for e in clean["columns"]}
                data = [r for r in range(len(cells)) if (r + 1) not in set(hr) and any(B._is_value_cell(cells[r][c - 1]) for c in meas)]
                cand = None
                for c in range(1, len(cells[0]) + 1):
                    if c == idc or c in meas or not _SC_SAMPLE_COL.match(head(c)):
                        continue
                    vals = [C.ws(cells[r][c - 1]) for r in data if C.ws(cells[r][c - 1])]
                    if data and len(vals) >= 0.9 * len(data) and sum(1 for v in vals if re.search(r"[^\W\d_]", v) and re.search(r"\d", v)) >= 0.9 * len(vals) \
                            and len(set(vals)) >= 0.8 * len(vals):
                        cand = c
                        break
                if cand:
                    grp = next((c for c in range(1, len(cells[0]) + 1) if c not in (cand, idc) and c not in meas and _SC_GROUP_COL.search(head(c))), None)
                    clean["id_col"], clean["feature_col"] = cand, grp
                    clean["fill_down_cols"] = [c for c in clean.get("fill_down_cols") or [] if c not in (cand, idc)]
                    clean["sce_id_note"] = f"sample id from {head(cand)!r} (column {cand}); {head(idc)!r} (column {idc}) is a running or laboratory number"
                    self.ctx.mappings_corrected["running or laboratory number as the id beside the field sample names: the sample column is the id (SC)"] += 1
        super().guard_feature(t, clean)

    # ---- one table ----
    def build_table(self, t, clean, linked):
        """Carries the section heading in force at the end of the part before a page break into the rows of the continuation that come before
        its own first section heading (source-complete review, 2026-10-27, literature_020 Murton 2021 Table 5 p11: the rows above 'Woody debris ...' were put in a
        generic feature). Uses the joined group names of _sce_wrapped_groups."""
        origin = clean.get("inherited_from") or t.get("continues")
        self._sce_carry = self.sce_last_section.get(origin) if origin else None
        self._sce_seen_own, self._sce_cur = False, self._sce_carry
        joined = self._sce_wrapped_groups(t, clean) if t.get("cells") else {}
        if joined:
            cells = [list(r) for r in t["cells"]]
            for (r, c), name in joined.items():
                cells[r][c] = name
            t = dict(t, cells=cells)
        try:
            return super().build_table(t, clean, linked)
        finally:
            self.sce_last_section[origin or t["table_id"]] = self._sce_cur
            self._sce_carry = None

    def split_merged_cells(self, t, entry, vcols, r, modal=None):
        if entry.get("section"):
            self._sce_seen_own = True
        elif self._sce_carry and not self._sce_seen_own:
            entry["section"] = self._sce_carry
            self.ctx.flags["section heading carried over the page break (SC)"] += 1
        out = super().split_merged_cells(t, entry, vcols, r, modal)
        if entry.get("section"):
            self._sce_cur = entry["section"]
        return out

    def review_rows(self, t):
        """The coordinate review is keyed by the rows of the grid it was written against; a data row recovered above a re-extracted grid
        (extract_tables_find.recover_data_rows: 'rows_from_above', Tam 2009 p66 'E10') shifts the rows below it. The review rows are read on the
        old grid and moved down; the recovered rows take no review entry (they are placed by their own label). (source-complete review, 2026-10-27)"""
        k = int(t.get("rows_from_above") or 0)
        if not k:
            return super().review_rows(t)
        got = super().review_rows(dict(t, cells=t["cells"][k:]))
        if not got:
            return got
        out = {r + k: v for r, v in got.items()}
        out.update({r: None for r in range(k)})
        return out

    # ---- the guard ----
    def sce_failures(self, built):
        """Every mapped sample table that gives no bundle, and every mapping cut by the token limit: [{doc_id, table_id, page, label, reason,
        detail}]. built: {table_id: (rows loaded or None, why)} from cmd_build. (source-complete review, 2026-10-27, literature_018 Grinter 2017 Table 7 'truncated',
        literature_009 Frappier 2017 Tables A4, A6 and Fig. 5.9: mapped, never loaded, never reported.)"""
        from extract_tables_llm import mapping_key
        out = []
        by_id = {t["table_id"]: t for t in self.tj["tables"]}

        def row(t, reason, detail=""):
            out.append({"doc_id": self.doc_id, "table_id": t["table_id"], "page": t.get("page"), "label": self.printed_label(t) or "",
                        "reason": reason, "detail": C.ws(detail)[:300], "wiley_local_only": int(bool(self.meta.get("wiley_local_only")))})
        for t in self.tj["tables"]:
            tid = t["table_id"]
            rec = self.recs.get(mapping_key(self.doc_id, t)) or {}
            m = rec.get("mapping") if isinstance(rec.get("mapping"), dict) else {}
            ovr_type = (self.override_for(t) or {}).get("table_type")
            said_sample = (ovr_type or m.get("table_type")) == "sample_data"     # a person's table_type decides (an override 'other' is no failure)
            if rec.get("truncated"):
                cols = [e for e in (m.get("columns") or []) if isinstance(e, dict) and e.get("variable")]
                row(t, "mapping truncated by the token limit: re-map with --retry-truncated",
                    f"{len(cols)} measurement columns in the cut answer; table_type {m.get('table_type')!r}")
            if t.get("sce_own_headings_unmapped"):
                row(t, "continuation page with headings of its own built with the first part's mapping: run the map stage for it",
                    f"continues {t.get('continues')}")
            if tid in self.accepted:
                n, why = built.get(tid, (None, "not built"))
                if not n:
                    row(t, "mapped sample table built no rows", why)
                continue
            if t.get("continues"):
                o = by_id.get(t["continues"]) or {}
                orec = self.recs.get(mapping_key(self.doc_id, o)) or {} if o else {}
                if isinstance(orec.get("mapping"), dict) and orec["mapping"].get("table_type") == "sample_data":
                    row(t, "continuation of a mapped sample table that was not accepted", f"first part {t['continues']}: "
                        f"{(self.sce_fate.get(t['continues']) or ('', 'rejected by the mapping checks'))[1]}")
                continue
            if said_sample:
                fate = self.sce_fate.get(tid)
                row(t, "mapped as sample data, not accepted", (fate[1] if fate else "rejected by the mapping checks (validate_mapping)") or "")
        return out


# ================================================================================================================
# Round 6 (2026-10-29,  group L): DocBuilderR6 is DocBuilderSC with the literature findings of the final
# random round repaired; cmd_build uses it. Person fields (hpc/extract_mapping_overrides.json, hpc/literature_load_rules.csv) read here:
#   r6_parts           [{id, rows, why}] on a table: rows 'a-b' of the grid are another table with other columns (GSC 85-11 p51: HER 4 with
#                      sample letters, then a repeated heading and HER 5A with depths only). The part is a copy of the grid under the new id
#                      (its own override gives table_type, columns ...; rows outside the part are blank, so row numbers and the coordinate
#                      review stay those of the grid); the first table skips the part's rows
#   r6_feature         'name': the feature of every row of the table (a section the extraction fused with a depth or a material word)
#   r6_fixed_position  [{rx, axis, value | top + bottom, unit, reference, quote, page, why}]: a position the document states for the samples
#                      whose label matches rx ('' = all), printed outside the table (Akkani: 'at 0.4 m from the top of the layer'); the quote
#                      must be in the document; a sample with a position on that axis keeps it
#   r6_alias           [{table, label_col, alias_col, why}] (document level): a table that lists two numbers of one field sample (BzPM 0489
#                      Appendix 4-4: 'Mak 100' = 'Mak 1-12'): both are keys of one sample of the document
#   r6_form            [{rx, form, why}]: the ice form of the samples whose label matches (Semenov 2020: unmarked samples are ice wedges)
#   r6_basis_note      {note, material, why}: every value of the table is an extract (R06): the note goes into each qc_note, the material
#                      replaces MAT_WATER_* (Heslop 2017 1:10 soil-water extracts)
# ================================================================================================================
_R6_FOOTNOTE_KIND = (("composite", re.compile(r"(?i)\bcomposite\b|\bmixed\s+sample|\bpooled\b|\bbulk\s+of\b")),
                     ("derived", re.compile(r"(?i)\bestimated?\b|\bcalculated\b|\binterpolated\b|\bextrapolated\b|\bmodell?ed\b|\bmean\s+of\b|"
                                            r"\baverage\s+of\b|\bassumed\b")),
                     ("reworked", re.compile(r"(?i)\brelocated\b|\breworked\b|\bredeposited\b|\bnot\s+in\s+situ\b|\bcontaminat\w+")))


class DocBuilderR6(DocBuilderSC):
    """DocBuilderSC with the round-6 repairs (2026-10-29): table parts with their own columns, a stated feature or position, sample aliases of
    another table, ice forms by label, extract notes, OCR digits in depth cells, depths cut in a narrow cell, footnotes that mark composites or
    estimates, 14C ages printed without a unit."""

    R6_FIELDS = {"r6_parts", "r6_feature", "r6_fixed_position", "r6_alias", "r6_form", "r6_basis_note", "r6_ocr_digits", "r6_no_wrap",
                 "r6_skip_position_cols", "r6_heading_from"}

    # ---- mappings ----
    def collect_mappings(self, vocab):
        self._r6_split_parts()
        super().collect_mappings(vocab)
        for tid, (orig, rows) in getattr(self, "_r6_part_rows", {}).items():
            cl = self.accepted.get(orig)
            if cl is not None:                               # the first table skips the rows of its parts
                cl["skip_rows"] = sorted(set(cl.get("skip_rows") or []) | set(rows))
        self._r6_alias = self._r6_read_aliases()

    @staticmethod
    def _r6_rows(spec):
        out = set()
        for part in str(spec or "").split(","):
            m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", part)
            if m:
                out |= set(range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1))
        return out

    def _r6_split_parts(self):
        """r6_parts: copies of a grid under new table ids, each with only its rows (and the heading rows its own override names)."""
        self._r6_part_rows = {}
        new = []
        for t in self.tj["tables"]:
            new.append(t)
            for p in (self.override_for(t) or {}).get("r6_parts") or []:
                rows = self._r6_rows(p.get("rows"))
                if not p.get("id") or not rows or any(x["table_id"] == p["id"] for x in self.tj["tables"]):
                    self.ctx.internal_errors.append(f"{self.doc_id} {t['table_id']}: r6_parts entry without id or rows, or the id exists: not applied")
                    continue
                own = B.MAPPING_OVERRIDES.get(f"{self.doc_id}|{p['id']}") or {}
                keep = rows | set(own.get("header_rows") or [])
                nc = len(t["cells"][0]) if t["cells"] else 0
                cells = [list(row) if (i + 1) in keep else [""] * nc for i, row in enumerate(t["cells"])]
                new.append(dict(t, table_id=p["id"], cells=cells, continues=None, r6_part_of=t["table_id"]))
                self._r6_part_rows[p["id"]] = (t["table_id"], rows)
                self.ctx.mappings_corrected["rows of a table with other columns built as a table part of their own (R6 r6_parts)"] += 1
        self.tj = dict(self.tj, tables=new)

    def _r6_read_aliases(self):
        """{label key: (alias as printed, locator)} from the alias tables a person names (r6_alias), read by code from the stored cells."""
        out = {}
        for rule in (self.override_for({"table_id": "*"}) or {}).get("r6_alias") or []:
            t = getattr(self, "by_id", {}).get(rule.get("table"))
            if t is None:
                self.ctx.internal_errors.append(f"{self.doc_id}: r6_alias table {rule.get('table')!r} not found: not applied")
                continue
            a, z = int(rule["label_col"]), int(rule["alias_col"])
            for r, row in enumerate(t["cells"]):
                if max(a, z) > len(row):
                    continue
                ka, kz = self.sc_label_key(row[a - 1]), self.sc_label_key(row[z - 1])
                if ka and kz and ka != kz:
                    out[ka] = (C.ws(row[z - 1]), self.locator(t, r))
                    out[kz] = (C.ws(row[a - 1]), self.locator(t, r))
        if out:
            self.ctx.flags["sample numbers of an alias table read (R6 r6_alias)"] += len(out) // 2
        return out

    def _sc_keys(self, t, clean, row, label, labels, feat_label, dep, dunit, reads):
        keys, dm = super()._sc_keys(t, clean, row, label, labels, feat_label, dep, dunit, reads)
        alias = getattr(self, "_r6_alias", {}) or {}
        for k in list(keys):
            if k[0] == "L" and k[1] in alias:
                ka = self.sc_label_key(alias[k[1]][0])
                if ka and ("L", ka) not in keys:
                    keys.append(("L", ka))
        return keys, dm

    def sc_same_sample(self, t, label, labels, feat_label, dep, dunit, reads, clean=None, row=None, vals=None):
        """(R6 2026-10-29, literature_631, Mahony 2015 Appendix G 'MM12-125') a value the source computed (a 'derived_cols' column: the pore-water
        age of the depositional model) is no measurement of the sample and cannot contradict its date in another table: it no longer keeps the
        same field sample apart (18 Appendix G samples were second copies without a position)."""
        _t, cl = self.__dict__.get("_r4_table") or (None, None)
        der = {e["variable"] for e in (cl or {}).get("columns") or [] if e.get("r5_derived")}
        if vals and der:
            vals = {k: v for k, v in vals.items() if k not in der}
        return super().sc_same_sample(t, label, labels, feat_label, dep, dunit, reads, clean=clean, row=row, vals=vals)

    _R6_CODE = re.compile(r"^[A-Za-z0-9]+(?:[-‐–][A-Za-z0-9]+)+$")

    def review_rows(self, t):
        """(R6 2026-10-29, literature_696, Duguay 2013 Table K5) the coordinate review names its rows; a row it does not name takes the entry of
        the row above, and so the rows of borehole 78-A-40 took the entry of 78-A-51 (R6 point, 33 km off). An entry whose place is one borehole
        code ('78-A-51') is not given to a row that prints another code of the same form: that row is placed by its own label (Table 4.1). This
        holds for rows the review names as well: the review rows of p354 were written against a grid one row longer (78-A-62 8.7-8.8 m took
        the 78-A-51 entry)."""
        out = super().review_rows(t)
        if not out:
            return out
        for r, v in list(out.items()):
            if v is None or r >= len(t["cells"]):
                continue
            code = C.ws(v.get("site_label_as_given") or "")
            if not self._R6_CODE.match(code) or not re.search(r"\d", code):
                continue
            cells = [C.ws(x) for x in t["cells"][r] if C.ws(x)]
            same = [x for x in cells if self._R6_CODE.match(x) and B._shape(x) == B._shape(code)]
            if same and code not in same:
                out[r] = None
                self.ctx.flags["coordinate review entry of another borehole not carried to this row (R6)"] += 1
        return out

    def guard_variables(self, t, clean, cols):
        """r6_ocr_digits (a person's flag for a typewritten scan whose text layer is an OCR without the ocr_text flag: GSC 85-11): the letters
        read for digits in its value cells are repaired (B.ocr_digits, with a note)."""
        out = super().guard_variables(t, clean, cols)
        if (clean.get("override") or {}).get("r6_ocr_digits"):
            out = [dict(e, r6_ocr_digits=True) for e in out]
        return out

    def resolve_positions(self, t, clean):
        """r6_skip_position_cols [cols]: a person says the printed positions of these columns cannot be read (Pumple 2016 p214: the narrow cells
        print '54', '55', '57', '58' and the text layer holds '54', '555', '587', '518' for BH12B 545-583 cm; R6 literature_564): no position is
        read from them; the rows keep the depth their labels print."""
        specs = super().resolve_positions(t, clean)
        skip = {B._col(c) for c in (clean.get("override") or {}).get("r6_skip_position_cols") or []}
        if skip:
            n0 = len(specs)
            specs = [s_ for s_ in specs if not ({s_.get("top_col"), s_.get("bottom_col"), s_.get("value_col")} & skip)]
            if len(specs) < n0:
                self.ctx.flags["position columns a person says cannot be read: not used (R6 r6_skip_position_cols)"] += 1
        return specs

    def guard_columns(self, t, clean):
        """r6_heading_from 'p290t1' (R8 2026-10-29, Henkemans 2016 Appendix B): the headings of this data grid were extracted as a grid of their
        own on the same page, so the grid has no heading rows; the columns a person named from that heading grid are not dropped as 'no printed
        heading' (the heading grid is the printed heading)."""
        src = (clean.get("override") or {}).get("r6_heading_from")
        hd = getattr(self, "by_id", {}).get(src) if src else None
        if hd is not None and hd.get("page") == t.get("page") and not clean.get("header_rows") and not clean.get("inherited_from"):
            clean["inherited_from"] = src
            try:
                return super().guard_columns(t, clean)
            finally:
                clean.pop("inherited_from", None)
                self.ctx.flags["headings of a data grid printed in the grid above it (R8 r6_heading_from)"] += 1
        return super().guard_columns(t, clean)

    def _sce_wrapped_groups(self, t, clean):
        """(R6 2026-10-29, BzPM 0550 Appendix 5-3) a feature column a person names holds one place per row: 'Olenyekskaya Channel - site 1'
        over 'Olenyekskaya Channel' / 'Tumatskaya Channel' / 'Samoylov' are four places, not one name printed over four lines."""
        if (clean.get("override") or {}).get("r6_no_wrap"):        # a person's flag: the feature cells are one place each
            return {}
        return super()._sce_wrapped_groups(t, clean)

    def _r4_remember(self, t, clean):
        """(R6) rows the table skips (skip_rows: the rows of its r6_parts, statistics) are not remembered as printed rows of this table, else
        the part's own rows were taken for repeats of them and not loaded (Akkani 16-M-93, 16-M-94)."""
        skip = set(clean.get("skip_rows") or [])
        if skip and t.get("cells"):
            nc = len(t["cells"][0])
            t = dict(t, cells=[[""] * nc if (i + 1) in skip else row for i, row in enumerate(t["cells"])])
        return super()._r4_remember(t, clean)

    # ---- features and positions ----
    def sc_group_key(self, t, clean, row, key, id_col, rowwise):
        f = (clean.get("override") or {}).get("r6_feature")
        if isinstance(f, str) and f.strip():
            self.ctx.flags["feature of the table named by a person (R6 r6_feature)"] += 1
            return f.strip()
        return super().sc_group_key(t, clean, row, key, id_col, rowwise)

    _R6_JUNK_LEAD = re.compile(r"^\s*(?:[-‐−–~∼,.]\s*)+(?=\d)")

    def read_position(self, spec, row, comma):
        """OCR tables (GSC 85-11): letters read for digits in a depth cell ('2S0-260' was read as 0-260, 'lS0-160' not at all) and the '~' of an
        approximate depth read as a dash or dots ('-120', '-- 60', ',,...., 200' for '~120', '~ 60', '~200'; a depth below the surface is never
        negative) are repaired before the reading; the note says how."""
        t, _cl = self.__dict__.get("_r4_table") or (None, None)
        if not (t and (t.get("ocr_text") or ((_cl or {}).get("override") or {}).get("r6_ocr_digits"))) or spec.get("label"):
            return super().read_position(spec, row, comma)
        row2, notes, approx = list(row), [], False
        for k in ("top_col", "bottom_col", "value_col"):
            c = spec.get(k)
            if not c or c - 1 >= len(row2):
                continue
            g = C.ws(row2[c - 1])
            g2, why = B.ocr_digits(g)
            if why:
                notes.append(why)
            if spec.get("axis", "").startswith("depth") and self._R6_JUNK_LEAD.match(g2) and not re.match(r"^\s*-?\d+(?:[.,]\d+)?\s*-\s*\d", g2):
                g3 = self._R6_JUNK_LEAD.sub("", g2)
                notes.append(f"OCR text {g!r}: the mark before the number is the '~' of an approximate depth (a depth below the surface is never "
                             f"negative): read as ~{g3}")
                g2, approx = g3, True
            row2[c - 1] = g2
        d = super().read_position(spec, row2, comma)
        if d is not None and notes:
            d = dict(d, r5_note="; ".join(x for x in (d.get("r5_note"), *notes) if x))
            if approx:
                d["approx"] = True
            self.ctx.flags["OCR depth cells repaired before reading (R6)"] += 1
        return d

    @staticmethod
    def depth_contradicts(printed, lab_d, unit_p, unit_l):
        """The base test, and (R6 2026-10-29, literature_564, Pumple 2016 p214) a label that prints only the bottom of the core run the sample
        was cut from ('BH12B-545-16-3bot'): a printed depth below that bottom, or a printed depth that is the leading digits of it and under a
        fifth of it (the narrow cell cut '545' to '54'), contradicts the label."""
        if lab_d.get("top") is None and lab_d.get("bottom") is not None and lab_d.get("basis") == "inferred":
            fp, fl = B._UNIT_M.get(unit_p), B._UNIT_M.get(unit_l)
            v = printed.get("value") if printed.get("value") is not None else printed.get("bottom")
            if fp is None or fl is None or v is None:
                return False
            run = lab_d["bottom"] * fl
            x = v * fp
            cut = x < 0.2 * run and str(int(round(lab_d["bottom"]))).startswith(f"{v:g}".split(".")[0]) and float(v).is_integer()
            return x > run * 1.005 + 1e-9 or cut
        return B.DocBuilder.depth_contradicts(printed, lab_d, unit_p, unit_l)

    def build_table(self, t, clean, linked):
        """The SC build, then the positions a person states for the samples (r6_fixed_position) and the extract note (r6_basis_note)."""
        b, n = super().build_table(t, clean, linked)
        if b is None:
            return b, n
        ovr = clean.get("override") or {}
        for rule in ovr.get("r6_fixed_position") or []:
            self._r6_fixed_position(b, rule)
        bn = ovr.get("r6_basis_note")
        if isinstance(bn, list):                         # a rule of literature_load_rules.csv arrives as a one-item list
            bn = bn[0] if bn else None
        if isinstance(bn, dict) and bn.get("note"):
            for s in b.d.get("sample", []):
                if bn.get("material") and (s.get("material_type_code") or "").startswith("MAT_WATER"):
                    s["note"] = "; ".join(x for x in (s.get("note"), f"material {bn['material']}: {C.ws(bn.get('why') or bn['note'])[:200]} (before: "
                                                                      f"{s['material_type_code']})") if x)[:900]
                    s["material_type_code"] = bn["material"]
            n_ = 0
            for m in b.d.get("measurement", []):
                if bn.get("head") and not re.search(bn["head"], m.get("variable_as_given") or ""):
                    continue                                 # only the extract columns of the table ('head': regex on the printed heading)
                m["qc_note"] = " | ".join(x for x in (m.get("qc_note"), f"[extract_basis] {C.ws(bn['note'])[:300]}") if x)[:900]
                n_ += 1
            self.ctx.flags["values of an extract: basis note (R6 r6_basis_note, PI R06)"] += n_
        return b, n

    def _r6_fixed_position(self, b, rule):
        if rule.get("quote") and not self.idx.has_quote(str(rule["quote"]), rule.get("page"))[0]:
            self.ctx.internal_errors.append(f"{self.doc_id}: r6_fixed_position quote not found in the document: not applied")
            return
        axis = rule.get("axis") or "depth_below_surface"
        have = {(p["sample_id"], p["axis"]) for p in b.d.get("position", [])}
        occ_of = {}
        for o in b.d.get("occurrence", []):
            if o.get("entity_kind") == "sample":
                occ_of.setdefault(o["entity_id"], o["occurrence_id"])
        src = f"p{rule.get('page') or '?'}: {C.ws(rule.get('quote') or '')[:160]!r}" if rule.get("quote") else ""
        for s in b.d.get("sample", []):
            if (s["sample_id"], axis) in have or not re.search(rule.get("rx") or "", s.get("label") or "") or s["sample_id"] not in occ_of:
                continue
            spec = {"axis": axis, "unit": rule.get("unit") or "m", "how": "a person's rule (r6_fixed_position)",
                    "note": f"{C.ws(rule.get('why') or '')[:200]} {src}".strip()}
            d = {"top": rule.get("top"), "bottom": rule.get("bottom"), "value": rule.get("value")}
            n0 = len(b.d.get("position", []))
            self.add_position(b, s["sample_id"], occ_of[s["sample_id"]], spec, d, None)
            ps = b.d.get("position", [])
            if len(ps) > n0 and rule.get("reference"):
                ps[-1]["reference"] = f"{C.ws(rule['reference'])} ({src})"[:400]
            self.ctx.flags["positions the document states outside the table (R6 r6_fixed_position)"] += 1

    # ---- material, ice form ----
    # (R6 2026-10-29, literature_528/637/660, Mahony 2015 Appendix A) a table of dates whose rows also print the laboratory code is a dating
    # table: before, the lab-code column made Appendix A count as the samples' own material table, so the dated fraction ('peat', 'grass',
    # 'shrub twigs') became the material of the hand or core sample
    _DATING_VARS = B.DocBuilder._DATING_VARS | {"lab_code"}
    _R6_PEAT_ITSELF = re.compile(r"(?i)^\s*(?:peat|peaty\s+material)\s+(?:lens(?:es)?|inclusions?)\s*,?\s*$")

    def _r4_row_material(self, t, clean, row, cols, mat):
        """(R6 2026-10-29, literature_646 BzPM 0489 Mak-Ovrag 'peat lens', literature_582 BzPM 0550 'peat inclusion') a lithology cell that is
        only 'peat lens' / 'peat inclusion', in a row that names no mineral, describes the sample itself (the lens was sampled): MAT_ORG. With
        another description ('lake deposit, peat inclusion') the peat is a part of a mineral sample, as before."""
        got = super()._r4_row_material(t, clean, row, cols, mat)
        if got[0] is not None or mat == "MAT_CORE":
            return got
        meas = {e["col"] - 1 for e in cols}
        texts = [C.ws(x) for i, x in enumerate(row["cells"]) if i not in meas and C.ws(x) and not B._is_value_cell(x)]
        hit = next((x for x in texts if self._R6_PEAT_ITSELF.match(x)), None)
        if hit and not _R4_MIN_WORDS.search(" ".join(x for x in texts if x != hit)):
            self.ctx.flags["a peat lens or inclusion that is the sample itself: MAT_ORG (R6)"] += 1
            return "MAT_ORG", f"the row's sample is {hit!r} itself (no mineral named)"
        return got

    def _r6_carbon(self, label):
        """The total or organic carbon (%) the document prints for this sample in any table (label key) -> (value, variable, table) or None."""
        if "_r6_c" not in self.__dict__:
            out = {}
            for tid, cl in self.accepted.items():
                t = self.by_id.get(tid)
                idc = cl.get("id_col")
                if t is None or not idc:
                    continue
                for e in cl.get("columns") or []:
                    if e.get("variable") not in ("total_carbon", "total_organic_carbon") or "%" not in (e.get("unit") or e.get("header") or "%"):
                        continue
                    for r, rw in enumerate(t["cells"]):
                        if (r + 1) in set(cl.get("header_rows") or []) or max(idc, e["col"]) > len(rw):
                            continue
                        k = self.sc_label_key(rw[idc - 1])
                        n = C.norm_number(rw[e["col"] - 1])
                        if k and n["kind"] == "value":
                            try:
                                out.setdefault(k, (float(n["text"]), e["variable"], self.printed_label(t) or tid))
                            except ValueError:
                                pass
            self._r6_c = out
        return self._r6_c.get(self.sc_label_key(label) or "")

    # (R7 2026-10-29, fixcheck_020, Mahony 2015 Appendix A 'DF10-37b', 'MM13-41a', 'MM13-44b'): a label of a table of dates that is the label
    # of a sample of the document plus one lower-case letter is a second date of that field sample: the field sample's own material and
    # carbon decide (authors' decision I), and its position is copied (derived). Before, 'DF10-37b' took the dated 'grass' (MAT_REMAINS) and no
    # height, while 'DF10-37' (hand sample, %C 3.17, 8.50 m) is MAT_SED
    _R7_LETTER_SUB = re.compile(r"^(.*\d)\s*([a-z])$")

    def _r7_parent(self, label):
        """(parent label, its key) when label = a sample label of a table that is not a table of dates + one lower-case letter, and the
        label itself is not printed there; else None"""
        m = self._R7_LETTER_SUB.match(C.ws(label or ""))
        if not m:
            return None
        own = self.sc_own_materials()
        k, pk = self.sc_label_key(label), self.sc_label_key(m.group(1))
        if not pk or pk not in own or (k and k in own):
            return None
        return m.group(1), pk

    def sc_register(self, t, clean, row, sid, sf_id, label, labels, feat_label, dep, dunit, reads, vals=None):
        super().sc_register(t, clean, row, sid, sf_id, label, labels, feat_label, dep, dunit, reads, vals=vals)
        k = self.sc_label_key(label) if label else None
        if k:
            self.__dict__.setdefault("_r7_key_of", {}).setdefault(sid, k)
        par = self._r7_parent(label) if label and clean is not None and self.sc_dating_table(clean) else None
        if par:
            self.__dict__.setdefault("_r7_children", {}).setdefault(par[1], []).append((sid, C.ws(label), par[0]))

    def add_position(self, b, sid, occ, spec, d, zero):
        n0 = len(b.d.get("position", []))
        super().add_position(b, sid, occ, spec, d, zero)
        if len(b.d.get("position", [])) <= n0:
            return
        k = (self.__dict__.get("_r7_key_of") or {}).get(sid)
        done = self.__dict__.setdefault("_r7_child_pos", set())
        for csid, clab, plab in (self.__dict__.get("_r7_children") or {}).get(k, []) if k else []:
            if (csid, spec["axis"]) in done or csid == sid:
                continue
            done.add((csid, spec["axis"]))
            why = f"the position of the field sample {plab!r}: {clab!r} is a second date of it in a table of dates (R7)"
            d2 = dict(d, basis="derived", derivation=((d.get("derivation") + "; ") if d.get("derivation") else "") + why)
            super().add_position(b, csid, occ, dict(spec, note=(f"{spec.get('note')}; " if spec.get("note") else "") + why), d2, zero)
            self.ctx.flags["position of the field sample copied to its second date (R7)"] += 1

    def sc_material(self, t, clean, row, cols, mat, note, scope, label):
        mat, note, form = super().sc_material(t, clean, row, cols, mat, note, scope, label)
        par = None
        if self.sc_dating_table(clean) and label and not (note and "this table dates a fraction of it" in note) and                 mat in ("MAT_SED", "MAT_ORG", "MAT_CORE", "MAT_REMAINS") and not (row.get("rule") or {}).get("material") and                 not (scope and scope.startswith("water")):
            par = self._r7_parent(label)
            if par:
                own = self.sc_own_materials()[par[1]]
                note = (f"material {own[0]}: {C.ws(label)!r} is a second date of the field sample {par[0]!r}; the sample's own material in {own[2]} "
                        f"({own[1][:40]!r}); this table dates a fraction of it (before: {mat}; R7)")
                mat = own[0]
                self.ctx.flags["second date of a field sample (label + letter): the field sample's material (R7)"] += 1
        if self.sc_dating_table(clean) and note and "this table dates a fraction of it" in note and mat in ("MAT_CORE", "MAT_SED"):
            c = self._r6_carbon(label) or (self._r6_carbon(par[0]) if par else None)
            if c and c[0] < ORG_OC_PCT:
                # (R6, authors' decision I) the hand or core sample with its measured carbon below the cut is mineral: MAT_SED (total carbon is an upper
                # bound of the organic carbon)
                note = f"{note}; material MAT_SED: {c[1]} of the sample {c[0]:g} % < {ORG_OC_PCT:g} % ({c[2]}; PI decision I)"
                mat = "MAT_SED"
                self.ctx.flags["sample of a dated fraction: its own carbon below the cut -> MAT_SED (R6, PI I)"] += 1
        lab = C.ws(label)
        if form and "(the caption)" in form[1] and not re.search(r"\*\s*$", lab):
            word = form[1].split(" (the caption)")[0].strip("'\"")
            blob = C.ws(B.table_text(t))
            if re.search(rf"(?i)(?:\*|asterisk)[^.]{{0,100}}{re.escape(word)}|{re.escape(word)}[^.]{{0,100}}(?:\*|asterisk)", blob):
                # (R6 2026-10-29, literature_642, Semenov 2020) '* tabular ground ice samples are marked with an asterisk' names the form of the
                # STARRED rows only; an unmarked row does not take it
                form = None
                self.ctx.flags["ice form of a footnote for starred rows not given to unmarked rows (R6)"] += 1
        for rule in (clean.get("override") or {}).get("r6_form") or []:
            if mat in ("MAT_ICE", "MAT_WATER_MELT") and re.search(rule.get("rx") or "", lab):
                form = (rule["form"], f"{lab!r}: {C.ws(rule.get('why') or '')[:160]}")
                self.ctx.flags[f"ice form by a person's label rule: {rule['form']} (R6 r6_form)"] += 1
                break
        return mat, note, form

    # ---- values ----
    def add_measurement(self, b, t, r, e, var, pv, unc, notes, sid, occ, loc_row):
        n0 = len(b.d.get("measurement", []))
        super().add_measurement(b, t, r, e, var, pv, unc, notes, sid, occ, loc_row)
        ms = b.d.get("measurement", [])
        if len(ms) <= n0:
            return
        m = ms[-1]
        if m["variable_code"] == "radiocarbon_age" and not m.get("unit_as_given") and m.get("unit_norm") in (None, "dimensionless"):
            # (R6 2026-10-29, literature_647, Griffing 2020 '32540±270' under 'Radiocarbon Age'): a conventional 14C age is in 14C yr BP by
            # definition; before it was left without value_norm (unit 'dimensionless')
            m["unit_norm"], m["normalisation"] = "yr_BP", "identity: a conventional 14C age is in 14C yr BP by definition (no unit printed)"
            for a, z in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
                m[z] = m.get(a)
            self.ctx.flags["14C ages printed without a unit: 14C yr BP (R6)"] += 1
        self._r6_footnotes(t, m)

    def _r5_is_dated(self, t, r, e, rule):
        """The round-5 test, and (R6 2026-10-29, literature_504, Mahony 2015 p199 bold rows) a dated sample whose label in the table of dates
        carries a sub-sample number ('MM12-LH2-259-09' in Appendix A for 'MM12-LH2-259' of Appendix D, 22,720 cal yr BP in both): the same
        value under the label followed by '-' and at most three digits is the date of this sample, not an interpolated age."""
        if super()._r5_is_dated(t, r, e, rule):
            return True
        got = (self.__dict__.get("_r5_dated") or {}).get(tuple(rule.get("dated_in") or ()))
        _t, clean = self.__dict__.get("_r4_table") or (None, None)
        idc = (clean or {}).get("id_col")
        if not got or not idc:
            return False
        raw = C.ws(t["cells"][r][idc - 1])
        lab = C.squash(raw)
        val = re.sub(r"[\s,]", "", C.ws(t["cells"][r][e["col"] - 1]))
        if not lab or not val:
            return False
        hit = any(tok == val and l2 != lab and l2.startswith(lab) and re.fullmatch(r"\d{1,3}", l2[len(lab):]) for l2, tok in got)
        if hit:
            self.ctx.flags["dated sample found under its sub-sample number in the table of dates (R6)"] += 1
        return hit

    def _r6_footnotes(self, t, m):
        """(R6 2026-10-29, literature_636/589 Liebmann 2024 'a/b composite sample of ...', literature_610 Murton 2021 'c ... relocated material')
        A footnote mark stripped from the cell whose footnote says the value is of a composite, an estimate (or calculation), or of reworked
        material: composite or reworked -> questionable, estimate -> is_derived; the footnote as printed goes into the note."""
        marks = re.findall(r"footnote mark '([^']{1,3})' stripped", m.get("qc_note") or "")
        if not marks:
            return
        if "_r6_notes_of_page" not in self.__dict__:
            self._r6_notes_of_page = {}
        pg = t.get("page")
        if pg not in self._r6_notes_of_page:
            self._r6_notes_of_page[pg] = " ".join(C.ws(x.get("notes") or "") + " " + C.ws(x.get("caption") or "")
                                                  for x in self.tj["tables"] if x.get("page") == pg)
        blob = C.ws(B.table_text(t)) + " " + self._r6_notes_of_page[pg]
        for mk in dict.fromkeys(marks):
            hits = []
            # the mark before its footnote, spaced ('b composite sample of ...') or glued after a sentence end ('... (2020). cinterpreted as
            # relocated material ...', Murton 2021 p11)
            for fm in re.finditer(rf"(?:^|[\s.;,)*]){re.escape(mk)}\s*[):.=]?\s+([^.;]{{3,200}})|(?:^|[.;)]\s+){re.escape(mk)}(?=[A-Za-z]{{4}})([^.;]{{3,200}})",
                                  blob):
                txt = re.split(r"\s[a-h*]\s+(?=[A-Za-z])", fm.group(1) or fm.group(2))[0].strip()
                kind = next((k for k, rx in _R6_FOOTNOTE_KIND if rx.search(txt)), None)
                if kind:
                    hits.append((kind, txt))
            if len({k for k, _ in hits}) != 1:
                continue                                     # no footnote of these kinds, or two readings: nothing assumed
            kind, txt = hits[0]
            note = f"[footnote_{kind}] footnote {mk!r}: {txt[:200]!r}"
            if kind == "derived":
                m["is_derived"] = 1
                m["derivation"] = (f"footnote {mk!r} of the source: {txt[:300]}")[:600]
            elif m["qc_flag"] != "questionable":
                self.ctx.qa_flagged_n += 1
                m["qc_flag"] = "questionable"
            m["qc_note"] = " | ".join(x for x in (m.get("qc_note"), note) if x)[:900]
            self.ctx.flags[f"footnote marks a {kind} value (R6)"] += 1


B.OVERRIDE_EXTRA |= DocBuilderR6.R6_FIELDS                  # person fields of the round-6 builder, never fields of the model's mapping


# ================================================================================================================
# sitefix: the coordinate review of the literature sites (agent E, hpc/literature_site_corrections.csv) -> the table rows it applies to
# ================================================================================================================
_OLD_LOC = re.compile(r"^(?:(d\d+) )?(?:p(\d+)|xml) table (\d+) row (\d+)$")
# since 2026-10-16 the loader writes 'p19 Table 2.1 [grid 1] row 2' (same grid and row numbers): both forms are read (2026-10-22)
_NEW_LOC = re.compile(r"^(?:(d\d+) )?(?:p(\d+)|xml) .*? \[grid (\d+)\] row (\d+)$")


def _sq(s):
    return re.sub(r"[\W_]+", "", (s or "").casefold())


def cmd_sitefix(args):
    """The review file names its places by the STORED site name and a free label (a feature label, sample labels or prefixes, 'row 3 of p214',
    'p185 table'), which the load step renames (2026-10-16). This command resolves every review row to the samples of the database it was
    written against (read only) and writes their table rows -> hpc/extract_site_corrections_rows.csv: source_id, part, page, grid, row,
    sample_label, review_line. extract_tables_load.py applies the review by table row. Run it again only if the review file changes, against a
    database built with the locators of that review (before 2026-10-16: 'p7 table 1 row 3')."""
    db = Path(args.db) if args.db else C.psdb() / "db" / "psdb.gpkg"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rev = list(csv.DictReader(open(C.psdb() / "hpc" / "literature_site_corrections.csv", encoding="utf-8-sig")))
    srcs = sorted({r["source_id"] for r in rev})
    cand = defaultdict(list)                  # (source, squash(site name)) -> [sample dict]
    q = f"""SELECT o.source_id, st.name, st.lat, st.lon, s.sample_id, s.label, sf.label_as_given, o.source_locator, o.extra_as_given
            FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id AND o.entity_kind = 'sample'
            JOIN sampling_feature sf ON sf.sf_id = s.sf_id JOIN site st ON st.site_id = sf.site_id
            WHERE o.source_id IN ({','.join('?' * len(srcs))}) AND o.match_assertion_id IS NULL"""
    for src, name, la, lo, sid, lab, sfl, loc, extra in con.execute(q, srcs):
        m = _OLD_LOC.match(loc or "") or _NEW_LOC.match(loc or "")
        if not m:
            continue
        cand[(src, _sq(name))].append({"sid": sid, "label": lab or "", "sf": sfl or "", "lat": la, "lon": lo, "part": m.group(1) or "",
                                       "page": int(m.group(2)) if m.group(2) else None, "grid": int(m.group(3)), "row": int(m.group(4)),
                                       "table": ((json.loads(extra or "{}") or {}).get("table") or "")})
    by_site = defaultdict(list)
    for i, r in enumerate(rev):
        try:
            cur = (float(r["current_lat"]), float(r["current_lon"]))
        except ValueError:
            cur = None
        by_site[(r["source_id"], _sq(r["site_name_as_stored"]), cur)].append(i)
    assign, report, diag = {}, Counter(), []

    def matches(r, pool):
        lab = r["site_label_as_given"]
        if not lab.strip() or re.search(r"(?i)^all\b|all features", lab):
            return list(pool), 0
        pages = {int(x) for x in re.findall(r"\bp(\d{1,4})\b", lab)}
        rows = {(int(a), int(b)) for a, b in re.findall(r"row (\d+) of p(\d+)", lab)}
        if rows:
            return [s for s in pool if (s["row"], s["page"]) in rows], 1
        out = []
        mt = re.search(r"(Table [\w.-]+)\)?:?\s*rows? (\d+)\.?\s*-\s*(\d+)", lab)
        if mt:                                       # 'Table 8.1 rows 7-19', '(Table 10): rows 1.-10..': rows of the table with that number
            lo, hi = int(mt.group(2)), int(mt.group(3))
            return [s for s in pool if _sq(s["table"]) == _sq(mt.group(1)) and lo <= s["row"] <= hi], 1
        toks = []
        for tok in [x.strip() for x in re.split(r";", lab) if x.strip()]:
            tok = re.sub(r"^Table [\w.-]+:\s*", "", tok)               # 'Table K6: 78-A-57'
            mtab = re.match(r"(.*?)\s*\(Tables ([^)]*)\)\s*$", tok)       # 'Ogilvie River (Tables D1, D3, D4)'
            if mtab:
                toks += [f"{mtab.group(1)} (Table {x.strip()})" for x in re.split(r",|and", mtab.group(2)) if x.strip()]
                continue
            mr = re.match(r"^(.*?)(\d+)\.\.(\d+)$", tok)                  # 'LB-S3-12..15'
            if mr and int(mr.group(3)) - int(mr.group(2)) < 200:
                toks += [f"{mr.group(1)}{k}" for k in range(int(mr.group(2)), int(mr.group(3)) + 1)]
                continue
            toks.append(tok)
        for tok in toks:
            mp = re.match(r"(.*\S)\s+p(\d+)$", tok)           # 'Old Crow Flats (table 1) p196': that feature on that page
            if mp:
                exact = [s for s in pool if _sq(s["sf"]) == _sq(mp.group(1)) and s["page"] == int(mp.group(2))]
            else:
                exact = [s for s in pool if _sq(s["sf"]) == _sq(tok) or _sq(s["label"]) == _sq(tok)]
            if exact:                                # 'Herschel Island (Table 3.1)' is that feature, not every 'Herschel Island ...'
                out += exact
                continue
            base = re.sub(r"\s*\(.*\)\s*$", "", tok).strip()
            globs = [g for g in re.findall(r"([\w./-]+)\*", tok) if _sq(g)]
            m = re.match(r"(?i)^sample (\S+)", base)
            for s in pool:
                if (_sq(base) and (_sq(s["sf"]) == _sq(tok) or _sq(s["sf"]) == _sq(base) or _sq(s["label"]) == _sq(base)))                         or (m and _sq(s["label"]) == _sq(m.group(1)))                         or any(_sq(s["label"]).startswith(_sq(g)) or _sq(s["sf"]).startswith(_sq(g)) for g in globs)                         or (len(_sq(base)) >= 3 and (re.match(re.escape(base) + r"(?:[\s/(_.-]|$)", s["label"], re.I)
                                                     or re.match(re.escape(base) + r"(?:[\s/(_.-]|$)", s["sf"], re.I))):
                    out.append(s)
        if not out and pages:
            out = [s for s in pool if s["page"] in pages]
        return out, 2
    for key, idxs in by_site.items():
        src, nm, cur = key
        pool = [s for s in cand.get((src, nm), []) if cur is None or (abs(s["lat"] - cur[0]) < 1e-4 and abs(s["lon"] - cur[1]) < 1e-4)]
        if not pool:
            report["review rows whose stored site is not found"] += len(idxs)
            continue
        if len(idxs) == 1:
            for s in pool:
                assign[s["sid"]] = (idxs[0], s, 9)
            report["review rows applied to their whole stored site"] += 1
            continue
        for i in idxs:
            hit, spec = matches(rev[i], pool)
            report["review rows matched to samples" if hit else "review rows of a split site matched to no sample"] += 1
            if not hit:
                diag.append(["row_unmatched", src, rev[i]["site_name_as_stored"], rev[i]["site_label_as_given"], i + 2, "", "", ""])
            for s in hit:                            # the most specific row wins (fewest samples)
                if s["sid"] not in assign or len(hit) < assign[s["sid"]][2]:
                    assign[s["sid"]] = (i, s, len(hit))
        left = [s_ for s_ in pool if s_["sid"] not in assign]
        conf = [i for i in idxs if rev[i]["basis"].startswith("document_") and cur and rev[i]["proposed_lat"]
                and abs(float(rev[i]["proposed_lat"]) - cur[0]) < 1e-4 and abs(float(rev[i]["proposed_lon"]) - cur[1]) < 1e-4]
        if left and len(conf) == 1:                  # samples the review does not name, at a stored point that one review row confirms
            for s_ in left:
                assign[s_["sid"]] = (conf[0], s_, 10 ** 6)
            report["samples of split sites given the review row that confirms the stored point"] += len(left)
            left = []
        report["samples of split sites left without a review row"] += len(left)
        for s_ in left:
            diag.append(["sample_left", src, nm, s_["sf"], "", s_["label"], s_["page"], s_["grid"]])
    out_p = C.psdb() / "hpc" / "extract_site_corrections_rows.csv"
    with open(out_p, "w", newline="", encoding="utf-8") as fo:
        w = csv.writer(fo)
        w.writerow(["source_id", "part", "page", "grid", "row", "sample_label", "review_line"])
        for sid, (i, s, _) in sorted(assign.items(), key=lambda kv: (rev[kv[1][0]]["source_id"], kv[1][1]["part"], kv[1][1]["page"] or 0, kv[1][1]["grid"], kv[1][1]["row"])):
            w.writerow([rev[i]["source_id"], s["part"], s["page"] or "", s["grid"], s["row"], s["label"], i + 2])
    with open(C.out_dir() / "extract_site_corrections_unresolved.csv", "w", newline="", encoding="utf-8") as fo:
        csv.writer(fo).writerows([["kind", "source_id", "site", "label_or_feature", "review_line", "sample_label", "page", "grid"]] + diag)
    report["review rows"] = len(rev)
    report["samples assigned"] = len(assign)
    print(json.dumps(dict(report), indent=1))
    return 0


# ================================================================================================================
# status and CLI
# ================================================================================================================
def cmd_status(args):
    work, out = C.work_dir(), C.out_dir()
    n_t = len(list((work / "tables").glob("*.json"))) if (work / "tables").exists() else 0
    n_m = len(list((work / "mappings").glob("*.jsonl"))) if (work / "mappings").exists() else 0
    lines = 0
    for f in (work / "mappings").glob("*.jsonl") if (work / "mappings").exists() else []:
        lines += sum(1 for _ in open(f, encoding="utf-8"))
    print(json.dumps({"work_dir": str(work), "documents_with_tables_file": n_t, "documents_with_mapping_file": n_m, "mapping_records": lines,
                      "summaries": sorted(p.name for p in out.glob("summary_extract_tables*.json"))}, indent=1))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["tables", "map", "build", "status", "sitefix"])
    ap.add_argument("--docs", default="", help="comma list of document ids (LIT-... or corpus:id): exactly these, whatever the screening said")
    ap.add_argument("--corpus", action="append", help=CORPUS_HELP)
    ap.add_argument("--corpora-only", default="", help="comma list of corpus names to keep")
    ap.add_argument("--doc-list", action="append", help="extra CSV with doc_id, corpus, doi, title, authors, year, journal, language, doctype")
    ap.add_argument("--screening", default="", help="screen_fulltext.jsonl (default hpc/out/screen_fulltext.jsonl)")
    ap.add_argument("--screen-answers", default="yes,likely")
    ap.add_argument("--include-unscreened", action="store_true", help="also every text of the corpora that has no screening answer yet")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--max-pages", type=int, default=400)
    ap.add_argument("--doc-seconds", type=int, default=900, help="soft limit per document (stage tables)")
    ap.add_argument("--model", default=os.environ.get("EXTRACT_MODEL", ""))
    ap.add_argument("--max-model-len", type=int, default=16384)
    ap.add_argument("--max-new-tokens", type=int, default=2400)
    ap.add_argument("--no-verify", action="store_true", help="stage map: skip the second question to the model (is the column exactly that variable?)")
    ap.add_argument("--chunk", type=int, default=192)
    ap.add_argument("--max-tables-per-doc", type=int, default=150)
    ap.add_argument("--limit-docs", type=int, default=0)
    ap.add_argument("--dry-run", type=int, default=0, help="stage map: build this many prompts with the real tokenizer, no model, no GPU")
    ap.add_argument("--max-minutes", type=int, default=0, help="stage map: stop starting new chunks after this many minutes")
    ap.add_argument("--db", default="")
    ap.add_argument("--ref-db", default="", help="read-only database for the duplicate check (default: the target database); matches to samples that are not in the target are ignored")
    ap.add_argument("--qa-n", type=int, default=300)
    ap.add_argument("--fail-on-extraction-failures", action="store_true",
                    help="stage build: a mapped sample table that builds nothing (extract_tables_failures.csv) is a problem (exit code 3)")
    ap.add_argument("--retry-truncated", action="store_true",
                    help="stage map: ask again for the tables whose stored mapping was cut by the token limit (use a larger --max-new-tokens)")
    ap.add_argument("--seed", type=int, default=20261013)
    args = ap.parse_args(argv)
    if args.stage == "map" and not args.model:
        args.model = str(C.data() / "models" / "Qwen3-32B")
    return {"tables": cmd_tables, "map": cmd_map, "build": cmd_build, "status": cmd_status, "sitefix": cmd_sitefix}[args.stage](args)


if __name__ == "__main__":
    sys.exit(main())
