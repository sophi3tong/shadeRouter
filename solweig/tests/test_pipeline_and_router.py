"""End-to-end tests on the synthetic fixture: SOLWEIG -> network -> router -> API.

    pytest -q tests/
"""
from __future__ import annotations

import importlib
import json

import pytest
from pyproj import Transformer

from pipeline import build_network, shade_maps
from server.router import NoRoute, Profile, Router
from tests import make_fixture

utm = Transformer.from_crs("EPSG:26910", "EPSG:4326", always_xy=True)


def ll(x, y):
    return list(utm.transform(x, y))


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("fx")
    make_fixture.main(d)
    shade_maps.main(["--dsm", str(d / "dsm.tif"), "--cdsm", str(d / "cdsm.tif"), "--date", "2025-07-15",
                     "--hours", "8-19", "--out", str(d / "data")])
    build_network.main(["--shade-dir", str(d / "data/shade"), "--dem", str(d / "dem.tif"),
                        "--osm-file", str(d / "area.osm"), "--out", str(d / "data/network.json")])
    return d / "data"


@pytest.fixture(scope="session")
def router(data_dir):
    return Router.from_file(data_dir / "network.json")


def test_network_has_shade_slope_and_access_tags(router):
    e = router.edges
    assert all(x["sun"] is not None and len(x["sun"]) == 12 for x in e)
    assert any(x["steps"] and x["step_count"] == 40 for x in e)
    assert any(x["surface"] == "sett" for x in e)
    assert any(x["up_max"] > 0.1 or x["down_max"] > 0.1 for x in e)  # the hill
    assert any(n["kerb"] == "raised" for n in router.nodes.values())


def test_shade_changes_through_the_day(router):
    two_nd_ave = [x for x in router.edges if x["name"] == "2nd Ave"]
    assert any(max(x["sun"]) - min(x["sun"]) > 30 for x in two_nd_ave)


def test_extra_time_budget_trades_time_for_shade(router):
    a, b = ll(491050, 5458350), ll(491500, 5458200)
    tight = router.route(a, b, 17.5, Profile(max_extra_pct=0))
    loose = router.route(a, b, 17.5, Profile(max_extra_pct=50))
    rec_t = next(r for r in tight["routes"] if r["id"] == "recommended")["summary"]
    rec_l = next(r for r in loose["routes"] if r["id"] == "recommended")["summary"]
    assert rec_t["duration_s"] <= tight["budget_s"] + 1e-6
    assert rec_l["duration_s"] <= loose["budget_s"] + 1e-6
    assert rec_l["sun_exposure_s"] <= rec_t["sun_exposure_s"]


def test_walkers_take_stairs_wheelchairs_do_not(router):
    a, b = ll(491125, 5458350), ll(491125, 5458200)
    walk = router.route(a, b, 10, Profile(mode="walk"))["routes"][0]
    chair = router.route(a, b, 10, Profile(mode="wheelchair"))["routes"][0]
    assert walk["summary"]["stairs"] == 1
    assert any(s["type"] == "stairs" for s in walk["steps"])
    assert chair["summary"]["stairs"] == 0
    assert chair["summary"]["distance_m"] > walk["summary"]["distance_m"]


def test_raised_kerb_and_rough_surface_avoided(router):
    a, b = ll(491350, 5458200), ll(491350, 5458350)
    walk = router.route(a, b, 10, Profile(mode="walk"))["routes"][0]
    chair = router.route(a, b, 10, Profile(mode="wheelchair"))["routes"][0]
    assert walk["summary"]["raised_kerbs"] == 1
    assert chair["summary"]["raised_kerbs"] == 0
    for r in router.route(ll(491050, 5458050), ll(491500, 5458050), 10, Profile(mode="wheelchair"))["routes"]:
        assert r["summary"]["rough_surface_m"] == 0


def test_slope_limit_explains_blocked_route(router):
    with pytest.raises(NoRoute) as ex:
        router.route(ll(491500, 5458350), ll(491500, 5458500), 10, Profile(mode="wheelchair"))
    assert "slope" in ex.value.blocked_by


def test_api(data_dir, monkeypatch):
    monkeypatch.setenv("SHADE_DATA_DIR", str(data_dir))
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    from fastapi.testclient import TestClient
    import server.app as app_mod
    importlib.reload(app_mod)
    c = TestClient(app_mod.app)
    meta = c.get("/api/meta").json()
    assert meta["streetview"] is False and len(meta["overlay"]["hours"]) == 12
    r = c.post("/api/route", json={"origin": ll(491050, 5458350), "destination": ll(491500, 5458200),
                                   "depart": "15:30", "profile": {"mode": "stroller", "max_extra_pct": 25}})
    assert r.status_code == 200
    body = r.json()
    assert body["routes"][0]["steps"][-1]["type"] == "arrive"
    assert body["routes"][0]["geojson"]["features"]
    assert c.post("/api/route", json={"origin": [0, 0], "destination": [1, 1]}).status_code == 422
    assert c.get("/shade/12.png").status_code == 200
    assert c.get("/").status_code == 200
