"""Load Canadian permafrost borehole data into the EXISTING database $PSDB/db/psdb.gpkg (append only, idempotent).

Inputs are the plain files written by hpc/fetch_canada.py under $DATA/raw/canada/<source>/ (manifest.csv beside them).
One sub-adapter per source FORMAT, one source row each (DOI + licence):

  gsc_of     GSC Open File ASCII table sets (tab-delimited Location / Sample / Ground Ice / Basic Geotechnical / Soil /
             Strength / Who / Miscellaneous): OF 4924 (Mackenzie Valley/Delta, 13,286 boreholes), OF 6041 (43), OF 6677 (21)
  pin        NRCan Permafrost Information Network geotechnical borehole database (GeoPackage, 14,745 rows). The layer is a
             FLATTENED view: one record per sub-table per borehole (the highest RECORD_SEQ). Boreholes that the Open Files
             above carry in full only get an occurrence (the cross-dataset join); boreholes known only from the PIN (OF 3912,
             INAC/GSC database) are loaded with the one record the layer holds, where its sub-records belong together.
  ntgs       NWT Geological Survey workbooks: OR 2022-002 Castagner et al. 2022 (Metadata, Appendices 1-3, raw data workbooks)
             and OR 2019-012 = GSC OF 8652 Ensom et al. 2020 (Appendix G: locations and Sentinel laboratory data)
  nordicana  Nordicana D data zips (only if fetched with --accept-nordicana-terms): layout probe, nothing loaded until the
             layout has been checked by a person

Rules (also written into the bundles' curation notes), as in hpc/compilations_adapter.py:
- Values, units, labels and coordinate strings are kept as given; ids come from gidb.ids.stable; values go through
  gidb.parse.parse_value; locators are `<table>: row <key>=<value> #<i>` and `<table>: column "<header>"`.
- Gravimetric moisture is loaded with the mass basis the report states (GSC Open Files: % of DRY weight). Where a report
  does not state it, the value goes to water_content_unspecified (authors' decision 12, 2026-10-15; ice_content_unspecified before) and qc_note says so. A basis is never assumed.
- Suspected source errors are never corrected: the value is loaded and flagged (qc_flag/qc_note or a qc_issue row). Exceptions, from
  the audit of 2026-10-16 and checked against the report and the data (value_as_given and value_num keep the print, value_norm
  carries the factor, qc_flag 'corrected' with the reason): OF 4924 SPEC_GRAV printed x10 (read x0.1); OF 4924 New2k DENS_DRY in
  lb/ft3 and a bulk density (bulk_density_unspecified, x0.0160185 g/cm3; see NEW2K_DENS_DRY_RULE). Missing-value codes -99 / -999 /
  -9999 of the Open File tables, and negative prints of quantities that cannot be negative, are not loaded (verification round 4, 2026-10-24; the
  cell stays in extra_as_given). PIN clay 0 beside a silt value is a placeholder, not loaded. NTGS lat/lon with a typing error (more than 1 km from the
  printed UTM of the same row and from every other borehole, while the UTM sits next to its neighbours) are replaced by the UTM.
- Columns without a variable in nomenclature/vocab/slot_variable.csv are NOT loaded as measurements. They stay verbatim in
  occurrence.extra_as_given and are tallied in the summary.
- Methods go through the method table (measurement.method_id). NRC / ASTM D4083 ice codes are stored verbatim on the interval
  (ice_description_as_given) with the crosswalked cryostructure code from nomenclature/crosswalks/xw_nrc_*.csv.
- Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_canada.json (counts per source, reconciliation, 20 spot-checked values per source, pyproj check).
Run order: hpc/pangaea_adapter.py -> hpc/compilations_adapter.py -> hpc/fetch_canada.py (any time before) -> THIS script ->
hpc/jobs/scope_check.sbatch -> dashboard/count_compilation.py. pangaea_adapter.py rebuilds the database, so this script has to be
run again after every rebuild. Exit code 3 (and a PROBLEMS list) when a source group failed, a bundle was rejected, a reconciliation
line is unbalanced, a spot check failed or an input file differs from the fetch manifest.
  python hpc/canada_adapter.py [--only gsc_of,ntgs,pin,nordicana] [--db PATH] [--summary PATH] [--raw DIR] [--limit N]
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import sqlite3
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "schema"))
from gidb import ids, loader, parse, validator  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import material_cut  # noqa: E402  the MAT_SED / MAT_ORG cut (2026-11-04)

RAW = DATA / "raw" / "canada"
DB = PSDB / "db" / "psdb.gpkg"
OUT = PSDB / "hpc" / "out"
BUNDLES = DATA / "bundles" / "canada"
XW = PSDB / "nomenclature" / "crosswalks"
TODAY = time.strftime("%Y-%m-%d")
RAISED_BY = "rule:canada_adapter"
LIMIT = 0                                   # --limit N: first N boreholes of each Open File (smoke tests only)
CHUNK = 300                                 # boreholes per bundle
SPOT_N = 20                                 # values per source re-read from the file after loading
PLAIN = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
NRC_SCHEME = "NRC (Pihlainen & Johnston 1962, Technical Memorandum 79) / ASTM D4083"
SLOT_VARIABLES = (  # codes this script writes; checked against the live vocabulary at start
    "water_content_gravimetric_dry", "water_content_gravimetric_wet", "ice_content_unspecified", "visible_ice_content",
    "water_content_unspecified", "visible_ice_class", "excess_ice_content", "gravel_fraction", "sand_fraction", "silt_fraction", "clay_fraction", "organic_matter_content",
    "fines_fraction_uscs", "gravel_fraction_uscs", "sand_fraction_uscs",          # (R3-01, R3-02) provisional terms 2026-10-23
    "liquid_limit", "plastic_limit", "wet_bulk_density", "dry_bulk_density", "frozen_bulk_density", "specific_gravity",
    "salinity", "water_content_volumetric", "sample_temperature", "bulk_density_unspecified", "grain_density",
    "thaw_strain", "grain_size_class_fraction")                                   # (source-complete review, 2026-10-27, repository_001) thaw strain, sieve curve y
USED_CODES = {"licence": ("OGL-Canada-2.0",), "sampling_feature_type": ("borehole",),
              "material_type": ("MAT_SED", "MAT_ORG", "MAT_ROCK", "MAT_ICE", "MAT_CORE", "MAT_WATER_REF"),
              "location_accuracy": ("gps_survey", "rounded_coordinates", "precise_method_unstated", "uncertainty_unknown"),
              "variable": SLOT_VARIABLES,
              "sampling_device": ("crrel_core", "grab_engineering"),
              "method": ("visual_cryostratigraphic_description", "atterberg_limits_test", "gravimetric_oven_drying")}

nfc = lambda s: unicodedata.normalize("NFC", s or "")


# ================================================================================================================
# small helpers and readers (standard library only)
# ================================================================================================================
def fnum(s):
    try:
        return float(str(s).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def jdump(d):
    return json.dumps(d, ensure_ascii=False)


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", str(s)).strip("_") or "x"


def canon(h):
    """Header key: 'RECORD_SEQ', 'Record Seq' and 'Record_Seq' all give 'recordseq'."""
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel_path(p):
    for base in (PSDB, DATA):
        try:
            return Path(p).relative_to(base).as_posix()
        except ValueError:
            pass
    return Path(p).as_posix()


def decode(raw):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


class Table:
    """A tab-delimited ASCII table: header exactly as printed, rows as lists, access by canonical column name."""

    def __init__(self, path, delimiter="\t"):
        self.path = Path(path)
        rows = list(csv.reader(io.StringIO(decode(self.path.read_bytes())), delimiter=delimiter))
        self.header = [h.strip() for h in rows[0]]
        self.index = {}
        for j, h in enumerate(self.header):
            self.index.setdefault(canon(h), j)
        self.n_cols = len(self.header)
        self.malformed = sum(1 for r in rows[1:] if len(r) > self.n_cols)      # extra fields: columns may be misaligned
        self.short = sum(1 for r in rows[1:] if 0 < len(r) < self.n_cols)    # trailing empty fields dropped by the exporter: padded
        self.rows = [(r + [""] * self.n_cols)[:self.n_cols] for r in rows[1:] if any(c.strip() for c in r)]
        self.rowno = list(range(1, len(self.rows) + 1))              # data row number (header excluded)
        self.name = self.path.name

    @classmethod
    def from_sheet(cls, path, sheet_name, rows, header_row=1):
        """A worksheet as a Table. rows[0] is sheet row 1; rowno[k] is the sheet row number of rows[k] (blank rows dropped)."""
        t = cls.__new__(cls)
        hdr = rows[header_row - 1]
        n = len(hdr)
        while n and not str(hdr[n - 1]).strip():
            n -= 1
        t.path, t.name, t.n_cols, t.malformed, t.short = Path(path), sheet_name, n, 0, 0
        t.header = [re.sub(r"\s+", " ", str(h)).strip() for h in hdr[:n]]
        t.index = {}
        for j, h in enumerate(t.header):
            t.index.setdefault(canon(h), j)
        t.rows, t.rowno = [], []
        for k, r in enumerate(rows[header_row:], start=header_row + 1):
            if any(str(c).strip() for c in r[:n]):
                t.rows.append(([str(c) for c in r] + [""] * n)[:n])
                t.rowno.append(k)
        return t

    def has(self, *names):
        return any(canon(n) in self.index for n in names)

    def get(self, row, *names):
        for n in names:
            j = self.index.get(canon(n))
            if j is not None:
                return row[j].strip()
        return ""

    def header_of(self, *names):
        for n in names:
            j = self.index.get(canon(n))
            if j is not None:
                return self.header[j]
        return names[0]

    def find(self, prefix):
        """Header (as printed) of the first column whose canonical name starts with `prefix`, else None."""
        for j, h in enumerate(self.header):
            if canon(h).startswith(canon(prefix)):
                return h
        return None

    def verbatim(self, row, skip=()):
        """{header as printed: value} of the non-empty cells; a repeated header gets ' #2', ' #3' (nothing is overwritten)."""
        sk = {canon(s) for s in skip}
        out, seen = {}, Counter()
        for j, h in enumerate(self.header):
            seen[h] += 1
            if row[j].strip() and canon(h) not in sk:
                out[h if seen[h] == 1 else f"{h} #{seen[h]}"] = row[j].strip()
        return out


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


MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def iso_date(s, pivot=40):
    """ISO date from the forms found in these sources, else None: 2013-04-14, 14-04-2013, 14/04/2013, 01-Feb-73 (two-digit
    years below `pivot` are 20xx), 06-Mar-07, 17/02/26 00:00:00 is NOT guessed, Excel serials 20000..60000."""
    s = (s or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?", s)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else None
    m = re.fullmatch(r"(\d{1,2})[-/ ]([A-Za-z]{3})[a-z]*[-/ ](\d{2,4})", s)
    if m and m.group(2).lower() in MONTHS:
        d, y = int(m.group(1)), int(m.group(3))
        y = y if y >= 100 else (2000 + y if y < pivot else 1900 + y)
        return f"{y:04d}-{MONTHS[m.group(2).lower()]:02d}-{d:02d}"
    if re.fullmatch(r"\d{5}(?:\.\d+)?", s) and 20000 <= float(s) <= 60000:
        import datetime
        return (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(float(s)))).isoformat()
    return None


EXCEL_SERIAL = re.compile(r"\d{5}(?:\.\d+)?")
DMY_TEXT = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})")


def day_first_serial_column(values):
    """(R3-06) True when the date serials of a column were made by a month-first reading of day-first text: the column holds d/m/yyyy text
    with a day above 12 (typed day-first, e.g. '22/03/2012'), and EVERY Excel date serial in it has a day of 12 or less (a d/m text with a day
    up to 12 is what a month-first locale turns into a date; the others stay text). NTGS OR 2022-002 Metadata 'Date of Drilling': 414 texts,
    384 serials, all with day <= 12, 277 of the 330 with a raw-workbook Start Date equal to it only after exchanging day and month (51 have
    day = month). A column with any serial whose day exceeds 12 holds real dates and is not touched."""
    vals = [(v or "").strip() for v in values]
    day_first = any((m := DMY_TEXT.fullmatch(v)) and int(m.group(1)) > 12 for v in vals)
    serials = [iso_date(v) for v in vals if EXCEL_SERIAL.fullmatch(v)]
    serials = [s for s in serials if s]
    return bool(day_first and serials and all(int(s[8:10]) <= 12 for s in serials))


def swapped_serial_date(raw, swap):
    """(iso date, exchanged?) of a date cell; with swap=True an Excel serial's day and month are exchanged back (R3-06). Text dates are read
    by iso_date (day-first) and never exchanged."""
    iso = iso_date(raw)
    if not (swap and iso and EXCEL_SERIAL.fullmatch((raw or "").strip())):
        return iso, False
    y, m, d = iso.split("-")
    return f"{y}-{d}-{m}", d != m


def haversine_m(lat1, lon1, lat2, lon2):
    return parse.haversine_m(lat1, lon1, lat2, lon2)


# ================================================================================================================
# coordinates: UTM -> WGS84 lat/lon (pyproj; own series for NAD83/WGS84 when pyproj is missing)
# ================================================================================================================
try:
    if os.environ.get("CANADA_NO_PYPROJ") == "1":                    # test hook: exercise the fallback without uninstalling pyproj
        raise ImportError("pyproj disabled by CANADA_NO_PYPROJ")
    import pyproj
    from pyproj import Transformer
except ImportError:                                                  # fallback below, recorded in the summary
    pyproj = None
_TRANSFORMERS = {}


def utm_inverse_grs80(zone, e, n):
    """Krueger series, GRS80 (NAD83 and WGS84 agree to ~1 m here): zone, easting, northing (northern hemisphere)."""
    a, f = 6378137.0, 1 / 298.257222101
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
    lon = math.radians(zone * 6 - 183) + math.atan2(math.sinh(eta), math.cos(xi))
    return math.degrees(lat), math.degrees(lon)


def utm_to_latlon(zone, easting, northing, datum):
    """(lat, lon, method text) or None. datum 'NAD27' needs pyproj (PROJ falls back from the NTv2 grid to a 3-parameter shift
    when the grid file is absent: against NRCan's own conversion in the PIN layer the difference was median 11 m, max 31 m)."""
    zone = int(zone)
    if pyproj is not None:
        key = (zone, datum)
        if key not in _TRANSFORMERS:
            epsg = (26700 if datum == "NAD27" else 26900) + zone
            _TRANSFORMERS[key] = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
        lon, lat = _TRANSFORMERS[key].transform(float(easting), float(northing))
        return lat, lon, f"pyproj {pyproj.__version__} / PROJ {pyproj.proj_version_str}: EPSG:{(26700 if datum == 'NAD27' else 26900) + zone} -> EPSG:4326"
    if datum == "NAD83":
        lat, lon = utm_inverse_grs80(zone, float(easting), float(northing))
        return lat, lon, "own Krueger series (GRS80), pyproj not installed"
    return None


# ================================================================================================================
# NRC / ASTM D4083 ice descriptions -> crosswalked cryostructure code
# ================================================================================================================
class NRCMap:
    """Reads nomenclature/crosswalks/xw_nrc_gsc_of6041.csv (exact strings as found in OF 6041) and xw_nrc_astm.csv (symbols)."""
    SYMS = ("Nbn", "Nbe", "Nb", "Nf", "Vx", "Vc", "Vr", "Vs", "Vu", "ICE")
    # spelled-out descriptions found in OF 4924 (report p. 9 code table, plus the variants the database holds) -> symbols
    PHRASES = [
        (r"^visible ice ?- ?indiv\.? ?crystals?( or inclusions)?$", ["Vx"]),
        (r"^visible ice ?- ?coating on particles?$", ["Vc"]),
        (r"^visible ice ?- ?random( or irregular.*)?$", ["Vr"]),
        (r"^visible ice ?- ?stratified( or oriented.*)?$", ["Vs"]),
        (r"^visible ice$", ["V"]),
        (r"^ice not visible,? ?well bonded,? ?no excess ice$", ["Nbn"]),
        (r"^ice not visible,? ?well bonded,? ?excess ice$", ["Nbe"]),
        (r"^ice not visible,? ?no excess ice$", ["Nbn"]),            # reads 'well bonded' into the phrase: see PHRASE_NOTES
        (r"^no visible ice,? ?well bonded$|^well bonded$", ["Nb"]),
        (r"^ice not visible,? ?well bonded$", ["Nb"]),
        (r"^ice not visible,? ?poorly bonded$", ["Nf"]),
        (r"^ice not visible$|^no visible ice$", ["N"]),
        (r"^ice$", ["ICE"]),
        (r"^ice ?\+|^ice with .*inclusions?$", ["ICE+"]),
        (r"^material not frozen$|^not frozen$|^unfrozen ?\??$|^uf$|^thawed$", ["Unfrozen"]),
        (r"^frozen[- ]* ?,? ?type unknown$|^frozen ?\??$|^f ?\??$", ["Frozen"]),
        (r"^fx$|^partially frozen.*$|^partly frozen$", ["FX"]),
    ]
    PHRASE_NOTES = {"ice not visible, no excess ice": "the phrase omits 'well bonded'; read as Nbn because the n subgroup (no excess ice) is defined "
                                                      "for well-bonded frozen soil (xw_nrc_astm.csv)"}
    NOTES = {"ICE+": "ICE + soil type"}

    def __init__(self, xw_dir=XW):
        self.exact, self.sym = {}, {}
        p = Path(xw_dir) / "xw_nrc_gsc_of6041.csv"
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8", newline="")):
                self.exact[r["code_as_found"].strip()] = r
        p = Path(xw_dir) / "xw_nrc_astm.csv"
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8", newline="")):
                if r["scheme"].startswith("NRC (Pihlainen") and r["scheme"].endswith("ASTM D4083"):
                    self.sym[r["source_term"].strip()] = r
        self.single = {}
        for s, r in self.exact.items():                               # bare symbols of the OF 6041 crosswalk: the project's reading
            if re.fullmatch(r"[A-Za-z]+", s) and r["targets"] and "|" not in r["targets"]:
                self.single[s] = (r["targets"], r["relation"])
        self.loaded = bool(self.exact and self.sym)

    @staticmethod
    def _norm_sym(t):
        low = t.lower()
        return "ICE" if low == "ice" else {"nbn": "Nbn", "nbe": "Nbe", "nb": "Nb", "nf": "Nf", "vx": "Vx", "vc": "Vc", "vr": "Vr",
                                           "vs": "Vs", "vu": "Vu"}.get(low, t)

    def symbols(self, text):
        """(symbols, residual text, how). Exact crosswalk string > phrase table > symbol tokens."""
        t = (text or "").strip()
        low = re.sub(r"\s+", " ", t.lower())
        for rx, syms in self.PHRASES:
            if re.search(rx, low):
                return list(syms), "", "phrase"
        toks = re.findall(r"(?<![A-Za-z])(ICE|Nbn|Nbe|Nb|Nf|Vx|Vc|Vr|Vs|Vu|NBN|NBE|NB|NF|VX|VC|VR|VS|VU|UF|Unfrozen|Frozen|F)(?![A-Za-z])", t)
        syms = []
        for tok in toks:
            s = {"UF": "Unfrozen", "Unfrozen": "Unfrozen", "Frozen": "Frozen", "F": "Frozen"}.get(tok) or self._norm_sym(tok)
            if s not in syms:
                syms.append(s)
        resid = re.sub(r"(?<![A-Za-z])(ICE|Nbn|Nbe|Nb|Nf|Vx|Vc|Vr|Vs|Vu|NBN|NBE|NB|NF|VX|VC|VR|VS|VU|UF|Unfrozen|Frozen|F)(?![A-Za-z])", " ", t)
        resid = re.sub(r"[\s,;/+&\-]+", " ", resid).strip()
        return syms, resid, "tokens"

    def lookup(self, text):
        """dict(as_given, symbols, code, targets, relation, frozen_state, residual, how, note) or None for empty/unreadable."""
        t = (text or "").strip()
        if not t or not self.loaded:
            return None
        r = self.exact.get(t) or next((v for k, v in self.exact.items() if k.lower() == t.lower()), None)
        if r:
            syms, resid, how = [x for x in r["components"].split("|") if x], "", "xw_nrc_gsc_of6041 (exact string)"
            targets = [x for x in r["targets"].split("|") if x]
            rel, fs = r["relation"], r["frozen_state"] or None
            if not fs and syms and not any(x in ("Unfrozen",) for x in syms):
                fs = "frozen"                  # NRC groups N, V and ICE describe frozen soil
        else:
            syms, resid, how = self.symbols(t)
            targets, rels = [], []
            for s in syms:
                if s in ("Unfrozen", "Frozen", "FX"):
                    continue
                key = "ICE + soil type" if s == "ICE+" else s
                if s in self.single:
                    tg, rl = self.single[s]
                    targets += [x for x in tg.split("|") if x and x not in targets]
                    rels.append(rl)
                elif key in self.sym:
                    row = self.sym[key]
                    targets += [x for x in row["target"].split("|") if x and x not in targets]
                    rels.append(row["relation"])
            rel = rels[0] if len(rels) == 1 else ("lossy" if rels else "no-equivalent")
            if len(syms) > 1 and any(s not in ("Unfrozen", "Frozen", "FX") for s in syms):
                rel = "lossy"
            fs = None
            codes = [s for s in syms if s in ("Unfrozen", "Frozen", "FX")]
            ice = [s for s in syms if s not in ("Unfrozen", "Frozen", "FX")]
            if codes == ["Unfrozen"] and not ice:
                fs = "unfrozen"
            elif codes == ["FX"]:
                fs = "partially_frozen"
            elif ice and "Unfrozen" not in codes:
                fs = "frozen"                  # NRC groups N, V and ICE describe frozen soil
            elif codes == ["Frozen"]:
                fs = "frozen"
        if not syms and fs is None:
            return None
        pnote = self.PHRASE_NOTES.get(re.sub(r"\s+", " ", t.lower()).replace(" ,", ","))
        note = (f"{NRC_SCHEME}: '{t}' -> symbols {'/'.join(syms) or '-'}; cryostructure targets {'|'.join(targets) or 'none'} "
                f"({rel}); read via {how}" + (f"; {pnote}" if pnote else "") + (f"; unexplained text kept verbatim: '{resid}'" if resid else ""))
        return {"as_given": t, "symbols": syms, "code": targets[0] if len(targets) == 1 else None, "targets": targets,
                "relation": rel, "frozen_state": fs, "residual": resid, "how": how, "note": note}


# ================================================================================================================
# bundle builder, runner, record builders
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
        return self.add("qc_issue", {"issue_id": ids.stable("qc", rule, eid, msg), "entity_kind": kind, "entity_id": eid,
                                     "rule": rule, "severity": severity, "message": msg, "status": "open",
                                     "raised_by": RAISED_BY, "raised_on": TODAY})


class Ctx:
    """What one source reports in the summary."""

    def __init__(self, name):
        self.name = name
        self.read, self.flags, self.kept_verbatim, self.counts = Counter(), Counter(), Counter(), Counter()
        self.skipped, self.notes, self.extra = [], [], {}
        self.expect = defaultdict(int)      # reconciliation: what the loader meant to load, by item

    def skip(self, what, count, why):
        for s in self.skipped:
            if s["what"] == what and s["why"] == why:
                s["count"] += count
                return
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
        self.sf_xy = {}                      # sf_id -> (lat, lon) of boreholes built in this run (PIN cross-check)
        self.spot = defaultdict(list)        # comp -> reservoir of (measurement_id, file, table, key, row_no, column, raw)
        self.spot_seen = Counter()
        self.rng = random.Random(20261013)
        self.loaded_sources = {}             # doi -> source_id
        self.pin_xy = {}                     # pin tag -> {bh_id: (lat, lon)} read from the PIN layer (NAD27 fallback + cross-check)
        self.nrc = NRCMap()

    def ctx(self, name):
        return self.ctxs.setdefault(name, Ctx(name))

    def consider_spot(self, comp, rec):
        """Reservoir sampling of loaded values for the post-load re-read from the source file."""
        self.spot_seen[comp] += 1
        k = self.spot_seen[comp]
        if len(self.spot[comp]) < SPOT_N:
            self.spot[comp].append(rec)
        else:
            j = self.rng.randrange(k)
            if j < SPOT_N:
                self.spot[comp][j] = rec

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
        if d.get("series_point"):                            # (source-complete review, 2026-10-27) points have no PK of their own: they go with their series
            kept = {r["series_id"] for r in d.get("series", [])}
            pts = d["series_point"]
            d["series_point"] = [p for p in pts if p["series_id"] in kept]
            st["already_in_db"]["series_point"] += len(pts) - len(d["series_point"])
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


_MANIFEST = {}


def manifest_retrieved(path):
    """Date (YYYY-MM-DD) the file was fetched, from $DATA/raw/canada/manifest.csv, else None."""
    if not _MANIFEST:
        mp = RAW / "manifest.csv"
        _MANIFEST["rows"] = {}
        if mp.exists():
            for r in csv.DictReader(open(mp, encoding="utf-8", newline="")):
                _MANIFEST["rows"][(RAW / r["source_id"] / r["file"]).as_posix()] = r["retrieved_utc"][:10]
    return _MANIFEST["rows"].get(Path(path).as_posix())


def add_source(rn, comp, default_id, doi, citation, year, licence, licence_note, local_path, note, *, handle=None,
               source_type="dataset", citations=(), shape_note="", is_compilation=0):
    """Load the source row (and the cited-original rows) as its own bundle. An existing source row with the same DOI (or the
    same source_id) wins. Returns the source id, or None when the bundle was rejected."""
    row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi) = lower(?)", (doi,)).fetchone() if doi else None
    if not row:
        row = rn.con.execute("SELECT source_id FROM source WHERE source_id = ?", (default_id,)).fetchone()
    src = row[0] if row else default_id
    if row:
        rn.known["source"].add(src)
    b = Bundle(f"{comp}_source", f"source record for {comp}", "canada_source",
               [f"built by hpc/canada_adapter.py {shape_note}".strip()])
    if src == default_id and not row:
        b.add("source", {"source_id": src, "source_type": source_type, "doi": doi.lower() if doi else None,
                         "handle_or_url": handle or (f"https://doi.org/{doi}" if doi else None), "citation": citation,
                         "year": year, "language": "en", "licence_code": licence, "licence_note": licence_note,
                         "is_compilation": is_compilation, "retrieved_on": manifest_retrieved(local_path) or TODAY, "local_copy": rel_path(local_path),
                         "local_copy_md5": digest(local_path, "md5") if Path(local_path).is_file() else None, "note": note})
    for cited, cnote, cited_id in citations:
        b.add("source_citation", {"citing_source_id": src, "cited_source_id": cited_id, "cited_as_given": cited, "note": cnote})
    ok = rn.load(comp, f"{comp}_source", b)
    if ok and doi:
        rn.loaded_sources[doi.lower()] = src
    return src if ok else None


def add_site_sf(b, *, site_id, sf_id, name, lat, lon, acc, unc, basis, coords, crs, sf_type, label, region=None, country="CA",
                alt_names=None, site_note=None, **sf_fields):
    b.add("site", {"site_id": site_id, "name": name, "alt_names": alt_names, "country_code": country, "region": region,
                   "lat": lat, "lon": lon, "location_accuracy_code": acc, "location_uncertainty_m": unc,
                   "uncertainty_basis": basis, "coords_as_given": coords, "crs_as_given": crs,
                   "known_only_from_literature": 0, "note": site_note})
    sf = {"sf_id": sf_id, "site_id": site_id, "sf_type_code": sf_type, "label_as_given": label, "lat": lat, "lon": lon,
          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords}
    sf.update(sf_fields)
    return b.add("sampling_feature", sf)


def add_depth(b, src, *, sample_id=None, interval_id=None, top=None, bottom=None, value=None, occ=None, note=None,
              basis="as_given", derivation=None, unit="m"):
    """depth_below_surface. Returns False (nothing added) when top > bottom or there is no number."""
    if top is None and bottom is None and value is None:
        return False
    if top is not None and bottom is not None and top > bottom:
        return False                                   # validator: depth top > bottom is an encoding error
    key = sample_id or interval_id
    return b.add("position", {"position_id": ids.stable("pos", key, "depth_below_surface", basis, value, top, bottom),
                              "sample_id": sample_id, "interval_id": interval_id, "axis": "depth_below_surface",
                              "value": value, "top": top, "bottom": bottom, "unit": unit, "reference": None,
                              "uncertainty": None, "basis": basis, "derivation": derivation, "source_id": src,
                              "occurrence_id": occ, "note": note})


EXTRA_UNITS = {"kg/L": ("g_per_cm3", 1.0, "identity: 1 kg/L = 1 g/cm3"), "kg/l": ("g_per_cm3", 1.0, "identity: 1 kg/L = 1 g/cm3")}


def add_measurement(b, src, *, subj, var, given, raw, unit, locator, loc, occ, stat="value", unc=None, method=None,
                    derived=0, derivation=None, flag="unchecked", note=None, comma=False, censor=None, code=None, norm=None):
    """subj = ('sample_id', id) | ('interval_id', id) | ('aggregate_id', id). raw is the source string; nothing is rounded or
    converted. censor = (censoring, detection_limit) overrides the parse (documented cap codes of a source).
    code = text: the cell is a missing-value code or class code, not a number (value_num empty, value_text = the text).
    norm = (unit_norm, factor, normalisation text): a unit factor this loader established for the column (value_num stays the
    printed number, value_norm = value_num * factor; the central unit table is then not applied)."""
    pv = parse.parse_value(raw, comma_decimal=comma)
    if censor:
        pv.update({"censoring": censor[0], "detection_limit": censor[1], "value_num": None, "value_low": None, "value_high": None})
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
    return row if b.add("measurement", row) else None


def add_method(b, src, key, name, *, code=None, description=None, standard_ref=None, instrument=None):
    mid = ids.stable("mth", "canada", src, key)
    b.add("method", {"method_id": mid, "method_code": code, "name_as_given": name[:500], "instrument": instrument,
                     "standard_ref": standard_ref, "description": description[:1000] if description else None, "source_id": src})
    return mid


def add_occurrence(b, src, kind, eid, locator, *, label=None, lat=None, lon=None, elev=None, date=None, extra=None, note=None):
    oid = ids.stable("occ", kind, eid, src, locator)
    b.add("occurrence", {"occurrence_id": oid, "entity_kind": kind, "entity_id": eid, "source_id": src, "source_locator": locator,
                         "label_as_given": label, "lat_as_given": lat, "lon_as_given": lon, "elevation_as_given": elev,
                         "date_as_given": date, "extra_as_given": jdump(extra) if extra else None, "match_assertion_id": None,
                         "note": note})
    return oid


def implied_radius_m(lat_s, lon_s, lat):
    return max(parse.precision_uncertainty_m(lat_s, lon_s, lat) or 0, parse.dms_minute_cell_m(lat_s, lon_s, lat) or 0)


def decimal_location(lat_s, lon_s, lat):
    """Location class from the decimals given (rule of hpc/pangaea_adapter.py and compilations_adapter.py)."""
    unc = max(implied_radius_m(lat_s, lon_s, lat), 10.0)
    return ("rounded_coordinates" if unc > 100 else "precise_method_unstated"), unc, "inferred_from_decimal_precision"


# (authors' decision 2026-10-27, R5 repository_380) samples taken in man-made fill are out of scope; the ground below the fill stays in. A log text names
# fill when it says FILL, ROAD FILL / ROADFILL, BACKFILL, GRANULAR FILL or EMBANKMENT as a word; 'infill(ed)', 'filled', 'filling', 'ice-filled',
# 'Backfilled at completion' (the hole, not the ground), 'fill line', 'not fill' and hedged mentions ('may be fill', 'possibly fill') do not count.
FILL_WORD = re.compile(r"(?<![a-z])(?:road ?fill|granular fill|backfill|fill|embankment)(?![a-z])", re.I)
FILL_NOT = re.compile(r"\bnot\s+(?:a\s+)?fill\b|\bfill\s+line\b|\b(?:may|might|could)\s+be\s+(?:\w+\s+)?fill\b|\b(?:possibly|probably|likely|maybe|possible)\s+(?:\w+\s+)?fill\b"
                      r"|ice[- ]filled", re.I)
SCOPE_FILL_TAG = "[scope:out:other: man-made fill (PI 2026-10-27)]"
SCOPE_POS_TAG = "[scope:out:other: borehole position unresolved, more than 50 km outside its own NTS map area (PI 2026-10-27)]"
# (decision of the authors, 2026-10-27, map panels in of4924_sheets/ from hpc/audit/nts_sheet_evidence.py) OF 4924 holes whose UTM position lies outside the
# printed 1:50 000 sheet but inside the printed 1:250 000 area, decided one by one; keyed on (BOREHOLE, ZONE, EASTING, NORTHING) as given.
# (1) the hole sits alone off the line of holes and a one-digit edit of the UTM puts it on the printed sheet's line (9-29 holes within 1 km;
#     BP24A lands 100-200 m from BP241/BP242/BP24B/BP25B), confirmed by the name series (156 between 155 and 157, BP-46 among BP-46-09xx, ...):
#     the UTM is the typing error; position from the edit, radius at least 1 km (234: 1.8 km from 233/235, radius 2 km).
#     156 is a swap of two digits (579520 -> 597520, 0.2/0.6 km from 155/157), not the one-digit 599520 of the map panels (2 km off).
OF4924_UTM_EDIT = {("BP24A", "10", "542760", "6979020"): ("northing", "6879020"), ("BP-46", "9", "377050", "7472200"): ("northing", "7492200"),
                   ("378", "9", "389000", "7486800"): ("northing", "7496800"), ("BP14-10", "8", "576160", "7507480"): ("easting", "596160"),
                   ("234", "8", "601283", "7498150"): ("easting", "611283", 2000.0), ("156", "8", "579520", "7506770"): ("easting", "597520"),
                   ("982", "9", "475610", "7393140"): ("easting", "495610"), ("981", "9", "495590", "7373460"): ("northing", "7393460")}
OF4924_EDIT_MIN_RADIUS_M = 1000.0
# (2) the UTM position sits among holes that print the sheet it falls in, or on the route at a sheet edge: the sheet number is the typing error,
#     UTM position and stated radius kept (the > 50 km cases 686C6, 687C3, 689S12 follow the generic rule in of_location)
OF4924_SHEET_TYPO = {("53-1623", "10", "494500", "6959850"), ("98-2", "9", "433800", "7477630"), ("212-1776", "10", "524370", "6888390"),
                     ("209-1773", "10", "525060", "6887250"), ("373CF", "10", "500900", "6920600"), ("378CA", "10", "500400", "6928700"),
                     ("7-7971", "8", "565500", "7537650"), ("BP67-7", "9", "419750", "7496250"), ("397CA", "10", "494200", "6956750"),
                     ("445CA", "10", "470740", "7023630"), ("553", "9", "424890", "7490380"), ("BP13-6", "8", "588540", "7508480"),
                     ("528", "9", "421985", "7493920"), ("524", "9", "421140", "7493870"), ("BP10-4", "8", "583890", "7512320"),
                     ("NW6TP1", "9", "591750", "7235200"), ("254DH2", "10", "407850", "7186600")} \
    | {(f"27-{k}", "8", "604450", "7504700") for k in (13, 14, 16, 17, 18, 19, 20, 21)}       # 254DH2: 0.2 km from 254DH1 (name series)
# (2b) north of 68 N the NTS self-check cannot run; the name series shows two zone typos: zone 8 puts N74-61 1.1 km from N74-60/62 and N74-808
#      1.5 km from N74-807/809 (zone 9 puts them 240 km east)
OF4924_ZONE_EDIT = {("N74-61", "9", "515460", "7656830"): "8", ("N74-808", "9", "465350", "7640620"): "8"}
# (2c) TEMR10 lies 0.5 km from TEMR11, which prints 95O: its printed map number 96O is the typing error; position and stated radius kept
OF4924_MAPNO_TYPO = {("TEMR10", "10", "468200", "7053300"): ("96O", "95O", "TEMR11")}
# (3) position unresolved, out of scope: 3089 lies 81 km from its printed sheet and 93-115 km from 3088/3090 (authors: out, not moved to the edited
#     northing); N74-B30 lies 87-91 km from N74-B28/B29 with no digit or zone edit near them (north of 68 N, no NTS check).
#     Holes not listed (TP10631, N73-45, FN16TP1) keep the radius widened to reach the printed sheet.
OF4924_POS_OUT = {("3089", "10", "567350", "6984120"): "UTM and printed NTS sheet 81 km apart, 93-115 km from 3088 and 3090",
                  ("N74-B30", "8", "511480", "7550600"): "87-91 km from N74-B28 and N74-B29 of its own name series"}

# ---- (source-complete review, 2026-10-27, repository_001) source-complete review of OF 4924 (R01.md) ----
# man-made material the fill words miss: USC 'GARB' in a Soil unit 'Garbate' (CR4), 'Woodchips' / 'Woodschips' (pipeline insulation, EMR84-2B-*).
# Matched as the WHOLE field (USC, soil type or description), so 'occ. wood chips' in a natural sand does not count.
OF_FILL_EXTRA = re.compile(r"^\s*(?:garb(?:age|ate)?|woods?\s?chips)\s*$", re.I)
OF_WATER_WORD = re.compile(r"^\s*water\s*$", re.I)                  # a Soil unit whose type, USC or whole description is 'Water'
OF_ICE_WORD = re.compile(r"^\s*(?:ice|i)\s*$", re.I)                 # the lake / river ice cover above it ('Ice' / 'I')
SCOPE_WATER_TAG = "[scope:out:water: sample inside the logged water column (ice cover and water) of a hole drilled through a lake or channel (SC 2026-10-27)]"
SCOPE_SUBWATER_TAG = "[scope:out:lake: sediment below a lake or channel water column, not logged frozen (PI F 2026-10-27)]"
# Sample-table rows filed under the wrong borehole: IDs 7727-7731 carry RECORD_SEQ 1-5 of '167-3!' (its Basic Geotechnical #1-4 and Ground Ice
# #5 name '167-3!', a borehole of the Location table) but print '167-3', which made RECORD_SEQ 1-5 of 167-3 ambiguous (both sets' M_C lost)
OF4924_SAMPLE_BH = {i: ("167-3", "167-3!") for i in ("7727", "7728", "7729", "7730", "7731")}
# sieve columns of the Basic Geotechnical table (report p. 6-7: percent passing the #4 / #10 / #40 / #200 sieve) -> sieve_passing_curve points
OF_SIEVES = (("no4", 4750.0), ("no10", 2000.0), ("no40", 425.0), ("no200", 75.0))
# 'thaw settlement test on sample 3 at 2.0 to 2.2 m, thaw strain = 13.9 %' (78 Soil-table descriptions, H80-H82 holes; 13 print a negative strain)
THAW_STRAIN_RE = re.compile(r"sample\s+(?P<no>\S+?)\s+at\s+(?P<top>\d+(?:\.\d+)?)\s+to\s+(?P<bot>\d+(?:\.\d+)?)\s*m\b.*?thaw\s+strain\s*=\s*"
                            r"(?P<val>-?\s*\d+(?:\.\d+)?)\s*(?P<pct>%?)", re.I)


def of_fill_extra(*fields):
    """ (source-complete review, 2026-10-27) the field that names garbage or wood chips as a whole, or None."""
    return next((f.strip() for f in fields if f and OF_FILL_EXTRA.match(f)), None)


def of_water_columns(units):
    """ (source-complete review, 2026-10-27) [(top, bottom, text)] of the water columns of one hole: a Soil unit 'Water' (type, USC or whole description), extended
    upward through the 'Ice' / 'I' units directly above it (the ice cover of the lake or channel the hole was drilled through).
    units: dicts with top, bot, usc, stype, desc (numbers or None), in log order."""
    out = []
    for k, u in enumerate(units):
        if u["top"] is None or u["bot"] is None or not any(OF_WATER_WORD.match(x or "") for x in (u["stype"], u["usc"], u["desc"])):
            continue
        top, parts = u["top"], [f"water {u['top']:g}-{u['bot']:g} m"]
        for v in reversed(units[:k]):
            if v["top"] is not None and v["bot"] is not None and abs(v["bot"] - top) < 0.011 and \
                    any(OF_ICE_WORD.match(x or "") for x in (v["stype"], v["usc"])):
                top = v["top"]
                parts.insert(0, f"ice {v['top']:g}-{v['bot']:g} m")
            else:
                break
        out.append((top, u["bot"], ", ".join(parts)))
    return out


def of_eba1975(who_rows):
    """(decision F 2026-10-27) True for an EBA Engineering hole of 1975 (Who CONTRACTOR, END_DATE): the Richards Island / Mackenzie Delta holes drilled
    through lake and channel ice. who_rows: (contractor, end date) of the hole, or of the hole without its trailing 'A' when the redrill has no
    Who row of its own (XA1-1A, XD2-3A, XE3-8A)."""
    if not who_rows:
        return False
    con, end = who_rows
    d = iso_date(end, pivot=40) if end else None
    return "EBA" in (con or "").upper() and bool(d) and d.startswith("1975")


def set_frozen(sample, state, as_given):
    """(decision A 2026-10-27, coding-assistant correction 2026-10-28) a source column that states frozen / unfrozen for the sample sets the sample's
    frozen_state ('frozen', 'unfrozen', 'partially_frozen', 'unknown') with the source's wording in frozen_state_as_given; physical_status
    (the curation state) is left alone. Returns True when set."""
    if state not in ("frozen", "unfrozen", "partially_frozen", "unknown"):
        return False
    sample["frozen_state"], sample["frozen_state_as_given"] = state, (as_given or "")[:500] or None
    return True


def parse_thaw_strains(text):
    """ (source-complete review, 2026-10-27) [dict(no, top, bot, raw, value)] of the thaw-settlement tests a Soil-table description reports."""
    out = []
    for m in THAW_STRAIN_RE.finditer(text or ""):
        val = re.sub(r"\s+", "", m.group("val"))
        out.append({"no": m.group("no").rstrip(",."), "top": float(m.group("top")), "bot": float(m.group("bot")), "raw": val,
                    "printed": m.group(0)[m.group(0).lower().rfind("thaw"):].strip(), "value": float(val)})
    return out


def sieve_points(cells):
    """ (source-complete review, 2026-10-27) [(x_um, y, raw, header)] of the valid sieve cells of one row; cells: [(canonical column, header, raw)] in OF_SIEVES
    order. Missing-value codes and negative prints are not points."""
    sizes = dict(OF_SIEVES)
    pts = []
    for cn, hdr, raw in cells:
        y = fnum(raw) if raw else None
        if y is None or y in OF_MISSING_CODES or y < 0:
            continue
        pts.append((sizes[cn], y, raw, hdr))
    return sorted(pts)


def man_made_fill(text):
    """The fill word(s) a log text names (decision of the authors, 2026-10-27), or None."""
    t = FILL_NOT.sub(" ", text or "")
    found = sorted({m.group(0).lower() for m in FILL_WORD.finditer(t)})
    return ", ".join(found) or None


def usc_material(usc):
    """(material code, rule text) from a USC / material symbol as printed (soil symbols, ICE, rock names, PT)."""
    u = (usc or "").strip().upper()
    if not u:
        return "MAT_SED", "default: mineral soil material (no USC symbol given)"
    soil = re.search(r"(?<![A-Z])(GW|GP|GM|GC|SW|SP|SM|SC|ML|CL|OL|MH|CH|OH|CI)", u) is not None
    if re.search(r"ICE", u) or u in ("I", "ICEE"):
        if soil or re.search(r"\+|WITH|PT", u):
            return "MAT_CORE", "symbol names ice together with soil: bulk frozen sample (ice + soil)"
        return "MAT_ICE", "symbol names ice only"
    # (source-complete review, 2026-10-27, repository_001) OF 4924 writes 'Ice + CL' also as 'I+ CL', 'I+ML', 'SM +I', 'ML+I', 'I+' (I = ice in the report's code
    # table): the same bulk frozen sample as 'Ice + CL' ('CI+ML' is clay + silt: the I there belongs to CI)
    if re.search(r"(?<![A-Z])I\s*\+|\+\s*I(?![A-Z])", u):
        return "MAT_CORE", "symbol names ice (I) together with soil: bulk frozen sample (ice + soil), as 'Ice + <soil>' (SC 2026-10-27)"
    # (source-complete review, 2026-10-27) CYSN claystone, MLSHL silt / shale (OF 4924), MUDSTONE (NTGS OR 2022-002, report class Rock)
    if re.search(r"SHLE|SHALE|^SH$|LMSN|DLMT|MDSN|SNDS|SLSN|QRTZ|COAL|^BR$|BEDROCK|ROCK|CYSN|SHL|MUDSTONE|CLAYSTONE|SILTSTONE|SANDSTONE", u):
        return "MAT_ROCK", "symbol names bedrock"
    if u == "SNOW":                                     # (source-complete review, 2026-10-27) OF 4924 EMR84-5A-G2: snow logged at 1.2-2.9 m (ditch backfill?)
        return "MAT_WATER_REF", "symbol names snow: not ground material (SC 2026-10-27)"
    if re.match(r"^(PT|PEAT|MOSS|VGTN|ORGANICS?|TOPSOIL)", u):
        return "MAT_ORG", "symbol names peat, moss, vegetation or organic soil"
    return "MAT_SED", "default: mineral soil material (USC soil symbol, no peat or organic horizon named)"


# ================================================================================================================
# 1. GSC Open File ASCII table sets (OF 4924, OF 6041, OF 6677)
# ================================================================================================================
OGL_NOTE = ("Open Government Licence - Canada 2.0 as stated by the Crossref and OSTR records of the publication. The archive also "
            "holds the legacy GSC end-user agreement for CD-ROM data (stored beside the data; internal use, single computer): "
            "the PI should confirm which governs redistribution.")
OF6041_DATUM_NOTE = "report states NAD83; NAD27 used because the PIN positions fit it (PI decision 2026-10-13)"
OF = {
    "of4924": {
        "comp": "gsc_of4924", "dir": "gsc_of4924", "tdir": "Mackenzie Valley Database and maps/txt files", "src_id": "src:gsc:of4924",
        "doi": "10.4095/220383", "year": 2005, "handle": "https://ostrnrcan-dostrncan.canada.ca/handle/1845/184185", "pin_tag": "OF4924",
        "files": {"location": "location.txt", "sample": "sample.txt", "ground_ice": "ground_ice.txt", "geot": "basic_geotechnical.txt",
                  "soil": "soil.txt", "strength": "strength.txt", "who": "who.txt", "misc": "miscellaneous.txt",
                  "meta": "metatable.txt", "comments": "comments.txt"},
        "citation": "Smith, S.L.; Burgess, M.M.; Chartrand, J.; Lawrence, D.E. (2005): Digital borehole geotechnical database for the "
                    "Mackenzie Valley/Delta region. Geological Survey of Canada, Open File 4924, 25 p. and digital database (CD-ROM). "
                    "Natural Resources Canada. https://doi.org/10.4095/220383",
        "datum": "NAD27", "datum_text": "Datum NAD27 (Location table, 'Easting (m)' / 'Northing (m)')", "cap999": True,
        "rows_expected": 13286,
        "note": "Permafrost-region geotechnical boreholes (Mackenzie Valley/Delta): ground-ice descriptions (NRC / ASTM D4083), visible ice, excess ice "
                "and moisture content of frozen soil samples. Mackenzie Valley Geotechnical Data Bank (Proudfoot & Lawrence 1976) plus boreholes added in "
                "the 1990s and after 2000; ASCII tables of the open file (txt files folder). Not loaded: MS Access file, shapefiles and MapInfo tables "
                "(same data), web viewer, ArcExplorer."},
    "of6041": {
        "comp": "gsc_of6041", "dir": "gsc_of6041", "tdir": "txt", "src_id": "src:gsc:of6041", "doi": "10.4095/226435", "year": 2009,
        "handle": "https://ostrnrcan-dostrncan.canada.ca/handle/1845/178319", "pin_tag": "OF6041",
        "files": {"location": "Location.txt", "sample": "Sample.txt", "ground_ice": "Ground Ice.txt", "geot": "Basic Geotechnical.txt",
                  "soil": "Soil.txt", "strength": "Strength.txt", "who": "Who.txt", "misc": "Miscellaneous.txt"},
        "citation": "Smith, S.L.; Chartrand, J.; Nguyen, T.-N.; Riseborough, D.W.; Ednie, M.; Ye, S. (2009): Geotechnical database and "
                    "descriptions of permafrost monitoring sites established 2006-07 in the central and southern Mackenzie Corridor. "
                    "Geological Survey of Canada, Open File 6041, CD-ROM. https://doi.org/10.4095/226435",
        "datum": "NAD27", "datum_text": "Datum NAD27 (PI decision 2026-10-13). The report states 'Datum NAD83' ('Easting (m) - ... (Datum NAD83)'), but the UTM positions fit "
                                       "the PIN positions only when read as NAD27; positions by GPS, horizontal accuracy < 10 m (report note)",
        "gps_unc_m": 10.0, "cap999": False, "rows_expected": 43,
        "note": "Permafrost monitoring sites: 43 boreholes drilled 2006-07 and instrumented with ground temperature cables; ground ice, visible ice and "
                "moisture content of permafrost soil. Loaded: ASCII tables Location, Sample, Ground Ice, Basic Geotechnical, "
                "Soil, Strength, Who, Miscellaneous. Not loaded as records: Active Layer, Temperature Profiles (ground temperatures, not samples)."},
    "of6677": {
        "comp": "gsc_of6677", "dir": "gsc_of6677", "tdir": "txt", "src_id": "src:gsc:of6677", "doi": "10.4095/287167", "year": 2010,
        "handle": "https://ostrnrcan-dostrncan.canada.ca/handle/1845/159868", "pin_tag": "OF6677",
        "files": {"location": "Location.txt", "sample": "Sample.txt", "ground_ice": "Ground Ice.txt", "geot": "Basic Geotechnical.txt",
                  "soil": "Soil.txt", "who": "Who.txt", "site": "Site Description.txt", "geochem": "Geochemical.txt"},
        "citation": "Wolfe, S.A.; Smith, S.L.; Chartrand, J.; Kokelj, S.; Palmer, M.; Stevens, C.W. (2010): Geotechnical database and "
                    "descriptions of permafrost monitoring sites established 2006-2010 in the northern Mackenzie Corridor, Northwest "
                    "Territories. Geological Survey of Canada, Open File 6677, 1 CD-ROM. https://doi.org/10.4095/287167",
        "datum": "NAD83", "datum_text": "Datum NAD83 (report, Location table); positioning method not stated", "cap999": True,
        "rows_expected": 21,
        "note": "Permafrost monitoring sites: 21 sites 2006-2010 (northern Mackenzie Corridor); ground ice, visible ice and moisture content of permafrost soil. "
                "Loaded: ASCII tables Location, Sample, Ground Ice, Basic Geotechnical, Soil, Who, Site Description. "
                "Not loaded as measurements: Geochemical (porewater and soil chemistry columns stay verbatim in the occurrences, only "
                "'Unit MC' is loaded), Near Surf Temp, Temp Envelopes."},
}
# OF 4924 code tables (report 'Sample', 'Miscellaneous'): text kept verbatim in the *_as_given fields
OF4924_TYPE = {"0": "No sample taken", "1": "Split-Spoon sample", "2": "Shelby Tube sample", "3": "Rock core or Barrel sample",
               "4": "Method unspecified", "5": "Cuttings", "6": "Hammer", "core": "Rock Core", "crre": "CRREL drill", "G": "Grabber",
               "B": "Barrel sample"}
DEV_TEXTS = {"split-spoon sample", "sample meth. unknown", "rock core or barrel", "shelby tube sample"}
LOC_PREC = {"1": ("0-50 m", 50.0), "2": ("50-100 m", 100.0), "3": ("100-200 m", 200.0), "4": ("200-500 m", 500.0),
            "5": ("500-1000 m", 1000.0), "6": (">1000 m", None), "0": ("no information recorded", None)}
ELEV_PREC4924 = {"0": ("not recorded", None), "1": ("elevation from the original record", None),
                 "2": ("estimated from 1:50,000 NTS map, 25 ft contour interval", 25 * 0.3048 / 2),
                 "3": ("estimated from 1:50,000 NTS map, 50 ft contour interval", 50 * 0.3048 / 2),
                 "4": ("estimated from 1:50,000 NTS map, 100 ft contour interval", 100 * 0.3048 / 2),
                 "5": ("estimated from 1:250,000 NTS map, 100 ft contour interval", 100 * 0.3048 / 2),
                 "6": ("estimated from 1:250,000 NTS map, 500 ft contour interval", 500 * 0.3048 / 2)}
ELEV_PREC6041 = {"0": ("not recorded", None), "1": ("elevation taken from a GPS unit (report: accuracy 10-40 m)", 40.0),
                 "2": ("estimated from 1:50,000 NTS map, 25 m contour interval", 12.5),
                 "3": ("estimated from 1:50,000 NTS map, 50 m contour interval", 25.0)}
UNKNOWN_RADIUS_M = 1000.0      # convention: schema needs a number where the source gives none or only '>1000 m'
# (canonical column names, variable, unit as printed, method key, short report definition)
GEOT_VARS = [
    (("gravel",), "gravel_fraction", "%", "grain", "percent gravel by weight"),
    (("sand",), "sand_fraction", "%", "grain", "percent sand by weight"),
    (("silt",), "silt_fraction", "%", "grain", "percent silt by weight"),
    (("clay",), "clay_fraction", "%", "grain", "percent clay by weight"),
    (("organic", "organicmatter"), "organic_matter_content", "%", "grain", "percent organic content (basis not stated in the report)"),
    (("mc", "bulkmc"), "water_content_gravimetric_dry", "%", "moisture",
     "gravimetric moisture content expressed as a percent of the dry weight"),
    (("liqlimit",), "liquid_limit", "%", "atterberg", "Atterberg liquid limit (% dry weight)"),
    (("plalimit",), "plastic_limit", "%", "atterberg", "Atterberg plastic limit (% dry weight) or plasticity code"),
    (("porewatersalinity",), "salinity", "ppt", "salinity", "total dissolved constituents of the porewater, parts per thousand by weight"),
    (("volwatercontent",), "water_content_volumetric", "%", "volumetric", "volumetric moisture content as a percent of the soil volume"),
    (("bulkdensity",), "dry_bulk_density", "kg/L", "density", "apparent density of the soil sample after drying"),
    (("wetbulkdensity",), "wet_bulk_density", "kg/L", "density", "apparent density of the soil sample at field water content"),
]
GEOT_VERBATIM = ("maxsize", "no4", "no10", "no40", "no200", "indplas")      # no variable: kept in extra_as_given, tallied
STRENGTH_VARS = [
    (("densnat", "natdens"), "wet_bulk_density", "kgm-3", "density", "density of natural soil sample"),
    (("densdry", "drydens"), "dry_bulk_density", "kgm-3", "density", "density of the soil sample after drying"),
    (("densfroz",), "frozen_bulk_density", "kgm-3", "density", "density of the frozen soil sample"),
    (("specgrav",), "specific_gravity", None, "density", "specific gravity: ratio of particle density to density of water"),
]
STRENGTH_VERBATIM = ("prmaxden", "proptmc", "penetrat")
# Audit fixes of 2026-10-16 (agentic, faults F10 and F11), checked against the OF 4924 report and the data:
OF_MISSING_CODES = {-99.0, -999.0, -9999.0}     # missing-value codes (OF 4924 GRAVEL -99 once, NO_10/NO_40/NO_200 -99 four times): no value
# Audit R4 (2026-10-24): quantities that cannot be negative; a negative print of one of them is not stored (scan of every OF 4924 numeric
# column: GRAVEL -99, LIQ_LIMIT -10, DENS_DRY -1599984 are the only negatives of loaded columns; IND_PLAS and NO_* are not loaded as values)
OF_NONNEGATIVE = {"gravel_fraction", "sand_fraction", "silt_fraction", "clay_fraction", "organic_matter_content", "water_content_gravimetric_dry",
                  "liquid_limit", "plastic_limit", "salinity", "water_content_volumetric", "dry_bulk_density", "wet_bulk_density",
                  "frozen_bulk_density", "specific_gravity", "bulk_density_unspecified"}
# OF 4924 Strength SPEC_GRAV: the report defines 'Specific gravity of the sample defined as the ratio of the particle density to the
# density of water' (a ratio near 2.65), but 406 of the 409 values (all of the MV data bank) lie between 15 and 28.4 (398 between 20 and
# 35): stored x10. Values above 10 are read x0.1; the three New90 values (2.6-2.7) are already ratios.
SPEC_GRAV_X10_ABOVE = 10.0
# OF 4924 Strength DENS_DRY of boreholes with Location ORIGINAL_DB = New2k: the header and the report say 'Dens Dry (kgm-3)', but 754 of
# the 755 values are 21-125 (median 107; MV 1488, New90 1584). Phase relations on the same samples (Sr = w Gs / e, Gs 2.65, mineral USC,
# M_C of the same RECORD_SEQ, 159 samples): read as DRY density in lb/ft3 the degree of saturation is 1.84 (P10-P90 1.37-2.26; 94 % of
# samples above 1.1, impossible); read as BULK (field-state) density in lb/ft3 it is 0.90 (0.74-0.97), the same as the MV DENS_NAT and
# DENS_DRY references (0.89). So: unit lb/ft3, quantity a bulk density at field (probably frozen) state, not a dry density. Loaded as
# bulk_density_unspecified with value_norm = value x 0.0160185 g/cm3. The one New2k value above 300 (1658, H82-F2A #7) is kg/m3 and stays.
NEW2K_DENS_DRY_RULE = True                      # authors' decision 5a (2026-10-21): option B. False: load New2k DENS_DRY as printed (dry_bulk_density, kg/m3), flagged
NEW2K_PCF_BELOW = 300.0
PCF_TO_G_CM3 = 0.0160185                        # 1 lb/ft3 = 16.0185 kg/m3
# Audit round 3 (R3-01, R3-02), checked against the OF 4924 report p. 6 ('Gravel - percent gravel (greater than #4 size sieve ...)', 'Sand -
# from #4 to #200 size sieve', 'Silt - from #200 to 2 micron', 'No 200 - percent passing through the #200 size sieve') and the data:
# - USCS classes: GRAVEL = 100 - NO_4 in 2,864 of 3,005 OF 4924 rows (within 1 %), so GRAVEL and SAND are the USCS gravel (>4.75 mm) and sand
#   (0.075-4.75 mm): gravel_fraction_uscs / sand_fraction_uscs. Two exceptions found in the data keep gravel_fraction / sand_fraction (class
#   limits as the source used them): the 202 New90 holes whose Soil 'Bottom' note says 'M.I.T. Grain Size Classification' (gravel > 2 mm), and
#   rows with GRAVEL = 100 - NO_10 (#10 = 2 mm) but not 100 - NO_4 (88 rows, 23 GSC MV holes; a hole with such rows and none of the USCS kind
#   is a 2 mm hole as a whole).
# - Fines: where CLAY is blank, SILT holds silt AND clay when SILT = NO_200 (the fines), when GRAVEL + SAND + SILT = 100 (no room for clay;
#   blanks count 0), or when the hole's Soil note says 'Clay and Silt were entered as one percentage' (88 New90 holes): fines_fraction_uscs.
#   The same for CLAY with SILT blank and GRAVEL + SAND + CLAY = 100. silt_fraction / clay_fraction stay only where both are given (a real
#   split); a single value without any of these proofs keeps its variable, flagged questionable. In an M.I.T. or 2 mm hole the fines limit is
#   not 0.075 mm, so a proven silt+clay value there keeps silt_fraction / clay_fraction, flagged questionable (no variable for <0.06 mm).
GRAIN_TOL = 1.01                                # percentage points: sums to 100 and GRAVEL = 100 - NO_4 within the rounding of the print
FINES_NOTE_RE = re.compile(r"clay\s+and\s+silt\s+were\s+entered\s+as\s+one\s+percentage", re.I)
MIT_NOTE_RE = re.compile(r"M\.\s*I\.\s*T\.\s*grain\s+size\s+classification", re.I)


def sieve_scheme(g, s, n4, n10, n200):
    """'uscs' | 'mm2' | None: the gravel limit a grain-size row proves with its own sieve columns (R3-02). GRAVEL = 100 - NO_4 -> 4.75 mm
    (USCS); GRAVEL = 100 - NO_10 and not 100 - NO_4 -> 2 mm; without GRAVEL, SAND = NO_4 - NO_200 -> USCS. Negative values are codes."""
    ok = lambda *v: all(x is not None and x >= 0 for x in v)
    if ok(g, n4):
        a = abs(g - (100 - n4)) <= GRAIN_TOL
        b = ok(n10) and abs(g - (100 - n10)) <= GRAIN_TOL
        if a and not b:
            return "uscs"
        if b and not a:
            return "mm2"
        return None
    if g is None and ok(s, n4, n200) and abs(s - (n4 - n200)) <= GRAIN_TOL:
        return "uscs"
    return None


FINES_ASSUMED_NOTE = ("the source names no sieve sizes; Canadian geotechnical practice (ASTM / USCS, No. 200 sieve = 0.075 mm) is assumed "
                      "(PI decision 2026-10-23)")


def grain_classes(g, s, si, cl, *, scheme="uscs", n200=None, fines=None, hole_note=False, fines_assumed=False):
    """(R3-01, R3-02) {base variable: (variable to store, note or None, questionable)} for the four fraction columns of one row.
    g, s, si, cl, n200, fines: numbers or None. scheme: 'uscs' (GRAVEL > No. 4 sieve, SAND No. 4 - No. 200), 'mm2' / 'mit' (gravel > 2 mm)
    or 'unknown' (the source names no sieve). hole_note: the source says clay and silt were entered as one percentage.
    fines_assumed: with scheme 'unknown' (PIN layer, NTGS template), a proven silt + clay value becomes fines_fraction_uscs on the assumption
    of Canadian geotechnical practice (authors' decision 2026-10-23); gravel and sand follow the same assumption (verification round 4, 2026-10-24)."""
    out = {}
    uscs = scheme == "uscs"
    # audit R4 (repository_302 PIN, repository_446 NTGS), 2026-10-24: where the fines are read on the ASTM / USCS assumption, gravel and sand
    # of the same row are the USCS classes too (one scheme per row; PIN rows that carry sieve columns prove USCS 1,434 times against 2 mm 21 times)
    assumed = scheme == "unknown" and fines_assumed
    if g is not None:
        out["gravel_fraction"] = ("gravel_fraction_uscs", "(R3-02) USCS gravel: retained on the No. 4 sieve (>4.75 mm), not the >2 mm gravel", False) if uscs else (
            "gravel_fraction_uscs", "(R4) USCS gravel (>4.75 mm) assumed: " + FINES_ASSUMED_NOTE, False) if assumed else (
            "gravel_fraction", "(R3-02) gravel > 2 mm by the source's own class limits" if scheme in ("mm2", "mit") else None, False)
    if s is not None:
        out["sand_fraction"] = ("sand_fraction_uscs", "(R3-02) USCS sand: No. 200 to No. 4 sieve (0.075-4.75 mm)", False) if uscs else (
            "sand_fraction_uscs", "(R4) USCS sand (0.075-4.75 mm) assumed: " + FINES_ASSUMED_NOTE, False) if assumed else ("sand_fraction", None, False)
    z = lambda v: v or 0.0
    for col, other, var in ((si, cl, "silt_fraction"), (cl, si, "clay_fraction")):
        if col is None:
            continue
        if other is not None or fines is not None:
            out[var] = (var, None, False)                                   # silt and clay both given (a real split), or a FINES value beside it
            continue
        proof = []
        if var == "silt_fraction" and n200 is not None and n200 >= 0 and abs(n200 - col) <= 0.51:
            proof.append(f"equals the percent passing the No. 200 sieve ({n200:g})")
        if (g is not None or s is not None or col >= 100 - GRAIN_TOL) and abs(z(g) + z(s) + col - 100) <= GRAIN_TOL:
            proof.append(f"gravel + sand + this value = {z(g) + z(s) + col:g} % (no room for the other fine class)")
        if hole_note:
            proof.append("the borehole note says 'Clay and Silt were entered as one percentage'")
        name = var.split("_")[0].upper()
        other_name = "CLAY" if name == "SILT" else "SILT"
        if proof and uscs:
            out[var] = ("fines_fraction_uscs", f"(R3-01) {name} with {other_name} blank holds silt + clay (fines, < 0.075 mm): " + "; ".join(proof), False)
        elif proof and fines_assumed and scheme == "unknown":
            out[var] = ("fines_fraction_uscs", f"(R3-01) {name} with {other_name} blank holds silt + clay (" + "; ".join(proof) + "): fines, < 0.075 mm; "
                        + FINES_ASSUMED_NOTE, False)
        elif proof:
            out[var] = (var, f"(R3-01) {name} with {other_name} blank holds silt + clay (" + "; ".join(proof) + "), but the source's fines limit is not the "
                             "USCS 0.075 mm (2 mm / M.I.T. class limits or no sieve named): kept as given, read as silt + clay", True)
        else:
            out[var] = (var, f"(R3-01) {name} given with {other_name} blank and no proof either way: the value may include {other_name.lower()}", True)
    return out


OF_METHODS = {
    "visual": ("visual_cryostratigraphic_description", "Visual ice description by the field logger (NRC / ASTM D4083 codes; visible ice as % of volume)",
               "Ground Ice table: 'Gr Ice Des - coded classification based on Pihlainen and Johnston (1963)'; 'Per Ice (%) - Estimate of the percentage of visible ice by volume'"),
    "moisture": (None, "Gravimetric moisture content, % of dry weight (technique not named in the report)",
                 "Report definition: 'The gravimetric moisture content expressed as a percent of the dry weight.' Oven drying is not stated."),
    "grain": (None, "Grain-size assessment, % by weight (sieve numbers #4/#10/#40/#200 as printed; hydrometer not named)",
              "Report definitions: gravel > #4 sieve, sand #4-#200, silt #200-2 micron, clay < 2 micron (the size limits printed in mm differ between the "
              "reports and look like typing errors; kept as printed in the report text)."),
    "atterberg": ("atterberg_limits_test", "Atterberg limits (liquid limit, plastic limit; % dry weight)", "Report: 'Atterberg Limits'."),
    "salinity": (None, "Porewater salinity, ppt by weight (method not named; some values converted from conductivity)", None),
    "volumetric": (None, "Volumetric moisture content, % of soil volume (estimated from dry density where the comment says so)", None),
    "density": (None, "Soil density as printed in the report (natural, dry or frozen sample; method not named)", None),
}


def of_load_tables(cfg, raw_root):
    base = Path(raw_root) / cfg["dir"] / cfg["tdir"]
    T, missing = {}, []
    for role, fn in cfg["files"].items():
        p = base / fn
        if p.exists():
            T[role] = Table(p)
        else:
            missing.append(fn)
    return T, missing


def of_group(table, *bh_names):
    g = defaultdict(list)
    if table is None:
        return g
    for i, row in enumerate(table.rows, start=1):
        g[table.get(row, *bh_names)].append((i, row))
    return g


def of_sample_borehole(T, row, key=None):
    """ (source-complete review, 2026-10-27) the borehole a Sample-table row belongs to: as printed, except the OF 4924 rows OF4924_SAMPLE_BH names."""
    t = T["sample"]
    bh = t.get(row, "borehole")
    fix = OF4924_SAMPLE_BH.get(t.get(row, "id")) if key == "of4924" and t.has("id") else None
    return fix[1] if fix and fix[0] == bh else bh


def of_sample_plan(T, key=None):
    """ (source-complete review, 2026-10-27) (groups bh -> [(row no, row)], copies {row no: row no of the first identical row}). A Sample-table row that repeats
    another row of the same borehole in every column but ID (OF 4924 710B5 #1-5, 710B6 #3-4) is the same sample printed twice: it gets an
    occurrence on the first row's sample, and its RECORD_SEQ stays unique for the other tables."""
    t = T["sample"]
    groups, first, copies = defaultdict(list), {}, {}
    for i, row in enumerate(t.rows, start=1):
        bh = of_sample_borehole(T, row, key)
        sig = (bh,) + tuple(v.strip() for h, v in zip(t.header, row) if canon(h) not in ("id", "borehole"))
        if sig in first:
            copies[i] = first[sig]
        else:
            first[sig] = i
        groups[bh].append((i, row))
    return groups, copies


def of_samples_index(T, key=None):
    """(bh, seq) -> number of distinct Sample records; duplicates are ambiguous for the other tables."""
    t = T["sample"]
    _g, copies = of_sample_plan(T, key)
    cnt = Counter()
    for i, row in enumerate(t.rows, start=1):
        if i not in copies:
            cnt[(of_sample_borehole(T, row, key), t.get(row, "recordseq", "record"))] += 1
    return cnt


ZERO_IMPLAUSIBLE = {"water_content_gravimetric_dry", "water_content_gravimetric_wet", "water_content_volumetric", "ice_content_unspecified", "water_content_unspecified",
                    "liquid_limit", "plastic_limit", "wet_bulk_density", "dry_bulk_density", "frozen_bulk_density", "bulk_density_unspecified",
                    "specific_gravity"}


def of_flags(var, x, cfg, _unused=None):
    """(qc_flag, note, censor) for one numeric value. Nothing is corrected."""
    notes, censor = [], None
    if x is None:
        return "unchecked", None, None
    if x < 0 and var not in ("sample_temperature",):
        notes.append("negative value")
    if x == 0 and var in ZERO_IMPLAUSIBLE:
        notes.append("zero value; physically implausible for this quantity, may be a placeholder (the source states no convention)")
    if var in ("gravel_fraction", "sand_fraction", "silt_fraction", "clay_fraction", "organic_matter_content") and x > 100:
        notes.append("percentage above 100")
    if var == "water_content_gravimetric_dry":
        if cfg["cap999"] and x == 999:
            censor = ("gt", 998.0)
            notes.append("report: values in excess of 998% are given as 999%; loaded as '> 998'")
        elif cfg["cap999"] and x > 999:
            notes.append("above the 999% cap the report describes")
    if var == "specific_gravity" and (x > 3.5 or x < 1.5):
        notes.append(f"specific gravity {x} is outside the range of soil solids (about 2.4-2.9); possibly stored x10; value kept as given")
    if var in ("dry_bulk_density", "wet_bulk_density", "frozen_bulk_density") and x > 0:
        g = x / 1000.0 if x > 50 else x                       # kg m-3 -> g/cm3 for the plausibility test only
        if g > 2.7:
            notes.append("density exceeds the density of mineral grains (about 2.65 g/cm3)")
    return ("questionable" if notes else "unchecked"), ("; ".join(notes) + "; value kept as given" if notes else None), censor


NTS_LETTERS = {"A": (0, 3), "B": (0, 2), "C": (0, 1), "D": (0, 0), "E": (1, 0), "F": (1, 1), "G": (1, 2), "H": (1, 3),
               "I": (2, 3), "J": (2, 2), "K": (2, 1), "L": (2, 0), "M": (3, 0), "N": (3, 1), "O": (3, 2), "P": (3, 3)}    # letter -> (row from S, col from W)


def nts_sheet_box(map_no, letter):
    """(R5, batch 3/17, repository_272) (south, north, west, east) of an NTS 1:250 000 map area south of 68 N ('106' + 'I': 65-66 N, 128-130 W),
    or None (other series, other letters). Series s: 4 deg of latitude from 40 + 4 * (s % 10), 8 deg of longitude west from 48 + 8 * (s // 10);
    letters A-P run east to west, then west to east, from the south (1 x 2 deg each)."""
    s, l_ = str(map_no or "").strip(), str(letter or "").strip().upper()
    if not s.isdigit() or l_ not in NTS_LETTERS or not (4 <= int(s) % 10 <= 6) or int(s) // 10 < 1:
        return None
    lat0, lon_e = 40 + 4 * (int(s) % 10), -(48 + 8 * (int(s) // 10))
    r_, c_ = NTS_LETTERS[l_]
    west = lon_e - 8 + 2 * c_
    return (lat0 + r_, lat0 + r_ + 1, west, west + 2)


def nts_50k_box(box250, sheet):
    """(R5) the 1:50 000 sheet 1-16 inside a 1:250 000 area (15' x 30'): 1-4 run east to west along the south row, 5-8 west to east, 9-12 east to
    west, 13-16 west to east (96E/12 = 65.5-65.75 N, 128-127.5 W)."""
    s = str(sheet or "").strip()
    if box250 is None or not s.isdigit() or not 1 <= int(s) <= 16:
        return box250
    k = int(s) - 1
    row, pos = k // 4, k % 4
    col = 3 - pos if row % 2 == 0 else pos                                # from the west
    s_, _n, w_, _e = box250
    return (s_ + 0.25 * row, s_ + 0.25 * (row + 1), w_ + 0.5 * col, w_ + 0.5 * (col + 1))


def nts_check(lat, lon, map_no, letter, sheet=None):
    """(R5) km by which the converted UTM position lies outside its own NTS map area (0 inside), or None when the area is not computable."""
    bx = nts_50k_box(nts_sheet_box(map_no, letter), sheet)
    if bx is None:
        return None
    s_, n_, w_, e_ = bx
    la_c, lo_c = min(max(lat, s_), n_), min(max(lon, w_), e_)
    return haversine_m(lat, lon, la_c, lo_c) / 1000.0


def of_location(cfg, T, row, misc_row, pin_xy):
    """Dict with lat, lon, acc, unc, basis, coords, crs, note_bits; or (None, reason)."""
    g = lambda *n: T["location"].get(row, *n)
    zone, e, nn = g("zone"), g("easting"), g("northing")
    if not (zone.isdigit() and PLAIN.match(e) and PLAIN.match(nn)):
        return None, "zone, easting or northing missing or not numeric"
    res = utm_to_latlon(zone, e, nn, cfg["datum"])
    how = None
    if res is None:                                          # NAD27 without pyproj: the PIN layer holds NRCan's conversion
        if pin_xy is None:
            return None, "NAD27 coordinates cannot be converted (pyproj missing and no PIN position)"
        lat, lon = pin_xy
        how = "lat/lon taken from the PIN layer (NRCan conversion of the NAD27 UTM position); pyproj not installed"
    else:
        lat, lon, how = res
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, f"converted position {lat}, {lon} is not a valid coordinate"
    coords = f"zone {zone} E {e} N {nn}"
    crs = f"UTM zone {zone}N, {cfg['datum_text']}; converted to WGS84 lat/lon: {how}"
    note = []
    if cfg["key"] == "of4924":
        lp = (T["misc"].get(misc_row, "locprec") if misc_row is not None else "")
        label, radius = LOC_PREC.get(lp, ("no information recorded", None))
        if radius is not None:
            acc, unc, basis = "rounded_coordinates", radius, "stated_by_source"
            note.append(f"Loc Prec code {lp} = {label} (maximum distance between the real and the recorded UTM position, report 'Miscellaneous')")
        else:
            acc, unc, basis = "uncertainty_unknown", UNKNOWN_RADIUS_M, "class_default_convention"
            note.append(f"Loc Prec {'code ' + lp + ' = ' + label if lp else 'not recorded'}: no upper bound; radius {UNKNOWN_RADIUS_M:.0f} m is a "
                        "convention (PI to confirm) because the schema needs a number")
        # (R5, batch 3/17) self-check: the location table gives no latitude / longitude, only UTM and the NTS map area (MAP_NO, MAP_LETTER); a
        # converted position more than 1 km outside its own map area is flagged and its radius widened to reach the area (position kept)
        sh50 = g("mapno2") if g("mapno2") and not g("maplett2") else ""        # MAP_NO_2 = the 1:50 000 sheet (96E/12) when no second letter
        km = nts_check(lat, lon, g("mapno"), g("mapletter"), sh50)
        key = (g("borehole"), zone, e, nn)
        sheet_txt = f"{g('mapno')}{g('mapletter')}{'/' + sh50 if sh50 else ''}"
        if key in OF4924_ZONE_EDIT:
            z2 = OF4924_ZONE_EDIT[key]
            alt, approx = utm_to_latlon(z2, e, nn, cfg["datum"]), False
            if alt is None and cfg["datum"] != "NAD83":
                alt, approx = utm_to_latlon(z2, e, nn, "NAD83"), True
            note.append(f"UTM zone {zone} puts the borehole about 240 km from the holes of its own name series; zone {z2} puts it beside them: the "
                        f"zone is a typing error, position from zone {z2}" + (" (converted as NAD83: no NAD27 grid available, radius at least 300 m "
                        "for the datum shift)" if approx else "") + " (PI 2026-10-27)")
            if approx:
                unc, basis = max(unc, 300.0), "inferred_from_conflicting_sources"
            crs = f"UTM zone {z2}N (printed zone {zone}: typing error, see note), {cfg['datum_text']}; converted to WGS84 lat/lon: {alt[2]}"
            return {"lat": alt[0], "lon": alt[1], "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
                    "site_note": None, "nts_flag": note[-1]}, None
        if key in OF4924_UTM_EDIT and km:
            fld, val, *rad = OF4924_UTM_EDIT[key]
            rmin = rad[0] if rad else OF4924_EDIT_MIN_RADIUS_M
            e2, n2 = (val, nn) if fld == "easting" else (e, val)
            alt, approx = utm_to_latlon(zone, e2, n2, cfg["datum"]), False
            if alt is None and cfg["datum"] != "NAD83":
                alt, approx = utm_to_latlon(zone, e2, n2, "NAD83"), True
            if alt and nts_check(alt[0], alt[1], g("mapno"), g("mapletter"), sh50) == 0.0:
                note.append(f"NTS self-check: the UTM position lies {km:.1f} km outside its printed sheet {sheet_txt}, alone off the line of holes; the "
                            f"{fld} {fld == 'easting' and e or nn} is taken as a typing error for {val}, which puts the hole inside its sheet among "
                            f"other holes of the same survey line and name series; position from the edited UTM, radius at least {rmin / 1000:g} km "
                            f"(PI 2026-10-27)")
                lat, lon = alt[0], alt[1]
                unc, acc, basis = max(unc, rmin), "rounded_coordinates", "inferred_from_conflicting_sources"
                crs = (f"UTM zone {zone}N with {fld} {val} (printed {fld == 'easting' and e or nn}: typing error, see note), {cfg['datum_text']}; "
                       f"converted to WGS84 lat/lon: {alt[2]}")
                return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
                        "site_note": None, "nts_flag": note[-1]}, None
        if key in OF4924_SHEET_TYPO and km:
            in_sheet = next((s for s in range(1, 17) if nts_check(lat, lon, g("mapno"), g("mapletter"), str(s)) == 0.0), None)
            note.append(f"NTS self-check: the UTM position lies {km:.1f} km outside its printed sheet {sheet_txt}, in sheet {g('mapno')}{g('mapletter')}"
                        f"/{in_sheet}, among or on the line of holes there: the sheet number is taken as the typing error, position and stated "
                        f"radius kept (PI 2026-10-27)")
            return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
                    "site_note": None, "nts_flag": note[-1]}, None
        if key in OF4924_MAPNO_TYPO:
            was, now, mate = OF4924_MAPNO_TYPO[key]
            note.append(f"printed map area {was} is a typing error for {now}: the UTM position lies inside {now}, 0.5 km from {mate}, which prints "
                        f"{now}; position and stated radius kept (PI 2026-10-27)")
            return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
                    "site_note": None, "nts_flag": note[-1]}, None
        if key in OF4924_POS_OUT:
            why = OF4924_POS_OUT[key]
            note.append(f"position unresolved: {why}; no edit of the UTM is supported by both the sheet and the name series; out of scope "
                        f"(PI 2026-10-27)")
            return {"lat": lat, "lon": lon, "acc": acc, "unc": max(unc, round((km or 0.0) * 1000.0, 1)), "basis": "inferred_from_conflicting_sources",
                    "coords": coords, "crs": crs, "note": note, "site_note": None, "nts_flag": note[-1],
                    "scope_out": f"[scope:out:other: borehole position unresolved, {why} (PI 2026-10-27)]"}, None
        if km is not None and km > 50.0:
            # a whole UTM zone off (~250 km at 67 N): when the neighbouring zone puts the point inside its own 1:50 000 sheet, the zone is the typo
            for z2 in (str(int(zone) - 1), str(int(zone) + 1)):
                alt, approx = utm_to_latlon(z2, e, nn, cfg["datum"]), False
                if alt is None and cfg["datum"] != "NAD83":
                    alt, approx = utm_to_latlon(z2, e, nn, "NAD83"), True      # NAD27 without pyproj: the datum shift (~100 m) is far below the test
                if alt and nts_check(alt[0], alt[1], g("mapno"), g("mapletter"), sh50) == 0.0:
                    note.append(f"NTS self-check: UTM zone {zone} puts the borehole {km:.0f} km outside its own map area {g('mapno')}{g('mapletter')}"
                                f"{'/' + sh50 if sh50 else ''}; zone {z2} puts it inside: the zone is a typing error, position from zone {z2}"
                                + (" (converted as NAD83: no NAD27 grid available, radius at least 300 m for the datum shift)" if approx else "") + " (R5)")
                    lat, lon = alt[0], alt[1]
                    if approx:
                        unc, basis = max(unc, 300.0), "inferred_from_conflicting_sources"
                    crs = f"UTM zone {z2}N (printed zone {zone}: typing error, see note), {cfg['datum_text']}; converted to WGS84 lat/lon: {alt[2]}"
                    return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
                            "site_note": None, "nts_flag": note[-1]}, None
            # (decision of the authors, 2026-10-27) inside the printed 1:250 000 area but in another of its 1:50 000 sheets: the sheet number is the typing error
            # (1<->16, 4<->13 of the serpentine numbering; three neighbouring holes agree), the UTM position and its stated radius are kept
            in_sheet = next((s for s in range(1, 17) if nts_check(lat, lon, g("mapno"), g("mapletter"), str(s)) == 0.0), None) \
                if sh50 and nts_check(lat, lon, g("mapno"), g("mapletter")) == 0.0 else None
            if in_sheet:
                note.append(f"NTS self-check: the UTM position lies {km:.1f} km outside its printed 1:50 000 sheet {g('mapno')}{g('mapletter')}/{sh50} but "
                            f"inside its 1:250 000 area, in sheet {g('mapno')}{g('mapletter')}/{in_sheet}: the sheet number is taken as the typing "
                            f"error, position and stated radius kept (PI 2026-10-27)")
                return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
                        "site_note": None, "nts_flag": note[-1]}, None
        if km is not None and km > 1.0:
            bx_ = nts_50k_box(nts_sheet_box(g("mapno"), g("mapletter")), sh50)
            note.append(f"NTS self-check: the UTM position lies {km:.1f} km outside its own map area {g('mapno')}{g('mapletter')}{'/' + sh50 if sh50 else ''} "
                        f"({bx_[0]:g}-{bx_[1]:g} N, {-bx_[3]:g}-{-bx_[2]:g} W): radius widened to reach it (R5)")
            unc, basis = max(unc, round(km * 1000.0, 1)), "inferred_from_conflicting_sources"
            # (decision of the authors, 2026-10-27, TEMR10) more than 50 km outside its own 1:250 000 area with no zone typo to explain it: out until the position is resolved
            km250 = nts_check(lat, lon, g("mapno"), g("mapletter"))
            out = SCOPE_POS_TAG if km250 is not None and km250 > 50.0 else None
            return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note, "site_note": None,
                    "nts_flag": note[-1], "scope_out": out}, None
    elif cfg["key"] == "of6041":
        acc, unc, basis = "gps_survey", cfg["gps_unc_m"], "stated_by_source"
        note.append("report: locations determined with a GPS unit, horizontal accuracy less than 10 m")
        note.append(OF6041_DATUM_NOTE)
    else:
        acc, unc, basis = "precise_method_unstated", 10.0, "class_default_convention"
        note.append("UTM positions to 1 m, positioning method not stated; radius 10 m is the project's floor convention")
    return {"lat": lat, "lon": lon, "acc": acc, "unc": unc, "basis": basis, "coords": coords, "crs": crs, "note": note,
            "site_note": OF6041_DATUM_NOTE if cfg["key"] == "of6041" else None}, None


def of_elevation(cfg, T, row, misc_row):
    """(elevation m, uncertainty m, method text) from the Location row and the elevation-precision code."""
    el = fnum(T["location"].get(row, "elevation")) if T["location"].has("elevation") else None
    code = T["misc"].get(misc_row, "elevprec") if misc_row is not None and T.get("misc") else ""
    meth = T["location"].get(row, "elevmethod") if T["location"].has("elevmethod") else ""
    table = ELEV_PREC4924 if cfg["key"] == "of4924" else ELEV_PREC6041 if cfg["key"] == "of6041" else {}
    ptxt, unc = table.get(code, (None, None))
    placeholder = el == 0 and code == "0"                       # all 316 zero elevations of OF 4924 have Elev Prec 0 = not recorded
    if placeholder:
        el = None
    text = "; ".join(x for x in (f"Location 'Elev Method': {meth}" if meth else "",
                                 f"Elev Prec code {code} = {ptxt}" if ptxt else "") if x)
    if unc is not None and cfg["key"] in ("of4924", "of6041") and ptxt and "contour" in ptxt:
        text += "; uncertainty = half the contour interval (adapter rule)"
    return el, unc, text or None, placeholder


def of_borehole_rows(cfg, T, ix, bh, i, row, C, pin_xy):
    """site + sampling_feature + occurrence for one Location row; returns (site, sf, sf_dict) or None."""
    misc_rows = ix["misc"].get(bh, [])
    misc_row = misc_rows[0][1] if misc_rows else None
    who_rows = ix["who"].get(bh, [])
    who_row = who_rows[0][1] if who_rows else None
    loc, why = of_location(cfg, T, row, misc_row, pin_xy)
    if loc is None:
        C.skip("location row", 1, f"{why} (borehole {bh})")
        return None
    fid, sid = ids.stable("sf", cfg["comp"], bh), ids.stable("site", cfg["comp"], bh)
    el, el_unc, el_txt, el_placeholder = of_elevation(cfg, T, row, misc_row)
    if el_placeholder:
        C.counts["elevation_0_with_elev_prec_0_not_loaded_as_0_m"] += 1
    depth = fnum(T["location"].get(row, "boreholedepth"))
    date = iso_date(T["who"].get(who_row, "enddate"), pivot=40) if who_row is not None and T.get("who") else None
    # (R3, seasonal-frost decision of the authors 2026-10-23) OF 4924 report: 'For several sites, only the month and year were given and in these cases the
    # first of the month is given for the day value' (12,157 of the 13,056 END_DATE values are day 01): a day 01 is kept at month precision.
    # Two-digit years: pivot 40 gives 1968-1991, the survey years of the three databases (MV, New90, New2k).
    month_only = bool(date and cfg["key"] == "of4924" and date.endswith("-01"))
    if month_only:
        date = date[:7]
    if date:
        C.counts["boreholes_dated_from_who_end_date" + ("_month_precision" if month_only else "_day_precision")] += 1
    note = [f"{cfg['comp'].replace('gsc_', 'GSC ').upper()} borehole"] + loc["note"]
    if el_placeholder:
        note.append("ELEVATION is 0 and Elev Prec is 0 (not recorded): the 0 is a placeholder, surface_elevation_m left empty (the value stays in the occurrence)")
    if date:
        note.append("date_start = date_end = 'End Date' of the Who table: the date the geological expertise was performed or drilling was completed "
                    "(the only date given; a start date is not recorded)"
                    + ("; day '01' read as month precision: the report gives the first of the month where only month and year were known" if month_only else ""))
    extra = {"Location": T["location"].verbatim(row)}
    for role, rows in (("Who", who_rows), ("Miscellaneous", misc_rows), ("Metatable", ix["meta"].get(bh, [])),
                       ("Site Description", ix["site"].get(bh, []))):
        if rows:
            tname = {"Who": "who", "Miscellaneous": "misc", "Metatable": "meta", "Site Description": "site"}[role]
            extra[role] = T[tname].verbatim(rows[0][1], skip=("borehole",))
    if ix["comments"].get(bh):
        extra["comments"] = [T["comments"].verbatim(r, skip=("borehole",)) for _, r in ix["comments"][bh]]
    method = None
    if misc_row is not None and T["misc"].has("method"):
        method = T["misc"].get(misc_row, "method") or None
    sf = {"sf_id": fid, "site_id": sid, "sf_type_code": "borehole", "label_as_given": bh, "lat": loc["lat"], "lon": loc["lon"],
          "location_accuracy_code": loc["acc"], "location_uncertainty_m": loc["unc"], "uncertainty_basis": loc["basis"],
          "coords_as_given": loc["coords"], "surface_elevation_m": el, "surface_elevation_uncert_m": el_unc if el is not None else None,
          "elevation_datum": "mean sea level (as stated: 'Elevation above mean sea level')" if el is not None else None,
          "elevation_method": el_txt if el is not None else None,
          "depth_zero_ref": "top of the borehole (report: depths are measured from the top of the borehole)",
          "total_length_m": depth, "date_start": date, "date_end": date, "device_as_given": method, "note": "; ".join(note)[:1900]}
    local = T["location"].get(row, "localname") if T["location"].has("localname") else ""
    return {"site": {"site_id": sid, "name": bh, "alt_names": local or None, "country_code": "CA",
                     "region": None, "lat": loc["lat"], "lon": loc["lon"], "location_accuracy_code": loc["acc"],
                     "location_uncertainty_m": loc["unc"], "uncertainty_basis": loc["basis"], "coords_as_given": loc["coords"],
                     "crs_as_given": loc["crs"], "known_only_from_literature": 0, "note": loc.get("site_note")},
            "sf": sf, "extra": extra, "fid": fid, "sid": sid, "depth": depth, "loc": loc}


def load_of(rn, key):
    cfg = dict(OF[key], key=key)
    comp = cfg["comp"]
    C = rn.ctx(comp)
    T, missing = of_load_tables(cfg, RAW)
    if "location" not in T or "sample" not in T:
        raise FileNotFoundError(f"{comp}: Location/Sample tables not found under {RAW / cfg['dir'] / cfg['tdir']}")
    for n in missing:
        C.notes.append(f"table file not found, skipped: {n}")
    C.notes += [
        "values, units and labels verbatim; the gravimetric moisture content is loaded as water_content_gravimetric_dry because the report "
        "defines it as 'a percent of the dry weight'",
        "ground-ice records become intervals (interval_kind ice_description) with the NRC / ASTM D4083 description verbatim in "
        "ice_description_as_given and the crosswalked cryostructure code where the crosswalk gives one; visible ice % and excess "
        "moisture are measurements of that interval; the sample with the same RECORD_SEQ is linked to the interval",
        "lithology (Soil table) becomes lithological_unit intervals; 'Bottom' rows are end-of-hole markers, not units",
        f"coordinates: {cfg['datum_text']}"]
    for role, t in T.items():
        if t.malformed:
            C.flags[f"{t.name}: rows with MORE fields than the header (columns may be misaligned)"] += t.malformed
        if t.short:
            C.counts[f"{t.name}: rows with trailing empty fields dropped (padded, values unaffected)"] += t.short
        C.read[f"{t.name}_rows"] = len(t.rows)
    src = add_source(rn, comp, cfg["src_id"], cfg["doi"], cfg["citation"], cfg["year"], "OGL-Canada-2.0", OGL_NOTE,
                     T["location"].path, cfg["note"], handle=cfg["handle"], shape_note=f"({comp})")
    if not src:
        C.notes.append("source bundle rejected: not loaded")
        return
    C.extra["source_id"] = src
    ix = {r: of_group(T.get(r), "borehole") for r in ("sample", "ground_ice", "geot", "soil", "strength", "who", "misc", "meta",
                                                       "comments", "site")}
    ix["sample"], ix["sample_copies"] = of_sample_plan(T, key)              # (source-complete review, 2026-10-27) 167-3! rows, repeated rows
    seq_cnt = of_samples_index(T, key)
    C.counts["sample_rows_identical_to_an_earlier_row_occurrence_only"] = len(ix["sample_copies"])
    pin_xy = rn.pin_xy.get(cfg["pin_tag"], {}) if hasattr(rn, "pin_xy") else {}
    nrc = rn.nrc
    boreholes = [(i, row) for i, row in enumerate(T["location"].rows, start=1)]
    if LIMIT:
        boreholes = boreholes[:LIMIT]
    C.read["boreholes_processed"] = len(boreholes)
    seen_bh = set()
    for c0 in range(0, len(boreholes), CHUNK):
        part = boreholes[c0:c0 + CHUNK]
        b = Bundle(f"{comp}_{c0 // CHUNK + 1:03d}", f"{comp} boreholes {c0 + 1}-{c0 + len(part)}", "gsc_open_file_borehole_tables",
                   ["built by hpc/canada_adapter.py", f"ASCII tables of {comp.replace('gsc_of', 'GSC Open File ')}",
                    "gravimetric moisture is a percent of the DRY weight (report definition)",
                    "values as given; suspected source errors are flagged, never corrected"])
        mids = {k: add_method(b, src, k, v[1], code=v[0], description=v[2]) for k, v in OF_METHODS.items()}
        for i, row in part:
            bh = T["location"].get(row, "borehole")
            if not bh:
                C.skip("location row", 1, "empty borehole id")
                continue
            if bh in seen_bh:
                C.skip("location row", 1, f"duplicate borehole id {bh}")
                continue
            seen_bh.add(bh)
            br = of_borehole_rows(cfg, T, ix, bh, i, row, C, pin_xy.get(bh))
            if br is None:
                continue
            of_borehole_content(rn, b, C, cfg, T, ix, seq_cnt, nrc, src, mids, bh, i, row, br)
        rn.load(comp, f"{comp}_{c0 // CHUNK + 1:03d}", b)


def of_sieve_values(b, C, src, mids, table, r, s, locrow, occ, grain, comp=None, rowno=None):
    """(source-complete review, 2026-10-27, repository_001) OF 4924 Basic Geotechnical sieve columns of one row: NO_4 / NO_10 / NO_40 / NO_200 (percent passing the
    #4 / #10 / #40 / #200 sieve, report p. 6-7) become a sieve_passing_curve series on the sample (as the PANGAEA '<x um' columns: x = grain
    diameter in um, y = grain_size_class_fraction in %, cumulative) when the row has at least one of NO_4 / NO_10 / NO_40; NO_200 is also the
    USCS fines (< 0.075 mm) and is loaded as fines_fraction_uscs where the row gives no other fines value (no SILT / CLAY read as fines, and
    not SILT and CLAY both). Returns (n points, fines loaded)."""
    cells = [(cn, table.header_of(cn), table.get(r, cn)) for cn, _x in OF_SIEVES if table.has(cn) and table.get(r, cn)]
    pts = sieve_points(cells)
    fines = False
    p200 = next((p for p in pts if p[0] == 75.0), None)
    other_fines = any(v[0] == "fines_fraction_uscs" for v in grain.values()) or ("silt_fraction" in grain and "clay_fraction" in grain)
    if p200 and not other_fines:
        x, y, raw, hdr = p200
        m = add_measurement(b, src, subj=("sample_id", s["sid"]), var="fines_fraction_uscs",
                            given=f"{hdr} (report: 'percent passing through the #200 size sieve', 0.075 mm)", raw=raw, unit="%",
                            locator=f'{table.name}: column "{hdr}"', loc=locrow, occ=occ, method=mids["grain"],
                            flag="questionable" if y > 100 else "unchecked",
                            note="(SC 2026-10-27) percent passing the No. 200 sieve (0.075 mm) is the USCS fines fraction (silt + clay); the row gives no "
                                 "other fines value" + ("; percentage above 100, value kept as given" if y > 100 else ""))
        if m:
            fines = True
            C.counts["measurements_fines_fraction_uscs_from_no_200"] += 1
    if not any(p[0] > 75.0 for p in pts):
        C.counts["sieve_rows_with_no_200_only_no_series"] += 1 if pts else 0
        return 0, fines
    ser = ids.stable("ser", s["sid"], src, locrow, "sieve_passing")
    if not b.add("series", {"series_id": ser, "sample_id": s["sid"], "series_kind": "sieve_passing_curve", "x_variable": "grain_diameter",
                            "x_unit": "um", "y_variable": "grain_size_class_fraction", "y_unit": "%", "is_cumulative": 1, "basis": "mass",
                            "method_id": mids["grain"], "source_id": src,
                            "source_locator": f"{locrow}; columns " + ", ".join(p[3] for p in pts) + " (percent passing)",
                            "note": "sieve passing curve (percent of the sample by weight passing the No. 4 = 4.75 mm, No. 10 = 2.0 mm, No. 40 = 0.425 mm "
                                    "and No. 200 = 0.075 mm sieves; report p. 6-7); x = sieve opening in um (SC 2026-10-27)"
                                    + ("; a point above 100 %, kept as given" if any(p[1] > 100 for p in pts) else "")}):
        return 0, fines
    for k, (x, y, raw, hdr) in enumerate(pts, 1):
        b.add("series_point", {"series_id": ser, "seq": k, "x": x, "x_low": None, "x_high": None, "y": y, "y_as_given": f"{raw} ({hdr})"})
    C.counts["sieve_passing_series"] += 1
    C.counts["sieve_passing_points"] += len(pts)
    return len(pts), fines


def of_thaw_strains(b, C, src, tSo, r, i2, iid, desc, mat, smp, tS, sample_rows, fid, bh, br):
    """(source-complete review, 2026-10-27, repository_001) 'thaw settlement test on sample 3 at 2.0 to 2.2 m, thaw strain = 13.9 %' in a Soil-table description:
    thaw_strain of the tested piece. The test depth lies inside the Sample record whose SAMPLE_NO is the number named (sample 3 = 1.8-2.3 m),
    so the tested piece is a subsample of it (own depth, parent_sample_id); a Sample record with exactly the test depth takes the value itself;
    else the piece is a sample of its own at the stated depth."""
    for t in parse_thaw_strains(desc):
        exact = [x for x in sample_rows if fnum(tS.get(x[1], "top")) == t["top"] and fnum(tS.get(x[1], "bottom")) == t["bot"]]
        par = [x for x in sample_rows if tS.get(x[1], "sampleno").strip().lower() == t["no"].lower()
               and (fnum(tS.get(x[1], "top")) or 0) - 1e-6 <= t["top"] and t["bot"] <= (fnum(tS.get(x[1], "bottom")) or -1) + 1e-6]
        loc = f"{tSo.name}: row {'ID=' + tSo.get(r, 'id') if tSo.has('id') else 'BOREHOLE=' + bh} #{i2}"
        target, how = None, None
        if len(exact) == 1 and len(smp.get(tS.get(exact[0][1], "recordseq", "record"), [])) == 1:
            target = smp[tS.get(exact[0][1], "recordseq", "record")][0]["sid"]
            how = "the Sample record with exactly the test depth"
        if target is None:
            parent = smp.get(tS.get(par[0][1], "recordseq", "record"), [None])[0] if len(par) == 1 else None
            parent = parent if parent and len(smp.get(tS.get(par[0][1], "recordseq", "record"), [])) == 1 else None
            target = ids.stable("smp", fid, "thaw", tSo.get(r, "id") or str(i2), t["no"], t["top"], t["bot"])
            pnote = parent["row"]["note"] if parent else ""
            tags = " ".join(re.findall(r"\[scope:out:[^\]]*\]", pnote))
            row = {"sample_id": target, "label": f"{bh} sample {t['no']} {t['top']:g}-{t['bot']:g} m (thaw settlement test)", "sf_id": fid,
                   "parent_sample_id": parent["sid"] if parent else None, "sample_kind": "subsample" if parent else "field_sample",
                   "material_type_code": (parent["row"]["material_type_code"] if parent else mat), "material_as_given": None,
                   "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                   "note": (f"piece of sample {t['no']} tested for thaw settlement at {t['top']:g}-{t['bot']:g} m (Soil-table description: "
                            f"'{t['printed']}'); " + ("subsample of the Sample record with this SAMPLE_NO, whose depth contains the test depth"
                                                       if parent else "no Sample record with this SAMPLE_NO contains the test depth")
                            + " (SC 2026-10-27)" + (f"; {tags}" if tags else "")
                            + (f"; {br['loc']['scope_out']}" if br["loc"].get("scope_out") and not tags else ""))}
            if parent and parent["row"].get("frozen_state"):
                row["frozen_state"], row["frozen_state_as_given"] = parent["row"]["frozen_state"], parent["row"].get("frozen_state_as_given")
            b.add("sample", row)
            occ = add_occurrence(b, src, "sample", target, loc, label=f"sample {t['no']}", extra={"DESCRIPT": desc})
            add_depth(b, src, sample_id=target, top=t["top"], bottom=t["bot"], occ=occ, note="depth of the thaw settlement test as printed in the description")
            how = "a subsample of sample " + t["no"] if parent else "a sample of its own"
            C.counts["thaw_strain_test_pieces_as_" + ("subsamples" if parent else "own_samples")] += 1
        neg = t["value"] < 0
        m = add_measurement(b, src, subj=("sample_id", target), var="thaw_strain", given=f"thaw strain in the Soil-table description: '{t['printed']}'",
                            raw=t["raw"], unit="%", locator=f'{tSo.name}: column "{tSo.header_of("descript")}"', loc=loc, occ=None,
                            flag="questionable" if neg or not t["printed"].rstrip().endswith("%") else "unchecked",
                            note="; ".join(x for x in (
                                f"(SC 2026-10-27) read from the free text; value on {how}",
                                "negative thaw strain (the sample swelled on thawing): kept as given" if neg else None,
                                "no % sign printed; unit taken from the other 77 descriptions" if not t["printed"].rstrip().endswith("%") else None) if x))
        if m:
            C.counts["measurements_thaw_strain"] += 1


def of_borehole_content(rn, b, C, cfg, T, ix, seq_cnt, nrc, src, mids, bh, i, row, br):
    comp, fid = cfg["comp"], br["fid"]
    rn.sf_xy[fid] = (br["loc"]["lat"], br["loc"]["lon"])
    b.add("site", br["site"])
    b.add("sampling_feature", br["sf"])
    locrow = f"{T['location'].name}: row BOREHOLE={bh} #{i}"
    add_occurrence(b, src, "sampling_feature", fid, locrow, label=bh, lat=None, lon=None,
                   date=T["who"].get(ix["who"][bh][0][1], "enddate") if ix["who"].get(bh) and T.get("who") else None, extra=br["extra"])
    C.counts["boreholes"] += 1
    if br["loc"].get("nts_flag"):                                       # (R5) UTM position outside its own NTS map area
        b.qc("sampling_feature", fid, "location_outside_own_map_area", br["loc"]["nts_flag"])
        C.flags["location_outside_own_nts_map_area_radius_widened"] += 1
    if br["loc"]["acc"] == "uncertainty_unknown":
        C.counts["boreholes_location_uncertainty_unknown"] += 1
        b.qc("sampling_feature", fid, "adapter_location_uncertainty_unknown",
             f"no usable location precision for borehole {bh}: radius {UNKNOWN_RADIUS_M:.0f} m is a convention (schema needs a number)")
    C.counts[f"location_accuracy_{br['loc']['acc']}"] += 1
    tS, tI, tG, tSo, tSt = T["sample"], T.get("ground_ice"), T.get("geot"), T.get("soil"), T.get("strength")
    orig_db = T["location"].get(row, "originaldb") if T["location"].has("originaldb") else ""      # OF 4924: MV, New90, New2k
    soil_rows = ix["soil"].get(bh, []) if tSo is not None else []
    soil_text = " ".join(tSo.get(r, "descript") + " " + tSo.get(r, "comments") for _, r in soil_rows) if soil_rows else ""
    hole_fines_note = bool(FINES_NOTE_RE.search(soil_text))                  # (R3-01) 88 OF 4924 New90 holes
    hole_mit = bool(MIT_NOTE_RE.search(soil_text))                          # (R3-02) 202 OF 4924 New90 holes: M.I.T. classes, gravel > 2 mm
    rock_units = []                                                          # (top, bottom, label) of Soil units logged as bedrock
    units, units_raw = [], []
    for k, (_i, r) in enumerate(soil_rows):
        if tSo.get(r, "usc").lower() == "bottom":
            continue
        t0, b0 = fnum(tSo.get(r, "top")), fnum(tSo.get(r, "bottom"))
        if b0 is None and t0 is not None:
            b0 = next((fnum(tSo.get(r2, "top")) for _, r2 in soil_rows[k + 1:k + 2]), None)
        units_raw.append({"top": t0, "bot": b0, "usc": tSo.get(r, "usc"), "stype": tSo.get(r, "soiltype"), "desc": tSo.get(r, "descript")})
        if t0 is not None and b0 is not None and t0 <= b0:
            units.append((t0, b0, usc_material(tSo.get(r, "usc") or tSo.get(r, "soiltype"))[0],
                          f"{tSo.get(r, 'soiltype') or ''} {tSo.get(r, 'descript') or ''} (USC {tSo.get(r, 'usc') or 'blank'})".strip(),
                          of_fill_extra(tSo.get(r, "usc"), tSo.get(r, "soiltype"), tSo.get(r, "descript"))))
    # (source-complete review, 2026-10-27, repository_001) holes drilled through lake or channel ice: the logged water column, and (decision F) the EBA 1975 holes, whose
    # sediment below the water is kept only where its ground-ice record says frozen
    water_cols = of_water_columns(units_raw) if cfg["key"] == "of4924" else []
    who_l = ix["who"].get(bh) or (ix["who"].get(bh[:-1]) if bh.endswith("A") and not ix["who"].get(bh) else None)
    eba75 = bool(water_cols) and T.get("who") is not None and bool(who_l) and \
        of_eba1975((T["who"].get(who_l[0][1], "contractor"), T["who"].get(who_l[0][1], "enddate")))
    # (decision of the authors, 2026-10-28) decision F extended to every contractor (Northern Engineering 1974, Templeton, Acres ...): a hole whose log starts in a
    # lake or channel (water column, with its ice cover, from the surface) keeps only the sediment below it that is logged frozen
    sub_water = eba75 or any(c[0] <= 0.15 for c in water_cols)
    if water_cols:
        C.counts["holes_with_a_logged_water_column"] += 1
        C.counts["holes_with_a_logged_water_column_eba_1975"] += 1 if eba75 else 0
        C.counts["holes_drilled_through_lake_or_channel_water"] += 1 if sub_water else 0
    ice_by_seq = {}
    if tI is not None:
        for _i, r in ix["ground_ice"].get(bh, []):
            ice_by_seq.setdefault(tI.get(r, "recordseq", "record"), (tI.get(r, "gricedes"), tI.get(r, "perice")))

    def seq_has_values(seq):
        """ (source-complete review, 2026-10-27) True when a Basic Geotechnical, Strength or Ground Ice record of this RECORD_SEQ carries a value."""
        for tb, nm, cols in ((tG, "geot", [c for v in GEOT_VARS for c in v[0]] + [c for c, _x in OF_SIEVES]),
                             (tSt, "strength", [c for v in STRENGTH_VARS for c in v[0]])):
            for _i, r in (ix[nm].get(bh, []) if tb is not None else []):
                if tb.get(r, "recordseq", "record") == seq and any(tb.get(r, c) for c in cols if tb.has(c)):
                    return True
        g_, p_ = ice_by_seq.get(seq, ("", ""))
        return bool(p_.strip()) if tI is not None else False

    def ice_state(seq):
        """(decision A) (frozen_state, as given) from the Ground Ice record of a RECORD_SEQ: the NRC code, or a visible-ice estimate above 0."""
        gr, per = ice_by_seq.get(seq, ("", ""))
        nr = nrc.lookup(gr) if gr else None
        if nr and nr["frozen_state"] in ("frozen", "unfrozen", "partially_frozen"):
            return nr["frozen_state"], f"Ground Ice 'Gr Ice Des' = '{gr}'"
        x = fnum(per)
        if x is not None and 0 < x <= 100:
            return "frozen", f"Ground Ice 'Per Ice' = {per} % visible ice"
        return None, None

    def unit_material(top, bot):
        """(R3 batch 4, repository_302) material of the Soil unit(s) containing a sample depth, when all of them agree; else None."""
        if top is None:
            return None
        b1 = bot if bot is not None else top
        inside = [u for u in units if u[0] - 1e-6 <= top and b1 <= u[1] + 1e-6]
        mats = {u[2] for u in inside}
        return (mats.pop(), inside) if len(mats) == 1 else None
    # ---- samples ----
    smp = {}                                                     # (seq) -> dict(sid, top, bottom, ok, pos_ok, interval) or None if ambiguous
    wbase = max((c[1] for c in water_cols), default=None)
    for i2, r in ix["sample"].get(bh, []):
        seq = tS.get(r, "recordseq", "record")
        top, bot = fnum(tS.get(r, "top")), fnum(tS.get(r, "bottom"))
        loc = f"{tS.name}: row {'ID=' + tS.get(r, 'id') if tS.has('id') else 'RECORD_SEQ=' + seq} #{i2}"
        if i2 in ix.get("sample_copies", {}):
            # (source-complete review, 2026-10-27, repository_001) the row repeats an earlier row of this borehole in every column but ID: same sample, own occurrence
            sid0 = ids.stable("smp", fid, "rec", seq)
            add_occurrence(b, src, "sample", sid0, loc, label=tS.get(r, "sampleno") or None, extra=tS.verbatim(r, skip=("borehole",)),
                           note="this Sample-table row repeats an earlier row of the borehole in every column but ID: the same sample (SC 2026-10-27)")
            continue
        usc = tS.get(r, "usc")
        mat, rule = usc_material(usc)
        if not usc.strip():
            um = unit_material(top, bot)
            if um and um[0] == "MAT_ROCK":                                    # a point record inside a bedrock unit is bedrock, not sediment
                mat = "MAT_ROCK"
                rule = ("no USC on the sample record; its depth lies inside the Soil-table unit " + "; ".join(
                    f"{u[0]:g}-{u[1]:g} m {u[3]}" for u in um[1]) + ", logged as bedrock (R3 batch 4, repository_302)")
                C.counts["samples_without_usc_material_from_bedrock_unit"] += 1
        C.counts[f"material_{mat}"] += 1
        # (decision of the authors, 2026-10-27) a sample of man-made fill: its own USC field says FILL, or its depth lies inside a Soil unit that names fill
        # (source-complete review, 2026-10-27) also garbage ('GARB', 'Garbate') and wood chips ('Woodchips', 'Woodschips') as a whole field
        fill_why = None
        b1_ = (bot if bot is not None and bot >= top else top) if top is not None else None
        if man_made_fill(usc):
            fill_why = f"the sample record's USC field is {usc!r}"
        elif of_fill_extra(usc):
            fill_why = f"the sample record's USC field is {usc!r} (garbage / wood chips, SC 2026-10-27)"
        elif top is not None:
            fu = [u for u in units if u[0] - 1e-6 <= top and b1_ <= u[1] + 1e-6 and (man_made_fill(u[3]) or u[4])]
            if fu:
                fill_why = "its depth lies inside the Soil-table unit " + "; ".join(f"{u[0]:g}-{u[1]:g} m {u[3]}" for u in fu)
        if fill_why:
            C.counts["samples_in_man_made_fill_tagged_out_of_scope"] += 1
        # (source-complete review, 2026-10-27) inside the logged water column (ice cover + water) of a hole drilled through a lake or channel: no ground
        scope_bits = []
        wc = [c for c in water_cols if top is not None and c[0] - 1e-6 <= top and b1_ <= c[1] + 1e-6]
        st_ice = ice_state(seq)
        if wc and not seq_has_values(seq):
            scope_bits.append(f"its depth lies inside the logged water column ({wc[0][2]}) {SCOPE_WATER_TAG}")
            C.counts["samples_inside_a_logged_water_column_tagged_out_of_scope"] += 1
        elif wc:                                                       # measured values on a sample logged in water: flagged, not dropped
            scope_bits.append(f"its depth lies inside the logged water column ({wc[0][2]}), but the sample carries measured values: kept, "
                              "flagged (SC 2026-10-27)")
            b.qc("sample", ids.stable("smp", fid, "rec", seq), "sample_inside_logged_water_column",
                 f"sample {bh} #{seq} ({tS.get(r, 'top')}-{tS.get(r, 'bottom')} m) lies inside the logged water column ({wc[0][2]}) but carries "
                 "measured values: depth or water log in doubt; kept")
            C.flags["samples_with_values_inside_a_logged_water_column_kept"] += 1
        elif sub_water and top is not None and b1_ > wbase + 1e-6:
            # (decision F 2026-10-27, extended to all contractors 2026-10-28) hole through lake or channel water: the frozen part below the water
            # stays, the rest is out
            if st_ice[0] in ("frozen", "partially_frozen"):
                scope_bits.append(f"below the water column (base {wbase:g} m) of a hole drilled through lake or channel water, logged "
                                  f"{st_ice[0]} ({st_ice[1]}): kept (PI F 2026-10-27/28)")
                C.counts["samples_below_water_eba1975_frozen_kept"] += 1
            else:
                why = f"logged {st_ice[0]} ({st_ice[1]})" if st_ice[0] else "no frozen state logged"
                scope_bits.append(f"below the water column (base {wbase:g} m) of a hole drilled through lake or channel water, {why} "
                                  f"{SCOPE_SUBWATER_TAG}")
                C.counts["samples_below_water_eba1975_not_frozen_tagged_out_of_scope"] += 1
        dup = seq_cnt[(bh, seq)] > 1
        sid = ids.stable("smp", fid, "rec", seq, "dup", i2) if dup else ids.stable("smp", fid, "rec", seq)
        code = ""
        if cfg["key"] == "of4924":
            code, ctext = tS.get(r, "type"), tS.get(r, "comments")
            meaning = OF4924_TYPE.get(code)
            if code:
                dev_given = f"TYPE {code}: {meaning}" if meaning else f"TYPE {code}"
            else:
                dev_given = ctext if ctext.lower() in DEV_TEXTS else None
            dev_code = "crrel_core" if code.lower() == "crre" else "grab_engineering" if code == "5" else None
        else:
            meth = tS.get(r, "method")
            dev_given = f"METHOD {meth}" if meth else None
            dev_code = {"grab": "grab_engineering", "core": "crrel_core"}.get(meth.lower()) if meth else None
            if meth:
                dev_given = {"grab": "Grab (disturbed)", "core": "Core (CRREL core, undisturbed)"}.get(meth.lower(), meth)
        moved = OF4924_SAMPLE_BH.get(tS.get(r, "id")) if cfg["key"] == "of4924" and tS.has("id") else None
        sample = {"sample_id": sid, "label": f"{bh} #{seq}", "sf_id": fid, "sample_kind": "core_section" if dev_code == "crrel_core" else "field_sample",
                  "material_type_code": mat, "material_as_given": usc or None, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                  "collection_device_code": dev_code, "collection_device_as_given": dev_given,
                  "note": f"material: {rule} (adapter rule; no organic-carbon threshold applied)"
                          + (f"; man-made fill: {fill_why} {SCOPE_FILL_TAG}" if fill_why else "")
                          + "".join(f"; {x}" for x in scope_bits)
                          + (f"; {br['loc']['scope_out']}" if br["loc"].get("scope_out") else "")
                          + (f"; the Sample table prints BOREHOLE '{moved[0]}' on this row, but RECORD_SEQ {seq} with this depth belongs to '{moved[1]}' "
                             f"(its Basic Geotechnical and Ground Ice records; '{moved[0]}' has its own RECORD_SEQ {seq}) (SC 2026-10-27)"
                             if moved and moved[1] == bh else "")
                          + ("; RECORD_SEQ not unique in the Sample table: other tables' records of this key are not attached" if dup else "")
                          + ("; TYPE 0 = 'No sample taken' in the report's code table, but 19,223 of the 20,362 TYPE 0 records of OF 4924 carry a moisture content: "
                             "the code is kept verbatim in collection_device_as_given and not taken as evidence that no sample exists"
                             if code == "0" else "")}
        if not dup and st_ice[0] and set_frozen(sample, st_ice[0], st_ice[1]):          # (decision A) from the hole's Ground Ice log of this RECORD_SEQ
            C.counts[f"samples_frozen_state_{st_ice[0]}"] += 1
        b.add("sample", sample)
        occ = add_occurrence(b, src, "sample", sid, loc, label=tS.get(r, "sampleno") or None,
                             extra=tS.verbatim(r, skip=("borehole",)))
        C.counts["samples"] += 1
        pos_ok = False
        if top is not None or bot is not None:
            if add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
                C.counts["sample_positions"] += 1
                pos_ok = True
            elif top is not None and bot == 0 and top > 0:
                # (source-complete review, 2026-10-27, repository_001) TOP > BOTTOM with BOTTOM 0 (H81-S40B #27 6.65/0): the 0 is a blank, TOP is a point depth
                add_depth(b, src, sample_id=sid, value=top, occ=occ, note=f"TOP {tS.get(r, 'top')} with BOTTOM 0 (as given): BOTTOM read as not "
                          "recorded, TOP kept as a point depth (SC 2026-10-27)")
                bot, pos_ok = None, True
                C.counts["sample_positions"] += 1
                C.counts["sample_top_with_bottom_0_kept_as_point_depth"] += 1
            else:
                b.qc("sample", sid, "position_order", f"sample depth TOP {tS.get(r, 'top')} > BOTTOM {tS.get(r, 'bottom')} (m, as given): "
                     "no position row loaded; both values are in the occurrence extra_as_given")
                C.flags["sample_top_gt_bottom"] += 1
        else:
            C.counts["samples_without_depth"] += 1
        if top is not None and bot is None:
            C.counts["samples_with_top_only"] += 1
        if code == "0":
            C.flags["sample_type_0_code_no_sample_taken_but_see_note"] += 1
        smp.setdefault(seq, []).append({"sid": sid, "top": top, "bottom": bot, "pos_ok": pos_ok, "dup": dup, "interval": None, "row": sample})

    def sample_for(seq, what, rowno):
        lst = smp.get(seq)
        if not lst and cfg["key"] == "of4924" and what in ("geotechnical record", "strength record"):
            # (source-complete review, 2026-10-27, repository_001) a Basic Geotechnical / Strength record whose RECORD_SEQ has no Sample row (231 #3, 395B14 #1): the
            # sample exists (it was tested) but its depth is not recorded; it is loaded without a depth rather than dropped
            sid = ids.stable("smp", fid, "rec", seq)
            row = {"sample_id": sid, "label": f"{bh} #{seq}", "sf_id": fid, "sample_kind": "field_sample", "material_type_code": "MAT_SED",
                   "material_as_given": None, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                   "note": f"material: default: mineral soil material (no Sample record) (adapter rule); no Sample-table record with RECORD_SEQ {seq}: "
                           f"the sample is known from its {what.split()[0]} record only, no depth (SC 2026-10-27)"
                           + (f"; {br['loc']['scope_out']}" if br["loc"].get("scope_out") else "")}
            b.add("sample", row)
            C.counts["samples_known_only_from_a_geotechnical_or_strength_record"] += 1
            smp[seq] = lst = [{"sid": sid, "top": None, "bottom": None, "pos_ok": False, "dup": False, "interval": None, "row": row}]
        if not lst:
            C.skip(what, 1, "orphan: no Sample record with this RECORD_SEQ in the borehole")
            C.flags[f"{what}_orphan"] += 1
            return None
        if len(lst) > 1:
            C.skip(what, 1, "ambiguous: RECORD_SEQ is not unique in the Sample table")
            C.flags[f"{what}_ambiguous_key"] += 1
            return None
        return lst[0]

    # ---- ground ice -> intervals ----
    if tI is not None:
        for i2, r in ix["ground_ice"].get(bh, []):
            seq = tI.get(r, "recordseq", "record")
            per, exc, gr = tI.get(r, "perice"), tI.get(r, "excessmc"), tI.get(r, "gricedes")
            icecom = tI.get(r, "icecomments")
            if not (per or exc or gr or icecom):
                C.skip("ground ice row", 1, "no Per Ice, Excess MC, Gr Ice Des or comment")
                continue
            rid = tI.get(r, "id") or str(i2)
            iid = ids.stable("int", fid, "ice", rid)
            s = sample_for(seq, "ground ice record", i2)
            nr = nrc.lookup(gr) if gr else None
            note = [f"ground-ice description of RECORD_SEQ {seq}"]
            if s is None:
                note.append("no sample with this RECORD_SEQ: no depth position")
            if nr:
                note.append(nr["note"])
                C.counts[f"nrc_{'single_code' if nr['code'] else 'no_single_code'}"] += 1
            elif gr:
                C.counts["nrc_not_readable"] += 1
            interval = {"interval_id": iid, "sf_id": fid, "interval_kind": "ice_description", "label_as_given": gr or None,
                        "description_as_given": icecom or None,
                        "cryostructure_code": nr["code"] if nr else None, "cryostructure_as_given": gr or None,
                        "ice_description_scheme": NRC_SCHEME if gr else None, "ice_description_as_given": gr or None,
                        "frozen_state": nr["frozen_state"] if nr else None, "source_id": src,
                        "source_locator": f"{tI.name}: row {'ID=' + rid if tI.has('id') else 'RECORD_SEQ=' + seq} #{i2}",
                        "note": "; ".join(note)[:1900]}
            b.add("interval", interval)
            C.counts["ground_ice_intervals"] += 1
            if s is not None and s["pos_ok"]:
                add_depth(b, src, interval_id=iid, top=s["top"], bottom=s["bottom"], basis="derived",
                          derivation=f"depth of the sample with the same RECORD_SEQ ({tS.name})")
                if s["interval"] is None:
                    s["interval"] = iid
                    s["row"]["interval_id"] = iid
                    C.counts["samples_linked_to_ice_interval"] += 1
                    # (R6 2026-10-29, repository_461/251/449/486/498) the values sit on the interval (one record = the sample's depth): the sample
                    # names them, so a reader of the sample sees the link
                    vals_ = "; ".join(f"{h} {v}" for h, v in (("Per Ice", per), ("Excess MC", exc), ("Gr Ice Des", gr)) if v)
                    if vals_:
                        s["row"]["note"] = ((s["row"].get("note") or "") + f"; ground ice of the same RECORD_SEQ ({tI.name}): {vals_} - stored on "
                                            f"interval {iid} (interval_id of this sample), not as measurements of the sample (R6 2026-10-29)")[:1900]
                        C.counts["samples_whose_note_names_their_ground_ice_values"] += 1
            loc2 = interval["source_locator"]
            for col_names, var, raw in ((("perice",), "visible_ice_content", per), (("excessmc",), "excess_ice_content", exc)):
                if not raw:
                    continue
                hdr = tI.header_of(*col_names)
                pv = parse.parse_value(raw)
                flag, fnote = ("unchecked", None)
                x = pv["value_num"]
                if x is not None and (x < 0 or x > 100):
                    flag, fnote = "questionable", "percentage outside 0-100; value kept as given"
                    C.flags[f"{var}:outside_0_100"] += 1
                if var == "visible_ice_content":
                    given = f"{hdr} (report: estimate of the percentage of visible ice by volume)"
                    mid, mnote = mids["visual"], None
                else:
                    given = f"{hdr} (report: excess moisture content expressed as a percent of the total volume)"
                    mid, mnote = None, "mapped to excess_ice_content: the report calls it 'excess moisture content' (percent of total volume)"
                m = add_measurement(b, src, subj=("interval_id", iid), var=var, given=given, raw=raw, unit="%",
                                    locator=f'{tI.name}: column "{hdr}"', loc=loc2, occ=None, method=mid, flag=flag,
                                    note="; ".join(x for x in (fnote, mnote) if x) or None)
                if m:
                    C.counts[f"measurements_{var}"] += 1
                    rn.consider_spot(comp, (m["measurement_id"], str(tI.path), "tab", i2, hdr, raw))
    # ---- basic geotechnical -> measurements on samples ----
    gnum = lambda table, r, c: (fnum(table.get(r, c)) if table.has(c) and table.get(r, c) else None)
    hole_scheme = "uscs"                                                      # (R3-02) the report's definition
    if hole_mit:
        hole_scheme = "mit"
    elif tG is not None:
        ev = Counter(sieve_scheme(*(gnum(tG, r, c) for c in ("gravel", "sand", "no4", "no10", "no200"))) for _i, r in ix["geot"].get(bh, []))
        if ev["mm2"] and not ev["uscs"]:
            hole_scheme = "mm2"

    def grain_of(table, r):
        """(R3-01, R3-02) {base variable: (variable, note, questionable)} for a Basic Geotechnical row."""
        g, s, si, cl, n4, n10, n200 = (gnum(table, r, c) for c in ("gravel", "sand", "silt", "clay", "no4", "no10", "no200"))
        g, s, si, cl, n200 = (None if v is not None and v in OF_MISSING_CODES else v for v in (g, s, si, cl, n200))
        sch = "mit" if hole_mit else (sieve_scheme(g, s, n4, n10, n200) or hole_scheme)
        C.counts[f"grain_rows_scheme_{sch}"] += 1 if any(v is not None for v in (g, s, si, cl)) else 0
        return grain_classes(g, s, si, cl, scheme=sch, n200=n200, hole_note=hole_fines_note)

    def measurement_block(table, rows, varlist, verbatim_cols, label):
        for i2, r in rows:
            seq = table.get(r, "recordseq", "record")
            s = sample_for(seq, f"{label} record", i2)
            nonblank = [h for j, h in enumerate(table.header) if r[j].strip() and canon(h) not in ("borehole", "id", "recordseq", "record")]
            if s is None:
                for _cols, var, *_ in varlist:
                    if any(table.get(r, c) for c in _cols):
                        C.skip(f"{label}:{var}", sum(1 for c in _cols if table.get(r, c)), "record has no unique sample")
                continue
            rid = table.get(r, "id")
            locrow = f"{table.name}: row {'ID=' + rid if rid else 'RECORD_SEQ=' + seq} #{i2}"
            extra = table.verbatim(r, skip=("borehole",))
            occ = add_occurrence(b, src, "sample", s["sid"], locrow, label=None, extra=extra)
            grain = grain_of(table, r) if table is tG else {}
            sieve_rows = table is tG and cfg["key"] == "of4924"                   # (source-complete review, 2026-10-27) NO_4/10/40/200 are loaded (series, fines)
            for cn in verbatim_cols:
                if table.has(cn) and table.get(r, cn) and not (sieve_rows and cn in dict(OF_SIEVES)):
                    C.kept_verbatim[f"{table.name}: {table.header_of(cn)}"] += 1
            fr = {}
            for cols, var, unit, mkey, defn in varlist:
                cname = next((c for c in cols if table.has(c) and table.get(r, c)), None)
                if cname is None:
                    continue
                raw, hdr = table.get(r, cname), table.header_of(cname)
                pv = parse.parse_value(raw)
                x = pv["value_num"]
                if x is None and pv["censoring"] == "none" and pv["value_low"] is None and                         not (var == "plastic_limit" and raw.upper() in ("N", "NS", "S", "SM", "M", "MH", "H")):
                    C.counts[f"not_a_result_{hdr}: {raw}"] += 1          # 'n.d.' and similar: not a value, not loaded
                    C.skip(f"{label}:{var}", 1, "non-numeric text such as n.d. (not a result)")
                    continue
                flag, fnote, censor = of_flags(var, x, cfg, None)
                code, norm, var_used = None, None, var
                if x is not None and (x in OF_MISSING_CODES or (x < 0 and var in OF_NONNEGATIVE)):
                    # audit R4 (column check HC049, OF 4924 GRAVEL -99), 2026-10-24: a missing-value code is not stored at all (it was a
                    # value_text-only row before); a negative print of a quantity that cannot be negative (OF 4924 LIQ_LIMIT -10, DENS_DRY
                    # -1599984: the only two in the scan of every OF 4924 numeric column) is not a measurement either. The cell stays in the
                    # occurrence extra_as_given.
                    C.counts[f"missing_value_code_{hdr}_{raw}_not_loaded"] += 1
                    C.skip(f"{label}:{var}", 1, "missing-value code (-99 / -999 / -9999) or negative print of a non-negative quantity: no value")
                    continue
                elif cfg["key"] == "of4924" and var == "specific_gravity" and x is not None and x > SPEC_GRAV_X10_ABOVE:
                    norm = ("dimensionless", 0.1, "x0.1: OF 4924 stores the specific gravity x10 (406 of 409 values 15-28.4 against the "
                                                  "report's definition as a ratio of particle density to water density)")
                    flag, fnote, _c = of_flags(var, round(x * 0.1, 6), cfg, None)
                    flag = "corrected" if flag == "unchecked" else flag
                    fnote = "; ".join(t for t in (f"specific gravity printed x10: {raw} read as {round(x * 0.1, 6):g} (value_norm); "
                                                  "value_num and value_as_given keep the print", fnote) if t)
                    C.counts["specific_gravity_read_x0.1"] += 1
                elif (NEW2K_DENS_DRY_RULE and cfg["key"] == "of4924" and var == "dry_bulk_density" and table is T.get("strength")
                      and orig_db.lower() == "new2k" and x is not None and 0 < x < NEW2K_PCF_BELOW):
                    var_used = "bulk_density_unspecified"
                    norm = ("g_per_cm3", PCF_TO_G_CM3, "x0.0160185: lb/ft3 -> g/cm3 (column printed 'Dens Dry (kgm-3)'; unit established by "
                                                       "phase relations, see the qc_note)")
                    flag = "corrected"
                    fnote = ("OF 4924 New2k borehole: DENS_DRY is printed under 'kgm-3' but the values (New2k median 107) are lb/ft3, and they "
                             "are a BULK density at field state, not a dry density: with the M_C of the same record the degree of saturation "
                             "is 0.90 as bulk density (MV references 0.89) and 1.84 as dry density (impossible). Loaded as "
                             f"bulk_density_unspecified, {raw} lb/ft3 = {x * PCF_TO_G_CM3:.3f} g/cm3 (value_norm); PI decision 5a, 2026-10-21: option B")
                    C.counts["new2k_dens_dry_read_as_bulk_density_lb_ft3"] += 1
                elif var in grain:                                                # (R3-01, R3-02) USCS classes, fines
                    var_used, gnote, gq = grain[var]
                    if gnote:
                        fnote = "; ".join(t for t in (gnote, fnote) if t)
                    if gq and flag == "unchecked":
                        flag = "questionable"
                    if var_used != var:
                        C.counts[f"r3_{var}_to_{var_used}"] += 1
                    elif gq:
                        C.flags[f"r3_{var}_single_fine_class_questionable"] += 1
                derived, derivation = 0, None
                comment = table.get(r, "comments") if table.has("comments") else ""
                if var == "water_content_volumetric" and "estimated using dry density" in comment:
                    derived, derivation = 1, f"source comment: {comment}"
                if var == "salinity" and comment.lower().startswith("converted to porewater salinity"):
                    derived, derivation = 1, f"source comment: {comment}"
                if var == "dry_bulk_density" and table is T.get("strength") and cfg["key"] == "of6041":
                    derived, derivation = 1, "report: 'Dry density was determined from the natural density'"
                if var == "plastic_limit" and pv["value_num"] is None and raw:
                    fnote = ((fnote + "; ") if fnote else "") + "plasticity code, not a number (OF 4924 codes: N nonplastic, NS, S, SM, M, MH, H)"
                if var == "water_content_gravimetric_dry":
                    fnote = ((fnote + "; ") if fnote else "") + "basis: percent of dry weight, stated by the report"
                given = f"{hdr} (report: {defn})"
                m = add_measurement(b, src, subj=("sample_id", s["sid"]), var=var_used, given=given, raw=raw, unit=unit,
                                    locator=f'{table.name}: column "{hdr}"', loc=locrow, occ=occ, method=mids[mkey],
                                    derived=derived, derivation=derivation, flag=flag, note=fnote, censor=censor, code=code, norm=norm)
                if m:
                    C.counts[f"measurements_{var_used}"] += 1
                    if code is None:
                        fr[var] = x
                    rn.consider_spot(comp, (m["measurement_id"], str(table.path), "tab", i2, hdr, raw))
            if sieve_rows:
                of_sieve_values(b, C, src, mids, table, r, s, locrow, occ, grain, comp, i2)
            fr_vals = [fr.get(v) for v in ("gravel_fraction", "sand_fraction", "silt_fraction", "clay_fraction")]
            if all(v is not None for v in fr_vals) and abs(sum(fr_vals) - 100) > 5:
                C.flags["grain_size_fractions_sum_not_100"] += 1
                b.qc("sample", s["sid"], "grain_size_sum", f"gravel+sand+silt+clay = {sum(fr_vals):.1f} % (not 100 +- 5); values kept as given")

    if tG is not None:
        measurement_block(tG, ix["geot"].get(bh, []), GEOT_VARS, GEOT_VERBATIM, "geotechnical")
    if tSt is not None:
        measurement_block(tSt, ix["strength"].get(bh, []), STRENGTH_VARS, STRENGTH_VERBATIM, "strength")
    # ---- lithology -> intervals ----
    if tSo is not None:
        rows = ix["soil"].get(bh, [])
        for k, (i2, r) in enumerate(rows):
            usc = tSo.get(r, "usc")
            if usc.lower() == "bottom":
                C.counts["soil_bottom_markers"] += 1
                C.skip("soil row", 1, "end-of-hole marker (USC 'Bottom'), not a unit")
                continue
            top, bot = fnum(tSo.get(r, "top")), fnum(tSo.get(r, "bottom"))
            derived_bottom = False
            if bot is None and top is not None:
                nxt = next((fnum(tSo.get(r2, "top")) for _, r2 in rows[k + 1:k + 2]), None)
                if nxt is not None and nxt > top:
                    bot, derived_bottom = nxt, True
            rid = tSo.get(r, "id") or str(i2)
            iid = ids.stable("int", fid, "soil", rid)
            stype, desc, com = tSo.get(r, "soiltype"), tSo.get(r, "descript"), tSo.get(r, "comments")
            mat, rule = usc_material(usc or stype)
            interval = {"interval_id": iid, "sf_id": fid, "interval_kind": "lithological_unit", "label_as_given": stype or None,
                        "description_as_given": (desc + (f" | {com}" if com else "")) or None, "host_material_code": mat,
                        "texture_as_given": f"USC {usc}" if usc else None, "source_id": src,
                        "source_locator": f"{tSo.name}: row {'ID=' + tSo.get(r, 'id') if tSo.has('id') else 'BOREHOLE=' + bh} #{i2}",
                        "note": f"host material: {rule} (adapter rule)"}
            b.add("interval", interval)
            C.counts["lithology_intervals"] += 1
            if top is not None and add_depth(b, src, interval_id=iid, top=top, bottom=bot, basis="derived" if derived_bottom else "as_given",
                                              derivation="bottom = top of the next unit (BOTTOM blank in the source)" if derived_bottom else None):
                C.counts["lithology_positions"] += 1
                if derived_bottom:
                    C.counts["lithology_bottom_derived_from_next_top"] += 1
            elif top is not None and bot is not None:
                b.qc("interval", iid, "position_order", f"soil TOP {tSo.get(r, 'top')} > BOTTOM {tSo.get(r, 'bottom')} (m, as given): no position row loaded")
                C.flags["soil_top_gt_bottom"] += 1
            if cfg["key"] == "of4924":
                of_thaw_strains(b, C, src, tSo, r, i2, iid, desc, mat, smp, tS, ix["sample"].get(bh, []), fid, bh, br)


# ================================================================================================================
# 2. NRCan Permafrost Information Network (PIN) geotechnical borehole database (GeoPackage)
# ================================================================================================================
PIN_SRC = "src:nrcan:pin-borehole"
PIN_PAGE = "https://open.canada.ca/data/en/dataset/ac1d5677-6b30-58b8-bbcc-c509d1ad7ba1"
PIN_FILE = "pin_borehole_rip_forage.gpkg"
# (rip_meta_org_db_src, rip_meta_hyperlink) -> (key used for the borehole ids, DOI of the original publication or None)
PIN_ORIGINS = {("OF4924", None): ("gsc_of4924", "10.4095/220383"), ("OF6041", None): ("gsc_of6041", "10.4095/226435"),
               ("OF6677", None): ("gsc_of6677", "10.4095/287167"), ("OF3912", None): ("gsc_of3912", "10.4095/213818"),
               ("INAC_GSC_DB", "http://pubs.aina.ucalgary.ca/gran/33585.pdf"): ("pin_inac_esebase", None),
               ("INAC_GSC_DB", "https://doi.org/10.4095/308093"): ("pin_gsc_1978_308093", "10.4095/308093")}
DRY_BASIS_ORIGINS = ("gsc_of4924", "gsc_of6041", "gsc_of6677")      # reports that define moisture content as % of dry weight
PIN_GEOT = [  # (column, variable, unit, method key, definition)
    ("rip_geot_gravel", "gravel_fraction", "%", "grain", "percent gravel by weight"),
    ("rip_geot_sand", "sand_fraction", "%", "grain", "percent sand by weight"),
    ("rip_geot_silt", "silt_fraction", "%", "grain", "percent silt by weight"),
    ("rip_geot_clay", "clay_fraction", "%", "grain", "percent clay by weight"),
    ("rip_geot_organic", "organic_matter_content", "%", "grain", "percent organic content"),
    ("rip_geot_gmc", None, "%", "moisture", "gravimetric moisture content"),
    ("rip_geot_vmc", "water_content_volumetric", "%", "volumetric", "volumetric moisture content"),
    ("rip_geot_plas_limit", "plastic_limit", "%", "atterberg", "plastic limit"),
    ("rip_geot_liq_limit", "liquid_limit", "%", "atterberg", "liquid limit"),
]
PIN_FORCE = [("rip_force_dens_nat", "wet_bulk_density", "kgm-3", "density", "natural density"),
             ("rip_force_dens_dry", "dry_bulk_density", "kgm-3", "density", "dry density"),
             ("rip_force_dens_froz", "frozen_bulk_density", "kgm-3", "density", "frozen density"),
             ("rip_force_spec_grav", "specific_gravity", None, "density", "specific gravity")]


PIN_METHODS = {
    "visual": OF_METHODS["visual"],
    "moisture_dry": OF_METHODS["moisture"],
    "moisture": (None, "Gravimetric moisture content as recorded in the PIN layer (mass basis and technique not stated)",
                 "PIN column rip_geot_gmc is not defined in the layer; no report with a definition is available for this origin."),
    "grain": (None, "Grain-size results (percent gravel, sand, silt, clay, organic) as recorded in the PIN layer", "Not defined in the layer; method not stated."),
    "atterberg": ("atterberg_limits_test", "Atterberg limits as recorded in the PIN layer (liquid limit, plastic limit)", "Not defined in the layer."),
    "volumetric": (None, "Volumetric moisture content as recorded in the PIN layer", "Not defined in the layer."),
    "density": (None, "Soil density as recorded in the PIN layer (natural, dry or frozen; method not stated)", "Not defined in the layer."),
}


def pin_zero_cols(rows):
    """(origin key, column) pairs that are 0 in EVERY non-null row of the origin (>= 20 rows): a default, not a measurement
    (a point mass at zero is a third state: no data)."""
    by_origin = defaultdict(lambda: defaultdict(list))
    for r in rows:
        okey = pin_origin(r["rip_meta_org_db_src"], r["rip_meta_hyperlink"])[0]
        for col, *_ in PIN_GEOT + PIN_FORCE:
            if r[col] is not None:
                by_origin[okey][col].append(r[col])
    return {(o, c) for o, d in by_origin.items() for c, v in d.items()
            if len(v) >= 20 and all(isinstance(x, (int, float)) and x == 0 for x in v)}


def pin_clay_placeholder(silt, clay):
    """(verification round 4, repository_302) rip_geot_clay 0 beside a silt value is a placeholder (no hydrometer), not a measured zero."""
    return clay == 0 and (silt or 0) > 0


def pin_origin(tag, link):
    return PIN_ORIGINS.get((tag, link)) or PIN_ORIGINS.get((tag, None)) or (f"pin_{slug(tag)}", None)


def pin_key(tag, bh):
    return bh[5:] if tag == "OF6677" and bh.startswith("6677_") else bh


def pin_str(v):
    if v is None:
        return None
    if isinstance(v, float):
        return repr(v)
    s = str(v).strip()
    return s or None


def pin_rows(path):
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    cur = con.execute("SELECT * FROM borehole_forage ORDER BY fid")
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur]
    con.close()
    return cols, rows


def prepare_pin_xy(rn):
    """PIN lat/lon of the Open File boreholes: NAD27 fallback when pyproj is missing, and the conversion cross-check."""
    p = RAW / "pin" / PIN_FILE
    if not p.exists():
        return
    _, rows = pin_rows(p)
    for r in rows:
        tag = r["rip_meta_org_db_src"]
        if tag in ("OF4924", "OF6041", "OF6677") and r["bh_lat"] is not None:
            rn.pin_xy.setdefault(tag, {})[pin_key(tag, r["bh_id"])] = (r["bh_lat"], r["nh_long"])


def load_pin(rn):
    C = rn.ctx("pin")
    path = RAW / "pin" / PIN_FILE
    if not path.exists():
        raise FileNotFoundError(f"{path} not found (run hpc/fetch_canada.py)")
    cols, rows = pin_rows(path)
    C.read["rows"] = len(rows)
    layer = {}
    lp = RAW / "pin" / "esri_layer0.json"
    if lp.exists():
        layer = json.loads(lp.read_text(encoding="utf-8"))
    cits = []
    paras = [x.strip() for x in (layer.get("description") or "").split("\n\n") if x.strip()]
    if paras and "following published reports" in paras[0]:       # the intro line shares a paragraph with the first reference
        paras[0] = paras[0].split("\n", 1)[1].strip() if "\n" in paras[0] else ""
    for para in [x for x in paras if x]:
        m = re.search(r"10\.4095/(\d+)", para)
        doi = f"10.4095/{m.group(1)}" if m else None
        cid = rn.loaded_sources.get(doi) if doi else None
        if doi and not cid:
            row = rn.con.execute("SELECT source_id FROM source WHERE lower(doi)=?", (doi,)).fetchone()
            cid = row[0] if row else None
        if cid:
            rn.known["source"].add(cid)                # exists in the database: the reference is not dangling
        cits.append((para.rstrip(";").strip()[:600], "publication the PIN layer description lists as a component", cid))
    C.notes += [
        "the PIN layer is FLATTENED: one row per borehole, and each sub-table (sample, geotechnical, ground ice, soil, density, "
        "active layer, temperature) contributes ONE record, the one with the highest RECORD_SEQ (checked against OF 4924: 13,020 of 13,058 "
        "sample records, 11,628 of 11,643 geotechnical and 11,847 of 11,856 ground-ice records are the highest-RECORD_SEQ record of "
        "their borehole)",
        "boreholes that the Open Files carry in full (OF 4924, 6041, 6677) get only an occurrence of the PIN row on the borehole that "
        "the Open File adapter built (same id): the cross-dataset join, with the coordinate check",
        "boreholes known only from the PIN (OF 3912, INAC/GSC database) are loaded with the one sample record the layer holds; "
        "geotechnical and ground-ice values are attached to that sample only where their RECORD_SEQ equals the sample's (same sample), "
        "otherwise they stay verbatim in the occurrence",
        "gravimetric moisture: OF reports define it as percent of DRY weight (water_content_gravimetric_dry); for INAC/GSC database rows no "
        "basis is stated in the layer or in a report we hold: water_content_unspecified with a qc_note"]
    src = add_source(
        rn, "pin", PIN_SRC, None,
        "O'Neill, Brendan (creator); Natural Resources Canada, Geological Survey of Canada (2018, record updated 2025-07-09): Permafrost "
        "information network, geotechnical borehole database [GeoPackage, 14,745 boreholes]. Open Government Portal, record "
        f"ac1d5677-6b30-58b8-bbcc-c509d1ad7ba1. {PIN_PAGE}",
        2018, "OGL-Canada-2.0",
        "CKAN record: licence ca-ogl-lgo, Open Government Licence - Canada (version 2.0). The layer combines GSC Open Files 3912, 4924, 6041, "
        "6677 and records of the INAC/GSC geotechnical database; the originals' own terms are not restated.", path,
        "Permafrost and ground-ice borehole layer (CKAN keywords: ground ice, permafrost). GeoPackage table borehole_forage (14,745 rows, 70 columns, "
        "EPSG:4326). Coverage 1952-2009 (CKAN time period). The layer keeps one record per sub-table per borehole; see the Open File sources for the "
        "complete tables.", handle=PIN_PAGE, citations=cits,
        shape_note="(PIN flattened layer)", is_compilation=1)
    if not src:
        C.notes.append("source bundle rejected: not loaded")
        return
    C.extra["source_id"] = src
    # which boreholes already exist (built from the Open Files in this or an earlier run)?
    cand = {}
    for r in rows:
        key, doi = pin_origin(r["rip_meta_org_db_src"], r["rip_meta_hyperlink"])
        cand[r["fid"]] = (key, ids.stable("sf", key, pin_key(r["rip_meta_org_db_src"], r["bh_id"])))
    exists = existing_ids(rn.con, "sampling_feature", "sf_id", sorted({v[1] for v in cand.values()}))
    exists |= {v[1] for v in cand.values() if v[1] in rn.known["sampling_feature"]}
    xy = {}
    for i in range(0, len(cand), 500):
        part = sorted(v[1] for v in list(cand.values())[i:i + 500])
        for sf_id, la, lo in rn.con.execute(f"SELECT sf_id, lat, lon FROM sampling_feature WHERE sf_id IN ({','.join('?' * len(part))})", part):
            xy[sf_id] = (la, lo)
    nrc = rn.nrc
    zero_cols = pin_zero_cols(rows)
    C.extra["constant_zero_columns_not_loaded"] = sorted(f"{o}: {c}" for o, c in zero_cols)
    dist = defaultdict(list)
    chunk = 500
    for c0 in range(0, len(rows), chunk):
        part = rows[c0:c0 + chunk]
        b = Bundle(f"pin_{c0 // chunk + 1:03d}", f"PIN rows {c0 + 1}-{c0 + len(part)}", "pin_flattened_borehole_layer",
                   ["built by hpc/canada_adapter.py", "one occurrence per PIN row; boreholes known only from the PIN get their one sample record",
                    "values as stored in the GeoPackage; moisture basis stated per origin"])
        mids = {k: add_method(b, src, k, v[1], code=v[0], description=v[2]) for k, v in PIN_METHODS.items()}
        for row in part:
            pin_row(rn, b, C, src, row, cand[row["fid"]][0], cand[row["fid"]][1], exists, xy, mids, nrc, dist, zero_cols)
        rn.load("pin", f"pin_{c0 // chunk + 1:03d}", b)
    if dist:
        chk = {}
        for tag, lst in sorted(dist.items()):
            ds = sorted(lst)
            n = len(ds)
            chk[tag] = {"boreholes_compared": n, "median_m": round(ds[n // 2], 1), "p90_m": round(ds[int(n * 0.9)], 1),
                        "p99_m": round(ds[min(n - 1, int(n * 0.99))], 1), "max_m": round(ds[-1], 1), "over_100_m": sum(1 for d in ds if d > 100)}
        C.extra["coordinate_check_pin_vs_open_file_adapter"] = {
            "by_origin": chk,
            "note": "PIN lat/lon (NRCan conversion of the UTM position) against the position converted by this adapter (pyproj/PROJ) from the "
                    "datum used for each Open File (OF 4924 NAD27; OF 6041 NAD27 by PI decision 2026-10-13; OF 6677 NAD83). OF 6041: the report states "
                    "'Datum NAD83', but read as NAD83 its 43 boreholes sit about 222 m from their PIN position; the PIN conversion fits those UTM coordinates "
                    "only as NAD27 (median 5.9 m, measured when this adapter was written). Since the switch the 43 boreholes agree with the PIN and carry no "
                    "qc_issue pin_position_vs_open_file (an earlier build, read as NAD83, wrote 43 of them: they disappear at the next full rebuild)."}


def pin_row(rn, b, C, src, row, key, fid, exists, xy, mids, nrc, dist, zero_cols=frozenset()):
    tag, link, bh, fidn = row["rip_meta_org_db_src"], row["rip_meta_hyperlink"], row["bh_id"], row["fid"]
    lat, lon = row["bh_lat"], row["nh_long"]
    locrow = f"borehole_forage: row bh_id={bh} #{fidn}"
    extra = {k: pin_str(v) for k, v in row.items() if k not in ("geom",) and pin_str(v) is not None}
    C.counts[f"rows_origin_{tag}"] += 1
    if fid in exists:
        add_occurrence(b, src, "sampling_feature", fid, locrow, label=bh, lat=pin_str(lat), lon=pin_str(lon), elev=pin_str(row["bh_elev"]),
                       date=pin_str(row["rip_qui_end_date"]), extra=extra,
                       note="the borehole was built from the complete Open File tables; this PIN row holds one record per sub-table")
        C.counts["rows_attached_to_open_file_borehole"] += 1
        if fid in xy and lat is not None:
            d = haversine_m(xy[fid][0], xy[fid][1], lat, lon)
            dist[tag].append(d)
            if d > 100:
                b.qc("sampling_feature", fid, "pin_position_vs_open_file",
                     f"PIN position is {d:.0f} m from the position converted from the Open File UTM coordinates (datum as stated in the report)")
        return
    # ---- borehole known only from the PIN ----
    sid = ids.stable("site", key, pin_key(tag, bh))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        C.skip("PIN row", 1, "no usable lat/lon")
        return
    date = None
    m = re.match(r"(\d{4})[/-](\d{2})[/-](\d{2})", row["rip_qui_end_date"] or "")
    if m:
        date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    sf = {"sf_id": fid, "site_id": sid, "sf_type_code": "borehole", "label_as_given": bh, "lat": lat, "lon": lon,
          "location_accuracy_code": "uncertainty_unknown", "location_uncertainty_m": UNKNOWN_RADIUS_M,
          "uncertainty_basis": "class_default_convention", "coords_as_given": f"{pin_str(lat)} {pin_str(lon)}",
          "surface_elevation_m": row["bh_elev"], "total_length_m": row["bh_depth"], "date_start": date, "date_end": date,   # (R3) the one date of the layer
          "depth_zero_ref": "ground surface (not stated by the layer)",
          "note": f"borehole known only from the PIN layer (origin {tag}); the layer holds one record per sub-table; location accuracy "
                  f"not stated: radius {UNKNOWN_RADIUS_M:.0f} m is a convention (PI to confirm)"}
    b.add("site", {"site_id": sid, "name": bh, "alt_names": None, "country_code": "CA", "region": row["rip_qui_proj_name"],
                   "lat": lat, "lon": lon, "location_accuracy_code": "uncertainty_unknown", "location_uncertainty_m": UNKNOWN_RADIUS_M,
                   "uncertainty_basis": "class_default_convention", "coords_as_given": f"{pin_str(lat)} {pin_str(lon)}",
                   "crs_as_given": "PIN layer lat/long, EPSG:4326 (the datum of NRCan's conversion from the source UTM coordinates is not documented in the layer)",
                   "known_only_from_literature": 0, "note": None})
    b.add("sampling_feature", sf)
    b.qc("sampling_feature", fid, "adapter_location_uncertainty_unknown",
         f"PIN-only borehole {bh}: location accuracy not stated; radius {UNKNOWN_RADIUS_M:.0f} m is a convention (schema needs a number)")
    add_occurrence(b, src, "sampling_feature", fid, locrow, label=bh, lat=pin_str(lat), lon=pin_str(lon), elev=pin_str(row["bh_elev"]),
                   date=pin_str(row["rip_qui_end_date"]), extra=extra)
    C.counts["pin_only_boreholes"] += 1
    C.counts[f"pin_only_origin_{key}"] += 1
    if row["rip_echan_id"] is None:
        C.counts["pin_only_boreholes_without_sample_record"] += 1
        return
    seq = row["rip_echan_rec_seq"] if row["rip_echan_rec_seq"] is not None else row["rip_echan_id"]
    sample_id = ids.stable("smp", fid, "rec", seq)
    usc = pin_str(row["rip_echan_usc"])
    mat, rule = usc_material(usc)
    meth = pin_str(row["rip_echan_method"])
    sample_row = {"sample_id": sample_id, "label": f"{bh} #{seq}", "sf_id": fid, "sample_kind": "field_sample", "material_type_code": mat,
                  "material_as_given": usc, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                  "collection_device_as_given": meth, "note": f"material: {rule} (adapter rule); the one sample record the PIN layer holds for this borehole"}
    b.add("sample", sample_row)
    occ = add_occurrence(b, src, "sample", sample_id, locrow, label=None, extra=extra)
    C.counts["pin_only_samples"] += 1
    top, bot = row["rip_echan_top"], row["rip_echan_bottom"]
    if top is not None or bot is not None:
        if add_depth(b, src, sample_id=sample_id, top=top, bottom=bot, occ=occ):
            C.counts["pin_only_sample_positions"] += 1
        else:
            b.qc("sample", sample_id, "position_order", f"PIN sample depth top {top} > bottom {bot} (m, as stored): no position row loaded")
            C.flags["pin_sample_top_gt_bottom"] += 1
    sample_pos_ok = top is not None and (bot is None or top <= bot)

    def joins(col):
        v = row.get(col)
        return v is not None and v == row["rip_echan_rec_seq"]

    moist_dry = key in DRY_BASIS_ORIGINS
    pn = lambda c: fnum(pin_str(row.get(c)))
    pg = [pn(c) for c in ("rip_geot_gravel", "rip_geot_sand", "rip_geot_silt", "rip_geot_clay", "rip_geot_no_4", "rip_geot_no_10", "rip_geot_no_200")]
    # audit R4 (repository_302, batch 12), 2026-10-24: rip_geot_clay 0 beside a silt value is a placeholder (no hydrometer), not a measured zero:
    # 70 of the 89 ESEBase clay values are 0, every one with silt > 0, and 66 of them have gravel + sand + silt = 100. Not loaded; the silt is
    # then read with clay blank (silt + clay = fines where the sum proves it)
    clay_placeholder = pin_clay_placeholder(pg[2], pg[3])
    if clay_placeholder:
        pg[3] = None
    # (R3-01, R3-02) the PIN layer defines no sieve: the row's own No. 4 / No. 10 columns decide where they prove a scheme; else ('unknown')
    # the ASTM / USCS assumption of the fines also holds for gravel and sand (verification round 4, repository_302, 2026-10-24: the PIN structure is the
    # OF 4924 one, gravel > #4 sieve; ESEBase (EBA 1989, 312 grain rows) has no sieve columns)
    pin_grain = grain_classes(*pg[:4], scheme=sieve_scheme(pg[0], pg[1], pg[4], pg[5], pg[6]) or "unknown", n200=pg[6], fines_assumed=True)
    for varlist, seqcol in ((PIN_GEOT, "rip_geot_rec_seq"), (PIN_FORCE, "rip_force_rec_seq")):
        linked = joins(seqcol)
        for col, var, unit, mkey, defn in varlist:
            raw = pin_str(row.get(col))
            if raw is None:
                continue
            if (key, col) in zero_cols:
                C.skip(f"PIN {col}", 1, "the column is 0 in every row of this origin: a default, not a measurement")
                continue
            if col == "rip_geot_clay" and clay_placeholder:
                C.skip(f"PIN {col}", 1, "clay 0 beside a silt value: a placeholder (no hydrometer), not a measurement (audit R4)")
                continue
            if not linked:
                C.skip(f"PIN {col}", 1, "record sequence differs from the sample record: not the same sample, value stays in the occurrence")
                continue
            note = None
            if col == "rip_geot_gmc":
                if moist_dry:
                    var, note = "water_content_gravimetric_dry", "basis (percent of dry weight) from the Open File report definition; the PIN layer itself states none"
                else:
                    var, note = "water_content_unspecified", ("mass basis not stated: not in the PIN layer and not in the report of this origin "
                                                           "(origin " + tag + "); no basis assumed")
                    dry_ = pin_gmc_dry_above_100(raw, tag)            # (R6 2026-10-29, repository_302) > 100 %: dry basis
                    if dry_:
                        var, note = dry_
                        C.counts["pin_only_gmc_above_100_read_as_dry_basis"] += 1
            pv = parse.parse_value(raw)
            if pv["value_num"] is None and pv["censoring"] == "none" and pv["value_low"] is None and \
                    not (var == "plastic_limit" and raw.upper() in ("N", "NS", "S", "SM", "M", "MH", "H")):
                C.skip(f"PIN {col}", 1, "non-numeric text (not a result)")
                continue
            flag, fnote, censor = of_flags(var, pv["value_num"], {"cap999": False})
            if varlist is PIN_GEOT and var in pin_grain:
                gvar, gnote, gq = pin_grain[var]
                fnote = "; ".join(x for x in (gnote, fnote) if x) or None
                flag = "questionable" if gq else flag
                C.counts[f"pin_only_r3_{var}_to_{gvar}" if gvar != var else f"pin_only_r3_{var}_questionable" if gq else "pin_only_r3_grain_unchanged"] += 1
                var = gvar
            note = "; ".join(x for x in (note, fnote) if x) or None
            m = add_measurement(b, src, subj=("sample_id", sample_id), var=var, given=f"{col} (PIN layer column; {defn})", raw=raw, unit=unit,
                                locator=f'borehole_forage: column "{col}"', loc=locrow, occ=occ,
                                method=mids["moisture_dry"] if (col == "rip_geot_gmc" and moist_dry) else mids[mkey], flag=flag, note=note, censor=censor)
            if m:
                C.counts[f"pin_only_measurements_{var}"] += 1
                rn.consider_spot("pin", (m["measurement_id"], str(path_of_pin()), "gpkg", fidn, col, raw))
    # ground ice record: an interval only where it belongs to the same sample
    per, exc, gr = pin_str(row["rip_glace_per_ice"]), pin_str(row["rip_glace_excess_mc"]), pin_str(row["rip_glace_gr_ice_des"])
    if (per or exc or gr):
        if not joins("rip_glace_rec_seq"):
            C.skip("PIN ground-ice record", 1, "record sequence differs from the sample record (or there is none): not placed")
            return
        iid = ids.stable("int", fid, "ice", seq)
        nr = nrc.lookup(gr) if gr else None
        b.add("interval", {"interval_id": iid, "sf_id": fid, "interval_kind": "ice_description", "label_as_given": gr,
                           "cryostructure_code": nr["code"] if nr else None, "cryostructure_as_given": gr,
                           "ice_description_scheme": NRC_SCHEME if gr else None, "ice_description_as_given": gr,
                           "frozen_state": nr["frozen_state"] if nr else None, "source_id": src, "source_locator": locrow,
                           "note": "; ".join(x for x in (f"ground-ice record of the sample with RECORD_SEQ {seq} (PIN layer)", nr["note"] if nr else None) if x)[:1900]})
        C.counts["pin_only_ice_intervals"] += 1
        if sample_pos_ok:
            add_depth(b, src, interval_id=iid, top=top, bottom=bot if bot is not None and top <= bot else None, basis="derived",
                      derivation="depth of the sample record with the same RECORD_SEQ (PIN layer)")
            sample_row["interval_id"] = iid
        for col, var, raw, defn in (("rip_glace_per_ice", "visible_ice_content", per, "estimate of the percentage of visible ice by volume"),
                                    ("rip_glace_excess_mc", "excess_ice_content", exc, "excess moisture content, percent of total volume")):
            if raw:
                m = add_measurement(b, src, subj=("interval_id", iid), var=var, given=f"{col} (PIN layer column; {defn})", raw=raw, unit="%",
                                    locator=f'borehole_forage: column "{col}"', loc=locrow, occ=None,
                                    method=mids["visual"] if var == "visible_ice_content" else None)
                if m:
                    C.counts[f"pin_only_measurements_{var}"] += 1
                    rn.consider_spot("pin", (m["measurement_id"], str(path_of_pin()), "gpkg", fidn, col, raw))


def path_of_pin():
    return RAW / "pin" / PIN_FILE


def recon_pin(rn):
    """PIN rows against the database; the PIN-only values are recomputed from the layer (not from loader counters)."""
    C = rn.ctx("pin")
    sid = C.extra.get("source_id")
    if not sid:
        return None
    q = lambda s, *p: rn.con.execute(s, p).fetchone()[0]
    cols, rows = pin_rows(path_of_pin())
    n = len(rows)
    out = {"pin_rows_vs_borehole_occurrences": _bal(n, q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature'", sid),
                                                    sum(s["count"] for s in C.skipped if s["what"] == "PIN row"))}
    out["rows_attached_plus_pin_only"] = _bal(n, C.counts["rows_attached_to_open_file_borehole"] + C.counts["pin_only_boreholes"],
                                              sum(s["count"] for s in C.skipped if s["what"] == "PIN row"))
    only = {r[0] for r in rn.con.execute("SELECT entity_id FROM occurrence WHERE entity_kind='sampling_feature' GROUP BY entity_id "
                                         "HAVING SUM(source_id <> ?) = 0", (sid,))}
    sample_n = 0
    cells = Counter()
    zero_cols = pin_zero_cols(rows)
    for r in rows:
        key, _doi = pin_origin(r["rip_meta_org_db_src"], r["rip_meta_hyperlink"])
        fid = ids.stable("sf", key, pin_key(r["rip_meta_org_db_src"], r["bh_id"]))
        if fid not in only or r["rip_echan_id"] is None:
            continue
        sample_n += 1
        for varlist, seqcol in ((PIN_GEOT, "rip_geot_rec_seq"), (PIN_FORCE, "rip_force_rec_seq")):
            if r[seqcol] is not None and r[seqcol] == r["rip_echan_rec_seq"]:
                for col, var, *_ in varlist:
                    if (key, col) in zero_cols:
                        continue
                    if col == "rip_geot_clay" and pin_clay_placeholder(fnum(pin_str(r["rip_geot_silt"])), fnum(pin_str(r[col]))):
                        continue                                  # audit R4: clay 0 placeholder, not loaded
                    if loadable(pin_str(r[col]), var or "water_content_gravimetric_dry"):
                        cells[col] += 1
        if (r["rip_glace_per_ice"] or r["rip_glace_excess_mc"] or r["rip_glace_gr_ice_des"]) and r["rip_glace_rec_seq"] == r["rip_echan_rec_seq"]:
            for col in ("rip_glace_per_ice", "rip_glace_excess_mc"):
                if pin_str(r[col]) is not None and loadable(pin_str(r[col]), "visible_ice_content"):
                    cells[col] += 1
    out["pin_only_samples"] = _bal(sample_n, q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id=? AND entity_kind='sample'", sid), 0)
    for col, n_cells in sorted(cells.items()):
        n_db = q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND source_locator=?", sid, f'borehole_forage: column "{col}"')
        out[f'borehole_forage: column "{col}"'] = _bal(n_cells, n_db, 0)
    return out


def verify_gpkg_cell(path, fid, column):
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    v = con.execute(f'SELECT "{column}", bh_id FROM borehole_forage WHERE fid=?', (fid,)).fetchone()
    con.close()
    return {"cell": pin_str(v[0]), "borehole": v[1], "seq": None}


# ================================================================================================================
# 3. NWT Geological Survey workbooks: OR 2022-002 (Castagner et al. 2022) and OR 2019-012 = GSC OF 8652 (Ensom et al. 2020)
# ================================================================================================================
NTGS_NOTE = ("NTGS terms of use (verbatim): 'All rights in this publication are reserved. Use of any data, graphs, tables, maps or other "
             "products obtained through this publication, whether direct or indirect, must be fully acknowledged and/or cited.' This is "
             "not an open licence, so no licence code is set. The values are not redistributed in PROBE releases; the samples "
             "are listed with place, depth and material, and the values are in the report (https://doi.org/10.46887/2022-002).")
# (decision of the authors, 2026-11-19) OR 2019-012 is co-published as GSC Open File 8652, whose version of record Crossref lists under the Open Government
# Licence - Canada (open.canada.ca/en/open-government-licence-canada, from 2020-03-27): released under that licence
NTGS19_NOTE = ("Open Government Licence - Canada 2.0 as stated by the Crossref record of the version of record (GSC Open File 8652, "
               "Natural Resources Canada, licence from 2020-03-27). Co-published as NWT Open Report 2019-012. Contains information "
               "licensed under the Open Government Licence - Canada.")
NTGS22_PATHS = {"meta": "Metadata/NWT_Open_Report_2022-002_Metadata.xlsx", "a1": "Appendices/Appendix 1 - Borehole summary.xlsx",
                "a2": "Appendices/Appendix 2 - Cryostratigraphic dataset.xlsx", "a3": "Appendices/Appendix 3 - Surficial geology dataset.xlsx"}
NTGS19_APPG = "AppG/NWT_Open_Report_2019-012_AppendixG.xlsx"
NTGS_SAMPLE_TYPES = {"A": "casing", "B": "bulk", "BULK": "bulk", "C": "core", "CBR": "CBR mould", "CC": "CRREL core", "D": "disturbed (or grab or bag)",
                     "HQ": "HQ core", "J": "jar", "JB": "jar and bag", "L": "Laskey", "NQ": "NQ core", "NR": "no recovery",
                     "PP": "undisturbed pushed", "AS": "auger sample"}
NTGS_VI_CLASSES = ("Low (visible ice estimates <15 %, or Nbe / V symbols without an estimate)", "Medium to high (15-75 %)", "High (>75 %)",
                   "Pure ice = massive ice, symbol ICE", "No visible ice (symbols Nf, Nbn)", "NA = recorded as unfrozen")
# NTGS template 'Test Results' columns: (header prefix, variable, unit as printed, note)
NTGS_TR_VARS = [
    ("moisturecontent", "water_content_unspecified", "%", "template: 'Recorded in %'; the mass basis is not stated"),
    ("naturalmoisturecontent", "water_content_unspecified", "%", "template: 'Recorded in %'; the mass basis is not stated"),
    ("density", "bulk_density_unspecified", "kg/m³", "template: 'Density in kg/m3'; dry, wet or frozen basis not stated"),
    ("liquidlimit", "liquid_limit", "%", "unit not printed in the template header; Atterberg limits are water contents in percent"),
    ("plasticlimit", "plastic_limit", "%", "unit not printed in the template header; Atterberg limits are water contents in percent"),
    ("gravel", "gravel_fraction", "%", "template: results of sieve testing in %"),
    ("sand", "sand_fraction", "%", "template: results of sieve testing in %"),
    ("silt", "silt_fraction", "%", "template: results of sieve testing in %"),
    ("clay", "clay_fraction", "%", "template: results of sieve testing in %"),
    ("organics", "organic_matter_content", "%", "template: 'Organics content in %'; basis not stated"),
    # (source-complete review, 2026-10-27, repository_006; decision of the authors, 2026-10-28) 'Salinity (%)' (template 'Salinity in %'): values up to 59.1 cannot be a mass percent of
    # pore water; read as ppt (g/kg), the unit inferred and said so in the note
    ("salinity", "salinity", "ppt", "template: 'Salinity in %'; unit read as ppt (values to 59.1; inferred, PI 2026-10-28)"),
]
NTGS_TR_VERBATIM = ("d50", "solublesulphates", "unc", "torvane", "insitushear", "shearwavevelocity", "maximumdrydensity",
                    "optimummoisturecontent", "constantheadhydraulicconductivity")
EXTRA_UNITS["kg/m³"] = ("g_per_cm3", 0.001, "x0.001: kg/m3 -> g/cm3")
NTGS_METHODS = {
    "visual": ("visual_cryostratigraphic_description", "Visual description of frozen soil by the logger (ASTM D4083 / NRC); visible ice as % of volume or unified class",
               "NTGS OR 2022-002 Appendix 4: ASTM D4083-89 used for cryostructures; visible ice estimated by the loggers (modified classification in EBA projects)."),
    "moisture": (None, "Gravimetric moisture content as recorded in the NTGS geotechnical data template (basis not stated; dry basis where the column's values exceed 100 %)",
                 "Template field 'Moisture Content (%)': 'Recorded in %'."),
    "grain": (None, "Grain-size test results in %, as recorded in the NTGS template", "Template: 'Record the results of sieve testing in %; Gravel + Sand + Silt + Clay should total 100 %'."),
    "atterberg": ("atterberg_limits_test", "Atterberg limits as recorded in the NTGS template", "Template: liquid limit based on the liquidity index, plastic limit on the plasticity index."),
    "density": (None, "Soil density in kg/m3 as recorded in the NTGS template (basis not stated)", None),
    "oven": ("gravimetric_oven_drying", "Gravimetric moisture content by oven drying of the thawed sample (NTGS Sentinel Program laboratory)",
             "NTGS OR 2019-012 Appendix G legend: moisture evaporated in the oven. The legend formulas for '[dry basis]' and '[wet basis]' are written "
             "the wrong way round; the column labels are right (recomputed from the sheet's masses for every row)."),
}


def ntgs_key(site_id):
    """Spelling-independent key of an NTGS Site ID. The workbooks of one report spell the same borehole differently: '170-1-01' (Metadata)
    and '170-1-1' (raw data, appendices), '177 Pit (NTGS 11)' and 'ENG.YARC03097-01//177_Pit (NTGS 11)', 'AH109.6-C' and 'W14103137-AH109.6C'.
    Separators between numbers are kept ('312-1-01' and '312-11' are different boreholes)."""
    s = re.sub(r"^(?:ENG\.YARC03097-01//|W14103137-)", "", (site_id or "").strip(), flags=re.I).lower()
    s = re.sub(r"[_\s]+", " ", s)
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"(?<![0-9.])0+(?=[0-9])", "", s)
    s = re.sub(r"(?<=[0-9])-(?=[a-z]$)", "", s)
    return s


class NtgsSites:
    """Boreholes by Site ID, matched through ntgs_key. A key that matches nothing falls back to a UNIQUE separator-free match
    ('CR17a-N' = 'CR17aN'), then to ONE unique longer-suffix match ('Gunghi BH-01' -> 'BH-01'), and otherwise to nothing."""

    def __init__(self):
        self.by_key, self.loose, self.collisions, self.fallback_matches = {}, defaultdict(set), [], Counter()

    @staticmethod
    def _loose(k):
        return re.sub(r"[^a-z0-9.]", "", k)

    def add(self, site_id, value):
        k = ntgs_key(site_id)
        if k in self.by_key:
            self.collisions.append(site_id)
        self.by_key[k] = value
        self.loose[self._loose(k)].add(k)

    def _resolve(self, site_id):
        k = ntgs_key(site_id)
        if k in self.by_key:
            return k
        lk = self.loose.get(self._loose(k), set())
        if len(lk) == 1:
            m = next(iter(lk))
            self.fallback_matches[f"{site_id} -> {m} (separator-free key)"] += 1
            return m
        cands = [m for m in self.by_key if len(m) >= 4 and k.endswith(m) and k[-len(m) - 1:-len(m)] in (" ", "-")]
        if len(cands) == 1:
            self.fallback_matches[f"{site_id} -> {cands[0]} (unique suffix)"] += 1
            return cands[0]
        return None

    def __contains__(self, site_id):
        return self._resolve(site_id) is not None

    def __getitem__(self, site_id):
        return self.by_key[self._resolve(site_id)]


def ntgs_xlsx(rn, path):
    return read_xlsx(Path(path).read_bytes())


def ntgs_host(materials, usc=None):
    m = (materials or "").strip().lower()
    if m in ("organics", "organic", "peat", "topsoil"):
        return "MAT_ORG"
    if "ice" in m:
        return "MAT_ICE"
    if m == "rock":
        return "MAT_ROCK"
    if usc:
        return usc_material(usc)[0]
    return "MAT_SED"


def ntgs_parse_ice_comment(nrc, text):
    """Soil-description comment such as 'Vx, 1-5%', 'Nf, 10%', '10-20%', 'ICE' -> dict(nrc, pct) or None (plain comment)."""
    t = (text or "").strip()
    if not t:
        return None
    m = re.fullmatch(r"(?P<codes>[A-Za-z][A-Za-z/ ,\-+]*?)?\s*[,;]?\s*(?P<pct>[<>]?\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)?)\s*%", t)
    codes, pct = (m.group("codes"), re.sub(r"\s+", "", m.group("pct"))) if m else (t, None)
    nr = nrc.lookup(codes) if codes and codes.strip() else None
    if nr and nr["residual"]:
        nr = None
    if nr is None and pct is None:
        return None
    if nr is None and not m:
        return None
    return {"nrc": nr, "pct": pct, "text": t}


def ntgs_site_sf(*, site_id, lat_s, lon_s, comp, note_bits, extra_crs, depth=None, date=None, method=None, elev=None, elev_note=None):
    """site + sampling_feature dicts for one NTGS borehole (coordinates in decimal degrees as printed)."""
    lat, lon = fnum(lat_s), fnum(lon_s)
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    acc, unc, basis = decimal_location(lat_s, lon_s, lat)
    fid, sid = ids.stable("sf", comp, ntgs_key(site_id)), ids.stable("site", comp, ntgs_key(site_id))
    coords = f"{lat_s} {lon_s}"
    site = {"site_id": sid, "name": site_id, "alt_names": None, "country_code": "CA", "region": "Inuvik to Tuktoyaktuk Highway corridor, NT",
            "lat": lat, "lon": lon, "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis,
            "coords_as_given": coords, "crs_as_given": extra_crs, "known_only_from_literature": 0, "note": None}
    sf = {"sf_id": fid, "site_id": sid, "sf_type_code": "borehole", "label_as_given": site_id, "lat": lat, "lon": lon,
          "location_accuracy_code": acc, "location_uncertainty_m": unc, "uncertainty_basis": basis, "coords_as_given": coords,
          "surface_elevation_m": elev, "elevation_method": elev_note, "depth_zero_ref": "ground surface (not stated by the template)",
          "total_length_m": depth, "date_start": date, "device_as_given": method, "note": "; ".join(note_bits)[:1900]}
    return {"site": site, "sf": sf, "fid": fid, "sid": sid, "lat": lat, "lon": lon}


def ntgs_site_elevations(raw_root):
    """{Site ID: (elevation m, comment)} from OF 8652 Appendix G 'Site Conditions' (used to fill surface_elevation_m)."""
    p = Path(raw_root) / "ntgs_of8652" / NTGS19_APPG
    if not p.exists():
        return {}
    sh = read_xlsx(p.read_bytes())
    if "Site Conditions" not in sh:
        return {}
    t = Table.from_sheet(p, "Site Conditions", sh["Site Conditions"])
    out = {}
    for r in t.rows:
        e = fnum(t.get(r, "elevationm"))
        if e is not None:
            out[t.get(r, "siteid")] = (e, t.get(r, "additionalcomments"))
    return out


NTGS_UTM_DISAGREE_M = 1000.0     # printed lat/lon and printed UTM of one Location row this far apart: decide by the neighbouring boreholes
NTGS_NEIGHBOUR_M = 1000.0


def ntgs_position_choice(L, rows):
    """{sheet row: (lat, lon, text)} for Location rows whose printed lat/lon and printed UTM (zone 8, NAD83) are more than 1 km apart AND
    whose UTM position lies within 1 km of another borehole of the sheet while the printed lat/lon is more than 1 km from every other
    borehole: the lat/lon has a typing error (audit 2026-10-16: CR4-N latitude 69.44755 for 68.44755, 111 km off its twin CR4-S;
    170-1-07 latitude 69.19236 for 69.16237, 3.3 km off the 170-1 cluster). Other disagreements keep the printed lat/lon (flagged)."""
    pts, conv = {}, {}
    for rowno, r in rows:
        lat, lon = fnum(L.get(r, "latitudemandatory", "latitude")), fnum(L.get(r, "longitudemandatory", "longitude"))
        if lat is None or lon is None:
            continue
        pts[rowno] = (lat, lon)
        zone, eas, nor = L.get(r, "utmzone"), L.get(r, "easting"), L.get(r, "northing")
        if zone.isdigit() and PLAIN.match(eas) and PLAIN.match(nor):
            cv = utm_to_latlon(zone, eas, nor, "NAD83")
            if cv:
                conv[rowno] = (cv[0], cv[1])
    nearest = lambda p, me: min((haversine_m(p[0], p[1], q[0], q[1]) for k, q in pts.items() if k != me), default=float("inf"))
    out = {}
    for rowno, cv in conv.items():
        p = pts[rowno]
        d = haversine_m(cv[0], cv[1], p[0], p[1])
        if d <= NTGS_UTM_DISAGREE_M:
            continue
        n_utm, n_ll = nearest(cv, rowno), nearest(p, rowno)
        if n_utm <= NTGS_NEIGHBOUR_M < n_ll:
            out[rowno] = (round(cv[0], 6), round(cv[1], 6),
                          f"printed lat/lon {p[0]} {p[1]} is {d:.0f} m from the printed UTM position and {n_ll:.0f} m from the nearest other borehole; "
                          f"the UTM position is {n_utm:.0f} m from its nearest neighbour: lat/lon typing error, position from the UTM (zone 8, NAD83)")
    return out


def ntgs_raw_positions(base):
    """(R5, batch 22, fixcheck_107) {site id: (lat text, lon text, utm (zone, E, N) or None, where, elevation text)} from the 'Project Details'
    sheets of the raw data workbooks. Their Site ID is written 'ENG.YARC03097-01//HUS_H (NTGS 7)': the part after '//' without the bracket is
    the Metadata id. (source-complete review, 2026-10-27, repository_006) rows with a UTM but no decimal lat/lon (workbooks 123510744, 144901782, 144901883: Easting /
    Northing printed, UTM Zone blank) are kept too (lat / lon text ''); the ntgs_key of each spelling is a key as well ('key:...')."""
    out = {}
    for p in sorted((base / "Raw data").glob("*.xlsx")):
        sh = ntgs_xlsx(None, p)
        if "Project Details" not in sh:
            continue
        t = Table.from_sheet(p, "Project Details", sh["Project Details"])
        for k, r in enumerate(t.rows):
            sid, la, lo = t.get(r, "siteid"), t.get(r, "latitude"), t.get(r, "longitude")
            z, e, n = t.get(r, "utmzone"), t.get(r, "easting"), t.get(r, "northing")
            utm = (z, e, n) if PLAIN.match(e or "") and PLAIN.match(n or "") else None
            has_ll = bool(PLAIN.match(la or "") and PLAIN.match(lo or ""))
            if not sid or not (has_ll or utm):
                continue
            if not has_ll:
                la = lo = ""
            tail = sid.split("//")[-1].strip()                                # 'HUS_H (NTGS 7)' is also the Metadata spelling
            short = re.sub(r"\s*\(.*\)\s*$", "", tail).strip()
            rec = (la, lo, utm, f"{p.name} [Project Details] row {t.rowno[k]} (Site ID {sid})", t.get(r, "elevation"))
            for key in (sid, tail, short, "key:" + ntgs_key(tail), "key:" + ntgs_key(short)):
                out.setdefault(key, rec)
    return out


def ntgs_raw_lookup(raw, site_id):
    """ (source-complete review, 2026-10-27) the raw-workbook Project Details record of a Metadata Site ID (any spelling), or None."""
    return raw.get(site_id) or raw.get("key:" + ntgs_key(site_id)) or raw.get("key:" + ntgs_key(re.sub(r"\s*\(.*\)\s*$", "", site_id)))


def ntgs_raw_choice(site_id, lat_s, lon_s, raw):
    """(R5, fixcheck_107: HUS_H) (lat, lon, text) when the Metadata lat/lon is more than 1 km from the raw workbook's own lat/lon for the site and
    the raw workbook's UTM agrees with its lat/lon within 1 km (two witnesses against one synthesis-table print), else None."""
    rp = raw.get(site_id)
    la, lo = fnum(lat_s), fnum(lon_s)
    if not rp or la is None or lo is None or not rp[2] or not PLAIN.match(rp[0] or "") or not rp[2][0].isdigit():
        return None
    rla, rlo = float(rp[0]), float(rp[1])
    d = haversine_m(la, lo, rla, rlo)
    if d <= NTGS_UTM_DISAGREE_M:
        return None
    cv = utm_to_latlon(rp[2][0], rp[2][1], rp[2][2], "NAD83")
    if not cv or haversine_m(cv[0], cv[1], rla, rlo) > NTGS_UTM_DISAGREE_M:
        return None
    return (rp[0], rp[1], f"the Metadata (synthesis) lat/lon {lat_s} {lon_s} is {d / 1000:.1f} km from the raw data workbook's lat/lon {rp[0]} {rp[1]} "
                          f"({rp[3]}), which its own UTM confirms: synthesis-table typo, position from the raw table (R5)")


NTGS_PRINTINGS_AGREE_M = 20.0     # (source-complete review, 2026-10-27) two printings of one position (Metadata UTM, raw UTM, raw lat/lon) this close agree
NTGS_LATLON_OFF_M = 100.0         # ... and a lat/lon print this far from them disagrees


def ntgs_position_review(meta, raw):
    """(source-complete review, 2026-10-27, repository_006) {Metadata Site ID: dict(lat, lon, text, rule, radius)} for the positions the source-complete review found
    wrong. meta: [(site id, lat text, lon text, (zone, E, N) or None)] of the Metadata Location sheet; raw: ntgs_raw_positions(). Rules, in order:
    - 'utm_two_printings': the raw workbook UTM and the Metadata UTM agree within 20 m and the Metadata lat/lon lies more than 100 m from them
      (325-1-30 598 m, 305-2-27, PW9 - P2, 312-1-54, 177 South - 12, 309-11): position from the Metadata UTM;
    - 'metadata_copied_raw_used': the Metadata row repeats the UTM (or the lat/lon within 5 m) of another borehole (312-2-05..09 = 312-1-05..09)
      and the raw UTM
      lies more than 1 km away: position from the raw UTM;
    - 'metadata_utm_typo_raw_used': Metadata lat/lon and UTM agree, the raw UTM lies more than 1 km away, within 1 km of another borehole while
      the Metadata position is more than 1 km from every other borehole (177 South - 2, northing 7681595 for 7683595): position from the raw UTM;
    - 'raw_latlon_copied_coordinate': the raw lat/lon (confirmed by the raw UTM within 20 m) lies more than 100 m from the Metadata lat/lon,
      whose latitude or longitude repeats that of another borehole (I401A_Upper: latitude of I401A_Pit): position from the raw lat/lon;
    - 'radius_widened': as the last rule but without a repeated coordinate (ITH-11, 519 m): Metadata position kept, radius widened to reach the
      raw position.
    Positions converted from UTM are zone 8 NAD83 (the raw workbooks leave the zone blank; the Metadata row's zone is used)."""
    pts, conv, ll_str = {}, {}, Counter()
    for sid, la_s, lo_s, utm in meta:
        la, lo = fnum(la_s), fnum(lo_s)
        if la is not None and lo is not None:
            pts[sid] = (la, lo)
            ll_str[("lat", la_s)] += 1
            ll_str[("lon", lo_s)] += 1
        if utm and utm[0].isdigit():
            cv = utm_to_latlon(utm[0], utm[1], utm[2], "NAD83")
            if cv:
                conv[sid] = (cv[0], cv[1])
    utm_n = Counter((fnum(u[1]), fnum(u[2])) for _s, _a, _o, u in meta if u)

    def copied(sid, utm):
        """the row repeats the UTM of another borehole, or its lat/lon lies within 5 m of another borehole's (last digit changed)"""
        return (utm and utm_n[(fnum(utm[1]), fnum(utm[2]))] > 1) or any(H(pts[sid], q) < 5.0 for k, q in pts.items() if k != sid)
    H = lambda a, b_: haversine_m(a[0], a[1], b_[0], b_[1])
    nearest = lambda p, me: min((H(p, q) for k, q in pts.items() if k != me), default=float("inf"))
    out = {}
    for sid, la_s, lo_s, utm in meta:
        rp = ntgs_raw_lookup(raw, sid)
        if sid not in pts or not rp:
            continue
        ll, mu = pts[sid], conv.get(sid)
        zone = (rp[2][0] if rp[2] and rp[2][0].isdigit() else None) or (utm[0] if utm and utm[0].isdigit() else None)
        ru = utm_to_latlon(zone, rp[2][1], rp[2][2], "NAD83") if rp[2] and zone else None
        ru = (ru[0], ru[1]) if ru else None
        rl = (float(rp[0]), float(rp[1])) if PLAIN.match(rp[0] or "") and PLAIN.match(rp[1] or "") else None
        where = rp[3]
        if mu and ru and H(mu, ru) <= NTGS_PRINTINGS_AGREE_M and H(ll, mu) > NTGS_LATLON_OFF_M:
            out[sid] = {"lat": round(mu[0], 6), "lon": round(mu[1], 6), "rule": "utm_two_printings", "radius": None,
                        "text": f"the Metadata lat/lon {la_s} {lo_s} is {H(ll, mu):.0f} m from the Metadata UTM (zone {utm[0]} E {utm[1]} N {utm[2]}), "
                                f"which the raw data workbook's UTM confirms within {H(mu, ru):.0f} m ({where}): two printings against one, "
                                "position from the UTM (zone 8, NAD83) (SC 2026-10-27)"}
        elif ru and H(ll, ru) > NTGS_UTM_DISAGREE_M and copied(sid, utm):
            out[sid] = {"lat": round(ru[0], 6), "lon": round(ru[1], 6), "rule": "metadata_copied_raw_used", "radius": None,
                        "text": f"the Metadata row repeats the position of another borehole ({la_s} {lo_s}, UTM E {utm[1] if utm else '-'} N "
                                f"{utm[2] if utm else '-'}); the raw data workbook's UTM "
                                f"(E {rp[2][1]} N {rp[2][2]}, {where}) lies {H(ll, ru) / 1000:.1f} km away on the borehole's own line: "
                                "position from the raw UTM (zone 8, NAD83) (SC 2026-10-27)"}
        elif ru and mu and H(ll, mu) <= NTGS_LATLON_OFF_M and H(ll, ru) > NTGS_UTM_DISAGREE_M and nearest(ru, sid) <= NTGS_NEIGHBOUR_M < nearest(ll, sid):
            out[sid] = {"lat": round(ru[0], 6), "lon": round(ru[1], 6), "rule": "metadata_utm_typo_raw_used", "radius": None,
                        "text": f"the Metadata position ({la_s} {lo_s}; UTM N {utm[2]}) is {nearest(ll, sid):.0f} m from every other borehole; the raw "
                                f"data workbook's UTM (E {rp[2][1]} N {rp[2][2]}, {where}) is {H(ll, ru) / 1000:.1f} km away and "
                                f"{nearest(ru, sid):.0f} m from its neighbours: Metadata typo, position from the raw UTM (zone 8, NAD83) (SC 2026-10-27)"}
        elif rl and ru and H(rl, ru) <= NTGS_PRINTINGS_AGREE_M and NTGS_LATLON_OFF_M < H(ll, rl):
            if ll_str[("lat", la_s)] > 1 or ll_str[("lon", lo_s)] > 1:
                rep = "latitude " + la_s if ll_str[("lat", la_s)] > 1 else "longitude " + lo_s
                out[sid] = {"lat": rl[0], "lon": rl[1], "rule": "raw_latlon_copied_coordinate", "radius": None, "lat_s": rp[0], "lon_s": rp[1],
                            "text": f"the Metadata {rep} repeats that of another borehole; the raw data workbook's lat/lon {rp[0]} {rp[1]} ({where}), "
                                    f"confirmed by its own UTM, is {H(ll, rl):.0f} m away: position from the raw lat/lon (SC 2026-10-27)"}
            else:
                out[sid] = {"lat": None, "lon": None, "rule": "radius_widened", "radius": round(H(ll, rl), 1),
                            "text": f"the raw data workbook's lat/lon {rp[0]} {rp[1]} ({where}), confirmed by its own UTM, is {H(ll, rl):.0f} m from the "
                                    "Metadata lat/lon; no evidence says which is right: Metadata position kept, radius widened to reach the raw "
                                    "position (SC 2026-10-27)"}
    return out


def ntgs_utm_aliases(raw, meta, raw_site_ids, tol_m=5.0):
    """(source-complete review, 2026-10-27, repository_006) {raw Site ID: Metadata Site ID} for raw-workbook sites whose id is in no Metadata row but whose raw UTM
    equals the UTM of exactly one Metadata borehole within tol_m, when that borehole has no raw rows of its own (307-18-2 = 307-8-02,
    I401A - 9 = I401A - P9). raw_site_ids: the Site IDs used in the raw sheets."""
    strip = lambda x: ntgs_key(re.sub(r"\s*\(.*\)\s*$", "", x.split("//")[-1]))
    metas = {strip(m[0]) for m in meta}
    raw_keys = {strip(x) for x in raw_site_ids}
    out = {}
    for x in raw_site_ids:
        rp = ntgs_raw_lookup(raw, x)
        if strip(x) in metas or not rp or not rp[2]:
            continue
        e, n = fnum(rp[2][1]), fnum(rp[2][2])
        hits = [m for m in meta if m[3] and fnum(m[3][1]) is not None and fnum(m[3][2]) is not None
                and math.hypot(fnum(m[3][1]) - e, fnum(m[3][2]) - n) <= tol_m]
        if len(hits) == 1 and strip(hits[0][0]) not in raw_keys:
            out[x] = hits[0][0]
    return out


def load_ntgs2022(rn):
    comp = "ntgs_2022_002"
    C = rn.ctx(comp)
    base = RAW / "ntgs_2022_002"
    P = {k: base / v for k, v in NTGS22_PATHS.items()}
    if not P["meta"].exists():
        raise FileNotFoundError(f"{P['meta']} not found (run hpc/fetch_canada.py)")
    C.notes += [
        "Metadata workbook sheets Location, Installation, Project Details list 797 site rows; 796 have coordinates and are loaded (the row "
        "'Thermister' has none): lat/lon to 5 decimals, NAD83, acquisition method 'unknown' for all 796; contact names, e-mail addresses and "
        "telephone numbers of the project managers are NOT loaded",
        "Appendix 1 (566 boreholes) is cross-checked against the Metadata and adds an occurrence per row; Appendix 2 becomes cryostratigraphic_unit "
        "intervals with the NRC / ASTM D4083 cryostructure codes verbatim (ice_description_as_given) and the crosswalked code; the 'Visible ice' "
        "class is the compilers' unified classification (derived from the loggers' estimates, Appendix 4 Table A4.3) and is loaded verbatim as "
        "visible_ice_content with is_derived = 1; Appendix 3 (surficial geology classes) stays verbatim in occurrences",
        "raw data workbooks: Soil Description rows become lithological_unit intervals (ice codes and visible-ice % read from the comment only "
        "where the whole comment is a code and/or a percentage); Sample Record + Test Results + Samples Drilled give samples and measurements",
        "moisture content ('Recorded in %') has NO stated mass basis in the NTGS template: a workbook column whose values exceed 100 % is on the dry-mass "
        "basis (impossible on the wet basis; the report cites ASTM D2216) and is loaded as water_content_gravimetric_dry with the evidence in qc_note (R3-06); "
        "a column without such a value stays water_content_unspecified (PI decision 12)",
        "Date of Drilling (Metadata Installation sheet): typed day-first; the cells Excel converted to dates were read month-first, so day and month "
        "of every date serial in that column are exchanged back (R3-06; 277 of 330 serials match the raw workbooks' Start Date only after the exchange)",
        "not loaded: Permafrost sheets (179 ground-temperature readings of project YARC03097-01; the Frozen Moisture Content and Excess Ice columns "
        "are empty in all five workbooks), Strength, Environmental, Well and Water Level sheets (no samples or no variable)"]
    meta = ntgs_xlsx(rn, P["meta"])
    citation = ("Castagner, A.; Kokelj, S.V.; Gruber, S. (2022): A cryostratigraphic synthesis of Inuvik to Tuktoyaktuk Highway corridor "
                "geotechnical boreholes (2012-2017). Northwest Territories Geological Survey, NWT Open Report 2022-002. "
                "https://doi.org/10.46887/2022-002")
    src = add_source(rn, comp, "src:ntgs:2022-002", "10.46887/2022-002", citation, 2022, None, NTGS_NOTE, P["meta"],
                     "Permafrost cryostratigraphy and ground ice (visible ice, cryostructures) of geotechnical boreholes along the Inuvik to Tuktoyaktuk Highway. "
                     "Download DOI_2022-002.zip from the NTGS publication page: report pdf, Appendices 1-4, Metadata workbook, five raw data workbooks. "
                     "566 of the 797 site rows have the processed cryostratigraphic dataset (the others lack visible-ice information).",
                     handle="https://app.nwtgeoscience.ca/Journal.aspx?refnum=2022-002", shape_note="(NTGS OR 2022-002)",
                     citations=[("Ensom, T.; Morse, P.D.; Kokelj, S.V.; MacDonald, E.; Young, J.; Tank, S.; Subedi, R.; Grozic, E.; Castagner, A. (2020): Permafrost "
                                 "geotechnical borehole data synthesis: 2013-2017 Inuvik-Tuktoyaktuk region, Northwest Territories. NWT Open Report 2019-012 = "
                                 "GSC Open File 8652. https://doi.org/10.4095/321869",
                                 "the borehole metadata and the raw geotechnical borehole data come from this report (OR 2022-002 section 'Borehole summary')",
                                 rn.loaded_sources.get("10.4095/321869"))])
    if not src:
        C.notes.append("source bundle rejected: not loaded")
        return
    C.extra["source_id"] = src
    L = Table.from_sheet(P["meta"], "Location", meta["Location"])
    Inst = Table.from_sheet(P["meta"], "Installation", meta["Installation"])
    PD = Table.from_sheet(P["meta"], "Project Details", meta["Project Details"])
    inst = {Inst.get(r, "siteid"): (Inst.rowno[k], r) for k, r in enumerate(Inst.rows) if Inst.get(r, "siteid")}
    proj = {PD.get(r, "siteid"): (PD.rowno[k], r) for k, r in enumerate(PD.rows) if PD.get(r, "siteid")}
    swap_dates = day_first_serial_column([Inst.get(r, "dateofdrilling") for r in Inst.rows])     # (R3-06)
    C.extra["date_of_drilling_serials_day_month_exchanged"] = swap_dates
    elevs = ntgs_site_elevations(RAW)
    sites = NtgsSites()                                          # Site ID (any spelling) -> (fid, sid, depth)
    meta_ids = []
    dist = []
    rows = [(L.rowno[k], r) for k, r in enumerate(L.rows) if L.get(r, "siteid") and fnum(L.get(r, "latitudemandatory", "latitude")) is not None]
    C.read["metadata_location_rows"] = len(rows)
    choice = ntgs_position_choice(L, rows)
    raw_pos = ntgs_raw_positions(base)                                   # (R5, fixcheck_107)
    meta_pos = [(L.get(r, "siteid"), L.get(r, "latitudemandatory", "latitude"), L.get(r, "longitudemandatory", "longitude"),
                 (L.get(r, "utmzone"), L.get(r, "easting"), L.get(r, "northing")) if PLAIN.match(L.get(r, "easting") or "") and
                 PLAIN.match(L.get(r, "northing") or "") else None) for _n, r in rows]
    review = ntgs_position_review(meta_pos, raw_pos)                     # (source-complete review, 2026-10-27, repository_006)
    C.extra["sc_position_review"] = {k: f"{v['rule']}: {v['text']}" for k, v in review.items()}
    for c0 in range(0, len(rows), 250):
        part = rows[c0:c0 + 250]
        b = Bundle(f"{comp}_sites_{c0 // 250 + 1:02d}", f"NTGS 2022-002 boreholes {c0 + 1}-{c0 + len(part)}", "ntgs_borehole_metadata",
                   ["built by hpc/canada_adapter.py", "borehole positions as printed (decimal degrees, NAD83), acquisition method 'unknown'"])
        for rowno, r in part:
            site_id = L.get(r, "siteid")
            lat_s, lon_s = L.get(r, "latitudemandatory", "latitude"), L.get(r, "longitudemandatory", "longitude")
            datum = L.get(r, "latlongeodeticdatum") or "datum not stated"
            ir = inst.get(site_id, (None, None))[1]
            pr = proj.get(site_id, (None, None))[1]
            depth = fnum(Inst.get(ir, "boreholedepthm")) if ir is not None else None
            date, swapped = swapped_serial_date(Inst.get(ir, "dateofdrilling"), swap_dates) if ir is not None else (None, False)
            method = (Inst.get(ir, "drillingmethod") or None) if ir is not None else None
            org = PD.get(pr, "collectingorganizationmandatory", "collectingorganization") if pr is not None else ""
            pnum = PD.get(pr, "projectnumbermandatory", "projectnumber") if pr is not None else ""
            pname = PD.get(pr, "projectname") if pr is not None else ""
            e, en = elevs.get(site_id, (None, None))
            e_of8652 = e is not None
            rp_ = ntgs_raw_lookup(raw_pos, site_id)
            if e is None and rp_ and len(rp_) > 4 and fnum(rp_[4]) is not None:
                # (source-complete review, 2026-10-27, repository_006) the raw data workbook's Project Details 'Elevation' (411 sites; OF 8652 has none of them)
                e, en = fnum(rp_[4]), f"raw data workbook Project Details 'Elevation' {rp_[4]} m ({rp_[3]}); datum and method not stated (SC 2026-10-27)"
                C.counts["boreholes_with_site_elevation_from_the_raw_workbook"] += 1
            utm = ""
            if L.get(r, "easting") and L.get(r, "northing") and L.get(r, "utmzone"):
                utm = f"; UTM zone {L.get(r, 'utmzone')} {L.get(r, 'utmgeodeticdatum') or ''} E {L.get(r, 'easting')} N {L.get(r, 'northing')} also given"
            bits = ["NTGS OR 2022-002 borehole (Inuvik to Tuktoyaktuk Highway geotechnical boreholes 2012-2017)",
                    f"coordinate acquisition method as given: {L.get(r, 'coordinateacquisitionmethodmandatory', 'coordinateacquisitionmethod') or 'blank'}",
                    f"radius {10} m is the project's floor convention for coordinates given to 4+ decimals without a stated method"]
            if org or pnum:
                bits.append(f"collecting organization {org or 'not given'}; project {pnum} {pname}".strip())
            if ir is not None and Inst.get(ir, "boreholediametercm"):
                bits.append(f"borehole diameter {Inst.get(ir, 'boreholediametercm')} cm")
            if swapped:
                bits.append(f"date_start {date}: Date of Drilling is an Excel date serial ({Inst.get(ir, 'dateofdrilling')} = {iso_date(Inst.get(ir, 'dateofdrilling'))}) "
                            "made from day-first text read month-first; day and month exchanged back (R3-06)")
                C.counts["date_of_drilling_day_month_exchanged"] += 1
            fix = choice.get(rowno)
            raw_fix = None if fix else ntgs_raw_choice(site_id, lat_s, lon_s, raw_pos)
            rv = review.get(site_id) if not fix and not raw_fix else None
            crs_txt = f"{datum} decimal degrees as printed (Location sheet){utm}"
            if rv and rv["lat"] is not None:
                # (source-complete review, 2026-10-27, repository_006) see ntgs_position_review
                fix = (rv.get("lat_s") or f"{rv['lat']}", rv.get("lon_s") or f"{rv['lon']}", rv["text"])
                bits.append(rv["text"])
                crs_txt = ("decimal degrees as printed in the raw data workbook (Project Details)" if rv["rule"] == "raw_latlon_copied_coordinate"
                           else "UTM zone 8 NAD83 " + ("(Metadata Location sheet, confirmed by the raw data workbook)" if rv["rule"] == "utm_two_printings"
                                                       else "(raw data workbook Project Details)") + ", converted to lat/lon") + "; see the note"
            elif rv:
                bits.append(rv["text"])
            if raw_fix:
                fix = raw_fix
                bits.append(fix[2])
                crs_txt = f"{datum} decimal degrees as printed in the raw data workbook (Project Details); the Metadata lat/lon has a typing error"
            elif fix:
                bits.append(fix[2])
                crs_txt = f"UTM zone {L.get(r, 'utmzone')} {L.get(r, 'utmgeodeticdatum') or 'NAD83'} as printed (Location sheet), converted to lat/lon; the printed {datum} lat/lon has a typing error"
            res = ntgs_site_sf(site_id=site_id, lat_s=f"{fix[0]}" if fix else lat_s, lon_s=f"{fix[1]}" if fix else lon_s, comp="ntgs_ith", note_bits=bits,
                               extra_crs=crs_txt, depth=depth, date=date,
                               method=method, elev=e, elev_note=(("OF 8652 Appendix G 'Site Conditions': " + (en or "elevation as given")) if e_of8652 else en)
                               if e is not None else None)
            if res is None:
                C.skip("Location row", 1, f"no usable lat/lon for {site_id}")
                continue
            if rv:
                if rv["lat"] is not None:
                    res["site"]["coords_as_given"] = res["sf"]["coords_as_given"] = f"{lat_s} {lon_s} (Metadata lat/lon, not used); see the note"
                    res["site"]["uncertainty_basis"] = res["sf"]["uncertainty_basis"] = "inferred_from_conflicting_sources"
                else:
                    for x in (res["site"], res["sf"]):
                        x["location_uncertainty_m"] = max(x["location_uncertainty_m"] or 0, rv["radius"])
                        x["uncertainty_basis"], x["location_accuracy_code"] = "inferred_from_conflicting_sources", "rounded_coordinates"
                b.qc("sampling_feature", res["fid"], "ntgs_position_" + rv["rule"], rv["text"])
                C.counts["boreholes_position_sc_" + rv["rule"]] += 1
            if raw_fix:
                given = f"{lat_s} {lon_s} (Metadata lat/lon, not used); {fix[0]} {fix[1]} (raw data workbook Project Details, used)"
                res["site"]["coords_as_given"] = res["sf"]["coords_as_given"] = given
                b.qc("sampling_feature", res["fid"], "ntgs_synthesis_latlon_typo_raw_used", fix[2])
                C.counts["boreholes_position_from_the_raw_workbook_synthesis_typo"] += 1
                C.extra.setdefault("position_from_raw_workbook_synthesis_typo", []).append(f"{site_id}: {fix[2]}")
            elif fix and not rv:
                given = f"{lat_s} {lon_s} (printed lat/lon, not used); UTM zone {L.get(r, 'utmzone')} E {L.get(r, 'easting')} N {L.get(r, 'northing')} (used)"
                res["site"]["coords_as_given"] = res["sf"]["coords_as_given"] = given
                b.qc("sampling_feature", res["fid"], "ntgs_latlon_typo_utm_used", fix[2])
                C.counts["boreholes_position_from_utm_latlon_typo"] += 1
                C.extra.setdefault("position_from_utm_latlon_typo", []).append(f"{site_id}: {fix[2]}")
            b.add("site", res["site"])
            b.add("sampling_feature", res["sf"])
            extra = {"Location": L.verbatim(r)}
            if pr is not None:
                extra["Project Details"] = {k: v for k, v in PD.verbatim(pr, skip=("siteid",)).items()
                                            if canon(k) not in ("projectmanager", "phonenumber", "email")}
            if ir is not None:
                extra["Installation"] = Inst.verbatim(ir, skip=("siteid",))
            add_occurrence(b, src, "sampling_feature", res["fid"], f"Location: row Site ID={site_id} #{rowno}", label=site_id, lat=lat_s, lon=lon_s,
                           date=Inst.get(ir, "dateofdrilling") if ir is not None else None, extra=extra)
            sites.add(site_id, (res["fid"], res["sid"], depth))
            meta_ids.append(site_id)
            rn.sf_xy[res["fid"]] = (res["lat"], res["lon"])
            C.counts["boreholes"] += 1
            C.counts["boreholes_with_site_elevation_from_of8652"] += 1 if e_of8652 else 0
            zone, eas, nor = L.get(r, "utmzone"), L.get(r, "easting"), L.get(r, "northing")
            if zone.isdigit() and PLAIN.match(eas) and PLAIN.match(nor):
                cv = utm_to_latlon(zone, eas, nor, "NAD83")
                if cv:
                    dist.append(haversine_m(cv[0], cv[1], res["lat"], res["lon"]))
                    if dist[-1] > 100 and not (rv and rv["lat"] is not None):
                        C.flags["utm_position_differs_from_printed_latlon_over_100_m"] += 1
                        b.qc("sampling_feature", res["fid"], "ntgs_utm_vs_latlon",
                             f"the printed UTM position (zone {zone}, {L.get(r, 'utmgeodeticdatum') or 'NAD83'}) is {dist[-1]:.0f} m from the printed "
                             "latitude/longitude; the latitude/longitude (the mandatory fields of the template) are loaded, the UTM values stay in the occurrence")
        rn.load(comp, f"{comp}_sites_{c0 // 250 + 1:02d}", b)
    if dist:
        ds = sorted(dist)
        n = len(ds)
        C.extra["utm_vs_latlon_check"] = {"boreholes_compared": n, "median_m": round(ds[n // 2], 2), "p99_m": round(ds[int(n * 0.99)], 2),
                                          "max_m": round(ds[-1], 2), "note": "UTM (zone 8, NAD83) converted with pyproj / own series against the printed lat/lon"}
    a2 = ntgs22_appendices(rn, C, src, P, sites) or {}
    # (source-complete review, 2026-10-27, repository_006) raw sites spelled in no Metadata row, matched to a Metadata borehole by their UTM
    raw_ids = sorted(k for k in raw_pos if not k.startswith("key:"))
    aliases = {k: v for k, v in ntgs_utm_aliases(raw_pos, [m for m in meta_pos if m[0] in set(meta_ids)], raw_ids).items() if k not in sites}
    C.extra["sc_raw_sites_matched_by_utm"] = aliases
    for wb in sorted((base / "Raw data").glob("*.xlsx")):
        ntgs22_raw(rn, C, src, wb, sites, a2=a2, aliases=aliases)


def ntgs22_appendices(rn, C, src, P, sites):
    """Appendices 1-3. Returns (source-complete review, 2026-10-27) {"iv": {fid: [Appendix 2 interval dicts]}, "unfrozen": {fid: text}} for the raw-workbook pass."""
    comp = "ntgs_2022_002"
    nrc = rn.nrc
    a2_iv = defaultdict(list)
    # ---- Appendix 1: cross-check + occurrences ----
    if P["a1"].exists():
        a1 = ntgs_xlsx(rn, P["a1"])
        T1 = Table.from_sheet(P["a1"], "BoreholeSummary566", a1["BoreholeSummary566"])
        b = Bundle(f"{comp}_appendix1", "NTGS 2022-002 Appendix 1 borehole summary", "ntgs_borehole_summary",
                   ["built by hpc/canada_adapter.py", "one occurrence per Appendix 1 row on the borehole built from the Metadata workbook"])
        mism = Counter()
        for k, r in enumerate(T1.rows):
            site_id = T1.get(r, "boreholeid")
            if site_id not in sites:
                C.skip("Appendix 1 row", 1, f"borehole {site_id} not in the Metadata Location sheet")
                continue
            fid, sid, depth = sites[site_id]
            add_occurrence(b, src, "sampling_feature", fid, f"{T1.name}: row Borehole ID={site_id} #{T1.rowno[k]}", label=site_id,
                           lat=T1.get(r, "latitude"), lon=T1.get(r, "longitude"), date=T1.get(r, "dateofdrilling") or None, extra=T1.verbatim(r))
            C.counts["appendix1_occurrences"] += 1
            x = rn.sf_xy.get(fid)
            if x and (abs(x[0] - (fnum(T1.get(r, "latitude")) or 0)) > 1e-5 or abs(x[1] - (fnum(T1.get(r, "longitude")) or 0)) > 1e-5):
                mism["lat_lon_differs_from_metadata"] += 1
            if depth is not None and fnum(T1.get(r, "boreholedepthm")) is not None and abs(depth - fnum(T1.get(r, "boreholedepthm"))) > 0.05:
                mism["depth_differs_from_metadata"] += 1
            # Appendix 1 UTM: in 15 rows it lies 130 m to 14 km from the loaded position (325-1-5/6/7/9 14 km; the PW12 rows carry the
            # Easting/Northing of the neighbouring row). For 325-1-9 the Metadata lat/lon and UTM, Appendix 1 lat/lon and OF 8652 Appendix G
            # all agree on 68.74173 -133.42528, so the Appendix 1 UTM is never used for a position (only counted and listed here).
            e1, n1 = T1.get(r, "easting"), T1.get(r, "northing")
            if x and PLAIN.match(e1) and PLAIN.match(n1):
                cv = utm_to_latlon("8", e1, n1, "NAD83")
                if cv and haversine_m(cv[0], cv[1], x[0], x[1]) > 100:
                    mism["appendix1_utm_over_100_m_from_the_loaded_position_not_used"] += 1
                    C.extra.setdefault("appendix1_utm_not_used", []).append(
                        f"{site_id}: Appendix 1 UTM E {e1} N {n1} is {haversine_m(cv[0], cv[1], x[0], x[1]):.0f} m from the loaded position")
        C.read["appendix1_rows"] = len(T1.rows)
        C.extra["appendix1_vs_metadata"] = dict(mism) or "no differences in latitude, longitude or depth"
        rn.load(comp, f"{comp}_appendix1", b)
    # ---- Appendix 3: surficial geology classes -> occurrences ----
    if P["a3"].exists():
        a3 = ntgs_xlsx(rn, P["a3"])
        T3 = Table.from_sheet(P["a3"], "Landscape processing", a3["Landscape processing"])
        b = Bundle(f"{comp}_appendix3", "NTGS 2022-002 Appendix 3 surficial geology classes", "ntgs_surficial_geology",
                   ["built by hpc/canada_adapter.py", "classes kept verbatim in occurrences: no deposit_genesis mapping (ArcSurf owns that vocabulary)"])
        for k, r in enumerate(T3.rows):
            site_id = T3.get(r, "boreholeid")
            if site_id not in sites:
                C.skip("Appendix 3 row", 1, f"borehole {site_id} not in the Metadata Location sheet")
                continue
            add_occurrence(b, src, "sampling_feature", sites[site_id][0], f"{T3.name}: row Borehole ID={site_id} #{T3.rowno[k]}", label=site_id,
                           extra=T3.verbatim(r), note="landscape and surficial-geology classification by the compilers (Appendix 3)")
            C.counts["appendix3_occurrences"] += 1
        C.read["appendix3_rows"] = len(T3.rows)
        rn.load(comp, f"{comp}_appendix3", b)
    # ---- Appendix 2: cryostratigraphic intervals ----
    if P["a2"].exists():
        a2 = ntgs_xlsx(rn, P["a2"])
        T2 = Table.from_sheet(P["a2"], "FinalITHProcessedData", a2["FinalITHProcessedData"])
        C.read["appendix2_rows"] = len(T2.rows)
        rows = list(enumerate(T2.rows))
        for c0 in range(0, len(rows), 600):
            part = rows[c0:c0 + 600]
            b = Bundle(f"{comp}_appendix2_{c0 // 600 + 1:02d}", f"NTGS 2022-002 Appendix 2 rows {c0 + 1}-{c0 + len(part)}", "ntgs_cryostratigraphic_intervals",
                       ["built by hpc/canada_adapter.py", "one cryostratigraphic_unit interval per Appendix 2 row; visible-ice class is the compilers' unified class"])
            mids = {k: add_method(b, src, k, v[1], code=v[0], description=v[2]) for k, v in NTGS_METHODS.items()}
            for k, r in part:
                site_id = T2.get(r, "boreholeid")
                rowno = T2.rowno[k]
                if site_id not in sites:
                    C.skip("Appendix 2 row", 1, f"borehole {site_id} not in the Metadata Location sheet")
                    continue
                fid = sites[site_id][0]
                mat, ast = T2.get(r, "materials"), T2.get(r, "astm")
                top, bot = fnum(T2.get(r, "topdepth")), fnum(T2.get(r, "bottomdepth"))
                crs, vi, fz = T2.get(r, "cryostructures"), T2.get(r, "visibleice"), T2.get(r, "frozen")
                nr = nrc.lookup(crs) if crs else None
                iid = ids.stable("int", fid, "ith_cryo", rowno)
                loc = f"{T2.name}: row Borehole ID={site_id} #{rowno}"
                interval = {"interval_id": iid, "sf_id": fid, "interval_kind": "cryostratigraphic_unit", "label_as_given": mat or None,
                            "description_as_given": None, "cryostructure_code": nr["code"] if nr else None, "cryostructure_as_given": crs or None,
                            "ice_description_scheme": NRC_SCHEME if crs else None, "ice_description_as_given": crs or None,
                            "host_material_code": ntgs_host(mat, ast if ast and ast != "NA" else None),
                            "texture_as_given": f"ASTM {ast}" if ast and ast != "NA" else None,
                            "frozen_state": {"yes": "frozen", "no": "unfrozen"}.get(fz.lower()), "source_id": src, "source_locator": loc,
                            "note": "; ".join(x for x in (
                                f"Reinterpreted = {T2.get(r, 'reinterpreted')}: " + ("material description revised from grain-size analyses" if T2.get(r, "reinterpreted").lower() == "yes" else "as logged"),
                                nr["note"] if nr else None) if x)[:1900]}
                b.add("interval", interval)
                C.counts["cryostratigraphic_intervals"] += 1
                a2_iv[fid].append({"top": top, "bot": bot, "mat": mat, "astm": ast, "frozen": fz, "row": rowno, "iid": iid, "site": site_id})
                if top is not None and add_depth(b, src, interval_id=iid, top=top, bottom=bot):
                    C.counts["interval_positions"] += 1
                elif top is not None and bot is not None:
                    b.qc("interval", iid, "position_order", f"Top depth {top} > Bottom depth {bot} (m, as given): no position row loaded")
                    C.flags["interval_top_gt_bottom"] += 1
                if vi and vi != "NA":
                    m = add_measurement(
                        b, src, subj=("interval_id", iid), var="visible_ice_class", given="Visible ice (unified classification: " + "; ".join(NTGS_VI_CLASSES) + ")",
                        raw=vi, unit="class", locator=f'{T2.name}: column "{T2.header_of("visibleice")}"', loc=loc, occ=None, method=mids["visual"],
                        derived=1, derivation="unified visible-ice class derived by the NTGS compilers from the loggers' visible-ice estimates and cryostructure codes "
                                              "(OR 2022-002 report 'Ground ice classification' and Appendix 4 Table A4.3); a class label, not a percentage",
                        note="categorical class as given (value_text); class limits in the variable_as_given text")
                    if m:
                        C.counts["measurements_visible_ice_content_class"] += 1
                        rn.consider_spot(comp, (m["measurement_id"], str(P["a2"]), "xlsx", rowno, T2.header_of("visibleice"), vi, "FinalITHProcessedData"))
                elif vi == "NA":
                    C.counts["visible_ice_class_NA_not_loaded_as_value"] += 1
            rn.load(comp, f"{comp}_appendix2_{c0 // 600 + 1:02d}", b)
    unfrozen = ntgs_unfrozen_holes(a2_iv)
    C.extra["sc_wholly_unfrozen_holes_appendix2"] = {v[0]["site"]: unfrozen[k] for k, v in a2_iv.items() if k in unfrozen}
    return {"iv": a2_iv, "unfrozen": unfrozen}


NTGS_UNFROZEN_BELOW_M = 2.0      # (source-complete review, 2026-10-27) a hole logged unfrozen (Frozen = No) on every interval to deeper than this is out of scope
NTGS_ICE_WORDS = re.compile(r"\bice\b|(?<!un)frozen|(?<![A-Za-z])(?:Nbn|Nbe|Nb|Nf|Vx|Vc|Vr|Vs|Vu)(?![A-Za-z])", re.I)


def ntgs_unfrozen_holes(a2_iv):
    """(source-complete review, 2026-10-27, repository_006) {fid: text} of the holes whose Appendix 2 intervals all say Frozen = No ('NA = recorded as unfrozen' in the
    visible-ice class) and reach deeper than 2 m: no frozen record, unfrozen ground below the active layer (309-16, 309-18, 309-49 12.2 m,
    174-17 4.6 m; 2.45-1-10 2.7 m is rescued by its log, see ntgs_template_site)."""
    out = {}
    for fid, ivs in a2_iv.items():
        if not ivs or any((iv["frozen"] or "").strip().lower() != "no" for iv in ivs):
            continue
        deep = max((iv["bot"] for iv in ivs if iv["bot"] is not None), default=None)
        if deep is not None and deep > NTGS_UNFROZEN_BELOW_M:
            out[fid] = f"Appendix 2 gives Frozen = No on all {len(ivs)} intervals, 0-{deep:g} m"
    return out


def ntgs_interval_at(ivs, top, bot):
    """ (source-complete review, 2026-10-27) the Appendix 2 intervals of a hole that contain a sample depth (top, bottom or None)."""
    if top is None:
        return []
    b1 = bot if bot is not None and bot >= top else top
    return [iv for iv in ivs if iv["top"] is not None and iv["bot"] is not None and iv["top"] - 1e-6 <= top and b1 <= iv["bot"] + 1e-6]


def ntgs_material_from_log(ivs, sd_units):
    """(source-complete review, 2026-10-27, repository_006) (material, rule) for a sample without a USC from the logged interval(s) that contain it: the Appendix 2
    'Materials' (Ice -> MAT_ICE, Organics -> MAT_ORG, Rock -> MAT_ROCK, a soil class -> MAT_SED), else the first word of the raw Soil Description
    (ICE, PEAT / ORGANICS / TOPSOIL, ROCK / MUDSTONE / SHALE / bedrock words), or None when nothing or disagreeing intervals contain it.
    sd_units: [(top, bottom, description)] of the raw Soil Description rows containing the sample."""
    mats = {ntgs_host(iv["mat"]) for iv in ivs if iv["mat"]}
    if len(mats) == 1:
        m = mats.pop()
        given = "; ".join(f"{iv['top']:g}-{iv['bot']:g} m Materials '{iv['mat']}'" + (f" (ASTM {iv['astm']})" if iv["astm"] else "") for iv in ivs)
        return m, f"no USC on the sample record; Appendix 2 interval {given} contains the sample depth (SC 2026-10-27)"
    if ivs:
        return None
    words = set()
    for _t, _b, d in sd_units:
        w = (re.match(r"\s*([A-Za-z]+)", d or "") or [None, ""])[1].upper()
        words.add("MAT_ICE" if w == "ICE" else "MAT_ORG" if w in ("PEAT", "ORGANICS", "ORGANIC", "TOPSOIL") else
                  "MAT_ROCK" if w in ("ROCK", "MUDSTONE", "SHALE", "BEDROCK", "SANDSTONE", "SILTSTONE", "CLAYSTONE") else "MAT_SED")
    if len(words) == 1 and words != {"MAT_SED"}:
        return words.pop(), ("no USC on the sample record and no Appendix 2 interval; raw Soil Description " + "; ".join(
            f"{t:g}-{b:g} m '{(d or '')[:60]}'" for t, b, d in sd_units) + " contains the sample depth (SC 2026-10-27)")
    return None


def ntgs_template_tables(path):
    sh = ntgs_xlsx(None, path)
    T = {}
    for name, key in (("Sample Record", "sr"), ("Test Results", "tr"), ("Soil Description", "sd"), ("Samples Drilled", "dr"), ("Permafrost", "pf")):
        if name in sh:
            T[key] = Table.from_sheet(path, name, sh[name])
    return T


def ntgs22_raw(rn, C, src, path, sites, a2=None, aliases=None):
    """One NTGS template workbook of the 2022-002 download (raw data of one project). a2: ntgs22_appendices() result; aliases: raw Site ID ->
    Metadata Site ID matched by UTM (source-complete review, 2026-10-27)."""
    aliases = aliases or {}
    comp = "ntgs_2022_002"
    nrc = rn.nrc
    T = ntgs_template_tables(path)
    fn = path.name
    dry_cols = ntgs_dry_basis_columns(C, fn, T)
    by = {k: defaultdict(list) for k in T}
    for k, t in T.items():
        for n, r in enumerate(t.rows):
            sid = t.get(r, "siteid")
            if sid:
                by[k][sid].append((t.rowno[n], r))
    C.read[f"{fn}: Sample Record rows"] = sum(len(v) for v in by.get("sr", {}).values())
    C.read[f"{fn}: Test Results rows"] = sum(len(v) for v in by.get("tr", {}).values())
    C.read[f"{fn}: Soil Description rows"] = sum(len(v) for v in by.get("sd", {}).values())
    if "pf" in T:
        C.counts[f"{fn}: Permafrost sheet rows not loaded (ground-temperature readings, no ice values)"] += sum(len(v) for v in by["pf"].values())
    site_ids = sorted(set().union(*[set(v) for v in by.values()]))
    for c0 in range(0, len(site_ids), 120):
        part = site_ids[c0:c0 + 120]
        b = Bundle(f"{comp}_{slug(fn)[:40]}_{c0 // 120 + 1:02d}", f"NTGS 2022-002 raw data {fn} sites {c0 + 1}-{c0 + len(part)}", "ntgs_template_geotechnical",
                   ["built by hpc/canada_adapter.py", "NTGS geotechnical data template: moisture content has no stated mass basis; dry basis where the column's values exceed 100 % (R3-06)",
                    "values as given; suspected source errors flagged, never corrected"])
        mids = {k: add_method(b, src, k, v[1], code=v[0], description=v[2]) for k, v in NTGS_METHODS.items()}
        for site_id in part:
            alias = None
            if site_id not in sites and site_id in aliases:
                alias = aliases[site_id]                                  # (source-complete review, 2026-10-27) matched by UTM
                C.counts["raw_sites_matched_to_a_metadata_borehole_by_utm"] += 1
            elif site_id not in sites:
                C.skip("raw data site", 1, f"{site_id} ({fn}) not in the Metadata Location sheet")
                continue
            fid = sites[alias or site_id][0]
            ntgs_template_site(rn, b, C, src, comp, path, fn, T, by, site_id, fid, mids, nrc, dry_cols=dry_cols, a2=a2, alias=alias)
        rn.load(comp, f"{comp}_{slug(fn)[:40]}_{c0 // 120 + 1:02d}", b)


NTGS_DRY_ABOVE = 100.0          # (R3-06) a gravimetric water content above 100 % exists only on the dry-mass basis (wet basis <= 100 %)
NTGS_SOIL_WORD = re.compile(r"\b(silt|sand|clay|gravel|till|soil|cobbles?|boulders?|organics?|peat)\b", re.I)   # (verification round 6, 2026-10-29) soil named with the ice


def ntgs_ice_and_soil_sed(rule, wc):
    """(R6 2026-10-29, repository_434) the material rule text when a sample coded ice from its log unit is sediment, else None: the unit names soil
    with the ice ('ICE and SILT', a quoted unit text of the rule) and the sample's own moisture content wc is below 100 % of the dry mass (312-1-69:
    40 %): mostly sediment by mass (ice-rich), not ice."""
    if wc is None or wc >= NTGS_DRY_ABOVE or not any(NTGS_SOIL_WORD.search(q) for q in re.findall(r"'([^']*)'", rule or "")):
        return None
    return (rule + f"; but the unit names soil with the ice and the sample's own moisture content is {wc:g} % (< {NTGS_DRY_ABOVE:g} % of the "
                   "dry mass): ice-rich sediment, MAT_SED (R6 2026-10-29)")


def pin_gmc_dry_above_100(raw, tag):
    """(R6 2026-10-29, repository_302) (variable, note) for a PIN rip_geot_gmc value without a stated mass basis that exceeds 100 %: only the dry
    basis allows it (wet basis <= 100 %), as for NTGS (R3-06) and PANGAEA; else None (the value stays water_content_unspecified)."""
    x = fnum(raw)
    if x is None or x <= NTGS_DRY_ABOVE:
        return None
    return "water_content_gravimetric_dry", (f"mass basis not stated by the PIN layer or a report (origin {tag}); {raw} % exceeds 100 %, possible "
                                             "only per dry mass: dry basis (R6 2026-10-29)")


def ntgs_dry_basis_columns(C, fn, T):
    """(R3-06) Moisture columns of one NTGS template workbook whose own values prove the dry-mass basis: {header: evidence text}. The template
    says only 'Recorded in %'; OR 2022-002 cites ASTM D2216 (water content = mass of water / mass of solids). A column holding values above
    100 % cannot be on the wet basis, so the whole column (one laboratory's convention) is loaded as water_content_gravimetric_dry; a column
    without such a value stays water_content_unspecified."""
    out = {}
    t = T.get("tr")
    if t is None:
        return out
    for prefix in ("moisturecontent", "naturalmoisturecontent"):
        hdr = t.find(prefix)
        if not hdr:
            continue
        vals = [x for x in (fnum(t.get(r, hdr)) for r in t.rows) if x is not None]
        hi = [x for x in vals if x > NTGS_DRY_ABOVE]
        if hi:
            out[hdr] = (f"(R3-06) dry-mass basis established by the values: {len(hi)} of the {len(vals)} values of this column in {fn} exceed 100 % "
                        f"(max {max(hi):g} %), impossible on the wet basis; OR 2022-002 cites ASTM D2216 (water content = mass of water / mass of solids)")
            C.extra.setdefault("moisture_columns_dry_basis_by_values", {})[f"{fn}: {hdr}"] = f"{len(hi)} of {len(vals)} values > 100 %, max {max(hi):g}"
        else:
            C.extra.setdefault("moisture_columns_basis_unspecified", {})[f"{fn}: {hdr}"] = f"{len(vals)} values, none > 100 %"
    return out


def ntgs_template_site(rn, b, C, src, comp, path, fn, T, by, site_id, fid, mids, nrc, dry_cols=None, a2=None, alias=None):
    dry_cols = dry_cols or {}
    a2 = a2 or {}
    SR, TR, SD, DR = T.get("sr"), T.get("tr"), T.get("sd"), T.get("dr")
    ivs = a2.get("iv", {}).get(fid, [])
    sd_rows = []                                                  # (top, bottom, description + comment) of the raw Soil Description rows
    if SD is not None:
        sdl = by["sd"].get(site_id, [])
        for n, (_rn, r) in enumerate(sdl):
            t0, b0 = fnum(SD.get(r, "depthm")), fnum(SD.get(r, "bottomm"))
            if b0 is None and t0 is not None:
                b0 = next((fnum(SD.get(r2, "depthm")) for _, r2 in sdl[n + 1:n + 2]), None)
            sd_rows.append((t0, b0, (SD.get(r, "soildescription") + " " + SD.get(r, "soildescriptionadditionalcomments")).strip()))
    # (source-complete review, 2026-10-27, repository_006) a hole logged unfrozen throughout (Appendix 2) is out of scope, unless its own log names ice
    unfrozen = a2.get("unfrozen", {}).get(fid)
    if unfrozen and any(NTGS_ICE_WORDS.search(d) for _t, _b, d in sd_rows):
        C.counts["holes_unfrozen_in_appendix2_kept_their_log_names_ice"] += 1
        unfrozen = None
    scope_unfrozen = (f"[scope:out:other: borehole logged unfrozen throughout, no frozen record ({unfrozen}) (SC 2026-10-27)]" if unfrozen else None)
    samples = {}                                                  # key -> dict
    order = []

    def key_of(t, r):
        return (t.get(r, "depthm"), t.get(r, "bottomofsamplem"), t.get(r, "samplenumber"))

    for t, kind in ((SR, "sr"), (TR, "tr"), (DR, "dr")):
        if t is None:
            continue
        for rowno, r in by[kind].get(site_id, []):
            k = key_of(t, r)
            if k[0] == "" and k[1] == "":
                continue
            if k not in samples:
                samples[k] = {}
                order.append(k)
            samples[k][kind] = (t, rowno, r)
    for k in order:
        d = samples[k]
        top, bot = fnum(k[0]), fnum(k[1])
        sid = ids.stable("smp", fid, "ntgs", k[0], k[1], k[2])
        usc = ""
        if "sr" in d:
            usc = d["sr"][0].get(d["sr"][2], "usc")
        if not usc and "tr" in d:
            usc = d["tr"][0].get(d["tr"][2], "usc")
        mat, rule = usc_material(usc)
        civ = ntgs_interval_at(ivs, top, bot)
        if not usc:
            sdu = [x for x in sd_rows if top is not None and x[0] is not None and x[1] is not None and x[0] - 1e-6 <= top
                   and (bot if bot is not None and bot >= top else top) <= x[1] + 1e-6]
            lm = ntgs_material_from_log(civ, sdu)
            if lm:
                mat, rule = lm
                C.counts[f"samples_without_usc_material_from_log_{mat}"] += 1
            if mat == "MAT_ICE" and "tr" in d:
                wc = next((fnum(TR.get(d["tr"][2], h)) for h in (TR.find("moisturecontent"), TR.find("naturalmoisturecontent")) if h
                           and fnum(TR.get(d["tr"][2], h)) is not None), None)
                sed_ = ntgs_ice_and_soil_sed(rule, wc)                      # (R6 2026-10-29, repository_434) 'ICE and SILT' at 40 % moisture
                if sed_:
                    mat, rule = "MAT_SED", sed_
                    C.counts["samples_ice_and_soil_unit_low_moisture_mat_sed"] += 1
        if mat == "MAT_ORG" and "tr" in d and TR.find("organics"):
            om = fnum(TR.get(d["tr"][2], TR.find("organics")))
            if om is not None and om < material_cut.ORG_OM_PCT:
                # (decision I 2026-10-27; cut of 2026-11-04) organic matter below 30 %, the equivalent of 17 % organic C: not organic soil material
                mat, rule = "MAT_SED", rule + (f"; Organics (%) {om:g} < {material_cut.ORG_OM_PCT:g}: below the organic-matter equivalent of "
                                               f"{material_cut.ORG_OC_PCT:g} % organic C, so MAT_SED ({material_cut.CUT_REF}; PI I 2026-10-27)")
                C.counts["samples_org_to_sed_by_the_organic_cut"] += 1
        stype = d["sr"][0].get(d["sr"][2], "sampletype") if "sr" in d else ""
        dev_code = {"CC": "crrel_core", "D": "grab_engineering"}.get(stype.upper())
        dev_given = f"Sample Type {stype}: {NTGS_SAMPLE_TYPES.get(stype.upper(), 'code not in the template legend')}" if stype else None
        if "dr" in d and d["dr"][0].get(d["dr"][2], "drillingmethod"):
            dev_given = (dev_given + "; " if dev_given else "") + f"Samples Drilled: {d['dr'][0].get(d['dr'][2], 'drillingmethod')}"
        sample = {"sample_id": sid, "label": f"{site_id} #{k[2] or k[0]}", "sf_id": fid,
                  "sample_kind": "core_section" if stype.upper() in ("C", "CC", "HQ", "NQ") else "field_sample", "material_type_code": mat,
                  "material_as_given": usc or None, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                  "collection_device_code": dev_code, "collection_device_as_given": dev_given,
                  "note": f"material: {rule} (adapter rule); sample key = Site ID + Depth + Bottom of Sample + Sample Number of the template sheets"
                          + (f"; raw Site ID '{site_id}' is in no Metadata row; its UTM equals that of Metadata borehole '{alias}' (SC 2026-10-27)" if alias else "")
                          + (f"; {scope_unfrozen}" if scope_unfrozen else "")}
        fz = {(iv["frozen"] or "").strip().lower() for iv in civ}
        if len(fz) == 1 and fz <= {"yes", "no"}:
            # (decision A 2026-10-27) Appendix 2 'Frozen' of the interval(s) containing the sample
            set_frozen(sample, {"yes": "frozen", "no": "unfrozen"}[fz.pop()], "Appendix 2 Frozen = " + "; ".join(
                f"{iv['frozen']} ({iv['top']:g}-{iv['bot']:g} m)" for iv in civ))
            C.counts[f"samples_frozen_state_{sample['frozen_state']}"] += 1
        if scope_unfrozen:
            C.counts["samples_in_wholly_unfrozen_holes_tagged_out_of_scope"] += 1
        b.add("sample", sample)
        C.counts["samples"] += 1
        # one occurrence per template sheet row the sample appears in (Sample Record, Test Results, Samples Drilled): a measurement is linked
        # to the occurrence of the sheet its value was read from, so the cell can be found from the database alone
        occs = {}
        for kind in ("sr", "tr", "dr"):
            if kind in d:
                t, rowno, r = d[kind]
                occs[kind] = add_occurrence(b, src, "sample", sid, f"{fn} [{t.name}]: row Site ID={site_id} #{rowno}", label=k[2] or None,
                                            extra={t.name: t.verbatim(r, skip=("siteid",))})
        occ = occs["sr"] if "sr" in occs else occs["tr"] if "tr" in occs else occs["dr"]
        if top is not None or bot is not None:
            if add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
                C.counts["sample_positions"] += 1
            else:
                b.qc("sample", sid, "position_order", f"sample depth {k[0]} > bottom {k[1]} (m, as given): no position row loaded")
                C.flags["sample_top_gt_bottom"] += 1
        if "tr" in d:
            t, rowno, r = d["tr"]
            locrow = f"{fn} [{t.name}]: row Site ID={site_id} #{rowno}"
            fr = {}
            gv = {v: fnum(t.get(r, t.find(p))) if t.find(p) else None for p, v in (("gravel", "g"), ("sand", "s"), ("silt", "si"), ("clay", "cl"))}
            # (R3-01) the template names no sieve sizes: a proven silt + clay value is fines on the ASTM / USCS assumption (authors' decision 2026-10-23);
            # audit R4 (repository_446), 2026-10-24: gravel and sand become *_uscs on the same assumption (OR 2022-002 p. 9-10: materials classed
            # by ASTM D2487-00, the USCS, and reclassified from these grain-size results)
            grain = grain_classes(gv["g"], gv["s"], gv["si"], gv["cl"], scheme="unknown", fines_assumed=True)
            for prefix, var, unit, note in NTGS_TR_VARS:
                base_var = var                                                      # fr is keyed on the variable before the grain classes
                hdr = t.find(prefix)
                raw = t.get(r, hdr) if hdr else ""
                if not raw:
                    continue
                pv = parse.parse_value(raw)
                if pv["value_num"] is None and pv["censoring"] == "none" and pv["value_low"] is None:
                    C.counts[f"not_a_result_{hdr}: {raw}"] += 1
                    C.skip(f"{t.name}:{hdr}", 1, "non-numeric text (not a result)")
                    continue
                flag, fnote, censor = of_flags(var, pv["value_num"], {"cap999": False})
                if var == "water_content_unspecified" and hdr in dry_cols:          # (R3-06) basis proven by the column's values
                    var = "water_content_gravimetric_dry"
                    C.counts["r3_moisture_unspecified_to_gravimetric_dry"] += 1
                    fnote = "; ".join(x for x in (dry_cols[hdr], fnote) if x)
                if var in grain and grain[var][0] != var:                           # (R3-01) silt + clay -> fines
                    fnote = "; ".join(x for x in (grain[var][1], fnote) if x)
                    C.counts[f"r3_{var}_to_{grain[var][0]}"] += 1
                    var = grain[var][0]
                elif var in grain and grain[var][2]:
                    fnote = "; ".join(x for x in (grain[var][1], fnote) if x)
                    flag = "questionable"
                    C.flags[f"r3_{var}_single_fine_class_questionable"] += 1
                mkey = {"ice_content_unspecified": "moisture", "water_content_unspecified": "moisture", "water_content_gravimetric_dry": "moisture",
                        "bulk_density_unspecified": "density", "liquid_limit": "atterberg", "plastic_limit": "atterberg", "salinity": None}.get(var, "grain")
                if var == "salinity":
                    fnote = "; ".join(x for x in ("(SC 2026-10-27; PI 2026-10-28) unit printed '%' but values reach 59.1 (W14103137 1-10, "
                                                  "YARC03097 1.2-59.1): read as ppt, the unit is inferred", fnote) if x)
                m = add_measurement(b, src, subj=("sample_id", sid), var=var, given=f"{hdr} (NTGS template; {note})", raw=raw, unit=unit,
                                    locator=f'{fn} [{t.name}]: column "{hdr}"', loc=locrow, occ=occs["tr"], method=mids[mkey] if mkey else None, flag=flag,
                                    note="; ".join(x for x in (note if var in ("ice_content_unspecified", "water_content_unspecified", "bulk_density_unspecified") else None, fnote) if x) or None,
                                    censor=censor)
                if m:
                    C.counts[f"measurements_{var}"] += 1
                    fr[base_var] = pv["value_num"]
                    rn.consider_spot(comp, (m["measurement_id"], str(path), "xlsx", rowno, hdr, raw, t.name))
            vals = [fr.get(v) for v in ("gravel_fraction", "sand_fraction", "silt_fraction", "clay_fraction")]
            if all(v is not None for v in vals) and abs(sum(vals) - 100) > 5:
                C.flags["grain_size_fractions_sum_not_100"] += 1
                b.qc("sample", sid, "grain_size_sum", f"gravel+sand+silt+clay = {sum(vals):.1f} % (the template asks for 100); values kept as given")
            for prefix in NTGS_TR_VERBATIM:
                hdr = t.find(prefix)
                if hdr and t.get(r, hdr):
                    C.kept_verbatim[f"{t.name}: {hdr}"] += 1
    # ---- soil description -> lithological intervals, ice code / visible ice % from the comment ----
    if SD is not None:
        rows = by["sd"].get(site_id, [])
        for n, (rowno, r) in enumerate(rows):
            desc = SD.get(r, "soildescription")
            com = SD.get(r, "soildescriptionadditionalcomments")
            top, bot = fnum(SD.get(r, "depthm")), fnum(SD.get(r, "bottomm"))
            if not desc and not com:
                continue
            derived_bottom = False
            if bot is None and top is not None:
                nxt = next((fnum(SD.get(r2, "depthm")) for _, r2 in rows[n + 1:n + 2]), None)
                if nxt is not None and nxt > top:
                    bot, derived_bottom = nxt, True
            m_usc = re.search(r"\(([A-Z]{1,2}(?:-[A-Z]{1,2})?)\)\s*\.?\s*$", desc)
            usc = m_usc.group(1) if m_usc else None
            ic = ntgs_parse_ice_comment(nrc, com)
            iid = ids.stable("int", fid, "ntgs_soil", fn, rowno)
            loc = f"{fn} [{SD.name}]: row Site ID={site_id} #{rowno}"
            nr = ic["nrc"] if ic else None
            interval = {"interval_id": iid, "sf_id": fid, "interval_kind": "lithological_unit", "label_as_given": None,
                        "description_as_given": (desc + (f" | {com}" if com and not ic else "")) or None,
                        "host_material_code": ntgs_host("", usc) if usc else ("MAT_ICE" if desc.strip().upper().startswith("ICE") else None),
                        "texture_as_given": f"USC {usc}" if usc else None,
                        "cryostructure_code": nr["code"] if nr else None, "cryostructure_as_given": ic["text"] if ic and nr else None,
                        "ice_description_scheme": NRC_SCHEME if nr else None, "ice_description_as_given": ic["text"] if ic else None,
                        "frozen_state": nr["frozen_state"] if nr else None, "source_id": src, "source_locator": loc,
                        "note": "; ".join(x for x in ("unit of the template sheet Soil Description", nr["note"] if nr else None,
                                                      "visible-ice percentage read from the comment" if ic and ic["pct"] else None) if x)[:1900]}
            b.add("interval", interval)
            C.counts["soil_description_intervals"] += 1
            if top is not None and add_depth(b, src, interval_id=iid, top=top, bottom=bot, basis="derived" if derived_bottom else "as_given",
                                              derivation="bottom = top of the next unit (Bottom blank in the source)" if derived_bottom else None):
                C.counts["soil_description_positions"] += 1
            elif top is not None and bot is not None:
                b.qc("interval", iid, "position_order", f"soil description depth {top} > bottom {bot} (m, as given): no position row loaded")
            if ic:
                C.counts["ice_comments_parsed"] += 1
                if ic["pct"]:
                    hdr = SD.header_of("soildescriptionadditionalcomments")
                    m = add_measurement(b, src, subj=("interval_id", iid), var="visible_ice_content",
                                        given=f"{hdr}: visible-ice estimate in the comment '{com}'", raw=ic["pct"], unit="%",
                                        locator=f'{fn} [{SD.name}]: column "{hdr}"', loc=loc, occ=None, method=mids["visual"],
                                        note=f"percentage taken from the comment text '{com}' (NTGS OR 2022-002: percentages next to Nf/Nbn/Nbe/V symbols are visible-ice estimates)")
                    if m:
                        C.counts["measurements_visible_ice_content"] += 1
            elif com:
                C.counts["soil_comments_kept_as_description"] += 1


def load_ntgs8652(rn):
    """NWT Open Report 2019-012 = GSC Open File 8652, Appendix G workbook: locations, installation, site conditions, Sentinel lab data."""
    comp = "ntgs_of8652"
    C = rn.ctx(comp)
    path = RAW / "ntgs_of8652" / NTGS19_APPG
    if not path.exists():
        raise FileNotFoundError(f"{path} not found (run hpc/fetch_canada.py)")
    C.notes += [
        "Appendix G sheets Location, Installation and Site Conditions give 781 boreholes: boreholes that the OR 2022-002 adapter already built (same Site ID) "
        "get an occurrence of these rows, the others are created here",
        "Sentinel -- Lab Data (the NTGS Sentinel Program laboratory sheet): moisture content is given on BOTH bases and the column labels say which. The "
        "workbook legend defines '[dry basis]' as moisture mass / total mass and '[wet basis]' as moisture mass / dried mass, i.e. the labels and the "
        "legend formulas contradict each other. The adapter recomputes both from the sheet's own masses for every row: the column LABELS are right "
        "(dry basis = moisture mass / dried-sample mass, can exceed 100 %). Loaded as water_content_gravimetric_dry and _wet",
        "not loaded: the TetraTech sheets (the same geotechnical logs as the OR 2022-002 raw data workbooks of projects W14103137-01 and YARC03097-01, "
        "loaded from there), Sentinel -- Pre-Lab Data (core segment masses), Appendices A-F, H, I (Word documents, pile installation forms)"]
    sh = ntgs_xlsx(rn, path)
    src = add_source(
        rn, comp, "src:ntgs:2019-012", "10.4095/321869",
        "Ensom, T.; Morse, P.D.; Kokelj, S.V.; MacDonald, E.; Young, J.; Tank, S.; Subedi, R.; Grozic, E.; Castagner, A. (2020): Permafrost "
        "geotechnical borehole data synthesis: 2013-2017 Inuvik-Tuktoyaktuk region, Northwest Territories. Northwest Territories Geological Survey, "
        "NWT Open Report 2019-012 = Geological Survey of Canada, Open File 8652, 79 p., geotechnical data and appendices. https://doi.org/10.4095/321869",
        2020, "OGL-Canada-2.0", NTGS19_NOTE, path,
        "Permafrost geotechnical borehole data (ground temperature sites, Sentinel Program ice-rich permafrost cores: moisture content on dry and wet basis). "
        "Appendix G (geotechnical data compilation workbook) of the open file zip. The brief's DOI 10.4095/325869 does not resolve; the DOI of this "
        "publication is 10.4095/321869 (Crossref).", handle="https://ostrnrcan-dostrncan.canada.ca/handle/1845/140736", shape_note="(NTGS OR 2019-012 Appendix G)")
    if not src:
        C.notes.append("source bundle rejected: not loaded")
        return
    C.extra["source_id"] = src
    L = Table.from_sheet(path, "Location", sh["Location"])
    Ins = Table.from_sheet(path, "Installation", sh["Installation"])
    SC = Table.from_sheet(path, "Site Conditions", sh["Site Conditions"])
    ins = {Ins.get(r, "siteid"): (Ins.rowno[k], r) for k, r in enumerate(Ins.rows) if Ins.get(r, "siteid")}
    swap_dates = day_first_serial_column([Ins.get(r, "dateofdrilling") for r in Ins.rows])        # (R3-06) False here: real serials too
    C.extra["date_of_drilling_serials_day_month_exchanged"] = swap_dates
    scd = {SC.get(r, "siteid"): (SC.rowno[k], r) for k, r in enumerate(SC.rows) if SC.get(r, "siteid")}
    rows = [(L.rowno[k], r) for k, r in enumerate(L.rows) if L.get(r, "siteid")]
    C.read["location_rows"] = len(rows)
    cand = {L.get(r, "siteid"): ids.stable("sf", "ntgs_ith", ntgs_key(L.get(r, "siteid"))) for _, r in rows}
    exists = existing_ids(rn.con, "sampling_feature", "sf_id", sorted(cand.values())) | (set(cand.values()) & rn.known["sampling_feature"])
    sites = NtgsSites()
    for c0 in range(0, len(rows), 300):
        part = rows[c0:c0 + 300]
        b = Bundle(f"{comp}_sites_{c0 // 300 + 1:02d}", f"NTGS OR 2019-012 Appendix G boreholes {c0 + 1}-{c0 + len(part)}", "ntgs_appendix_g_sites",
                   ["built by hpc/canada_adapter.py", "occurrence of each Appendix G row on the borehole (created here if the OR 2022-002 adapter did not build it)"])
        for rowno, r in part:
            site_id = L.get(r, "siteid")
            fid = cand[site_id]
            ir = ins.get(site_id, (None, None))[1]
            sr = scd.get(site_id, (None, None))[1]
            extra = {"Location": L.verbatim(r, skip=("siteid",))}
            if ir is not None:
                extra["Installation"] = Ins.verbatim(ir, skip=("siteid",))
            if sr is not None:
                extra["Site Conditions"] = SC.verbatim(sr, skip=("siteid",))
            lat_s, lon_s = L.get(r, "latitude"), L.get(r, "longitude")
            if fid not in exists:
                depth = fnum(Ins.get(ir, "boreholedepthm")) if ir is not None else None
                date = swapped_serial_date(Ins.get(ir, "dateofdrilling"), swap_dates)[0] if ir is not None else None
                el = fnum(SC.get(sr, "elevationm")) if sr is not None else None
                res = ntgs_site_sf(site_id=site_id, lat_s=lat_s, lon_s=lon_s, comp="ntgs_ith",
                                   note_bits=["NTGS OR 2019-012 Appendix G borehole (Inuvik-Tuktoyaktuk region)",
                                              f"geographic reference as given: {L.get(r, 'geographicreference') or 'blank'}",
                                              "positioning method not stated; radius 10 m is the project's floor convention for coordinates given to 4+ decimals"],
                                   extra_crs=f"{L.get(r, 'geodeticdatum') or 'datum not stated'} decimal degrees as printed (Location sheet)", depth=depth, date=date,
                                   method=(Ins.get(ir, "drillingmethod") or None) if ir is not None else None, elev=el,
                                   elev_note=(SC.get(sr, "additionalcomments") or None) if el is not None else None)
                if res is None:
                    C.skip("Location row", 1, f"no usable lat/lon for {site_id}")
                    continue
                b.add("site", res["site"])
                b.add("sampling_feature", res["sf"])
                C.counts["boreholes_created_here"] += 1
                rn.sf_xy[fid] = (res["lat"], res["lon"])
            else:
                C.counts["boreholes_already_built_from_or_2022_002"] += 1
            add_occurrence(b, src, "sampling_feature", fid, f"Location: row Site ID={site_id} #{rowno}", label=site_id, lat=lat_s or None, lon=lon_s or None,
                           date=Ins.get(ir, "dateofdrilling") if ir is not None else None, extra=extra)
            sites.add(site_id, fid)
            C.counts["boreholes"] += 1
        rn.load(comp, f"{comp}_sites_{c0 // 300 + 1:02d}", b)
    # ---- Sentinel lab data ----
    SL = Table.from_sheet(path, "Sentinel -- Lab Data", sh["Sentinel -- Lab Data"])
    SP = Table.from_sheet(path, "Sentinel -- Pre-Lab Data", sh["Sentinel -- Pre-Lab Data"])
    C.read["sentinel_lab_rows"] = len(SL.rows)
    C.counts["sentinel_pre_lab_rows_not_loaded"] = len(SP.rows)
    hd, hw = SL.find("moisturecontentdrybasis"), SL.find("moisturecontentwetbasis")
    hwet, hdry, hbk = SL.find("totalwetmass"), SL.find("totaldrymass"), SL.find("beakermass")
    b = Bundle(f"{comp}_sentinel", "NTGS Sentinel Program laboratory data (OR 2019-012 Appendix G)", "ntgs_sentinel_lab",
               ["built by hpc/canada_adapter.py", "moisture content on both mass bases; labels verified by recomputation from the sheet's masses"])
    mids = {k: add_method(b, src, k, v[1], code=v[0], description=v[2]) for k, v in NTGS_METHODS.items() if k in ("oven",)}
    check = Counter()
    for k, r in enumerate(SL.rows):
        rowno = SL.rowno[k]
        site_id, samp = SL.get(r, "siteid"), SL.get(r, "sampleid")
        if site_id not in sites:
            C.skip("Sentinel lab row", 1, f"site {site_id} not in the Location sheet")
            continue
        fid = sites[site_id]
        sid = ids.stable("smp", fid, "ntgs_sentinel", samp)
        stype = SL.get(r, "sampletype")
        top, bot = fnum(SL.get(r, "fromm")), fnum(SL.get(r, "tom"))
        ir = ins.get(site_id, (None, None))[1]
        date = swapped_serial_date(Ins.get(ir, "dateofdrilling"), swap_dates)[0] if ir is not None else None
        mat = "MAT_CORE" if stype == "C" else "MAT_SED"
        b.add("sample", {"sample_id": sid, "label": samp, "sf_id": fid, "sample_kind": "core_section" if stype == "C" else "field_sample", "material_type_code": mat,
                         "material_as_given": f"Sample Type {stype}: " + {"C": "Cored", "A": "Augered"}.get(stype, "as given"),
                         "physical_status": "unknown", "existence_evidence": "listed_in_dataset", "collection_date": date,
                         "collection_device_as_given": (Ins.get(ir, "drillingmethod") or None) if ir is not None else None,
                         "note": "Sentinel Program sample: " + ("frozen core segment (MAT_CORE: sediment and ice undivided)" if stype == "C" else "augered material, disturbed")
                                 + "; collection_date = date of drilling of the borehole (Installation sheet)"})
        occ = add_occurrence(b, src, "sample", sid, f"{SL.name}: row SampleID={samp} #{rowno}", label=samp,
                             extra=SL.verbatim(r, skip=("siteid",)))
        C.counts["sentinel_samples"] += 1
        if top is not None and add_depth(b, src, sample_id=sid, top=top, bottom=bot, occ=occ):
            C.counts["sample_positions"] += 1
        wet, dry, bk = fnum(SL.get(r, hwet)), fnum(SL.get(r, hdry)), fnum(SL.get(r, hbk))
        for hdr, var in ((hd, "water_content_gravimetric_dry"), (hw, "water_content_gravimetric_wet")):
            raw = SL.get(r, hdr)
            if not raw:
                continue
            x = fnum(raw)
            calc, note = None, None
            if None not in (wet, dry, bk) and dry > bk and wet > bk:
                calc = (wet - dry) / ((dry - bk) if var.endswith("dry") else (wet - bk)) * 100
                agree = x is not None and abs(calc - x) <= max(0.05, 0.001 * abs(x))
                check[f"{var}_recomputed_agrees" if agree else f"{var}_recomputed_DISAGREES"] += 1
                note = (f"basis stated by the column label and verified: recomputed {calc:.4f} % from the sheet's masses "
                        f"({'moisture mass / dried-sample mass' if var.endswith('dry') else 'moisture mass / wet-sample mass'}); the workbook legend text for this column is the opposite formula"
                        if agree else f"recomputed {calc:.4f} % from the sheet's masses does NOT agree with the value given; value kept as given")
                flag = "unchecked" if agree else "questionable"
            else:
                check[f"{var}_masses_incomplete_not_recomputed"] += 1
                note, flag = "basis from the column label; masses incomplete, not recomputed", "unchecked"
            m = add_measurement(b, src, subj=("sample_id", sid), var=var, given=hdr, raw=raw, unit="%", locator=f'{SL.name}: column "{hdr}"',
                                loc=f"{SL.name}: row SampleID={samp} #{rowno}", occ=occ, method=mids["oven"], flag=flag, note=note)
            if m:
                C.counts[f"measurements_{var}"] += 1
                rn.consider_spot(comp, (m["measurement_id"], str(path), "xlsx", rowno, hdr, raw, SL.name))
    C.extra["moisture_basis_recomputation"] = dict(check)
    rn.load(comp, f"{comp}_sentinel", b)
    # the TetraTech sheets are not loaded: show, from the files, that the OR 2022-002 raw workbooks hold the same rows
    if "TetraTech Basic" in sh:
        TB = Table.from_sheet(path, "TetraTech Basic", sh["TetraTech Basic"])
        loose = lambda sid: NtgsSites._loose(ntgs_key(sid))
        tb = {(loose(TB.get(r, "siteid")), TB.get(r, "depth"), TB.get(r, "bottomofsample"), TB.get(r, "samplenumber")): TB.get(r, "moisturecontent") for r in TB.rows}
        cmp = Counter()
        for wb in sorted((RAW / "ntgs_2022_002" / "Raw data").glob("*.xlsx")):
            T = ntgs_template_tables(wb)
            if "tr" not in T:
                continue
            t = T["tr"]
            hdr = t.find("moisturecontent")
            for r in t.rows:
                if not t.get(r, "siteid") or len(t.get(r, "siteid")) > 60:
                    continue
                k = (loose(t.get(r, "siteid")), t.get(r, "depthm"), t.get(r, "bottomofsamplem"), t.get(r, "samplenumber"))
                if k in tb:
                    cmp["raw_rows_found_in_tetratech_sheet"] += 1
                    cmp["moisture_equal" if tb[k] == t.get(r, hdr) else "moisture_differs"] += 1
                else:
                    cmp["raw_rows_not_in_tetratech_sheet"] += 1
        cmp["tetratech_basic_rows"] = len(TB.rows)
        C.extra["tetratech_basic_vs_or_2022_002_raw_data"] = dict(cmp)


def recon_ntgs2022(rn):
    """Source rows against the database, recomputed from the workbooks."""
    C = rn.ctx("ntgs_2022_002")
    sid = C.extra.get("source_id")
    if not sid:
        return None
    q = lambda s, *p: rn.con.execute(s, p).fetchone()[0]
    base = RAW / "ntgs_2022_002"
    P = {k: base / v for k, v in NTGS22_PATHS.items()}
    out = {}
    meta = ntgs_xlsx(rn, P["meta"])
    L = Table.from_sheet(P["meta"], "Location", meta["Location"])
    locs = [r for r in L.rows if L.get(r, "siteid") and fnum(L.get(r, "latitudemandatory", "latitude")) is not None]
    sites = NtgsSites()
    for r in locs:
        sites.add(L.get(r, "siteid"), True)
    out["metadata_location_rows"] = _bal(len(locs), q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' AND source_locator LIKE 'Location:%'", sid),
                                         sum(s["count"] for s in C.skipped if s["what"] == "Location row"))
    for key, sheet, kindsql, skipname in (("a1", "BoreholeSummary566", "occurrence", "Appendix 1 row"), ("a3", "Landscape processing", "occurrence", "Appendix 3 row")):
        if P[key].exists():
            wb = ntgs_xlsx(rn, P[key])
            T = Table.from_sheet(P[key], sheet, wb[sheet])
            n_in = sum(1 for r in T.rows if T.get(r, "boreholeid") in sites)
            out[f"{sheet}_rows"] = _bal(len(T.rows), q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND source_locator LIKE ?", sid, sheet + ":%"), len(T.rows) - n_in)
    if P["a2"].exists():
        wb = ntgs_xlsx(rn, P["a2"])
        T = Table.from_sheet(P["a2"], "FinalITHProcessedData", wb["FinalITHProcessedData"])
        n_in = sum(1 for r in T.rows if T.get(r, "boreholeid") in sites)
        out["appendix2_rows_vs_cryostratigraphic_unit_intervals"] = _bal(
            len(T.rows), q("SELECT COUNT(*) FROM interval WHERE source_id=? AND interval_kind='cryostratigraphic_unit' AND source_locator LIKE 'FinalITHProcessedData:%'",
                           sid), len(T.rows) - n_in)
        vi = sum(1 for r in T.rows if T.get(r, "boreholeid") in sites and T.get(r, "visibleice") not in ("", "NA"))
        out["appendix2_visible_ice_class_values"] = _bal(vi + sum(1 for r in T.rows if T.get(r, "boreholeid") not in sites and T.get(r, "visibleice") not in ("", "NA")),
                                                         q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND source_locator LIKE 'FinalITHProcessedData:%'", sid),
                                                         sum(1 for r in T.rows if T.get(r, "boreholeid") not in sites and T.get(r, "visibleice") not in ("", "NA")))
    aliases = C.extra.get("sc_raw_sites_matched_by_utm", {})       # (source-complete review, 2026-10-27) raw sites matched to a Metadata borehole by UTM
    ins = lambda x: x in sites or x in aliases
    for wb_path in sorted((base / "Raw data").glob("*.xlsx")):
        T = ntgs_template_tables(wb_path)
        fn = wb_path.name
        if "sd" in T:
            n_rows = sum(1 for r in T["sd"].rows if T["sd"].get(r, "siteid") and (T["sd"].get(r, "soildescription") or T["sd"].get(r, "soildescriptionadditionalcomments")))
            n_in = sum(1 for r in T["sd"].rows if ins(T["sd"].get(r, "siteid")) and (T["sd"].get(r, "soildescription") or T["sd"].get(r, "soildescriptionadditionalcomments")))
            out[f"{fn} [Soil Description] rows"] = _bal(n_rows, q("SELECT COUNT(*) FROM interval WHERE source_id=? AND interval_kind='lithological_unit' AND source_locator LIKE ?",
                                                                  sid, f"{fn} [Soil Description]:%"), n_rows - n_in)
        for kind in ("sr", "tr", "dr"):                           # every keyed sheet row has its own sample occurrence
            if kind in T:
                t = T[kind]
                keyed = [r for r in t.rows if t.get(r, "siteid") and (t.get(r, "depthm") or t.get(r, "bottomofsamplem"))]
                n_in = sum(1 for r in keyed if ins(t.get(r, "siteid")))
                out[f"{fn} [{t.name}] rows vs sample occurrences"] = _bal(
                    len(keyed), q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sample' AND source_locator LIKE ?",
                                  sid, f"{fn} [{t.name}]: row Site ID=%"), len(keyed) - n_in)
        if "tr" in T:
            t = T["tr"]
            for prefix, var, unit, note in NTGS_TR_VARS:
                hdr = t.find(prefix)
                if not hdr:
                    continue
                cells = [r for r in t.rows if t.get(r, "siteid") and loadable(t.get(r, hdr), var)]
                if not cells:
                    continue
                # a cell is loaded when its row has a depth (a sample key) and its site is in the Metadata
                load_ok = sum(1 for r in cells if ins(t.get(r, "siteid")) and (t.get(r, "depthm") or t.get(r, "bottomofsamplem")))
                n_db = q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND source_locator=?", sid, f'{fn} [{t.name}]: column "{hdr}"')
                out[f'{fn} [{t.name}]: column "{hdr}"'] = _bal(len(cells), n_db, len(cells) - load_ok)
    return out


def recon_ntgs8652(rn):
    C = rn.ctx("ntgs_of8652")
    sid = C.extra.get("source_id")
    if not sid:
        return None
    q = lambda s, *p: rn.con.execute(s, p).fetchone()[0]
    path = RAW / "ntgs_of8652" / NTGS19_APPG
    sh = ntgs_xlsx(rn, path)
    L = Table.from_sheet(path, "Location", sh["Location"])
    SL = Table.from_sheet(path, "Sentinel -- Lab Data", sh["Sentinel -- Lab Data"])
    sites = NtgsSites()
    for r in L.rows:
        if L.get(r, "siteid"):
            sites.add(L.get(r, "siteid"), True)
    out = {"location_rows": _bal(len([r for r in L.rows if L.get(r, "siteid")]),
                                 q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' AND source_locator LIKE 'Location:%'", sid),
                                 sum(s["count"] for s in C.skipped if s["what"] == "Location row")),
           "sentinel_lab_rows_vs_samples": _bal(len(SL.rows), q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sample'", sid),
                                                sum(1 for r in SL.rows if SL.get(r, "siteid") not in sites))}
    for hdr in (SL.find("moisturecontentdrybasis"), SL.find("moisturecontentwetbasis")):
        cells = sum(1 for r in SL.rows if SL.get(r, hdr))
        out[f'{SL.name}: column "{hdr}"'] = _bal(cells, q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND source_locator=?", sid, f'{SL.name}: column "{hdr}"'),
                                                 sum(1 for r in SL.rows if SL.get(r, hdr) and SL.get(r, "siteid") not in sites))
    return out


# ================================================================================================================
# 4. Nordicana D (Centre d'etudes nordiques): landing pages and, if present, a layout probe of the data zips
# ================================================================================================================
def nordicana_landing(path):
    """Facts read from a Nordicana D landing page: JSON-LD metadata (DOI, title, version, licence, citation) and the download links."""
    t = path.read_text(encoding="utf-8", errors="replace")
    out = {"file": path.name}
    m = re.search(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', t, re.S | re.I)
    if m:
        try:
            d = json.loads(m.group(1))
            out.update({"name": re.sub(r"<[^>]+>", "", d.get("name", "")), "doi": d.get("identifier", [None])[0] if isinstance(d.get("identifier"), list) else d.get("identifier"),
                        "version": d.get("version"), "licence_url": d.get("license"), "date_published": d.get("datePublished"),
                        "temporal_coverage": d.get("temporalCoverage"), "citation": re.sub(r"<[^>]+>", "", d.get("citation", ""))})
        except ValueError:
            out["json_ld"] = "unreadable"
    out["download_ids"] = sorted(set(re.findall(r"/en/download\?id=(\d+)", t)))
    out["data_files_named_on_page"] = sorted(set(re.findall(r"File:\s*(?:<[^>]+>\s*)*([\w.\-]+\.zip)", t)))
    return out


def load_nordicana(rn):
    comp = "nordicana"
    C = rn.ctx(comp)
    base = RAW / "nordicana"
    pages = sorted(base.glob("*_landing.html"))
    C.extra["landing_pages"] = [nordicana_landing(p) for p in pages]
    zips = sorted(base.glob("*/*.zip"))
    C.read["data_zips_present"] = len(zips)
    if not zips:
        C.notes += ["no Nordicana D data zip is present: the download page asks the user to accept the terms of use before a file is served, and the "
                    "fetch script never accepts them by itself. Run hpc/fetch_canada.py --accept-nordicana-terms --only nordicana after the PI has read "
                    "https://nordicana.cen.ulaval.ca/en/terms-of-use and the CEN data policy. Nothing is loaded.",
                    "the file formats inside the zips are UNVERIFIED (not opened)"]
        return
    layouts = {}
    for zp in zips:
        z = zipfile.ZipFile(zp)
        for info in z.infolist():
            if info.is_dir() or not re.search(r"\.(csv|txt|tsv|xlsx?|dat)$", info.filename, re.I):
                continue
            entry = {"bytes": info.file_size}
            if info.file_size > 200_000_000:
                entry["note"] = "not probed (over 200 MB)"
            elif re.search(r"\.xlsx$", info.filename, re.I):
                sh = read_xlsx(z.read(info))
                entry["sheets"] = {n: {"rows": len(r), "first_rows": [[c[:40] for c in row[:25]] for row in r[:3]]} for n, r in sh.items()}
            elif re.search(r"\.xls$", info.filename, re.I):
                entry["note"] = "legacy .xls not parsed"
            else:
                text = decode(z.read(info)[:2_000_000])
                lines = text.splitlines()
                delim = max((",", "\t", ";"), key=lambda d: lines[0].count(d) if lines else 0)
                entry.update({"delimiter": delim, "header": [h.strip() for h in lines[0].split(delim)][:60] if lines else [],
                              "first_rows": [l.split(delim)[:25] for l in lines[1:4]], "lines_probed": len(lines)})
            layouts[f"{zp.parent.name}/{zp.name}!{info.filename}"] = entry
    C.extra["layout_probe"] = layouts
    C.notes.append("layout probed only: no Nordicana D record is loaded until a person has checked the layouts in extra.layout_probe (columns, units, "
                   "depth convention, ice/sediment/air basis) and the mapping has been written")


# ================================================================================================================
# reconciliation, spot checks, main
# ================================================================================================================
def loadable(raw, var):
    """True when a source cell would be loaded as a measurement value by the Open File code (number, range, censored value,
    or a plasticity code)."""
    raw = (raw or "").strip()
    if not raw:
        return False
    pv = parse.parse_value(raw)
    x = pv["value_num"]
    if x is not None and (x in OF_MISSING_CODES or (x < 0 and var in OF_NONNEGATIVE)):
        return False                                              # audit R4 (HC049): not stored, see measurement_block
    return x is not None or pv["censoring"] != "none" or pv["value_low"] is not None or \
        (var == "plastic_limit" and raw.upper() in ("N", "NS", "S", "SM", "M", "MH", "H"))


def recon_of(rn, key):
    """Source rows against rows found in the database, recomputed from the tables (not from loader counters)."""
    cfg = dict(OF[key], key=key)
    con, sid = rn.con, rn.ctx(cfg["comp"]).extra.get("source_id")
    if not sid:
        return None
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    T, _ = of_load_tables(cfg, RAW)
    tL = T["location"]
    # only rows whose locator names a table of this adapter count: a source row that an earlier script created for the same DOI is not ours
    loaded_bh = {r[0] for r in con.execute("SELECT label_as_given FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' "
                                           "AND source_locator LIKE ?", (sid, tL.name + ": row %"))}
    seq_cnt = of_samples_index(T, key)
    out = {}
    n_loc = len(tL.rows)
    out["boreholes"] = _bal(n_loc, q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE source_id=? AND entity_kind='sampling_feature' "
                                     "AND source_locator LIKE ?", sid, tL.name + ": row %"), n_loc - len(loaded_bh))
    tS = T["sample"]
    smp_loaded = sum(1 for r in tS.rows if tS.get(r, "borehole") in loaded_bh)
    out["sample_rows"] = _bal(len(tS.rows), q("SELECT COUNT(*) FROM occurrence WHERE source_id=? AND entity_kind='sample' AND source_locator LIKE ?",
                                              sid, tS.name + ":%"), len(tS.rows) - smp_loaded)
    tI = T.get("ground_ice")
    if tI is not None:
        exp = sum(1 for r in tI.rows if tI.get(r, "borehole") in loaded_bh and (tI.get(r, "perice") or tI.get(r, "excessmc") or tI.get(r, "gricedes") or tI.get(r, "icecomments")))
        empty = sum(1 for r in tI.rows if not (tI.get(r, "perice") or tI.get(r, "excessmc") or tI.get(r, "gricedes") or tI.get(r, "icecomments")))
        out["ground_ice_rows"] = _bal(len(tI.rows), q("SELECT COUNT(*) FROM interval WHERE source_id=? AND interval_kind='ice_description' "
                                                      "AND source_locator LIKE ?", sid, tI.name + ": row %"), len(tI.rows) - exp)
        out["ground_ice_rows"]["of_which_skipped_empty_records"] = empty
    tSo = T.get("soil")
    if tSo is not None:
        exp = sum(1 for r in tSo.rows if tSo.get(r, "borehole") in loaded_bh and tSo.get(r, "usc").lower() != "bottom")
        out["soil_rows"] = _bal(len(tSo.rows), q("SELECT COUNT(*) FROM interval WHERE source_id=? AND interval_kind='lithological_unit' "
                                                 "AND source_locator LIKE ?", sid, tSo.name + ": row %"), len(tSo.rows) - exp)
    for table, varlist in ((T.get("geot"), GEOT_VARS), (T.get("strength"), STRENGTH_VARS)):
        if table is None:
            continue
        for cols, var, unit, mkey, defn in varlist:
            cname = next((c for c in cols if table.has(c)), None)
            if cname is None:
                continue
            hdr = table.header_of(cname)
            cells = attach = 0
            for r in table.rows:
                if loadable(table.get(r, cname), var):
                    cells += 1
                    bh, seq = table.get(r, "borehole"), table.get(r, "recordseq", "record")
                    # (source-complete review, 2026-10-27) an OF 4924 record without a Sample row gets a sample of its own (sample_for)
                    if bh in loaded_bh and (seq_cnt[(bh, seq)] == 1 or (key == "of4924" and seq_cnt[(bh, seq)] == 0)):
                        attach += 1
            n_db = q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND source_locator=?", sid, f'{table.name}: column "{hdr}"')
            e = _bal(cells, n_db, cells - attach)
            e["variable"] = var
            out[f'{table.name}: column "{hdr}"'] = e
    return out


def _bal(source_rows, in_db, skipped):
    return {"source_rows": source_rows, "in_database": in_db, "skipped": skipped, "balanced": source_rows == in_db + skipped}


def read_cell(path, kind, row_no, header, sheet=None):
    """Independent re-read of one source cell (plain csv module / own xlsx reader), for the post-load spot checks."""
    if kind == "tab":
        rows = [r for r in csv.reader(io.StringIO(decode(Path(path).read_bytes())), delimiter="\t")]
        hdr = [h.strip() for h in rows[0]]
        body = [r for r in rows[1:] if any(c.strip() for c in r)]
        r = body[row_no - 1]
        j = hdr.index(header)
        bhj = next((k for k, h in enumerate(hdr) if canon(h) == "borehole"), None)
        sqj = next((k for k, h in enumerate(hdr) if canon(h) in ("recordseq", "record")), None)
        return {"cell": r[j].strip(), "borehole": r[bhj].strip() if bhj is not None else None,
                "seq": r[sqj].strip() if sqj is not None else None}
    if kind == "gpkg":
        return verify_gpkg_cell(path, row_no, header)
    if kind == "xlsx":
        rows = read_xlsx(Path(path).read_bytes())[sheet]
        hdr = [re.sub(r"\s+", " ", str(h)).strip() for h in rows[0 if sheet != "FinalITHProcessedData" else 0]]
        r = rows[row_no - 1]
        j = hdr.index(header)
        bhj = next((k for k, h in enumerate(hdr) if canon(h) in ("siteid", "boreholeid")), None)
        return {"cell": str(r[j]).strip() if j < len(r) else "", "borehole": str(r[bhj]).strip() if bhj is not None and bhj < len(r) else None,
                "seq": None}
    raise ValueError(kind)


def verify_spots(rn):
    out = {}
    for comp, recs in rn.spot.items():
        res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
        for mid, path, kind, row_no, header, raw, *rest in recs:
            res["checked"] += 1
            try:
                m = rn.con.execute("SELECT value_as_given, unit_as_given, variable_code, sample_id, interval_id, source_locator "
                                   "FROM measurement WHERE measurement_id=?", (mid,)).fetchone()
                if m is None:
                    res["failed"].append({"measurement_id": mid, "problem": "not in database"})
                    continue
                f = read_cell(path, kind, row_no, header, rest[0] if rest else None)
                sf = rn.con.execute("SELECT f.label_as_given FROM sampling_feature f WHERE f.sf_id = COALESCE("
                                    "(SELECT sf_id FROM sample WHERE sample_id=?), (SELECT sf_id FROM interval WHERE interval_id=?))",
                                    (m[3], m[4])).fetchone()
                lab = rn.con.execute("SELECT label FROM sample WHERE sample_id=?", (m[3],)).fetchone() if m[3] else None
                def same_bh(a, b_):                     # NTGS spells one Site ID several ways (see ntgs_key)
                    if a == b_:
                        return True
                    if not comp.startswith("ntgs"):
                        return False
                    ka, kb = ntgs_key(a), ntgs_key(b_)
                    return ka == kb or NtgsSites._loose(ka) == NtgsSites._loose(kb) or kb.endswith(ka) or ka.endswith(kb)
                ok = m[0] == f["cell"] and (f["borehole"] is None or (sf and same_bh(sf[0], f["borehole"]))) and \
                    (lab is None or f["seq"] is None or lab[0].endswith(f"#{f['seq']}"))
                if ok:
                    res["passed"] += 1
                else:
                    res["failed"].append({"measurement_id": mid, "db_value": m[0], "file_cell": f["cell"], "db_borehole": sf[0] if sf else None,
                                          "file_borehole": f["borehole"], "db_sample_label": lab[0] if lab else None, "file_record_seq": f["seq"]})
                res["examples"].append({"file": Path(path).name, "row": row_no, "column": header, "file_cell": f["cell"],
                                        "database_value": m[0], "unit": m[1], "variable": m[2], "borehole": f["borehole"],
                                        "record_seq": f["seq"]})
            except Exception as e:                                 # a re-read problem is a failed check, not a crash
                res["failed"].append({"measurement_id": mid, "problem": f"{type(e).__name__}: {e}"[:300]})
        out[comp] = res
    return out


ICE_CONTENT_VARS = ("ice_content_gravimetric", "ice_content_unspecified", "ice_content_volumetric", "excess_ice_content", "visible_ice_content",
                    "water_content_unspecified", "visible_ice_class",
                    "intrasedimentary_ice_content", "water_content_gravimetric_dry", "water_content_gravimetric_wet")      # as dashboard/count_compilation.py


def per_source_counts(con, sid):
    """Counts of one source straight from the database (what the authors asked for: counts per source)."""
    q = lambda sql, *p: con.execute(sql, p).fetchone()[0]
    ph = ",".join("?" * len(ICE_CONTENT_VARS))
    prof = f"""SELECT COUNT(DISTINCT COALESCE(s.sf_id, i.sf_id, m.sf_id)) FROM measurement m LEFT JOIN sample s ON s.sample_id = m.sample_id
               LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)
               WHERE m.aggregate_id IS NULL AND m.source_id = ? AND m.variable_code IN ({ph})"""
    return {
        "sampling_features_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
        "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
        "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
        "intervals_by_kind": dict(con.execute("SELECT interval_kind, COUNT(*) FROM interval WHERE source_id=? GROUP BY 1", (sid,)).fetchall()),
        "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
        "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
        "measurements_by_variable": dict(con.execute("SELECT variable_code, COUNT(*) FROM measurement WHERE source_id=? GROUP BY 1 ORDER BY 2 DESC", (sid,)).fetchall()),
        "ice_content_measurements": q(f"SELECT COUNT(*) FROM measurement WHERE source_id=? AND aggregate_id IS NULL AND variable_code IN ({ph})", sid, *ICE_CONTENT_VARS),
        "ice_content_profiles_sampling_features_with_a_value": q(prof, sid, *ICE_CONTENT_VARS),
        "measurements_with_method": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND method_id IS NOT NULL", sid),
        "measurements_flagged_questionable": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND qc_flag='questionable'", sid),
        "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid)}


def manifest_check(raw):
    """Do the files under $DATA/raw/canada match the sha256 of the fetch manifest?"""
    mp = Path(raw) / "manifest.csv"
    if not mp.exists():
        return {"manifest": "not found: inputs not verified against fetch_canada.py's manifest"}
    rows = list(csv.DictReader(open(mp, encoding="utf-8", newline="")))
    bad = []
    for r in rows:
        p = Path(raw) / r["source_id"] / r["file"]
        if not p.exists():
            bad.append(f"{r['source_id']}/{r['file']}: missing")
        elif digest(p, "sha256") != r["sha256"]:
            bad.append(f"{r['source_id']}/{r['file']}: sha256 differs from the manifest")
    return {"manifest_rows": len(rows), "files_matching_the_manifest": len(rows) - len(bad), "problems": bad}


SOURCE_GROUPS = {}          # filled below: group -> [(comp, function, recon function or None)]


def build_groups():
    SOURCE_GROUPS.clear()
    SOURCE_GROUPS["gsc_of"] = [("gsc_of6041", lambda rn: load_of(rn, "of6041"), lambda rn: recon_of(rn, "of6041")),
                               ("gsc_of6677", lambda rn: load_of(rn, "of6677"), lambda rn: recon_of(rn, "of6677")),
                               ("gsc_of4924", lambda rn: load_of(rn, "of4924"), lambda rn: recon_of(rn, "of4924"))]
    SOURCE_GROUPS["ntgs"] = [("ntgs_2022_002", load_ntgs2022, recon_ntgs2022), ("ntgs_of8652", load_ntgs8652, recon_ntgs8652)]
    SOURCE_GROUPS["pin"] = [("pin", load_pin, recon_pin)]            # after the Open Files: their boreholes already exist
    SOURCE_GROUPS["nordicana"] = [("nordicana", load_nordicana, None)]


def main():
    global LIMIT, RAW, BUNDLES, CHUNK
    build_groups()
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list of: " + ",".join(SOURCE_GROUPS))
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--summary", default=str(OUT / "summary_canada.json"))
    ap.add_argument("--raw", default=str(RAW), help="directory written by hpc/fetch_canada.py")
    ap.add_argument("--limit", type=int, default=0, help="first N boreholes of each Open File (smoke tests only)")
    ap.add_argument("--chunk", type=int, default=CHUNK, help="boreholes per bundle")
    a = ap.parse_args()
    LIMIT, RAW, CHUNK, db, t0 = a.limit, Path(a.raw), a.chunk, Path(a.db), time.time()
    chosen = [g for g in (a.only.split(",") if a.only else SOURCE_GROUPS) if g]
    assert all(g in SOURCE_GROUPS for g in chosen), f"--only takes {list(SOURCE_GROUPS)}"
    for p in (BUNDLES, db.parent, Path(a.summary).parent):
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
    missing = [(slot, c) for slot, codes in USED_CODES.items() for c in codes if c not in vocab.get(slot, set())]
    if missing:
        sys.exit(f"vocabulary terms missing in nomenclature/vocab: {missing}")
    known = {t: set() for t in validator.PK}                    # filled lazily: Runner.load asks the database per bundle
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    rn = Runner(con, known, vocab)
    if not rn.nrc.loaded:
        sys.exit(f"NRC crosswalks not found under {XW}")
    if "gsc_of" in chosen or "pin" in chosen:
        prepare_pin_xy(rn)
    failed, groups_run = {}, []
    for g in chosen:
        for comp, fn, _rec in SOURCE_GROUPS[g]:
            t1 = time.time()
            try:
                fn(rn)
            except Exception as e:                              # missing or changed input: log and carry on with the next
                import traceback
                failed[comp] = f"{type(e).__name__}: {e}"[:600]
                print(traceback.format_exc()[-1500:], flush=True)
            groups_run.append(comp)
            print(comp, "done" if comp not in failed else "FAILED " + failed[comp], f"{time.time() - t1:.0f} s",
                  dict(rn.stats[comp]["loaded"]), flush=True)
    loader.finalize(con)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    summary = {"run": {"database": str(db), "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": LIMIT,
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"), "seconds": round(time.time() - t0),
                       "build_failed": failed, "raw_dir": str(RAW), "pyproj": (f"{pyproj.__version__} / PROJ {pyproj.proj_version_str}" if pyproj else "not installed"),
                       "conventions_for_pi_sign_off": {
                           "unknown_location_radius_m": UNKNOWN_RADIUS_M,
                           "of4924_loc_prec_classes": "radius = upper bound of the stated class (50/100/200/500/1000 m); code 0, blank, 6 (>1000 m) -> uncertainty_unknown with the convention radius",
                           "of6041_gps_radius_m": 10.0, "of6677_and_pin_floor_radius_m": 10.0,
                           "of6041_datum": "NAD27 by PI decision 2026-10-13 (the report states NAD83; the PIN positions fit NAD27: 222 m apart as NAD83, median 5.9 m as NAD27)",
                           "elevation_uncertainty": "half the contour interval where the elevation was read from a map"}},
               "sources": {}, "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in
                                            ("site", "sampling_feature", "interval", "sample", "aggregate", "measurement", "occurrence",
                                             "position", "method", "source", "source_citation", "qc_issue")}}
    comps = [c for g in chosen for c, _f, _r in SOURCE_GROUPS[g]]
    recs = {c: r for g in chosen for c, _f, r in SOURCE_GROUPS[g]}
    for comp in comps:
        st, C = rn.stats[comp], rn.ctxs.get(comp) or Ctx(comp)
        sid = C.extra.get("source_id")
        try:
            recon = recs[comp](rn) if recs.get(comp) and sid else None
        except Exception as e:
            recon = {"error": f"{type(e).__name__}: {e}"[:300]}
        summary["sources"][comp] = {
            "source_id": sid, "build_failed": failed.get(comp), "rows_read": dict(C.read), "loaded_this_run": dict(st["loaded"]),
            "already_in_db_dropped": dict(st["already_in_db"]),
            "bundles": {"loaded": st["bundles_loaded"], "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
            "rejected": st["rejected"], "measurements_by_variable": dict(st["measurements_by_variable"]), "skipped": C.skipped,
            "columns_kept_verbatim_not_loaded_as_measurements": dict(C.kept_verbatim), "flags_on_loaded_rows": dict(C.flags),
            "counts": dict(C.counts), "notes": C.notes, "extra": C.extra,
            "in_database_for_this_source": ({
                "sampling_features_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
                "samples_with_occurrence": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", sid),
                "intervals": q("SELECT COUNT(*) FROM interval WHERE source_id=?", sid),
                "positions": q("SELECT COUNT(*) FROM position WHERE source_id=?", sid),
                "measurements": q("SELECT COUNT(*) FROM measurement WHERE source_id=?", sid),
                "measurements_with_method": q("SELECT COUNT(*) FROM measurement WHERE source_id=? AND method_id IS NOT NULL", sid),
                "occurrences": q("SELECT COUNT(*) FROM occurrence WHERE source_id=?", sid)} if sid else None),
            "reconciliation": recon}
    summary["spot_checks_values_reread_from_the_source_files"] = verify_spots(rn)
    for comp, c in summary["sources"].items():
        if c["source_id"]:
            c["counts_from_database"] = per_source_counts(con, c["source_id"])
    sids = [c["source_id"] for c in summary["sources"].values() if c["source_id"]]
    if sids:
        ph2 = ",".join("?" * len(sids))
        summary["all_canadian_sources_together"] = {
            "sampling_features": q(f"SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id IN ({ph2})", *sids),
            "samples": q(f"SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id IN ({ph2})", *sids),
            "measurements": q(f"SELECT COUNT(*) FROM measurement WHERE source_id IN ({ph2})", *sids),
            "ice_content_profiles_sampling_features_with_a_value": q(
                f"""SELECT COUNT(DISTINCT COALESCE(s.sf_id, i.sf_id, m.sf_id)) FROM measurement m LEFT JOIN sample s ON s.sample_id = m.sample_id
                    LEFT JOIN interval i ON i.interval_id = COALESCE(m.interval_id, s.interval_id)
                    WHERE m.aggregate_id IS NULL AND m.source_id IN ({ph2}) AND m.variable_code IN ({','.join('?' * len(ICE_CONTENT_VARS))})""",
                *sids, *ICE_CONTENT_VARS),
            "note": "ice-content profile = sampling feature with at least one measurement of an ice-content variable, counted as in dashboard/count_compilation.py"}
    unbalanced = [f"{c}: {k}" for c, v in summary["sources"].items() for k, e in (v["reconciliation"] or {}).items()
                  if isinstance(e, dict) and "balanced" in e and not e["balanced"]]
    summary["reconciliation_all_balanced"] = not unbalanced
    summary["reconciliation_unbalanced_items"] = unbalanced
    summary["run"]["inputs_checked_against_the_fetch_manifest"] = manifest_check(RAW)
    summary["run"]["rejected_bundles_total"] = sum(v["bundles"]["rejected"] for v in summary["sources"].values())
    Path(a.summary).write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    con.close()
    print(json.dumps({"db_counts": summary["db_counts"], "failed": failed, "seconds": summary["run"]["seconds"],
                      "bundles_rejected": {c: v["bundles"]["rejected"] for c, v in summary["sources"].items()},
                      "spot_checks": {c: [v["checked"], v["passed"]] for c, v in summary["spot_checks_values_reread_from_the_source_files"].items()}},
                     indent=1))
    problems = []                                               # what the authors asked to see: nothing failed, nothing rejected, everything balanced
    if failed:
        problems.append(f"source groups failed: {failed}")
    if summary["run"]["rejected_bundles_total"]:
        problems.append(f"{summary['run']['rejected_bundles_total']} bundles rejected (see sources.<name>.rejected)")
    if unbalanced:
        problems.append(f"unbalanced reconciliation items: {unbalanced}")
    bad_spots = {c: len(v["failed"]) for c, v in summary["spot_checks_values_reread_from_the_source_files"].items() if v["failed"]}
    if bad_spots:
        problems.append(f"spot checks failed: {bad_spots}")
    if summary["run"]["inputs_checked_against_the_fetch_manifest"].get("problems"):
        problems.append(f"input files differ from the fetch manifest: {summary['run']['inputs_checked_against_the_fetch_manifest']['problems']}")
    if problems:
        print("PROBLEMS (exit code 3, so that a job chained with --dependency=afterok does not start):\n  " + "\n  ".join(problems), flush=True)
        sys.exit(3)


if __name__ == "__main__":
    main()
