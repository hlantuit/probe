"""Read Albedo quotas (info.sh -q) and stop jobs before a quota fills.

Exit 0 = fine, 1 = over a stop threshold. Writes $PSDB/hpc/out/quota_<tag>.json and appends
a line to quota_log.csv, so the session can warn the authors from about 80 % onward.
"""
import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path

UNITS = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40, "P": 2**50}


def to_bytes(s):
    m = re.match(r"([\d.]+)([KMGTP])?", s)
    return float(m.group(1)) * UNITS.get(m.group(2) or "", 1) if m else None


def read_quota():
    # info.sh exists on the login nodes; from a compute node, ask a login node over ssh
    out = ""
    for cmd in (["bash", "-lc", "info.sh -q"],
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "albedo0", "info.sh -q"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
        except Exception:
            out = ""
        if "/albedo/work" in out:
            break
    q = {}
    for line in out.splitlines():
        m = re.match(r"\s*(/albedo/(work|scratch|home)/\S+)\s+USR\s+(\S+)\s+(\S+)\s+\S+\s*\|\s*(\d+)\s+([\d.]+)%", line)
        if m:
            used, quota = to_bytes(m.group(3)), to_bytes(m.group(4))
            q[m.group(2)] = {"path": m.group(1), "bytes_frac": round(used / quota, 4) if used and quota else None,
                             "files": int(m.group(5)), "files_frac": round(float(m.group(6)) / 100, 4)}
    return q


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="manual")
    ap.add_argument("--stop-work", type=float, default=0.90)
    ap.add_argument("--stop-scratch", type=float, default=0.85)
    a = ap.parse_args()
    q = read_quota()
    out = Path(os.environ.get("PSDB", ".")) / "hpc" / "out"
    out.mkdir(parents=True, exist_ok=True)
    q["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (out / f"quota_{a.tag}.json").write_text(json.dumps(q, indent=1))
    with open(out / "quota_log.csv", "a") as f:
        for k in ("work", "scratch"):
            if k in q:
                f.write(f"{q['checked_at']},{a.tag},{k},{q[k]['bytes_frac']},{q[k]['files_frac']}\n")
    warn = [k for k in ("work", "scratch") if k in q and max(q[k]["bytes_frac"] or 0, q[k]["files_frac"] or 0) >= 0.80]
    for k in warn:  # one email per tier per day to the authors, who asked to be warned
        flag = out / f"warned_{k}_{time.strftime('%Y%m%d')}"
        if not flag.exists():
            flag.touch()
            msg = f"PSDB on Albedo: {k} quota at {q[k]['bytes_frac']:.0%} of bytes, {q[k]['files_frac']:.0%} of files. Jobs stop at 90 % (work) / 85 % (scratch)."
            subprocess.run(["bash", "-c", f"echo '{msg}' | mail -s 'Albedo quota warning ({k})' contact@example.org"], timeout=60)
    over = [k for k, lim in (("work", a.stop_work), ("scratch", a.stop_scratch))
            if k in q and max(q[k]["bytes_frac"] or 0, q[k]["files_frac"] or 0) >= lim]
    if over:
        print("OVER QUOTA THRESHOLD:", over, json.dumps(q))
        raise SystemExit(1)
    if "work" not in q:
        print("quota unknown (info.sh unreachable from this node); not stopping")
        return
    print("quota ok:", {k: (q[k]["bytes_frac"], q[k]["files_frac"]) for k in ("work", "scratch") if k in q})


if __name__ == "__main__":
    main()
