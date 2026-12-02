// Общее ядро для VR и ПК: API, PIN, живой поток (SSE), проекты, симуляция, запись голоса.

export const COLORS = { platform: '#a371f7', frontend: '#58a6ff', backend: '#3fb950', database: '#d29922', engine: '#f778ba',
  ai: '#ff7b72', auth: '#79c0ff', hosting: '#56d4dd', tools: '#8b949e', assets: '#e3b341', other: '#6e7681' };
export const LINK_COLORS = { http: '#58a6ff', ws: '#a371f7', sql: '#d29922', queue: '#f778ba', sdk: '#3fb950', file: '#8b949e', cdn: '#56d4dd' };
export const SEV = { critical: { color: '#ff4d4f', label: 'КРИТИЧНО', icon: '⛔' }, high: { color: '#ff7b72', label: 'ВЫСОКИЙ', icon: '🔴' },
  medium: { color: '#d29922', label: 'СРЕДНИЙ', icon: '🟠' }, low: { color: '#8b949e', label: 'НИЗКИЙ', icon: '⚪' } };
export const METHOD_COLORS = { GET: '#3fb950', POST: '#58a6ff', PUT: '#d29922', PATCH: '#e3b341', DELETE: '#ff7b72', WS: '#a371f7' };
export const KIND = { start: ['#58a6ff', '▶'], info: ['#8b949e', '·'], text: ['#e6edf3', '💬'], tool: ['#d2a8ff', '🔧'],
  think: ['#6e7681', '…'], error: ['#ff7b72', '⚠'], done: ['#3fb950', '✓'] };

// ---------------- события ----------------
const listeners = {};
export const on = (evt, fn) => { (listeners[evt] ||= []).push(fn); };
export const emit = (evt, ...a) => (listeners[evt] || []).forEach(fn => { try { fn(...a); } catch (e) { console.error(evt, e); } });

export const state = {
  pin: localStorage.getItem('vrsb-pin') || '',
  clientId: Math.random().toString(36).slice(2),
  info: null, projects: [], current: null, project: null,
  activity: [], busy: null, connected: false,
};

// ---------------- API ----------------
export async function api(path, body, method) {
  const r = await fetch(path, {
    method: method || (body !== undefined ? 'POST' : 'GET'),
    headers: { ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), 'x-pin': state.pin, 'x-client': state.clientId },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json().catch(() => ({})) : await r.text();
  if (r.status === 401) { emit('needPin'); throw new Error('Нужен PIN'); }
  if (!r.ok) throw new Error(data?.error || data || `HTTP ${r.status}`);
  return data;
}
export async function submitPin(pin) {
  const r = await fetch('/api/auth', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pin }) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'Неверный PIN');
  state.pin = pin; localStorage.setItem('vrsb-pin', pin);
}

// ---------------- старт и живой поток ----------------
export async function start() {
  state.info = await api('/api/info');
  emit('info', state.info);
  await refreshProjects();
  connect();
}
let es = null;
function connect() {
  es?.close();
  es = new EventSource(`/api/events?pin=${encodeURIComponent(state.pin)}`);
  es.onopen = () => { state.connected = true; emit('connection', true); };
  es.onerror = () => { state.connected = false; emit('connection', false); };
  es.onmessage = e => {
    let m; try { m = JSON.parse(e.data); } catch { return; }
    const cur = state.current;
    switch (m.type) {
      case 'activity':
        if (m.ev.pid === cur) { state.activity.push(m.ev); if (state.activity.length > 600) state.activity.splice(0, 200); emit('activity', m.ev); }
        break;
      case 'chat':
        if (m.pid === cur && state.project && !state.project.chat.some(x => x.id === m.msg.id)) { state.project.chat.push(m.msg); emit('chat', m.msg); }
        break;
      case 'busy':
        if (m.pid === cur) { state.busy = m.busy; emit('busy', m.busy); }
        refreshProjects();
        break;
      case 'project':
        if (m.pid === cur && m.by !== state.clientId && !pendingSave) reloadProject();
        break;
      case 'projects': refreshProjects(); break;
      case 'history': if (m.pid === cur) loadHistory(); break;
      case 'current': if (m.pid !== cur) selectProject(m.pid, true); break;
    }
  };
}
let refreshT = null;
export function refreshProjects() {
  clearTimeout(refreshT);
  return new Promise(res => {
    refreshT = setTimeout(async () => {
      try {
        const r = await api('/api/projects');
        state.projects = r.projects; emit('projects', r.projects);
        if (!state.current && r.current) await selectProject(r.current, true);
      } catch {}
      res();
    }, 150);
  });
}
export async function selectProject(pid, fromServer) {
  if (!pid) return;
  state.current = pid;
  if (!fromServer) api('/api/current', { pid }).catch(() => {});
  await reloadProject(true);
  loadHistory();
  try { const a = await api(`/api/p/${pid}/activity?after=0`); state.activity = a.events; emit('activityReset', a.events); } catch {}
}
let reloading = null;
export async function reloadProject(switched) {
  const pid = state.current; if (!pid) return;
  if (reloading) return reloading;
  reloading = (async () => {
    try {
      const p = await api(`/api/p/${pid}`);
      if (p.id !== state.current) return;
      const prevWarn = new Set((state.project?.id === p.id ? state.project.board.warnings : p.board.warnings).map(w => w.id));
      state.project = p; state.busy = p.busy;
      emit('project', p, !!switched);
      emit('busy', p.busy);
      if (!switched) {
        const fresh = p.board.warnings.filter(w => !prevWarn.has(w.id));
        if (fresh.length) emit('newWarnings', fresh);
      }
    } catch (e) { emit('error', e); }
    finally { reloading = null; }
  })();
  return reloading;
}

// ---------------- действия с проектом ----------------
let saveT = null, pendingSave = false;
export function saveBoardSoon(delay = 500) {
  pendingSave = true; clearTimeout(saveT);
  saveT = setTimeout(saveBoardNow, delay);
}
export async function saveBoardNow() {
  clearTimeout(saveT);
  if (!state.project) { pendingSave = false; return; }
  try { await api(`/api/p/${state.project.id}/board`, state.project.board, 'PUT'); }
  catch (e) { emit('error', e); }
  finally { pendingSave = false; }
}
export async function sendChat(payload) {
  if (!state.project) throw new Error('Нет проекта');
  await saveBoardNow();
  return api(`/api/p/${state.project.id}/chat`, payload);
}
// ---------------- версии (Git) ----------------
state.history = { available: true, commits: [] };
let histT = null;
export function loadHistory() {
  clearTimeout(histT);
  histT = setTimeout(async () => {
    if (!state.current) return;
    try { state.history = await api(`/api/p/${state.current}/history`); emit('history', state.history); } catch {}
  }, 200);
}
export const commitVersion = message => api(`/api/p/${state.project.id}/commit`, { message });
export const restoreVersion = hash => api(`/api/p/${state.project.id}/restore`, { hash });
export const showVersion = hash => api(`/api/p/${state.project.id}/show?hash=${hash}`);
export const saveSettings = (projectsRoot, moveExisting) => api('/api/settings', { projectsRoot, moveExisting });
export const listDirs = p => api('/api/fs/dirs' + (p ? `?path=${encodeURIComponent(p)}` : ''));
export const ago = ts => { const s = (Date.now() - ts) / 1000; return s < 60 ? 'только что' : s < 3600 ? `${Math.round(s / 60)} мин назад` : s < 86400 ? `${Math.round(s / 3600)} ч назад` : new Date(ts).toLocaleString().slice(0, 17); };

export const makeSpec = () => api(`/api/p/${state.project.id}/spec`, {});
export const implement = () => api(`/api/p/${state.project.id}/implement`, {});
export const stopClaude = () => api(`/api/p/${state.project.id}/stop`, {});
export async function newProject(title = 'Новый проект') {
  const r = await api('/api/projects', { title });
  await refreshProjects();
  await selectProject(r.id, true);
  return r.id;
}

// ---------------- модель проекта ----------------
export const board = () => state.project?.board || { cards: [], links: [], setups: [], endpoints: [], warnings: [], activeSetup: 'mid' };
export const activeSetup = () => { const b = board(); return b.setups.find(s => s.id === b.activeSetup) || b.setups[1] || b.setups[0] || null; };
export function choiceFor(c) {
  const ch = activeSetup()?.choices?.[c.id];
  const unused = ch != null && /^(—|-|нет|не нужен|none|n\/a)\s*$/i.test(String(ch).trim());
  return { name: !unused && ch ? ch : c.name, unused };
}
export const cardById = id => board().cards.find(c => c.id === id);
export const cardName = id => { const c = cardById(id); return c ? choiceFor(c).name : id; };
export const warningsFor = id => board().warnings.filter(w => w.cards.includes(id));
export function linkLabel(a, b) {
  const l = board().links.find(x => (x.from === a && x.to === b) || (x.from === b && x.to === a));
  return l ? l.label || l.kind : 'вызов';
}
export function groupEndpoints() {
  const g = new Map();
  board().endpoints.forEach((e, i) => { if (!g.has(e.group)) g.set(e.group, []); g.get(e.group).push({ ...e, i }); });
  return g;
}

// ---------------- симуляция ----------------
export const LOADS = [1, 5, 20, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000];
export const sim = { running: false, loadIdx: 3, served: 0, failed: 0, lats: [] };
export function metrics() {
  const s = activeSetup(); if (!s) return null;
  const L = LOADS[sim.loadIdx], cap = Math.max(1, s.capacityRps), u = L / cap;
  const lat = s.baseLatencyMs / (1 - Math.min(u, 0.95));
  const err = u > 1 ? 1 - 1 / u : 0;
  const p = sim.lats.slice().sort((a, b) => a - b);
  return { s, L, cap, u, lat, err, p95: p.length ? p[Math.floor(p.length * 0.95)] : 0,
    status: !sim.running ? 'пауза' : u > 1 ? 'ПЕРЕГРУЗ' : u > 0.7 ? 'на пределе' : 'норма' };
}
export function randomPath() {
  const b = board();
  if (b.endpoints.length) return b.endpoints[Math.floor(Math.random() * b.endpoints.length)].flow.slice();
  if (!b.links.length) return null;
  let l = b.links[Math.floor(Math.random() * b.links.length)];
  const p = [l.from, l.to];
  for (let i = 0; i < 2; i++) {
    const next = b.links.filter(x => x.from === p[p.length - 1]);
    if (!next.length) break;
    l = next[Math.floor(Math.random() * next.length)]; p.push(l.to);
  }
  return p;
}
export function resetSim() { sim.served = 0; sim.failed = 0; sim.lats = []; }

// ---------------- голос → WAV 16 кГц ----------------
let audioCtx = null, chunks = [], recOn = false;
export const recording = () => recOn;
export async function initMic() {
  if (audioCtx) { await audioCtx.resume(); return; }
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  audioCtx = new AudioContext();
  const src = audioCtx.createMediaStreamSource(stream);
  const proc = audioCtx.createScriptProcessor(4096, 1, 1);
  const mute = audioCtx.createGain(); mute.gain.value = 0;
  proc.onaudioprocess = e => { if (recOn) chunks.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
  src.connect(proc); proc.connect(mute); mute.connect(audioCtx.destination);
}
export async function startRec() { await initMic(); chunks = []; recOn = true; emit('rec', true); }
export function stopRec() {
  recOn = false; emit('rec', false);
  const parts = chunks; chunks = [];
  const srcRate = audioCtx.sampleRate, dstRate = 16000;
  const total = parts.reduce((s, p) => s + p.length, 0);
  const all = new Float32Array(total); let off = 0;
  for (const p of parts) { all.set(p, off); off += p.length; }
  const ratio = srcRate / dstRate, n = Math.floor(total / ratio);
  const buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const str = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); str(8, 'WAVE'); str(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, dstRate, true); v.setUint32(28, dstRate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    const a = Math.floor(i * ratio), b = Math.min(total, Math.floor((i + 1) * ratio));
    let s = 0; for (let j = a; j < b; j++) s += all[j];
    const x = Math.max(-1, Math.min(1, s / Math.max(1, b - a)));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  const bytes = new Uint8Array(buf); let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return { b64: btoa(bin), seconds: n / dstRate };
}
export function beep(freq = 880, dur = 0.12, vol = 0.08) {
  try {
    const ctx = audioCtx || (beep.ctx ||= new AudioContext());
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = freq; o.type = 'sine';
    g.gain.setValueAtTime(vol, ctx.currentTime); g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + dur);
    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + dur);
  } catch {}
}

export const QUICK = ['Найди уязвимости и проблемы', 'Упрости архитектуру', 'Подготовь к нагрузке x10', 'Восстанови архитектуру из кода', 'Объясни, как всё работает'];
export const fmtTime = ts => new Date(ts).toLocaleTimeString().slice(0, 5);
