"""Shared helpers for the shade pipeline."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio

SHADE_FILE_RE = re.compile(r"shadow_(\d{2})\.tif$")


def apply_affine(t, xs, ys):
    """Apply an affine transform to coordinate arrays (rasterio is deprecating ``t * (x, y)``)."""
    xs, ys = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    return t.a * xs + t.b * ys + t.c, t.d * xs + t.e * ys + t.f


@dataclass
class ShadeStack:
    """All hourly SOLWEIG shadow rasters for one date, stacked as uint8.

    values: (n_hours, rows, cols) with 0 = fully shaded ... 100 = fully sunlit,
            255 = no data (outside the modelled area).
    """

    hours: list[int]
    values: np.ndarray
    transform: rasterio.Affine
    crs: rasterio.crs.CRS
    date: str

    NODATA = 255

    def sample(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        """Sun fraction (0..1) at map coordinates for every hour -> (n_hours, n_points).

        NaN where the point is outside the raster.
        """
        inv = ~self.transform
        cols, rows = apply_affine(inv, xs, ys)
        cols = np.floor(cols).astype(int)
        rows = np.floor(rows).astype(int)
        _, h, w = self.values.shape
        inside = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
        out = np.full((len(self.hours), len(cols)), np.nan, dtype=np.float32)
        if inside.any():
            v = self.values[:, rows[inside], cols[inside]].astype(np.float32)
            v[v == self.NODATA] = np.nan
            out[:, inside] = v / 100.0
        return out


def load_shade_stack(shade_dir: str | Path) -> ShadeStack:
    shade_dir = Path(shade_dir)
    meta = json.loads((shade_dir / "shade_meta.json").read_text())
    files = sorted(
        (int(m.group(1)), p)
        for p in shade_dir.glob("shadow_*.tif")
        if (m := SHADE_FILE_RE.search(p.name))
    )
    if not files:
        raise FileNotFoundError(f"No shadow_HH.tif files in {shade_dir}")
    layers = []
    transform = crs = None
    for _, p in files:
        with rasterio.open(p) as src:
            a = src.read(1).astype(np.float32)
            nodata = src.nodata
            transform, crs = src.transform, src.crs
        bad = ~np.isfinite(a)
        if nodata is not None:
            bad |= a == nodata
        q = np.clip(np.round(a * 100), 0, 100).astype(np.uint8)
        q[bad] = ShadeStack.NODATA
        layers.append(q)
    return ShadeStack(
        hours=[h for h, _ in files],
        values=np.stack(layers),
        transform=transform,
        crs=crs,
        date=meta["date"],
    )


@dataclass
class ElevationGrid:
    values: np.ndarray  # float32, NaN = nodata
    transform: rasterio.Affine
    crs: rasterio.crs.CRS

    def sample(self, xs, ys) -> np.ndarray:
        inv = ~self.transform
        cols, rows = apply_affine(inv, xs, ys)
        cols = np.floor(cols).astype(int)
        rows = np.floor(rows).astype(int)
        h, w = self.values.shape
        inside = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
        out = np.full(len(cols), np.nan, dtype=np.float32)
        out[inside] = self.values[rows[inside], cols[inside]]
        return out


def load_elevation(path: str | Path, suppress_roofs: bool = False) -> ElevationGrid:
    """Load a ground DEM (preferred) or a DSM.

    With ``suppress_roofs`` (used when only a DSM is available) a 7x7 minimum
    filter is applied, so a footpath that runs next to a building does not pick
    up the roof height.
    """
    with rasterio.open(path) as src:
        a = src.read(1).astype(np.float32)
        if src.nodata is not None:
            a[a == src.nodata] = np.nan
        transform, crs = src.transform, src.crs
    if suppress_roofs:
        a = _min_filter(a, 3)
    return ElevationGrid(a, transform, crs)


def _min_filter(a: np.ndarray, r: int) -> np.ndarray:
    filled = np.where(np.isfinite(a), a, np.inf)
    padded = np.pad(filled, r, mode="edge")
    out = np.full_like(filled, np.inf)
    h, w = a.shape
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out = np.minimum(out, padded[r + dy : r + dy + h, r + dx : r + dx + w])
    out[~np.isfinite(out)] = np.nan
    return out
