"""Error and mislabelling detectors of hpc/linkage.py. They FLAG, they never correct: every hit is a qc_issue row (rule names start with
'linkage_', raised_by 'rule:linkage') and a row of hpc/out/qc_review.csv for a person to look at.

  linkage_label_reused_within_source     one label names sampling features at distant places inside ONE source
  linkage_label_group_code               the same, for a label used by many features of a source (a campaign or dataset code, one issue per source)
  linkage_label_reused_across_sources    a specific label names features at distant places in different sources (do not link on the label alone)
  linkage_coordinate_conflict            two features that agree in name / profile / values / dates but not in place
  linkage_source_position_conflict       ONE feature (merged by an adapter on an identifier) whose sources give positions that disagree: the pair
                                         never meets as a candidate, so only the as-given coordinates of its occurrences show it
  linkage_systematic_position_offset     the same offset on many features of the same two sources (datum, projection, georeferencing): one issue per
                                         source pair instead of hundreds of single-feature findings
  linkage_longitude_sign_flip            mirrored longitude (Alaska against Chukotka, E against W) puts the point where its twin, its source or its country is
  linkage_negated_latitude               the same for the latitude sign
  linkage_latlon_swapped                 latitude and longitude exchanged
  linkage_outside_stated_country         the point lies outside the country the record states
  linkage_isolated_in_source             far from every other feature of its source (and no mirror/swap explains it)
  linkage_at_sea                         no land within the stated uncertainty (needs hpc/data/land_mask_0p01.npz; subsea permafrost is legitimate)
  linkage_duplicate_feature_in_source    two features of one source with the same name and the same place
  linkage_duplicate_sample_rows          two samples of one feature with the same label and depth
  linkage_duplicate_measurement_rows     the same value twice on one sample in one source (one issue per source and variable)
  linkage_sample_label_typo              two sample labels that differ by a typo but name the same depth and values
  linkage_depth_unit_error               a depth profile that agrees with its twin only after a factor 10 / 100 / 1000 (cm against m), or that is
                                         about 100x its source's other profiles
  linkage_depth_beyond_hole_length       a sample deeper than the stated length of its sampling feature
  linkage_elevation_conflict             linked features whose surface elevations differ by more than 50 m
  linkage_elevation_implausible          a surface elevation outside -300 .. 6500 m
"""
from __future__ import annotations

import itertools
import math
import re
import statistics
from collections import Counter, defaultdict

import linkage_lib as L
import linkage_score as SC
from gidb import ids
from linkage_lib import WEIGHTS as WT

QC_COLS = ["issue_id", "rule", "severity", "entity_kind", "entity_id", "label", "type", "sources", "lat", "lon", "unc_m", "message",
           "counterpart_id", "counterpart_label", "counterpart_sources", "distance_m", "suggested_check", "pi_verdict"]

MAX_ROWS_PER_RULE = 50000

COUNTRY_BOXES = {
    "RU": [(41.0, 82.0, 19.0, 180.0), (60.0, 72.0, -180.0, -168.5)],
    "US": [(24.0, 72.0, -180.0, -66.0), (51.0, 53.0, 172.0, 180.0)],
    "CA": [(41.0, 84.0, -141.5, -52.0)],
    "GL": [(59.0, 84.0, -74.0, -11.0)],
    "NO": [(57.0, 72.0, 4.0, 32.0), (74.0, 81.0, 9.0, 35.0), (70.5, 71.5, -9.5, -7.5)],
    "SJ": [(74.0, 81.0, 9.0, 35.0)],
    "SE": [(55.0, 70.0, 10.5, 25.0)],
    "FI": [(59.5, 70.5, 19.0, 32.0)],
    "IS": [(63.0, 67.0, -25.0, -13.0)],
    "MN": [(41.5, 52.5, 87.0, 120.0)],
    "CN": [(18.0, 54.0, 73.0, 135.5)],
    "KZ": [(40.5, 56.0, 46.0, 88.0)],
    "JP": [(24.0, 46.0, 122.0, 146.0)],
    "CH": [(45.8, 47.9, 5.9, 10.6)],
    "AT": [(46.3, 49.1, 9.5, 17.2)],
    "IT": [(35.0, 47.2, 6.5, 18.6)],
    "FR": [(41.0, 51.2, -5.5, 9.7)],
    "DE": [(47.2, 55.1, 5.8, 15.1)],
    "PL": [(49.0, 54.9, 14.0, 24.2)],
    "KG": [(39.0, 43.3, 69.0, 80.5)],
    "TJ": [(36.6, 41.1, 67.3, 75.2)],
    "NP": [(26.3, 30.5, 80.0, 88.3)],
    "GB": [(49.8, 60.9, -8.7, 1.8)],
}
REGION_BOXES = {"alaska": [(51.0, 72.0, -180.0, -129.0), (51.0, 53.0, 172.0, 180.0)], "yukon": [(59.9, 69.8, -141.2, -123.5)],
                "svalbard": [(74.0, 81.0, 9.0, 35.0)]}
MARGIN_DEG = 0.25


def in_boxes(lat, lon, boxes, margin=MARGIN_DEG):
    return any(a - margin <= lat <= b + margin and c - margin <= lon <= d + margin for a, b, c, d in boxes)


def transforms(lat, lon):
    """Candidate corrections of a suspect coordinate pair: (name, lat, lon)."""
    out = [("longitude_sign_flip", lat, -lon), ("negated_latitude", -lat, lon)]
    if abs(lon) <= 90.0 and abs(lat) <= 180.0:
        out.append(("latlon_swapped", lon, lat))
    return [(n, a, b) for n, a, b in out if -90.0 <= a <= 90.0 and -180.0 <= b <= 180.0]


class Emitter:
    def __init__(self, world):
        self.world = world
        self.issues, self.rows = [], []
        self.count = Counter()
        self.seen = set()
        self.extra = {}                         # structured results for the summary (e.g. the systematic offsets of source pairs)

    def feat_ctx(self, f):
        return {"label": f.label, "type": f.typ, "sources": "; ".join(sorted(f.srcs)[:3]), "lat": round(f.lat, 6), "lon": round(f.lon, 6),
                "unc_m": round(f.unc, 1)}

    def emit(self, rule, severity, kind, eid, msg, f=None, other=None, dist=None, check=""):
        iid = ids.stable("qc", rule, eid, msg)
        if iid in self.seen:
            return
        self.seen.add(iid)
        self.count[rule] += 1
        if self.count[rule] > MAX_ROWS_PER_RULE:
            return
        self.issues.append({"issue_id": iid, "entity_kind": kind, "entity_id": eid, "rule": rule, "severity": severity, "message": msg})
        row = {"issue_id": iid, "rule": rule, "severity": severity, "entity_kind": kind, "entity_id": eid, "message": msg,
               "suggested_check": check, "pi_verdict": ""}
        if f is not None:
            row.update(self.feat_ctx(f))
        if other is not None:
            row.update({"counterpart_id": other.sf, "counterpart_label": other.label, "counterpart_sources": "; ".join(sorted(other.srcs)[:3])})
        if dist is not None:
            row["distance_m"] = round(dist, 1)
        self.rows.append(row)


# =================================================================================================================
# label reuse
# =================================================================================================================
def _cluster(feats, link_floor_m=5000.0):
    """Single-linkage clusters of features: two are linked when closer than max(5 km, combined uncertainty)."""
    g = L._Grid(link_floor_m)
    for f in feats:
        g.add(f.idx, f.lat, f.lon)
    byidx = {f.idx: f for f in feats}
    uf = L.UnionFind()
    for f in feats:
        uf.find(f.idx)
        for j in g.near(f.lat, f.lon, link_floor_m + f.unc):
            if j <= f.idx:
                continue
            o = byidx[j]
            if L.haversine_m(f.lat, f.lon, o.lat, o.lon) <= max(link_floor_m, f.unc + o.unc):
                uf.union(f.idx, j)
    return [[byidx[i] for i in m] for m in uf.components().values()]


def label_reuse(world, em, stats):
    groups = defaultdict(list)
    for f in world.feats:
        if f.lit or not f.name_keys:
            continue
        lk = f.name_keys[0][2]
        if lk.generic_shape or len(lk.exact) < 3:
            continue
        groups[lk.exact].append(f)
    for key, fl in groups.items():
        if len(fl) < 2:
            continue
        clusters = _cluster(fl)
        if len(clusters) < 2:
            continue
        stats["label_groups_with_distant_places"] += 1
        # sources that hold features in two or more clusters
        src_clusters = defaultdict(set)
        for ci, cl in enumerate(clusters):
            for f in cl:
                for s in f.srcs:
                    src_clusters[s].add(ci)
        within = sorted(s for s, c in src_clusters.items() if len(c) >= 2)
        # nearest distance between two clusters
        cent = [(sum(f.lat for f in cl) / len(cl), sum(f.lon for f in cl) / len(cl)) for cl in clusters]
        dmin = min(L.haversine_m(*cent[a], *cent[b]) for a in range(len(cent)) for b in range(a + 1, len(cent)))
        n = len(fl)
        if within and n > 8:
            for s in within:
                inside = [f for f in fl if s in f.srcs]
                places = len({ci for ci, cl in enumerate(clusters) for f in cl if s in f.srcs})
                em.emit("linkage_label_group_code", "info", "source", s,
                        f"label '{fl[0].label}' (key {key}) names {len(inside)} sampling features at {places} places more than 5 km apart in this "
                        f"source: it is a group, campaign or dataset code, not a sampling-feature id; do not link on it",
                        check="read the label column of the source; the sampling-feature id should come from another column")
            continue
        for ci, cl in enumerate(clusters):
            for f in cl:
                if within and any(s in within for s in f.srcs):
                    srcs = [s for s in sorted(f.srcs) if s in within]
                    em.emit("linkage_label_reused_within_source", "warning", "sampling_feature", f.sf,
                            f"label '{f.label}' is used for {n} sampling features at {len(clusters)} places (nearest {dmin / 1000:.0f} km apart) "
                            f"inside source {srcs[0]}: one label names different things",
                            f=f, check="open the source: is the label a station number reused per transect or a typo?")
                elif n <= 8 and not within:
                    em.emit("linkage_label_reused_across_sources", "info", "sampling_feature", f.sf,
                            f"label '{f.label}' names {n} sampling features at {len(clusters)} places (nearest {dmin / 1000:.0f} km apart) in "
                            f"different sources: do not link on the label alone",
                            f=f, check="only a problem if one of the positions is wrong")


# =================================================================================================================
# coordinates: conflicts, flips, swaps, country, isolation, sea
# =================================================================================================================
def coordinate_conflicts(world, results, em, stats):
    """Pairs that agree where it counts (a depth profile, values or an identifier, plus one more channel) but not in place. A shared label alone
    is label reuse, not a conflict; a label that a mirrored / negated / swapped coordinate reconciles to within 200 m is reported as a flip."""
    feats = world.feats
    for p in results.values():
        if p.loc_state == "agree" or p.lit:
            continue
        A, B = feats[p.i], feats[p.j]
        strong = p.channels - {"location"}
        profile = p.channels & {"depth", "values", "hard_id"}
        label_ok = p.label is not None and not p.label[4] and p.bits.get("label", 0) >= 6.0
        # a coordinate conflict has a scale: a position error is a few km to a few tens of km. A depth profile that coincides with a shared
        # label 1,000 km away is a label collision, not one core with a wrong position; only identical values (>= 12 bits) or a hard id
        # make a far pair a conflict.
        strong_values = "values" in p.channels and p.fp_bits >= WT["fp_veto_override_bits"]
        conflict = bool(profile) and len(strong) >= 2 and bool(p.hard or strong_values or p.d <= 25000.0)
        if not (conflict or (label_ok and p.loc_state == "far")):
            continue
        if conflict:
            msg = (f"'{A.label}' and '{B.label}' agree in {'+'.join(sorted(strong))} but their coordinates are {p.d:.0f} m apart "
                   f"(combined uncertainty {p.rc:.0f} m)")
            for f, o in ((A, B), (B, A)):
                em.emit("linkage_coordinate_conflict", "warning", "sampling_feature", f.sf, msg + f" [other: {o.sf}]", f=f, other=o, dist=p.d,
                        check="which of the two positions is right? compare with the source's map, UTM fields or the other source")
            stats["coordinate_conflict_pairs"] += 1
        # does a mirror / negation / swap of one of them reconcile the pair?
        if p.loc_state == "far":
            fixed = []
            for f, o in ((A, B), (B, A)):
                for name, la, lo in transforms(f.lat, f.lon):
                    d2 = L.haversine_m(la, lo, o.lat, o.lon)
                    if d2 <= max(p.rc, 200.0):
                        fixed.append((name, f, o, d2))
            if fixed:
                for name, f, o, d2 in _which_is_wrong(world, fixed):
                    em.emit("linkage_" + name, "warning", "sampling_feature", f.sf,
                            f"'{f.label}' ({f.lat:.5f}, {f.lon:.5f}) agrees with '{o.label}' ({o.lat:.5f}, {o.lon:.5f}) in {'+'.join(sorted(strong)) or 'name'} "
                            f"if {name.replace('_', ' ')} is applied ({d2:.0f} m apart then, {p.d:.0f} m now)",
                            f=f, other=o, dist=p.d, check="check the sign / order of the coordinates in the source table; nothing was changed")
                    stats[f"pair_level_{name}"] += 1


def _which_is_wrong(world, fixed):
    """Of the (name, feature, other, d) corrections that reconcile a pair, the ones whose feature is also the odd one out in its country box
    or its source; all of them when nothing decides."""
    scored = []
    for name, f, o, d2 in fixed:
        odd = 0
        boxes = COUNTRY_BOXES.get(f.country or "")
        if boxes and not in_boxes(f.lat, f.lon, boxes):
            odd += 2
        ob = COUNTRY_BOXES.get(o.country or "")
        if ob and not in_boxes(o.lat, o.lon, ob):
            odd -= 2
        scored.append((odd, name, f, o, d2))
    top = max(s[0] for s in scored)
    return [(n, f, o, d) for odd, n, f, o, d in scored if odd == top]


# =================================================================================================================
# as-given coordinates of the occurrences of ONE sampling feature
# =================================================================================================================
MIN_OCC_CONFLICT_M = 100.0                # two sources whose positions of one feature are closer than this are never reported
SYSTEMATIC_MIN_FEATURES = 8               # an offset shared by at least this many features of one source pair is one finding, not many
_DEC = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_HEMI = re.compile(r"^(?:([NSEW])\s*)?(.*?)(?:\s*([NSEW]))?$", re.I)
_DMS = re.compile(r"^([+-]?\d{1,3})\s*[\u00b0\u00ba\u02da]\s*(?:(\d{1,2}(?:\.\d+)?)\s*['\u2032\u2019\u00b4]\s*)?"
                  r"(?:(\d{1,2}(?:\.\d+)?)\s*(?:\"|\u2033|\u201d|''|\u2032\u2032|\u2019\u2019)\s*)?$")


def parse_coord(text, axis):
    """(decimal degrees, resolution in degrees) of an as-given coordinate, or None. Understands decimals ('61.30187', '61,30187', '5.', '.5'), a
    hemisphere letter before or after ('61.3 N', 'W 138.9') and degree-minute-second text with degree marks (61 deg 18 min 6.73 sec N). Anything
    else (UTM, ranges, free text, a letter of the wrong axis) is None: the detector skips what it cannot read, it never guesses."""
    if text is None:
        return None
    s = str(text).strip().replace("\u2212", "-").replace(",", ".")
    m = _HEMI.match(s) if s else None
    if not m or (m.group(1) and m.group(3)):
        return None
    hemi = (m.group(1) or m.group(3) or "").upper()
    core = m.group(2).strip()
    if hemi and hemi not in ("NS" if axis == "lat" else "EW"):
        return None
    if _DEC.match(core):
        v = float(core)
        res = 10.0 ** (-(len(core.split(".")[1]) if "." in core else 0))
    else:
        d = _DMS.match(core)
        if not d:
            return None
        v = abs(float(d.group(1))) + (float(d.group(2)) if d.group(2) else 0.0) / 60.0 + (float(d.group(3)) if d.group(3) else 0.0) / 3600.0
        if d.group(1).strip().startswith("-"):
            v = -v
        if d.group(3):
            res = 10.0 ** (-(len(d.group(3).split(".")[1]) if "." in d.group(3) else 0)) / 3600.0
        elif d.group(2):
            res = 10.0 ** (-(len(d.group(2).split(".")[1]) if "." in d.group(2) else 0)) / 60.0
        else:
            res = 1.0
    if hemi in ("S", "W") and v > 0:
        v = -v
    return v, res


def _cell_radius_m(res_lat, res_lon, lat):
    return math.hypot(0.5 * res_lat * 111320.0, 0.5 * res_lon * 111320.0 * max(math.cos(math.radians(lat)), 0.01))


def _round2(x):
    return float(f"{x:.2g}")


def _diagnose(a, b, comb):
    """(rule suffix, words) for two disagreeing positions a, b = (lat, lon, radius, lat text, lon text): a mirrored, negated or swapped coordinate
    that reconciles them, else which axis differs. Only a diagnosis for the person reading the issue; nothing is corrected."""
    tol = max(3.0 * comb, MIN_OCC_CONFLICT_M)
    for first, second, which in ((a, b, "first"), (b, a, "second")):
        for name, la, lo in transforms(first[0], first[1]):
            if L.haversine_m(la, lo, second[0], second[1]) <= tol:
                return name, f"the two agree when the {name.replace('_', ' ')} is applied to the {which} one (({la:.5f}, {lo:.5f}))"
    dlat = b[0] - a[0]
    dlon = (b[1] - a[1] + 180.0) % 360.0 - 180.0
    north = abs(dlat) * 111320.0
    east = abs(dlon) * 111320.0 * math.cos(math.radians((a[0] + b[0]) / 2.0))
    if east <= tol:
        return "source_position_conflict", f"only the latitude differs (by {abs(dlat):.5f} degrees)"
    if north <= tol:
        return "source_position_conflict", f"only the longitude differs (by {abs(dlon):.5f} degrees)"
    return "source_position_conflict", "both coordinates differ"


def occurrence_coordinates(con, world, em, stats):
    """The same sampling feature carries as-given coordinates from two or more sources. Adapters merge records on an identifier (PIN number,
    borehole id, IGSN), so the sources of a merged feature never meet as a candidate pair and coordinate_conflicts() cannot see their
    disagreement; only the as-given coordinates of the occurrences keep it. Source is compared with source (two rows of one source are the
    duplicate detectors' business). A conflict: farther apart than three times the combined rounding radius of the two as-given strings, and at
    least 100 m. Diagnosed (mirrored longitude, negated latitude, swapped, one axis) but never corrected. An offset shared by 8 or more features
    of the same two sources is one finding about the sources (a datum or georeferencing difference), not many findings about features."""
    feats = world.feats
    occ = defaultdict(dict)                     # sf -> {source: (lat, lon, radius_m, lat text, lon text)}
    q = ("SELECT entity_id, source_id, lat_as_given, lon_as_given FROM occurrence WHERE entity_kind = 'sampling_feature' "
         "AND lat_as_given IS NOT NULL AND lon_as_given IS NOT NULL AND lat_as_given <> '' AND lon_as_given <> ''")
    for sf, src, lat_t, lon_t in con.execute(q):
        if sf not in world.by_sf:
            continue
        stats["occurrence_coordinate_rows"] += 1
        la, lo = parse_coord(lat_t, "lat"), parse_coord(lon_t, "lon")
        if la is None or lo is None or abs(la[0]) > 90.0 or abs(lo[0]) > 360.0:
            stats["occurrence_coordinates_not_decimal_or_dms"] += 1
            continue
        if la[0] == 0.0 and lo[0] == 0.0:
            stats["occurrence_coordinates_zero_zero_ignored"] += 1
            continue
        lon = lo[0] if lo[0] <= 180.0 else lo[0] - 360.0
        occ[sf].setdefault(src, (la[0], lon, _cell_radius_m(la[1], lo[1], la[0]), str(lat_t).strip(), str(lon_t).strip()))
    conflicts, compared = [], Counter()
    for sf, d in occ.items():
        if len(d) < 2:
            continue
        stats["occurrence_features_with_two_sources"] += 1
        best = None
        for (sa, a), (sb, b) in itertools.combinations(sorted(d.items()), 2):
            compared[(sa, sb)] += 1
            dist = L.haversine_m(a[0], a[1], b[0], b[1])
            comb = math.hypot(a[2], b[2])
            if dist > max(3.0 * comb, MIN_OCC_CONFLICT_M) and (best is None or dist > best["d"]):
                north = (b[0] - a[0]) * 111320.0
                east = ((b[1] - a[1] + 180.0) % 360.0 - 180.0) * 111320.0 * math.cos(math.radians((a[0] + b[0]) / 2.0))
                best = {"d": dist, "sa": sa, "a": a, "sb": sb, "b": b, "comb": comb, "north": north, "east": east}
        if best:
            best["f"], best["all"] = feats[world.by_sf[sf]], sorted(d.items())
            conflicts.append(best)
    stats["occurrence_coordinate_conflicts"] = len(conflicts)
    # ---- offsets shared by many features of one source pair (one cluster = one finding about the two sources) ------------------------
    members, systematic = {}, []
    by_pair = defaultdict(list)
    for c in conflicts:
        by_pair[(c["sa"], c["sb"])].append(c)
    for (sa, sb), cl in sorted(by_pair.items()):
        for mem, mn, me in _offset_clusters(cl):
            mag = math.hypot(mn, me)
            bearing = _bearing_deg(mn, me)
            spread = statistics.median(math.hypot(c["north"] - mn, c["east"] - me) for c in mem)
            for c in mem:
                members[c["f"].sf] = (sa, sb)
            systematic.append({"source_a": sa, "source_b": sb, "features_compared": compared[(sa, sb)], "features_in_conflict": len(cl),
                               "features_with_the_shared_offset": len(mem), "median_offset_m": round(mag, 1), "median_north_m": round(mn, 1),
                               "median_east_m": round(me, 1), "bearing_deg_from_a_to_b": round(bearing, 0), "spread_m": round(spread, 1),
                               "examples": sorted(c["f"].label for c in mem)[:5]})
            em.emit("linkage_systematic_position_offset", "warning", "source", sb,
                    f"the positions that {sb} and {sa} both give for some of the same features differ by a shared offset of about {_round2(mag):g} m toward "
                    f"bearing {5 * round(bearing / 5.0):.0f} degrees seen from {sa} (north {_round2(mn):g} m, east {_round2(me):g} m, spread "
                    f"{_round2(max(spread, 1.0)):g} m)", check="datum (NAD27 / NAD83 / WGS84), projection or georeferencing of one of the two sources, "
                    "probably per report or per campaign; nothing was changed")
            stats["systematic_offset_clusters"] += 1
    systematic.sort(key=lambda r: (r["source_a"], r["source_b"], -r["features_with_the_shared_offset"]))
    em.extra["systematic_offsets"] = systematic
    # ---- one issue per feature -----------------------------------------------------------------------------------------------------------
    for c in conflicts:
        f, a, b = c["f"], c["a"], c["b"]
        name, why = _diagnose(a, b, c["comb"])
        rule = "linkage_" + name
        nearest = min(c["all"], key=lambda sv: L.haversine_m(f.lat, f.lon, sv[1][0], sv[1][1]))
        coords = "; ".join(f"{s} gives ({v[3]}, {v[4]})" for s, v in c["all"][:4])
        msg = (f"'{f.label}' has positions from {len(c['all'])} sources that disagree by {c['d']:.0f} m (as-given precision {c['comb']:.0f} m): "
               f"{coords}; {why}; the database holds ({f.lat:.5f}, {f.lon:.5f}), the position of {nearest[0]}")
        em.emit(rule, "info" if f.sf in members else "warning", "sampling_feature", f.sf, msg, f=f, dist=c["d"],
                check="which source's position is right? compare with the maps or UTM fields of both sources; nothing was changed")
        stats["occurrence_conflict_" + name] += 1


def _bearing_deg(north, east):
    return (math.degrees(math.atan2(east, north)) + 360.0) % 360.0


def _offset_clusters(cl):
    """Groups of at least SYSTEMATIC_MIN_FEATURES conflicts of one source pair whose offset vectors (north, east in metres) agree, found densest
    first: an offset is shared when the vectors lie within max(35 % of its length, 3 combined rounding radii, 100 m) of each other. One
    source pair can carry several (one per report or campaign). Returns [(members, median north, median east)]."""
    left, out = list(cl), []

    def tol(v_n, v_e, comb):
        return max(0.35 * math.hypot(v_n, v_e), 3.0 * comb, MIN_OCC_CONFLICT_M)

    while len(left) >= SYSTEMATIC_MIN_FEATURES:
        best = []
        for c in left:
            near = [o for o in left if math.hypot(o["north"] - c["north"], o["east"] - c["east"]) <= tol(c["north"], c["east"], c["comb"])]
            if len(near) > len(best):
                best = near
        if len(best) < SYSTEMATIC_MIN_FEATURES:
            break
        mn, me = statistics.median(c["north"] for c in best), statistics.median(c["east"] for c in best)
        mem = [o for o in left if math.hypot(o["north"] - mn, o["east"] - me) <= tol(mn, me, o["comb"])]
        if len(mem) < SYSTEMATIC_MIN_FEATURES:
            break
        out.append((mem, statistics.median(c["north"] for c in mem), statistics.median(c["east"] for c in mem)))
        taken = {id(c) for c in mem}
        left = [o for o in left if id(o) not in taken]
    return out


def country_and_source_checks(world, em, stats):
    feats = world.feats
    flagged = set()
    for f in feats:
        boxes = COUNTRY_BOXES.get(f.country or "")
        reg = (f.region or "").lower()
        hits = [k for k in REGION_BOXES if re.search(r"" + k + r"(?!-)", reg)]        # 'Yukon-Koyukuk' is Alaska, not the Yukon
        rb = REGION_BOXES[hits[0]] if len(hits) == 1 else None                              # two regions named: not decidable here
        margin = MARGIN_DEG + min(f.unc, 50000.0) / 111320.0
        bad = False
        why = None
        if boxes and not in_boxes(f.lat, f.lon, boxes, margin):
            bad, why = True, f"country {f.country}"
        elif rb and not in_boxes(f.lat, f.lon, rb, margin):
            bad, why = True, f"region '{f.region}'"
        if not bad:
            continue
        flagged.add(f.idx)
        fix = [(n, la, lo) for n, la, lo in transforms(f.lat, f.lon) if in_boxes(la, lo, boxes or rb, MARGIN_DEG)]
        if fix:
            n, la, lo = fix[0]
            em.emit("linkage_" + n, "warning", "sampling_feature", f.sf,
                    f"'{f.label}' at ({f.lat:.5f}, {f.lon:.5f}) lies outside {why}; with {n.replace('_', ' ')} it is at ({la:.5f}, {lo:.5f}), inside",
                    f=f, check="check the sign / order of the coordinates in the source; nothing was changed")
            stats[f"country_level_{n}"] += 1
        else:
            em.emit("linkage_outside_stated_country", "warning", "sampling_feature", f.sf,
                    f"'{f.label}' at ({f.lat:.5f}, {f.lon:.5f}) lies outside {why} (margin {margin:.2f} deg)", f=f,
                    check="is the country / region field or the position wrong?")
            stats["outside_stated_country"] += 1
    # ---- isolated in its own source, and a mirror / swap that fits the source's other features --------------------------
    by_src = defaultdict(list)
    for f in feats:
        if len(f.srcs) == 1 and not f.lit:
            by_src[next(iter(f.srcs))].append(f)
    for s, fl in by_src.items():
        if len(fl) < 6:
            continue
        g = L._Grid(50000.0)
        byidx = {f.idx: f for f in fl}
        for f in fl:
            g.add(f.idx, f.lat, f.lon)
        n_iso = 0
        for f in fl:
            if next((j for j in g.near(f.lat, f.lon, 200000.0) if j != f.idx and L.haversine_m(f.lat, f.lon, byidx[j].lat, byidx[j].lon) <= 200000.0), None) is not None:
                continue
            others = [o for o in fl if o.idx != f.idx]
            # the source's other features are clustered (most have a neighbour within 100 km) but this one has none within 200 km
            clustered = sum(1 for o in others if next((j for j in g.near(o.lat, o.lon, 100000.0) if j != o.idx), None) is not None) / len(others)
            if clustered < 0.8:
                continue
            n_iso += 1
            fixes = []
            for n, la, lo in transforms(f.lat, f.lon):
                hits = [o for o in others if L.haversine_m(la, lo, o.lat, o.lon) <= 100000.0]
                if len(hits) >= max(2, min(5, len(others) // 5)):
                    fixes.append((n, la, lo, len(hits)))
            if fixes:
                n, la, lo, k = fixes[0]
                em.emit("linkage_" + n, "warning", "sampling_feature", f.sf,
                        f"'{f.label}' at ({f.lat:.5f}, {f.lon:.5f}) is >200 km from every other feature of {s}; with {n.replace('_', ' ')} it falls among "
                        f"{k} of them (({la:.5f}, {lo:.5f}))", f=f, check="check the sign / order of the coordinates in the source; nothing was changed")
                stats[f"source_level_{n}"] += 1
            elif f.idx not in flagged:
                em.emit("linkage_isolated_in_source", "info", "sampling_feature", f.sf,
                        f"'{f.label}' at ({f.lat:.5f}, {f.lon:.5f}) is >200 km from every other feature of {s} (the others are clustered)", f=f,
                        check="a real outlier site, or a wrong position?")
                stats["isolated_in_source"] += 1


class LandMask:
    """Optional coarse land mask (hpc/data/land_mask_0p05.npz, made by hpc/make_land_mask.py from Natural Earth 10 m land)."""

    def __init__(self, path):
        import numpy as np
        z = np.load(path)
        self.np = np
        self.step = float(z["step"])
        self.lat0, self.lon0 = float(z["lat0"]), float(z["lon0"])
        shape = tuple(int(x) for x in z["shape"])
        self.grid = np.unpackbits(z["bits"])[: shape[0] * shape[1]].reshape(shape).astype(bool)
        self.shape = shape

    def land_within(self, lat, lon, radius_m):
        np = self.np
        r_lat = radius_m / 111320.0
        r_lon = radius_m / (111320.0 * max(math.cos(math.radians(lat)), 0.05))
        i0 = int((lat - r_lat - self.lat0) / self.step)
        i1 = int((lat + r_lat - self.lat0) / self.step)
        j0 = int((lon - r_lon - self.lon0) / self.step)
        j1 = int((lon + r_lon - self.lon0) / self.step)
        if i1 < 0 or i0 >= self.shape[0]:
            return None
        i0, i1 = max(i0, 0), min(i1, self.shape[0] - 1)
        j0, j1 = max(j0, 0), min(j1, self.shape[1] - 1)
        if j1 < j0 or i1 < i0:
            return None
        return bool(self.grid[i0:i1 + 1, j0:j1 + 1].any())


def at_sea(world, em, stats, landmask_path, log):
    try:
        lm = LandMask(landmask_path)
    except (OSError, ImportError, KeyError, ValueError) as e:
        stats["at_sea_check"] = f"not run ({type(e).__name__}: {str(e)[:80]})"
        log(f"at-sea check not run: {e}")
        return
    per_src = defaultdict(list)
    for f in world.feats:
        if f.lit:
            continue
        r = max(f.unc, 3000.0)
        res = lm.land_within(f.lat, f.lon, r)
        if res is False:
            for s in (sorted(f.srcs) or ["(no source)"]):
                per_src[s].append(f)
    stats["at_sea_check"] = "run"
    stats["features_at_sea"] = len({f.sf for fl in per_src.values() for f in fl})
    for s, fl in per_src.items():
        if len(fl) <= 30:
            for f in fl:
                em.emit("linkage_at_sea", "info", "sampling_feature", f.sf,
                        f"'{f.label}' at ({f.lat:.5f}, {f.lon:.5f}): no land within {max(f.unc, 3000.0) / 1000:.0f} km on the 0.01 deg land mask "
                        f"(subsea permafrost, a lake core or a coordinate error)", f=f, check="marine or subsea sample, or a wrong position?")
        else:
            em.emit("linkage_at_sea", "info", "source", s,
                    f"{len(fl)} sampling features of this source lie at sea on the 0.01 deg land mask (first: '{fl[0].label}'); subsea permafrost or marine "
                    f"cores are expected, the scope check classifies them", f=fl[0], check="scope: marine / subsea, or coordinates wrong?")


# =================================================================================================================
# duplicates inside a source
# =================================================================================================================
def duplicates_in_source(con, world, em, stats):
    feats = world.feats
    groups = defaultdict(list)
    for f in feats:
        if f.lit or not f.name_keys:
            continue
        lk = f.name_keys[0][2]
        if lk.generic_shape or len(lk.exact) < 3:
            continue
        groups[lk.exact].append(f)
    for key, fl in groups.items():
        if len(fl) < 2 or len(fl) > 60:
            continue
        for a in range(len(fl)):
            for b in range(a + 1, len(fl)):
                A, B = fl[a], fl[b]
                shared = A.srcs & B.srcs
                if not shared:
                    continue
                d = L.haversine_m(A.lat, A.lon, B.lat, B.lon)
                if d <= max(A.unc + B.unc, 100.0):
                    s = sorted(shared)[0]
                    for f, o in ((A, B), (B, A)):
                        em.emit("linkage_duplicate_feature_in_source", "warning", "sampling_feature", f.sf,
                                f"'{f.label}' exists twice in {s} within {d:.0f} m (combined uncertainty {A.unc + B.unc:.0f} m): the same event split in two "
                                f"sampling features (coordinates rounded differently?) [other: {o.sf}]", f=f, other=o, dist=d,
                                check="same event listed twice, or two real features with one label?")
                    stats["duplicate_features_in_source"] += 1
    # samples with the same label and depth inside one feature
    q = """SELECT s.sf_id, s.label, p.top, p.bottom, p.value, p.unit, COUNT(*), MIN(s.sample_id), MAX(s.sample_id)
           FROM sample s LEFT JOIN position p ON p.sample_id = s.sample_id AND p.axis = 'depth_below_surface'
           WHERE s.label IS NOT NULL GROUP BY s.sf_id, s.label, p.top, p.bottom, p.value, p.unit HAVING COUNT(*) > 1"""
    for sf, label, top, bot, val, unit, n, s1, s2 in con.execute(q):
        i = world.by_sf.get(sf)
        if i is None:
            continue
        f = feats[i]
        dep = f"{top}-{bot} {unit}" if top is not None else (f"{val} {unit}" if val is not None else "no depth")
        em.emit("linkage_duplicate_sample_rows", "warning", "sample", s1,
                f"{n} samples of sampling feature '{f.label}' share the label '{label}' and the depth {dep} (e.g. {s1}, {s2})", f=f,
                check="repeated rows of one sample, or two samples with one label?")
        stats["duplicate_sample_groups"] += 1
    q = """SELECT source_id, variable_code, COUNT(*), SUM(c - 1) FROM (
             SELECT sample_id, variable_code, statistic, value_as_given, COALESCE(unit_as_given, '') u, source_id, COUNT(*) c FROM measurement
             WHERE sample_id IS NOT NULL GROUP BY 1, 2, 3, 4, 5, 6 HAVING COUNT(*) > 1) GROUP BY source_id, variable_code"""
    for src, var, n_samples, extra in con.execute(q):
        em.emit("linkage_duplicate_measurement_rows", "info", "source", src,
                f"{n_samples} sample(s) carry the same {var} value more than once in this source ({extra} repeated rows): two columns mapped to one "
                f"variable, or a repeated row", check="column mapping of the adapter, or the source table")
        stats["duplicate_measurement_groups"] += 1


# =================================================================================================================
# sample labels, depth units, hole depth, elevation
# =================================================================================================================
def sample_label_typos(world, results, em, stats):
    feats = world.feats
    for p in results.values():
        if p.rank < 1 or p.lit:
            continue
        SA, SB = world.samples_cache.get(p.i) or [], world.samples_cache.get(p.j) or []
        if not SA or not SB:
            continue
        byA, byB = {s.sid: s for s in SA}, {s.sid: s for s in SB}
        for e in SC.sample_pairs(world, p, SA, SB):
            if e["how"] not in ("depth", "elev") or not e["agree"] or e["differ"]:
                continue
            if e["label_tier"] is not None and not e["label_tier"].startswith("4"):
                continue                                     # the labels agree (tiers 0-3, 5): nothing to flag
            sa, sb = byA[e["a"]], byB[e["b"]]
            if sa.keys is None or sb.keys is None or sa.keys.generic_shape or sb.keys.generic_shape:
                continue
            ea, eb = sa.keys.exact, sb.keys.exact
            if min(len(ea), len(eb)) >= 4 and L.osa_distance(ea, eb, 2) <= 2:
                em.emit("linkage_sample_label_typo", "info", "sample", sa.sid,
                        f"sample labels '{sa.label}' and '{sb.label}' differ only slightly but the depth and {'+'.join(sorted(v for v, _ in e['agree']))} agree "
                        f"(other sample {sb.sid}, features '{feats[p.i].label}' / '{feats[p.j].label}')", f=feats[p.i],
                        check="one label has a typo? nothing was changed")
                stats["sample_label_typos"] += 1


def depth_unit_errors(con, world, results, em, stats):
    feats = world.feats
    # ---- twins: the profile agrees with its twin only after a factor ---------------------------------------------------------
    for p in results.values():
        if not p.unit_factor or p.lit:
            continue
        # a factor of 10 / 100 / 1000 between two depth lists is only a unit error when the pair is the same thing on other grounds
        if not (p.rank >= 2 or ("label" in p.channels and "location" in p.channels) or p.hard):
            continue
        A, B = feats[p.i], feats[p.j]
        f = p.unit_factor
        txt = (f"depth profile of '{B.label}' ({'; '.join(sorted(B.srcs)[:2])}) is {1 / f:g} times that of its twin '{A.label}' "
               f"({'; '.join(sorted(A.srcs)[:2])}) at the same samples: a cm / m unit error in one of the sources?")
        for ft, o in ((A, B), (B, A)):
            em.emit("linkage_depth_unit_error", "warning", "sampling_feature", ft.sf, txt + f" [other: {o.sf}]", f=ft, other=o, dist=p.d,
                    check="compare the depth column header and unit with the twin; nothing was changed")
        stats["depth_unit_twin_pairs"] += 1
    # ---- peers: a profile about 100x (10x, 1000x) the deepest sample of its source's other features of the same kind ----------
    rng = {}
    for sf, lo, hi, n in con.execute(
            "SELECT s.sf_id, MIN(CASE p.unit WHEN 'm' THEN COALESCE(p.top, p.value, p.bottom) WHEN 'cm' THEN COALESCE(p.top, p.value, p.bottom) * 0.01 "
            "WHEN 'mm' THEN COALESCE(p.top, p.value, p.bottom) * 0.001 END), "
            "MAX(CASE p.unit WHEN 'm' THEN COALESCE(p.bottom, p.value, p.top) WHEN 'cm' THEN COALESCE(p.bottom, p.value, p.top) * 0.01 "
            "WHEN 'mm' THEN COALESCE(p.bottom, p.value, p.top) * 0.001 END), COUNT(*) "
            "FROM position p JOIN sample s ON s.sample_id = p.sample_id WHERE p.axis = 'depth_below_surface' AND p.sample_id IS NOT NULL GROUP BY s.sf_id"):
        if hi is not None:
            rng[sf] = (lo, hi, n)
    world.depth_range = rng
    groups = defaultdict(list)
    for f in feats:
        r = rng.get(f.sf)
        if r is None or len(f.srcs) != 1 or f.lit:
            continue
        groups[(next(iter(f.srcs)), SC.TYPE_GROUP.get(f.typ, "other"))].append((f, r[1]))
    for (src, tg), lst in groups.items():
        if len(lst) < 8:
            continue
        med = statistics.median(h for _, h in lst)
        if med <= 0:
            continue
        for f, h in lst:
            ratio = h / med
            if ratio <= 0:
                continue
            for k, name in ((100.0, "100"), (1000.0, "1000")):                              # a factor 10 is within the natural spread of depths
                if abs(math.log10(ratio) - math.log10(k)) <= 0.15 and h >= 5.0:
                    em.emit("linkage_depth_unit_error", "warning", "sampling_feature", f.sf,
                            f"deepest sample of '{f.label}' is {h:.4g} m, {ratio:.0f} times the median of the {len(lst)} {tg} features of {src} "
                            f"({med:.3g} m): about {name}x, a cm / m (mm / m) unit error?", f=f,
                            check="depth column and unit of this profile against the source's other profiles; nothing was changed")
                    stats["depth_unit_peer_outliers"] += 1
                    break


def hole_length_and_elevation(con, world, results, em, stats):
    feats = world.feats
    rng = getattr(world, "depth_range", {})
    for f in feats:
        r = rng.get(f.sf)
        if f.total_len and f.total_len > 0 and r and r[1] > f.total_len * 1.05 + 0.1:
            em.emit("linkage_depth_beyond_hole_length", "warning", "sampling_feature", f.sf,
                    f"'{f.label}' has a stated length of {f.total_len:g} m but a sample at {r[1]:.4g} m", f=f,
                    check="hole length or sample depth wrong (or a different depth zero)?")
            stats["depth_beyond_hole_length"] += 1
        if f.elev is not None and not (-300.0 <= f.elev <= 6500.0):
            em.emit("linkage_elevation_implausible", "warning", "sampling_feature", f.sf,
                    f"'{f.label}' has a surface elevation of {f.elev:g} m", f=f, check="elevation unit (ft?) or sign")
            stats["elevation_implausible"] += 1
    for p in results.values():
        if p.lit or p.rank < 1 or p.bits.get("elevation", 0) >= 0:
            continue
        A, B = feats[p.i], feats[p.j]
        for f, o in ((A, B), (B, A)):
            em.emit("linkage_elevation_conflict", "warning", "sampling_feature", f.sf,
                    f"'{f.label}' ({f.elev:g} m) and '{o.label}' ({o.elev:g} m) look like the same feature but their surface elevations differ by "
                    f"{abs(f.elev - o.elev):.0f} m [other: {o.sf}]", f=f, other=o, dist=p.d, check="elevation datum, unit or typo")
        stats["elevation_conflict_pairs"] += 1


# =================================================================================================================
def run(con, world, results, opts, landmask=None, log=print):
    em = Emitter(world)
    stats = Counter()
    errors = []
    for name, fn in (("label reuse", lambda: label_reuse(world, em, stats)),
                     ("coordinate conflicts", lambda: coordinate_conflicts(world, results, em, stats)),
                     ("source positions of one feature", lambda: occurrence_coordinates(con, world, em, stats)),
                     ("country / source checks", lambda: country_and_source_checks(world, em, stats)),
                     ("duplicates in source", lambda: duplicates_in_source(con, world, em, stats)),
                     ("sample label typos", lambda: sample_label_typos(world, results, em, stats)),
                     ("depth unit errors", lambda: depth_unit_errors(con, world, results, em, stats)),
                     ("hole length / elevation", lambda: hole_length_and_elevation(con, world, results, em, stats))):
        before = len(em.issues)
        try:
            fn()
        except Exception as e:                     # a failing detector must not hide the others, and must not pass silently
            import traceback
            errors.append(f"detector '{name}' failed: {type(e).__name__}: {e} ({traceback.format_exc().splitlines()[-3].strip()})")
            log(errors[-1])
        log(f"detector {name}: +{len(em.issues) - before} issues")
    if landmask:
        at_sea(world, em, stats, landmask, log)
    by_rule = dict(sorted(em.count.items()))
    dstats = {"errors": errors, "hits_by_rule": by_rule, "issue_rows": len(em.issues), "rows_not_written_over_cap": {k: v - MAX_ROWS_PER_RULE for k, v in by_rule.items() if v > MAX_ROWS_PER_RULE},
              "systematic_offsets": em.extra.get("systematic_offsets", []),
              "details": dict(sorted(stats.items(), key=lambda kv: kv[0]))}
    return em.issues, em.rows, dstats
