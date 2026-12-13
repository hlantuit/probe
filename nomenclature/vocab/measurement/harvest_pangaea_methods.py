"""Second pass over the same PANGAEA permafrost query set (TOPICS from harvest_pangaea_params.py,
plus a few device-oriented queries) to tally, from the pan-md XML of each hit:
  * event METHOD/DEVICE   (<md:event> ... <md:method id=...methodN><md:name>/<md:optionalName>)
  * column METHOD         (<md:matrixColumn> ... <md:method id=...methodN>)
  * dataset licence       (<md:license><md:label>/<md:name>/<md:URI>)
  * parameter shortName   (<md:parameter id=...paramN><md:name>/<md:shortName>) = PANGAEA abbreviation
Outputs (sources/): pangaea_event_methods.csv, pangaea_column_methods.csv, pangaea_licences.csv,
pangaea_param_shortnames.csv, pangaea_methods_harvest_queries.json
"""
import csv, html, json, re, sys, time
from collections import defaultdict
from pathlib import Path
import requests
from harvest_pangaea_params import TOPICS

H = Path(__file__).parent
S = H / "sources"
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"
EXTRA = ["drilling", "core", "exposure", "ice wedge", "outcrop", "pit", "borehole"]

EV = re.compile(r"<md:event\b.*?</md:event>", re.S)
COL = re.compile(r"<md:matrixColumn\b.*?</md:matrixColumn>", re.S)
METH = re.compile(r'<md:method id="[^"]*?method(\d+)">\s*<md:name>(.*?)</md:name>(?:\s*<md:optionalName>(.*?)</md:optionalName>)?', re.S)
PAR = re.compile(r'<md:parameter id="[^"]*\.(param\d+)">\s*<md:name>(.*?)</md:name>(?:\s*<md:shortName>(.*?)</md:shortName>)?', re.S)
LIC = re.compile(r"<md:license\b[^>]*>\s*<md:label>(.*?)</md:label>\s*<md:name>(.*?)</md:name>(?:\s*<md:URI>(.*?)</md:URI>)?", re.S)
U = html.unescape

def main():
    ev, cm, lic, sn = defaultdict(set), defaultdict(set), defaultdict(set), defaultdict(set)
    cm_params = defaultdict(lambda: defaultdict(int))
    seen, queries = set(), {}
    for t in list(TOPICS) + EXTRA:
        q = f"permafrost AND ({t})"
        body = {"query": {"query_string": {"query": q, "default_field": "ft"}}, "size": 100, "_source": ["xml", "URI"]}
        for attempt in range(3):
            try:
                r = requests.post(ES, json=body, timeout=180); r.raise_for_status(); break
            except Exception as e:
                print("retry", t, e, file=sys.stderr); time.sleep(5)
        else:
            continue
        d = r.json(); hits = d["hits"]["hits"]
        queries[q] = {"total": d["hits"]["total"], "returned": len(hits)}
        for h in hits:
            ds = h["_id"]; seen.add(ds); x = h["_source"].get("xml", "")
            for e in EV.findall(x):
                for mid, name, opt in METH.findall(e):
                    ev[(mid, U(name), U(opt or ""))].add(ds)
            for c in COL.findall(x):
                pm = PAR.search(c)
                for mid, name, opt in METH.findall(c):
                    k = (mid, U(name), U(opt or "")); cm[k].add(ds)
                    if pm: cm_params[k][U(pm.group(2))] += 1
                if pm:
                    sn[(pm.group(1), U(pm.group(2)), U(pm.group(3) or ""))].add(ds)
            for lab, name, uri in LIC.findall(x):
                lic[(U(lab), U(name), U(uri or ""))].add(ds)
        print(t, d["hits"]["total"], len(hits), "datasets", len(seen), file=sys.stderr)
        time.sleep(1)
    def dump(fn, hdr, dct, extra=None):
        with open(S / fn, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(hdr + ["n_datasets", "example_dataset"] + (["top_parameters"] if extra else []))
            for k, v in sorted(dct.items(), key=lambda kv: -len(kv[1])):
                row = list(k) + [len(v), sorted(v)[0]]
                if extra:
                    tp = sorted(extra[k].items(), key=lambda kv: -kv[1])[:3]
                    row.append("; ".join(f"{p} ({n})" for p, n in tp))
                w.writerow(row)
    dump("pangaea_event_methods.csv", ["method_id", "name", "abbreviation"], ev)
    dump("pangaea_column_methods.csv", ["method_id", "name", "abbreviation"], cm, cm_params)
    dump("pangaea_licences.csv", ["label", "name", "uri"], lic)
    dump("pangaea_param_shortnames.csv", ["param_id", "name", "short_name"], sn)
    (S / "pangaea_methods_harvest_queries.json").write_text(json.dumps(
        {"endpoint": ES, "date": time.strftime("%Y-%m-%d"), "n_unique_datasets": len(seen),
         "n_event_methods": len(ev), "n_column_methods": len(cm), "n_licences": len(lic),
         "n_param_shortnames": len(sn), "queries": queries}, indent=1), encoding="utf-8")
    print("datasets", len(seen), "event methods", len(ev), "column methods", len(cm), "licences", len(lic), "shortnames", len(sn))

if __name__ == "__main__":
    main()
