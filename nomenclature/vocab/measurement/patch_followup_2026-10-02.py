"""One-off, auditable patch of build_vocab.py for the 2026-10-02 follow-up (PANGAEA mapping for
every variable; mass basis in labels). Each replacement must match exactly once."""
from pathlib import Path
P = Path(__file__).parent / "build_vocab.py"
s = P.read_text(encoding="utf-8")
R = [
 # --- mass basis stated in label + definition (gravimetric water/ice content) ---
 ('("ice_content_gravimetric","CRYO","Gravimetric ice content","Mass of ice (total water in frozen sample) relative to the dry mass of sediment."',
  '("ice_content_gravimetric","CRYO","Gravimetric ice content (dry-mass basis)","Mass of ice (total water of the frozen sample) divided by the oven-dry mass of the sediment (dry-mass basis), x100."'),
 ('("ice_content_unspecified","CRYO","Ice content (basis not stated)","Ice content as reported without an explicit mass/volume basis; holding variable until basis is resolved."',
  '("ice_content_unspecified","CRYO","Ice content (basis not stated: dry mass, wet mass or volume unknown)","Ice content as reported without stating whether it is per dry mass, per wet (total) mass or per volume; holding variable until the basis is resolved."'),
 ('("intrasedimentary_ice_content","CRYO","Intrasedimentary ice content","Ice content of the sediment excluding wedge ice."',
  '("intrasedimentary_ice_content","CRYO","Intrasedimentary ice content (basis as reported)","Ice content of the sediment excluding wedge ice; basis (dry mass, wet mass or volume) as stated by the source."'),
 ('("water_content_gravimetric_dry","GEOTECH","Gravimetric water content (dry basis)","Mass of water (all phases) per dry mass; geotechnical moisture content."',
  '("water_content_gravimetric_dry","GEOTECH","Gravimetric water content (dry-mass basis)","Mass of water (liquid + ice) divided by the oven-dry mass of the solids (dry-mass basis), x100; the geotechnical moisture content."'),
 ('("water_content_gravimetric_wet","GEOTECH","Gravimetric water content (wet basis)","Mass of water (all phases) per total wet mass."',
  '("water_content_gravimetric_wet","GEOTECH","Gravimetric water content (wet-mass basis)","Mass of water (liquid + ice) divided by the total wet mass of the sample (wet-mass basis), x100; cannot exceed 100 %."'),
 ('("unfrozen_water_fraction","GEOTECH","Unfrozen water fraction","Mass fraction of soil moisture that is liquid at a given sub-zero temperature."',
  '("unfrozen_water_fraction","GEOTECH","Unfrozen water fraction (basis: total water mass)","Mass of liquid water divided by the total water mass (liquid + ice) at a given sub-zero temperature."'),
 # --- PANGAEA mappings for rows that had none ---
 ('"{counts}","instrument- and setting-specific; do not merge with mg/kg","",',
  '"{counts}","instrument- and setting-specific; do not merge with mg/kg","Iron, area, total counts|param50908;Calcium, area, total counts|param50902;Titanium, area, total counts|param50904;Potassium, area, total counts|param50900;Silicon, area, total counts|param50894;Aluminium, area, total counts|param50892;Manganese, area, total counts|param50906;Zirconium, area, total counts|param73785;Rubidium, area, total counts|param77858;Strontium, area, total counts|param77859",'),
 ('"{count}","PANGAEA stores each taxon as its own parameter - no single id","","",',
  '"{count}","PANGAEA stores each taxon as its own parameter","Salix|param3082","example only (Salix, counts); every taxon has its own PANGAEA parameter",'),
 ('"{count}","taxon + organ qualifiers","","PANGAEA: taxon-level params only",',
  '"{count}","taxon + organ qualifiers","Carex, seeds|param537813","example only (taxon + organ in the parameter name); every taxon/organ has its own PANGAEA parameter",'),
 ('("diatom_taxon_count","PALEO","Diatom count per taxon","Valves counted of one taxon.","{count}","","","PANGAEA: taxon-level params only",',
  '("diatom_taxon_count","PALEO","Diatom count per taxon","Valves counted of one taxon.","{count}","","Navicula rhynchocephala|param28223","example only; every taxon has its own PANGAEA parameter (separate ids for # and %)",'),
 ('("chironomid_taxon_count","PALEO","Chironomid count per taxon","Head capsules of one chironomid taxon.","{count}","","","PANGAEA: taxon-level params only",',
  '("chironomid_taxon_count","PALEO","Chironomid count per taxon","Head capsules of one chironomid taxon.","{count}","","Heterotrissocladius maeari-type|param155793","example only; every taxon has its own PANGAEA parameter",'),
 ('"{count}","","","PANGAEA: taxon-level params only (e.g. Arcella spp.); no group-level param found",',
  '"{count}","","Arcella vulgaris|param513717","example only; every taxon has its own PANGAEA parameter; no group-level testate-amoebae parameter found",'),
 ('PANGAEA uses taxon params (e.g. \'Mammuthus primigenius\' param16748)","","",',
  'PANGAEA uses taxon params","Mammuthus primigenius|param16748","example only; every taxon has its own PANGAEA parameter",'),
 ('MIxS checklist MIMARKS-survey (MIXS:0010008)","","",',
  'MIxS checklist MIMARKS-survey (MIXS:0010008)","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type",'),
 ('"value: accession; locus in target_gene","","",',
  '"value: accession; locus in target_gene","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type",'),
 ('"MIxS checklist MIMS (MIXS:0010007)","","",',
  '"MIxS checklist MIMS (MIXS:0010007)","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type",'),
 ('"MIxS Ancient extension (MIXS:0016024)","","",',
  '"MIxS Ancient extension (MIXS:0016024)","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type",'),
 ('"MIxS Ancient extension; record damage treatment","","",',
  '"MIxS Ancient extension; record damage treatment","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type",'),
 ('"CFU or MPN per g; state medium and T","","",',
  '"CFU or MPN per g; state medium and T","Bacteria, abundance in colony forming units|param142756","PANGAEA parameter is for bacteria only (CFU/g)",'),
 ('("microbial_biomass","BIO","Microbial biomass","Microbial biomass (e.g. fumigation-extraction C).","ug/g","state method","","",',
  '("microbial_biomass","BIO","Microbial biomass","Microbial biomass (e.g. fumigation-extraction C).","ug/g","state method","Microbial biomass as carbon per soil dry mass|param145882","PANGAEA parameter is carbon-based only",'),
 ('"ng/g","basis: dry mass","","no PANGAEA parameter matched phrase \'DDT\' in lookup",',
  '"ng/g","basis: dry mass","Dichlorodiphenyltrichloroethane|param97962","PANGAEA parameter is DDT only (metabolites have own ids, e.g. param53322 p,p\'-DDE); unit ug/kg = ng/g",'),
 ('("shear_strength_frozen","GEOTECH","Shear strength (frozen)","Shear strength of frozen soil.","kPa","CF canonical Pa","",',
  '("shear_strength_frozen","GEOTECH","Shear strength (frozen)","Shear strength of frozen soil.","kPa","CF canonical Pa","Shear strength, primary|param35",'),
]
for old, new in R:
    n = s.count(old)
    assert n == 1, (n, old[:90])
    s = s.replace(old, new)
P.write_text(s, encoding="utf-8")
print("applied", len(R), "replacements")
