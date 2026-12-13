"""Build the real-string test corpus for the normaliser (raw_strings/test_corpus.csv).

Every string is copied verbatim from a source that was downloaded and read:
  * PANGAEA tab files in raw_strings/pangaea/ (descriptor columns of permafrost / ground-ice datasets only;
    sea-ice, marine-drilling, snowpit and lake-hydrography datasets are excluded by citation keywords)
  * Kanevskiy et al. Arctic Data Center CSVs (layer field)
  * GSC Open File 6041 'Ground Ice.txt' (GR_ICE_DES, ICE_COMMENTS) - read-only from schema/sources/
  * Pihlainen & Johnston 1963 example log (OCR text lines of Appendix A)
  * Shur, Kanevskiy et al. 2010 AKDOT report figure captions (list of figures)
  * Stephani et al. 2010 Table 3 cryofacies descriptions
  * Vtyurina 1974 (Russian adjectives preceding 'криотекстур*', incl. OCR misspellings)
  * GOST R 58325-2018 Table G.1/G.2 type names
  * IRYP v2 field-sites attribute 'stratigrap' and 'wedge_ice'

split = 'dev' for columns/sources whose values were inspected while the lexicon was written,
        'heldout' for columns that were NOT inspected before the lexicon was frozen (decided before writing it).
"""
import csv
import io
import os
import re
from collections import OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RAW = os.path.join(ROOT, "raw_strings")
SRCD = os.path.join(ROOT, "sources")
OF6041 = os.path.join(os.path.dirname(ROOT), "schema", "sources", "gsc_of6041", "txt", "Ground Ice.txt")

KEEP_CIT = re.compile(r"permafrost|ice wedge|ice-wedge|yedoma|ground ice|massive ice|cryostruct|cryotext|lithalsa|palsa|pingo|"
                      r"bykovsky|kurungnakh|lena|lyakhovsky|oyogos|batagay|duvanny|muostakh|herschel|mamontov|buor|sobo|"
                      r"thermokarst|ice complex|peatland|siberia|yakutia|kolyma|indigirka|taymyr|alaska|yukon|chukotka|"
                      r"tuktoyaktuk|mackenzie|sayan|polygon|frozen", re.I)
DROP_CIT = re.compile(r"sea[- ]ice|southern ocean|odp|iodp|ocean drilling|hole \d|crp-1|cape roberts|snowpit|snow pit|melt pond|"
                      r"polarstern|nutrients measured|hydrography measured|neumayer|dolomite|basalts|sulfides|lake ice station", re.I)

DEV_COLUMNS = {"Ice type", "Ground ice cryostructure", "Cryostructures", "Ice type (cryotexture)", "Cryostructures (Visual description)",
               "Sample comment (Ice description)", "Samp type", "Sample comment (Ice content and cryogenic fea...)", "Ground ice contact", "Material"}
HELDOUT_COLUMN_PAT = re.compile(r"^(Lithology|Sample comment|Soil comp|Description|Comment|Structure|Unit|Stratigraphy|Dated material|"
                                r"Maj comp|Soil hori|Soil type|Soil texture class|Bedding/banding|Fossils|Acce|Disturbance|Sample comment \(.*\)|"
                                r"Description \(.*\)|Comment \(.*\)|Structure \(.*\)|Unit \(.*\)|Soil comp \(.*\))", re.I)
SKIP_COLUMN_PAT = re.compile(r"Date/Time|Timestamp|Name \(original|Event|Description \((rare|few|common|abundant)\)|Neotoma|"
                             r"Color descr|Sample label|ID \(|Sample ID|ice station|thaw depth|snow depth", re.I)


def pangaea_rows():
    rows = []
    path = os.path.join(RAW, "pangaea_strings.csv")
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cit, col, val = r["dataset_citation"], r["column"], r["value"]
            if not KEEP_CIT.search(cit) or DROP_CIT.search(cit):
                continue
            if SKIP_COLUMN_PAT.search(col):
                continue
            if col in DEV_COLUMNS:
                split = "dev"
            elif HELDOUT_COLUMN_PAT.search(col):
                split = "heldout"
            else:
                continue
            hint = field_hint_for(col)
            rows.append(dict(source="PANGAEA", dataset=f"PANGAEA.{r['pangaea_id']}", column=col, raw=val, split=split, field_hint=hint))
    return rows


def field_hint_for(col):
    c = col.lower()
    if "cryostruct" in c or "cryotext" in c or "ground ice contact" in c:
        return "cryostructure"
    if c.startswith("ice type") or c.startswith("samp type") or "ice description" in c or c == "material" or "dated material" in c:
        return "ice_type"
    if "cryogenic" in c:
        return "description"
    if "ice content" in c:
        return "ice_content"
    return "description"


def adc_rows():
    out = []
    for fn, enc_ok in (("Jago_2018_Moisture_content.csv", "utf-8-sig"), ("DTLB_2019_Moisture_contents.csv", "cp1252")):
        p = os.path.join(RAW, "arcticdata", fn)
        if not os.path.exists(p):
            continue
        raw = open(p, "rb").read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        for r in csv.DictReader(io.StringIO(text)):
            v = (r.get("layer") or "").strip()
            if v:
                out.append(dict(source="ADC", dataset=fn, column="layer", raw=v, split="dev" if fn.startswith("Jago") else "heldout", field_hint="layer"))
    return out


def of6041_rows():
    out = []
    if not os.path.exists(OF6041):
        return out
    raw = open(OF6041, "rb").read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    for r in csv.DictReader(io.StringIO(text), delimiter="\t"):
        for col, hint in (("GR_ICE_DES", "nrc_code"), ("ICE_COMMENTS", "description")):
            v = (r.get(col) or "").strip()
            if v:
                out.append(dict(source="GSC_OF6041", dataset="GSC OF6041 Ground Ice.txt", column=col, raw=v, split="dev", field_hint=hint))
    return out


PJ1963_LOG = [  # verbatim OCR lines from sources/pihlainen_johnston_1963.txt Appendix A (typos are the OCR's)
    "Fro_n--no vlaibl. lea .eg., wen bonded-", "Hairline ice 18ns about 1 spacing in", "No ~bla lca . .gra- lJatlon, wan bondad",
    "loa with clay lnc.- loa _ft, cloudy, milky whita", "loa _ft, cloudy, milky whita", "THAWED", "Peat-.=etegory # 13--",
    "Grey cley. high pl_ticity.", "Light brown ellty fine sand",
]
AKDOT2010_CAPTIONS_PAT = re.compile(r"(?:Silt|silt|Organic silt|Ice-poor silt|Gravel|Gravelly sandy silt)[^,]*? with ([a-z \-/()]+?) cryostructure")
STE2010_T3 = [
    "Reworked ice-rich peat, silt and tephra. Wood chunks at 68-77 cm. Dominant cryostructure: lenticular and reticulate.",
    "Ice-rich peaty silt to silty peat. Dominant cryostructure: microlenticular, 10 mm thick ice lens at 140 cm.",
    "Ice-poor grey silt. Dominant cryostructure: porous invisible to visible, and sparse poorly developed microlenticular.",
    "Ice wedge lateral contact with silty peat. Dominant cryostructure in silty peat: microlenticular.",
    "Ice-rich peaty silt to silty peat. Dominant cryostructure: microlenticular to lenticular. Belt-like structures at 440 cm, 500-522 cm.",
    "Ice-rich diamicton (fine-grained matrix) with decimeters thick peatier diamicton layers increasing with depth. Dominant cryostructure: porous visible, lenticular and suspended.",
    "Wedge ice",
]
GOSTR_NAMES = ["Массивная", "Линзовидная", "Слоистая, волнистая", "Ячеистая, сетчатая", "Сложно сетчатая", "Корковая", "Порфировая, пятнистая",
               "Базальная", "Атакситовая", "Трещинная", "Трещинная расширенная", "Трещинно-жильная", "Пластово-трещинная"]


def literature_rows():
    out = [dict(source="PJ1963", dataset="PJ1963 App. A", column="log", raw=s, split="dev", field_hint="description") for s in PJ1963_LOG]
    p = os.path.join(SRCD, "akdot_2010.txt")
    if os.path.exists(p):
        seen = OrderedDict()
        for line in open(p, encoding="utf-8", errors="replace"):
            if line.startswith("Figure 5.") and "cryostructure" in line:
                s = re.sub(r"\s+", " ", line.split(".", 2)[-1]).strip()
                s = re.sub(r",\s*borehole.*$", "", s)
                seen[s] = 1
        out += [dict(source="SHUR2010", dataset="AKDOT FHWA-AK-RD-10-06 list of figures", column="caption", raw=s, split="dev", field_hint="description") for s in seen]
    out += [dict(source="STE2010", dataset="STE2010 Table 3", column="cryofacies description", raw=s, split="dev", field_hint="description") for s in STE2010_T3]
    out += [dict(source="GOSTR58325", dataset="GOST R 58325-2018 App. G", column="type", raw=s, split="dev", field_hint="cryostructure") for s in GOSTR_NAMES]
    p = os.path.join(SRCD, "vtyurina_1974.txt")
    if os.path.exists(p):
        s = open(p, encoding="utf-8", errors="replace").read().lower()
        adj = OrderedDict()
        for m in re.finditer(r"([а-яё\-]+(?:ая|ую|ой|ые))\s+(?:крио)?текстур", s):
            w = m.group(1)
            if w in ("криогенной", "криогенная", "криогенные", "криогенную", "такую", "другую", "этой", "такой", "такая", "первичной",
                     "первичная", "определенную", "оригинальная", "сходная", "распространенной", "признавая", "сложную"):
                continue
            adj[w] = adj.get(w, 0) + 1
        out += [dict(source="VTY1974", dataset="Vtyurina 1974 OCR", column="adjective before 'криотекстура'", raw=w, split="dev", field_hint="cryostructure")
                for w in adj]
    return out


def iryp_rows():
    out = []
    p = os.path.join(RAW, "iryp2", "iryp2_field_sites_text_values.csv")
    if not os.path.exists(p):
        return out
    for r in csv.DictReader(open(p, encoding="utf-8")):
        if r["field"] in ("stratigrap",):
            out.append(dict(source="IRYP2", dataset="IRYP v2 field_sites.dbf", column=r["field"], raw=r["value"], split="dev", field_hint="description"))
        if r["field"] in ("addition",):
            out.append(dict(source="IRYP2", dataset="IRYP v2 field_sites.dbf", column=r["field"], raw=r["value"], split="heldout", field_hint="description"))
    return out


def build(path=os.path.join(RAW, "test_corpus.csv")):
    rows = pangaea_rows() + adc_rows() + of6041_rows() + literature_rows() + iryp_rows()
    # distinct (raw, column) per source dataset family; keep first occurrence
    seen, uniq = set(), []
    for r in rows:
        key = (r["source"], r["column"], r["raw"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    for i, r in enumerate(uniq):
        r["id"] = f"S{i:05d}"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "split", "source", "dataset", "column", "field_hint", "raw"])
        w.writeheader()
        for r in uniq:
            w.writerow({k: r[k] for k in w.fieldnames})
    return uniq


if __name__ == "__main__":
    rows = build()
    from collections import Counter
    print(len(rows), Counter(r["split"] for r in rows), Counter(r["source"] for r in rows))
