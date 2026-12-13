"""Deterministic anomaly scan of the whole database: every measurement, every sample, every source.

Each check writes rows to one long table, one row per flagged measurement or sample (check, severity, source_id, scope,
variable, value as given, unit as given, normalised value, locator, detail). A summary per check and per source follows.
The checks find candidates, not verdicts: hpc/audit/agentic_packets.py samples them for verification against the
sources.

Checks
  range        value_norm outside physical bounds for its variable (BOUNDS)
  sentinel     a missing-value code loaded as a value (-99, -999, -9999, 999, 9999, -1 on non-negative variables)
  unnormalised a numeric value whose unit was not normalised (value_norm empty), by variable and unit
  age_kind     radiocarbon_age holding something else: modelled or calibrated ages, OSL/TL/U-Th, ages in ka BP
  scale        a source whose median for a variable is 8x or more off the median of all other sources (powers of ten)
  isotopes     dD against d18O of the same sample far from the meteoric water line (|d-excess| > 40) or d18O below -60
  fractions    sand + silt + clay (+ gravel) of a sample summing far from 100 %
  carbon       TOC above total carbon; TN above TOC; C/N given vs TOC/TN recomputed
  ice          volumetric ice content against gravimetric water content x dry bulk density / 0.917
  density      dry bulk density with gravimetric water content physically incompatible with a saturated soil
  age_depth    radiocarbon ages that decrease with depth by more than 5,000 years within one profile (inversions)
  depth        samples of one profile sharing a depth with different values, or depths in cm loaded as m (> 200 m)
  duplicate    the same values (>= 4 per sample) loaded from two sources at sites less than 5 km apart, unlinked
Run (as a Slurm job): $PY hpc/audit/scan_anomalies.py  -> $DATA/audit/scan/{flags.csv, summary_check.csv, summary_source.csv}
"""
import csv
import math
import os
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OUT = DATA / "audit" / "scan"

# physical bounds of value_norm (inclusive); a value outside is flagged
BOUNDS = {
    "water_content_gravimetric_dry": (0, 3000), "water_content_gravimetric_wet": (0, 100), "water_content_volumetric": (0, 100),
    "water_content_unspecified": (0, 3000), "ice_content_volumetric": (0, 100), "ice_content_gravimetric": (0, 3000),
    "ice_content_unspecified": (0, 3000), "excess_ice_content": (0, 100), "visible_ice_content": (0, 100),
    "intrasedimentary_ice_content": (0, 100), "dry_bulk_density": (0.01, 2.8), "wet_bulk_density": (0.3, 3.0),
    "frozen_bulk_density": (0.3, 3.0), "bulk_density_unspecified": (0.01, 3.0), "specific_gravity": (1.0, 3.5),
    "grain_density": (1.0, 3.5), "porosity": (0, 100), "total_organic_carbon": (0, 60), "total_carbon": (0, 60),
    "total_nitrogen": (0, 5), "total_inorganic_carbon": (0, 13), "calcium_carbonate": (0, 100), "total_sulfur": (0, 30),
    "organic_matter_content": (0, 100), "loss_on_ignition": (0, 100), "sand_fraction": (0, 100), "silt_fraction": (0, 100),
    "clay_fraction": (0, 100), "gravel_fraction": (0, 100), "grain_size_class_fraction": (0, 100), "major_oxide_content": (0, 100),
    "ph_sediment": (2, 11), "ph_water": (2, 11), "d18o_water": (-60, 15), "d2h_water": (-450, 60), "d_excess": (-40, 50),
    "d13c_toc": (-40, -10), "d13c_doc": (-40, -10), "d13c_ch4": (-110, -20), "d15n_bulk": (-10, 25),
    "radiocarbon_age": (0, 60000), "calibrated_age": (-80, 60000), "cn_ratio_atomic": (1, 200), "toc_tn_ratio_mass": (1, 200),
    "f14c": (0, 1.6), "f14c_toc": (0, 1.6), "delta14c_om": (-1000, 600), "liquid_limit": (0, 500), "plastic_limit": (0, 300),
    "sample_temperature": (-40, 30), "salinity": (0, 300), "hg_total": (0, 5000), "grain_size_mean": (0.1, 64000),
    "soc_density": (0, 0.3), "electrical_conductivity_water": (0, 300000),
}
NONNEG = {k for k, (lo, _) in BOUNDS.items() if lo >= 0}
SENTINELS = {-99.0, -999.0, -9999.0, -99.99, 999.0, 9999.0, 99999.0, -1.0}
SCALE_MIN_SOURCES = 4
FIELDS = ["check", "severity", "source_id", "scope", "variable", "value_as_given", "unit_as_given", "value_norm",
          "locator", "sample_id", "sf_id", "measurement_id", "detail"]


def load_scope():
    p = ROOT / "hpc" / "out" / "scope_sources.csv"
    if not p.exists():
        return {}
    return {r["source_id"]: r["scope"] for r in csv.DictReader(open(p, encoding="utf-8"))}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    scope = load_scope()
    out = open(OUT / "flags.csv", "w", newline="", encoding="utf-8")
    w = csv.DictWriter(out, fieldnames=FIELDS)
    w.writeheader()
    n_check = defaultdict(int)
    by_source = defaultdict(lambda: defaultdict(int))

    def flag(check, sev, row, detail=""):
        src = row.get("source_id", "")
        rec = {k: row.get(k, "") for k in FIELDS}
        rec.update(check=check, severity=sev, scope=scope.get(src, "?"), detail=detail)
        w.writerow(rec)
        n_check[(check, sev)] += 1
        by_source[src][check] += 1

    cols = ["measurement_id", "sample_id", "sf_id", "variable_code", "value_as_given", "unit_as_given", "value_num",
            "value_norm", "unit_norm", "normalisation", "source_id", "source_locator", "variable_as_given"]
    q = (f"SELECT {', '.join(cols)} FROM measurement WHERE aggregate_id IS NULL")
    per_sample = defaultdict(dict)        # sample_id -> {variable: value_norm} (first value)
    per_src_var = defaultdict(list)       # (source, variable) -> values
    unnorm = defaultdict(int)
    print("pass 1: measurements", flush=True)
    for t in c.execute(q):
        r = dict(zip(cols, t))
        r["variable"], r["locator"], v = r["variable_code"], r["source_locator"], r["value_norm"]
        var, vn, num = r["variable"], r["value_norm"], r["value_num"]
        if num is not None and vn is None and var not in ("lab_code", "dated_material"):
            unnorm[(var, r["unit_as_given"], r["source_id"])] += 1
        if num is not None and float(num) in SENTINELS and (var in NONNEG or abs(num) >= 99):
            flag("sentinel", "high", r, f"value {num} looks like a missing-value code")
            continue
        if var == "radiocarbon_age":
            vg = (r["variable_as_given"] or "").lower()
            if any(k in vg for k in ("osl", "irsl", " tl", "luminescence", "u/th", "230th", "ar/ar", "esr", "model", "calibrated",
                                     "cal ", "interpolated", "age model")):
                flag("age_kind", "high", r, f"variable as given: {r['variable_as_given']}")
            elif (r["unit_as_given"] or "").lower() in ("ka bp", "ka", "kyr", "kyr bp") and "dated" not in vg:
                flag("age_kind", "high", r, f"age in {r['unit_as_given']} not described as dated: {r['variable_as_given']}")
        if vn is None:
            continue
        b = BOUNDS.get(var)
        if b and not (b[0] <= vn <= b[1]):
            flag("range", "high", r, f"{vn:g} outside [{b[0]}, {b[1]}] {r['unit_norm']}")
        if r["sample_id"]:
            per_sample[r["sample_id"]].setdefault(var, (vn, r))
        per_src_var[(r["source_id"], var)].append(vn)

    print("unnormalised", flush=True)
    for (var, unit, src), n in sorted(unnorm.items(), key=lambda x: -x[1]):
        flag("unnormalised", "medium", {"variable": var, "unit_as_given": unit, "source_id": src}, f"{n} values")

    print("scale", flush=True)
    by_var = defaultdict(dict)
    for (src, var), vals in per_src_var.items():
        pos = [x for x in vals if x > 0]
        if len(pos) >= 3:
            by_var[var][src] = statistics.median(pos)
    for var, meds in by_var.items():
        if len(meds) < SCALE_MIN_SOURCES or var.startswith(("d18o", "d2h", "d13c", "d15n", "delta14c", "d_excess")):
            continue
        for src, m in meds.items():
            others = [x for s, x in meds.items() if s != src]
            ref = statistics.median(others)
            if ref <= 0 or m <= 0:
                continue
            ratio = m / ref
            if ratio >= 8 or ratio <= 1 / 8:
                flag("scale", "high", {"variable": var, "source_id": src},
                     f"median {m:.4g} vs {ref:.4g} in {len(others)} other sources (x{ratio:.3g}, 10^{math.log10(ratio):.1f})")

    print("per-sample checks", flush=True)
    for sid, d in per_sample.items():
        g = lambda k: d[k][0] if k in d else None
        row = lambda k: d[k][1]
        o18, h2 = g("d18o_water"), g("d2h_water")
        if o18 is not None and h2 is not None:
            dex = h2 - 8 * o18
            if abs(dex) > 40:
                flag("isotopes", "high", row("d18o_water"), f"dD {h2:g} vs d18O {o18:g}: d-excess {dex:.1f}")
        elif o18 is not None and o18 < -60:
            flag("isotopes", "high", row("d18o_water"), f"d18O {o18:g} < -60 (a dD value?)")
        fr = [g(k) for k in ("sand_fraction", "silt_fraction", "clay_fraction")]
        if all(x is not None for x in fr):
            s = sum(fr) + (g("gravel_fraction") or 0)
            if not (80 <= s <= 120) and not (80 <= sum(fr) <= 120):
                flag("fractions", "medium", row("sand_fraction"), f"sand+silt+clay(+gravel) = {s:.1f}")
        toc, tc, tn = g("total_organic_carbon"), g("total_carbon"), g("total_nitrogen")
        if toc is not None and tc is not None and toc > tc * 1.15 + 0.3:
            flag("carbon", "medium", row("total_organic_carbon"), f"TOC {toc:g} > TC {tc:g}")
        if toc is not None and tn is not None and tn > toc + 0.2 and tn > 0.3:
            flag("carbon", "medium", row("total_nitrogen"), f"TN {tn:g} > TOC {toc:g}")
        cn = g("toc_tn_ratio_mass")
        if cn is not None and toc and tn and tn > 0.02 and toc > 0.2:
            calc = toc / tn
            if not (0.6 <= cn / calc <= 1.7):
                flag("carbon", "medium", row("toc_tn_ratio_mass"), f"TOC/TN given {cn:g}, computed {calc:.3g}")
        wv, ivol, rho = g("water_content_gravimetric_dry"), g("ice_content_volumetric"), g("dry_bulk_density")
        if wv is not None and ivol is not None and rho is not None and wv > 5:
            calc = wv * rho / 0.917
            if calc > 0 and not (0.5 <= ivol / calc <= 2.0):
                flag("ice", "medium", row("ice_content_volumetric"),
                     f"vol. ice {ivol:g} vs w x rho_d / 0.917 = {calc:.1f} (w {wv:g}, rho_d {rho:g})")
        if wv is not None and rho is not None and wv > 0:
            # a saturated soil cannot hold more water than its pores: rho_d <= 1 / (1/2.65 + w/100) (ice-filled, x 1.09)
            rho_max = 1 / (1 / 2.65 + wv / 100 / 1.09)
            if rho > rho_max * 1.25 and rho > 0.2:
                flag("density", "medium", row("dry_bulk_density"),
                     f"rho_d {rho:g} with w {wv:g} % exceeds the saturated maximum {rho_max:.2f}")

    print("depth and ages", flush=True)
    # depth in metres from the position table itself (v_sample_position reads cm as m: registered separately)
    depth = dict(c.execute("""SELECT sample_id, MIN(COALESCE(top, value, bottom) * CASE unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01
                              WHEN 'mm' THEN 0.001 END) FROM position WHERE axis = 'depth_below_surface' AND sample_id IS NOT NULL
                              AND unit IN ('m', 'cm', 'mm') GROUP BY sample_id"""))
    sf_of = dict(c.execute("SELECT sample_id, sf_id FROM sample"))
    deep = [(s, d) for s, d in depth.items() if d > 200]
    src_of_sample = dict(c.execute("SELECT sample_id, MIN(source_id) FROM measurement WHERE sample_id IS NOT NULL GROUP BY 1"))
    for s, d in deep:
        flag("depth", "medium", {"sample_id": s, "sf_id": sf_of.get(s), "source_id": src_of_sample.get(s, "")},
             f"depth {d:g} m (cm loaded as m?)")
    ages = defaultdict(list)
    for sid, d in per_sample.items():
        if "radiocarbon_age" in d and sid in depth:
            ages[sf_of.get(sid)].append((depth[sid], d["radiocarbon_age"][0], d["radiocarbon_age"][1]))
    for sf, lst in ages.items():
        lst.sort(key=lambda x: x[0])
        for (d1, a1, _), (d2, a2, r2) in zip(lst, lst[1:]):
            if d2 > d1 and a1 - a2 > 5000 and a1 > 0:
                flag("age_depth", "low", r2, f"{a1:g} yr at {d1:g} m above {a2:g} yr at {d2:g} m")

    print("duplicates", flush=True)
    site_of_sf = dict(c.execute("SELECT sf_id, site_id FROM sampling_feature"))
    ll = {s: (la, lo) for s, la, lo in c.execute("SELECT site_id, lat, lon FROM site WHERE lat IS NOT NULL")}
    linked = set()
    try:
        for a, b in c.execute("SELECT a_id, b_id FROM identity_assertion"):
            linked.add((a, b)); linked.add((b, a))
    except sqlite3.Error:
        pass
    finger = defaultdict(list)
    for sid, d in per_sample.items():
        vals = tuple(sorted((k, round(v[0], 3)) for k, v in d.items() if v[0] not in (0,)))
        if len(vals) >= 4:
            finger[vals].append(sid)
    for vals, sids in finger.items():
        if len(sids) < 2:
            continue
        srcs = {sid: per_sample[sid][vals[0][0]][1]["source_id"] for sid in sids}
        if len(set(srcs.values())) < 2:
            continue
        a = sids[0]
        for b in sids[1:]:
            if srcs[a] == srcs[b] or (a, b) in linked:
                continue
            pa, pb = ll.get(site_of_sf.get(sf_of.get(a))), ll.get(site_of_sf.get(sf_of.get(b)))
            if pa and pb and abs(pa[0] - pb[0]) < 0.05 and abs(pa[1] - pb[1]) < 0.15:
                flag("duplicate", "medium", per_sample[b][vals[0][0]][1],
                     f"same {len(vals)} values as sample {a} of {srcs[a]}")

    out.close()
    with open(OUT / "summary_check.csv", "w", newline="", encoding="utf-8") as fh:
        ww = csv.writer(fh)
        ww.writerow(["check", "severity", "n"])
        for (ck, sev), n in sorted(n_check.items(), key=lambda x: -x[1]):
            ww.writerow([ck, sev, n])
    checks = sorted({ck for ck, _ in n_check})
    with open(OUT / "summary_source.csv", "w", newline="", encoding="utf-8") as fh:
        ww = csv.writer(fh)
        ww.writerow(["source_id", "scope", "total"] + checks)
        for src, d in sorted(by_source.items(), key=lambda x: -sum(x[1].values())):
            ww.writerow([src, scope.get(src, "?"), sum(d.values())] + [d.get(ck, 0) for ck in checks])
    for (ck, sev), n in sorted(n_check.items(), key=lambda x: -x[1]):
        print(f"{ck:13s} {sev:7s} {n}")
    print("sources flagged", len(by_source))


if __name__ == "__main__":
    main()
