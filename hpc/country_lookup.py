"""Country of a point from the Natural Earth 1:10m admin-0 polygons (public domain; hpc/data/ne_10m_admin_0_countries.geojson, v5.1.2).

(critique 2026-11-04) country_code was empty for 47 % of the released samples and RU was set on 310 of about 21,900 samples east of
60 E: most sources do not print a country. The release takes the source's own code where there is one and this lookup elsewhere.
A point outside every polygon (a coastal site that the 1:10m coastline leaves at sea) takes the nearest country within NEAR_KM;
farther out it has none (offshore). Pure numpy + matplotlib: the psdb environment has no GIS library.
  from country_lookup import Countries; Countries().lookup(lats, lons) -> list of ISO 3166-1 alpha-2 codes or None
"""
import json
from pathlib import Path

import numpy as np
from matplotlib.path import Path as MPath

GEOJSON = Path(__file__).resolve().parent / "data" / "ne_10m_admin_0_countries.geojson"
NEAR_KM = 25.0


class Countries:
    def __init__(self, path=GEOJSON):
        self.parts = []                                    # (iso2, bbox, Path, vertices)
        for f in json.loads(Path(path).read_text(encoding="utf-8"))["features"]:
            p = f["properties"]
            iso = next((p.get(k) for k in ("ISO_A2_EH", "ISO_A2", "WB_A2") if p.get(k) and p.get(k) != "-99"), None)
            if not iso:
                continue
            g = f["geometry"]
            polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
            for poly in polys:
                ring = np.asarray(poly[0], dtype=float)    # outer ring; lakes inside a country are still that country
                bb = (ring[:, 0].min(), ring[:, 1].min(), ring[:, 0].max(), ring[:, 1].max())
                self.parts.append((iso, bb, MPath(ring), ring))

    def lookup(self, lats, lons):
        lat, lon = np.asarray(lats, dtype=float), np.asarray(lons, dtype=float)
        out = np.full(lat.shape, None, dtype=object)
        ok = ~(np.isnan(lat) | np.isnan(lon))
        for iso, (x0, y0, x1, y1), path, _ in self.parts:
            cand = ok & (out == None) & (lon >= x0) & (lon <= x1) & (lat >= y0) & (lat <= y1)   # noqa: E711
            if cand.any():
                idx = np.flatnonzero(cand)
                hit = path.contains_points(np.column_stack([lon[idx], lat[idx]]))
                out[idx[hit]] = iso
        # nearest country within NEAR_KM for points the coastline leaves at sea
        miss = np.flatnonzero(ok & (out == None))          # noqa: E711
        d = NEAR_KM / 111.0
        for i in miss:
            best, bd = None, NEAR_KM
            for iso, (x0, y0, x1, y1), _, ring in self.parts:
                dx = d / max(np.cos(np.radians(lat[i])), 0.05)
                if not (x0 - dx <= lon[i] <= x1 + dx and y0 - d <= lat[i] <= y1 + d):
                    continue
                km = np.hypot((ring[:, 0] - lon[i]) * np.cos(np.radians(lat[i])), ring[:, 1] - lat[i]).min() * 111.0
                if km < bd:
                    best, bd = iso, km
            out[i] = best
        return list(out)
