"""FastAPI server: routing API + free photo/search services + static web app.

    uvicorn server.app:app --reload
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .photos import Photos
from .router import MODE_DEFAULTS, NoRoute, Profile, Router

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()
DATA = Path(os.environ.get("SHADE_DATA_DIR", ROOT / "data"))
if not DATA.is_absolute():
    DATA = ROOT / DATA

router = Router.from_file(DATA / "network.json")
overlay = json.loads((DATA / "shade" / "web" / "overlay.json").read_text())
photos = Photos(os.environ.get("MAPILLARY_TOKEN"))
app = FastAPI(title="Shade Router")


def _in_area(lon, lat, margin=0.01):
    w, s, e, n = router.meta["bounds"]
    return w - margin <= lon <= e + margin and s - margin <= lat <= n + margin


class ProfileIn(BaseModel):
    mode: str = Field("walk", pattern="^(walk|wheelchair|mobility_aid|stroller)$")
    max_extra_pct: float = Field(20, ge=0, le=200)
    max_grade_pct: float | None = Field(None, ge=1, le=40)
    avoid_stairs: bool | None = None
    avoid_raised_kerbs: bool | None = None
    avoid_rough: bool | None = None
    min_width_m: float | None = Field(None, ge=0, le=5)


class RouteIn(BaseModel):
    origin: tuple[float, float]
    destination: tuple[float, float]
    depart: str = Field("14:00", pattern=r"^\d{1,2}:\d{2}$")
    profile: ProfileIn = ProfileIn()


class LandmarksIn(BaseModel):
    coordinates: list[tuple[float, float]] = Field(..., min_length=2, max_length=5000)
    steps: list[tuple[float, float]] = Field(default_factory=list, max_length=500)


@app.get("/api/meta")
def meta():
    return {
        **router.meta,
        "overlay": {**overlay, "url": "/shade/{HH}.png"},
        "streetview": photos.streetview,
        "modes": MODE_DEFAULTS,
    }


@app.post("/api/route")
def route(req: RouteIn):
    for p in (req.origin, req.destination):
        if not _in_area(*p):
            raise HTTPException(422, "Point is outside the modelled shade area.")
    h, m = map(int, req.depart.split(":"))
    try:
        return router.route(req.origin, req.destination, h + m / 60, Profile(**req.profile.model_dump()))
    except NoRoute as e:
        return JSONResponse(status_code=422, content={"detail": str(e), "blocked_by": e.blocked_by})


@app.post("/api/landmarks")
async def landmarks(req: LandmarksIn):
    try:
        lm = await photos.landmarks([list(c) for c in req.coordinates], [list(s) for s in req.steps])
    except Exception as e:  # network problems shouldn't break routing
        return {"landmarks": [], "error": str(e)}
    return {"landmarks": lm}


@app.get("/api/streetview")
async def streetview(lat: float, lon: float, heading: float = Query(0, ge=-360, le=720)):
    if not _in_area(lon, lat):
        raise HTTPException(422)
    res = await photos.street_photo(lat, lon, heading)
    if res is None:
        raise HTTPException(404)
    return RedirectResponse(res["url"], status_code=302)


@app.get("/api/geocode")
async def geocode(q: str = Query(..., min_length=2, max_length=200)):
    try:
        return {"results": await photos.geocode(q, router.meta["bounds"])}
    except Exception:
        return {"results": []}


app.mount("/shade", StaticFiles(directory=DATA / "shade" / "web"), name="shade")
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
