"""Vocabulary V5: ice-content quantities (definitions, units, formulas) - implemented in icecontent/ice_content.py."""

INTRO = """
Definitions, units and conversions for every ice-content quantity that harvested records may carry. The Python
implementations are in `icecontent/ice_content.py`, tested in `tests/test_ice_content.py` against (i) algebraic
identities, (ii) every derived column of two Kanevskiy et al. Arctic Data Center files (Jago River 2018: 29 fully
documented samples; drained-lake basins 2019), recomputed from raw masses and volumes, and (iii) the Karjalainen et
al. (2022) supplementary table (181 'sg' grid cells present in both the VIC and GIC sheets).

All quantities are stored as fractions internally (percent for display). Gravimetric quantities must always carry
their **basis** (dry vs wet mass); AWI/PANGAEA datasets use the single parameter 'Ice content [%]' for gravimetric
(dry), 'absolute' (wet), vol% and visual estimates, distinguishable only by the parameter comment (see
crosswalks/xw_awi_pangaea_patterns.csv).
"""

QUANTITIES = [
    dict(code="ICQ_GIC_DRY", label="gravimetric ice (total water) content, dry-mass basis", symbol="w, GIC, GMC", unit="1 (fraction; may exceed 1)",
         definition="Mass of ice (+ unfrozen water) / mass of oven-dry solids.", basis="dry mass",
         formula="w = (m_total - m_dry) / m_dry", python="gic_dry_from_masses",
         source="HAR1988 'ice content' p. 50 and 'water content, total' p. 93; ADC_JAGO (oven 90 C, 72 h)",
         notes="Called 'gravimetric moisture content' (GMC) by Kanevskiy et al.; can greatly exceed 100 %. Massive ice beds >= 250 % (HAR1988 p. 47)."),
    dict(code="ICQ_GIC_WET", label="gravimetric ice content, wet-mass basis ('absolute ice content')", symbol="w'", unit="1 (fraction < 1)",
         definition="Mass of ice / mass of the frozen (wet) sample.", basis="wet mass", formula="w' = (m_total - m_dry) / m_total; w = w'/(1-w'); w' = w/(1+w)",
         python="gic_wet_from_masses; gic_dry_from_wet; gic_wet_from_dry",
         source="STR2014 (absolute ice content related to the wet sample weight); KAR2022 Eq. (3)",
         notes="AWI 'absolute ice content (wt%)'. 70->100 % dry corresponds to 41->50 % wet (identity), the abstract quotes ranges 70 to >100 vs 30 to >60."),
    dict(code="ICQ_UNSPEC", label="ice (water) content, basis not stated", symbol="", unit="1 (fraction)",
         definition="Ice or water content reported without a stated mass or volume basis (e.g. PANGAEA 'Ice content [%]' without comment).", basis="UNKNOWN",
         formula="-", python="basis_check (QC)", source="(observed in PANGAEA usage; see crosswalks/xw_awi_pangaea_patterns.csv)",
         notes="Never merge with ICQ_GIC_DRY/ICQ_GIC_WET/ICQ_VIC until the basis is resolved per dataset."),
    dict(code="ICQ_VIC", label="volumetric ice content", symbol="VIC, VMC, theta_i", unit="1 (fraction <= 1)",
         definition="Volume of ice / volume of the frozen sample.", basis="frozen volume",
         formula="VIC = V_ice/V = (m_ice/rho_i)/V", python="vic_from_volumes; vic_from_ice_mass",
         source="HAR1988 'ice content' p. 50; SHUR2010 p. 13 (mass of ice / 0.9 g/cm3 over sample volume); ADC_JAGO",
         notes="Kanevskiy et al. call it 'volumetric moisture content' (VMC)."),
    dict(code="ICQ_VIC_KAR_DBD", label="VIC derived from GIC and dry bulk density (Karjalainen 'dbd')", symbol="VIC", unit="1",
         definition="Derived VIC; method code KAR2022_dbd.", basis="derived", formula="VIC = GIC * DBD / Gi, Gi = 0.9",
         python="vic_karjalainen_dbd / derive_vic('KAR2022_dbd', ...)", source="KAR2022 section 2.2.1, Eq. (1)",
         notes="MAE 2.1 %VIC (SD 11.3) vs 911 measured sections (KAR2022)."),
    dict(code="ICQ_VIC_KAR_SG", label="VIC derived from GIC and specific gravity (Karjalainen 'sg')", symbol="VIC", unit="1",
         definition="Derived VIC assuming solids + ice only; method code KAR2022_sg.", basis="derived",
         formula="VIC = (GIC*Gs/Gi)/(1+GIC*Gs/Gi), Gi = 0.9, Gs 2.5 (M) / 2.0 (MP) / 1.5 (P)",
         python="vic_karjalainen_sg / derive_vic('KAR2022_sg', ...)", source="KAR2022 section 2.2.2, Eq. (2) (after Johnston 1981)",
         notes="Reproduced to <=0.01 %VIC for 146 of 181 'sg' cells; 34 of the other 35 are multi-core cells averaged after per-sample conversion (tests/out/)."),
    dict(code="ICQ_VIC_NIEER", label="VIC derived from GIC and dry or wet density (Wang, Ran et al. 2026)", symbol="VIC", unit="1",
         definition="Derived VIC; method codes NIEER2026_dry / NIEER2026_wet.", basis="derived",
         formula="VIC = GIC*rho_d/rho_i ; VIC = GIC*rho_wet/((1+GIC)*rho_i)", python="vic_nieer_dry_density; vic_nieer_wet_density",
         source="WANG2026 (NOT OPENED)", notes="UNVERIFIED reconstruction; rho_i must be given explicitly."),
    dict(code="ICQ_EIC", label="excess-ice content (volumetric)", symbol="EIC", unit="1",
         definition="Volume of ice exceeding the pore volume of the ground in its unfrozen state, / frozen sample volume.", basis="frozen volume",
         formula="EIC = (m_excess/rho_i)/V, m_excess = m_frozen - m_thawed_after_decanting", python="excess_ice_mass_supernatant; eic_from_excess_ice_mass",
         source="HAR1988 'ice, excess' p. 45; ADC_JAGO; ADC_DTLB", notes="Measured by the supernatant method; the PJ1963 jar test gives a WATER volume fraction (supernatant_water_fraction_pj1963)."),
    dict(code="ICQ_GIC_DRY_NO_EXCESS", label="gravimetric content of the matrix without excess ice", symbol="GMC w/o EI", unit="1",
         definition="(m_water - m_excess) / m_dry.", basis="dry mass", formula="(m_w - m_ex)/m_dry", python="gic_dry_without_excess",
         source="ADC_JAGO ('GMC without EI')", notes=""),
    dict(code="ICQ_VISIBLE", label="visible ice content (field estimate)", symbol="", unit="1 (fraction of volume)",
         definition="Visual estimate of the volume % of visible segregated + massive ice in a horizon/interval; excludes pore ice.", basis="volume (estimate)",
         formula="estimate; from layer thicknesses: sum(h_ice)/(sum(h_ice)+sum(h_mineral))", python="visible_ice_fraction_from_thickness",
         source="AND2026 section 5.3; PJ1963 Table I B", notes="NOT a VIC. AND2026: ice matrices >50 %, visible segregated 1-50 %."),
    dict(code="ICQ_RU_II", label="iciness due to visible ice inclusions (Russian i_i)", symbol="i_i", unit="1",
         definition="Iciness of frozen soil due to visible ice inclusions (GOST); field estimate I_i = sum(h_i)/sum(h_m) over >=5 schlieren.", basis="volume / thickness ratio",
         formula="I_i = sum(h_i)/sum(h_m) (as printed in GOST R 58325 7.1.3); fraction = I/(1+I)", python="gostr58325_iciness_index; gostr58325_index_to_fraction",
         source="GOSTR58325 7.1.3; GOST25100_2020 Tables Б.25-Б.26", notes="As printed the field formula is a ratio ice:mineral, not a fraction of the interval."),
    dict(code="ICQ_RU_ITOT", label="total iciness (Russian i_tot)", symbol="i_tot", unit="1",
         definition="Total volume content of ice of the frozen soil (GOST 25100-2020 Table A.1 no. 46 'Total volume content of ice').", basis="frozen volume",
         formula="-", python="gost_iciness_class (classes)", source="GOST25100_2020 Table A.1, Tables Б.26-Б.27", notes="Equivalent in concept to ICQ_VIC."),
    dict(code="ICQ_WEDGE_ICE_VOLUME", label="wedge-ice volume of a section/unit", symbol="WIV", unit="1 (fraction of section volume or exposure area)",
         definition="Share of a cryostratigraphic unit occupied by wedge ice (from exposure areas, transects or borehole hit rates).", basis="volume/area of unit",
         formula="area_wedge_ice / area_section", python="-", source="KAN2022 (Table 1 wedge-ice areas); STR2014 (~50 vol%); IRYP2 field_sites 'wedge_ice'",
         notes="IRYP v2 'wedge_ice' values are free text ranges ('40-50', '~10 to 15') in 70 of 442 site records."),
    dict(code="ICQ_THAW_STRAIN", label="thaw strain", symbol="epsilon", unit="1",
         definition="Thaw settlement / original thickness of frozen ground that thawed.", basis="length",
         formula="(e_f - e_t)/(1 + e_f); frozen saturated e_f = 1.09 w Gs", python="thaw_strain_from_void_ratios; void_ratio_frozen_saturated",
         source="HAR1988 'thaw strain' p. 85; STE2010 Eqs 2-3", notes="Eq. 2 of STE2010 not legible in the PDF text; standard identity used."),
]

CONSTANTS = [
    ("rho_ice_physical", 0.917, "g/cm3", "FS2010 section 4 ('Freezing is accompanied by a volume expansion of 9.05 %' -> 1/1.0905)", "pure ice near 0 C"),
    ("rho_ice_convention", 0.9, "g/cm3", "KAR2022 Eqs 1-2 ('Gi is the density of ice (0.9)'); SHUR2010 p. 13; ADC_JAGO (excess ice volume = mass/0.9)",
     "rounded value used by the Shur school and Karjalainen; ~1.9 % lower than 0.917, i.e. VIC/EIC ~1.9 % higher"),
    ("water_to_ice_volume_factor", 1.09, "1", "SJ1998 p. 994 ('water content x 1.09'); STE2010 Eq. 3", "= 1/0.917"),
    ("rho_water", 1.0, "g/cm3", "convention; confirmed by PI decision 2026-10-08", ""),
    ("rho_ice_project", 0.917, "g/cm3", "PI decision 2026-10-06",
     "density for every value the project derives (= rho_ice_physical); rho_ice_convention only to reproduce a source"),
    ("rho_mineral", 2.65, "g/cm3", "PI decision 2026-10-08 (quartz-dominated mineral; = Gs_default_STE2010)",
     "mineral volume fractions in model exports"),
    ("rho_organic", 1.30, "g/cm3", "PI decision 2026-10-08; value used by CryoGridLite (1300 kg m-3), ArcSurf brief 4.5.3",
     "organic volume fractions in model exports"),
    ("oc_to_om_factor", 2.0, "1", "PI decision 2026-10-08; Pribyl 2010, Geoderma 156, 75-83",
     "organic matter = factor x organic carbon; the traditional van Bemmelen factor 1.724 is not used"),
    ("Gs_mineral_KAR2022", 2.5, "1", "KAR2022 section 2.2.2", "class M (>90 % mineral)"),
    ("Gs_mixed_KAR2022", 2.0, "1", "KAR2022 section 2.2.2", "class MP"),
    ("Gs_organic_KAR2022", 1.5, "1", "KAR2022 section 2.2.2", "class P (>90 % peat/organic)"),
    ("Gs_default_STE2010", 2.65, "1", "STE2010 p. 479 ('2.65 assumed if not measured')", "quartz-dominated mineral soil"),
    ("oven_drying", "90 C, 72 h", "", "KAN2022 p. 6; STE2010 p. 479; SHUR2010 p. 13", "Shur-school drying protocol (geotechnical standard is 105-110 C; not checked here)"),
]

DERIVED_RULE = """
A derived value is never stored alone. Every VIC (or EIC) that was computed rather than measured must be stored
with: the raw GIC exactly as reported, its basis (dry/wet), the density or specific gravity used and its origin
(measured vs assumed class value), the ice density used, and the method code (`KAR2022_dbd`, `KAR2022_sg`,
`NIEER2026_dry`, `NIEER2026_wet`, `ADC_mass_volume`). `icecontent.derive_vic()` returns exactly this record
(`DerivedValue.as_record()`). This is a requirement for the schema (agent 2): see REPORT.
"""
