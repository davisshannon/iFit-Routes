"""Routes are kept as one JSON file each under data/routes/."""
import json
import os
import re
import tempfile
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
ROUTES = os.path.join(DATA, "routes")
_ID = re.compile(r"^[0-9a-f]{6,32}$")


def _ensure():
    os.makedirs(ROUTES, exist_ok=True)


def new_id():
    return uuid.uuid4().hex[:12]


def _path(rid):
    if not _ID.match(rid or ""):
        raise KeyError(rid)
    return os.path.join(ROUTES, rid + ".json")


def _write(path, obj):
    _ensure()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


def save(route):
    _write(_path(route["id"]), route)


def load(rid):
    p = _path(rid)
    if not os.path.exists(p):
        raise KeyError(rid)
    with open(p) as f:
        return json.load(f)


def delete(rid):
    p = _path(rid)
    if os.path.exists(p):
        os.remove(p)


def all_routes():
    _ensure()
    out = []
    for name in os.listdir(ROUTES):
        if name.endswith(".json"):
            try:
                with open(os.path.join(ROUTES, name)) as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                pass
    out.sort(key=lambda r: r.get("created", 0), reverse=True)
    return out


def load_misc(name, default):
    p = os.path.join(DATA, name)
    if os.path.exists(p):
        try:
            with open(p) as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    return default


def save_misc(name, obj):
    _ensure()
    _write(os.path.join(DATA, name), obj)
