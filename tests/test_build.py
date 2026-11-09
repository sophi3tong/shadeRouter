"""Offline end-to-end test: build both campus areas from fake OSM data, then query the API."""

import geopandas as gpd
import networkx as nx
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point

from pedroute import api, build
from pedroute.graph import circle_polygon


def fake_grid(lat0, lon0):
    """6x6 street grid (~80 m blocks) starting at (lat0, lon0), plus one isolated node."""
    def make(_polygon):
        G = nx.MultiDiGraph(crs="EPSG:4326")
        dx, dy = 0.0011, 0.00072
        for i in range(6):
            for j in range(6):
                G.add_node(i * 6 + j, x=lon0 + i * dx, y=lat0 + j * dy)
        for i in range(6):
            for j in range(6):
                for a, b in [((i, j), (i + 1, j)), ((i, j), (i, j + 1))]:
                    if b[0] < 6 and b[1] < 6:
                        u, v = a[0] * 6 + a[1], b[0] * 6 + b[1]
                        for s, t in [(u, v), (v, u)]:
                            ns, nt = G.nodes[s], G.nodes[t]
                            G.add_edge(s, t, length=80.0, geometry=LineString(
                                [(ns["x"], ns["y"]), (nt["x"], nt["y"])]))
        G.add_node(999, x=lon0 - 0.0001, y=lat0 - 0.0001)  # island right next to the start
        return G
    return make


@pytest.fixture
def built(tmp_path, monkeypatch):
    cfg = build.load_config()
    cfg["output_dir"] = str(tmp_path)
    monkeypatch.setattr(build, "area_polygon", lambda a: circle_polygon(*a["center"], 800))
    monkeypatch.setattr(build, "download_features", lambda _p: gpd.GeoDataFrame(
        {"name": ["Library", None], "building": ["yes", None], "natural": [None, "tree"]},
        geometry=[Point(0, 0), Point(0, 0)], crs="EPSG:4326"))
    for area_id in ("ubc", "western"):
        lat, lon = cfg["areas"][area_id]["center"]
        monkeypatch.setattr(build, "download_walk_graph", fake_grid(lat, lon))
        build.build_area(cfg, area_id)
    monkeypatch.setattr(api, "DATA_DIR", tmp_path)
    api.state.cache_clear()
    api.load_places.cache_clear()
    yield cfg, TestClient(api.app)
    api.state.cache_clear()
    api.load_places.cache_clear()


def test_areas_and_routes(built):
    cfg, client = built
    areas = client.get("/areas").json()
    assert areas["ubc"]["built"] and areas["western"]["built"]
    for area_id in ("ubc", "western"):
        assert client.get("/places", params={"area": area_id}).json()[0]["name"] == "Library"
        lat, lon = cfg["areas"][area_id]["center"]
        q = {"area": area_id, "from_lat": lat - 0.0001, "from_lon": lon - 0.0001,
             "to_lat": lat + 0.0036, "to_lon": lon + 0.0055}
        r = client.get("/route", params=q)
        assert r.status_code == 200, r.text
        assert r.json()["route"]["length_m"] == 800
        shady = client.get("/route", params={**q, "factors": "shade,main_roads,stairs"})
        assert shady.status_code == 200 and shady.json()["route"]["directions"]
        assert client.get("/route", params={**q, "factors": "nope"}).status_code == 422


def test_unknown_area_is_clear_error(built):
    _, client = built
    r = client.get("/meta", params={"area": "nowhere"})
    assert r.status_code == 503 and "build_graph.py --area nowhere" in r.json()["detail"]
