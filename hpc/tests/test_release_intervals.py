"""Tests of the logged intervals in the analysis layer (2026-10-29): release/probe_loader/probe.py returns the values read from borehole
logs with their interval's place and depth, leaves them out with logged=False, and still reads a release without intervals. A tiny
synthetic release is written to a temporary folder (CSV). No database, no network.

  python -B hpc/tests/run_all.py hpc/tests/test_release_intervals.py
"""
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "release" / "probe_loader"))
import probe  # noqa: E402

PLACE = dict(site_name="S", location_uncertainty_m=100.0, material_type_code="MAT_SED")


def _release(with_intervals=True):
    d = Path(tempfile.mkdtemp(prefix="probe_rel_"))
    for sub in ("analysis", "dictionary"):
        (d / sub).mkdir()
    pd.DataFrame([dict(sample_id="smp1", label="a", lat=69.0, lon=-134.0, depth_top_m=1.0, depth_bottom_m=1.2, depth_m=1.1, **PLACE)]
                 ).to_csv(d / "analysis" / "samples.csv", index=False)
    vals = [dict(measurement_id="m1", sample_id="smp1", variable_code="visible_ice_content", value=20.0, is_derived=0, source_id="src:a")]
    if with_intervals:
        pd.DataFrame([dict(interval_id="iv1", label="b", lat=69.5, lon=-135.0, depth_top_m=2.0, depth_bottom_m=3.0, depth_m=2.5, **PLACE)]
                     ).to_csv(d / "analysis" / "intervals.csv", index=False)
        vals[0]["interval_id"] = None
        vals.append(dict(measurement_id="m2", sample_id=None, interval_id="iv1", variable_code="visible_ice_content", value=40.0,
                         is_derived=0, source_id="src:b"))
    pd.DataFrame(vals).to_csv(d / "analysis" / "cryostratigraphy.csv", index=False)
    pd.DataFrame([dict(code="visible_ice_content", family="cryostratigraphy", n_values=len(vals))]).to_csv(
        d / "dictionary" / "variables.csv", index=False)
    return probe.Release(d)


def test_logged_values_carry_interval_place():
    v = _release().values("visible_ice_content")
    assert len(v) == 2
    iv = v[v.interval_id == "iv1"].iloc[0]
    assert (iv.lat, iv.depth_m, iv.value) == (69.5, 2.5, 40.0)
    assert v[v.sample_id == "smp1"].iloc[0].lat == 69.0


def test_bbox_and_depth_apply_to_logged_values():
    db = _release()
    assert list(db.values("visible_ice_content", bbox=(69.4, 70, -136, -134.5)).measurement_id) == ["m2"]
    assert list(db.values("visible_ice_content", depth=(0, 1.5)).measurement_id) == ["m1"]


def test_logged_false_keeps_samples_only():
    assert list(_release().values("visible_ice_content", logged=False).measurement_id) == ["m1"]


def test_zone_travels_with_values_when_released():
    db = _release()
    for name in ("samples", "intervals"):
        p = db.path / "analysis" / f"{name}.csv"
        pd.read_csv(p).assign(permafrost_zone="continuous").to_csv(p, index=False)
    assert set(db.values("visible_ice_content").permafrost_zone) == {"continuous"}
    assert "permafrost_zone" not in _release().values("visible_ice_content")


def test_release_without_intervals_still_reads():
    db = _release(with_intervals=False)
    assert list(db.values("visible_ice_content").measurement_id) == ["m1"]
    assert db.intervals.empty
