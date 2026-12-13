# Sample identifiers: PSDB IDs and IGSNs

Every fact below comes from a document saved under `sources/standards/ids/` (with its URL) and
read on 2026-10-02. Rules marked **[the authors]** need a decision by H. Lantuit before anything is
registered. Nothing has been registered or sent.

## Facts this policy rests on
- **IGSNs are DOIs.** "IGSN IDs are functionally DataCite DOIs"
  (support.datacite.org/docs/igsn-faq). They are created in an "IGSN ID Catalog Repository" with
  `resourceTypeGeneral = PhysicalObject`. "The syntax of the DOI suffix is up to your
  institution" (registering-igsn-ids). Drafts need no metadata, so an ID can be reserved in the
  field.
- **Old IGSN handles keep resolving.** Existing handles were re-registered as DOIs and aliased
  (DataCite blog, 28 Oct 2021). Checked on two live handles:
  - `10273/GFHLL22287` -> `10.60510/GFHLL22287`
  - `10273/IECJCJ098` -> `10.58052/IECJCJ098`

  GFZ records keep the old form as `relatedIdentifier IsIdenticalTo 10273/...`.
- **GFZ is an IGSN agent, and AWI already uses it.**
  - GFZ's prefix is `10.60510` ("GFZ IGSN Sample Catalogue", IGSN e.V. agent list).
  - GFZ "is keeping the original IGSN namespaces (GF or IGSN) that are followed by
    sub-namespaces". New users "apply for a sub-namespace via email to igsn@gfz.de". Batches go
    in with the FAIR SAMPLES Template v2.0 (doi:10.5281/zenodo.7520015).
  - The GFZ namespace list contains **AW / ENV / AWI** and **AW / FWI / AWI**.
  - The DataCite API returns **3804** DOIs `10.60510/awfwi#####`, e.g. `10.60510/awfwi03804`,
    publisher "GFZ Data Services". Child records point to their parents with `IsPartOf`.
- **PANGAEA does not mint IGSNs.** This is negative evidence only: PANGAEA has no prefix on the
  IGSN e.V. list, and DataCite has 0 PhysicalObject records with publisher PANGAEA.
- **Consumed samples can be registered.** "Non-persistent material samples may be registered with
  IGSN IDs ... the sample metadata should provide clear information on the current status"
  (igsn-id-use-cases). A destroyed sample is recorded as `dateType=Other`,
  `dateInformation=Destroyed` (igsn-id-metadata-recommendations).
- **Hierarchy and alternate IDs.**
  - Children use `IsPartOf`/`IsDerivedFrom` to point to their parents.
  - Only `IsPartOf`/`HasPart` create DataCite Event Data.
  - Local IDs go in `alternateIdentifier` with type `local`.

## Rules
1. **Every entity gets a PSDB ID at ingest.**
   - Format: `<kind>:<12 Crockford base32>`, e.g. `smp:7K3MQ9X2ZB4F`; kinds are site, sf, int,
     smp, agg, msr, occ...
   - The ID is opaque. It is minted once (UUID4-based, `gidb/ids.py:mint`) and never derived
     from depth, site name, ice type or anything else that can be corrected later.
   - Example bundles use `ids.stable()` (UUIDv5 of a natural key) only so the examples rebuild
     identically. Once loaded, those IDs are opaque too.
2. **Existing IGSNs are kept, never re-minted.**
   - `sample.igsn` holds the DOI form, lower-case, without resolver (`10.60510/gfhll22287`).
   - A legacy handle (`10273/...`) also goes into `alternate_identifier(scheme='igsn_legacy_handle')`.
   - `sample.igsn` is UNIQUE. A harvester that sees an IGSN must attach to that sample, not
     create a new one.
   - **[the authors]** Should harvesters also query the DataCite API (prefixes 10.60510, 10.58052 ...) for
     IGSNs of samples whose sources do not print them?
3. **Legacy samples without an IGSN keep their PSDB ID.** All other labels go into
   `alternate_identifier`:
   - lab numbers, e.g. GFZ `G013527` in E2
   - field labels
   - BioSample accessions

   If one of them is later registered, the PSDB ID goes into the IGSN record as
   `alternateIdentifier type="local"`, so both resolve to each other.
4. **What may get an IGSN.**

   | Record | IGSN? | Why |
   |---|---|---|
   | Cores, boreholes, exposures, slump faces (`sampling_feature`) | yes, as parent objects (`Core`, `Bore Hole`, `Terrestrial Section`) | the FAIR template is built around Parent -> Child |
   | Physically existing samples (`physical_status` curated / exists_uncurated) | yes | standard use |
   | Consumed samples listed in a dataset (thawed ice, extracted pore water) | **[the authors]** allowed by DataCite; register only with the owner's consent, with `sampleAccess=destroyed` | we compiled them, we did not collect them |
   | Samples known only from literature (`existence_evidence=described_in_literature`) | no by default | nobody can check them, and the owner is unknown |
   | Aggregates | never | they are not physical objects |
   | Ice bodies / transects as such | no | they are features, not samples; their samples point to the core/exposure parent |

5. **Who registers.** An IGSN should be registered by the institution that holds or collected the
   sample.
   - **[the authors]** For AWI-collected material (most of E2, E3, E5, E8, E9): register through AWI's
     existing GFZ namespace (AW/ENV or AW/FWI), or ask igsn@gfz.de for an AW sub-namespace for
     this project.
   - **[the authors]** For third-party samples (GSC, MSU, Vasil'chuk...): do not mint. Keep PSDB IDs and
     offer each owner the generated batch.
6. **Suffix syntax.** If a namespace is granted, use `<namespace><sequence>` as GFZ does (e.g.
   `awfwi03804`). The sequence is assigned at registration. The suffix never encodes site, depth
   or ice type. The PSDB-ID <-> IGSN mapping lives in `sample.igsn`.
7. **Merges and splits never delete an ID.**
   - When two PSDB samples turn out to be one (`identity_assertion same_as, certain`), the older
     ID stays canonical. The other is kept as `alternate_identifier(scheme='psdb_superseded')`
     and its occurrences are re-pointed.
   - A split mints new IDs. The old ID stays as an alias of the parent.
   - With IGSNs the same applies: a duplicate IGSN gets `IsIdenticalTo` in DataCite, never a
     deletion.
8. **Registration output** (`gidb.exports.igsn_batch`; nothing is sent):
   - `igsn_fair_samples_batch.csv`, in FAIR SAMPLES Template column names. It has a
     `_missing_mandatory` and a `_register_recommendation` column. In the example build all
     344 rows (6 parents, 338 samples) lack `affiliation`, which is not in our data. 24 rows also
     lack `collector`: EC-01 names a contractor company, not a person.
   - `igsn_datacite_drafts.NOT_SENT.json`, one DataCite JSON:API draft per sample:
     - PhysicalObject, titles, creators (ORCID where known), geoLocations
     - `alternateIdentifier` local
     - `IsReferencedBy` links to the datasets that report the sample
     - `IsPartOf` links to parents, added only once the parent's IGSN exists
