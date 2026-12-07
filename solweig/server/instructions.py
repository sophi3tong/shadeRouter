"""Turn-by-turn instructions with accessibility and shade notes.

Every step carries a location and the heading after the manoeuvre, so the
web client can fly the 3D camera there and fetch a Street View photo that
faces the way the traveller should go.
"""
from __future__ import annotations

import math

CARDINALS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]


def _xy(lon, lat, lat0):
    return lon * 111_320 * math.cos(math.radians(lat0)), lat * 110_540


def bearing(a, b) -> float:
    lat0 = (a[1] + b[1]) / 2
    ax, ay = _xy(*a, lat0)
    bx, by = _xy(*b, lat0)
    return (math.degrees(math.atan2(bx - ax, by - ay)) + 360) % 360


def _point_along(coords, metres, from_end=False):
    pts = coords[::-1] if from_end else coords
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        lat0 = a[1]
        ax, ay = _xy(*a, lat0)
        bx, by = _xy(*b, lat0)
        seg = math.hypot(bx - ax, by - ay)
        if acc + seg >= metres:
            return b
        acc += seg
    return pts[-1]


def start_bearing(coords):
    return bearing(coords[0], _point_along(coords, 12))


def end_bearing(coords):
    return bearing(_point_along(coords, 12, from_end=True), coords[-1])


def turn_modifier(delta: float) -> str | None:
    d = abs(delta)
    side = "right" if delta > 0 else "left"
    if d < 25:
        return None
    if d < 50:
        return f"slight {side}"
    if d < 135:
        return side
    if d < 165:
        return f"sharp {side}"
    return "u-turn"


def leg_label(e: dict) -> tuple[str, str]:
    """(kind, human label) for a network edge."""
    if e["steps"]:
        return "steps", "the stairs"
    if e.get("footway") == "crossing" or e.get("hw") == "crossing":
        return "crossing", "the crosswalk"
    if e.get("name"):
        return "street", e["name"]
    hw = e.get("hw")
    if e.get("footway") == "sidewalk":
        return "path", "the sidewalk"
    return "path", {"footway": "the footpath", "path": "the path", "pedestrian": "the pedestrian street",
                    "cycleway": "the shared path", "service": "the lane", "corridor": "the corridor",
                    "elevator": "the elevator"}.get(hw, "the path")


def _fmt_m(m):
    return f"{int(round(m / 10) * 10)} m" if m >= 20 else f"{int(round(m))} m"


def build_steps(router, r, depart_h) -> list[dict]:
    groups: list[dict] = []
    for leg in r.legs:
        e = router.edges[leg.edge]
        geom = e["geom"] if leg.fwd else e["geom"][::-1]
        kind, label = leg_label(e)
        d = router.directional(e, leg.fwd)
        b_in, b_out = start_bearing(geom), end_bearing(geom)
        g = groups[-1] if groups else None
        turn = 0.0
        if g:
            turn = ((b_in - g["b_out"] + 540) % 360) - 180
        new = (
            g is None or kind != g["kind"] or label != g["label"]
            or turn_modifier(turn) is not None or kind in ("steps", "crossing")
        )
        if new:
            groups.append(dict(kind=kind, label=label, legs=[], turn=turn if g else None,
                               loc=geom[0], b_in=b_in, b_out=b_out, len=0.0, dur=0.0,
                               shade_m=0.0, known_m=0.0, up=0.0, down=0.0, steep_m=0.0, gain=0.0,
                               loss=0.0, notes=[], end_node=None))
            g = groups[-1]
        g["legs"].append(leg)
        g["b_out"] = b_out
        g["len"] += e["len"]
        g["dur"] += leg.dur
        if leg.sun is not None:
            g["shade_m"] += (1 - leg.sun) * e["len"]
            g["known_m"] += e["len"]
        if not e["steps"]:
            g["up"] = max(g["up"], d["up"])
            g["down"] = max(g["down"], d["down"])
            if max(d["up"], d["down"]) > 0.05:
                g["steep_m"] += e["len"]
        g["gain"] += d["gain"]
        g["loss"] += d["loss"]
        g["end_node"] = e["v"] if leg.fwd else e["u"]
        g.setdefault("edges", []).append(e)

    steps = []
    for i, g in enumerate(groups):
        e0 = g["edges"][0]
        if i == 0:
            typ, mod = "depart", None
            heading = CARDINALS[int(((g["b_in"] + 22.5) % 360) // 45)]
            text = f"Head {heading} on {g['label']}"
        elif g["kind"] == "steps":
            typ, mod = "stairs", turn_modifier(g["turn"])
            net = g["gain"] - g["loss"]
            tag = str(e0.get("incline_tag") or "")
            if tag in ("up", "down"):  # OSM incline=up/down is relative to the way direction
                fwd0 = g["legs"][0].fwd
                updown = " up" if (tag == "up") == fwd0 else " down"
            else:
                updown = " up" if net > 0.5 else " down" if net < -0.5 else ""
            n = int(sum(x.get("step_count") or 0 for x in g["edges"]))
            text = f"Take the stairs{updown}" + (f" ({n} steps)" if n else "")
        elif g["kind"] == "crossing":
            typ, mod = "crossing", turn_modifier(g["turn"])
            text = "Cross the street at the crosswalk"
        else:
            mod = turn_modifier(g["turn"])
            if mod is None:
                typ, text = "continue", f"Continue onto {g['label']}"
            elif mod == "u-turn":
                typ, text = "turn", f"Make a U-turn onto {g['label']}"
            else:
                typ, text = "turn", f"Turn {mod} onto {g['label']}"

        notes = []
        if g["kind"] == "steps" and e0.get("handrail") in ("yes", "left", "right", "both"):
            notes.append({"kind": "access", "text": "Handrail available"})
        if g["up"] > 0.05 or g["down"] > 0.05:
            if g["up"] >= g["down"]:
                notes.append({"kind": "slope", "text": f"Uphill, up to {g['up'] * 100:.0f}% grade ({_fmt_m(g['steep_m'])} steep)"})
            else:
                notes.append({"kind": "slope", "text": f"Downhill, up to {g['down'] * 100:.0f}% grade ({_fmt_m(g['steep_m'])} steep)"})
        surfaces = {x.get("surface") for x in g["edges"]} - {None}
        from .router import ROUGH_SURFACES
        rough = surfaces & ROUGH_SURFACES
        if rough:
            notes.append({"kind": "surface", "text": "Uneven surface: " + ", ".join(sorted(s.replace("_", " ") for s in rough))})
        if any(x.get("covered") for x in g["edges"]):
            notes.append({"kind": "shade", "text": "Covered walkway"})
        if g["known_m"]:
            pct = 100 * g["shade_m"] / g["known_m"]
            word = "Mostly shaded" if pct >= 66 else "Partly shaded" if pct >= 33 else "Mostly in the sun"
            notes.append({"kind": "shade", "text": f"{word} ({pct:.0f}% shade)", "shade_pct": round(pct)})
        kerb = router.nodes[g["end_node"]].get("kerb")
        if kerb == "raised":
            notes.append({"kind": "kerb", "text": "Raised kerb at the end of this section (no curb cut)"})
        elif kerb in ("lowered", "flush"):
            notes.append({"kind": "kerb", "text": "Curb cut (lowered kerb)"})
        elif kerb == "unknown":
            notes.append({"kind": "kerb", "text": "Kerb here, type not mapped"})

        steps.append({
            "index": i,
            "type": typ,
            "modifier": mod,
            "text": text,
            "distance_m": round(g["len"], 1),
            "duration_s": round(g["dur"], 1),
            "location": g["loc"],
            "bearing_after": round(g["b_in"], 1),
            "notes": notes,
            "speech": f"{text}, then continue for {_fmt_m(g['len'])}. "
                      + " ".join(n["text"] + "." for n in notes),
        })

    last = r.legs[-1]
    le = router.edges[last.edge]
    end = le["geom"][-1] if last.fwd else le["geom"][0]
    steps.append({"index": len(steps), "type": "arrive", "modifier": None, "text": "Arrive at your destination",
                  "distance_m": 0, "duration_s": 0, "location": end,
                  "bearing_after": round(end_bearing(le["geom"] if last.fwd else le["geom"][::-1]), 1),
                  "notes": [], "speech": "You have arrived at your destination."})
    return steps
