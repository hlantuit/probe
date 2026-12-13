"""Verify a cleaned PROBE deposit against the original (2026-12-12).

    python release/verify_clean_deposit.py ORIG_DIR NEW_DIR

For every file: same set of files; CSV/TSV same header and row count; Parquet same schema and row count; GeoPackage same
tables, row counts and columns. Every cell that differs must lie in a text column the cleaner may touch
(clean_deposit_text.mode(col) is not None), and is counted per column. Any difference elsewhere (a number, an identifier,
a code, a bibliographic field) is an ERROR. Then the internal terms that remain in the new tree are counted.
Exit status 1 on any ERROR.
"""
import csv, filecmp, hashlib, io, os, re, sqlite3, sys
from collections import Counter

sys.path.insert(0, os.path.dirname(__file__))
import clean_deposit_text as C  # noqa: E402

csv.field_size_limit(2**31 - 1)
HIT = re.compile(r"\bPI decision|\bpi decision|PI to confirm|\bPI request|\bPI scope|coordinator|outgoing/|_backups/|BRIEF_|"
                 r"AUDIT_REPORT|PROVISIONAL|laptop|schema agent|\(SC 20\d\d|\bSC 20\d\d|\(agent|passed to agent|Claude|"
                 r"\bthe PI\b|\bPI 20\d\d|\(R\d-\d\d\)|audit R\d")
errors, report, left = [], [], Counter()


def rows_of(path, delim):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.reader(io.StringIO(fh.read(), newline=""), delimiter=delim))


def scan_left(rel, col, v):
    for m in HIT.finditer(v or ""):
        left[(rel, col, m.group())] += 1


def cmp_csv(o, n, rel, delim):
    a, b = rows_of(o, delim), rows_of(n, delim)
    if a[0] != b[0] or len(a) != len(b):
        errors.append(f"{rel}: header or row count differs ({len(a)} vs {len(b)})")
        return
    hdr, diff = a[0], Counter()
    for ra, rb in zip(a[1:], b[1:]):
        if len(ra) != len(rb):
            errors.append(f"{rel}: a row changed its number of fields")
            return
        for j, (x, y) in enumerate(zip(ra, rb)):
            if x != y:
                diff[hdr[j]] += 1
            if C.mode(hdr[j]):
                scan_left(rel, hdr[j], y)
    for c, k in diff.items():
        if C.mode(c) is None:
            errors.append(f"{rel}: column {c} (never to be cleaned) changed in {k} rows")
    report.append((rel, dict(diff)))


def cmp_parquet(o, n, rel):
    import pyarrow.parquet as pq
    a, b = pq.read_table(o), pq.read_table(n)
    if a.schema != b.schema or a.num_rows != b.num_rows:
        errors.append(f"{rel}: schema or row count differs")
        return
    diff = {}
    for c in a.column_names:
        if not a[c].equals(b[c]):
            x, y = a[c].to_pylist(), b[c].to_pylist()
            k = sum(p != q for p, q in zip(x, y))
            diff[c] = k
            if C.mode(c) is None:
                errors.append(f"{rel}: column {c} (never to be cleaned) changed in {k} rows")
            for v in y:
                if isinstance(v, str):
                    scan_left(rel, c, v)
    report.append((rel, diff))


def cmp_gpkg(o, n, rel):
    con = sqlite3.connect(f"file:{n}?mode=ro", uri=True)
    con.execute(f"ATTACH DATABASE 'file:{o}?mode=ro' AS o")
    tabs = [r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name")]
    tabs_o = [r[0] for r in con.execute("SELECT name FROM o.sqlite_master WHERE type='table' ORDER BY name")]
    if tabs != tabs_o:
        errors.append(f"{rel}: table set differs")
    diff = {}
    for t in tabs:
        if t.startswith("sqlite_"):
            continue
        na = con.execute(f'SELECT count(*) FROM o."{t}"').fetchone()[0]
        nb = con.execute(f'SELECT count(*) FROM main."{t}"').fetchone()[0]
        if na != nb:
            errors.append(f"{rel}: {t} row count {na} -> {nb}")
            continue
        cols = [(r[1], r[2]) for r in con.execute(f'PRAGMA main.table_info("{t}")')]
        for c, typ in cols:
            k = con.execute(f'SELECT count(*) FROM main."{t}" b JOIN o."{t}" a ON a.rowid = b.rowid '
                            f'WHERE a."{c}" IS NOT b."{c}"').fetchone()[0]
            if k:
                diff[f"{t}.{c}"] = k
                if C.mode(c) is None or (typ and typ.upper() != "TEXT" and "CHAR" not in typ.upper()):
                    errors.append(f"{rel}: {t}.{c} ({typ}, never to be cleaned) changed in {k} rows")
                for (v,) in con.execute(f'SELECT b."{c}" FROM main."{t}" b JOIN o."{t}" a ON a.rowid = b.rowid WHERE a."{c}" IS NOT b."{c}"'):
                    scan_left(rel, f"{t}.{c}", v)
    report.append((rel, diff))


def main(orig, new):
    fo = {os.path.relpath(os.path.join(r, f), orig).replace("\\", "/") for r, _, fs in os.walk(orig) for f in fs}
    fn = {os.path.relpath(os.path.join(r, f), new).replace("\\", "/") for r, _, fs in os.walk(new) for f in fs} - {"clean_log.json"}
    if fo != fn:
        errors.append(f"file sets differ: only orig {sorted(fo - fn)[:5]}, only new {sorted(fn - fo)[:5]}")
    same = 0
    for rel in sorted(fo & fn):
        o, n = os.path.join(orig, rel), os.path.join(new, rel)
        if filecmp.cmp(o, n, shallow=False):
            same += 1
            continue
        if rel.endswith(".csv"):
            cmp_csv(o, n, rel, ",")
        elif rel.endswith(".tsv"):
            cmp_csv(o, n, rel, "\t")
        elif rel.endswith(".parquet"):
            cmp_parquet(o, n, rel)
        elif rel.endswith(".gpkg"):
            cmp_gpkg(o, n, rel)
        else:
            report.append((rel, {"text lines": "changed"}))
    print(f"files: {len(fo)}; byte-identical: {same}; changed: {len(report)}")
    for rel, d in report:
        print(f"  {rel}: {d}")
    print("ERRORS:", len(errors))
    for e in errors:
        print("  ", e)
    print("internal terms left in changed cells:", sum(left.values()))
    for (rel, c, g), k in left.most_common(30):
        print(f"  {k:6d} {rel} {c} '{g}'")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
