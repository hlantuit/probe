"""Tests of the round-8 follow-up (R8 2026-10-29, the authors approved): hpc/pangaea_adapter.py (883538 size-class fractions printed as % x 10^4) and
hpc/compilations_adapter.py (PermHg LOI fractions rounded to 0 / 1: the 1s are no value, like the zeros). The PANGAEA test runs on the local
harvested table (skipped when missing); the PermHg test uses the synthetic zip harness of test_sc_compilations.py. No database, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_r8_repos.py
"""
import functools
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="r8_repos_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
sys.path.insert(0, str(ROOT / "hpc" / "tests"))
import pangaea_adapter as pa  # noqa: E402
import test_sc_compilations as SCC  # noqa: E402  (PermHg zip harness: _hg, _permhg)

FAILS = []

try:
    import pytest
    skip = pytest.skip
except ImportError:                       # plain-python run
    pytest = None

    class Skipped(Exception):
        pass

    def skip(msg):
        raise Skipped(msg)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(detail)[:400]) if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(name)
    assert ok, name
    return ok


# ---------------------------------------------------------------- 1: PANGAEA 883538 size classes in % x 10^4
def _roles(n):
    return [{"kind": "var", "name": "Size fraction", "unit": "%", "idx": j} for j in range(n)]


def test_size_class_scale_synthetic():
    rows = [[f"{v * 1e4:.3f}" for v in [96.6 / 12] * 12] for _ in range(5)]
    got = pa.size_class_scale(_roles(12), rows)
    check("1 class fractions summing to ~966,000 per sample -> % x 10^4, every row", got and got["exp"] == 4 and got["all_rows"], got)
    bad = rows + [[f"{v * 1e4:.3f}" for v in [50 / 12] * 12]]
    got = pa.size_class_scale(_roles(12), bad)
    check("1 one sample off the scale -> not divided, column flagged instead", got and got["exp"] == 4 and not got["all_rows"], got)
    pct = [[f"{v:.3f}" for v in [99.0 / 12] * 12] for _ in range(5)]
    check("1 class fractions that already sum to ~100 % are left alone", pa.size_class_scale(_roles(12), pct) == {})
    check("1 fewer than 10 size columns: no test", pa.size_class_scale(_roles(8), [r[:8] for r in rows]) == {})


@functools.lru_cache(maxsize=None)
def bundle883():
    if not (pa.RAW / "883538" / "data.tab").exists():
        skip("PANGAEA 883538 not harvested here")
    from gidb import loader, units
    con = loader.create_db(Path(tempfile.mkdtemp()) / "vocab.gpkg")
    canon = dict(con.execute("SELECT code, canonical_unit FROM vocab_term WHERE slot='variable'").fetchall())
    con.close()
    mapping, rules = pa.load_mapping()
    b, _, _ = pa.build_bundle("883538", mapping, rules, canon, Counter(), Counter(), {})
    ms = b.get("measurement", [])
    for m in ms:
        units.apply(m, canon.get(m["variable_code"]), ms)
    return ms


def test_883538():
    ms = [m for m in bundle883() if m["variable_code"] == "grain_size_class_fraction"]
    check("1 883538: 1288 class fractions, all divided by 10^4", len(ms) == 1288 and all(
        m["value_num"] is None or abs(m["value_norm"] - m["value_num"] / 1e4) < 1e-12 for m in ms) and
        all(m["normalisation"].startswith("x1e-4") for m in ms), Counter(m["normalisation"][:20] for m in ms))
    check("1 883538: 1642.710 -> 0.164271 %", any(m["value_as_given"] == "1642.710" and abs(m["value_norm"] - 0.164271) < 1e-9 for m in ms))
    sums = defaultdict(float)
    for m in ms:
        sums[m["sample_id"]] += m["value_norm"] or 0
    check("1 883538: each sample sums to ~96.6 %", sums and all(96 <= s <= 97 for s in sums.values()), sorted(sums.values())[:3])
    check("1 883538: no value above 100 % left", all((m["value_norm"] or 0) <= 100 for m in ms))


# ---------------------------------------------------------------- 2: PermHg LOI 0/1
def test_permhg_loi_ones():
    hg = SCC._hg
    rows = [hg("S1", "Fairbanks", f"B{k}", "Bandara_2019", "64.7", "-148.3", loi=v) for k, v in enumerate(["1", "1", "1", "0"])]
    rows += [hg("T1", "Abisko", f"T{k}", "Tarbier_2021", "68.3", "19.0", loi=v, country="SWEDEN") for k, v in enumerate(["1", "95", "93", "100"])]
    rows += [hg("L1", "Yukon", f"L{k}", "Loseto_2004", "61", "-135", loi=v, country="CANADA") for k, v in enumerate(["0.35", "1", "0.6"])]
    b, C = SCC._permhg(rows)
    lab = {s["sample_id"]: s["label"] for s in b["sample"]}
    loi = {lab[m["sample_id"]]: m for m in b["measurement"] if m["variable_code"] == "loss_on_ignition"}
    ones = [loi[f"B{k}"] for k in range(3)]
    check("2 Bandara_2019 LOI 1 (0/1-rounded fraction) -> no value, value_text '1', reason in the note",
          all(m["value_num"] is None and m["value_text"] == "1" and "rounded to 0 or 1" in (m["qc_note"] or "") for m in ones), ones[0])
    check("2 ... not flagged questionable (a blank, like the zeros)", all(m["qc_flag"] == "unchecked" for m in ones))
    check("2 LOI 0 stays a blank", loi["B3"]["value_num"] is None and loi["B3"]["value_text"] == "0")
    check("2 Tarbier_2021 (percent) '1' keeps its value", loi["T0"]["value_num"] == 1.0 and loi["T0"]["value_text"] in (None, ""), loi["T0"])
    check("2 a paper with real fractions (not all integers) keeps its 1", loi["L1"]["value_num"] == 1.0, loi["L1"])
    check("2 counted", C.counts["LOI_one_of_a_0_1_rounded_fraction_no_value"] == 3, dict(C.counts))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "Skipped":
                    print(f"SKIP {name}: {e}")
                elif not isinstance(e, AssertionError):
                    print(f"ERROR {name}: {type(e).__name__}: {e}")
                    FAILS.append(name)
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)
