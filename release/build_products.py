"""Derived products of a PROBE release (authors' request 2026-10-28): three tables for audiences that need more than sample rows.

  products/profiles          one row per sampling feature (borehole, core, exposure, pit) x standard depth bin x variable: n, median,
                             quartiles, range and sources of the in-scope values; plus the share of organic and ice samples and the
                             share of samples the source calls frozen. For permafrost and land-surface modellers, carbon and engineering users.
  products/profiles_index    one row per sampling feature: place, location radius, type, samples, deepest bin, sources.
  products/site_profiles     the same bins per site, all of the site's features pooled.
  products/coverage_cells    a 1 x 2 degree grid north of 45 N: permafrost area per zone (Obu et al. 2019), sites, samples per variable
                             family and depth class, and a gap flag where permafrost is mapped but PROBE holds nothing.
  products/coverage_zones    permafrost zone x depth bin x variable family: samples and sites (the gaps in one table).
  products/datapackage.json  field descriptions (Frictionless), as for the release.

The citation helper is in release/probe_loader/probe.py (Release.cite, Release.cite_text): the sources behind any selection.

Bases are never merged: each variable keeps its own rows (a gravimetric ice content on a dry basis is not pooled with a volumetric one).
Only values of the analysis layer are used (questionable and bad values are already left out there); derived values are counted.
(critique 2026-11-04) coverage counts samples with at least one released value (samples.n_values), not every described sample, and gives
a gap flag per family as well as for any value, and the samples with evidence of frozen ground (samples.permafrost_evidence).

Run after build_release.py (psdb env; the cell areas come once from release/cell_permafrost.py, arcticbeach env):
  $PY release/build_products.py --release $DATA/release/probe_<date> [--cells $DATA/release/cell_permafrost_1x2.csv]
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BINS = [(0.0, 0.3), (0.3, 1.0), (1.0, 2.0), (2.0, 5.0), (5.0, 10.0), (10.0, math.inf)]
BIN_LABEL = ["0-0.3 m", "0.3-1 m", "1-2 m", "2-5 m", "5-10 m", ">10 m"]
# the variables of the profiles: water and ice, carbon and nitrogen, density, grain size, pH (each on its own basis)
PROFILE_VARS = ["water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_volumetric", "ice_content_gravimetric",
                "ice_content_gravimetric_wet", "ice_content_volumetric", "visible_ice_content", "excess_ice_content",
                "total_organic_carbon", "organic_carbon_from_loi", "total_carbon", "total_nitrogen", "toc_tn_ratio_mass", "soc_density",
                "dry_bulk_density", "gravel_fraction_uscs", "sand_fraction_uscs", "fines_fraction_uscs", "gravel_fraction",
                "sand_fraction", "silt_fraction", "clay_fraction", "ph_sediment", "ph_cacl2"]   # pH by medium (critique 2026-11-04)
CELL_LAT, CELL_LON, LAT_MIN = 1.0, 2.0, 45.0
GAP_KM2 = 1000.0                          # a cell with at least this much permafrost-zone area and no sample is a gap
ZONE_NAME = {0: "none", 1: "isolated", 2: "sporadic", 3: "discontinuous", 4: "continuous"}

PROFILE_COLS = {
    "sf_id": "PROBE identifier of the sampling feature (links to analysis/samples)",
    "site_id": "PROBE identifier of the site",
    "depth_bin": "standard depth bin, metres below the ground surface (0-0.3, 0.3-1, 1-2, 2-5, 5-10, >10 m); a sample falls in the bin "
                 "of its depth (the middle of its interval)",
    "bin_top_m": "top of the bin, m", "bin_bottom_m": "bottom of the bin, m (empty: open)",
    "variable": "variable code (dictionary/variables.csv), or share_organic / share_ice (share of the bin's samples coded MAT_ORG / "
                "MAT_ICE) or share_frozen (share of the samples with a stated frozen state that the source calls frozen)",
    "unit": "canonical unit of the variable; 'fraction' for the shares",
    "n_samples": "samples behind the numbers (for share_frozen: samples with a stated frozen state)",
    "median": "median of the samples' values (a sample with several values counts once, by its mean)",
    "q25": "25th percentile", "q75": "75th percentile", "min": "smallest value", "max": "largest value",
    "n_derived": "samples whose value PROBE or the source computed from other values",
    "source_ids": "sources of the values, separated by '|' (cite them: probe.Release.cite)",
}
INDEX_COLS = {
    "sf_id": "PROBE identifier of the sampling feature", "sf_label": "label as the source prints it",
    "sf_type_code": "core, borehole, exposure, pit, ...", "site_id": "PROBE identifier of the site", "site_name": "site name",
    "country_code": "ISO 3166-1 alpha-2", "lat": "latitude, WGS84", "lon": "longitude, WGS84",
    "location_uncertainty_m": "radius within which the true position lies, m: match to a grid or pixel only where it is small enough",
    "n_samples": "in-scope samples", "n_with_depth": "samples with a depth", "max_depth_m": "deepest sample, m",
    "deepest_bin": "deepest standard bin with a sample", "share_frozen": "share of the samples with a stated frozen state that are frozen",
    "source_ids": "sources, separated by '|'",
}


def bin_of(d):
    if d is None or not np.isfinite(d) or d < 0:
        return None
    for i, (t, b) in enumerate(BINS):
        if t <= d < b:
            return i
    return None


def summarise(vals, smp, key):
    """per key (+ depth bin) and variable: n, median, quartiles, range, derived count and sources of the per-sample means"""
    per = vals.groupby(key + ["bin", "variable_code", "sample_id"]).agg(v=("value", "mean"), derived=("is_derived", "max"),
                                                                         src=("source_id", lambda s: "|".join(sorted(set(s)))))
    per = per.reset_index()
    g = per.groupby(key + ["bin", "variable_code"])
    out = g.v.describe(percentiles=[.25, .5, .75])[["count", "25%", "50%", "75%", "min", "max"]].reset_index()
    out.columns = key + ["bin", "variable", "n_samples", "q25", "median", "q75", "min", "max"]
    out["n_derived"] = g.derived.sum().values.astype(int)
    out["source_ids"] = g.src.agg(lambda s: "|".join(sorted({x for y in s for x in y.split("|")}))).values
    # shares: organic and ice samples, frozen samples
    sh = []
    for gk, s in smp.groupby(key + ["bin"]):
        *kk, b = gk
        n = len(s)
        srcs = "|".join(sorted({x for y in s.source_ids.dropna() for x in y.split("|") if x}))
        sh.append([*kk, b, "share_organic", n, (s.material_type_code == "MAT_ORG").mean(), srcs])
        sh.append([*kk, b, "share_ice", n, (s.material_type_code == "MAT_ICE").mean(), srcs])
        fz = s.frozen_state[s.frozen_state.isin(["frozen", "unfrozen", "partially_frozen"])] if "frozen_state" in s else pd.Series([], dtype=object)
        if len(fz):
            sh.append([*kk, b, "share_frozen", len(fz), (fz == "frozen").mean(), srcs])
    sh = pd.DataFrame(sh, columns=key + ["bin", "variable", "n_samples", "median", "source_ids"])
    out = pd.concat([out, sh], ignore_index=True)
    out["n_samples"] = out.n_samples.astype(int)
    out["depth_bin"] = out["bin"].map(dict(enumerate(BIN_LABEL)))
    out["bin_top_m"] = out["bin"].map({i: t for i, (t, _) in enumerate(BINS)})
    out["bin_bottom_m"] = out["bin"].map({i: (b if np.isfinite(b) else None) for i, (_, b) in enumerate(BINS)})
    return out


def write(df, path, fields, title, desc):
    df.to_csv(path.with_suffix(".csv"), index=False)
    df.to_parquet(path.with_suffix(".parquet"), index=False)
    tmap = {"int64": "integer", "Int64": "integer", "float64": "number"}
    return {"name": path.stem, "path": f"products/{path.stem}.csv", "title": title, "description": desc, "profile": "tabular-data-resource",
            "format": "csv", "encoding": "utf-8",
            "schema": {"fields": [{"name": c, "type": tmap.get(str(df[c].dtype), "string"), "description": fields.get(c, "")} for c in df.columns]}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--cells", default="/path/to/psdb_data/release/cell_permafrost_1x2.csv",
                    help="permafrost area per 1 x 2 degree cell and zone (release/cell_permafrost.py)")
    ap.add_argument("--extent", default=str(ROOT / "hpc" / "out" / "site_obu_extent.csv"), help="zone of each site (hpc/obu_extent.py)")
    a = ap.parse_args()
    rel = Path(a.release)
    out = rel / "products"
    out.mkdir(exist_ok=True)
    an = rel / "analysis"
    samples = pd.read_parquet(an / "samples.parquet")
    samples["bin"] = samples.depth_m.map(bin_of)
    fam = pd.read_csv(rel / "dictionary" / "variables.csv")[["code", "family", "canonical_unit"]]
    unit = dict(zip(fam.code, fam.canonical_unit))
    family_of = dict(zip(fam.code, fam.family))
    fams = sorted({family_of.get(v) for v in PROFILE_VARS if family_of.get(v)})
    vals = pd.concat([pd.read_parquet(an / f"{f}.parquet") for f in fams if (an / f"{f}.parquet").exists()], ignore_index=True)
    vals = vals[vals.variable_code.isin(PROFILE_VARS) & vals.value.notna() & vals.statistic.isin(["value", "mean", "median"])]
    vals = vals.merge(samples[["sample_id", "sf_id", "site_id", "bin"]], on="sample_id").dropna(subset=["bin"])
    vals["bin"] = vals["bin"].astype(int)
    smp_d = samples.dropna(subset=["bin"]).copy()
    smp_d["bin"] = smp_d["bin"].astype(int)
    resources = []

    # profiles per sampling feature, and per site
    for key, name, title in ((["sf_id", "site_id"], "profiles", "Profiles per sampling feature"), (["site_id"], "site_profiles", "Profiles per site")):
        p = summarise(vals, smp_d, key)
        p["unit"] = p.variable.map(unit).where(~p.variable.str.startswith("share_"), "fraction")
        cols = [c for c in PROFILE_COLS if c in key or c not in ("sf_id", "site_id")]
        p = p.sort_values(key + ["bin", "variable"])[cols]
        resources.append(write(p, out / name, PROFILE_COLS, title,
                               "Standard depth bins x variable: n, median, quartiles and range of the in-scope values; each variable on its "
                               "own basis; shares of organic, ice and frozen samples."))
        print(f"{name}: {len(p)} rows, {p[key[0]].nunique()} {key[0]}", flush=True)

    # index of the profiles
    g = samples.groupby("sf_id")
    idx = samples.drop_duplicates("sf_id").set_index("sf_id")[["sf_label", "sf_type_code", "site_id", "site_name", "country_code", "lat", "lon",
                                                                "location_uncertainty_m"]]
    idx["n_samples"] = g.size()
    idx["n_with_depth"] = g.depth_m.count()
    idx["max_depth_m"] = g.depth_m.max()
    idx["deepest_bin"] = g["bin"].max().map(lambda b: BIN_LABEL[int(b)] if pd.notna(b) else None)
    if "frozen_state" in samples:
        st = samples[samples.frozen_state.isin(["frozen", "unfrozen", "partially_frozen"])]
        idx["share_frozen"] = st.groupby("sf_id").frozen_state.apply(lambda s: (s == "frozen").mean())
    else:
        idx["share_frozen"] = np.nan
    idx["source_ids"] = g.source_ids.agg(lambda s: "|".join(sorted({x for y in s.dropna() for x in y.split("|") if x})))
    idx = idx.reset_index()
    resources.append(write(idx, out / "profiles_index", INDEX_COLS, "Profile index", "One row per sampling feature of the profiles."))

    # coverage: cells and zones
    ext = pd.read_csv(a.extent)
    zone = dict(zip(ext.site_id, ext.best_zone_within_tolerance))
    samples["zone"] = samples.site_id.map(zone).fillna(0).astype(int)
    fam_of_smp = {}
    for f in sorted(set(family_of.values())):
        p = an / f"{f}.parquet"
        if p.exists():
            fam_of_smp[f] = set(pd.read_parquet(p, columns=["sample_id"]).sample_id)
    samples["cell_lat"] = (np.floor(samples.lat / CELL_LAT) * CELL_LAT).round(3)
    samples["cell_lon"] = (np.floor(samples.lon / CELL_LON) * CELL_LON).round(3)
    if "n_values" in samples:                             # a sample the source only describes (no released value) is not coverage
        samples = samples[samples.n_values > 0].copy()
    s45 = samples[samples.lat >= LAT_MIN]
    cg = s45.groupby(["cell_lat", "cell_lon"])
    cells = pd.DataFrame({"n_sites": cg.site_id.nunique(), "n_samples": cg.size(), "n_with_depth": cg.depth_m.count(),
                          "n_deeper_than_5m": cg.depth_m.agg(lambda d: int((d >= 5).sum())),
                          "n_small_radius": cg.location_uncertainty_m.agg(lambda r: int((r <= 1000).sum()))})
    for f, ids in fam_of_smp.items():
        cells[f"n_samples_{f}"] = s45[s45.sample_id.isin(ids)].groupby(["cell_lat", "cell_lon"]).size()
    if "permafrost_evidence" in s45:
        fe = s45[s45.permafrost_evidence.isin(["frozen_stated", "frozen_in_log"])]
        cells["n_samples_frozen_evidence"] = fe.groupby(["cell_lat", "cell_lon"]).size()
    cells = cells.fillna(0).astype(int).reset_index()
    cp = Path(a.cells)
    if cp.exists():
        pf = pd.read_csv(cp)
        cells = pf.merge(cells, on=["cell_lat", "cell_lon"], how="outer")
        cnt = [c for c in cells.columns if c.startswith("n_")]
        cells[cnt] = cells[cnt].fillna(0).astype(int)
        km2 = [c for c in cells.columns if c.startswith("km2_")] + ["permafrost_km2"]
        cells[km2] = cells[km2].fillna(0.0)               # a cell with samples but outside the zone map: no permafrost area, not blank
        cells["gap"] = ((cells.permafrost_km2.fillna(0) >= GAP_KM2) & (cells.n_samples == 0)).astype(int)
        for f in fam_of_smp:
            cells[f"gap_{f}"] = ((cells.permafrost_km2.fillna(0) >= GAP_KM2) & (cells[f"n_samples_{f}"] == 0)).astype(int)
    else:
        print(f"no cell areas at {cp}: coverage_cells without permafrost area and gap flag", flush=True)
    cells["cell_lat_center"] = cells.cell_lat + CELL_LAT / 2
    cells["cell_lon_center"] = cells.cell_lon + CELL_LON / 2
    cf = {"cell_lat": "south edge of the cell, degrees", "cell_lon": "west edge of the cell, degrees",
          "cell_lat_center": "centre latitude", "cell_lon_center": "centre longitude",
          "permafrost_km2": "area of the permafrost zones in the cell (all zones; Obu et al. 2019, UiO_PEX_PERZONES_5.0; the zone area, not "
                            "the frozen ground within it), km2",
          **{f"km2_{z}": f"area of the {z} permafrost zone in the cell, km2" for z in ("continuous", "discontinuous", "sporadic", "isolated")},
          "n_sites": "PROBE sites with released values in the cell", "n_samples": "in-scope samples with at least one released value",
          "n_with_depth": "samples with a depth",
          "n_samples_frozen_evidence": "samples whose frozen state the source states or their own borehole log shows (permafrost_evidence "
                                       "frozen_stated or frozen_in_log)",
          "n_deeper_than_5m": "samples 5 m or deeper", "n_small_radius": "samples whose location radius is 1 km or less",
          "gap": f"1 where at least {GAP_KM2:g} km2 of permafrost zone lies in the cell and PROBE holds no sample with a value",
          **{f"gap_{f}": f"1 where at least {GAP_KM2:g} km2 of permafrost zone lies in the cell and PROBE holds no value of the family '{f}'"
             for f in fam_of_smp},
          **{f"n_samples_{f}": f"samples with at least one value of the family '{f}'" for f in fam_of_smp}}
    resources.append(write(cells, out / "coverage_cells", cf, "Coverage per 1 x 2 degree cell",
                           "Permafrost area, samples and gaps per cell north of 45 N."))
    rows = []
    for (z, b), s in samples.assign(bin=samples["bin"].fillna(-1).astype(int)).groupby(["zone", "bin"]):
        for f, ids in [("any", None)] + list(fam_of_smp.items()):
            ss = s if ids is None else s[s.sample_id.isin(ids)]
            rows.append([ZONE_NAME.get(z, str(z)), BIN_LABEL[b] if b >= 0 else "no depth", f, len(ss), ss.site_id.nunique()])
    zt = pd.DataFrame(rows, columns=["zone", "depth_bin", "family", "n_samples", "n_sites"])
    resources.append(write(zt, out / "coverage_zones", {"zone": "permafrost zone of the site (Obu et al. 2019, best zone within its "
                           "location radius; 'none' = outside, kept for subsea and marginal sites)", "depth_bin": "standard depth bin",
                           "family": "variable family, or 'any'", "n_samples": "in-scope samples", "n_sites": "sites"},
                           "Coverage per zone and depth", "Samples and sites per permafrost zone, depth bin and variable family."))
    pkg = {"name": "probe-products", "title": "PROBE derived products", "profile": "tabular-data-package", "resources": resources}
    # (critique 2026-11-04) coverage numbers per family into the release summary (the paper's 'rel.coverage')
    if "gap" in cells:
        pfc = cells[cells.permafrost_km2 >= GAP_KM2]
        area = float(pfc.permafrost_km2.sum())
        cov = {"cells": len(pfc), "gap_cells": int(pfc.gap.sum()), "gap_area_pct": round(100 * float(pfc[pfc.gap == 1].permafrost_km2.sum()) / area, 1),
               "family": {f: {"gap_cells": int(pfc[f"gap_{f}"].sum()),
                              "gap_area_pct": round(100 * float(pfc[pfc[f"gap_{f}"] == 1].permafrost_km2.sum()) / area, 1)} for f in fam_of_smp}}
        sp = rel / "summary.json"
        if sp.exists():
            s = json.loads(sp.read_text(encoding="utf-8"))
            s["coverage"] = cov
            sp.write_text(json.dumps(s, indent=1), encoding="utf-8")
    (out / "datapackage.json").write_text(json.dumps(pkg, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"profiles_features": int(idx.sf_id.nunique()), "cells": len(cells),
                      "gap_cells": int(cells.gap.sum()) if "gap" in cells else None,
                      "gap_cells_by_family": {f: int(cells[f"gap_{f}"].sum()) for f in fam_of_smp if f"gap_{f}" in cells}}, indent=1))


if __name__ == "__main__":
    main()
