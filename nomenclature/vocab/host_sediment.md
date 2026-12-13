# Host sediment: grain size and organic content (V4)

**One reference scheme: USDA-NRCS soil texture** (Soil Survey Staff), with sand 2-0.05 mm, silt 0.05-0.002 mm, clay
<0.002 mm, the 12 texture classes, sand-size subclasses and rock-fragment modifiers of the Field Book (Schoeneberger
et al. 2012, v3.0; FB2012, opened from the soil-horizon helper's sources/), and the organic/mineral split of Keys to
Soil Taxonomy 13th ed. (2022): organic soil material >= 12 % organic C by weight. PROBE uses the Canadian System of Soil Classification (1998) cut since 2026-11-04: 17 % organic C, about 30 % organic matter.

Why this scheme: the most recent Shur-school standard (AND2026) is explicitly aligned with the USDA-NRCS Field Book,
and its cryogenic soil structure and size classes are Field-Book classes; the Shur-school engineering reports (SHUR2010,
STE2010) measure grain size by ASTM sieve/hydrometer and log USCS, which is crosswalked (crosswalks/xw_sediment.csv).
Texture-class boundaries are implemented from the NASIS particle-size estimator logic in the USDA-NCSS `aqp` R package
(2.3.2, ssc_to_texcl); the Soil Survey Manual (2017) text could not be opened (nrcs.usda.gov refused the connection).
The `soiltexture` R package draws the same classes with a 27.5 % (not 27 %) clay line - an implementation difference of
0.5 % clay that the authors should be aware of; we follow aqp/NASIS.

**Lithology families** (HS_FAM_*) are our own grouping for field words that are not USDA classes ('silt' meaning a
silty sediment, 'sandy silt', 'diamicton', 'loess-like', 'M+P silt', 'peaty silt'). They link one-to-many to USDA
classes and are always lossy.

## Terms (host_sediment.csv)

| code | kind | label | rule | NASIS code | broader | source (location) |
|---|---|---|---|---|---|---|
| PS_CLAY_F | particle_size_fraction | fine clay | 0.0 <= d < 0.0002 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_CLAY_C | particle_size_fraction | coarse clay | 0.0002 <= d < 0.002 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SILT_F | particle_size_fraction | fine silt | 0.002 <= d < 0.02 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SILT_C | particle_size_fraction | coarse silt | 0.02 <= d < 0.05 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SAND_VF | particle_size_fraction | very fine sand | 0.05 <= d < 0.1 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SAND_F | particle_size_fraction | fine sand | 0.1 <= d < 0.25 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SAND_M | particle_size_fraction | medium sand | 0.25 <= d < 0.5 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SAND_C | particle_size_fraction | coarse sand | 0.5 <= d < 1.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_SAND_VC | particle_size_fraction | very coarse sand | 1.0 <= d < 2.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_GRAVEL_F | particle_size_fraction | fine gravel | 2.0 <= d < 5.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_GRAVEL_M | particle_size_fraction | medium gravel | 5.0 <= d < 20.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_GRAVEL_C | particle_size_fraction | coarse gravel | 20.0 <= d < 76.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_COBBLE | particle_size_fraction | cobbles | 76.0 <= d < 250.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_STONE | particle_size_fraction | stones | 250.0 <= d < 600.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| PS_BOULDER | particle_size_fraction | boulders | d >= 600.0 mm |  |  | FB2012 (p. 2-45 (table read as image)) |
| HS_TX_S | texture_class | sand | silt + 1.5*clay < 15 (% of fine earth <2 mm) | S |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_LS | texture_class | loamy sand | silt + 1.5*clay >= 15 and silt + 2*clay < 30 (% of fine earth <2 mm) | LS |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SL | texture_class | sandy loam | remaining area after all other rules (AQP default) (% of fine earth <2 mm) | SL |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_L | texture_class | loam | 7 <= clay < 27, 28 <= silt < 50, sand <= 52 (% of fine earth <2 mm) | L |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SIL | texture_class | silt loam | silt >= 50 and clay < 27, excluding silt (% of fine earth <2 mm) | SIL |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SI | texture_class | silt | silt >= 80 and clay < 12 (% of fine earth <2 mm) | SI |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SCL | texture_class | sandy clay loam | 20 <= clay < 35, silt < 28, sand > 45 (% of fine earth <2 mm) | SCL |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_CL | texture_class | clay loam | 27 <= clay < 40, 20 < sand <= 45 (% of fine earth <2 mm) | CL |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SICL | texture_class | silty clay loam | 27 <= clay < 40, sand <= 20 (% of fine earth <2 mm) | SICL |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SC | texture_class | sandy clay | clay >= 35, sand > 45 (% of fine earth <2 mm) | SC |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_SIC | texture_class | silty clay | clay >= 40, silt >= 40 (% of fine earth <2 mm) | SIC |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_C | texture_class | clay | clay >= 40, sand <= 45, silt < 40 (% of fine earth <2 mm) | C |  | AQP; FB2012 (aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)) |
| HS_TX_COS | texture_subclass | coarse sand | sand-size criteria not read (UNVERIFIED) | COS | HS_TX_S | FB2012 (p. 2-37) |
| HS_TX_FS | texture_subclass | fine sand | sand-size criteria not read (UNVERIFIED) | FS | HS_TX_S | FB2012 (p. 2-37) |
| HS_TX_VFS | texture_subclass | very fine sand | sand-size criteria not read (UNVERIFIED) | VFS | HS_TX_S | FB2012 (p. 2-37) |
| HS_TX_LCOS | texture_subclass | loamy coarse sand | sand-size criteria not read (UNVERIFIED) | LCOS | HS_TX_LS | FB2012 (p. 2-37) |
| HS_TX_LFS | texture_subclass | loamy fine sand | sand-size criteria not read (UNVERIFIED) | LFS | HS_TX_LS | FB2012 (p. 2-37) |
| HS_TX_LVFS | texture_subclass | loamy very fine sand | sand-size criteria not read (UNVERIFIED) | LVFS | HS_TX_LS | FB2012 (p. 2-37) |
| HS_TX_COSL | texture_subclass | coarse sandy loam | sand-size criteria not read (UNVERIFIED) | COSL | HS_TX_SL | FB2012 (p. 2-37) |
| HS_TX_FSL | texture_subclass | fine sandy loam | sand-size criteria not read (UNVERIFIED) | FSL | HS_TX_SL | FB2012 (p. 2-37) |
| HS_TX_VFSL | texture_subclass | very fine sandy loam | sand-size criteria not read (UNVERIFIED) | VFSL | HS_TX_SL | FB2012 (p. 2-37) |
| HS_RF_NONE | rock_fragment_modifier | no modifier | rock fragments <15 % by volume |  |  | FB2012 (p. 2-38) |
| HS_RF_X | rock_fragment_modifier | <size adjective> (e.g. gravelly) | rock fragments 15-<35 % by volume |  |  | FB2012 (p. 2-38) |
| HS_RF_VX | rock_fragment_modifier | very <size adjective> (e.g. very gravelly) | rock fragments 35-<60 % by volume |  |  | FB2012 (p. 2-38) |
| HS_RF_EX | rock_fragment_modifier | extremely <size adjective> | rock fragments 60-<90 % by volume |  |  | FB2012 (p. 2-38) |
| HS_RF_LIEU | rock_fragment_modifier | term in lieu of texture (e.g. gravel) | rock fragments >=90 (if <10 % fine earth use the fragment size class name) % by volume |  |  | FB2012 (p. 2-38) |
| HS_ORG | organic_material | organic soil material | organic carbon >= 17 % by weight (CSSC 1998: about 30 % organic matter; KST 2022 p. 7 uses 12 %) |  |  | KST2022 (p. 7 ('Mineral and Organic Soil Material'); ch. 3 'Kinds of Organic Soil Materials') |
| HS_ORG_FIBRIC | organic_material | fibric (peat) | fibre content after rubbing >= 3/4 by volume (or >= 2/5 with pale pyrophosphate colour) |  | HS_ORG | KST2022 (p. 7 ('Mineral and Organic Soil Material'); ch. 3 'Kinds of Organic Soil Materials') |
| HS_ORG_HEMIC | organic_material | hemic (mucky peat) | intermediate between fibric and sapric |  | HS_ORG | KST2022 (p. 7 ('Mineral and Organic Soil Material'); ch. 3 'Kinds of Organic Soil Materials') |
| HS_ORG_SAPRIC | organic_material | sapric (muck) | fibre content after rubbing < 1/6 by volume |  | HS_ORG | KST2022 (p. 7 ('Mineral and Organic Soil Material'); ch. 3 'Kinds of Organic Soil Materials') |
| HS_MIN | organic_material | mineral soil material | organic carbon < 17 % by weight (CSSC 1998; KST 2022 p. 7 uses 12 %) |  |  | KST2022 (p. 7 ('Mineral and Organic Soil Material'); ch. 3 'Kinds of Organic Soil Materials') |
| HS_MIN_ORGRICH | organic_material | organic-rich mineral material (field term: 'organic silt', 'peaty silt') | mineral material described as organic-bearing; no KST class - keep measured TOC |  | HS_MIN | PJ1963 (Table II / App. A) |
| HS_FAM_GRAVEL | lithology_family | gravel / gravelly sediment | >2 mm fragments dominant; members: HS_RF_LIEU, HS_RF_EX, HS_RF_VX |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_SAND | lithology_family | sand family | sandy textures; members: HS_TX_S, HS_TX_LS |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_SILT | lithology_family | silt family (field 'silt', 'sandy silt', 'clayey silt', 'loess(-like)') | silt-dominated textures; members: HS_TX_SI, HS_TX_SIL, HS_TX_SICL |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_LOAM | lithology_family | loam family | mixed textures; members: HS_TX_L, HS_TX_SL, HS_TX_SCL, HS_TX_CL |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_CLAY | lithology_family | clay family | clay-dominated textures; members: HS_TX_C, HS_TX_SIC, HS_TX_SC |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_DIAMICTON | lithology_family | diamicton / till | poorly sorted mixture of clay to boulders (no single USDA class); no USDA member |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_PEAT | lithology_family | peat / organic | organic soil material; members: HS_ORG, HS_ORG_FIBRIC, HS_ORG_HEMIC, HS_ORG_SAPRIC |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_ORGMIN | lithology_family | organic-mineral mixture (peaty silt, silty peat, 'M+P') | interbedded or mixed mineral and organic material; members: HS_MIN_ORGRICH |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_TEPHRA | lithology_family | tephra / volcanic ash | volcanic ash layer; no USDA member |  |  | (this vocabulary) (grouping defined here for field words) |
| HS_FAM_ROCK | lithology_family | bedrock | consolidated rock; no USDA member |  |  | (this vocabulary) (grouping defined here for field words) |

## Organic-content thresholds in the crosswalked schemes

| scheme | organic threshold | source |
|---|---|---|
| USDA (reference) | organic soil material >= 12 % OC by weight (~20 % OM) | KST2022 p. 7 |
| USCS (via GOST App. E) | organic soil (OL/OH) >= 5 % organic matter by combustion; Pt if >50 % undecomposed organics | GOST25100_2020 E.3.5 |
| GOST 25100-2020 | mineral <3 % organic matter; organo-mineral 3-50 %; organic (peat) Ir >= 50 % | GOST25100_2020 3.11, 3.15, 3.17, Table Б.19 |
| Pihlainen & Johnston 1963 | 'organic silt' etc. for partly organic soils; peat by the muskeg guide | PJ1963 section 4.2.1 |

## Sources

- **AND2026** (opened): Andersen, M.L., Kanevskiy, M., Ping, C.-L., Jorgenson, M.T., Rooney, E.C., Shur, Y., Jastrow, J.D., Matamala, R., Jelinski, N.A. (2026). Toward a standardization of cryostructure and cryogenic soil structure terminology for the field description of permafrost-affected soils. Soil Science Society of America Journal 90, e70182. https://doi.org/10.1002/saj2.70182
- **AQP** (opened): Beaudette, D., Roudier, P., Brown, A. et al. aqp: Algorithms for Quantitative Pedology. R package v2.3.2 (CRAN), function ssc_to_texcl() ('logic from the particle size estimator calculation from NASIS'). https://cran.r-project.org/package=aqp
- **FAO2006** (opened): FAO (2006). Guidelines for soil description, 4th edition. Rome: FAO. Figure 4 (particle-size and textural classes, 2000-63-2 um system). (see vocab/soil_horizon/VERIFICATION.md)
- **FB2012** (opened): Schoeneberger, P.J., Wysocki, D.A., Benham, E.C., Soil Survey Staff (2012). Field Book for Describing and Sampling Soils, version 3.0. USDA-NRCS National Soil Survey Center, Lincoln, NE. p. 2-36..2-38 (texture classes, codes, rock-fragment modifiers) and p. 2-45 'Comparison of Particle Size Classes in Different Systems' (read as page image, PDF page 89). Copy downloaded by the soil-horizon helper from a mirror (see vocab/soil_horizon/VERIFICATION.md). (mirror; see vocab/soil_horizon/VERIFICATION.md)
- **FM5472** (opened): US Army (2001). FM 5-472 Materials Testing, Appendix B: Unified Soil Classification System. https://www.globalsecurity.org/military/library/policy/army/fm/5-472/apb.pdf
- **GOST25100_2020** (opened): ГОСТ 25100-2020 Грунты. Классификация [GOST 25100-2020 Soils. Classification]. Interstate standard, in force 2021-01-01. Tables 3, Б.7, Б.13, Б.14, Б.19, Б.25-Б.27, А.1; Appendix Е (correspondence with ISO 14688-2:2017 and ASTM D2487-17). https://www.pf-stis.com/documents/gost-25100-2020.pdf
- **KST2022** (opened): Soil Survey Staff (2022). Keys to Soil Taxonomy, 13th edition. USDA Natural Resources Conservation Service. ('Mineral and organic soil material', p. 7-9; kinds of organic soil materials). (downloaded by the soil-horizon helper; see vocab/soil_horizon/VERIFICATION.md)
- **PJ1963** (opened): Pihlainen, J.A., Johnston, G.H. (1963; memorandum dated 1962-10-26). Guide to a field description of permafrost for engineering purposes. National Research Council of Canada, Associate Committee on Soil and Snow Mechanics, Technical Memorandum 79 (DBR-TM-79). https://doi.org/10.4224/40003252
- **SOILTEXTURE** (opened): Moeys, J. et al. soiltexture: Functions for Soil Texture Plot, Classification and Transformation. R package v1.5.3 (CRAN). Object 'USDA.TT' (vertex coordinates of the 12 USDA texture classes, CSS limits 0-2-50-2000 um). https://cran.r-project.org/package=soiltexture
- **USDA_SSM2017** (NOT OPENED - no): Soil Science Division Staff (2017). Soil Survey Manual, USDA Handbook 18, Chapter 3. NOT OPENED: nrcs.usda.gov refused the connection from this machine. USDA class polygons taken from SOILTEXTURE instead; verify against SSM before release. https://www.nrcs.usda.gov/sites/default/files/2022-09/SSM-ch3.pdf
- **WENT1922** (NOT OPENED - no): Wentworth, C.K. (1922). A scale of grade and class terms for clastic sediments. Journal of Geology 30, 377-392. NOT OPENED (403). https://doi.org/10.1086/622910
- **WENT_HAW** (opened): University of Hawai'i, Exploring Our Fluid Earth, Table 5.5 'The Wentworth scale' (teaching sheet; contains typographic errors, used only for class names; boundaries taken as the powers of two that define the scale). https://manoa.hawaii.edu/exploringourfluidearth/sites/default/files/M1U5-Table5.5.%20The%20Wentworth%20scale.pdf
