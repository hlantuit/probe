"""Bibliography for every vocabulary and crosswalk entry.

opened = "yes"   : the full text (or the cited table/page) was downloaded and read in this work.
opened = "via:<KEY>": NOT opened; its content is known only through the opened source <KEY>.
opened = "no"    : not opened and not used for content (listed so the gap is visible).
local = path relative to nomenclature/ of the copy that was read (sources/ is git-ignorable; PDFs kept for audit).
"""

SOURCES = [
    # --- Shur school (reference) -------------------------------------------------------------
    dict(key="FS2010", opened="yes", local="sources/french_shur_2010.pdf",
         ref="French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206.",
         doi="10.1016/j.earscirev.2010.04.002", url="https://geocryology.files.wordpress.com/2013/05/cryostratigraphy.pdf"),
    dict(key="SJ1998", opened="yes", local="sources/icop_150193.pdf",
         ref="Shur, Y.L., Jorgenson, M.T. (1998). Cryostructure development on the floodplain of the Colville River Delta, northern Alaska. "
             "Permafrost, 7th International Conference, Proceedings, Yellowknife, Collection Nordicana 55, 993-999.",
         doi="", url="https://www.arlis.org/docs/vol1/ICOP/40770716/CD-ROM/Proceedings/PDF001189/150193.pdf"),
    dict(key="AND2026", opened="yes", local="sources/andersen_2025_saj_cryostructure_standard.pdf",
         ref="Andersen, M.L., Kanevskiy, M., Ping, C.-L., Jorgenson, M.T., Rooney, E.C., Shur, Y., Jastrow, J.D., Matamala, R., Jelinski, N.A. (2026). "
             "Toward a standardization of cryostructure and cryogenic soil structure terminology for the field description of permafrost-affected soils. "
             "Soil Science Society of America Journal 90, e70182.",
         doi="10.1002/saj2.70182", url="https://www.osti.gov/pages/servlets/purl/3024317"),
    dict(key="SHUR2010", opened="yes", local="sources/shur_kanevskiy_akdot_2010.pdf",
         ref="Shur, Y., Kanevskiy, M., Dillon, M., Stephani, E., O'Donnell, J. (2010). Geotechnical investigations for the Dalton Highway "
             "Innovation Project as a case study of the ice-rich syngenetic permafrost. Alaska DOT&PF Report FHWA-AK-RD-10-06, 112 pp.",
         doi="", url="https://dot.alaska.gov/stwddes/research/assets/pdf/fhwa_ak_rd_10_06.pdf"),
    dict(key="STE2010", opened="yes", local="sources/geo2010_062_cryofacies.pdf",
         ref="Stephani, E., Fortier, D., Shur, Y. (2010). Applications of cryofacies approach to frozen ground engineering - case study of a road "
             "test site along the Alaska Highway (Beaver Creek, Yukon, Canada). GEO2010, 63rd Canadian Geotechnical Conference & 6th Canadian "
             "Permafrost Conference, Calgary, 476-483.",
         doi="", url="https://members.cgs.ca/documents/conference2010/GEO2010/pdfs/GEO2010_062.pdf"),
    dict(key="KAN2022", opened="yes", local="sources/kanevskiy_2022_frontiers_crrel.pdf",
         ref="Kanevskiy, M., Shur, Y., Bigelow, N.H., Bjella, K.L., Douglas, T.A., Fortier, D., Jones, B.M., Jorgenson, M.T. (2022). Yedoma "
             "cryostratigraphy of recently excavated sections of the CRREL Permafrost Tunnel near Fairbanks, Alaska. Frontiers in Earth Science 9, 758800.",
         doi="10.3389/feart.2021.758800", url="https://www.frontiersin.org/journals/earth-science/articles/10.3389/feart.2021.758800/pdf"),
    dict(key="COU2019", opened="yes", local="sources/coulombe_2019_tc.pdf",
         ref="Coulombe, S., Fortier, D., Lacelle, D., Kanevskiy, M., Shur, Y. (2019). Origin, burial and preservation of late Pleistocene-age "
             "glacier ice in Arctic permafrost (Bylot Island, NU, Canada). The Cryosphere 13, 97-111.",
         doi="10.5194/tc-13-97-2019", url="https://tc.copernicus.org/articles/13/97/2019/tc-13-97-2019.pdf"),
    dict(key="ADC_JAGO", opened="yes", local="raw_strings/arcticdata/",
         ref="Kanevskiy, M., Jorgenson, M.T., Liljedahl, A., Daanen, R.P., Shur, Y.L. (2020). Cryostratigraphy and ground-ice content of the upper "
             "permafrost at the Jago River study site, Northern Alaska, July-August 2018. Arctic Data Center (files Jago_2018_Moisture_content.csv, "
             "Jago_Aug_2018_boreholes_summary.pdf, EML).",
         doi="10.18739/A22J6853K", url="https://arcticdata.io/catalog/view/doi:10.18739/A22J6853K"),
    dict(key="ADC_DTLB", opened="yes", local="raw_strings/arcticdata/DTLB_2019_Moisture_contents.csv",
         ref="Kanevskiy, M. et al. Cryostratigraphy and ground-ice content of the upper permafrost in drained-lake basins, northern Alaska, "
             "April-May 2019. Arctic Data Center (file DTLB_drilling_Apr_May_2019_Moisture_contents.csv). Author list not read from EML.",
         doi="10.18739/A2KP7TS1Q", url="https://arcticdata.io/catalog/view/doi:10.18739/A2KP7TS1Q"),
    dict(key="KAN2011", opened="via:AND2026",
         ref="Kanevskiy, M., Shur, Y., Fortier, D., Jorgenson, M.T., Stephani, E. (2011). Cryostratigraphy of late Pleistocene syngenetic permafrost "
             "(yedoma) in northern Alaska, Itkillik River exposure. Quaternary Research 75, 584-596. NOT OPENED (paywall); micro-cryostructure "
             "definitions taken from AND2026 Table 1/Fig. 1 and SHUR2010 Fig. 3.3.",
         doi="10.1016/j.yqres.2010.12.003", url=""),
    dict(key="KAN2013", opened="via:AND2026",
         ref="Kanevskiy, M., Shur, Y., Jorgenson, M.T., Ping, C.-L., Michaelson, G.J., Fortier, D., Stephani, E., Dillon, M., Tumskoy, V. (2013). "
             "Ground ice in the upper permafrost of the Beaufort Sea coast of Alaska. Cold Regions Science and Technology 85, 56-70. NOT OPENED (paywall).",
         doi="10.1016/j.coldregions.2012.08.002", url=""),
    dict(key="SHUR2005", opened="via:FS2010",
         ref="Shur, Y., Hinkel, K.M., Nelson, F.E. (2005). The transient layer: implications for geocryology and climate-change science. "
             "Permafrost and Periglacial Processes 16, 5-17. NOT OPENED (paywall); layer definitions taken from FS2010 Fig. 1 caption.",
         doi="10.1002/ppp.518", url=""),
    dict(key="GIL2016", opened="via:AND2026",
         ref="Gilbert, G.L., Kanevskiy, M., Murton, J.B. (2016). Recent advances (2008-2015) in the study of ground ice and cryostratigraphy. "
             "Permafrost and Periglacial Processes 27, 377-389. NOT OPENED.",
         doi="10.1002/ppp.1912", url=""),
    # --- Other North American schemes ---------------------------------------------------------
    dict(key="MF1994", opened="via:FS2010",
         ref="Murton, J.B., French, H.M. (1994). Cryostructures in permafrost, Tuktoyaktuk coastlands, western arctic Canada. Canadian Journal of "
             "Earth Sciences 31, 737-747. NOT OPENED (paywall); classification read from its reproduction in FS2010 Fig. 5, Table 2 and Table 4.",
         doi="10.1139/e94-067", url=""),
    dict(key="PJ1963", opened="yes", local="sources/pihlainen_johnston_1963.pdf",
         ref="Pihlainen, J.A., Johnston, G.H. (1963; memorandum dated 1962-10-26). Guide to a field description of permafrost for engineering "
             "purposes. National Research Council of Canada, Associate Committee on Soil and Snow Mechanics, Technical Memorandum 79 (DBR-TM-79).",
         doi="10.4224/40003252", url="https://nrc-publications.canada.ca/eng/view/ft/?id=5896e329-db6d-452f-bdfd-420b23a8fa04"),
    dict(key="HAR1988", opened="yes", local="sources/nrc_glossary_1988.pdf",
         ref="Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of "
             "permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, "
             "Technical Memorandum 142.",
         doi="10.4224/20386561", url="https://nrc-publications.canada.ca/eng/view/ft/?id=69fb8993-1baa-4225-b33a-6a02341d383d"),
    dict(key="AKDOT2007", opened="yes", local="sources/akdot_geotech_manual_2007.pdf",
         ref="Alaska Department of Transportation and Public Facilities (2007). Alaska Geotechnical Procedures Manual; incl. Alaska Field Guide for "
             "Soil Classification (effective 1 Oct 2003), section 6.2 'Frozen Soil' and Figure 6-1 'Description and Classification of Frozen Soils "
             "(after ASTM D4083)' (PDF page 83).",
         doi="", url="https://dot.alaska.gov/stwddes/desmaterials/assets/pdf/geo_man/geotechmanual_all_07.pdf"),
    dict(key="ASTM_D4083", opened="via:AKDOT2007",
         ref="ASTM D4083-89 (reapproved 2016). Standard Practice for Description of Frozen Soils (Visual-Manual Procedure). ASTM International. "
             "NOT OPENED (paywalled standard); content taken from AKDOT2007 Fig. 6-1 (after ASTM D4083), FS2010 Table 1 and AND2026 Table 1.",
         doi="10.1520/D4083-89R16", url=""),
    dict(key="LK1966", opened="no",
         ref="Linell, K.A., Kaplar, C.W. (1966). Description and classification of frozen soils. Proc. 1st Int. Permafrost Conf. (1963), NAS Publ. 1287, "
             "481-487. NOT OPENED.", doi="", url=""),
    # --- Russian tradition --------------------------------------------------------------------
    dict(key="GOSTR58325", opened="yes", local="sources/gost_r_58325_2018.pdf",
         ref="ГОСТ Р 58325-2018 Грунты. Полевое описание [GOST R 58325-2018 Soils. Field description]. Росстандарт, приказ 18.12.2018 N 1124-ст. "
             "Приложение Г (Tables Г.1, Г.2), section 7.1.",
         doi="", url="https://files.stroyinf.ru/Data2/1/4293732/4293732782.pdf"),
    dict(key="GOST25100_2020", opened="yes", local="sources/gost_25100_2020.pdf",
         ref="ГОСТ 25100-2020 Грунты. Классификация [GOST 25100-2020 Soils. Classification]. Interstate standard, in force 2021-01-01. "
             "Tables 3, Б.7, Б.13, Б.14, Б.19, Б.25-Б.27, А.1; Appendix Е (correspondence with ISO 14688-2:2017 and ASTM D2487-17).",
         doi="", url="https://www.pf-stis.com/documents/gost-25100-2020.pdf"),
    dict(key="GOST25100_95", opened="yes", local="sources/gost_25100_95.html",
         ref="ГОСТ 25100-95 Грунты. Классификация [GOST 25100-95 Soils. Classification] (superseded). Table 3 (ice types) and Table Б.32 "
             "(cryogenic textures by soil type). Electronic text (Kodeks) read at vashdom.ru.",
         doi="", url="https://www.vashdom.ru/gost/25100-95/"),
    dict(key="VTY1974", opened="yes", local="sources/vtyurina_1974.pdf",
         ref="Втюрина Е.А. (1974). Криогенное строение пород сезоннопротаивающего слоя [Vtyurina, E.A. Cryogenic structure of the seasonally "
             "thawing layer]. Москва: Наука. OCR text of a scan; quoted for attested Russian terms and for its account of Katasonov (1954).",
         doi="", url="https://geocryology.com/wp-content/uploads/2026/02/"),
    dict(key="KAT1954", opened="via:VTY1974",
         ref="Katasonov, E.M. (1954). Litologiya merzlykh chetvertichnykh otlozheniy Yanskoy nizmennosti [Lithology of frozen Quaternary deposits of "
             "the Yana Lowland]. PhD thesis, Moscow. NOT OPENED.", doi="", url=""),
    dict(key="KAT1969", opened="via:FS2010",
         ref="Katasonov, E.M. (1969). Composition and cryogenic structure of permafrost. NRC Canada Technical Translation 1358 (orig. 1962). "
             "NOT OPENED (FS2010 says it lists 18 cryostructures).", doi="", url=""),
    dict(key="POPOV1985", opened="via:FS2010",
         ref="Popov, A.I., Rozenbaum, G.E., Tumel, N.V. (1985). Kriolitologiya [Cryolithology]. Moscow University Press. NOT OPENED "
             "(FS2010 says it lists 14 categories).", doi="", url=""),
    dict(key="POPOV1973", opened="via:FS2010",
         ref="Popov, A.I. (1973). Cryolithogenesis... (three permafrost horizons). NOT OPENED; content via FS2010 section 4.", doi="", url=""),
    # --- Massive ice / Yedoma / AWI ------------------------------------------------------------
    dict(key="STR2017", opened="yes", local="sources/strauss_2017_esr.pdf",
         ref="Strauss, J., Schirrmeister, L., Grosse, G., Fortier, D., Hugelius, G., Knoblauch, C., Romanovsky, V., Schaedel, C., Schneider von Deimling, T., "
             "Schuur, E.A.G., Shmelev, D., Ulrich, M., Veremeeva, A. (2017). Deep Yedoma permafrost: a synthesis of depositional characteristics and "
             "carbon vulnerability. Earth-Science Reviews 172, 75-86.",
         doi="10.1016/j.earscirev.2017.07.007", url="https://epic.awi.de/id/eprint/45276/1/Strauss_et_al_2017_ESR.pdf"),
    dict(key="STR2014", opened="yes", local="sources/epic_35773.html",
         ref="Strauss, J., Schirrmeister, L., Wetterich, S., Kunitsky, V.V. (2014). Yedoma - loess or not loess - that's the question. "
             "4th European Conference on Permafrost, Evora, 18-21 June 2014 (talk abstract). hdl:10013/epic.43698.",
         doi="", url="https://epic.awi.de/id/eprint/35773/"),
    dict(key="IRYP2", opened="yes", local="raw_strings/iryp2.tab",
         ref="Strauss, J. et al. (2022). Database of Ice-Rich Yedoma Permafrost Version 2 (IRYP v2). PANGAEA (file-based: shapefiles, GDB, photos).",
         doi="10.1594/PANGAEA.940078", url="https://doi.pangaea.de/10.1594/PANGAEA.940078"),
    # --- Ice content conversions --------------------------------------------------------------
    dict(key="KAR2022", opened="yes", local="sources/karjalainen_2022_essd_preprint.pdf",
         ref="Karjalainen, O., Aalto, J., Kanevskiy, M.Z., Luoto, M., Hjort, J. (2022). High-resolution predictions of ground ice content for the "
             "Northern Hemisphere permafrost region. Earth System Science Data Discussions (preprint), sections 2.2.1-2.2.2, Eqs. (1)-(3); "
             "Supplementary_Data_1.xlsx.",
         doi="10.5194/essd-2022-144", url="https://essd.copernicus.org/preprints/essd-2022-144/essd-2022-144.pdf"),
    dict(key="WANG2026", opened="no",
         ref="Wang, B., Ran, Y., Li, X., Hjort, J., Karjalainen, O., Wu, Q., Sheng, Y., Jin, H., Zou, D., Zhao, L., Ma, R., Sun, Z., Cheng, G. (2026). "
             "Near-surface ground ice map of the Northern Hemisphere. Science Bulletin 71. NOT OPENED: publisher site returned a CAPTCHA "
             "(not bypassed). Equations implemented from the coordinator's description + standard identities; UNVERIFIED.",
         doi="10.1016/j.scib.2026.02.028", url=""),
    # --- Soil / sediment ----------------------------------------------------------------------
    dict(key="KST2022", opened="yes", local="vocab/soil_horizon/sources/kst2022.pdf",
         ref="Soil Survey Staff (2022). Keys to Soil Taxonomy, 13th edition. USDA Natural Resources Conservation Service. "
             "('Mineral and organic soil material', p. 7-9; kinds of organic soil materials).",
         doi="", url="(downloaded by the soil-horizon helper; see vocab/soil_horizon/VERIFICATION.md)"),
    dict(key="CSSC1998", opened="yes", local="",
         ref="Soil Classification Working Group (1998). The Canadian System of Soil Classification, 3rd edition. Agriculture and Agri-Food "
             "Canada Publication 1646. Ottawa: NRC Research Press. xiii + 187 p. (ch. 16 Table 6: 17 % organic C = about 30 % organic matter; "
             "the MAT_SED / MAT_ORG cut since 2026-11-04, G. Hugelius, PI)",
         doi="", url="https://publications.gc.ca/site/eng/9.824884/publication.html"),
    dict(key="FAO2006", opened="yes", local="vocab/soil_horizon/sources/fao_2006_guidelines_soil_description.pdf",
         ref="FAO (2006). Guidelines for soil description, 4th edition. Rome: FAO. Figure 4 (particle-size and textural classes, 2000-63-2 um system).",
         doi="", url="(see vocab/soil_horizon/VERIFICATION.md)"),
    dict(key="FB2012", opened="yes", local="vocab/soil_horizon/sources/fieldbook_v3_2012.pdf",
         ref="Schoeneberger, P.J., Wysocki, D.A., Benham, E.C., Soil Survey Staff (2012). Field Book for Describing and Sampling Soils, "
             "version 3.0. USDA-NRCS National Soil Survey Center, Lincoln, NE. p. 2-36..2-38 (texture classes, codes, rock-fragment "
             "modifiers) and p. 2-45 'Comparison of Particle Size Classes in Different Systems' (read as page image, PDF page 89). "
             "Copy downloaded by the soil-horizon helper from a mirror (see vocab/soil_horizon/VERIFICATION.md).",
         doi="", url="(mirror; see vocab/soil_horizon/VERIFICATION.md)"),
    dict(key="AQP", opened="yes", local="sources/aqp_src/aqp/R/texture.R",
         ref="Beaudette, D., Roudier, P., Brown, A. et al. aqp: Algorithms for Quantitative Pedology. R package v2.3.2 (CRAN), "
             "function ssc_to_texcl() ('logic from the particle size estimator calculation from NASIS').",
         doi="", url="https://cran.r-project.org/package=aqp"),
    dict(key="SOILTEXTURE", opened="yes", local="sources/soiltexture_src/soiltexture/R/soiltexture.R",
         ref="Moeys, J. et al. soiltexture: Functions for Soil Texture Plot, Classification and Transformation. R package v1.5.3 (CRAN). "
             "Object 'USDA.TT' (vertex coordinates of the 12 USDA texture classes, CSS limits 0-2-50-2000 um).",
         doi="", url="https://cran.r-project.org/package=soiltexture"),
    dict(key="USDA_SSM2017", opened="no",
         ref="Soil Science Division Staff (2017). Soil Survey Manual, USDA Handbook 18, Chapter 3. NOT OPENED: nrcs.usda.gov refused the connection "
             "from this machine. USDA class polygons taken from SOILTEXTURE instead; verify against SSM before release.",
         doi="", url="https://www.nrcs.usda.gov/sites/default/files/2022-09/SSM-ch3.pdf"),
    dict(key="FM5472", opened="yes", local="sources/army_fm5-472_appB_uscs.pdf",
         ref="US Army (2001). FM 5-472 Materials Testing, Appendix B: Unified Soil Classification System.",
         doi="", url="https://www.globalsecurity.org/military/library/policy/army/fm/5-472/apb.pdf"),
    dict(key="ASTM_D2487", opened="via:GOST25100_2020",
         ref="ASTM D2487-17 Standard Practice for Classification of Soils for Engineering Purposes (USCS). NOT OPENED; content via FM5472 and "
             "GOST 25100-2020 Appendix E.", doi="", url=""),
    dict(key="WENT_HAW", opened="yes", local="sources/wentworth_table_hawaii.pdf",
         ref="University of Hawai'i, Exploring Our Fluid Earth, Table 5.5 'The Wentworth scale' (teaching sheet; contains typographic errors, used "
             "only for class names; boundaries taken as the powers of two that define the scale).",
         doi="", url="https://manoa.hawaii.edu/exploringourfluidearth/sites/default/files/M1U5-Table5.5.%20The%20Wentworth%20scale.pdf"),
    dict(key="WENT1922", opened="no",
         ref="Wentworth, C.K. (1922). A scale of grade and class terms for clastic sediments. Journal of Geology 30, 377-392. NOT OPENED (403).",
         doi="10.1086/622910", url=""),
]
