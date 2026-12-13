"""Search PANGAEA's public Elasticsearch index and print id | year | authors | title.

Research helper used while building the example records. Read-only, no login.
Usage: python pangaea_search.py "query string" [size]
"""
import json
import re
import sys
import urllib.parse
import urllib.request

ES = "https://ws.pangaea.de/es/pangaea/panmd/_search"


def search(q, size=30):
    url = ES + "?" + urllib.parse.urlencode(
        {"q": q, "size": size, "_source": "URI,xml-thumb,agg-pubYear,meanPosition"})
    with urllib.request.urlopen(url, timeout=60) as r:
        d = json.load(r)
    out = []
    for h in d["hits"]["hits"]:
        s = h["_source"]
        x = s.get("xml-thumb", "")
        title = re.search(r"<md:title>(.*?)</md:title>", x, re.S)
        auth = re.search(r"<md:author>(.*?)</md:author>", x, re.S)
        out.append((h["_id"], s.get("agg-pubYear"),
                    (auth.group(1) if auth else "")[:40],
                    (title.group(1) if title else "")[:170],
                    s.get("meanPosition")))
    return d["hits"]["total"], out


if __name__ == "__main__":
    q = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    total, rows = search(q, n)
    print("total hits:", total)
    for r in rows:
        print(" | ".join(str(v) for v in r))
