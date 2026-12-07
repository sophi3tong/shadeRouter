"""Step 1: hourly shade maps with SOLWEIG (same model setup as Lab 4, Part 4).

Runs SOLWEIG once for every hour of the chosen day and writes:

    <out>/shade/shadow_HH.tif      SOLWEIG shadow (0 = shaded, 1 = sunlit), native CRS
    <out>/shade/shade_meta.json    date / hours / CRS
    <out>/shade/web/HH.png         colour overlay for the web map (EPSG:3857)
    <out>/shade/web/overlay.json   overlay corner coordinates for MapLibre

Examples
--------
Run SOLWEIG (DSM + CDSM supplied with the lab):

    python -m pipeline.shade_maps --dsm ground_build_grid_173.tif \
        --cdsm trees_grid_173.tif --date 2025-07-15 --utc-offset -7 \
        --hours 6-21 --out data

Re-use shadow rasters you already produced in the lab notebook
(e.g. shadow_test/1000, 1200, 1400 ...):

    python -m pipeline.shade_maps --import-dir shadow_test --date 2025-07-15 --out data
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from pyproj import Transformer
from rasterio.warp import Resampling, calculate_default_transform, reproject

HOUR_IN_NAME = re.compile(r"_(\d{2})(\d{2})\.tif$")


def parse_hours(text: str) -> list[int]:
    hours: set[int] = set()
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            hours.update(range(int(a), int(b) + 1))
        else:
            hours.add(int(part))
    return sorted(h for h in hours if 0 <= h <= 23)


def run_solweig(args, shade_dir: Path) -> None:
    import solweig  # imported lazily: heavy, and not needed for --import-dir

    work_dir = Path(args.out) / "solweig_cache"
    run_dir = Path(args.out) / "solweig_run"
    work_dir.mkdir(parents=True, exist_ok=True)

    print("Compute backend:", solweig.get_compute_backend())
    surface = solweig.SurfaceData.prepare(
        dsm=args.dsm, cdsm=args.cdsm, dem=args.dem, working_dir=str(work_dir)
    )
    location = solweig.Location.from_dsm_crs(
        args.dsm, utc_offset=args.utc_offset, altitude=args.altitude
    )
    day = datetime.strptime(args.date, "%Y-%m-%d")
    # As in the lab, weather values are representative: shadow geometry depends
    # only on sun position + 3D surfaces, not on air temperature.
    weather = [
        solweig.Weather(
            datetime=day.replace(hour=h), ta=25.0, rh=50.0, global_rad=800.0, ws=2.0
        )
        for h in parse_hours(args.hours)
    ]
    print(f"Running SOLWEIG for {len(weather)} hours on {args.date} ...")
    solweig.calculate(
        surface=surface,
        weather=weather,
        location=location,
        output_dir=str(run_dir),
        outputs=["shadow"],
        conifer=args.conifer,
    )
    import_shadow_files(run_dir, shade_dir)


def import_shadow_files(src_dir: Path, shade_dir: Path) -> None:
    found = 0
    for p in sorted(Path(src_dir).rglob("*.tif")):
        if "shadow" not in p.name.lower():
            continue
        m = HOUR_IN_NAME.search(p.name)
        if not m:
            continue
        hour = int(m.group(1))
        shutil.copy(p, shade_dir / f"shadow_{hour:02d}.tif")
        found += 1
    if not found:
        raise SystemExit(f"No SOLWEIG shadow_*_HHMM.tif files under {src_dir}")
    print(f"Collected {found} hourly shadow rasters into {shade_dir}")


# Colours: deep shade (buildings) -> blue, partial (tree canopy) -> green, sun -> warm, translucent.
def colourise(sun: np.ndarray, valid: np.ndarray) -> np.ndarray:
    rgba = np.zeros(sun.shape + (4,), dtype=np.uint8)
    shade = valid & (sun < 0.15)
    partial = valid & (sun >= 0.15) & (sun < 0.85)
    sunny = valid & (sun >= 0.85)
    rgba[shade] = (37, 70, 160, 150)
    rgba[partial] = (46, 140, 90, 130)
    rgba[sunny] = (255, 190, 60, 70)
    return rgba


def write_web_overlays(shade_dir: Path) -> None:
    web = shade_dir / "web"
    web.mkdir(exist_ok=True)
    coords = None
    hours = []
    for p in sorted(shade_dir.glob("shadow_*.tif")):
        hour = int(p.stem.split("_")[1])
        with rasterio.open(p) as src:
            dst_crs = "EPSG:3857"
            transform, width, height = calculate_default_transform(
                src.crs, dst_crs, src.width, src.height, *src.bounds
            )
            dst = np.full((height, width), np.nan, dtype=np.float32)
            reproject(
                source=src.read(1).astype(np.float32),
                destination=dst,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,
                dst_transform=transform,
                dst_crs=dst_crs,
                dst_nodata=np.nan,
                resampling=Resampling.nearest,
            )
        Image.fromarray(colourise(dst, np.isfinite(dst)), "RGBA").save(
            web / f"{hour:02d}.png", optimize=True
        )
        hours.append(hour)
        if coords is None:
            to_ll = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
            x0, y0 = transform.c, transform.f
            x1, y1 = transform.c + transform.a * width, transform.f + transform.e * height
            # MapLibre image source: top-left, top-right, bottom-right, bottom-left
            coords = [list(to_ll.transform(x, y)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    (web / "overlay.json").write_text(json.dumps({"hours": hours, "coordinates": coords}))
    print(f"Wrote {len(hours)} web overlays to {web}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsm", help="Ground + building DSM (absolute elevations)")
    ap.add_argument("--cdsm", help="Tree canopy DSM (heights above ground)")
    ap.add_argument("--dem", help="Optional bare-ground DEM")
    ap.add_argument("--import-dir", help="Skip SOLWEIG; collect existing shadow rasters from this folder")
    ap.add_argument("--date", required=True, help="YYYY-MM-DD")
    ap.add_argument("--hours", default="6-21", help="e.g. 6-21 or 10,12,14,16,18")
    ap.add_argument("--utc-offset", type=float, default=-7)
    ap.add_argument("--altitude", type=float, default=50)
    ap.add_argument("--conifer", action="store_true", help="Treat trees as evergreen (leaf-on all year)")
    ap.add_argument("--out", default="data")
    args = ap.parse_args(argv)

    shade_dir = Path(args.out) / "shade"
    shade_dir.mkdir(parents=True, exist_ok=True)
    if args.import_dir:
        import_shadow_files(Path(args.import_dir), shade_dir)
    else:
        if not args.dsm:
            ap.error("--dsm is required unless --import-dir is given")
        run_solweig(args, shade_dir)

    with rasterio.open(next(shade_dir.glob("shadow_*.tif"))) as src:
        crs = src.crs.to_string()
    (shade_dir / "shade_meta.json").write_text(
        json.dumps({"date": args.date, "utc_offset": args.utc_offset, "crs": crs})
    )
    write_web_overlays(shade_dir)


if __name__ == "__main__":
    main()
