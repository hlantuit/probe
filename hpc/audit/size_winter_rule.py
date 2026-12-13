"""Size the options of round-4 decision 1 (winter-hole surface limit) before the authors decides (2026-10-24).
Runs scope_check.feature_rule_rows with SURFACE_M = 0.5 (current), 1.0, 1.5, each with and without the start-depth test
(top <= 0.05 m; it lets 645B6, blank top, and 641C1, records from 0.08 m, escape). Prints the holes and samples taken out per source
and the holes each variant adds over the current rule, with examples. Read-only. Run on Albedo (psdb env):
python hpc/audit/size_winter_rule.py [--db db/psdb.gpkg]
"""
import argparse
import sqlite3
import sys
import types
from collections import Counter
from pathlib import Path

HPC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HPC))
OLD = "top is not None and top <= 0.05 and low <= SURFACE_M"


def variant(surface_m, start_test):
    src = (HPC / "scope_check.py").read_text(encoding="utf-8")
    assert OLD in src, "winter-surface test changed in scope_check.py"
    if not start_test:
        src = src.replace(OLD, "low <= SURFACE_M")
    m = types.ModuleType("sc_variant")
    m.__file__ = str(HPC / "scope_check.py")
    exec(compile(src.replace('if __name__ == "__main__":', "if False:"), "scope_check_variant", "exec"), m.__dict__)
    m.SURFACE_M = surface_m
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="db/psdb.gpkg")
    a = ap.parse_args()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    n_smp = Counter(dict(c.execute("SELECT sf_id, count(*) FROM sample GROUP BY sf_id")))
    lab = dict(c.execute("SELECT sf_id, label_as_given FROM sampling_feature"))
    base = None
    for surface_m in (0.5, 1.0, 1.5):
        for start_test in (True, False):
            rows = [r for r in variant(surface_m, start_test).feature_rule_rows(a.db) if r["scope"] == "other" and "borehole rule" in r["evidence"]]
            out = {r["sf_id"]: r for r in rows}
            if base is None:
                base = out
            by_src = Counter()
            for r in rows:
                by_src[(r["source_ids"], "holes")] += 1
                by_src[(r["source_ids"], "samples")] += n_smp[r["sf_id"]]
            new = [sf for sf in out if sf not in base]
            print(f"\nSURFACE_M={surface_m} start_test={start_test}: out {len(out)} holes, {sum(n_smp[s] for s in out)} samples; "
                  f"vs current +{len(new)} holes, +{sum(n_smp[s] for s in new)} samples | " + ", ".join(f"{k[0].split(':')[1]} {k[1]} {v}" for k, v in sorted(by_src.items())))
            for sf in new[:8]:
                print(f"   + {lab.get(sf)}  ({n_smp[sf]} samples)  {out[sf]['evidence'][-90:]}")


if __name__ == "__main__":
    main()
