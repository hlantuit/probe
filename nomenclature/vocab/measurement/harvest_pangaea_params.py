"""Harvest PANGAEA parameter names/ids/units actually used in permafrost datasets.

Queries the public PANGAEA Elasticsearch index (ws.pangaea.de/es/pangaea/panmd/_search),
pulls the 'xml' (pan-md metadata) of each hit, and extracts every <md:parameter id=...>
with its <md:name> and <md:unit>. Counts number of distinct datasets per parameter.
Output: sources/pangaea_param_harvest.csv and sources/pangaea_harvest_queries.json
"""
import csv, json, re, time, sys
from pathlib import Path
import requests

HERE = Path(__file__).parent
SRC = HERE / "sources"
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"

TOPICS = [
    "TOC", "carbon nitrogen", "ice content", "ground ice", "ice wedge", "Yedoma",
    "grain size", "bulk density", "magnetic susceptibility", "XRF", "mineralogy",
    "stable water isotopes", "d18O dD", "hydrochemistry", "pore water", "radiocarbon",
    "OSL luminescence", "pollen", "plant macrofossils", "diatoms", "chironomids",
    "testate amoebae", "mammoth bones", "DNA", "bacteria", "methane", "carbon dioxide",
    "nitrous oxide", "mercury", "heavy metals", "biomarker n-alkanes", "lipid",
    "thermal conductivity", "salinity", "water content", "dissolved organic carbon",
    "tephra", "beryllium", "chlorine-36", "uranium thorium", "lignin", "d13C",
    "Atterberg", "cell counts", "metagenome", "frozen core",
]
PAT_PARAM = re.compile(r'<md:parameter id="([^"]+)">\s*<md:name>(.*?)</md:name>(.*?)</md:parameter>', re.S)
PAT_UNIT = re.compile(r'<md:unit>(.*?)</md:unit>')

def main():
    params = {}   # pid -> dict
    queries = {}
    seen_ds = set()
    for t in TOPICS:
        q = f'permafrost AND ({t})'
        body = {"query": {"query_string": {"query": q, "default_field": "ft"}},
                "size": 100, "_source": ["xml", "URI"]}
        for attempt in range(3):
            try:
                r = requests.post(ES, json=body, timeout=120)
                r.raise_for_status(); break
            except Exception as e:
                print("retry", t, e, file=sys.stderr); time.sleep(5)
        else:
            continue
        d = r.json()
        hits = d["hits"]["hits"]
        queries[q] = {"total": d["hits"]["total"], "returned": len(hits)}
        for h in hits:
            dsid = h["_id"]
            x = h["_source"].get("xml", "")
            uri = h["_source"].get("URI", "")
            new = dsid not in seen_ds
            seen_ds.add(dsid)
            for m in PAT_PARAM.finditer(x):
                full, name, rest = m.groups()
                pm = re.search(r'\.(param\d+|geocode\d+)$', full)
                if not pm:
                    continue
                pid = pm.group(1)
                um = PAT_UNIT.search(rest)
                unit = um.group(1) if um else ""
                e = params.setdefault(pid, {"name": name, "units": {}, "ds": set(), "ex": uri})
                if new or dsid not in e["ds"]:
                    e["ds"].add(dsid)
                    e["units"][unit] = e["units"].get(unit, 0) + 1
        print(t, d["hits"]["total"], len(hits), "params so far", len(params), file=sys.stderr)
        time.sleep(1)
    with open(SRC / "pangaea_param_harvest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["param_id", "name", "units_seen(count)", "n_datasets", "example_dataset"])
        for pid, e in sorted(params.items(), key=lambda kv: -len(kv[1]["ds"])):
            w.writerow([pid, e["name"], "; ".join(f"{u}({c})" for u, c in e["units"].items()),
                        len(e["ds"]), e["ex"]])
    (SRC / "pangaea_harvest_queries.json").write_text(json.dumps(
        {"endpoint": ES, "date": time.strftime("%Y-%m-%d"), "n_unique_datasets": len(seen_ds),
         "n_unique_params": len(params), "queries": queries}, indent=1), encoding="utf-8")
    print("datasets", len(seen_ds), "params", len(params))

if __name__ == "__main__":
    main()
