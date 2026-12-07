"""Shade- and accessibility-aware pedestrian routing over the pipeline's network.json.

Core idea (filter: "extra time I'm willing to spend for shade"):

1. Hard accessibility rules remove segments the traveller cannot use
   (stairs, slopes above their limit, raised kerbs, rough surfaces, narrow paths ...).
2. Each segment costs   travel_time * (1 + lambda * sun_fraction(t))
   where sun_fraction comes from the SOLWEIG raster for the moment the
   traveller is actually on that segment (hourly maps, linearly interpolated).
3. We sweep lambda from 0 (pure fastest) upwards, collect the distinct routes,
   and recommend the one with the least time in direct sun whose duration is
   within  fastest * (1 + max_extra_pct / 100).
"""
from __future__ import annotations

import heapq
import json
import math
from dataclasses import dataclass, field, asdict
from pathlib import Path

ROUGH_SURFACES = {
    "sett", "cobblestone", "unhewn_cobblestone", "pebblestone", "gravel", "dirt", "earth",
    "ground", "grass", "sand", "mud", "woodchips", "rock", "stepping_stones",
}
ROUGH_SMOOTHNESS = {"bad", "very_bad", "horrible", "very_horrible", "impassable"}
LAMBDAS = [0.0, 0.25, 0.6, 1.2, 2.5, 5.0, 10.0]

# Per-mode defaults (overridable by the client)
MODE_DEFAULTS = {
    "walk":         dict(speed=1.35, max_grade_pct=None, avoid_stairs=False, avoid_raised_kerbs=False, avoid_rough=False, min_width_m=0.0),
    "wheelchair":   dict(speed=1.0,  max_grade_pct=8.33, avoid_stairs=True,  avoid_raised_kerbs=True,  avoid_rough=True,  min_width_m=0.9),
    "mobility_aid": dict(speed=0.85, max_grade_pct=10.0, avoid_stairs=True,  avoid_raised_kerbs=True,  avoid_rough=True,  min_width_m=0.0),
    "stroller":     dict(speed=1.2,  max_grade_pct=12.0, avoid_stairs=True,  avoid_raised_kerbs=True,  avoid_rough=False, min_width_m=0.0),
}


@dataclass
class Profile:
    mode: str = "walk"
    max_extra_pct: float = 20.0
    max_grade_pct: float | None = None
    avoid_stairs: bool | None = None
    avoid_raised_kerbs: bool | None = None
    avoid_rough: bool | None = None
    min_width_m: float | None = None
    speed: float | None = None

    def resolved(self) -> "Profile":
        d = MODE_DEFAULTS.get(self.mode, MODE_DEFAULTS["walk"])
        p = Profile(**asdict(self))
        for k, v in d.items():
            if getattr(p, k) is None:
                setattr(p, k, v)
        return p


@dataclass
class Leg:
    edge: int
    fwd: bool
    t0: float  # seconds after departure
    dur: float
    sun: float | None  # 0..1, None = outside the shade model


@dataclass
class RouteResult:
    legs: list[Leg]
    nodes: list[str]
    cost: float
    lam: float
    summary: dict = field(default_factory=dict)


class NoRoute(Exception):
    def __init__(self, message, blocked_by=None):
        super().__init__(message)
        self.blocked_by = blocked_by or []


class Router:
    def __init__(self, network: dict):
        self.meta = network["meta"]
        self.hours = self.meta["hours"]
        self.nodes = network["nodes"]
        self.edges = network["edges"]
        self.adj: dict[str, list[tuple[str, int, bool]]] = {}
        for i, e in enumerate(self.edges):
            self.adj.setdefault(e["u"], []).append((e["v"], i, True))
            self.adj.setdefault(e["v"], []).append((e["u"], i, False))
        self._ids = list(self.nodes)
        self._lon = [self.nodes[n]["ll"][0] for n in self._ids]
        self._lat = [self.nodes[n]["ll"][1] for n in self._ids]

    @classmethod
    def from_file(cls, path: str | Path) -> "Router":
        return cls(json.loads(Path(path).read_text()))

    # ---------------------------------------------------------------- helpers
    def nearest_node(self, lon: float, lat: float) -> tuple[str, float]:
        k = math.cos(math.radians(lat))
        best, bd = None, float("inf")
        for i, nid in enumerate(self._ids):
            if not self.adj.get(nid):
                continue
            d = ((self._lon[i] - lon) * k) ** 2 + (self._lat[i] - lat) ** 2
            if d < bd:
                best, bd = nid, d
        return best, math.sqrt(bd) * 111_320

    def sun_at(self, e: dict, t_hours: float) -> float | None:
        """Sun fraction of edge e at local clock time t_hours (e.g. 14.5)."""
        s = e.get("sun")
        if s is None:
            return None
        h = self.hours
        if t_hours < h[0] - 1 or t_hours > h[-1] + 1:
            return 0.0  # outside modelled daylight hours
        if t_hours <= h[0]:
            return s[0] / 100
        if t_hours >= h[-1]:
            return s[-1] / 100
        for i in range(len(h) - 1):
            if h[i] <= t_hours <= h[i + 1]:
                f = (t_hours - h[i]) / (h[i + 1] - h[i])
                return (s[i] * (1 - f) + s[i + 1] * f) / 100
        return s[-1] / 100

    @staticmethod
    def directional(e: dict, fwd: bool) -> dict:
        if fwd:
            return dict(rise=e["rise"], up=e["up_max"], down=e["down_max"], gain=e["gain"], loss=e["loss"])
        return dict(rise=-e["rise"], up=e["down_max"], down=e["up_max"], gain=e["loss"], loss=e["gain"])

    def edge_rule(self, i: int, fwd: bool, p: Profile) -> tuple[bool, str | None]:
        """Is the edge usable for this traveller? Returns (allowed, reason_if_not)."""
        e = self.edges[i]
        if e["steps"] and p.avoid_stairs:
            return False, "stairs"
        if p.mode == "wheelchair" and e.get("wheelchair") == "no":
            return False, "not_wheelchair_accessible"
        if p.max_grade_pct is not None and not e["steps"]:
            d = self.directional(e, fwd)
            if max(d["up"], d["down"]) * 100 > p.max_grade_pct + 0.5:
                return False, "slope"
        entered = e["v"] if fwd else e["u"]
        if p.avoid_raised_kerbs and (e.get("kerb") == "raised" or self.nodes[entered].get("kerb") == "raised"):
            return False, "raised_kerb"
        if p.avoid_rough and (e.get("surface") in ROUGH_SURFACES or e.get("smoothness") in ROUGH_SMOOTHNESS):
            return False, "rough_surface"
        if p.min_width_m and e.get("width") is not None and e["width"] < p.min_width_m:
            return False, "narrow"
        return True, None

    def travel_time(self, i: int, fwd: bool, p: Profile) -> float:
        e = self.edges[i]
        L = max(e["len"], 0.1)
        if e["steps"]:
            # step_count from OSM, else estimate from the measured rise (17 cm risers) or the length
            n = e.get("step_count") or (abs(e["rise"]) / 0.17 if abs(e["rise"]) > 0.5 else L / 0.3)
            going_up = (e["rise"] >= 0) == fwd
            return max(n * (0.6 if going_up else 0.45), L / 0.5) + 2.0
        g = self.directional(e, fwd)["rise"] / L
        if p.mode == "walk":
            # Tobler's hiking function, normalised so flat ground = base speed
            f = math.exp(-3.5 * abs(g + 0.05)) / math.exp(-3.5 * 0.05)
        else:
            k = {"wheelchair": 12, "mobility_aid": 8, "stroller": 6}.get(p.mode, 8)
            f = 1 / (1 + k * g) if g > 0 else (0.85 if g < -0.05 else 1.0)
        t = L / (p.speed * max(f, 0.15))
        if p.mode != "walk" and (e.get("surface") in ROUGH_SURFACES or e.get("smoothness") in ROUGH_SMOOTHNESS):
            t *= 1.3
        return t

    # ------------------------------------------------------------- search
    def _dijkstra(self, src, dst, p: Profile, lam: float, depart_h: float) -> RouteResult | None:
        dist = {src: 0.0}
        elapsed = {src: 0.0}
        prev: dict[str, tuple[str, int, bool]] = {}
        heap = [(0.0, 0, src)]
        counter = 1
        tt_cache: dict[tuple[int, bool], float | None] = {}
        while heap:
            c, _, u = heapq.heappop(heap)
            if u == dst:
                break
            if c > dist.get(u, float("inf")):
                continue
            for v, i, fwd in self.adj.get(u, ()):
                key = (i, fwd)
                if key not in tt_cache:
                    ok, _ = self.edge_rule(i, fwd, p)
                    tt_cache[key] = self.travel_time(i, fwd, p) if ok else None
                tt = tt_cache[key]
                if tt is None:
                    continue
                t_mid = depart_h + (elapsed[u] + tt / 2) / 3600
                sun = self.sun_at(self.edges[i], t_mid)
                nc = c + tt * (1 + lam * (1.0 if sun is None else sun))
                if nc < dist.get(v, float("inf")) - 1e-9:
                    dist[v] = nc
                    elapsed[v] = elapsed[u] + tt
                    prev[v] = (u, i, fwd)
                    heapq.heappush(heap, (nc, counter, v))
                    counter += 1
        if dst not in dist:
            return None
        chain = []
        n = dst
        while n != src:
            u, i, fwd = prev[n]
            chain.append((u, i, fwd))
            n = u
        chain.reverse()
        legs, t, nodes = [], 0.0, [src]
        for u, i, fwd in chain:
            tt = tt_cache[(i, fwd)]
            legs.append(Leg(i, fwd, t, tt, self.sun_at(self.edges[i], depart_h + (t + tt / 2) / 3600)))
            t += tt
            nodes.append(self.edges[i]["v"] if fwd else self.edges[i]["u"])
        return RouteResult(legs, nodes, dist[dst], lam)

    def summarise(self, r: RouteResult) -> dict:
        dist = dur = sun_s = shade_m = known_m = gain = loss = steep_m = rough_m = 0.0
        max_up = max_down = 0.0
        stairs = steps_total = 0
        raised = unknown_kerb = 0
        for leg in r.legs:
            e = self.edges[leg.edge]
            d = self.directional(e, leg.fwd)
            dist += e["len"]
            dur += leg.dur
            if leg.sun is not None:
                sun_s += leg.sun * leg.dur
                shade_m += (1 - leg.sun) * e["len"]
                known_m += e["len"]
            if e["steps"]:
                stairs += 1
                steps_total += int(e.get("step_count") or 0)
                continue
            gain += d["gain"]
            loss += d["loss"]
            max_up, max_down = max(max_up, d["up"]), max(max_down, d["down"])
            if max(d["up"], d["down"]) > 0.05:
                steep_m += e["len"]
            if e.get("surface") in ROUGH_SURFACES or e.get("smoothness") in ROUGH_SMOOTHNESS:
                rough_m += e["len"]
        for n in r.nodes:
            k = self.nodes[n].get("kerb")
            raised += k == "raised"
            unknown_kerb += k == "unknown"
        return {
            "distance_m": round(dist, 1),
            "duration_s": round(dur, 1),
            "sun_exposure_s": round(sun_s, 1),
            "shade_pct": round(100 * shade_m / known_m, 1) if known_m else None,
            "shade_unknown_m": round(dist - known_m, 1),
            "elevation_gain_m": round(gain, 1),
            "elevation_loss_m": round(loss, 1),
            "max_uphill_pct": round(max_up * 100, 1),
            "max_downhill_pct": round(max_down * 100, 1),
            "steep_m": round(steep_m, 1),
            "stairs": stairs,
            "steps_total": steps_total,
            "raised_kerbs": raised,
            "unknown_kerbs": unknown_kerb,
            "rough_surface_m": round(rough_m, 1),
        }

    def route(self, origin, destination, depart_h: float, profile: Profile) -> dict:
        p = profile.resolved()
        src, d_src = self.nearest_node(*origin)
        dst, d_dst = self.nearest_node(*destination)
        if src == dst:
            raise NoRoute("Start and destination are at the same place.")

        candidates: list[RouteResult] = []
        seen = set()
        for lam in LAMBDAS:
            r = self._dijkstra(src, dst, p, lam, depart_h)
            if r is None:
                raise NoRoute(self._explain_block(src, dst, p, depart_h), self._blockers(src, dst, p, depart_h))
            sig = tuple((l.edge, l.fwd) for l in r.legs)
            if sig in seen:
                continue
            seen.add(sig)
            r.summary = self.summarise(r)
            candidates.append(r)

        fastest = min(candidates, key=lambda r: r.summary["duration_s"])
        budget = fastest.summary["duration_s"] * (1 + p.max_extra_pct / 100)
        within = [r for r in candidates if r.summary["duration_s"] <= budget + 1e-6]
        rec = min(within, key=lambda r: (r.summary["sun_exposure_s"], r.summary["duration_s"]))
        shadiest = min(candidates, key=lambda r: (r.summary["sun_exposure_s"], r.summary["duration_s"]))

        out, used = [], set()
        for role, r in (("recommended", rec), ("fastest", fastest), ("max_shade", shadiest)):
            if id(r) in used:
                continue
            used.add(id(r))
            route = self._export(r, role, fastest, depart_h)
            route["summary"]["is_fastest"] = r is fastest
            route["summary"]["is_max_shade"] = r is shadiest
            out.append(route)
        return {
            "profile": asdict(p),
            "depart_h": depart_h,
            "budget_s": round(budget, 1),
            "snap_m": [round(d_src, 1), round(d_dst, 1)],
            "routes": out,
            "recommended": "recommended",
        }

    # ------------------------------------------------------- diagnostics
    def _blockers(self, src, dst, p: Profile, depart_h) -> list[str]:
        relax = [("stairs", dict(avoid_stairs=False)), ("slope", dict(max_grade_pct=None)),
                 ("raised_kerb", dict(avoid_raised_kerbs=False)), ("rough_surface", dict(avoid_rough=False)),
                 ("narrow", dict(min_width_m=0.0))]
        found = []
        for name, change in relax:
            q = Profile(**{**asdict(p), **change})
            if self._dijkstra(src, dst, q, 0.0, depart_h) is not None:
                found.append(name)
        return found

    def _explain_block(self, src, dst, p, depart_h) -> str:
        b = self._blockers(src, dst, p, depart_h)
        words = {"stairs": "stairs", "slope": f"slopes steeper than {p.max_grade_pct}%",
                 "raised_kerb": "raised kerbs without curb cuts", "rough_surface": "rough surfaces",
                 "narrow": "paths narrower than your minimum width"}
        if not b:
            return "No connected route between these points in the network."
        return ("No route meets all your accessibility settings. Every connection uses "
                + " or ".join(words[x] for x in b) + ". Try relaxing that setting.")

    # ----------------------------------------------------------- export
    def _export(self, r: RouteResult, role: str, fastest: RouteResult, depart_h: float) -> dict:
        from .instructions import build_steps

        feats, profile_pts = [], []
        cum = 0.0
        z = self.nodes[r.nodes[0]].get("z")
        profile_pts.append([0.0, z, None])
        for leg in r.legs:
            e = self.edges[leg.edge]
            d = self.directional(e, leg.fwd)
            geom = e["geom"] if leg.fwd else e["geom"][::-1]
            feats.append({
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": geom},
                "properties": {
                    "sun": None if leg.sun is None else round(leg.sun, 3),
                    "steps": e["steps"],
                    "steep": max(d["up"], d["down"]) > 0.05 and not e["steps"],
                    "grade_pct": round(100 * d["rise"] / max(e["len"], 0.1), 1),
                    "max_grade_pct": round(100 * max(d["up"], d["down"]), 1),
                    "name": e.get("name"),
                    "surface": e.get("surface"),
                },
            })
            cum += e["len"]
            nz = self.nodes[e["v"] if leg.fwd else e["u"]].get("z")
            if nz is None and z is not None:
                nz = z + d["rise"]
            z = nz
            profile_pts.append([round(cum, 1), None if z is None else round(z, 2),
                                None if leg.sun is None else round(leg.sun, 3)])
        s = r.summary
        f = fastest.summary
        s["extra_time_s"] = round(s["duration_s"] - f["duration_s"], 1)
        s["sun_saved_s"] = round(f["sun_exposure_s"] - s["sun_exposure_s"], 1)
        return {
            "id": role,
            "label": {"recommended": "Recommended", "fastest": "Fastest", "max_shade": "Most shade"}[role],
            "summary": s,
            "geojson": {"type": "FeatureCollection", "features": feats},
            "elevation_profile": profile_pts,
            "steps": build_steps(self, r, depart_h),
        }
