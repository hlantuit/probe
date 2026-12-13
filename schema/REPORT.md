# schema/ — REPORT (agent 2: data model, presentation, sample-ID scheme)

> Returned as text by agent 2 on 2026-10-02 (subagents cannot write report files) and saved
> verbatim by the coding assistant. The coding assistant's own verification is appended at the end.

**Summary**
1. One relational model holds every data shape in the brief, for all permafrost samples (not only ice). It is SQLite inside a GeoPackage. The JSON Schema for exchanging records is generated from the DDL, and releases go out as a Frictionless package of CSV + Parquet.
2. Nine example bundles plus one shared context bundle are built from sources I downloaded and read (PANGAEA, GSC Open File 6041, AWI EPIC, Meyer 2002, Zimmermann 2017). They load and validate, and all 38 end-to-end checks pass. One check re-reads 1,790 values from the source files and finds 0 mismatches.
3. Linking the same sample across datasets is built in: the occurrence table records each place a sample appears, and the identity_assertion table records the link with its evidence. Core BK-8 is joined across 6 sources. 35 MKh-3 ice samples are each found in two PANGAEA datasets. 20 of 20 GFZ values that were republished in a second dataset are linked so they are counted once.
4. The validator found real errors in published data:
   - δ18O and δD are swapped in 18 of 18 rows of PANGAEA.884614.
   - BK-8 GFZ subsamples sit 0.05–0.28 m above the core segment that carries their values in another dataset.
   - One dataset labels heights as depths.
   - Two coordinate sets for thaw slump D are 8.9 km apart.
   - A "dry mass" water content is actually on a wet basis.
5. decisions of the authors are needed on: the IGSN route (AWI's existing GFZ namespace, a new sub-namespace, or none), whether to mint IGSNs for other institutions' and consumed samples, licence handling, hosting (AWI database plus PANGAEA releases), and a default location radius when a source gives no positioning method.

## 1. Deliverables (all under schema\)

**Design documents**
- `MODEL.md`: entity model, how each data shape is encoded, design rules, what was borrowed from each standard, why this physical format, validator rules.
- `ID_POLICY.md`: the PSDB ID and IGSN policy, with the facts it rests on.
- `PRESENTATION.md`: query views, plotting rules, exports, a portal proposal.

**Schema, code and vocabulary**
- `ddl/schema.sql`: 27 tables. `ddl/views.sql`: 9 views.
- `jsonschema/record_bundle.schema.json`: generated from the DDL by `gidb/jsonschema_gen.py`. A test fails if the two drift apart.
- `gidb/`, the Python package:
  - `parse.py`: verbatim values, censoring, ranges, coordinate precision, detection of whole-minute coordinates.
  - `units.py`, `ids.py`, `gpkg.py`.
  - `validator.py`: validation rules.
  - `loader.py`: builds the database and loads bundles.
  - `exports.py`: the six export formats.
- `vocab_provisional/provisional_terms.csv`: 88 placeholder terms in 7 vocabulary slots. They are clearly marked provisional and will be replaced by agent 1's `nomenclature/vocab/*.csv`; the loader reads that folder automatically once it exists.

**Examples, tests and tools**
- `examples/build_examples.py`, `examples/_lib.py`: build `examples/00_context.json` and `E1`…`E9`.
- `tests/test_all.py`: 38 end-to-end checks.
- `tools/plot_examples.py`: draws the three plot types from the database views. `tools/pangaea_search.py`: PANGAEA search helper.

**Generated output (`out/`)**
- `psdb_examples.gpkg`: the example database.
- `exports/`:
  - `pangaea_flat/*.tab` (10 files)
  - `inice_ice_content.csv`
  - `igsn_fair_samples_batch.csv` and `igsn_datacite_drafts.NOT_SENT.json`
  - `carbon_iscn3_layer.csv` and `carbon_palmtag2022_sample.csv`
  - `permhg_soil_hg.csv`
  - `datapackage/` (26 resources)
- `figures/`: `bk8_depth_profile.png`, `mkh3_transect.png`, `duvanny_yar_face.png`.

**Sources**
- `sources/`: every document and dataset I used (124 MB, no file over 50 MB).
- `sources/standards/{ids,oms_pangaea_mixs,compilations}/`: standards documents saved by three research subagents I ran. They downloaded primary documents and read them; I spot-checked the key facts against those files.

**Run it**
```
cd schema
.venv/Scripts/python examples/build_examples.py
.venv/Scripts/python tests/test_all.py
.venv/Scripts/python -m gidb.loader out/psdb_examples.gpkg examples/00_context.json examples/E*.json
.venv/Scripts/python -m gidb.exports out/psdb_examples.gpkg out/exports
.venv/Scripts/python tools/plot_examples.py out/psdb_examples.gpkg out/figures
```

## 2. Entity model (details in MODEL.md)

**Hierarchy**
- `site`: a named locality with its best point. Location accuracy is required: an accuracy class, an uncertainty in metres, and the basis for that number.
- `sampling_feature`: exposure, core, borehole, transect, pit, ice body, or the locality of grab samples. It equals a PANGAEA Event and an OMS SpatialSample. Features can nest, and each one states the zero point of its depth, height and distance axes.
- `interval`: a described stretch of a feature, e.g. a cryostratigraphic unit, a lithology, an NRC ice code, or a core segment.
- `sample`: physical material of any type (sediment, peat, bulk frozen core, ice, pore water, meltwater, gas, plant macrofossil). It equals an OMS MaterialSample and an IGSN object. Subsamples hang off `parent_sample_id`.

**Results**
- `measurement`: generic. Each value records variable, statistic, value as given, unit as given, censoring and detection limit, normalised value and unit, uncertainty, method, lab, source, source locator, digitised-from-figure flag and QC flag.
- `assemblage` + `taxon_count`: taxon-by-count results (pollen, sedaDNA MOTUs, …).
- `series` + `series_point`: grain-size distributions, sieve curves, incubation time series.
- `external_record`: links to sequence or data archives. Sequences are never stored.
- `age_assignment`: calibrated ages, model ages, stratigraphic names.
- `aggregate` + `aggregate_member`: honest summary records. They are never expanded into fake samples.

**Provenance and identity**
- `position`: any number per sample or interval, each on a named axis, marked as given, derived or inferred.
- `occurrence`: one appearance of an entity in one source, with everything that source said, verbatim.
- `identity_assertion`: the explicit link between two records (same_as, same_result_as, located_within, co_located_sibling, …), with confidence, evidence and what conflicts.

## 3. Standards: what was borrowed (full table in MODEL.md §2)
- **OMS (ISO 19156:2023 = OGC 20-082r4):**
  - SpatialSample becomes the sampling feature; positional accuracy becomes location uncertainty.
  - MaterialSample (with size and storageLocation) becomes the sample.
  - relatedSample-with-role becomes the parent link plus identity assertions; PreparationStep becomes the preparation fields.
  - Observation becomes the measurement; SampleCollection becomes the aggregate.
  - Not adopted: a separate Sampling class.
- **IGSN description kernel and DataCite 4.7:**
  - PhysicalObject resource type, parent links via IsPartOf/IsDerivedFrom, dataset links via IsReferencedBy.
  - Local IDs as alternateIdentifier of type "local"; destroyed samples dated "Other/Destroyed".
  - The kernel's materials and collectionMethods fields are borrowed as is.
- **GFZ FAIR SAMPLES Template v2.0:** the column names, the Parent/Child structure, and the controlled lists used in the IGSN batch export.
- **SESAR2:** depth min/max with a depth scale. This became an explicit axis plus a declared zero point on the feature.
- **PANGAEA:**
  - Event, Campaign, and parameter-level method and the authors.
  - Geocodes map onto position axes.
  - Collections map to `source.parent_source_id`.
  - The quality-flag prefixes (`<`, `?`, `/`) are used in the flat export.
- **ISCN3 layer:** the site → profile → layer hierarchy, and the layer columns used in the carbon export.
- **GTN-P (Biskaborn 2015):** borehole metadata fields and coordinate-precision fields. GTN-P has no sample classes, which is the gap PSDB fills.
- **IRYP v2** (442 field sites, 22 fields): its positioning-accuracy field (GPS vs. estimated on maps), the flag for sites known only from literature, the citation language (added as `source.language`), and parsing of text ranges and comma decimals.
- **MIxS 7.0.1 and ENA checklists ERC000021/22:** the `external_record` table, accession formats, and a field mapping. The ENVO environment terms are not in the model yet.
- **Darwin Core:** `materialSampleID`. **PermHg, Palmtag 2022, NCSCD:** export column layouts.
- **InICE:** its 2025 application PDF defines no data fields, so the InICE export is a proposed layout.

## 4. Sample-ID scheme (ID_POLICY.md)
- **PSDB IDs.** Every record gets an opaque internal ID at ingest, e.g. `smp:7K3MQ9X2ZB4F`. It is minted once and never derived from depth, name or ice type. Merging two records keeps the older ID as canonical and stores the other as an alias; nothing is deleted.
- **Existing IGSNs are kept, never re-minted.** The DOI form goes in `sample.igsn`, which is unique. Old handles (`10273/…`) go in `alternate_identifier`.
- **Facts I verified:**
  - IGSNs are DataCite DOIs.
  - GFZ's prefix is 10.60510, and new users ask for a sub-namespace at igsn@gfz.de.
  - AWI already holds GFZ namespaces AW/ENV and AW/FWI. The DataCite API returns 3,804 DOIs of the form `10.60510/awfwi#####`.
  - Old handles still resolve: I checked two live ones.
  - PANGAEA mints no IGSNs (negative evidence only).
  - DataCite allows registering consumed samples if their status is stated.
- **What gets an IGSN:**
  - Yes: cores, boreholes and exposures as parent objects, and physically existing samples.
  - authors' decision: consumed samples that appear in datasets.
  - No: samples known only from literature, and aggregates.
- **Batch export.** The FAIR-template CSV has 344 rows: 6 parents and 338 samples. Every row lacks the mandatory `affiliation`, which our data do not contain. 24 rows also lack `collector`, because EC-01 names a contracting company, not a person. Each row has a `_missing_mandatory` column saying what is missing. The DataCite JSON drafts were never sent.

## 5. Why this physical format
- **Canonical store: SQLite as a GeoPackage.**
  - The data form a graph (sample trees, nested features, identity links, aggregate members), and foreign keys keep it consistent.
  - It is a single portable file, and QGIS/GDAL open `site` and `sampling_feature` as point layers (checked with GDAL 3.12.4).
  - It needs only the Python standard library and moves to PostGIS unchanged if a multi-user service is needed.
- **Interchange: JSON record bundles** checked against a JSON Schema generated from the DDL. Agents 3 and 4 should hand over data in this form.
- **Release: Frictionless package with CSV + Parquet** per table. It declares primary and foreign keys and validates with frictionless 5.19.1. This is what would be deposited at PANGAEA or Zenodo.

## 6. Example records (9 shapes)

| Bundle | Shape | Real sources | What it shows |
|---|---|---|---|
| E1 | grab samples | PANGAEA.846074 (Kay Point ice wedge) | no depth means no position row; `<0.10` values stored as censored |
| E2 | multi-proxy core | BK-8 data in PANGAEA.847262, 867979, 870897 and 892942; AWI EPIC hdl:10013/epic.49667.d001 (DNA table); Zimmermann 2017 Table 1 | log units containing 92 segments; pore-water and meltwater extracts; 20 GFZ subsamples; pollen and DNA sibling subsamples; 14C on dated fractions; grain-size and incubation series; 6 sources joined |
| E3 | ice-wedge transect + cross-dataset link | PANGAEA.904088 + 615810 + 615733; Meyer 2002 Table 2 | 48-sample horizontal transect that reproduces the published Table 2 statistics; 35 samples linked across two datasets; two published summaries of the same wedge that disagree |
| E4 | vertical profile on an exposure | PANGAEA.919554 (Duvanny Yar) | elevation and depth both stored; analytical precision; minute-precision coordinates detected |
| E5 | massive ice on a slump face | PANGAEA.846074 + 809944 (Fritz 2011 Table 1) | samples with no position on the face; published averages whose samples are lost; a coordinate outlier; a site-level conflict |
| E6 | engineering borehole log | GSC OF6041 (doi:10.4095/226435), borehole EC-01 | lithology and NRC ice-code intervals; visible-ice % ranges; gravimetric moisture on a dry basis; salinity; Atterberg limits; sieve fractions; UTM coordinates converted |
| E7 | literature-only site, published average | PANGAEA.904104 row Mamontov Klyk | coordinates to 0.1°; n = 4 with mean ± sd; age as given; cited original kept verbatim ("Magens, 3005") |
| E8 | published average with its members | PANGAEA.884614 + Meyer 2002 | the summary is linked to its 35 members and reproduced from them; the swapped-column dataset |
| E9 | short core, contaminants + carbon | PANGAEA.987057 (Herschel YC24_TC1) | Hg, TOC, TN and dry bulk density; depth intervals given as text; same site as E5 |

I built the examples with a script from the downloaded files rather than by typing values. Every curation decision is in the code and in each bundle's `curation_notes`.

## 7. What was verified and how (`tests/test_all.py`, 38/38 pass)
- **Schema:** the committed JSON Schema equals one freshly generated from the DDL.
- **Loading:** all 10 bundles load with no errors, and all 9 shapes are covered.
- **Source re-read:** 1,790 values were re-read from the PANGAEA files independently of the builder, with 0 mismatches.
- **QC catches real problems:**
  - 18 of 18 swapped δ18O/δD rows are detected.
  - Meyer 2002's published statistics are reproduced from the PANGAEA samples: the upper MKh-3 transect (n = 48) and MKh-00 (n = 35), 12 statistics each.
  - The TSD coordinate conflict is flagged.
  - Duvanny Yar elevation + depth = 55 m holds for every sample.
- **GeoPackage:** GDAL opens it, the site and sampling-feature layers are point layers, the 8 site features are all read, and the geometry matches the lat/lon columns in 8 of 8 cases.
- **Validator rejects bad input** in 6 deliberately broken cases:
  - depth top below bottom
  - a "<" value not marked as censored
  - a dangling reference
  - a duplicate ID
  - a site without location uncertainty
  - a sample outside its interval
- **Views:** the cross-dataset view returns the 35 MKh-3 samples; the BK-8 join covers 6 families and 6 sources; the 40 GFZ value links mean each value is counted once; no DNA sequences are stored.
- **Exports run:**
  - The ISCN export uses the original TOC (3.5) rather than the republished GFZ copy (5.6).
  - The PermHg ratio formula RHgC = STHg/(SOC × 10) matches 2,303 of PermHg's own 2,482 soil rows. The other 179 rows come from 5 of 29 papers, where the value appears to be carried as reported.
  - The data package validates with frictionless.
- **Figures:** I opened all three and checked them by eye.

## 8. Problems found in the source data (recorded and flagged, never corrected)
1. **Swapped columns.** PANGAEA.884614, MKh-00-10-I: δ18O and δD are swapped in all 18 rows (δ18O ≈ −250 ‰). Swapping them back reproduces the published d-excess. The row elevation is 2 m but the event elevation is 1.5 m.
2. **BK-8 GFZ depth offset.** PANGAEA.847262 contains "TOC (GFZ)" and "δ13C (GFZ)" columns. Their values match all 20 GFZ samples in 867979 (TOC within 0.06 %, δ13C within 0.006 ‰). The GFZ depths, however, never fall inside the row that carries their values (0 of 20); 17 of 20 fall in the row just above, offset by 0.05–0.28 m. I recorded this as a conflict and did not resolve it.
3. **Water content basis.** 847262 labels water content as "dry mass [%]". The 19 wedge-ice segments all read exactly 100 %, which is only possible on a wet (total) mass basis. The 24 sediment segments read 66–85 %, against Zimmermann's stated 66–84 wt %. I flagged it as questionable and did not convert it.
4. **Two dates for the same depth.** The 847262 "Age model" gives 9.719 ± 0.048 ka for 0.25–0.35 m. Zimmermann Table 1 gives 9700 ± 50 yr BP at 0.3 m. At 0.7 m the two agree (10149).
5. **MKh-3 in PANGAEA.615733 vs Meyer 2002.**
   - Its "Depth top/bot" values (12.9 and 8.6) are heights; I re-encoded them on the elevation axis.
   - It gives N = 134 where Meyer 2002 gives N = 112, and heights 8.6–12.9 m where Meyer gives 8.35–12.75 m.
6. **MKh-3 in PANGAEA.615810.**
   - The event elevation is 2.0 m, but the wedge sits at about 8.35–12.75 m.
   - EC was entered under the parameter "Conductivity of soil/sediment" but measured on ice meltwater.
7. **Coarse coordinates.** PANGAEA.904088 gives 71.8/129.3 for samples whose 1998 event coordinates are 71.7897/129.3979.
8. **Thaw slump D coordinates (PANGAEA.846074).**
   - Events TSD-MI-6 and TSD09-6-* lie 8.9 km from the 2012 TSD point.
   - TSD12-MI-02 differs by 712 m from the other nine events (a possible transposed digit).
9. **Citation typos and missing scales.**
   - PANGAEA.904104 cites "Magens, 3005".
   - PANGAEA.846074 gives δ18O as "‰" with no reference scale. I curated it as VSMOW and noted why.
10. **GSC OF6041.**
    - The datum is stated both as NAD83 and as WGS84; the difference is about 1–2 m here.
    - The CD-ROM's 2009 licence is restrictive, but the repository record now says Open Government Licence – Canada.
11. **Duvanny Yar (PANGAEA.919554).**
    - The coordinates 68.616667/159.133333 are exact whole-minute conversions, so the precision is about ±1 km, not micrometres.
    - Labels are written inconsistently ("377- YuV/6").
12. **Where the DNA data are.** Zimmermann 2017 says the genetic data are in PANGAEA.870897, but that dataset holds pollen only. The DNA table is on AWI EPIC, linked from 870897's "Related to". I found no INSDC accession, though I did not search exhaustively.

## 9. Unverified or limited
- **Standards documents I could not get:**
  - The official ISCN template returns 404; I used a filled-in copy from the ISCN GitHub repository and the ISCN3 layer header.
  - The SESAR2 batch column keys sit behind a login.
  - GFZ fees and agreement terms were not stated on any page I read.
  - I found no public InICE data sheet.
  - I did not read the Palmtag 2022 paper text.
  - I did not check which MIxS version the ENA checklists track.
- **Facts I could not confirm:**
  - The Schirrmeister et al. 2016 reference for the BK-8 radiocarbon ages, and the Magens 2005 thesis, are unresolved.
  - I did not read the Fritz 2011 and 2015 articles themselves, only their PANGAEA tables.
  - No ROR IDs are filled in.
- **Choices I made that are interpretations or conventions:**
  - MKh-3 distances along the transect are inferred: (sample number − 6) × 0.1 m, using Meyer's "~10 cm" spacing.
  - BK-8 unit-4 segments were given the material "ice" because they lie in the ice-wedge unit.
  - "Basal glacier ice" is the source authors' interpretation, stored as an ice type.
  - The 100 m default location radius is a convention.
  - All 88 provisional vocabulary terms are placeholders.

## 10. Open decisions of the authors
1. **IGSN route:**
   - (a) AWI's existing GFZ namespace (AW/ENV or AW/FWI), or
   - (b) a new GFZ sub-namespace for this project, or
   - (c) registering directly with DataCite through an institutional membership, or
   - (d) no minting: PSDB IDs only, plus existing IGSNs.

   I recommend (a) or (b).
2. **Who gets an IGSN:** whether to mint for consumed samples, and for samples that belong to third parties. My recommendation is AWI material only, with the batch offered to other owners.
3. **Should harvesters look up existing IGSNs** by querying the DataCite API for samples whose sources do not print them?
4. **Licence of the compilation**, and how to handle restrictive sources: GSC's CD-ROM agreement vs Open Government Licence, and facts taken from articles under publisher copyright.
5. **Hosting.** My recommendation: the authoritative database at AWI (PostGIS or GeoPackage), with versioned Frictionless releases deposited at PANGAEA with DOIs. The alternative is a standalone GitHub/Zenodo setup.
6. **Default location radius** for coordinates whose positioning method is not stated (currently 100 m).
7. **Ice-type slot** (with agent 1): whether to split descriptive type ("massive ice") from genetic interpretation ("buried glacier ice").
8. **How much of the pollen and DNA count tables to store** (currently non-zero counts are stored and sequences never are).
9. **InICE export layout:** agree it with InICE through Jens Strauss.
10. **Personal data:** names and ORCIDs come from public PANGAEA headers; emails are never stored. Is that the rule?

## 11. What I need from the other agents
- **Agent 1 (vocabularies):**
  - CSV files in `nomenclature/vocab/*.csv` with columns `slot, code, label, definition, source_ref, canonical_unit, family`.
  - Slots: material_type, ice_type, cryostructure, variable, sampling_feature_type, sampling_device, location_accuracy, sediment_texture, stratigraphic_unit, licence, method, permafrost_zone.
  - A crosswalk for the NRC combination codes as found ("Frozen-Vx", "Vr-Vs", "Nbn", "Frozen-Nbn").
  - A device crosswalk to the SESAR/FAIR collection-method list.
  - ENVO terms for MIxS.
- **Agents 3 and 4 (harvesters):**
  - Emit JSON bundles that validate against `jsonschema/record_bundle.schema.json`.
  - Use the field names exactly as in that schema.
  - Keep `value_as_given`, `unit_as_given` and labels verbatim.
  - Give each measurement `source_id` plus `source_locator` written as `column "<header>"`, and give each row an occurrence with `source_locator` written as `row <column>=<value>`. The re-read test relies on these two conventions.
  - Write published means as aggregates, never as fake samples.
  - Never merge records yourselves; propose an `identity_assertion` with its evidence instead.
  - Agent 4 additionally: `digitised_from_figure` + `digitisation_note`, `source_citation` for compilations, `source.language`.

## 12. Proposed BRIEF changes
- Name `schema/jsonschema/record_bundle.schema.json` as the hand-over format between agents, and state the two locator conventions above.
- State in the ice-content family that gravimetric content must say its basis (dry or wet mass), because the two are routinely confused (finding 3 above).

## 13. Process notes
- I used three research subagents for the standards documents. They downloaded the primary texts into `sources/standards/` and read them there; I spot-checked the key facts against those files (FAIR template Guide sheet, AWI namespace in the DataCite response, PermHg metadata, DataCite guidance).
- I wrote nothing outside `schema/`.
- Downloads total 124 MB, all open access, no file over 50 MB.
- I moved 9 HTML error pages that PANGAEA returned for collections into `sources/pangaea/_error_pages/`; nothing was deleted.

---

## Verification by the coding assistant (added on save, 2026-10-02)
- Re-ran `tests/test_all.py` with `schema/.venv`: **38/38 checks passed**, same as reported.
- Finding 8.1 re-checked against the raw file `sources/pangaea/PANGAEA_884614.tab`, without the
  agent's code: the column headed δ18O holds −244 to −259 ‰ and the column headed δD holds −30.5 to −32.5 ‰,
  so the two are swapped. Swapping back reproduces the published d-excess
  (row Mkh00-10-I-1: −255.68 − 8 × (−32.20) = 1.92 vs 1.89 printed; row I-6: −249.33 − 8 × (−31.13) = −0.29 vs −0.28).
  Dataset the authors per the file header: L. Schirrmeister (AWI). Not reported to PANGAEA; that is the authors' call.
- Not re-checked by the coding assistant: findings 8.2–8.12, the standards facts in §3–4.
- Naming: "PSDB" and the package name `gidb` are the agent's working labels. The authors deferred the
  database name, so neither is adopted.

## decisions of the authors and changes since (coding assistant)
- 2026-10-02: hosting "might end on PANGAEA" (tentative); licence deferred.
- 2026-10-06, decision §10.7 **resolved: ice form and ice origin are separate fields.** `ice_type_code`
  replaced by `ice_form_code`, `ice_genesis_code`, `ice_genesis_basis` (CHECK: stated_by_source /
  inferred_by_compiler), `ice_genesis_note`, `ice_timing_code` on sample, interval and aggregate;
  views `v_sample_context` and the site summary (`ice_forms`, `ice_geneses`) updated; validator rule
  `ice_genesis_basis` added; `examples/build_examples.py` maps the retired codes through `ICE_SPLIT`.
  JSON schema, examples, database, exports and figures regenerated; 38/38 checks pass.
- 2026-10-06: ice density 0.917 g/cm3 for derived values (in `nomenclature/icecontent`).
- The 2026-10-06 backup was kept in the session scratchpad, which has since been purged. Backups now go
  to `ground-ice-sample-db/
- 2026-10-08 (decisions of the authors on the ArcSurf brief §8): `deposit_genesis_code`, `deposit_genesis_basis`
  (CHECK as for ice genesis) and `deposit_genesis_as_given` added to interval, sample and aggregate;
  validator rule `deposit_genesis_basis`; the loader reads ArcSurf's `deposit_genesis.csv` in place
  once it exists. Constants rho_mineral 2.65, rho_organic 1.30, OC->OM 2.0, rho_ice_project 0.917 added
  to `nomenclature/vocab/ice_content_constants.csv`. Decisions §10.5 (hosting) and the licence remain
  as before; map context from `internal_only` sources stays out of public releases. 38/38 checks pass.
