"""Scope check: is a source (and, where it differs, a sampling feature) a permafrost / active-layer sample, a lake
sample, a marine sample, something else, or unclear?  Deterministic rules only; no model, no network.

The database holds PANGAEA datasets that are not permafrost (lake water, lake sediment, marine cores, caves, European
pollen sites ...), because the harvest filter accepted any dataset that mentioned permafrost somewhere, even only in the
name of the AWI project. Nothing is deleted. This script writes a classification that the counting step reads:

  $PSDB/hpc/out/scope_sources.csv            source_id, scope, evidence  (+ confidence, rules, event counts, samples ...)
  $PSDB/hpc/out/scope_sampling_features.csv  sf_id, scope, evidence ...  only where an event differs from its source
  $PSDB/hpc/out/scope_unclear.jsonl          digest of every unclear source (for a person or hpc/scope_llm.py)
  $PSDB/hpc/out/summary_scope_check.json     counts by scope, by rule, mixed sources, examples

scope = permafrost_or_active_layer | lake | marine | other | unclear
  permafrost_or_active_layer  frozen ground, ground ice, active layer / soil above permafrost, subsea permafrost
  lake                        lake water, lake sediment, lake ice (also thermokarst lakes: a lake core is not permafrost)
  marine                      sea water, seabed sediment, marine cores (CTD, multicorer, ship campaigns ...)
  other                       cave, glacier ice, atmosphere, river, heat flow, fallout, lowland sites far from permafrost,
                              or a mixture of several non-permafrost kinds
  unclear                     no decisive evidence, conflicting evidence, or a mixture of permafrost and non-permafrost

How the rules work (every hit is a named rule with a weight; the evidence column lists the hits)
- PANGAEA datasets are read from harvest_databases/raw/pangaea/<id>/data.tab (header) and metainfo_es.xml: title,
  abstract, comment, keywords, the publication the data supplement, file name, parameter names, and for EVERY event:
  device, label and optional label, location, comment, basis (ship / expedition), campaign, LAKE WATER DEPTH, latitude,
  elevation.
- Text cues carry a weight per field: what the sample IS (title, the first sentence of the abstract, parameter names,
  device, the event's own comment, keywords that name the material) counts fully; what the study is about (rest of the
  abstract, keywords, comment, related paper) can add at most 2 to a class, because almost every abstract from the Arctic
  mentions permafrost. The project name in the header ("Permafrost Research ... AWI_PerDyn"), journal names and words
  like "permafrost region" are deliberately NOT evidence: they made lake cores and lake-water databases look like permafrost.
- Each event is judged on the dataset cues plus its own cues. A source is judged on its events: one class holding at
  least 80 % of the decided events wins (several non-permafrost kinds together make "other"); permafrost and
  non-permafrost events together make the source unclear. In multi-event datasets every decided event that differs from
  its source gets a row in scope_sampling_features.csv, so counts follow the sampling feature.
- A class needs a score of at least 3 and a lead of at least 1 over the best other class; otherwise: unclear.
- Sources that are not PANGAEA datasets (compilations, later harvests) are judged on their citation and note; the four
  loaded compilations are named explicitly.
- Decisions that a person (or a reviewed model pass) makes live in hpc/scope_overrides.csv (id = a source_id or an sf_id,
  scope, note) and win over the rules on every rerun; the rule result stays in the column rule_scope.
- decisions of the authors of 2026-10-29: whole sources in hpc/scope_overrides.csv (D01, D02,
  D02b, D03, D05, D07, D08, D11, D14); splits by feature in EVENT_SCOPE (D03 labels, D08, D13, D16), UNFROZEN_HOLES (D12) and OBU_SPLIT
  (D10, reads hpc/out/site_obu_extent.csv); by sample in SAMPLE_SCOPE (D04, D06, D09, D15); the borehole rule R01-R04 in borehole_rule.
- Confidence: high = winner >= 5 and lead >= 3, medium = winner >= 4 and lead >= 2, else low. review = yes marks a decided
  source that is low-confidence or has a rival class scoring 3 or more (rival_score): look at those first. 'unclear'
  sources are the ones for hpc/scope_llm.py.

Run: python hpc/scope_check.py [--db PATH | --no-db] [--raw DIR] [--out DIR] [--overrides CSV] [--limit N] [--only ID,ID]
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

PF = "permafrost_or_active_layer"
SCOPES = (PF, "lake", "marine", "other", "unclear")
CATS = ("pf", "lake", "marine", "other")
CAT_SCOPE = {"pf": PF, "lake": "lake", "marine": "marine", "other": "other"}
SCOPE_CAT = {v: k for k, v in CAT_SCOPE.items()}
MIN_SCORE, MARGIN, DOMINANCE, MIN_DECIDED_SHARE = 3, 1, 0.8, 0.5
# permafrost exposures: every dataset from these places is about frozen ground; research stations host water and biology too
PF_SITES = (r"bykovsk\w*|muostakh|kurungnakh|mamontov\w*|duvanny|batagay|oyogos|buor[- ]?khaya|lyakhovsk\w*|sobo[- ]sise|"
            r"ebe[- ]sise|khardang|stekolny|cape sabler|qikiqtaruk|komakuk|kolyma lowland|yukon coastal plain")
PF_STATIONS = r"samoylov|samoilov|kytalyk|pokhodsk|tumatskaya|sagastyr|tuktoyaktuk|herschel"
JOURNALS = (r"permafrost and periglacial processes|arctic, antarctic,? and alpine research|polar research|polar biology|"
            r"reports on polar and marine research|berichte zur polarforschung|polarforschung|arctic and alpine research")
# parameter names that describe the site or its class (PeRL: "Ground ice content, description", "State of permafrost")
DESCRIPTOR = re.compile(r"description|state of|zone|ecoregion|region|class\b|deposit type|category", re.I)

# ------------------------------------------------------------------------------------------------ the rules
# rule(id, category, {field: weight}, regex, skip_if=ids). Dataset fields: title abstract comment keywords related
# filename params kw_db kw_core. Event fields: ev_device ev_comment ev_label ev_loc ev_basis ev_campaign. A rule counts
# once per unit (its heaviest matching field); a rule with skip_if is dropped when one of those rules hit in the same
# field (one mention is not counted twice). CONTEXT fields describe the study, not the sample: together they add at most
# CONTEXT_CAP to a class. kw_db and kw_core are the keywords read as sample-type tags (database names, ground-ice terms).
RULES = []
CONTEXT = {"abstract", "keywords", "comment", "related", "filename"}
CONTEXT_CAP = 2


def rule(rid, cat, weights, rx, skip_if=()):
    RULES.append((rid, cat, weights, re.compile(rx, re.I), tuple(skip_if)))


# -- permafrost / active layer
# what the sample IS: frozen ground material and ground ice (keywords count here too: authors tag the material)
rule("pf_core", "pf", {"title": 5, "abstract_head": 3, "ev_comment": 3, "kw_core": 3, "abstract": 3, "comment": 3, "filename": 2, "ev_label": 1,
                       "related": 1},
     r"ice[- ]wedges?|wedge[- ]ice|ground[- ]ice|massive[- ](ground[- ])?ice|tabular ice|yedoma|edoma|ice complex|"
     r"segregat\w* ice|pore ice|texture ice|cryostruct\w*|cryolith\w*|cryoturbat\w*|cryosol|gelisol|"
     r"permafrost (core|sample|sediment|deposit|soil|peat|borehole|drill|table|layer)|"
     r"frozen (ground|soil|sediment|core|deposit|peat)|ice lens|ice content|excess ice")
# states and landforms of permafrost terrain (a keyword like "active layer" tags the study, not the sample)
rule("pf_state", "pf", {"title": 4, "params": 4, "ev_comment": 3, "abstract_head": 3, "abstract": 2, "comment": 2, "keywords": 2, "filename": 1},
     r"active[- ]layer|thaw[- ]depth|depth of thaw|\bpalsas?\b|lithalsa|thaw slump|retrogressive thaw")
rule("pf_pingo", "pf", {"title": 3, "ev_comment": 2, "kw_core": 2, "abstract": 2, "comment": 2, "ev_label": 1},
     r"\bpingos?\b")                      # EPD site notes often name Pleistocene pingo scars: weaker than the core terms
# the word permafrost; "permafrost region/zone" describes where a lake or river is, not what was sampled
rule("pf_term", "pf", {"title": 3, "abstract": 2, "keywords": 2, "comment": 2, "ev_comment": 2, "related": 1,
                       "filename": 1, "ev_label": 1},
     r"permafrost(?![- ](regions?|zones?|areas?|landscapes?|catchments?|watersheds?|environments?|terrain))|periglacial|"
     r"talik|ice[- ]rich|ice vein|buried ice|cryogenic|ice[- ]bonded", skip_if=("pf_core", "pf_state"))
rule("pf_subsea", "pf", {"title": 6, "abstract": 4, "keywords": 4, "comment": 4},
     r"(subsea|submarine|submerged|offshore|nearshore|coastal)\s+permafrost|permafrost[^.]{0,50}(shelf|offshore|seabed)")
rule("pf_drained", "pf", {"title": 3, "ev_comment": 3, "abstract": 2, "comment": 2},
     r"drained|former lake|old lake|ancient lake|\balas(es)?\b")
rule("pf_soft", "pf", {"title": 2, "params": 2, "abstract": 1, "keywords": 1, "comment": 1, "ev_comment": 1, "related": 1},
     r"thermokarst|polygon(al|s)?\b|tundra soils?|arctic soils?|\bthaw\w*|\bfrozen\b|freez\w+|syngenetic|epigenetic|"
     r"soil profile|soil pit|pedon|peat plateau")
rule("pf_site", "pf", {"title": 2, "ev_label": 2, "ev_loc": 2, "ev_comment": 1, "comment": 1, "abstract": 1, "keywords": 1,
                       "filename": 1}, PF_SITES)
rule("pf_station", "pf", {"title": 1, "ev_label": 1, "ev_loc": 1}, PF_STATIONS)
rule("pf_param_ice", "pf", {"params": 4},
     r"ice content|ice type|visible ice|ice saturation|cryostruct|excess ice|ice, (volume|gravi)|thaw depth|"
     r"density, bulk, permafrost")
rule("pf_param_state", "pf", {"params": 1, "params_desc": 1}, r"state of permafrost|ground ice|active layer")
rule("pf_param_soil", "pf", {"params": 1},
     r"soil (horizon|type|composition|moisture|water|comp)|depth, soil|ph, soil|\bpeat\b|soil hori")
rule("pf_dev_perm", "pf", {"ev_device": 3}, r"permafrost|sipre|frozen")
rule("pf_dev_field", "pf", {"ev_device": 2},
     r"ice drill|hand ice|soil pit|soil profile|soil corer|soil sample|outcrop|exposure|coastal section|profile sampling|"
     r"geological profile|geological sample|chain saw|temperature lance|hatchet|hammer|spade|shovel|monolith|"
     r"metal boxes|\bcsaw\b|auger|thermal drill|jackhammer")
rule("pf_dev_peat", "pf", {"ev_device": 1}, r"peat|russian (peat )?(corer|sampler)|hiller|dachnowski|instorf|geonor|wardenaar")
rule("pf_context", "pf", {"ev_basis": 1, "ev_device": 1}, r"awi arctic land expedition|sampling on land|sampling/measurement on land")

# -- lake
rule("lake_depth_attr", "lake", {}, r"x")                      # event attribute LAKE WATER DEPTH (added in code)
rule("lake_db", "lake", {"kw_db": 3}, r"siblake|paleolake|palaeolake|lando\b")
rule("lake_aquatic", "lake", {"title": 4, "abstract_head": 3, "ev_comment": 1},
     r"freshwater|\bponds?\b|zoobenthos|zooplankton|phytoplankton|limnetic|littoral|macroinvertebrate|"
     r"aquatic (communit|organism|invertebrate|plant)")
rule("lake_dev", "lake", {"ev_device": 3}, r"lake|uwitec|kajak|mackereth|limnos|glew\b|hongve")
rule("lake_dev_core", "lake", {"ev_device": 1},
     r"composite core|compcore|livingstone|piston corer|gravity corer|ekman|freeze corer|kullenberg|sediment corer")
rule("lake_title", "lake", {"title": 3, "abstract_head": 3, "abstract": 2, "keywords": 2, "comment": 2, "related": 1, "filename": 1},
     r"lake sediments?|lacustrine|limnolog\w*|lake water|lake ice|lake cores?|lake basin|lake bottom|crater lake|"
     r"lake (record|sequence|profile|system)s?|(in|from|of) (a |the )?(small |thermokarst |tundra |arctic )?lakes?\b|"
     r"thermokarst lake (sediment|core|water|deposit)")
rule("lake_comment", "lake", {"ev_comment": 3},
     r"centre of (the )?lake|center of (the )?lake|lake size|lake depth|(^|\. )lake\.|lake bottom|lake deposit|"
     r"lacustrine|limnolog|in (the )?lake\b|lake coring|lake sediment")
rule("lake_word", "lake", {"title": 2, "abstract": 1, "keywords": 1, "comment": 1, "related": 1, "ev_label": 2, "ev_loc": 1,
                           "ev_comment": 1},
     r"\blakes?\b|\blago\b|\blac\b|\bozero\b|\bnuur\b|\bjärv|\btj[äa]rn", skip_if=("lake_title", "lake_comment"))
rule("lake_basis", "lake", {"ev_basis": 3, "ev_campaign": 1}, r"drilling in lake|sampling.{0,12}lake|elgygytgyn|lake")
rule("lake_params", "lake", {"params": 1},
     r"pediastrum|botryococc|diatom|chironomid|cladocer|ostracod|secchi|chlorophyll|limnocythere|cytherissa|candona")
rule("water_col_lake", "lake", {"ev_device": 1, "params": 1},
     r"\bctd\b|ctd[- ]|water sampler|depth, water|pressure, water|temperature, water|salinity|turbidity|fluorescence")

# -- marine
rule("marine_dev", "marine", {"ev_device": 3},
     r"rosette|multi(ple)? ?corer|\bmuc\b|box ?corer|giant box|kasten|trawl|dredge|niskin|van veen|tv[- ]?grab|plankton|"
     r"bottom sampler")
rule("marine_ctd", "marine", {"ev_device": 2, "params": 1}, r"\bctd\b|ctd[- ]|depth, water|pressure, water|salinity")
rule("marine_dev_weak", "marine", {"ev_device": 1}, r"water sampler|bottle|\bgrab\b|smith|jumbo|gravity corer|piston corer")
rule("marine_vessel", "marine", {"ev_basis": 3, "ev_campaign": 2},
     r"polarstern|heincke|hudson|healy|vereshchagin|merian|\bsonne\b|\bmeteor\b|\boden\b|akademik|professor |ccgs|uscgc|"
     r"r/v |\brv \b|^(ps|ark|hly|he|hud|msm|so|amk)[-_ ]?\d")
rule("marine_title", "marine", {"title": 3, "abstract_head": 3, "abstract": 2, "keywords": 2, "comment": 2, "related": 1, "ev_comment": 2, "filename": 1},
     r"marine(?! (terrace|isotope|plain|transgression))|\bocean\w*|seabed|sea[- ]?floor|sea[- ]bed|offshore|nearshore|"
     r"continental (shelf|slope)|\bshelf\b|fjord|submarine(?! permafrost)|seawater|sea water|benthic|pelagic|hydrograph\w*")
rule("marine_word", "marine", {"title": 2, "abstract": 1, "keywords": 1, "comment": 1, "ev_comment": 1, "ev_loc": 1},
     r"\bsea\b(?! level)|\bbay\b|lagoon|\bgulf\b|\bstrait\b|coastal waters|black sea|baltic", skip_if=("marine_title",))
rule("marine_params", "marine", {"params": 1},
     r"foraminifer|planktic|benthic|coccolith|\bird\b|ice[- ]rafted|alkenone|dinoflagellate|radiolari|"
     r"height above sea floor|nitrate|phosphate|silicate|suspended particulate|oxygen")

# -- other (not permafrost, not lake, not marine)
rule("other_glacier", "other", {"title": 3, "abstract": 2, "keywords": 2, "comment": 1},
     r"glaciers?\b|\bfirn\b|ice[- ]sheet|ice cap|\bepica\b|\bngrip\b|\bgrip\b|greenland ice|snow pit")
rule("other_icecore", "other", {"title": 1}, r"ice core")
rule("other_cave", "other", {"title": 3, "abstract": 2, "keywords": 2, "filename": 1, "ev_comment": 2},
     r"stalagmite|stalactite|speleothem|\bcave\b")
rule("other_atmos", "other", {"title": 2, "abstract": 1, "keywords": 1},
     r"\bair\b|atmospher\w*|aerosol|precipitation|rainfall|\brain\b|snowfall|\bfog\b|eddy|flux tower")
rule("other_river", "other", {"title": 2, "abstract": 1, "keywords": 1, "ev_device": 2},
     r"\brivers?\b|\bstreams?\b|fluvial|riverine|discharge|suspended (particulate|sediment)|gauge sampler|sampling river")
rule("other_misc", "other", {"title": 3, "abstract": 2, "keywords": 2},
     r"heat flow|fallout|137cs|90sr|chernobyl|slope failure|rockfall|landslide|avalanche|earthquake|volcan\w*")
rule("other_veg", "other", {"title": 1, "ev_device": 2},
     r"vegetation|plant community|species composition|biomass|ndvi|reindeer|grazing")

RULE_CAT = {r[0]: r[1] for r in RULES}
RULE_CAT.update({"other_lat45": "other", "other_lat50": "other"})


# ------------------------------------------------------------------------------------------ PANGAEA reading
def read_head(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    head = text.split("*/\n", 1)[0]
    meta, key = {}, None
    for line in head.splitlines()[1:]:
        if line.startswith("\t") and key:
            meta[key].append(line.strip())
        elif ":\t" in line:
            key, val = line.split(":\t", 1)
            meta[key] = [val.strip()]
    return meta


def xml_bits(path):
    """title, abstract, comment, file name from metainfo_es.xml (empty strings when absent or unreadable)."""
    out = {"title": "", "abstract": "", "comment": "", "filename": ""}
    if not path.exists():
        return out
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return out
    local = lambda el: el.tag.rsplit("}", 1)[-1]
    for ch in root:                                              # top level only: event comments are not the dataset's
        t = local(ch)
        if t == "citation":
            out["title"] = next((" ".join(x.itertext()).strip() for x in ch if local(x) == "title"), "")
        elif t in ("abstract", "comment"):
            out[t] = " ".join(ch.itertext()).strip()
        elif t == "technicalInfo":
            out["filename"] = next((e.get("value", "") for e in ch if e.get("key") == "filename"), "")
    return out


def parse_events(meta):
    events = []
    for e in meta.get("Event(s)", []):
        parts = [p.strip() for p in e.split(" * ")]
        full = parts[0]
        d = {"label": re.sub(r"\s*\(.*\)$", "", full).strip(), "full": full,
             "optional": (re.search(r"\((.*)\)$", full) or [None, ""])[1]}
        for p in parts[1:]:
            if ": " in p:
                k, v = p.split(": ", 1)
                d[k.strip().upper()] = v.strip()
        events.append(d)
    return events


def to_float(v):
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", str(v or ""))
    return float(m.group(1)) if m else None


def read_pangaea(pdir):
    """Everything the rules look at for one raw dataset directory; None when there is no data.tab."""
    f = pdir / "data.tab"
    if not f.exists():
        return None
    meta = read_head(f)
    xb = xml_bits(pdir / "metainfo_es.xml")
    cit_lines = meta.get("Citation", [])
    cit = cit_lines[0] if cit_lines else ""
    m = re.search(r"\(\d{4}\):\s*(.*?)\s*(\[dataset[^\]]*\]|\.\s*PANGAEA|$)", cit)
    params, descriptors = [], []                       # measured/described properties vs site descriptors
    for p in meta.get("Parameter(s)", []):
        name = re.sub(r"\s*[\[(].*$", "", p.split(" * ")[0]).strip()
        if name:
            (descriptors if DESCRIPTOR.search(name) else params).append(name)
    # the publication this dataset supplements ("In supplement to: ...") is a continuation line of the Citation field
    related = " ".join(cit_lines[1:] + meta.get("Related to", []) + meta.get("Supplement to", []))
    related = re.sub(JOURNALS, " ", re.sub(r"https?://\S+", "", related), flags=re.I)
    keywords = " ; ".join(meta.get("Keyword(s)", []))
    abstract = (" ".join(meta.get("Abstract", [])) or xb["abstract"])[:4000]
    return {"title": xb["title"] or (m.group(1) if m else cit[:200]), "abstract": abstract,
            "abstract_head": re.split(r"(?<=[a-z\)])\.\s", abstract, maxsplit=1)[0][:300],   # what the dataset contains
            "comment": (" ".join(meta.get("Comment", [])) or xb["comment"])[:3000],
            "keywords": keywords, "kw_db": keywords, "kw_core": keywords, "related": related[:1500], "filename": xb["filename"],
            "params": " | ".join(params), "params_desc": " | ".join(descriptors), "events": parse_events(meta)}
    # the "Project(s)" header is read by nobody on purpose: it names the AWI permafrost project on lake cores too


# ----------------------------------------------------------------------------------------------- decisions
class Hit:
    __slots__ = ("rid", "cat", "w", "field", "text")

    def __init__(self, rid, cat, w, field, text):
        self.rid, self.cat, self.w, self.field, self.text = rid, cat, w, field, text


def rule_matches(fields):
    """{rule id: Hit} for the given fields: each rule keeps its heaviest matching field."""
    out = {}
    for rid, cat, weights, rx, _ in RULES:
        best = None
        for field, w in weights.items():
            txt = fields.get(field) or ""
            m = rx.search(txt) if txt else None
            if m and (best is None or w > best.w):
                best = Hit(rid, cat, w, field, m.group(0)[:40])
        if best:
            out[rid] = best
    if fields.get("ev_attr_lake_depth"):
        out["lake_depth_attr"] = Hit("lake_depth_attr", "lake", 3, "event", "LAKE WATER DEPTH " + fields["ev_attr_lake_depth"][:12])
    return out


def finalize(matches):
    """Rules that supersede each other, then the cap on what the study's context can add to one class -> [Hit]."""
    hits = []
    for rid, cat, weights, rx, skip_if in RULES:
        h = matches.get(rid)
        if h and not any(s in matches and matches[s].field == h.field for s in skip_if):
            hits.append(Hit(h.rid, h.cat, h.w, h.field, h.text))
    used = Counter()                                           # the study's context cannot make a class on its own
    for h in sorted(hits, key=lambda h: -h.w):
        if h.field in CONTEXT:
            h.w = min(h.w, max(CONTEXT_CAP - used[h.cat], 0))
            used[h.cat] += h.w
    return [h for h in hits if h.w > 0]


def apply_rules(fields):
    return finalize(rule_matches(fields))


def merge(a, b):
    """Dataset-level and event-level matches of one event: per rule, the heavier hit."""
    out = dict(a)
    for rid, h in b.items():
        if rid not in out or h.w > out[rid].w:
            out[rid] = h
    return out


def geo_hits(lat, elev, lon, scores):
    """Terrestrial sites far south of the permafrost zone (not high mountains, not the Tibetan Plateau) are 'other'."""
    if lat is None or scores.get("lake", 0) >= 2 or scores.get("marine", 0) >= 2:
        return []
    high = (elev is not None and elev > 2000) or (lon is not None and 70 <= lon <= 110 and 25 <= lat <= 42)
    if lat < 45 and not high:
        return [Hit("other_lat45", "other", 3, "geo", f"lat {lat:.1f}")]
    if lat < 50 and not high:
        return [Hit("other_lat50", "other", 2, "geo", f"lat {lat:.1f}")]
    return []


def score(hits):
    s = Counter()
    for h in hits:
        s[h.cat] += h.w
    return s


def decide(hits):
    """-> (scope, confidence, {cat: score}). A class needs >= 3 and a lead of >= 1 over every other class."""
    s = score(hits)
    pf = s["pf"]
    (best, bcat), (second, _) = sorted(((s[c], c) for c in ("lake", "marine", "other")), reverse=True)[:2]
    scope, win, lead = "unclear", 0, 0
    if pf >= MIN_SCORE and pf >= best + MARGIN:
        scope, win, lead = PF, pf, pf - best
    elif best >= MIN_SCORE and best >= pf + MARGIN and best >= second + MARGIN:
        scope, win, lead = CAT_SCOPE[bcat], best, min(best - pf, best - second)
    conf = "none" if scope == "unclear" else "high" if win >= 5 and lead >= 3 else "medium" if win >= 4 and lead >= 2 else "low"
    return scope, conf, {c: s[c] for c in CATS}


def hit_text(hits, cat, n=4):
    hs = sorted((h for h in hits if h.cat == cat), key=lambda h: -h.w)[:n]
    return "; ".join(f"{h.field}:{h.text}" for h in hs)


def evidence_for(scope, hits, scores, extra=""):
    """'pf 6: title:ice wedge; ... | lake 1: ...' winning class first, then the classes that scored."""
    order = [SCOPE_CAT[scope]] if scope in SCOPE_CAT else []
    order += [c for c in sorted(CATS, key=lambda c: -scores[c]) if c not in order and scores[c] > 0]
    parts = [f"{c} {scores[c]}: {hit_text(hits, c)}" for c in order[:3]] or ["no rule matched"]
    return " | ".join(parts) + (f" | {extra}" if extra else "")


def dataset_fields(ds):
    return {k: ds.get(k, "") for k in ("title", "abstract", "abstract_head", "comment", "keywords", "kw_db", "kw_core",
                                       "related", "filename", "params", "params_desc")}


def event_fields(e):
    return {"ev_device": e.get("METHOD/DEVICE", ""), "ev_comment": e.get("COMMENT", ""),
            "ev_label": f"{e.get('label', '')} {e.get('optional', '')}", "ev_loc": e.get("LOCATION", ""),
            "ev_basis": e.get("BASIS", ""), "ev_campaign": e.get("CAMPAIGN", ""),
            "ev_attr_lake_depth": e.get("LAKE WATER DEPTH", "")}


def judge(matches, e=None):
    """Hits and decision for one unit: rule matches of the dataset (merged with one event's)."""
    hits = finalize(matches)
    if e is not None:
        hits += geo_hits(to_float(e.get("LATITUDE")), to_float(e.get("ELEVATION")), to_float(e.get("LONGITUDE")), score(hits))
    sc, conf, scores = decide(hits)
    return hits, sc, conf, scores


def classify_pangaea(ds):
    """-> dict(scope, confidence, evidence, rules, events=[(event, scope, conf, scores, hits)], counts)"""
    dm = rule_matches(dataset_fields(ds))                           # the dataset's text is matched once, not per event
    ev_res = []
    for e in ds["events"]:
        em = rule_matches(event_fields(e))
        hits, sc, conf, scores = judge(merge(dm, em), e)
        # An event whose OWN cues are decisive for another class (a core taken under lake water in a dataset titled "yedoma
        # and thermokarst deposits") is judged on its own cues plus the dataset cues of that class: that is how a mixed
        # dataset is split into permafrost exposures and lake cores.
        own_sc, _, _ = decide(finalize(em))
        if own_sc != "unclear" and own_sc != sc:
            keep = {rid: h for rid, h in dm.items() if h.cat == SCOPE_CAT[own_sc]}
            hits2, sc2, conf2, scores2 = judge(merge(keep, em), e)
            if sc2 == own_sc:
                hits, sc, conf, scores = hits2, sc2, conf2, scores2
        ev_res.append((e, sc, conf, scores, hits))
    if not ev_res:
        hits, sc, conf, scores = judge(dm)
        return {"scope": sc, "confidence": conf, "evidence": evidence_for(sc, hits, scores, "no events in the header"),
                "rules": sorted({h.rid for h in hits}), "events": [], "counts": Counter(), "scores": scores}
    counts = Counter(r[1] for r in ev_res)
    n = len(ev_res)
    decided = {k: v for k, v in counts.items() if k != "unclear"}
    n_dec = sum(decided.values())
    scope = "unclear"
    if n == 1:
        scope = ev_res[0][1]
    elif n_dec and n_dec / n >= MIN_DECIDED_SHARE:
        pf = decided.get(PF, 0)
        if pf / n_dec >= DOMINANCE:
            scope = PF
        elif (n_dec - pf) / n_dec >= DOMINANCE:                     # all non-permafrost: one kind, or a mixture = other
            kind, k_n = Counter({k: v for k, v in decided.items() if k != PF}).most_common(1)[0]
            scope = kind if k_n / (n_dec - pf) >= DOMINANCE else "other"
    rep = next((r for r in ev_res if r[1] == scope), ev_res[0])      # a representative event for the evidence text
    confs = [r[2] for r in ev_res if r[1] == scope]
    conf = "none" if scope == "unclear" else ("high" if all(c == "high" for c in confs) else
                                              "low" if "low" in confs else "medium")
    split = ", ".join(f"{k} {v}" for k, v in counts.most_common())
    ev = evidence_for(scope, rep[4], rep[3], f"{n} events: {split}" if n > 1 else "")
    return {"scope": scope, "confidence": conf, "evidence": ev, "rules": sorted({h.rid for r in ev_res for h in r[4]}),
            "events": ev_res, "counts": counts, "scores": rep[3]}


# ----------------------------------------------------------------------------------- non-PANGAEA sources
KNOWN = {
    "src:bolin:palmtag-2022-pedon-1": "Palmtag et al. 2022, pedons of the northern permafrost region (hpc/compilations_adapter.py)",
    "src:zenodo:18483492": "PermHg V1.0, mercury in permafrost regions, soil_hg.csv only (hpc/compilations_adapter.py)",
    "src:pangaea:940078": "IRYP v2, Database of Ice-Rich Yedoma Permafrost (hpc/compilations_adapter.py)",
    "src:essd:essd-2022-144-supplement": "Karjalainen et al. 2022, ground-ice grid cells VIC/GIC (hpc/compilations_adapter.py)",
}


def classify_text_source(row):
    """A source that is not a PANGAEA dataset: judged on citation + note + local copy name only."""
    if row["source_id"] in KNOWN:
        return {"scope": PF, "confidence": "high", "evidence": "named permafrost compilation: " + KNOWN[row["source_id"]],
                "rules": ["known_compilation"], "events": [], "counts": Counter(), "scores": {}}
    text = " ".join(str(row.get(k) or "") for k in ("citation", "note", "handle_or_url", "local_copy"))
    hits, sc, conf, scores = judge(rule_matches({"title": text}))
    if sc != "unclear" and conf == "high":
        conf = "medium"                                              # a citation alone is thin evidence
    return {"scope": sc, "confidence": conf, "evidence": evidence_for(sc, hits, scores, "citation and note only"),
            "rules": sorted({h.rid for h in hits}), "events": [], "counts": Counter(), "scores": scores}


def pangaea_id(source_id, doi):
    m = re.fullmatch(r"src:pangaea:(\d+)", source_id or "") or re.search(r"PANGAEA\.(\d+)$", doi or "", re.I)
    return m.group(1) if m else None


# --------------------------------------------------------------------------------------------- database
def load_db(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    sources = [dict(r) for r in c.execute("SELECT source_id, source_type, doi, citation, year, handle_or_url, local_copy, "
                                          "is_compilation, note FROM source ORDER BY source_id")]
    n_meas = dict(c.execute("SELECT source_id, COUNT(*) FROM measurement GROUP BY 1").fetchall())
    n_smp = dict(c.execute("SELECT source_id, COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' "
                           "GROUP BY 1").fetchall())
    src_sf = defaultdict(set)
    for r in c.execute("""SELECT DISTINCT m.source_id, COALESCE(s.sf_id, i.sf_id, m.sf_id) AS sf_id FROM measurement m
                          LEFT JOIN sample s ON s.sample_id = m.sample_id
                          LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)"""):
        if r[1]:
            src_sf[r[0]].add(r[1])
    sf_label = dict(c.execute("SELECT sf_id, label_as_given FROM sampling_feature").fetchall())
    c.close()
    return sources, n_meas, n_smp, src_sf, sf_label


def load_overrides(path):
    """hpc/scope_overrides.csv: id (a source_id or an sf_id), scope, note -> {id: (scope, note)}. Bad rows are refused."""
    out = {}
    path = Path(path)
    if not path.exists():
        return out
    with open(path, newline="", encoding="utf-8-sig") as f:
        for n, r in enumerate(csv.DictReader(f), start=2):
            key, scope = (r.get("id") or "").strip(), (r.get("scope") or "").strip()
            if not key or key.startswith("#"):
                continue
            if not (key.startswith("src:") or key.startswith("sf:")) or scope not in SCOPES:
                sys.exit(f"{path} line {n}: id must start with src: or sf:, scope one of {SCOPES}; got {key!r}, {scope!r}")
            out[key] = (scope, (r.get("note") or "").strip())
    return out


def digest(sid, title, ds, res):
    """What a person or the model needs to settle an unclear source."""
    if not ds:
        return {"source_id": sid, "title": title, "abstract": "", "comment": "", "keywords": "", "related": "", "params": "",
                "n_events": 0, "events": [], "rule_evidence": res["evidence"]}
    return {"source_id": sid, "title": title, "abstract": ds["abstract"][:1500], "comment": ds["comment"][:600],
            "keywords": ds["keywords"][:300], "related": ds["related"][:300], "params": ds["params"][:600],
            "n_events": len(ds["events"]),
            "events": [{k: (e.get(k) or "")[:120] for k in ("label", "optional", "LOCATION", "METHOD/DEVICE", "COMMENT",
                                                          "BASIS", "LAKE WATER DEPTH")} for e in ds["events"][:6]],
            "rule_evidence": res["evidence"]}


# ------------------------------------------------------------------------- sample level (audit fixes 2026-10-16)
# Samples whose own material or tag puts them outside the scope of their sampling feature: reference water or surface ice
# (MAT_WATER_REF: snow, rain, river, lake, sea water, glacier ice) and samples a loader tagged '[scope:out:<kind>: reason]' in
# sample.note (literature tables of stream, lake or marine material; sites whose source says permafrost is absent).
# Written to scope_samples.csv; dashboard/count_compilation.py and hpc/figures/export_bundle.py read it.
SCOPE_TAG = re.compile(r"\[scope:out:(lake|marine|water|other)(?::\s*([^\]]*))?\]", re.I)
TAG_SCOPE = {"lake": "lake", "marine": "marine", "water": "other", "other": "other"}
# whole sources the authors keep as they are whatever their samples say (Treat et al. peat cores, decision of the authors, 2026-10-16: "keep all cores")
KEEP_ALL_SAMPLES = {"src:pangaea:863695"}
# Yukon open test pits whose log gives the moisture of the material and mentions nothing frozen (4,658 samples): an inference,
# not a statement of the source. Held back until the authors decides (asked 2026-10-16); the 158 samples whose log says unfrozen apply.
APPLY_OPEN_PIT_RULE = False

# ------------------------------------------------------------------------- feature level (decisions of the authors 2026-10-21)
# The borehole rule (decisions 1A and 2A) for the Yukon geotechnical database and GSC OF 4924, per borehole or test pit, from the
# frozen state of its OWN intervals: any interval frozen or partially frozen (seasonal frost excepted) -> in, no row written; no frozen
# interval but the log says unfrozen or seasonal frost only -> out ('other'); ground logged without any frozen state -> 'unclear'
# (kept in the database and the atlas, not in the headline); nothing logged -> unchanged. It replaces the open-pit inference above.
BOREHOLE_RULE_SOURCES = ("src:yukon:permafrost-geotech", "src:gsc:of4924", "src:adc:A2P55DJ80",   # + Bethel geotechnical reports (2026-11-06)
                         "src:ntgs:2022-002")   # + NTGS synthesis (E. Makopoulou Q1, 2026-11-14: the same rule for all datasets)
YUKON_SRC, OF4924_SRC = BOREHOLE_RULE_SOURCES[:2]
# holes the rule would mark that a person kept in the permafrost scope: (source, sampling-feature label) -> why. The label, not the
# opaque sf_id, so that the exception survives a rebuild.
BOREHOLE_RULE_KEEP = {("src:ntgs:2022-002", "2.45-1-10"): "PI 2026-11-05: 2.7 m organic log, 'increased ice content with depth'; "
                                                         "logged unfrozen, but the ice it describes is evidence of permafrost"}
# (R6 2026-10-29, R02) the Yukon soil log writes 'SILT (ML), brown, frozen (seasonal)' (543-1340, 543-1341): a layer the log names seasonal
SEASONAL_RX = re.compile(r"seasonal\w*\s*(?:frost|frozen)|seasonally\s*frozen|frozen at (?:the )?surface|frozen\s*\(seasonal")
GENERIC_SEASONAL = "the documentation says seasonal frost may be included"      # on every Yukon PF_PERMAFROST_DESC row: no evidence
PF_WORD_RX = re.compile(r"(?<![a-z-])permafrost\b")
NO_PF_RX = re.compile(r"\bno\s+(?:sign\s+of\s+|evidence\s+of\s+)?permafrost|permafrost\s+(?:was\s+)?not\s+(?:encountered|observed|present|"
                      r"found|detected)|non-?permafrost|permafrost\s+absent")  # as hpc/yukon_adapter.py NO_PF_RX, + the loader's site note
NO_PF_I_RX = re.compile(NO_PF_RX.pattern, re.I)
OUT_UNFROZEN_M = 2.0            # an unfrozen record reaching this depth is below any active layer of the region
OUT_BELOW_SEASONAL_M = 1.0      # a log that names seasonal frost and goes on this far below it without frozen ground
# decision of the authors, 2026-10-23 (decision 1a): in a hole drilled in winter, a frozen record that starts at the surface and ends within SURFACE_M (OF 4924
# puts its surface ice description on a 0-0.08 m record) is seasonal frost, not permafrost. (1b, authors: no - a sample inside an interval
# logged unfrozen below permafrost stays in.) Winter = November to April. decision of the authors, 2026-10-23, option (ii): a winter hole whose only frozen
# record is that surface one is 'seasonal frost only' and goes out when its log goes on OUT_BELOW_SEASONAL_M deeper (about 3,400
# OF 4924 holes, 18,600 samples, measured on the test database), even where the deeper log is silent.
# decision of the authors, 2026-10-24 (round 4, decision 1b): the limit is 1.0 m (winter frost in Mackenzie Valley mineral soils commonly reaches 1-2 m by
# February; TEM13 0.61 m, 72C-104 0.7 m and 714B15 0.84 m slipped through at 0.5 m), and a record counts by where it ENDS: the old
# start test (top <= 0.05 m) let a record with a blank top (645B6) or one starting at 0.08 m (641C1) escape.
# (R6 2026-10-29, decision R04 add_october) October counts as a winter month: the surface of these regions freezes back from late September
WINTER_MONTHS = {10, 11, 12, 1, 2, 3, 4}
SURFACE_M = 1.0
# decision of the authors, 2026-11-05 (E. Makopoulou's comments): option (ii) above is withdrawn. A winter hole whose only frozen record is the surface one no
# longer goes out for 'seasonal frost only' (about 3,400 OF 4924 holes come back): the surface record is still not evidence of
# permafrost for the hole, but the hole stays in unless its log shows unfrozen ground below the active layer or water (the rules
# below), or names seasonal frost in words (decision 2a). True restores the rule of 2026-10-23.
WINTER_SURFACE_OUT = False
# decision of the authors, 2026-10-24 (decision 2a): a log that names seasonal frost goes out when it goes on below the seasonal frost without frozen ground
# (Yukon GINT_10010-09: 'seasonally frozen to approximately 1.8 m', sample at 2.8-3.0 m); the OUT_BELOW_SEASONAL_M margin stays for the
# winter surface records, which carry no such statement. (2b) a hole at least WATER_HOLE_M deep with no frozen record whose log names
# free or standing water ('saturated', 'water table', 'free water', 'groundwater') in a record reaching OUT_UNFROZEN_M is unfrozen
# ground (Yukon GINT_13827.1-10, 817-4617). (2c) OF 4924 THAW_DEPTH is not used: it marks where the log changes between thawed and
# frozen ground (summer: top of the frozen ground, within 0.3 m in 748 of 1,160 holes; winter: often its base), not absent permafrost.
# (R6 2026-10-29, decision R01 spellings) the logs also write 'H20 @ 3.4m', 'H2O at ...', 'water @ ...', 'water at ...' and 'seepage' (Yukon 610-11);
# 'wet' alone does NOT count (wet silt can be frozen). The text is lower-cased before the search.
WATER_RX = re.compile(r"\bsaturated\b|water\s*table|free\s+water|ground\s*water|\bh2o\b|\bh20\b|\bwater\s*@|\bwater\s+at\b|\bseepage\b")
NO_WATER_RX = re.compile(r"\bno\s+(?:visible\s+|free\s+)?$|\bnot?\s+\w*\s*$")      # 'no ground water observed', 'no water table encountered'
WATER_NOT_AFTER_RX = re.compile(r"^\s*(?:was\s+|were\s+)?not\s+(?:observed|encountered|present)")
# (R6 2026-10-29, decision R01) Yukon PF_LOCATIONS GW_TABLE (depth to the groundwater table, m; kept verbatim in the occurrence of the
# PF_LOCATIONS row, extra_as_given) counts as water-bearing ground at that depth, under the same hole conditions as the log words
GW_TABLE_MAX_M = 100.0          # a larger value is not a depth below the surface: not used
# (R6 2026-10-29, decision R02 / R01 / R04: the pf_hint guard of hpc/audit/pi_cards_r6.py) a log row that points to frozen ground other than
# seasonal frost, without a frozen_state (GINT_10859-02: 'becoming permafrost below 3.2 m (Vc<5%, Nbe)'), keeps a hole in: words in any
# case, NRC ice codes as printed (upper-case first letter). Read on the row's description and ice description, not the loader's note
# (an OF 4924 note says 'ground-ice description of RECORD_SEQ ...' on every ice row, 'Material Not Frozen' included).
PF_HINT_RX = re.compile(r"(?i:permafrost|possibly\s+frozen|probably\s+frozen|\bice\b)|\bV[xscr]\b|\bVc\s*<|\bN[bf]e?\b|\bNbn\b")
PF_HINT_NOT_RX = re.compile(r"not\s+frozen|unfrozen|thawed", re.I)     # the row itself says unfrozen: its 'ice' is no evidence of frost
HINT_MARGIN_M = 0.05            # a row deeper than the seasonal layer by more than this is 'deeper' (pi_cards_r6.py seasonal_layers)
UNFROZEN_WORD_RX = re.compile(r"not\s+frozen|unfrozen")      # (R02) unfrozen ground in the log's words (lower-cased text)
# (R6 2026-10-29, decision R03 ignore) an OF 4924 'Material Not Frozen' record that ends within MNF_SURFACE_M describes the top few centimetres:
# it is NOT a frozen-state statement for the hole (about 850 holes record nothing else). The hole keeps the rules of a log that never
# states a frozen state (it stays in, SILENT_LOG_UNCLEAR). This was already the outcome; the rule is now explicit in feature_rule_rows.
MNF_SURFACE_M = 0.08
# (verification round 6, 2026-10-29) the rule as it stood before the decisions of 2026-10-29; borehole_rule(r6=False) keeps every hole it took out
WINTER_MONTHS_PRE = {11, 12, 1, 2, 3, 4}
SEASONAL_RX_PRE = re.compile(r"seasonal\w*\s*(?:frost|frozen)|seasonally\s*frozen|frozen at (?:the )?surface")
WATER_RX_PRE = re.compile(r"\bsaturated\b|water\s*table|free\s+water|ground\s*water")
# the Yukon loader's own summary of a test pit ('... with the moisture condition of the material: damp, saturated; no frozen ground')
# lists the moisture words of the whole log at no depth: not a statement about one interval
LOADER_MOIST_RX = re.compile(r"test pit logged to [^;]*?moisture condition of the material:[^;]*;\s*no frozen ground")
WATER_HOLE_M = 3.0


def names_water(t, rx=None):
    for m in (rx or WATER_RX).finditer(t):
        if not NO_WATER_RX.search(t[max(0, m.start() - 12):m.start()]) and not WATER_NOT_AFTER_RX.match(t[m.end():]):
            return True
    return False


def lower_ice(lab):
    return (lab or "").strip().lower() == "ice"


def pf_hint(text):
    """(verification round 6, 2026-10-29) does a log row's own text point to frozen ground other than seasonal frost? Negated permafrost ('no permafrost
    encountered') and rows that call themselves unfrozen do not."""
    if not text:
        return False
    low = text.lower()
    if SEASONAL_RX.search(low) or PF_HINT_NOT_RX.search(low):
        return False
    return bool(PF_HINT_RX.search(NO_PF_I_RX.sub(" ", text)))
# decision of the authors, 2026-10-22, after the OF 4924 examples: a hole whose log never states a frozen state (soil logged, or only a thawed surface record)
# STAYS in the headline; only the out rule applies. True would class those holes 'unclear' (kept in the database, not in the headline).
SILENT_LOG_UNCLEAR = False
# Per-core scope of multi-setting PANGAEA datasets (decision 4A): (source, event-label regex, scope, why). The sub-lake cores of these
# two datasets are logged unfrozen or not at all, so no frozen sub-lake core is taken out.
EVENT_SCOPE = [
    ("src:pangaea:984854", r"_L_\d+$", "lake", "thermokarst lake core (Position 'Thermokarst Lake'), every row logged unfrozen"),
    ("src:pangaea:984854", r"_M_\d+$", "marine", "marine core (Position 'Marine'), logged unfrozen"),
    ("src:pangaea:983965", r"_(?:ETL|WTL)_\d+$", "lake", "core in East or West Twin Lake, thermokarst lakes with taliks (Area column)"),
    ("src:pangaea:983965", r"_(?:EL|SOL)_\d+$", "marine", "core in Elson Lagoon or the semi-open thermokarst lagoon (Area column)"),
    # decision of the authors, 2026-10-21/22: the Kotelny wedges count once, PANGAEA 915953 (Vasil'chuk et al. 2020, the samples) is the original. The 944158
    # row (Vasil'chuk & Vasil'chuk 2022) is a per-generation summary: its d18O 'Current'/'Paleo' values are those of 915953
    ("src:pangaea:944158", r"^Kotelny_Island_2$", "other", "DUPLICATE of PANGAEA 915953: summary row of the same Kotelny ice wedges"),
] + [
    # Treat et al. (863695) cores that are copies of cores published on their own: at least half of their rows have the same depth and dry
    # bulk density at the same place (verification round 3, 2026-10-23). Counted once, from the original, as for Kotelny (decision of the authors, 2026-10-22).
    ("src:pangaea:863695", rf"^{re.escape(core)}$", "other", f"DUPLICATE of PANGAEA {orig}: the same core in the Treat compilation")
    for core, orig in (("Stordalen_1 / KOK-STO-1", "890490"), ("James_Bay_Transect / HOL-JLB-05", "928433"),
                       ("KUJU_PD2 / LAM-KUJ-PD2", "928629"), ("Nuikluk / HUN-N10-2", "927975"), ("Joey_Lake / CAM-JL-15", "928425"),
                       ("Joey_Lake / CAM-JL-17", "890407"), ("James_Bay_Transect / HOL-JLB-06", "928435"), ("Joey_Lake / CAM-JL-5", "928640"),
                       ("Joey_Lake / CAM-JL-7", "928641"), ("Ennadai_Lake / SAN-ENL-1", "890345"), ("Nuikluk / HUN-N10-1", "890186"),
                       ("Selwyn_Lake / SAN-SEL-SL1", "928188"), ("Rogovaya / OKS-ROG-03", "927773"))] + [
    # (source-complete review, 2026-10-27, pangaea_003) Treat et al. core chronologies (863692): cores whose dates (same lab codes) are in their own in-scope
    # PANGAEA dating datasets; counted once, from the original. Matched on the core code at the end of the feature label; the rebuild's scope
    # output is checked for 14 cores tagged.
    ("src:pangaea:863692", rf"(?:^|[ /]){re.escape(core)}$", "other", f"DUPLICATE of PANGAEA {orig}: the same core's dates in the Treat compilation")
    for core, orig in (("CAM-JL-2", "936582"), ("CAM-JL-12", "936585"), ("CAM-JL-15", "935063"), ("CAM-JL-17", "890428"),
                       ("BLY-BUG-99", "740234"), ("PET-PUR-01", "740671"), ("OKS-ROG-02", "934263"), ("OKS-USM-01", "934257"),
                       ("VAL-IND-01", "934259"), ("VAL-IND-02", "934260"), ("TAR-NOW-BG2", "890217"), ("TAR-NOW-BG3", "890218"), ("TAR-NOW-BG8", "890219"),
                       ("TAR-NOW-BG10", "890220"))] + [
    # (verification round 6, 2026-10-29) decisions of the authors of 2026-10-29 that split a source by feature. A source
    # of None matches the label in every source.
    # D03: YC18 lagoon cores (937361 by override); any other YC18_* core of the 937387 series follows by its label
    (None, r"^YC18_", "marine", "PI decision D03 (2026-10-29): YC18 lagoon core (Carnero-Bravo et al.), submerged lagoon sediment"),
    # D08: the fen core KUJU_BF2 (928624 by override); its ages (936503) sit on the same feature. KUJU_PD2 stays.
    ("src:pangaea:928624", r"^KUJU_BF2$", "other", "PI decision D08 (2026-10-29): fen core KUJU_BF2, permafrost never stated; KUJU_PD2 stays"),
    ("src:pangaea:936503", r"^KUJU_BF2$", "other", "PI decision D08 (2026-10-29): fen core KUJU_BF2, permafrost never stated; KUJU_PD2 stays"),
    # D13: Walker et al. (A2X921M1C): keep the Eight Mile Lake SIPRE cores (EML20-*, EML22-*), drop the eolian terrace exposures near Healy
    # (HLY21-5 Panguingue Creek, HLY21-6 Dry Creek, HLY21-8 Healy Spur: 'exposure' in the EML geographic coverage)
    ("src:adc:A2X921M1C", r"^HLY\d", "other", "PI decision D13 (2026-10-29): eolian terrace exposure near Healy, no frozen state; the "
                                                "Eight Mile Lake cores stay"),
    # D16: Tam 2009 thesis, Table 9 (p69, printed 62) 'Average Depth to Permafrost' N/A: the hand auger never reached permafrost at B2, B3,
    # B5 and E6 (2007 sites); every other site of Tables 9 and 10 gives a depth and stays
    ("src:doc:lit__LIT-15dab63c89", r"^(?:B2|B3|B5|E6)$", "other", "PI decision D16 (2026-10-29): Tam 2009 Table 9 (p69) gives the average "
                                                                    "depth to permafrost as N/A: permafrost not reached"),
]
# (R6 2026-10-29, decision D12 drop_unfrozen) holes whose every stated frozen state is 'unfrozen' (intervals and samples) go out; a hole with any
# frozen layer, or with a state 'unknown', stays. (feature label regex, SQL LIKE prefilter, why)
UNFROZEN_HOLES = [(r"^TF-BL", "TF-BL%", "PI decision D12 (2026-10-29): Blair Lakes (Tanana Flats) hole unfrozen throughout (FrostStatus U "
                                        "in every layer); holes with a frozen layer stay")]
# decision of the authors, 2026-11-06: what lies inside the permafrost map of Obu et al. (2019) stays in the scope even where no permafrost was found, and is
# marked: the features the borehole rule, UNFROZEN_HOLES and the decisions below would take out for the absence of permafrost keep a row
# in scope_sampling_features.csv with scope permafrost_or_active_layer and an evidence that starts with NO_PF_MARK (release: the sample
# column no_permafrost_logged). Sites outside the map still go out (outside_extent, OBU_SPLIT); duplicates, lake and marine cores still
# go out. False restores the exclusions of 2026-10-29.
KEEP_NO_PERMAFROST_IN_EXTENT = True
NO_PF_MARK = "kept, no permafrost logged"
NO_PF_DECISIONS = ("PI decision D08", "PI decision D13", "PI decision D16")   # permafrost never stated / not reached
# (R6 2026-10-29, decision D10 split) sources whose sites outside the Obu et al. (2019) permafrost map go out: zone_at_point = 0 and no zone
# within the location tolerance (best_zone_within_tolerance = 0) in hpc/out/site_obu_extent.csv (written by obu_extent before this
# step, hpc/jobs/after_load.sh). Sites the map puts in permafrost stay. (source, why)
OBU_SPLIT = [("src:pangaea:936570", "PI decision D10 (2026-10-29): Maqin County pasture topsoil (Tibetan Plateau) at a site outside the "
                                    "permafrost map of Obu et al. (2019), no zone within the location tolerance")]


def borehole_text(lab, desc, note):
    """The text the borehole rule reads on one interval: lower-cased, without the Yukon documentation's generic seasonal-frost remark and
    without the Yukon table names ('PF_PERMAFROST_DESC row'), which are not statements."""
    t = " ".join(x or "" for x in (lab, desc, note)).replace(GENERIC_SEASONAL, "").lower()
    return re.sub(r"\bpf_\w+", " ", t)


def surface_mnf(src, fs, low, t):
    """(R6 2026-10-29, decision R03) an OF 4924 'Material Not Frozen' record ending within MNF_SURFACE_M: not a frozen-state statement."""
    return src == OF4924_SRC and fs == "unfrozen" and low <= MNF_SURFACE_M and "material not frozen" in t


def same_layer(top, low, seas_bot):
    """(R6 2026-10-29, decision R02, as the seasonal_layers card of hpc/audit/pi_cards_r6.py) a frozen record that starts inside the layer the log
    names seasonal (above its base, seas_bot m), or ends within it, is that layer: Yukon GINT_W14103567-24//BH17-01, 'Seasonally Frozen'
    0-1.8 m, then 'Unfrozen' 1.8-6.1 m, beside the soil unit 0.5-3.4 m 'SILT ... frozen'. Only a frozen record that starts at or below the
    base and reaches deeper is other frozen ground. A record without a depth is never the seasonal layer."""
    return top is not None and not (top >= seas_bot - HINT_MARGIN_M and low > seas_bot + HINT_MARGIN_M)


def yukon_gw_table(c, src=YUKON_SRC):
    """(R6 2026-10-29, decision R01) sf_id -> GW_TABLE (m) from the verbatim PF_LOCATIONS row in the occurrence of each Yukon borehole."""
    out = {}
    for sf, x in c.execute("SELECT entity_id, extra_as_given FROM occurrence WHERE source_id = ? AND entity_kind = 'sampling_feature' "
                           "AND source_locator GLOB 'PF_LOCATIONS.CSV: row *' AND extra_as_given LIKE '%GW_TABLE%'", (src,)):
        try:
            v = float(str(json.loads(x).get("GW_TABLE")).strip())
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError):
            continue
        if 0 < v <= GW_TABLE_MAX_M:
            out[sf] = max(out.get(sf, 0.0), v)
    return out


def borehole_rule(c, src, r6=True):
    """The borehole rule for one source -> {sf_id: (scope, why)}. r6=False reproduces the rule as it stood before the decisions of the authors of
    2026-10-29 (winter November-April, the old seasonal and water words, no GW_TABLE, no same-layer rule, no pf_hint guard); r6=True
    applies R01, R02 and R04 with the pf_hint guard. feature_rule_rows takes a hole out when either pass does: the guard of the R6 rules
    only holds back the holes the new rules would add, never a hole the earlier decisions already took out (146 such holes, 21 Yukon and
    125 OF 4924, have a permafrost or ice word deeper in the log, measured on the database of 2026-10-28; left to the authors). Measured on
    that database the r6 pass adds 288 holes: R01 134, R02 5, R04 150 (one hole both R01 and R04)."""
    months = WINTER_MONTHS if r6 else WINTER_MONTHS_PRE
    seas_rx = SEASONAL_RX if r6 else SEASONAL_RX_PRE
    water_rx = WATER_RX if r6 else WATER_RX_PRE
    depth = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'ft' THEN 0.3048 END"
    st = defaultdict(lambda: {"frozen": 0, "unfrozen": 0, "seasonal": 0, "logged": 0, "unf_m": 0.0, "seas_m": 0.0, "log_m": 0.0,
                              "pf_rows": [], "winter_surface": 0, "ice": 0, "seas_text": 0, "water_m": 0.0,
                              # (verification round 6, 2026-10-29) frozen / ice records judged after the loop against the seasonal layers the log names
                              # (R02), those layers, the depths of rows that point to frozen ground (pf_hint), R03 surface records, GW_TABLE
                              "frz_rows": [], "ice_rows": [], "seas_layers": [], "hint_m": [], "mnf_surface": 0, "gw_m": 0.0,
                              "same_layer": 0, "unf_tops": []})
    month = {sf: int(d[5:7]) for sf, d in c.execute(
        "SELECT sf_id, date_start FROM sampling_feature WHERE sf_id IN (SELECT sf_id FROM interval WHERE source_id = ?)", (src,))
        if d and len(d) >= 7 and d[5:7].isdigit()}
    ws_iv = set()                       # winter surface records (decision of the authors, 2026-10-23, decision 1a): seasonal frost, not permafrost
    iv_low = {}                         # interval -> deepest logged depth (m)
    for iid, sf, fs, lab, desc, ice_d, note, cryo, top, bot in c.execute(
            f"""SELECT i.interval_id, i.sf_id, i.frozen_state, i.label_as_given, i.description_as_given, i.ice_description_as_given,
                       i.note, i.cryostructure_code, MIN(COALESCE(p.top, p.value) * {depth}), MAX(COALESCE(p.bottom, p.value) * {depth})
                FROM interval i LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
                WHERE i.source_id = ? AND i.sf_id IS NOT NULL GROUP BY i.interval_id""", (src,)):
        t = borehole_text(lab, desc, note)
        s = st[sf]
        s["logged"] += 1
        low = max(x for x in (top, bot, 0.0) if x is not None)
        s["log_m"] = max(s["log_m"], low)
        if surface_mnf(src, fs, low, t):
            s["mnf_surface"] += 1       # (R6 2026-10-29, decision R03) the top few cm only: not a frozen-state statement for the hole
            fs = None
        if r6 and pf_hint(" / ".join(x for x in (desc, ice_d) if x)):
            s["hint_m"].append(low)     # (verification round 6, 2026-10-29) a row pointing to frozen ground: judged below against the seasonal layers
        says_pf = bool(PF_WORD_RX.search(t)) and not NO_PF_RX.search(t)
        frozen_rec = fs in ("frozen", "partially_frozen") or lower_ice(lab) or cryo is not None
        winter_surface = month.get(sf) in months and low <= SURFACE_M and frozen_rec and not says_pf
        if winter_surface:
            ws_iv.add(iid)
            s["winter_surface"] += 1
        seas_text = bool(seas_rx.search(t)) and not says_pf
        s["seas_text"] += seas_text
        iv_low[iid] = low
        if names_water(LOADER_MOIST_RX.sub(" ", t), water_rx):
            s["water_m"] = max(s["water_m"], low)
        seasonal = seas_text or winter_surface
        if not seasonal and (lower_ice(lab) or cryo is not None):
            s["ice_rows"].append((top, low))   # an 'Ice' unit or an ice structure code below the winter surface: frozen ground (unless it
                                               # lies inside a layer the log names seasonal, R02 below)
        if seasonal:
            s["seasonal"] += 1          # the depth the seasonal frost reaches: a depth named in the text ('to 0.4m'), else the interval
            named = [float(x) for x in re.findall(r"(\d*\.?\d+)\s*m\b", t) if float(x) <= 6] if seas_text else []
            reach = max(named or [low])          # (2a: 'seasonally frozen to ~1.8 m' in a 1.0-3.0 m unit is 1.8 m)
            s["seas_m"] = max(s["seas_m"], reach)
            if seas_text:
                s["seas_layers"].append((top if top is not None else 0.0, reach))
        elif says_pf:                   # (a winter surface record is seasonal, above)
            s["frozen"] += 1            # 'becoming permafrost below 3.2 m' in a Yukon soil description counts
        elif fs in ("frozen", "partially_frozen"):
            s["frz_rows"].append((top, low))   # a frozen state counts too, unless inside a layer the log names seasonal (R02 below)
        if fs == "unfrozen":
            s["unfrozen"] += 1
            s["unf_m"] = max(s["unf_m"], low)
        if fs == "unfrozen" or UNFROZEN_WORD_RX.search(t):
            s["unf_tops"].append(top if top is not None else low)   # (R6 2026-10-29, R02) unfrozen ground logged from this depth
        if (note or "").startswith("PF_PERMAFROST_DESC row") and fs is None and top is not None:
            s["pf_rows"].append(top)    # a Yukon frozen-ground observation without an ice code: judged below, against the seasonal frost
    for s in st.values():               # frozen ground recorded below any seasonal frost the log names is permafrost
        s["frozen"] += sum(1 for d in s["pf_rows"] if d > s["seas_m"])
        # (R6 2026-10-29, decision R02) when the log names a seasonal layer and logs unfrozen ground below it, a frozen row of that layer is the
        # same layer (Yukon 543-1340: PF_PERMAFROST_DESC 0.2-1.2 m 'frozen', code N, beside the soil log's 0.2-1.2 m 'frozen (seasonal)',
        # then 'not frozen' 1.2-4.7 m): seasonal frost, not permafrost. Frozen ground deeper than the layer still keeps the hole.
        seas_bot = max((lb for _, lb in s["seas_layers"]), default=None)
        below_unf = seas_bot is not None and any(u >= seas_bot - HINT_MARGIN_M for u in s["unf_tops"])
        for rows_key, count_key in (("frz_rows", "frozen"), ("ice_rows", "ice")):
            own = [r for r in s[rows_key] if not (r6 and below_unf and same_layer(r[0], r[1], seas_bot))]
            s[count_key] += len(own)
            s["same_layer"] += len(s[rows_key]) - len(own)
    if r6 and src == YUKON_SRC:         # (R6 2026-10-29, decision R01) the groundwater table of PF_LOCATIONS
        for sf, gw in yukon_gw_table(c, src).items():
            if sf in st:
                st[sf]["gw_m"] = gw
    # ice in the log without a frozen_state: a lithological unit 'Ice', an ice structure code, an ice sample, or a visible or excess
    # ice content above zero (OF 4924 ice rows with Per Ice / Excess MC and no description) - frozen ground, as in prepare_tiers
    # (the interval part is counted above as s['ice']; ice on a winter surface record is seasonal frost, decision 1a)
    stop = dict(c.execute(f"""SELECT p.sample_id, MIN(COALESCE(p.top, p.value) * {depth}) FROM position p
                              JOIN occurrence o ON o.entity_id = p.sample_id AND o.entity_kind = 'sample'
                              WHERE o.source_id = ? AND p.axis = 'depth_below_surface' GROUP BY p.sample_id""", (src,)))
    surf = lambda sf, smp: month.get(sf) in months and stop.get(smp) is not None and stop[smp] <= SURFACE_M
    ice_sf = {sf for sf, smp in c.execute(
        """SELECT s.sf_id, s.sample_id FROM sample s JOIN occurrence o ON o.entity_id = s.sample_id AND o.entity_kind = 'sample'
           WHERE o.source_id = ? AND (s.material_type_code = 'MAT_ICE' OR s.ice_form_code IS NOT NULL)""", (src,))
        if not surf(sf, smp)}
    for sf, smp, iid, ifs in c.execute(
            """SELECT COALESCE(s.sf_id, i.sf_id), m.sample_id, m.interval_id, i.frozen_state FROM measurement m
               LEFT JOIN sample s ON s.sample_id = m.sample_id LEFT JOIN interval i ON i.interval_id = m.interval_id
               WHERE m.source_id = ? AND m.variable_code IN ('visible_ice_content', 'excess_ice_content') AND m.value_norm > 0""", (src,)):
        if ifs == "unfrozen":
            continue                    # an ice value on a record the log calls unfrozen (OF 4924 714B15: 'Material Not Frozen',
                                        # Per Ice 22) contradicts itself: no evidence either way
        # 1b (2026-10-24): visible or excess ice on a record that ends within SURFACE_M of a winter hole is seasonal frost too, whether
        # the record carries a frozen state (ws_iv) or only the ice value (TEM13: excess MC 11 at 0.61 m, nothing else frozen)
        iv_ws = iid in ws_iv or (iid in iv_low and month.get(sf) in months and iv_low[iid] <= SURFACE_M)
        if iv_ws or (smp and surf(sf, smp)):
            if sf in st:
                st[sf]["seasonal"] += 1
                st[sf]["seas_m"] = max(st[sf]["seas_m"], iv_low.get(iid) if iid in iv_low else stop.get(smp) or 0.0)
        else:
            ice_sf.add(sf)
    res = {}
    for sf, s in st.items():
        if s["frozen"] or s["ice"] or sf in ice_sf:
            continue
        # out only when the log shows unfrozen ground below the active layer, or names seasonal frost and goes on at least
        # OUT_BELOW_SEASONAL_M deeper without frozen ground; a shallow unfrozen record alone says nothing about permafrost below it.
        # (R6 2026-10-29, the pf_hint guard of decision R02 and of the R01 / R04 cards) a permafrost or ice word in a row deeper than the seasonal
        # frost keeps the hole; for the water rule, anywhere in the log. hint_m is only filled when r6.
        # (the winter surface records of decision 1a are seasonal down to SURFACE_M: there the guard looks below 1.0 m, as the R04 card)
        floor = s["seas_m"] if s["seas_text"] or not s["winter_surface"] else max(s["seas_m"], SURFACE_M)
        hint_deeper = any(d > floor + HINT_MARGIN_M for d in s["hint_m"])
        deep_unf = s["unf_m"] >= OUT_UNFROZEN_M and not hint_deeper
        seas_only = (s["seasonal"] and (s["log_m"] >= s["seas_m"] + OUT_BELOW_SEASONAL_M or (s["seas_text"] and s["log_m"] > s["seas_m"]))
                     and not hint_deeper and (s["seas_text"] or WINTER_SURFACE_OUT))
        # (R6 2026-10-29, decision R01) the log's water words (with the new spellings) or the Yukon GW_TABLE, same hole conditions
        water_m = max(s["water_m"], s["gw_m"])
        water = water_m >= OUT_UNFROZEN_M and s["log_m"] >= WATER_HOLE_M and not s["hint_m"]
        if deep_unf or seas_only or water:
            scope = "other"
            wtxt = (f"water-bearing ground named to {s['water_m']:.1f} m" if s["water_m"] >= s["gw_m"] else
                    f"groundwater table (PF_LOCATIONS GW_TABLE) at {s['gw_m']:.1f} m")
            why = (f"borehole rule (PI decisions 1A/2A, 2026-10-21; 1b/2a/2b, 2026-10-24): no frozen interval in {s['logged']} logged to "
                   f"{s['log_m']:.1f} m; " + (f"unfrozen to {s['unf_m']:.1f} m" if deep_unf else f"seasonal frost only, to {s['seas_m']:.1f} m"
                                              if seas_only else wtxt))
            if r6:                      # what the decisions of the authors of 2026-10-29 add to this hole
                tags = ([f"R02: {s['same_layer']} frozen record(s) inside the layer the log names seasonal"] if s["same_layer"] else []) + \
                       (["R04: October hole, frozen only near the surface"] if month.get(sf) == 10 and s["winter_surface"] else []) + \
                       (["R01: groundwater table GW_TABLE" if s["gw_m"] > s["water_m"] else "R01: water words of the log"] if water else [])
                why += " | PI decisions of 2026-10-29" + (": " + "; ".join(tags) if tags else " (R01-R04)")
        elif not SILENT_LOG_UNCLEAR:
            continue                    # a log silent about the frozen state stays in the headline (decision of the authors, 2026-10-22)
        else:
            scope = "unclear"
            why = (f"borehole rule (PI decisions 1A/2A, 2026-10-21): ground logged ({s['logged']} intervals, to {s['log_m']:.1f} m) "
                   f"but no frozen state" + (f"; unfrozen only to {s['unf_m']:.1f} m" if s["unfrozen"] else "")
                   + (f"; seasonal frost to {s['seas_m']:.1f} m" if s["seasonal"] else ""))
        res[sf] = (scope, why)
    return res


def feature_rule_rows(db, obu=None):
    """The borehole rule, EVENT_SCOPE, UNFROZEN_HOLES and OBU_SPLIT -> rows for scope_sampling_features.csv (sf_id, scope, evidence,
    source_ids, label_as_given, confidence). obu: hpc/out/site_obu_extent.csv (for OBU_SPLIT)."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = []
    for src in BOREHOLE_RULE_SOURCES:
        # (verification round 6, 2026-10-29) a hole the earlier decisions took out stays out, with its evidence as before; the R01-R04 pass adds holes
        pre, post = borehole_rule(c, src, r6=False), borehole_rule(c, src, r6=True)
        for sf in sorted(set(pre) | set(post)):
            scope, why = pre[sf] if sf in pre and (pre[sf][0] == "other" or sf not in post) else post[sf]
            lab = (c.execute("SELECT label_as_given FROM sampling_feature WHERE sf_id = ?", (sf,)).fetchone() or [None])[0]
            if (src, lab) in BOREHOLE_RULE_KEEP:
                continue                    # kept by a person: no row, so the hole stays in the permafrost scope
            out.append({"sf_id": sf, "scope": scope, "evidence": why, "source_ids": src, "label_as_given": "", "confidence": "rule",
                        "_no_pf": scope == "other"})
    for src, rx, scope, why in EVENT_SCOPE:
        if src is None:                     # (verification round 6, 2026-10-29) a label rule for every source
            pairs = c.execute("SELECT sf_id, label_as_given FROM sampling_feature")
        else:
            pairs = c.execute("SELECT DISTINCT s.sf_id, f.label_as_given FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id "
                              "JOIN sampling_feature f ON f.sf_id = s.sf_id WHERE o.entity_kind = 'sample' AND o.source_id = ?", (src,))
        for sf, lab in pairs.fetchall():
            if re.search(rx, lab or ""):
                pre = "per-feature scope" if why.startswith("PI decision") else "per-feature scope (PI decisions of 2026-10-21/22)"
                out.append({"sf_id": sf, "scope": scope, "evidence": f"{pre}: {why}", "source_ids": src or "", "label_as_given": lab,
                            "confidence": "rule", "_no_pf": scope == "other" and why.startswith(NO_PF_DECISIONS)})
    # (R6 2026-10-29, decision D12) holes unfrozen throughout
    for rx, like, why in UNFROZEN_HOLES:
        states, labels = defaultdict(set), {}
        for sf, lab, fs in c.execute("""SELECT f.sf_id, f.label_as_given, i.frozen_state FROM sampling_feature f JOIN interval i ON i.sf_id = f.sf_id
                                        WHERE f.label_as_given LIKE ? UNION ALL
                                        SELECT f.sf_id, f.label_as_given, s.frozen_state FROM sampling_feature f JOIN sample s ON s.sf_id = f.sf_id
                                        WHERE f.label_as_given LIKE ?""", (like, like)):
            if re.search(rx, lab or ""):
                labels[sf] = lab
                states[sf].add(fs)
        for sf, ss in sorted(states.items()):
            if ss - {None} == {"unfrozen"}:
                out.append({"sf_id": sf, "scope": "other", "evidence": f"per-feature scope: {why}", "source_ids": "",
                            "label_as_given": labels[sf], "confidence": "rule", "_no_pf": True})
    # (R6 2026-10-29, decision D10) sites outside the Obu et al. (2019) map, no zone within tolerance
    zones = {}
    if obu and Path(obu).exists():
        with open(obu, newline="", encoding="utf-8") as f:
            zones = {r["site_id"]: r for r in csv.DictReader(f)}
    for src, why in OBU_SPLIT:
        if not zones:
            print(f"WARNING: {obu} missing or empty: OBU_SPLIT not applied to {src} (run obu_extent first)", flush=True)
            continue
        for sf, site, lab in c.execute("SELECT DISTINCT s.sf_id, f.site_id, f.label_as_given FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id "
                                       "JOIN sampling_feature f ON f.sf_id = s.sf_id WHERE o.entity_kind = 'sample' AND o.source_id = ?",
                                       (src,)).fetchall():
            z = zones.get(site)
            if z and int(float(z.get("zone_at_point") or 0)) == 0 and int(float(z.get("best_zone_within_tolerance") or 0)) == 0:
                out.append({"sf_id": sf, "scope": "other", "evidence": f"per-feature scope: {why} (site {site})", "source_ids": src,
                            "label_as_given": lab, "confidence": "rule"})
    c.close()
    for r in out:                           # (decision of the authors, 2026-11-06) no permafrost found: kept in the scope, marked
        if r.pop("_no_pf", False) and KEEP_NO_PERMAFROST_IN_EXTENT:
            r["scope"], r["evidence"] = "permafrost_or_active_layer", f"{NO_PF_MARK} (inside the permafrost map, PI 2026-11-06): {r['evidence']}"
    return out


# (source-complete review, 2026-10-27, literature_004) an out-of-scope note about a SUBSET of the group the review row names: 'the rest of Table 2.5 (Herschel
# precipitation and sea ice, p49, out of scope)', 'the Mayo airport well sample is groundwater: out of scope'. Applied to every ';' token
# of the label it took HER 5A/5B (42 frozen thaw-slide samples) and all 33 Mayo samples out, although the precipitation / well rows were
# never loaded.
REVIEW_PARTIAL = re.compile(r"(?i)\bthe\s+rest\s+of\b|\bthe\s+[^.;|]{0,40}?\bsamples?\s+(?:is|are)\b|\bonly\s+the\b|\brows?\s+\d")


def review_out_of_scope():
    """hpc/literature_site_corrections.csv (the coordinate review of the literature sites, 2026-10-16): rows whose note says the group
    is out of scope (lake, pond, river, ground or sea water, precipitation, bedrock, ground temperatures, soil gas, ...) -> {(source_id,
    name): (scope, reason)}. Keyed on the group label (site_label_as_given), and on the stored site name only when the review did
    not split the site: a stored site can mix groups in and out of scope (verification round 2)."""
    p = Path(__file__).resolve().parent / "literature_site_corrections.csv"
    out = {}
    if not p.exists():
        return out
    for r in csv.DictReader(open(p, encoding="utf-8")):
        text = f"{r.get('note') or ''} {r.get('evidence') or ''}"
        m = re.search(r"([^.;|]{0,60})out of s[a-z]*", text, re.I)
        if not m or "scope to check" in text.lower():
            continue
        if REVIEW_PARTIAL.search(text[max(0, m.start() - 60):m.end()]):
            continue                     # (source-complete review, 2026-10-27, literature_004) the note puts a PART of the group out (one row, 'the rest of
                                         # Table 2.5'): never applied to the labels of the group; such rows are tagged by the loader
        what = m.group(1).lower()
        kind = "lake" if re.search(r"lake|pond", what) else "marine" if re.search(r"\bsea\b|marine", what) else "other"
        reason = f"coordinate review: {m.group(0).strip()}"[:200]
        if r.get("site_label_as_given"):
            out[(r["source_id"], r["site_label_as_given"].strip())] = (kind, reason)
            # each place of a split label, as the load step names it (2026-10-21: 'Inuvik Airport; Herschel Island (Table 2.1)' -> the
            # feature 'Herschel Island (Table 2.1)' and the site 'Inuvik Airport'; 'L12; Lake 12' -> site 'L12'; 'DH-GAP01*' -> 'DH-GAP01').
            # Brackets are NOT stripped: 'Herschel Island (Table 2.1)' -> 'Herschel Island' would take the in-scope groups out as well.
            for tok in (t.strip() for t in r["site_label_as_given"].split(";")):
                for name in {tok, re.sub(r"[-\s]*\*$", "", tok).strip()}:
                    if name:
                        out.setdefault((r["source_id"], name), (kind, reason))
        if not (r.get("split_needed") or "").lower().startswith("yes") and r.get("site_name_as_stored"):
            out.setdefault((r["source_id"], r["site_name_as_stored"].strip()), (kind, reason))
    return out


# (verification round 6, 2026-10-29) samples a authors' decision of 2026-10-29 takes out of a source that otherwise stays (pi_checks/
# ): (decision, source, field, regex, scope, why). field = 'label' (occurrence label_as_given), 'locator'
# (occurrence source_locator) or 'extra:<key>' (a verbatim field of the occurrence's extra_as_given JSON). A loader tag wins over these.
SAMPLE_SCOPE = [
    ("D04", "src:zenodo:18483492", "extra:Paper_code", r"^Osterwalder_2017$", "other",
     "Degerö Stormyr mire (Västerbotten, 64.18 N), open boreal peatland outside permafrost (PermHg Osterwalder_2017)"),
    ("D06", "src:doi:10.2312/bzpm_0725_2018", "locator", r"^p21[78]\b", "other",
     "BzPM 0725 Table A.2-12 (p217-218), hydrochemical express analyses of lake, channel and river water"),
    ("D09", "src:adc:A27M0427G", "extra:Material Dated", r"(?i)^\s*(?:speleothem|cryogenic cave carbonate)\s*$", "other",
     "PFThaw speleothem (cave carbonate): a proxy of past thaw, not a sample of permafrost ground; its depth is inside the speleothem"),
    ("D15", "src:pangaea:945680", "label", r"\.\d+\.\d+$", "other",
     "incubated subsample (60 or 67 days at 4 or 20 °C, label suffix .<replicate>.<temperature>), a lab experiment; the day-0 rows stay"),
]


def sample_rule_hits(c):
    """SAMPLE_SCOPE -> {sample_id: (scope, reason)} from the occurrences of each source."""
    hits = {}
    for dec, src, field, rx, scope, why in SAMPLE_SCOPE:
        pat = re.compile(rx)
        for smp, loc, lab, extra in c.execute("SELECT entity_id, source_locator, label_as_given, extra_as_given FROM occurrence "
                                              "WHERE entity_kind = 'sample' AND source_id = ?", (src,)).fetchall():
            if field == "label":
                val = lab
            elif field == "locator":
                val = loc
            else:
                try:
                    val = (json.loads(extra or "{}") or {}).get(field.split(":", 1)[1])
                except (ValueError, AttributeError):
                    val = None
            if val is not None and pat.search(str(val)):
                hits.setdefault(smp, (scope, f"PI decision {dec} (2026-10-29): {why}"))
    return hits


def sample_scope_rows(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    review = review_out_of_scope()
    pi_hits = sample_rule_hits(c)            # (verification round 6, 2026-10-29)
    names = {}
    if review:
        for smp, site_name, sf_label in c.execute(
                "SELECT s.sample_id, st.name, f.label_as_given FROM sample s JOIN sampling_feature f ON f.sf_id = s.sf_id "
                "JOIN site st ON st.site_id = f.site_id"):
            names[smp] = ((site_name or "").strip(), (sf_label or "").strip())
    src_of = {}
    for smp, src in c.execute("SELECT entity_id, MIN(source_id) FROM occurrence WHERE entity_kind = 'sample' GROUP BY 1"):
        src_of[smp] = src
    rows = []
    for smp, sf, mat, note in c.execute("SELECT sample_id, sf_id, material_type_code, note FROM sample"):
        m = SCOPE_TAG.search(note or "")
        if src_of.get(smp) in KEEP_ALL_SAMPLES and not (m and "PI decision 5b" in (m.group(2) or "")):
            continue                     # the Treat cores stay; only their water layers go (authors' decision 5b, 2026-10-21)
        if m and not APPLY_OPEN_PIT_RULE and "(test pit logged" in (m.group(2) or ""):
            m = None
        if m:
            rows.append({"sample_id": smp, "sf_id": sf, "scope": TAG_SCOPE[m.group(1).lower()],
                         "reason": f"loader tag: {(m.group(2) or m.group(1)).strip()}"[:200], "source_id": src_of.get(smp, "")})
        elif smp in pi_hits:                 # (verification round 6, 2026-10-29) SAMPLE_SCOPE
            rows.append({"sample_id": smp, "sf_id": sf, "scope": pi_hits[smp][0], "reason": pi_hits[smp][1][:200],
                         "source_id": src_of.get(smp, "")})
        elif src_of.get(smp) and any((src_of[smp], n) in review for n in names.get(smp, ()) if n):
            kind, reason = next(review[(src_of[smp], n)] for n in names[smp] if n and (src_of[smp], n) in review)
            rows.append({"sample_id": smp, "sf_id": sf, "scope": kind, "reason": reason, "source_id": src_of[smp]})
        elif mat == "MAT_WATER_REF":
            rows.append({"sample_id": smp, "sf_id": sf, "scope": "other",
                         "reason": "material MAT_WATER_REF (reference water or surface ice, not from permafrost)", "source_id": src_of.get(smp, "")})
    c.close()
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", help="default $PSDB/db/psdb.gpkg")
    ap.add_argument("--no-db", action="store_true", help="classify every raw PANGAEA dataset; no database, no sampling-feature rows")
    ap.add_argument("--raw", help="default $PSDB/harvest_databases/raw/pangaea")
    ap.add_argument("--out", help="default $PSDB/hpc/out")
    ap.add_argument("--overrides", help="default $PSDB/hpc/scope_overrides.csv (id, scope, note)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="", help="comma list of PANGAEA ids or source ids")
    a = ap.parse_args(argv)
    psdb = Path(os.environ["PSDB"])
    raw = Path(a.raw) if a.raw else psdb / "harvest_databases" / "raw" / "pangaea"
    out = Path(a.out) if a.out else psdb / "hpc" / "out"
    db = Path(a.db) if a.db else psdb / "db" / "psdb.gpkg"
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    n_meas, n_smp, src_sf, sf_label = {}, {}, {}, {}
    if not a.no_db and db.exists():
        sources, n_meas, n_smp, src_sf, sf_label = load_db(db)
        mode = f"database {db}"
    else:
        ids = sorted(p.name for p in raw.iterdir() if (p / "data.tab").exists()) if raw.exists() else []
        sources = [{"source_id": f"src:pangaea:{i}", "doi": f"10.1594/PANGAEA.{i}"} for i in ids]
        mode = "raw PANGAEA directory (no database)"
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    if only:
        sources = [s for s in sources if s["source_id"] in only or pangaea_id(s["source_id"], s.get("doi")) in only]
    if a.limit:
        sources = sources[:a.limit]
    print(f"{len(sources)} sources from {mode}", flush=True)

    rows, sf_rows, unclear, rule_hits = [], defaultdict(list), [], Counter()
    for s in sources:
        sid, pid = s["source_id"], pangaea_id(s["source_id"], s.get("doi"))
        ds = read_pangaea(raw / pid) if pid and sid not in KNOWN else None     # a named compilation is never re-judged
        res = classify_pangaea(ds) if ds else classify_text_source(s)
        title = ds["title"] if ds else (s.get("citation") or "")[:160]
        for r in res["rules"]:
            rule_hits[(RULE_CAT.get(r, "other"), r)] += 1
        c = res["counts"]
        rival = max((v for k, v in res["scores"].items() if CAT_SCOPE[k] != res["scope"]), default=0)   # best losing class
        rows.append({"source_id": sid, "scope": res["scope"], "evidence": res["evidence"], "confidence": res["confidence"],
                     "review": "yes" if res["scope"] != "unclear" and (res["confidence"] == "low" or rival >= 3) else "no",
                     "rival_score": rival,
                     "rules": "|".join(res["rules"]), "basis": "pangaea header and events" if ds else "citation and note",
                     "n_events": len(res["events"]), "n_events_permafrost": c.get(PF, 0), "n_events_lake": c.get("lake", 0),
                     "n_events_marine": c.get("marine", 0), "n_events_other": c.get("other", 0),
                     "n_events_unclear": c.get("unclear", 0), "n_samples": n_smp.get(sid, ""),
                     "n_measurements": n_meas.get(sid, ""), "title": title[:200]})
        if len(res["events"]) > 1 and sid in src_sf:               # events that disagree with their source get their own row
            by_label = {}
            for e, sc, conf, scores, hits in res["events"]:
                by_label.setdefault(e["label"], (sc, conf, hit_text(hits, SCOPE_CAT.get(sc, "pf"), 3)))
            for sf in src_sf[sid]:
                found = by_label.get(sf_label.get(sf))
                if found and found[0] != "unclear" and found[0] != res["scope"]:
                    sf_rows[sf].append((sid, found[0], found[1], found[2], sf_label.get(sf)))
        if res["scope"] == "unclear":
            unclear.append(digest(sid, title, ds, res))

    # decisions made by a person (or after review) win over the rules; they are kept in hpc/scope_overrides.csv
    overrides = load_overrides(a.overrides or psdb / "hpc" / "scope_overrides.csv")
    n_over = Counter()
    for r in rows:
        o = overrides.get(r["source_id"])
        if o:
            r.update({"rule_scope": r["scope"], "scope": o[0], "confidence": "override", "basis": "override", "review": "no",
                      "evidence": f"override: {o[1]} | rules said {r['scope']}: {r['evidence']}"[:600]})
            n_over["sources"] += 1
        else:
            r["rule_scope"] = r["scope"]
    overridden_sources = {sid for sid, o in overrides.items() if sid.startswith("src:")}

    sf_out = []
    for sf, lst in sf_rows.items():
        lst = [x for x in lst if x[0] not in overridden_sources]     # an overridden source speaks for all its events
        if not lst:
            continue
        sc = lst[0][1] if len({x[1] for x in lst}) == 1 else "unclear"
        sf_out.append({"sf_id": sf, "scope": sc, "evidence": "; ".join(f"{x[0]}: {x[1]} ({x[3]})" for x in lst)[:400],
                       "source_ids": "|".join(sorted({x[0] for x in lst})), "label_as_given": lst[0][4],
                       "confidence": lst[0][2]})
    if not a.no_db and db.exists():
        known = {r["sf_id"] for r in sf_out}
        fr = [r for r in feature_rule_rows(db, out / "site_obu_extent.csv") if r["sf_id"] not in known]
        sf_out += fr
        n_over.update(f"feature rule: {r['scope']}" for r in fr)
    have = {r["sf_id"]: r for r in sf_out}
    for key, (scope, note) in overrides.items():
        if key.startswith("sf:"):
            row = {"sf_id": key, "scope": scope, "evidence": f"override: {note}", "source_ids": "", "label_as_given": "",
                   "confidence": "override"}
            if key in have:
                have[key].update(row)
            else:
                sf_out.append(row)
            n_over["sampling_features"] += 1

    def write_csv(name, recs, fields):
        with open(out / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(recs)

    final = {r["source_id"]: r["scope"] for r in rows}
    unclear = [u for u in unclear if final.get(u["source_id"]) == "unclear"]          # an override settled the others
    write_csv("scope_sources.csv", rows, list(rows[0].keys()) if rows else ["source_id", "scope", "evidence"])
    write_csv("scope_sampling_features.csv", sf_out, ["sf_id", "scope", "evidence", "source_ids", "label_as_given", "confidence"])
    smp_rows = sample_scope_rows(db) if (not a.no_db and db.exists()) else []
    write_csv("scope_samples.csv", smp_rows, ["sample_id", "sf_id", "scope", "reason", "source_id"])
    with open(out / "scope_unclear.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(u, ensure_ascii=False) + "\n" for u in unclear)

    by = Counter(r["scope"] for r in rows)
    smp = {sc: sum(int(r["n_samples"] or 0) for r in rows if r["scope"] == sc) for sc in SCOPES}
    mea = {sc: sum(int(r["n_measurements"] or 0) for r in rows if r["scope"] == sc) for sc in SCOPES}
    mixed = [r["source_id"] for r in rows if r["n_events_permafrost"] and
             r["n_events"] - r["n_events_permafrost"] - r["n_events_unclear"] > 0]
    summary = {"mode": mode, "sources": len(rows), "by_scope": {k: by.get(k, 0) for k in SCOPES},
               "by_scope_and_confidence": {f"{k[0]}/{k[1]}": v for k, v in sorted(Counter((r["scope"], r["confidence"]) for r in rows).items())},
               "samples_by_scope_source_level": smp if n_smp else None,
               "measurements_by_scope_source_level": mea if n_meas else None,
               "sampling_feature_rows": len(sf_out), "sampling_features_by_scope": dict(Counter(r["scope"] for r in sf_out)),
               "overrides_applied": dict(n_over), "sources_to_review_first": sum(r["review"] == "yes" for r in rows), "rule_scope_by_scope": dict(Counter(r["rule_scope"] for r in rows)),
               "sources_with_permafrost_and_non_permafrost_events": mixed[:40], "unclear_sources": len(unclear),
               "rule_hits": {f"{k[0]}:{k[1]}": v for k, v in rule_hits.most_common(60)},
               "unclear_examples": [{"source_id": u["source_id"], "title": u["title"][:100]} for u in unclear[:25]],
               "stats": {k: by.get(k, 0) for k in SCOPES}, "seconds": round(time.time() - t0),
               "samples_with_their_own_scope": len(smp_rows), "samples_by_own_scope": dict(Counter(r["scope"] for r in smp_rows)),
               "files": ["scope_sources.csv", "scope_sampling_features.csv", "scope_samples.csv", "scope_unclear.jsonl"]}
    (out / "summary_scope_check.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("sources", "by_scope", "sampling_feature_rows", "unclear_sources", "seconds")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
