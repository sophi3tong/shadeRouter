"""FastAPI server: routing for the UBC and Western campuses + free photo/search services + web app.

    uvicorn server.app:app --reload

Each campus is served from data/<campus>/ (built with `python -m pipeline.build_campus`).
Campuses that haven't been built yet are listed as unavailable.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from pipeline.campuses import load_campuses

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

CAMPUSES = load_campuses()
routers: dict[str, Router] = {}
overlays: dict[str, dict] = {}
for _cid in CAMPUSES:
    _net = DATA / _cid / "network.json"
    _ov = DATA / _cid / "shade" / "web" / "overlay.json"
    if _net.exists() and _ov.exists():
        routers[_cid] = Router.from_file(_net)
        overlays[_cid] = json.loads(_ov.read_text())

photos = Photos(os.environ.get("MAPILLARY_TOKEN"))
app = FastAPI(title="Shade Router")
CAMPUS_ID = "^[a-z0-9_-]{1,40}$"


def get_router(campus: str) -> Router:
    if campus not in CAMPUSES:
        raise HTTPException(404, f"Unknown campus '{campus}'.")
    if campus not in routers:
        raise HTTPException(503, f"{CAMPUSES[campus].name} hasn't been built yet. "
                                 f"Run: python -m pipeline.build_campus --campus {campus}")
    return routers[campus]


def _in_area(r: Router, lon, lat, margin=0.005):
    w, s, e, n = r.meta["bounds"]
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
    campus: str = Field(..., pattern=CAMPUS_ID)
    origin: tuple[float, float]
    destination: tuple[float, float]
    depart: str = Field("14:00", pattern=r"^\d{1,2}:\d{2}$")
    profile: ProfileIn = ProfileIn()


class LandmarksIn(BaseModel):
    coordinates: list[tuple[float, float]] = Field(..., min_length=2, max_length=5000)
    steps: list[tuple[float, float]] = Field(default_factory=list, max_length=500)


@app.get("/api/campuses")
def campuses():
    return {"campuses": [
        {"id": c.id, "name": c.name, "center": [c.lon, c.lat], "available": c.id in routers,
         "build_command": f"python -m pipeline.build_campus --campus {c.id}"}
        for c in CAMPUSES.values()
    ], "modes": MODE_DEFAULTS}


@app.get("/api/meta")
def meta(campus: str = Query(..., pattern=CAMPUS_ID)):
    r = get_router(campus)
    return {
        **r.meta,
        "campus": campus,
        "name": CAMPUSES[campus].name,
        "overlay": {**overlays[campus], "url": f"/shade/{campus}/{{HH}}.png"},
        "streetview": photos.streetview,
        "modes": MODE_DEFAULTS,
    }


@app.get("/shade/{campus}/{hour}.png")
def shade_png(campus: str, hour: str):
    if campus not in overlays or not re.fullmatch(r"\d{2}", hour):
        raise HTTPException(404)
    f = DATA / campus / "shade" / "web" / f"{hour}.png"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@app.post("/api/route")
def route(req: RouteIn):
    r = get_router(req.campus)
    for p in (req.origin, req.destination):
        if not _in_area(r, *p):
            raise HTTPException(422, f"That point is outside the {CAMPUSES[req.campus].name} shade model area.")
    h, m = map(int, req.depart.split(":"))
    try:
        return r.route(req.origin, req.destination, h + m / 60, Profile(**req.profile.model_dump()))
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
async def streetview(campus: str, lat: float, lon: float, heading: float = Query(0, ge=-360, le=720)):
    if not _in_area(get_router(campus), lon, lat):
        raise HTTPException(422)
    res = await photos.street_photo(lat, lon, heading)
    if res is None:
        raise HTTPException(404)
    return RedirectResponse(res["url"], status_code=302)


@app.get("/api/geocode")
async def geocode(campus: str, q: str = Query(..., min_length=2, max_length=200)):
    r = get_router(campus)
    try:
        return {"results": await photos.geocode(q, r.meta["bounds"])}
    except Exception:
        return {"results": []}


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
