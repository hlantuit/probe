"""Read-only: of the OF 4924 boreholes flagged by the NTS self-check, which lie inside the printed 1:250 000 area but outside the printed
1:50 000 sheet (the sheet number is then the typo), and which lie outside the 1:250 000 area too.
  $PY hpc/audit/nts_sheet_typo_count.py"""
import re, sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canada_adapter import nts_check, nts_50k_box, nts_sheet_box
c = sqlite3.connect("db/psdb.gpkg")
rows = c.execute("SELECT label_as_given, lat, lon, location_uncertainty_m, note FROM sampling_feature WHERE note LIKE '%NTS self-check: the UTM position lies%'").fetchall()
for lab, la, lo, unc, note in rows:
    m = re.search(r"own map area (\d+)([A-P])(?:/(\d+))?", note)
    km250 = nts_check(la, lo, m.group(1), m.group(2))
    inside = None
    if m.group(3) and km250 == 0.0:
        inside = next((s for s in range(1, 17) if nts_check(la, lo, m.group(1), m.group(2), str(s)) == 0.0), None)
    kmsh = nts_check(la, lo, m.group(1), m.group(2), m.group(3))
    print(f"{lab:10} {kmsh:6.1f} km off {m.group(1)}{m.group(2)}/{m.group(3)}  250k-off {km250:6.1f}  in-sheet {inside}  unc {unc:.0f}")
