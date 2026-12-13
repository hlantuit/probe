"""Identity linkage and error detection for PROBE (the permafrost sample database, working label PSDB). Run it AFTER every loader and
BEFORE hpc/scope_check.py. It links, flags and counts; it never merges, deletes or corrects a record.

What it does (details in the docstrings of hpc/linkage_lib.py, linkage_score.py, linkage_detectors.py):
 1. Candidate pairs of sampling features, never all against all. Blocks: (a) space, in a multi-level grid whose cell size follows the
    location uncertainty; (b) normalised names (case, separators, leading zeros, Cyrillic transliteration, generic words, expedition
    prefixes, typos); (c) PANGAEA campaign and sampling year; (d) citation links between sources (supplement-to / related-to DOIs, the
    source_citation table, shared collection). Two features that one source lists as separate rows are never candidates (that source holds
    them apart); duplicates INSIDE a source are a detector, not a link.
 2. Score = sum of evidence weights in bits (Fellegi-Sunter style, every weight in linkage_lib.WEIGHTS and in summary_linkage.json):
    distance against the combined location uncertainty, name agreement (rare names count more), feature type, dates, campaign, hole depth,
    elevation, country, source chain, identifiers, depth profiles (cm/m unit errors allowed) and value fingerprints (identical values of
    the same variable at the same depths, within the stated rounding). Classes certain / probable / possible by explicit rules.
 3. identity_assertion rows (relation same_as) for certain and probable pairs at the sampling_feature, sample and site level, each with an
    evidence list and a conflict note; asserted_by 'rule:linkage'; deterministic ids, INSERT OR IGNORE, so a rerun adds nothing. A pair
    another rule already asserted at the same or a higher class is not written again. Possible pairs go to hpc/out/linkage_review.csv.
 3b. Sample values (2026-11-04): a value-identity channel links two samples of different sources at the same place and depth that share
    identical non-integer values (a sample copied into a compilation or another version of a database, whatever its feature is called); a
    contradiction check holds at possible any same_as of any rule whose two samples share a variable that differs by more than 10 %.
 4. Detectors (hpc/linkage_detectors.py) write qc_issue rows and hpc/out/qc_review.csv: label reused for different things, coordinate
    conflicts between two features and between the two sources of ONE merged feature (offsets shared by many features of a source pair are
    one issue per source pair), longitude sign flips and swapped coordinates, points outside the stated country or at sea, duplicate rows
    inside a source, sample labels that differ by a typo, depth unit errors, elevation / depth contradictions.
 5. Connected components of the certain/probable same_as graph = the physical-entity view: table physical_entity (derived, rebuilt every
    run) and views v_physical_site / v_physical_sampling_feature / v_physical_sample. UNIQUE counts are in summary_linkage.json and, next to
    the existing totals, in dashboard/count_compilation.py.
 6. hpc/out/summary_linkage.json (pairs blocked, scored, asserted by class and level; detector hits; unique counts; precision checks)
    and hpc/out/linkage_audit_sample.csv (50 random asserted pairs with their evidence, for the authors to check).

The database is only appended to (identity_assertion, qc_issue, psdb_meta key 'linkage_last_run') plus the derived table physical_entity.
Do not run it on db/psdb.gpkg while a loader job is running: chain it with --dependency (see hpc/jobs/linkage.sbatch).

  python hpc/linkage.py [--db PATH] [--out-dir DIR] [--dry-run] [--limit-features N] [--no-detectors] [--no-samples]
                        [--pangaea-raw DIR] [--landmask PATH] [--seed N] [--audit-n 50]
Exit code 3 and a PROBLEMS list when an invariant fails (a component that holds two features of one source, a dangling id, ...).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PSDB = Path(os.environ.get("PSDB", HERE.parent))
DATA = Path(os.environ.get("DATA", PSDB / "hpc" / "out"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PSDB / "schema"))
from gidb import gpkg, ids  # noqa: E402

import linkage_io as IO  # noqa: E402
import linkage_lib as L  # noqa: E402
import linkage_score as SC  # noqa: E402
from linkage_lib import WEIGHTS as WT  # noqa: E402

TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = IO.RAISED_BY
T0 = time.time()
BLK = {"spatial": 1, "label": 2, "campaign": 4, "citation": 8, "typo": 16, "year": 32, "values": SC.BLK_VALUES}
COARSE_M = 25000.0                       # campaign / citation blocks: coarse proximity
MAX_CAMPAIGN_BLOCK = 400
MAX_YEAR_NEIGHBOURS = 400
FP_MIN_SHARED_KEYS = 3                    # value-fingerprint block: shared (variable, value, depth) keys
FP_MAX_KEY_FEATURES = 20
MAX_TYPO_BLOCK = 30
LEVEL_OF = {"sampling_feature": "sampling_feature", "sample": "sample", "site": "site"}


def _rss_gb():
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576.0           # Linux: kilobytes
    except (ImportError, ValueError, OSError):
        return 0.0


def log(*a):
    print(f"[{time.time() - T0:7.1f}s {_rss_gb():4.1f}G]", *a, flush=True)


def held_apart(fi, fj):
    """True when a source lists the two features as separate rows. Two literature site records (several studies naming one locality) do
    not hold anything apart."""
    return bool(fi.srcs & fj.srcs) and not (fi.lit and fj.lit)


# =================================================================================================================
# 1. candidate pairs
# =================================================================================================================
def build_candidates(world, stats, con=None):
    feats = world.feats
    cand = {}

    def add(i, j, bit):
        if i == j:
            return
        if i > j:
            i, j = j, i
        cand[(i, j)] = cand.get((i, j), 0) | bit

    # ---- (a) space ------------------------------------------------------------------------------------------------
    sp = L.SpatialIndex(zmax=WT["spatial_zmax"], max_combined_m=WT["spatial_max_combined_m"])
    dens = L.DensityGrid(WT["density_floor_per_km2"])
    for f in feats:
        dens.add(f.lat, f.lon)
        if sp.add(f.idx, f.lat, f.lon, f.unc) is None:
            stats["features_not_in_spatial_index_uncertainty_over_12800_m"] += 1
    for i, j, d, rc in sp.pairs():
        stats["spatial_pairs_raw"] += 1
        if held_apart(feats[i], feats[j]):
            stats["spatial_pairs_excluded_same_source"] += 1
            continue
        add(i, j, BLK["spatial"])
    log(f"blocking (a) space: {stats['spatial_pairs_raw']} raw pairs, {stats['spatial_pairs_excluded_same_source']} held apart by a shared source")
    # ---- (b) names --------------------------------------------------------------------------------------------------
    blocks = defaultdict(list)
    for f in feats:
        ks = set()
        for _, _, lk in f.name_keys:
            for _, k in lk.keys():
                ks.add(k)
        for k in ks:
            if len(k) >= 3 and not (k.isdigit() and len(k) <= 4):
                blocks[k].append(f.idx)
    for k, lst in blocks.items():
        n = len(lst)
        if n < 2:
            continue
        if n > WT["label_generic_count"]:
            stats["label_blocks_skipped_too_large"] += 1
            stats["label_blocks_skipped_features"] += n
            continue
        for a in range(n):
            for b in range(a + 1, n):
                i, j = lst[a], lst[b]
                if held_apart(feats[i], feats[j]):
                    stats["label_pairs_excluded_same_source"] += 1
                    continue
                add(i, j, BLK["label"])
    tb = defaultdict(list)
    for f in feats:
        lk = f.name_keys[0][2] if f.name_keys else None
        if lk is None:
            continue
        e = lk.exact
        if 5 <= len(e) <= 16 and any(c.isdigit() for c in e) and any(c.isalpha() for c in e):
            tb["c:" + lk.conf].append(f.idx)
            for p in range(len(e)):
                tb["d:" + e[:p] + e[p + 1:]].append(f.idx)
    for k, lst in tb.items():
        n = len(lst)
        if n < 2 or n > MAX_TYPO_BLOCK:
            continue
        lst = sorted(set(lst))
        for a in range(len(lst)):
            for b in range(a + 1, len(lst)):
                i, j = lst[a], lst[b]
                if not held_apart(feats[i], feats[j]):
                    add(i, j, BLK["typo"])
    log(f"blocking (b) names: {sum(1 for v in cand.values() if v & BLK['label'])} pairs from {len(blocks)} keys, "
        f"{sum(1 for v in cand.values() if v & BLK['typo'])} typo candidates")
    # ---- (c) campaign (and year through the scoring) ------------------------------------------------------------------
    cb = defaultdict(list)
    for f in feats:
        for k in f.camp:
            cb[k].append(f.idx)
    for k, lst in cb.items():
        lst = sorted(set(lst))
        n = len(lst)
        if n < 2:
            continue
        if n > MAX_CAMPAIGN_BLOCK:
            stats["campaign_blocks_skipped_too_large"] += 1
            continue
        for a in range(n):
            fa = feats[lst[a]]
            for b in range(a + 1, n):
                fb = feats[lst[b]]
                if held_apart(fa, fb):
                    continue
                if L.haversine_m(fa.lat, fa.lon, fb.lat, fb.lon) <= COARSE_M:
                    add(lst[a], lst[b], BLK["campaign"])
    log(f"blocking (c) campaign: {sum(1 for v in cand.values() if v & BLK['campaign'])} pairs from {len(cb)} campaigns")
    # ---- (d) citation links between sources ---------------------------------------------------------------------------
    doi_to_src = {s.doi: sid for sid, s in world.sources.items() if s.doi}
    links = set()
    for sid, s in world.sources.items():
        for d in s.cites:
            t = doi_to_src.get(d)
            if t and t != sid:
                links.add(tuple(sorted((sid, t))))
    by_supp, by_coll = defaultdict(list), defaultdict(list)
    for sid, s in world.sources.items():
        for d in s.supp:
            by_supp[d].append(sid)
        if s.collection:
            by_coll[s.collection].append(sid)
    by_author = defaultdict(list)                       # datasets of one first author and one year (Schwamborn 2002: six datasets, one expedition)
    for sid, s_ in world.sources.items():
        if s_.authors and s_.year:
            by_author[(s_.authors[0], s_.year)].append(sid)
    for grp in list(by_supp.values()) + list(by_coll.values()) + list(by_author.values()):
        if 2 <= len(grp) <= 40:
            for a in range(len(grp)):
                for b in range(a + 1, len(grp)):
                    links.add(tuple(sorted((grp[a], grp[b]))))
    for a, b in world.cited_pairs:
        if a != b:
            links.add(tuple(sorted((a, b))))
    by_src = defaultdict(list)
    for f in feats:
        for s in f.srcs:
            by_src[s].append(f.idx)
    grids = {}
    for sa, sb in links:
        fa, fb = by_src.get(sa), by_src.get(sb)
        if not fa or not fb:
            continue
        small, big, bsrc = (fa, fb, sb) if len(fa) <= len(fb) else (fb, fa, sa)
        if len(small) * len(big) <= 3000:
            for i in small:
                for j in big:
                    if not (feats[i].srcs & feats[j].srcs) and L.haversine_m(feats[i].lat, feats[i].lon, feats[j].lat, feats[j].lon) <= COARSE_M:
                        add(i, j, BLK["citation"])
        else:
            g = grids.get(bsrc)
            if g is None:
                g = grids[bsrc] = L._Grid(COARSE_M)
                for j in big:
                    g.add(j, feats[j].lat, feats[j].lon)
            for i in small:
                for j in g.near(feats[i].lat, feats[i].lon, COARSE_M):
                    if not (feats[i].srcs & feats[j].srcs) and L.haversine_m(feats[i].lat, feats[i].lon, feats[j].lat, feats[j].lon) <= COARSE_M:
                        add(i, j, BLK["citation"])
    log(f"blocking (d) citation links: {len(links)} linked source pairs, {sum(1 for v in cand.values() if v & BLK['citation'])} pairs")
    # ---- (e) sampling year: features of one year within 25 km (a different source) ----------------------------------------------------
    year_grids = {}
    for f in feats:
        if f.date:
            year_grids.setdefault(f.date[0], L._Grid(COARSE_M)).add(f.idx, f.lat, f.lon)
    for f in feats:
        if not f.date:
            continue
        near = [j for j in year_grids[f.date[0]].near(f.lat, f.lon, COARSE_M) if j > f.idx]
        if len(near) > MAX_YEAR_NEIGHBOURS:
            stats["year_blocks_skipped_too_many_neighbours"] += 1
            continue
        for j in near:
            g = feats[j]
            if not held_apart(f, g) and L.haversine_m(f.lat, f.lon, g.lat, g.lon) <= COARSE_M:
                add(f.idx, j, BLK["year"])
    log(f"blocking (e) year: {sum(1 for v in cand.values() if v & BLK['year'])} pairs")
    # ---- (f) value fingerprints: the same (variable, printed value, depth) in at least three places of two features ------------------------
    if con is not None:
        t0 = time.time()
        keyf = defaultdict(set)
        q = ("SELECT s.sf_id, m.variable_code, m.value_num, COALESCE(p.top, p.value, p.bottom), COALESCE(p.bottom, p.value, p.top), p.unit "
             "FROM measurement m JOIN sample s ON s.sample_id = m.sample_id "
             "JOIN position p ON p.sample_id = s.sample_id AND p.axis = 'depth_below_surface' "
             "WHERE m.statistic = 'value' AND m.censoring = 'none' AND m.value_num IS NOT NULL AND m.is_derived = 0 AND m.value_num <> 0")
        k_unit = {"m": 100.0, "cm": 1.0, "mm": 0.1}
        for sf, var, x, top, bot, unit in con.execute(q):
            if IO._UNCERTAINTY_VAR.search(var):
                continue
            i = world.by_sf.get(sf)
            f = k_unit.get(unit)
            if i is None or f is None or top is None:
                continue
            keyf[(var, f"{x:.6g}", round(top * f), round(bot * f))].add(i)
        shared = defaultdict(int)
        for k, fs in keyf.items():
            if 2 <= len(fs) <= FP_MAX_KEY_FEATURES:
                fl = sorted(fs)
                for a in range(len(fl)):
                    for b in range(a + 1, len(fl)):
                        if not held_apart(feats[fl[a]], feats[fl[b]]):
                            shared[(fl[a], fl[b])] += 1
        for (i, j), n in shared.items():
            if n >= FP_MIN_SHARED_KEYS:
                add(i, j, BLK["values"])
        stats["value_fingerprint_keys_shared_by_2_to_20_features"] = sum(1 for fs in keyf.values() if 2 <= len(fs) <= FP_MAX_KEY_FEATURES)
        log(f"blocking (f) value fingerprints: {sum(1 for v in cand.values() if v & BLK['values'])} pairs from {len(keyf)} keys, {time.time() - t0:.1f} s")
    for name, bit in BLK.items():
        stats[f"pairs_blocked_by_{name}"] = sum(1 for v in cand.values() if v & bit)
    stats["pairs_blocked_unique"] = len(cand)
    stats["linked_source_pairs"] = len(links)
    return cand, dens


# =================================================================================================================
# 2. scoring
# =================================================================================================================
def keep_pair(p):
    """Pairs worth keeping after scoring: a class, or evidence a detector or a reviewer wants to see."""
    if p.rank >= 1 or p.composite:
        return True
    if p.hard or p.fp_bits >= 5.0:
        return True
    if p.label and not p.label[4] and p.label[0][0] in "0123" and p.bits.get("label", 0) >= 6.0:
        return True
    return False


def score_all(con, world, cand, dens, opts, stats):
    feats = world.feats
    results = {}
    t0 = time.time()
    pairs = []
    for (i, j), blk in cand.items():
        p = SC.stage1(world, dens, feats[i], feats[j], blk)
        pairs.append(p)
    stats["pairs_scored_stage1"] = len(pairs)
    log(f"stage 1 scored {len(pairs)} pairs in {time.time() - t0:.1f} s")
    need = [p for p in pairs if SC.wants_stage2(p) and not (feats[p.i].lit or feats[p.j].lit)
            and feats[p.i].n_samples and feats[p.j].n_samples] if not opts["no_samples"] else []
    involved = sorted({p.i for p in need} | {p.j for p in need})
    stats["pairs_scored_stage2"] = len(need)
    stats["features_with_samples_loaded"] = len(involved)
    if involved:
        IO.load_samples(con, world, involved, log=log)
    t1 = time.time()
    for p in need:
        SC.stage2(world, p, feats[p.i], feats[p.j])
    log(f"stage 2 (depth profiles, value fingerprints) for {len(need)} pairs in {time.time() - t1:.1f} s")
    for p in pairs:
        SC.classify(p)
        sc, ch, rk = SC.classify(p, use_values=False)
        p.score_wo_values, p.rank_wo_values = sc, rk
        stats[f"pairs_scored_class_{p.cls}"] += 1
        if p.label_disagree and p.rank < 2 and not p.hard:          # two specific names that differ and no rule links them: distinct things
            world.cannot.setdefault(p.i, set()).add(p.j)
            world.cannot.setdefault(p.j, set()).add(p.i)
            stats["pairs_marked_distinct_names_differ"] += 1
        if keep_pair(p):
            results[(p.i, p.j)] = p
    stats["pairs_kept_after_scoring"] = len(results)
    return results


# =================================================================================================================
# 3. resolution: one feature, one partner per source; no component holds two features of one source
# =================================================================================================================
def resolve(world, results, existing_edges, stats):
    feats = world.feats
    acc = [p for p in results.values() if p.rank >= 2 and not (feats[p.i].lit or feats[p.j].lit)]
    inc = defaultdict(list)
    for p in acc:
        inc[p.i].append(p)
        inc[p.j].append(p)
    demote = {}
    # a feature that matches two features that are distinct from each other is a composite or compilation record (a lake record that
    # re-publishes cores 5, 7 and 17): it is not the same feature as any of them, only its samples are the same samples
    for idx, lst in inc.items():
        partners = [(p.j if p.i == idx else p.i, p) for p in lst]
        pair = next(((a, b) for x, (a, pa) in enumerate(partners) for (b, pb) in partners[x + 1:] if b in world.cannot.get(a, ())), None)
        if pair:
            for _, p in partners:
                demote.setdefault(id(p), (p, f"'{feats[idx].label}' matches several features that are distinct from each other "
                                             f"('{feats[pair[0]].label}', '{feats[pair[1]].label}'): a composite or compilation record, not the same "
                                             f"feature as any of them; its samples are linked where depth and values agree"))
                p.composite = True
    for idx, lst in inc.items():
        if len(lst) < 2:
            continue
        lst = sorted(lst, key=lambda p: -p.score)
        for a in range(len(lst)):
            for b in range(a + 1, len(lst)):
                pa, pb = lst[a], lst[b]
                ja = pa.j if pa.i == idx else pa.i
                jb = pb.j if pb.i == idx else pb.i
                if feats[ja].srcs & feats[jb].srcs:
                    if pa.score - pb.score < WT["ambiguity_margin_bits"]:
                        for p, other, oj in ((pa, pb, jb), (pb, pa, ja)):
                            demote.setdefault(id(p), (p, f"ambiguous: '{feats[idx].label}' also matches '{feats[oj].label}' "
                                                         f"({other.score:.1f} against {p.score:.1f} bits) and a source holds those two apart"))
                    else:
                        demote.setdefault(id(pb), (pb, f"another partner scores {pa.score - pb.score:.1f} bits higher "
                                                       f"('{feats[ja].label}') and a source holds the two partners apart"))
    for p, why in demote.values():
        p.demoted, p.rank, p.cls = why, 1, "possible"
        stats["demoted_composite_record" if p.composite else "demoted_ambiguous_or_outscored"] += 1
    uf = L.SourceConstrainedUF(cannot=world.cannot)
    for f in feats:
        uf.add(f.idx, f.srcs)
    for pair, conf in existing_edges.get("sampling_feature", {}).items():
        a, b = tuple(pair)
        if a in world.by_sf and b in world.by_sf:
            uf.union(world.by_sf[a], world.by_sf[b])
    order = sorted((p for p in acc if p.rank >= 2), key=lambda p: (-p.rank, -p.score, p.i, p.j))
    for p in order:
        if not uf.union(p.i, p.j):
            kind, what = uf.last_refusal or ("source", [])
            if kind == "distinct":
                p.demoted = f"merging would join features that are distinct from each other: '{feats[what[0]].label}' and '{feats[what[1]].label}'"
                stats["demoted_would_join_distinct_features"] += 1
            else:
                p.demoted = "merging would put two features of one source in one entity: " + ", ".join(what[:3])
                stats["demoted_source_conflict"] += 1
            p.rank, p.cls = 1, "possible"
    return uf


# =================================================================================================================
# 4. assertion rows
# =================================================================================================================
def pair_ids(a, b):
    return (a, b) if a <= b else (b, a)


def make_row(kind, a, b, conf, evidence, conflict):
    a, b = pair_ids(a, b)
    return {"assertion_id": ids.stable("asr", "linkage", kind, a, b, "same_as", conf), "entity_kind": kind, "a_id": a, "b_id": b,
            "relation": "same_as", "confidence": conf, "evidence": json.dumps(evidence, ensure_ascii=False),
            "conflict_note": conflict, "asserted_by": RAISED_BY, "asserted_on": TODAY}


def build_assertions(world, results, other_edges, own_latest, opts, stats):
    """-> rows (new ones to write), final (every asserted pair of this run incl. already present), review_extra (sample-level possible).
    A pair is not written again when another rule holds it at the same or a higher class, or when this rule's own latest row for it already
    says the same class; a different class (higher, lower, or back from a withdrawal) is a new row (insert-only, the latest row counts).
    A composite record (it matches several features that are distinct from each other) gets sample-level rows only."""
    feats = world.feats
    rows, final, review_samples = [], [], []
    rank = {"certain": 3, "probable": 2, "possible": 1}

    def present(kind, a, b, conf):
        c = other_edges.get(kind, {}).get(frozenset((a, b)))
        if c is not None and rank[c] >= rank[conf]:
            return True
        return own_latest.get((kind, frozenset((a, b)))) == conf

    site_pairs = {}
    sample_uf = L.SourceConstrainedUF()

    def add_samples(p, parent_text, parent_rank, a, b):
        SA, SB = world.samples_cache.get(p.i) or [], world.samples_cache.get(p.j) or []
        if not SA or not SB:
            return
        byA, byB = {s.sid: s for s in SA}, {s.sid: s for s in SB}
        for e in SC.sample_pairs(world, p, SA, SB):
            scls = SC.sample_class(parent_rank, e)
            sa, sb = byA[e["a"]], byB[e["b"]]
            if scls is None:
                if e["how"] in ("depth", "elev") and e["material_ok"] and not e["differ"] and len(review_samples) < opts["max_review_samples"]:
                    review_samples.append((p, e, sa, sb))
                else:
                    stats["sample_pairs_matched_not_asserted"] += 1
                continue
            sample_uf.add(sa.sid, sa.srcs)
            sample_uf.add(sb.sid, sb.srcs)
            if not sample_uf.union(sa.sid, sb.sid):
                stats["sample_pairs_demoted_source_conflict"] += 1
                continue
            x, y = pair_ids(sa.sid, sb.sid)
            if present("sample", x, y, scls):
                stats["sample_pairs_unchanged_or_held_by_another_rule"] += 1
                final.append({"level": "sample", "class": scls, "a": x, "b": y, "row": None, "pair": p, "e": e})
                continue
            confl = None
            if e["differ"]:
                confl = "compared values differ: " + "+".join(sorted(e["differ"]))
            if p.unit_factor:
                confl = (confl + "; " if confl else "") + f"depths agree only after a factor {p.unit_factor:g} (cm against m?)"
            row = make_row("sample", x, y, scls, SC.sample_evidence(e, parent_text), confl)
            rows.append(row)
            final.append({"level": "sample", "class": scls, "a": x, "b": y, "row": row, "pair": p, "e": e})
            if p.composite:
                stats["sample_pairs_of_composite_records"] += 1

    for p in sorted(results.values(), key=lambda p: (-p.rank, -p.score, p.i, p.j)):
        A, B = feats[p.i], feats[p.j]
        a, b = pair_ids(A.sf, B.sf)
        if p.composite and not p.lit:
            # a composite record shares samples with a core only where the two are in the same place (or the names agree)
            if not opts["no_samples"] and (p.loc_state in ("agree", "near") or p.hard or (p.label and p.label[0][0] in "0123")):
                add_samples(p, f"parent_features_are_a_composite_record_pair:{a}~{b}", 2, a, b)
            continue
        if p.rank < 2:
            continue
        conf = p.cls
        if p.lit:
            # a placeholder site record: same locality, never the same sampling feature
            key = pair_ids(A.site, B.site)
            if A.site != B.site and key not in site_pairs:
                site_pairs[key] = (conf, [f"sampling_feature_pair_is_a_literature_site_record:{A.sf}~{B.sf}"] + SC.evidence_list(p), SC.conflict_text(p), p)
            continue
        if p.loc_state != "agree":
            stats["feature_pairs_asserted_beyond_combined_uncertainty_validator_warns"] += 1      # gidb.validator identity_location_conflict; the conflict is in conflict_note
        if present("sampling_feature", a, b, conf):
            stats["feature_pairs_unchanged_or_held_by_another_rule"] += 1
            final.append({"level": "sampling_feature", "class": conf, "a": a, "b": b, "row": None, "pair": p})
            aid = ids.stable("asr", "linkage", "sampling_feature", a, b, "same_as", conf)
        else:
            row = make_row("sampling_feature", a, b, conf, SC.evidence_list(p), SC.conflict_text(p))
            rows.append(row)
            final.append({"level": "sampling_feature", "class": conf, "a": a, "b": b, "row": row, "pair": p})
            aid = row["assertion_id"]
        if A.site != B.site:
            key = pair_ids(A.site, B.site)
            cur = site_pairs.get(key)
            if cur is None or rank[conf] > rank[cur[0]]:
                site_pairs[key] = (conf, [f"feature_pair_same_as:{aid}", f"names:'{A.label}'~'{B.label}'", L.RULES_VERSION], SC.conflict_text(p), p)
        if not opts["no_samples"]:
            add_samples(p, f"parent_sampling_feature_same_as:{aid}", p.rank, a, b)
    # ---- sites ----
    site_uf = L.SourceConstrainedUF()
    site_src = defaultdict(set)
    for f in feats:
        if not f.lit:
            site_src[f.site] |= set(f.srcs)
    for key, (conf, ev, confl, p) in sorted(site_pairs.items(), key=lambda kv: -rank[kv[1][0]]):
        a, b = key
        site_uf.add(a, site_src.get(a, ()))
        site_uf.add(b, site_src.get(b, ()))
        if not site_uf.union(a, b):
            stats["site_pairs_demoted_source_conflict"] += 1
            continue
        if present("site", a, b, conf):
            stats["site_pairs_unchanged_or_held_by_another_rule"] += 1
            final.append({"level": "site", "class": conf, "a": a, "b": b, "row": None, "pair": p})
            continue
        row = make_row("site", a, b, conf, ev, confl)
        rows.append(row)
        final.append({"level": "site", "class": conf, "a": a, "b": b, "row": row, "pair": p})
    return rows, final, review_samples


def withdrawals(con, world, results, existing_rows, final, stats):
    """A pair that rule:linkage asserted as certain or probable earlier and no longer reaches probable gets a superseding row at class 'possible'
    (insert-only: the older row stays, the LATEST row of an asserter counts). Pairs whose entities are gone are left alone."""
    now = {(x["level"], frozenset((x["a"], x["b"]))) for x in final}
    latest = {}
    for r in existing_rows:
        if r["asserted_by"] == RAISED_BY and r["relation"] == "same_as" and r["entity_kind"] in ("site", "sampling_feature", "sample"):
            latest[(r["entity_kind"], frozenset((r["a_id"], r["b_id"])))] = r
    sites = {f.site for f in world.feats}
    rows = []
    for (kind, pair), r in latest.items():
        if r["confidence"] not in ("certain", "probable") or (kind, pair) in now or len(pair) != 2:
            continue
        a, b = sorted(pair)
        if kind == "sampling_feature":
            if a not in world.by_sf or b not in world.by_sf:
                continue
            p = results.get(tuple(sorted((world.by_sf[a], world.by_sf[b]))))
            why = (p.demoted or ("; ".join(p.caps) if p.caps else f"score {p.score:.1f} bits, class {p.cls}")) if p else "no evidence above the possible class is left"
        elif kind == "site":
            if a not in sites or b not in sites:
                continue
            why = "the feature pairs behind this site pair no longer reach probable"
        else:
            if con.execute("SELECT COUNT(*) FROM sample WHERE sample_id IN (?, ?)", (a, b)).fetchone()[0] != 2:
                continue
            why = "the sample pair no longer matches (parent feature pair, depth or values)"
        rows.append(make_row(kind, a, b, "possible", ["withdrawn_on_rerun:rule:linkage no longer reaches probable", L.RULES_VERSION],
                             f"was {r['confidence']} ({r['asserted_on']}); now: {why}"))
        stats[f"withdrawn_{kind}"] += 1
    return rows


# =================================================================================================================
# 4b. sample values: the value-identity channel and the contradiction check (rules value_identity / value_contradiction of WEIGHTS)
# =================================================================================================================
def _src_key(srcs):
    return "+".join(sorted(srcs))


def _by_column(multi, va, vb):
    """Variables of a sample pair that one of the pair's sources gives in several columns: compared column by column."""
    return {var for var in set(va) & set(vb) for r in va[var] + vb[var] if (r[5], var) in multi}


def value_identity_channel(world, dens, places, vals, multi, final, other_edges, own_latest, stats):
    """The same physical sample in two sources, found by its values: two samples of different sources (no source in common, so two records
    of one version of a database are never linked, its versions are, as in hpc/link_db_versions.py) at the same place and depth that share
    identical non-integer values and no value that disagrees beyond rounding (linkage_lib.value_identity). Their features need not be linked:
    a compilation re-publishes samples under other names and rounded positions, which is how the feature-level scoring missed them.
    Blocked on (variable, unit, value to 4 decimals) of non-integer values and a sweep over depth; a value that more than value_identity_max_window
    samples share at one depth is skipped as a key. Class 'probable' (what values alone prove for a sample pair: compare sample_class and
    the database versions); a pair another rule or this run already holds is not written again; a pair that would put two samples of one
    source into one component is not written (stats). -> (rows, final entries)."""
    t0 = time.time()
    feats = world.feats
    tol = WT["value_identity_depth_tol_m"] + 1e-6
    keys = defaultdict(set)
    for sid, vd in vals.items():
        pl = places.get(sid)
        if pl is None or pl[1] is None or not pl[2]:
            continue
        for var, rs in vd.items():
            for x, _, unit, _, given, _ in rs:
                if L.is_non_integer(given):
                    keys[(var, unit, round(x, WT["value_identity_decimals"]))].add(sid)
    shared = Counter()
    for k, sids in keys.items():
        if len(sids) < 2:
            continue
        lst = sorted(sids, key=lambda s: places[s][1][0])
        n = len(lst)
        for a in range(n):
            pa = places[lst[a]]
            window = []
            for b in range(a + 1, n):
                pb = places[lst[b]]
                if pb[1][0] - pa[1][0] > tol or len(window) > WT["value_identity_max_window"]:
                    break
                window.append((lst[b], pb))
            if len(window) > WT["value_identity_max_window"]:
                stats["value_identity_key_windows_skipped_too_common"] += 1
                continue
            for sb, pb in window:
                if abs(pb[1][1] - pa[1][1]) <= tol and not (pa[2] & pb[2]):
                    shared[(lst[a], sb) if lst[a] < sb else (sb, lst[a])] += 1
    stats["value_identity_pairs_sharing_2plus_identical_non_integer_values"] = sum(1 for v in shared.values() if v >= 2)
    held = set(other_edges.get("sample", {}))
    held |= {frozenset((x["a"], x["b"])) for x in final if x["level"] == "sample"}
    cands = []
    for (a, b), n_shared in shared.items():
        if n_shared < WT["value_identity_min_identical_all"]:
            continue
        pa, pb = places[a], places[b]
        A, B = feats[pa[0]], feats[pb[0]]
        where = L.same_place(A.lat, A.lon, A.unc, B.lat, B.lon, B.unc)
        if where is None:
            stats["value_identity_pairs_not_at_the_same_place"] += 1
            continue
        if not L.same_depth(pa[1], pb[1]):
            continue
        va, vb = vals[a], vals[b]
        cmp = L.compare_values(va, vb, _by_column(multi, va, vb))
        ok, n_nonint = L.value_identity(cmp)
        if not ok:
            stats["value_identity_pairs_rejected_" + ("values_disagree" if cmp["differ"] or cmp["contradict"] else "too_few_identical")] += 1
            continue
        cands.append((a, b, cmp, n_nonint, where))
    # a component may not hold two samples of one source: start from the sample links that hold now and still hold after the contradiction
    # check of this run (otherwise a rerun starts from other links and picks other pairs), strongest new pairs first
    uf = L.SourceConstrainedUF()
    for pair in sorted(tuple(sorted(p)) for p in held):
        if not all(x in places for x in pair):
            continue
        va, vb = vals.get(pair[0]), vals.get(pair[1])
        if va and vb and L.compare_values(va, vb, _by_column(multi, va, vb))["contradict"]:
            continue
        for x in pair:
            uf.add(x, places[x][2])
        uf.union(*pair)
    rows, out = [], []
    by_pair = Counter()
    for a, b, cmp, n_nonint, where in sorted(cands, key=lambda c: (-len(c[2]["identical"]), c[0], c[1])):
        pa, pb = places[a], places[b]
        fs = frozenset((a, b))
        sk = f"{_src_key(pa[2])} ~ {_src_key(pb[2])}" if _src_key(pa[2]) <= _src_key(pb[2]) else f"{_src_key(pb[2])} ~ {_src_key(pa[2])}"
        if fs in held:
            stats["value_identity_pairs_already_linked_by_another_rule_or_this_run"] += 1
            continue
        uf.add(a, pa[2])
        uf.add(b, pb[2])
        if not uf.union(a, b):
            stats["value_identity_pairs_refused_two_samples_of_one_source_in_a_component"] += 1
            continue
        A, B = feats[pa[0]], feats[pb[0]]
        names = list(dict.fromkeys(v.split("[")[0] for v, _ in cmp["identical"]))
        d = L.haversine_m(A.lat, A.lon, B.lat, B.lon)
        ev = [f"value_identity:{len(cmp['identical'])} identical values ({', '.join(names[:3])}{'...' if len(names) > 3 else ''})",
              f"identical_non_integer_values:{n_nonint}", f"depth_match_within_1_cm:{pa[1][0]:g}-{pa[1][1]:g}_m~{pb[1][0]:g}-{pb[1][1]:g}_m",
              f"coordinates_{where}:{d:.0f}_m", f"sources:{sk}", L.RULES_VERSION]
        confl = []
        if cmp["agree"]:
            confl.append(f"{len(cmp['agree'])} shared values agree only within rounding: {', '.join(cmp['agree'][:4])}")
        if not SC.mat_compatible(pa[3], pb[3]):
            confl.append(f"materials differ: {pa[3]} against {pb[3]}")
        if pa[0] != pb[0] and A.label != B.label:
            confl.append(f"features named differently: '{A.label}' against '{B.label}'")
        x, y = pair_ids(a, b)
        p = SC.stage1(world, dens, A, B, 0)                  # feature context for the audit sample (A is B when one feature holds both)
        p.cls, p.rank = "probable", 2
        e = {"agree": [(v, 0.0) for v in names], "differ": []}
        by_pair[sk] += 1
        if own_latest.get(("sample", fs)) == "probable":
            stats["value_identity_pairs_unchanged_from_an_earlier_run"] += 1
            out.append({"level": "sample", "class": "probable", "a": x, "b": y, "row": None, "pair": p, "e": e})
            continue
        row = make_row("sample", x, y, "probable", ev, "; ".join(confl) or None)
        row["assertion_id"] = ids.stable("asr", "linkage", "value_identity", "sample", x, y, "same_as", "probable")   # never the id of an older row
        rows.append(row)
        out.append({"level": "sample", "class": "probable", "a": x, "b": y, "row": row, "pair": p, "e": e})
    stats["value_identity_pairs_asserted_this_run"] = len(out)
    stats["value_identity_rows_new"] = len(rows)
    world.value_identity_by_source_pair = dict(by_pair.most_common())
    log(f"value identity: {len(keys)} keys, {len(shared)} pairs share a value, {len(cands)} identified, {len(out)} asserted "
        f"({len(rows)} new rows), {time.time() - t0:.1f} s")
    return rows, out


def contradiction_check(world, places, vals, multi, existing_rows, rows, final, stats):
    """Two samples that a certain or probable same_as of ANY rule holds as one, but that share a variable whose values differ by more than
    10 % and beyond the rounding of the printed values (linkage_lib.compare_values; value and mean only; questionable / bad, derived and
    uncertainty values are left out; a variable a source gives in several columns is compared column by column): the values do not show one
    sample, so the pair must not merge. Insert-only, the latest row of an asserter counts (IO.effective_edges, count_compilation): a row of
    this run is replaced by a 'possible' row, an existing row of any asserter gets a superseding 'possible' row under that asserter's name,
    with 'downgraded_by:rule:linkage' and the superseded id in the evidence and the contradiction in conflict_note. Deterministic ids, so a
    rerun adds nothing. -> (rows, final) without the downgraded pairs."""
    t0 = time.time()
    latest = {}
    new_ids = {id(r) for r in rows}
    for r in list(existing_rows) + [{**r, "_new": id(r)} for r in rows]:
        if r["relation"] == "same_as" and r["entity_kind"] == "sample":
            latest[(r["asserted_by"], frozenset((r["a_id"], r["b_id"])))] = r
    holders = defaultdict(list)
    for (by, pair), r in latest.items():
        if r["confidence"] in ("certain", "probable") and len(pair) == 2:
            holders[pair].append(r)
    have_ids = {r["assertion_id"] for r in existing_rows}
    drop, add, down = set(), [], set()
    by_pair, examples = Counter(), []
    for pair, hs in sorted(holders.items(), key=lambda kv: sorted(kv[0])):
        a, b = sorted(pair)
        va, vb = vals.get(a), vals.get(b)
        if not va or not vb or a not in places or b not in places:           # (--limit-features: a sample outside the loaded features)
            continue
        cmp = L.compare_values(va, vb, _by_column(multi, va, vb))
        if not cmp["contradict"]:
            continue
        down.add(pair)
        c = cmp["contradict"]
        what = "; ".join(f"{n} {xa:g} against {xb:g} ({f:.0%})" for n, xa, xb, f in c[:4]) + (f"; +{len(c) - 4} more" if len(c) > 4 else "")
        sa, sb = places.get(a), places.get(b)
        sk = " ~ ".join(sorted((_src_key(sa[2]) if sa else "?", _src_key(sb[2]) if sb else "?")))
        for r in hs:
            if r.get("_new") in new_ids:
                drop.add(r["_new"])
            ev = ([f"value_contradiction:{len(c)} shared values differ by more than {WT['contradiction_rel']:.0%} ({', '.join(n for n, *_ in c[:3])}"
                   f"{'...' if len(c) > 3 else ''})", "downgraded_by:rule:linkage", f"supersedes:{r['assertion_id']}", L.RULES_VERSION])
            note = (f"values contradict: {what}; was {r['confidence']} ({r['asserted_by']}, {r['asserted_on']}): held at possible by the "
                    f"contradiction check of rule:linkage" + (f"; earlier note: {r['conflict_note']}" if r.get("conflict_note") else ""))
            row = {"assertion_id": ids.stable("asr", "linkage", "contradiction", "sample", a, b, r["asserted_by"], r["assertion_id"]),
                   "entity_kind": "sample", "a_id": a, "b_id": b, "relation": "same_as", "confidence": "possible",
                   "evidence": json.dumps(ev, ensure_ascii=False), "conflict_note": note, "asserted_by": r["asserted_by"], "asserted_on": TODAY}
            add.append(row)
            if row["assertion_id"] in have_ids:
                stats["contradiction_rows_already_in_the_database"] += 1
            else:
                stats[f"contradiction_downgraded_{r['asserted_by']}"] += 1
        by_pair[sk] += 1
        if len(examples) < 30:
            examples.append({"a": a, "b": b, "sources": sk, "asserted_by": sorted({r["asserted_by"] for r in hs}), "values": what})
    rows = [r for r in rows if id(r) not in drop] + [r for r in add if r["assertion_id"] not in have_ids]
    final = [x for x in final if not (x["level"] == "sample" and frozenset((x["a"], x["b"])) in down)]
    stats["contradiction_sample_pairs_checked"] = len(holders)
    stats["contradiction_sample_pairs_held_at_possible"] = len(down)
    world.contradictions = {"by_source_pair": dict(by_pair.most_common()), "examples": examples}
    log(f"contradiction check: {len(holders)} linked sample pairs, {len(down)} contradict ({len(drop)} rows of this run replaced), "
        f"{time.time() - t0:.1f} s")
    return rows, final


# =================================================================================================================
# 5. components, unique counts, physical-entity rows
# =================================================================================================================
def components(con, world, existing_rows, new_rows):
    """Union-find per level over the certain/probable same_as edges (existing rows of every rule plus this run's rows)."""
    allrows = list(existing_rows)
    base = max([r["rowid"] for r in existing_rows] or [0])
    for k, r in enumerate(new_rows, 1):
        allrows.append({**r, "rowid": base + k})
    edges = IO.effective_edges(allrows)
    out = {}
    for kind in ("site", "sampling_feature", "sample"):
        uf = L.UnionFind()
        for pair in edges[kind]:
            a, b = tuple(pair)
            uf.union(a, b)
        out[kind] = uf.components()
    return out, edges


def filter_components(con, world, comps):
    """Keep only members that exist in the database (an assertion of another rule may point at a record that has been removed)."""
    sf_ids, site_ids = set(world.by_sf), {f.site for f in world.feats}
    out = {"sampling_feature": [], "site": [], "sample": []}
    for kind, have in (("sampling_feature", sf_ids), ("site", site_ids)):
        for m in comps[kind].values():
            k = [x for x in m if x in have]
            if len(k) >= 2:
                out[kind].append(k)
    members = [x for m in comps["sample"].values() for x in m]
    exist = set()
    for i in range(0, len(members), 500):
        ch = members[i:i + 500]
        exist.update(r[0] for r in con.execute(f"SELECT sample_id FROM sample WHERE sample_id IN ({','.join('?' * len(ch))})", ch))
    for m in comps["sample"].values():
        k = [x for x in m if x in exist]
        if len(k) >= 2:
            out["sample"].append(k)
    return {k: {i: m for i, m in enumerate(v)} for k, v in out.items()}


def unique_counts(con, world, comps):
    one = lambda s: con.execute(s).fetchone()[0]
    lit_sf = {f.sf for f in world.feats if f.lit}
    n_site, n_sf, n_sample = one("SELECT COUNT(*) FROM site"), one("SELECT COUNT(*) FROM sampling_feature"), one("SELECT COUNT(*) FROM sample")
    n_sf_nonlit = n_sf - len(lit_sf)
    res = {"sites": {"total": n_site}, "sampling_features": {"total": n_sf, "total_without_literature_site_records": n_sf_nonlit},
           "samples": {"total": n_sample}}
    for kind, key, tot in (("site", "sites", n_site), ("sampling_feature", "sampling_features", n_sf), ("sample", "samples", n_sample)):
        c = comps[kind]
        extra = sum(len(m) - 1 for m in c.values())
        res[key].update({"components_with_2_or_more_members": len(c), "entities_collapsed_into_another": extra, "unique": tot - extra,
                         "largest_component": max([len(m) for m in c.values()] or [1])})
    c = comps["sampling_feature"]
    extra_nonlit = 0
    for m in c.values():
        k = sum(1 for x in m if x not in lit_sf)
        if k >= 2:
            extra_nonlit += k - 1
    res["sampling_features"]["unique_without_literature_site_records"] = n_sf_nonlit - extra_nonlit
    return res


def entity_rows(con, comps, world):
    """Rows of the physical_entity table for every component of two or more members."""
    rowid = {}
    for kind, tab, col in (("sampling_feature", "sampling_feature", "sf_id"), ("site", "site", "site_id"), ("sample", "sample", "sample_id")):
        members = [x for m in comps[kind].values() for x in m]
        for i in range(0, len(members), 500):
            ch = members[i:i + 500]
            for eid, rid in con.execute(f"SELECT {col}, rowid FROM {tab} WHERE {col} IN ({','.join('?' * len(ch))})", ch):
                rowid[(kind, eid)] = rid
    out = []
    for kind in ("site", "sampling_feature", "sample"):
        for m in comps[kind].values():
            known = [x for x in m if (kind, x) in rowid]
            if len(known) < 2:
                continue
            canon = min(known, key=lambda x: (rowid[(kind, x)], x))
            pid = ids.stable("pe", kind, canon)
            for x in known:
                out.append((kind, x, pid, len(known), 1 if x == canon else 0))
    return out


# =================================================================================================================
# 6. outputs
# =================================================================================================================
def src_text(world, f):
    s = sorted(f.srcs)
    return "; ".join(s[:3]) + (f" (+{len(s) - 3})" if len(s) > 3 else "")


def src_title(world, f):
    t = []
    for s in sorted(f.srcs)[:2]:
        so = world.sources.get(s)
        if so:
            t.append((so.title or so.citation)[:80])
    return " | ".join(t)


def depth_range(world, idx):
    sm = world.samples_cache.get(idx) or []
    d = [x for s in sm if s.depth for x in s.depth]
    return f"{min(d):.2f}-{max(d):.2f}" if d else ""


def variables_of(world, idx):
    sm = world.samples_cache.get(idx) or []
    v = Counter(var for s in sm for var in s.meas)
    return ", ".join(k for k, _ in v.most_common(8))


REVIEW_COLS = ["review_id", "level", "class", "score_bits", "channels", "why_not_asserted", "a_id", "b_id", "a_label", "b_label", "a_type",
               "b_type", "a_sources", "b_sources", "a_source_titles", "b_source_titles", "a_lat", "a_lon", "a_unc_m", "b_lat", "b_lon",
               "b_unc_m", "distance_m", "combined_unc_m", "a_date", "b_date", "a_campaign", "b_campaign", "a_n_samples", "b_n_samples",
               "a_depth_range_m", "b_depth_range_m", "a_variables", "b_variables", "label_tier", "depth_match", "values", "evidence",
               "conflict_note", "llm_verdict", "llm_confidence", "llm_reason", "pi_verdict"]


def review_row(world, p, level):
    A, B = world.feats[p.i], world.feats[p.j]
    a, b = (A, B) if A.sf <= B.sf else (B, A)
    ia, ib = a.idx, b.idx
    why = p.demoted or ("; ".join(p.caps) if p.caps else "score or channels below the probable class")
    dm = ""
    if p.depth:
        dm = f"{p.depth['n_match']} of {min(p.depth['n_a'], p.depth['n_b'])} ({p.depth['n_a']} vs {p.depth['n_b']})" + (f", factor {p.depth['factor']:g}" if p.depth.get("factor") else "")
    vals = ""
    if p.fp and (p.fp["agree"] or p.fp["differ"]):
        vals = f"agree {p.fp['agree']} ({'+'.join(sorted(p.fp['vars']))}); differ {p.fp['differ']}"
    return {"review_id": ids.stable("rev", level, a.sf if level != "site" else a.site, b.sf if level != "site" else b.site),
            "level": level, "class": p.cls, "score_bits": f"{p.score:.1f}", "channels": "+".join(sorted(p.channels)), "why_not_asserted": why,
            "a_id": a.sf, "b_id": b.sf, "a_label": a.label, "b_label": b.label, "a_type": a.typ, "b_type": b.typ,
            "a_sources": src_text(world, a), "b_sources": src_text(world, b), "a_source_titles": src_title(world, a),
            "b_source_titles": src_title(world, b), "a_lat": round(a.lat, 6), "a_lon": round(a.lon, 6), "a_unc_m": round(a.unc, 1),
            "b_lat": round(b.lat, 6), "b_lon": round(b.lon, 6), "b_unc_m": round(b.unc, 1), "distance_m": round(p.d, 1),
            "combined_unc_m": round(p.rc, 1), "a_date": a.date_raw or "", "b_date": b.date_raw or "", "a_campaign": a.camp_raw or "",
            "b_campaign": b.camp_raw or "", "a_n_samples": a.n_samples, "b_n_samples": b.n_samples,
            "a_depth_range_m": depth_range(world, ia), "b_depth_range_m": depth_range(world, ib), "a_variables": variables_of(world, ia),
            "b_variables": variables_of(world, ib), "label_tier": p.label[0] if p.label else "", "depth_match": dm, "values": vals,
            "evidence": json.dumps(SC.evidence_list(p), ensure_ascii=False), "conflict_note": SC.conflict_text(p) or "",
            "llm_verdict": "", "llm_confidence": "", "llm_reason": "", "pi_verdict": ""}


def write_csv(path, cols, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def audit_sample(world, final, n, seed):
    """n random asserted pairs, stratified by level and class (proportional, at least 3 per non-empty stratum), for the authors to check."""
    rng = random.Random(seed)
    strata = defaultdict(list)
    per_parent = Counter()
    final = list(final)
    rng.shuffle(final)
    for x in final:
        if x["level"] == "sample":
            key = (x["pair"].i, x["pair"].j)              # a composite record produces hundreds of sample pairs: two per parent are enough
            per_parent[key] += 1
            if per_parent[key] > 2:
                continue
        strata[(x["level"], x["class"])].append(x)
    total = sum(len(v) for v in strata.values())
    if not total:
        return []
    alloc = {k: max(3, round(n * len(v) / total)) for k, v in strata.items()}
    while sum(alloc.values()) > n:
        k = max(alloc, key=lambda z: alloc[z])
        alloc[k] -= 1
    out = []
    for k, v in sorted(strata.items()):
        out += rng.sample(v, min(alloc[k], len(v)))
    rng.shuffle(out)
    return out[:n]


AUDIT_COLS = ["n", "level", "class", "assertion_id", "a_id", "b_id", "a_label", "b_label", "a_sources", "b_sources", "a_lat", "a_lon",
              "b_lat", "b_lon", "distance_m", "combined_unc_m", "a_date", "b_date", "a_depth_range_m", "b_depth_range_m",
              "depth_match", "values", "heldout_value_check", "evidence", "conflict_note", "pi_verdict", "pi_comment"]


def heldout_text(x):
    """Mechanical check that does not use the pair's own class: do values at the matched samples agree? 'rules used the values' when the
    class needed the fingerprint, 'no comparable values' when there is nothing to compare."""
    p = x["pair"]
    if x["level"] == "sample":
        e = x.get("e") or {}
        if e.get("agree") and not e.get("differ"):
            return "agree: " + "+".join(sorted(v for v, _ in e["agree"]))
        if e.get("differ"):
            return "differ: " + "+".join(sorted(e["differ"]))
        return "no comparable values"
    if p.rank_wo_values < 2:
        return "rules used the values (not independent)"
    if p.fp and (p.fp["agree"] or p.fp["differ"]):
        return (f"agree ({p.fp['agree']} values)" if p.fp["agree"] > 0 and p.fp["differ"] <= p.fp["agree"] else f"differ ({p.fp['differ']} values)")
    return "no comparable values"


def audit_rows(world, sample):
    out = []
    for k, x in enumerate(sample, 1):
        p = x["pair"]
        rr = review_row(world, p, x["level"])
        row = x["row"]
        out.append({**rr, "n": k, "level": x["level"], "class": x["class"], "heldout_value_check": heldout_text(x),
                    "assertion_id": row["assertion_id"] if row else "(already in the database)",
                    "a_id": x["a"], "b_id": x["b"], "evidence": row["evidence"] if row else rr["evidence"],
                    "conflict_note": (row["conflict_note"] if row else rr["conflict_note"]) or "", "pi_comment": ""})
    return out


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    ph = k / n
    den = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / den
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def heldout_precision(results):
    """For asserted feature pairs whose class does NOT rest on the value fingerprint (the class without it is already probable or certain):
    what do the values at the matched samples say? Independent evidence, not used by the rules for that pair. 'agree' = at least one value
    agrees and none differs; 'mixed' = both; 'differ' = values compared and none agrees. A re-measured sample (same core, another lab) is
    'mixed' or 'differ' without being a false link, so the estimate is a range: [agree only, agree + mixed] of the checkable pairs."""
    agree = mixed = differ = noncomp = used = supported = 0
    for p in results.values():
        if p.rank < 2 or p.lit:
            continue
        if p.rank_wo_values < 2:
            used += 1
            continue
        if p.fp and (p.fp["agree"] or p.fp["differ"]):
            if p.fp["agree"] > 0 and p.fp["differ"] == 0:
                agree += 1
            elif p.fp["agree"] > 0:
                mixed += 1
            else:
                differ += 1
            if p.fp.get("llr", 0.0) > 0:
                supported += 1
        else:
            noncomp += 1
    n = agree + mixed + differ
    return {"definition": "asserted sampling-feature pairs whose class without the value fingerprint is already probable or certain; compared: "
                          "values of the same variable at the matched samples. agree = some agree and none differs; mixed = some agree, some differ "
                          "(a re-measured sample); differ = values compared and none agrees",
            "pairs_checkable": n, "agree": agree, "mixed": mixed, "differ": differ,
            "pairs_with_positive_log_likelihood_ratio_of_values": supported,
            "precision_range_estimate": [round(agree / n, 3), round((agree + mixed) / n, 3)] if n else None,
            "wilson_95_of_agree_plus_mixed": wilson(agree + mixed, n),
            "pairs_with_no_comparable_values_not_covered": noncomp,
            "pairs_whose_class_needed_the_fingerprint_not_covered": used}


# =================================================================================================================
# main
# =================================================================================================================
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=str(PSDB / "db" / "psdb.gpkg"))
    ap.add_argument("--out-dir", default=str(PSDB / "hpc" / "out"))
    ap.add_argument("--dry-run", action="store_true", help="read everything, write the CSV and JSON files, but not the database")
    ap.add_argument("--limit-features", type=int, default=0, help="smoke test: only the first N sampling features")
    ap.add_argument("--no-detectors", action="store_true")
    ap.add_argument("--no-samples", action="store_true", help="feature and site level only")
    ap.add_argument("--pangaea-raw", default=str(PSDB / "harvest_databases" / "raw" / "pangaea"))
    ap.add_argument("--landmask", default=str(PSDB / "hpc" / "data" / "land_mask_0p01.npz"))
    ap.add_argument("--seed", type=int, default=20261013)
    ap.add_argument("--audit-n", type=int, default=50)
    ap.add_argument("--max-review-samples", type=int, default=20000)
    ap.add_argument("--max-review-rows", type=int, default=200000)
    a = ap.parse_args(argv)
    opts = {"no_samples": a.no_samples, "limit_features": a.limit_features, "max_review_samples": a.max_review_samples}
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    db = Path(a.db)
    if not db.exists():
        print(f"database not found: {db}")
        return 3
    stats = Counter()
    problems = []
    if not a.dry_run:
        for suffix in ("-journal", "-wal"):
            if Path(str(db) + suffix).exists():
                print(f"PROBLEMS (exit code 3):\n  {db}{suffix} exists: a loader may be writing to the database. Chain this job behind the "
                      f"loaders (--dependency=afterany:<last loader job>), or run with --dry-run.")
                return 3
    ro = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=300, isolation_level=None)   # autocommit: no read transaction stays open
    ro.execute("PRAGMA temp_store = MEMORY")
    world = IO.load_world(ro, opts, log=log)
    IO.load_value_index(ro, world, log=log)
    IO.read_pangaea_raw(a.pangaea_raw, world, log=log)
    existing_rows = IO.read_assertions(ro)
    other_edges = IO.effective_edges([r for r in existing_rows if r["asserted_by"] != RAISED_BY])      # what other rules hold
    own_latest = {}                                                                                      # this rule's latest row per pair
    for r in existing_rows:
        if r["asserted_by"] == RAISED_BY and r["relation"] == "same_as" and r["entity_kind"] in ("site", "sampling_feature", "sample"):
            own_latest[(r["entity_kind"], frozenset((r["a_id"], r["b_id"])))] = r["confidence"]
    stats["assertions_in_database_before"] = len(existing_rows)
    log("existing assertions by asserter/kind/class:", dict(Counter((r["asserted_by"], r["entity_kind"], r["relation"], r["confidence"]) for r in existing_rows)) if len(existing_rows) < 40 else f"{len(existing_rows)} rows")

    cand, dens = build_candidates(world, stats, ro)
    results = score_all(ro, world, cand, dens, opts, stats)
    uf = resolve(world, results, other_edges, stats)
    rows, final, review_samples = build_assertions(world, results, other_edges, own_latest, opts, stats)
    world.value_identity_by_source_pair, world.contradictions = {}, {}
    if not opts["no_samples"]:
        places = IO.load_sample_places(ro, world, log=log)
        vals, multi = IO.load_sample_values(ro, log=log)
        vrows, vfinal = value_identity_channel(world, dens, places, vals, multi, final, other_edges, own_latest, stats)
        rows += vrows
        final += vfinal
    rows += withdrawals(ro, world, results, existing_rows, final, stats)
    if not opts["no_samples"]:
        rows, final = contradiction_check(world, places, vals, multi, existing_rows, rows, final, stats)
        del vals
    log(f"assertions: {len(rows)} new rows, {len(final)} asserted pairs in this run")

    # ---- invariants ---------------------------------------------------------------------------------------------------
    comp_f = defaultdict(list)
    for f in world.feats:
        comp_f[uf.find(f.idx)].append(f.idx)
    for r, m in comp_f.items():
        seen = Counter()
        for x in m:
            for s in world.feats[x].srcs:
                seen[s] += 1
        bad = [s for s, k in seen.items() if k > 1]
        if bad:
            problems.append(f"component {r} holds two features of source {bad[0]}")
            break

    # ---- review list ----------------------------------------------------------------------------------------------------
    review = []
    for p in sorted(results.values(), key=lambda p: -p.score):
        if p.rank == 1 or (p.composite and p.rank < 2 and (p.score >= WT["score_possible"] or (p.fp and p.fp["same_samples"] >= 3))):
            review.append(review_row(world, p, "site" if p.lit else "sampling_feature"))
            if len(review) >= a.max_review_rows:
                stats["review_rows_truncated"] += 1
                break
    for p, e, sa, sb in review_samples:
        A, B = world.feats[p.i], world.feats[p.j]
        rr = review_row(world, p, "sample")
        rr.update({"class": "possible", "a_id": sa.sid, "b_id": sb.sid, "a_label": sa.label or "", "b_label": sb.label or "",
                   "why_not_asserted": "depth match without label or value corroboration" + ("; ambiguous depth match" if e["ambiguous"] else ""),
                   "review_id": ids.stable("rev", "sample", sa.sid, sb.sid), "values": "" if not (e["agree"] or e["differ"]) else
                   f"agree {len(e['agree'])}; differ {len(e['differ'])}"})
        review.append(rr)
    write_csv(out_dir / "linkage_review.csv", REVIEW_COLS, review)
    log(f"review list: {len(review)} rows")

    # ---- detectors ----------------------------------------------------------------------------------------------------------
    issues, qc_rows, dstats = [], [], {}
    if not a.no_detectors:
        import linkage_detectors as DET
        issues, qc_rows, dstats = DET.run(ro, world, results, opts, landmask=a.landmask, log=log)
        sev = {"error": 0, "warning": 1, "info": 2}
        qc_rows.sort(key=lambda r: (sev.get(r["severity"], 3), r["rule"], str(r.get("label", "")), r["entity_id"]))
        write_csv(out_dir / "qc_review.csv", DET.QC_COLS, qc_rows)
        log(f"detectors: {len(issues)} qc_issue rows, {len(qc_rows)} review rows")

    # ---- components, unique counts ------------------------------------------------------------------------------------------
    comps, edges = components(ro, world, existing_rows, rows)
    comps = filter_components(ro, world, comps)
    uniq = unique_counts(ro, world, comps)
    ent_rows = entity_rows(ro, comps, world)
    log("unique counts:", json.dumps({k: v.get("unique") for k, v in uniq.items()}))

    # ---- audit sample -------------------------------------------------------------------------------------------------------------
    sample = audit_sample(world, final, a.audit_n, a.seed)
    write_csv(out_dir / "linkage_audit_sample.csv", AUDIT_COLS, audit_rows(world, sample))

    # ---- every assertion points at an existing entity -----------------------------------------------------------------------------
    sf_ids, site_ids = set(world.by_sf), {f.site for f in world.feats}
    sample_ids = {x.sid for lst in world.samples_cache.values() for x in lst}
    if not opts["no_samples"]:
        sample_ids |= set(places)                     # the value-identity and contradiction rows reach samples outside the compared features
    known ={"sampling_feature": sf_ids, "site": site_ids, "sample": sample_ids}
    dangling = [r["assertion_id"] for r in rows if r["a_id"] not in known[r["entity_kind"]] or r["b_id"] not in known[r["entity_kind"]]]
    if dangling:
        problems.append(f"{len(dangling)} assertion rows point at an id that is not in the database (first: {dangling[0]}); nothing is written")
    # ---- write the database ---------------------------------------------------------------------------------------------------
    written = {"identity_assertion": 0, "qc_issue": 0, "physical_entity": 0}
    if not a.dry_run and not problems:
        rw = sqlite3.connect(db, timeout=300)
        try:
            rw.execute("PRAGMA busy_timeout = 300000")
            rw.execute("BEGIN IMMEDIATE")
            written["identity_assertion"] = IO.write_assertions(rw, rows)
            written["qc_issue"] = IO.write_issues(rw, issues)
            written["physical_entity"] = IO.rebuild_physical_entity(rw, ent_rows, gpkg)
            IO.set_meta(rw, "linkage_last_run", json.dumps({"on": TODAY, "rules": L.RULES_VERSION, "assertions_written": written["identity_assertion"],
                                                            "unique": {k: v["unique"] for k, v in uniq.items()}}))
            rw.commit()
        except sqlite3.Error as e:
            rw.rollback()
            problems.append(f"database write failed: {type(e).__name__}: {e}")
        finally:
            rw.close()
    log("written:", written)
    problems.extend(dstats.get("errors", []))          # after the database write: a failed detector stops a chain behind this job (exit code 3)

    # ---- summary --------------------------------------------------------------------------------------------------------------
    by_class = Counter((x["level"], x["class"]) for x in final)
    new_by_class = Counter((r["entity_kind"], r["confidence"]) for r in rows)
    summary = {
        "run": {"started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(T0)), "seconds": round(time.time() - T0), "db": str(db),
                "dry_run": a.dry_run, "rules_version": L.RULES_VERSION, "options": {k: v for k, v in vars(a).items()}},
        "funnel": {
            "candidate_pairs_blocked": stats["pairs_blocked_unique"], "scored_from_features_alone": stats["pairs_scored_stage1"],
            "scored_with_depth_profiles_and_values": stats["pairs_scored_stage2"],
            "class_before_resolution": {c: stats[f"pairs_scored_class_{c}"] for c in ("certain", "probable", "possible", "none")},
            "asserted": {lvl: {c: by_class.get((lvl, c), 0) for c in ("certain", "probable")} for lvl in ("sampling_feature", "sample", "site")},
            "possible_pairs_listed_for_review": sum(1 for r in review if r["level"] != "sample"),
            "possible_sample_pairs_listed_for_review": sum(1 for r in review if r["level"] == "sample")},
        "world": {"sampling_features": world.n(), "literature_site_records": sum(1 for f in world.feats if f.lit),
                  "sources": len(world.sources), "features_without_any_source_link": world.notes["features_without_any_source"],
                  "features_source_inferred_from_note": world.notes["features_source_inferred_from_note"],
                  "features_with_campaign": sum(1 for f in world.feats if f.camp)},
        "blocking": {k: v for k, v in sorted(stats.items()) if k.startswith(("spatial", "label", "campaign", "year", "pairs_blocked", "linked", "features_not", "value_fingerprint"))},
        "scoring": {k: v for k, v in sorted(stats.items()) if k.startswith("pairs_scored") or k.startswith("pairs_kept") or k.startswith("features_with_samples")},
        "assertions": {
            "asserted_pairs_this_run_by_level_and_class": {f"{k[0]}:{k[1]}": v for k, v in sorted(by_class.items())},
            "new_rows_by_level_and_class": {f"{k[0]}:{k[1]}": v for k, v in sorted(new_by_class.items())},
            "rows_written_to_database": written["identity_assertion"], "dry_run": a.dry_run,
            "other_counts": {k: v for k, v in sorted(stats.items()) if k.startswith(("demoted", "feature_pairs", "sample_pairs", "site_pairs", "assertions_in", "withdrawn"))},
            "possible_pairs_in_review_list": sum(1 for r in review if r["level"] != "sample"),
            "possible_sample_pairs_in_review_list": sum(1 for r in review if r["level"] == "sample")},
        "value_identity": {"counts": {k: v for k, v in sorted(stats.items()) if k.startswith("value_identity")},
                           "asserted_sample_pairs_by_source_pair": world.value_identity_by_source_pair},
        "contradictions": {"counts": {k: v for k, v in sorted(stats.items()) if k.startswith("contradiction")}, **world.contradictions},
        "detectors": dstats,
        "qc_issue_rows_written": written["qc_issue"],
        "unique_counts": uniq,
        "physical_entity_rows": written["physical_entity"] if not a.dry_run else len(ent_rows),
        "precision": {"heldout_value_agreement": heldout_precision(results),
                      "audit_sample_heldout_check": dict(Counter(heldout_text(x).split(":")[0].split(" (")[0] for x in sample)),
                      "audit_sample": {"file": "linkage_audit_sample.csv", "n": len(sample), "seed": a.seed,
                                       "note": "random asserted pairs, stratified by level and class; the PI fills pi_verdict (correct / wrong / unsure)"}},
        "weights_and_rules": WT,
        "problems": problems,
    }
    (out_dir / "summary_linkage.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    if problems:
        print("PROBLEMS (exit code 3):\n  " + "\n  ".join(problems))
        return 3
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
