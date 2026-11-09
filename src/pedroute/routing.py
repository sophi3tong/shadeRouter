"""Walking routes with optional route factors, plus turn-by-turn directions."""

from __future__ import annotations

import math
from collections.abc import Callable
from itertools import pairwise

import networkx as nx

from pedroute.enrich import tag_values

WALK_SPEED_M_PER_MIN = 80  # about 4.8 km/h

# factor id -> (label, how bad an edge is in [0, 1], weight). Cost per metre = 1 + Σ w·badness,
# so cost is never below length and Dijkstra stays valid.
FACTORS: dict[str, tuple[str, Callable[[dict], float], float]] = {
    "shade":      ("Shade (tree cover)",      lambda d: 1 - d.get("canopy", 0.0), 1.5),
    "main_roads": ("Avoid main roads",        lambda d: d.get("main_road", 0.0), 2.0),
    "lit":        ("Well-lit paths",          lambda d: 1 - d.get("lit", 0.5), 1.5),
    "stairs":     ("Avoid stairs",            lambda d: d.get("steps", 0.0), 10.0),
    "paved":      ("Paved surfaces",          lambda d: d.get("unpaved", 0.0), 3.0),
    "covered":    ("Covered walkways (rain)", lambda d: 1 - d.get("covered", 0.0), 1.0),
    "green":      ("Parks & green space",     lambda d: 1 - d.get("green", 0.0), 1.0),
}
CROSSING_PENALTY_M = 40  # "fewer_crossings": each street crossing counts as this many extra metres
FACTOR_LABELS = {k: v[0] for k, v in FACTORS.items()} | {"fewer_crossings": "Fewer street crossings"}


def edge_cost(d: dict, weights: dict[str, float]) -> float:
    L = float(d["length"])
    cost = L * (1.0 + sum(w * FACTORS[f][1](d) for f, w in weights.items() if f in FACTORS))
    if "fewer_crossings" in weights:
        cost += weights["fewer_crossings"] * CROSSING_PENALTY_M * d.get("crossing", 0.0)
    return cost


def make_weight(weights: dict[str, float]) -> Callable:
    def weight(u, v, edge_dict):  # MultiDiGraph: edge_dict = {key: attrs}
        return min(edge_cost(d, weights) for d in edge_dict.values())
    return weight


# ---------------------------------------------------------------- directions

def _bearing(a, b) -> float:
    """Compass bearing (degrees) from lon/lat point a to b."""
    dx = (b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
    dy = b[1] - a[1]
    return math.degrees(math.atan2(dx, dy)) % 360


def _compass(b: float) -> str:
    return ["north", "northeast", "east", "southeast",
            "south", "southwest", "west", "northwest"][round(b / 45) % 8]


def _turn(delta: float) -> str:
    """delta = change in bearing, -180..180 (positive = right)."""
    a, side = abs(delta), "right" if delta > 0 else "left"
    if a < 25:
        return "straight"
    if a < 60:
        return f"slight {side}"
    if a < 135:
        return side
    if a < 165:
        return f"sharp {side}"
    return "u-turn"


def _end_bearing(coords, from_end: bool) -> float:
    """Bearing of the first/last ~15 m of a line, ignoring tiny wiggles."""
    pts = coords[::-1] if from_end else coords
    a, b = pts[0], pts[-1]
    for p in pts[1:]:
        if math.dist(a, p) > 0.00015:  # ~15 m
            b = p
            break
    return _bearing(b, a) if from_end else _bearing(a, b)


def _label(d: dict) -> tuple[str, str]:
    """(kind, label) for an edge: kind is 'stairs', 'crossing' or 'way'."""
    hw, fw = tag_values(d.get("highway")), tag_values(d.get("footway"))
    names = sorted(tag_values(d.get("name")))
    if "steps" in hw:
        return "stairs", "the stairs"
    if "crossing" in fw:
        return "crossing", names[0] if names else "the street"
    if names:
        return "way", names[0]
    if "sidewalk" in fw:
        return "way", "the sidewalk"
    if hw & {"footway", "pedestrian", "path", "living_street", "corridor"}:
        return "way", "the walkway"
    if "service" in hw:
        return "way", "the service road"
    if hw & {"residential", "unclassified"}:
        return "way", "the street"
    return "way", "the path"


def _instruction(kind: str, label: str, turn: str, first: bool, heading: float,
                 same_label: bool) -> str:
    if first:
        if kind == "stairs":
            return f"Head {_compass(heading)} and take the stairs"
        if kind == "crossing":
            return f"Head {_compass(heading)} and cross {label}"
        return f"Head {_compass(heading)} on {label}"
    lead = {"straight": "Continue", "u-turn": "Make a U-turn"}.get(turn, f"Turn {turn}")
    if kind == "stairs":
        return "Take the stairs" if turn == "straight" else f"{lead} and take the stairs"
    if kind == "crossing":
        return f"Cross {label}" if turn == "straight" else f"{lead} and cross {label}"
    if same_label:
        return f"{lead} to stay on {label}" if turn != "straight" else f"Continue on {label}"
    return f"{lead} onto {label}"


def directions(G, path: list, edges: list[dict], seg_coords: list[list]) -> list[dict]:
    """Group edges into steps with a maneuver at each change of way or significant turn."""
    steps: list[dict] = []
    prev = None  # (kind, label, coords)
    for i, (d, coords) in enumerate(zip(edges, seg_coords)):
        kind, label = _label(d)
        L = float(d["length"])
        heading = _end_bearing(coords, from_end=False)
        if prev is None:
            steps.append({"kind": kind, "label": label, "distance_m": L, "location": coords[0],
                          "instruction": _instruction(kind, label, "straight", True, heading, False)})
            prev = (kind, label, coords)
            continue
        delta = (heading - _end_bearing(prev[2], from_end=True) + 540) % 360 - 180
        turn = _turn(delta)
        same = kind == prev[0] and label == prev[1]
        junction = G.degree(path[i]) > 4  # >2 neighbours (in+out edges counted)
        new_step = not same or (turn not in ("straight", "slight left", "slight right")
                                and junction and kind == "way")
        if new_step:
            steps.append({"kind": kind, "label": label, "distance_m": L, "location": coords[0],
                          "instruction": _instruction(kind, label, turn, False, heading, same)})
        else:
            steps[-1]["distance_m"] += L
        prev = (kind, label, coords)

    # Fold tiny walkway steps (< 8 m) into the previous one: they're just noise.
    cleaned: list[dict] = []
    for s in steps:
        if cleaned and s["kind"] == "way" and s["distance_m"] < 8:
            cleaned[-1]["distance_m"] += s["distance_m"]
        else:
            cleaned.append(s)
    for s in cleaned:
        s["distance_m"] = round(s["distance_m"])
        s.pop("label")
    end = seg_coords[-1][-1] if seg_coords else [G.nodes[path[0]]["x"], G.nodes[path[0]]["y"]]
    cleaned.append({"kind": "arrive", "instruction": "Arrive at your destination",
                    "distance_m": 0, "location": end})
    return cleaned


# ---------------------------------------------------------------- routes

def _edge_coords(G, u, v, d) -> list[list[float]]:
    if "geometry" in d:
        coords = [list(c) for c in d["geometry"].coords]
        ux, uy = G.nodes[u]["x"], G.nodes[u]["y"]
        first, last = coords[0], coords[-1]
        if (first[0] - ux) ** 2 + (first[1] - uy) ** 2 > (last[0] - ux) ** 2 + (last[1] - uy) ** 2:
            coords.reverse()
        return coords
    return [[G.nodes[u]["x"], G.nodes[u]["y"]], [G.nodes[v]["x"], G.nodes[v]["y"]]]


def describe_path(G, path: list, weights: dict[str, float]) -> dict:
    edges, segs = [], []
    for u, v in pairwise(path):
        d = min(G[u][v].values(), key=lambda e: edge_cost(e, weights))
        edges.append(d)
        segs.append(_edge_coords(G, u, v, d))
    coords: list = []
    for seg in segs:
        coords.extend(seg if not coords else seg[1:])
    if not coords:  # start and destination snapped to the same node
        n = G.nodes[path[0]]
        coords = [[n["x"], n["y"]], [n["x"], n["y"]]]

    total = sum(float(d["length"]) for d in edges)
    share = lambda key: (round(sum(float(d["length"]) * d.get(key, 0.0) for d in edges) / total, 3)
                         if total else 0.0)
    return {
        "geometry": {"type": "LineString", "coordinates": coords},
        "length_m": round(total, 1),
        "minutes": round(total / WALK_SPEED_M_PER_MIN, 1),
        "summary": {
            "shade": share("canopy"), "green": share("green"), "main_road": share("main_road"),
            "lit": share("lit"), "covered": share("covered"), "unpaved": share("unpaved"),
            "stairs": sum(1 for d in edges if d.get("steps")),
            "crossings": sum(1 for d in edges if d.get("crossing")),
        },
        "directions": directions(G, path, edges, segs),
    }


def route(G: nx.MultiDiGraph, orig, dest, factors: list[str] | None = None,
          max_detour: float = 1.5) -> dict:
    """Route honouring the selected factors, plus the plain shortest route for comparison.

    If the preferred route is longer than max_detour × shortest, the factor weights are
    halved until it fits. Raises nx.NetworkXNoPath if the nodes aren't connected.
    """
    shortest_path = nx.shortest_path(G, orig, dest, weight="length")
    shortest = describe_path(G, shortest_path, {})
    weights = {f: (FACTORS[f][2] if f in FACTORS else 1.0)
               for f in (factors or []) if f in FACTOR_LABELS}
    if not weights:
        return {"route": shortest, "shortest": shortest, "factors": []}

    trial = dict(weights)
    for _ in range(8):
        path = nx.shortest_path(G, orig, dest, weight=make_weight(trial))
        info = describe_path(G, path, trial)
        if info["length_m"] <= max_detour * shortest["length_m"] + 1e-6:
            break
        trial = {f: w / 2 for f, w in trial.items()}
    else:
        info = shortest
    return {"route": info, "shortest": shortest,
            "factors": [FACTOR_LABELS[f] for f in weights]}
