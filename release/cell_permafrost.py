"""Permafrost area per 1 x 2 degree cell and zone (Obu et al. 2019, UiO_PEX_PERZONES_5.0), for the coverage product of
release/build_products.py. Needs geopandas: run once on Albedo with the arcticbeach env (the zones do not change between releases):
  python release/cell_permafrost.py [--zones SHP] [--out $DATA/release/cell_permafrost_1x2.csv]
Writes cell_lat, cell_lon (south-west corner), km2_continuous, km2_discontinuous, km2_sporadic, km2_isolated, permafrost_km2.
Areas are computed in a Lambert azimuthal equal-area projection (the shapefile's polar stereographic one inflates areas). They are the
areas of the zone polygons (continuous: 90-100 % of the ground is permafrost, discontinuous 50-90 %, sporadic 10-50 %, isolated < 10 %),
not of the frozen ground itself.
"""
import argparse
import os

try:  # GDAL inside this env cannot find its own PROJ database; pyproj's copy works (as in hpc/obu_extent.py)
    import pyproj
    os.environ.setdefault("PROJ_DATA", pyproj.datadir.get_data_dir())
    os.environ.setdefault("PROJ_LIB", pyproj.datadir.get_data_dir())
except ImportError:
    pass
import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from shapely.geometry import box  # noqa: E402

ZONES = "/path/to/obu2019/UiO_PEX_PERZONES_5.0_20181128_2000_2016_NH.shp"
LAEA = "+proj=laea +lat_0=90 +lon_0=0 +datum=WGS84 +units=m"
NAME = {4: "continuous", 3: "discontinuous", 2: "sporadic", 1: "isolated"}
CELL_LAT, CELL_LON, LAT_MIN = 1.0, 2.0, 45.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zones", default=ZONES)
    ap.add_argument("--out", default="/path/to/psdb_data/release/cell_permafrost_1x2.csv")
    a = ap.parse_args()
    zones = gpd.read_file(a.zones, columns=["GRIDCODE"])
    zones = zones[zones.GRIDCODE.isin(list(NAME))].to_crs(LAEA)
    cells = [box(lo, la, lo + CELL_LON, la + CELL_LAT) for la in np.arange(LAT_MIN, 90.0, CELL_LAT) for lo in np.arange(-180.0, 180.0, CELL_LON)]
    g = gpd.GeoDataFrame({"cell_lat": [c.bounds[1] for c in cells], "cell_lon": [c.bounds[0] for c in cells]}, geometry=cells, crs="EPSG:4326")
    try:                                     # densify the edges so that a parallel stays curved in the polar projection
        g["geometry"] = g.geometry.segmentize(0.05)
    except AttributeError:
        pass
    g = g.to_crs(zones.crs)
    g["geometry"] = g.geometry.buffer(0)
    inter = gpd.overlay(g, zones, how="intersection", keep_geom_type=True)
    inter["km2"] = inter.geometry.area / 1e6
    t = inter.groupby(["cell_lat", "cell_lon", "GRIDCODE"]).km2.sum().unstack(fill_value=0.0)
    t.columns = [f"km2_{NAME[int(c)]}" for c in t.columns]
    for z in NAME.values():
        if f"km2_{z}" not in t:
            t[f"km2_{z}"] = 0.0
    t["permafrost_km2"] = t[[f"km2_{z}" for z in NAME.values()]].sum(axis=1)
    t = t.reset_index()
    t["cell_lat"], t["cell_lon"] = t.cell_lat.round(3), t.cell_lon.round(3)
    t.round(1).to_csv(a.out, index=False)
    print(f"{len(t)} cells with permafrost, {t.permafrost_km2.sum() / 1e6:.2f} million km2 -> {a.out}")


if __name__ == "__main__":
    main()
