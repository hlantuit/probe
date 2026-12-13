"""Vocabulary V4: host sediment (grain size + organic content).

REFERENCE SCHEME (one): USDA-NRCS soil texture (Soil Survey Staff), as used by the most recent Shur-school standard
(AND2026, aligned explicitly with the USDA-NRCS Field Book for Describing and Sampling Soils) - fractions sand 2-0.05 mm,
silt 0.05-0.002 mm, clay <0.002 mm; 12 texture classes + sand-size subclasses; rock-fragment modifiers; organic soil
material >=12 % organic C (KST 2022). Engineering logs in the same school (AKDOT 2010, STE2010) use ASTM/USCS and are
crosswalked. Field lithology words that are not USDA classes ('silt' meaning silty sediment, 'sandy silt', 'diamicton',
'loess-like') are captured as lithology families (HS_FAM_*) with one-to-many links to USDA classes.

Sources actually read:
  FB2012 = Schoeneberger et al. (2012) Field Book for Describing and Sampling Soils v3.0, USDA-NRCS, p. 2-36..2-38
           (texture classes + codes, rock fragment modifiers) and p. 2-45 (particle-size comparison table, read as image).
  AQP    = aqp R package 2.3.2, R/texture.R ssc_to_texcl(): class rules 'from the particle size estimator calculation
           from NASIS' (USDA-NCSS). Used for the percent boundaries of the 12 classes.
  KST2022 (organic soil material 12 % OC; fibric/hemic/sapric).
"""

# particle-size fractions, USDA (FB2012 p. 2-45). code, label, lower_mm (inclusive), upper_mm (exclusive)
USDA_FRACTIONS = [
    ("PS_CLAY_F", "fine clay", 0.0, 0.0002), ("PS_CLAY_C", "coarse clay", 0.0002, 0.002),
    ("PS_SILT_F", "fine silt", 0.002, 0.02), ("PS_SILT_C", "coarse silt", 0.02, 0.05),
    ("PS_SAND_VF", "very fine sand", 0.05, 0.1), ("PS_SAND_F", "fine sand", 0.1, 0.25), ("PS_SAND_M", "medium sand", 0.25, 0.5),
    ("PS_SAND_C", "coarse sand", 0.5, 1.0), ("PS_SAND_VC", "very coarse sand", 1.0, 2.0),
    ("PS_GRAVEL_F", "fine gravel", 2.0, 5.0), ("PS_GRAVEL_M", "medium gravel", 5.0, 20.0), ("PS_GRAVEL_C", "coarse gravel", 20.0, 76.0),
    ("PS_COBBLE", "cobbles", 76.0, 250.0), ("PS_STONE", "stones", 250.0, 600.0), ("PS_BOULDER", "boulders", 600.0, float("inf")),
]
USDA_FRACTION_GROUPS = {"clay": (0.0, 0.002), "silt": (0.002, 0.05), "sand": (0.05, 2.0), "fine_earth": (0.0, 2.0)}

# texture classes. code (ours) | FB2012 NASIS code | label | rule text (AQP ssc_to_texcl; percent of fine earth)
TEXTURE_CLASSES = [
    ("HS_TX_S", "S", "sand", "silt + 1.5*clay < 15"),
    ("HS_TX_LS", "LS", "loamy sand", "silt + 1.5*clay >= 15 and silt + 2*clay < 30"),
    ("HS_TX_SL", "SL", "sandy loam", "remaining area after all other rules (AQP default)"),
    ("HS_TX_L", "L", "loam", "7 <= clay < 27, 28 <= silt < 50, sand <= 52"),
    ("HS_TX_SIL", "SIL", "silt loam", "silt >= 50 and clay < 27, excluding silt"),
    ("HS_TX_SI", "SI", "silt", "silt >= 80 and clay < 12"),
    ("HS_TX_SCL", "SCL", "sandy clay loam", "20 <= clay < 35, silt < 28, sand > 45"),
    ("HS_TX_CL", "CL", "clay loam", "27 <= clay < 40, 20 < sand <= 45"),
    ("HS_TX_SICL", "SICL", "silty clay loam", "27 <= clay < 40, sand <= 20"),
    ("HS_TX_SC", "SC", "sandy clay", "clay >= 35, sand > 45"),
    ("HS_TX_SIC", "SIC", "silty clay", "clay >= 40, silt >= 40"),
    ("HS_TX_C", "C", "clay", "clay >= 40, sand <= 45, silt < 40"),
]
# sand-size subclasses listed in FB2012 p. 2-37 (codes only; their sand-fraction criteria were NOT read -> unverified)
TEXTURE_SUBCLASSES = [
    ("HS_TX_COS", "COS", "coarse sand", "HS_TX_S"), ("HS_TX_FS", "FS", "fine sand", "HS_TX_S"), ("HS_TX_VFS", "VFS", "very fine sand", "HS_TX_S"),
    ("HS_TX_LCOS", "LCOS", "loamy coarse sand", "HS_TX_LS"), ("HS_TX_LFS", "LFS", "loamy fine sand", "HS_TX_LS"), ("HS_TX_LVFS", "LVFS", "loamy very fine sand", "HS_TX_LS"),
    ("HS_TX_COSL", "COSL", "coarse sandy loam", "HS_TX_SL"), ("HS_TX_FSL", "FSL", "fine sandy loam", "HS_TX_SL"), ("HS_TX_VFSL", "VFSL", "very fine sandy loam", "HS_TX_SL"),
]
# rock-fragment modifiers (FB2012 p. 2-38). code, label, vol% range
FRAGMENT_MODIFIERS = [
    ("HS_RF_NONE", "no modifier", "<15"),
    ("HS_RF_X", "<size adjective> (e.g. gravelly)", "15-<35"),
    ("HS_RF_VX", "very <size adjective> (e.g. very gravelly)", "35-<60"),
    ("HS_RF_EX", "extremely <size adjective>", "60-<90"),
    ("HS_RF_LIEU", "term in lieu of texture (e.g. gravel)", ">=90 (if <10 % fine earth use the fragment size class name)"),
]
# organic material (KST 2022 ch. 2-3)
ORGANIC = [
    ("HS_ORG", "organic soil material", "organic carbon >= 17 % by weight (CSSC 1998: about 30 % organic matter; KST 2022 p. 7 uses 12 %)", "", "KST2022"),
    ("HS_ORG_FIBRIC", "fibric (peat)", "fibre content after rubbing >= 3/4 by volume (or >= 2/5 with pale pyrophosphate colour)", "HS_ORG", "KST2022"),
    ("HS_ORG_HEMIC", "hemic (mucky peat)", "intermediate between fibric and sapric", "HS_ORG", "KST2022"),
    ("HS_ORG_SAPRIC", "sapric (muck)", "fibre content after rubbing < 1/6 by volume", "HS_ORG", "KST2022"),
    ("HS_MIN", "mineral soil material", "organic carbon < 17 % by weight (CSSC 1998; KST 2022 p. 7 uses 12 %)", "", "KST2022"),
    ("HS_MIN_ORGRICH", "organic-rich mineral material (field term: 'organic silt', 'peaty silt')", "mineral material described as organic-bearing; no KST class - keep measured TOC", "HS_MIN", "PJ1963"),
]
# lithology families for field/log words (our grouping; each maps to a set of USDA classes)
LITH_FAMILIES = [
    ("HS_FAM_GRAVEL", "gravel / gravelly sediment", ">2 mm fragments dominant", ["HS_RF_LIEU", "HS_RF_EX", "HS_RF_VX"]),
    ("HS_FAM_SAND", "sand family", "sandy textures", ["HS_TX_S", "HS_TX_LS"]),
    ("HS_FAM_SILT", "silt family (field 'silt', 'sandy silt', 'clayey silt', 'loess(-like)')", "silt-dominated textures", ["HS_TX_SI", "HS_TX_SIL", "HS_TX_SICL"]),
    ("HS_FAM_LOAM", "loam family", "mixed textures", ["HS_TX_L", "HS_TX_SL", "HS_TX_SCL", "HS_TX_CL"]),
    ("HS_FAM_CLAY", "clay family", "clay-dominated textures", ["HS_TX_C", "HS_TX_SIC", "HS_TX_SC"]),
    ("HS_FAM_DIAMICTON", "diamicton / till", "poorly sorted mixture of clay to boulders (no single USDA class)", []),
    ("HS_FAM_PEAT", "peat / organic", "organic soil material", ["HS_ORG", "HS_ORG_FIBRIC", "HS_ORG_HEMIC", "HS_ORG_SAPRIC"]),
    ("HS_FAM_ORGMIN", "organic-mineral mixture (peaty silt, silty peat, 'M+P')", "interbedded or mixed mineral and organic material", ["HS_MIN_ORGRICH"]),
    ("HS_FAM_TEPHRA", "tephra / volcanic ash", "volcanic ash layer", []),
    ("HS_FAM_ROCK", "bedrock", "consolidated rock", []),
]
