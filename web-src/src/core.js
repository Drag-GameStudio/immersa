// Общее ядро для VR и ПК: API, PIN, живой поток (SSE), проекты, симуляция, запись голоса.

export const COLORS = { platform: '#a371f7', frontend: '#58a6ff', backend: '#3fb950', database: '#d29922', engine: '#f778ba',
  ai: '#ff7b72', auth: '#79c0ff', hosting: '#56d4dd', tools: '#8b949e', assets: '#e3b341', other: '#6e7681',
  // roles of code that is not a web app
  entry: '#58a6ff', core: '#3fb950', module: '#a371f7', data: '#d29922', external: '#f778ba', config: '#8b949e', output: '#56d4dd' };
export const LINK_COLORS = { http: '#58a6ff', ws: '#a371f7', sql: '#d29922', queue: '#f778ba', sdk: '#3fb950', file: '#8b949e', cdn: '#56d4dd',
  call: '#58a6ff', event: '#f778ba', cli: '#e3b341', schedule: '#d29922' };
export const SEV = { critical: { color: '#ff4d4f', label: 'CRITICAL', icon: 'octagon' }, high: { color: '#ff7b72', label: 'HIGH', icon: 'alert' },
  medium: { color: '#d29922', label: 'MEDIUM', icon: 'alert' }, low: { color: '#8b949e', label: 'LOW', icon: 'ring' } };
export const METHOD_COLORS = { GET: '#3fb950', POST: '#58a6ff', PUT: '#d29922', PATCH: '#e3b341', DELETE: '#ff7b72', WS: '#a371f7' };
export const KIND = { start: ['#58a6ff', 'play'], info: ['#8b949e', 'dot'], text: ['#e6edf3', 'chat'], tool: ['#d2a8ff', 'wrench'],
  think: ['#6e7681', 'dot'], error: ['#ff7b72', 'alert'], done: ['#3fb950', 'check'] };

// ---------------- события ----------------
const listeners = {};
/** Подписка на событие ядра. Возвращает функцию отписки (удобно для useEffect). */
export const on = (evt, fn) => {
  (listeners[evt] ||= []).push(fn);
  return () => { listeners[evt] = (listeners[evt] || []).filter(f => f !== fn); };
};
export const emit = (evt, ...a) => (listeners[evt] || []).slice().forEach(fn => { try { fn(...a); } catch (e) { console.error(evt, e); } });

export const state = {
  pin: localStorage.getItem('vrsb-pin') || '',
  clientId: Math.random().toString(36).slice(2),
  info: null, projects: [], current: null, project: null,
  activity: [], busy: null, connected: false,
  world: localStorage.getItem('vrsb-world') || 'hub',
  settings: { voice: true, ...JSON.parse(localStorage.getItem('vrsb-settings') || '{}') },
  codemap: null, testmap: null, chatOpen: false, unread: 0, focusCard: null,
  testLive: null, // живой прогресс теста: { target, startedAt, total, phase, checks[], ended, ok, counts }
};

// ---------------- миры ----------------
export const WORLDS = [
  { id: 'hub', icon: 'home', title: 'Home', step: 0, color: '#64d2ff', hint: 'Your projects' },
  { id: 'arch', icon: '1', title: 'Architecture', step: 1, color: '#0a84ff', hint: 'What the system is made of' },
  { id: 'logic', icon: '2', title: 'Logic', step: 2, color: '#bf5af2', hint: 'How each part works, step by step' },
  { id: 'code', icon: '3', title: 'Code', step: 3, color: '#ff9f0a', hint: 'Every file and how they connect' },
  { id: 'testrun', icon: 'play', title: 'Test run', step: 4, color: '#3fb950', hint: 'Every test and what it calls', testsOnly: true, pcOnly: true },
  { id: 'tests', icon: 'check', title: 'Tests', step: 4, color: '#30d158', hint: 'The tests of the project: run them, see what they cover, let Claude write them', notWeb: true, pcOnly: true },
  { id: 'devops', icon: '4', title: 'DevOps', step: 4, color: '#30d158', hint: 'Servers, deploy, containers and tests' },
  { id: 'servers', icon: 'S', title: 'Servers', color: '#64d2ff', hint: 'All connected servers and their state', global: true, pcOnly: true },
  // opened with the button on Servers, not a tab of its own
  { id: 'optimize', icon: 'bolt', title: 'Optimize', color: '#ffd60a', hint: 'One shared database and cache for all apps on a server', global: true, pcOnly: true, nav: false },
];
// What the code IS. Immersa works on any code; the tabs that only make sense for a web app (DevOps, Servers, Optimize) are shown for web apps
// and for projects whose kind is not known yet - never for a bot, a script, a library...
export const KINDS = { web: 'Web app / API', bot: 'Bot', script: 'Script or job', cli: 'Command-line tool', lib: 'Library / package', worker: 'Worker / pipeline',
  ml: 'ML / data science', tests: 'Autotests', app: 'Desktop, mobile or game', other: 'Other' };
const WEB_ONLY = ['devops', 'servers', 'optimize'];
export const projectKind = () => state.project?.kind || '';
export const isTests = () => projectKind() === 'tests';
export const isWeb = () => { const k = projectKind(); return !k || k === 'web'; };
export const isCompiled = () => !!state.project?.meta?.compiled; // a finished program taken apart: nothing to deploy, no tests of ours
export const visibleWorlds = () => WORLDS.filter(w => (!isCompiled() || !['tests', 'testrun', 'devops'].includes(w.id)) && (isWeb() || !WEB_ONLY.includes(w.id)) && (!w.testsOnly || isTests()) && (!w.notWeb || !isWeb()));
export function setKind(k) { // the person corrects the guess: it is saved in the board and wins over any later guess
  if (!state.project || !(k in KINDS)) return;
  state.project.board.kind = k; state.project.board.kindBy = 'user'; state.project.kind = k; state.project.kindSource = 'board';
  saveBoardSoon(); emit('project', state.project, false);
  if (!visibleWorlds().some(w => w.id === state.world)) setWorld('arch');
}
// Which chat belongs to what is on screen: Architecture / Logic / Code -> architecture chat; DevOps -> DevOps chat, its Tests tab -> Tests chat; Servers / Optimize -> DevOps chat.
export const chatChannel = () => (state.world === 'devops' ? (state.devTab === 'tests' ? 'tests' : 'devops') : state.world === 'servers' || state.world === 'optimize' ? 'devops' : 'arch');
/** Opens DevOps on one of its tabs from anywhere (a chat card, a toast). */
export function openDevops(tab) { try { localStorage.setItem('vrsb-devops-tab', tab); } catch { /* private mode */ } setWorld('devops'); emit('devopsTab', tab); }
export function setDevTab(t) { if (state.devTab !== t) { state.devTab = t; emit('devTab', t); } }
export function setWorld(w) {
  if (w === state.world) return;
  if (!visibleWorlds().some(x => x.id === w)) return; // this tab does not exist for this kind of code
  const from = state.world;
  state.world = w; localStorage.setItem('vrsb-world', w);
  emit('world', w, from);
  if (w === 'code' && state.project) loadCodemap();
}
/** Компонент архитектуры в фокусе: в мирах «Логика» и «Код» подсвечиваются его модули и файлы. */
export function setFocusCard(id) { if (state.focusCard === (id || null)) return; state.focusCard = id || null; emit('focusCard', state.focusCard); }
export const modulesOfCard = id => logic().filter(m => m.card === id);
export const filesOfCard = id => [...new Set(modulesOfCard(id).flatMap(m => m.files || []))];
export function setChatOpen(v) { state.chatOpen = v; if (v) state.unread = 0; emit('chatOpen', v); }
export function setSetting(k, v) {
  state.settings[k] = v; localStorage.setItem('vrsb-settings', JSON.stringify(state.settings));
  if (k === 'voice' && !v) stopSpeak();
  emit('settings', state.settings);
}

// ---------------- API ----------------
export async function api(path, body, method) {
  const r = await fetch(path, {
    method: method || (body !== undefined ? 'POST' : 'GET'),
    headers: { ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), 'x-pin': state.pin, 'x-client': state.clientId },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json().catch(() => ({})) : await r.text();
  if (r.status === 401) { emit('needPin'); throw new Error('PIN required'); }
  if (!r.ok) throw Object.assign(new Error(data?.error || data || `HTTP ${r.status}`), { status: r.status });
  return data;
}
export async function submitPin(pin) {
  const r = await fetch('/api/auth', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pin }) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'Wrong PIN');
  state.pin = pin; localStorage.setItem('vrsb-pin', pin);
}

// ---------------- старт и живой поток ----------------
export async function start() {
  state.info = await api('/api/info');
  emit('info', state.info);
  loadKeys();
  await refreshProjects();
  connect();
}
let es = null, hadError = false, hideT = null;
// События активности приходят пачками (десятки в секунду) — перерисовываем не чаще ~8 раз в секунду.
let actT = null, actLast = null;
function emitActivitySoon(ev) {
  actLast = ev;
  if (!actT) actT = setTimeout(() => { actT = null; emit('activity', actLast); }, 120);
}
function connect() {
  es?.close();
  es = new EventSource(`/api/events?pin=${encodeURIComponent(state.pin)}`);
  es.onopen = () => {
    state.connected = true; emit('connection', true);
    if (hadError) { hadError = false; resync(); } // после обрыва догружаем пропущенное
  };
  es.onerror = () => { state.connected = false; hadError = true; emit('connection', false); };
  es.onmessage = e => {
    let m; try { m = JSON.parse(e.data); } catch { return; }
    const cur = state.current;
    switch (m.type) {
      case 'activity':
        if (m.ev.pid === cur) { state.activity.push(m.ev); if (state.activity.length > 400) state.activity.splice(0, 150); emitActivitySoon(m.ev); }
        break;
      case 'chat':
        if (m.pid === cur && state.project && !state.project.chat.some(x => x.id === m.msg.id)) {
          state.project.chat.push(m.msg); if (state.project.chat.length > 200) state.project.chat.splice(0, 50); emit('chat', m.msg);
          if (m.msg.role === 'assistant') voiceFor(m.msg);
          if (m.msg.plan) { setChatOpen(true); reloadProject(); } else if (!state.chatOpen && m.msg.role !== 'user') { state.unread++; emit('unread', state.unread); }
          if (m.msg.codeChanged) { reloadProject(); if (state.world === 'code') loadCodemap(true); }
        }
        break;
      case 'models': loadModels(); break;
      case 'program': if (m.pid === cur) { loadProgram().catch(() => {}); if (state.world === 'code') loadCodemap(true); } break;
      case 'busy':
        if (m.pid === cur) { busySeq++; state.busy = m.busy; emit('busy', m.busy); }
        refreshProjects();
        break;
      case 'project':
        if (m.pid === cur && m.by !== state.clientId) { if (pendingSave) missedReload = true; else reloadProject(); }
        break;
      case 'alert':
        emit('alert', m);
        break;
      case 'testprogress':
        if (m.pid === cur) onTestProgress(m);
        break;
      case 'projects': refreshProjects(); break;
      case 'history': if (m.pid === cur) loadHistory(); break;
      case 'current': if (m.pid !== cur) selectProject(m.pid, true); break;
    }
  };
}
async function resync() {
  if (!state.current) return refreshProjects();
  await reloadProject();
  loadHistory();
  try { const a = await api(`/api/p/${state.current}/activity?after=0`); state.activity = a.events.slice(-400); emit('activityReset', state.activity); } catch {}
}
// Вкладка в фоне не держит соединение: у браузера всего ~6 соединений на сервер,
// и несколько открытых вкладок с живым потоком «вешали» все остальные запросы.
if (typeof document !== 'undefined') document.addEventListener('visibilitychange', () => {
  clearTimeout(hideT);
  if (document.hidden) hideT = setTimeout(() => { if (document.hidden && es) { es.close(); es = null; } }, 15000);
  else if (!es && state.info) { connect(); resync(); }
});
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
let tlT = null;
function onTestProgress(m) {
  let L = state.testLive;
  if (m.kind === 'start' || !L || L.ended && m.kind !== 'end') L = state.testLive = { target: m.target, startedAt: m.startedAt || Date.now(), total: 0, phase: 'starting…', checks: [], ended: false };
  if (m.kind === 'phase') { L.phase = m.text; if (m.total) L.total = m.total; }
  else if (m.kind === 'check') { L.checks[m.i] = m.check; }
  else if (m.kind === 'end') { L.ended = true; L.ok = m.ok; L.counts = m.counts; L.phase = ''; L.endedAt = Date.now(); }
  if (!tlT) tlT = setTimeout(() => { tlT = null; emit('testLive', state.testLive); }, 60); // не чаще ~16 раз в секунду
}

try { if (localStorage.getItem('immersa-debug')) window.__immersa = { state, onTestProgress, setKind, visibleWorlds }; } catch { /* no storage */ } // a hook for trying the UI by hand (localStorage immersa-debug=1)

export async function selectProject(pid, fromServer) {
  if (!pid) return;
  state.current = pid;
  if (!fromServer) api('/api/current', { pid }).catch(() => {});
  await reloadProject(true);
  loadHistory();
  try { const a = await api(`/api/p/${pid}/activity?after=0`); state.activity = a.events.slice(-400); emit('activityReset', state.activity); } catch {}
}
let reloading = null, busySeq = 0;
let reloadAgain = false, missedReload = false;
export async function reloadProject(switched) {
  const pid = state.current; if (!pid) return;
  if (reloading) { reloadAgain = true; return reloading; } // the running one may have read the project before the change: run once more after it
  reloading = (async () => {
    try {
      const seq0 = busySeq;
      const p = await api(`/api/p/${pid}`);
      if (p.id !== state.current) return;
      if (busySeq !== seq0) p.busy = state.busy; // пока ждали ответ, пришло свежее событие «занят/свободен» — оно точнее
      const prevWarn = new Set((state.project?.id === p.id ? state.project.board.warnings : p.board.warnings).map(w => w.id));
      if (switched || state.codemap?.pid !== p.id) { state.codemap = null; state.testmap = null; state.focusCard = null; }
      state.project = p; state.busy = p.busy;
      if (!visibleWorlds().some(w => w.id === state.world)) setWorld('arch'); // the project is not a web app: its web tabs are gone
      emit('project', p, !!switched);
      emit('busy', p.busy);
      if (!switched) {
        const fresh = p.board.warnings.filter(w => !prevWarn.has(w.id));
        if (fresh.length) emit('newWarnings', fresh);
      }
    } catch (e) { emit('error', e); }
    finally { reloading = null; if (reloadAgain) { reloadAgain = false; reloadProject(); } }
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
  finally { pendingSave = false; if (missedReload) { missedReload = false; reloadProject(); } }
}
/** Фото для чата: уменьшаем до 1600 px (JPEG) для Claude и до 160 px для превью в переписке. */
export async function prepImage(file) {
  if (!file || !/^image\//.test(file.type)) throw new Error('Only images can be attached');
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(new Error('Cannot read this image')); i.src = url; });
    const draw = (max, q) => {
      const k = Math.min(1, max / Math.max(img.width, img.height)), c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k));
      const x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.drawImage(img, 0, 0, c.width, c.height);
      return c.toDataURL('image/jpeg', q);
    };
    return { name: (file.name || 'photo').replace(/\.[^.]+$/, '') + '.jpg', data: draw(1600, 0.86), thumb: draw(160, 0.7) };
  } finally { URL.revokeObjectURL(url); }
}
export async function sendChat(payload) {
  if (!state.project) throw new Error('No project');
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
export const archSyncState = () => api(`/api/p/${state.project.id}/arch-sync`);
export const archSyncSet = body => api(`/api/p/${state.project.id}/arch-sync`, body);
export const githubAccount = () => api('/api/github');
export const githubState = (fetchToo = false) => api(`/api/p/${state.project.id}/github?fetch=${fetchToo}`);
export const githubDo = (action, body = {}) => api(`/api/p/${state.project.id}/github/${action}`, body);
export async function githubClone(url, kind) { const r = await api('/api/github/clone', { url, ...(kind ? { kind } : {}) }); await selectProject(r.id, true); return r; }
export const restoreVersion = hash => api(`/api/p/${state.project.id}/restore`, { hash });
export const showVersion = hash => api(`/api/p/${state.project.id}/show?hash=${hash}`);
export const saveSettings = (projectsRoot, moveExisting) => api('/api/settings', { projectsRoot, moveExisting });
export const listDirs = p => api('/api/fs/dirs' + (p ? `?path=${encodeURIComponent(p)}` : ''));
export const ago = ts => { const s = (Date.now() - ts) / 1000; return s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(ts).toLocaleString().slice(0, 17); };

// ---------------- план, миры, импорт ----------------
export const plan = () => state.project?.meta?.plan || null;
// Which Claude model works: data/models.json on the PC; “auto” = Immersa picks by the size of the task
export async function loadModels() { try { state.models = await api('/api/models'); emit('models', state.models); } catch { /* the agent is starting */ } return state.models; }
export async function setModels(patch) { state.models = await api('/api/models', patch, 'PUT'); emit('models', state.models); return state.models; }
export const modelName = id => (id === 'auto' ? 'Auto' : state.models?.models.find(m => m.id === id)?.name || state.models?.aliases.find(a => a.id === id)?.name || id);
export const approvePlan = (strong = false) => api(`/api/p/${state.project.id}/approve`, { planId: plan()?.id, strong });
export const usage = () => api('/api/usage' + (state.current ? `?pid=${state.current}` : ''));
export const rejectPlan = () => api(`/api/p/${state.project.id}/reject`, {});
export const runTask = kind => api(`/api/p/${state.project.id}/run/${kind}`, {});
export const buildPrompt = () => api(`/api/p/${state.project.id}/prompt`, {});
export const setReadonly = ro => api(`/api/p/${state.project.id}/readonly`, { readonly: ro }, 'PUT');
export const loadFile = path => api(`/api/p/${state.project.id}/file?path=${encodeURIComponent(path)}`);
export const logic = () => state.project?.meta?.logic?.modules || [];
export const devops = () => state.project?.meta?.devops || null;
export const detectKind = path => api('/api/import/detect?path=' + encodeURIComponent(path));
export const reTools = () => api('/api/re/tools');
export async function loadProgram() { const pid = state.project?.id; if (!pid || !isCompiled()) return null; const r = await api(`/api/p/${pid}/program`); if (state.project?.id === pid) { state.program = { pid, ...r }; emit('program'); } return r; }
export const loadPort = () => api(`/api/p/${state.project.id}/program/port`);
export const runPort = (lang, limit) => api(`/api/p/${state.project.id}/run/port`, { lang, limit });
export const programAction = (what, body) => api(`/api/p/${state.project.id}/program/${what}`, body || {});
export async function importProject(path, title, kind, compiled) {
  const r = await api('/api/import', { path, title, ...(kind ? { kind } : {}), ...(compiled ? { compiled } : {}) });
  await selectProject(r.id, true);
  return r;
}
// the map of every automated test and what it calls (read from the code, nothing is run)
let tmLoading = null;
export async function loadTestmap(force, check) {
  const pid = state.project?.id; if (!pid) return null;
  if (!force && !check && state.testmap?.pid === pid) return state.testmap;
  if (tmLoading) return tmLoading;
  if (!check) emit('testmapLoading', true);
  tmLoading = (async () => {
    try {
      const d = await api(`/api/p/${pid}/testmap${force ? '?force=true' : ''}`);
      if (state.project?.id !== pid) return null;
      if (check && state.testmap?.pid === pid && state.testmap.stamp === d.stamp) return state.testmap; // nothing changed in the files
      d.pid = pid; state.testmap = d; emit('testmap', d); return d;
    } catch (e) { if (!check) emit('error', e); return null; }
    finally { tmLoading = null; if (!check) emit('testmapLoading', false); }
  })();
  return tmLoading;
}
let cmLoading = null;
export async function loadCodemap(force) {
  const pid = state.project?.id; if (!pid) return null;
  if (!force && state.codemap?.pid === pid) return state.codemap;
  if (cmLoading) return cmLoading;
  emit('codemapLoading', true);
  cmLoading = (async () => {
    try {
      const d = await api(`/api/p/${pid}/codemap${force ? '?force=true' : ''}`);
      if (state.project?.id !== pid) return null;
      // индексы: кто кого импортирует (в обе стороны), вызовы API
      d.pid = pid; d.out = d.files.map(() => []); d.inn = d.files.map(() => []);
      for (const [a, b] of d.edges) { d.out[a].push(b); d.inn[b].push(a); }
      d.httpOut = d.files.map(() => []); d.httpIn = d.files.map(() => []);
      for (const [a, b, k] of d.http) { d.httpOut[a].push([b, k]); d.httpIn[b].push([a, k]); }
      d.byPath = new Map(d.files.map((f, i) => [f.p, i]));
      state.codemap = d; emit('codemap', d); return d;
    } catch (e) { emit('error', e); return null; }
    finally { cmLoading = null; emit('codemapLoading', false); }
  })();
  return cmLoading;
}
// ---------------- DevOps: Docker → облако (проект не меняется) ----------------
export const deployTools = force => api(`/api/deploy/tools${force ? '?force=true' : ''}`);
export const toolAction = (key, action) => api(`/api/deploy/tools/${key}/${action}`, {});
export const runDocker = () => api(`/api/p/${state.project.id}/run/docker`, {});
export const runLocal = () => api(`/api/p/${state.project.id}/run/local`, {});
export const runCloud = () => api(`/api/p/${state.project.id}/run/cloud`, {});
export const runOracle = () => api(`/api/p/${state.project.id}/run/oracle`, {});
export const servers = () => api('/api/servers');
export const runTest = (target, pid = state.project?.id) => api(`/api/p/${pid}/test/${target}`, {});
export const oracleDown = () => api(`/api/p/${state.project.id}/oracle/down`, {});
export const hostingStatus = () => api(`/api/p/${state.project.id}/hosting`);
export const hostingDown = () => api(`/api/p/${state.project.id}/hosting/down`, {});
export const cleanup = (target, mode, pid = state.project?.id) => api(`/api/p/${pid}/cleanup`, { target, mode });
export const pruneServer = target => api('/api/servers/prune', { target });
export const deploySettings = (pid = state.project.id) => api(`/api/p/${pid}/deploy-settings`);
export const setDeploySettings = (b, pid = state.project.id) => api(`/api/p/${pid}/deploy-settings`, b);
export const backupNow = (pid = state.project.id) => api(`/api/p/${pid}/backup`, {});
export const backupList = (pid = state.project.id) => api(`/api/p/${pid}/backups`);
export const appState = (pid = state.project.id) => api(`/api/p/${pid}/app`);
export const appAction = (action, service = '', pid = state.project.id) => api(`/api/p/${pid}/app/${action}`, { service });
export const deployPlan = (pid = state.project.id) => api(`/api/p/${pid}/deploy-plan`);
export const serverStats = () => api('/api/server/stats');
export const serverCleanup = dry => api('/api/server/cleanup', { dry });
export const deployArch = (live = 0, pid = state.project.id) => api(`/api/p/${pid}/deploy-arch?live=${live}`);
export const archSync = (pid = state.project.id) => api(`/api/p/${pid}/deploy-arch/sync`, {});
export const secretsList = (pid = state.project.id) => api(`/api/p/${pid}/secrets`);
export const secretPut = (name, value, pid = state.project.id) => api(`/api/p/${pid}/secrets`, { name, value }, 'PUT');
export const secretsBulk = (text, pid = state.project.id) => api(`/api/p/${pid}/secrets/bulk`, { text });
export const secretDelete = (name, pid = state.project.id) => api(`/api/p/${pid}/secrets/${encodeURIComponent(name)}`, undefined, 'DELETE');
export const secretGenerate = (name, pid = state.project.id) => api(`/api/p/${pid}/secrets/${encodeURIComponent(name)}/generate`, {});
export const secretReveal = (name, pid = state.project.id) => api(`/api/p/${pid}/secrets/${encodeURIComponent(name)}/reveal`);
export const archVerify = (pid = state.project.id) => api(`/api/p/${pid}/deploy-arch/verify`, {});
export const loadStart = (body, pid = state.project.id) => api(`/api/p/${pid}/loadtest`, body);
export const loadStatus = (pid = state.project.id) => api(`/api/p/${pid}/loadtest`);
export const loadStop = (pid = state.project.id) => api(`/api/p/${pid}/loadtest/stop`, {});
export const probe = (body, pid = state.project.id) => api(`/api/p/${pid}/probe`, body);
export const deployLogs = (service = '', tail = 120, pid = state.project.id) => api(`/api/p/${pid}/deploy-logs?service=${encodeURIComponent(service)}&tail=${tail}`);
export const hosts = () => api('/api/hosts');
export const hostAdd = b => api('/api/hosts', b);
export const hostTrust = id => api(`/api/hosts/${id}/trust`, {});
export const hostCheck = (id, password = '') => api(`/api/hosts/${id}/check`, { password });
export const hostSetup = id => api(`/api/hosts/${id}/setup`, {});
export const hostHarden = id => api(`/api/hosts/${id}/harden`, {});
export const hostActivate = id => api(`/api/hosts/${id}/activate`, {});
export const renameProject = (pid, title) => api(`/api/p/${pid}`, { title }, 'PATCH');
export const deleteProject = (pid, server = false) => api(`/api/p/${pid}${server ? '?server=1' : ''}`, undefined, 'DELETE');
export const newChat = (ch = 'arch') => api(`/api/p/${state.project.id}/newchat`, { ch });
export const setFrontend = (pid, url) => api(`/api/p/${pid}/frontend`, { url }, 'PUT').then(r => (reloadProject(), r));
export const deployChanges = pid => api(`/api/p/${pid}/deploy-changes`);
export const trashRestore = id => api(`/api/hygiene/${state.current}/restore/${id}`, {});
export const memoryGet = () => api(`/api/memory/${state.current}`);
// ---------------- Settings → Keys ----------------
state.keys = null;
export async function loadKeys() { try { state.keys = (await api('/api/keys')).keys; emit('keys', state.keys); } catch {} return state.keys; }
export async function saveKey(name, value) { state.keys = (await api(`/api/keys/${name}`, { value }, 'PUT')).keys; emit('keys', state.keys); }
export const checkKey = name => api(`/api/keys/${name}/check`, {});
/** Key a feature needs, if it is missing (null when ready or unknown). */
export const missingKey = feature => (state.keys || []).find(k => k.feature === feature && !k.set) || null;
/** Ask the UI to open Settings → Keys with this key highlighted. */
export const askKey = (name, why) => emit('askKey', { name, why });
export const versionInfo = () => api('/api/version');
export const updateInfo = force => api('/api/update' + (force ? '?force=1' : ''));
export const updateApply = () => api('/api/update/apply', {});
export const updateInstaller = () => api('/api/update/installer', {});
export const updateHot = () => api('/api/update/hot', {});
export const updateRestart = () => api('/api/update/restart', {});
export const memorySave = text => api(`/api/memory/${state.current}`, { text }, 'PUT');
export const domainGet = () => api(`/api/p/${state.project.id}/domain`);
export const domainCheck = b => api(`/api/p/${state.project.id}/domain/check`, b);
export const domainSet = b => api(`/api/p/${state.project.id}/domain`, b);
export const domainReset = () => api(`/api/p/${state.project.id}/domain`, undefined, 'DELETE');
export const optScan = sid => api(`/api/optimize/${sid}/scan`);
export const optJob = sid => api(`/api/optimize/${sid}/job`);
export const optApply = (sid, b) => api(`/api/optimize/${sid}/apply`, b);
export const optStop = sid => api(`/api/optimize/${sid}/stop`, {});
export const hostRemove = id => api(`/api/hosts/${id}`, undefined, 'DELETE');
export const catalog = () => api('/api/catalog');
const CLOUD_MATCH = { fly: ['fly'], vercel: ['vercel'], railway: ['railway'], netlify: ['netlify'], cloudflare: ['cloudflare', 'workers', 'pages', 'r2'],
  neon: ['neon'], render: ['render'], github: ['github'] };
/** Какие облака нужны выбранному уровню (по названиям провайдеров в ценах). */
export function neededClouds() {
  const p = state.project; if (!p) return [];
  const t = (p.meta?.devops?.tiers || []).find(x => x.id === p.board.activeSetup);
  const out = [];
  for (const s of t?.services || []) { const n = `${s.provider || ''} ${s.plan || ''}`.toLowerCase();
    for (const [k, m] of Object.entries(CLOUD_MATCH)) if (m.some(x => n.includes(x)) && !out.includes(k)) out.push(k); }
  return out;
}
/** Почему шаг DevOps недоступен (null — можно). kind: docker | cloud. tools — статусы CLI (для проверки входов). */
export function deployBlock(kind = 'docker', tools = null) {
  const p = state.project; if (!p) return 'No project open';
  if (!p.board.cards.length) return 'Create an architecture first — describe your idea to Claude';
  if (!p.codeFiles) return 'No code in the project yet — use “Write the code” in the Code world first';
  if (kind === 'cloud') {
    if (!p.meta?.deploy?.docker?.ok) return 'Deploy to Docker first';
  }
  if (state.busy) return 'Claude is busy — wait until it finishes';
  return null;
}
export const deploy = runDocker;

/** Модули логики, связанные с данным (кого вызывает и кто вызывает его), включая сам модуль. */
export function logicRelated(id) {
  const rel = new Set([id]);
  for (const m of logic()) for (const f of m.functions || []) for (const c of f.calls || []) {
    const to = String(c).split('.')[0];
    if (m.id === id) rel.add(to);
    if (to === id) rel.add(m.id);
  }
  return rel;
}

/** Дерево файлов для визуализации: папки — узлы, файлы — плитка под своей папкой.
 *  Файлы одного компонента архитектуры (по логике кода) и связанные импортами стоят рядом. Единицы: 1 = ширина файла. */
export function codeTree(cm) {
  const files = cm.files, N = files.length;
  const comp = new Array(N).fill('');
  const mf = []; for (const m of logic()) for (const f of m.files || []) mf.push([f, m.card]);
  if (mf.length) for (let i = 0; i < N; i++) { const p = files[i].p; const hit = mf.find(([f]) => f === p || p.endsWith('/' + f) || f.endsWith('/' + p)); if (hit) comp[i] = hit[1]; }
  const mk = (name, path, depth, parent) => ({ name, path, depth, parent, kids: new Map(), files: [], comp: '' });
  const root = mk(state.project?.title || 'project', '', 0, null);
  files.forEach((f, i) => {
    const parts = f.p.split('/'); let n = root;
    for (let k = 0; k < parts.length - 1; k++) { if (!n.kids.has(parts[k])) n.kids.set(parts[k], mk(parts[k], parts.slice(0, k + 1).join('/'), k + 1, n)); n = n.kids.get(parts[k]); }
    n.files.push(i);
  });
  const deg = i => cm.out[i].length + cm.inn[i].length;
  const linked = (a, b) => cm.out[a].includes(b) || cm.inn[a].includes(b);
  const dominant = n => { const c = new Map(); const walk = x => { x.files.forEach(i => comp[i] && c.set(comp[i], (c.get(comp[i]) || 0) + 1)); x.kids.forEach(walk); }; walk(n); return [...c.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || ''; };
  const order = n => {
    // файлы: сначала по компоненту, внутри — жадно «следующий тот, кто больше связан с уже поставленными»
    const groups = new Map(); for (const i of n.files) { const k = comp[i]; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(i); }
    const out = [];
    for (const [, g] of [...groups.entries()].sort((a, b) => (a[0] ? 0 : 1) - (b[0] ? 0 : 1) || a[0].localeCompare(b[0]))) {
      if (g.length > 300) { out.push(...g.sort((a, b) => files[a].p.localeCompare(files[b].p))); continue; }
      const left = new Set(g); let cur = g.reduce((a, b) => deg(b) > deg(a) ? b : a);
      while (left.size) {
        out.push(cur); left.delete(cur); if (!left.size) break;
        let best = null, bs = -1;
        for (const j of left) { const sc = (linked(cur, j) ? 10 : 0) + out.slice(-6).filter(x => linked(x, j)).length * 3 + Math.min(deg(j), 5) * 0.1; if (sc > bs || (sc === bs && files[j].p < files[best].p)) { bs = sc; best = j; } }
        cur = best;
      }
    }
    n.files = out;
    n.comp = dominant(n);
    n.list = [...n.kids.values()].sort((a, b) => (a.comp || '~').localeCompare(b.comp || '~') || a.name.localeCompare(b.name));
    n.list.forEach(order);
  };
  order(root);
  const GAP = 1.6;
  const measure = n => {
    n.rows = n.files.length > 120 ? Math.ceil(Math.sqrt(n.files.length / 2)) : Math.min(6, Math.max(1, n.files.length));
    n.cols = n.files.length ? Math.ceil(n.files.length / n.rows) : 0;
    n.list.forEach(measure);
    const kidsW = n.list.reduce((a, k) => a + k.w, 0) + GAP * Math.max(0, n.list.length - 1);
    n.w = Math.max(n.cols, kidsW, 2);
  };
  measure(root);
  const levelRows = []; const lv = n => { levelRows[n.depth] = Math.max(levelRows[n.depth] || 0, n.files.length ? n.rows : 0); n.list.forEach(lv); }; lv(root);
  const levelY = [0]; for (let d = 1; d < levelRows.length + 1; d++) levelY[d] = levelY[d - 1] + (levelRows[d - 1] || 0) + 3.2;
  const dirs = [], fx = new Float32Array(N), fy = new Float32Array(N);
  const place = (n, x0, pIdx) => {
    n.x = x0 + n.w / 2; n.y = levelY[n.depth];
    const idx = dirs.length; dirs.push({ name: n.name, path: n.path, depth: n.depth, x: n.x, y: n.y, parent: pIdx, nFiles: n.files.length, comp: n.comp, rows: n.rows, cols: n.cols });
    n.files.forEach((i, k) => { const c = Math.floor(k / n.rows), r = k % n.rows; fx[i] = n.x - (n.cols - 1) / 2 + c; fy[i] = n.y + 1.4 + r; });
    const kidsW = n.list.reduce((a, k) => a + k.w, 0) + GAP * Math.max(0, n.list.length - 1);
    let x = n.x - kidsW / 2;
    for (const k of n.list) { place(k, x, idx); x += k.w + GAP; }
  };
  place(root, 0, -1);
  return { dirs, fx, fy, comp, W: root.w, H: levelY[levelY.length - 1] };
}

export const LANG_COLORS = { py: '#3fb950', js: '#e3b341', ts: '#58a6ff', vue: '#41b883', svelte: '#ff5d01', html: '#f778ba', css: '#a371f7',
  go: '#56d4dd', rs: '#d29922', java: '#ff7b72', kt: '#a371f7', cs: '#8957e5', json: '#8b949e', yml: '#8b949e', cfg: '#6e7681', md: '#c9d1d9',
  sql: '#d29922', docker: '#2f81f7', sh: '#7ee787', c: '#79c0ff', cpp: '#79c0ff', rb: '#ff7b72', php: '#a5a5ff', dart: '#56d4dd', swift: '#ff9e3d', other: '#484f58' };

// ---------------- голос: короткие ответы Claude читаются вслух ----------------
let audioEl = null, speakSeq = 0;
export function stopSpeak() {
  speakSeq++;
  try { audioEl?.pause(); } catch {}
  try { speechSynthesis?.cancel(); } catch {}
  emit('speaking', false);
}
function cleanForVoice(t) {
  return String(t || '').replace(/```[\s\S]*?```/g, ' ').replace(/`([^`]*)`/g, '$1').replace(/https?:\/\/\S+/g, '')
    .replace(/[*_#>|]/g, ' ').replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, '').replace(/\s+/g, ' ').trim();
}
function voiceFor(msg) {
  if (msg.plan) return speak('The plan is ready. Review it, then approve or cancel.');
  const t = cleanForVoice(msg.text);
  if (t && t.length <= 320) speak(t);
}
export async function speak(text) {
  if (!state.settings.voice || !text) return;
  if (recOn) return;
  const my = ++speakSeq;
  try { audioEl?.pause(); speechSynthesis?.cancel(); } catch {}
  try {
    const r = await api('/api/tts', { text });
    if (my !== speakSeq) return;
    audioEl = new Audio('data:audio/wav;base64,' + r.audio);
    audioEl.onended = () => emit('speaking', false);
    emit('speaking', true);
    await audioEl.play();
  } catch {
    if (my !== speakSeq || typeof speechSynthesis === 'undefined') return;
    const u = new SpeechSynthesisUtterance(text); u.lang = 'ru-RU';
    const v = speechSynthesis.getVoices().find(v => v.lang?.startsWith('ru')); if (v) u.voice = v;
    u.onend = () => emit('speaking', false);
    emit('speaking', true); speechSynthesis.speak(u);
  }
}

export const makeSpec = () => api(`/api/p/${state.project.id}/spec`, {});
export const implement = () => api(`/api/p/${state.project.id}/implement`, {});
export const stopClaude = () => api(`/api/p/${state.project.id}/stop`, {});
export async function newProject(title) {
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
  return l ? l.label || l.kind : 'call';
}
export function groupEndpoints() {
  const g = new Map();
  board().endpoints.forEach((e, i) => { if (!g.has(e.group)) g.set(e.group, []); g.get(e.group).push({ ...e, i }); });
  return g;
}

// ---------------- симуляция ----------------
export const LOADS = [1, 5, 20, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000];
export const sim = { running: false, loadIdx: 3, served: 0, failed: 0, lats: [] };
const p95cache = { t: 0, v: 0 };
export function metrics() {
  const s = activeSetup(); if (!s) return null;
  const L = LOADS[sim.loadIdx], cap = Math.max(1, s.capacityRps), u = L / cap;
  const lat = s.baseLatencyMs / (1 - Math.min(u, 0.95));
  const err = u > 1 ? 1 - 1 / u : 0;
  const now = Date.now(); // перцентиль считаем не чаще 2 раз в секунду (метрики спрашивают каждый кадр)
  if (now - p95cache.t > 500) { const p = sim.lats.slice().sort((a, b) => a - b); p95cache.v = p.length ? p[Math.floor(p.length * 0.95)] : 0; p95cache.t = now; }
  return { s, L, cap, u, lat, err, p95: p95cache.v,
    status: !sim.running ? 'paused' : u > 1 ? 'OVERLOAD' : u > 0.7 ? 'at the limit' : 'healthy' };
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
export async function startRec() { stopSpeak(); await initMic(); chunks = []; recOn = true; emit('rec', true); }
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

export const QUICK = ['Find vulnerabilities and problems', 'Simplify the architecture', 'Prepare for 10× load', 'Rebuild the architecture from the code', 'Explain how it all works'];
export const fmtTime = ts => new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
export const volumesGet = (target, pid = state.project?.id) => api(`/api/p/${pid}/volumes?target=${target}`);
export const volumesAct = (action, body, pid = state.project?.id) => api(`/api/p/${pid}/volumes/${action}`, body);
export const sweepTests = (target = 'local', pid = state.project?.id) => api(`/api/p/${pid}/tests/sweep`, { target });
export const ignoreTests = (names, on = true, pid = state.project?.id) => api(`/api/p/${pid}/tests/ignore`, { names, on });
export const fixTests = (names = [], pid = state.project?.id) => api(`/api/p/${pid}/tests/fix`, { names });
export const runSuite = (target = 'auto', pid = state.project?.id) => api(`/api/p/${pid}/suite/${target}`, {});

// ---- Settings backup (JSON): export / import of Immersa's own settings ----
const uiPrefs = () => { const o = {}; try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k && k.startsWith('vrsb-') && k !== 'vrsb-pin') o[k] = localStorage.getItem(k); } } catch { /* private mode */ } return o; };
export const backupExport = includeSecrets => api('/api/backup/export', { includeSecrets, ui: uiPrefs() });
export const backupInspect = doc => api('/api/backup/inspect', { doc });
export async function backupImport(doc, what) {
  const r = await api('/api/backup/import', { doc, what });
  try { for (const [k, v] of Object.entries(r.ui || {})) if (typeof v === 'string' && k.startsWith('vrsb-') && k !== 'vrsb-pin') localStorage.setItem(k, v); } catch { /* ignore */ }
  refreshProjects();
  return r;
}
export const testSettings = (pid = state.project?.id) => api(`/api/p/${pid}/test-settings`);
export const setTestSettings = (b, pid = state.project?.id) => api(`/api/p/${pid}/test-settings`, b, 'PUT');
