"""Database access of hpc/linkage.py: read the whole world once (features, names, sources), load the samples of the features that get
compared, write identity assertions, qc issues and the physical-entity table. The database is only APPENDED to (INSERT OR IGNORE with
deterministic ids); the one derived table (physical_entity) is rebuilt on every run, it holds no data of its own.

Needs the project's gidb package on sys.path (ids, gpkg); hpc/linkage.py arranges that.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

from linkage_lib import (LabelKeys, citation_authors, extract_dois, interval_m, parse_date, split_supplement, tolerance_of_text,
                         ValueIndex)

TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = "rule:linkage"
LIT_TYPE = "literature_site_record"


# =================================================================================================================
# records
# =================================================================================================================
class Feat:
    __slots__ = ("idx", "sf", "site", "typ", "label", "lat", "lon", "unc", "date", "date_raw", "date2", "elev", "total_len", "note", "camp",
                 "camp_raw", "site_name", "alt_names", "country", "region", "igsn", "parent", "fid", "site_fid", "coords", "lit", "acc",
                 "srcs", "n_samples", "names", "altids", "name_keys")

    def public(self):
        return {"sf_id": self.sf, "site_id": self.site, "type": self.typ, "label": self.label, "lat": self.lat, "lon": self.lon,
                "unc_m": self.unc}


class Src:
    __slots__ = ("id", "doi", "citation", "year", "type", "authors", "supp", "cites", "related", "collection", "title")

    def __init__(self, sid, doi, citation, year, stype):
        self.id, self.doi, self.citation, self.year, self.type = sid, (doi or "").lower() or None, citation or "", year, stype
        self.authors = citation_authors(self.citation)
        own, supp = split_supplement(self.citation)
        self.supp = set(supp)
        self.cites = set(supp)
        self.related = set()
        self.collection = None
        m = re.search(r"\(\s*\d{4}[a-z]?\s*\):\s*(.+?)\.?\s*(?:\[dataset\]|PANGAEA\b|$)", self.citation)
        self.title = (m.group(1).strip() if m else self.citation[:120])[:200]


class Samp:
    __slots__ = ("sid", "label", "keys", "mat", "kind", "depth", "elev", "meas", "srcs")


class World:
    """Everything the matching needs about features, with indexes."""

    def __init__(self):
        self.feats = []
        self.by_sf = {}
        self.sources = {}
        self.name_count = Counter()
        self.alt_by_entity = defaultdict(list)
        self.source_chain_cache = {}
        self.cited_pairs = set()               # (citing_source, cited_source) from source_citation / supplement links
        self.vindex = ValueIndex()
        self.samples_cache = {}                # feature idx -> list of Samp (filled by load_samples)
        self.cannot = {}                       # feature idx -> set of feature idx known to be distinct (names differ, no rule links them)
        self.notes = Counter()

    def n(self):
        return len(self.feats)


# =================================================================================================================
# read the world
# =================================================================================================================
_CAMP = re.compile(r"campaign\s+(.+?)\s*(?:;|$)", re.I)


def campaign_keys(note):
    """Keys of the PANGAEA campaign named in a feature note ('campaign RU-Land_1998_Lena (Lena-Delta1998)') -> (raw, [keys])."""
    m = _CAMP.search(note or "")
    if not m:
        return None, []
    raw = m.group(1).strip()
    if raw.lower() in ("none", "", "null", "nan"):
        return None, []
    keys = []
    main = re.sub(r"\s*\(.*\)\s*$", "", raw).strip()
    for t in [main] + [x.strip() for x in re.findall(r"\(([^)]*)\)", raw) for x in x.split(",")]:
        k = LabelKeys(t).exact
        if len(k) >= 4 and k not in keys:
            keys.append(k)
    return raw, keys


def _names(label, site_name, alt_names, altids):
    """(role, text) pairs of one feature, without duplicates after normalisation."""
    out, seen = [], set()

    def add(role, text):
        t = (text or "").strip()
        if not t:
            return
        k = LabelKeys(t).exact
        if k and k not in seen:
            seen.add(k)
            out.append((role, t))

    add("label", label)
    sn = site_name or ""
    add("site", re.sub(r"\s*\(.*\)\s*$", "", sn))
    for par in re.findall(r"\(([^)]*)\)", sn):
        add("site_paren", par)
    for a in (alt_names or "").split("|"):
        add("alt", a)
    for scheme, ident in altids:
        add("altid:" + scheme, ident)
    return out


def load_world(con, opts, log=print):
    """Read features (with their site), the sources each feature appears in, names and identifier indexes. Returns a World."""
    w = World()
    t0 = time.time()
    # ---- sources ------------------------------------------------------------------------------------------------
    for sid, doi, cit, yr, stype, parent, supp in con.execute(
            "SELECT source_id, doi, citation, year, source_type, parent_source_id, supplement_to_source_id FROM source"):
        s = Src(sid, doi, cit, yr, stype)
        s.collection = parent
        w.sources[sid] = s
        if supp:
            w.cited_pairs.add((sid, supp))
    for citing, cited, as_given in con.execute("SELECT citing_source_id, cited_source_id, cited_as_given FROM source_citation"):
        if cited:
            w.cited_pairs.add((citing, cited))
        if citing in w.sources:
            w.sources[citing].cites.update(extract_dois(as_given))
    # ---- identifiers -------------------------------------------------------------------------------------------
    for kind, eid, scheme, ident in con.execute(
            "SELECT entity_kind, entity_id, scheme, identifier FROM alternate_identifier WHERE entity_kind IN ('sampling_feature','site')"):
        w.alt_by_entity[(kind, eid)].append((scheme, ident))
    # ---- features ----------------------------------------------------------------------------------------------
    rows = con.execute(
        "SELECT f.sf_id, f.site_id, f.sf_type_code, f.label_as_given, COALESCE(f.lat, s.lat), COALESCE(f.lon, s.lon), "
        "COALESCE(f.location_uncertainty_m, s.location_uncertainty_m), f.date_start, f.date_end, f.surface_elevation_m, f.total_length_m, "
        "f.note, s.name, s.alt_names, s.country_code, s.region, f.igsn, f.parent_sf_id, f.fid, s.fid, f.coords_as_given, "
        "COALESCE(f.location_accuracy_code, s.location_accuracy_code) FROM sampling_feature f JOIN site s ON s.site_id = f.site_id "
        "ORDER BY f.fid").fetchall()
    if opts.get("limit_features"):
        rows = rows[: opts["limit_features"]]
    for r in rows:
        f = Feat()
        (f.sf, f.site, f.typ, f.label, f.lat, f.lon, f.unc, f.date_raw, date_end, f.elev, f.total_len, f.note, f.site_name, f.alt_names,
         f.country, f.region, f.igsn, f.parent, f.fid, f.site_fid, f.coords, f.acc) = r
        f.idx = len(w.feats)
        f.unc = float(f.unc) if f.unc is not None else 1000.0
        f.date = parse_date(f.date_raw)
        f.date2 = parse_date(date_end)
        f.camp_raw, f.camp = campaign_keys(f.note)
        f.lit = f.typ == LIT_TYPE
        f.altids = list(w.alt_by_entity.get(("sampling_feature", f.sf), [])) + list(w.alt_by_entity.get(("site", f.site), []))
        f.names = _names(f.label, f.site_name, f.alt_names, f.altids)
        f.name_keys = [(role, t, LabelKeys(t)) for role, t in f.names]
        f.srcs = frozenset()
        f.n_samples = 0
        w.feats.append(f)
        w.by_sf[f.sf] = f.idx
    n = len(w.feats)
    # ---- key rarity (each feature counts once per key) ---------------------------------------------------------
    for f in w.feats:
        ks = set()
        for _, _, lk in f.name_keys:
            for _, k in lk.keys():
                ks.add(k)
            ks.add(lk.exact)
        for k in ks:
            w.name_count[k] += 1
    # ---- sources per feature -----------------------------------------------------------------------------------
    srcs = defaultdict(set)
    q = """SELECT s.sf_id, o.source_id FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id WHERE o.entity_kind = 'sample' GROUP BY 1, 2
           UNION SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'sampling_feature'
           UNION SELECT sf_id, source_id FROM interval
           UNION SELECT sf_id, source_id FROM aggregate WHERE sf_id IS NOT NULL
           UNION SELECT sf_id, source_id FROM measurement WHERE sf_id IS NOT NULL GROUP BY 1, 2
           UNION SELECT s.sf_id, m.source_id FROM measurement m JOIN sample s ON s.sample_id = m.sample_id GROUP BY 1, 2"""
    for sf, src in con.execute(q):
        srcs[sf].add(src)
    # a feature with no row of its own in any source (a literature record loaded without an occurrence): the aggregates of its site
    site_srcs = defaultdict(set)
    for site, src in con.execute("SELECT site_id, source_id FROM aggregate GROUP BY 1, 2"):
        site_srcs[site].add(src)
    no_src = 0
    for f in w.feats:
        s = srcs.get(f.sf)
        if not s:
            s = site_srcs.get(f.site, set())
            if not s:
                no_src += 1
        f.srcs = frozenset(s)
    # a literature record with no row of its own in any source: the compilation named in its note ("IRYP v2 field-site record; ...") when exactly
    # one source's citation carries that name
    inferred = 0
    for f in w.feats:
        if f.srcs:
            continue
        m = re.match(r"\s*([A-Z]{3,}[A-Za-z0-9]*(?:\s+v?\d+(?:\.\d+)?)?)", f.note or "")
        if not m:
            continue
        hits = [sid for sid, s in w.sources.items() if m.group(1) in (s.citation or "")]
        if len(hits) == 1:
            f.srcs = frozenset(hits)
            inferred += 1
            no_src -= 1
    w.notes["features_source_inferred_from_note"] = inferred
    w.notes["features_without_any_source"] = no_src
    for sf, k in con.execute("SELECT sf_id, COUNT(*) FROM sample GROUP BY sf_id"):
        i = w.by_sf.get(sf)
        if i is not None:
            w.feats[i].n_samples = k
    log(f"world: {n} features, {len(w.sources)} sources, {no_src} features without any source link, {time.time() - t0:.1f} s")
    return w


def load_value_index(con, w, log=print):
    """Empirical distribution of every variable (values of non-derived scalar measurements on samples)."""
    t0 = time.time()
    k = 0
    for var, x, xn in con.execute(
            "SELECT variable_code, value_num, value_norm FROM measurement WHERE statistic = 'value' AND censoring = 'none' "
            "AND value_num IS NOT NULL AND aggregate_id IS NULL AND is_derived = 0"):
        w.vindex.add(var, xn if xn is not None else x)
        k += 1
    w.vindex.finish()
    log(f"value index: {k} values, {len(w.vindex.vals)} variables, {time.time() - t0:.1f} s")


def read_pangaea_raw(raw_dir, w, log=print):
    """Optional: 'Related to' / 'In supplement to' DOIs and the parent collection from the raw PANGAEA headers (data.tab, metainfo_es.xml)."""
    raw_dir = Path(raw_dir)
    if not raw_dir.is_dir():
        log(f"pangaea raw headers: {raw_dir} not found, source chain uses the stored citations only")
        return 0
    n = 0
    for d in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
        src = w.sources.get(f"src:pangaea:{d.name}")
        if src is None:
            continue
        tab = d / "data.tab"
        if tab.exists():
            try:
                with open(tab, encoding="utf-8", errors="replace") as fh:
                    head = []
                    for line in fh:
                        head.append(line)
                        if line.startswith("*/"):
                            break
                        if len(head) > 400:
                            break
                text = "".join(head)
                rel = re.search(r"^Related to:\t(.*?)(?=^\S|\Z)", text, re.S | re.M)
                if rel:
                    src.related.update(extract_dois(rel.group(1)))
                    src.cites.update(src.related)
                sup = re.search(r"In supplement to:(.*?)(?=^\S|\Z)", text, re.S | re.M)
                if sup:
                    src.supp.update(extract_dois(sup.group(1)))
                    src.cites.update(src.supp)
            except OSError:
                pass
        xml = d / "metainfo_es.xml"
        if xml.exists():
            try:
                t = xml.read_text(encoding="utf-8", errors="replace")
                m = re.search(r"<md:parentURI>([^<]+)</md:parentURI>", t)
                if m:
                    src.collection = m.group(1).strip().lower()
                for ref in re.findall(r"<md:reference [^>]*>.*?</md:reference>", t, re.S):
                    for u in re.findall(r"<md:URI>([^<]+)</md:URI>", ref):
                        src.related.update(extract_dois(u))
                src.cites.update(src.related)
            except OSError:
                pass
        n += 1
    log(f"pangaea raw headers read for {n} sources")
    return n


# =================================================================================================================
# samples of the compared features
# =================================================================================================================
import re as _re
_UNCERTAINTY_VAR = _re.compile(r"(?:_error|_err|_sd|_se|_std|_stdev|_uncertainty|_precision)$|(?:^|_)(?:sigma|stdev|error)(?:_|$)")


def load_samples(con, w, idxs, log=print):
    """Fill w.samples_cache[idx] -> [Samp] for the given feature indexes (those not cached yet)."""
    todo = [i for i in idxs if i not in w.samples_cache]
    if not todo:
        return
    t0 = time.time()
    con.execute("DROP TABLE IF EXISTS temp.inv")
    con.execute("CREATE TEMP TABLE inv(sf_id TEXT PRIMARY KEY)")
    for k in range(0, len(todo), 20000):                      # the connection is in autocommit mode: one transaction per chunk
        con.execute("BEGIN")
        con.executemany("INSERT OR IGNORE INTO inv VALUES (?)", [(w.feats[i].sf,) for i in todo[k:k + 20000]])
        con.execute("COMMIT")
    by = {}
    for sf, sid, label, mat, kind in con.execute(
            "SELECT s.sf_id, s.sample_id, s.label, s.material_type_code, s.sample_kind FROM sample s JOIN inv ON inv.sf_id = s.sf_id"):
        sp = Samp()
        sp.sid, sp.label, sp.mat, sp.kind = sid, label, mat, kind
        sp.keys = LabelKeys(label) if label else None
        sp.depth = sp.elev = None
        sp.meas = {}
        sp.srcs = set()
        by[sid] = (w.by_sf[sf], sp)
    for sid, axis, value, top, bottom, unit in con.execute(
            "SELECT p.sample_id, p.axis, p.value, p.top, p.bottom, p.unit FROM position p JOIN sample s ON s.sample_id = p.sample_id "
            "JOIN inv ON inv.sf_id = s.sf_id WHERE p.axis IN ('depth_below_surface', 'elevation_asl')"):
        iv = interval_m(value, top, bottom, unit)
        if iv is None or sid not in by:
            continue
        sp = by[sid][1]
        if axis == "depth_below_surface":
            if sp.depth is None or (iv[0] != iv[1] and sp.depth[0] == sp.depth[1]):
                sp.depth = iv
        elif sp.elev is None or (iv[0] != iv[1] and sp.elev[0] == sp.elev[1]):
            sp.elev = iv
    nm = 0
    for sid, var, given, x, unit, unorm, xn in con.execute(
            "SELECT m.sample_id, m.variable_code, m.value_as_given, m.value_num, m.unit_as_given, m.unit_norm, m.value_norm "
            "FROM measurement m JOIN sample s ON s.sample_id = m.sample_id JOIN inv ON inv.sf_id = s.sf_id "
            "WHERE m.statistic = 'value' AND m.censoring = 'none' AND m.value_num IS NOT NULL AND m.is_derived = 0"):
        if sid not in by or _UNCERTAINTY_VAR.search(var):
            continue                                       # +- values repeat within a lab and a dataset: no evidence of identity
        tol = tolerance_of_text(given) + 1e-9
        if xn is not None and unorm and x not in (None, 0):
            scale = abs(xn / x)
            ent = (xn, tol * scale, unorm)
        else:
            ent = (x, tol, (unit or "").strip().lower())
        by[sid][1].meas.setdefault(var, []).append(ent)
        nm += 1
    for sid, src in con.execute(
            "SELECT o.entity_id, o.source_id FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id JOIN inv ON inv.sf_id = s.sf_id "
            "WHERE o.entity_kind = 'sample' GROUP BY 1, 2"):
        if sid in by:
            by[sid][1].srcs.add(src)
    lists = defaultdict(list)
    for sid, (i, sp) in by.items():
        lists[i].append(sp)
    for i in todo:
        w.samples_cache[i] = lists.get(i, [])
    con.execute("DROP TABLE IF EXISTS temp.inv")
    log(f"samples loaded for {len(todo)} features: {len(by)} samples, {nm} values, {time.time() - t0:.1f} s")


def load_sample_values(con, log=print):
    """Every comparable value of every sample, for the value-identity channel and the contradiction check of hpc/linkage.py: statistic value
    or mean, a number without censoring, measured (not derived: a derived value repeats its inputs), not flagged questionable or bad, not an
    uncertainty column. -> ({sample_id: {variable: [(x, tolerance, unit, variable_as_given, value as given, source_id)]}},
    {(source_id, variable) that a source gives in several columns on one sample (grain-size classes, brGDGT compounds ...)})"""
    t0 = time.time()
    vals = defaultdict(dict)
    cols = defaultdict(set)
    n = 0
    for sid, var, as_given, given, x, unit, unorm, xn, src in con.execute(
            "SELECT sample_id, variable_code, variable_as_given, value_as_given, value_num, unit_as_given, unit_norm, value_norm, source_id "
            "FROM measurement WHERE sample_id IS NOT NULL AND statistic IN ('value', 'mean') AND censoring = 'none' AND value_num IS NOT NULL "
            "AND is_derived = 0 AND qc_flag NOT IN ('questionable', 'bad')"):
        if _UNCERTAINTY_VAR.search(var):
            continue
        tol = tolerance_of_text(given) + 1e-9
        if xn is not None and unorm and x not in (None, 0):
            ent = (xn, tol * abs(xn / x), unorm, as_given, x, src)
        else:
            ent = (x, tol, (unit or "").strip().lower(), as_given, x, src)
        vals[sid].setdefault(var, []).append(ent)
        cols[(sid, src, var)].add(as_given)
        n += 1
    multi = {(src, var) for (_, src, var), names in cols.items() if len(names) > 1}
    log(f"sample values: {n} values on {len(vals)} samples, {len(multi)} (source, variable) given in several columns, {time.time() - t0:.1f} s")
    return dict(vals), multi


def load_sample_places(con, w, log=print):
    """Feature, depth interval and sources of every sample of a loaded feature -> {sample_id: (feature idx, (top_m, bottom_m) or None,
    frozenset(sources), material)}. The depth rule is the one of load_samples (an interval beats a point)."""
    t0 = time.time()
    out = {}
    for sid, sf, mat in con.execute("SELECT sample_id, sf_id, material_type_code FROM sample"):
        i = w.by_sf.get(sf)
        if i is not None:
            out[sid] = [i, None, set(), mat]
    for sid, value, top, bottom, unit in con.execute(
            "SELECT sample_id, value, top, bottom, unit FROM position WHERE axis = 'depth_below_surface' AND sample_id IS NOT NULL"):
        r = out.get(sid)
        iv = interval_m(value, top, bottom, unit)
        if r is None or iv is None:
            continue
        if r[1] is None or (iv[0] != iv[1] and r[1][0] == r[1][1]):
            r[1] = iv
    for sid, src in con.execute("SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'sample' GROUP BY 1, 2"):
        r = out.get(sid)
        if r is not None:
            r[2].add(src)
    log(f"sample places: {len(out)} samples, {sum(1 for r in out.values() if r[1] is not None)} with a depth, {time.time() - t0:.1f} s")
    return {sid: (i, d, frozenset(s), mat) for sid, (i, d, s, mat) in out.items()}


# =================================================================================================================
# existing assertions
# =================================================================================================================
def read_assertions(con):
    """Every identity assertion: dict rows (rowid kept, so that the latest row of an asserter wins)."""
    cols = "rowid, assertion_id, entity_kind, a_id, b_id, relation, confidence, evidence, conflict_note, asserted_by, asserted_on"
    out = []
    for r in con.execute(f"SELECT {cols} FROM identity_assertion ORDER BY asserted_on, rowid"):
        out.append(dict(zip(("rowid", "assertion_id", "entity_kind", "a_id", "b_id", "relation", "confidence", "evidence", "conflict_note",
                             "asserted_by", "asserted_on"), r)))
    return out


def effective_edges(rows, kinds=("site", "sampling_feature", "sample"), min_conf=("certain", "probable")):
    """same_as edges that currently hold: per (asserter, kind, unordered pair, relation) the LATEST row counts; a pair is an edge when
    any asserter's latest row is certain or probable. Returns {kind: {frozenset({a, b}): best_confidence}} (certain beats probable)."""
    latest = {}
    for r in rows:
        if r["relation"] != "same_as" or r["entity_kind"] not in kinds:
            continue
        latest[(r["asserted_by"], r["entity_kind"], frozenset((r["a_id"], r["b_id"])))] = r["confidence"]
    out = {k: {} for k in kinds}
    rank = {"certain": 2, "probable": 1}
    for (_, kind, pair), conf in latest.items():
        if conf in min_conf and len(pair) == 2:
            cur = out[kind].get(pair)
            if cur is None or rank[conf] > rank[cur]:
                out[kind][pair] = conf
    return out


# =================================================================================================================
# writers
# =================================================================================================================
def write_assertions(con, rows):
    """INSERT OR IGNORE; returns the number of rows that were new."""
    before = con.total_changes
    con.executemany(
        "INSERT OR IGNORE INTO identity_assertion (assertion_id, entity_kind, a_id, b_id, relation, confidence, evidence, conflict_note, "
        "asserted_by, asserted_on) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(r["assertion_id"], r["entity_kind"], r["a_id"], r["b_id"], r["relation"], r["confidence"], r["evidence"], r["conflict_note"],
          r["asserted_by"], r["asserted_on"]) for r in rows])
    return con.total_changes - before


def write_issues(con, issues):
    before = con.total_changes
    con.executemany(
        "INSERT OR IGNORE INTO qc_issue (issue_id, entity_kind, entity_id, rule, severity, message, status, raised_by, raised_on) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [(i["issue_id"], i["entity_kind"], i["entity_id"], i["rule"], i["severity"], i["message"], "open", RAISED_BY, TODAY)
         for i in issues])
    return con.total_changes - before


PHYSICAL_DDL = """
CREATE TABLE IF NOT EXISTS physical_entity (
  entity_kind  TEXT NOT NULL CHECK (entity_kind IN ('site','sampling_feature','sample')),
  entity_id    TEXT NOT NULL,
  physical_id  TEXT NOT NULL,     -- one id per connected component of the certain/probable same_as graph (derived, rebuilt by hpc/linkage.py)
  n_members    INTEGER NOT NULL,
  is_canonical INTEGER NOT NULL CHECK (is_canonical IN (0,1)),   -- the member with the lowest rowid (the oldest record)
  PRIMARY KEY (entity_kind, entity_id)
);
CREATE INDEX IF NOT EXISTS ix_physical_id ON physical_entity(physical_id);
DROP VIEW IF EXISTS v_physical_sampling_feature;
CREATE VIEW v_physical_sampling_feature AS
  SELECT f.sf_id AS entity_id, COALESCE(p.physical_id, f.sf_id) AS physical_id, COALESCE(p.n_members, 1) AS n_members,
         COALESCE(p.is_canonical, 1) AS is_canonical
  FROM sampling_feature f LEFT JOIN physical_entity p ON p.entity_kind = 'sampling_feature' AND p.entity_id = f.sf_id;
DROP VIEW IF EXISTS v_physical_sample;
CREATE VIEW v_physical_sample AS
  SELECT s.sample_id AS entity_id, COALESCE(p.physical_id, s.sample_id) AS physical_id, COALESCE(p.n_members, 1) AS n_members,
         COALESCE(p.is_canonical, 1) AS is_canonical
  FROM sample s LEFT JOIN physical_entity p ON p.entity_kind = 'sample' AND p.entity_id = s.sample_id;
DROP VIEW IF EXISTS v_physical_site;
CREATE VIEW v_physical_site AS
  SELECT t.site_id AS entity_id, COALESCE(p.physical_id, t.site_id) AS physical_id, COALESCE(p.n_members, 1) AS n_members,
         COALESCE(p.is_canonical, 1) AS is_canonical
  FROM site t LEFT JOIN physical_entity p ON p.entity_kind = 'site' AND p.entity_id = t.site_id;
"""


def rebuild_physical_entity(con, rows, gpkg_module=None):
    """rows: (entity_kind, entity_id, physical_id, n_members, is_canonical). Derived table: dropped and refilled."""
    con.execute("DROP VIEW IF EXISTS v_physical_sampling_feature")
    con.execute("DROP VIEW IF EXISTS v_physical_sample")
    con.execute("DROP VIEW IF EXISTS v_physical_site")
    con.execute("DROP TABLE IF EXISTS physical_entity")
    con.executescript(PHYSICAL_DDL)
    con.executemany("INSERT INTO physical_entity VALUES (?,?,?,?,?)", rows)
    if gpkg_module is not None:
        try:
            gpkg_module.register_attribute_table(con, "physical_entity")
        except sqlite3.Error:
            pass
    return len(rows)


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO psdb_meta (key, value) VALUES (?, ?)", (key, value))
