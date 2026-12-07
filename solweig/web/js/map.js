// Map views (Map / Satellite / 3D), camera controls, shade overlay and route drawing.
/* global maplibregl */

const REDUCED_MOTION = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export const SUN_COLOR = ['interpolate', ['linear'], ['coalesce', ['get', 'sun'], 0.5],
  0, '#2166ac', 0.35, '#67a9cf', 0.6, '#f4a259', 1, '#d7301f'];

function baseStyle() {
  return {
    version: 8,
    glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: {
      osm: {
        type: 'raster', tileSize: 256, maxzoom: 19,
        tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
        attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      },
      sat: {
        type: 'raster', tileSize: 256, maxzoom: 19,
        tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
        attribution: 'Imagery © Esri, Maxar, Earthstar Geographics',
      },
      satroads: {
        type: 'raster', tileSize: 256, maxzoom: 19,
        tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}'],
      },
      satlabels: {
        type: 'raster', tileSize: 256, maxzoom: 19,
        tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}'],
      },
      omt: { type: 'vector', url: 'https://tiles.openfreemap.org/planet' },
      terrain: {
        type: 'raster-dem', tileSize: 256, maxzoom: 15, encoding: 'terrarium',
        tiles: ['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'],
        attribution: 'Terrain: Mapzen / AWS Open Data',
      },
    },
    layers: [
      { id: 'bg', type: 'background', paint: { 'background-color': '#eef0ea' } },
      { id: 'osm', type: 'raster', source: 'osm' },
      { id: 'sat', type: 'raster', source: 'sat', layout: { visibility: 'none' } },
      { id: 'sat-roads', type: 'raster', source: 'satroads', layout: { visibility: 'none' }, paint: { 'raster-opacity': 0.8 } },
      { id: 'sat-labels', type: 'raster', source: 'satlabels', layout: { visibility: 'none' } },
    ],
    sky: {
      'sky-color': '#9cc9f5', 'horizon-color': '#e8f1fb', 'fog-color': '#ffffff',
      'sky-horizon-blend': 0.5, 'horizon-fog-blend': 0.6, 'fog-ground-blend': 0.8,
    },
  };
}

export class ShadeMap {
  constructor(container, meta, handlers) {
    this.meta = meta;
    this.handlers = handlers;
    this.is3D = false;
    this.base = 'map';
    this.orbiting = false;
    this.landmarkMarkers = [];
    this.map = new maplibregl.Map({
      container,
      style: baseStyle(),
      center: meta.center,
      zoom: 15.5,
      maxPitch: 80,
      attributionControl: { compact: false },
      dragRotate: true,
      touchPitch: true,
    });
    this.map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-right');
    // 'style.load' (not 'load'): 'load' waits for basemap tiles, so one failing tile
    // server would otherwise keep the whole app from starting.
    this.ready = new Promise((res) => this.map.once('style.load', () => { this._init(); res(); }));
    this.map.on('click', (e) => {
      const hit = this.map.getLayer('alts') && this.map.queryRenderedFeatures(e.point, { layers: ['alts', 'step-pts'] }).length;
      if (!hit) handlers.onMapClick?.([e.lngLat.lng, e.lngLat.lat]);
    });
    for (const ev of ['mousedown', 'touchstart', 'wheel']) {
      this.map.on(ev, () => { if (this.orbiting) this.stopOrbit(); });
    }
  }

  _init() {
    const m = this.map;
    this._addShade(this.meta.overlay);
    // Model extent outline so users know where shade data exists
    m.addSource('extent', { type: 'geojson', data: this._extent(this.meta.overlay) });
    m.addLayer({ id: 'extent', type: 'line', source: 'extent', paint: { 'line-color': '#334', 'line-width': 1.5, 'line-dasharray': [3, 2], 'line-opacity': 0.6 } });

    m.addLayer({
      id: 'buildings-3d', type: 'fill-extrusion', source: 'omt', 'source-layer': 'building', minzoom: 14,
      layout: { visibility: 'none' },
      paint: {
        'fill-extrusion-color': ['interpolate', ['linear'], ['coalesce', ['get', 'render_height'], 8], 0, '#e4ded4', 60, '#c9c2b8', 150, '#b0a89f'],
        'fill-extrusion-height': ['coalesce', ['get', 'render_height'], 8],
        'fill-extrusion-base': ['coalesce', ['get', 'render_min_height'], 0],
        'fill-extrusion-opacity': 0.82,
      },
    });

    const empty = { type: 'FeatureCollection', features: [] };
    m.addSource('alts', { type: 'geojson', data: empty });
    m.addSource('route', { type: 'geojson', data: empty, lineMetrics: true });
    m.addSource('step-pts', { type: 'geojson', data: empty });
    m.addLayer({ id: 'alts-casing', type: 'line', source: 'alts', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#ffffff', 'line-width': 9, 'line-opacity': 0.9 } });
    m.addLayer({ id: 'alts', type: 'line', source: 'alts', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#8b95a7', 'line-width': 5 } });
    m.addLayer({ id: 'route-steep', type: 'line', source: 'route', filter: ['==', ['get', 'steep'], true], layout: { 'line-cap': 'round' }, paint: { 'line-color': '#e11d48', 'line-width': 15, 'line-opacity': 0.55 } });
    m.addLayer({ id: 'route-casing', type: 'line', source: 'route', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#ffffff', 'line-width': 11 } });
    m.addLayer({ id: 'route', type: 'line', source: 'route', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': SUN_COLOR, 'line-width': 7 } });
    m.addLayer({ id: 'route-stairs', type: 'line', source: 'route', filter: ['==', ['get', 'steps'], true], paint: { 'line-color': '#4c1d95', 'line-width': 7, 'line-dasharray': [0.6, 0.6] } });
    m.addLayer({ id: 'step-pts', type: 'circle', source: 'step-pts', paint: {
      'circle-radius': ['case', ['boolean', ['get', 'active'], false], 9, 5],
      'circle-color': ['case', ['boolean', ['get', 'active'], false], '#111827', '#ffffff'],
      'circle-stroke-color': '#111827', 'circle-stroke-width': 2,
    } });

    m.on('click', 'alts', (e) => { e.preventDefault?.(); this.handlers.onAltClick?.(e.features[0].properties.routeId); });
    m.on('click', 'step-pts', (e) => this.handlers.onStepClick?.(e.features[0].properties.index));
    for (const l of ['alts', 'step-pts']) {
      m.on('mouseenter', l, () => { m.getCanvas().style.cursor = 'pointer'; });
      m.on('mouseleave', l, () => { m.getCanvas().style.cursor = ''; });
    }
    this.startMarker = this._pin('A', 'start', 'Start');
    this.endMarker = this._pin('B', 'end', 'Destination');
  }

  // Lettered markers (A = start, B = destination) instead of pin icons
  _pin(letter, which, label) {
    const el = document.createElement('div');
    el.className = `pt-marker pt-${which}`;
    el.textContent = letter;
    el.setAttribute('aria-label', `${label} marker, draggable`);
    const mk = new maplibregl.Marker({ element: el, draggable: true });
    mk.on('dragend', () => { const p = mk.getLngLat(); this.handlers.onPinDrag?.(which, [p.lng, p.lat]); });
    return mk;
  }

  setPoint(which, lngLat) {
    const mk = which === 'start' ? this.startMarker : this.endMarker;
    if (!lngLat) { mk.remove(); return; }
    mk.setLngLat(lngLat).addTo(this.map);
  }

  // ---------- campus switching
  _extent(ov) {
    if (!ov) return { type: 'FeatureCollection', features: [] };
    const c = ov.coordinates;
    return { type: 'Feature', geometry: { type: 'Polygon', coordinates: [[...c, c[0]]] } };
  }

  // The shade image layer is (re)created per campus; a campus without data simply has none.
  _addShade(ov) {
    const m = this.map;
    if (m.getLayer('shade')) m.removeLayer('shade');
    if (m.getSource('shade')) m.removeSource('shade');
    this._hour = null;
    if (!ov) return;
    this._hour = ov.hours[0];
    m.addSource('shade', { type: 'image', url: ov.url.replace('{HH}', String(ov.hours[0]).padStart(2, '0')), coordinates: ov.coordinates });
    const before = m.getLayer('extent') ? 'extent' : undefined;
    m.addLayer({ id: 'shade', type: 'raster', source: 'shade', paint: { 'raster-opacity': this._opacity ?? 0.8, 'raster-fade-duration': 0, 'raster-resampling': 'nearest' },
      layout: { visibility: this._shadeVisible === false ? 'none' : 'visible' } }, before);
  }

  setCampus(meta) {
    this.meta = meta;
    this._addShade(meta.overlay);
    this.map.getSource('extent')?.setData(this._extent(meta.overlay));
    this.clearRoutes();
    this.showLandmarks([], () => {});
    this.setPoint('start', null); this.setPoint('end', null);
    this.map.jumpTo({ center: meta.center, zoom: 15, bearing: this.is3D ? this.map.getBearing() : 0 });
  }

  // ---------- views
  setBase(base) {
    this.base = base;
    const sat = base === 'satellite';
    const vis = (id, on) => this.map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
    vis('osm', !sat); vis('sat', sat); vis('sat-roads', sat); vis('sat-labels', sat);
    this.map.setPaintProperty('buildings-3d', 'fill-extrusion-opacity', sat ? 0.6 : 0.82);
  }

  set3D(on) {
    this.is3D = on;
    const m = this.map;
    m.setLayoutProperty('buildings-3d', 'visibility', on ? 'visible' : 'none');
    try { m.setTerrain(on ? { source: 'terrain', exaggeration: 1.0 } : null); } catch (e) { console.warn('terrain', e); }
    m.easeTo({ pitch: on ? 62 : 0, bearing: on ? (m.getBearing() || -25) : 0, duration: REDUCED_MOTION ? 0 : 900 });
  }

  camera(action) {
    const m = this.map;
    const d = REDUCED_MOTION ? 0 : 500;
    if (action === 'zoomin') m.easeTo({ zoom: m.getZoom() + 1, duration: d });
    if (action === 'zoomout') m.easeTo({ zoom: m.getZoom() - 1, duration: d });
    if (action === 'north') m.easeTo({ bearing: 0, duration: d });
    if (action === 'rotl') m.easeTo({ bearing: m.getBearing() - 45, duration: d });
    if (action === 'rotr') m.easeTo({ bearing: m.getBearing() + 45, duration: d });
    if (action === 'tiltup') m.easeTo({ pitch: Math.min(80, m.getPitch() + 15), duration: d });
    if (action === 'tiltdn') m.easeTo({ pitch: Math.max(0, m.getPitch() - 15), duration: d });
    if (action === 'fit') this.fitRoute();
    if (action === 'orbit') return this.orbiting ? this.stopOrbit() : this.startOrbit();
    return null;
  }

  startOrbit() {
    if (!this.routeBounds) return false;
    this.orbiting = true;
    const m = this.map;
    m.easeTo({ center: this.routeBounds.getCenter(), pitch: Math.max(m.getPitch(), 55), duration: REDUCED_MOTION ? 0 : 600 });
    if (REDUCED_MOTION) { m.rotateTo(m.getBearing() + 90); this.orbiting = false; return false; }
    const tick = () => {
      if (!this.orbiting) return;
      m.setBearing((m.getBearing() + 0.25) % 360);
      this._orbitRaf = requestAnimationFrame(tick);
    };
    setTimeout(tick, 650);
    return true;
  }

  stopOrbit() {
    this.orbiting = false;
    cancelAnimationFrame(this._orbitRaf);
    this.handlers.onOrbitStop?.();
    return false;
  }

  // ---------- shade overlay
  setShadeHour(hour) {
    const ov = this.meta.overlay;
    if (!ov) return null;
    const nearest = ov.hours.reduce((a, b) => (Math.abs(b - hour) < Math.abs(a - hour) ? b : a));
    if (nearest === this._hour) return nearest;
    this._hour = nearest;
    this.map.getSource('shade')?.updateImage({ url: ov.url.replace('{HH}', String(nearest).padStart(2, '0')), coordinates: ov.coordinates });
    return nearest;
  }

  setShadeVisible(on) {
    this._shadeVisible = on;
    if (this.map.getLayer('shade')) this.map.setLayoutProperty('shade', 'visibility', on ? 'visible' : 'none');
  }

  setShadeOpacity(v) {
    this._opacity = v;
    if (this.map.getLayer('shade')) this.map.setPaintProperty('shade', 'raster-opacity', v);
  }

  // ---------- routes
  showRoutes(routes, selectedId, fit = true) {
    const sel = routes.find((r) => r.id === selectedId) || routes[0];
    const alts = routes.filter((r) => r !== sel).flatMap((r) => r.geojson.features.map((f) => ({ ...f, properties: { ...f.properties, routeId: r.id } })));
    this.map.getSource('alts').setData({ type: 'FeatureCollection', features: alts });
    this.map.getSource('route').setData(sel.geojson);
    this.showSteps(sel.steps, -1);
    const b = new maplibregl.LngLatBounds();
    for (const r of routes) for (const f of r.geojson.features) for (const c of f.geometry.coordinates) b.extend(c);
    this.routeBounds = b;
    if (fit) this.fitRoute();
  }

  clearRoutes() {
    const empty = { type: 'FeatureCollection', features: [] };
    for (const s of ['alts', 'route', 'step-pts']) this.map.getSource(s)?.setData(empty);
    this.routeBounds = null;
  }

  fitRoute() {
    if (!this.routeBounds) return;
    const panel = document.getElementById('panel');
    const left = window.innerWidth > 800 ? panel.offsetWidth + 40 : 40;
    const bottom = window.innerWidth > 800 ? 110 : Math.min(window.innerHeight * 0.45, 360);
    this.map.fitBounds(this.routeBounds, { padding: { top: 70, bottom, left, right: 80 }, duration: REDUCED_MOTION ? 0 : 800, pitch: this.is3D ? 55 : 0, maxZoom: 18 });
  }

  showSteps(steps, activeIndex) {
    this._steps = steps;
    this.map.getSource('step-pts')?.setData({
      type: 'FeatureCollection',
      features: steps.map((s) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: s.location }, properties: { index: s.index, active: s.index === activeIndex } })),
    });
  }

  focusStep(step) {
    this.showSteps(this._steps || [], step.index);
    this.map.flyTo({
      center: step.location, zoom: 18,
      bearing: this.is3D ? step.bearing_after : this.map.getBearing(),
      pitch: this.is3D ? 60 : this.map.getPitch(),
      duration: REDUCED_MOTION ? 0 : 1200, essential: true,
    });
  }

  // ---------- landmarks
  showLandmarks(list, onClick) {
    this.landmarkMarkers.forEach((m) => m.remove());
    this.landmarkMarkers = list.map((lm) => {
      const el = document.createElement('button');
      el.className = 'lm-marker';
      el.setAttribute('aria-label', `Landmark: ${lm.name}`);
      el.style.backgroundImage = `url("${encodeURI(lm.photo.url)}")`;
      el.addEventListener('click', (e) => { e.stopPropagation(); onClick(lm); });
      return new maplibregl.Marker({ element: el }).setLngLat(lm.location).addTo(this.map);
    });
  }

  flyTo(lngLat) {
    this.map.flyTo({ center: lngLat, zoom: 18, duration: REDUCED_MOTION ? 0 : 1000 });
  }

  // ---------- GPS
  setUserLocation(lngLat) {
    if (!this.userMarker) {
      const el = document.createElement('div');
      el.className = 'user-dot';
      this.userMarker = new maplibregl.Marker({ element: el });
    }
    this.userMarker.setLngLat(lngLat).addTo(this.map);
  }
}
