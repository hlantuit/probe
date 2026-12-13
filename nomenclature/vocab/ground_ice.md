# Ground ice: genetic type, form, timing, morphology (V1)

The Shur school keeps the **descriptive** term separate from the **genetic** one: Andersen et al. (2026, Table 1
and section 2.3.2) use 'massive' as a morphological term covering many genetic types, while French & Shur (2010,
section 4) classify ground ice by water source and freezing process (after Mackay 1972 / Johnston 1981). A record
therefore carries `ground_ice_form` (what is seen), optionally `ground_ice_genetic` (interpretation, with confidence
and evidence, e.g. isotopes, crystallography, gas) and `ice_timing` (epi-/syn-/anti-syngenetic). Bubble, clarity and
inclusion attributes follow Andersen et al. (2026) Tables 2-3 and Pihlainen & Johnston (1963) Table I C.

Russian equivalents are given only where a Russian normative or scientific text was opened (GOST 25100-95,
GOST 25100-2020, GOST R 58325-2018, Vtyurina 1974). Transliteration is a simplified BGN/PCGN scheme generated
by build.py.

## Genetic types (ground_ice_genetic.csv)

| code | label | broader | definition | source (location) | Russian | notes |
|---|---|---|---|---|---|---|
| GEN_PORE | pore ice (ice cement, interstitial ice) |  | Ice in the pores of soil/rock formed by in-situ freezing of pore moisture; on melting yields no water in excess of the unfrozen pore volume. | HAR1988 ('ice, pore' p. 48; FS2010 section 4 ('bonding material that holds soil grains together')) | лед-цемент (led-tsement) | Cryostructures ST, PS, OMX (non-segregated) are its visible expression. |
| GEN_SEG | segregated ice |  | Ice formed by migration of pore water (cryosuction) to the freezing front, forming discrete lenses/layers; hairline to >10 m thick. | HAR1988 ('ice, segregated' p. 48; FS2010 section 4) | сегрегационный лед (segregatsionnyy led) | Synonyms not recommended: Taber ice, ice gneiss, sirloin ice (HAR1988). |
| GEN_SEG_AGGR | aggradational ice | GEN_SEG | Ground ice newly formed and incorporated into permafrost as the permafrost table rises (lenses formed at the base of the active layer that do not melt for years); essentially a type of segregated ice. | HAR1988 ('ice, aggradational' p. 44; FS2010 section 9) |  | Typical of the intermediate layer (FS2010 Fig. 1). |
| GEN_INTR | intrusive ice |  | Ice formed from water injected (under pressure) into soil or rock; sill-like (tabular) or laccolith-like (domed) bodies. | HAR1988 ('ice, intrusive' p. 46) | инъекционный лед (inektsionnyy led) | 'Injection ice' is a synonym not recommended by HAR1988. |
| GEN_SEGINTR | segregated-intrusive (intrasedimental) massive ice |  | Massive tabular ice formed within sediments by a combination of ice segregation and water injection at a freezing front ('intrasedimental ice'). | COU2019 (Table 1 ('Intrasedimental ice: massive segregated-intrusive ice'); FS2010 section 7 ('segregated-injection')) |  | Opposed to buried (surface) ice in the massive-ice origin debate. FS2010 does not treat massive ice in detail (section 11). |
| GEN_PINGO | pingo ice |  | Massive ice forming the core of a pingo; may include intrusive, segregated and dilation-crack ice. | HAR1988 ('ice, pingo' p. 48) |  | AND2026 Table 1: 'pingo ice (now commonly referred to as intrusive)'. Composite genetic class. |
| GEN_DIL | dilation-crack ice |  | Ice formed in dilation cracks (e.g. in growing pingos); vertically banded, bands up to 20 cm. | HAR1988 ('ice, dilation crack' p. 45) |  |  |
| GEN_VEIN | vein ice (any origin, in cracks) |  | Comprehensive term for ice of any origin occupying cracks in permafrost (layers, sheets, wedges, reticulate nets). | HAR1988 ('ice, vein' p. 49) |  | AMBIGUOUS: FS2010 section 11 uses 'vein ice' for thermal-contraction-crack ice that forms ice wedges; AND2026 'vein' is a cryostructure (VN) lacking foliations. Use GEN_TCC when a frost-crack origin is meant. |
| GEN_TCC | thermal-contraction-crack ice | GEN_VEIN | Ice formed in thermal-contraction (frost) cracks, from snowmelt water and hoar frost; wedge ice and some vein ice. | HAR1988 ('ice, thermal contraction crack' p. 49; FS2010 section 4 ('vein ice')) |  |  |
| GEN_WEDGE | wedge ice (ice-wedge ice) | GEN_TCC | Ice of an ice wedge: repeated ice veins at the same location; vertically to subvertically foliated, often discoloured by sediment, with vertically aligned bubbles. | HAR1988 ('ice, wedge' p. 49; 'ice wedge' p. 51; AND2026 section 2.3.3) | повторно-жильный лед (povtorno-zhil'nyy led) | Timing (epi/syn/anti-syngenetic) is recorded with V1c ice_timing, not as separate genetic codes. |
| GEN_TKCAVE | thermokarst-cave ice ('pool ice') |  | Ice formed by freezing of water impounded in underground thermo-erosional channels/cavities in permafrost (often along ice wedges); clear, lenticular bodies. | FS2010 (section 11; Table 3 ('Clear ice ... interpreted as thermokarst-cave ice'); AND2026 Table 1) | пещерный лед (peshchernyy led) | Often underlain by reticulate-chaotic cryostructure (KAN2022). |
| GEN_OPENCAV | open-cavity (sublimation) ice |  | Ice formed in an open cavity or crack by sublimation of atmospheric water vapour (like hoar frost). | HAR1988 ('ice, open-cavity' p. 47) |  |  |
| GEN_CLOSEDCAV | closed-cavity ice |  | Ice formed in a closed space or cavity in permafrost (e.g. vapour-diffusion crystals in gas-formed cavities). | HAR1988 ('ice, closed-cavity' p. 45) |  |  |
| GEN_BUR | buried (surface) ice |  | Ice formed or deposited on the ground surface and later covered by sediment (glacier, lake, river, sea ice, icings, snowbanks). | HAR1988 ('ice, buried' p. 44; COU2019 Table 1 ('Buried surface ice')) | погребенный лед (pogrebennyy led) | HAR1988: 'ground ice ... generally excludes buried ice'. The database keeps it as ground ice sensu lato. |
| GEN_BUR_GLAC | buried glacier ice | GEN_BUR | Relict glacier ice preserved under sediment cover in permafrost. | COU2019 (Table 1; title/abstract) | погребенный ледниковый лед (pogrebennyy lednikovyy led) |  |
| GEN_BUR_GLAC_ENG | buried glacier ice, englacial | GEN_BUR_GLAC | Buried glacier ice of englacial facies: clear to milky, bubble-poor/bubble-rich foliations, mostly large crystals. | COU2019 (Table 1) |  |  |
| GEN_BUR_GLAC_BAS | buried glacier ice, basal | GEN_BUR_GLAC | Buried basal glacier ice: high sediment content, debris laminations, suspended clasts, small grains. | COU2019 (Table 1) |  | FS2010 section 7: suspended cryostructure also forms in debris-rich basal glacier ice. |
| GEN_BUR_SNOW | buried snowbank (firn) ice | GEN_BUR | Buried snowbank ice: milky white to light brown, loosely compacted, bubble-rich, may contain organic inclusions. | COU2019 (Table 1) | инфильтрационный (снежный) лед (infil'tratsionnyy (snezhnyy) led) |  |
| GEN_BUR_LAKE | buried lake ice | GEN_BUR | Lake ice buried by sediment. | HAR1988 ('ice, buried' comment) | погребенный озерный лед (pogrebennyy ozernyy led) | PANGAEA string 'Buried lake ice'. |
| GEN_BUR_RIVER | buried river ice | GEN_BUR | River ice buried by sediment. | HAR1988 ('ice, buried' comment) | речной лед (rechnoy led) |  |
| GEN_BUR_SEA | buried sea ice | GEN_BUR | Sea ice buried by sediment. | HAR1988 ('ice, buried' comment) | морской лед (morskoy led) |  |
| GEN_BUR_ICING | buried icing (aufeis, naled) | GEN_BUR | Icing (aufeis/naled) ice buried by sediment. | HAR1988 ('ice, buried' comment) | наледный лед (nalednyy led) | Modern (unburied) icing samples are MAT_WATER_REF. |
| GEN_UNDET | ground ice, origin undetermined |  | Ice whose origin was not (or could not be) interpreted; use with a ground_ice_form term (e.g. massive tabular ice of unknown origin). | AND2026 (section 2.3 (morphology-first description)) |  | Default for harvested records that give only a form. |

## Forms (ground_ice_form.csv)

| code | label | definition | size / threshold | source (location) | notes |
|---|---|---|---|---|---|
| FORM_PORE | pore ice / ice cement (non-segregated) | Ice filling pores without lenses; visible (structureless, organic-matrix) or not visible (porous). | no lenses | AND2026 (section 2.1; Table 1) | Detail via cryostructure ST/PS/OMX. |
| FORM_LENS | ice lens | Dominantly horizontal, lens-shaped body of ice of any dimension (hairline to >10 m). | any size; 'very thick and extensive lenses are better termed massive ice beds' | HAR1988 ('ice lens' p. 50) | Small lenses are described as cryostructure (LEN, LAY, micro-). |
| FORM_BELT | ice belt / ice layer | Isolated horizontal band of ice (may hold suspended soil aggregates, bubbles), lacking the repeating pattern of layered cryostructure; marks a former permafrost-table position. | >=5 mm thick, no maximum (AND2026); 'several mm to several cm' (SHUR2010 p.17) | AND2026 (section 2.2.5 'Ice belts'; Table 1) | Russian 'пояски' (Katasonov 1954 via VTY1974 p. 66). |
| FORM_VEIN | ice vein | Ice-filled crack or fissure in the ground. | FS2010: single veins <1 cm wide, ~1 m vertical extent (section 11) | HAR1988 ('ice vein' p. 51) |  |
| FORM_WEDGE | ice wedge (wedge-shaped foliated ice body) | Massive, generally wedge-shaped body, apex downward, of foliated/vertically banded ice. | <10 cm to >3 m wide at top (HAR1988); up to 50 m deep, 0.5-4 m wide (FS2010 section 11) | HAR1988 ('ice wedge' p. 51) | Cryostructure code WI (AND2026). |
| FORM_MASSIVE | massive ice (shape unspecified) | Large mass of ground ice with little sediment whose shape (tabular, wedge, irregular) is not stated. | see FORM_TABULAR | HAR1988 ('ice, massive' p. 47 ('comprehensive term ... large masses of ground ice, including ice wedges, pingo ice, buried ice and large ice lenses'); AND2026 2.3.2) | Use for records that only say 'massive ice'. Cryostructure code MA. |
| FORM_TABULAR | massive tabular ice (massive ice bed, sheet ice) | Large tabular body (bed, sheet) of ground ice with little sediment. | HAR1988: massive ice beds have ice content >=250 % (ice-to-dry-soil weight); below that 'massive icy beds'. VTY1975 via STE2010: massive tabular ice >=30 cm thick. SJ1998: sheet ice 25-50 cm thick. | HAR1988 ('ice, massive' p. 47) | Russian 'пластовый лед' (plastovyy led); cryostructure code MA. |
| FORM_ICY_BED | massive icy bed (ice-rich sediment bed) | Tabular ice-rich bed with ice content <250 % (dry weight basis). | <250 % GIC | HAR1988 ('ice, massive' comment p. 47) |  |
| FORM_BODY | ice body / ice inclusion (irregular) | Ice inclusion without a repeating pattern and without lens-like shape, larger than porphyritic inclusions. | >5 cm thick, usually <=10 cm (AND2026); larger bodies -> ice matrix / massive | AND2026 (section 2.2.5 'Ice bodies') | Cryostructure code BOD. |
| FORM_MASSIVE_IRREG | massive ice body, irregular | Large ice body that is neither tabular nor wedge-shaped (e.g. pool ice, pingo core, chunks). | PJ1963 'ICE' group: >1 inch (2.54 cm) thick | PJ1963 (section 4.2.2 (C): 'random or irregularly oriented layers, vertical wedge-shaped sheets, chunks or blocks') |  |
| FORM_COATING | ice coating / crust | Ice coating on or below particles, clasts or aggregates. | thickness irrelevant (AND2026) | PJ1963 (Table II 'Ice coatings on particles'; AND2026 'Crustal') | Cryostructure CR; ASTM Vc. |
| FORM_CRYSTALS | ice crystals / small inclusions | Very small individual ice particles or inclusions visible in the soil face. |  | PJ1963 (Table II 'Ice crystal') | ASTM Vx; AND2026 porphyritic (1-5 cm inclusions) is coarser. |
| FORM_ICE_SOIL | ice with soil inclusions ('ice soil', ледогрунт) | Ice-dominated material holding soil inclusions; ASTM/NRC 'ICE + soil type'; GOST 'ледогрунт' (iciness >0.80). | PJ1963: >1 inch ice; GOST: i_i > 0.80 (clayey) or i_tot > 0.80 (sand) / >0.85 (clayey) | PJ1963 (Table I C ('ICE + soil type'); GOST25100_2020 Tables Б.26-Б.27) | PANGAEA strings 'Ice soil', 'Ice-cement' etc. |

## Timing (ice_timing.csv)

| code | label | definition | source (location) | Russian |
|---|---|---|---|---|
| TIM_EPI | epigenetic | Formed after deposition of the host sediment (permafrost table/freezing front moves downward; ice wedges grow mainly in width). | FS2010 (section 3; HAR1988 'ice, epigenetic' p. 45) | эпигенетический (epigeneticheskiy) |
| TIM_SYN | syngenetic | Formed more or less simultaneously with deposition; permafrost table rises with sedimentation; ice wedges grow upward and widen. | FS2010 (section 3; HAR1988 'ice, syngenetic' p. 49) | сингенетический (singeneticheskiy) |
| TIM_ANTISYN | anti-syngenetic (ice wedges) | Ice wedge growing downward as the surface is lowered by mass wasting/erosion. | AND2026 (section 2.3.3 (after Mackay 1990)) |  |
| TIM_POLY | polygenetic | Permafrost body partly syngenetic and partly epigenetic (e.g. syngenetic upper part, epigenetic lower part). | FS2010 (section 3) | полигенетический (poligeneticheskiy) |
| TIM_PARASYN | parasyngenetic | Freezing of a lake talik from the side associated with partial lake drainage (Katasonov 1962). | FS2010 (section 7 (Fig. 8B)) | парасингенетический (parasingeneticheskiy) |

## Ice morphology attributes (ice_morphology.csv)

| attribute | value | label | rule | source |
|---|---|---|---|---|
| bubble_type | ROUND | round |  | AND2026 Table 2 |
| bubble_type | TUBULAR | tubular | give width and length | AND2026 Table 2 |
| bubble_type | IRREGULAR | irregular | give width and length | AND2026 Table 2 |
| bubble_type | NONE | none |  | AND2026 Table 2 |
| bubble_size | VF | very fine | <0.5 mm (diameter) | AND2026 Table 2 |
| bubble_size | F | fine | 0.5-<1 mm | AND2026 Table 2 |
| bubble_size | M | medium | 1-<3 mm | AND2026 Table 2 |
| bubble_size | CO | coarse | 3-<5 mm | AND2026 Table 2 |
| bubble_size | L | large | 5-<10 mm | AND2026 Table 2 |
| bubble_size | XL | extremely large | >10 mm | AND2026 Table 2 |
| bubble_length | S | short | <3 mm (tubular/irregular) | AND2026 Table 2 |
| bubble_length | M | medium | 3-<10 mm | AND2026 Table 2 |
| bubble_length | L | long | 10-<30 mm | AND2026 Table 2 |
| bubble_length | XL | extremely long | >30 mm | AND2026 Table 2 |
| bubble_distribution | HOM | homogeneous | bubbles uniformly distributed | AND2026 Table 2 |
| bubble_distribution | HET_NR | heterogeneous non-random | aligned / predictable / locally organized | AND2026 Table 2 |
| bubble_distribution | HET_R | heterogeneous random | no predictable pattern | AND2026 Table 2 |
| bubble_abundance | FEW | few | 0-10 % | AND2026 Table 2 |
| bubble_abundance | COMMON | common | 10-20 % | AND2026 Table 2 |
| bubble_abundance | MANY | many | 20-30 % | AND2026 Table 2 |
| bubble_orientation | VERT | vertical |  | AND2026 Table 2 |
| bubble_orientation | INCL | inclined |  | AND2026 Table 2 |
| bubble_orientation | HORIZ | horizontal |  | AND2026 Table 2 |
| bubble_orientation | RAND | random |  | AND2026 Table 2 |
| ice_clarity | CLEAR | clear |  | AND2026 Table 3; PJ1963 Table II 'Clear ice: transparent, moderate number of air bubbles' |
| ice_clarity | OPAQUE | opaque |  | AND2026 Table 3 (PJ1963 'cloudy': relatively opaque but sound and non-pervious) |
| ice_colour | WHITE | white |  | AND2026 Table 3 |
| ice_colour | GRAY | gray |  | AND2026 Table 3 |
| ice_colour | BROWN | brown |  | AND2026 Table 3 ('Brown, etc.') |
| ice_inclusion | MINERAL | mineral | estimate size/shape/abundance like bubbles | AND2026 Table 3 |
| ice_inclusion | ROCK | rock |  | AND2026 Table 3 |
| ice_inclusion | ORGANIC | organic |  | AND2026 Table 3 |
| foliation_orientation | VERT | vertical |  | AND2026 Table 3 |
| foliation_orientation | HORIZ | horizontal |  | AND2026 Table 3 |
| foliation_orientation | INCL | inclined |  | AND2026 Table 3 |
| foliation_spacing_mm | NUM | numerical estimate (mm) |  | AND2026 Table 3 |
| ice_hardness | HARD | hard | of the mass, not crystals | PJ1963 Table I C |
| ice_hardness | SOFT | soft |  | PJ1963 Table I C |
| ice_structure_pj | CLEAR | clear |  | PJ1963 Table I C / Table II |
| ice_structure_pj | CLOUDY | cloudy | relatively opaque (air bubbles or other reasons), sound and non-pervious | PJ1963 Table II |
| ice_structure_pj | POROUS | porous | numerous interconnected voids | PJ1963 Table II |
| ice_structure_pj | CANDLED | candled | rotted into long, loosely bonded columnar crystals | PJ1963 Table II |
| ice_structure_pj | GRANULAR | granular | coarse equidimensional weakly bonded crystals | PJ1963 Table II |
| ice_structure_pj | STRATIFIED | stratified |  | PJ1963 Table I C |

## Size thresholds that differ between schemes

| body | threshold | source |
|---|---|---|
| ICE (NRC/ASTM) | visible ice > 1 inch (2.54 cm) thick | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |
| ice matrix (Shur school) | > 50 % visible ice by volume | AND2026 Fig. 1, section 2.3, 5.3 |
| ice belt | >= 5 mm, no maximum | AND2026 section 2.2.5 |
| ice body | > 5 cm, usually <= 10 cm | AND2026 section 2.2.5 |
| massive tabular ice (Russian usage) | >= 30 cm thick | STE2010 p. 477 citing Vtyurin (1975) |
| massive ice bed | ice content >= 250 % (dry weight) | HAR1988 'ice, massive' p. 47 |
| sheet ice, Colville delta | 25-50 cm thick | SJ1998 p. 995 |
| solid ice (Colville system) | > 10 cm thick | SJ1998 Table 1 |
| field description of ground ice in cores | inclusions and layers > 10 cm | GOSTR58325 7.1.4 note |
| 'ice' (GOST) | <= 10 % (by volume) admixtures | GOST25100_95 section 3 |
| ice soil / ледогрунт | iciness > 0.80 | GOST25100_2020 Tables Б.26-Б.27 |

## Sources

- **AKDOT2007** (opened): Alaska Department of Transportation and Public Facilities (2007). Alaska Geotechnical Procedures Manual; incl. Alaska Field Guide for Soil Classification (effective 1 Oct 2003), section 6.2 'Frozen Soil' and Figure 6-1 'Description and Classification of Frozen Soils (after ASTM D4083)' (PDF page 83). https://dot.alaska.gov/stwddes/desmaterials/assets/pdf/geo_man/geotechmanual_all_07.pdf
- **AND2026** (opened): Andersen, M.L., Kanevskiy, M., Ping, C.-L., Jorgenson, M.T., Rooney, E.C., Shur, Y., Jastrow, J.D., Matamala, R., Jelinski, N.A. (2026). Toward a standardization of cryostructure and cryogenic soil structure terminology for the field description of permafrost-affected soils. Soil Science Society of America Journal 90, e70182. https://doi.org/10.1002/saj2.70182
- **COU2019** (opened): Coulombe, S., Fortier, D., Lacelle, D., Kanevskiy, M., Shur, Y. (2019). Origin, burial and preservation of late Pleistocene-age glacier ice in Arctic permafrost (Bylot Island, NU, Canada). The Cryosphere 13, 97-111. https://doi.org/10.5194/tc-13-97-2019
- **FS2010** (opened): French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206. https://doi.org/10.1016/j.earscirev.2010.04.002
- **GOST25100_2020** (opened): ГОСТ 25100-2020 Грунты. Классификация [GOST 25100-2020 Soils. Classification]. Interstate standard, in force 2021-01-01. Tables 3, Б.7, Б.13, Б.14, Б.19, Б.25-Б.27, А.1; Appendix Е (correspondence with ISO 14688-2:2017 and ASTM D2487-17). https://www.pf-stis.com/documents/gost-25100-2020.pdf
- **GOST25100_95** (opened): ГОСТ 25100-95 Грунты. Классификация [GOST 25100-95 Soils. Classification] (superseded). Table 3 (ice types) and Table Б.32 (cryogenic textures by soil type). Electronic text (Kodeks) read at vashdom.ru. https://www.vashdom.ru/gost/25100-95/
- **GOSTR58325** (opened): ГОСТ Р 58325-2018 Грунты. Полевое описание [GOST R 58325-2018 Soils. Field description]. Росстандарт, приказ 18.12.2018 N 1124-ст. Приложение Г (Tables Г.1, Г.2), section 7.1. https://files.stroyinf.ru/Data2/1/4293732/4293732782.pdf
- **HAR1988** (opened): Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, Technical Memorandum 142. https://doi.org/10.4224/20386561
- **KAN2022** (opened): Kanevskiy, M., Shur, Y., Bigelow, N.H., Bjella, K.L., Douglas, T.A., Fortier, D., Jones, B.M., Jorgenson, M.T. (2022). Yedoma cryostratigraphy of recently excavated sections of the CRREL Permafrost Tunnel near Fairbanks, Alaska. Frontiers in Earth Science 9, 758800. https://doi.org/10.3389/feart.2021.758800
- **PJ1963** (opened): Pihlainen, J.A., Johnston, G.H. (1963; memorandum dated 1962-10-26). Guide to a field description of permafrost for engineering purposes. National Research Council of Canada, Associate Committee on Soil and Snow Mechanics, Technical Memorandum 79 (DBR-TM-79). https://doi.org/10.4224/40003252
- **SHUR2010** (opened): Shur, Y., Kanevskiy, M., Dillon, M., Stephani, E., O'Donnell, J. (2010). Geotechnical investigations for the Dalton Highway Innovation Project as a case study of the ice-rich syngenetic permafrost. Alaska DOT&PF Report FHWA-AK-RD-10-06, 112 pp. https://dot.alaska.gov/stwddes/research/assets/pdf/fhwa_ak_rd_10_06.pdf
- **SJ1998** (opened): Shur, Y.L., Jorgenson, M.T. (1998). Cryostructure development on the floodplain of the Colville River Delta, northern Alaska. Permafrost, 7th International Conference, Proceedings, Yellowknife, Collection Nordicana 55, 993-999. https://www.arlis.org/docs/vol1/ICOP/40770716/CD-ROM/Proceedings/PDF001189/150193.pdf
- **STE2010** (opened): Stephani, E., Fortier, D., Shur, Y. (2010). Applications of cryofacies approach to frozen ground engineering - case study of a road test site along the Alaska Highway (Beaver Creek, Yukon, Canada). GEO2010, 63rd Canadian Geotechnical Conference & 6th Canadian Permafrost Conference, Calgary, 476-483. https://members.cgs.ca/documents/conference2010/GEO2010/pdfs/GEO2010_062.pdf
- **VTY1974** (opened): Втюрина Е.А. (1974). Криогенное строение пород сезоннопротаивающего слоя [Vtyurina, E.A. Cryogenic structure of the seasonally thawing layer]. Москва: Наука. OCR text of a scan; quoted for attested Russian terms and for its account of Katasonov (1954). https://geocryology.com/wp-content/uploads/2026/02/
