"""Row-aware fixes of a cleaned PROBE deposit tree (2026-12-12), after release/clean_deposit.py.

1. Vocabulary terms whose definition is only 'PROVISIONAL' (or 'PROVISIONAL placeholder ...'): the definition becomes
   '<label>. Term of an earlier version of the vocabulary, kept for compatibility.' Applied wherever a term table has
   code + label + definition: probe.gpkg vocab_term, core/vocab_term.csv|parquet, dictionary/vocabulary.csv,
   dictionary/variables.csv, supplement tables S02a and S03a.
2. S06g: the `record` column names unpublished working files; it becomes a plain description.
3. S07h: the `document` column names unpublished fix lists; it becomes a plain description.
4. S07d, S07e: stratum 'fixcheck' becomes 'fix check' (as in the Supplement text).

    python release/clean_deposit_special.py NEW_DIR
"""
import csv, io, os, re, sqlite3, sys

csv.field_size_limit(2**31 - 1)
BARE = re.compile(r"^PROVISIONAL(?: placeholder[^.]*)?$")


def new_def(label):
    label = (label or "").strip()
    label = label[:1].upper() + label[1:] if label else "Term"
    return f"{label}. Term of an earlier version of the vocabulary, kept for compatibility."


def rw_csv(path, fn):
    with open(path, encoding="utf-8", newline="") as fh:
        raw = fh.read()
    rows = list(csv.reader(io.StringIO(raw, newline="")))
    hdr, n = rows[0], 0
    for r in rows[1:]:
        n += fn(hdr, r)
    if n:
        term = "\r\n" if raw[:raw.index("\n")].endswith("\r") else "\n"     # from the header line
        with open(path, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, lineterminator=term).writerows(rows)
    print(f"{os.path.basename(path)}: {n} rows", flush=True)
    return n


def vocab_row(hdr, r):
    if "definition" not in hdr or "label" not in hdr:
        return 0
    d, l = hdr.index("definition"), hdr.index("label")
    if BARE.match(r[d].strip()):
        r[d] = new_def(r[l])
        return 1
    return 0


def vocab_parquet(path):
    import pyarrow as pa, pyarrow.parquet as pq
    t = pq.read_table(path)
    if "definition" not in t.column_names or "label" not in t.column_names:
        return
    comp = pq.ParquetFile(path).metadata.row_group(0).column(0).compression
    d, l = t["definition"].to_pylist(), t["label"].to_pylist()
    out = [new_def(lb) if (x and BARE.match(x.strip())) else x for x, lb in zip(d, l)]
    n = sum(a != b for a, b in zip(d, out))
    if n:
        t = t.set_column(t.column_names.index("definition"), "definition", pa.array(out, type=t["definition"].type))
        pq.write_table(t, path, compression=str(comp).lower())
    print(f"{os.path.basename(path)}: {n} rows", flush=True)


def vocab_gpkg(path):
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(vocab_term)")]
    if "label" not in cols:
        return
    upd = [(new_def(l), rid) for rid, d, l in con.execute("SELECT rowid, definition, label FROM vocab_term")
           if d and BARE.match(d.strip())]
    con.executemany("UPDATE vocab_term SET definition = ? WHERE rowid = ?", upd)
    con.commit()
    con.execute("VACUUM")
    con.close()
    print(f"probe.gpkg vocab_term: {len(upd)} rows", flush=True)


RECORD = [
    (r"PI_decisions_r6_2026-10-29\.md", "decision record of 29 October 2026"),
    (r"BRIEF_FIX_SC\.md", "fix instructions of the source-complete review"),
    (r"BRIEF_SC\.md", "instructions of the source-complete review"),
    (r"AUDIT_REPORT_R4\.md", "report of verification round 4"),
    (r"PI_checks_2026-10-22\.md", "checks of 22 October 2026"),
]


def s06g_row(hdr, r):
    i = hdr.index("record")
    for p, d in RECORD:
        if re.search(p, r[i]):
            r[i] = d
            return 1
    return 0


def doc_desc(doc, rnd):
    base = os.path.basename(doc)
    m = re.match(r"fixes_r\d/([A-Z])\.md$", doc)
    if m:
        return f"fix report, group {m.group(1)}"
    m = re.match(r"fixes_r\d/(\w+)\.md$", doc)
    if m:
        return f"fix report, {m.group(1)}"
    m = re.match(r"reports/fix_([A-Z])_(\w+)\.md$", doc)
    if m:
        return f"fix report {m.group(1)} ({m.group(2)})"
    if doc == "fixes_sc/CROSS.md":
        return "fix report, cross-source"
    if doc == "fixes_sc/LIT_EXTRACT.md":
        return "fix report, literature extraction"
    if base.startswith("AUDIT_REPORT"):
        return "audit report"
    if base.startswith(("FIXES", "round")) or "fixlist" in base:
        return "fix list"
    return "fix report"


def s07h_row(hdr, r):
    i, k = hdr.index("document"), hdr.index("round")
    if r[i].endswith(".md"):
        r[i] = doc_desc(r[i], r[k])
        return 1
    return 0


def strat_row(hdr, r):
    if "stratum" not in hdr:
        return 0
    i = hdr.index("stratum")
    if r[i] == "fixcheck":
        r[i] = "fix check"
        return 1
    return 0


def main(new):
    for root, _, files in os.walk(new):
        for f in files:
            p = os.path.join(root, f)
            if f == "probe.gpkg":
                vocab_gpkg(p)
            elif f in ("vocab_term.csv", "vocabulary.csv", "variables.csv", "S02a_variables.csv", "S03a_vocabulary_terms.csv"):
                rw_csv(p, vocab_row)
            elif f in ("vocab_term.parquet", "vocabulary.parquet", "variables.parquet"):
                vocab_parquet(p)
            elif f == "S06g_pi_decisions.csv":
                rw_csv(p, s06g_row)
            elif f == "S07h_fixes.csv":
                rw_csv(p, s07h_row)
            elif f in ("S07d_agentic_strata.csv", "S07e_error_classes.csv"):
                rw_csv(p, strat_row)


if __name__ == "__main__":
    main(sys.argv[1])
