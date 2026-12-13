"""Manuscript numbers that no figure reports (Albedo, psdb env), in the permafrost scope of export_bundle.py.

Writes $DATA/figures/bundle/paper_numbers.json:
  sites: with measured values / with logged descriptions only / with published summary values only
  sources and samples by origin (source_id prefix -> PANGAEA, data repositories, agency databases, compilations, literature)
  variables: distinct variable codes with values; families
  literature: documents whose tables were loaded, their samples and values
Run: $PY hpc/figures/paper_numbers.py
"""
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_bundle import OUT, PSDB, scope, unit_out   # noqa: E402

ORIGIN = [("src:pangaea:", "PANGAEA"), ("src:adc:", "Arctic Data Center"), ("src:essdive:", "ESS-DIVE"),
          ("src:widb:", "wiDB"), ("src:gsc:", "Geological Survey of Canada"), ("src:ntgs:", "Northwest Territories GS"),
          ("src:nrcan:", "Natural Resources Canada"), ("src:yukon:", "Yukon Geological Survey"),
          ("src:aafc:", "Canadian soil databases"), ("src:kssl:", "US soil databases"), ("src:nsidc:", "NSIDC"),
          ("src:iiasa:", "Russian soil data"), ("src:bolin:", "Compilations"), ("src:permhg", "Compilations"),
          ("src:iryp", "Compilations"), ("src:karjalainen", "Compilations"), ("src:dataverse:", "Compilations"),
          ("src:essd:", "Compilations"), ("src:msu", "MSU ground-ice database"), ("src:doi:", "Literature tables"),
          ("src:doc:", "Literature tables"), ("src:lit", "Literature tables"), ("src:tpdc:", "TPDC"), ("src:pdc:", "PDC"),
          ("src:nordicana:", "Nordicana D")]


def origin(sid):
    for p, lab in ORIGIN:
        if sid.startswith(p):
            return lab
    return "Other repositories"


def main():
    src_ok, site_out = scope()
    sf_out, smp_out = unit_out()
    c = sqlite3.connect(f"file:{PSDB / 'db/psdb.gpkg'}?mode=ro", uri=True)
    meas_sites, src_samples, src_values, var_n = set(), defaultdict(set), Counter(), Counter()
    for site, sid, smp, var, sfid in c.execute("""
            SELECT sf.site_id, m.source_id, m.sample_id, m.variable_code, sf.sf_id FROM measurement m
            LEFT JOIN sample sa ON sa.sample_id = m.sample_id
            LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, sa.interval_id)
            JOIN sampling_feature sf ON sf.sf_id = COALESCE(sa.sf_id, i.sf_id, m.sf_id)
            WHERE m.aggregate_id IS NULL"""):
        if sid not in src_ok or site in site_out or sfid in sf_out or smp in smp_out:
            continue
        meas_sites.add(site)
        if smp:
            src_samples[sid].add(smp)
        src_values[sid] += 1
        var_n[var] += 1
    intv = {s for s, sid in c.execute("SELECT DISTINCT sf.site_id, i.source_id FROM interval i "
                                      "JOIN sampling_feature sf ON sf.sf_id = i.sf_id") if sid in src_ok} - site_out
    agg = {s for s, sid in c.execute("SELECT DISTINCT site_id, source_id FROM aggregate") if sid in src_ok} - site_out
    fam = dict(c.execute("SELECT code, family FROM vocab_term WHERE slot = 'variable'"))
    by_origin = defaultdict(lambda: {"sources": 0, "samples": 0, "values": 0})
    for sid in src_values:
        o = by_origin[origin(sid)]
        o["sources"] += 1
        o["samples"] += len(src_samples[sid])
        o["values"] += src_values[sid]
    lit = [s for s in src_values if origin(s) == "Literature tables"]
    out = {
        "sites": {"with_values": len(meas_sites), "described_only": len(intv - meas_sites),
                  "summary_only": len(agg - meas_sites - intv)},
        "origin": dict(sorted(by_origin.items(), key=lambda kv: -kv[1]["samples"])),
        "variables": {"with_values": len(var_n), "families": len({fam.get(v) for v in var_n if fam.get(v) != "meta"} - {None}),
                      "top": var_n.most_common(15)},
        "literature": {"documents": len(lit), "samples": sum(len(src_samples[s]) for s in lit),
                       "values": sum(src_values[s] for s in lit)},
        "vocab_terms": c.execute("SELECT COUNT(*) FROM vocab_term").fetchone()[0],
    }
    json.dump(out, open(OUT / "paper_numbers.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "variables"}, indent=1)[:1500])
    print("variables with values:", out["variables"]["with_values"])


if __name__ == "__main__":
    main()
