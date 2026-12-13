"""Parse the Wayback captures of the MSU tabular (massive) ground-ice database pages into CSV.

Source: harvest_grey_ru/data/msu_tabular_db/*.htm  (Streletskaya, Ukraintseva, Drozdov 2001, INTAS 97-0484, www.geogr.msu.ru/cryolithology/,
captured by web.archive.org 2001-2005; see harvest_grey_ru/repositories.md section 7).
  PointsCoord.htm            the list of points: point number, region, location, geographical coordinate as printed
  Data/PointList/<n>.htm     the reference sheet of one point: author, year, title, source, press, pages, key words, abstract / table /
                             figure links. Only point 140 (Yenisei mouth, Tab-Salya) was ever archived; the other 163 sheets, the
                             abstracts, the scanned tables and the figures are NOT in the Wayback.
Output (nothing is loaded into the database):
  harvest_grey_ru/msu_tabular_sites.csv        one row per point: point, region, location, coordinates_as_given, lat, lon, coord_parse,
                                               sheet_url_in_db, sheet_archived, n_references_archived, references_archived, key_words, note
  harvest_grey_ru/msu_tabular_references.csv   one row per archived reference (point 140): the 15 columns of the sheet, verbatim
Coordinates are parsed from '69*48 N / 155*30 W' style strings (degrees*minutes, optional seconds and decimal minutes); a string that does
not parse keeps lat/lon empty and coord_parse = 'unparsed', the verbatim string stays in coordinates_as_given.
Standard library only; run:  python hpc/parse_msu_tabular.py [--src DIR] [--out DIR]
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAPTURE_RE = re.compile(r"_(\d{14})\.htm$")


def read_html(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


class Tables(HTMLParser):
    """Rows of every <table>: a list of cells, each cell = (text, first href)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self._row, self._cell, self._href, self._in_td = [], None, [], "", False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "tr":
            self._row = []
        elif t in ("td", "th"):
            if self._row is None:                              # the 1990s HTML opens a data row with <TD> and only closes it with </TR>
                self._row = []
            self._cell, self._href, self._in_td = [], "", True
        elif t == "a" and self._in_td and not self._href:
            self._href = dict(attrs).get("href", "") or ""

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self._in_td:
            text = re.sub(r"\s+", " ", "".join(self._cell).replace("\xa0", " ")).strip()
            if self._row is not None:
                self._row.append((text, self._href))
            self._in_td = False
        elif t == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._in_td:
            self._cell.append(data)


def parse_coord(s):
    """'69*48 N / 155*30 W' | '71*19N/82*30E' | '64*47N/176*58 E' -> (lat, lon) or None."""
    t = s.upper().replace(",", ".").replace("°", "*").replace("'", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)?\s*(?:\*\s*(\d+(?:\.\d+)?))?\s*([NS])\s*/?\s*"
                  r"(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)?\s*(?:\*\s*(\d+(?:\.\d+)?))?\s*([EW])", t)
    if not m:
        return None
    def dd(d, mi, se, hem):
        v = float(d) + (float(mi) / 60 if mi else 0) + (float(se) / 3600 if se else 0)
        return -v if hem in "SW" else v
    lat, lon = dd(m.group(1), m.group(2), m.group(3), m.group(4)), dd(m.group(5), m.group(6), m.group(7), m.group(8))
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return round(lat, 4), round(lon, 4)


def latest(src, stem):
    files = sorted(Path(src).glob(f"*{stem}*"), key=lambda p: (CAPTURE_RE.search(p.name).group(1) if CAPTURE_RE.search(p.name) else ""))
    return files[-1] if files else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default=str(ROOT / "harvest_grey_ru" / "data" / "msu_tabular_db"))
    ap.add_argument("--out", default=str(ROOT / "harvest_grey_ru"))
    args = ap.parse_args()
    src, out = Path(args.src), Path(args.out)
    pc = latest(src, "pointscoord")
    if pc is None:
        sys.exit(f"no PointsCoord capture in {src}")
    t = Tables()
    t.feed(read_html(pc))
    pts = {}
    for row in t.rows:
        if len(row) < 4 or not re.fullmatch(r"\d+", row[0][0] or ""):
            continue
        n = int(row[0][0])
        pts[n] = {"point": n, "region": re.sub(r"\s+", " ", row[1][0]), "location": row[2][0], "coordinates_as_given": row[3][0],
                  "sheet_url_in_db": row[0][1].replace("\\", "/")}
    # reference sheets that were archived
    refs = []
    for f in sorted(src.glob("*pointlist*")):
        tt = Tables()
        tt.feed(read_html(f))
        head = None
        for row in tt.rows:
            cells = [c[0] for c in row]
            if cells and cells[0].lower() == "point":
                head = cells
                continue
            if head and len(cells) >= len(head) - 1 and re.fullmatch(r"\d+", cells[0] or ""):
                d = {h: v for h, v in zip(head, cells)}
                d["Abstract link"] = row[len(head) - 3][1].replace("\\", "/") if len(row) >= len(head) - 2 else ""
                d["capture"] = CAPTURE_RE.search(f.name).group(1) if CAPTURE_RE.search(f.name) else ""
                d["check"] = "" if re.fullmatch(r"\d{4}[a-z]?", d.get("Date of publication", "")) else                     "date cell is not a year: cells are verbatim, the source sheet itself puts the title in the Author cell and the source in the Date cell"
                refs.append(d)
    by_point = {}
    for d in refs:
        by_point.setdefault(int(d["Point"]), []).append(d)
    rows, bad = [], 0
    for n in sorted(pts):
        p = pts[n]
        c = parse_coord(p["coordinates_as_given"])
        bad += c is None
        r = by_point.get(n, [])
        rows.append({**p, "lat": "" if c is None else c[0], "lon": "" if c is None else c[1], "coord_parse": "ok" if c else "unparsed",
                     "sheet_archived": "yes" if r else "no", "n_references_archived": len(r),
                     "references_archived": " | ".join(f"{x.get('Author', '')} {x.get('Date of publication', '')}: {x.get('Title', '')}" for x in r),
                     "key_words": " | ".join(x.get("Key Words", "") for x in r),
                     "note": "" if r else "reference sheet not in the Wayback (404): references, abstracts, tables and figures of this point are lost"})
    for n in by_point:
        if n not in pts:                                      # a sheet for a point missing from the list: keep it visible
            r = by_point[n]
            rows.append({"point": n, "region": r[0].get("Region", ""), "location": r[0].get("Location", ""), "coordinates_as_given": r[0].get("Geogtaphical coordinate", ""),
                         "sheet_url_in_db": "", "lat": "", "lon": "", "coord_parse": "unparsed", "sheet_archived": "yes", "n_references_archived": len(r),
                         "references_archived": "", "key_words": "", "note": "point not in PointsCoord"})
    out.mkdir(parents=True, exist_ok=True)
    cols = ["point", "region", "location", "coordinates_as_given", "lat", "lon", "coord_parse", "sheet_url_in_db", "sheet_archived",
            "n_references_archived", "references_archived", "key_words", "note"]
    with open(out / "msu_tabular_sites.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    rcols = ["Point", "Region", "Location", "Referens number", "Author", "Date of publication", "Title", "Source", "Press", "Pages",
             "Geogtaphical coordinate", "Key Words", "Abstract", "Abstract link", "More information Tabl.", "More information Fig.", "capture", "check"]
    with open(out / "msu_tabular_references.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rcols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(refs)
    regions = {}
    for r in rows:
        regions[r["region"]] = regions.get(r["region"], 0) + 1
    print(f"points {len(rows)} (coordinates parsed {len(rows) - bad}, unparsed {bad}); sheets archived for {len(by_point)} point(s), "
          f"{len(refs)} reference rows; regions: {len(regions)}; capture used: {pc.name}")
    print("wrote", out / "msu_tabular_sites.csv", "and", out / "msu_tabular_references.csv")


if __name__ == "__main__":
    main()
