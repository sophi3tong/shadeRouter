// Elevation profile coloured by shade, with grade read-out.
const NS = 'http://www.w3.org/2000/svg';

function sunColor(s) {
  if (s == null) return '#9ca3af';
  const stops = [[0, [33, 102, 172]], [0.35, [103, 169, 207]], [0.6, [244, 162, 89]], [1, [215, 48, 31]]];
  for (let i = 0; i < stops.length - 1; i++) {
    const [a, ca] = stops[i]; const [b, cb] = stops[i + 1];
    if (s <= b) {
      const f = (s - a) / (b - a);
      return `rgb(${ca.map((c, k) => Math.round(c + (cb[k] - c) * f)).join(',')})`;
    }
  }
  return 'rgb(215,48,31)';
}

export function drawProfile(svg, desc, pts, summary) {
  svg.innerHTML = '';
  const valid = pts.filter((p) => p[1] != null);
  if (valid.length < 2) { desc.textContent = 'No elevation data for this route.'; return; }
  const W = 320; const H = 110; const pad = { l: 34, r: 6, t: 8, b: 18 };
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const maxD = pts[pts.length - 1][0] || 1;
  let lo = Math.min(...valid.map((p) => p[1])); let hi = Math.max(...valid.map((p) => p[1]));
  if (hi - lo < 4) { const mid = (hi + lo) / 2; lo = mid - 2; hi = mid + 2; }
  const x = (d) => pad.l + (d / maxD) * (W - pad.l - pad.r);
  const y = (z) => pad.t + (1 - (z - lo) / (hi - lo)) * (H - pad.t - pad.b);
  for (let i = 1; i < pts.length; i++) {
    const [d0, z0] = pts[i - 1]; const [d1, z1, sun] = pts[i];
    if (z0 == null || z1 == null) continue;
    const poly = document.createElementNS(NS, 'polygon');
    poly.setAttribute('points', `${x(d0)},${y(z0)} ${x(d1)},${y(z1)} ${x(d1)},${H - pad.b} ${x(d0)},${H - pad.b}`);
    poly.setAttribute('fill', sunColor(sun));
    const grade = d1 > d0 ? ((z1 - z0) / (d1 - d0)) * 100 : 0;
    const t = document.createElementNS(NS, 'title');
    t.textContent = `${Math.round(d0)}–${Math.round(d1)} m · grade ${grade.toFixed(1)}% · ${sun == null ? 'shade unknown' : `${Math.round((1 - sun) * 100)}% shade`}`;
    poly.appendChild(t);
    svg.appendChild(poly);
  }
  const line = document.createElementNS(NS, 'polyline');
  line.setAttribute('points', valid.map((p) => `${x(p[0])},${y(p[1])}`).join(' '));
  line.setAttribute('fill', 'none'); line.setAttribute('stroke', '#111827'); line.setAttribute('stroke-width', '1.5');
  svg.appendChild(line);
  const label = (txt, lx, ly, anchor = 'start') => {
    const t = document.createElementNS(NS, 'text');
    t.setAttribute('x', lx); t.setAttribute('y', ly); t.setAttribute('font-size', '9'); t.setAttribute('text-anchor', anchor); t.setAttribute('fill', '#374151');
    t.textContent = txt; svg.appendChild(t);
  };
  label(`${Math.round(hi)} m`, 2, pad.t + 6);
  label(`${Math.round(lo)} m`, 2, H - pad.b);
  label('0', pad.l, H - 4);
  label(`${Math.round(maxD)} m`, W - pad.r, H - 4, 'end');
  desc.textContent = `Climb ${summary.elevation_gain_m} m, descend ${summary.elevation_loss_m} m. Steepest uphill ${summary.max_uphill_pct}%, steepest downhill ${summary.max_downhill_pct}%.`;
}
