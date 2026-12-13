"""Database-wide sweeps for the error patterns of verification round 5 (2026-10-27), so that each pattern is sized over the whole
database instead of found one packet at a time. Read-only; one CSV per check in $DATA/audit/sweeps/ and a summary on stdout.
  S1 PANGAEA columns with values in data.tab that no measurement was loaded from (Ba2+, Sr2+, F-, TP, Clay, HgT, d13C, ...)
  S2 sampling features whose stored point is farther from the source's own coordinates (coords_as_given) than their radius
  S3 PANGAEA samples whose stored depth differs from the 'Depth=' of their own occurrence locator
  S4 samples holding two different values of one column of one source (rows merged into one sample)
  S5 literature: ice abs./ice grav. left unspecified or unparsed (decimal comma); '±' values with no unit; calibrated_age holding a '±'
  S6 literature: one label shared by many samples of one source page (label taken from a site or unit column)
  S7 material: MAT_SED with organic carbon >= 12 % (or organic matter >= 20 %); MAT_ORG with organic carbon < 3 %
  S8 GSC OF 4924 ground_ice.txt PER_ICE / EXCESS_MC values against stored visible / excess ice
  S9 borehole-rule candidates the rule misses: Yukon / OF 4924 holes still in scope whose log names seasonal frost ending, seepage,
     wet ground or a monitoring well, or 'Material Not Frozen' below 2 m, with no frozen record below
Run on Albedo (psdb env): python hpc/audit/sweeps_r5.py
"""
import csv
import math
import os
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OUT = DATA / "audit" / "sweeps"
STRUCT = re.compile(r"^(event|latitude|longitude|date/time|depth|elevation|height|sample|comment|label|core|site|station|lab no|"
                    r"profile|horizon|layer|reference|description|lithology|sediment|samp|id\b|area|location|unit|position|ind no|"
                    r"method|treat|species|taxon|run)", re.I)


def write(name, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    if not rows:
        (OUT / f"{name}.csv").write_text("")
        return
    with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(rows)


def km(a, b, c, d):
    p = math.radians
    x = (p(d) - p(b)) * math.cos(p((a + c) / 2))
    return 6371 * math.hypot(p(c) - p(a), x)


def main():
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sources.csv", encoding="utf-8"))}
    inscope = {s for s, v in scope.items() if v == "permafrost_or_active_layer"}
    def colname(x):
        """the parameter name without its trailing unit, abbreviation and comment ('[SO4]2- [mg/l]' -> '[SO4]2-'): a name that starts
        with a bracket is kept (R5: the first version split at the first bracket and missed every bracket-notation ion)"""
        x = x.strip()
        while True:
            y = re.sub(r"\s*(\[[^\]]*\]|\([^()]*\)|\{[^{}]*\})\s*$", "", x)
            if y == x or not y:
                return x
            x = y

    print("== S1 PANGAEA columns with values that were never loaded")
    loaded, raw_vag = defaultdict(set), defaultdict(set)
    for src, vag in c.execute("SELECT DISTINCT source_id, variable_as_given FROM measurement WHERE source_id LIKE 'src:pangaea:%'"):
        v = (vag or "").lower()
        raw_vag[src].add(vag or "")
        loaded[src].add(colname(v))
        loaded[src].update(x.strip() for x in re.findall(r"\(([^()]*)\)", v))      # the abbreviation, as data.tab heads its column
    miss, rows = Counter(), []
    for src in sorted(s for s in inscope if s.startswith("src:pangaea:") and s in loaded):
        f = ROOT / "harvest_databases" / "raw" / "pangaea" / src.split(":")[-1] / "data.tab"
        if not f.exists():
            continue
        t = f.read_text(encoding="utf-8", errors="replace").split("*/", 1)
        if len(t) < 2:
            continue
        lines = t[1].strip("\n").split("\n")
        cols = lines[0].split("\t")
        filled = Counter()
        for ln in lines[1:400]:
            for i, v in enumerate(ln.split("\t")):
                if i < len(cols) and v.strip() and re.match(r"^[<>~]?-?\d", v.strip()):
                    filled[i] += 1
        for i, col in enumerate(cols):
            name = colname(col)
            if filled[i] and not STRUCT.match(name) and name.lower() not in loaded[src] and col.strip().lower() not in {x.lower() for x in raw_vag[src]}:
                miss[name] += 1
                rows.append({"source_id": src, "column": col, "rows_with_values": filled[i]})
    write("S1_pangaea_columns_not_loaded", rows)
    print(f"  {len(rows)} columns in {len({r['source_id'] for r in rows})} datasets; most frequent:", ", ".join(f"{k} {v}" for k, v in miss.most_common(25)))

    print("== S2 stored point far from the source's own coordinates")
    rows = []
    for sf, src, lat, lon, rad, cag in c.execute("""SELECT f.sf_id, o.source_id, f.lat, f.lon, f.location_uncertainty_m, f.coords_as_given
                                                   FROM sampling_feature f JOIN occurrence o ON o.entity_id = f.sf_id
                                                   WHERE f.coords_as_given IS NOT NULL AND f.lat IS NOT NULL"""):
        nums = [float(x) for x in re.findall(r"-?\d+\.\d{2,}", (cag or "").replace(",", "."))]
        if len(nums) != 2 or src not in inscope or not (-90 <= nums[0] <= 90):
            continue
        d = km(lat, lon, nums[0], nums[1])
        if d * 1000 > max(rad or 0, 1000) * 1.5:
            rows.append({"sf_id": sf, "source_id": src, "lat": lat, "lon": lon, "coords_as_given": cag, "km": round(d, 1), "radius_m": rad})
    write("S2_point_vs_coords_as_given", rows)
    print(f"  {len(rows)} features in {len({r['source_id'] for r in rows})} sources; by source:",
          ", ".join(f"{k} {v}" for k, v in Counter(r["source_id"] for r in rows).most_common(12)))

    print("== S3 PANGAEA depth against the occurrence locator")
    rows = []
    for smp, src, loc, dm in c.execute("""SELECT o.entity_id, o.source_id, o.source_locator, v.depth_m FROM occurrence o
                                         JOIN v_sample_position v ON v.sample_id = o.entity_id
                                         WHERE o.entity_kind = 'sample' AND o.source_id LIKE 'src:pangaea:%' AND o.source_locator LIKE '%Depth=%'"""):
        m = re.search(r"Depth=(-?\d+\.?\d*)", loc or "")
        if m and dm is not None and src in inscope:
            x = float(m.group(1))
            if abs(dm - x) > max(0.02, 0.05 * abs(x)):
                rows.append({"sample_id": smp, "source_id": src, "locator_depth": x, "stored_depth_m": round(dm, 4),
                             "ratio": round(dm / x, 3) if x else ""})
    write("S3_depth_vs_locator", rows)
    print(f"  {len(rows)} samples in {len({r['source_id'] for r in rows})} sources; ratios:",
          ", ".join(f"{k} {v}" for k, v in Counter(str(r["ratio"]) for r in rows).most_common(8)))

    print("== S4 one column of one source with two different values on one sample")
    rows, by = [], Counter()
    for smp, src, vag, n in c.execute("""SELECT sample_id, source_id, variable_as_given, count(DISTINCT value_as_given) FROM measurement
                                        WHERE sample_id IS NOT NULL AND aggregate_id IS NULL AND coalesce(statistic, 'value') = 'value'
                                        GROUP BY 1, 2, 3 HAVING count(DISTINCT value_as_given) > 1"""):
        if src in inscope:
            by[src] += 1
            rows.append({"sample_id": smp, "source_id": src, "variable_as_given": vag, "distinct_values": n})
    write("S4_merged_rows", rows)
    print(f"  {len(rows)} sample-columns in {len(by)} sources; top:", ", ".join(f"{k} {v}" for k, v in by.most_common(12)))

    print("== S5 literature ice basis, '±' units, calibrated_age holding a '±'")
    q = lambda s: c.execute(s).fetchall()
    ice = q("""SELECT source_id, count(*), sum(value_norm IS NULL) FROM measurement WHERE source_id NOT LIKE 'src:pangaea:%'
               AND variable_code = 'ice_content_unspecified' AND (lower(variable_as_given) LIKE 'ice abs%' OR lower(variable_as_given) LIKE 'ice grav%'
               OR lower(variable_as_given) LIKE 'absolute ice%') GROUP BY 1 ORDER BY 2 DESC""")
    pm = q("""SELECT source_id, count(*) FROM measurement WHERE variable_as_given LIKE '%±%' AND (unit_norm = 'dimensionless' OR unit_norm IS NULL)
              AND variable_code LIKE '%error%' GROUP BY 1 ORDER BY 2 DESC""")
    cal = q("""SELECT source_id, count(*) FROM measurement WHERE variable_code = 'calibrated_age' AND unit_as_given = '±'
              AND coalesce(statistic, 'value') = 'value' GROUP BY 1 ORDER BY 2 DESC""")
    write("S5_lit_ice_unspecified", [{"source_id": a, "n": b, "value_norm_empty": d} for a, b, d in ice])
    write("S5_pm_no_unit", [{"source_id": a, "n": b} for a, b in pm])
    write("S5_calibrated_age_is_pm", [{"source_id": a, "n": b} for a, b in cal])
    print(f"  ice abs/grav unspecified: {sum(r[1] for r in ice)} values in {len(ice)} sources ({sum(r[2] for r in ice)} without value_norm)")
    print(f"  '±' errors without a unit: {sum(r[1] for r in pm)} in {len(pm)} sources; calibrated_age holding a '±': {sum(r[1] for r in cal)} in {len(cal)} sources")

    print("== S6 literature labels shared by many samples of one page")
    rows = []
    for src, page, lab, n in c.execute("""SELECT o.source_id, substr(o.source_locator, 1, instr(o.source_locator || ' ', ' ') - 1), s.label,
                                          count(DISTINCT s.sample_id) FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id
                                          WHERE o.entity_kind = 'sample' AND o.source_id LIKE 'src:doc:%' OR (o.entity_kind = 'sample' AND o.source_id LIKE 'src:doi:%')
                                          GROUP BY 1, 2, 3 HAVING count(DISTINCT s.sample_id) >= 3"""):
        if src in inscope and lab:
            rows.append({"source_id": src, "page": page, "label": lab, "samples": n})
    write("S6_lit_shared_labels", rows)
    print(f"  {len(rows)} labels in {len({r['source_id'] for r in rows})} sources, {sum(r['samples'] for r in rows)} samples; top:",
          ", ".join(f"{r['label']}x{r['samples']}" for r in sorted(rows, key=lambda r: -r["samples"])[:10]))

    print("== S7 material against organic carbon")
    rows = []
    for smp, src, mat, var, v in c.execute("""SELECT s.sample_id, m.source_id, s.material_type_code, m.variable_code, m.value_norm
                                             FROM sample s JOIN measurement m ON m.sample_id = s.sample_id
                                             WHERE m.unit_norm = 'percent' AND m.variable_code IN ('total_organic_carbon', 'organic_carbon_from_loi',
                                             'organic_matter_content', 'loss_on_ignition') AND s.material_type_code IN ('MAT_SED', 'MAT_ORG')"""):
        if src not in inscope or v is None:
            continue
        oc = v if var in ("total_organic_carbon", "organic_carbon_from_loi") else v / 2
        if (mat == "MAT_SED" and oc >= 12) or (mat == "MAT_ORG" and oc < 3):
            rows.append({"sample_id": smp, "source_id": src, "material": mat, "variable": var, "value_pct": v})
    seen = {}
    for r in rows:
        seen.setdefault(r["sample_id"], r)
    rows = list(seen.values())
    write("S7_material_vs_carbon", rows)
    cnt = Counter((r["material"], r["source_id"]) for r in rows)
    print(f"  MAT_SED with OC >= 12 %: {sum(1 for r in rows if r['material'] == 'MAT_SED')} samples; MAT_ORG with OC < 3 %: "
          f"{sum(1 for r in rows if r['material'] == 'MAT_ORG')}; top:", ", ".join(f"{m}:{s} {n}" for (m, s), n in cnt.most_common(10)))

    print("== S8 OF 4924 ground_ice.txt ice values")
    gi = DATA / "raw" / "gsc" / "of4924" / "of_4924" / "Mackenzie Valley Database and maps" / "txt files" / "ground_ice.txt"
    n_per = n_exc = 0
    if gi.exists():
        rd = csv.DictReader(open(gi, encoding="latin-1"), delimiter="\t")
        for r in rd:
            n_per += bool((r.get("PER_ICE") or "").strip() not in ("", "0"))
            n_exc += bool((r.get("EXCESS_MC") or "").strip() not in ("", "0"))
    stored = dict(c.execute("""SELECT variable_code, count(*) FROM measurement WHERE source_id = 'src:gsc:of4924'
                               AND variable_code IN ('visible_ice_content', 'excess_ice_content') GROUP BY 1"""))
    print(f"  ground_ice.txt: PER_ICE in {n_per} records, EXCESS_MC in {n_exc}; stored: {stored}")

    print("== S9 borehole-rule candidates")
    out_sf = {r["sf_id"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sampling_features.csv", encoding="utf-8"))
              if r["scope"] != "permafrost_or_active_layer"}
    pat = re.compile(r"seasonal frost ends|frost ends at|seep|seepage|monitoring well|\bwet\b|flowing into", re.I)
    dep = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'ft' THEN 0.3048 ELSE 1.0 END"
    st = defaultdict(lambda: {"text": set(), "frozen_low": 0.0, "nf_low": 0.0, "log": 0.0})
    for sf, fs, lab, desc, note, top, bot in c.execute(f"""SELECT i.sf_id, i.frozen_state, i.label_as_given, i.description_as_given, i.note,
                MIN(COALESCE(p.top, p.value) * {dep}), MAX(COALESCE(p.bottom, p.value) * {dep}) FROM interval i
                LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
                WHERE i.source_id IN ('src:yukon:permafrost-geotech', 'src:gsc:of4924') GROUP BY i.interval_id"""):
        if sf in out_sf:
            continue
        s = st[sf]
        low = max(x for x in (top, bot, 0.0) if x is not None)
        s["log"] = max(s["log"], low)
        t = " ".join(x or "" for x in (lab, desc, note))
        for m in pat.finditer(t):
            s["text"].add(m.group(0).lower())
        if fs in ("frozen", "partially_frozen"):
            s["frozen_low"] = max(s["frozen_low"], low)
        if "material not frozen" in t.lower() or fs == "unfrozen":
            s["nf_low"] = max(s["nf_low"], low)
    rows = [{"sf_id": sf, "text": "; ".join(sorted(s["text"])), "frozen_to_m": round(s["frozen_low"], 2), "unfrozen_to_m": round(s["nf_low"], 2),
             "log_m": round(s["log"], 2)} for sf, s in st.items()
            if (s["text"] and s["log"] >= 3 and s["frozen_low"] < 1.0) or (s["nf_low"] >= 2 and s["nf_low"] > s["frozen_low"])]
    write("S9_borehole_candidates", rows)
    print(f"  {len(rows)} holes still in scope; with text: {sum(1 for r in rows if r['text'])}, with 'not frozen' below 2 m and nothing frozen deeper: "
          f"{sum(1 for r in rows if r['unfrozen_to_m'] >= 2 and r['unfrozen_to_m'] > r['frozen_to_m'])}")


if __name__ == "__main__":
    main()
