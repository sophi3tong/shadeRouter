# shadeRouter

Walking routes for the **UBC Vancouver** and **Western University (London, ON)** campuses that
can prefer **shade** and **well-lit paths**. Routing runs on OpenStreetMap data.

Pick a campus, type where you're starting and where you're going (or click the map), and
adjust the sliders. A green line shows the preferred route and a dashed grey line shows the
shortest one.

---

## Quick start (macOS)

You need **Python 3.10 or newer**, **git**, and **VS Code**. Run every command below in the VS Code
terminal (**Terminal ▸ New Terminal**), from inside the project folder.

### 1. Get the code

```bash
git clone https://github.com/sophi3tong/shadeRouter.git
cd shadeRouter
```

### 2. Create the Python environment (one time)

```bash
conda deactivate 2>/dev/null   # only matters if you use Anaconda; leaves "(base)"
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
```

Then check it:

```bash
which python      # must end in shadeRouter/.venv/bin/python
pytest            # all tests should pass
```

> **Anaconda users:** don't install into `(base)`. Doing so mixes NumPy versions and breaks
> with `_ARRAY_API not found`. The `.venv` above keeps this project separate. To stop new
> terminals from opening in `(base)`, run `conda config --set auto_activate_base false` once.

### 3. Point VS Code at the environment (one time)

Press `Cmd+Shift+P`, run **Python: Select Interpreter**, and choose **`.venv`**. If it isn't
listed, choose **Enter interpreter path…** and use `./.venv/bin/python`.
The bottom-right corner of VS Code should then show `('.venv')`, and the yellow
"could not be resolved" squiggles go away.

### 4. Build the campus data (first time, and after changing `config.yaml`)

```bash
python scripts/build_graph.py                 # both campuses
python scripts/build_graph.py --area ubc      # or just one
python scripts/build_graph.py --area western
```

This downloads paths, buildings, trees and streetlights from OpenStreetMap and scores every
path segment for shade and lighting. It takes a few minutes per campus the first time, and
downloads are cached. Each run ends with `Saved .../data/<campus>`.

### 5. Start the app

```bash
uvicorn pedroute.api:app --reload
```

Open **<http://127.0.0.1:8000>** in your browser. Press `Ctrl+C` in the terminal to stop the
server.

---

## Every time after that

Open the folder in VS Code, then run:

```bash
source .venv/bin/activate           # prompt should show (.venv)
git pull                            # get the latest changes
pip install -e .                    # only needed if dependencies changed
uvicorn pedroute.api:app --reload   # then open http://127.0.0.1:8000
```

Rebuild a campus (step 4) only when `config.yaml` or the build code changes.

### Running from VS Code buttons instead of the terminal

Use the **Run and Debug** panel (the ▶ with a bug in the left sidebar). Pick one of these from
the dropdown and press **F5**:

| Configuration | What it does |
|---|---|
| 1a. Build UBC / 1b. Build Western / 1c. Build both | Step 4 |
| 2. Run API + map | Step 5 |
| Tests | Runs `pytest` |

> Don't use the ▶ button at the top right while `build.py` is open. It runs that single file
> with whichever Python VS Code has selected, which may not be your `.venv`.

---

## Using the map

- **Campus:** choose UBC or Western from the dropdown.
- **From / To:** type a building name ("Koerner", "Middlesex"), an address, or `lat, lon`, then
  pick a result. You can also click the map, and drag the pins to adjust.
- **📍** uses your current location as the start, but only if you're on that campus.
- **⇅** swaps the start and the destination.
- **Sliders:** how strongly to prefer shade or lit paths, the time of day (shade changes as the
  sun moves), and the longest detour allowed compared with the shortest route.
- **Checkboxes:** never use paths tagged unlit, and avoid stairs.

The API is documented at <http://127.0.0.1:8000/docs>.

---

## Troubleshooting

| You see | Fix |
|---|---|
| `_ARRAY_API not found` / "compiled using NumPy 1.x" | You're running Anaconda's Python. `conda deactivate`, `source .venv/bin/activate`, and run it again. Check with `which python`. |
| `Import "geopandas" could not be resolved` (yellow squiggles) | VS Code is using the wrong interpreter. Redo step 3. |
| `attempted relative import with no known parent package` | You ran a file inside `src/` directly. Use `python scripts/build_graph.py` instead. |
| `503 Service Unavailable` / "not built yet" on the map | That campus hasn't been built. Run `python scripts/build_graph.py --area <ubc or western>`. |
| `No route satisfies these filters` | The filters (unlit paths or stairs) cut the start off from the destination. Untick one. |
| Build fails while downloading | OpenStreetMap servers are busy. Wait a minute and run it again (finished downloads are cached). |
| `ModuleNotFoundError: pedroute` | Run `pip install -e .` with `.venv` active. |

---

## SOLWEIG shade routing (Lab 4)

`solweig/` is a separate app that routes using hourly shadow maps from SOLWEIG (GEOG 4221A Lab 4)
instead of the OSM-based shade estimate. It also has wheelchair/accessibility filters, Map/Satellite/3D
views, spoken directions and landmark photos. It is free to run with no API keys.
See [`solweig/README.md`](solweig/README.md).

---

## Project layout

```
config.yaml            campus definitions + settings (edit this)
scripts/build_graph.py builds data/<campus>/ from OpenStreetMap
src/pedroute/
  graph.py             download the walking network, campus boundary
  enrich.py            shade (trees + building shadows), lighting, stairs per path segment
  routing.py           cost function, filters, detour cap
  build.py             the build pipeline
  api.py               web server: /route, /search, /areas, /meta
web/index.html         the map page
tests/                 offline tests (pytest)
data/<campus>/         build output (not in git): graph.pkl, edges.gpkg, places.json …
```

Open `data/<campus>/edges.gpkg` in QGIS, styled by `shade_14` or `light`, to see the scores on
a map.

## How routing works

Each path segment's cost is its length times a penalty factor:

```
cost = length × (1 + shade_weight·(1 − shade_at_hour) + light_weight·(1 − light))
```

- **Shade** is the fraction of a segment under tree canopy or inside a building's shadow at
  that hour. Shadows are computed from building heights and the sun position for each campus's
  own time zone.
- **Light** is a 0–1 score from nearby streetlights and the OpenStreetMap `lit` tag.
- **Filters** remove paths from the search entirely; they don't just add cost.
- If the preferred route is longer than *max detour × shortest*, the weights are softened
  until the route fits.

## Improving the data

OpenStreetMap has few trees and streetlights mapped on these campuses. For better results,
download campus or city open-data layers (tree canopy, street trees, buildings with heights,
streetlights). Save them in `data/`, set `canopy_path`, `trees_path`, `buildings_path` or
`lights_path` under that campus in `config.yaml`, and rebuild.

- **UBC:** UBC Campus + Community Planning / UBC GIS, City of Vancouver Open Data, and
  LidarBC.
- **Western:** City of London Open Data, Western Facilities Management, and the Map & Data
  Centre in Western Libraries.

To add another campus, add an entry under `areas:` in `config.yaml` and build it.
