"""Campus build (OSM buildings/trees + terrain -> SOLWEIG -> network) and the multi-campus API.

Runs offline: terrain tiles are faked and OpenStreetMap comes from the fixture's area.osm,
placed on a small UBC test campus. Western is left unbuilt to test that path.
"""
from __future__ import annotations

import importlib
import io

import numpy as np
import pytest
import rasterio
from PIL import Image
from pyproj import Transformer

from pipeline import build_campus
from pipeline.campuses import load_campuses
from pipeline.surfaces import decode_terrarium, parse_height
from tests import make_fixture

CAMPUS_YAML = """
default_date: "2025-07-15"
hours: "8-19"
resolution_m: 2
campuses:
  ubc:
    name: "UBC Vancouver"
    center: [49.2625, -123.2500]
    half_size_m: 300
    timezone: "America/Vancouver"
  western:
    name: "Western University (London, ON)"
    center: [43.0090, -81.2737]
    half_size_m: 300
    timezone: "America/Toronto"
"""


def fake_terrain_png(elev=60.0):
    v = elev + 32768
    rgb = np.zeros((256, 256, 3), np.uint8)
    rgb[..., 0], rgb[..., 1] = int(v // 256), int(v % 256)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "PNG")
    return buf.getvalue()


class FakeResp:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return self


@pytest.fixture(scope="module")
def campus_data(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    d = tmp_path_factory.mktemp("campus")
    (d / "campuses.yaml").write_text(CAMPUS_YAML)
    mp.setenv("SHADE_CAMPUSES", str(d / "campuses.yaml"))
    import httpx
    mp.setattr(httpx, "get", lambda url, **kw: FakeResp(fake_terrain_png()))
    c = load_campuses()["ubc"]
    xmin, ymin, _, _ = c.bbox_utm
    make_fixture.main(d / "fx", origin=(xmin, ymin), crs=c.utm_crs)
    build_campus.build("ubc", d / "data", osm_file=str(d / "fx" / "area.osm"))
    yield d, c
    mp.undo()


def test_campus_settings():
    cs = load_campuses()  # the real campuses.yaml
    assert set(cs) == {"ubc", "western"}
    assert cs["ubc"].utm_crs == "EPSG:32610" and cs["western"].utm_crs == "EPSG:32617"
    assert cs["ubc"].utc_offset("2025-07-15") == -7 and cs["western"].utc_offset("2025-07-15") == -4
    assert cs["ubc"].utc_offset("2025-01-15") == -8  # standard time in winter


def test_helpers():
    assert parse_height("12 m") == 12 and abs(parse_height("30'") - 9.144) < 1e-6 and parse_height("x") is None
    rgb = np.array([[[128, 60, 0]]], np.uint8)
    assert decode_terrarium(rgb)[0, 0] == 60


def test_surfaces_from_osm(campus_data):
    d, c = campus_data
    surf = d / "data" / "ubc" / "surfaces"
    with rasterio.open(surf / "dsm.tif") as s:
        dsm = s.read(1)
        assert s.crs.to_string() == "EPSG:32610"
    with rasterio.open(surf / "cdsm.tif") as s:
        cdsm = s.read(1)
    assert abs(float(np.median(dsm)) - 60) < 1      # ground from (fake) terrain tiles
    assert abs(float(dsm.max()) - 105) < 1          # 45 m towers on 60 m ground
    assert 9 < float(cdsm.max()) <= 10.5            # 10 m street trees
    assert ((cdsm > 0) & (dsm > 61)).sum() == 0     # no canopy on roofs


def test_multi_campus_api(campus_data, monkeypatch):
    d, c = campus_data
    monkeypatch.setenv("SHADE_CAMPUSES", str(d / "campuses.yaml"))
    monkeypatch.setenv("SHADE_DATA_DIR", str(d / "data"))
    monkeypatch.delenv("MAPILLARY_TOKEN", raising=False)
    from fastapi.testclient import TestClient
    import server.app as app_mod
    importlib.reload(app_mod)
    cl = TestClient(app_mod.app)

    camps = {x["id"]: x for x in cl.get("/api/campuses").json()["campuses"]}
    assert camps["ubc"]["available"] and not camps["western"]["available"]
    assert "build_campus --campus western" in camps["western"]["build_command"]

    meta = cl.get("/api/meta", params={"campus": "ubc"}).json()
    assert meta["name"] == "UBC Vancouver" and meta["overlay"]["url"] == "/shade/ubc/{HH}.png"
    assert cl.get("/shade/ubc/12.png").status_code == 200
    assert cl.get("/shade/ubc/../x.png").status_code == 404
    assert cl.get("/api/meta", params={"campus": "western"}).status_code == 503

    to_ll = Transformer.from_crs(c.utm_crs, "EPSG:4326", always_xy=True)
    xmin, ymin, _, _ = c.bbox_utm
    ll = lambda x, y: list(to_ll.transform(xmin + x, ymin + y))  # noqa: E731 (fixture-local metres)
    r = cl.post("/api/route", json={"campus": "ubc", "origin": ll(50, 350), "destination": ll(500, 200),
                                    "depart": "16:00", "profile": {"mode": "wheelchair", "max_extra_pct": 25}})
    assert r.status_code == 200, r.text
    route = r.json()["routes"][0]
    assert route["summary"]["stairs"] == 0 and route["steps"][-1]["type"] == "arrive"
    assert cl.post("/api/route", json={"campus": "western", "origin": [0, 0], "destination": [1, 1]}).status_code == 503
    assert cl.post("/api/route", json={"campus": "ubc", "origin": [0, 0], "destination": [1, 1]}).status_code == 422
    assert cl.get("/").status_code == 200
