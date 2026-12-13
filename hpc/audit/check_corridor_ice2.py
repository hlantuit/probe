"""Where do the visible-ice values sit: on samples or on intervals, and where are their sampling features?"""
import sys, pandas as pd
R = sys.argv[1]
m = pd.read_parquet(f"{R}/core/measurement.parquet", columns=["measurement_id", "sample_id", "interval_id", "sf_id", "variable_code", "source_id", "value_norm"])
sf = pd.read_parquet(f"{R}/core/sampling_feature.parquet"); print("sf cols", list(sf.columns)[:25])
iv = pd.read_parquet(f"{R}/core/interval.parquet"); print("interval cols", list(iv.columns)[:20])
smp = pd.read_parquet(f"{R}/core/sample.parquet"); print("sample cols", list(smp.columns)[:20])
a = set(pd.read_parquet(f"{R}/analysis/cryostratigraphy.parquet", columns=["measurement_id"]).measurement_id)
for v in ("visible_ice_content", "excess_ice_content", "ice_content_volumetric"):
    x = m[m.variable_code == v]
    print(f"\n{v}: {len(x)}  on sample {x.sample_id.notna().sum()}  on interval {x.interval_id.notna().sum()}  in analysis {x.measurement_id.isin(a).sum()}")
    print(" by source (top):", x.source_id.value_counts().head(6).to_dict())
    print(" in analysis by source:", x[x.measurement_id.isin(a)].source_id.value_counts().head(6).to_dict())
    print(" NOT in analysis by source:", x[~x.measurement_id.isin(a)].source_id.value_counts().head(6).to_dict())
x = m[(m.variable_code == "visible_ice_content") & (~m.measurement_id.isin(a))]
sid = x.sample_id.dropna()
s2 = smp[smp.sample_id.isin(sid)]
print("\nmissing visible-ice samples:", len(s2), "cols", s2.columns.tolist()[:12])
for c in ("in_scope", "scope", "scope_status", "material_type_code", "sample_kind"):
    if c in s2.columns: print(c, s2[c].value_counts().head(8).to_dict())
lat = [c for c in sf.columns if c.startswith("lat")]; lon = [c for c in sf.columns if c.startswith("lon")]
if lat and "sf_id" in s2.columns:
    g = sf[sf.sf_id.isin(s2.sf_id)]
    print("their sf lat/lon ranges:", g[lat[0]].describe().round(2).to_dict(), g[lon[0]].describe().round(2).to_dict())
    b = g[g[lat[0]].between(68, 70.5) & g[lon[0]].between(-141, -132)]; print("sf in corridor:", len(b), "of", len(g))
