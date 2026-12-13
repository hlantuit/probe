"""Crosswalks from other schemes TO the Shur-school vocabularies (never the other way round).

relation (always read as: the SOURCE term is ... the target):
  exact         same concept and same limits
  broader       source term covers the target and more (target is a special case of the source)
  narrower      source term is a special case of the target
  lossy         overlapping but neither contains the other, or limits differ; information is lost
  no-equivalent no target exists in the Shur-school vocabularies (target left empty or 'closest' given in notes)
Several targets are separated by '|'. 'ref' = source key (build/data_sources.py) + location actually read.
Russian entries give Cyrillic, transliteration (generated, scientific simplified BGN-style) and English gloss.
"""

# ----------------------------------------------------------------------------------------------------------------
# X1 Russian tradition: cryotextures (криогенные текстуры) -> V2 cryostructure
# (cyr, english_gloss, target, relation, ref, notes)
RU_CRYOTEXTURE = [
    ("массивная", "massive (no visible schlieren; ice cement only)", "CS_NS", "broader",
     "GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; HAR1988 p. 24 (Soviet 'massive')",
     "Covers visible (CS_ST) and non-visible (CS_PS) pore ice. NEVER map to CS_MA (massive ICE): opposite meaning."),
    ("массивно-поровая", "massive-porous", "CS_PS", "exact", "HAR1988 p. 24; AND2026 Table 1 ('massive-porous ... frozen sands not completely saturated')", ""),
    ("линзовидная", "lens-like / lenticular", "CS_LEN", "exact", "GOSTR58325 Table Г.1; AND2026 Table 1 ('lens-type', Kudriavtsev 1978)", ""),
    ("слоистая", "layered", "CS_LAY", "exact", "GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; HAR1988 p. 24", "Russian usage also covers ice belts (AND2026 2.2.1)."),
    ("волнистая", "wavy (layered)", "CS_LAY", "narrower", "GOSTR58325 Table Г.1 ('Слоистая, волнистая')", "Subtype W of AND2026 Table 6; parallelism unknown."),
    ("сетчатая", "reticulate (net-like)", "CS_RT", "exact", "GOSTR58325 Table Г.1; GOST25100_95 Table Б.32", "GOST R groups it with 'uniformly reticulate'."),
    ("ячеистая", "cellular (reticulate)", "CS_RT", "exact", "GOSTR58325 Table Г.1 ('Ячеистая, сетчатая')", ""),
    ("сложно сетчатая", "complex reticulate", "CS_IRT", "lossy", "GOSTR58325 Table Г.1 (non-uniformly reticulate)", "May also be CS_RTCH."),
    ("решетчатая", "lattice (lattice type)", "CS_RRT", "lossy", "HAR1988 p. 24 (English 'lattice type' only; Cyrillic form not seen in an opened source)", "Cyrillic UNVERIFIED."),
    ("корковая", "crustal / crust-like", "CS_CR", "exact", "GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; AND2026 Table 1 ('crust-like')", ""),
    ("порфировая", "porphyritic", "CS_PRH", "exact", "GOSTR58325 Table Г.1 ('Порфировая, пятнистая')", ""),
    ("порфировидная", "porphyritic (porphyry-like)", "CS_PRH", "exact", "GOST25100_95 Table Б.32", ""),
    ("пятнистая", "spotted", "CS_PRH", "lossy", "GOSTR58325 Table Г.1", ""),
    ("базальная", "basal (coarse clasts/aggregates floating in ice)", "CS_SUS", "narrower",
     "GOSTR58325 Table Г.1 (coarse-clastic soils); GOST25100_95 Table Б.32; AND2026 Table 1 ('basal ... coarse inclusions in an ice matrix')", "FS2010 section 5 also uses 'basal' for brecciated rock cryotexture."),
    ("базально-слоистая", "basal-layered", "CS_SUS|CS_LAY", "lossy", "HAR1988 p. 24 (English only)", "Cyrillic UNVERIFIED."),
    ("атакситовая", "ataxitic", "CS_SUS", "exact", "GOSTR58325 Table Г.1; GOST25100_95 Table Б.32; FS2010 Table 2; AND2026 2.3.1", ""),
    ("массивно-агрегатная", "massive-agglomerate", "CS_SUS", "lossy", "HAR1988 p. 24 (English only); AND2026 Table 1 lists it under both reticulate and suspended", "Cyrillic UNVERIFIED (reconstructed from the English)."),
    ("сетчато-блоковая", "lattice-block type", "CS_IRT", "lossy", "HAR1988 p. 24 (English only); AND2026 Table 1 ('reticulate-blocky ... similar to irregular reticulate')", "Cyrillic UNVERIFIED."),
    ("шлировая", "schlieren (segregated-ice) texture", "CS_SEG", "exact", "VTY1974 (e.g. 'шлировая', 12 occurrences counted in OCR text)", ""),
    ("микрошлировая", "micro-schlieren", "CS_MICRO", "lossy", "VTY1974 (11 occurrences; one description gives schlieren 'до 1 мм')", "Size limit not defined in the opened text."),
    ("тонкошлировая", "thin-schlieren", "CS_SEG", "narrower", "VTY1974 (10 occurrences)", "thickness class VN/TN implied, not defined"),
    ("среднешлировая", "medium-schlieren", "CS_SEG", "narrower", "VTY1974", ""),
    ("толстошлировая", "thick-schlieren", "CS_SEG", "narrower", "VTY1974 ('толстошлировой слоистой криотекстуры')", ""),
    ("неполношлировая", "incomplete schlieren (transitional to massive)", "CS_LATMLEN", "lossy", "VTY1974 ('группа криотекстур, переходных от шлировых к массивным')", "No exact Shur equivalent."),
    ("ложношлировая", "false (pseudo-) schlieren, in peat", "CS_OMX", "lossy", "VTY1974 (peat: 'ложных шлиров')", ""),
    ("частослоистая", "densely layered", "CS_LAY", "narrower", "VTY1974", "SJ1998 layer density 'dense' (25-50 %)."),
    ("неполнослоистая", "incompletely layered", "CS_LEN", "lossy", "VTY1974", ""),
    ("сетчато-слоистая", "reticulate-layered", "CS_RT|CS_LAY", "lossy", "VTY1974 (legend item 8 of a figure)", ""),
    ("микросетчатая", "micro-reticulate", "", "no-equivalent", "VTY1974", "AND2026 has no micro-reticulate type; closest CS_MICRO."),
    ("неполносетчатая", "incomplete reticulate", "CS_RT", "lossy", "VTY1974; SJ1998 p. 995 ('incomplete reticulate structure'); SHUR2010 Fig. 5.18 caption ('reticulate incomplete')", ""),
    ("гнездовая", "nest-like (ice in pockets)", "CS_PRH|CS_BOD", "lossy", "VTY1974 ('массивная с отдельными гнездами льда')", ""),
    ("поясковая", "belt-like", "CS_BLT", "exact", "VTY1974 p. 66 (Katasonov 1954 'прослойки-пояски'); SHUR2010 p. 17 ('belts')", ""),
    ("скрытопоясковая", "latent-belt", "CS_SUS", "lossy", "VTY1974 (Katasonova's name for ataxitic texture of the lower seasonally thawed layer)", ""),
    ("цементная", "cement (ice-cement) texture", "CS_NS", "exact", "VTY1974 ('цементного льдообразования'); GOST25100_2020 3.10 ('лед-цемент')", ""),
    # rock cryotextures (no Shur-school equivalent: AND2026 is for soils; FS2010 section 5 only describes them)
    ("трещинная", "fissure", "", "no-equivalent", "GOSTR58325 Table Г.2; GOST25100_95 Table Б.32", "closest CS_VN; bedrock gap in Shur scheme"),
    ("трещинная расширенная", "widened fissure", "", "no-equivalent", "GOSTR58325 Table Г.2", "cf. FS2010 Fig. 4D 'frost-widened joint'"),
    ("трещинно-жильная", "fissure-vein", "", "no-equivalent", "GOSTR58325 Table Г.2", ""),
    ("пластово-трещинная", "bedding-fissure", "", "no-equivalent", "GOSTR58325 Table Г.2", ""),
    ("пластовая", "bedding (sheet) texture of rock", "", "no-equivalent", "GOST25100_95 Table Б.32", "not 'пластовый лед' (tabular massive ice)"),
    ("полостная", "cavity texture of rock", "", "no-equivalent", "GOST25100_95 Table Б.32", ""),
]

# X1b Russian ground-ice genetic types -> V1a (cyr, english, target, relation, ref, notes)
RU_ICE_TYPES = [
    ("конституционный лед", "constitutional (intra-ground) ice", "GEN_PORE|GEN_SEG|GEN_INTR", "broader", "GOST25100_95 Table 3; GOST25100_2020 Table 3 ('Льды конституционные (грунтовые)')", "GOST 2020 also lists glacier, infiltration and wedge ice as its subtypes."),
    ("сегрегационный лед", "segregation ice", "GEN_SEG", "exact", "GOST25100_2020 Table 3; GOST25100_95 Table 3", ""),
    ("инъекционный лед", "injection ice", "GEN_INTR", "exact", "GOST25100_2020 Table 3; HAR1988 p. 46 (injection = intrusive, not recommended)", ""),
    ("ледниковый лед", "glacier ice", "GEN_BUR_GLAC", "lossy", "GOST25100_2020 Table 3 (as a subtype of constitutional ice); GOST25100_95 Table 3", "GOST 2020 groups it under constitutional ice; HAR1988/COU2019 treat it as buried surface ice."),
    ("погребенный лед", "buried ice", "GEN_BUR", "exact", "GOST25100_95 Table 3 (type 'Погребенные')", ""),
    ("наледный лед", "icing (aufeis, naled) ice", "GEN_BUR_ICING", "exact", "GOST25100_95 Table 3", "if buried; modern icing = MAT_WATER_REF"),
    ("речной лед", "river ice", "GEN_BUR_RIVER", "exact", "GOST25100_95 Table 3", "if buried"),
    ("озерный лед", "lake ice", "GEN_BUR_LAKE", "exact", "GOST25100_95 Table 3", "if buried"),
    ("морской лед", "sea ice", "GEN_BUR_SEA", "exact", "GOST25100_95 Table 3", "if buried"),
    ("донный лед", "bottom (anchor) ice", "GEN_BUR", "narrower", "GOST25100_95 Table 3", "no specific Shur/NRC code"),
    ("инфильтрационный (снежный) лед", "infiltration (snow) ice", "GEN_BUR_SNOW", "lossy", "GOST25100_95 Table 3; GOST25100_2020 Table 3 ('инфильтрационные')", ""),
    ("жильный лед", "vein ice", "GEN_VEIN", "exact", "GOST25100_95 Table 3; GOST25100_2020 Table 3", ""),
    ("повторно-жильный лед", "repeated-vein ice (ice wedge)", "GEN_WEDGE", "exact", "GOST25100_2020 Table 3; GOST25100_95 Table 3 ('повторножильные')", ""),
    ("пещерный лед", "cave ice", "GEN_TKCAVE", "lossy", "GOST25100_95 Table 3 (type 'Пещерно-жильные')", "HAR1988 'ice, cave' (p. 44) is ice in caves of temperate areas; thermokarst-cave ice is narrower."),
    ("пластовый лед", "tabular (massive) ice", "GEN_UNDET", "no-equivalent", "STE2010 p. 477 (massive tabular ice >=30 cm, after Vtyurin 1975); FORM_TABULAR", "A form, not a genesis: map form to FORM_TABULAR."),
    ("ледогрунт", "ice soil (ice with soil, iciness >0.8)", "FORM_ICE_SOIL", "exact", "GOST25100_2020 Tables Б.26-Б.27", "maps to the FORM vocabulary"),
    ("лед-цемент", "ice cement", "GEN_PORE", "exact", "GOST25100_2020 3.10; HAR1988 p. 48 (synonym of pore ice)", ""),
]

# X1c Russian iciness classes (GOST 25100-2020 Tables Б.25-Б.27). No Shur-school class exists: Shur reports
# measured contents (GMC/VMC/EIC). Kept as an ice-content CLASS vocabulary with numeric limits.
RU_ICINESS = [
    # soil_group, class_cyr, english, basis, lower_excl, upper_incl
    ("rock", "слабольдистый", "slightly icy", "i_i", None, 0.01), ("rock", "льдистый", "icy", "i_i", 0.01, 0.05), ("rock", "сильнольдистый", "very icy", "i_i", 0.05, None),
    ("clayey", "нельдистый", "non-icy", "i_i", None, 0.03), ("clayey", "слабольдистый", "slightly icy", "i_i", 0.03, 0.20), ("clayey", "льдистый", "icy", "i_i", 0.20, 0.40),
    ("clayey", "сильнольдистый", "very icy", "i_i", 0.40, 0.80), ("clayey", "ледогрунт", "ice soil", "i_i", 0.80, None),
    ("clayey", "нельдистый", "non-icy", "i_tot", None, 0.20), ("clayey", "слабольдистый", "slightly icy", "i_tot", 0.20, 0.35), ("clayey", "льдистый", "icy", "i_tot", 0.35, 0.50),
    ("clayey", "сильнольдистый", "very icy", "i_tot", 0.50, 0.85), ("clayey", "ледогрунт", "ice soil", "i_tot", 0.85, None),
    ("sand", "нельдистый", "non-icy", "i_tot", None, 0.20), ("sand", "слабольдистый", "slightly icy", "i_tot", 0.20, 0.40), ("sand", "льдистый", "icy", "i_tot", 0.40, 0.60),
    ("sand", "сильнольдистый", "very icy", "i_tot", 0.60, 0.80), ("sand", "ледогрунт", "ice soil", "i_tot", 0.80, None),
]

# ----------------------------------------------------------------------------------------------------------------
# X2 Murton & French (1994) via FS2010 Fig. 5 / Table 2 / Table 4  (code, name, target, relation, notes)
MF1994_CRYOSTRUCTURE = [
    ("Sl", "structureless", "CS_NS", "broader",
     "FS2010 Table 2: 'ice is not visible ... lacks a cryostructure (termed massive in the Russian literature)'; Fig. 5A: pore ice in sand/gravel. AND2026 cites M&F for 'structureless = VISIBLE pore ice' - contradiction; see REPORT."),
    ("Le", "lenticular", "CS_LEN", "exact", "FS2010 Table 2 / Fig. 5; descriptors inclination, thickness, length, shape, relationship"),
    ("La", "layered", "CS_LAY", "broader", "continuous bands of ice, sediment or both; includes what AND2026 separates as ice belts (CS_BLT)"),
    ("R", "regular-reticulate (code as printed in FS2010 Table 2)", "CS_RRT", "exact", "Table 2 prints 'R', Fig. 5A prints 'Rr'"),
    ("Rr", "regular reticulate", "CS_RRT", "exact", "FS2010 Fig. 5A"),
    ("Ri", "irregular reticulate", "CS_IRT", "exact", "FS2010 Fig. 5A; Table 2"),
    ("Cr", "crustal", "CS_CR", "exact", "ice crust or rim around a rock clast and gravel"),
    ("Su", "suspended", "CS_SUS", "exact", "'ataxitic' in the Russian transliterated literature"),
]
MF1994_DESCRIPTORS = [  # layered/lenticular descriptors (FS2010 Fig. 5B) -> AND2026 Table 6 subtype letters
    ("parallel", "P (subtype 1)", "exact"), ("non-parallel", "N (subtype 1)", "exact"),
    ("planar", "P (subtype 2)", "exact"), ("wavy", "W (subtype 2)", "exact"), ("curved", "C (subtype 2)", "exact"),
]
# cryofacies (Table 4): code, name, cryofacies type, VIC lower (excl), VIC upper (incl), cryostructures listed, target, relation
MF1994_CRYOFACIES = [
    ("I", "pure ice", "pure ice", 100, 100, "Le, La", "CS_MA", "lossy"),
    ("SPI", "sand-poor ice", "sediment-poor ice", 75, 100, "Le, La, Su", "CS_IM", "narrower"),
    ("API", "aggregate-poor ice", "sediment-poor ice", 75, 100, "", "CS_IM", "narrower"),
    ("SRI", "sand-rich ice", "sediment-rich ice", 50, 75, "", "CS_IM", "narrower"),
    ("ARI", "aggregate-rich ice", "sediment-rich ice", 50, 75, "Le, La, Su", "CS_SUS", "lossy"),
    ("IRS", "ice-rich sand", "ice-rich sediment", 25, 50, "Sl, Le, La", "CS_SEG", "lossy"),
    ("IRM", "ice-rich mud", "ice-rich sediment", 25, 50, "Le, La, Rr, Ri, Cr", "CS_SEG", "lossy"),
    ("IRD", "ice-rich diamicton", "ice-rich sediment", 25, 50, "", "CS_SEG", "lossy"),
    ("IPM", "ice-poor mud", "ice-poor sediment", None, 25, "Sl; various", "", "no-equivalent"),
    ("IPS", "ice-poor sand", "ice-poor sediment", None, 25, "non-ice sedimentary structures", "", "no-equivalent"),
    ("IPG", "ice-poor gravel", "ice-poor sediment", None, 25, "non-ice sedimentary structures", "", "no-equivalent"),
    ("IPD", "ice-poor diamicton", "ice-poor sediment", None, 25, "non-ice sedimentary structures", "", "no-equivalent"),
    ("IPP", "ice-poor peat", "ice-poor sediment", None, 25, "non-ice sedimentary structures", "", "no-equivalent"),
]

# ----------------------------------------------------------------------------------------------------------------
# X3 Canadian NRC (Pihlainen & Johnston 1963) / ASTM D4083 ice description -> V2 / V1b
# (symbol, description as printed, target, relation, ref, notes)
NRC_ASTM = [
    ("N", "ice not visible (segregated ice not visible by eye)", "CS_NS", "lossy", "PJ1963 Table I A; AKDOT2007 Fig. 6-1",
     "N excludes visible pore ice? No: 'none of the frozen water occupies space in excess of the original voids' as seen by eye; micro-cryostructures are often logged as N (STE2010 p. 481; SHUR2010 p. 17)."),
    ("Nf", "poorly bonded or friable", "CS_PS", "narrower", "PJ1963 Table I A; AKDOT2007 Fig. 6-1; AND2026 Table 1 (PS ~ Nbn/Nf)", ""),
    ("Nb", "well bonded", "CS_NS", "lossy", "PJ1963 Table I A", "subdivided into Nbn / Nbe"),
    ("Nbn", "well bonded, no excess ice", "CS_PS", "narrower", "PJ1963 Table I A; AKDOT2007 Fig. 6-1 ('n'); AND2026 Table 1", ""),
    ("Nbe", "well bonded, excess ice", "CS_ST|CS_OMX|CS_PRH|CS_LATMLEN", "lossy", "PJ1963 Table I A; AKDOT2007 Fig. 6-1 ('e'); AND2026 Table 1 (ST = Nbe; OMX, PRH include Nbe)",
     "Excess ice without visible ice: in Shur-school terms usually non-segregated (ST/OMX) or latent micro-cryostructure."),
    ("V", "visible ice, < 1 inch thick", "CS_SEG", "lossy", "PJ1963 Table I B; AKDOT2007 Fig. 6-1", "1 inch (2.54 cm) thickness limit vs AND2026 <50 % visible-ice limit"),
    ("Vx", "individual ice crystals or inclusions", "CS_PRH|CS_BOD", "lossy", "PJ1963 Table I B; AND2026 Table 1 (PRH Vx/Nbe; BOD Vx; OMX Vx)", ""),
    ("Vc", "ice coatings on particles", "CS_CR", "exact", "PJ1963 Table I B; AND2026 Table 1 (CR = Vc)", ""),
    ("Vr", "random or irregularly oriented ice formations", "CS_RT|CS_VN|CS_DEN", "broader", "PJ1963 Table I B; AND2026 Table 1 (reticulate, vein, dendromorphic = Vr)", ""),
    ("Vs", "stratified or distinctly oriented ice formations", "CS_LAY|CS_LEN|CS_MICRO|CS_BLT", "broader", "PJ1963 Table I B; AND2026 Table 1 (layered, lenticular, micro = Vs; belts Vs/ice+soil)", ""),
    ("Vu", "(uniformly distributed? - definition not read)", "CS_OMX", "lossy", "AND2026 Table 1 only ('Nbe/Vu/Vr/Vx' for organic matrix)", "UNVERIFIED: 'Vu' absent from PJ1963 and from AKDOT2007 Fig. 6-1; presumably added in a later ASTM D4083 revision."),
    ("ICE", "visible ice > 1 inch thick, without soil inclusions", "CS_MA|CS_WI", "lossy", "PJ1963 Table I C; AKDOT2007 Fig. 6-1; AND2026 Table 1 (MA, WI = Ice)", "also FORM_TABULAR / FORM_WEDGE / FORM_MASSIVE_IRREG"),
    ("ICE + soil type", "ice with soil inclusions (> 1 inch)", "CS_SUS", "lossy", "PJ1963 Table I C; AND2026 Table 1 (SUS = Ice + soil)", "also FORM_ICE_SOIL (exact)"),
]
NRC_DESCRIPTORS = [  # ASTM/NRC ice descriptors -> V1d ice_morphology (attribute.value)
    ("hard", "ice_hardness.HARD", "exact"), ("soft", "ice_hardness.SOFT", "exact"),
    ("clear", "ice_clarity.CLEAR", "exact"), ("cloudy", "ice_clarity.OPAQUE", "lossy"), ("porous", "ice_structure_pj.POROUS", "exact"),
    ("candled", "ice_structure_pj.CANDLED", "exact"), ("granular", "ice_structure_pj.GRANULAR", "exact"), ("stratified", "ice_structure_pj.STRATIFIED", "exact"),
    ("colourless", "ice_clarity.CLEAR", "lossy"), ("gray", "ice_colour.GRAY", "exact"), ("blue", "", "no-equivalent"),
    ("contains few thin silt inclusions", "ice_inclusion.MINERAL", "lossy"),
    ("ice saturation: medium / low (N group, not fully saturated soils)", "", "no-equivalent"),
]

# ----------------------------------------------------------------------------------------------------------------
# X4 Field-log terms (engineering / project logs). term, target(s), relation, ref, notes
FIELD_LOG = [
    ("no visible ice", "CS_NS", "lossy", "PJ1963 App. A log ('Frozen--no visible ice segregation'); SHUR2010 Fig. 5.8 captions ('porous cryostructure (no visible ice)')", "SHUR2010 equates it with porous; may hide micro-cryostructures"),
    ("NVI", "CS_NS", "lossy", "common abbreviation of 'no visible ice' - NOT seen in an opened log (UNVERIFIED)", ""),
    ("well bonded", "CS_NS", "lossy", "PJ1963 Table II; AKDOT2007 Fig. 6-1", "N-group qualifier; keep as bonding attribute"),
    ("poorly bonded", "CS_PS", "lossy", "PJ1963 Table II", ""),
    ("friable", "CS_PS", "lossy", "PJ1963 Table II", ""),
    ("hairline ice lenses", "CS_MICRO|CS_LEN", "lossy", "PJ1963 App. A log", "thickness 'hairline' ~ VN"),
    ("ice lenses", "CS_LEN", "lossy", "PJ1963 Table II ('Ice Lenses'); AND2026 Table 1", ""),
    ("horizontal ice lenses", "CS_LEN|CS_LAY", "lossy", "PJ1963 App. A log ('1/4\" hor. ice lenses')", ""),
    ("ice crystals", "CS_PRH", "lossy", "PJ1963 Table II; AND2026 Table 1", ""),
    ("ice coatings", "CS_CR", "exact", "PJ1963 Table II; AKDOT2007 Fig. 6-1", ""),
    ("ice with soil inclusions", "CS_SUS", "lossy", "PJ1963 Table I C", "FORM_ICE_SOIL"),
    ("massive ice", "CS_MA", "exact", "AND2026 Table 1; HAR1988 p. 47", "form FORM_TABULAR/FORM_MASSIVE_IRREG unknown"),
    ("ice-rich", "", "no-equivalent", "FS2010 Table 4 ('ice-rich sediment' 25-50 % VIC, M&F 1994); STE2010", "descriptive ice-content word; not a cryostructure"),
    ("ice-poor", "", "no-equivalent", "FS2010 Table 4 ('ice-poor sediment' <=25 % VIC)", ""),
    ("excess ice", "", "no-equivalent", "HAR1988 p. 45; PJ1963 Table II", "quantity: ICQ_EIC"),
    ("visible ice %", "", "no-equivalent", "PJ1963 Table I B ('estimate volume of visible segregated ice ... as percentage of total sample volume'); AND2026 5.3", "quantity: ICQ_VISIBLE"),
    ("thawed", "CTX_AL_U", "lossy", "PJ1963 App. A log ('THAWED')", "state at sampling, not necessarily the active layer"),
    ("frozen", "", "no-equivalent", "PJ1963 App. A", "state attribute"),
    ("ALU", "CTX_AL_U", "exact", "ADC_JAGO Table 1", ""), ("UFAL", "CTX_AL_U", "exact", "ADC_JAGO Fig. 3 legend", ""),
    ("ALF", "CTX_AL_F", "exact", "ADC_JAGO Table 1", ""), ("FAL", "CTX_AL_F", "exact", "ADC_JAGO Figs 2-3 legend", ""),
    ("TL", "CTX_TL", "exact", "ADC_JAGO Figs 2-3 legend", ""), ("IL", "CTX_IL", "exact", "ADC_JAGO Figs 2-3 legend ('ice-rich intermediate layer')", ""),
    ("IL-PD", "CTX_IL", "narrower", "ADC_JAGO Table 1", "suffix PD undefined in the documents read"),
    ("IL-WD", "CTX_IL", "narrower", "ADC_JAGO Table 1", "suffix WD undefined in the documents read"),
    ("ALF-TL", "CTX_AL_F|CTX_TL", "lossy", "ADC_JAGO Table 1", "transitional unit"),
    ("TL-IL", "CTX_TZ", "lossy", "ADC_JAGO CSV 'TL-IL s+p'", ""),
    ("IW", "GEN_WEDGE", "exact", "ADC_JAGO Figs 2-3 legend ('IW - ice wedge')", "material MAT_ICE, form FORM_WEDGE"),
    ("Belt @48", "CS_BLT", "exact", "ADC_JAGO Table 1 notes", ""),
    ("M+P silt / P+M silt", "HS_FAM_ORGMIN", "lossy", "ADC_JAGO Table 1 (mineral + peat)", "order presumably = dominance"),
    ("s+p", "HS_FAM_ORGMIN", "lossy", "ADC_JAGO CSV layer field", "UNVERIFIED reading: silt + peat"),
    ("Pt", "HS_FAM_PEAT", "exact", "PJ1963 App. A log (USCS group Pt)", ""),
    ("porous visible", "CS_MPRH", "lossy", "STE2010 Table 1; SHUR2010 Fig. 3.3 ('micro-porphyritic (porous visible)')", ""),
    ("porous invisible", "CS_PS", "exact", "STE2010 Table 1", ""),
    ("belt-like", "CS_BLT", "exact", "STE2010 Table 1 ('Layered/belt-like structure')", ""),
]

# ----------------------------------------------------------------------------------------------------------------
# X5 Sediment: other grain-size schemes -> USDA (V4).  scheme, class, limits, target, relation, ref, notes
SEDIMENT_XW = [
    # Modified Wentworth (FB2012 p. 2-45; boundaries are powers of two)
    ("Wentworth (modified)", "clay", "<0.004 mm", "PS_CLAY_F|PS_CLAY_C|PS_SILT_F", "lossy", "FB2012 p. 2-45", "USDA clay limit is 0.002 mm"),
    ("Wentworth (modified)", "silt", "0.004-0.0625 mm", "PS_SILT_F|PS_SILT_C|PS_SAND_VF", "lossy", "FB2012 p. 2-45", "USDA silt/sand limit 0.05 mm"),
    ("Wentworth (modified)", "very fine sand", "0.0625-0.125 mm", "PS_SAND_VF|PS_SAND_F", "lossy", "FB2012 p. 2-45; WENT_HAW", ""),
    ("Wentworth (modified)", "fine sand", "0.125-0.25 mm", "PS_SAND_F", "narrower", "FB2012 p. 2-45", "USDA fine sand 0.1-0.25"),
    ("Wentworth (modified)", "medium sand", "0.25-0.5 mm", "PS_SAND_M", "exact", "FB2012 p. 2-45", ""),
    ("Wentworth (modified)", "coarse sand", "0.5-1 mm", "PS_SAND_C", "exact", "FB2012 p. 2-45", ""),
    ("Wentworth (modified)", "very coarse sand", "1-2 mm", "PS_SAND_VC", "exact", "FB2012 p. 2-45", ""),
    ("Wentworth (modified)", "granule (pebble <4 mm)", "2-4 mm", "PS_GRAVEL_F", "narrower", "FB2012 p. 2-45; WENT_HAW", ""),
    ("Wentworth (modified)", "pebble", "4-64 mm", "PS_GRAVEL_F|PS_GRAVEL_M|PS_GRAVEL_C", "lossy", "FB2012 p. 2-45", ""),
    ("Wentworth (modified)", "cobble", "64-256 mm", "PS_GRAVEL_C|PS_COBBLE|PS_STONE", "lossy", "FB2012 p. 2-45", ""),
    ("Wentworth (modified)", "boulder", ">256 mm", "PS_STONE|PS_BOULDER", "lossy", "FB2012 p. 2-45", ""),
    ("Wentworth", "mud", "<0.0625 mm", "PS_CLAY_F|PS_CLAY_C|PS_SILT_F|PS_SILT_C|PS_SAND_VF", "lossy", "WENT_HAW ('Mud' = silt + clay)", "Murton & French 'mud'"),
    # International (Atterberg/ISSS) row of FB2012 p. 2-45
    ("International (ISSS)", "clay", "<0.002 mm", "PS_CLAY_F|PS_CLAY_C", "exact", "FB2012 p. 2-45", ""),
    ("International (ISSS)", "silt", "0.002-0.02 mm", "PS_SILT_F", "exact", "FB2012 p. 2-45", ""),
    ("International (ISSS)", "fine sand", "0.02-0.2 mm", "PS_SILT_C|PS_SAND_VF|PS_SAND_F", "lossy", "FB2012 p. 2-45", ""),
    ("International (ISSS)", "coarse sand", "0.2-2 mm", "PS_SAND_F|PS_SAND_M|PS_SAND_C|PS_SAND_VC", "lossy", "FB2012 p. 2-45", ""),
    # FAO 2006 (2000-63-2 um system, Fig. 4)
    ("FAO 2006", "clay", "<2 um", "PS_CLAY_F|PS_CLAY_C", "exact", "FAO2006 Fig. 4", ""),
    ("FAO 2006", "silt (fine 2-20, coarse 20-63 um)", "2-63 um", "PS_SILT_F|PS_SILT_C|PS_SAND_VF", "lossy", "FAO2006 Fig. 4", "63 vs 50 um sand/silt limit"),
    ("FAO 2006", "sand (very fine 63-125 ... very coarse 1250-2000 um)", "63-2000 um", "PS_SAND_VF|PS_SAND_F|PS_SAND_M|PS_SAND_C|PS_SAND_VC", "lossy", "FAO2006 Fig. 4", "FAO sand sub-limits 125/200/630/1250 um differ from USDA 100/250/500/1000"),
    ("FAO 2006", "textural classes S, LS, SL, L, SiL, Si, SCL, CL, SiCL, SC, SiC, C", "", "HS_TX_*", "lossy", "FAO2006 Fig. 4", "same names as USDA but on the 63-um system; HC (heavy clay) has no USDA class -> HS_TX_C (broader)"),
    # USCS (FB2012 p. 2-45 fractions; FM5472 App. B; GOST App. E)
    ("USCS", "fines (silt or clay)", "<0.074 mm (No. 200)", "PS_CLAY_F|PS_CLAY_C|PS_SILT_F|PS_SILT_C|PS_SAND_VF", "lossy", "FB2012 p. 2-45", ""),
    ("USCS", "fine sand", "0.074-0.42 mm", "PS_SAND_VF|PS_SAND_F|PS_SAND_M", "lossy", "FB2012 p. 2-45", ""),
    ("USCS", "medium sand", "0.42-2 mm", "PS_SAND_M|PS_SAND_C|PS_SAND_VC", "lossy", "FB2012 p. 2-45", ""),
    ("USCS", "coarse sand", "2-4.8 mm", "PS_GRAVEL_F", "lossy", "FB2012 p. 2-45", "USCS coarse sand is USDA fine gravel"),
    ("USCS", "gravel (fine 4.8-19, coarse 19-76 mm)", "4.8-76 mm", "PS_GRAVEL_F|PS_GRAVEL_M|PS_GRAVEL_C", "lossy", "FB2012 p. 2-45", ""),
    ("USCS", "GW / GP / GM / GC / GW-GM ...", "gravels", "HS_FAM_GRAVEL", "lossy", "FM5472 App. B; GOST25100_2020 Tables Е.2, Е.4", ""),
    ("USCS", "SW / SP", "clean sands", "HS_FAM_SAND", "lossy", "FM5472 App. B", "texture S/LS"),
    ("USCS", "SM / SC / SW-SM ...", "silty/clayey sands", "HS_FAM_SAND|HS_FAM_LOAM", "lossy", "FM5472 App. B", ""),
    ("USCS", "ML", "silt, low plasticity", "HS_FAM_SILT", "lossy", "FM5472 App. B; GOST25100_2020 Table Е.5 (ML ~ 'супесь', 'суглинок легкий')", "plasticity-based, not grain-size based"),
    ("USCS", "MH", "elastic silt", "HS_FAM_SILT|HS_FAM_CLAY", "lossy", "GOST25100_2020 Table Е.5", ""),
    ("USCS", "CL / CL-ML", "lean clay / silty clay", "HS_FAM_LOAM|HS_FAM_CLAY|HS_FAM_SILT", "lossy", "GOST25100_2020 Table Е.5", ""),
    ("USCS", "CH", "fat clay", "HS_FAM_CLAY", "lossy", "GOST25100_2020 Table Е.5", ""),
    ("USCS", "OL / OH", "organic silt/clay (organic matter >=5 %)", "HS_MIN_ORGRICH", "lossy", "GOST25100_2020 Е.3.5", "USDA organic needs >=12 % OC"),
    ("USCS", "Pt", "peat (>50 % undecomposed organic matter)", "HS_FAM_PEAT", "lossy", "GOST25100_2020 Е.3.5; PJ1963 App. A", ""),
    # GOST 25100-2020 (Russia) - grain-size based for coarse soils and sands, plasticity based for clayey soils
    ("GOST 25100-2020", "валунный (глыбовый) грунт / boulder soil", ">200 mm particles >50 %", "HS_FAM_GRAVEL", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "галечниковый (щебенистый) / pebble (gravel-crushed) soil", ">10 mm particles >50 %", "HS_FAM_GRAVEL", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "гравийный (дресвяный) / gravel (grus) soil", ">2 mm particles >50 %", "HS_FAM_GRAVEL", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "песок гравелистый / gravelly sand", ">2 mm particles >25 %", "HS_FAM_SAND|HS_FAM_GRAVEL", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "песок крупный / coarse sand", ">0.5 mm particles >50 %", "HS_TX_S|HS_TX_COS", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "песок средней крупности / medium sand", ">0.25 mm particles >50 %", "HS_TX_S", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "песок мелкий / fine sand", ">0.10 mm particles >=75 %", "HS_TX_S|HS_TX_FS", "lossy", "GOST25100_2020 Table Б.7", ""),
    ("GOST 25100-2020", "песок пылеватый / silty sand", ">0.10 mm particles <75 %", "HS_TX_S|HS_TX_LS|HS_TX_VFS|HS_TX_LVFS", "lossy", "GOST25100_2020 Table Б.7; Table Е.4 (-> ML/SM)", ""),
    ("GOST 25100-2020", "супесь / sandy loam (Russian)", "0.01 <= Ip <= 0.07", "HS_FAM_LOAM|HS_FAM_SILT|HS_FAM_SAND", "lossy", "GOST25100_2020 Table Б.13; Table Е.5 (-> CL, CL-ML, ML)", "plasticity-based: NOT the USDA 'sandy loam'"),
    ("GOST 25100-2020", "супесь песчанистая / sandy supes'", "Ip 0.01-0.07, sand >=50 %", "HS_TX_SL|HS_TX_LS", "lossy", "GOST25100_2020 Table Б.14", ""),
    ("GOST 25100-2020", "супесь пылеватая / silty supes'", "Ip 0.01-0.07, sand <50 %", "HS_TX_SIL|HS_TX_L|HS_TX_SI", "lossy", "GOST25100_2020 Table Б.14", "frequent Yedoma host"),
    ("GOST 25100-2020", "суглинок / loam (Russian, 'suglinok')", "0.07 < Ip <= 0.17", "HS_FAM_LOAM|HS_FAM_SILT|HS_FAM_CLAY", "lossy", "GOST25100_2020 Table Б.13; Table Е.5 (-> CL, CH, ML, MH)", ""),
    ("GOST 25100-2020", "суглинок легкий/тяжелый пылеватый / light/heavy silty suglinok", "Ip 0.07-0.12 / 0.12-0.17, sand <40 %", "HS_TX_SIL|HS_TX_SICL", "lossy", "GOST25100_2020 Table Б.14", ""),
    ("GOST 25100-2020", "суглинок легкий/тяжелый песчанистый / sandy suglinok", "Ip 0.07-0.17, sand >=40 %", "HS_TX_L|HS_TX_SCL|HS_TX_CL", "lossy", "GOST25100_2020 Table Б.14", ""),
    ("GOST 25100-2020", "глина / clay", "Ip > 0.17", "HS_FAM_CLAY", "lossy", "GOST25100_2020 Table Б.13; Table Е.5 (-> CH, CL, MH)", ""),
    ("GOST 25100-2020", "торф / peat", "Ir >= 0.50", "HS_FAM_PEAT", "lossy", "GOST25100_2020 Table Б.19", "KST organic soil material starts at 12 % OC"),
    ("GOST 25100-2020", "сильнозаторфованный / strongly peaty", "0.40 < Ir < 0.50", "HS_FAM_ORGMIN|HS_ORG", "lossy", "GOST25100_2020 Table Б.19", ""),
    ("GOST 25100-2020", "среднезаторфованный / medium peaty", "0.25 < Ir <= 0.40", "HS_FAM_ORGMIN", "lossy", "GOST25100_2020 Table Б.19", ""),
    ("GOST 25100-2020", "слабозаторфованный / slightly peaty", "0.10 < Ir <= 0.25", "HS_FAM_ORGMIN", "lossy", "GOST25100_2020 Table Б.19", ""),
    ("GOST 25100-2020", "с примесью органического вещества / with organic admixture", "Ir <= 0.10", "HS_MIN_ORGRICH", "lossy", "GOST25100_2020 Table Б.19", ""),
]

# ----------------------------------------------------------------------------------------------------------------
# X6 AWI / PANGAEA usage. Term families observed in harvested columns (counts computed by build_crosswalk_awi.py)
# term_pattern (regex, case-insensitive), canonical AWI phrase, target, relation, notes
AWI_TERMS = [
    (r"\blens-?like reticulated?\b|\blenslike retikulated\b", "lens-like reticulated", "CS_RT", "lossy", "Russian-style 'линзовидно-сетчатая'; lenses forming a net"),
    (r"\blens-?like\b(?! reticul)", "lens-like", "CS_LEN", "exact", ""),
    (r"\bmicro ?lens|\bmicro-?lenticular|\bmicro lens-like", "micro lenses / micro-lenticular", "CS_MLEN", "exact", ""),
    (r"\bmacro ?lens|\bmacro-lenses", "macro lenses", "CS_LEN", "lossy", "AWI 'macro' = >1 mm? not defined in the dataset headers read"),
    (r"\bbanded\b|\bbands?\b|\bice band", "banded / ice bands", "CS_LAY|CS_BLT", "lossy", "'band' used for both repeated layers and isolated belts"),
    (r"\bbelts?\b|\bbelt-like\b", "ice belts", "CS_BLT", "exact", ""),
    (r"\bnet-?like\b|\blattice-?like\b|\bfine-?mesh\b", "net-like / lattice-like / fine-mesh", "CS_RT", "lossy", ""),
    (r"\breticulat|\bretikul|\breticular\b", "reticulate(d)", "CS_RT", "exact", ""),
    (r"\bchaotic\b", "chaotic", "CS_RTCH", "lossy", ""),
    (r"\bbasal\b", "basal", "CS_SUS", "narrower", "Russian базальная"),
    (r"\bataxit", "ataxitic", "CS_SUS", "exact", ""),
    (r"\bsuspended\b", "suspended", "CS_SUS", "exact", ""),
    (r"\bporphyr", "porphyritic", "CS_PRH", "exact", "'macro-porphyritic' (914874) -> CS_PRH"),
    (r"\bstructureless\b.*non-?visible|\bnon-?visible\b|\bnot visible\b", "structureless non-visible", "CS_PS", "exact", "AWI 'structureless non-visible' = AND2026 porous"),
    (r"\bstructureless\b", "structureless", "CS_NS", "lossy", "visibility not stated"),
    (r"\bmassive\b(?! ice)", "massive (cryotexture)", "CS_NS", "lossy", "Russian-style 'massive' = pore ice; NOT massive ice"),
    (r"\bmassive ice\b|\btabular massive", "massive ice", "CS_MA", "exact", "form FORM_TABULAR if 'tabular'/'bed'"),
    (r"\bdistributed\b|\bpolozatik\b", "distributed / polozatik", "", "no-equivalent", "'polozatik' looks like a transliteration (полосатик? 'striped'); meaning UNVERIFIED"),
    (r"\bice wedge|\bIW\b|\bhIW\b|\bpIW\b|\bPSI\b", "ice wedge (IW, hIW, pIW, PSI)", "GEN_WEDGE", "exact", "hIW Holocene, pIW Late Pleistocene, PSI present growing syngenetic (dataset legends)"),
    (r"\bsegregat", "segregated ice / SIS", "GEN_SEG", "exact", "'Segregated ice schlieren (SIS)'"),
    (r"\bpore ice\b|\(PI\)", "pore ice (PI)", "GEN_PORE", "exact", ""),
    (r"\bintrasedimental\b", "intrasedimental ice", "GEN_SEGINTR", "exact", ""),
    (r"\bsegregated-intrusive\b", "segregated-intrusive ice", "GEN_SEGINTR", "exact", ""),
    (r"\bbasal glacier ice\b", "basal glacier ice", "GEN_BUR_GLAC_BAS", "exact", ""),
    (r"\bburied lake ice\b", "buried lake ice", "GEN_BUR_LAKE", "exact", ""),
    (r"\baufeis\b|\bicing\b", "aufeis / icing", "GEN_BUR_ICING", "lossy", "modern icing = MAT_WATER_REF"),
    (r"\bice soil\b|\bice-soil\b", "ice soil", "FORM_ICE_SOIL", "exact", ""),
    (r"\babsolut", "ice content 'absolute' (wt%)", "ICQ_GIC_WET", "exact", "STR2014: absolute ice content = related to the wet sample weight"),
    (r"\bgravimetric\b", "ice content 'gravimetric' (wt%)", "ICQ_GIC_DRY", "exact", "PANGAEA comment: ratio of ice mass to dry sample mass (van Everdingen 1998)"),
    (r"\bvol ?%|\bvolumetric\b", "ice content vol%", "ICQ_VIC", "exact", ""),
    (r"\bvisual description\b", "ice content by visual description", "ICQ_VISIBLE", "lossy", "METHOD/DEVICE: Visual description"),
    (r"\bwet based\b", "wet based", "ICQ_GIC_WET", "exact", "dataset 859262"),
    (r"\bdry based\b", "dry based", "ICQ_GIC_DRY", "exact", "dataset 859262"),
    (r"\byedoma\b", "Yedoma", "CTX_U_YEDOMA", "exact", "IRYP v2 field_sites 'stratigrap' (442 of 442 records)"),
]
