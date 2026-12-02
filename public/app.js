import * as THREE from 'three';
import { VRButton } from 'three/addons/webxr/VRButton.js';
import { XRControllerModelFactory } from 'three/addons/webxr/XRControllerModelFactory.js';

const $ = id => document.getElementById(id);
const V = () => new THREE.Vector3();

// ================= API =================
async function api(path, body, method) {
  const r = await fetch(path, {
    method: method || (body ? 'POST' : 'GET'),
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

// ================= Сцена =================
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(devicePixelRatio);
renderer.setSize(innerWidth, innerHeight);
renderer.xr.enabled = true;
renderer.xr.setReferenceSpaceType('local-floor');
document.body.appendChild(renderer.domElement);
document.body.appendChild(VRButton.createButton(renderer));

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b0f17);
const camera = new THREE.PerspectiveCamera(80, innerWidth / innerHeight, 0.05, 100);
camera.position.set(0, 1.6, 0.9);
camera.lookAt(0, 1.4, -1);
scene.add(new THREE.GridHelper(20, 40, 0x30363d, 0x1c2128));
addEventListener('resize', () => {
  camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
});

// ================= Холсты с текстом =================
function canvasPlane(w, h, px = 512) {
  const canvas = document.createElement('canvas');
  canvas.width = px; canvas.height = Math.round(px * h / w);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(w, h),
    new THREE.MeshBasicMaterial({ map: tex, transparent: true, side: THREE.DoubleSide }));
  mesh.userData.canvas = canvas; mesh.userData.tex = tex;
  return mesh;
}
function wrapLines(ctx, text, maxW, maxLines = 99) {
  const lines = [];
  for (const para of String(text ?? '').split('\n')) {
    let cur = '';
    for (const w of para.split(/\s+/)) {
      const t = cur ? cur + ' ' + w : w;
      if (ctx.measureText(t).width > maxW && cur) { lines.push(cur); cur = w; } else cur = t;
    }
    lines.push(cur);
  }
  if (lines.length > maxLines) { lines.length = maxLines; lines[maxLines - 1] += '…'; }
  return lines;
}
function panelBg(ctx, W, H, fill, stroke, lw, r = 28) {
  ctx.clearRect(0, 0, W, H);
  ctx.beginPath(); ctx.roundRect(lw / 2 + 2, lw / 2 + 2, W - lw - 4, H - lw - 4, r);
  ctx.fillStyle = fill; ctx.fill();
  if (lw) { ctx.lineWidth = lw; ctx.strokeStyle = stroke; ctx.stroke(); }
}
function facePanel(group, x, y, z) {
  group.position.set(x, y, z);
  group.lookAt(0, 1.6, 0.15);
  scene.add(group);
  return group;
}

// ================= Состояние =================
const COLORS = { platform: '#a371f7', frontend: '#58a6ff', backend: '#3fb950', database: '#d29922', engine: '#f778ba',
  ai: '#ff7b72', auth: '#79c0ff', hosting: '#56d4dd', tools: '#8b949e', assets: '#e3b341', other: '#6e7681' };
const LINK_COLORS = { http: 0x58a6ff, ws: 0xa371f7, sql: 0xd29922, queue: 0xf778ba, sdk: 0x3fb950, file: 0x8b949e, cdn: 0x56d4dd };

let board = { cards: [], links: [], setups: [], endpoints: [], activeSetup: 'mid' };
let knownUpdatedAt = 0;
let selectedId = null;
let busy = false, recording = null, showLabels = true;
let lastSeq = 0, claudeThinking = null, runningJob = null, consoleDirty = true;
let trace = null;
const cardMeshes = new Map();
const interactables = [];

const activeSetup = () => board.setups?.find(s => s.id === board.activeSetup) || board.setups?.[1] || board.setups?.[0] || null;
function choiceFor(c) {
  const ch = activeSetup()?.choices?.[c.id];
  const unused = ch != null && /^(—|-|нет|не нужен|none|n\/a)\s*$/i.test(ch.trim());
  return { name: !unused && ch ? ch : c.name, unused };
}

// ================= Кнопки (универсальные) =================
const buttonMeshes = [];
function makeButton(parent, b, w, h, x, y) {
  const m = canvasPlane(w, h, Math.round(2400 * w));
  m.userData.button = b;
  m.position.set(x, y, 0.002);
  parent.add(m); buttonMeshes.push(m);
  drawButton(m);
  return m;
}
function dropButtons(pred) {
  for (let i = buttonMeshes.length - 1; i >= 0; i--) {
    const m = buttonMeshes[i];
    if (!pred(m)) continue;
    m.parent?.remove(m); m.geometry.dispose(); m.material.map.dispose(); m.material.dispose();
    buttonMeshes.splice(i, 1);
  }
}
function drawButton(m) {
  const b = m.userData.button, cv = m.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  const label = typeof b.label === 'function' ? b.label() : b.label;
  const active = b.active?.() || false;
  const disabled = b.disabled?.() || false;
  const fill = b.danger?.() ? '#da3633' : active ? '#1f6feb' : m.userData.hover && !disabled ? '#2d333b' : '#21262d';
  panelBg(ctx, W, H, fill, active ? '#58a6ff' : '#444c56', 4, Math.min(24, H / 3));
  ctx.globalAlpha = disabled ? 0.38 : 1;
  ctx.fillStyle = '#e6edf3'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  let fs = Math.round(H * 0.42);
  ctx.font = `bold ${fs}px system-ui`;
  while (ctx.measureText(label).width > W - 24 && fs > 12) { fs -= 2; ctx.font = `bold ${fs}px system-ui`; }
  ctx.fillText(label, W / 2, H / 2 + 2);
  ctx.globalAlpha = 1; ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
  m.userData.tex.needsUpdate = true;
}
const redrawButtons = () => buttonMeshes.forEach(drawButton);
function refreshInteractables() {
  interactables.length = 0;
  interactables.push(...buttonMeshes, ...cardMeshes.values());
}

// ================= Центральная панель управления =================
const panel = facePanel(new THREE.Group(), 0, 0.98, -0.5);
const statusMesh = canvasPlane(0.58, 0.11, 1024);
statusMesh.position.set(0, 0.16, 0);
panel.add(statusMesh);
const needsSel = () => !selectedId || busy || !!recording;
const CONTROL = [
  { id: 'idea', label: () => recording === 'idea' ? '⏹ Стоп' : '🎤 Идея', danger: () => recording === 'idea', disabled: () => (busy || recording) && recording !== 'idea' },
  { id: 'edit', label: () => recording === 'edit' ? '⏹ Стоп' : '🎤 Правка', danger: () => recording === 'edit', disabled: () => (busy || recording) && recording !== 'edit' },
  { id: 'alt', label: '⇄ Альтернатива', disabled: needsSel },
  { id: 'del', label: '✕ Удалить', disabled: needsSel },
  { id: 'spec', label: '📄 ТЗ → ПК', disabled: () => busy || !!recording },
  { id: 'claude', label: '🤖 Claude, делай', disabled: () => busy || !!recording },
  { id: 'labels', label: () => showLabels ? '🏷 Подписи: вкл' : '🏷 Подписи: выкл' },
  { id: 'relayout', label: '🔄 Расставить' },
  { id: 'stop', label: '⏹ Стоп Claude', disabled: () => !runningJob },
];
CONTROL.forEach((b, i) => makeButton(panel, b, 0.18, 0.06, -0.19 + (i % 3) * 0.19, 0.07 - Math.floor(i / 3) * 0.07));

function setStatus(text, color) {
  $('status').textContent = text;
  const cv = statusMesh.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  panelBg(ctx, W, H, '#0d1117ee', color || (busy ? '#d29922' : recording ? '#da3633' : '#30363d'), 6);
  ctx.fillStyle = '#e6edf3'; ctx.font = '32px system-ui';
  wrapLines(ctx, text, W - 60, 4).forEach((l, i) => ctx.fillText(l, 30, 48 + i * 38));
  statusMesh.userData.tex.needsUpdate = true;
}

// ================= Заголовок проекта =================
const titleMesh = canvasPlane(1.3, 0.2, 1024);
titleMesh.position.set(0, 2.42, -1.7);
titleMesh.lookAt(0, 1.6, 0);
scene.add(titleMesh);
function drawTitle() {
  const cv = titleMesh.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  panelBg(ctx, W, H, '#0d1117ee', '#30363d', 4);
  ctx.fillStyle = '#e6edf3'; ctx.font = 'bold 46px system-ui';
  ctx.fillText(board.title || 'Нажми «🎤 Идея» и расскажи, что хочешь сделать', 32, 62);
  ctx.fillStyle = '#9da7b3'; ctx.font = '25px system-ui';
  wrapLines(ctx, board.summary || '', W - 64, 3).forEach((l, i) => ctx.fillText(l, 32, 102 + i * 30));
  titleMesh.userData.tex.needsUpdate = true;
}

// ================= Консоль Claude (слева) =================
const consoleGroup = facePanel(new THREE.Group(), -0.8, 1.2, -0.42);
const consoleMesh = canvasPlane(0.72, 0.66, 1024);
consoleGroup.add(consoleMesh);
const consoleLines = [];
const KIND = {
  start: ['#58a6ff', ''], info: ['#8b949e', ''], text: ['#e6edf3', '💬 '], tool: ['#d2a8ff', '🔧 '],
  think: ['#6e7681', '… '], error: ['#ff7b72', '⚠ '], done: ['#3fb950', ''],
};
function drawConsole() {
  consoleDirty = false;
  const cv = consoleMesh.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  const live = claudeThinking || runningJob;
  panelBg(ctx, W, H, '#05080dF0', live ? '#d29922' : '#30363d', 6, 24);
  ctx.fillStyle = live ? '#d29922' : '#8b949e'; ctx.font = 'bold 30px system-ui';
  ctx.fillText(live ? `● Claude работает: ${claudeThinking || runningJob.title}` : 'Claude Code — живой процесс', 28, 50);
  ctx.font = '22px ui-monospace, monospace';
  const rows = [];
  for (const e of consoleLines.slice(-60)) {
    const [color, prefix] = KIND[e.kind] || KIND.info;
    const t = new Date(e.ts).toLocaleTimeString().slice(0, 5);
    wrapLines(ctx, `${t} ${prefix}${e.text}`, W - 56, 4).forEach((l, i) => rows.push([color, i ? '      ' + l : l]));
  }
  const maxRows = Math.floor((H - 90) / 28);
  rows.slice(-maxRows).forEach(([c, l], i) => { ctx.fillStyle = c; ctx.fillText(l, 28, 96 + i * 28); });
  if (!rows.length) { ctx.fillStyle = '#6e7681'; ctx.fillText('Здесь будет видно каждое действие Claude.', 28, 100); }
  consoleMesh.userData.tex.needsUpdate = true;
}
async function pollActivity() {
  try {
    const r = await api(`/api/activity?after=${lastSeq}`);
    if (r.seq < lastSeq) lastSeq = 0; // сервер перезапущен
    for (let e of r.events) {
      if (e.kind === 'text' && /^\s*[{[]/.test(e.text)) e = { ...e, kind: 'info', text: '📦 получен ответ с архитектурой' };
      consoleLines.push(e); lastSeq = Math.max(lastSeq, e.seq);
    }
    if (consoleLines.length > 300) consoleLines.splice(0, consoleLines.length - 300);
    const jobs = await api('/api/jobs');
    const rj = jobs.find(j => j.status === 'running' && j.kind === 'implement') || null;
    const changed = r.events.length || (r.thinking !== claudeThinking) || ((rj?.id) !== (runningJob?.id));
    claudeThinking = r.thinking; runningJob = rj;
    if (changed) { consoleDirty = true; redrawButtons(); }
  } catch {}
}

// ================= Карточки =================
function drawCard(mesh) {
  const c = mesh.userData.card, cv = mesh.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  const col = COLORS[c.category] || COLORS.other;
  const sel = c.id === selectedId;
  const { name, unused } = choiceFor(c);
  ctx.globalAlpha = 1;
  panelBg(ctx, W, H, sel ? '#1f2a3a' : '#161b22', sel ? '#ffffff' : col, sel ? 12 : mesh.userData.hover ? 8 : 4);
  ctx.globalAlpha = unused ? 0.4 : 1;
  ctx.fillStyle = col; ctx.font = 'bold 22px system-ui'; ctx.fillText(c.category.toUpperCase(), 26, 44);
  ctx.fillStyle = '#e6edf3'; ctx.font = 'bold 42px system-ui';
  ctx.fillText(wrapLines(ctx, name, W - 52, 1)[0], 26, 96);
  ctx.fillStyle = '#c9d1d9'; ctx.font = '24px system-ui';
  const why = unused ? 'Не нужен в этом сетапе' : name !== c.name ? `${c.why} (в др. сетапах: ${c.name})` : c.why;
  wrapLines(ctx, why, W - 52, 4).forEach((l, i) => ctx.fillText(l, 26, 138 + i * 29));
  if (c.alternatives?.length) {
    ctx.fillStyle = '#8b949e'; ctx.font = '20px system-ui';
    ctx.fillText(wrapLines(ctx, 'Альт.: ' + c.alternatives.join(', '), W - 52, 1)[0], 26, H - 20);
  }
  ctx.globalAlpha = 1;
  mesh.userData.tex.needsUpdate = true;
}
const redrawCards = () => cardMeshes.forEach(drawCard);

function layout(force) {
  const byLayer = new Map();
  for (const c of board.cards) { if (!byLayer.has(c.layer)) byLayer.set(c.layer, []); byLayer.get(c.layer).push(c); }
  const layers = [...byLayer.keys()].sort((a, b) => a - b);
  layers.forEach((ly, li) => {
    const col = byLayer.get(ly);
    const base = layers.length === 1 ? 0 : (-1 + 2 * li / (layers.length - 1)) * 0.95;
    col.forEach((c, k) => {
      const m = cardMeshes.get(c.id);
      if (!m || (c.pos && c.rot && !force)) return;
      const sub = Math.floor(k / 4), idx = k % 4, n = Math.min(4, col.length - sub * 4);
      const a = base + sub * 0.2 * (base < 0 ? -1 : 1);
      const r = 1.8 + sub * 0.05, y = 1.55 + ((n - 1) / 2 - idx) * 0.3;
      m.position.set(Math.sin(a) * r, y, -Math.cos(a) * r);
      m.lookAt(0, y, 0);
      c.pos = m.position.toArray(); c.rot = m.quaternion.toArray();
    });
  });
}

function rebuildCards() {
  for (const m of cardMeshes.values()) { m.parent?.remove(m); m.geometry.dispose(); m.material.map.dispose(); m.material.dispose(); }
  cardMeshes.clear();
  for (const c of board.cards) {
    const m = canvasPlane(0.38, 0.24);
    m.userData.card = c; m.userData.pulse = 0; m.userData.flash = 0;
    if (c.pos && c.rot) { m.position.fromArray(c.pos); m.quaternion.fromArray(c.rot); }
    scene.add(m); cardMeshes.set(c.id, m);
  }
  layout(false);
  if (selectedId && !cardMeshes.has(selectedId)) selectedId = null;
  redrawCards(); rebuildLinks(); rebuildEndpointButtons(); drawTitle(); drawSimInfo();
  refreshInteractables();
}

// ================= Связи между карточками =================
const linkObjs = [];
const coneGeo = new THREE.ConeGeometry(0.016, 0.045, 10);
function labelSprite(text, color) {
  const cv = document.createElement('canvas'); const ctx = cv.getContext('2d');
  ctx.font = 'bold 30px system-ui';
  cv.width = Math.min(1024, Math.ceil(ctx.measureText(text).width) + 36); cv.height = 48;
  ctx.font = 'bold 30px system-ui';
  ctx.fillStyle = '#0d1117e0'; ctx.beginPath(); ctx.roundRect(0, 0, cv.width, cv.height, 14); ctx.fill();
  ctx.fillStyle = color; ctx.textBaseline = 'middle'; ctx.fillText(text, 18, 26);
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false }));
  s.scale.set(cv.width / 48 * 0.032, 0.032, 1);
  s.renderOrder = 5;
  return s;
}
function rebuildLinks() {
  for (const o of linkObjs) {
    scene.remove(o.line, o.cone, o.label);
    o.line.geometry.dispose(); o.line.material.dispose(); o.cone.material.dispose();
    o.label.material.map.dispose(); o.label.material.dispose();
  }
  linkObjs.length = 0;
  for (const l of board.links || []) {
    if (!cardMeshes.has(l.from) || !cardMeshes.has(l.to)) continue;
    const color = LINK_COLORS[l.kind] ?? 0x8b949e;
    const geo = new THREE.BufferGeometry().setFromPoints([V(), V()]);
    const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.75 }));
    const cone = new THREE.Mesh(coneGeo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.9 }));
    const label = labelSprite(l.label || l.kind, '#' + color.toString(16).padStart(6, '0'));
    label.visible = showLabels;
    scene.add(line, cone, label);
    linkObjs.push({ link: l, line, cone, label });
  }
}
const _a = V(), _b = V(), _d = V(), _up = new THREE.Vector3(0, 1, 0);
function updateLinks() {
  const hl = trace ? new Set(trace.path.slice(0, -1).map((id, i) => id + '>' + trace.path[i + 1])) : null;
  for (const o of linkObjs) {
    cardMeshes.get(o.link.from).getWorldPosition(_a);
    cardMeshes.get(o.link.to).getWorldPosition(_b);
    const pos = o.line.geometry.attributes.position;
    pos.setXYZ(0, _a.x, _a.y, _a.z); pos.setXYZ(1, _b.x, _b.y, _b.z); pos.needsUpdate = true;
    o.line.geometry.computeBoundingSphere();
    _d.subVectors(_b, _a).normalize();
    o.cone.position.lerpVectors(_a, _b, 0.72);
    o.cone.quaternion.setFromUnitVectors(_up, _d);
    o.label.position.lerpVectors(_a, _b, 0.5); o.label.position.y += 0.03;
    const on = !hl || hl.has(o.link.from + '>' + o.link.to) || hl.has(o.link.to + '>' + o.link.from);
    o.line.material.opacity = on ? (hl ? 1 : 0.75) : 0.12;
    o.cone.material.opacity = on ? 0.9 : 0.12;
    o.label.visible = showLabels && on;
  }
}

// ================= Симуляция (справа) =================
const simGroup = facePanel(new THREE.Group(), 0.8, 1.2, -0.42);
const simBg = new THREE.Mesh(new THREE.PlaneGeometry(0.74, 0.8), new THREE.MeshBasicMaterial({ color: 0x05080d, transparent: true, opacity: 0.9 }));
simBg.position.z = -0.003;
simGroup.add(simBg);
const simInfo = canvasPlane(0.7, 0.27, 1024);
simInfo.position.set(0, 0.25, 0);
simGroup.add(simInfo);

const LOADS = [1, 5, 20, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000];
const sim = { running: false, loadIdx: 3, served: 0, failed: 0, lats: [], acc: 0 };
function metrics() {
  const s = activeSetup(); if (!s) return null;
  const L = LOADS[sim.loadIdx], cap = Math.max(1, s.capacityRps), u = L / cap;
  const lat = s.baseLatencyMs / (1 - Math.min(u, 0.95));
  const err = u > 1 ? 1 - 1 / u : 0;
  return { s, L, cap, u, lat, err };
}
function drawSimInfo() {
  const cv = simInfo.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  const m = metrics();
  panelBg(ctx, W, H, '#0d1117', m && sim.running && m.u > 1 ? '#da3633' : '#30363d', 4, 20);
  ctx.fillStyle = '#e6edf3'; ctx.font = 'bold 32px system-ui';
  if (!m) {
    ctx.fillText('Симуляция', 26, 48);
    ctx.font = '24px system-ui'; ctx.fillStyle = '#9da7b3';
    wrapLines(ctx, 'Надиктуй идею — Claude предложит три сетапа (мин / сред / макс), и тут можно будет прогнать нагрузку.', W - 52).forEach((l, i) => ctx.fillText(l, 26, 90 + i * 30));
  } else {
    const { s, L, u, lat, err } = m;
    ctx.fillText(`${s.title} · ${s.monthlyCost || '?'} / мес`, 26, 46);
    ctx.font = '22px system-ui'; ctx.fillStyle = '#9da7b3';
    wrapLines(ctx, `${s.users ? s.users + '. ' : ''}${s.summary}`, W - 52, 2).forEach((l, i) => ctx.fillText(l, 26, 78 + i * 26));
    const p = sim.lats.slice().sort((a, b) => a - b);
    const p95 = p.length ? p[Math.floor(p.length * 0.95)] : 0;
    const total = sim.served + sim.failed;
    const rows = [
      ['Нагрузка', `${L.toLocaleString()} rps`, '#e6edf3'],
      ['Выдержит', `${s.capacityRps.toLocaleString()} rps`, '#e6edf3'],
      ['Загрузка', `${Math.round(u * 100)}%`, u > 1 ? '#ff7b72' : u > 0.7 ? '#d29922' : '#3fb950'],
      ['Задержка', `~${Math.round(lat)} мс${p95 ? ` · p95 ${Math.round(p95)}` : ''}`, lat > 1000 ? '#ff7b72' : '#e6edf3'],
      ['Ошибки', `${(err * 100).toFixed(1)}%${total ? ` · ${sim.failed}/${total}` : ''}`, err > 0 ? '#ff7b72' : '#3fb950'],
      ['Статус', sim.running ? (u > 1 ? 'ПЕРЕГРУЗ' : u > 0.7 ? 'на пределе' : 'норма') : 'пауза', u > 1 ? '#ff7b72' : '#8b949e'],
    ];
    ctx.font = 'bold 24px system-ui';
    rows.forEach(([k, v, c], i) => {
      const x = 26 + (i % 2) * (W / 2), y = 150 + Math.floor(i / 2) * 36;
      ctx.fillStyle = '#8b949e'; ctx.fillText(k, x, y);
      ctx.fillStyle = c; ctx.fillText(v, x + 150, y);
    });
  }
  simInfo.userData.tex.needsUpdate = true;
}
const setupBtn = (id, label) => ({ id: 'setup:' + id, label, active: () => board.activeSetup === id, disabled: () => !board.setups?.some(s => s.id === id) });
[setupBtn('min', 'Минимальный'), setupBtn('mid', 'Средний'), setupBtn('max', 'Максимальный')]
  .forEach((b, i) => makeButton(simGroup, b, 0.225, 0.055, -0.235 + i * 0.235, 0.075));
[{ id: 'load:-', label: '− нагрузка' }, { id: 'sim', label: () => sim.running ? '⏸ Пауза' : '▶ Симуляция', active: () => sim.running }, { id: 'load:+', label: '+ нагрузка' }]
  .forEach((b, i) => makeButton(simGroup, b, 0.225, 0.055, -0.235 + i * 0.235, 0.01));
const epTitle = canvasPlane(0.7, 0.04, 1024);
epTitle.position.set(0, -0.045, 0.001);
simGroup.add(epTitle);
function rebuildEndpointButtons() {
  dropButtons(m => m.userData.button.id.startsWith('ep:'));
  const eps = board.endpoints || [];
  eps.slice(0, 12).forEach((e, i) => makeButton(simGroup,
    { id: 'ep:' + i, label: `${e.method} ${e.path}`, active: () => trace?.ep === i },
    0.345, 0.045, -0.177 + (i % 2) * 0.355, -0.09 - Math.floor(i / 2) * 0.052));
  const cv = epTitle.userData.canvas, ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.fillStyle = '#8b949e'; ctx.font = 'bold 34px system-ui';
  ctx.fillText(eps.length ? 'Карта запросов — нажми, чтобы проследить путь:' : 'Карта запросов: у проекта нет бэкенд-эндпоинтов', 8, 42);
  epTitle.userData.tex.needsUpdate = true;
  refreshInteractables();
}

// ----- Пакеты (наглядные запросы) -----
const packets = [];
const packetGeo = new THREE.SphereGeometry(1, 12, 8);
function randomPath() {
  const eps = board.endpoints || [];
  if (eps.length) return eps[Math.floor(Math.random() * eps.length)].flow.slice();
  const links = board.links || [];
  if (!links.length) return null;
  let l = links[Math.floor(Math.random() * links.length)];
  const p = [l.from, l.to];
  for (let i = 0; i < 2; i++) {
    const next = links.filter(x => x.from === p[p.length - 1]);
    if (!next.length) break;
    l = next[Math.floor(Math.random() * next.length)]; p.push(l.to);
  }
  return p;
}
function spawnPacket(path, opts = {}) {
  path = (path || []).filter(id => cardMeshes.has(id));
  if (path.length < 2) return null;
  const color = opts.color ?? 0x3fb950;
  const mesh = new THREE.Mesh(packetGeo, new THREE.MeshBasicMaterial({ color, transparent: true }));
  mesh.scale.setScalar(opts.size || 0.016);
  scene.add(mesh);
  const p = { mesh, path, hop: 0, t: 0, hopDur: opts.hopDur || 0.45, fail: opts.fail ?? -1, dead: 0, trace: !!opts.trace, lat: opts.lat || 0 };
  packets.push(p);
  return p;
}
function pulse(id, red) {
  const m = cardMeshes.get(id); if (!m) return;
  m.userData.pulse = 1; if (red) m.userData.flash = 1;
}
function linkLabel(a, b) {
  const l = (board.links || []).find(x => (x.from === a && x.to === b) || (x.from === b && x.to === a));
  return l ? l.label || l.kind : 'вызов';
}
const cardName = id => { const c = board.cards.find(x => x.id === id); return c ? choiceFor(c).name : id; };
function updatePackets(dt) {
  const m = metrics();
  if (sim.running && m) {
    const rate = Math.min(14, 1.5 + Math.log10(m.L + 1) * 3);
    sim.acc += dt * rate;
    while (sim.acc >= 1) {
      sim.acc -= 1;
      const path = randomPath(); if (!path) break;
      const fails = Math.random() < m.err;
      const slow = Math.min(4, m.lat / m.s.baseLatencyMs);
      const color = fails ? 0xff7b72 : m.u > 0.7 ? 0xd29922 : 0x3fb950;
      spawnPacket(path, { color, hopDur: 0.35 * slow, fail: fails ? Math.max(1, Math.floor(path.length / 2)) : -1, lat: m.lat * (0.6 + Math.random() * 0.8) });
    }
  }
  for (let i = packets.length - 1; i >= 0; i--) {
    const p = packets[i];
    if (p.dead) {
      p.dead -= dt; p.mesh.material.opacity = Math.max(0, p.dead / 0.6); p.mesh.scale.multiplyScalar(1 + dt * 2);
      if (p.dead <= 0) { scene.remove(p.mesh); p.mesh.material.dispose(); packets.splice(i, 1); }
      continue;
    }
    if (p.path.some(id => !cardMeshes.has(id))) { scene.remove(p.mesh); p.mesh.material.dispose(); packets.splice(i, 1); if (p.trace) trace = null; continue; }
    p.t += dt / p.hopDur;
    if (p.t >= 1) {
      p.t = 0; p.hop++;
      pulse(p.path[p.hop], p.hop === p.fail);
      if (p.trace && p.hop < p.path.length - 1) setStatus(`${trace.label}\nШаг ${p.hop + 1}/${p.path.length - 1}: ${cardName(p.path[p.hop])} → ${cardName(p.path[p.hop + 1])} · ${linkLabel(p.path[p.hop], p.path[p.hop + 1])}`, '#58a6ff');
      if (p.hop === p.fail) { p.dead = 0.6; sim.failed++; continue; }
      if (p.hop >= p.path.length - 1) {
        p.dead = 0.3;
        if (p.trace) { setStatus(`${trace.label}\n✅ Ответ вернулся клиенту · ${p.path.length - 1} шагов`, '#3fb950'); trace = null; }
        else { sim.served++; sim.lats.push(p.lat); if (sim.lats.length > 400) sim.lats.shift(); }
        continue;
      }
    }
    cardMeshes.get(p.path[p.hop]).getWorldPosition(_a);
    cardMeshes.get(p.path[p.hop + 1]).getWorldPosition(_b);
    p.mesh.position.lerpVectors(_a, _b, p.t);
    p.mesh.position.y += Math.sin(Math.PI * p.t) * 0.06;
  }
  // пульс и подсветка карточек
  const overload = sim.running && m && m.u > 1;
  for (const mesh of cardMeshes.values()) {
    const ud = mesh.userData;
    ud.pulse = Math.max(0, ud.pulse - dt * 3); ud.flash = Math.max(0, ud.flash - dt * 1.5);
    if (!ud.grabbed) mesh.scale.setScalar(1 + 0.07 * ud.pulse);
    const hot = overload && ['backend', 'database'].includes(ud.card.category) ? 0.45 : 0;
    const red = Math.max(ud.flash, hot);
    mesh.material.color.setRGB(1, 1 - 0.55 * red, 1 - 0.6 * red);
  }
}
function startTrace(i) {
  const e = board.endpoints?.[i]; if (!e) return;
  const p = spawnPacket(e.flow, { color: 0xffffff, size: 0.028, hopDur: 1.2, trace: true });
  if (!p) return;
  trace = { ep: i, path: p.path, label: `${e.method} ${e.path} — ${e.desc}` };
  setStatus(`${trace.label}\nСтарт: ${cardName(p.path[0])}`, '#58a6ff');
  redrawButtons();
}

// ================= Микрофон → WAV 16 кГц =================
let audioCtx = null, chunks = [];
async function initMic() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  audioCtx = new AudioContext();
  const src = audioCtx.createMediaStreamSource(stream);
  const proc = audioCtx.createScriptProcessor(4096, 1, 1);
  const mute = audioCtx.createGain(); mute.gain.value = 0;
  proc.onaudioprocess = e => { if (recording) chunks.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
  src.connect(proc); proc.connect(mute); mute.connect(audioCtx.destination);
}
function encodeWav(parts, srcRate, dstRate = 16000) {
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

// ================= Действия =================
async function run(msg, fn) {
  busy = true; setStatus(msg); redrawButtons();
  try { await fn(); } catch (e) { setStatus('Ошибка: ' + e.message, '#da3633'); }
  finally { busy = false; redrawButtons(); }
}
const selectedCard = () => board.cards.find(c => c.id === selectedId);
let saveTimer = null;
function saveBoardSoon() { clearTimeout(saveTimer); saveTimer = setTimeout(flushSave, 400); }
async function flushSave() {
  if (!saveTimer) return;
  clearTimeout(saveTimer); saveTimer = null;
  try { const r = await api('/api/board', board, 'PUT'); knownUpdatedAt = r.board.updatedAt; }
  catch (e) { setStatus('Не сохранилось: ' + e.message); }
}
function applyBoard(b) { board = b; knownUpdatedAt = b.updatedAt; rebuildCards(); redrawButtons(); }

async function handleButton(id) {
  if (id.startsWith('setup:')) {
    const sid = id.slice(6);
    if (!board.setups?.some(s => s.id === sid)) return;
    board.activeSetup = sid; sim.served = sim.failed = 0; sim.lats = [];
    redrawCards(); redrawButtons(); drawSimInfo(); saveBoardSoon();
    const s = activeSetup(); return setStatus(`Сетап «${s.title}»: ${s.summary}`);
  }
  if (id === 'load:-' || id === 'load:+') {
    sim.loadIdx = Math.max(0, Math.min(LOADS.length - 1, sim.loadIdx + (id === 'load:+' ? 1 : -1)));
    sim.lats = []; return drawSimInfo();
  }
  if (id === 'sim') {
    if (!activeSetup()) return setStatus('Сначала надиктуй идею — нужны сетапы');
    sim.running = !sim.running;
    if (sim.running) { sim.served = sim.failed = 0; sim.lats = []; }
    redrawButtons(); return drawSimInfo();
  }
  if (id.startsWith('ep:')) return startTrace(+id.slice(3));
  if (id === 'labels') { showLabels = !showLabels; return redrawButtons(); }
  if (id === 'relayout') { layout(true); saveBoardSoon(); return setStatus('Карточки расставлены по слоям: клиент → API → логика → данные'); }
  if (id === 'stop') {
    if (!runningJob) return;
    try { await api(`/api/jobs/${runningJob.id}/stop`, {}); } catch (e) { setStatus('Ошибка: ' + e.message); }
    return;
  }

  if (id === 'idea' || id === 'edit') {
    if (recording === id) return stopAndSend();
    if (recording || busy) return;
    if (!audioCtx) { try { await initMic(); } catch (e) { return setStatus('Нет доступа к микрофону: ' + e.message, '#da3633'); } }
    await audioCtx.resume();
    chunks = []; recording = id;
    const sc = selectedCard();
    setStatus(id === 'idea' ? 'Слушаю идею… Нажми «⏹ Стоп», когда закончишь.'
      : sc ? `Слушаю правку для «${choiceFor(sc).name}»…` : 'Слушаю правку для всего проекта…');
    return redrawButtons();
  }
  if (busy || recording) return;
  const sc = selectedCard();
  if (id === 'alt') {
    if (!sc) return;
    if (!sc.alternatives.length) return setStatus('У этой карточки нет альтернатив');
    const old = sc.name;
    sc.name = sc.alternatives.shift(); sc.alternatives.push(old);
    sc.why = `Альтернатива вместо ${old}`;
    for (const s of board.setups || []) if (s.choices?.[sc.id] === old) s.choices[sc.id] = sc.name;
    drawCard(cardMeshes.get(sc.id)); saveBoardSoon();
    return setStatus(`${old} → ${sc.name}`);
  }
  if (id === 'del') {
    if (!sc) return;
    board.cards = board.cards.filter(c => c.id !== sc.id);
    board.links = (board.links || []).filter(l => l.from !== sc.id && l.to !== sc.id);
    board.endpoints = (board.endpoints || []).map(e => ({ ...e, flow: e.flow.filter(x => x !== sc.id) })).filter(e => e.flow.length >= 2);
    selectedId = null; rebuildCards(); redrawButtons(); saveBoardSoon();
    return setStatus(`Удалено: ${sc.name}`);
  }
  if (id === 'spec') return run('Claude пишет ТЗ… смотри консоль слева', async () => {
    await flushSave();
    const r = await api('/api/spec', {});
    setStatus(`ТЗ сохранено на ПК: specs/${r.file}`, '#3fb950');
  });
  if (id === 'claude') return run('Запускаю Claude на ПК…', async () => {
    await flushSave();
    const r = await api('/api/implement', {});
    setStatus(`Claude пишет код в projects/${r.job.project}. Каждый шаг — в консоли слева.`, '#3fb950');
  });
}

async function stopAndSend() {
  const mode = recording; recording = null; redrawButtons();
  const { b64, seconds } = encodeWav(chunks, audioCtx.sampleRate); chunks = [];
  if (seconds < 0.7) return setStatus('Слишком коротко — попробуй ещё раз');
  await run(mode === 'idea' ? 'Claude проектирует систему… (до пары минут, смотри консоль слева)' : 'Claude вносит правку… смотри консоль слева', async () => {
    const r = await api(mode === 'idea' ? '/api/plan' : '/api/edit', { audio: b64, cardId: mode === 'edit' ? selectedId : undefined });
    applyBoard(r.board);
    setStatus(`Готово: «${r.transcript}». Курок — выбрать, Grip — двигать, справа — симуляция.`, '#3fb950');
  });
}

function onSelect(hit) {
  if (!hit) return;
  const o = hit.object;
  if (o.userData.button) { if (!o.userData.button.disabled?.()) handleButton(o.userData.button.id); return; }
  if (o.userData.card) {
    const prev = selectedId;
    selectedId = prev === o.userData.card.id ? null : o.userData.card.id;
    for (const id of [prev, selectedId]) if (id && cardMeshes.has(id)) drawCard(cardMeshes.get(id));
    redrawButtons();
    if (selectedId) {
      const c = o.userData.card;
      const out = board.links.filter(l => l.from === c.id).map(l => cardName(l.to));
      const inn = board.links.filter(l => l.to === c.id).map(l => cardName(l.from));
      setStatus(`${choiceFor(c).name}: ${c.why}\nВызывает: ${out.join(', ') || '—'} · Его вызывают: ${inn.join(', ') || '—'}`);
    }
  }
}

// ================= Контроллеры =================
const raycaster = new THREE.Raycaster();
const rotM = new THREE.Matrix4();
function rayHit(ctrl) {
  rotM.identity().extractRotation(ctrl.matrixWorld);
  raycaster.ray.origin.setFromMatrixPosition(ctrl.matrixWorld);
  raycaster.ray.direction.set(0, 0, -1).applyMatrix4(rotM);
  return raycaster.intersectObjects(interactables, false)[0];
}
const factory = new XRControllerModelFactory();
const controllers = [0, 1].map(i => {
  const ctrl = renderer.xr.getController(i);
  const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([V(), new THREE.Vector3(0, 0, -1)]),
    new THREE.LineBasicMaterial({ color: 0x58a6ff }));
  line.scale.z = 3; ctrl.add(line); ctrl.userData.line = line;
  ctrl.addEventListener('connected', e => { ctrl.userData.source = e.data; });
  ctrl.addEventListener('disconnected', () => { ctrl.userData.source = null; });
  ctrl.addEventListener('selectstart', () => onSelect(rayHit(ctrl)));
  ctrl.addEventListener('squeezestart', () => {
    const hit = rayHit(ctrl);
    if (hit?.object.userData.card) { hit.object.scale.setScalar(1); ctrl.attach(hit.object); ctrl.userData.grabbed = hit.object; hit.object.userData.grabbed = true; }
  });
  ctrl.addEventListener('squeezeend', () => {
    const m = ctrl.userData.grabbed; if (!m) return;
    scene.attach(m); ctrl.userData.grabbed = null; m.userData.grabbed = false;
    m.userData.card.pos = m.position.toArray(); m.userData.card.rot = m.quaternion.toArray();
    saveBoardSoon();
  });
  scene.add(ctrl);
  const grip = renderer.xr.getControllerGrip(i);
  grip.add(factory.createControllerModel(grip));
  scene.add(grip);
  return ctrl;
});
const hovered = new Set();
function updateControllers(dt) {
  const now = new Set();
  for (const ctrl of controllers) {
    const m = ctrl.userData.grabbed, gp = ctrl.userData.source?.gamepad;
    if (m && gp) {
      const y = gp.axes[3] || 0;
      if (Math.abs(y) > 0.15) m.position.z = Math.min(-0.15, Math.max(-6, m.position.z + y * dt * 1.5));
    }
    const hit = m ? null : rayHit(ctrl);
    ctrl.userData.line.scale.z = hit ? hit.distance : 3;
    if (hit) now.add(hit.object);
  }
  for (const o of new Set([...hovered, ...now])) {
    const h = now.has(o);
    if (o.userData.hover !== h) { o.userData.hover = h; o.userData.button ? drawButton(o) : drawCard(o); }
  }
  hovered.clear(); now.forEach(o => hovered.add(o));
}
renderer.domElement.addEventListener('click', e => {
  raycaster.setFromCamera(new THREE.Vector2(e.clientX / innerWidth * 2 - 1, -(e.clientY / innerHeight) * 2 + 1), camera);
  onSelect(raycaster.intersectObjects(interactables, false)[0]);
});

// ================= 2D-интерфейс =================
$('micBtn').onclick = async () => {
  try {
    if (!audioCtx) await initMic();
    await audioCtx.resume();
    $('micBtn').textContent = '✅ Микрофон готов';
    setStatus('Микрофон готов. Жми «ENTER VR» внизу.');
  } catch (e) { setStatus('Нет доступа к микрофону: ' + e.message, '#da3633'); }
};
$('ideaSend').onclick = () => {
  const text = $('ideaText').value.trim();
  if (!text || busy) return;
  run('Claude проектирует систему… смотри консоль', async () => {
    const r = await api('/api/plan', { text });
    applyBoard(r.board); setStatus('Готово: ' + (r.board.title || ''), '#3fb950');
  });
};

// ================= Циклы =================
setInterval(async () => {
  if (busy || recording || saveTimer || controllers.some(c => c.userData.grabbed)) return;
  try { const b = await api('/api/board'); if (b.updatedAt !== knownUpdatedAt) applyBoard(b); } catch {}
}, 2500);
setInterval(pollActivity, 1000);
setInterval(() => { if (sim.running) drawSimInfo(); }, 500);

redrawButtons();
drawTitle(); drawSimInfo(); rebuildEndpointButtons(); drawConsole();
setStatus('Нажми «🎤 Идея» и расскажи, что хочешь сделать.');
api('/api/board').then(applyBoard).catch(e => setStatus('Сервер недоступен: ' + e.message, '#da3633'));
api('/api/info').then(i => { if (!i.hasKey) setStatus('Голос недоступен (нет GEMINI_API_KEY для распознавания). Можно вводить текст.'); }).catch(() => {});
(async () => {
  let msg = '';
  if (!window.isSecureContext) msg = `Браузер не считает страницу безопасной — VR и микрофон выключены. chrome://flags → «Insecure origins treated as secure» → впиши ${location.origin} → Enabled → Relaunch.`;
  else if (!navigator.xr) msg = 'В этом браузере нет WebXR. Открой страницу в браузере шлема Quest.';
  else if (!(await navigator.xr.isSessionSupported('immersive-vr').catch(() => false))) msg = 'VR-сессия недоступна. Открой страницу в браузере самого шлема.';
  if (msg) { setStatus(msg, '#da3633'); $('status').style.color = '#ff7b72'; }
})();

const clock = new THREE.Clock();
renderer.setAnimationLoop(() => {
  const dt = Math.min(0.1, clock.getDelta());
  if (renderer.xr.isPresenting) updateControllers(dt);
  updateLinks();
  updatePackets(dt);
  if (consoleDirty) drawConsole();
  renderer.render(scene, camera);
});
