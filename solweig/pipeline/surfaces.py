"""Build SOLWEIG input surfaces for a campus from free data.

    dem.tif   bare ground      AWS Terrain Tiles (open data, no key), resampled to the grid
    dsm.tif   ground + buildings  OSM building footprints with height / building:levels
    cdsm.tif  tree canopy height (relative to ground)  OSM trees, tree rows, woods

These are the same three rasters as Lab 4's ground_build / trees grids, but built from
OpenStreetMap so they work for UBC and Western. If you have LiDAR, build the DSM / CDSM as in
the lab instead and set dsm/cdsm/dem in campuses.yaml: those are used as-is.

    python -m pipeline.surfaces --campus ubc
"""
from __future__ import annotations

import argparse
import io
import math
import re
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject

from .campuses import Campus, load_campuses

TERRARIUM = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TERRAIN_ZOOM = 15
WEB_MERCATOR_HALF = 20037508.342789244
LEVEL_HEIGHT_M = 3.2
TYPE_HEIGHT_M = {"house": 7, "detached": 7, "semidetached_house": 7, "terrace": 8, "garage": 3,
                 "garages": 3, "shed": 3, "roof": 4, "carport": 3, "kiosk": 3, "hut": 3, "greenhouse": 4}
DEFAULT_BUILDING_HEIGHT_M = 10.0
TREE_HEIGHT_M = 12.0
TREE_CROWN_RADIUS_M = 4.0
TREE_ROW_RADIUS_M = 4.0
WOOD_HEIGHT_M = 18.0
# Terrain tiles are ~30 m data stored in 1 m height steps; measured over a few metres those
# steps look like 5-15% slopes. Smoothing at about the source resolution removes the terraces
# while keeping real hills (a 20 m sigma barely changes a slope that runs for 100 m).
TERRAIN_SMOOTH_SIGMA_M = 20.0


# ------------------------------------------------------------------ grid
def campus_grid(c: Campus):
    xmin, ymin, xmax, ymax = c.bbox_utm
    r = c.resolution_m
    w, h = int(round((xmax - xmin) / r)), int(round((ymax - ymin) / r))
    return from_origin(xmin, ymax, r, r), w, h


def write(path, arr, transform, crs):
    with rasterio.open(path, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                       dtype="float32", crs=crs, transform=transform, compress="lzw", nodata=-9999) as d:
        d.write(arr.astype(np.float32), 1)


# ------------------------------------------------------------------ terrain
def _tile_xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return int(math.floor(x)), int(math.floor(y))


def decode_terrarium(rgb: np.ndarray) -> np.ndarray:
    r, g, b = (rgb[..., i].astype(np.float32) for i in range(3))
    return r * 256 + g + b / 256 - 32768


def terrain_dem(c: Campus, cache: Path, fetch=None) -> np.ndarray:
    """Ground elevation on the campus grid from AWS Terrain Tiles (cached on disk)."""
    import httpx

    fetch = fetch or (lambda url: httpx.get(url, timeout=30, follow_redirects=True).raise_for_status().content)
    w, s, e, n = c.bbox_ll
    x0, y0 = _tile_xy(w, n, TERRAIN_ZOOM)
    x1, y1 = _tile_xy(e, s, TERRAIN_ZOOM)
    mosaic = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256), np.float32)
    for tx in range(x0, x1 + 1):
        for ty in range(y0, y1 + 1):
            f = cache / f"{TERRAIN_ZOOM}_{tx}_{ty}.png"
            if not f.exists():
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(fetch(TERRARIUM.format(z=TERRAIN_ZOOM, x=tx, y=ty)))
            rgb = np.asarray(Image.open(io.BytesIO(f.read_bytes())).convert("RGB"))
            mosaic[(ty - y0) * 256:(ty - y0 + 1) * 256, (tx - x0) * 256:(tx - x0 + 1) * 256] = decode_terrarium(rgb)
    # Ocean tiles can hold no-data (about -32768 m) and bathymetry: walking happens on land, and a
    # deep hole would distort shadows along the shore, so treat everything below sea level as 0 m.
    mosaic = np.maximum(mosaic, 0)
    size = 2 * WEB_MERCATOR_HALF / 2 ** TERRAIN_ZOOM / 256
    src_t = from_origin(-WEB_MERCATOR_HALF + x0 * 256 * size, WEB_MERCATOR_HALF - y0 * 256 * size, size, size)
    dst_t, width, height = campus_grid(c)
    dem = np.zeros((height, width), np.float32)
    reproject(mosaic, dem, src_transform=src_t, src_crs="EPSG:3857", dst_transform=dst_t,
              dst_crs=c.utm_crs, resampling=Resampling.bilinear)
    return gaussian_smooth(dem, TERRAIN_SMOOTH_SIGMA_M / c.resolution_m)


def gaussian_smooth(a: np.ndarray, sigma_px: float) -> np.ndarray:
    """Separable Gaussian blur with edge padding (numpy only)."""
    if sigma_px <= 0:
        return a
    r = int(math.ceil(3 * sigma_px))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_px) ** 2)
    k /= k.sum()
    out = np.pad(a.astype(np.float64), r, mode="edge")
    out = np.apply_along_axis(lambda v: np.convolve(v, k, mode="valid"), 0, out)
    out = np.apply_along_axis(lambda v: np.convolve(v, k, mode="valid"), 1, out)
    return out.astype(np.float32)


# ------------------------------------------------------------------ OSM features
def _first(v):
    if isinstance(v, (list, tuple)):
        v = v[0] if v else None
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v


def parse_height(v) -> float | None:
    v = _first(v)
    if v is None:
        return None
    s = str(v).strip().lower()
    m = re.search(r"\d+(\.\d+)?", s)
    if not m:
        return None
    h = float(m.group())
    if "'" in s or "ft" in s:
        h *= 0.3048
    return h if 0 < h < 400 else None


def building_height(row) -> float:
    h = parse_height(row.get("height"))
    if h:
        return h
    levels = parse_height(row.get("building:levels"))
    if levels:
        return levels * LEVEL_HEIGHT_M + 1.0
    return TYPE_HEIGHT_M.get(str(_first(row.get("building")) or ""), DEFAULT_BUILDING_HEIGHT_M)


def load_features(c: Campus, osm_file: str | None):
    import osmnx as ox

    tags = {"building": True, "natural": ["tree", "tree_row", "wood"], "landuse": ["forest"]}
    if osm_file:
        gdf = ox.features_from_xml(osm_file, tags=tags)
    else:
        w, s, e, n = c.bbox_ll
        gdf = ox.features_from_bbox(bbox=(w, s, e, n), tags=tags)
    return gdf.to_crs(c.utm_crs)


def rasterize_buildings(gdf, transform, shape) -> np.ndarray:
    if "building" not in gdf:
        return np.zeros(shape, np.float32)
    b = gdf[gdf["building"].notna() & gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    if b.empty:
        return np.zeros(shape, np.float32)
    b["h"] = [building_height(r) for _, r in b.iterrows()]
    b = b.sort_values("h")  # taller drawn last, so they win where footprints overlap
    return rasterize(zip(b.geometry, b["h"]), out_shape=shape, transform=transform, fill=0, dtype="float32")


def rasterize_trees(gdf, transform, shape) -> np.ndarray:
    shapes = []
    nat = gdf["natural"] if "natural" in gdf else None
    lu = gdf["landuse"] if "landuse" in gdf else None
    for i, row in gdf.iterrows():
        n = _first(nat[i]) if nat is not None else None
        l = _first(lu[i]) if lu is not None else None  # noqa: E741
        g = row.geometry
        if n == "tree" and g.geom_type == "Point":
            crown = parse_height(row.get("diameter_crown"))
            r = crown / 2 if crown else TREE_CROWN_RADIUS_M
            shapes.append((g.buffer(r), parse_height(row.get("height")) or TREE_HEIGHT_M))
        elif n == "tree_row" and g.geom_type in ("LineString", "MultiLineString"):
            shapes.append((g.buffer(TREE_ROW_RADIUS_M), parse_height(row.get("height")) or TREE_HEIGHT_M))
        elif (n == "wood" or l == "forest") and g.geom_type in ("Polygon", "MultiPolygon"):
            shapes.append((g, parse_height(row.get("height")) or WOOD_HEIGHT_M))
    if not shapes:
        return np.zeros(shape, np.float32)
    shapes.sort(key=lambda s: s[1])
    return rasterize(shapes, out_shape=shape, transform=transform, fill=0, dtype="float32")


# ------------------------------------------------------------------ main
def build_surfaces(c: Campus, out_dir: Path, osm_file: str | None = None, fetch=None) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {k: out_dir / f"{k}.tif" for k in ("dem", "dsm", "cdsm")}
    if c.dsm:  # LiDAR-derived rasters from campuses.yaml: use them directly
        print(f"Using LiDAR rasters from campuses.yaml for {c.name}")
        return {"dsm": Path(c.dsm), "cdsm": Path(c.cdsm) if c.cdsm else None, "dem": Path(c.dem) if c.dem else None}

    transform, w, h = campus_grid(c)
    print(f"{c.name}: {w}x{h} grid at {c.resolution_m} m in {c.utm_crs}")
    if c.dem:  # LiDAR ground DEM (e.g. from pipeline.dem_from_lidar): accurate slopes
        dem = np.zeros((h, w), np.float32)
        with rasterio.open(c.dem) as src:
            reproject(rasterio.band(src, 1), dem, dst_transform=transform, dst_crs=c.utm_crs,
                      resampling=Resampling.bilinear)
        print(f"  ground elevation {dem.min():.0f}-{dem.max():.0f} m (LiDAR DEM {c.dem})")
    else:
        dem = terrain_dem(c, out_dir.parent / "cache" / "terrain", fetch=fetch)
        print(f"  ground elevation {dem.min():.0f}-{dem.max():.0f} m (AWS Terrain Tiles, approximate)")
    feats = load_features(c, osm_file)
    bld = rasterize_buildings(feats, transform, (h, w))
    trees = rasterize_trees(feats, transform, (h, w))
    trees[bld > 0] = 0  # no canopy on roofs
    print(f"  buildings cover {100 * (bld > 0).mean():.1f}% (max {bld.max():.0f} m); "
          f"tree canopy {100 * (trees > 0).mean():.1f}%")
    write(paths["dem"], dem, transform, c.utm_crs)
    write(paths["dsm"], dem + bld, transform, c.utm_crs)
    write(paths["cdsm"], trees, transform, c.utm_crs)
    return paths


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--campus", required=True)
    ap.add_argument("--osm-file", help="Local .osm XML instead of downloading from OpenStreetMap")
    ap.add_argument("--data", default="data")
    args = ap.parse_args(argv)
    c = load_campuses()[args.campus]
    build_surfaces(c, Path(args.data) / c.id / "surfaces", args.osm_file)


if __name__ == "__main__":
    main()
