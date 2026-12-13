# Crosswalks to the Shur-school vocabularies

Direction is always FROM another scheme TO our vocabularies. `relation` reads: the SOURCE term is *exact* / *broader* (covers the target and more) / *narrower* (a special case of the target) / *lossy* (overlap, limits differ) / *no-equivalent* relative to the target. Multiple targets are separated by `|`. Every row cites the opened source and location (`ref`). Russian rows carry Cyrillic, a generated transliteration and an English gloss.

| file | rows | exact | broader | narrower | lossy | no-equivalent |
|---|---|---|---|---|---|---|
| xw_russian.csv | 75 | 23 | 2 | 7 | 17 | 26 |
| xw_murton_french_1994.csv | 26 | 11 | 2 | 3 | 5 | 5 |
| xw_nrc_astm.csv | 26 | 9 | 2 | 2 | 11 | 2 |
| xw_field_log.csv | 36 | 13 | 0 | 2 | 16 | 5 |
| xw_sediment.csv | 54 | 6 | 0 | 2 | 46 | 0 |
| xw_awi_pangaea_patterns.csv | 34 | 23 | 0 | 1 | 9 | 1 |
| xw_shur_school_legacy.csv | 47 | 32 | 2 | 4 | 9 | 0 |

Soil horizons (USDA <-> WRB/FAO) are in `vocab/soil_horizon/crosswalk_usda_wrb.csv`; measurement variables in `vocab/measurement/measurement_variables.csv` (standards: PANGAEA, CF, MIxS, ISCN).

## Older Shur-school usages (xw_shur_school_legacy.csv)

| scheme | term | description as read | target | relation | ref | notes |
|---|---|---|---|---|---|---|
| SJ1998 | P n | pore, nonvisible (structureless) | CS_PS | exact | SJ1998 Table 1 |  |
| SJ1998 | P v | pore, visible | CS_ST | exact | SJ1998 Table 1 | size classes v/f/m/c/l kept as sj98_size |
| SJ1998 | O | organic-matrix (nonvisible / visible) | CS_OMX | broader | SJ1998 Table 1; p. 995 | nonvisible organic-matrix would be CS_PS in AND2026 |
| SJ1998 | C | crustal (entire c / partial p) | CS_CR | exact | SJ1998 Table 1 |  |
| SJ1998 | V v | vein, vertical or inclined | CS_VN | exact | SJ1998 Table 1 |  |
| SJ1998 | V i | vein, irregularly oriented | CS_RT\|CS_DEN | lossy | SJ1998 Table 1 |  |
| SJ1998 | L | lenticular (h/i/c/g; planar/wavy; v/f/m) | CS_LEN | exact | SJ1998 Table 1 | orientation qualifiers sj98_lenticular_orientation |
| SJ1998 | B | layered or bedded (<10 cm thick; sparse <5 %, medium 5-25 %, dense 25-50 %) | CS_LAY | broader | SJ1998 Table 1 | includes ice belts ('belt (thick-layered) cryogenic structure', p. 995) that AND2026 separates as CS_BLT |
| SJ1998 | R t | reticulate, trapezoidal (prismatic) | CS_IRT | lossy | SJ1998 Table 1 |  |
| SJ1998 | R l | reticulate, lattice (regular, blocky) | CS_RRT | exact | SJ1998 Table 1 |  |
| SJ1998 | R f | reticulate, foliated (platy) | CS_RT | lossy | SJ1998 Table 1 |  |
| SJ1998 | A | ataxitic (suspended); medium 50-75 %, dense 75-95 %, very dense 95-99 % ice | CS_SUS | exact | SJ1998 Table 1 |  |
| SJ1998 | S | solid (>10 cm thick): clear, opaque, dirty <1 % soil, porous, columnar | CS_MA | exact | SJ1998 Table 1 |  |
| SJ1998 | S h | solid, sheet, horizontally stratified | CS_MA | narrower | SJ1998 Table 1 | form FORM_TABULAR |
| SJ1998 | S w | solid, wedge, vertically stratified | CS_WI | exact | SJ1998 Table 1 |  |
| SJ1998 | composite | composite cryogenic structure (layered + fine/medium reticulate between layers) | CS_LAY\|CS_RT | lossy | SJ1998 p. 995 |  |
| SHUR2010 | porous (structureless) | no visible ice (Fig. 2.2 empty box) | CS_NS | lossy | SHUR2010 Fig. 2.2 | AND2026 splits into CS_ST (visible) / CS_PS (non-visible) |
| SHUR2010 | porphyritic |  | CS_PRH | exact | SHUR2010 Fig. 2.2 |  |
| SHUR2010 | crustal |  | CS_CR | exact | SHUR2010 Fig. 2.2 |  |
| SHUR2010 | lenticular |  | CS_LEN | exact | SHUR2010 Fig. 2.2 |  |
| SHUR2010 | layered |  | CS_LAY | exact | SHUR2010 Fig. 2.2 |  |
| SHUR2010 | braided |  | CS_NWLAY | exact | SHUR2010 Fig. 2.2; AND2026 2.2.1 ('braided' = NWLAY) |  |
| SHUR2010 | reticulate (< 50 % ice) |  | CS_RT | exact | SHUR2010 Fig. 2.2 |  |
| SHUR2010 | suspended (ataxitic) (> 50 % ice) |  | CS_SUS | exact | SHUR2010 Fig. 2.2 |  |
| SHUR2010 | latent micro-lenticular |  | CS_LATMLEN | exact | SHUR2010 Fig. 3.3 |  |
| SHUR2010 | micro-porphyritic (porous visible) |  | CS_MPRH | exact | SHUR2010 Fig. 3.3 |  |
| SHUR2010 | micro-lenticular | lenses and spacing usually <= 0.5 mm | CS_MLEN | narrower | SHUR2010 p. 16 | AND2026 limit < 1 mm |
| SHUR2010 | micro-layered lenticular |  | CS_MLAYLEN | exact | SHUR2010 Fig. 3.3 |  |
| SHUR2010 | micro-layered |  | CS_MLAY | exact | SHUR2010 Fig. 3.3 |  |
| SHUR2010 | micro-braided lenticular |  | CS_MBRDLEN | exact | SHUR2010 Fig. 3.3 | not in AND2026 Table 6 (provisional code) |
| SHUR2010 | micro-braided |  | CS_MBRD | exact | SHUR2010 Fig. 3.3 |  |
| SHUR2010 | micro-ataxitic (suspended) |  | CS_MSUS | exact | SHUR2010 Fig. 3.3 |  |
| SHUR2010 | belt-like / ice 'belts' | distinct ice layers several mm to several cm | CS_BLT | exact | SHUR2010 p. 17, Fig. 3.8 |  |
| FS2010 | micro-lenticular (CRREL tunnel) | thin short lenses, thickness generally < 0.5 mm | CS_MLEN | narrower | FS2010 section 7 (1) |  |
| FS2010 | layered (CRREL tunnel) | ice layers 0.2-1.0 cm thick, spacing 2-5 cm | CS_LAY | narrower | FS2010 section 7 (2) |  |
| FS2010 | lenticular-layered (CRREL tunnel) | lenses 0.5-1.5 mm thick, few mm-1 cm long, forming continuous layers with soil inclusions | CS_LEN\|CS_LAY | lossy | FS2010 section 7 (3) | no AND2026 type; closest CS_MLAYLEN |
| FS2010 | massive (Bray et al. 2006) | Fig. 7A 'massive cryostructure' | CS_PS | lossy | FS2010 Fig. 7; AND2026 Table 1 ('Massive (Bray et al. 2006)' listed under porous) |  |
| FS2010 | reticulate-chaotic |  | CS_RTCH | exact | FS2010 Fig. 6C |  |
| STE2010 | Lenticular | lens-shaped ice > 1 mm (Fig. 3 caption) | CS_LEN | exact | STE2010 Table 1; Fig. 3 |  |
| STE2010 | Microlenticular | < 1 mm | CS_MLEN | exact | STE2010 Table 1; Fig. 3 |  |
| STE2010 | Layered/belt-like structure | assemblage of lenticular cryostructures, cm-dm thick | CS_LAY\|CS_BLT | lossy | STE2010 Table 1 |  |
| STE2010 | Ice veins | frost crack 1-5 mm; dilation/extension cracks cm-dm | CS_VN | exact | STE2010 Table 1 |  |
| STE2010 | Reticulate | net of sub-horizontal lenses and sub-vertical veins, 35-95 % volume | CS_RT | exact | STE2010 Table 1 | ice range exceeds AND2026's <50 % |
| STE2010 | Suspended | aggregates in ice, up to 90-95 % volume | CS_SUS | exact | STE2010 Table 1 |  |
| STE2010 | Crustal | ice coating around fragments/aggregates | CS_CR | exact | STE2010 Table 1 |  |
| STE2010 | Porous visible | pore ice visible to the eye; < 30 % volume | CS_ST\|CS_MPRH | lossy | STE2010 Table 1; SHUR2010 Fig. 3.3 | AND2026 would call visible pore ice in mineral soil 'structureless' |
| STE2010 | Porous invisible | pore ice not visible; < 10-30 % volume | CS_PS | exact | STE2010 Table 1 |  |

## GSC Open File 6041 NRC codes as found

See `xw_nrc_gsc_of6041.csv` (generated by build/build_xw_of6041.py from the OF6041 'Ground Ice' table; 17 distinct GR_ICE_DES values, counts per value; combination semantics are our reading - OF6041 defines only single codes).

## Russian (xw_russian.csv)

| source term | translit | English | target | relation | ref | notes |
|---|---|---|---|---|---|---|
| массивная | massivnaya | massive (no visible schlieren; ice cement only) | CS_NS | broader | GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; HAR1988 p. 24 (Soviet 'massive') | Covers visible (CS_ST) and non-visible (CS_PS) pore ice. NEVER map to CS_MA (massive ICE): opposite meaning. |
| массивно-поровая | massivno-porovaya | massive-porous | CS_PS | exact | HAR1988 p. 24; AND2026 Table 1 ('massive-porous ... frozen sands not completely saturated') |  |
| линзовидная | linzovidnaya | lens-like / lenticular | CS_LEN | exact | GOSTR58325 Table Г.1; AND2026 Table 1 ('lens-type', Kudriavtsev 1978) |  |
| слоистая | sloistaya | layered | CS_LAY | exact | GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; HAR1988 p. 24 | Russian usage also covers ice belts (AND2026 2.2.1). |
| волнистая | volnistaya | wavy (layered) | CS_LAY | narrower | GOSTR58325 Table Г.1 ('Слоистая, волнистая') | Subtype W of AND2026 Table 6; parallelism unknown. |
| сетчатая | setchataya | reticulate (net-like) | CS_RT | exact | GOSTR58325 Table Г.1; GOST25100_95 Table Б.32 | GOST R groups it with 'uniformly reticulate'. |
| ячеистая | yacheistaya | cellular (reticulate) | CS_RT | exact | GOSTR58325 Table Г.1 ('Ячеистая, сетчатая') |  |
| сложно сетчатая | slozhno setchataya | complex reticulate | CS_IRT | lossy | GOSTR58325 Table Г.1 (non-uniformly reticulate) | May also be CS_RTCH. |
| решетчатая | reshetchataya | lattice (lattice type) | CS_RRT | lossy | HAR1988 p. 24 (English 'lattice type' only; Cyrillic form not seen in an opened source) | Cyrillic UNVERIFIED. |
| корковая | korkovaya | crustal / crust-like | CS_CR | exact | GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; AND2026 Table 1 ('crust-like') |  |
| порфировая | porfirovaya | porphyritic | CS_PRH | exact | GOSTR58325 Table Г.1 ('Порфировая, пятнистая') |  |
| порфировидная | porfirovidnaya | porphyritic (porphyry-like) | CS_PRH | exact | GOST25100_95 Table Б.32 |  |
| пятнистая | pyatnistaya | spotted | CS_PRH | lossy | GOSTR58325 Table Г.1 |  |
| базальная | bazal'naya | basal (coarse clasts/aggregates floating in ice) | CS_SUS | narrower | GOSTR58325 Table Г.1 (coarse-clastic soils); GOST25100_95 Table Б.32; AND2026 Table 1 ('basal ... coarse inclusions in an ice matrix') | FS2010 section 5 also uses 'basal' for brecciated rock cryotexture. |
| базально-слоистая | bazal'no-sloistaya | basal-layered | CS_SUS\|CS_LAY | lossy | HAR1988 p. 24 (English only) | Cyrillic UNVERIFIED. |
| атакситовая | ataksitovaya | ataxitic | CS_SUS | exact | GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; FS2010 Table 2; AND2026 2.3.1 |  |
| массивно-агрегатная | massivno-agregatnaya | massive-agglomerate | CS_SUS | lossy | HAR1988 p. 24 (English only); AND2026 Table 1 lists it under both reticulate and suspended | Cyrillic UNVERIFIED (reconstructed from the English). |
| сетчато-блоковая | setchato-blokovaya | lattice-block type | CS_IRT | lossy | HAR1988 p. 24 (English only); AND2026 Table 1 ('reticulate-blocky ... similar to irregular reticulate') | Cyrillic UNVERIFIED. |
| шлировая | shlirovaya | schlieren (segregated-ice) texture | CS_SEG | exact | VTY1974 (e.g. 'шлировая', 12 occurrences counted in OCR text) |  |
| микрошлировая | mikroshlirovaya | micro-schlieren | CS_MICRO | lossy | VTY1974 (11 occurrences; one description gives schlieren 'до 1 мм') | Size limit not defined in the opened text. |
| тонкошлировая | tonkoshlirovaya | thin-schlieren | CS_SEG | narrower | VTY1974 (10 occurrences) | thickness class VN/TN implied, not defined |
| среднешлировая | sredneshlirovaya | medium-schlieren | CS_SEG | narrower | VTY1974 |  |
| толстошлировая | tolstoshlirovaya | thick-schlieren | CS_SEG | narrower | VTY1974 ('толстошлировой слоистой криотекстуры') |  |
| неполношлировая | nepolnoshlirovaya | incomplete schlieren (transitional to massive) | CS_LATMLEN | lossy | VTY1974 ('группа криотекстур, переходных от шлировых к массивным') | No exact Shur equivalent. |
| ложношлировая | lozhnoshlirovaya | false (pseudo-) schlieren, in peat | CS_OMX | lossy | VTY1974 (peat: 'ложных шлиров') |  |
| частослоистая | chastosloistaya | densely layered | CS_LAY | narrower | VTY1974 | SJ1998 layer density 'dense' (25-50 %). |
| неполнослоистая | nepolnosloistaya | incompletely layered | CS_LEN | lossy | VTY1974 |  |
| сетчато-слоистая | setchato-sloistaya | reticulate-layered | CS_RT\|CS_LAY | lossy | VTY1974 (legend item 8 of a figure) |  |
| микросетчатая | mikrosetchataya | micro-reticulate |  | no-equivalent | VTY1974 | AND2026 has no micro-reticulate type; closest CS_MICRO. |
| неполносетчатая | nepolnosetchataya | incomplete reticulate | CS_RT | lossy | VTY1974; SJ1998 p. 995 ('incomplete reticulate structure'); SHUR2010 Fig. 5.18 caption ('reticulate incomplete') |  |
| гнездовая | gnezdovaya | nest-like (ice in pockets) | CS_PRH\|CS_BOD | lossy | VTY1974 ('массивная с отдельными гнездами льда') |  |
| поясковая | poyaskovaya | belt-like | CS_BLT | exact | VTY1974 p. 66 (Katasonov 1954 'прослойки-пояски'); SHUR2010 p. 17 ('belts') |  |
| скрытопоясковая | skrytopoyaskovaya | latent-belt | CS_SUS | lossy | VTY1974 (Katasonova's name for ataxitic texture of the lower seasonally thawed layer) |  |
| цементная | tsementnaya | cement (ice-cement) texture | CS_NS | exact | VTY1974 ('цементного льдообразования'); GOST25100_2020 3.10 ('лед-цемент') |  |
| трещинная | treshchinnaya | fissure |  | no-equivalent | GOSTR58325 Table Г.2; GOST25100_95 Table Б.32 | closest CS_VN; bedrock gap in Shur scheme |
| трещинная расширенная | treshchinnaya rasshirennaya | widened fissure |  | no-equivalent | GOSTR58325 Table Г.2 | cf. FS2010 Fig. 4D 'frost-widened joint' |
| трещинно-жильная | treshchinno-zhil'naya | fissure-vein |  | no-equivalent | GOSTR58325 Table Г.2 |  |
| пластово-трещинная | plastovo-treshchinnaya | bedding-fissure |  | no-equivalent | GOSTR58325 Table Г.2 |  |
| пластовая | plastovaya | bedding (sheet) texture of rock |  | no-equivalent | GOST25100_95 Table Б.32 | not 'пластовый лед' (tabular massive ice) |
| полостная | polostnaya | cavity texture of rock |  | no-equivalent | GOST25100_95 Table Б.32 |  |
| конституционный лед | konstitutsionnyy led | constitutional (intra-ground) ice | GEN_PORE\|GEN_SEG\|GEN_INTR | broader | GOST25100_95 Table 3; GOST25100_2020 Table 3 ('Льды конституционные (грунтовые)') | GOST 2020 also lists glacier, infiltration and wedge ice as its subtypes. |
| сегрегационный лед | segregatsionnyy led | segregation ice | GEN_SEG | exact | GOST25100_2020 Table 3; GOST25100_95 Table 3 |  |
| инъекционный лед | inektsionnyy led | injection ice | GEN_INTR | exact | GOST25100_2020 Table 3; HAR1988 p. 46 (injection = intrusive, not recommended) |  |
| ледниковый лед | lednikovyy led | glacier ice | GEN_BUR_GLAC | lossy | GOST25100_2020 Table 3 (as a subtype of constitutional ice); GOST25100_95 Table 3 | GOST 2020 groups it under constitutional ice; HAR1988/COU2019 treat it as buried surface ice. |
| погребенный лед | pogrebennyy led | buried ice | GEN_BUR | exact | GOST25100_95 Table 3 (type 'Погребенные') |  |
| наледный лед | nalednyy led | icing (aufeis, naled) ice | GEN_BUR_ICING | exact | GOST25100_95 Table 3 | if buried; modern icing = MAT_WATER_REF |
| речной лед | rechnoy led | river ice | GEN_BUR_RIVER | exact | GOST25100_95 Table 3 | if buried |
| озерный лед | ozernyy led | lake ice | GEN_BUR_LAKE | exact | GOST25100_95 Table 3 | if buried |
| морской лед | morskoy led | sea ice | GEN_BUR_SEA | exact | GOST25100_95 Table 3 | if buried |
| донный лед | donnyy led | bottom (anchor) ice | GEN_BUR | narrower | GOST25100_95 Table 3 | no specific Shur/NRC code |
| инфильтрационный (снежный) лед | infil'tratsionnyy (snezhnyy) led | infiltration (snow) ice | GEN_BUR_SNOW | lossy | GOST25100_95 Table 3; GOST25100_2020 Table 3 ('инфильтрационные') |  |
| жильный лед | zhil'nyy led | vein ice | GEN_VEIN | exact | GOST25100_95 Table 3; GOST25100_2020 Table 3 |  |
| повторно-жильный лед | povtorno-zhil'nyy led | repeated-vein ice (ice wedge) | GEN_WEDGE | exact | GOST25100_2020 Table 3; GOST25100_95 Table 3 ('повторножильные') |  |
| пещерный лед | peshchernyy led | cave ice | GEN_TKCAVE | lossy | GOST25100_95 Table 3 (type 'Пещерно-жильные') | HAR1988 'ice, cave' (p. 44) is ice in caves of temperate areas; thermokarst-cave ice is narrower. |
| пластовый лед | plastovyy led | tabular (massive) ice | GEN_UNDET | no-equivalent | STE2010 p. 477 (massive tabular ice >=30 cm, after Vtyurin 1975); FORM_TABULAR | A form, not a genesis: map form to FORM_TABULAR. |
| ледогрунт | ledogrunt | ice soil (ice with soil, iciness >0.8) | FORM_ICE_SOIL | exact | GOST25100_2020 Tables Б.26-Б.27 | maps to the FORM vocabulary |
| лед-цемент | led-tsement | ice cement | GEN_PORE | exact | GOST25100_2020 3.10; HAR1988 p. 48 (synonym of pore ice) |  |
| слабольдистый | slabol'distyy | slightly icy (rock, i_i  <=0.01) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| льдистый | l'distyy | icy (rock, i_i >0.01 <=0.05) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| сильнольдистый | sil'nol'distyy | very icy (rock, i_i >0.05 ) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| нельдистый | nel'distyy | non-icy (clayey, i_i  <=0.03) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| слабольдистый | slabol'distyy | slightly icy (clayey, i_i >0.03 <=0.2) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| льдистый | l'distyy | icy (clayey, i_i >0.2 <=0.4) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| сильнольдистый | sil'nol'distyy | very icy (clayey, i_i >0.4 <=0.8) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| ледогрунт | ledogrunt | ice soil (clayey, i_i >0.8 ) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| нельдистый | nel'distyy | non-icy (clayey, i_tot  <=0.2) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| слабольдистый | slabol'distyy | slightly icy (clayey, i_tot >0.2 <=0.35) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| льдистый | l'distyy | icy (clayey, i_tot >0.35 <=0.5) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| сильнольдистый | sil'nol'distyy | very icy (clayey, i_tot >0.5 <=0.85) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| ледогрунт | ledogrunt | ice soil (clayey, i_tot >0.85 ) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| нельдистый | nel'distyy | non-icy (sand, i_tot  <=0.2) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| слабольдистый | slabol'distyy | slightly icy (sand, i_tot >0.2 <=0.4) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| льдистый | l'distyy | icy (sand, i_tot >0.4 <=0.6) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| сильнольдистый | sil'nol'distyy | very icy (sand, i_tot >0.6 <=0.8) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |
| ледогрунт | ledogrunt | ice soil (sand, i_tot >0.8 ) |  | no-equivalent | GOST25100_2020 Tables Б.25-Б.27 | class of a measured quantity; use icecontent.gost_iciness_class() |

## Murton & French 1994 (xw_murton_french_1994.csv)

| scheme | term | label | target | relation | notes |
|---|---|---|---|---|---|
| Murton & French 1994 cryostructure | Sl | structureless | CS_NS | broader | FS2010 Table 2: 'ice is not visible ... lacks a cryostructure (termed massive in the Russian literature)'; Fig. 5A: pore ice in sand/gravel. AND2026 cites M&F for 'structureless = VISIBLE pore ice' - contradiction; see REPORT. |
| Murton & French 1994 cryostructure | Le | lenticular | CS_LEN | exact | FS2010 Table 2 / Fig. 5; descriptors inclination, thickness, length, shape, relationship |
| Murton & French 1994 cryostructure | La | layered | CS_LAY | broader | continuous bands of ice, sediment or both; includes what AND2026 separates as ice belts (CS_BLT) |
| Murton & French 1994 cryostructure | R | regular-reticulate (code as printed in FS2010 Table 2) | CS_RRT | exact | Table 2 prints 'R', Fig. 5A prints 'Rr' |
| Murton & French 1994 cryostructure | Rr | regular reticulate | CS_RRT | exact | FS2010 Fig. 5A |
| Murton & French 1994 cryostructure | Ri | irregular reticulate | CS_IRT | exact | FS2010 Fig. 5A; Table 2 |
| Murton & French 1994 cryostructure | Cr | crustal | CS_CR | exact | ice crust or rim around a rock clast and gravel |
| Murton & French 1994 cryostructure | Su | suspended | CS_SUS | exact | 'ataxitic' in the Russian transliterated literature |
| Murton & French 1994 layered/lenticular descriptor | parallel | parallel | AND2026 Table 6 subtype P (subtype 1) | exact |  |
| Murton & French 1994 layered/lenticular descriptor | non-parallel | non-parallel | AND2026 Table 6 subtype N (subtype 1) | exact |  |
| Murton & French 1994 layered/lenticular descriptor | planar | planar | AND2026 Table 6 subtype P (subtype 2) | exact |  |
| Murton & French 1994 layered/lenticular descriptor | wavy | wavy | AND2026 Table 6 subtype W (subtype 2) | exact |  |
| Murton & French 1994 layered/lenticular descriptor | curved | curved | AND2026 Table 6 subtype C (subtype 2) | exact |  |
| Murton & French 1994 cryofacies | I | pure ice (pure ice; VIC 100 %; cryostructures: Le, La) | CS_MA | lossy | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | SPI | sand-poor ice (sediment-poor ice; VIC >75 to <=100 %; cryostructures: Le, La, Su) | CS_IM | narrower | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | API | aggregate-poor ice (sediment-poor ice; VIC >75 to <=100 %; cryostructures: -) | CS_IM | narrower | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | SRI | sand-rich ice (sediment-rich ice; VIC >50 to <=75 %; cryostructures: -) | CS_IM | narrower | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | ARI | aggregate-rich ice (sediment-rich ice; VIC >50 to <=75 %; cryostructures: Le, La, Su) | CS_SUS | lossy | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IRS | ice-rich sand (ice-rich sediment; VIC >25 to <=50 %; cryostructures: Sl, Le, La) | CS_SEG | lossy | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IRM | ice-rich mud (ice-rich sediment; VIC >25 to <=50 %; cryostructures: Le, La, Rr, Ri, Cr) | CS_SEG | lossy | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IRD | ice-rich diamicton (ice-rich sediment; VIC >25 to <=50 %; cryostructures: -) | CS_SEG | lossy | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IPM | ice-poor mud (ice-poor sediment; VIC <=25 %; cryostructures: Sl; various) |  | no-equivalent | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IPS | ice-poor sand (ice-poor sediment; VIC <=25 %; cryostructures: non-ice sedimentary structures) |  | no-equivalent | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IPG | ice-poor gravel (ice-poor sediment; VIC <=25 %; cryostructures: non-ice sedimentary structures) |  | no-equivalent | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IPD | ice-poor diamicton (ice-poor sediment; VIC <=25 %; cryostructures: non-ice sedimentary structures) |  | no-equivalent | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |
| Murton & French 1994 cryofacies | IPP | ice-poor peat (ice-poor sediment; VIC <=25 %; cryostructures: non-ice sedimentary structures) |  | no-equivalent | volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies() |

## NRC / ASTM D4083 (xw_nrc_astm.csv)

| scheme | symbol | description | target | relation | ref | notes |
|---|---|---|---|---|---|---|
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | N | ice not visible (segregated ice not visible by eye) | CS_NS | lossy | PJ1963 Table I A; AKDOT2007 Fig. 6-1 | N excludes visible pore ice? No: 'none of the frozen water occupies space in excess of the original voids' as seen by eye; micro-cryostructures are often logged as N (STE2010 p. 481; SHUR2010 p. 17). |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Nf | poorly bonded or friable | CS_PS | narrower | PJ1963 Table I A; AKDOT2007 Fig. 6-1; AND2026 Table 1 (PS ~ Nbn/Nf) |  |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Nb | well bonded | CS_NS | lossy | PJ1963 Table I A | subdivided into Nbn / Nbe |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Nbn | well bonded, no excess ice | CS_PS | narrower | PJ1963 Table I A; AKDOT2007 Fig. 6-1 ('n'); AND2026 Table 1 |  |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Nbe | well bonded, excess ice | CS_ST\|CS_OMX\|CS_PRH\|CS_LATMLEN | lossy | PJ1963 Table I A; AKDOT2007 Fig. 6-1 ('e'); AND2026 Table 1 (ST = Nbe; OMX, PRH include Nbe) | Excess ice without visible ice: in Shur-school terms usually non-segregated (ST/OMX) or latent micro-cryostructure. |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | V | visible ice, < 1 inch thick | CS_SEG | lossy | PJ1963 Table I B; AKDOT2007 Fig. 6-1 | 1 inch (2.54 cm) thickness limit vs AND2026 <50 % visible-ice limit |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Vx | individual ice crystals or inclusions | CS_PRH\|CS_BOD | lossy | PJ1963 Table I B; AND2026 Table 1 (PRH Vx/Nbe; BOD Vx; OMX Vx) |  |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Vc | ice coatings on particles | CS_CR | exact | PJ1963 Table I B; AND2026 Table 1 (CR = Vc) |  |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Vr | random or irregularly oriented ice formations | CS_RT\|CS_VN\|CS_DEN | broader | PJ1963 Table I B; AND2026 Table 1 (reticulate, vein, dendromorphic = Vr) |  |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Vs | stratified or distinctly oriented ice formations | CS_LAY\|CS_LEN\|CS_MICRO\|CS_BLT | broader | PJ1963 Table I B; AND2026 Table 1 (layered, lenticular, micro = Vs; belts Vs/ice+soil) |  |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | Vu | (uniformly distributed? - definition not read) | CS_OMX | lossy | AND2026 Table 1 only ('Nbe/Vu/Vr/Vx' for organic matrix) | UNVERIFIED: 'Vu' absent from PJ1963 and from AKDOT2007 Fig. 6-1; presumably added in a later ASTM D4083 revision. |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | ICE | visible ice > 1 inch thick, without soil inclusions | CS_MA\|CS_WI | lossy | PJ1963 Table I C; AKDOT2007 Fig. 6-1; AND2026 Table 1 (MA, WI = Ice) | also FORM_TABULAR / FORM_WEDGE / FORM_MASSIVE_IRREG |
| NRC (Pihlainen & Johnston 1963) / ASTM D4083 | ICE + soil type | ice with soil inclusions (> 1 inch) | CS_SUS | lossy | PJ1963 Table I C; AND2026 Table 1 (SUS = Ice + soil) | also FORM_ICE_SOIL (exact) |
| NRC/ASTM ice descriptor | hard | hard | ice_hardness.HARD | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | soft | soft | ice_hardness.SOFT | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | clear | clear | ice_clarity.CLEAR | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | cloudy | cloudy | ice_clarity.OPAQUE | lossy | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | porous | porous | ice_structure_pj.POROUS | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | candled | candled | ice_structure_pj.CANDLED | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | granular | granular | ice_structure_pj.GRANULAR | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | stratified | stratified | ice_structure_pj.STRATIFIED | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | colourless | colourless | ice_clarity.CLEAR | lossy | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | gray | gray | ice_colour.GRAY | exact | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | blue | blue |  | no-equivalent | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | contains few thin silt inclusions | contains few thin silt inclusions | ice_inclusion.MINERAL | lossy | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |
| NRC/ASTM ice descriptor | ice saturation: medium / low (N group, not fully saturated soils) | ice saturation: medium / low (N group, not fully saturated soils) |  | no-equivalent | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |  |

## Field-log terms (xw_field_log.csv)

| term | target | relation | ref | notes |
|---|---|---|---|---|
| no visible ice | CS_NS | lossy | PJ1963 App. A log ('Frozen--no visible ice segregation'); SHUR2010 Fig. 5.8 captions ('porous cryostructure (no visible ice)') | SHUR2010 equates it with porous; may hide micro-cryostructures |
| NVI | CS_NS | lossy | common abbreviation of 'no visible ice' - NOT seen in an opened log (UNVERIFIED) |  |
| well bonded | CS_NS | lossy | PJ1963 Table II; AKDOT2007 Fig. 6-1 | N-group qualifier; keep as bonding attribute |
| poorly bonded | CS_PS | lossy | PJ1963 Table II |  |
| friable | CS_PS | lossy | PJ1963 Table II |  |
| hairline ice lenses | CS_MICRO\|CS_LEN | lossy | PJ1963 App. A log | thickness 'hairline' ~ VN |
| ice lenses | CS_LEN | lossy | PJ1963 Table II ('Ice Lenses'); AND2026 Table 1 |  |
| horizontal ice lenses | CS_LEN\|CS_LAY | lossy | PJ1963 App. A log ('1/4" hor. ice lenses') |  |
| ice crystals | CS_PRH | lossy | PJ1963 Table II; AND2026 Table 1 |  |
| ice coatings | CS_CR | exact | PJ1963 Table II; AKDOT2007 Fig. 6-1 |  |
| ice with soil inclusions | CS_SUS | lossy | PJ1963 Table I C | FORM_ICE_SOIL |
| massive ice | CS_MA | exact | AND2026 Table 1; HAR1988 p. 47 | form FORM_TABULAR/FORM_MASSIVE_IRREG unknown |
| ice-rich |  | no-equivalent | FS2010 Table 4 ('ice-rich sediment' 25-50 % VIC, M&F 1994); STE2010 | descriptive ice-content word; not a cryostructure |
| ice-poor |  | no-equivalent | FS2010 Table 4 ('ice-poor sediment' <=25 % VIC) |  |
| excess ice |  | no-equivalent | HAR1988 p. 45; PJ1963 Table II | quantity: ICQ_EIC |
| visible ice % |  | no-equivalent | PJ1963 Table I B ('estimate volume of visible segregated ice ... as percentage of total sample volume'); AND2026 5.3 | quantity: ICQ_VISIBLE |
| thawed | CTX_AL_U | lossy | PJ1963 App. A log ('THAWED') | state at sampling, not necessarily the active layer |
| frozen |  | no-equivalent | PJ1963 App. A | state attribute |
| ALU | CTX_AL_U | exact | ADC_JAGO Table 1 |  |
| UFAL | CTX_AL_U | exact | ADC_JAGO Fig. 3 legend |  |
| ALF | CTX_AL_F | exact | ADC_JAGO Table 1 |  |
| FAL | CTX_AL_F | exact | ADC_JAGO Figs 2-3 legend |  |
| TL | CTX_TL | exact | ADC_JAGO Figs 2-3 legend |  |
| IL | CTX_IL | exact | ADC_JAGO Figs 2-3 legend ('ice-rich intermediate layer') |  |
| IL-PD | CTX_IL | narrower | ADC_JAGO Table 1 | suffix PD undefined in the documents read |
| IL-WD | CTX_IL | narrower | ADC_JAGO Table 1 | suffix WD undefined in the documents read |
| ALF-TL | CTX_AL_F\|CTX_TL | lossy | ADC_JAGO Table 1 | transitional unit |
| TL-IL | CTX_TZ | lossy | ADC_JAGO CSV 'TL-IL s+p' |  |
| IW | GEN_WEDGE | exact | ADC_JAGO Figs 2-3 legend ('IW - ice wedge') | material MAT_ICE, form FORM_WEDGE |
| Belt @48 | CS_BLT | exact | ADC_JAGO Table 1 notes |  |
| M+P silt / P+M silt | HS_FAM_ORGMIN | lossy | ADC_JAGO Table 1 (mineral + peat) | order presumably = dominance |
| s+p | HS_FAM_ORGMIN | lossy | ADC_JAGO CSV layer field | UNVERIFIED reading: silt + peat |
| Pt | HS_FAM_PEAT | exact | PJ1963 App. A log (USCS group Pt) |  |
| porous visible | CS_MPRH | lossy | STE2010 Table 1; SHUR2010 Fig. 3.3 ('micro-porphyritic (porous visible)') |  |
| porous invisible | CS_PS | exact | STE2010 Table 1 |  |
| belt-like | CS_BLT | exact | STE2010 Table 1 ('Layered/belt-like structure') |  |

## Sediment schemes (xw_sediment.csv)

| scheme | class | limits | target | relation | ref | notes |
|---|---|---|---|---|---|---|
| Wentworth (modified) | clay | <0.004 mm | PS_CLAY_F\|PS_CLAY_C\|PS_SILT_F | lossy | FB2012 p. 2-45 | USDA clay limit is 0.002 mm |
| Wentworth (modified) | silt | 0.004-0.0625 mm | PS_SILT_F\|PS_SILT_C\|PS_SAND_VF | lossy | FB2012 p. 2-45 | USDA silt/sand limit 0.05 mm |
| Wentworth (modified) | very fine sand | 0.0625-0.125 mm | PS_SAND_VF\|PS_SAND_F | lossy | FB2012 p. 2-45; WENT_HAW |  |
| Wentworth (modified) | fine sand | 0.125-0.25 mm | PS_SAND_F | narrower | FB2012 p. 2-45 | USDA fine sand 0.1-0.25 |
| Wentworth (modified) | medium sand | 0.25-0.5 mm | PS_SAND_M | exact | FB2012 p. 2-45 |  |
| Wentworth (modified) | coarse sand | 0.5-1 mm | PS_SAND_C | exact | FB2012 p. 2-45 |  |
| Wentworth (modified) | very coarse sand | 1-2 mm | PS_SAND_VC | exact | FB2012 p. 2-45 |  |
| Wentworth (modified) | granule (pebble <4 mm) | 2-4 mm | PS_GRAVEL_F | narrower | FB2012 p. 2-45; WENT_HAW |  |
| Wentworth (modified) | pebble | 4-64 mm | PS_GRAVEL_F\|PS_GRAVEL_M\|PS_GRAVEL_C | lossy | FB2012 p. 2-45 |  |
| Wentworth (modified) | cobble | 64-256 mm | PS_GRAVEL_C\|PS_COBBLE\|PS_STONE | lossy | FB2012 p. 2-45 |  |
| Wentworth (modified) | boulder | >256 mm | PS_STONE\|PS_BOULDER | lossy | FB2012 p. 2-45 |  |
| Wentworth | mud | <0.0625 mm | PS_CLAY_F\|PS_CLAY_C\|PS_SILT_F\|PS_SILT_C\|PS_SAND_VF | lossy | WENT_HAW ('Mud' = silt + clay) | Murton & French 'mud' |
| International (ISSS) | clay | <0.002 mm | PS_CLAY_F\|PS_CLAY_C | exact | FB2012 p. 2-45 |  |
| International (ISSS) | silt | 0.002-0.02 mm | PS_SILT_F | exact | FB2012 p. 2-45 |  |
| International (ISSS) | fine sand | 0.02-0.2 mm | PS_SILT_C\|PS_SAND_VF\|PS_SAND_F | lossy | FB2012 p. 2-45 |  |
| International (ISSS) | coarse sand | 0.2-2 mm | PS_SAND_F\|PS_SAND_M\|PS_SAND_C\|PS_SAND_VC | lossy | FB2012 p. 2-45 |  |
| FAO 2006 | clay | <2 um | PS_CLAY_F\|PS_CLAY_C | exact | FAO2006 Fig. 4 |  |
| FAO 2006 | silt (fine 2-20, coarse 20-63 um) | 2-63 um | PS_SILT_F\|PS_SILT_C\|PS_SAND_VF | lossy | FAO2006 Fig. 4 | 63 vs 50 um sand/silt limit |
| FAO 2006 | sand (very fine 63-125 ... very coarse 1250-2000 um) | 63-2000 um | PS_SAND_VF\|PS_SAND_F\|PS_SAND_M\|PS_SAND_C\|PS_SAND_VC | lossy | FAO2006 Fig. 4 | FAO sand sub-limits 125/200/630/1250 um differ from USDA 100/250/500/1000 |
| FAO 2006 | textural classes S, LS, SL, L, SiL, Si, SCL, CL, SiCL, SC, SiC, C |  | HS_TX_* | lossy | FAO2006 Fig. 4 | same names as USDA but on the 63-um system; HC (heavy clay) has no USDA class -> HS_TX_C (broader) |
| USCS | fines (silt or clay) | <0.074 mm (No. 200) | PS_CLAY_F\|PS_CLAY_C\|PS_SILT_F\|PS_SILT_C\|PS_SAND_VF | lossy | FB2012 p. 2-45 |  |
| USCS | fine sand | 0.074-0.42 mm | PS_SAND_VF\|PS_SAND_F\|PS_SAND_M | lossy | FB2012 p. 2-45 |  |
| USCS | medium sand | 0.42-2 mm | PS_SAND_M\|PS_SAND_C\|PS_SAND_VC | lossy | FB2012 p. 2-45 |  |
| USCS | coarse sand | 2-4.8 mm | PS_GRAVEL_F | lossy | FB2012 p. 2-45 | USCS coarse sand is USDA fine gravel |
| USCS | gravel (fine 4.8-19, coarse 19-76 mm) | 4.8-76 mm | PS_GRAVEL_F\|PS_GRAVEL_M\|PS_GRAVEL_C | lossy | FB2012 p. 2-45 |  |
| USCS | GW / GP / GM / GC / GW-GM ... | gravels | HS_FAM_GRAVEL | lossy | FM5472 App. B; GOST25100_2020 Tables Е.2, Е.4 |  |
| USCS | SW / SP | clean sands | HS_FAM_SAND | lossy | FM5472 App. B | texture S/LS |
| USCS | SM / SC / SW-SM ... | silty/clayey sands | HS_FAM_SAND\|HS_FAM_LOAM | lossy | FM5472 App. B |  |
| USCS | ML | silt, low plasticity | HS_FAM_SILT | lossy | FM5472 App. B; GOST25100_2020 Table Е.5 (ML ~ 'супесь', 'суглинок легкий') | plasticity-based, not grain-size based |
| USCS | MH | elastic silt | HS_FAM_SILT\|HS_FAM_CLAY | lossy | GOST25100_2020 Table Е.5 |  |
| USCS | CL / CL-ML | lean clay / silty clay | HS_FAM_LOAM\|HS_FAM_CLAY\|HS_FAM_SILT | lossy | GOST25100_2020 Table Е.5 |  |
| USCS | CH | fat clay | HS_FAM_CLAY | lossy | GOST25100_2020 Table Е.5 |  |
| USCS | OL / OH | organic silt/clay (organic matter >=5 %) | HS_MIN_ORGRICH | lossy | GOST25100_2020 Е.3.5 | USDA organic needs >=12 % OC |
| USCS | Pt | peat (>50 % undecomposed organic matter) | HS_FAM_PEAT | lossy | GOST25100_2020 Е.3.5; PJ1963 App. A |  |
| GOST 25100-2020 | валунный (глыбовый) грунт / boulder soil | >200 mm particles >50 % | HS_FAM_GRAVEL | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | галечниковый (щебенистый) / pebble (gravel-crushed) soil | >10 mm particles >50 % | HS_FAM_GRAVEL | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | гравийный (дресвяный) / gravel (grus) soil | >2 mm particles >50 % | HS_FAM_GRAVEL | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | песок гравелистый / gravelly sand | >2 mm particles >25 % | HS_FAM_SAND\|HS_FAM_GRAVEL | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | песок крупный / coarse sand | >0.5 mm particles >50 % | HS_TX_S\|HS_TX_COS | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | песок средней крупности / medium sand | >0.25 mm particles >50 % | HS_TX_S | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | песок мелкий / fine sand | >0.10 mm particles >=75 % | HS_TX_S\|HS_TX_FS | lossy | GOST25100_2020 Table Б.7 |  |
| GOST 25100-2020 | песок пылеватый / silty sand | >0.10 mm particles <75 % | HS_TX_S\|HS_TX_LS\|HS_TX_VFS\|HS_TX_LVFS | lossy | GOST25100_2020 Table Б.7; Table Е.4 (-> ML/SM) |  |
| GOST 25100-2020 | супесь / sandy loam (Russian) | 0.01 <= Ip <= 0.07 | HS_FAM_LOAM\|HS_FAM_SILT\|HS_FAM_SAND | lossy | GOST25100_2020 Table Б.13; Table Е.5 (-> CL, CL-ML, ML) | plasticity-based: NOT the USDA 'sandy loam' |
| GOST 25100-2020 | супесь песчанистая / sandy supes' | Ip 0.01-0.07, sand >=50 % | HS_TX_SL\|HS_TX_LS | lossy | GOST25100_2020 Table Б.14 |  |
| GOST 25100-2020 | супесь пылеватая / silty supes' | Ip 0.01-0.07, sand <50 % | HS_TX_SIL\|HS_TX_L\|HS_TX_SI | lossy | GOST25100_2020 Table Б.14 | frequent Yedoma host |
| GOST 25100-2020 | суглинок / loam (Russian, 'suglinok') | 0.07 < Ip <= 0.17 | HS_FAM_LOAM\|HS_FAM_SILT\|HS_FAM_CLAY | lossy | GOST25100_2020 Table Б.13; Table Е.5 (-> CL, CH, ML, MH) |  |
| GOST 25100-2020 | суглинок легкий/тяжелый пылеватый / light/heavy silty suglinok | Ip 0.07-0.12 / 0.12-0.17, sand <40 % | HS_TX_SIL\|HS_TX_SICL | lossy | GOST25100_2020 Table Б.14 |  |
| GOST 25100-2020 | суглинок легкий/тяжелый песчанистый / sandy suglinok | Ip 0.07-0.17, sand >=40 % | HS_TX_L\|HS_TX_SCL\|HS_TX_CL | lossy | GOST25100_2020 Table Б.14 |  |
| GOST 25100-2020 | глина / clay | Ip > 0.17 | HS_FAM_CLAY | lossy | GOST25100_2020 Table Б.13; Table Е.5 (-> CH, CL, MH) |  |
| GOST 25100-2020 | торф / peat | Ir >= 0.50 | HS_FAM_PEAT | lossy | GOST25100_2020 Table Б.19 | KST organic soil material starts at 12 % OC |
| GOST 25100-2020 | сильнозаторфованный / strongly peaty | 0.40 < Ir < 0.50 | HS_FAM_ORGMIN\|HS_ORG | lossy | GOST25100_2020 Table Б.19 |  |
| GOST 25100-2020 | среднезаторфованный / medium peaty | 0.25 < Ir <= 0.40 | HS_FAM_ORGMIN | lossy | GOST25100_2020 Table Б.19 |  |
| GOST 25100-2020 | слабозаторфованный / slightly peaty | 0.10 < Ir <= 0.25 | HS_FAM_ORGMIN | lossy | GOST25100_2020 Table Б.19 |  |
| GOST 25100-2020 | с примесью органического вещества / with organic admixture | Ir <= 0.10 | HS_MIN_ORGRICH | lossy | GOST25100_2020 Table Б.19 |  |

## AWI / PANGAEA usage (xw_awi_pangaea_patterns.csv; observed terms in crosswalks/xw_awi_pangaea_observed.csv)

| pattern | canonical term | target | relation | notes |
|---|---|---|---|---|
| \blens-?like reticulated?\b\|\blenslike retikulated\b | lens-like reticulated | CS_RT | lossy | Russian-style 'линзовидно-сетчатая'; lenses forming a net |
| \blens-?like\b(?! reticul) | lens-like | CS_LEN | exact |  |
| \bmicro ?lens\|\bmicro-?lenticular\|\bmicro lens-like | micro lenses / micro-lenticular | CS_MLEN | exact |  |
| \bmacro ?lens\|\bmacro-lenses | macro lenses | CS_LEN | lossy | AWI 'macro' = >1 mm? not defined in the dataset headers read |
| \bbanded\b\|\bbands?\b\|\bice band | banded / ice bands | CS_LAY\|CS_BLT | lossy | 'band' used for both repeated layers and isolated belts |
| \bbelts?\b\|\bbelt-like\b | ice belts | CS_BLT | exact |  |
| \bnet-?like\b\|\blattice-?like\b\|\bfine-?mesh\b | net-like / lattice-like / fine-mesh | CS_RT | lossy |  |
| \breticulat\|\bretikul\|\breticular\b | reticulate(d) | CS_RT | exact |  |
| \bchaotic\b | chaotic | CS_RTCH | lossy |  |
| \bbasal\b | basal | CS_SUS | narrower | Russian базальная |
| \bataxit | ataxitic | CS_SUS | exact |  |
| \bsuspended\b | suspended | CS_SUS | exact |  |
| \bporphyr | porphyritic | CS_PRH | exact | 'macro-porphyritic' (914874) -> CS_PRH |
| \bstructureless\b.*non-?visible\|\bnon-?visible\b\|\bnot visible\b | structureless non-visible | CS_PS | exact | AWI 'structureless non-visible' = AND2026 porous |
| \bstructureless\b | structureless | CS_NS | lossy | visibility not stated |
| \bmassive\b(?! ice) | massive (cryotexture) | CS_NS | lossy | Russian-style 'massive' = pore ice; NOT massive ice |
| \bmassive ice\b\|\btabular massive | massive ice | CS_MA | exact | form FORM_TABULAR if 'tabular'/'bed' |
| \bdistributed\b\|\bpolozatik\b | distributed / polozatik |  | no-equivalent | 'polozatik' looks like a transliteration (полосатик? 'striped'); meaning UNVERIFIED |
| \bice wedge\|\bIW\b\|\bhIW\b\|\bpIW\b\|\bPSI\b | ice wedge (IW, hIW, pIW, PSI) | GEN_WEDGE | exact | hIW Holocene, pIW Late Pleistocene, PSI present growing syngenetic (dataset legends) |
| \bsegregat | segregated ice / SIS | GEN_SEG | exact | 'Segregated ice schlieren (SIS)' |
| \bpore ice\b\|\(PI\) | pore ice (PI) | GEN_PORE | exact |  |
| \bintrasedimental\b | intrasedimental ice | GEN_SEGINTR | exact |  |
| \bsegregated-intrusive\b | segregated-intrusive ice | GEN_SEGINTR | exact |  |
| \bbasal glacier ice\b | basal glacier ice | GEN_BUR_GLAC_BAS | exact |  |
| \bburied lake ice\b | buried lake ice | GEN_BUR_LAKE | exact |  |
| \baufeis\b\|\bicing\b | aufeis / icing | GEN_BUR_ICING | lossy | modern icing = MAT_WATER_REF |
| \bice soil\b\|\bice-soil\b | ice soil | FORM_ICE_SOIL | exact |  |
| \babsolut | ice content 'absolute' (wt%) | ICQ_GIC_WET | exact | STR2014: absolute ice content = related to the wet sample weight |
| \bgravimetric\b | ice content 'gravimetric' (wt%) | ICQ_GIC_DRY | exact | PANGAEA comment: ratio of ice mass to dry sample mass (van Everdingen 1998) |
| \bvol ?%\|\bvolumetric\b | ice content vol% | ICQ_VIC | exact |  |
| \bvisual description\b | ice content by visual description | ICQ_VISIBLE | lossy | METHOD/DEVICE: Visual description |
| \bwet based\b | wet based | ICQ_GIC_WET | exact | dataset 859262 |
| \bdry based\b | dry based | ICQ_GIC_DRY | exact | dataset 859262 |
| \byedoma\b | Yedoma | CTX_U_YEDOMA | exact | IRYP v2 field_sites 'stratigrap' (442 of 442 records) |

## Sources

- **ADC_JAGO** (opened): Kanevskiy, M., Jorgenson, M.T., Liljedahl, A., Daanen, R.P., Shur, Y.L. (2020). Cryostratigraphy and ground-ice content of the upper permafrost at the Jago River study site, Northern Alaska, July-August 2018. Arctic Data Center (files Jago_2018_Moisture_content.csv, Jago_Aug_2018_boreholes_summary.pdf, EML). https://doi.org/10.18739/A22J6853K
- **AKDOT2007** (opened): Alaska Department of Transportation and Public Facilities (2007). Alaska Geotechnical Procedures Manual; incl. Alaska Field Guide for Soil Classification (effective 1 Oct 2003), section 6.2 'Frozen Soil' and Figure 6-1 'Description and Classification of Frozen Soils (after ASTM D4083)' (PDF page 83). https://dot.alaska.gov/stwddes/desmaterials/assets/pdf/geo_man/geotechmanual_all_07.pdf
- **AND2026** (opened): Andersen, M.L., Kanevskiy, M., Ping, C.-L., Jorgenson, M.T., Rooney, E.C., Shur, Y., Jastrow, J.D., Matamala, R., Jelinski, N.A. (2026). Toward a standardization of cryostructure and cryogenic soil structure terminology for the field description of permafrost-affected soils. Soil Science Society of America Journal 90, e70182. https://doi.org/10.1002/saj2.70182
- **COU2019** (opened): Coulombe, S., Fortier, D., Lacelle, D., Kanevskiy, M., Shur, Y. (2019). Origin, burial and preservation of late Pleistocene-age glacier ice in Arctic permafrost (Bylot Island, NU, Canada). The Cryosphere 13, 97-111. https://doi.org/10.5194/tc-13-97-2019
- **FAO2006** (opened): FAO (2006). Guidelines for soil description, 4th edition. Rome: FAO. Figure 4 (particle-size and textural classes, 2000-63-2 um system). (see vocab/soil_horizon/VERIFICATION.md)
- **FB2012** (opened): Schoeneberger, P.J., Wysocki, D.A., Benham, E.C., Soil Survey Staff (2012). Field Book for Describing and Sampling Soils, version 3.0. USDA-NRCS National Soil Survey Center, Lincoln, NE. p. 2-36..2-38 (texture classes, codes, rock-fragment modifiers) and p. 2-45 'Comparison of Particle Size Classes in Different Systems' (read as page image, PDF page 89). Copy downloaded by the soil-horizon helper from a mirror (see vocab/soil_horizon/VERIFICATION.md). (mirror; see vocab/soil_horizon/VERIFICATION.md)
- **FM5472** (opened): US Army (2001). FM 5-472 Materials Testing, Appendix B: Unified Soil Classification System. https://www.globalsecurity.org/military/library/policy/army/fm/5-472/apb.pdf
- **FS2010** (opened): French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206. https://doi.org/10.1016/j.earscirev.2010.04.002
- **GOST25100_2020** (opened): ГОСТ 25100-2020 Грунты. Классификация [GOST 25100-2020 Soils. Classification]. Interstate standard, in force 2021-01-01. Tables 3, Б.7, Б.13, Б.14, Б.19, Б.25-Б.27, А.1; Appendix Е (correspondence with ISO 14688-2:2017 and ASTM D2487-17). https://www.pf-stis.com/documents/gost-25100-2020.pdf
- **GOST25100_95** (opened): ГОСТ 25100-95 Грунты. Классификация [GOST 25100-95 Soils. Classification] (superseded). Table 3 (ice types) and Table Б.32 (cryogenic textures by soil type). Electronic text (Kodeks) read at vashdom.ru. https://www.vashdom.ru/gost/25100-95/
- **GOSTR58325** (opened): ГОСТ Р 58325-2018 Грунты. Полевое описание [GOST R 58325-2018 Soils. Field description]. Росстандарт, приказ 18.12.2018 N 1124-ст. Приложение Г (Tables Г.1, Г.2), section 7.1. https://files.stroyinf.ru/Data2/1/4293732/4293732782.pdf
- **HAR1988** (opened): Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, Technical Memorandum 142. https://doi.org/10.4224/20386561
- **IRYP2** (opened): Strauss, J. et al. (2022). Database of Ice-Rich Yedoma Permafrost Version 2 (IRYP v2). PANGAEA (file-based: shapefiles, GDB, photos). https://doi.org/10.1594/PANGAEA.940078
- **MF1994** (NOT OPENED - via:FS2010): Murton, J.B., French, H.M. (1994). Cryostructures in permafrost, Tuktoyaktuk coastlands, western arctic Canada. Canadian Journal of Earth Sciences 31, 737-747. NOT OPENED (paywall); classification read from its reproduction in FS2010 Fig. 5, Table 2 and Table 4. https://doi.org/10.1139/e94-067
- **PJ1963** (opened): Pihlainen, J.A., Johnston, G.H. (1963; memorandum dated 1962-10-26). Guide to a field description of permafrost for engineering purposes. National Research Council of Canada, Associate Committee on Soil and Snow Mechanics, Technical Memorandum 79 (DBR-TM-79). https://doi.org/10.4224/40003252
- **SHUR2010** (opened): Shur, Y., Kanevskiy, M., Dillon, M., Stephani, E., O'Donnell, J. (2010). Geotechnical investigations for the Dalton Highway Innovation Project as a case study of the ice-rich syngenetic permafrost. Alaska DOT&PF Report FHWA-AK-RD-10-06, 112 pp. https://dot.alaska.gov/stwddes/research/assets/pdf/fhwa_ak_rd_10_06.pdf
- **SJ1998** (opened): Shur, Y.L., Jorgenson, M.T. (1998). Cryostructure development on the floodplain of the Colville River Delta, northern Alaska. Permafrost, 7th International Conference, Proceedings, Yellowknife, Collection Nordicana 55, 993-999. https://www.arlis.org/docs/vol1/ICOP/40770716/CD-ROM/Proceedings/PDF001189/150193.pdf
- **STE2010** (opened): Stephani, E., Fortier, D., Shur, Y. (2010). Applications of cryofacies approach to frozen ground engineering - case study of a road test site along the Alaska Highway (Beaver Creek, Yukon, Canada). GEO2010, 63rd Canadian Geotechnical Conference & 6th Canadian Permafrost Conference, Calgary, 476-483. https://members.cgs.ca/documents/conference2010/GEO2010/pdfs/GEO2010_062.pdf
- **STR2014** (opened): Strauss, J., Schirrmeister, L., Wetterich, S., Kunitsky, V.V. (2014). Yedoma - loess or not loess - that's the question. 4th European Conference on Permafrost, Evora, 18-21 June 2014 (talk abstract). hdl:10013/epic.43698. https://epic.awi.de/id/eprint/35773/
- **VTY1974** (opened): Втюрина Е.А. (1974). Криогенное строение пород сезоннопротаивающего слоя [Vtyurina, E.A. Cryogenic structure of the seasonally thawing layer]. Москва: Наука. OCR text of a scan; quoted for attested Russian terms and for its account of Katasonov (1954). https://geocryology.com/wp-content/uploads/2026/02/
- **WENT_HAW** (opened): University of Hawai'i, Exploring Our Fluid Earth, Table 5.5 'The Wentworth scale' (teaching sheet; contains typographic errors, used only for class names; boundaries taken as the powers of two that define the scale). https://manoa.hawaii.edu/exploringourfluidearth/sites/default/files/M1U5-Table5.5.%20The%20Wentworth%20scale.pdf
