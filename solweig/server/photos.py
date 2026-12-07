"""Free photo, landmark and search services (no billing account needed).

* Wikipedia GeoSearch     -> notable landmarks near the route, with a Wikimedia Commons photo.
                             No key. Ranked by Wikipedia page views (a free popularity signal).
* Mapillary (optional)    -> street-level photo at each turn, facing the direction of travel.
                             Needs a FREE token from https://www.mapillary.com/dashboard/developers
* Nominatim (OpenStreetMap) -> address / place search. No key; max ~1 request/second.
"""
from __future__ import annotations

import math

import httpx

WIKI_API = "https://en.wikipedia.org/w/api.php"
MAPILLARY = "https://graph.mapillary.com/images"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
# Wikimedia and Nominatim ask clients to identify themselves.
HEADERS = {"User-Agent": "shade-router/0.1 (self-hosted student project)"}


def _m(a, b):
    k = math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot((a[0] - b[0]) * 111_320 * k, (a[1] - b[1]) * 110_540)


def sample_along(coords, every_m=250.0, max_points=6):
    pts, acc, nxt = [coords[0]], 0.0, every_m
    for a, b in zip(coords, coords[1:]):
        seg = _m(a, b)
        while seg > 0 and acc + seg >= nxt:
            f = (nxt - acc) / seg
            pts.append([a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f])
            nxt += every_m
        acc += seg
    pts.append(coords[-1])
    if len(pts) > max_points:
        step = (len(pts) - 1) / (max_points - 1)
        pts = [pts[round(i * step)] for i in range(max_points)]
    return pts


def project_on_route(coords, p):
    """(distance along route, distance off route) for point p."""
    best = (0.0, float("inf"))
    acc = 0.0
    for a, b in zip(coords, coords[1:]):
        seg = _m(a, b)
        if seg == 0:
            continue
        k = math.cos(math.radians(a[1]))
        ax, ay, bx, by, px, py = a[0] * k, a[1], b[0] * k, b[1], p[0] * k, p[1]
        t = max(0, min(1, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
        q = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]
        off = _m(q, p)
        if off < best[1]:
            best = (acc + seg * t, off)
        acc += seg
    return best


class Photos:
    def __init__(self, mapillary_token: str | None = None):
        self.mapillary_token = mapillary_token or None
        self.client = httpx.AsyncClient(timeout=10, follow_redirects=True, headers=HEADERS)
        self._wiki_cache: dict = {}

    @property
    def streetview(self) -> bool:
        return self.mapillary_token is not None

    async def landmarks(self, coords, steps, max_off_route_m=120, limit=8):
        found: dict[int, dict] = {}
        for lon, lat in sample_along(coords):
            ck = (round(lon, 4), round(lat, 4))
            if ck not in self._wiki_cache:
                r = await self.client.get(WIKI_API, params={
                    "action": "query", "format": "json", "formatversion": 2,
                    "generator": "geosearch", "ggscoord": f"{lat}|{lon}", "ggsradius": 250, "ggslimit": 20,
                    "prop": "coordinates|pageimages|description|pageviews|info",
                    "piprop": "thumbnail", "pithumbsize": 480, "pvipdays": 30, "inprop": "url",
                })
                r.raise_for_status()
                self._wiki_cache[ck] = r.json().get("query", {}).get("pages", [])
            for pg in self._wiki_cache[ck]:
                if pg["pageid"] in found or "thumbnail" not in pg or not pg.get("coordinates"):
                    continue
                loc = [pg["coordinates"][0]["lon"], pg["coordinates"][0]["lat"]]
                along, off = project_on_route(coords, loc)
                if off > max_off_route_m:
                    continue
                views = sum(v or 0 for v in (pg.get("pageviews") or {}).values())
                found[pg["pageid"]] = {
                    "id": str(pg["pageid"]),
                    "name": pg["title"],
                    "type": pg.get("description"),
                    "location": loc,
                    "popularity": views,
                    "link": pg.get("fullurl"),
                    "along_m": round(along),
                    "off_route_m": round(off),
                    "step_index": min(range(len(steps)), key=lambda i: _m(steps[i], loc)) if steps else None,
                    "photo": {"url": pg["thumbnail"]["source"],
                              "credit": "Wikipedia / Wikimedia Commons", "credit_url": pg.get("fullurl")},
                }
        top = sorted(found.values(), key=lambda x: -x["popularity"])[:limit]
        return sorted(top, key=lambda x: x["along_m"])

    async def street_photo(self, lat: float, lon: float, heading: float):
        """URL of the Mapillary photo nearest the point that best faces `heading`, or None."""
        if not self.streetview:
            return None
        d = 0.0003  # ~30 m box
        r = await self.client.get(MAPILLARY, params={
            "access_token": self.mapillary_token, "fields": "id,thumb_1024_url,compass_angle,computed_geometry",
            "bbox": f"{lon - d},{lat - d},{lon + d},{lat + d}", "limit": 30})
        if r.status_code != 200:
            return None
        best, score = None, float("inf")
        for im in r.json().get("data", []):
            if not im.get("thumb_1024_url"):
                continue
            g = (im.get("computed_geometry") or {}).get("coordinates") or [lon, lat]
            turn = abs(((im.get("compass_angle", heading) - heading + 540) % 360) - 180)
            s = turn + _m(g, [lon, lat])  # prefer facing the right way, then closeness
            if s < score:
                best, score = im, s
        if best is None or score > 120:
            return None
        return {"url": best["thumb_1024_url"], "link": f"https://www.mapillary.com/app/?pKey={best['id']}"}

    async def geocode(self, q: str, bounds):
        w, s, e, n = bounds
        r = await self.client.get(NOMINATIM, params={"q": q, "format": "jsonv2", "limit": 5,
                                                     "viewbox": f"{w},{n},{e},{s}", "bounded": 1})
        return [{"label": x["display_name"], "location": [float(x["lon"]), float(x["lat"])]} for x in r.json()]
