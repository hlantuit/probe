"""Manuscript figures, step 2 (Albedo, arcticbeach env): the maps at every in-scope site, and the measured ice per site.

Reads $DATA/figures/bundle/sites.csv and meas.csv (export_bundle.py) and the maps in $DATA/raw/figures_ext:
  Obu et al. (2019) MAGT and its SD, 1 km, EPSG:3995 (PANGAEA 888600)
  Karjalainen et al. (2022) volumetric ice content of the top 5 m of permafrost, GBM and GAM means (Zenodo 7009875)
  IPA map, Brown et al. (2002), permaice.shp: extent and ground-ice content class of the polygon around the site
Writes $DATA/figures/bundle/site_maps.csv: site_id, magt, magt_sd, vic_gbm, vic_gam, ipa_extent, ipa_content, ipa_combo,
  and the medians of the measured values per site in the top 5 m (and at any depth): volumetric ice content, excess ice,
  visible ice, gravimetric water content (dry basis), with their counts.
Run: sbatch ... arcticbeach/bin/python hpc/figures/sample_rasters.py
"""
import csv
import os
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from pyproj import Transformer

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
EXT = DATA / "raw/figures_ext"
BUN = DATA / "figures/bundle"
MEASURED = {"ice_content_volumetric": "vic", "excess_ice_content": "exc", "visible_ice_content": "vis",
            "water_content_gravimetric_dry": "gwc"}


def sample(path, lat, lon):
    with rasterio.open(path) as r:
        x, y = Transformer.from_crs("EPSG:4326", r.crs, always_xy=True).transform(lon, lat)
        nod = r.nodata
        v = np.array([s[0] for s in r.sample(zip(x, y), indexes=1, masked=False)], dtype="float64")
    if nod is not None:
        v[v == nod] = np.nan
    v[(v < -1e10) | (v > 1e10)] = np.nan
    return v


def main():
    sites = list(csv.DictReader(open(BUN / "sites.csv", encoding="utf-8")))
    lat = np.array([float(s["lat"]) for s in sites])
    lon = np.array([float(s["lon"]) for s in sites])
    cols = {}
    cols["magt"] = sample(EXT / "UiO_PEX_MAGTM_5.0_20181127_2000_2016_NH.tif", lat, lon)
    std = sorted(EXT.glob("UiO_PEX_MAGTSTD_5.0_*_NH.tif"))
    cols["magt_sd"] = sample(std[0], lat, lon) if std else np.full(len(sites), np.nan)
    cols["vic_gbm"] = sample(EXT / "karjalainen2022/VIC_GBM_mean.tif", lat, lon)
    cols["vic_gam"] = sample(EXT / "karjalainen2022/VIC_GAM_mean.tif", lat, lon)
    for k, v in cols.items():
        print(k, int(np.isfinite(v).sum()), np.nanpercentile(v, [1, 50, 99]).round(2) if np.isfinite(v).any() else "")

    ipa = gpd.read_file(EXT / "ipa/permaice.shp")
    print("IPA columns", list(ipa.columns), ipa.crs)
    pts = gpd.GeoDataFrame({"i": np.arange(len(sites))}, geometry=gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_crs(ipa.crs)
    keep = [c for c in ("EXTENT", "CONTENT", "COMBO", "RELICT", "LANDFORM") if c in ipa.columns]
    j = gpd.sjoin(pts, ipa[keep + ["geometry"]], how="left", predicate="within").drop_duplicates("i").sort_values("i")
    ipa_cols = {c: j[c].fillna("").astype(str).to_numpy() for c in keep}

    # measured, per site: values in the top 5 m and at any depth
    top, anyd = defaultdict(list), defaultdict(list)
    for r in csv.DictReader(open(BUN / "meas.csv", encoding="utf-8")):
        k = MEASURED.get(r["variable_code"])
        if not k or not r["value_norm"] or r["unit_norm"] not in ("percent", ""):
            continue
        v = float(r["value_norm"])
        anyd[(r["site_id"], k)].append(v)
        if r["depth_m"] and float(r["depth_m"]) <= 5.0:
            top[(r["site_id"], k)].append(v)

    head = ["site_id", "lat", "lon", "magt", "magt_sd", "vic_gbm", "vic_gam"] + [f"ipa_{c.lower()}" for c in keep]
    for k in MEASURED.values():
        head += [f"{k}_top5_med", f"{k}_top5_n", f"{k}_med", f"{k}_n"]
    with open(BUN / "site_maps.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(head)
        for i, s in enumerate(sites):
            row = [s["site_id"], s["lat"], s["lon"]] + [("" if not np.isfinite(cols[c][i]) else round(float(cols[c][i]), 3))
                                                        for c in ("magt", "magt_sd", "vic_gbm", "vic_gam")]
            row += [ipa_cols[c][i] for c in keep]
            for k in MEASURED.values():
                t, a = top.get((s["site_id"], k), []), anyd.get((s["site_id"], k), [])
                row += [round(float(np.median(t)), 2) if t else "", len(t), round(float(np.median(a)), 2) if a else "", len(a)]
            w.writerow(row)
    print(f"site_maps.csv: {len(sites)} sites")


if __name__ == "__main__":
    main()
