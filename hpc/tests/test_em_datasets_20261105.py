"""Tests of the hand-made override keys added for the datasets E. Makopoulou found missing (2026-11-05): a column's 'lon_convention' and a
table's 'sample_material' (hpc/repos_adc.py, hpc/repos_colmap_overrides.json), and the overrides of ADC A24B2X68B / A2XK84S4B themselves.
No database, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_em_datasets_20261105.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", tempfile.mkdtemp(prefix="em_datasets_test_"))
sys.path.insert(0, str(ROOT / "hpc"))
import repos_adc as A  # noqa: E402

OV = json.loads((ROOT / "hpc" / "repos_colmap_overrides.json").read_text(encoding="utf-8"))
ISO = "doi_10.18739_A24B2X68B/Holocene_Ice_Wedge_Stable_Water_Isotopes.csv"


class _Pkg:
    def __init__(self, bbox=None):
        self.dirname = "doi_10.18739_A24B2X68B"
        self.ctxd = {"title": "Near-surface permafrost studies near Bethel", "keywords": "permafrost", "abstract": ""}
        self.eml = {"methods": "", "bbox": bbox}


def test_lon_convention_override():
    col = {"name": "Long", "unit_eml": "degree", "definition": ""}
    assert A.lon_convention(col) is None
    assert A.lon_convention(col, {"role": "lon", "lon_convention": "W"}) == "W"
    assert A.lon_convention(col, {"role": "lon"}) is None
    assert A.lon_convention({"name": "Longitude (W)"}, {"role": "lon"}) == "W"        # the header still decides without an override
    # a stated west convention turns the printed positive longitude negative, with the EML box of the whole delta (no box test needed)
    big = {"west": -167.13, "east": -158.55, "north": 63.30, "south": 59.66}
    lat, lon, why = A.fix_longitude({"lat_s": "70.75", "lon_s": "153.75", "lon_conv": "W"}, _Pkg(big))
    assert lon == "-153.75" and "west" in why
    lat, lon, why = A.fix_longitude({"lat_s": "70.75", "lon_s": "153.75", "lon_conv": None}, _Pkg(big))
    assert lon == "153.75" and why is None                                               # Teshekpuk: outside the box, nothing proves the sign


def test_sample_material_override():
    tbl = SimpleNamespace(ov={"sample_material": {"code": "MAT_ICE", "why": "table of ice-wedge isotopes", "as_given": "Holocene ice wedge"}})
    sm = {"label": "BET-10   130-140", "sample_type": None, "rows": [{"tbl": tbl, "extra": {}}], "row_horizon": None,
          "meas": [{"var": "d18o_water", "raw": "-16.7", "unit": "permil", "header": "d18O"}]}
    mat, rule, given = A.sample_material(_Pkg(), sm, {"label": "Bethel"})
    assert (mat, given) == ("MAT_ICE", "Holocene ice wedge") and rule.startswith("set by hand")
    assert A.ice_of_type(given).get("ice_form_code") == "FORM_WEDGE"
    tbl.ov = {}
    mat, _r, _g = A.sample_material(_Pkg(), sm, {"label": "Bethel"})
    assert mat == "MAT_WATER_PORE"                                                       # without the override: the old reading


def test_overrides_of_the_new_packages():
    o = OV[ISO]
    assert o["kind"] == "sample" and o["sample_material"]["code"] == "MAT_ICE"
    assert o["columns"]["Long"]["lon_convention"] == "W"
    assert {o["columns"][c]["variable"] for c in ("d18O", "d2H", "dexcess")} == {"d18o_water", "d2h_water", "d_excess"}
    assert all(o["columns"][c]["unit"] == "permil" for c in ("d18O", "d2H", "dexcess"))
    mix = OV["doi_10.18739_A2XK84S4B/StableIsotopeMixingModel.csv"]["columns"]
    assert mix["d15N (Fp)"]["role"] == mix["d15N (Ff)"]["role"] == "extra"
    assert OV["doi_10.18739_A2XK84S4B/CarbonAccumulationRate2.csv"]["columns"]["%C from Density Calculation"]["role"] == "extra"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)


BETHEL = "doi_10.18739_A2P55DJ80/Bethel_Geotechnical_Reports_Boreholes.csv"


def test_borehole_summary_layers():
    """(2026-11-05) one row per borehole -> the intervals the row states (ADC A2P55DJ80); nothing inferred"""
    spec = OV[BETHEL]["borehole_summary_layers"]
    head = ["FID", "Site_ID", "Latitude", "Longitude", "Borehole_I", "Permafrost_Presence", "Visible_Ice_Presence", "Massive_Ice_Presence",
            "Borehole_Depth_m", "Frozen_Ground_Depth_Top", "Frozen_Ground_Depth_Bottom"]
    rows = [head,
            ["0", "1992-DOT-TH1", "60.79", "-161.77", "TH 92-1", "1", "1", "0", "4.6", "2.1", ">"],          # frozen 2.1 to the hole bottom
            ["1", "X-2", "60.79", "-161.77", "B2", "1", "0", "0", "6.1", "0.6", "3"],                      # frozen 0.6-3, nothing below
            ["2", "1993-DOT-TH1", "60.79", "-161.75", "TEST HOLE 1", "0", "0", "0", "36", "999", "999"],   # no permafrost to 36 m
            ["3", "1979-DOT-TH2", "60.79", "-161.75", "TH2", "0", "0", "0", "6.1", "0", "2.1"],          # seasonal frost, then unfrozen
            ["4", "1993-DOT-TH1", "60.80", "-161.76", "TH 93-1", "1", "0", "1", "6.6", "2.1", ".>"],      # id used twice
            ["5", "Z-9", "60.79", "-161.77", "Z9", "999", "0", "0", "4.6", "0", ">"]]                    # presence not defined: no interval
    out = A.borehole_summary_layers(rows, spec)
    h = {c: k for k, c in enumerate(out[0])}
    got = [(r[h["Borehole"]], r[h["Interval_Top_m"]], r[h["Interval_Bottom_m"]], r[h["FrozenStatus"]]) for r in out[1:]]
    assert got == [("1992-DOT-TH1", "2.1", "4.6", "F"), ("X-2", "0.6", "3", "F"), ("1993-DOT-TH1 [TEST HOLE 1]", "0", "36", "U"),
                   ("1979-DOT-TH2", "0", "2.1", "SF"), ("1979-DOT-TH2", "2.1", "6.1", "U"), ("1993-DOT-TH1 [TH 93-1]", "2.1", "6.6", "F"),
                   ("Z-9", "", "", "")], got
    d = {r[h["Borehole"]]: r[h["Interval_Description"]] for r in out[1:]}
    assert "bottom of the hole" in d["1992-DOT-TH1"] and "Visible_Ice_Presence=1" in d["1992-DOT-TH1"]
    assert "Massive_Ice_Presence=1" in d["1993-DOT-TH1 [TH 93-1]"]
    assert A.frozen_of([{"extra": {"FrozenStatus": "SF"}}])[0] == "seasonal" and A.frozen_of([{"extra": {"FrozenStatus": "U"}}])[0] == "unfrozen"
    o = OV[BETHEL]
    assert o["kind"] == "layer" and o["columns"]["Borehole"]["role"] == "feature"
    assert {o["columns"][c]["role"] for c in ("Interval_Top_m", "Interval_Bottom_m", "Interval_Description")} == {
        "depth_top", "depth_bottom", "interval_description"}
