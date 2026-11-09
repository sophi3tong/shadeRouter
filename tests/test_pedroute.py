"""Offline tests on tiny synthetic graphs (no internet needed)."""

import geopandas as gpd
import networkx as nx
import pytest
from shapely.geometry import LineString, box

from pedroute.enrich import enrich_graph, tag_values
from pedroute.graph import NearestNode, largest_component
from pedroute.routing import FACTOR_LABELS, route

SUNNY = {"canopy": 0.0, "main_road": 1.0, "lit": 0.2, "steps": 1.0, "crossing": 1.0,
         "highway": "footway"}
SHADY = {"canopy": 1.0, "main_road": 0.0, "lit": 1.0, "steps": 0.0, "crossing": 0.0,
         "highway": "footway"}


def diamond_graph():
    """A -> B -> D is 200 m, sunny, by a main road, with stairs; A -> C -> D is 260 m and nice."""
    G = nx.MultiDiGraph()
    for n, (x, y) in {"A": (0, 0), "B": (1, 1), "C": (1, -1.3), "D": (2, 0)}.items():
        G.add_node(n, x=x, y=y)
    for u, v, L, attrs in [("A", "B", 100, SUNNY), ("B", "D", 100, SUNNY),
                           ("A", "C", 130, SHADY), ("C", "D", 130, SHADY)]:
        G.add_edge(u, v, length=L, **attrs)
        G.add_edge(v, u, length=L, **attrs)
    return G


def test_shortest_route():
    r = route(diamond_graph(), "A", "D")
    assert r["route"]["length_m"] == 200 and r["factors"] == []
    assert r["route"]["geometry"]["coordinates"] == [[0, 0], [1, 1], [2, 0]]
    assert r["route"]["minutes"] == 2.5


@pytest.mark.parametrize("factor", ["shade", "main_roads", "lit", "stairs", "fewer_crossings"])
def test_each_factor_takes_the_nicer_route(factor):
    r = route(diamond_graph(), "A", "D", [factor])
    assert r["route"]["length_m"] == 260
    assert r["shortest"]["length_m"] == 200
    assert r["factors"] == [FACTOR_LABELS[factor]]


def test_detour_cap_falls_back_to_shortest():
    r = route(diamond_graph(), "A", "D", ["shade"], max_detour=1.1)
    assert r["route"]["length_m"] == 200


def test_summary_counts():
    s = route(diamond_graph(), "A", "D")["route"]["summary"]
    assert s["shade"] == 0 and s["main_road"] == 1 and s["stairs"] == 2 and s["crossings"] == 2


def test_no_path_raises():
    G = diamond_graph()
    G.add_node("Z", x=50, y=50)
    with pytest.raises(nx.NetworkXNoPath):
        route(G, "A", "Z")


def test_largest_component_drops_islands():
    G = diamond_graph()
    G.add_node("Z", x=0.01, y=0.01)
    H = largest_component(G)
    assert "Z" not in H and NearestNode(H)(0.01, 0.01) == "A"


def test_directions_turns_and_stairs():
    # Walk east along Main Mall, turn left (north) onto unnamed stairs, then arrive.
    G = nx.MultiDiGraph()
    pts = {1: (0, 0), 2: (0.002, 0), 3: (0.002, 0.001), 9: (0.002, -0.001), 8: (0.003, 0)}
    for n, (x, y) in pts.items():
        G.add_node(n, x=x, y=y)
    for u, v, attrs in [(1, 2, {"name": "Main Mall", "highway": "pedestrian"}),
                        (2, 3, {"highway": "steps"}),
                        (2, 9, {"highway": "footway"}), (2, 8, {"highway": "footway"})]:
        G.add_edge(u, v, length=100, **attrs)
        G.add_edge(v, u, length=100, **attrs)
    steps = route(G, 1, 3)["route"]["directions"]
    assert [s["instruction"] for s in steps] == [
        "Head east on Main Mall", "Turn left and take the stairs", "Arrive at your destination"]
    assert steps[0]["distance_m"] == 100 and steps[0]["location"] == [0, 0]


def test_tag_values():
    assert tag_values(["footway", "steps"]) == {"footway", "steps"}
    assert tag_values(float("nan")) == set()


def test_enrich_graph_scores():
    lon0, lat0 = -81.27, 43.0
    G = nx.MultiDiGraph(crs="EPSG:4326")
    G.add_node(1, x=lon0, y=lat0)
    G.add_node(2, x=lon0 + 0.002, y=lat0)
    G.add_node(3, x=lon0, y=lat0 + 0.002)
    G.add_edge(1, 2, length=160, highway="footway", lit="yes", covered="yes",
               geometry=LineString([(lon0, lat0), (lon0 + 0.002, lat0)]))
    G.add_edge(1, 3, length=220, highway="primary", surface="gravel",
               geometry=LineString([(lon0, lat0), (lon0, lat0 + 0.002)]))
    feats = gpd.GeoDataFrame(
        {"natural": ["wood", None], "leisure": [None, "park"]},
        geometry=[box(lon0, lat0 - 0.0001, lon0 + 0.001, lat0 + 0.0001),  # half of edge 1-2
                  box(lon0 - 0.0001, lat0, lon0 + 0.0001, lat0 + 0.002)],  # all of edge 1-3
        crs="EPSG:4326")
    enrich_graph(G, feats)
    a, b = G.edges[1, 2, 0], G.edges[1, 3, 0]
    assert a["canopy"] == pytest.approx(0.5, abs=0.07) and b["green"] > 0.95
    assert a["lit"] == 1.0 and a["covered"] == 1.0 and a["main_road"] < 0.2
    assert b["main_road"] == 1.0 and b["unpaved"] == 1.0
