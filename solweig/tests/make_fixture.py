"""Build a small SYNTHETIC test area (not real data) for exercising the pipeline.

600 m x 600 m: a 4x4 street grid, building blocks (one row of tall towers so one
street is well shaded), a tree-lined street, a staircase shortcut, a steep hill,
a raised kerb and a cobblestone street.

The layout is drawn in a local frame (491000, 5458000 in UTM 10N) and can be moved
anywhere with ``main(out, origin=(x, y), crs=...)``, e.g. onto a campus. Besides the
rasters it writes area.osm with streets, building footprints (with heights) and trees,
so the OpenStreetMap surface builder can be tested too.
"""
from __future__ import annotations

import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin

X0, Y0, SIZE, RES = 491000.0, 5458000.0, 600.0, 2.0
STREETS_X = [491050, 491200, 491350, 491500]
STREETS_Y = [5458050, 5458200, 5458350, 5458500]
HALF_ROW = 12  # building setback from street centre-line
PLACE = {"origin": (X0, Y0), "crs": "EPSG:26910"}  # where the local frame is placed


def shift(x, y):
    return x - X0 + PLACE["origin"][0], y - Y0 + PLACE["origin"][1]


def grids():
    n = int(SIZE / RES)
    xs = X0 + (np.arange(n) + 0.5) * RES
    ys = Y0 + SIZE - (np.arange(n) + 0.5) * RES
    X, Y = np.meshgrid(xs, ys)
    ground = 50 + 0.01 * (X - X0)
    hill = (Y > 5458400) & (X > 491300)
    ground = ground + np.where(hill, np.clip(0.12 * (X - 491350), 0, 18), 0)

    near_street = np.zeros_like(X, bool)
    for sx in STREETS_X:
        near_street |= np.abs(X - sx) < HALF_ROW
    for sy in STREETS_Y:
        near_street |= np.abs(Y - sy) < HALF_ROW
    stair_gap = (np.abs(X - 491125) < 6) & (Y > 5458200) & (Y < 5458350)
    inside = (X > 491050) & (X < 491500) & (Y > 5458050) & (Y < 5458500)
    bld = inside & ~near_street & ~stair_gap
    height = np.where(bld, 12.0, 0.0)
    # tall towers along the west side of the x=491200 street -> shaded afternoon walk
    height = np.where(bld & (X > 491150) & (X < 491200 - HALF_ROW), 45.0, height)
    dsm = ground + height

    cdsm = np.zeros_like(X)
    trees = (np.abs(Y - 5458200 - 9) < 4) & (np.abs(((X - X0) % 16) - 8) < 4) & ~bld
    cdsm[trees] = 10.0
    return ground.astype(np.float32), dsm.astype(np.float32), cdsm.astype(np.float32)


def write_tif(path, a):
    with rasterio.open(path, "w", driver="GTiff", height=a.shape[0], width=a.shape[1], count=1,
                       dtype="float32", crs=PLACE["crs"], transform=from_origin(*shift(X0, Y0 + SIZE), RES, RES)) as d:
        d.write(a, 1)


def write_osm(path):
    to_ll = Transformer.from_crs(PLACE["crs"], "EPSG:4326", always_xy=True)
    nodes, ways = {}, []
    nid = [1000]

    def node(x, y, **tags):
        key = (round(x, 1), round(y, 1))
        if key in nodes and not tags:
            return nodes[key][0]
        nid[0] += 1
        if tags:  # tagged nodes (kerbs, trees, building corners) never merge with street nodes
            key = key + (nid[0],)
        lon, lat = to_ll.transform(*shift(x, y))
        nodes[key] = (nid[0], lon, lat, tags)
        return nid[0]

    names_x = ["Alder St", "Birch St", "Cedar St", "Dogwood St"]
    names_y = ["1st Ave", "2nd Ave", "3rd Ave", "4th Ave"]
    for sx, name in zip(STREETS_X, names_x):
        pts = [node(sx, sy) for sy in STREETS_Y]
        for a, b in zip(pts, pts[1:]):
            ways.append(([a, b], {"highway": "residential", "name": name}))
    for sy, name in zip(STREETS_Y, names_y):
        pts = [node(sx, sy) for sx in STREETS_X]
        for a, b in zip(pts, pts[1:]):
            tags = {"highway": "residential", "name": name}
            if name == "1st Ave":
                tags["surface"] = "sett"  # cobblestones
            ways.append(([a, b], tags))
    # staircase shortcut through the block west of Birch St, between 2nd and 3rd Ave
    a = node(491125, 5458200)
    b = node(491125, 5458350)
    ways[:] = [w for w in ways]  # 2nd/3rd Ave segments get split at the new nodes below
    split = []
    for nds, tags in ways:
        if tags.get("name") in ("2nd Ave", "3rd Ave") and len(nds) == 2:
            n0, n1 = nds
            mid = a if tags["name"] == "2nd Ave" else b
            (x_a, _), (x_b, _) = [k for k, v in nodes.items() if v[0] == n0][0], [k for k, v in nodes.items() if v[0] == n1][0]
            if min(x_a, x_b) < 491125 < max(x_a, x_b):
                split += [([n0, mid], tags), ([mid, n1], tags)]
                continue
        split.append((nds, tags))
    ways[:] = split
    s0, s1 = node(491125, 5458265), node(491125, 5458285)
    ways.append(([a, s0], {"highway": "footway"}))
    ways.append(([s0, s1], {"highway": "steps", "step_count": "40", "handrail": "yes"}))
    ways.append(([s1, b], {"highway": "footway"}))
    # raised kerb (no curb cut) on Cedar St just north of 2nd Ave
    k1 = node(491350, 5458215, barrier="kerb", kerb="raised")
    c0, c1 = node(491350, 5458200), node(491350, 5458350)
    ways[:] = [(nds, t) for nds, t in ways if nds != [c0, c1]]
    ways += [([c0, k1], {"highway": "residential", "name": "Cedar St"}),
             ([k1, c1], {"highway": "residential", "name": "Cedar St"})]
    # building footprints matching the DSM blocks, and street trees along 2nd Ave
    for x0, x1 in zip(STREETS_X, STREETS_X[1:]):
        for y0, y1 in zip(STREETS_Y, STREETS_Y[1:]):
            xa, xb, ya, yb = x0 + HALF_ROW, x1 - HALF_ROW, y0 + HALF_ROW, y1 - HALF_ROW
            parts = [(xa, xb, 12.0)]
            if x0 == 491050:  # tall towers next to Birch St
                parts = [(xa, 491150, 12.0), (491150, xb, 45.0)]
                if y0 == 5458200:  # leave the staircase gap
                    parts = [(xa, 491119, 12.0), (491131, 491150, 12.0), (491150, xb, 45.0)]
            for pa, pb, h in parts:
                ring = [node(pa, ya, _b=f"{pa},{ya},{h}"), node(pb, ya, _b=f"{pb},{ya},{h}"),
                        node(pb, yb, _b=f"{pb},{yb},{h}"), node(pa, yb, _b=f"{pa},{yb},{h}")]
                ways.append((ring + ring[:1], {"building": "yes", "height": f"{h:g}"}))
    for x in range(491000 + 8, 491600, 16):
        if not any(abs(x - sx) < HALF_ROW for sx in STREETS_X):
            node(x, 5458209, natural="tree", height="10", diameter_crown="8")
    return nodes, ways, to_ll


def osm_xml(nodes, ways):
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="fixture">']
    for nid, lon, lat, tags in nodes.values():
        tags = {k: v for k, v in tags.items() if not k.startswith("_")}
        if tags:
            out.append(f'<node id="{nid}" lat="{lat:.7f}" lon="{lon:.7f}" version="1">')
            out += [f"<tag k={quoteattr(k)} v={quoteattr(v)}/>" for k, v in tags.items()]
            out.append("</node>")
        else:
            out.append(f'<node id="{nid}" lat="{lat:.7f}" lon="{lon:.7f}" version="1"/>')
    for i, (nds, tags) in enumerate(ways):
        out.append(f'<way id="{5000 + i}" version="1">')
        out += [f'<nd ref="{n}"/>' for n in nds]
        out += [f"<tag k={quoteattr(k)} v={quoteattr(v)}/>" for k, v in tags.items()]
        out.append("</way>")
    out.append("</osm>")
    return "\n".join(out)


def main(out_dir, origin=None, crs=None):
    PLACE["origin"] = origin or (X0, Y0)  # reset each call: placement must not leak between callers
    PLACE["crs"] = crs or "EPSG:26910"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ground, dsm, cdsm = grids()
    write_tif(out / "dem.tif", ground)
    write_tif(out / "dsm.tif", dsm)
    write_tif(out / "cdsm.tif", cdsm)
    nodes, ways, _ = write_osm(None)
    (out / "area.osm").write_text(osm_xml(nodes, ways))
    print("fixture written to", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/fixture")
