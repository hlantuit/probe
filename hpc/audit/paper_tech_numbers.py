"""The release-derived numbers of paper/manual_numbers.json ('tech', 'pipeline'), from the release summary, the supplement tables, the
database and hpc/out/summary_corrections.json (read-only). Prints one JSON object; the paper's numbers are updated from it by hand
(2026-11-07: kept as a script, before it was run inline after every release).
  $PY hpc/audit/paper_tech_numbers.py [TAG]        (run from $PSDB, after release_after_rebuild.sh)"""
import csv
import json
import sqlite3
import sys

import pandas as pd

TAG = sys.argv[1] if len(sys.argv) > 1 else "20261029"
D = "/path/to/psdb_data/release/"
REL = D + f"probe_{TAG}/"
T = D + f"probe_{TAG}_supplement/tables/"
r = json.load(open(REL + "summary.json"))
v = r["variable_counts"]
reg = pd.read_csv(T + "S09b_by_region.csv").set_index("region").samples
ft = pd.read_csv(T + "S09h_by_feature_type.csv").set_index("sf_type").samples
mat = pd.read_csv(T + "S09e_by_material.csv")
org = mat[mat.material.str.startswith("MAT_ORG")].iloc[0]
s1 = pd.read_csv(T + "S01a_sources_in_scope.csv")
pal = s1[s1.source_id == "src:bolin:palmtag-2022-pedon-1"].n_samples_in_scope.iloc[0]
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
sc = {x["source_id"]: x["scope"] for x in csv.DictReader(open("hpc/out/scope_sources.csv", encoding="utf-8"))}
pg = [x[0] for x in c.execute("SELECT source_id FROM source WHERE source_id LIKE 'src:pangaea:%'")]
k = json.load(open("hpc/out/summary_corrections.json"))
dfw = k.get("dry_from_wet", {})
g = pd.read_parquet(REL + "analysis/geotechnical_thermal.parquet")
dcol = "is_derived" if "is_derived" in g.columns else None
dry = g[g.variable_code == "water_content_gravimetric_dry"] if "variable_code" in g.columns else g.iloc[0:0]
out = {"tech": {"release_samples": r["samples_in_scope"], "release_values": r["values"], "release_variables": r["variables"],
                "release_sources": r["sources"], "release_sites": r["sites"], "release_intervals": r["intervals_in_scope"],
                "withheld_values": r["values_withheld_licence"], "org_samples": int(org.samples), "org_sites": int(org.sites),
                "palmtag_samples": int(pal), "region_canada": int(reg["Canada"]), "region_alaska": int(reg["Alaska"]),
                "region_esib": int(reg["East Siberia & Chukotka"]), "ft_core": int(ft["core"]), "ft_pit": int(ft["pit"]),
                "ft_exposure": int(ft["exposure"]), "ft_ice_body": int(ft["ice_body"]),
                "wc_dry_values": v["water_content_gravimetric_dry"]["values"], "wc_wet_values": v["water_content_gravimetric_wet"]["values"],
                "wc_vol_values": v["water_content_volumetric"]["values"], "ice_vol_values": v["ice_content_volumetric"]["values"],
                "excess_values": v["excess_ice_content"]["values"], "visible_values": v["visible_ice_content"]["values"],
                "visible_on_intervals": v["visible_ice_content"]["intervals"],
                "wc_dry_derived": dfw.get("derived"), "wc_both_pairs": dfw.get("check_pairs"),
                "wc_dry_derived_release": int(dry[dcol].fillna(0).astype(int).sum()) if dcol and len(dry) else None},
       "pipeline": {"pangaea_datasets": len(pg), "pangaea_in_scope": sum(sc.get(s) == "permafrost_or_active_layer" for s in pg)}}
print(json.dumps(out))
f = k["impossible_flags"]
print("TABLE6 impossible", sum(x for x in f.values() if isinstance(x, int)), "| positions", k["latlon_swap"], k["lon_sign"], k["site_coords"].get("sites"),
      "| method_fill", sum(k["method_fill"]["excess_ice_methods"].values()) + sum(k["method_fill"]["relabelled"].values()),
      "| dry_from_wet", json.dumps(dfw)[:600], "| analysis columns", list(g.columns)[:40])
