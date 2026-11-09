"""Download, save and load the walkable street graph."""

from __future__ import annotations

import logging
import pickle
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
from shapely.geometry import Point

log = logging.getLogger("pedroute.graph")

# OSM way tags kept on edges (needed for route factors and directions).
EXTRA_WAY_TAGS = ["lit", "surface", "covered", "indoor", "footway", "sidewalk", "crossing",
                  "incline", "wheelchair"]
# Don't merge consecutive segments when these differ, so stairs/crossings/street names stay
# separate edges.
KEEP_SPLIT = ["highway", "name", "footway", "lit", "surface", "covered", "tunnel", "indoor"]


def circle_polygon(lat: float, lon: float, radius_m: float):
    """A circle of radius_m metres around (lat, lon), as a lat/lon polygon."""
    pt = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326")
    utm = pt.estimate_utm_crs()
    return pt.to_crs(utm).buffer(radius_m).to_crs("EPSG:4326").iloc[0]


def area_polygon(area: dict):
    """Study-area boundary (lat/lon polygon) for one entry of `areas:` in config.yaml.

    Uses the OSM boundary of `place` grown by `buffer_m`; falls back to a circle of
    `radius_m` around `center` if the place name doesn't geocode to a polygon.
    """
    buffer_m = area.get("buffer_m", 150)
    if area.get("place"):
        try:
            gdf = ox.geocode_to_gdf(area["place"])
            geom = gdf.geometry.iloc[0]
            if geom.geom_type in ("Polygon", "MultiPolygon"):
                utm = gdf.estimate_utm_crs()
                grown = gpd.GeoSeries([geom], crs="EPSG:4326").to_crs(utm).buffer(buffer_m)
                log.info("Using OSM boundary for %r (+%d m)", area["place"], buffer_m)
                return grown.to_crs("EPSG:4326").iloc[0]
            log.warning("%r geocoded to a %s, not a polygon", area["place"], geom.geom_type)
        except Exception as exc:  # noqa: BLE001 - any geocoding failure -> fallback
            log.warning("Could not geocode %r (%s)", area["place"], exc)
    if not area.get("center"):
        raise ValueError("Area needs a `place` that geocodes to a polygon, or a `center`.")
    lat, lon = area["center"]
    log.info("Using a %d m circle around %s", area.get("radius_m", 1500), area["center"])
    return circle_polygon(lat, lon, area.get("radius_m", 1500))


def download_walk_graph(polygon) -> nx.MultiDiGraph:
    """Pedestrian network inside a polygon, keeping tags useful for routing."""
    ox.settings.useful_tags_way = sorted(set(ox.settings.useful_tags_way) | set(EXTRA_WAY_TAGS))
    G = ox.graph_from_polygon(polygon, network_type="walk", simplify=False)
    return ox.simplify_graph(G, edge_attrs_differ=KEEP_SPLIT)


def largest_component(G: nx.MultiDiGraph) -> nx.MultiDiGraph:
    """Keep only the biggest connected piece, so every snapped point can reach every other."""
    nodes = max(nx.weakly_connected_components(G), key=len)
    return G.subgraph(nodes).copy()


def save_graph(G: nx.MultiDiGraph, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(G, f, protocol=pickle.HIGHEST_PROTOCOL)


def load_graph(path: str | Path) -> nx.MultiDiGraph:
    with open(path, "rb") as f:
        return pickle.load(f)


class NearestNode:
    """Fast nearest-node lookup on a lat/lon graph (no scikit-learn needed)."""

    def __init__(self, G: nx.MultiDiGraph):
        self.ids = np.array(list(G.nodes))
        self.lat = np.radians([G.nodes[n]["y"] for n in self.ids])
        self.lon = np.radians([G.nodes[n]["x"] for n in self.ids])

    def __call__(self, lat: float, lon: float):
        lat, lon = np.radians(lat), np.radians(lon)
        a = (np.sin((self.lat - lat) / 2) ** 2
             + np.cos(lat) * np.cos(self.lat) * np.sin((self.lon - lon) / 2) ** 2)
        return self.ids[np.argmin(a)].item()
