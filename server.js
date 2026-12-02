// VR Stack Builder v3 — локальный сервер.
// Движок — Claude Code (по подписке, без API-токена). Каждый проект — своя папка и своя
// продолжаемая сессия Claude (--resume). Всё, что делает Claude, летит клиентам в реальном
// времени через Server-Sent Events. Gemini используется только для распознавания речи.
import https from 'node:https';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import crypto from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
loadEnv(path.join(ROOT, '.env'));

const PORT = Number(process.env.PORT) || 8443;
const HTTP_PORT = Number(process.env.HTTP_PORT) || 8080;
const STT_MODELS = (process.env.GEMINI_STT_MODELS || 'gemini-flash-lite-latest,gemini-flash-latest,gemini-3.5-flash')
  .split(',').map(s => s.trim()).filter(Boolean);
const CLAUDE_CMD = process.env.CLAUDE_CMD || 'claude';
const CLAUDE_MODEL = process.env.CLAUDE_MODEL || '';
const CLAUDE_EXTRA = (process.env.CLAUDE_EXTRA_ARGS || '').split(' ').filter(Boolean);
const FULL_ACCESS = /^(1|true|yes)$/i.test(process.env.CLAUDE_FULL_ACCESS || '');
const IS_WIN = process.platform === 'win32';
const HOME = os.homedir();

const D = {};
for (const n of ['public', 'data', 'data/projects', 'specs', 'projects', 'logs', 'certs']) {
  if (n === 'projects') { D[n] = path.join(ROOT, n); continue; } // создаётся только по необходимости
  D[n] = path.join(ROOT, n);
  fs.mkdirSync(D[n], { recursive: true });
}

// ---------- Настройки (папка проектов)
const SETTINGS_FILE = path.join(D.data, 'settings.json');
let settings = (() => { try { return JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8')); } catch { return {}; } })();
const saveSettings = () => fs.writeFileSync(SETTINGS_FILE, JSON.stringify(settings, null, 2));
const projectsRoot = () => settings.projectsRoot || D.projects;

function loadEnv(p) {
  if (!fs.existsSync(p)) return;
  for (const line of fs.readFileSync(p, 'utf8').split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/);
    if (m && !process.env[m[1]]) process.env[m[1]] = m[2].replace(/^["']|["']$/g, '');
  }
}
const lanIPs = () => Object.values(os.networkInterfaces()).flat()
  .filter(i => i && i.family === 'IPv4' && !i.internal).map(i => i.address);
const newId = () => crypto.randomBytes(4).toString('hex');
const TR = { а:'a',б:'b',в:'v',г:'g',ґ:'g',д:'d',е:'e',є:'ye',ё:'e',ж:'zh',з:'z',и:'i',і:'i',ї:'yi',й:'y',к:'k',л:'l',м:'m',н:'n',о:'o',п:'p',р:'r',с:'s',т:'t',у:'u',ф:'f',х:'h',ц:'ts',ч:'ch',ш:'sh',щ:'sch',ъ:'',ы:'y',ь:'',э:'e',ю:'yu',я:'ya' };
const slug = s => (String(s || '').toLowerCase().split('').map(ch => TR[ch] ?? ch).join('')
  .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30).replace(/-+$/, '')) || 'project';
const stamp = () => new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '').replace(/^(\d{8})/, '$1-');

// ---------- HTTPS-сертификат (резервный вход)
async function getCert() {
  const keyP = path.join(D.certs, 'key.pem'), certP = path.join(D.certs, 'cert.pem'), metaP = path.join(D.certs, 'ips.json');
  const ips = lanIPs();
  if (fs.existsSync(keyP) && fs.existsSync(certP) && fs.existsSync(metaP) && fs.readFileSync(metaP, 'utf8') === JSON.stringify(ips))
    return { key: fs.readFileSync(keyP), cert: fs.readFileSync(certP) };
  const selfsigned = (await import('selfsigned')).default;
  const pems = await Promise.resolve(selfsigned.generate([{ name: 'commonName', value: 'vr-stack-builder' }], {
    days: 3650, keySize: 2048, algorithm: 'sha256', extensions: [{ name: 'basicConstraints', cA: false },
      { name: 'subjectAltName', altNames: [{ type: 2, value: 'localhost' }, { type: 7, ip: '127.0.0.1' }, ...ips.map(ip => ({ type: 7, ip }))] }] }));
  fs.writeFileSync(keyP, pems.private); fs.writeFileSync(certP, pems.cert); fs.writeFileSync(metaP, JSON.stringify(ips));
  return { key: pems.private, cert: pems.cert };
}

// ---------- PIN-защита (сеть), localhost — без PIN
const PIN_FILE = path.join(D.data, 'pin.txt');
const PIN = fs.existsSync(PIN_FILE) ? fs.readFileSync(PIN_FILE, 'utf8').trim()
  : (() => { const p = String(crypto.randomInt(100000, 1000000)); fs.writeFileSync(PIN_FILE, p); return p; })();
const fails = new Map();
const isLocal = req => ['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress);
function checkPin(req, url) {
  if (isLocal(req)) return true;
  const ip = req.socket.remoteAddress, f = fails.get(ip) || { n: 0, until: 0 };
  if (f.until > Date.now()) throw Object.assign(new Error('Слишком много неверных PIN — подожди 10 минут'), { code: 429 });
  const pin = req.headers['x-pin'] || url.searchParams.get('pin');
  if (pin && pin === PIN) { fails.delete(ip); return true; }
  if (pin) { f.n++; if (f.n >= 10) { f.until = Date.now() + 600000; f.n = 0; } fails.set(ip, f); }
  return false;
}

// ---------- Схема проекта
const CAT_LAYER = { platform: 0, frontend: 0, assets: 0, engine: 1, auth: 1, backend: 1, ai: 2, other: 2, database: 3, hosting: 3, tools: 3 };
const SETUP_IDS = ['min', 'mid', 'max'];
const SETUP_TITLES = { min: 'Минимальный', mid: 'Средний', max: 'Максимальный' };
const SEVS = ['critical', 'high', 'medium', 'low'];
const cleanId = s => String(s ?? '').toLowerCase().replace(/[^a-z0-9_-]/g, '').slice(0, 40);
const num = (v, d) => (Number.isFinite(+v) && +v > 0 ? +v : d);
const nums = (a, n) => (Array.isArray(a) && a.length === n && a.every(x => Number.isFinite(+x)) ? a.map(Number) : null);
const emptyBoard = () => ({ title: '', summary: '', cards: [], links: [], setups: [], endpoints: [], warnings: [], activeSetup: 'mid' });

function normBoard(b = {}) {
  const seen = new Set();
  const cards = (b.cards || []).map(c => {
    let id = cleanId(c.id) || newId();
    while (seen.has(id)) id += '-' + newId().slice(0, 2);
    seen.add(id);
    const category = String(c.category || 'other');
    return {
      id, category, name: String(c.name || '?'), why: String(c.why || ''),
      layer: Number.isFinite(+c.layer) ? Math.max(0, Math.min(5, Math.round(+c.layer))) : (CAT_LAYER[category] ?? 2),
      alternatives: Array.isArray(c.alternatives) ? c.alternatives.map(String).slice(0, 5) : [],
      pos: nums(c.pos, 3), rot: nums(c.rot, 4), pos2d: nums(c.pos2d, 2),
    };
  });
  const ids = new Set(cards.map(c => c.id));
  const links = (b.links || []).map(l => ({ from: cleanId(l.from), to: cleanId(l.to), label: String(l.label || ''), kind: String(l.kind || 'http') }))
    .filter(l => ids.has(l.from) && ids.has(l.to) && l.from !== l.to).slice(0, 80);
  const setups = SETUP_IDS.map((sid, i) => {
    const s = (b.setups || []).find(x => x && x.id === sid) || (b.setups || [])[i];
    if (!s) return null;
    const choices = {};
    for (const [k, v] of Object.entries(s.choices || {})) if (ids.has(cleanId(k))) choices[cleanId(k)] = String(v);
    return { id: sid, title: String(s.title || SETUP_TITLES[sid]), summary: String(s.summary || ''), users: String(s.users || ''),
      monthlyCost: String(s.monthlyCost ?? ''), capacityRps: num(s.capacityRps, [20, 200, 2000][i]), baseLatencyMs: num(s.baseLatencyMs, [300, 150, 80][i]), choices };
  }).filter(Boolean);
  const endpoints = (b.endpoints || []).map(e => ({
    group: String(e.group || 'Прочее'), method: String(e.method || 'GET').toUpperCase().slice(0, 7), path: String(e.path || '/'),
    desc: String(e.desc || ''), auth: !!e.auth, flow: (e.flow || []).map(cleanId).filter(id => ids.has(id)),
  })).filter(e => e.flow.length >= 2).slice(0, 40);
  const warnings = (b.warnings || []).map(w => ({
    id: crypto.createHash('md5').update(String(w.title || '')).digest('hex').slice(0, 8),
    severity: SEVS.includes(w.severity) ? w.severity : 'medium', type: String(w.type || 'architecture'),
    title: String(w.title || ''), detail: String(w.detail || ''), fix: String(w.fix || ''),
    cards: (w.cards || []).map(cleanId).filter(id => ids.has(id)),
  })).filter(w => w.title).sort((a, b) => SEVS.indexOf(a.severity) - SEVS.indexOf(b.severity)).slice(0, 20);
  return { title: String(b.title || ''), summary: String(b.summary || ''), cards, links, setups, endpoints, warnings,
    activeSetup: SETUP_IDS.includes(b.activeSetup) ? b.activeSetup : 'mid' };
}
const forAI = b => ({ title: b.title, summary: b.summary,
  cards: b.cards.map(({ id, layer, category, name, why, alternatives }) => ({ id, layer, category, name, why, alternatives })),
  links: b.links, setups: b.setups, endpoints: b.endpoints.map(({ flow, ...e }) => ({ ...e, flow })), warnings: b.warnings.map(({ id, ...w }) => w) });

// ---------- Проекты
const pFile = pid => path.join(D['data/projects'], cleanId(pid) + '.json');
const workAbs = p => (path.isAbsolute(p.workDir) ? p.workDir : path.join(ROOT, p.workDir));
function loadProject(pid) {
  try { return JSON.parse(fs.readFileSync(pFile(pid), 'utf8')); } catch { return null; }
}
function mustProject(pid) {
  const p = loadProject(pid);
  if (!p) throw Object.assign(new Error('Нет такого проекта'), { code: 404 });
  return p;
}
function saveProject(p, by) {
  p.updatedAt = Date.now();
  fs.writeFileSync(pFile(p.id), JSON.stringify(p, null, 1));
  broadcast({ type: 'project', pid: p.id, updatedAt: p.updatedAt, by });
  return p;
}
function listProjects() {
  return fs.readdirSync(D['data/projects']).filter(f => f.endsWith('.json')).map(f => {
    try { const p = JSON.parse(fs.readFileSync(path.join(D['data/projects'], f), 'utf8'));
      return { id: p.id, title: p.title, updatedAt: p.updatedAt, missing: !fs.existsSync(workAbs(p)), cards: p.board.cards.length, warnings: p.board.warnings.length, busy: !!running.get(p.id) };
    } catch { return null; }
  }).filter(Boolean).sort((a, b) => b.updatedAt - a.updatedAt);
}
function createProject(title, workDir) {
  let id = slug(title); if (loadProject(id)) id += '-' + newId().slice(0, 4);
  let dir = workDir || path.join(projectsRoot(), id);
  if (!workDir) { let k = 2; while (fs.existsSync(dir) && fs.readdirSync(dir).length) dir = path.join(projectsRoot(), `${id}-${k++}`); }
  const p = { id, title: title || 'Новый проект', workDir: dir, createdAt: Date.now(), updatedAt: Date.now(),
    sessionId: null, chat: [], board: emptyBoard() };
  fs.mkdirSync(workAbs(p), { recursive: true });
  saveProject(p);
  broadcast({ type: 'projects' });
  gitQueue(p.id, () => ensureRepo(p));
  return p;
}
function addChat(p, role, text, extra = {}) {
  const msg = { id: newId(), role, text: String(text), ts: Date.now(), ...extra };
  p.chat.push(msg);
  if (p.chat.length > 500) p.chat.splice(0, p.chat.length - 500);
  broadcast({ type: 'chat', pid: p.id, msg });
  return msg;
}
let current = (() => { try { return fs.readFileSync(path.join(D.data, 'current.txt'), 'utf8').trim(); } catch { return ''; } })();
function setCurrent(pid) { current = pid; fs.writeFileSync(path.join(D.data, 'current.txt'), pid); broadcast({ type: 'current', pid }); }

function migrate() {
  const have = new Set(listProjects().map(p => loadProject(p.id)?.workDir?.replace(/\\/g, '/')));
  const old = path.join(D.data, 'board.json');
  if (fs.existsSync(old)) {
    try {
      const b = JSON.parse(fs.readFileSync(old, 'utf8'));
      const dcs = /dcs|дкс|мод/i.test(b.title + b.idea) && fs.existsSync(path.join(D.projects, 'lending-modov-dks'));
      const p = createProject(b.title || 'Проект', dcs ? 'projects/lending-modov-dks' : null);
      p.board = normBoard(b); addChat(p, 'system', `Проект перенесён из прошлой версии. Идея: ${b.idea || '—'}`);
      saveProject(p); have.add(p.workDir.replace(/\\/g, '/'));
      fs.renameSync(old, old + '.bak');
    } catch (e) { console.log('  миграция board.json:', e.message); }
  }
  for (const dir of fs.existsSync(D.projects) ? fs.readdirSync(D.projects) : []) {
    const rel = 'projects/' + dir;
    if (have.has(rel) || !fs.statSync(path.join(D.projects, dir)).isDirectory()) continue;
    let title = dir;
    try { title = (fs.readFileSync(path.join(D.projects, dir, 'SPEC.md'), 'utf8').match(/^#\s+(.+)$/m) || [])[1]?.replace(/^(ТЗ|Техническое задание)[:\s—-]*/i, '') || dir; } catch {}
    const p = createProject(title.slice(0, 60), rel);
    addChat(p, 'system', 'Проект импортирован из папки. Скажи «восстанови архитектуру из кода» — Claude прочитает SPEC.md и код и построит карточки.');
    saveProject(p);
  }
  if (!current || !loadProject(current)) { const l = listProjects(); if (l[0]) setCurrent(l[0].id); }
}

// ---------- Контроль версий (Git)
const GIT = (() => { try { return spawnSync('git', ['--version'], { encoding: 'utf8' }).status === 0; } catch { return false; } })();
const GITIGNORE = ['node_modules/', '.venv/', 'venv/', '__pycache__/', '*.pyc', '.env', '.env.*', '!.env.example', 'dist/', 'build/', '.next/', '.cache/', '*.log', '.DS_Store', 'Thumbs.db'].join('\n') + '\n';
function git(cwd, args, input) {
  return new Promise(resolve => {
    const ch = spawn('git', ['-c', 'core.quotepath=off', '-c', 'core.autocrlf=false', ...args], { cwd, stdio: ['pipe', 'pipe', 'pipe'] });
    let out = '', err = '';
    ch.stdout.on('data', d => (out += d)); ch.stderr.on('data', d => (err += d));
    ch.on('error', e => resolve({ code: -1, out, err: e.message }));
    ch.on('close', code => resolve({ code, out, err }));
    ch.stdin.on('error', () => {}); ch.stdin.end(input || '');
  });
}
const gitChains = new Map();
function gitQueue(pid, fn) {
  if (!GIT) return Promise.resolve(null);
  const prev = gitChains.get(pid) || Promise.resolve();
  const next = prev.then(fn, fn).catch(e => { console.log('  git:', e.message); return null; });
  gitChains.set(pid, next);
  return next;
}
async function ensureRepo(p) {
  const cwd = workAbs(p);
  if (!fs.existsSync(cwd)) throw new Error('папка проекта не найдена: ' + cwd); // ничего не создаём на старом месте
  if (fs.existsSync(path.join(cwd, '.git'))) return;
  await git(cwd, ['init', '-q']);
  await git(cwd, ['config', 'user.name', 'VR Stack Builder']);
  await git(cwd, ['config', 'user.email', 'vrsb@localhost']);
  if (!fs.existsSync(path.join(cwd, '.gitignore'))) fs.writeFileSync(path.join(cwd, '.gitignore'), GITIGNORE);
  await snapshotNow(p, 'Начало истории проекта');
}
function writeArchitecture(p) {
  const dir = path.join(workAbs(p), '.vrsb');
  fs.mkdirSync(dir, { recursive: true });
  const b = { ...p.board, cards: p.board.cards.map(({ pos, rot, pos2d, ...c }) => c) };
  fs.writeFileSync(path.join(dir, 'architecture.json'), JSON.stringify({ title: p.title, ...b }, null, 2));
}
async function snapshotNow(p, message) {
  const cwd = workAbs(p);
  writeArchitecture(p);
  await git(cwd, ['add', '-A']);
  const st = await git(cwd, ['status', '--porcelain']);
  if (!st.out.trim()) return null;
  const r = await git(cwd, ['commit', '-q', '-F', '-'], message.slice(0, 2000));
  if (r.code !== 0) { console.log('  git commit:', r.err.trim()); return null; }
  const h = (await git(cwd, ['rev-parse', '--short', 'HEAD'])).out.trim();
  act(p.id, 'git', 'done', `🕘 версия ${h}: ${message.split('\n')[0].slice(0, 120)}`);
  broadcast({ type: 'history', pid: p.id });
  return h;
}
const snapshot = (pid, message) => gitQueue(pid, async () => { const p = loadProject(pid); if (!p) return null; await ensureRepo(p); return snapshotNow(p, message); });
async function history(p) {
  if (!GIT) return { available: false, commits: [] };
  await gitQueue(p.id, () => ensureRepo(p));
  const r = await git(workAbs(p), ['log', '-n', '150', '--pretty=format:@@%H|%h|%ct|%s', '--shortstat']);
  const commits = [];
  for (const chunk of r.out.split('@@').filter(Boolean)) {
    const [head, ...rest] = chunk.split('\n');
    const [hash, short, ts, ...subj] = head.split('|');
    const stat = rest.join(' ').trim();
    const n = re => +(stat.match(re)?.[1] || 0);
    commits.push({ hash, short, ts: +ts * 1000, subject: subj.join('|'), files: n(/(\d+) files? changed/), plus: n(/(\d+) insertion/), minus: n(/(\d+) deletion/) });
  }
  return { available: true, commits };
}
function shortTitle(t) { return String(t || '').replace(/\s+/g, ' ').trim().slice(0, 70); }

// ---------- Живой поток (SSE)
const clients = new Set();
function broadcast(obj) {
  const s = `data: ${JSON.stringify(obj)}\n\n`;
  for (const res of clients) { try { res.write(s); } catch {} }
}
setInterval(() => { for (const r of clients) { try { r.write(': ping\n\n'); } catch {} } }, 15000);
let seq = 0;
const activity = [];
function act(pid, job, kind, text) {
  const ev = { seq: ++seq, pid, job, kind, text: String(text).slice(0, 800), ts: Date.now() };
  activity.push(ev);
  if (activity.length > 3000) activity.splice(0, activity.length - 3000);
  broadcast({ type: 'activity', ev });
  const r = running.get(pid);
  if (r?.log && !r.log.writableEnded) r.log.write(`[${new Date(ev.ts).toLocaleTimeString()}] ${kind}: ${ev.text}\n`);
  console.log(`  [${pid}] ${kind}: ${ev.text.slice(0, 150).replace(/\n/g, ' ')}`);
}

// ---------- Claude Code
const running = new Map(); // pid → { kind, title, startedAt, child, log }
const busyInfo = pid => { const r = running.get(pid); return r ? { kind: r.kind, title: r.title, startedAt: r.startedAt } : null; };
const toText = c => (typeof c === 'string' ? c : Array.isArray(c) ? c.map(x => x?.text || '').join(' ') : '');
function describeTool(t, cwd) {
  const i = t.input || {};
  let arg = i.file_path || i.path || i.notebook_path || i.command || i.pattern || i.url || i.query || i.description || i.prompt || '';
  arg = String(arg).split(cwd).join('.').replace(/\s+/g, ' ');
  return `${t.name} ${arg}`.trim();
}
function killTree(child) {
  if (!child || child.exitCode !== null) return;
  if (IS_WIN) spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' });
  else child.kill('SIGTERM');
}
function permArgs(edits) {
  if (FULL_ACCESS) return ['--permission-mode', 'bypassPermissions', '--add-dir', HOME];
  return edits ? ['--permission-mode', 'acceptEdits'] : [];
}

function runClaude(pid, { prompt, kind, title, edits = false }, retried = false) {
  if (running.has(pid) && !retried) throw Object.assign(new Error('Claude уже работает над этим проектом — дождись или нажми «Стоп»'), { code: 409 });
  const p = mustProject(pid);
  const cwd = workAbs(p);
  if (!fs.existsSync(cwd)) throw Object.assign(new Error(`Папка проекта не найдена: ${cwd}. Если ты её перенёс — выбери на ПК в ⚙ папку, куда перенёс, проект подключится сам.`), { code: 409 });
  const lead = 'Follow the task given on stdin exactly.';
  const args = ['-p', IS_WIN ? `"${lead}"` : lead, '--output-format', 'stream-json', '--verbose',
    ...(p.sessionId ? ['--resume', p.sessionId] : []), ...permArgs(edits),
    ...(CLAUDE_MODEL ? ['--model', CLAUDE_MODEL] : []), ...CLAUDE_EXTRA];
  const log = fs.createWriteStream(path.join(D.logs, `${stamp()}-${pid}-${kind}.log`), { flags: 'a' });
  log.on('error', () => {});
  const r = { kind, title, startedAt: Date.now(), log };
  running.set(pid, r);
  broadcast({ type: 'busy', pid, busy: busyInfo(pid) });
  if (!retried) act(pid, kind, 'start', `▶ ${title}`);

  return new Promise((resolve, reject) => {
    let settled = false, buf = '', result = null, isErr = false, noSession = false;
    const finish = (ok, val) => {
      if (settled) return; settled = true;
      running.delete(pid); setTimeout(() => log.end(), 50);
      broadcast({ type: 'busy', pid, busy: null });
      ok ? resolve(val) : reject(val);
    };
    const saveSession = sid => {
      if (!sid) return;
      const cur = loadProject(pid);
      if (cur && cur.sessionId !== sid) { cur.sessionId = sid; saveProject(cur); }
    };
    let child;
    try { child = spawn(CLAUDE_CMD, args, { cwd, shell: IS_WIN, stdio: ['pipe', 'pipe', 'pipe'] }); }
    catch (e) { act(pid, kind, 'error', `Не удалось запустить ${CLAUDE_CMD}: ${e.message}`); return finish(false, new Error('Claude Code не запустился')); }
    r.child = child;
    const onLine = line => {
      let ev;
      try { ev = JSON.parse(line); } catch { if (/no conversation found/i.test(line)) noSession = true; act(pid, kind, 'info', line); return; }
      if (ev.session_id) saveSession(ev.session_id);
      if (ev.type === 'system' && ev.subtype === 'init') act(pid, kind, 'info', `Claude подключён · ${ev.model || ''}${FULL_ACCESS ? ' · полный доступ к ПК' : ''}`);
      else if (ev.type === 'assistant') {
        for (const c of ev.message?.content || []) {
          if (c.type === 'text' && c.text.trim()) act(pid, kind, 'text', c.text.trim().replace(/```stack-json[\s\S]*?(```|$)/, '📦 [обновление архитектуры]'));
          else if (c.type === 'tool_use') act(pid, kind, 'tool', describeTool(c, cwd));
          else if (c.type === 'thinking') act(pid, kind, 'think', 'думает…');
        }
      } else if (ev.type === 'user') {
        for (const c of ev.message?.content || []) if (c.type === 'tool_result' && c.is_error) act(pid, kind, 'error', 'инструмент: ' + toText(c.content).slice(0, 300));
      } else if (ev.type === 'result') {
        result = typeof ev.result === 'string' ? ev.result : '';
        isErr = !!ev.is_error || (ev.subtype && ev.subtype !== 'success');
        if (isErr && /no conversation found/i.test(result)) noSession = true;
        const secs = Math.round((ev.duration_ms || 0) / 1000);
        if (!noSession) act(pid, kind, isErr ? 'error' : 'done', isErr ? `❌ ${ev.subtype || 'ошибка'}: ${result.slice(0, 300)}` : `✅ ${title} — ${secs} с`);
      }
    };
    child.stdout.on('data', d => {
      buf += d; let i;
      while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (line) onLine(line); }
    });
    child.stderr.on('data', d => String(d).split(/\r?\n/).filter(s => s.trim()).forEach(l => {
      if (/no conversation found/i.test(l)) noSession = true; else act(pid, kind, 'error', l);
    }));
    child.on('error', e => { act(pid, kind, 'error', `Не удалось запустить «${CLAUDE_CMD}»: ${e.message}`); finish(false, new Error('Claude Code не запустился: ' + e.message)); });
    child.on('close', code => {
      if (buf.trim()) onLine(buf.trim());
      if (noSession && !retried) {
        const cur = loadProject(pid); if (cur) { cur.sessionId = null; saveProject(cur); }
        act(pid, kind, 'info', 'старая сессия не найдена — начинаю новую');
        settled = true; running.delete(pid); log.end();
        return runClaude(pid, { prompt, kind, title, edits }, true).then(resolve, reject);
      }
      if (code === 0 && !isErr && result !== null) finish(true, result);
      else finish(false, new Error(isErr ? String(result || 'ошибка').slice(0, 300)
        : result === null ? `Claude завершился (код ${code}) без ответа${r.stopped ? ' — остановлен' : ''}` : `код ${code}`));
    });
    child.stdin.on('error', () => {});
    child.stdin.end(prompt);
  });
}

// ---------- Промпты
const SCHEMA = `{
 "title":"короткое название","summary":"2–3 предложения: что это и для кого",
 "cards":[{"id":"kebab-id","layer":0,"category":"platform|frontend|backend|database|engine|ai|auth|hosting|tools|assets|other","name":"технология","why":"одно предложение","alternatives":["…","…"]}],
 "links":[{"from":"кто-вызывает","to":"кого-вызывают","label":"REST /api/x, SQL, WebSocket…","kind":"http|ws|sql|queue|sdk|file|cdn"}],
 "setups":[{"id":"min","title":"Минимальный","summary":"…","users":"до 100 в день","monthlyCost":"$0","capacityRps":20,"baseLatencyMs":300,"choices":{"card-id":"технология или —"}},{"id":"mid",…},{"id":"max",…}],
 "endpoints":[{"group":"Авторизация","method":"POST","path":"/api/auth/login","desc":"…","auth":false,"flow":["client","api","db","api","client"]}],
 "warnings":[{"severity":"critical|high|medium|low","type":"security|architecture|performance|cost|reliability","title":"…","detail":"в чём риск","fix":"как исправить","cards":["card-id"]}]
}`;
const RULES = `Правила для JSON: 6–14 карточек; layer 0 клиент, 1 вход/API/авторизация, 2 логика/сервисы/ИИ, 3 данные/инфраструктура.
links — кто кого вызывает, только существующие id, каждая карточка хотя бы в одной связи.
setups — ровно три (min, mid, max) с реалистичными capacityRps и baseLatencyMs; choices — технология каждой карточки в этом сетапе («—», если не нужна).
endpoints — 6–20 основных запросов, СГРУППИРОВАННЫХ по group (Авторизация, Пользователи, Контент, Админка, Файлы…); flow — путь запроса по id туда и обратно; auth — нужна ли авторизация. Нет бэкенда — пустой массив.
warnings — 3–8 реальных рисков ИМЕННО этого проекта: уязвимости (OWASP: инъекции, авторизация/IDOR, загрузка файлов, секреты, CORS, rate limit, XSS), проблемы архитектуры (единая точка отказа, узкие места, нет кэша/очередей/бэкапов/мониторинга), стоимость.
Сохраняй id существующих карточек. Предпочитай бесплатные и open-source решения.`;
function chatPrompt(p, text, cardId) {
  const card = p.board.cards.find(c => c.id === cardId);
  return `[VR Stack Builder] Ты — Claude, архитектор и разработчик. Пользователь говорит с тобой голосом из VR-шлема или пишет с ПК.
Проект: «${p.title}». Рабочая папка проекта: ${workAbs(p)}
${FULL_ACCESS ? `У тебя полный доступ к компьютеру пользователя (Windows, домашняя папка ${HOME}): файлы, команды, программы. Используй инструменты, когда пользователь просит что-то сделать на ПК. Перед необратимыми действиями (удаление, перезапись важного, отправка данных наружу) сначала спроси.` : 'Не изменяй файлы без явной просьбы.'}
Проект под контролем версий Git: VR Stack Builder сам делает коммит после каждого твоего шага — сам не коммить и не меняй историю.
Отвечай по-русски, по делу и коротко (до ~8 предложений), если не просят подробно.
Если сообщение задаёт новую идею или меняет архитектуру (стек, связи, сетапы, эндпоинты, риски) — В САМОМ КОНЦЕ ответа добавь блок:
\`\`\`stack-json
{ полный JSON проекта }
\`\`\`
Если архитектура не меняется — блок не добавляй. Схема:
${SCHEMA}
${RULES}

Текущая архитектура (пользователь мог менять её вручную; пусто — проекта ещё нет):
${JSON.stringify(forAI(p.board))}
Выбранный сетап: ${p.board.activeSetup}${card ? `\nПользователь выделил карточку: ${card.id} («${card.name}»)` : ''}

Сообщение пользователя:
${text}`;
}
const specPrompt = p => `[VR Stack Builder] Составь полное техническое задание (Markdown, по-русски) для проекта «${p.title}» с учётом всей нашей переписки.
Архитектура: ${JSON.stringify(forAI(p.board))}
Сетап для реализации: ${p.board.activeSetup}.
Структура: # Название; ## Идея и цель; ## Платформа и ограничения; ## Стек (таблица); ## Архитектура (кто кого вызывает, mermaid-диаграмма);
## Сетапы (таблица min/mid/max, выбранный отмечен); ## API (по группам: метод | путь | описание | авторизация);
## Безопасность и риски (из warnings + как закрываем); ## Функциональные требования (MVP отмечен); ## Нефункциональные; ## Модель данных;
## Структура проекта; ## Этапы MVP → v1 → дальше; ## Инструкции для ИИ-разработчика.
Ответь ТОЛЬКО Markdown-документом, без вступления и без блока stack-json. Не используй инструменты.`;
const implPrompt = p => `[VR Stack Builder] Реализуй проект по SPEC.md в рабочей папке ${workAbs(p)}. Сетап: ${p.board.activeSetup}.
Работай поэтапно; перед каждым крупным шагом пиши одну короткую строку, что делаешь. Закрой риски из раздела «Безопасность».
Установи зависимости и прогони тесты. В конце — README.md на русском (как запустить) и короткий отчёт: что сделано, как запустить, что осталось.`;

function applyBoardFrom(p, text) {
  let m = text.match(/```stack-json\s*([\s\S]*?)```/) || text.match(/```json\s*(\{[\s\S]*?"cards"[\s\S]*?)```/);
  let raw = m?.[1];
  if (!m && /^\s*\{[\s\S]*"cards"[\s\S]*\}\s*$/.test(text)) raw = text;
  const display = (m ? text.replace(m[0], '') : raw ? '' : text).trim();
  if (!raw) return { display, changed: false };
  try {
    const nb = JSON.parse(raw.slice(raw.indexOf('{'), raw.lastIndexOf('}') + 1));
    const old = new Map(p.board.cards.map(c => [c.id, c]));
    nb.cards = (nb.cards || []).map(c => { const o = old.get(cleanId(c.id)); return o ? { ...c, pos: o.pos, rot: o.rot, pos2d: o.pos2d } : c; });
    p.board = normBoard({ ...nb, activeSetup: p.board.activeSetup });
    if (!p.title || p.title === 'Новый проект') p.title = p.board.title || p.title;
    broadcast({ type: 'projects' });
    return { display: display || '✅ Архитектура обновлена.', changed: true };
  } catch (e) {
    return { display: (display ? display + '\n\n' : '') + '⚠ Не смог разобрать JSON архитектуры: ' + e.message, changed: false };
  }
}

async function doChat(pid, text, cardId) {
  let p = mustProject(pid);
  addChat(p, 'user', text); saveProject(p);
  try {
    const res = await runClaude(pid, { prompt: chatPrompt(p, text, cardId), kind: 'chat', title: 'Claude отвечает', edits: true });
    p = mustProject(pid);
    const { display, changed } = applyBoardFrom(p, res);
    addChat(p, 'assistant', display, changed ? { boardChanged: true } : {});
    saveProject(p);
    snapshot(pid, `${changed ? 'Архитектура' : 'Claude'}: ${shortTitle(text)}\n\n${display.slice(0, 1500)}`);
  } catch (e) { p = mustProject(pid); addChat(p, 'system', '❌ ' + e.message); saveProject(p); }
}
async function doSpec(pid) {
  let p = mustProject(pid);
  if (!p.board.cards.length) throw new Error('Архитектуры пока нет — сначала расскажи идею');
  addChat(p, 'user', '📄 Составь полное ТЗ'); saveProject(p);
  try {
    const md = (await runClaude(pid, { prompt: specPrompt(p), kind: 'spec', title: 'Пишу ТЗ' })).replace(/^```(?:markdown|md)?\s*\n/, '').replace(/\n```\s*$/, '');
    p = mustProject(pid);
    fs.writeFileSync(path.join(workAbs(p), 'SPEC.md'), md);
    const copy = `${stamp()}-${p.id}.md`;
    fs.writeFileSync(path.join(D.specs, copy), md);
    snapshot(pid, 'ТЗ: SPEC.md обновлён');
    addChat(p, 'assistant', `📄 ТЗ готово (${md.length} символов) и сохранено:\n${path.join(workAbs(p), 'SPEC.md')}\nКопия: specs/${copy}`, { spec: true });
    saveProject(p);
  } catch (e) { p = mustProject(pid); addChat(p, 'system', '❌ ' + e.message); saveProject(p); }
}
async function doImplement(pid) {
  let p = mustProject(pid);
  if (!fs.existsSync(path.join(workAbs(p), 'SPEC.md'))) throw new Error('Сначала сформируй ТЗ (SPEC.md)');
  addChat(p, 'user', '🤖 Реализуй проект по SPEC.md'); saveProject(p);
  await snapshot(pid, 'Перед реализацией (автосохранение)');
  try {
    const res = await runClaude(pid, { prompt: implPrompt(p), kind: 'implement', title: 'Пишу код', edits: true });
    p = mustProject(pid); addChat(p, 'assistant', res || '✅ Готово'); saveProject(p);
    snapshot(pid, `Реализация: ${shortTitle(res.split('\n')[0]) || 'код от Claude'}\n\n${res.slice(0, 1500)}`);
  } catch (e) { p = mustProject(pid); addChat(p, 'system', '❌ ' + e.message); saveProject(p); snapshot(pid, 'Реализация прервана: ' + shortTitle(e.message)); }
}

// ---------- Откат к версии
async function restoreVersion(pid, hash) {
  if (running.has(pid)) throw Object.assign(new Error('Claude сейчас работает — дождись или останови'), { code: 409 });
  if (!/^[0-9a-f]{4,40}$/i.test(hash)) throw new Error('Неверная версия');
  return gitQueue(pid, async () => {
    let p = mustProject(pid);
    const cwd = workAbs(p);
    await snapshotNow(p, 'Автосохранение перед откатом');
    const info = (await git(cwd, ['log', '-1', '--pretty=format:%h|%s', hash])).out.split('|');
    const r = await git(cwd, ['restore', `--source=${hash}`, '--staged', '--worktree', '--', '.']);
    if (r.code !== 0) throw new Error('git: ' + r.err.trim());
    try {
      const arch = JSON.parse(fs.readFileSync(path.join(cwd, '.vrsb', 'architecture.json'), 'utf8'));
      const old = new Map(p.board.cards.map(c => [c.id, c]));
      arch.cards = (arch.cards || []).map(c => { const o = old.get(c.id); return o ? { ...c, pos: o.pos, rot: o.rot, pos2d: o.pos2d } : c; });
      p.board = normBoard(arch);
    } catch {}
    addChat(p, 'system', `⏪ Проект откатан к версии ${info[0]}: ${info.slice(1).join('|')}`);
    saveProject(p);
    return snapshotNow(p, `Откат к ${info[0]}: ${info.slice(1).join('|')}`);
  });
}

// ---------- Перенос проектов в выбранную папку
function sessionDir(abs) { return path.join(HOME, '.claude', 'projects', abs.replace(/[^a-zA-Z0-9]/g, '-')); }
function copySession(p, from, to) {
  if (!p.sessionId) return;
  const src = path.join(sessionDir(from), p.sessionId + '.jsonl');
  try { if (fs.existsSync(src)) { fs.mkdirSync(sessionDir(to), { recursive: true }); fs.copyFileSync(src, path.join(sessionDir(to), p.sessionId + '.jsonl')); } } catch {}
}
// папка проекта пропала, но в новой папке проектов есть одноимённая — подключаем её
function relinkProject(p, root) {
  const from = workAbs(p);
  if (fs.existsSync(from)) return null;
  const cand = path.join(root, path.basename(from));
  if (!fs.existsSync(cand)) return null;
  copySession(p, from, cand);
  p.workDir = cand; saveProject(p);
  return cand;
}
function moveProject(p, root) {
  const from = workAbs(p);
  if (path.resolve(path.dirname(from)) === path.resolve(root)) return null;
  if (!fs.existsSync(from)) return relinkProject(p, root);
  let to = path.join(root, path.basename(from)), k = 2;
  while (fs.existsSync(to)) to = path.join(root, `${path.basename(from)}-${k++}`);
  if (fs.existsSync(from)) {
    try { fs.renameSync(from, to); }
    catch (e) { if (e.code !== 'EXDEV') throw e; fs.cpSync(from, to, { recursive: true }); fs.rmSync(from, { recursive: true, force: true }); }
  }
  copySession(p, from, to); // сессия Claude привязана к папке — копируем, чтобы чат продолжался
  p.workDir = to; saveProject(p);
  return to;
}

// ---------- Распознавание речи (Gemini, только STT)
async function transcribe(b64) {
  const key = process.env.GEMINI_API_KEY;
  if (!key) throw new Error('Для голоса нужен GEMINI_API_KEY в .env (или пиши текстом с ПК)');
  let lastErr;
  for (const model of STT_MODELS) {
    try {
      const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'x-goog-api-key': key },
        body: JSON.stringify({ contents: [{ role: 'user', parts: [
          { text: 'Дословно транскрибируй речь из аудио (русский, украинский или английский). Верни только распознанный текст.' },
          { inlineData: { mimeType: 'audio/wav', data: b64 } }] }], generationConfig: { temperature: 0 } }),
        signal: AbortSignal.timeout(60000),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { lastErr = new Error(`STT ${model}: ${j.error?.message || r.status}`); continue; }
      const text = (j.candidates?.[0]?.content?.parts || []).filter(p => !p.thought).map(p => p.text || '').join('').trim();
      if (text) return text;
      lastErr = new Error('Речь не распознана');
    } catch (e) { lastErr = e; }
  }
  throw lastErr || new Error('STT недоступен');
}

// ---------- HTTP
function send(res, code, body, type = 'application/json; charset=utf-8') {
  res.writeHead(code, { 'Content-Type': type, 'Cache-Control': 'no-store' });
  res.end(typeof body === 'string' || Buffer.isBuffer(body) ? body : JSON.stringify(body));
}
function readBody(req, limit = 30e6) {
  return new Promise((resolve, reject) => {
    const chunks = []; let size = 0;
    req.on('data', c => { size += c.length; if (size > limit) { reject(new Error('Слишком большой запрос')); req.destroy(); } else chunks.push(c); });
    req.on('end', () => { const s = Buffer.concat(chunks).toString('utf8'); try { resolve(s ? JSON.parse(s) : {}); } catch { reject(new Error('Некорректный JSON')); } });
    req.on('error', reject);
  });
}
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.wav': 'audio/wav' };
function serveStatic(res, p) {
  if (p === '/' || p === '/vr') p = '/index.html';
  if (p === '/pc' || p === '/desk') p = '/pc.html';
  const file = path.normalize(path.join(D.public, decodeURIComponent(p)));
  if (!file.startsWith(D.public) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) return send(res, 404, 'Not found', 'text/plain');
  send(res, 200, fs.readFileSync(file), MIME[path.extname(file)] || 'application/octet-stream');
}
const fire = (pid, fn) => { if (running.has(pid)) throw Object.assign(new Error('Claude уже работает над этим проектом'), { code: 409 }); fn().catch(e => console.error(e)); };

async function api(req, res, p, url) {
  const M = req.method;
  if (M === 'POST' && p === '/api/auth') {
    const { pin } = await readBody(req);
    req.headers['x-pin'] = String(pin || '');
    return checkPin(req, url) ? send(res, 200, { ok: true }) : send(res, 401, { error: 'Неверный PIN' });
  }
  if (!checkPin(req, url)) return send(res, 401, { error: 'pin' });

  if (M === 'GET' && p === '/api/info') return send(res, 200, {
    engine: 'Claude Code', fullAccess: FULL_ACCESS, stt: STT_MODELS[0], hasKey: !!process.env.GEMINI_API_KEY,
    ips: lanIPs(), httpPort: HTTP_PORT, pin: isLocal(req) ? PIN : undefined, home: HOME, git: GIT,
    projectsRoot: projectsRoot(), rootChosen: !!settings.projectsRoot, suggestedRoot: path.join(HOME, 'Projects') });
  if (M === 'GET' && p === '/api/fs/dirs') {
    if (!isLocal(req)) return send(res, 403, { error: 'Выбор папки доступен только с самого ПК' });
    let dir = url.searchParams.get('path') || HOME;
    dir = path.resolve(dir);
    let dirs = [];
    try { dirs = fs.readdirSync(dir, { withFileTypes: true }).filter(d => d.isDirectory() && !d.name.startsWith('.') && !d.name.startsWith('$')).map(d => d.name).sort((a, b) => a.localeCompare(b)); }
    catch (e) { return send(res, 400, { error: 'Нет доступа к папке: ' + e.message }); }
    const drives = IS_WIN ? 'CDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map(l => l + ':\\').filter(d => { try { return fs.existsSync(d); } catch { return false; } }) : ['/'];
    const parent = path.dirname(dir) !== dir ? path.dirname(dir) : null;
    return send(res, 200, { path: dir, parent, dirs, drives, home: HOME });
  }
  if (M === 'POST' && p === '/api/settings') {
    if (!isLocal(req)) return send(res, 403, { error: 'Настройки меняются только с самого ПК' });
    const b = await readBody(req);
    const root = path.resolve(String(b.projectsRoot || ''));
    if (!b.projectsRoot || !path.isAbsolute(root)) throw new Error('Укажи полный путь к папке');
    fs.mkdirSync(root, { recursive: true });
    settings.projectsRoot = root; saveSettings();
    const moved = [], failed = [], relinked = [];
    for (const it of listProjects()) { const pr = loadProject(it.id); if (relinkProject(pr, root)) relinked.push(pr.title); }
    if (b.moveExisting) for (const it of listProjects()) {
      const pr = loadProject(it.id);
      if (running.has(pr.id)) { failed.push(`${pr.title}: Claude работает`); continue; }
      try { const to = moveProject(pr, root); if (to) moved.push(pr.title); } catch (e) { failed.push(`${pr.title}: ${e.message}`); }
    }
    broadcast({ type: 'projects' });
    if (current) broadcast({ type: 'project', pid: current, updatedAt: Date.now() });
    return send(res, 200, { projectsRoot: root, moved: [...relinked, ...moved], failed });
  }
  if (M === 'GET' && p === '/api/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive', 'X-Accel-Buffering': 'no' });
    res.write('retry: 2000\n\n');
    clients.add(res);
    req.on('close', () => clients.delete(res));
    return;
  }
  if (M === 'GET' && p === '/api/projects') return send(res, 200, { projects: listProjects(), current });
  if (M === 'POST' && p === '/api/projects') {
    const b = await readBody(req);
    const np = createProject(String(b.title || 'Новый проект').slice(0, 60));
    setCurrent(np.id);
    return send(res, 200, { id: np.id });
  }
  if (M === 'POST' && p === '/api/current') { const b = await readBody(req); mustProject(b.pid); setCurrent(b.pid); return send(res, 200, { ok: true }); }
  if (M === 'POST' && p === '/api/stt') { const b = await readBody(req); return send(res, 200, { text: await transcribe(b.audio) }); }

  const m = p.match(/^\/api\/p\/([a-z0-9_-]+)(?:\/([a-z]+))?$/);
  if (m) {
    const [, pid, action] = m;
    const by = req.headers['x-client'];
    if (!action && M === 'GET') {
      const pr = mustProject(pid);
      return send(res, 200, { ...pr, chat: pr.chat.slice(-300), busy: busyInfo(pid), workDirAbs: workAbs(pr), missing: !fs.existsSync(workAbs(pr)),
        resumeCmd: pr.sessionId ? `cd /d "${workAbs(pr)}" && claude --resume ${pr.sessionId}` : null,
        hasSpec: fs.existsSync(path.join(workAbs(pr), 'SPEC.md')) });
    }
    if (!action && M === 'PATCH') {
      const b = await readBody(req), pr = mustProject(pid);
      if (b.title) pr.title = String(b.title).slice(0, 60);
      saveProject(pr, by); broadcast({ type: 'projects' }); return send(res, 200, { ok: true });
    }
    if (action === 'board' && M === 'PUT') {
      const b = await readBody(req), pr = mustProject(pid);
      pr.board = normBoard(b); saveProject(pr, by);
      return send(res, 200, { updatedAt: pr.updatedAt });
    }
    if (action === 'chat' && M === 'POST') {
      const b = await readBody(req);
      let text = String(b.text || '').trim();
      if (!text && b.audio) { act(pid, 'stt', 'info', '🎤 распознаю речь…'); text = await transcribe(b.audio); }
      if (!text) throw new Error('Пустое сообщение');
      fire(pid, () => doChat(pid, text, b.cardId));
      return send(res, 200, { ok: true, text });
    }
    if (action === 'spec' && M === 'POST') { mustProject(pid); fire(pid, () => doSpec(pid)); return send(res, 200, { ok: true }); }
    if (action === 'spec' && M === 'GET') {
      const f = path.join(workAbs(mustProject(pid)), 'SPEC.md');
      return fs.existsSync(f) ? send(res, 200, fs.readFileSync(f, 'utf8'), 'text/plain; charset=utf-8') : send(res, 404, { error: 'ТЗ ещё нет' });
    }
    if (action === 'implement' && M === 'POST') {
      const pr = mustProject(pid);
      if (!fs.existsSync(path.join(workAbs(pr), 'SPEC.md'))) throw new Error('Сначала сформируй ТЗ');
      fire(pid, () => doImplement(pid)); return send(res, 200, { ok: true });
    }
    if (action === 'stop' && M === 'POST') {
      const r = running.get(pid);
      if (r?.child) { r.stopped = true; killTree(r.child); act(pid, r.kind, 'error', '⏹ остановлено пользователем'); }
      return send(res, 200, { ok: true });
    }
    if (action === 'history' && M === 'GET') return send(res, 200, await history(mustProject(pid)));
    if (action === 'commit' && M === 'POST') {
      if (!GIT) throw new Error('Git не установлен');
      const b = await readBody(req);
      const h = await snapshot(pid, String(b.message || 'Сохранено вручную').slice(0, 300));
      return send(res, 200, { hash: h, nothing: !h });
    }
    if (action === 'restore' && M === 'POST') { const b = await readBody(req); return send(res, 200, { hash: await restoreVersion(pid, String(b.hash || '')) }); }
    if (action === 'show' && M === 'GET') {
      const h = url.searchParams.get('hash') || '';
      if (!/^[0-9a-f]{4,40}$/i.test(h)) throw new Error('Неверная версия');
      const r = await git(workAbs(mustProject(pid)), ['show', '--stat', '--format=%h  %ci%n%n%B', h]);
      return send(res, 200, r.out.slice(0, 20000), 'text/plain; charset=utf-8');
    }
    if (action === 'activity' && M === 'GET') {
      const after = Number(url.searchParams.get('after')) || 0;
      return send(res, 200, { seq, events: activity.filter(e => e.pid === pid && e.seq > after).slice(-300) });
    }
  }
  send(res, 404, { error: 'Unknown API' });
}

const handler = async (req, res) => {
  let url;
  try {
    url = new URL(req.url, 'http://x');
    if (url.pathname.startsWith('/api/')) return await api(req, res, url.pathname, url);
    serveStatic(res, url.pathname);
  } catch (e) {
    if (e.code !== 429 && e.code !== 404 && e.code !== 409) console.error('  ошибка:', e.message);
    if (!res.headersSent) send(res, Number.isInteger(e.code) ? e.code : 500, { error: e.message });
  }
};

migrate();
if (GIT) for (const it of listProjects()) { const pr = loadProject(it.id); if (fs.existsSync(workAbs(pr))) gitQueue(pr.id, () => ensureRepo(pr)); }
const servers = [https.createServer(await getCert(), handler), http.createServer(handler)];
for (const s of servers) { s.requestTimeout = 0; s.headersTimeout = 60000; s.keepAliveTimeout = 65000; }
servers[1].listen(HTTP_PORT, '0.0.0.0');
servers[0].listen(PORT, '0.0.0.0', () => {
  console.log('\n VR Stack Builder v3 — движок: Claude Code' + (FULL_ACCESS ? ' (ПОЛНЫЙ ДОСТУП К ПК)' : ''));
  console.log(` Речь: ${process.env.GEMINI_API_KEY ? STT_MODELS[0] + ' (только распознавание)' : '(!) нет GEMINI_API_KEY — голос не работает'}`);
  console.log(`\n На ПК:     http://localhost:${HTTP_PORT}/pc`);
  for (const ip of lanIPs()) console.log(` В шлеме:   http://${ip}:${HTTP_PORT}`);
  console.log(`\n PIN для шлема: ${PIN}`);
  console.log(` Проектов: ${listProjects().length} · папка: ${projectsRoot()}${settings.projectsRoot ? '' : ' (не выбрана — выбери в ⚙ на ПК)'}`);
  console.log(` Git: ${GIT ? 'есть — версии сохраняются автоматически' : 'НЕ НАЙДЕН — история версий отключена'}\n`);
});
