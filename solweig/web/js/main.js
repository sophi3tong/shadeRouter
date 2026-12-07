import { ShadeMap } from './map.js';
import { Directions, esc, fmtDist, fmtDur } from './directions.js';
import { drawProfile } from './profile.js';

const $ = (id) => document.getElementById(id);

const state = {
  origin: null, dest: null, depart: 14, mode: 'walk', extra: 20,
  grade: null, avoidStairs: false, avoidKerbs: false, avoidRough: false, minWidth: false,
  routes: [], selected: null, pick: null, landmarks: [],
};

function fmtClock(h) {
  const hh = Math.floor(h); const mm = Math.round((h - hh) * 60);
  const d = new Date(2000, 0, 1, hh, mm);
  return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}
function toast(msg, ms = 6000) {
  const t = $('toast'); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => { t.hidden = true; }, ms);
}
function announce(msg) { $('sr-status').textContent = msg; }
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

// ------------------------------------------------------------------ boot: campuses
const { campuses, modes } = await (await fetch('/api/campuses')).json();
const bootHash = new URLSearchParams(location.hash.slice(1));
let campus = (campuses.find((c) => c.id === bootHash.get('c') && c.available)
  || campuses.find((c) => c.available) || campuses[0]).id;
async function loadMeta(id) {
  const r = await fetch(`/api/meta?campus=${encodeURIComponent(id)}`);
  return r.ok ? r.json() : null;
}
// A campus that hasn't been built yet still gets a map (centred on it) so the toggle works.
const placeholderMeta = (c) => ({ campus: c.id, name: c.name, center: c.center, overlay: null, hours: [7, 20], date: null });
let meta = (await loadMeta(campus)) || placeholderMeta(campuses.find((c) => c.id === campus));
const dep = $('depart');

function applyMeta() {
  $('model-date').textContent = meta.date
    ? new Date(`${meta.date}T12:00`).toLocaleDateString([], { month: 'long', day: 'numeric', year: 'numeric' })
    : '(not built yet)';
  dep.min = meta.hours[0]; dep.max = meta.hours[meta.hours.length - 1];
  state.depart = Math.min(+dep.max, Math.max(+dep.min, state.depart));
  document.title = `Shade Router: ${meta.name}`;
}

function renderCampusSwitch() {
  const box = $('campus-switch');
  box.innerHTML = campuses.map((c) => `<button role="radio" data-campus="${esc(c.id)}" aria-checked="${c.id === campus}">
      ${esc(c.name)}${c.available ? '' : '<span class="nb"> (not built yet)</span>'}</button>`).join('');
  box.querySelectorAll('[data-campus]').forEach((b) => b.addEventListener('click', () => switchCampus(b.dataset.campus)));
  const cur = campuses.find((c) => c.id === campus);
  $('campus-missing').hidden = cur.available;
  if (!cur.available) {
    $('campus-missing').innerHTML = `${esc(cur.name)} hasn't been built yet. In the <code>solweig</code> folder, run:<br><code>${esc(cur.build_command)}</code><br>then restart the server.`;
  }
}

async function switchCampus(id) {
  if (id === campus) return;
  const c = campuses.find((x) => x.id === id);
  campus = id;
  meta = (c.available && await loadMeta(id)) || placeholderMeta(c);
  Object.assign(state, { origin: null, dest: null, routes: [], selected: null, landmarks: [], pick: null });
  $('from').value = ''; $('to').value = ''; $('geo-results').hidden = true;
  applyMeta();
  smap.setCampus(meta);
  renderCampusSwitch();
  renderCards();
  directions.setRoute([]);
  $('profile').hidden = true;
  $('landmark-cards').innerHTML = '';
  $('landmarks-empty').hidden = false;
  $('landmarks-empty').textContent = 'Landmarks along your route will appear here.';
  syncControls();
  saveHash();
  announce(`Switched to ${meta.name}.`);
}

applyMeta();
renderCampusSwitch();
const smap = new ShadeMap('map', meta, {
  onMapClick: (ll) => {
    let target = state.pick;
    if (!target) target = !state.origin ? 'start' : !state.dest ? 'end' : null;
    if (!target) return;
    setPoint(target, ll, `${ll[1].toFixed(5)}, ${ll[0].toFixed(5)}`);
    state.pick = null; document.body.classList.remove('picking');
  },
  onPinDrag: (which, ll) => setPoint(which, ll, `${ll[1].toFixed(5)}, ${ll[0].toFixed(5)}`),
  onAltClick: (id) => selectRoute(id),
  onStepClick: (i) => { showTab('directions'); directions.go(i, true); },
  onOrbitStop: () => document.querySelector('[data-cam="orbit"]').setAttribute('aria-pressed', 'false'),
});

const directions = new Directions({
  list: $('steps'), play: $('speak-play'), prev: $('speak-prev'), next: $('speak-next'),
  rate: $('speak-rate'), voice: $('voice'), gps: $('gps-follow'), streetview: !!meta.streetview,
  campus: () => campus,
  onFocus: (step) => smap.focusStep(step), onStatus: announce,
  onPosition: (ll) => smap.setUserLocation(ll),
});

// ------------------------------------------------------------------ points
function setPoint(which, ll, label) {
  if (which === 'start') { state.origin = ll; $('from').value = label || ''; } else { state.dest = ll; $('to').value = label || ''; }
  smap.setPoint(which, ll);
  syncSummaries(); saveHash();
  requestRoute();
}

async function geocode(input, which) {
  const q = input.value.trim();
  if (q.length < 2) return;
  const res = await (await fetch(`/api/geocode?campus=${encodeURIComponent(campus)}&q=${encodeURIComponent(q)}`)).json();
  const ul = $('geo-results');
  ul.innerHTML = '';
  if (!res.results?.length) { toast(`No matching places inside the ${meta.name} area.`); ul.hidden = true; return; }
  for (const r of res.results) {
    const li = document.createElement('li');
    li.innerHTML = `<button role="option">${esc(r.label)}</button>`;
    li.firstChild.addEventListener('click', () => { ul.hidden = true; setPoint(which, r.location, r.label); smap.flyTo(r.location); });
    ul.appendChild(li);
  }
  ul.hidden = false;
}
$('from').addEventListener('keydown', (e) => { if (e.key === 'Enter') geocode(e.target, 'start'); });
$('to').addEventListener('keydown', (e) => { if (e.key === 'Enter') geocode(e.target, 'end'); });
for (const [btn, which] of [['pick-from', 'start'], ['pick-to', 'end']]) {
  $(btn).addEventListener('click', () => { state.pick = which; document.body.classList.add('picking'); announce(`Click the map to set the ${which === 'start' ? 'start' : 'destination'}.`); });
}
$('swap').addEventListener('click', () => {
  const [o, d, fo, to] = [state.origin, state.dest, $('from').value, $('to').value];
  state.origin = d; state.dest = o; $('from').value = to; $('to').value = fo;
  smap.setPoint('start', state.origin); smap.setPoint('end', state.dest);
  syncSummaries(); saveHash(); requestRoute();
});
$('locate').addEventListener('click', () => {
  navigator.geolocation?.getCurrentPosition(
    (p) => setPoint('start', [p.coords.longitude, p.coords.latitude], 'My location'),
    () => toast('Could not get your location.'),
  );
});

// ------------------------------------------------------------------ filters
function applyModeDefaults(mode) {
  const d = modes[mode];
  state.mode = mode;
  state.grade = d.max_grade_pct; state.avoidStairs = d.avoid_stairs; state.avoidKerbs = d.avoid_raised_kerbs;
  state.avoidRough = d.avoid_rough; state.minWidth = d.min_width_m > 0;
  syncControls();
}
function syncControls() {
  document.querySelectorAll('[data-mode]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.mode === state.mode)));
  $('extra').value = state.extra;
  $('extra-label').textContent = `+${state.extra}%`;
  $('grade').value = state.grade ?? 16;
  $('grade-label').textContent = state.grade == null ? 'no limit' : `${state.grade}%${state.grade <= 8.33 ? ' (ADA ramp)' : ''}`;
  $('avoid-stairs').checked = state.avoidStairs; $('avoid-kerbs').checked = state.avoidKerbs;
  $('avoid-rough').checked = state.avoidRough; $('min-width').checked = state.minWidth;
  dep.value = state.depart; $('depart-label').textContent = fmtClock(state.depart);
  const hr = smap.setShadeHour(state.depart);
  $('shade-hour').textContent = hr == null ? '' : `at ${fmtClock(hr)}`;
  syncSummaries();
}
// One-line summaries shown on each collapsible section's header when it is closed.
function syncSummaries() {
  const name = (inp) => inp.value.trim().split(',')[0];
  const ends = [name($('from')), name($('to'))].filter(Boolean).join(' to ');
  $('sum-trip').textContent = [ends, `leave ${fmtClock(state.depart)}`].filter(Boolean).join(', ');
  const mode = document.querySelector(`[data-mode="${state.mode}"]`).textContent;
  const pref = state.extra ? `up to +${state.extra}% time` : 'fastest only';
  const acc = [];
  if (state.grade != null) acc.push(`max ${state.grade}%`);
  if (state.avoidStairs) acc.push('no stairs');
  if (state.avoidKerbs) acc.push('no raised curbs');
  if (state.avoidRough) acc.push('smooth only');
  if (state.minWidth) acc.push('0.9 m wide');
  const opts = [mode, pref, acc.length ? acc.join(', ') : 'no slope or step limits'].join(', ');
  $('sum-options').textContent = opts; $('sum-options-btn').textContent = opts;
}
document.querySelectorAll('[data-mode]').forEach((b) => b.addEventListener('click', () => { applyModeDefaults(b.dataset.mode); changed(); }));
document.querySelector('.pills').addEventListener('keydown', (e) => {
  const btns = [...document.querySelectorAll('[data-mode]')];
  const i = btns.findIndex((b) => b.dataset.mode === state.mode);
  const n = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
  if (!n) return;
  e.preventDefault();
  const b = btns[(i + n + btns.length) % btns.length]; b.focus(); b.click();
});
const changed = debounce(() => { syncControls(); saveHash(); requestRoute(); }, 300);
$('extra').addEventListener('input', (e) => { state.extra = +e.target.value; syncControls(); changed(); });
$('grade').addEventListener('input', (e) => { const v = +e.target.value; state.grade = v >= 16 ? null : v; syncControls(); changed(); });
for (const [id, key] of [['avoid-stairs', 'avoidStairs'], ['avoid-kerbs', 'avoidKerbs'], ['avoid-rough', 'avoidRough'], ['min-width', 'minWidth']]) {
  $(id).addEventListener('change', (e) => { state[key] = e.target.checked; changed(); });
}
dep.addEventListener('input', (e) => { state.depart = +e.target.value; syncControls(); changed(); });

let playTimer = null;
$('play-day').addEventListener('click', () => {
  if (playTimer) {
    clearInterval(playTimer); playTimer = null;
    $('play-day').textContent = 'Play day'; $('play-day').setAttribute('aria-pressed', 'false'); changed(); return;
  }
  $('play-day').textContent = 'Pause'; $('play-day').setAttribute('aria-pressed', 'true');
  playTimer = setInterval(() => {
    state.depart = state.depart + 0.25 > +dep.max ? +dep.min : state.depart + 0.25;
    syncControls();
  }, 350);
});

// ------------------------------------------------------------------ map view controls
document.querySelectorAll('[data-base]').forEach((b) => b.addEventListener('click', () => {
  document.querySelectorAll('[data-base]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
  smap.setBase(b.dataset.base); saveHash();
}));
$('toggle-3d').addEventListener('click', (e) => {
  const on = e.currentTarget.getAttribute('aria-pressed') !== 'true';
  e.currentTarget.setAttribute('aria-pressed', String(on));
  smap.set3D(on); saveHash();
});
document.querySelectorAll('[data-cam]').forEach((b) => b.addEventListener('click', () => {
  const r = smap.camera(b.dataset.cam);
  if (b.dataset.cam === 'orbit') b.setAttribute('aria-pressed', String(!!r));
}));
$('shade-on').addEventListener('change', (e) => smap.setShadeVisible(e.target.checked));
$('shade-opacity').addEventListener('input', (e) => smap.setShadeOpacity(+e.target.value));
setTimeout(() => $('hint').classList.add('fade'), 9000);

// ------------------------------------------------------------------ collapsible menus
// Open/closed state of every section is remembered between visits.
const FOLD_KEY = 'shade-router-folds';
const folds = JSON.parse(localStorage.getItem(FOLD_KEY) || '{}');
const foldEls = [...document.querySelectorAll('details[data-fold]')];
const panelFolds = () => foldEls.filter((d) => d.closest('#panel') && !d.hidden);
function syncFoldAll() {
  $('fold-all').textContent = panelFolds().some((d) => d.open) ? 'Collapse all' : 'Expand all';
}
for (const d of foldEls) {
  if (d.dataset.fold in folds) d.open = folds[d.dataset.fold];
  d.addEventListener('toggle', () => {
    folds[d.dataset.fold] = d.open; localStorage.setItem(FOLD_KEY, JSON.stringify(folds)); syncFoldAll();
  });
}
syncFoldAll();
$('fold-all').addEventListener('click', () => {
  const open = !panelFolds().some((d) => d.open);
  panelFolds().forEach((d) => { d.open = open; });
});
function setPanelHidden(hidden) {
  document.body.classList.toggle('panel-hidden', hidden);
  $('panel').hidden = hidden; $('show-panel').hidden = !hidden;
  localStorage.setItem('shade-router-panel-hidden', hidden ? '1' : '');
  (hidden ? $('show-panel') : $('hide-panel')).focus({ preventScroll: true });
  smap.map.resize();
}
$('hide-panel').addEventListener('click', () => setPanelHidden(true));
$('show-panel').addEventListener('click', () => setPanelHidden(false));
// ------------------------------------------------------------------ route options
// Options live in a pop-out menu by default (like Google Maps); ticking
// "Always show these options in the side panel" moves the same controls into the panel.
const PIN_KEY = 'shade-router-pin-options';
function openOptions(open) {
  if ($('pin-options').checked) return;
  $('options-pop').hidden = !open;
  $('open-options').setAttribute('aria-expanded', String(open));
  if (open) $('close-options').focus({ preventScroll: true });
}
function pinOptions(pinned) {
  $('pin-options').checked = pinned;
  localStorage.setItem(PIN_KEY, pinned ? '1' : '');
  (pinned ? $('options-slot') : $('options-pop')).appendChild($('options-body'));
  $('options-inline').hidden = !pinned;
  document.querySelector('.options-row').hidden = pinned;
  $('options-pop').hidden = true;
  $('open-options').setAttribute('aria-expanded', 'false');
  if (pinned) $('options-inline').open = true;
  syncFoldAll();
}
$('open-options').addEventListener('click', () => openOptions($('options-pop').hidden));
$('close-options').addEventListener('click', () => { openOptions(false); $('open-options').focus(); });
$('pin-options').addEventListener('change', (e) => pinOptions(e.target.checked));
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !$('options-pop').hidden) { openOptions(false); $('open-options').focus(); }
});
document.addEventListener('pointerdown', (e) => {
  if (!$('options-pop').hidden && !$('options-pop').contains(e.target) && e.target !== $('open-options')) openOptions(false);
});
pinOptions(!!localStorage.getItem(PIN_KEY));
// The elevation and shade chart is off unless turned on in Options (remembered).
const PROFILE_KEY = 'shade-router-show-profile';
$('show-profile').checked = !!localStorage.getItem(PROFILE_KEY);
$('show-profile').addEventListener('change', (e) => {
  localStorage.setItem(PROFILE_KEY, e.target.checked ? '1' : '');
  $('profile').hidden = !e.target.checked || !state.selected;
});

if (localStorage.getItem('shade-router-panel-hidden')) {
  document.body.classList.add('panel-hidden'); $('panel').hidden = true; $('show-panel').hidden = false;
}

// ------------------------------------------------------------------ tabs
function showTab(name) {
  for (const t of ['routes', 'directions', 'landmarks']) {
    const on = t === name;
    $(`tab-${t}`).setAttribute('aria-selected', String(on));
    $(`tab-${t}`).tabIndex = on ? 0 : -1;
    $(`pane-${t}`).hidden = !on;
  }
}
for (const t of ['routes', 'directions', 'landmarks']) $(`tab-${t}`).addEventListener('click', () => showTab(t));
document.querySelector('.tabs').addEventListener('keydown', (e) => {
  const order = ['routes', 'directions', 'landmarks'];
  const i = order.findIndex((t) => $(`tab-${t}`).getAttribute('aria-selected') === 'true');
  const n = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
  if (n) { const next = order[(i + n + 3) % 3]; showTab(next); $(`tab-${next}`).focus(); }
});

// ------------------------------------------------------------------ routing
let reqId = 0;
async function requestRoute() {
  if (!state.origin || !state.dest || !meta.overlay) return;
  const my = ++reqId;
  document.body.classList.add('loading');
  const body = {
    campus, origin: state.origin, destination: state.dest,
    depart: `${Math.floor(state.depart)}:${String(Math.round((state.depart % 1) * 60)).padStart(2, '0')}`,
    profile: {
      mode: state.mode, max_extra_pct: state.extra, max_grade_pct: state.grade,
      avoid_stairs: state.avoidStairs, avoid_raised_kerbs: state.avoidKerbs,
      avoid_rough: state.avoidRough, min_width_m: state.minWidth ? 0.9 : 0,
    },
  };
  try {
    const r = await fetch('/api/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await r.json();
    if (my !== reqId) return;
    if (!r.ok) {
      const msg = typeof data.detail === 'string' ? data.detail : 'Could not find a route.';
      toast(msg, 9000); announce(msg);
      state.routes = []; smap.clearRoutes(); renderCards(); directions.setRoute([]);
      return;
    }
    state.routes = data.routes;
    state.budget = data.budget_s;
    selectRoute(state.routes.some((x) => x.id === state.selected) ? state.selected : data.recommended, true);
  } catch (e) {
    toast('Routing server unavailable.');
  } finally {
    if (my === reqId) document.body.classList.remove('loading');
  }
}

function selectRoute(id, fit = false) {
  state.selected = id;
  const r = state.routes.find((x) => x.id === id);
  if (!r) return;
  smap.showRoutes(state.routes, id, fit);
  renderCards();
  $('profile').hidden = !$('show-profile').checked;
  drawProfile($('profile-svg'), $('profile-desc'), r.elevation_profile, r.summary);
  directions.setRoute(r.steps);
  const s = r.summary;
  announce(`${r.label} route: ${fmtDur(s.duration_s)}, ${fmtDist(s.distance_m)}, ${s.shade_pct ?? '?'} percent shade.`);
  loadLandmarks(r);
}

function chips(s) {
  const out = [];
  const chip = (text, cls = '') => out.push(`<span class="chip ${cls}">${text}</span>`);
  chip(`${s.shade_pct == null ? 'Unknown' : `${Math.round(s.shade_pct)}%`} shade`, 'shade');
  chip(`${fmtDur(s.sun_exposure_s)} in sun`, 'sun');
  chip(`Climb ${Math.round(s.elevation_gain_m)} m, descend ${Math.round(s.elevation_loss_m)} m`);
  const maxG = Math.max(s.max_uphill_pct, s.max_downhill_pct);
  chip(`Steepest ${maxG.toFixed(1)}%`, maxG > 8.33 ? 'warn' : maxG > 5 ? 'caution' : '');
  if (s.stairs) chip(`${s.stairs} staircase${s.stairs > 1 ? 's' : ''}${s.steps_total ? ` (${s.steps_total} steps)` : ''}`, 'warn');
  else chip('Step-free', 'ok');
  if (s.raised_kerbs) chip(`${s.raised_kerbs} raised curb${s.raised_kerbs > 1 ? 's' : ''}`, 'warn');
  if (s.unknown_kerbs) chip(`${s.unknown_kerbs} unmapped curb${s.unknown_kerbs > 1 ? 's' : ''}`, 'caution');
  if (s.rough_surface_m) chip(`${fmtDist(s.rough_surface_m)} rough surface`, 'caution');
  if (s.steep_m) chip(`${fmtDist(s.steep_m)} steeper than 5%`, 'caution');
  return out.join('');
}

function renderCards() {
  const box = $('route-cards');
  $('routes-empty').hidden = state.routes.length > 0;
  box.innerHTML = '';
  for (const r of state.routes) {
    const s = r.summary;
    const extra = s.extra_time_s > 20 ? `+${fmtDur(s.extra_time_s)} vs fastest` : s.is_fastest ? 'Fastest' : 'Same time as fastest';
    const tags = [s.is_fastest && r.id !== 'fastest' ? 'also fastest' : '', s.is_max_shade && r.id !== 'max_shade' ? 'most shade' : ''].filter(Boolean);
    const btn = document.createElement('button');
    btn.className = 'route-card';
    btn.setAttribute('aria-pressed', String(r.id === state.selected));
    btn.innerHTML = `
      <div class="rc-head">
        <span class="rc-label">${esc(r.label)}${tags.length ? ` <em>· ${tags.join(' · ')}</em>` : ''}</span>
        <span class="rc-time">${fmtDur(s.duration_s)}</span>
      </div>
      <div class="rc-sub">${fmtDist(s.distance_m)} · ${extra}${s.sun_saved_s > 20 ? ` · ${fmtDur(s.sun_saved_s)} less sun` : ''}</div>
      <div class="chips">${chips(s)}</div>`;
    btn.addEventListener('click', () => selectRoute(r.id));
    box.appendChild(btn);
  }
  if (state.routes.length) {
    const note = document.createElement('p');
    note.className = 'small';
    note.textContent = `Your time budget: up to ${fmtDur(state.budget)} (fastest + ${state.extra}%). Shade is modelled for ${fmtClock(state.depart)} onward, as you walk.`;
    box.appendChild(note);
  }
}

// ------------------------------------------------------------------ landmarks (Wikipedia / Wikimedia Commons photos, free)
async function loadLandmarks(route) {
  const box = $('landmark-cards');
  box.innerHTML = '';
  $('landmarks-empty').textContent = 'Looking for landmarks along your route…';
  const coords = route.geojson.features.flatMap((f) => f.geometry.coordinates);
  const res = await (await fetch('/api/landmarks', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ coordinates: coords, steps: route.steps.map((s) => s.location) }),
  })).json();
  if (state.selected !== route.id) return;
  state.landmarks = res.landmarks || [];
  $('landmarks-empty').hidden = state.landmarks.length > 0;
  $('landmarks-empty').textContent = res.error ? 'Landmark photos are unavailable right now.' : 'No major landmarks near this route.';
  directions.setLandmarks(state.landmarks);
  smap.showLandmarks(state.landmarks, (lm) => { showTab('landmarks'); smap.flyTo(lm.location); document.getElementById(`lm-${lm.id}`)?.focus(); });
  for (const lm of state.landmarks) {
    const step = route.steps[lm.step_index];
    const card = document.createElement('article');
    card.className = 'lm-card';
    card.innerHTML = `
      <button class="lm-photo" id="lm-${esc(lm.id)}" aria-label="Show ${esc(lm.name)} on the map">
        <img src="${esc(lm.photo.url)}" alt="Photo of ${esc(lm.name)}" loading="lazy">
      </button>
      <div class="lm-body">
        <h3>${esc(lm.name)}</h3>
        <p class="small">${esc(lm.type || 'Landmark')} · ${fmtDist(lm.along_m)} along route${lm.off_route_m > 15 ? `, ${fmtDist(lm.off_route_m)} to the side` : ''}</p>
        ${step ? `<p class="small">Near: <em>${esc(step.text)}</em></p>` : ''}
        <p class="attr">Photo: <a href="${esc(lm.photo.credit_url)}" target="_blank" rel="noopener">${esc(lm.photo.credit)}</a> · <a href="${esc(lm.link)}" target="_blank" rel="noopener">Read about it</a></p>
      </div>`;
    card.querySelector('.lm-photo').addEventListener('click', () => smap.flyTo(lm.location));
    box.appendChild(card);
  }
}

// ------------------------------------------------------------------ URL state (shareable links)
function saveHash() {
  const p = new URLSearchParams();
  if (state.origin) p.set('o', state.origin.map((v) => v.toFixed(6)).join(','));
  if (state.dest) p.set('d', state.dest.map((v) => v.toFixed(6)).join(','));
  p.set('c', campus);
  p.set('t', state.depart); p.set('m', state.mode); p.set('x', state.extra);
  if (state.grade != null) p.set('g', state.grade);
  p.set('f', [state.avoidStairs, state.avoidKerbs, state.avoidRough, state.minWidth].map(Number).join(''));
  p.set('v', smap.base); if (smap.is3D) p.set('3d', '1');
  history.replaceState(null, '', `#${p}`);
}
function loadHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.get('m') && modes[p.get('m')]) applyModeDefaults(p.get('m'));
  if (p.has('t')) state.depart = Math.min(+dep.max, Math.max(+dep.min, +p.get('t')));
  if (p.has('x')) state.extra = +p.get('x');
  if (p.has('g')) state.grade = +p.get('g');
  if (p.has('f')) [state.avoidStairs, state.avoidKerbs, state.avoidRough, state.minWidth] = [...p.get('f')].map((c) => c === '1');
  syncControls();
  if (p.get('v') === 'satellite') document.querySelector('[data-base="satellite"]').click();
  if (p.get('3d') === '1') $('toggle-3d').click();
  // shared start/end points only make sense on the campus the link was made for
  const sameCampus = !p.get('c') || p.get('c') === campus;
  const ll = (k) => (sameCampus && p.get(k) ? p.get(k).split(',').map(Number) : null);
  if (ll('o')) { state.origin = ll('o'); smap.setPoint('start', state.origin); $('from').value = 'Shared start'; }
  if (ll('d')) { state.dest = ll('d'); smap.setPoint('end', state.dest); $('to').value = 'Shared destination'; }
  requestRoute();
}

await smap.ready;
applyModeDefaults('walk');
loadHash();
window.shadeRouter = { state, smap, directions }; // handy for debugging in the console
