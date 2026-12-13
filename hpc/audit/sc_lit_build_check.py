""" (source-complete review, 2026-10-28) Build the bundles of a few literature documents with the round-5 builder, WITHOUT any database (no source lookup, no
duplicate links), and report each table's samples, features and any exception with its traceback. Read-only on the stored tables,
mappings and page texts; writes nothing.

    PSDB=... DATA=... python hpc/audit/sc_lit_build_check.py lit__LIT-7856d97397 lit__LIT-be47025d2a ...
"""
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "schema")]

import extract_tables as X                  # noqa: E402
import extract_tables_common as C           # noqa: E402
import extract_tables_llm as LL             # noqa: E402
import extract_tables_load as B             # noqa: E402
import os                                   # noqa: E402
import sqlite3                              # noqa: E402


def main(stems):
    vocab = LL.load_vocab()
    work = C.work_dir()
    ref = os.environ.get("SC_REF_DB")          # read-only: duplicate links as in cmd_build
    con = sqlite3.connect(f"file:{ref}?mode=ro", uri=True) if ref else None
    links = B.load_links(C.psdb() / "harvest_literature" / "data" / "datacite_links.csv") if con else {}
    shared = B.Ctx() if os.environ.get("SC_SHARED_CTX") else None
    for stem in stems:
        tj = C.read_json(work / "tables" / f"{stem}.json")
        meta = tj["doc"]
        tp = tj.get("text_path")
        pages = Path(tp).read_text(encoding="utf-8", errors="replace").split("\f") if tp and Path(tp).exists() else []
        ctx = shared or B.Ctx()
        ctx.gazetteer = B.load_gazetteer(HERE / "extract_site_coordinates.csv")
        ctx.site_review = B.load_site_review(HERE / "literature_site_corrections.csv", HERE / "extract_site_corrections_rows.csv")
        db = X.DocBuilderR5(ctx, meta, tj, pages, X.read_mappings(work, stem))
        db.collect_mappings(vocab)
        db.src = db.source_id()
        linked = None
        if con is not None:
            db.source_bundle(con, None)          # SELECT only: the source id the database has for the DOI
            db._sc_con = con
            ls = B.find_linked_sources(con, meta.get("doi") or "", links)
            if ls:
                cache = B.SampleCache(con)
                cache.prefetch(ls)
                linked = B.LinkedIndex(cache, ls)
                print(f"   linked {sorted(ls)[:4]} {linked.n_samples} samples")
        print(f"== {stem} {meta.get('doi')} accepted {sorted(db.accepted)}")
        for t0 in tj["tables"]:
            cl0 = db.accepted.get(t0["table_id"])
            if not cl0:
                continue
            for t, cl in db.table_parts(t0, cl0):
                try:
                    b, n = db.build_table(t, cl, linked)
                except Exception:
                    print(f"  {t['table_id']}: EXCEPTION\n" + traceback.format_exc(limit=8))
                    continue
                if b is None:
                    print(f"  {t['table_id']}: no bundle")
                    continue
                sf = {f["sf_id"]: f for f in b.d.get("sampling_feature", [])}
                print(f"  {t['table_id']}: {n} rows; " + "; ".join(f"{s['label']} @ {sf.get(s['sf_id'], {}).get('label_as_given')} "
                                                                    f"({sf.get(s['sf_id'], {}).get('lat')}, {sf.get(s['sf_id'], {}).get('lon')}) {s.get('note') or ''}"[:200]
                                                                    for s in b.d.get("sample", [])[:6]))
                for q in b.d.get("qc_issue", [])[:5]:
                    print(f"     qc {q['rule']}: {q['message'][:160]}")
        for e in ctx.internal_errors:
            print("  INTERNAL", e)


def rule_stems():
    """The stored documents that hpc/literature_load_rules.csv names (doc_id or DOI)."""
    want = {d for d, *_ in B.SC_RULES}
    out = []
    for f in sorted((C.work_dir() / "tables").glob("*.json")):
        doc = (C.read_json(f) or {}).get("doc") or {}
        if {(doc.get("doc_id") or "").lower(), (doc.get("doi") or "").lower()} & want:
            out.append(f.stem)
    return out


if __name__ == "__main__":
    main(rule_stems() if sys.argv[1:] == ["--rules"] else sys.argv[1:])
