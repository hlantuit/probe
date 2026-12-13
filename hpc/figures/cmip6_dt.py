"""Manuscript figures, step 3 (Albedo, arcticbeach env): CMIP6 near-surface air warming at every in-scope site.

For every model in /path/to/CMIP6 with tas (Amon, r1i1p1f1) for historical and a scenario: annual mean tas of 2081-2100 minus
2000-2016 (the period of the Obu et al. (2019) MAGT map; 2000-2014 from historical, 2015-2016 from the scenario), interpolated
bilinearly to the sites. Models on curvilinear grids are left out (listed).
Writes $DATA/figures/bundle/site_dt_<scenario>.csv (site_id + one column per model, K) and cmip6_models.csv.
Run: sbatch ... arcticbeach/bin/python hpc/figures/cmip6_dt.py
"""
import csv
import os
import sys
from pathlib import Path

import numpy as np
import xarray as xr

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
BUN = DATA / "figures/bundle"
POOL = Path("/path/to/CMIP6/data")
SCEN = ("ssp126", "ssp245", "ssp370", "ssp585")
MEMBER = "r1i1p1f1"


def files(activity, inst, model, exp):
    d = POOL / activity / inst / model / exp / MEMBER / "Amon" / "tas"
    if not d.is_dir():
        return []
    grids = sorted(p for p in d.iterdir() if p.is_dir())
    if not grids:
        return []
    vers = sorted(p for p in grids[0].iterdir() if p.is_dir())
    return sorted(vers[-1].glob("tas_*.nc")) if vers else []


def years_mean(fs, y0, y1):
    keep = []
    for f in fs:
        span = f.stem.split("_")[-1]
        a, b = int(span[:4]), int(span.split("-")[1][:4])
        if b >= y0 and a <= y1:
            keep.append(f)
    if not keep:
        return None, 0
    ds = xr.open_mfdataset(keep, combine="by_coords", use_cftime=True)
    t = ds["tas"].sel(time=ds.time.dt.year.isin(range(y0, y1 + 1)))
    n = len(np.unique(t.time.dt.year.values))
    return t.mean("time").load(), n


def at_sites(field, lat, lon):
    la, lo = field["lat"].values, field["lon"].values % 360
    o = np.argsort(lo)
    f = field.values[:, o]
    lo = lo[o]
    lo = np.concatenate([lo[-1:] - 360, lo, lo[:1] + 360])     # wrap in longitude
    f = np.concatenate([f[:, -1:], f, f[:, :1]], axis=1)
    if la[0] > la[-1]:
        la, f = la[::-1], f[::-1]
    from scipy.interpolate import RegularGridInterpolator
    return RegularGridInterpolator((la, lo), f, bounds_error=False, fill_value=np.nan)(np.c_[lat, lon % 360])


def main():
    sites = list(csv.DictReader(open(BUN / "sites.csv", encoding="utf-8")))
    lat = np.array([float(s["lat"]) for s in sites])
    lon = np.array([float(s["lon"]) for s in sites])
    out = {s: {} for s in SCEN}
    log = []
    for inst_dir in sorted((POOL / "CMIP").iterdir()):
        for mdir in sorted(p for p in inst_dir.iterdir() if p.is_dir()):
            model = mdir.name
            hist = files("CMIP", inst_dir.name, model, "historical")
            if not hist:
                continue
            for s in SCEN:
                insts = [p for p in (POOL / "ScenarioMIP").glob(f"*/{model}/{s}") if p.is_dir()]
                if not insts:
                    continue
                fut = files("ScenarioMIP", insts[0].parent.parent.name, model, s)
                if not fut:
                    continue
                try:
                    h, nh = years_mean(hist, 2000, 2014)
                    e, ne = years_mean(fut, 2015, 2016)
                    p, npf = years_mean(fut, 2081, 2100)
                    if h is None or e is None or p is None or nh < 15 or ne < 2 or npf < 20 or h["lat"].ndim != 1:
                        log.append([model, s, "incomplete or curvilinear", nh, ne, npf])
                        continue
                    base = (h * 15 + e * 2) / 17
                    out[s][model] = at_sites(p - base, lat, lon)
                    log.append([model, s, "ok", nh, ne, npf])
                    print(model, s, "ok", round(float(np.nanmedian(out[s][model])), 2), flush=True)
                except Exception as x:          # one broken model does not stop the others
                    log.append([model, s, f"error {type(x).__name__}: {str(x)[:80]}", "", "", ""])
                    print(model, s, "error", x, file=sys.stderr, flush=True)
    for s in SCEN:
        ms = sorted(out[s])
        with open(BUN / f"site_dt_{s}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["site_id"] + ms)
            for i, st in enumerate(sites):
                w.writerow([st["site_id"]] + [("" if not np.isfinite(out[s][m][i]) else round(float(out[s][m][i]), 3)) for m in ms])
        print(s, len(ms), "models")
    with open(BUN / "cmip6_models.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["model", "scenario", "status", "years_hist", "years_2015_16", "years_2081_2100"])
        w.writerows(log)


if __name__ == "__main__":
    main()
