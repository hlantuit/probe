"""cf_lookup.py NAME [NAME...] -> canonical_units + description from sources/cf-standard-name-table.xml (v95)."""
import sys, xml.etree.ElementTree as ET
from pathlib import Path
root = ET.parse(Path(__file__).parent / "sources" / "cf-standard-name-table.xml").getroot()
E = {e.get("id"): e for e in root.findall("entry")}
A = {a.get("id"): a.findtext("entry_id") for a in root.findall("alias")}
print("version", root.findtext("version_number"), "entries", len(E), "aliases", len(A))
for n in sys.argv[1:]:
    e = E.get(n)
    if e is None:
        print(f"!! {n}: NOT AN ENTRY" + (f" (alias of {A[n]})" if n in A else "")); continue
    print(f"OK {n} [{e.findtext('canonical_units')}] :: {(e.findtext('description') or '')[:400]}\n")
