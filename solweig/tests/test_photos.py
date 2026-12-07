"""Free photo services against mocked Wikipedia / Mapillary / Nominatim (no network, no keys)."""
import asyncio

import httpx

from server.photos import Photos

ROUTE = [[-123.1229, 49.2777], [-123.1200, 49.2777], [-123.1171, 49.2765]]


def page(pid, title, lat, lon, views, thumb=True):
    p = {"pageid": pid, "title": title, "coordinates": [{"lat": lat, "lon": lon}],
         "pageviews": {"2026-11-01": views}, "fullurl": f"https://en.wikipedia.org/wiki/{title}"}
    if thumb:
        p["thumbnail"] = {"source": f"https://upload.wikimedia.org/{pid}.jpg"}
    return p


def handler(request: httpx.Request):
    assert "shade-router" in request.headers["User-Agent"]
    if request.url.host == "en.wikipedia.org":
        assert request.url.params["generator"] == "geosearch"
        return httpx.Response(200, json={"query": {"pages": [
            page(1, "Art_Gallery", 49.27775, -123.1205, 9000),
            page(2, "No_photo_hall", 49.2777, -123.1200, 50000, thumb=False),
            page(3, "Far_museum", 49.2900, -123.1200, 90000),
        ]}})
    if request.url.host == "graph.mapillary.com":
        assert request.url.params["access_token"] == "free-token"
        return httpx.Response(200, json={"data": [
            {"id": "a", "thumb_1024_url": "https://m/a.jpg", "compass_angle": 270, "computed_geometry": {"coordinates": [-123.12, 49.2777]}},
            {"id": "b", "thumb_1024_url": "https://m/b.jpg", "compass_angle": 95, "computed_geometry": {"coordinates": [-123.12, 49.2777]}},
        ]})
    if request.url.host == "nominatim.openstreetmap.org":
        return httpx.Response(200, json=[{"display_name": "Somewhere", "lon": "-123.12", "lat": "49.277"}])
    return httpx.Response(404)


def test_free_services():
    p = Photos("free-token")
    p.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), headers={"User-Agent": "shade-router/test"})

    async def run():
        return (await p.landmarks(ROUTE, steps=ROUTE), await p.street_photo(49.2777, -123.12, 90),
                await p.geocode("somewhere", [-124, 49, -123, 50]))

    lm, sv, geo = asyncio.run(run())
    assert [x["name"] for x in lm] == ["Art_Gallery"]   # no-photo and off-route pages dropped
    assert lm[0]["step_index"] == 1 and lm[0]["photo"]["url"].startswith("https://upload.wikimedia.org")
    assert sv["url"] == "https://m/b.jpg"                # photo facing the walking direction
    assert geo[0]["location"] == [-123.12, 49.277]


def test_streetview_off_without_token():
    assert Photos(None).streetview is False
    assert asyncio.run(Photos(None).street_photo(49.2, -123.1, 0)) is None
