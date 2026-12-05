"""Local web app: import race routes, shape them into stages, queue them for iFIT.

The server never sees an iFIT login. Uploads are carried out by a small script
(static/bridge.js) that the user runs inside their own logged-in iFIT browser
tab; that script collects queued workouts from here and posts them to iFIT.
"""
import json
import mimetypes
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import bridges, edit, elevation, geo, parse, profile, store

STATIC = os.path.join(store.ROOT, "static")
IFIT_ORIGIN = "https://app.ifit.com"
MAX_BODY = 32 * 1024 * 1024
MIN_SEGMENT_M = 200.0

LOCK = threading.RLock()
PENDING = {}                      # import token -> parsed candidates
JOBS = []                         # upload jobs for the browser bridge
BRIDGE = {"last_seen": 0.0, "user": None, "sync": False}
_IMAGE = re.compile(r'^https://[^\s"<>]{4,600}$')


def _clean_image(v):
    """Optional thumbnail link: must be a public https address, or it is dropped."""
    v = str(v or "").strip()
    if not v:
        return None
    if not _IMAGE.match(v):
        raise ApiError("A thumbnail link must start with https://")
    return v
IFIT = store.load_misc("ifit_workouts.json", {"synced_at": 0, "workouts": []})

# App-wide setup: the user's treadmill and preferred units.
APP = {"units": "auto", "ifit_units": None, "setup_done": False, "treadmill": {}}
APP.update({k: v for k, v in store.load_misc("settings.json", {}).items() if k in APP})
profile.set_treadmill(APP["treadmill"])
_IFIT_UNITS = {"metric": "metric", "imperial": "imperial", "english": "imperial",
               "standard": "imperial", "us": "imperial"}


def app_settings():
    with LOCK:
        units = APP["units"] if APP["units"] in ("metric", "imperial") else None
        return {"units": APP["units"], "ifit_units": APP["ifit_units"],
                "effective_units": units or APP["ifit_units"] or "metric",
                "setup_done": bool(APP["setup_done"]), "treadmill": dict(profile.TREADMILL),
                "extension_dir": os.path.join(store.ROOT, "extension")}


def update_app_settings(d):
    with LOCK:
        if d.get("units") in ("auto", "metric", "imperial"):
            APP["units"] = d["units"]
        if isinstance(d.get("treadmill"), dict):
            t = profile.clean_treadmill(d["treadmill"])
            if t["max_incline"] - t["min_incline"] < 1:
                raise ApiError("The highest incline must be above the lowest.")
            APP["treadmill"] = t
            profile.set_treadmill(t)
        if "setup_done" in d:
            APP["setup_done"] = bool(d["setup_done"])
        store.save_misc("settings.json", APP)
    return app_settings()


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- routes ----

def _summary(r):
    return {"id": r["id"], "name": r["name"], "total": r["total"], "created": r.get("created", 0),
            "segments": len(r.get("segments") or []), "source": r.get("source", "")}


def _on_ifit_ids():
    return {w["id"] for w in IFIT["workouts"]}


LIST_LAG_S = 2 * 3600   # iFIT's list can take a while to show a new workout


def _present(u, ids):
    """True: listed on iFIT. False: gone. None: cannot tell yet (new, not listed so far)."""
    if IFIT["synced_at"] <= 0:
        return None
    if u["ifit_id"] in ids:
        return True
    if not u.get("seen") and time.time() - u.get("at", 0) < LIST_LAG_S:
        return None
    return False


def _annotate(uploads):
    ids = _on_ifit_ids()
    return [dict(u, present=_present(u, ids)) for u in uploads or []]


def _mark_seen():
    """Remember which uploads iFIT's list has shown, so a later absence means deleted."""
    ids = _on_ifit_ids()
    for r in store.all_routes():
        changed = False
        for owner in [r] + list(r.get("segments") or []):
            for u in owner.get("uploads") or []:
                if u["ifit_id"] in ids and not u.get("seen"):
                    u["seen"] = changed = True
        if changed:
            store.save(r)


def _title(route, seg=None):
    t = route["name"] if seg is None else f'{route["name"]} – {seg["name"]}'
    return t[:90]


def detail(route):
    line = route["line"]
    cum = geo.cumulative(line)
    total = cum[-1]
    s = profile.settings_of(route)
    xs, ys = profile.smooth(route, total)
    segs = []
    for seg in route.get("segments") or []:
        d0, d1 = seg["start"], min(seg["end"], total)
        segs.append(dict(seg, stats=profile.stats(xs, ys, d0, d1, s), title=_title(route, seg),
                         uploads=_annotate(seg.get("uploads"))))
    elev = route.get("elev") or {}
    return {
        "id": route["id"], "name": route["name"], "source": route.get("source", ""),
        "created": route.get("created", 0), "total": round(total, 1),
        "line": line, "cum": [round(c, 1) for c in cum],
        "profile": {"step": profile.GRID, "x": [round(x, 1) for x in xs],
                    "elev": [round(y, 1) for y in ys]},
        "grades": profile.blocks(xs, ys, 0, total, s),
        "stats": profile.stats(xs, ys, 0, total, s),
        "bridges": route.get("bridges") or [], "segments": segs, "settings": s,
        "overrides": sorted(k for k in (route.get("settings") or {}) if k in s),
        "elev_source": elev.get("source"), "elev_dataset": elev.get("dataset"),
        "elev_patched": bool(elev.get("patched")),
        "has_file_elevation": bool(route.get("file_elev")) and not elev.get("patched"),
        "uploads": _annotate(route.get("uploads")), "title": _title(route),
        "image": route.get("image"),
    }


def _num(v, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ApiError(f"{name} must be a number")
    return float(v)


def _clean_segments(items, total, old):
    old_by_id = {s["id"]: s for s in old or []}
    out, seen = [], set()
    if not isinstance(items, list) or len(items) > 200:
        raise ApiError("segments must be a list")
    for it in items:
        sid = str(it.get("id") or "")
        if not re.match(r"^[\w-]{1,40}$", sid) or sid in seen:
            sid = secrets.token_hex(5)
        seen.add(sid)
        a = max(0.0, min(total, _num(it.get("start"), "segment start")))
        b = max(0.0, min(total, _num(it.get("end"), "segment end")))
        if b - a < MIN_SEGMENT_M:
            raise ApiError(f'Stage "{it.get("name", "")}" is shorter than {MIN_SEGMENT_M:.0f} m.')
        name = str(it.get("name") or "Stage").strip()[:60] or "Stage"
        out.append({"id": sid, "name": name, "start": round(a, 1), "end": round(b, 1),
                    "image": _clean_image(it.get("image")),
                    "uploads": (old_by_id.get(sid) or {}).get("uploads", [])})
    return out


def _clean_bridges(items, total):
    out = []
    if not isinstance(items, list) or len(items) > 200:
        raise ApiError("bridges must be a list")
    for it in items:
        a = max(0.0, min(total, _num(it.get("start"), "bridge start")))
        b = max(0.0, min(total, _num(it.get("end"), "bridge end")))
        if b - a < 20:
            raise ApiError("A bridge needs its end after its start.")
        crest = it.get("crest_elev")
        crest = None if crest in (None, "") else _num(crest, "bridge crest height")
        at = it.get("crest_at")
        at = None if at in (None, "") else _num(at, "bridge crest position")
        if at is not None and not (a < at < b):
            at = None
        out.append({"name": str(it.get("name") or "Bridge").strip()[:60] or "Bridge",
                    "start": round(a, 1), "end": round(b, 1), "crest_elev": crest, "crest_at": at})
    out.sort(key=lambda x: x["start"])
    return out


def create_route(cand, name, source, use_file_elevation=True):
    line = geo.simplify(geo.dedupe(cand["line"]), 2.0)
    total = geo.cumulative(line)[-1]
    route = {"id": store.new_id(), "name": (name or cand["name"] or "Route").strip()[:80],
             "source": source, "created": int(time.time()), "line":
             [[round(p[0], 6), round(p[1], 6)] for p in line], "total": round(total, 1),
             "bridges": [], "segments": [], "settings": {}, "uploads": []}
    if cand.get("ele"):
        route["file_elev"] = elevation.from_file(cand["line"], cand["ele"], total)
    if cand.get("ele") and use_file_elevation:
        route["elev"] = route["file_elev"]
    else:
        route["elev"] = elevation.for_line(route["line"])
    store.save(route)
    return route


def replace_line(rid, raw):
    """Swap in a path edited on the map, carrying stages, bridges and elevation across."""
    try:
        line = edit.clean_line(raw)
    except ValueError as e:
        raise ApiError(str(e))
    with LOCK:
        route = store.load(rid)
    fields, notes = edit.apply(route, line, MIN_SEGMENT_M)   # may look up terrain: no lock
    with LOCK:
        route = store.load(rid)
        for k, v in fields.items():
            if v is None:
                route.pop(k, None)
            else:
                route[k] = v
        store.save(route)
    out = detail(route)
    said = ["Path saved."]
    if notes["lookup_failed"]:
        said.append("The elevation service did not answer, so the changed part is a straight "
                    "ramp for now; use “Look up terrain elevation again” later.")
    for key, what in (("dropped_stages", "stage"), ("dropped_bridges", "bridge")):
        if notes[key]:
            said.append(f"Removed {what} no longer on the path: {', '.join(notes[key])}.")
    out["note"] = " ".join(said)
    return out


# ------------------------------------------------------------------ jobs ----

def _workout_body(title, description, coords, controls, target):
    """Same shape as a map workout made in iFIT's own route creator."""
    return {
        "categories": [], "controls": controls, "description": description,
        "geo": {"path": {"type": "LineString", "coordinates": coords}},
        "has_geo_data": True, "has_street_view": True, "is_discoverable": False,
        "is_live_workout": False, "is_pulse_optimized": False, "labels": [],
        "library_filters": [{"categories": [{"subcategories": ["User Created"],
                                              "name": "User Created"}],
                             "equipment_type": "Treadmill"}],
        "metadata": {"required_equipment": [], "titles": [], "calorie_multipliers": [],
                     "supersets": [], "sets": [{"reps": 0, "start": 1, "end": 1}],
                     "hr_zone_overrides": [], "elliptical_hr_zone_overrides": []},
        "primary_label": "", "publish_stage": "Unlisted", "required_equipment": [],
        "location_types": [], "short_description": "", "target_type": "meters",
        "target_value": target, "title": title, "type": "run", "workout_filters": ["IsMap"],
        "workout_group_id": None, "video_id": None, "brightcove_video_id": None, "media": [],
    }


def build_workout(route, seg=None):
    line = route["line"]
    cum = geo.cumulative(line)
    total = cum[-1]
    d0, d1 = (0.0, total) if seg is None else (seg["start"], min(seg["end"], total))
    s = profile.settings_of(route)
    xs, ys = profile.smooth(route, total)
    coords = [[round(p[0], 6), round(p[1], 6)]
              for p in geo.densify(geo.slice_line(line, cum, d0, d1), 10.0)]
    title = _title(route, seg)
    desc = (f"{route['name']}, full course." if seg is None
            else f"{seg['name']}. Part of {route['name']}.")
    body = _workout_body(title, desc, coords, profile.controls(xs, ys, d0, d1, s),
                         round(d1 - d0, 3))
    image = (route if seg is None else seg).get("image")
    if image:
        body["image_uri"] = image
    return body


def _job_public(j):
    out = {k: j.get(k) for k in ("id", "kind", "title", "status", "error", "ifit_id",
                                 "route_id", "segment_id", "created")}
    out["replaced"] = bool(j.get("replace_id")) and j.get("ifit_id") == j.get("replace_id")
    return out


def _replace_target(uploads):
    """The newest copy of this route or stage still on iFIT, to be overwritten in place."""
    ids = _on_ifit_ids()
    live = [u for u in uploads or [] if _present(u, ids) is not False]
    if IFIT["synced_at"] <= 0:
        return None
    return max(live, key=lambda u: u.get("at", 0))["ifit_id"] if live else None


def queue_send(route, segment_ids, full):
    made = []
    with LOCK:
        targets = [None] if full else []
        by_id = {s["id"]: s for s in route.get("segments") or []}
        for sid in segment_ids or []:
            if sid not in by_id:
                raise ApiError("That stage no longer exists; reload the page.", 404)
            targets.append(by_id[sid])
        if not targets:
            raise ApiError("Nothing selected to send.")
        for seg in targets:
            sid = seg["id"] if seg else None
            if any(j["status"] in ("queued", "sent") and j["kind"] == "create"
                   and j["route_id"] == route["id"] and j["segment_id"] == sid for j in JOBS):
                continue
            body = build_workout(route, seg)
            job = {"id": secrets.token_hex(8), "kind": "create", "title": body["title"],
                   "replace_id": _replace_target((seg or route).get("uploads")),
                   "body": body, "status": "queued", "error": None, "ifit_id": None,
                   "route_id": route["id"], "segment_id": sid, "created": time.time()}
            JOBS.append(job)
            made.append(_job_public(job))
    return made


def _local_match(ifit_id):
    """Which local route (and stage) a workout on iFIT was sent from, if any."""
    for r in store.all_routes():
        if any(u["ifit_id"] == ifit_id for u in r.get("uploads") or []):
            return {"route_id": r["id"], "segment_id": None}
        for seg in r.get("segments") or []:
            if any(u["ifit_id"] == ifit_id for u in seg.get("uploads") or []):
                return {"route_id": r["id"], "segment_id": seg["id"]}
    return None


def load_from_ifit(ifit_id):
    """Open the local route behind an iFIT workout, or queue fetching it from iFIT."""
    if not re.match(r"^[0-9a-f]{24}$", ifit_id or ""):
        raise ApiError("Not an iFIT workout id.")
    with LOCK:
        local = _local_match(ifit_id)
        if local:
            return local
        known = next((w for w in IFIT["workouts"] if w["id"] == ifit_id), None)
        if not known:
            raise ApiError("That workout is not in the list synced from iFIT.", 404)
        job = next((j for j in JOBS if j["kind"] == "fetch" and j["ifit_id"] == ifit_id
                    and j["status"] in ("queued", "sent")), None)
        if not job:
            job = {"id": secrets.token_hex(8), "kind": "fetch", "title": known["title"],
                   "status": "queued", "error": None, "ifit_id": ifit_id, "route_id": None,
                   "segment_id": None, "created": time.time()}
            JOBS.append(job)
        return {"job": _job_public(job)}


def _elev_from_controls(controls, total):
    """Rebuild a (relative) elevation profile by adding up a workout's incline settings."""
    inc = sorted((float(c["at"]), float(c["value"])) for c in controls
                 if isinstance(c, dict) and c.get("type") == "incline"
                 and isinstance(c.get("at"), (int, float)) and isinstance(c.get("value"), (int, float)))
    ds = elevation.sample_distances(total)
    z, e, k, grade, prev = [], 0.0, 0, 0.0, 0.0
    for d in ds:
        while k < len(inc) and inc[k][0] <= d:
            e += grade / 100 * (inc[k][0] - prev)
            prev, grade = inc[k][0], inc[k][1]
            k += 1
        e += grade / 100 * (d - prev)
        prev = d
        z.append(round(e, 2))
    low = min(z) if z else 0.0
    return {"source": "ifit", "dataset": None, "d": [round(d, 1) for d in ds],
            "z": [round(v - low, 2) for v in z]}


def _route_from_ifit(job, w):
    coords = []
    for p in (w.get("coordinates") or [])[:200000]:
        if (isinstance(p, list) and len(p) >= 2 and all(isinstance(v, (int, float)) for v in p[:2])
                and -180 <= p[0] <= 180 and -90 <= p[1] <= 90):
            coords.append([float(p[0]), float(p[1])])
    if len(coords) < 2:
        raise ApiError("That workout has no map route.")
    line = geo.simplify(geo.dedupe(coords), 1.0)
    total = geo.cumulative(line)[-1]
    if total < MIN_SEGMENT_M:
        raise ApiError("That workout's route is too short to load.")
    settings = {}
    speed = next((c.get("value") for c in w.get("controls") or []
                  if isinstance(c, dict) and c.get("type") == "mps"), None)
    if isinstance(speed, (int, float)) and speed > 0:
        settings["speed_kph"] = round(speed * 3.6, 1)
    route = {"id": store.new_id(), "name": (str(w.get("title") or "") or job["title"] or "iFIT route").strip()[:80],
             "source": "iFIT", "created": int(time.time()),
             "line": [[round(p[0], 6), round(p[1], 6)] for p in line], "total": round(total, 1),
             "bridges": [], "segments": [], "settings": settings,
             "elev": _elev_from_controls(w.get("controls") or [], total),
             "uploads": [{"ifit_id": job["ifit_id"], "at": int(time.time()), "title": job["title"]}]}
    store.save(route)
    return route


def bridge_poll():
    now = time.time()
    with LOCK:
        BRIDGE["last_seen"] = now
        out = []
        for j in JOBS:
            if j["status"] == "sent" and now - j.get("sent_at", now) > 120:
                j.update(status="error", error="No reply from the iFIT tab.")
                j.pop("body", None)
            if j["status"] == "queued":
                j.update(status="sent", sent_at=now)
                out.append({"id": j["id"], "kind": j["kind"], "body": j.get("body"),
                            "ifit_id": j.get("ifit_id"), "title": j["title"],
                            "replace_id": j.get("replace_id")})
        del JOBS[:-60]
        sync, BRIDGE["sync"] = BRIDGE["sync"], False
        return {"jobs": out, "sync": sync}


def bridge_result(data):
    with LOCK:
        job = next((j for j in JOBS if j["id"] == data.get("id")), None)
        if not job or job["status"] != "sent":
            raise ApiError("Unknown job.", 404)
        job.pop("body", None)
        if not data.get("ok"):
            job.update(status="error", error=str(data.get("error") or "iFIT refused it.")[:300])
            return {}
        if job["kind"] == "fetch":
            try:
                route = _route_from_ifit(job, data.get("workout") or {})
            except ApiError as e:
                job.update(status="error", error=str(e))
                return {}
            job.update(status="done", route_id=route["id"])
            return {}
        ifit_id = str(data.get("ifit_id") or "")
        if not re.match(r"^[0-9a-f]{24}$", ifit_id):
            job.update(status="error", error="iFIT did not return a workout id.")
            return {}
        job.update(status="done", ifit_id=ifit_id)
        try:
            route = store.load(job["route_id"])
        except KeyError:
            return {}
        rec = {"ifit_id": ifit_id, "at": int(time.time()), "title": job["title"]}
        owner = route if job["segment_id"] is None else next(
            (s for s in route.get("segments") or [] if s["id"] == job["segment_id"]), None)
        if owner is not None:
            ups = owner.setdefault("uploads", [])
            if any(u["ifit_id"] == ifit_id and u.get("seen") for u in ups):
                rec["seen"] = True
            ups[:] = [u for u in ups if u["ifit_id"] != ifit_id] + [rec]   # overwritten in place
        store.save(route)
        return {}


def bridge_workouts(data):
    items = []
    for w in (data.get("workouts") or [])[:500]:
        wid = str(w.get("id") or "")
        if re.match(r"^[0-9a-f]{24}$", wid):
            items.append({"id": wid, "title": str(w.get("title") or "")[:120],
                          "meters": float(w.get("meters") or 0),
                          "created": float(w.get("created") or 0)})
    with LOCK:
        IFIT["workouts"] = items
        IFIT["synced_at"] = int(time.time())
        BRIDGE["user"] = str(data.get("user") or "")[:60] or None
        units = _IFIT_UNITS.get(str(data.get("units") or "").lower())
        if units and units != APP["ifit_units"]:
            APP["ifit_units"] = units
            store.save_misc("settings.json", APP)
        store.save_misc("ifit_workouts.json", IFIT)
        _mark_seen()
    return {}


def status():
    with LOCK:
        return {"bridge": {"connected": time.time() - BRIDGE["last_seen"] < 9,
                           "user": BRIDGE["user"]},
                "jobs": [_job_public(j) for j in JOBS[-25:]],
                "app": app_settings(),
                "ifit": {"synced_at": IFIT["synced_at"], "workouts": [
                    dict(w, local=_local_match(w["id"])) for w in IFIT["workouts"]]}}


# ------------------------------------------------------------------ http ----

class Handler(BaseHTTPRequestHandler):
    server_version = "RaceRoutes/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # -- plumbing

    def _is_bridge_path(self):
        return self.path.startswith("/api/bridge/") or self.path.startswith("/bridge.js")

    def _headers(self, status, ctype, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self._is_bridge_path() and self.headers.get("Origin") == IFIT_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", IFIT_ORIGIN)
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Vary", "Origin")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, obj, status=200):
        data = json.dumps(obj, separators=(",", ":")).encode()
        self._headers(status, "application/json", len(data))
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ApiError("Upload too large.", 413)
        return self.rfile.read(n) if n else b""

    def _json_body(self):
        raw = self._body()
        try:
            obj = json.loads(raw or b"{}")
        except ValueError:
            raise ApiError("Malformed request.")
        if not isinstance(obj, dict):
            raise ApiError("Malformed request.")
        return obj

    def _host_ok(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _origin_ok(self):
        """Only this app's own pages, or the iFIT tab on bridge paths, may change things."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if origin == IFIT_ORIGIN:
            return self._is_bridge_path()
        return re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$", origin) is not None

    def _static(self, rel):
        full = os.path.normpath(os.path.join(STATIC, rel))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            raise ApiError("Not found.", 404)
        with open(full, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._headers(200, ctype, len(data))
        self.wfile.write(data)

    def _dispatch(self, method):
        try:
            if not self._host_ok():
                raise ApiError("Forbidden.", 403)
            if method != "GET" and not self._origin_ok():
                raise ApiError("Forbidden.", 403)
            if self.path.startswith("/api/bridge/") and self.headers.get("Origin") != IFIT_ORIGIN:
                raise ApiError("Forbidden.", 403)
            self._route(method, self.path.split("?", 1)[0])
        except ApiError as e:
            self._json({"error": str(e)}, e.status)
        except parse.ImportError_ as e:
            self._json({"error": str(e)}, 400)
        except KeyError:
            self._json({"error": "Route not found."}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # keep the server alive, tell the page what broke
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        self._headers(204, "text/plain", 0)

    # -- routing

    def _route(self, method, path):
        if method == "GET":
            if path == "/":
                return self._static("index.html")
            if path == "/bridge.js":
                return self._static("bridge.js")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/routes":
                return self._json({"routes": [_summary(r) for r in store.all_routes()]})
            if path == "/api/status":
                return self._json(status())
            if path == "/api/settings":
                return self._json(app_settings())
            if path == "/api/bridge/poll":
                return self._json(bridge_poll())
            m = re.match(r"^/api/routes/([0-9a-f]+)$", path)
            if m:
                return self._json(detail(store.load(m.group(1))))
            raise ApiError("Not found.", 404)

        if method == "POST":
            if path == "/api/import/url":
                cands, source = parse.from_url(str(self._json_body().get("url") or ""))
                return self._json(self._pending(cands, source))
            if path == "/api/import/file":
                name = urllib.parse.unquote(self.headers.get("X-Filename") or "file")[:120]
                return self._json(self._pending(parse.parse_bytes(self._body(), name), name))
            if path == "/api/routes":
                d = self._json_body()
                with LOCK:
                    pend = PENDING.get(str(d.get("token")))
                if not pend:
                    raise ApiError("That import expired; import the route again.")
                idx = d.get("index")
                if not isinstance(idx, int) or not (0 <= idx < len(pend["cands"])):
                    raise ApiError("Pick one of the listed lines.")
                route = create_route(pend["cands"][idx], str(d.get("name") or ""),
                                     pend["source"], d.get("use_file_elevation", True) is not False)
                return self._json(detail(route))
            if path == "/api/ifit/sync":
                with LOCK:
                    BRIDGE["sync"] = True
                return self._json({})
            if path == "/api/ifit/load":
                return self._json(load_from_ifit(str(self._json_body().get("ifit_id") or "")))
            if path == "/api/bridge/result":
                return self._json(bridge_result(self._json_body()))
            if path == "/api/bridge/workouts":
                return self._json(bridge_workouts(self._json_body()))
            m = re.match(r"^/api/routes/([0-9a-f]+)/(send|elevation|bridges/suggest|line)$", path)
            if m:
                d = self._json_body()
                if m.group(2) == "line":
                    return self._json(replace_line(m.group(1), d.get("line")))
                with LOCK:
                    route = store.load(m.group(1))
                if m.group(2) == "send":
                    return self._json({"jobs": queue_send(route, d.get("segment_ids"),
                                                          bool(d.get("full")))})
                if m.group(2) == "bridges/suggest":
                    return self._json({"bridges": bridges.suggest(route["line"])})
                if d.get("source") == "file":
                    if not route.get("file_elev"):
                        raise ApiError("The source file had no elevation data.")
                    new = route["file_elev"]
                else:
                    new = elevation.for_line(route["line"])
                with LOCK:
                    route = store.load(m.group(1))
                    route["elev"] = new
                    store.save(route)
                return self._json(detail(route))
            raise ApiError("Not found.", 404)

        if method == "PUT" and path == "/api/settings":
            return self._json(update_app_settings(self._json_body()))
        m = re.match(r"^/api/routes/([0-9a-f]+)$", path)
        if not m:
            raise ApiError("Not found.", 404)
        if method == "DELETE":
            with LOCK:
                store.delete(m.group(1))
            return self._json({})
        if method == "PUT":
            d = self._json_body()
            with LOCK:
                route = store.load(m.group(1))
                total = geo.cumulative(route["line"])[-1]
                if "name" in d:
                    route["name"] = str(d["name"]).strip()[:80] or route["name"]
                if "image" in d:
                    route["image"] = _clean_image(d["image"])
                if "segments" in d:
                    route["segments"] = _clean_segments(d["segments"], total, route.get("segments"))
                if "bridges" in d:
                    route["bridges"] = _clean_bridges(d["bridges"], total)
                if "settings" in d and isinstance(d["settings"], dict):
                    route["settings"] = {k: v for k, v in d["settings"].items()
                                         if k in profile.DEFAULT_SETTINGS
                                         and isinstance(v, (int, float)) and not isinstance(v, bool)
                                         and float(v) != profile.TREADMILL[k]}
                store.save(route)
            return self._json(detail(route))
        raise ApiError("Not found.", 404)

    def _pending(self, cands, source):
        token = secrets.token_hex(8)
        with LOCK:
            for k in [k for k, v in PENDING.items() if time.time() - v["ts"] > 3600]:
                del PENDING[k]
            PENDING[token] = {"cands": cands, "source": source, "ts": time.time()}
        return {"token": token, "source": source, "candidates": [
            {"index": i, "name": c["name"], "length": round(c["length"], 1),
             "points": c["points"], "has_elevation": bool(c.get("ele"))}
            for i, c in enumerate(cands)]}


def serve(port=8765, open_browser=False):
    url = f"http://127.0.0.1:{port}/"
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        print(f"Port {port} is already in use. i-FIT Routes may already be running: {url}")
        if open_browser:
            import webbrowser
            webbrowser.open(url)
        return
    httpd.daemon_threads = True
    print(f"i-FIT Routes is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
