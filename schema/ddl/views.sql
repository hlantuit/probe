-- =====================================================================
-- PSDB presentation views (read-only). Created by gidb.loader.finalize().
-- These are the query surface for the web/portal layer and for exports.
-- =====================================================================

-- Positions pivoted per sample: one column per axis (point value or midpoint).
-- A subsample without positions of its own inherits those of its nearest ancestor
-- (position_inherited = 1); nothing is copied into the position table.
DROP VIEW IF EXISTS v_sample_position;
CREATE VIEW v_sample_position AS
WITH RECURSIVE anc(sample_id, ancestor_id, lvl) AS (
  SELECT sample_id, sample_id, 0 FROM sample
  UNION ALL
  SELECT a.sample_id, s.parent_sample_id, a.lvl + 1
  FROM anc a JOIN sample s ON s.sample_id = a.ancestor_id
  WHERE s.parent_sample_id IS NOT NULL AND a.lvl < 10
),
src AS (
  SELECT a.sample_id, a.ancestor_id, a.lvl FROM anc a
  WHERE EXISTS (SELECT 1 FROM position p WHERE p.sample_id = a.ancestor_id)
    AND a.lvl = (SELECT MIN(a2.lvl) FROM anc a2 WHERE a2.sample_id = a.sample_id
                 AND EXISTS (SELECT 1 FROM position p2 WHERE p2.sample_id = a2.ancestor_id))
)
SELECT src.sample_id,
  -- every length is converted to metres by its unit (before 2026-10-16 positions stored in cm were reported as metres)
  MAX(CASE WHEN axis='depth_below_surface' THEN COALESCE(value,(top+bottom)/2.0,top,bottom) * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END) AS depth_m,
  MAX(CASE WHEN axis='depth_below_surface' THEN top * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END)     AS depth_top_m,
  MAX(CASE WHEN axis='depth_below_surface' THEN bottom * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END)  AS depth_bottom_m,
  MAX(CASE WHEN axis='elevation_asl' THEN COALESCE(value,(top+bottom)/2.0,top,bottom) * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END) AS elevation_m_asl,
  MAX(CASE WHEN axis='height_above_base' THEN COALESCE(value,(top+bottom)/2.0) * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END) AS height_above_base_m,
  MAX(CASE WHEN axis IN ('distance_along_transect','distance_from_wedge_centre') THEN COALESCE(value,(top+bottom)/2.0) * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END) AS distance_m,
  MAX(CASE WHEN axis='sequence_index' THEN value END) AS sequence_index,
  GROUP_CONCAT(DISTINCT axis || ':' || basis) AS axes_present,
  MAX(src.lvl > 0) AS position_inherited
FROM src JOIN position p ON p.sample_id = src.ancestor_id
GROUP BY src.sample_id;

DROP VIEW IF EXISTS v_interval_position;
CREATE VIEW v_interval_position AS
SELECT interval_id,
  MAX(CASE WHEN axis='depth_below_surface' THEN top * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END)    AS depth_top_m,
  MAX(CASE WHEN axis='depth_below_surface' THEN bottom * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END) AS depth_bottom_m,
  MAX(CASE WHEN axis='elevation_asl' THEN top * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END)          AS elev_top_m,
  MAX(CASE WHEN axis='elevation_asl' THEN bottom * (CASE p.unit WHEN 'cm' THEN 0.01 WHEN 'mm' THEN 0.001 WHEN 'km' THEN 1000.0 ELSE 1.0 END) END)       AS elev_bottom_m
FROM position p WHERE interval_id IS NOT NULL GROUP BY interval_id;

-- One row per sample with full context. n_sources = how many datasets/papers
-- mention it (the cross-dataset join made visible).
DROP VIEW IF EXISTS v_sample_context;
CREATE VIEW v_sample_context AS
SELECT s.sample_id, s.igsn, s.sample_kind, s.material_type_code,
       s.ice_form_code, s.ice_genesis_code, s.ice_genesis_basis, s.ice_timing_code, s.ice_type_as_given,
       s.parent_sample_id, s.physical_status, s.existence_evidence,
       COALESCE(s.label, (SELECT o.label_as_given FROM occurrence o WHERE o.entity_kind='sample' AND o.entity_id=s.sample_id
         AND o.label_as_given IS NOT NULL ORDER BY o.occurrence_id LIMIT 1)) AS label,
       f.sf_id, f.label_as_given AS sf_label, f.sf_type_code, f.surface_elevation_m,
       si.site_id, si.name AS site_name, si.country_code,
       COALESCE(f.lat, si.lat) AS lat, COALESCE(f.lon, si.lon) AS lon,
       COALESCE(f.location_uncertainty_m, si.location_uncertainty_m) AS location_uncertainty_m,
       COALESCE(f.location_accuracy_code, si.location_accuracy_code) AS location_accuracy_code,
       p.depth_m, p.depth_top_m, p.depth_bottom_m, p.elevation_m_asl, p.height_above_base_m,
       p.distance_m, p.sequence_index, p.axes_present,
       (SELECT COUNT(DISTINCT o.source_id) FROM occurrence o WHERE o.entity_kind='sample' AND o.entity_id=s.sample_id) AS n_sources,
       (SELECT COUNT(*) FROM measurement m WHERE m.sample_id=s.sample_id) AS n_measurements
FROM sample s
JOIN sampling_feature f ON f.sf_id = s.sf_id
JOIN site si ON si.site_id = f.site_id
LEFT JOIN v_sample_position p ON p.sample_id = s.sample_id;

-- Long measurement table with subject context and provenance (the export basis).
DROP VIEW IF EXISTS v_measurement_long;
CREATE VIEW v_measurement_long AS
SELECT m.measurement_id,
       CASE WHEN m.sample_id IS NOT NULL THEN 'sample' WHEN m.interval_id IS NOT NULL THEN 'interval'
            WHEN m.sf_id IS NOT NULL THEN 'sampling_feature' ELSE 'aggregate' END AS subject_kind,
       COALESCE(m.sample_id, m.interval_id, m.sf_id, m.aggregate_id) AS subject_id,
       COALESCE(s.sf_id, i.sf_id, m.sf_id, a.sf_id) AS sf_id,
       COALESCE(f.site_id, a.site_id) AS site_id,
       m.variable_code, vt.family, m.statistic, m.value_as_given, m.unit_as_given, m.censoring,
       m.detection_limit, m.value_num, m.value_low, m.value_high, m.value_text,
       m.value_norm, m.value_low_norm, m.value_high_norm, m.unit_norm,
       m.uncertainty, m.uncertainty_kind, m.is_derived, m.digitised_from_figure,
       m.qc_flag, m.qc_note, m.source_id, src.doi AS source_doi, m.source_locator,
       mt.name_as_given AS method
FROM measurement m
LEFT JOIN sample s ON s.sample_id = m.sample_id
LEFT JOIN interval i ON i.interval_id = m.interval_id
LEFT JOIN aggregate a ON a.aggregate_id = m.aggregate_id
LEFT JOIN sampling_feature f ON f.sf_id = COALESCE(s.sf_id, i.sf_id, m.sf_id, a.sf_id)
LEFT JOIN source src ON src.source_id = m.source_id
LEFT JOIN method mt ON mt.method_id = m.method_id
LEFT JOIN vocab_term vt ON vt.slot='variable' AND vt.code = m.variable_code;

-- Plot-ready profile/transect points. The sampling-feature type picks the axis:
-- cores/boreholes/pits -> depth; exposures and vertical transects -> elevation (else depth);
-- horizontal transects -> distance (else sequence index).
DROP VIEW IF EXISTS v_plot_points;
CREATE VIEW v_plot_points AS
SELECT x.*, CASE x.plot_axis WHEN 'depth_below_surface' THEN x.depth_m WHEN 'elevation_asl' THEN x.elevation_m_asl
                 WHEN 'distance' THEN x.distance_m WHEN 'sequence_index' THEN x.sequence_index END AS plot_position
FROM (
  SELECT ml.sf_id, f.label_as_given AS sf_label, f.sf_type_code, ml.subject_id, ml.variable_code,
         ml.value_norm, ml.unit_norm, ml.qc_flag, ml.source_id, p.position_inherited,
         p.depth_m, p.elevation_m_asl, p.distance_m, p.sequence_index,
         CASE
           WHEN f.sf_type_code = 'transect_horizontal' AND p.distance_m IS NOT NULL THEN 'distance'
           WHEN f.sf_type_code = 'transect_horizontal' AND p.sequence_index IS NOT NULL THEN 'sequence_index'
           WHEN f.sf_type_code IN ('exposure','transect_vertical','thaw_slump_headwall','ice_body')
                AND p.elevation_m_asl IS NOT NULL THEN 'elevation_asl'
           WHEN p.depth_m IS NOT NULL THEN 'depth_below_surface'
           WHEN p.elevation_m_asl IS NOT NULL THEN 'elevation_asl'
           WHEN p.distance_m IS NOT NULL THEN 'distance'
           WHEN p.sequence_index IS NOT NULL THEN 'sequence_index'
         END AS plot_axis
  FROM v_measurement_long ml
  JOIN v_sample_position p ON p.sample_id = ml.subject_id
  JOIN sampling_feature f ON f.sf_id = ml.sf_id
  WHERE ml.subject_kind = 'sample' AND ml.statistic = 'value' AND ml.value_norm IS NOT NULL
) x;

-- Which sources carry which sample: the join across datasets.
DROP VIEW IF EXISTS v_sample_sources;
CREATE VIEW v_sample_sources AS
SELECT o.entity_id AS sample_id, COUNT(DISTINCT o.source_id) AS n_sources,
       GROUP_CONCAT(DISTINCT COALESCE(src.doi, src.handle_or_url, src.source_id)) AS sources,
       GROUP_CONCAT(DISTINCT o.label_as_given) AS labels_as_given
FROM occurrence o JOIN source src ON src.source_id = o.source_id
WHERE o.entity_kind = 'sample' GROUP BY o.entity_id;

-- Per sampling feature: which measurement families are present, from how many datasets.
DROP VIEW IF EXISTS v_feature_families;
CREATE VIEW v_feature_families AS
SELECT ml.sf_id, f.label_as_given AS sf_label, ml.family,
       COUNT(*) AS n_values, COUNT(DISTINCT ml.source_id) AS n_sources,
       GROUP_CONCAT(DISTINCT ml.source_doi) AS source_dois
FROM v_measurement_long ml JOIN sampling_feature f ON f.sf_id = ml.sf_id
GROUP BY ml.sf_id, ml.family;

-- Site inventory for the map / search page.
DROP VIEW IF EXISTS v_site_inventory;
CREATE VIEW v_site_inventory AS
SELECT si.site_id, si.name, si.lat, si.lon, si.location_uncertainty_m, si.location_accuracy_code,
       si.known_only_from_literature,
       (SELECT COUNT(*) FROM sampling_feature f WHERE f.site_id = si.site_id) AS n_features,
       (SELECT COUNT(*) FROM sample s JOIN sampling_feature f ON f.sf_id=s.sf_id WHERE f.site_id=si.site_id) AS n_samples,
       (SELECT COUNT(*) FROM aggregate a WHERE a.site_id = si.site_id) AS n_aggregates,
       (SELECT GROUP_CONCAT(DISTINCT ml.family) FROM v_measurement_long ml WHERE ml.site_id = si.site_id) AS families,
       (SELECT GROUP_CONCAT(DISTINCT s.ice_form_code) FROM sample s JOIN sampling_feature f ON f.sf_id=s.sf_id
          WHERE f.site_id=si.site_id AND s.ice_form_code IS NOT NULL) AS ice_forms,
       (SELECT GROUP_CONCAT(DISTINCT s.ice_genesis_code) FROM sample s JOIN sampling_feature f ON f.sf_id=s.sf_id
          WHERE f.site_id=si.site_id AND s.ice_genesis_code IS NOT NULL) AS ice_geneses
FROM site si;

-- Open QC issues with readable context.
DROP VIEW IF EXISTS v_qc_open;
CREATE VIEW v_qc_open AS
SELECT q.severity, q.rule, q.entity_kind, q.entity_id, q.message FROM qc_issue q WHERE q.status='open';
