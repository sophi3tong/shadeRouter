"""Build pipeline: download the OSM walking network and named campus places, then save.

Run from the project folder:
    python scripts/build_graph.py                 # every area in config.yaml
    python scripts/build_graph.py --area western  # one area
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

if not __package__:  # run directly (e.g. VS Code's ▶ button): make `pedroute` importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import geopandas as gpd
import numpy as np
import osmnx as ox
import yaml

from pedroute.enrich import MAIN_HIGHWAYS, enrich_graph
from pedroute.graph import area_polygon, download_walk_graph, largest_component, save_graph

log = logging.getLogger("pedroute.build")

ROOT = Path(__file__).resolve().parents[2]  # project folder

PLACE_TAGS = {
    "building": True,
    "amenity": ["library", "cafe", "restaurant", "fast_food", "theatre", "bus_station",
                "parking", "hospital", "clinic", "arts_centre", "student_accommodation"],
    "leisure": ["stadium", "sports_centre", "park", "garden", "pitch", "nature_reserve",
                "common"],
    "tourism": ["museum", "attraction", "gallery"],
}
# Everything is fetched in one Overpass query (the public server is often busy).
FEATURE_TAGS = {
    **PLACE_TAGS,
    "natural": ["wood", "tree_row", "scrub", "tree"],
    "landuse": ["forest", "grass", "recreation_ground", "meadow", "village_green"],
    "highway": sorted(MAIN_HIGHWAYS | {"street_lamp"}),
}


def load_config(config_path: str | Path | None = None) -> dict:
    return yaml.safe_load(Path(config_path or ROOT / "config.yaml").read_text())


def download_features(polygon) -> gpd.GeoDataFrame | None:
    """Buildings, landmarks, trees, parks, main roads and street lamps in one query."""
    # A detailed campus boundary makes the query too big for Overpass (HTTP 413); its
    # bounding box covers the same ground with only 5 vertices.
    polygon = polygon.envelope
    for attempt in range(4):  # the public Overpass server is often busy: back off and retry
        try:
            return ox.features_from_polygon(polygon, FEATURE_TAGS).reset_index()
        except Exception as exc:  # noqa: BLE001 - osmnx raises when nothing matches
            log.warning("Feature download failed (%s)", str(exc).splitlines()[0])
            if attempt == 3 or "No matching features" in str(exc) or "413" in str(exc):
                return None
            time.sleep(10 * 2 ** attempt)
    return None


def campus_places(feats: gpd.GeoDataFrame | None) -> list[dict]:
    """Named buildings and landmarks, for the start/destination search boxes."""
    if feats is None or "name" not in feats.columns:
        return []
    is_place = np.zeros(len(feats), bool)
    for key in PLACE_TAGS:
        if key in feats.columns:
            is_place |= feats[key].notna().to_numpy()
    gdf = feats[is_place & feats["name"].notna().to_numpy()]
    pts = gpd.GeoSeries(gdf.geometry, crs="EPSG:4326").representative_point()
    seen, out = set(), []
    for name, pt in zip(gdf["name"], pts):
        name = str(name).strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append({"name": name, "lat": round(pt.y, 6), "lon": round(pt.x, 6)})
    return sorted(out, key=lambda p: p["name"].lower())


def build_area(cfg: dict, area_id: str) -> Path:
    if area_id not in cfg["areas"]:
        raise KeyError(f"Unknown area {area_id!r}; choose from {list(cfg['areas'])}")
    a = cfg["areas"][area_id]
    out_dir = ROOT / cfg.get("output_dir", "data") / area_id
    out_dir.mkdir(parents=True, exist_ok=True)
    log.info("=== %s (%s) ===", a.get("name", area_id), area_id)

    polygon = area_polygon(a)
    G = largest_component(download_walk_graph(polygon))
    log.info("Graph: %d nodes, %d edges", G.number_of_nodes(), G.number_of_edges())
    G.graph["area"] = {"id": area_id, "name": a.get("name", area_id)}

    feats = download_features(polygon)
    log.info("Features: %d", 0 if feats is None else len(feats))
    enrich_graph(G, feats)
    places = campus_places(feats)
    log.info("Places: %d named buildings/landmarks", len(places))

    save_graph(G, out_dir / "graph.pkl")
    gpd.GeoSeries([polygon], crs="EPSG:4326").to_file(out_dir / "boundary.geojson")
    (out_dir / "places.json").write_text(json.dumps(places, indent=1))
    (out_dir / "meta.json").write_text(json.dumps(G.graph["area"], indent=2))
    log.info("Saved %s", out_dir)
    return out_dir


def build(config_path: str | Path | None = None, areas: list[str] | None = None) -> None:
    cfg = load_config(config_path)
    for area_id in areas or list(cfg["areas"]):
        build_area(cfg, area_id)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Build pedestrian graphs for each campus.")
    ap.add_argument("--config", default=None, help="default: config.yaml in the project folder")
    ap.add_argument("--area", action="append",
                    help="area id from config.yaml (repeatable); default: all areas")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    build(args.config, args.area)


if __name__ == "__main__":
    main()
