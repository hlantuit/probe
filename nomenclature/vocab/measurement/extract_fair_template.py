"""Extract the controlled lists of the GFZ/FAIR WISH 'FAIR SAMPLES Template v2.0' (read-only copy in
schema/sources/standards/ids/FAIRWISH_FAIR_SAMPLES_Template_v2.0.xlsx) to CSV:
  Methods sheet, column B 'Collection method' (SESAR categories); the sheet says 'Methods not included
     in the vocabulary source above are highlighted in green' -> green font (FF00B050) = FAIR-template
     addition, black = from https://www.geosamples.org/vocabularies/collection-method
  SampleType sheet (ODM2 sampling-feature / specimen types, with definition + URI)
  SiteType sheet ('not yet part of the IGSN schema' per the sheet)
Outputs: sources/loader_sources/fair_collection_methods.csv, fair_sample_types.csv, fair_site_types.csv
"""
import csv
from pathlib import Path
import openpyxl
H = Path(__file__).parent
X = H.parents[2] / "schema" / "sources" / "standards" / "ids" / "FAIRWISH_FAIR_SAMPLES_Template_v2.0.xlsx"
O = H / "sources" / "loader_sources"
wb = openpyxl.load_workbook(X, data_only=True)

ws = wb["Methods"]
rows = []
for r in range(8, ws.max_row + 1):
    c = ws.cell(row=r, column=2)
    if c.value is None:
        continue
    col = c.font.color.rgb if (c.font and c.font.color is not None and c.font.color.type == "rgb") else ""
    rows.append({"collection_method": str(c.value).strip(), "row": r, "font_rgb": col,
                 "in_sesar_source": "no (green = FAIR-template addition)" if col == "FF00B050" else "yes"})
with open(O / "fair_collection_methods.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
print("collection methods", len(rows), "green", sum(1 for x in rows if x["font_rgb"] == "FF00B050"))

def table(sheet, first_row, cols, fn):
    ws = wb[sheet]; out = []
    for r in range(first_row, ws.max_row + 1):
        vals = [ws.cell(row=r, column=c).value for c in cols]
        if vals[0] is None or str(vals[0]).startswith("Source"):
            continue
        out.append(dict(zip(["term", "definition", "uri"][:len(cols)], [("" if v is None else str(v).strip()) for v in vals])))
    with open(O / fn, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys())); w.writeheader(); w.writerows(out)
    print(sheet, len(out))
# header rows: SampleType header 'Sample type | Definition | Value URI' at row 6 -> data from row 7 (columns B,C,D)
for sheet, cols, fn in [("SampleType", [2, 3, 4], "fair_sample_types.csv"), ("SiteType", [2, 3], "fair_site_types.csv")]:
    ws = wb[sheet]
    hdr = next(r for r in range(1, 12) if str(ws.cell(row=r, column=2).value or "").lower() in ("sample type", "site type"))
    table(sheet, hdr + 1, cols, fn)
