"""Make the coarse land mask the at-sea detector of hpc/linkage.py uses (hpc/data/land_mask_0p01.npz). Run once, on a computer that has
pyogrio, Pillow and numpy (the schema venv has all three); the result is a small file that travels with the code.

Input: Natural Earth 1:10m land polygons (public domain, naturalearthdata.com), a copy of which the authors keep in the arcticbeach project
(arcticbeach/data/naturalearth/ne_10m_land/ne_10m_land.shp). Nothing is downloaded.
Output: a 0.01 degree grid north of 40 N, row 0 = 40 N, column 0 = 180 W, 1 = land, bit-packed, with step / lat0 / lon0 / shape.
  schema/.venv/Scripts/python hpc/make_land_mask.py <path to ne_10m_land.shp> [--out hpc/data/land_mask_0p05.npz] [--step 0.05]

The mask is coarse (1 km): a point is called 'at sea' only when no land pixel lies within max(its uncertainty, 3 km), so coasts and
lagoons are never flagged. It is a plausibility screen for coordinate errors, not a coastline.
"""
import argparse
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from pyogrio import raw as pyraw

LAT0, LAT1 = 40.0, 90.0


def rings_of(wkb):
    """[(exterior, [holes])] polygons of a 2D (Multi)Polygon WKB; rings are lists of (lon, lat)."""
    order = "<" if wkb[0] == 1 else ">"
    typ = struct.unpack(order + "I", wkb[1:5])[0] % 1000
    pos = 5
    polys = []

    def read_poly(pos):
        n_rings = struct.unpack(order + "I", wkb[pos:pos + 4])[0]
        pos += 4
        rings = []
        for _ in range(n_rings):
            n = struct.unpack(order + "I", wkb[pos:pos + 4])[0]
            pos += 4
            pts = np.frombuffer(wkb, dtype=order + "f8", count=2 * n, offset=pos).reshape(n, 2)
            pos += 16 * n
            rings.append(pts)
        return rings, pos

    if typ == 3:
        rings, pos = read_poly(pos)
        polys.append((rings[0], rings[1:]))
    elif typ == 6:
        n = struct.unpack(order + "I", wkb[pos:pos + 4])[0]
        pos += 4
        for _ in range(n):
            pos += 5                      # byte order + type of the member polygon
            rings, pos = read_poly(pos)
            polys.append((rings[0], rings[1:]))
    return polys


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("shp")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "data" / "land_mask_0p01.npz"))
    ap.add_argument("--step", type=float, default=0.01)
    a = ap.parse_args()
    meta, fids, geoms, fields = pyraw.read(a.shp)
    step = a.step
    ncol, nrow = int(round(360.0 / step)), int(round((LAT1 - LAT0) / step))
    img = Image.new("L", (ncol, nrow), 0)
    draw = ImageDraw.Draw(img)

    def px(ring):
        return [((lon + 180.0) / step, (LAT1 - lat) / step) for lon, lat in ring]

    n_poly = 0
    for g in geoms:
        if g is None:
            continue
        for ext, holes in rings_of(bytes(g)):
            if ext[:, 1].max() < LAT0:
                continue
            draw.polygon(px(ext), fill=1, outline=1)
            for h in holes:
                draw.polygon(px(h), fill=0, outline=0)
            n_poly += 1
    arr = np.array(img, dtype=np.uint8)[::-1]          # row 0 = LAT0 (south)
    np.savez_compressed(a.out, bits=np.packbits(arr.astype(bool).ravel()), shape=np.array(arr.shape), step=step, lat0=LAT0, lon0=-180.0)
    print(f"{n_poly} polygons -> {arr.shape} grid, land fraction {arr.mean():.3f}, written to {a.out} ({Path(a.out).stat().st_size / 1024:.0f} KB)")
    # spot checks (must be land / sea)
    def is_land(lat, lon):
        return bool(arr[int((lat - LAT0) / step), int((lon + 180.0) / step)])
    for name, lat, lon, want in (("Lena delta", 72.6, 126.0, True), ("Laptev Sea", 76.5, 125.0, False), ("Herschel Island", 69.58, -139.1, True),
                                 ("Beaufort Sea", 72.5, -140.0, False), ("Yukon", 63.0, -135.0, True), ("Chukotka", 67.5, 170.0, True),
                                 ("Bering Sea", 62.0, -175.0, False), ("Svalbard", 78.2, 15.6, True)):
        print(f"  {name:16s} land={is_land(lat, lon)} (expected {want})")


if __name__ == "__main__":
    main()
