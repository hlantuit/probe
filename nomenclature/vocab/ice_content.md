# Ice-content quantities and conversions (V5)

Definitions, units and conversions for every ice-content quantity that harvested records may carry. The Python
implementations are in `icecontent/ice_content.py`, tested in `tests/test_ice_content.py` against (i) algebraic
identities, (ii) every derived column of two Kanevskiy et al. Arctic Data Center files (Jago River 2018: 29 fully
documented samples; drained-lake basins 2019), recomputed from raw masses and volumes, and (iii) the Karjalainen et
al. (2022) supplementary table (181 'sg' grid cells present in both the VIC and GIC sheets).

All quantities are stored as fractions internally (percent for display). Gravimetric quantities must always carry
their **basis** (dry vs wet mass); AWI/PANGAEA datasets use the single parameter 'Ice content [%]' for gravimetric
(dry), 'absolute' (wet), vol% and visual estimates, distinguishable only by the parameter comment (see
crosswalks/xw_awi_pangaea_patterns.csv).

## Quantities (ice_content_quantities.csv)

| code | label | symbol | unit | definition | basis | formula | python | source | notes |
|---|---|---|---|---|---|---|---|---|---|
| ICQ_GIC_DRY | gravimetric ice (total water) content, dry-mass basis | w, GIC, GMC | 1 (fraction; may exceed 1) | Mass of ice (+ unfrozen water) / mass of oven-dry solids. | dry mass | w = (m_total - m_dry) / m_dry | gic_dry_from_masses | HAR1988 'ice content' p. 50 and 'water content, total' p. 93; ADC_JAGO (oven 90 C, 72 h) | Called 'gravimetric moisture content' (GMC) by Kanevskiy et al.; can greatly exceed 100 %. Massive ice beds >= 250 % (HAR1988 p. 47). |
| ICQ_GIC_WET | gravimetric ice content, wet-mass basis ('absolute ice content') | w' | 1 (fraction < 1) | Mass of ice / mass of the frozen (wet) sample. | wet mass | w' = (m_total - m_dry) / m_total; w = w'/(1-w'); w' = w/(1+w) | gic_wet_from_masses; gic_dry_from_wet; gic_wet_from_dry | STR2014 (absolute ice content related to the wet sample weight); KAR2022 Eq. (3) | AWI 'absolute ice content (wt%)'. 70->100 % dry corresponds to 41->50 % wet (identity), the abstract quotes ranges 70 to >100 vs 30 to >60. |
| ICQ_UNSPEC | ice (water) content, basis not stated |  | 1 (fraction) | Ice or water content reported without a stated mass or volume basis (e.g. PANGAEA 'Ice content [%]' without comment). | UNKNOWN | - | basis_check (QC) | (observed in PANGAEA usage; see crosswalks/xw_awi_pangaea_patterns.csv) | Never merge with ICQ_GIC_DRY/ICQ_GIC_WET/ICQ_VIC until the basis is resolved per dataset. |
| ICQ_VIC | volumetric ice content | VIC, VMC, theta_i | 1 (fraction <= 1) | Volume of ice / volume of the frozen sample. | frozen volume | VIC = V_ice/V = (m_ice/rho_i)/V | vic_from_volumes; vic_from_ice_mass | HAR1988 'ice content' p. 50; SHUR2010 p. 13 (mass of ice / 0.9 g/cm3 over sample volume); ADC_JAGO | Kanevskiy et al. call it 'volumetric moisture content' (VMC). |
| ICQ_VIC_KAR_DBD | VIC derived from GIC and dry bulk density (Karjalainen 'dbd') | VIC | 1 | Derived VIC; method code KAR2022_dbd. | derived | VIC = GIC * DBD / Gi, Gi = 0.9 | vic_karjalainen_dbd / derive_vic('KAR2022_dbd', ...) | KAR2022 section 2.2.1, Eq. (1) | MAE 2.1 %VIC (SD 11.3) vs 911 measured sections (KAR2022). |
| ICQ_VIC_KAR_SG | VIC derived from GIC and specific gravity (Karjalainen 'sg') | VIC | 1 | Derived VIC assuming solids + ice only; method code KAR2022_sg. | derived | VIC = (GIC*Gs/Gi)/(1+GIC*Gs/Gi), Gi = 0.9, Gs 2.5 (M) / 2.0 (MP) / 1.5 (P) | vic_karjalainen_sg / derive_vic('KAR2022_sg', ...) | KAR2022 section 2.2.2, Eq. (2) (after Johnston 1981) | Reproduced to <=0.01 %VIC for 146 of 181 'sg' cells; 34 of the other 35 are multi-core cells averaged after per-sample conversion (tests/out/). |
| ICQ_VIC_NIEER | VIC derived from GIC and dry or wet density (Wang, Ran et al. 2026) | VIC | 1 | Derived VIC; method codes NIEER2026_dry / NIEER2026_wet. | derived | VIC = GIC*rho_d/rho_i ; VIC = GIC*rho_wet/((1+GIC)*rho_i) | vic_nieer_dry_density; vic_nieer_wet_density | WANG2026 (NOT OPENED) | UNVERIFIED reconstruction; rho_i must be given explicitly. |
| ICQ_EIC | excess-ice content (volumetric) | EIC | 1 | Volume of ice exceeding the pore volume of the ground in its unfrozen state, / frozen sample volume. | frozen volume | EIC = (m_excess/rho_i)/V, m_excess = m_frozen - m_thawed_after_decanting | excess_ice_mass_supernatant; eic_from_excess_ice_mass | HAR1988 'ice, excess' p. 45; ADC_JAGO; ADC_DTLB | Measured by the supernatant method; the PJ1963 jar test gives a WATER volume fraction (supernatant_water_fraction_pj1963). |
| ICQ_GIC_DRY_NO_EXCESS | gravimetric content of the matrix without excess ice | GMC w/o EI | 1 | (m_water - m_excess) / m_dry. | dry mass | (m_w - m_ex)/m_dry | gic_dry_without_excess | ADC_JAGO ('GMC without EI') |  |
| ICQ_VISIBLE | visible ice content (field estimate) |  | 1 (fraction of volume) | Visual estimate of the volume % of visible segregated + massive ice in a horizon/interval; excludes pore ice. | volume (estimate) | estimate; from layer thicknesses: sum(h_ice)/(sum(h_ice)+sum(h_mineral)) | visible_ice_fraction_from_thickness | AND2026 section 5.3; PJ1963 Table I B | NOT a VIC. AND2026: ice matrices >50 %, visible segregated 1-50 %. |
| ICQ_RU_II | iciness due to visible ice inclusions (Russian i_i) | i_i | 1 | Iciness of frozen soil due to visible ice inclusions (GOST); field estimate I_i = sum(h_i)/sum(h_m) over >=5 schlieren. | volume / thickness ratio | I_i = sum(h_i)/sum(h_m) (as printed in GOST R 58325 7.1.3); fraction = I/(1+I) | gostr58325_iciness_index; gostr58325_index_to_fraction | GOSTR58325 7.1.3; GOST25100_2020 Tables Б.25-Б.26 | As printed the field formula is a ratio ice:mineral, not a fraction of the interval. |
| ICQ_RU_ITOT | total iciness (Russian i_tot) | i_tot | 1 | Total volume content of ice of the frozen soil (GOST 25100-2020 Table A.1 no. 46 'Total volume content of ice'). | frozen volume | - | gost_iciness_class (classes) | GOST25100_2020 Table A.1, Tables Б.26-Б.27 | Equivalent in concept to ICQ_VIC. |
| ICQ_WEDGE_ICE_VOLUME | wedge-ice volume of a section/unit | WIV | 1 (fraction of section volume or exposure area) | Share of a cryostratigraphic unit occupied by wedge ice (from exposure areas, transects or borehole hit rates). | volume/area of unit | area_wedge_ice / area_section | - | KAN2022 (Table 1 wedge-ice areas); STR2014 (~50 vol%); IRYP2 field_sites 'wedge_ice' | IRYP v2 'wedge_ice' values are free text ranges ('40-50', '~10 to 15') in 70 of 442 site records. |
| ICQ_THAW_STRAIN | thaw strain | epsilon | 1 | Thaw settlement / original thickness of frozen ground that thawed. | length | (e_f - e_t)/(1 + e_f); frozen saturated e_f = 1.09 w Gs | thaw_strain_from_void_ratios; void_ratio_frozen_saturated | HAR1988 'thaw strain' p. 85; STE2010 Eqs 2-3 | Eq. 2 of STE2010 not legible in the PDF text; standard identity used. |

## Constants and their assumptions (ice_content_constants.csv)

| name | value | unit | source | notes |
|---|---|---|---|---|
| rho_ice_physical | 0.917 | g/cm3 | FS2010 section 4 ('Freezing is accompanied by a volume expansion of 9.05 %' -> 1/1.0905) | pure ice near 0 C |
| rho_ice_convention | 0.9 | g/cm3 | KAR2022 Eqs 1-2 ('Gi is the density of ice (0.9)'); SHUR2010 p. 13; ADC_JAGO (excess ice volume = mass/0.9) | rounded value used by the Shur school and Karjalainen; ~1.9 % lower than 0.917, i.e. VIC/EIC ~1.9 % higher |
| water_to_ice_volume_factor | 1.09 | 1 | SJ1998 p. 994 ('water content x 1.09'); STE2010 Eq. 3 | = 1/0.917 |
| rho_water | 1.0 | g/cm3 | convention; confirmed by authors' decision 2026-10-08 |  |
| rho_ice_project | 0.917 | g/cm3 | authors' decision 2026-10-06 | density for every value the project derives (= rho_ice_physical); rho_ice_convention only to reproduce a source |
| rho_mineral | 2.65 | g/cm3 | authors' decision 2026-10-08 (quartz-dominated mineral; = Gs_default_STE2010) | mineral volume fractions in model exports |
| rho_organic | 1.3 | g/cm3 | authors' decision 2026-10-08; value used by CryoGridLite (1300 kg m-3), ArcSurf brief 4.5.3 | organic volume fractions in model exports |
| oc_to_om_factor | 2.0 | 1 | authors' decision 2026-10-08; Pribyl 2010, Geoderma 156, 75-83 | organic matter = factor x organic carbon; the traditional van Bemmelen factor 1.724 is not used |
| Gs_mineral_KAR2022 | 2.5 | 1 | KAR2022 section 2.2.2 | class M (>90 % mineral) |
| Gs_mixed_KAR2022 | 2.0 | 1 | KAR2022 section 2.2.2 | class MP |
| Gs_organic_KAR2022 | 1.5 | 1 | KAR2022 section 2.2.2 | class P (>90 % peat/organic) |
| Gs_default_STE2010 | 2.65 | 1 | STE2010 p. 479 ('2.65 assumed if not measured') | quartz-dominated mineral soil |
| oven_drying | 90 C, 72 h |  | KAN2022 p. 6; STE2010 p. 479; SHUR2010 p. 13 | Shur-school drying protocol (geotechnical standard is 105-110 C; not checked here) |

## Rule for derived values

A derived value is never stored alone. Every VIC (or EIC) that was computed rather than measured must be stored
with: the raw GIC exactly as reported, its basis (dry/wet), the density or specific gravity used and its origin
(measured vs assumed class value), the ice density used, and the method code (`KAR2022_dbd`, `KAR2022_sg`,
`NIEER2026_dry`, `NIEER2026_wet`, `ADC_mass_volume`). `icecontent.derive_vic()` returns exactly this record
(`DerivedValue.as_record()`). This is a requirement for the schema: see REPORT.

## Sources

- **ADC_DTLB** (opened): Kanevskiy, M. et al. Cryostratigraphy and ground-ice content of the upper permafrost in drained-lake basins, northern Alaska, April-May 2019. Arctic Data Center (file DTLB_drilling_Apr_May_2019_Moisture_contents.csv). Author list not read from EML. https://doi.org/10.18739/A2KP7TS1Q
- **ADC_JAGO** (opened): Kanevskiy, M., Jorgenson, M.T., Liljedahl, A., Daanen, R.P., Shur, Y.L. (2020). Cryostratigraphy and ground-ice content of the upper permafrost at the Jago River study site, Northern Alaska, July-August 2018. Arctic Data Center (files Jago_2018_Moisture_content.csv, Jago_Aug_2018_boreholes_summary.pdf, EML). https://doi.org/10.18739/A22J6853K
- **AND2026** (opened): Andersen, M.L., Kanevskiy, M., Ping, C.-L., Jorgenson, M.T., Rooney, E.C., Shur, Y., Jastrow, J.D., Matamala, R., Jelinski, N.A. (2026). Toward a standardization of cryostructure and cryogenic soil structure terminology for the field description of permafrost-affected soils. Soil Science Society of America Journal 90, e70182. https://doi.org/10.1002/saj2.70182
- **FS2010** (opened): French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206. https://doi.org/10.1016/j.earscirev.2010.04.002
- **GOST25100_2020** (opened): ГОСТ 25100-2020 Грунты. Классификация [GOST 25100-2020 Soils. Classification]. Interstate standard, in force 2021-01-01. Tables 3, Б.7, Б.13, Б.14, Б.19, Б.25-Б.27, А.1; Appendix Е (correspondence with ISO 14688-2:2017 and ASTM D2487-17). https://www.pf-stis.com/documents/gost-25100-2020.pdf
- **GOSTR58325** (opened): ГОСТ Р 58325-2018 Грунты. Полевое описание [GOST R 58325-2018 Soils. Field description]. Росстандарт, приказ 18.12.2018 N 1124-ст. Приложение Г (Tables Г.1, Г.2), section 7.1. https://files.stroyinf.ru/Data2/1/4293732/4293732782.pdf
- **HAR1988** (opened): Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, Technical Memorandum 142. https://doi.org/10.4224/20386561
- **IRYP2** (opened): Strauss, J. et al. (2022). Database of Ice-Rich Yedoma Permafrost Version 2 (IRYP v2). PANGAEA (file-based: shapefiles, GDB, photos). https://doi.org/10.1594/PANGAEA.940078
- **KAN2022** (opened): Kanevskiy, M., Shur, Y., Bigelow, N.H., Bjella, K.L., Douglas, T.A., Fortier, D., Jones, B.M., Jorgenson, M.T. (2022). Yedoma cryostratigraphy of recently excavated sections of the CRREL Permafrost Tunnel near Fairbanks, Alaska. Frontiers in Earth Science 9, 758800. https://doi.org/10.3389/feart.2021.758800
- **KAR2022** (opened): Karjalainen, O., Aalto, J., Kanevskiy, M.Z., Luoto, M., Hjort, J. (2022). High-resolution predictions of ground ice content for the Northern Hemisphere permafrost region. Earth System Science Data Discussions (preprint), sections 2.2.1-2.2.2, Eqs. (1)-(3); Supplementary_Data_1.xlsx. https://doi.org/10.5194/essd-2022-144
- **PJ1963** (opened): Pihlainen, J.A., Johnston, G.H. (1963; memorandum dated 1962-10-26). Guide to a field description of permafrost for engineering purposes. National Research Council of Canada, Associate Committee on Soil and Snow Mechanics, Technical Memorandum 79 (DBR-TM-79). https://doi.org/10.4224/40003252
- **SHUR2010** (opened): Shur, Y., Kanevskiy, M., Dillon, M., Stephani, E., O'Donnell, J. (2010). Geotechnical investigations for the Dalton Highway Innovation Project as a case study of the ice-rich syngenetic permafrost. Alaska DOT&PF Report FHWA-AK-RD-10-06, 112 pp. https://dot.alaska.gov/stwddes/research/assets/pdf/fhwa_ak_rd_10_06.pdf
- **SJ1998** (opened): Shur, Y.L., Jorgenson, M.T. (1998). Cryostructure development on the floodplain of the Colville River Delta, northern Alaska. Permafrost, 7th International Conference, Proceedings, Yellowknife, Collection Nordicana 55, 993-999. https://www.arlis.org/docs/vol1/ICOP/40770716/CD-ROM/Proceedings/PDF001189/150193.pdf
- **STE2010** (opened): Stephani, E., Fortier, D., Shur, Y. (2010). Applications of cryofacies approach to frozen ground engineering - case study of a road test site along the Alaska Highway (Beaver Creek, Yukon, Canada). GEO2010, 63rd Canadian Geotechnical Conference & 6th Canadian Permafrost Conference, Calgary, 476-483. https://members.cgs.ca/documents/conference2010/GEO2010/pdfs/GEO2010_062.pdf
- **STR2014** (opened): Strauss, J., Schirrmeister, L., Wetterich, S., Kunitsky, V.V. (2014). Yedoma - loess or not loess - that's the question. 4th European Conference on Permafrost, Evora, 18-21 June 2014 (talk abstract). hdl:10013/epic.43698. https://epic.awi.de/id/eprint/35773/
- **WANG2026** (NOT OPENED - no): Wang, B., Ran, Y., Li, X., Hjort, J., Karjalainen, O., Wu, Q., Sheng, Y., Jin, H., Zou, D., Zhao, L., Ma, R., Sun, Z., Cheng, G. (2026). Near-surface ground ice map of the Northern Hemisphere. Science Bulletin 71. NOT OPENED: publisher site returned a CAPTCHA (not bypassed). Equations implemented from the coding assistant's description + standard identities; UNVERIFIED. https://doi.org/10.1016/j.scib.2026.02.028
