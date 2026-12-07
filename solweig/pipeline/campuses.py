"""Campus definitions (campuses.yaml) and the study-area geometry derived from them."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "campuses.yaml"


@dataclass
class Campus:
    id: str
    name: str
    lat: float
    lon: float
    half_size_m: float
    timezone: str
    resolution_m: float
    date: str
    hours: str
    dsm: str | None = None
    cdsm: str | None = None
    dem: str | None = None

    @property
    def utm_crs(self) -> str:
        zone = int(math.floor((self.lon + 180) / 6)) + 1
        return f"EPSG:{32600 + zone if self.lat >= 0 else 32700 + zone}"

    @property
    def bbox_utm(self) -> tuple[float, float, float, float]:
        """(xmin, ymin, xmax, ymax) in the campus UTM zone, snapped to the grid resolution."""
        x, y = Transformer.from_crs("EPSG:4326", self.utm_crs, always_xy=True).transform(self.lon, self.lat)
        r, h = self.resolution_m, self.half_size_m
        snap = lambda v: math.floor(v / r) * r  # noqa: E731
        return snap(x - h), snap(y - h), snap(x + h), snap(y + h)

    @property
    def bbox_ll(self) -> tuple[float, float, float, float]:
        """(west, south, east, north) in degrees, covering the UTM box."""
        xmin, ymin, xmax, ymax = self.bbox_utm
        t = Transformer.from_crs(self.utm_crs, "EPSG:4326", always_xy=True)
        lons, lats = t.transform([xmin, xmax, xmin, xmax], [ymin, ymin, ymax, ymax])
        return min(lons), min(lats), max(lons), max(lats)

    def utc_offset(self, date: str | None = None) -> float:
        d = datetime.strptime(date or self.date, "%Y-%m-%d").replace(hour=12, tzinfo=ZoneInfo(self.timezone))
        return d.utcoffset().total_seconds() / 3600


def load_campuses(path: str | Path | None = None) -> dict[str, Campus]:
    """Read campuses.yaml (or the file named by the SHADE_CAMPUSES environment variable)."""
    path = path or os.environ.get("SHADE_CAMPUSES") or CONFIG
    cfg = yaml.safe_load(Path(path).read_text())
    out = {}
    for cid, c in cfg["campuses"].items():
        out[cid] = Campus(
            id=cid,
            name=c["name"],
            lat=c["center"][0],
            lon=c["center"][1],
            half_size_m=c.get("half_size_m", 1500),
            timezone=c["timezone"],
            resolution_m=c.get("resolution_m", cfg.get("resolution_m", 2)),
            date=c.get("date", cfg.get("default_date", "2025-07-15")),
            hours=c.get("hours", cfg.get("hours", "6-21")),
            dsm=c.get("dsm"),
            cdsm=c.get("cdsm"),
            dem=c.get("dem"),
        )
    return out
