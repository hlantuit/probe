"""Apply release/clean_deposit_text.py to a whole unpacked PROBE deposit (2026-12-12).

    python release/clean_deposit.py ORIG_DIR NEW_DIR          # ORIG_DIR/<layer>/... -> NEW_DIR/<layer>/...

GeoPackage: copied, then UPDATE of the text cells that change (SQLite GLOB prefilter). CSV and TSV: read as text, every
cell kept verbatim except the cells that change. Parquet: string columns mapped value by value, schema and compression kept.
JSON, Markdown, CFF, TXT, BIB: line by line, safe rules only. Other files: copied byte for byte.
Writes NEW_DIR/clean_log.json (changes per file and column) and prints a summary. Never writes into ORIG_DIR.
"""
import csv, io, json, os, re, shutil, sqlite3, sys
from collections import Counter

sys.path.insert(0, os.path.dirname(__file__))
import clean_deposit_text as C  # noqa: E402

csv.field_size_limit(2**31 - 1)
PREFILTER = ["*PI*", "*pi decision*", "*confirm*", "*agent*", "*coordinator*", "*outgoing/*", "*.md*", "*PROVISIONAL*",
             "*SC *", "*SC,*", "*audit R*", "*audit P*", "*laptop*", "*R[0-9]*", "*schema agent*", "*pending*", "*BRIEF*",
             "*(passed*", "*summary saved*"]
log = {}


def note(f, col, n):
    if n:
        log.setdefault(f, Counter())[col] += n


def clean_gpkg(src, dst, rel):
    shutil.copyfile(src, dst)
    con = sqlite3.connect(dst)
    tabs = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'gpkg_%' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'rtree_%'")]
    for t in tabs:
        for _, c, typ, *_ in con.execute(f'PRAGMA table_info("{t}")').fetchall():
            if typ and typ.upper() != "TEXT" and "CHAR" not in typ.upper():
                continue
            m = C.mode(c)
            if m is None:
                continue
            cond = " OR ".join(f'"{c}" GLOB ?' for _ in PREFILTER)
            upd = []
            for rowid, v in con.execute(f'SELECT rowid, "{c}" FROM "{t}" WHERE {cond}', PREFILTER):
                n = C.clean(v, generic=(m == "generic"))
                if n != v:
                    upd.append((n, rowid))
            if upd:
                con.executemany(f'UPDATE "{t}" SET "{c}" = ? WHERE rowid = ?', upd)
                note(rel, f"{t}.{c}", len(upd))
    con.commit()
    con.execute("VACUUM")
    con.close()


def clean_csv(src, dst, rel, delim=","):
    with open(src, encoding="utf-8", newline="") as fh:
        raw = fh.read()
    rows = list(csv.reader(io.StringIO(raw, newline=""), delimiter=delim))
    if not rows:
        shutil.copyfile(src, dst)
        return
    hdr = rows[0]
    modes = [C.mode(h) for h in hdr]
    cache, n_changed = {}, Counter()
    for r in rows[1:]:
        for j, v in enumerate(r):
            m = modes[j] if j < len(modes) else "safe"
            if m is None or not v:
                continue
            k = (v, m)
            if k not in cache:
                cache[k] = C.clean(v, generic=(m == "generic"))
            if cache[k] != v:
                r[j] = cache[k]
                n_changed[hdr[j]] += 1
    if not n_changed:
        shutil.copyfile(src, dst)
        return
    term = "\r\n" if raw[:raw.index("\n")].endswith("\r") else "\n"     # from the header line
    with open(dst, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=delim, lineterminator=term, quoting=csv.QUOTE_MINIMAL)
        w.writerows(rows)
    for c, n in n_changed.items():
        note(rel, c, n)


def clean_parquet(src, dst, rel):
    import pyarrow as pa, pyarrow.parquet as pq
    pf = pq.ParquetFile(src)
    comp = pf.metadata.row_group(0).column(0).compression if pf.metadata.num_row_groups else "snappy"
    tab = pq.read_table(src)
    cols, changed = [], False
    for name in tab.column_names:
        col = tab[name]
        m = C.mode(name)
        if m is not None and (pa.types.is_string(col.type) or pa.types.is_large_string(col.type)):
            vals = col.to_pylist()
            cache, n = {}, 0
            out = []
            for v in vals:
                if v:
                    if v not in cache:
                        cache[v] = C.clean(v, generic=(m == "generic"))
                    if cache[v] != v:
                        n += 1
                    out.append(cache[v])
                else:
                    out.append(v)
            if n:
                col = pa.chunked_array([pa.array(out, type=col.type)])
                note(rel, name, n)
                changed = True
        cols.append(col)
    if not changed:
        shutil.copyfile(src, dst)
        return
    new = pa.table(cols, schema=tab.schema)
    pq.write_table(new, dst, compression=str(comp).lower() if comp else "snappy")


def clean_lines(src, dst, rel):
    with open(src, encoding="utf-8", newline="") as fh:
        lines = fh.read().split("\n")
    out = [C.clean(l, generic=False) for l in lines]
    n = sum(a != b for a, b in zip(lines, out))
    if n:
        with open(dst, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(out))
        note(rel, "line", n)
    else:
        shutil.copyfile(src, dst)


def main(orig, new):
    assert os.path.abspath(orig) != os.path.abspath(new)
    for root, _, files in os.walk(orig):
        for f in files:
            src = os.path.join(root, f)
            rel = os.path.relpath(src, orig).replace("\\", "/")
            dst = os.path.join(new, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if f.endswith(".gpkg"):
                clean_gpkg(src, dst, rel)
            elif f.endswith(".csv"):
                clean_csv(src, dst, rel)
            elif f.endswith(".tsv"):
                clean_csv(src, dst, rel, delim="\t")
            elif f.endswith(".parquet"):
                clean_parquet(src, dst, rel)
            elif f.endswith((".json", ".md", ".cff", ".txt", ".bib")):
                clean_lines(src, dst, rel)
            else:
                shutil.copyfile(src, dst)
            print("done", rel, dict(log.get(rel, {})), flush=True)
    json.dump({k: dict(v) for k, v in log.items()}, open(os.path.join(new, "clean_log.json"), "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
