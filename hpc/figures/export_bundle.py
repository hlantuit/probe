"""Manuscript figures, step 1 (Albedo): export the database records the figures draw on, in the permafrost scope, as small CSVs.

Scope (the same as the headline counts): sources classed permafrost_or_active_layer (hpc/out/scope_sources.csv) and sites inside the
Obu et al. (2019) extent or at sea (hpc/out/site_obu_extent.csv: in_extent == 1 or at_sea == 1).

Writes to $DATA/figures/bundle/:
  sites.csv     every in-scope site with lat, lon, country, region, n_samples, n_sources
  meas.csv      sample-level values of the figure variables (radiocarbon ages, ice and water contents), with the shallowest
                depth of the sample or interval (m), material, censoring and source
  radiocarbon.csv  meas.csv rows of radiocarbon_age with the age normalised to 14C yr BP (age_bp, age_bp_sd; unit rule in UNIT_BP)
Run: $PY hpc/figures/export_bundle.py
"""
import csv
import os
import re
import sqlite3
from collections import Counter
from pathlib import Path

PSDB = Path(os.environ.get("PSDB", "/path/to/psdb"))
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
OUT = DATA / "figures" / "bundle"
VARS = ("radiocarbon_age", "ice_content_gravimetric", "ice_content_volumetric", "ice_content_unspecified", "excess_ice_content",
        "visible_ice_content", "volumetric_ice_content", "gravimetric_ice_content", "visible_ice_volume_fraction",
        "water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_unspecified",
        "gravimetric_water_content_dry_basis", "gravimetric_water_content_wet_basis", "volumetric_water_content",
        "toc_mass_fraction", "organic_carbon_mass_fraction")
# unit as given (lower case, stripped) -> factor to years BP. Units with no 'BP' are radiocarbon ages as given by the source
# (column headed 14C age); calendar or calibrated ages are not in radiocarbon_age.
UNIT_BP = {"ka": 1000.0, "ka bp": 1000.0, "kyr bp": 1000.0, "kyr": 1000.0, "ky bp": 1000.0, "14c ka bp": 1000.0,
           "yr": 1.0, "yr bp": 1.0, "bp": 1.0, "a bp": 1.0, "a": 1.0, "14c yr bp": 1.0, "14c yrs bp": 1.0, "yrs. bp": 1.0,
           "yrs bp": 1.0, "years bp": 1.0, "14c a bp": 1.0, "uncal yr bp": 1.0, "yr_bp": 1.0, "yrbp": 1.0}

MAX_14C = 55000.0
IS_14C = re.compile(r"14\s*C|radiocarbon|\bAMS\b|\bLSC\b|conventional", re.I)
NOT_14C = re.compile(r"lumin|\bOSL\b|\bIRSL\b|IR-?OSL|\bTL\b|\bESR\b|U\s*/\s*Th|Th\s*/\s*U|230\s*Th|\bU-Th\b|36\s*Cl|10\s*Be|"
                     r"26\s*Al|tephra|varve|calibrated|\bcal\b", re.I)
NUM = r"\d{1,3}(?:[ ,]\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?"


def number(t):
    t = t.strip()
    if re.fullmatch(r"\d{1,3}(?:[ ,]\d{3})+(?:\.\d+)?", t):
        return float(t.replace(",", "").replace(" ", ""))
    return float(t.replace(",", "."))


def parse_age(text):
    """'41970 ± 350' -> ('none', 41970, 350); '>45,000' -> ('gt', 45000, None); '#0.000' (modern) -> ('none', 0, None)."""
    t = text.strip().replace("−", "-").replace("+/-", "±").replace("+-", "±")
    m = re.match(rf"^\s*([<>≥≤#~]?)\s*(-?(?:{NUM}))\s*(?:±\s*({NUM}))?", t)
    if not m:
        return None
    cens = {">": "gt", "≥": "gt", "<": "lt", "≤": "lt"}.get(m.group(1), "none")
    return cens, number(m.group(2)), (number(m.group(3)) if m.group(3) else None)


def scope():
    src = {r["source_id"] for r in csv.DictReader(open(PSDB / "hpc/out/scope_sources.csv", encoding="utf-8"))
           if r["scope"] == "permafrost_or_active_layer"}
    import importlib.util                     # the extent rule of the counts (dashboard/count_compilation.py), so figures and counts agree
    spec = importlib.util.spec_from_file_location("count_compilation", PSDB / "dashboard" / "count_compilation.py")
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    out = cc.read_outside_extent(PSDB / "hpc/out/site_obu_extent.csv", sqlite3.connect(f"file:{PSDB / 'db/psdb.gpkg'}?mode=ro", uri=True))
    return src, out


def unit_out():
    """Sampling features and samples out of the permafrost scope although their source is in it (the counts use the same files):
    hpc/out/scope_sampling_features.csv rows not classed permafrost, and hpc/out/scope_samples.csv (one row per sample taken out,
    e.g. reference water in a permafrost event; written by hpc/scope_check.py since 2026-10-16)."""
    sf_out, smp_out = set(), set()
    p = PSDB / "hpc/out/scope_sampling_features.csv"
    if p.exists():
        sf_out = {r["sf_id"] for r in csv.DictReader(open(p, encoding="utf-8")) if r["scope"] not in ("permafrost_or_active_layer", "unclear")}
    p = PSDB / "hpc/out/scope_samples.csv"
    if p.exists():
        smp_out = {r["sample_id"] for r in csv.DictReader(open(p, encoding="utf-8")) if r["scope"] != "permafrost_or_active_layer"}
    return sf_out, smp_out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    src_ok, site_out = scope()
    sf_out, smp_out = unit_out()
    c = sqlite3.connect(f"file:{PSDB / 'db/psdb.gpkg'}?mode=ro", uri=True)
    depth = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 END"
    c.execute(f"""CREATE TEMP TABLE t_sd AS SELECT sample_id, MIN(COALESCE(top, value) * {depth.replace('p.', '')}) AS d_m FROM position
                  WHERE axis = 'depth_below_surface' AND sample_id IS NOT NULL AND unit IN ('m','cm','mm') GROUP BY sample_id""")
    c.execute(f"""CREATE TEMP TABLE t_iv AS SELECT interval_id, MIN(COALESCE(top, value) * {depth.replace('p.', '')}) AS d_m FROM position
                  WHERE axis = 'depth_below_surface' AND interval_id IS NOT NULL AND unit IN ('m','cm','mm') GROUP BY interval_id""")
    c.execute("CREATE INDEX t_sd_i ON t_sd(sample_id)")
    c.execute("CREATE INDEX t_iv_i ON t_iv(interval_id)")
    ph = ",".join("?" * len(VARS))
    cur = c.execute(f"""
        SELECT m.measurement_id, sf.site_id, COALESCE(s.sf_id, i.sf_id, m.sf_id) AS sf_id, m.sample_id, m.variable_code,
               m.variable_as_given, m.value_num, m.value_low, m.value_high, m.censoring, m.unit_as_given, m.value_norm, m.unit_norm,
               m.uncertainty, m.uncertainty_kind, COALESCE(sd.d_m, iv.d_m) AS depth_m, s.material_type_code, s.material_as_given,
               m.lab_sample_code, m.source_id, m.value_as_given, m.method_id, i.frozen_state, s.ice_form_code,
               s.cryostructure_code, s.sample_kind
        FROM measurement m
        LEFT JOIN sample s ON s.sample_id = m.sample_id
        LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)
        LEFT JOIN sampling_feature sf ON sf.sf_id = COALESCE(s.sf_id, i.sf_id, m.sf_id)
        LEFT JOIN t_sd sd ON sd.sample_id = m.sample_id
        LEFT JOIN t_iv iv ON iv.interval_id = COALESCE(m.interval_id, s.interval_id)
        WHERE m.aggregate_id IS NULL AND m.variable_code IN ({ph})""", VARS)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    keep = [r for r in rows if r[1] and r[19] in src_ok and r[1] not in site_out and r[2] not in sf_out and r[3] not in smp_out]
    print(f"{len(rows)} values of the figure variables, {len(keep)} in scope")
    with open(OUT / "meas.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(keep)
    print(Counter(r[4] for r in keep).most_common())

    # radiocarbon ages in 14C yr BP, parsed from the verbatim value (the stored number misses '41970 ± 350' and reads the
    # thousands comma of '>45,000' as a decimal comma). PANGAEA's generic 'Age dated' column also carries luminescence and
    # other ages: dating_basis says which are 14C by their label, which are not, and which do not say (kept up to MAX_14C).
    ci = {k: n for n, k in enumerate(cols)}
    rc, units, skipped, basis_n = [], Counter(), Counter(), Counter()
    # many sources give the error as its own column, loaded as radiocarbon_age_error on the same sample
    err = {}
    for sid, val, unit in c.execute("""SELECT sample_id, value_num, unit_as_given FROM measurement
                                       WHERE variable_code = 'radiocarbon_age_error' AND aggregate_id IS NULL
                                       AND sample_id IS NOT NULL AND value_num IS NOT NULL"""):
        fe = UNIT_BP.get((unit or "").strip().lower(), 1.0 if not unit else None)
        if fe is not None:
            err[sid] = val * fe
    n_err = 0
    for r in keep:
        if r[ci["variable_code"]] != "radiocarbon_age":
            continue
        u = (r[ci["unit_as_given"]] or "").strip().lower()
        label = " ".join(str(r[ci[k]] or "") for k in ("variable_as_given", "method_id", "unit_as_given"))
        if NOT_14C.search(label):
            basis = "not_14c"
        elif IS_14C.search(label):
            basis = "14c"
        else:
            basis = "unstated"
        f = UNIT_BP.get(u)
        if f is None and not u:
            f = 1.0          # no unit: the literature tables head the column '14C age BP' or 'Radiocarbon age y BP'
        p = parse_age(r[ci["value_as_given"]] or "")
        if f is None or p is None:
            skipped[u or "(none)"] += 1
            continue
        cens, v, sd = p
        if sd is None and r[ci["uncertainty"]] is not None:
            sd = r[ci["uncertainty"]]
            if r[ci["uncertainty_kind"]] == "2sigma":
                sd /= 2.0
        age, sd = v * f, (sd * f if sd is not None else None)
        if sd is None and r[ci["sample_id"]] in err:
            sd = err[r[ci["sample_id"]]]
            n_err += 1
        if f == 1000.0 and v > 100 and basis != "not_14c":
            skipped["ka column holding years"] += 1    # e.g. 7410 in a [ka] column: unit unclear, left out
            continue
        if basis == "not_14c" or (basis == "unstated" and age > MAX_14C) or age > MAX_14C + 5000:
            basis_n["left out: " + ("not 14C" if basis == "not_14c" else "beyond 14C range")] += 1
            continue
        basis_n[basis] += 1
        units[u or "(none)"] += 1
        rc.append(list(r) + [basis, cens, round(age, 1), (round(sd, 1) if sd is not None else None)])
    with open(OUT / "radiocarbon.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols + ["dating_basis", "age_censoring", "age_bp", "age_bp_sd"])
        w.writerows(rc)
    print(f"radiocarbon: {n_err} errors from radiocarbon_age_error rows")
    print(f"radiocarbon: {len(rc)} ages; basis {basis_n.most_common()}; units {units.most_common()}; skipped {skipped.most_common()}")

    # sites
    site_n = Counter(r[1] for r in keep)
    srcs = {}
    for r in keep:
        srcs.setdefault(r[1], set()).add(r[19])
    smp = dict(c.execute("""SELECT sf.site_id, COUNT(*) FROM sample s JOIN sampling_feature sf ON sf.sf_id = s.sf_id GROUP BY sf.site_id"""))
    allsite = c.execute("SELECT site_id, lat, lon, country_code, region, location_uncertainty_m FROM site").fetchall()
    # a site is in scope when one of its sample values comes from an in-scope source
    in_scope = {sid for sid, src in c.execute("""SELECT DISTINCT sf.site_id, m.source_id FROM measurement m
                                                  JOIN sample s ON s.sample_id = m.sample_id
                                                  JOIN sampling_feature sf ON sf.sf_id = s.sf_id""") if src in src_ok}
    n = 0
    with open(OUT / "sites.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["site_id", "lat", "lon", "country_code", "region", "location_uncertainty_m", "n_samples", "n_fig_values",
                    "n_fig_sources"])
        for sid, lat, lon, cc, reg, unc in allsite:
            if sid in site_out or lat is None or (sid not in in_scope and sid not in site_n):
                continue
            w.writerow([sid, lat, lon, cc, reg, unc, smp.get(sid, 0), site_n.get(sid, 0), len(srcs.get(sid, ()))])
            n += 1
    print(f"sites.csv: {n} sites")


if __name__ == "__main__":
    main()
