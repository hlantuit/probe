"""Pair scoring of hpc/linkage.py: from two sampling features to a class (certain / probable / possible / none) with every piece of
evidence in bits and in words, and from an accepted feature pair to the matching sample pairs.

Stage 1 uses what the feature rows hold (location, names, type, dates, campaign, hole depth, elevation, country, source chain, identifiers).
Stage 2 uses the samples (depth profiles, value fingerprints). The classes follow explicit rules over named channels, see
linkage_lib.WEIGHTS['class_rules'] (written into summary_linkage.json). Nothing here touches the database.
"""
from __future__ import annotations

import math
import re

import linkage_lib as L
from linkage_lib import WEIGHTS as WT

# feature types that are the same kind of thing for the purpose of identity (PANGAEA types are inferred from titles, so a mismatch
# between groups is a penalty, never a veto of the pair as a whole)
TYPE_GROUP = {"core": "drill", "borehole": "drill", "pit": "pit", "exposure": "expo", "outcrop_face": "expo", "transect_vertical": "expo",
              "transect_horizontal": "expo", "thaw_slump_headwall": "expo", "ice_body": "expo", "grab_locality": "grab"}
MAT_ANY = {"MAT_CORE"}
MAT_GROUP = {"MAT_SED": "mineral_organic", "MAT_ORG": "mineral_organic", "MAT_ICE": "ice", "MAT_ROCK": "rock", "MAT_WATER_PORE": "water"}


class Pair:
    """One scored pair of sampling features (indexes into world.feats, i < j)."""

    def __init__(self, i, j, blocks):
        self.i, self.j, self.blocks = i, j, blocks
        self.bits = {}              # channel -> bits
        self.ev = []                # evidence in words
        self.conf = []              # what disagrees, in words
        self.channels = set()
        self.loc_state = None       # agree | near | far
        self.d = self.rc = None
        self.label = None           # (tier, key, text_a, text_b, generic)
        self.label_disagree = False
        self.hard = None            # text of a shared hard identifier
        self.fp_bits = 0.0
        self.fp = None              # dict agree / differ / n_pairs
        self.depth = None           # dict n_a n_b n_match frac factor
        self.unit_factor = None
        self.type_mismatch = False
        self.country_mismatch = False
        self.lit = False
        self.stage2 = False
        self.score = 0.0
        self.rank = 0               # 0 none, 1 possible, 2 probable, 3 certain
        self.cls = "none"
        self.caps = []              # reasons a higher class was not reached
        self.demoted = None         # reason a probable/certain pair was lowered afterwards
        self.score_wo_values = 0.0
        self.rank_wo_values = 0
        self.fp_contradict = False
        self.overlap_partial = False
        self.replicate_note = None
        self.composite = False      # matches several features that are distinct from each other: a composite / compilation record

    def key(self):
        return (self.i, self.j)


RANK_NAME = {0: "none", 1: "possible", 2: "probable", 3: "certain"}
RANK_OF = {v: k for k, v in RANK_NAME.items()}


# =================================================================================================================
# stage 1
# =================================================================================================================
def label_weight(world, tier, key, ka, kb):
    """Bits for a name agreement of the given tier; u = how many features carry the key (rarity). -> (bits, generic)"""
    n = world.n()
    if tier[0] in "0123":
        c = world.name_count.get(key, 2)
    else:
        c = min(world.name_count.get(ka.exact, 1), world.name_count.get(kb.exact, 1)) + 1
    u = max(c - 1, WT["label_u_floor_features"]) / max(n - 1, 1)
    bits = math.log2(WT["M_LABEL"] / u) + WT["label_tier_shift"][tier]
    bits = max(WT["label_bits_min"], min(WT["label_bits_max"], bits))
    generic = ka.generic_shape or kb.generic_shape or c >= WT["label_generic_count"]
    if generic:
        bits = min(bits, WT["label_generic_cap_bits"])
    if tier[0] == "4":
        bits = min(bits, WT["label_typo_cap_bits"])          # a typo / confusable match is weak evidence however rare the label
    elif tier[0] == "5":
        bits = min(bits, WT["label_subset_cap_bits"])        # one name inside the other (L14-04 / L14-04B): siblings are as likely as twins
    return bits, generic


def is_generic_name(world, lk):
    return lk.generic_shape or world.name_count.get(lk.exact, 0) >= WT["label_generic_count"]


def best_label(world, A, B):
    """Strongest name agreement between two features -> (bits, tier, key, text_a, text_b, generic) or None."""
    best = None
    for _, ta, ka in A.name_keys:
        for _, tb, kb in B.name_keys:
            m = L.label_match(ka, kb)
            if not m:
                continue
            tier, key = m
            bits, generic = label_weight(world, tier, key, ka, kb)
            if best is None or bits > best[0] or (bits == best[0] and tier < best[1]):
                best = (bits, tier, key, ta, tb, generic)
    return best


def type_relation(A, B):
    """(bits, mismatch). Placeholder sites (literature_site_record) and grab localities are neutral."""
    if A.lit or B.lit:
        return WT["type_neutral"], False
    ga, gb = TYPE_GROUP.get(A.typ, "other"), TYPE_GROUP.get(B.typ, "other")
    if A.typ == B.typ:
        return WT["type_same"], False
    if ga == "grab" or gb == "grab" or "other" in (ga, gb):
        return WT["type_neutral"], False
    if ga == gb:
        return WT["type_compatible"], False
    return WT["type_incompatible"], True


_DRANK = {"day": 4, "month": 3, "year": 2, "near_year": 1, "differ": 0}


def date_bits(A, B):
    best = None
    for a in (A.date, A.date2):
        for b in (B.date, B.date2):
            rel = L.date_relation(a, b)
            if rel is not None and (best is None or _DRANK[rel] > _DRANK[best]):
                best = rel
    if best is None:
        return 0.0, None
    return {"day": WT["date_same_day"], "month": WT["date_same_month"], "year": WT["date_same_year"], "near_year": 0.0,
            "differ": WT["date_differ_years_2plus"]}[best], best


def chain_bits(world, sa, sb):
    """Strongest link between any source of A and any source of B -> (bits, text). Never summed."""
    best, txt = 0.0, None
    for a in sa:
        for b in sb:
            if a == b:
                continue
            k = (a, b) if a < b else (b, a)
            c = world.source_chain_cache.get(k)
            if c is None:
                c = _chain(world, a, b)
                world.source_chain_cache[k] = c
            if c[0] > best:
                best, txt = c
    return best, txt


def _chain(world, a, b):
    A, B = world.sources.get(a), world.sources.get(b)
    if A is None or B is None:
        return 0.0, None
    if (a, b) in world.cited_pairs or (b, a) in world.cited_pairs:
        return WT["chain_cites_via_citation_table"], f"source_citation:{a}~{b}"
    if (A.doi and A.doi in B.cites) or (B.doi and B.doi in A.cites):
        return WT["chain_cites"], f"cites:{A.doi or a}~{B.doi or b}"
    sh = A.supp & B.supp
    if sh:
        return WT["chain_same_article"], f"same_article:{sorted(sh)[0]}"
    if A.collection and A.collection == B.collection:
        return WT["chain_same_collection"], f"same_collection:{A.collection}"
    if A.authors and B.authors and A.authors[0] == B.authors[0]:
        return WT["chain_shared_authors"], f"same_first_author:{A.authors[0]}"
    return 0.0, None


def stage1(world, dens, A, B, blocks):
    p = Pair(A.idx, B.idx, blocks)
    p.lit = A.lit or B.lit
    bits, ev, conf = p.bits, p.ev, p.conf
    # ---- location -----------------------------------------------------------------------------------------------
    d = L.haversine_m(A.lat, A.lon, B.lat, B.lon)
    rc = A.unc + B.unc
    p.d, p.rc = d, rc
    if d <= rc:
        p.loc_state = "agree"
        if rc > WT["loc_uninformative_combined_m"]:
            bl = 0.0
        else:
            rho = dens.density(A.lat, A.lon)
            pc = min(1.0, max(rho * math.pi * (rc / 1000.0) ** 2, WT["loc_p_min"]))
            bl = max(-1.0, min(10.0, math.log2(2.0 / pc) - 2.885 * (d / rc) ** 2))
        ev.append(f"coordinates_within_combined_uncertainty:{d:.0f}_m_of_{rc:.0f}_m [{bl:+.1f}]")
    elif d <= WT["loc_near_factor"] * rc:
        p.loc_state = "near"
        bl = WT["loc_near_bits"]
        conf.append(f"coordinates {d:.0f} m apart, beyond the combined uncertainty of {rc:.0f} m")
    else:
        p.loc_state = "far"
        bl = WT["loc_far_bits"]
        conf.append(f"coordinates {d:.0f} m apart, more than three times the combined uncertainty of {rc:.0f} m")
    bits["location"] = bl
    # ---- names --------------------------------------------------------------------------------------------------
    b = best_label(world, A, B)
    if b:
        bits["label"] = b[0]
        p.label = b[1:]
        ev.append(f"label_match:{b[1]}:'{b[2]}' ('{b[3]}' | '{b[4]}')" + (" generic" if b[5] else "") + f" [{b[0]:+.1f}]")
    else:
        spec_a = any(not is_generic_name(world, k) for _, _, k in A.name_keys)
        spec_b = any(not is_generic_name(world, k) for _, _, k in B.name_keys)
        if spec_a and spec_b:
            p.label_disagree = True
            bits["label"] = WT["label_both_specific_differ"]
            conf.append(f"names differ: '{A.label}' against '{B.label}'")
    # ---- type ---------------------------------------------------------------------------------------------------
    tb, mism = type_relation(A, B)
    if tb:
        bits["type"] = tb
    if mism:
        p.type_mismatch = True
        conf.append(f"feature types differ: {A.typ} against {B.typ}")
    elif tb > 0:
        ev.append(f"type:{A.typ}~{B.typ} [{tb:+.1f}]")
    # ---- dates --------------------------------------------------------------------------------------------------
    db, rel = date_bits(A, B)
    if rel is not None:
        bits["date"] = db
        if db > 0:
            ev.append(f"date:{rel}:{A.date_raw}~{B.date_raw} [{db:+.1f}]")
        elif db < 0:
            conf.append(f"sampling dates differ: {A.date_raw} against {B.date_raw}")
    # ---- campaign -----------------------------------------------------------------------------------------------
    if A.camp and B.camp:
        shared = set(A.camp) & set(B.camp)
        if shared:
            bits["campaign"] = WT["campaign_same"]
            ev.append(f"campaign:{A.camp_raw} [{WT['campaign_same']:+.1f}]")
        else:
            bits["campaign"] = WT["campaign_differ"]
    # ---- hole depth, elevation, country --------------------------------------------------------------------------
    if A.total_len and B.total_len and A.total_len > 0 and B.total_len > 0:
        dl = abs(A.total_len - B.total_len)
        if dl <= max(0.05, 0.01 * max(A.total_len, B.total_len)):
            bits["total_length"] = 2.0
            ev.append(f"total_length_match:{A.total_len:g}_m~{B.total_len:g}_m [+2.0]")
        elif dl > 0.5 * max(A.total_len, B.total_len):
            bits["total_length"] = -1.0
            conf.append(f"total length {A.total_len:g} m against {B.total_len:g} m")
    if A.elev is not None and B.elev is not None:
        de = abs(A.elev - B.elev)
        if de <= 3.0:
            bits["elevation"] = WT["elev_agree_3m"]
        elif de > 50.0:
            bits["elevation"] = WT["elev_conflict_50m"]
            conf.append(f"surface elevation {A.elev:g} m against {B.elev:g} m")
    if A.country and B.country and A.country != B.country and p.loc_state != "agree":
        p.country_mismatch = True
        bits["country"] = WT["country_differ"]
        conf.append(f"country codes differ: {A.country} against {B.country}")
    # ---- source chain -------------------------------------------------------------------------------------------
    cb, ctxt = chain_bits(world, A.srcs, B.srcs)
    if cb > 0:
        bits["chain"] = min(cb, WT["chain_cap"])
        ev.append(f"source_chain:{ctxt} [{bits['chain']:+.1f}]")
    # ---- hard identifiers ---------------------------------------------------------------------------------------
    if A.igsn and B.igsn and A.igsn.strip().lower() == B.igsn.strip().lower():
        p.hard = f"igsn:{A.igsn}"
    else:
        sa = {(s, i.strip().lower()) for s, i in A.altids}
        sb = {(s, i.strip().lower()) for s, i in B.altids}
        both = sa & sb
        if both:
            p.hard = "alternate_identifier:%s=%s" % sorted(both)[0]
    if p.hard:
        bits["hard_id"] = WT["hard_id"]
        ev.append(f"hard_identifier:{p.hard} [{WT['hard_id']:+.1f}]")
    return p


BLK_VALUES = 64                  # the candidate came from the value-fingerprint block (hpc/linkage.py)


def wants_stage2(p):
    return bool(p.label or p.hard or p.loc_state in ("agree", "near") or p.bits.get("campaign", 0) > 0 or p.blocks & BLK_VALUES)


# =================================================================================================================
# stage 2: depth profiles and value fingerprints
# =================================================================================================================
def _profile(samples, frame):
    out = []
    for s in samples:
        iv = s.depth if frame == "depth" else s.elev
        if iv is not None:
            out.append((iv[0], iv[1], s.sid))
    return out


def _depth_bits(res, factor, per_match=None):
    """Bits for a depth-set agreement. per_match = log2(0.9 / chance of one random depth finding a partner within the tolerance): a dense grid
    (1 cm steps against a 1 cm tolerance) matches by chance, so it earns nothing; a sparse irregular set earns up to the caps of WEIGHTS."""
    m, na, nb, frac = len(res["pairs"]), res["n_a"], res["n_b"], res["frac"]
    bits = 0.0
    if m >= 3 and frac >= 0.8:
        bits = WT["depth_set_3plus_80pct"]
    elif m >= 3 and frac >= 0.5:
        bits = WT["depth_set_3plus_50pct"]
    elif m == 2 and frac >= 0.5:
        bits = WT["depth_set_2"]
    elif m == 1 and min(na, nb) == 1:
        bits = WT["depth_single_match"]
    elif m == 0 and res["overlap_unmatched"] >= 3 and min(na, nb) >= 3:
        bits = WT["depth_no_match_overlap"]
    if bits > 0 and per_match is not None:
        bits = min(bits, max(m * per_match, 0.0))
    if bits > 0 and factor:
        bits *= WT["depth_unit_factor_multiplier"]
    return bits


_FAMILIES = (("grain_size", re.compile(r"gravel|sand|silt|clay|grain_size")),
             ("bulk_density_water", re.compile(r"bulk_density|water_content|ice_content|moisture|porosity|salinity")),
             ("carbon_nitrogen", re.compile(r"carbon|nitrogen|cn_ratio|toc_tn|soc_|organic_matter|loss_on_ignition|c_n_")),
             ("isotopes", re.compile(r"d18o|d2h|d_excess|deuterium")))


def var_family(var):
    for name, rx in _FAMILIES:
        if rx.search(var):
            return name
    return var


def family_bits(agree):
    """Bits of the agreeing variables of one sample pair. Variables of one family (gravel, sand and silt sum to 100; TOC, TN and TC move
    together) are not independent: the best counts in full, the others a quarter each. The top three families are summed."""
    fam = {}
    for v, b in agree:
        fam.setdefault(var_family(v), []).append(b)
    vals = sorted((max(bs) + 0.25 * (sum(bs) - max(bs)) for bs in fam.values()), reverse=True)
    return sum(vals[:WT["fp_pair_top_k"]]), len(fam)


def compare_meas(world, sa, sb):
    """Values of the same variable on two samples -> ([(var, bits)], [var]). Only the same unit is compared; rounding of the coarser
    value is the tolerance; a variable whose two lists share no agreeing pair and some comparable pair is a difference."""
    agree, differ = [], []
    if not sa.meas or not sb.meas:
        return agree, differ
    for var, la in sa.meas.items():
        lb = sb.meas.get(var)
        if not lb:
            continue
        ok, comparable, bestbits = False, False, 0.0
        for xa, ta, ua in la:
            for xb, tb, ub in lb:
                if ua != ub:
                    continue
                comparable = True
                tol = max(ta, tb)
                if abs(xa - xb) <= tol + 1e-12 * max(1.0, abs(xa)):
                    ok = True
                    bestbits = max(bestbits, world.vindex.bits(var, xa, tol, WT["fp_bits_per_value_min"], WT["fp_bits_per_value_max"]))
        if ok:
            agree.append((var, bestbits))
        elif comparable:
            differ.append(var)
    return agree, differ


def _label_pairs(SA, SB, used_a, used_b):
    """Pairs of samples without a depth partner whose labels agree (tier 0-2) and are unique inside their feature."""
    def index(S, used):
        d = {}
        for s in S:
            if s.sid in used or s.keys is None or s.keys.generic_shape:
                continue
            for k in {s.keys.exact, s.keys.core}:
                if len(k) >= 3:
                    d.setdefault(k, []).append(s)
        return d
    ia, ib = index(SA, used_a), index(SB, used_b)
    out, seen_a, seen_b = [], set(), set()
    for k, la in ia.items():
        lb = ib.get(k)
        if lb and len(la) == 1 and len(lb) == 1 and la[0].sid not in seen_a and lb[0].sid not in seen_b:
            seen_a.add(la[0].sid)
            seen_b.add(lb[0].sid)
            out.append((la[0], lb[0]))
    return out


def mat_compatible(ma, mb):
    if ma == mb or ma in MAT_ANY or mb in MAT_ANY:
        return True
    ga, gb = MAT_GROUP.get(ma), MAT_GROUP.get(mb)
    return ga is not None and ga == gb


def sample_pairs(world, p, SA, SB, tol_abs=None, tol_rel=None):
    """Matching of the samples of two features: by depth (with the unit factor found at the feature level), then by label.
    -> list of dicts {a, b, how, label_tier, agree, differ, bits, material_ok, ambiguous}."""
    tol_abs = WT["depth_tol_abs_m"] if tol_abs is None else tol_abs
    tol_rel = WT["depth_tol_rel"] if tol_rel is None else tol_rel
    byA, byB = {s.sid: s for s in SA}, {s.sid: s for s in SB}
    out, used_a, used_b = [], set(), set()
    for frame in ("depth", "elev"):
        pa, pb = _profile(SA, frame), _profile(SB, frame)
        if not pa or not pb:
            continue
        pa = [x for x in pa if x[2] not in used_a]
        pb = [x for x in pb if x[2] not in used_b]
        if not pa or not pb:
            continue
        res = L.match_profiles(pa, pb, tol_abs, tol_rel, scale_b=p.unit_factor or 1.0)
        for ka, kb in res["pairs"]:
            used_a.add(ka)
            used_b.add(kb)
            out.append({"a": ka, "b": kb, "how": frame, "ambiguous": (ka, kb) in res["ambiguous_pairs"]})
    for sa, sb in _label_pairs(SA, SB, used_a, used_b):
        used_a.add(sa.sid)
        used_b.add(sb.sid)
        out.append({"a": sa.sid, "b": sb.sid, "how": "label", "ambiguous": False})
    for e in out:
        sa, sb = byA[e["a"]], byB[e["b"]]
        e["label_tier"] = None
        if sa.keys is not None and sb.keys is not None:
            m = L.label_match(sa.keys, sb.keys)
            if m:
                e["label_tier"] = m[0]
                e["label_generic"] = sa.keys.generic_shape or sb.keys.generic_shape
        e["agree"], e["differ"] = compare_meas(world, sa, sb)
        e["bits"], e["n_families"] = family_bits(e["agree"])
        e["material_ok"] = mat_compatible(sa.mat, sb.mat)
        e["no_data"] = not sa.meas and not sb.meas
    return out


def stage2(world, p, A, B):
    """Depth-profile and value-fingerprint evidence for a pair whose samples are in world.samples_cache."""
    SA, SB = world.samples_cache.get(A.idx) or [], world.samples_cache.get(B.idx) or []
    if not SA or not SB:
        return
    p.stage2 = True
    bits, ev, conf = p.bits, p.ev, p.conf
    # ---- depth profile ---------------------------------------------------------------------------------------------
    for frame in ("depth", "elev"):
        pa, pb = _profile(SA, frame), _profile(SB, frame)
        if not pa or not pb:
            continue
        factor, r1, rb = L.best_scale_match(pa, pb, WT["depth_tol_abs_m"], WT["depth_tol_rel"])
        res = rb if factor else r1
        # chance that one random depth finds a partner in the denser of the two profiles within the tolerance
        gaps = [g for g in (L.median_gap([(t + b) / 2 for t, b, _ in pa]), L.median_gap([(t + b) / 2 for t, b, _ in pb])) if g]
        mids_all = sorted((t + b) / 2 for t, b, _ in pa)
        tol_med = max(WT["depth_tol_abs_m"], WT["depth_tol_rel"] * abs(mids_all[len(mids_all) // 2]))
        p0 = WT["depth_p0_ceiling"] if not gaps else min(WT["depth_p0_ceiling"], max(WT["depth_p0_floor"], 2.0 * tol_med / min(gaps)))
        per_match = math.log2(WT["depth_m_same"] / p0)
        db = _depth_bits(res, factor, per_match)
        if db > 0:
            mids = [(t + b) / 2 for t, b, _ in pa]
            if not L.spacing_irregular(mids) and len(res["pairs"]) >= 3:
                db = min(db, WT["depth_set_3plus_50pct"])
            elif len(res["pairs"]) >= 3 and res["frac"] >= 0.8:
                db = min(db + WT["depth_set_irregular_bonus"] * (0.6 if factor else 1.0) * (1.0 if per_match * len(res["pairs"]) > 5.0 else 0.0),
                         WT["depth_set_3plus_80pct"] + WT["depth_set_irregular_bonus"])
        bits["depth"] = db
        rep_a, rep_b = L.replicate_fraction(pa), L.replicate_fraction(pb)
        if (max(rep_a, rep_b) >= WT["composite_replicate_fraction"] and min(rep_a, rep_b) < 0.15 and len(res["pairs"]) >= 5
                and not (p.label and p.label[0][0] in "012")):
            p.replicate_note = (f"one record holds several samples at one depth ({max(rep_a, rep_b):.0%} of its samples share a depth with another): "
                                f"a composite of several cores, not the same feature")
        p.depth = {"frame": frame, "n_a": res["n_a"], "n_b": res["n_b"], "n_match": len(res["pairs"]), "frac": round(res["frac"], 2),
                   "factor": factor, "chance_per_sample": round(p0, 3)}
        if factor:
            p.unit_factor = factor
            conf.append(f"depth profiles agree only after a factor {factor:g} on one of them (cm against m?)")
            ev.append(f"depth_profile_match_after_unit_factor_{factor:g}:{len(res['pairs'])}_of_{min(res['n_a'], res['n_b'])} [{db:+.1f}]")
        elif db > 0:
            ev.append(f"depth_profile_match:{len(res['pairs'])}_of_{min(res['n_a'], res['n_b'])}_samples ({res['n_a']} against {res['n_b']}) [{db:+.1f}]")
        elif db < 0:
            conf.append(f"depth profiles disagree: {res['overlap_unmatched']} samples of one lie inside the other's range without a partner")
        break
    # ---- value fingerprints -----------------------------------------------------------------------------------------
    # Judged sample pair by sample pair. Under 'same sample' two reports of a variable agree with probability m (0.6: a re-measurement often
    # does not); under 'different samples' with the chance of that value in the database (u, ValueIndex). Agreement is worth log2(m/u) bits,
    # a disagreement log2(1-m) = -1.3 bits. A matched sample pair is 'same' when its own total is >= +3 bits (exact copies, or a physical
    # measurement that agrees), 'different' when it is below 0. The feature pair then has
    #   same samples, few different ones      the features agree (positive bits from the 'same' samples, -2 bits per 'different' sample pair);
    #   some same, many different (< 60 %)    PARTIAL OVERLAP: a composite or compilation record; not the same feature, its same samples are linked;
    #   none same, the total below -10 bits   the values contradict identity (neighbouring cores of one lake share depth grids and a few
    #                                         coincident values).
    pairs = sample_pairs(world, p, SA, SB)
    p.fp = {"pairs": len(pairs), "agree": 0, "differ": 0, "vars": set(), "n_compared": 0, "llr": 0.0, "same_samples": 0, "different_samples": 0}
    m_same = WT["fp_m_same"]
    same_strengths, n_diff_pairs, llr_total, differ_n = [], 0, 0.0, 0
    for e in pairs:
        if not e["material_ok"] or not (e["agree"] or e["differ"]):
            continue
        p.fp["n_compared"] += 1
        llr_s = e["bits"] + e["n_families"] * math.log2(m_same) + len(e["differ"]) * math.log2(1.0 - m_same)
        llr_total += llr_s
        p.fp["agree"] += len(e["agree"])
        differ_n += len(e["differ"])
        p.fp["vars"].update(v for v, _ in e["agree"])
        if llr_s >= 3.0:
            same_strengths.append(e["bits"])
        elif llr_s < 0.0:
            n_diff_pairs += 1
    p.fp["differ"] = differ_n
    p.fp["llr"] = round(llr_total, 1)
    p.fp["same_samples"], p.fp["different_samples"] = len(same_strengths), n_diff_pairs
    same_strengths.sort(reverse=True)
    pos = 0.0
    for k, st in enumerate(same_strengths):
        pos += min(st, WT["fp_pair_cap"]) * (0.8 ** k)
    pos = min(pos, WT["fp_total_cap"])
    neg = max(WT["fp_differ_floor"], -2.0 * n_diff_pairs)
    total = pos + neg
    n_cmp = p.fp["n_compared"]
    if differ_n:
        conf.append(f"{differ_n} compared values differ at matched samples" + (f" ({p.fp['agree']} agree)" if p.fp["agree"] else ""))
    p.fp_bits = total
    p.fp_contradict = n_cmp >= 3 and not same_strengths and llr_total < WT["fp_contradict_llr"]
    p.overlap_partial = n_cmp >= 4 and len(same_strengths) >= 2 and len(same_strengths) / n_cmp < 0.6
    if p.fp_contradict:
        conf.append(f"the values contradict identity: {p.fp['agree']} agree and {differ_n} differ over {n_cmp} samples (log-likelihood ratio {llr_total:.0f} bits)")
    if p.replicate_note and len(same_strengths) >= 3:               # only a record that also repeats samples of the other is a composite of it
        p.composite = True
        conf.append(p.replicate_note)
    if p.overlap_partial:
        p.composite = True
        conf.append(f"partial overlap: {len(same_strengths)} of {n_cmp} compared sample pairs are copies of each other, the rest differ: a composite or "
                    f"compilation record, not the same feature")
    if total != 0.0:
        bits["values"] = total
    if same_strengths:
        ev.append(f"value_fingerprint_agrees:{'+'.join(sorted(p.fp['vars']))}:{p.fp['agree']}_values_at_{len(same_strengths)}_of_{n_cmp}_samples [{total:+.1f}]")


# =================================================================================================================
# classification
# =================================================================================================================
def classify(p, use_values=True):
    """Set p.score, p.channels, p.rank, p.cls, p.caps from p.bits. use_values=False scores without the value fingerprint (held-out check)."""
    b = dict(p.bits)
    if not use_values:
        b.pop("values", None)
    th = WT["informative_min_bits"]
    ch = set()
    if b.get("label", 0) >= th["label"]:
        ch.add("label")
    if p.loc_state == "agree" and b.get("location", 0) >= th["location"]:
        ch.add("location")
    if b.get("depth", 0) >= th["depth"]:
        ch.add("depth")
    if b.get("values", 0) >= th["values"]:
        ch.add("values")
    if b.get("campaign", 0) + b.get("date", 0) + b.get("total_length", 0) >= th["campaign_date"]:
        ch.add("context")
    if p.hard:
        ch.add("hard_id")
    score = sum(b.values())
    fp = b.get("values", 0.0)
    agree = p.loc_state == "agree"
    rank = 0
    if p.hard:
        rank = 3 if agree else 2
    if score >= WT["score_certain"] and agree and len(ch) >= 3 and not p.label_disagree:
        rank = max(rank, 3)
    elif score >= WT["score_probable"] and len(ch) >= 2:
        rank = max(rank, 2)
    elif score >= WT["score_possible"] and ("label" in ch or "values" in ch or b.get("label", 0) >= 2.0
                                            or ("location" in ch and "depth" in ch)
                                            or (b.get("location", 0) >= 6.0 and not p.label_disagree)):
        rank = max(rank, 1)
    caps = []
    if rank >= 2 and not p.hard and "label" not in ch and not (ch & {"depth", "values"}):
        rank = 1                                  # place and campaign alone: neighbouring profiles of one campaign look exactly like this
        caps.append("no_name_or_sample_corroboration")
    if rank == 2 and not p.hard and not (ch & {"depth", "values", "context"}):
        rank = 1                                  # name and place alone (the authors audit 2026-10-14: 5 of 9 wrong links were of this kind, e.g. KU-T2-03 / KU_T2_3)
        caps.append("name_and_place_only")
    if p.loc_state == "far":
        if not (p.hard or fp >= WT["fp_veto_override_bits"]):
            rank = min(rank, 1)
            caps.append("location_far")
        else:
            rank = min(rank, 2)
            caps.append("location_far_but_values_or_id_agree")
    elif p.loc_state == "near":
        if rank > 2:
            caps.append("location_beyond_combined_uncertainty")
        rank = min(rank, 2)
    if p.type_mismatch and not p.hard:
        if rank > 2:
            caps.append("feature_types_differ")
        rank = min(rank, 2)
    if p.country_mismatch and not p.hard:
        rank = min(rank, 1)
        caps.append("country_codes_differ")
    if p.label_disagree and not p.hard:
        if not (fp >= WT["fp_veto_override_bits"] or (b.get("depth", 0) >= 4.0 and b.get("location", 0) >= 6.0)):
            if rank > 1:
                caps.append("names_differ")
            rank = min(rank, 1)
    if use_values and p.fp and p.fp["agree"] == 0 and p.fp["differ"] >= 3 and not p.hard:
        rank = min(rank, 1)                       # three or more values compared and none agrees: the samples are not copies, the pair is not proved
        caps.append("compared_values_all_differ")
    if use_values and p.fp and p.fp["differ"] > p.fp["agree"] and not p.hard:
        if rank > 1:
            caps.append("compared_values_mostly_differ")
        rank = min(rank, 1)                       # more compared values differ than agree: not one record (was a cap at probable until the authors audit of 2026-10-14)
    if use_values and (p.overlap_partial or p.composite) and not p.hard:
        rank = min(rank, 1)
        caps.append("composite_or_overlapping_record" if p.composite else "partial_overlap_composite_record")
    if use_values and p.fp_contradict and not p.hard:
        # neighbouring cores of one site share depth grids, a label stem and a few coincident values: not one core
        rank = 0 if "label" not in ch else min(rank, 1)
        caps.append("values_contradict_identity")
    if not use_values:
        return score, ch, rank
    p.score, p.channels, p.rank, p.cls, p.caps = score, ch, rank, RANK_NAME[rank], caps
    return score, ch, rank


def evidence_list(p, level="sampling_feature"):
    ev = list(p.ev)
    ev.append(f"score:{p.score:.1f}_bits")
    ev.append("channels:" + "+".join(sorted(p.channels)) if p.channels else "channels:none")
    ev.append(L.RULES_VERSION)
    return ev


def conflict_text(p):
    c = list(p.conf)
    if p.caps:
        c.append("class limited by: " + ", ".join(p.caps))
    if p.demoted:
        c.append(p.demoted)
    return "; ".join(c) or None


# =================================================================================================================
# sample-level classes
# =================================================================================================================
def sample_class(parent_rank, e):
    """Class of a matched sample pair inside an accepted feature pair, or None. parent_rank 3 certain, 2 probable."""
    if parent_rank < 2 or not e["material_ok"]:
        return None
    agree, differ = e["agree"], e["differ"]
    tier = e["label_tier"]
    label_ok = tier is not None and tier[0] in "012" and not e.get("label_generic")
    by_depth = e["how"] in ("depth", "elev")
    if differ and not agree:
        return None
    if by_depth:
        if e["ambiguous"]:                                   # replicates at one depth: only a label AND a value agreement decide
            return "probable" if (label_ok and agree and not differ) or (agree and e["bits"] >= 8.0 and not differ) else None
        if label_ok and agree and not differ:
            return "certain" if parent_rank == 3 else "probable"
        if agree and e["bits"] >= 8.0 and not differ:
            return "certain" if parent_rank == 3 else "probable"
        if (label_ok or agree or e["no_data"]) and not differ:
            return "probable"
        return None
    if e["how"] == "label" and label_ok and agree and not differ:
        return "probable"
    return None


def sample_evidence(e, parent_text):
    """parent_text: 'parent_sampling_feature_same_as:<assertion id>' or 'parent_features_are_a_composite_record_pair:<a>~<b>'."""
    ev = [parent_text]
    if e["how"] in ("depth", "elev"):
        ev.append(f"{e['how']}_match_within_tolerance")
    if e["label_tier"]:
        ev.append(f"label_match:{e['label_tier']}")
    if e["agree"]:
        ev.append("value_fingerprint_agrees:" + "+".join(sorted(v for v, _ in e["agree"])))
    if e["ambiguous"]:
        ev.append("depth_match_ambiguous")
    ev.append(L.RULES_VERSION)
    return ev
