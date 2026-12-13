"""Figure bundle for the products of the release (Fig. 11): the coverage cells and a zone summary of the site profiles.

Reads the newest $DATA/release/probe_*/products/ and $PSDB/hpc/out/site_obu_extent.csv; writes to $DATA/figures/bundle/:
  coverage_cells.csv   the 1 x 2 degree cells as released (permafrost area by zone, samples, gap flag)
  release_summary.json the release's summary.json (samples with values, permafrost evidence, censored values ...)
  profile_zone.csv     per permafrost zone (continuous, discontinuous, sporadic or isolated) x depth bin x variable: the number of
                       sites and the median and quartiles of the site medians, so that each site counts once whatever its sampling
Run on Albedo (psdb env): python hpc/figures/export_products.py
"""
import csv
import os
import shutil
import statistics
from collections import defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
OUT = DATA / "figures" / "bundle"
VARS = ("water_content_gravimetric_dry", "ice_content_volumetric", "total_organic_carbon")
ZONE = {4: "continuous", 3: "discontinuous", 2: "sporadic or isolated", 1: "sporadic or isolated"}


def main():
    rel = sorted((DATA / "release").glob("probe_2*/products"))[-1]
    shutil.copy(rel / "coverage_cells.csv", OUT / "coverage_cells.csv")
    shutil.copy(rel.parent / "summary.json", OUT / "release_summary.json")     # the paper's 'rel' numbers (critique 2026-11-04)
    zone = {}
    for r in csv.DictReader(open(PSDB / "hpc/out/site_obu_extent.csv", encoding="utf-8")):
        z = int(r.get("zone_at_point") or 0) or int(r.get("best_zone_within_tolerance") or 0)
        if z in ZONE:
            zone[r["site_id"]] = ZONE[z]
    cells = defaultdict(list)                     # (zone, bin, top, variable) -> site medians
    for r in csv.DictReader(open(rel / "site_profiles.csv", encoding="utf-8")):
        if r["variable"] in VARS and r["site_id"] in zone and r["median"] and r["bin_top_m"] != "":
            cells[(zone[r["site_id"]], r["depth_bin"], float(r["bin_top_m"]), r["variable"])].append(float(r["median"]))
    with open(OUT / "profile_zone.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["zone", "depth_bin", "bin_top_m", "variable", "n_sites", "median", "q25", "q75"])
        for (z, b, top, v), xs in sorted(cells.items()):
            q = statistics.quantiles(xs, n=4) if len(xs) > 1 else [xs[0], xs[0], xs[0]]
            w.writerow([z, b, top, v, len(xs), round(statistics.median(xs), 3), round(q[0], 3), round(q[2], 3)])
    print(f"products from {rel.parent.name}: {len(cells)} zone x bin x variable cells")


if __name__ == "__main__":
    main()
