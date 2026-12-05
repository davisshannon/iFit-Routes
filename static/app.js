'use strict';

const $ = (sel) => document.querySelector(sel);
const state = { routes: [], route: null, status: null, split: false, sel: null, jobSeen: {}, busy: false, edit: null, app: null, setupOpen: false };

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k in el && k !== 'list') el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (opts.json !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.json); }
  if (opts.raw !== undefined) { init.body = opts.raw; init.headers = { ...init.headers, ...opts.headers }; }
  const r = await fetch(path, init);
  let data = {};
  try { data = await r.json(); } catch (e) { /* empty body */ }
  if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}

let toastTimer;
function toast(text, bad) {
  const t = $('#toast');
  t.textContent = text; t.className = 'toast' + (bad ? ' bad' : ''); t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 7000 : 3000);
}
const fail = (e) => toast(e.message || String(e), true);

/* Units. Everything is stored in metres and km/h; these convert for display and input. */
const MI = 1609.344, FT = 0.3048;
const imp = () => !!state.app && state.app.effective_units === 'imperial';
const DU = () => (imp() ? 'mi' : 'km');
const perDU = () => (imp() ? MI : 1000);
const km = (m, dp = 2) => (m / perDU()).toFixed(dp);          // distance in the user's unit
const toM = (v) => Number(v) * perDU();
const EU = () => (imp() ? 'ft' : 'm');
const ele = (m, dp = 0) => (imp() ? m / FT : m).toFixed(dp);
const eleIn = (v) => (imp() ? Number(v) * FT : Number(v));
const SU = () => (imp() ? 'mph' : 'km/h');
const spd = (kph) => Number((imp() ? kph / 1.609344 : kph).toFixed(1));
const spdIn = (v) => (imp() ? Number(v) * 1.609344 : Number(v));
function dur(s) {
  const hh = Math.floor(s / 3600), mm = Math.round((s % 3600) / 60);
  return hh ? `${hh} h ${String(mm).padStart(2, '0')} min` : `${mm} min`;
}
const rid = () => Math.random().toString(16).slice(2, 12);

/* Buttons that need a second click to confirm, instead of a blocking dialog. */
function confirmButton(label, armedLabel, action, cls = 'quiet danger') {
  const b = h('button', { class: cls }, label);
  let timer;
  b.addEventListener('click', () => {
    if (b.classList.contains('armed')) { clearTimeout(timer); b.classList.remove('armed'); b.textContent = label; action(); return; }
    b.classList.add('armed'); b.textContent = armedLabel;
    timer = setTimeout(() => { b.classList.remove('armed'); b.textContent = label; }, 4000);
  });
  return b;
}

/* ------------------------------------------------------------ routes -- */

async function loadRoutes() {
  state.routes = (await api('/api/routes')).routes;
  renderRoutes();
}

function renderRoutes() {
  const ul = $('#routes');
  ul.replaceChildren();
  if (!state.routes.length) ul.append(h('li', { class: 'none' }, 'No routes yet.'));
  for (const r of state.routes) {
    ul.append(h('li', { class: state.route && state.route.id === r.id ? 'sel' : '', onclick: () => openRoute(r.id) },
      h('span', {}, r.name), h('span', {}, `${km(r.total, 1)} ${DU()}`)));
  }
}

async function openRoute(id) {
  if (state.edit && state.edit.dirty && state.route && state.route.id !== id) return toast('Save or cancel the path edit first.', true);
  state.edit = null;
  try {
    state.route = await api('/api/routes/' + id);
    state.sel = null;
    localStorage.setItem('lastRoute', id);
    renderRoutes(); renderRoute(true);
  } catch (e) { fail(e); }
}

async function save(patch, quiet) {
  if (!state.route) return;
  try {
    state.route = await api('/api/routes/' + state.route.id, { method: 'PUT', json: patch });
    renderRoute(false);
    if (patch.name) loadRoutes();
    if (!quiet) toast('Saved');
  } catch (e) { fail(e); renderRoute(false); }
}

/* ------------------------------------------------------------ import -- */

function importMsg(text, bad) { const m = $('#importMsg'); m.textContent = text || ''; m.className = 'msg' + (bad ? ' bad' : ''); }

function showChooser(res) {
  const box = $('#chooser');
  box.replaceChildren();
  const first = res.candidates[0];
  const name = h('input', { type: 'text', value: first.name });
  const useFile = h('input', { type: 'checkbox', checked: true });
  const list = h('div', { class: 'choose' });
  res.candidates.slice(0, 30).forEach((c, i) => {
    list.append(h('label', {},
      h('input', { type: 'radio', name: 'cand', value: String(c.index), checked: i === 0, onchange: () => { name.value = c.name; } }),
      h('span', {}, c.name, ' ', h('small', {}, `${km(c.length, 1)} ${DU()}${c.has_elevation ? ', has elevation' : ''}`))));
  });
  const go = h('button', { class: 'primary' }, 'Create route');
  go.addEventListener('click', async () => {
    const idx = Number(document.querySelector('input[name=cand]:checked').value);
    const cand = res.candidates.find((c) => c.index === idx);
    go.disabled = true;
    const secs = Math.max(5, Math.round(cand.length / 5000 * 2.4));
    importMsg(cand.has_elevation && useFile.checked ? 'Creating route…' : `Looking up terrain elevation (about ${secs} seconds)…`);
    try {
      const route = await api('/api/routes', { method: 'POST', json: { token: res.token, index: idx, name: name.value, use_file_elevation: useFile.checked } });
      box.replaceChildren(); importMsg(''); $('#url').value = ''; $('#file').value = '';
      await loadRoutes(); state.route = route; state.sel = null; renderRoutes(); renderRoute(true);
    } catch (e) { importMsg(e.message, true); go.disabled = false; }
  });
  box.append(h('label', { class: 'lbl' }, res.candidates.length > 1 ? 'This source has several lines. Which one is the course?' : 'Found one line.'),
    list, h('label', { class: 'lbl' }, 'Name'), name,
    res.candidates.some((c) => c.has_elevation) ? h('label', { class: 'lbl' }, useFile, ' Use the elevation recorded in the file') : null,
    h('div', { class: 'row', style: 'margin-top:10px' }, go));
}

async function importFrom(fn) {
  importMsg('Reading…'); $('#chooser').replaceChildren();
  try { const res = await fn(); importMsg(''); showChooser(res); } catch (e) { importMsg(e.message, true); }
}

/* -------------------------------------------------------------- geometry -- */

function locate(d) {
  const { line, cum } = state.route;
  if (d <= 0) return line[0];
  if (d >= cum[cum.length - 1]) return line[line.length - 1];
  let lo = 0, hi = cum.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (cum[m] <= d) lo = m; else hi = m; }
  const f = (d - cum[lo]) / ((cum[hi] - cum[lo]) || 1);
  return [line[lo][0] + (line[hi][0] - line[lo][0]) * f, line[lo][1] + (line[hi][1] - line[lo][1]) * f];
}

function nearestDistance(lng, lat) {
  const { line, cum } = state.route;
  const kx = Math.cos(lat * Math.PI / 180);
  let best = Infinity, bd = 0;
  for (let i = 0; i < line.length - 1; i++) {
    const ax = (line[i][0] - lng) * kx, ay = line[i][1] - lat;
    const bx = (line[i + 1][0] - lng) * kx, by = line[i + 1][1] - lat;
    const dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy;
    const t = L2 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / L2)) : 0;
    const px = ax + t * dx, py = ay + t * dy, dist = px * px + py * py;
    if (dist < best) { best = dist; bd = cum[i] + t * (cum[i + 1] - cum[i]); }
  }
  return bd;
}

function subLine(d0, d1) {
  const { line, cum } = state.route;
  const pts = [locate(d0)];
  for (let i = 0; i < line.length; i++) if (cum[i] > d0 && cum[i] < d1) pts.push(line[i]);
  pts.push(locate(d1));
  return pts.map((p) => [p[1], p[0]]);
}

function elevAt(d) {
  const { x, elev } = state.route.profile;
  let lo = 0, hi = x.length - 1;
  if (d <= x[0]) return elev[0];
  if (d >= x[hi]) return elev[hi];
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (x[m] <= d) lo = m; else hi = m; }
  return elev[lo] + (elev[hi] - elev[lo]) * (d - x[lo]) / ((x[hi] - x[lo]) || 1);
}

function gradeAt(d) {
  const g = state.route.grades;
  let v = g.length ? g[0][1] : 0;
  for (const [at, val] of g) { if (at <= d) v = val; else break; }
  return v;
}

/* ------------------------------------------------------------------ map -- */

let map, layers, hoverMarker;
function ensureMap() {
  if (map || !window.L) return;
  map = L.map('map', { scrollWheelZoom: true });
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
  layers = L.layerGroup().addTo(map);
  map.on('click', (e) => { if (state.edit) editDraw(e.latlng); else if (state.split && state.route) splitAt(nearestDistance(e.latlng.lng, e.latlng.lat)); });
  map.on('moveend', () => { if (state.edit) renderEdit(); });
  map.on('mousemove', (e) => {
    if (!state.route || state.edit) return;
    const d = nearestDistance(e.latlng.lng, e.latlng.lat);
    const p = locate(d);
    const px = map.latLngToContainerPoint([p[1], p[0]]).distanceTo(e.containerPoint);
    setHover(px < 30 ? d : null);
  });
}

function renderMap(fit) {
  ensureMap();
  if (!map) return;
  if (state.edit) { renderEdit(); return; }
  const r = state.route;
  layers.clearLayers();
  const all = r.line.map((p) => [p[1], p[0]]);
  const base = L.polyline(all, { color: '#0b6bcb', weight: 4, opacity: 0.85 }).addTo(layers);
  r.bridges.forEach((b) => L.polyline(subLine(b.start, b.end), { color: '#e08a00', weight: 7, opacity: 0.7 }).bindTooltip(b.name).addTo(layers));
  const sel = r.segments.find((s) => s.id === state.sel);
  if (sel) L.polyline(subLine(sel.start, sel.end), { color: '#d81b60', weight: 6, opacity: 0.95 }).addTo(layers);
  const cuts = new Set();
  r.segments.forEach((s) => { cuts.add(s.start); cuts.add(s.end); });
  [...cuts].forEach((d) => { const p = locate(d); L.circleMarker([p[1], p[0]], { radius: 5, color: '#17222b', weight: 2, fillColor: '#fff', fillOpacity: 1 }).bindTooltip(`${km(d)} ${DU()}`).addTo(layers); });
  L.circleMarker(all[0], { radius: 7, color: '#1a7f4b', fillColor: '#1a7f4b', fillOpacity: 1 }).bindTooltip('Start').addTo(layers);
  L.circleMarker(all[all.length - 1], { radius: 7, color: '#b3261e', fillColor: '#b3261e', fillOpacity: 1 }).bindTooltip('Finish').addTo(layers);
  hoverMarker = null;
  if (fit) {
    const bounds = sel ? L.polyline(subLine(sel.start, sel.end)).getBounds() : base.getBounds();
    const doFit = () => { map.invalidateSize(); map.fitBounds(bounds, { padding: [20, 20] }); };
    doFit(); requestAnimationFrame(doFit);
  }
}

/* ------------------------------------------------------------ path edit -- */

const MAX_HANDLES = 500;
let editLine = null;

function startEdit() {
  if (!state.route || !map) return;
  setSplit(false); setHover(null);
  state.edit = { line: state.route.line.map((p) => [p[0], p[1]]), undo: [], a: null, b: null, dirty: false, busy: false, crowded: false };
  renderMap(false); renderEditBar();
}

function endEdit() {
  state.edit = null;
  renderEditBar();
  if (state.route) renderMap(false);
}

function selRange() {
  const e = state.edit;
  if (!e || e.a === null) return null;
  const b = e.b === null ? e.a : e.b;
  return [Math.min(e.a, b), Math.max(e.a, b)];
}

function editPush() {
  const e = state.edit;
  e.undo.push({ line: e.line.map((p) => p.slice()), a: e.a, b: e.b });
  if (e.undo.length > 100) e.undo.shift();
  e.dirty = true;
}

function editRefresh() { renderEdit(); renderEditBar(); }

function editUndo() {
  const e = state.edit; if (!e || e.busy || !e.undo.length) return;
  const u = e.undo.pop();
  e.line = u.line; e.a = u.a; e.b = u.b;
  editRefresh();
}

function editDelete() {
  const e = state.edit; const r = selRange(); if (!e || e.busy || !r) return;
  const count = r[1] - r[0] + 1;
  if (e.line.length - count < 2) return toast('A path needs at least two points.', true);
  editPush();
  e.line.splice(r[0], count);
  e.a = e.b = null;
  return editRefresh();
}

const pt = (latlng) => [Number(latlng.lng.toFixed(6)), Number(latlng.lat.toFixed(6))];

/* A click on the line adds a point there, ready to drag. */
function editInsertOnLine(latlng) {
  const e = state.edit; if (e.busy) return;
  const kx = Math.cos(latlng.lat * Math.PI / 180);
  let best = Infinity, bi = 0, bp = null;
  for (let i = 0; i < e.line.length - 1; i++) {
    const ax = (e.line[i][0] - latlng.lng) * kx, ay = e.line[i][1] - latlng.lat;
    const bx = (e.line[i + 1][0] - latlng.lng) * kx, by = e.line[i + 1][1] - latlng.lat;
    const dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy;
    const t = L2 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / L2)) : 0;
    const px = ax + t * dx, py = ay + t * dy, dist = px * px + py * py;
    if (dist < best) { best = dist; bi = i; bp = [e.line[i][0] + (e.line[i + 1][0] - e.line[i][0]) * t, e.line[i][1] + (e.line[i + 1][1] - e.line[i][1]) * t]; }
  }
  editPush();
  e.line.splice(bi + 1, 0, [Number(bp[0].toFixed(6)), Number(bp[1].toFixed(6))]);
  e.a = bi + 1; e.b = null;
  editRefresh();
}

/* With one point selected, a click on the map draws the next point after it
   (before it, if it is the start), so a stretch can be redrawn click by click. */
function editDraw(latlng) {
  const e = state.edit; if (e.busy || e.a === null || e.b !== null) return;
  editPush();
  if (e.a === 0 && e.line.length > 1) e.line.unshift(pt(latlng));
  else { e.line.splice(e.a + 1, 0, pt(latlng)); e.a += 1; }
  editRefresh();
}

function renderEdit() {
  const e = state.edit; if (!e || !map) return;
  layers.clearLayers(); hoverMarker = null;
  const ll = e.line.map((p) => [p[1], p[0]]);
  editLine = L.polyline(ll, { color: '#0b6bcb', weight: 6, opacity: 0.85 }).addTo(layers);
  editLine.on('click', (ev) => { L.DomEvent.stopPropagation(ev); editInsertOnLine(ev.latlng); });
  const r = selRange();
  if (r && r[1] > r[0]) L.polyline(ll.slice(r[0], r[1] + 1), { color: '#d81b60', weight: 8, opacity: 0.75, interactive: false }).addTo(layers);
  const bounds = map.getBounds().pad(0.1);
  let show = [];
  for (let i = 0; i < ll.length; i++) if (bounds.contains(ll[i])) show.push(i);
  const crowded = show.length > MAX_HANDLES;
  if (crowded) show = [0, ll.length - 1, ...(r ? [r[0], r[1]] : [])].filter((i, k, arr) => arr.indexOf(i) === k);
  if (crowded !== e.crowded) { e.crowded = crowded; renderEditBar(); }
  const last = ll.length - 1;
  for (const i of show) {
    const cls = 'vx' + (i === 0 ? ' end0' : i === last ? ' end1' : '') + (r && i >= r[0] && i <= r[1] ? ' sel' : '');
    const m = L.marker(ll[i], { icon: L.divIcon({ className: cls, iconSize: [13, 13] }), draggable: !e.busy, keyboard: false,
      title: i === 0 ? 'Start' : i === last ? 'Finish' : '' }).addTo(layers);
    m.on('dragstart', () => editPush());
    m.on('drag', (ev) => { const p = ev.target.getLatLng(); e.line[i] = pt(p); ll[i] = [p.lat, p.lng]; editLine.setLatLngs(ll); });
    m.on('dragend', () => editRefresh());
    m.on('click', (ev) => {
      if (e.busy) return;
      if (ev.originalEvent.shiftKey && e.a !== null) e.b = i === e.a ? null : i;
      else if (e.a === i && e.b === null) e.a = null;
      else { e.a = i; e.b = null; }
      editRefresh();
    });
  }
}

let cancelArmed = null;
function renderEditBar() {
  const e = state.edit; const on = !!e; const r = selRange();
  $('#editPath').hidden = on;
  for (const id of ['#editUndo', '#editDel', '#editCancel', '#editSave']) $(id).hidden = !on;
  clearTimeout(cancelArmed); cancelArmed = null;
  $('#editCancel').textContent = 'Cancel'; $('#editCancel').classList.remove('armed');
  if (!on) { $('#editHint').textContent = ''; return; }
  const n = r ? r[1] - r[0] + 1 : 0;
  $('#editUndo').disabled = e.busy || !e.undo.length;
  $('#editDel').disabled = e.busy || !n;
  $('#editDel').textContent = n > 1 ? `Delete ${n} points` : 'Delete point';
  $('#editSave').disabled = e.busy || !e.dirty;
  $('#editSave').textContent = e.busy ? 'Saving…' : 'Save path';
  $('#editCancel').disabled = e.busy;
  $('#editHint').textContent = e.busy ? 'Saving the path and looking up elevation for the changed part…'
    : e.crowded ? 'Zoom in to see the points of the path.'
    : n === 1 ? 'Click the map to draw the next point after this one. Shift+click another point to select everything between.'
    : n > 1 ? 'Delete these points to cut the stretch out, then draw it again.'
    : 'Drag a point to move it. Click the line to add a point. Click a point to select it.';
}

async function editSave() {
  const e = state.edit; if (!e || e.busy) return;
  if (!e.dirty) { endEdit(); return; }
  e.busy = true; editRefresh();
  try {
    const res = await api(`/api/routes/${state.route.id}/line`, { method: 'POST', json: { line: e.line } });
    state.route = res; state.edit = null; state.sel = null;
    renderEditBar(); renderRoute(false); loadRoutes();
    toast(res.note || 'Path saved.');
  } catch (err) { e.busy = false; editRefresh(); fail(err); }
}

function editCancel() {
  const e = state.edit; if (!e || e.busy) return;
  const b = $('#editCancel');
  if (!e.dirty || b.classList.contains('armed')) { endEdit(); return; }
  b.classList.add('armed'); b.textContent = 'Discard changes?';
  cancelArmed = setTimeout(() => { b.classList.remove('armed'); b.textContent = 'Cancel'; }, 4000);
}

/* ---------------------------------------------------------------- chart -- */

const PAD = { l: 52, r: 10, t: 18, b: 22 };
let hoverD = null;

function setHover(d) {
  hoverD = d;
  drawChart();
  const tip = $('#tip');
  if (d === null || !state.route) { tip.hidden = true; if (hoverMarker) { layers.removeLayer(hoverMarker); hoverMarker = null; } return; }
  const editing = !!state.edit;
  const c = $('#chart'); const w = c.clientWidth - PAD.l - PAD.r;
  tip.hidden = false;
  tip.textContent = `${km(d)} ${DU()} · ${ele(elevAt(d))} ${EU()} · ${gradeAt(d) > 0 ? '+' : ''}${gradeAt(d)}%`;
  const x = PAD.l + d / state.route.total * w;
  tip.style.left = Math.max(0, Math.min(c.clientWidth - tip.offsetWidth, x + 8)) + 'px';
  if (map && !editing) {
    const p = locate(d);
    if (!hoverMarker) hoverMarker = L.circleMarker([p[1], p[0]], { radius: 6, color: '#d81b60', fillColor: '#d81b60', fillOpacity: 1, interactive: false }).addTo(layers);
    else hoverMarker.setLatLng([p[1], p[0]]);
  }
}

function drawChart() {
  const r = state.route; if (!r) return;
  const c = $('#chart'); const dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth, H = c.clientHeight;
  if (c.width !== W * dpr || c.height !== H * dpr) { c.width = W * dpr; c.height = H * dpr; }
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const css = getComputedStyle(document.documentElement);
  const col = (n) => css.getPropertyValue(n).trim();
  const w = W - PAD.l - PAD.r, hgt = H - PAD.t - PAD.b;
  const { x, elev } = r.profile;
  let lo = Math.min(...elev), hi = Math.max(...elev);
  const span = Math.max(20, hi - lo); lo -= span * 0.08; hi = lo + span * 1.16;
  const X = (d) => PAD.l + d / r.total * w, Y = (e) => PAD.t + hgt - (e - lo) / (hi - lo) * hgt;
  g.font = '11px system-ui'; g.textBaseline = 'middle';
  r.segments.forEach((s, i) => {
    g.fillStyle = s.id === state.sel ? 'rgba(216,27,96,.18)' : col(i % 2 ? '--band-b' : '--band-a');
    g.fillRect(X(s.start), PAD.t, X(s.end) - X(s.start), hgt);
    g.fillStyle = col('--muted'); g.textAlign = 'center';
    if (X(s.end) - X(s.start) > 16) g.fillText(String(i + 1), (X(s.start) + X(s.end)) / 2, 9);
  });
  g.beginPath(); g.moveTo(X(x[0]), Y(elev[0]));
  for (let i = 1; i < x.length; i++) g.lineTo(X(x[i]), Y(elev[i]));
  g.strokeStyle = col('--accent'); g.lineWidth = 1.6; g.stroke();
  g.lineTo(X(x[x.length - 1]), PAD.t + hgt); g.lineTo(X(x[0]), PAD.t + hgt); g.closePath();
  g.fillStyle = col('--fill'); g.fill();
  g.fillStyle = '#e08a00';
  r.bridges.forEach((b) => g.fillRect(X(b.start), PAD.t + hgt - 4, Math.max(2, X(b.end) - X(b.start)), 4));
  g.strokeStyle = col('--line'); g.lineWidth = 1; g.fillStyle = col('--muted');
  g.textAlign = 'right';
  for (let i = 0; i <= 3; i++) { const e = lo + (hi - lo) * i / 3; g.fillText(`${ele(e)} ${EU()}`, PAD.l - 6, Y(e)); g.beginPath(); g.moveTo(PAD.l, Y(e)); g.lineTo(W - PAD.r, Y(e)); g.globalAlpha = 0.5; g.stroke(); g.globalAlpha = 1; }
  g.textAlign = 'center';
  const stepKm = [1, 2, 5, 10, 20, 50].find((s) => r.total / perDU() / s <= 12) || 100;
  for (let k = 0; k * perDU() <= r.total; k += stepKm) g.fillText(`${k}`, X(k * perDU()), H - 9);
  g.textAlign = 'right'; g.fillText(DU(), W - PAD.r, H - 9);
  if (hoverD !== null) { g.strokeStyle = '#d81b60'; g.lineWidth = 1.5; g.beginPath(); g.moveTo(X(hoverD), PAD.t); g.lineTo(X(hoverD), PAD.t + hgt); g.stroke(); }
}

function chartDistance(ev) {
  const c = $('#chart'); const rect = c.getBoundingClientRect();
  const f = (ev.clientX - rect.left - PAD.l) / (rect.width - PAD.l - PAD.r);
  return f < 0 || f > 1 ? null : f * state.route.total;
}

/* --------------------------------------------------------------- stages -- */

const plain = (s) => ({ id: s.id, name: s.name, start: s.start, end: s.end, image: s.image || null });
function renumber(list) {
  list.sort((a, b) => a.start - b.start || a.end - b.end);
  let n = 0;
  return list.map((s) => { n += 1; return /^Stage \d+$/.test(s.name) ? { ...s, name: `Stage ${n}` } : s; });
}

function splitAt(d) {
  const r = state.route; const MIN = 200;
  let list = r.segments.map(plain);
  if (!list.length) {
    if (d < MIN || r.total - d < MIN) return toast('Too close to the start or finish to split there.', true);
    list = [{ id: rid(), name: 'Stage 1', start: 0, end: d }, { id: rid(), name: 'Stage 2', start: d, end: r.total }];
  } else {
    const i = list.findIndex((s) => d - s.start >= MIN && s.end - d >= MIN);
    if (i < 0) return toast('No stage can be split at that point.', true);
    const s = list[i];
    list.splice(i, 1, { ...s, end: d }, { id: rid(), name: /^Stage \d+$/.test(s.name) ? 'Stage 0' : `${s.name} (part 2)`, start: d, end: s.end });
  }
  setSplit(false);
  return save({ segments: renumber(list) });
}

function setSplit(on) {
  state.split = on;
  $('#splitMode').classList.toggle('on', on);
  $('#chartHint').textContent = on ? 'Click the chart or the map where the stage should be cut.' : '';
}

function jobFor(routeId, segId) {
  const jobs = (state.status && state.status.jobs) || [];
  for (let i = jobs.length - 1; i >= 0; i--) if (jobs[i].kind === 'create' && jobs[i].route_id === routeId && jobs[i].segment_id === segId) return jobs[i];
  return null;
}

function uploadStatus(uploads, segId) {
  const job = jobFor(state.route.id, segId);
  const connected = state.status && state.status.bridge.connected;
  if (job && (job.status === 'queued' || job.status === 'sent')) return h('span', { class: 'status wait' }, connected ? 'Sending…' : 'Queued. Connect the iFIT tab to send.');
  if (job && job.status === 'error') return h('span', { class: 'status bad' }, 'Failed: ' + job.error);
  const live = (uploads || []).filter((u) => u.present !== false);
  if (live.length) return h('span', { class: 'status ok', title: live.some((u) => u.present === null) ? 'Sent; iFIT’s own list has not caught up yet.' : '' }, live.length > 1 ? `On iFIT (${live.length} copies)` : 'On iFIT');
  if ((uploads || []).length) return h('span', { class: 'status' }, 'Removed from iFIT');
  return h('span', { class: 'status' }, 'Not sent');
}

async function send(body) {
  try {
    await api(`/api/routes/${state.route.id}/send`, { method: 'POST', json: body });
    await pollStatus();
    if (!state.status.bridge.connected) toast('Queued. It will upload as soon as the iFIT tab is connected.');
  } catch (e) { fail(e); }
}

function renderSegments() {
  const r = state.route; const box = $('#segs'); box.replaceChildren();
  $('#sendAll').disabled = !r.segments.length;
  if (!r.segments.length) { box.append(h('p', { class: 'hint' }, 'No stages yet. Use “Split at a point”, “Split evenly”, or “Add stage” to practise parts of the course on their own. Stages may overlap.')); return; }
  const rows = r.segments.map((s, i) => {
    const edit = (field, conv) => (ev) => {
      const v = conv(ev.target.value);
      if (v === null || (typeof v === 'number' && Number.isNaN(v))) { renderSegments(); return; }
      save({ segments: renumber(r.segments.map((x) => (x.id === s.id ? { ...plain(x), [field]: v } : plain(x)))) });
    };
    const kmIn = (field) => h('input', { type: 'number', class: 'km', step: '0.01', min: '0', value: km(s[field]), onchange: edit(field, (v) => (v === '' ? null : toM(v))) });
    return h('tr', { class: s.id === state.sel ? 'sel' : '', onclick: (ev) => { if (ev.target.tagName !== 'INPUT' && ev.target.tagName !== 'BUTTON') { state.sel = state.sel === s.id ? null : s.id; renderSegments(); renderMap(true); drawChart(); } } },
      h('td', { class: 'n' }, i + 1),
      h('td', {}, h('input', { type: 'text', value: s.name, onchange: edit('name', (v) => v.trim() || null) })),
      h('td', {}, kmIn('start')), h('td', {}, kmIn('end')),
      h('td', { class: 'n' }, `${km(s.stats.length)} ${DU()}`),
      h('td', { class: 'n' }, `+${ele(s.stats.gain)} / −${ele(s.stats.loss)} ${EU()}`),
      h('td', { class: 'n' }, `${s.stats.min_grade}% to ${s.stats.max_grade}%`),
      h('td', {}, uploadStatus(s.uploads, s.id)),
      h('td', { class: 'n' }, h('button', { onclick: () => send({ segment_ids: [s.id] }) }, 'Send'),
        confirmButton('Remove', 'Confirm', () => save({ segments: renumber(r.segments.filter((x) => x.id !== s.id).map(plain)) }))));
  });
  box.append(h('div', { class: 'tablewrap' }, h('table', {}, h('thead', {}, h('tr', {}, ...['#', 'Name', `From (${DU()})`, `To (${DU()})`, 'Length', 'Climb / drop', 'Incline', 'iFIT', ''].map((t) => h('th', {}, t)))), h('tbody', {}, rows))));
}

/* -------------------------------------------------------------- bridges -- */

function renderBridges() {
  const r = state.route; const box = $('#bridges'); box.replaceChildren();
  if (!r.bridges.length) { box.append(h('p', { class: 'hint' }, r.elev_source === 'ifit' ? 'This route was loaded from iFIT with its inclines as they are; look up terrain elevation below if you want to rework it.' : r.elev_source === 'file' ? 'This route uses elevation recorded in its file, which usually already follows bridge decks.' : 'None marked. “Find bridges” looks them up on OpenStreetMap.')); return; }
  const put = (list) => save({ bridges: list });
  const rows = r.bridges.map((b, i) => {
    const edit = (field, conv) => (ev) => { const v = conv(ev.target.value); if (Number.isNaN(v)) { renderBridges(); return; } put(r.bridges.map((x, j) => (j === i ? { ...x, [field]: v } : x))); };
    return h('tr', {},
      h('td', {}, h('input', { type: 'text', value: b.name, onchange: edit('name', (v) => v) })),
      h('td', {}, h('input', { type: 'number', class: 'km', step: '0.01', value: km(b.start), onchange: edit('start', (v) => toM(v)) })),
      h('td', {}, h('input', { type: 'number', class: 'km', step: '0.01', value: km(b.end), onchange: edit('end', (v) => toM(v)) })),
      h('td', {}, h('input', { type: 'number', class: 'crest', step: '1', placeholder: 'straight', value: b.crest_elev === null ? '' : ele(b.crest_elev), onchange: edit('crest_elev', (v) => (v === '' ? null : Math.round(eleIn(v) * 10) / 10)) })),
      h('td', { class: 'n' }, confirmButton('Remove', 'Confirm', () => put(r.bridges.filter((_, j) => j !== i)))));
  });
  box.append(h('div', { class: 'tablewrap' }, h('table', {}, h('thead', {}, h('tr', {}, ...['Name', `From (${DU()})`, `To (${DU()})`, `Highest point of deck (${EU()})`, ''].map((t) => h('th', {}, t)))), h('tbody', {}, rows))),
    h('p', { class: 'hint' }, 'With no deck height, the bridge is treated as a straight ramp between its two ends. Give the height above sea level of the highest point for a bridge that humps over water.'));
}

/* ------------------------------------------------------------- settings -- */

function renderSettings() {
  const r = state.route; const s = r.settings; const box = $('#settings'); box.replaceChildren();
  const same = (v) => v;
  const field = (key, label, step, note, out = same, inn = same) => h('div', {}, h('label', {}, label),
    h('input', { type: 'number', step, value: out(s[key]), onchange: (ev) => { const v = inn(Number(ev.target.value)); if (ev.target.value !== '' && !Number.isNaN(v)) save({ settings: { ...s, [key]: v } }); else renderSettings(); } }),
    note ? h('div', { class: 'hint' }, note) : null);
  const reset = r.overrides && r.overrides.length ? h('button', { onclick: () => save({ settings: {} }) }, 'Use my treadmill setup') : null;
  const refetch = h('button', {}, 'Look up terrain elevation again');
  refetch.addEventListener('click', async () => {
    refetch.disabled = true; refetch.textContent = 'Looking up…';
    try { state.route = await api(`/api/routes/${r.id}/elevation`, { method: 'POST', json: { source: 'terrain' } }); renderRoute(false); toast('Elevation updated'); } catch (e) { fail(e); renderSettings(); }
  });
  const useFile = r.has_file_elevation && r.elev_source !== 'file' ? h('button', { onclick: async () => { try { state.route = await api(`/api/routes/${r.id}/elevation`, { method: 'POST', json: { source: 'file' } }); renderRoute(false); } catch (e) { fail(e); } } }, 'Use the file’s elevation') : null;
  box.append(
    field('speed_kph', `Starting belt speed (${SU()})`, '0.5', 'The belt starts at this speed; change it on the console as you run.', spd, spdIn),
    field('min_incline', 'Steepest decline (%)', '0.5'),
    field('max_incline', 'Steepest incline (%)', '0.5'),
    field('block_m', `Hold each incline for at least (${EU()})`, imp() ? '50' : '25', null, (v) => Number(ele(v)), (v) => Math.round(eleIn(v))),
    h('div', { class: 'wide row gap' },
      h('span', { class: 'hint' }, r.elev_source === 'ifit' ? 'Elevation: rebuilt from the workout’s incline settings, so heights are relative to its lowest point.' : r.elev_source === 'file' ? (r.elev_patched ? 'Elevation: recorded in the source file; edited parts of the path use terrain data.' : 'Elevation: recorded in the source file.') : `Elevation: terrain data (${r.elev_dataset === 'ned10m' ? 'US 10 m grid' : 'global 30 m grid'}).`),
      refetch, useFile, reset));
}

/* ---------------------------------------------------------------- route -- */

function renderRoute(fit) {
  const r = state.route;
  $('#empty').hidden = !!r; $('#route').hidden = !r;
  if (!r) return;
  $('#name').value = r.name;
  const st = r.stats;
  $('#stats').replaceChildren(
    ...[[`${km(r.total)} ${DU()}`, imp() ? `${(r.total / 1000).toFixed(2)} km` : `${(r.total / MI).toFixed(2)} miles`], [`+${ele(st.gain)} ${EU()}`, 'total climb'], [`−${ele(st.loss)} ${EU()}`, 'total descent'],
      [`${st.min_grade}% to ${st.max_grade}%`, 'incline range'], [dur(st.est_seconds), `at ${spd(r.settings.speed_kph)} ${SU()}`]]
      .map(([b, s]) => h('div', {}, h('b', {}, b), h('span', {}, s))));
  $('#fullStatus').replaceChildren(uploadStatus(r.uploads, null));
  renderEditBar();
  renderMap(fit); drawChart(); renderSegments(); renderBridges(); renderSettings();
}

/* ---------------------------------------------------------------- setup -- */

function renderSetup() {
  const a = state.app; const box = $('#setup'); if (!a) return;
  const show = !a.setup_done || state.setupOpen;
  box.hidden = !show; $('#setupBtn').classList.toggle('on', show);
  if (!show) return;
  if (box.contains(document.activeElement) && box.dataset.units === a.effective_units) return;
  box.dataset.units = a.effective_units; box.replaceChildren();
  const t = a.treadmill;
  const guess = a.ifit_units ? (a.ifit_units === 'imperial' ? 'miles' : 'kilometres') : 'kilometres until iFIT is connected';
  const units = h('select', {},
    h('option', { value: 'auto', selected: a.units === 'auto' }, `Same as my iFIT account (${guess})`),
    h('option', { value: 'metric', selected: a.units === 'metric' }, 'Kilometres and metres'),
    h('option', { value: 'imperial', selected: a.units === 'imperial' }, 'Miles and feet'));
  const num = (value, step) => h('input', { type: 'number', step, value });
  const lo = num(t.min_incline, '0.5'), hi = num(t.max_incline, '0.5');
  const top = num(spd(t.max_speed_kph), '0.5'), start = num(spd(t.speed_kph), '0.5');
  const cell = (label, input, note) => h('div', {}, h('label', {}, label), input, note ? h('div', { class: 'hint' }, note) : null);
  const go = h('button', { class: 'primary' }, a.setup_done ? 'Save' : 'Save and continue');
  go.addEventListener('click', async () => {
    const vals = [lo, hi, top, start].map((i) => Number(i.value));
    if ([lo, hi, top, start].some((i) => i.value === '') || vals.some(Number.isNaN)) return toast('Fill in every number.', true);
    try {
      state.app = await api('/api/settings', { method: 'PUT', json: { units: units.value, setup_done: true,
        treadmill: { ...t, min_incline: vals[0], max_incline: vals[1], max_speed_kph: spdIn(vals[2]), speed_kph: spdIn(vals[3]) } } });
      state.setupOpen = false; box.dataset.units = '';
      await refreshAll(); toast('Saved');
    } catch (e) { fail(e); }
    return null;
  });
  box.append(h('h2', {}, a.setup_done ? 'Treadmill and units' : 'Welcome. First, your treadmill'),
    h('p', { class: 'hint' }, 'These apply to every route. The incline range is in your treadmill’s manual or on its console; routes are kept within it. A single route can still be given its own values further down its page.'),
    h('div', { class: 'settings' },
      cell('Units', units),
      cell('Lowest incline (%)', lo, 'Use 0 if it cannot decline.'),
      cell('Highest incline (%)', hi),
      cell(`Top speed (${SU()})`, top),
      cell(`Usual starting speed (${SU()})`, start, 'Workouts start the belt at this speed.')),
    h('div', { class: 'row gap', style: 'margin-top:12px' }, go,
      a.setup_done ? h('button', { onclick: () => { state.setupOpen = false; renderSetup(); } }, 'Close') : null));
}

async function refreshAll() {
  renderSetup(); renderRoutes();
  if (state.route) { try { state.route = await api('/api/routes/' + state.route.id); } catch (e) { /* gone */ } renderRoute(false); }
  const box = $('#ifit'); box.dataset.sig = ''; renderIfit();
}

/* ----------------------------------------------------------------- iFIT -- */

function renderIfit() {
  const st = state.status; if (!st) return;
  const on = st.bridge.connected;
  $('#conn').replaceChildren(h('span', { class: 'dot' + (on ? ' on' : '') }), on ? `iFIT tab connected${st.bridge.user ? ' (' + st.bridge.user + ')' : ''}` : 'iFIT tab not connected');
  const box = $('#ifit');
  const sig = JSON.stringify([on, DU(), st.ifit, Math.round((Date.now() / 1000 - st.ifit.synced_at) / 60), st.jobs.filter((j) => j.kind !== 'create'), state.route && state.route.id, state.sel]);
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig; box.replaceChildren();
  const code = `javascript:(()=>{const s=document.createElement('script');s.src='${location.origin}/bridge.js?'+Date.now();document.body.appendChild(s)})()`;
  const link = h('a', { class: 'bookmarklet', title: 'Drag me to the bookmarks bar' }, 'Connect iFIT');
  link.setAttribute('href', code);
  link.addEventListener('click', (ev) => { ev.preventDefault(); toast('Drag this button to your bookmarks bar, then click it on the iFIT page.'); });
  if (on) box.append(h('p', { class: 'status ok' }, 'Connected. Routes you send upload straight away. Keep the iFIT tab open.'));
  else {
    const ifitLink = () => h('a', { href: 'https://app.ifit.com/', target: '_blank', rel: 'noopener' }, 'app.ifit.com');
    const copy = (text) => h('button', { class: 'quiet', onclick: async () => { try { await navigator.clipboard.writeText(text); toast('Copied'); } catch (e) { toast(text); } } }, 'Copy');
    box.append(h('p', { class: 'hint' }, 'Uploads go through your own signed-in iFIT tab, so this app never sees your login. Already set up? Just open ', ifitLink(), ' and sign in.'),
      h('details', { class: 'how', open: true }, h('summary', {}, 'Set up once: connector (connects by itself)'),
        h('ol', { class: 'steps' },
          h('li', {}, 'In Chrome or Edge, open the page ', h('code', {}, 'chrome://extensions'), copy('chrome://extensions'), ' and turn on “Developer mode”.'),
          h('li', {}, 'Click “Load unpacked” and choose this folder: ', h('code', {}, st.app.extension_dir), copy(st.app.extension_dir)),
          h('li', {}, 'Open ', ifitLink(), ' and sign in. Allow local network access if the browser asks. From now on it connects whenever that page is open.'))),
      h('details', { class: 'how' }, h('summary', {}, 'Or: a bookmark (no install, one click each time)'),
        h('ol', { class: 'steps' },
          h('li', {}, 'Drag this button to your bookmarks bar: ', link),
          h('li', {}, 'Open ', ifitLink(), ' and sign in.'),
          h('li', {}, 'On that page, click the “Connect iFIT” bookmark. Allow local network access if the browser asks.'))));
  }
  const list = st.ifit.workouts || [];
  if (st.ifit.synced_at) {
    const syncBtn = h('button', { class: 'quiet', disabled: !on, title: on ? 'Fetch the current list from iFIT' : 'Connect the iFIT tab first' }, 'Refresh');
    syncBtn.addEventListener('click', async () => { syncBtn.disabled = true; syncBtn.textContent = 'Refreshing…'; try { await api('/api/ifit/sync', { method: 'POST', json: {} }); } catch (e) { fail(e); } setTimeout(() => { box.dataset.sig = ''; renderIfit(); }, 4000); });
    const ago = Math.max(0, Math.round((Date.now() / 1000 - st.ifit.synced_at) / 60));
    box.append(h('div', { class: 'row' }, h('label', { class: 'lbl', style: 'margin:0;flex:1' }, `Your custom workouts on iFIT (${list.length})`), syncBtn),
      h('div', { class: 'hint' }, ago < 1 ? 'Updated just now.' : `Updated ${ago} min ago.`));
    const ul = h('ul', { class: 'wl' });
    for (const w of list) {
      const job = st.jobs.find((j) => j.kind === 'fetch' && j.ifit_id === w.id && (j.status === 'queued' || j.status === 'sent'));
      const open = state.route && w.local && w.local.route_id === state.route.id && (w.local.segment_id || null) === (state.sel || null);
      ul.append(h('li', { class: 'click' + (open ? ' sel' : ''), tabIndex: 0, role: 'button', title: w.local ? 'Open this route' : 'Load this route from iFIT',
        onclick: () => loadIfit(w), onkeydown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); loadIfit(w); } } },
        h('span', { class: 't' }, w.title), h('span', { class: 'k' }, job ? 'Loading…' : `${km(w.meters, 1)} ${DU()}`)));
    }
    box.append(ul, h('p', { class: 'hint' }, 'Click a workout to open it here. ', 'Sending a route or stage again updates its workout on iFIT in place. This app cannot delete workouts; do that on the treadmill, then press Refresh.'));
  }
}

async function showLocal(local) {
  if (!state.route || state.route.id !== local.route_id) await openRoute(local.route_id);
  if (!state.route || state.route.id !== local.route_id) return;
  state.sel = local.segment_id || null;
  renderSegments(); renderMap(true); drawChart(); renderIfit();
}

async function loadIfit(w) {
  try {
    const res = await api('/api/ifit/load', { method: 'POST', json: { ifit_id: w.id } });
    if (res.route_id) { await showLocal(res); return; }
    await pollStatus();
    toast(state.status.bridge.connected ? `Loading “${w.title}” from iFIT…` : 'This one was not made here. Connect the iFIT tab and it will load.');
  } catch (e) { fail(e); }
}

async function pollStatus() {
  try {
    state.status = await api('/api/status');
  } catch (e) { return; }
  if (JSON.stringify(state.status.app) !== JSON.stringify(state.app)) {   // e.g. units just read from iFIT
    const unitsChanged = !state.app || state.app.effective_units !== state.status.app.effective_units;
    state.app = state.status.app;
    if (unitsChanged) await refreshAll(); else renderSetup();
  }
  let refresh = false;
  for (const j of state.status.jobs) {
    if (state.jobSeen[j.id] !== j.status) {
      if (state.jobSeen[j.id] !== undefined || j.status === 'done' || j.status === 'error') {
        if (j.status === 'done' && j.kind === 'fetch') { if (state.jobSeen[j.id] !== undefined) { await loadRoutes(); await openRoute(j.route_id); toast(`Loaded from iFIT: ${j.title}`); } }
        else if (j.status === 'done') { toast(`${j.replaced ? 'Updated on iFIT' : 'Uploaded'}: ${j.title}`); refresh = true; }
        if (j.status === 'error' && state.jobSeen[j.id] !== undefined) toast(`${j.title}: ${j.error}`, true);
      }
      state.jobSeen[j.id] = j.status;
    }
  }
  renderIfit();
  if (state.route) {
    if (refresh) { try { state.route = await api('/api/routes/' + state.route.id); } catch (e) { /* route was deleted */ } }
    const editing = document.activeElement && document.activeElement.tagName === 'INPUT' && $('#route').contains(document.activeElement);
    if (!editing) { $('#fullStatus').replaceChildren(uploadStatus(state.route.uploads, null)); renderSegments(); }
  }
}

/* ----------------------------------------------------------------- wire -- */

$('#importUrl').addEventListener('click', () => { const url = $('#url').value.trim(); if (url) importFrom(() => api('/api/import/url', { method: 'POST', json: { url } })); });
$('#url').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#importUrl').click(); });
$('#file').addEventListener('change', (e) => { const f = e.target.files[0]; if (f) importFrom(async () => api('/api/import/file', { method: 'POST', raw: await f.arrayBuffer(), headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(f.name) } })); });
$('#name').addEventListener('change', (e) => save({ name: e.target.value }));
$('#sendFull').addEventListener('click', () => send({ full: true }));
$('#sendAll').addEventListener('click', () => send({ segment_ids: state.route.segments.map((s) => s.id) }));
$('#splitMode').addEventListener('click', () => setSplit(!state.split));
$('#addSeg').addEventListener('click', () => { const r = state.route; const last = r.segments[r.segments.length - 1]; const start = last && r.total - last.end > 200 ? last.end : 0; save({ segments: renumber([...r.segments.map(plain), { id: rid(), name: 'Stage 0', start, end: r.total }]) }); });
$('#even').addEventListener('click', () => { const n = Math.max(2, Math.min(40, Math.round(Number($('#evenN').value) || 0))); const r = state.route; if (r.total / n < 200) return toast('Stages would be too short.', true); return save({ segments: Array.from({ length: n }, (_, i) => ({ id: rid(), name: `Stage ${i + 1}`, start: r.total * i / n, end: r.total * (i + 1) / n })) }); });
$('#addBridge').addEventListener('click', () => { const r = state.route; save({ bridges: [...r.bridges, { name: 'Bridge', start: 0, end: Math.min(500, r.total), crest_elev: null, crest_at: null }] }); });
$('#findBridges').addEventListener('click', async (ev) => {
  const b = ev.target; const r = state.route; b.disabled = true; b.textContent = 'Searching…';
  try {
    const found = (await api(`/api/routes/${r.id}/bridges/suggest`, { method: 'POST', json: {} })).bridges;
    const fresh = found.filter((f) => !r.bridges.some((x) => f.start < x.end && f.end > x.start));
    if (!fresh.length) toast(found.length ? 'No new bridges found.' : 'No bridges found along this route.');
    else { await save({ bridges: [...r.bridges, ...fresh] }, true); toast(`Added ${fresh.length} bridge${fresh.length > 1 ? 's' : ''}. Check each one and set a deck height where it humps over water.`); }
  } catch (e) { fail(e); }
  b.disabled = false; b.textContent = 'Find bridges';
});
$('#delRoute').replaceWith(confirmButton('Delete route', 'Click again to delete', async () => { try { await api('/api/routes/' + state.route.id, { method: 'DELETE' }); state.route = null; state.edit = null; localStorage.removeItem('lastRoute'); renderRoute(false); loadRoutes(); } catch (e) { fail(e); } }));
$('#setupBtn').addEventListener('click', () => { state.setupOpen = !state.setupOpen; renderSetup(); });
$('#editPath').addEventListener('click', startEdit);
$('#editUndo').addEventListener('click', editUndo);
$('#editDel').addEventListener('click', editDelete);
$('#editSave').addEventListener('click', editSave);
$('#editCancel').addEventListener('click', editCancel);
document.addEventListener('keydown', (ev) => {
  if (!state.edit || ['INPUT', 'TEXTAREA', 'SELECT'].includes(ev.target.tagName)) return;
  if (ev.key === 'Delete' || ev.key === 'Backspace') { ev.preventDefault(); editDelete(); }
  else if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'z') { ev.preventDefault(); editUndo(); }
  else if (ev.key === 'Escape' && !state.edit.busy) { state.edit.a = state.edit.b = null; editRefresh(); }
});
window.addEventListener('beforeunload', (ev) => { if (state.edit && state.edit.dirty) ev.preventDefault(); });
const chart = $('#chart');
chart.addEventListener('mousemove', (e) => { if (state.route) setHover(chartDistance(e)); });
chart.addEventListener('mouseleave', () => setHover(null));
chart.addEventListener('click', (e) => { if (state.split && state.route) { const d = chartDistance(e); if (d !== null) splitAt(d); } });
window.addEventListener('resize', drawChart);

(async () => {
  try { state.app = await api('/api/settings'); } catch (e) { /* older server */ }
  renderSetup();
  await loadRoutes();
  const last = localStorage.getItem('lastRoute');
  const pick = state.routes.find((r) => r.id === last) || state.routes[0];
  if (pick) await openRoute(pick.id);
  await pollStatus();
  setInterval(pollStatus, 2000);
})();
