"""Optional step 0: bare-ground DEM from LiDAR (Lab 4, Parts 2-3) for accurate slopes.

The lab rasterises the *maximum* Z per cell, which is right for shadow casting
but wrong for slope: we want the walking surface. Here we keep only ground
points (class 2), take the *mean* Z per cell, and fill the holes under
buildings so every sidewalk has an elevation.

    python -m pipeline.dem_from_lidar --las 491000_5458000_clip.las --res 1 --out data/ground_dem.tif
"""
from __future__ import annotations

import argparse

import laspy
import numpy as np
import rasterio
from rasterio.fill import fillnodata
from rasterio.transform import from_origin


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--las", required=True)
    ap.add_argument("--res", type=float, default=1.0)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    las = laspy.read(args.las)
    g = np.asarray(las.classification) == 2
    x, y, z = np.asarray(las.x)[g], np.asarray(las.y)[g], np.asarray(las.z)[g]
    xmin, ymax = x.min(), y.max()
    w = int(np.ceil((x.max() - xmin) / args.res))
    h = int(np.ceil((ymax - y.min()) / args.res))
    cols = np.clip(((x - xmin) / args.res).astype(int), 0, w - 1)
    rows = np.clip(((ymax - y) / args.res).astype(int), 0, h - 1)

    total = np.zeros((h, w), np.float64)
    count = np.zeros((h, w), np.int32)
    np.add.at(total, (rows, cols), z)
    np.add.at(count, (rows, cols), 1)
    dem = np.where(count > 0, total / np.maximum(count, 1), np.nan).astype(np.float32)

    mask = np.isfinite(dem).astype(np.uint8)
    dem = fillnodata(np.nan_to_num(dem, nan=0), mask=mask, max_search_distance=200)
    crs = las.header.parse_crs()
    if crs is None:
        raise SystemExit("LAS file has no CRS")
    with rasterio.open(
        args.out, "w", driver="GTiff", height=h, width=w, count=1, dtype="float32",
        crs=crs, transform=from_origin(xmin, ymax, args.res, args.res), compress="lzw",
    ) as dst:
        dst.write(dem, 1)
    print(f"Ground DEM {w}x{h} written to {args.out}")


if __name__ == "__main__":
    main()
