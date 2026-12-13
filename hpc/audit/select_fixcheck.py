"""Round 5 (2026-10-24): the samples that check the round-4 fixes ('fixcheck' packets of agentic_packets.py --targeted).
One query per fix, --per-fix random samples each, plus --children samples linked to a parent
sample (authors' decision 2c); permafrost-scope samples only, never from Elsevier sources (agentic_packets.py drops those again) and never a
sample already in --exclude (the random packets of the round). Read-only. (A first version keyed on a date in the notes; the central
corrections stamp every note with the date they run, so it picked old corrections.)
Run on Albedo (psdb env): python hpc/audit/select_fixcheck.py [--per-fix 5] [--children 10] [--exclude packets_index.csv] > fixcheck.csv
"""
import argparse
import csv
import random
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
M = "SELECT DISTINCT m.sample_id, m.source_id FROM measurement m WHERE m.sample_id IS NOT NULL AND "
FIXES = [
    ("Palmtag LOI-derived carbon is organic_carbon_from_loi (A1)", M + "m.variable_code = 'organic_carbon_from_loi' AND m.source_id = 'src:bolin:palmtag-2022-pedon-1'"),
    ("'ka +' / 'ka -' age errors x1000 to yr (B1)", M + "m.unit_as_given IN ('ka +', 'ka -')"),
    ("a '±' error column takes the unit of its value column (B1)", M + "m.unit_as_given = char(177) AND m.variable_code LIKE '%error%'"),
    ("C/N tested against TC is tc_tn_ratio_mass (B2)", M + "m.variable_code = 'tc_tn_ratio_mass'"),
    ("'N org' loaded as organic_nitrogen, C/N basis (B2)", M + "m.variable_code = 'organic_nitrogen'"),
    ("TN/TOC printed under TOC/TN flagged (B2)", M + "m.qc_note LIKE '%cn_inverted%'"),
    ("YMCA 922724: one feature per profile, fills flagged (B3)", M + "m.source_id = 'src:pangaea:922724'"),
    ("BD perma is bulk_density_unspecified (PI 1b)", M + "m.variable_as_given LIKE 'Density, bulk, permafrost%'"),
    ("987813: values not from a field sample derived + questionable (B4)", M + "m.source_id = 'src:pangaea:987813' AND m.qc_flag = 'questionable'"),
    ("incubation Day kept as the time axis (B5)", M + "m.source_id = 'src:pangaea:970422'"),
    ("'<x' grain-size class loaded (B6)", M + "m.source_id = 'src:pangaea:823389' AND m.variable_as_given LIKE '<%'"),
    ("continuation rows inherit the row above (B8)", M + "m.source_id IN ('src:pangaea:919524', 'src:pangaea:919522')"),
    ("Treat 863692 210Pb ages are pb210_age", M + "m.variable_code = 'pb210_age'"),
    ("Subedi 2017 Appendix E depths loaded (C1)", M + "m.source_id LIKE '%2017-11793%'"),
    ("pMC printed as F14C divided by 100 (C2)", M + "m.variable_code LIKE 'f14c%' AND m.qc_note LIKE '%pMC%'"),
    ("garbled per-mil units normalised (C3)", M + "m.source_id NOT LIKE 'src:pangaea:%' AND (m.unit_as_given LIKE '%oo%SMOW%' OR m.unit_as_given LIKE '%cid:%')"),
    ("spanning-header units read (Frappier, C4)", M + "m.variable_code IN ('cl', 'so4', 'no3') AND m.source_id NOT LIKE 'src:pangaea:%' AND m.unit_as_given LIKE '%ppm%'"),
    ("Grinter 2017: labels, Wet-GWC dry, VWC excess ice (C7, PI 4b)", M + "m.variable_code = 'excess_ice_content' AND m.variable_as_given LIKE 'VWC%'"),
    ("Liebner 2008 pore-water pH is ph_water (C8)", M + "m.variable_code = 'ph_water' AND m.source_id NOT LIKE 'src:pangaea:%' AND m.source_id NOT LIKE 'src:adc:%'"),
    ("PIN / NTGS gravel and sand are USCS classes (A4/A5)", M + "m.variable_code IN ('gravel_fraction_uscs', 'sand_fraction_uscs') AND (m.source_id = 'src:nrcan:pin-borehole' OR m.source_id LIKE 'src:ntgs:%')"),
    ("Ludwig 2018 soil moisture wet basis, GWC dry, row GPS (A7)", M + "m.source_id = 'src:adc:A2TQ5RD9K'"),
    ("Walker 2021 rows split into organic and mineral layers, BD dry (A9)", M + "m.source_id = 'src:adc:A2BC3SZ9M'"),
    ("Alaska soils extended layers derived + questionable (A8c)", M + "m.qc_note LIKE '%xtended layer%'"),
    ("PermHg Gu_2020 class values derived + questionable (A3)", M + "m.source_id LIKE 'src:zenodo:%' AND m.qc_note LIKE '%Gu_2020%'"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-fix", type=int, default=5)
    ap.add_argument("--children", type=int, default=10)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--seed", type=int, default=2026102406)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sources.csv", encoding="utf-8"))}
    sf_out = {r["sf_id"] for r in csv.DictReader(open(ROOT / "hpc/out/scope_sampling_features.csv", encoding="utf-8"))
              if r["scope"] != "permafrost_or_active_layer"}
    sf_of = dict(c.execute("SELECT sample_id, sf_id FROM sample"))
    seen = {r["sample_id"] for f in a.exclude.split(",") if f for r in csv.DictReader(open(f, encoding="utf-8"))}
    ok = lambda s, src: scope.get(src) == "permafrost_or_active_layer" and sf_of.get(s) not in sf_out and s not in seen
    rows, report = [], []
    for label, sql in FIXES:
        pool = sorted({(s, src) for s, src in c.execute(sql) if ok(s, src)})
        pick = rnd.sample(pool, min(a.per_fix, len(pool)))
        seen |= {s for s, _ in pick}
        rows += [(s, src, label) for s, src in pick]
        report.append(f"{len(pick):2d} of {len(pool):6d}  {label}")
    kids = sorted({(s, src) for s, src in c.execute("""SELECT s.sample_id, o.source_id FROM sample s JOIN occurrence o ON o.entity_id = s.sample_id
                                                     AND o.entity_kind = 'sample' WHERE s.parent_sample_id IS NOT NULL""") if ok(s, src)})
    pick = rnd.sample(kids, min(a.children, len(kids)))
    rows += [(s, src, "PI 2c: ice / pore-water child of its sediment sample (parent_sample_id)") for s, src in pick]
    report.append(f"{len(pick):2d} of {len(kids):6d}  children (PI 2c)")
    rnd.shuffle(rows)
    w = csv.writer(sys.stdout, lineterminator="\n")
    w.writerow(["sample_id", "source_id", "note"])
    w.writerows(rows)
    print("\n".join(report) + f"\n{len(rows)} fixcheck samples", file=sys.stderr)


if __name__ == "__main__":
    main()
