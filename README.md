# pedroute: walking routes for UBC and Western

Pedestrian routing on OpenStreetMap for two campuses, with optional route priorities and
step-by-step directions:

| id | Campus |
|---|---|
| `ubc` | University of British Columbia, Vancouver |
| `western` | Western University, London, Ontario |

```
config.yaml ─► scripts/build_graph.py --area ubc|western ─► data/<area>/graph.pkl ─► API ─► map
```

## Setup on Mac with Anaconda

Use a separate environment. Installing into Anaconda's `base` environment mixes NumPy
versions and causes `_ARRAY_API not found` errors.

In the VS Code terminal, inside this folder, run:

```bash
conda deactivate                      # leave (base)
conda env create -f environment.yml   # one-time, takes a few minutes
conda activate pedroute
pip install -e . --no-deps
which python                          # should end in anaconda3/envs/pedroute/bin/python
pytest                                # 15 tests should pass, offline
```

Then point VS Code at the environment: press `Cmd+Shift+P`, run **Python: Select
Interpreter**, and choose **pedroute**. Open a new terminal afterwards. Its prompt should show
`(pedroute)`.

If you don't use conda: `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`

## Build and run

1. **Build the campuses.** In **Run and Debug**, choose **1c. Build both campuses** and press F5
   (or run `python scripts/build_graph.py`). This downloads the walking network and the named
   buildings for each campus into `data/<area>/`. If the public Overpass server is busy, the
   build retries automatically. Re-run it if it still fails.
2. **Run the app.** Choose **2. Run API + map** and press F5, then open
   <http://127.0.0.1:8000>.
   - Pick a campus.
   - Set a **Start** (green) by clicking the map or typing a building name.
   - Set a **Destination** (red) the same way. Once a start is set, each map click moves the
     destination and reroutes from the same start.
   - Drag either marker to adjust it. **Swap** reverses the route and **Clear** starts over.
   - Under **Route priorities**, tick what matters to you (see below). The blue line is your
     route and the dashed grey line is the plain shortest route, shown when they differ.
   - Open **Step-by-step directions** for turn-by-turn instructions, each with the nearest named
     building as a landmark. Click a step to zoom to it on the map.

Example API request:
`/route?area=western&from_lat=43.0089&from_lon=-81.2737&to_lat=43.0125&to_lon=-81.2690`
returns the route line (GeoJSON), `length_m`, walking `minutes` at 4.8 km/h, a `summary`
(share shaded, share by main roads, crossings, stairs ...) and `directions`.
Add `&factors=shade,main_roads&max_detour=1.5` to prioritise factors; `/factors` lists them.

## Route priorities

| id | Prefers | Data (from OpenStreetMap) |
|---|---|---|
| `shade` | paths under trees | woods, tree rows, individual trees (5 m crown) |
| `main_roads` | paths away from busy roads | within 15 m of primary/secondary/tertiary/trunk roads |
| `lit` | well-lit paths | `lit=*` tags, otherwise street lamps within 20 m |
| `stairs` | step-free paths | `highway=steps` (strongly avoided) |
| `paved` | paved surfaces | `surface=*` (gravel, dirt, grass ... count as unpaved) |
| `covered` | covered walkways, for rain | `covered=*`, building passages, indoor corridors |
| `green` | parks and lawns | parks, gardens, grass, recreation grounds |
| `fewer_crossings` | fewer street crossings | `footway=crossing` (each counts as 40 m extra) |

Each edge costs `length × (1 + Σ weight × badness)`, plus a fixed amount per crossing. If the
result is longer than the "How far out of the way?" limit, the weights are halved until it
fits. Weights live in `FACTORS` in `src/pedroute/routing.py`. Scores are computed at build
time by `src/pedroute/enrich.py`, so rebuild after changing that file. OSM tree, lamp and
surface coverage on campuses is patchy, so treat these as best-effort.

## How the campus area is chosen

`config.yaml` first tries the OSM boundary of `place` (the campus polygon) and grows it by
`buffer_m`. If that name doesn't come back as a polygon, it uses a circle of `radius_m` around
`center`. Only the largest connected part of the path network is kept, so every point on the
map snaps to a path that can actually reach every other point.

Map tiles come from tile.openstreetmap.org, which is fine for development. Use a tile provider
for anything public.
