# Cryostructure (V2)

**Reference:** Andersen, Kanevskiy, Ping, Jorgenson, Rooney, Shur, Jastrow, Matamala & Jelinski (2026), SSSAJ 90:e70182
(AND2026) - Figure 1, Tables 1, 5 and 6 were read as page images. It consolidates Kanevskiy et al. (2011, 2013),
Shur & Jorgenson (1998), Shur et al. (2004), Murton & French (1994) and French & Shur (2010) and is co-authored by
Shur, Kanevskiy and Jorgenson, so it is used as the Shur-school reference. Kanevskiy et al. 2011/2013 themselves were
not opened (paywall); their micro-cryostructure series is also documented in Shur, Kanevskiy et al. (2010) AKDOT
report Fig. 3.3 (opened).

`code` is our stable identifier (prefix CS_ avoids the clashes LEN/MA between cryostructure and cryogenic soil
structure, and VN between 'vein' and size class 'very thin'). `published_code` is the AND2026 Table 6 code; composite
layered/lenticular codes (e.g. NWLAY, PWLEN) follow the Table 6 subtype rule. Category-level codes (CS_NS, CS_SEG,
CS_MICRO, CS_IM) and CS_RT exist so that coarse descriptions ('reticulate', 'no visible ice') can be stored without
inventing detail. A complete description follows AND2026 section 5.4: cryostructure grade + thickness class + type;
cryogenic soil structure grade + size + type; visible ice %.

## Cryostructure types (cryostructure.csv)

| code | AND2026 code | label | category / group | definition | visible ice | size rule | ASTM | source (location) | notes |
|---|---|---|---|---|---|---|---|---|---|
| CS_NS |  | non-segregated ice (pore ice), unspecified | non-segregated / category | In-situ ice formation in soil pores, lacking true segregated ice regardless of visibility. |  |  | N group | AND2026 (Table 1 'Non-segregated ice') | Use when a record says 'no visible ice'/'massive' without saying visible vs non-visible pore ice. |
| CS_SEG |  | visible segregated ice, unspecified | visible segregated ice / category | Visible ice formed by water movement toward the freezing front, segregating soil and distinct ice lenses; <50 % visible ice. | 1-50 % |  | V group | AND2026 (Table 1 'Visible segregated ice') |  |
| CS_MICRO |  | micro-cryostructure, unspecified | micro (visible segregated ice) / category | Visible segregation ice with lenses (and spacing) <1 mm thick. | 1-50 % | <1 mm (AND2026); <=0.5 mm (SHUR2010) | Vs | AND2026 (Table 1 'Micro'; KAN2022 p. 4) |  |
| CS_IM |  | ice matrix, unspecified | ice matrix / category | Ice-dominated horizon, >50 % visible ice by volume. | >50 % |  | Ice group | AND2026 (Table 1 'Ice matrices'; Fig. 1) |  |
| CS_ST | ST | structureless | non-segregated / pore ice | Visible pore ice in mineral soil; no ice lenses (in-situ freezing of pore water). | grade 0; visible ice estimated as observed |  | Nbe | AND2026 (Table 1; Table 6; section 2.1; Fig. 1 ('for visible mineral pore ice')) | CONFLICT: Murton & French 1994 (FS2010 Table 2) and SHUR2010 Fig. 2.2 use 'structureless' for ice NOT visible ('porous (structureless)'); AND2026 reserves 'structureless' for VISIBLE pore ice and 'porous' for non-visible. See crosswalks. |
| CS_PS | PS | porous | non-segregated / pore ice | Non-visible pore ice in mineral or highly decomposed (Oa) organic soil; includes dry permafrost and fine-textured ice-cemented saturated soil. | grade 0; non-segregated ice may still hold excess ice (up to ~25 % reported, AND2026 section 5.3) |  | Nbn/Nf | AND2026 (Table 1; Table 6; section 2.1; Fig. 1) |  |
| CS_OMX | OMX | organic matrix | non-segregated / pore ice | Visible, irregular, sponge-like pore ice in fibric/hemic organic material (Oi, Oe horizons). | grade 0 |  | Nbe/Vu/Vr/Vx | AND2026 (Table 1; Table 6; section 2.1) | Sapric material tends to show porous/structureless instead (AND2026 2.1). ASTM 'Vu' appears only in AND2026 Table 1; its definition was not found in AKDOT2007 Fig. 6-1 (UNVERIFIED). |
| CS_LAY | LAY | layered | visible segregated ice / layered | Continuous horizontal or inclined ice lenses separated by soil layers (porous cryostructure); repeating pattern; no thickness or spacing requirement. | 1-50 % (visible segregated ice group) | thickness class from Table 5 (VN..VK) | Vs | AND2026 (Table 1; Table 6; section 2.2.1; Fig. 1) | Subtypes: parallel/non-parallel x planar/wavy/curved -> CS_LAY_<P\|N><P\|W\|C>. |
| CS_LEN | LEN | lenticular | visible segregated ice / lenticular | Horizontal ice lenses with tapered ends, not continuous across the observation area. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 1; Table 6; section 2.2.2; Fig. 1) | Shares its name (and code LEN) with lenticular cryogenic SOIL structure (AND2026 Table 4) -> our codes CS_LEN vs CSS_LEN. |
| CS_RT |  | reticulate (unspecified) | visible segregated ice / reticulate | Ice-rich matrix (<50 % visible ice) with a network of vertical, subvertical and horizontal ice lenses (net-type structure). | <50 % |  | Vr | AND2026 (Table 1 'Reticulate'; Fig. 1 group 'RETICULATE') | Group-level code for records that do not say regular/irregular/chaotic; no Table 6 code exists for the group. |
| CS_RRT | RRT | regular reticulate | visible segregated ice / reticulate | Net of horizontal and vertical ice lenses/veins meeting at ~90 degrees around soil blocks (<50 % visible ice). | <50 % |  | Vr | AND2026 (Table 1; Table 6; section 2.2.3; Fig. 1) |  |
| CS_IRT | IRT | irregular reticulate | visible segregated ice / reticulate | Reticulate net with a definite pattern but without right-angle intersections. | <50 % |  | Vr | AND2026 (Table 1; Table 6; section 2.2.3) | AND2026 lists 'massive-agglomerate' both under reticulate and under suspended (internal inconsistency). |
| CS_RTCH | RT/CH | reticulate-chaotic | visible segregated ice / reticulate | Largely patternless network of vertical, inclined and horizontal ice lenses/veins; relatively thick multi-directional veins. | <50 % |  | Vr | AND2026 (Table 6; section 2.2.3; KAN2022 p. 4 (inward freezing of sediment trapped in thermo-erosional channels; Fortier et al. 2008)) | Diagnostic of refrozen channel fill under thermokarst-cave ice (FS2010 Table 3; KAN2022). |
| CS_DEN |  | dendromorphic (dendritic) | visible segregated ice / reticulate | Vein ice with at least second-order branching from the main (sub)vertical fracture; separate networks not connected. | <50 % |  | Vr | AND2026 (Table 1; Fig. 1; section 2.2.5) | NO CODE in AND2026 Table 6 (Fig. 1 shows it under 'Reticulate', the text under 'Miscellaneous'). Our code is provisional. |
| CS_VN | VN | vein | visible segregated ice / miscellaneous | Solitary vertical or subvertical ice-filled fractures of varying size that lack foliations (may contain non-oriented bubbles). | <50 % |  | Vr | AND2026 (Table 1; Table 6; section 2.2.5) | Code VN collides with size class VN (very thin) of Table 5. |
| CS_CR | CR | crustal | visible segregated ice / miscellaneous | Ice coatings (thickness irrelevant) around or just below coarse fragments (gravel, wood) or strongly defined soil aggregates. | <50 % |  | Vc | AND2026 (Table 1; Table 6; section 2.2.5) |  |
| CS_PRH | PRH | porphyritic | visible segregated ice / miscellaneous | Small, semi-regularly spaced ice inclusions lacking lens-like structure and evidence of a horizontal freezing front; often in organic material. | <50 % | inclusions tend to be 1-5 cm thick (AND2026 text) | Vx/Nbe | AND2026 (Table 1; Table 6; section 2.2.5) |  |
| CS_BOD | BOD | ice bodies | visible segregated ice / miscellaneous | Larger ice inclusions with no repeating pattern, not attributable to other cryostructure or massive-ice types. | <50 % | >5 cm thick, usually not >10 cm | Vx | AND2026 (Table 1; Table 6; section 2.2.5) |  |
| CS_BLT | BLT | ice belt | visible segregated ice / miscellaneous | Isolated horizontal band of ice (may hold suspended soil and bubbles) marking a former or present permafrost-table position; lacks the repeating pattern of layered. | locally >50 % | >=5 mm thick, no maximum | Vs/ice + soil | AND2026 (Table 1; Table 6; section 2.2.5) | INCONSISTENT placement: Table 6 lists BLT among 'Segregation ice'; section 2.2.5 says belts 'are included in the ice matrix category' for description. |
| CS_LATMLEN | LATmLEN | latent micro-lenticular | micro (visible segregated ice) / micro | Poorly expressed (incipient) micro-lenticular cryostructure; lenses often visible only when the core partly melts. | 1-50 % | lenses and spacing <1 mm (AND2026) / usually <=0.5 mm (SHUR2010) | Vs | AND2026 (Table 6; section 2.2.4; SHUR2010 Fig. 3.3) |  |
| CS_MPRH | mPRH | micro-porphyritic | micro (visible segregated ice) / micro | Micro-scale porphyritic ice inclusions; 'porous visible' in SHUR2010. | 1-50 % | <1 mm | Vs | AND2026 (Table 6; Fig. 1; SHUR2010 Fig. 3.3) |  |
| CS_MLEN | mLEN | micro-lenticular | micro (visible segregated ice) / micro | Very small, sub-horizontal (sometimes wavy), short ice lenses practically saturating the soil; typical of syngenetic permafrost/Yedoma. | 1-50 % | <1 mm (AND2026); usually <=0.5 mm (SHUR2010, KAN2022); 'generally less than 0.5 mm' (FS2010) | Vs | AND2026 (Table 1 'Micro'; Table 6; SHUR2010 p. 16-17; FS2010 section 7 item (1); KAN2022 p. 4) | Threshold differs between sources (0.5 vs 1 mm). |
| CS_MLAYLEN | mLAYLEN | micro-layered lenticular | micro (visible segregated ice) / micro | Hybrid of micro-lenticular and micro-layered. | 1-50 % | <1 mm | Vs | AND2026 (Table 6; section 2.2.4; Fig. 5A) |  |
| CS_MLAY | mLAY | micro-layered | micro (visible segregated ice) / micro | Micro-scale layered cryostructure. | 1-50 % | <1 mm | Vs | AND2026 (Table 6) |  |
| CS_MBRDLEN |  | micro-braided lenticular | micro (visible segregated ice) / micro | Intermediate between micro-layered and micro-braided in the SHUR2010 sequence. | 1-50 % | <=0.5 mm | Vs | SHUR2010 (p. 17, Fig. 3.3) | Not retained in AND2026 Table 6; provisional code; map to CS_MBRD when coarsening. |
| CS_MBRD | mBRD | micro-braided | micro (visible segregated ice) / micro | Long, wavy, intercrossing micro ice layers with lens-like thickenings (braided appearance). | 1-50 % | <1 mm | Vs | AND2026 (Table 6; SHUR2010 p. 16) |  |
| CS_MSUS | mSUS | micro-suspended (micro-ataxitic) | micro (visible segregated ice) / micro | Tiny elongated mineral aggregates suspended in micro ice layers. | around and above 50 % (AND2026 5.3) | <1 mm | Vs | AND2026 (Table 6; Fig. 1; SHUR2010 p. 16-17) |  |
| CS_SUS | SUS | suspended (ataxitic) | ice matrix / ice matrix | Ice-dominated matrix with distinct, unconnected soil aggregates held in suspension. | >50 % | no grade | Ice + soil | AND2026 (Table 1; Table 6; section 2.3.1) | SJ1998 sub-classes: medium 50-75 %, dense 75-95 %, very dense 95-99 % ice. |
| CS_MA | MA | massive (ice) | ice matrix / ice matrix | Large bodies of ground ice with minimal soil inclusions; morphological, not genetic (wedge, buried, sheet, intrusive, pool ice...). | >50 % (minimal soil) |  | Ice | AND2026 (Table 1; Table 6; section 2.3.2) | Code MA collides with 'massive' SOIL structure (AND2026 Table 4) and with Russian 'массивная' cryotexture (= pore ice!). Never map 'massive' strings without context. |
| CS_WI | WI | wedge ice | ice matrix / ice matrix | Massive ice formed by repeated thermal-contraction cracking; foliations and vertically oriented bubbles (active) or larger spherical bubbles (inactive). | >50 % |  | Ice | AND2026 (Table 1; Table 6; section 2.3.3) | Genetic code GEN_WEDGE; form FORM_WEDGE. |
| CS_PPLAY | PPLAY | parallel planar layered | visible segregated ice / layered | Layered cryostructure whose ice lenses are parallel (do they intersect: no) and planar. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_PWLAY | PWLAY | parallel wavy layered | visible segregated ice / layered | Layered cryostructure whose ice lenses are parallel (do they intersect: no) and wavy. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_PCLAY | PCLAY | parallel curved layered | visible segregated ice / layered | Layered cryostructure whose ice lenses are parallel (do they intersect: no) and curved. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_NPLAY | NPLAY | non-parallel planar layered | visible segregated ice / layered | Layered cryostructure whose ice lenses are non-parallel (do they intersect: yes) and planar. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_NWLAY | NWLAY | non-parallel wavy layered | visible segregated ice / layered | Layered cryostructure whose ice lenses are non-parallel (do they intersect: yes) and wavy. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_NCLAY | NCLAY | non-parallel curved layered | visible segregated ice / layered | Layered cryostructure whose ice lenses are non-parallel (do they intersect: yes) and curved. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_PPLEN | PPLEN | parallel planar lenticular | visible segregated ice / lenticular | Lenticular cryostructure whose ice lenses are parallel (do they intersect: no) and planar. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_PWLEN | PWLEN | parallel wavy lenticular | visible segregated ice / lenticular | Lenticular cryostructure whose ice lenses are parallel (do they intersect: no) and wavy. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_PCLEN | PCLEN | parallel curved lenticular | visible segregated ice / lenticular | Lenticular cryostructure whose ice lenses are parallel (do they intersect: no) and curved. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_NPLEN | NPLEN | non-parallel planar lenticular | visible segregated ice / lenticular | Lenticular cryostructure whose ice lenses are non-parallel (do they intersect: yes) and planar. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_NWLEN | NWLEN | non-parallel wavy lenticular | visible segregated ice / lenticular | Lenticular cryostructure whose ice lenses are non-parallel (do they intersect: yes) and wavy. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |
| CS_NCLEN | NCLEN | non-parallel curved lenticular | visible segregated ice / lenticular | Lenticular cryostructure whose ice lenses are non-parallel (do they intersect: yes) and curved. | 1-50 % | thickness class from Table 5 | Vs | AND2026 (Table 6 subtypes; section 2.2.1-2.2.2; Fig. 1; FS2010 Fig. 5B (Murton & French 1994 descriptors)) | composite code built per AND2026 Table 6 footnote a ('Subtypes apply to lenticular and layered only') |

## Qualifiers (cryostructure_qualifiers.csv)

| attribute | value | label | rule | source |
|---|---|---|---|---|
| cs_thickness_class | VN | very thin | <1 mm | AND2026 Table 5 (thickness codes for platy and all cryostructures) |
| cs_thickness_class | TN | thin | 1-<2 mm | AND2026 Table 5 |
| cs_thickness_class | M | medium | 2-<5 mm | AND2026 Table 5 |
| cs_thickness_class | TK | thick | 5-<10 mm | AND2026 Table 5 |
| cs_thickness_class | VK | very thick | >=10 mm | AND2026 Table 5 |
| cs_grade | 0 | non-segregated / structureless grade | always 0 for ST, PS, OMX | AND2026 section 5.2 |
| cs_grade | 1 | weak | segregated ice poorly defined | AND2026 section 5.2 (Field Book grades) |
| cs_grade | 2 | moderate |  | AND2026 section 5.2 |
| cs_grade | 3 | strong | segregated ice well defined | AND2026 section 5.2 |
| cs_grade | NA | not graded | ice matrices (>50 % visible ice) receive no grade | AND2026 section 5.2 |
| visible_ice_pct | NUM | visible ice, % by volume (field estimate) | ice matrix >50; visible segregated 1-50 | AND2026 section 5.3 |
| cs_rank | PRIMARY | primary cryostructure |  | AND2026 sections 5.1-5.2 |
| cs_rank | SECONDARY | secondary cryostructure |  | AND2026 sections 5.1-5.2 |
| sj98_size | v | very fine | <0.5 mm | SJ1998 Table 1 |
| sj98_size | f | fine | 0.5-<1 mm | SJ1998 Table 1 |
| sj98_size | m | medium | 1-3 mm | SJ1998 Table 1 |
| sj98_size | c | coarse | 3-5 mm | SJ1998 Table 1 |
| sj98_size | l | large | >5 mm | SJ1998 Table 1 |
| sj98_lenticular_orientation | h | horizontal |  | SJ1998 Table 1 |
| sj98_lenticular_orientation | i | inclined |  | SJ1998 Table 1 |
| sj98_lenticular_orientation | c | crossbedded |  | SJ1998 Table 1 |
| sj98_lenticular_orientation | g | grouped |  | SJ1998 Table 1 |
| sj98_layer_density | s | sparse | <5 % (density of layers) | SJ1998 Table 1 |
| sj98_layer_density | m | medium | 5-25 % | SJ1998 Table 1 |
| sj98_layer_density | d | dense | 25-50 % | SJ1998 Table 1 |
| sj98_shape | p | planar |  | SJ1998 Table 1 |
| sj98_shape | w | wavy |  | SJ1998 Table 1 |
| sj98_shape | c | curved |  | SJ1998 Table 1 |
| sj98_reticulate_type | t | trapezoidal (prismatic) |  | SJ1998 Table 1 |
| sj98_reticulate_type | l | lattice (regular, blocky) |  | SJ1998 Table 1 |
| sj98_reticulate_type | f | foliated (platy) |  | SJ1998 Table 1 |
| sj98_reticulate_width | fine | fine | <5 mm width of inclusions | SJ1998 Table 1 |
| sj98_reticulate_width | medium | medium | 5-10 mm | SJ1998 Table 1 |
| sj98_reticulate_width | coarse | coarse | >10 mm | SJ1998 Table 1 |
| sj98_ataxitic_density | m | medium | 50-75 % ice | SJ1998 Table 1 |
| sj98_ataxitic_density | d | dense | 75-95 % ice | SJ1998 Table 1 |
| sj98_ataxitic_density | v | very dense | 95-99 % ice | SJ1998 Table 1 |
| sj98_ataxitic_aggregate | r | round |  | SJ1998 Table 1 |
| sj98_ataxitic_aggregate | a | angular |  | SJ1998 Table 1 |
| sj98_ataxitic_aggregate | b | blocky |  | SJ1998 Table 1 |
| sj98_crustal | c | entire |  | SJ1998 Table 1 |
| sj98_crustal | p | partial |  | SJ1998 Table 1 |
| sj98_pore_visibility | n | nonvisible |  | SJ1998 Table 1 (Pore, Organic-matrix) |
| sj98_pore_visibility | v | visible |  | SJ1998 Table 1 |
| sj98_vein_orientation | v | vertical or inclined |  | SJ1998 Table 1 |
| sj98_vein_orientation | i | irregularly oriented |  | SJ1998 Table 1 |
| sj98_solid_ice | c | clear | >10 cm thick solid ice | SJ1998 Table 1 |
| sj98_solid_ice | o | opaque |  | SJ1998 Table 1 |
| sj98_solid_ice | d | dirty | <1 % soil particles | SJ1998 Table 1 |
| sj98_solid_ice | p | porous |  | SJ1998 Table 1 |
| sj98_solid_ice | r | columnar |  | SJ1998 Table 1 |
| sj98_solid_ice | h | sheet, horizontally stratified |  | SJ1998 Table 1 |
| sj98_solid_ice | w | wedge, vertically stratified |  | SJ1998 Table 1 |
| ru_distribution | UNIFORM_LAYERED | равномерно-слоистые (uniformly layered) | distribution of ice inclusions with depth | GOSTR58325 Table Г.1 |
| ru_distribution | NONUNIFORM_LAYERED | неравномерно-слоистые (non-uniformly layered) |  | GOSTR58325 Table Г.1 |
| ru_distribution | UNIFORM_NET | равномерно-сетчатые (uniformly reticulate) |  | GOSTR58325 Table Г.1 |
| ru_distribution | NONUNIFORM_NET | неравномерно-сетчатые (non-uniformly reticulate) |  | GOSTR58325 Table Г.1 |
| ru_distribution | ORIENTED_RANDOM | ориентированное беспорядочное (oriented random) |  | GOSTR58325 Table Г.1 |
| ru_orientation | HORIZONTAL | горизонтальное (horizontal) |  | GOSTR58325 Table Г.1 |
| ru_orientation | VERTICAL | вертикальное (vertical) |  | GOSTR58325 Table Г.1 |
| ru_schlieren_thickness_mm | NUM | толщина шлиров (schlieren thickness), mm | with spacing and number of generations | GOSTR58325 7.1.4 |

## Cryogenic soil structure (cryogenic_soil_structure.csv)

| code | AND2026 code | label | grade |
|---|---|---|---|
| CSS_GR | GR | granular | 1-3 |
| CSS_ABK | ABK | angular blocky | 1-3 |
| CSS_SBK | SBK | subangular blocky | 1-3 |
| CSS_LEN | LEN | lenticular | 1-3 |
| CSS_PL | PL | platy | 1-3 |
| CSS_MA | MA | massive (structureless soil) | 0 |
| CSS_SGR | SGR | single grain | 0 |

Size classes (AND2026 Table 5): VF very fine (very thin): granular/platy <1 mm, blocky/lenticular <5 mm; F fine (thin): granular/platy 1-<2 mm, blocky/lenticular 5-<10 mm; M medium: granular/platy 2-<5 mm, blocky/lenticular 10-<20 mm; CO coarse (thick): granular/platy 5-<10 mm, blocky/lenticular 20-<50 mm; VC very coarse (very thick): granular/platy >=10 mm, blocky/lenticular >=50 mm

## Where the Shur-school sources disagree

1. **structureless vs porous.** Murton & French (1994, as reproduced in FS2010 Table 2) and Shur, Kanevskiy et al.
   (2010, Fig. 2.2 'porous (structureless)') use *structureless* for frozen sediment with NO visible ice.
   AND2026 assigns *structureless* to VISIBLE pore ice in mineral soil and *porous* to non-visible pore ice, while
   citing Murton & French (1994) for the visible definition. Legacy 'structureless' values cannot be mapped to ST or
   PS without the visibility statement -> CS_NS.
2. **micro threshold.** <=0.5 mm (FS2010 section 7; SHUR2010 p. 16; KAN2022 p. 4) vs <1 mm (AND2026 Table 1;
   STE2010 Fig. 3).
3. **size classes.** SJ1998 thickness classes (very fine <0.5, fine 0.5-<1, medium 1-3, coarse 3-5, large >5 mm)
   differ from AND2026 Table 5 (VN <1, TN 1-<2, M 2-<5, TK 5-<10, VK >=10 mm).
4. **ice belts.** Layered in older usage (SJ1998, STE2010 'layered/belt-like'); a separate type in AND2026, listed
   under 'segregation ice' in Table 6 but described as part of the ice-matrix category in section 2.2.5.
5. **dendromorphic** has no Table 6 code; it is drawn under 'Reticulate' in Fig. 1 and described under
   'Miscellaneous' in section 2.2.5.
6. **massive-agglomerate** is listed as a related term of both reticulate and suspended in AND2026 Table 1.
7. **micro-braided lenticular** (SHUR2010 sequence) was dropped from AND2026 Table 6.
8. **'massive'** means pore ice (no visible schlieren) in Russian usage and in the older Russian-derived North
   American usage (Bray et al. 2006 via AND2026), but massive ICE in AND2026 (code MA) - and 'massive' soil structure.

## Sources

- **AKDOT2007** (opened): Alaska Department of Transportation and Public Facilities (2007). Alaska Geotechnical Procedures Manual; incl. Alaska Field Guide for Soil Classification (effective 1 Oct 2003), section 6.2 'Frozen Soil' and Figure 6-1 'Description and Classification of Frozen Soils (after ASTM D4083)' (PDF page 83). https://dot.alaska.gov/stwddes/desmaterials/assets/pdf/geo_man/geotechmanual_all_07.pdf
- **AND2026** (opened): Andersen, M.L., Kanevskiy, M., Ping, C.-L., Jorgenson, M.T., Rooney, E.C., Shur, Y., Jastrow, J.D., Matamala, R., Jelinski, N.A. (2026). Toward a standardization of cryostructure and cryogenic soil structure terminology for the field description of permafrost-affected soils. Soil Science Society of America Journal 90, e70182. https://doi.org/10.1002/saj2.70182
- **FS2010** (opened): French, H., Shur, Y. (2010). The principles of cryostratigraphy. Earth-Science Reviews 101(3-4), 190-206. https://doi.org/10.1016/j.earscirev.2010.04.002
- **GOSTR58325** (opened): ГОСТ Р 58325-2018 Грунты. Полевое описание [GOST R 58325-2018 Soils. Field description]. Росстандарт, приказ 18.12.2018 N 1124-ст. Приложение Г (Tables Г.1, Г.2), section 7.1. https://files.stroyinf.ru/Data2/1/4293732/4293732782.pdf
- **HAR1988** (opened): Harris, S.A., French, H.M., Heginbottom, J.A., Johnston, G.H., Ladanyi, B., Sego, D.C., van Everdingen, R.O. (1988). Glossary of permafrost and related ground-ice terms. National Research Council of Canada, Associate Committee on Geotechnical Research, Technical Memorandum 142. https://doi.org/10.4224/20386561
- **KAN2011** (NOT OPENED - via:AND2026): Kanevskiy, M., Shur, Y., Fortier, D., Jorgenson, M.T., Stephani, E. (2011). Cryostratigraphy of late Pleistocene syngenetic permafrost (yedoma) in northern Alaska, Itkillik River exposure. Quaternary Research 75, 584-596. NOT OPENED (paywall); micro-cryostructure definitions taken from AND2026 Table 1/Fig. 1 and SHUR2010 Fig. 3.3. https://doi.org/10.1016/j.yqres.2010.12.003
- **KAN2013** (NOT OPENED - via:AND2026): Kanevskiy, M., Shur, Y., Jorgenson, M.T., Ping, C.-L., Michaelson, G.J., Fortier, D., Stephani, E., Dillon, M., Tumskoy, V. (2013). Ground ice in the upper permafrost of the Beaufort Sea coast of Alaska. Cold Regions Science and Technology 85, 56-70. NOT OPENED (paywall). https://doi.org/10.1016/j.coldregions.2012.08.002
- **KAN2022** (opened): Kanevskiy, M., Shur, Y., Bigelow, N.H., Bjella, K.L., Douglas, T.A., Fortier, D., Jones, B.M., Jorgenson, M.T. (2022). Yedoma cryostratigraphy of recently excavated sections of the CRREL Permafrost Tunnel near Fairbanks, Alaska. Frontiers in Earth Science 9, 758800. https://doi.org/10.3389/feart.2021.758800
- **MF1994** (NOT OPENED - via:FS2010): Murton, J.B., French, H.M. (1994). Cryostructures in permafrost, Tuktoyaktuk coastlands, western arctic Canada. Canadian Journal of Earth Sciences 31, 737-747. NOT OPENED (paywall); classification read from its reproduction in FS2010 Fig. 5, Table 2 and Table 4. https://doi.org/10.1139/e94-067
- **SHUR2010** (opened): Shur, Y., Kanevskiy, M., Dillon, M., Stephani, E., O'Donnell, J. (2010). Geotechnical investigations for the Dalton Highway Innovation Project as a case study of the ice-rich syngenetic permafrost. Alaska DOT&PF Report FHWA-AK-RD-10-06, 112 pp. https://dot.alaska.gov/stwddes/research/assets/pdf/fhwa_ak_rd_10_06.pdf
- **SJ1998** (opened): Shur, Y.L., Jorgenson, M.T. (1998). Cryostructure development on the floodplain of the Colville River Delta, northern Alaska. Permafrost, 7th International Conference, Proceedings, Yellowknife, Collection Nordicana 55, 993-999. https://www.arlis.org/docs/vol1/ICOP/40770716/CD-ROM/Proceedings/PDF001189/150193.pdf
- **STE2010** (opened): Stephani, E., Fortier, D., Shur, Y. (2010). Applications of cryofacies approach to frozen ground engineering - case study of a road test site along the Alaska Highway (Beaver Creek, Yukon, Canada). GEO2010, 63rd Canadian Geotechnical Conference & 6th Canadian Permafrost Conference, Calgary, 476-483. https://members.cgs.ca/documents/conference2010/GEO2010/pdfs/GEO2010_062.pdf
- **VTY1974** (opened): Втюрина Е.А. (1974). Криогенное строение пород сезоннопротаивающего слоя [Vtyurina, E.A. Cryogenic structure of the seasonally thawing layer]. Москва: Наука. OCR text of a scan; quoted for attested Russian terms and for its account of Katasonov (1954). https://geocryology.com/wp-content/uploads/2026/02/
