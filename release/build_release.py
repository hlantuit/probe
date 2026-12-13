"""Build the PROBE release from db/psdb.gpkg (authors' request 2026-10-27: an analysis-ready layer next to the provenance layer, and a
machine-readable data dictionary).

  probe.gpkg  the provenance layer: the database itself (GeoPackage), withheld values emptied
  analysis/   the analysis-ready layer, CSV + Parquet:
              samples          one row per in-scope sample: place, location uncertainty, depth and its zero, material, ice description,
                               permafrost evidence, physical entity, sources
              <family>         one long table per variable family (organic_carbon, cryostratigraphy, ...): canonical units only,
                               values flagged questionable or bad left out, derived values marked, censored values with their bound
              summary_statistics  sd, se, min, max and range rows that sources print beside (or instead of) sample values
              samples_wide     one row per sample, one column per frequent single-quantity variable (the sample's value, else its mean),
                               for machine learning; flags and provenance stay in the long tables
              sources          citation, DOI, licence and counts per source
  core/       every base table of the database (the provenance layer) as CSV + Parquet, with the linkage (identity_assertion,
              physical_entity), aggregates, alternate identifiers, the citations of compilations and the scope of every sample
  dictionary/ datapackage.json (Frictionless) for analysis/ and core/, with a description for every field (from the comments of
              schema/ddl/schema.sql), variables.csv (code, label, definition, canonical unit, family, source of the definition,
              counts) and vocabulary.csv (every coded term)
  loader/     the Python loader (release/probe_loader/probe.py)
  README.md, CITATION.cff, LICENSE.md, summary.json (the numbers the README and the paper quote, the build date and a checksum)

In scope = the scope check's decision (hpc/out/scope_*.csv): the source is permafrost or active layer, its sampling feature and the
sample are not taken out, and the site is not outside the Obu et al. (2019) extent (the rule of the counts). Run on Albedo after a rebuild (psdb env):
  $PY release/build_release.py [--db db/psdb.gpkg] [--out $DATA/release/probe_<date>] [--min-wide 1000] [--no-gpkg]

Critique of 2026-11-04 (two independent reviews of probe_20261029, critique_2026-11-04/): censored values exported with their
bound; summary statistics in their own table; the column as given, the analyte and grain-size class bounds on every value; the wide
table from single-quantity variables only; radiocarbon errors joined to their ages; depth zero, elevation and heights of exposures;
a per-sample permafrost evidence tier; the physical entity of each sample; country from coordinates where the source gives none;
qc notes; the linkage, aggregate and citation tables, the scope of every sample, the GeoPackage, loader, README and checksum.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hpc"))
UNIT_M = {"m": 1.0, "cm": 0.01, "mm": 0.001}
BASE = ["source", "site", "sampling_feature", "interval", "sample", "position", "measurement", "age_assignment", "occurrence",
        "method", "vocab_term", "qc_issue", "identity_assertion", "physical_entity", "aggregate", "alternate_identifier", "source_citation"]
SAMPLE_COLS = {
    "sample_id": "PROBE identifier of the sample",
    "label": "the sample's label as the source prints it",
    "parent_sample_id": "the sample it was taken from (ice or pore water of a sediment sample), else empty",
    "sample_kind": "field_sample, subsample, split, extract, ...",
    "material_type_code": "material (vocabulary 'material_type'): MAT_SED sediment (< 17 % organic C), MAT_ORG peat / organic soil "
                          "material (>= 17 % organic C), MAT_ICE ground ice, MAT_CORE bulk frozen sample, ...",
    "material_as_given": "the material as the source describes it (for a dated sample: the dated material)",
    "ice_form_code": "form of the ground ice (vocabulary 'ice_form')",
    "ice_genesis_code": "genesis of the ground ice (vocabulary 'ice_genesis'): wedge, segregated, pore, buried, pingo ice ...",
    "ice_genesis_basis": "how the genesis was assigned: stated by the source, or read from the sample's description",
    "cryostructure_code": "cryostructure (vocabulary 'cryostructure', Andersen et al. 2026)",
    "deposit_genesis_code": "genesis of the host deposit (vocabulary 'deposit_genesis'), where the source states it",
    "frozen_state": "frozen, unfrozen, partially_frozen or unknown as the source states it for the sample (PI decision A, 2026-10-27); "
                    "empty when the source says nothing",
    "collection_date": "ISO 8601, at the precision the source gives",
    "sf_id": "PROBE identifier of the sampling feature (core, borehole, exposure, pit)",
    "sf_label": "the feature's label as the source prints it",
    "sf_type_code": "core, borehole, exposure, pit, ... (vocabulary 'sampling_feature_type')",
    "site_id": "PROBE identifier of the site",
    "site_name": "site name",
    "country_code": "ISO 3166-1 alpha-2: as the source states it, else from the coordinates (see country_basis); empty at sea",
    "lat": "latitude, WGS84 decimal degrees (the feature's own point where it has one, else the site's)",
    "lon": "longitude, WGS84 decimal degrees",
    "location_uncertainty_m": "radius within which the true position lies, metres (stated by the source or from the printed precision)",
    "depth_top_m": "top of the sampled interval, metres below the ground surface (or below the sea floor); see depth_zero_ref",
    "depth_bottom_m": "bottom of the sampled interval, metres below the surface",
    "depth_m": "point depth, or the middle of the interval, metres below the surface; empty when the source places the sample by "
               "elevation, height or distance only (see those columns)",
    "depth_inherited": "1 when the depth is the parent sample's",
}
EXTRA_SAMPLE_COLS = {
    "depth_zero_ref": "where depth 0 lies, as the source defines it (ground surface, top of the borehole, top of the mineral soil ...)",
    "depth_shift_m": "metres added to the source's depths to refer them to the ground surface: the thickness of the organic layers of a "
                     "pedon whose source measures from the top of the mineral soil (organic horizons at negative depths); empty when none",
    "elevation_m": "elevation of the sample, metres above sea level, where the source places it so (exposures)",
    "height_above_base_m": "height of the sample above the base of the exposure or section, m",
    "distance_along_transect_m": "distance of the sample along a transect or exposure face, m",
    "source_ids": "every source that reports the sample, separated by '|'",
    "country_basis": "source (the source states the country) or coordinates (Natural Earth 1:10m admin-0 polygons, nearest within 25 km)",
    "permafrost_zone": "permafrost zone of the site (Obu et al., 2019): the zone at the point, else the most extensive zone within the "
                       "site's location radius; empty outside the zones of the map (e.g. at sea). A zone is not evidence that the sample "
                       "was frozen: the isolated zone is mostly unfrozen ground",
    "permafrost_evidence": "what shows that the sample is permafrost: frozen_stated (the source states the sample frozen, it is ice or "
                           "a bulk frozen sample, carries an ice description, or the log interval it was taken from is frozen; this "
                           "includes frozen records from the surface to 1 m depth in holes drilled October-April, which may be seasonal "
                           "frost, kept frozen as the source labels them since all lie in the permafrost zones); "
                           "frozen_in_log (it lies below the first frozen interval of its own borehole log, above any unfrozen interval "
                           "below); zone_only (nothing but a permafrost zone and a permafrost or active-layer source); unfrozen_stated "
                           "(the source states it unfrozen: active layer, talik or thawed)",
    "n_values": "values of the sample in the analysis layer (0: the source describes the sample but gives no released value)",
    "no_permafrost_logged": "why the sample is in the scope although no permafrost was found where it was taken: its borehole or core was "
                            "logged unfrozen, water-bearing or seasonally frozen only, or its source states no permafrost. Such records "
                            "are kept because they lie in the permafrost zones of Obu et al. (2019); empty for every other sample",
    "entity_id": "physical entity (core/physical_entity): samples of different sources that are the same physical sample share it; "
                 "count each entity once",
}
INTERVAL_COLS = {
    "interval_id": "PROBE identifier of the logged interval (links to core/interval)",
    "interval_kind": "cryostratigraphic_unit, lithological_unit, ice_description, core_segment, soil_horizon ...",
    "label": "the interval's label in its source",
    "sf_id": "the sampling feature (borehole, core, pit, exposure face)",
    "sf_label": "its label in the source",
    "sf_type_code": "kind of sampling feature",
    "site_id": "PROBE site",
    "site_name": "site name",
    "country_code": "ISO 3166 country (as the source states it, else from the coordinates)",
    "lat": "latitude, WGS84 (sampling feature, else site)",
    "lon": "longitude, WGS84",
    "location_uncertainty_m": "location uncertainty radius, m",
    "depth_top_m": "top of the interval below the surface, m",
    "depth_bottom_m": "bottom of the interval below the surface, m",
    "depth_m": "mid-depth of the interval, m",
    "frozen_state": "frozen, unfrozen, partially_frozen or unknown, as the log states it",
    "material_type_code": "host material of the interval (vocabulary material_type)",
    "texture_code": "texture (vocabulary sediment_texture)",
    "texture_as_given": "texture as logged (USCS group symbols such as ML, SM in the geotechnical logs)",
    "cryostructure_code": "cryostructure (vocabulary cryostructure)",
    "ice_form_code": "ice form (vocabulary ice_form)",
    "ice_description_scheme": "the scheme of the ice description, e.g. NRC (Pihlainen and Johnston, 1962)",
    "ice_description_as_given": "the ice description as logged, e.g. Vx, Vr-Vs, Nbn",
    "deposit_genesis_code": "deposit genesis (vocabulary deposit_genesis)",
    "source_id": "the source of the log (analysis/sources)",
}
LONG_COLS = {
    "measurement_id": "PROBE identifier of the value (links to core/measurement)",
    "sample_id": "the sample (links to analysis/samples); empty for a value logged on an interval",
    "interval_id": "the logged interval (links to analysis/intervals) for values read from borehole and exposure logs; empty for a "
                   "value measured on a sample",
    "variable_code": "the variable (dictionary/variables.csv)",
    "variable_as_given": "the column or parameter as the source prints it; for variables that hold one quantity per analyte or class "
                         "(element_concentration, grain_size_class_fraction, counts of taxa, compounds) it names the analyte or class",
    "analyte": "the element, size class, taxon or compound of a multi-analyte variable, read from variable_as_given; empty otherwise",
    "class_lower_um": "lower limit of a grain-size class, micrometres, where variable_as_given states it",
    "class_upper_um": "upper limit of a grain-size class, micrometres, where variable_as_given states it",
    "statistic": "value (a measurement of the sample), mean or median (of the sample's replicates); sd, se, min, max and range rows are "
                 "in analysis/summary_statistics",
    "value": "the value in the variable's canonical unit; empty for a censored value (see censoring) or a range",
    "unit": "the canonical unit",
    "censoring": "none; lt / le: below the bound in value_high (a detection limit); gt / ge: above the bound in value_low; "
                 "not_detected (no bound printed); range (value_low to value_high); approx (an approximate value)",
    "value_low": "lower bound of a range, or the bound of a gt / ge value, canonical unit",
    "value_high": "upper bound of a range, or the bound of an lt / le value, canonical unit",
    "detection_limit": "detection limit in the canonical unit: the bound of an lt / le value, or the limit the source prints",
    "uncertainty": "uncertainty as the source gives it (see uncertainty_kind); for radiocarbon ages, the 1-sigma the source prints in "
                   "its own column",
    "uncertainty_kind": "sd_1sigma, 2sigma, analytical_precision, range_halfwidth, se, unknown",
    "is_derived": "1 when PROBE or the source computed the value from other values (see derivation); 0 when measured",
    "derivation": "how a derived value was computed",
    "method": "the method of the value as its source states it (name; reference), where recorded; core/method holds the full "
              "description. Every excess-ice value carries one, 'not stated by the source' where the source does not say",
    "normalisation": "how the value as given became the canonical value (identity, a unit conversion, a relabelling)",
    "qc_flag": "unchecked or corrected (questionable and bad values are not in this layer)",
    "qc_note": "what the checks found or corrected on the value (markers [audit-fix:<rule>]); a note '[audit-fix:consistency]' marks a "
               "value that does not agree with another value of the same sample",
    "source_id": "the source of the value (analysis/sources)",
    "source_locator": "where in the source: table, page, column",
}
# (critique 2026-11-04) statistics that describe a sample's value: the family tables; the others: analysis/summary_statistics
LEVEL = ("value", "mean", "median")
# variables that hold one quantity per element, class, taxon or compound (and any variable whose samples mostly carry several columns)
MULTI_PREFIX = ("element_concentration", "grain_size_class", "major_oxide", "brgdgt", "n_alkane", "pollen", "plant_macrofossil", "testate",
                "diatom", "chironomid", "trace_metal", "taxon")
ELEMENTS = set("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru "
               "Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn "
               "Fr Ra Ac Th Pa U".split())
_EL = re.compile(r"(?<![A-Za-z])([A-Z][a-z]?)(?![a-z])")
_CLASS = re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*(?:-|–|to|…|\.\.)\s*(\d+(?:[.,]\d+)?)\s*(µm|μm|um|mm|phi|φ)")
_CLASS_LT = re.compile(r"(?i)(?:<|less than|below)\s*(\d+(?:[.,]\d+)?)\s*(µm|μm|um|mm)")
_CLASS_GT = re.compile(r"(?i)(?:>|more than|above)\s*(\d+(?:[.,]\d+)?)\s*(µm|μm|um|mm)")


def class_bounds(text):
    """grain-size class limits in micrometres from a column as given ('63-125 µm', 'Size fraction 0.063-0.125 mm', '<2 µm'), or (None, None)"""
    um = lambda x, u: float(x.replace(",", ".")) * (1000.0 if u.lower() == "mm" else 1.0)
    phi = lambda x: 1000.0 * 2 ** -float(x.replace(",", "."))
    m = _CLASS.search(text or "")
    if m:
        a, b, u = m.groups()
        lo, hi = (phi(b), phi(a)) if u.lower() in ("phi", "φ") else (um(a, u), um(b, u))
        return min(lo, hi), max(lo, hi)
    m = _CLASS_LT.search(text or "")
    if m:
        return 0.0, um(*m.groups())
    m = _CLASS_GT.search(text or "")
    if m:
        return um(*m.groups()), None
    return None, None


def analyte_of(var, text):
    """the element of an element variable, else the column as given without its unit and method brackets"""
    t = re.sub(r"\s*\[[^\]]*\]", "", text or "").strip()
    if var.startswith("element_concentration"):
        for m in _EL.finditer(t):
            if m.group(1) in ELEMENTS:
                return m.group(1)
    return t or None


def ddl_comments():
    """column comments of schema/ddl/schema.sql: {(table, column): text}"""
    out, table = {}, None
    for line in (ROOT / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", line)
        if m:
            table = m.group(1)
            continue
        m = re.match(r"\s+(\w+)\s+(TEXT|REAL|INTEGER|BLOB)\b[^-]*(?:--\s*(.*))?$", line)
        if table and m and m.group(3):
            out[(table, m.group(1))] = m.group(3).strip()
    return out


def count_module():
    spec = importlib.util.spec_from_file_location("count_compilation", ROOT / "dashboard" / "count_compilation.py")
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    return cc


def scope_of_samples(c, cc):
    """{sample_id: reason} for every sample: 'in_scope', or why it is out (source scope, sampling feature scope, sample scope, outside
    the permafrost extent); and the in-scope logged intervals"""
    o = ROOT / "hpc" / "out"
    src_scope = {r["source_id"]: r["scope"] for r in csv.DictReader(open(o / "scope_sources.csv", encoding="utf-8"))}
    sf_out = {r["sf_id"]: r["scope"] for r in csv.DictReader(open(o / "scope_sampling_features.csv", encoding="utf-8"))
              if r["scope"] != "permafrost_or_active_layer"}
    smp_out = {r["sample_id"]: f"{r['scope']}: {r['reason']}" for r in csv.DictReader(open(o / "scope_samples.csv", encoding="utf-8"))}
    site_out = cc.read_outside_extent(o / "site_obu_extent.csv", c)
    sf_site = dict(c.execute("SELECT sf_id, site_id FROM sampling_feature"))
    reason = {}
    for smp, sf, src in c.execute("SELECT s.sample_id, s.sf_id, o.source_id FROM sample s JOIN occurrence o ON o.entity_kind = 'sample' "
                                  "AND o.entity_id = s.sample_id"):
        if src_scope.get(src) != "permafrost_or_active_layer":
            r = f"source {src_scope.get(src) or 'not classified'}"
        elif sf in sf_out:
            r = f"sampling feature {sf_out[sf]}"
        elif smp in smp_out:
            r = f"sample {smp_out[smp]}"
        elif sf_site.get(sf) in site_out:
            r = "outside the permafrost extent"
        else:
            r = "in_scope"
        if reason.get(smp) != "in_scope":              # in scope through any one of its sources
            reason[smp] = r
    keep_iv = {iv for iv, sf, src in c.execute("SELECT interval_id, sf_id, source_id FROM interval")
               if src_scope.get(src) == "permafrost_or_active_layer" and sf not in sf_out and sf_site.get(sf) not in site_out}
    return reason, keep_iv


ZONE_NAME = {4: "continuous", 3: "discontinuous", 2: "sporadic", 1: "isolated"}


def site_zones():
    """{site_id: zone name} from hpc/out/site_obu_extent.csv (hpc/obu_extent.py)"""
    out = {}
    for r in csv.DictReader(open(ROOT / "hpc" / "out" / "site_obu_extent.csv", encoding="utf-8")):
        z = int(float(r.get("zone_at_point") or 0)) or int(float(r.get("best_zone_within_tolerance") or 0))
        if z in ZONE_NAME:
            out[r["site_id"]] = ZONE_NAME[z]
    return out


def depths(c, col="sample_id"):
    d = {}
    for smp, v, t, b, u in c.execute(f"SELECT {col}, value, top, bottom, unit FROM position WHERE axis = 'depth_below_surface' "
                                     f"AND {col} IS NOT NULL"):
        f = UNIT_M.get(u)
        if f is None or smp in d:
            continue
        t, b = (t * f if t is not None else None), (b * f if b is not None else None)
        mid = v * f if v is not None else ((t + b) / 2 if t is not None and b is not None else t if t is not None else b)
        d[smp] = (t, b, mid)
    return d


def other_axes(c):
    """{sample_id: {axis: metres}} for samples placed by elevation, height above the base or distance along a transect"""
    out = defaultdict(dict)
    for smp, ax, v, t, b, u in c.execute("SELECT sample_id, axis, value, top, bottom, unit FROM position WHERE sample_id IS NOT NULL AND axis IN "
                                         "('elevation_asl', 'height_above_base', 'distance_along_transect')"):
        f = UNIT_M.get(u)
        x = v if v is not None else ((t + b) / 2 if t is not None and b is not None else t if t is not None else b)
        if f is not None and x is not None and ax not in out[smp]:
            out[smp][ax] = x * f
    return out


MINERAL_ZERO = re.compile(r"(?i)^top of the mineral")


def depth_shifts(c, dep, dep_iv):
    """{sf_id: metres} for features whose source measures depth from the top of the mineral soil (organic horizons at negative depths):
    the thickness of the organic layers above the zero, so that depth + shift is below the ground surface"""
    zero = {sf for sf, z in c.execute("SELECT sf_id, depth_zero_ref FROM sampling_feature") if z and MINERAL_ZERO.search(z)}
    lo = defaultdict(float)
    for smp, sf in c.execute("SELECT sample_id, sf_id FROM sample"):
        if sf in zero and smp in dep and dep[smp][0] is not None:
            lo[sf] = min(lo[sf], dep[smp][0])
    for iv, sf in c.execute("SELECT interval_id, sf_id FROM interval"):
        if sf in zero and iv in dep_iv and dep_iv[iv][0] is not None:
            lo[sf] = min(lo[sf], dep_iv[iv][0])
    return {sf: -x for sf, x in lo.items() if x < 0}


def evidence(c, cc, samples):
    """permafrost_evidence per sample (see EXTRA_SAMPLE_COLS); the frozen-in-log rule is that of the middle tier of the paper
    (dashboard/count_compilation.py prepare_tiers: first frozen interval of the feature's own log, unfrozen ground above it)"""
    cc.prepare_tiers(c)
    pt = dict(c.execute("SELECT sf_id, pt_m FROM temp.t_pt"))
    base = dict(c.execute("SELECT sf_id, base_m FROM temp.t_base"))
    unf = defaultdict(list)
    for sf, t, b in c.execute("SELECT sf_id, top_m, bot_m FROM temp.t_unf"):
        unf[sf].append((t, b if b is not None else t))
    ps = {k: (f, u) for k, f, u in c.execute("SELECT k, frozen, unfrozen FROM temp.t_ps_s")}
    iv_state = dict(c.execute("SELECT interval_id, frozen_state FROM interval WHERE frozen_state IS NOT NULL"))
    smp_iv = dict(c.execute("SELECT sample_id, interval_id FROM sample WHERE interval_id IS NOT NULL"))
    ph = ",".join("?" * len(cc.ICE_ITSELF_VARS))
    ice_val = {r[0] for r in c.execute(f"SELECT DISTINCT sample_id FROM measurement WHERE sample_id IS NOT NULL AND variable_code IN ({ph}) "
                                        "AND (value_num IS NOT NULL OR value_low IS NOT NULL OR COALESCE(censoring, 'none') <> 'none')",
                                        cc.ICE_ITSELF_VARS)}
    out = []
    for r in samples.itertuples(index=False):
        st, ivs = r.frozen_state, iv_state.get(smp_iv.get(r.sample_id))
        f_ps, u_ps = ps.get(r.sample_id, (0, 0))
        if st == "unfrozen" or ivs == "unfrozen" or (u_ps and not f_ps):
            out.append("unfrozen_stated")
        elif (st in ("frozen", "partially_frozen") or ivs in ("frozen", "partially_frozen") or f_ps or r.material_type_code in cc.FROZEN_MATERIALS
              or pd.notna(r.ice_form_code) or pd.notna(r.cryostructure_code) or r.sample_id in ice_val):
            out.append("frozen_stated")
        else:
            d, p = r.depth_top_m if pd.notna(r.depth_top_m) else r.depth_m, pt.get(r.sf_id)
            ok = (pd.notna(d) and p is not None and d >= p and (base.get(r.sf_id) is None or d < base[r.sf_id])
                  and not any(t <= d < b for t, b in unf.get(r.sf_id, [])))
            out.append("frozen_in_log" if ok else "zone_only")
    return out


def excess_methods(level):
    """(2026-11-05) released excess-ice values by the method their source states (corrections.method_fill), in four groups"""
    m = level.loc[level.variable_code == "excess_ice_content", "method"].fillna("")
    grp = m.map(lambda x: "masses" if x.startswith("frozen and oven-dried") else "decanted" if x.startswith("measured: water decanted")
                else "density" if x.startswith("calculated from the bulk") else "not_stated")
    return {"total": int(len(m)), **{k: int((grp == k).sum()) for k in ("masses", "decanted", "density", "not_stated")}}


NO_PF_MARK = "kept, no permafrost logged"     # hpc/scope_check.py NO_PF_MARK (decision of the authors, 2026-11-06)


def no_pf_features():
    """{sf_id: reason} of the features hpc/scope_check.py keeps in the scope although no permafrost was found (decision of the authors, 2026-11-06), and
    {source_id: reason} of the sources kept so by an override (hpc/scope_overrides.csv)"""
    o = ROOT / "hpc" / "out"
    cut = lambda e: e.split("): ", 1)[-1][:200]
    sf = {r["sf_id"]: cut(r["evidence"]) for r in csv.DictReader(open(o / "scope_sampling_features.csv", encoding="utf-8"))
          if r["evidence"].startswith(NO_PF_MARK)}
    src = {r["source_id"]: cut(r["evidence"]) for r in csv.DictReader(open(o / "scope_sources.csv", encoding="utf-8"))
           if NO_PF_MARK in (r.get("evidence") or "")}
    return sf, src


def no_permafrost_logged(c, samples):
    sf, src = no_pf_features()
    by_src = {}
    if src:
        q = ",".join("?" * len(src))
        by_src = {smp: src[s] for smp, s in c.execute(f"SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'sample' AND "
                                                       f"source_id IN ({q})", list(src))}
    return samples.sf_id.map(sf).fillna(samples.sample_id.map(by_src))


WINTER_MONTHS = {10, 11, 12, 1, 2, 3, 4}


def winter_surface(c, samples):
    """(E. Makopoulou, decision of the authors, 2026-11-05) samples taken from a frozen log interval that starts at the surface and ends within 1 m, in a hole
    drilled October to April: the record hpc/scope_check.py takes as seasonal frost (decision 1a). The authors keeps them frozen_stated, as the
    sources label them, inside the permafrost zones; this flag counts them for the paper."""
    month = {sf: int(d[5:7]) for sf, d in c.execute("SELECT sf_id, date_start FROM sampling_feature WHERE date_start IS NOT NULL")
             if len(d) >= 7 and d[5:7].isdigit()}
    depth = "CASE p.unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'ft' THEN 0.3048 END"
    hit = {sid for sid, sf, top, bot in c.execute(f"""SELECT s.sample_id, s.sf_id, MIN(COALESCE(p.top, p.value) * {depth}),
                                                         MAX(COALESCE(p.bottom, p.value) * {depth})
                                                  FROM sample s JOIN interval i ON i.interval_id = s.interval_id
                                                  JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
                                                  WHERE i.frozen_state IN ('frozen', 'partially_frozen') GROUP BY s.sample_id""")
           if month.get(sf) in WINTER_MONTHS and bot is not None and bot <= 1.0 and (top or 0) <= 0.05}
    return samples.sample_id.isin(hit) & (samples.permafrost_evidence == "frozen_stated")


# (decision of the authors, 2026-10-29, release policy) sources whose licence does not allow redistribution or is not known: their samples are released as
# metadata (place, depth, material, citation), their values are not. release/withheld_values.csv names sources one by one (NTGS until
# it confirms redistribution: delete its lines and rebuild the release to put the values back); these licence codes add the rest.
WITHHELD_LICENCES = {"licensing_unknown"}
WITHHELD_LICENCE_PREFIX = ("CC-BY-NC",)
VALUE_COLS = {"measurement": ("value_as_given", "value_num", "value_norm", "value_low", "value_high", "value_low_norm", "value_high_norm",
                              "uncertainty", "detection_limit", "value_text"),
              "occurrence": ("extra_as_given",)}


def withheld_sources(c):
    """{source_id: reason} of the sources whose values the release leaves out"""
    out = {r["source_id"]: r["reason"] for r in csv.DictReader(open(ROOT / "release" / "withheld_values.csv", encoding="utf-8"))}
    for sid, lic in c.execute("SELECT source_id, licence_code FROM source"):
        if sid not in out and lic and (lic in WITHHELD_LICENCES or lic.startswith(WITHHELD_LICENCE_PREFIX)):
            out[sid] = f"licence {lic} does not allow redistribution in an open release, or is not known; metadata and citation released"
    return out


def write(df, path, fields, title, desc):
    df.to_csv(path.with_suffix(".csv"), index=False)
    df.to_parquet(path.with_suffix(".parquet"), index=False)
    tmap = {"int64": "integer", "Int64": "integer", "float64": "number"}
    return {"name": path.stem, "path": f"{path.parent.name}/{path.stem}.csv", "title": title, "description": desc,
            "profile": "tabular-data-resource", "format": "csv", "encoding": "utf-8",
            "schema": {"fields": [{"name": col, "type": tmap.get(str(df[col].dtype), "string"), "description": fields.get(col, "")}
                                  for col in df.columns]}}


def countries(c, frame, source_code):
    """country_code and country_basis of a frame with lat, lon: the source's code where it states one, else the lookup"""
    from country_lookup import Countries
    pts = frame[["lat", "lon"]].drop_duplicates()
    look = dict(zip(zip(pts.lat, pts.lon), Countries().lookup(pts.lat.values, pts.lon.values)))
    by = [look.get((la, lo)) for la, lo in zip(frame.lat, frame.lon)]
    code = [s if isinstance(s, str) and s else b for s, b in zip(source_code, by)]
    basis = ["source" if isinstance(s, str) and s else ("coordinates" if b else None) for s, b in zip(source_code, by)]
    return code, basis


def gpkg_copy(db, dst, held):
    """the provenance layer: a copy of the database with the withheld values emptied"""
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    if dst.exists():
        dst.unlink()
    out = sqlite3.connect(dst)
    src.backup(out)
    src.close()
    if held:
        ph = ",".join("?" * len(held))
        for t, cols in VALUE_COLS.items():
            req = {r[1] for r in out.execute(f"PRAGMA table_info({t})") if r[3]}      # NOT NULL columns: a marker instead of NULL
            sets = ", ".join(f"{x} = '[withheld]'" if x in req else f"{x} = NULL" for x in cols)
            out.execute(f"UPDATE {t} SET {sets} WHERE source_id IN ({ph})", list(held))
    out.commit()
    out.execute("VACUUM")
    out.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "db" / "psdb.gpkg"))
    ap.add_argument("--out", default=f"/path/to/psdb_data/release/probe_{date.today():%Y%m%d}")
    ap.add_argument("--min-wide", type=int, default=1000, help="variables with at least this many samples get a column in samples_wide")
    ap.add_argument("--no-gpkg", action="store_true", help="skip the GeoPackage copy (tests)")
    a = ap.parse_args()
    out = Path(a.out)
    for d in ("analysis", "core", "dictionary", "loader"):
        (out / d).mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    cc = count_module()
    scope, keep_iv = scope_of_samples(c, cc)
    keep = {s for s, r in scope.items() if r == "in_scope"}
    dep, dep_iv = depths(c), depths(c, "interval_id")
    shift = depth_shifts(c, dep, dep_iv)
    oth = other_axes(c)
    print(f"in-scope samples: {len(keep)}, logged intervals: {len(keep_iv)}, features with a mineral-top zero shifted: {len(shift)}", flush=True)

    # samples
    srcs = defaultdict(set)
    for smp, src in c.execute("SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'sample'"):
        srcs[smp].add(src)
    zref = dict(c.execute("SELECT sf_id, depth_zero_ref FROM sampling_feature"))
    rows = []
    for r in c.execute("""SELECT s.sample_id, s.label, s.parent_sample_id, s.sample_kind, s.material_type_code, s.material_as_given,
                                 s.ice_form_code, s.ice_genesis_code, s.ice_genesis_basis, s.cryostructure_code, s.deposit_genesis_code,
                                 s.frozen_state, s.collection_date, f.sf_id, f.label_as_given, f.sf_type_code,
                                 si.site_id, si.name, si.country_code, COALESCE(f.lat, si.lat), COALESCE(f.lon, si.lon),
                                 COALESCE(f.location_uncertainty_m, si.location_uncertainty_m)
                          FROM sample s JOIN sampling_feature f ON f.sf_id = s.sf_id JOIN site si ON si.site_id = f.site_id"""):
        if r[0] not in keep:
            continue
        own = dep.get(r[0])
        t, b, m = own or dep.get(r[2]) or (None, None, None)
        sh = shift.get(r[13])
        if sh:
            t, b, m = (x + sh if x is not None else None for x in (t, b, m))
        ax = oth.get(r[0], {})
        rows.append(list(r) + [t, b, m, int(own is None and r[2] in dep), zref.get(r[13]), sh, ax.get("elevation_asl"),
                               ax.get("height_above_base"), ax.get("distance_along_transect"), "|".join(sorted(srcs[r[0]]))])
    cols = list(SAMPLE_COLS) + ["depth_zero_ref", "depth_shift_m", "elevation_m", "height_above_base_m", "distance_along_transect_m",
                                "source_ids"]
    samples = pd.DataFrame(rows, columns=cols)
    samples["country_code"], samples["country_basis"] = countries(c, samples, samples.country_code)
    zones = site_zones()
    samples["permafrost_zone"] = samples.site_id.map(zones)
    samples["permafrost_evidence"] = evidence(c, cc, samples)
    pe = {e: p for e, p in c.execute("SELECT entity_id, physical_id FROM physical_entity WHERE entity_kind = 'sample'")}
    samples["entity_id"] = samples.sample_id.map(pe).fillna(samples.sample_id)
    samples["no_permafrost_logged"] = no_permafrost_logged(c, samples)

    # logged intervals: ground ice and frozen state described along borehole and exposure logs, without a sample
    rows = []
    for r in c.execute("""SELECT i.interval_id, i.interval_kind, i.label_as_given, f.sf_id, f.label_as_given, f.sf_type_code, si.site_id,
                                 si.name, si.country_code, COALESCE(f.lat, si.lat), COALESCE(f.lon, si.lon),
                                 COALESCE(f.location_uncertainty_m, si.location_uncertainty_m), i.frozen_state, i.host_material_code,
                                 i.texture_code, i.texture_as_given, i.cryostructure_code, i.ice_form_code, i.ice_description_scheme,
                                 i.ice_description_as_given, i.deposit_genesis_code, i.source_id
                          FROM interval i JOIN sampling_feature f ON f.sf_id = i.sf_id JOIN site si ON si.site_id = f.site_id"""):
        if r[0] in keep_iv:
            t, b, mid = dep_iv.get(r[0], (None, None, None))
            sh = shift.get(r[3])
            if sh:
                t, b, mid = (x + sh if x is not None else None for x in (t, b, mid))
            rows.append(list(r[:12]) + [t, b, mid] + list(r[12:]))
    icols = list(INTERVAL_COLS)
    intervals = pd.DataFrame(rows, columns=icols[:12] + ["depth_top_m", "depth_bottom_m", "depth_m"] + icols[15:])[icols]
    intervals["country_code"], _ = countries(c, intervals, intervals.country_code)
    intervals["depth_zero_ref"] = intervals.sf_id.map(zref)
    intervals["permafrost_zone"] = intervals.site_id.map(zones)
    intervals["no_permafrost_logged"] = intervals.sf_id.map(no_pf_features()[0])     # (decision of the authors, 2026-11-06)
    n_iv_no_pf = int(intervals.no_permafrost_logged.notna().sum())

    # variables, long tables per family
    voc = pd.read_sql("SELECT code, label, definition, canonical_unit, family, source_ref FROM vocab_term WHERE slot = 'variable'", c)
    canon = {k: (u if isinstance(u, str) and u else None) for k, u in zip(voc.code, voc.canonical_unit)}   # NULL is read as NaN
    fam = dict(zip(voc.code, voc.family))
    m = pd.read_sql("""SELECT measurement_id, sample_id, interval_id, variable_code, variable_as_given, statistic, value_norm AS value,
                              unit_norm AS unit, censoring, value_low_norm AS value_low, value_high_norm AS value_high, detection_limit,
                              uncertainty, uncertainty_kind, is_derived, derivation, normalisation, qc_flag, qc_note, source_id, source_locator,
                              method_id
                       FROM measurement WHERE (sample_id IS NOT NULL OR interval_id IS NOT NULL) AND aggregate_id IS NULL
                       AND qc_flag NOT IN ('questionable', 'bad')
                       AND (value_norm IS NOT NULL OR censoring = 'not_detected' OR value_low_norm IS NOT NULL OR value_high_norm IS NOT NULL)""", c)
    on_iv = m.sample_id.isna()
    m.loc[~on_iv, "interval_id"] = None                          # a sample's value belongs to the sample
    m = m[(~on_iv & m.sample_id.isin(keep)) | (on_iv & m.interval_id.isin(keep_iv))]
    held = withheld_sources(c)
    n_held = int(m.source_id.isin(held).sum())
    m = m[~m.source_id.isin(held)]                                # their samples stay in analysis/samples as metadata
    print(f"values withheld (licence): {n_held} from {len(held)} sources", flush=True)
    # canonical units only; a variable without a canonical unit enters only if all its values share one unit (until 2026-11-04 every
    # such variable was left out: its NULL unit was read as NaN); radiocarbon_age_error is joined to its age below, not released alone
    one_unit = m.groupby("variable_code").unit.nunique(dropna=False)
    ok = m.apply(lambda r: (r.unit is None and r.censoring == "not_detected") or (
        canon.get(r.variable_code) == r.unit if canon.get(r.variable_code) else one_unit.get(r.variable_code) == 1), axis=1)
    ok &= m.variable_code != "radiocarbon_age_error"
    dropped_unit = int((~ok).sum())
    m = m[ok].copy()
    # censored values: the bound is the detection limit (in the canonical unit); a printed limit is kept where its unit is the value's
    lt = m.censoring.isin(["lt", "le"])
    m["detection_limit"] = m.value_high.where(lt, m.detection_limit.where(m.normalisation.fillna("").str.startswith("identity")))
    # the analyte of variables that hold several quantities (several columns as given on one sample and source)
    per = m[m.sample_id.notna()].groupby(["variable_code", "sample_id", "source_id"]).variable_as_given.nunique()
    share = (per > 1).groupby(level=0).mean()
    multi = sorted(set(share[share > 0.5].index) | {v for v in m.variable_code.unique() if v.startswith(MULTI_PREFIX)})
    mm = m.variable_code.isin(multi)
    m["analyte"] = None
    m.loc[mm, "analyte"] = [analyte_of(v, t) for v, t in zip(m.variable_code[mm], m.variable_as_given[mm])]
    gs = m.variable_code == "grain_size_class_fraction"
    b = [class_bounds(t) for t in m.variable_as_given[gs]]
    m["class_lower_um"], m["class_upper_um"] = None, None
    m.loc[gs, "class_lower_um"] = [x[0] for x in b]
    m.loc[gs, "class_upper_um"] = [x[1] for x in b]
    # radiocarbon errors that the source prints in their own column (variable radiocarbon_age_error, which has no canonical unit and so
    # no family table): joined to the age of the same sample and source where each has one, in the age's canonical unit (an error
    # printed beside an age in ka without a unit of its own, '±', is in ka as well)
    err = pd.read_sql("""SELECT sample_id, source_id, value_num, unit_as_given FROM measurement WHERE variable_code = 'radiocarbon_age_error'
                         AND sample_id IS NOT NULL AND value_num IS NOT NULL AND COALESCE(qc_flag, '') NOT IN ('questionable', 'bad')""", c)
    num = pd.read_sql("SELECT measurement_id, value_num FROM measurement WHERE variable_code = 'radiocarbon_age' AND value_num IS NOT NULL", c)
    age = m[(m.variable_code == "radiocarbon_age") & m.uncertainty.isna() & m.value.notna()].merge(num, on="measurement_id")
    eu = err.groupby(["sample_id", "source_id"]).agg(n=("value_num", "size"), e=("value_num", "first"), u=("unit_as_given", "first"))
    au = age.groupby(["sample_id", "source_id"]).size().rename("n_age")
    pair = eu[eu.n == 1].join(au, how="inner")
    pair = pair[pair.n_age == 1]
    age = age.join(pair[["e", "u"]], on=["sample_id", "source_id"], how="inner")
    years = age.u.fillna("").str.strip().str.lower().isin(["yr", "yrs", "a", "year", "years", "yr bp", "14c yr"])
    age["err"] = age.e.where(years, age.e * age.value / age.value_num)
    m.loc[m.measurement_id.isin(age.measurement_id), "uncertainty"] = m.measurement_id.map(dict(zip(age.measurement_id, age.err)))
    m.loc[m.measurement_id.isin(age.measurement_id), "uncertainty_kind"] = "sd_1sigma"
    n_rc_err = len(age)
    # (2026-11-05) the method as the source states it: name; reference
    meth = {k: "; ".join(x for x in (nm, ref) if isinstance(x, str) and x) for k, nm, ref in
            c.execute("SELECT method_id, name_as_given, standard_ref FROM method")}
    m["method"] = m.method_id.map(meth)
    m["family"] = m.variable_code.map(fam).fillna("other")
    order = list(LONG_COLS) + ["family"]
    m = m[order]
    stat = m.statistic.fillna("value")
    level = m[stat.isin(LEVEL)]
    other = m[~stat.isin(LEVEL)]
    resources = []
    counts = {}
    for f, g in level.groupby("family"):
        g = g.drop(columns="family")
        resources.append(write(g, out / "analysis" / f, LONG_COLS, f"Values: {f.replace('_', ' ')}",
                               f"Every in-scope value of the family '{f}' in canonical units (the sample's value, mean or median); "
                               "questionable and bad values left out; censored values with their bound."))
        counts[f] = {"values": len(g), "samples": int(g.sample_id.nunique()), "intervals": int(g.interval_id.nunique()),
                     "variables": int(g.variable_code.nunique()), "censored": int(g.censoring.isin(["lt", "le", "gt", "ge", "not_detected"]).sum())}
        print(f"  {f}: {len(g)} values", flush=True)
    resources.append(write(other.drop(columns="family"), out / "analysis" / "summary_statistics", LONG_COLS, "Summary statistics",
                           "sd, se, min, max and range rows that sources print for a sample or a series; not measurements of a sample."))

    # samples: values per sample
    nv = level.groupby("sample_id").size()
    samples["n_values"] = samples.sample_id.map(nv).fillna(0).astype(int)
    scols = list(SAMPLE_COLS) + list(EXTRA_SAMPLE_COLS)
    samples = samples[scols]
    resources.insert(0, write(samples, out / "analysis" / "samples", {**SAMPLE_COLS, **EXTRA_SAMPLE_COLS}, "Samples in the permafrost scope",
                              "One row per in-scope sample; position, depth and its zero, material, permafrost evidence and sources."))
    resources.insert(1, write(intervals, out / "analysis" / "intervals", {**INTERVAL_COLS, "depth_zero_ref": EXTRA_SAMPLE_COLS["depth_zero_ref"],
                                                                        "no_permafrost_logged": EXTRA_SAMPLE_COLS["no_permafrost_logged"],
                                                                        "permafrost_zone": EXTRA_SAMPLE_COLS["permafrost_zone"]},
                              "Logged intervals in the permafrost scope",
                              "One row per in-scope interval of a borehole or exposure log: depth, frozen state, host material, "
                              "cryostructure and ice description. Values logged on an interval are in the family tables with its interval_id."))

    # wide table: single-quantity variables; per sample the mean of its 'value' rows, else of its mean / median rows
    w = level[level.value.notna() & level.sample_id.notna() & ~level.variable_code.isin(multi)].copy()
    w["rank"] = (w.statistic.fillna("value") != "value").astype(int)
    w = w[w["rank"] == w.groupby(["sample_id", "variable_code"])["rank"].transform("min")]
    nsmp = w.groupby("variable_code").sample_id.nunique()
    wide_vars = sorted(nsmp[nsmp >= a.min_wide].index)
    wide = w[w.variable_code.isin(wide_vars)].pivot_table(index="sample_id", columns="variable_code", values="value", aggfunc="mean")
    wide = samples[["sample_id", "lat", "lon", "location_uncertainty_m", "depth_m", "material_type_code", "permafrost_evidence",
                    "entity_id"]].merge(wide.reset_index(), on="sample_id", how="inner")
    lab = dict(zip(voc.code, voc.label))
    wf = {**SAMPLE_COLS, **EXTRA_SAMPLE_COLS,
          **{v: f"{lab.get(v) or v} [{canon.get(v) or ''}] (the sample's value; the mean where it has several; censored values left out; "
                f"see the long tables for flags)" for v in wide_vars}}
    resources.append(write(wide, out / "analysis" / "samples_wide", wf, "Samples x frequent variables",
                           f"One row per sample, one column per single-quantity variable measured on at least {a.min_wide} samples. "
                           f"Multi-analyte variables (elements, grain-size classes, taxa, compounds) are in the long tables only."))

    # sources
    so = pd.read_sql("SELECT source_id, citation, doi, year, licence_code, licence_note FROM source", c)
    so = so[so.source_id.isin(set(m.source_id) | set(intervals.source_id) | {s for x in samples.source_ids for s in x.split("|") if s})]
    so["n_values"] = so.source_id.map(level.source_id.value_counts()).fillna(0).astype(int)
    so["values_withheld"] = so.source_id.map(held).fillna("")
    nc = pd.read_sql("SELECT citing_source_id, COUNT(*) AS n FROM source_citation GROUP BY 1", c)
    so["n_cited_studies"] = so.source_id.map(dict(zip(nc.citing_source_id, nc.n))).fillna(0).astype(int)
    resources.append(write(so, out / "analysis" / "sources", {"source_id": "PROBE identifier of the source", "citation": "citation",
                           "doi": "DOI", "year": "year", "licence_code": "licence (SPDX where one applies)", "licence_note": "licence note",
                           "n_values": "values of the source in the analysis layer",
                           "values_withheld": "why the source's values are not in the release (its samples are, as metadata); empty "
                                              "when they are",
                           "n_cited_studies": "original studies a compilation cites for its records (core/source_citation): cite them "
                                              "with the compilation"}, "Sources", "Citation, DOI and licence of every source."))

    # dictionary
    used = level.groupby("variable_code").agg(n_values=("value", "size"), n_samples=("sample_id", "nunique"),
                                              n_intervals=("interval_id", "nunique")).reset_index()
    var = voc.merge(used, left_on="code", right_on="variable_code", how="left").drop(columns="variable_code")
    var[["n_values", "n_samples", "n_intervals"]] = var[["n_values", "n_samples", "n_intervals"]].fillna(0).astype(int)
    var["multi_analyte"] = var.code.isin(multi).astype(int)
    var.to_csv(out / "dictionary" / "variables.csv", index=False)
    pd.read_sql("SELECT slot, code, label, definition, source_ref FROM vocab_term ORDER BY slot, code", c).to_csv(
        out / "dictionary" / "vocabulary.csv", index=False)
    com = ddl_comments()
    core_res = []
    for t in BASE:
        info = [r for r in c.execute(f"PRAGMA table_info({t})") if r[1] not in ("fid", "geom")]
        if not info:
            continue
        df = pd.read_sql(f"SELECT {', '.join(r[1] for r in info)} FROM {t}", c)
        if t in VALUE_COLS and "source_id" in df:                # the provenance layer keeps the record, not the withheld value
            hit = df.source_id.isin(held)
            for col in (x for x in VALUE_COLS[t] if x in df):
                df.loc[hit, col] = None
        res = write(df, out / "core" / t, {r[1]: com.get((t, r[1]), "") for r in info}, t, f"Base table '{t}' of the database, all rows.")
        core_res.append(res)
    sc = pd.DataFrame(sorted(scope.items()), columns=["sample_id", "scope"])
    core_res.append(write(sc, out / "core" / "sample_scope", {"sample_id": "PROBE identifier of the sample (core/sample)",
                          "scope": "in_scope, or why the sample is outside the permafrost scope: the scope of its source (lake, marine, "
                                   "other, unclear), of its sampling feature, of the sample itself, or a site outside the permafrost extent"},
                          "Scope of every sample", "The scope decision for every sample of the database, in or out, with the reason."))
    pkg = {"name": "probe", "title": "PROBE: Permafrost Records Of Boreholes and Exposures", "profile": "tabular-data-package",
           "version": date.today().isoformat(), "created": date.today().isoformat(),
           "licenses": [{"name": "CC-BY-4.0", "path": "https://creativecommons.org/licenses/by/4.0/",
                         "title": "Creative Commons Attribution 4.0 International; cite the sources of the values used (analysis/sources.csv)"}],
           "resources": resources + core_res}
    (out / "dictionary" / "datapackage.json").write_text(json.dumps(pkg, indent=1, ensure_ascii=False), encoding="utf-8")

    # loader, GeoPackage
    shutil.copy(ROOT / "release" / "probe_loader" / "probe.py", out / "loader" / "probe.py")
    if not a.no_gpkg:
        gpkg_copy(a.db, out / "probe.gpkg", held)

    tiers = samples.permafrost_evidence.value_counts()
    ws = winter_surface(c, samples)
    sha = hashlib.sha256()
    for p in sorted((out / "analysis").glob("*.parquet")):
        sha.update(p.name.encode())
        sha.update(p.read_bytes())
    summ = {"date": date.today().isoformat(), "release_tag": out.name, "content_sha256_analysis": sha.hexdigest(),
            "samples_in_scope": len(samples), "samples_with_values": int((samples.n_values > 0).sum()),
            "physical_samples_in_scope": int(samples.entity_id.nunique()),
            "sites": int(samples.site_id.nunique()), "sites_with_values": int(samples[samples.n_values > 0].site_id.nunique()),
            "sampling_features": int(samples.sf_id.nunique()), "sources": int(len(so)), "values": int(len(level)),
            "summary_statistics_rows": int(len(other)), "values_censored": int(level.censoring.isin(["lt", "le", "gt", "ge", "not_detected"]).sum()),
            "radiocarbon_errors_joined": n_rc_err,
            "intervals_in_scope": len(intervals), "values_on_intervals": int(level.interval_id.notna().sum()),
            "sites_with_samples_or_intervals": int(len(set(samples.site_id) | set(intervals.site_id))),
            "variables": int(level.variable_code.nunique()), "samples_with_depth": int(samples.depth_m.notna().sum()),
            "samples_placed_by_elevation_or_height": int((samples.depth_m.isna() & (samples.elevation_m.notna() | samples.height_above_base_m.notna()
                                                                                  | samples.distance_along_transect_m.notna())).sum()),
            "samples_depth_shifted": int(samples.depth_shift_m.notna().sum()),
            "lat_range": [float(samples.lat.min()), float(samples.lat.max())], "families": counts,
            "material": {k: int(v) for k, v in samples.material_type_code.value_counts().items()},
            "frozen_state": {k: int(v) for k, v in samples.frozen_state.value_counts().items()},
            "permafrost_evidence": {k: int(v) for k, v in tiers.items()},
            "samples_frozen_evidence": int(tiers.get("frozen_stated", 0) + tiers.get("frozen_in_log", 0)),
            "frozen_stated_winter_surface": int(ws.sum()), "frozen_stated_winter_surface_in_zone": int((ws & samples.permafrost_zone.notna()).sum()),
            "frozen_stated_winter_surface_with_values": int((ws & (samples.n_values > 0)).sum()),
            "no_permafrost_logged": {"samples": int(samples.no_permafrost_logged.notna().sum()),
                                     "samples_with_values": int((samples.no_permafrost_logged.notna() & (samples.n_values > 0)).sum()),
                                     "sampling_features": len(set(samples.loc[samples.no_permafrost_logged.notna(), "sf_id"])
                                                              | set(intervals.loc[intervals.no_permafrost_logged.notna(), "sf_id"])),
                                     "intervals": n_iv_no_pf},
            "excess_ice_methods": excess_methods(level),
            "permafrost_evidence_with_values": {k: int(v) for k, v in samples[samples.n_values > 0].permafrost_evidence.value_counts().items()},
            "permafrost_evidence_by_zone": {f"{z}|{e}": int(v) for (z, e), v in samples.groupby([samples.permafrost_zone.fillna("none"),
                                                                                                  "permafrost_evidence"]).size().items()},
            "country_basis": {k: int(v) for k, v in samples.country_basis.fillna("none").value_counts().items()},
            "country": {k: int(v) for k, v in samples.country_code.fillna("none").value_counts().items()},
            "coded_samples": {k: int(samples[k].notna().sum()) for k in ("ice_form_code", "ice_genesis_code", "cryostructure_code",
                                                                           "deposit_genesis_code", "frozen_state")},
            "coded_intervals": {k: int(intervals[k].notna().sum()) for k in ("texture_code", "texture_as_given", "cryostructure_code",
                                                                             "ice_description_as_given", "deposit_genesis_code")},
            "ice_basis_sites_by_country": ice_basis(level, samples, intervals),
            "variable_family": {f: sorted(g.variable_code.unique()) for f, g in level.groupby("family")},
            "variable_counts": {v: {"values": int(len(g)), "samples": int(g.sample_id.nunique()), "intervals": int(g.interval_id.nunique()),
                                    "sources": int(g.source_id.nunique())} for v, g in level.groupby("variable_code")},
            "values_left_out_not_canonical_unit": dropped_unit, "values_withheld_licence": n_held,
            "sources_values_withheld": sorted(held), "wide_variables": wide_vars, "multi_analyte_variables": multi}
    (out / "summary.json").write_text(json.dumps(summ, indent=1), encoding="utf-8")
    write_docs(out, summ)
    print(json.dumps({k: v for k, v in summ.items() if k not in ("families", "wide_variables", "permafrost_evidence_by_zone", "country")}, indent=1))


ICE_BASES = ("ice_content_volumetric", "excess_ice_content", "ice_content_gravimetric", "water_content_gravimetric_dry", "visible_ice_content",
             "ice_content_unspecified")


def ice_basis(level, samples, intervals):
    """{variable: {country: sites}} for the ice and water contents: the bases are not spread evenly between regions"""
    site = pd.concat([samples.set_index("sample_id").site_id, intervals.set_index("interval_id").site_id])
    ctry = pd.concat([samples.drop_duplicates("site_id").set_index("site_id").country_code,
                      intervals.drop_duplicates("site_id").set_index("site_id").country_code])
    ctry = ctry[~ctry.index.duplicated()]
    out = {}
    for v in ICE_BASES:
        g = level[level.variable_code == v]
        ids = g.sample_id.fillna(g.interval_id)
        s = set(site.reindex(ids.unique()).dropna())
        out[v] = {k: int(n) for k, n in ctry.reindex(sorted(s)).fillna("none").value_counts().items()}
        out[v]["all"] = len(s)
    return out


def write_docs(out, s):
    """README.md, CITATION.cff and LICENSE.md of the release folder"""
    ev = s["permafrost_evidence"]
    (out / "README.md").write_text(f"""# PROBE: Permafrost Records Of Boreholes and Exposures

Release `{s['release_tag']}`, built {s['date']} (analysis layer checksum sha256 `{s['content_sha256_analysis'][:16]}...`).

{s['samples_in_scope']:,} samples in the permafrost scope ({s['samples_with_values']:,} with at least one released value;
{s['physical_samples_in_scope']:,} physical samples once samples reported by several sources are counted once) at {s['sites']:,} sites,
with {s['values']:,} values of {s['variables']} variables from {s['sources']:,} sources.

## Contents
- `probe.gpkg`: the provenance layer, the database itself (GeoPackage; values of withheld sources emptied).
- `analysis/`: the analysis layer. `samples` (one row per sample), one long table of values per variable family, `summary_statistics`,
  `samples_wide`, `intervals` (logged borehole intervals), `sources`.
- `core/`: every base table as CSV and Parquet, including the linkage (`identity_assertion`, `physical_entity`), `aggregate`,
  `alternate_identifier`, `source_citation` and `sample_scope` (the scope decision for every sample of the database).
- `products/`: profiles per feature and site, coverage per cell and zone.
- `dictionary/`: `datapackage.json` (every field described), `variables.csv`, `vocabulary.csv`.
- `loader/probe.py`: a Python loader and citation helper.

## Read before use
- **Permafrost evidence.** A sample is in scope when its source is about permafrost or the active layer and its site lies in a permafrost
  zone. That is not evidence that the sample was frozen. `samples.permafrost_evidence` says what is: frozen_stated {ev.get('frozen_stated', 0):,},
  frozen_in_log {ev.get('frozen_in_log', 0):,}, zone_only {ev.get('zone_only', 0):,}, unfrozen_stated {ev.get('unfrozen_stated', 0):,} samples.
- **Duplicates.** One physical sample can reach PROBE through several sources. Count `samples.entity_id`, not `sample_id`.
- **Censored values.** `censoring` lt / le rows have an empty `value` and the bound in `value_high` (and `detection_limit`); gt / ge rows the
  bound in `value_low`. Leaving them out biases means upwards.
- **Statistics.** The family tables hold values, means and medians of samples; sd, se, min, max and range rows are in `summary_statistics`.
- **Multi-analyte variables** ({', '.join(s['multi_analyte_variables'][:8])}{' ...' if len(s['multi_analyte_variables']) > 8 else ''}):
  one variable code holds one quantity per element, class, taxon or compound; select on `analyte` (and `class_lower_um`, `class_upper_um`).
- **Depth.** `depth_m` is below the ground surface; `depth_zero_ref` says where the source puts 0. Pedons measured from the top of the
  mineral soil are shifted by their organic layers (`depth_shift_m`). Exposure samples placed by elevation or height have no depth but
  `elevation_m`, `height_above_base_m` or `distance_along_transect_m`.
- **Mass and volume bases** are never merged: a gravimetric ice content (dry basis) is not a volumetric one, and the bases are unevenly
  spread between regions.
- **Licence.** CC BY 4.0 (`LICENSE.md`). Cite PROBE and the sources of the values you use (`analysis/sources.csv`, with each
  source's own licence), and for a compilation also the original studies it cites (`core/source_citation`).
""", encoding="utf-8")
    (out / "CITATION.cff").write_text(f"""cff-version: 1.2.0
message: "If you use PROBE, cite the data paper and the data set, and the sources of the values you use (analysis/sources.csv)."
title: "PROBE: Permafrost Records Of Boreholes and Exposures"
type: dataset
version: "{s['release_tag']}"
date-released: "{s['date']}"
authors:
  - family-names: Lantuit
    given-names: Hugues
    affiliation: "Alfred Wegener Institute, Helmholtz Centre for Polar and Marine Research"
""", encoding="utf-8")
    (out / "LICENSE.md").write_text("""# Licence

This release of PROBE is published under the Creative Commons Attribution 4.0 International licence (CC BY 4.0,
https://creativecommons.org/licenses/by/4.0/).

PROBE compiles values from many sources. Every value in this release comes either from a source whose licence allows
redistribution with attribution (Creative Commons BY or CC0, the open government licences of Canada and the Yukon, the Open Data
Commons Attribution licence, works of the US government), or from a table of a published paper, report or thesis, from which only
the measured values are taken, with the citation of their source. `analysis/sources.csv` gives the citation, DOI and licence of
every source. When you use PROBE, cite PROBE and the sources of the values you use, and for a compilation also the original studies
it cites (`core/source_citation`).

The values of sources whose licence does not allow redistribution, or is not known, are not in this release: their samples appear as
metadata only (place, depth, material, citation), and `analysis/sources.csv`, column `values_withheld`, names them.

The loader (`loader/probe.py`) is released under the licence of the PROBE code repository.
""", encoding="utf-8")


if __name__ == "__main__":
    main()
