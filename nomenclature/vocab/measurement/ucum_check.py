"""Lightweight UCUM check of canonical_unit strings against sources/ucum-essence.xml.
Tokenises on '.', '/', '(', ')'; each token = [prefix]atom[exponent] or 10*N / 10^N, or a pure
annotation {..} (valid UCUM, means unity). Not a full grammar parser; prints PASS/FAIL per unit."""
import csv, re, xml.etree.ElementTree as ET
from pathlib import Path
H = Path(__file__).parent
ns = {"u": "http://unitsofmeasure.org/ucum-essence"}
r = ET.parse(H / "sources" / "ucum-essence.xml").getroot()
prefixes = {p.get("Code") for p in r.findall("u:prefix", ns)}
atoms = {}
for tag in ("base-unit", "unit"):
    for u in r.findall(f"u:{tag}", ns):
        atoms[u.get("Code")] = (u.get("isMetric", "yes" if tag == "base-unit" else "no"), u.findtext("u:name", default="", namespaces=ns))
def tok_ok(t):
    t = re.sub(r"\{[^}]*\}", "", t)
    if t in ("", "1"): return True
    if re.fullmatch(r"10[*^][+-]?\d+", t): return True
    m = re.fullmatch(r"(.+?)([+-]?\d+)?", t)
    base = m.group(1)
    if base in atoms: return True
    for p in sorted(prefixes, key=len, reverse=True):
        if base.startswith(p) and base[len(p):] in atoms and atoms[base[len(p):]][0] == "yes":
            return True
    return False
units = sorted({row["canonical_unit"] for row in csv.DictReader(open(H / "measurement_variables.csv", encoding="utf-8"))} - {""})
bad = []
for u in units:
    toks = [t for t in re.split(r"[./()]", u) if t]
    ok = all(tok_ok(t) for t in toks)
    print("PASS" if ok else "FAIL", u)
    if not ok: bad.append(u)
print("ucum version", r.get("version"), "n_units", len(units), "fail", bad)
for c in ["[ppth]", "[pH]", "[TU]", "Cel", "%", "a", "[ppm]", "ppm", "permil"]:
    print(c, atoms.get(c))
