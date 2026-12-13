"""Which ground-ice values reach the release in the Mackenzie corridor (68-70.5 N, 132-141 W), core vs analysis layer."""
import sys, pandas as pd
R = sys.argv[1]
s = pd.read_parquet(f"{R}/analysis/samples.parquet", columns=["sample_id", "lat", "lon", "source_ids"])
box = set(s[(s.lat.between(68, 70.5)) & (s.lon.between(-141, -132))].sample_id)
print("analysis samples in box:", len(box))
for t in ("cryostratigraphy", "geotechnical_thermal"):
    d = pd.read_parquet(f"{R}/analysis/{t}.parquet")
    print(t, d.shape, list(d.columns)[:30])
    vc = [c for c in d.columns if "variable" in c]
    if vc:
        inb = d[d.sample_id.isin(box)]
        print("  all:", d[vc[0]].value_counts().head(12).to_dict()); print("  box:", inb[vc[0]].value_counts().head(12).to_dict())
m = pd.read_parquet(f"{R}/core/measurement.parquet")
print("core measurement cols:", list(m.columns))
vcol = [c for c in m.columns if "variable" in c][0]
ice = m[m[vcol].astype(str).str.contains("ice", case=False)]
print("core ice vars all:", ice[vcol].value_counts().head(12).to_dict())
print("core ice vars box:", ice[ice.sample_id.isin(box)][vcol].value_counts().head(12).to_dict())
sc = [c for c in m.columns if "source" in c]
if sc:
    o = m[m[sc[0]].astype(str).str.contains("of4924|pin-borehole")]
    print("of4924/pin measurements by var:", o[vcol].value_counts().head(15).to_dict())
oc = pd.read_parquet(f"{R}/core/occurrence.parquet"); print("occurrence cols", list(oc.columns)[:20], len(oc))
