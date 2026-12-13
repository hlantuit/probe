"""Validate record bundles before loading, and the database after loading.

Three layers:
  1. structure    - JSON Schema generated from the DDL (types, enums, required)
  2. integrity    - unique IDs, references resolvable within bundle + database
  3. semantics    - permafrost-specific plausibility rules (listed in RULES)

Severity: 'error' blocks loading (the bundle is wrong as an encoding);
'warning' is loaded and written to qc_issue (the SOURCE may be wrong - we keep
the value as given and flag it); 'info' is recorded only.
"""
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

import jsonschema

from . import parse
from .jsonschema_gen import BUNDLE_TABLES, OUT as SCHEMA_PATH

PK = {
    "source": "source_id", "person": "person_id", "organization": "org_id",
    "campaign": "campaign_id", "method": "method_id", "site": "site_id",
    "sampling_feature": "sf_id", "interval": "interval_id", "sample": "sample_id",
    "identity_assertion": "assertion_id", "occurrence": "occurrence_id",
    "position": "position_id", "aggregate": "aggregate_id", "measurement": "measurement_id",
    "assemblage": "assemblage_id", "series": "series_id", "external_record": "external_id",
    "age_assignment": "age_id", "qc_issue": "issue_id",
}
# (table, column) -> referenced table
FK = {
    ("source", "parent_source_id"): "source", ("source", "supplement_to_source_id"): "source",
    ("source_citation", "citing_source_id"): "source", ("source_citation", "cited_source_id"): "source",
    ("method", "source_id"): "source",
    ("sampling_feature", "site_id"): "site", ("sampling_feature", "parent_sf_id"): "sampling_feature",
    ("sampling_feature", "campaign_id"): "campaign",
    ("interval", "sf_id"): "sampling_feature", ("interval", "parent_interval_id"): "interval",
    ("interval", "source_id"): "source",
    ("sample", "sf_id"): "sampling_feature", ("sample", "interval_id"): "interval",
    ("sample", "parent_sample_id"): "sample", ("sample", "preparation_method_id"): "method",
    ("sample", "collector_person_id"): "person",
    ("occurrence", "source_id"): "source", ("occurrence", "match_assertion_id"): "identity_assertion",
    ("position", "sample_id"): "sample", ("position", "interval_id"): "interval",
    ("position", "source_id"): "source", ("position", "occurrence_id"): "occurrence",
    ("aggregate", "site_id"): "site", ("aggregate", "sf_id"): "sampling_feature",
    ("aggregate", "interval_id"): "interval", ("aggregate", "source_id"): "source",
    ("aggregate_member", "aggregate_id"): "aggregate", ("aggregate_member", "sample_id"): "sample",
    ("measurement", "sample_id"): "sample", ("measurement", "interval_id"): "interval",
    ("measurement", "sf_id"): "sampling_feature", ("measurement", "aggregate_id"): "aggregate",
    ("measurement", "method_id"): "method", ("measurement", "lab_org_id"): "organization",
    ("measurement", "source_id"): "source", ("measurement", "occurrence_id"): "occurrence",
    ("assemblage", "sample_id"): "sample", ("assemblage", "source_id"): "source",
    ("assemblage", "method_id"): "method", ("taxon_count", "assemblage_id"): "assemblage",
    ("series", "sample_id"): "sample", ("series", "source_id"): "source", ("series", "method_id"): "method",
    ("series_point", "series_id"): "series",
    ("external_record", "sample_id"): "sample", ("external_record", "sf_id"): "sampling_feature",
    ("external_record", "source_id"): "source",
    ("age_assignment", "sample_id"): "sample", ("age_assignment", "interval_id"): "interval",
    ("age_assignment", "based_on_measurement_id"): "measurement", ("age_assignment", "source_id"): "source",
    ("age_assignment", "aggregate_id"): "aggregate",
    ("agent_role", "person_id"): "person", ("agent_role", "org_id"): "organization",
}
ENTITY_TABLE = {"site": "site", "sampling_feature": "sampling_feature", "interval": "interval",
                "sample": "sample", "aggregate": "aggregate", "measurement": "measurement",
                "occurrence": "occurrence"}
# columns that must hold a vocabulary code: column -> vocab slot
VOCAB_COLS = {
    "material_type_code": "material_type", "host_material_code": "material_type",
    "ice_form_code": "ice_form", "ice_genesis_code": "ice_genesis", "ice_timing_code": "ice_timing",
    "deposit_genesis_code": "deposit_genesis",
    "cryostructure_code": "cryostructure",
    "sf_type_code": "sampling_feature_type", "device_code": "sampling_device",
    "collection_device_code": "sampling_device", "location_accuracy_code": "location_accuracy",
    "licence_code": "licence", "variable_code": "variable", "texture_code": "sediment_texture",
    "strat_unit_code": "stratigraphic_unit", "method_code": "method",
    "permafrost_zone_code": "permafrost_zone",
}
# ArcSurf deposit_genesis.csv marks these as "A map code; not meant for describing samples."
MAP_ONLY_DEPOSIT_CODES = {"H", "U"}
DEPTH_AXES = {"depth_below_surface", "depth_below_core_top", "distance_along_transect",
              "distance_from_wedge_centre", "sequence_index"}
HEIGHT_AXES = {"elevation_asl", "height_above_base"}

RULES = {
    "schema": "JSON Schema (structure, enums, required fields)",
    "duplicate_id": "primary keys unique within bundle and database",
    "dangling_ref": "foreign keys resolvable in bundle or database",
    "subject_count": "measurement/position subject: exactly one of its subject columns",
    "position_order": "depth-like axes top<=bottom; height-like axes top>=bottom",
    "interval_membership": "a sample assigned to an interval lies inside it on a shared axis",
    "location_precision": "stated location uncertainty is not smaller than the decimals given allow "
                          "(decimals that are a converted deg-min value count as minute precision)",
    "frame_consistency": "a sample with depth AND elevation agrees with the feature's surface elevation",
    "censoring_consistency": "'<x'/'>x' strings carry censoring and a detection limit, no value_num",
    "isotope_range": "d18O in [-60,+10], dD in [-480,+60] permil (catches swapped columns)",
    "dexcess_consistency": "|dD - 8*d18O - d| <= 0.5 permil for the same subject",
    "aggregate_reproduction": "an aggregate with all members linked is recomputed from them",
    "vocab_code": "codes exist in vocab_term (provisional or nomenclature/)",
    "ice_genesis_basis": "an ice_genesis_code states its basis (stated_by_source / inferred_by_compiler)",
    "deposit_genesis_basis": "a deposit_genesis_code states its basis (stated_by_source / inferred_by_compiler)",
    "deposit_genesis_map_only": "H (water body) and U (no source) are ArcSurf map codes, never a sample's deposit genesis",
    "sample_tree": "parent links acyclic; child on same sampling feature as parent",
    "identity_ref": "identity assertions point at existing entities",
    "identity_location_conflict": "entities asserted same_as lie within their stated uncertainty",
}

_SCHEMA = None


def _schema():
    global _SCHEMA
    if _SCHEMA is None:
        _SCHEMA = json.loads(Path(SCHEMA_PATH).read_text(encoding="utf-8"))
    return _SCHEMA


def _issue(sev, rule, kind, eid, msg):
    return {"severity": sev, "rule": rule, "entity_kind": kind, "entity_id": eid, "message": msg}


def _decimals(s):
    s = str(s)
    return len(s.split(".")[1]) if "." in s else 0


def validate_bundle(b, known_ids=None, vocab=None):
    """Return a list of issues. known_ids: {table: set(ids)} already in the DB.
    vocab: {slot: set(codes)}; None disables the vocab rule."""
    known_ids = known_ids or {}
    issues = []

    # 1. structure
    v = jsonschema.Draft202012Validator(_schema())
    for e in sorted(v.iter_errors(b), key=lambda e: list(e.path)):
        loc = "/".join(str(p) for p in e.path)
        issues.append(_issue("error", "schema", "bundle", b.get("bundle_id"), f"{loc}: {e.message[:300]}"))
    if any(i["severity"] == "error" for i in issues):
        return issues  # later rules assume a well-formed bundle

    # 2. integrity
    ids = {t: set(known_ids.get(t, set())) for t in PK}
    for t, pk in PK.items():
        seen = set()
        for row in b.get(t, []):
            k = row[pk]
            if k in seen or k in known_ids.get(t, set()):
                issues.append(_issue("error", "duplicate_id", t, k, "duplicate primary key"))
            seen.add(k)
            ids[t].add(k)
    for (t, col), target in FK.items():
        for row in b.get(t, []):
            val = row.get(col)
            if val is not None and val not in ids.get(target, set()):
                issues.append(_issue("error", "dangling_ref", t, row.get(PK.get(t, col), "?"),
                                     f"{col}={val!r} not found in {target}"))

    by = {t: {r[PK[t]]: r for r in b.get(t, [])} for t in PK}

    # 3. semantics -------------------------------------------------------
    # a genesis (of ice or of the deposit) is an interpretation: it must say whose
    # (decisions of the authors 2026-10-06 ice form/genesis apart; 2026-10-08 deposit_genesis with ArcSurf codes)
    for t in ("sample", "interval", "aggregate"):
        for r in b.get(t, []):
            for g in ("ice_genesis", "deposit_genesis"):
                if r.get(f"{g}_code") and not r.get(f"{g}_basis"):
                    issues.append(_issue("error", f"{g}_basis", t, r[PK[t]],
                                         f"{g}_code {r[f'{g}_code']!r} without {g}_basis"))
                if r.get(f"{g}_basis") and not r.get(f"{g}_code"):
                    issues.append(_issue("warning", f"{g}_basis", t, r[PK[t]],
                                         f"{g}_basis given without a {g}_code"))
            if r.get("deposit_genesis_code") in MAP_ONLY_DEPOSIT_CODES:
                issues.append(_issue("error", "deposit_genesis_map_only", t, r[PK[t]],
                                     f"deposit_genesis_code {r['deposit_genesis_code']!r} is a map-only ArcSurf code"))

    # location precision
    for t in ("site", "sampling_feature"):
        for r in b.get(t, []):
            cg = r.get("coords_as_given")
            if not cg or r.get("location_uncertainty_m") is None or r.get("lat") is None:
                continue
            parts = cg.replace(",", " ").split()
            if len(parts) == 2 and all(parse._PLAIN.match(p) for p in parts):
                implied = parse.precision_uncertainty_m(parts[0], parts[1], r["lat"])
                dms = parse.dms_minute_cell_m(parts[0], parts[1], r["lat"])
                if dms is not None and dms > implied:
                    implied = dms
                if r["location_uncertainty_m"] + 1e-6 < implied:
                    issues.append(_issue("warning", "location_precision", t, r[PK[t]],
                        f"stated uncertainty {r['location_uncertainty_m']} m < {implied} m implied by "
                        f"the decimals in '{cg}'"))

    # positions
    pos_by_entity = defaultdict(list)
    for r in b.get("position", []):
        if r.get("top") is not None and r.get("bottom") is not None:
            if r["axis"] in DEPTH_AXES and r["top"] > r["bottom"]:
                issues.append(_issue("error", "position_order", "position", r["position_id"],
                    f"{r['axis']}: top {r['top']} > bottom {r['bottom']} (is this a height?)"))
            if r["axis"] in HEIGHT_AXES and r["top"] < r["bottom"]:
                issues.append(_issue("error", "position_order", "position", r["position_id"],
                    f"{r['axis']}: top {r['top']} < bottom {r['bottom']} (is this a depth?)"))
        key = ("sample", r["sample_id"]) if r.get("sample_id") else ("interval", r["interval_id"])
        pos_by_entity[key].append(r)

    def span(rows, axis):
        for p in rows:
            if p["axis"] == axis:
                lo = p.get("top") if p.get("top") is not None else p.get("value")
                hi = p.get("bottom") if p.get("bottom") is not None else p.get("value")
                return lo, hi
        return None

    for s in b.get("sample", []):
        iid = s.get("interval_id")
        if not iid:
            continue
        for p in pos_by_entity.get(("sample", s["sample_id"]), []):
            sp = span(pos_by_entity.get(("interval", iid), []), p["axis"])
            if not sp or None in sp:
                continue
            lo, hi = min(sp), max(sp)
            vals = [x for x in (p.get("value"), p.get("top"), p.get("bottom")) if x is not None]
            if any(x < lo - 1e-9 or x > hi + 1e-9 for x in vals):
                issues.append(_issue("error", "interval_membership", "sample", s["sample_id"],
                    f"position {vals} on {p['axis']} outside interval {iid} [{lo}, {hi}]"))

    # frame consistency: depth + elevation = surface elevation of the feature
    for s_ in b.get("sample", []):
        f = by["sampling_feature"].get(s_["sf_id"])
        if not f or f.get("surface_elevation_m") is None:
            continue
        ps = {p["axis"]: p for p in pos_by_entity.get(("sample", s_["sample_id"]), [])}
        if "depth_below_surface" in ps and "elevation_asl" in ps:
            d, e = ps["depth_below_surface"].get("value"), ps["elevation_asl"].get("value")
            if d is not None and e is not None:
                tol = (f.get("surface_elevation_uncert_m") or 0) + 0.05
                if abs(e + d - f["surface_elevation_m"]) > tol:
                    issues.append(_issue("warning", "frame_consistency", "sample", s_["sample_id"],
                        f"elevation {e} + depth {d} = {e + d:.2f} != surface {f['surface_elevation_m']} m"))

    # measurements
    iso = defaultdict(dict)
    for m in b.get("measurement", []):
        subj = [m.get(c) for c in ("sample_id", "interval_id", "sf_id", "aggregate_id")]
        g = str(m.get("value_as_given", "")).strip()
        if g[:1] in "<>" and m.get("censoring") in (None, "none"):
            issues.append(_issue("error", "censoring_consistency", "measurement", m["measurement_id"],
                                 f"value_as_given {g!r} but censoring is 'none'"))
        if m.get("censoring") in ("lt", "le", "gt", "ge") and m.get("value_num") is not None:
            issues.append(_issue("error", "censoring_consistency", "measurement", m["measurement_id"],
                                 "censored value must not carry value_num"))
        x = m.get("value_num")
        if x is not None and m.get("statistic", "value") in ("value", "mean", "median", "min", "max"):
            if m["variable_code"] == "d18O_water" and not (-60 <= x <= 10):
                issues.append(_issue("warning", "isotope_range", "measurement", m["measurement_id"],
                                     f"d18O {x} outside [-60, 10] permil"))
            if m["variable_code"] == "dD_water" and not (-480 <= x <= 60):
                issues.append(_issue("warning", "isotope_range", "measurement", m["measurement_id"],
                                     f"dD {x} outside [-480, 60] permil"))
        if x is not None and m.get("statistic", "value") == "value" and m["variable_code"] in (
                "d18O_water", "dD_water", "d_excess"):
            iso[tuple(subj)][m["variable_code"]] = (x, m["measurement_id"])
    for subj, d in iso.items():
        if len(d) == 3:
            o, dd, dx = d["d18O_water"][0], d["dD_water"][0], d["d_excess"][0]
            calc = dd - 8 * o
            if abs(calc - dx) > 0.5:
                swapped = o - 8 * dd
                hint = " ; swapping d18O and dD reproduces d" if abs(swapped - dx) <= 0.5 else ""
                issues.append(_issue("warning", "dexcess_consistency", "measurement", d["d_excess"][1],
                    f"dD-8*d18O = {calc:.2f} but d given = {dx}{hint}"))

    # aggregate reproduction
    members = defaultdict(list)
    for am in b.get("aggregate_member", []):
        members[am["aggregate_id"]].append(am["sample_id"])
    vals_by_sample_var = defaultdict(dict)
    dec_by_var = defaultdict(lambda: 99)
    for m in b.get("measurement", []):
        if m.get("sample_id") and m.get("statistic", "value") == "value" and m.get("value_num") is not None:
            vals_by_sample_var[m["variable_code"]][m["sample_id"]] = m["value_num"]
            dec_by_var[m["variable_code"]] = min(dec_by_var[m["variable_code"]], _decimals(m["value_as_given"]))
    for a in b.get("aggregate", []):
        if a["member_link_status"] != "all_members_linked":
            continue
        mem = members.get(a["aggregate_id"], [])
        if a.get("n_as_given") is not None and len(mem) != a["n_as_given"]:
            issues.append(_issue("warning", "aggregate_reproduction", "aggregate", a["aggregate_id"],
                                 f"n_as_given {a['n_as_given']} but {len(mem)} members linked"))
        for m in b.get("measurement", []):
            if m.get("aggregate_id") != a["aggregate_id"] or m.get("value_num") is None:
                continue
            xs = [vals_by_sample_var[m["variable_code"]].get(s) for s in mem]
            xs = [x for x in xs if x is not None]
            if len(xs) < 2:
                continue
            f = {"mean": statistics.mean, "min": min, "max": max, "sd": statistics.stdev,
                 "median": statistics.median}.get(m["statistic"])
            if not f:
                continue
            got = f(xs)
            # rounding of the published statistic + rounding of the member values as given
            tol = 0.5 * 10 ** (-_decimals(m["value_as_given"])) + 0.5 * 10 ** (-dec_by_var[m["variable_code"]]) + 1e-9
            sev = "info" if abs(got - m["value_num"]) <= tol else "warning"
            issues.append(_issue(sev, "aggregate_reproduction", "measurement", m["measurement_id"],
                f"{m['statistic']}({m['variable_code']}) over {len(xs)} linked members = {got:.4f}; "
                f"source {m['value_as_given']} -> {'REPRODUCED' if sev == 'info' else 'NOT reproduced'}"))

    # vocab
    if vocab is not None:
        for t in BUNDLE_TABLES:
            for r in b.get(t, []):
                for col, slot in VOCAB_COLS.items():
                    c = r.get(col)
                    if c is not None and c not in vocab.get(slot, set()):
                        issues.append(_issue("warning", "vocab_code", t, r.get(PK.get(t, ""), "?"),
                                             f"{col}={c!r} not in vocab:{slot}"))

    # sample tree
    parent = {s["sample_id"]: s.get("parent_sample_id") for s in b.get("sample", [])}
    for sid in parent:
        seen, cur = set(), sid
        while cur in parent and parent[cur]:
            if cur in seen:
                issues.append(_issue("error", "sample_tree", "sample", sid, "cycle in parent links"))
                break
            seen.add(cur)
            cur = parent[cur]
    for s in b.get("sample", []):
        p = by["sample"].get(s.get("parent_sample_id"))
        if p and p["sf_id"] != s["sf_id"]:
            issues.append(_issue("warning", "sample_tree", "sample", s["sample_id"],
                                 "child sample on a different sampling feature than its parent"))

    # identity assertions
    for a in b.get("identity_assertion", []):
        t = ENTITY_TABLE.get(a["entity_kind"])
        for side in ("a_id", "b_id"):
            if t and a[side] not in ids.get(t, set()):
                issues.append(_issue("error", "identity_ref", "identity_assertion", a["assertion_id"],
                                     f"{side}={a[side]!r} not found in {t}"))
        if a["relation"] == "same_as" and a["entity_kind"] in ("site", "sampling_feature"):
            ra, rb = by[a["entity_kind"]].get(a["a_id"]), by[a["entity_kind"]].get(a["b_id"])
            if ra and rb and None not in (ra.get("lat"), rb.get("lat")):
                d = parse.haversine_m(ra["lat"], ra["lon"], rb["lat"], rb["lon"])
                tol = (ra.get("location_uncertainty_m") or 0) + (rb.get("location_uncertainty_m") or 0)
                if d > tol:
                    issues.append(_issue("warning", "identity_location_conflict", "identity_assertion",
                        a["assertion_id"], f"asserted same_as but {d:.0f} m apart (> {tol:.0f} m combined uncertainty)"))
    return issues


def summarize(issues):
    c = defaultdict(int)
    for i in issues:
        c[(i["severity"], i["rule"])] += 1
    return dict(sorted(c.items()))
