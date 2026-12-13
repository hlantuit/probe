"""Crosswalk for the NRC (Pihlainen & Johnston 1963) ice-description codes exactly as found in GSC Open File 6041.

Reads (read-only) schema/sources/gsc_of6041/txt/Ground Ice.txt, column GR_ICE_DES, counts each distinct value, and
parses it with the normaliser's NRC code parser. Writes crosswalks/xw_nrc_gsc_of6041.csv.

OF6041 (Smith et al. 2009, report p. 10-11, PDF pages 15-16) defines the single codes Unfrozen, Frozen, FX, N, NF, NB,
NBN, NBE, V, VX, VC, VR, VS, ICE and 'Blank = permafrost not recorded'. It does NOT define combinations
('Frozen-Vx', 'Vr-Vs', 'Vx, Nbn'); the reading below is ours: 'Frozen-X' = frozen state + ice description X;
'X-Y' / 'X, Y' = both descriptions occur in the interval (order kept, first = as listed first); 'X in Y' (comments) =
X occurring within a Y matrix.
"""
import collections
import csv
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from normaliser.normaliser import Normaliser  # noqa: E402
from normaliser import lexicon as L  # noqa: E402

SRC = os.path.join(os.path.dirname(ROOT), "schema", "sources", "gsc_of6041", "txt", "Ground Ice.txt")
OUT = os.path.join(ROOT, "crosswalks", "xw_nrc_gsc_of6041.csv")

OF6041_DEF = {"Unfrozen": "Material not frozen", "Frozen": "Material frozen - type unknown", "FX": "Material partially frozen - type unknown",
              "N": "Ice not visible", "NF": "Ice not visible - poorly bonded", "NB": "Ice not visible - well bonded",
              "NBN": "Ice not visible - well bonded - no excess ice", "NBE": "Ice not visible - well bonded - excess ice", "V": "Visible ice",
              "VX": "Visible ice - individual ice crystals or inclusions", "VC": "Visible ice - ice coating on particles",
              "VR": "Visible ice - random or irregular orientations", "VS": "Visible ice - stratified or oriented ice", "ICE": "Ice"}
REL = {"Nbn": "narrower", "Nf": "narrower", "Vc": "exact", "Vr": "broader", "Vs": "broader", "Vx": "lossy", "N": "lossy", "Nb": "lossy",
       "Nbe": "lossy", "V": "lossy", "ICE": "lossy"}


def main():
    raw = open(SRC, "rb").read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    vals = collections.Counter()
    for r in csv.DictReader(io.StringIO(text), delimiter="\t"):
        v = r.get("GR_ICE_DES") or ""
        if v.strip():
            vals[v] += 1
        else:
            vals["(blank)"] += 1
    n = Normaliser()
    rows = []
    for v, c in vals.most_common():
        if v == "(blank)":
            rows.append(dict(code_as_found="(blank)", n_records=c, frozen_state="", components="", of6041_definitions="Permafrost not recorded",
                             targets="", relation="no-equivalent", note="blank cell = 'Permafrost not recorded' (OF6041 p. 11)"))
            continue
        res = n.normalise(v, "nrc_code")
        import re as _re
        toks = [t for t in _re.split(r"[\s,;/]+|-(?=[A-Z])|(?<=[a-z])-|in", v.strip()) if t]
        syms = [t for t in toks if t in L.NRC_SYMBOLS]
        defs = []
        for t in [v.strip()] if v.strip() in ("Frozen", "Unfrozen", "FX") else syms:
            d = OF6041_DEF.get(t.upper()) or OF6041_DEF.get(t)
            if d:
                defs.append(f"{t}: {d}")
        rels = sorted({REL.get(x, "lossy") for x in syms}) or ["no-equivalent"]
        rel = rels[0] if len(rels) == 1 else "lossy"
        note = []
        if len(syms) > 1:
            note.append("combination not defined in OF6041; read as 'both present in the interval'")
        if v.strip().startswith("Frozen-"):
            note.append("'Frozen-' prefix read as frozen state")
        if v != v.strip():
            note.append("trailing space in source value")
        rows.append(dict(code_as_found=v, n_records=c, frozen_state=res.frozen_state or "", components="|".join(syms),
                         of6041_definitions="; ".join(defs), targets="|".join(res.codes()), relation=rel, note="; ".join(note)))
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "distinct values;", sum(r["n_records"] for r in rows), "records")


if __name__ == "__main__":
    main()
