"""Resolve the PANGAEA abbreviation (<md:shortName>) for every PANGAEA parameter id used in
build_vocab.V. First from sources/pangaea_param_shortnames.csv (permafrost methods harvest), then by
an all-PANGAEA phrase search (ft-parameter-name) for the remaining ids, scanning the pan-md XML of
up to 100 hits for that exact parameter id. Output: sources/pangaea_param_shortnames_resolved.csv
(param_id, name, short_names [all distinct values seen], n_datasets_seen, source, example_dataset).
"""
import csv, html, re, time
from collections import defaultdict
from pathlib import Path
import requests
import build_vocab as B

S = Path(__file__).parent / "sources"
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"
PAR = re.compile(r'<md:parameter id="[^"]*\.(param\d+)">\s*<md:name>(.*?)</md:name>(?:\s*<md:shortName>(.*?)</md:shortName>)?', re.S)

need = {}
for v in B.V:
    if v[6]:
        for item in v[6].split(";"):
            n, i = item.split("|"); need[i] = n
harv = defaultdict(lambda: {"sn": defaultdict(int), "ds": "", "name": ""})
for r in csv.DictReader(open(S / "pangaea_param_shortnames.csv", encoding="utf-8")):
    if r["param_id"] in need:
        h = harv[r["param_id"]]; h["sn"][r["short_name"]] += int(r["n_datasets"]); h["ds"] = h["ds"] or r["example_dataset"]; h["name"] = r["name"]
out = []
for pid, name in sorted(need.items()):
    if pid in harv:
        h = harv[pid]
        out.append({"param_id": pid, "name": name, "short_names": " | ".join(sorted(h["sn"])),
                    "n_datasets_seen": sum(h["sn"].values()), "source": "permafrost methods harvest", "example_dataset": h["ds"]})
        continue
    body = {"query": {"match_phrase": {"ft-parameter-name": name}}, "size": 100, "_source": ["xml"]}
    d = requests.post(ES, json=body, timeout=180).json()
    sn, ds = defaultdict(int), ""
    for hit in d["hits"]["hits"]:
        for p, nm, short in PAR.findall(hit["_source"].get("xml", "")):
            if p == pid:
                sn[html.unescape(short or "")] += 1; ds = ds or hit["_id"]
    out.append({"param_id": pid, "name": name, "short_names": " | ".join(sorted(sn)) if sn else "UNRESOLVED",
                "n_datasets_seen": sum(sn.values()), "source": "all-PANGAEA phrase lookup (top 100 hits)", "example_dataset": ds})
    time.sleep(0.4)
with open(S / "pangaea_param_shortnames_resolved.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0].keys())); w.writeheader(); w.writerows(out)
print("ids", len(out), "resolved", sum(1 for o in out if o["short_names"] != "UNRESOLVED"),
      "multi-valued", sum(1 for o in out if " | " in o["short_names"]),
      "unresolved", [o["param_id"] for o in out if o["short_names"] == "UNRESOLVED"])
