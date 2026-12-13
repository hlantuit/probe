"""Consistent copy of the database for test runs: the SQLite online backup API reads db/psdb.gpkg in steps and restarts when a loader changes it
meanwhile, so the copy is a real snapshot even while a job writes (it never writes to the source; the source is opened read-only).

  python hpc/db_snapshot.py [SRC] DEST        (SRC defaults to $PSDB/db/psdb.gpkg)
Albedo: sbatch -J psdb_link_cp --qos=30min -t 00:30:00 hpc/jobs/fetch.sbatch hpc/db_snapshot.py $DATA/linkage/psdb_copy.gpkg
Used by the test runs of hpc/linkage.py (hpc/jobs/linkage.sbatch --db <copy> --out-dir <dir>): nothing a test does touches db/psdb.gpkg.
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if not args or len(args) > 2:
    sys.exit(__doc__)
src = Path(args[0]) if len(args) == 2 else Path(os.environ.get("PSDB", Path(__file__).resolve().parents[1])) / "db" / "psdb.gpkg"
dest = Path(args[-1])
if dest.exists():
    sys.exit(f"{dest} exists; remove it first (a snapshot never overwrites)")
dest.parent.mkdir(parents=True, exist_ok=True)
t0 = time.time()
s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=120)
d = sqlite3.connect(dest)
s.backup(d, pages=2000, sleep=0.05)
d.commit()
n = {t: d.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("source", "site", "sampling_feature", "sample", "measurement", "occurrence", "identity_assertion", "qc_issue")}
d.close()
s.close()
print("copied", src, "->", dest, n, f"{time.time() - t0:.0f} s")
