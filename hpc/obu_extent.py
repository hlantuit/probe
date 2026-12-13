"""Which PROBE sites lie inside the permafrost region of Obu et al. (2019)?

authors' decision 2026-10-13: everything that is NOT inside the Obu et al. (2019) permafrost map extent is excluded from
PROBE's permafrost counts (the records stay in the database). A site is inside when any permafrost zone polygon
(isolated patches, sporadic, discontinuous or continuous; Obu et al. 2019, UiO_PEX_PERZONES_5.0) lies within a
tolerance radius of its position: the site's own location uncertainty, clamped to 1-5 km, so that coastal sites and
1 km pixel edges are not lost. Offshore samples (subsea permafrost) farther than 5 km from mapped land permafrost are
outside the Obu extent, but the authors keep subsea permafrost (2026-10-14): the Obu rule applies ON LAND only. A site
with no land within 1 km (coarse Natural Earth land mask, hpc/data/land_mask_0p01.npz) is 'at sea' and keeps the
setting that hpc/scope_check.py gives its sources (subsea-permafrost studies -> permafrost, other marine cores -> marine).

Writes hpc/out/site_obu_extent.csv: site_id, zone_at_point (0 none, 1 isolated, 2 sporadic, 3 discontinuous,
4 continuous; the shapefile's GRIDCODE), best_zone_within_tolerance, tolerance_m, in_extent (1/0), at_sea (1/0), and a summary.
dashboard/count_compilation.py reads it and gives sites outside the extent AND on land the scope 'outside_extent'.

Run on Albedo with the arcticbeach env (geopandas): python hpc/obu_extent.py [--db db/psdb.gpkg] [--zones SHP]
"""
import argparse
import json
import os
import sqlite3
from pathlib import Path

try:  # GDAL inside this env cannot find its own PROJ database; pyproj's copy works
    import pyproj
    os.environ.setdefault("PROJ_DATA", pyproj.datadir.get_data_dir())
    os.environ.setdefault("PROJ_LIB", pyproj.datadir.get_data_dir())
except ImportError:
    pass
import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ZONES = "/path/to/obu2019/UiO_PEX_PERZONES_5.0_20181128_2000_2016_NH.shp"
TOL_MIN, TOL_MAX = 1000.0, 5000.0
LANDMASK = ROOT / "hpc" / "data" / "land_mask_0p01.npz"


def land_within(z, lat, lon, radius_m):
    """True if the coarse land mask (made by hpc/make_land_mask.py) has land within radius_m; None outside the grid."""
    import math
    step, lat0, lon0, shape, grid = z
    r_lat = radius_m / 111320.0
    r_lon = radius_m / (111320.0 * max(math.cos(math.radians(lat)), 0.05))
    i0, i1 = int((lat - r_lat - lat0) / step), int((lat + r_lat - lat0) / step)
    j0, j1 = int((lon - r_lon - lon0) / step), int((lon + r_lon - lon0) / step)
    if i1 < 0 or i0 >= shape[0]:
        return None
    i0, i1, j0, j1 = max(i0, 0), min(i1, shape[0] - 1), max(j0, 0), min(j1, shape[1] - 1)
    if j1 < j0 or i1 < i0:
        return None
    return bool(grid[i0:i1 + 1, j0:j1 + 1].any())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "db" / "psdb.gpkg"))
    ap.add_argument("--zones", default=ZONES)
    ap.add_argument("--out", default=str(ROOT / "hpc" / "out" / "site_obu_extent.csv"))
    a = ap.parse_args()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    rows = c.execute("SELECT site_id, lat, lon, location_uncertainty_m FROM site WHERE lat IS NOT NULL AND lon IS NOT NULL").fetchall()
    sites = gpd.GeoDataFrame({"site_id": [r[0] for r in rows],
                              "unc": [float(r[3]) if r[3] is not None else TOL_MAX for r in rows]},
                             geometry=gpd.points_from_xy([r[2] for r in rows], [r[1] for r in rows]), crs="EPSG:4326")
    zones = gpd.read_file(a.zones, columns=["GRIDCODE"])
    sites = sites.to_crs(zones.crs)
    sites["tol"] = np.clip(sites["unc"].to_numpy(), TOL_MIN, TOL_MAX)
    # zone at the point itself
    at_pt = gpd.sjoin(sites[["site_id", "geometry"]], zones, how="left", predicate="within")
    at_pt = at_pt.groupby("site_id")["GRIDCODE"].max().fillna(0).astype(int)
    # best zone within the tolerance radius
    buf = sites[["site_id", "tol"]].copy()
    buf["geometry"] = sites.geometry.buffer(sites["tol"].to_numpy())
    buf = gpd.GeoDataFrame(buf, geometry="geometry", crs=zones.crs)
    near = gpd.sjoin(buf, zones, how="left", predicate="intersects")
    near = near.groupby("site_id")["GRIDCODE"].max().fillna(0).astype(int)
    out = sites[["site_id", "tol"]].copy()
    out["zone_at_point"] = out["site_id"].map(at_pt).fillna(0).astype(int)
    out["best_zone_within_tolerance"] = out["site_id"].map(near).fillna(0).astype(int)
    out["in_extent"] = (out["best_zone_within_tolerance"] > 0).astype(int)
    zz = np.load(LANDMASK)
    shape = tuple(int(x) for x in zz["shape"])
    grid = np.unpackbits(zz["bits"])[: shape[0] * shape[1]].reshape(shape).astype(bool)
    lm = (float(zz["step"]), float(zz["lat0"]), float(zz["lon0"]), shape, grid)
    latlon = {r[0]: (r[1], r[2]) for r in rows}
    out["at_sea"] = [0 if land_within(lm, *latlon[sid], 1000.0) in (True, None) else 1 for sid in out["site_id"]]
    out = out.rename(columns={"tol": "tolerance_m"})
    out[["site_id", "zone_at_point", "best_zone_within_tolerance", "tolerance_m", "in_extent", "at_sea"]].to_csv(a.out, index=False)
    summary = {"sites": int(len(out)), "inside": int(out["in_extent"].sum()), "outside": int((out["in_extent"] == 0).sum()),
               "outside_on_land_excluded": int(((out["in_extent"] == 0) & (out["at_sea"] == 0)).sum()),
               "outside_at_sea_kept_for_scope_check": int(((out["in_extent"] == 0) & (out["at_sea"] == 1)).sum()),
               "inside_only_thanks_to_tolerance": int(((out["zone_at_point"] == 0) & (out["in_extent"] == 1)).sum()),
               "by_best_zone": {int(k): int(v) for k, v in out["best_zone_within_tolerance"].value_counts().items()},
               "zones": a.zones, "tolerance_m": [TOL_MIN, TOL_MAX]}
    Path(a.out).with_name("summary_obu_extent.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
