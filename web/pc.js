import * as C from './core.js';
const { state, on } = C;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };

// ======================= ПАНЕЛИ =======================
const LAYOUT_KEY = 'vrsb-pc-layout';
let layout = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}');
let zTop = 100;
const panels = {};
function defaults() {
  const W = innerWidth, H = innerHeight, top = 58;
  if (W < 1250) return { // узкий экран: чат справа, остальное свёрнуто слева столбиком
    chat: { x: W - Math.min(420, W * 0.45) - 8, y: top, w: Math.min(420, W * 0.45), h: H - top - 12 },
    warnings: { x: 8, y: top, w: 300, h: 300, collapsed: true }, endpoints: { x: 8, y: top + 46, w: 300, h: 320, collapsed: true },
    sim: { x: 8, y: top + 92, w: 300, h: 320, collapsed: true }, details: { x: 8, y: top + 138, w: 300, h: 300, collapsed: true },
    history: { x: 8, y: top + 230, w: 300, h: 320, collapsed: true },
    live: { x: 8, y: top + 184, w: Math.max(300, W - Math.min(420, W * 0.45) - 30), h: 220, collapsed: true },
  };
  return {
    chat: { x: W - 432, y: top, w: 420, h: H - top - 12 },
    warnings: { x: 12, y: top, w: 340, h: Math.round((H - top) * 0.36) - 10 },
    endpoints: { x: 12, y: top + Math.round((H - top) * 0.36), w: 340, h: Math.round((H - top) * 0.34) - 10 },
    history: { x: 12, y: top + Math.round((H - top) * 0.7), w: 340, h: Math.round((H - top) * 0.3) - 12 },
    live: { x: 364, y: H - 232, w: W - 364 - 444, h: 220 },
    sim: { x: W - 432 - 332, y: top, w: 320, h: 330 },
    details: { x: 364, y: top, w: 300, h: 330, collapsed: false },
  };
}
function savePanels() {
  for (const [id, p] of Object.entries(panels)) {
    const r = p.el.getBoundingClientRect();
    layout[id] = { x: r.left, y: r.top, w: r.width, h: p.el.classList.contains('collapsed') ? (layout[id]?.h || 300) : r.height, collapsed: p.el.classList.contains('collapsed') };
  }
  localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout));
}
function place(p, L) {
  const s = p.el.style;
  s.left = Math.max(0, Math.min(innerWidth - 120, L.x)) + 'px'; s.top = Math.max(48, Math.min(innerHeight - 40, L.y)) + 'px';
  s.width = L.w + 'px'; s.height = L.h + 'px';
  p.el.classList.toggle('collapsed', !!L.collapsed);
}
function panel(id, title, icon) {
  const el = h(`<div class="panel" data-id="${id}">
    <div class="phead"><div class="t">${icon} ${title} <span class="cnt" hidden></span></div>
      <button class="ghost col" title="Свернуть">▾</button></div>
    <div class="pbody"></div></div>`);
  document.body.appendChild(el);
  const p = { el, body: el.querySelector('.pbody'), cnt: el.querySelector('.cnt'), head: el.querySelector('.phead') };
  panels[id] = p;
  place(p, layout[id] || defaults()[id]);
  el.addEventListener('mousedown', () => { el.style.zIndex = ++zTop; });
  p.head.addEventListener('mousedown', e => {
    if (e.target.closest('button')) return;
    e.preventDefault();
    const r = el.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
    const mv = ev => { el.style.left = Math.max(0, Math.min(innerWidth - 80, ev.clientX - dx)) + 'px'; el.style.top = Math.max(48, Math.min(innerHeight - 40, ev.clientY - dy)) + 'px'; };
    const up = () => { removeEventListener('mousemove', mv); removeEventListener('mouseup', up); savePanels(); };
    addEventListener('mousemove', mv); addEventListener('mouseup', up);
  });
  p.head.addEventListener('dblclick', () => el.querySelector('.col').click());
  el.querySelector('.col').onclick = () => { el.classList.toggle('collapsed'); savePanels(); };
  new ResizeObserver(() => { clearTimeout(p.rt); p.rt = setTimeout(savePanels, 300); }).observe(el);
  p.setCount = n => { p.cnt.hidden = !n; p.cnt.textContent = n; };
  return p;
}
$('resetLayout').onclick = () => { layout = {}; localStorage.removeItem(LAYOUT_KEY); const d = defaults(); for (const [id, p] of Object.entries(panels)) place(p, d[id]); };

// ======================= ГРАФ =======================
const graph = $('graph'), world = $('world'), svg = $('links');
const view = JSON.parse(localStorage.getItem('vrsb-pc-view') || '{"x":380,"y":60,"s":0.9}');
const CW = 230, CH = 108;
let selectedId = null, trace = null;
const cardEls = new Map();
function applyView() { world.style.transform = `translate(${view.x}px,${view.y}px) scale(${view.s})`; }
function saveView() { localStorage.setItem('vrsb-pc-view', JSON.stringify(view)); }
applyView();
const toWorld = (cx, cy) => { const r = graph.getBoundingClientRect(); return [(cx - r.left - view.x) / view.s, (cy - r.top - view.y) / view.s]; };

graph.addEventListener('mousedown', e => {
  if (e.target.closest('.card')) return;
  graph.classList.add('panning');
  const sx = e.clientX - view.x, sy = e.clientY - view.y;
  let moved = false;
  const mv = ev => { moved = true; view.x = ev.clientX - sx; view.y = ev.clientY - sy; applyView(); };
  const up = () => { graph.classList.remove('panning'); removeEventListener('mousemove', mv); removeEventListener('mouseup', up); saveView(); if (!moved) select(null); };
  addEventListener('mousemove', mv); addEventListener('mouseup', up);
});
graph.addEventListener('wheel', e => {
  e.preventDefault();
  const r = graph.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
  const ns = Math.max(0.25, Math.min(2.2, view.s * Math.exp(-e.deltaY * 0.0012)));
  view.x = mx - (mx - view.x) * ns / view.s; view.y = my - (my - view.y) * ns / view.s; view.s = ns;
  applyView(); clearTimeout(view.t); view.t = setTimeout(saveView, 300);
}, { passive: false });
$('fit').onclick = fit;
function fit() {
  const cs = C.board().cards.filter(c => c.pos2d); if (!cs.length) return;
  const xs = cs.map(c => c.pos2d[0]), ys = cs.map(c => c.pos2d[1]);
  const x0 = Math.min(...xs) - 40, x1 = Math.max(...xs) + CW + 40, y0 = Math.min(...ys) - 40, y1 = Math.max(...ys) + CH + 60;
  const r = graph.getBoundingClientRect();
  const left = 360, right = 440, availW = r.width - left - right, availH = r.height - 240;
  view.s = Math.max(0.3, Math.min(1.3, Math.min(availW / (x1 - x0), availH / (y1 - y0))));
  view.x = left + (availW - (x1 - x0) * view.s) / 2 - x0 * view.s;
  view.y = 10 + (availH - (y1 - y0) * view.s) / 2 - y0 * view.s;
  applyView(); saveView();
}

function autoLayout(force) {
  const b = C.board(), byLayer = new Map();
  for (const c of b.cards) { if (!byLayer.has(c.layer)) byLayer.set(c.layer, []); byLayer.get(c.layer).push(c); }
  const layers = [...byLayer.keys()].sort((a, b) => a - b);
  let changed = false;
  layers.forEach((ly, li) => byLayer.get(ly).forEach((c, k) => {
    if (c.pos2d && !force) return;
    const n = byLayer.get(ly).length;
    c.pos2d = [li * 320, (k - (n - 1) / 2) * 150 + 320]; changed = true;
  }));
  return changed;
}
const center = id => { const c = C.cardById(id); return c?.pos2d ? [c.pos2d[0] + CW / 2, c.pos2d[1] + CH / 2] : [0, 0]; };

function renderGraph() {
  const b = C.board();
  $('empty').style.display = b.cards.length ? 'none' : 'flex';
  if (autoLayout(false)) C.saveBoardSoon();
  const keep = new Set(b.cards.map(c => c.id));
  for (const [id, el] of cardEls) if (!keep.has(id)) { el.remove(); cardEls.delete(id); }
  for (const c of b.cards) {
    let el = cardEls.get(c.id);
    if (!el) {
      el = h(`<div class="card"></div>`);
      el.addEventListener('mousedown', e => dragCard(e, c.id));
      world.appendChild(el); cardEls.set(c.id, el);
      el.animate([{ transform: 'scale(.6)', opacity: 0 }, { transform: 'scale(1)', opacity: 1 }], { duration: 350, easing: 'cubic-bezier(.2,.9,.3,1.3)' });
    }
    const { name, unused } = C.choiceFor(c), ws = C.warningsFor(c.id);
    const worst = ws[0] ? C.SEV[ws[0].severity].color : null;
    el.style.setProperty('--c', C.COLORS[c.category] || C.COLORS.other);
    el.style.left = c.pos2d[0] + 'px'; el.style.top = c.pos2d[1] + 'px';
    el.classList.toggle('sel', c.id === selectedId); el.classList.toggle('unused', unused);
    el.innerHTML = `<div class="cat">${esc(c.category)}</div><div class="nm">${esc(name)}</div><div class="why">${esc(unused ? 'Не нужен в этом сетапе' : c.why)}</div>` +
      (ws.length ? `<div class="wb" style="--wc:${worst}" title="${esc(ws.map(w => w.title).join('\n'))}">!${ws.length > 1 ? ws.length : ''}</div>` : '');
  }
  renderLinks();
}
function renderLinks() {
  const b = C.board();
  const hl = trace ? new Set(trace.path.slice(0, -1).map((id, i) => [id, trace.path[i + 1]].sort().join('>'))) : null;
  let defs = '<defs>';
  for (const [k, col] of Object.entries(C.LINK_COLORS)) defs += `<marker id="ar-${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="${col}"/></marker>`;
  defs += '</defs>';
  let body = '';
  for (const l of b.links) {
    const [x1, y1] = center(l.from), [x2, y2] = center(l.to);
    const [ex, ey] = edgePoint(x2, y2, x1, y1);
    const [sx, sy] = edgePoint(x1, y1, x2, y2);
    const mx = (sx + ex) / 2, my = (sy + ey) / 2, dx = ex - sx, dy = ey - sy, len = Math.hypot(dx, dy) || 1;
    const cx = mx - dy / len * 24, cy = my + dx / len * 24;
    const col = C.LINK_COLORS[l.kind] || '#8b949e';
    const st = hl ? (hl.has([l.from, l.to].sort().join('>')) ? 'on' : 'dim') : '';
    body += `<path class="lnk ${st}" d="M${sx},${sy} Q${cx},${cy} ${ex},${ey}" stroke="${col}" marker-end="url(#ar-${C.LINK_COLORS[l.kind] ? l.kind : 'file'})"/>`;
    body += `<text class="lbl ${st === 'dim' ? 'dim' : ''}" x="${(sx + 2 * cx + ex) / 4}" y="${(sy + 2 * cy + ey) / 4 - 4}" fill="${col}" text-anchor="middle">${esc(l.label || l.kind)}</text>`;
  }
  svg.innerHTML = defs + body + '<g id="pk"></g>';
}
function edgePoint(cx, cy, tx, ty) {
  const dx = tx - cx, dy = ty - cy, hw = CW / 2 + 6, hh = CH / 2 + 6;
  const t = Math.min(hw / Math.abs(dx || 1e-6), hh / Math.abs(dy || 1e-6));
  return [cx + dx * Math.min(t, 1), cy + dy * Math.min(t, 1)];
}
function dragCard(e, id) {
  if (e.button !== 0) return;
  e.stopPropagation(); e.preventDefault();
  const c = C.cardById(id), [wx, wy] = toWorld(e.clientX, e.clientY);
  const ox = wx - c.pos2d[0], oy = wy - c.pos2d[1];
  let moved = false;
  const mv = ev => { moved = true; const [x, y] = toWorld(ev.clientX, ev.clientY); c.pos2d = [Math.round(x - ox), Math.round(y - oy)];
    const el = cardEls.get(id); el.style.left = c.pos2d[0] + 'px'; el.style.top = c.pos2d[1] + 'px'; renderLinks(); };
  const up = () => { removeEventListener('mousemove', mv); removeEventListener('mouseup', up); if (moved) C.saveBoardSoon(); else select(id === selectedId ? null : id); };
  addEventListener('mousemove', mv); addEventListener('mouseup', up);
}
function select(id) {
  selectedId = id;
  for (const [cid, el] of cardEls) el.classList.toggle('sel', cid === id);
  renderDetails();
}
function flashCards(ids) {
  for (const id of ids) { const el = cardEls.get(id); if (!el) continue; el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash'); }
}

// ---------- пакеты (симуляция и трассировка) ----------
const packets = [];
let acc = 0, last = performance.now();
function spawn(path, o = {}) {
  path = (path || []).filter(id => cardEls.has(id));
  if (path.length < 2) return null;
  const p = { path, hop: 0, t: 0, dur: o.dur || 450, fail: o.fail ?? -1, color: o.color || '#3fb950', r: o.r || 5, trace: !!o.trace, lat: o.lat || 0 };
  packets.push(p); return p;
}
function tick(now) {
  const dt = Math.min(100, now - last); last = now;
  const m = C.metrics();
  if (C.sim.running && m) {
    acc += dt / 1000 * Math.min(14, 1.5 + Math.log10(m.L + 1) * 3);
    while (acc >= 1) {
      acc--;
      const path = C.randomPath(); if (!path) break;
      const fails = Math.random() < m.err, slow = Math.min(4, m.lat / m.s.baseLatencyMs);
      spawn(path, { color: fails ? '#ff4d4f' : m.u > 0.7 ? '#e3b341' : '#3fb950', dur: 360 * slow,
        fail: fails ? Math.max(1, Math.floor(path.length / 2)) : -1, lat: m.lat * (0.6 + Math.random() * 0.8) });
    }
  }
  const g = document.getElementById('pk');
  if (!packets.length && !C.sim.running) { if (g && g.childElementCount) g.innerHTML = ''; setHot(false); requestAnimationFrame(tick); return; }
  let out = '';
  for (let i = packets.length - 1; i >= 0; i--) {
    const p = packets[i];
    if (p.path.some(id => !cardEls.has(id))) { packets.splice(i, 1); continue; }
    p.t += dt / p.dur;
    if (p.t >= 1) {
      p.t = 0; p.hop++;
      const el = cardEls.get(p.path[p.hop]);
      if (el) { el.classList.remove('hit'); void el.offsetWidth; el.classList.add('hit'); }
      if (p.trace) traceStep(p);
      if (p.hop === p.fail) { C.sim.failed++; if (el) flashCards([p.path[p.hop]]); packets.splice(i, 1); continue; }
      if (p.hop >= p.path.length - 1) {
        if (!p.trace) { C.sim.served++; C.sim.lats.push(p.lat); if (C.sim.lats.length > 400) C.sim.lats.shift(); }
        packets.splice(i, 1); continue;
      }
    }
    const [x1, y1] = center(p.path[p.hop]), [x2, y2] = center(p.path[p.hop + 1]);
    const e = t => t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2, t = e(p.t);
    const x = x1 + (x2 - x1) * t, y = y1 + (y2 - y1) * t - Math.sin(Math.PI * p.t) * 18;
    for (let k = 3; k >= 1; k--) {
      const tt = e(Math.max(0, p.t - k * 0.06));
      out += `<circle cx="${x1 + (x2 - x1) * tt}" cy="${y1 + (y2 - y1) * tt - Math.sin(Math.PI * Math.max(0, p.t - k * 0.06)) * 18}" r="${p.r * (1 - k * 0.22)}" fill="${p.color}" opacity="${0.5 - k * 0.12}"/>`;
    }
    out += `<circle class="pkt" cx="${x}" cy="${y}" r="${p.r}" fill="${p.color}" style="color:${p.color}"/>`;
  }
  if (g) g.innerHTML = out;
  setHot(C.sim.running && m && m.u > 1);
  requestAnimationFrame(tick);
}
requestAnimationFrame(tick);
setInterval(() => { if (C.sim.running) renderSim(false); }, 400);

let hotNow = false;
function setHot(v) {
  v = !!v; if (v === hotNow) return; hotNow = v;
  for (const [id, el] of cardEls) el.classList.toggle('hot', v && ['backend', 'database'].includes(C.cardById(id)?.category));
}
function startTrace(i) {
  const e = C.board().endpoints[i]; if (!e) return;
  const p = spawn(e.flow, { color: '#ffffff', r: 8, dur: 1100, trace: true });
  if (!p) return;
  trace = { i, path: p.path, e };
  renderLinks(); renderEndpoints();
  for (const [id, el] of cardEls) el.classList.toggle('dim', !p.path.includes(id));
  $('trace').classList.add('on');
  traceStep(p);
}
function traceStep(p) {
  const e = trace.e, steps = p.path.map((id, k) => `<span style="opacity:${k <= p.hop ? 1 : .4};${k === p.hop ? 'font-weight:700;color:#58a6ff' : ''}">${esc(C.cardName(id))}</span>`).join(' → ');
  const done = p.hop >= p.path.length - 1;
  $('trace').innerHTML = `<b style="color:${C.METHOD_COLORS[e.method] || '#fff'}">${esc(e.method)}</b> <code>${esc(e.path)}</code> ${e.auth ? '🔒' : ''} — ${esc(e.desc)}<br>${steps}` +
    (done ? `<br><span style="color:#3fb950">✅ ответ вернулся клиенту за ${p.path.length - 1} шагов</span>` :
      `<br><span class="muted">${esc(C.cardName(p.path[p.hop]))} → ${esc(C.cardName(p.path[p.hop + 1]))}: ${esc(C.linkLabel(p.path[p.hop], p.path[p.hop + 1]))}</span>`);
  if (done) setTimeout(endTrace, 2500);
}
function endTrace() {
  trace = null; $('trace').classList.remove('on');
  for (const el of cardEls.values()) el.classList.remove('dim');
  renderLinks(); renderEndpoints();
}

// ======================= ЧАТ =======================
const chat = panel('chat', 'Чат с Claude', '💬');
chat.body.innerHTML = `<div id="msgs"></div><div class="typing" id="typing"><div class="spin"></div><span>Claude работает…</span></div>`;
const foot = h(`<div class="pfoot">
  <div class="chips" id="chips"></div>
  <textarea id="chatIn" rows="2" placeholder="Опиши идею или попроси что-то изменить… (Enter — отправить, Shift+Enter — новая строка)"></textarea>
  <div class="row" style="margin-top:6px">
    <button id="micBtn" title="Надиктовать">🎤</button>
    <button class="pri" id="sendBtn">Отправить</button>
    <span style="flex:1"></span>
    <button id="specBtn" title="Составить ТЗ">📄 ТЗ</button>
    <button id="implBtn" title="Claude пишет код">🤖 Реализовать</button>
    <button id="termBtn" title="Продолжить этот чат в терминале">💻</button>
  </div></div>`);
chat.el.appendChild(foot);
$('chips').innerHTML = C.QUICK.map(q => `<span class="chip">${esc(q)}</span>`).join('');
$('chips').onclick = e => { if (e.target.classList.contains('chip')) send(e.target.textContent); };
const chatIn = $('chatIn');
chatIn.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
chatIn.addEventListener('input', () => { chatIn.style.height = 'auto'; chatIn.style.height = Math.min(160, chatIn.scrollHeight) + 'px'; });
$('sendBtn').onclick = () => send();
async function send(text) {
  text = (text ?? chatIn.value).trim(); if (!text) return;
  try { await C.sendChat({ text, cardId: selectedId || undefined }); if (!arguments.length || text === chatIn.value.trim()) chatIn.value = ''; chatIn.style.height = ''; }
  catch (e) { toast('Ошибка', e.message, '#ff7b72'); }
}
$('micBtn').onclick = async () => {
  try {
    if (!C.recording()) { await C.startRec(); return; }
    const { b64, seconds } = C.stopRec();
    if (seconds < 0.6) return;
    $('micBtn').textContent = '…';
    const r = await C.api('/api/stt', { audio: b64 });
    chatIn.value = (chatIn.value ? chatIn.value + ' ' : '') + r.text; chatIn.focus();
  } catch (e) { toast('Микрофон', e.message, '#ff7b72'); }
  finally { $('micBtn').textContent = '🎤'; }
};
on('rec', r => $('micBtn').classList.toggle('rec', r));
$('specBtn').onclick = () => C.makeSpec().catch(e => toast('ТЗ', e.message, '#ff7b72'));
$('implBtn').onclick = () => C.implement().catch(e => toast('Реализация', e.message, '#ff7b72'));
$('termBtn').onclick = () => {
  const p = state.project;
  modal(`<h3 style="margin-top:0">💻 Продолжить в терминале</h3>
    <p class="muted">Папка проекта: <code>${esc(p?.workDirAbs)}</code><br>Это та же сессия Claude, что и в чате. Открой терминал и выполни:</p>
    <pre style="background:#0a0e14;padding:10px;border-radius:8px;white-space:pre-wrap">${esc(p?.resumeCmd || `cd /d "${p?.workDirAbs}" && claude`)}</pre>
    ${p?.resumeCmd ? '' : '<p class="muted">Сессии ещё нет — напиши Claude первое сообщение здесь.</p>'}
    <div class="row"><button class="pri" id="cp">Скопировать</button><button id="mc">Закрыть</button></div>`);
  $('cp').onclick = () => { navigator.clipboard.writeText(p?.resumeCmd || `cd /d "${p?.workDirAbs}" && claude`); $('cp').textContent = 'Скопировано ✓'; };
  $('mc').onclick = closeModal;
};
function md(s) {
  let t = esc(s);
  t = t.replace(/```[a-z-]*\n?([\s\S]*?)```/g, (_, c) => `<pre>${c}</pre>`);
  t = t.replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  t = t.replace(/^#{1,4}\s+(.+)$/gm, '<b>$1</b>').replace(/^\s*[-*]\s+(.+)$/gm, '• $1');
  return t.replace(/\n/g, '<br>').replace(/<pre>([\s\S]*?)<\/pre>/g, (_, c) => `<pre>${c.replace(/<br>/g, '\n')}</pre>`);
}
function msgEl(m) {
  return h(`<div class="msg ${m.role}"><div class="b">${md(m.text)}${m.boardChanged ? '<div class="muted" style="font-size:12px;margin-top:4px">🧩 архитектура обновлена</div>' : ''}</div><div class="tm">${C.fmtTime(m.ts)}</div></div>`);
}
function renderChat() {
  const box = $('msgs'); box.innerHTML = '';
  for (const m of state.project?.chat || []) box.appendChild(msgEl(m));
  chat.body.scrollTop = chat.body.scrollHeight;
}
on('chat', m => { const atEnd = chat.body.scrollTop + chat.body.clientHeight >= chat.body.scrollHeight - 40; $('msgs').appendChild(msgEl(m)); if (atEnd || m.role === 'user') chat.body.scrollTop = chat.body.scrollHeight; });

// ======================= LIVE =======================
const live = panel('live', 'Claude — в реальном времени', '📡');
function evEl(e) {
  const [col, ic] = C.KIND[e.kind] || C.KIND.info;
  return h(`<div class="ev" style="color:${col}"><span class="tm">${new Date(e.ts).toLocaleTimeString()}</span>${ic} ${esc(e.text)}</div>`);
}
function renderLive(list) { live.body.innerHTML = ''; (list || state.activity).slice(-400).forEach(e => live.body.appendChild(evEl(e))); live.body.scrollTop = live.body.scrollHeight; }
on('activity', e => {
  const atEnd = live.body.scrollTop + live.body.clientHeight >= live.body.scrollHeight - 30;
  live.body.appendChild(evEl(e)); if (live.body.children.length > 500) live.body.firstChild.remove();
  if (atEnd) live.body.scrollTop = live.body.scrollHeight;
});
on('activityReset', renderLive);

// ======================= ПРЕДУПРЕЖДЕНИЯ =======================
const warnP = panel('warnings', 'Риски и уязвимости', '🛡');
function renderWarnings() {
  const ws = C.board().warnings;
  warnP.setCount(ws.length);
  warnP.body.innerHTML = ws.length ? '' : '<p class="muted">Пока рисков нет. Попроси Claude: «Найди уязвимости и проблемы».</p>';
  for (const w of ws) {
    const sv = C.SEV[w.severity];
    const el = h(`<div class="warn" style="--sc:${sv.color}"><div class="h"><span>${sv.icon}</span><span class="sv">${sv.label}</span><span class="tp">${esc(w.type)}</span></div>
      <div style="font-weight:650;margin-top:3px">${esc(w.title)}</div><p>${esc(w.detail)}</p>${w.fix ? `<p class="fx">🛠 ${esc(w.fix)}</p>` : ''}
      <div>${w.cards.map(id => `<span class="tag" data-id="${id}">${esc(C.cardName(id))}</span>`).join('')}</div>
      <div class="row" style="margin-top:6px"><button class="fixbtn">Попросить Claude исправить</button></div></div>`);
    el.onclick = e => {
      if (e.target.classList.contains('fixbtn')) return send(`Исправь в архитектуре риск «${w.title}»: ${w.fix || w.detail}`);
      const id = e.target.dataset.id || w.cards[0]; flashCards(w.cards); if (id) select(id);
    };
    warnP.body.appendChild(el);
  }
}
on('newWarnings', ws => {
  C.beep(660, 0.15); setTimeout(() => C.beep(990, 0.18), 160);
  ws.slice(0, 4).forEach((w, i) => setTimeout(() => toast(`${C.SEV[w.severity].icon} ${C.SEV[w.severity].label}`, w.title, C.SEV[w.severity].color, () => { flashCards(w.cards); if (w.cards[0]) select(w.cards[0]); }), i * 350));
});

// ======================= ЭНДПОИНТЫ =======================
const epP = panel('endpoints', 'Карта запросов', '🗺');
const openGroups = new Set(JSON.parse(localStorage.getItem('vrsb-open-groups') || '[]'));
function renderEndpoints() {
  const groups = C.groupEndpoints();
  epP.setCount(C.board().endpoints.length);
  if (!groups.size) { epP.body.innerHTML = '<p class="muted">Эндпоинтов нет. Они появятся, когда у проекта есть бэкенд.</p>'; return; }
  epP.body.innerHTML = '';
  for (const [g, eps] of groups) {
    const d = h(`<details class="grp" ${openGroups.has(g) || openGroups.size === 0 ? 'open' : ''}><summary><span>${esc(g)}</span><span class="cnt muted">${eps.length}</span></summary></details>`);
    d.addEventListener('toggle', () => { d.open ? openGroups.add(g) : openGroups.delete(g); localStorage.setItem('vrsb-open-groups', JSON.stringify([...openGroups])); });
    for (const e of eps) {
      const row = h(`<div class="ep ${trace?.i === e.i ? 'on' : ''}"><span class="m" style="background:${C.METHOD_COLORS[e.method] || '#8b949e'}">${esc(e.method)}</span><span class="p">${esc(e.path)}</span> ${e.auth ? '🔒' : ''}
        <div class="d">${esc(e.desc)}</div><div class="d" style="font-size:11px">${e.flow.map(id => esc(C.cardName(id))).join(' → ')}</div></div>`);
      row.onclick = () => startTrace(e.i);
      d.appendChild(row);
    }
    epP.body.appendChild(d);
  }
}

// ======================= СИМУЛЯЦИЯ =======================
const simP = panel('sim', 'Симуляция нагрузки', '⚡');
function renderSim(full = true) {
  const b = C.board(), m = C.metrics();
  if (!m) { simP.body.innerHTML = '<p class="muted">Нужна архитектура с сетапами — расскажи идею в чате.</p>'; return; }
  if (full || !simP.body.querySelector('.mgrid')) {
    simP.body.innerHTML = `<div class="seg">${b.setups.map(s => `<button data-s="${s.id}" class="${s.id === b.activeSetup ? 'on' : ''}">${esc(s.title)}</button>`).join('')}</div>
      <div style="margin:10px 0 2px" id="simSum"></div>
      <div class="row" style="margin-top:8px"><span class="muted">Нагрузка</span><input type="range" id="load" min="0" max="${C.LOADS.length - 1}" value="${C.sim.loadIdx}" style="flex:1"><b id="loadV"></b></div>
      <div class="mgrid" id="mg"></div>
      <div class="row"><button class="pri" id="simGo"></button><button id="simReset">Сброс</button></div>`;
    simP.body.querySelector('.seg').onclick = e => {
      const s = e.target.dataset.s; if (!s) return;
      b.activeSetup = s; C.resetSim(); C.saveBoardSoon(); renderGraph(); renderSim(); renderDetails();
    };
    $('load').oninput = e => { C.sim.loadIdx = +e.target.value; C.sim.lats = []; renderSim(false); };
    $('simGo').onclick = () => { C.sim.running = !C.sim.running; if (C.sim.running) C.resetSim(); renderSim(false); };
    $('simReset').onclick = () => { C.resetSim(); renderSim(false); };
  }
  const s = m.s;
  $('simSum').innerHTML = `<b>${esc(s.monthlyCost || '?')}</b>/мес · ${esc(s.users)}<div class="muted" style="font-size:12.5px">${esc(s.summary)}</div>`;
  $('loadV').textContent = m.L.toLocaleString() + ' rps';
  const col = m.u > 1 ? '#ff7b72' : m.u > 0.7 ? '#e3b341' : '#3fb950';
  const tot = C.sim.served + C.sim.failed;
  $('mg').innerHTML = `<span class="k">Выдержит</span><span class="v">${s.capacityRps.toLocaleString()} rps</span>
    <span class="k">Загрузка</span><span class="v" style="color:${col}">${Math.round(m.u * 100)}%</span>
    <span class="k">Задержка</span><span class="v">~${Math.round(m.lat)} мс</span>
    <span class="k">p95</span><span class="v">${m.p95 ? Math.round(m.p95) + ' мс' : '—'}</span>
    <span class="k">Ошибки</span><span class="v" style="color:${m.err ? '#ff7b72' : '#3fb950'}">${(m.err * 100).toFixed(1)}%</span>
    <span class="k">Запросов</span><span class="v">${tot ? `${C.sim.served}✓ ${C.sim.failed}✗` : '—'}</span>
    <span class="k">Статус</span><span class="v" style="color:${col}">${m.status}</span>`;
  $('simGo').textContent = C.sim.running ? '⏸ Пауза' : '▶ Запустить';
}

// ======================= ДЕТАЛИ =======================
const detP = panel('details', 'Компонент', '🔍');
function renderDetails() {
  const c = selectedId && C.cardById(selectedId);
  if (!c) { detP.body.innerHTML = '<p class="muted">Кликни по карточке на схеме, чтобы увидеть подробности, связи и риски.</p>'; return; }
  const b = C.board(), { name } = C.choiceFor(c);
  const out = b.links.filter(l => l.from === c.id), inn = b.links.filter(l => l.to === c.id), ws = C.warningsFor(c.id);
  detP.body.innerHTML = `<div style="color:${C.COLORS[c.category]};font-weight:700;font-size:11px;letter-spacing:.8px">${esc(c.category.toUpperCase())}</div>
    <div style="font-size:19px;font-weight:700">${esc(name)}</div><p style="margin:6px 0">${esc(c.why)}</p>
    ${c.alternatives.length ? `<h4>Альтернативы</h4>${c.alternatives.map(a => `<span class="tag" data-alt="${esc(a)}" title="Заменить">${esc(a)}</span>`).join('')}` : ''}
    <h4>По сетапам</h4><div class="kv">${b.setups.map(s => `<span class="k">${esc(s.title)}</span><span>${esc(s.choices[c.id] || c.name)}</span>`).join('')}</div>
    <h4>Вызывает</h4>${out.map(l => `<div>→ <span class="tag" data-id="${l.to}">${esc(C.cardName(l.to))}</span><span class="muted">${esc(l.label)}</span></div>`).join('') || '<span class="muted">—</span>'}
    <h4>Его вызывают</h4>${inn.map(l => `<div>← <span class="tag" data-id="${l.from}">${esc(C.cardName(l.from))}</span><span class="muted">${esc(l.label)}</span></div>`).join('') || '<span class="muted">—</span>'}
    ${ws.length ? `<h4>Риски</h4>${ws.map(w => `<div style="color:${C.SEV[w.severity].color}">${C.SEV[w.severity].icon} ${esc(w.title)}</div>`).join('')}` : ''}
    <div class="row" style="margin-top:12px"><button id="askCard">💬 Спросить про это</button><button id="delCard" class="danger">Удалить</button></div>`;
  detP.body.onclick = e => {
    if (e.target.dataset.id) return select(e.target.dataset.id);
    if (e.target.dataset.alt) {
      const old = c.name; c.name = e.target.dataset.alt; c.alternatives = c.alternatives.filter(a => a !== c.name).concat(old);
      for (const s of b.setups) if (s.choices[c.id] === old) s.choices[c.id] = c.name;
      C.saveBoardSoon(); renderGraph(); renderDetails(); return;
    }
    if (e.target.id === 'askCard') { chatIn.value = `Про «${name}»: `; chatIn.focus(); }
    if (e.target.id === 'delCard') {
      b.cards = b.cards.filter(x => x.id !== c.id); b.links = b.links.filter(l => l.from !== c.id && l.to !== c.id);
      b.endpoints = b.endpoints.map(x => ({ ...x, flow: x.flow.filter(f => f !== c.id) })).filter(x => x.flow.length >= 2);
      select(null); C.saveBoardSoon(); renderAll();
    }
  };
}

// ======================= ИСТОРИЯ ВЕРСИЙ (Git) =======================
const histP = panel('history', 'История версий', '🕘');
histP.el.appendChild(h(`<div class="pfoot"><div class="row"><input id="verMsg" placeholder="Описание версии (необязательно)" style="flex:1;min-width:0">
  <button class="pri" id="verSave" title="Сохранить текущее состояние проекта">💾 Сохранить</button></div></div>`));
$('verSave').onclick = async () => {
  try {
    const r = await C.commitVersion($('verMsg').value.trim() || 'Сохранено вручную');
    toast('Версии', r.nothing ? 'Изменений нет — сохранять нечего' : `Сохранена версия ${r.hash}`, r.nothing ? '#8b949e' : '#3fb950');
    $('verMsg').value = '';
  } catch (e) { toast('Версии', e.message, '#ff7b72'); }
};
$('verMsg').onkeydown = e => { if (e.key === 'Enter') $('verSave').click(); };
function renderHistory() {
  const hst = state.history;
  if (!hst.available) { histP.body.innerHTML = '<p class="muted">Git не найден. Установи Git (git-scm.com) и перезапусти сервер — история появится автоматически.</p>'; histP.setCount(0); return; }
  histP.setCount(hst.commits.length);
  if (!hst.commits.length) { histP.body.innerHTML = '<p class="muted">Версий пока нет. Они сохраняются автоматически после каждого шага Claude.</p>'; return; }
  histP.body.innerHTML = '';
  hst.commits.forEach((c, i) => {
    const auto = /^(Автосохранение|Перед реализацией|Начало истории)/.test(c.subject);
    const el = h(`<div class="ver ${auto ? 'auto' : ''}"><div class="dot"></div><div style="flex:1;min-width:0">
      <div class="s">${esc(c.subject)}</div>
      <div class="m"><code>${c.short}</code> · ${C.ago(c.ts)}${c.files ? ` · ${c.files} файл(ов) <span class="plus">+${c.plus}</span> <span class="minus">−${c.minus}</span>` : ''}${i === 0 ? ' · <b style="color:#58a6ff">текущая</b>' : ''}</div>
      <div class="a"><button data-show="${c.hash}">Изменения</button>${i ? `<button data-restore="${c.hash}" data-s="${esc(c.subject)}">⏪ Откатить сюда</button>` : ''}</div></div></div>`);
    histP.body.appendChild(el);
  });
}
histP.body.onclick = async e => {
  const sh = e.target.dataset.show, rs = e.target.dataset.restore;
  if (sh) {
    const txt = await C.showVersion(sh).catch(er => er.message);
    modal(`<h3 style="margin-top:0">🕘 Версия ${sh.slice(0, 7)}</h3><pre style="background:#0a0e14;padding:10px;border-radius:8px;max-height:60vh;overflow:auto;white-space:pre-wrap;font-size:12px">${esc(txt)}</pre><button id="mc">Закрыть</button>`);
    $('mc').onclick = closeModal;
  }
  if (rs) {
    modal(`<h3 style="margin-top:0">⏪ Откатить проект?</h3><p>К версии <code>${rs.slice(0, 7)}</code>: <b>${esc(e.target.dataset.s)}</b></p>
      <p class="muted">Файлы проекта и архитектура станут как в этой версии. Текущее состояние сначала сохранится отдельной версией — откат можно отменить.</p>
      <div class="row"><button class="danger" id="rsGo">Откатить</button><button id="mc">Отмена</button></div>`);
    $('mc').onclick = closeModal;
    $('rsGo').onclick = async () => { closeModal(); try { await C.restoreVersion(rs); toast('Откат', `Проект откатан к ${rs.slice(0, 7)}`, '#3fb950'); } catch (er) { toast('Откат', er.message, '#ff7b72'); } };
  }
};
on('history', renderHistory);
setInterval(() => { if (state.history.commits.length) renderHistory(); }, 60000);

// ======================= НАСТРОЙКИ: ПАПКА ПРОЕКТОВ =======================
async function openSettings(first) {
  const info = state.info || {};
  let cur = info.projectsRoot && info.rootChosen ? info.projectsRoot : info.suggestedRoot;
  modal(`<h3 style="margin-top:0">⚙ Папка для проектов</h3>
    <p class="muted">${first ? 'Выбери, где хранить проекты. ' : ''}Каждый новый проект — отдельная папка внутри неё, со своей историей версий (Git).</p>
    <div class="crumb" id="fsPath"></div>
    <div class="row" style="margin-top:8px"><button id="fsUp">⬆ Вверх</button><span id="fsDrives" class="row"></span><span style="flex:1"></span>
      <input id="fsNew" placeholder="Новая папка" style="width:150px"><button id="fsMk">＋</button></div>
    <div class="dirs" id="fsList"></div>
    <label class="row" style="margin:6px 0"><input type="checkbox" id="fsMove" ${info.rootChosen ? '' : 'checked'}> Перенести туда существующие проекты (вместе с кодом, историей и чатом)</label>
    <div class="row" style="margin-top:10px"><button class="pri" id="fsOk">Выбрать эту папку</button><button id="mc">${first ? 'Позже' : 'Отмена'}</button></div>`);
  $('mc').onclick = closeModal;
  const show = (r, pending) => {
    $('fsPath').textContent = pending ? cur + '  (будет создана)' : r.path;
    $('fsUp').disabled = !r.parent; $('fsUp').onclick = () => go(r.parent);
    $('fsDrives').innerHTML = r.drives.map(d => `<button data-d="${esc(d)}">${esc(d)}</button>`).join('') + `<button data-d="${esc(r.home)}">🏠</button>`;
    $('fsDrives').onclick = e => e.target.dataset.d && go(e.target.dataset.d);
    $('fsList').innerHTML = r.dirs.length ? r.dirs.map(d => `<div class="dir" data-n="${esc(d)}">📁 ${esc(d)}</div>`).join('') : '<div class="dir muted">пусто</div>';
    $('fsList').onclick = e => { const n = e.target.closest('.dir')?.dataset.n; if (n) go(r.path.replace(/[\\/]$/, '') + (r.path.includes('\\') ? '\\' : '/') + n); };
  };
  const go = async dir => {
    try { const r = await C.listDirs(dir); cur = r.path; show(r, false); }
    catch { try { const r = await C.listDirs(); show(r, true); } catch (e) { $('fsList').innerHTML = `<div class="dir muted">${esc(e.message)}</div>`; } }
  };
  $('fsMk').onclick = () => { const n = $('fsNew').value.trim(); if (!n) return; cur = cur.replace(/[\\/]$/, '') + (cur.includes('\\') ? '\\' : '/') + n; $('fsPath').textContent = cur + '  (будет создана)'; $('fsList').innerHTML = ''; $('fsNew').value = ''; };
  $('fsOk').onclick = async () => {
    $('fsOk').disabled = true; $('fsOk').textContent = 'Переношу…';
    try {
      const r = await C.saveSettings(cur, $('fsMove').checked);
      closeModal();
      state.info = await C.api('/api/info');
      toast('Папка проектов', r.projectsRoot + (r.moved.length ? `\nПеренесено: ${r.moved.join(', ')}` : ''), '#3fb950');
      if (r.failed.length) toast('Не удалось перенести', r.failed.join('\n') + '\nЗакрой программы, которые держат эти папки (VS Code, Docker), и повтори.', '#ff7b72');
      C.reloadProject();
    } catch (e) { $('fsOk').disabled = false; $('fsOk').textContent = 'Выбрать эту папку'; toast('Папка проектов', e.message, '#ff7b72'); }
  };
  go(cur).catch(() => {});
}
$('settingsBtn').onclick = () => openSettings(false);

// ======================= ПРОЕКТЫ / ВЕРХНЯЯ ПАНЕЛЬ =======================
$('projBtn').onclick = e => { e.stopPropagation(); renderProjMenu(); $('projMenu').classList.toggle('open'); };
addEventListener('click', e => { if (!e.target.closest('#projMenu')) $('projMenu').classList.remove('open'); });
function renderProjMenu() {
  const m = $('projMenu');
  m.innerHTML = state.projects.map(p => `<div class="pitem ${p.id === state.current ? 'cur' : ''}" data-id="${p.id}"><span>${p.busy ? '⏳ ' : ''}${p.missing ? '⚠ ' : ''}${esc(p.title)}</span>
    <small>${p.cards} комп.${p.warnings ? ` · ⚠${p.warnings}` : ''}</small></div>`).join('') +
    `<div class="pitem" data-new="1" style="color:#58a6ff">＋ Новый проект</div><div class="pitem" data-ren="1" style="color:#8b949e">✎ Переименовать текущий</div>`;
  m.onclick = async e => {
    const it = e.target.closest('.pitem'); if (!it) return;
    m.classList.remove('open');
    if (it.dataset.new) return $('newProj').click();
    if (it.dataset.ren) { const t = prompt('Название проекта', state.project?.title || ''); if (t) await C.api(`/api/p/${state.current}`, { title: t }, 'PATCH'); return; }
    select(null); endTrace(); C.sim.running = false; await C.selectProject(it.dataset.id);
  };
}
$('newProj').onclick = async () => {
  select(null); C.sim.running = false;
  await C.newProject('Новый проект');
  chatIn.focus(); toast('Новый проект', 'Опиши идею в чате — Claude спроектирует систему.', '#58a6ff');
};
on('projects', () => { if ($('projMenu').classList.contains('open')) renderProjMenu(); $('projName').textContent = state.projects.find(p => p.id === state.current)?.title || '…'; });
on('busy', b => {
  $('busy').classList.toggle('on', !!b); $('busyText').textContent = b ? b.title : '';
  $('typing').classList.toggle('on', !!b);
  $('implBtn').disabled = $('specBtn').disabled = !!b;
});
$('busyStop').onclick = () => C.stopClaude();
on('connection', ok => $('conn').classList.toggle('ok', ok));
let askedRoot = false;
on('info', i => {
  if (!i.rootChosen && i.pin && !askedRoot) { askedRoot = true; setTimeout(() => openSettings(true), 600); }
  $('access').innerHTML = i.fullAccess ? '<span class="badge" style="color:#ff7b72;border-color:#ff7b7266" title="Claude может работать со всем компьютером">⚠ полный доступ к ПК</span>' : '';
  $('vrhint').innerHTML = `🥽 ${i.ips.map(ip => `http://${ip}:${i.httpPort}`).join(' / ')}${i.pin ? ` · PIN <b style="color:#e6edf3">${i.pin}</b>` : ''}`;
});
on('error', e => toast('Ошибка', e.message, '#ff7b72'));

// ======================= ТОСТЫ / МОДАЛКИ =======================
function toast(title, text, color = '#58a6ff', onclick) {
  const t = h(`<div class="toast" style="--sc:${color}"><b>${esc(title)}</b><div>${esc(text)}</div></div>`);
  t.onclick = () => { onclick?.(); t.remove(); };
  $('toasts').appendChild(t);
  setTimeout(() => { t.animate([{ opacity: 1 }, { opacity: 0, transform: 'translateX(40px)' }], { duration: 300 }).onfinish = () => t.remove(); }, 7000);
}
function modal(html) { $('modalBox').innerHTML = html; $('modal').classList.add('on'); }
function closeModal() { $('modal').classList.remove('on'); }
$('modal').onclick = e => { if (e.target.id === 'modal') closeModal(); };
on('needPin', () => {
  if ($('modal').classList.contains('on')) return;
  modal(`<h3 style="margin-top:0">🔒 Введи PIN</h3><p class="muted">PIN показан в окне сервера на компьютере.</p>
    <input id="pinIn" inputmode="numeric" maxlength="6" style="width:100%;font-size:22px;letter-spacing:6px;text-align:center">
    <p id="pinErr" style="color:#ff7b72"></p><button class="pri" id="pinGo" style="width:100%">Войти</button>`);
  const go = async () => { try { await C.submitPin($('pinIn').value.trim()); closeModal(); boot(); } catch (e) { $('pinErr').textContent = e.message; } };
  $('pinGo').onclick = go; $('pinIn').onkeydown = e => { if (e.key === 'Enter') go(); }; $('pinIn').focus();
});

// ======================= СВЯЗКА =======================
function renderAll() { renderGraph(); renderWarnings(); renderEndpoints(); renderSim(); renderDetails(); renderHistory(); }
let lastSig = '';
const boardSig = b => JSON.stringify([b.cards.map(c => [c.id, c.name, c.why, c.category, c.layer, c.alternatives]), b.links, b.warnings, b.endpoints, b.setups, b.activeSetup]);
const warnedMissing = new Set();
on('project', (p, switched) => {
  if (p.missing && !warnedMissing.has(p.id)) { warnedMissing.add(p.id); toast('Папка проекта не найдена', `${p.workDirAbs}\nЕсли ты её перенёс — нажми ⚙ и выбери папку, куда перенёс. Проект подключится сам.`, '#ff7b72', () => openSettings(false)); }
  $('projName').textContent = p.title; document.title = `${p.title} — VR Stack Builder`;
  if (switched) { renderChat(); select(null); endTrace(); }
  if (selectedId && !C.cardById(selectedId)) selectedId = null;
  const sig = boardSig(p.board);
  if (switched || sig !== lastSig) { lastSig = sig; renderAll(); }
  if (switched && p.board.cards.length) setTimeout(fit, 50);
});
async function boot() { try { await C.start(); } catch (e) { if (e.message !== 'Нужен PIN') toast('Сервер недоступен', e.message, '#ff7b72'); } }
boot();
