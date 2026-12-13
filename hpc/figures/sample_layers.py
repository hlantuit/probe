"""Manuscript figures, step 2c (Albedo, arcticbeach env): ArcSurf, the MAGT domain and NCSCD for Figures 5 and 9.

  site_layers.csv     site_id, ArcSurf hclass and texture at the site (ArcSurf v1.0, full internal release, EPSG:6931),
                      NCSCD v2 SOC stock 0-30 / 0-100 / 0-300 cm at the site (Hugelius et al., 2013; 0.012 deg; as stored)
  arcsurf_area.csv    ArcSurf area (km2) per hclass, the whole map
  magt_domain.csv     area (km2) of the Obu et al. (2019) MAGT grid per 0.25 K bin, land cells, read at 4 km
                      (EPSG:3995 is conformal: each cell weighted by 1/k^2, k the polar stereographic scale factor)
Run: sbatch ... arcticbeach/bin/python hpc/figures/sample_layers.py
"""
import csv
import os
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyogrio
import rasterio
from pyproj import Transformer
from rasterio.enums import Resampling

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
EXT = DATA / "raw/figures_ext"
BUN = DATA / "figures/bundle"
ARCSURF = Path("/path/to/arctic_surficial/work/release_m45/ArcSurf_v1.0_full_INTERNAL.gpkg")
NCSCD = EXT / "ncscd/NCSCDv2_Circumpolar_raster_0012deg"
TILE = 200_000.0     # m


def magt_domain():
    with rasterio.open(EXT / "UiO_PEX_MAGTM_5.0_20181127_2000_2016_NH.tif") as r:
        f = 4
        h, w = r.height // f, r.width // f
        a = r.read(1, out_shape=(h, w), resampling=Resampling.nearest, masked=True).astype("float64")
        cell = (r.res[0] * f / 1000) * (r.res[1] * f / 1000)
        t = r.transform * r.transform.scale(r.width / w, r.height / h)
        cols, rows = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
        x, y = t * (cols, rows)
        lat = Transformer.from_crs(r.crs, "EPSG:4326", always_xy=True).transform(x, y)[1]
    k = (1 + np.sin(np.radians(71.0))) / (1 + np.sin(np.radians(lat)))     # spherical approximation of the scale factor
    area = cell / k ** 2
    v = a.filled(np.nan)
    ok = np.isfinite(v) & (v > -60) & (v < 40)
    bins = np.arange(-20, 10.01, 0.25)
    hist, _ = np.histogram(np.clip(v[ok], -19.99, 9.99), bins=bins, weights=area[ok])
    with open(BUN / "magt_domain.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["bin_lo", "bin_hi", "area_km2"])
        for lo, hi, ar in zip(bins[:-1], bins[1:], hist):
            wr.writerow([round(lo, 2), round(hi, 2), round(float(ar), 1)])
    print("MAGT domain: land km2", round(float(hist.sum())), "below 0 C:", round(float(hist[bins[:-1] < 0].sum())))


def arcsurf_area():
    df = pyogrio.read_dataframe(ARCSURF, columns=["hclass", "area_km2"], read_geometry=False)
    s = df.groupby("hclass", dropna=False)["area_km2"].sum().sort_values(ascending=False)
    with open(BUN / "arcsurf_area.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["hclass", "area_km2"])
        for k, v in s.items():
            wr.writerow([k, round(float(v), 1)])
    print("ArcSurf classes:", s.round(0).to_dict())


def main():
    sites = list(csv.DictReader(open(BUN / "sites.csv", encoding="utf-8")))
    lat = np.array([float(s["lat"]) for s in sites])
    lon = np.array([float(s["lon"]) for s in sites])
    magt_domain()
    arcsurf_area()

    # ArcSurf at the sites, tile by tile through the GeoPackage spatial index
    crs = pyogrio.read_info(ARCSURF)["crs"]
    x, y = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(lon, lat)
    tiles = defaultdict(list)
    for i, (a, b) in enumerate(zip(x, y)):
        if np.isfinite(a) and np.isfinite(b):
            tiles[(int(a // TILE), int(b // TILE))].append(i)
    hclass, texture = [""] * len(sites), [""] * len(sites)
    for n, ((tx, ty), idx) in enumerate(tiles.items()):
        box = (tx * TILE, ty * TILE, (tx + 1) * TILE, (ty + 1) * TILE)
        poly = pyogrio.read_dataframe(ARCSURF, columns=["hclass", "texture"], bbox=box)
        if poly.empty:
            continue
        pts = gpd.GeoDataFrame({"i": idx}, geometry=gpd.points_from_xy(x[idx], y[idx]), crs=poly.crs)
        j = gpd.sjoin(pts, poly, how="inner", predicate="within").drop_duplicates("i")
        for i, h, t in zip(j["i"], j["hclass"], j["texture"]):
            hclass[i], texture[i] = h or "", t or ""
        if n % 50 == 0:
            print(f"tile {n} of {len(tiles)}", flush=True)
    print("sites with an ArcSurf class:", sum(1 for h in hclass if h))

    soc = {}
    for d in ("30", "100", "300"):
        with rasterio.open(NCSCD / f"NCSCDv2_Circumpolar_WGS84_SOCC{d}_0012deg.tif") as r:
            v = np.array([s[0] for s in r.sample(zip(lon, lat), indexes=1)], dtype="float64")
            if r.nodata is not None:
                v[v == r.nodata] = np.nan
        v[(v < 0) | (v > 1e6)] = np.nan
        soc[d] = v
        print(f"NCSCD SOCC{d}: {int(np.isfinite(v).sum())} sites, percentiles", np.nanpercentile(v, [5, 50, 95]).round(1))
    with open(BUN / "site_layers.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["site_id", "arcsurf_hclass", "arcsurf_texture", "ncscd_socc30", "ncscd_socc100", "ncscd_socc300"])
        for i, s in enumerate(sites):
            wr.writerow([s["site_id"], hclass[i], texture[i]] + ["" if not np.isfinite(soc[d][i]) else round(float(soc[d][i]), 2)
                                                                for d in ("30", "100", "300")])


if __name__ == "__main__":
    main()
