"""How well do ground-ice maps predict measured ground ice? Existing maps against a model built from ArcSurf + PROBE, scored on
regions the model never saw.

Targets (per site, median of the top 5 m, from site_maps.csv): volumetric ice content (vic), visible ice (vis), excess ice (exc),
gravimetric water content (gwc). Existing maps sampled at the same sites: IPA ground-ice class (Brown et al. 1997), O'Neill et al.
(2019, Canada), Karjalainen et al. (2022, VIC GBM), NIEER (Wang, Ran & Li 2026, VIC at 5 m).
Models (fitted to PROBE sites):
  lookup      median of the target per ArcSurf hclass (the simplest map an ArcSurf + PROBE product could be)
  gbm_arcsurf gradient boosting on ArcSurf hclass and texture, MAGT and its spread (Obu et al. 2019), NCSCD SOC 0-100 cm
  gbm_geo     the same plus latitude and longitude
Validation: spatial blocks of BLOCK_KM in polar stereographic coordinates, grouped 10-fold: every site is predicted by a model
that saw no site within its block. Scores: Spearman rho, R2 and the spread ratio sd(pred)/sd(obs) on the held-out predictions,
with a bootstrap 95 % interval over blocks; the maps are scored on exactly the same sites.
Run (arcticbeach env, DATA set): python hpc/figures/ice_map_skill.py  -> $DATA/figures/bundle/ice_map_skill.json
"""
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import GroupKFold

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
BUN = DATA / "figures/bundle"
BLOCK_KM = 300
TARGETS = {"vic": "volumetric ice content", "vis": "visible ice content", "exc": "excess ice content", "gwc": "gravimetric water content"}
RNG = np.random.default_rng(16)


def stereo(lat, lon):
    lat, lon = np.radians(lat), np.radians(lon)
    r = 6371.0 * 2 * np.tan(np.pi / 4 - lat / 2)
    return r * np.sin(lon), -r * np.cos(lon)


def scores(y, p, blocks):
    ok = np.isfinite(y) & np.isfinite(p)
    y, p, b = y[ok], p[ok], blocks[ok]
    if len(y) < 20 or np.std(p) == 0:
        return {"n": int(len(y))}
    rho = spearmanr(y, p).correlation
    r2 = 1 - np.sum((y - p) ** 2) / np.sum((y - y.mean()) ** 2)
    ub = np.unique(b)
    boots = []
    for _ in range(300):
        pick = RNG.choice(ub, len(ub))
        idx = np.concatenate([np.flatnonzero(b == k) for k in pick])
        if len(idx) > 10 and np.std(p[idx]) > 0:
            boots.append(spearmanr(y[idx], p[idx]).correlation)
    lo, hi = np.nanpercentile(boots, [2.5, 97.5]) if boots else (math.nan, math.nan)
    return {"n": int(len(y)), "blocks": int(len(ub)), "rho": round(float(rho), 3), "rho_ci": [round(float(lo), 3), round(float(hi), 3)],
            "r2": round(float(r2), 3), "spread": round(float(np.std(p) / np.std(y)), 3)}


def main():
    m = pd.read_csv(BUN / "site_maps.csv")
    lay = pd.read_csv(BUN / "site_layers.csv")
    one = pd.read_csv(BUN / "site_oneill.csv")
    d = m.merge(lay, on="site_id", how="left").merge(one, on="site_id", how="left")
    x, yk = stereo(d["lat"].to_numpy(), d["lon"].to_numpy())
    d["block"] = (np.floor(x / BLOCK_KM)).astype(int).astype(str) + "_" + (np.floor(yk / BLOCK_KM)).astype(int).astype(str)
    ipa_rank = {"l": 1, "m": 2, "h": 3}
    d["ipa_rank"] = d["ipa_content"].map(lambda s: ipa_rank.get(str(s).strip().lower()[:1], np.nan) if isinstance(s, str) else np.nan)
    d["oneill_rank"] = pd.to_numeric(d["oneill_abundance"], errors="coerce").where(lambda v: v > 0)
    cats = ["arcsurf_hclass", "arcsurf_texture"]
    for c in cats:
        d[c] = d[c].fillna("none").astype("category")
    nums = ["magt", "magt_sd", "ncscd_socc100"]
    out = {"block_km": BLOCK_KM, "targets": {}}
    for t, label in TARGETS.items():
        col = f"{t}_top5_med"
        s = d[d[col].notna() & d["arcsurf_hclass"].notna()].copy().reset_index(drop=True)
        if len(s) < 60:
            continue
        y = s[col].to_numpy(float)
        groups = s["block"].to_numpy()
        k = min(10, s["block"].nunique())
        preds = {name: np.full(len(s), np.nan) for name in ("lookup", "gbm_arcsurf", "gbm_geo")}
        for tr, te in GroupKFold(n_splits=k).split(s, y, groups):
            a = s.iloc[tr]
            med = a.groupby("arcsurf_hclass", observed=True)[col].median()
            preds["lookup"][te] = s.iloc[te]["arcsurf_hclass"].map(med).astype(float).fillna(a[col].median()).to_numpy()
            for name, feats in (("gbm_arcsurf", cats + nums), ("gbm_geo", cats + nums + ["lat", "lon"])):
                X = s[feats].copy()
                model = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=20,
                                                      l2_regularization=1.0, categorical_features="from_dtype", random_state=0)
                model.fit(X.iloc[tr], y[tr])
                preds[name][te] = model.predict(X.iloc[te])
        res = {"label": label, "sites": int(len(s)), "blocks": int(s["block"].nunique()), "median_obs": round(float(np.median(y)), 2)}
        for name, p in preds.items():
            res[name] = scores(y, p, groups)
        for name, colm in (("IPA class", "ipa_rank"), ("O'Neill 2019 (Canada)", "oneill_rank"), ("Karjalainen 2022 VIC", "vic_gbm"),
                           ("NIEER VIC 5 m", "nieer_vic")):
            res[name] = scores(y, pd.to_numeric(s[colm], errors="coerce").to_numpy(float), groups)
        # the same comparison restricted to the sites where every continuous map has a value (Karjalainen and NIEER)
        both = s["vic_gbm"].notna() & s["nieer_vic"].notna()
        res["common_sites"] = {"n": int(both.sum())}
        for name, p in (("gbm_geo", preds["gbm_geo"]), ("gbm_arcsurf", preds["gbm_arcsurf"])):
            res["common_sites"][name] = scores(y[both], p[both], groups[both])
        for name, colm in (("Karjalainen 2022 VIC", "vic_gbm"), ("NIEER VIC 5 m", "nieer_vic"), ("IPA class", "ipa_rank")):
            res["common_sites"][name] = scores(y[both], pd.to_numeric(s.loc[both, colm], errors="coerce").to_numpy(float), groups[both])
        out["targets"][t] = res
        print(t, json.dumps({k2: (v.get("rho"), v.get("rho_ci"), v.get("r2"), v.get("n")) if isinstance(v, dict) and "rho" in v else v
                             for k2, v in res.items() if k2 != "common_sites"}, ensure_ascii=False))
        print("   common sites", json.dumps({k2: (v.get("rho"), v.get("r2"), v.get("n")) if isinstance(v, dict) else v
                                             for k2, v in res["common_sites"].items()}, ensure_ascii=False))
    (BUN / "ice_map_skill.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
