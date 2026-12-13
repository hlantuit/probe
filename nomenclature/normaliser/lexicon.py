"""Curated lexicon for the free-text normaliser.

Each rule: (regex on NORMALISED text (lower case, unified dashes), [target codes], base confidence, note).
Target prefixes decide the vocabulary family: CS_ cryostructure, GEN_ ice genesis, FORM_ ice form, TIM_ timing,
MAT_ material, CTX_ context, HS_ host sediment, ICQ_ ice-content quantity, DESC: recognised descriptor without code.
Rules were written from the vocabularies + crosswalks in this directory and from the DEV part of the corpus only.
Longest match wins; ties -> higher confidence -> earlier rule.
"""

W = r"(?<![\w-])"   # left word boundary that also refuses a preceding hyphen
E = r"(?![\w])"     # right word boundary

RULES = [
    # ------------------------------------------------------------------ cryostructure: micro series (most specific first)
    (W + r"micro[- ]?braided[- ]?lenticular" + E, ["CS_MBRDLEN"], 0.95, ""),
    (W + r"micro[- ]?braided" + E, ["CS_MBRD"], 0.95, ""),
    (W + r"latent[- ]micro[- ]?lenticular" + E, ["CS_LATMLEN"], 0.95, ""),
    (W + r"micro[- ]?porphyritic" + E, ["CS_MPRH"], 0.95, ""),
    (W + r"micro[- ]?layered[- ]lenticular" + E, ["CS_MLAYLEN"], 0.95, ""),
    (W + r"micro[- ]?layered" + E, ["CS_MLAY"], 0.95, ""),
    (W + r"micro[- ]?(?:suspended|ataxitic)" + E, ["CS_MSUS"], 0.95, ""),
    (W + r"(?:micro[- ]?lenticular|microlenticular|micro[- ]?lens(?:es|e)?|micro[- ]?lens-like|micro[- ]?lnses|micro lense?s?)" + E, ["CS_MLEN"], 0.93, ""),
    (W + r"micro[- ]?cryostructures?" + E, ["CS_MICRO"], 0.9, ""),
    # ------------------------------------------------------------------ reticulate family
    (W + r"(?:reticulate[- ]chaotic|chaotic[- ]reticulat\w*|rt/ch)" + E, ["CS_RTCH"], 0.95, ""),
    (W + r"regular[- ]reticulate" + E, ["CS_RRT"], 0.95, ""),
    (W + r"irregular[- ]reticulate" + E, ["CS_IRT"], 0.95, ""),
    (W + r"dendr(?:omorphic|itic)" + E, ["CS_DEN"], 0.9, ""),
    (W + r"(?:lens-?like|lens) reticulat\w*|lenslike retikul\w*" + E, ["CS_RT"], 0.85, "AWI 'lens-like reticulated'"),
    (W + r"(?:reticulat\w*|reticular|retikul\w*|net-?like|lattice(?:-like)?|fine-?mesh|cellular|ячеист\w*|сетчат\w*|решетчат\w*)" + E, ["CS_RT"], 0.88, ""),
    (W + r"chaotic" + E, ["CS_RTCH"], 0.7, "chaotic lenses/bands"),
    # ------------------------------------------------------------------ ice matrix
    (W + r"(?:suspended|ataxitic|атакситов\w*|атаксйтов\w*)" + E, ["CS_SUS"], 0.92, ""),
    (W + r"(?:basal|базальн\w*)(?! glacier| glacial| ice)" + E, ["CS_SUS"], 0.8, "Russian basal = narrower than suspended"),
    (W + r"(?:wedge ice|ice[- ]wedge ice|ice[- ]?wedges?|ice-wedge)" + E, ["CS_WI", "GEN_WEDGE", "FORM_WEDGE", "MAT_ICE"], 0.92, ""),
    (r"(?<![a-z])(?:iw|hiw|piw|psi)(?![a-z])", ["CS_WI", "GEN_WEDGE", "FORM_WEDGE", "MAT_ICE"], 0.85, "abbreviations in AWI/ADC tables"),
    (W + r"(?:massive ice bed|massive icy bed)" + E, ["CS_MA", "FORM_TABULAR", "MAT_ICE"], 0.92, ""),
    (W + r"(?:tabular (?:massive )?(?:ground )?ice|massive tabular (?:ground )?ice|sheet ice|пластов\w* лед)" + E, ["CS_MA", "FORM_TABULAR", "MAT_ICE"], 0.92, ""),
    (W + r"(?:massive[- ](?:ground[- ])?ice|massive ice body)" + E, ["CS_MA", "FORM_MASSIVE", "MAT_ICE"], 0.9, ""),
    (W + r"(?:pure ice|clear ice|ice layer|ice band|ice bands|ice-band)" + E, ["DESC:ice_layer"], 0.6, "ice layer/band: belt or massive ice; context needed"),
    # ------------------------------------------------------------------ non-segregated
    (W + r"structureless,? (?:non-?visible|not visible|invisible)" + E, ["CS_PS"], 0.93, "AWI 'structureless non-visible' = porous"),
    (W + r"porous[- ]invisib\w*" + E, ["CS_PS"], 0.9, "STE2010 'porous invisible'"),
    (W + r"porous[- ]visib\w*" + E, ["CS_MPRH"], 0.75, "STE2010/SHUR2010 'porous visible' = micro-porphyritic (AND2026 Fig. 1)"),
    (W + r"(?:no visible ice|ice not visible|non-?visible|not visible|invisible|nvi)" + E, ["CS_NS"], 0.8, ""),
    (W + r"structureless" + E, ["CS_NS"], 0.7, "visibility not stated -> category"),
    (W + r"organic[- ]matrix" + E, ["CS_OMX"], 0.95, ""),
    (W + r"porous" + E, ["CS_PS"], 0.65, "porous (cryostructure) - may be ice 'porous'"),
    (W + r"(?:massive|массивн\w*)(?! ice| ground ice| icy| tabular)" + E, ["CS_NS"], 0.6, "Russian-style 'massive' cryotexture = pore ice, NOT massive ice"),
    (W + r"(?:ice[- ]cement|ice cemented|лед-цемент\w*|цементн\w*)" + E, ["CS_NS", "GEN_PORE"], 0.85, ""),
    (W + r"(?:pore ice|interstitial ice|\(pi\))" + E, ["CS_NS", "GEN_PORE", "MAT_ICE"], 0.9, ""),
    # ------------------------------------------------------------------ misc cryostructures
    (W + r"(?:crustal|crust-like|ice coatings?|корков\w*)" + E, ["CS_CR"], 0.9, ""),
    (W + r"(?:macro-?)?(?:porphyritic|porphyr\w*|порфиров\w*|порфировидн\w*|пятнист\w*)" + E, ["CS_PRH"], 0.9, ""),
    (W + r"ice bod(?:y|ies)" + E, ["CS_BOD"], 0.9, ""),
    (W + r"(?:ice[- ]belts?|belt-?like|belts?|поясков\w*|пояски?)" + E, ["CS_BLT"], 0.9, ""),
    (W + r"(?:ice veins?|vein ice|veinlets?|ice vein|vertical veins?)" + E, ["CS_VN", "FORM_VEIN", "MAT_ICE"], 0.88, ""),
    (W + r"veins?" + E, ["CS_VN"], 0.7, ""),
    # ------------------------------------------------------------------ layered / lenticular (subtypes added by the engine)
    (W + r"lenticular[- ]layered" + E, ["CS_LEN", "CS_LAY"], 0.75, "FS2010/CRREL hybrid term"),
    (W + r"(?:lenticular|lens-?like|lens type|lenselike|lenses|lense|lens|lenticules|линзовидн\w*|линзов\w*)" + E, ["CS_LEN"], 0.85, ""),
    (W + r"(?:layered|layers?|bedded|banded|bands|band|stratified|слоист\w*|волнист\w*)" + E, ["CS_LAY"], 0.75, "'band(ed)' may be belts"),
    (W + r"braided" + E, ["CS_NWLAY"], 0.8, "AND2026: braided = non-parallel wavy layered"),
    (W + r"(?:schlier\w*|шлиров\w*|шпиров\w*)" + E, ["CS_SEG"], 0.8, "schlieren = segregated ice"),
    (W + r"(?:микрошлиров\w*|мчкрошлиров\w*)" + E, ["CS_MICRO"], 0.8, ""),
    (W + r"(?:ложношлиров\w*)" + E, ["CS_OMX"], 0.6, "false schlieren (peat)"),
    (W + r"(?:неполношлиров\w*)" + E, ["CS_LATMLEN"], 0.6, "incomplete schlieren"),
    (W + r"(?:тонкошлиров\w*|среднешлиров\w*|толстошлиров\w*)" + E, ["CS_SEG"], 0.75, ""),
    (W + r"(?:трещинн\w*|пластово-трещинн\w*|полостн\w*)" + E, ["DESC:rock_cryotexture"], 0.7, "rock cryotexture: no Shur equivalent"),
    (W + r"(?:гнездов\w*)" + E, ["CS_PRH"], 0.6, ""),
    # ------------------------------------------------------------------ ground ice genesis / forms
    (W + r"(?:segregated[- ]intrusive|segregation[- ]intrusive|segregated[- ]injection)" + E, ["GEN_SEGINTR", "MAT_ICE"], 0.93, ""),
    (W + r"intra-?sediment(?:al|ary)" + E, ["GEN_SEGINTR", "MAT_ICE"], 0.9, ""),
    (W + r"(?:segregat\w* (?:bubble )?ice|segr\.? ?ice|segregation ice|segregated|ice segregation)" + E, ["GEN_SEG", "MAT_ICE"], 0.9, ""),
    (W + r"(?:сегрегационн\w*)" + E, ["GEN_SEG"], 0.9, ""),
    (W + r"(?:intrusive ice|injection ice|инъекционн\w*)" + E, ["GEN_INTR", "MAT_ICE"], 0.9, ""),
    (W + r"(?:thermokarst[- ]cave ice|pool ice|cave ice)" + E, ["GEN_TKCAVE", "MAT_ICE"], 0.9, ""),
    (W + r"(?:basal glacier ice|basal glacial ice|basal ice)" + E, ["GEN_BUR_GLAC_BAS", "MAT_ICE"], 0.9, ""),
    (W + r"englacial" + E, ["GEN_BUR_GLAC_ENG", "MAT_ICE"], 0.9, ""),
    (W + r"(?:buried (?:glacier|glacial) ice|glacier ice|glacial ice|ледников\w* лед)" + E, ["GEN_BUR_GLAC", "MAT_ICE"], 0.88, ""),
    (W + r"buried lake ice" + E, ["GEN_BUR_LAKE", "MAT_ICE"], 0.93, ""),
    (W + r"buried (?:snow|snowbank|firn)" + E, ["GEN_BUR_SNOW", "MAT_ICE"], 0.9, ""),
    (W + r"buried (?:river|sea) ice" + E, ["GEN_BUR", "MAT_ICE"], 0.85, ""),
    (W + r"buried ice" + E, ["GEN_BUR", "MAT_ICE"], 0.88, ""),
    (W + r"(?:pingo ice|pingo core)" + E, ["GEN_PINGO", "MAT_ICE"], 0.9, ""),
    (W + r"dilation[- ]crack ice" + E, ["GEN_DIL", "MAT_ICE"], 0.9, ""),
    (W + r"(?:blister ice|ice blister|frost blister)" + E, ["GEN_INTR", "MAT_ICE"], 0.7, "frost blister = domed intrusive ice (HAR1988)"),
    (W + r"(?:ice soil|ice-soil|ледогрунт\w*|ice with (?:soil|clay|silt|loam|sand) inclusions)" + E, ["FORM_ICE_SOIL", "MAT_ICE"], 0.88, ""),
    (W + r"(?:ice lens(?:es)?|lens ice)" + E, ["FORM_LENS", "CS_LEN", "MAT_ICE"], 0.85, ""),
    (W + r"(?:syngenetic|сингенетическ\w*)" + E, ["TIM_SYN"], 0.9, ""),
    (W + r"(?:epigenetic|эпигенетическ\w*)" + E, ["TIM_EPI"], 0.9, ""),
    (W + r"anti-?syngenetic" + E, ["TIM_ANTISYN"], 0.9, ""),
    (W + r"(?:повторно-?жильн\w*)" + E, ["GEN_WEDGE", "CS_WI"], 0.9, ""),
    (W + r"(?:ground ice|подземн\w* лед)" + E, ["MAT_ICE", "GEN_UNDET"], 0.7, ""),
    # ------------------------------------------------------------------ material / reference samples
    (W + r"(?:cryopegs?|криопэг\w*)" + E, ["MAT_WATER_CRYOPEG", "CTX_CRYOPEG"], 0.9, ""),
    (W + r"(?:pore[- ]?water|porewater|supernatant water|interstitial water)" + E, ["MAT_WATER_PORE"], 0.9, ""),
    (W + r"(?:meltwater|melt water)" + E, ["MAT_WATER_MELT"], 0.8, ""),
    (W + r"(?:snow ?pack|snowpack|snow pit|fresh snow|snow|rain(?:fall)?|atmospheric precipitation|precipitation|river water|lake water|stream waters?|"
     r"sea water|seawater|surface water|melt pond|pond|ice floe|sea ice|lake ice|river ice|ice cap|icing|aufeis|naled)" + E, ["MAT_WATER_REF"], 0.8, "reference water/ice"),
    (W + r"(?:wood|branch(?:es)?|twigs?|roots?|rootlets|plant (?:fragments|remains|macrofossils?|detritus|material)|macrofossils?|seeds?|leaves|leaf|needles|"
     r"bones?|tooth|teeth|tusk|horn|mammoth|bison|horse|insects?|beetles?|moss remains|stem|ramules)" + E, ["MAT_REMAINS"], 0.75, ""),
    (W + r"(?:bedrock|schist|shale|sandstone|limestone|granite|basalt|siltstone|mudstone|dolomite|quartzite|slate)" + E, ["MAT_ROCK", "HS_FAM_ROCK"], 0.75, ""),
    # ------------------------------------------------------------------ host sediment
    (W + r"(?:silty clay loam|sandy clay loam|silt loam|sandy loam|loamy sand|silty clay|sandy clay|clay loam)" + E, ["HS_TEXCLASS"], 0.85, "USDA class name; engine maps to HS_TX_*"),
    (W + r"(?:organic[- ]rich silt|organic silt|peaty silt|silty peat|peaty sand|sandy peat|peaty loam|silt with peat|peat with silt|m\+p|p\+m|s\+p|p\+s|"
     r"organic-mineral|оторфованн\w*|заторфованн\w*)" + E, ["HS_FAM_ORGMIN"], 0.85, ""),
    (W + r"(?:peat|peaty|turf|moss|torf|торф\w*|muck|detritus|organic layer|organics)" + E, ["HS_FAM_PEAT", "MAT_ORG"], 0.82, ""),
    (W + r"(?:soil|sediment|sediment/soil|sediments)" + E, ["MAT_SED"], 0.6, "material word (sample-type columns only)"),
    (W + r"(?:texture ice|texture-forming ice|текстурообразующ\w* лед\w*)" + E, ["GEN_SEG", "MAT_ICE"], 0.6, "GOST R 58325 3.4.5 'текстурообразующий лед'; lossy"),
    (W + r"ice" + E, ["MAT_ICE"], 0.6, "bare 'ice' (sample-type columns only)"),
    (W + r"(?:diamicton|diamict|till|moraine)" + E, ["HS_FAM_DIAMICTON"], 0.85, ""),
    (W + r"(?:tephra|volcanic ash|cryptotephra)" + E, ["HS_FAM_TEPHRA"], 0.85, ""),
    (W + r"(?:gravel\w*|pebbles?|cobbles?|boulders?|shingle|clasts|галечн\w*|гравий\w*|щебен\w*|дресв\w*|валун\w*)" + E, ["HS_FAM_GRAVEL"], 0.8, ""),
    (W + r"(?:clayey silt|sandy silt|silty|silts?|loess(?:-like|ial)?|loessic|aleurite|алеврит\w*|пылеват\w*|супес\w*)" + E, ["HS_FAM_SILT"], 0.8, "Russian супесь is plasticity-based (lossy)"),
    (W + r"(?:silty sand|sands?|sandy|песок|песк\w*|песчан\w*)" + E, ["HS_FAM_SAND"], 0.8, ""),
    (W + r"(?:clays?|clayey|глин\w*)" + E, ["HS_FAM_CLAY"], 0.8, ""),
    (W + r"(?:loams?|loamy|суглин\w*)" + E, ["HS_FAM_LOAM"], 0.75, "English 'loam' often translates Russian суглинок"),
    (W + r"(?:mud|muddy)" + E, ["HS_FAM_SILT", "HS_FAM_CLAY"], 0.6, "Murton & French 'mud' = silt + clay"),
    # ------------------------------------------------------------------ context / layers / units
    (W + r"(?:unfrozen part of the active layer|ufal|alu)" + E, ["CTX_AL_U"], 0.9, ""),
    (W + r"(?:frozen part of the active layer|fal|alf)" + E, ["CTX_AL_F"], 0.9, ""),
    (W + r"(?:active layer|сезонно-?талый слой|стс)" + E, ["CTX_AL"], 0.9, ""),
    (W + r"(?:transient layer|tl)" + E, ["CTX_TL"], 0.88, ""),
    (W + r"(?:intermediate layer|il)" + E, ["CTX_IL"], 0.88, ""),
    (W + r"(?:transition (?:zone|layer)|tl-il)" + E, ["CTX_TZ"], 0.88, ""),
    (W + r"talik" + E, ["CTX_TALIK"], 0.9, ""),
    (W + r"thaw unconformity" + E, ["CTX_TU"], 0.9, ""),
    (W + r"(?:ice[- ]wedge (?:cast|pseudomorph)|soil pseudomorph)" + E, ["CTX_PSEUDO_SOIL"], 0.92, ""),
    (W + r"ice pseudomorph" + E, ["CTX_PSEUDO_ICE"], 0.92, ""),
    (W + r"(?:composite wedge|sand-ice wedge)" + E, ["CTX_COMPOSITE_WEDGE"], 0.92, ""),
    (W + r"sand wedge" + E, ["CTX_SAND_WEDGE"], 0.92, ""),
    (W + r"(?:truncated (?:ice )?wedge)" + E, ["CTX_TRUNC_WEDGE"], 0.88, ""),
    (W + r"(?:yedoma|edoma|едома|ice complex|ледов\w* комплекс\w*)" + E, ["CTX_U_YEDOMA"], 0.9, ""),
    (W + r"(?:taberal|taberite|таберит\w*)" + E, ["CTX_U_TABERAL"], 0.9, ""),
    (W + r"(?:thermokarst deposits?|alas deposits?|alas|аласн\w*)" + E, ["CTX_U_THERMOKARST"], 0.8, ""),
    (W + r"syngenetic permafrost" + E, ["CTX_GEN_SYN", "TIM_SYN"], 0.92, ""),
    (W + r"epigenetic permafrost" + E, ["CTX_GEN_EPI", "TIM_EPI"], 0.92, ""),
    # ------------------------------------------------------------------ ice-content quantities / descriptors
    (W + r"(?:absolute|absolut)(?: ice content| wt\.? ?%)?" + E, ["ICQ_GIC_WET"], 0.85, "AWI absolute = wet basis"),
    (W + r"(?:wet[- ]based|wet[- ]basis|wet mass|wet weight)" + E, ["ICQ_GIC_WET"], 0.85, ""),
    (W + r"(?:dry[- ]based|dry[- ]basis|dry mass|dry weight)" + E, ["ICQ_GIC_DRY"], 0.75, "label not always trusted (PANGAEA.847262)"),
    (W + r"gravimetric" + E, ["ICQ_GIC_DRY"], 0.85, ""),
    (W + r"(?:vol\.? ?%|volumetric)" + E, ["ICQ_VIC"], 0.85, ""),
    (W + r"excess ice" + E, ["ICQ_EIC"], 0.85, ""),
    (W + r"(?:visible ice|visual description)" + E, ["ICQ_VISIBLE"], 0.75, ""),
    (W + r"(?:ice content|water content|moisture content|ice contents)" + E, ["ICQ_UNSPEC"], 0.6, "basis not stated"),
    (W + r"(?:late pleistocene|early holocene|late holocene|middle holocene|pleistocene|holocene|modern|recent|present growing)" + E, ["DESC:age"], 0.5, "age/period words"),
    (W + r"(?:ice[- ]rich|icy|very ice-rich|льдист\w*|сильнольдист\w*)" + E, ["DESC:ice_rich"], 0.6, ""),
    (W + r"(?:ice[- ]poor|слабольдист\w*|нельдист\w*)" + E, ["DESC:ice_poor"], 0.6, ""),
    (W + r"(?:unfrozen|thawed|талый|талые)" + E, ["DESC:unfrozen"], 0.6, "state at sampling"),
    (W + r"(?:frozen|мерзл\w*)" + E, ["DESC:frozen"], 0.5, "state at sampling"),
]

# Exact whole-string tables (case-sensitive): NRC/ASTM symbols, Murton & French codes, AND2026 codes.
NRC_SYMBOLS = {"N": ["CS_NS"], "Nf": ["CS_PS"], "NF": ["CS_PS"], "Nb": ["CS_NS"], "NB": ["CS_NS"], "Nbn": ["CS_PS"], "NBN": ["CS_PS"],
               "Nbe": ["CS_NS"], "NBE": ["CS_NS"], "V": ["CS_SEG"], "Vx": ["CS_PRH"], "VX": ["CS_PRH"], "Vc": ["CS_CR"], "VC": ["CS_CR"],
               "Vr": ["CS_RT"], "VR": ["CS_RT"], "Vs": ["CS_SEG"], "VS": ["CS_SEG"], "Vu": ["CS_OMX"], "ICE": ["CS_IM"]}
NRC_CONF = {"Nbn": 0.85, "Nf": 0.8, "Vc": 0.9, "Vr": 0.75, "Vx": 0.6, "Vs": 0.65, "N": 0.6, "Nb": 0.6, "Nbe": 0.6, "V": 0.6, "Vu": 0.4, "ICE": 0.7}
MF_CODES = {"Sl": ["CS_NS"], "Le": ["CS_LEN"], "La": ["CS_LAY"], "Rr": ["CS_RRT"], "Ri": ["CS_IRT"], "R": ["CS_RRT"], "Cr": ["CS_CR"], "Su": ["CS_SUS"]}
AND2026_CODES = {"ST": "CS_ST", "PS": "CS_PS", "OMX": "CS_OMX", "LEN": "CS_LEN", "LAY": "CS_LAY", "RRT": "CS_RRT", "IRT": "CS_IRT", "RT/CH": "CS_RTCH",
                 "VN": "CS_VN", "CR": "CS_CR", "PRH": "CS_PRH", "BOD": "CS_BOD", "BLT": "CS_BLT", "LATmLEN": "CS_LATMLEN", "mPRH": "CS_MPRH",
                 "mLEN": "CS_MLEN", "mLAYLEN": "CS_MLAYLEN", "mLAY": "CS_MLAY", "mBRD": "CS_MBRD", "mSUS": "CS_MSUS", "SUS": "CS_SUS", "MA": "CS_MA", "WI": "CS_WI"}
for s1 in "PN":
    for s2 in "PWC":
        for base in ("LAY", "LEN"):
            AND2026_CODES[f"{s1}{s2}{base}"] = f"CS_{s1}{s2}{base}"

USDA_CLASS = {"sand": "HS_TX_S", "loamy sand": "HS_TX_LS", "sandy loam": "HS_TX_SL", "loam": "HS_TX_L", "silt loam": "HS_TX_SIL", "silt": "HS_TX_SI",
              "sandy clay loam": "HS_TX_SCL", "clay loam": "HS_TX_CL", "silty clay loam": "HS_TX_SICL", "sandy clay": "HS_TX_SC", "silty clay": "HS_TX_SIC",
              "clay": "HS_TX_C"}

# words that never need a code (not flagged as unmapped)
IGNORE = set("""a an the and or with without of in on at to from by for as is are was were be been very few some many much more less most
partly mainly mostly locally ice upper lower middle top bottom base part parts zone zones unit units layer layers horizon horizons sample samples
sampled sampling depth depths cm mm m km see above below same also up down approximately approx about ca c. ~ - , ; : . ( ) / % x
light dark grey gray brown black white yellow yellowish brownish greyish grayish reddish red olive bluish blue green greenish beige
colour color colored coloured mottled spots spotted stripes striped coarse fine medium thin thick small large big tiny dense sparse
horizontal vertical diagonal inclined oblique wavy planar curved irregular regular parallel non-parallel cross subhorizontal subvertical
oriented orientation distributed distribution uniform uneven well poorly developed contains containing content inclusions inclusion
interbedded intercalated alternating lamina laminae laminated laminations bedding structure structures sediment sediments deposit deposits
material materials soil soils frozen-sediments section profile exposure core cores borehole bluff cliff outcrop slope
""".split())
