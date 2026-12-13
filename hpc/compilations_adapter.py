"""Load four permafrost compilations into the EXISTING database $PSDB/db/psdb.gpkg (append only; the file is
never deleted, it is created with loader.create_db only when it is absent).

One sub-adapter per compilation, one source row each (DOI + licence):
  palmtag2022      Palmtag et al. 2022 pedons: pedon file -> site + sampling feature per pedon, sample file -> samples
  permhg           PermHg V1.0 soil_hg.csv -> core (site + feature) per Paper/Site/Location/coordinates, sample per row
  iryp2            IRYP v2 field sites (DBF attribute table) -> site + literature feature + AGGREGATE per site
  karjalainen2022  Karjalainen et al. grid-cell averages (sheets "VIC n=437", "GIC n=380") -> one AGGREGATE per row

Rules (also written into the bundles' curation notes):
- Values, units, labels and coordinate strings are kept as given. Missing-value codes of a source (empty, 'NA', -999,
  'NC') are not loaded as values; they are counted in the summary. Suspected source errors are never corrected: the
  value is loaded and flagged (measurement qc_flag/qc_note, or a qc_issue row).
- Columns that have no variable in nomenclature/vocab/slot_variable.csv are NOT loaded as measurements. They stay
  verbatim in occurrence.extra_as_given and are tallied in the summary.
- Site-level or cell-level averages are aggregates (never pseudo-samples).
- Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_compilations.json.
Run: python hpc/compilations_adapter.py [--only palmtag,permhg,iryp,karjalainen,davies] [--db PATH] [--summary PATH]
Run it AFTER hpc/pangaea_adapter.py: that script deletes and rebuilds psdb.gpkg, so the compilations must be loaded again
after every pangaea run. A second run of this script on the same database adds nothing.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import struct
import sys
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, validator  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from material_cut import ORG_OC_PCT, CUT_REF  # noqa: E402  the MAT_SED / MAT_ORG cut (2026-11-04)
import adapter_kit as AK  # noqa: E402  (source-complete review, 2026-10-27: implied_radius_m / decimal_location with decimals=, for coordinates printed without zeros)

DB = PSDB / "db" / "psdb.gpkg"
OUT = PSDB / "hpc" / "out"
BUNDLES = DATA / "bundles" / "compilations"
TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = "rule:compilations_adapter"
LIMIT = 0                                   # --limit N: first N rows of each input table (smoke tests only)
PLAIN = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
KARJ_URL = os.environ.get("KARJ_URL", "https://essd.copernicus.org/preprints/essd-2022-144/essd-2022-144-supplement.zip")

# Each input: the project path first, then the identical copy kept with the schema's standards documents
# (md5-equal on the laptop). find() tries every path under $PSDB, $DATA and $DATA/data.
SCHEMA_COPIES = "schema/sources/standards/compilations/"
PALM_SRC, PALM_DOI = "src:bolin:palmtag-2022-pedon-1", "10.17043/palmtag-2022-pedon-1"
PALM_ZIP = ("harvest_databases/raw/bolin/10.17043_palmtag-2022-pedon-1/palmtag-2022-pedon-1.zip",
            SCHEMA_COPIES + "palmtag-2022-pedon-1.zip")
PERMHG_SRC, PERMHG_DOI = "src:zenodo:18483492", "10.5281/zenodo.18483492"
PERMHG_ZIP = ("harvest_databases/raw/zenodo/10.5281_zenodo.18483492/PermHg-V1.0.zip", SCHEMA_COPIES + "PermHg-V1.0.zip")
IRYP_SRC, IRYP_DOI = "src:pangaea:940078", "10.1594/PANGAEA.940078"
IRYP_DBF = ("nomenclature/raw_strings/iryp2/IRYP_v2_field_sites.dbf", SCHEMA_COPIES + "IRYP_v2_field_sites/IRYP_v2_field_sites.dbf")
IRYP_SHP = ("nomenclature/raw_strings/iryp2/IRYP_v2_field_sites.shp", SCHEMA_COPIES + "IRYP_v2_field_sites/IRYP_v2_field_sites.shp")
IRYP_TAB = ("nomenclature/raw_strings/pangaea/940078.tab",)
KARJ_SRC, KARJ_DOI = "src:essd:essd-2022-144-supplement", "10.5194/essd-2022-144-supplement"
KARJ_DIR = "harvest_databases/raw/karjalainen2022"
DAVIES_SRC, DAVIES_DOI = "src:dataverse:10.7939_DVN_P2NGU0", "10.7939/DVN/P2NGU0"
DAVIES_ZIP = ("harvest_databases/raw/dataverse/10.7939_DVN_P2NGU0/doi-10.7939-dvn-p2ngu0.zip",)
DAVIES_CLASSES = ("hpc/data/davies2018_site_classes.csv",)        # location -> exposure | lake_core | peat | tree | ... (reviewed by the authors)

# ---- Palmtag ------------------------------------------------------------------------------------------------
# (sample-file header, variable, unit as given). The header is the source locator: column "<header>".
# 'C ea (%) and LOI' is the authors' soil organic carbon: elemental-analyser C, or LOI-derived C where EA is empty (additional-data
# columns 'C (EA)' and 'C (LOI-derived)'). Audit 2026-10-16 (F12): total_organic_carbon, not total_carbon; the basis of each value is
# found in the additional-data file and written into derivation / qc_note. Audit R4 (2026-10-24): the LOI-derived values are loaded as
# organic_carbon_from_loi (palm_sample), the EA values stay total_organic_carbon.
PALM_VARS = (("C ea (%) and LOI", "total_organic_carbon", "%"), ("N %", "total_nitrogen", "%"),
             ("C/N weight ratio", "toc_tn_ratio_mass", None), ("Wet bulk density (g/cm3)", "wet_bulk_density", "g/cm3"),
             ("Dry bulk density  (g/cm3)", "dry_bulk_density", "g/cm3"),
             # (source-complete review, 2026-10-27, repository_007) four columns that have a variable and were left in extra_as_given:
             # 'Water loss after drying' = (wet - dry) / wet x 100 (3740 of 4149 testable rows), 'Water volumetric content' = mass of water /
             # sample volume as a FRACTION (x100 to percent), bulk d13C (per mil vs belemnite: additional-data units row) and d15N (per mil, AIR)
             ("Water loss after drying", "water_content_gravimetric_wet", "%"),
             ("Water volumetric content", "water_content_volumetric", "fraction"),
             ("Isotope data δ13C/12C", "d13c_toc", "‰"), ("Isotope data δ15N/14N", "d15n_bulk", "‰"))
# (source-complete review, 2026-10-27, repository_007) normalisation of the new columns, established by this loader (the central unit table is not used)
PALM_NORM = {"water_content_volumetric": ("percent", 100.0, "x100: 'Water volumetric content' is a fraction (mass of water / sample volume)"),
             "d13c_toc": ("permil_VPDB", 1.0, "identity: per mil vs belemnite (PDB); the sample-file column states no unit, the additional-data "
                                              "units row of 'd 13C/12C' says 'vs belemnite'"),
             "d15n_bulk": ("permil", 1.0, "identity: per mil vs AIR assumed; the dataset states no unit for 'Isotope data δ15N/14N'")}
# (source-complete review, 2026-10-27, repository_007) plausible range of bulk soil d13C / d15N: values outside are flagged (d13C runs from -87.7 to +0.3 in the file)
PALM_ISO_RANGE = {"d13c_toc": (-40.0, -15.0), "d15n_bulk": (-15.0, 25.0)}
PALM_WL_TOL = 3.0                     # % points: 'Water loss after drying' against (WBD - DBD) / WBD x 100 of the same row
# columns kept verbatim in occurrence.extra_as_given that look like measurements but have no matching variable
PALM_NOT_MAPPED = ("Sample volume (cm3)", "N% fraction", "C ea and LOI fraction", "Coarse material",
                   "Coarse material fraction", "mass of water (g)", "mass of organic (g)",
                   "mass of mineral (g)", "Organic volumetric content",
                   "Mineral volumetric content", "Air volumetric content", "SOC density (kg C m-2)",
                   "TN density (kg N m-2)")
# (source-complete review, 2026-10-27, repository_007, decision A) 'PF (0=no; 1=yes)' states per sample whether it is permafrost: 1 -> frozen, 0 (and '0(g)', the '(g)' is not
# explained in the dataset) -> unfrozen, in sample.frozen_state + frozen_state_as_given (coding assistant, 2026-10-27: sample.physical_status records
# curation, not the state of the ground; it stays 'unknown'). Where PF is blank, the additional-data 'Major Unit' (units row 'OLx,AL,PF,PFTL') gives the state.
PALM_PF_COL = "PF (0=no; 1=yes)"
PALM_PF_STATE = {"1": "frozen", "0": "unfrozen", "0(g)": "unfrozen"}
PALM_MU_STATE = {"pf": "frozen", "al": "unfrozen", "no_pf": "unfrozen"}
PALM_MU_FROZEN = re.compile(r"frozen|seasonal fro|seasonal front", re.I)      # 'frozen AL', 'seasonal front', 'seasonal frost, freezing front'
# (source-complete review, 2026-10-27, repository_007) additional-data columns (0-based) loaded per sample: header text checked at run time
PALM_ADD_COLS = {"major_unit": (25, "majorunit"), "dbd": (28, "drybulkdensity(dbd)"), "wl105": (30, "waterlossafterdrying105c[%]"),
                 "loi550": (32, "loi550="), "loi950": (33, "loi950="), "c_ea": (34, "c(ea)"), "c_loi": (35, "c(loi-derived)"),
                 "c14": (41, "14cdate"), "top": (12, "orginalupperdepth"), "bot": (13, "originallowerdepth")}
PALM_ADD_MISSING = {"", "C14", "#REF!", "na", "NA"}      # 'C14' marks rows cut for dating; '#REF!' a spreadsheet error
# (source-complete review, 2026-10-27, repository_007) Ny-Alesund pedons whose sample-file 'C ea (%) and LOI' and 'Water loss after drying' are in numeric depth order
# while names and densities are sorted as text (4-10 after 35-45): the values sit on the wrong row (35 C values). The additional-data file holds
# the right values by sample name; only rows whose sample-file value differs from that row are replaced.
PALM_NA_MISALIGNED = {("NA", "T", "1", "3"), ("NA", "T", "2", "6"), ("NA", "T", "2", "7"), ("NA", "T", "3", "3"), ("NA", "T", "3", "4"),
                      ("NA", "T", "3", "5"), ("NA", "T", "4", "5")}
PALM_DBD_GRAIN = 2.65                 # g/cm3 written on bedrock / stone layers: the assumed density of mineral grains, not a measurement
PALM_DBD_CONFLICT = 1.5               # sample-file DBD and additional-data DBD of the same sample differ by more than this factor -> flagged
# (source-complete review, 2026-10-27, repository_007) a standardized point shared by the pedons of more than one transect is a site point, not a pedon position:
# radius (decision of the authors, 2026-10-28): 40 km, because the dataset's own study-site point for Tulemalu Lake lies 39 km from the shared pedon point and
# neither can be preferred (Tulemalu Lake: 16 pedons of 3 transects at one point).
PALM_SHARED_POINT_UNC_M = 40000.0
PALM_ICE_LABEL = re.compile(r"(?:^|\s)(?:pure\s+)?ice\s*$", re.I)                 # 'HE C1-1 50-60 ICE', 'HE T3-3 28-30 Pure ice'
PALM_14C = re.compile(r"^\s*([<>])?\s*(\d+(?:\.\d+)?)\s*(?:±\s*(\d+(?:\.\d+)?))?\s*(BP|pMC)?\s*$", re.I)
OC_ORG_CUT = ORG_OC_PCT              # % organic C, the vocabulary's MAT_SED / MAT_ORG cut (hpc/material_cut.py); decision I 2026-10-27: it works both ways
TEXTURE = {"1": "Sand", "1.5": "Sandy clay", "2": "Clay", "2.5": "Silty clay", "3": "Silt", "3.5": "Medum loam",
           "4": "Bedrock", "5": "Org,peat"}          # legend in the header of the texture column (typo 'Medum' is the source's)
# pedon-file 'Study Area abbreviation' -> name in coordinates-study-sites.csv (checked at run time)
STUDY_SITE_OF_AREA = {"HE": "Herschel Island, Canada", "Kytalyk": "Tjokurdach, Russia", "Abisko": "Abisko, Sweden",
                      "Spasskaya Pad": "Spasskaya Pad, Russia", "Lena Delta": "Lena Delta, Russia",
                      "Zackenberg": "Zackenberg, Greenland", "Shalaurovo": "Shalaurovo, Russia",
                      "Shalaurovo/Cherskii": "Cherskiy, Russia", "Cherskii": "Cherskiy, Russia",
                      "Taymyr, Arymas": "Arymas, Taymyr, Russia", "Taymyr, Logata": "Logata, Taymyr, Russia",
                      "Tarfala": "Tarfala, Sweden", "Tulemalu lake, Canada": "Tulemalu Lake, Canada",
                      "Adventdalen, Svalbard": "Adventdalen, Svalbard", "Ny Ålesund, Svalbard": "Ny Ålesund, Svalbard",
                      "Seida": "Seida, Usa River Basin, European Russia", "Aktru, Russia": "Aktru, Russia"}
SAMPLE_SITE_ALIASES = {"Ny-Ålesund, Svalbard": "Ny Ålesund, Svalbard", "Tulemalu, Canada": "Tulemalu Lake, Canada"}
# Radius of a pedon placed at its study-site point. CONVENTION (class_default_convention): the largest
# offset between a study-site point and the located pedons of the same dataset is 39 km (Tulemalu Lake).
FALLBACK_UNC_M = 50000.0
# Pedons without standardized lat/lon but with UTM field coordinates (R3-04): converted to WGS84 lat/lon (datum not stated: WGS84 assumed).
# 'Coordinate sytem' as given -> zone (northern hemisphere: 'N' or a latitude band N..X; '47X' = zone 47, band X 72-84 N).
PALM_UTM_RX = re.compile(r"^\s*UTM\s*(?:zone\s*)?(\d{1,2})\s*([C-HJ-NP-X])?\s*$", re.I)
# Herschel Island ('HE', 37 pedons) states no system. The numbers (E 576510-581135, N 7720191-7720991) are UTM metres; the island
# (69.5-69.65 N, 139.35-138.85 W) lies wholly in zone 7 (144-138 W): zone 7N is the only zone that puts them on the island (zone 8 would put
# them about 230 km east, in the sea off the Mackenzie Delta). Converted with a note.
PALM_ZONE_UNSTATED = {"HE": (7, "no coordinate system stated in the pedon file; zone 7N assumed because Herschel Island lies wholly in "
                                "UTM zone 7 (144-138 W) and only zone 7 places these numbers on the island")}
# a converted pedon must lie inside the circle it was placed in before (the study-site point, FALLBACK_UNC_M) of its study site, or of one of
# the sites its study-area name joins ('Shalaurovo/Cherskii'); else it stays at the study-site point and the conversion is reported
PALM_UTM_SITES = {"Shalaurovo/Cherskii": ("Shalaurovo, Russia", "Cherskiy, Russia")}
PALM_TRANSECT_GAP_M = 1000.0      # a converted pedon farther than this from every other pedon of its transect is flagged (typo in the field numbers?)
DEPTH_SUFFIX = re.compile(r"\s+(?:[-+]?\d[\d.,]*\s*-\s*[-+]?\d[\d.,]*|>\s*\d[\d.,]*)(?:\s+O[a-z]*\s*\d*)?\s*$", re.I)
DEPTH_RANGE = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*-\s*(-?\d+(?:[.,]\d+)?)")
# (source-complete review, 2026-10-27, repository_007) also the cryoturbated / frozen O horizons Oijj, Oajj, Oejj, Ojj, Owi, Oif, Oef ('HE T2-4 28-40 Oejj2')
ORG_HORIZON = re.compile(r"(?:^|[\s/(])O(?:[ieaw]|L|l)?(?:jj|f|i)*\s?\d*(?=$|[\s/)(+?])")

# ---- PermHg -------------------------------------------------------------------------------------------------
PERMHG_MISSING = {"", "NA", "na", "NaN", "-999", "-999.0"}      # METADATA.txt: numeric -999, text 'NA' or 'na'
# (column, variable, unit as given in METADATA.txt, description there, error column, instrument column)
PERMHG_VARS = (("STHg", "hg_total", "ng Hg/g soil", "Sediment Total mercury, ratio of Hg mass to total soil mass", "STHg_err", "STHg_inst"),
               ("SOC", "total_organic_carbon", "%", "Soil Organic Carbon, ratio of carbon to total soil mass", "SOC_err", "SOC_inst"),
               ("LOI", "loss_on_ignition", "Fraction", "Mass Loss on Ignition", None, None),
               ("Bulk_den", "bulk_density_unspecified", "g/cm3", "Bulk soil density", "Bulk_den_e", None),
               ("VWC", "water_content_volumetric", "-", "Volumetric Water Content", "VWC_err", None))
PERMHG_ISO = {"CANADA": "CA", "SWEDEN": "SE", "RUSSIA": "RU", "CHINA": "CN", "NORWAY": "NO", "USA": "US", "GREENLAND": "GL"}
PERMHG_ORG = re.compile(r"peat|histosol|organic|\bfen\b|\bbog\b|palsa|^o(?:[iea]\d?)?$", re.I)
# (source-complete review, 2026-10-27, repository_009) soil_hg.csv rows that are not permafrost-region soil. They are LOADED and tagged out of scope (coding assistant
# 2026-10-27): a "[scope:out:<kind>: reason (decision of the authors, 2026-10-27)]" tag in sample.note, read by hpc/scope_check.py SCOPE_TAG (as canada_adapter
# SCOPE_FILL_TAG). Paper_code -> (kind, reason) for every row of the paper; (Paper_code, Sample_ID pattern) -> (kind, reason) for some rows.
PERMHG_OUT_PAPERS = {
    "Jiang_2011": ("lake", "lake sediment, core H2 of a Ny-Alesund lake (bib title 'Distribution of total mercury and methylmercury in lake "
                           "sediments in Arctic Ny-Alesund'), 1-49 cm in ~1 cm steps, filed in the soil file"),
    "Erikson_2014": ("lake", "lake sediment, four cores (VM1, VM2, VM5, VM6) of Lake Villasjon, Stordalen Mire, sampled every 2 cm (Erickson 2014, "
                             "Gustavus Adolphus College thesis 'Mercury dynamics in sub-Arctic lake sediments across a methane ebullition gradient')"),
    "Golovatskaya_2009": ("other", "PI decision C: raised bogs of the southern taiga, Tomsk Oblast (57.95 N), no permafrost; the same case as the "
                                   "Klaminder_2008 boreal-Sweden override")}
PERMHG_OUT_SAMPLES = {("Yurtaev_2022", re.compile(r"^D\d+_")): ("lake", "lake-bottom sediment, Sample_ID D1-D4 (THg 2.0-5.8 ng/g is the "
                                                                         "lake-sediment range of the Yurtaev 2022 abstract, 'soils and lake "
                                                                         "sediments of Vilkitsky Island')")}


PERMHG_DAVE_PAIR_PAPERS = {"Schuster_2018"}           # (verification round 6, 2026-10-29) papers whose Sample_ID pairs are the top and bottom of one sample
PERMHG_VALUE_COLS = ("Bulk_den", "LOI", "SOC", "STHg", "VWC", "Horizon", "Soil_typ", "Date")


def permhg_dave_pairs(rows, miss):
    """(R6 2026-10-29, repository_382) ({first row #: (top, bottom, second row #)}, {second row #: first row #}) of the PermHg rows (numbered from 1)
    that print one sample twice: a Sample_ID of a paper in PERMHG_DAVE_PAIR_PAPERS with exactly two rows in its core, D_min and D_max missing,
    two different D_ave and every value cell identical (Schuster_2018 Nome_Creek: 38 pairs)."""
    groups = defaultdict(list)
    for i, r in enumerate(rows, start=1):
        if r.get("Paper_code") in PERMHG_DAVE_PAIR_PAPERS and not miss(r.get("Sample_ID")):
            groups[(r["Paper_code"], r["Site_ID"], r["Location_ID"], r["Latitude"].strip(), r["Longitude"].strip(), r["Sample_ID"].strip())].append((i, r))
    first, second = {}, {}
    for g in groups.values():
        if len(g) != 2:
            continue
        (i1, r1), (i2, r2) = g
        if not all(miss(r[k]) for r in (r1, r2) for k in ("D_min", "D_max")) or miss(r1["D_ave"]) or miss(r2["D_ave"]):
            continue
        a, c = fnum(r1["D_ave"]), fnum(r2["D_ave"])
        if a is None or c is None or a == c or any((r1.get(k) or "").strip() != (r2.get(k) or "").strip() for k in PERMHG_VALUE_COLS):
            continue
        (it, t_), (ib, b_) = sorted(((i1, a), (i2, c)), key=lambda x: x[1])
        first[it], second[ib] = (t_, b_, ib), it
    return first, second


def permhg_scope_tag(r):
    """(source-complete review, 2026-10-27, repository_009) the '[scope:out:...]' tag of a soil_hg.csv row, or None."""
    out = PERMHG_OUT_PAPERS.get(r["Paper_code"]) or next(
        (w for (pp, rx), w in PERMHG_OUT_SAMPLES.items() if r["Paper_code"] == pp and rx.match((r.get("Sample_ID") or "").strip())), None)
    return f"[scope:out:{out[0]}: {out[1]} (PI 2026-10-27)]" if out else None
# (source-complete review, 2026-10-27, repository_009, decision A) 'Horizon' Permafrost / Active_layer / AL states whether the sample is from permafrost: sample.frozen_state
PERMHG_HORIZON_STATE = {"permafrost": "frozen", "active_layer": "unfrozen", "al": "unfrozen"}
# (source-complete review, 2026-10-27, repository_009) Notes that say a value was estimated from other cores (Schuster_2018 Bonanza_Creek B-11..B-15)
PERMHG_BORROWED = {"SOC": re.compile(r"to_?est_?SOC|SOC.{0,40}to_?est", re.I), "Bulk_den": re.compile(r"to_?est_?BD", re.I)}

# ---- IRYP v2 ------------------------------------------------------------------------------------------------
IRYP_VALUE_FIELDS = ("yedoma_thi", "yedoma_t_1", "yedoma_t_2", "yedoma_top", "yedoma_bas", "wedge_ice")
# field -> (variable code, unit). Loaded only if the code exists in the live vocabulary (none does today).
IRYP_VARIABLES = {"yedoma_thi": ("yedoma_thickness", "m"), "yedoma_t_1": ("yedoma_thickness_generalized", "m"),
                  "yedoma_top": ("yedoma_top", "m"), "yedoma_bas": ("yedoma_base", "m"), "wedge_ice": ("wedge_ice_content", "%")}
IRYP_GPS_UNC_M, IRYP_MAP_UNC_M, IRYP_UNSTATED_UNC_M = 100.0, 1000.0, 100.0     # class conventions

# ---- Karjalainen --------------------------------------------------------------------------------------------
KARJ_ISO = {"Canada": "CA", "Alaska": "US", "Russia": "RU", "China": "CN", "Mongolia": "MN", "Greenland": "GL",
            "Norway": "NO", "Sweden": "SE", "Switzerland": "CH"}
KARJ_CONVERSION = {"sg": "specific gravity method", "dbd": "dry bulk density-based method"}   # Information sheet
KARJ_SOIL = {"M": "mostly mineral soil material (>90% of the length of the vertical borehole profile)",
             "MP": "a mix of organic and mineral materials", "P": "mostly peat/organic layers (>90%)"}
KARJ_CELL_ARCSEC = 30.0

# unit label as given -> (canonical unit, factor, note): exact relabelling only, the unit as given stays verbatim
EXTRA_UNITS = {"%VIC": ("percent", 1.0, "identity: %VIC = percent (volumetric ice content)"),
               "%GIC": ("percent", 1.0, "identity: %GIC = percent (gravimetric ice content)"),
               "ng Hg/g soil": ("ng_per_g", 1.0, "identity: ng Hg/g soil = ng/g"),
               "yr BP": ("yr_BP", 1.0, "identity: conventional radiocarbon years BP"),
               "a": ("yr_BP", 1.0, "identity: years (luminescence age before sampling)")}
# coarse bounding boxes (lat_min, lat_max, lon_min, lon_max) used only to FLAG coordinates, never to change them
BOX = {"CANADA": (41, 84, -142, -52), "USA": (51, 72, -170, -129), "ALASKA": (51, 72, -170, -129),
       "GREENLAND": (59, 84, -74, -11), "SWEDEN": (55, 69.2, 10.9, 24.3), "NORWAY": (57, 81, 4, 32),
       "CHINA": (18, 54, 73, 135), "MONGOLIA": (41, 53, 87, 120), "SWITZERLAND": (45.8, 47.9, 5.9, 10.6),
       "THE ALPS": (43, 48.5, 5, 17), "TIBETAN PLATEAU": (26, 40, 73, 105)}

nfc = lambda s: unicodedata.normalize("NFC", s or "")


# ================================================================================================================
# small helpers and file readers (standard library only)
# ================================================================================================================
def find(rels):
    """First existing path of rels (a path or a tuple of alternatives) under $PSDB, $DATA, $DATA/data."""
    for rel in ((rels,) if isinstance(rels, str) else rels):
        for base in (PSDB, DATA, DATA / "data"):
            if (base / rel).exists():
                return base / rel
    raise FileNotFoundError(f"input not found under $PSDB, $DATA or $DATA/data: {rels}")


def rel_path(p):
    try:
        return Path(p).relative_to(PSDB).as_posix()
    except ValueError:
        return Path(p).as_posix()


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fnum(s):
    try:
        return float(str(s).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def lim(xs):
    return xs[:LIMIT] if LIMIT else xs


def jdump(d):
    return json.dumps(d, ensure_ascii=False)


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_") or "x"


def uniq(hdr):
    """Make duplicate header names unique ('Depth Top Permafrost', 'Depth Top Permafrost #2')."""
    seen, out = Counter(), []
    for h in hdr:
        seen[h] += 1
        out.append(h if seen[h] == 1 else f"{h} #{seen[h]}")
    return out


def box_problem(country, lat, lon):
    """Reason string when (lat, lon) lies outside the coarse box of the stated country, else None."""
    c = (country or "").strip().upper()
    if c == "RUSSIA":
        ok = 41 <= lat <= 82 and (lon >= 27 or lon <= -168)
    elif c in BOX:
        a, b, x, y = BOX[c]
        ok = a <= lat <= b and x <= lon <= y
    else:
        return None
    return None if ok else f"coordinates {lat}, {lon} lie outside the coarse extent of '{country}'"


def read_xlsx(data):
    """{sheet name: rows of strings} from .xlsx bytes. Numbers come back as repr(float), integers as written."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    z = zipfile.ZipFile(io.BytesIO(data))
    sst = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            sst.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    sheets = {}
    for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", ns):
        path = "xl/" + rels[s.get("{%s}id" % ns["r"])].lstrip("/").replace("xl/", "")
        rows = []
        for row in ET.fromstring(z.read(path)).find("m:sheetData", ns):
            cells = {}
            for c in row:
                t, v = c.get("t"), c.find("m:v", ns)
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
                elif v is None or v.text is None:
                    val = ""
                elif t == "s":
                    val = sst[int(v.text)]
                elif t in ("str", "b", "e"):
                    val = v.text
                else:
                    val = v.text
                    if not re.fullmatch(r"-?\d+", val):
                        try:
                            val = repr(float(val))
                        except ValueError:
                            pass
                col = 0
                for ch in re.match(r"[A-Z]+", c.get("r")).group(0):
                    col = col * 26 + ord(ch) - 64
                cells[col - 1] = val
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
        sheets[s.get("name")] = rows
    return sheets


def read_dbf(path):
    """(field names, rows as dicts of stripped strings) of a dBase III file; encoding from the .cpg file."""
    path = Path(path)
    b = path.read_bytes()
    nrec, hlen, rlen = struct.unpack("<IHH", b[4:12])
    cpg = path.with_suffix(".cpg")
    enc = cpg.read_text().strip() if cpg.exists() else "cp1252"
    fields, pos = [], 32
    while b[pos] != 0x0D:
        fields.append((b[pos:pos + 11].split(b"\0")[0].decode("ascii"), b[pos + 16]))
        pos += 32
    rows = []
    for i in range(nrec):
        rec = b[hlen + i * rlen: hlen + (i + 1) * rlen]
        if rec[:1] == b"*":
            continue
        off, row = 1, {}
        for name, ln in fields:
            row[name] = rec[off:off + ln].decode(enc, "replace").strip()
            off += ln
        rows.append(row)
    return [f[0] for f in fields], rows


def shp_null_flags(path):
    """One bool per point record of a point shapefile: True when the geometry is the 'no coordinates' sentinel."""
    b = Path(path).read_bytes()
    if struct.unpack("<i", b[32:36])[0] != 1:
        return None
    pos, out = 100, []
    while pos < len(b):
        clen = struct.unpack(">ii", b[pos:pos + 8])[1]
        pos += 8
        x, y = struct.unpack("<dd", b[pos + 4:pos + 20])
        out.append(abs(x) > 1e30 or abs(y) > 1e30)
        pos += clen * 2
    return out


# ================================================================================================================
# bundle builder and loader
# ================================================================================================================
class Bundle:
    def __init__(self, bid, description, shape, notes):
        self.d = {"bundle_id": bid, "description": description[:300], "shape": shape, "curation_notes": list(notes)}
        self.seen = defaultdict(set)

    def add(self, table, row):
        pk = validator.PK.get(table)
        if pk:
            if row[pk] in self.seen[table]:
                return False
            self.seen[table].add(row[pk])
        self.d.setdefault(table, []).append(row)
        return True

    def n(self, table):
        return len(self.d.get(table, []))

    def qc(self, kind, eid, rule, msg, severity="warning"):
        self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid,
                              "rule": rule, "severity": severity, "message": msg, "status": "open",
                              "raised_by": RAISED_BY, "raised_on": TODAY})


class Ctx:
    """What one compilation reports in the summary."""

    def __init__(self, name):
        self.name = name
        self.read, self.flags, self.kept_verbatim, self.counts = Counter(), Counter(), Counter(), Counter()
        self.skipped, self.notes, self.extra = [], [], {}

    def skip(self, what, count, why):
        self.skipped.append({"what": what, "count": count, "why": why})


def existing_ids(con, table, pk, candidates):
    out = set()
    for i in range(0, len(candidates), 500):
        chunk = candidates[i:i + 500]
        out.update(r[0] for r in con.execute(f"SELECT {pk} FROM {table} WHERE {pk} IN ({','.join('?' * len(chunk))})", chunk))
    return out


class Runner:
    def __init__(self, con, known, vocab):
        self.con, self.known, self.vocab = con, known, vocab
        self.ctxs = {}
        self.stats = defaultdict(lambda: {"loaded": Counter(), "already_in_db": Counter(), "bundles_loaded": 0,
                                          "bundles_unchanged": 0, "bundles_rejected": 0, "rejected": {},
                                          "measurements_by_variable": Counter()})
        self.cited = set(con.execute("SELECT citing_source_id, cited_as_given FROM source_citation"))

    def ctx(self, name):
        return self.ctxs.setdefault(name, Ctx(name))

    def load(self, comp, name, b):
        """Drop rows whose PK exists (in the database or in an earlier bundle), validate, load. True when accepted."""
        d, st = b.d, self.stats[comp]
        for t, pk in validator.PK.items():
            rows = d.get(t)
            if not rows:
                continue
            self.known[t] |= existing_ids(self.con, t, pk, [r[pk] for r in rows if r[pk] not in self.known[t]])
            keep = [r for r in rows if r[pk] not in self.known[t]]
            st["already_in_db"][t] += len(rows) - len(keep)
            d[t] = keep
        rows = d.get("source_citation", [])
        keep = [r for r in rows if (r["citing_source_id"], r["cited_as_given"]) not in self.cited]
        st["already_in_db"]["source_citation"] += len(rows) - len(keep)
        d["source_citation"] = keep
        if not any(d.get(t) for t in validator.BUNDLE_TABLES):
            st["bundles_unchanged"] += 1
            return True
        (BUNDLES / f"{name}.json").write_text(jdump(d), encoding="utf-8")
        try:
            loader.load_bundle(self.con, d)
            self.con.commit()
        except (loader.BundleRejected, sqlite3.Error) as e:      # db constraints are a last line of defence
            self.con.rollback()
            st["bundles_rejected"] += 1
            st["rejected"][name] = f"{type(e).__name__}: {e}"[:1500]
            return False
        for t, pk in validator.PK.items():
            self.known[t].update(r[pk] for r in d.get(t, []))
        self.cited.update((r["citing_source_id"], r["cited_as_given"]) for r in d.get("source_citation", []))
        for t in validator.BUNDLE_TABLES:
            st["loaded"][t] += len(d.get(t, []))
        st["measurements_by_variable"].update(m["variable_code"] for m in d.get("measurement", []))
        st["bundles_loaded"] += 1
        return True


# ================================================================================================================
# shared record builders
# ================================================================================================================
def add_source(rn, comp, default_id, doi, citation, year, licence, local_path, note, licence_note=None, citations=(),
               shape_note=""):
    """Load the source row (and the cited-original rows) as its own bundle. An existing source row with the same
    DOI wins (the DOI is unique in the database). Returns the source id, or None when the bundle was rejected."""
    row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi) = lower(?)", (doi,)).fetchone()
    src = row[0] if row else default_id
    if row:
        rn.known["source"].add(src)                    # exists in the database: references to it are not dangling
    b = Bundle(f"{comp}_source", f"source record for {comp}", "compilation_source",
               [f"built by hpc/compilations_adapter.py {shape_note}".strip()])
    if src == default_id:
        b.add("source", {"source_id": src, "source_type": "dataset", "doi": doi, "handle_or_url": f"https://doi.org/{doi}",
                         "citation": citation, "year": year, "language": "en", "licence_code": licence,
                         "licence_note": licence_note, "is_compilation": 1, "retrieved_on": TODAY,
                         "local_copy": rel_path(local_path), "local_copy_md5": digest(local_path, "md5"), "note": note})
    for cited, cnote in citations:
        b.add("source_citation", {"citing_source_id": src, "cited_source_id": None, "cited_as_given": cited, "note": cnote})
    return src if rn.load(comp, f"{comp}_source", b) else None


def add_site_sf(b, *, site_id, sf_id, name, lat, lon, acc, unc, basis, coords, crs, sf_type, label, region=None,
                country=None, known_lit=0, site_note=None, alt_names=None, **sf_fields):
    b.add("site", {"site_id": site_id, "name": name, "alt_names": alt_names, "country_code": country, "region": region,
                   "lat": lat, "lon": lon, "location_accuracy_code": acc, "location_uncertainty_m": unc,
                   "uncertainty_basis": basis, "coords_as_given": coords, "crs_as_given": crs,
                   "known_only_from_literature": known_lit, "note": site_note})
    sf = {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": label, "lat": lat, "lon": lon,
          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis,
          "coords_as_given": coords}
    sf.update(sf_fields)
    b.add("sampling_feature", sf)


def pos_unit(u):
    """'m a.s.l.' -> 'm'; cm, mm kept; anything else -> None (as in hpc/pangaea_adapter.py)"""
    u = (u or "m").strip().lower()
    for k in ("cm", "mm", "m"):
        if u == k or u.startswith(k + " "):
            return k
    return None


def add_depth(b, src, *, sample_id=None, interval_id=None, top=None, bottom=None, value=None, occ=None, note=None,
              unit="cm", basis="as_given", derivation=None):
    """depth_below_surface, in the unit the source states (all four compilations give cm). Returns False (nothing
    added) when the numbers or the unit cannot form a position."""
    unit = pos_unit(unit)
    if unit is None or (top is None and bottom is None and value is None):
        return False
    if top is not None and bottom is not None and top > bottom:
        return False                                   # validator: depth top > bottom is an encoding error
    key = sample_id or interval_id
    return b.add("position", {"position_id": ids.stable("pos", key, "depth_below_surface", "as_given", value, top, bottom),   # id kept (R6: basis below)
                              "sample_id": sample_id, "interval_id": interval_id, "axis": "depth_below_surface",
                              "value": value, "top": top, "bottom": bottom, "unit": unit, "reference": None,
                              "uncertainty": None, "basis": basis, "derivation": derivation, "source_id": src,
                              "occurrence_id": occ, "note": note})


def add_measurement(b, src, *, subj, var, given, raw, unit, locator, loc, occ, stat="value", unc=None, method=None,
                    derived=0, derivation=None, flag="unchecked", note=None, comma=False, code=None, norm=None):
    """subj = ('sample_id', id) or ('aggregate_id', id). raw is the source string; nothing is rounded or converted.
    code = text: the cell is a blank or missing-value code, not a number (value_num empty, value_text = the text).
    norm = (unit_norm, factor, normalisation text) established by this loader for the cell (the central unit table is then not used)."""
    pv = parse.parse_value(raw, comma_decimal=comma)
    if code is not None:
        pv.update({"value_num": None, "value_low": None, "value_high": None, "value_text": code})
    skind, sid = subj
    row = {"measurement_id": ids.stable("msr", skind, sid, var, stat, src, locator, loc), skind: sid, "variable_code": var,
           "variable_as_given": given, "statistic": stat, "value_as_given": pv["value_as_given"], "unit_as_given": unit,
           "value_num": pv["value_num"], "value_low": pv["value_low"], "value_high": pv["value_high"],
           "value_text": pv["value_text"], "censoring": pv["censoring"], "detection_limit": pv["detection_limit"],
           "uncertainty": unc, "uncertainty_kind": "unknown" if unc is not None else None, "method_id": method,
           "is_derived": derived, "derivation": derivation, "source_id": src, "source_locator": locator,
           "occurrence_id": occ, "digitised_from_figure": 0, "qc_flag": flag, "qc_note": note}
    nu = norm or EXTRA_UNITS.get(unit)
    if nu:
        row["unit_norm"], factor, row["normalisation"] = nu
        for a, c in (("value_num", "value_norm"), ("value_low", "value_low_norm"), ("value_high", "value_high_norm")):
            if row[a] is not None:
                row[c] = row[a] * factor
    b.add("measurement", row)
    return row


def implied_radius_m(lat_s, lon_s, lat):
    """Radius implied by the coordinate strings: decimals given, or one arc-minute when both are converted whole minutes
    (e.g. 78.916667 = 78 deg 55 min), as the validator's location_precision rule counts them."""
    return max(parse.precision_uncertainty_m(lat_s, lon_s, lat) or 0, parse.dms_minute_cell_m(lat_s, lon_s, lat) or 0)


def decimal_location(lat_s, lon_s, lat):
    """Location class from the decimals given (rule of hpc/pangaea_adapter.py, plus the whole-minute case)."""
    unc = max(implied_radius_m(lat_s, lon_s, lat), 10.0)
    return ("rounded_coordinates" if unc > 100 else "precise_method_unstated"), unc, "inferred_from_decimal_precision"


def iso_date(s):
    s = (s or "").strip()
    m = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", s)     # dd/mm/yyyy, dd.mm.yyyy ('25/07/2015': day first)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else None
    return s if re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", s) else None


# ================================================================================================================
# 1. Palmtag et al. 2022
# ================================================================================================================
def name_tokens(s):
    """[(token, end offset in nfc(s))]: letter runs (upper case) and digit runs (leading zeros dropped)."""
    ns = nfc(s).replace("Å", "A")
    return [(str(int(m.group())) if m.group().isdigit() else m.group().upper(), m.end()) for m in re.finditer(r"[A-Za-z]+|\d+", ns)]


def name_key(s):
    """'HE T1-8' and 'HE-T1-8' and 'he t1 8' give the same key; 'T1-12' and 'T11-2' stay different."""
    return tuple(t for t, _ in name_tokens(s))


def palm_coord(s):
    """'68.341' -> (68.341, None); '50 04.891' (degrees decimal-minutes) -> (50.0815, decimals of the minutes)."""
    s = s.strip()
    if PLAIN.match(s):
        return float(s), None
    m = re.fullmatch(r"([-+]?\d+)\s+(\d+(?:\.(\d+))?)", s)
    if m:
        sign = -1 if m.group(1).startswith("-") else 1
        return sign * (abs(int(m.group(1))) + float(m.group(2)) / 60.0), len(m.group(3) or "")
    return None, None


def palm_unc(lat_s, lon_s, lat, lat_md, lon_md):
    if lat_md is None and lon_md is None:
        return implied_radius_m(lat_s, lon_s, lat)
    dlat, dlon = 0.5 * 10 ** (-(lat_md or 0)) / 60.0, 0.5 * 10 ** (-(lon_md or 0)) / 60.0
    return round(math.hypot(dlat * 111320.0, dlon * 111320.0 * math.cos(math.radians(lat))), 1)


def utm_inverse_wgs84(zone, e, n):
    """(lat, lon) of a northern-hemisphere UTM easting / northing on WGS84 (Krueger series, as hpc/canada_adapter.utm_inverse_grs80; mm-level)."""
    a, f = 6378137.0, 1 / 298.257223563
    k0, n3 = 0.9996, f / (2 - f)
    A = a / (1 + n3) * (1 + n3 ** 2 / 4 + n3 ** 4 / 64)
    b = (n3 / 2 - 2 * n3 ** 2 / 3 + 37 * n3 ** 3 / 96 - n3 ** 4 / 360, n3 ** 2 / 48 + n3 ** 3 / 15 - 437 * n3 ** 4 / 1440,
         17 * n3 ** 3 / 480 - 37 * n3 ** 4 / 840, 4397 * n3 ** 4 / 161280)
    d = (2 * n3 - 2 * n3 ** 2 / 3 - 2 * n3 ** 3 + 116 * n3 ** 4 / 45, 7 * n3 ** 2 / 3 - 8 * n3 ** 3 / 5 - 227 * n3 ** 4 / 45,
         56 * n3 ** 3 / 15 - 136 * n3 ** 4 / 35, 4279 * n3 ** 4 / 630)
    xi0, eta0 = n / (k0 * A), (e - 500000.0) / (k0 * A)
    xi = xi0 - sum(b[j] * math.sin(2 * (j + 1) * xi0) * math.cosh(2 * (j + 1) * eta0) for j in range(4))
    eta = eta0 - sum(b[j] * math.cos(2 * (j + 1) * xi0) * math.sinh(2 * (j + 1) * eta0) for j in range(4))
    chi = math.asin(math.sin(xi) / math.cosh(eta))
    lat = chi + sum(d[j] * math.sin(2 * (j + 1) * chi) for j in range(4))
    return math.degrees(lat), zone * 6 - 183 + math.degrees(math.atan2(math.sinh(eta), math.cos(xi)))


def palm_utm(fl, fo, cs, area):
    """UTM field coordinates of a pedon (R3-04) -> dict(lat, lon, unc, zone, e, n, how) or dict(fail=reason) or None (no numbers).
    The columns are headed 'Field coordinates, latitude / longitude' but the units row says 'text, easting' / 'text, northing': which number
    is which is decided by magnitude (easting 100 000-900 000 m, northing 1 000 000-9 400 000 m), whatever column it is in."""
    if not (fl or fo):
        return None
    if not (PLAIN.match(fl) and PLAIN.match(fo)):
        return {"fail": f"field coordinates are not two numbers ({fl!r}, {fo!r})"}
    m = PALM_UTM_RX.match(cs or "")
    if m:
        zone, band, zhow = int(m.group(1)), (m.group(2) or "N").upper(), f"zone {m.group(1)} from 'Coordinate sytem' {cs!r}"
        if band < "N":
            return {"fail": f"'Coordinate sytem' {cs!r} names a southern latitude band"}
    elif not cs and area in PALM_ZONE_UNSTATED:
        zone, zhow = PALM_ZONE_UNSTATED[area]
    else:
        return {"fail": f"no usable UTM zone ('Coordinate sytem' {cs!r})"}
    a, b = float(fl), float(fo)
    isE, isN = (lambda x: 100000 <= x <= 900000), (lambda y: 1000000 <= y <= 9400000)
    if isE(a) and isN(b):
        e, n, order = a, b, "easting in the 'latitude' column, northing in the 'longitude' column (as the units row says)"
    elif isE(b) and isN(a):
        e, n, order = b, a, "northing in the 'latitude' column, easting in the 'longitude' column"
    else:
        return {"fail": f"numbers {fl} / {fo} are not a UTM easting and northing (easting 100000-900000 m, northing 1000000-9400000 m): typo in the source?"}
    lat, lon = utm_inverse_wgs84(zone, e, n)
    de, dn = ((len(s.split(".")[1]) if "." in s else 0) for s in ((fl, fo) if e == a else (fo, fl)))
    unc = max(round(math.hypot(0.5 * 10 ** -de, 0.5 * 10 ** -dn), 1), 10.0)       # half the last unit of each number; floor 10 m (as for decimals)
    return {"lat": lat, "lon": lon, "unc": unc, "zone": zone, "e": e, "n": n,
            "how": f"UTM zone {zone}N E {e:g} N {n:g} -> WGS84 lat/lon (Krueger series; datum not stated, WGS84 assumed); {zhow}; {order}"}


def palm_transect(name):
    """'HE-T3-3' -> 'HE-T3', 'CH T1-2A' -> 'CH T1', 'Z2-10' -> 'Z2' (the pedon's transect, for the field-coordinate check)."""
    return re.sub(r"[-\s]+\d+[A-Za-z]?\s*$", "", name.strip())


def palm_utm_checks(P, sites):
    """Convert the UTM field coordinates of every pedon without standardized lat/lon (R3-04): p['utm'] = palm_utm(...) plus the study-site
    distance check (inside the old fallback circle) and the transect check (a pedon far from every other pedon of its transect, or with the
    same numbers as a pedon of another transect, is flagged)."""
    conv = []
    for p in P.values():
        d = p["d"]
        if (d["Standardized latitude"].strip() and d["Standardized longitude"].strip()):
            continue
        u = palm_utm(d["Field coordinates, latitude"].strip(), d["Field coordinates, longitude"].strip(), d["Coordinate sytem"].strip(), p["area"])
        if not u:
            continue
        p["utm"] = u
        if "fail" in u:
            continue
        cand = PALM_UTM_SITES.get(p["area"], (p["study"],))
        dist, site = min((parse.haversine_m(u["lat"], u["lon"], *sites[nfc(s)]), s) for s in cand)
        u["site_dist"], u["site"] = dist, site
        if dist > FALLBACK_UNC_M:
            u["fail"] = (f"converted point ({u['lat']:.5f}, {u['lon']:.5f}) lies {dist / 1000:.1f} km from the study-site point '{site}', outside "
                         f"its {FALLBACK_UNC_M / 1000:.0f} km circle: zone or numbers doubtful")
            continue
        conv.append(p)
    for p in conv:
        u, name = p["utm"], p["d"]["Pedon name"].strip()
        tr = palm_transect(name)
        mates = [q for q in conv if q is not p and q["area"] == p["area"] and palm_transect(q["d"]["Pedon name"]) == tr]
        if mates:
            gap = min(parse.haversine_m(u["lat"], u["lon"], q["utm"]["lat"], q["utm"]["lon"]) for q in mates)
            if gap > PALM_TRANSECT_GAP_M:
                u.setdefault("flags", []).append(f"lies {gap / 1000:.1f} km from the nearest other pedon of transect '{tr}': typo in the field numbers?")
        twins = [q["d"]["Pedon name"].strip() for q in conv if q is not p and (q["utm"]["e"], q["utm"]["n"]) == (u["e"], u["n"])
                 and palm_transect(q["d"]["Pedon name"]) != tr]
        if twins:
            u.setdefault("flags", []).append(f"same field coordinates as pedon(s) {', '.join(twins)} of another transect: copied numbers?")


def method_class(s):
    t = s.lower()
    if re.search(r"\b(fv|cyl\w*|block|bl|monolith|ring)\b", t):
        return "pit"
    if re.search(r"\b(pp\w?|pipe|rc|russian)\b", t):
        return "core"
    return None


PALM_ELEV_COLS = ("GPS elevation", "Elevation", "All elevations", "Estimated  elevation")     # (source-complete review, 2026-10-27) order of preference


def palm_elevation(d):
    """(source-complete review, 2026-10-27, repository_007) (surface elevation in m, how) of a pedon: GPS before stated before estimated (units row 'm apsl')."""
    for col in PALM_ELEV_COLS:
        v = (d.get(col) or "").strip()
        if PLAIN.match(v) and 0 <= float(v) <= 9000:
            return float(v), f"pedon-file column '{col}' as given: '{v}' (m above present sea level)"
    return None, None


def palm_shared_points(P):
    """(source-complete review, 2026-10-27, repository_007) {(lat text, lon text): (pedons, transects)} for standardized points given to the pedons of 2+ transects."""
    pts = defaultdict(list)
    for p in P.values():
        d = p["d"]
        sl, so = d["Standardized latitude"].strip(), d["Standardized longitude"].strip()
        if sl and so:
            pts[(sl, so)].append((d.get("Transect") or "").strip() or palm_transect(d["Pedon name"]))
    return {k: (len(v), len(set(v))) for k, v in pts.items() if len(set(v)) >= 2}


def palm_pedon(b, C, src, p, sites):
    d, name = p["d"], p["d"]["Pedon name"].strip()
    sid, fid = ids.stable("site", "palmtag2022", name), ids.stable("sf", "palmtag2022", name)
    p["site_id"], p["sf_id"] = sid, fid
    sl, so = d["Standardized latitude"].strip(), d["Standardized longitude"].strip()
    (lat, lat_md), (lon, lon_md) = palm_coord(sl), palm_coord(so)
    study = p["study"]
    slat, slon = sites[study]
    fl, fo, cs = d["Field coordinates, latitude"].strip(), d["Field coordinates, longitude"].strip(), d["Coordinate sytem"].strip()
    located = lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180
    if located:
        unc = max(palm_unc(sl, so, lat, lat_md, lon_md), 10.0)
        acc, basis = ("rounded_coordinates" if unc > 100 else "precise_method_unstated"), "inferred_from_decimal_precision"
        coords = f"{sl} {so}"
        crs = "decimal degrees" if lat_md is None else "degrees and decimal minutes"
        crs += " (columns 'Standardized latitude/longitude'; datum not stated)"
        site_note = None
        dist = parse.haversine_m(lat, lon, slat, slon)
        if dist > 100000:
            b.qc("site", sid, "adapter_far_from_study_site",
                 f"standardized coordinates are {dist / 1000:.0f} km from the study-site point '{study}'")
        C.counts["pedons_located"] += 1
        tr = (p.get("shared") or {}).get((sl, so))
        if tr:
            # (source-complete review, 2026-10-27, repository_007) one point for the pedons of several transects (Tulemalu: 16 pedons, TL 1 / TL 2 / TL 3) is a
            # site point, not the pedon's position: the decimals do not measure its distance from the pedon
            acc, unc, basis = "place_name_only", max(unc, PALM_SHARED_POINT_UNC_M), "class_default_convention"
            site_note = (f"the standardized coordinates {sl} {so} are shared by {tr[0]} pedons of {tr[1]} transects: a site point, not the pedon "
                         f"position; radius {PALM_SHARED_POINT_UNC_M / 1000:.0f} km covers the dataset's own study-site point 39 km away (PI 2026-10-28)")
            b.qc("site", sid, "adapter_shared_site_point", site_note)
            C.counts["pedons_at_a_point_shared_by_several_transects"] += 1
    elif p.get("utm") and "fail" not in p["utm"]:
        # UTM field coordinates converted (R3-04): the text as given stays in coords_as_given
        u = p["utm"]
        lat, lon, unc = round(u["lat"], 6), round(u["lon"], 6), u["unc"]
        acc, basis = ("rounded_coordinates" if unc > 100 else "precise_method_unstated"), "inferred_from_decimal_precision"
        coords = f"field coordinates as given (system: {cs or 'not stated'}): {fl} {fo}"
        crs = f"UTM zone {u['zone']}N" + (f" (as given: {cs})" if cs else " (not stated in the source; zone inferred)") + ", datum not stated (WGS84 assumed)"
        site_note = (f"position converted from the UTM field coordinates (R3-04): {u['how']}; {u['site_dist'] / 1000:.1f} km from the "
                     f"study-site point '{u['site']}'")
        b.qc("site", sid, "adapter_utm_converted", site_note)
        if not cs:
            b.qc("site", sid, "adapter_utm_zone_inferred", f"UTM zone {u['zone']}N inferred for study area '{p['area']}': " + PALM_ZONE_UNSTATED[p["area"]][1])
            C.counts["pedons_utm_zone_inferred"] += 1
        for fl_ in u.get("flags", []):
            b.qc("site", sid, "adapter_utm_suspect", f"UTM field coordinates {fl} {fo}: {fl_}; converted as given")
            C.flags["pedon_utm_suspect"] += 1
        C.counts["pedons_located_from_utm"] += 1
        C.counts[f"pedons_located_from_utm:{p['area']}"] += 1
    else:
        lat, lon, acc, unc, basis = slat, slon, "place_name_only", FALLBACK_UNC_M, "class_default_convention"
        coords = f"field coordinates as given (system: {cs or 'not stated'}): {fl} {fo}".strip() if (fl or fo) else None
        crs = cs or None
        site_note = (f"pedon coordinates are not given in decimal degrees; placed at the study-site point '{study}' "
                     f"({slat}, {slon}) of coordinates-study-sites.csv; radius is a convention ({FALLBACK_UNC_M:.0f} m)")
        if p.get("utm"):                                            # UTM numbers given but not convertible (R3-04)
            site_note += f"; the UTM field coordinates were not converted: {p['utm']['fail']}"
            C.counts["pedons_utm_not_converted"] += 1
        b.qc("site", sid, "adapter_location_fallback", site_note)
        C.counts["pedons_at_study_site_point"] += 1
        C.counts["pedons_at_study_site_point_with_utm_text" if coords else "pedons_at_study_site_point_no_coordinates"] += 1
    classes = {method_class(m) for m in p["methods"]} - {None}
    sf_type = "core" if classes == {"core"} else "pit"
    C.counts[f"sf_type_{sf_type}"] += 1
    depth = d["Depth of collected pedon"].strip()
    date = iso_date(d["Collection date"])
    if d["Collection date"].strip():
        C.counts["pedon_dates_given"] += 1
        C.counts["pedon_dates_parsed_to_iso"] += bool(date)       # other forms ('Aug-17', '06.08.11', ranges) stay verbatim in date_as_given
    elev, elev_how = palm_elevation(d)
    if elev is not None:
        C.counts["pedon_elevations"] += 1
    add_site_sf(b, site_id=sid, sf_id=fid, name=name, lat=lat, lon=lon, acc=acc, unc=unc, basis=basis, coords=coords,
                crs=crs, sf_type=sf_type, label=name, region=p["area"], site_note=site_note,
                date_start=date, surface_elevation_m=elev, elevation_method=elev_how,
                device_as_given="; ".join(sorted(m for m in p["methods"] if method_class(m)))[:400] or None,
                total_length_m=float(depth) / 100.0 if PLAIN.match(depth) else None,
                note=f"pedon of study area '{p['area']}' (study site '{study}'); feature type: "
                     + ("core (only pipe / Russian-corer methods listed in the additional-data file)" if classes == {"core"} else
                        "pit (a block or cylinder method is listed in the additional-data file)" if classes else
                        "pit (no sampling method listed: soil pedon default)")
                     + "; total_length_m = 'Depth of collected pedon' (cm) / 100")
    loc = f"row Pedon name={name} #{p['i']}"
    b.add("occurrence", {"occurrence_id": ids.stable("occ", "sampling_feature", fid, src, loc), "entity_kind": "sampling_feature",
                         "entity_id": fid, "source_id": src, "source_locator": loc, "label_as_given": name,
                         "lat_as_given": sl or None, "lon_as_given": so or None, "elevation_as_given": None,
                         "date_as_given": d["Collection date"].strip() or None,
                         "extra_as_given": jdump({k: v for k, v in d.items() if v.strip()}), "match_assertion_id": None,
                         "note": None})
    C.counts["pedon_features"] += 1


def palm_material(tex, landcover, name, oc=None):
    """(material code, rule). oc = the sample's loaded organic carbon in % (None when there is none, or it is a placeholder or a copy).
    (source-complete review, 2026-10-27, repository_007) texture 4 = Bedrock -> MAT_ROCK; a label naming ice ('ICE', 'Pure ice') -> MAT_ICE; decision I (2026-10-27): the
    organic-carbon cut (OC_ORG_CUT) works both ways, so a measured OC decides between MAT_SED and MAT_ORG whatever the texture class or label says."""
    if PALM_ICE_LABEL.search(name or ""):
        return "MAT_ICE", "the sample name names pure ice ('ICE' / 'Pure ice'): ground ice (SC 2026-10-27)"
    if tex == "4":
        return "MAT_ROCK", "source texture class 4 = Bedrock (SC 2026-10-27)"
    if tex:
        said = ("MAT_ORG", "source texture class 5 = Org,peat") if tex == "5" else \
               ("MAT_SED", f"source texture class {tex} = {TEXTURE.get(tex, '?')}")
    elif re.search(r"peat", landcover, re.I):
        said = "MAT_ORG", f"texture blank; land cover names peat ('{landcover}')"
    elif ORG_HORIZON.search(name):
        said = "MAT_ORG", "texture blank; organic horizon designation (O, Oi, Oe, Oa, OL, Oijj, Oif ...) in the sample name"
    else:
        said = "MAT_SED", "default: mineral soil material (texture blank, no peat or organic horizon stated)"
    if oc is None:
        return said[0], said[1] + "; no organic carbon measured"
    mat = "MAT_ORG" if oc >= OC_ORG_CUT else "MAT_SED"
    if mat == said[0]:
        return mat, f"{said[1]}; organic C {oc:g} % agrees (cut {OC_ORG_CUT:g} %)"
    return mat, (f"organic C {oc:g} % {'>=' if mat == 'MAT_ORG' else '<'} {OC_ORG_CUT:g} % ({CUT_REF}; PI I 2026-10-27: the cut works both ways) "
                 f"overrides '{said[1]}'")


def palm_gapfill(rows):
    """(source-complete review, 2026-10-27, repository_007) {row index: {column: derivation text}} for the gap-filled values of ONE pedon. rows = [(i, d)] in file order.
    The sample file is a stock-calculation table: a row with a dry bulk density but no sample volume, no wet bulk density, no C and no N
    (150 rows, Abisko and Tulemalu) carries a DBD filled from the adjacent measured layers (their mean, or a copy of one); a DBD of 2.65 g/cm3
    (with WBD 2.65) is the assumed density of mineral grains on bedrock / stone layers (14 rows). A C on a row without sample volume, wet bulk density
    and N that equals the C of an adjacent layer is a copy too (Aktru 'no sample, stones')."""
    blank = lambda d, c: not (d.get(c) or "").strip()
    meas = lambda d: not blank(d, "Sample volume (cm3)") or not blank(d, "Wet bulk density (g/cm3)")
    depth = lambda d: (fnum(d.get("Upper sample depth")), fnum(d.get("Lower sample depth")))
    out = defaultdict(dict)
    for i, d in rows:
        dbd = fnum(d.get("Dry bulk density  (g/cm3)"))
        if dbd is not None and abs(dbd - PALM_DBD_GRAIN) < 1e-9:
            out[i]["Dry bulk density  (g/cm3)"] = (f"{PALM_DBD_GRAIN} g/cm3 is the assumed density of mineral grains written on a bedrock / stone layer "
                                                    "(sample volume and C are placeholders), not a measured dry bulk density")
            if abs((fnum(d.get("Wet bulk density (g/cm3)")) or 0) - PALM_DBD_GRAIN) < 1e-9:
                out[i]["Wet bulk density (g/cm3)"] = f"{PALM_DBD_GRAIN} g/cm3 = the assumed grain density (placeholder), not a measured wet bulk density"
            continue
        t, b_ = depth(d)
        mdbd = [(depth(e), fnum(e.get("Dry bulk density  (g/cm3)"))) for _, e in rows
                if e is not d and meas(e) and fnum(e.get("Dry bulk density  (g/cm3)")) is not None]
        above = [(de[1], v) for de, v in mdbd if de[1] is not None and t is not None and de[1] <= t + 1e-9]
        below = [(de[0], v) for de, v in mdbd if de[0] is not None and b_ is not None and de[0] >= b_ - 1e-9]
        up = max(above)[1] if above else None             # the deepest measured layer above, the shallowest below
        dn = min(below)[1] if below else None
        if dbd is not None and not meas(d) and blank(d, "C ea (%) and LOI") and blank(d, "N %"):
            if up is not None and dn is not None and abs(dbd - round((up + dn) / 2, 2)) <= 0.0051:
                how = f"the mean of the adjacent measured layers ({up:g} above, {dn:g} below)"
            elif dbd in (up, dn):
                how = f"a copy of the adjacent measured layer ({dbd:g})"
            else:
                how = "not measured on this layer (probably interpolated: the source gives no method)"
            out[i]["Dry bulk density  (g/cm3)"] = (f"gap-filled: the row has a DBD but no sample volume, wet bulk density, C or N (a layer of the "
                                                    f"stock calculation that was not sampled); the value is {how}")
        c = fnum(d.get("C ea (%) and LOI"))
        if c and not meas(d) and blank(d, "N %"):
            cu = [(depth(e)[1], fnum(e.get("C ea (%) and LOI"))) for _, e in rows if e is not d and fnum(e.get("C ea (%) and LOI"))
                  and depth(e)[1] is not None and t is not None and depth(e)[1] <= t + 1e-9]
            cd = [(depth(e)[0], fnum(e.get("C ea (%) and LOI"))) for _, e in rows if e is not d and fnum(e.get("C ea (%) and LOI"))
                  and depth(e)[0] is not None and b_ is not None and depth(e)[0] >= b_ - 1e-9]
            near = {x[1] for x in (max(cu) if cu else None, min(cd) if cd else None) if x}
            if c in near:
                out[i]["C ea (%) and LOI"] = (f"copied: the row has no sample volume, wet bulk density or N, and its C ({c:g} %) equals the C of the "
                                              "adjacent layer (a layer of the stock calculation that was not sampled)")
    return out


def palm_duplicates(rows):
    """(source-complete review, 2026-10-27, repository_007) row indexes of duplicate sample rows of ONE pedon: same sample name and depths as an earlier row, and every
    non-empty cell equal to that row's cell (LF-T1-03 0 - 3 exact copy; KU-EXP1-4 0 - 4 second copy repeats N, WBD, DBD of the first)."""
    out, seen = {}, []
    for i, d in rows:
        key = (d.get("Sample name with depth", "").strip(), d.get("Upper sample depth", "").strip(), d.get("Lower sample depth", "").strip())
        for j, e in seen:
            ekey = (e.get("Sample name with depth", "").strip(), e.get("Upper sample depth", "").strip(), e.get("Lower sample depth", "").strip())
            if ekey == key and all((e.get(k) or "").strip() == v.strip() for k, v in d.items() if (v or "").strip()):
                out[i] = j
                break
        else:
            seen.append((i, d))
    return out


def palm_add_assign(srows, add):
    """(source-complete review, 2026-10-27, repository_007) {sample row index: additional-data row} by sample name ('Match field', col 3, or col 2; normalised tokens).
    A name with one sample row and one additional-data row is paired; otherwise the depths (cols 12/13 against 'Upper/Lower sample depth')
    must single out one row on each side. Unpaired names are left alone (no value is put on a row it may not belong to)."""
    am = defaultdict(list)
    for r in add[3:]:
        if len(r) > 3 and r[1].strip() != "Pedon name":
            for k in {name_key(r[3]), name_key(r[2])} - {()}:
                if not any(x is r for x in am[k]):
                    am[k].append(r)
    sk = defaultdict(list)
    for i, d in srows:
        sk[name_key(d.get("Sample name with depth", ""))].append((i, d))
    out = {}
    for k, ss in sk.items():
        aa = am.get(k, [])
        if not aa:
            continue
        if len(ss) == 1 and len(aa) == 1:
            out[ss[0][0]] = aa[0]
            continue
        for i, d in ss:
            t, b_ = fnum(d.get("Upper sample depth")), fnum(d.get("Lower sample depth"))
            hit = [a for a in aa if len(a) > 13 and fnum(a[12]) == t and fnum(a[13]) == b_]
            same = [x for x in ss if (fnum(x[1].get("Upper sample depth")), fnum(x[1].get("Lower sample depth"))) == (t, b_)]
            if len(hit) == 1 and len(same) == 1:
                out[i] = hit[0]
    return out


def acell(arow, what):
    """A cell of an additional-data row by its PALM_ADD_COLS name ('' when absent or a missing-value code)."""
    if not arow:
        return ""
    j = PALM_ADD_COLS[what][0]
    v = arow[j].strip() if len(arow) > j else ""
    return "" if v in PALM_ADD_MISSING else v


def palm_14c(raw):
    """(source-complete review, 2026-10-27, repository_007) one '14C date' cell -> [(label, kind, value, unc, censoring, text)] with kind 'age' (yr BP) | 'pmc' | 'modern'.
    '9970±60 BP', '1730 ± 35' (units row yr BP), '>49000', '150.84 ± 0.36 pMC', 'Modern', 'A: 9119 ± 79; B:14955 ± 298' (two dates); a plain number
    with decimals between 100 and 200 (Lena Delta '158.58', '104.69') is pMC (no age has hundredths); anything else -> [] (not read)."""
    s = (raw or "").strip()
    parts = [p_.strip() for p_ in s.split(";") if p_.strip()] if ";" in s else [s]
    out = []
    for part in parts:
        lab = None
        m = re.match(r"^([A-Z])\s*:\s*(.+)$", part)
        if m:
            lab, part = m.group(1), m.group(2)
        if re.fullmatch(r"modern", part, re.I):
            out.append((lab, "modern", None, None, "lt", part))
            continue
        m = PALM_14C.match(part)
        if not m:
            return []
        cens, val, unc, unit = m.group(1), float(m.group(2)), fnum(m.group(3)) if m.group(3) else None, (m.group(4) or "").lower()
        if unit == "pmc" or (not unit and unc is None and "." in m.group(2) and 100 < val < 200):
            out.append((lab, "pmc", val, unc, "none", part))
        else:
            out.append((lab, "age", val, unc, {"<": "lt", ">": "gt"}.get(cens, "none"), part))
    return out


def palm_flags(var, x, wbd, dbd):
    out = []
    if x is None or var in PALM_ISO_RANGE:                # (source-complete review, 2026-10-27) delta values are signed: checked against PALM_ISO_RANGE instead
        return out
    if x < 0:
        out.append(("negative", "negative value"))
    if x == 0:
        out.append(("zero", "zero value; may be a placeholder or below detection (the source states no convention)"))
    if var in ("dry_bulk_density", "wet_bulk_density") and x > 2.7:
        out.append(("density_gt_2.7", f"{x} g/cm3 exceeds the density of mineral grains (about 2.65 g/cm3)"))
    if var == "wet_bulk_density" and dbd is not None and x < dbd:
        out.append(("wet_lt_dry", "wet bulk density is lower than the dry bulk density of the same sample"))
    if var == "dry_bulk_density" and wbd is not None and x > wbd:
        out.append(("wet_lt_dry", "dry bulk density is higher than the wet bulk density of the same sample"))
    return out


PALM_C_TOL = 0.015                                  # % C: a sample-file value equals an additional-data value within this


def canon_hdr(h):
    return re.sub(r"\s+", "", h or "").lower()


def palm_c_basis(raw, cands):
    """('EA' | 'LOI' | None, text) for one 'C ea (%) and LOI' value from the additional-data rows of the same sample name."""
    x = fnum(raw)
    if x is None or not cands:
        return None, "no additional-data row with this sample name: EA or LOI not known"
    for ea, cl in cands:
        if ea is not None and abs(ea - x) <= PALM_C_TOL:
            return "EA", f"equals 'C (EA)' {ea:g} of the additional-data file: elemental-analyser carbon"
    for ea, cl in cands:
        if ea is None and cl is not None and abs(cl - x) <= PALM_C_TOL:
            return "LOI", f"equals 'C (LOI-derived)' {cl:g} of the additional-data file ('C (EA)' empty): carbon derived from LOI by the authors"
    for ea, cl in cands:
        # Spasskaya Pad, Herschel Island, Ny-Alesund: 'C (LOI-derived)' is written as a fraction rounded to 0.01 (0.4 for 39.89 %)
        if ea is None and cl is not None and abs(cl * 100 - x) <= 0.5 + 1e-9:
            return "LOI", (f"matches 'C (LOI-derived)' {cl:g} of the additional-data file written as a fraction rounded to 0.01 "
                           f"(x100 = {cl * 100:g} %, 'C (EA)' empty): carbon derived from LOI by the authors")
    return None, "the additional-data row(s) of this sample name give neither the same EA nor the same LOI-derived value: basis not known"


def palm_c_placeholder(raw, cands):
    """True when a 'C ea (%) and LOI' value is 0 and no additional-data row of the sample gives 'C (EA)' = 0 (verification round 4, repository_323)."""
    return fnum((raw or "").strip()) == 0 and not any(ea == 0 for ea, _ in cands)


PALM_WL_ROTATED = set()          # (verification round 6, 2026-10-29) pedon keys (name_key()[:4]) whose sample-file water loss is a rotation of the additional-data one
PALM_WL_ROT_TOL = 0.015         # % points: two water-loss prints are the same value


def palm_wl_rotated(items):
    """(R6 2026-10-29, repository_456: Ny-Alesund NA T 2-8, 67.5 belongs to 0-1 OL2, 69.68 to 0-6 OL1, 23.74 to 0-3,5) pedon keys whose sample-file
    'Water loss after drying' values, on the rows where they differ from the additional-data 'Water loss after drying 105C' of the same sample name,
    are the additional-data values of OTHER samples of the same pedon (a rotation, >= 2 rows): the additional-data file has them on the right rows.
    items: [(row #, sample-file row, additional-data row or None)]."""
    by = defaultdict(list)
    for _i, d, arow in items:
        w, aw = fnum((d.get("Water loss after drying") or "").strip()), fnum(acell(arow, "wl105")) if arow else None
        if w is not None and aw is not None:
            by[name_key(d.get("Sample name with depth") or "")[:4]].append((w, aw))
    out = set()
    for k, pairs in by.items():
        bad = [(w, aw) for w, aw in pairs if abs(w - aw) > PALM_WL_ROT_TOL]
        if len(bad) < 2:
            continue
        sv, av = sorted(w for w, _ in bad), sorted(aw for _, aw in bad)
        if all(abs(x - y) <= PALM_WL_ROT_TOL for x, y in zip(sv, av)):
            out.add(k)
    return out


def palm_na_fix(name, d, arow, cands):
    """(source-complete review, 2026-10-27, repository_007) {sample-file column: (raw, additional-data column name, note)} for the Ny-Alesund rows whose sample-file
    C / water loss sit on the wrong row (PALM_NA_MISALIGNED pedons only, and only where the sample-file value differs from the additional-data
    row of the same sample name). raw None = the additional-data row has no value: nothing is loaded for that column.
    (R6 2026-10-29, repository_456) also the water loss of a pedon whose sample-file column is a rotation of the additional-data one (PALM_WL_ROTATED)."""
    if name_key(name)[:4] in PALM_WL_ROTATED and name_key(name)[:4] not in PALM_NA_MISALIGNED and arow:
        w, aw = (d.get("Water loss after drying") or "").strip(), acell(arow, "wl105")
        if fnum(w) is not None and fnum(aw) is not None and abs(fnum(aw) - fnum(w)) > PALM_WL_ROT_TOL:
            return {"Water loss after drying": (aw, "Water loss after drying 105C [%]",
                                                f"the sample-file value {w} belongs to another sample of this pedon (the column is rotated among the "
                                                "pedon's rows: a source error); the value of this sample is taken from the additional-data file by "
                                                "sample name (R6 2026-10-29)")}
        return {}
    if name_key(name)[:4] not in PALM_NA_MISALIGNED or not arow:
        return {}
    out = {}
    c = (d.get("C ea (%) and LOI") or "").strip()
    if fnum(c) is not None and palm_c_basis(c, cands)[0] is None:
        out["C ea (%) and LOI"] = (acell(arow, "c_loi") or None, "C (LOI-derived)",
                                   f"the sample-file value {c} sits on the wrong row (Ny-Alesund pedon whose C column is in numeric depth order while the "
                                   "names are sorted as text: a source error); the value of this sample is taken from the additional-data file by sample name")
    w = (d.get("Water loss after drying") or "").strip()
    aw = acell(arow, "wl105")
    if fnum(w) is not None and (fnum(aw) is None or abs(fnum(aw) - fnum(w)) > 0.015):
        out["Water loss after drying"] = (aw or None, "Water loss after drying 105C [%]",
                                          f"the sample-file value {w} sits on the wrong row (same source error as the C column of this pedon); the value "
                                          "of this sample is taken from the additional-data file by sample name")
    return out


def palm_state(d, arow):
    """(source-complete review, 2026-10-27, repository_007, decision A) (state, raw as given, column, locator, note, doubtful) of the sample's frozen state, or None.
    Written into sample.frozen_state / frozen_state_as_given (palm_state_fields)."""
    pf, mu = (d.get(PALM_PF_COL) or "").strip(), acell(arow, "major_unit")
    if pf in PALM_PF_STATE:
        state, note, doubt = PALM_PF_STATE[pf], None, False
        if pf == "0(g)":
            note = "'0(g)': the '(g)' is not explained in the dataset; read as 0 (not permafrost)"
        if state == "unfrozen" and PALM_MU_FROZEN.search(mu):
            state, doubt = "frozen", True
            note = (f"PF {pf} (not permafrost), but the additional-data 'Major Unit' is '{mu}': frozen at sampling (seasonal frost), not permafrost")
        elif (state == "frozen" and mu.lower() == "al") or (state == "unfrozen" and mu.lower().rstrip("?") == "pf"):
            doubt = True
            note = f"PF {pf} disagrees with the additional-data 'Major Unit' '{mu}'; PF used"
        return state, pf, PALM_PF_COL, f'column "{PALM_PF_COL}"', note, doubt
    if not pf and mu.lower() in PALM_MU_STATE:
        return (PALM_MU_STATE[mu.lower()], mu, "Major Unit (additional-data file)", 'additional-data column "Major Unit"',
                "'PF' is blank in the sample file; state from the additional-data 'Major Unit' of the same sample name", False)
    return None


def palm_state_fields(b, C, sid, st):
    """(source-complete review, 2026-10-27, decision A as corrected by the coding assistant) {frozen_state, frozen_state_as_given} of a sample from palm_state(), a note for the
    sample note, and a qc issue when the additional-data Major Unit disagrees with PF."""
    if not st:
        return {"frozen_state": None, "frozen_state_as_given": None}, None
    state, raw, given, _, note, doubt = st
    C.counts[f"frozen_state:{state}"] += 1
    if doubt:
        b.qc("sample", sid, "frozen_state_evidence", f"frozen state '{state}' from {given} = '{raw}': {note}")
        C.flags["frozen_state_evidence_disagrees"] += 1
    return {"frozen_state": state, "frozen_state_as_given": f"{given} = {raw}"}, note


def palm_sample(b, C, src, i, d, fid, how, rem=None, cmap=None, arow=None, gap=None):
    """One sample-file row -> sample, occurrence, position, measurements. arow = the additional-data row of the sample (palm_add_assign), gap =
    {column: derivation} of the gap-filled values of the row (palm_gapfill)."""
    name = d["Sample name with depth"].strip()
    sid = ids.stable("smp", fid, "row", i)
    loc = f"row Sample name with depth={name} #{i}"
    tex_col = next(k for k in d if k.startswith("Texture"))
    tex, lc = d[tex_col].strip(), d["Land cover"].strip()
    gap = gap or {}
    occ = ids.stable("occ", "sample", sid, src, loc)
    cands = (cmap or {}).get(name_key(name), [])
    # audit R4 (repository_323), 2026-10-24: a 'C ea (%) and LOI' of 0 is a placeholder unless the additional-data file gives 'C (EA)' = 0
    # for the sample: the other zeros sit on layers that were never analysed ('not collected' / Field volume 'NoData', no LOI550, or
    # 'C (LOI-derived)' 0 against an LOI550 of 29.65) or on bedrock / stone layers without an additional-data row (Coarse material 100,
    # DBD 2.65 = mineral grain density). Not loaded as a value; the 0 stays in extra_as_given.
    c_placeholder = palm_c_placeholder(d.get("C ea (%) and LOI", ""), cands)
    nafix = palm_na_fix(name, d, arow, cands)                     # (source-complete review, 2026-10-27) Ny-Alesund values on the wrong row
    # the organic carbon that decides the material (decision I): the loaded C value, not a placeholder, a copy or a wrong-row value
    if "C ea (%) and LOI" in nafix:
        oc = fnum(nafix["C ea (%) and LOI"][0])
    elif c_placeholder or "C ea (%) and LOI" in gap:
        oc = None
    else:
        oc = fnum(d.get("C ea (%) and LOI"))
    mat, rule = palm_material(tex, lc, name, oc)
    C.counts[f"material_{mat}"] += 1
    fz, fz_note = palm_state_fields(b, C, sid, palm_state(d, arow))      # (source-complete review, 2026-10-27, decision A) frozen state of the sample
    b.add("sample", {"sample_id": sid, "label": name, "sf_id": fid, "sample_kind": "field_sample", "material_type_code": mat,
                     "material_as_given": TEXTURE.get(tex) if tex else None, "physical_status": "unknown",
                     "existence_evidence": "listed_in_dataset", **fz,
                     "note": f"material: {rule} (adapter rule); pedon link: {how}" + (f"; frozen state: {fz_note}" if fz_note else "")})
    for k in PALM_NOT_MAPPED:
        if d.get(k, "").strip():
            C.kept_verbatim[k] += 1
    top_s, bot_s = d["Upper sample depth"].strip(), d["Lower sample depth"].strip()
    top, bot = (float(top_s) if PLAIN.match(top_s) else None), (float(bot_s) if PLAIN.match(bot_s) else None)
    if add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
        C.counts["positions"] += 1
    elif top is not None and bot is not None:
        b.qc("sample", sid, "position_order", f"upper depth {top_s} > lower depth {bot_s} (cm, as given): no position row loaded; "
             "both values are in the occurrence extra_as_given")
        C.flags["depth_top_gt_bottom"] += 1
    m = DEPTH_RANGE.match(rem) if rem is not None and top is not None and bot is not None else None
    if m:                                                          # the sample name repeats the depth: do the two agree?
        na, nb = (float(x.replace(",", ".")) for x in m.groups())
        if abs(na - top) > 1 or abs(nb - bot) > 1:
            b.qc("sample", sid, "depth_name_vs_columns", f"depth in the sample name ({na} to {nb}) differs by more than 1 cm from the depth "
                 f"columns ({top_s} to {bot_s}); both kept as given")
            C.flags["depth_name_vs_columns"] += 1
    wbd, dbd = fnum(d.get("Wet bulk density (g/cm3)")), fnum(d.get("Dry bulk density  (g/cm3)"))
    loaded = set()                                                 # sample-file columns loaded as given (the rest stays in extra_as_given)
    for col, var, unit in PALM_VARS:
        raw = d.get(col, "").strip()
        if not raw:
            continue
        if col == "C ea (%) and LOI" and c_placeholder:
            C.counts["soc_zero_placeholder_not_loaded"] += 1      # audit R4 (repository_323)
            continue
        locator, fixnote = f'column "{col}"', None
        if col in nafix:
            raw, acol, fixnote = nafix[col]
            C.counts[f"ny_alesund_wrong_row:{col}"] += 1
            if raw is None:
                C.counts[f"ny_alesund_wrong_row_no_value_in_additional_data:{col}"] += 1
                continue
            locator = f'additional-data column "{acol}"'
        pv = parse.parse_value(raw)
        if pv["value_num"] is None and pv["censoring"] == "none":
            C.counts[f"non_numeric_{col}: {raw}"] += 1            # 'NC', 'not inserted': not a result
            continue
        x = pv["value_num"]
        flags = palm_flags(var, x, wbd, dbd)
        derived, derivation = 0, None
        # (source-complete review, 2026-10-27, repository_007) checks of the new columns and of the gap-filled values
        if var == "water_content_volumetric" and x is not None and x > 1:
            flags.append(("vwc_gt_1", f"a volumetric fraction of {x} exceeds 1"))
        if var in PALM_ISO_RANGE and x is not None and not PALM_ISO_RANGE[var][0] <= x <= PALM_ISO_RANGE[var][1]:
            lo, hi = PALM_ISO_RANGE[var]
            flags.append(("iso_out_of_range", f"{x} per mil lies outside the usual range of soil organic matter ({lo:g} to {hi:g})"))
        if var == "water_content_gravimetric_wet" and x is not None and wbd and dbd is not None and col not in nafix:
            exp = (wbd - dbd) / wbd * 100
            if abs(x - exp) > PALM_WL_TOL:
                flags.append(("wl_vs_densities", f"differs by more than {PALM_WL_TOL:g} points from (WBD - DBD) / WBD x 100 = {exp:.1f} of the same row"))
        if var == "dry_bulk_density" and x and fnum(acell(arow, "dbd")):
            ad = fnum(acell(arow, "dbd"))
            if max(x / ad, ad / x) > PALM_DBD_CONFLICT:
                flags.append(("dbd_vs_additional_data", f"the additional-data file gives a dry bulk density of {ad:g} g/cm3 for the same sample "
                                                        "(from its own wet / dry weights and volume): which one is right cannot be told"))
        if col in gap:
            derived, derivation = 1, gap[col]
            flags.append(("gap_filled", "not measured on this sample: " + gap[col]))
        for code, _ in flags:
            C.flags[f"{var}:{code}"] += 1
        note = ("; ".join(t for _, t in flags) + "; value kept as given") if flags else None
        note = "; ".join(t for t in (fixnote, note) if t) or None
        if col == "C ea (%) and LOI":
            basis, why = ("LOI", "is the additional-data 'C (LOI-derived)' of this sample") if col in nafix else palm_c_basis(raw, cands)
            C.counts[f"soc_basis_{basis or 'unknown'}"] += 1
            note = "; ".join(x_ for x_ in ("the authors use this column as soil organic carbon (EA, or LOI-derived where EA is empty); "
                                           f"this value {why}", note) if x_)
            if basis == "LOI":
                # audit R4 (repository_250/258/270/281/444/486), 2026-10-24: LOI-derived carbon ('C (EA)' empty) is organic_carbon_from_loi,
                # as the PermHg SOC_inst = 'LOI' values (R3-06); EA carbon stays total_organic_carbon
                var = "organic_carbon_from_loi"
                derivation = "; ".join(t for t in (("soil organic carbon derived from loss on ignition (LOI550) by the data providers (additional-data "
                                                    "column 'C (LOI-derived)'); the conversion is not given in the dataset"), derivation) if t)
                derived = 1
        add_measurement(b, src, subj=("sample_id", sid), var=var, given=col, raw=raw, unit=unit, locator=locator,
                        loc=loc, occ=occ, flag="questionable" if flags else "unchecked", derived=derived, derivation=derivation,
                        note=note, norm=PALM_NORM.get(var))
        if col not in nafix:
            loaded.add(col)
    # (source-complete review, 2026-10-27, repository_007, decision A) frozen state of the sample
    if (fz["frozen_state_as_given"] or "").startswith(PALM_PF_COL):
        loaded.add(PALM_PF_COL)                                    # kept in sample.frozen_state_as_given
    palm_add_values(b, C, src, sid, loc, occ, arow)
    extra = {k: v for k, v in d.items() if v.strip() and k not in loaded and k != "Sample name with depth"}
    if arow:
        extra["additional-data row (Match field)"] = arow[3].strip() if len(arow) > 3 else None
    b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src,
                         "source_locator": loc, "label_as_given": name, "lat_as_given": None, "lon_as_given": None,
                         "elevation_as_given": None, "date_as_given": None,
                         "extra_as_given": jdump(extra), "match_assertion_id": None,
                         "note": None})
    return sid


def palm_add_values(b, C, src, sid, loc, occ, arow):
    """(source-complete review, 2026-10-27, repository_007) the additional-data values of one sample: LOI550, LOI950 (loss_on_ignition with the temperature as the
    method) and the 14C date (radiocarbon_age with error and censoring; pMC as f14c; 'Modern' as an age below 0 yr BP)."""
    if not arow:
        return
    for what, label, desc in (("loi550", "LOI550", "loss on ignition at 550 C: ((DW105 - DW550) / DW105) x 100 (organic matter)"),
                              ("loi950", "LOI950", "loss on ignition between 550 and 950 C: ((DW550 - DW950) / DW105) x 100 (carbonate proxy)")):
        raw = acell(arow, what)
        if not raw:
            continue
        if fnum(raw) is None:
            C.counts[f"non_numeric_{label}: {raw}"] += 1
            continue
        mid = ids.stable("mth", "palmtag2022", label)
        b.add("method", {"method_id": mid, "method_code": None, "name_as_given": label, "instrument": None, "standard_ref": None,
                         "description": desc + " (additional-data file of Palmtag et al. 2022)", "source_id": src})
        x = fnum(raw)
        flags = [t for c_, t in (("neg", "negative value"), ("gt100", "above 100 %")) if (c_ == "neg" and x < 0) or (c_ == "gt100" and x > 100)]
        # (R6 2026-10-29, repository_294/310/383) the two LOI share the vocabulary code loss_on_ignition (temperature as qualifier, vocab): the
        # temperature is the method (one method per temperature) and is said in the note, so LOI950 (a carbonate proxy) is never read as organic LOI
        qual = (f"temperature qualifier: {'550 C (organic matter)' if what == 'loi550' else '550-950 C (carbonate proxy: not organic matter, never organic carbon)'}"
                f"; {desc}")
        add_measurement(b, src, subj=("sample_id", sid), var="loss_on_ignition", given=f"{label} (additional-data file)", raw=raw, unit="%",
                        locator=f'additional-data column "{label}"', loc=loc, occ=occ,
                        method=mid, flag="questionable" if flags else "unchecked",
                        note="; ".join(x for x in (("; ".join(flags) + "; value kept as given") if flags else None, qual) if x))
        C.counts[f"loss_on_ignition:{label}"] += 1
    raw = acell(arow, "c14")
    if not raw:
        return
    dates = palm_14c(raw)
    if not dates:
        C.counts[f"c14_not_read: {raw}"] += 1
        return
    for lab, kind, val, unc, cens, text in dates:
        locator = 'additional-data column "14C date"' + (f" (date {lab})" if lab else "")
        given = "14C date (additional-data file; units row yr BP)"
        if kind == "pmc":
            inferred = "pmc" not in text.lower()
            row = add_measurement(b, src, subj=("sample_id", sid), var="f14c", given=given, raw=raw if not lab else text, unit="pMC",
                                  locator=locator, loc=loc, occ=occ, unc=unc, flag="questionable" if inferred else "unchecked",
                                  norm=("dimensionless", 0.01, "x0.01: pMC / 100 = F14C"),
                                  note="; ".join(t for t in (
                                      "percent modern carbon; the uncertainty is kept in pMC" if unc is not None else "percent modern carbon",
                                      f"printed as a plain number ({text}) under '14C date' (yr BP): a value with hundredths between 100 and 200 is pMC "
                                      "(no age has hundredths); unit inferred" if inferred else None) if t))
            row.update({"value_num": val, "value_low": None, "value_high": None, "value_text": None, "censoring": "none", "detection_limit": None,
                        "value_norm": float(f"{val / 100.0:.12g}"), "value_low_norm": None, "value_high_norm": None})
            C.counts["c14:f14c_from_pmc" + ("_inferred" if inferred else "")] += 1
            continue
        row = add_measurement(b, src, subj=("sample_id", sid), var="radiocarbon_age", given=given, raw=raw if not lab else text, unit="yr BP",
                              locator=locator, loc=loc, occ=occ, unc=unc,
                              note=("modern carbon: conventional age below 0 yr BP (censoring lt 0); no numeric age" if kind == "modern" else
                                    "censored: older than the dating limit" if cens == "gt" else
                                    f"two dates for one sample in the source cell ('{raw}'); this is date {lab}" if lab else None))
        if kind == "modern":
            row.update({"value_num": None, "value_text": None, "censoring": "lt", "detection_limit": 0.0, "value_norm": None})
        elif cens != "none":
            row.update({"value_num": None, "value_text": None, "censoring": cens, "detection_limit": val, "value_norm": None})
        else:
            row.update({"value_num": val, "value_text": None, "censoring": "none", "detection_limit": None, "value_norm": val})
        row.update({"value_low": None, "value_high": None, "value_low_norm": None, "value_high_norm": None})
        C.counts[f"c14:radiocarbon_age:{kind}:{cens}"] += 1


def palm_dating_rows(C, add, assign, skeys, pmap):
    """(source-complete review, 2026-10-27, repository_007) [(additional-data row number, row, label, pedon)] of the rows that carry a 14C date and have no row in the
    sample file (thin dating slices: 'AB-T1-06 14 - 15' basal peat, the Cherskii 'CH T1-5 62-70' dates ...). Only rows whose name matches no
    sample-file row at all and whose pedon is in the pedon file are taken; the others are counted."""
    used = {id(r) for r in assign.values()}
    out = []
    for k, r in enumerate(add[3:], start=4):
        if id(r) in used or len(r) <= PALM_ADD_COLS["c14"][0] or not acell(r, "c14") or r[1].strip() == "Pedon name":
            continue
        if acell(r, "major_unit") == "W":
            C.counts["c14_rows_of_standing_water_not_loaded"] += 1
            continue
        label = r[3].strip() or r[2].strip()
        if {name_key(r[3]), name_key(r[2])} & skeys:
            C.counts["c14_rows_not_paired_with_their_sample_row"] += 1          # a sample-file row of the name exists but could not be singled out
            C.extra.setdefault("c14_rows_not_paired_with_their_sample_row", []).append(f"#{k} {label}: {acell(r, 'c14')}")
            continue
        toks = tuple(t for t, _ in name_tokens(label))
        p = next((pmap[toks[:n]] for n in range(len(toks), 0, -1) if toks[:n] in pmap), None)
        if not p:
            C.counts["c14_rows_without_a_pedon_in_the_pedon_file"] += 1
            continue
        out.append((k, r, label, p))
    return out


def palm_dating_samples(b, C, src, hdr, rows):
    """(source-complete review, 2026-10-27, repository_007) the rows of palm_dating_rows (one study area; their pedons are already in the bundle) become samples of
    their pedon, with their depth, Major Unit state, LOI and date."""
    for k, r, label, p in rows:
        sid = ids.stable("smp", p["sf_id"], "additional_data_row", k)
        loc = f"additional-data row Match field={label} #{k}"
        occ = ids.stable("occ", "sample", sid, src, loc)
        c_ea = fnum(acell(r, "c_ea"))
        desc = " ".join(x for x in (r[2], r[8] if len(r) > 8 else "", r[16] if len(r) > 16 else "") if x)
        mat, rule = palm_material("", desc, label, c_ea)
        C.counts[f"material_{mat}"] += 1
        fz, fz_note = palm_state_fields(b, C, sid, palm_state({}, r))
        b.add("sample", {"sample_id": sid, "label": label, "sf_id": p["sf_id"], "sample_kind": "field_sample", "material_type_code": mat,
                         "material_as_given": (r[16].strip() if len(r) > 16 else "") or None, "physical_status": "unknown",
                         "existence_evidence": "listed_in_dataset", **fz,
                         "note": f"material: {rule} (adapter rule; description '{desc.strip()[:120]}'); a dated layer listed only in the additional-data "
                                 "file (no sample-file row): created from that row (SC 2026-10-27)" + (f"; frozen state: {fz_note}" if fz_note else "")})
        top, bot = fnum(acell(r, "top")), fnum(acell(r, "bot"))
        if add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
            C.counts["positions"] += 1
        palm_add_values(b, C, src, sid, loc, occ, r)
        b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src, "source_locator": loc,
                             "label_as_given": label, "lat_as_given": None, "lon_as_given": None, "elevation_as_given": None, "date_as_given": None,
                             "extra_as_given": jdump({(hdr[j].strip() or f"col {j}"): v.strip() for j, v in enumerate(r) if v.strip() and j < len(hdr)}),
                             "match_assertion_id": None, "note": None})
        C.counts["dating_samples_from_additional_data_rows"] += 1


def palmtag(rn):
    C = rn.ctx("palmtag2022")
    C.notes += ["the sample file has no pedon column: samples are linked by pedon name + depth text in 'Sample name with depth' "
                "(normalised letter/digit tokens, longest pedon name that starts the sample name); 'Site name & location' names the study site",
                "licence: the landing page names ODC-By, so the vocabulary term ODC-By-1.0 is used (the brief said CC BY)",
                "'C ea (%) and LOI' is the authors' soil organic carbon, elemental-analyser carbon or LOI-derived carbon where EA is empty "
                "(columns 'C (EA)' and 'C (LOI-derived)' of the additional-data file): EA values (and values of unknown basis) loaded as "
                "total_organic_carbon; values that equal the LOI-derived column as organic_carbon_from_loi with is_derived = 1 and a "
                "derivation (audit R4, 2026-10-24); every value says its basis in qc_note; 'C/N weight ratio' as toc_tn_ratio_mass",
                "a 'C ea (%) and LOI' of 0 is not loaded unless the additional-data file gives 'C (EA)' = 0 for the sample: the other zeros "
                "are placeholders of layers never analysed ('not collected', no LOI550) or of bedrock / stone layers (audit R4, repository_323)",
                "coarse material, organic / mineral / air volumetric contents and SOC/TN density have no matching variable: verbatim in extra_as_given",
                "(SC 2026-10-27, repository_007) loaded besides: 'Water loss after drying' (water_content_gravimetric_wet, checked against the row's "
                "wet and dry bulk densities), 'Water volumetric content' (water_content_volumetric, fraction x100), d13C (d13c_toc) and d15N (d15n_bulk); "
                "'PF (0=no; 1=yes)' as sample.frozen_state (1 frozen, 0 unfrozen; PI A), the additional-data 'Major Unit' where PF is blank; from the "
                "additional-data row of the same sample name: LOI550 and LOI950 (loss_on_ignition, temperature as method) and the 14C date "
                "(radiocarbon_age with error and censoring; pMC as f14c; 'Modern' as below 0 yr BP)",
                "(SC 2026-10-27) gap-filled values of the stock calculation (DBD-only rows: neighbour means or copies; DBD 2.65 = assumed grain "
                "density; C copied onto unsampled layers) are is_derived + questionable; Ny-Alesund C and water loss that sit on the wrong row "
                "(7 pedons) are taken from the additional-data file by sample name; duplicate rows and standing-water layers (Major Unit W) are not "
                "loaded; texture 4 Bedrock -> MAT_ROCK, labels 'ICE' / 'Pure ice' -> MAT_ICE; the organic-carbon cut (17 %) decides MAT_SED / MAT_ORG "
                "both ways (PI I)",
                "depth unit is cm: the depth columns carry no unit header; cm comes from the header 'Increment thickness (cm)' and the pedon-file units row"]
    zpath = find(PALM_ZIP)
    z, base = zipfile.ZipFile(zpath), "palmtag-2022-pedon-1/"

    def rd(n):
        return list(csv.reader(io.StringIO(z.read(base + n).decode("utf-8-sig"))))
    ped, smp, st_rows, add = (rd(n) for n in ("pedon-data-on-soil-carbon-and-nitrogen.csv",
                                              "sample-data-on-soil-carbon-and-nitrogen.csv", "coordinates-study-sites.csv",
                                              "additional-data-on-soil-carbon-and-nitrogen.csv"))
    sites = {nfc(r[2].strip()): (float(r[1]), float(r[0])) for r in st_rows[1:] if len(r) >= 3 and r[0].strip()}
    ahdr = {nfc(k): nfc(v) for k, v in STUDY_SITE_OF_AREA.items()}
    aliases = {nfc(k): nfc(v) for k, v in SAMPLE_SITE_ALIASES.items()}
    for v in list(ahdr.values()) + list(aliases.values()):
        assert v in sites, f"study site {v!r} not in coordinates-study-sites.csv"
    src = add_source(
        rn, "palmtag2022", PALM_SRC, PALM_DOI,
        "Palmtag, Juri; Obu, Jaroslav; Kuhry, Peter; Siewert, Matthias; Weiss, Niels; Hugelius, Gustaf (2022): Detailed pedon "
        "data on soil carbon and nitrogen for the northern permafrost region. Dataset version 1. Bolin Centre Database. "
        f"https://doi.org/{PALM_DOI}", 2022, "ODC-By-1.0", zpath,
        "651 pedons, 6529 samples, 16 study areas (landing page). Loaded: pedon-data and sample-data files; from the "
        "additional-data file each pedon's sampling methods (pit or core), the carbon basis, LOI550, LOI950, 14C dates, the Major Unit "
        "(frozen state where PF is blank) and the Ny-Alesund values the sample file puts on the wrong row; additional-data rows with a 14C "
        "date and no sample-file row become samples of their own. Not loaded as records: the soil-variables-by-land-cover-class summary "
        "table, description PDF.",
        licence_note="Landing page names the 'Open Data Commons Attribution License (ODC-By)'; version not stated there.",
        shape_note="(Palmtag pedons)")
    if not src:
        C.notes.append("source bundle rejected: compilation not loaded")
        return
    hdr = uniq(ped[0])
    assert ped[1][4] == "yyyy-mm-dd", "pedon file: the units row is not where expected"
    methods = defaultdict(set)
    cmap = defaultdict(list)                                    # sample name key -> [(C EA, C LOI-derived)] of the additional-data file
    for r in add:
        if len(r) > 20 and r[1].strip() and r[1].strip() != "Pedon name" and r[20].strip():
            methods[name_key(r[1])].add(r[20].strip())
        if len(r) > 35 and r[1].strip() != "Pedon name" and (fnum(r[34]) is not None or fnum(r[35]) is not None):
            # 'Match field' (col 3, 'HE T1-1 36-45 BgjjOijj') is spelled like the sample file's 'Sample name with depth';
            # col 2 ('HE T1-1 / 36-45 / Bgjj/Oijj') splits the horizon tokens differently
            for k in {name_key(r[3]), name_key(r[2])} - {()}:
                cmap[k].append((fnum(r[34]), fnum(r[35])))
    assert canon_hdr(add[1][34]) == "c(ea)" and canon_hdr(add[1][35]) == "c(loi-derived)" and canon_hdr(add[1][3]) == "matchfield", \
        "additional-data carbon or match columns moved"
    for what, (j, head) in PALM_ADD_COLS.items():                # (source-complete review, 2026-10-27)
        assert canon_hdr(add[1][j]).startswith(head), f"additional-data column {what} moved ({add[1][j]!r})"
    P, pmap = {}, {}
    for i, r in enumerate(lim(ped[2:]), start=1):
        d = dict(zip(hdr, r))
        name = d["Pedon name"].strip()
        if not name:
            C.skip("pedon row", 1, "empty pedon name")
            continue
        area = d["Study Area abbreviation"].strip()
        p = {"i": i, "d": d, "area": area, "study": ahdr[nfc(area)], "methods": methods.get(name_key(name), set())}
        P[name] = pmap[name_key(name)] = p
    C.read["pedon_rows"] = len(P)
    C.notes.append(f"pedon file: {len(P)} pedons; the CSV has {len(ped)} lines = header + units row + pedons (the landing page also says 651)")
    C.counts["pedons_with_a_sampling_method_in_additional_file"] = sum(1 for p in P.values() if p["methods"])
    palm_utm_checks(P, sites)                                    # (R3-04) UTM field coordinates of the pedons without standardized lat/lon
    C.extra["pedons_utm_conversion"] = [{"pedon": p["d"]["Pedon name"].strip(), "area": p["area"],
                                         **({"lat": round(p["utm"]["lat"], 6), "lon": round(p["utm"]["lon"], 6), "km_from_study_site": round(p["utm"]["site_dist"] / 1000, 1),
                                             "flags": p["utm"].get("flags", [])} if "fail" not in p["utm"] else {"not_converted": p["utm"]["fail"]})}
                                        for p in P.values() if p.get("utm")]
    C.notes.append("pedons without standardized lat/lon but with UTM field coordinates are converted to WGS84 lat/lon (zone from 'Coordinate sytem'; "
                   "Herschel Island: zone 7N inferred, no system stated); the numbers as given stay in coords_as_given (audit R3-04)")
    shdr = uniq(smp[0])
    chunks = defaultdict(list)
    for i, r in enumerate(lim(smp[1:]), start=1):
        d = dict(zip(shdr, r))
        name = d["Sample name with depth"]
        toks = name_tokens(name)
        t, p, rem = tuple(x for x, _ in toks), None, None
        for k in range(len(t), 0, -1):                                 # longest pedon name that starts the sample name
            if t[:k] in pmap:
                p, rem = pmap[t[:k]], nfc(name)[toks[k - 1][1]:]       # rem: the depth text that follows the pedon name
                break
        if p:
            chunks[p["area"]].append((i, d, p, None, rem))
        else:
            study = nfc(d["Site name & location"].strip())
            study = aliases.get(study, study)
            assert study in sites, f"sample-file site {study!r} unknown"
            chunks["_not_in_pedon_file"].append((i, d, None, (study, DEPTH_SUFFIX.sub("", name.strip()).strip() or name.strip()), None))
    C.read["sample_rows"] = sum(len(v) for v in chunks.values())
    # (source-complete review, 2026-10-27, repository_007) the additional-data row of each sample; per pedon: gap-filled values and duplicate rows
    assign = palm_add_assign([(i, d) for v in chunks.values() for i, d, *_ in v], add)
    C.counts["samples_with_an_additional_data_row"] = len(assign)
    groups = defaultdict(list)
    for v in chunks.values():
        for i, d, p, un, rem in v:
            groups[p["d"]["Pedon name"].strip() if p else ("_unl",) + tuple(un)].append((i, d))
    gaps, dups = {}, {}
    for rows in groups.values():
        gaps.update(palm_gapfill(rows))
        dups.update(palm_duplicates(rows))
    skeys = {name_key(d["Sample name with depth"]) for v in chunks.values() for _, d, *_ in v}
    dating = palm_dating_rows(C, add, assign, skeys, pmap)
    tex_hdr = next(h for h in shdr if h.startswith("Texture"))
    assert "5 = Org,peat" in tex_hdr, "texture legend changed"
    for need in [c for c, _, _ in PALM_VARS] + ["Sample name with depth", "Upper sample depth", "Lower sample depth", "Land cover"]:
        assert need in shdr, f"sample file lost column {need!r}"
    by_area = defaultdict(list)
    shared = palm_shared_points(P)                               # (source-complete review, 2026-10-27) Tulemalu: one point for 16 pedons of 3 transects
    C.extra["standardized_points_shared_by_several_transects"] = {f"{a} {o}": n for (a, o), n in shared.items()}
    for p in P.values():
        by_area[p["area"]].append(p)
        p["shared"] = shared
    PALM_WL_ROTATED.clear()                                      # (R6 2026-10-29, repository_456) water loss rotated within a pedon
    PALM_WL_ROTATED.update(palm_wl_rotated([(i, d, assign.get(i)) for v in chunks.values() for i, d, *_ in v if i not in dups]))
    C.extra["pedons_whose_sample_file_water_loss_is_rotated"] = sorted(" ".join(k) for k in PALM_WL_ROTATED)
    for area in sorted(by_area) + (["_not_in_pedon_file"] if "_not_in_pedon_file" in chunks else []):
        b = Bundle(f"palmtag2022_{slug(area)}", f"Palmtag et al. 2022 pedons and samples: {area}", "pedon_compilation",
                   ["built by hpc/compilations_adapter.py",
                    "samples are linked to pedons by normalised name (letter/digit tokens, longest pedon name that starts the sample name)",
                    "pedons without decimal-degree coordinates: UTM field coordinates converted where a zone is known (R3-04); the rest sit at "
                    "the dataset's own study-site point (place_name_only, convention radius)",
                    "values and units as given; 'NC' / 'not inserted' in numeric columns are not loaded"])
        unl = {}
        for p in by_area.get(area, []):
            palm_pedon(b, C, src, p, sites)
        for i, d, p, un, rem in chunks.get(area, []):
            if i in dups:
                # (source-complete review, 2026-10-27, repository_007) a second copy of a sample row: LF-T1-03 0 - 3, KU-EXP1-4 0 - 4
                C.skip("duplicate sample row", 1, f"row #{i} '{d['Sample name with depth'].strip()}' repeats row #{dups[i]} (every non-empty cell equal)")
                C.counts["duplicate_sample_rows_not_loaded"] += 1
                continue
            if acell(assign.get(i), "major_unit") == "W":
                # (source-complete review, 2026-10-27, repository_007) standing water above the ground surface (negative depths in the additional-data file)
                C.skip("standing-water layer", 1, f"row #{i} '{d['Sample name with depth'].strip()}': additional-data Major Unit W (water above "
                       "the surface), not ground")
                C.counts["standing_water_rows_not_loaded"] += 1
                continue
            if p:
                fid, how = p["sf_id"], "matched to the pedon file by normalised name"
                C.counts["samples_linked_to_pedon_file"] += 1
            else:
                study, label = un
                fid = ids.stable("sf", "palmtag2022", "not_in_pedon_file", study, label)
                how = "pedon not in the pedon file; pedon label derived from the sample name; located at the study-site point"
                if fid not in unl:
                    slat, slon = sites[study]
                    sid = ids.stable("site", "palmtag2022", "not_in_pedon_file", study, label)
                    msg = (f"pedon '{label}' appears only in sample names (not in the pedon file): site placed at the study-site "
                           f"point '{study}' ({slat}, {slon}); radius is a convention ({FALLBACK_UNC_M:.0f} m)")
                    add_site_sf(b, site_id=sid, sf_id=fid, name=label, lat=slat, lon=slon, acc="place_name_only",
                                unc=FALLBACK_UNC_M, basis="class_default_convention", coords=None, crs=None, sf_type="pit",
                                label=label, region=study, site_note=msg, note=msg)
                    b.qc("sampling_feature", fid, "adapter_pedon_not_in_pedon_file", msg)
                    unl[fid] = 1
                    C.counts["pedons_not_in_pedon_file"] += 1
                C.counts["samples_of_pedons_not_in_pedon_file"] += 1
            palm_sample(b, C, src, i, d, fid, how, rem, cmap, arow=assign.get(i), gap=gaps.get(i))
        palm_dating_samples(b, C, src, add[1], [x for x in dating if x[3]["area"] == area])
        rn.load("palmtag2022", f"palmtag2022_{slug(area)}", b)


# ================================================================================================================
# 2. PermHg V1.0, soil_hg.csv
# ================================================================================================================
PERMHG_CLASS_MIN_SITES, PERMHG_CLASS_MIN_REPEAT, PERMHG_CLASS_SHARE = 10, 5, 0.9


def permhg_class_columns(rows):
    """{(Paper_code, column): (sites, distinct series)} for the paper columns that hold class values (verification):
    at least PERMHG_CLASS_MIN_SITES sites with two or more depths, and PERMHG_CLASS_SHARE of them carry a depth series (D_min, D_max,
    value) that repeats identically at PERMHG_CLASS_MIN_REPEAT or more sites. Zeros are left out (Bulk_den 0 is a blank, not a class)."""
    series = defaultdict(list)
    for r in rows:
        for col, *_ in PERMHG_VARS:
            raw = (r.get(col) or "").strip()
            if raw in PERMHG_MISSING or not fnum(raw):
                continue
            series[(r["Paper_code"], col, r["Site_ID"], r["Location_ID"], r["Latitude"], r["Longitude"])].append(
                (r["D_min"].strip(), r["D_max"].strip(), raw))
    reps = defaultdict(Counter)
    for (paper, col, *_), s in series.items():
        if len(s) >= 2:
            reps[(paper, col)][tuple(sorted(s))] += 1
    out = {}
    for k, cnt in reps.items():
        n = sum(cnt.values())
        if n >= PERMHG_CLASS_MIN_SITES and sum(v for v in cnt.values() if v >= PERMHG_CLASS_MIN_REPEAT) >= PERMHG_CLASS_SHARE * n:
            out[k] = (n, len(cnt))
    return out


def permhg(rn):
    C = rn.ctx("permhg")
    C.notes += ["Bulk_den is 'Bulk soil density' with no basis stated: loaded as bulk_density_unspecified, not dry_bulk_density",
                "LOI unit is Fraction in METADATA.txt (unit_as_given 'Fraction'); the papers whose LOI runs above 1 (StPierre_et_al_2015, "
                "Tarbier_2021) are percent: normalised as percent by this loader; the others are left to the central unit table",
                "Bulk_den 0 is a blank (531 of 916): no value, value_text '0'; columns of a paper in which every value is an integer "
                "(e.g. Schuster_2018 Bulk_den 0-3, LOI 0/1) are integer-rounded by the compilation: qc_flag questionable with a note",
                "VWC unit is '-' in METADATA.txt: loaded with unit '-'; the papers whose VWC runs above 1 (Leitch_2006, 11.8-99.1) are percent: "
                "normalised as percent (identity), the unit as given stays '-' (SC 2026-10-27)",
                "LOI 0 is a blank in PermHg like Bulk_den 0 (566 values: Schuster_2018 531, Golovatskaya_2009, Loseto_2004, Halbach_2017, "
                "Bandara_2019): no value, value_text '0' (SC 2026-10-27)",
                "(R8 2026-10-29, PI) LOI 1 of a paper whose LOI fractions are all rounded to 0 / 1 (105 values: Bandara_2019 63, Schuster_2018 35, "
                "Loseto_2004 5, Golovatskaya_2009 1, Halbach_2017 1) is no value either (0.5-1, not 100 %), value_text '1'; Tarbier_2021 "
                "(percent) is not touched",
                "(SC 2026-10-27, repository_009) loaded and tagged out of scope in sample.note ('[scope:out:...]', read by scope_check.py): "
                "Jiang_2011 and Erikson_2014 (lake-sediment cores filed in the soil file), the Yurtaev_2022 lake-bottom samples D1-D4 (lake), "
                "Golovatskaya_2009 (raised bogs of the southern taiga, PI decision C: other)",
                "(SC 2026-10-27) values the Notes call estimated from other cores (Schuster_2018 Bonanza_Creek 'used avg SOC from BZ-EK cores "
                "to est SOC') are is_derived + questionable; 'Horizon' Permafrost / Active_layer / AL gives sample.frozen_state (PI A); a measured "
                "SOC decides MAT_SED / MAT_ORG at the 17 % cut whatever Soil_typ or Horizon say (PI I); Smith_2005 coordinates whose '.0' the CSV "
                "dropped get the 0.1 deg radius of the series",
                "SOC is derived from LOI by the data providers where SOC_inst = 'LOI...': variable organic_carbon_from_loi (not "
                "total_organic_carbon; audit R3-06), is_derived = 1",
                "paper columns whose depth series repeat identically over the paper's sites (Gu_2020 SOC: two series over 114 sites) are "
                "class values: is_derived = 1, qc_flag questionable (audit R4, repository_393)",
                "RHgC (Hg/C ratio) is not loaded as a measurement; Contact_email is not loaded"]
    zpath = find(PERMHG_ZIP)
    z = zipfile.ZipFile(zpath)
    base = z.namelist()[0]

    def text(n):
        return z.read(base + n).decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text("soil_hg.csv"))))
    for need in ("Site_ID", "Location_ID", "Latitude", "Longitude", "Paper_code", "D_min", "D_max", "D_ave") + \
            tuple(c for c, *_ in PERMHG_VARS):
        assert need in rows[0], f"soil_hg.csv lost column {need!r}"
    papers = Counter(r["Paper_code"] for r in rows)
    # per paper and column: every value an integer? largest value? (audit 2026-10-16: Bulk_den and LOI of several papers are
    # integer-rounded in the compilation, e.g. Schuster_2018 Bulk_den 0-3 and LOI 0/1; LOI of StPierre_et_al_2015 and Tarbier_2021
    # runs to 44 and 100 although METADATA says Fraction)
    pstat = defaultdict(lambda: {"n": 0, "ints": 0, "max": None})
    for r in rows:
        for col in ("Bulk_den", "LOI"):
            x = None if (r[col] or "").strip() in PERMHG_MISSING else fnum(r[col])
            if x is not None:
                st = pstat[(r["Paper_code"], col)]
                st["n"] += 1
                st["ints"] += x == int(x)
                st["max"] = x if st["max"] is None else max(st["max"], x)
    # rounding destroys the value only where the whole range is a few units (Bulk_den 0-3 g/cm3, LOI as a fraction 0/1); LOI in
    # percent rounded to 1 % (StPierre_et_al_2015, Tarbier_2021) is not flagged
    rounded = {k for k, v in pstat.items() if v["n"] >= 3 and v["ints"] == v["n"] and v["max"] is not None and v["max"] <= 10}
    loi_percent = {k[0] for k, v in pstat.items() if k[1] == "LOI" and v["max"] is not None and v["max"] > 1}
    C.extra["integer_rounded_paper_columns"] = sorted(f"{p}:{c}" for p, c in rounded)
    C.extra["LOI_papers_in_percent_although_METADATA_says_Fraction"] = sorted(loi_percent)
    class_cols = permhg_class_columns(rows)                     # audit R4 (repository_393): Gu_2020 SOC
    # (source-complete review, 2026-10-27, repository_009) VWC: METADATA unit '-', but Leitch_2006 VWC runs 11.8-99.1: percent
    vwc_max = defaultdict(float)
    for r in rows:
        x = None if (r["VWC"] or "").strip() in PERMHG_MISSING else fnum(r["VWC"])
        if x is not None:
            vwc_max[r["Paper_code"]] = max(vwc_max[r["Paper_code"]], x)
    vwc_percent = {k for k, v in vwc_max.items() if v > 1}
    C.extra["VWC_papers_in_percent_although_METADATA_says_dash"] = sorted(vwc_percent)
    # (source-complete review, 2026-10-27, repository_009) a paper printed at 0.1 deg whose CSV dropped the '.0' of whole degrees (Smith_2005: '52' beside '52.5'):
    # the whole-degree strings get the paper's own precision (adapter_kit.implied_radius_m with decimals=), not a 1-degree radius
    pdec = defaultdict(set)
    for r in rows:
        pdec[r["Paper_code"]].update(parse.decimals_of(r[c].strip()) for c in ("Latitude", "Longitude") if r[c].strip())
    dropped_zero = {pp: max(ds) for pp, ds in pdec.items() if 0 in ds and 1 <= max(ds) <= 2}
    C.extra["papers_whose_csv_dropped_trailing_zeros_of_coordinates"] = dropped_zero
    C.extra["paper_columns_of_class_values"] = {f"{p}:{c}": v for (p, c), v in sorted(class_cols.items())}
    for fn, why in (("sediment_hg.csv", "lake sediments: not permafrost samples"), ("water_hg.csv", "water samples"),
                    ("vegetation_hg.csv", "plant tissue")):
        n = sum(1 for _ in csv.reader(io.StringIO(text(fn)))) - 1
        C.skip(fn, n, f"{why} (kept out by decision)")
        C.read[fn + "_rows_not_loaded"] = n
    src = add_source(
        rn, "permhg", PERMHG_SRC, PERMHG_DOI,
        "Olson, Christine; Schaefer, Kevin; Azaroff, Alyssa; Angot, Hélène; et al. (2026): A Consolidated Database of Mercury "
        f"Observations for Permafrost Regions, Version V1.0 [dataset]. Zenodo. https://doi.org/{PERMHG_DOI}", 2026, "CC-BY-4.0",
        zpath, "soil_hg.csv only (2793 rows, 29 source papers). sediment_hg.csv, water_hg.csv and vegetation_hg.csv are "
        "not loaded. Concept DOI 10.5281/zenodo.18300989. Contact e-mail addresses of the data providers are not loaded.",
        citations=[(p, f"{n} soil rows; full reference in soil_mercury_refs.bib of the dataset") for p, n in sorted(papers.items())],
        shape_note="(PermHg soil)")
    if not src:
        C.notes.append("source bundle rejected: compilation not loaded")
        return
    b = Bundle("permhg_soil", "PermHg V1.0 soil samples", "soil_hg_compilation",
               ["built by hpc/compilations_adapter.py",
                "one core (site + feature) per Paper_code + Site_ID + Location_ID + Latitude + Longitude; one sample per row",
                "missing values: -999 (numeric) and NA/na (text) are not loaded; STHg, SOC, LOI, Bulk_den, VWC become measurements",
                "Bulk_den is 'Bulk soil density' without a stated basis: loaded as bulk_density_unspecified",
                "RHgC (a Hg/C ratio) has no variable: kept in extra_as_given"])
    cores = {}
    miss = lambda v: (v or "").strip() in PERMHG_MISSING
    out_rows = Counter()
    pair_first, pair_second = permhg_dave_pairs(list(lim(rows)), miss)      # (R6 2026-10-29, repository_382)
    C.counts["schuster_dave_pairs_one_sample_top_bottom"] = len(pair_first)
    for i, r in enumerate(lim(rows), start=1):
        C.read["soil_rows"] += 1
        # (source-complete review, 2026-10-27, repository_009) rows that are not permafrost-region soil
        scope_tag = permhg_scope_tag(r)
        if scope_tag:
            out_rows[(r["Paper_code"], scope_tag)] += 1
        lat_s, lon_s = r["Latitude"].strip(), r["Longitude"].strip()
        lat, lon = fnum(lat_s), fnum(lon_s)
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            C.skip("soil row", 1, f"no usable coordinates (row {i})")
            continue
        key = (r["Paper_code"], r["Site_ID"], r["Location_ID"], lat_s, lon_s)
        if key not in cores:
            sid, fid = ids.stable("site", "permhg", *key), ids.stable("sf", "permhg", *key)
            acc, unc, basis = decimal_location(lat_s, lon_s, lat)
            dz = dropped_zero.get(r["Paper_code"])
            if dz and 0 in (parse.decimals_of(lat_s), parse.decimals_of(lon_s)):
                # (source-complete review, 2026-10-27, repository_009) Smith_2005: '52 / -98.8' is 52.0 / -98.8 printed without its '.0'
                acc, unc, basis = AK.decimal_location(lat_s, lon_s, lat, decimals=(dz, dz))
                C.counts["cores_radius_from_paper_precision_dropped_zero"] += 1
            add_site_sf(b, site_id=sid, sf_id=fid, name=r["Site_ID"], lat=lat, lon=lon, acc=acc, unc=unc, basis=basis,
                        coords=f"{lat_s} {lon_s}", crs="decimal degrees (datum not stated)", sf_type="core", label=r["Site_ID"],
                        region=r["Location_ID"], country=PERMHG_ISO.get(r["country"].strip().upper()),
                        note=f"PermHg core key: Paper_code={r['Paper_code']}; Site_ID={r['Site_ID']}; Location_ID={r['Location_ID']}; "
                             "Latitude and Longitude as given")
            cores[key] = fid
            C.counts["cores"] += 1
            why = box_problem(r["country"], lat, lon)
            if why:
                b.qc("site", sid, "coordinate_vs_country", why + "; coordinates kept as given")
                C.flags["coordinate_vs_country"] += 1
        fid = cores[key]
        label = None if miss(r["Sample_ID"]) else r["Sample_ID"].strip()
        sid = ids.stable("smp", fid, "row", i)
        loc = f"row Sample_ID={r['Sample_ID']} #{i}"
        occ = ids.stable("occ", "sample", sid, src, loc)
        if i in pair_second:
            # (R6 2026-10-29, repository_382) the second row of a Schuster_2018 Sample_ID pair is the bottom of the same sample: its cells become
            # an occurrence of the first row's sample; no second sample, no repeated measurements
            first = pair_second[i]
            fsid = ids.stable("smp", fid, "row", first)
            extra = {k: v.strip() for k, v in r.items() if not miss(v) and k not in
                     ("Site_ID", "Location_ID", "country", "Sample_ID", "Date", "Latitude", "Longitude", "Contact_email")}
            b.add("occurrence", {"occurrence_id": ids.stable("occ", "sample", fsid, src, loc), "entity_kind": "sample", "entity_id": fsid,
                                 "source_id": src, "source_locator": loc, "label_as_given": r["Sample_ID"].strip() or None, "lat_as_given": lat_s,
                                 "lon_as_given": lon_s, "elevation_as_given": None, "date_as_given": r["Date"].strip() or None,
                                 "extra_as_given": jdump(extra), "match_assertion_id": None,
                                 "note": f"second row of Sample_ID {r['Sample_ID'].strip()} (row #{first} is the first): the same values, D_ave "
                                         f"{r['D_ave'].strip()} = the bottom of the sample (R6 2026-10-29)"})
            C.skip("soil row", 1, "second row of a Schuster_2018 Sample_ID pair (identical values, consecutive D_ave): the bottom of the first "
                                  "row's sample, kept as its occurrence (R6 2026-10-29)")
            continue
        horizon, soil = ("" if miss(r["Horizon"]) else r["Horizon"].strip()), ("" if miss(r["Soil_typ"]) else r["Soil_typ"].strip())
        if soil and re.search(r"mineral", soil, re.I):
            mat, rule = "MAT_SED", "Soil_typ states mineral soil"
        elif PERMHG_ORG.search(soil) or PERMHG_ORG.search(horizon):
            mat, rule = "MAT_ORG", "Soil_typ or Horizon names peat/organic material"
        else:
            mat, rule = "MAT_SED", "default: mineral soil material (nothing stated that says peat or organic)"
        # (source-complete review, 2026-10-27, repository_009, decision I) a measured SOC decides at the cut (OC_ORG_CUT), both ways; not a class value or a borrowed estimate
        oc = None if miss(r["SOC"]) or (r["Paper_code"], "SOC") in class_cols or PERMHG_BORROWED["SOC"].search(r.get("Notes") or "") \
            else fnum(r["SOC"])
        if oc is not None:
            said, mat = mat, ("MAT_ORG" if oc >= OC_ORG_CUT else "MAT_SED")
            rule = (f"{rule}; SOC {oc:g} % agrees (cut {OC_ORG_CUT:g} %)" if mat == said else
                    f"SOC {oc:g} % {'>=' if mat == 'MAT_ORG' else '<'} {OC_ORG_CUT:g} % ({CUT_REF}; PI I 2026-10-27: the cut works both ways) "
                    f"overrides '{rule}'")
            C.counts[f"material_by_soc:{said}->{mat}"] += 1
        C.counts[f"material_{mat}"] += 1
        date = None if miss(r["Date"]) else r["Date"].strip()
        # (source-complete review, 2026-10-27, repository_009, decision A) 'Horizon' Permafrost / Active_layer / AL (Leitch_2006, Zolkos_2024) is the frozen state
        state = PERMHG_HORIZON_STATE.get(horizon.lower())
        if state:
            C.counts[f"frozen_state:{state}"] += 1
        b.add("sample", {"sample_id": sid, "label": label, "sf_id": fid, "sample_kind": "field_sample", "material_type_code": mat,
                         "material_as_given": "; ".join(f"{k}={v}" for k, v in (("Soil_typ", soil), ("Horizon", horizon)) if v) or None,
                         "collection_date": date if date and re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", date) else None,
                         "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                         "frozen_state": state, "frozen_state_as_given": f"Horizon = {horizon}" if state else None,
                         "note": f"material: {rule} (adapter rule)" + (f"; frozen state from 'Horizon' = '{horizon}' (PI A)" if state else "")
                                 + (f" {scope_tag}" if scope_tag else "")})
        extra = {k: v.strip() for k, v in r.items() if not miss(v) and k not in
                 ("Site_ID", "Location_ID", "country", "Sample_ID", "Date", "Latitude", "Longitude", "Contact_email")}
        b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src,
                             "source_locator": loc, "label_as_given": r["Sample_ID"].strip() or None, "lat_as_given": lat_s,
                             "lon_as_given": lon_s, "elevation_as_given": None, "date_as_given": r["Date"].strip() or None,
                             "extra_as_given": jdump(extra), "match_assertion_id": None, "note": None})
        dmin, dmax, dave = (None if miss(r[k]) else fnum(r[k]) for k in ("D_min", "D_max", "D_ave"))
        if i in pair_first:
            # (R6 2026-10-29, repository_382) Schuster_2018 Nome_Creek: each Sample_ID is printed twice, identical but for D_ave (57.9 / 59.4,
            # 59.6 / 60.8 ...): the two D_ave are the top and bottom of one sample
            t_, b_, j_ = pair_first[i]
            if add_depth(b, src, sample_id=sid, top=t_, bottom=b_, occ=occ, basis="derived",
                         derivation=f"top = D_ave {t_:g} (row #{i}), bottom = D_ave {b_:g} (row #{j_}): the two rows of Sample_ID "
                                    f"{r['Sample_ID'].strip()}, identical but for D_ave; D_min / D_max not given (R6 2026-10-29)"):
                C.counts["positions"] += 1
        elif add_depth(b, src, sample_id=sid, top=dmin, bottom=dmax, value=dave, occ=occ):
            C.counts["positions"] += 1
        elif dmin is not None and dmax is not None:
            b.qc("sample", sid, "position_order", f"D_min {dmin} > D_max {dmax} (cm, as given): no position row loaded")
            C.flags["depth_top_gt_bottom"] += 1
        if dmin is not None and dmax is not None and dave is not None and not (dmin - 1e-9 <= dave <= dmax + 1e-9):
            b.qc("sample", sid, "depth_ave_outside_range", f"D_ave {dave} lies outside D_min {dmin} to D_max {dmax} (cm); all kept as given")
            C.flags["depth_ave_outside_range"] += 1
        row_flags = []
        if r.get("Outlier Flag", "").strip() == "1" or r.get("Range Flag", "").strip() == "1":
            row_flags.append(f"source flags: Outlier Flag={r.get('Outlier Flag', '').strip()}, Range Flag={r.get('Range Flag', '').strip()} "
                             "(flag definitions are not in METADATA.txt)")
            C.flags["source_outlier_or_range_flag"] += 1
        for col, var, unit, desc, errcol, instcol in PERMHG_VARS:
            raw = r[col].strip()
            if miss(raw):
                C.counts[f"missing_{col}"] += 1
                continue
            x, notes = fnum(raw), list(row_flags)
            code, norm, flag = None, None, None
            paper = r["Paper_code"]
            if col == "LOI" and x is not None and x == 0:
                # (source-complete review, 2026-10-27, coding assistant) LOI 0 is a blank of the compilation too (566 values; Schuster_2018 531): no value
                code, flag = raw, "unchecked"
                notes.append("LOI 0 is a blank in PermHg (566 values are 0, 531 of them Schuster_2018): no value; value_text keeps the 0")
                C.counts["LOI_zero_blank_no_value"] += 1
            elif col == "LOI" and x == 1 and (paper, col) in rounded and paper not in loi_percent:
                # (R8 2026-10-29, the authors approved) a PermHg LOI fraction rounded by the compilation to 0 or 1: the 1 says only 'LOI 0.5-1' (105 values:
                # Bandara_2019 63, Schuster_2018 35, Loseto_2004 5, Golovatskaya_2009 1, Halbach_2017 1), like the zeros: no value. Tarbier_2021
                # (LOI in percent, its '1' is 1 %) is not touched
                code, flag = raw, "unchecked"
                notes.append(f"LOI of {paper} is a fraction rounded to 0 or 1 by the compilation ({pstat[(paper, col)]['n']} values, all integers): "
                             "a 1 means only 0.5-1 (50-100 %), not 100 %; no value, value_text keeps the 1 (R8 2026-10-29)")
                C.counts["LOI_one_of_a_0_1_rounded_fraction_no_value"] += 1
            elif col == "Bulk_den" and x is not None and x == 0:
                # a blank of the compilation (531 of 916 values; all of Bandara_2019 and Osterwalder_2017): no value
                code, flag = raw, "unchecked"
                notes.append("Bulk_den 0 is a blank in PermHg (531 of the 916 values are 0, including every value of Bandara_2019 and "
                             "Osterwalder_2017): no value; value_text keeps the 0")
                C.counts["Bulk_den_zero_blank_no_value"] += 1
            elif (paper, col) in rounded:
                flag = "questionable"
                notes.append(f"every {col} value of {paper} in PermHg is an integer ({pstat[(paper, col)]['n']} values, largest "
                             f"{pstat[(paper, col)]['max']:g}): rounded to whole units by the compilation, not the measured value")
                C.flags[f"{col}_integer_rounded"] += 1
            if col == "LOI" and paper in loi_percent and code is None:
                norm = ("percent", 1.0, f"identity as percent: METADATA gives LOI as Fraction, but the LOI values of {paper} run to "
                                        f"{pstat[(paper, col)]['max']:g}: percent (unit_as_given keeps 'Fraction')")
                if flag is None:
                    flag = "questionable" if notes else "unchecked"      # the unit note alone is information, not a doubt
                notes.append(f"LOI of {paper} is in percent although METADATA says Fraction (largest value {pstat[(paper, col)]['max']:g}): "
                             "normalised as percent, not x100")
                C.flags["LOI_percent_not_fraction"] += 1
            if col == "Bulk_den" and x is not None and x > 2.7:
                notes.append("bulk density exceeds the density of mineral grains (about 2.65 g/cm3)")
                C.flags["Bulk_den_gt_2.7"] += 1
            if col == "VWC" and paper in vwc_percent and code is None:
                # (source-complete review, 2026-10-27, repository_009) VWC of Leitch_2006 runs 11.8-99.1 under METADATA unit '-': percent
                norm = ("percent", 1.0, f"identity as percent: METADATA gives VWC with unit '-', but the VWC values of {paper} run to "
                                        f"{vwc_max[paper]:g}: percent (unit_as_given keeps '-')")
                C.counts["VWC_normalised_as_percent"] += 1
            borrowed = PERMHG_BORROWED.get(col)
            if borrowed and code is None and borrowed.search(r.get("Notes") or ""):
                # (source-complete review, 2026-10-27, repository_009) Schuster_2018 Bonanza_Creek B-11..B-15: 'used avg SOC from BZ-EK cores to est SOC'
                flag = "questionable"
                notes.append(f"Notes: '{r['Notes'].strip()}': not measured on this sample, estimated from other cores")
                C.flags[f"{col}_estimated_from_other_cores"] += 1
            inst = "" if not instcol or miss(r[instcol]) else r[instcol].strip()
            mid = None
            if inst:
                mid = ids.stable("mth", "permhg", instcol, inst)
                b.add("method", {"method_id": mid, "method_code": None, "name_as_given": inst, "instrument": None,
                                 "standard_ref": None, "description": f"technique as given in PermHg column {instcol}",
                                 "source_id": src})
            derived = 1 if col == "SOC" and inst.upper().startswith("LOI") else 0
            derivation = "SOC calculated from LOI by the data provider (column SOC_inst = 'LOI'); the equation is not given in the dataset" \
                if derived else None
            if derived:
                var = "organic_carbon_from_loi"                  # (R3-06) an LOI-based SOC estimate, not a measured TOC
                C.counts["SOC_from_LOI_as_organic_carbon_from_loi"] += 1
            if (paper, col) in class_cols and x:
                # audit R4 (repository_393), 2026-10-24: a column in which every site of the paper repeats one of a few identical depth
                # series (Gu_2020 SOC: 114 sites, two series) holds class values, not measurements of this sample: derived + questionable,
                # like the Alaska class averages
                n_sites, n_series = class_cols[(paper, col)]
                derived, flag = 1, "questionable"
                derivation = "; ".join(t for t in (derivation, f"class value: every {col} depth series of {paper} is one of {n_series} identical "
                                                   f"series repeated over {n_sites} sites, not a measurement of this sample") if t)
                notes.append(f"{col} of {paper} is a class value ({n_series} depth series shared by {n_sites} sites)")
                C.flags[f"{col}_class_value"] += 1
            if borrowed and code is None and borrowed.search(r.get("Notes") or ""):
                derived = 1
                derivation = "; ".join(t for t in (derivation, f"estimated by the data provider from other cores (Notes: '{r['Notes'].strip()}')") if t)
            err = None if not errcol or miss(r[errcol]) else fnum(r[errcol])
            add_measurement(b, src, subj=("sample_id", sid), var=var, given=f"{col} ({desc})", raw=raw, unit=unit,
                            locator=f'column "{col}"', loc=loc, occ=occ, unc=err, method=mid, derived=derived,
                            derivation=derivation, flag=flag or ("questionable" if notes else "unchecked"),
                            note=("; ".join(notes) + ("; value kept as given" if code is None else "")) if notes else None,
                            code=code, norm=norm)
    for (paper, tag), n in sorted(out_rows.items()):
        C.counts[f"rows_tagged_out_of_scope:{paper}"] += n
    C.extra["rows_tagged_out_of_scope"] = {f"{p_} {t}": n for (p_, t), n in sorted(out_rows.items())}
    for col in ("LOI", "VWC"):
        v = [fnum(r[col]) for r in rows if not miss(r[col]) and fnum(r[col]) is not None]
        if v:
            C.notes.append(f"{col}: {len(v)} values, range {min(v)} to {max(v)} (METADATA unit: {'Fraction' if col == 'LOI' else '-'})")
    rn.load("permhg", "permhg_soil", b)


# ================================================================================================================
# 3. IRYP v2 field sites
# ================================================================================================================
def iryp(rn):
    C = rn.ctx("iryp2")
    C.notes += ["IRYP v2 field sites hold site-level literature summaries (thickness, top, base, wedge ice %, altitude), not sample-level values",
                "each located record becomes a site + literature_site_record feature; a record with any Yedoma value also gets an interval "
                "(CTX_U_YEDOMA) and an aggregate",
                "the vocabulary has no variable for Yedoma thickness, top, base or wedge-ice %: the aggregates carry no measurements yet"]
    dbf = find(IRYP_DBF)
    fields, rows = read_dbf(dbf)
    try:
        tab = find(IRYP_TAB).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        tab = ""
    cit = re.search(r"^Citation:\t(.+)$", tab, re.M)
    citation = (cit.group(1).strip() if cit else "Strauss, J. et al. (2022): Database of Ice-Rich Yedoma Permafrost Version 2 "
                "(IRYP v2) [dataset]. PANGAEA") + " (field sites layer IRYP_v2_field_sites)"
    lic = re.search(r"^License:\t(.+)$", tab, re.M)
    assert not lic or "CC-BY-4.0" in lic.group(1), "IRYP licence changed"
    try:
        null_geom = shp_null_flags(find(IRYP_SHP))
    except FileNotFoundError:
        null_geom = None
    refs = {}
    for r in rows:
        ref = (r["reference_"] + (f", {r['reference1']}" if r["reference1"] and r["reference1"].lower() != "na" else "")).strip()
        if ref:
            refs.setdefault(ref, r["citation_l"])
    src = add_source(
        rn, "iryp2", IRYP_SRC, IRYP_DOI, citation, 2022, "CC-BY-4.0", dbf,
        "Field-sites attribute table (IRYP_v2_field_sites.dbf, 442 records, 22 fields). Site-level summaries taken from the "
        "literature or from experts (field 'source': published/unpublished); the table holds no sample-level values.",
        citations=[(ref, f"citation language as given: {lang}" if lang else None) for ref, lang in sorted(refs.items())],
        shape_note="(IRYP field sites)")
    if not src:
        C.notes.append("source bundle rejected: compilation not loaded")
        return
    b = Bundle("iryp2_field_sites", "IRYP v2 field sites", "literature_site_compilation",
               ["built by hpc/compilations_adapter.py",
                "one site + literature_site_record feature + Yedoma interval + aggregate per located record; values stay as given",
                "positioning accuracy: field position_a 'GPS' -> gps_handheld, 'estimated on maps' -> map_derived, blank -> "
                "precise_method_unstated; radius = the larger of the decimals-implied radius and the class convention",
                "records with latitude = longitude = 0 have no coordinates (the shapefile geometry is null too): not loaded"])
    vocab_vars = rn.vocab.get("variable", set())
    wanted = {f: v for f, v in IRYP_VARIABLES.items() if v[0] in vocab_vars}
    C.extra["variable_codes_found_in_vocab"] = {f: v[0] for f, v in wanted.items()}
    waiting = Counter()
    skipped_rows = []
    for i, d in enumerate(lim(rows), start=1):
        C.read["records"] += 1
        iid = d["internal_I"]
        lat, lon = fnum(d["latitude"]), fnum(d["longitude"])
        if lat is None or lon is None or (lat == 0 and lon == 0):
            skipped_rows.append({"internal_ID": iid, "site": d["site"], "location": d["location"], "region": d["region"],
                                 "reference": f"{d['reference_']} {d['reference1']}".strip(),
                                 "shapefile_geometry_null": bool(null_geom[i - 1]) if null_geom else None})
            continue
        lat_s, lon_s = repr(lat), repr(lon)
        pos = d["position_a"].strip()
        dec = implied_radius_m(lat_s, lon_s, lat)
        if pos.lower() == "estimated on maps":
            acc, unc, basis = "map_derived", max(IRYP_MAP_UNC_M, dec), "class_default_convention" if IRYP_MAP_UNC_M >= dec else "inferred_from_decimal_precision"
        elif dec > 100:
            acc, unc, basis = "rounded_coordinates", dec, "inferred_from_decimal_precision"
        elif pos.upper() == "GPS":
            acc, unc, basis = "gps_handheld", IRYP_GPS_UNC_M, "class_default_convention"
        else:
            acc, unc, basis = "precise_method_unstated", IRYP_UNSTATED_UNC_M, "class_default_convention"
        C.counts[f"accuracy_{acc}"] += 1
        name = d["site"] or d["location"] or f"IRYP field site {iid}"
        site_id, sf_id = ids.stable("site", "iryp2", iid), ids.stable("sf", "iryp2", iid)
        alt = d["altitude"]
        alt_pv = parse.parse_value(alt, comma_decimal=True) if alt and alt.lower() != "na" else None
        add_site_sf(b, site_id=site_id, sf_id=sf_id, name=name, lat=lat, lon=lon, acc=acc, unc=unc, basis=basis,
                    coords=f"{lat_s} {lon_s}", crs="WGS84 decimal degrees (IRYP attribute fields latitude, longitude)",
                    sf_type="literature_site_record", label=name, region=d["region"] or None, known_lit=1,
                    alt_names=d["location"] if d["site"] and d["location"] and d["location"] != d["site"] else None,
                    site_note=f"IRYP v2 field site, internal_ID {iid}; position_accuracy as given: {pos or 'blank'}",
                    surface_elevation_m=alt_pv["value_num"] if alt_pv and alt_pv["censoring"] == "none" else None,
                    elevation_method=f"IRYP field 'altitude' as given: '{alt}' (meter above sea level)" if alt and alt.lower() != "na" else None,
                    note=f"IRYP v2 field-site record; internal_ID {iid}")
        has = {f: d[f] for f in IRYP_VALUE_FIELDS if d[f] and d[f].lower() != "na"}
        for f in has:
            waiting[f] += 1
        loc = f"row internal_ID={iid} #{i}"
        if has:
            int_id = ids.stable("int", sf_id, "yedoma")
            strat = d["stratigrap"]
            b.add("interval", {"interval_id": int_id, "sf_id": sf_id, "interval_kind": "stratigraphic_unit", "label_as_given": strat or None,
                               "strat_unit_code": "CTX_U_YEDOMA" if strat.lower() == "yedoma" else None,
                               "strat_unit_as_given": strat or None, "source_id": src, "source_locator": loc,
                               "note": "Yedoma unit of the IRYP field-site record"})
            agg = ids.stable("agg", sf_id, "iryp2_site_summary")
            b.add("aggregate", {"aggregate_id": agg, "site_id": site_id, "sf_id": sf_id, "interval_id": int_id,
                                "population_as_given": f"Yedoma at IRYP v2 field site {iid}: {name}" + (f" ({d['region']})" if d["region"] else ""),
                                "material_type_code": "MAT_CORE", "n_as_given": None, "member_link_status": "no_members_in_db",
                                "reproduced": "not_attempted", "source_id": src, "source_locator": loc,
                                "note": "site-level literature summary, statistic and N not stated; population = Yedoma deposit (frozen "
                                        "sediment with its ice); values as given: " + jdump(has)})
            occ = ids.stable("occ", "aggregate", agg, src, loc)
            b.add("occurrence", {"occurrence_id": occ, "entity_kind": "aggregate", "entity_id": agg, "source_id": src,
                                 "source_locator": loc, "label_as_given": name, "lat_as_given": d["latitude"], "lon_as_given": d["longitude"],
                                 "elevation_as_given": alt or None, "date_as_given": None,
                                 "extra_as_given": jdump({k: v for k, v in d.items() if v}), "match_assertion_id": None, "note": None})
            C.counts["aggregates"] += 1
            for f, (var, unit) in wanted.items():
                if f in has:
                    add_measurement(b, src, subj=("aggregate_id", agg), var=var, given=f, raw=has[f], unit=unit,
                                    locator=f'column "{f}"', loc=loc, occ=occ, comma=True)
        else:
            C.counts["sites_without_site_level_values"] += 1
    C.read["records_without_coordinates"] = len(skipped_rows)
    C.skip("IRYP records without coordinates", len(skipped_rows),
           "latitude = longitude = 0 in the attribute table and null geometry in the shapefile: no position to load "
           "(site latitude/longitude are mandatory; place names are not geocoded)")
    C.extra["skipped_records"] = skipped_rows
    C.extra["shapefile_geometry_null_for_skipped"] = sum(1 for s in skipped_rows if s["shapefile_geometry_null"])
    C.extra["site_level_values_not_loaded_as_measurements"] = {
        "reason": "no variable in nomenclature/vocab/slot_variable.csv for Yedoma thickness, top, base or wedge-ice %; the values are "
                  "kept verbatim in aggregate.note and occurrence.extra_as_given. Proposed codes are in IRYP_VARIABLES; they are "
                  "loaded as soon as they exist in the vocabulary.",
        "non_empty_values_per_field": dict(waiting), "fields_loaded": sorted(wanted)}
    rn.load("iryp2", "iryp2_field_sites", b)


# ================================================================================================================
# 4. Karjalainen et al. ground-ice grid-cell averages
# ================================================================================================================
def ensure_karjalainen(C):
    """The supplement zip, downloaded to harvest_databases/raw/karjalainen2022/ when absent; sha256 recorded in manifest.csv."""
    d = PSDB / KARJ_DIR
    f, man = d / "essd-2022-144" / "supp.zip", d / "manifest.csv"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(KARJ_URL, headers={"User-Agent": "psdb-compilations-adapter"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data, code = r.read(), getattr(r, "status", None)
        f.write_bytes(data)
        new = not man.exists()
        with open(man, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["repository", "dataset_id", "file", "url", "retrieved_utc", "sha256", "bytes", "http_status", "note"])
            w.writerow(["karjalainen2022", "10.5194/essd-2022-144-supplement", "essd-2022-144/supp.zip", KARJ_URL,
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), hashlib.sha256(data).hexdigest(), len(data), code,
                        "downloaded by hpc/compilations_adapter.py"])
        C.notes.append(f"downloaded {KARJ_URL} ({len(data)} bytes)")
    sha = digest(f, "sha256")
    rec = None
    if man.exists():
        rec = next((r for r in csv.DictReader(open(man, encoding="utf-8")) if r["file"] == "essd-2022-144/supp.zip"), None)
    C.extra["supp_zip"] = {"path": rel_path(f), "sha256": sha, "bytes": f.stat().st_size,
                           "manifest_sha256": rec["sha256"] if rec else None,
                           "matches_manifest": (rec["sha256"] == sha) if rec else None}
    return f, sha


def karjalainen(rn):
    C = rn.ctx("karjalainen2022")
    C.notes += ["GIC is loaded as ice_content_gravimetric (dry-mass basis of the project vocabulary); the supplement states no basis",
                "soil material M/P goes to the interval's host material (MAT_SED/MAT_ORG), MP stays text only; aggregate material = MAT_CORE (bulk frozen core)"]
    zp, sha = ensure_karjalainen(C)
    sheets = read_xlsx(zipfile.ZipFile(zp).read("Supplementary_Data_1.xlsx"))
    vic, gic = (next(v for k, v in sheets.items() if k.startswith(p)) for p in ("VIC", "GIC"))
    ids_of = lambda sh: {r[0].strip() for r in sh[1:] if r and r[0].strip()}
    both = ids_of(vic) & ids_of(gic)
    conv_ids = {r[0].strip() for r in vic[1:] if len(r) > vic[0].index("Transformation from GIC") and r[vic[0].index("Transformation from GIC")].strip()}
    C.notes.append(f"{len(ids_of(vic))} VIC + {len(ids_of(gic))} GIC rows; {len(both)} grid-cell ids appear in both sheets "
                   f"({len(conv_ids & both)} of the {len(conv_ids)} VIC rows converted from GIC have their GIC row in the other sheet); "
                   "such cells share site, feature and interval, and each sheet row keeps its own aggregate")
    refs = {}
    for sheet in (vic, gic):
        h = sheet[0]
        for r in sheet[1:]:
            ref = r[h.index("reference")].strip() if len(r) > h.index("reference") else ""
            if ref:
                refs[ref] = refs.get(ref, 0) + 1
    src = add_source(
        rn, "karjalainen2022", KARJ_SRC, KARJ_DOI,
        "Karjalainen, Olli, et al. (2022): Supplementary Data 1 (Excel workbook; sheets 'Information', 'VIC n=437', 'GIC n=380') to "
        f"the Earth System Science Data Discussions preprint essd-2022-144. Copernicus Publications. https://doi.org/{KARJ_DOI}",
        2022, "CC-BY-4.0", zp,
        f"sha256 of the downloaded zip: {sha}. Each row is a 30 arc-second grid-cell average over N cores. Article title and "
        "journal reference are not recorded locally: complete from the ESSD paper.",
        licence_note="Copernicus supplement; CC BY assumed from the project brief (version 4.0 assumed).",
        citations=[(ref, f"{n} grid-cell rows cite this reference") for ref, n in sorted(refs.items())],
        shape_note="(Karjalainen grid cells)")
    if not src:
        C.notes.append("source bundle rejected: compilation not loaded")
        return
    b = Bundle("karjalainen2022_cells", "Karjalainen et al. ground-ice grid-cell averages", "grid_cell_aggregates",
               ["built by hpc/compilations_adapter.py",
                "one aggregate per sheet row: n_as_given = cores, depth range as given (an interval with a depth position), statistic = mean",
                "VIC rows marked sg/dbd were converted from GIC by the source's compilers: is_derived = 1 with the method in the derivation",
                "a grid cell listed in both sheets shares site, feature and interval; the two aggregates keep their own sheet row",
                "GIC is loaded as ice_content_gravimetric (dry-mass basis of the project vocabulary; the sheet states no basis)"])
    for sheet_name, sheet, var, ucol, unit, vcol in (("VIC", vic, "ice_content_volumetric", "VIC", "%VIC", "VIC"),
                                                     ("GIC", gic, "ice_content_gravimetric", "GIC (%)", "%GIC", "GIC (%)")):
        h = sheet[0]
        col = {n: h.index(n) for n in h}
        pick = lambda r, *names: next((r[col[n]].strip() for n in names if n in col and col[n] < len(r)), "")
        for i, r in enumerate(lim(sheet[1:]), start=1):
            C.read[f"{sheet_name}_rows"] += 1
            rid, x_s, y_s = pick(r, "id"), pick(r, "x"), pick(r, "y")
            lat, lon = fnum(y_s), fnum(x_s)
            if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                C.skip(f"{sheet_name} row", 1, f"no usable coordinates (id {rid})")
                continue
            site, region, country = pick(r, "site"), pick(r, "region"), pick(r, "country")
            key = ("karjalainen2022", rid, x_s, y_s, site)
            site_id, sf_id = ids.stable("site", *key), ids.stable("sf", *key)
            half = KARJ_CELL_ARCSEC / 3600.0 / 2.0
            cell = round(math.hypot(half * 111320.0, half * 111320.0 * math.cos(math.radians(lat))), 1)
            dec = implied_radius_m(y_s, x_s, lat)
            if b.add("site", {"site_id": site_id, "name": site or f"grid cell {rid}", "alt_names": None,
                              "country_code": KARJ_ISO.get(country), "region": "; ".join(v for v in (region, country) if v) or None,
                              "lat": lat, "lon": lon, "location_accuracy_code": "rounded_coordinates",
                              "location_uncertainty_m": max(cell, dec),
                              "uncertainty_basis": "inferred_from_method" if cell >= dec else "inferred_from_decimal_precision",
                              "coords_as_given": f"{y_s} {x_s}", "crs_as_given": "WGS 84 (EPSG:4326) as stated in the Information sheet",
                              "known_only_from_literature": 1,
                              "note": f"grid cell id {rid} (30 arc-second cell); radius = half diagonal of the cell"}):
                b.add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": "literature_site_record",
                                           "label_as_given": f"cell {rid}: {site}" if site else f"cell {rid}", "lat": lat, "lon": lon,
                                           "location_accuracy_code": "rounded_coordinates", "location_uncertainty_m": max(cell, dec),
                                           "uncertainty_basis": "inferred_from_method" if cell >= dec else "inferred_from_decimal_precision",
                                           "coords_as_given": f"{y_s} {x_s}",
                                           "note": "grid-cell average over the cores of the borehole/transect site(s) named"})
                C.counts["cells_sites"] += 1
                why = box_problem(country, lat, lon)
                if why:
                    b.qc("site", site_id, "coordinate_vs_country", why + "; coordinates kept as given")
                    C.flags["coordinate_vs_country"] += 1
            top_s = pick(r, "top (cm)")
            bot_s = pick(r, "bot (cm)", "bottom (cm)")
            top, bot = fnum(top_s) if PLAIN.match(top_s) else None, fnum(bot_s) if PLAIN.match(bot_s) else None
            soil = pick(r, "soil material")
            host = {"M": "MAT_SED", "P": "MAT_ORG"}.get(soil)
            int_id = None
            loc = f"row {sheet_name} id={rid} #{i}"
            if top is not None or bot is not None:
                int_id = ids.stable("int", sf_id, "sampling_interval", top, bot)
                if b.add("interval", {"interval_id": int_id, "sf_id": sf_id, "interval_kind": "sampling_interval",
                                      "label_as_given": f"{top_s}-{bot_s} cm", "host_material_code": host,
                                      "description_as_given": f"soil material {soil}: {KARJ_SOIL.get(soil, 'as given')}" if soil else None,
                                      "source_id": src, "source_locator": loc,
                                      "note": "topmost to lowest sampling depth (cm) of the cores; sampling gaps occur between top and bottom"}):
                    if not add_depth(b, src, interval_id=int_id, top=top, bottom=bot):
                        C.skip(f"{sheet_name} depth range", 1, f"top {top_s} > bottom {bot_s} (id {rid})")
                    else:
                        C.counts["interval_positions"] += 1
            else:
                C.counts["rows_without_depth_range"] += 1
            agg = ids.stable("agg", sf_id, sheet_name, rid, i)
            cores = pick(r, "cores")
            conv = pick(r, "Transformation from GIC") if sheet_name == "VIC" else ""
            ref = pick(r, "reference")
            b.add("aggregate", {"aggregate_id": agg, "site_id": site_id, "sf_id": sf_id, "interval_id": int_id,
                                "population_as_given": f"{site} [grid cell id {rid}; {region + '; ' if region else ''}{country}]",
                                "material_type_code": "MAT_CORE", "n_as_given": int(cores) if cores.isdigit() else None,
                                "member_link_status": "no_members_in_db", "reproduced": "not_attempted",
                                "source_id": src, "source_locator": loc,
                                "note": f"reference as given: {ref} | soil material (source code): {soil or 'not given'}"
                                        + (f" | transformation from GIC: {conv}" if conv else "")})
            occ = ids.stable("occ", "aggregate", agg, src, loc)
            b.add("occurrence", {"occurrence_id": occ, "entity_kind": "aggregate", "entity_id": agg, "source_id": src,
                                 "source_locator": loc, "label_as_given": site or None, "lat_as_given": y_s, "lon_as_given": x_s,
                                 "elevation_as_given": None, "date_as_given": None,
                                 "extra_as_given": jdump({k: v.strip() for k, v in zip(h, r) if v.strip()}), "match_assertion_id": None,
                                 "note": None})
            raw = pick(r, ucol)
            derived = 1 if conv else 0
            if conv and conv not in KARJ_CONVERSION:
                C.counts[f"unknown_transformation_code_{conv}"] += 1
            add_measurement(b, src, subj=("aggregate_id", agg), var=var, given=f"{vcol} ({unit}; Information sheet)", raw=raw,
                            unit=unit, locator=f'column "{vcol}"', loc=loc, occ=occ, stat="mean", derived=derived,
                            derivation=(f"VIC converted from GIC by the source's compilers with the {KARJ_CONVERSION.get(conv, conv)} "
                                        f"(column 'Transformation from GIC' = '{conv}')") if conv else None)
            C.counts[f"{sheet_name}_aggregates"] += 1
            C.counts[f"{sheet_name}_derived_from_GIC"] += derived
    rn.load("karjalainen2022", "karjalainen2022_cells", b)


# ================================================================================================================
# 5. Davies (2018): dates around eastern Beringian tephra beds (decision of the authors, 2026-10-14: the dated exposure samples only)
# ================================================================================================================
def dm_coord(part):
    """One coordinate as printed in the Davies tables ('N 63° 56'', '57°06.61 N', 'N 59.47°', 'W145°52'44.', '65° 18 N') ->
    (value, half-unit in degrees) or None. The hemisphere letter gives the sign."""
    s = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", part.replace("’", "'").replace("′", "'"))
    h = re.search(r"[NSEW]", s)
    nums = re.findall(r"\d+(?:\.\d*)?", s)
    if not h or not nums or len(nums) > 3:
        return None
    parts = [float(x.rstrip(".")) for x in nums]
    val = parts[0] + (parts[1] / 60 if len(parts) > 1 else 0) + (parts[2] / 3600 if len(parts) > 2 else 0)
    last = nums[-1].rstrip(".")
    dec = len(last.split(".")[1]) if "." in last else 0
    unit = {1: 1.0, 2: 1 / 60, 3: 1 / 3600}[len(parts)]
    return (-val if h.group(0) in "SW" else val), 0.5 * unit * 10 ** (-dec)


def dm_pair(s):
    """'N 63° 56', W 138° 58'' -> (lat, lon, radius_m) or None ('nd', blank, one coordinate only)."""
    bits = [b for b in re.split(r",", s or "") if b.strip()]
    if len(bits) != 2:
        return None
    a, b = dm_coord(bits[0]), dm_coord(bits[1])
    if not a or not b or not (-90 <= a[0] <= 90 and -180 <= b[0] <= 180):
        return None
    r = math.hypot(a[1] * 111320.0, b[1] * 111320.0 * math.cos(math.radians(a[0])))
    return a[0], b[0], max(round(r, 1), 10.0)


def davies_material(m):
    """material code of a dated material as given ('Grass stem', 'Peat', 'Bulk soil', 'nd')."""
    low = (m or "").lower()
    if re.search(r"bulk soil|silt|sediment|carbonaceous soil", low):
        return "MAT_SED"
    if re.search(r"peat|muskeg|humi|bulk organic|organic material|organic debris|^nd$|^$", low):
        return "MAT_ORG"
    return "MAT_REMAINS"                                      # picked remains: wood, charcoal, seeds, leaves, stems, nests, coprolites


def davies2018(rn):
    C = rn.ctx("davies2018")
    zp = find(DAVIES_ZIP)
    sheets = read_xlsx(zipfile.ZipFile(zp).read("Davies (2018) Chapter 2 supplementary tables.xlsx"))
    s5 = next(v for k, v in sheets.items() if k.startswith("S5"))
    s6 = next(v for k, v in sheets.items() if k.startswith("S6"))
    classes = {r["location_as_given"]: r for r in csv.DictReader(open(find(DAVIES_CLASSES), encoding="utf-8"))}
    C.notes += ["PI decision 2026-10-14: only dated samples from exposures are loaded; lake and peat cores, trees, archaeological pits and ice "
                "cores are skipped. The class of every location is in hpc/data/davies2018_site_classes.csv (reviewed and accepted by the PI 2026-10-14).",
                "the tables compile dates from the literature: each row keeps its original reference (occurrence note, source_citation rows)",
                "positions are the degrees and minutes printed in the table (radius = half the last printed unit); a row printed 'nd' takes the "
                "position of the same location name when that name has exactly one position in the tables",
                "the stratigraphic context is relative to the tephra bed ('28cm below tephra'), not a depth below the surface: no position rows"]
    rows = []                                                  # (sheet, i, tephra, age, lab, material, context, method, location, coords, ref, comment)
    tephra = ""
    for i, r in enumerate(s5[6:], start=7):
        r = (r + [""] * 10)[:10]
        if r[0].strip() and not any(x.strip() for x in r[1:9]):
            tephra = r[0].strip()
            continue
        if not r[0].strip():
            continue
        rows.append(("S5", i, tephra, r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]))
    for i, r in enumerate(s6[5:], start=6):
        r = (r + [""] * 10)[:10]
        if r[0].strip() and r[1].strip():
            rows.append(("S6", i, r[2], r[0], r[1], r[5], r[3], r[4], r[6], r[7], r[8], r[9]))
    pos_of = defaultdict(set)
    for row in rows:
        p = dm_pair(row[9])
        if p:
            pos_of[row[8].strip()].add((row[9].strip(), p))
    refs = Counter(row[10].strip() for row in rows if row[10].strip())
    src = add_source(
        rn, "davies2018", DAVIES_SRC, DAVIES_DOI,
        "Davies (2018): Chapter 2 supplementary tables (Excel workbook: tephra glass geochemistry, radiocarbon and other dates of eastern "
        f"Beringian tephra beds) and supplementary figures. University of Alberta Dataverse. https://doi.org/{DAVIES_DOI}",
        2018, "licensing_unknown", zp,
        "Thesis chapter supplement; the dates are compiled from the literature (original references kept per row). Only the dated samples of "
        "exposures are loaded (PI 2026-10-14). Author's full name and thesis title to complete from the Dataverse record.",
        licence_note="Licence not checked on the Dataverse landing page (the downloaded zip states none).",
        citations=[(ref, f"{n} dated rows cite this reference") for ref, n in sorted(refs.items())], shape_note="(Davies 2018 dates)")
    if not src:
        C.notes.append("source bundle rejected: compilation not loaded")
        return
    b = Bundle("davies2018_dates", "Davies (2018) dates of eastern Beringian tephra beds, exposures only", "compiled_dated_samples",
               ["built by hpc/compilations_adapter.py", "one sample per dated row; the exposure is the sampling feature, the named place the site"])
    for sheet, i, tephra, age, lab, mat, ctx_, method, loc, coords, ref, comment in rows:
        C.read[f"{sheet}_rows"] += 1
        what = f"{sheet} row"
        cls = (classes.get(loc.strip()) or {}).get("class", "unclassified")
        if cls != "exposure":
            C.skip(what, 1, f"location class '{cls}' (not an exposure)")
            continue
        p, how = dm_pair(coords), "as printed in the row"
        if not p:
            cand = pos_of.get(loc.strip(), set())
            if len(cand) != 1:
                C.skip(what, 1, "no position: 'nd' and the location name has no single position in the tables")
                continue
            coords, p = next(iter(cand))
            how = "position printed for the same location in another row"
            C.counts["positions_borrowed_from_same_location"] += 1
        lat, lon, unc = p
        raw, starred = re.sub(r"\s+", "", age), False
        if raw.startswith("*"):                                # dates the table marks with * (see the sheet note); kept, noted
            raw = raw.lstrip("*")
            C.counts["dates_marked_with_asterisk"] += 1
            starred = True
        m = re.fullmatch(r"([<>≤≥]?)([\d,]+)(?:±([\d,]+))?(ka|calBP)?", raw)
        if sheet == "S5":
            var, unit, note = "radiocarbon_age", "yr BP", None
        elif method.strip().upper() == "OSL":
            var, unit = "osl_age", "a"
            note = "the table writes 'ka' after ages given in years (e.g. 30,000±4,000ka = 30 ka): loaded as years"
        else:
            C.skip(what, 1, f"dating method '{method}' has no variable in the vocabulary")
            continue
        if not m:
            C.skip(what, 1, f"age not readable: {age!r}")
            continue
        value = m.group(1).replace("≤", "<").replace("≥", ">") + m.group(2).replace(",", "")
        unc_ = float(m.group(3).replace(",", "")) if m.group(3) else None
        name = loc.strip() or f"White River Ash section {coords}"
        key = ("davies2018", name, coords)
        site_id, sf_id = ids.stable("site", *key), ids.stable("sf", *key)
        if b.add("site", {"site_id": site_id, "name": name[:120], "alt_names": None, "country_code": None, "region": "eastern Beringia",
                          "lat": lat, "lon": lon, "location_accuracy_code": "rounded_coordinates" if unc > 100 else "precise_method_unstated",
                          "location_uncertainty_m": unc, "uncertainty_basis": "inferred_from_decimal_precision", "coords_as_given": coords,
                          "crs_as_given": "degrees and minutes as printed (datum not stated)", "known_only_from_literature": 1,
                          "note": f"Davies (2018) table location; {(classes.get(loc.strip()) or {}).get('why', '')}"[:400]}):
            b.add("sampling_feature", {"sf_id": sf_id, "site_id": site_id, "sf_type_code": "exposure", "label_as_given": name[:200],
                                       "lat": lat, "lon": lon, "location_accuracy_code": "rounded_coordinates" if unc > 100 else "precise_method_unstated",
                                       "location_uncertainty_m": unc, "uncertainty_basis": "inferred_from_decimal_precision", "coords_as_given": coords,
                                       "note": f"exposure as compiled by Davies (2018); position {how}"})
            C.counts["exposures"] += 1
        loc_ = f"sheet {sheet} row {i}"
        sid = ids.stable("smp", sf_id, sheet, i)
        occ = ids.stable("occ", "sample", sid, src, loc_)
        mcode = davies_material(mat)
        b.add("sample", {"sample_id": sid, "label": lab.strip() or None, "sf_id": sf_id, "sample_kind": "field_sample", "material_type_code": mcode,
                         "material_as_given": mat.strip() or None, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                         "note": f"tephra: {tephra}; context: {ctx_.strip() or 'not stated'}"[:400]})
        b.add("occurrence", {"occurrence_id": occ, "entity_kind": "sample", "entity_id": sid, "source_id": src, "source_locator": loc_,
                             "label_as_given": lab.strip() or None, "lat_as_given": coords, "lon_as_given": None, "elevation_as_given": None,
                             "date_as_given": None, "extra_as_given": jdump({"tephra": tephra, "stratigraphic_context": ctx_, "method": method,
                                                                             "location": loc, "comment": comment}),
                             "match_assertion_id": None, "note": f"original reference as given: {ref.strip() or 'none'}"[:400]})
        mid = ids.stable("mth", "davies2018", method.strip() or "not stated")
        b.add("method", {"method_id": mid, "method_code": None, "name_as_given": method.strip() or "not stated", "instrument": None,
                         "standard_ref": None, "description": "dating method as given in the Davies (2018) tables", "source_id": src})
        if starred:
            note = (note + "; " if note else "") + ("marked * in the source table: not included in the authors' age models, for the reason given "
                                                     f"in its Comments column ({comment.strip() or 'none given'})")
        add_measurement(b, src, subj=("sample_id", sid), var=var, given=f"{'Radiocarbon age' if sheet == 'S5' else 'Age'} as given: {age}",
                        raw=value, unit=unit, locator=f'column "{"Radiocarbon age" if sheet == "S5" else "Age"}"', loc=loc_, occ=occ,
                        unc=unc_, method=mid, note=note)
        C.counts[f"{var}_values"] += 1
    rn.load("davies2018", "davies2018_dates", b)


# ================================================================================================================
DOIS = {"palmtag2022": PALM_DOI, "permhg": PERMHG_DOI, "iryp2": IRYP_DOI, "karjalainen2022": KARJ_DOI, "davies2018": DAVIES_DOI}
COMPILATIONS = {"palmtag": ("palmtag2022", palmtag), "permhg": ("permhg", permhg), "iryp": ("iryp2", iryp),
                "karjalainen": ("karjalainen2022", karjalainen),
                "davies": ("davies2018", davies2018)}
USED_CODES = {"licence": ("ODC-By-1.0", "CC-BY-4.0", "licensing_unknown"), "sampling_feature_type": ("pit", "core", "literature_site_record", "exposure"),
              "material_type": ("MAT_SED", "MAT_ORG", "MAT_CORE", "MAT_REMAINS"), "stratigraphic_unit": ("CTX_U_YEDOMA",),
              "location_accuracy": ("rounded_coordinates", "precise_method_unstated", "place_name_only", "gps_handheld", "map_derived"),
              "variable": tuple(v for _, v, _ in PALM_VARS) + tuple(v for _, v, *_ in PERMHG_VARS) +
                          ("ice_content_volumetric", "ice_content_gravimetric", "radiocarbon_age", "osl_age", "organic_carbon_from_loi")}


def reconcile(con, comp, sid, C):
    """Source rows against rows found in the database (a --limit run does not balance, by design)."""
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    if not sid:
        return None
    if comp == "palmtag2022":
        pairs = {"pedon_rows": (C.read["pedon_rows"], q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature'", sid), 0),
                 "sample_rows": (C.read["sample_rows"], q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id=? AND entity_kind='sample'", sid), 0)}
    elif comp == "permhg":
        pairs = {"soil_rows": (C.read["soil_rows"], q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id=? AND entity_kind='sample'", sid),
                               sum(s["count"] for s in C.skipped if s["what"] == "soil row"))}
    elif comp == "iryp2":
        pairs = {"records": (C.read["records"], q("SELECT COUNT(*) FROM sampling_feature WHERE note LIKE 'IRYP v2 field-site record%'"),
                             C.read["records_without_coordinates"])}
    elif comp == "davies2018":
        pairs = {"dated_rows": (C.read["S5_rows"] + C.read["S6_rows"],
                                q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id=? AND entity_kind='sample'", sid),
                                sum(s["count"] for s in C.skipped if s["what"].endswith(" row")))}
    else:
        pairs = {"sheet_rows": (C.read["VIC_rows"] + C.read["GIC_rows"], q("SELECT COUNT(*) FROM aggregate WHERE source_id=?", sid),
                                sum(s["count"] for s in C.skipped if s["what"].endswith(" row")))}
    return {k: {"source_rows": a, "in_database": b, "skipped": c, "balanced": a == b + c} for k, (a, b, c) in pairs.items()}


def main():
    global LIMIT
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list of: " + ",".join(COMPILATIONS))
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--summary", default=str(OUT / "summary_compilations.json"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    LIMIT, db, t0 = a.limit, Path(a.db), time.time()
    chosen = [c for c in (a.only.split(",") if a.only else COMPILATIONS) if c]
    assert all(c in COMPILATIONS for c in chosen), f"--only takes {list(COMPILATIONS)}"
    for p in (OUT, BUNDLES, db.parent, Path(a.summary).parent):
        p.mkdir(parents=True, exist_ok=True)
    existed = db.exists()
    if existed:                                                 # append to the existing database, never recreate it
        con = sqlite3.connect(db)
        con.execute("PRAGMA foreign_keys = ON")
    else:
        con = loader.create_db(db)
    vocab = loader.vocab_of(con)
    refreshed = 0
    if any(c not in vocab.get(slot, set()) for slot, codes in USED_CODES.items() for c in codes):
        refreshed = loader.load_vocab(con)                      # INSERT OR REPLACE from nomenclature/vocab: only adds or updates terms
        con.commit()
        vocab = loader.vocab_of(con)
    known = {t: set() for t in validator.PK}                    # filled lazily: Runner.load asks the database per bundle
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    rn = Runner(con, known, vocab)
    failed = {}
    for key in chosen:
        comp, fn = COMPILATIONS[key]
        t1 = time.time()
        try:
            fn(rn)
        except Exception as e:                                  # missing or changed input: log and carry on with the next
            failed[comp] = f"{type(e).__name__}: {e}"[:600]
        print(comp, "done" if comp not in failed else "FAILED " + failed[comp], f"{time.time() - t1:.0f} s",
              dict(rn.stats[comp]["loaded"]), flush=True)
    loader.finalize(con)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    summary = {"run": {"database": str(db), "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": LIMIT,
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"),
                       "seconds": round(time.time() - t0), "build_failed": failed,
                       "conventions_for_pi_sign_off": {"palmtag_study_site_point_radius_m": FALLBACK_UNC_M,
                                                       "iryp_gps_radius_m": IRYP_GPS_UNC_M, "iryp_map_estimated_radius_m": IRYP_MAP_UNC_M,
                                                       "iryp_method_unstated_radius_m": IRYP_UNSTATED_UNC_M,
                                                       "karjalainen_radius": "half diagonal of a 30 arc-second cell, or the decimals-implied radius if larger"}},
               "compilations": {}, "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in
                                                 ("site", "sampling_feature", "interval", "sample", "aggregate", "measurement",
                                                  "occurrence", "position", "method", "source", "source_citation", "qc_issue")}}
    for key in chosen:
        comp = COMPILATIONS[key][0]
        st, C = rn.stats[comp], rn.ctxs.get(comp) or Ctx(comp)
        row = con.execute("SELECT source_id FROM source WHERE lower(doi)=lower(?)", (DOIS[comp],)).fetchone()
        sid = row[0] if row else None
        summary["compilations"][comp] = {
            "source_id": sid, "build_failed": failed.get(comp), "rows_read": dict(C.read), "loaded_this_run": dict(st["loaded"]),
            "already_in_db_dropped": dict(st["already_in_db"]), "bundles": {"loaded": st["bundles_loaded"],
                                                                           "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
            "rejected": st["rejected"], "measurements_by_variable": dict(st["measurements_by_variable"]),
            "skipped": C.skipped, "columns_kept_verbatim_not_loaded_as_measurements": dict(C.kept_verbatim),
            "flags_on_loaded_rows": dict(C.flags), "counts": dict(C.counts), "notes": C.notes, "extra": C.extra,
            "in_database_for_this_source": ({
                "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
                "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid),
                "aggregates": q("SELECT COUNT(*) FROM aggregate WHERE source_id=?", sid),
                "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
                "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
                "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
                "features_with_occurrence_or_sample": q("SELECT COUNT(DISTINCT sf_id) FROM (SELECT s.sf_id FROM sample s JOIN occurrence o "
                                                         "ON o.entity_id=s.sample_id AND o.entity_kind='sample' WHERE o.source_id=? UNION "
                                                         "SELECT entity_id FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?)", sid, sid),
            } if sid else None),
            "reconciliation": reconcile(con, comp, sid, C)}
    Path(a.summary).write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    con.close()
    print(json.dumps({"db_counts": summary["db_counts"], "failed": failed, "seconds": summary["run"]["seconds"],
                      "bundles_rejected": {c: v["bundles"]["rejected"] for c, v in summary["compilations"].items()}}, indent=1))


if __name__ == "__main__":
    main()
