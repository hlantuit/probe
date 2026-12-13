"""Synthetic PSDB databases for hpc/tests/test_linkage.py: the real DDL (schema/ddl/schema.sql) filled by small helpers, plus a background of
unrelated features so that name and location rarity (the u of the evidence weights) look like the real database.

Run with the schema venv:  schema/.venv/Scripts/python hpc/tests/test_linkage.py
"""
from __future__ import annotations

import math
import random
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PSDB = HERE.parents[1]
sys.path.insert(0, str(PSDB / "schema"))
from gidb import gpkg, ids  # noqa: E402

DDL = (PSDB / "schema" / "ddl" / "schema.sql").read_text(encoding="utf-8")


def create_db(path):
    path = Path(path)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    gpkg.init(con)
    con.executescript(DDL)
    con.execute("INSERT INTO psdb_meta VALUES ('schema_version', '0.2.0')")
    con.commit()
    return con


class Fixture:
    def __init__(self, path):
        self.con = create_db(path)
        self.n = 0
        self.sources = set()
        self.feat = {}            # key -> (sf_id, site_id)
        self.samples = {}         # (feature key, label) -> sample_id

    # ---- sources ---------------------------------------------------------------------------------------------------
    def source(self, sid, citation=None, doi=None, year=2000):
        if sid in self.sources:
            return sid
        self.sources.add(sid)
        self.con.execute("INSERT INTO source (source_id, source_type, doi, citation, year) VALUES (?,?,?,?,?)",
                         (sid, "dataset", doi, citation or f"{sid.split(':')[-1].capitalize()}author, A (2000): Title of {sid}. Publisher", year))
        return sid

    # ---- features ------------------------------------------------------------------------------------------------------
    def feature(self, key, label, lat, lon, src, unc=10.0, typ="core", date=None, date_end=None, camp=None, note=None, elev=None,
                total_len=None, country=None, site_name=None, igsn=None, altids=(), region=None, occ=True):
        if occ:
            self.source(src)
        sid, fid = ids.stable("site", key), ids.stable("sf", key)
        self.con.execute(
            "INSERT INTO site (site_id, name, lat, lon, location_accuracy_code, location_uncertainty_m, uncertainty_basis, country_code, "
            "region, known_only_from_literature) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, site_name or label, lat, lon, "precise_method_unstated", unc, "inferred_from_decimal_precision", country, region,
             1 if typ == "literature_site_record" else 0))
        note_txt = note if note is not None else (f"event as given: {label}; campaign {camp}" if camp is not None else f"event as given: {label}; campaign None")
        self.con.execute(
            "INSERT INTO sampling_feature (sf_id, site_id, sf_type_code, label_as_given, lat, lon, location_accuracy_code, "
            "location_uncertainty_m, uncertainty_basis, date_start, date_end, surface_elevation_m, total_length_m, note, igsn) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fid, sid, typ, label, lat, lon, "precise_method_unstated", unc, "inferred_from_decimal_precision", date, date_end, elev,
             total_len, note_txt, igsn))
        for sch, ident in altids:
            self.con.execute("INSERT INTO alternate_identifier VALUES ('sampling_feature', ?, ?, ?, NULL)", (fid, sch, ident))
        if occ:
            self.con.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator, label_as_given) "
                             "VALUES (?,?,?,?,?,?)", (ids.stable("occ", "sf", key, src), "sampling_feature", fid, src, f"row {label}", label))
        self.feat[key] = (fid, sid)
        return fid

    def occurrence(self, key, src, lat_as_given, lon_as_given):
        """As-given coordinates of the occurrence of feature `key` in source `src` (created when the feature has no row from `src` yet)."""
        fid, _ = self.feat[key]
        self.source(src)
        oid = ids.stable("occ", "sf", key, src)
        n = self.con.execute("UPDATE occurrence SET lat_as_given = ?, lon_as_given = ? WHERE occurrence_id = ?",
                             (str(lat_as_given), str(lon_as_given), oid)).rowcount
        if not n:
            self.con.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator, label_as_given, lat_as_given, "
                             "lon_as_given) VALUES (?,?,?,?,?,?,?,?)", (oid, "sampling_feature", fid, src, f"row {key}", key, str(lat_as_given), str(lon_as_given)))

    # ---- samples ------------------------------------------------------------------------------------------------------------
    def sample(self, fkey, label, src, depth=None, unit="m", meas=None, mat="MAT_SED", elev=None, dup=0):
        """depth: float (point) or (top, bottom); meas: {variable: (value_as_given, unit_as_given)}."""
        fid, _ = self.feat[fkey]
        sid = ids.stable("smp", fkey, label, src, str(depth), dup)
        self.con.execute("INSERT INTO sample (sample_id, label, sf_id, sample_kind, material_type_code, physical_status, existence_evidence) "
                         "VALUES (?,?,?,?,?,?,?)", (sid, label, fid, "field_sample", mat, "unknown", "listed_in_dataset"))
        if depth is not None:
            top, bot, val = (depth[0], depth[1], None) if isinstance(depth, tuple) else (None, None, depth)
            self.con.execute("INSERT INTO position (position_id, sample_id, axis, value, top, bottom, unit, basis, source_id) VALUES (?,?,?,?,?,?,?,?,?)",
                             (ids.stable("pos", sid), sid, "depth_below_surface", val, top, bot, unit, "as_given", src))
        if elev is not None:
            self.con.execute("INSERT INTO position (position_id, sample_id, axis, value, unit, basis, source_id) VALUES (?,?,?,?,?,?,?)",
                             (ids.stable("pos", sid, "e"), sid, "elevation_asl", elev, "m", "as_given", src))
        occ = ids.stable("occ", "smp", sid, src)
        self.con.execute("INSERT INTO occurrence (occurrence_id, entity_kind, entity_id, source_id, source_locator, label_as_given) VALUES (?,?,?,?,?,?)",
                         (occ, "sample", sid, src, f"row {label}", label))
        for var, (given, u) in (meas or {}).items():
            try:
                num = float(str(given).replace(",", "."))
            except ValueError:
                num = None
            self.con.execute(
                "INSERT INTO measurement (measurement_id, sample_id, variable_code, variable_as_given, statistic, value_as_given, unit_as_given, value_num, "
                "source_id, source_locator, occurrence_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ids.stable("msr", sid, var, src), sid, var, var, "value", str(given), u, num, src, f'column "{var}"', occ))
        self.samples[(fkey, label, src)] = sid
        return sid

    def profile(self, fkey, src, depths, values, unit="m", labels=None, prefix="S"):
        """depths: list of floats or (top, bottom); values: {var: [value_as_given...]} (same length)."""
        out = []
        for k, d in enumerate(depths):
            meas = {var: (vals[k], u) for var, (vals, u) in values.items()}
            out.append(self.sample(fkey, (labels[k] if labels else f"{prefix}-{k + 1}"), src, d, unit, meas))
        return out

    # ---- background -----------------------------------------------------------------------------------------------------------
    def background(self, n=3000, seed=5, src="src:bg", lat_range=(55.0, 75.0), lon_range=(-170.0, 170.0)):
        """n unrelated features with unique labels (what makes a rare name rare), one source, a few samples each."""
        rng = random.Random(seed)
        self.source(src)
        for k in range(n):
            lat, lon = rng.uniform(*lat_range), rng.uniform(*lon_range)
            key = f"bg{k}"
            self.feature(key, f"BG{rng.randint(100, 99999)}-{k}", round(lat, 5), round(lon, 5), src, unc=rng.choice([10.0, 50.0, 200.0, 1000.0]),
                         typ=rng.choice(["core", "borehole", "pit", "exposure"]), date=str(rng.randint(1960, 2020)))
            if k % 10 == 0:
                depth = rng.uniform(0.1, 3.0)
                self.sample(key, f"bg-{k}-1", src, round(depth, 2), "m", {"total_organic_carbon": (f"{rng.uniform(0.1, 30):.2f}", "%")})

    def commit(self):
        self.con.commit()

    def close(self):
        self.con.commit()
        self.con.close()


def hav(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(a))
