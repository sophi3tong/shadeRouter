"""Score every edge for the route factors (shade, main roads, lighting, ...).

Each score lies in [0, 1] and is stored on the graph edge:

    canopy     share of the edge under trees / woodland
    green      share of the edge inside parks, gardens, lawns
    main_road  share of the edge within MAIN_ROAD_BUFFER_M of a main road (or on one)
    lit        1 = well lit (lit=yes or street lamps nearby), 0 = lit=no
    steps      1 if the edge is a staircase
    unpaved    1 if the surface is gravel, dirt, grass ...
    covered    1 if covered walkway, building passage or indoor corridor
    crossing   1 if the edge is a street crossing
"""

from __future__ import annotations

import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
import shapely

MAIN_HIGHWAYS = {"motorway", "trunk", "primary", "secondary", "tertiary",
                 "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
UNPAVED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "grass", "mud", "sand",
           "woodchips", "compacted", "pebblestone"}
CANOPY_TAGS = {"natural": {"wood", "tree_row", "scrub", "tree"}, "landuse": {"forest"}}
GREEN_TAGS = {"leisure": {"park", "garden", "nature_reserve", "common"},
              "landuse": {"grass", "recreation_ground", "meadow", "village_green"}}

MAIN_ROAD_BUFFER_M = 15
TREE_CROWN_M = 5
LAMP_RADIUS_M = 20
LAMP_SPACING_M = 30
STEP_M = 5


def tag_values(v) -> set[str]:
    """OSM tag value(s) as a set of strings; handles lists from merged edges and NaN."""
    if isinstance(v, (list, tuple, set)):
        return {str(x) for x in v if isinstance(x, str)}
    return {v} if isinstance(v, str) else set()


def _select(feats: gpd.GeoDataFrame, tags: dict[str, set[str]]) -> gpd.GeoDataFrame:
    if feats is None or not len(feats):
        return feats.iloc[:0] if feats is not None else gpd.GeoDataFrame(geometry=[])
    mask = np.zeros(len(feats), bool)
    for key, vals in tags.items():
        if key in feats.columns:
            mask |= feats[key].isin(vals).to_numpy()
    return feats[mask]


def _edge_samples(edges_m: gpd.GeoDataFrame, step: float):
    lengths = edges_m.length.to_numpy()
    n = np.maximum(2, np.ceil(lengths / step).astype(int) + 1)
    idx = np.repeat(np.arange(len(edges_m)), n)
    frac = np.concatenate([np.linspace(0, 1, k) for k in n])
    pts = shapely.line_interpolate_point(edges_m.geometry.to_numpy()[idx], frac, normalized=True)
    return pts, idx, n


def _hits(pts, geoms, distance: float = 0.0) -> np.ndarray:
    hit = np.zeros(len(pts), bool)
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return hit
    tree = shapely.STRtree(geoms)
    if distance:
        pairs = tree.query(pts, predicate="dwithin", distance=distance)
    else:
        pairs = tree.query(pts, predicate="intersects")
    hit[pairs[0]] = True
    return hit


def enrich_graph(G: nx.MultiDiGraph, feats: gpd.GeoDataFrame | None) -> None:
    """Add the factor scores to every edge of G, in place. `feats` is OSM features (lat/lon)."""
    edges = ox.graph_to_gdfs(G, nodes=False)
    crs = edges.estimate_utm_crs()
    edges_m = edges.to_crs(crs)
    feats_m = feats.to_crs(crs) if feats is not None and len(feats) else None

    pts, idx, n = _edge_samples(edges_m, STEP_M)
    share = lambda hit: np.bincount(idx, weights=hit, minlength=len(edges_m)) / n

    def layer(tags, geom_types):
        if feats_m is None:
            return []
        sel = _select(feats_m, tags)
        return list(sel.geometry[sel.geom_type.isin(geom_types)])

    polys = ("Polygon", "MultiPolygon")
    canopy_polys = layer(CANOPY_TAGS, polys)
    tree_pts_lines = layer(CANOPY_TAGS, ("Point", "LineString", "MultiLineString"))
    canopy = share(_hits(pts, canopy_polys) | _hits(pts, tree_pts_lines, TREE_CROWN_M))
    green = share(_hits(pts, layer(GREEN_TAGS, polys)))

    main_lines = layer({"highway": MAIN_HIGHWAYS}, ("LineString", "MultiLineString"))
    if "highway" in edges_m.columns:
        main_lines += [g for g, h in zip(edges_m.geometry, edges_m["highway"])
                       if tag_values(h) & MAIN_HIGHWAYS]
    near_main = share(_hits(pts, main_lines, MAIN_ROAD_BUFFER_M))

    lamps = layer({"highway": {"street_lamp"}}, ("Point",))
    if lamps:
        pairs = shapely.STRtree(lamps).query(edges_m.geometry.to_numpy(), predicate="dwithin",
                                             distance=LAMP_RADIUS_M)
        lamp_count = np.bincount(pairs[0], minlength=len(edges_m))
    else:
        lamp_count = np.zeros(len(edges_m))
    lengths = np.maximum(edges_m.length.to_numpy(), 1.0)
    lamp_score = np.clip(lamp_count * LAMP_SPACING_M / lengths, 0, 1)

    col = lambda name: edges[name] if name in edges.columns else [None] * len(edges)
    for i, ((u, v, k), hw, lit, surf, cov, tun, ind, fw) in enumerate(zip(
            edges.index, col("highway"), col("lit"), col("surface"), col("covered"),
            col("tunnel"), col("indoor"), col("footway"))):
        hw, lit, surf = tag_values(hw), tag_values(lit), tag_values(surf)
        is_main = bool(hw & MAIN_HIGHWAYS)
        if "yes" in lit or lit & {"24/7", "automatic", "sunset-sunrise"}:
            lit_score = 1.0
        elif lit == {"no"}:
            lit_score = 0.0
        else:  # unknown: use nearby lamps; roads are usually lit
            lit_score = max(lamp_score[i], 0.7 if hw - {"footway", "path", "steps", "track"} else 0.3)
        G.edges[u, v, k].update(
            canopy=round(float(canopy[i]), 3),
            green=round(float(green[i]), 3),
            main_road=1.0 if is_main else round(float(near_main[i]), 3),
            lit=round(float(lit_score), 3),
            steps=float("steps" in hw),
            unpaved=float(bool(surf & UNPAVED) or (not surf and "track" in hw)),
            covered=float(bool(tag_values(cov) - {"no"})
                          or bool(tag_values(tun) & {"building_passage", "yes"})
                          or bool(tag_values(ind) - {"no"}) or "corridor" in hw),
            crossing=float("crossing" in tag_values(fw)),
        )
