"""Read-only: every OF 4924 borehole with its UTM, printed NTS, position and radius as stored, for the name-series check of
.  $PY hpc/audit/of4924_holes_dump.py  ->  $DATA/audit/of4924_holes.csv"""
import csv, json, os, sqlite3
from pathlib import Path
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
out = Path(os.environ["DATA"]) / "audit" / "of4924_holes.csv"
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["label", "zone", "e", "n", "mapno", "letter", "sheet", "job", "lat", "lon", "unc"])
    for lab, la, lo, unc, ex in c.execute("""SELECT f.label_as_given, f.lat, f.lon, f.location_uncertainty_m, o.extra_as_given FROM sampling_feature f
                                             JOIN occurrence o ON o.entity_id = f.sf_id AND o.source_id = 'src:gsc:of4924'
                                             WHERE o.entity_kind = 'sampling_feature'"""):
        L = json.loads(o_ := ex or "{}").get("Location", {})
        W = json.loads(o_).get("Who", {})
        w.writerow([lab, L.get("ZONE"), L.get("EASTING"), L.get("NORTHING"), L.get("MAP_NO"), L.get("MAP_LETTER"), L.get("MAP_NO_2"),
                    W.get("CO_JOB_NO"), la, lo, unc])
print(out)
