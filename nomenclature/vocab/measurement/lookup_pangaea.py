"""lookup_pangaea.py PHRASE [PHRASE...]
Search ALL of PANGAEA (panmd ES) for datasets whose parameter names contain PHRASE
(field ft-parameter-name, phrase query), parse pan-md xml of up to 50 hits and list the
parameter ids/names/units containing PHRASE (case-insensitive) with number of hit datasets.
Appends raw results to sources/pangaea_lookup_log.jsonl.
"""
import html, json, re, sys, time
from pathlib import Path
import requests
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"
LOG = Path(__file__).parent / "sources" / "pangaea_lookup_log.jsonl"
PAT = re.compile(r'<md:parameter id="[^"]*\.(param\d+)">\s*<md:name>(.*?)</md:name>(.*?)</md:parameter>', re.S)
for ph in sys.argv[1:]:
    body = {"query": {"match_phrase": {"ft-parameter-name": ph}}, "size": 50, "_source": ["xml"]}
    r = requests.post(ES, json=body, timeout=120); r.raise_for_status(); d = r.json()
    found = {}
    for h in d["hits"]["hits"]:
        for pid, name, rest in PAT.findall(h["_source"].get("xml", "")):
            name = html.unescape(name)
            if ph.lower() in name.lower():
                u = re.search(r"<md:unit>(.*?)</md:unit>", rest)
                k = (pid, name, html.unescape(u.group(1)) if u else "")
                found.setdefault(k, set()).add(h["_id"])
    rows = sorted(((len(v), k) for k, v in found.items()), reverse=True)
    print(f"## {ph!r}: ES phrase hits total={d['hits']['total']}, parsed top {len(d['hits']['hits'])}")
    for n, (pid, name, unit) in rows[:15]:
        print(f"   {pid:<12} in {n:>2} of top hits | {name} [{unit}]")
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"date": time.strftime("%Y-%m-%d"), "phrase": ph, "es_total": d["hits"]["total"],
                            "params": [[pid, name, unit, n] for n, (pid, name, unit) in rows]}, ensure_ascii=False) + "\n")
    time.sleep(0.5)
