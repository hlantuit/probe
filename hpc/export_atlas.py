"""Export the sample map for the comparison page: one row per located site, with sample count, data families,
source groups, scope and ice-content tier. Token-free; runs on Albedo after dashboard/count_compilation.py.

Writes dashboard/atlas_sites.json:
  {"generated", "families": [...], "groups": [...], "scopes": [...], "tiers": [...],
   "sites": [[lon, lat, n_samples, family_bits, group_bits, scope, tier, doubtful], ...]}
doubtful: 1 when the published position lies at sea far from the coast (hpc/site_location_flags.csv), else 0.
scope: 0 permafrost or active layer, 1 unclear, 2 lake/marine/other (as in hpc/out/scope_sources.csv).
tier (ice content): 0 none, 1 ice content in frozen ground, 2 frozen state inferred, 3 moisture or ice, frozen state
not stated (the three reporting tiers of count_compilation.py; 0 everywhere if that script has no tiers yet).

Run: python hpc/export_atlas.py [--db db/psdb.gpkg] [--scope hpc/out/scope_sources.csv] [--out dashboard/atlas_sites.json]
"""
import argparse
import csv
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "dashboard"))
import count_compilation as cc  # noqa: E402  (scope and tier logic shared with the counts)

FAMILIES = ["cryostratigraphy", "sediment", "organic_carbon", "water_chemistry_isotopes", "gases",
            "geochronology", "palaeoecology", "biology", "contaminants", "geotechnical_thermal"]
GROUPS = ["PANGAEA", "Published compilations", "Canadian boreholes", "Soil survey databases", "Other"]
SCOPE_CODE = {cc.PF: 0, "unclear": 1, "lake": 2, "marine": 2, "other": 2, "outside_extent": 2}


# the published compilations loaded by hpc/compilations_adapter.py (PermHg and Karjalainen carry repository ids)
COMPILATION_IDS = {"src:zenodo:18483492", "src:essd:essd-2022-144-supplement"}


def group_of(source_id):
    s = (source_id or "").lower()
    if s in COMPILATION_IDS or any(k in s for k in ("palmtag", "permhg", "iryp", "karjalainen", "kanevskiy")):
        return 1
    if s.startswith("src:pangaea:"):
        return 0
    if any(k in s for k in ("src:gsc:", "src:nrcan:", "src:ntgs:")):
        return 2
    if any(k in s for k in ("kssl", "ncss", "npdb", "cansis", "iiasa", "soil")):
        return 3
    return 4


def table_map(c, table, key_hint, val_hint):
    """{key: value} from a temp table whose exact column names may change: picks columns by name hint."""
    cur = c.execute(f"SELECT * FROM {table}")
    cols = [d[0] for d in cur.description]
    k = next(i for i, n in enumerate(cols) if key_hint in n)
    v = next(i for i, n in enumerate(cols) if val_hint in n and i != k)
    return {r[k]: r[v] for r in cur}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "db" / "psdb.gpkg"))
    ap.add_argument("--scope", default=str(ROOT / "hpc" / "out" / "scope_sources.csv"))
    ap.add_argument("--out", default=str(ROOT / "dashboard" / "atlas_sites.json"))
    a = ap.parse_args()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)

    src_scope, sf_override = cc.read_scope(Path(a.scope))
    cc.prepare_scope(c, src_scope, sf_override)
    site_scope = table_map(c, "t_site_scope", "site", "scope")

    # ice-content tiers per sampling feature, if count_compilation.py builds them (t_tier_sf: sf_id, strict, mid)
    tier_sf, any_ice_sf = {}, set()
    prep = next((getattr(cc, n) for n in dir(cc) if n.startswith("prepare_tier")), None)
    if prep:
        try:
            prep(c)
            tier_sf = {sf: (1 if strict else 2 if mid else 0)
                       for sf, strict, mid in c.execute("SELECT sf_id, strict, mid FROM t_tier_sf")}
        except Exception as e:  # tiers are optional for the map
            print(f"tiers unavailable: {type(e).__name__}: {e}")
    ice_vars = tuple(cc.ICE_CONTENT_VARS)
    any_ice_sf = {r[0] for r in c.execute(
        f"SELECT DISTINCT sf_id FROM v_meas WHERE sf_id IS NOT NULL AND aggregate_id IS NULL "
        f"AND variable_code IN ({','.join('?' * len(ice_vars))})", ice_vars)}

    fam_of = {code: FAMILIES.index(f) for code, f in
              c.execute("SELECT code, family FROM vocab_term WHERE slot = 'variable'") if f in FAMILIES}
    sf_site = dict(c.execute("SELECT sf_id, site_id FROM sampling_feature"))
    fams, groups, tier = defaultdict(int), defaultdict(int), {}
    for sf, var, src in c.execute("SELECT DISTINCT sf_id, variable_code, source_id FROM v_meas "
                                  "WHERE sf_id IS NOT NULL AND aggregate_id IS NULL"):
        site = sf_site.get(sf)
        if site is None:
            continue
        if var in fam_of:
            fams[site] |= 1 << fam_of[var]
        groups[site] |= 1 << group_of(src)
    for sf in any_ice_sf:
        site = sf_site.get(sf)
        if site is not None:
            t = tier_sf.get(sf) or 3
            tier[site] = min(tier.get(site, 3), t)
    for sid, src in c.execute("SELECT DISTINCT o.entity_id, o.source_id FROM occurrence o WHERE o.entity_kind = 'site'"):
        groups[sid] |= 1 << group_of(src)
    # sites known only through summaries (grid-cell and site means of the compilations)
    for sid, src in c.execute("SELECT DISTINCT COALESCE(a.site_id, f.site_id), a.source_id FROM aggregate a "
                              "LEFT JOIN sampling_feature f ON f.sf_id = a.sf_id"):
        if sid is not None:
            groups[sid] |= 1 << group_of(src)
    for sf, src in c.execute("SELECT DISTINCT entity_id, source_id FROM occurrence WHERE entity_kind = 'sampling_feature'"):
        site = sf_site.get(sf)
        if site is not None:
            groups[site] |= 1 << group_of(src)
    n_samples = dict(c.execute("SELECT f.site_id, COUNT(*) FROM sample s "
                               "JOIN sampling_feature f ON f.sf_id = s.sf_id GROUP BY f.site_id"))

    # sites whose published position lies at sea, far from the coast: kept, drawn as doubtful (hpc/site_location_flags.csv)
    flags_csv = Path(__file__).resolve().parent / "site_location_flags.csv"
    doubtful = {r["site_id"] for r in csv.DictReader(open(flags_csv, encoding="utf-8"))} if flags_csv.exists() else set()
    rows = []
    for site, lat, lon in c.execute("SELECT site_id, lat, lon FROM site WHERE lat IS NOT NULL AND lon IS NOT NULL"):
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        rows.append([round(lon, 3), round(lat, 3), n_samples.get(site, 0), fams.get(site, 0),
                     groups.get(site) or 1 << 4, SCOPE_CODE.get(site_scope.get(site, "unclear"), 1), tier.get(site, 0),
                     1 if site in doubtful else 0])
    out = {"generated": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "families": FAMILIES, "groups": GROUPS,
           "scopes": ["permafrost or active layer", "unclear", "lake, marine, other or outside the permafrost region"],
           "tiers": ["none", "ice content in frozen ground", "frozen state inferred",
                     "moisture or ice, frozen state not stated"],
           "tiers_available": bool(tier_sf),
           "sites": rows}
    Path(a.out).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    by_scope = defaultdict(int)
    for r in rows:
        by_scope[r[5]] += 1
    print(f"{len(rows)} located sites -> {a.out} | by scope {dict(by_scope)} | tiers available: {bool(tier_sf)}")


if __name__ == "__main__":
    main()
