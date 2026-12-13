"""the authors scope check, round 4b (2026-10-24). Replaces kind C of PROBE_check_Hugues.html, which could not be answered: 49 of its 60
sources had no abstract, the Arctic Data Center ones no link, no card showed a site, a depth or a material, the rule evidence was
internal shorthand, and it asked where the samples come from instead of whether PROBE keeps them.

One card per source the scope rules left 'unclear' (hpc/out/scope_sources.csv), largest first, with what a decision needs:
  the citation and a link; the abstract (PANGAEA data.tab, Arctic Data Center EML, else the first page of a non-Elsevier PDF);
  the sites (coordinates, Obu et al. 2019 permafrost zone from hpc/out/site_obu_extent.csv, an OpenStreetMap link);
  the samples (materials, feature types, depths, dates, labels, material and layer descriptions, frozen state);
  the variables measured; and what the rules saw, in words.
Answers: keep / drop (lake, marine, other) / split (keep some sites, say which) / can't tell. One answer settles every sample of the
source; a split is applied per site or sampling feature (hpc/scope_overrides.csv takes sf ids).
Writes $PSDB/PROBE_scope_Hugues.html (send) and scope_items_r4b.csv.
Run on Albedo (psdb env): python hpc/audit_scope_pi.py [--n 60]
"""
import argparse
import csv
import json
import re
import sqlite3
import statistics
from collections import Counter
from pathlib import Path

PSDB = Path("/path/to/psdb")
HERE = Path(__file__).resolve().parent

ZONE = {0: "outside the permafrost map", 1: "isolated patches", 2: "sporadic", 3: "discontinuous", 4: "continuous"}
WHERE = {"title": "the title", "related": "a related publication's title", "params": "a parameter name", "ev_device": "the sampling device",
         "ev_basis": "the expedition or platform", "ev_comment": "an event comment", "ev_label": "an event label", "ev_location": "the event location",
         "keywords": "the keywords", "abstract": "the abstract", "note": "the source note", "citation": "the citation"}
CLASS = {"pf": "pointing to permafrost", "lake": "pointing to a lake or pond", "marine": "pointing to the sea", "other": "pointing to something else (not permafrost)"}


def evidence_words(ev):
    """'pf 2: title:thermokarst; related:permafrost | lake 1: related:Lake | citation and note only' -> plain sentences"""
    out = []
    for part in (p.strip() for p in (ev or "").split("|")):
        m = re.match(r"^(pf|lake|marine|other) \d+: (.*)$", part)
        if m:
            hits = []
            for tok in (t.strip() for t in m.group(2).split(";")):
                k, _, w = tok.partition(":")
                hits.append(f"“{w}” in {WHERE.get(k, k)}" if w else tok)
            out.append(f"Words {CLASS[m.group(1)]}: " + ", ".join(hits) + ".")
        elif part == "citation and note only":
            out.append("The rules only had the citation and a short note to read (no event comments or descriptions).")
        elif part == "no rule matched":
            out.append("No word anywhere in the metadata pointed one way or the other.")
        elif re.match(r"^\d+ events:", part):
            n, rest = part.split(":", 1)
            bits = [f"{v} {k.replace('permafrost_or_active_layer', 'permafrost').replace('unclear', 'undecided')}"
                    for k, v in (x.strip().rsplit(" ", 1) for x in rest.split(",") if x.strip())]
            out.append(f"The dataset has {n.split()[0]} sampling events; the rules judged them: " + ", ".join(bits) + ".")
        elif part:
            out.append(part)
    return out


def pangaea_abstract(sid):
    m = re.match(r"src:pangaea:(\d+)$", sid)
    f = PSDB / "harvest_databases" / "raw" / "pangaea" / (m.group(1) if m else "-") / "data.tab"
    if not f.exists():
        return ""
    head = f.read_text(encoding="utf-8", errors="replace")[:20000]
    a = re.search(r"\nAbstract:\t([^\n]+)", head)
    k = re.search(r"\nKeyword\(s\):\t([^\n]+)", head)
    return ((a.group(1) if a else "") + (f" [Keywords: {k.group(1)}]" if k else "")).strip()


def eml_abstract(path):
    try:
        t = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    a = re.search(r"<abstract>(.*?)</abstract>", t, re.S)
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", a.group(1))).strip() if a else ""
    geo = [re.sub(r"\s+", " ", g).strip() for g in re.findall(r"<geographicDescription>(.*?)</geographicDescription>", t, re.S)]
    kw = [re.sub(r"\s+", " ", k).strip() for k in re.findall(r"<keyword(?:\s[^>]*)?>(.*?)</keyword>", t, re.S)]
    if geo:
        txt += " [Where: " + "; ".join(dict.fromkeys(geo))[:400] + "]"
    if kw:
        txt += " [Keywords: " + ", ".join(dict.fromkeys(kw))[:300] + "]"
    return txt


def pdf_abstract(path, doi):
    if (doi or "").lower().startswith("10.1016") or not path.exists():      # Elsevier full text stays out (the authors' commitment, 2026-10-23)
        return ""
    try:
        import fitz
        with fitz.open(path) as d:
            t = " ".join(d[i].get_text() for i in range(min(2, len(d))))
    except Exception:
        return ""
    t = re.sub(r"\s+", " ", t)
    m = re.search(r"\b(abstract|summary)\b[:.\s]*(.{200,1600}?)(\b(keywords?|introduction|1\.\s)\b|$)", t, re.I)
    return ("(from the PDF) " + m.group(2).strip()) if m else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(PSDB / "db" / "psdb.gpkg"))
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--out", default=str(PSDB / "outgoing" / "audit_r4"))
    a = ap.parse_args()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    lab = lambda slot: dict(c.execute("SELECT code, label FROM vocab_term WHERE slot = ?", (slot,)))
    mat_l, sft_l, var_l = lab("material_type"), lab("sampling_feature_type"), lab("variable")
    zones = {r["site_id"]: r for r in csv.DictReader(open(PSDB / "hpc" / "out" / "site_obu_extent.csv", encoding="utf-8"))}
    scope = [r for r in csv.DictReader(open(PSDB / "hpc" / "out" / "scope_sources.csv", encoding="utf-8"))
             if r["scope"] == "unclear" and int(r["n_samples"] or 0) > 0]
    scope.sort(key=lambda r: -int(r["n_samples"]))
    total = (len(scope), sum(int(r["n_samples"]) for r in scope))
    scope = scope[:a.n]
    # one pass per table for all chosen sources (no index on source_id; v_sample_context recurses over the whole database)
    want = {r["source_id"] for r in scope}
    c.execute("CREATE TEMP TABLE w (source_id TEXT PRIMARY KEY)")
    c.executemany("INSERT INTO w VALUES (?)", [(x,) for x in want])
    c.execute("""CREATE TEMP TABLE ss AS SELECT DISTINCT o.source_id, o.entity_id AS sample_id FROM occurrence o JOIN w USING(source_id)
                 WHERE o.entity_kind = 'sample'""")
    c.execute("CREATE INDEX temp.ix_ss ON ss(sample_id)")
    UNIT = {"cm": 0.01, "mm": 0.001, "km": 1000.0}
    depth = {}
    for sid_, top, bot, val, unit in c.execute("""SELECT p.sample_id, p.top, p.bottom, p.value, p.unit FROM position p
                                                 WHERE p.axis = 'depth_below_surface' AND p.sample_id IN (SELECT sample_id FROM ss)"""):
        f = UNIT.get(unit, 1.0)
        t = top if top is not None else val if val is not None else bot
        depth[sid_] = (t * f if t is not None else None, bot * f if bot is not None else None)
    var_by = {}
    for s_, v_, n_ in c.execute("SELECT m.source_id, m.variable_code, count(*) FROM measurement m JOIN w USING(source_id) GROUP BY 1, 2"):
        var_by.setdefault(s_, []).append((v_, n_))
    iv_by = {}
    for row in c.execute("""SELECT i.source_id, i.description_as_given, i.soil_horizon_as_given, i.texture_as_given, i.frozen_state
                            FROM interval i JOIN w USING(source_id)"""):
        iv_by.setdefault(row[0], []).append(row[1:])
    items = []
    for r in scope:
        sid = r["source_id"]
        doi, url, cite, local, note = c.execute("SELECT doi, handle_or_url, citation, local_copy, note FROM source WHERE source_id = ?", (sid,)).fetchone()
        link = url or (f"https://doi.org/{doi}" if doi else "")
        if sid.startswith("src:pangaea:"):
            abstract = pangaea_abstract(sid)
        elif (local or "").endswith(".xml"):
            abstract = eml_abstract(PSDB / local)
        elif (local or "").lower().endswith(".pdf"):
            abstract = pdf_abstract(PSDB / local, doi)
        else:
            abstract = ""
        ctx = [r_[:10] + depth.get(r_[0], (None, None)) + r_[10:] for r_ in c.execute(
               """SELECT s.sample_id, s.label, s.material_type_code, s.sf_id, f.label_as_given, f.sf_type_code, f.site_id, st.name,
                         coalesce(f.lat, st.lat), coalesce(f.lon, st.lon), s.material_as_given, s.collection_date
                  FROM ss JOIN sample s USING(sample_id) JOIN sampling_feature f ON f.sf_id = s.sf_id LEFT JOIN site st ON st.site_id = f.site_id
                  WHERE ss.source_id = ?""", (sid,))]
        if not ctx:
            continue
        sites = Counter(x[6] for x in ctx)
        site_rows = []
        for site_id, n in sites.most_common():
            x = next(y for y in ctx if y[6] == site_id)
            z = zones.get(site_id) or {}
            zc = int(z.get("zone_at_point") or 0) if z else None
            zb = int(z.get("best_zone_within_tolerance") or 0) if z else None
            site_rows.append({"name": x[7] or site_id, "lat": x[8], "lon": x[9], "n": n,
                              "zone": ZONE.get(zc, "?") if zc is not None else "not mapped",
                              "near": ZONE.get(zb) if zb is not None and zb != zc else "", "sea": (z.get("at_sea") == "1")})
        zone_n = Counter(s["zone"] for s in site_rows)
        depths = [x[10] for x in ctx if x[10] is not None]
        sfs = {x[3] for x in ctx}
        dates = sorted({str(x[13])[:4] for x in ctx if x[13]})
        if not dates:
            qs = ",".join("?" * min(len(sfs), 900))
            dates = sorted({str(d)[:4] for (d,) in c.execute(f"SELECT date_start FROM sampling_feature WHERE sf_id IN ({qs})", list(sfs)[:900]) if d})
        ivs = iv_by.get(sid, [])
        desc = Counter(" / ".join(v for v in (i[0], i[1], i[2]) if v) for i in ivs if any(i[:3]))
        frozen = Counter(i[3] or "not given" for i in ivs)
        mats = Counter(x[12] for x in ctx if x[12])
        varz = sorted(var_by.get(sid, []), key=lambda t: -t[1])[:12]
        ex = sorted(ctx, key=lambda x: (x[6], x[10] if x[10] is not None else -1))
        step = max(1, len(ex) // 8)
        items.append({
            "id": f"S{len(items) + 1:02d}", "source_id": sid, "cite": cite, "link": link, "abstract": abstract[:2200],
            "n_samples": len(ctx), "n_sites": len(sites), "n_sf": len(sfs),
            "rules": evidence_words(r["evidence"]), "note": (note or "")[:500],
            "sites": site_rows[:12], "more_sites": max(0, len(site_rows) - 12), "zones": zone_n.most_common(),
            "materials": [(mat_l.get(k, k or "not given"), n) for k, n in Counter(x[2] for x in ctx).most_common(6)],
            "sf_types": [(sft_l.get(k, k or "not given"), n) for k, n in Counter(x[5] for x in ctx).most_common(4)],
            "depth": ({"min": round(min(depths), 2), "median": round(statistics.median(depths), 2), "max": round(max(depths), 2),
                       "n": len(depths)} if depths else None),
            "dates": (dates[0] + ("–" + dates[-1] if dates[-1] != dates[0] else "")) if dates else "",
            "variables": [(var_l.get(k, k), n) for k, n in varz],
            "mat_given": [k for k, _ in mats.most_common(6)],
            "layers": [k[:160] for k, _ in desc.most_common(8)],
            "frozen": frozen.most_common(4) if ivs else [],
            "examples": [{"label": x[1] or x[4] or "", "site": x[7] or "", "top": x[10], "bottom": x[11]} for x in ex[::step][:8]],
        })
        print(sid, len(ctx), "abstract" if abstract else "-", flush=True)
    out = Path(a.out)
    with open(out / "scope_items_r4b.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["item", "source_id", "n_samples", "has_abstract"])
        w.writerows([x["id"], x["source_id"], x["n_samples"], int(bool(x["abstract"]))] for x in items)
    data = json.dumps({"items": items, "total_sources": total[0], "total_samples": total[1]}, ensure_ascii=False, default=str)
    page = (HERE / "audit_scope_template.html").read_text(encoding="utf-8").replace("__DATA__", data.replace("</", "<\\/"))
    f = out / "PROBE_scope_Hugues.html"
    f.write_text(page, encoding="utf-8")
    print(json.dumps({"file": str(f), "items": len(items), "samples": sum(x["n_samples"] for x in items), "of_unclear": total,
                      "with_abstract": sum(bool(x["abstract"]) for x in items), "KB": f.stat().st_size // 1000}))


if __name__ == "__main__":
    main()
