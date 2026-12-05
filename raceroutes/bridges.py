"""Suggest bridge spans along a route from OpenStreetMap.

Terrain data describes the ground (or water) under a bridge, not its deck, so
every bridge needs its elevation replaced. This finds the stretches where the
route runs along a mapped road bridge.
"""
import json
import math
import urllib.parse
import urllib.request

from . import geo

OVERPASS = "https://overpass-api.de/api/interpreter"
UA = "race-route-builder/1.0"


def _fetch_bridge_ways(line):
    step = max(1, len(line) // 250)
    pts = line[::step]
    if pts[-1] != line[-1]:
        pts.append(line[-1])
    poly = ",".join(f"{p[1]:.5f},{p[0]:.5f}" for p in pts)
    q = f'[out:json][timeout:90];way(around:30,{poly})[bridge][highway];out tags geom;'
    req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": q}).encode(),
                                 headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r).get("elements", [])


def _angle_diff(a, b):
    d = abs(a - b) % math.pi
    return min(d, math.pi - d)


def match(line, ways, tol=14.0, max_angle=math.radians(25), min_len=80.0, max_gap=60.0):
    """Pure matching step: which stretches of `line` run along the given bridge ways."""
    dense = geo.densify(line, 10.0)
    cum = geo.cumulative(dense)
    xy, (lon0, lat0, kx, ky) = geo.to_local(dense)
    segs = []  # (ax, ay, bx, by, heading, name)
    for w in ways:
        g = w.get("geometry") or []
        name = (w.get("tags") or {}).get("name") or ""
        for a, b in zip(g, g[1:]):
            ax, ay = (a["lon"] - lon0) * kx, (a["lat"] - lat0) * ky
            bx, by = (b["lon"] - lon0) * kx, (b["lat"] - lat0) * ky
            if ax == bx and ay == by:
                continue
            segs.append((ax, ay, bx, by, math.atan2(by - ay, bx - ax), name))
    if not segs:
        return []
    cell = 60.0
    grid = {}
    for i, s in enumerate(segs):
        x0, x1 = sorted((s[0], s[2]))
        y0, y1 = sorted((s[1], s[3]))
        for gx in range(int((x0 - tol) // cell), int((x1 + tol) // cell) + 1):
            for gy in range(int((y0 - tol) // cell), int((y1 + tol) // cell) + 1):
                grid.setdefault((gx, gy), []).append(i)
    hits = []  # per dense point: bridge name or None
    for i, p in enumerate(xy):
        j = min(i + 1, len(xy) - 1)
        k = max(i - 1, 0)
        head = math.atan2(xy[j][1] - xy[k][1], xy[j][0] - xy[k][0])
        found = None
        for si in grid.get((int(p[0] // cell), int(p[1] // cell)), ()):
            s = segs[si]
            if _angle_diff(head, s[4]) > max_angle:
                continue
            if geo._seg_dist(p, (s[0], s[1]), (s[2], s[3])) <= tol:
                found = s[5] or ""
                break
        hits.append(found)
    spans = []
    i = 0
    while i < len(hits):
        if hits[i] is None:
            i += 1
            continue
        start = i
        end = i
        names = {}
        j = i
        while j < len(hits):
            if hits[j] is not None:
                end = j
                names[hits[j]] = names.get(hits[j], 0) + 1
            elif cum[j] - cum[end] > max_gap:
                break
            j += 1
        if cum[end] - cum[start] >= min_len:
            named = {n: c for n, c in names.items() if n}
            name = max(named, key=named.get) if named else "Bridge"
            spans.append({"name": name, "start": round(cum[start], 0), "end": round(cum[end], 0),
                          "crest_elev": None, "crest_at": None})
        i = j
    return spans


def suggest(line):
    return match(line, _fetch_bridge_ways(line))
