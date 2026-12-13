"""show_dataset_params.py "QUERY" N  -> for top-N panmd hits, print dataset URI, title and each
column's parameter id | name | unit | method name (from pan-md xml)."""
import html, re, sys
import requests
ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"
q, n = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3
body = {"query": {"query_string": {"query": q, "default_field": "ft"}}, "size": n, "_source": ["xml", "URI"]}
d = requests.post(ES, json=body, timeout=120).json()
COL = re.compile(r"<md:matrixColumn.*?</md:matrixColumn>", re.S)
for h in d["hits"]["hits"]:
    x = h["_source"]["xml"]
    t = re.search(r"<md:title>(.*?)</md:title>", x, re.S)
    print("==", h["_source"].get("URI"), "|", html.unescape(t.group(1))[:150] if t else "")
    for c in COL.findall(x):
        p = re.search(r'<md:parameter id="[^"]*\.((?:param|geocode)\d+)">\s*<md:name>(.*?)</md:name>', c, re.S)
        u = re.search(r"<md:parameter.*?<md:unit>(.*?)</md:unit>.*?</md:parameter>", c, re.S)
        m = re.search(r"<md:method[^>]*>\s*<md:name>(.*?)</md:name>", c, re.S)
        if p:
            print(f"   {p.group(1):<12} {html.unescape(p.group(2))} [{html.unescape(u.group(1)) if u else ''}]"
                  f"  METHOD: {html.unescape(m.group(1)) if m else ''}")
