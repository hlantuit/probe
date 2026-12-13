"""Manuscript figures, step 1b (Albedo, psdb env): the records behind Figures 1, 4, 6, 8 and 9, in the permafrost scope of
export_bundle.py (same scope rule, same output folder $DATA/figures/bundle).

  site_families.csv  site_id + number of sample-level values per variable family (vocab_term.family)
  sources.csv        in-scope sources: type, year, compilation flag, samples, values, sites
  sample_depth.csv   one row per sample with a depth: site, top and bottom (m), the families measured on it
  isotopes.csv       one row per sample with d18O and/or d2H of water or ice: ice form and genesis, material, depth
  carbon.csv         one row per sample with total organic carbon: TOC (%), dry bulk density (g cm-3), top and bottom (m),
                     deposit genesis, material
Run: $PY hpc/figures/export_bundle2.py
"""
import csv
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_bundle import DATA, OUT, PSDB, scope, unit_out   # noqa: E402

DEPTH = "CASE unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 END"
ISO = ("d18o_water", "d2h_water")
CARBON = ("total_organic_carbon", "dry_bulk_density")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    src_ok, site_out = scope()
    sf_out, smp_out = unit_out()
    c = sqlite3.connect(f"file:{PSDB / 'db/psdb.gpkg'}?mode=ro", uri=True)
    fam = dict(c.execute("SELECT code, family FROM vocab_term WHERE slot = 'variable'"))
    for t, key in (("t_s", "sample_id"), ("t_i", "interval_id")):
        c.execute(f"""CREATE TEMP TABLE {t} AS SELECT {key} AS k, MIN(COALESCE(top, value) * {DEPTH}) AS top_m,
                      MAX(COALESCE(bottom, top, value) * {DEPTH}) AS bot_m FROM position
                      WHERE axis = 'depth_below_surface' AND {key} IS NOT NULL AND unit IN ('m','cm','mm') GROUP BY {key}""")
        c.execute(f"CREATE INDEX {t}_k ON {t}(k)")
    cur = c.execute("""
        SELECT m.sample_id, sf.site_id, m.variable_code, m.value_norm, m.unit_norm, m.source_id,
               COALESCE(ts.top_m, ti.top_m), COALESCE(ts.bot_m, ti.bot_m),
               s.material_type_code, s.material_as_given, COALESCE(s.ice_form_code, i.ice_form_code),
               COALESCE(s.ice_genesis_code, i.ice_genesis_code), s.ice_type_as_given,
               COALESCE(s.deposit_genesis_code, i.deposit_genesis_code), i.frozen_state,
               COALESCE(s.collection_date, sf.date_start), sf.sf_id
        FROM measurement m
        LEFT JOIN sample s ON s.sample_id = m.sample_id
        LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)
        LEFT JOIN sampling_feature sf ON sf.sf_id = COALESCE(s.sf_id, i.sf_id, m.sf_id)
        LEFT JOIN t_s ts ON ts.k = m.sample_id
        LEFT JOIN t_i ti ON ti.k = COALESCE(m.interval_id, s.interval_id)
        WHERE m.aggregate_id IS NULL""")
    site_fam = defaultdict(Counter)
    src_n = defaultdict(lambda: [set(), 0, set()])          # samples, values, sites
    smp = {}
    iso, carb = defaultdict(dict), defaultdict(dict)
    n = 0
    for (sid, site, var, val, unit, src, top, bot, mat, mat_given, form, gen, ice_given, dep, frozen, date, sfid) in cur:
        if src not in src_ok or not site or site in site_out or sfid in sf_out or sid in smp_out:
            continue
        f = fam.get(var, "unmapped")
        if f == "meta":
            continue
        n += 1
        site_fam[site][f] += 1
        s = src_n[src]
        if sid:
            s[0].add(sid)
        s[1] += 1
        s[2].add(site)
        if sid:
            r = smp.setdefault(sid, {"site_id": site, "top_m": top, "bot_m": bot, "families": set(), "material": mat,
                                     "material_as_given": mat_given, "ice_form": form, "ice_genesis": gen,
                                     "ice_type_as_given": ice_given, "deposit_genesis": dep, "frozen_state": frozen,
                                     "date": date, "source_id": src})
            r["families"].add(f)
            if var in ISO and val is not None:
                iso[sid][var] = val
            if var in CARBON and val is not None:
                carb[sid][var] = val
    print(f"{n} sample-level values in scope; {len(smp)} samples; {len(site_fam)} sites")

    fams = sorted({f for cnt in site_fam.values() for f in cnt})
    with open(OUT / "site_families.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["site_id"] + fams)
        for site, cnt in site_fam.items():
            w.writerow([site] + [cnt.get(f, 0) for f in fams])

    meta = {r[0]: r[1:] for r in c.execute("SELECT source_id, source_type, year, is_compilation, doi, citation FROM source")}
    with open(OUT / "sources.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["source_id", "source_type", "year", "is_compilation", "doi", "n_samples", "n_values", "n_sites", "citation"])
        for src, (ss, nv, st) in src_n.items():
            t, y, comp, doi, cit = meta.get(src, ("", "", "", "", ""))
            w.writerow([src, t, y, comp, doi, len(ss), nv, len(st), (cit or "")[:200]])
    print(f"sources.csv: {len(src_n)} sources")

    with open(OUT / "sample_depth.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["sample_id", "site_id", "top_m", "bot_m", "families", "frozen_state", "material"])
        k = 0
        for sid, r in smp.items():
            if r["top_m"] is None:
                continue
            w.writerow([sid, r["site_id"], r["top_m"], r["bot_m"], ";".join(sorted(r["families"])), r["frozen_state"] or "",
                        r["material"] or ""])
            k += 1
    print(f"sample_depth.csv: {k} samples with a depth")

    # every sample: the year it was collected (sample collection date, else the start of its borehole or pit) and its source
    import re
    yr = re.compile(r"(1[89]\d\d|20[0-2]\d)")
    with open(OUT / "sample_info.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["sample_id", "site_id", "year", "source_id", "top_m"])
        k = 0
        for sid, r in smp.items():
            m = yr.search(str(r["date"] or ""))
            k += bool(m)
            w.writerow([sid, r["site_id"], m.group(1) if m else "", r["source_id"], r["top_m"] if r["top_m"] is not None else ""])
    print(f"sample_info.csv: {len(smp)} samples, {k} with a collection year")

    cols = ["sample_id", "site_id", "top_m", "bot_m", "material", "material_as_given", "ice_form", "ice_genesis",
            "ice_type_as_given", "deposit_genesis", "frozen_state"]
    for name, rows, vs in (("isotopes", iso, ISO), ("carbon", carb, CARBON)):
        with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(cols + list(vs))
            k = 0
            for sid, v in rows.items():
                if name == "carbon" and "total_organic_carbon" not in v:
                    continue
                r = smp[sid]
                w.writerow([sid] + [r[x] if r[x] is not None else "" for x in cols[1:]] + [v.get(x, "") for x in vs])
                k += 1
        print(f"{name}.csv: {k} samples")
    # row counts of every table (all records, before the scope check), for Figure 2 and the paper
    import json
    tabs = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'gpkg%' "
                                     "AND name NOT LIKE 'rtree%' AND name NOT LIKE 'sqlite%'")]
    json.dump({t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tabs},
              open(OUT / "table_counts.json", "w"), indent=1)
    print("ice forms on isotope samples:", Counter(smp[s]["ice_form"] for s in iso).most_common(12))
    print("deposit genesis on carbon samples:", Counter(smp[s]["deposit_genesis"] for s in carb).most_common(12))


if __name__ == "__main__":
    main()
