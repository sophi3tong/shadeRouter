"""FastAPI server: the map UI at /, plus /areas, /meta, /places and /route.

Run:  uvicorn pedroute.api:app --reload
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

import networkx as nx
import numpy as np
import yaml
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from pedroute.graph import NearestNode, load_graph
from pedroute.routing import FACTOR_LABELS, route

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("PEDROUTE_DATA", ROOT / "data"))

app = FastAPI(title="pedroute")


def configured_areas() -> dict[str, dict]:
    try:
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
        return cfg.get("areas", {})
    except FileNotFoundError:
        return {}


@lru_cache(maxsize=8)
def state(area: str):
    path = DATA_DIR / area / "graph.pkl"
    if not path.exists():
        raise HTTPException(
            503, f"Area {area!r} not built yet: run  python scripts/build_graph.py --area {area}")
    G = load_graph(path)
    return G, NearestNode(G)


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/areas")
def areas():
    """Areas from config.yaml plus any built ones, with build status and map centre."""
    cfg = configured_areas()
    out = {}
    ids = set(cfg) | {p.parent.name for p in DATA_DIR.glob("*/graph.pkl")}
    for area_id in sorted(ids):
        a = cfg.get(area_id, {})
        out[area_id] = {"name": a.get("name", area_id), "center": a.get("center"),
                        "built": (DATA_DIR / area_id / "graph.pkl").exists()}
    return out


@app.get("/meta")
def meta(area: str):
    G, _ = state(area)
    xs = [d["x"] for _, d in G.nodes(data=True)]
    ys = [d["y"] for _, d in G.nodes(data=True)]
    return {"area": G.graph.get("area", {"id": area}),
            "bbox": [min(xs), min(ys), max(xs), max(ys)],
            "nodes": G.number_of_nodes(), "edges": G.number_of_edges()}


@lru_cache(maxsize=8)
def load_places(area: str) -> list[dict]:
    path = DATA_DIR / area / "places.json"
    return json.loads(path.read_text()) if path.exists() else []


@app.get("/places")
def places(area: str):
    return load_places(area)


LANDMARK_RADIUS_M = 60


def add_landmarks(steps: list[dict], area: str) -> None:
    """Give each step the nearest named place within LANDMARK_RADIUS_M, as `near`."""
    pl = load_places(area)
    if not pl or not steps:
        return
    lat = np.array([p["lat"] for p in pl])
    lon = np.array([p["lon"] for p in pl])
    for s in steps:
        x, y = s["location"]
        dist = np.hypot((lon - x) * 111_320 * np.cos(np.radians(y)), (lat - y) * 110_540)
        i = int(np.argmin(dist))
        if dist[i] <= LANDMARK_RADIUS_M:
            s["near"] = pl[i]["name"]


@app.get("/factors")
def factors():
    """Route factors the user can prioritise: {id: label}."""
    return FACTOR_LABELS


@app.get("/route")
def get_route(
    area: str, from_lat: float, from_lon: float, to_lat: float, to_lon: float,
    factors: str = Query("", description="comma-separated ids from /factors"),
    max_detour: float = Query(1.5, ge=1.0, le=3.0),
):
    G, nearest = state(area)
    o, d = nearest(from_lat, from_lon), nearest(to_lat, to_lon)
    chosen = [f for f in factors.split(",") if f]
    unknown = set(chosen) - set(FACTOR_LABELS)
    if unknown:
        raise HTTPException(422, f"Unknown factors {sorted(unknown)}; choose from {list(FACTOR_LABELS)}")
    try:
        result = route(G, o, d, chosen, max_detour)
    except nx.NetworkXNoPath:
        raise HTTPException(404, "No walking route between these points") from None
    add_landmarks(result["route"]["directions"], area)
    return result
