# Presentation and export strategy

Users reach the data along three paths: **where** (map / site), **what** (ice type, material,
measurement family, variable) and **which record** (a sample with all its datasets). All three run
on SQL views (`ddl/views.sql`), so a web portal, QGIS and Python see the same thing.

## Query surface (views)

| View | Answers | Notes |
|---|---|---|
| `v_site_inventory` | map layer: sites with number of features, samples and aggregates, the measurement families present, ice types, location uncertainty, literature-only flag | draw each site with its `location_uncertainty_m` as a circle. A 0.1-degree literature site must not look like a GPS point. |
| `site`, `sampling_feature` | GeoPackage point layers (QGIS opens them directly) | |
| `v_sample_context` | one row per sample: label, material, ice type, feature, site, lat/lon + uncertainty, depth/elevation/distance, `n_sources`, `n_measurements` | the main search result table |
| `v_sample_sources` | which datasets/papers carry each sample (the cross-dataset join) | E3: 35 samples sit in two PANGAEA datasets |
| `v_feature_families` | per core/exposure: families present, n values, n sources, DOIs | E2 BK-8: 6 measurement families. With assemblages (pollen, DNA) and series (grain size, incubation) the core joins 6 sources. |
| `v_measurement_long` | every value with subject, family, statistic, as-given and normalised value, censoring, qc flag, source DOI and locator, method | basis of all exports |
| `v_plot_points` | plot-ready points. The axis is chosen from the sampling-feature type. | see below |
| `v_qc_open` | open QC issues | shown next to the data, never hidden |

Example queries:
```sql
-- ice wedges with d18O, by site, with how many sources back them
SELECT site_name, COUNT(*) AS n, MIN(n_sources), MAX(n_sources)
FROM v_sample_context WHERE ice_type_code = 'ice_wedge' GROUP BY site_name;
-- everything known about one core, across datasets
SELECT family, n_values, n_sources, source_dois FROM v_feature_families WHERE sf_label = 'BK-8';
-- one sample's values from every dataset, provenance first
SELECT variable_code, value_as_given, unit_as_given, value_norm, unit_norm, qc_flag, source_doi, source_locator
FROM v_measurement_long WHERE subject_id = :sample_id;
```

## Plot rules (implemented in `tools/plot_examples.py`; figures in `out/figures/`)
1. **The data pick the axis.** Cores, boreholes and pits plot against depth below surface.
   Exposures, vertical transects and slump faces plot against elevation a.s.l. when it is given.
   Horizontal transects plot against distance, or against sequence index when no distance
   exists. This is `v_plot_points.plot_axis`; the plotting code does not decide.
   - `bk8_depth_profile.png`: water d18O and TOC vs depth. Unit 4 (ice wedge) is shaded. The
     water samples are pore water in sediment and wedge-ice meltwater in unit 4.
   - `mkh3_transect.png`: d18O and EC vs distance. Two panels, never a dual axis. The x-axis
     label states that distance is INFERRED from sample numbers.
   - `duvanny_yar_face.png`: d18O vs elevation. The axis label gives the depth relation.
2. **No line across a gap.** A line is broken where positions jump by more than 1 m, so it never
   implies data through an unsampled stretch (BK-8 3.4-8.35 m).
3. **Positions that are not as given look different.** Inferred and derived positions, and
   positions inherited from a parent sample, are flagged in the view (`axes_present`,
   `position_inherited`). The UI should draw them with open markers or a dashed line.
4. **Conflicts are drawn, not resolved.** In E2, TOC from 847262 (segment midpoints) and from the
   GFZ subsamples (867979, at their own depths) are plotted together. The figure caption states
   the 0.05-0.28 m depth disagreement.
5. **Aggregates are drawn as ranges** (min-max bar with mean tick, or mean +- sd) at their
   feature or interval, never as sample points. An aggregate with `all_members_linked` is hidden
   when its members are shown.
6. **Censored values** are drawn at the detection limit with a distinct marker, never as the
   number. Questionable values (`qc_flag`) get a marker plus the QC note on hover.

## Exports (`python -m gidb.exports <gpkg> <dir>`; output in `out/exports/`)

| Export | File | Format followed | Notes |
|---|---|---|---|
| PANGAEA-style flat table | `pangaea_flat/<feature>.tab` | PANGAEA textfile layout (header block, Event / Parameter(s) / License, tab-separated matrix) | one column per (variable, unit, lab, method); `<x` censoring and `?` questionable prefixes as on wiki.pangaea.de/wiki/Quality_flag. Values use the normalised unit, and `value_as_given` where the conversion is the identity. |
| InICE ice content | `inice_ice_content.csv` | **proposed** - InICE has published no data sheet (its application PDF defines no fields) | point or interval, lat/lon + uncertainty, depth top/bottom/mid, variable (gravimetric dry basis, volumetric, visible ice %, ...), value or range, derived flag. The exact dry -> wet-basis re-expression is added as a flagged derived row. |
| IGSN registration batch | `igsn_fair_samples_batch.csv`, `igsn_datacite_drafts.NOT_SENT.json` | GFZ FAIR SAMPLES Template v2.0 column names; DataCite 4.7 JSON:API | see `ID_POLICY.md`; nothing is sent |
| Carbon (ISCN / NCSCD-style) | `carbon_iscn3_layer.csv`, `carbon_palmtag2022_sample.csv` | ISCN3 layer column names (with units in the names); Palmtag et al. 2022 sample-data column names | layers need top AND bottom, so point-depth samples are skipped and counted. Re-reported values (`same_result_as` a-side) are excluded. 14C on a dated child fraction is reported on its parent layer. |
| PermHg soil | `permhg_soil_hg.csv` | PermHg V1.0 `soil_hg_template.csv`, 34 columns, -999 / NA | RHgC = STHg / (SOC x 10). That formula matches 2303 of 2482 PermHg soil rows; the rest are concentrated in 5 of 29 papers. |
| Release package | `datapackage/` | Frictionless Tabular Data Package, CSV + Parquet per table | validates with frictionless 5.19.1 (26 resources) |

## Portal (proposal; hosting is a authors' decision)
- **Map page:** `v_site_inventory` as clustered points with uncertainty circles. Filters in one row:
  family, ice type, material, variable, age range, and "has individual samples / aggregates only".
- **Site page:** list of sampling features. For each feature, the families present
  (`v_feature_families`), the auto-chosen profile/transect plot, and its aggregates.
- **Sample page:** context, the sample tree (parent / children), every occurrence as given (a
  "how each source describes this sample" table), all values with provenance and QC, and
  identity assertions with their conflicts.
- **Download** any selection in the six formats above. Each file carries the source citations
  and licences of its rows.
