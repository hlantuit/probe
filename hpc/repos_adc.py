"""ADC sub-adapter of hpc/repos_adapter.py: the NSF Arctic Data Center packages harvested to harvest_databases/raw/arcticdata/. The same table engine
serves the NCDC (NIEER, Chinese headers) and NSIDC harvests (CUR / REPOS profiles at the end of the module: a folder per dataset with metadata.json and
whatever data tables the harvest delivered; the folders of both repositories hold metadata only today, so those two load nothing yet).

A package is a folder with eml.xml (EML 2.x: title, creators, licence, bounding box, per-table attribute lists with names, definitions, units,
missing-value codes) and the tabular files the harvest could download (csv, tsv, txt, dat, xls, xlsx). What the adapter does with it:
  1. packages in priority order: Kanevskiy's Alaska cryostratigraphy / ground-ice sets first, then the rest, newest first
  2. every table (every sheet of a workbook) gets a layout (header row, a units / sub-header row, data rows, footer legend), its columns are
     matched to the EML attributes, and every column gets a role (feature id, sample id, depth, coordinates, date, variable ...) from
     hpc/repos_colmap.py: overrides by hand > rules (names, definitions, units) > cached LLM proposals
  3. a table is SAMPLE-LEVEL when at least one column maps to a variable of nomenclature/vocab/slot_variable.csv (and the table is not a time
     series); LAYER when it describes depth intervals (cryostratigraphic units, horizons); FEATURE when it only carries attributes of cores /
     boreholes / plots that other tables sample; anything else (time series, species lists, code tables, instrument output) is reported as not
     sample-level with the reason and loads nothing
  4. features are shared across the tables of a package (coordinates found in one table locate the cores of the others, also through the other
     id columns of a site table: SiteID, SiteIDYear, PlotSoilID ...); samples are shared by (feature, sample id or depth). NEVER A SECOND COPY:
     a feature that IS one already in the database (same id, location within the combined uncertainty, >= 80 % of the depth intervals in common)
     is not built again: its rows become occurrences of the existing feature, samples already there (same depth interval, all variables with
     agreeing values) get an occurrence only, and what is new (other depths, other variables) is loaded onto the existing feature. Features
     with no coordinates anywhere are not loaded (hpc/out/repos_adc_unlocated_features.csv lists them with their sample counts)
  5. loaded per package: source (DOI, licence), sites + sampling features, intervals, samples, depth positions, measurements (value, unit and
     header verbatim), occurrences with every column of the row, qc issues; unmapped columns stay verbatim in occurrence.extra_as_given
MASS BASES ARE NEVER ASSUMED: a gravimetric moisture / ice content gets the dry (or wet) basis only from evidence in the data (masses in the
same row, or a column that exceeds 100 %), or from the source's own words; otherwise it stays verbatim in the row's occurrence and is listed for a person.
EVERY CELL GOES SOMEWHERE: a measurement (value and unit as given), a structured field (id, depth, date, coordinates), or occurrence.extra_as_given.
"""
import csv
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "hpc"))
import repos_lib as L  # noqa: E402
import repos_colmap as M  # noqa: E402
from repos_core import (order_of_source, Bundle, Ctx, add_alt_id, add_depth, add_measurement, add_occurrence, add_site_sf, add_source, identity_rows, digest,  # noqa: E402
                        jdump, rel_path, slug, norm_id, nfc, ids, loader, parse, validator, location_from_coords, iso_date_any, plausibility,
                        TODAY, RAISED_BY, PLAIN, PCT_SUFFIX, FRACTION_PCT_UNIT, FRACTION_DATA_UNIT, pos_unit, normalize_unit, _ukey)

OUT = Path(os.environ["REPOS_OUT_DIR"]) if os.environ.get("REPOS_OUT_DIR") else PSDB / "hpc" / "out"
RAW = PSDB / "harvest_databases" / "raw"
ADC_DIR = "arcticdata"
FEATURES_PER_BUNDLE = 80
MAX_BBOX_RADIUS_M = 50000.0           # a package bounding box places a feature without coordinates only when its half diagonal is below this (convention)
HEAD_ROWS = 3000                      # rows read for the classification of a large table
BIG_FILE_BYTES = 40 * 1024 * 1024     # larger text files are classified from their head and loaded only when they are sample tables
KANEVSKIY = re.compile(r"kanevskiy|shur\b", re.I)
TABLE_EXT = re.compile(r"\.(csv|tsv|txt|tab|dat|xlsx|xls|xlsm)(__[A-Za-z0-9_-]+)?$", re.I)
# (2026-11-07) tables transcribed by hand from a PDF of a package (borehole logs whose cells hold several depths and values, which no table
# reader splits): hpc/data/hand_transcriptions/<package dir>/<file>.csv, read as a table of that package. Each file names the PDF, the page of
# every row and how it was transcribed (README.md of the folder); the source stays the package (its DOI and citation).
HAND_DIR = Path(__file__).resolve().parent / "data" / "hand_transcriptions"
HAND_PREFIX = "HAND_TRANSCRIPTION_"
MISSING_STD = {"", "NA", "N/A", "n/a", "na", "NaN", "nan", "NULL", "null", "-", "--", ".", "NR", "nd", "ND", "#N/A", "#ERR", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?"}
MISSING_NUM = {"-9999", "-99999", "-999", "-9999.0", "-999.0", "-9999.00", "-99999.0", "9999", "-9.999", "999", "99999", "999.0", "9999.0", "99999.0", "999.00", "9999.00"}
AGE_VARS = {"radiocarbon_age", "calibrated_age", "osl_age", "irsl_age", "radiocarbon_age_error", "lab_code", "dated_material"}


def is_missing_value(raw, var, col):
    """Missing-value text: empty, a code the EML declares for the column, a standard 'no data' text, or a placeholder made of nines (999, 9999,
    -9999 ...), which is never read as a value except for ages."""
    r = (raw or "").strip()
    if r in missing_codes(col) or r in MISSING_STD:
        return True
    return r in MISSING_NUM and var not in AGE_VARS
NUMERIC_CODE_OK = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
ORGANIC_HINT = re.compile(r"\bpeat\b|\borganic\b|\bOi\b|\bOe\b|\bOa\b|\bmoss\b|\bhistosol\b|\bturf\b", re.I)
# (R6 2026-10-29, repository_268) a negated organic word ('Ice-rich silt, no peat inclusions') is not an organic hint: removed before the search
NEGATED_ORGANIC = re.compile(r"\b(?:no|non|not|without|lacks?|lacking|free of|absence of|absent)[\s-]+(?:visible\s+|apparent\s+|obvious\s+|any\s+)?"
                             r"(?:peat|organics?|moss|turf)\b", re.I)
# (R6 2026-10-29, repository_329 / repository_285) the dated object of a 14C row named by its material / type / description cell: roots, wood,
# charcoal, plant parts, seeds, bryophytes are macro-remains (MAT_REMAINS); bulk sediment, soil, silt, peat or an organic-carbon fraction are not
DATED_REMAINS = re.compile(r"\bcharcoal|\bwood|\btwigs?\b|\broots?\b|rootlets?|\bplants?\b|macrofossil|macro-?remains|bryophyte|\bmoss(es)?\b|"
                           r"\bseeds?\b|\bleaf\b|\bleaves\b|\bneedles?\b|\bstems?\b|\bbark\b|\bsedges?\b|\bgrass(es)?\b|\bbones?\b|\bcollagen\b|"
                           # (R7 2026-10-29, fixcheck_068) PFThaw 'Material Dated' names the plant ('Salix', 'Populus log', 'Equisetum') or the part
                           # ('Rhizomes', 'Trunk fragment'): a dated macrofossil too
                           r"\brhizomes?\b|\btrunks?\b|\bcones?\b|\b(salix|populus|betula|alnus|picea|larix|pinus|abies|equisetum|carex|"
                           r"eriophorum|vaccinium|dryas|empetrum|ledum|rhododendron|cassiope|menyanthes|potamogeton|scirpus|juncus)\b", re.I)
DATED_BULK = re.compile(r"\bbulk\b|\bsoil\b|\bsediments?\b|\bsilt|\bsand|\bclay|\bloess\b|\bpeat\b|organic[- ]rich|organic carbon|\bhumic|\bhumin\b|"
                        r"\bSOM\b|\bTOC\b", re.I)
DATED_TEXT_COL = re.compile(r"type|material|descr|kind", re.I)
DATING_VARS = {"radiocarbon_age", "radiocarbon_age_error", "calibrated_age", "f14c", "delta14c_om", "d13c_toc", "dated_material", "lab_code"}
# (R6 2026-10-29, repository_414) Alaska soils (Jorgenson / Kanevskiy): a lab sample inside a stratigraphy layer of its own site that the source codes
# peat / organic takes that material; a dry density below 0.1 g/cm3 is organic (moss / peat) material unless the sample is ice-rich (ice >= 50 %:
# an ice lens has almost no solids either; BSC11-165v 0.02 g/cm3 at 99.9 % ice, TOC 5.5 %)
LOW_DENSITY_ORG = 0.1
ICE_RICH_PCT = 50.0
# (R6 2026-10-29, repository_259 / per_source_701; cut of 2026-11-04) carbon at or above the cut of hpc/material_cut.py (17 % by weight):
# organic soil material (corrections.material_oc). Total carbon stands in for organic carbon only when the sample has no TOC and no
# carbonate or inorganic carbon is reported (pure calcite holds 12 % C)
import material_cut  # noqa: E402
OC_ORG_PCT = material_cut.ORG_OC_PCT
# (decision of the authors, 2026-10-29) total carbon decides in every Arctic Data Center package (was Gunther 2024 only; adds 163 samples of 7 packages, A2GX44W4K 92,
# A21V5BG5T 41, ...): carbonate holding 12 % C is not expected in these soils, and a reported carbonate or inorganic carbon blocks the rule
# (R7 2026-10-29, fixcheck_058; decision of the authors, 2026-10-29) the row's own organic content decides the material before the 'bulk frozen sample' rule in every
# ADC package: frozen peat is MAT_ORG, its frost status lives in frozen_state (was Ludwig 2018 YKD only; adds ~480 samples, A21V5BG5T 273,
# A2959C794 130, A2XP6V496 27, A22F7JS4S 23 ...)
FROZEN_CTX = re.compile(r"permafrost|frozen|cryostrat|ground[- ]ice|ice[- ]rich|ice wedge|massive ice|thermokarst|active layer", re.I)
SANITY_RANGE = {"sample_temperature": (-80.0, 60.0), "ph_sediment": (0.5, 14.5), "ph_water": (0.5, 14.5), "d13c_toc": (-120.0, 40.0), "f14c": (-0.1, 3.0)}
ICE_VARS = {"excess_ice_content", "ice_content_volumetric", "ice_content_gravimetric", "ice_content_unspecified", "visible_ice_content"}
# Successive releases of ONE database, published as separate packages, NEWEST FIRST (EML pubDate 2026, 2025, 2024). A sample is loaded from the newest
# release whose table of the same kind (chemistry, physics, stratigraphy, 14C, O18) holds its sample id; samples found only in older releases are kept.
# (Audit 2026-10-16: the 2023, 2024 and 2026 Jorgenson / Kanevskiy releases were all loaded, so shared samples were stored 2-4 times.)
# (R3-05i, decision of the authors, 2026-10-23) A2CP5C, the 2013 Toolik / Noatak workbook of the same database (Jorgenson), is its oldest release: its samples merge
# with the later releases like those do with each other (439 sample ids were loaded twice)
RELEASE_FAMILIES = {"alaska_permafrost_soils_jorgenson": ["A21V5BG5T", "A27P8TG0G", "A2PR7MW2P", "A2CP5C"]}
# a row id that names a class average used for gap filling ('Ave_I-M', 'Ave-BO-OL'), not a sample
AVERAGE_ROW_ID = re.compile(r"^ave[-_ ]", re.I)
AVERAGE_WORD = re.compile(r"^(ave|average|avg)$", re.I)
# source quality / data-type columns of a row (DataQualPhys, DataQualChem, DataQual, DataTypeChem, DataTypePhys, DataQualStrat): their words go into qc
QUAL_COL = re.compile(r"^(dataqual\w*|datatype(chem|phys)|qcflag|qualityflag|qualflag)$")
QUAL_OK = re.compile(r"^(g|good|meas|measured|m|nd|na|n/a|none|ok|yes|y)$", re.I)
QUAL_BAD = re.compile(r"outlier|outier|poor|\bbad|suspect|error|sub", re.I)
CHEM_QUAL_VARS = {"total_carbon", "total_organic_carbon", "total_inorganic_carbon", "total_nitrogen", "total_sulfur", "calcium_carbonate", "loss_on_ignition"}
# parameter words of an outlier flag ('Outlier BD-Wt%', 'Outlier-Mst') -> the variables it names
QUAL_PARAM = [(re.compile(r"\bbd\b|dens", re.I), ("dry_bulk_density", "bulk_density_unspecified", "wet_bulk_density")),
              (re.compile(r"wt ?%|wt\b", re.I), ("water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_unspecified")),
              (re.compile(r"mst|moist", re.I), ("water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_unspecified", "water_content_volumetric")),
              (re.compile(r"vol ?%|\bvol\b", re.I), ("water_content_volumetric",)),
              (re.compile(r"\bice\b", re.I), ("ice_content_volumetric", "excess_ice_content", "ice_content_unspecified")),
              (re.compile(r"\btcn\b|\btc\b", re.I),("total_carbon", "total_nitrogen", "total_organic_carbon"))]
# a layer value of a stratigraphy table (TC_lyr_pct 'Total Carbon (%) for layer, derived ... after sample substitution'; 'TC-strat-%'): a second copy of the lab value
LAYER_VALUE_HDR = re.compile(r"(^|[-_ ])(lyr|strat)([-_ ]|$)", re.I)
LAYER_VALUE_DEF = re.compile(r"\bfor (the )?layer\b|\bper layer\b|after sample substitution", re.I)
AGE_CODES = {"99999", "99999.0", "99999.00", "-99999", "9999", "9999.0"}
MODERN_TEXT = re.compile(r"mod(ern)?\b", re.I)
FROZEN_WORD = {"f": "frozen", "frozen": "frozen", "sf": "seasonal", "u": "unfrozen", "unfrozen": "unfrozen", "thawed": "unfrozen"}   # SF = seasonally frozen (R3-05d)
FROZEN_COLS = ("frozenstatus", "froststatus")       # normalised headers: FrozenStatus, FrostStatus, Frozen_Status
# (R6 2026-10-29, repository_321/355) Ludwig 2018 YKD 'Phase' = Frozen / Thawed (172 / 36 rows): a frost status only where the cell is a frost word
# ('Phase 1' of a project is not); the columns of FROZEN_COLS are frost-status columns whatever they hold
FROZEN_VALUE_COLS = ("phase",)
PF_PRESENCE_COLS = ("soilpfrost",)                 # site columns: P present / A absent / U unknown (Jorgenson Data_Table_Metadata)
SITE_ID_COLS = ("plotsoilid", "siteid", "siteidyear", "siteidfnl", "siteidshort")   # the id columns of a Jorgenson site table (the soil tables use any of them)
REF_WATER = re.compile(r"surf ?wat|surface water|river|stream|lake|pond|precip|\brain\b|\bsnow\b|\bPRC\b|\bSW\b|sea ?water", re.I)
ICE_SAMPLE = re.compile(r"(wdg|seg|glac|cav|png|pingo|wedge|segregated|massive|buried|cave)[- ]?ice|\bice[- ]wedge\b", re.I)
# (R3-05a) material of a layer of a Jorgenson / Kanevskiy stratigraphy table from the source's own columns (normalised header names; the 2013
# workbook A2CP5C spells them Texture_crs+fn, TextAggr1/2, HOrizOn, PeatType). Codes: REF_Soil_TextureAgg (I ice, PT peat, MP mucky peat, PM moss,
# MK muck, PL lichen; TextAgg2 O organic / OM organic-mineral / M mineral / I ice), REF_Soil_Texture (pt, mp, pm, mk, ice), REF_Soil_Horizon (O, W water),
# REF_Soil_Cryostratigraphic_Unit (MWE / MWS ice wedge epi- / syngenetic, MC thermokarst cave ice, MG buried glacial ice, MI intrusive ice,
# MU massive ice, PEC cave ice in a thaw cavity, SW surface water frozen), HrznSpcl (icewdg, caveice-*)
STRAT_TEXT_COLS = ("textnrcs", "textfld", "texturecrsfn")
STRAT_AGG1_COLS = ("textagg1", "textaggr1")
STRAT_AGG2_COLS = ("textagg2", "textaggr2")
STRAT_HRZN_COLS = ("hrznfnl", "hrznagg1", "horizon")
STRAT_PEAT_COLS = ("peattypefnl", "peattypefld", "peatagg1", "peattype")
STRAT_CRYO_COLS = ("cryostratfnl", "cryostratagg")
STRAT_SPCL_COLS = ("hrznspcl",)
STRAT_COLS = STRAT_TEXT_COLS + STRAT_AGG1_COLS + STRAT_AGG2_COLS + STRAT_HRZN_COLS + STRAT_PEAT_COLS + STRAT_CRYO_COLS + STRAT_SPCL_COLS
STRAT_LINK_COLS = ("sampleidphys", "sampleidchem", "sampleido18")   # lab samples a layer row names (14C samples are dated material, not the layer)
ICE_TEXT = {"ice", "ice wedge", "wf"}
ORG_TEXT = {"pt", "peat", "mp", "mpt", "pm", "moss", "mk", "muck", "oi", "oe", "oa", "o"}
ORG_WORD = {"org", "organic", "organics", "organic material"}    # (R5, batch 11, repository_438) TextFld 'Org' alone (not 'org silt')
ORG_AGG1 = {"PT", "MP", "PM", "MK", "PL", "OI", "OE", "OA"}
NO_PEAT_TYPE = {"", "na", "nd", "n", "none", "0", "1", "pre-tk", "post-tk", "need"}
# CryostratFnl / HrznSpcl -> (ice_form, ice_genesis, ice_timing, meaning in the source's code table)
MASSIVE_ICE = {"MWE": ("FORM_WEDGE", "GEN_WEDGE", "TIM_EPI", "Ice Wedge, Epigenetic"), "MWS": ("FORM_WEDGE", "GEN_WEDGE", "TIM_SYN", "Ice Wedge, Syngenetic"),
               "MC": ("FORM_MASSIVE_IRREG", "GEN_TKCAVE", None, "Thermokarst Cave Ice"), "PEC": ("FORM_MASSIVE_IRREG", "GEN_TKCAVE", None, "Cave ice in thaw cavity"),
               "MG": ("FORM_MASSIVE", "GEN_BUR_GLAC", None, "Buried Glacial Ice"), "MI": ("FORM_MASSIVE", "GEN_INTR", None, "Intrusive Ice"),
               "MU": ("FORM_MASSIVE", None, None, "Massive Ice, undifferentiated")}
# (R3-05b) a value the source took from somewhere else: class averages ('ave', 'Ave_PM', 'PhysChem_Ave', 'PhysAve') and values of another sample
# ('Sub_AbvBlw', 'Sub_Nearby', 'PhysChem_AbvBlw', 'Split_AbvBlw', 'PhysChem_NearPrfl'): Data_Table_Metadata 'Type of chem sample data used for gap filling'
GAPFILL_AVE = re.compile(r"^(ave|average|avg)\b|^(ave|avg)[-_ ]|^phys(chem)?_?ave\b", re.I)
GAPFILL_SUB = re.compile(r"^sub|abvblw|nearby|nearprfl", re.I)
GAPFILL_ID_COLS = {"sampleidchem": "chem", "sampleidphys": "phys"}
GAPFILL_OBS_COLS = ("sampleobs",)                    # A2CP5C 'Sample_obs': PhysChem_Ave, PhysChem_AbvBlw, PhysAve ...
# audit R4 (repository_382), 2026-10-24: stratigraphy 'DataTypeLayer' (m=meas, s=SplitDup, e=Extended, es=Ext-short, el=Ext-long); the 2026 table
# spells the extended layers 'ext' (166), 'extend' (107), 'Extend', 'est' (22)
GAPFILL_LAYER_COLS = ("datatypelayer",)
EXTENDED_LAYER = re.compile(r"^e(xt(end(ed)?)?|s|l|st)?$", re.I)
# (R3-05d) the frost status of a row against its own notes and the site's thaw depth
NOTE_UNFROZEN = re.compile(r"\bunfrozen\b|\bthawed\b", re.I)
NOTE_FROZEN = re.compile(r"(?<!un)frozen", re.I)
THAW_COLS = ("soilthawdepcm",)                      # site table: 'Thaw depth (cm), 999=no data'
LANDMARK_COLS = ("loclandmark",)
# (R3-05e) releases whose csv files TRUNCATE the site coordinates (A27P8TG0G: 69.56946 -> 69.56; audit R3: 1,318 sites agree with the
# full-precision value only as a truncation): without full precision from another release the radius is one whole last unit, not half
TRUNCATED_COORDS = {"A27P8TG0G": "the 2024 release truncates its site coordinates to 2 decimals (69.56946 is written 69.56)"}
ALASKA_RX = re.compile(r"\balaska\b", re.I)


def lim(xs, limit):
    return xs[:limit] if limit else xs


# The engine works on one repository at a time (set by run()): the Arctic Data Center (EML metadata), NCDC (metadata.json per dataset) or NSIDC (the OpenSearch
# catalogue). Only the way a package is described differs; layout, roles, kinds, plan and loading are the same.
CUR = {"comp": "adc", "dirname": "arcticdata", "label": "NSF Arctic Data Center"}


def strip_html(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    t = re.sub(r"&lt;", "<", re.sub(r"&gt;", ">", re.sub(r"&amp;", "&", t)))
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# =====================================================================================================================
# packages
# =====================================================================================================================
class Pkg:
    def __init__(self, dirname, base):
        self.dirname, self.dir = dirname, Path(base) / dirname
        self.eml = None
        self.eml_error = None
        self.files = []
        self.entities = {}
        self.manifest = {}
        self.doi = None
        self.short = None
        self.src = None
        self.ctxd = {}

    def load(self):
        p = self.dir / "eml.xml"
        if not p.exists():
            self.eml_error = "eml.xml missing"
            return self
        try:
            self.eml = L.eml_parse(p)
        except Exception as e:
            self.eml_error = f"{type(e).__name__}: {e}"[:200]
            return self
        self.files = sorted(f for f in os.listdir(self.dir) if f != "eml.xml" and (self.dir / f).is_file() and TABLE_EXT.search(f))
        hd = HAND_DIR / self.dirname
        if hd.is_dir():                                                      # (2026-11-07) hand transcriptions of the package's PDFs
            self.files += sorted(f for f in os.listdir(hd) if f.startswith(HAND_PREFIX) and TABLE_EXT.search(f))
        for e in self.eml["entities"]:
            for nm in (e["object_name"], e["entity_name"]):
                if nm:
                    self.entities.setdefault(nm.lower(), e)
        m = re.match(r"doi_(10\.\d{4,9})_(.+)$", self.dirname)
        self.doi = (f"{m.group(1)}/{m.group(2)}").lower() if m else None
        if not self.doi:
            for a in self.eml["alternate_ids"]:
                m2 = re.search(r"10\.\d{4,9}/\S+", a)
                if m2:
                    self.doi = m2.group(0).rstrip(".,;)").lower()
                    break
        self.short = re.sub(r"^doi_10\.\d+_", "", self.dirname)
        self.short = re.sub(r"^https___pasta\.lternet\.edu_package_metadata_eml_", "", self.short)
        self.ctxd = {"title": self.eml["title"], "keywords": "; ".join(self.eml["keywords"]), "abstract": self.eml["abstract"][:600]}
        return self

    def path_of(self, fname):
        """the file on disk: the package folder, or hpc/data/hand_transcriptions/<package dir>/ for a hand transcription (2026-11-07)"""
        return (HAND_DIR / self.dirname / fname) if fname.startswith(HAND_PREFIX) else self.dir / fname

    def entity_of(self, fname):
        f = re.sub(r"__[A-Za-z0-9_-]+$", "", fname).lower()
        return self.entities.get(fname.lower()) or self.entities.get(f)

    @property
    def source_id(self):
        return f"src:{CUR['comp']}:{self.short}"

    def bbox_point(self):
        """(lat, lon, radius_m) of the EML bounding box centre when the box is small enough to place a feature, else None."""
        bb = (self.eml or {}).get("bbox")
        if not bb:
            return None
        lat, lon = (bb["north"] + bb["south"]) / 2, (bb["east"] + bb["west"]) / 2
        r = parse.haversine_m(bb["south"], bb["west"], bb["north"], bb["east"]) / 2
        return (lat, lon, max(r, 1000.0)) if r <= MAX_BBOX_RADIUS_M else None          # a point box is a study site, not a position of every core: at least 1 km


def citation_of(pkg):
    e = pkg.eml
    names = []
    for c in e["creators"][:8]:
        nm = ", ".join(x for x in (c["surname"], c["given"]) if x) or c["organization"]
        if nm:
            names.append(nm)
    year = (e["pub_date"] or "")[:4]
    doi = f"https://doi.org/{pkg.doi}" if pkg.doi else pkg_url(pkg)
    return f"{'; '.join(names) or 'Unknown'} ({year}): {e['title']}. {CUR['label']}. {doi}"


def pkg_url(pkg):
    if getattr(pkg, "url", None):                                           # (2026-11-07) ExtPkg: the landing page its metadata names
        return pkg.url
    if CUR["comp"] == "ncdc":
        return f"https://www.ncdc.ac.cn/portal/metadata/{pkg.dirname}"
    if CUR["comp"] == "nsidc":
        return f"https://nsidc.org/data/{pkg.dirname}"
    return f"https://arcticdata.io/catalog/view/{(pkg.eml or {}).get('package_id') or pkg.dirname}"


class NcdcPkg(Pkg):
    """A dataset of the NIEER / NCDC portal: metadata.json (Chinese and English fields) and whatever data files a fetch placed next to it."""

    def load(self):
        p = self.dir / "metadata.json"
        if not p.exists():
            self.eml_error = "metadata.json missing"
            return self
        try:
            md = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            self.eml_error = f"{type(e).__name__}: {e}"[:200]
            return self
        en = (md.get("i18n") or {}).get("en") or {}
        title = md.get("title_en") or en.get("title") or md.get("title_cn") or self.dirname
        lic = md.get("license_type") or ""
        code = "CC-BY-4.0" if re.search(r"licenses/by/4\.0", lic) else ("CC0-1.0" if re.search(r"publicdomain/zero", lic) else None)
        bb = None
        try:
            bb = {"west": float(md["ds_acq_lon_west"]), "east": float(md["ds_acq_lon_east"]), "north": float(md["ds_acq_lat_north"]), "south": float(md["ds_acq_lat_south"])}
        except (KeyError, TypeError, ValueError):
            bb = None
        self.eml = {"package_id": md.get("id"), "title": title, "pub_date": (md.get("publish_time") or "")[:10], "alternate_ids": [md["doi_value"]] if md.get("doi_value") else [],
                    "short_name": "", "language": md.get("lang", "zh"), "abstract": strip_html(en.get("ds_abstract") or md.get("ds_abstract")),
                    "keywords": [str(x) for x in (md.get("ds_topic_tags") or []) + (md.get("ds_subject_tags") or []) + (md.get("ds_locus_tags") or [])],
                    "creators": [{"surname": (c.get("true_name") or ""), "given": "", "organization": c.get("work_for") or "", "orcid": ""} for c in (md.get("ds_contributors") or [])[:8]],
                    "contacts": [], "rights_text": lic, "licence_code": code, "licence_note": lic or None, "bbox": bb, "geo_descriptions": [en.get("ds_acq_place") or md.get("ds_acq_place") or ""],
                    "temporal": {"begin": md.get("ds_acq_start_time"), "end": md.get("ds_acq_end_time")}, "methods": strip_html(en.get("ds_process_way") or md.get("ds_process_way")),
                    "project": "", "entities": []}
        self.files = sorted(f for f in os.listdir(self.dir) if f != "metadata.json" and (self.dir / f).is_file() and TABLE_EXT.search(f))
        self.doi = (md.get("doi_value") or "").lower() or None
        self.short = self.dirname
        self.ctxd = {"title": title, "keywords": "; ".join(self.eml["keywords"]), "abstract": self.eml["abstract"][:600]}
        return self


class NsidcPkg(Pkg):
    """A dataset of the NSIDC catalogue: the OpenSearch entry (title, summary, box) plus the data files a fetch placed under raw/nsidc/<ID>/."""
    _catalogue = None

    @classmethod
    def catalogue(cls, base):
        if cls._catalogue is None:
            import xml.etree.ElementTree as ET
            ns = {"a": "http://www.w3.org/2005/Atom", "n": "https://nsidc.org/ns/opensearch/1.1/", "g": "http://www.georss.org/georss"}
            cls._catalogue = {}
            for pth in sorted((Path(base) / "_metadata").glob("q*_p*.xml")):
                for e in ET.parse(pth).getroot().findall("a:entry", ns):
                    i = e.findtext("a:id", "", ns)
                    cls._catalogue.setdefault(i, {"title": e.findtext("a:title", "", ns), "summary": e.findtext("a:summary", "", ns), "box": e.findtext("g:box", "", ns),
                                                  "authors": [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)], "updated": e.findtext("a:updated", "", ns)})
        return cls._catalogue

    def load(self):
        md = self.catalogue(self.dir.parent).get(self.dirname)
        if md is None:
            self.eml_error = "dataset not in the OpenSearch catalogue"
            return self
        bb = None
        try:
            s_, w_, n_, e_ = (float(x) for x in md["box"].split())
            bb = {"west": w_, "east": e_, "north": n_, "south": s_}
        except (ValueError, AttributeError):
            bb = None
        self.eml = {"package_id": self.dirname, "title": md["title"], "pub_date": (md["updated"] or "")[:10], "alternate_ids": [], "short_name": "", "language": "en",
                    "abstract": strip_html(md["summary"]), "keywords": [], "creators": [{"surname": a, "given": "", "organization": "", "orcid": ""} for a in md["authors"][:8]],
                    "contacts": [], "rights_text": "", "licence_code": None, "licence_note": "NSIDC catalogue entry: no licence field", "bbox": bb, "geo_descriptions": [],
                    "temporal": None, "methods": "", "project": "", "entities": []}
        self.files = sorted(f for f in os.listdir(self.dir) if (self.dir / f).is_file() and TABLE_EXT.search(f)) if self.dir.is_dir() else []
        self.doi = None
        self.short = self.dirname
        self.ctxd = {"title": md["title"], "keywords": "", "abstract": self.eml["abstract"][:600]}
        return self


class ExtPkg(Pkg):
    """(2026-11-07) A dataset of another repository (ORNL DAAC, USGS ScienceBase) that a person downloaded through the repository's web page
    (login or bot check: no harvest): raw/<repository>/<doi_...>/ holds the data tables as downloaded and metadata.json, the repository's own
    metadata written out as fields (title, creators, year, DOI, landing page, licence, box, abstract, methods) with the file it was read from."""

    def load(self):
        p = self.dir / "metadata.json"
        if not p.exists():
            self.eml_error = "metadata.json missing"
            return self
        md = json.loads(p.read_text(encoding="utf-8"))
        self.eml = {"package_id": md.get("doi"), "title": md["title"], "pub_date": str(md.get("year") or ""), "alternate_ids": [md["doi"]] if md.get("doi") else [],
                    "short_name": "", "language": "en", "abstract": md.get("abstract", ""), "keywords": md.get("keywords", []),
                    "creators": [{"surname": c[0], "given": c[1] if len(c) > 1 else "", "organization": "", "orcid": ""} for c in md.get("creators", [])],
                    "contacts": [], "rights_text": md.get("licence_note", ""), "licence_code": md.get("licence_code"), "licence_note": md.get("licence_note"),
                    "bbox": md.get("bbox"), "geo_descriptions": [md.get("place", "")], "temporal": md.get("temporal") or {}, "methods": md.get("methods", ""),
                    "project": md.get("project", ""), "entities": []}
        self.files = sorted(f for f in os.listdir(self.dir) if f != "metadata.json" and (self.dir / f).is_file() and TABLE_EXT.search(f))
        self.doi = (md.get("doi") or "").lower() or None
        self.url = md.get("url")
        self.short = md.get("short") or self.dirname
        self.ctxd = {"title": md["title"], "keywords": "; ".join(self.eml["keywords"]), "abstract": self.eml["abstract"][:600]}
        return self


REPOS = {"adc": {"comp": "adc", "dirname": "arcticdata", "label": "NSF Arctic Data Center", "cls": Pkg},
         "ncdc": {"comp": "ncdc", "dirname": "ncdc", "label": "National Cryosphere Desert Data Center (NIEER, CAS)", "cls": NcdcPkg},
         "nsidc": {"comp": "nsidc", "dirname": "nsidc", "label": "National Snow and Ice Data Center (NSIDC)", "cls": NsidcPkg},
         # (2026-11-07) datasets downloaded by a person through the repository's page (CUSP sources, decision of the authors, 2026-11-06/07)
         "ornldaac": {"comp": "ornldaac", "dirname": "ornldaac", "label": "ORNL DAAC, Oak Ridge, Tennessee, USA", "cls": ExtPkg},
         "sciencebase": {"comp": "sciencebase", "dirname": "sciencebase", "label": "U.S. Geological Survey ScienceBase", "cls": ExtPkg}}


# =====================================================================================================================
# tables: reading, layout, columns
# =====================================================================================================================
class Tbl:
    def __init__(self, pkg, fname, sheet, rows, fmts, meta, entity, full):
        self.pkg, self.fname, self.sheet, self.rows, self.fmts, self.meta, self.entity, self.full = pkg, fname, sheet, rows, fmts, meta, entity, full
        self.key = f"{pkg.dirname}/{fname}" + (f"#{sheet}" if sheet is not None else "")
        self.label = fname + (f" [sheet {sheet}]" if sheet is not None else "")
        self.layout = None
        self.cols = []
        self.specs = {}
        self.kind = None
        self.reason = None
        self.n_total_rows = len(rows)
        self.notes = []


def read_tables(pkg, fname, head_only=False, want_formats=True):
    """Yield Tbl objects (one per sheet). Text files larger than BIG_FILE_BYTES are read from their head unless head_only is False and the
    caller asks for the full table later (Tbl.full False)."""
    p = pkg.path_of(fname) if hasattr(pkg, "path_of") else pkg.dir / fname
    ent = pkg.entity_of(fname)
    low = re.sub(r"__[A-Za-z0-9_-]+$", "", fname).lower()
    if low.endswith((".xlsx", ".xlsm", ".xls")):
        sheets = L.read_workbook(p, formats=want_formats)
        for name, val in sheets.items():
            rows, fm = val if want_formats else (val, None)                 # without formats read_workbook returns the rows alone
            yield Tbl(pkg, fname, name, rows, fm, {"kind": "workbook"}, ent, True)
        return
    big = p.stat().st_size > BIG_FILE_BYTES
    rows, meta = L.read_delimited(p, hint_delimiter=(ent or {}).get("delimiter"), max_rows=HEAD_ROWS if (head_only or big) else None)
    meta["kind"] = "text"
    yield Tbl(pkg, fname, None, rows, None, meta, ent, not (head_only or big) or not meta.get("truncated"))


def nonempty(r):
    return [c for c in r if (c or "").strip()]


def is_sub_header(r, nxt):
    """A row between the header and the data that holds units or a second header line: few cells, all text, hardly any digits."""
    cells = nonempty(r)
    if not cells or len(cells) > max(3, 0.8 * len(r)):
        return False
    if any(M.unit_class(c) == "other" and len(c) > 28 for c in cells):
        return False
    if sum(bool(re.search(r"\d", c)) for c in cells) > 0.2 * len(cells) or any(L.is_num(c) for c in cells):
        return False
    return bool(nonempty(nxt)) or True


def find_layout(tbl, ov=None):
    """Header row(s), final column names and the data rows of a table. Returns a dict or None when no header is found."""
    rows, ent = tbl.rows, tbl.entity
    ov = ov or {}
    names = [a["name"] for a in (ent or {}).get("attributes", [])]
    if "header_row" in ov:
        hi, how = ov["header_row"], "override"
    else:
        hi, how = L.header_candidates(rows, names)
    if hi is None:
        return None
    hdr = list(rows[hi])
    sub_rows = []
    j = hi + 1
    while j < min(len(rows), hi + 3) and (j - hi - 1) < ov.get("sub_header_rows", 2):
        if is_sub_header(rows[j], rows[j + 1] if j + 1 < len(rows) else []):
            sub_rows.append(j)
            j += 1
        else:
            break
    if ov.get("sub_header_rows") == 0:
        sub_rows = []
    width = max([len(hdr)] + [len(rows[k]) for k in sub_rows] + [len(r) for r in rows[hi + 1:hi + 40]])
    hdr += [""] * (width - len(hdr))
    final, unit_sub = [], {}
    last_name = ""
    for c in range(width):
        base = (hdr[c] or "").strip()
        sub = " ".join((rows[k][c] if c < len(rows[k]) else "").strip() for k in sub_rows).strip()
        if sub:
            if not base:
                base = last_name
            if base and sub:
                if M.unit_class(sub) not in ("other", "none"):
                    name = f"{base.rstrip(',')}, {sub}" if True else base
                    unit_sub[c] = sub
                else:
                    name = f"{base} - {sub}"
            else:
                name = sub
        else:
            name = base
        if (hdr[c] or "").strip():
            last_name = (hdr[c] or "").strip()
        final.append(name)
    seen = Counter()
    uniq = []
    for c, nme in enumerate(final):
        nme = nme or f"(blank column {c + 1})"
        seen[nme] += 1
        uniq.append(nme if seen[nme] == 1 else f"{nme} #{seen[nme]}")
    start = (sub_rows[-1] if sub_rows else hi) + 1
    end = len(rows)
    while end > start and not nonempty(rows[end - 1]):
        end -= 1
    foot = 0
    k = end
    while k > start and len(nonempty(rows[k - 1])) <= 1:                  # legend lines: one text cell and nothing else (or blank)
        k -= 1
    if k < end and any(nonempty(rows[x]) for x in range(k, end)):
        foot = end - k
        end = k
        while end > start and not nonempty(rows[end - 1]):
            end -= 1
    if "data_start" in ov:
        start = ov["data_start"]
    if "data_end" in ov:
        end = ov["data_end"]
    return {"header_idx": hi, "sub_idx": sub_rows, "names": uniq, "unit_sub": unit_sub, "start": start, "end": end, "footer_rows": foot, "how": how, "width": width}


def attr_for(col_name, names_by_key, attrs, j, same_count):
    """EML attribute of a column: by normalised name (with and without the unit text), else by position when the counts agree."""
    base, _u = M.split_header_unit(col_name)
    for k in (L.norm_key(col_name), L.norm_key(base), L.norm_key(re.sub(r"[ ,]+(cm|m|mm|%)$", "", col_name))):
        if k and k in names_by_key:
            return names_by_key[k]
    if same_count and j < len(attrs):
        return attrs[j]
    return None


def build_columns(tbl, data_rows):
    """Column dicts for the rules: name, EML info, unit from header / sub-header, examples, numeric statistics, percent-format flag."""
    lay = tbl.layout
    ent = tbl.entity
    attrs = (ent or {}).get("attributes", [])
    names_by_key = {}
    for a in attrs:
        names_by_key.setdefault(L.norm_key(a["name"]), a)
    same = bool(attrs) and len(attrs) == len([n for n in lay["names"] if not n.startswith("(blank")])
    cols = []
    for j, nme in enumerate(lay["names"]):
        a = attr_for(nme, names_by_key, attrs, j, same)
        vals = [(r[j] if j < len(r) else "").strip() for _, r in data_rows[:HEAD_ROWS]]
        ne = [v for v in vals if v]
        nums = [float(v.replace(",", ".").rstrip("%").strip()) for v in ne if L.is_num(v.rstrip("%").strip())]
        pct = 0
        if tbl.fmts:
            fm = [(tbl.fmts[i][j] if i < len(tbl.fmts) and j < len(tbl.fmts[i]) else "") for i, _ in data_rows[:HEAD_ROWS]]
            pct = sum(1 for f in fm if f == "percent")
        base, unit_h = M.split_header_unit(nme)
        col = {"index": j, "name": nme, "labels": (a or {}).get("labels", []), "definition": (a or {}).get("definition", ""), "unit_eml": (a or {}).get("unit"),
               "unit_hdr": unit_h, "unit_sub": lay["unit_sub"].get(j), "scale": (a or {}).get("scale"), "number_type": (a or {}).get("number_type"),
               "format_string": (a or {}).get("format_string"), "missing": [m["code"] for m in (a or {}).get("missing", []) if m["code"] != ""],
               "examples": ne[:4], "n_nonempty": len(ne), "n_numeric": len(nums), "n_seen": len(vals), "vmin": min(nums) if nums else None, "vmax": max(nums) if nums else None,
               "pct_format_cells": pct, "attr_matched": a is not None}
        cols.append(col)
    return cols


# =====================================================================================================================
# column roles for one table
# =====================================================================================================================
def infer_blank_columns(cols, specs):
    """A column without a header whose cells are dates is a date column (Excel sheets that print the date once per block)."""
    for c in cols:
        j = c["index"]
        if c["name"].startswith("(blank column") and specs[j]["role"] == "extra" and c["n_nonempty"] >= 2:
            ds = [v for v in c["examples"]]
            if ds and all(iso_date_any(v) for v in ds):
                specs[j] = {**specs[j], "role": "date", "evidence": ["blank header, cells are dates"], "by": "rule", "confidence": "medium", "ffill": True}


# audit R4 (repository_394, repository_308), 2026-10-24: 'Date_lab' of the Jorgenson O18 tables ('Date results reported by lab') was read as the
# collection date of the samples and the date of their feature; a lab / report / analysis date is not: kept verbatim (the Year column dates the row)
LAB_DATE_NAME = re.compile(r"\blab\b|laboratory|analy[sz]|report|receiv|\brun\b", re.I)
LAB_DATE_DEF = re.compile(r"(reported|analy[sz]ed|measured|received|run) (by|at|in) (the )?lab|date of (the )?(lab|analys)|analysis date|lab(oratory)? (report )?date", re.I)


def lab_dates(cols, specs):
    for c in cols:
        j = c["index"]
        if specs[j]["role"] == "date" and (LAB_DATE_NAME.search(M.norm_text(c["name"])) or LAB_DATE_DEF.search(c.get("definition") or "")):
            specs[j] = {**specs[j], "role": "extra", "evidence": specs[j]["evidence"] + [f"a lab / report date ({(c.get('definition') or c['name'])[:60]!r}), "
                                                                                        "not the collection date: kept verbatim (audit R4)"]}


# audit R4 (repository_493, Ludwig 2018 YKD), 2026-10-24: a gravimetric water content whose EML definition writes its formula takes its mass basis
# from the denominator ('(wet - dry weight)/wet weight * 100' = wet basis; '(wet-dry weight)/dry weight' = dry basis): the keyword rule of
# repos_colmap read 'dry weight' in the numerator as dry basis. A formula-defined column in g/g, which the rules leave verbatim as 'not a percent'
# (Ludwig GWC), is loaded as the same quantity with unit g/g (a mass ratio; the central unit table converts it to percent).
GRAV_FORMULA = re.compile(r"\(\s*(?:wet|fresh|moist)\b[^()]*?-\s*(?:oven[- ]?)?dry\b[^()]*\)\s*/\s*(?:the\s+)?(wet|fresh|moist|dry)\b", re.I)
GRAV_WATER = re.compile(r"water|moisture", re.I)
MASS_RATIO_UNIT = re.compile(r"^(g/g|gramspergram|grampergram|kg/kg|kilogramsperkilogram)$", re.I)


def formula_basis(definition):
    """'dry' | 'wet' | None: the mass basis that a water-content formula of an EML definition writes in its denominator."""
    m = GRAV_FORMULA.search(definition or "")
    return None if not m else ("dry" if m.group(1).lower() == "dry" else "wet")


def formula_gravimetric(cols, specs):
    for c in cols:
        j, df = c["index"], c.get("definition") or ""
        basis = formula_basis(df) if GRAV_WATER.search(df) else None
        if not basis:
            continue
        s = specs[j]
        ev = f"the EML definition writes the formula with the {basis} mass in the denominator: {df.strip()[:120]!r}"
        if s["role"] == "variable" and s.get("variable") == "water_content_gravimetric":
            specs[j] = {**s, "basis": basis, "basis_evidence": ev}
        elif s["role"] == "extra" and c.get("n_numeric") and MASS_RATIO_UNIT.match(re.sub(r"\s+", "", str(c.get("unit_eml") or c.get("unit_hdr") or ""))):
            specs[j] = {**s, "role": "variable", "variable": "water_content_gravimetric", "unit": "g/g", "unit_src": "eml", "pending": "basis", "basis": basis,
                        "basis_evidence": ev, "by": "rule", "confidence": "medium",
                        "evidence": s.get("evidence", []) + [f"a gravimetric water content defined by its formula, unit {c.get('unit_eml') or c.get('unit_hdr')} (mass ratio): loaded (audit R4)"]}


def resolve_table(tbl, overrides, llm_cache):
    overrides = {tbl.key: getattr(tbl, "ov", {})} if getattr(tbl, "ov", None) else overrides
    cols = tbl.cols
    ctxd = dict(tbl.pkg.ctxd)
    ctxd["entity"] = " ".join([(tbl.entity or {}).get("entity_name", ""), (tbl.entity or {}).get("description", ""), tbl.fname])
    specs = M.resolve_columns(tbl.key, cols, ctxd, overrides, llm_cache)
    infer_blank_columns(cols, specs)
    lab_dates(cols, specs)                                                  # audit R4 (repository_394)
    formula_gravimetric(cols, specs)                                        # audit R4 (repository_493)
    # a bare 'ID' column is the feature id when nothing else is
    if not any(s["role"] == "feature" for s in specs.values()):
        for c in cols:
            if re.fullmatch(r"(id|ids|id no|id number|id#)", M.norm_text(c["name"]), re.I) and specs[c["index"]]["role"] == "extra" and c["n_nonempty"] > 0:
                specs[c["index"]] = {**specs[c["index"]], "role": "feature", "evidence": ["the only identifier column of the table ('ID')"], "confidence": "medium", "rank": 50}
                break
    # several feature columns: keep the best-ranked one as the feature, demote the others (kept as candidates for the join with the other tables)
    feats = sorted([j for j, s in specs.items() if s["role"] == "feature"], key=lambda j: (specs[j].get("rank", 99), j))
    tbl.feature_candidates = list(feats)
    for j in feats[1:]:
        specs[j] = {**specs[j], "role": "extra", "evidence": specs[j]["evidence"] + [f"second feature column: '{cols[feats[0]]['name']}' is the feature id"]}
    for role in ("lat", "lon", "elev", "date", "sample"):
        js = [j for j, s in specs.items() if s["role"] == role]
        for j in js[1:]:
            specs[j] = {**specs[j], "role": "extra", "evidence": specs[j]["evidence"] + [f"second {role} column: kept verbatim"]}
    # several depth columns: the one with a unit in its header and range-like cells is the sample depth
    djs = [j for j, s in specs.items() if s["role"] == "depth"]
    # (2026-11-07) a cryostratigraphy table that names its unit depths 'Depth, cm' and its sample depths 'Sample depth, cm' (ADC A2H12V928:
    # Anaktuvuk 2021/2022, Prudhoe Bay 2020, Teshekpuk 2021, Tuktoyaktuk 2019; the package's other files say 'Unit Depth, cm'): the sample
    # depth is the sample's position and the other column the depth of the unit (before: every sample of a unit was one sample at the unit's range)
    if len(djs) > 1 and any(s["role"] == "interval_label" for s in specs.values()) and not any(s["role"] == "interval_depth" for s in specs.values()):
        named = [j for j in djs if re.search(r"\bsample\b", cols[j]["name"], re.I)]
        if len(named) == 1:
            for j in djs:
                if j != named[0]:
                    specs[j] = {**specs[j], "role": "interval_depth",
                                "evidence": specs[j]["evidence"] + [f"'{cols[named[0]]['name']}' is the sample depth and a unit column labels the layers: "
                                                                    f"this is the depth of the unit"]}
            djs = named
    if len(djs) > 1:
        def dscore(j):
            c = cols[j]
            return (2 if (c.get("unit_hdr") or c.get("unit_sub")) else 0) + (1 if any(DEPTH_RANGE.match(x) for x in c["examples"]) else 0)
        best = max(djs, key=lambda j: (dscore(j), -j))
        for j in djs:
            if j != best:
                specs[j] = {**specs[j], "role": "extra", "evidence": specs[j]["evidence"] + [f"another depth column ('{cols[best]['name']}') is the sample depth"]}
    # a single depth-range column and top/bottom columns together: top/bottom win
    if any(s["role"] in ("depth_top", "depth_bottom") for s in specs.values()):
        for j, s in specs.items():
            if s["role"] == "depth" and s.get("confidence") != "high":
                specs[j] = {**s, "role": "extra", "evidence": s["evidence"] + ["top and bottom depth columns exist: this one stays verbatim"]}
    return specs


def reconcile_features(tables):
    """The core / site ids of the sample tables are the reference; a feature table (coordinates, dates) joins them through the candidate id column whose
    values overlap most (Tbl_Site has SiteIDYear AND SiteID; the soil tables carry SiteID). Returns the number of tables whose feature column changed."""
    rel = [t for t in tables if t.kind in ("sample", "layer", "feature") and t.specs]
    fcol = lambda t: next((j for j, s in t.specs.items() if s["role"] == "feature"), None)

    def values(t, j):
        return {norm_id(cell(r, j)) for _, r in t.data_rows[:30000] if cell(r, j).strip()} - {""}
    ref = set()
    for t in rel:
        if t.kind in ("sample", "layer"):
            j = fcol(t)
            if j is not None:
                ref |= values(t, j)
    changed = 0
    if not ref:
        return 0
    for t in rel:
        cands = getattr(t, "feature_candidates", [])
        cur = fcol(t)
        if len(cands) < 2 and cur is not None:
            continue
        score = lambda j: (len(values(t, j) & ref) / max(1, len(values(t, j))))
        cur_score = score(cur) if cur is not None else -1.0
        best = max(cands, key=score) if cands else None
        if best is not None and best != cur and score(best) >= 0.3 and score(best) > cur_score + 0.2:
            if cur is not None:
                t.specs[cur] = {**t.specs[cur], "role": "extra", "evidence": t.specs[cur]["evidence"] + [f"another id column ('{t.cols[best]['name']}') joins the other tables of the package"]}
            t.specs[best] = {**t.specs[best], "role": "feature", "evidence": t.specs[best]["evidence"] + [f"chosen among the id columns: {score(best):.0%} of its values are feature ids of the sample tables"], "confidence": "medium"}
            changed += 1
            t.notes.append(f"feature column set to '{t.cols[best]['name']}' by the overlap with the other tables")
    return changed


def classify_table(tbl):
    """kind: sample | layer | feature | other, with the reason for 'other'. Uses the roles of the columns and the shape of the data."""
    specs, cols = tbl.specs, tbl.cols
    names = " | ".join(c["name"] for c in cols)
    if re.search(r"Is Ref|Peak Nr|\bAmpl\b.*\bBGD\b|\bBGD\b.*\bAmpl\b|Time Code|FileHeader", names):
        return "other", "mass-spectrometer raw output (peaks, amplitudes, background): not sample results"
    roles = Counter(s["role"] for s in specs.values())
    var_js = [j for j, s in specs.items() if s["role"] == "variable" and cols[j]["n_numeric"] + (cols[j]["n_nonempty"] - cols[j]["n_numeric"] if cols[j]["pct_format_cells"] else 0) > 0]
    has_depth = bool(roles["depth_top"] or roles["depth_bottom"] or roles["depth"])
    has_interval = any(r.startswith("interval_") for r in roles)
    has_feature = bool(roles["feature"])
    has_coords = bool(roles["lat"] and roles["lon"])
    n_data = len(tbl.data_rows)
    dates = roles["date"]
    ts = False
    if var_js and dates and n_data > 400 and not (has_depth or roles["sample"] or has_interval):
        ts = True
    if var_js and dates and not ts and n_data >= 100 and (has_feature or has_depth):
        jd = next(j for j, s in specs.items() if s["role"] == "date")
        jf_ = next((j for j, s in specs.items() if s["role"] == "feature"), None)
        jdp = next((j for j, s in specs.items() if s["role"] in ("depth", "depth_top")), None)
        groups = defaultdict(set)
        for _, r in tbl.data_rows[:HEAD_ROWS]:
            groups[(norm_id(cell(r, jf_)) if jf_ is not None else "", cell(r, jdp).strip() if jdp is not None else "")].add(cell(r, jd).strip())
        sizes = sorted(len(v) for v in groups.values())
        if sizes and sizes[len(sizes) // 2] >= 5:
            ts = True
    if n_data > 30000 and not (roles["sample"] or has_depth or has_interval):
        return "other", f"large instrument-like table ({n_data} rows, no sample id and no depth)"
    if ts:
        drop = [j for j in var_js if specs[j]["variable"] in M.NOT_FOR_TIME_SERIES]
        var_js = [j for j in var_js if j not in drop]
        if not var_js:
            return "other", f"time series ({n_data} rows; the same feature and depth is measured on many dates)"
    if var_js:
        if not (has_feature or roles["sample"] or has_coords or has_depth):
            return "other", "variables mapped but no feature id, sample id, depth or coordinates to attach them to"
        return "sample", f"{len(var_js)} variable column(s) mapped"
    if has_interval and (has_depth or has_feature):
        return "layer", "layer / interval descriptions with depths, no measured variable mapped"
    if has_feature and n_data:
        return "feature", "attributes of cores / boreholes / plots only (no mapped variable, no intervals)"
    nm = tbl.fname.lower()
    if re.match(r"ref_|ref-", nm) or (len(cols) <= 6 and not has_feature):
        return "other", "code table / reference table"
    if re.search(r"metadata|description|readme|data_dictionary|field_descr", nm):
        return "other", "data dictionary / metadata table"
    return "other", "no variable of slot_variable.csv mapped and no feature, interval or sample structure"


# =====================================================================================================================
# evidence for the mass basis of a gravimetric content
# =====================================================================================================================
MASS_WATER = re.compile(r"mass of water|water mass|mass water|^water( \(g\))?$|water,? g$|weight of water|^wt[ _]?water", re.I)
MASS_DRY = re.compile(r"dry (soil )?(mass|weight|wt)(?!.*bag)|dry soil mass|dry mass|dry weight(?! w)|dry soil( \(g\))?$|dry,? g$|dry weight \(g\)|^wt[ _]?dry([ _]?gm?)?$|"
                      r"weight of dry soil(?!.*(\+|cntr|with container|plus container))", re.I)
MASS_WET = re.compile(r"wet (soil )?(mass|weight|wt)(?!.*bag)|wet soil mass|wet mass|wet weight(?! w)|wet soil( \(g\))?$|wet,? g$|^wt[ _]?wet([ _]?gm?)?$|"
                      r"weight of wet soil(?!.*(\+|cntr|with container|plus container|decant))", re.I)


def mass_col(cols, rx, j_skip, ctx_hint=""):
    """Index of the first column whose header (or, failing that, EML definition) matches the mass regex rx."""
    for c in cols:
        if c["index"] != j_skip and rx.search(c["name"]):
            return c["index"]
    for c in cols:
        if c["index"] != j_skip and rx.search(c.get("definition") or ""):
            return c["index"]
    return None


def basis_of_gravimetric(tbl, j_var, rows):
    """('dry'|'wet'|None, evidence text) for the gravimetric content in column j_var. Evidence, strongest first:
    (1) masses in the same table: the value equals 100 x water / dry soil (dry) or 100 x water / wet soil (wet) [or the same ratio as a
        fraction] in >= 90 % of the rows that have all three numbers (at least 3 rows);
    (2) the column holds values above 100 % (impossible on a wet-mass basis)."""
    cols = tbl.cols
    jw = mass_col(cols, MASS_WATER, j_var)
    jd = mass_col(cols, MASS_DRY, j_var)
    jt = mass_col(cols, MASS_WET, j_var)

    def num(r, j):
        try:
            return float((r[j] or "").strip().replace(",", ".").rstrip("%")) if j is not None and j < len(r) and (r[j] or "").strip() else None
        except ValueError:
            return None
    if jw is not None and (jd is not None or jt is not None):
        for basis, jb in (("dry", jd), ("wet", jt)):
            if jb is None:
                continue
            n = ok = 0
            for _, r in rows:
                v, w, m = num(r, j_var), num(r, jw), num(r, jb)
                if v is None or w is None or m in (None, 0):
                    continue
                n += 1
                ratio = w / m
                if abs(v - 100 * ratio) <= 0.0051 * abs(v) + 0.011 or abs(v - ratio) <= 0.0051 * abs(v) + 0.00011:
                    ok += 1
            if n >= 3 and ok >= 0.9 * n:
                return basis, f"value = mass of water / {basis} soil mass (columns '{cols[jw]['name']}' / '{cols[jb]['name']}') in {ok} of {n} rows"
    c = cols[j_var]
    if c["vmax"] is not None and c["pct_format_cells"] == 0 and c["vmax"] > 100 and M.unit_class(c.get("unit_hdr") or c.get("unit_sub") or "%") == "percent":
        return "dry", f"the column holds values up to {c['vmax']:g} %: above 100 % is impossible on a wet-mass basis"
    if c["pct_format_cells"] and c["vmax"] is not None and c["vmax"] > 1.0:
        return "dry", f"the column (percent-formatted cells) holds values up to {c['vmax'] * 100:g} %: above 100 % is impossible on a wet-mass basis"
    return None, "no masses in the table and no value above 100 %: the basis cannot be established from the data"


VOL_ICE = re.compile(r"ice volume|volume of ice|vol(ume)? ice", re.I)
VOL_TOT = re.compile(r"total volume|sample volume|volume of (the )?sample|volume,? cm3$|^volume\b", re.I)


def percent_scale(tbl, j_var, variable, rows):
    """'fraction' | 'percent' | None: do the values of a % column hold the ratio itself (0.18 = 18 %) or the percent (18)? Decided only from the table's own
    numbers: gravimetric = mass of water / dry (or wet) soil mass, volumetric = ice volume / total volume, in >= 90 % of >= 3 rows."""
    cols = tbl.cols

    def num(r, j):
        try:
            return float((r[j] or "").strip().replace(",", ".").rstrip("%")) if j is not None and j < len(r) and (r[j] or "").strip() else None
        except ValueError:
            return None
    pairs = []
    if variable in ("water_content_gravimetric", "water_content_gravimetric_dry", "water_content_gravimetric_wet"):
        jw = mass_col(cols, MASS_WATER, j_var)
        for rx in (MASS_DRY, MASS_WET):
            jb = mass_col(cols, rx, j_var)
            if jw is not None and jb is not None:
                pairs.append((jw, jb))
    elif variable == "water_content_volumetric":
        ji = next((c["index"] for c in cols if VOL_ICE.search(c["name"]) and c["index"] != j_var), None)
        jt = next((c["index"] for c in cols if VOL_TOT.search(c["name"]) and c["index"] != j_var), None)
        if ji is not None and jt is not None:
            pairs.append((ji, jt))
    for ja, jb in pairs:
        n = ok_p = ok_f = 0
        for _, r in rows:
            v, a, b = num(r, j_var), num(r, ja), num(r, jb)
            if v is None or a is None or b in (None, 0):
                continue
            n += 1
            ratio = a / b
            ok_p += abs(v - 100 * ratio) <= 0.0051 * abs(v) + 0.011
            ok_f += abs(v - ratio) <= 0.0051 * abs(v) + 0.00011
        if n >= 3 and ok_f >= 0.9 * n and ok_f > ok_p:
            return "fraction"
        if n >= 3 and ok_p >= 0.9 * n:
            return "percent"
    return None


# =====================================================================================================================
# helpers for cells
# =====================================================================================================================
DEPTH_RANGE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-{1,3}|–|—|to)\s*(-?\d+(?:\.\d+)?)\s*(?:cm|m|mm)?\s*$", re.I)
DEPTH_GT = re.compile(r"^\s*(?:>|≥|>=)\s*(\d+(?:\.\d+)?)\s*(?:cm|m|mm)?\s*$")
DEPTH_NUM = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:cm|m|mm)?\s*$", re.I)
EXCEL_DATE_DEPTH = re.compile(r"^(\d{1,2}-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)|(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)-\d{1,2})$", re.I)


MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
# (2026-11-07) a depth range that a spreadsheet turned into a date before the file was saved as CSV: '11-21' -> '21-Nov' (day-month),
# '11-52' -> 'Nov-52' (month-year). ADC A2H12V928 (Kanevskiy et al. borehole tables) holds 70+ such cells in its unit and sample depth columns.
EXCEL_DATE_RANGE = re.compile(r"^\s*(?:(\d{1,2})-([A-Za-z]{3})|([A-Za-z]{3})-(\d{1,2}))\s*$")


def excel_date_range(t):
    """(top, bottom) of a depth range written as a spreadsheet date ('21-Nov' -> 11-21, 'Nov-52' -> 11-52), else None. The month is one end of
    the range and the number the other; a depth range runs downwards, so the smaller is the top."""
    m = EXCEL_DATE_RANGE.match(t or "")
    if not m:
        return None
    num, mon = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
    k = MONTHS.get(mon.lower())
    if k is None:
        return None
    a, b = sorted((float(k), float(num)))
    return a, b


def parse_depth_cell(s):
    """(top, bottom, value, how) from a depth cell: '39-48' / '2--5' -> range; '30' -> point; '>60' / '60+' -> not a position;
    '21-Nov' / 'Nov-52' (a range a spreadsheet read as a date) -> 11-21 / 11-52 (2026-11-07)."""
    t = (s or "").strip()
    if not t:
        return None
    xd = excel_date_range(t)
    if xd:
        return (xd[0], xd[1], None, f"depth cell '{t}' is a range a spreadsheet turned into a date: read as {xd[0]:g}-{xd[1]:g}")
    m = DEPTH_RANGE.match(t)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        how = "double hyphen read as a range" if re.search(r"-{2,}", t) else None
        return (a, b, None, how)
    m = DEPTH_NUM.match(t)
    if m:
        return (None, None, float(m.group(1)), None)
    return None


def cell(r, j):
    return (r[j] if j is not None and j < len(r) else "") or ""


def depth_unit_of(spec_cols, cols, specs, role_js):
    """unit of the depth columns: the unit text of the first depth column that has one."""
    for j in role_js:
        u = specs[j].get("unit")
        if u and pos_unit(u):
            return pos_unit(u)
    return None


def missing_codes(col):
    return {c.strip() for c in col.get("missing", [])} | MISSING_STD


# =====================================================================================================================
# the package plan: features, intervals, samples
# =====================================================================================================================
class Plan:
    def __init__(self, pkg):
        self.pkg = pkg
        self.features = {}                  # fkey -> dict
        self.tables = []                    # Tbl list with kinds
        self.alias = {}                     # (fkey, depth key) -> sample key (from tables that carry both a sample id and a depth)
        self.counts = Counter()
        self.skipped = []
        self.need = []
        self.alias_index = {}               # normalised id -> [(lat text, lon text, elevation text, where)] from the other id columns of tables with coordinates
        # normalised site id (any id column of the site table) -> [{"lat_s", "lon_s", "cells": {norm header: (header, value)}}]: SoilPFrost, thaw depth,
        # landmark of its rows, with the row's coordinates (a short id can name sites of several study areas: R3-03e)
        self.site_by_id = defaultdict(list)
        self.strat_by_id = defaultdict(list)    # (R3-05a) normalised sample id -> [(material, ice, rule, as given, layer id)] from stratigraphy rows

    def feature(self, fkey, label):
        f = self.features.get(fkey)
        if f is None:
            f = self.features[fkey] = {"key": fkey, "label": label, "lat_s": None, "lon_s": None, "elev_s": None, "date_s": None, "site": None, "intervals": {}, "samples": {},
                                       "attr_rows": [], "coord_from": None, "date_iso": None, "elev_unit": "", "lon_conv": None, "lon_fix": None, "outside_bbox": False, "coord_conflict": 0, "tables": set(), "region_text": None}
        return f

    def skip(self, what, n, why):
        for s in self.skipped:
            if s["what"] == what and s["why"] == why:
                s["count"] += n
                return
        self.skipped.append({"what": what, "count": n, "why": why})


def table_extra(tbl, r, used):
    """Everything of the row that is not a loaded value: {header: text as given} for non-empty cells outside `used`."""
    out = {}
    for j, nme in enumerate(tbl.layout["names"]):
        if j in used:
            continue
        v = (r[j] if j < len(r) else "")
        if (v or "").strip():
            out[nme] = v.strip()
    return out


ID_COL_NAME = re.compile(r"\b(id|ids|site|plot|core|borehole|station|profile|pit|name|label|code|pedon|location|point)\b")
ALIAS_STOP = {"na", "none", "unknown", "nan", "null", "nd", "tbd", "other", "all", "mixed"}


def alias_columns(tbl, jf, specs, cols):
    """Id-like columns of a table with coordinates other than its feature column (a Site table keeps SiteID, SiteIDYear and PlotSoilID side by side while the sample
    tables use any one of them): not numeric, mostly unique, not a coordinate / date / depth role. Their values locate features of the sample tables by exact id."""
    out = []
    for c in cols:
        j = c["index"]
        if j == jf or specs[j]["role"] not in ("extra", "feature") or c["n_nonempty"] < 5 or not ID_COL_NAME.search(M.norm_text(c["name"])):
            continue
        vals = [cell(r, j).strip() for _, r in tbl.data_rows if cell(r, j).strip()]
        ds = set(vals)
        if not ds or len(ds) / len(vals) < 0.5 or not any(re.search(r"[A-Za-z]", v) for v in ds) or sum(len(v) for v in ds) / len(ds) > 40:
            continue
        out.append(j)
    return out


PRETREAT_COLS = ("pretreatment", "pretreat", "treatment")
NO_PRETREAT = re.compile(r"^(none|no|untreated|bulk|n/?a|-)$", re.I)
ACID_PRETREAT = re.compile(r"acid|\bhcl\b|decarbonat|carbonate[- ]free|fumigat", re.I)


def pretreatment_aliquots(tbl, specs, cols, jf, jtop, jbot, jdep, jdate):
    """(R5, batch 17, repository_347, S4) (column, {(feature id, depth text, date)}) of a pre-treatment column ('Pre-treatment' None / Acid) and the
    depths of the table analysed with two or more pre-treatments; (None, set()) when there is none."""
    jpre = next((c["index"] for c in cols if L.norm_key(c["name"]) in PRETREAT_COLS and specs[c["index"]]["role"] == "extra"), None)
    if jpre is None:
        return None, set()
    seen = defaultdict(set)
    for _, r in tbl.data_rows:
        if jtop is not None or jbot is not None:
            dt = f"{cell(r, jtop).strip() if jtop is not None else ''}|{cell(r, jbot).strip() if jbot is not None else ''}"
        else:
            dt = cell(r, jdep).strip() if jdep is not None else ""
        k = (norm_id(cell(r, jf).strip()) if jf is not None else "", dt, cell(r, jdate).strip() if jdate is not None else "")
        if cell(r, jpre).strip():
            seen[k].add(cell(r, jpre).strip().lower())
    return jpre, {k for k, v in seen.items() if len(v) >= 2}


AGE_METHOD_COLS = ("agemethod", "datingmethod", "methodofdating")
NON_14C_METHODS = [(re.compile(r"irsl|ir-?osl|pirir|feldspar", re.I), "irsl_age"), (re.compile(r"\bosl\b|optical|lumines|\btl\b", re.I), "osl_age"),
                   (re.compile(r"u/th|u-th|uranium|230th", re.I), "u_th_age"), (re.compile(r"210pb|pb-?210|pb/cs|137cs|cs-?137", re.I), "pb210_age")]
C14_METHOD = re.compile(r"14c|radiocarbon|\bams\b|^c14$", re.I)


# (source-complete review, 2026-10-27, repository_003/004/008) Alaska soils database family (Jorgenson / Kanevskiy releases 2023, 2024, 2026)
NO_DATA_ID = {"nd", "n/d", "na", "n/a", "none", "no data", "nodata"}    # a site / sample id that is a no-data mark ('ND' row of zeros: not a sample)
# MoistMethod / DensMethod of tbl_Soil_Physical (Data_Table_Metadata: 'Est-Estimated, estimates from regression equations or substitution'):
# 'Wt-Vol corr', 'Grav-Vol Corr; 20.224*LN(x)-24.1', 'Vol=2 x Grav when %w..', 'VisEstim'; 'vol estim', 'Wt-Den Corr'. Measured: meas, grav-only ...
EST_METHOD = re.compile(r"corr\b|estim|=\s*\d+\s*x\b|regress", re.I)
EST_METHOD_COLS = {"moistmethod": ("water_content_volumetric", "ice_content_volumetric"), "densmethod": ("dry_bulk_density",)}
D13C_SOURCE_COLS = ("d13csource",)
ASSUMED_RX = re.compile(r"assum", re.I)
LAB_AGE_TEXT = re.compile(r"^\s*RC lab age\s*=\s*(.+?)\s*$", re.I)       # AgeText 'RC lab age=modern' / '=-725': the Age column holds an assigned age
ASSIGNED_NOTE = re.compile(r"\bassign", re.I)
CN_SWAP_MIN_ROWS = 10           # a run of rows of one project whose TotalN exceeds TotalC in every row (YKD LTEM R3820-R3881: 62 rows)


def swapped_cn_rows(tbl):
    """(source-complete review, 2026-10-27, repository_003) {row index} of a chemistry table whose TotalN_pct and TotalC_pct columns are swapped: a run of at least
    CN_SWAP_MIN_ROWS consecutive rows of one project in which every row with both values has TotalN > TotalC, confirmed as a block by the loss on
    ignition (median 'TotalN'/LOI 0.2-0.75, as organic carbon / LOI is; median 'TotalC'/LOI below 0.15). YKD LTEM (lab ids R3820-R3881, 2026 and 2024
    releases): Kash-Exp2-005 LOI 61.9, 'TotalN' 42.7, 'TotalC' 0.624. Cached on the table."""
    if getattr(tbl, "_cn_swap", None) is not None:
        return tbl._cn_swap
    tbl._cn_swap = set()
    if not tbl.specs:
        return tbl._cn_swap

    def col_of(var):
        return next((j for j, s_ in tbl.specs.items() if s_["role"] == "variable" and s_.get("variable") == var
                     and not LAYER_VALUE_HDR.search(tbl.cols[j]["name"])), None)
    jn, jc, jl = col_of("total_nitrogen"), col_of("total_carbon"), col_of("loss_on_ignition")
    jp = next((c["index"] for c in tbl.cols if L.norm_key(c["name"]) == "project"), None)
    if jn is None or jc is None:
        return tbl._cn_swap
    runs, cur, key = [], [], None
    for i, r in tbl.data_rows:
        n_, c_ = fnumber(cell(r, jn)), fnumber(cell(r, jc))
        pk = cell(r, jp).strip() if jp is not None else ""
        if n_ is None or c_ is None:
            continue                                                       # rows without both values neither extend nor break a run
        rec = (i, n_, c_, fnumber(cell(r, jl)) if jl is not None else None)
        if n_ > c_ > 0 and (pk == key or not cur):
            cur.append(rec)
            key = pk
            continue
        if len(cur) >= CN_SWAP_MIN_ROWS:
            runs.append(cur)
        cur, key = ([rec], pk) if n_ > c_ > 0 else ([], None)
    if len(cur) >= CN_SWAP_MIN_ROWS:
        runs.append(cur)
    med = lambda xs: sorted(xs)[len(xs) // 2]
    for run in runs:
        lo = [(n_ / l_, c_ / l_) for _, n_, c_, l_ in run if l_ and 0 < l_ < 100]
        if len(lo) >= 5 and 0.2 <= med([a for a, _ in lo]) <= 0.75 and med([b_ for _, b_ in lo]) < 0.15:
            tbl._cn_swap |= {x[0] for x in run}
    return tbl._cn_swap


# (R7 2026-10-29, fixcheck_069) coordinates that the source gets wrong for a place it names, checked against the place (kept as given, flagged with
# adapter_source_coordinates_wrong_or_unknown): {package id ending: [(place regex on a row cell, latitude as given, note)]}
SOURCE_COORD_TYPOS = {
    "A27M0427G": [(re.compile(r"cussac", re.I), "41.115",
                   "source latitude 41.115 is in Aragon, Spain, but the row names Cussac-Medoc, France (Gironde, ~45.1 N 0.73 W): probably a typo for 45.115; "
                   "kept as given, the point lies ~440 km from the named place (R7 2026-10-29)")],
}


def source_coord_typo(pkg, r, lat_s, lon_s):
    """(R7 2026-10-29, fixcheck_069) the note of a known source coordinate typo for this row (place named in one of its cells and the latitude as
    given), else None. Only the rows listed in SOURCE_COORD_TYPOS."""
    for key, items in SOURCE_COORD_TYPOS.items():
        if not getattr(pkg, "dirname", "").endswith(key):
            continue
        for place, lat_given, note in items:
            if (lat_s or "").strip() == lat_given and any(isinstance(c_, str) and place.search(c_) for c_ in r):
                return note
    return None


def row_age_method(r, jmeth, var_js, specs, cols):
    """(R5, batch 23, repository_374: PFThaw A27M0427G) {column: (variable or 'skip', note)} for the age columns of one row whose own 'Age Method'
    names another dating method than 14C: an OSL age printed in 'Age (14C yr BP)' is osl_age; its copy in 'Cal Age (yr BP)' (the same number) is not
    loaded again, nor a 14C error column (no code for the error of that method; the cells stay verbatim). A method that names no dating method
    ('personal observation') gives age_unspecified. Empty or 14C methods change nothing."""
    m = cell(r, jmeth).strip()
    if not m or C14_METHOD.search(m) and not any(rx.search(m) for rx, _ in NON_14C_METHODS):
        return {}
    var = next((v for rx, v in NON_14C_METHODS if rx.search(m)), "age_unspecified")
    hdr = cols[jmeth]["name"]
    out = {}
    jage = [j for j in var_js if specs[j]["variable"] == "radiocarbon_age"]
    for j in var_js:
        v_ = specs[j]["variable"]
        if v_ == "radiocarbon_age":
            out[j] = (var, f"{hdr} = {m!r}: not a radiocarbon age (column '{cols[j]['name']}' holds the ages of every method)")
        elif v_ == "calibrated_age":
            same = any(cell(r, ja).strip() and cell(r, ja).strip() == cell(r, j).strip() for ja in jage)
            out[j] = ("skip", "copy of the age column") if same else (var, f"{hdr} = {m!r}: not a calibrated 14C age")
        elif v_ == "radiocarbon_age_error":
            out[j] = ("skip", f"{hdr} = {m!r}: not the error of a 14C age")
    return out


def process_table(plan, tbl, rows_all, ov, C):
    """Read the rows of a sample / layer / feature table into the plan."""
    pkg = plan.pkg
    specs, cols, lay = tbl.specs, tbl.cols, tbl.layout
    by_role = defaultdict(list)
    for j, s in specs.items():
        by_role[s["role"]].append(j)
    jf = by_role["feature"][0] if by_role["feature"] else None
    jlat = by_role["lat"][0] if by_role["lat"] else None
    jlon = by_role["lon"][0] if by_role["lon"] else None
    jel = by_role["elev"][0] if by_role["elev"] else None
    jdate = by_role["date"][0] if by_role["date"] else None
    jyear = by_role["year"][0] if by_role["year"] else None
    jsmp = by_role["sample"][0] if by_role["sample"] else None
    jtop = by_role["depth_top"][0] if by_role["depth_top"] else None
    jbot = by_role["depth_bottom"][0] if by_role["depth_bottom"] else None
    jdep = by_role["depth"][0] if by_role["depth"] else None
    jidep = next((j for j in by_role["interval_depth"]), None) if "interval_depth" in by_role else None
    ilab = by_role["interval_label"][0] if by_role["interval_label"] else None
    itex = by_role["interval_texture"][0] if by_role["interval_texture"] else None
    icry = by_role["interval_cryostructure"][0] if by_role["interval_cryostructure"] else None
    ihor = by_role["interval_horizon"][0] if by_role["interval_horizon"] else None
    ides = by_role["interval_description"][0] if by_role["interval_description"] else None
    var_js = [j for j in by_role["variable"]]
    fmt = (cols[jdate].get("format_string") if jdate is not None else None)
    ffill = {j for j, s in specs.items() if s.get("ffill") or (s["role"] in ("feature", "date") and ov.get("ffill", {}).get(cols[j]["name"]))}
    # forward fill (blank cells of a block-structured sheet): only feature / date columns the table itself marks (rule: blank header with dates, or override)
    gm = {}
    for j in var_js:
        s = specs[j]
        if s.get("pending") == "basis" and s["variable"] in M.PSEUDO:
            basis, ev = basis_of_gravimetric(tbl, j, tbl.data_rows)
            if s.get("basis") in ("dry", "wet"):
                basis, ev = s["basis"], s.get("basis_evidence") or ev
            gm[j] = (basis, ev)
            if basis is None and cols[j]["n_nonempty"] > 0:
                plan.need.append({"what": "mass basis of a gravimetric content not established", "table": tbl.key, "column": cols[j]["name"], "evidence_checked": ev,
                                  "values": f"{cols[j]['n_numeric']} numeric, max {cols[j]['vmax']}"})
    held_js = [j for j in var_js if j in gm and gm[j][0] is None]            # basis unestablished: loaded as water/ice_content_unspecified (authors' decision 12, 2026-10-15)
    scale_of = {}
    for j in var_js:
        sp = specs[j]
        if M.unit_class(sp.get("unit")) == "percent" and cols[j]["pct_format_cells"] == 0:
            sc = percent_scale(tbl, j, sp["variable"], tbl.data_rows)
            if sc:
                scale_of[j] = sc
                if sc == "fraction":
                    plan.counts["percent_columns_that_hold_fractions"] += 1
    # a column whose values the sanity range rules out (a temperature in Kelvin read as degrees Celsius) is not loaded
    for j in list(var_js):
        sp = specs[j]
        rng = SANITY_RANGE.get(sp["variable"])
        if rng and cols[j]["vmin"] is not None and (cols[j]["vmin"] > rng[1] or cols[j]["vmax"] < rng[0]):
            plan.need.append({"what": "values outside any plausible range for the mapped variable: not loaded", "table": tbl.key, "column": cols[j]["name"], "variable": sp["variable"],
                              "values": f"{cols[j]['vmin']} .. {cols[j]['vmax']} (unit {sp.get('unit')})", "likely_cause": "a unit mismatch (e.g. Kelvin labelled Celsius)"})
            var_js.remove(j)
    if ov.get("needs_person"):
        plan.need.append({"what": "decision recorded with a hand-made override", "table": tbl.key, "detail": ov["needs_person"]})
    alias_js = alias_columns(tbl, jf, specs, cols) if (jlat is not None and jlon is not None and jf is not None) else []
    has_sample = bool(var_js) or bool(held_js) or jsmp is not None
    jagetext = next((c["index"] for c in cols if L.norm_key(c["name"]) == "agetext"), None)          # 14C: the result when Age holds the code 99999
    jmeth = next((c["index"] for c in cols if L.norm_key(c["name"]) in AGE_METHOD_COLS and specs[c["index"]]["role"] == "extra"), None)      # (R5)
    jmid, mid_neg = mid_depth_col(cols, specs)
    qual_js = [c["index"] for c in cols if QUAL_COL.match(L.norm_key(c["name"])) or L.norm_key(c["name"]) in GAPFILL_OBS_COLS]
    layer_js = {j for j in var_js if LAYER_VALUE_HDR.search(cols[j]["name"]) or LAYER_VALUE_DEF.search(cols[j].get("definition") or "")}
    skip_ids = getattr(tbl, "release_skip", None) or {}
    site_id_js = [c["index"] for c in cols if L.norm_key(c["name"]) in SITE_ID_COLS and c["index"] != jf]
    site_js = [c["index"] for c in cols if L.norm_key(c["name"]) in PF_PRESENCE_COLS + THAW_COLS + LANDMARK_COLS]
    strat_js = {L.norm_key(c["name"]): c["index"] for c in cols if L.norm_key(c["name"]) in STRAT_COLS}          # (R3-05a)
    link_js = {L.norm_key(c["name"]): c["index"] for c in cols if L.norm_key(c["name"]) in STRAT_LINK_COLS}
    gap_js = [c["index"] for c in cols if QUAL_COL.match(L.norm_key(c["name"])) or L.norm_key(c["name"]) in GAPFILL_OBS_COLS + tuple(GAPFILL_ID_COLS)
              + GAPFILL_LAYER_COLS]   # (R3-05b; R4: DataTypeLayer)
    jfrag = next((c["index"] for c in cols if L.norm_key(c["name"]) == "fragpct"), None)
    est_js = {c["index"]: EST_METHOD_COLS[L.norm_key(c["name"])] for c in cols if L.norm_key(c["name"]) in EST_METHOD_COLS}     # (source-complete review, 2026-10-27)
    jd13src = next((c["index"] for c in cols if L.norm_key(c["name"]) in D13C_SOURCE_COLS), None)
    jnotes = next((c["index"] for c in cols if L.norm_key(c["name"]) == "notes"), None)
    cn_swap = swapped_cn_rows(tbl) if getattr(tbl, "release_type", None) == "chem" else set()
    is_c14_release = getattr(tbl, "release_type", None) == "c14"
    pos_ev = next((specs[j].get("unit_evidence") for j in (jtop, jbot) if j is not None and specs[j].get("unit_src") == "inferred"), None)
    used = {j for j in (jf, jlat, jlon, jel, jdate, (jyear if jdate is None else None), jsmp, jtop, jbot, jdep, jidep, ilab, itex, icry, ihor, ides) if j is not None}
    last = {}
    dep_unit = depth_unit_of(None, cols, specs, [j for j in (jtop, jbot, jdep) if j is not None])
    idep_unit = depth_unit_of(None, cols, specs, [j for j in (jidep,) if j is not None]) or dep_unit
    jpre, pre_multi = pretreatment_aliquots(tbl, specs, cols, jf, jtop, jbot, jdep, jdate)      # (R5, batch 17, repository_347)
    n_rows = 0
    seen_rows = set()
    split_ids = getattr(tbl, "point_split", None) or {}                    # (R5) feature id -> its rows' points (row_point_features)
    for i, r in layer_rows(tbl):                                            # audit R4 (repository_402): two layers per row -> two rows
        n_rows += 0 if id(r) in getattr(tbl, "layer_second", ()) else 1
        if not nonempty(r):
            continue
        if id(r) not in getattr(tbl, "layer_of", {}):
            rk = tuple((c_ or "").strip() if isinstance(c_, str) else c_ for c_ in r)
            if rk in seen_rows:
                # (R5, batch 1/3, repository_302/307) an exact copy of an earlier row of the same table (Timling ENVIRONMENT_Thermokarst.csv repeats
                # each plot row 64 times): read once
                plan.skip(f"row of {tbl.label}", 1, "exact copy of an earlier row of the same table (read once)")
                plan.counts["rows_that_exactly_copy_an_earlier_row_not_read_twice"] += 1
                continue
            seen_rows.add(rk)
        for j in ffill:
            if (cell(r, j)).strip():
                last[j] = cell(r, j).strip()
        flabel = cell(r, jf).strip() if jf is not None else ""
        carried = []
        if jf is not None and not flabel and jf in ffill and jf in last:
            flabel = last[jf]
            carried.append(cols[jf]["name"])
        date_s = cell(r, jdate).strip() if jdate is not None else ""
        if jdate is not None and not date_s and jdate in ffill and jdate in last:
            date_s = last[jdate]
            carried.append(cols[jdate]["name"])
        if jdate is None and jyear is not None and cell(r, jyear).strip():
            date_s = cell(r, jyear).strip()                                   # no date column: the year column is the (partial) date of the row
        jplot = getattr(tbl, "plot_col", None)
        if jplot is not None and flabel and cell(r, jplot).strip():
            pv_ = cell(r, jplot).strip()
            flabel = f"{flabel} {(getattr(tbl, 'plot_map', None) or {}).get(pv_.lower(), pv_)}"   # (R6 2026-10-29, repository_259) one feature per site AND plot
        lat_s, lon_s = (cell(r, jlat).strip() if jlat is not None else ""), (cell(r, jlon).strip() if jlon is not None else "")
        elev_s = cell(r, jel).strip() if jel is not None else ""
        if jf is None:
            if lat_s and lon_s:
                flabel = f"{lat_s} {lon_s}"
            elif tbl.sheet is not None:
                flabel = str(tbl.sheet)                                       # one sheet = one core / profile / site (the table names none)
            else:
                flabel = f"(table {tbl.fname})"
        if not flabel:
            plan.skip(f"row of {tbl.label}", 1, "no feature id in the row (blank cell, not carried forward)")
            C.counts["rows_without_feature_id"] += 1
            continue
        if tbl.kind != "feature" and (flabel.strip().lower() in NO_DATA_ID or (jsmp is not None and cell(r, jsmp).strip().lower() in NO_DATA_ID)):
            # (source-complete review, 2026-10-27, repository_003/008) the 'ND' placeholder row of a sample table (every cell ND or 0): not a sample, and its site id 'ND'
            # must not reach the site-table rows whose PlotSoilID is 'nd' / 'na' (a feature with no sample of its own is never loaded)
            plan.skip(f"row of {tbl.label}", 1, "site or sample id is a no-data mark ('ND' / 'nd'): not a site or sample (SC 2026-10-27)")
            plan.counts["rows_whose_site_or_sample_id_is_a_no_data_mark_not_read"] += 1
            continue
        if is_c14_release and jsmp is not None and cell(r, jsmp).strip().startswith("YK-") and not flabel.upper().startswith("YK"):
            # (source-complete review, 2026-10-27, repository_008) 2023 14C rows of the Yukon-Kuskokwim Delta ('YK-T3-025-61', SiteID 'T3-025'): the short id names sites
            # of several study areas (T3-025 is also Barter Island BAIS-T3-025); the newest release's site table calls the YKD site 'YKDE-T3-025'
            flabel = "YKDE-" + flabel
            plan.counts["c14_rows_of_yk_samples_placed_at_the_ykde_site"] += 1
        fkey = norm_id(flabel) or slug(flabel)
        if split_ids and lat_s and lon_s and fkey in split_ids:
            # (R5, batch 18/4, fixcheck_036/066) the rows of this id give their own GPS points (Ludwig YKD: transect / meter points of one site):
            # one sampling feature per point, so every sample sits at its own row's point
            fkey = f"{fkey}@{slug(lat_s + '_' + lon_s)}"
            f = plan.feature(fkey, f"{flabel} @ {lat_s} {lon_s}")
            f["point_note"] = (f"one sampling feature per GPS point of the rows of '{flabel}' ({len(split_ids[norm_id(flabel)])} points in {tbl.label}); "
                               f"label = id as given @ the row's own coordinates (R5)")
        else:
            f = plan.feature(fkey, flabel)
        if fkey in (getattr(tbl, "plot_doubts", None) or {}) and not f.get("coord_doubt_note"):
            f["coord_doubt_note"] = tbl.plot_doubts[fkey]                    # (R6 2026-10-29, per_source_701) Gunther site 14 row 44 latitude typo
        typo = source_coord_typo(plan.pkg, r, lat_s, lon_s)
        if typo and not f.get("coord_doubt_note"):
            f["coord_doubt_note"] = typo                                     # (R7 2026-10-29, fixcheck_069) PFThaw Cussac-Medoc 41.115 (kept as given)
            plan.counts["features_with_a_known_source_coordinate_typo_flagged"] += 1
        f["tables"].add(tbl.key)
        if alias_js and lat_s and lon_s:
            for ja in alias_js:
                ak = norm_id(cell(r, ja).strip())
                if ak and ak != fkey and len(ak) >= 3 and ak.lower() not in ALIAS_STOP:
                    plan.alias_index.setdefault(ak, []).append((lat_s, lon_s, cell(r, jel).strip() if jel is not None else "", f"{tbl.label} row {i + 1} (id column '{cols[ja]['name']}')",
                                                                lon_convention(cols[jlon], specs.get(jlon) if isinstance(specs, dict) else None)))
        if lat_s and lon_s and not f["lat_s"]:
            f["lat_s"], f["lon_s"], f["coord_from"] = lat_s, lon_s, f"{tbl.label} row {i + 1}"
            f["lon_conv"] = lon_convention(cols[jlon], specs.get(jlon) if isinstance(specs, dict) else None) if jlon is not None else None
        elif lat_s and lon_s and f["lat_s"] and (lat_s, lon_s) != (f["lat_s"], f["lon_s"]):
            f["coord_conflict"] += 1
            f.setdefault("row_coords", set()).add((lat_s, lon_s))             # audit R4 (repository_493): the radius covers them (widen_to_rows)
        if jel is not None and cell(r, jel).strip() and not f["elev_s"]:
            f["elev_s"] = cell(r, jel).strip()
            f["elev_unit"] = (cols[jel].get("unit_hdr") or cols[jel].get("unit_sub") or cols[jel].get("unit_eml") or "")
        if date_s and not f["date_s"]:
            f["date_s"] = date_s
            f["date_iso"] = iso_date_any(date_s, fmt)
        loc_s = f"{tbl.label}: row {i + 1}" + (f" ({flabel})" if flabel else "")
        # ---- feature table: attributes only -------------------------------------------------------------------------
        if tbl.kind == "feature":
            # permafrost presence, thaw depth and landmark of the site, under every id the site table gives it, with the row's coordinates
            scells = {L.norm_key(cols[jp]["name"]): (cols[jp]["name"], cell(r, jp).strip()) for jp in site_js if cell(r, jp).strip()}
            if scells:
                for ja in [jf] + site_id_js:
                    k_ = norm_id(cell(r, ja).strip()) if ja is not None else ""
                    if k_:
                        plan.site_by_id[k_].append({"lat_s": lat_s, "lon_s": lon_s, "cells": scells})
            f["attr_rows"].append({"tbl": tbl, "i": i, "locator": loc_s, "extra": table_extra(tbl, r, set()), "date_s": date_s, "lat_s": lat_s, "lon_s": lon_s,
                                   "label": flabel, "carried": carried})
            continue
        smp_early = cell(r, jsmp).strip() if jsmp is not None else ""
        gcells = [(cols[q]["name"], cell(r, q).strip()) for q in gap_js if cell(r, q).strip()]
        st_ = strat_material({k: (cols[j]["name"], cell(r, j).strip()) for k, j in strat_js.items()}) if strat_js else None
        if st_:
            # (R3-05a) the layer's material, for its own sample and for the lab samples it names (not when the row says the lab values were
            # taken from another sample: then the named sample is not this layer's)
            lid = smp_early or f"{flabel} {cell(r, jtop) if jtop is not None else ''}-{cell(r, jbot) if jbot is not None else ''}"
            links = [smp_early] if smp_early else []
            for k, j in link_js.items():
                v_ = cell(r, j).strip()
                tcells = [v for h, v in gcells if L.norm_key(h) in (k.replace("sampleid", "datatype"), "sampleobs")]
                if v_ and not AVERAGE_ROW_ID.match(v_) and not any(GAPFILL_SUB.search(t) or GAPFILL_AVE.search(t) for t in tcells):
                    links.append(v_)
            for v_ in dict.fromkeys(norm_id(x) for x in links if x):
                if v_:
                    plan.strat_by_id[v_].append((*st_, lid))
        newer_vars = skip_ids.get(norm_id(smp_early)) if (smp_early and skip_ids) else None
        if newer_vars is not None:
            row_vars = {specs[j]["variable"] for j in var_js if cell(r, j).strip() and not is_missing_value(cell(r, j), specs[j]["variable"], cols[j])}
            if row_vars <= newer_vars:
                plan.counts[f"rows_of_samples_that_a_newer_release_holds_not_loaded:{getattr(tbl, 'release_type', '')}"] += 1
                continue                                                   # the newest release of the database that holds this sample loads it
            plan.counts[f"rows_of_samples_in_a_newer_release_loaded_for_variables_it_lacks:{getattr(tbl, 'release_type', '')}"] += 1
        if smp_early and AVERAGE_ROW_ID.match(smp_early) and (flabel.lower() in ("none", "ave", "") or any(AVERAGE_WORD.match(cell(r, j).strip()) for j in range(len(r)))):
            plan.skip(f"row of {tbl.label}", 1, "class average used for gap filling (id 'Ave...'), not a sample")
            continue
        # ---- interval ---------------------------------------------------------------------------------------------------
        interval_info = None
        if tbl.kind in ("layer", "sample") and (ilab is not None or itex is not None or icry is not None or ihor is not None or ides is not None or jidep is not None):
            ilabel = cell(r, ilab).strip() if ilab is not None else ""
            idescr = [cell(r, j).strip() for j in (ides,) if j is not None and cell(r, j).strip()]
            tex = cell(r, itex).strip() if itex is not None else ""
            cry = cell(r, icry).strip() if icry is not None else ""
            hor = cell(r, ihor).strip() if ihor is not None else ""
            if jidep is not None:
                itop = ibot = None
                pdc = parse_depth_cell(cell(r, jidep))
                if pdc and pdc[0] is not None:
                    itop, ibot = pdc[0], pdc[1]
                dtext = cell(r, jidep).strip()
            elif jtop is not None or jbot is not None:
                itop, ibot = (fnumber(cell(r, jtop)) if jtop is not None else None), (fnumber(cell(r, jbot)) if jbot is not None else None)
                dtext = f"{cell(r, jtop).strip()}-{cell(r, jbot).strip()}"
            elif jdep is not None:
                pdc = parse_depth_cell(cell(r, jdep))
                itop, ibot = (pdc[0], pdc[1]) if pdc and pdc[0] is not None else (None, None)
                dtext = cell(r, jdep).strip()
            else:
                itop = ibot = None
                dtext = ""
            if ilabel or tex or cry or hor or idescr:
                ikey = f"{dtext}|{ilabel or hor or tex or cry}|{date_s}"
                interval_info = {"label_header": cols[ilab]["name"] if ilab is not None else "", "key": ikey, "label": ilabel or hor or None, "texture": tex or None, "cryo": cry or None, "horizon": hor or None, "descr": " | ".join(idescr) or None,
                                 "top": itop, "bottom": ibot, "unit": idep_unit, "dtext": dtext}
                iv = f["intervals"].setdefault(ikey, {**interval_info, "rows": []})
                iv["rows"].append({"tbl": tbl, "i": i, "locator": loc_s, "extra": table_extra(tbl, r, used | set(var_js)), "date_s": date_s, "carried": carried,
                                   "lat_s": lat_s, "lon_s": lon_s, "elev_s": elev_s})
                plan.counts["interval_rows"] += 1
        # ---- sample -------------------------------------------------------------------------------------------------------
        if not has_sample:
            continue
        top = bot = val = None
        dtxt = ""
        how = None
        row_unit, row_basis, row_deriv = dep_unit, ("inferred" if pos_ev else "as_given"), pos_ev
        if jtop is not None or jbot is not None:
            top, bot = (fnumber(cell(r, jtop)) if jtop is not None else None), (fnumber(cell(r, jbot)) if jbot is not None else None)
            dtxt = f"{cell(r, jtop).strip()}|{cell(r, jbot).strip()}"
        elif jdep is not None:
            pdc = parse_depth_cell(cell(r, jdep))
            dtxt = cell(r, jdep).strip()
            if pdc:
                top, bot, val, how = pdc
        if top is None and bot is None and val is None and jmid is not None and fnumber(cell(r, jmid)) is not None:
            mv = fnumber(cell(r, jmid))                                    # no top or bottom in the row: the mid-depth in metres is the position
            if (mid_neg and mv <= 0) or (not mid_neg and mv >= 0):
                val, row_unit, row_basis = abs(mv), "m", "derived"
                row_deriv = (f"depth = -1 x '{cols[jmid]['name']}' ({cell(r, jmid).strip()} m; the column is negative below the surface)" if mid_neg else
                             f"depth = '{cols[jmid]['name']}' ({cell(r, jmid).strip()} m)") + ": mid-point of the sample, no top or bottom depth in the row"
                plan.counts["sample_positions_from_the_mid_depth_column"] += 1
        lay_ = getattr(tbl, "layer_of", {}).get(id(r))                    # audit R4 (repository_402): one layer of a two-layer row
        if lay_ is not None and top is None and bot is None and val is None:
            dtxt = f"{lay_['name']} layer"
            if lay_["top"] is not None and lay_["bottom"] is not None:
                top, bot, row_unit, row_basis, row_deriv = lay_["top"], lay_["bottom"], "cm", "derived", lay_["deriv"]
                dtxt = f"{lay_['name']} layer {top:g}|{bot:g}"
                plan.counts["sample_positions_from_layer_thicknesses"] += 1
        smp_id = cell(r, jsmp).strip() if jsmp is not None else ""
        values = []
        age_of = {}
        d13_assumed = jd13src is not None and bool(ASSUMED_RX.search(cell(r, jd13src)))
        for j in var_js:
            s = specs[j]
            raw = cell(r, j).strip()
            if newer_vars and s["variable"] in newer_vars:
                plan.counts["values_that_a_newer_release_holds_for_the_same_sample_not_loaded"] += 1
                continue
            if s["variable"].startswith("d13c") and d13_assumed and raw:
                # (source-complete review, 2026-10-27, repository_004/008) d13C_Source 'Assumed': the conventional -25 permil of the age normalisation, not a measurement
                plan.counts["d13c_values_assumed_not_measured_not_loaded"] += 1
                continue
            if s["variable"] == "total_carbon" and is_c14_release and raw:
                # (source-complete review, 2026-10-27, repository_004) 14C table 'C%': %C of the dated fraction (acid-treated organic carbon), not the sample's total carbon;
                # the chemistry table holds the sample's OC (the cell stays verbatim in the row)
                plan.counts["c14_table_carbon_of_the_dated_fraction_not_loaded_as_total_carbon"] += 1
                continue
            if s["variable"] == "radiocarbon_age" and jagetext is not None and raw and raw not in AGE_CODES:
                at_ = cell(r, jagetext).strip()
                lab_ = LAB_AGE_TEXT.match(at_)
                if lab_ or (jnotes is not None and ASSIGNED_NOTE.search(cell(r, jnotes))):
                    # (source-complete review, 2026-10-27, repository_003) 'Age' holds an age the authors assigned (100 / 50 'based on distance from TK edge'); the lab's
                    # age is in AgeText ('RC lab age=modern', '=-725'): that one is loaded, the assigned age stays verbatim
                    if lab_:
                        age_of[j] = {"code": raw, "text": lab_.group(1), "jtext": jagetext, "assigned": True}
                        values.append((j, lab_.group(1)))
                        plan.counts["radiocarbon_ages_assigned_by_the_authors_lab_age_from_agetext"] += 1
                    else:
                        plan.counts["radiocarbon_ages_assigned_by_the_authors_not_loaded"] += 1
                    continue
            if s["variable"] == "radiocarbon_age" and jagetext is not None and (raw == "" or raw in AGE_CODES or raw in missing_codes(cols[j])):
                at = cell(r, jagetext).strip()
                if at:                                                     # Age 99999 (or blank) is a code: AgeText holds the result ('> 48000', '>Mod')
                    age_of[j] = {"code": raw, "text": at, "jtext": jagetext}
                    values.append((j, at))
                    plan.counts["radiocarbon_ages_read_from_agetext"] += 1
                    continue
            if raw == "":
                continue
            if s["variable"] == "radiocarbon_age" and raw in AGE_CODES:
                plan.counts["radiocarbon_age_codes_99999_without_agetext_not_loaded"] += 1
                continue
            if is_missing_value(raw, s["variable"], cols[j]):
                plan.counts["values_that_are_missing_codes_not_loaded"] += 1
                continue
            pv_ = parse.parse_value(raw)
            if pv_["value_num"] is None and pv_["censoring"] == "none" and not PCT_SUFFIX.match(raw):
                plan.counts["non_numeric_values_in_variable_columns_kept_verbatim"] += 1          # stays in the row's extra_as_given
                continue
            values.append((j, raw))
        age_meth = row_age_method(r, jmeth, var_js, specs, cols) if jmeth is not None else {}
        if age_meth:
            plan.counts["age_values_whose_variable_the_rows_dating_method_decides"] += sum(1 for j, _ in values if j in age_meth and age_meth[j][0] != "skip")
            plan.counts["age_values_not_loaded_copy_or_error_of_a_non_14c_age"] += sum(1 for j, _ in values if age_meth.get(j, ("",))[0] == "skip")
            values = [(j, raw) for j, raw in values if age_meth.get(j, ("",))[0] != "skip"]        # stays verbatim in the row's extra
        rflags = [(cols[q]["name"], cell(r, q).strip()) for q in qual_js if cell(r, q).strip() and not QUAL_OK.match(cell(r, q).strip())]
        held_here = [j for j in held_js if cell(r, j).strip()]
        if held_here:
            plan.counts["cells_of_columns_with_unestablished_mass_basis_loaded_as_unspecified"] += len(held_here)
        if not values and not smp_id and not held_here:
            if interval_info is None:
                plan.skip(f"row of {tbl.label}", 1, "no value and no sample id in the row" + (" (depth only)" if dtxt.strip("|") else ""))
            continue                                                       # an interval-only row: loaded as an interval above
        if smp_id:
            skey = f"ID:{norm_id(smp_id) or smp_id}"
            if dtxt.strip("|"):
                plan.alias[(fkey, dtxt + "|" + date_s)] = skey
        else:
            alias = plan.alias.get((fkey, dtxt + "|" + date_s)) if dtxt.strip("|") else None
            skey = alias or (f"D:{dtxt}|{date_s}" if dtxt.strip("|") else f"R:{tbl.key}:{i}")
        pre = cell(r, jpre).strip() if jpre is not None else ""
        if pre and (norm_id(flabel), dtxt, date_s) in pre_multi and not NO_PRETREAT.match(pre):
            # (R5, batch 17, S4) the same depth analysed twice, untreated and acid-treated (Eight Mile Lake CarbonNitrogen 'Pre-treatment'
            # None / Acid): two aliquots, not replicates of one value; the treated one is its own sample
            skey = f"{skey}|pre:{norm_id(pre)}"
            plan.counts["treated_aliquots_kept_as_their_own_sample"] += 1
        sm0 = f["samples"].get(skey)
        if sm0 is not None and top is not None and bot is not None and row_unit in TO_CM and sm0["unit"] in TO_CM:
            k0, t_, b_ = TO_CM[sm0["unit"]], top * TO_CM[row_unit], bot * TO_CM[row_unit]
            conflict = False
            if sm0["top"] is not None and sm0["bottom"] is not None:
                conflict = abs(sm0["top"] * k0 - t_) > 1.0 or abs(sm0["bottom"] * k0 - b_) > 1.0
            elif sm0["value"] is not None and sm0["top"] is None and sm0["bottom"] is None:
                conflict = not (t_ - 1.0 <= sm0["value"] * k0 <= b_ + 1.0)
            if conflict:
                # the same sample id with another depth interval in another table (14C 160-162 cm vs layer 135-160 cm): another sample, not one
                skey = f"{skey}|{dtxt}"
                plan.counts["rows_with_a_known_sample_id_but_another_depth_kept_as_another_sample"] += 1
        sm = f["samples"].setdefault(skey, {"key": skey, "label": smp_id or None, "top": None, "bottom": None, "value": None, "unit": row_unit, "dtext": dtxt, "date_s": date_s,
                                              "rows": [], "meas": [], "how": how, "sample_type": None, "date_iso": iso_date_any(date_s, fmt) if date_s else None, "interval_key": interval_info["key"] if interval_info else None,
                                              "depth_cols": [cols[j]["name"] for j in (jtop, jbot, jdep) if j is not None], "pos_basis": row_basis, "pos_deriv": row_deriv})
        if "|pre:" in skey:
            sm["pretreat"] = pre                                           # (R5) label of a treated aliquot
        if interval_info and (interval_info.get("horizon") or interval_info.get("label")) and not sm.get("row_horizon"):
            sm["row_horizon"] = interval_info.get("horizon") or interval_info.get("label")      # (R5, batch 14: Walker 'Oe' horizon) for sample_material
        if st_ and not sm.get("strat"):
            sm["strat"] = st_                                              # (R3-05a) the row's own texture / cryostratigraphy
        if lay_ is not None and not sm.get("sample_type"):
            sm["sample_type"] = [f"{lay_['name']} layer"]                   # audit R4: 'organic layer' -> the organic hint of sample_material
        if sm["top"] is None and sm["bottom"] is None and sm["value"] is None:
            sm["top"], sm["bottom"], sm["value"], sm["how"] = top, bot, val, how
            sm["unit"], sm["pos_basis"], sm["pos_deriv"] = row_unit, row_basis, row_deriv
        elif (sm["top"] is None or sm["bottom"] is None) and top is not None and bot is not None and sm["value"] is None and sm["unit"] == row_unit \
                and sm["top"] in (None, top) and sm["bottom"] in (None, bot):
            # the first table of the sample gave one end only (the Jorgenson chemistry tables leave DepthTop empty): another table of the same sample gives both
            sm["how"] = "; ".join(x for x in (sm["how"], f"top and bottom depth from {tbl.label} (the first table of the sample gives only one end: "
                                                         f"{sm['top'] if sm['top'] is not None else '-'} / {sm['bottom'] if sm['bottom'] is not None else '-'})") if x)
            sm["top"], sm["bottom"], sm["dtext"] = top, bot, dtxt
            plan.counts["sample_positions_completed_from_another_table_of_the_sample"] += 1
        elif sm["value"] is not None and sm["top"] is None and sm["bottom"] is None and sm.get("pos_basis") == "derived" and top is not None and bot is not None:
            # a 14C mid-depth point (derived) and the top and bottom of the same sample in another table: the interval as given wins
            sm["how"] = "; ".join(x for x in (sm["how"], f"top and bottom depth from {tbl.label} replace the mid-depth point {sm['value']:g} {sm['unit']} of another table") if x)
            sm["top"], sm["bottom"], sm["value"], sm["dtext"] = top, bot, None, dtxt
            sm["unit"], sm["pos_basis"], sm["pos_deriv"] = row_unit, row_basis, row_deriv
            plan.counts["sample_positions_completed_from_another_table_of_the_sample"] += 1
        sm["rows"].append({"tbl": tbl, "i": i, "locator": loc_s, "extra": table_extra(tbl, r, used | {j for j, _ in values}), "date_s": date_s, "carried": carried,
                           "lat_s": lat_s, "lon_s": lon_s, "elev_s": elev_s, "label": flabel, "dtop": top, "dbot": bot, "dunit": row_unit})
        for j, raw in values:
            s = specs[j]
            var = s["variable"]
            unit_text, unit_src = s.get("unit"), s.get("unit_src")
            note = None
            if var in M.PSEUDO:
                basis, ev = gm.get(j, (None, None))
                if basis is None:                                # authors' decision 12: kept as a value whose basis the source does not establish
                    plan.counts["values_loaded_basis_unestablished"] += 1
                    var = "water_content_unspecified" if var == "water_content_gravimetric" else "ice_content_unspecified"
                    note = f"gravimetric content; mass basis (dry or wet) not established from the data: {ev or 'no evidence'}"
                else:
                    var = "water_content_gravimetric_dry" if (var == "water_content_gravimetric" and basis == "dry") else \
                        "water_content_gravimetric_wet" if var == "water_content_gravimetric" else "ice_content_gravimetric"
                    note = f"mass basis ({basis}) established from the data: {ev}"
            if var == "total_carbon" and pre and ACID_PRETREAT.search(pre):
                # (R5, batch 17, repository_347) %C of an acid-treated aliquot (EML: 'acidified with 1M HCl to remove inorganic carbon'): organic carbon
                var = "total_organic_carbon"
                note = ((note + "; ") if note else "") + f"carbon of an acid-treated aliquot ({cols[jpre]['name']} = {pre!r}): carbonate removed, organic carbon (R5)"
            elif var == "total_carbon" and pre and jpre is not None and not NO_PRETREAT.match(pre):
                note = ((note + "; ") if note else "") + f"pre-treatment of the aliquot: {cols[jpre]['name']} = {pre!r}"
            if j in age_meth:                                              # (R5, batch 23) the row's own dating method decides the age variable
                var, note = age_meth[j][0], ((note + "; ") if note else "") + age_meth[j][1]
            if i in cn_swap and var in ("total_nitrogen", "total_carbon"):
                # (source-complete review, 2026-10-27, repository_003) YKD LTEM block: TotalN_pct holds carbon and TotalC_pct nitrogen (block test with the LOI, swapped_cn_rows)
                other = "total_carbon" if var == "total_nitrogen" else "total_nitrogen"
                note = ((note + "; ") if note else "") + (f"columns swapped in the source: '{cols[j]['name']}' holds {other.replace('total_', '')} in this block of "
                                                          f"rows (every row TotalN > TotalC; the carbon agrees with the loss on ignition): loaded as {other} (SC 2026-10-27)")
                var = other
                plan.counts["values_of_a_swapped_totaln_totalc_block_loaded_as_the_other_variable"] += 1
            est = None
            for je, evars in est_js.items():
                if var in evars and EST_METHOD.search(cell(r, je)) and (var != "ice_content_volumetric" or L.norm_key(cols[j]["name"]) == "icevolpct"):
                    est = (f"'{cols[je]['name']}' = {cell(r, je).strip()!r}: an estimate (regression or substitution), not a measurement"
                           + ("; Ice_volpct = Moist_volpct x 1.09 computed from that estimate" if var == "ice_content_volumetric" else "") + " (SC 2026-10-27)")
            if cols[j]["pct_format_cells"] and fm_percent(tbl, i, j):
                unit_text = FRACTION_PCT_UNIT
                note = ((note + "; ") if note else "") + "xlsx cell is formatted as a percentage: the stored value is a fraction (x 100 = the percent shown)"
            elif scale_of.get(j) == "fraction":
                unit_text = FRACTION_DATA_UNIT
                note = ((note + "; ") if note else "") + ("the header says % but the values are fractions: the table's own masses / volumes give value = ratio (not 100 x ratio)")
            if unit_src in ("eml", "definition") and unit_text and not note:
                note = f"unit from the EML attribute ({unit_src}), not printed in the header"
            elif unit_src in ("eml", "definition") and unit_text:
                note += f"; unit from the EML attribute ({unit_src})"
            if unit_text and "?" in unit_text:
                note = ((note + "; ") if note else "") + f"unit text as printed contains '?' (lost character); EML unit: {cols[j].get('unit_eml')}"
            if s.get("definition_note"):
                note = ((note + "; ") if note else "") + s["definition_note"]
            header, locator, age = cols[j]["name"], f'{tbl.label}: column "{cols[j]["name"]}"', age_of.get(j)
            if age:
                header = f'{cols[j]["name"]} / {cols[jagetext]["name"]}'
                locator = f'{tbl.label}: column "{cols[jagetext]["name"]}" (column "{cols[j]["name"]}" holds {age["code"] or "nothing"})'
                note = ((note + "; ") if note else "") + (f"'{cols[j]['name']}' holds {age['code']!r}, an age the authors assigned (row notes / AgeText); the "
                                                          f"laboratory's age is in '{cols[jagetext]['name']}': {cell(r, jagetext).strip()!r} (SC 2026-10-27)" if age.get("assigned") else
                                                          f"'{cols[j]['name']}' holds {age['code']!r}, the database's code for an age outside the dating range; "
                                                          f"the result is the text of '{cols[jagetext]['name']}': {age['text']!r}" if age["code"] else
                                                          f"'{cols[j]['name']}' is empty; the result is the text of '{cols[jagetext]['name']}': {age['text']!r}")
            qbad, qnotes = source_quality(var, rflags)
            dens_doubt = density_vs_masses(tbl, r, j, raw) if var == "dry_bulk_density" else None          # audit R4 (repository_254)
            if dens_doubt:
                note = ((note + "; ") if note else "") + dens_doubt
                plan.counts["dry_density_disagrees_with_the_rows_dry_mass_over_volume_questionable"] += 1
            sm["meas"].append({"var": var, "header": header, "raw": raw, "unit": unit_text, "unit_src": unit_src, "tbl": tbl, "i": i, "j": j, "note": note,
                               "locator": locator, "spec": s, "age": age, "layer": j in layer_js, "qual_bad": qbad, "qual_notes": qnotes, "sid_raw": smp_id,
                               "layer_def": (cols[j].get("definition") or "")[:160], "gap": gapfill_of(var, gcells),
                               "frag": fnumber(cell(r, jfrag)) if jfrag is not None else None, "dens_doubt": bool(dens_doubt), "est": est})
    C.read[f"rows:{tbl.kind}"] += n_rows


FIELD_OBS_VARS = {"visible_ice_content"}            # observed in the field on the layer: a lab data-quality flag does not concern it

# audit R4 (repository_254, Jorgenson MTJ 2009-2011 workbook A2CP5C), 2026-10-24: a dry bulk density that disagrees with the dry mass / volume of
# its own row by more than DENS_MASS_TOL (grab samples: DensDry-gcm3 1.444 against DryWt-g 167.4 / Vol-ml 248.82 = 0.673) does not come from the
# row's masses: kept as given, questionable with both numbers
DRY_MASS_HDR = re.compile(r"(dry ?(wt|weight|mass)|(wt|weight|mass) ?dry)( g| gm| grams?)?", re.I)
VOLUME_HDR = re.compile(r"(sample |total )?vol(ume)?( ml| cm3| cc)?", re.I)
DENS_MASS_TOL = 0.25
DENS_MASS_ABS = 0.05                # g/cm3: below this the two agree within the print (the 2024 release truncates: 0.02 for 0.028; float32 9.99999977648258e-03)
DENS_PART_HDR = re.compile(r"crs|coarse|frag|fine", re.I)


def density_vs_masses(tbl, r, j, raw):
    """Note text when the density in column j disagrees with the row's dry mass / volume (headers in g and ml / cm3), else None. Not for a density
    of the fine earth (2024 release 'DensDryCrsFrg_gcm3': coarse fragments removed, not the whole sample) and not when the two differ by less than
    DENS_MASS_ABS."""
    if DENS_PART_HDR.search(tbl.cols[j]["name"]):
        return None
    hit = lambda rx, c: any(rx.fullmatch(v.strip()) for v in M.norm_text(c["name"]).split("|"))
    jd = next((c["index"] for c in tbl.cols if c["index"] != j and hit(DRY_MASS_HDR, c)), None)
    jv = next((c["index"] for c in tbl.cols if c["index"] != j and hit(VOLUME_HDR, c)), None)
    if jd is None or jv is None:
        return None
    d, m, v = fnumber(raw), fnumber(cell(r, jd)), fnumber(cell(r, jv))
    if not d or not m or not v or d <= 0 or m <= 0 or v <= 0:
        return None
    calc = m / v
    if abs(d / calc - 1) <= DENS_MASS_TOL or abs(d - calc) <= DENS_MASS_ABS:
        return None
    return (f"the dry density {raw} differs from the row's own dry mass / volume ('{tbl.cols[jd]['name']}' {cell(r, jd).strip()} / '{tbl.cols[jv]['name']}' "
            f"{cell(r, jv).strip()} = {calc:.3f}) by a factor {d / calc:.2f}: not the density of these masses (audit R4); value kept as given")


def source_quality(var, flags):
    """(questionable, [notes]) of a measurement from the source's own quality / data-type cells of its row. A flag of a chemistry column concerns the
    chemistry variables, one of a physics column the others; a flag that names parameters ('Outlier BD-Wt%') concerns those only. Outlier, poor, bad and
    substituted ('Sub_AbvBlw': taken from the layer above or below) make the value questionable; the other words ('Ave', 'Fair', 'Dup') are noted."""
    if var in FIELD_OBS_VARS:
        return False, []
    bad, notes = False, []
    for h, v in flags:
        hk = L.norm_key(h)
        if "chem" in hk and var not in CHEM_QUAL_VARS:
            continue
        if "phys" in hk and var in CHEM_QUAL_VARS:
            continue
        named = [vs for rx, vs in QUAL_PARAM if rx.search(v)]
        if named and not any(var in vs for vs in named):
            continue
        notes.append(f"{h}={v!r}")
        bad = bad or bool(QUAL_BAD.search(v))
    return bad, notes


def gapfill_of(var, cells):
    """(R3-05b) [(kind, text)] when the row's data-type / sample-id cells say the value of this variable was not measured on this layer or sample:
    'ave' = a class average used for gap filling (DataTypeChem 'ave', SampleIDChem 'Ave_PM', Sample_obs 'PhysChem_Ave'), 'sub' = the value of another
    sample (Sub_AbvBlw, Sub_Nearby, PhysChem_AbvBlw, PhysChem_NearPrfl). Chemistry cells concern the chemistry variables, physics cells the others."""
    out = []
    for h, v in cells:
        hk, vk = L.norm_key(h), v.strip()
        if hk in GAPFILL_LAYER_COLS:
            # audit R4 (repository_382), 2026-10-24: an extended layer (DataTypeLayer e / ext / extend / es / el) was never observed: the source
            # added it to reach the full metre and copied the values of the layer above, field observations (IceVisPct) included
            if EXTENDED_LAYER.match(vk):
                out.append(("ext", f"{h}={vk!r}: an extended layer, added by the source to reach the full metre increment (Data_Table_Metadata: "
                                   "'e=Extended, es=Ext-short, el=Ext-long'); its values are copied from the observed layer above, not observed at this depth"))
            continue
        if var in FIELD_OBS_VARS:
            continue
        if "chem" in hk and var not in CHEM_QUAL_VARS or "phys" in hk and var in CHEM_QUAL_VARS:
            continue
        if hk in GAPFILL_OBS_COLS and (re.match(r"phys(?!chem)", vk, re.I) and var in CHEM_QUAL_VARS or re.match(r"chem", vk, re.I) and var not in CHEM_QUAL_VARS):
            continue
        if hk in GAPFILL_ID_COLS:
            if AVERAGE_ROW_ID.match(vk):
                out.append(("ave", f"{h}={vk!r}: the class average '{vk}' of the source, used for gap filling, not a measurement of this layer"))
        elif GAPFILL_AVE.search(vk):
            out.append(("ave", f"{h}={vk!r}: a class average (similar texture / ice) used by the source for gap filling, not a measurement of this layer"))
        elif GAPFILL_SUB.search(vk):
            out.append(("sub", f"{h}={vk!r}: the value of another sample (layer above or below, or a similar layer of a nearby profile) assigned "
                               "by the source, not a measurement at this depth"))
    return out


def fnumber(s):
    s = (s or "").strip().replace(",", ".").rstrip("%")
    try:
        return float(s)
    except ValueError:
        return None


def fm_percent(tbl, i, j):
    try:
        return tbl.fmts[i][j] == "percent"
    except (TypeError, IndexError):
        return False


# =====================================================================================================================
# preparing tables, locations, links
# =====================================================================================================================
TO_CM = {"cm": 1.0, "m": 100.0, "mm": 0.1}


def table_override(ov_all, key):
    """Override of one table: exact key first, then '<package>/<file>#*' (every sheet of the workbook)."""
    if key in ov_all:
        return ov_all[key]
    if "#" in key:
        return ov_all.get(key.split("#", 1)[0] + "#*", {})
    return {}


# audit R4 (repository_402, Walker et al. 2021 A2BC3SZ9M), 2026-10-24: a row that holds TWO layers of one plot ('Organic layer ...' and 'Mineral
# layer ...' columns, each layer with its own thickness; aquatic_vegplot_soil_characters_2021.csv) gives two samples, not one sample with two values
# per variable. Depths come from the thicknesses, the organic layer on top of the mineral layer (the usual soil order; the source states none: the
# position is 'derived' and says so), measured from the sediment surface (the pond bottom where the row gives a water depth).
LAYER_COL = re.compile(r"^(mineral|organic) layer\b|\((mineral|organic) layer\)\s*$", re.I)
LAYER_THICK = re.compile(r"^(mineral|organic) layer thickness\s*$", re.I)
LAYER_ORDER = ("organic", "mineral")                    # top to bottom
LAYER_FRACTION = re.compile(r"^%?\s*(gravel|sand|silt|clay)\s*%?$", re.I)
WATER_DEPTH_COL = re.compile(r"water depth", re.I)


def split_layers(tbl):
    """Sets tbl.layer_split {layer: {'thick': column, 'cols': {columns}}} for a two-layer table; the '(mineral layer)' grain-size columns, which
    the rules leave verbatim (they read '(mineral layer)' as the unit), become the fractions of their layer (EML unit percent)."""
    cols, specs = tbl.cols, tbl.specs or {}
    thick, of_col = {}, {}
    for c in cols:
        nm = c["name"].strip()
        m = LAYER_THICK.match(nm)
        if m:
            thick[m.group(1).lower()] = c["index"]
            continue
        m = LAYER_COL.search(nm)
        if m:
            of_col[c["index"]] = (m.group(1) or m.group(2)).lower()
    if set(thick) != set(LAYER_ORDER) or not any(specs.get(j, {}).get("role") == "variable" for j in of_col):
        return
    for j, lay in of_col.items():
        c, s = cols[j], specs[j]
        base = re.sub(r"\((mineral|organic) layer\)", "", c["name"], flags=re.I).strip()
        m = LAYER_FRACTION.match(base)
        if s["role"] == "extra" and m and M.unit_class(M.eml_unit_symbol(c.get("unit_eml")) or "") == "percent":
            specs[j] = {**s, "role": "variable", "variable": f"{m.group(1).lower()}_fraction", "unit": "%", "unit_src": "eml", "by": "rule", "confidence": "medium",
                        "evidence": s.get("evidence", []) + [f"'{base}' of the {lay} layer (header suffix '({lay} layer)', EML unit percent; audit R4)"]}
    tbl.layer_split = {lay: {"thick": thick[lay], "cols": {j for j, l_ in of_col.items() if l_ == lay}} for lay in LAYER_ORDER}
    tbl.layer_water = next((c["index"] for c in cols if WATER_DEPTH_COL.search(c["name"])), None)
    tbl.notes.append("two layers per row (organic over mineral): two samples per row, depths from the layer thicknesses (audit R4)")


# audit R4 (repository_402), 2026-10-24: a bulk density without a stated basis takes the basis of the gravimetric moisture of the same row (and
# layer) when the table's own numbers tie the three together: gravimetric moisture x bulk density = volumetric moisture (theta = w x rho / rho_w,
# which holds for dry-basis w with the dry density, and for wet-basis w with the wet density) in >= 80 % of >= 3 rows, within the rounding of
# the density (Walker 2021: 169.95 % x 0.48 g/cm3 = 81.6 % against 81.27 %)
VOL_MOIST_NAME = re.compile(r"volumetric", re.I)
MOIST_NAME = re.compile(r"moist|water", re.I)


def bd_basis_from_moisture(tbl):
    specs, cols = tbl.specs or {}, tbl.cols
    lay_of = {j: l_ for l_, d in (getattr(tbl, "layer_split", None) or {}).items() for j in d["cols"]}
    groups = defaultdict(dict)                       # layer (None: the whole row) -> {'bd' | 'grav' | 'vol': column}
    for c in cols:
        j, s = c["index"], specs.get(c["index"], {})
        g = groups[lay_of.get(j)]
        if s.get("role") == "variable" and s.get("variable") == "bulk_density_unspecified":
            g.setdefault("bd", j)
        elif s.get("role") == "variable" and s.get("variable") in ("water_content_gravimetric", "water_content_gravimetric_dry", "water_content_gravimetric_wet"):
            g.setdefault("grav", j)
        elif VOL_MOIST_NAME.search(c["name"]) and MOIST_NAME.search(c["name"]) and (s.get("role") == "extra" or s.get("variable") == "water_content_volumetric"):
            g.setdefault("vol", j)
    for g in groups.values():
        if not {"bd", "grav", "vol"} <= set(g):
            continue
        sg = specs[g["grav"]]
        basis = {"water_content_gravimetric_dry": "dry", "water_content_gravimetric_wet": "wet"}.get(sg["variable"]) or sg.get("basis") or \
            basis_of_gravimetric(tbl, g["grav"], tbl.data_rows)[0]
        if basis not in ("dry", "wet"):
            continue
        n = ok = 0
        for _, r in tbl.data_rows:
            w, bd, v = fnumber(cell(r, g["grav"])), fnumber(cell(r, g["bd"])), fnumber(cell(r, g["vol"]))
            if w is None or not bd or not v or bd <= 0 or v <= 0:
                continue
            n += 1
            ok += abs(w * bd / v - 1) <= 0.02 + 0.005 / bd
        if n >= 3 and ok >= 0.8 * n:
            var = "dry_bulk_density" if basis == "dry" else "wet_bulk_density"
            ev = (f"{basis} density: '{cols[g['grav']]['name']}' ({basis} basis) x '{cols[g['bd']]['name']}' = '{cols[g['vol']]['name']}' in {ok} of {n} rows "
                  "(audit R4)")
            s = specs[g["bd"]]
            specs[g["bd"]] = {**s, "variable": var, "evidence": s.get("evidence", []) + [ev],
                              "definition_note": "; ".join(x for x in (s.get("definition_note"), ev) if x)}


BD_METHOD_DRY = re.compile(r"bulk[_ ]?density[_ ]?method\s*:?\s*([^\n]{0,160}?\b(?:dried|oven[- ]?dry|dry (?:mass|weight))\b[^\n]{0,60})|"
                           # (R7 2026-10-29, fixcheck_059/060) Gunther 2024 methods step 'Bulk density: ... Soil samples were dried and sieved to
                           # measure the mass ... We weighed the mass of dried organic samples'
                           r"\bbulk density\s*:\s*([^\n:]{0,300}?\b(?:dried|oven[- ]?dry|dry (?:mass|weight))\b[^\n:]{0,60})", re.I)
# (R7 2026-10-29, fixcheck_059/060) the methods measure the density of the fine fraction (< 2 mm) of mineral soils: said in the note
BD_FINE_FRACTION = re.compile(r"fine[- ]fraction bulk density|(?:less than|<)\s*2\s*mm", re.I)


def bd_basis_from_methods(tbl):
    """(R6 2026-10-29, repository_378/495) Beilman MRB13 peat cores (8 ADC packages, 938 values): 'bulk_density_g_cm-3' carries no basis in its name, but
    the package's EML methods say 'Bulk_density_method: 1-5cc known-volume subsamples, dried 95C': oven-dry mass over a known volume = dry bulk
    density. Only a column mapped to bulk_density_unspecified, only when the methods text names the bulk density method and drying."""
    m = BD_METHOD_DRY.search(((tbl.pkg.eml or {}).get("methods") or "") if getattr(tbl, "pkg", None) is not None else "")
    if not m or not tbl.specs:
        return
    said = (m.group(1) or m.group(2) or "").strip()
    head = "Bulk_density_method" if m.group(1) else "Bulk density"
    fine = BD_FINE_FRACTION.search(m.group(0))
    for j, s in list(tbl.specs.items()):
        if s.get("role") == "variable" and s.get("variable") == "bulk_density_unspecified":
            ev = f"EML methods: '{head}: {said[:120]}': dried mass over a known volume = dry bulk density (R6 2026-10-29)"
            if fine:
                ev += ("; the methods measure mineral soils on the fine fraction (< 2 mm, rock volume subtracted), organic soils on the whole "
                       "sample (R7 2026-10-29)")
            tbl.specs[j] = {**s, "variable": "dry_bulk_density", "evidence": s.get("evidence", []) + [ev],
                            "definition_note": "; ".join(x for x in (s.get("definition_note"), ev) if x)}


def layer_rows(tbl):
    """The data rows of a table; a two-layer row (split_layers) becomes one row per layer with values (the other layer's cells blanked), each
    registered in tbl.layer_of with its depth. A row without a value in either layer stays as it is."""
    sp = getattr(tbl, "layer_split", None)
    if not sp:
        return tbl.data_rows
    tbl.layer_of, tbl.layer_second = {}, set()
    out = []
    for i, r in tbl.data_rows:
        thick = {lay: fnumber(cell(r, d["thick"])) for lay, d in sp.items()}
        wd = fnumber(cell(r, tbl.layer_water)) if getattr(tbl, "layer_water", None) is not None else None
        parts, top = [], 0.0
        for lay in LAYER_ORDER:
            th = thick[lay]
            own = [j for j in sp[lay]["cols"] if tbl.specs[j]["role"] == "variable" and cell(r, j).strip()]
            span = (top, top + th) if (top is not None and th is not None and th >= 0) else (None, None)
            if own:
                other = {j for l_, d in sp.items() if l_ != lay for j in d["cols"]}
                rr = [("" if j in other else v) for j, v in enumerate(r)]
                where = f"below the pond bottom (water depth {wd:g} cm at the collection site)" if wd else "below the sediment / soil surface"
                deriv = (f"depth of the {lay} layer from the layer thicknesses of the row ({', '.join(f'{l_} {thick[l_]:g} cm' for l_ in LAYER_ORDER if thick[l_] is not None)}), "
                         f"{where}; the organic layer is taken to lie on the mineral layer (order not stated by the source)")
                tbl.layer_of[id(rr)] = {"name": lay, "top": span[0], "bottom": span[1], "deriv": deriv}
                if parts:
                    tbl.layer_second.add(id(rr))
                parts.append((i, rr))
            top = span[1]
        out.extend(parts or [(i, r)])
    return out


AGE_ERROR_HDR = re.compile(r"error|±|�|\+/-|\bsigma\b|\bstd\b", re.I)


C14_AGE_NAME = re.compile(r"^\s*(14c|c14|radiocarbon)\s*(age|date)\b", re.I)
NO_UNIT = {"", "dimensionless", "number", "none", "unitless"}


def c14_age_columns(tbl):
    """(R6 2026-10-29, repository_285) Marshall 2023 Eight Mile Lake 'Radiocarbon_EML_watershed.csv': the conventional age '14C age' has the EML unit
    'dimensionless', so the column map rejects it ('its unit does not fit') and the age and its '±' stayed verbatim. A numeric column whose name says
    14C age and whose only stated unit is dimensionless / none is the conventional radiocarbon age in years BP (the 1-sigma column after it then follows
    by age_error_columns). A hand-made override of the column wins."""
    if not tbl.specs:
        return
    ov_cols = (getattr(tbl, "ov", None) or {}).get("columns", {})
    for c in tbl.cols:
        j = c["index"]
        s = tbl.specs.get(j)
        if not s or s["role"] != "extra" or c["name"] in ov_cols or not C14_AGE_NAME.match(c["name"]) or c["n_numeric"] < 1:
            continue
        if (s.get("unit") or "").strip().lower() not in NO_UNIT or any(x["role"] == "variable" and x.get("variable") == "radiocarbon_age"
                                                                         for x in tbl.specs.values()):
            continue
        tbl.specs[j] = dict(s, role="variable", variable="radiocarbon_age", unit="yr", unit_src="inferred", by="rule",
                            evidence=[f"name '{c['name']}' is a conventional 14C age; its stated unit {s.get('unit')!r} is no unit: years BP (R6 2026-10-29)"])


def age_error_columns(tbl):
    """(R5, batch 6/9, repository_393/255) The 1-sigma column printed right after a radiocarbon age ('AgeError' of the Alaska soils database, '14C ±
    (yr)' of Healy, 'Error' of PFThaw) is radiocarbon_age_error, not a spread to keep verbatim. Only the column just after the age column, only when
    its numbers are positive and every row with an error has an age. A hand-made override of the column wins."""
    if not tbl.specs:
        return
    ov_cols = (getattr(tbl, "ov", None) or {}).get("columns", {})
    for c in tbl.cols:
        j = c["index"]
        s, left = tbl.specs.get(j), tbl.specs.get(j - 1)
        if not s or not left or s["role"] != "extra" or left["role"] != "variable" or left["variable"] != "radiocarbon_age" or c["name"] in ov_cols:
            continue
        if not AGE_ERROR_HDR.search(c["name"]) or c["n_numeric"] < 1 or (c["vmin"] is not None and c["vmin"] < 0):
            continue
        with_err = [r for _, r in tbl.data_rows[:HEAD_ROWS] if cell(r, j).strip()]
        if not with_err or sum(1 for r in with_err if cell(r, j - 1).strip()) < 0.8 * len(with_err):
            continue                                                       # most errors must sit beside an age (blank ages: AgeText '>48000')
        unit = s.get("unit") if re.search(r"\byr|year|^a$", s.get("unit") or "", re.I) else "yr"   # EML unit 'number' (Alaska 2026): years, as the age
        tbl.specs[j] = dict(s, role="variable", variable="radiocarbon_age_error", unit=unit, unit_src=s.get("unit_src") or "inferred", by="rule",
                            evidence=[f"1-sigma column right after the radiocarbon age '{tbl.cols[j - 1]['name']}' (R5)"])


def _num(s):
    s = (s or "").strip()
    return float(s) if L.is_num(s) else None


def borehole_summary_layers(rows, spec):
    """(2026-11-05, ADC A2P55DJ80 Bethel geotechnical reports) a table with ONE row per borehole that states the depth to frozen ground ->
    one row per interval the row states, in the columns the layer reader knows; the borehole's own columns are kept on every row.
    spec (table override 'borehole_summary_layers'): id, alt_id, presence, top, bottom, hole_depth (column names), open_bottom (cells meaning
    'frozen to the bottom of the hole'), missing (no-data codes of the depth cells), ice_flags {column: what a 1 means}. Nothing is
    inferred beyond the table:
      presence 1 + a top: frozen interval top .. bottom (an open bottom = the hole depth, said in the description); nothing above or below;
      presence 0: the table reports no permafrost to the hole depth: an unfrozen interval 0 .. hole depth; where it still gives frozen-ground
        depths, that interval is frozen but not permafrost (SF, seasonal frost) and the unfrozen interval starts below it;
      any other presence (999, not defined in the EML): no interval, the borehole and its columns only.
    The row's label is the id, with the alternative id in brackets where an id is used by more than one row (the same id in two reports).
    The descriptions say 'presence code', not the column name: hpc/scope_check.py pf_hint reads any 'permafrost' as a hint of frozen ground."""
    head = [h.strip() for h in rows[0]]
    ix = {h: k for k, h in enumerate(head)}
    get = lambda r, c: (r[ix[c]] if ix.get(c) is not None and ix[c] < len(r) else "").strip()
    ids = Counter(get(r, spec["id"]) for r in rows[1:])
    out = [list(rows[0]) + ["Borehole", "Interval_Top_m", "Interval_Bottom_m", "FrozenStatus", "Interval_Description"]]
    for r in rows[1:]:
        if not any((x or "").strip() for x in r):
            continue
        bid, alt = get(r, spec["id"]), get(r, spec["alt_id"])
        label = f"{bid} [{alt}]" if ids[bid] > 1 and alt else bid
        pres, top_s, bot_s, hole_s = get(r, spec["presence"]), get(r, spec["top"]), get(r, spec["bottom"]), get(r, spec["hole_depth"])
        miss = set(spec.get("missing", []))
        top, bot, hole = (None if x in miss else _num(x) for x in (top_s, bot_s, hole_s))
        ice = "; ".join(f"{c}={get(r, c)} ({what})" for c, what in spec.get("ice_flags", {}).items() if get(r, c) == "1")
        stated = f"{spec['top']}={top_s}, {spec['bottom']}={bot_s}, {spec['hole_depth']}={hole_s}"
        lay = []
        if pres == "1" and top is not None:
            if bot is None and bot_s in spec.get("open_bottom", []) and hole is not None:
                bot, how = hole, f"frozen to the bottom of the hole ('{bot_s}'): bottom = the hole depth"
            else:
                how = "frozen ground as stated"
            if bot is not None and bot >= top:
                lay.append((top, bot, "F", f"permafrost reported (presence code 1); {how} ({stated})" + (f"; {ice}" if ice else "")))
        elif pres == "0" and hole is not None:
            start = 0.0
            if top is not None and bot is not None and bot >= top:
                lay.append((top, bot, "SF", f"seasonal frost: frozen ground reported, no permafrost reported (presence code 0) ({stated})"
                            + (f"; {ice}" if ice else "")))
                start = bot
            if hole > start:
                lay.append((start, hole, "U", f"no permafrost reported (presence code 0) down to the hole depth ({stated})"
                            + (f"; {ice}" if ice and not lay else "")))
        if not lay:
            out.append(list(r) + [label, "", "", "", ""])
        for t, b, fs, d in lay:
            out.append(list(r) + [label, f"{t:g}", f"{b:g}", fs, d])
    return out


def prepare_table(tbl, ov_all, llm_cache):
    """Layout, columns, roles and kind of one table. Never raises for odd content: a table that cannot be understood is kind 'other'."""
    ov = table_override(ov_all, tbl.key)
    tbl.ov = ov
    if ov.get("borehole_summary_layers") and tbl.rows:
        tbl.rows = borehole_summary_layers(tbl.rows, ov["borehole_summary_layers"])     # (2026-11-05, A2P55DJ80)
        tbl.n_total_rows = len(tbl.rows)
    lay = find_layout(tbl, ov)
    if lay is None:
        tbl.kind, tbl.reason = "other", "no header row recognised"
        return tbl
    tbl.layout = lay
    tbl.data_rows = [(i, tbl.rows[i]) for i in range(lay["start"], min(lay["end"], len(tbl.rows))) if nonempty(tbl.rows[i])]
    tbl.cols = build_columns(tbl, tbl.data_rows)
    tbl.specs = resolve_table(tbl, ov_all, llm_cache)
    c14_age_columns(tbl)                                                    # (R6 2026-10-29, repository_285: Marshall '14C age' unit 'dimensionless')
    age_error_columns(tbl)                                                  # (R5, batch 6/9: Healy '14C ±', Alaska 'AgeError')
    bd_basis_from_methods(tbl)                                              # (R6 2026-10-29, repository_378/495: Beilman MRB13 'dried 95C')
    split_layers(tbl)                                                       # audit R4 (repository_402)
    bd_basis_from_moisture(tbl)                                             # audit R4 (repository_402)
    tbl.kind, tbl.reason = classify_table(tbl)
    if ov.get("kind"):
        tbl.kind, tbl.reason = ov["kind"], f"set by hand: {ov.get('note', '')}"[:200]
    return tbl


def _sig(t):
    return {L.norm_key(n) for n in t.layout["names"] if not n.startswith("(blank")} - {""}


DEC_RX = re.compile(r"^[-+]?\d*\.(\d+)(?:[eE][-+]?\d+)?$")


def _varset(t):
    return {s["variable"] for s in (t.specs or {}).values() if s["role"] == "variable"}


def _same_cells(a, b, n_rows=600):
    """Share of the non-empty cells of the shared columns that agree, row by row (first n_rows): text after collapsing blanks, numbers within the rounding
    of the less precise copy (0.0882 and 0.09; 17.5 and 17.50). A copy agrees almost everywhere; two long-format tables with the same columns do not."""
    jb = {L.norm_key(nm): j for j, nm in enumerate(b.layout["names"])}
    pairs = [(j, jb[L.norm_key(nm)]) for j, nm in enumerate(a.layout["names"]) if L.norm_key(nm) in jb and not nm.startswith("(blank")]
    n = ok = 0
    for (_, ra), (_, rb) in zip(a.data_rows[:n_rows], b.data_rows[:n_rows]):
        for ja, jb_ in pairs:
            x, y = re.sub(r"\s+", " ", cell(ra, ja)).strip(), re.sub(r"\s+", " ", cell(rb, jb_)).strip()
            if not x and not y:
                continue
            n += 1
            if x == y:
                ok += 1
                continue
            fx, fy = fnumber(x), fnumber(y)
            if fx is not None and fy is not None and L.is_num(x.rstrip("%")) and L.is_num(y.rstrip("%")):
                dx, dy = (len(m.group(1)) if (m := DEC_RX.match(x)) else 0), (len(m.group(1)) if (m := DEC_RX.match(y)) else 0)
                ok += abs(fx - fy) <= 0.5 * 10.0 ** -min(dx, dy) + 1e-9 * max(1.0, abs(fx))
    return ok / n if n else 0.0


def _decimals(t):
    """Decimal digits written in the numeric cells of the first rows: the precision of a copy (an export rounds 0.0882 to 0.09)."""
    n = 0
    for _, r in t.data_rows[:HEAD_ROWS]:
        for c in r:
            m = DEC_RX.match((c or "").strip())
            if m:
                n += len(m.group(1))
    return n


def drop_copy_tables(tables, overrides, llm_cache):
    """Two tables of one package with the same columns (>= 90 % of the names) and the same rows (row count within 1 %, >= 90 % of the values of the first
    shared id column) are one table delivered twice: a workbook sheet and its csv export (A2PR7MW2P), or a file that holds another table's rows
    (A21V5BG5T Tbl_Soil_Physical_2026.csv = the chemistry table). Only the copy with more decimal digits is loaded (full precision); it inherits the EML
    attribute list of the other when it has none (a workbook sheet has no EML entity of its own). Returns [(dropped, kept, digits dropped, digits kept)]."""
    cand = [t for t in tables if t.layout and getattr(t, "data_rows", None) and t.kind in ("sample", "layer", "feature")]
    out, gone = [], set()
    for a_i, a in enumerate(cand):
        for b in cand[a_i + 1:]:
            if id(a) in gone or id(b) in gone:
                continue
            sa, sb = _sig(a), _sig(b)
            if not sa or len(sa & sb) < 0.9 * len(sa | sb):
                continue
            na, nb = len(a.data_rows), len(b.data_rows)
            if abs(na - nb) > max(2, 0.01 * max(na, nb)):
                continue
            ja = next((j for j, nm in enumerate(a.layout["names"]) if L.norm_key(nm) in sb                 # first shared column that is mostly filled
                       and sum(1 for _, r in a.data_rows[:200] if cell(r, j).strip()) >= 0.5 * min(200, na)), None)
            if ja is None:
                continue
            jb = next(j for j, nm in enumerate(b.layout["names"]) if L.norm_key(nm) == L.norm_key(a.layout["names"][ja]))
            va = {cell(r, ja).strip() for _, r in a.data_rows} - {""}
            vb = {cell(r, jb).strip() for _, r in b.data_rows} - {""}
            if not va or len(va & vb) < 0.9 * max(len(va), len(vb)):
                continue
            if _same_cells(a, b) < 0.9:
                continue                                                    # same layout, other values (Mehlich3_Al vs Mehlich3_Ca): not a copy
            da, db = _decimals(a), _decimals(b)
            keep, drop, dk, dd = (a, b, da, db) if (da > db or (da == db and a.key <= b.key)) else (b, a, db, da)
            if keep.entity is None and drop.entity is not None:
                keep.entity = drop.entity                                   # the export's EML attribute list (definitions, units) describes the same columns
                prepare_table(keep, overrides, llm_cache)
            vk, vd = _varset(keep), _varset(drop)
            why = "the copy with more decimal digits is loaded"
            if not vd <= vk:
                if vk <= vd:                                                # the precise copy maps fewer variables (no units in the sheet): the complete one wins
                    keep, drop, dk, dd = drop, keep, dd, dk
                    why = "the copy whose columns map more variables is loaded, although it has fewer decimal digits"
                else:
                    continue                                                # each maps variables the other does not: both are loaded as before
            gone.add(id(drop))
            drop.copy_of = keep.label                                       # never reclassified later (reconcile_features)
            drop.kind, drop.reason = "other", (f"copy of {keep.label} (same columns and rows); {why} ({dk} vs {dd} decimal digits in the first {HEAD_ROWS} rows)")
            out.append((drop, keep, dd, dk))
    return out


ORIGINAL_STEM = re.compile(r"^(.*?)[-_ ]?original$", re.I)


def original_twins(tables):
    """(R5, batch 18/4/8, fixcheck_036/039/044/097) A file 'X_original.csv' next to 'X.csv' in the same package is the earlier version of one table:
    Ludwig 2018 YKD_soil_permafrost_original.csv repeats YKD_soil_permafrost.csv with other header spellings ('Sample ID' / 'Sample_ID', 'Cryo_A' /
    'Cryo_A_Type'), so drop_copy_tables does not see a copy, and its pH was stored a second time. The processed twin is loaded, the original is not.
    Returns [(dropped, kept)]."""
    by_stem = {}
    for t in tables:
        by_stem.setdefault((Path(t.fname).stem.lower(), t.sheet), t)
    out = []
    for t in tables:
        m = ORIGINAL_STEM.match(Path(t.fname).stem)
        keep = by_stem.get((m.group(1).lower(), t.sheet)) if m and m.group(1) else None
        if keep is None or keep is t or getattr(t, "copy_of", None):
            continue
        t.copy_of = keep.label
        t.kind, t.reason = "other", f"the '_original' version of {keep.label} (same table, earlier file of the release): the processed twin is loaded (R5)"
        out.append((t, keep))
    return out


RELEASE_IDS = {}                                     # package folder -> {table type: {normalised sample id: variables}} read from its files
LOADED_RELEASE_IDS = {}                              # the same, for what a release really loaded in this run (a sample whose feature has no coordinates is not)


def table_type(t):
    """Kind of a table of the Jorgenson / Kanevskiy soils databases from its column names (file names are not reliable: see drop_copy_tables)."""
    s = _sig(t)
    if "sitelayerid" in s:
        return "strat"
    if s & {"agetext", "d14c", "fracmodern"}:
        return "c14"
    if s & {"densdrygcm3", "moistwtpct", "icevolpct"}:
        return "phys"
    if s & {"totalcpct", "ocpct", "totalnpct", "ctot", "corg", "ntot"}:          # 'C-tot%', 'C-org%', 'N-tot%' of the 2013 workbook (A2CP5C)
        return "chem"
    if s & {"d18ovsmow", "d2hvsmow"}:
        return "o18"
    return None


def release_family(pkg):
    """(family name, member endings newest first, position of this package) or None."""
    for fam, members in RELEASE_FAMILIES.items():
        for k, m in enumerate(members):
            if pkg.dirname.endswith(m):
                return fam, members, k
    return None


def release_ids(base, dirname, overrides, llm_cache):
    """{table type: {sample id: variables with a value}} of one release (its copy tables removed), read from its files (cached)."""
    if dirname in RELEASE_IDS:
        return RELEASE_IDS[dirname]
    pkg = Pkg(dirname, base).load()
    tables, out = [], defaultdict(set)
    for fname in pkg.files:
        try:
            for tbl in read_tables(pkg, fname, want_formats=False):
                prepare_table(tbl, overrides, llm_cache)
                tables.append(tbl)
        except Exception:
            continue
    drop_copy_tables(tables, overrides, llm_cache)
    for t in tables:
        tt = table_type(t) if t.layout else None
        js = next((j for j, s in t.specs.items() if s["role"] == "sample"), None) if t.specs else None
        if t.kind in ("sample", "layer") and tt and js is not None:
            vjs = [j for j, s in t.specs.items() if s["role"] == "variable"]
            d = out.setdefault(tt, defaultdict(set))
            for _, r in t.data_rows:
                k = norm_id(cell(r, js).strip())
                if k:
                    d[k] |= {t.specs[j]["variable"] for j in vjs if cell(r, j).strip() and not is_missing_value(cell(r, j), t.specs[j]["variable"], t.cols[j])}
    RELEASE_IDS[dirname] = dict(out)
    return RELEASE_IDS[dirname]


def db_release_labels(rn, dirname):
    """ (source-complete review, 2026-10-27) normalised sample labels that the release `dirname` loaded into the database (alternate_identifier adc_sample_label issued by it),
    or None when it has loaded none (not run yet). A release run in another job (--adc-only shards) has no LOADED_RELEASE_IDS here."""
    if rn is None:
        return None
    got = {norm_id(r_[0]) for r_ in rn.con.execute("SELECT identifier FROM alternate_identifier WHERE entity_kind='sample' AND scheme='adc_sample_label' AND issuer=?",
                                                   (dirname,))}
    return got or None


def newer_release_ids(pkg, fam, overrides, llm_cache, rn=None):
    """{table type: {sample id: variables with a value}} of the releases of the family that are newer than pkg, and their folder names.
    (source-complete review, 2026-10-27, repository_003/004) a newer release that ran in an earlier job: only the samples it really loaded (the database) count, so the rows
    of a sample it could not place (AUTC-3/6/7/9, HC671 14C rows) are loaded by the older release instead of being lost."""
    _f, members, k = fam
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    ids_, names = defaultdict(lambda: defaultdict(set)), []
    for m in members[:k]:
        d = next((d_ for d_ in dirs if d_.endswith(m)), None)
        if d is None:
            continue
        names.append(d)
        held = LOADED_RELEASE_IDS[d] if d in LOADED_RELEASE_IDS else release_ids(base, d, overrides, llm_cache)   # this run's load wins over the files
        in_db = db_release_labels(rn, d) if d not in LOADED_RELEASE_IDS else None
        for tt, v in held.items():
            for sid, vs in v.items():
                if in_db is not None and sid not in in_db:
                    continue                                               # (SC) in the newer release's files, but not loaded by it
                ids_[tt][sid] |= vs
    return dict(ids_), names


RELEASE_COORDS = {}                                  # package folder -> {normalised site id: [(lat text, lon text, where)]} from its site tables
RELEASE_TABLES = {}                                  # package folder -> its prepared tables, copy tables removed (read once per run)
RELEASE_DEPTHS = {}                                  # package folder -> {normalised sample id: {(top cm, bottom cm, where)}}
# id columns of a site table that name a site in another release (R3-05e: the 2024 tables key some sites by SiteIDFld only, e.g. 'IRT-60' for
# IR-T1-060-2011); an id that names several places is harmless here: the other releases must agree among themselves within 1e-4 deg
RELEASE_ID_COLS = SITE_ID_COLS + ("siteidfld",)


def release_tables(base, dirname, overrides, llm_cache):
    """Every table of one release, prepared, its copy tables removed (cached)."""
    if dirname in RELEASE_TABLES:
        return RELEASE_TABLES[dirname]
    pkg = Pkg(dirname, base).load()
    tables = []
    for fname in pkg.files:
        try:
            for tbl in read_tables(pkg, fname, want_formats=False):
                prepare_table(tbl, overrides, llm_cache)
                tables.append(tbl)
        except Exception:
            continue
    drop_copy_tables(tables, overrides, llm_cache)
    RELEASE_TABLES[dirname] = tables
    return tables


def release_coords(base, dirname, overrides, llm_cache):
    """Coordinates of every id column of the site tables of one release (copy tables removed, so a workbook sheet wins over its rounded csv export)."""
    if dirname in RELEASE_COORDS:
        return RELEASE_COORDS[dirname]
    out = {}
    for t in release_tables(base, dirname, overrides, llm_cache):
        if not (re.search(r"site", t.fname, re.I) or re.search(r"\.xlsx?$|\.xlsm$", t.fname, re.I)):
            continue
        if t.kind == "other" or not t.specs:
            continue
        jlat = next((j for j, s in t.specs.items() if s["role"] == "lat"), None)
        jlon = next((j for j, s in t.specs.items() if s["role"] == "lon"), None)
        idjs = [c["index"] for c in t.cols if L.norm_key(c["name"]) in RELEASE_ID_COLS]
        if jlat is None or jlon is None or not idjs:
            continue
        for i, r in t.data_rows:
            la, lo = cell(r, jlat).strip(), cell(r, jlon).strip()
            if PLAIN.match(la) and PLAIN.match(lo):
                for j in idjs:
                    k = norm_id(cell(r, j).strip())
                    if k:
                        out.setdefault(k, []).append((la, lo, f"{dirname} {t.label} row {i + 1}"))
    RELEASE_COORDS[dirname] = out
    return out


def release_depths(base, dirname, overrides, llm_cache):
    """(R3-05f) {normalised sample id: {(top cm, bottom cm, where, lab)}} from the sample and layer tables of one release that give both ends; lab = False
    for a stratigraphy table (its SiteLayerID can repeat a lab sample id for the whole layer: KFUW-2-179 is the layer 150-179 cm and the sample 174.6-179 cm)."""
    if dirname in RELEASE_DEPTHS:
        return RELEASE_DEPTHS[dirname]
    out = defaultdict(set)
    for t in release_tables(base, dirname, overrides, llm_cache):
        if t.kind not in ("sample", "layer") or not t.specs:
            continue
        role = lambda r_: next((j for j, s in t.specs.items() if s["role"] == r_), None)
        js, jt, jb = role("sample"), role("depth_top"), role("depth_bottom")
        if js is None or jt is None or jb is None:
            continue
        u = depth_unit_of(None, t.cols, t.specs, [jt, jb])
        if u not in TO_CM:
            continue
        lab = table_type(t) != "strat"
        for i, r in t.data_rows:
            k, a, b_ = norm_id(cell(r, js).strip()), fnumber(cell(r, jt)), fnumber(cell(r, jb))
            if k and a is not None and b_ is not None and a <= b_:
                out[k].add((round(a * TO_CM[u], 3), round(b_ * TO_CM[u], 3), f"{dirname} {t.label} row {i + 1}", lab))
    RELEASE_DEPTHS[dirname] = out
    return out


def complete_depths(pkg, fam, feats, overrides, llm_cache):
    """(R3-05f) A sample of this release that gives one end of its depth only (the 2026 chemistry table leaves DepthTop empty) gets the interval that
    another release of the database gives for the same sample id, when that interval has the same known end (within 1 cm) and the releases agree on
    one interval. Without it the bottom-only point and the older release's interval became two positions of one sample (depth_view took the bottom)."""
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    others = [d for m in fam[1] for d in dirs if d.endswith(m) and d != pkg.dirname]
    n = 0
    for f in feats:
        for sm in f["samples"].values():
            if sm.get("label") and sm["value"] is None and sm["unit"] in TO_CM and sm["top"] is not None and sm["bottom"] is not None \
                    and sm["rows"] and all(_is_layer_row(rr) for rr in sm["rows"]):
                # (R3-05i) a stratigraphy layer sample of this release whose id is a lab sample of another release with an overlapping depth: the same
                # physical sample, whose depth is the lab interval (KFUW-2-179: layer 150-179 cm, lab sample 174.6-179 cm)
                k = TO_CM[sm["unit"]]
                lay = (sm["top"] * k, sm["bottom"] * k)
                got = {(a, b_): w for d in others for a, b_, w, lab in release_depths(base, d, overrides, llm_cache).get(norm_id(sm["label"]), ())
                       if lab and depths_overlap(lay, (a, b_))}
                if len({(round(a), round(b_)) for a, b_ in got}) == 1 and next(iter(got)) != lay:
                    (a, b_), w = next(iter(got.items()))
                    sm["layer_iv"] = (sm["top"], sm["bottom"], sm["unit"], f["label"])
                    sm["how"] = "; ".join(x for x in (sm["how"], f"depth of the lab sample of this id in another release of the database ({w}: {a:g}-{b_:g} cm), "
                                                                 f"not of the stratigraphy layer ({lay[0]:g}-{lay[1]:g} cm)") if x)
                    sm["top"], sm["bottom"] = round(a / k, 6), round(b_ / k, 6)
                    n += 1
                continue
            if not sm.get("label") or sm["value"] is not None or sm["unit"] not in TO_CM or (sm["top"] is None) == (sm["bottom"] is None):
                continue
            k = TO_CM[sm["unit"]]
            known_top = sm["top"] is not None
            end = (sm["top"] if known_top else sm["bottom"]) * k
            got = [(a, b_, w, lab) for d in others for a, b_, w, lab in release_depths(base, d, overrides, llm_cache).get(norm_id(sm["label"]), ())
                   if abs((a if known_top else b_) - end) <= 1.0]
            got = [x for x in got if x[3]] or got                       # a lab table's interval of the sample wins over a stratigraphy layer's
            cands = {(a, b_): w for a, b_, w, _ in got}
            if len({(round(a), round(b_)) for a, b_ in cands}) != 1:
                continue
            (a, b_), w = next(iter(cands.items()))
            sm["how"] = "; ".join(x for x in (sm["how"], f"{'bottom' if known_top else 'top'} depth from another release of the database ({w}): this release gives "
                                                         f"only the {'top' if known_top else 'bottom'} ({end:g} cm)") if x)
            sm["top"], sm["bottom"] = round(a / k, 6), round(b_ / k, 6)
            n += 1
    return n


def _dec(s):
    return len(s.split(".")[1]) if "." in s else 0


def feature_site_ids(f):
    """(verification round 4, repository_308 / 465, 2026-10-24) the feature key, then every other site id its own rows give in a site-id column, in the order of
    RELEASE_ID_COLS (PlotSoilID, SiteID, SiteIDYear, ..., SiteIDFld): a later visit or a site named by its field id ('Slop-E1' for NOAT-SLOP-E1-2010)
    is found in another release by one of them."""
    found = {}
    rows = list(f["attr_rows"]) + [rr for iv in f["intervals"].values() for rr in iv["rows"]] + [rr for sm in f["samples"].values() for rr in sm["rows"]]
    for rr in rows:
        for k, v in (rr.get("extra") or {}).items():
            nk = L.norm_key(k)
            if nk in RELEASE_ID_COLS and (v or "").strip():
                found.setdefault(norm_id(v.strip()), RELEASE_ID_COLS.index(nk))
    return [f["key"]] + [k for k, _ in sorted(found.items(), key=lambda x: (x[1], x[0])) if k and k != f["key"]]


def site_row_id_groups(features):
    """(verification round 4, repository_308 / 465) {site id: [the other ids of the site-table rows of this release that name it, in RELEASE_ID_COLS order]}: a
    feature located through an alias ('SLOP-E1', SiteIDFld of tbl_Site_2024) also knows the SiteIDYear of its site row ('NOAT-SLOP-E1-2010')."""
    out = defaultdict(dict)
    for g in features:
        for ar in g["attr_rows"]:
            ks = [(RELEASE_ID_COLS.index(L.norm_key(k)), norm_id(v.strip())) for k, v in ar["extra"].items()
                  if L.norm_key(k) in RELEASE_ID_COLS and (v or "").strip()]
            for _, k in ks:
                for o, k2 in ks:
                    if k2 and k2 != k:
                        out[k].setdefault(k2, o)
    return {k: [k2 for k2, _ in sorted(d.items(), key=lambda x: (x[1], x[0]))] for k, d in out.items()}


def refine_coordinates(pkg, fam, feats, overrides, llm_cache, groups=None):
    """A release that rounds coordinates to 2 decimals (the 2024 / 2026 csv files; the 2023 csv export) gets the full-precision coordinates of the same site from
    another release of the database (the 2023 workbook gives 10 decimals) when they agree within one unit of the last decimal given. Returns the count.
    Audit R4 (2026-10-24): the site is looked up by the feature key, then by the other site ids of the feature's rows (feature_site_ids), one at a
    time; an id that names several places is harmless: the candidates must lie within one unit of the last decimal and agree within 1e-4 deg."""
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    others = [d for m in fam[1] for d in dirs if d.endswith(m) and d != pkg.dirname]
    n = 0
    for f in feats:
        la_s, lo_s = (f["lat_s"] or "").strip(), (f["lon_s"] or "").strip()
        if not (PLAIN.match(la_s) and PLAIN.match(lo_s)):
            continue
        d0 = min(_dec(la_s), _dec(lo_s))
        tol = 10.0 ** -d0 + 1e-9
        cands = []
        # one id at a time, the feature key first: the first id whose candidates agree wins (an id shared by several visits can give candidates
        # that disagree; then the next id is tried)
        ids_ = feature_site_ids(f)
        for k in (groups or {}).get(f["key"], []):                      # the ids of this release's own site rows that name the feature
            if k not in ids_:
                ids_.append(k)
        for k in ids_:
            cands = [c_ for d in others for c_ in release_coords(base, d, overrides, llm_cache).get(k, [])
                     if min(_dec(c_[0]), _dec(c_[1])) > d0 and abs(float(c_[0]) - float(la_s)) <= tol and abs(float(c_[1]) - float(lo_s)) <= tol]
            if cands and max(abs(float(a[0]) - float(b_[0])) + abs(float(a[1]) - float(b_[1])) for a in cands for b_ in cands) <= 1e-4:
                break
            cands = []
        if not cands:
            continue                                                       # none, or the other releases disagree among themselves
        best = max(cands, key=lambda c_: min(_dec(c_[0]), _dec(c_[1])))
        f["coord_refined"] = f"coordinates as given by this release: {la_s} {lo_s}; full precision from {best[2]} (same site id{'' if k == f['key'] else f' {k!r} (audit R4)'}, agrees within {tol:.0e} deg)"
        f["lat_s"], f["lon_s"] = best[0], best[1]
        n += 1
    return n


YEAR_RX = re.compile(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)")


def _year(s):
    m = YEAR_RX.search(s or "")
    return m.group(1) if m else None


def split_features_by_year(plan, feats):
    """(R5, batch 24, repository_448) A site table that gives one row per visit (SiteIDYear) with other coordinates per visit, joined to the samples
    by the site id alone, put every sample at the first visit's point ('first kept': Jago JG-DA2 2009 at -152.5, the 2018 layer sampled at -143.66).
    The samples and intervals of each year whose own year has a site row of that year become a feature of that visit, at that row's point
    (join per dated row). Rows of other years stay on the feature as before. Returns the new feature list."""
    out = []
    for f in feats:
        by_year = {}
        for ar in f["attr_rows"]:
            y = _year(ar.get("date_s"))
            if y and PLAIN.match((ar.get("lat_s") or "").strip()) and PLAIN.match((ar.get("lon_s") or "").strip()):
                by_year.setdefault(y, ar)
        if len({(ar["lat_s"], ar["lon_s"]) for ar in by_year.values()}) < 2:
            out.append(f)
            continue
        groups = defaultdict(lambda: ({}, {}))
        for sk, sm in f["samples"].items():
            y = _year(sm.get("date_s"))
            if y in by_year:
                groups[y][0][sk] = sm
        for ik, iv in f["intervals"].items():
            y = _year((iv["rows"] or [{}])[0].get("date_s"))
            if y in by_year:
                groups[y][1][ik] = iv
        for y, (smps, ivs) in sorted(groups.items()):
            ar = by_year[y]
            alias = next((v.strip() for v in ar["extra"].values() if v and norm_id(v) == f["key"] + y), None)      # SiteIDYear 'JG-DA2-2018'
            g = dict(f)
            g.update({"key": f"{f['key']}|{y}", "label": alias or f"{f['label']} ({y})", "samples": smps, "intervals": ivs, "coord_conflict": 0,
                      "attr_rows": [a for a in f["attr_rows"] if _year(a.get("date_s")) == y], "lat_s": ar["lat_s"], "lon_s": ar["lon_s"],
                      "coord_from": ar["locator"], "date_s": ar.get("date_s") or f.get("date_s"), "row_coords": set(), "tables": set(f["tables"]),
                      "year_note": f"site rows of '{f['label']}' give {len(by_year)} visits at other points: the samples of {y} are placed at the {y} row "
                                   f"(join per dated row, R5)"})
            g["date_iso"] = iso_date_any(g["date_s"], None) if g["date_s"] else f.get("date_iso")
            for sk in smps:
                f["samples"].pop(sk)
            for ik in ivs:
                f["intervals"].pop(ik)
            f["attr_rows"] = [a for a in f["attr_rows"] if _year(a.get("date_s")) != y]
            plan.features[g["key"]] = g
            out.append(g)
            plan.counts["features_split_per_visit_year_of_the_site_table"] += 1
        if f["samples"] or f["intervals"]:
            out.append(f)
    return out


def loose_id(s):
    """'T3-050-T' and 'T3_50t' -> 't 3 50 t': letters and numbers in order, case and leading zeros ignored."""
    return " ".join(str(int(t)) if t.isdigit() else t for t in re.findall(r"[a-z]+|\d+", (s or "").lower()))


def locate_by_loose_id(plan, feats):
    """(R5, batch 14, repository_440) Walker 2015 Airport site A2VM42Z20: the soil tables name relevés 'T3-050-T', the coordinates table TBL3.7 the
    same plots 'T3_50t'. A feature without coordinates takes the point of the one feature of the package with coordinates whose id is the same
    up to separators, case and leading zeros (and only when that id names one point)."""
    idx = defaultdict(set)
    for g in plan.features.values():
        if g["lat_s"] and g["lon_s"]:
            idx[loose_id(g["label"])].add((g["lat_s"], g["lon_s"], g["elev_s"] or "", g["coord_from"] or "", g.get("lon_conv"), g["label"]))
    n = 0
    for f in feats:
        if f["lat_s"] and f["lon_s"]:
            continue
        c_ = idx.get(loose_id(f["label"]), set())
        if len({(x[0], x[1]) for x in c_}) != 1 or len(loose_id(f["label"])) < 3:
            continue
        la, lo, el, frm, conv, lab = sorted(c_)[0]
        f["lat_s"], f["lon_s"], f["coord_from"], f["lon_conv"] = la, lo, frm, conv
        f["elev_s"] = f["elev_s"] or el or None
        f["alias_loose_note"] = f"located through the id '{lab}' of a table with coordinates (same id up to separators, case and leading zeros; R5)"
        n += 1
    plan.counts["features_located_through_a_loosely_equal_id_of_a_table_with_coordinates"] += n
    return n


EML_POINT_MAX_M = 1000.0      # an EML coverage box whose half diagonal is below this is a point (one site / core)


def eml_site_point(pkg, f):
    """(R5, batch 6/17, repository_393/347) Healy A2X921M1C and Eight Mile Lake A2F76683D: the tables give no coordinates, but the EML gives one point
    coverage per site / core ('Dry Creek exposure, Healy, Alaska', 'Core B, Eight Mile Lake watershed'). The coverage whose description (before the
    first comma) names the feature id or a site / core name of its rows, as whole words, and no other coverage does: (lat text, lon text, description)."""
    small = []
    for g in (pkg.eml or {}).get("geo_points", []) or []:
        bb = g.get("bbox")
        if not bb or not g.get("description"):
            continue
        if parse.haversine_m(bb["north"], bb["west"], bb["south"], bb["east"]) / 2 <= EML_POINT_MAX_M:
            small.append(g)
    if len(small) < 2:
        return None                                                     # one coverage is the package's own box (the bbox rule)
    names = {f["label"]}
    for rr in [rr for sm in f["samples"].values() for rr in sm["rows"]][:200] + f["attr_rows"][:50]:
        names |= {v.strip() for k, v in rr["extra"].items() if v and ID_COL_NAME.search(M.norm_text(k)) and len(v.strip()) <= 40}
    tok = lambda s: " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))
    hits = []
    for g in small:
        head = tok(g["description"].split(",")[0])
        if any(len(tok(nm)) >= 3 and re.search(rf"(^| ){re.escape(tok(nm))}( |$)", head) for nm in names):
            hits.append(g)
    pts = {((g["bbox"]["north"] + g["bbox"]["south"]) / 2, (g["bbox"]["west"] + g["bbox"]["east"]) / 2) for g in hits}
    if len(pts) != 1:
        return None
    la, lo = pts.pop()
    return repr(round(la, 6)), repr(round(lo, 6)), hits[0]["description"]


def family_coordinate_doubts(pkg, feats, overrides, llm_cache):
    """(R5, batch 18/8, repository_344/495) Jago archive A2XP6V496: 20 site rows sit at Utqiagvik (71.295 -156.714), others at 62.48 -144.73 or
    63.905 -151.909, all with landmark 'Jago'. A package of the same authors outside the database family is checked against the newest release of
    the family (Tbl_Site_2026 gives every Jago site at 69.75 -143.61): a point farther than the newer release's rounding plus ROW_SPREAD_MAX_M from
    every point that release gives for the same site id is a source coordinate that is wrong or unknown. authors' decision 2026-10-27: the feature moves to
    the newer release's point (same authors, the site names say Jago, Utqiagvik is an institutional default) with a radius of MOVED_RADIUS_M (two
    decimals = +-0.6 km, the sites spread along the valley), and stays flagged. Returns the count."""
    if release_family(pkg) or not KANEVSKIY.search(" ".join(c["surname"] for c in (pkg.eml or {}).get("creators", []))):
        return 0
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    newest = next((d for fam in RELEASE_FAMILIES.values() for d in dirs if d.endswith(fam[0])), None)
    if newest is None:
        return 0
    rc = release_coords(base, newest, overrides, llm_cache)
    n = 0
    for f in feats:
        la_s, lo_s = (f["lat_s"] or "").strip(), (f["lon_s"] or "").strip()
        if not (PLAIN.match(la_s) and PLAIN.match(lo_s)):
            continue
        ids_ = [k for k in [norm_id(f["label"])] + feature_site_ids(f) if len(k) >= 5]      # 'T3' (Walker transect) names sites everywhere
        cands = next((rc[k] for k in ids_ if rc.get(k)), [])
        if not cands:
            continue
        d_, best = min((parse.haversine_m(float(la_s), float(lo_s), float(c_[0]), float(c_[1])), c_) for c_ in cands)
        dec = min(_dec(best[0]), _dec(best[1]))
        tol = math.hypot(10.0 ** -dec * 111320.0, 10.0 ** -dec * 111320.0 * math.cos(math.radians(float(best[0]))))
        if d_ > tol + ROW_SPREAD_MAX_M:
            f["coord_doubt_note"] = (f"source coordinates wrong or unknown: {la_s} {lo_s} lies {d_ / 1000:.0f} km from {best[0]} {best[1]}, the point the same "
                                     f"authors' newer release gives for this site ({best[2]}); moved to that point, radius {max(tol, MOVED_RADIUS_M) / 1000:g} km "
                                     f"(two-decimal point, sites spread along the valley; PI decision 2026-10-27)")
            f["coord_doubt_radius"] = round(max(tol, MOVED_RADIUS_M), 1)
            f["lat_s"], f["lon_s"] = best[0], best[1]
            n += 1
    return n


def mid_depth_col(cols, specs):
    """(index, negative-below-surface) of a mid-depth column in metres that the rules left verbatim ('DepthMid-C14-m', 'DepthMidNeg_m', 'DepthMid-m')."""
    for c in cols:
        if specs[c["index"]]["role"] != "extra" or not re.search(r"depth ?mid|mid ?depth", M.norm_text(c["name"])):
            continue
        u = c.get("unit_hdr") or M.split_header_unit(c["name"])[1] or M.eml_unit_symbol(c.get("unit_eml"))
        if pos_unit(u) != "m":
            continue
        return c["index"], bool(re.search(r"neg", c["name"], re.I) or re.search(r"negative", c.get("definition") or "", re.I))
    return None, False


def infer_depth_units(tables):
    """Top / bottom depth columns without a unit (no EML entity, bare 'DepthTop', 'DepthBot') get 'cm' when a mid-depth column in metres of the same table
    equals (top + bottom) / 200 in >= 90 % of >= 3 rows; tables of the package with the same two column names then share that unit. Returns the evidence texts."""
    proven = {}
    for t in tables:
        if not t.specs:
            continue
        jt = next((j for j, s in t.specs.items() if s["role"] == "depth_top"), None)
        jb = next((j for j, s in t.specs.items() if s["role"] == "depth_bottom"), None)
        if jt is None or jb is None or pos_unit(t.specs[jt].get("unit")):
            continue
        jm, _neg = mid_depth_col(t.cols, t.specs)
        if jm is None:
            continue
        n = ok = 0
        for _, r in t.data_rows:
            a, b_, m = fnumber(cell(r, jt)), fnumber(cell(r, jb)), fnumber(cell(r, jm))
            if a is None or b_ is None or m is None:
                continue
            n += 1
            ok += abs(abs(m) - (a + b_) / 200.0) <= 0.011 + 0.01 * abs(m)
        if n >= 3 and ok >= 0.9 * n:
            proven[(L.norm_key(t.cols[jt]["name"]), L.norm_key(t.cols[jb]["name"]))] = (
                f"unit cm inferred: '{t.cols[jm]['name']}' (m) = (top + bottom) / 200 in {ok} of {n} rows of {t.label}")
    used = []
    for t in tables:
        if not t.specs:
            continue
        jt = next((j for j, s in t.specs.items() if s["role"] == "depth_top"), None)
        jb = next((j for j, s in t.specs.items() if s["role"] == "depth_bottom"), None)
        if jt is None or jb is None or pos_unit(t.specs[jt].get("unit")):
            continue
        ev = proven.get((L.norm_key(t.cols[jt]["name"]), L.norm_key(t.cols[jb]["name"])))
        if ev:
            for j in (jt, jb):
                t.specs[j] = {**t.specs[j], "unit": "cm", "unit_src": "inferred", "unit_evidence": ev}
            used.append(f"{t.label}: {ev}")
    return used


def feature_type_of(tbl_specs, tbl_cols):
    """sampling_feature_type from the header of the feature column: borehole / core -> core, exposure, pit / profile, plot / site -> grab_locality."""
    for j, s in tbl_specs.items():
        if s["role"] == "feature":
            h = tbl_cols[j]["name"].lower()
            if re.search(r"borehole|bore hole|core|boring|drill", h) and "exposure" in h:
                return "grab_locality"
            if re.search(r"borehole|bore hole|core|boring|drill", h):
                return "core"
            if "exposure" in h:
                return "exposure"
            if re.search(r"pit|profile|monolith", h):
                return "pit"
    return "grab_locality"


LON_WEST_RX = re.compile(r"(^|[\s(\[_,;/-])(w|west|western)([\s)\]_,;.]|\u00b0|$)|\u00b0\s?w\b|degrees?[ _]?west|deg[ _]?w\b", re.I)
LON_EAST_RX = re.compile(r"degrees?[ _]?east|(^|[\s(\[_,;/-])(e|east|eastern)([\s)\]_,;.]|\u00b0|$)|\u00b0\s?e\b", re.I)


def lon_convention(c, spec=None):
    """'W' when a longitude column says that its (positive) values are degrees west, 'E' when it says east, else None (header, units and EML definition are read).
    (2026-11-05) A hand-made override of the column (hpc/repos_colmap_overrides.json, key 'lon_convention': 'W' or 'E') wins: ADC A24B2X68B prints the
    west longitudes of its Holocene ice-wedge isotope table as positive numbers and says so nowhere."""
    if spec and spec.get("lon_convention") in ("W", "E"):
        return spec["lon_convention"]
    t = " ".join(str(x) for x in (c.get("name"), c.get("unit_hdr"), c.get("unit_sub"), c.get("unit_eml"), c.get("definition")) if x)
    if LON_WEST_RX.search(t) and not LON_EAST_RX.search(t):
        return "W"
    if LON_EAST_RX.search(t) and not LON_WEST_RX.search(t):
        return "E"
    return None


def bbox_has(bb, lat, lon, margin=1.0):
    if not bb or any(bb.get(k) is None for k in ("west", "east", "north", "south")) or bb["west"] > bb["east"]:
        return False
    return bb["west"] - margin <= lon <= bb["east"] + margin and bb["south"] - margin <= lat <= bb["north"] + margin


def fix_longitude(f, pkg):
    """(lat_s, lon_s, note): the longitude text brought into -180..180 when the table states the convention (a column labelled west that holds positive values,
    degrees east 0..360) or when the EML bounding box proves it (the point lies inside the box only with the other sign). The text as given stays in
    coords_as_given; the note says what was done. Anything else is left untouched."""
    lat_s, lon_s = f["lat_s"], f["lon_s"]
    t = (lon_s or "").strip().replace(",", ".")
    if not PLAIN.match(t):
        return lat_s, lon_s, None
    v = float(t)
    la = fnumber(lat_s) if PLAIN.match((lat_s or "").strip().replace(",", ".")) else None
    bb = (pkg.eml or {}).get("bbox")
    conv = f.get("lon_conv")
    new = why = None
    if conv == "W" and v > 0:
        new, why = -v, "the longitude column is labelled west and holds positive values: read as degrees west (negative)"
    elif v > 180 and la is not None and (conv == "E" or bbox_has(bb, la, v - 360)):
        new, why = v - 360, "longitude above 180 read as degrees east on a 0..360 scale (" + ("the column says east" if conv == "E" else "the EML bounding box contains the point only this way") + ")"
    elif v > 0 and conv is None and la is not None and bb and not bbox_has(bb, la, v) and bbox_has(bb, la, -v):
        new, why = -v, "positive longitude without a stated hemisphere, but the EML bounding box of the package lies in the western hemisphere and contains the point only with the sign reversed"
    if new is None:
        return lat_s, lon_s, None
    dec = len(t.split(".")[1]) if "." in t else 0
    return lat_s, f"{new:.{dec}f}", why


ROW_SPREAD_MAX_M = 1000.0      # rows of one feature whose own points lie within this of the feature point are one plot / transect site (convention)
MOVED_RADIUS_M = 5000.0        # (decision of the authors, 2026-10-27) radius of a site moved to the point of the authors' newer release (Jago: two decimals + valley spread)


R5_FEATURE_NOTES = ("point_note", "year_note", "alias_loose_note", "eml_point_note", "coord_doubt_note", "family_site_note", "study_area_note")   # (R5, SC) feature notes


def row_point_features(tables):
    """(R5, batch 18/4: Ludwig 2018 YKD, 'row GPS not used') {table key: {feature id: {points}}}: in a sample / layer table that has a feature column and
    coordinate columns, a feature id whose rows give two or more different points, every row of the id with a point, is split into one feature per
    point (process_table). Not done when another table of the package names the same id (its rows would no longer find the feature)."""
    ids_of, out = defaultdict(set), {}
    roles = {}
    for t in tables:
        if not t.specs or not t.layout:
            continue
        by = defaultdict(list)
        for j, s in t.specs.items():
            by[s["role"]].append(j)
        roles[t.key] = (by["feature"][0] if by["feature"] else None, by["lat"][0] if by["lat"] else None, by["lon"][0] if by["lon"] else None)
        jf = roles[t.key][0]
        if jf is not None:
            for _, r in t.data_rows:
                k = norm_id(cell(r, jf).strip())
                if k:
                    ids_of[k].add(t.key)
    for t in tables:
        jf, jla, jlo = roles.get(t.key, (None, None, None))
        if t.kind not in ("sample", "layer") or None in (jf, jla, jlo):
            continue
        pts, bare = defaultdict(set), set()
        for _, r in t.data_rows:
            k = norm_id(cell(r, jf).strip())
            la, lo = cell(r, jla).strip(), cell(r, jlo).strip()
            if not k:
                continue
            if PLAIN.match(la) and PLAIN.match(lo):
                pts[k].add((la, lo))
            else:
                bare.add(k)
        got = {k: v for k, v in pts.items() if len(v) >= 2 and k not in bare and ids_of[k] == {t.key}}
        if got:
            t.point_split = got
            out[t.key] = got
    # (R6 2026-10-29, per_source_714) PFThaw (A27M0427G): the id is a region name ('Alaska, USA') shared by several tables (Geomorph, Thermokarst,
    # AO_BGC, Speleo), every row with its own point: all rows sat at the first row's point (62 rows ~250 km away). When EVERY table that names the
    # id is a sample / layer table with coordinate columns, the id is split in all of them (each row with a point finds its own point's feature)
    allpts, ok_tab, tabs_of = defaultdict(set), {}, defaultdict(set)
    for t in tables:
        jf, jla, jlo = roles.get(t.key, (None, None, None))
        if jf is None:
            continue
        coord_tab = t.kind in ("sample", "layer") and jla is not None and jlo is not None
        for _, r in t.data_rows:
            k = norm_id(cell(r, jf).strip())
            if not k:
                continue
            tabs_of[k].add(t.key)
            if not coord_tab:
                ok_tab[(k, t.key)] = False
                continue
            la, lo = cell(r, jla).strip(), cell(r, jlo).strip()
            if PLAIN.match(la) and PLAIN.match(lo):
                allpts[k].add((la, lo))
            # a row of the id without a point keeps the plain id: its feature has no point of its own (the region name is no position) and is
            # placed by the package's fallbacks or reported unlocated, never at another row's point
    for k, v in allpts.items():
        if len(v) < 2 or len(tabs_of[k]) < 2 or any(ok_tab.get((k, tk)) is False for tk in tabs_of[k]):
            continue
        for t in tables:
            if t.key in tabs_of[k]:
                sp = dict(getattr(t, "point_split", None) or {})
                sp[k] = v
                t.point_split = sp
                out.setdefault(t.key, {})[k] = v
    return out


PLOT_COL_NAME = re.compile(r"vegetation|\bveg[ _]?type|plot[ _]?type|microsite|habitat", re.I)


def plot_columns(tables):
    """(R6 2026-10-29, repository_259 / per_source_701) Gunther 2024 South Baffin (A2PR7MW35): Metadata.csv gives one point per site AND vegetation
    type (polar desert / mesic tundra / wet meadow, up to ~170 m apart), Geochemistry_Data.csv names both; the features were keyed on 'Site name' alone,
    so every plot sat at the first row's (polar desert) point. A plot column (vegetation / plot type / microsite / habitat) of the feature table that
    makes every multi-point site id single-point, and that the sample tables carry too, becomes part of the feature id in every table that has it
    (process_table: '<site> <plot>'). Returns {table label: column name}."""
    roles = {}
    for t in tables:
        if t.specs and t.layout:
            by = defaultdict(list)
            for j, s in t.specs.items():
                by[s["role"]].append(j)
            roles[t.key] = (by["feature"][0] if by["feature"] else None, by["lat"][0] if by["lat"] else None, by["lon"][0] if by["lon"] else None)
    out = {}
    for ft in tables:
        jf, jla, jlo = roles.get(ft.key, (None, None, None))
        if ft.kind != "feature" or None in (jf, jla, jlo):
            continue
        pts = defaultdict(set)
        for _, r in ft.data_rows:
            k = norm_id(cell(r, jf).strip())
            if k and PLAIN.match(cell(r, jla).strip()) and PLAIN.match(cell(r, jlo).strip()):
                pts[k].add((cell(r, jla).strip(), cell(r, jlo).strip()))
        multi = {k for k, v in pts.items() if len(v) >= 2}
        if not multi:
            continue
        for c in ft.cols:
            j = c["index"]
            if j in (jf, jla, jlo) or not PLOT_COL_NAME.search(c["name"]) or ft.specs.get(j, {}).get("role") != "extra":
                continue
            by_plot, ok = defaultdict(set), True
            for _, r in ft.data_rows:
                k = norm_id(cell(r, jf).strip())
                if k in multi:
                    v = cell(r, j).strip()
                    if not v:
                        ok = False
                        break
                    by_plot[(k, v.lower())].add((cell(r, jla).strip(), cell(r, jlo).strip()))
            if not ok or any(len(v) != 1 for v in by_plot.values()):
                continue
            # a plot whose point lies far from the other plots of its site, which agree among themselves, is a source typo: noted, kept as given
            # (Gunther site 14 'mesic tundra' 68.81258 beside 63.81255 / 63.81182: 63.81 printed 68.81, Metadata.csv row 44)
            doubts = {}
            for k in multi:
                pl = {v: next(iter(p)) for (k2, v), p in by_plot.items() if k2 == k}
                for v, (la, lo) in pl.items():
                    rest = [(float(a), float(b)) for w, (a, b) in pl.items() if w != v]
                    if len(rest) < 2 or max(parse.haversine_m(*rest[0], *x) for x in rest) > ROW_SPREAD_MAX_M:
                        continue
                    d = min(parse.haversine_m(float(la), float(lo), *x) for x in rest)
                    if d > 10 * ROW_SPREAD_MAX_M:
                        doubts[norm_id(f"{k} {v}")] = (f"the source's point of this plot ({la} {lo}) lies {d / 1000:.0f} km from the other plots of site {k} "
                                                       f"({rest[0][0]:g} {rest[0][1]:g}), which agree within {ROW_SPREAD_MAX_M:g} m: a coordinate typo in "
                                                       f"the source, kept as given (R6 2026-10-29)")
            ft.plot_doubts = doubts
            name = L.norm_key(c["name"])
            users = [t for t in tables if t is not ft and t.kind in ("sample", "layer") and roles.get(t.key, (None,))[0] is not None
                     and any(L.norm_key(cc["name"]) == name for cc in t.cols)]
            if not users:
                continue
            # the sample tables may shorten the plot name ('mesic' for the site table's 'mesic tundra'): a value that is the site table's value or its
            # first word(s) is read as that value when only one site-table value fits
            fvals = {cell(r, j).strip() for _, r in ft.data_rows if cell(r, j).strip()}
            for t in [ft] + users:
                t.plot_col = next(cc["index"] for cc in t.cols if L.norm_key(cc["name"]) == name)
                pm = {}
                for _, r in t.data_rows:
                    v = cell(r, t.plot_col).strip()
                    if v and v.lower() not in pm:
                        fits = [fv for fv in fvals if fv.lower() == v.lower()] or [fv for fv in fvals if fv.lower().startswith(v.lower() + " ")]
                        pm[v.lower()] = fits[0] if len(fits) == 1 else v
                t.plot_map = pm
                out[t.label] = c["name"]
            break
    return out


def widen_to_rows(f, lat, lon, unc, acc, basis):
    """(unc, acc, basis): audit R4 (repository_493, Ludwig 2018 YKD: 31 rows of site 1 spread ~70 x 70 m, stored at the first row's point with a 10 m
    radius), 2026-10-24. When the rows of a feature give other points than the one used, all within ROW_SPREAD_MAX_M, the radius grows to cover the
    farthest row point (position kept; the rows keep their own points in the occurrences). Farther spreads stay a qc issue (different places)."""
    pts = []
    for la_s, lo_s in f.get("row_coords") or ():
        try:
            pts.append((float(la_s), float(lo_s)))
        except ValueError:
            continue
    if not pts:
        return unc, acc, basis
    d = max(parse.haversine_m(lat, lon, a, b_) for a, b_ in pts)
    if d > ROW_SPREAD_MAX_M:
        return unc, acc, basis
    new = round(d + (unc or 0), 1)
    if new <= (unc or 0):
        return unc, acc, basis
    f["rows_widen_note"] = (f"{len(pts)} other point(s) given by the feature's own rows, up to {d:.0f} m from the point used: radius widened from "
                            f"{unc or 0:g} m to {new:g} m to cover them (audit R4)")
    return new, acc, "inferred_from_conflicting_sources"                    # the schema's code for a radius set by disagreeing positions


def locate_feature(pkg, f):
    """(lat, lon, unc_m, class, basis, crs, note, fallback) or None."""
    if f["lat_s"] and f["lon_s"]:
        lat_s, lon_s, fix = fix_longitude(f, pkg)
        loc = location_from_coords(lat_s, lon_s)
        if loc:
            lat, lon, unc, acc, basis, crs = loc
            f["lon_fix"] = fix
            trunc = next((why for k, why in TRUNCATED_COORDS.items() if pkg.dirname.endswith(k)), None)
            if trunc and not f.get("coord_refined"):
                # (R3-05e) truncated, not rounded, and no full-precision value in another release: the true point lies up to one whole last unit away
                d0 = min(len(t_.split(".")[1]) if "." in t_ else 0 for t_ in (lat_s.strip(), lon_s.strip()))
                u_ = round(math.hypot(10.0 ** -d0 * 111320.0, 10.0 ** -d0 * 111320.0 * math.cos(math.radians(lat))), 1)
                if u_ > (unc or 0):
                    unc, acc, basis = u_, "rounded_coordinates", "inferred_from_decimal_precision"
                    f["trunc_note"] = f"{trunc}: radius = one whole unit of the last decimal in latitude and longitude ({u_:.0f} m), not half"
            unc, acc, basis = widen_to_rows(f, lat, lon, unc, acc, basis)
            if f.get("coord_doubt_radius"):                                 # (R5) moved to the point of the authors' newer release
                unc, acc, basis = f["coord_doubt_radius"], "rounded_coordinates", "inferred_from_conflicting_sources"
            bb = (pkg.eml or {}).get("bbox")
            f["outside_bbox"] = bool(bb) and bb["west"] <= bb["east"] and not bbox_has(bb, lat, lon, margin=2.0)
            return (lat, lon, unc, acc, basis, f"{crs} (coordinate columns of the package; datum not stated)" + (f"; LONGITUDE: {fix}" if fix else ""),
                    ("longitude: " + fix) if fix else None, False)
    bp = pkg.bbox_point()
    if bp:
        lat, lon, rad = bp
        return (lat, lon, round(rad, 1), "place_name_only", "class_default_convention", None,
                f"no coordinates in any table of the package: placed at the centre of the package's bounding box, radius = half its diagonal ({rad / 1000:.1f} km; convention: only boxes up to "
                f"{MAX_BBOX_RADIUS_M / 1000:.0f} km are used)", True)
    return None


LINK_SPREAD_M = 1000.0         # (SC) candidate points of one site id must agree within this
STUDY_AREA_RADIUS_M = 25000.0  # (SC, convention) radius of a study-area placement when no located site of the area gives a spread


def locate_unlocated_in_family(pkg, fam, feats, plan):
    """(source-complete review, 2026-10-27, repository_003/004) A feature of a release of the Alaska soils database whose own id is in no site table of the package (ATQ1:
    the rows name SiteIDYear 'ATQ1-2019'; UWNU3-2b, WACR-E1: in Tbl_Site_2026 only; AUTC-3/6/7/9: in tbl_Site_2024 only; 'HCCW 6' = SiteIDFld)
    takes the point of the first of its site ids (feature_site_ids) that a site table of this or another release of the database gives, when that
    table's points for the id agree within LINK_SPREAD_M. Returns the count."""
    if not fam:
        return 0
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    rels = [pkg.dirname] + [d for m in fam[1] for d in dirs if d.endswith(m) and d != pkg.dirname]
    n = 0
    for f in feats:
        if f["lat_s"] and f["lon_s"]:
            continue
        ids_ = feature_site_ids(f)
        tries = [(k, True) for k in ids_] + [(k, False) for k in ids_]     # this package's tables first, then the site tables of the family
        for k, local in tries:
            if local:
                cands = [(g["lat_s"], g["lon_s"], g["coord_from"] or g["label"]) for g in [plan.features.get(k)] if g is not None and g is not f and g["lat_s"] and g["lon_s"]]
                cands += [(c_[0], c_[1], c_[3]) for c_ in plan.alias_index.get(k, [])]
            else:
                cands = [c_ for d in rels for c_ in release_coords(base, d, plan.overrides, plan.llm_cache).get(k, [])]
            cands = [c_ for c_ in cands if PLAIN.match((c_[0] or "").strip()) and PLAIN.match((c_[1] or "").strip())]
            if not cands:
                continue
            pts = [(float(a), float(b_)) for a, b_, _ in cands]
            if max(parse.haversine_m(pts[0][0], pts[0][1], a, b_) for a, b_ in pts) > LINK_SPREAD_M:
                plan.counts["unlocated_features_whose_site_id_names_points_more_than_1_km_apart"] += 1
                break
            best = max(cands, key=lambda c_: min(_dec(c_[0].strip()), _dec(c_[1].strip())))
            f["lat_s"], f["lon_s"], f["coord_from"] = best[0].strip(), best[1].strip(), best[2]
            f["family_site_note"] = (f"no site row of its own id: located through the site id {k!r} of its rows in {best[2]} "
                                     f"({'this package' if local else 'a site table of the Alaska soils database'}; SC 2026-10-27)")
            n += 1
            break
    plan.counts["features_located_through_a_site_id_of_their_rows_in_the_family_site_tables"] += n
    return n


def study_areas(pkg, fam, plan):
    """ (source-complete review, 2026-10-27) {normalised study area: (lat, lon, name, where)} from the Tbl_Study_Areas tables of this release (else the other releases)."""
    if getattr(plan, "_study_areas", None) is not None:
        return plan._study_areas
    out = {}
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    rels = [pkg.dirname] + ([d for m in fam[1] for d in dirs if d.endswith(m) and d != pkg.dirname] if fam else [])
    for d in rels:
        for t in (plan.tables if d == pkg.dirname else release_tables(base, d, plan.overrides, plan.llm_cache)):
            if not re.search(r"study_?areas?", t.fname, re.I) or not t.cols:
                continue
            ja = next((c["index"] for c in t.cols if L.norm_key(c["name"]) == "studyarea"), None)
            jla = next((c["index"] for c in t.cols if L.norm_key(c["name"]) in ("latwgs84", "latitude", "lat")), None)
            jlo = next((c["index"] for c in t.cols if L.norm_key(c["name"]) in ("lonwgs84", "longitude", "lon")), None)
            if None in (ja, jla, jlo):
                continue
            for i, r in t.data_rows:
                k, la, lo = norm_id(cell(r, ja).strip()), cell(r, jla).strip(), cell(r, jlo).strip()
                if k and PLAIN.match(la) and PLAIN.match(lo) and k not in out:
                    out[k] = (float(la), float(lo), cell(r, ja).strip(), f"{d} {t.label} row {i + 1}")
        if out:
            break
    plan._study_areas = out
    return out


def row_study_area(f):
    """The one StudyArea text of the feature's rows, or None."""
    vals = {v.strip() for sm in f["samples"].values() for rr in sm["rows"] for k, v in rr["extra"].items() if L.norm_key(k) == "studyarea" and (v or "").strip()}
    vals |= {v.strip() for iv in f["intervals"].values() for rr in iv["rows"] for k, v in rr["extra"].items() if L.norm_key(k) == "studyarea" and (v or "").strip()}
    return vals.pop() if len(vals) == 1 else None


def family_sample_index(rn, pkg, fam):
    """ (source-complete review, 2026-10-27) {normalised sample label: [(sample id, sf id)]} of the samples that the OTHER releases of the database loaded into the database."""
    base = pkg.dir.parent
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir())
    others = [d for m in fam[1] for d in dirs if d.endswith(m) and d != pkg.dirname]
    idx = defaultdict(list)
    if not others or rn is None:
        return idx
    for ident, sid_, sf_ in rn.con.execute(
            "SELECT a.identifier, s.sample_id, s.sf_id FROM alternate_identifier a JOIN sample s ON s.sample_id = a.entity_id WHERE a.entity_kind='sample' "
            f"AND a.scheme='adc_sample_label' AND a.issuer IN ({','.join('?' * len(others))})", others):
        if (sid_, sf_) not in idx[norm_id(ident)]:
            idx[norm_id(ident)].append((sid_, sf_))
    return idx


def rescue_unlocated(rn, pkg, fam, plan, f, sample_idx, C):
    """(source-complete review, 2026-10-27, repository_003/004) A feature of a release of the Alaska soils database that no site table locates: (1) its samples whose id is
    a sample of another release already in the database (same id, and the same depth when both give one) are that sample; the feature becomes the
    sampling feature of those samples (one feature: all its samples go there; several: one part per feature, the rest goes on); (2) what is left is
    placed at the point of its study area (Tbl_Study_Areas) with a radius covering the located sites of that area (else STUDY_AREA_RADIUS_M), flagged.
    Returns the list of features to load (possibly empty)."""
    out = []
    TO = {"m": 100.0, "cm": 1.0, "mm": 0.1}
    all_s = dict(f["samples"])
    groups = defaultdict(dict)
    for sk, sm in f["samples"].items():
        lab = sm.get("label") or ""
        cands = sample_idx.get(norm_id(lab), []) or (sample_idx.get(norm_id(lab[3:]), []) if lab.startswith("YK-") else [])
        ok = []
        for osid, osf in cands:
            pos = rn.con.execute("SELECT top, bottom, unit FROM position WHERE sample_id=? AND axis='depth_below_surface' ORDER BY position_id", (osid,)).fetchone()
            if pos and sm["unit"] in TO and pos[2] in TO and any(a_ is not None and b_ is not None and abs(a_ * TO[sm["unit"]] - b_ * TO[pos[2]]) > 1.0
                                                               for a_, b_ in ((sm["top"], pos[0]), (sm["bottom"], pos[1]))):
                continue
            ok.append((osid, osf))
        if len(ok) == 1:
            groups[ok[0][1]][sk] = ok[0][0]
    rest = {sk: sm for sk, sm in f["samples"].items() if not any(sk in g for g in groups.values())}
    if len(groups) == 1 and rest:
        groups[next(iter(groups))].update({sk: None for sk in rest})      # one feature of another release: the samples without a twin go there too
        rest = {}
    for k_, (sf_, part) in enumerate(sorted(groups.items())):
        row = rn.con.execute("SELECT lat, lon, location_uncertainty_m, location_accuracy_code, uncertainty_basis FROM sampling_feature WHERE sf_id=?", (sf_,)).fetchone()
        if row is None:
            continue
        g = f if (k_ == 0 and not rest) else dict(f, intervals={}, attr_rows=[])
        g.update({"key": f["key"] if (k_ == 0 and not rest) else f"{f['key']}|sf:{sf_}", "samples": {sk: all_s[sk] for sk in part},
                  "db_link": {"sf_id": sf_, "merge_keys": {sk: t for sk, t in part.items() if t}}, "coord_conflict": 0})
        g["loc_override"] = (row[0], row[1], row[2], row[3], row[4], None, f"no site row in any release of the database: the feature of its samples' twins in another "
                             f"release ({sf_}) (SC 2026-10-27)", False)
        g["family_site_note"] = f"located through its samples: the same sample ids are samples of another release of the database on {sf_} (SC 2026-10-27)"
        plan.features[g["key"]] = g
        out.append(g)
        C.counts["unlocated_features_linked_to_another_release_by_sample_id"] += 1
        C.counts["samples_linked_to_another_release_by_sample_id"] += sum(1 for t in part.values() if t)
    if not rest:
        return out
    h = dict(f, samples=rest) if out else f
    if out and f in out:
        h = dict(h, intervals={}, attr_rows=[])
    sa = row_study_area(h)
    areas = study_areas(pkg, fam, plan)
    pt = areas.get(norm_id(sa)) if sa else None
    if pt is None:
        C.counts["unlocated_features_without_a_study_area_point_not_loaded"] += 1
        return out
    if not hasattr(plan, "_area_rad"):
        plan._area_rad = {}
    if sa not in plan._area_rad:
        locs = [locate_feature(pkg, g) for g in list(plan.features.values()) if g["lat_s"] and g["lon_s"] and (g["samples"] or g["intervals"])
                and not g.get("loc_override") and row_study_area(g) == sa]
        locs = [x for x in locs if x and not x[7]]
        plan._area_rad[sa] = (max([parse.haversine_m(pt[0], pt[1], x[0], x[1]) + (x[2] or 0.0) for x in locs], default=0.0), len(locs))
    rad, n_same = plan._area_rad[sa]
    rad, how = (round(max(rad, 1000.0), 1), f"covers the {n_same} located sites of this study area") if n_same else (STUDY_AREA_RADIUS_M, "convention (no located site of the area)")
    note = (f"no site row in any release of the database and no sample id of another release: placed at the point of its study area {sa!r} "
            f"({pt[3]}), radius {rad / 1000:.1f} km ({how}); SC 2026-10-27")
    h["loc_override"] = (pt[0], pt[1], rad, "place_name_only", "class_default_convention", None, note, True)
    h["study_area_note"] = note
    if out:
        h["key"] = f"{f['key']}|area"
        plan.features[h["key"]] = h
    C.counts["unlocated_features_placed_at_their_study_area"] += 1
    C.counts["samples_placed_at_their_study_area"] += len(rest)
    return out + [h]


def link_intervals(f):
    """sample.interval_id only when the sample lies inside exactly ONE interval of its feature (same unit); returns {sample key: interval key}."""
    ivs = [(k, v) for k, v in f["intervals"].items() if v["top"] is not None and v["bottom"] is not None and v["unit"]]
    out = {}
    for sk, sm in f["samples"].items():
        if sm["top"] is None or sm["bottom"] is None or not sm["unit"]:
            continue
        st, sb = sm["top"] * TO_CM.get(sm["unit"], 1), sm["bottom"] * TO_CM.get(sm["unit"], 1)
        c = [k for k, v in ivs if v["top"] * TO_CM.get(v["unit"], 1) <= st + 1e-9 and v["bottom"] * TO_CM.get(v["unit"], 1) >= sb - 1e-9]
        if len(c) == 1:
            out[sk] = c[0]
    return out


def strat_material(cells):
    """(R3-05a) (material, ice fields, rule, material as given) of one row of a stratigraphy table from its own texture, horizon, peat and
    cryostratigraphy cells ({normalised header: (header, text)}), or None when the row has none of them. 'MINERAL' = the layer's texture
    columns say mineral or organic-mineral (the generic material rules then apply, but no organic hint from other text)."""
    vals = {k: (cells.get(k, ("", ""))[1] or "").strip() for k in STRAT_COLS}
    if not any(vals.values()):
        return None
    first = lambda ks: next((vals[k] for k in ks if vals[k] and vals[k].lower() not in ("nd", "need", "na", "missing")), "")
    texts = {vals[k].lower() for k in STRAT_TEXT_COLS if vals[k]}
    text, agg1, agg2 = first(STRAT_TEXT_COLS), first(STRAT_AGG1_COLS).upper(), first(STRAT_AGG2_COLS).upper()
    cryo, spcl = first(STRAT_CRYO_COLS).upper(), vals["hrznspcl"].lower()
    given = "; ".join(f"{h}={v}" for k, (h, v) in cells.items() if k in STRAT_COLS and (v or "").strip())[:300]
    massive = cryo in MASSIVE_ICE or spcl == "icewdg" or spcl.startswith("caveice")
    ice_why = ([f"texture {sorted(texts & ICE_TEXT)[0]!r}"] if texts & ICE_TEXT else []) + \
              ([f"texture class {agg1!r} (ice)"] if agg1 in ("I", "WF") else []) + \
              ([f"texture class 2 {agg2!r} (ice)"] if agg2 == "I" else []) + \
              ([f"massive-ice unit ({cryo or spcl}) with an ice-dominated texture class {agg1!r}"] if massive and agg1.startswith("I") else [])
    if ice_why:
        if cryo == "SW":
            return "MAT_WATER_REF", None, f"the row's own columns: ice ({', '.join(ice_why)}) of frozen surface water (CryostratFnl SW): not ground ice", given
        ice = {}
        if spcl.startswith("caveice"):
            code = "MC"
        elif spcl == "icewdg" or "wedge" in text.lower():
            code = cryo if cryo in ("MWE", "MWS") else "WEDGE"
        else:
            code = cryo if cryo in MASSIVE_ICE else None
        if code:
            if code == "WEDGE":
                form, gen, tim, meaning = "FORM_WEDGE", "GEN_WEDGE", None, "ice wedge"
            else:
                form, gen, tim, meaning = MASSIVE_ICE[code]
            ev = "; ".join(x for x in (f"CryostratFnl {cryo!r}" if cryo else "", f"HrznSpcl {spcl!r}" if spcl else "",
                                       f"texture {text!r}" if "wedge" in text.lower() else "") if x)
            ice = {"ice_form_code": form, "ice_genesis_code": gen, "ice_genesis_basis": "stated_by_source" if gen else None,
                   "ice_genesis_note": f"source code {ev} = {meaning} (REF_Soil_Cryostratigraphic_Unit / HrznSpcl)" if gen else None,
                   "ice_timing_code": tim, "ice_type_as_given": f"{ev} ({meaning})"[:300]}
        return ("MAT_ICE", ice, "the row's own texture / cryostratigraphy columns name pure ice: " + ", ".join(ice_why)
                + (f"; ice form from {ice['ice_type_as_given']}" if ice else "; ice form not stated"), given)
    if agg1 or agg2:                                                       # the source's own texture classes decide
        if agg2 == "O" or agg1 in ORG_AGG1:
            return "MAT_ORG", None, f"the row's own columns: organic texture class ({'TextAgg2 O' if agg2 == 'O' else 'TextAgg1 ' + agg1})", given
        return "MINERAL", None, f"the row's own columns: mineral or organic-mineral texture class ({agg1 or '-'} / {agg2 or '-'})", given
    tok = re.split(r"\s*(?:\+|/|,|\bw/)\s*|\s+", text.lower())[0] if text else ""
    hz = first(STRAT_HRZN_COLS).split("/")[0].strip()
    peat = first(STRAT_PEAT_COLS)
    why = ([f"texture {text!r}"] if tok in ORG_TEXT or text.strip().lower() in ORG_WORD else []) + \
          ([f"organic horizon {hz!r}"] if re.match(r"^O([iea]|[a-z]*\d*$)", hz, re.I) else []) + \
          ([f"peat type {peat!r}"] if peat and peat.lower() not in NO_PEAT_TYPE else [])
    if why:
        return "MAT_ORG", None, "the row's own columns: " + ", ".join(why), given
    return ("MINERAL", None, f"the row's own columns: mineral texture {text!r}", given) if text else None


# (R3-05a) ice form / genesis named by the sample type of an ice sample ('wdg-ice-Hol', 'cavwdg-ice', 'glac-ice-Pleis', 'seg-ice-Pleis', 'png-ice'):
# first match wins; the rules follow hpc/pangaea_adapter.ICE_RULES (segregated ice -> ice lens, authors' decision 2026-10-06/13)
ICE_TYPE_RULES = [(r"cav", "FORM_MASSIVE_IRREG", "GEN_TKCAVE"), (r"wdg|wedge", "FORM_WEDGE", "GEN_WEDGE"), (r"glac", "FORM_MASSIVE", "GEN_BUR_GLAC"),
                  (r"png|pingo", "FORM_MASSIVE_IRREG", "GEN_PINGO"), (r"seg", "FORM_LENS", "GEN_SEG"), (r"mass", "FORM_MASSIVE", None)]


def ice_of_type(stype):
    """Ice fields of an ice sample from its sample type text, or {} (a '?' in the text keeps the form but states no genesis)."""
    t = (stype or "").strip()
    for rx, form, gen in ICE_TYPE_RULES:
        if re.search(rx, t, re.I):
            gen = None if "?" in t else gen
            return {"ice_form_code": form, "ice_genesis_code": gen, "ice_genesis_basis": "stated_by_source" if gen else None,
                    "ice_genesis_note": f"sample type as given: {t!r}" if gen else None, "ice_type_as_given": t[:300]}
    return {}


def _strat_layer_index(plan):
    """(verification round 6, 2026-10-29) {site id: [(top cm, bottom cm, strat material tuple, layer label)]} of the stratigraphy-table rows (tables with IceVisPct, as
    _layer_index) whose own columns give a material, under every site id of the row (SiteID, SiteIDYear ... and the feature column)."""
    if getattr(plan, "_strat_idx", None) is None:
        idx = defaultdict(list)
        for t in getattr(plan, "tables", []):
            if not t.specs or not t.layout:
                continue
            role = {s["role"]: j for j, s in sorted(t.specs.items(), reverse=True)}
            jt, jb = role.get("depth_top"), role.get("depth_bottom")
            unit = (t.specs.get(jt) or {}).get("unit") if jt is not None else None
            if jt is None or jb is None or pos_unit(unit) not in TO_CM or not any(ICE_VIS_COL.match(L.norm_key(c["name"])) for c in t.cols):
                continue
            k_cm = TO_CM[pos_unit(unit)]
            strat_js = {L.norm_key(c["name"]): c["index"] for c in t.cols if L.norm_key(c["name"]) in STRAT_COLS}
            id_js = [c["index"] for c in t.cols if L.norm_key(c["name"]) in RELEASE_ID_COLS] + [j for j in (role.get("feature"),) if j is not None]
            lab_j = role.get("sample")
            for _, r in t.data_rows:
                top, bot = fnumber(cell(r, jt)), fnumber(cell(r, jb))
                st = strat_material({k: (t.cols[j]["name"], cell(r, j).strip()) for k, j in strat_js.items()}) if strat_js else None
                if top is None or bot is None or bot <= top or not st:
                    continue
                rec = (top * k_cm, bot * k_cm, st, (cell(r, lab_j).strip() if lab_j is not None else "") or f"{t.label} {top:g}-{bot:g}")
                for k in {norm_id(cell(r, j).strip()) for j in id_js if cell(r, j).strip()}:
                    idx[k].append(rec)
        plan._strat_idx = idx
    return plan._strat_idx


def strat_of_sample(plan, sm, f=None):
    """(R3-05a) the stratigraphy material of a sample: its own row's, else that of the stratigraphy layers that name it (SiteLayerID, or
    SampleIDPhys / SampleIDChem / SampleIDO18 of a layer measured on it) when they all agree.
    (R6 2026-10-29, repository_414) else, for a lab sample of feature f whose depth lies inside stratigraphy layers of its own site that all code
    it peat / organic (WTCR-U2-2011-010 5-10 cm in layer WTCR-U2-015-2011 0-15 cm 'PT', Oi): that organic material (only MAT_ORG is taken this way)."""
    if sm.get("strat"):
        return sm["strat"]
    if plan is None:
        return None
    got = plan.strat_by_id.get(norm_id(sm["label"]), []) if sm.get("label") else []
    if len({g[0] for g in got}) == 1:
        g = got[0]
        return (g[0], g[1], g[2] + f" (layer {g[4]} of the stratigraphy table names this sample)", g[3])
    if got or f is None or sm.get("unit") not in TO_CM:
        return None
    k_ = TO_CM[sm["unit"]]
    t_, b_ = (sm.get("top"), sm.get("bottom")) if sm.get("top") is not None and sm.get("bottom") is not None else (sm.get("value"), sm.get("value"))
    if t_ is None or b_ is None:
        return None
    t_, b_ = t_ * k_, b_ * k_
    keys = {str(f["key"]).split("|")[0].split("@")[0], norm_id(f["label"])} | \
        {norm_id(v) for rr in sm["rows"] for k, v in rr["extra"].items() if L.norm_key(k) in RELEASE_ID_COLS and v}
    idx = _strat_layer_index(plan)
    me = sm.get("label") or ""
    lays = {x[:2] + (x[3],): x for k in keys for x in idx.get(k, []) if x[0] - 0.5 <= t_ and b_ <= x[1] + 0.5 and x[3] != me}
    if not lays or {x[2][0] for x in lays.values()} != {"MAT_ORG"}:
        return None
    x = sorted(lays.values(), key=lambda y: y[1] - y[0])[0]
    return ("MAT_ORG", None, x[2][2] + f" (the sample's depth {t_:g}-{b_:g} cm lies inside layer {x[3]} {x[0]:g}-{x[1]:g} cm of its site's "
                                       f"stratigraphy table; R6 2026-10-29)", x[2][3])


def _pct_values(sm, var):
    """(verification round 6, 2026-10-29) numeric values of variable var on the sample whose unit is a percent (not a fraction)."""
    out = []
    for m in sm["meas"]:
        if m["var"] == var and re.search(r"%|percent|pct", m.get("unit") or m.get("header") or "", re.I) and not re.search(r"fraction", m.get("unit") or "", re.I):
            v = fnumber(m["raw"])
            if v is not None:
                out.append(v)
    return out


def organic_by_carbon(sm, pkg=None):
    """(R6 2026-10-29, repository_259 / per_source_701 / repository_321) rule text when the sample's own carbon makes it organic soil material
    (>= OC_ORG_PCT organic C), else None: measured TOC first; else organic matter or LOI (550) >= 30 %; else total carbon when no carbonate, inorganic
    carbon or TOC is reported, in every ADC package (Gunther 2024 '% C' 42 on a wet-meadow layer; decision of the authors, 2026-10-29). The same reading as
    corrections.material_oc, applied at load."""
    toc = _pct_values(sm, "total_organic_carbon")
    if toc:
        return f"measured organic carbon {max(toc):g} % >= {OC_ORG_PCT:g} %: organic soil material ({material_cut.CUT_REF})" if max(toc) >= OC_ORG_PCT else None
    om = _pct_values(sm, "organic_matter_content") + [v for m in sm["meas"] if m["var"] == "loss_on_ignition" and "950" not in (m.get("header") or "")
                                                      for v in _pct_values({"meas": [m]}, "loss_on_ignition")]
    if om and max(om) >= material_cut.ORG_OM_PCT:
        return (f"organic matter / loss on ignition {max(om):g} % >= {material_cut.ORG_OM_PCT:g} %, the equivalent of {OC_ORG_PCT:g} % "
                f"organic C: organic soil material ({material_cut.CUT_REF})")
    varset = {m["var"] for m in sm["meas"]}
    tc = _pct_values(sm, "total_carbon")
    if tc and max(tc) >= OC_ORG_PCT and not varset & {"total_inorganic_carbon", "calcium_carbonate"}:
        return (f"total carbon {max(tc):g} % >= {OC_ORG_PCT:g} % with no carbonate or inorganic carbon reported (carbonate holds at most 12 % C): "
                f"organic soil material")
    return None


def low_density_organic(pkg, sm):
    """(R6 2026-10-29, repository_414) rule text when an Alaska soils sample (Jorgenson / Kanevskiy packages) has a dry density below 0.1 g/cm3 and is not
    ice-rich (no ice content >= 50 %), else None."""
    if not (release_family(pkg) or KANEVSKIY.search(" ".join(pkg.ctxd.get(k, "") or "" for k in ("title", "abstract")))):
        return None
    dbd = [fnumber(m["raw"]) for m in sm["meas"] if m["var"] == "dry_bulk_density" and fnumber(m["raw"]) is not None]
    if not dbd or not (0 < min(dbd) < LOW_DENSITY_ORG):
        return None
    ice = [fnumber(m["raw"]) for m in sm["meas"] if m["var"] in ("ice_content_volumetric", "visible_ice_content", "excess_ice_content")
           and fnumber(m["raw"]) is not None]
    if ice and max(ice) >= ICE_RICH_PCT:
        return None
    return f"dry density {min(dbd):g} g/cm3 < {LOW_DENSITY_ORG:g} on a sample that is not ice-rich: moss / peat (organic) material"


def dated_remains(sm):
    """(R6 2026-10-29, repository_329 / repository_285) (rule, text) when the sample is a dated object (only dating variables) whose material / type /
    description cell names macro-remains ('dead roots', 'multiple charcoal', 'multiple bryophyte'), else None."""
    varset = {m["var"] for m in sm["meas"]}
    if not varset or not varset <= DATING_VARS or not varset & {"radiocarbon_age", "calibrated_age", "f14c"}:
        return None
    for r in sm["rows"]:
        for k, v in r["extra"].items():
            v = (v or "").strip()
            if v and DATED_TEXT_COL.search(k) and DATED_REMAINS.search(v) and not DATED_BULK.search(v):
                return f"dated object named by '{k}' = {v[:60]!r}: macro-remains (roots, wood, charcoal, plant parts), not bulk sediment", f"{k}={v}"[:200]
    return None


def sample_material(pkg, sm, f, unfrozen_why=None, strat=None):
    """(material_type_code, rule text, material_as_given). unfrozen_why: the source says the sample is unfrozen or the site has no permafrost.
    strat: the stratigraphy material of the sample (strat_of_sample, R3-05a)."""
    varset = {m["var"] for m in sm["meas"]}
    text = " ".join(filter(None, [sm.get("label") or "", " ".join(str(v) for v in (sm.get("sample_type") or [])), f["label"],
                                  sm.get("row_horizon") or ""]))           # (R5, batch 14: the row's own horizon 'Oe', read as an interval label)
    ctxt = pkg.ctxd["title"] + " " + pkg.ctxd["keywords"]
    stype = ""
    for r in sm["rows"][:1]:
        text += " " + " ".join(v for k, v in r["extra"].items() if re.search(r"type|material|soil|horizon|unit|texture", k, re.I))
        stype = " ".join(v for k, v in r["extra"].items() if re.search(r"sample ?type|^type$", k, re.I))
    text = re.sub(r"\borganic\s+carbon\b", " ", text, flags=re.I)        # (source-complete review, 2026-10-27, repository_008) 14C Type 'Sediment Organic carbon' = the dated fraction
    fam = {M.load_vocab().get(v, {}).get("family") for v in varset if v in M.load_vocab()}
    ovm = next(((getattr(r.get("tbl"), "ov", None) or {}).get("sample_material") for r in sm["rows"][:1]), None)
    if ovm:     # (2026-11-05) a person's decision for the whole table (hpc/repos_colmap_overrides.json 'sample_material': {code, why, as_given})
        return ovm["code"], f"set by hand: {ovm['why']}", ovm.get("as_given")
    if fam and fam <= {"gases"}:
        return "MAT_GAS_PORE", "only gas variables are measured on this sample (family of the variables)", None
    if fam and fam <= {"water_chemistry_isotopes"} and REF_WATER.search(stype):
        return "MAT_WATER_REF", f"water-chemistry variables only and the sample type says reference water ({stype.strip()[:40]!r})", stype.strip()[:200] or None
    if fam and fam <= {"water_chemistry_isotopes"} and ICE_SAMPLE.search(stype):
        return "MAT_ICE", f"water-chemistry variables only and the sample type names ground ice ({stype.strip()[:40]!r})", stype.strip()[:200] or None
    if fam and fam <= {"water_chemistry_isotopes"} and strat and strat[0] == "MAT_ICE":
        return "MAT_ICE", f"water-chemistry variables only, on a sample of an ice layer: {strat[2]}", strat[3]
    if fam and fam <= {"water_chemistry_isotopes"} or varset and varset <= {"doc_concentration", "dic"}:
        return "MAT_WATER_PORE", "only water-chemistry variables are measured on this sample (family of the variables); pore water, leachate or extract is not stated", None
    rem = dated_remains(sm)
    if rem:
        return "MAT_REMAINS", rem[0] + " (R6 2026-10-29)", rem[1]          # (verification round 6, 2026-10-29) a dated macrofossil is the sample
    if strat and strat[0] in ("MAT_ICE", "MAT_ORG", "MAT_WATER_REF"):
        return strat[0], strat[2], strat[3]                                 # (R3-05a) the layer's own texture / cryostratigraphy decide
    if not strat and ORGANIC_HINT.search(NEGATED_ORGANIC.sub(" ", text)):    # (R6 2026-10-29, repository_268) 'no peat inclusions' is no hint
        return "MAT_ORG", "organic hint in the row text (peat, organic horizon, moss ...)", None
    sfx, given = (f"; {strat[2]}", strat[3]) if strat else ("", None)
    low = low_density_organic(pkg, sm) if not (strat and strat[0] == "MINERAL") else None
    if low:
        return "MAT_ORG", low + " (R6 2026-10-29)" + sfx, given
    if not (strat and strat[0] == "MINERAL"):
        # (R7 2026-10-29, fixcheck_058; decision of the authors, 2026-10-29 for all packages) the row's own organic carbon or SOM decides the material of a frozen row
        # too (Ludwig SOM 75.7 %, BD 0.16 is peat), as for thawed rows; the frost status stays in frozen_state, not in the material
        oc = organic_by_carbon(sm, pkg)
        if oc:
            return "MAT_ORG", oc + " (R7 2026-10-29)" + sfx, given
    if (varset & ICE_VARS or varset & {"water_content_gravimetric_dry", "water_content_gravimetric_wet"}) and FROZEN_CTX.search(ctxt) and not unfrozen_why:
        return "MAT_CORE", "ice or moisture content measured on a sample of a frozen-ground package: bulk frozen sample" + sfx, given
    oc = organic_by_carbon(sm, pkg)
    if oc:
        return "MAT_ORG", oc + (f"; not a frozen sample: {unfrozen_why}" if unfrozen_why else "") + " (R6 2026-10-29)" + sfx, given
    return ("MAT_SED", "default: mineral soil / sediment (no organic or ice-content indication" + (f"; not a frozen sample: {unfrozen_why}" if unfrozen_why else "")
            + ")" + sfx, given)


O18_TYPE = re.compile(r"^(o-?18|d18o|18o)$", re.I)
ICE_WATER_MATS = {"MAT_ICE", "MAT_WATER_MELT", "MAT_WATER_PORE", "MAT_WATER_REF", "MAT_WATER_CRYOPEG"}
ICE_LAYER_VIS_PCT = 50.0       # a layer with this much visible ice (or an ice texture) is ice for a water-isotope sample taken from it (convention)


def _layer_index(plan):
    """(R5) {site id: [(top cm, bottom cm, ice?, visible ice %, label)]} of the samples with a depth and a texture / visible-ice record, under every site
    id of their feature (the Alaska stratigraphy layers sit on SiteIDYear features, the physical-table O18 samples on SiteID features)."""
    if getattr(plan, "_layer_idx", None) is None:
        # read from the tables themselves: a layer that a newer release holds is not built as a sample here, but still describes the ground
        idx = defaultdict(list)
        for t in plan.tables:
            if not t.specs or not t.layout:
                continue
            role = {s["role"]: j for j, s in sorted(t.specs.items(), reverse=True)}
            jt, jb = role.get("depth_top"), role.get("depth_bottom")
            unit = (t.specs.get(jt) or {}).get("unit") if jt is not None else None
            if jt is None or jb is None or pos_unit(unit) not in TO_CM:
                continue
            k_cm = TO_CM[pos_unit(unit)]
            vis_js = [c["index"] for c in t.cols if ICE_VIS_COL.match(L.norm_key(c["name"]))]
            strat_js = {L.norm_key(c["name"]): c["index"] for c in t.cols if L.norm_key(c["name"]) in STRAT_COLS}
            id_js = [c["index"] for c in t.cols if L.norm_key(c["name"]) in RELEASE_ID_COLS] + [j for j in (role.get("feature"),) if j is not None]
            lab_j = role.get("sample")
            if not vis_js:
                continue                                                   # the stratigraphy tables (IceVisPct): not the bottle rows of the physical table
            for _, r in t.data_rows:
                top, bot = fnumber(cell(r, jt)), fnumber(cell(r, jb))
                if top is None or bot is None:
                    continue
                vis = [v for v in (fnumber(cell(r, j)) for j in vis_js) if v is not None]
                st = strat_material({k: (t.cols[j]["name"], cell(r, j).strip()) for k, j in strat_js.items()}) if strat_js else None
                if not vis and not st:
                    continue
                ice = bool((st and st[0] == "MAT_ICE") or (vis and max(vis) >= ICE_LAYER_VIS_PCT))
                rec = (top * k_cm, bot * k_cm, ice, max(vis) if vis else None, (cell(r, lab_j).strip() if lab_j is not None else "") or f"{t.label} {top:g}-{bot:g}")
                for k in {norm_id(cell(r, j).strip()) for j in id_js if cell(r, j).strip()}:
                    idx[k].append(rec)
        plan._layer_idx = idx
    return plan._layer_idx


def o18_ice_layer(plan, f, sm):
    """(R5, batch 2, repository_454) An 'O18' sample of the Alaska physical table (SampleType O18: ice / water taken for isotopes, no soil
    measurement) inside a layer of 98 % visible ice was coded MAT_SED from the bottle row's own TextAgg2 'M'. The rule text when every
    stratigraphy layer that contains it records ice (ice texture or >= ICE_LAYER_VIS_PCT % visible ice), else None."""
    if plan is None or not any(O18_TYPE.match((v or "").strip()) for rr in sm["rows"] for k, v in rr["extra"].items() if L.norm_key(k) == "sampletype"):
        return None
    if sm.get("top") is None or sm.get("unit") not in TO_CM:
        return None
    t = sm["top"] * TO_CM[sm["unit"]]
    b = (sm["bottom"] if sm.get("bottom") is not None else sm["top"]) * TO_CM[sm["unit"]]
    me = sm.get("label") or sm["key"]
    keys = {f["key"], norm_id(f["label"])} | {norm_id(v) for rr in sm["rows"] for k, v in rr["extra"].items() if L.norm_key(k) in RELEASE_ID_COLS and v}
    idx = _layer_index(plan)
    hits = {h for k in keys for h in idx.get(k, []) if h[0] <= t + 1e-6 and h[1] >= b - 1e-6 and h[4] != me}
    if not hits or not all(h[2] for h in hits):
        return None
    h = sorted(hits, key=lambda x: (x[1] - x[0]))[0]
    return (f"an O18 (water-isotope) sample taken from an ice layer: layer {h[4]} ({h[0]:g}-{h[1]:g} cm)"
            + (f", {h[3]:g} % visible ice" if h[3] is not None else ", ice texture") + " contains it (R5)")


def sample_field_date(sm):
    """(R5, batch 25, repository_254) (iso date, note) when the tables of one sample give different years and exactly one of them is the year of the
    site visit the row names (SiteIDYear 'RC-E1-2016' with Year 2016; the 2026 chemistry table gives 2017, its lab year): that one wins. Else None."""
    ys = {}
    for rr in sm["rows"]:
        y = _year(rr.get("date_s"))
        if y:
            ys.setdefault(y, rr)
    if len(ys) < 2:
        return None
    visit = {y for rr in sm["rows"] for y in [_year(rr.get("date_s"))] if y and any(
        L.norm_key(k) == "siteidyear" and re.search(rf"{y}$", (v or "").strip()) for k, v in rr["extra"].items())}
    if len(visit) != 1:
        return None
    y = visit.pop()
    return iso_date_any(ys[y]["date_s"], None) or y, f"the tables of this sample give the years {', '.join(sorted(ys))}: {y} is the year of the site visit its row names (SiteIDYear); the other is a lab or table year (R5)"


def whole_number_column(f, header):
    """(R5, batch 5/25, repository_427) True when every value of this column on the feature is printed as a whole number ('28.00', '4.00'): the column is
    rounded to integers, so a printed 0.00 means < 0.5."""
    raws = [m["raw"].strip() for sm in f["samples"].values() for m in sm["meas"] if m["header"] == header]
    return len(raws) >= 3 and all(re.match(r"^-?\d+(\.0+)?$", x) for x in raws) and any(fnumber(x) for x in raws)


def attr_row_sample(f, ar):
    """(R6 2026-10-29, repository_433) (sample key, depth cm) of the feature's sample at the depth of a feature-table row that has a depth column
    (a point depth equal to the sample's point depth, or inside its interval), or (None, depth cm or None). Merged samples are not targets."""
    t = ar.get("tbl")
    if t is None or not t.specs:
        return None, None
    j = next((j for j, s in t.specs.items() if s["role"] == "depth"), None)
    if j is None or ar.get("i") is None or ar["i"] >= len(t.rows):
        return None, None
    pdc = parse_depth_cell(cell(t.rows[ar["i"]], j))
    unit = depth_unit_of(None, t.cols, t.specs, [j])
    if not pdc or unit not in TO_CM:
        return None, None
    top, bot, val, _ = pdc
    if val is None or top is not None or bot is not None:
        return None, None                                                  # only a point depth of the row is matched
    d = val * TO_CM[unit]
    hits = []
    for sk, sm in f["samples"].items():
        if sk not in (f.get("smp_ids") or {}) or f["smp_ids"][sk] in (f.get("xmerge") or {}) or sm.get("unit") not in TO_CM:
            continue
        k_ = TO_CM[sm["unit"]]
        if sm.get("value") is not None and sm.get("top") is None and abs(sm["value"] * k_ - d) < 1e-6:
            hits.append(sk)
        elif sm.get("top") is not None and sm.get("bottom") is not None and sm["top"] * k_ <= d < sm["bottom"] * k_:
            hits.append(sk)
    return (hits[0], d) if len(hits) == 1 else (None, d)


def whole_density_column(tbl, j):
    """(R6 2026-10-29, repository_369) True when a density column of the table holds only whole numbers up to 3 (Jago 2022 DensDry_gcm3: only 0 / 1 / 2
    in 300+ rows; the 2026 release gives the same samples 0.53 ...): the source rounded the density to an integer, so a printed 1 is 0.5-1.5 g/cm3."""
    memo = tbl.__dict__.setdefault("_whole_dens", {})
    if j not in memo:
        # (R7 2026-10-29, fixcheck_062) no-data codes are not values: Jago 2022 DensDry_gcm3 also holds two '999', which made max() > 3 and left the
        # 81 '1' and 4 '2' unflagged
        raws = [cell(r, j).strip() for _, r in tbl.data_rows if cell(r, j).strip() and cell(r, j).strip() not in MISSING_NUM | MISSING_STD]
        nums = [fnumber(x) for x in raws]
        memo[j] = (len(raws) >= 10 and all(v is not None for v in nums) and all(re.match(r"^-?\d+(\.0+)?$", x) for x in raws)
                   and max(nums) <= 3 and any(nums))
    return memo[j]


def frozen_of(rows):
    """(frozen_state, 'Header=value') from the frozen-status cells of the rows of a sample or interval (F / U / Frozen / Unfrozen / SF), or (None, None).
    'seasonal' = SF, seasonally frozen (R3-05d): frozen at sampling, but seasonal frost, not permafrost."""
    seen = []
    for rr in rows:
        for k, v in rr["extra"].items():
            if L.norm_key(k) in FROZEN_COLS and (v or "").strip():
                seen.append((FROZEN_WORD.get(v.strip().lower()), f"{k}={v.strip()}"))
            elif L.norm_key(k) in FROZEN_VALUE_COLS and (v or "").strip().lower() in FROZEN_WORD and len(v.strip()) > 2:
                seen.append((FROZEN_WORD[v.strip().lower()], f"{k}={v.strip()}"))          # (R6 2026-10-29, repository_355) Ludwig 'Phase' = Thawed
    states = {s for s, _ in seen if s}
    if len(states) == 1:
        return states.pop(), next(t for s, t in seen if s)
    return None, ("; ".join(t for _, t in seen) or None)


ICE_STRUCT_COL = re.compile(r"^icestruct")                 # IceStructFld, IceStructPrim, IceStructSec, IceStructAgg1/2
ICE_VIS_COL = re.compile(r"^icevis")                       # IceVisPct
NO_ICE_CODE = {"", "u", "na", "nd", "n/a", "need", "none", "0", "missing"}


def layer_ice_evidence(rows):
    """(verification round 4, repository_423) 'Header=value' when the layer's own rows record visible ice or an ice structure, else None."""
    for rr in rows:
        for k, v in rr["extra"].items():
            nk, vv = L.norm_key(k), (v or "").strip()
            if ICE_VIS_COL.match(nk) and (fnumber(vv) or 0) > 0:
                return f"{k}={vv}"
            if ICE_STRUCT_COL.match(nk) and vv.lower() not in NO_ICE_CODE:
                return f"{k}={vv}"
    return None


def frost_contradiction(rows, bottom, unit, thaw, frozen_tops=None):
    """(R3-05d) why a frost status F of these rows cannot be taken at face value, or None: the row's own notes say unfrozen (and nothing frozen),
    or the layer lies wholly above the site's thaw depth (thaw = (cm, 'Header=value') or None).
    Audit R4 (repository_423, Boot-T1-186: 70 % visible ice above a site thaw depth of 72 cm), 2026-10-24: the thaw depth overrides F only when the
    stratigraphy does not contradict it: not when the layer itself records visible ice or an ice structure, and not when a deeper F / SF layer of
    the same feature starts above the thaw depth (frozen_tops: tops in cm of the feature's F / SF layers); then the thaw depth is the doubtful value."""
    notes = " ".join(v for rr in rows for k, v in rr["extra"].items() if L.norm_key(k).startswith("notes") and v)
    if NOTE_UNFROZEN.search(notes) and not NOTE_FROZEN.search(notes):
        return f"the row's notes say unfrozen ({notes.strip()[:80]!r})"
    if thaw and bottom is not None and unit in TO_CM and bottom * TO_CM[unit] <= thaw[0] + 1e-9:
        b_cm = bottom * TO_CM[unit]
        if layer_ice_evidence(rows) or any(b_cm - 1e-9 <= t < thaw[0] - 1e-9 for t in (frozen_tops or ())):
            return None
        return f"the layer (bottom {bottom:g} {unit}) lies wholly above the site's thaw depth ({thaw[1]} cm)"
    return None


def frozen_layer_tops(f):
    """ tops in cm of the feature's intervals and samples whose own frost status is F or SF."""
    out = []
    for x in list(f["intervals"].values()) + list(f["samples"].values()):
        if x.get("top") is not None and x.get("unit") in TO_CM and frozen_of(x["rows"])[0] in ("frozen", "seasonal"):
            out.append(x["top"] * TO_CM[x["unit"]])
    return out


def _near(f, la_s, lo_s):
    """A site row belongs to this feature's place: its coordinates (if any) within 0.05 deg latitude and 0.1 deg longitude of the feature
    (sign of the longitude ignored: some site rows lack the minus). Short ids such as SiteIDFld 'T3-025' name sites in several study areas."""
    loc = f.get("loc")
    try:
        la, lo = float(la_s), float(lo_s)
    except (TypeError, ValueError):
        return True
    if not loc:
        return True
    return abs(la - loc[0]) <= 0.05 and abs(abs(lo) - abs(loc[1])) <= 0.1


def site_values(f, plan, keys):
    """[(header, value)] of the site-table cells with these normalised headers, from the feature's own site rows and the site rows that name it
    in another id column, keeping only the rows at the feature's place (R3-03e: 'T3-025' is both BAIS-T3-025 and YKDE-T3-025)."""
    out = [(k, v.strip()) for ar in f["attr_rows"] if _near(f, ar.get("lat_s"), ar.get("lon_s"))
           for k, v in ar["extra"].items() if L.norm_key(k) in keys and (v or "").strip()]
    if plan is not None:
        out += [(h, v) for d in plan.site_by_id.get(f["key"], []) if _near(f, d["lat_s"], d["lon_s"])
                for k, (h, v) in d["cells"].items() if k in keys and v]
    return out


def permafrost_absent(f, plan=None):
    """'Header=value' when every site row of the feature that states permafrost presence says absent (Jorgenson SoilPFrost 'A' / 'a'), else None.
    The site rows are the feature's own and those of the site table that name the feature in another id column (SiteID 'KFUO3' for PlotSoilID
    'KFUO3-2008'), at the feature's place (R3-03e)."""
    vals = site_values(f, plan, PF_PRESENCE_COLS)
    if vals and all(v.upper() == "A" for _, v in vals):
        return f"{vals[0][0]}={vals[0][1]}"
    return None


def thaw_depth(f, plan):
    """(cm, 'Header=value') of the site's thaw depth when its site rows give one value (999 = no data), else None (R3-05d)."""
    vals = {(fnumber(v), h, v) for h, v in site_values(f, plan, THAW_COLS)}
    vals = {x for x in vals if x[0] is not None and 0 < x[0] < 900}
    if len({x[0] for x in vals}) != 1:
        return None
    x = sorted(vals)[0]
    return x[0], f"{x[1]}={x[2]}"


def in_alaska(lat, lon):
    return 51.0 <= lat <= 72.0 and (lon <= -140.99 or lon >= 172.0)


def region_from_coords(lat, lon, landmark):
    """(R3-05g) region text from the coordinates (and the site's landmark) for a point outside the place the package names (coarse boxes)."""
    if lat >= 59.0 and (-60.0 <= lon <= -10.0 or (75.5 <= lat <= 80.0 and -73.5 <= lon < -60.0)):
        country = "Greenland"
    elif lat >= 41.0 and -141.0 < lon <= -52.0:
        country = "Nunavut, Canada" if lat >= 66.0 and -102.0 <= lon <= -60.0 else "Canada"
    elif lon > 26.0 and lat >= 41.0:
        country = "Russia"
    else:
        country = None
    return ", ".join(x for x in (landmark, country) if x) or None


# (source-complete review, 2026-10-27, repository_004; decision of the authors, 2026-10-27 D) Colville Delta 2005 cores taken through 28-67 cm of coastal water (GeomSurfFnl 'Wmn' nearshore
# water) or on the active tidal flat ('Mta'): COLV-T1-3, T1-4, T2-3, T2-4, T3-3, T3-4 (any visit suffix)
COLVILLE_UNDER_WATER = re.compile(r"^colvt[123][34](2005)?$")


def colville_under_water(f):
    """The site id of the feature (or of its rows) that names a Colville Delta core under coastal water / on the tidal flat, else None."""
    for k in feature_site_ids(f):
        if COLVILLE_UNDER_WATER.match(re.sub(r"[^a-z0-9]", "", k.lower())):
            return k
    return None


def build_new_for_matcher(plan, f, sid_of):
    horizons, values = [], defaultdict(dict)
    for sk, sm in f["samples"].items():
        sid = sid_of[sk]
        if sm["top"] is not None and sm["bottom"] is not None and sm["unit"]:
            horizons.append((sm["top"] * TO_CM.get(sm["unit"], 1), sm["bottom"] * TO_CM.get(sm["unit"], 1), sid))
        for m in sm["meas"]:
            if m["var"] in ("total_carbon", "total_organic_carbon", "total_nitrogen", "clay_fraction", "silt_fraction", "sand_fraction", "dry_bulk_density",
                            "water_content_volumetric", "excess_ice_content") and m["raw"] and PLAIN.match(m["raw"].strip()):
                values[sid].setdefault(m["var"], float(m["raw"]))
    return horizons, dict(values)


# =====================================================================================================================
# one package
# =====================================================================================================================
def process_package(rn, pkg, overrides, llm_cache, C, retrieved, limit_rows=0):
    before = dict(C.expect)
    info = process_package_body(rn, pkg, overrides, llm_cache, C, retrieved)
    info["built"] = {k: C.expect[k] - before.get(k, 0) for k in ("features", "samples", "intervals", "measurements") if C.expect[k] - before.get(k, 0)}
    return info


def process_package_body(rn, pkg, overrides, llm_cache, C, retrieved, limit_rows=0):
    info = {"package": pkg.dirname, "title": (pkg.eml or {}).get("title"), "doi": pkg.doi, "files": len(pkg.files), "tables": [], "status": None, "sample_level": False}
    if pkg.eml is None:
        info["status"] = f"not read: {pkg.eml_error}"
        C.counts["packages_without_readable_eml"] += 1
        return info
    if not pkg.files:
        info["status"] = "no tabular data file on disk"
        C.counts["packages_without_tabular_files"] += 1
        return info
    tables, unread = [], []
    for fname in pkg.files:
        try:
            for tbl in read_tables(pkg, fname):
                prepare_table(tbl, overrides, llm_cache)
                tables.append(tbl)
        except ImportError as e:
            unread.append({"file": fname, "why": f"{e}"[:120]})
        except Exception as e:
            unread.append({"file": fname, "why": f"{type(e).__name__}: {e}"[:160]})
    info["unreadable_files"] = unread
    for drop, keep in original_twins(tables):                              # (R5, batch 18/4/8: Ludwig pH loaded twice)
        C.counts["tables_that_are_the_original_of_a_processed_twin_not_loaded"] += 1
        info.setdefault("copy_tables_not_loaded", []).append({"table": drop.label, "copy_of": keep.label, "why": "earlier '_original' version of the file"})
    for drop, keep, dd, dk in drop_copy_tables(tables, overrides, llm_cache):
        C.counts["tables_that_copy_another_table_of_the_package_not_loaded"] += 1
        info.setdefault("copy_tables_not_loaded", []).append({"table": drop.label, "copy_of": keep.label, "decimal_digits": [dd, dk]})
        C.need("table holds the same columns and rows as another table of the package (loaded once)",
               {"package": pkg.dirname, "table": drop.label, "loaded_instead": keep.label,
                "detail": "a workbook sheet and its csv export" if "[sheet" in keep.label + drop.label else
                          "two files with the same content: one table's own content is missing from the harvested package (source or harvest error)"})
    fam = release_family(pkg)
    if fam:
        newer, newer_dirs = newer_release_ids(pkg, fam, overrides, llm_cache, rn) if fam[2] > 0 else ({}, [])
        for t in tables:
            if t.kind in ("sample", "layer") and t.layout:
                t.release_type = table_type(t)
                t.release_skip = newer.get(t.release_type, {})
        info["newer_releases_of_the_same_database"] = newer_dirs
        LOADED_RELEASE_IDS[pkg.dirname] = defaultdict(lambda: defaultdict(set))       # filled by emit_feature
    n_joined = reconcile_features(tables)
    if n_joined:
        for t in tables:
            if t.specs and not table_override(overrides, t.key).get("kind") and not getattr(t, "copy_of", None):
                t.kind, t.reason = classify_table(t)
        info["feature_columns_joined_by_overlap"] = n_joined
        C.counts["tables_whose_feature_column_was_chosen_by_overlap"] += n_joined
    for u in unread:
        C.need("file could not be read", {"package": pkg.dirname, **u})
    C.counts["tables_seen"] += len(tables)
    record_tables(pkg, tables)
    for t in tables:
        C.counts[f"tables_kind_{t.kind}"] += 1
        vs = sorted({s["variable"] for s in t.specs.values() if s["role"] == "variable"}) if t.specs else []
        n_unmapped_num = sum(1 for c in t.cols if t.specs[c["index"]]["role"] == "extra" and c["n_numeric"] >= 3) if t.specs else 0
        info["tables"].append({"table": t.key, "kind": t.kind, "reason": t.reason, "data_rows": len(getattr(t, "data_rows", [])), "columns": len(t.cols),
                               "variables": vs, "unmapped_numeric_columns": n_unmapped_num, "layout": (t.layout or {}).get("how"), "header_row": (t.layout or {}).get("header_idx")})
    wanted = [t for t in tables if t.kind in ("sample", "layer", "feature")]
    if not any(t.kind in ("sample", "layer") for t in wanted):
        why = "; ".join(sorted({t.reason for t in tables if t.reason})[:3])
        if unread:                                                            # say what could not be read: a missing module hides sample-level tables
            why = (why + "; " if why else "") + f"{len(unread)} file(s) could not be read (e.g. {unread[0]['file']}: {unread[0]['why'][:70]})"
            C.counts["packages_with_unreadable_files_and_no_sample_level_table"] += 1
        info["status"] = "not sample-level: " + why
        C.counts["packages_not_sample_level"] += 1
        return info
    info["sample_level"] = True
    plan = Plan(pkg)
    plan.overrides, plan.llm_cache = overrides, llm_cache
    # big text tables classified from the head: read the rest now
    for t in wanted:
        if not t.full:
            p = pkg.path_of(t.fname) if hasattr(pkg, "path_of") else pkg.dir / t.fname
            rows, meta = L.read_delimited(p, hint_delimiter=(t.entity or {}).get("delimiter"))
            t.rows, t.meta, t.full = rows, meta, True
            lay = find_layout(t, table_override(overrides, t.key))
            t.layout = lay
            t.data_rows = [(i, rows[i]) for i in range(lay["start"], min(lay["end"], len(rows))) if nonempty(rows[i])]
            t.cols = build_columns(t, t.data_rows)
    plots = plot_columns(wanted)                                          # (R6 2026-10-29, repository_259: Gunther 2024 one feature per plot)
    if plots:
        info["features_keyed_by_site_and_plot_column"] = plots
        plan.counts["tables_whose_features_are_keyed_by_site_and_plot"] += len(plots)
    split = row_point_features(wanted)                                    # (R5, batch 18/4: row GPS of Ludwig YKD)
    if split:
        info["features_split_by_their_rows_points"] = {k.split("/")[-1]: len(v) for k, v in split.items()}
        plan.counts["feature_ids_split_into_one_feature_per_row_point"] += sum(len(v) for v in split.values())
    inferred = infer_depth_units(wanted)
    if inferred:
        info["depth_units_inferred"] = inferred
        plan.counts["tables_whose_depth_unit_was_inferred_from_a_mid_depth_column"] += len(inferred)
    order = sorted(wanted, key=lambda t: (0 if any(s["role"] == "sample" for s in t.specs.values()) else 1, t.key))
    for t in order:
        ov = table_override(overrides, t.key)
        process_table(plan, t, t.rows, ov, C)
        plan.tables.append(t)
    info["layer_samples_merged_into_the_lab_sample_they_name"] = unify_layer_and_lab_samples(plan)       # (R3-05i)
    C.counts["layer_samples_merged_into_the_lab_sample_they_name"] += info["layer_samples_merged_into_the_lab_sample_they_name"]
    return plan_to_db(rn, pkg, plan, tables, info, C, retrieved)


def _norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def same_title_sources(rn, pkg):
    """Sources already in the database whose citation contains this package's title (the same data published twice, e.g. in PANGAEA: reported, never loaded twice
    as a second copy: the feature / sample identity gate does that at entity level)."""
    t = _norm_title(pkg.eml.get("title"))
    if len(t) < 25:
        return []
    if not hasattr(rn, "_title_index"):
        rn._title_index = [(sid, _norm_title(cit)) for sid, cit in rn.con.execute("SELECT source_id, citation FROM source")]
    return [sid for sid, c in rn._title_index if t in c and sid != pkg.source_id][:5]


def _fixed_location(plan, lat_s, lon_s, conv):
    """location_from_coords after the longitude convention has been applied, or None."""
    la, lo, why = fix_longitude({"lat_s": lat_s, "lon_s": lon_s, "lon_conv": conv}, plan.pkg)
    return location_from_coords(la, lo)


def locate_by_alias(plan, feats):
    """Features without coordinates of their own: exact id match in another id column of a table with coordinates (see alias_columns)."""
    for f in feats:
        if f["lat_s"] and f["lon_s"] and _fixed_location(plan, f["lat_s"], f["lon_s"], f.get("lon_conv")):
            continue
        cands = [c_ for c_ in plan.alias_index.get(f["key"], []) if _fixed_location(plan, c_[0], c_[1], c_[4])]
        if not cands:
            continue
        la0, lo0 = _fixed_location(plan, cands[0][0], cands[0][1], cands[0][4])[:2]
        spread = max(parse.haversine_m(la0, lo0, *_fixed_location(plan, c_[0], c_[1], c_[4])[:2]) for c_ in cands)
        if spread > 1000:
            plan.counts["features_whose_alias_id_matches_rows_more_than_1_km_apart_not_located"] += 1
            continue
        f["lat_s"], f["lon_s"], f["coord_from"], f["lon_conv"] = cands[0][0], cands[0][1], cands[0][3], cands[0][4]
        f["elev_s"] = f["elev_s"] or cands[0][2]
        plan.counts["features_located_through_another_id_column_of_a_table_with_coordinates"] += 1


SAME_ID_ROWS = []                                    # (R3-05i) samples with the id of another sample that were kept apart, and why


def _row_cm(rr):
    """(top cm, bottom cm) of a row as given (None for a missing end), or None when the row has no depth in cm / m / mm."""
    k = TO_CM.get(rr.get("dunit"))
    if k is None or (rr.get("dtop") is None and rr.get("dbot") is None):
        return None
    return (rr["dtop"] * k if rr.get("dtop") is not None else None, rr["dbot"] * k if rr.get("dbot") is not None else None)


def _is_layer_row(rr):
    t = rr["tbl"]
    if getattr(t, "_is_layer_table", None) is None:
        t._is_layer_table = table_type(t) == "strat"
    return t._is_layer_table


def _sm_cm(sm):
    k = TO_CM.get(sm["unit"])
    if k is None:
        return None
    return (sm["top"] * k if sm["top"] is not None else None, sm["bottom"] * k if sm["bottom"] is not None else None)


def depths_overlap(a, b, tol=1.0):
    """Two depth intervals (cm; an end may be None) share depth: full intervals overlap; a single end lies inside the other interval (or ends agree)."""
    if a is None or b is None:
        return False
    at, ab = a
    bt, bb = b
    if None not in (at, ab, bt, bb):
        return min(ab, bb) - max(at, bt) > 0                      # a shared stretch, not a shared boundary
    pts_a = [x for x in (at, ab) if x is not None]
    pts_b = [x for x in (bt, bb) if x is not None]
    if not pts_a or not pts_b:
        return False
    if None not in (bt, bb):
        return all(bt - tol <= x <= bb + tol for x in pts_a)
    if None not in (at, ab):
        return all(at - tol <= x <= ab + tol for x in pts_b)
    return (at is not None and bt is not None and abs(at - bt) <= tol) or (ab is not None and bb is not None and abs(ab - bb) <= tol)


def depths_same(a, b, tol=1.0):
    """Two depth records of ONE sample (another release): every end both give agrees within tol cm, and at least one end is shared."""
    if a is None or b is None:
        return False
    shared = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    return bool(shared) and all(abs(x - y) <= tol for x, y in shared)


def _near_s(la1, lo1, la2, lo2, deg=0.02):
    try:
        return abs(float(la1) - float(la2)) <= deg and abs(abs(float(lo1)) - abs(float(lo2))) <= deg * 3
    except (TypeError, ValueError):
        return True


def unify_layer_and_lab_samples(plan):
    """(R3-05i, decision of the authors, 2026-10-23: one sample per physical sample) A stratigraphy layer row whose SiteLayerID (or SampleIDPhys / SampleIDChem / SampleIDO18)
    names a lab sample of the package, with overlapping depth, describes THAT sample: the layer sample is merged into the lab sample (its rows and
    values become the lab sample's; the layer interval is kept as information, the lab interval is the sample's depth). The Jorgenson tables key the
    layers by SiteIDYear ('KFUY2-2008') and the lab tables by SiteID ('KFUY-2'), so the two often sit under different features. A lab sample whose
    depth came from a layer row of the same feature gets its lab interval back (TMW4-2-025: layer 7-25 cm, lab sample 20-25 cm).
    Returns the number of layer samples merged."""
    n_lab = 0
    by_id = defaultdict(list)
    for f in plan.features.values():
        for sk, sm in f["samples"].items():
            if sm.get("label") and any(not _is_layer_row(rr) for rr in sm["rows"]):
                by_id[norm_id(sm["label"])].append((f, sk))
    for nid, lst in by_id.items():
        if len(lst) < 2 or len({id(g) for g, _ in lst}) < 2:
            continue
        kf, kk = max(lst, key=lambda x: (bool(x[0]["lat_s"]), len(x[0]["samples"][x[1]]["rows"])))
        keep = kf["samples"][kk]
        for g, k in lst:
            if g is kf:
                continue
            other = g["samples"][k]
            if depths_same(_sm_cm(keep), _sm_cm(other)) and _near_s(kf["lat_s"], kf["lon_s"], g["lat_s"], g["lon_s"]):
                keep["rows"] += other["rows"]
                keep["meas"] += other["meas"]
                keep["strat"] = keep.get("strat") or other.get("strat")
                if keep["top"] is None and other["top"] is not None and keep["unit"] == other["unit"]:
                    keep["top"] = other["top"]
                if keep["bottom"] is None and other["bottom"] is not None and keep["unit"] == other["unit"]:
                    keep["bottom"] = other["bottom"]
                keep["merged_lab"] = (keep.get("merged_lab") or []) + [f"lab sample {other['label']} ({other['dtext']}) of feature {g['label']}"]
                del g["samples"][k]
                n_lab += 1
            else:
                SAME_ID_ROWS.append({"package": plan.pkg.dirname, "label": other["label"], "kept_apart": "lab sample", "feature": g["label"], "depth_cm": _sm_cm(other),
                                     "why": f"the lab sample of this id in feature {kf['label']} has another depth ({_sm_cm(keep)}) or lies elsewhere"})
                plan.counts["lab_samples_with_the_id_of_another_lab_sample_kept_apart"] += 1
    plan.counts["lab_samples_of_one_id_under_two_features_merged"] += n_lab
    lab_idx = defaultdict(list)                                   # norm id -> [(feature, sample key)] of samples with a lab row
    for f in plan.features.values():
        for sk, sm in f["samples"].items():
            if sm.get("label") and any(not _is_layer_row(rr) for rr in sm["rows"]):
                lab_idx[norm_id(sm["label"])].append((f, sk))
    n = n_lab
    for f in list(plan.features.values()):
        for sk, sm in list(f["samples"].items()):
            if not sm.get("label") or not sm["rows"] or not all(_is_layer_row(rr) for rr in sm["rows"]):
                continue
            nid = norm_id(sm["label"])                                   # the layer's SiteLayerID names the lab sample of the same id
            cands = [(g, k) for g, k in lab_idx.get(nid, []) if (g, k) != (f, sk)]
            if not cands:
                continue
            lay = _sm_cm(sm)
            ok = [(g, k) for g, k in cands if depths_overlap(lay, _lab_cm(g["samples"][k]) or _sm_cm(g["samples"][k]))
                  and (g is f or _near_s(f["lat_s"], f["lon_s"], g["lat_s"], g["lon_s"]))]
            if len(ok) > 1:
                # several lab samples of this id overlap the layer (a 14C subsample at 52-53 cm beside the chemistry sample 50-55 cm): the one that shares an
                # end with the layer (the id names the bottom: BEAU-T1-EXP-2001-055, layer 48-55 cm) is the layer's sample, when there is exactly one
                ends = [(g, k) for g, k in ok if (lambda lc: lc is not None and lay is not None and any(x is not None and y is not None and abs(x - y) <= 1.0
                                                                                                       for x, y in zip(lc, lay)))(_lab_cm(g["samples"][k]) or _sm_cm(g["samples"][k]))]
                ok = ends if len(ends) == 1 else ok
            if len(ok) != 1:
                SAME_ID_ROWS.append({"package": plan.pkg.dirname, "label": sm["label"], "kept_apart": "layer sample", "feature": f["label"], "depth_cm": lay,
                                     "why": ("no lab sample of this id with an overlapping depth: " + "; ".join(f"{g['label']} {(_lab_cm(g['samples'][k]) or _sm_cm(g['samples'][k]))}" for g, k in cands))
                                     if not ok else f"{len(ok)} lab samples of this id overlap the layer: ambiguous"})
                plan.counts["layer_samples_with_the_id_of_a_lab_sample_kept_apart"] += 1
                continue
            g, k = ok[0]
            lab = g["samples"][k]
            lab["rows"] += sm["rows"]
            lab["meas"] += sm["meas"]
            lab["strat"] = lab.get("strat") or sm.get("strat")
            lab["layer_iv"] = lab.get("layer_iv") or (sm["top"], sm["bottom"], sm["unit"], f["label"])
            lab["merged_layer"] = f"stratigraphy layer {sm['label']} ({sm['dtext']}) of feature {f['label']}"
            del f["samples"][sk]
            n += 1
    # the depth of a sample with lab rows is its lab interval, not the interval of a layer row merged into it (rule f)
    for f in plan.features.values():
        for sm in f["samples"].values():
            if not any(_is_layer_row(rr) for rr in sm["rows"]) or not any(not _is_layer_row(rr) for rr in sm["rows"]):
                continue
            lab = _lab_cm(sm)
            cur = _sm_cm(sm)
            if lab is None or cur is None or sm["value"] is not None:
                continue
            if all((x is None and y is None) or (x is not None and y is not None and abs(x - y) <= 0.01) for x, y in zip(lab, cur)):
                continue
            k = TO_CM[sm["unit"]]
            sm["layer_iv"] = sm.get("layer_iv") or (sm["top"], sm["bottom"], sm["unit"], f["label"])
            sm["how"] = "; ".join(x for x in (sm["how"], f"depth of the lab sample ({_fmt_cm(lab)} cm), not of the stratigraphy layer that names it "
                                                         f"({_fmt_cm(cur)} cm)") if x)
            sm["top"], sm["bottom"] = (round(lab[0] / k, 6) if lab[0] is not None else None), (round(lab[1] / k, 6) if lab[1] is not None else None)
            plan.counts["sample_depths_set_to_the_lab_interval_not_the_layer"] += 1
    return n


def _same_value(a, b):
    """Two value texts are the same value: equal text, or equal numbers within the rounding of the less precise ('25.84' and '25.8400')."""
    a, b = (a or "").strip(), (b or "").strip()
    if a == b:
        return True
    fa, fb = fnumber(a), fnumber(b)
    if fa is None or fb is None:
        return False
    da, db = (len(m.group(1)) if (m := DEC_RX.match(a)) else 0), (len(m.group(1)) if (m := DEC_RX.match(b)) else 0)
    return abs(fa - fb) <= 0.5 * 10.0 ** -min(da, db) + 1e-9 * max(1.0, abs(fa))


def _fmt_cm(iv):
    return "-".join("?" if x is None else f"{x:g}" for x in iv)


def _lab_cm(sm):
    """The depth the lab rows of a sample give (cm): an interval both ends of which all lab rows agree on, else the ends they agree on, else None."""
    ivs = [c for c in (_row_cm(rr) for rr in sm["rows"] if not _is_layer_row(rr)) if c]
    if not ivs:
        return None
    full = [c for c in ivs if None not in c]
    if full:
        t0, b0 = full[0]
        return (t0, b0) if all(abs(t - t0) <= 1.0 and abs(b - b0) <= 1.0 for t, b in full) else None
    tops = {round(c[0], 3) for c in ivs if c[0] is not None}
    bots = {round(c[1], 3) for c in ivs if c[1] is not None}
    return ((tops.pop() if len(tops) == 1 else None), (bots.pop() if len(bots) == 1 else None)) if (len(tops) == 1 or len(bots) == 1) else None


def cross_release_merges(rn, pkg, located, newer_srcs, dup, C):
    """(R3-05i) A sample of an older release of the database that has no merge target yet: the newer release's sample with the same id (sample label),
    at the same place (within the combined location uncertainty + 500 m) and the same depth (every end both give within 1 cm) is the same physical
    sample, whatever the feature ids (2013 'NOAT-GT2-E2' vs 2024 'GT2-E2'; 'TF-C1' vs 'TF-C01'). Exactly one such sample -> f['xmerge'] {new id: old id};
    none at that depth, or several -> kept apart and listed. Returns the count."""
    if not newer_srcs:
        return 0
    con = rn.con
    ph = ",".join("?" * len(newer_srcs))
    idx = defaultdict(list)
    layer_only = {r[0] for r in con.execute(
        f"""SELECT o.entity_id FROM occurrence o WHERE o.entity_kind='sample' AND o.source_id IN ({ph}) GROUP BY o.entity_id
            HAVING SUM(o.source_locator LIKE '%Stratigraphy%' OR o.source_locator LIKE '%SoilStrat%') = COUNT(*)""", tuple(newer_srcs))}
    for sid_, ident, la, lo, un in con.execute(
            f"""SELECT s.sample_id, a.identifier, sf.lat, sf.lon, sf.location_uncertainty_m FROM alternate_identifier a JOIN sample s ON s.sample_id = a.entity_id
                JOIN sampling_feature sf ON sf.sf_id = s.sf_id WHERE a.entity_kind='sample' AND a.scheme='adc_sample_label'
                AND EXISTS (SELECT 1 FROM occurrence o WHERE o.entity_kind='sample' AND o.entity_id = s.sample_id AND o.source_id IN ({ph}))""", tuple(newer_srcs)):
        idx[norm_id(ident)].append((sid_, la, lo, un or 0.0))
    pos_of = {}

    def pos(sid_):
        if sid_ not in pos_of:
            rows = con.execute("SELECT top, bottom, value, unit FROM position WHERE sample_id=? AND axis='depth_below_surface' ORDER BY (top IS NULL), position_id", (sid_,)).fetchall()
            r = rows[0] if rows else None
            k = TO_CM.get(r[3]) if r else None
            pos_of[sid_] = None if (r is None or k is None) else ((r[0] * k if r[0] is not None else (r[2] * k if r[2] is not None else None)),
                                                                   (r[1] * k if r[1] is not None else (r[2] * k if r[2] is not None else None)))
        return pos_of[sid_]
    n = 0
    for f in located:
        d = dup.get(f["key"]) or {}
        taken = set(d.get("merge", {})) | set(d.get("covered", {}))
        for sk, sm in f["samples"].items():
            nsid = f["smp_ids"][sk]
            if nsid in taken or not sm.get("label"):
                continue
            got_ = idx.get(norm_id(sm["label"]), [])
            if not got_ and sm["label"].startswith("YK-"):
                got_ = idx.get(norm_id(sm["label"][3:]), [])               # (source-complete review, 2026-10-27, repository_008) 2023 'YK-G2.1 (26-29)' = 2024 'G2.1 (26-29)'
            cands = [c for c in {c[0]: c for c in got_}.values() if c[0] != nsid]
            if not cands:
                continue
            here = [c for c in cands if parse.haversine_m(f["loc"][0], f["loc"][1], c[1], c[2]) <= (f["loc"][2] or 0.0) + c[3] + 500.0]
            me = _sm_cm(sm)
            me_layer = bool(sm["rows"]) and all(_is_layer_row(rr) for rr in sm["rows"])
            same = [c for c in here if depths_same(me, pos(c[0])) or ((me_layer or c[0] in layer_only) and depths_overlap(me, pos(c[0])))]
            if len(same) == 1:
                f.setdefault("xmerge", {})[nsid] = same[0][0]
                n += 1
                continue
            SAME_ID_ROWS.append({"package": pkg.dirname, "label": sm["label"], "kept_apart": "sample of an older release", "feature": f["label"], "depth_cm": me,
                                 "why": (f"{len(same)} samples of the newer releases have this id, place and depth: ambiguous" if same else
                                         ("the newer releases' samples of this id lie elsewhere" if not here else
                                          "the newer releases' sample(s) of this id have another depth: " + "; ".join(f"{_fmt_cm(pos(c[0]) or (None, None))} cm" for c in here)))})
            C.counts["older_release_samples_with_a_newer_sample_id_kept_apart"] += 1
    return n


EXPECT_SF = {}                                       # (source, sampling feature) pairs this run puts rows on (reconciliation) -> why


def expect_feature(C, src, sf, why=""):
    if (src, sf) not in EXPECT_SF:
        EXPECT_SF[(src, sf)] = why
        C.expect["features"] += 1


FEATURE_SRC = defaultdict(set)                       # sampling features built in this run -> the source that built them (the matcher knows the database's)
MERGED_PAIRS = set()                                 # (source, existing sample) pairs that received an older release's rows in this run


def sf_sources_of(rn, sf_id):
    return FEATURE_SRC.get(sf_id, set()) | (rn.matcher.sf_sources.get(sf_id, set()) if rn.matcher else set())


def plan_to_db(rn, pkg, plan, tables, info, C, retrieved):
    """Locations, links, identity gate, source row, bundles."""
    comp = CUR["comp"]
    con = rn.con
    newer_srcs = {f"src:{comp}:" + re.sub(r"^doi_10[.]\d+_", "", d) for d in info.get("newer_releases_of_the_same_database", [])}
    feats = [f for f in plan.features.values() if f["samples"] or f["intervals"]]
    n_attr_only = sum(len(f["attr_rows"]) for f in plan.features.values() if not (f["samples"] or f["intervals"]))
    ftype = next((feature_type_of(t.specs, t.cols) for t in plan.tables if any(s["role"] == "feature" for s in t.specs.values())), "grab_locality")
    feats = split_features_by_year(plan, feats)                           # (R5, batch 24) join per dated site row
    locate_by_alias(plan, feats)
    info["features_located_through_a_loosely_equal_id"] = locate_by_loose_id(plan, feats)         # (R5, batch 14)
    n_eml = 0
    for f in feats:
        if not (f["lat_s"] and f["lon_s"]):
            ep = eml_site_point(pkg, f)                                    # (R5, batch 6/17) one EML point per site / core
            if ep:
                f["lat_s"], f["lon_s"], f["coord_from"] = ep[0], ep[1], f"eml.xml geographicCoverage '{ep[2][:80]}'"
                f["eml_point_note"] = f"point of the EML geographic coverage {ep[2][:120]!r}, which names this feature or a site / core name of its rows (R5)"
                n_eml += 1
    info["features_located_by_a_named_eml_coverage_point"] = n_eml
    C.counts["features_located_by_a_named_eml_coverage_point"] += n_eml
    fam = release_family(pkg)
    if fam:
        info["features_with_full_precision_coordinates_from_another_release"] = refine_coordinates(pkg, fam, feats, plan.overrides, plan.llm_cache,
                                                                                                   site_row_id_groups(plan.features.values()))
        C.counts["features_with_full_precision_coordinates_from_another_release"] += info["features_with_full_precision_coordinates_from_another_release"]
        info["sample_depths_completed_from_another_release"] = complete_depths(pkg, fam, feats, plan.overrides, plan.llm_cache)      # (R3-05f)
        C.counts["sample_depths_completed_from_another_release"] += info["sample_depths_completed_from_another_release"]
    if fam:
        info["features_located_through_a_site_id_of_their_rows_in_the_family_site_tables"] = locate_unlocated_in_family(pkg, fam, feats, plan)      # (SC)
        C.counts["features_located_through_a_site_id_of_their_rows_in_the_family_site_tables"] += info["features_located_through_a_site_id_of_their_rows_in_the_family_site_tables"]
        refine_coordinates(pkg, fam, [f for f in feats if f.get("family_site_note") and not f.get("coord_refined")], plan.overrides, plan.llm_cache)
    n_doubt = family_coordinate_doubts(pkg, feats, plan.overrides, plan.llm_cache)          # (R5, batch 18/8: Jago archive)
    if n_doubt:
        info["features_whose_coordinates_the_authors_newer_release_contradicts"] = n_doubt
        C.counts["features_whose_coordinates_the_authors_newer_release_contradicts"] += n_doubt
    located = []
    sample_idx = None
    if fam:
        # (source-complete review, 2026-10-27, repository_003/004) a feature that no site table of the database locates: its samples' twins in another release, else its study area
        extra_feats = []
        for f in feats:
            if locate_feature(pkg, f) is None and f["samples"]:
                if sample_idx is None:
                    sample_idx = family_sample_index(rn, pkg, fam)
                got = rescue_unlocated(rn, pkg, fam, plan, f, sample_idx, C)
                if got and f not in got:
                    f["samples"] = {sk: sm for sk, sm in f["samples"].items() if not any(sk in g["samples"] for g in got)}
                    if any(g.get("intervals") for g in got):
                        f["intervals"] = {}                                # the study-area part carries the feature's own intervals
                extra_feats += [g for g in got if g is not f]
        feats = [f for f in feats if f["samples"] or f["intervals"]] + extra_feats
    for f in feats:
        loc = f.get("loc_override") or locate_feature(pkg, f)
        if loc is None:
            plan.skip("feature", 1, "no coordinates in any table and the package bounding box is too large to place it")
            C.counts["features_unlocated"] += 1
            C.counts["samples_of_unlocated_features_not_loaded"] += len(f["samples"])
            f["skip"] = "unlocated"
            UNLOCATED_ROWS.append({"package": pkg.dirname, "feature_as_given": f["label"], "samples": len(f["samples"]), "intervals": len(f["intervals"]),
                                   "tables": "; ".join(sorted(t_.split("/")[-1] for t_ in f["tables"]))[:200]})
            continue
        if loc[0] < 0:
            plan.skip("feature", 1, "Southern Hemisphere (the database covers the Northern Hemisphere permafrost region)")
            f["skip"] = "southern"
            continue
        f["loc"] = loc
        located.append(f)
    visits = defaultdict(dict)                                             # (R5, batch 25) site id -> {year: (date text, SiteIDYear)} of the site table
    for g in plan.features.values():
        for ar in g["attr_rows"]:
            y = _year(ar.get("date_s"))
            vid = next((v.strip() for k, v in ar["extra"].items() if L.norm_key(k) == "siteidyear" and v and v.strip().endswith(y or "#")),
                       g["label"] if y and g["label"].endswith(y) else None)        # SiteIDYear is often the site table's feature column itself
            if y and vid:
                for k in {g["key"]} | {norm_id(v) for k2, v in ar["extra"].items() if L.norm_key(k2) in ("siteid", "siteidfnl") and v}:
                    visits[k].setdefault(y, (ar["date_s"], vid))
    for f in located:                                                      # (R5, batch 25) the year of the site visit, not of a lab table
        yrs = set()
        vis_f = visits.get(f["key"], {})
        for sm in f["samples"].values():
            fd = sample_field_date(sm)
            y0 = _year(sm.get("date_iso") or sm.get("date_s"))
            if fd is None and y0 and len(vis_f) == 1 and y0 not in vis_f:
                # the only visit of the site in the site table is of another year (RC-E1: Tbl_Soil_Chemical_2026 Year 2017, the site visited
                # 9/9/2016 = RC-E1-2016 and never in 2017): the table year is a lab year
                (y1, (d1, vid)), = vis_f.items()
                fd = (iso_date_any(d1, None) or y1, f"the table gives the year {y0}, but the site table knows one visit of {f['label']}, {vid} ({d1}): "
                                              f"the table year is not the field year (R5)")
            if fd and fd[0]:
                sm["date_iso"], sm["date_note"] = fd
                yrs.add(_year(fd[0]))
                C.counts["sample_dates_taken_from_the_site_visit_year_not_a_lab_table"] += 1
        if len(yrs) == 1 and _year(f.get("date_iso")) not in yrs and not any(_year(sm.get("date_iso")) not in yrs for sm in f["samples"].values() if sm.get("date_iso")):
            y = yrs.pop()
            f["date_iso"] = next((sm["date_iso"] for sm in f["samples"].values() if sm.get("date_note")), f.get("date_iso"))
            C.counts["feature_dates_taken_from_the_site_visit_year"] += 1
    info["features_placed_at_package_bbox_centre"] = sum(1 for f in located if f["loc"][7])
    info["features_located_by_coordinates_of_the_package"] = sum(1 for f in located if not f["loc"][7])
    info["features_unlocated_not_loaded"] = sum(1 for f in feats if f.get("skip") == "unlocated")
    # ids and the matcher input
    sid_of_f = {}
    for f in located:
        f["sid"], f["fid"] = ids.stable("site", comp, pkg.dirname, f["key"]), ids.stable("sf", comp, pkg.dirname, f["key"])
        f["smp_ids"] = {sk: ids.stable("smp", comp, pkg.dirname, f["key"], sk) for sk in f["samples"]}
        f["int_ids"] = {ik: ids.stable("int", comp, pkg.dirname, f["key"], ik) for ik in f["intervals"]}
        f["link"] = link_intervals(f)
    props_of, n_certain = {}, 0
    dup = {}                                                  # feature key -> the existing sampling feature it is the same as, and the samples already there
    if rn.matcher and located:
        for f in located:
            horizons, values = build_new_for_matcher(plan, f, f["smp_ids"])
            new = {"sf_id": f["fid"], "lat": f["loc"][0], "lon": f["loc"][1], "unc": f["loc"][2],
                   "ids": [f["label"]], "horizons": horizons, "values": values}
            props = rn.matcher.propose(new)
            if props:
                props_of[f["key"]] = (new, props)
                if props[0]["confidence"] in ("certain", "probable"):
                    n_certain += 1
        info["identity"] = {"features": len(located), "with_candidate": len(props_of), "certain_or_probable": n_certain}
        # NEVER A SECOND COPY. A feature that shares its id with an existing one, lies within the combined location uncertainty, and has the depth
        # intervals of its samples (>= 80 %) in common with it IS that feature: its samples whose variables are all present with agreeing values are
        # already in the database (only an occurrence of this source is attached to them); everything else of the feature is loaded onto the existing
        # sampling feature. Matches on location and depths alone (no shared id) stay assertions: both entities exist.
        n_pairs = n_covered = 0
        # an older release of the same database: its samples held by a newer release were not read, so few depths remain to pair; the same feature id
        # (exact, any length: 'TMW4-2') within the combined location uncertainty makes it the newer release's feature (no second site for the same core)
        fam_idx = defaultdict(list)
        if newer_srcs:
            for sf_, (la_, lo_, un_, lab_, _t) in rn.matcher.feat.items():
                if sf_sources_of(rn, sf_) & newer_srcs:
                    fam_idx[norm_id(lab_ or "")].append((sf_, la_, lo_, un_ or 0.0))
        for f in located:
            pp = props_of.get(f["key"])
            fam_sf = None
            for sf_, la_, lo_, un_ in fam_idx.get(f["key"], []):
                d_ = parse.haversine_m(f["loc"][0], f["loc"][1], la_, lo_)
                if d_ <= (f["loc"][2] or 0.0) + un_ and (fam_sf is None or d_ < fam_sf[1]):
                    fam_sf = (sf_, d_, (f["loc"][2] or 0.0) + un_)
            if fam_sf:
                p0 = next((p_ for p_ in (pp[1] if pp else []) if p_["sf_id"] == fam_sf[0]), None) or {
                    "sf_id": fam_sf[0], "pairs": [], "fingerprint": [], "confidence": "certain",
                    "evidence": [f"feature_id_match:{f['label']}", f"coordinates_within_combined_uncertainty:{fam_sf[1]:.0f}_m_of_{fam_sf[2]:.0f}_m",
                                 "newer_release_of_the_same_database"]}
                C.counts["features_of_an_older_release_attached_to_the_newer_release_feature"] += 1
            else:
                if not pp:
                    continue
                new, props = pp
                p0 = props[0]
                id_match = any(e_.startswith("feature_id_match") for e_ in p0["evidence"])
                loc_ok = any(e_.startswith("coordinates_within_combined_uncertainty") for e_ in p0["evidence"])
                if not (p0["confidence"] in ("certain", "probable") and id_match and loc_ok and p0.get("n_new", 0) > 0
                        and len(p0["pairs"]) >= 0.8 * min(p0["n_new"], max(1, p0["n_old"]))):
                    continue
            key_of = {v: k for k, v in f["smp_ids"].items()}
            covered = {}
            for k_, (nsid, osid, _nh, _oh) in enumerate(p0["pairs"]):
                if not osid or key_of.get(nsid) is None:
                    continue
                have = {r_[0] for r_ in con.execute("SELECT DISTINCT variable_code, source_id FROM measurement WHERE sample_id=?", (osid,)) if rn.matcher.allowed(r_[1])}
                need = {m_["var"] for m_ in f["samples"][key_of[nsid]]["meas"]}
                fp = p0["fingerprint"][k_] if k_ < len(p0["fingerprint"]) else None
                n_pairs += 1
                if need <= have and not (fp and fp[1]):
                    covered[nsid] = osid
                    n_covered += 1
            merge = {}
            if fam_sf:
                # the newer release's samples on that feature, by id: an older-release sample with the same id and depth gets its other variables onto it
                TO = {"m": 100.0, "cm": 1.0, "mm": 0.1}
                old_ids = defaultdict(set)
                for eid, ident in con.execute("SELECT a.entity_id, a.identifier FROM alternate_identifier a JOIN sample s ON s.sample_id = a.entity_id "
                                              "WHERE a.entity_kind='sample' AND a.scheme='adc_sample_label' AND s.sf_id=?", (p0["sf_id"],)):
                    old_ids[norm_id(ident)].add(eid)
                newer_ph = ",".join("?" * len(newer_srcs))
                for sk_, sm_ in f["samples"].items():
                    nsid = f["smp_ids"][sk_]
                    cands_ = sorted(o_ for o_ in old_ids.get(norm_id(sm_["label"] or ""), ()) if o_ != nsid and con.execute(
                        f"SELECT 1 FROM occurrence WHERE entity_kind='sample' AND entity_id=? AND source_id IN ({newer_ph})", (o_, *newer_srcs)).fetchone())
                    if not cands_ or nsid in covered:
                        continue
                    fams = {M.load_vocab().get(m_["var"], {}).get("family") for m_ in sm_["meas"]}
                    if fams and fams <= {"water_chemistry_isotopes"}:
                        continue                                      # a melt / pore water or ice sample is its own sample, not the soil sample
                    osid = None
                    for o_ in cands_:                                 # the newer release's sample of that id whose depth agrees (ids can repeat at other depths)
                        pos = con.execute("SELECT top, bottom, unit FROM position WHERE sample_id=? AND axis='depth_below_surface' ORDER BY position_id", (o_,)).fetchone()
                        if pos and sm_["unit"] in TO and pos[2] in TO and any(
                                a_ is not None and b_ is not None and abs(a_ * TO[sm_["unit"]] - b_ * TO[pos[2]]) > 1.0 for a_, b_ in ((sm_["top"], pos[0]), (sm_["bottom"], pos[1]))):
                            continue
                        osid = o_
                        break
                    if osid is None:
                        C.counts["older_release_samples_with_the_same_id_but_another_depth_kept_apart"] += 1
                        continue
                    merge[nsid] = osid
            dup[f["key"]] = {"sf_id": p0["sf_id"], "covered": covered, "merge": merge, "evidence": p0["evidence"], "confidence": p0["confidence"]}
        n_smp_all = sum(len(f["samples"]) for f in located)
        info["identity"]["features_that_are_an_existing_feature"] = len(dup)
        info["identity"]["matched_sample_pairs"] = n_pairs
        info["identity"]["samples_already_in_the_database_with_all_variables_and_agreeing_values"] = n_covered
        info["identity"]["samples_of_the_package"] = n_smp_all
        if dup and len(dup) >= 0.8 * len(located) and n_smp_all and n_covered >= 0.8 * n_smp_all:
            info["republication"] = True
            info["republication_of"] = sorted({row[0] for row in con.execute(
                "SELECT DISTINCT source_id FROM occurrence WHERE entity_kind='sampling_feature' AND entity_id IN (%s)" % ",".join("?" * min(len(dup), 400)),
                [d_["sf_id"] for d_ in list(dup.values())[:400]]) if row[0] != pkg.source_id})
            C.counts["packages_that_republish_data_already_loaded"] += 1
    for f in located:
        if f.get("db_link"):
                # (source-complete review, 2026-10-27) linked by sample id to another release's feature: it IS that feature; its samples with a twin merge into the twin
            dup[f["key"]] = {"sf_id": f["db_link"]["sf_id"], "covered": {}, "merge": {f["smp_ids"][sk]: t for sk, t in f["db_link"]["merge_keys"].items()},
                             "confidence": "certain", "evidence": ["samples with the same id in another release of the database (no site row of its own; SC 2026-10-27)"]}
    if fam and located and newer_srcs:
        info["samples_merged_into_a_newer_release_sample_by_id"] = cross_release_merges(rn, pkg, located, newer_srcs, dup, C)      # (R3-05i)
        C.counts["samples_merged_into_a_newer_release_sample_by_id"] += info["samples_merged_into_a_newer_release_sample_by_id"]
        for f in located:
            # a feature all of whose samples are samples of the newer release, on one feature of it, and that has no interval of its own IS that
            # feature: no second site / feature is built, its rows become occurrences of it (as for a feature-id match above)
            xm = f.get("xmerge") or {}
            if not xm or f["key"] in dup or f["intervals"] or any(f["smp_ids"][sk] not in xm for sk in f["samples"]):
                continue
            sfs = {r_[0] for t_ in set(xm.values()) for r_ in con.execute("SELECT sf_id FROM sample WHERE sample_id=?", (t_,))}
            if len(sfs) == 1:
                dup[f["key"]] = {"sf_id": sfs.pop(), "covered": {}, "merge": dict(xm), "confidence": "certain",
                                 "evidence": ["every sample is a sample of a newer release of the database (same id, place and depth; R3-05i)"]}
                C.counts["features_of_an_older_release_attached_to_the_newer_release_feature_by_their_samples"] += 1
    if not located:
        info["status"] = "sample-level tables but no feature could be located (no coordinates in the package, bounding box too large)"
        C.counts["packages_not_loaded_unlocated"] += 1
        C.need("package could not be located", {"package": pkg.dirname, "title": pkg.eml["title"][:100], "detail": "no coordinate columns and a bounding box larger than the convention"})
        return info
    # ---- source -------------------------------------------------------------------------------------------------------------
    e = pkg.eml
    similar = same_title_sources(rn, pkg)
    if similar:
        info["sources_with_the_same_title_already_in_the_database"] = similar
        C.counts["packages_whose_title_is_in_the_citation_of_another_source"] += 1
    loaded_tabs = [t for t in plan.tables if t.kind in ("sample", "layer", "feature")]
    note = (f"{CUR['label']} package {pkg.dirname}. Loaded tables: " + "; ".join(sorted(t.label for t in loaded_tabs))[:900] + ". Not loaded: "
            + "; ".join(sorted(t.label for t in tables if t.kind == "other"))[:600]
            + (f". A source with this title is already in the database ({', '.join(similar)}): see the identity assertions of this package" if similar else ""))
    src, created = add_source(rn, comp, pkg.source_id, pkg.doi, citation_of(pkg), int(e["pub_date"][:4]) if (e["pub_date"] or "")[:4].isdigit() else None,
                              e["licence_code"], e["licence_note"], (pkg.dir / ("eml.xml" if comp == "adc" else "metadata.json")), note[:1900], handle=pkg_url(pkg) if not pkg.doi else None,
                              retrieved_on=retrieved, is_compilation=0)
    if not src:
        info["status"] = "source bundle rejected"
        return info
    C.source_ids.append(src)
    pkg.src = src
    info["source_id"] = src
    if hasattr(rn, "_title_index"):
        rn._title_index.append((src, _norm_title(pkg.eml.get("title"))))
    C.counts["sources_loaded_or_known"] += 1
    for k_, v_ in plan.counts.items():
        C.counts[k_] += v_
    info["status"] = "loaded" if not info.get("republication") else "republication of data already in the database: occurrences only (" + ", ".join(info.get("republication_of", [])[:3]) + ")"
    # ---- features in bundles ---------------------------------------------------------------------------------------------------
    located.sort(key=lambda f: f["label"])
    new_feats = []
    n_b = 0
    for k0 in range(0, len(located), FEATURES_PER_BUNDLE):
        chunk = located[k0:k0 + FEATURES_PER_BUNDLE]
        b = Bundle(f"adc_{pkg.short[:40]}_{k0 // FEATURES_PER_BUNDLE:03d}", f"ADC {pkg.dirname}: features {k0}-{k0 + len(chunk) - 1}", "adc_package",
                   ["built by hpc/repos_adapter.py (hpc/repos_adc.py)", "values, units and headers as given; unmapped columns stay verbatim in occurrence.extra_as_given",
                    "mass basis of gravimetric contents is established from the data or left unloaded"])
        chunk_feats = []
        for f in chunk:
            emit_feature(rn, b, plan, pkg, f, src, ftype, C, props_of, dup.get(f["key"]))
            if f["key"] not in dup:
                chunk_feats.append({"sf_id": f["fid"], "label_as_given": f["label"], "sf_type_code": ftype, "lat": f["loc"][0], "lon": f["loc"][1], "location_uncertainty_m": f["loc"][2]})
        ok = rn.load(comp, b.d["bundle_id"], b)
        n_b += 1
        if ok:
            new_feats += chunk_feats                                          # only features that are really in the database become match candidates
            for cf in chunk_feats:
                FEATURE_SRC[cf["sf_id"]].add(src)
        else:
            info["status"] = "a bundle was rejected"
    rn.index_features(new_feats, owner_order=(rn.matcher.cur_order if rn.matcher else None))
    info["features_loaded"] = len(located)
    info["feature_attribute_rows_without_samples_not_loaded"] = n_attr_only
    if n_attr_only:
        plan.skip("feature attribute row", n_attr_only, "feature has no sample or interval in the package")
    info["skipped"] = plan.skipped
    info["needs_person"] = plan.need
    for n in plan.need:
        C.need(n["what"], {k: v for k, v in n.items() if k != "what"} | {"package": pkg.dirname})
    for s in plan.skipped:
        C.skip(s["what"], s["count"], s["why"] + f" [{pkg.short}]")
    return info


ELEV_METRES = re.compile(r"^(m|meters?|metres?|m\.?a\.?s\.?l\.?|masl|mabovesealevel|mabovemeansealevel|mamsl)$")


def emit_feature(rn, b, plan, pkg, f, src, ftype, C, props_of, dupinfo=None):
    lat, lon, unc, acc, basis, crs, loc_note, fallback = f["loc"]
    coords = f"{f['lat_s']} {f['lon_s']}" if (f["lat_s"] and f["lon_s"] and not fallback) else None
    date = f.get("date_iso")
    region = ((pkg.eml.get("geo_descriptions") or [None])[0]) or None
    region_note = None
    if region and not fallback and ALASKA_RX.search(region) and not in_alaska(lat, lon):
        # (R3-05g) the package names Alaska, but this point lies outside it (Bylot Island, Ward Hunt Island, Kangerlussuaq): region from the coordinates
        landmark = next((v for _, v in site_values(f, plan, LANDMARK_COLS)), None)
        new_region = region_from_coords(lat, lon, landmark)
        if new_region:
            region_note = f"region from the coordinates and the site's landmark: the package's geographic description says {region!r}, but the point lies outside Alaska"
            region = new_region
            C.counts["features_whose_region_comes_from_the_coordinates_not_the_package"] += 1
    elev = f["elev_s"]
    sid, fid = f["sid"], f["fid"]
    if dupinfo:
        # this feature IS an existing sampling feature: no second site / feature / interval; its rows become occurrences of the existing feature
        fid = dupinfo["sf_id"]
        rn.ensure_known("sampling_feature", [fid])
        C.counts["features_that_are_an_existing_sampling_feature"] += 1
        if f["attr_rows"] or f["intervals"] or any(f["smp_ids"][sk] not in f.get("xmerge", {}) for sk in f["samples"]):
            expect_feature(C, src, fid, f"same feature as the existing one: {f['label']}")   # samples merged by id may all sit on other features
        for ar in f["attr_rows"][:2000]:
            add_occurrence(b, src, "sampling_feature", fid, ar["locator"], label=ar["label"], lat=ar["lat_s"] or None, lon=ar["lon_s"] or None, date=ar["date_s"] or None,
                           extra=ar["extra"] | ({"_carried_forward_from_previous_row": ar["carried"]} if ar["carried"] else {}),
                           note=f"same sampling feature as the existing one ({dupinfo['confidence']}: {'; '.join(dupinfo['evidence'])[:200]})")
        for iv in f["intervals"].values():
            for rrow in iv["rows"]:
                add_occurrence(b, src, "sampling_feature", fid, rrow["locator"] + " [interval row]", label=iv["label"] or iv["dtext"], date=rrow["date_s"] or None,
                               lat=rrow.get("lat_s") or None, lon=rrow.get("lon_s") or None, elev=rrow.get("elev_s") or None,
                               extra=rrow["extra"] | {"_interval_depth_as_given": iv["dtext"], "_interval_label_as_given": iv["label"]},
                               note="interval row of a feature that already exists in the database: kept verbatim, no second interval is built")
                C.counts["interval_rows_kept_as_occurrences_of_an_existing_feature"] += 1
    else:
        add_site_sf(b, site_id=sid, sf_id=fid, name=f["label"], lat=lat, lon=lon, acc=acc, unc=unc, basis=basis, coords=coords, crs=crs, sf_type=ftype, label=f["label"], region=region,
                    site_note="; ".join(x for x in (loc_note, f.get("rows_widen_note")) if x) or None, date_start=date,
                    surface_elevation_m=(float(elev) if elev and PLAIN.match(elev) and ELEV_METRES.match(_ukey(f.get("elev_unit"))) else None),
                    elevation_datum=(f"as given; unit '{f.get('elev_unit')}' from the table header / EML, datum not stated" if elev and PLAIN.match(elev) and ELEV_METRES.match(_ukey(f.get("elev_unit"))) else None),
                    note=(loc_note or "") + (f"; coordinates from {f['coord_from']}" if f["coord_from"] else "") + (f"; {f['coord_conflict']} rows give other coordinates (first kept)" if f["coord_conflict"] else "")
                    + (f"; {f['coord_refined']}" if f.get("coord_refined") else "") + (f"; {region_note}" if region_note else "") + (f"; {f['trunc_note']}" if f.get("trunc_note") else "")
                    + (f"; {f['rows_widen_note']}" if f.get("rows_widen_note") else "") + "".join(f"; {f[k_]}" for k_ in R5_FEATURE_NOTES if f.get(k_)))
        C.counts["features"] += 1
        if f.get("rows_widen_note"):
            C.counts["features_radius_widened_to_cover_their_rows_points"] += 1       # audit R4 (repository_493)
        if f["intervals"] or f["attr_rows"] or any(f["smp_ids"][sk] not in f.get("xmerge", {}) for sk in f["samples"]):
            expect_feature(C, src, fid, f"new feature {f['label']}")       # a feature whose samples all went to a newer release's sample has no row of this source
        if f["coord_conflict"]:
            b.qc("sampling_feature", fid, "adapter_coordinates_differ_between_rows", f"{f['coord_conflict']} rows of the package give coordinates other than the first ({f['lat_s']} {f['lon_s']}), which was used")
        if f.get("trunc_note"):
            C.counts["features_with_truncated_coordinates_radius_widened"] += 1
        if fallback and f.get("study_area_note"):
            b.qc("sampling_feature", fid, "adapter_location_study_area", loc_note)        # (source-complete review, 2026-10-27)
            C.counts["features_placed_at_their_study_area_point"] += 1
        elif fallback:
            b.qc("sampling_feature", fid, "adapter_location_fallback", loc_note)
            C.counts["features_placed_at_package_bbox_centre"] += 1
        if f.get("lon_fix"):
            b.qc("sampling_feature", fid, "adapter_longitude_sign", f["lon_fix"])
            C.counts["features_with_longitude_sign_or_range_corrected_from_header_or_bbox"] += 1
        if f.get("coord_doubt_note"):
            b.qc("sampling_feature", fid, "adapter_source_coordinates_wrong_or_unknown", f["coord_doubt_note"])
        if f.get("outside_bbox"):
            b.qc("sampling_feature", fid, "adapter_location_outside_package_bbox",
                 "the coordinates of the table put this feature more than 2 degrees outside the bounding box that the package's EML states: kept as given, check")
            C.counts["features_outside_the_package_bbox"] += 1
        for ar in f["attr_rows"][:2000]:
            # (R6 2026-10-29, repository_433) a depth row of a feature table (Healy AgeModels.csv: one age-model row per cm of core HLY21-5) belongs to
            # the sample at that depth when there is one; the other rows stay on the feature, with their depth said in the note
            sk_, dcm = attr_row_sample(f, ar)
            if sk_ is not None:
                add_occurrence(b, src, "sample", f["smp_ids"][sk_], ar["locator"], label=ar["label"], lat=ar["lat_s"] or None, lon=ar["lon_s"] or None,
                               date=ar["date_s"] or None, extra=ar["extra"] | ({"_carried_forward_from_previous_row": ar["carried"]} if ar["carried"] else {}),
                               note=f"row of a feature table at {dcm:g} cm, the depth of this sample (R6 2026-10-29)")
                C.counts["feature_table_depth_rows_attached_to_the_sample_at_their_depth"] += 1
                continue
            add_occurrence(b, src, "sampling_feature", fid, ar["locator"], label=ar["label"], lat=ar["lat_s"] or None, lon=ar["lon_s"] or None, date=ar["date_s"] or None,
                           extra=ar["extra"] | ({"_carried_forward_from_previous_row": ar["carried"]} if ar["carried"] else {}),
                           note=(f"row of a feature table at {dcm:g} cm; no sample of this source at that depth: it describes the feature (e.g. its age "
                                 f"model), not a sample (R6 2026-10-29)") if dcm is not None else None)
            C.counts["feature_attribute_rows_loaded"] += 1
    pf_absent = permafrost_absent(f, plan)                                # the site table says permafrost is absent at this site
    if pf_absent:
        C.counts["features_whose_site_says_permafrost_absent"] += 1
        frozen_rows = [x for x in list(f["intervals"].values()) + list(f["samples"].values()) if frozen_of(x["rows"])[0] == "frozen"]
        if frozen_rows:
            # (R3-05h) a site recorded without permafrost whose own log has a frozen layer is mixed evidence: not tagged, reported
            b.qc("sampling_feature", fid, "adapter_permafrost_absent_but_frozen_layer",
                 f"the site table says permafrost absent ({pf_absent}) but {len(frozen_rows)} layer(s) or sample(s) are logged frozen: not tagged out of scope")
            C.counts["features_permafrost_absent_but_a_layer_logged_frozen_not_tagged"] += 1
            pf_absent = None
    thaw = thaw_depth(f, plan)
    ftops = frozen_layer_tops(f)                                           # audit R4 (repository_423)
    # intervals
    for ik, iv in ({} if dupinfo else f["intervals"]).items():
        iid = f["int_ids"][ik]
        kind = "soil_horizon" if iv["horizon"] else ("cryostratigraphic_unit" if iv["cryo"] or re.search(r"cryostrat", iv.get("label_header") or "", re.I) else
                                                    ("lithological_unit" if iv["texture"] else "other"))
        fs, fs_txt = frozen_of(iv["rows"])
        fs_note = f"frozen state as given: {fs_txt}" if fs_txt else None
        if fs == "seasonal":
            fs, fs_note = None, f"{fs_note}: SF = seasonally frozen at sampling (seasonal frost, not permafrost)"
            C.counts["intervals_seasonally_frozen_SF_not_called_frozen"] += 1
        elif fs == "frozen":
            why_ = frost_contradiction(iv["rows"], iv["bottom"], iv["unit"], thaw, ftops)
            if why_:
                fs, fs_note = None, f"{fs_note}, but {why_}: frozen state not taken at face value"
                b.qc("interval", iid, "adapter_frozen_status_contradicted", f"{fs_txt} is contradicted: {why_}")
                C.counts["intervals_frost_status_F_contradicted"] += 1
        if fs is None and pf_absent:
            fs, fs_note = "unfrozen", f"permafrost absent at the site per the source ({pf_absent}); no frozen status of its own" + (f" ({fs_txt})" if fs_txt else "")
        if fs == "unfrozen":
            C.counts["intervals_unfrozen"] += 1
        b.add("interval", {"interval_id": iid, "sf_id": fid, "interval_kind": kind, "label_as_given": iv["label"], "description_as_given": iv["descr"], "cryostructure_as_given": iv["cryo"],
                           "texture_as_given": iv["texture"], "soil_horizon_as_given": iv["horizon"], "frozen_state": fs, "source_id": src, "source_locator": iv["rows"][0]["locator"],
                           "note": "interval described in the table; depth text as given: " + (iv["dtext"] or "(none)") + (f"; {fs_note}" if fs_note else "")})
        C.counts["intervals"] += 1
        C.expect["intervals"] += 1
        first_occ = None
        for rrow in iv["rows"]:
            oc = add_occurrence(b, src, "interval", iid, rrow["locator"], label=iv["label"] or iv["dtext"], date=rrow["date_s"] or None,
                                lat=rrow.get("lat_s") or None, lon=rrow.get("lon_s") or None, elev=rrow.get("elev_s") or None,
                                extra=rrow["extra"] | ({"_carried_forward_from_previous_row": rrow["carried"]} if rrow["carried"] else {}))
            first_occ = first_occ or oc
        if iv["top"] is not None and iv["bottom"] is not None and iv["unit"]:
            if add_depth(b, src, interval_id=iid, top=iv["top"], bottom=iv["bottom"], occ=first_occ, unit=iv["unit"]):
                C.counts["positions"] += 1
                if min(iv["top"], iv["bottom"]) < 0:
                    b.qc("interval", iid, "depth_negative_sign", f"depth text {iv['dtext']!r} holds a negative number: kept as written (a negative sign may mean 'below the surface'; not reinterpreted)")
                    C.counts["depth_positions_with_a_negative_value_as_written"] += 1
            else:
                b.qc("interval", iid, "position_order", f"interval depth text {iv['dtext']!r}: upper value below lower value or no usable unit; no position loaded")
        elif iv["dtext"]:
            C.counts["interval_depths_not_numeric_kept_verbatim"] += 1
            if EXCEL_DATE_DEPTH.match(iv["dtext"].strip()):
                C.counts["depth_texts_that_look_like_an_excel_date_conversion"] += 1
                b.qc("interval", iid, "depth_excel_date_conversion", f"depth text {iv['dtext']!r} looks like a spreadsheet date conversion of a depth range (e.g. '11-21' shown as '21-Nov'); "
                     "kept as given, no position loaded")
    # samples
    vocab = rn.vocab
    reg = LOADED_RELEASE_IDS.get(pkg.dirname)                             # a release of a database family: what it loads, for its older releases
    for sk, sm in f["samples"].items():
        smp = f["smp_ids"][sk]
        if reg is not None:
            for m in sm["meas"]:
                if getattr(m["tbl"], "release_type", None) and m.get("sid_raw"):
                    reg[m["tbl"].release_type][norm_id(m["sid_raw"])].add(m["spec"]["variable"])
        tgt = (dupinfo or {}).get("merge", {}).get(smp) or f.get("xmerge", {}).get(smp)
        merged = bool(tgt)
        if merged:
            # an older release's rows of a sample the newer release already holds (same id, same depth; same feature, or same place (R3-05i)): its other
            # variables go onto that sample
            smp = tgt
            C.counts["samples_of_an_older_release_merged_into_the_newer_release_sample"] += 1
            tsf = rn.con.execute("SELECT sf_id FROM sample WHERE sample_id=?", (tgt,)).fetchone()
            if tsf:
                expect_feature(C, src, tsf[0], f"merged sample {sm['label']} of {f['label']} -> {tgt}")                              # the occurrences of this source sit on the newer release's feature
        if dupinfo and smp in dupinfo["covered"]:
            osid = dupinfo["covered"][smp]                              # this sample is already in the database (same depth interval, all variables, agreeing values)
            lab_ = sm["label"] or f"{f['label']} {sm['dtext']}".strip()
            for rrow in sm["rows"]:
                add_occurrence(b, src, "sample", osid, rrow["locator"], label=lab_, lat=rrow["lat_s"] or None, lon=rrow["lon_s"] or None, elev=rrow.get("elev_s") or None, date=rrow["date_s"] or None,
                               extra=rrow["extra"] | ({"_carried_forward_from_previous_row": rrow["carried"]} if rrow["carried"] else {}),
                               note="the same sample as the existing one: depth interval, variables and values agree; only this occurrence is added, no second sample")
            C.counts["samples_already_in_the_database_not_loaded_twice"] += 1
            if (src, osid) not in MERGED_PAIRS:
                C.expect["samples"] += 1
            MERGED_PAIRS.add((src, osid))
            continue
        sfs, sfs_txt = frozen_of(sm["rows"])
        contra = frost_contradiction(sm["rows"], sm["bottom"], sm["unit"], thaw, ftops) if sfs == "frozen" else None
        unfrozen_why = (f"permafrost absent at the site per the source ({pf_absent})" if pf_absent else
                        (f"frozen status as given: {sfs_txt}" if sfs == "unfrozen" else
                         (f"{sfs_txt} = seasonally frozen (seasonal frost, not permafrost)" if sfs == "seasonal" else
                          (f"{sfs_txt} contradicted: {contra}" if contra else None))))
        strat = strat_of_sample(plan, sm, f)                               # (verification round 6, 2026-10-29) the feature: its layers by depth
        mat, rule, mat_given = sample_material(pkg, sm, f, unfrozen_why, strat)
        o18 = o18_ice_layer(plan, f, sm) if mat != "MAT_ICE" else None    # (R5, batch 2)
        if o18:
            mat, rule = "MAT_ICE", o18
            C.counts["o18_samples_of_an_ice_layer_coded_ice"] += 1
        ice = strat[1] if (mat == "MAT_ICE" and strat and strat[0] == "MAT_ICE" and strat[1]) else {}
        if mat == "MAT_ICE" and not ice and mat_given and not (strat and strat[0] == "MAT_ICE"):
            ice = ice_of_type(mat_given)                                   # the sample type of an ice sample ('wdg-ice-Hol')
        if strat and mat == strat[0]:
            C.counts[f"samples_material_from_the_row_texture_or_cryostratigraphy:{mat}"] += 1
        if ice:
            C.counts[f"ice_samples_with_ice_form:{ice['ice_form_code']}"] += 1
        if contra:
            C.counts["samples_frost_status_F_contradicted"] += 1
        if sfs == "seasonal":
            C.counts["samples_seasonally_frozen_SF_not_called_frozen"] += 1
        label = sm["label"] or (f"{f['label']} {sm['dtext']}".strip() if sm["dtext"].strip("|") else f"{f['label']} (row)")
        cdate = sm.get("date_iso")
        snote = f"material: {rule} (adapter rule); sample key: {sk}" + ("; depth text: " + sm["dtext"] if sm["dtext"].strip("|") else "")
        if sfs_txt:
            snote += f"; frozen state as given: {sfs_txt}" + (f" (= {'seasonally frozen' if sfs == 'seasonal' else sfs})" if sfs else "")
        if contra:
            snote += f"; frozen state not taken at face value: {contra}"
        if sm.get("merged_layer"):
            snote += f"; one physical sample with the {sm['merged_layer']} (same id, overlapping depth; R3-05i)"
        if sm.get("merged_lab"):
            snote += f"; one physical sample with the {'; '.join(sm['merged_lab'])} (same id and depth; R3-05i)"
        if sm.get("date_note"):
            snote += f"; collection date: {sm['date_note']}"
        if sm.get("pretreat"):
            label += f" (pre-treatment {sm['pretreat']})"                  # (R5) the treated aliquot of a depth analysed twice
        if colville_under_water(f):
            # (source-complete review, 2026-10-27, repository_004; decision of the authors, 2026-10-27 D) Colville Delta cores taken under coastal water or on the active tidal flat, like Elson Lagoon
            snote += f"; [scope:out:marine: Colville Delta core taken under coastal water or on the active tidal flat ({colville_under_water(f)}; PI 2026-10-27, D)]"
            C.counts["samples_of_colville_delta_cores_under_coastal_water_tagged_out"] += 1
        if pf_absent:
            # the central scope step reads this tag (coding assistant, 2026-10-16): the sample leaves the permafrost counts, nothing is deleted
            snote += f"; frozen state: unfrozen (permafrost absent at the site) [scope:out:other: permafrost absent per source ({pf_absent})]"
            C.counts["samples_tagged_permafrost_absent_per_source"] += 1
        if mat == "MAT_WATER_REF":
            C.counts["samples_reference_water"] += 1
        # (source-complete review, 2026-10-27; decision of the authors, 2026-10-27 A, as corrected) the frost status the source gives per sample (FrozenStatus F / U / SF) is the sample's
        # frozen_state (physical_status is the curation state and stays 'unknown'): F -> frozen unless contradicted, U -> unfrozen, SF (seasonal frost)
        # and contradicted F -> unknown; the cell stays verbatim in frozen_state_as_given
        fz = None
        if sfs_txt:
            fz = "unfrozen" if sfs == "unfrozen" else ("frozen" if sfs == "frozen" and not contra else "unknown")
            C.counts[f"samples_frozen_state_from_the_source:{fz}"] += 1
        if not merged:
            b.add("sample", {"sample_id": smp, "label": label, "sf_id": fid, "interval_id": (f["int_ids"].get(f["link"].get(sk)) if (f["link"].get(sk) and not dupinfo) else None),
                             "sample_kind": "field_sample", "material_type_code": mat, "material_as_given": mat_given, "physical_status": "unknown",
                             "frozen_state": fz, "frozen_state_as_given": sfs_txt[:300] if sfs_txt else None,
                             "existence_evidence": "listed_in_dataset", "collection_date": cdate, "note": snote, **ice})
            C.counts["samples"] += 1
            if contra:
                b.qc("sample", smp, "adapter_frozen_status_contradicted", f"{sfs_txt} is contradicted: {contra}; not called a frozen sample")
        else:
            rn.ensure_known("sample", [smp])
        if not merged or (src, smp) not in MERGED_PAIRS:                 # reconciliation counts (source, sample) pairs: two rows merged into one sample count once
            C.expect["samples"] += 1
        if merged:
            MERGED_PAIRS.add((src, smp))
        # values not loaded as measurements: a layer copy of a variable the lab sample measures, and (R3-05i) a value of a merged sample that the newer
        # release already holds (same variable, same value): their cells stay verbatim in the occurrence of their row
        lab_raw = defaultdict(list)
        for m in sm["meas"]:
            if not m.get("layer"):
                lab_raw[m["var"]].append(m["raw"])
        moist_rows = {(id(m["tbl"]), m["i"]) for m in sm["meas"] if m["var"] in ("water_content_volumetric", "water_content_gravimetric_dry",
                                                                                 "water_content_gravimetric_wet", "water_content_unspecified")}
        have_vals = defaultdict(list)
        if merged:
            for v_, vag_ in rn.con.execute("SELECT variable_code, value_as_given FROM measurement WHERE sample_id=? AND source_id<>?", (smp, src)):
                have_vals[v_].append(vag_)
        seen_pre = set()
        for m in sm["meas"]:
            m.pop("skip", None)
            vkey = (m["var"], m["header"], m["raw"].strip(), m["unit"])
            if vkey in seen_pre:
                m["skip"] = "repeat"                                       # the same sample on another row (e.g. a sample spanning two units)
            elif m.get("layer") and lab_raw.get(m["var"]):
                # the lab value of the sample exists: the layer value (TC_lyr_pct, OC_lyr_pct 49.00 beside OC_pct 49.28; source-complete review, 2026-10-27, repository_004:
                # also when the rounded layer copy differs from it) is not a second measurement
                m["skip"] = "layer"
            elif m.get("layer") and merged and m["var"] in have_vals:
                m["skip"] = "layer"                                        # (SC) the newer release holds the lab value of the merged sample
            elif (m["var"] == "ice_content_volumetric" and L.norm_key(m["header"]) == "icevolpct" and fnumber(m["raw"]) == 0
                  and (id(m["tbl"]), m["i"]) not in moist_rows):
                # (source-complete review, 2026-10-27, repository_008) Ice_volpct = Moist_volpct x 1.09: a 0 on a row without any moisture value is a placeholder
                # (CAHA-T1-09c-183v: WtWater_g 0, DataQual 'moist vol missing')
                m["skip"] = "placeholder"
            elif m["var"] in have_vals:
                if any(_same_value(m["raw"], v_) for v_ in have_vals[m["var"]]):
                    m["skip"] = "same"
                else:
                    m["other_release"] = have_vals[m["var"]][:3]
            seen_pre.add(vkey)
            if m.get("skip"):
                rr_ = next((rr for rr in sm["rows"] if rr["tbl"] is m["tbl"] and rr["i"] == m["i"]), None)
                if rr_ is not None:
                    rr_["extra"].setdefault(m["header"], m["raw"])
        first_occ = None
        for rrow in sm["rows"]:
            oc = add_occurrence(b, src, "sample", smp, rrow["locator"], label=label, lat=rrow["lat_s"] or None, lon=rrow["lon_s"] or None, elev=rrow.get("elev_s") or None, date=rrow["date_s"] or None,
                                extra=rrow["extra"] | ({"_carried_forward_from_previous_row": rrow["carried"]} if rrow["carried"] else {}))
            first_occ = first_occ or oc
        if sm["label"]:
            add_alt_id(b, "sample", smp, "adc_sample_label", sm["label"], pkg.dirname)
        if merged and sm["unit"] and sm["top"] is not None and sm["bottom"] is not None and \
                rn.con.execute("SELECT 1 FROM position WHERE sample_id=? AND top IS NOT NULL", (smp,)).fetchone() is None:
            # the newer release gives one end only (its chemistry table has no DepthTop): this release's top and bottom complete it
            if add_depth(b, src, sample_id=smp, top=sm["top"], bottom=sm["bottom"], occ=first_occ, unit=sm["unit"],
                         note="top and bottom from this older release of the database: the newer release gives one end only"):
                C.counts["merged_samples_whose_depth_the_older_release_completes"] += 1
        # depth position (a merged sample keeps the position of the newer release)
        if not merged and sm["unit"] and (sm["top"] is not None or sm["bottom"] is not None or sm["value"] is not None):
            ok = add_depth(b, src, sample_id=smp, top=sm["top"], bottom=sm["bottom"], value=sm["value"], occ=first_occ, unit=sm["unit"],
                           note=sm["how"], basis=sm.get("pos_basis") or "as_given", derivation=sm.get("pos_deriv"))
            if ok:
                C.counts["positions"] += 1
                if any(x is not None and x < 0 for x in (sm["top"], sm["bottom"], sm["value"])):
                    b.qc("sample", smp, "depth_negative_sign", f"depth text {sm['dtext']!r} holds a negative number: kept as written (a negative sign may mean 'below the surface'; not reinterpreted)")
                    C.counts["depth_positions_with_a_negative_value_as_written"] += 1
            else:
                b.qc("sample", smp, "position_order", f"depth text {sm['dtext']!r}: upper value below lower value; no position loaded (the text is in the occurrence)")
                C.counts["depth_not_loaded_top_gt_bottom"] += 1
        elif sm["dtext"].strip("|") and not merged:
            C.counts["depth_without_unit_not_loaded"] += 1
        if sm["dtext"].strip("|") and sm["top"] is None and sm["bottom"] is None and sm["value"] is None:
            C.counts["sample_depths_not_numeric_kept_verbatim"] += 1
            if EXCEL_DATE_DEPTH.match(sm["dtext"].strip()):
                C.counts["depth_texts_that_look_like_an_excel_date_conversion"] += 1
                b.qc("sample", smp, "depth_excel_date_conversion", f"depth text {sm['dtext']!r} looks like a spreadsheet date conversion of a depth range; kept as given, no position loaded")
        # measurements
        for m in sm["meas"]:
            var = m["var"]
            if m.get("skip") == "repeat":
                C.counts["repeated_values_of_one_sample_not_loaded_twice"] += 1
                continue
            if m.get("skip") == "layer":
                C.counts["layer_values_not_loaded_the_lab_value_of_the_sample_exists"] += 1   # TC_lyr_pct beside TotalC_pct: the same value again
                continue
            if m.get("skip") == "same":
                C.counts["values_of_a_merged_sample_that_the_newer_release_holds_not_loaded_twice"] += 1      # (R3-05i)
                continue
            if m.get("skip") == "placeholder":
                C.counts["ice_volpct_zero_without_moisture_placeholder_not_loaded"] += 1      # (source-complete review, 2026-10-27)
                continue
            if var not in vocab.get("variable", set()):
                C.counts[f"variable_not_in_vocabulary:{var}"] += 1
                continue
            pv = parse.parse_value(m["raw"])
            if pv["value_num"] is None and pv["censoring"] == "none" and not PCT_SUFFIX.match(m["raw"].strip()) and not m.get("age"):
                C.counts["non_numeric_values_in_variable_columns_kept_verbatim"] += 1
                continue
            note, derived, derivation = m["note"], 0, None
            if (m.get("spec") or {}).get("derivation"):                    # (R5) a hand-made override says the column is derived (Healy age-model ages)
                derived, derivation = 1, m["spec"]["derivation"]
            if m.get("layer"):
                derived, derivation = 1, f"layer value of the stratigraphy table, not a measurement of this sample alone; EML: {m.get('layer_def') or '(no definition)'}"
                C.counts["layer_values_loaded_no_lab_value_of_the_sample"] += 1
            doubt = bool(m.get("qual_bad")) or bool(m.get("dens_doubt"))
            if m.get("gap"):
                # (R3-05b) a class average or another sample's value assigned to this layer by the source: derived, questionable
                derived, doubt = 1, True
                derivation = "; ".join(x for x in (derivation, "gap-filled by the source: " + "; ".join(t for _, t in m["gap"])) if x)
                C.counts[f"values_gap_filled_by_the_source_derived_questionable:{m['gap'][0][0]}"] += 1
            if m.get("layer") and m.get("frag") and m["frag"] > 0 and var in CHEM_QUAL_VARS:
                derivation = (derivation or "") + (f"; coarse fragments: the source adjusts layer values for coarse fragments (lab value x (1 - FragPct/100)), "
                                                   f"FragPct = {m['frag']:g} %: the value can lie below the lab value of the sample (not applied to every column)")
                C.counts["layer_values_diluted_for_coarse_fragments"] += 1
            if var == "ice_content_volumetric" and (L.norm_key(m["header"]) == "icevolpct" or "1.09" in (m.get("layer_def") or "")) and (sfs in ("unfrozen", "seasonal") or contra):
                # (R3-05c) Ice_volpct = Moist_volpct x 1.09 (field description): on a sample that was not frozen it is a computed ice equivalent
                derived, doubt = 1, True
                derivation = "; ".join(x for x in (derivation, f"computed by the source as volumetric moisture x 1.09 ('{m['header']}': {m.get('layer_def') or 'field description'}); "
                                                               f"the sample was not frozen ({unfrozen_why}): an ice equivalent of the water content, not an observed ice content") if x)
                C.counts["ice_volpct_on_samples_not_frozen_derived_questionable"] += 1
            if var == "ph_sediment" and mat in ICE_WATER_MATS:
                # (R5, batch 2/9, repository_454/285) the pH of an ice or water sample is that of its (melt) water
                var = "ph_water"
                note = ((note + "; ") if note else "") + f"pH of a {mat} sample: the pH of its (melt) water, not of a sediment suspension (R5)"
                C.counts["ph_of_ice_or_water_samples_stored_as_ph_water"] += 1
            if var == "dry_bulk_density" and mat == "MAT_ICE":
                # (R5, batch 18, repository_344: Jago JG-WTC1 DBD 1.0 on wedge ice) pure ice has no dry solids to weigh
                doubt = True
                note = ((note + "; ") if note else "") + ("a dry bulk density on a pure-ice sample: ice has almost no dry solids, so a value near 1 g/cm3 is "
                                                          "the ice itself (or a placeholder), not a dry density of sediment (R5)")
                C.counts["dry_bulk_density_on_ice_samples_questionable"] += 1
            if var in ("dry_bulk_density", "wet_bulk_density", "bulk_density_unspecified") and (fnumber(m["raw"]) or 0) > 0 and whole_density_column(m["tbl"], m["j"]):
                # (R6 2026-10-29, repository_369) Jago 2022 DensDry_gcm3 printed as integers (81 x '1', 4 x '2'): value kept, flagged; the row's own
                # moistures give the density (volumetric / gravimetric dry water content = dry density in g/cm3)
                doubt = True
                same_row = {x["var"]: fnumber(x["raw"]) for x in sm["meas"] if x["tbl"] is m["tbl"] and x["i"] == m["i"]}
                wv, wg = same_row.get("water_content_volumetric"), same_row.get("water_content_gravimetric_dry")
                est_ = f"; the row's Moist_volpct / Moist_wtpct gives {wv / wg:.2f} g/cm3" if (wv and wg and var == "dry_bulk_density") else ""
                note = ((note + "; ") if note else "") + (f"'{m['header']}' holds only whole numbers (0 / 1 / 2) in this table: the density is rounded to an "
                                                          f"integer by the source (the true value lies within +/-0.5 g/cm3){est_} (R6 2026-10-29)")
                C.counts["densities_of_a_whole_number_column_questionable"] += 1
            if m.get("est"):
                # (source-complete review, 2026-10-27, repository_004) MoistMethod / DensMethod name an estimate: derived and questionable, not a measurement
                derived, doubt = 1, True
                derivation = "; ".join(x for x in (derivation, m["est"]) if x)
                C.counts[f"values_estimated_by_the_source_method_derived_questionable:{var}"] += 1
            if var == "total_sulfur" and (fnumber(m["raw"]) or 0) >= 50:
                # (source-complete review, 2026-10-27, repository_003) TotalS 96 / 99 % beside mg/kg columns of the 2023 CSU rows: almost surely mg/kg
                doubt = True
                note = ((note + "; ") if note else "") + "total sulfur of 50 % or more is impossible for a soil: probably mg/kg printed in a % column (SC 2026-10-27)"
                C.counts["total_sulfur_50_pct_or_more_questionable"] += 1
            if var == "d13c_toc" and (fnumber(m["raw"]) if fnumber(m["raw"]) is not None else -99) > -12:
                # (source-complete review, 2026-10-27, repository_004) -3.98 / -6.24 permil 'N MEASURED' on soil organic carbon: implausible (organic matter -20 to -32)
                doubt = True
                note = ((note + "; ") if note else "") + "d13C above -12 permil is implausible for organic carbon (SC 2026-10-27)"
                C.counts["d13c_toc_above_minus_12_questionable"] += 1
            if m.get("qual_notes"):
                note = ((note + "; ") if note else "") + "source quality / data type: " + ", ".join(m["qual_notes"])
            if m.get("other_release"):
                note = ((note + "; ") if note else "") + f"another release of the database gives {', '.join(m['other_release'])} for this sample (R3-05i)"
                C.counts["values_of_a_merged_sample_that_differ_from_the_newer_release"] += 1
            row = add_measurement(b, src, subj=("sample_id", smp), var=var, given=m["header"], raw=m["raw"], unit=m["unit"], locator=m["locator"],
                                  loc=f"row {m['i'] + 1}", occ=first_occ, canon=rn.canon.get(var), note=note, derived=derived, derivation=derivation,
                                  flag="questionable" if doubt else "unchecked")
            if row is None:
                C.counts["duplicate_measurement_rows_dropped_in_bundle"] += 1
                continue
            if m.get("qual_bad"):
                C.counts["values_questionable_by_the_source_quality_flag"] += 1
            if m.get("age") and row["value_num"] is None and row["censoring"] == "none" and MODERN_TEXT.search(m["raw"]):
                # '>Mod', '>Modern', 'Modern': F14C >= 1, the conventional age is younger than 1950 (below 0 yr BP)
                row["censoring"], row["detection_limit"] = "lt", 0.0
                row["qc_note"] = ((row["qc_note"] + "; ") if row["qc_note"] else "") + "modern carbon: conventional age below 0 yr BP (censoring lt 0); no numeric age"
            if m.get("age"):
                C.counts[f"radiocarbon_age_from_agetext:censoring_{row['censoring']}"] += 1
            if var in CHEM_QUAL_VARS and row["value_num"] == 0 and row["censoring"] == "none" and whole_number_column(f, m["header"]):
                # (R5, batch 5/25, repository_427) Alaska OC_lyr_pct 0.00 in a column printed as whole numbers: a value below 0.5, not zero
                row.update({"value_num": None, "value_norm": None, "censoring": "lt", "detection_limit": 0.5})
                row["qc_note"] = ((row["qc_note"] + "; ") if row["qc_note"] else "") + (f"'{m['header']}' is printed as whole numbers on this site: 0.00 means "
                                                                                       "below 0.5 (censored lt 0.5), not zero (R5)")
                C.counts["zeros_of_whole_number_carbon_columns_censored_lt_0.5"] += 1
            C.counts["measurements"] += 1
            C.expect["measurements"] += 1
            C.counts[f"var:{var}"] += 1
            flags = plausibility(var, row["value_num"])
            if flags:
                row["qc_flag"] = "questionable"
                row["qc_note"] = (row["qc_note"] + "; " if row["qc_note"] else "") + "; ".join(t for _, t in flags) + "; value kept as given"
                for code, _ in flags:
                    C.flags[f"{var}:{code}"] += 1
            if not (m.get("age") or {}).get("assigned"):                    # (SC) the lab age is a part of the AgeText cell: not re-read cell for cell
                rn.consider_spot(CUR["comp"], (row["measurement_id"], m["tbl"].fname, m["tbl"].sheet, m["i"], (m["age"] or {}).get("jtext", m["j"]) if m.get("age") else m["j"],
                                               m["raw"].strip(), m["unit"], var, m["header"],
                                               (pkg.path_of(m["tbl"].fname).parent if hasattr(pkg, "path_of") else pkg.dir).as_posix()))   # (2026-11-07) a hand transcription is re-read from its own folder
    # identity assertions (a feature that IS an existing one needs none)
    if f["key"] in props_of and not dupinfo:
        new, props = props_of[f["key"]]
        xm = f.get("xmerge", {})
        if xm:                                                         # (R3-05i) a merged sample is the newer release's sample: no assertion of its own
            props = [dict(p_, pairs=[q for q in p_["pairs"] if q[0] not in xm],
                          fingerprint=[p_["fingerprint"][k_] if k_ < len(p_["fingerprint"]) else None for k_, q in enumerate(p_["pairs"]) if q[0] not in xm])
                     for p_ in props]
        identity_rows(rn, b, CUR["comp"], new, props)
        C.counts["features_with_identity_assertion"] += 1


# =====================================================================================================================
# the repository
# =====================================================================================================================
TABLE_ROWS, COLUMN_ROWS, UNLOCATED_ROWS = [], [], []


def retrieved_dates(base):
    out = {}
    mp = Path(base) / "manifest.csv"
    if mp.exists():
        for r in csv.DictReader(open(mp, encoding="utf-8", newline="")):
            d = r["file"].split("/")[0]
            t = (r.get("retrieved_utc") or "")[:10]
            if t and (d not in out or t < out[d]):
                out[d] = t
    return out


def package_order(pkgs):
    def prio(p):
        e = p.eml or {}
        kan = bool(KANEVSKIY.search(" ".join(c["surname"] for c in e.get("creators", [])) + " " + e.get("title", "")))
        year = int(((e.get("pub_date") or "0")[:4]) or 0) if (e.get("pub_date") or "0")[:4].isdigit() else 0
        return (0 if kan else 1, -year, p.dirname)
    return sorted(pkgs, key=prio)


def record_tables(pkg, tables):
    for t in tables:
        TABLE_ROWS.append({"package": pkg.dirname, "table": t.label, "kind": t.kind, "reason": t.reason, "data_rows": len(getattr(t, "data_rows", [])), "columns": len(t.cols),
                           "header_row": (t.layout or {}).get("header_idx"), "layout": (t.layout or {}).get("how"),
                           "variables": " ".join(sorted({s["variable"] for s in t.specs.values() if s["role"] == "variable"})) if t.specs else ""})
        if t.kind in ("sample", "layer", "feature") or (t.specs and any(s["role"] in ("feature", "depth", "depth_top", "sample") for s in t.specs.values())):
            for c in t.cols:
                s = t.specs[c["index"]]
                COLUMN_ROWS.append({"table_key": t.key, "table_kind": t.kind, "col": c["index"], "header": c["name"], "role": s["role"], "variable": s.get("variable") or "",
                                    "unit": s.get("unit") or "", "unit_from": s.get("unit_src") or "", "decided_by": s.get("by"), "confidence": s.get("confidence"),
                                    "evidence": "; ".join(s.get("evidence", []))[:200], "n_nonempty": c["n_nonempty"], "n_numeric": c["n_numeric"], "vmin": c["vmin"], "vmax": c["vmax"],
                                    "examples": " | ".join(c["examples"][:3])[:100], "eml_unit": c.get("unit_eml") or "", "eml_definition": (c.get("definition") or "")[:120],
                                    "llm_rejected": json.dumps(s.get("llm_rejected")) if s.get("llm_rejected") else ""})


def write_csvs(C):
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows in ((f"repos_{CUR['comp']}_tables.csv", TABLE_ROWS), (f"repos_{CUR['comp']}_columns.csv", COLUMN_ROWS), (f"repos_{CUR['comp']}_unlocated_features.csv", UNLOCATED_ROWS)):
        if rows:
            with open(OUT / name, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
    # columns of sample / layer tables that no layer mapped, by normalised header: the list a person (or the LLM job) works through
    agg = defaultdict(lambda: {"tables": 0, "numeric": 0, "units": Counter(), "example": "", "packages": set()})
    for r in COLUMN_ROWS:
        if r["table_kind"] in ("sample", "layer") and r["role"] == "extra" and r["confidence"] == "none" and r["n_numeric"] >= 3:
            k = L.norm_key(M.split_header_unit(r["header"])[0])[:50] or r["header"]
            a = agg[k]
            a["tables"] += 1
            a["numeric"] += r["n_numeric"]
            a["units"][r["unit"] or "(none)"] += 1
            a["example"] = a["example"] or r["header"]
            a["packages"].add(r["table_key"].split("/")[0])
    rows = [{"column_key": k, "example_header": a["example"], "tables": a["tables"], "numeric_values": a["numeric"], "packages": len(a["packages"]),
             "units": "; ".join(f"{u} x{n}" for u, n in a["units"].most_common(3))} for k, a in sorted(agg.items(), key=lambda kv: -kv[1]["numeric"])]
    if rows:
        with open(OUT / f"repos_{CUR['comp']}_unmapped_columns.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    C.extra["unmapped_numeric_columns_distinct"] = len(rows)
    C.extra["unmapped_numeric_columns_top"] = [f"{r['example_header']} ({r['numeric_values']} values, {r['tables']} tables, unit {r['units']})" for r in rows[:25]]
    C.need("columns of sample-level tables without a variable in slot_variable.csv", {
        "count_distinct": len(rows), "list": f"hpc/out/repos_{CUR['comp']}_unmapped_columns.csv",
        "top": C.extra["unmapped_numeric_columns_top"][:12],
        "detail": "they stay verbatim in occurrence.extra_as_given; add overrides to hpc/repos_colmap_overrides.json or run hpc/jobs/repos_colmap.sbatch (LLM proposals)"})


def run(rn, limit=0, only="", repo="adc", skip=""):
    CUR.update({k: v for k, v in REPOS[repo].items() if k != "cls"})
    PkgCls = REPOS[repo]["cls"]
    C = rn.ctx(CUR["comp"])
    base = RAW / CUR["dirname"]
    if not base.is_dir():
        raise FileNotFoundError(f"{base}")
    del TABLE_ROWS[:], COLUMN_ROWS[:], UNLOCATED_ROWS[:], SAME_ID_ROWS[:]
    EXPECT_SF.clear()
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir() and not d.startswith("_"))
    allp = package_order([PkgCls(d, base).load() for d in dirs])             # the order of the whole repository: a package is compared with the ones before it only
    if only:
        ends = [x.strip() for x in only.split(",") if x.strip()]
        dirs = [d for d in dirs if any(d.endswith(e) for e in ends)]
    if skip:
        gone = [x.strip() for x in skip.split(",") if x.strip()]
        dirs = [d for d in dirs if not any(d.endswith(e) for e in gone)]
    pkgs = [p for p in allp if p.dirname in set(dirs)]
    cur_of, adc_pos = {}, {}
    for i, p in enumerate(allp):
        row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi) = lower(?)", (p.doi,)).fetchone() if p.doi else None
        sid = row[0] if row else p.source_id                                   # add_source: an existing source with the same DOI wins
        if repo == "adc":
            cur_of[p.dirname] = i
            if sid.startswith("src:adc:"):
                adc_pos[sid] = i
        else:
            cur_of[p.dirname] = order_of_source(f"src:{CUR['comp']}:x")
    if rn.matcher:
        rn.matcher.set_order(lambda s: order_of_source(s, adc_pos))
    ret = retrieved_dates(base)
    overrides = M.load_overrides()
    llm = M.load_llm_cache(CUR["comp"])
    C.read["package_dirs"] = len(dirs)
    C.extra["llm_proposals_cached"] = len(llm)
    C.extra["overrides_tables"] = len(overrides)
    infos = []
    errors = {}
    for pkg in lim(pkgs, limit):
        t1 = time.time()
        if rn.matcher:
            rn.matcher.cur_order = cur_of.get(pkg.dirname)
        try:
            info = process_package(rn, pkg, overrides, llm, C, ret.get(pkg.dirname))
        except Exception as e:                                           # one broken package must not stop the others
            import traceback
            errors[pkg.dirname] = f"{type(e).__name__}: {e}"[:300]
            print("ADC package failed:", pkg.dirname, traceback.format_exc()[-1500:], flush=True)
            info = {"package": pkg.dirname, "status": f"FAILED {errors[pkg.dirname]}", "sample_level": False}
        info["seconds"] = round(time.time() - t1, 1)
        if repo == "adc" or pkg.files or info.get("sample_level"):             # NCDC / NSIDC list only the datasets that have data files
            infos.append(info)
        else:
            C.counts["datasets_without_data_files"] += 1
    if rn.matcher:
        rn.matcher.cur_order = None
    write_csvs(C)
    if SAME_ID_ROWS:                                                     # (R3-05i) same sample id, kept apart, and why
        with open(OUT / f"repos_{CUR['comp']}_same_id_kept_apart.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(SAME_ID_ROWS[0].keys()))
            w.writeheader()
            w.writerows(SAME_ID_ROWS)
    C.extra["samples_with_the_id_of_another_sample_kept_apart"] = len(SAME_ID_ROWS)
    C.extra["package_errors"] = errors
    for i in infos:
        i["table_kinds"] = dict(Counter(t["kind"] for t in i.pop("tables", [])))
    C.extra["packages"] = infos
    st = Counter(i["status"].split(":")[0] if i.get("status") else "?" for i in infos)
    C.extra["packages_by_status"] = dict(st)
    C.read["packages_seen"] = len(infos)
    C.read["packages_with_eml"] = sum(1 for p in pkgs if p.eml)
    C.read["packages_with_tabular_files"] = sum(1 for p in pkgs if p.files)
    C.read["tabular_files"] = sum(len(p.files) for p in pkgs)
    C.read["tables_incl_sheets"] = C.counts["tables_seen"]
    C.extra["sample_level_packages"] = sum(1 for i in infos if i.get("sample_level"))
    C.extra["not_sample_level_packages"] = sum(1 for i in infos if not i.get("sample_level"))
    C.extra["sample_level"] = {"packages_with_a_sample_level_table": C.extra["sample_level_packages"], "packages_not_sample_level": C.extra["not_sample_level_packages"],
                               "of_which_no_tabular_file_on_disk": sum(1 for i in infos if i.get("status") == "no tabular data file on disk"),
                               "of_which_sample_level_but_not_locatable": sum(1 for i in infos if (i.get("status") or "").startswith("sample-level tables but no feature")),
                               "tables_by_kind": {k.replace("tables_kind_", ""): v for k, v in C.counts.items() if k.startswith("tables_kind_")},
                               "rule": "a table is sample-level when a column maps to a variable of slot_variable.csv and the table is not a time series; see repos_adc_tables.csv for every table and the reason"}
    C.extra["tables_by_kind"] = {k.replace("tables_kind_", ""): v for k, v in C.counts.items() if k.startswith("tables_kind_")}
    C.extra["packages_loaded"] = [i["package"] for i in infos if i.get("status") == "loaded"]
    C.extra["packages_that_republish_data_already_in_the_database"] = {i["package"]: i.get("republication_of") for i in infos if i.get("republication")}
    # reconciliation: what was built against what is in the database for the sources of this repository
    q = lambda s, *a: rn.con.execute(s, a).fetchone()[0]
    srcs = [i["source_id"] for i in infos if i.get("source_id")]
    ph = ",".join("?" * len(srcs)) or "''"
    if srcs:
        # a sample or feature that an earlier package of the repository (another version of the same data) already holds gets only an occurrence of the later source:
        # it counts once per (source, entity) pair, new or reused
        in_s = q(f"SELECT COUNT(*) FROM (SELECT DISTINCT source_id, entity_id FROM occurrence WHERE entity_kind='sample' AND source_id IN ({ph}))", *srcs)
        in_i = q(f"SELECT COUNT(*) FROM interval WHERE source_id IN ({ph})", *srcs)
        in_m = q(f"SELECT COUNT(*) FROM measurement WHERE source_id IN ({ph})", *srcs)
        in_f = q(f"SELECT COUNT(*) FROM (SELECT source_id, sf_id FROM interval WHERE source_id IN ({ph}) "
                 f"UNION SELECT o.source_id, s.sf_id FROM sample s JOIN occurrence o ON o.entity_id=s.sample_id AND o.entity_kind='sample' WHERE o.source_id IN ({ph}) "
                 f"UNION SELECT source_id, entity_id FROM occurrence WHERE entity_kind='sampling_feature' AND source_id IN ({ph}))", *srcs, *srcs, *srcs)
        db_pairs = set(rn.con.execute(f"SELECT source_id, sf_id FROM interval WHERE source_id IN ({ph}) "
                                      f"UNION SELECT o.source_id, s.sf_id FROM sample s JOIN occurrence o ON o.entity_id=s.sample_id AND o.entity_kind='sample' WHERE o.source_id IN ({ph}) "
                                      f"UNION SELECT source_id, entity_id FROM occurrence WHERE entity_kind='sampling_feature' AND source_id IN ({ph})", (*srcs, *srcs, *srcs)))
        C.extra["feature_pairs_expected_not_in_database"] = sorted(f"{a} {b_}: {w}" for (a, b_), w in EXPECT_SF.items() if (a, b_) not in db_pairs)[:40]
        C.extra["feature_pairs_in_database_not_expected"] = sorted(f"{a} {b_}" for a, b_ in db_pairs - set(EXPECT_SF))[:40]
        C.extra["reconciliation"] = {
            "samples": {"built_by_this_adapter": C.expect["samples"], "in_database": in_s, "skipped": 0, "balanced": C.expect["samples"] == in_s},
            "intervals": {"built_by_this_adapter": C.expect["intervals"], "in_database": in_i, "skipped": 0, "balanced": C.expect["intervals"] == in_i},
            "measurements": {"built_by_this_adapter": C.expect["measurements"], "in_database": in_m, "skipped": 0, "balanced": C.expect["measurements"] == in_m},
            "features_with_samples_or_intervals": {"built_by_this_adapter": C.expect["features"], "in_database": in_f, "skipped": 0, "balanced": C.expect["features"] == in_f},
            "note": "built = the rows this run planned (including rows already in the database from an earlier run); in_database is recounted from the database. Samples and features are counted "
                    "once per (source, entity) pair: a sample or feature that an earlier package already loaded (another version of the same data) carries an occurrence of the later source only"}
    else:
        C.extra["reconciliation"] = None
    C.notes += [
        "the harvest delivered 137 packages (EML + the tabular files the harvester could download): sample-level packages are those with a table that maps to variables of the "
        "vocabulary; the rest (monitoring time series, vegetation and species tables, instrument output, metadata-only packages) are listed with the reason and loaded as nothing",
        f"a column that no rule, override or cached LLM proposal maps stays verbatim in occurrence.extra_as_given: hpc/out/repos_{CUR['comp']}_unmapped_columns.csv lists them by name",
        f"hpc/out/repos_{CUR['comp']}_tables.csv (every table with its kind and reason) and hpc/out/repos_{CUR['comp']}_columns.csv (every column with role, variable, unit, who decided and why) "
        "are the reviewable mapping; hpc/repos_colmap_overrides.json overrides it by hand",
        "schema: the interval table has no column for the vocabulary slot cryostrat_layer (CTX_AL, CTX_TL, CTX_IL ...): the unit code of a cryostratigraphic unit "
        "('ALU/P', 'IL-PD/M+P silt') stays verbatim in interval.label_as_given"]


# =====================================================================================================================
# spot check: values re-read from the source files
# =====================================================================================================================
def verify_adc(rn, comp="adc"):
    res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
    cache = {}

    def rows_of(pkgdir, fname, sheet):
        k = (pkgdir, fname, sheet)
        if k in cache:
            return cache[k]
        p = Path(pkgdir) / fname
        low = re.sub(r"__[A-Za-z0-9_-]+$", "", fname).lower()
        if low.endswith((".xlsx", ".xlsm", ".xls")):
            cache[k] = L.read_workbook(p)[sheet]
        else:
            text, _enc = L.decode_bytes(p.read_bytes())
            d = L.sniff_delimiter(text.splitlines()[:60], None)
            cache[k] = list(csv.reader(__import__("io").StringIO(text.lstrip("﻿"), newline=""), delimiter=d))
        return cache[k]
    for rec in rn.spot.get(comp, []):
        mid, fname, sheet, i, j, raw, unit, var, header, pkgdir = rec
        res["checked"] += 1
        try:
            m = rn.con.execute("SELECT value_as_given, unit_as_given, variable_code, variable_as_given, sample_id FROM measurement WHERE measurement_id=?", (mid,)).fetchone()
            if m is None:
                res["failed"].append({"measurement_id": mid, "problem": "not in database"})
                continue
            rows = rows_of(pkgdir, fname, sheet)
            cellv = (rows[i][j] if i < len(rows) and j < len(rows[i]) else "").strip()
            ok = cellv == m[0].strip() and m[2] == var and m[3] == header and (m[1] or None) == (unit or None)
            ex = {"file": fname, "sheet": sheet, "row": i + 1, "column": header, "file_cell": cellv, "database_value": m[0], "unit": m[1], "variable": m[2]}
        except Exception as e:
            ok, ex = False, {"measurement_id": mid, "problem": f"{type(e).__name__}: {e}"[:200]}
        res["passed"] += bool(ok)
        if not ok:
            res["failed"].append(ex)
        res["examples"].append(ex)
    return res


# =====================================================================================================================
# prompts for the LLM column-mapping job (hpc/repos_colmap_llm.py)
# =====================================================================================================================
def build_prompts(out_path, only="", limit=0, chunk=30, repo="adc"):
    """One JSON line per (table, chunk of up to `chunk` undecided columns). A column is undecided when no override and no rule gave it a role.
    Only tables with a structure that can hold samples are asked about (feature, depth, sample id or coordinates found by the rules, or a variable
    already mapped); time series and instrument-like tables are not. Nothing is loaded by this function."""
    CUR.update({k: v for k, v in REPOS[repo].items() if k != "cls"})
    base = RAW / CUR["dirname"]
    dirs = sorted(d for d in os.listdir(base) if (base / d).is_dir() and not d.startswith("_"))
    if only:
        ends = [x.strip() for x in only.split(",") if x.strip()]
        dirs = [d for d in dirs if any(d.endswith(e) for e in ends)]
    overrides = M.load_overrides()
    n_tab = n_cols = 0
    prompts = []
    for d in lim(dirs, limit):
        pkg = REPOS[repo]["cls"](d, base).load()
        if pkg.eml is None:
            continue
        for fname in pkg.files:
            try:
                tbls = list(read_tables(pkg, fname, head_only=True, want_formats=False))
            except Exception:
                continue
            for tbl in tbls:
                prepare_table(tbl, overrides, {})
                if not tbl.specs or (tbl.kind == "other" and re.match(r"time series|large instrument|code table|data dictionary|no header", tbl.reason or "")):
                    continue
                roles = Counter(s["role"] for s in tbl.specs.values())
                structure = roles["feature"] or roles["depth"] or roles["depth_top"] or roles["sample"] or (roles["lat"] and roles["lon"]) or roles["variable"] or roles["interval_label"]
                if not structure:
                    continue
                cand = [c for c in tbl.cols if tbl.specs[c["index"]]["role"] == "extra" and tbl.specs[c["index"]].get("confidence") == "none"
                        and not c["name"].startswith("(blank") and (c["n_numeric"] >= 3 or c["n_nonempty"] >= 3)]
                if not cand:
                    continue
                n_tab += 1
                known = {r: [tbl.cols[j]["name"] for j, s in tbl.specs.items() if s["role"] == r][:2] for r in ("feature", "sample", "depth", "depth_top", "depth_bottom", "lat", "lon", "date")
                         if roles[r]}
                known["variables_already_mapped"] = sorted({s["variable"] for s in tbl.specs.values() if s["role"] == "variable"})
                for k0 in range(0, len(cand), chunk):
                    part = cand[k0:k0 + chunk]
                    prompts.append({"id": f"{tbl.key}|{k0 // chunk}", "table": tbl.key, "package": pkg.eml["title"][:200], "keywords": "; ".join(pkg.eml["keywords"])[:200],
                                    "abstract": pkg.eml["abstract"][:400], "entity": ((tbl.entity or {}).get("description") or tbl.fname)[:200], "known": known,
                                    "columns": [{"column": c["name"], "unit": M.resolve_unit({**c, "unit_hdr": c.get("unit_hdr") or M.split_header_unit(c["name"])[1]})[0],
                                                 "definition": (c.get("definition") or "")[:160], "examples": c["examples"][:3], "n_values": c["n_nonempty"],
                                                 "numeric_share": round(c["n_numeric"] / max(1, c["n_nonempty"]), 2)} for c in part]})
                    n_cols += len(part)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for p in prompts:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    return {"prompts": len(prompts), "tables": n_tab, "columns": n_cols, "file": str(out_path)}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="ADC engine helpers (the loading itself runs through hpc/repos_adapter.py)")
    ap.add_argument("command", choices=["prompts"])
    ap.add_argument("--repo", default="adc", choices=list(REPOS))
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    print(json.dumps(build_prompts(a.out or str(OUT / f"colmap_{a.repo}_prompts.jsonl"), a.only, a.limit, repo=a.repo), indent=1))
