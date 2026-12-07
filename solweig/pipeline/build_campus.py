"""Build everything a campus needs, in one command.

    python -m pipeline.build_campus --campus ubc
    python -m pipeline.build_campus --campus western
    python -m pipeline.build_campus --all

Steps (each writes under data/<campus>/):
  1. surfaces/   DEM, DSM, CDSM from OpenStreetMap + AWS Terrain Tiles (or your LiDAR rasters)
  2. shade/      SOLWEIG shadow map for every hour of the day + web overlays
  3. network.json  walking network with hourly shade, slope, stairs, kerbs, surfaces
"""
from __future__ import annotations

import argparse
from pathlib import Path

from . import build_network, shade_maps
from .campuses import load_campuses
from .surfaces import build_surfaces


def build(cid: str, data: Path, osm_file: str | None = None, date: str | None = None, skip_surfaces=False):
    c = load_campuses()[cid]
    out = data / c.id
    date = date or c.date
    print(f"\n=== {c.name} ({date}) ===")
    if skip_surfaces and (out / "surfaces" / "dsm.tif").exists():
        s = {k: out / "surfaces" / f"{k}.tif" for k in ("dem", "dsm", "cdsm")}
    else:
        s = build_surfaces(c, out / "surfaces", osm_file)

    argv = ["--dsm", str(s["dsm"]), "--date", date, "--utc-offset", str(c.utc_offset(date)),
            "--hours", c.hours, "--out", str(out)]
    if s.get("cdsm"):
        argv += ["--cdsm", str(s["cdsm"])]
    if s.get("dem"):
        argv += ["--dem", str(s["dem"])]
    shade_maps.main(argv)

    argv = ["--shade-dir", str(out / "shade"), "--out", str(out / "network.json")]
    argv += ["--dem", str(s["dem"])] if s.get("dem") else ["--dsm", str(s["dsm"])]
    if osm_file:
        argv += ["--osm-file", osm_file]
    build_network.main(argv)
    print(f"Done: {c.name}. Start the app with:  uvicorn server.app:app --reload")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--campus", choices=sorted(load_campuses()))
    g.add_argument("--all", action="store_true")
    ap.add_argument("--date", help="YYYY-MM-DD (default from campuses.yaml)")
    ap.add_argument("--osm-file", help="Local .osm XML instead of downloading (one campus only)")
    ap.add_argument("--skip-surfaces", action="store_true", help="Reuse data/<campus>/surfaces if present")
    ap.add_argument("--data", default="data")
    args = ap.parse_args(argv)
    for cid in (sorted(load_campuses()) if args.all else [args.campus]):
        build(cid, Path(args.data), args.osm_file, args.date, args.skip_surfaces)


if __name__ == "__main__":
    main()
