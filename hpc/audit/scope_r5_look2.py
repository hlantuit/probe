"""Look-up for the round-5 decisions of the authors (2026-10-27): 963953 ice columns, Obu zone of PFThaw and Elson Lagoon features. Read-only."""
import csv, sqlite3
c = sqlite3.connect("file:db/psdb.gpkg?mode=ro", uri=True)
for r in c.execute("""SELECT variable_code, source_locator, variable_as_given, unit_as_given, COUNT(*) FROM measurement
                      WHERE source_id = 'src:pangaea:963953' AND (variable_code LIKE 'ice%' OR variable_code LIKE 'water%') GROUP BY 1, 2, 3, 4"""):
    print(r)
obu = {r["site_id"]: r for r in csv.DictReader(open("hpc/out/site_obu_extent.csv", encoding="utf-8"))}
print(list(next(iter(obu.values())).keys()))
for src in ("src:adc:A27M0427G", "src:adc:A21V5BG5T"):
    print("==", src)
    for sf, lab, site, lat, lon in c.execute("""SELECT DISTINCT f.sf_id, f.label_as_given, f.site_id, f.lat, f.lon FROM sampling_feature f
                     JOIN sample s ON s.sf_id = f.sf_id JOIN measurement m ON m.sample_id = s.sample_id WHERE m.source_id = ?
                     AND (? = 'src:adc:A27M0427G' OR f.label_as_given LIKE 'ELSN%') ORDER BY f.lat""", (src, src)):
        o = obu.get(site, {})
        print(" ", sf, lab, lat, lon, {k: v for k, v in o.items() if k != "site_id"})
