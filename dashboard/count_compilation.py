"""Count what is in our compilation, for the live tally page.

Reads the canonical database (a GeoPackage built by schema/gidb/loader.py) and the
agents' inventories, and writes dashboard/counts.json. Only records that are LOADED
AND VALIDATED in the database count as "ours"; inventories are reported separately as
pipeline, never added to the totals.

Each metric is defined to match the unit and scope of an existing compilation
(see compilations.json), so the page compares like with like.

Everything is reported twice (scope check, 2026-10-13). "totals" and "metrics" count ALL loaded records, as before.
"scoped" counts the same things for the records that hpc/scope_check.py classified as permafrost_or_active_layer, and
separately for "unclear" and for the excluded kinds (lake, marine, other). Nothing is removed from the database; the
scope comes from hpc/out/scope_sources.csv (per source) and hpc/out/scope_sampling_features.csv (per sampling feature,
where an event of a mixed dataset differs from its source). A sampling feature takes the scope of its row in the second
file, else of the sources that measured it (a decisive answer beats unclear; permafrost against non-permafrost is a
conflict and counts as unclear); samples, measurements and sites follow their sampling feature (a site with one
permafrost sampling feature is a permafrost site), summary values follow their sampling feature, site or source.
Anything the scope files do not cover counts as unclear. Without scope files "scoped" is null and the page shows the
old numbers.

Ice-content tiers (2026-10-13). A profile is a sampling feature with at least one ice-content or moisture value. Nothing is
dropped from the database; the count is reported in three tiers, in totals, in metrics and inside every "scoped" block:
  ice_content_profiles                  loose, unchanged: any value of an ice-content or water-content variable
  ice_content_profiles_frozen           strict: a value of ice itself, or a moisture value on material described as frozen
  ice_content_profiles_frozen_inferred  middle: the strict profiles plus profiles whose moisture samples lie below the first
                                        frozen interval of the borehole's OWN log (frozen state inferred by the compilers)
loose >= middle >= strict. The definitions are written in plain language into counts.json ("definitions") and are built from the
fields the schema holds: interval.frozen_state, the permafrost_state variable, the material type (ground ice, frozen core), ice form
and cryostructure codes. See prepare_tiers() for the exact rules.

Usage:
    schema/.venv/Scripts/python dashboard/count_compilation.py [--db PATH] [--stage TEXT] [--scope CSV] [--no-scope] [--out JSON]
"""
import argparse
import csv
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "schema" / "out" / "psdb_examples.gpkg"
DEFAULT_SCOPE = ROOT / "hpc" / "out" / "scope_sources.csv"
OUT = Path(__file__).resolve().parent / "counts.json"

# Variables that measure the ice/water content of frozen material (cryostratigraphy family).
ICE_CONTENT_VARS = (   # nomenclature codes (used by the real database) + the old provisional ones
    "ice_content_gravimetric", "ice_content_unspecified", "ice_content_volumetric", "excess_ice_content",
    "visible_ice_content", "intrasedimentary_ice_content", "water_content_gravimetric_dry",
    "water_content_gravimetric_wet",
    "gravimetric_water_content_dry_basis",
    "gravimetric_water_content_wet_basis",
    "water_content_dry_basis_as_labelled",
    "volumetric_water_content",
    "volumetric_ice_content",
    "gravimetric_ice_content",
    "excess_ice_content",
    "visible_ice_volume_fraction",
    "water_mass_per_volume",
    "water_content_unspecified",       # authors' decision 12 (2026-10-15): water content whose basis the source does not state
    "visible_ice_class",               # authors' decision 12: a logged visible-ice class (categorical) is ice itself
)
# Massive / tabular ground ice, as in the MSU tabular ground ice database: counted on the descriptive
# FORM (ice_form_code), never on the interpreted genesis (authors' decision 2026-10-06).
TABULAR_ICE_FORMS = ("FORM_TABULAR", "FORM_MASSIVE", "FORM_MASSIVE_IRREG")
ISOTOPE_VARS = ("d18o_water", "d2h_water", "d18O_water", "dD_water")
HG_VARS = ("hg_total", "mercury_total_solid")
TOC_VARS = ("total_organic_carbon", "toc_mass_fraction")

# ---- ice-content tiers ---------------------------------------------------------------------------------------------
# Variables of ICE_CONTENT_VARS that measure ICE ITSELF. The rest of ICE_CONTENT_VARS is water/moisture content, which is not
# ice unless the material was frozen. ice_content_unspecified is ice itself too, except where its own label says moisture or
# water content (hpc/canada_adapter.py files gravimetric moisture of unstated mass basis under it: the vocabulary has no
# water_content_unspecified variable).
ICE_ITSELF_VARS = ("ice_content_gravimetric", "ice_content_volumetric", "excess_ice_content", "visible_ice_content",
                   "intrasedimentary_ice_content", "volumetric_ice_content", "gravimetric_ice_content",
                   "visible_ice_volume_fraction", "visible_ice_class")
# sample.material_type_code values whose vocabulary definition says frozen: 'ground ice' and 'bulk frozen sample
# (sediment + ice, undivided)' (nomenclature/vocab/slot_material_type.csv) and their old provisional spellings, which the
# schema's own exporter (gidb/exports.py) also reads as frozen
FROZEN_MATERIALS = ("MAT_ICE", "MAT_CORE", "ice", "bulk_frozen_sediment")
DEPTH_AXIS = "depth_below_surface"
TIER_DEFINITIONS = {
    "unit": "Every count is a number of profiles: boreholes, cores, pits or exposure faces (sampling features) with at least one "
            "value. Loose >= middle >= strict.",
    "ice_content_profiles": "Loose. At least one measured value of ice content or of water (moisture) content, whether or not the "
                            "source says the ground was frozen.",
    "ice_content_profiles_frozen": "Strict. At least one value of ice itself (visible ice, excess ice, gravimetric or volumetric ice "
                                   "content, or a visible-ice class above 'no visible ice'), or a water-content value on material "
                                   "that the source describes as frozen (an interval logged as frozen, a sample recorded as frozen, "
                                   "ground ice or a frozen core). Values that the source places in unfrozen material never count.",
    "ice_content_profiles_frozen_inferred": "Middle. The strict profiles plus profiles whose water-content samples lie below the "
                                            "permafrost table recorded in the same borehole's own log (unfrozen ground logged above "
                                            "the first frozen interval) and above any unfrozen interval logged below it, when the "
                                            "source does not say whether those samples were frozen. For those samples the frozen "
                                            "state is inferred by the compilers from the borehole's own log, not stated by the "
                                            "source. Logs that are frozen from the surface record no permafrost table and add "
                                            "nothing here, nor do sources without an interval log.",
}

PF = "permafrost_or_active_layer"
# 'outside_extent' = the site lies outside the permafrost region of Obu et al. (2019) (authors' decision 2026-10-13: such
# records are excluded from the permafrost counts; hpc/obu_extent.py writes hpc/out/site_obu_extent.csv)
SCOPES = (PF, "unclear", "lake", "marine", "other", "outside_extent")
EXCLUDED = ("lake", "marine", "other", "outside_extent")
OBU_EXTENT = ROOT / "hpc" / "out" / "site_obu_extent.csv"
# samples taken out of the scope of their sampling feature (reference water, lake or marine material inside a permafrost event;
# hpc/scope_check.py writes it since 2026-10-16). Their values are counted under the pseudo sampling feature 'outscope:<scope>'.
SAMPLE_SCOPE = ROOT / "hpc" / "out" / "scope_samples.csv"


def read_sample_scope(path=SAMPLE_SCOPE):
    if not Path(path).exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {r["sample_id"]: r["scope"] for r in csv.DictReader(f) if r.get("scope")}


# sources whose sites at sea are outside too (decision of the authors, 2026-10-27: PFThaw sites not in the present permafrost zone are out, at sea as well)
SEA_OUT_SOURCES = ("src:adc:A27M0427G",)
SUBSEA_MIN_LAT = 60.0   # subsea permafrost lies on the Arctic shelves: a site at sea south of 60 N is not on it (garbled coordinates)


def read_outside_extent(path=OBU_EXTENT, c=None):
    """site ids outside the Obu et al. (2019) permafrost extent AND on land; empty set when the file is missing.
    Sites at sea keep the scope of their sources: the authors keep subsea permafrost (2026-10-14). With a connection c (2026-10-27): also
    sites at sea south of SUBSEA_MIN_LAT, and the sites at sea of SEA_OUT_SOURCES."""
    if not Path(path).exists():
        return set()
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = {r["site_id"] for r in rows if r.get("in_extent") == "0" and r.get("at_sea", "0") != "1"}
    if c is not None:
        lat = dict(c.execute("SELECT site_id, lat FROM site"))
        q = ",".join("?" * len(SEA_OUT_SOURCES))
        sea_out = {s for (s,) in c.execute(f"""SELECT DISTINCT f.site_id FROM sampling_feature f JOIN sample sm ON sm.sf_id = f.sf_id
                                              JOIN occurrence o ON o.entity_id = sm.sample_id WHERE o.source_id IN ({q})""", SEA_OUT_SOURCES)}
        for r in rows:
            if r.get("in_extent") == "0" and r.get("at_sea") == "1" and ((lat.get(r["site_id"]) or 90) < SUBSEA_MIN_LAT or r["site_id"] in sea_out):
                out.add(r["site_id"])
    return out


def ph(seq):
    return ",".join("?" * len(seq))


def prepare_tiers(c):
    """Build the temp tables behind ice_content_profiles_frozen and ice_content_profiles_frozen_inferred on a (read-only) connection.

    t_tier_m   one row per ice-content / moisture measurement (aggregates excluded, as in ice_content_profiles) with two flags
    t_tier_sf  one row per sampling feature: strict (0/1) and mid (0/1, strict or inferred)

    Evidence of the frozen state, wherever the schema holds it (checked against the loaders on 2026-10-13):
      frozen    interval.frozen_state frozen / partially_frozen (the interval of the measurement or of its sample; the Canadian loader
                derives it from the NRC / ASTM D4083 ice codes and the NTGS 'Frozen' column), a permafrost_state measurement on the
                sample or interval that reads frozen, a sample of material MAT_ICE or MAT_CORE (frozen by the vocabulary's definition),
                a sample with an ice form or a cryostructure code (both describe ice in the ground)
      unfrozen  interval.frozen_state unfrozen, or a permafrost_state measurement that reads unfrozen / thawed
    sample.physical_status is NOT used: it records curation (curated, consumed ...), not the state of the ground.

    STRICT, per measurement, only when it has a result (a number, a range, a censored value or a visible-ice class) and the material
    is not stated unfrozen:
      (a) ice itself: a variable of ICE_ITSELF_VARS (a visible-ice class other than none included), or ice_content_unspecified when
          its label does not say moisture / water content;
      (b) any other ice-content variable (water content) on material stated frozen.
    A visible-ice class is a categorical visible_ice_content (value text, no number); 'No visible ice', 'none' or 'nil' is not evidence.

    INFERRED (middle tier, on top of strict): a water-content measurement on a sample that has a depth_below_surface (any length unit
    converted to m), whose frozen state the source does not state either way, taken in a sampling feature whose OWN log has an interval
    stated frozen: the sample's top lies at or below the top of the shallowest such interval (the first frozen interval, taken as the
    permafrost table or frost depth of that borehole), above the top of the first interval stated unfrozen that lies below it, and not
    inside an interval stated unfrozen. The schema has no permafrost-table or active-layer field and no measurement variable for them
    (nothing is attached to a sampling feature as subject), so the first frozen interval is the only record of a depth to frozen ground.
    """
    depth = "CASE unit WHEN 'm' THEN 1.0 WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 END"
    word = lambda col, ws: "(" + " OR ".join(f"lower(trim({col})) LIKE '{w}%'" for w in ws) + ")"
    state = "COALESCE(value_text, value_as_given)"
    frozen_words = word(state, ("frozen", "partially frozen", "partly frozen"))
    unfrozen_words = word(state, ("unfrozen", "thawed", "not frozen", "non-frozen", "nonfrozen"))
    for t in ("t_ps_s", "t_ps_i", "t_sd", "t_iv", "t_pt", "t_unf", "t_base", "t_tier_m0", "t_tier_m", "t_tier_sf"):
        c.execute(f"DROP TABLE IF EXISTS temp.{t}")
    # permafrost_state measured on a sample / on an interval (categorical, verbatim text)
    for tab, key in (("t_ps_s", "sample_id"), ("t_ps_i", "interval_id")):
        c.execute(f"""CREATE TEMP TABLE {tab} AS
                      SELECT {key} AS k, MAX(CASE WHEN {frozen_words} THEN 1 ELSE 0 END) AS frozen,
                             MAX(CASE WHEN {unfrozen_words} THEN 1 ELSE 0 END) AS unfrozen
                      FROM measurement WHERE variable_code = 'permafrost_state' AND aggregate_id IS NULL AND {key} IS NOT NULL
                      GROUP BY {key}""")
        c.execute(f"CREATE INDEX {tab}_k ON {tab}(k)")
    # depths in m: top of every sample (shallowest depth_below_surface), top and bottom of every interval
    c.execute(f"""CREATE TEMP TABLE t_sd AS SELECT sample_id, MIN(COALESCE(top, value) * {depth}) AS d_m FROM position
                  WHERE axis = '{DEPTH_AXIS}' AND sample_id IS NOT NULL AND unit IN ('m', 'cm', 'mm') GROUP BY sample_id""")
    c.execute("CREATE INDEX t_sd_s ON t_sd(sample_id)")
    c.execute(f"""CREATE TEMP TABLE t_iv AS SELECT interval_id, MIN(COALESCE(top, value) * {depth}) AS top_m,
                         MAX(COALESCE(bottom, value) * {depth}) AS bot_m FROM position
                  WHERE axis = '{DEPTH_AXIS}' AND interval_id IS NOT NULL AND unit IN ('m', 'cm', 'mm') GROUP BY interval_id""")
    c.execute("CREATE INDEX t_iv_i ON t_iv(interval_id)")
    # the borehole's own record of a depth to frozen ground: the first interval stated frozen; and the first interval stated
    # unfrozen below it (the frozen zone is not inferred beyond it)
    c.execute("""CREATE TEMP TABLE t_pt AS SELECT i.sf_id AS sf_id, MIN(v.top_m) AS pt_m FROM interval i
                 JOIN t_iv v ON v.interval_id = i.interval_id
                 WHERE i.frozen_state IN ('frozen', 'partially_frozen') AND v.top_m IS NOT NULL GROUP BY i.sf_id""")
    c.execute("CREATE INDEX t_pt_sf ON t_pt(sf_id)")
    c.execute("""CREATE TEMP TABLE t_unf AS SELECT i.sf_id AS sf_id, v.top_m AS top_m, v.bot_m AS bot_m FROM interval i
                 JOIN t_iv v ON v.interval_id = i.interval_id WHERE i.frozen_state = 'unfrozen' AND v.top_m IS NOT NULL""")
    c.execute("CREATE INDEX t_unf_sf ON t_unf(sf_id)")
    # A permafrost table is recorded only where the log shows unfrozen ground ABOVE the first frozen interval (an active
    # layer or thawed zone). A log that is frozen from the surface was drilled in frozen ground and records no table:
    # those boreholes do not feed the inferred tier (coding assistant, 2026-10-13; on the Canada data 9,791 -> about 4,600).
    c.execute("""DELETE FROM t_pt WHERE NOT EXISTS (SELECT 1 FROM t_unf u WHERE u.sf_id = t_pt.sf_id AND u.top_m < t_pt.pt_m)""")
    c.execute("""CREATE TEMP TABLE t_base AS SELECT p.sf_id AS sf_id, MIN(u.top_m) AS base_m FROM t_pt p
                 JOIN t_unf u ON u.sf_id = p.sf_id AND u.top_m > p.pt_m GROUP BY p.sf_id""")
    c.execute("CREATE INDEX t_base_sf ON t_base(sf_id)")
    sf = "COALESCE(s.sf_id, i.sf_id, m.sf_id)"
    iv = "COALESCE(m.interval_id, s.interval_id)"
    vtxt = "lower(trim(COALESCE(m.value_text, m.value_as_given)))"
    c.execute(f"""
        CREATE TEMP TABLE t_tier_m0 AS
        SELECT {sf} AS sf_id, m.sample_id AS sample_id,
          CASE WHEN m.variable_code IN ({ph(ICE_ITSELF_VARS)}) THEN 1
               WHEN m.variable_code = 'ice_content_unspecified'
                    AND lower(COALESCE(m.variable_as_given, '')) NOT LIKE '%moisture%'
                    AND lower(COALESCE(m.variable_as_given, '')) NOT LIKE '%water content%' THEN 1
               ELSE 0 END AS ice_itself,
          CASE WHEN m.value_num IS NOT NULL OR m.value_low IS NOT NULL OR m.censoring <> 'none' THEN 1 ELSE 0 END AS has_value,
          CASE WHEN m.variable_code = 'visible_ice_content' AND m.value_num IS NULL AND m.value_low IS NULL
                    AND m.censoring = 'none' AND m.value_text IS NOT NULL THEN 1 ELSE 0 END AS is_class,
          CASE WHEN {vtxt} LIKE 'no visible%' OR {vtxt} IN ('none', 'nil', 'no', 'na', 'n/a', 'not visible') THEN 1 ELSE 0 END AS class_none,
          CASE WHEN i.frozen_state IN ('frozen', 'partially_frozen') OR COALESCE(p1.frozen, 0) = 1 OR COALESCE(p2.frozen, 0) = 1
                    OR s.material_type_code IN ({ph(FROZEN_MATERIALS)}) OR s.ice_form_code IS NOT NULL
                    OR s.cryostructure_code IS NOT NULL THEN 1 ELSE 0 END AS st_frozen,
          CASE WHEN i.frozen_state = 'unfrozen' OR COALESCE(p1.unfrozen, 0) = 1 OR COALESCE(p2.unfrozen, 0) = 1 THEN 1 ELSE 0 END AS st_unfrozen,
          sd.d_m AS d_m, pt.pt_m AS pt_m, bs.base_m AS base_m,
          CASE WHEN sd.d_m IS NOT NULL AND EXISTS (SELECT 1 FROM t_unf u WHERE u.sf_id = {sf} AND sd.d_m >= u.top_m
                    AND sd.d_m < COALESCE(u.bot_m, u.top_m)) THEN 1 ELSE 0 END AS in_unf
        FROM measurement m
        LEFT JOIN sample s   ON s.sample_id = m.sample_id
        LEFT JOIN interval i ON i.interval_id = {iv}
        LEFT JOIN t_ps_s p1  ON p1.k = m.sample_id
        LEFT JOIN t_ps_i p2  ON p2.k = {iv}
        LEFT JOIN t_sd sd    ON sd.sample_id = m.sample_id
        LEFT JOIN t_pt pt    ON pt.sf_id = {sf}
        LEFT JOIN t_base bs  ON bs.sf_id = {sf}
        WHERE m.aggregate_id IS NULL AND m.variable_code IN ({ph(ICE_CONTENT_VARS)}) AND {sf} IS NOT NULL""",
        ICE_ITSELF_VARS + FROZEN_MATERIALS + ICE_CONTENT_VARS)
    c.execute("""
        CREATE TEMP TABLE t_tier_m AS
        SELECT sf_id,
          CASE WHEN st_unfrozen = 1 THEN 0
               WHEN is_class = 1 THEN 1 - class_none
               WHEN has_value = 0 THEN 0
               WHEN ice_itself = 1 OR st_frozen = 1 THEN 1
               ELSE 0 END AS strict,
          CASE WHEN st_unfrozen = 0 AND st_frozen = 0 AND ice_itself = 0 AND has_value = 1 AND sample_id IS NOT NULL
                    AND d_m IS NOT NULL AND pt_m IS NOT NULL AND d_m >= pt_m AND (base_m IS NULL OR d_m < base_m)
                    AND in_unf = 0 THEN 1 ELSE 0 END AS inferred
        FROM t_tier_m0""")
    c.execute("""CREATE TEMP TABLE t_tier_sf AS
                 SELECT sf_id, MAX(strict) AS strict, MAX(CASE WHEN strict = 1 OR inferred = 1 THEN 1 ELSE 0 END) AS mid
                 FROM t_tier_m GROUP BY sf_id""")
    c.execute("CREATE INDEX t_tier_sf_sf ON t_tier_sf(sf_id)")


def all_counts(c):
    """Every loaded record, exactly as before the scope check."""
    one = lambda sql, args=(): c.execute(sql, args).fetchone()[0]

    # Every measurement resolves to a sampling feature through its sample, its interval or itself.
    sf_of_meas = """
        SELECT COALESCE(s.sf_id, i.sf_id, m.sf_id) AS sf_id, m.sample_id, m.variable_code
        FROM measurement m
        LEFT JOIN sample s   ON s.sample_id = m.sample_id
        LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)
        WHERE m.aggregate_id IS NULL
    """
    sample_level = "aggregate_id IS NULL AND variable_code NOT IN (SELECT code FROM vocab_term WHERE slot='variable' AND family='meta')"

    totals = {
        # physical samples: an ice / pore-water subsample linked to its sediment sample (parent_sample_id, authors' decision 2c of
        # 2026-10-24) is the same physical sample and is not counted again
        "samples": one("SELECT COUNT(*) FROM sample WHERE parent_sample_id IS NULL"),
        "sampling_features": one("SELECT COUNT(*) FROM sampling_feature WHERE sf_type_code <> 'literature_site_record'"),
        "sites": one("SELECT COUNT(*) FROM site"),
        "measurements": one(f"SELECT COUNT(*) FROM measurement WHERE {sample_level}"),
        "summary_values": one("SELECT COUNT(*) FROM measurement WHERE aggregate_id IS NOT NULL"),
        "sources": one("SELECT COUNT(*) FROM source"),
        "families": one(f"""SELECT COUNT(DISTINCT v.family) FROM measurement m
                            JOIN vocab_term v ON v.slot='variable' AND v.code=m.variable_code
                            WHERE m.aggregate_id IS NULL AND v.family <> 'meta'"""),
    }
    prepare_tiers(c)
    metrics = {
        "ice_content_profiles": one(
            f"SELECT COUNT(DISTINCT sf_id) FROM ({sf_of_meas}) WHERE sf_id IS NOT NULL AND variable_code IN ({ph(ICE_CONTENT_VARS)})",
            ICE_CONTENT_VARS),
        "ice_content_profiles_frozen": one("SELECT COUNT(*) FROM t_tier_sf WHERE strict = 1"),
        "ice_content_profiles_frozen_inferred": one("SELECT COUNT(*) FROM t_tier_sf WHERE mid = 1"),
        "sites_all": totals["sites"],
        "tabular_ice_sites": one(
            f"""SELECT COUNT(DISTINCT site_id) FROM (
                  SELECT f.site_id FROM sample s JOIN sampling_feature f ON f.sf_id = s.sf_id
                  WHERE s.ice_form_code IN ({ph(TABULAR_ICE_FORMS)})
                  UNION
                  SELECT COALESCE(a.site_id, f.site_id) FROM aggregate a LEFT JOIN sampling_feature f ON f.sf_id = a.sf_id
                  WHERE a.ice_form_code IN ({ph(TABULAR_ICE_FORMS)}))
                WHERE site_id IS NOT NULL""",
            TABULAR_ICE_FORMS + TABULAR_ICE_FORMS),
        "hg_observations": one(
            f"SELECT COUNT(*) FROM measurement WHERE aggregate_id IS NULL AND variable_code IN ({ph(HG_VARS)})", HG_VARS),
        "toc_samples": one(
            f"SELECT COUNT(DISTINCT sample_id) FROM measurement WHERE aggregate_id IS NULL AND sample_id IS NOT NULL AND variable_code IN ({ph(TOC_VARS)})",
            TOC_VARS),
        "isotope_samples": one(
            f"SELECT COUNT(DISTINCT sample_id) FROM measurement WHERE aggregate_id IS NULL AND sample_id IS NOT NULL AND variable_code IN ({ph(ISOTOPE_VARS)})",
            ISOTOPE_VARS),
    }
    return totals, metrics


# ----------------------------------------------------------------------------------------------- scope
def read_scope(path):
    """scope_sources.csv -> {source_id: scope}; scope_sampling_features.csv next to it -> {sf_id: scope}."""
    src, sf = {}, {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            src[r["source_id"]] = r["scope"]
    sf_path = path.with_name("scope_sampling_features.csv")
    if sf_path.exists():
        with open(sf_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                sf[r["sf_id"]] = r["scope"]
    return src, sf


def merge_scopes(scopes, pf_wins=False):
    """Several sources (or sampling features) speak about one thing. A decisive answer beats 'unclear'. Two different
    decisive answers: permafrost against non-permafrost is a conflict (unclear; for a SITE permafrost wins, one
    permafrost sample is enough), lake against marine against other is simply 'other' (not permafrost, no single kind)."""
    d = {s for s in scopes if s != "unclear"}
    if not d:
        return "unclear"
    if len(d) == 1:
        return next(iter(d))
    if PF in d:
        return PF if pf_wins else "unclear"
    return "other"


def prepare_scope(c, src_scope, sf_override, sample_scope=None):
    """Create the temp tables t_src_scope, t_sf_scope, t_site_scope, t_sample_scope and the view v_meas on a read-only connection.
    A sample with its own scope (scope_samples.csv) is counted under the pseudo sampling feature 'outscope:<scope>'."""
    sample_scope = read_sample_scope() if sample_scope is None else sample_scope
    c.execute("CREATE TEMP TABLE t_sample_scope (sample_id TEXT PRIMARY KEY, scope TEXT, pseudo_sf TEXT)")
    c.executemany("INSERT INTO t_sample_scope VALUES (?,?,?)", [(k, v, "outscope:" + v) for k, v in sample_scope.items()])
    c.execute("CREATE TEMP VIEW v_meas AS SELECT m.measurement_id, m.sample_id, m.aggregate_id, m.variable_code, m.source_id, "
              "COALESCE(ss.pseudo_sf, s.sf_id, i.sf_id, m.sf_id) AS sf_id FROM measurement m "
              "LEFT JOIN sample s ON s.sample_id = m.sample_id "
              "LEFT JOIN t_sample_scope ss ON ss.sample_id = m.sample_id "
              "LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)")
    sources = [r[0] for r in c.execute("SELECT source_id FROM source")]
    missing = [s for s in sources if s not in src_scope]
    full_src = {s: src_scope.get(s, "unclear") for s in sources}
    pairs = c.execute("""SELECT DISTINCT source_id, sf_id FROM v_meas WHERE sf_id IS NOT NULL
                         UNION SELECT o.source_id, s.sf_id FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id
                                WHERE o.entity_kind = 'sample'
                         UNION SELECT source_id, entity_id FROM occurrence WHERE entity_kind = 'sampling_feature'
                         UNION SELECT source_id, sf_id FROM interval""").fetchall()
    by_sf = {}
    for sid, sf in pairs:
        by_sf.setdefault(sf, set()).add(full_src.get(sid, "unclear"))
    site_of = dict(c.execute("SELECT sf_id, site_id FROM sampling_feature").fetchall())
    sf_scope, conflicts = {}, 0
    for sf in site_of:
        if sf in sf_override:
            sf_scope[sf] = sf_override[sf]
        else:
            sc = by_sf.get(sf, set())
            conflicts += len(sc - {"unclear"}) > 1
            sf_scope[sf] = merge_scopes(sc)
    # a sampling feature all of whose samples are out of scope takes their scope (e.g. a pond-water station)
    smp_sf = {}
    for smp, sf in c.execute("SELECT sample_id, sf_id FROM sample"):
        smp_sf.setdefault(sf, []).append(sample_scope.get(smp))
    for sf, lst in smp_sf.items():
        if sf in sf_scope and lst and all(lst) and sf not in sf_override:
            sf_scope[sf] = merge_scopes(lst)
    outside = read_outside_extent(c=c)
    for sf, site in site_of.items():          # outside the Obu extent beats every other scope (decision of the authors, 2026-10-13)
        if site in outside:
            sf_scope[sf] = "outside_extent"
    site_scopes = {}
    for sf, site in site_of.items():
        site_scopes.setdefault(site, []).append(sf_scope[sf])
    for site_id, src in c.execute("SELECT entity_id, source_id FROM occurrence WHERE entity_kind = 'site'"):
        if site_id not in site_scopes:
            site_scopes.setdefault(site_id, []).append(full_src.get(src, "unclear"))
    site_scope = {k: merge_scopes(v, pf_wins=True) for k, v in site_scopes.items()}
    for site in outside:
        site_scope[site] = "outside_extent"
    for (t, col) in (("t_src_scope", "source_id"), ("t_sf_scope", "sf_id"), ("t_site_scope", "site_id")):
        c.execute(f"CREATE TEMP TABLE {t} ({col} TEXT PRIMARY KEY, scope TEXT)")
    c.executemany("INSERT INTO t_src_scope VALUES (?,?)", full_src.items())
    c.executemany("INSERT INTO t_sf_scope VALUES (?,?)", list(sf_scope.items()) +
                  [("outscope:" + v, v) for v in sorted(set(sample_scope.values()))])
    c.executemany("INSERT INTO t_site_scope VALUES (?,?)", site_scope.items())
    return {"sources_in_scope_file": len(src_scope), "sources_in_database": len(sources),
            "sources_missing_from_scope_file": len(missing), "sampling_feature_rows_used": len(sf_override),
            "sampling_features_whose_sources_disagree": conflicts,
            "sampling_features_without_any_source_link": sum(1 for sf in site_of if sf not in by_sf and sf not in sf_override),
            "samples_with_their_own_scope": len(sample_scope)}


def scoped_counts(c, scopes):
    """The same totals and metrics for the records whose scope is in `scopes` (a tuple of scope names)."""
    S = ph(scopes)
    one = lambda sql, args=(): c.execute(sql, tuple(args)).fetchone()[0]
    sf_sc = "COALESCE(x.scope, 'unclear')"
    agg_sc = "COALESCE(xs.scope, xt.scope, xr.scope, 'unclear')"
    agg_join = ("LEFT JOIN t_sf_scope xs ON xs.sf_id = a.sf_id LEFT JOIN t_site_scope xt ON xt.site_id = a.site_id "
                "LEFT JOIN t_src_scope xr ON xr.source_id = a.source_id")
    meta = "SELECT code FROM vocab_term WHERE slot='variable' AND family='meta'"
    mv = "FROM v_meas m LEFT JOIN t_sf_scope x ON x.sf_id = m.sf_id"
    totals = {
        "samples": one(f"SELECT COUNT(*) FROM sample s LEFT JOIN t_sample_scope ss ON ss.sample_id = s.sample_id "
                       f"LEFT JOIN t_sf_scope x ON x.sf_id = COALESCE(ss.pseudo_sf, s.sf_id) WHERE s.parent_sample_id IS NULL AND {sf_sc} IN ({S})",
                       scopes),
        "sampling_features": one(f"SELECT COUNT(*) FROM sampling_feature f LEFT JOIN t_sf_scope x ON x.sf_id = f.sf_id "
                                 f"WHERE f.sf_type_code <> 'literature_site_record' AND {sf_sc} IN ({S})", scopes),
        "sites": one(f"SELECT COUNT(*) FROM site st LEFT JOIN t_site_scope x ON x.site_id = st.site_id "
                     f"WHERE {sf_sc} IN ({S})", scopes),
        "measurements": one(f"SELECT COUNT(*) {mv} WHERE m.aggregate_id IS NULL AND m.variable_code NOT IN ({meta}) "
                            f"AND {sf_sc} IN ({S})", scopes),
        "summary_values": one(f"SELECT COUNT(*) FROM measurement m JOIN aggregate a ON a.aggregate_id = m.aggregate_id "
                              f"{agg_join} WHERE {agg_sc} IN ({S})", scopes),
        "sources": one(f"SELECT COUNT(*) FROM source s LEFT JOIN t_src_scope x ON x.source_id = s.source_id "
                       f"WHERE {sf_sc} IN ({S})", scopes),
        "families": one(f"""SELECT COUNT(DISTINCT v.family) {mv}
                            JOIN vocab_term v ON v.slot='variable' AND v.code=m.variable_code
                            WHERE m.aggregate_id IS NULL AND v.family <> 'meta' AND {sf_sc} IN ({S})""", scopes),
    }
    tier = f"FROM t_tier_sf t LEFT JOIN t_sf_scope x ON x.sf_id = t.sf_id WHERE {sf_sc} IN ({S})"
    metrics = {
        "ice_content_profiles": one(
            f"SELECT COUNT(DISTINCT m.sf_id) {mv} WHERE m.aggregate_id IS NULL AND m.sf_id IS NOT NULL "
            f"AND m.variable_code IN ({ph(ICE_CONTENT_VARS)}) AND {sf_sc} IN ({S})", ICE_CONTENT_VARS + scopes),
        "ice_content_profiles_frozen": one(f"SELECT COUNT(*) {tier} AND t.strict = 1", scopes),
        "ice_content_profiles_frozen_inferred": one(f"SELECT COUNT(*) {tier} AND t.mid = 1", scopes),
        "sites_all": totals["sites"],
        "tabular_ice_sites": one(
            f"""SELECT COUNT(DISTINCT site_id) FROM (
                  SELECT f.site_id FROM sample s JOIN sampling_feature f ON f.sf_id = s.sf_id
                  LEFT JOIN t_sample_scope ss ON ss.sample_id = s.sample_id
                  LEFT JOIN t_sf_scope x ON x.sf_id = COALESCE(ss.pseudo_sf, s.sf_id)
                  WHERE s.ice_form_code IN ({ph(TABULAR_ICE_FORMS)}) AND {sf_sc} IN ({S})
                  UNION
                  SELECT COALESCE(a.site_id, f.site_id) FROM aggregate a LEFT JOIN sampling_feature f ON f.sf_id = a.sf_id
                  {agg_join}
                  WHERE a.ice_form_code IN ({ph(TABULAR_ICE_FORMS)}) AND {agg_sc} IN ({S}))
                WHERE site_id IS NOT NULL""",
            TABULAR_ICE_FORMS + scopes + TABULAR_ICE_FORMS + scopes),
        "hg_observations": one(
            f"SELECT COUNT(*) {mv} WHERE m.aggregate_id IS NULL AND m.variable_code IN ({ph(HG_VARS)}) AND {sf_sc} IN ({S})",
            HG_VARS + scopes),
        "toc_samples": one(
            f"SELECT COUNT(DISTINCT m.sample_id) {mv} WHERE m.aggregate_id IS NULL AND m.sample_id IS NOT NULL "
            f"AND m.variable_code IN ({ph(TOC_VARS)}) AND {sf_sc} IN ({S})", TOC_VARS + scopes),
        "isotope_samples": one(
            f"SELECT COUNT(DISTINCT m.sample_id) {mv} WHERE m.aggregate_id IS NULL AND m.sample_id IS NOT NULL "
            f"AND m.variable_code IN ({ph(ISOTOPE_VARS)}) AND {sf_sc} IN ({S})", ISOTOPE_VARS + scopes),
    }
    return {"totals": totals, "metrics": metrics}


ADDITIVE = ("samples", "sampling_features", "sites", "measurements", "summary_values", "sources")


# ------------------------------------------------------------------------------------- unique (physical) entities
UNIQUE_DEFINITION = (
    "Unique counts (hpc/linkage.py, 2026-10-13): the same totals after collapsing every certain or probable same_as assertion into one physical "
    "entity (connected components of the identity graph, per level: sample, sampling feature, site). Nothing is merged in the database; "
    "this is a count. 'sampling_features' excludes literature_site_record placeholders, as in totals. Per asserter and pair the latest "
    "assertion row counts; possible links never collapse anything. In a scope block a physical entity counts once, in the scope its members "
    "agree on (permafrost against non-permafrost = unclear; for a site, one permafrost member is enough), so unique counts add up over scopes.")
UNIQUE_KINDS = (("sample", "sample", "sample_id", "samples"), ("sampling_feature", "sampling_feature", "sf_id", "sampling_features"),
                ("site", "site", "site_id", "sites"))


def same_as_edges(c):
    """Certain / probable same_as edges that hold now, per level: {kind: set(frozenset({a, b}))}. For each asserter and pair the LATEST
    row counts (a rule that lowers a class later replaces its earlier row); any asserter's certain or probable row is enough."""
    latest = {}
    for kind, a, b, conf, by in c.execute(
            "SELECT entity_kind, a_id, b_id, confidence, asserted_by FROM identity_assertion WHERE relation = 'same_as' "
            "AND entity_kind IN ('sample', 'sampling_feature', 'site') ORDER BY asserted_on, rowid"):
        latest[(by, kind, frozenset((a, b)))] = conf
    edges = {k[0]: set() for k in UNIQUE_KINDS}
    for (by, kind, pair), conf in latest.items():
        if conf in ("certain", "probable") and len(pair) == 2:
            edges[kind].add(pair)
    return edges


def unique_components(c):
    """{kind: [member lists of two or more existing entities]}; literature_site_record placeholders are left out of the sampling-feature
    components (totals do not count them either)."""
    edges = same_as_edges(c)
    comps = {}
    for kind, table, col, _ in UNIQUE_KINDS:
        members = sorted({x for p in edges[kind] for x in p})
        exists = set()
        for i in range(0, len(members), 500):
            ch = members[i:i + 500]
            exists.update(r[0] for r in c.execute(f"SELECT {col} FROM {table} WHERE {col} IN ({ph(ch)})", ch))
            if kind == "sampling_feature":
                exists.difference_update(r[0] for r in c.execute(
                    f"SELECT sf_id FROM sampling_feature WHERE sf_type_code = 'literature_site_record' AND sf_id IN ({ph(ch)})", ch))
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for pair in edges[kind]:
            a, b = tuple(pair)
            if a in exists and b in exists:
                parent[find(a)] = find(b)
        groups = {}
        for x in list(parent):
            groups.setdefault(find(x), []).append(x)
        comps[kind] = [sorted(m) for m in groups.values() if len(m) >= 2]
    return comps


def unique_overall(c, comps):
    """Totals (as in all_counts) and the same totals with every component counted once."""
    one = lambda sql: c.execute(sql).fetchone()[0]
    total = {"samples": one("SELECT COUNT(*) FROM sample WHERE parent_sample_id IS NULL"),
             "sampling_features": one("SELECT COUNT(*) FROM sampling_feature WHERE sf_type_code <> 'literature_site_record'"),
             "sites": one("SELECT COUNT(*) FROM site")}
    collapsed = {key: sum(len(m) - 1 for m in comps[kind]) for kind, _, _, key in UNIQUE_KINDS}
    out = {key: total[key] - collapsed[key] for key in total}
    out.update({"collapsed": collapsed, "components_of_two_or_more": {key: len(comps[kind]) for kind, _, _, key in UNIQUE_KINDS},
                "largest_component": {key: max([len(m) for m in comps[kind]] or [1]) for kind, _, _, key in UNIQUE_KINDS},
                "same_as_links_used": sum(len(m) - 1 for kind in comps for m in comps[kind]) if comps else 0})
    return out


def unique_by_scope(c, comps, by):
    """Unique counts per scope: entities outside every component count where they are; a component counts once, in the scope its members
    agree on (merge_scopes). Needs the temp tables of prepare_scope. by = {scope: {'totals': ...}}."""
    sf_scope = dict(c.execute("SELECT sf_id, scope FROM t_sf_scope"))
    site_scope = dict(c.execute("SELECT site_id, scope FROM t_site_scope"))
    out = {sc: {"samples": 0, "sampling_features": 0, "sites": 0} for sc in SCOPES}
    for kind, table, col, key in UNIQUE_KINDS:
        members = [x for m in comps[kind] for x in m]
        own = {}
        if kind == "sampling_feature":
            own = {x: sf_scope.get(x, "unclear") for x in members}
        elif kind == "site":
            own = {x: site_scope.get(x, "unclear") for x in members}
        else:
            for i in range(0, len(members), 500):
                ch = members[i:i + 500]
                for sid, sf, own_sc in c.execute(f"SELECT s.sample_id, s.sf_id, ss.scope FROM sample s LEFT JOIN t_sample_scope ss "
                                                 f"ON ss.sample_id = s.sample_id WHERE s.sample_id IN ({ph(ch)})", ch):
                    own[sid] = own_sc or sf_scope.get(sf, "unclear")
        n_members = {sc: 0 for sc in SCOPES}
        n_comp = {sc: 0 for sc in SCOPES}
        for m in comps[kind]:
            scopes = [own.get(x, "unclear") for x in m]
            for sc in scopes:
                n_members[sc] += 1
            n_comp[merge_scopes(scopes, pf_wins=(kind == "site"))] += 1
        for sc in SCOPES:
            out[sc][key] = by[sc]["totals"][key] - n_members[sc] + n_comp[sc]
    return out


def db_counts(db_path, scope_path=None):
    """-> totals, metrics (all loaded), scoped (dict or None), scope note."""
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    totals, metrics = all_counts(c)
    scoped, note = None, "no scope file: run hpc/scope_check.py (scope_sources.csv)"
    if scope_path is not None and Path(scope_path).exists():
        src_scope, sf_override = read_scope(Path(scope_path))
        basis = prepare_scope(c, src_scope, sf_override)
        by = {sc: scoped_counts(c, (sc,)) for sc in SCOPES}
        excluded = scoped_counts(c, EXCLUDED)
        excluded["by_scope"] = {sc: by[sc] for sc in EXCLUDED}
        try:
            comps = unique_components(c)
            uq = unique_by_scope(c, comps, by)
            uq_total = unique_overall(c, comps)
            uq_check = {k: {"all_loaded_unique": uq_total[k], "sum_of_scopes": sum(uq[sc][k] for sc in SCOPES)}
                        for k in ("samples", "sampling_features", "sites") if sum(uq[sc][k] for sc in SCOPES) != uq_total[k]}
            unique_scoped = {PF: uq[PF], "unclear": uq["unclear"],
                             "excluded_non_permafrost": {k: sum(uq[sc][k] for sc in EXCLUDED) for k in ("samples", "sampling_features", "sites")},
                             "by_scope": uq, "partition_check": {"ok": not uq_check, "differences": uq_check}}
        except sqlite3.Error as e:                      # an older database without identity_assertion
            unique_scoped = {"error": f"{type(e).__name__}: {e}"}
        check = {}
        for k in ADDITIVE:
            s = sum(by[sc]["totals"][k] for sc in SCOPES)
            if s != totals[k]:
                check[k] = {"all_loaded": totals[k], "sum_of_scopes": s}
        scoped = {"basis": {**basis, "scope_file": str(scope_path), "scope_file_modified":
                            datetime.fromtimestamp(Path(scope_path).stat().st_mtime, timezone.utc).replace(microsecond=0).isoformat(),
                            "rule": "scope of a sampling feature = its own row, else the sources that measured it (a decisive "
                                    "answer beats unclear; permafrost against non-permafrost = unclear); a site is permafrost "
                                    "when any of its sampling features is; unlisted = unclear"},
                  PF: by[PF], "unclear": by["unclear"], "excluded_non_permafrost": excluded,
                  "sources_by_scope": {sc: by[sc]["totals"]["sources"] for sc in SCOPES},
                  "partition_check": {"ok": not check, "differences": check},
                  "unique": unique_scoped}
        note = None
    c.close()
    return totals, metrics, scoped, note


def csv_rows(path):
    """Data rows in a CSV that an agent may still be writing; None if absent or unreadable."""
    if not path.exists():
        return None
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            return max(sum(1 for _ in csv.reader(f)) - 1, 0)
    except (OSError, csv.Error):
        return None


def pipeline_counts():
    p = {
        "datasets_inventoried": csv_rows(ROOT / "harvest_databases" / "inventory.csv"),
        "papers_indexed": csv_rows(ROOT / "harvest_literature" / "inventory.csv"),
        "russian_grey_documents": csv_rows(ROOT / "harvest_grey_ru" / "inventory.csv"),
        "ipa_report_papers": csv_rows(ROOT / "harvest_ipa_reports" / "papers.csv"),
        "icop_papers": csv_rows(ROOT / "harvest_icop" / "icop_papers.csv"),
        "catalogue_master": csv_rows(ROOT / "harvest_catalogues" / "master_inventory.csv"),
    }
    return {k: v for k, v in p.items() if v is not None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--stage", default="Schema test set: 9 example bundles from published sources")
    ap.add_argument("--scope", default=str(DEFAULT_SCOPE), help="scope_sources.csv written by hpc/scope_check.py")
    ap.add_argument("--no-scope", action="store_true", help="report only the all-loaded numbers")
    ap.add_argument("--out", default=str(OUT), help="where to write the JSON (default dashboard/counts.json)")
    args = ap.parse_args()
    db = Path(args.db)
    if not db.exists():
        sys.exit(f"database not found: {db}")
    totals, metrics, scoped, note = db_counts(db, None if args.no_scope else args.scope)
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        unique = unique_overall(c, unique_components(c))
        c.close()
    except sqlite3.Error as e:                          # a database without identity_assertion: no unique counts
        unique = {"error": f"{type(e).__name__}: {e}"}
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    out = {
        "updated_at": now,
        "stage": args.stage,
        "db_file": db.relative_to(ROOT).as_posix() if db.is_relative_to(ROOT) else db.name,
        "totals": totals,
        "unique": unique,
        "metrics": metrics,
        "definitions": TIER_DEFINITIONS,
        "unique_definition": UNIQUE_DEFINITION,
        "scoped": scoped,
        "pipeline": pipeline_counts(),
    }
    if note:
        out["scoped_note"] = note
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
