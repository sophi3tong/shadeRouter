# Shade Router: SOLWEIG-powered, accessibility-aware walking directions

Uses the hourly shadow maps from **SOLWEIG** (GEOG 4221A Lab 4) to route pedestrians
through shade, with wheelchair and mobility filters, Map/Satellite/3D views, spoken
directions and landmark photos. **Free to run: no API keys, no billing account.**

This folder is separate from the campus app in the repo root (`pedroute`). It has its own
`requirements.txt`, and you run it from inside `solweig/`.

```
LiDAR (.las) ──► DSM + CDSM ──► SOLWEIG, every hour ──► shade per sidewalk segment ──► router ──► web map
   Lab 4 Parts 2–3            Lab 4 Part 4 (looped)     + slope, stairs, kerbs (OSM)
```

## How the lab maps onto the app

| Lab 4 | Here |
|---|---|
| Part 2–3: filter class 2/6, rasterise | `pipeline/dem_from_lidar.py`: bare-ground DEM (mean Z of ground points, holes under buildings filled) for slopes. Max-Z surfaces are right for shadows, wrong for slope. |
| Part 4: `SurfaceData.prepare` + `calculate(outputs=["shadow"])` for one hour | `pipeline/shade_maps.py`: same calls, but **one run for every hour of the day** (`--hours 6-21`). Writes `shadow_HH.tif` + coloured PNG overlays for the map. |
| Task 4 rasters you already made (10, 12, 14, 16, 18) | `--import-dir shadow_test` reuses them directly, no re-run needed. |
| Categorical map: building shade / vegetation shade / sun | Same three classes on the web overlay (blue / green / amber). |

## Quick start (macOS, from the repo root)

**Needs Python 3.11, 3.12 or 3.13.** SOLWEIG doesn't support 3.14 yet. On a Mac with Homebrew,
use `python3.12` (install it with `brew install python@3.12` if needed). Run `conda deactivate` first if
your prompt shows `(base)`.

```bash
cd solweig
python3.12 -m venv .venv
source .venv/bin/activate
python --version          # must be 3.11–3.13
pip install --upgrade pip
pip install -r requirements.txt
```

Put the Lab 4 files (`ground_build_grid_173.tif`, `trees_grid_173.tif`, and optionally
`491000_5458000_clip.las`) in `solweig/data/`, then run steps 1–4 below from `solweig/`.
Use `data/<file>` as the paths.

```bash
# 1. Hourly shade (DSM/CDSM from the lab; UTC-7 for Vancouver summer)
python -m pipeline.shade_maps --dsm ground_build_grid_173.tif --cdsm trees_grid_173.tif \
    --date 2025-07-15 --utc-offset -7 --hours 6-21 --out data
```

```bash
# 2. (recommended) bare-ground DEM for accurate slopes
python -m pipeline.dem_from_lidar --las 491000_5458000_clip.las --res 1 --out data/ground_dem.tif
```

If the LiDAR clip is smaller than the DSM, use `--dsm ground_build_grid_173.tif` in step 3 instead.

```bash
# 3. Walking network inside the shade area, from OpenStreetMap
python -m pipeline.build_network --shade-dir data/shade --dem data/ground_dem.tif --out data/network.json
```

```bash
# 4. Run it
uvicorn server.app:app --reload
```

Then open http://127.0.0.1:8000. Press `Ctrl+C` to stop.

### No lab data yet? Try the synthetic demo area
Builds a made-up 600 m street grid with towers, trees, stairs, a hill and a raised kerb, then runs the same pipeline.
The streets won't line up with the real basemap; it's only for trying the app.

```bash
python -m tests.make_fixture demo
```

```bash
python -m pipeline.shade_maps --dsm demo/dsm.tif --cdsm demo/cdsm.tif --date 2025-07-15 --hours 7-20 --out demo/data
```

```bash
python -m pipeline.build_network --shade-dir demo/data/shade --dem demo/dem.tif --osm-file demo/area.osm --out demo/data/network.json
```

```bash
SHADE_DATA_DIR=demo/data uvicorn server.app:app --reload
```

Tests (build a synthetic area, run SOLWEIG, build the network, route, call the API):

```bash
python -m pytest -q tests/
```

## Features

### 1. Routing by shade (`server/router.py`)
* Each network segment stores `sun[h]`: the share of that segment in direct sun at each modelled hour.
  Street centre-lines are sampled along **both sidewalks** (±6 m) and the shadier side is kept.
* Shade is **time-dependent**: if you leave at 2:40 and reach a block at 2:52, that block is scored with
  the shade map interpolated to 2:52.
* Cost = `time × (1 + λ × sun)`. λ is swept from 0 (fastest) upward to build a set of different routes.

### 2. Accessibility
| Filter | Data |
|---|---|
| Max slope (ADA ramp 8.33% default for wheelchairs) | DEM sampled every 2 m, grade over 10 m windows; OSM `incline=*` overrides |
| Avoid stairs | `highway=steps`, `step_count`, `handrail` |
| Avoid raised kerbs | `kerb=raised` on ways or crossing nodes (`barrier=kerb` without a type counts as "unmapped") |
| Avoid rough surfaces | `surface=sett/cobblestone/gravel/…`, `smoothness=bad…` |
| Min width 0.9 m | `width=*` |
| `wheelchair=no` | excluded in wheelchair mode |

Travel speed depends on mode and slope (Tobler's hiking function for walking, slope penalties for
wheelchair / cane / stroller). Every route reports **total climb and descent, steepest up/down grade,
length over 5%, stair count and total steps, raised/unmapped kerbs and rough-surface length**, plus an
elevation profile coloured by shade. If no route fits, the API says *which* setting blocks it
(e.g. "every connection uses slopes steeper than 8.33%").

### 3. Map / Satellite / 3D
* **Map** (OpenStreetMap) or **Satellite** (Esri World Imagery + road/label overlays).
* **3D**: tilts the camera, extrudes buildings (OpenFreeMap), and drapes terrain (AWS Terrarium).
  Works with either base map.
* Drag to pan. Right-click-drag or Ctrl-drag to **rotate and tilt**; two fingers on touch screens.
  There are also on-screen rotate/tilt buttons, an **orbit** button and a compass.
* The shade overlay follows the departure-time slider. ▶ plays the shade through the day.

### 4. Filters: "how much extra time will I accept?"
Slider 0–60%. The **Recommended** route spends the least time in direct sun while taking at most
`fastest × (1 + extra%)`. **Fastest** and **Most shade** are shown alongside it (click any line or card to switch),
with "+N min vs fastest" and "N min less sun".

### 5. Directions: list and audio
* A step list with turn icons, distance and time, and notes for shade, slope, surface, kerbs and handrails.
* **Read aloud** (browser Web Speech API: no key, works offline), with previous/next, speed and voice.
* **Speak each step as I walk**: uses GPS to read each instruction when you're within 25 m of it.
* Clicking a step flies the camera there, facing the direction of travel in 3D.

### 6. Landmark and street-level photos (free)
* **Landmarks:** Wikipedia GeoSearch finds notable places within 120 m of the route that have a
  Wikimedia Commons photo, ranked by Wikipedia page views. Each gets a photo card, a map marker, and a
  "Look for …" line in the matching step (also read aloud). No key needed.
* **Street-level photo at each turn (optional):** Mapillary, choosing the nearby photo that faces the
  way you should walk. Get a free token at https://www.mapillary.com/dashboard/developers (no credit card)
  and put `MAPILLARY_TOKEN=...` in `solweig/.env`. Without it, the photos are simply hidden.
* **Address search:** OpenStreetMap Nominatim, no key.

## What it costs: $0

| Piece | Service | Key? | Cost |
|---|---|---|---|
| Shade model | SOLWEIG (open source, runs on your laptop) | no | free |
| Street network, stairs, kerbs | OpenStreetMap via Overpass | no | free |
| Map view | OpenStreetMap tiles | no | free for light use ([policy](https://operations.osmfoundation.org/policies/tiles/)) |
| Satellite view | Esri World Imagery | no | free for non-commercial use with attribution |
| 3D buildings | OpenFreeMap | no | free |
| 3D terrain | AWS Terrain Tiles (open data) | no | free |
| Landmark photos | Wikipedia / Wikimedia Commons | no | free |
| Street-level photos | Mapillary | free token | free |
| Address search | Nominatim | no | free (max ~1 search/second) |
| Spoken directions | Your browser's speech engine | no | free, works offline |
| Hosting | Your own computer (`uvicorn`) | no | free |

No paid Google services are used anywhere.

## Limitations to know
* Shade is modelled for **one date** (sun path changes with the season); run `shade_maps` again per month or season
  and point `SHADE_DATA_DIR` at the one you want. Trees are leaf-on unless you change the CDSM.
* SOLWEIG's `shadow` output is geometry only. Tmrt/UTCI are also available from the same run if you
  want to route by thermal comfort (needs real weather input, not the lab's placeholder values).
* Accessibility quality is only as good as OSM tagging. Unmapped kerbs and surfaces are reported,
  not assumed safe.
* The free map services above are meant for personal or class use. If you publish this for many users,
  check each provider's usage policy (OSM tiles and Nominatim in particular).
