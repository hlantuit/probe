"""Distance from each in-scope at-sea site to the nearest land cell of the Obu et al. (2019) MAGT grid (land = a valid cell),
read at its 2 km overview, searched within 60 km. A coastal exposure whose coordinates fall a few hundred metres offshore is
normal on an eroding coast; a site many kilometres out at sea is marine material or a coordinate error.
Input $DATA/figures/bundle/sea_sites_pf.csv; writes sea_sites_pf_dist.csv next to it.
Run (arcticbeach env, as a Slurm job): python hpc/sea_site_distance.py"""
import csv
import os
import sys
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.windows import Window

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
TIF = DATA / "raw/figures_ext/UiO_PEX_MAGTM_5.0_20181127_2000_2016_NH.tif"
R_KM = 60


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DATA / "figures/bundle/sea_sites_pf.csv"
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else DATA / "figures/bundle/sea_sites_pf_dist.csv"
    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    with rasterio.open(TIF, overview_level=0) as r:          # the 2 km overview: enough to tell metres from kilometres
        tr = Transformer.from_crs("EPSG:4326", r.crs, always_xy=True)
        px = abs(r.transform.a)
        n = int(R_KM * 1000 / px)
        nod = r.nodata
        for row in rows:
            x, y = tr.transform(float(row["lon"]), float(row["lat"]))
            rr, cc = r.index(x, y)
            a = r.read(1, window=Window(cc - n, rr - n, 2 * n + 1, 2 * n + 1), boundless=True,
                       fill_value=nod if nod is not None else -9999)
            land = np.isfinite(a) & (a > -100) & (a < 100)
            if nod is not None:
                land &= a != nod
            if land.any():
                yy, xx = np.nonzero(land)
                row["dist_land_km"] = round(float(np.sqrt((yy - n) ** 2 + (xx - n) ** 2).min() * px / 1000), 1)
            else:
                row["dist_land_km"] = f">{R_KM}"
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "sites, pixel", px)


if __name__ == "__main__":
    main()
