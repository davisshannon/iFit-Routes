"""Replacing a route's line after its path has been edited on the map.

Everything else on a route is measured in metres along the line (stages,
bridges, elevation samples), so a changed line means re-measuring all of it.
Points the edit left alone are matched up between the old and new lines; the
stretches between unchanged neighbours keep their elevation, and only the
changed stretches are looked up again.
"""
import difflib

from . import elevation, geo, profile

MIN_ROUTE_M = 200.0
MAX_POINTS = 20000


def clean_line(raw):
    if not isinstance(raw, list) or not (2 <= len(raw) <= MAX_POINTS):
        raise ValueError(f"The path needs between 2 and {MAX_POINTS:,} points.")
    out = []
    for p in raw:
        ok = (isinstance(p, list) and len(p) >= 2
              and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in p[:2])
              and -180 <= p[0] <= 180 and -90 <= p[1] <= 90)
        if not ok:
            raise ValueError("The path has a point that is not a map position.")
        out.append([round(float(p[0]), 6), round(float(p[1]), 6)])
    out = geo.dedupe(out)
    if len(out) < 2 or geo.cumulative(out)[-1] < MIN_ROUTE_M:
        raise ValueError(f"The path is too short (under {MIN_ROUTE_M:.0f} m).")
    return out


def _blocks(old, new):
    """Runs of points present, in order, in both lines -> [(old index, new index, count)]."""
    a, b = [tuple(p) for p in old], [tuple(p) for p in new]
    lim = min(len(a), len(b))
    pre = 0
    while pre < lim and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < lim - pre and a[-1 - suf] == b[-1 - suf]:
        suf += 1
    out = [(0, 0, pre)] if pre else []
    ma, mb = a[pre:len(a) - suf], b[pre:len(b) - suf]
    if ma and mb:
        sm = difflib.SequenceMatcher(None, ma, mb, autojunk=False)
        out += [(pre + m.a, pre + m.b, m.size) for m in sm.get_matching_blocks() if m.size]
    if suf:
        out.append((len(a) - suf, len(b) - suf, suf))
    return out


def _patch_elev(old_elev, new_line, ncum, kept, fetch):
    """Elevation record for the new line -> (record, samples looked up, lookup failed)."""
    od, oz = old_elev.get("d"), old_elev.get("z")
    source = old_elev.get("source") or "terrain"
    ds = elevation.sample_distances(ncum[-1])
    z = [None] * len(ds)
    k = 0
    if od and oz:
        for n, d in enumerate(ds):
            while k < len(kept) and kept[k][1] < d:
                k += 1
            if k < len(kept) and kept[k][0] <= d:
                z[n] = profile.interp(od, oz, kept[k][2] + d - kept[k][0])
    missing = [n for n, v in enumerate(z) if v is None]
    rec = {"source": source, "dataset": old_elev.get("dataset"),
           "d": [round(d, 1) for d in ds]}
    if not missing:
        rec["z"] = [round(v, 2) for v in z]
        if old_elev.get("patched"):
            rec["patched"] = True
        return rec, 0, False

    # Recorded (or iFIT-derived) heights rarely agree exactly with terrain data,
    # so new terrain values are shifted to meet the kept values on either side.
    tie = source != "terrain" and len(missing) < len(ds)
    need = set(missing)
    if tie:
        for n in missing:
            for m in (n - 1, n + 1):
                if 0 <= m < len(ds):
                    need.add(m)
    idx = sorted(need)
    failed = False
    try:
        vals, dataset = fetch([geo.locate(new_line, ncum, ds[n]) for n in idx])
        terr = dict(zip(idx, vals))
        if len(missing) == len(ds):
            rec["source"], rec["dataset"] = "terrain", dataset
    except RuntimeError:
        terr, failed = None, True

    runs, start = [], missing[0]
    for prev, cur in zip(missing, missing[1:] + [None]):
        if cur != prev + 1:
            runs.append((start, prev))
            start = cur
    for a, b in runs:
        left = a - 1 if a > 0 else None
        right = b + 1 if b + 1 < len(ds) else None
        span = b - a + 2
        if terr is None:           # no service: bridge the gap with a straight ramp
            el = z[left] if left is not None else (z[right] if right is not None else 0.0)
            er = z[right] if right is not None else el
            for n in range(a, b + 1):
                z[n] = el + (er - el) * (n - a + 1) / span
            continue
        ol = z[left] - terr[left] if tie and left is not None else None
        orr = z[right] - terr[right] if tie and right is not None else None
        ol = ol if ol is not None else (orr or 0.0)
        orr = orr if orr is not None else ol
        for n in range(a, b + 1):
            z[n] = terr[n] + ol + (orr - ol) * (n - a + 1) / span
    rec["z"] = [round(v, 2) for v in z]
    if source != "terrain" and rec["source"] != "terrain":
        rec["patched"] = True
    return rec, len(missing), failed


def apply(route, new_line, min_stage=200.0, fetch=None):
    """Work out the route's new fields for `new_line` -> (fields to update, notes).

    Nothing is saved here and `route` is not modified.
    """
    fetch = fetch or elevation.terrain
    old_line = route["line"]
    ocum, ncum = geo.cumulative(old_line), geo.cumulative(new_line)
    ototal, ntotal = ocum[-1], ncum[-1]
    blocks = _blocks(old_line, new_line)

    anchors = [(0.0, 0.0)]
    kept = []      # (new from, new to, old from): stretches whose points did not change
    for i, j, n in blocks:
        anchors += [(ocum[i], ncum[j]), (ocum[i + n - 1], ncum[j + n - 1])]
        if n > 1:
            kept.append((ncum[j], ncum[j + n - 1], ocum[i]))
    anchors.append((ototal, ntotal))
    ax, ay = [a[0] for a in anchors], [a[1] for a in anchors]

    def move(d):
        return max(0.0, min(ntotal, profile.interp(ax, ay, d)))

    notes = {"dropped_stages": [], "dropped_bridges": []}
    segs = []
    for s in route.get("segments") or []:
        a, b = move(s["start"]), move(min(s["end"], ototal))
        if b - a < min_stage:
            notes["dropped_stages"].append(s["name"])
            continue
        segs.append(dict(s, start=round(a, 1), end=round(b, 1)))
    brs = []
    for br in route.get("bridges") or []:
        a, b = move(br["start"]), move(br["end"])
        if b - a < 20:
            notes["dropped_bridges"].append(br["name"])
            continue
        at = br.get("crest_at")
        at = move(at) if at is not None else None
        if at is not None and not (a < at < b):
            at = None
        brs.append(dict(br, start=round(a, 1), end=round(b, 1),
                        crest_at=None if at is None else round(at, 1)))

    elev, looked_up, failed = _patch_elev(route.get("elev") or {}, new_line, ncum, kept, fetch)
    notes.update(looked_up=looked_up, lookup_failed=failed)
    fields = {"line": new_line, "total": round(ntotal, 1), "segments": segs, "bridges": brs,
              "elev": elev,
              # the file's own elevation only fits the line it was recorded on
              "file_elev": elev if elev["source"] == "file" else None}
    return fields, notes
