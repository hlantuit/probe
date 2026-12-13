"""Per-record check of every stored C/N ratio (decision of the authors, 2026-10-27: are the C/N, TOC/TN and TC/TN ratios really TOC/TN or TC/TN?).
corrections.cn_basis classes a whole column by its median and, where the samples carry TOC, never tests TC; this tests each record
against every carbon and nitrogen value of its own sample and source:
  TOC/TN, TC/TN, LOI-derived C/TN (organic_carbon_from_loi), each by mass and atomic (x 14.007/12.011), N = total_nitrogen or
  organic_nitrogen. A candidate matches when the printed ratio lies within the rounding of its own digits and of the C and N values
  (interval arithmetic on half a unit of the last printed digit), else within 3 %.
Verdict per record: the single matching form; 'ambiguous: TOC = TC' when TOC and TC match together (no carbonate, the numbers cannot
tell, the source text must); 'inverted' (prints N/C); 'no match'; 'untestable' (no C or no N on the sample: the column heading and the
source's methods must decide). Then: does the stored variable_code agree?
Writes $DATA/audit/cn_records.csv (one row per record) and cn_sources.csv (per source and column, with a suggested code). Read-only.
Run on Albedo (psdb env): python hpc/audit/cn_record_check.py
"""
import csv
import os
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
RATIO = ("cn_ratio_atomic", "cn_ratio_unspecified", "toc_tn_ratio_mass", "tc_tn_ratio_mass", "c_n_ratio")
CARBON = {"total_organic_carbon": "TOC", "total_carbon": "TC", "organic_carbon_from_loi": "LOI-C"}
NITROGEN = {"total_nitrogen": "TN", "organic_nitrogen": "Norg"}
TO_PCT = {"percent": 1.0, "mg_per_g": 0.1, "g_per_kg": 0.1, "mg_per_kg": 1e-4, "ug_per_g": 1e-4, "fraction": 100.0}
ATOMIC = 14.007 / 12.011
CODE = {("TOC", "mass"): "toc_tn_ratio_mass", ("TC", "mass"): "tc_tn_ratio_mass", ("TOC", "atomic"): "cn_ratio_atomic",
        ("TC", "atomic"): "cn_ratio_atomic", ("LOI-C", "mass"): "toc_tn_ratio_mass", ("LOI-C", "atomic"): "cn_ratio_atomic"}


def half_unit(s):
    """half a unit of the last printed digit of a number given as text ('15.6' -> 0.05, '16' -> 0.5)"""
    s = (s or "").strip().replace(",", ".")
    m = re.match(r"^[<>~]?\s*-?\d+(?:\.(\d+))?", s)
    if not m:
        return None
    return 0.5 * 10 ** -(len(m.group(1)) if m.group(1) else 0)


def matches(r, rh, c, ch, n, nh, factor):
    """the printed ratio r (+-rh) agrees with factor * c / n given the rounding of c (+-ch) and n (+-nh), or within 3 %"""
    lo = factor * max(c - ch, 0) / (n + nh)
    hi = factor * (c + ch) / max(n - nh, 1e-9)
    pred = factor * c / n
    return (lo - rh <= r <= hi + rh) or abs(r / pred - 1) <= 0.03


def main():
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    want = RATIO + tuple(CARBON) + tuple(NITROGEN)
    ph = ",".join("?" * len(want))
    S = defaultdict(lambda: defaultdict(list))                    # (source, sample) -> kind -> [(value %, half-unit %, ...)]
    ratios = []
    for mid, smp, src, var, vag, vg, x, un, stat in c.execute(
            f"""SELECT measurement_id, sample_id, source_id, variable_code, coalesce(variable_as_given, ''), value_as_given, value_norm,
                       unit_norm, coalesce(statistic, 'value') FROM measurement
                WHERE sample_id IS NOT NULL AND aggregate_id IS NULL AND value_norm IS NOT NULL AND variable_code IN ({ph})""", want):
        if stat not in ("value", "mean"):
            continue
        if var in RATIO:
            ratios.append((mid, smp, src, var, vag, vg, x))
            continue
        f = TO_PCT.get(un)
        if f is None or x is None:
            continue
        h = half_unit(vg)
        try:                                                     # the half unit of the printed digits, in the normalised unit
            k = x / float(re.sub(r"[^0-9.\-]", "", str(vg).replace(",", ".")))
        except (ValueError, ZeroDivisionError):
            k = 1.0
        S[(src, smp)][CARBON.get(var) or NITROGEN.get(var)].append((x * f, (h or 0) * abs(k) * f))
    out, per = [], defaultdict(Counter)
    for mid, smp, src, var, vag, vg, r in ratios:
        d = S.get((src, smp), {})
        rh = half_unit(vg) or 0.0
        ns = [(k, v) for k in ("TN", "Norg") for v in d.get(k, [])]
        cs = [(k, v) for k in ("TOC", "TC", "LOI-C") for v in d.get(k, [])]
        hits, inverted = set(), False
        for ck, (cv, chf) in cs:
            for nk, (nv, nhf) in ns:
                if nv <= 0 or cv <= 0:
                    continue
                for basis, fac in (("mass", 1.0), ("atomic", ATOMIC)):
                    if matches(r, rh, cv, chf, nv, nhf, fac):
                        hits.add((ck, basis, nk))
                if abs(r - nv / cv) <= max(0.002, 0.05 * nv / cv) and cv / nv >= 3:
                    inverted = True
        if not cs or not ns:
            verdict = "untestable: no " + ("carbon" if not cs else "nitrogen") + " value on the sample"
            sugg = ""
        elif inverted and not hits:
            verdict, sugg = "inverted: the value is N/C", var
        elif not hits:
            verdict, sugg = "no match", ""
        else:
            forms = {(ck, b) for ck, b, _ in hits}
            carbons = {ck for ck, _ in forms}
            bases = {b for _, b in forms}
            if len(bases) > 1:
                verdict, sugg = "ambiguous: mass and atomic both match", ""
            elif {"TOC", "TC"} <= carbons:
                verdict = f"ambiguous: TOC = TC on this sample ({bases.pop()})"
                sugg = "cn_ratio_atomic" if "atomic" in verdict else ""
            else:
                ck, b = sorted(forms)[0]
                verdict, sugg = f"{ck}/{'N' if any(n == 'Norg' for _, _, n in hits) and not any(n == 'TN' for _, _, n in hits) else 'TN'} {b}", CODE[(ck, b)]
        agree = "" if not sugg else ("yes" if sugg == var else "NO")
        out.append({"measurement_id": mid, "sample_id": smp, "source_id": src, "variable_as_given": vag, "stored_code": var, "value": vg,
                    "verdict": verdict, "suggested_code": sugg, "agrees": agree,
                    "toc": ";".join(f"{v:g}" for v, _ in d.get("TOC", [])), "tc": ";".join(f"{v:g}" for v, _ in d.get("TC", [])),
                    "loi_c": ";".join(f"{v:g}" for v, _ in d.get("LOI-C", [])), "tn": ";".join(f"{v:g}" for v, _ in d.get("TN", [])),
                    "n_org": ";".join(f"{v:g}" for v, _ in d.get("Norg", []))})
        per[(src, vag, var)][verdict.split(" (")[0] if verdict.startswith("ambiguous: TOC") else verdict] += 1
    D = DATA / "audit"
    D.mkdir(parents=True, exist_ok=True)
    with open(D / "cn_records.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(out)
    rows = []
    for (src, vag, var), cn in sorted(per.items(), key=lambda kv: -sum(kv[1].values())):
        n = sum(cn.values())
        top, k = cn.most_common(1)[0]
        rows.append({"source_id": src, "variable_as_given": vag, "stored_code": var, "n": n, "majority": top, "majority_share": round(k / n, 3),
                     "breakdown": "; ".join(f"{v}: {m}" for v, m in cn.most_common())})
    with open(D / "cn_sources.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(rows)
    tot = Counter(r["verdict"].split(" (")[0] for r in out)
    print(f"{len(out)} ratio records in {len({r['source_id'] for r in out})} sources")
    for v, m in tot.most_common():
        print(f"  {m:6d}  {v}")
    print("stored code disagrees with the record's own numbers:", sum(r["agrees"] == "NO" for r in out),
          "in", len({r["source_id"] for r in out if r["agrees"] == "NO"}), "sources")
    print("by stored code and verdict:")
    for (v, s), m in Counter((r["stored_code"], r["verdict"].split(" (")[0]) for r in out).most_common(20):
        print(f"  {m:6d}  {v:22s} {s}")


if __name__ == "__main__":
    main()
