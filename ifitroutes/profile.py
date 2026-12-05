"""Elevation profile -> treadmill incline controls."""
import statistics

GRID = 25.0  # metres between points of the smoothed profile

DEFAULT_SETTINGS = {
    "speed_kph": 3.0,      # belt speed the workout starts at
    "min_incline": -3.0,   # NordicTrack Commercial 2450 range
    "max_incline": 12.0,
    "block_m": 100.0,      # incline is held for at least this long
}


# The user's treadmill (set once in the app's setup). Routes start from these
# and may override any of the DEFAULT_SETTINGS keys for themselves.
TREADMILL = dict(DEFAULT_SETTINGS, max_speed_kph=22.0)


def clean_treadmill(raw):
    """Validated copy of a treadmill description; unknown or bad values fall back."""
    t = dict(DEFAULT_SETTINGS, max_speed_kph=22.0)
    for k, v in (raw or {}).items():
        if k in t and isinstance(v, (int, float)) and not isinstance(v, bool):
            t[k] = float(v)
    t["max_speed_kph"] = max(3.0, min(40.0, t["max_speed_kph"]))
    t["speed_kph"] = max(1.0, min(t["max_speed_kph"], t["speed_kph"]))
    t["min_incline"] = max(-15.0, min(0.0, t["min_incline"]))
    t["max_incline"] = max(0.0, min(40.0, t["max_incline"]))
    t["block_m"] = max(25.0, min(1000.0, t["block_m"]))
    return t


def set_treadmill(raw):
    TREADMILL.clear()
    TREADMILL.update(clean_treadmill(raw))


def settings_of(route):
    s = {k: TREADMILL[k] for k in DEFAULT_SETTINGS}
    for k, v in (route.get("settings") or {}).items():
        if k in s and isinstance(v, (int, float)):
            s[k] = float(v)
    s["speed_kph"] = max(1.0, min(TREADMILL["max_speed_kph"], s["speed_kph"]))
    s["min_incline"] = max(TREADMILL["min_incline"], min(0.0, s["min_incline"]))
    s["max_incline"] = max(0.0, min(TREADMILL["max_incline"], s["max_incline"]))
    s["block_m"] = max(25.0, min(1000.0, s["block_m"]))
    return s


def interp(xs, ys, x):
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        m = (lo + hi) // 2
        if xs[m] <= x:
            lo = m
        else:
            hi = m
    span = xs[hi] - xs[lo]
    f = (x - xs[lo]) / span if span else 0.0
    return ys[lo] + (ys[hi] - ys[lo]) * f


def _deck(bridges, sd, ground, x):
    """Deck elevation at x if it lies on a bridge, else None.

    A bridge runs straight between the ground at its two ends, unless a crest
    elevation is given, in which case it ramps up to the crest and back down.
    """
    for b in bridges:
        a, e = b["start"], b["end"]
        if a <= x <= e and e > a:
            ea, eb = interp(sd, ground, a), interp(sd, ground, e)
            h = b.get("crest_elev")
            if h is None:
                return ea + (eb - ea) * (x - a) / (e - a)
            c = b.get("crest_at")
            if c is None or not (a < c < e):
                c = (a + e) / 2
            if x <= c:
                return ea + (h - ea) * (x - a) / (c - a)
            return h + (eb - h) * (x - c) / (e - c)
    return None


def smooth(route, total):
    """Smoothed elevation every GRID metres along the whole route -> (xs, ys)."""
    elev = route.get("elev") or {}
    sd, z = elev.get("d") or [0.0, total], elev.get("z") or [0.0, 0.0]
    # median filter removes single-sample artefacts (road cuts, underpasses)
    ground = [statistics.median(z[max(0, k - 2):k + 3]) for k in range(len(z))]
    bridges = route.get("bridges") or []
    n = int(total // GRID) + 1
    xs = [k * GRID for k in range(n)]
    if total - xs[-1] > 0.5:
        xs.append(total)
    ys = []
    for x in xs:
        v = _deck(bridges, sd, ground, x)
        ys.append(v if v is not None else interp(sd, ground, x))
    w = 4  # +-100 m moving average; also rounds off bridge crests
    out = []
    for k in range(len(ys)):
        win = ys[max(0, k - w):k + w + 1]
        out.append(sum(win) / len(win))
    return xs, out


def blocks(xs, ys, d0, d1, s):
    """Incline per block between d0 and d1 -> list of (offset from d0, grade %)."""
    out = []
    x = d0
    while x < d1 - 1:
        x2 = min(x + s["block_m"], d1)
        g = (interp(xs, ys, x2) - interp(xs, ys, x)) / (x2 - x) * 100
        g = max(s["min_incline"], min(s["max_incline"], round(g * 2) / 2))
        out.append((round(x - d0, 3), g + 0.0))
        x = x2
    return out


def controls(xs, ys, d0, d1, s):
    """iFIT control list for the stretch d0..d1."""
    bl = blocks(xs, ys, d0, d1, s)
    first = bl[0][1] if bl else 0.0
    out = [{"type": "incline", "at": 0, "value": first},
           {"type": "mps", "at": 0, "value": round(s["speed_kph"] / 3.6, 5)}]
    last = first
    for at, g in bl[1:]:
        if g != last:
            out.append({"type": "incline", "at": at, "value": g})
            last = g
    return out


def stats(xs, ys, d0, d1, s):
    gain = loss = 0.0
    step = GRID
    x = d0
    prev = interp(xs, ys, d0)
    lo = hi = prev
    while x < d1:
        x = min(x + step, d1)
        e = interp(xs, ys, x)
        if e > prev:
            gain += e - prev
        else:
            loss += prev - e
        lo, hi = min(lo, e), max(hi, e)
        prev = e
    bl = blocks(xs, ys, d0, d1, s)
    gs = [g for _, g in bl] or [0.0]
    return {"length": round(d1 - d0, 1), "gain": round(gain, 1), "loss": round(loss, 1),
            "min_elev": round(lo, 1), "max_elev": round(hi, 1),
            "min_grade": min(gs), "max_grade": max(gs),
            "est_seconds": round((d1 - d0) / (s["speed_kph"] / 3.6))}
