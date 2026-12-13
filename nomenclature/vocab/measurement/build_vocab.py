"""Build measurement_variables.csv and validate every external mapping against the local
copies of the sources (see VERIFICATION.md).

Validation rules (a row is status=verified only if ALL its non-blank mappings pass and it has >=1 mapping):
  PANGAEA : (param_id, exact name) must occur in sources/pangaea_param_harvest.csv or
            sources/pangaea_lookup_log.jsonl (both built from ws.pangaea.de ES pan-md XML).
  CF      : name must be an <entry id> in sources/cf-standard-name-table.xml (v95).
  MIxS    : slot name must exist in sources/mixs_v7.0.1.yaml AND its slot_uri must equal the id
            given; checklist/extension classes are checked against class_uri.
  ISCN    : "table:column" must occur in sources/ISCN_vocabularyList.csv.
  Notes   : every param/geocode id quoted in pangaea_notes or unit_notes must occur in a saved
            PANGAEA evidence file (harvest, lookup log, age-method tally, ice-content comments).
Writes measurement_variables.csv and sources/validation_report.txt.
"""
import csv, html, json, re, sys, xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
import yaml

HERE = Path(__file__).parent
S = HERE / "sources"

# code, family, label, definition, canonical_unit (UCUM), unit_notes,
# pangaea "name|paramID" (or ""), pangaea_method_note, iscn "table:col;..." , cf, mixs "slot|MIXS:id;..."
V = [
# ---------------- CRYO ----------------
("ice_type","CRYO","Ice type","Genetic/morphological type of ground ice in the sample (e.g. pore, segregated, wedge, massive); coded from the cryostratigraphy vocabulary.","","categorical; values to come from the nomenclature ice-type vocabulary (Shur school, per BRIEF.md; not yet written)","Ice type|param104582","","","",""),
("cryostructure","CRYO","Cryostructure","Pattern formed by ice inclusions in frozen sediment (Shur/Kanevskiy classification).","","categorical; values to come from the nomenclature cryostructure vocabulary (not yet written)","Cryostructures|param160868","alternative: 'Ground ice, cryostructure' (param182514)","","",""),
("permafrost_state","CRYO","State of permafrost at sampling","Whether the sampled material was frozen, unfrozen or partially frozen at collection.","","categorical: frozen / unfrozen / partially frozen / unknown","State of permafrost|param182512","","","",""),
("ice_content_gravimetric","CRYO","Gravimetric ice content (dry-mass basis)","Mass of ice (total water of the frozen sample) divided by the oven-dry mass of the sediment (dry-mass basis), x100.","%","basis: dry mass (ice mass / dry sediment mass x 100; can exceed 100%)","Ice content, gravimetric|param160866","column comments in PANGAEA.895541 and .967494 define it on dry weight; other datasets only say 'wt%' (sources/pangaea_icecontent_comments.csv) - confirm basis per dataset","","",""),
("ice_content_unspecified","CRYO","Ice content (basis not stated: dry mass, wet mass or volume unknown)","Ice content as reported without stating whether it is per dry mass, per wet (total) mass or per volume; holding variable until the basis is resolved.","%","basis UNKNOWN until resolved per dataset; never merge with the basis-specific variables unconverted","Ice content|param53225","this one PANGAEA parameter carries column comments 'wet based' and 'dry based' (PANGAEA.859262), 'vol%' (PANGAEA.858642), 'absolute' and 'gravimetric' (PANGAEA.611530) (sources/pangaea_icecontent_comments.csv)","","",""),
("ice_content_volumetric","CRYO","Volumetric ice content","Volume of ice per total volume of the frozen sample.","%","basis: frozen bulk volume","Ice content, volumetric|param160729","PANGAEA.895541 column comment: ice volume (water loss / ice density 0.9127) / total sample volume","","volume_fraction_of_frozen_water_in_soil",""),
("excess_ice_content","CRYO","Excess ice content (volume basis)","Volume of ice exceeding the pore volume of the sediment in its unfrozen state, as fraction of frozen volume.","%","basis: frozen bulk volume; CF canonical unit 1 (fraction)","Ice, excess|param552175","","","ice_volume_in_frozen_ground_in_excess_of_pore_volume_in_unfrozen_ground_expressed_as_fraction_of_frozen_ground_volume",""),
("visible_ice_content","CRYO","Visible ice content (volume basis)","Volume percentage of ice visible to the eye in a core or exposure face (field log estimate).","%","basis: volume of the logged interval; visual estimate","","no PANGAEA parameter matched phrase 'Visible ice' (lookup log)","","",""),
("ice_saturation_index","CRYO","Ice saturation index","Ratio of ice volume in frozen ground to pore volume of the same ground unfrozen.","1","dimensionless; >1 implies excess ice","","","","ratio_of_ice_volume_in_frozen_ground_to_pore_volume_in_unfrozen_ground",""),
("intrasedimentary_ice_content","CRYO","Intrasedimentary ice content (basis as reported)","Ice content of the sediment excluding wedge ice; basis (dry mass, wet mass or volume) as stated by the source.","%","basis as reported (usually volumetric)","Ice content, intrasedimentary ice|param184544","","","",""),
("frozen_bulk_density","CRYO","Frozen bulk density","Mass of the frozen sample (sediment + ice) per frozen volume.","g/cm3","wet (frozen) basis; CF canonical kg m-3","Density, bulk, permafrost|param184592","","","frozen_soil_density",""),
# ---------------- SED ----------------
("sand_fraction","SED","Sand fraction","Mass percentage of sand-size particles.","%","basis: dry mass of fine earth or of whole sample - record size limits (e.g. 0.063-2 mm vs 0.05-2 mm). CF description says its classes follow the Udden-Wentworth scale, so the CF match is exact only when class limits agree (else lossy); ISCN vocabularyList gives no class limits","Sand|param153","","layer:sand_tot_psa","mass_fraction_of_sand_in_soil",""),
("silt_fraction","SED","Silt fraction","Mass percentage of silt-size particles.","%","basis: dry mass; record class limits (CF: Udden-Wentworth classes, see sand_fraction)","Silt|param155","","layer:silt_tot_psa","mass_fraction_of_silt_in_soil",""),
("clay_fraction","SED","Clay fraction","Mass percentage of clay-size particles (<2 um).","%","basis: dry mass; CF clay is on the Udden-Wentworth scale (CF description), not necessarily <2 um - lossy unless limits agree","Size fraction < 0.002 mm, clay|param157","alternative: 'Clay' (param188012)","layer:clay_tot_psa","mass_fraction_of_clay_in_soil",""),
("gravel_fraction","SED","Gravel fraction","Mass percentage of particles >2 mm.","%","basis: dry mass of whole sample; ISCN wpg2 is 'Coarse Fragments' with no stated basis (broader/lossy)","Size fraction > 2 mm, gravel|param151","","layer:wpg2","mass_fraction_of_gravel_in_soil",""),
("grain_size_class_fraction","SED","Grain-size class fraction","Mass/volume percentage in one size class of a full distribution; class limits stored as qualifiers.","%","qualifiers: lower_um, upper_um; basis mass (sieve) or volume (laser)","Size fraction|param93675","PANGAEA generic param; specific classes have own ids (e.g. param173...param182 phi classes)","","",""),
("grain_size_mean","SED","Mean grain size","Arithmetic or geometric mean of the grain-size distribution.","um","state method (Folk & Ward graphic vs moments); phi variant PANGAEA param158","Grain size, mean|param25665","","","",""),
("grain_size_sorting","SED","Sorting","Dispersion of the grain-size distribution.","1","dimensionless or phi; state method","Sorting|param26119","","","",""),
("dry_bulk_density","SED","Dry bulk density","Oven-dry sediment mass per field (frozen or unfrozen) sample volume. Geotechnical 'dry density' is the same quantity.","g/cm3","basis: dry mass / field volume - state whether volume is frozen; ISCN bd_samp excludes coarse fragments (lossy)","Density, dry bulk|param22","","layer:bd_samp","dry_soil_density",""),
("wet_bulk_density","SED","Wet bulk density","Moist (natural) sample mass per sample volume.","g/cm3","for frozen samples use frozen_bulk_density","Density, wet bulk|param23","","","soil_density",""),
("bulk_density_unspecified","SED","Bulk density (basis not stated)","Bulk density reported without stating dry, wet or frozen basis; holding variable until resolved.","g/cm3","basis UNKNOWN; resolve per dataset before merging with dry/wet/frozen bulk density","Density|param20","","","",""),
("total_sulfur","SED","Total sulfur (TS)","Total sulfur of bulk dry sediment (e.g. elemental analyser).","%","wt% of dry mass","Sulfur, total|param72","","","",""),
("magnetic_susceptibility_mass","SED","Mass-specific magnetic susceptibility","Low-field magnetic susceptibility normalised to dry mass (chi).","10*-6.m3/kg","PANGAEA unit seen: 10**-6 m**3/kg; convert any other scaling before merging","Magnetic susceptibility, mass|param159744","","","",""),
("magnetic_susceptibility_volume","SED","Volume magnetic susceptibility","Low-field volume magnetic susceptibility (kappa), dimensionless SI.","10*-6","SI volume units x10-6; core-logger values depend on sensor geometry","Magnetic susceptibility, volume|param1588","","","",""),
("calcium_carbonate","SED","Calcium carbonate content","CaCO3 content of the sediment.","%","basis: dry mass; often derived from TIC x 8.33","Calcium carbonate|param70","","layer:caco3","",""),
("ph_sediment","SED","Sediment pH (water)","pH of a sediment-water suspension.","[pH]","state ratio (1:1, 1:2.5, 1:5) and solution; CaCl2 variant = ISCN ph_cacl","pH, soil|param104842","","layer:ph_h2o","","ph|MIXS:0001001"),
("xrf_scanner_counts","SED","XRF core-scanner element intensity","Element peak area from an XRF core scanner; analyte stored as qualifier. Not a concentration.","{counts}","instrument- and setting-specific; do not merge with mg/kg","Iron, area, total counts|param50908;Calcium, area, total counts|param50902;Titanium, area, total counts|param50904;Potassium, area, total counts|param50900;Silicon, area, total counts|param50894;Aluminium, area, total counts|param50892;Manganese, area, total counts|param50906;Zirconium, area, total counts|param73785;Rubidium, area, total counts|param77858;Strontium, area, total counts|param77859","PANGAEA uses '<Element>, area, total counts' per element (e.g. param50908 Iron)","","",""),
("bulk_mineral_content","SED","Bulk mineral content (XRD)","Abundance of one mineral in the bulk sample (XRD); mineral stored as analyte qualifier.","%","semi-quantitative wt% of crystalline fraction; analyte qualifier","Quartz|param276;Feldspar|param278","PANGAEA has one parameter per mineral (ids listed)","","",""),
("clay_mineral_fraction","SED","Clay-mineral fraction (XRD, <2 um)","Share of one clay mineral in the clay-mineral assemblage; mineral as analyte qualifier.","%","basis: % of clay-mineral sum (Biscaye-type weighting), NOT of bulk sample","Smectite|param295;Illite|param296;Kaolinite|param298;Chlorite|param297","one PANGAEA parameter per mineral","","",""),
("major_oxide_content","SED","Major-element oxide content","Bulk major element expressed as oxide (e.g. WD-XRF fused bead); oxide as analyte qualifier.","%","wt% of dry (often ignited) mass; Fe usually as total Fe2O3","Silicon dioxide|param702;Aluminium oxide|param704;Iron oxide, Fe2O3|param705;Calcium oxide|param708;Magnesium oxide|param707;Potassium oxide|param811;Sodium oxide|param1825;Titanium dioxide|param703","one PANGAEA parameter per oxide","","",""),
("element_concentration","SED","Element concentration (bulk sediment)","Bulk elemental concentration (XRF, pXRF, ICP); element as analyte qualifier. Contaminant metals use CONTAM trace_metal_concentration.","mg/kg","dry mass; pXRF semi-quantitative - keep method","Silicon|param79438;Aluminium|param19349;Iron|param78609;Calcium|param52472;Potassium|param55953;Titanium|param15389;Manganese|param24619;Strontium|param81;Zirconium|param680;Rubidium|param678","one PANGAEA parameter per element+unit; METHOD seen: 'Portable X-ray fluorescence device' (PANGAEA.922724)","","",""),
# ---------------- OM ----------------
("total_carbon","OM","Total carbon (TC)","Total (organic + inorganic) carbon of bulk dry sediment.","%","wt% of dry mass","Carbon, total|param735","","layer:c_tot","",""),
("total_organic_carbon","OM","Total organic carbon (TOC)","Organic carbon of bulk dry sediment (after carbonate removal or TC-TIC).","%","wt% of dry mass; state carbonate treatment","Carbon, organic, total|param67","","layer:oc","","tot_org_carb|MIXS:0000533"),
("total_inorganic_carbon","OM","Total inorganic carbon (TIC)","Carbonate carbon of bulk dry sediment.","%","wt% of dry mass","Carbon, inorganic, total|param2839","","","",""),
("total_nitrogen","OM","Total nitrogen (TN)","Total nitrogen of bulk dry sediment.","%","wt% of dry mass","Nitrogen, total|param73","","layer:n_tot","","tot_nitro_content|MIXS:0000530"),
("toc_tn_ratio_mass","OM","TOC/TN ratio (mass)","Ratio of TOC to TN by mass.","1","mass ratio; multiply by 14/12 (1.167) for atomic","Carbon, organic, total/Nitrogen, total ratio|param87410","","layer:c_to_n","","carb_nitro_ratio|MIXS:0000310"),
("cn_ratio_atomic","OM","C/N ratio (atomic)","Molar ratio of carbon to nitrogen.","mol/mol","molar basis; do not mix with mass ratios","Carbon/Nitrogen ratio|param171883","PANGAEA also has unitless 'Carbon/Nitrogen ratio' param1547 (basis unstated)","","",""),
("organic_matter_content","OM","Organic matter content","Mass fraction of organic matter (measured or TOC x conversion factor).","%","wt% of dry mass; record conversion factor if derived","Soil organic matter|param150419","","","mass_fraction_of_organic_matter_in_soil","org_matter|MIXS:0000204"),
("loss_on_ignition","OM","Loss on ignition (LOI)","Mass loss of dry sediment on ignition (state temperature).","%","wt% of dry mass; temperature (e.g. 550 C) as qualifier","Loss on ignition|param2208","","layer:loi","",""),
("hydrogen_index","OM","Rock-Eval hydrogen index (HI)","Hydrocarbons released in Rock-Eval pyrolysis per mass of TOC.","mg/g","mg HC per g TOC","Hydrogen index, mass HC, per unit mass total organic carbon|param68","","","",""),
("oxygen_index","OM","Rock-Eval oxygen index (OI)","CO2 released in Rock-Eval pyrolysis per mass of TOC.","mg/g","mg CO2 per g TOC","Oxygen index, mass CO2, per unit mass total organic carbon|param808","","","",""),
("soc_density","OM","Organic carbon density","Mass of organic carbon per volume of (frozen) ground; TOC x dry bulk density.","kg/m3","derived; record whether bulk density was frozen-volume based","Carbon, organic, total|param156502","PANGAEA has a separate param id for the kg/m**3 unit; also 'Soil organic carbon density' param528274","","",""),
("d13c_toc","OM","d13C of organic carbon","Stable carbon isotope ratio of bulk organic carbon.","[ppth]","reference: VPDB; ISCN 13c is 'Bulk Layer δ13C' (not restricted to organic C) - broader","δ13C, organic carbon|param115","","layer:13c","",""),
("d15n_bulk","OM","d15N of bulk sediment","Stable nitrogen isotope ratio of total nitrogen.","[ppth]","reference: atmospheric N2 (AIR)","δ15N|param15427","","layer:15n","",""),
("doc_concentration","OM","Dissolved organic carbon (DOC)","DOC in pore water, meltwater of ice, or leachate.","mg/L","matrix from sample type (pore water / ice melt / leachate); leachate needs extraction ratio","Carbon, organic, dissolved|param15215","","","","diss_org_carb|MIXS:0000433"),
("d13c_doc","OM","d13C of DOC","Stable carbon isotope ratio of DOC.","[ppth]","reference: VPDB","δ13C, dissolved organic carbon|param87094","","","",""),
("delta14c_om","OM","D14C of organic matter","Radiocarbon content of bulk OM or fraction as Delta14C.","[ppth]","record the laboratory's Delta14C reporting convention","Δ14C|param54245","","layer:14c","",""),
("f14c_toc","OM","Fraction modern of TOC","Radiocarbon content of TOC as fraction modern (F14C).","1","dimensionless","Fraction modern carbon, total organic carbon|param536190","","layer:fraction_modern","",""),
("n_alkane_concentration","OM","n-Alkane concentration (single homologue)","Concentration of one n-alkane homologue; chain length stored as qualifier (e.g. C29).","ug/g","basis: dry sediment mass (alt: per g TOC - separate qualifier); PANGAEA has one id per homologue","n-Alkane C29, per unit sediment mass|param132228","example id shown for C29; other homologues have own ids","","","n_alkanes|MIXS:0000503"),
("cpi_n_alkanes","OM","Carbon preference index (n-alkanes)","Odd-over-even predominance index of long-chain n-alkanes.","1","state formula and chain range","Carbon Preference Index, n-Alkanes|param24425","","","",""),
("acl_n_alkanes","OM","Average chain length (n-alkanes)","Weighted average chain length of n-alkanes.","1","state chain range","Average chain length, n-Alkanes|param27728","","","",""),
("brgdgt_concentration","OM","brGDGT concentration (single compound)","Concentration of one branched GDGT (compound as qualifier, e.g. Ia).","ng/g","basis: dry sediment mass; PANGAEA one id per compound","Branched glycerol dialkyl glycerol tetraether, Ia|param500496","example id for Ia","","",""),
("bit_index","OM","BIT index","Branched vs isoprenoid tetraether index.","1","","Branched and isoprenoid tetraether index|param81976","","","",""),
("lignin_phenols","OM","Lignin phenols (OC-normalised)","Sum of lignin oxidation phenols per mass organic carbon.","mg/g","basis: per g OC; state CuO method and phenols summed","Lignin phenols per unit mass organic carbon|param514578","","","",""),
("d13c_n_alkane","OM","d13C of n-alkane (compound-specific)","Compound-specific carbon isotope ratio of one n-alkane homologue.","[ppth]","reference VPDB; homologue as qualifier","n-Alkane C29, δ13C|param27736","example id for C29","","",""),
("d2h_n_alkane","OM","dD of n-alkane (compound-specific)","Compound-specific hydrogen isotope ratio of one n-alkane homologue.","[ppth]","reference VSMOW; homologue as qualifier","n-Alkane C29, δD|param49096","example id for C29","","",""),
# ---------------- HYD ----------------
("d18o_water","HYD","d18O of water/ice","Oxygen isotope ratio of ice, meltwater or pore water.","[ppth]","reference: VSMOW (PANGAEA unit '‰ SMOW'); ice-specific PANGAEA id param539403 'δ18O, ice'","δ18O, water|param761","","","",""),
("d2h_water","HYD","dD of water/ice","Hydrogen isotope ratio of ice, meltwater or pore water.","[ppth]","reference: VSMOW; ice-specific PANGAEA id param539404 'δ Deuterium, ice'","δ Deuterium, water|param7370","","","",""),
("d_excess","HYD","Deuterium excess","d = dD - 8*d18O.","[ppth]","derived; VSMOW","Deuterium excess|param8146","","","",""),
("tritium","HYD","Tritium","3H activity in water or ice.","{TU}","tritium units (not a UCUM atom; annotated unity); decay-correct to sampling date","Tritium|param786","","","",""),
("ph_water","HYD","pH of water/meltwater","pH of meltwater, pore water or ice melt.","[pH]","state whether measured in field or lab, temperature; CF soil_water_ph is defined for soil water, so it fits pore water only (narrower)","pH|param764","","","soil_water_ph","ph|MIXS:0001001"),
("electrical_conductivity_water","HYD","Electrical conductivity of water","EC of meltwater/pore water, normally referenced to 25 C.","uS/cm","state temperature compensation (25 C)","Conductivity, electrical|param130429","PANGAEA also has 'Conductivity, electrolytic' param8170 (uS/cm)","","","conduc|MIXS:0000692"),
("alkalinity","HYD","Alkalinity","Acid-neutralising capacity of the water.","umol/L","PANGAEA unit umol/l; meq/L also common","Alkalinity, total|param143493","","","","alkalinity|MIXS:0000421"),
("na","HYD","Sodium (dissolved)","Na+ concentration.","mg/L","","Sodium|param54283","","","","sodium|MIXS:0000428"),
("k","HYD","Potassium (dissolved)","K+ concentration.","mg/L","","Potassium|param54282","","","","potassium|MIXS:0000430"),
("ca","HYD","Calcium (dissolved)","Ca2+ concentration.","mg/L","","Calcium|param79652","","","","calcium|MIXS:0000432"),
("mg","HYD","Magnesium (dissolved)","Mg2+ concentration.","mg/L","","Magnesium|param79654","","","","magnesium|MIXS:0000431"),
("cl","HYD","Chloride","Cl- concentration.","mg/L","","Chloride|param88113","","","","chloride|MIXS:0000429"),
("so4","HYD","Sulfate","SO4 2- concentration.","mg/L","as SO4 (not S)","Sulfate|param88114","","","","sulfate|MIXS:0000423"),
("hco3","HYD","Bicarbonate","HCO3- concentration.","mg/L","","Bicarbonate ion|param88115","","","",""),
("no3","HYD","Nitrate","NO3- concentration.","mg/L","state as NO3 or NO3-N","Nitrate|param106968","","","","nitrate|MIXS:0000425"),
("nh4","HYD","Ammonium","NH4+ concentration.","mg/L","state as NH4 or NH4-N","Ammonium|param26920","","","","ammonium|MIXS:0000427"),
("po4","HYD","Phosphate","PO4 3- concentration.","mg/L","state as PO4 or PO4-P","Phosphate|param106233","","","","phosphate|MIXS:0000505"),
("br","HYD","Bromide","Br- concentration.","mg/L","","Bromide|param54284","","","","bromide|MIXS:0000176"),
("si_dissolved","HYD","Dissolved silicon","Dissolved Si concentration.","mg/L","as Si; MIxS 'silicate' is silicate concentration (narrower)","Silicon|param79662","","","","silicate|MIXS:0000184"),
("dic","HYD","Dissolved inorganic carbon","DIC concentration.","mg/L","","Carbon, inorganic, dissolved|param88102","","","","diss_inorg_carb|MIXS:0000434"),
# ---------------- GAS ----------------
("ch4_content","GAS","CH4 content of sample","Methane per mass of sediment/ice (headspace or crushing).","umol/kg","basis: wet or dry sample mass - state","Methane|param53210","","","","methane|MIXS:0000101"),
("ch4_mixing_ratio","GAS","CH4 mixing ratio (gas phase)","Methane mole fraction in extracted/trapped gas.","umol/mol","= ppmv; ISCN c_conc_CH4 is in ppm","Methane|param45098","","gas:c_conc_CH4","",""),
("co2_mixing_ratio","GAS","CO2 mixing ratio (gas phase)","CO2 mole fraction in extracted/trapped gas.","umol/mol","= ppmv (ISCN c_conc_CO2 in ppm)","Carbon dioxide|param4920","","gas:c_conc_CO2","","carb_dioxide|MIXS:0000097"),
("n2o_mixing_ratio","GAS","N2O mixing ratio (gas phase)","N2O mole fraction in extracted/trapped gas.","nmol/mol","dry-air mole fraction (ppb)","Nitrous oxide, dry-air mole fraction|param152812","","","",""),
("d13c_ch4","GAS","d13C of CH4","Carbon isotope ratio of methane.","[ppth]","reference VPDB","δ13C, methane|param29869","","gas:13c_CH4","",""),
("d2h_ch4","GAS","dD of CH4","Hydrogen isotope ratio of methane.","[ppth]","reference VSMOW","δ Deuterium, methane|param8151","","","",""),
("d13c_co2","GAS","d13C of CO2","Carbon isotope ratio of CO2.","[ppth]","reference VPDB","δ13C, carbon dioxide|param182308","","gas:13c_CO2","",""),
("delta14c_ch4","GAS","D14C of CH4","Radiocarbon content of methane.","[ppth]","","","","gas:14c_CH4","",""),
("delta14c_co2","GAS","D14C of CO2","Radiocarbon content of CO2.","[ppth]","","","","gas:14c_CO2","",""),
("trapped_gas_content","GAS","Total gas content of ice","Volume of gas (STP) released per mass of ice.","cm3/g","STP; PANGAEA name 'Air content'","Air content|param4928","","","",""),
("o2_ar_ratio","GAS","O2/Ar ratio (trapped gas)","O2/Ar ratio of gas in ice (biological/physical fractionation tracer).","1","","Oxygen/Argon ratio|param8125","","","",""),
("n2_ar_ratio","GAS","N2/Ar ratio (trapped gas)","N2/Ar ratio of gas in ice.","1","","Nitrogen/Argon ratio|param123429","","","",""),
("co2_production_aerobic","GAS","Aerobic CO2 production (incubation)","Cumulative CO2-C produced in aerobic incubation per mass SOC.","mg/g","per g SOC; record incubation T and duration","Carbon dioxide, production, aerobic, CO2-C per mass soil organic carbon|param150805","","","",""),
("ch4_production_anaerobic","GAS","Anaerobic CH4 production (incubation)","Cumulative CH4-C produced in anaerobic incubation per mass SOC.","mg/g","per g SOC; record T and duration","Methane, production, anaerobic, CH4-C per mass soil organic carbon|param150807","","","",""),
# ---------------- GEOCHRON ----------------
("radiocarbon_age","GEOCHRON","Conventional radiocarbon age","Uncalibrated 14C age (BP, 1950).","a","years BP (conventional); PANGAEA stores ka","Age, dated|param5506","technique is in PANGAEA METHOD, not in the parameter: METHOD 'Age, 14C AMS' on param5506 in 33 datasets of the tally sample (sources/pangaea_age_method_tally.csv); same name also as param519090 [ka BP]; some datasets use geocode AGE (geocode2205) with METHOD 'Age, radiocarbon' (PANGAEA.939682) or 'Accelerator mass spectrometry (AMS), radiocarbon ages' (PANGAEA.921024)","layer:14c_age","",""),
("radiocarbon_age_error","GEOCHRON","Radiocarbon age 1-sigma","Analytical 1-sigma of the conventional 14C age.","a","years","Age, dated, standard deviation|param6165","","layer:14c_age_sigma","",""),
("calibrated_age","GEOCHRON","Calibrated (calendar) age","Calendar age from calibration of a 14C age.","a","cal a BP; PANGAEA unit ka BP; store calibration curve + software as qualifiers","Calendar age|param14698","METHOD strings seen on this param include 'Age, 14C calibrated, CALIB 7.1 (Stuiver et al. 2017)' (tally); age ranges use 'Calendar age, minimum/young' param143777 and '..., maximum/old' param143779","","",""),
("f14c","GEOCHRON","Fraction modern (F14C)","Measured 14C activity normalised to modern standard.","1","","Fraction modern carbon|param26955","","layer:fraction_modern","",""),
("dated_material","GEOCHRON","Dated material","Material/fraction dated (e.g. plant macrofossil, bulk TOC, bone collagen, quartz).","","categorical","Age, dated material|param2836","","","",""),
("lab_code","GEOCHRON","Laboratory sample code","Dating laboratory identifier (e.g. Poz-12345).","","string","Laboratory code/label|param132179","","layer:rc_lab_number","",""),
("osl_age","GEOCHRON","OSL age","Optically stimulated luminescence age (quartz).","a","years before sampling; PANGAEA ka","Age, dated|param5506","PANGAEA METHOD 'Age, optical stimulated luminescence (OSL)' on param5506 in 5 datasets of the tally sample (e.g. PANGAEA.926790)","","",""),
("irsl_age","GEOCHRON","IRSL / pIRIR age","Infrared-stimulated (feldspar) luminescence age.","a","years; PANGAEA ka","Age, dated|param5506","PANGAEA METHOD 'Age, infrared stimulated luminescence (IR-OSL)' on param5506 in 6 datasets of the tally sample; 'Age, post-infrared infrared stimulated luminescence (pIRIR-OSL)' in PANGAEA.926790","","",""),
("equivalent_dose","GEOCHRON","Equivalent dose (De)","Laboratory dose equivalent to the natural luminescence signal.","Gy","","Equivalent dose|param8855","","","",""),
("dose_rate","GEOCHRON","Environmental dose rate","Total environmental dose rate for luminescence dating.","mGy/a","1 mGy/a = 1 Gy/ka (UCUM disallows prefix on a); PANGAEA param129252 unit Gy/ka; state the water-content assumption used","Dose rate, sediment|param129252","alternative PANGAEA 'Dose rate' param7696 [mGy/a]","","",""),
("u234_u238_activity_ratio","GEOCHRON","234U/238U activity ratio","U-series activity ratio (U/Th dating of carbonates/peat).","1","","Uranium-234/Uranium-238 activity ratio|param793","","","",""),
("th230_u234_activity_ratio","GEOCHRON","230Th/234U activity ratio","U-series activity ratio.","1","","Thorium-230/Uranium-234 activity ratio|param77510","","","",""),
("tephra_occurrence","GEOCHRON","Tephra / volcanic ash","Presence or abundance of tephra shards; correlation to a named tephra stored separately.","%","% or presence; PANGAEA has per-unit ids","Tephra/volcanic ash|param386","","","",""),
("be10_concentration","GEOCHRON","10Be concentration","Cosmogenic/meteoric 10Be per mass.","/g","atoms per g","Beryllium-10|param179133","","","",""),
("cl36_concentration","GEOCHRON","36Cl concentration","36Cl per mass (e.g. ice-wedge 36Cl/Cl dating).","/g","PANGAEA unit 10**4 atoms/g; 36Cl/Cl ratio not found as PANGAEA param","Chlorine-36|param170281","","","",""),
("pb210_unsupported","GEOCHRON","Unsupported (excess) 210Pb","Excess (unsupported) 210Pb activity, used for recent-sediment chronology.","Bq/kg","","Lead-210, unsupported|param102371","alternative unit dpm/g param6974","","",""),
("cs137_activity","GEOCHRON","137Cs activity","Fallout 137Cs activity, used as a chronomarker.","Bq/kg","decay-corrected date to state","Caesium-137, activity per mass|param4585","","","",""),
# ---------------- PALEO ----------------
("pollen_taxon_count","PALEO","Pollen/spore count per taxon","Number of grains of one taxon counted; taxon stored as qualifier (taxonomic backbone TBD).","{count}","PANGAEA stores each taxon as its own parameter","Salix|param3082","example only (Salix, counts); every taxon has its own PANGAEA parameter","","",""),
("pollen_sum","PALEO","Pollen sum","Total pollen counted (basis for percentages).","{count}","state what is included (terrestrial only?)","Pollen, total|param4490","","","",""),
("pollen_concentration","PALEO","Pollen concentration","Pollen grains per volume of sediment (marker method).","/cm3","PANGAEA separate id per unit; per-mass variant param8226 '#/g'","Pollen, total|param20490","","","",""),
("lycopodium_counted","PALEO","Marker spores counted","Exotic marker (Lycopodium) spores counted, for concentration calculation.","{count}","","Lycopodium spores counted|param8224","","","",""),
("plant_macrofossil_count","PALEO","Plant macrofossil count per taxon","Number of identified macro-remains (seeds, leaves...) of one taxon; per sample volume as qualifier.","{count}","taxon + organ qualifiers","Carex, seeds|param537813","example only (taxon + organ in the parameter name); every taxon/organ has its own PANGAEA parameter","","",""),
("diatom_taxon_count","PALEO","Diatom count per taxon","Valves counted of one taxon.","{count}","","Navicula rhynchocephala|param28223","example only; every taxon has its own PANGAEA parameter (separate ids for # and %)","","",""),
("diatom_concentration","PALEO","Diatom concentration","Total diatom valves per dry sediment mass.","10*6/g","","Diatoms, total, per unit sediment mass|param18823","","","",""),
("chironomid_head_capsules","PALEO","Chironomid head capsules","Chironomid larval head capsules per dry sediment mass.","/g","","Chironomidae, larvae, head capsules of dry mass|param82239","","","",""),
("chironomid_taxon_count","PALEO","Chironomid count per taxon","Head capsules of one chironomid taxon.","{count}","","Heterotrissocladius maeari-type|param155793","example only; every taxon has its own PANGAEA parameter","","",""),
("testate_amoebae_taxon_count","PALEO","Testate amoebae count per taxon","Tests counted of one testate amoeba taxon.","{count}","","Arcella vulgaris|param513717","example only; every taxon has its own PANGAEA parameter; no group-level testate-amoebae parameter found","","",""),
("vertebrate_remain_taxon","PALEO","Vertebrate remain identification","Taxon (and element) of an identified vertebrate bone/tooth/tissue; one row per specimen.","","categorical: taxon + skeletal element; PANGAEA uses taxon params","Mammuthus primigenius|param16748","example only; every taxon has its own PANGAEA parameter","","",""),
# ---------------- BIO ----------------
("amplicon_16s","BIO","16S rRNA amplicon sequencing","Marker-gene sequencing of prokaryotic 16S rRNA; value = archive accession (ENA/SRA).","","value: INSDC run/sample accession; MIxS checklist MIMARKS-survey (MIXS:0010008)","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type","","","target_gene|MIXS:0000044;MimarksS|MIXS:0010008"),
("amplicon_other_marker","BIO","Other marker-gene amplicon (ITS, 18S, trnL...)","Marker-gene sequencing of a non-16S locus; locus as qualifier.","","value: accession; locus in target_gene","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type","","","target_gene|MIXS:0000044;target_subfragment|MIXS:0000045"),
("metagenome","BIO","Shotgun metagenome","Shotgun sequencing of total community DNA; value = accession.","","MIxS checklist MIMS (MIXS:0010007)","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type","","","Mims|MIXS:0010007;seq_meth|MIXS:0000050"),
("sedadna_metabarcoding","BIO","sedaDNA metabarcoding","Ancient/sedimentary DNA metabarcoding (e.g. plant trnL P6); value = accession.","","MIxS Ancient extension (MIXS:0016024)","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type","","","Ancient|MIXS:0016024;target_gene|MIXS:0000044"),
("sedadna_shotgun","BIO","sedaDNA shotgun / capture","Shotgun or capture sequencing of ancient environmental DNA; value = accession.","","MIxS Ancient extension; record damage treatment","Accession number, genetics|param153190","PANGAEA stores the archive accession, not the sequencing type","","","Ancient|MIXS:0016024;damage_treatment|MIXS:0001385"),
("gene_copies_16s","BIO","16S rRNA gene copies (qPCR)","16S rRNA gene copy number per dry sediment mass.","/g","basis: dry mass","16S rRNA gene, copy number, per unit sediment dry mass|param552605","","","","org_count_qpcr_info|MIXS:0000099"),
("total_cell_count","BIO","Total cell count","Microscopic (e.g. DAPI/SYBR) total prokaryotic cell count.","/g","basis: wet or dry mass - state; PANGAEA example param is volume-based","Prokaryotes, abundance as single cells|param103534","PANGAEA unit 10**9 #/cm**3 (volume basis; found by all-PANGAEA lookup, absent from the permafrost harvest) - broader/lossy","","","organism_count|MIXS:0000103"),
("viable_cell_count","BIO","Viable / culturable count","Colony-forming units or MPN of culturable organisms.","/g","CFU or MPN per g; state medium and T","Bacteria, abundance in colony forming units|param142756","PANGAEA parameter is for bacteria only (CFU/g)","","","organism_count|MIXS:0000103"),
("microbial_biomass","BIO","Microbial biomass","Microbial biomass (e.g. fumigation-extraction C).","ug/g","state method","Microbial biomass as carbon per soil dry mass|param145882","PANGAEA parameter is carbon-based only","","","microbial_biomass|MIXS:0000650"),
("dna_concentration","BIO","Extracted DNA concentration","DNA concentration of the extract.","ng/uL","extract; also record mass extracted (samp_vol_we_dna_ext)","DNA concentration|param188060","","","",""),
("samp_store_temp","BIO","Sample storage temperature","Temperature at which the (sub)sample was stored before analysis (sample metadata).","Cel","","","","","","samp_store_temp|MIXS:0000110"),
("samp_mass_dna_ext","BIO","Sample mass for DNA extraction","Mass or volume of material used for nucleic-acid extraction (sample metadata).","g","","","","","","samp_vol_we_dna_ext|MIXS:0000111"),
("samp_decontamination","BIO","Sample decontamination pretreatment","Surface decontamination applied before extraction (e.g. core paring, bleach); sample metadata.","","free text/protocol","","","","","samp_decont_pretreat|MIXS:0001384"),
# ---------------- CONTAM ----------------
("hg_total","CONTAM","Total mercury","Total Hg in dry sediment/peat.","ug/kg","basis: dry mass (ug/kg = ng/g); PANGAEA also 'Mercury, total' param525569 [ng/g]","Mercury|param516576","","","","heavy_metals|MIXS:0000652"),
("methylmercury","CONTAM","Methylmercury","MeHg in dry sediment.","ug/kg","basis: dry mass, as Hg","Methylmercury|param551622","","","",""),
("trace_metal_concentration","CONTAM","Trace-metal concentration","Total concentration of one potentially toxic trace element (Pb, Zn, Cu, Cd, As, Ni, Cr...) in dry sediment; element as analyte qualifier.","mg/kg","dry mass; state digestion (total vs aqua regia)","Lead|param700;Zinc|param675;Copper|param86;Cadmium|param682;Arsenic|param677;Nickel|param84;Chromium|param87","one PANGAEA parameter per element","","","heavy_metals|MIXS:0000652"),
("pcb_sum","CONTAM","PCBs (sum)","Sum of polychlorinated biphenyls; congener list as qualifier.","ug/g","basis: dry mass; congener sum definition varies","Polychlorinated biphenyl|param53892","congeners have own ids (e.g. PCB 153 param53908)","","",""),
("hcb","CONTAM","Hexachlorobenzene","HCB concentration.","ug/g","basis: dry mass","Hexachlorobenzene|param53876","","","",""),
("pah_total","CONTAM","PAHs (total)","Sum of polycyclic aromatic hydrocarbons; compound list as qualifier.","ug/g","basis: dry mass","Polycyclic aromatic hydrocarbons|param53944","","","",""),
("ddt_sum","CONTAM","DDT and metabolites (sum)","Sum of DDT, DDE, DDD.","ng/g","basis: dry mass","Dichlorodiphenyltrichloroethane|param97962","PANGAEA parameter is DDT only (metabolites have own ids, e.g. param53322 p,p'-DDE); unit ug/kg = ng/g","","",""),
# ---------------- GEOTECH ----------------
("water_content_gravimetric_dry","GEOTECH","Gravimetric water content (dry-mass basis)","Mass of water (liquid + ice) divided by the oven-dry mass of the solids (dry-mass basis), x100; the geotechnical moisture content.","%","basis: dry mass; can exceed 100% in ice-rich ground. The CF v95 description of this name calls it 'wet-basis' yet defines it as water mass / dried-sample mass - internally inconsistent, follow the ratio. ISCN gwc ('Gravimentric % Moisture', sic) states no basis - lossy. MIxS water_content allows g/g or cm3/cm3, so it does not fix a basis - broader","Water content, dry mass|param734","the label is not proof of basis: PANGAEA.847262 stores under this parameter 19 values of exactly 100 % (3.45-8.15 m, rows without TOC or DBD), a value that only makes sense on a wet-mass basis (pure ice); see sources/pangaea_847262_water_column.csv and _basis_check.csv - confirm basis per dataset","layer:gwc","mass_ratio_of_moisture_to_dry_soil","water_content|MIXS:0000185"),
("water_content_gravimetric_wet","GEOTECH","Gravimetric water content (wet-mass basis)","Mass of water (liquid + ice) divided by the total wet mass of the sample (wet-mass basis), x100; cannot exceed 100 %.","%","basis: wet (total) mass; convert w_dry = w_wet/(100-w_wet)*100","Water content, wet mass|param19","PANGAEA.895541 column comment: (wet - dry)/wet; this param is also used for 'absolute water/ice content wt%' of frozen samples (PANGAEA.933256, .971244), i.e. it is where wet-basis ice content often sits","","",""),
("water_content_volumetric","GEOTECH","Volumetric water content","Volume of water per total volume.","%","basis: total volume","Water content, volumetric|param150990","","layer:vwc","volume_fraction_of_condensed_water_in_soil",""),
("unfrozen_water_fraction","GEOTECH","Unfrozen water fraction (basis: total water mass)","Mass of liquid water divided by the total water mass (liquid + ice) at a given sub-zero temperature.","%","basis: total moisture mass; temperature as qualifier","","","","mass_fraction_of_unfrozen_water_in_soil_moisture",""),
("liquid_limit","GEOTECH","Liquid limit","Water content at the plastic/liquid boundary (Atterberg).","%","gravimetric, dry basis; PANGAEA unitless id param90283 (also % id param129249)","Liquid limit|param90283","","","minimum_mass_ratio_of_water_to_dry_soil_for_soil_viscous_flow",""),
("plastic_limit","GEOTECH","Plastic limit","Water content at the semi-solid/plastic boundary (Atterberg).","%","gravimetric, dry basis","Plastic limit|param7049","","","minimum_mass_ratio_of_water_to_dry_soil_for_soil_plastic_behavior",""),
("specific_gravity","GEOTECH","Specific gravity of solids","Density of soil solids relative to water (Gs).","1","dimensionless; CF name text says 'dry soil sample' - closest available, treat as broader","Specific gravity|param90284","","","density_ratio_of_dry_soil_to_water",""),
("grain_density","GEOTECH","Grain (particle) density","Density of the mineral solids.","g/cm3","","Density, grain|param24","","","",""),
("porosity","GEOTECH","Porosity","Void volume per total volume.","%","basis: total volume; state whether frozen or thawed","Porosity|param26","PANGAEA unit '% vol'","","soil_porosity","porosity|MIXS:0000211"),
("thermal_conductivity_frozen","GEOTECH","Thermal conductivity (frozen)","Thermal conductivity of the frozen sample.","W/(m.K)","state measurement T and method (needle probe, divided bar)","Conductivity, thermal|param28","same PANGAEA param for frozen/unfrozen - state in METHOD/comment","","thermal_conductivity_of_frozen_ground",""),
("thermal_conductivity_unfrozen","GEOTECH","Thermal conductivity (thawed)","Thermal conductivity of the thawed sample.","W/(m.K)","state T and method","Conductivity, thermal|param28","","","soil_thermal_conductivity",""),
("salinity","GEOTECH","Salinity (pore water / sample)","Salt content of pore water or of the sample melt.","[ppth]","practical salinity or g/kg - state; CF canonical 1e-3; CF soil_water_salinity is salt content of soil water, so it fits pore water only (narrower)","Salinity|param716","","","soil_water_salinity","salinity|MIXS:0000183"),
("porewater_conductivity","GEOTECH","Pore-water electrical conductivity","EC of extracted pore water (salinity proxy).","mS/cm","25 C reference","Conductivity, porewater|param172988","","","",""),
("sample_temperature","GEOTECH","Temperature at sampling","Ground/sample temperature at the time and depth of collection.","Cel","CF canonical K","Temperature, in rock/sediment|param6766","","","temperature_in_ground","temp|MIXS:0000113"),
("thaw_strain","GEOTECH","Thaw strain","Fractional height (volume) loss of a frozen sample on thawing.","%","basis: frozen height/volume; state load","","no term found in PANGAEA lookups or CF v95","","",""),
("shear_strength_frozen","GEOTECH","Shear strength (frozen)","Shear strength of frozen soil.","kPa","CF canonical Pa","Shear strength, primary|param35","","","shear_strength_of_frozen_soil",""),
]

# Where a variable lands in the schema's data model (schema/ddl/schema.sql, read 2026-10-02).
# Default for every other row: measurement.variable_code. Format "table.column[=value]; ...";
# each table/column (and value, for CHECK-listed columns) is validated against schema.sql.
SCHEMA = HERE.parents[2] / "schema"
SCHEMA_SLOT = {
    "ice_type": "sample.ice_type_code",
    "cryostructure": "sample.cryostructure_code",
    "grain_size_class_fraction": "series.y_variable; series.series_kind=grain_size_distribution",
    "calibrated_age": "age_assignment.age_kind=calibrated_14c",
    "osl_age": "age_assignment.age_kind=osl",
    "irsl_age": "age_assignment.age_kind=irsl",
    "tephra_occurrence": "measurement.variable_code; age_assignment.age_kind=tephra",
    "cl36_concentration": "measurement.variable_code; age_assignment.age_kind=cl36",
    "lab_code": "measurement.lab_sample_code",
    "dated_material": "sample.material_type_code; sample.sample_kind=dated_fraction",
    "pollen_taxon_count": "assemblage.assemblage_kind=pollen_spores; taxon_count.value",
    "pollen_sum": "assemblage.total_count; assemblage.assemblage_kind=pollen_spores",
    "plant_macrofossil_count": "assemblage.assemblage_kind=plant_macrofossils; taxon_count.value",
    "diatom_taxon_count": "assemblage.assemblage_kind=diatoms; taxon_count.value",
    "chironomid_taxon_count": "assemblage.assemblage_kind=chironomids; taxon_count.value",
    "testate_amoebae_taxon_count": "assemblage.assemblage_kind=testate_amoebae; taxon_count.value",
    "vertebrate_remain_taxon": "assemblage.assemblage_kind=vertebrate_remains; taxon_count.value",
    "amplicon_16s": "external_record.accession; assemblage.assemblage_kind=microbial_16s",
    "amplicon_other_marker": "external_record.accession; assemblage.assemblage_kind=dna_metabarcoding",
    "metagenome": "external_record.accession",
    "sedadna_metabarcoding": "external_record.accession; assemblage.assemblage_kind=dna_metabarcoding",
    "sedadna_shotgun": "external_record.accession",
    "samp_decontamination": "sample.preparation_as_given",
    "co2_production_aerobic": "measurement.variable_code; series.series_kind=incubation_time_series",
    "ch4_production_anaerobic": "measurement.variable_code; series.series_kind=incubation_time_series",
}

# Crosswalk: schema/vocab_provisional/provisional_terms.csv (slot=variable) -> this vocabulary.
# match = how OUR term relates to the provisional term: exact / broader (ours covers more) /
# narrower / lossy (information lost in either direction) / none (deliberately not a variable here).
XW = {
    "d18O_water": ("d18o_water", "exact", ""), "dD_water": ("d2h_water", "exact", ""),
    "d_excess": ("d_excess", "exact", ""),
    "dD_d18O_slope": ("", "none", "statistic over a set of samples; belongs to aggregate-level results, not a sample variable"),
    "dD_d18O_intercept": ("", "none", "as dD_d18O_slope"), "dD_d18O_r2": ("", "none", "as dD_d18O_slope"),
    "ec_water": ("electrical_conductivity_water", "exact", ""), "ph_water": ("ph_water", "exact", ""),
    "doc_water": ("doc_concentration", "broader", "ours also covers leachates; matrix comes from sample.material_type_code"),
    "dic_water": ("dic", "exact", ""), "chloride_water": ("cl", "exact", ""), "sulfate_water": ("so4", "exact", ""),
    "nitrate_water": ("no3", "exact", ""), "bicarbonate_water": ("hco3", "exact", ""), "calcium_water": ("ca", "exact", ""),
    "potassium_water": ("k", "exact", ""), "magnesium_water": ("mg", "exact", ""), "sodium_water": ("na", "exact", ""),
    "toc_mass_fraction": ("total_organic_carbon", "exact", ""), "tn_mass_fraction": ("total_nitrogen", "exact", ""),
    "tc_mass_fraction": ("total_carbon", "exact", ""), "tic_mass_fraction": ("total_inorganic_carbon", "exact", ""),
    "ts_mass_fraction": ("total_sulfur", "exact", ""), "c_n_ratio": ("toc_tn_ratio_mass", "exact", "both are TOC/TN by mass"),
    "d13C_org": ("d13c_toc", "exact", ""), "hydrogen_index": ("hydrogen_index", "exact", ""),
    "oxygen_index": ("oxygen_index", "exact", ""), "dry_bulk_density": ("dry_bulk_density", "exact", ""),
    "magnetic_susceptibility_vol": ("magnetic_susceptibility_volume", "exact", ""),
    "water_content_dry_basis_as_labelled": ("water_content_gravimetric_dry", "lossy", "source label says dry basis but basis is questionable; keep the schema's qc flag"),
    "gravimetric_water_content_dry_basis": ("water_content_gravimetric_dry", "exact", ""),
    "volumetric_water_content": ("water_content_volumetric", "exact", ""),
    "water_mass_per_volume": ("", "none", "no equivalent here; derivable from water content x bulk density - PI to decide"),
    "visible_ice_volume_fraction": ("visible_ice_content", "exact", ""),
    "porewater_salinity": ("salinity", "broader", "ours also covers salinity of sample melt; provisional unit g/kg, ours [ppth]"),
    "liquid_limit": ("liquid_limit", "exact", ""), "plastic_limit": ("plastic_limit", "exact", ""),
    "mercury_total_solid": ("hg_total", "exact", "ng/g = ug/kg"),
    "c14_age_conventional": ("radiocarbon_age", "exact", ""), "grain_size_mean": ("grain_size_mean", "exact", ""),
    "sample_count": ("", "none", "metadata of an aggregate, not a measurement"),
    "pollen_concentration": ("pollen_concentration", "exact", ""),
    "bulk_density_unspecified": ("bulk_density_unspecified", "exact", ""),
}

# How OUR variable relates to the mapped PANGAEA parameter (same reading as the crosswalks:
# "our term is <status> the PANGAEA term"). Default: exact if a PANGAEA id is mapped, none if not.
# exact = same quantity/basis judged from PANGAEA name, unit and any column comments (PANGAEA
# parameter records in pan-md carry no formal definition); narrower = ours is more specific
# (PANGAEA needs METHOD/comment to say what ours says); broader = ours covers more (e.g. one row
# for all analytes/taxa, or ice + pore water); lossy = bases differ (conversion not exact).
PG_STATUS = {
    **{c: "narrower" for c in [
        "ice_content_gravimetric", "ph_sediment", "toc_tn_ratio_mass", "d15n_bulk", "delta14c_om", "ph_water",
        "radiocarbon_age", "radiocarbon_age_error", "calibrated_age", "lab_code", "osl_age", "irsl_age",
        "thermal_conductivity_frozen", "thermal_conductivity_unfrozen", "salinity", "sample_temperature",
        "shear_strength_frozen", "amplicon_16s", "amplicon_other_marker", "metagenome",
        "sedadna_metabarcoding", "sedadna_shotgun"]},
    **{c: "broader" for c in [
        "xrf_scanner_counts", "bulk_mineral_content", "clay_mineral_fraction", "major_oxide_content",
        "element_concentration", "trace_metal_concentration", "n_alkane_concentration", "brgdgt_concentration",
        "d13c_n_alkane", "d2h_n_alkane", "d18o_water", "d2h_water", "n2o_mixing_ratio", "pollen_taxon_count",
        "plant_macrofossil_count", "diatom_taxon_count", "chironomid_taxon_count", "testate_amoebae_taxon_count",
        "vertebrate_remain_taxon", "viable_cell_count", "microbial_biomass", "ddt_sum"]},
    "total_cell_count": "lossy",
}
PG_STATUS_VALUES = {"exact", "broader", "narrower", "lossy", "none"}

def load_shortnames():
    f = S / "pangaea_param_shortnames_resolved.csv"
    if not f.exists():
        return {}
    return {r["param_id"]: r["short_names"] for r in csv.DictReader(open(f, encoding="utf-8"))}

def parse_schema():
    """table -> (set of columns, block text) from schema.sql."""
    txt = (SCHEMA / "ddl" / "schema.sql").read_text(encoding="utf-8")
    tables = {}
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", txt, re.S):
        cols = set(re.findall(r"^\s+([a-z_][a-z0-9_]*)\s+(?:TEXT|REAL|INTEGER)", m.group(2), re.M))
        tables[m.group(1)] = (cols, m.group(2))
    return tables

def check_slot(spec, tables):
    errs = []
    for part in [p.strip() for p in spec.split(";")]:
        tc, _, val = part.partition("=")
        t, _, c = tc.partition(".")
        if t not in tables: errs.append(f"table {t} missing"); continue
        cols, block = tables[t]
        if c not in cols: errs.append(f"column {t}.{c} missing")
        if val and f"'{val}'" not in block: errs.append(f"value {val} not in {t} CHECK list")
    return errs

def load_pangaea():
    known = set()
    for r in csv.DictReader(open(S / "pangaea_param_harvest.csv", encoding="utf-8")):
        known.add((r["param_id"], html.unescape(r["name"])))
    for line in open(S / "pangaea_lookup_log.jsonl", encoding="utf-8"):
        for pid, name, unit, n in json.loads(line)["params"]:
            known.add((pid, name))
    return known

def load_harvest_counts():
    """param_id -> number of distinct datasets in the permafrost harvest (computed by harvest_pangaea_params.py)."""
    return {r["param_id"]: r["n_datasets"] for r in csv.DictReader(open(S / "pangaea_param_harvest.csv", encoding="utf-8"))}

def load_all_ids():
    """every PANGAEA param/geocode id seen in any saved PANGAEA evidence file (for ids quoted in notes)."""
    ids = set(load_harvest_counts())
    for line in open(S / "pangaea_lookup_log.jsonl", encoding="utf-8"):
        ids.update(p[0] for p in json.loads(line)["params"])
    for fn in ("pangaea_age_method_tally.csv", "pangaea_icecontent_comments.csv"):
        ids.update(r["param_id"] for r in csv.DictReader(open(S / fn, encoding="utf-8")))
    return ids

def main():
    pg = load_pangaea()
    hn = load_harvest_counts()
    allids = load_all_ids()
    tables = parse_schema()
    shortnames = load_shortnames()
    unknown = (set(SCHEMA_SLOT) | set(PG_STATUS)) - {v[0] for v in V}
    assert not unknown, f"SCHEMA_SLOT codes not in V: {unknown}"
    cfroot = ET.parse(S / "cf-standard-name-table.xml").getroot()
    cf = {e.get("id") for e in cfroot.findall("entry")}
    mx = yaml.safe_load((S / "mixs_v7.0.1.yaml").read_text(encoding="utf-8"))
    mslots = {k: (v or {}).get("slot_uri") for k, v in mx["slots"].items()}
    mclass = {k: (v or {}).get("class_uri") for k, v in mx["classes"].items()}
    iscn = {f"{r['data_table']}:{r['data_column']}" for r in csv.DictReader(open(S / "ISCN_vocabularyList.csv", encoding="utf-8"))}
    codes = [v[0] for v in V]
    dup = [c for c, n in Counter(codes).items() if n > 1]
    assert not dup, dup
    rep, out = [], []
    for (code, fam, label, defin, unit, unote, pgs, pgm, isc, cfn, mix) in V:
        ok, nmap, refs = True, 0, []
        pname = pid = npf = ""
        if pgs:
            nmap += 1; names, ids = [], []
            for item in pgs.split(";"):   # several items = analyte-qualified variable
                n_, i_ = item.split("|"); names.append(n_); ids.append(i_)
                if (i_, n_) not in pg:
                    ok = False; rep.append(f"FAIL pangaea {code}: {i_} '{n_}'")
            pname, pid = "; ".join(names), "; ".join(ids)
            ns = [hn.get(i, "") for i in ids]
            npf = "; ".join(n if n else "-" for n in ns) if any(ns) else ""
            refs.append("PANGAEA-ES(permafrost harvest)" if all(ns) else
                        "PANGAEA-ES(all-PANGAEA lookup)" if not any(ns) else "PANGAEA-ES(harvest+lookup)")
        for qid in re.findall(r"\b((?:param|geocode)\d+)\b", pgm + " " + unote):
            if qid not in allids:
                ok = False; rep.append(f"FAIL note-id {code}: {qid} not in any saved PANGAEA evidence file")
        if cfn:
            nmap += 1; refs.append("CF-v95")
            if cfn not in cf: ok = False; rep.append(f"FAIL cf {code}: {cfn}")
        if isc:
            nmap += 1; refs.append("ISCN-vocabularyList")
            for f in isc.split(";"):
                if f not in iscn: ok = False; rep.append(f"FAIL iscn {code}: {f}")
        mterms = []
        if mix:
            nmap += 1; refs.append("MIxS-v7.0.1")
            for t in mix.split(";"):
                name, mid = t.split("|")
                uri = mslots.get(name) or mclass.get(name)
                if uri != mid: ok = False; rep.append(f"FAIL mixs {code}: {name} expected {mid} got {uri}")
                mterms.append(f"{name} ({mid})")
        pst = PG_STATUS.get(code, "exact" if pgs else "none")
        if pst not in PG_STATUS_VALUES or (pgs and pst == "none") or (not pgs and pst != "none"):
            ok = False; rep.append(f"FAIL pangaea_status {code}: {pst} (pangaea id {'present' if pgs else 'absent'})")
        abbr = ""
        if pgs:
            ab = [shortnames.get(i, "UNRESOLVED") for i in pid.split("; ")]
            abbr = "; ".join(ab)
            if "UNRESOLVED" in ab: rep.append(f"WARN abbreviation unresolved {code}: {pid}")
        slot = SCHEMA_SLOT.get(code, "measurement.variable_code")
        serr = check_slot(slot, tables)
        if serr: ok = False; rep.append(f"FAIL schema_slot {code}: {serr}")
        status = "verified" if ok and nmap else "unverified"
        if not nmap: rep.append(f"NOMAP {code}: no external term; definition is ours")
        out.append({"variable_code": code, "family": fam, "label": label, "definition": defin,
                    "canonical_unit": unit, "unit_notes": unote,
                    "pangaea_parameter_name": pname, "pangaea_parameter_abbreviation": abbr,
                    "pangaea_parameter_id": pid, "pangaea_status": pst,
                    "pangaea_n_permafrost_datasets": npf, "pangaea_notes": pgm,
                    "iscn_template_field": isc.replace(";", "; "), "cf_standard_name": cfn,
                    "mixs_term": "; ".join(mterms), "schema_slot": slot,
                    "source_refs": "; ".join(refs), "status": status})
    cols = list(out[0].keys())
    with open(HERE / "measurement_variables.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(out)
    # crosswalk of the schema's provisional variable codes
    prov = [r for r in csv.DictReader(open(SCHEMA / "vocab_provisional" / "provisional_terms.csv", encoding="utf-8"))
            if r["slot"] == "variable"]
    mine = {r["variable_code"]: r for r in out}
    xrows = []
    for r in prov:
        tgt, match, note = XW.get(r["code"], ("", "MISSING", "not yet crosswalked"))
        if match == "MISSING": rep.append(f"FAIL crosswalk: provisional {r['code']} not mapped")
        if tgt and tgt not in mine: rep.append(f"FAIL crosswalk: target {tgt} not a variable_code")
        xrows.append({"provisional_code": r["code"], "provisional_label": r["label"],
                      "provisional_unit": r["canonical_unit"], "provisional_family": r["family"],
                      "variable_code": tgt, "family": mine[tgt]["family"] if tgt in mine else "",
                      "canonical_unit": mine[tgt]["canonical_unit"] if tgt in mine else "",
                      "match": match, "note": note})
    extra = set(XW) - {r["code"] for r in prov}
    if extra: rep.append(f"FAIL crosswalk: codes not in provisional_terms.csv: {sorted(extra)}")
    with open(HERE / "crosswalk_schema_provisional_variables.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(xrows[0].keys())); w.writeheader(); w.writerows(xrows)
    rep.append(f"crosswalk rows {len(xrows)}; match {dict(Counter(x['match'] for x in xrows))}")
    fams = Counter(r["family"] for r in out)
    st = Counter(r["status"] for r in out)
    cnt = {k: sum(1 for r in out if r[k]) for k in ["pangaea_parameter_id", "iscn_template_field", "cf_standard_name", "mixs_term"]}
    pref = Counter(x for r in out for x in r["source_refs"].split("; ") if x.startswith("PANGAEA"))
    rep.append(f"pangaea_status {dict(Counter(r['pangaea_status'] for r in out))}; "
               f"no PANGAEA equivalent ({sum(1 for r in out if r['pangaea_status'] == 'none')}): "
               + ", ".join(r["variable_code"] for r in out if r["pangaea_status"] == "none"))
    summary = [f"rows {len(out)}", f"families {dict(sorted(fams.items()))}", f"status {dict(st)}", f"filled {cnt}",
               f"pangaea evidence type {dict(pref)}",
               f"pangaea known pairs {len(pg)}; cf entries {len(cf)}; mixs slots {len(mslots)}; iscn fields {len(iscn)}"]
    (S / "validation_report.txt").write_text("\n".join(summary + rep) + "\n", encoding="utf-8")
    print("\n".join(summary + rep))

if __name__ == "__main__":
    main()
