# Material type (V0)

Top-level type of every physical sample (scope widened 2026-10-02: all permafrost samples). Exactly one value
per sample. Ice samples additionally take `ground_ice_genetic` / `ground_ice_form` (see ground_ice.md); sediment samples
take host-sediment and cryostructure terms; biological subsamples take MIxS terms (vocab/measurement/).
Codes are stable identifiers; labels may be translated.

## Terms

| code | label | definition | source (location) | notes |
|---|---|---|---|---|
| MAT_SED | sediment / mineral soil | Unconsolidated mineral earth material (frozen or thawed) sampled for its solid phase; mineral soil material has < 17 % organic C by weight, or < 30 % organic matter where no organic C is measured (CSSC 1998; G. Hugelius and H. Lantuit, 2026-11-04). | CSSC1998 (ch. 16 Table 6) | The organic/mineral cut differs between schemes: CSSC 1998 17 % OC, about 30 % organic matter (used here); KST 2022 12 % OC; GOST 25100-2020 3 % organic matter (mineral) / >=50 % (peat); USCS organic >=5 % (GOST App. E.3.5). Record the measured value, not only the class. |
| MAT_ORG | peat / organic soil material | Organic earth material (peat, organic-rich sediment, forest floor); organic soil material has >= 17 % organic C by weight, or >= 30 % organic matter where no organic C is measured (CSSC 1998; G. Hugelius and H. Lantuit, 2026-11-04). | CSSC1998 (ch. 16 Table 6) | Fibric/hemic/sapric subdivision is in the host-sediment vocabulary (HS_ORG_*). |
| MAT_CORE | bulk frozen sample (sediment + ice, undivided) | Frozen core section or block kept with its ice; the sample on which gravimetric/volumetric/excess ice content and cryostructure are determined. | ADC_JAGO (Jago_2018_Moisture_content.csv (frozen core samples weighed, oven-dried 90 C 72 h)) | After thawing, its derivatives are MAT_SED/MAT_ORG (solid) and MAT_WATER_PORE (supernatant/pore water). |
| MAT_ICE | ground ice | Sample consisting predominantly of ice (wedge, segregated, massive, buried, etc.); GOST 25100-95 calls 'ice' material with <=10 % (by volume) admixtures. | HAR1988 ('ice, ground' p. 46; GOST25100_95 section 3 definition 'Лед') | Genetic type in ground_ice_genetic, morphology in ground_ice_form. 'Ice soil'/'ледогрунт' (iciness >0.8) is MAT_ICE with form FORM_ICE_SOIL. |
| MAT_WATER_MELT | meltwater of a ground-ice sample | Water obtained by melting an ice sample (for isotopes, ions, DOC, EC). | FS2010 ((generic; e.g. stable isotopes of ice, section 8)) |  |
| MAT_WATER_PORE | pore / supernatant water of frozen sediment | Water extracted from thawed frozen sediment (supernatant after thaw, rhizon, centrifuge, squeezing); represents pore + segregated ice of the sediment. | PJ1963 (Table I note (b): supernatant water test) | Record extraction method; supernatant water also gives excess ice (see ice_content). |
| MAT_WATER_CRYOPEG | cryopeg brine | Unfrozen (cryotic) saline water/brine in a cryopeg within permafrost. | HAR1988 ('cryopeg' p. 22) | PANGAEA strings 'Cryopeg', 'Cryopegs water' (dataset 809476 family). |
| MAT_WATER_REF | reference water / ice not from permafrost | Snow, rain, river, lake, sea water or surface ice sampled as isotopic/chemical reference next to permafrost samples. |  (observed in PANGAEA ground-ice datasets (e.g. 'Snow', 'Rain', 'River water', 'Icing')) | Not a permafrost sample; keep only as linked reference. Buried icing/lake ice IN permafrost is MAT_ICE (GEN_BUR_*). |
| MAT_GAS_ICE | gas trapped in ground ice | Gas released from bubbles/inclusions of an ice sample (melt-extraction or crushing). | FS2010 (section 8 (gas composition of ice used to infer ice type)) |  |
| MAT_GAS_PORE | pore / headspace gas of permafrost sediment | Gas contained in or released from frozen or thawed sediment (headspace, pore gas). |  (PROBE, gas family) |  |
| MAT_ROCK | bedrock (frozen or unfrozen) | Consolidated rock; ice occurs in joints/bedding (rock cryotextures: GOST R 58325 Table G.2). | FS2010 (section 5; GOSTR58325 Table Г.2) |  |
| MAT_REMAINS | macro-remains picked from permafrost | Wood, plant macrofossils, roots, bone, teeth, insects, etc. removed from the sediment matrix; typical dated material. |  (observed in PANGAEA 'Dated material'/'Material' columns (e.g. 'Mammoth tibia', 'Plant fragments', 'Wood')) | Taxon/element in palaeoecology fields. |
| MAT_BIO_SUB | biological subsample | Subsample taken (aseptically) for microbiology, metagenomics, sedaDNA or viability; described with MIxS terms. |  (PROBE, biology family) | Material of the parent (sediment/ice) still recorded on the parent. |

## Sources

- **ADC_JAGO** (opened): Kanevskiy, M., Jorgenson, M.T., Liljedahl, A., Daanen, R.P., Shur, Y.L. (2020). Cryostratigraphy and ground-ice content of the upper permafrost at the Jago River study site, Northern Alaska, July-August 2018. Arctic Data Center (files Jago_2018_Moisture_content.csv, Jago_Aug_2018_boreholes_summary.pdf, EML). https://doi.org/10.18739/A22J6853K
- **FS2010** (opened): French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206. https://doi.org/10.1016/j.earscirev.2010.04.002
- **GOST25100_95** (opened): ГОСТ 25100-95 Грунты. Классификация [GOST 25100-95 Soils. Classification] (superseded). Table 3 (ice types) and Table Б.32 (cryogenic textures by soil type). Electronic text (Kodeks) read at vashdom.ru. https://www.vashdom.ru/gost/25100-95/
- **GOSTR58325** (opened): ГОСТ Р 58325-2018 Грунты. Полевое описание [GOST R 58325-2018 Soils. Field description]. Росстандарт, приказ 18.12.2018 N 1124-ст. Приложение Г (Tables Г.1, Г.2), section 7.1. https://files.stroyinf.ru/Data2/1/4293732/4293732782.pdf
- **HAR1988** (opened): Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, Technical Memorandum 142. https://doi.org/10.4224/20386561
- **KST2022** (opened): Soil Survey Staff (2022). Keys to Soil Taxonomy, 13th edition. USDA Natural Resources Conservation Service. ('Mineral and organic soil material', p. 7-9; kinds of organic soil materials). (downloaded by the soil-horizon helper; see vocab/soil_horizon/VERIFICATION.md)
- **PJ1963** (opened): Pihlainen, J.A., Johnston, G.H. (1963; memorandum dated 1962-10-26). Guide to a field description of permafrost for engineering purposes. National Research Council of Canada, Associate Committee on Soil and Snow Mechanics, Technical Memorandum 79 (DBR-TM-79). https://doi.org/10.4224/40003252
