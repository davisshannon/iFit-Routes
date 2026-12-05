"""Read route lines out of GPX, KML and KMZ files, and find them behind map links."""
import io
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from . import geo

MAX_BYTES = 30 * 1024 * 1024
UA = "race-route-builder/1.0"


class ImportError_(Exception):
    pass


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(el, name):
    return [c for c in el if _local(c.tag) == name]


def _find_all(el, name):
    return [c for c in el.iter() if _local(c.tag) == name]


def _text(el, name):
    for c in el:
        if _local(c.tag) == name and c.text:
            return c.text.strip()
    return ""


def _candidate(name, pts):
    """pts: list of (lon, lat, ele-or-None)."""
    clean = []
    for p in pts:
        if clean and clean[-1][0] == p[0] and clean[-1][1] == p[1]:
            continue
        if -180 <= p[0] <= 180 and -90 <= p[1] <= 90:
            clean.append(p)
    if len(clean) < 2:
        return None
    line = [[p[0], p[1]] for p in clean]
    eles = [p[2] for p in clean]
    known = [e for e in eles if e is not None]
    has_ele = len(known) >= 0.9 * len(eles) and (max(known) - min(known)) > 0.5 if known else False
    length = geo.cumulative(line)[-1]
    if length < 50:
        return None
    return {"name": name or "Route", "line": line, "ele": eles if has_ele else None,
            "length": length, "points": len(line)}


def parse_gpx(root):
    out = []
    for trk in _find_all(root, "trk"):
        pts = []
        for pt in _find_all(trk, "trkpt"):
            pts.append(_gpx_pt(pt))
        c = _candidate(_text(trk, "name"), [p for p in pts if p])
        if c:
            out.append(c)
    for rte in _find_all(root, "rte"):
        pts = [_gpx_pt(pt) for pt in _find_all(rte, "rtept")]
        c = _candidate(_text(rte, "name"), [p for p in pts if p])
        if c:
            out.append(c)
    return out


def _gpx_pt(pt):
    try:
        lon, lat = float(pt.get("lon")), float(pt.get("lat"))
    except (TypeError, ValueError):
        return None
    ele = None
    t = _text(pt, "ele")
    if t:
        try:
            ele = float(t)
        except ValueError:
            pass
    return (lon, lat, ele)


def _kml_coords(text):
    pts = []
    for tok in (text or "").split():
        parts = tok.split(",")
        try:
            lon, lat = float(parts[0]), float(parts[1])
        except (ValueError, IndexError):
            continue
        ele = None
        if len(parts) > 2:
            try:
                ele = float(parts[2])
            except ValueError:
                pass
        pts.append((lon, lat, ele))
    return pts


def parse_kml(root):
    out = []
    for pm in _find_all(root, "Placemark"):
        name = _text(pm, "name")
        for ls in _find_all(pm, "LineString"):
            for co in _children(ls, "coordinates"):
                c = _candidate(name, _kml_coords(co.text))
                if c:
                    out.append(c)
        for trk in _find_all(pm, "Track"):
            pts = []
            for co in _children(trk, "coord"):
                parts = (co.text or "").split()
                try:
                    pts.append((float(parts[0]), float(parts[1]),
                                float(parts[2]) if len(parts) > 2 else None))
                except (ValueError, IndexError):
                    pass
            c = _candidate(name, pts)
            if c:
                out.append(c)
    return out


def parse_bytes(data, filename=""):
    """Return a list of candidate routes found in a GPX / KML / KMZ payload."""
    if len(data) > MAX_BYTES:
        raise ImportError_("That file is too large (over 30 MB).")
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".kml")]
                if not names:
                    raise ImportError_("The KMZ archive has no KML file inside.")
                info = z.getinfo(names[0])
                if info.file_size > MAX_BYTES:
                    raise ImportError_("The KML inside that KMZ is too large.")
                data = z.read(names[0])
        except zipfile.BadZipFile:
            raise ImportError_("That file looks like a zip archive but could not be opened.")
    head = data[:2000].lstrip().lower()
    if not head.startswith(b"<"):
        raise ImportError_("That is not a GPX or KML file.")
    if b"<!doctype html" in head or b"<html" in head:
        raise ImportError_("That is a web page, not a GPX or KML file.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ImportError_(f"Could not read the file as XML ({e}).")
    kind = _local(root.tag).lower()
    cands = parse_gpx(root) if kind == "gpx" else parse_kml(root) if kind == "kml" else \
        (parse_gpx(root) + parse_kml(root))
    if not cands:
        raise ImportError_("No route lines were found in that file.")
    cands.sort(key=lambda c: -c["length"])
    return cands


_MYMAPS = re.compile(r"google\.com/maps/d/(?:u/\d+/)?[a-z]*\?[^\"'<>\s]*?mid=([\w-]+)", re.I)


def _mymaps_kml(mid):
    return "https://www.google.com/maps/d/kml?forcekml=1&mid=" + urllib.parse.quote(mid)


def _fetch(url):
    # Some sites bounce a visitor through a cookie-setting redirect, so keep cookies.
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; " + UA + ")",
        "Accept": "text/html,application/xhtml+xml,application/xml,*/*",
        "Accept-Language": "en"})
    with opener.open(req, timeout=45) as r:
        return r.read(MAX_BYTES + 1)


def from_url(url):
    """Fetch a GPX/KML/KMZ link, a Google My Maps link, or a page embedding a My Map."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        raise ImportError_("Enter a link starting with http:// or https://")
    m = _MYMAPS.search(url)
    if m:
        return parse_bytes(_fetch(_mymaps_kml(m.group(1)))), "Google My Maps"
    try:
        data = _fetch(url)
    except Exception as e:
        raise ImportError_(f"Could not download that link ({e}).")
    try:
        return parse_bytes(data), url
    except ImportError_ as first:
        text = data[:5_000_000].decode("utf-8", "replace").replace("&amp;", "&").replace("\\u0026", "&")
        m = _MYMAPS.search(text)
        if m:
            return parse_bytes(_fetch(_mymaps_kml(m.group(1)))), url
        raise ImportError_(
            str(first) + " If the page shows an embedded Google map, open that map in its own "
            "tab (the frame's 'view larger map' button) and paste that link instead, "
            "or download the GPX/KML and upload the file.")
