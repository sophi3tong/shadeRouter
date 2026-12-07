"""Step 2: pedestrian network with hourly shade, slope and accessibility attributes.

For every walkable OpenStreetMap segment inside the SOLWEIG study area we store:

* sun[h]       share of the segment in direct sun at hour h (0..100), from the
               SOLWEIG rasters. Street centre-lines are sampled on both sidewalks
               (offset +/- --sidewalk-offset metres) and the shadier side is kept,
               since a pedestrian can pick either sidewalk.
* rise / gain / loss / up_max / down_max
               from a ground DEM sampled every 2 m; grades measured over 10 m windows.
* steps, step_count, handrail, ramp, kerb, surface, smoothness, width,
  wheelchair, incline, crossing, covered/tunnel/indoor     from OSM tags.

    python -m pipeline.build_network --shade-dir data/shade --dem data/ground_dem.tif --out data/network.json
    # offline / reproducible: --osm-file area.osm (export from openstreetmap.org or Overpass)
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

import networkx as nx
import numpy as np
import osmnx as ox
from pyproj import Transformer
from shapely.geometry import LineString

from .common import apply_affine, ElevationGrid, ShadeStack, load_elevation, load_shade_stack

WAY_TAGS = [
    "highway", "name", "footway", "sidewalk", "steps", "step_count", "handrail",
    "ramp", "ramp:wheelchair", "incline", "surface", "smoothness", "width",
    "wheelchair", "kerb", "crossing", "covered", "tunnel", "indoor", "bridge",
    "access", "foot", "lit", "tactile_paving", "layer",
]
NODE_TAGS = ["highway", "kerb", "barrier", "crossing", "wheelchair", "tactile_paving", "ref"]

WALKABLE = {
    "footway", "path", "pedestrian", "steps", "living_street", "residential",
    "service", "unclassified", "tertiary", "tertiary_link", "secondary",
    "secondary_link", "primary", "primary_link", "track", "cycleway", "corridor",
    "elevator", "crossing", "trunk", "trunk_link", "road",
}
# Street centre-lines: pedestrians actually walk on the sidewalks either side.
ROAD_TYPES = {
    "residential", "service", "unclassified", "tertiary", "tertiary_link",
    "secondary", "secondary_link", "primary", "primary_link", "trunk", "trunk_link", "road",
}
SAMPLE_STEP_M = 2.0
GRADE_WINDOW_M = 10.0
MAX_PLAUSIBLE_GRADE = 0.35


def first(v):
    """osmnx turns tags into lists when it merges ways; take the first value."""
    if isinstance(v, (list, tuple)):
        v = next((x for x in v if x is not None), None)
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v


def parse_float(v):
    v = first(v)
    if v is None:
        return None
    m = re.search(r"-?\d+(\.\d+)?", str(v))
    return float(m.group()) if m else None


def load_graph(args, bbox_ll) -> nx.MultiDiGraph:
    ox.settings.useful_tags_way = sorted(set(ox.settings.useful_tags_way) | set(WAY_TAGS))
    ox.settings.useful_tags_node = sorted(set(ox.settings.useful_tags_node) | set(NODE_TAGS))
    if args.osm_file:
        G = ox.graph_from_xml(args.osm_file, bidirectional=True, simplify=False, retain_all=True)
        drop = []
        for u, v, k, d in G.edges(keys=True, data=True):
            hw = first(d.get("highway"))
            foot, access = first(d.get("foot")), first(d.get("access"))
            if hw not in WALKABLE or foot in ("no", "private") or (
                access in ("no", "private") and foot not in ("yes", "designated")
            ):
                drop.append((u, v, k))
        G.remove_edges_from(drop)
        G.remove_nodes_from([n for n in list(G.nodes) if G.degree(n) == 0])
    else:
        G = ox.graph_from_bbox(bbox_ll, network_type="walk", simplify=False, retain_all=True)
    G = ox.simplify_graph(
        G,
        node_attrs_include=["kerb", "barrier", "crossing"],
        edge_attrs_differ=["highway", "name", "surface", "wheelchair", "incline", "step_count", "footway"],
    )
    largest = max(nx.weakly_connected_components(G), key=len)
    return G.subgraph(largest).copy()


def densify(line: LineString) -> np.ndarray:
    n = max(2, int(math.ceil(line.length / SAMPLE_STEP_M)) + 1)
    d = np.linspace(0, line.length, n)
    return np.array([line.interpolate(x).coords[0] for x in d]), d


def edge_shade(line: LineString, is_road: bool, offset: float, shade: ShadeStack):
    """Per-hour sun fraction (0..1) or None when the segment is outside the model."""
    lines = [line]
    if is_road and offset > 0 and line.length > 1:
        lines = [ln for ln in (line.offset_curve(offset), line.offset_curve(-offset)) if not ln.is_empty]
        lines = lines or [line]
    best = None
    for ln in lines:
        pts, _ = densify(ln)
        s = shade.sample(pts[:, 0], pts[:, 1])  # (hours, points)
        valid = np.isfinite(s[0])
        if valid.mean() < 0.5:
            continue
        side = np.nanmean(s[:, valid], axis=1)
        best = side if best is None else np.minimum(best, side)
    return best


def edge_profile(pts: np.ndarray, dist: np.ndarray, elev: ElevationGrid):
    z = elev.sample(pts[:, 0], pts[:, 1]).astype(float)
    ok = np.isfinite(z)
    if ok.sum() < 2:
        return None
    z = np.interp(dist, dist[ok], z[ok])
    if len(z) >= 5:  # light smoothing to remove 1 m DEM noise
        k = np.ones(5) / 5
        z = np.convolve(np.pad(z, 2, mode="edge"), k, mode="valid")
    w = max(1, int(round(GRADE_WINDOW_M / SAMPLE_STEP_M)))
    if len(z) > w:
        g = (z[w:] - z[:-w]) / np.maximum(dist[w:] - dist[:-w], 1e-6)
    else:
        g = np.array([(z[-1] - z[0]) / max(dist[-1], 1e-6)])
    g = np.clip(g, -MAX_PLAUSIBLE_GRADE, MAX_PLAUSIBLE_GRADE)
    dz = np.diff(z)
    return {
        "z0": float(z[0]),
        "z1": float(z[-1]),
        "gain": float(dz[dz > 0].sum()),
        "loss": float(-dz[dz < 0].sum()),
        "up_max": float(max(g.max(), 0)),
        "down_max": float(max(-g.min(), 0)),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shade-dir", default="data/shade")
    ap.add_argument("--dem", help="Bare-ground DEM (from pipeline.dem_from_lidar). Preferred.")
    ap.add_argument("--dsm", help="Fallback elevation source if no DEM (roofs are filtered out)")
    ap.add_argument("--osm-file", help="Local .osm XML instead of downloading from Overpass")
    ap.add_argument("--sidewalk-offset", type=float, default=6.0, help="metres from street centre-line")
    ap.add_argument("--out", default="data/network.json")
    args = ap.parse_args(argv)

    shade = load_shade_stack(args.shade_dir)
    crs = shade.crs
    to_ll = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    _, h, w = shade.values.shape
    (x0, x1), (y0, y1) = apply_affine(shade.transform, [0, w], [0, h])
    lons, lats = to_ll.transform([x0, x1, x0, x1], [y0, y0, y1, y1])
    bbox_ll = (min(lons), min(lats), max(lons), max(lats))

    elev = None
    if args.dem:
        elev = load_elevation(args.dem)
    elif args.dsm:
        elev = load_elevation(args.dsm, suppress_roofs=True)
    else:
        print("WARNING: no --dem/--dsm given; slopes will come only from OSM incline tags.")

    G = load_graph(args, bbox_ll)
    G = ox.project_graph(G, to_crs=crs)
    U = ox.convert.to_undirected(G)
    print(f"Network: {U.number_of_nodes()} nodes, {U.number_of_edges()} edges")

    def ll(x, y):
        lon, lat = to_ll.transform(x, y)
        return [round(lon, 7), round(lat, 7)]

    nodes_out = {}
    for n, d in U.nodes(data=True):
        z = float(elev.sample([d["x"]], [d["y"]])[0]) if elev else None
        nodes_out[str(n)] = {
            "ll": ll(d["x"], d["y"]),
            "z": None if z is None or math.isnan(z) else round(z, 2),
            # barrier=kerb without a kerb=* height is a kerb of unknown type
            "kerb": first(d.get("kerb")) or ("unknown" if first(d.get("barrier")) == "kerb" else None),
            "crossing": first(d.get("crossing")),
        }

    edges_out = []
    no_shade = 0
    for u, v, k, d in U.edges(keys=True, data=True):
        if "geometry" in d:
            line = d["geometry"]
        else:
            line = LineString([(U.nodes[u]["x"], U.nodes[u]["y"]), (U.nodes[v]["x"], U.nodes[v]["y"])])
        # make geometry run u -> v
        ux, uy = U.nodes[u]["x"], U.nodes[u]["y"]
        c = list(line.coords)
        if math.dist(c[0], (ux, uy)) > math.dist(c[-1], (ux, uy)):
            line = LineString(c[::-1])

        hw = first(d.get("highway"))
        covered = first(d.get("covered")) in ("yes", "arcade", "colonnade") or first(d.get("tunnel")) in (
            "yes", "building_passage") or first(d.get("indoor")) == "yes" or hw in ("corridor", "elevator")
        sun = None if covered else edge_shade(line, hw in ROAD_TYPES and first(d.get("footway")) is None,
                                              args.sidewalk_offset, shade)
        if covered:
            sun = np.zeros(len(shade.hours))
        if sun is None:
            no_shade += 1

        pts, dist = densify(line)
        prof = edge_profile(pts, dist, elev) if elev else None
        incline = first(d.get("incline"))
        inc = parse_float(incline)
        if inc is not None and "%" not in str(incline) and "°" in str(incline):
            inc = math.tan(math.radians(inc)) * 100
        e = {
            "u": str(u), "v": str(v),
            "len": round(line.length, 2),
            "geom": [ll(x, y) for x, y in line.coords],
            "name": first(d.get("name")),
            "hw": hw,
            "footway": first(d.get("footway")),
            "sun": None if sun is None else [int(round(s * 100)) for s in sun],
            "covered": bool(covered),
            "steps": hw == "steps",
            "step_count": parse_float(d.get("step_count")),
            "handrail": first(d.get("handrail")),
            "ramp": first(d.get("ramp:wheelchair")) or first(d.get("ramp")),
            "surface": first(d.get("surface")),
            "smoothness": first(d.get("smoothness")),
            "width": parse_float(d.get("width")),
            "wheelchair": first(d.get("wheelchair")),
            "kerb": first(d.get("kerb")),
            "crossing": first(d.get("crossing")),
            "incline_tag": incline,
            "lit": first(d.get("lit")),
        }
        if prof:
            e.update(rise=round(prof["z1"] - prof["z0"], 2), gain=round(prof["gain"], 2),
                     loss=round(prof["loss"], 2), up_max=round(prof["up_max"], 4),
                     down_max=round(prof["down_max"], 4))
        else:
            e.update(rise=0.0, gain=0.0, loss=0.0, up_max=0.0, down_max=0.0)
        if inc is not None and hw != "steps":  # a mapped incline overrides a gentler DEM estimate
            g = abs(inc) / 100
            e["up_max"] = max(e["up_max"], g)
            e["down_max"] = max(e["down_max"], g)
        edges_out.append(e)

    lons = [n["ll"][0] for n in nodes_out.values()]
    lats = [n["ll"][1] for n in nodes_out.values()]
    meta = json.loads((Path(args.shade_dir) / "shade_meta.json").read_text())
    out = {
        "meta": {
            "date": shade.date, "hours": shade.hours, "utc_offset": meta.get("utc_offset"),
            "bounds": [min(lons), min(lats), max(lons), max(lats)],
            "center": [float(np.mean(lons)), float(np.mean(lats))],
            "has_elevation": elev is not None,
        },
        "nodes": nodes_out,
        "edges": edges_out,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, separators=(",", ":")))
    print(f"Wrote {args.out}: {len(edges_out)} edges ({no_shade} outside shade model)")


if __name__ == "__main__":
    main()
