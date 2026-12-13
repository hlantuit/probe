"""Read-only evidence for the authors on the OF 4924 boreholes whose UTM position lies 1-50 km outside the printed 1:50 000 sheet but inside the
printed 1:250 000 area (left with a widened radius on 2026-10-27), with the five sheet-typo holes and TEMR10 for comparison.
Per hole: the source row (UTM, NTS, job, sponsor, date, Loc Prec), the sheet that contains the UTM point, the holes of the same job
(CO_JOB_NO + SPONSOR) with their printed sheets and positions, and the one-digit UTM edits that would put the hole in its printed sheet.
Also: the holes within 1 km and the nearest 8 holes with their printed sheets, how many holes lie within 1 km of each one-digit edit, and every
OF 4924 hole near a target (for the map panels of of4924_sheets/).
  $PY hpc/audit/nts_sheet_evidence.py  ->  $DATA/audit/nts_sheet_evidence.json"""
import json, os, re, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canada_adapter import nts_check, nts_50k_box, nts_sheet_box, utm_to_latlon, haversine_m

c = sqlite3.connect("db/psdb.gpkg")
rows = c.execute("""SELECT f.sf_id, f.label_as_given, f.lat, f.lon, f.location_uncertainty_m, f.note, o.extra_as_given
                    FROM sampling_feature f JOIN occurrence o ON o.entity_id = f.sf_id AND o.source_id = 'src:gsc:of4924'
                    WHERE o.entity_kind = 'sampling_feature'""").fetchall()
holes = []
for sf, lab, la, lo, unc, note, ex in rows:
    x = json.loads(ex or "{}")
    L, W, M = x.get("Location", {}), x.get("Who", {}), x.get("Miscellaneous", {})
    sh = L.get("MAP_NO_2", "") if L.get("MAP_NO_2") and not L.get("MAP_LETTER_2") else ""
    holes.append(dict(sf=sf, label=lab, lat=la, lon=lo, unc=unc, note=note or "", zone=L.get("ZONE"), e=L.get("EASTING"), n=L.get("NORTHING"),
                      mapno=L.get("MAP_NO"), letter=L.get("MAP_LETTER"), sheet=sh, db=L.get("ORIGINAL_DB"), job=W.get("CO_JOB_NO", ""),
                      sponsor=W.get("SPONSOR", ""), contractor=W.get("CONTRACTOR", ""), date=W.get("END_DATE", ""), locprec=M.get("LOC_PREC", ""),
                      purpose=M.get("PURPOSE", ""), orig=M.get("ORIGINAL_BOREHOLE", "")))


def containing(h):
    if not h["sheet"] or nts_check(h["lat"], h["lon"], h["mapno"], h["letter"]) != 0.0:
        return None
    return next((s for s in range(1, 17) if nts_check(h["lat"], h["lon"], h["mapno"], h["letter"], str(s)) == 0.0), None)


def digit_fixes(h):
    """one-digit edits of easting or northing that put the hole inside its printed 1:50 000 sheet"""
    out = []
    for k in ("e", "n"):
        v = h[k] or ""
        for i, ch in enumerate(v):
            for d in "0123456789":
                if d == ch:
                    continue
                v2 = v[:i] + d + v[i + 1:]
                e, n = (v2, h["n"]) if k == "e" else (h["e"], v2)
                r = utm_to_latlon(h["zone"], e, n, "NAD27") or utm_to_latlon(h["zone"], e, n, "NAD83")
                if r and nts_check(r[0], r[1], h["mapno"], h["letter"], h["sheet"]) == 0.0:
                    out.append(dict(field="easting" if k == "e" else "northing", given=v, edit=v2, lat=round(r[0], 5), lon=round(r[1], 5)))
    return out


by_job = {}
for h in holes:
    if h["job"]:
        by_job.setdefault((h["job"], h["sponsor"]), []).append(h)

targets = []
for h in holes:
    widened = "radius widened to reach it" in h["note"]
    typo = "the sheet number is taken as the typing error" in h["note"]
    temr = h["label"] == "TEMR10"
    if not (widened or typo or temr) or not h["sheet"]:
        continue
    ins = containing(h)
    if widened and ins is None and not temr:
        continue                                                   # outside the 1:250 000 area too: not part of this question
    km = nts_check(h["lat"], h["lon"], h["mapno"], h["letter"], h["sheet"])
    mates = [m for m in by_job.get((h["job"], h["sponsor"]), []) if m["sf"] != h["sf"]]
    mt = []
    for m in mates:
        mt.append(dict(label=m["label"], lat=round(m["lat"], 5), lon=round(m["lon"], 5), sheet=f"{m['mapno']}{m['letter']}/{m['sheet']}",
                       in_printed=nts_check(m["lat"], m["lon"], m["mapno"], m["letter"], m["sheet"]) == 0.0,
                       km_from_hole=round(haversine_m(h["lat"], h["lon"], m["lat"], m["lon"]) / 1000, 2)))
    mt.sort(key=lambda r: r["km_from_hole"])
    near = [m for m in holes if m["sf"] != h["sf"] and abs(m["lat"] - h["lat"]) < 0.02 and haversine_m(h["lat"], h["lon"], m["lat"], m["lon"]) < 1000]
    near_sheets = {}
    for m in near:
        k_ = f"{m['mapno']}{m['letter']}/{m['sheet']}"
        near_sheets[k_] = near_sheets.get(k_, 0) + 1
    printed_box = nts_50k_box(nts_sheet_box(h["mapno"], h["letter"]), h["sheet"])
    targets.append(dict(group="sheet_typo_applied" if typo else "TEMR10_out" if temr else "widened_1_50km",
                        label=h["label"], sf=h["sf"], lat=round(h["lat"], 5), lon=round(h["lon"], 5), radius_m=h["unc"],
                        utm=f"{h['zone']} {h['e']} {h['n']}", printed=f"{h['mapno']}{h['letter']}/{h['sheet']}", printed_box=printed_box,
                        containing_sheet=ins, km_off=round(km, 1), db=h["db"], job=h["job"], sponsor=h["sponsor"], contractor=h["contractor"],
                        date=h["date"], locprec=h["locprec"], purpose=h["purpose"], orig=h["orig"],
                        job_holes=len(mates), job_holes_in_printed=sum(m["in_printed"] for m in mt),
                        job_holes_within_2km=sum(m["km_from_hole"] <= 2 for m in mt), job_nearest=mt[:6],
                        holes_within_1km=len(near), sheets_within_1km=near_sheets, digit_fixes=digit_fixes(h)))
def n_within(la, lo, m_, skip):
    return sum(1 for m in holes if m["sf"] != skip and abs(m["lat"] - la) < 0.02 and haversine_m(la, lo, m["lat"], m["lon"]) < m_)


for t in targets:                                                   # does the one-digit edit land on other holes, or on empty ground?
    for f in t["digit_fixes"]:
        f["holes_within_1km"] = n_within(f["lat"], f["lon"], 1000, t["sf"])
    t["nearest"] = sorted(({"label": m["label"], "sheet": f"{m['mapno']}{m['letter']}/{m['sheet']}",
                            "km": round(haversine_m(t["lat"], t["lon"], m["lat"], m["lon"]) / 1000, 2)} for m in holes
                           if m["sf"] != t["sf"] and abs(m["lat"] - t["lat"]) < 0.3), key=lambda r: r["km"])[:8]
pad = 0.6                                                           # every hole near a target, for the map panels
near_all = [dict(label=m["label"], lat=round(m["lat"], 5), lon=round(m["lon"], 5), sheet=f"{m['mapno']}{m['letter']}/{m['sheet']}")
            for m in holes if any(abs(m["lat"] - t["lat"]) < pad and abs(m["lon"] - t["lon"]) < 2 * pad for t in targets)]
out = Path(os.environ["DATA"]) / "audit" / "nts_sheet_evidence.json"
out.write_text(json.dumps({"targets": targets, "holes_nearby": near_all}, indent=1))
from collections import Counter
print(Counter(t["group"] for t in targets), "->", out)
