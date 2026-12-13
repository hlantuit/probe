"""Write loader-format vocabulary CSVs (columns: slot,code,label,definition,source_ref,canonical_unit,family)
for the schema's loader (schema/gidb/loader.py), plus crosswalks and the ENVO triad table.
Every external term is validated against a local copy of its source (see VERIFICATION.md):
  PANGAEA methods  -> sources/pangaea_event_methods.csv / pangaea_column_methods.csv (id + exact name)
  FAIR template    -> sources/loader_sources/fair_*.csv (extracted from the template xlsx)
  OGC OMS          -> schema/sources/standards/oms_pangaea_mixs/ogc_20-082r4_oms.txt (strings)
  SPDX             -> sources/loader_sources/spdx_licenses.json (licenseId, not deprecated)
  Darwin Core      -> sources/loader_sources/tdwg_rs_terms.csv (quoted example strings)
  GGD318           -> sources/loader_sources/ggd318-v002-userguide.txt (value table lines)
  ENVO             -> sources/loader_sources/envo_verified_terms.csv (OLS4 id/label/obsolete/ancestors)
  MIxS             -> sources/mixs_v7.0.1.yaml (slot_uri / class_uri)
  schema units     -> schema/gidb/units.py (_ALIASES target codes)
  provisional      -> schema/vocab_provisional/provisional_terms.csv (every code mapped)
Outputs: loader/*.csv, crosswalks/*.csv, envo_mixs_permafrost.csv, sources/loader_validation_report.txt
"""
import csv, json, re
from collections import Counter
from pathlib import Path
import yaml

H = Path(__file__).parent
S = H / "sources"; LS = S / "loader_sources"
OUT = H / "loader"; XWD = H / "crosswalks"
SCHEMA = H.parents[2] / "schema"
COLS = ["slot", "code", "label", "definition", "source_ref", "canonical_unit", "family"]
SNAKE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
REP = []
def fail(msg): REP.append("FAIL " + msg)

# ------------------------------------------------------------------ evidence
def rd(p): return list(csv.DictReader(open(p, encoding="utf-8")))
PG_EV = {r["method_id"]: r for r in rd(S / "pangaea_event_methods.csv")}
PG_COL = {r["method_id"]: r for r in rd(S / "pangaea_column_methods.csv")}
FAIR_CM = {r["collection_method"]: r for r in rd(LS / "fair_collection_methods.csv")}
FAIR_ST = {r["term"]: r for r in rd(LS / "fair_sample_types.csv")}
FAIR_SI = {r["term"]: r for r in rd(LS / "fair_site_types.csv")}
OMS = (SCHEMA / "sources" / "standards" / "oms_pangaea_mixs" / "ogc_20-082r4_oms.txt").read_text(encoding="utf-8")
SPDX = {l["licenseId"]: l for l in json.load(open(LS / "spdx_licenses.json", encoding="utf-8"))["licenses"]}
SPDX_VER = json.load(open(LS / "spdx_licenses.json", encoding="utf-8"))["licenseListVersion"]
DWC = {r["term_localName"]: r for r in rd(LS / "tdwg_rs_terms.csv")}
GGD = (LS / "ggd318-v002-userguide.txt").read_text(encoding="utf-8")
HEG = (LS / "heginbottometal_1993.txt").read_text(encoding="utf-8")
ENVO = {r["obo_id"]: r for r in rd(LS / "envo_verified_terms.csv")}
MIXS = yaml.safe_load((S / "mixs_v7.0.1.yaml").read_text(encoding="utf-8"))
MIXS_URI = {**{k: (v or {}).get("slot_uri") for k, v in MIXS["slots"].items()},
            **{k: (v or {}).get("class_uri") for k, v in MIXS["classes"].items()}}
UNITS_TXT = (SCHEMA / "gidb" / "units.py").read_text(encoding="utf-8")
ALIAS_BLOCK = UNITS_TXT[UNITS_TXT.index("_ALIASES = {"):UNITS_TXT.index("\n}\n", UNITS_TXT.index("_ALIASES = {"))]
SCHEMA_UNITS = set(re.findall(r'\(\s*"([^"]+)"\s*,\s*[0-9.]+\s*\)', ALIAS_BLOCK))
PROV = rd(SCHEMA / "vocab_provisional" / "provisional_terms.csv")

def pg_refs(spec, code):
    """spec 'ev:11549|Rotary core drilling;col:65|Grain size, sieving' -> source_ref text; validated."""
    out = []
    for item in [x for x in re.split(r";(?=(?:ev|col):)", spec) if x]:
        kind, rest = item.split(":", 1); mid, name = rest.split("|", 1)
        table = PG_EV if kind == "ev" else PG_COL
        r = table.get(mid)
        if r is None or r["name"] != name:
            fail(f"pangaea method {code}: {kind} method{mid} {name!r} not found (have {r['name'] if r else None!r})")
            continue
        ab = f" [{r['abbreviation']}]" if r["abbreviation"] else ""
        out.append(f"PANGAEA {'event METHOD/DEVICE' if kind == 'ev' else 'column METHOD'} '{name}'{ab} (method{mid}; {r['n_datasets']} datasets in methods harvest)")
    return "; ".join(out)

def write(fn, rows, cols=COLS, folder=OUT):
    folder.mkdir(exist_ok=True)
    with open(folder / fn, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)

def check_codes(rows, slot, allow_non_snake=False):
    codes = [r["code"] for r in rows]
    for c, n in Counter(codes).items():
        if n > 1: fail(f"{slot}: duplicate code {c}")
    if not allow_non_snake:
        for c in codes:
            if not SNAKE.match(c): fail(f"{slot}: code not snake_case: {c}")

def prov_codes(slot): return {r["code"]: r for r in PROV if r["slot"] == slot}

# ------------------------------------------------------------------ 1. method
# code, family, label, definition, PANGAEA refs, other refs
METHODS = [
 ("visual_cryostratigraphic_description", "cryostratigraphy", "Visual cryostratigraphic description",
  "Macroscopic description of ice type, cryostructure and visible ice content of a core or exposure.", "col:268|Visual description", ""),
 ("gravimetric_oven_drying", "cryostratigraphy", "Gravimetric water/ice content by oven drying",
  "Water (ice) content from the mass loss of a weighed sample dried to constant mass in an oven; drying temperature and duration are recorded in method.description (values as stated by the source).",
  "col:16190|Weighing samples before and after drying at 50°C;col:6236|Gravimetric analysis;col:772|Gravimetric estimate", ""),
 ("freeze_drying_mass_loss", "cryostratigraphy", "Gravimetric water/ice content by freeze-drying",
  "Water (ice) content from the mass loss of a weighed sample during freeze-drying.",
  "col:8222|Weight loss during freeze-drying;col:16760|Calculated from weight loss after freeze drying", ""),
 ("bulk_density_mass_volume", "sediment", "Bulk density from mass and sample volume",
  "Bulk density computed as (wet or dry) mass of a sample of known volume divided by that volume.",
  "col:159|Calculated from mass/volume;col:7674|Dry mass per unit sample volume;col:4791|Calculated from dry weight/volume", ""),
 ("grain_size_sieving", "sediment", "Grain size by dry/wet sieving", "Particle-size fractions separated with sieves of stated mesh.", "col:65|Grain size, sieving", ""),
 ("grain_size_sieving_settling_tube", "sediment", "Grain size by sieving and settling tube",
  "Coarse fraction by sieving, fine fraction by settling velocity in a settling tube.", "col:54|Grain size, sieving/settling tube", ""),
 ("grain_size_laser_diffraction", "sediment", "Grain size by laser diffraction",
  "Volume-based particle-size distribution from laser diffraction (instrument recorded in method.instrument).",
  "col:23|Grain size, LASER Particle Sizer;col:9170|Grain size, Malvern Instrument Inc., Mastersizer 3000;col:4808|Beckman Coulter Laser diffraction particle size analyzer LS 200;col:15751|Particle size analyzer, Malvern Panalytical, Mastersizer 3000 laser diffraction", ""),
 ("grain_size_sieve_hydrometer", "sediment", "Grain size by sieving and hydrometer",
  "Coarse fraction by sieving, fine fraction by hydrometer sedimentation (engineering practice).", "",
  "no PANGAEA METHOD in the harvest; ASTM/ISO hydrometer standards not opened (paywalled) - UNVERIFIED"),
 ("grain_size_statistics_folk_ward", "sediment", "Grain-size statistics (Folk-type graphic measures)",
  "Mean, sorting, skewness, kurtosis computed from a grain-size distribution with graphic (Folk-type) formulae.", "col:80|Calculated after FOLK", ""),
 ("magnetic_susceptibility_bartington", "sediment", "Magnetic susceptibility, Bartington loop/bulk sensor",
  "Low-field magnetic susceptibility measured with a Bartington MS2 system (loop sensor on cores or bulk sensor on discrete samples).",
  "col:79|Magnetic susceptibility meter, Bartington MS2C coil sensor;col:3007|Magnetic susceptibility meter, Bartington MS2B bulk sensor 4600 Hz;col:3006|Magnetic susceptibility meter, Bartington MS2B bulk sensor 460 Hz", ""),
 ("multi_sensor_core_logger", "sediment", "Multi-sensor core logging",
  "Non-destructive whole-core logging of gamma density, magnetic susceptibility and P-wave velocity (GEOTEK MSCL).",
  "col:22|Multi-Sensor Core Logger 14, GEOTEK;col:4731|Multi-Sensor Core Logger (MSCL), GEOTEK", ""),
 ("xrf_bulk", "sediment", "X-ray fluorescence, bulk sample", "Elemental / major-oxide composition of a homogenised bulk sample by XRF.", "col:36|X-ray fluorescence (XRF)", ""),
 ("xrf_core_scanner", "sediment", "X-ray fluorescence core scanning",
  "Element intensities (counts) scanned along a split core surface; semi-quantitative.",
  "col:6496|X-ray fluorescence core scanner (XRF), AWI;col:9063|X-ray fluorescence core scanner (XRF), Avaatech", ""),
 ("xrf_portable", "sediment", "Portable XRF", "Element concentrations from a hand-held/portable XRF device; semi-quantitative.", "col:12793|Portable X-ray fluorescence device", ""),
 ("xrd_bulk_mineralogy", "sediment", "X-ray diffraction, bulk mineralogy", "Mineral composition of a bulk powder by XRD.",
  "col:572|X-ray diffraction, bulk mineralogy;col:12|X-ray diffraction (XRD)", ""),
 ("xrd_clay_mineralogy", "sediment", "X-ray diffraction, clay fraction", "Clay-mineral assemblage of the <2 um fraction by XRD.", "col:2|X-ray diffraction TEXTUR, clay fraction", ""),
 ("icp_oes", "sediment", "ICP-OES", "Element concentrations by inductively coupled plasma optical emission spectrometry (digests or waters).",
  "col:475|ICP-OES, Inductively coupled plasma - optical emission spectrometry;col:8359|ICP-OES, Perkin-Elmer, Optima 3000XL", ""),
 ("pycnometry", "geotechnical_thermal", "Gas/fluid pycnometry", "Particle (grain) density or volume by pycnometer.", "col:16|Pycnometer (Micromeritics)", ""),
 ("elemental_analysis_combustion", "organic_carbon", "Elemental analysis by dry combustion (C, N, S)",
  "TC, TN, TS (and TOC after carbonate removal) by high-temperature combustion in an elemental analyser.",
  "col:5247|Carbon and nitrogen and sulfur (CNS) isotope element analyzer, Elementar, Vario EL III;col:20|Element analyser CHN, LECO;col:7677|Carbon and nitrogen and sulfur (CNS) isotope element analyzer, Elementar, Elementar Vario MAX Cube;col:4909|Carbon/nitrogen analyser", ""),
 ("toc_tic_temperature_ramp", "organic_carbon", "TOC/TIC by temperature-ramped combustion",
  "TOC and TIC separated by temperature-ramped combustion (e.g. Elementar soli TOC cube).",
  "col:15744|Carbon Analyzer, Elementar, soli TOC cube;col:13306|Element analyzer, vario Cube SoliTOC", ""),
 ("loss_on_ignition", "organic_carbon", "Loss on ignition", "Mass loss of a dried sample on ignition at a stated temperature.", "col:9914|Loss on ignition", ""),
 ("ea_irms", "organic_carbon", "Elemental analyser - isotope ratio mass spectrometry",
  "d13C / d15N of solids by combustion in an elemental analyser coupled to an IRMS.",
  "col:4817|Element analyser isotope ratio mass spectrometer (EA-IRMS);col:8685|Thermo Scientific Flash 2000-Delta V Plus IRMS", ""),
 ("rock_eval_pyrolysis", "organic_carbon", "Rock-Eval pyrolysis", "Programmed pyrolysis/oxidation giving S1, S2, Tmax, HI, OI.", "col:33|Rock eval pyrolysis (Behar et al., 2001)", ""),
 ("gc_ms_lipid_biomarkers", "organic_carbon", "GC-MS / GC-FID of lipid biomarkers",
  "Extraction and gas chromatography (MS or FID detection) of n-alkanes, n-fatty acids, n-alcohols and related lipids.",
  "col:12210|Gas chromatograph-mass spectrometer;col:279|Gas chromatography - Mass spectrometry (GC-MS);col:6741|Gas chromatography - Flame Ionization Detection (GC-FID)", ""),
 ("hplc_ms_gdgt", "organic_carbon", "HPLC-MS of GDGTs", "Liquid chromatography-mass spectrometry of glycerol dialkyl glycerol tetraethers.",
  "col:7716|High Performance Liquid Chromatography (HPLC-APCI-MS);col:8833|Liquid chromatography-mass spectrometry (LC-MS)", ""),
 ("doc_high_temperature_combustion", "organic_carbon", "DOC by high-temperature catalytic oxidation",
  "Dissolved organic carbon of filtered water by high-temperature catalytic oxidation (TOC analyser).",
  "col:14746|High temperature catalytic oxidation (Shimadzu TOC-VCPH);col:6488|Total organic carbon analyzer (TOC-VCPH)", ""),
 ("radiocarbon_ams", "geochronology", "Radiocarbon dating by AMS", "14C content/age measured by accelerator mass spectrometry.",
  "col:58|Age, 14C AMS;col:12495|Accelerator mass spectrometry (AMS), radiocarbon ages;col:10141|Age, 14C AMS, Mini Carbon Dating System (MICADAS)", ""),
 ("radiocarbon_conventional", "geochronology", "Radiocarbon dating by decay counting", "14C age by conventional (decay-counting) methods.", "col:136|Age, 14C conventional", ""),
 ("radiocarbon_calibration", "geochronology", "Radiocarbon calibration / age-depth modelling",
  "Conversion of 14C ages to calendar ages with a named calibration curve and software (incl. Bayesian age-depth models); curve and software in method.description.",
  "col:415|Age, 14C calibrated;col:8748|Age, 14C calibrated, IntCal13 (Reimer et al., 2013);col:13099|Age, 14C calibrated, IntCal20 (Reimer et al. 2020);col:12331|Age, 14C calibrated, Bacon 2.2 (Blaauw and Christen, 2011)", ""),
 ("osl_quartz", "geochronology", "Optically stimulated luminescence (quartz)", "Burial age from the OSL signal of quartz (equivalent dose / dose rate).", "col:224|Age, optical stimulated luminescence (OSL)", ""),
 ("irsl_feldspar", "geochronology", "Infrared stimulated luminescence (feldspar, IRSL/pIRIR)", "Burial age from the IRSL or post-IR IRSL signal of feldspar.",
  "col:212|Age, infrared stimulated luminescence (IR-OSL);col:13077|Age, post-infrared infrared stimulated luminescence (pIRIR-OSL)", ""),
 ("thermoluminescence", "geochronology", "Thermoluminescence dating", "Age from the thermoluminescence signal.", "col:5394|Thermoluminescence", ""),
 ("u_th_series_dating", "geochronology", "Uranium-thorium series dating", "Age from 230Th/234U disequilibrium.", "col:387|Age, Uranium-Thorium", ""),
 ("tephrochronology", "geochronology", "Tephrochronology", "Age by correlation of a tephra layer to a dated eruption.", "col:13671|Age, tephra-chronostratigraphy", ""),
 ("pb210_cs137_radiometric", "geochronology", "210Pb / 137Cs radiometric dating",
  "Recent-sediment chronology from unsupported 210Pb (alpha or gamma spectrometry) and 137Cs (gamma spectrometry).",
  "col:419|Age, 210Pb;col:14135|Alpha spectrometry quadratic propagation;col:14136|Gamma spectrometry quadratic propagation", ""),
 ("irms_water_isotopes", "water_chemistry_isotopes", "Water stable isotopes by IRMS",
  "d18O and dD of water/ice melt by isotope ratio mass spectrometry (equilibration or reduction).",
  "col:46|Mass spectrometer Finnigan Delta-S;col:60|Mass spectrometer Finnigan Delta-E;col:14040|Delta-V continuous flow isotope ratio mass spectrometer (CF-IRMS) with GasBench;col:250|Isotope ratio mass spectrometry", ""),
 ("crds_water_isotopes", "water_chemistry_isotopes", "Water stable isotopes by laser spectroscopy (CRDS)",
  "d18O and dD of water/ice melt by cavity ring-down spectroscopy.",
  "col:10630|Cavity ring-down spectroscopy (CRDS), Picarro Inc., L2130-i;col:9209|Cavity ring-down spectroscopy (CRDS), Picarro Inc., L21301i", ""),
 ("ion_chromatography", "water_chemistry_isotopes", "Ion chromatography", "Major anions/cations of water by ion chromatography.",
  "col:8068|Ion chromatograph, Dionex Corporation, DX-320;col:13058|Ion chromatography, Akvilon, Stayer-M;col:15549|Ion Chromatography System (ICS), Thermo Scientific, Dionex ICS-2100", ""),
 ("titration_alkalinity", "water_chemistry_isotopes", "Titration (alkalinity / HCO3)", "Alkalinity or bicarbonate by (potentiometric) acid titration.",
  "col:158|Titration;col:6432|Titration potentiometric, 794 Basic Titrino (Metrohm);col:13726|Potentiometric pH endpoint titration (HCO3 / alkalinity), 794 Basic Titrino, Metrohm", ""),
 ("potentiometric_ph", "water_chemistry_isotopes", "pH by glass electrode", "pH of water or sediment suspension with a pH electrode/meter.",
  "col:9974|WTW MultiLab 540;col:16403|pH meter (Orion Versa Star Pro, Thermo Fisher Scientific)", ""),
 ("conductometry", "water_chemistry_isotopes", "Electrical conductivity (conductometry)", "Electrical conductivity of water or extracts with a conductivity cell; salinity may be derived from it.",
  "col:661|Conductometry;col:16708|Handheld meter, WTW, Cond 340i", ""),
 ("porewater_rhizon_extraction", "water_chemistry_isotopes", "Pore-water extraction with Rhizon samplers", "Pore water drawn from (thawed) sediment through porous Rhizon samplers.",
  "col:13600|Pore water extracted by Rhizone samplers", ""),
 ("gas_chromatography", "gases", "Gas chromatography (CH4, CO2, N2O)", "Gas concentrations by gas chromatography (FID/TCD/ECD detection).",
  "col:19|Gas chromatography;col:14697|Gas chromatograph, Agilent, 7890A; with flame ionization detection (FID);col:8860|Gas chromatography, Agilent GC 7890", ""),
 ("headspace_gas_chromatography", "gases", "Headspace gas chromatography", "Dissolved or sediment-bound gas equilibrated into a headspace and analysed by GC.", "col:12143|Headspace gas chromatography", ""),
 ("laboratory_incubation", "gases", "Laboratory incubation (CO2/CH4 production)", "Aerobic/anaerobic incubation of thawed material with repeated gas analysis; temperature and duration in method.description.",
  "ev:7423|Experiment", "PANGAEA records incubations as event METHOD 'Experiment'; no incubation-specific METHOD term found"),
 ("pollen_counting", "palaeoecology", "Pollen and spore counting", "Light-microscope identification and counting of pollen/spores (with exotic marker for concentrations).", "col:204|Counting, palynology", ""),
 ("diatom_counting", "palaeoecology", "Diatom counting", "Light-microscope identification and counting of diatom valves.",
  "col:234|Counting, diatoms;col:467|Diatom analysis (Battarbee, 1986, in Berglund, Handbook of Holocene Pal.)", ""),
 ("microfossil_counting", "palaeoecology", "Microfossil counting (chironomids, testate amoebae, ostracods)", "Picking, identification and counting of chironomid head capsules, testate amoebae, ostracod valves and similar remains.",
  "col:215|Counting;col:8620|Counting, ostracode valves and carapaces;col:6132|Counting, light microscope", ""),
 ("plant_macrofossil_analysis", "palaeoecology", "Plant macrofossil analysis", "Sieving, picking and identification of plant macro-remains (seeds, fruits, leaves).", "",
  "no PANGAEA METHOD for macrofossil analysis in the harvest - UNVERIFIED"),
 ("amplicon_sequencing", "biology", "Marker-gene amplicon sequencing", "PCR amplification and high-throughput sequencing of a marker gene (16S, 18S, ITS, trnL ...).", "",
  "MIxS v7.0.1 checklist MimarksS (MIXS:0010008) and slots target_gene (MIXS:0000044), seq_meth (MIXS:0000050); no PANGAEA sequencing METHOD in the harvest"),
 ("shotgun_metagenomics", "biology", "Shotgun metagenomics", "Random (shotgun) sequencing of total extracted DNA.", "",
  "MIxS v7.0.1 checklist Mims (MIXS:0010007), slot seq_meth (MIXS:0000050)"),
 ("sedadna_sequencing", "biology", "Sedimentary ancient DNA sequencing", "Metabarcoding or shotgun/capture sequencing of degraded environmental DNA under ancient-DNA precautions.", "",
  "MIxS v7.0.1 extension Ancient (MIXS:0016024), slots damage_treatment (MIXS:0001385), samp_decont_pretreat (MIXS:0001384)"),
 ("nucleic_acid_extraction", "biology", "Nucleic acid extraction", "Extraction of DNA/RNA from sample material (kit/protocol in method.standard_ref).", "",
  "MIxS v7.0.1 slot nucl_acid_ext (MIXS:0000037)"),
 ("qpcr", "biology", "Quantitative PCR", "Gene copy numbers by quantitative real-time PCR.", "col:9297|Quantitative real-time polymerase chain reaction (q-PCR)", ""),
 ("flow_cytometry", "biology", "Flow cytometry cell counting", "Cell counts by flow cytometry of stained cells.", "col:6337|Flow cytometry", ""),
 ("mercury_thermal_decomposition_aas", "contaminants", "Total Hg by thermal decomposition, amalgamation and AAS",
  "Total mercury in solids by thermal decomposition, gold amalgamation and atomic absorption (direct mercury analyser).",
  "col:16034|Mercury analyser, MLS-MWS, DMA-80 evo III;col:19285|Direct Mercury Analyzer (DMA), Milestone, DMA-80 evo",
  "US EPA SW-846 Method 7473, Revision 0 (February 2007), 'Mercury in solids and solutions by thermal decomposition, amalgamation, and atomic absorption spectrophotometry', https://www.epa.gov/sites/default/files/2015-07/documents/epa-7473.pdf"),
 ("methylmercury_gc_cvafs", "contaminants", "Methylmercury by GC-CVAFS", "MeHg extracted and determined by gas chromatography - cold-vapour atomic fluorescence.",
  "col:18484|MeHg extraction using Dichloromethane; Automated Methyl Mercury Analyzer (GC-CVAFS), Tekran Instruments, Model 2700; Triple Quadrupole ICP-MS, Thermo Scientific, iCAP TQ ICP-MS; signal deconvolution", ""),
 ("thermal_conductivity_needle_probe", "geotechnical_thermal", "Thermal conductivity by heated needle probe", "Transient line-source (needle-probe) measurement of thermal conductivity.",
  "col:19654|Heated needle probe, Hukseflux, TP08;col:14831|Thermal properties sensor, Hukseflux, TP08", ""),
 ("thermistor_temperature", "geotechnical_thermal", "Temperature by thermistor/probe thermometer", "Sediment/ground temperature read with a thermistor or probe thermometer at sampling.",
  "col:9973|Thermistors and infrared sensors", ""),
 ("atterberg_limits_test", "geotechnical_thermal", "Atterberg limits test", "Liquid and plastic limit determination (cup/cone and thread-rolling).", "",
  "no PANGAEA METHOD in the harvest; ASTM D4318 / ISO 17892-12 not opened (paywalled) - UNVERIFIED"),
]

def build_methods():
    rows = []
    for code, fam, label, defin, pg, other in METHODS:
        ref = pg_refs(pg, code) if pg else ""
        for slot_name, mid in re.findall(r"(\w+) \((MIXS:\d+)\)", other):
            if MIXS_URI.get(slot_name) != mid: fail(f"method {code}: MIxS {slot_name} {mid} != {MIXS_URI.get(slot_name)}")
        src = "; ".join(x for x in [ref, other] if x)
        rows.append({"slot": "method", "code": code, "label": label, "definition": defin, "source_ref": src,
                     "canonical_unit": "", "family": fam})
    check_codes(rows, "method")
    return rows

# ------------------------------------------------------------------ 2. sampling_device (+ FAIR crosswalk)
# code, label, definition, PANGAEA refs, FAIR collection method, relation (our term is ... the FAIR term), provisional code(s), note
DEVICES = [
 ("rotary_core_drill", "Rotary core drill", "Motor-driven rotary drilling recovering a continuous core (truck-mounted, pneumatic or portable rigs).",
  'ev:11549|Rotary core drilling;ev:11842|Truck mounted rotary drill;ev:11818|Pneumatic rotary drill "SIF-650M"', "Coring>DrillCorer", "narrower", "rotary_core_drill", ""),
 ("portable_drill_ukb", "Portable UKB drill", "Portable Russian UKB-type drilling set.", "ev:16197|Portable drill, Drilling Technology Plant, UKB-12/25", "Drill>UKB", "exact", "", ""),
 ("drill_rig_unspecified", "Drill rig (type not stated)", "Drilling with a rig whose type is not stated.", "ev:10974|Drilling/drill rig;ev:10903|Core drilling", "Drill>Rig", "exact", "", ""),
 ("sipre_corer", "SIPRE corer / auger", "Hand- or engine-driven SIPRE-type core auger for frozen ground and ice.", "ev:11840|SIPRE corer;ev:11625|SIPRE Auger", "Coring>Sipre", "exact", "sipre_corer", ""),
 ("crrel_core", "CRREL core barrel", "CRREL-type core barrel giving undisturbed frozen cores.", "", "Coring", "narrower", "crrel_core", "no PANGAEA event METHOD for CRREL found in the harvest; no specific FAIR term"),
 ("hand_ice_drill", "Hand ice drill / ice screw", "Hand-operated ice drill or ice screw for ice (wedge, massive ice) samples.", "ev:11164|Ice drill;ev:12217|Ice corer", "Drill", "narrower", "hand_ice_drill", ""),
 ("hand_auger", "Hand auger", "Hand-operated auger or gouge corer for unfrozen/active-layer material.", "ev:11097|Gouge auger, Pürckhauer;ev:13514|Soil corer;ev:10790|Borer", "Coring>HandHeldCorer", "narrower", "", ""),
 ("push_corer", "Hand push corer", "Tube pushed by hand into soft sediment or peat.", "ev:11133|Hand push corer;ev:11494|Push corer;ev:10658|Hand corer", "Coring>HandHeldCorer", "exact", "", ""),
 ("peat_corer", "Peat corer (Russian / chamber type)", "Side-filling chamber corer for peat and soft sediment.", "ev:11414|Peat corer;ev:11558|Russian corer;ev:11560|Russian peat corer", "Coring>Peat", "exact", "", ""),
 ("percussion_corer", "Percussion corer", "Core tube driven by percussion (hammer, Rammkernsonde).", "ev:11425|Percussion corer;ev:11507|Rammkernsonde;ev:11508|Rammkernsonde/liner", "Coring", "narrower", "", ""),
 ("vibracorer", "Vibracorer", "Core tube driven by vibration.", "ev:14130|Vibra-corer;ev:10656|Vibro corer", "Coring>VibratingCorer", "exact", "", ""),
 ("gravity_corer", "Gravity corer", "Weighted tube corer for lake or lagoon sediments.", "ev:11107|Gravity corer;ev:11111|Gravity corer, UWITEC", "Coring>GravityCorer", "exact", "", ""),
 ("piston_corer", "Piston corer", "Piston corer for lake or lagoon sediments.", "ev:10655|Piston corer;ev:11443|Piston corer, UWITEC", "Coring>PistonCorer", "exact", "", ""),
 ("chain_saw", "Chain saw", "Motor chain saw cutting blocks of frozen ground or ice.", "ev:10875|Chain saw", "Manual>Chainsaw", "exact", "chain_saw", ""),
 ("axe_or_hammer", "Axe, hatchet or hammer", "Frozen material chipped with an axe, hatchet or hammer.", "ev:10740|Axe;ev:11122|Hammer;ev:18470|Hammer and axe;ev:18189|Hatchet and hammer", "Manual", "narrower", "", "FAIR also lists Manual>Axe and Manual>Hammer separately; this code covers both"),
 ("hand_sampling", "Sampling by hand", "Hand sampling with knife, trowel or similar small tools.", "ev:11566|Sampling by hand", "Manual", "exact", "hand_sampling", ""),
 ("spade_or_shovel", "Spade or shovel", "Material dug with a spade or shovel.", "ev:11643|Spade;ev:11618|Shovel", "Manual", "narrower", "", ""),
 ("soil_sampling_ring", "Soil sampling ring (fixed volume)", "Ring or cylinder of known volume pushed into the material (bulk-density samples).", "ev:18469|Soil sampling ring;ev:14685|Fixed volume cylinder (250 cm3)", "Manual>Corer", "narrower", "soil_sampling_ring", ""),
 ("monolith_box", "Monolith box", "Metal box pressed into an exposure or pit wall to take an undisturbed monolith.", "ev:11313|Monolith boxes;ev:11279|Metal boxes", "Manual", "narrower", "", ""),
 ("hole_saw_subsampling", "Laboratory hole-saw subsampling", "Subsamples drilled out of a (frozen) core with a hole saw in the laboratory.", "", "Drill>Electric>Holesaw", "exact", "hole_saw_subsampling", "no PANGAEA event METHOD (laboratory step)"),
 ("grab_engineering", "Grab from drill cuttings (disturbed)", "Disturbed sample taken from drill cuttings or returns.", "", "Grab", "narrower", "grab_engineering", "FAIR SampleType 'Cuttings' describes the material"),
 ("grab_sampler", "Grab sampler", "Bottom-sediment grab (e.g. van Veen) in lakes or lagoons.", "ev:11098|Grab;ev:11760|van Veen Grab", "Grab", "exact", "", ""),
 ("porewater_sampler", "Pore-water sampler (Rhizon / syringe)", "Porous suction sampler or syringe drawing pore water.", "col:13600|Pore water extracted by Rhizone samplers", "Sampler", "narrower", "", "PANGAEA records this as a column METHOD, not an event device"),
 ("water_bottle", "Water sample bottle", "Bottle sample of meltwater, pore water or surface water.", "ev:11785|Water sample", "Manual>Bottle", "exact", "", ""),
 ("unknown", "Not stated", "Sampling device not stated by the source.", "", "Unknown", "exact", "unknown", ""),
]

def build_devices():
    rows, xw = [], []
    prov = prov_codes("sampling_device")
    used_prov = set()
    for code, label, defin, pg, fair, rel, pcode, note in DEVICES:
        if fair not in FAIR_CM: fail(f"device {code}: FAIR collection method {fair!r} not in template")
        if rel not in {"exact", "broader", "narrower", "lossy", "no-equivalent"}: fail(f"device {code}: relation {rel}")
        if pcode and pcode not in prov: fail(f"device {code}: provisional {pcode} not in provisional_terms.csv")
        if pcode: used_prov.add(pcode)
        ref = pg_refs(pg, code) if pg else ""
        fair_ref = f"FAIR SAMPLES Template v2.0, Methods sheet: '{fair}' ({rel}; {'SESAR collection-method list' if FAIR_CM.get(fair, {}).get('in_sesar_source') == 'yes' else 'FAIR-template addition (green)'})"
        rows.append({"slot": "sampling_device", "code": code, "label": label, "definition": defin + (f" Note: {note}." if note else ""),
                     "source_ref": "; ".join(x for x in [ref, fair_ref] if x), "canonical_unit": "", "family": ""})
        xw.append({"code": code, "label": label, "fair_collection_method": fair,
                   "fair_term_in_sesar_list": FAIR_CM.get(fair, {}).get("in_sesar_source", ""),
                   "relation_our_term_is_x_the_fair_term": rel, "provisional_code": pcode,
                   "provisional_to_ours": "exact" if pcode else "", "pangaea_event_methods": ref, "note": note})
    for p in set(prov) - used_prov: fail(f"device: provisional code {p} not mapped")
    check_codes(rows, "sampling_device")
    return rows, xw

# ------------------------------------------------------------------ 3. sampling_feature_type
# code, label, definition, PANGAEA refs, FAIR SampleType, rel, FAIR SiteType, rel, OMS geometry type, OMS common name, provisional
SFTYPES = [
 ("core", "Core", "Borehole/drill hole from which a core was recovered; the core is the sampled feature.", "ev:10902|Core", "Core", "exact", "", "", "Curve Sample", "Borehole", "core"),
 ("composite_core", "Composite core", "Depth record combined from several drives or holes at one point.", "ev:10895|Composite Core", "Core", "narrower", "", "", "Curve Sample", "Borehole", ""),
 ("borehole", "Borehole (no curated core)", "Borehole known from a log (engineering, cuttings) without a curated core.", "", "Bore Hole", "exact", "", "", "Curve Sample", "Borehole", "borehole"),
 ("exposure", "Natural exposure", "Natural cliff, bank or bluff section where frozen deposits crop out.", "ev:11839|Exposure;ev:11405|Outcrop sample", "Terrestrial Section", "narrower", "", "", "Surface Sample", "Section", "exposure"),
 ("outcrop_face", "Outcrop face", "Cleaned and sampled face within an exposure (child of an exposure feature).", "", "Terrestrial Section", "narrower", "", "", "Surface Sample", "Section", ""),
 ("coastal_cliff_section", "Coastal cliff section", "Exposure in an eroding coastal bluff.", "ev:10887|Coastal section", "Terrestrial Section", "narrower", "", "", "Surface Sample", "Section", ""),
 ("thaw_slump_headwall", "Thaw-slump headwall", "Headwall exposure of a retrogressive thaw slump.", "", "Terrestrial Section", "narrower", "", "", "Surface Sample", "Section", "thaw_slump_headwall"),
 ("transect_vertical", "Vertical sampling profile", "Samples taken at stated heights/depths along a vertical line on an exposure or pit wall.", "ev:11068|Geological profile sampling;ev:11483|Profile sampling", "", "", "Depth profile", "exact", "Curve Sample", "Profile", "transect_vertical"),
 ("transect_horizontal", "Horizontal sampling transect", "Samples along a horizontal line, e.g. across an ice wedge.", "", "", "", "Transect", "narrower", "Curve Sample", "Traverse", "transect_horizontal"),
 ("pit", "Pit", "Dug soil / active-layer pit sampled by depth.", "ev:11841|Soil pit;ev:10950|Digging pit;ev:11637|Soil profile", "", "", "Soil Pit", "exact", "Curve Sample", "Profile", "pit"),
 ("ice_body", "Ice body", "Ice wedge or massive-ice body sampled as a unit.", "", "Other", "no-equivalent", "", "", "Solid Sample", "", "ice_body"),
 ("grab_locality", "Grab locality", "Point where grab samples were taken without further structure.", "", "Grab", "lossy", "", "", "Point Sample", "Spot", "grab_locality"),
 ("literature_site_record", "Literature site record", "Site known only from a compilation or paper.", "", "Site", "narrower", "", "", "Point Sample", "Station", "literature_site_record"),
]

def build_sftypes():
    rows, xw = [], []
    prov = prov_codes("sampling_feature_type"); used = set()
    for code, label, defin, pg, st, strel, si, sirel, geom, cname, pcode in SFTYPES:
        if st and st not in FAIR_ST: fail(f"sf {code}: FAIR SampleType {st!r} missing")
        if si and si not in FAIR_SI: fail(f"sf {code}: FAIR SiteType {si!r} missing")
        if geom and geom not in OMS: fail(f"sf {code}: OMS {geom!r} not in OMS text")
        if cname and cname not in OMS[OMS.index("EXAMPLE 2 Some common names for SpatialSample"):][:600]: fail(f"sf {code}: OMS common name {cname!r} not in §13.3.2 Example 2")
        if pcode and pcode not in prov: fail(f"sf {code}: provisional {pcode} missing")
        if pcode: used.add(pcode)
        ref = pg_refs(pg, code) if pg else ""
        fr = []
        if st: fr.append(f"FAIR SAMPLES Template v2.0 SampleType '{st}' ({strel}; {FAIR_ST[st].get('uri', '')})")
        if si: fr.append(f"FAIR SAMPLES Template v2.0 SiteType '{si}' ({sirel}; SiteType 'not yet part of the IGSN schema' per the sheet)")
        fr.append(f"OGC 20-082r4 (OMS 3.0) SpatialSample, SampleTypeByGeometryType '{geom}'" + (f", common name '{cname}' (§13.3.2 Example 2)" if cname else ""))
        rows.append({"slot": "sampling_feature_type", "code": code, "label": label, "definition": defin,
                     "source_ref": "; ".join(x for x in [ref] + fr if x), "canonical_unit": "", "family": ""})
        xw.append({"code": code, "label": label, "fair_sample_type": st, "relation_to_fair_sample_type": strel,
                   "fair_site_type": si, "relation_to_fair_site_type": sirel, "oms_sample_type_by_geometry": geom,
                   "oms_common_name_example": cname, "provisional_code": pcode, "provisional_to_ours": "exact" if pcode else "",
                   "pangaea_event_methods": ref})
    for p in set(prov) - used: fail(f"sf: provisional {p} not mapped")
    check_codes(rows, "sampling_feature_type")
    return rows, xw

# ------------------------------------------------------------------ 5. licence (identifier list only; no decisions)
PG_LIC = {r["label"]: r for r in rd(S / "pangaea_licences.csv")}
LICENCES = [  # code, is_spdx, observed_in, provisional code, mapping note
 ("CC-BY-3.0", True, "PANGAEA label CC-BY-3.0", "CC-BY-3.0", "exact"),
 ("CC-BY-4.0", True, "PANGAEA label CC-BY-4.0; PermHg V1.0 Zenodo record 10.5281/zenodo.18483492 (license id 'cc-by-4.0', schema/sources copy)", "CC-BY-4.0", "exact"),
 ("CC-BY-NC-3.0", True, "PANGAEA label CC-BY-NC-3.0", "", ""),
 ("CC-BY-NC-ND-3.0", True, "PANGAEA label CC-BY-NC-ND-3.0", "", ""),
 ("CC-BY-NC-SA-3.0", True, "PANGAEA label CC-BY-NC-SA-3.0", "", ""),
 ("CC-BY-ND-3.0", True, "PANGAEA label CC-BY-ND-3.0", "", ""),
 ("CC0-1.0", True, "listed by the coordinator; not seen in the PANGAEA harvest", "", ""),
 ("OGL-Canada-2.0", True, "provisional term 'OGL-Canada' (schema agent); SPDX lists version 2.0 only - which version the source uses was not checked", "OGL-Canada", "narrower (version not stated in the provisional term)"),
 ("ODC-By-1.0", True, "Palmtag et al. 2022 pedon dataset landing page (schema/sources copy) names 'Open Data Commons Attribution License (ODC-By)'; version not stated on that page", "", ""),
 ("GSC-EUA-2009", False, "provisional term (Geological Survey of Canada end-user agreement, 2009 CD-ROM); not an SPDX identifier", "GSC-EUA-2009", "exact"),
 ("publisher_copyright", False, "provisional term (journal article under publisher copyright); not an SPDX identifier", "publisher_copyright", "exact"),
 ("licensing_unknown", False, "PANGAEA label UNKNOWN ('Licensing unknown: Please contact principal investigator/authors...'); not an SPDX identifier", "", ""),
]

def build_licences():
    rows, xw = [], []
    prov = prov_codes("licence"); used = set()
    for code, spdx, obs, pcode, mnote in LICENCES:
        n = PG_LIC.get(code if code != "licensing_unknown" else "UNKNOWN", {}).get("n_datasets", "0")
        if spdx:
            l = SPDX.get(code)
            if l is None: fail(f"licence {code}: not in SPDX list"); continue
            if l["isDeprecatedLicenseId"]: fail(f"licence {code}: deprecated in SPDX")
            label, ref = l["name"], f"SPDX License List {SPDX_VER}, licenseId '{code}' ({l['reference']})"
        else:
            if code in SPDX: fail(f"licence {code}: unexpectedly an SPDX id")
            label = {"GSC-EUA-2009": "Geological Survey of Canada end-user agreement (2009 CD-ROM)",
                     "publisher_copyright": "Journal article under publisher copyright (facts extracted)",
                     "licensing_unknown": "Licensing unknown (PANGAEA label UNKNOWN)"}[code]
            ref = "not an SPDX identifier (checked against SPDX License List %s)" % SPDX_VER
        if pcode:
            if pcode not in prov: fail(f"licence {code}: provisional {pcode} missing")
            used.add(pcode)
        rows.append({"slot": "licence", "code": code, "label": label,
                     "definition": f"Identifier recorded as used by sources: {obs}. Datasets carrying it in the PANGAEA permafrost methods harvest: {n}. Identifier list only; no licence decision implied.",
                     "source_ref": ref + f"; PANGAEA pan-md <md:license> labels tallied in sources/pangaea_licences.csv", "canonical_unit": "", "family": ""})
        if pcode: xw.append({"slot": "licence", "provisional_code": pcode, "code": code, "match": mnote, "note": obs})
    for p in set(prov) - used: fail(f"licence: provisional {p} not mapped")
    check_codes(rows, "licence", allow_non_snake=True)
    return rows, xw

# ------------------------------------------------------------------ 6. location_accuracy
CU = DWC["coordinateUncertaintyInMeters"]; CP = DWC["coordinatePrecision"]
LOCACC = [  # code, label, definition, radius convention, quoted DwC strings that must exist, provisional, match
 ("gps_survey", "Survey-grade GNSS", "Differential/RTK GNSS or any position whose stated uncertainty is <= 10 m.", "radius as stated by the source", [], "gps_survey", "exact"),
 ("gps_handheld_post_2000", "Handheld GPS on/after 2000-05-01, precision not recorded", "Single-receiver GPS reading taken on or after 2000-05-01 without recorded precision.",
  "class default 30 m (Darwin Core coordinateUncertaintyInMeters example)", ["`30` (reasonable lower limit on or after 2000-05-01 of a GPS reading under good conditions if the actual precision was not recorded at the time)"], "gps_handheld", "narrower (split by date)"),
 ("gps_handheld_pre_2000", "Handheld GPS before 2000-05-01, precision not recorded", "Single-receiver GPS reading taken before 2000-05-01 without recorded precision.",
  "class default 100 m (Darwin Core coordinateUncertaintyInMeters example)", ["`100` (reasonable lower limit before 2000-05-01 of a GPS reading under good conditions if the actual precision was not recorded at the time)"], "gps_handheld", "narrower (split by date)"),
 ("gps_handheld", "Handheld GPS, date or precision unknown", "Handheld GPS position whose date relative to 2000-05-01 is unknown and whose precision is not recorded.",
  "no default from Darwin Core (it gives 30 m / 100 m by date only) - PI decision", [], "gps_handheld", "exact"),
 ("map_derived", "Read from a map", "Coordinates read or digitised from a map; radius depends on map scale and reading error.",
  "no Darwin Core default; map-scale tables in the Georeferencing Quick Reference Guide (Zermoglio et al. 2020, doi:10.35035/e09p-h128) not opened - UNVERIFIED", ["Georeferencing Quick Reference Guide (Zermoglio et al. 2020, https://doi.org/10.35035/e09p-h128)"], "map_derived", "exact"),
 ("rounded_coordinates", "Coordinates limited by stated precision", "Radius dominated by the precision of the coordinates as given (decimal places, whole minutes, UTM rounding).",
  "derive from precision; Darwin Core examples: coordinatePrecision 0.01667 = nearest minute, 0.000278 = nearest second; coordinateUncertaintyInMeters 71 m for a UTM coordinate with 100 m precision",
  ["`0.01667` (nearest minute)", "`0.000278` (nearest second)", "`71` (uncertainty for a UTM coordinate having 100 meter precision and a known spatial reference system)"], "rounded_coordinates", "exact"),
 ("place_name_only", "Place name only", "Only a place name or description is known; the radius is the extent of the named place.",
  "radius = smallest circle containing the whole location (Darwin Core definition); no default", ["describing the smallest circle containing the whole of the dcterms:Location"], "place_name_only", "exact"),
 ("precise_method_unstated", "Precise coordinates, method not stated", "Coordinates given with >= 4 decimals but no positioning method.",
  "schema agent's class-default 100 m is a CONVENTION pending PI decision; Darwin Core's 100 m example applies only to pre-2000 GPS", [], "precise_method_unstated", "exact"),
 ("uncertainty_unknown", "Uncertainty unknown", "No basis to estimate the uncertainty.",
  "Darwin Core: leave the value empty if the uncertainty is unknown; zero is not a valid value (conflicts with the schema's NOT NULL location_uncertainty_m - schema agent to resolve)",
  ["Leave the value empty if the uncertainty is unknown", "Zero is not a valid value for this term."], "", ""),
]

def build_locacc():
    rows, xw = [], []
    prov = prov_codes("location_accuracy"); used = set()
    hay = " ".join([CU["rdfs_comment"], CU["dcterms_description"], CU["examples"], CP["examples"], DWC["georeferenceProtocol"]["examples"]])
    for code, label, defin, conv, quotes, pcode, match in LOCACC:
        for q in quotes:
            if q not in hay: fail(f"location_accuracy {code}: quoted DwC text not found: {q[:60]}")
        if pcode:
            if pcode not in prov: fail(f"location_accuracy {code}: provisional {pcode} missing")
            used.add(pcode); xw.append({"slot": "location_accuracy", "provisional_code": pcode, "code": code, "match": match, "note": ""})
        rows.append({"slot": "location_accuracy", "code": code, "label": label, "definition": f"{defin} Radius convention: {conv}.",
                     "source_ref": "Darwin Core dwc:coordinateUncertaintyInMeters (modified 2026-05-26) and dwc:coordinatePrecision, TDWG rs.tdwg.org terms.csv (https://raw.githubusercontent.com/tdwg/rs.tdwg.org/master/terms/terms.csv); class codes from schema/vocab_provisional where they existed",
                     "canonical_unit": "", "family": ""})
    for p in set(prov) - used: fail(f"location_accuracy: provisional {p} not mapped")
    check_codes(rows, "location_accuracy")
    return rows, xw

# ------------------------------------------------------------------ 7. permafrost_zone
EXT = {"c": ("continuous", "90-100 %"), "d": ("discontinuous", "50-90 %"), "s": ("sporadic", "10-50 %"), "i": ("isolated_patches", "0-10 %")}
GI = {"h": "high", "m": "medium", "l": "low"}
EXTLAB = {"c": "Continuous permafrost", "d": "Discontinuous permafrost", "s": "Sporadic permafrost", "i": "Isolated patches of permafrost"}
def build_pfzone():
    rows = []
    ref = ("Brown, J., Ferrians, O., Heginbottom, J.A., Melnikov, E. (2002) Circum-Arctic Map of Permafrost and Ground-Ice Conditions, Version 2, NSIDC, "
           "https://doi.org/10.7265/skbg-kf16 - user guide ggd318-v002-userguide.pdf pp. 3-4 (value table, extent/ground-ice/landform codes); "
           "Heginbottom, Brown, Melnikov, Ferrians (1993, rev. 1997) Circumarctic map of permafrost and ground ice conditions, §3.1-3.2 (NSIDC heginbottometal_1993.pdf)")
    for k, (name, pct) in EXT.items():
        line = {"c": "c = continuous (90-100%)", "d": "d = discontinuous (50- 90%)", "s": "s = sporadic (10- 50%)", "i": "i = isolated patches ( 0 - 10%)"}[k]
        if line not in GGD: fail(f"permafrost_zone: extent line {line!r} not in guide")
        rows.append({"slot": "permafrost_zone", "code": f"ipa_{name}", "label": f"{EXTLAB[k]} ({pct} of area)",
                     "definition": f"Permafrost extent class: {pct} of the ground underlain by permafrost (extent only; ground-ice class not assigned).",
                     "source_ref": ref, "canonical_unit": "", "family": ""})
    for m in re.finditer(r"^(\d+) - ([a-z]{1,3}) (.+?)(?=^\d+ - |\nUSER GUIDE|\Z)", GGD, re.M | re.S):
        num, mc, text = int(m.group(1)), m.group(2), " ".join(m.group(3).split())
        if 1 <= num <= 20:
            ext, gi, lf = mc[0], mc[1], mc[2]
            gi_pct = {"h": ">20 %" if lf == "f" else ">10 %", "m": "10-20 %", "l": "0-10 %"}[gi]
            lf_txt = ("lowlands, highlands and intra-/intermontane depressions with thick overburden (>5-10 m)" if lf == "f"
                      else "mountains, highland ridges and plateaus with thin overburden and exposed bedrock")
            label = f"{EXTLAB[ext]}, {GI[gi]} ground ice, {'thick' if lf == 'f' else 'thin'} overburden ({mc})"
            defin = (f"GGD318 map unit {num} '{mc}': {text}. Extent {EXT[ext][1]} of area; ground-ice content {GI[gi]} ({gi_pct}; qualitative estimate of the percentage of ice in the upper 10-20 m, including segregation, injection and reticulate ice, Heginbottom et al. 1993 §3.2); landform {lf_txt}.")
            code = f"ipa_{mc}"
        else:
            special = {"g": ("ipa_glacier", "Glaciers"), "r": ("ipa_relict_permafrost", "Relict permafrost"), "l": ("ipa_inland_lake", "Inland lakes"),
                       "o": ("ipa_ocean_inland_sea", "Ocean / inland seas"), "ld": ("ipa_land", "Land (no permafrost class mapped)")}
            if mc not in special: continue
            code, label = special[mc]; defin = f"GGD318 map value {num} '{mc}': {text}."
        rows.append({"slot": "permafrost_zone", "code": code, "label": label, "definition": defin, "source_ref": ref, "canonical_unit": "", "family": ""})
    if "0 No information" in GGD:
        rows.append({"slot": "permafrost_zone", "code": "ipa_no_information", "label": "No information", "definition": "GGD318 map value 0: No information.", "source_ref": ref, "canonical_unit": "", "family": ""})
    else:
        fail("permafrost_zone: '0 No information' not in guide")
    for q in ["thick overburden is defined as being greater than 5 to 10m", "medium to high (>10%) and low (<10%)", "percentage of ice in the upper 10 to 20m of the ground"]:
        if q not in " ".join(HEG.split()): fail(f"permafrost_zone: Heginbottom quote not found: {q}")
    n_units = sum(1 for r in rows if re.match(r"ipa_[cdsi][hml][fr]$", r["code"]))
    if n_units != 20: fail(f"permafrost_zone: expected 20 combined map units, parsed {n_units}")
    check_codes(rows, "permafrost_zone")
    return rows

# ------------------------------------------------------------------ 4. ENVO triad
ENVO_ROWS = [  # mixs_field, id, label, use_for
 ("env_broad_scale", "ENVO:01000180", "tundra biome", "lowland Arctic tundra sites"),
 ("env_broad_scale", "ENVO:01001505", "alpine tundra biome", "mountain permafrost above tree line"),
 ("env_broad_scale", "ENVO:01000186", "polar desert biome", "high-Arctic polar desert sites"),
 ("env_broad_scale", "ENVO:01000250", "subpolar coniferous forest biome", "boreal forest / taiga permafrost sites"),
 ("env_broad_scale", "ENVO:01000339", "polar biome", "fallback when tundra vs polar desert is not known"),
 ("env_local_scale", "ENVO:04000009", "active permafrost layer", "samples from the active layer above permafrost"),
 ("env_local_scale", "ENVO:01001610", "active layer in a cryosphere", "alternative for active layer where permafrost is not confirmed"),
 ("env_local_scale", "ENVO:03600068", "ice wedge", "ice-wedge and ice-wedge-host samples"),
 ("env_local_scale", "ENVO:01000279", "ice lens", "segregated-ice lens context"),
 ("env_local_scale", "ENVO:03000085", "thermokarst", "thermokarst-affected terrain"),
 ("env_local_scale", "ENVO:03000084", "thermokarst depression", "drained/undrained thermokarst basins (alas)"),
 ("env_local_scale", "ENVO:03000082", "thermokarst lake", "sub-lake (talik) cores"),
 ("env_local_scale", "ENVO:00000413", "pingo", "pingo cores / exposures"),
 ("env_local_scale", "ENVO:00000489", "palsa", "palsa / peat-plateau samples"),
 ("env_local_scale", "ENVO:00000187", "tundra mire", "tundra peatland samples"),
 ("env_local_scale", "ENVO:00000044", "peatland", "peatland samples (non-tundra)"),
 ("env_local_scale", "ENVO:00000088", "sea cliff", "coastal bluff exposures"),
 ("env_local_scale", "ENVO:00000143", "river bank", "river-bank exposures (e.g. Yedoma river cliffs)"),
 ("env_local_scale", "ENVO:00000020", "lake", "lake / lagoon cores"),
 ("env_local_scale", "ENVO:01001524", "frozen land", "generic frozen ground context"),
 ("env_medium", "ENVO:00000134", "permafrost", "bulk frozen permafrost samples"),
 ("env_medium", "ENVO:01001614", "ice-bearing permafrost", "visibly ice-rich permafrost samples"),
 ("env_medium", "ENVO:01001526", "frozen soil", "frozen soil (incl. seasonally frozen active layer)"),
 ("env_medium", "ENVO:00002236", "cryosol", "Cryosol soil horizons"),
 ("env_medium", "ENVO:00005774", "peat soil", "peat samples"),
 ("env_medium", "ENVO:00002243", "histosol", "organic soil horizons"),
 ("env_medium", "ENVO:00001998", "soil", "unfrozen mineral soil"),
 ("env_medium", "ENVO:00002007", "sediment", "unfrozen or thawed sediment"),
 ("env_medium", "ENVO:00000546", "lake sediment", "lake / thermokarst-lake sediment"),
 ("env_medium", "ENVO:01000277", "water ice", "pure ice samples (wedge, massive, segregated ice)"),
 ("env_medium", "ENVO:01001513", "permafrost congelation ice", "ice formed within permafrost"),
 ("env_medium", "ENVO:01000722", "meltwater", "meltwater of ice samples"),
 ("env_medium", "ENVO:03600009", "interstitial water", "pore water"),
]
EXPECT = {"env_broad_scale": "biome", "env_medium": "environmental material"}

def build_envo():
    out = []
    for field, oid, label, use in ENVO_ROWS:
        v = ENVO.get(oid)
        ok = bool(v) and v["label"] == label and v["obsolete"] == "False"
        roots = v["roots"].split("; ") if v and v["roots"] else []
        if field in EXPECT:
            anc_ok = EXPECT[field] in roots
        else:  # local scale: smaller-grain entity, should be neither a biome nor an environmental material
            anc_ok = "biome" not in roots and "environmental material" not in roots
        if not ok: fail(f"envo {oid}: id/label/obsolete check failed ({v})")
        if not anc_ok: fail(f"envo {oid}: ancestor check failed for {field}: {roots}")
        if MIXS_URI.get(field) is None: fail(f"envo: MIxS slot {field} missing")
        out.append({"mixs_field": field, "mixs_slot_uri": MIXS_URI.get(field), "envo_id": oid, "envo_label": label, "use_for": use,
                    "verified": "yes" if ok and anc_ok else "NO",
                    "ancestor_check": f"OLS4 hierarchicalAncestors include: {', '.join(roots) or '-'}"})
    return out

# ------------------------------------------------------------------ 8. variable (loader format, schema units)
UMAP = {"%": "percent", "g/cm3": "g_per_cm3", "um": "um", "1": "dimensionless", "[pH]": "pH", "{count}": "count",
        "{counts}": "count", "/cm3": "count_per_cm3", "mg/L": "mg_per_L", "uS/cm": "uS_per_cm", "mS/cm": "uS_per_cm",
        "ug/kg": "ng_per_g", "ng/g": "ng_per_g", "ug/g": "ug_per_g", "mg/g": "mg_per_g", "mg/kg": "ug_per_g",
        "Cel": "degC", "10*-6": "1e-6_SI", "kg/m3": "g_per_cm3"}
UNOTE = {"mS/cm": "1 mS/cm = 1000 uS/cm (units.py converts)", "ug/kg": "1 ug/kg = 1 ng/g", "mg/kg": "1 mg/kg = 1 ug/g (units.py has no 'mg/kg' alias yet)",
         "kg/m3": "1 kg/m3 = 0.001 g/cm3 (units.py converts)"}
UOVR = {"co2_production_aerobic": "mg_per_g_SOC", "ch4_production_anaerobic": "mg_per_g_SOC", "salinity": "g_per_kg",
        "radiocarbon_age": "yr_BP", "calibrated_age": "cal_yr_BP", "osl_age": "yr_BP", "irsl_age": "yr_BP",
        "radiocarbon_age_error": "", "d_excess": "permil"}
FAM = {"CRYO": "cryostratigraphy", "SED": "sediment", "OM": "organic_carbon", "HYD": "water_chemistry_isotopes", "GAS": "gases",
       "GEOCHRON": "geochronology", "PALEO": "palaeoecology", "BIO": "biology", "CONTAM": "contaminants", "GEOTECH": "geotechnical_thermal"}

def schema_unit(r):
    u, c, notes = r["canonical_unit"], r["variable_code"], r["unit_notes"]
    if c in UOVR: return UOVR[c]
    if u == "[ppth]":
        return "permil_VSMOW" if "VSMOW" in notes else "permil_VPDB" if "VPDB" in notes else "permil"
    return UMAP.get(u, "")

def build_variables():
    rows = []
    for r in rd(H / "measurement_variables.csv"):
        su = schema_unit(r)
        if su and su not in SCHEMA_UNITS: fail(f"variable {r['variable_code']}: schema unit {su} not in units.py targets")
        ucum = r["canonical_unit"]
        unit_txt = ""
        if not su and ucum:
            unit_txt = f" Canonical UCUM unit '{ucum}'; no schema unit code exists in schema/gidb/units.py, so canonical_unit is left empty."
        elif su and ucum and UNOTE.get(ucum):
            unit_txt = f" UCUM '{ucum}' stored as schema code {su} ({UNOTE[ucum]})."
        elif su and ucum and r["variable_code"] in UOVR:
            unit_txt = f" UCUM '{ucum}' -> schema code {su} (see note)."
        elif su and ucum:
            unit_txt = f" UCUM '{ucum}' = schema code {su}."
        elif not ucum:
            unit_txt = " Categorical / identifier (no unit)."
        extra = {"d_excess": " Note: schema code permil (not permil_VSMOW) because PANGAEA reports deuterium excess as '‰' without a scale, which units.py maps to permil; d is computed from VSMOW-scale dD and d18O.",
                 "radiocarbon_age": " Note: yr_BP = years before 1950; PANGAEA 'ka' values are converted x1000 by units.py.",
                 "calibrated_age": " Note: cal_yr_BP = calendar years before 1950.",
                 "radiocarbon_age_error": " An age uncertainty is a duration; the schema has no duration-in-years code (yr_BP is a date scale), so canonical_unit is empty.",
                 "osl_age": " yr_BP is used for unit handling only; whether the age is counted from 1950 or from the measurement year must be recorded with the measurement.",
                 "irsl_age": " yr_BP is used for unit handling only; whether the age is counted from 1950 or from the measurement year must be recorded with the measurement.",
                 "salinity": " g_per_kg is exact only for salinity reported in g/kg or ppt; practical salinity (PSS-78, dimensionless) is not converted.",
                 "co2_production_aerobic": " Schema code mg_per_g_SOC (per g soil organic carbon) as in the schema's incubation example; PANGAEA reports these as 'mg/g'.",
                 "ch4_production_anaerobic": " Schema code mg_per_g_SOC (per g soil organic carbon); PANGAEA reports these as 'mg/g'."}.get(r["variable_code"], "")
        defin = f"{r['definition']} Basis/notes: {r['unit_notes'] or '-'}.{unit_txt}{extra}"
        refs = []
        if r["pangaea_parameter_id"]:
            refs.append(f"PANGAEA {r['pangaea_parameter_id']} '{r['pangaea_parameter_name']}' [{r['pangaea_parameter_abbreviation']}] ({r['pangaea_status']}; ws.pangaea.de ES pan-md 2026-10-02)")
        if r["cf_standard_name"]: refs.append(f"CF standard name table v95: {r['cf_standard_name']}")
        if r["mixs_term"]: refs.append(f"MIxS v7.0.1: {r['mixs_term']}")
        if r["iscn_template_field"]: refs.append(f"ISCN vocabularyList.csv (SOCDRaHR2): {r['iscn_template_field']}")
        if not refs: refs.append("this vocabulary only - no PANGAEA/CF/MIxS/ISCN term found")
        refs.append("full record: nomenclature/vocab/measurement/measurement_variables.csv")
        rows.append({"slot": "variable", "code": r["variable_code"], "label": r["label"], "definition": defin,
                     "source_ref": "; ".join(refs), "canonical_unit": su, "family": FAM[r["family"]],
                     "pangaea_parameter_name": r["pangaea_parameter_name"], "pangaea_parameter_abbreviation": r["pangaea_parameter_abbreviation"],
                     "pangaea_parameter_id": r["pangaea_parameter_id"], "pangaea_status": r["pangaea_status"]})
    check_codes(rows, "variable")
    # basis rule: every gravimetric water/ice content variable states its basis in label and definition
    for r in rows:
        if re.search(r"(water|ice)_content", r["code"]) and "volumetric" not in r["code"]:
            if not re.search(r"(dry-mass|wet-mass|basis|[Vv]olumetric)", r["label"]) or not re.search(r"(dry|wet|basis)", r["definition"]):
                fail(f"variable {r['code']}: basis not stated in label/definition")
    return rows

def main():
    for d in (OUT, XWD): d.mkdir(exist_ok=True)
    m = build_methods(); write("method.csv", m)
    d, dxw = build_devices(); write("sampling_device.csv", d)
    write("crosswalk_device_fair_samples.csv", dxw, list(dxw[0].keys()), XWD)
    s, sxw = build_sftypes(); write("sampling_feature_type.csv", s)
    write("crosswalk_sampling_feature_type.csv", sxw, list(sxw[0].keys()), XWD)
    l, lxw = build_licences(); write("licence.csv", l)
    a, axw = build_locacc(); write("location_accuracy.csv", a)
    p = build_pfzone(); write("permafrost_zone.csv", p)
    v = build_variables(); write("variable.csv", v, COLS + ["pangaea_parameter_name", "pangaea_parameter_abbreviation", "pangaea_parameter_id", "pangaea_status"])
    e = build_envo()
    with open(H / "envo_mixs_permafrost.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(e[0].keys())); w.writeheader(); w.writerows(e)
    prov_rows = []
    for x in dxw:
        if x["provisional_code"]: prov_rows.append({"slot": "sampling_device", "provisional_code": x["provisional_code"], "code": x["code"], "match": "exact", "note": ""})
    for x in sxw:
        if x["provisional_code"]: prov_rows.append({"slot": "sampling_feature_type", "provisional_code": x["provisional_code"], "code": x["code"], "match": "exact", "note": ""})
    prov_rows += lxw + axw
    write("crosswalk_provisional_to_loader_codes.csv", prov_rows, ["slot", "provisional_code", "code", "match", "note"], XWD)
    summary = [f"method {len(m)} | families {dict(Counter(r['family'] for r in m))} | UNVERIFIED {sum(1 for r in m if 'UNVERIFIED' in r['source_ref'])}",
               f"sampling_device {len(d)} | FAIR relation {dict(Counter(x['relation_our_term_is_x_the_fair_term'] for x in dxw))} | provisional mapped {sum(1 for x in dxw if x['provisional_code'])}",
               f"sampling_feature_type {len(s)} | provisional mapped {sum(1 for x in sxw if x['provisional_code'])}",
               f"licence {len(l)} (SPDX {sum(1 for x in LICENCES if x[1])}, non-SPDX {sum(1 for x in LICENCES if not x[1])})",
               f"location_accuracy {len(a)}", f"permafrost_zone {len(p)}",
               f"variable {len(v)} | families {dict(Counter(r['family'] for r in v))} | empty canonical_unit {sum(1 for r in v if not r['canonical_unit'])} | units used {sorted({r['canonical_unit'] for r in v if r['canonical_unit']})}",
               f"variable pangaea_status {dict(Counter(r['pangaea_status'] for r in v))}",
               f"envo rows {len(e)} | verified {sum(1 for r in e if r['verified'] == 'yes')} | by field {dict(Counter(r['mixs_field'] for r in e))}",
               f"provisional crosswalk rows {len(prov_rows)}", f"schema unit targets parsed {len(SCHEMA_UNITS)}"]
    (S / "loader_validation_report.txt").write_text("\n".join(summary + REP) + "\n", encoding="utf-8")
    print("\n".join(summary + REP))

if __name__ == "__main__":
    main()
