"""Vocabulary V0: material type of a physical sample (top level, scope-widened brief of 2026-10-02).

Each sample record carries exactly one material_type. Ice samples additionally carry ground_ice_genetic and/or
ground_ice_form; sediment samples carry host-sediment and cryostructure terms; biological subsamples carry MIxS terms.
Definitions are short paraphrases; 'source_loc' points to the page/table actually read.
"""

MATERIAL = [
    dict(code="MAT_SED", label="sediment / mineral soil", broader="",
         definition="Unconsolidated mineral earth material (frozen or thawed) sampled for its solid phase; mineral soil material has < 17 % organic C by weight, or < 30 % organic matter where no organic C is measured (CSSC 1998; G. Hugelius, PI 2026-11-04).",
         source="CSSC1998", source_loc="ch. 16 Table 6 (17 % organic C = about 30 % organic matter)",
         notes="The organic/mineral cut differs between schemes: CSSC 1998 17 % OC, about 30 % organic matter (used here); KST 2022 12 % OC; GOST 25100-2020 3 % organic matter (mineral) / >=50 % (peat); USCS organic >=5 % (GOST App. E.3.5). Record the measured value, not only the class."),
    dict(code="MAT_ORG", label="peat / organic soil material", broader="",
         definition="Organic earth material (peat, organic-rich sediment, forest floor); organic soil material has >= 17 % organic C by weight, or >= 30 % organic matter where no organic C is measured (CSSC 1998; G. Hugelius, PI 2026-11-04).",
         source="CSSC1998", source_loc="ch. 16 Table 6 (17 % organic C = about 30 % organic matter)", notes="Fibric/hemic/sapric subdivision is in the host-sediment vocabulary (HS_ORG_*)."),
    dict(code="MAT_CORE", label="bulk frozen sample (sediment + ice, undivided)", broader="",
         definition="Frozen core section or block kept with its ice; the sample on which gravimetric/volumetric/excess ice content and cryostructure are determined.",
         source="ADC_JAGO", source_loc="Jago_2018_Moisture_content.csv (frozen core samples weighed, oven-dried 90 C 72 h)",
         notes="After thawing, its derivatives are MAT_SED/MAT_ORG (solid) and MAT_WATER_PORE (supernatant/pore water)."),
    dict(code="MAT_ICE", label="ground ice", broader="",
         definition="Sample consisting predominantly of ice (wedge, segregated, massive, buried, etc.); GOST 25100-95 calls 'ice' material with <=10 % (by volume) admixtures.",
         source="HAR1988", source_loc="'ice, ground' p. 46; GOST25100_95 section 3 definition 'Лед'",
         notes="Genetic type in ground_ice_genetic, morphology in ground_ice_form. 'Ice soil'/'ледогрунт' (iciness >0.8) is MAT_ICE with form FORM_ICE_SOIL."),
    dict(code="MAT_WATER_MELT", label="meltwater of a ground-ice sample", broader="",
         definition="Water obtained by melting an ice sample (for isotopes, ions, DOC, EC).", source="FS2010", source_loc="(generic; e.g. stable isotopes of ice, section 8)", notes=""),
    dict(code="MAT_WATER_PORE", label="pore / supernatant water of frozen sediment", broader="",
         definition="Water extracted from thawed frozen sediment (supernatant after thaw, rhizon, centrifuge, squeezing); represents pore + segregated ice of the sediment.",
         source="PJ1963", source_loc="Table I note (b): supernatant water test", notes="Record extraction method; supernatant water also gives excess ice (see ice_content)."),
    dict(code="MAT_WATER_CRYOPEG", label="cryopeg brine", broader="",
         definition="Unfrozen (cryotic) saline water/brine in a cryopeg within permafrost.", source="HAR1988", source_loc="'cryopeg' p. 22", notes="PANGAEA strings 'Cryopeg', 'Cryopegs water' (dataset 809476 family)."),
    dict(code="MAT_WATER_REF", label="reference water / ice not from permafrost", broader="",
         definition="Snow, rain, river, lake, sea water or surface ice sampled as isotopic/chemical reference next to permafrost samples.",
         source="", source_loc="observed in PANGAEA ground-ice datasets (e.g. 'Snow', 'Rain', 'River water', 'Icing')",
         notes="Not a permafrost sample; keep only as linked reference. Buried icing/lake ice IN permafrost is MAT_ICE (GEN_BUR_*)."),
    dict(code="MAT_GAS_ICE", label="gas trapped in ground ice", broader="",
         definition="Gas released from bubbles/inclusions of an ice sample (melt-extraction or crushing).",
         source="FS2010", source_loc="section 8 (gas composition of ice used to infer ice type)", notes=""),
    dict(code="MAT_GAS_PORE", label="pore / headspace gas of permafrost sediment", broader="",
         definition="Gas contained in or released from frozen or thawed sediment (headspace, pore gas).", source="", source_loc="brief (gas family)", notes=""),
    dict(code="MAT_ROCK", label="bedrock (frozen or unfrozen)", broader="",
         definition="Consolidated rock; ice occurs in joints/bedding (rock cryotextures: GOST R 58325 Table G.2).", source="FS2010", source_loc="section 5; GOSTR58325 Table Г.2", notes=""),
    dict(code="MAT_REMAINS", label="macro-remains picked from permafrost", broader="",
         definition="Wood, plant macrofossils, roots, bone, teeth, insects, etc. removed from the sediment matrix; typical dated material.",
         source="", source_loc="observed in PANGAEA 'Dated material'/'Material' columns (e.g. 'Mammoth tibia', 'Plant fragments', 'Wood')", notes="Taxon/element in palaeoecology fields."),
    dict(code="MAT_BIO_SUB", label="biological subsample", broader="",
         definition="Subsample taken (aseptically) for microbiology, metagenomics, sedaDNA or viability; described with MIxS terms.", source="", source_loc="brief (biology family)", notes="Material of the parent (sediment/ice) still recorded on the parent."),
]
