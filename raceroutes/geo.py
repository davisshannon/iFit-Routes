"""Small geodesy helpers. Points are [lon, lat] (GeoJSON order) throughout."""
import math

R = 6371008.8


def hav(a, b):
    """Great-circle distance in metres between two [lon, lat] points."""
    p1, p2 = math.radians(a[1]), math.radians(b[1])
    dl = math.radians(b[0] - a[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(min(1.0, h)))


def cumulative(line):
    cum = [0.0]
    for a, b in zip(line, line[1:]):
        cum.append(cum[-1] + hav(a, b))
    return cum


def dedupe(line):
    out = [line[0]]
    for p in line[1:]:
        if p[0] != out[-1][0] or p[1] != out[-1][1]:
            out.append(p)
    return out


def _bisect(cum, d):
    lo, hi = 0, len(cum) - 1
    while hi - lo > 1:
        m = (lo + hi) // 2
        if cum[m] <= d:
            lo = m
        else:
            hi = m
    return lo


def locate(line, cum, d):
    """Point at distance d (metres) along the line."""
    if d <= 0:
        return list(line[0][:2])
    if d >= cum[-1]:
        return list(line[-1][:2])
    i = _bisect(cum, d)
    span = cum[i + 1] - cum[i]
    f = (d - cum[i]) / span if span else 0.0
    a, b = line[i], line[i + 1]
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f]


def slice_line(line, cum, d0, d1):
    """Sub-line between two distances, with interpolated end points."""
    d0, d1 = max(0.0, d0), min(cum[-1], d1)
    out = [locate(line, cum, d0)]
    for p, c in zip(line, cum):
        if d0 < c < d1:
            out.append([p[0], p[1]])
    out.append(locate(line, cum, d1))
    return dedupe(out)


def densify(line, step=10.0):
    """Insert points so no gap is much longer than `step` metres."""
    out = [[line[0][0], line[0][1]]]
    for a, b in zip(line, line[1:]):
        n = max(1, round(hav(a, b) / step))
        for k in range(1, n + 1):
            f = k / n
            out.append([a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f])
    return out


def to_local(line):
    """Project to planar metres around the line's first point (fine at race scale)."""
    lon0, lat0 = line[0][0], line[0][1]
    kx = math.cos(math.radians(lat0)) * R * math.pi / 180
    ky = R * math.pi / 180
    return [((p[0] - lon0) * kx, (p[1] - lat0) * ky) for p in line], (lon0, lat0, kx, ky)


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def simplify(line, tol=2.0):
    """Ramer-Douglas-Peucker in planar metres. Keeps shape within `tol` metres."""
    if len(line) < 3:
        return [list(p[:2]) for p in line]
    xy, _ = to_local(line)
    keep = [False] * len(line)
    keep[0] = keep[-1] = True
    stack = [(0, len(line) - 1)]
    while stack:
        i, j = stack.pop()
        best, bi = 0.0, -1
        for k in range(i + 1, j):
            d = _seg_dist(xy[k], xy[i], xy[j])
            if d > best:
                best, bi = d, k
        if bi >= 0 and best > tol:
            keep[bi] = True
            stack.append((i, bi))
            stack.append((bi, j))
    return [[line[k][0], line[k][1]] for k in range(len(line)) if keep[k]]
