"""Added-value products of a PROBE release for validation and modelling (authors' request 2026-11-14). They are computed from the analysis
layer of the release only, with the methods of the paper's figures, so that a user can reproduce them from the release.

  products/carbon_stocks           one row per sampling feature x window (0-0.3 m, 0-1 m): organic-carbon and nitrogen stocks from samples
                                   with organic carbon (or nitrogen) and dry bulk density measured on the same sample, with the share of the
                                   window the measured layers cover. For the validation of soil-carbon maps and models.
  products/ice_below_table         one row per borehole whose own samples locate the permafrost table (a frozen sample below an unfrozen
                                   one): the table depth and the volumetric ice, excess ice and gravimetric water content of the 5 m below
                                   it. For the validation of ground-ice maps of the top 5 m of permafrost (as Fig. 'ground-ice maps').
  products/radiocarbon_calibrated  one row per finite radiocarbon age with a stated error: the age calibrated with IntCal20 (median and the
                                   68 % and 95 % central intervals).
  products/ground_ice_isotopes     one row per sample with d18O or d2H of ice or water: both values, the deuterium excess, the kind of
                                   ice, and the calibrated age where the same sample was dated.
  products/gridded_depth_summary   one row per 1 x 2 degree cell x depth bin x variable: sites, samples, and the median and quartiles of the
                                   site medians. For land-surface and permafrost models.

Run after build_products.py:  $PY release/build_products_extra.py --release $DATA/release/probe_<date>
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
INTCAL = ROOT / "release" / "data" / "intcal20.14c"
GRID = np.arange(0, 55001, 5.0)               # cal yr BP
MAX_CAL_14C = 50000.0                         # as Fig. radiocarbon: dates beyond 50 14C ka are not calibrated
FROZEN_MATERIALS = ("MAT_ICE", "MAT_CORE")    # as Fig. ground-ice maps
ICE_BODIES = ("FORM_WEDGE", "FORM_MASSIVE", "FORM_MASSIVE_IRREG")
PURE_ICE = 95.0                               # % volumetric: ice itself, not pore and segregated ice
BELOW_TABLE = 5.0                             # m
STOCK_WINDOWS = [(0.0, 0.3), (0.0, 1.0)]
MIN_COVER = 0.8                               # share of a window the measured layers must cover for a stock
BD_RANGE = (0.02, 2.2)                        # g cm-3, as Fig. carbon
BINS = [(0.0, 0.3), (0.3, 1.0), (1.0, 2.0), (2.0, 5.0), (5.0, 10.0), (10.0, math.inf)]
BIN_LABEL = ["0-0.3 m", "0.3-1 m", "1-2 m", "2-5 m", "5-10 m", ">10 m"]
CELL_LAT, CELL_LON = 1.0, 2.0
GRID_VARS = ["water_content_gravimetric_dry", "ice_content_volumetric", "excess_ice_content", "visible_ice_content",
             "total_organic_carbon", "total_nitrogen", "dry_bulk_density"]
SITE_COLS = ["site_id", "lat", "lon", "location_uncertainty_m", "permafrost_zone"]


def values(rel, family, codes):
    """the uncensored values of `codes` in a family table, on samples: sample_id, variable_code, value, source_id"""
    t = pd.read_parquet(rel / "analysis" / f"{family}.parquet",
                        columns=["sample_id", "variable_code", "value", "censoring", "uncertainty", "uncertainty_kind", "unit",
                                 "measurement_id", "source_id"])
    t = t[t.variable_code.isin(codes) & t.sample_id.notna() & t.value.notna()]
    return t[t.censoring.isna() | t.censoring.isin(["", "none"])]   # the release writes "none" for an uncensored value


def per_sample(t, code):
    v = t[t.variable_code == code].groupby("sample_id").agg(value=("value", "mean"), src=("source_id", lambda s: "|".join(sorted(set(s)))))
    return v


def write(df, path, fields, title, desc):
    df.to_csv(path.with_suffix(".csv"), index=False)
    df.to_parquet(path.with_suffix(".parquet"), index=False)
    return {"name": path.name, "path": path.name + ".csv", "title": title, "description": desc, "format": "csv",
            "schema": {"fields": [{"name": c, "description": fields.get(c, "")} for c in df.columns]}}


# ---------------------------------------------------------------------------------------------------------------- carbon stocks
def carbon_stocks(rel, smp):
    oc = values(rel, "organic_carbon", ["total_organic_carbon", "total_nitrogen"])
    sd = values(rel, "sediment", ["dry_bulk_density"])
    toc, tn, bd = per_sample(oc, "total_organic_carbon"), per_sample(oc, "total_nitrogen"), per_sample(sd, "dry_bulk_density")
    bd = bd[(bd.value >= BD_RANGE[0]) & (bd.value <= BD_RANGE[1])]
    s = smp.set_index("sample_id")
    s = s[s.depth_top_m.notna() & s.depth_bottom_m.notna() & (s.depth_bottom_m > s.depth_top_m)]
    rows = []
    for elem, conc in (("soc", toc), ("tn", tn)):
        j = conc.join(bd, lsuffix="_c", rsuffix="_bd", how="inner").join(s[["sf_id", "depth_top_m", "depth_bottom_m"]], how="inner")
        j["dens"] = j.value_c / 100 * j.value_bd * 1000          # kg m-3: fraction x g cm-3 x 1000
        for sf, g in j.groupby("sf_id"):
            for top, bot in STOCK_WINDOWS:
                lay = [(max(a, top), min(b, bot), d, src1, src2) for a, b, d, src1, src2 in
                       zip(g.depth_top_m, g.depth_bottom_m, g.dens, g.src_c, g.src_bd) if min(b, bot) > max(a, top)]
                if not lay:
                    continue
                # the union of the layers (duplicated or overlapping layers count once in the coverage)
                iv = sorted((a, b) for a, b, *_ in lay)
                union, cur = 0.0, None
                for a, b in iv:
                    if cur is None or a > cur[1]:
                        if cur:
                            union += cur[1] - cur[0]
                        cur = [a, b]
                    else:
                        cur[1] = max(cur[1], b)
                union += cur[1] - cur[0]
                w = np.array([b - a for a, b, *_ in lay])
                mean = float(np.average([x[2] for x in lay], weights=w))
                cover = union / (bot - top)
                rows.append({"sf_id": sf, "element": elem, "window": f"{top:g}-{bot:g} m", "n_layers": len(lay),
                             "coverage": round(cover, 3), "mean_density_kg_m3": round(mean, 3),
                             "stock_kg_m2": round(mean * (bot - top), 3) if cover >= MIN_COVER else None,
                             "source_ids": "|".join(sorted({p for *_, a1, a2 in lay for p in (a1 + "|" + a2).split("|")}))})
    st = pd.DataFrame(rows)
    if st.empty:
        return st
    wide = st.pivot_table(index=["sf_id", "window"], columns="element",
                          values=["n_layers", "coverage", "mean_density_kg_m3", "stock_kg_m2"], aggfunc="first")
    wide.columns = [f"{e}_{v}" for v, e in wide.columns]
    src = st.groupby(["sf_id", "window"]).source_ids.agg(lambda x: "|".join(sorted({p for s_ in x for p in s_.split("|") if p})))
    wide = wide.join(src).reset_index()
    first = smp.drop_duplicates("sf_id").set_index("sf_id")[["sf_label", "sf_type_code"] + SITE_COLS]
    out = wide.join(first, on="sf_id")
    lead = ["sf_id", "sf_label", "sf_type_code"] + SITE_COLS + ["window"]
    return out[lead + [c for c in out.columns if c not in lead]]


STOCK_COLS = {
    "sf_id": "PROBE identifier of the sampling feature (profile)", "sf_label": "label as the source prints it",
    "sf_type_code": "type of sampling feature", "site_id": "PROBE identifier of the site", "lat": "latitude, WGS 84",
    "lon": "longitude, WGS 84", "location_uncertainty_m": "location radius of the site, m",
    "permafrost_zone": "permafrost zone of the site (Obu et al. 2019)", "window": "depth window below the ground surface",
    "soc_n_layers": "samples with organic carbon and dry bulk density in the window",
    "soc_coverage": "share of the window covered by those samples' depth intervals (overlaps counted once)",
    "soc_mean_density_kg_m3": "thickness-weighted mean organic-carbon density of the layers, kg C m-3 (TOC % / 100 x dry bulk density)",
    "soc_stock_kg_m2": "organic-carbon stock of the window, kg C m-2 (mean density x window thickness); empty when the layers cover less "
                       "than 80 % of the window. No correction for coarse fragments or ice: dry bulk density as measured",
    "tn_n_layers": "samples with total nitrogen and dry bulk density in the window", "tn_coverage": "as soc_coverage, for nitrogen",
    "tn_mean_density_kg_m3": "thickness-weighted mean nitrogen density, kg N m-3", "tn_stock_kg_m2": "nitrogen stock, kg N m-2, as soc",
    "source_ids": "sources of the values, separated by '|'"}


# ------------------------------------------------------------------------------------------------------------- ice below table
def ice_below_table(rel, smp):
    s = smp[smp.depth_m.notna()].copy()
    s["frozen"] = (s.frozen_state.isin(["frozen", "partially_frozen"]) | s.material_type_code.isin(FROZEN_MATERIALS)
                   | s.ice_form_code.notna() & (s.ice_form_code != "") | s.cryostructure_code.notna() & (s.cryostructure_code != ""))
    s["unfrozen"] = s.frozen_state == "unfrozen"
    rows = []
    cr = values(rel, "cryostratigraphy", ["ice_content_volumetric", "excess_ice_content"])
    gt = values(rel, "geotechnical_thermal", ["water_content_gravimetric_dry"])
    vals = pd.concat([cr, gt])
    vals = vals.merge(s[["sample_id", "sf_id", "depth_m", "frozen", "unfrozen", "ice_form_code"]], on="sample_id")
    by_sf = dict(tuple(vals.groupby("sf_id")))
    for sf, g in s[s.sf_id.isin(by_sf)].groupby("sf_id"):
        f, u = g[g.frozen].depth_m, g[g.unfrozen].depth_m
        if f.empty or u.empty or not u.min() < f.min():
            continue
        table = float(f.min())
        above = float(u[u < table].max())
        v = by_sf[sf]
        v = v[(v.depth_m >= table) & (v.depth_m <= table + BELOW_TABLE) & ~v.unfrozen]
        body = v.ice_form_code.isin(ICE_BODIES)
        r = {"sf_id": sf, "table_depth_m": round(table, 3), "deepest_unfrozen_above_m": round(above, 3)}
        for code, key, keep in (("ice_content_volumetric", "vic", ~body & (v.value < PURE_ICE)), ("excess_ice_content", "exc", ~body),
                                ("water_content_gravimetric_dry", "gwc", v.frozen)):
            x = v[(v.variable_code == code) & keep].groupby("sample_id").value.mean()
            r[f"{key}_n"] = len(x)
            r[f"{key}_median"] = round(float(x.median()), 2) if len(x) else None
        if r["vic_n"] or r["exc_n"] or r["gwc_n"]:
            r["source_ids"] = "|".join(sorted(set(v.source_id)))
            rows.append(r)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    first = smp.drop_duplicates("sf_id").set_index("sf_id")[["sf_label"] + SITE_COLS]
    out = out.join(first, on="sf_id")
    lead = ["sf_id", "sf_label"] + SITE_COLS
    return out[lead + [c for c in out.columns if c not in lead]]


TABLE_COLS = {
    "table_depth_m": "depth of the permafrost table, m: the shallowest sample of the borehole that is frozen (stated frozen, ice, frozen core, "
                     "an ice form or a cryostructure), where a sample stated unfrozen lies above it",
    "deepest_unfrozen_above_m": "depth of the deepest sample stated unfrozen above the table, m (the table lies between the two)",
    "vic_n": "samples with volumetric ice content in the 5 m below the table (wedge and massive ice and samples of 95 % ice or more left out)",
    "vic_median": "median volumetric ice content of those samples, %", "exc_n": "samples with excess ice content in the window (wedge "
    "and massive ice left out)", "exc_median": "median excess ice content, %", "gwc_n": "frozen samples with gravimetric water content "
    "(dry basis) in the window", "gwc_median": "median gravimetric water content (dry basis) of frozen samples, %",
    "source_ids": "sources of the values, separated by '|'"}


# ------------------------------------------------------------------------------------------------------------------- radiocarbon
def intcal():
    t, mu, sg = [], [], []
    for line in open(INTCAL, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        p = line.replace(",", " ").split()
        t.append(float(p[0])), mu.append(float(p[1])), sg.append(float(p[2]))
    o = np.argsort(t)
    t, mu, sg = np.array(t)[o], np.array(mu)[o], np.array(sg)[o]
    return np.interp(GRID, t, mu), np.interp(GRID, t, sg)


def calibrate(age, sd, mu, sg):
    s2 = sd ** 2 + sg ** 2
    p = np.exp(-0.5 * (age - mu) ** 2 / s2) / np.sqrt(s2)
    tot = p.sum()
    if tot <= 0:
        return None
    c = np.cumsum(p / tot)
    q = lambda f: float(GRID[min(np.searchsorted(c, f), len(GRID) - 1)])
    return q(0.5), q(0.1587), q(0.8413), q(0.0228), q(0.9772)


def radiocarbon(rel, smp):
    g = values(rel, "geochronology", ["radiocarbon_age"])
    mu, sg = intcal()
    rows = []
    for r in g.itertuples():
        sd = r.uncertainty
        kind = (r.uncertainty_kind or "")
        if pd.isna(sd) or sd <= 0:
            continue
        if kind.startswith("2sigma"):
            sd = sd / 2
        elif kind not in ("", "sd_1sigma", "analytical_precision", "unknown"):
            continue
        if not 0 < r.value <= MAX_CAL_14C:
            continue
        cal = calibrate(r.value, sd, mu, sg)
        if not cal:
            continue
        rows.append({"measurement_id": r.measurement_id, "sample_id": r.sample_id, "age_14c_bp": r.value, "age_14c_sd": round(sd, 1),
                     "cal_median_bp": cal[0], "cal_68_low_bp": cal[1], "cal_68_high_bp": cal[2], "cal_95_low_bp": cal[3],
                     "cal_95_high_bp": cal[4], "source_id": r.source_id})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    first = smp.set_index("sample_id")[["sf_id", "depth_m", "material_type_code", "ice_form_code"] + SITE_COLS]
    out = out.join(first, on="sample_id")
    lead = ["measurement_id", "sample_id", "sf_id"] + SITE_COLS + ["depth_m", "material_type_code", "ice_form_code"]
    return out[lead + [c for c in out.columns if c not in lead]]


C14_COLS = {
    "age_14c_bp": "conventional radiocarbon age as the source gives it, 14C yr BP", "age_14c_sd": "its 1-sigma error, yr (a 2-sigma "
    "error halved)", "cal_median_bp": "median calibrated age, cal yr BP (IntCal20, Reimer et al. 2020; 5-year grid)",
    "cal_68_low_bp": "lower bound of the central 68.3 % interval, cal yr BP", "cal_68_high_bp": "upper bound of the 68.3 % interval",
    "cal_95_low_bp": "lower bound of the central 95.4 % interval", "cal_95_high_bp": "upper bound of the 95.4 % interval",
    "material_type_code": "material of the dated sample", "ice_form_code": "form of ice of the dated sample, where ice"}


# --------------------------------------------------------------------------------------------------------------------- isotopes
def ice_kind(form, mat):
    """as Fig. stable water isotopes"""
    if form == "FORM_WEDGE":
        return "ice wedge"
    if form in ("FORM_MASSIVE", "FORM_TABULAR"):
        return "massive or tabular ice"
    if form in ("FORM_LENS", "FORM_PORE", "FORM_SEGREGATED", "FORM_VEIN"):
        return "segregated or pore ice"
    if mat == "MAT_WATER_PORE":
        return "pore water"
    if mat in ("MAT_ICE", "MAT_SED", "MAT_CORE"):
        return "ground ice, form not stated"
    return "other"


def isotopes(rel, smp, c14):
    w = values(rel, "water_chemistry_isotopes", ["d18o_water", "d2h_water"])
    o, h = per_sample(w, "d18o_water"), per_sample(w, "d2h_water")
    j = o.rename(columns={"value": "d18o_permil_vsmow", "src": "src_o"}).join(
        h.rename(columns={"value": "d2h_permil_vsmow", "src": "src_h"}), how="outer")
    j["d_excess_permil"] = (j.d2h_permil_vsmow - 8 * j.d18o_permil_vsmow).round(2)
    j["source_ids"] = [ "|".join(sorted({p for s_ in (a, b) if isinstance(s_, str) for p in s_.split("|")})) for a, b in zip(j.src_o, j.src_h)]
    j = j.drop(columns=["src_o", "src_h"])
    s = smp.set_index("sample_id")[["sf_id", "depth_m", "material_type_code", "ice_form_code"] + SITE_COLS]
    j = j.join(s, how="inner")
    j["ice_kind"] = [ice_kind(f, m) for f, m in zip(j.ice_form_code, j.material_type_code)]
    if not c14.empty:
        j = j.join(c14.groupby("sample_id").cal_median_bp.median().rename("cal_age_median_bp"))
    j = j.reset_index().rename(columns={"index": "sample_id"})
    lead = ["sample_id", "sf_id"] + SITE_COLS + ["depth_m", "ice_kind", "material_type_code", "ice_form_code"]
    return j[lead + [c for c in j.columns if c not in lead]]


ISO_COLS = {
    "ice_kind": "kind of ice: ice wedge, massive or tabular ice, segregated or pore ice, pore water, ground ice with its form not stated",
    "d18o_permil_vsmow": "d18O, per mil VSMOW (mean of the sample's values)", "d2h_permil_vsmow": "d2H, per mil VSMOW",
    "d_excess_permil": "deuterium excess d = d2H - 8 d18O (Dansgaard 1964), per mil, where both are measured",
    "cal_age_median_bp": "median calibrated radiocarbon age of the same sample, cal yr BP (products/radiocarbon_calibrated)"}


# ---------------------------------------------------------------------------------------------------------------------- grid
def gridded(rel, smp):
    parts = [values(rel, "geotechnical_thermal", GRID_VARS), values(rel, "cryostratigraphy", GRID_VARS),
             values(rel, "organic_carbon", GRID_VARS), values(rel, "sediment", GRID_VARS)]
    v = pd.concat(parts)
    v = v.groupby(["sample_id", "variable_code"]).value.mean().reset_index()
    s = smp[smp.depth_m.notna()][["sample_id", "site_id", "lat", "lon", "depth_m"]]
    v = v.merge(s, on="sample_id")
    v["depth_bin"] = pd.cut(v.depth_m, [b[0] for b in BINS] + [math.inf], labels=BIN_LABEL, right=False)
    v = v[v.depth_bin.notna()]
    v["cell_lat_min"] = (np.floor(v.lat / CELL_LAT) * CELL_LAT).round(1)
    v["cell_lon_min"] = (np.floor(v.lon / CELL_LON) * CELL_LON).round(1)
    site = v.groupby(["cell_lat_min", "cell_lon_min", "depth_bin", "variable_code", "site_id"], observed=True).agg(
        m=("value", "median"), n=("value", "size")).reset_index()
    g = site.groupby(["cell_lat_min", "cell_lon_min", "depth_bin", "variable_code"], observed=True).agg(
        n_sites=("site_id", "size"), n_samples=("n", "sum"), median=("m", "median"),
        q25=("m", lambda x: x.quantile(0.25)), q75=("m", lambda x: x.quantile(0.75))).reset_index()
    units = pd.concat([pd.read_parquet(rel / "analysis" / f"{f}.parquet", columns=["variable_code", "unit"]).drop_duplicates()
                       for f in ("geotechnical_thermal", "cryostratigraphy", "organic_carbon", "sediment")]).drop_duplicates("variable_code")
    g = g.merge(units, on="variable_code", how="left")
    for c in ("median", "q25", "q75"):
        g[c] = g[c].round(3)
    g["depth_bin"] = g.depth_bin.astype(str)
    return g


GRID_COLS = {
    "cell_lat_min": "southern edge of the 1 x 2 degree cell, degrees", "cell_lon_min": "western edge of the cell, degrees",
    "depth_bin": "depth bin below the ground surface (a sample falls in the bin of its depth)", "variable_code": "variable",
    "n_sites": "sites with values in the cell and bin", "n_samples": "samples behind them",
    "median": "median of the site medians (each site counts once, however many samples it holds)", "q25": "25th percentile of the site "
    "medians", "q75": "75th percentile of the site medians", "unit": "canonical unit"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--out", help="write here instead of <release>/products (a test run; the release summary is left alone)")
    args = ap.parse_args()
    rel = Path(args.release)
    out = Path(args.out) if args.out else rel / "products"
    out.mkdir(parents=True, exist_ok=True)
    smp = pd.read_parquet(rel / "analysis" / "samples.parquet")
    res, counts = [], {}
    st = carbon_stocks(rel, smp)
    res.append(write(st, out / "carbon_stocks", {**STOCK_COLS}, "Carbon and nitrogen stocks of profiles",
                     "Organic-carbon and nitrogen stocks of 0-0.3 m and 0-1 m per profile, from samples with organic carbon or nitrogen "
                     "and dry bulk density measured on the same sample."))
    counts["carbon_stocks_profiles_0_1m"] = int(st[(st.window == "0-1 m") & st.soc_stock_kg_m2.notna()].sf_id.nunique()) if not st.empty else 0
    counts["carbon_stocks_profiles_0_03m"] = int(st[(st.window == "0-0.3 m") & st.soc_stock_kg_m2.notna()].sf_id.nunique()) if not st.empty else 0
    it = ice_below_table(rel, smp)
    res.append(write(it, out / "ice_below_table", {**TABLE_COLS, **STOCK_COLS}, "Ground ice below the permafrost table",
                     "Ice and water contents of the 5 m below the permafrost table, at boreholes whose own samples locate the table."))
    counts["ice_below_table_boreholes"] = len(it)
    c14 = radiocarbon(rel, smp)
    res.append(write(c14, out / "radiocarbon_calibrated", {**C14_COLS, **STOCK_COLS}, "Calibrated radiocarbon ages",
                     "Finite radiocarbon ages with a stated error, calibrated with IntCal20."))
    counts["radiocarbon_calibrated"] = len(c14)
    iso = isotopes(rel, smp, c14)
    res.append(write(iso, out / "ground_ice_isotopes", {**ISO_COLS, **STOCK_COLS}, "Stable water isotopes of ground ice",
                     "d18O, d2H and deuterium excess of ice and pore water, by kind of ice, with the calibrated age of dated samples."))
    counts["ground_ice_isotopes_samples"] = len(iso)
    gr = gridded(rel, smp)
    res.append(write(gr, out / "gridded_depth_summary", GRID_COLS, "Gridded summary by depth",
                     "Median and quartiles of the site medians of key variables per 1 x 2 degree cell and depth bin."))
    counts["gridded_cells"] = int(gr[["cell_lat_min", "cell_lon_min"]].drop_duplicates().shape[0])
    # into the products' datapackage and the release summary
    dp = out / "datapackage.json"
    pkg = json.load(open(dp, encoding="utf-8")) if dp.exists() else {"name": "probe-products", "resources": []}
    names = {r["name"] for r in res}
    pkg["resources"] = [r for r in pkg.get("resources", []) if r.get("name") not in names] + res
    dp.write_text(json.dumps(pkg, indent=1, ensure_ascii=False), encoding="utf-8")
    sp = rel / "summary.json"
    if sp.exists() and not args.out:
        s = json.load(open(sp, encoding="utf-8"))
        s["products_extra"] = counts
        sp.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(counts, indent=1))


if __name__ == "__main__":
    main()
