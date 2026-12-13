"""Counts the PANGAEA material tests pin, under the cut of hpc/material_cut.py (2026-11-04)."""
import re, sys
from collections import Counter
sys.path.insert(0, "hpc/tests")
import test_r6_pangaea as T6
import test_sc_pangaea as TS
print("863695 MAT_SED", Counter(s["material_type_code"] for s in T6.samples("863695"))["MAT_SED"])
print("922724 notes", Counter((s["material_type_code"], bool(re.search(r"below \d+ %", s["note"] or ""))) for s in TS.samples("922724")))
print("880718", Counter(s["material_type_code"] for s in TS.samples("880718")))
print("927975 MAT_SED", sum(s["material_type_code"] == "MAT_SED" for s in TS.samples("927975")))
for pid in ("863695", "927975"):
    for s in T6.samples(pid):
        if s["material_type_code"] == "MAT_SED" and re.search(r"below (17|30) %", s["note"] or ""):
            print("example", pid, s["note"][:220]); break
