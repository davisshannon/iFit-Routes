# iFit-Routes

**i-FIT Routes** is a local app for putting race courses on an iFIT treadmill (NordicTrack, ProForm and
others). It imports a course line, works out the incline profile, lets you cut the
course into stages, and sends each one to your iFIT account as a map workout.

> **Unofficial.** This project is not affiliated with or endorsed by iFIT. It uses
> the same web interface the iFIT website uses, which is not documented and could
> change or stop working at any time. Use it with your own account, at your own risk.

It exists because the treadmill's own map creator cannot draw routes that walking
directions refuse to follow, such as the Verrazzano-Narrows Bridge.

## Run it

You need Python 3.9 or newer (nothing else to install) and Chrome or Edge.

| | |
|---|---|
| macOS / Linux | `./run.sh` |
| Windows | double-click `run.bat` |
| Anywhere | `python -m ifitroutes` (from this folder) |

The app opens in your browser at http://127.0.0.1:8765/. Stop it with Ctrl+C.
Options: `--port 9000`, `--no-browser`. (The iFIT connector expects the default port.)

The first time, the app asks about your treadmill: its lowest and highest incline,
its top speed, the speed you like workouts to start at, and whether you want
kilometres or miles. Left on "Same as my iFIT account", the units follow your iFIT
profile once iFIT is connected. Change any of it later under "Treadmill and units".

## Use it

1. **Add a route.** Paste a link (a GPX/KML file, a Google My Maps map, or a page
   that embeds one, such as a race's course page) or choose a GPX, KML or KMZ file.
   If the source holds several lines, pick the one that is the course.
2. **Check the bridges.** Terrain data gives the ground or water under a bridge, not
   its deck. "Find bridges" looks them up on OpenStreetMap; give a deck height for
   any that hump over water. Routes whose file carries recorded elevation usually
   need none of this.
3. **Make stages.** "Split at a point" (then click the chart or map), "Split
   evenly", or "Add stage" and type the kilometres. Stages may overlap.
   **Fix the path if needed.** "Edit path" above the map: drag a point to move it,
   click the line to add one, click a point to select it (Shift+click a second
   point selects everything between) and delete. With one point selected, each
   click on the map draws the next point, so a detour can be cut out and redrawn.
   Saving keeps stages and bridges in place and looks up elevation only for the
   part that changed. Workouts already on iFIT are not changed until you Send again.
4. **Connect iFIT** (panel on the left), one of two ways:
   - *Connector (set up once, then automatic).* Open `chrome://extensions`, turn on
     "Developer mode", click "Load unpacked" and choose this project's `extension`
     folder. After that, the app connects whenever app.ifit.com is open and signed in.
   - *Bookmark (nothing to install).* Drag the "Connect iFIT" button to the bookmarks
     bar once; then open app.ifit.com, sign in, and click the bookmark each time.

   Either way, the browser asks once whether the iFIT page may reach this computer;
   allow it.
5. **Send.** Each stage, or the full route, becomes a custom map workout on the
   treadmill.

## Things to know

- **Your iFIT login stays in the browser.** The connector or bookmark runs
  `static/bridge.js` inside your signed-in iFIT tab; that script fetches queued workouts from this app
  and posts them to iFIT. The app itself never sees a password or token.
- **This uses iFIT's unpublished web API**, worked out by copying the format of a
  route made on the treadmill. iFIT could change it without notice.
- **Treadmills only.** Workouts are created as treadmill runs. Routes are kept
  within the incline range you gave in setup.
- **Sending again updates the workout in place.** If a route or stage is already on
  iFIT, Send overwrites that workout (same entry on the treadmill) instead of adding
  a copy. If you deleted it on the treadmill, Send makes a new one.
- **Workouts cannot be deleted from here.** iFIT does not accept delete requests
  from the browser. Delete on the treadmill, then press Refresh in the iFIT panel.
- **The iFIT panel lists your custom workouts.** Click one to open the route it came
  from; one that was not made here (drawn on the treadmill, say) is read from iFIT
  and added as a new route, with its inclines as they are. The list updates every
  minute while connected, or at once with Refresh. Very short workouts (a few
  hundred metres) are left out of the list by iFIT.
- **Thumbnails cannot be set.** The treadmill shows its own stock picture for every
  custom workout, whatever image the workout carries on iFIT.
- **Starting belt speed** comes from your treadmill setup (3 km/h until you change
  it), and iFIT's time estimate is based on it. A single route can have its own
  speed and incline limits under "Settings for this route".
- **Distances follow the drawn line**, which is usually slightly longer than the
  certified race distance (the NYC line is 42.36 km against 42.195 km).
- Elevation comes from the Open Topo Data public service (10 m grid in the US,
  30 m elsewhere), limited to about 1,000 lookups a day; a marathon uses nine.

## Layout

- `ifitroutes/` – server, importers, elevation and incline maths
- `static/` – the page, and `bridge.js` which runs in the iFIT tab
- `extension/` – the optional connector that loads `bridge.js` by itself
- `data/` – your routes (one JSON file each); not needed by the code
- `tests/` – `python3 -m unittest discover -s tests`
