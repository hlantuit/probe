"""Which downloaded GSC Open Files carry the ASCII table-set layout of OF 4924 / 6041 / 6677, and do their headers fit what hpc/canada_adapter.py reads?

Reads (no network, standard library + pymupdf for the report text):
  reference  $DATA/raw/canada/gsc_of4924 | gsc_of6041 | gsc_of6677   (the three sets the adapter loads today, written by hpc/fetch_canada.py)
  candidates every folder under $DATA/raw/gsc/<id>/ that holds a Location*.txt and a Sample*.txt (written by hpc/fetch_gsc.py download)
For each table of a candidate (Location, Sample, Ground Ice, Basic Geotechnical, Soil, Strength, Who, Miscellaneous, Site Description, Geochemical, Comments, Metatable):
the header as printed, the rows, and the columns (canonical names as in canada_adapter.canon) that no reference table has / that the references all have and this one lacks.
It also looks into the report PDF ($DATA/pdf/gsc/<id>.pdf, first 60 pages) for the three statements the adapter's conventions depend on and that must never be assumed:
the datum of the UTM coordinates, how the moisture content is expressed (percent of DRY weight), and how positions were determined. Writes
  hpc/out/gsc_tableset_check.csv   one row per candidate (id, folder, tables found, rows, headers equal / extra / missing, datum and moisture-basis sentences)
  hpc/out/summary_gsc_tableset_check.json
  python hpc/check_gsc_tablesets.py
A candidate 'fits' when Location and Sample have the essential columns (borehole, zone, easting, northing / borehole, record seq) and no column outside the reference union
in the tables the adapter reads; it still needs its own datum and moisture-basis statement (cfg entry of canada_adapter.OF) before it is loaded.
"""
from __future__ import annotations

import csv
import json
import os
import re
import time
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
OUT = PSDB / "hpc" / "out"
ROLES = {"location": ["location"], "sample": ["sample"], "ground_ice": ["groundice"], "geot": ["basicgeotechnical", "geotechnical"], "soil": ["soil"],
         "strength": ["strength"], "who": ["who"], "misc": ["miscellaneous"], "site": ["sitedescription"], "geochem": ["geochemical"], "comments": ["comments"],
         "meta": ["metatable"]}
REFS = {"of4924": DATA / "raw" / "canada" / "gsc_of4924" / "Mackenzie Valley Database and maps" / "txt files",
        "of6041": DATA / "raw" / "canada" / "gsc_of6041" / "txt", "of6677": DATA / "raw" / "canada" / "gsc_of6677" / "txt"}
ESSENTIAL = {"location": [{"borehole"}, {"zone"}, {"easting"}, {"northing"}], "sample": [{"borehole"}, {"recordseq", "record"}]}
csv.field_size_limit(10 ** 9)


def canon(h):
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def decode(raw):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def role_of(path):
    stem = canon(Path(path).stem)
    for role, names in ROLES.items():
        if stem in names:
            return role
    return None


def read_tables(folder):
    out = {}
    for p in sorted(Path(folder).glob("*.txt")):
        role = role_of(p)
        if not role or role in out:
            continue
        try:
            rows = list(csv.reader(decode(p.read_bytes()).splitlines(), delimiter="\t"))
        except Exception:                                  # noqa: BLE001
            continue
        if not rows:
            continue
        hdr = [h.strip() for h in rows[0]]
        out[role] = {"file": p.name, "header": hdr, "canon": [canon(h) for h in hdr], "rows": sum(1 for r in rows[1:] if any(c.strip() for c in r)),
                     "tabs": len(hdr) > 1}
    return out


def has_essentials(t):
    """Every essential column (or one of its alternative spellings) is in Location and in Sample."""
    for role, alts in ESSENTIAL.items():
        if role not in t:
            return False
        cols = set(t[role]["canon"])
        if not all(alt & cols for alt in alts):
            return False
    return True


def sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def same_as_reference(folder):
    """Table files of a candidate that are byte-identical to the file of the same name in one of the three reference sets (hpc/fetch_canada.py): the OSTR download
    and the earlier fetch carry the same data."""
    refs = {}
    for k, rf in REFS.items():
        for p in Path(rf).glob("*.txt") if Path(rf).exists() else []:
            refs.setdefault((k, p.name.lower()), p)
    same, differ = [], []
    for p in sorted(Path(folder).glob("*.txt")):
        for k in REFS:
            q = refs.get((k, p.name.lower()))
            if q is not None:
                (same if sha256(p) == sha256(q) else differ).append(f"{k}:{p.name}")
    return same, differ


def pdf_statements(pdf):
    """Sentences of the report that state the datum, the moisture basis and the positioning method (first 60 pages)."""
    if not Path(pdf).exists():
        return {"datum": "", "moisture": "", "positioning": "", "pages": 0}
    import pymupdf
    try:
        doc = pymupdf.open(pdf)
    except Exception as e:                                 # noqa: BLE001
        return {"datum": f"unreadable: {type(e).__name__}", "moisture": "", "positioning": "", "pages": 0}
    txt = " ".join(re.sub(r"\s+", " ", doc[i].get_text()) for i in range(min(60, len(doc))))
    def grab(rx, width=170):
        m = re.search(rx, txt, re.I)
        return txt[max(0, m.start() - 60): m.end() + width].strip() if m else ""
    return {"datum": grab(r"\bNAD ?(27|83)\b|datum"), "moisture": grab(r"(percent|%) of (the )?dry weight|dry weight|dry mass|moisture content[^.]{0,60}(dry|wet)"),
            "positioning": grab(r"\bGPS\b|global positioning|positions? (were|was) (determined|obtained)|located (with|using)"), "pages": len(doc)}


def main():
    ref_canon = {}
    ref_info = {}
    for k, folder in REFS.items():
        t = read_tables(folder)
        ref_info[k] = {role: {"rows": v["rows"], "n_cols": len(v["canon"])} for role, v in t.items()}
        for role, v in t.items():
            ref_canon.setdefault(role, []).append(set(v["canon"]))
    union = {role: set().union(*sets) for role, sets in ref_canon.items()}
    common = {role: set.intersection(*sets) for role, sets in ref_canon.items() if len(sets) == 3}
    cands = []
    root = DATA / "raw" / "gsc"
    if root.exists():
        for d in sorted(set(p.parent for p in root.rglob("*.txt") if role_of(p) == "location" and "_api" not in p.parts)):
            if (d / "Sample.txt").exists() or any(role_of(p) == "sample" for p in d.glob("*.txt")):
                cands.append(d)
    rows, fits = [], []
    for d in cands:
        rel = d.relative_to(root)
        iid = rel.parts[0]
        t = read_tables(d)
        ess_ok = has_essentials(t)
        extra = {role: sorted(set(v["canon"]) - union.get(role, set())) for role, v in t.items() if role in union}
        missing = {role: sorted(common.get(role, set()) - set(v["canon"])) for role, v in t.items() if role in common}
        read_roles = ("location", "sample", "ground_ice", "geot", "soil", "strength", "who", "misc")
        extra_read = {r: c for r, c in extra.items() if r in read_roles and c}
        fit = ess_ok and not extra_read
        st = pdf_statements(DATA / "pdf" / "gsc" / f"{iid}.pdf")
        same, differ = same_as_reference(d)
        rows.append({"id": iid, "folder": str(rel), "tables_found": ",".join(sorted(t)), "boreholes_location_rows": t.get("location", {}).get("rows", ""),
                     "sample_rows": t.get("sample", {}).get("rows", ""), "ground_ice_rows": t.get("ground_ice", {}).get("rows", ""),
                     "essential_columns_present": "yes" if ess_ok else "no", "extra_columns_in_tables_the_adapter_reads": json.dumps(extra_read, ensure_ascii=False)[:300],
                     "columns_the_three_references_share_but_missing_here": json.dumps({r: c for r, c in missing.items() if c}, ensure_ascii=False)[:300],
                     "fits_layout": "yes" if fit else "no", "report_pages": st["pages"], "datum_sentence": st["datum"][:300], "moisture_sentence": st["moisture"][:300],
                     "positioning_sentence": st["positioning"][:300], "identical_to_reference_files": len(same), "different_from_reference_files": "; ".join(differ)[:300]})
        if fit:
            fits.append(iid)
    cols = ["id", "folder", "tables_found", "boreholes_location_rows", "sample_rows", "ground_ice_rows", "essential_columns_present", "extra_columns_in_tables_the_adapter_reads",
            "columns_the_three_references_share_but_missing_here", "fits_layout", "report_pages", "datum_sentence", "moisture_sentence", "positioning_sentence", "identical_to_reference_files",
            "different_from_reference_files"]
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "gsc_tableset_check.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    summary = {"finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "references": ref_info, "candidates": len(cands), "candidate_ids": [r["id"] for r in rows],
               "fit_the_layout": fits, "reference_union_columns": {r: sorted(c) for r, c in union.items()}}
    (OUT / "summary_gsc_tableset_check.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: summary[k] for k in ("candidates", "candidate_ids", "fit_the_layout")}))


if __name__ == "__main__":
    main()
