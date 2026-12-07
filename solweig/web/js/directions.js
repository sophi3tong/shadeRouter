// Directions list + spoken directions (Web Speech API) + optional GPS-triggered announcements.

const ICONS = {
  depart: '⬆', arrive: '⚑', continue: '⬆', stairs: '🪜', crossing: '🚸',
  left: '⬅', right: '➡', 'slight left': '↖', 'slight right': '↗', 'sharp left': '↙', 'sharp right': '↘', 'u-turn': '↩',
};
const NOTE_ICON = { shade: '☂', slope: '⛰', surface: '▦', kerb: '⚠', access: '✋', landmark: '📷' };

export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function fmtDist(m) {
  return m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 10) * 10 || Math.round(m)} m`;
}
export function fmtDur(s) {
  const m = Math.round(s / 60);
  return m < 1 ? '<1 min' : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

function distM(a, b) {
  const k = Math.cos((a[1] * Math.PI) / 180);
  return Math.hypot((a[0] - b[0]) * 111320 * k, (a[1] - b[1]) * 110540);
}

export class Directions {
  constructor({ list, play, prev, next, rate, voice, gps, onFocus, onStatus, onPosition, streetview }) {
    Object.assign(this, { list, play, rate, voiceSel: voice, gps, onFocus, onStatus, onPosition, streetview });
    this.steps = [];
    this.landmarksByStep = {};
    this.current = -1;
    this.reading = false;
    this.synth = window.speechSynthesis;
    play.addEventListener('click', () => (this.reading ? this.stop() : this.readAll()));
    prev.addEventListener('click', () => this.go(Math.max(0, this.current - 1), true));
    next.addEventListener('click', () => this.go(Math.min(this.steps.length - 1, this.current + 1), true));
    gps.addEventListener('change', () => (gps.checked ? this.startGps() : this.stopGps()));
    if (!this.synth) {
      play.disabled = true;
      play.textContent = 'Speech not supported';
    } else {
      const loadVoices = () => {
        const voices = this.synth.getVoices().filter((v) => v.lang.startsWith(document.documentElement.lang || 'en'));
        this.voiceSel.innerHTML = '<option value="">Default voice</option>' +
          voices.map((v) => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
      };
      loadVoices();
      this.synth.onvoiceschanged = loadVoices;
    }
  }

  setRoute(steps) {
    this.stop();
    this.steps = steps;
    this.current = -1;
    this.landmarksByStep = {};
    this.render();
  }

  setLandmarks(landmarks) {
    this.landmarksByStep = {};
    for (const lm of landmarks) {
      if (lm.step_index == null) continue;
      (this.landmarksByStep[lm.step_index] ||= []).push(lm);
    }
    this.render();
  }

  render() {
    this.list.innerHTML = '';
    this.steps.forEach((s, i) => {
      const li = document.createElement('li');
      li.className = 'step' + (i === this.current ? ' active' : '');
      li.dataset.index = i;
      const icon = ICONS[s.type === 'turn' ? s.modifier : s.type] || ICONS[s.modifier] || '•';
      const lms = this.landmarksByStep[i] || [];
      const notes = [
        ...s.notes.map((n) => `<li class="note note-${n.kind}"><span aria-hidden="true">${NOTE_ICON[n.kind] || '•'}</span> ${esc(n.text)}</li>`),
        ...lms.map((lm) => `<li class="note note-landmark"><img src="${esc(lm.photo.url)}" alt="" loading="lazy"> Look for <strong>${esc(lm.name)}</strong></li>`),
      ].join('');
      const sv = this.streetview && s.type !== 'arrive'
        ? `<img class="sv" loading="lazy" alt="Street-level photo (Mapillary) looking the way you should go" src="/api/streetview?lat=${s.location[1]}&lon=${s.location[0]}&heading=${s.bearing_after}" onerror="this.remove()">`
        : '';
      li.innerHTML = `
        <button class="step-btn" aria-current="${i === this.current ? 'step' : 'false'}">
          <span class="step-icon" aria-hidden="true">${icon}</span>
          <span class="step-body">
            <span class="step-text">${esc(s.text)}</span>
            ${s.distance_m ? `<span class="step-meta">${fmtDist(s.distance_m)} · ${fmtDur(s.duration_s)}</span>` : ''}
          </span>
        </button>
        ${notes ? `<ul class="notes">${notes}</ul>` : ''}
        ${sv}`;
      li.querySelector('.step-btn').addEventListener('click', () => this.go(i, true));
      this.list.appendChild(li);
    });
  }

  speechFor(i) {
    const s = this.steps[i];
    const lms = (this.landmarksByStep[i] || []).map((l) => `Look for ${l.name}.`).join(' ');
    return `Step ${i + 1}. ${s.speech} ${lms}`;
  }

  go(i, speak) {
    if (i < 0 || i >= this.steps.length) return;
    this.current = i;
    [...this.list.children].forEach((li, j) => {
      li.classList.toggle('active', j === i);
      li.querySelector('.step-btn').setAttribute('aria-current', j === i ? 'step' : 'false');
    });
    this.list.children[i]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    this.onFocus?.(this.steps[i]);
    if (speak) this.say(this.speechFor(i));
  }

  say(text, onend) {
    if (!this.synth) return;
    this.synth.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.rate = parseFloat(this.rate.value);
    const v = this.synth.getVoices().find((x) => x.name === this.voiceSel.value);
    if (v) u.voice = v;
    u.onend = onend || null;
    this.synth.speak(u);
    this.onStatus?.(text);
  }

  readAll() {
    if (!this.steps.length) return;
    this.reading = true;
    this.play.textContent = '⏸ Pause';
    const start = this.current < 0 || this.current >= this.steps.length - 1 ? 0 : this.current;
    const step = (i) => {
      if (!this.reading || i >= this.steps.length) { this.stop(); return; }
      this.go(i, false);
      this.say(this.speechFor(i), () => setTimeout(() => step(i + 1), 500));
    };
    step(start);
  }

  stop() {
    this.reading = false;
    this.synth?.cancel();
    this.play.textContent = '▶ Read aloud';
  }

  // Speak the next instruction when the walker gets within 25 m of it.
  startGps() {
    if (!navigator.geolocation) { this.gps.checked = false; this.onStatus?.('Location is not available in this browser.'); return; }
    this.announced = new Set();
    this.watch = navigator.geolocation.watchPosition((pos) => {
      const here = [pos.coords.longitude, pos.coords.latitude];
      this.onPosition?.(here);
      for (let i = Math.max(0, this.current); i < this.steps.length; i++) {
        if (!this.announced.has(i) && distM(here, this.steps[i].location) < 25) {
          this.announced.add(i);
          this.go(i, true);
          break;
        }
      }
    }, (err) => { this.onStatus?.(`Location error: ${err.message}`); this.gps.checked = false; },
    { enableHighAccuracy: true, maximumAge: 2000 });
    this.say('GPS directions on. I will read each step as you reach it.');
  }

  stopGps() {
    if (this.watch != null) navigator.geolocation.clearWatch(this.watch);
    this.watch = null;
  }
}
