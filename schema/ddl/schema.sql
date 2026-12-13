-- =====================================================================
-- Permafrost sample database (PSDB) - canonical relational schema
-- Target: SQLite 3.35+ in a GeoPackage 1.3 container (same file opens in QGIS).
-- Schema version: 0.2.0 (2026-10-02). Owner: schema/.
--
-- Conventions
--   * <x>_code columns marked  -> vocab:<slot>  hold a term code from the
--     controlled vocabulary <slot> owned by nomenclature/. They are
--     NOT foreign keys yet (vocab files did not exist when this was written);
--     the validator checks them against vocab_term when that table is filled.
--   * Columns with CHECK (... IN (...)) are schema-structural enumerations
--     (statistic, censoring, position axis, relation types...). They are owned
--     here, not by agent 1, because they describe the data model, not permafrost.
--   * *_as_given columns are verbatim copies of the source and are never edited.
--     Normalised columns sit next to them. Nothing is overwritten by cleaning.
--   * Every row that carries a value carries a source_id (provenance).
--   * IDs are TEXT. Internal IDs are minted once and never derived from mutable
--     attributes (see ID_POLICY.md). IGSNs live in their own column.
-- =====================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS psdb_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- ---------------------------------------------------------------------
-- Controlled vocabulary mirror (filled from nomenclature/vocab/*.csv)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vocab_term (
  slot        TEXT NOT NULL,          -- e.g. 'material_type', 'cryostructure', 'variable'
  code        TEXT NOT NULL,          -- term code, as stored in the coded (*_code) fields of the other tables
  label       TEXT,                   -- short human-readable name of the term
  definition  TEXT,                   -- what the term means, with thresholds or field codes where the classification gives them
  source_ref  TEXT,                   -- citation of the source of the term's definition
  canonical_unit TEXT,                -- for slot 'variable': unit code values are normalised to
  family      TEXT,                   -- for slot 'variable': measurement family (cryostratigraphy, sediment, organic_carbon, water_chemistry_isotopes, gases, geochronology, palaeoecology, biology, contaminants, geotechnical_thermal); for other slots, a grouping of the terms
  PRIMARY KEY (slot, code)
);

-- ---------------------------------------------------------------------
-- Provenance: sources, people, organisations, campaigns, methods
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS source (
  source_id        TEXT PRIMARY KEY,   -- PROBE identifier of the source
  source_type      TEXT NOT NULL CHECK (source_type IN   -- kind of source: dataset, dataset_collection, journal_article, book_chapter, report, thesis, database, map, field_record, lab_record, personal_communication or other
                     ('dataset','dataset_collection','journal_article','book_chapter','report',
                      'thesis','database','map','field_record','lab_record','personal_communication','other')),
  doi              TEXT,               -- bare DOI, lower-case, no resolver prefix
  handle_or_url    TEXT,               -- landing page of the source: URL, handle, or the DOI as a https://doi.org/ link
  citation         TEXT NOT NULL,      -- full reference as it should be cited
  year             INTEGER,            -- year of publication or release
  language         TEXT,               -- ISO 639-1 language of the source text
  licence_code     TEXT,               -- -> vocab:licence (e.g. CC-BY-4.0); NULL = unknown
  licence_note     TEXT,               -- licence or terms of use as the source states them, where licence_code alone does not say it
  parent_source_id TEXT REFERENCES source(source_id),   -- dataset inside a PANGAEA collection
  supplement_to_source_id TEXT REFERENCES source(source_id), -- dataset is supplement to article
  is_compilation   INTEGER NOT NULL DEFAULT 0 CHECK (is_compilation IN (0,1)),   -- 1 when the source compiles data first published elsewhere, else 0
  retrieved_on     TEXT,               -- ISO date on which the source was retrieved for PROBE
  local_copy       TEXT,               -- file name of the copy of the source that was read (not distributed)
  local_copy_md5   TEXT,               -- MD5 checksum of the copy of the source that was read
  note             TEXT                -- free-text remarks on the source
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_source_doi ON source(doi) WHERE doi IS NOT NULL;

-- A compilation row citing an original (e.g. Opel 2019 row -> Magens 2005 thesis)
CREATE TABLE IF NOT EXISTS source_citation (
  citing_source_id TEXT NOT NULL REFERENCES source(source_id),
  cited_source_id  TEXT REFERENCES source(source_id),   -- NULL if the cited work is not catalogued
  cited_as_given   TEXT NOT NULL,                       -- e.g. 'Magens, 3005' (verbatim, typo kept)
  note             TEXT,
  PRIMARY KEY (citing_source_id, cited_as_given)
);

CREATE TABLE IF NOT EXISTS person (
  person_id TEXT PRIMARY KEY,
  name      TEXT NOT NULL,             -- 'Family, Given'
  orcid     TEXT,
  note      TEXT
);

CREATE TABLE IF NOT EXISTS organization (
  org_id TEXT PRIMARY KEY,
  name   TEXT NOT NULL,
  ror    TEXT,
  kind   TEXT CHECK (kind IN ('institute','laboratory','company','agency','repository','other')),
  note   TEXT
);

CREATE TABLE IF NOT EXISTS campaign (
  campaign_id    TEXT PRIMARY KEY,
  label          TEXT NOT NULL,         -- PANGAEA campaign label if any, e.g. 'RU-Land_1998_Lena'
  optional_label TEXT,
  date_start     TEXT,
  date_end       TEXT,
  note           TEXT
);

CREATE TABLE IF NOT EXISTS method (
  method_id     TEXT PRIMARY KEY,       -- PROBE identifier of the method record
  method_code   TEXT,                   -- -> vocab:method; empty where the method is not mapped to the vocabulary
  name_as_given TEXT NOT NULL,          -- e.g. 'Mass spectrometer Finnigan Delta-S'
  instrument    TEXT,                   -- instrument named by the source, as given
  standard_ref  TEXT,                   -- e.g. 'ASTM D2216' or 'Taberlet et al. 2007 trnL g/h'
  description   TEXT,                   -- description of the procedure as the source gives it (e.g. drying temperature and duration)
  source_id     TEXT REFERENCES source(source_id)   -- source that describes the method
);

-- ---------------------------------------------------------------------
-- Spatial context: site -> sampling_feature (-> sampling_feature)*
-- ---------------------------------------------------------------------
-- A site is a named locality. Its geometry is the best point we have.
-- Location accuracy is REQUIRED (class + metres + basis).
CREATE TABLE IF NOT EXISTS site (
  fid                      INTEGER PRIMARY KEY AUTOINCREMENT,   -- GeoPackage feature id
  site_id                  TEXT NOT NULL UNIQUE,   -- PROBE identifier of the site
  name                     TEXT NOT NULL,   -- site name as the source gives it (other names in alt_names)
  alt_names                TEXT,            -- '|' separated, incl. transliterations
  country_code             TEXT,            -- ISO 3166-1 alpha-2
  region                   TEXT,            -- region or project area as the source names it, free text
  lat                      REAL NOT NULL    -- latitude, WGS84 (EPSG:4326) decimal degrees
                             CHECK (lat BETWEEN -90 AND 90),
  lon                      REAL NOT NULL    -- longitude, WGS84 (EPSG:4326) decimal degrees, east positive
                             CHECK (lon BETWEEN -180 AND 180),
  geom                     BLOB,            -- GeoPackage POINT, EPSG:4326, written by the loader
  location_accuracy_code   TEXT NOT NULL,   -- -> vocab:location_accuracy
  location_uncertainty_m   REAL NOT NULL CHECK (location_uncertainty_m >= 0),   -- location radius, metres: distance within which the true position lies
  uncertainty_basis        TEXT NOT NULL CHECK (uncertainty_basis IN   -- where the radius comes from: stated_by_source, inferred_from_method, inferred_from_decimal_precision, inferred_from_conflicting_sources or class_default_convention (default radius of the location_accuracy class)
                             ('stated_by_source','inferred_from_method','inferred_from_decimal_precision',
                              'inferred_from_conflicting_sources','class_default_convention')),
  coords_as_given          TEXT,            -- verbatim, e.g. '69.60 -139.23' or 'UTM 9N 563737.947 7267150.827'
  crs_as_given             TEXT,            -- e.g. 'EPSG:4326', 'NAD83 / UTM 9N (doc also says WGS84)'
  known_only_from_literature INTEGER NOT NULL DEFAULT 0 CHECK (known_only_from_literature IN (0,1)),   -- 1 when the site is known only from published literature or a literature compilation, not from a dataset of its own; else 0
  permafrost_zone_code     TEXT,            -- -> vocab:permafrost_zone (optional, derived from a map)
  note                     TEXT             -- free-text remarks on the site
);

-- Sampling feature = PANGAEA Event = OMS SpatialSample: an exposure face,
-- outcrop section, core/borehole, pit, transect, or the locality of a grab.
-- Features can nest (transect on an exposure; core on a site).
-- Each feature DECLARES the zero points of its position axes.
CREATE TABLE IF NOT EXISTS sampling_feature (
  fid                      INTEGER PRIMARY KEY AUTOINCREMENT,   -- GeoPackage feature id
  sf_id                    TEXT NOT NULL UNIQUE,   -- PROBE identifier of the sampling feature
  site_id                  TEXT NOT NULL REFERENCES site(site_id),   -- the site the feature lies at
  parent_sf_id             TEXT REFERENCES sampling_feature(sf_id),   -- the feature this one lies on or within (e.g. a transect on an exposure); empty when none
  sf_type_code             TEXT NOT NULL,   -- -> vocab:sampling_feature_type (core, borehole, exposure, outcrop_face, transect, pit, grab_locality ...)
  label_as_given           TEXT NOT NULL,   -- event label, e.g. 'MKh-00-I', 'BK-8', 'EC-01'
  igsn                     TEXT,            -- cores / sections can carry IGSNs too
  campaign_id              TEXT REFERENCES campaign(campaign_id),   -- field campaign or expedition, when the source names one
  lat                      REAL             -- latitude of the feature's reference point, WGS84 decimal degrees; empty = the site's position applies
                             CHECK (lat BETWEEN -90 AND 90),
  lon                      REAL             -- longitude of the feature's reference point, WGS84 decimal degrees, east positive; empty = the site's position applies
                             CHECK (lon BETWEEN -180 AND 180),
  geom                     BLOB,            -- GeoPackage POINT (reference point of the feature)
  location_accuracy_code   TEXT,            -- -> vocab:location_accuracy; NULL = inherit from site
  location_uncertainty_m   REAL CHECK (location_uncertainty_m >= 0),   -- location radius of the feature's point, metres; empty = the site's radius applies
  uncertainty_basis        TEXT CHECK (uncertainty_basis IN   -- where the radius comes from: stated_by_source, inferred_from_method, inferred_from_decimal_precision, inferred_from_conflicting_sources or class_default_convention
                             ('stated_by_source','inferred_from_method','inferred_from_decimal_precision',
                              'inferred_from_conflicting_sources','class_default_convention')),
  coords_as_given          TEXT,            -- coordinates of the feature verbatim, as printed by the source
  surface_elevation_m      REAL,            -- elevation a.s.l. of the feature's reference point
  surface_elevation_uncert_m REAL,          -- uncertainty of surface_elevation_m, metres
  elevation_datum          TEXT,            -- e.g. 'mean sea level (unspecified)', 'EGM2008'
  elevation_method         TEXT,            -- verbatim, e.g. 'topographic map, 50 m contour (ELEV_PREC=3)'
  depth_zero_ref           TEXT,            -- what depth=0 means, e.g. 'ground surface at drilling (2012-04)'
  height_zero_ref          TEXT,            -- what height=0 means, e.g. 'base of exposure', 'river level 1999'
  distance_zero_ref        TEXT,            -- e.g. 'ice-wedge centre', 'transect start (west end)'
  azimuth_deg              REAL CHECK (azimuth_deg BETWEEN 0 AND 360),   -- transect direction
  total_length_m           REAL,            -- core recovery / borehole depth / transect length
  date_start               TEXT,            -- ISO 8601, any precision ('1998', '1998-07', '1998-07-26')
  date_end                 TEXT,            -- end of sampling, ISO 8601 at the precision known (same form as date_start)
  device_code              TEXT,            -- -> vocab:sampling_device
  device_as_given          TEXT,            -- e.g. 'Rotary core drilling', 'Chain saw (CSAW)'
  status_note              TEXT,            -- e.g. 'section retreated; exposure no longer exists'
  note                     TEXT             -- free-text remarks on the feature
);
CREATE INDEX IF NOT EXISTS ix_sf_site ON sampling_feature(site_id);

-- ---------------------------------------------------------------------
-- Interval: a described stretch of a sampling feature (log entry,
-- cryostratigraphic unit, lithological unit, core segment). Not material.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS interval (
  interval_id              TEXT PRIMARY KEY,   -- PROBE identifier of the interval
  sf_id                    TEXT NOT NULL REFERENCES sampling_feature(sf_id),   -- the sampling feature (borehole, core, pit, exposure) the interval belongs to
  parent_interval_id       TEXT REFERENCES interval(interval_id),   -- the interval that contains this one (e.g. a unit holding core segments); empty when none
  interval_kind            TEXT NOT NULL CHECK (interval_kind IN   -- kind of interval: cryostratigraphic_unit, lithological_unit, ice_description, core_segment, soil_horizon, stratigraphic_unit, sampling_interval or other
                             ('cryostratigraphic_unit','lithological_unit','ice_description','core_segment',
                              'soil_horizon','stratigraphic_unit','sampling_interval','other')),
  label_as_given           TEXT,            -- label of the interval as given by the source (unit or layer name, segment number)
  description_as_given     TEXT,            -- verbatim log text
  cryostructure_code       TEXT,            -- -> vocab:cryostructure (Shur/Kanevskiy reference)
  cryostructure_as_given   TEXT,            -- cryostructure as the source describes it, verbatim
  ice_form_code            TEXT,            -- -> vocab:ice_form (descriptive form; Andersen et al. 2026)
  ice_genesis_code         TEXT,            -- -> vocab:ice_genesis (interpreted origin, kept apart from form)
  ice_genesis_basis        TEXT CHECK (ice_genesis_basis IN ('stated_by_source','inferred_by_compiler')),   -- basis of ice_genesis_code: stated_by_source, or inferred_by_compiler (see ice_genesis_note)
  ice_genesis_note         TEXT,            -- evidence for the genesis, e.g. the source's own term
  ice_timing_code          TEXT,            -- -> vocab:ice_timing (epigenetic, syngenetic, ...)
  ice_description_scheme  TEXT,            -- e.g. 'NRC Pihlainen & Johnston 1962' (NRC Technical Memorandum 79)
  ice_description_as_given TEXT,            -- e.g. 'Frozen-Vx', 'Vr-Vs', 'Nbn'
  host_material_code       TEXT,            -- -> vocab:material_type
  deposit_genesis_code     TEXT,            -- -> vocab:deposit_genesis (ArcSurf surficial-geology classes)
  deposit_genesis_basis    TEXT CHECK (deposit_genesis_basis IN ('stated_by_source','inferred_by_compiler')),   -- basis of deposit_genesis_code: stated_by_source or inferred_by_compiler
  deposit_genesis_as_given TEXT,            -- verbatim, e.g. 'alluvial-marine', 'aQIII'
  texture_code             TEXT,            -- -> vocab:sediment_texture (USCS/USDA/Russian crosswalked)
  texture_as_given         TEXT,            -- e.g. 'CL', 'silty fine-grained sand'
  soil_horizon_as_given    TEXT,            -- soil horizon designation as given by the source, e.g. 'Oi', 'Bg', 'Cf'
  strat_unit_code          TEXT,            -- -> vocab:stratigraphic_unit (e.g. Yedoma Ice Complex)
  strat_unit_as_given      TEXT,            -- stratigraphic unit as the source names it, verbatim
  frozen_state             TEXT CHECK (frozen_state IN ('frozen','unfrozen','partially_frozen','unknown')),   -- frozen state of the interval as the log states it: frozen, unfrozen, partially_frozen or unknown; empty when not stated
  source_id                TEXT NOT NULL REFERENCES source(source_id),   -- the source of the log
  source_locator           TEXT,            -- where in the source the interval is described (table, figure, page, log row)
  note                     TEXT             -- free-text remarks on the interval
);
CREATE INDEX IF NOT EXISTS ix_interval_sf ON interval(sf_id);

-- ---------------------------------------------------------------------
-- Sample: physical material (OMS MaterialSample; IGSN object).
-- Trees via parent_sample_id (subsample, split, aliquot, extract).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sample (
  sample_id                TEXT PRIMARY KEY,   -- PROBE persistent identifier of the sample, minted once
  igsn                     TEXT UNIQUE,        -- DOI form '10.xxxx/....' when registered/known
  label                    TEXT,               -- display label (normalised; verbatim labels live in occurrence)
  sf_id                    TEXT NOT NULL REFERENCES sampling_feature(sf_id),   -- the sampling feature (core, borehole, exposure, pit, grab locality) the sample was taken from
  interval_id              TEXT REFERENCES interval(interval_id),   -- only when membership is CERTAIN
  parent_sample_id         TEXT REFERENCES sample(sample_id),   -- the sample this one was taken or derived from (subsample, split, aliquot, extract such as pore water or meltwater); empty for a field sample
  sample_kind              TEXT NOT NULL CHECK (sample_kind IN   -- kind of sample: field_sample, core_section, subsample, split, aliquot, extract, composite or dated_fraction
                             ('field_sample','core_section','subsample','split','aliquot','extract',
                              'composite','dated_fraction')),
  material_type_code       TEXT NOT NULL,      -- -> vocab:material_type (sediment, peat, ice, pore_water, meltwater, gas, dna_extract ...)
  material_as_given        TEXT,               -- material as the source describes it, verbatim
  ice_form_code            TEXT,               -- -> vocab:ice_form (descriptive form; Andersen et al. 2026)
  ice_genesis_code         TEXT,               -- -> vocab:ice_genesis (interpreted origin, kept apart from form)
  ice_genesis_basis        TEXT CHECK (ice_genesis_basis IN ('stated_by_source','inferred_by_compiler')),   -- basis of ice_genesis_code: stated_by_source, or inferred_by_compiler (see ice_genesis_note)
  ice_genesis_note         TEXT,               -- evidence for the genesis, e.g. the source's own term
  ice_timing_code          TEXT,               -- -> vocab:ice_timing (epigenetic, syngenetic, ...)
  ice_type_as_given        TEXT,               -- verbatim, e.g. 'Basal glacier ice' (interpretation of the source author)
  deposit_genesis_code     TEXT,               -- -> vocab:deposit_genesis; use on the sample only when no interval exists
  deposit_genesis_basis    TEXT CHECK (deposit_genesis_basis IN ('stated_by_source','inferred_by_compiler')),   -- basis of deposit_genesis_code: stated_by_source or inferred_by_compiler
  deposit_genesis_as_given TEXT,               -- deposit genesis as the source states it, verbatim
  cryostructure_code       TEXT,               -- -> vocab:cryostructure
  frozen_state             TEXT CHECK (frozen_state IN ('frozen','unfrozen','partially_frozen','unknown')),   -- frozen state of the sample as the source states it for the sample: frozen, unfrozen, partially_frozen or unknown; empty when the source says nothing
                                               -- (decision of the authors, 2026-10-27, decision A) thermal state of the sample as the source states it per sample
                                               -- (PF 0/1, F/U, active layer / permafrost, 'unfrozen' cells); NULL when the source says nothing
  frozen_state_as_given    TEXT,               -- verbatim, e.g. 'PF = 1', 'Active layer', 'half-frozen'
  preparation_as_given     TEXT,               -- how it was derived from its parent (thawed; centrifuged; DNA isolation ...)
  preparation_method_id    TEXT REFERENCES method(method_id),   -- the method by which the sample was prepared from its parent, when the source states it
  collection_device_code   TEXT,               -- -> vocab:sampling_device
  collection_device_as_given TEXT,             -- sampling device or method as the source names it, verbatim
  collection_date          TEXT,               -- ISO 8601 at the precision known
  collector_person_id      TEXT REFERENCES person(person_id),   -- identifier of the person who collected the sample, when known
  physical_status          TEXT NOT NULL DEFAULT 'unknown' CHECK (physical_status IN   -- whether the material still exists: curated, exists_uncurated, consumed (used up by the analysis), destroyed or unknown
                             ('curated','exists_uncurated','consumed','destroyed','unknown')),
  existence_evidence       TEXT NOT NULL CHECK (existence_evidence IN   -- what shows the sample exists: curation_record, listed_in_dataset, described_in_literature or inferred
                             ('curation_record','listed_in_dataset','described_in_literature','inferred')),
  storage_location         TEXT,               -- OMS storageLocation
  size_as_given            TEXT,               -- OMS size, e.g. '30 ml PE bottle'
  note                     TEXT                -- free-text remarks on the sample
);
CREATE INDEX IF NOT EXISTS ix_sample_sf ON sample(sf_id);
CREATE INDEX IF NOT EXISTS ix_sample_parent ON sample(parent_sample_id);

-- External identifiers other than the IGSN (legacy IGSN handles, lab numbers,
-- GFZ numbers, BioSample accessions, field numbers).
CREATE TABLE IF NOT EXISTS alternate_identifier (
  entity_kind  TEXT NOT NULL CHECK (entity_kind IN ('sample','sampling_feature','site')),   -- kind of record the identifier belongs to: sample, sampling_feature or site
  entity_id    TEXT NOT NULL,        -- PROBE identifier of that record (sample_id, sf_id or site_id)
  scheme       TEXT NOT NULL,        -- 'igsn_legacy_handle','lab_number','gfz_number','field_label','ena_biosample','sesar' ...
  identifier   TEXT NOT NULL,        -- the identifier as issued, verbatim
  issuer       TEXT,                 -- organisation, archive, database or dataset that issued the identifier
  PRIMARY KEY (entity_kind, entity_id, scheme, identifier)
);

-- ---------------------------------------------------------------------
-- Occurrence: one appearance of an entity in one source, with everything
-- the source said about it AS GIVEN. Deduplication = several occurrences
-- pointing at one canonical entity. Nothing is lost when we merge.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS occurrence (
  occurrence_id     TEXT PRIMARY KEY,   -- PROBE identifier of the occurrence
  entity_kind       TEXT NOT NULL CHECK (entity_kind IN ('site','sampling_feature','interval','sample','aggregate')),   -- kind of record that appears in the source: site, sampling_feature, interval, sample or aggregate
  entity_id         TEXT NOT NULL,   -- PROBE identifier of that record
  source_id         TEXT NOT NULL REFERENCES source(source_id),   -- the source in which the record appears
  source_locator    TEXT,            -- table / figure / row key in the source
  label_as_given    TEXT,            -- label of the record as printed in this source, verbatim
  lat_as_given      TEXT,            -- latitude as printed in this source, verbatim
  lon_as_given      TEXT,            -- longitude as printed in this source, verbatim
  elevation_as_given TEXT,           -- elevation as printed in this source, verbatim
  date_as_given     TEXT,            -- date as printed in this source, verbatim
  extra_as_given    TEXT,            -- JSON object of any other verbatim fields
  match_assertion_id TEXT REFERENCES identity_assertion(assertion_id),  -- why this occurrence was attached to this entity
  note              TEXT             -- free-text remarks on the occurrence
);
CREATE INDEX IF NOT EXISTS ix_occ_entity ON occurrence(entity_kind, entity_id);

-- ---------------------------------------------------------------------
-- Position: 0..n positions per sample / interval, each on a declared axis.
-- Several frames may coexist for one sample (elevation AND depth), each
-- marked as given or derived. Points use value; intervals use top/bottom.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS position (
  position_id     TEXT PRIMARY KEY,  -- PROBE identifier of the position
  sample_id       TEXT REFERENCES sample(sample_id),   -- the sample positioned; exactly one of sample_id and interval_id is set
  interval_id     TEXT REFERENCES interval(interval_id),   -- the interval positioned; exactly one of sample_id and interval_id is set
  axis            TEXT NOT NULL CHECK (axis IN   -- axis of the position: depth_below_surface, elevation_asl, height_above_base, distance_along_transect, distance_from_wedge_centre, depth_below_core_top or sequence_index; its zero is declared on the sampling feature
                    ('depth_below_surface','elevation_asl','height_above_base','distance_along_transect',
                     'distance_from_wedge_centre','depth_below_core_top','sequence_index')),
  value           REAL,              -- point position (or midpoint as given)
  top             REAL,              -- shallower/higher/nearer end of an interval
  bottom          REAL,              -- deeper/lower/farther end
  unit            TEXT NOT NULL DEFAULT 'm' CHECK (unit IN ('m','cm','mm','index')),   -- unit of value, top, bottom and uncertainty: m, cm, mm, or index for sequence_index
  reference       TEXT,              -- zero point; defaults to the sampling feature's *_zero_ref
  uncertainty     REAL,              -- uncertainty of the position as the source gives it, in unit
  basis           TEXT NOT NULL CHECK (basis IN ('as_given','derived','inferred')),   -- as_given (printed by the source), derived (computed from other stated positions, see derivation) or inferred (e.g. from the order of sample numbers)
  derivation      TEXT,              -- e.g. 'depth = 55.0 - elevation (section top 55 m a.s.l., source comment)'
  source_id       TEXT NOT NULL REFERENCES source(source_id),   -- the source of the position
  occurrence_id   TEXT REFERENCES occurrence(occurrence_id),   -- the occurrence (appearance in the source) that gives the position
  note            TEXT,              -- free-text remarks on the position
  CHECK ((sample_id IS NOT NULL) + (interval_id IS NOT NULL) = 1),
  CHECK (value IS NOT NULL OR top IS NOT NULL OR bottom IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_pos_sample ON position(sample_id);
CREATE INDEX IF NOT EXISTS ix_pos_interval ON position(interval_id);

-- ---------------------------------------------------------------------
-- Aggregate (summary) record: a published statistic over a population of
-- samples that may be lost. A first-class record type, never expanded into
-- pseudo-samples. Members are linked when (some of) them are in the DB.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS aggregate (
  aggregate_id         TEXT PRIMARY KEY,   -- PROBE identifier of the aggregate (summary) record
  site_id              TEXT NOT NULL REFERENCES site(site_id),   -- the site of the summarised population
  sf_id                TEXT REFERENCES sampling_feature(sf_id),   -- the sampling feature of the population, when it belongs to one
  interval_id          TEXT REFERENCES interval(interval_id),   -- the interval of the population, when it belongs to one
  population_as_given  TEXT NOT NULL,      -- e.g. 'MKh-OO complete ice wedge'
  material_type_code   TEXT NOT NULL,      -- -> vocab:material_type
  ice_form_code        TEXT,               -- -> vocab:ice_form (descriptive form)
  ice_genesis_code     TEXT,               -- -> vocab:ice_genesis (interpreted origin)
  ice_genesis_basis    TEXT CHECK (ice_genesis_basis IN ('stated_by_source','inferred_by_compiler')),   -- basis of ice_genesis_code: stated_by_source, or inferred_by_compiler (see ice_genesis_note)
  ice_genesis_note     TEXT,               -- evidence for the genesis, e.g. the source's own term
  ice_timing_code      TEXT,               -- -> vocab:ice_timing
  ice_type_as_given    TEXT,               -- ice type as the source names it, verbatim
  deposit_genesis_code     TEXT,           -- -> vocab:deposit_genesis
  deposit_genesis_basis    TEXT CHECK (deposit_genesis_basis IN ('stated_by_source','inferred_by_compiler')),   -- basis of deposit_genesis_code: stated_by_source or inferred_by_compiler
  deposit_genesis_as_given TEXT,           -- deposit genesis as the source states it, verbatim
  n_as_given          INTEGER,            -- N reported by the source (NULL if not stated)
  member_link_status   TEXT NOT NULL CHECK (member_link_status IN ('all_members_linked','some_members_linked','no_members_in_db','unknown')),   -- whether the summarised samples are in the database and linked: all_members_linked, some_members_linked, no_members_in_db or unknown
  reproduced           TEXT CHECK (reproduced IN ('yes','no','partial','not_attempted')),   -- whether recomputing the statistic from the linked members gives the published value: yes, no, partial or not_attempted
  reproduction_note    TEXT,               -- result of recomputing the statistic from linked members
  source_id            TEXT NOT NULL REFERENCES source(source_id),   -- the source that publishes the summary
  source_locator       TEXT,               -- where in the source the summary is printed (table, figure, page)
  note                 TEXT                -- free-text remarks on the aggregate
);

CREATE TABLE IF NOT EXISTS aggregate_member (
  aggregate_id TEXT NOT NULL REFERENCES aggregate(aggregate_id),
  sample_id    TEXT NOT NULL REFERENCES sample(sample_id),
  basis        TEXT NOT NULL,             -- why we believe it is a member
  PRIMARY KEY (aggregate_id, sample_id)
);

-- ---------------------------------------------------------------------
-- Measurement (OMS Observation with a scalar or categorical result).
-- Subject = exactly one of sample / interval / sampling_feature / aggregate.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS measurement (
  measurement_id      TEXT PRIMARY KEY,     -- PROBE identifier of the value
  sample_id           TEXT REFERENCES sample(sample_id),   -- the sample measured; exactly one of sample_id, interval_id, sf_id and aggregate_id is set
  interval_id         TEXT REFERENCES interval(interval_id),   -- the logged interval the value describes (e.g. visible ice of a log unit)
  sf_id               TEXT REFERENCES sampling_feature(sf_id),   -- the sampling feature the value describes as a whole (e.g. a borehole)
  aggregate_id        TEXT REFERENCES aggregate(aggregate_id),   -- the aggregate (published summary over several samples) the value belongs to
  variable_code       TEXT NOT NULL,        -- -> vocab:variable (e.g. d18O_water, toc_mass_fraction, gravimetric_water_content_dry_basis)
  variable_as_given   TEXT,                 -- e.g. 'δ18O H2O [‰ SMOW]'
  statistic           TEXT NOT NULL DEFAULT 'value' CHECK (statistic IN   -- what the value is: value (single determination), mean, median, min, max, sd, se, n, mode, slope, intercept, r2 or range
                        ('value','mean','median','min','max','sd','se','n','mode','slope','intercept','r2','range')),
  value_as_given      TEXT NOT NULL,        -- verbatim string: '-31.2', '<0.10', '20-30'
  unit_as_given       TEXT,                 -- unit as printed by the source, verbatim
  value_num          REAL,                 -- parsed number in unit_as_given (NULL if censored/range/categorical)
  value_low           REAL,                 -- range lower bound (unit_as_given)
  value_high          REAL,                 -- range upper bound
  value_text          TEXT,                 -- categorical result
  censoring           TEXT NOT NULL DEFAULT 'none' CHECK (censoring IN   -- none; lt, le, gt, ge (the value is a bound: below, at most, above, at least; see detection_limit); not_detected (no value); range (see value_low, value_high); approx (approximate value)
                        ('none','lt','le','gt','ge','not_detected','range','approx')),
  detection_limit     REAL,                 -- in unit_as_given, when stated or implied by '<x'
  unit_norm           TEXT,                 -- -> vocab:unit, canonical unit of the variable
  value_norm          REAL,                 -- value_num converted to unit_norm; empty for censored, range and text values and where no exact conversion exists
  value_low_norm      REAL,                 -- lower bound in unit_norm: of a range, or the bound of a gt / ge value
  value_high_norm     REAL,                 -- upper bound in unit_norm: of a range, or the bound of a lt / le value
  normalisation       TEXT,                 -- e.g. 'mS/m -> uS/cm x10', 'identity'
  uncertainty         REAL,                 -- uncertainty of the value as the source gives it, in unit_as_given (see uncertainty_kind)
  uncertainty_kind    TEXT CHECK (uncertainty_kind IN   -- kind of uncertainty: sd_1sigma, 2sigma, analytical_precision, range_halfwidth, se (standard error) or unknown
                        ('sd_1sigma','2sigma','analytical_precision','range_halfwidth','se','unknown')),
  method_id           TEXT REFERENCES method(method_id),   -- the analytical method, when the source states it
  lab_org_id          TEXT REFERENCES organization(org_id),   -- identifier of the laboratory that made the analysis, when stated
  lab_sample_code     TEXT,                 -- e.g. AMS lab code 'KIA 6727'
  analysis_date       TEXT,                 -- date of the analysis, ISO 8601 at the precision known
  replicate_group     TEXT,                 -- shared by replicate determinations of the same variable on the same subject; empty when none
  is_derived          INTEGER NOT NULL DEFAULT 0 CHECK (is_derived IN (0,1)),   -- 1 when the value was computed from other values by the source or by PROBE (see derivation); 0 when measured
  derivation          TEXT,                 -- e.g. 'd = dD - 8*d18O', 'estimated from dry density'
  source_id           TEXT NOT NULL REFERENCES source(source_id),   -- the source of the value
  source_locator      TEXT NOT NULL,        -- 'Table 2', 'Fig. 7b', 'PANGAEA column "d xs [permil]"'
  occurrence_id       TEXT REFERENCES occurrence(occurrence_id),   -- the occurrence (appearance of the subject in the source) that reports the value
  digitised_from_figure INTEGER NOT NULL DEFAULT 0 CHECK (digitised_from_figure IN (0,1)),   -- 1 when the value was read off a figure, else 0
  digitisation_note   TEXT,                 -- tool, axis calibration, estimated read error
  qc_flag             TEXT NOT NULL DEFAULT 'unchecked' CHECK (qc_flag IN   -- quality flag: unchecked, good, questionable, bad, or corrected (an error proven by the source was corrected; value_as_given is kept and qc_note says what changed)
                        ('unchecked','good','questionable','bad','corrected')),
  qc_note             TEXT,                 -- why the value was flagged or corrected, and what was changed
  CHECK ((sample_id IS NOT NULL) + (interval_id IS NOT NULL) + (sf_id IS NOT NULL) + (aggregate_id IS NOT NULL) = 1)
);
CREATE INDEX IF NOT EXISTS ix_meas_sample ON measurement(sample_id);
CREATE INDEX IF NOT EXISTS ix_meas_interval ON measurement(interval_id);
CREATE INDEX IF NOT EXISTS ix_meas_var ON measurement(variable_code);

-- ---------------------------------------------------------------------
-- Non-scalar results
-- ---------------------------------------------------------------------
-- (a) Assemblages: taxon x count (pollen, macrofossils, diatoms,
--     chironomids, sedaDNA MOTU read counts).
CREATE TABLE IF NOT EXISTS assemblage (
  assemblage_id     TEXT PRIMARY KEY,
  sample_id         TEXT NOT NULL REFERENCES sample(sample_id),
  assemblage_kind   TEXT NOT NULL CHECK (assemblage_kind IN
                      ('pollen_spores','plant_macrofossils','diatoms','chironomids','testate_amoebae',
                       'ostracods','vertebrate_remains','dna_metabarcoding','microbial_16s','other')),
  count_type        TEXT NOT NULL CHECK (count_type IN ('raw_count','read_count','percent','concentration','presence')),
  count_unit        TEXT,                -- e.g. '#', 'reads', '%', 'grains/cm3'
  marker_or_prep    TEXT,                -- e.g. 'trnL g/h', 'HF + acetolysis, Lycopodium spike'
  reference_db      TEXT,                -- e.g. 'EMBL r117; ArctBorBryo'
  total_count       REAL,                -- as given (e.g. pollen sum)
  n_taxa_stored     INTEGER,
  n_taxa_in_source  INTEGER,             -- if we stored a subset, say so
  method_id         TEXT REFERENCES method(method_id),
  source_id         TEXT NOT NULL REFERENCES source(source_id),
  source_locator    TEXT,
  note              TEXT
);

CREATE TABLE IF NOT EXISTS taxon_count (
  assemblage_id     TEXT NOT NULL REFERENCES assemblage(assemblage_id),
  taxon_as_given    TEXT NOT NULL,       -- column header / MOTU name verbatim
  taxon_name        TEXT,                -- resolved name
  taxon_authority   TEXT,                -- e.g. 'NCBI:txid46246', 'GBIF:...'
  value             REAL NOT NULL,
  PRIMARY KEY (assemblage_id, taxon_as_given)
);

-- (b) Series: binned distributions and x-y curves on ONE sample
--     (grain-size distribution, incubation time series, sieve curve).
CREATE TABLE IF NOT EXISTS series (
  series_id      TEXT PRIMARY KEY,
  sample_id      TEXT NOT NULL REFERENCES sample(sample_id),
  series_kind    TEXT NOT NULL CHECK (series_kind IN
                   ('grain_size_distribution','sieve_passing_curve','incubation_time_series','other')),
  x_variable     TEXT NOT NULL,          -- e.g. 'grain_diameter', 'days_of_incubation'
  x_unit         TEXT NOT NULL,
  y_variable     TEXT NOT NULL,          -- -> vocab:variable
  y_unit         TEXT NOT NULL,
  is_cumulative  INTEGER NOT NULL DEFAULT 0 CHECK (is_cumulative IN (0,1)),
  basis          TEXT,                   -- 'mass','volume'
  method_id      TEXT REFERENCES method(method_id),
  source_id      TEXT NOT NULL REFERENCES source(source_id),
  source_locator TEXT,
  note           TEXT
);

CREATE TABLE IF NOT EXISTS series_point (
  series_id   TEXT NOT NULL REFERENCES series(series_id),
  seq         INTEGER NOT NULL,
  x           REAL,                      -- point x, or NULL for bins
  x_low       REAL,                      -- bin lower edge (NULL = open)
  x_high      REAL,                      -- bin upper edge (NULL = open)
  y           REAL NOT NULL,
  y_as_given  TEXT,
  PRIMARY KEY (series_id, seq)
);

-- (c) Links out to archives that hold data we do not copy (sequences, raw
--     spectra, images). We store the accession, never the sequences.
CREATE TABLE IF NOT EXISTS external_record (
  external_id    TEXT PRIMARY KEY,
  sample_id      TEXT REFERENCES sample(sample_id),
  sf_id          TEXT REFERENCES sampling_feature(sf_id),
  archive        TEXT NOT NULL,          -- 'ENA','SRA','DDBJ','NCBI BioSample','EPIC (AWI)','Neotoma','PANGAEA','Zenodo'
  accession_type TEXT NOT NULL,          -- 'biosample','study','run','analysis','dataset','file'
  accession      TEXT NOT NULL,          -- e.g. 'SAMEA1234567', 'PRJEB12345', 'hdl:10013/epic.49667.d001'
  url            TEXT,
  content        TEXT,                   -- what it holds, e.g. 'MOTU x sample read-count table incl. sequences'
  metadata_standard TEXT,                -- e.g. 'MIxS v7 sediment / ENA ERC000021'
  source_id      TEXT REFERENCES source(source_id),
  CHECK ((sample_id IS NOT NULL) + (sf_id IS NOT NULL) = 1)
);

-- ---------------------------------------------------------------------
-- Ages that are interpretations (calibrated ranges, model ages,
-- stratigraphic assignments). Measured radiometric ages are measurements
-- (variable 'c14_age_conventional' etc.) on a dated sample/fraction.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS age_assignment (
  age_id          TEXT PRIMARY KEY,       -- PROBE identifier of the age assignment
  sample_id       TEXT REFERENCES sample(sample_id),   -- the sample the age applies to; exactly one of sample_id, interval_id and aggregate_id is set
  interval_id     TEXT REFERENCES interval(interval_id),   -- the interval the age applies to
  aggregate_id    TEXT REFERENCES aggregate(aggregate_id),   -- the aggregate (published summary) the age applies to
  age_kind        TEXT NOT NULL CHECK (age_kind IN   -- kind of age: calibrated_14c, age_model, stratigraphic_assignment, osl, irsl, u_th, tephra, cl36 or as_given_unspecified
                    ('calibrated_14c','age_model','stratigraphic_assignment','osl','irsl','u_th','tephra',
                     'cl36','as_given_unspecified')),
  based_on_measurement_id TEXT REFERENCES measurement(measurement_id),   -- the measured value the age is derived from (e.g. a conventional radiocarbon age), when there is one
  value           REAL,                   -- the age (point or central value), in unit
  value_min       REAL,                   -- lower bound of the age range (e.g. of a calibrated range), in unit
  value_max       REAL,                   -- upper bound of the age range, in unit
  unit            TEXT,                   -- 'cal yr BP', 'ka', 'yr BP'; NULL for a named unit ('Holocene')
  confidence      TEXT,                   -- e.g. '2 sigma'
  calibration     TEXT,                   -- e.g. 'IntCal13 (as stated by source)'
  value_as_given  TEXT,                   -- the age as printed by the source, verbatim (e.g. a range or a named stratigraphic unit)
  source_id       TEXT NOT NULL REFERENCES source(source_id),   -- the source of the age
  source_locator  TEXT,                   -- where in the source the age is given (table, figure, page)
  qc_flag         TEXT NOT NULL DEFAULT 'unchecked' CHECK (qc_flag IN ('unchecked','good','questionable','bad','corrected')),   -- quality flag: unchecked, good, questionable, bad or corrected (see qc_note)
  qc_note         TEXT,                   -- why the age was flagged or corrected
  CHECK ((sample_id IS NOT NULL) + (interval_id IS NOT NULL) + (aggregate_id IS NOT NULL) = 1)
);

-- ---------------------------------------------------------------------
-- Identity assertions: the cross-dataset join, made explicit and auditable.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS identity_assertion (
  assertion_id  TEXT PRIMARY KEY,   -- PROBE identifier of the identity assertion
  entity_kind   TEXT NOT NULL CHECK (entity_kind IN ('site','sampling_feature','interval','sample','aggregate','measurement','occurrence')),   -- kind of the two linked records: site, sampling_feature, interval, sample, aggregate, measurement or occurrence
  a_id          TEXT NOT NULL,          -- PROBE identifier of the first record; the assertion reads a_id <relation> b_id (for same_result_as, a_id is the re-reported copy)
  b_id          TEXT NOT NULL,          -- PROBE identifier of the second record (for same_result_as, the original report)
  relation      TEXT NOT NULL CHECK (relation IN   -- same_as (the same physical thing), same_result_as (the same value reported twice), subsample_of, split_from, located_within, overlaps, co_located_sibling (distinct records at one place) or different_from
                  ('same_as','same_result_as','subsample_of','split_from','located_within',
                   'overlaps','co_located_sibling','different_from')),
  confidence    TEXT NOT NULL CHECK (confidence IN ('certain','probable','possible')),   -- certain, probable or possible; only certain and probable same_as links join records in the unique counts
  evidence      TEXT NOT NULL,          -- JSON list, e.g. ["label_match","value_fingerprint:TOC+d13C"]
  conflict_note TEXT,                   -- what disagrees (depth, coordinates, N)
  asserted_by   TEXT NOT NULL,          -- person_id or 'rule:<name>'
  asserted_on   TEXT NOT NULL,          -- date the assertion was made, ISO 8601
  CHECK (a_id <> b_id)
);

-- QC issues found by the validator or by curators; linked to anything.
CREATE TABLE IF NOT EXISTS qc_issue (
  issue_id     TEXT PRIMARY KEY,        -- PROBE identifier of the issue
  entity_kind  TEXT NOT NULL,           -- table of the flagged record, e.g. measurement, sample, sampling_feature, interval, site, source
  entity_id    TEXT NOT NULL,           -- PROBE identifier of the flagged record
  rule         TEXT NOT NULL,           -- e.g. 'dexcess_consistency', 'depth_top_gt_bottom'
  severity     TEXT NOT NULL CHECK (severity IN ('info','warning','error')),   -- info, warning (record loaded and flagged) or error
  message      TEXT NOT NULL,           -- what the check found, in plain text
  status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','accepted','fixed','wont_fix')),   -- review status of the issue: open (not yet reviewed), accepted, fixed or wont_fix
  raised_by    TEXT NOT NULL,           -- 'rule:<name>' for an automatic check, else the identifier of the curator
  raised_on    TEXT NOT NULL            -- date the issue was raised, ISO 8601
);

-- Physical entities (derived): connected components of the certain/probable same_as
-- identity assertions. Rebuilt from identity_assertion by the linkage step on every run;
-- holds no data of its own. Records not listed here are a physical entity of their own.
CREATE TABLE IF NOT EXISTS physical_entity (
  entity_kind  TEXT NOT NULL CHECK (entity_kind IN ('site','sampling_feature','sample')),   -- kind of record: site, sampling_feature or sample
  entity_id    TEXT NOT NULL,     -- PROBE identifier of the record (site_id, sf_id or sample_id)
  physical_id  TEXT NOT NULL,     -- identifier of the physical entity, shared by all records joined by certain or probable same_as assertions
  n_members    INTEGER NOT NULL,  -- number of records in the database that describe this physical entity
  is_canonical INTEGER NOT NULL CHECK (is_canonical IN (0,1)),   -- 1 for the record that represents the group (the one loaded first), else 0
  PRIMARY KEY (entity_kind, entity_id)
);
CREATE INDEX IF NOT EXISTS ix_physical_id ON physical_entity(physical_id);

-- People and organisations in roles (collector, the authors, analyst, driller)
CREATE TABLE IF NOT EXISTS agent_role (
  entity_kind TEXT NOT NULL,
  entity_id   TEXT NOT NULL,
  person_id   TEXT REFERENCES person(person_id),
  org_id      TEXT REFERENCES organization(org_id),
  role        TEXT NOT NULL CHECK (role IN ('collector','pi','analyst','driller','contractor','curator','compiler')),
  CHECK ((person_id IS NOT NULL) + (org_id IS NOT NULL) >= 1)
);
