"""Check the mass basis of 'Water content, dry mass [%]' in PANGAEA.847262 (read-only copy in
schema/sources/pangaea/PANGAEA_847262.tab) using the other columns of the SAME rows:
  if w is wet-basis (water/total mass):  rho_bulk = DBD / (1 - w)
  if w is dry-basis (water/dry mass):    rho_bulk = DBD * (1 + w)
Compares both predictions with the reported 'Density [g/cm**3] (Mean bulk density)'.
Also reports min/max of the water column (a dry-basis value can exceed 100 %, wet-basis cannot).
Writes sources/pangaea_847262_basis_check.csv. Prints a summary only; interpretation is in VERIFICATION.md.
"""
import csv, statistics
from pathlib import Path
H = Path(__file__).parent
SRC = H.parents[2] / "schema" / "sources" / "pangaea" / "PANGAEA_847262.tab"
lines = SRC.read_text(encoding="utf-8").splitlines()
end = next(i for i, l in enumerate(lines) if l.strip() == "*/")
hdr = lines[end + 1].split("\t")
rows = [l.split("\t") for l in lines[end + 2:] if l.strip()]
def col(name):
    return hdr.index(name)
iw, idbd, irho, idep = col("Water dm [%]"), col("DBD [g/cm**3]"), col("Density [g/cm**3] (Mean bulk density)"), col("Depth sed [m]")
def num(s):
    try: return float(s)
    except ValueError: return None
water = [num(r[iw]) for r in rows if iw < len(r) and num(r[iw]) is not None]
out = []
for r in rows:
    g = lambda i: num(r[i]) if i < len(r) else None
    w, dbd, rho, dep = g(iw), g(idbd), g(irho), g(idep)
    if None in (w, dbd, rho): continue
    wet = dbd / (1 - w / 100) if w < 100 else None
    dry = dbd * (1 + w / 100)
    out.append({"depth_m": dep, "water_dm_pct": w, "dbd_g_cm3": dbd, "bulk_density_reported": rho,
                "pred_if_wet_basis": round(wet, 3) if wet else "", "pred_if_dry_basis": round(dry, 3),
                "abs_err_wet": round(abs(wet - rho), 3) if wet else "", "abs_err_dry": round(abs(dry - rho), 3)})
with open(H / "sources" / "pangaea_847262_basis_check.csv", "w", newline="", encoding="utf-8") as f:
    w_ = csv.DictWriter(f, fieldnames=list(out[0].keys()) if out else ["none"]); w_.writeheader(); w_.writerows(out)
itoc = col("TOC [%]")
allw = []
for r in rows:
    g = lambda i: r[i] if i < len(r) else ""
    if num(g(iw)) is not None:
        allw.append({"depth_m": g(idep), "water_dm_pct": g(iw), "dbd_g_cm3": g(idbd), "bulk_density": g(irho), "toc_pct": g(itoc), "sample_id": g(0)})
with open(H / "sources" / "pangaea_847262_water_column.csv", "w", newline="", encoding="utf-8") as f:
    w_ = csv.DictWriter(f, fieldnames=list(allw[0].keys())); w_.writeheader(); w_.writerows(allw)
hundred = [a for a in allw if float(a["water_dm_pct"]) == 100.0]
print("values == 100:", len(hundred), "depth range", min(float(a['depth_m']) for a in hundred), "-", max(float(a['depth_m']) for a in hundred),
      "| of these with TOC:", sum(1 for a in hundred if a["toc_pct"]), "with DBD:", sum(1 for a in hundred if a["dbd_g_cm3"]))
print("data rows", len(rows), "| water values", len(water), "min", min(water), "max", max(water),
      "| n>100:", sum(1 for v in water if v > 100))
print("rows with water+DBD+bulk density:", len(out))
if out:
    ew = [o["abs_err_wet"] for o in out if o["abs_err_wet"] != ""]; ed = [o["abs_err_dry"] for o in out]
    print("median |pred-reported| wet-basis:", statistics.median(ew), " dry-basis:", statistics.median(ed))
    print("rows where wet-basis prediction is closer:", sum(1 for o in out if o["abs_err_wet"] != "" and o["abs_err_wet"] < o["abs_err_dry"]), "of", len(out))
