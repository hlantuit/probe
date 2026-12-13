"""Build soil_horizon_vocab.csv and crosswalk_usda_wrb.csv.

Every entry below was transcribed from a source PDF in sources/ and carries the printed page.
Definitions are short paraphrases (not quotations). Run:  python build_vocab.py
Short source forms (full references in soil_horizon_vocab.md):
  KST2022 = Soil Survey Staff 2022, Keys to Soil Taxonomy 13th ed.     (printed page = PDF page - 8)
  FB2012  = Schoeneberger et al. 2012, Field Book v3.0                (section pages 4-2..4-4)
  WRB2022 = IUSS Working Group WRB 2022, WRB 4th ed. (18 Dec 2022)    (printed page = PDF page)
  FAO2006 = FAO 2006, Guidelines for soil description 4th ed.         (printed page = PDF page - 11)
  GAL2024 = Galbraith et al. 2024, WRB Documentation Centre Cryosols lecture notes
  GLI2024 = Glina et al. 2024, WRB Documentation Centre Histosols lecture notes v3
"""
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
V = []  # vocabulary rows


def add(scheme, code, etype, label, definition, rel, source, status="verified", applies_to=""):
    V.append(dict(code=code, scheme=scheme, element_type=etype, label=label, definition=definition,
                  permafrost_relevance=rel, source=source, status=status, applies_to=applies_to))


# ---------------------------------------------------------------- USDA master horizons and layers
K18 = "KST2022 ch.18"
add("USDA", "O", "master_horizon", "O horizon or layer",
    "Horizon dominated by organic soil materials (>=12% organic carbon, KST p.7): surface litter at any stage of decomposition or "
    "organic deposits formed under saturation; may be buried. Illuvial organic matter in mineral subsoil and limnic materials are not O.",
    "high", f"{K18} p.377; FB2012 p.4-1")
add("USDA", "L", "layer", "L (limnic) horizon or layer",
    "Organic or mineral limnic material deposited in water by precipitation or aquatic organisms, or derived from aquatic plants "
    "modified by aquatic animals (coprogenous earth, diatomaceous earth, marl). Takes only the suffixes co, di, ma.",
    "medium", f"{K18} p.377; FB2012 p.4-3")
add("USDA", "V", "master_horizon", "V (vesicular) horizon",
    "Mineral surface horizon (or below a pavement, crust or recent eolian deposit) dominated by vesicular pores, with platy, "
    "prismatic or columnar structure.", "low", f"{K18} p.377")
add("USDA", "A", "master_horizon", "A horizon",
    "Mineral horizon at the surface or below an O horizon, original rock structure largely obliterated, with humified organic matter "
    "mixed into the mineral fraction and/or properties from cultivation or similar disturbance.", "medium", f"{K18} p.377-378")
add("USDA", "E", "master_horizon", "E horizon",
    "Mineral horizon whose main feature is eluvial loss of silicate clay, iron and/or aluminium, leaving sand and silt concentrated.",
    "low", f"{K18} p.378")
add("USDA", "B", "master_horizon", "B horizon",
    "Mineral horizon formed below an A, V, E or O horizon, rock structure largely obliterated, showing pedogenesis: illuviation, "
    "removal/transformation of carbonates or gypsum, residual concentration, sesquioxide coatings, alteration with structure, "
    "brittleness, or strong gleying together with other pedogenic change.", "medium", f"{K18} p.378")
add("USDA", "C", "master_horizon", "C horizon or layer",
    "Mineral horizon or layer (excluding strongly coherent or harder bedrock) little affected by pedogenesis; includes sediment, "
    "saprolite and weathered bedrock of moderately coherent or less rupture resistance (Cr).", "high", f"{K18} p.378")
add("USDA", "R", "layer", "R layer", "Strongly coherent to indurated bedrock; hand digging with a spade impractical.",
    "medium", f"{K18} p.378-379")
add("USDA", "M", "layer", "M layer",
    "Root-limiting subsurface layer of nearly continuous, horizontal, human-manufactured material (e.g. geotextile, asphalt, concrete).",
    "low", f"{K18} p.379")
add("USDA", "W", "layer", "W (water) layer",
    "Water layer within or beneath the soil surface; W if not permanently frozen. Not used for water, ice or snow above the soil surface.",
    "high", f"{K18} p.379; FB2012 p.4-3")
add("USDA", "Wf", "layer", "Wf (permanently frozen water layer)",
    "Water layer within or beneath the soil that is permanently frozen (an ice layer). No ice-content threshold is given.",
    "high", f"{K18} p.379; FB2012 p.4-3")

# ---------------------------------------------------------------- USDA transitional / combination / conventions
add("USDA", "AB", "transitional", "Transitional horizon (pattern XY, e.g. AB, EB, BE, BC)",
    "Two capital letters: horizon dominated by the properties of the first master horizon with subordinate properties of the second.",
    "low", f"{K18} p.379")
add("USDA", "OA", "transitional", "OA transitional horizon",
    "Transitional between O and A (dominantly O). Attested in KST sample sequences of Gelisols (Glacic Histoturbel Oi-OA-Bjjg-Wf-Cgf).",
    "high", f"{K18} p.379, p.384")
add("USDA", "B/C", "transitional", "Combination horizon (pattern X/Y, e.g. E/B, B/E, B/C)",
    "Two distinct, recognizable parts with properties of two master horizons; first letter = part with the greater volume.",
    "medium", f"{K18} p.379")
add("USDA", "2", "convention", "Numerical prefix (lithologic discontinuity)",
    "Arabic-numeral prefix before A, V, E, B, C, R marking a change in parent material or age; material 1 is not numbered. "
    "Discontinuities between kinds of layers in organic soils are not identified.", "low", f"{K18} p.382-383")
add("USDA", "1", "convention", "Numerical suffix (vertical subdivision)",
    "Arabic numerals after all letters subdivide a horizon (Bt1, Bt2); numbering restarts when any letter changes; sampling "
    "subdivisions add a second digit (Bt21, Bt22).", "low", f"{K18} p.382")
add("USDA", "′", "convention", "Prime symbol",
    "Added after the master letter of the lower of two horizons with identical designations separated by other horizons (E, E′).",
    "low", f"{K18} p.383")
add("USDA", "^", "convention", "Caret prefix (human-transported material)",
    "Prefix to master designations for horizons formed in human-transported material (^A, ^C).", "low", f"{K18} p.383-384")

# ---------------------------------------------------------------- USDA suffixes (complete list, KST 2022 pp.379-382)
S = [
    ("a", "Highly decomposed organic material", "With O: rubbed fiber content <17% by volume (sapric-like).", "high", "O", "p.379"),
    ("b", "Buried genetic horizon", "Identifiable buried horizon with genetic features formed before burial; not used to separate surface organic "
     "horizons from underlying mineral horizons; in organic soils only if buried by mineral material.", "medium", "", "p.379"),
    ("c", "Concretions or nodules", "Significant accumulation of pedogenically cemented concretions/nodules (Fe, Al, Mn, Ti; not silica, "
     "carbonates, gypsum or soluble salts).", "low", "", "p.379"),
    ("co", "Coprogenous earth", "Limnic layer of coprogenous earth (sedimentary peat); L only.", "medium", "L", "p.379"),
    ("d", "Physical root restriction", "Noncoherent, root-restricting dense layer in natural or human-made material (dense till, plowpan).",
     "low", "", "p.379"),
    ("di", "Diatomaceous earth", "Limnic layer of diatomaceous earth; L only.", "medium", "L", "p.379"),
    ("e", "Organic material of intermediate decomposition", "With O: rubbed fiber content 17 to <40% by volume (hemic-like).", "high",
     "O", "p.380"),
    ("f", "Frozen soil or water", "Horizon or layer contains permanent ice. Not used for seasonally frozen layers or for dry permafrost.",
     "high", "", "p.380"),
    ("ff", "Dry permafrost", "Horizon continually colder than 0 °C without enough ice to be ice-cemented; not used if warmer than 0 °C at "
     "any time of year.", "high", "", "p.380"),
    ("g", "Strong gleying", "Iron reduced and removed, or preserved reduced by stagnant saturation; mostly chroma <=2. Bg implies other "
     "pedogenic change; gleying alone = Cg. Not for geogenic low chroma.", "high", "", "p.380"),
    ("h", "Illuvial accumulation of organic matter", "With B: illuvial dispersible humic material coating grains, moist value and chroma "
     "<=3 (Bhs if complexed with Fe/Al).", "medium", "B", "p.380"),
    ("i", "Slightly decomposed organic material", "With O: rubbed fiber content >=40% by volume (fibric-like).", "high", "O", "p.380"),
    ("j", "Accumulation of jarosite", "Jarosite (K-Fe hydroxy sulfate), product of pyrite oxidation in acid sulfate soils.", "low", "",
     "p.380"),
    ("jj", "Evidence of cryoturbation", "Irregular and broken horizon boundaries, sorted rock fragments, organic bodies and broken layers "
     "within/between mineral layers, most commonly at the active-layer/permafrost contact.", "high", "", "p.380"),
    ("k", "Accumulation of secondary carbonates", "Visible pedogenic CaCO3, <50% by volume.", "low", "", "p.380"),
    ("kk", "Engulfment by secondary carbonates", "Soil fabric plugged by pedogenic carbonate (>=50% by volume; stage III or higher).",
     "low", "", "p.380"),
    ("m", "Pedogenic cementation", ">=90% continuous or nearly continuous pedogenic cementation, root-restrictive; agent may be added "
     "(kkm, qm, sm, yym, zm). Explicitly not used for permanently frozen layers impregnated by ice.", "medium", "", "p.380"),
    ("ma", "Marl", "Limnic layer of marl; L only.", "low", "L", "p.380"),
    ("n", "Accumulation of sodium", "Accumulation of exchangeable sodium (no threshold given).", "low", "", "p.380"),
    ("o", "Residual accumulation of sesquioxides", "Residual accumulation of sesquioxides.", "low", "", "p.381"),
    ("p", "Tillage or other disturbance", "Mechanical disturbance, pasturing or similar (Op, Ap; a disturbed mineral horizon is Ap).",
     "low", "", "p.381"),
    ("q", "Accumulation of silica", "Accumulation of secondary silica.", "low", "", "p.381"),
    ("r", "Weathered or soft bedrock", "With C: bedrock of moderately coherent or less rupture resistance (Cr), e.g. weathered igneous rock, "
     "partly consolidated sandstone.", "medium", "C", "p.381"),
    ("s", "Illuvial accumulation of metals complexed with organic matter", "With B: illuvial organo-metal (Fe, Al) complexes, moist value "
     "or chroma >3.", "medium", "B", "p.381"),
    ("se", "Presence of sulfides", "Sulfides in mineral or organic horizons, typically dark and in permanently saturated coastal settings.",
     "low", "", "p.381"),
    ("ss", "Presence of slickensides", "Pedogenic slickensides from clay swelling and shear failure.", "low", "", "p.381"),
    ("t", "Accumulation of silicate clay", "Silicate clay accumulated by illuviation (coatings, lamellae, bridges).", "low", "", "p.381"),
    ("u", "Human-manufactured materials (artifacts)", "Presence of artifacts.", "low", "", "p.381"),
    ("v", "Plinthite", "Iron-rich, humus-poor, firm reddish material that hardens irreversibly on exposure.", "low", "", "p.381"),
    ("w", "Development of color or structure", "With B only: color and/or structure development with little or no illuvial accumulation; "
     "not used for transitional horizons.", "medium", "B", "p.381"),
    ("x", "Fragipan character", "Genetically developed firm, brittle layer, commonly with higher bulk density; partly root-restrictive.",
     "low", "", "p.381"),
    ("y", "Accumulation of gypsum", "Gypsum accumulation not dominating the horizon fabric.", "low", "", "p.381"),
    ("yy", "Dominance of horizon by gypsum", "Fabric dominated by gypsum (generally >=50% by volume).", "low", "", "p.382"),
    ("z", "Accumulation of salts more soluble than gypsum", "Accumulation of salts more soluble than gypsum.", "low", "", "p.382"),
]
FBPAGE = {"a": "4-3", "b": "4-3", "c": "4-3", "co": "4-4", "d": "4-4", "di": "4-4", "e": "4-4", "f": "4-4", "ff": "4-4",
          "g": "4-4", "h": "4-4", "i": "4-4", "j": "4-4", "jj": "4-4", "k": "4-4", "kk": "4-4", "m": "4-4"}
for code, label, d, rel, app, page in S:
    src = f"{K18} {page}"
    if code in FBPAGE:
        src += f"; FB2012 p.{FBPAGE[code]}"
    add("USDA", code, "suffix", label, d, rel, src, applies_to=app)

add("USDA", "f-last", "convention", "Suffix order rule for f",
    "If f is used with other suffixes it is written last (e.g. Cdgf), except that b (buried) is always last.", "high",
    f"{K18} p.382")
add("USDA", "@", "convention", "@ (not a USDA symbol)",
    "Not defined in KST 2022 ch.18 nor in Field Book v3.0 (searched: no occurrence other than an e-mail address). Treat '@' in a USDA-"
    "labelled description as a foreign (FAO 2006 / WRB) symbol.", "high", "KST2022 ch.18 pp.377-384 (absence checked); FB2012 (absence checked)")

# ---------------------------------------------------------------- USDA designations attested or composed by the rules
for code, d, src in [
    ("Oi", "O horizon of slightly decomposed organic material (>=40% rubbed fiber).", f"{K18} p.380, p.384"),
    ("Oe", "O horizon of intermediate decomposition (17 to <40% rubbed fiber).", f"{K18} p.380, p.384"),
    ("Oa", "O horizon of highly decomposed organic material (<17% rubbed fiber).", f"{K18} p.379, p.384"),
    ("Oef", "Hemic-like O horizon containing permanent ice (attested: Typic Hemistel Oi-Oe-Oef).", f"{K18} p.384"),
    ("Bjjg", "Cryoturbated, strongly gleyed B horizon (attested: Glacic Histoturbel, Typic Aquiturbel).", f"{K18} p.384"),
    ("Cjjg", "Cryoturbated, strongly gleyed C layer (attested: Typic Aquiturbel).", f"{K18} p.384"),
    ("Cjjgf", "Cryoturbated, gleyed C layer with permanent ice (attested: Typic Aquiturbel).", f"{K18} p.384"),
    ("Cgf", "Gleyed C layer with permanent ice (attested: Glacic Histoturbel).", f"{K18} p.384"),
    ("Cf", "C layer containing permanent ice (composed by rules; f written last).", f"{K18} p.380, p.382"),
    ("Cff", "C layer in dry permafrost (composed by rules).", f"{K18} p.380"),
    ("Bw", "B horizon with color/structure development only.", f"{K18} p.381"),
    ("Bg", "Strongly gleyed B horizon with other pedogenic change.", f"{K18} p.380"),
    ("Cg", "C layer whose only pedogenic change is strong gleying.", f"{K18} p.380"),
]:
    add("USDA", code, "designation", code, d, "high", src)

# ---------------------------------------------------------------- USDA diagnostics
add("USDA", "organic soil materials", "diagnostic", "Organic soil materials",
    "Soil material with >=12% organic carbon by weight (13th ed.; earlier editions used a 12-18% sliding scale for wet soils).",
    "high", "KST2022 ch.2 p.7, p.9")
add("USDA", "fibric soil materials", "diagnostic", "Fibric soil materials",
    "Organic soil materials with >=3/4 fibers after rubbing, or >=2/5 fibers plus a light sodium-pyrophosphate colour.",
    "high", "KST2022 ch.3 p.40")
add("USDA", "hemic soil materials", "diagnostic", "Hemic soil materials",
    "Organic soil materials intermediate in decomposition between fibric and sapric.", "high", "KST2022 ch.3 p.40")
add("USDA", "sapric soil materials", "diagnostic", "Sapric soil materials",
    "Most decomposed organic soil materials; rubbed fiber content <1/6 by volume (plus further criteria).", "high", "KST2022 ch.3 p.40")
add("USDA", "histic epipedon", "diagnostic", "Histic epipedon",
    "Organic soil material at/near the surface saturated >=30 days cumulative and reduced in normal years (or drained), generally "
    "20-60 cm (Sphagnum or very low bulk density) or 20-40 cm thick; or a mixed Ap with >=8% OC.", "high", "KST2022 ch.3 p.14")
add("USDA", "cryoturbation", "diagnostic", "Cryoturbation",
    "Frost churning: mixing of the soil matrix giving irregular or broken horizons, involutions, organic matter on the permafrost "
    "table, oriented rock fragments, silt caps.", "high", "KST2022 ch.3 p.43")
add("USDA", "gelic materials", "diagnostic", "Gelic materials",
    "Mineral or organic soil materials with evidence of cryoturbation and/or ice segregation in the active layer and/or upper "
    "permafrost (ice lenses, vein ice, segregated ice crystals, ice wedges).", "high", "KST2022 ch.3 p.44")
add("USDA", "glacic layer", "diagnostic", "Glacic layer",
    "Massive ice or ground ice (lenses or wedges), >=30 cm thick, with >=75% visible ice.", "high", "KST2022 ch.3 p.44")
add("USDA", "permafrost", "diagnostic", "Permafrost",
    "Thermal condition: material remains below 0 °C for 2 or more years in succession; may be ice-impregnated or dry.",
    "high", "KST2022 ch.3 p.46-47")
add("USDA", "anhydrous conditions", "diagnostic", "Anhydrous conditions",
    "Moisture condition of very cold deserts and other permafrost areas (often dry permafrost): very low precipitation and moisture.",
    "medium", "KST2022 ch.3 p.33")
add("USDA", "gelic STR", "diagnostic", "Gelic soil temperature regime",
    "Mean annual soil temperature at or below 0 °C (Gelic suborders and great groups) or 1 °C or lower (Gelisols), at 50 cm or at a "
    "densic/lithic/paralithic contact (wording as printed).", "high", "KST2022 ch.3 p.49")
add("USDA", "cryic STR", "diagnostic", "Cryic soil temperature regime",
    "Mean annual soil temperature between 0 and 8 °C WITHOUT permafrost, with cool summers. NOT the WRB Cryic qualifier.",
    "high", "KST2022 ch.3 p.49")

# ---------------------------------------------------------------- USDA taxa
add("USDA", "Gelisols", "order", "Gelisols",
    "Soils with permafrost within 100 cm of the surface, or gelic materials within 100 cm and permafrost within 200 cm. First in the "
    "key to orders.", "high", "KST2022 ch.4 p.67; ch.9 p.189")
for code, d, pg in [
    ("Histels", "Gelisols dominated by organic soil materials (e.g. >=80% of the volume to 50 cm or to a glacic layer or contact).", "p.189"),
    ("Turbels", "Other Gelisols with one or more horizons showing cryoturbation (irregular/broken boundaries, involutions, organic "
     "matter on the permafrost, ice or sand wedges, oriented rock fragments).", "p.189"),
    ("Orthels", "Other Gelisols (no cryoturbated horizons as defined for Turbels).", "p.189"),
]:
    add("USDA", code, "suborder", code, d, "high", f"KST2022 ch.9 {pg}")
GG = [
    ("Folistels", "Histels", "Histels saturated <30 cumulative days in normal years (not drained).", "p.189"),
    ("Glacistels", "Histels", "Other Histels saturated >=30 days with a glacic layer within 100 cm and <3/4 Sphagnum fibers.", "p.189"),
    ("Fibristels", "Histels", "Other Histels with fibric materials thickest to 50 cm (or contact).", "p.189"),
    ("Hemistels", "Histels", "Other Histels with hemic materials thickest to 50 cm (or contact).", "p.189"),
    ("Sapristels", "Histels", "Other Histels.", "p.189"),
    ("Historthels", "Orthels", "Orthels with a histic epipedon.", "p.191"),
    ("Aquorthels", "Orthels", "Other Orthels with redox depletions (chroma <=2) within 50 cm and aquic conditions.", "p.191"),
    ("Anhyorthels", "Orthels", "Other Orthels with anhydrous conditions.", "p.191"),
    ("Mollorthels", "Orthels", "Other Orthels with a mollic epipedon.", "p.191"),
    ("Umbrorthels", "Orthels", "Other Orthels with an umbric epipedon.", "p.191"),
    ("Argiorthels", "Orthels", "Other Orthels with an argillic horizon within 100 cm.", "p.191"),
    ("Psammorthels", "Orthels", "Other Orthels with <35% rock fragments and loamy fine sand or coarser texture in the control section.", "p.191"),
    ("Haplorthels", "Orthels", "Other Orthels.", "p.191"),
    ("Histoturbels", "Turbels", "Turbels with, in >=30% of the pedon, >40% organic soil materials to 50 cm meeting histic saturation.", "p.195"),
    ("Aquiturbels", "Turbels", "Other Turbels with redox depletions (chroma <=2) within 50 cm and aquic conditions.", "p.195"),
    ("Anhyturbels", "Turbels", "Other Turbels with anhydrous conditions.", "p.195"),
    ("Molliturbels", "Turbels", "Other Turbels with a mollic epipedon.", "p.195"),
    ("Umbriturbels", "Turbels", "Other Turbels with an umbric epipedon.", "p.195"),
    ("Psammoturbels", "Turbels", "Other Turbels with <35% rock fragments and loamy fine sand or coarser texture in the control section.", "p.195-196"),
    ("Haploturbels", "Turbels", "Other Turbels.", "p.196"),
]
for code, sub, d, pg in GG:
    add("USDA", code, "great_group", code, f"[{sub}] {d}", "high", f"KST2022 ch.9 Key to Great Groups {pg}")
for code, d, pg in [("Cryofibrists", "Fibrists with a cryic soil temperature regime (cold, NO permafrost).", "p.199"),
                    ("Cryofolists", "Folists with a cryic soil temperature regime (cold, NO permafrost).", "p.200"),
                    ("Cryohemists", "Hemists with a cryic soil temperature regime (cold, NO permafrost).", "p.201"),
                    ("Cryosaprists", "Saprists with a cryic soil temperature regime (cold, NO permafrost).", "p.202")]:
    add("USDA", code, "great_group", code, "[Histosols] " + d, "medium", f"KST2022 ch.10 {pg}")

# ---------------------------------------------------------------- WRB 2022 master symbols (Annex 3, Table 10.1, p.225)
A3 = "WRB2022 Annex 3"
for code, etype, label, d, rel in [
    ("H", "master_horizon", "H (peat / saturated organic) layer",
     "Organic (or organotechnic, with u) layer, not litter, saturated >30 consecutive days in most years or drained; peat or organic limnic layer.", "high"),
    ("O", "master_horizon", "O (non-saturated organic) horizon",
     "Organic (or organotechnic, with u) horizon, not litter, saturated <=30 consecutive days in most years and not drained.", "high"),
    ("A", "master_horizon", "A horizon",
     "Mineral horizon at the mineral soil surface (or buried) with organic matter at least partly modified in situ and >=50% soil "
     "structure; cultivated layers are A.", "medium"),
    ("E", "master_horizon", "E horizon", "Mineral horizon that lost Fe, Al and/or Mn species, clay minerals or organic matter by "
     "downward (vertical or lateral) movement.", "low"),
    ("B", "master_horizon", "B horizon", "Mineral horizon formed (at least originally) below A or E, rock structure <50%, with "
     "structure formation, clay/oxide formation, illuvial accumulation, or removal of carbonates/gypsum.", "medium"),
    ("C", "master_horizon", "C layer", "Mineral layer, unconsolidated or consolidated but more fractured than R, without soil "
     "formation meeting A/E/B criteria.", "high"),
    ("R", "layer", "R layer", "Consolidated rock not slaking in water within 24 h, fractures <10% by volume, not a cemented soil horizon.",
     "medium"),
    ("I", "layer", "I (ice) layer", ">=75% ice by volume (whole soil), permanent, below an H, O, A, E, B or C layer. Takes no suffixes.", "high"),
    ("W", "layer", "W (water) layer", "Permanent water above the soil surface or between layers; may be seasonally frozen. Takes no suffixes.",
     "high"),
]:
    add("WRB", code, etype, label, d, rel, f"{A3} Table 10.1 p.225")

# ---------------------------------------------------------------- WRB 2022 suffixes (Annex 3, Table 10.2, pp.226-228)
W = [
    ("a", "Advanced decomposition", "Organic material: after gentle rubbing <=1/6 of the volume is recognizable dead plant tissue.", "high", "H, O", "p.226"),
    ("b", "Buried horizon", "Horizon formed first and then buried by mineral material.", "medium", "H, O, A, E, B", "p.226"),
    ("c", "Concretions and/or nodules", "Only after a suffix naming the accumulated substance (k, q, v, y).", "low", "", "p.226"),
    ("d", "Drained", "Drained organic layer.", "medium", "H", "p.226"),
    ("e", "Intermediate decomposition (H, O)", "Organic material: after gentle rubbing >1/6 and <=2/3 recognizable dead plant tissue.", "high", "H, O", "p.226"),
    ("e", "Saprolite (C)", "Saprolite.", "low", "C", "p.226"),
    ("f", "Permafrost", "Permafrost (covers ice-bearing and dry permafrost; cf. Field Guide Table 8.82).", "high", "H, O, A, E, B, C", "p.226"),
    ("g", "Stagnic pattern", "Fe/Mn oxides concentrated inside aggregates and lost from aggregate surfaces (A, B, C), or lateral loss of "
     "Fe/Mn with pale colours >=50% (E); transport in reduced form. NOT USDA strong gleying.", "medium", "A, B, C; E", "p.226"),
    ("h", "Organic matter", "Significant organic matter: in A modified in situ, in B mainly illuvial, in C part of the parent material.",
     "medium", "A, B, C", "p.226"),
    ("i", "Initial decomposition (H, O)", "Organic material: after gentle rubbing >2/3 recognizable dead plant tissue.", "high", "H, O", "p.226"),
    ("i", "Slickensides (B)", "Slickensides and/or wedge-shaped aggregates.", "low", "B", "p.226"),
    ("j", "Jarosite/schwertmannite", "Accumulation of jarosite and/or schwertmannite.", "low", "H, O, A, E, B, C", "p.226"),
    ("k", "Secondary carbonates", "Secondary carbonates visible when moist and/or CaCO3 equivalent >=5% (absolute) above an underlying "
     "layer without lithic discontinuity.", "low", "H, O, A, E, B, C", "p.227"),
    ("l", "Capillary (gleyic) pattern", "Fe/Mn accumulated at aggregate surfaces by upward capillary water, reduced inside aggregates.",
     "high", "H, A, B, C", "p.227"),
    ("m", "Pedogenic cementation", ">=50% of volume at least moderately cemented; only after the suffix naming the cementing agent.",
     "low", "", "p.227"),
    ("n", "Sodium", "Exchangeable sodium percentage >=6%.", "low", "E, B, C", "p.227"),
    ("o", "Residual oxides", "Residual accumulation of large amounts of pedogenic oxides in strongly weathered horizons.", "low", "B", "p.227"),
    ("p", "Cultivation", "Modified by cultivation (e.g. ploughing); cultivated mineral layers are A.", "low", "H, O, A", "p.227"),
    ("q", "Secondary silica", "Accumulation of secondary silica.", "low", "A, E, B, C", "p.227"),
    ("r", "Strong reduction", "Strong reduction. NOT USDA r (weathered bedrock).", "high", "A, E, B, C", "p.227"),
    ("s", "Sesquioxides", "Fe oxides, Mn oxides and/or Al accumulated by vertical illuviation from above.", "medium", "B, C", "p.227"),
    ("t", "Clay illuviation", "Accumulation of clay minerals by illuviation.", "low", "B, C", "p.227"),
    ("u", "Artefacts", "Containing or consisting of artefacts.", "low", "H, O, A, E, B, C, R", "p.227"),
    ("v", "Plinthite", "Plinthite.", "low", "B, C", "p.227"),
    ("w", "Weathering", "Formation of soil aggregate structure and/or oxides and/or clay minerals.", "medium", "B", "p.227"),
    ("x", "Fragic", "Firm, brittle aggregates that roots cannot enter.", "low", "E, B, C", "p.228"),
    ("y", "Secondary gypsum", "Accumulation of secondary gypsum.", "low", "A, E, B, C", "p.228"),
    ("z", "Readily soluble salts", "Presence of readily soluble salts.", "low", "H, O, A, E, B, C", "p.228"),
    ("@", "Cryogenic alteration", "Cryogenic alteration (cf. Field Guide Table 8.81: ice wedge, ice lens, disrupted boundary, organic/mineral "
     "involutions, coarse/fine separation). Written last together with f and b (@b, fb).", "high", "H, O, A, E, B, C", "p.228"),
    ("α", "Primary carbonates", "Presence of primary carbonates.", "low", "H, A, E, B, C, R", "p.228"),
    ("β", "Low bulk density", "Bulk density <=0.9 kg dm-3.", "low", "B", "p.228"),
    ("γ", "Volcanic glass", ">=5% (grain count) volcanic glass in the >0.02-2 mm fraction.", "low", "H, O, A, E, B, C", "p.228"),
    ("δ", "Dense", "High bulk density (not cementation, not fragic, not retic) so that roots enter only along cracks.", "low", "A, E, B, C", "p.228"),
    ("λ", "Limnic", "Deposited in a body of water (limnic).", "medium", "H, A, C", "p.228"),
    ("ρ", "Relict", "Relict feature; only after the suffix it qualifies (g, k, l, p, r, @); e.g. @ρ = relict cryogenic alteration.", "high", "", "p.228"),
    ("σ", "Permanent saturation", "Permanent water saturation without redoximorphic features.", "medium", "A, E, B, C", "p.228"),
    ("τ", "Human-transported natural material", "Human-transported natural material.", "low", "H, O, A, B, C", "p.228"),
    ("φ", "Lateral flow pattern", "Fe/Mn accumulated by lateral subsurface flow with subsequent oxidation.", "low", "A, B, C", "p.228"),
]
for code, label, d, rel, app, page in W:
    add("WRB", code, "suffix", label, d, rel, f"{A3} Table 10.2 {page}", applies_to=app)
add("WRB", "suffix-order", "convention", "Suffix order rules",
    "c/m/ρ follow the suffix they qualify; i, e, a first in H and O; @, f and b written last; otherwise by dominance (Btng, Btgb).",
    "high", f"{A3} p.228-229")
add("WRB", "AhBw", "transitional", "Superimposed transitional layer (pattern, e.g. AhBw, BwC)",
    "Master symbols of superimposed layers concatenated, dominant first, each followed by its own suffixes; a suffix applying to both "
    "follows the first master (AhkBw).", "low", f"{A3} 10.3 p.229")
add("WRB", "Bt/E", "transitional", "Layer with distinct parts (pattern X/Y)",
    "Masters joined by slash, dominant first, for distinct, separate parts in the same depth range. H, O, I and R combine only by slash; "
    "W never combines.", "medium", f"{A3} 10.3 p.229")
add("WRB", "2", "convention", "Stratum prefix",
    "Figures before the designation mark strata (lithic discontinuities) from the second stratum on; I and W are not strata.",
    "low", f"{A3} 10.4 p.229")
add("WRB", "1", "convention", "Numbering of repeated designations",
    "Repeated identical designations get trailing figures that continue across strata (Bw1-Bw2-2Bw3).", "low", f"{A3} 10.4 p.229")
for code, d in [("Bw@", "Weathered B with cryogenic alteration (Cryosol example Oi-Ah-Bw@-Bwf-Cf)."),
                ("Bwf", "Weathered B in permafrost."), ("Cf", "C layer in permafrost."),
                ("Hef", "Peat of intermediate decomposition in permafrost (Histosol example Hi-Hef-Haf-Cf)."),
                ("Haf", "Peat of advanced decomposition in permafrost."), ("Ah", "A horizon with organic matter (standard WRB topsoil)."),
                ("Oi", "Non-saturated organic horizon of initial decomposition (Cryosol example Oi-Oe-Ah-Cf).")]:
    add("WRB", code, "designation", code, d, "high", f"{A3} 10.5 p.230")

# ---------------------------------------------------------------- WRB diagnostics, field codes, RSGs, qualifiers
add("WRB", "cryic horizon", "diagnostic", "Cryic horizon",
    "Perennially frozen soil horizon (mineral or organic), >=5 cm thick, for >=2 consecutive years either with massive ice, ice "
    "cementation or visible ice crystals, or <0 °C with too little water for visible ice. A soil horizon, so not in continuous rock.",
    "high", "WRB2022 3.1.8 p.42")
add("WRB", "histic horizon", "diagnostic", "Histic horizon",
    "Organic material saturated >=30 consecutive days in most years (or drained), >=10 cm thick.", "high", "WRB2022 3.1.15 p.48")
add("WRB", "folic horizon", "diagnostic", "Folic horizon",
    "Organic material saturated <30 consecutive days in most years and not drained, >=10 cm thick.", "high", "WRB2022 3.1.12 p.46")
add("WRB", "organic material", "diagnostic", "Organic material",
    ">=20% soil organic carbon (plus criteria on dead plant residues); litter layers excluded.", "high", "WRB2022 3.3.13 p.91")
add("WRB", "cryogenic alteration", "diagnostic", "Evidence of cryogenic alteration",
    "Cryoturbation, frost heave, cryogenic sorting, thermal cracking, ice segregation, patterned ground etc. (Cryosols key criterion 2).",
    "high", "WRB2022 ch.4 Key p.98")
for code, lab in [("IW", "Ice wedge"), ("IL", "Ice lens"), ("DB", "Disrupted lower layer boundary"),
                  ("OI", "Organic involutions in a mineral layer"), ("MI", "Mineral involutions in an organic layer"),
                  ("CF", "Separation of coarse material and fine material"), ("OT", "Other"), ("NO", "None")]:
    add("WRB", code, "field_code", f"Cryogenic alteration: {lab}",
        "Field Guide code for a cryogenic-alteration feature; up to three per layer with % of exposed area.", "high",
        "WRB2022 Annex 1 8.4.34 Table 8.81 p.208")
for code, lab in [("I", "Massive ice, cementation by ice or readily visible ice crystals"),
                  ("T", "Soil temperature <0 °C and insufficient water for readily visible ice crystals"), ("N", "No permafrost")]:
    add("WRB", f"PF:{code}", "field_code", f"Layer with permafrost: {lab}",
        "Field Guide code (Table 8.82) recorded per layer; permafrost = condition held continuously >=2 consecutive years. The table code "
        "is a bare letter; 'PF:' prefix added here to avoid a clash with master symbol I.", "high", "WRB2022 Annex 1 8.4.34 Table 8.82 p.208")
add("WRB", "Cryosols", "reference_group", "Cryosols",
    "Soils (not keyed out as Histosols, Anthrosols or Technosols) with a cryic horizon starting <=100 cm, or <=200 cm with evidence of "
    "cryogenic alteration within 100 cm.", "high", "WRB2022 ch.4 Key p.98")
add("WRB", "Histosols", "reference_group", "Histosols",
    "Soils with thick organic material (e.g. combined >=40 cm or >=60 cm within 100 cm, or >=10 cm directly over ice, continuous rock "
    "or technic hard material). First in the WRB key, i.e. before Cryosols.", "high", "WRB2022 ch.4 Key p.95")
Q = [
    ("Cryic", "cy", "Cryic horizon starting <=100 cm, or <=200 cm with cryogenic alteration in some layer <=100 cm. Principal in Histosols. "
     "NOT the USDA cryic soil temperature regime.", "p.131"),
    ("Gelic", "ge", "Layer <0 °C for >=2 consecutive years starting <=200 cm, without qualifying for Cryic.", "p.135"),
    ("Glacic", "gc", "Layer >=30 cm thick, starting <=100 cm, with >=75% ice by volume (whole soil). Principal in Cryosols; not listed "
     "for Histosols.", "p.135"),
    ("Turbic", "tu", "Features of cryogenic alteration within 100 cm and above a cryic horizon OR above a seasonally frozen layer.", "p.150"),
    ("Relictiturbic", "rb", "Cryogenic-alteration features within 100 cm caused by past frost action.", "p.150"),
    ("Gelistagnic", "gt", "Temporary water saturation caused by a frozen layer.", "p.135"),
    ("Reductaquic", "ra", "Above a cryic horizon a layer >=25 cm thick starting <=75 cm, saturated during thaw with reducing conditions "
     "at some time (Cryosols only).", "p.144-145"),
    ("Oxyaquic", "oa", "Layer >=25 cm thick starting <=75 cm saturated >=20 consecutive days, without gleyic or stagnic properties within 100 cm.",
     "p.143"),
    ("Histic", "hi", "Histic horizon at the surface (or below a thin mulmic or folic-type layer).", "p.136"),
    ("Folic", "fo", "Folic horizon starting at the soil surface.", "p.134"),
    ("Fibric", "fi", "Organic material with >2/3 recognizable dead plant tissue after rubbing in >=30 cm within 100 cm (Histosols: "
     "weighted average).", "p.134"),
    ("Hemic", "hm", "As Fibric but >1/6 and <=2/3 recognizable dead plant tissue.", "p.136"),
    ("Sapric", "sa", "As Fibric but <=1/6 recognizable dead plant tissue.", "p.146"),
    ("Dorsic", "ds", "In Cryosols: cryic horizon starting >100 cm.", "p.131"),
    ("Leptic", "le", "Continuous rock starting <=100 cm.", "p.139"),
    ("Protic", "pr", "No soil horizon development except a possible cryic horizon.", "p.144"),
    ("Haplic", "ha", "No other principal qualifier of the RSG applies.", "p.136"),
    ("Mollic", "mo", "Having a mollic horizon.", "p.141"),
    ("Umbric", "um", "Having an umbric horizon.", "p.150"),
    ("Luvic", "lv", "Argic horizon <=100 cm with high-activity clay and Al not dominating the exchange complex.", "p.140"),
    ("Alic", "al", "Argic horizon <=100 cm with high-activity clay and exchangeable Al dominant.", "p.128"),
    ("Arenic", "ar", "Mineral material of sand or loamy sand texture in specified thickness within 100 cm (supplementary).", "p.128"),
    ("Coarsic", "cs", "<20% fine earth plus dead plant residues averaged over 75 cm (or to a limiting layer).", "p.130"),
    ("Yermic", "ye", "Having yermic properties (desert pavement and/or vesicular, platy surface layer).", "p.151"),
]
for name, abbr, d, pg in Q:
    add("WRB", name, "qualifier", f"{name} ({abbr})", d, "high" if name in ("Cryic", "Gelic", "Glacic", "Turbic", "Relictiturbic",
        "Gelistagnic", "Reductaquic", "Dorsic", "Protic") else "medium", f"WRB2022 ch.5 {pg}")

# ---------------------------------------------------------------- FAO 2006
F5 = "FAO2006 ch.5"
for code, etype, label, d, rel, pg in [
    ("H", "master_horizon", "H horizon or layer", "Organic layer (undecomposed or partly decomposed) saturated for prolonged periods or drained.", "high", "p.67"),
    ("O", "master_horizon", "O horizon or layer", "Organic litter layer not saturated for prolonged periods.", "high", "p.68"),
    ("A", "master_horizon", "A horizon", "Mineral surface horizon with humified organic matter, cultivation effects or surface-process morphology.", "medium", "p.68"),
    ("E", "master_horizon", "E horizon", "Mineral horizon with loss of silicate clay, Fe, Al.", "low", "p.68-69"),
    ("B", "master_horizon", "B horizon", "Subsurface horizon with pedogenic alteration below A, E, H or O.", "medium", "p.69"),
    ("C", "master_horizon", "C horizon or layer", "Layer little affected by pedogenesis, excluding hard bedrock.", "high", "p.69-70"),
    ("R", "layer", "R layer", "Hard bedrock (does not slake in 24 h).", "medium", "p.70"),
    ("I", "layer", "I (ice) layer", "Ice lenses and wedges with >=75% ice by volume that distinctly separate organic or mineral layers; "
     "not used in transitional designations.", "high", "p.70"),
    ("L", "layer", "L (limnic) layer", "Subaqueous limnic sediments (coprogenous earth, diatomaceous earth, marl).", "medium", "p.70"),
    ("W", "layer", "W (water) layer", "Water layers in soils or water submerging soils, permanent or tidal; (W) for tidal water.", "medium", "p.70-71"),
]:
    add("FAO2006", code, etype, label, d, rel, f"{F5} {pg}")
add("FAO2006", "AB", "transitional", "Transitional horizons (XY and X/Y)",
    "As USDA: AB, BE, BC (properties superimposed) and E/B, B/C, C/R (separate parts); CR allowed for diggable weathered bedrock; "
    "I, L and W never in transitional designations.", "low", f"{F5} p.71")
T85 = [  # Table 85, p.72 (image-checked), explanations pp.72-75
    ("a", "Highly decomposed organic material (<1/6 visible plant remains)", "H and O horizons", "high"),
    ("b", "Buried genetic horizon (mineral soils; not in organic or cryoturbated soils, not with C)", "mineral horizons, not cryoturbated", "medium"),
    ("c", "Concretions or nodules", "mineral horizons", "low"),
    ("c", "Coprogenous earth", "L horizon", "medium"),
    ("d", "Dense layer (physically root restrictive)", "mineral horizons, not with m", "low"),
    ("d", "Diatomaceous earth", "L horizon", "medium"),
    ("e", "Moderately decomposed organic material (1/6 to 2/3 visible plant remains)", "H and O horizons", "high"),
    ("f", "Frozen soil: permanent ice or perennially <0 °C; not for seasonal frost or R; dry frozen layers may be written (f)", "not in I and R horizons", "high"),
    ("g", "Stagnic conditions (seasonal surface waterlogging mottling)", "no restriction", "medium"),
    ("h", "Accumulation of organic matter (surface or illuvial)", "mineral horizons", "medium"),
    ("i", "Slickensides", "mineral horizons", "low"),
    ("i", "Slightly decomposed organic material (>2/3 visible plant remains)", "H and O horizons", "high"),
    ("j", "Jarosite accumulation", "no restriction", "low"),
    ("k", "Accumulation of pedogenetic carbonates", "no restriction", "low"),
    ("l", "Capillary fringe mottling (gleying) from ascending groundwater", "no restriction", "high"),
    ("m", "Strong cementation or induration (pedogenetic, massive)", "mineral horizons", "low"),
    ("m", "Marl", "L horizon", "low"),
    ("n", "Pedogenetic accumulation of exchangeable sodium", "no restriction", "low"),
    ("o", "Residual accumulation of sesquioxides", "no restriction", "low"),
    ("p", "Ploughing or other human disturbance", "no restriction (E, B or C as Ap)", "low"),
    ("q", "Accumulation of pedogenetic silica", "no restriction", "low"),
    ("r", "Strong reduction", "no restriction", "high"),
    ("s", "Illuvial accumulation of sesquioxides", "B horizons", "medium"),
    ("t", "Illuvial accumulation of silicate clay", "B and C horizons", "low"),
    ("u", "Urban and other human-made materials", "H, O, A, E, B and C horizons", "low"),
    ("v", "Occurrence of plinthite", "no restriction", "low"),
    ("w", "Development of colour or structure", "B horizons", "medium"),
    ("x", "Fragipan characteristics", "no restriction", "low"),
    ("y", "Pedogenetic accumulation of gypsum", "no restriction", "low"),
    ("z", "Pedogenetic accumulation of salts more soluble than gypsum", "no restriction", "low"),
    ("@", "Evidence of cryoturbation: irregular/broken boundaries, sorted rock fragments, organic matter at the active-layer/permafrost "
     "boundary; always written last (Hi@)", "no restriction", "high"),
]
for code, d, used, rel in T85:
    add("FAO2006", code, "suffix", d.split(" (")[0].split(":")[0], d, rel, f"{F5} Table 85 p.72; text p.72-75", applies_to=used)
add("FAO2006", "(f)", "convention", "Dry frozen soil (optional notation)",
    "Optional label for layers perennially below 0 °C without ice ('dry frozen soil').", "high", f"{F5} p.73")
add("FAO2006", "Hi@", "designation", "Hi@", "Cryoturbated, slightly decomposed peat layer (example given in the text).", "high", f"{F5} p.75")

# ---------------------------------------------------------------- write vocab
cols = ["code", "scheme", "element_type", "label", "definition", "permafrost_relevance", "source", "status", "applies_to"]
with open(HERE / "soil_horizon_vocab.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    w.writerows(V)

# ================================================================ crosswalk USDA -> WRB
# relation from the USDA term's point of view: broader = the WRB term is broader; narrower = the WRB term is narrower.
X = []


def x(u, wcode, rel, notes, source, level, basis):
    assert rel in ("exact", "broader", "narrower", "lossy", "no-equivalent"), rel
    X.append(dict(usda_code=u, wrb_code=wcode, relation=rel, notes=notes, source=source, level=level, basis=basis))


KS = "KST2022 ch.18"
WS = "WRB2022 Annex 3"
H = "horizon_symbol"
D = "definition_comparison"
# masters
x("O", "H", "lossy", "USDA O spans saturated and unsaturated organic layers; WRB H = saturated >30 consecutive days or drained (also organic limnic). "
  "Choose H vs O from saturation. Organic threshold differs: KST >=12% OC, WRB >=20% SOC, so some USDA O are WRB mineral (Ah).",
  f"{KS} p.377; KST2022 p.7; {WS} Table 10.1 p.225; WRB2022 p.91", H, D)
x("O", "O", "lossy", "WRB O = organic horizon saturated <=30 consecutive days and not drained. WRB excludes loose litter with >90% "
  "recognizable tissue; KST excludes only fresh/undecomposed litter (p.7), so slightly decomposed litter can be USDA Oi but WRB litter.",
  f"{KS} p.377; KST2022 p.7; {WS} p.224-225", H, D)
x("L", "Hλ", "lossy", "WRB has no L master; organic limnic layers are H (Table 10.1) and λ marks limnic deposition (H, A, C).",
  f"{KS} p.377; {WS} p.225, p.228", H, D)
x("L", "Cλ", "lossy", "Mineral limnic material (e.g. marl) would be C with λ in WRB.", f"{KS} p.377; {WS} p.228", H, D)
x("V", "", "no-equivalent", "No WRB master or suffix for vesicular horizons (vesicular pores enter WRB via yermic properties).",
  f"{KS} p.377; WRB2022 3.2.17 p.83-84", H, D)
x("A", "A", "narrower", "WRB A requires organic matter modified in situ; USDA also calls weakly humic arid surface horizons A. WRB normally "
  "adds h (Ah); USDA does not use Ah.", f"{KS} p.377-378; {WS} p.225", H, D)
x("E", "E", "broader", "WRB E also covers loss of organic matter and Mn.", f"{KS} p.378; {WS} p.225", H, D)
x("B", "B", "lossy", "Overlapping lists of pedogenic processes; USDA admits B below V or O.", f"{KS} p.378; {WS} p.225", H, D)
x("C", "C", "lossy", "Different coherence criteria; USDA Cr (soft bedrock) falls in WRB C (Ce if saprolite).", f"{KS} p.378; {WS} p.225", H, D)
x("R", "R", "lossy", "USDA: strongly coherent+; WRB: no slaking in 24 h and fractures <10% by volume.", f"{KS} p.378-379; {WS} p.225", H, D)
x("M", "Ru", "lossy", "WRB has no M; consolidated artefact layers are R with u.", f"{KS} p.379; {WS} p.225, p.227", H, D)
x("W", "W", "lossy", "USDA W = water within/beneath the soil, never above it; WRB W = permanent water above the soil surface or between "
  "layers, may be seasonally frozen; WRB W takes no suffix.", f"{KS} p.379; {WS} p.225, p.228", H, D)
x("Wf", "I", "lossy", "WRB I needs >=75% ice by volume (no thickness); USDA Wf has no ice threshold. 'Wf' is not a valid WRB designation "
  "(W takes no suffix).", f"{KS} p.379; {WS} p.225, p.228", H, D)
# transitional / conventions
x("AB", "AhBw", "lossy", "USDA writes suffixes after the letter pair (BCg); WRB writes each master with its own suffixes. Not mechanically "
  "convertible without the horizon description.", f"{KS} p.379; {WS} p.229", H, D)
x("OA", "", "no-equivalent", "WRB: H, O, I and R combine only with a slash, so OA is not a valid WRB designation (nearest: O/A, or separate layers).",
  f"{KS} p.384; {WS} p.229", H, D)
x("B/C", "B/C", "exact", "Same slash convention, dominant (greater-volume) part first.", f"{KS} p.379; {WS} p.229", H, D)
x("2", "2", "lossy", "USDA numbers discontinuities only in mineral material; WRB numbers strata incl. organic (2Heb) but not I or W.",
  f"{KS} p.382-383; {WS} p.229", H, D)
x("′", "", "no-equivalent", "WRB has no prime; repeated designations get continued trailing figures.", f"{KS} p.383; {WS} p.229", H, D)
x("^", "τ", "lossy", "USDA caret prefix = horizon formed in human-transported material; WRB τ suffix = human-transported natural material "
  "(artefacts -> u).", f"{KS} p.383-384; {WS} p.228", H, D)
# suffixes
x("a", "a", "narrower", "Near-exact: USDA rubbed fiber <17%; WRB <=1/6 (16.7%) recognizable dead plant tissue.", f"{KS} p.379; {WS} p.226", H, D)
x("b", "b", "exact", "Same concept (buried genetic horizon). Note FAO 2006 forbids b in cryoturbated soils; cryoturbated organic bodies "
  "are jj (USDA) / @ (WRB), not b. FAO 2006 forbids @ with b (p.75); WRB writes @b and fb (p.229).", f"{KS} p.379; {WS} p.226, p.229; FAO2006 p.71, p.75", H, D)
x("c", "c", "lossy", "WRB c only after k, q, v or y; USDA c excludes those substances (Fe/Mn/Al/Ti concretions).", f"{KS} p.379; {WS} p.226", H, D)
x("co", "", "no-equivalent", "No WRB suffix; express as Hλ (organic limnic).", f"{KS} p.379; {WS} p.225, p.228", H, D)
x("d", "δ", "exact", "Both = dense, root-restrictive, not cemented. FALSE FRIEND: WRB d = drained.", f"{KS} p.379; {WS} p.226, p.228", H, D)
x("di", "", "no-equivalent", "No WRB suffix; express as Hλ/Cλ.", f"{KS} p.379; {WS} p.228", H, D)
x("e", "e", "broader", "USDA 17 to <40% rubbed fiber lies inside WRB >1/6 to <=2/3. On C horizons WRB e means saprolite.", f"{KS} p.380; {WS} p.226", H, D)
x("f", "f", "broader", "USDA f = permanent ice only; WRB f = permafrost incl. dry permafrost (Field Guide code T).", f"{KS} p.380; {WS} p.226; WRB2022 p.208", H, D)
x("ff", "f", "broader", "WRB has no separate dry-permafrost suffix; record Field Guide Table 8.82 code T to keep the distinction.",
  f"{KS} p.380; {WS} p.226; WRB2022 p.208", H, D)
x("g", "r", "lossy", "USDA g = strong gleying (reduced/removed Fe). WRB r = strong reduction; WRB l = capillary (groundwater) pattern. "
  "FALSE FRIEND: WRB g = stagnic pattern.", f"{KS} p.380; {WS} p.226-227", H, D)
x("g", "l", "lossy", "Use l when the gleying is a groundwater/capillary-fringe pattern (oxides on aggregate surfaces).", f"{KS} p.380; {WS} p.227", H, D)
x("h", "h", "broader", "USDA h only illuvial in B; WRB h also in A (in situ) and C (parent material).", f"{KS} p.380; {WS} p.226", H, D)
x("i", "i", "narrower", "USDA >=40% rubbed fiber vs WRB >2/3: USDA Oi with 40-67% fibre is WRB Oe/He. On B horizons WRB i means slickensides.",
  f"{KS} p.380; {WS} p.226", H, D)
x("j", "j", "broader", "WRB j = jarosite and/or schwertmannite.", f"{KS} p.380; {WS} p.226", H, D)
x("jj", "@", "broader", "WRB @ = cryogenic alteration (also ice lenses, ice wedges, coarse/fine separation, cracks). FAO 2006 @ = cryoturbation "
  "(~ jj).", f"{KS} p.380; {WS} p.228; WRB2022 p.208; FAO2006 p.74-75", H, D)
x("k", "k", "lossy", "USDA: visible pedogenic carbonate <50%; WRB: visible when moist and/or CaCO3 equivalent >=5% above underlying layer.",
  f"{KS} p.380; {WS} p.227", H, D)
x("kk", "k", "broader", "No WRB engulfment suffix.", f"{KS} p.380; {WS} p.227", H, D)
x("m", "m", "lossy", "USDA >=90% cemented; WRB >=50% at least moderately cemented and only after the agent suffix. USDA explicitly excludes "
  "ice-cemented permafrost.", f"{KS} p.380; {WS} p.227", H, D)
x("ma", "", "no-equivalent", "No WRB suffix; express as Cλ (mineral limnic).", f"{KS} p.380; {WS} p.228", H, D)
x("n", "n", "lossy", "WRB threshold ESP >=6%; USDA gives none.", f"{KS} p.380; {WS} p.227", H, D)
x("o", "o", "narrower", "WRB: large amounts in strongly weathered horizons only.", f"{KS} p.381; {WS} p.227", H, D)
x("p", "p", "narrower", "USDA p includes pasturing/mechanical disturbance; WRB p = cultivation.", f"{KS} p.381; {WS} p.227", H, D)
x("q", "q", "exact", "Secondary silica accumulation.", f"{KS} p.381; {WS} p.227", H, D)
x("r", "e", "lossy", "USDA Cr (soft/weathered bedrock) ~ WRB Ce (saprolite) or plain C. FALSE FRIEND: WRB/FAO r = strong reduction, so "
  "'Cr' means opposite things.", f"{KS} p.381; {WS} p.226-227", H, D)
x("s", "s", "lossy", "USDA s = organo-metal complexes (value/chroma >3); WRB s = Fe/Mn oxides and/or Al by vertical illuviation (B, C).",
  f"{KS} p.381; {WS} p.227", H, D)
x("se", "", "no-equivalent", "No WRB suffix for sulfides (WRB uses the Sulfidic qualifier).", f"{KS} p.381; {WS} p.226-228", H, D)
x("ss", "i", "broader", "WRB i on B = slickensides and/or wedge-shaped aggregates.", f"{KS} p.381; {WS} p.226", H, D)
x("t", "t", "exact", "Illuvial clay accumulation.", f"{KS} p.381; {WS} p.227", H, D)
x("u", "u", "exact", "Artefacts.", f"{KS} p.381; {WS} p.227", H, D)
x("v", "v", "exact", "Plinthite.", f"{KS} p.381; {WS} p.227", H, D)
x("w", "w", "lossy", "WRB allows w combined with weakly expressed g, h, k, l, o, q, s, t, v, y (e.g. Bwt); USDA keeps w apart.",
  f"{KS} p.381-382; {WS} p.228", H, D)
x("x", "x", "exact", "Fragipan/fragic character.", f"{KS} p.381; {WS} p.228", H, D)
x("y", "y", "broader", "WRB y has no separate gypsum-dominance symbol.", f"{KS} p.381; {WS} p.228", H, D)
x("yy", "y", "broader", "No WRB yy.", f"{KS} p.382; {WS} p.228", H, D)
x("z", "z", "broader", "WRB z = presence (not accumulation) of readily soluble salts.", f"{KS} p.382; {WS} p.228", H, D)
x("@", "", "no-equivalent", "'@' is not a USDA symbol (absent from KST 2022 and Field Book v3.0). In legacy FAO 2006 data @ = cryoturbation (~ jj); in "
  "WRB 2022 @ = cryogenic alteration. Resolve by the scheme/version of the source description.",
  f"{KS} pp.377-384; FB2012; FAO2006 p.74-75; {WS} p.228", H, D)
# diagnostics
DG = "diagnostic"
x("organic soil materials", "organic material", "narrower", "KST >=12% OC; WRB >=20% SOC.", "KST2022 p.7; WRB2022 p.91", DG, D)
x("fibric soil materials", "Fibric", "lossy", "KST >=3/4 fibres (or >=2/5 + pyrophosphate test); WRB >2/3 recognizable tissue; thickness rules differ.",
  "KST2022 p.40; WRB2022 p.134", DG, D)
x("hemic soil materials", "Hemic", "lossy", "Intermediate class; boundaries follow the fibric/sapric definitions of each scheme.", "KST2022 p.40; WRB2022 p.136", DG, D)
x("sapric soil materials", "Sapric", "broader", "Near-exact: KST <1/6 fibre; WRB <=1/6 recognizable tissue.", "KST2022 p.40; WRB2022 p.146", DG, D)
x("histic epipedon", "histic horizon", "lossy", "KST >=20 cm, saturation >=30 days CUMULATIVE; WRB >=10 cm, >=30 CONSECUTIVE days.", "KST2022 p.14; WRB2022 p.48", DG, D)
x("permafrost", "cryic horizon", "narrower", "Cryic horizon is a soil horizon >=5 cm (not in continuous rock); permafrost is a thermal condition in any material.",
  "KST2022 p.46-47; WRB2022 p.42; GAL2024 p.6", DG, D)
x("gelic materials", "cryogenic alteration", "lossy", "Gelic materials = soil material with cryoturbation and/or ice segregation; WRB lists features "
  "(also frost heave, thermal cracking, patterned ground).", "KST2022 p.44; WRB2022 p.98", DG, D)
x("cryoturbation", "@", "broader", "WRB @ (cryogenic alteration) includes cryoturbation and more.", "KST2022 p.43; WRB2022 p.228", DG, D)
x("glacic layer", "Glacic", "broader", "Same 30 cm / 75% thresholds, but WRB counts all ice by volume (KST: visible ice) and the qualifier "
  "requires a start <=100 cm.", "KST2022 p.44; WRB2022 p.135", DG, D)
x("glacic layer", "I", "broader", "WRB I: >=75% ice, no thickness minimum.", "KST2022 p.44; WRB2022 p.225", DG, D)
x("anhydrous conditions", "", "no-equivalent", "No WRB diagnostic for anhydrous conditions (Yermic concerns surface features).",
  "KST2022 p.33; WRB2022 p.151", DG, D)
x("cryic STR", "", "no-equivalent", "FALSE FRIEND: KST cryic STR = no permafrost; WRB Cryic = cryic horizon (permafrost). WRB has no temperature regimes.",
  "KST2022 p.49; WRB2022 p.131", DG, D)
x("gelic STR", "Gelic", "lossy", "KST gelic STR = MAST threshold at 50 cm; WRB Gelic = layer <0 °C >=2 yr within 200 cm not meeting Cryic.",
  "KST2022 p.49; WRB2022 p.135", DG, D)
# taxa (task c)
T = "taxon"
x("Gelisols", "Cryosols", "narrower", "Published: Cryosols 'similar to Gelisols'; Histosols key before Cryosols in WRB while Gelisols key first in ST, "
  "so organic permafrost soils are Cryic Histosols and some Gelisols are WRB Leptosols.", "GAL2024 p.5-6; KST2022 p.67; WRB2022 p.95, p.98", T, "published")
x("Histels", "Cryic Histosols", "lossy", "Published at reference-group level; differing organic-material definitions (12 vs 20% OC) and "
  "thickness rules make it lossy.", "GAL2024 p.6; GLI2024 p.10", T, "published")
x("Turbels", "Turbic Cryosols", "lossy", "Own mapping. Turbic also covers alteration above a seasonally frozen layer; turbic organic soils "
  "may be Turbic (supplementary) Histosols.", "KST2022 p.189; WRB2022 p.98, p.150, p.95", T, "own")
x("Turbels", "Leptosols", "lossy", "Published (partial inclusion of Leptosols into Turbels): permafrost in rock does not make a cryic horizon.",
  "GAL2024 p.6", T, "published")
x("Orthels", "Cryosols (not Turbic)", "lossy", "Own mapping.", "KST2022 p.189; WRB2022 p.98", T, "own")
for u, wv, note in [
    ("Folistels", "Cryic Folic Histosols", "KST <30 CUMULATIVE days saturation vs WRB folic horizon <30 CONSECUTIVE days."),
    ("Glacistels", "Cryic Histosols", "Glacic is not a Histosol qualifier in WRB; Histosols criterion 2 (organic >=10 cm directly over ice) may apply."),
    ("Fibristels", "Cryic Fibric Histosols", "Fibric definitions and dominance rules differ."),
    ("Hemistels", "Cryic Hemic Histosols", "Hemic definitions and dominance rules differ."),
    ("Sapristels", "Cryic Sapric Histosols", "KST residual class (Other Histels); WRB Sapric is defined positively."),
    ("Historthels", "Histic Cryosols", "Histic epipedon (>=20 cm) vs histic horizon (>=10 cm); thick organic covers key out as Histosols in WRB."),
    ("Aquorthels", "Reductaquic Cryosols", "Or Oxyaquic Cryosols; KST uses redox depletions + aquic conditions."),
    ("Anhyorthels", "Cryosols", "No WRB qualifier for anhydrous conditions."),
    ("Mollorthels", "Mollic Cryosols", "Mollic epipedon vs mollic horizon (not compared here)."),
    ("Umbrorthels", "Umbric Cryosols", "Umbric epipedon vs umbric horizon (not compared here)."),
    ("Argiorthels", "Luvic Cryosols", "Or Alic Cryosols; argillic vs argic horizon (not compared here)."),
    ("Psammorthels", "Cryosols (Arenic)", "Arenic is supplementary; texture class sets differ."),
    ("Haplorthels", "Haplic Cryosols", "Haplic = no other principal qualifier applies."),
    ("Histoturbels", "Turbic Histic Cryosols", "Or Turbic Histosols when WRB Histosol thickness is met."),
    ("Aquiturbels", "Turbic Reductaquic Cryosols", "Or Turbic Oxyaquic Cryosols."),
    ("Anhyturbels", "Turbic Cryosols", "No WRB qualifier for anhydrous conditions."),
    ("Molliturbels", "Turbic Mollic Cryosols", ""),
    ("Umbriturbels", "Turbic Umbric Cryosols", ""),
    ("Psammoturbels", "Turbic Cryosols (Arenic)", "Arenic is supplementary."),
    ("Haploturbels", "Turbic Cryosols", "Haplic cannot be combined with Turbic."),
    ("Cryofibrists", "Fibric Histosols (not Cryic)", "Cold Histosols WITHOUT permafrost; the Cryo- prefix must not be mapped to WRB Cryic."),
    ("Cryofolists", "Folic Histosols (not Cryic)", "As above."),
    ("Cryohemists", "Hemic Histosols (not Cryic)", "As above."),
    ("Cryosaprists", "Sapric Histosols (not Cryic)", "As above."),
]:
    x(u, wv, "lossy", "Own mapping (no published great-group correlation opened). " + note,
      "KST2022 ch.9-10; WRB2022 p.95, p.98, ch.5", T, "own")

with open(HERE / "crosswalk_usda_wrb.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=["usda_code", "wrb_code", "relation", "notes", "source", "level", "basis"])
    w.writeheader()
    w.writerows(X)
print(f"vocab rows: {len(V)}; crosswalk rows: {len(X)}")
