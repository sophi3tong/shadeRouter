# Shade Router: SOLWEIG shade routing for UBC and Western

Walking directions for the **UBC Vancouver** and **Western University (London, ON)** campuses that
follow the shade, using hourly shadow maps from **SOLWEIG** (the urban climate model from GEOG 4221A
Lab 4). Includes wheelchair and mobility filters, Map/Satellite/3D views, spoken directions and
landmark photos. A toggle at the top of the page switches between the two campuses.
**Free to run: no API keys, no billing account.**

This folder is separate from the campus app in the repo root (`pedroute`). It has its own
`requirements.txt`, and you run it from inside `solweig/`.

```
OpenStreetMap buildings + trees ─┐
AWS terrain (or your LiDAR) ─────┴─► DSM + CDSM + DEM ─► SOLWEIG, every hour ─► shade per sidewalk ─► router ─► web map
                                      (Lab 4 Parts 2-3)   (Lab 4 Part 4, looped)   + slope, stairs, curbs
```

## Quick start (macOS)

**Needs Python 3.11, 3.12 or 3.13.** SOLWEIG doesn't support 3.14 yet. On a Mac with Homebrew,
use `python3.12` (install it with `brew install python@3.12` if needed). Run `conda deactivate` first if
your prompt shows `(base)`.

```bash
cd solweig
python3.12 -m venv .venv
source .venv/bin/activate
python --version          # must be 3.11-3.13
pip install --upgrade pip
pip install -r requirements.txt
```

### Build the campuses (one time each, about 10-30 min per campus)

```bash
python -m pipeline.build_campus --campus ubc
```

```bash
python -m pipeline.build_campus --campus western
```

Each build downloads buildings, trees and paths from OpenStreetMap and ground elevation from AWS
Terrain Tiles, makes the SOLWEIG inputs, runs SOLWEIG for every hour from 6 AM to 9 PM, and builds
the walking network. Everything goes in `data/ubc/` or `data/western/`. If a download fails because
OpenStreetMap is busy, wait a minute and run it again (finished downloads are cached).

### Run the app

```bash
uvicorn server.app:app --reload
```

Open http://127.0.0.1:8000, then pick **UBC Vancouver** or **Western University** at the top. A campus
you haven't built yet shows the command to build it. Press `Ctrl+C` to stop the server.

Next time you only need:

```bash
cd ~/shadeRouter/solweig
```
```bash
source .venv/bin/activate
```
```bash
uvicorn server.app:app --reload
```

## Settings: `campuses.yaml`

| Setting | Meaning |
|---|---|
| `center`, `half_size_m` | Square study area around the campus (UBC: 3 km x 3 km, Western: 2.4 km x 2.4 km) |
| `default_date` | Day SOLWEIG models (sun path changes with the season). Or use `--date 2025-10-01` when building. |
| `hours` | Hours to model, e.g. `6-21` |
| `resolution_m` | Grid size. 2 m is the default; 1 m is sharper but about 4x slower |
| `timezone` | Sets the UTC offset for the date automatically (PDT for UBC, EDT for Western in summer) |

## How Lab 4 maps onto this

| Lab 4 | Here |
|---|---|
| Parts 2-3: LiDAR → DSM (buildings) and CDSM (trees) rasters | `pipeline/surfaces.py` makes the same rasters from OpenStreetMap: building footprints with `height` / `building:levels`, and trees, tree rows and woods. Ground comes from AWS Terrain Tiles. |
| Part 4: `SurfaceData.prepare` + `calculate(outputs=["shadow"])` for one hour | `pipeline/shade_maps.py`: the same calls, run for **every hour of the day**. |
| Categorical map: building shade / tree shade / sun | The same three classes on the map overlay (blue / green / amber). |

## Better data (optional): LiDAR, as in the lab

OpenStreetMap is missing some building heights and many trees, and free terrain tiles only give
approximate slopes. For the most accurate shade and slopes, process LiDAR the same way as in Lab 4
and point `campuses.yaml` at the results:

- **UBC:** LidarBC (free) or City of Vancouver LiDAR. **Western:** Ontario GeoHub LiDAR or City of London open data.
- Ground DEM (accurate slopes for the wheelchair filter):

  ```bash
  python -m pipeline.dem_from_lidar --las your_tile.las --res 1 --out data/ubc_dem.tif
  ```

  then add `dem: data/ubc_dem.tif` under `ubc:` in `campuses.yaml`. Buildings and trees still come from OpenStreetMap.
- Full LiDAR surfaces: also set `dsm:` (ground + buildings, max Z per cell) and `cdsm:` (tree canopy height),
  built as in Lab 4 Part 3. These are then used instead of OpenStreetMap.

Rebuild the campus afterwards with `python -m pipeline.build_campus --campus ubc`.

## Test without building a campus

```bash
python -m pytest -q tests/
```

The tests build small made-up campuses (street grid, towers, trees, stairs, a hill, a raised curb),
run SOLWEIG, and check the routing and the API. They don't need internet.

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

### 3. Map / Satellite / 3D (text buttons, no icons)
* **Map** (OpenStreetMap) or **Satellite** (Esri World Imagery + road/label overlays).
* **3D**: tilts the camera, extrudes buildings (OpenFreeMap), and drapes terrain (AWS Terrarium).
  Works with either base map.
* Drag to pan. Right-click-drag or Ctrl-drag to **rotate and tilt**; two fingers on touch screens.
  There are also text buttons for zoom, rotate, tilt, face north, orbit and show route.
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
| Street network, stairs, curbs, buildings, trees | OpenStreetMap via Overpass | no | free |
| Map view | OpenStreetMap tiles | no | free for light use ([policy](https://operations.osmfoundation.org/policies/tiles/)) |
| Satellite view | Esri World Imagery | no | free for non-commercial use with attribution |
| 3D buildings | OpenFreeMap | no | free |
| Ground elevation + 3D terrain | AWS Terrain Tiles (open data) | no | free |
| Landmark photos | Wikipedia / Wikimedia Commons | no | free |
| Street-level photos | Mapillary | free token | free |
| Address search | Nominatim | no | free (max ~1 search/second) |
| Spoken directions | Your browser's speech engine | no | free, works offline |
| Hosting | Your own computer (`uvicorn`) | no | free |

No paid Google services are used anywhere.

## Limitations to know
* **Shade is for one date** (summer by default). Rebuild with `--date` for other seasons. Trees are leaf-on.
* **Building heights:** OpenStreetMap buildings without a `height` or `building:levels` tag get a typical
  height (10 m; houses 7 m). Trees mapped as areas get 18 m. LiDAR fixes both (see "Better data").
* **Slopes** from free terrain tiles are smoothed approximations (good for hills, not for a short ramp).
  Use a LiDAR DEM for wheelchair-grade accuracy, and OSM `incline=*` tags are always respected.
* **Accessibility tags** (curbs, surfaces, widths) are only as good as OpenStreetMap. Unmapped curbs and
  surfaces are reported, not assumed safe.
* The free map services are meant for personal or class use. If you publish this for many users,
  check each provider's usage policy (OSM tiles and Nominatim in particular).
