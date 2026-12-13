"""Export every table of Microsoft Access (.mdb / .accdb) files to CSV with mdbtools and report the structure. NOTHING is loaded into the database.

Made for GSC Open File 3912 (Digital geotechnical borehole databases and viewers for Norman Wells and Tuktoyaktuk, 2002), which carries its data only as MS Access
files, but it works for any Access file:
  python hpc/export_mdb.py --src $DATA/raw/gsc/of3912 --dst $DATA/raw/gsc/of3912/csv [--bin /path/to/conda_envs/mdbtools/bin]
For every .mdb / .accdb found under --src (recursively):   <dst>/<file stem>/<table>.csv (mdb-export: header row, quoted text, ISO dates),
<dst>/<file stem>/schema.sql (mdb-schema), and in hpc/out/gsc_of3912_structure.json (--summary): the Jet version, the tables with columns, types (from mdb-schema), row
counts (counted in the CSV) and the first row of every table (as printed). System tables (MSys*) are skipped. The tools come from conda-forge: hpc/jobs/export_mdb.sbatch
creates the environment once. Output is data about the files only; values stay exactly as mdb-export prints them.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

csv.field_size_limit(10 ** 9)


def run(cmd, binpath, timeout=900):
    exe = shutil.which(cmd[0], path=binpath + os.pathsep + os.environ.get("PATH", "")) if binpath else shutil.which(cmd[0])
    if not exe:
        raise FileNotFoundError(f"{cmd[0]} not found (mdbtools environment on PATH? --bin)")
    r = subprocess.run([exe] + cmd[1:], capture_output=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace")[:300]


def column_types(schema_sql):
    """{table: {column: type}} from the CREATE TABLE statements of mdb-schema (default dialect)."""
    out = {}
    for m in re.finditer(r"CREATE TABLE \[?([^\]\s(]+)\]?\s*\((.*?)\);", schema_sql, re.S):
        cols = {}
        for line in m.group(2).splitlines():
            mm = re.match(r"\s*\[?([^\]]+?)\]?\s+([A-Za-z]+(?:\s*\([^)]*\))?)", line.strip().rstrip(","))
            if mm:
                cols[mm.group(1)] = mm.group(2)
        out[m.group(1)] = cols
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--bin", default="", help="directory with mdb-tables, mdb-export, mdb-schema, mdb-ver")
    ap.add_argument("--summary", default="")
    args = ap.parse_args()
    psdb = Path(os.environ.get("PSDB", "."))
    summary_path = Path(args.summary) if args.summary else psdb / "hpc" / "out" / "gsc_of3912_structure.json"
    files = sorted(p for p in Path(args.src).rglob("*") if p.suffix.lower() in (".mdb", ".accdb") and "csv" not in p.relative_to(args.src).parts[:1])
    summary = {"src": args.src, "files": [], "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    print(f"{len(files)} Access files under {args.src}", flush=True)
    for f in files:
        info = {"file": str(f.relative_to(args.src)), "bytes": f.stat().st_size, "tables": {}}
        out_dir = Path(args.dst) / re.sub(r"[^\w.\-]+", "_", f.stem)
        out_dir.mkdir(parents=True, exist_ok=True)
        rc, so, se = run(["mdb-ver", str(f)], args.bin)
        info["jet_version"] = so.decode("utf-8", "replace").strip() or se
        rc, so, se = run(["mdb-tables", "-1", str(f)], args.bin)
        if rc != 0:
            info["error"] = f"mdb-tables failed: {se}"
            summary["files"].append(info)
            print("FAILED", f, se, flush=True)
            continue
        tables = [t.strip() for t in so.decode("utf-8", "replace").splitlines() if t.strip() and not t.startswith("MSys")]
        rc, schema, se = run(["mdb-schema", str(f)], args.bin)
        schema_txt = schema.decode("utf-8", "replace")
        (out_dir / "schema.sql").write_text(schema_txt, encoding="utf-8")
        types = column_types(schema_txt)
        for t in tables:
            rc, data, se = run(["mdb-export", "-D", "%Y-%m-%d %H:%M:%S", str(f), t], args.bin)
            if rc != 0:
                info["tables"][t] = {"error": se}
                continue
            target = out_dir / (re.sub(r"[^\w.\- ]+", "_", t) + ".csv")
            target.write_bytes(data)
            rows = list(csv.reader(io.StringIO(data.decode("utf-8", "replace"))))
            header = rows[0] if rows else []
            info["tables"][t] = {"rows": max(len(rows) - 1, 0), "columns": [{"name": h, "type": types.get(t, {}).get(h, "")} for h in header],
                                 "first_row": dict(zip(header, rows[1])) if len(rows) > 1 else {}, "csv": str(target)}
            print(f"  {f.name}: {t}: {info['tables'][t]['rows']} rows, {len(header)} columns", flush=True)
        summary["files"].append(info)
    summary["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    summary["tables_total"] = sum(len(i["tables"]) for i in summary["files"])
    summary["rows_total"] = sum(t.get("rows", 0) for i in summary["files"] for t in i["tables"].values())
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"{len(files)} files, {summary['tables_total']} tables, {summary['rows_total']} rows -> {summary_path}")
    if not files or any("error" in i for i in summary["files"]):
        sys.exit(3)


if __name__ == "__main__":
    main()
