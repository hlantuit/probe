"""Manuscript figures, step 2b (Albedo, arcticbeach env): the Ground ice map of Canada at every in-scope site.

O'Neill, H.B., Wolfe, S.A., Duchesne, C. (2022): Ground ice map of Canada, GSC Open File 8713 v1.1, doi:10.4095/330294
(excess ice in the top 5 m of permafrost). Classes 1-5 of ground-ice abundance: negligible >0-5 %, low >5-10 %, medium >10-20 %,
high >20-30 %, very high >30 %; relict, segregated and wedge ice 1-4: negligible, low, medium, high. EPSG:3979, 1 km.
Also the NIEER map, Wang, Ran et al. (2026, Science Bulletin 71, 1786-1797), doi:10.12072/ncdc.nieer.db7052.2025: volumetric
ice content (%) of the top 5 m below the permafrost table, 1 km, EPSG:4326 (the copy erosion v2 used, nieer_vic).
Writes $DATA/figures/bundle/site_oneill.csv (sites outside a map have empty fields).
"""
import csv
import os
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
D = DATA / "raw/figures_ext/oneill2022"
MAPS = {"oneill_abundance": "2_Ground_ice_abundance_v1_1/Ground_ice_abundance_v1_1.tif",
        "oneill_relict": "3_relict_ice_v1_1/relict_ice_v1_1.tif",
        "oneill_segregated": "4_segregated_ice/segregated_ice.tif",
        "oneill_wedge": "5_wedge_ice/wedge_ice.tif"}


def main():
    sites = list(csv.DictReader(open(DATA / "figures/bundle/sites.csv", encoding="utf-8")))
    lat = np.array([float(s["lat"]) for s in sites])
    lon = np.array([float(s["lon"]) for s in sites])
    out = {}
    for k, f in MAPS.items():
        with rasterio.open(D / f) as r:
            x, y = Transformer.from_crs("EPSG:4326", r.crs, always_xy=True).transform(lon, lat)
            b = r.bounds
            v = np.full(len(sites), -1, dtype=int)
            inside = (x >= b.left) & (x <= b.right) & (y >= b.bottom) & (y <= b.top)
            vals = [s[0] for s in r.sample(zip(x[inside], y[inside]), indexes=1)]
            v[inside] = vals
            v[(v < 1) | (v > 5) | (v == r.nodata)] = -1
        out[k] = v
        print(k, {int(c): int((v == c).sum()) for c in np.unique(v)})
    nieer = Path("/path/to/arcticbeach/data/ground_ice/T5m_VIC/T5m_VIC.tif")
    with rasterio.open(nieer) as r:
        v = np.array([s[0] for s in r.sample(zip(lon, lat), indexes=1)], dtype="float64")
    v[(v < 0) | (v > 100)] = np.nan
    print("nieer_vic", int(np.isfinite(v).sum()), np.nanpercentile(v, [1, 50, 99]).round(1))
    with open(DATA / "figures/bundle/site_oneill.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["site_id"] + list(MAPS) + ["nieer_vic"])
        for i, s in enumerate(sites):
            w.writerow([s["site_id"]] + [("" if out[k][i] < 0 else int(out[k][i])) for k in MAPS]
                       + ["" if not np.isfinite(v[i]) else round(float(v[i]), 1)])


if __name__ == "__main__":
    main()
