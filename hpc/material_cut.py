"""The cut between sediment / mineral soil (MAT_SED) and organic soil material (MAT_ORG), in one place for the correction pass and
every loader that applies it (corrections.py material_oc, pangaea_adapter, repos_adc, compilations_adapter, canada_adapter,
yukon_adapter, extract_tables).

(G. Hugelius, decision of the authors, 2026-11-04) the Canadian System of Soil Classification: organic soil material holds 17 % organic carbon or more by
weight, about 30 % organic matter. Where no organic carbon is measured, an organic matter or loss on ignition of 30 % decides, both
ways. Replaces the cut of 2026-10-27 to 2026-11-03: 12 % organic C (the lowest value of the Soil Taxonomy scale) and, without a
measured carbon, an LOI of 20.7 % (down) or LOI / 2 (up).
"""
ORG_OC_PCT = 17.0                          # % organic C by weight: >= organic soil material, < mineral
ORG_OM_PCT = 30.0                          # % organic matter or loss on ignition (550 C), used when no organic C is measured
OM_TO_OC = ORG_OC_PCT / ORG_OM_PCT         # an organic matter or LOI read as organic C, so that the two cuts coincide
CUT_REF = "Canadian System of Soil Classification; G. Hugelius / PI 2026-11-04"
