"""Terrain elevation lookups (Open Topo Data public API) and sampling along a route."""
import json
import time
import urllib.request

from . import geo

SAMPLE_STEP = 50.0   # metres between elevation samples
API = "https://api.opentopodata.org/v1/"
UA = "race-route-builder/1.0"


def sample_distances(total):
    ds = [0.0]
    while ds[-1] + SAMPLE_STEP < total:
        ds.append(ds[-1] + SAMPLE_STEP)
    if total - ds[-1] > 1:
        ds.append(total)
    return ds


def _dataset(points):
    """10 m US data where it exists, otherwise global 30 m."""
    in_us = all(24.0 <= p[1] <= 50.0 and -125.5 <= p[0] <= -66.0 for p in points)
    return "ned10m" if in_us else "srtm30m"


def _query(dataset, points):
    loc = "|".join(f"{p[1]:.6f},{p[0]:.6f}" for p in points)
    req = urllib.request.Request(API + dataset + "?locations=" + loc, headers={"User-Agent": UA})
    last = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return [x.get("elevation") for x in json.load(r)["results"]]
        except Exception as e:  # rate limit or hiccup: back off and retry
            last = e
            time.sleep(2 + 2 * attempt)
    raise RuntimeError(f"Elevation service did not respond ({last})")


def terrain(points, progress=None):
    """Ground elevation (m) for a list of [lon, lat]; returns (values, dataset)."""
    dataset = _dataset(points)
    out = []
    for s in range(0, len(points), 100):
        chunk = points[s:s + 100]
        vals = _query(dataset, chunk)
        if dataset != "srtm30m" and any(v is None for v in vals):
            time.sleep(1.1)
            alt = _query("srtm30m", chunk)
            vals = [v if v is not None else a for v, a in zip(vals, alt)]
        out += vals
        if progress:
            progress(len(out), len(points))
        time.sleep(1.1)   # the public API allows one request per second
    return _fill(out), dataset


def _fill(vals):
    """Replace missing values with the nearest known neighbour."""
    known = [i for i, v in enumerate(vals) if v is not None]
    if not known:
        return [0.0] * len(vals)
    out = list(vals)
    for i, v in enumerate(out):
        if v is None:
            j = min(known, key=lambda k: abs(k - i))
            out[i] = vals[j]
    return [float(v) for v in out]


def for_line(line, progress=None):
    """Sample terrain along a line. Returns the route's `elev` record."""
    cum = geo.cumulative(line)
    ds = sample_distances(cum[-1])
    pts = [geo.locate(line, cum, d) for d in ds]
    z, dataset = terrain(pts, progress)
    return {"source": "terrain", "dataset": dataset, "d": [round(d, 1) for d in ds],
            "z": [round(v, 2) for v in z]}


def from_file(orig_line, orig_ele, total):
    """Resample elevations recorded in the source file onto the 50 m sample grid."""
    cum = geo.cumulative(orig_line)
    scale = cum[-1] / total if total else 1.0
    known = [(c, e) for c, e in zip(cum, orig_ele) if e is not None]
    xs, ys = [k[0] for k in known], [k[1] for k in known]
    ds = sample_distances(total)
    z = []
    j = 0
    for d in ds:
        x = d * scale
        while j < len(xs) - 2 and xs[j + 1] < x:
            j += 1
        if x <= xs[0]:
            z.append(ys[0])
        elif x >= xs[-1]:
            z.append(ys[-1])
        else:
            span = xs[j + 1] - xs[j]
            f = (x - xs[j]) / span if span else 0.0
            z.append(ys[j] + (ys[j + 1] - ys[j]) * f)
    return {"source": "file", "dataset": None, "d": [round(d, 1) for d in ds],
            "z": [round(v, 2) for v in z]}
