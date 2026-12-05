/* i-FIT Routes <-> iFIT bridge.
 *
 * Runs inside the user's own logged-in app.ifit.com tab (loaded by the
 * "Connect iFIT" bookmark). It collects queued workouts from the local i-FIT
 * Routes app and creates them in the user's iFIT account using the session the
 * tab already has. The iFIT login never leaves this tab: nothing here sends the
 * token anywhere except to iFIT's own servers.
 */
(() => {
  if (location.origin !== 'https://app.ifit.com') return;
  const BASE = new URL(document.currentScript.src).origin;
  if (window.__raceRoutesBridge) { window.__raceRoutesBridge.flash(); return; }

  const GATEWAY = 'https://gateway.ifit.com/lycan/v1/workouts';
  const ME = 'https://user-service.svc.ifit.com/v1/me';
  let user = null;
  let stopped = false;
  let done = 0;
  let lastSync = 0;

  const box = document.createElement('div');
  box.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;width:300px;' +
    'background:#12202b;color:#eef4f7;font:13px/1.45 system-ui,sans-serif;border-radius:10px;' +
    'box-shadow:0 6px 24px rgba(0,0,0,.35);padding:12px 14px;';
  const head = document.createElement('div');
  head.style.cssText = 'display:flex;justify-content:space-between;align-items:center;font-weight:600;';
  const title = document.createElement('span');
  title.textContent = 'i-FIT Routes';
  const close = document.createElement('button');
  close.textContent = 'Disconnect';
  close.style.cssText = 'background:none;border:1px solid #47606f;color:#cfdde4;border-radius:6px;' +
    'font:12px system-ui;padding:2px 8px;cursor:pointer;';
  const msg = document.createElement('div');
  msg.style.cssText = 'margin-top:6px;color:#cfdde4;';
  head.append(title, close);
  box.append(head, msg);
  document.body.appendChild(box);
  const say = (t, bad) => { msg.textContent = t; msg.style.color = bad ? '#ffb4a8' : '#cfdde4'; };
  close.onclick = () => { stopped = true; box.remove(); delete window.__raceRoutesBridge; };
  window.__raceRoutesBridge = {
    flash() { box.style.outline = '2px solid #7fd4ff'; setTimeout(() => { box.style.outline = ''; }, 900); },
  };

  const auth = () => localStorage.getItem('authToken') || '';
  const ifit = (url, opts = {}) => fetch(url, {
    ...opts,
    headers: { Authorization: auth(), Accept: 'application/json', ...(opts.body ? { 'Content-Type': 'application/json' } : {}) },
  });
  const local = (path, body) => fetch(BASE + path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });

  async function whoAmI() {
    const r = await ifit(ME);
    if (r.status === 401 || r.status === 403) throw new Error('signed-out');
    if (!r.ok) throw new Error('iFIT account lookup failed (' + r.status + ')');
    const me = await r.json();
    const id = me.id || me._id || me.userId;
    if (!id) throw new Error('iFIT did not return an account id');
    return { id, name: me.firstname || me.firstName || me.first_name || '', units: typeof me.units === 'string' ? me.units : '' };
  }

  async function syncList() {
    const u = new URL(GATEWAY);
    // No createdByUser filter: that view lags behind and leaves recent uploads out.
    u.searchParams.set('sortField', 'created');
    u.searchParams.set('sortAsc', 'false');
    u.searchParams.set('owner_id', user.id);
    u.searchParams.set('perPage', '200');
    const r = await ifit(u);
    if (!r.ok) return;
    const list = await r.json();
    if (!Array.isArray(list)) return;
    lastSync = Date.now();
    await local('/api/bridge/workouts', {
      user: user.name,
      units: user.units,
      workouts: list.map((w) => ({ id: w.id, title: w.title, meters: w.target_value, created: w.created })),
    });
  }

  async function run(job) {
    if (job.kind === 'create') {
      // Posting with the id of a workout that already exists replaces it in place.
      const same = job.replace_id ? { id: job.replace_id, _id: job.replace_id } : {};
      const r = await ifit(GATEWAY, { method: 'POST', body: JSON.stringify({ ...job.body, owner_id: user.id, ...same }) });
      const text = await r.text();
      if (!r.ok) throw new Error('iFIT said ' + r.status + ': ' + text.slice(0, 200));
      const made = JSON.parse(text);
      return { ifit_id: made.id };
    }
    if (job.kind === 'fetch') {
      const r = await ifit(GATEWAY + '/' + encodeURIComponent(job.ifit_id));
      if (!r.ok) throw new Error('iFIT said ' + r.status + ' when asked for that workout');
      const w = await r.json();
      const path = w.geo && w.geo.path;
      if (!path || !Array.isArray(path.coordinates)) throw new Error('That workout has no map route.');
      return { workout: { title: w.title, coordinates: path.coordinates, controls: w.controls || [] } };
    }
    throw new Error('Unknown job type');
  }

  async function loop() {
    let misses = 0;
    while (!stopped) {
      try {
        if (!user) { user = await whoAmI(); await syncList(); }
        const res = await local('/api/bridge/poll');
        if (!res.ok) throw new Error('local app replied ' + res.status);
        const { jobs, sync } = await res.json();
        misses = 0;
        for (const job of jobs) {
          say((job.kind === 'fetch' ? 'Reading: ' : job.replace_id ? 'Updating: ' : 'Uploading: ') + job.title);
          try {
            const out = await run(job);
            await local('/api/bridge/result', { id: job.id, ok: true, ...out });
            if (job.kind === 'create') done += 1;
          } catch (e) {
            await local('/api/bridge/result', { id: job.id, ok: false, error: String(e.message || e) });
          }
        }
        if (jobs.some((j) => j.kind !== 'fetch') || sync || Date.now() - lastSync > 60000) await syncList();
        say('Connected' + (user.name ? ' as ' + user.name : '') + '. Keep this tab open while you send routes.' +
          (done ? ' Sent so far: ' + done + '.' : ''));
      } catch (e) {
        if (String(e.message) === 'signed-out') {
          say('iFIT has signed you out. Sign in, reload this page and click the bookmark again.', true);
          user = null;
        } else {
          misses += 1;
          say(misses > 2 ? 'Cannot reach the i-FIT Routes app. Is it still running on this computer?' : 'Connecting…', misses > 2);
        }
      }
      await new Promise((r) => setTimeout(r, 2500));
    }
  }
  say('Connecting…');
  loop();
})();
