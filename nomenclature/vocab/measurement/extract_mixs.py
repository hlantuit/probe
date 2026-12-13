"""Flatten MIxS v7.0.1 slots to TSV (name, slot_uri, title, unit hint, which classes use it)."""
import csv, yaml
from pathlib import Path
SRC = Path(__file__).parent / "sources"
d = yaml.safe_load((SRC / "mixs_v7.0.1.yaml").read_text(encoding="utf-8"))
slots = d.get("slots", {})
classes = d.get("classes", {})
use = {}
for cname, c in classes.items():
    for s in (c.get("slots") or []):
        use.setdefault(s, set()).add(cname)
    for s in (c.get("slot_usage") or {}):
        use.setdefault(s, set()).add(cname)
print("n_slots", len(slots), "n_classes", len(classes))
print("classes:", sorted(k for k in classes if k[0].isupper())[:200])
with open(SRC / "mixs_v7.0.1_slots.tsv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, delimiter="\t")
    w.writerow(["slot", "slot_uri", "title", "description", "pref_unit", "in_Soil", "in_Sediment", "classes"])
    for n, s in slots.items():
        s = s or {}
        ann = s.get("annotations") or {}
        pu = ann.get("Preferred_unit") or ann.get("preferred_unit") or ""
        if isinstance(pu, dict):
            pu = pu.get("value", "")
        cl = use.get(n, set())
        w.writerow([n, s.get("slot_uri", ""), s.get("title", ""), (s.get("description") or "").replace("\n", " ")[:300],
                    pu, "Soil" in cl, "Sediment" in cl, ";".join(sorted(cl))[:300]])
