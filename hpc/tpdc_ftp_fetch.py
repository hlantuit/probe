"""Mirror the authors' TPDC (National Tibetan Plateau Data Center) FTP download account onto Albedo.

TPDC serves datasets larger than 1 GB only through FTP: after the authors requests a dataset on the website, its files
appear in the FTP download account shown on that page (host ftp2/ftp3.tpdc.ac.cn, port 6201). This script copies
everything the account holds into $DATA/raw/tpdc/ (one folder per top-level folder on the server), skips files that
are already complete, and writes a manifest (path, bytes, sha256) plus a summary.

Credentials: TPDC_FTP_USER and TPDC_FTP_PASSWORD, stored by the authors with hpc/send_tdm_key.sh (tpdc-user,
tpdc-password) in ~/.config/psdb/tdm_keys.env (mode 600). They are read at run time, removed from the environment,
used only for the FTP login and never printed or written anywhere.

Run: python hpc/tpdc_ftp_fetch.py [--host ftp2.tpdc.ac.cn] [--port 6201] [--max-gb 300] [--list-only]
"""
import argparse
import csv
import ftplib
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

KEYFILE = Path.home() / ".config" / "psdb" / "tdm_keys.env"
HOSTS = ("ftp2.tpdc.ac.cn", "ftp3.tpdc.ac.cn")
SECRETS = []


def load(var):
    v = os.environ.pop(var, "").strip()
    if not v and KEYFILE.exists():
        for line in KEYFILE.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(rf"\s*{var}\s*=\s*(.*)$", line)
            if m:
                v = m.group(1).strip().strip("'\"")
    if v:
        SECRETS.append(v)
    return v


def red(s):
    s = str(s)
    for v in SECRETS:
        s = s.replace(v, "***")
    return s


def connect(host, port, user, pw):
    f = ftplib.FTP(timeout=120)
    f.connect(host, port)
    f.login(user, pw)
    f.set_pasv(True)
    f.encoding = "utf-8"
    return f


def walk(f, path=""):
    """yield (relative path, size) for every file under path; MLSD when the server has it, else LIST parsing."""
    try:
        entries = list(f.mlsd(path or ".", facts=["type", "size"]))
        for name, facts in entries:
            if name in (".", ".."):
                continue
            rel = f"{path}/{name}" if path else name
            if facts.get("type") == "dir":
                yield from walk(f, rel)
            elif facts.get("type") == "file":
                yield rel, int(facts.get("size", -1))
        return
    except ftplib.error_perm:
        pass
    lines = []
    f.retrlines(f"LIST {path}" if path else "LIST", lines.append)
    for ln in lines:
        parts = ln.split(maxsplit=8)
        if len(parts) < 9:
            continue
        name = parts[8]
        if name in (".", ".."):
            continue
        rel = f"{path}/{name}" if path else name
        if ln.startswith("d"):
            yield from walk(f, rel)
        else:
            yield rel, int(parts[4]) if parts[4].isdigit() else -1


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=HOSTS[0])
    ap.add_argument("--port", type=int, default=6201)
    ap.add_argument("--max-gb", type=float, default=300.0, help="stop starting new files beyond this total")
    ap.add_argument("--list-only", action="store_true")
    ap.add_argument("--dataset", default="", help="TPDC dataset id the account currently holds: files go to raw/tpdc/tpdc_<id>/")
    a = ap.parse_args()
    data = Path(os.environ.get("DATA", "/path/to/psdb_data"))
    psdb = Path(os.environ.get("PSDB", "/path/to/psdb"))
    out, outdir = data / "raw" / "tpdc", psdb / "hpc" / "out"
    if a.dataset:      # the FTP account shows the requested dataset's files at its root: keep each dataset apart
        out = out / f"tpdc_{a.dataset}"
    out.mkdir(parents=True, exist_ok=True)
    outdir.mkdir(parents=True, exist_ok=True)
    user, pw = load("TPDC_FTP_USER"), load("TPDC_FTP_PASSWORD")
    if not (user and pw):
        sys.exit(f"TPDC FTP credentials missing in {KEYFILE} (store them with hpc/send_tdm_key.sh tpdc-user / tpdc-password)")
    f, host = None, None
    for h in (a.host,) + tuple(x for x in HOSTS if x != a.host):
        try:
            f, host = connect(h, a.port, user, pw), h
            break
        except Exception as e:  # never print the request, only what failed
            print(f"connect {h}:{a.port} failed: {type(e).__name__}: {red(e)[:200]}", flush=True)
    if f is None:
        sys.exit("no TPDC FTP host reachable or login refused")
    files = list(walk(f))
    total = sum(s for _, s in files if s > 0)
    print(f"{host}: {len(files)} files, {total / 1e9:.2f} GB on the server", flush=True)
    rows, done_bytes, t0 = [], 0, time.time()
    for rel, size in files:
        dst = out / rel
        if a.list_only:
            rows.append({"path": rel, "bytes": size, "status": "listed", "sha256": ""})
            continue
        if dst.exists() and size >= 0 and dst.stat().st_size == size:
            rows.append({"path": rel, "bytes": size, "status": "already_complete", "sha256": sha256(dst)})
            continue
        if done_bytes / 1e9 > a.max_gb:
            rows.append({"path": rel, "bytes": size, "status": "skipped_max_gb", "sha256": ""})
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        try:
            have = tmp.stat().st_size if tmp.exists() and 0 < tmp.stat().st_size < size else 0
            if have:                                          # resume a partial download (FTP REST) instead of starting again
                print(f"{rel}: resuming at {have / 1e9:.2f} of {size / 1e9:.2f} GB", flush=True)
            with open(tmp, "ab" if have else "wb") as fh:
                f.retrbinary(f"RETR {rel}", fh.write, blocksize=1 << 20, rest=have or None)
            os.replace(tmp, dst)
            done_bytes += dst.stat().st_size
            ok = size < 0 or dst.stat().st_size == size
            rows.append({"path": rel, "bytes": dst.stat().st_size, "status": "ok" if ok else "size_mismatch", "sha256": sha256(dst)})
        except Exception as e:
            rows.append({"path": rel, "bytes": size, "status": f"error:{type(e).__name__}", "sha256": ""})
            print(f"{rel}: {type(e).__name__}: {red(e)[:200]}", flush=True)
            try:
                f.close()
            except Exception:
                pass
            f = connect(host, a.port, user, pw)
    try:
        f.quit()
    except Exception:
        pass
    with open(outdir / "tpdc_ftp_manifest.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["path", "bytes", "status", "sha256"])
        w.writeheader()
        w.writerows(rows)
    by = {}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    summary = {"finished": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "host": host,
               "files_on_server": len(files), "bytes_on_server": total, "by_status": by,
               "downloaded_gb": round(done_bytes / 1e9, 3), "minutes": round((time.time() - t0) / 60, 1), "out": str(out)}
    (outdir / "summary_tpdc_ftp.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
