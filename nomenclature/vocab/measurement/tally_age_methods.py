"""Tally how PANGAEA permafrost datasets encode ages: (parameter id, parameter name, METHOD name)
for every age-like column. Also tally comments on ice-content columns (basis evidence).
Source: ws.pangaea.de/es/pangaea/panmd/_search (pan-md XML in the 'xml' field).
Output: sources/pangaea_age_method_tally.csv, sources/pangaea_icecontent_comments.csv
"""
import csv, html, re, time
from collections import defaultdict
from pathlib import Path
import requests
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"
S = Path(__file__).parent / "sources"
COL = re.compile(r"<md:matrixColumn.*?</md:matrixColumn>", re.S)
P = re.compile(r'<md:parameter id="[^"]*\.((?:param|geocode)\d+)">\s*<md:name>(.*?)</md:name>', re.S)
M = re.compile(r"<md:method[^>]*>\s*<md:name>(.*?)</md:name>", re.S)
C = re.compile(r"<md:comment>(.*?)</md:comment>", re.S)
AGE = re.compile(r"^(Age|AGE|Calendar age)", re.I)
ICE = re.compile(r"^(Ice content|Water content|Ground ice)", re.I)

def search(q, size=100):
    body = {"query": {"query_string": {"query": q, "default_field": "ft"}}, "size": size, "_source": ["xml", "URI"]}
    r = requests.post(ES, json=body, timeout=180); r.raise_for_status(); return r.json()

age = defaultdict(set); ice = defaultdict(set); totals = {}
for q in ["permafrost AND (radiocarbon OR AMS OR 14C)", "permafrost AND (luminescence OR OSL OR IRSL)",
          "Yedoma AND (age OR dating)", "ice wedge AND (radiocarbon OR AMS)",
          "permafrost AND (ice content)", "Yedoma AND (ice content)"]:
    d = search(q); totals[q] = (d["hits"]["total"], len(d["hits"]["hits"]))
    for h in d["hits"]["hits"]:
        uri = h["_source"].get("URI", "")
        for c in COL.findall(h["_source"].get("xml", "")):
            p = P.search(c)
            if not p: continue
            pid, name = p.group(1), html.unescape(p.group(2))
            m = M.search(c); meth = html.unescape(m.group(1)) if m else ""
            cm = C.findall(c); com = html.unescape(cm[-1]).strip() if cm else ""
            if AGE.search(name):
                age[(pid, name, meth)].add(uri)
            if ICE.search(name):
                ice[(pid, name, com[:200], meth)].add(uri)
    time.sleep(1)
with open(S / "pangaea_age_method_tally.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["param_id", "name", "method", "n_datasets", "example"])
    for k, v in sorted(age.items(), key=lambda kv: -len(kv[1])):
        w.writerow([*k, len(v), sorted(v)[0]])
with open(S / "pangaea_icecontent_comments.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["param_id", "name", "column_comment", "method", "n_datasets", "example"])
    for k, v in sorted(ice.items(), key=lambda kv: -len(kv[1])):
        w.writerow([*k, len(v), sorted(v)[0]])
print(totals)
print("age combos", len(age), "ice combos", len(ice))
