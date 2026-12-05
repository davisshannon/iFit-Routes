import math
import unittest

from ifitroutes import bridges, elevation, geo, parse, profile

GPX = b"""<?xml version="1.0"?>
<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Loop</name><trkseg>
<trkpt lat="40.0" lon="-74.0"><ele>10</ele></trkpt>
<trkpt lat="40.0" lon="-74.0"><ele>10</ele></trkpt>
<trkpt lat="40.01" lon="-74.0"><ele>30</ele></trkpt>
<trkpt lat="40.02" lon="-74.0"><ele>20</ele></trkpt>
</trkseg></trk></gpx>"""

KML = b"""<?xml version="1.0"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
<Placemark><name>Short</name><LineString><coordinates>-74.0,40.0,0 -74.0,40.005,0</coordinates></LineString></Placemark>
<Placemark><name>Course</name><LineString><coordinates>
-74.0,40.0,0 -74.0,40.01,0 -73.99,40.01,0</coordinates></LineString></Placemark>
<Placemark><name>Marker</name><Point><coordinates>-74,40,0</coordinates></Point></Placemark>
</Document></kml>"""


def flat_route(total, z):
    d = elevation.sample_distances(total)
    return {"elev": {"d": d, "z": [z(x) for x in d]}, "bridges": [], "settings": {}}


class GeoTests(unittest.TestCase):
    def test_distance_and_locate(self):
        line = [[-74.0, 40.0], [-74.0, 40.01]]
        cum = geo.cumulative(line)
        self.assertAlmostEqual(cum[-1], 1111.95, delta=1.0)
        mid = geo.locate(line, cum, cum[-1] / 2)
        self.assertAlmostEqual(mid[1], 40.005, places=6)

    def test_densify_keeps_length_and_spacing(self):
        line = [[-74.0, 40.0], [-74.0, 40.01], [-73.99, 40.01]]
        dense = geo.densify(line, 10)
        self.assertAlmostEqual(geo.cumulative(dense)[-1], geo.cumulative(line)[-1], delta=0.5)
        self.assertLess(max(geo.hav(a, b) for a, b in zip(dense, dense[1:])), 11)

    def test_slice_has_exact_length(self):
        line = [[-74.0, 40.0], [-74.0, 40.01], [-73.99, 40.01]]
        cum = geo.cumulative(line)
        part = geo.slice_line(line, cum, 500, 1500)
        self.assertAlmostEqual(geo.cumulative(part)[-1], 1000, delta=0.5)

    def test_simplify_drops_collinear_points(self):
        line = [[-74.0, 40.0 + i * 0.001] for i in range(11)] + [[-73.99, 40.01]]
        self.assertEqual(len(geo.simplify(line, 2.0)), 3)


class ParseTests(unittest.TestCase):
    def test_gpx_with_elevation(self):
        c = parse.parse_bytes(GPX)[0]
        self.assertEqual(c["name"], "Loop")
        self.assertEqual(c["points"], 3)          # duplicate point removed
        self.assertEqual(c["ele"], [10.0, 30.0, 20.0])

    def test_kml_longest_line_first_and_zero_altitude_ignored(self):
        cands = parse.parse_bytes(KML)
        self.assertEqual([c["name"] for c in cands], ["Course", "Short"])
        self.assertIsNone(cands[0]["ele"])

    def test_rejects_html(self):
        with self.assertRaises(parse.ImportError_):
            parse.parse_bytes(b"<!doctype html><html><body>hi</body></html>")

    def test_my_maps_link_pattern(self):
        m = parse._MYMAPS.search("https://www.google.com/maps/d/u/0/embed?ehbc=2E312F&mid=1pH_Ab-9&ll=1,2")
        self.assertEqual(m.group(1), "1pH_Ab-9")


class ProfileTests(unittest.TestCase):
    def test_steady_climb_gives_constant_incline(self):
        r = flat_route(2000, lambda x: x * 0.02)
        s = profile.settings_of(r)
        xs, ys = profile.smooth(r, 2000)
        mid = [g for at, g in profile.blocks(xs, ys, 0, 2000, s) if 300 <= at <= 1600]
        self.assertEqual(set(mid), {2.0})

    def test_incline_is_clamped_to_machine_range(self):
        r = flat_route(2000, lambda x: -x * 0.08)
        s = profile.settings_of(r)
        xs, ys = profile.smooth(r, 2000)
        self.assertEqual(min(g for _, g in profile.blocks(xs, ys, 0, 2000, s)), -3.0)

    def test_bridge_replaces_water_level_with_deck(self):
        # ground at 20 m with a river (0 m) between 800 and 1200 m
        r = flat_route(2000, lambda x: 0.0 if 800 < x < 1200 else 20.0)
        r["bridges"] = [{"start": 700, "end": 1300, "crest_elev": None, "crest_at": None}]
        xs, ys = profile.smooth(r, 2000)
        self.assertAlmostEqual(profile.interp(xs, ys, 1000), 20.0, delta=0.5)
        r["bridges"][0]["crest_elev"] = 50.0
        xs, ys = profile.smooth(r, 2000)
        self.assertGreater(profile.interp(xs, ys, 1000), 40.0)

    def test_controls_start_with_incline_and_speed(self):
        r = flat_route(1000, lambda x: 5.0)
        r["settings"] = {"speed_kph": 9}
        s = profile.settings_of(r)
        xs, ys = profile.smooth(r, 1000)
        c = profile.controls(xs, ys, 200, 800, s)
        self.assertEqual(c[0], {"type": "incline", "at": 0, "value": 0.0})
        self.assertEqual(c[1], {"type": "mps", "at": 0, "value": 2.5})
        self.assertEqual(len(c), 2)               # flat: no further changes

    def test_stats(self):
        r = flat_route(2000, lambda x: x * 0.02)
        s = profile.settings_of(r)
        xs, ys = profile.smooth(r, 2000)
        st = profile.stats(xs, ys, 0, 2000, s)
        self.assertAlmostEqual(st["gain"], 40, delta=3)
        self.assertEqual(st["est_seconds"], 2400)


class BridgeMatchTests(unittest.TestCase):
    def test_matches_parallel_bridge_and_ignores_crossing_one(self):
        line = [[-74.0, 40.0], [-74.0, 40.02]]
        along = {"tags": {"name": "River Bridge"}, "geometry": [
            {"lon": -74.00003, "lat": 40.008}, {"lon": -74.00003, "lat": 40.012}]}
        across = {"tags": {"name": "Overpass"}, "geometry": [
            {"lon": -74.002, "lat": 40.016}, {"lon": -73.998, "lat": 40.016}]}
        spans = bridges.match(line, [along, across])
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0]["name"], "River Bridge")
        self.assertAlmostEqual(spans[0]["start"], 890, delta=30)
        self.assertAlmostEqual(spans[0]["end"], 1334, delta=30)


if __name__ == "__main__":
    unittest.main()


class EditTests(unittest.TestCase):
    def _route(self, source="terrain"):
        from ifitroutes import elevation, geo
        line = [[144.0 + k * 0.001, -37.0] for k in range(41)]      # ~89 m apart, ~3.5 km
        total = geo.cumulative(line)[-1]
        ds = elevation.sample_distances(total)
        return {"line": line, "total": total,
                "elev": {"source": source, "dataset": None, "d": ds, "z": [100.0 + d / 100 for d in ds]},
                "segments": [{"id": "a", "name": "A", "start": 0.0, "end": 1000.0, "uploads": [{"ifit_id": "x"}]},
                             {"id": "b", "name": "B", "start": 1000.0, "end": total}],
                "bridges": [{"name": "Br", "start": 2000.0, "end": 2400.0, "crest_elev": 130.0, "crest_at": 2200.0}]}

    def test_unchanged_line_needs_no_lookup(self):
        from ifitroutes import edit
        r = self._route()
        calls = []
        f, notes = edit.apply(r, [p[:] for p in r["line"]], fetch=lambda pts: calls.append(pts))
        self.assertEqual(calls, [])
        self.assertEqual(notes["looked_up"], 0)
        self.assertEqual(f["elev"]["z"], [round(v, 2) for v in r["elev"]["z"]])
        self.assertEqual([(s["start"], s["end"]) for s in f["segments"]], [(0.0, 1000.0), (1000.0, f["total"])])

    def test_moved_point_only_looks_up_its_neighbourhood(self):
        from ifitroutes import edit
        r = self._route()
        new = [p[:] for p in r["line"]]
        new[20][1] = -37.001                      # ~111 m sideways
        seen = []

        def fetch(pts):
            seen.append(len(pts))
            return [50.0] * len(pts), "srtm30m"
        f, notes = edit.apply(r, new, fetch=fetch)
        self.assertEqual(len(seen), 1)
        self.assertTrue(0 < notes["looked_up"] < 10)
        self.assertGreater(f["total"], r["total"])
        self.assertEqual(f["elev"]["z"][0], 100.0)
        self.assertEqual(f["segments"][0]["end"], 1000.0)          # before the change: untouched
        self.assertAlmostEqual(f["bridges"][0]["start"] - 2000.0, f["total"] - r["total"], delta=0.2)
        self.assertEqual(f["segments"][0]["uploads"], [{"ifit_id": "x"}])

    def test_recorded_elevation_is_tied_in_at_both_ends(self):
        from ifitroutes import edit
        r = self._route("file")
        new = [p[:] for p in r["line"]]
        new[20][1] = -37.001
        f, _ = edit.apply(r, new, fetch=lambda pts: ([0.0] * len(pts), "srtm30m"))
        z = f["elev"]["z"]
        self.assertTrue(f["elev"]["patched"])
        self.assertLess(max(abs(a - b) for a, b in zip(z, z[1:])), 3.0)   # no cliff into the patch
        self.assertEqual(f["file_elev"], f["elev"])

    def test_trimming_the_start_shifts_and_drops(self):
        from ifitroutes import edit
        r = self._route()
        f, notes = edit.apply(r, [p[:] for p in r["line"][11:]], fetch=lambda pts: self.fail("no lookup"))
        self.assertEqual(notes["dropped_stages"], ["A"])
        self.assertAlmostEqual(f["segments"][0]["start"], 1000.0 - (r["total"] - f["total"]), delta=0.2)
        self.assertEqual(f["segments"][0]["end"], f["total"])
        self.assertAlmostEqual(f["elev"]["z"][0], 100.0 + (r["total"] - f["total"]) / 100, delta=0.6)

    def test_failed_lookup_ramps_across(self):
        from ifitroutes import edit
        r = self._route()
        new = [p[:] for p in r["line"]]
        new[20][1] = -37.001

        def boom(pts):
            raise RuntimeError("down")
        f, notes = edit.apply(r, new, fetch=boom)
        self.assertTrue(notes["lookup_failed"])
        self.assertTrue(all(v is not None for v in f["elev"]["z"]))

    def test_clean_line_rejects_rubbish(self):
        from ifitroutes import edit
        for bad in ([], [[0, 0]], [[0, 0], [0, "x"]], [[0, 0], [0, 0.0001]], [[0, 0], [0, 95]]):
            with self.assertRaises(ValueError):
                edit.clean_line(bad)


class TreadmillTests(unittest.TestCase):
    def tearDown(self):
        from ifitroutes import profile
        profile.set_treadmill({})

    def test_routes_start_from_the_treadmill_and_stay_inside_it(self):
        from ifitroutes import profile
        profile.set_treadmill({"min_incline": 0, "max_incline": 10, "speed_kph": 8, "max_speed_kph": 16})
        self.assertEqual(profile.settings_of({})["speed_kph"], 8.0)
        s = profile.settings_of({"settings": {"min_incline": -3, "max_incline": 15, "speed_kph": 20}})
        self.assertEqual((s["min_incline"], s["max_incline"], s["speed_kph"]), (0.0, 10.0, 16.0))

    def test_bad_treadmill_values_fall_back(self):
        from ifitroutes import profile
        t = profile.clean_treadmill({"min_incline": "x", "max_incline": 99, "speed_kph": True, "junk": 1})
        self.assertEqual((t["min_incline"], t["max_incline"], t["speed_kph"]), (-3.0, 40.0, 3.0))
        self.assertNotIn("junk", t)
