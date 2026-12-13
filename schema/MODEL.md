# PSDB data model (schema v0.2.0)

The permafrost sample database (PSDB) keeps the **physical sample** as its unit. It also keeps
the spatial context that sample sits in, every measurement made on it, and every source that
mentions it. The authoritative definition is `ddl/schema.sql`. This file explains the design, and
`jsonschema/record_bundle.schema.json` is generated from the DDL.

## 1. Entities

```
site                       named locality, best point, location accuracy REQUIRED
 └─ sampling_feature       exposure / core / borehole / transect / pit / ice body / grab locality
     │                     (= PANGAEA event = OMS SpatialSample); can nest; declares its zero points
     ├─ interval           described stretch: cryostratigraphic unit, lithology, NRC ice code, core segment
     └─ sample             physical material (= OMS MaterialSample = IGSN object); tree via parent_sample_id
         └─ sample ...     subsample / split / aliquot / extract (pore water, meltwater) / dated fraction
position                   0..n per sample or interval, each on a declared axis, as_given | derived | inferred
measurement                one value (or range, or censored value) on a sample | interval | feature | aggregate
assemblage + taxon_count   taxon x count results: pollen, macrofossils, sedaDNA MOTUs, 16S ...
series + series_point      curves on one sample: grain-size distributions, sieve curves, incubation series
external_record            link-out to ENA/SRA/BioSample/EPIC...; sequences are never stored
age_assignment             interpreted ages: calibrated 14C, model ages, stratigraphic names
aggregate (+ members)      published statistics over a population ("mean of 23 samples"), a record type of its own
occurrence                 one appearance of an entity in one source, everything AS GIVEN
identity_assertion         why two records are the same / part of / located within / the same result
source, source_citation    dataset / article / report; compilation -> cited original
method, organization, person, campaign, agent_role, alternate_identifier, qc_issue, vocab_term
```

### How the shapes fit (all proven by `examples/`)

| Shape | Encoding | Example bundle |
|---|---|---|
| Grab sample, one point, maybe no depth | `sampling_feature(grab_locality / ice_body)` with one `sample` and **no position row**. Absence is not zero. | E1 Kay Point ice wedge |
| Core with a continuous log and subsamples | `sampling_feature(core)`. Logs are `interval`s (units contain segments). The bulk `sample` per segment has children: a pore-water/meltwater extract, GFZ subsamples, pollen and DNA drill subsamples, and a dated fraction. | E2 BK-8 |
| Ice-wedge transect | `sampling_feature(transect_horizontal)` under the wedge (`ice_body`). Positions use `distance_along_transect` and `sequence_index`, marked **inferred** when only sample numbers exist. | E3 MKh-3 |
| Exposure face, vertical | `sampling_feature(exposure)` > `transect_vertical`. Each sample has elevation **and** depth, both as given. | E4 Duvanny Yar |
| Massive-ice body on a slump face | `sampling_feature(thaw_slump_headwall)`. Samples carry no position when the source gives none. Published means are `aggregate`s. | E5 Herschel slump D |
| Engineering log | `borehole` with `lithological_unit` and `ice_description` intervals (NRC code as given, visible-ice % as a range). Grab/core samples carry moisture, salinity, Atterberg limits and a sieve `series`. | E6 GSC OF6041 EC-01 |
| Published average, site known only from literature | `site(known_only_from_literature=1)` > `literature_site_record` > `aggregate` with mean/sd/n and an age as given. `source_citation` holds the cited original verbatim. | E7 Mamontov Klyk |
| Published average whose members exist | `aggregate` with `aggregate_member` links. The validator recomputes the statistics, so a value is counted once, not twice. | E8 MKh-00, E3 |
| Short core, contaminants + carbon | `core` with interval samples, Hg/TOC/TN/DBD | E9 Herschel YC24_TC1 |

### Design rules
1. **As given, then normalised, never overwritten.** `value_as_given`, `unit_as_given`,
   `label_as_given`, `coords_as_given` and `crs_as_given` are verbatim. Normalised columns sit
   next to them. A normalisation that needs an assumption is not applied silently. It becomes a
   derived measurement (`is_derived=1` plus a `derivation` text) or it is left undone.
2. **No false precision.**
   - Missing depth means no `position` row.
   - Top-only intervals keep `bottom = NULL`.
   - Ranges ("20-30") are stored as `value_low`/`value_high`.
   - Censored values ("<0.10") carry `censoring='lt'` and a `detection_limit`, with no `value_num`.
   - Coordinate uncertainty is computed from the decimals given. A converted whole-minute value
     counts as minute precision.
   - Positions inferred from sample numbers are marked `basis='inferred'`.
3. **Location accuracy is required** on every site: `location_accuracy_code` +
   `location_uncertainty_m` + `uncertainty_basis`. The basis says where the uncertainty comes
   from:
   - `stated_by_source`
   - `inferred_from_decimal_precision`
   - `inferred_from_conflicting_sources`
   - `inferred_from_method`
   - `class_default_convention` (a convention, authors' decision)
4. **Position frames are explicit.** `position.axis` takes one of these values:
   - `depth_below_surface`
   - `elevation_asl`
   - `height_above_base`
   - `distance_along_transect`
   - `distance_from_wedge_centre`
   - `depth_below_core_top`
   - `sequence_index`

   The zero of each axis is declared once on the sampling feature (`depth_zero_ref`,
   `height_zero_ref`, `distance_zero_ref`, with the `elevation_datum`). A sample may carry
   several frames at once. A subsample without positions inherits its ancestor's
   (`v_sample_position.position_inherited`).
5. **Aggregates are honest.** An aggregate is never expanded into pseudo-samples. It states
   `n_as_given`, a `member_link_status`, and whether it was `reproduced` from its members.
6. **Identity is asserted, not assumed.** Every join is an `identity_assertion` with these parts:
   - `entity_kind`
   - `relation`: same_as, same_result_as, located_within, co_located_sibling, subsample_of,
     split_from, overlaps, different_from
   - `confidence`: certain, probable or possible
   - `evidence` (JSON)
   - `conflict_note`, which records what disagrees

   Occurrences of one physical sample point at one `sample` row. In
   `same_result_as`, `a_id` is the re-reported copy and `b_id` the original, so exports count
   the value once.
7. **Generic measurements.**
   - Each value is one row: `variable_code` (-> vocab:variable), statistic (value / mean /
     median / min / max / sd / se / n / slope / intercept / r2), value, unit, uncertainty and
     its kind, method, lab, lab sample code, and analysis date.
   - Provenance is mandatory: `source_id` + `source_locator` (table/figure/column). Optional
     links are `occurrence_id`, `digitised_from_figure` + `digitisation_note`, and `qc_flag` +
     `qc_note`.
   - Non-scalar families have their own tables: `assemblage`, `series` and `external_record`.
8. **Vocabulary by slot.**
   - Domain terms are referenced by slot and never defined here. Agent 1 owns these slots:
     - `material_type_code -> vocab:material_type`
     - `ice_type_code -> vocab:ice_type`
     - `cryostructure_code -> vocab:cryostructure`
     - `variable_code -> vocab:variable`
     - `sf_type_code -> vocab:sampling_feature_type`
     - `device_code -> vocab:sampling_device`
     - `location_accuracy_code -> vocab:location_accuracy`
     - `texture_code -> vocab:sediment_texture`
     - `strat_unit_code -> vocab:stratigraphic_unit`
     - `licence_code -> vocab:licence`
     - `method_code -> vocab:method`
     - `permafrost_zone_code -> vocab:permafrost_zone`
   - The loader reads `nomenclature/vocab/*.csv` (columns `slot,code,label[,definition,
     source_ref,canonical_unit,family]`) when present. Until then it reads the placeholders in
     `vocab_provisional/provisional_terms.csv`.
   - Structural enumerations (axis, statistic, censoring, relation...) are schema-owned CHECK
     constraints.

## 2. What was borrowed from each standard (documents read are in `sources/standards/`)

| Standard (document read) | Borrowed | Not borrowed / changed |
|---|---|---|
| **OGC/ISO 19156:2023 OMS** (OGC 20-082r4 v3.0.0) | `sampling_feature` = SpatialSample (`shape` -> lat/lon point, `horizontalPositionalAccuracy` -> `location_uncertainty_m`, `verticalPositionalAccuracy` -> `surface_elevation_uncert_m`). `sample` = MaterialSample (`size` -> `size_as_given`, `storageLocation` -> `storage_location`). `relatedSample` with a role qualifier -> `parent_sample_id` + `identity_assertion.relation`. PreparationStep -> `preparation_as_given` + `preparation_method_id`. Observation -> `measurement` (observedProperty = variable, procedure = method, result = value, resultQuality = qc_flag, featureOfInterest = the subject; the site is the ultimate FOI). SampleCollection -> `aggregate` + `aggregate_member`. | `Sampling` is not a separate class. Sampling time, device and sampler sit on the sample and feature, because each of our samples has one sampling act. `phenomenonTime`/`resultTime` are not separated (`analysis_date` only). |
| **IGSN e.V. description kernel** (github.com/IGSN/metadata, resource.xsd) | `igsn`; `alternate_identifier` (alternateIdentifiers); `parent_sample_id` (parentIdentifier); `material_type_code` (materials); `collection_device_*` (collectionMethods); `collection_date` (collectionTime); `physical_status` -> sampleAccess; collector -> `agent_role`; geoLocations from site/feature. | `registrant` and `supplementalMetadata` are export-time fields, not stored. |
| **DataCite Metadata Schema 4.7** + IGSN guidance (support.datacite.org) | IGSN = DOI with `resourceTypeGeneral=PhysicalObject`. Parent links `IsPartOf`/`HasPart`; dataset links `IsReferencedBy`. Local IDs go in `alternateIdentifier` type `local`. Destroyed samples are dated `dateType=Other, dateInformation=Destroyed`. Unknown values use the standard codes (`:unkn`). | -- |
| **GFZ FAIR SAMPLES Template v2.0** (doi:10.5281/zenodo.7520015) | Export columns (`igsn, name, sample_type, material, collector, affiliation, parent_igsn, depth_min/max, depth_scale, collection_method, sampleAccess...`), the Parent/Child structure, and the controlled lists (ODM2 specimen types, ODM2 media, SESAR methods, sampleAccess). | `affiliation` is mandatory there and is not in our data. Every batch row reports what is missing. |
| **SESAR2** (docs.geosamples.org) | Depth min/max + depth scale, elevation, object type, material, sampling method, parent IGSN. | "Depth scale" became an explicit `position.axis` + a zero point on the feature. |
| **PANGAEA** (wiki: Event, Campaign, Parameter, Geocode, Quality_flag; plus real textfiles) | `sampling_feature` = Event (label, lat/lon, elevation, date, method/device, campaign, location). `campaign` (e.g. `RU-Land_1998_Lena`). Method + the authors per parameter -> `measurement.method_id` + `agent_role`. Geocodes -> axes (DEPTH, sediment/rock -> depth_below_surface; ELEVATION -> elevation_asl; POINT DISTANCE from start -> distance_along_transect; SECTION, height -> height_above_base; ORDINAL NUMBER -> sequence_index). Collections -> `source.parent_source_id`. Quality-flag prefixes `<`, `>`, `?` and `/` are used in the flat export. | PANGAEA puts values in columns per dataset. PSDB stores them long and pivots on export. |
| **ISCN template / ISCN3** (SOCDRaHR2 repo copy; ISCN3 layer header) | The site -> profile -> layer hierarchy maps to site -> sampling_feature -> sample with an interval. Layer top/bottom, per-layer `c_method`/`bd_method`, `locator_parent_alias`. | ISCN's `soc` stock (g cm-2) is not computed; ISCN computes it. |
| **GTN-P** (Biskaborn et al. 2015, ESSD, Fig. 2 UML) | Borehole metadata on `sampling_feature` (depth, drilling method, date). Coordinate precision fields (`lat_precision`, `coord_precision`) -> `location_uncertainty_m` + basis. `permafrost_zone_code` on site. | GTN-P has no sample, lithology or ground-ice classes. That gap is what PSDB fills. |
| **IRYP v2** (PANGAEA.940078; field-sites shapefile, 442 points, 22 fields; Strauss et al. 2021) | `position_a` (GPS / estimated on maps) -> `location_accuracy_code`. Literature-only sites -> `known_only_from_literature`. Citation language -> `source.language`. Text ranges ("30-40%") and comma decimals -> the parser. | IRYP's wedge-ice % and Yedoma thickness are site-level attributes. In PSDB they would be aggregates or interval measurements. |
| **MIxS v7.0.1 / ENA checklists ERC000021/22** | `external_record` (archive, accession type: BioSample `SAM...`, project `PRJ...`, run `ERR...`; `metadata_standard`). MIxS core fields map onto PSDB columns: `lat_lon` <- feature/site; `depth` <- position; `elev` <- surface elevation; `collection_date`; `samp_collect_device` <- collection device; `samp_mat_process` <- preparation; `samp_size` <- size; `source_mat_id` <- IGSN / sample_id. | `env_broad_scale` / `env_local_scale` / `env_medium` (ENVO terms) are NOT yet in the model. They should become vocab slots before an ENA submission export. |
| **Darwin Core** | `materialSampleID` <-> `sample_id` / `igsn`. | -- |
| **GSC Open File 6041** (engineering database, 10 tables) | Engineering tables map to borehole -> interval (Soil, Ground Ice) -> sample (Sample, Basic Geotechnical). NRC codes are kept as given with the scheme name. `ELEV_PREC` codes -> elevation uncertainty. | `RECORD_SEQ` joins are resolved at load time. |

## 3. Physical implementation and why

**Canonical store: SQLite in a GeoPackage 1.3 container** (`out/psdb_examples.gpkg`).
- The data are a graph: sample trees, nested features, identity links and members of
  aggregates. Only a relational store with foreign keys keeps that consistent. Parquet files do
  not enforce references.
- A GeoPackage is one portable file. QGIS and GDAL open `site` and `sampling_feature` as point
  layers (verified with pyogrio/GDAL 3.12.4). Python needs only the standard library, and it
  moves to PostGIS unchanged when a multi-user service is needed.

**Interchange: JSON record bundles** validated by a JSON Schema that is *generated from the DDL*
(`gidb/jsonschema_gen.py`; a test fails if they drift). Harvesters (agents 3 and 4) emit bundles.
Nothing reaches the database without passing the validator.

**Release: Frictionless Data Package with CSV + Parquet** per table (`gidb.exports.datapackage`).
The package declares primary and foreign keys and validates with `frictionless` 5.19.1. This is
the format to deposit at PANGAEA/Zenodo and to load into pandas/R/DuckDB.

## 4. Validator rules (`gidb/validator.py`)
- **Errors (block loading):**
  - schema
  - duplicate_id
  - dangling_ref
  - subject_count
  - position_order (depth top > bottom, or a "depth" that is really a height)
  - interval_membership
  - censoring_consistency
  - sample_tree cycles
  - identity_ref
- **Warnings** (loaded, written to `qc_issue`, and the measurement's `qc_flag` set to
  `questionable`; the value itself is untouched):
  - location_precision (with whole-minute detection)
  - isotope_range
  - dexcess_consistency (it says when swapping d18O and dD reproduces d)
  - frame_consistency (depth + elevation = surface elevation)
  - identity_location_conflict
  - unit_mismatch
  - vocab_code
- **Info:** aggregate_reproduction (statistics recomputed from linked members, with tolerance
  for the rounding of both).
