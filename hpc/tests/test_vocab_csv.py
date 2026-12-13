"""Every vocabulary CSV parses with one field count (2026-11-04: an unquoted comma in the new MAT_SED / MAT_ORG definitions split the
row, and loader.load_vocab stored a cut definition and a wrong source_ref without an error). Run:
  python -B hpc/tests/run_all.py hpc/tests/test_vocab_csv.py
"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_vocab_csv_field_counts():
    bad = []
    for p in sorted((ROOT / "nomenclature" / "vocab").glob("*.csv")):
        rows = list(csv.reader(open(p, encoding="utf-8", newline="")))
        bad += [(p.name, i + 1, len(r), len(rows[0])) for i, r in enumerate(rows) if r and len(r) != len(rows[0])]
    assert not bad, bad[:10]


def test_material_cut_in_vocab():
    rows = {r["code"]: r for r in csv.DictReader(open(ROOT / "nomenclature/vocab/slot_material_type.csv", encoding="utf-8", newline=""))}
    assert "17 %" in rows["MAT_ORG"]["definition"] and "30 %" in rows["MAT_ORG"]["definition"]
    assert rows["MAT_ORG"]["source_ref"].startswith("CSSC1998")
