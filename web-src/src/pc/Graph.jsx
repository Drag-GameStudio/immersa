import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { useUi } from './ui.jsx';

const CW = 230, CH = 108;
const loadView = () => JSON.parse(localStorage.getItem('vrsb-pc-view') || '{"x":380,"y":60,"s":0.9}');

function autoLayout(b, force) {
  const byLayer = new Map();
  for (const c of b.cards) { if (!byLayer.has(c.layer)) byLayer.set(c.layer, []); byLayer.get(c.layer).push(c); }
  const layers = [...byLayer.keys()].sort((a, z) => a - z);
  let changed = false;
  layers.forEach((ly, li) => byLayer.get(ly).forEach((c, k) => {
    if (c.pos2d && !force) return;
    const n = byLayer.get(ly).length;
    c.pos2d = [li * 320, (k - (n - 1) / 2) * 150 + 320]; changed = true;
  }));
  return changed;
}
/** Neat left-to-right layout from the links: sources on the left, fewer crossing arrows, linked cards on the same height. */
export function arrangeCards(b) {
  const cards = b.cards, ids = cards.map(c => c.id), set = new Set(ids);
  const out = new Map(ids.map(i => [i, []])), inn = new Map(ids.map(i => [i, []]));
  for (const l of b.links) if (set.has(l.from) && set.has(l.to) && l.from !== l.to) { out.get(l.from).push(l.to); inn.get(l.to).push(l.from); }
  // drop the arrows that close a loop, so layers are well defined
  const state = new Map(), back = new Set();
  const dfs = u => { state.set(u, 1); for (const v of out.get(u)) { if (state.get(v) === 1) back.add(u + '>' + v); else if (!state.get(v)) dfs(v); } state.set(u, 2); };
  [...ids.filter(i => !inn.get(i).length), ...ids].forEach(i => { if (!state.get(i)) dfs(i); });
  const fw = new Map(ids.map(i => [i, out.get(i).filter(v => !back.has(i + '>' + v))]));
  const layer = new Map(ids.map(i => [i, 0]));
  for (let pass = 0; pass < ids.length; pass++) { let ch = false; for (const u of ids) for (const v of fw.get(u)) if (layer.get(v) < layer.get(u) + 1) { layer.set(v, layer.get(u) + 1); ch = true; } if (!ch) break; }
  const maxL = Math.max(0, ...layer.values());
  const linked = new Set(); for (const u of ids) { if (out.get(u).length || inn.get(u).length) linked.add(u); }
  const catOrder = ['platform', 'frontend', 'auth', 'backend', 'engine', 'ai', 'assets', 'database', 'hosting', 'tools', 'other'];
  for (const c of cards) if (!linked.has(c.id)) layer.set(c.id, Math.min(maxL, c.layer ?? 2)); // cards with no links sit by their role
  const cols = new Map(); for (const c of cards) { const l = layer.get(c.id); if (!cols.has(l)) cols.set(l, []); cols.get(l).push(c.id); }
  const keys = [...cols.keys()].sort((a, z) => a - z);
  const cat = new Map(cards.map(c => [c.id, catOrder.indexOf(c.category) < 0 ? 99 : catOrder.indexOf(c.category)]));
  const idx = new Map(); keys.forEach(k => { cols.get(k).sort((a, z) => cat.get(a) - cat.get(z)).forEach((id, i) => idx.set(id, i)); });
  const nb = new Map(ids.map(i => [i, [...out.get(i), ...inn.get(i)]]));
  for (let pass = 0; pass < 6; pass++) for (const k of (pass % 2 ? [...keys].reverse() : keys)) {
    const bc = id => { const a = nb.get(id).filter(x => layer.get(x) !== layer.get(id)); return a.length ? a.reduce((t, x) => t + idx.get(x), 0) / a.length : idx.get(id); };
    cols.get(k).sort((a, z) => bc(a) - bc(z) || idx.get(a) - idx.get(z)).forEach((id, i) => idx.set(id, i));
  }
  const GAP = 150, y = new Map();
  keys.forEach(k => { const n = cols.get(k).length; cols.get(k).forEach((id, i) => y.set(id, (i - (n - 1) / 2) * GAP)); });
  for (let pass = 0; pass < 4; pass++) for (const k of (pass % 2 ? [...keys].reverse() : keys)) { // pull cards toward their neighbours, never closer than GAP
    const col = cols.get(k), want = col.map(id => { const a = nb.get(id).filter(x => layer.get(x) !== layer.get(id)); return a.length ? a.reduce((t, x) => t + y.get(x), 0) / a.length : y.get(id); });
    const pos = []; want.forEach((w, i) => pos.push(i ? Math.max(w, pos[i - 1] + GAP) : w));
    const shift = (want.reduce((t, w) => t + w, 0) - pos.reduce((t, w) => t + w, 0)) / col.length;
    col.forEach((id, i) => y.set(id, pos[i] + shift));
  }
  const ys = [...y.values()], mid = (Math.min(...ys) + Math.max(...ys)) / 2;
  const res = new Map();
  for (const c of cards) res.set(c.id, [keys.indexOf(layer.get(c.id)) * 320, Math.round(y.get(c.id) - mid + 320)]);
  return res;
}
const centerOf = c => (c?.pos2d ? [c.pos2d[0] + CW / 2, c.pos2d[1] + CH / 2] : [0, 0]);
function edgePoint(cx, cy, tx, ty) {
  const dx = tx - cx, dy = ty - cy, hw = CW / 2 + 6, hh = CH / 2 + 6;
  const t = Math.min(hw / Math.abs(dx || 1e-6), hh / Math.abs(dy || 1e-6));
  return [cx + dx * Math.min(t, 1), cy + dy * Math.min(t, 1)];
}

// Карточка — memo: перерисовывается только если поменялись её данные/выделение
const Card = memo(function Card({ c, sel, dim, hot, flashN, setupKey, onDown, dep }) {
  const { name, unused } = C.choiceFor(c);
  const ws = C.warningsFor(c.id);
  const ref = useRef(null);
  useEffect(() => { // вспышка при клике по риску
    if (!flashN || !ref.current) return;
    ref.current.classList.remove('flash'); void ref.current.offsetWidth; ref.current.classList.add('flash');
  }, [flashN]);
  return (
    <div ref={ref} data-id={c.id} className={'card' + (sel ? ' sel' : '') + (unused ? ' unused' : '') + (dim ? ' dim' : '') + (hot ? ' hot' : '')}
      style={{ '--c': C.COLORS[c.category] || C.COLORS.other, left: c.pos2d?.[0], top: c.pos2d?.[1] }}
      onMouseDown={e => onDown(e, c.id)}>
      <div className="cat">{c.category}</div>
      <div className="nm">{name}</div>
      <div className="why">{unused ? 'Not used in this setup' : c.why}</div>
      {dep && <div className="dep" title={`Runs as the “${dep.id}” container${dep.image ? ' (' + dep.image.replace('build: ', '') + ')' : ''}`}><i />{dep.id}{dep.ports?.length ? ' · :' + dep.ports.join(' :') : ' · internal'}</div>}
      {!!ws.length && <div className="wb" style={{ '--wc': C.SEV[ws[0].severity].color }} title={ws.map(w => w.title).join('\n')}>!{ws.length > 1 ? ws.length : ''}</div>}
    </div>
  );
});

export default function Graph({ fitRef }) {
  const rev = useCoreEvents('project', 'boardLocal');
  const { selectedId, setSelectedId, trace, setTrace, flash } = useUi();
  const b = C.board();
  const graphRef = useRef(null), worldRef = useRef(null), pkRef = useRef(null);
  const view = useRef(loadView());
  const [, force] = useState(0);
  const rerender = useCallback(() => force(x => x + 1), []);
  const [hot, setHot] = useState(false);
  const [dep, setDep] = useState({});
  const pid = C.state.project?.id, nCards = b.cards.length, busyKind = C.state.busy?.kind;
  useEffect(() => { // which cards already run as containers on the server
    let ok = true; if (!pid) return undefined;
    C.deployArch(0).then(d => ok && setDep(Object.fromEntries((d.nodes || []).filter(n => n.card).map(n => [n.card, n])))).catch(() => ok && setDep({}));
    return () => { ok = false; };
  }, [pid, nCards, busyKind]);

  if (autoLayout(b, false)) C.saveBoardSoon();
  const applyView = () => { if (worldRef.current) worldRef.current.style.transform = `translate(${view.current.x}px,${view.current.y}px) scale(${view.current.s})`; };
  useEffect(applyView);

  // ---------- пан, зум, вписать ----------
  const saveView = () => localStorage.setItem('vrsb-pc-view', JSON.stringify(view.current));
  const onBgDown = e => {
    if (e.target.closest('.card') || e.button !== 0) return;
    graphRef.current.classList.add('panning');
    const v = view.current, sx = e.clientX - v.x, sy = e.clientY - v.y; let moved = false;
    const mv = ev => { moved = true; v.x = ev.clientX - sx; v.y = ev.clientY - sy; applyView(); };
    const up = () => { graphRef.current?.classList.remove('panning'); removeEventListener('mousemove', mv); removeEventListener('mouseup', up); saveView(); if (!moved) setSelectedId(null); };
    addEventListener('mousemove', mv); addEventListener('mouseup', up);
  };
  useEffect(() => {
    const g = graphRef.current;
    const onWheel = e => {
      e.preventDefault();
      const v = view.current, r = g.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      const ns = Math.max(0.25, Math.min(2.2, v.s * Math.exp(-e.deltaY * 0.0012)));
      v.x = mx - (mx - v.x) * ns / v.s; v.y = my - (my - v.y) * ns / v.s; v.s = ns; applyView();
      clearTimeout(v.t); v.t = setTimeout(saveView, 300);
    };
    g.addEventListener('wheel', onWheel, { passive: false });
    return () => g.removeEventListener('wheel', onWheel);
  }, []);
  const fit = useCallback(() => {
    const cs = C.board().cards.filter(c => c.pos2d); if (!cs.length || !graphRef.current) return;
    const xs = cs.map(c => c.pos2d[0]), ys = cs.map(c => c.pos2d[1]);
    const x0 = Math.min(...xs) - 40, x1 = Math.max(...xs) + CW + 40, y0 = Math.min(...ys) - 40, y1 = Math.max(...ys) + CH + 60;
    const r = graphRef.current.getBoundingClientRect(), left = innerWidth < 1250 ? 330 : 360, right = innerWidth < 1250 ? innerWidth * 0.45 + 20 : 440;
    const aw = r.width - left - right, ah = r.height - 240, v = view.current;
    v.s = Math.max(0.3, Math.min(1.3, Math.min(aw / (x1 - x0), ah / (y1 - y0))));
    v.x = left + (aw - (x1 - x0) * v.s) / 2 - x0 * v.s; v.y = 10 + (ah - (y1 - y0) * v.s) / 2 - y0 * v.s;
    applyView(); saveView();
  }, []);
  useEffect(() => { fitRef.current = fit; }, [fit, fitRef]);
  useEffect(() => C.on('arrange', () => { // glide every card to its new place, then fit and save
    const cards = C.board().cards; if (cards.length < 2) return;
    const to = arrangeCards(C.board()), from = new Map(cards.map(c => [c.id, c.pos2d || to.get(c.id)]));
    const t0 = performance.now(), D = 480, ease = t => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
    const step = now => {
      const t = Math.min(1, (now - t0) / D), e = ease(t);
      for (const c of cards) { const a = from.get(c.id), z = to.get(c.id); c.pos2d = [Math.round(a[0] + (z[0] - a[0]) * e), Math.round(a[1] + (z[1] - a[1]) * e)]; }
      rerender();
      if (t < 1) requestAnimationFrame(step); else { C.saveBoardSoon(); fit(); }
    };
    requestAnimationFrame(step);
  }), [rerender, fit]);
  useEffect(() => { // first time in this project's architecture: fit everything on screen
    const k = 'vrsb-fit:' + C.state.project?.id;
    if (!C.state.project || !b.cards.length || sessionStorage.getItem(k)) return undefined;
    sessionStorage.setItem(k, '1');
    const t = setTimeout(fit, 120); return () => clearTimeout(t);
  }, [C.state.project?.id, b.cards.length, fit]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- перетаскивание карточки ----------
  const toWorld = (cx, cy) => { const r = graphRef.current.getBoundingClientRect(), v = view.current; return [(cx - r.left - v.x) / v.s, (cy - r.top - v.y) / v.s]; };
  const onCardDown = useCallback((e, id) => {
    if (e.button !== 0) return;
    e.stopPropagation(); e.preventDefault();
    const c = C.cardById(id), [wx, wy] = toWorld(e.clientX, e.clientY), ox = wx - c.pos2d[0], oy = wy - c.pos2d[1];
    let moved = false, raf = 0;
    const mv = ev => { moved = true; const [x, y] = toWorld(ev.clientX, ev.clientY); c.pos2d = [Math.round(x - ox), Math.round(y - oy)];
      if (!raf) raf = requestAnimationFrame(() => { raf = 0; rerender(); }); };
    const up = () => { removeEventListener('mousemove', mv); removeEventListener('mouseup', up);
      if (moved) C.saveBoardSoon(); else setSelectedId(s => (s === id ? null : id)); };
    addEventListener('mousemove', mv); addEventListener('mouseup', up);
  }, [rerender, setSelectedId]);

  // ---------- связи ----------
  const byId = useMemo(() => new Map(b.cards.map(c => [c.id, c])), [b.cards]);
  const hl = trace ? new Set(trace.path.slice(0, -1).map((id, i) => [id, trace.path[i + 1]].sort().join('>'))) : null;
  const links = b.links.map((l, i) => {
    const [x1, y1] = centerOf(byId.get(l.from)), [x2, y2] = centerOf(byId.get(l.to));
    const [ex, ey] = edgePoint(x2, y2, x1, y1), [sx, sy] = edgePoint(x1, y1, x2, y2);
    const mx = (sx + ex) / 2, my = (sy + ey) / 2, dx = ex - sx, dy = ey - sy, len = Math.hypot(dx, dy) || 1;
    const cx = mx - dy / len * 24, cy = my + dx / len * 24;
    const col = C.LINK_COLORS[l.kind] || '#8b949e', kind = C.LINK_COLORS[l.kind] ? l.kind : 'file';
    const st = hl ? (hl.has([l.from, l.to].sort().join('>')) ? 'on' : 'dim') : '';
    return (
      <g key={i}>
        <path className={'lnk ' + st} d={`M${sx},${sy} Q${cx},${cy} ${ex},${ey}`} stroke={col} markerEnd={`url(#ar-${kind})`} />
        <text className={'lbl ' + (st === 'dim' ? 'dim' : '')} x={(sx + 2 * cx + ex) / 4} y={(sy + 2 * cy + ey) / 4 - 4} fill={col} textAnchor="middle">{l.label || l.kind}</text>
      </g>
    );
  });

  // ---------- пакеты: рисуются императивно в rAF, React не трогаем ----------
  const sim = useRef({ packets: [], acc: 0, last: performance.now(), hot: false });
  const traceRef = useRef(trace); traceRef.current = trace;
  useEffect(() => {
    let raf;
    const S = sim.current;
    const spawn = (path, o = {}) => {
      path = (path || []).filter(id => C.cardById(id));
      if (path.length < 2) return null;
      const p = { path, hop: 0, t: 0, dur: o.dur || 450, fail: o.fail ?? -1, color: o.color || '#3fb950', r: o.r || 5, trace: !!o.trace, lat: o.lat || 0, linger: o.linger ?? 2500, onDone: o.onDone };
      S.packets.push(p); return p;
    };
    S.spawn = spawn;
    const hit = (id, red) => {
      const el = worldRef.current?.querySelector(`.card[data-id="${CSS.escape(id)}"]`); if (!el) return;
      const cls = red ? 'flash' : 'hit';
      el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls);
    };
    const tick = now => {
      const dt = Math.min(100, now - S.last); S.last = now;
      const m = C.metrics(), g = pkRef.current;
      if (C.sim.running && m) {
        S.acc += dt / 1000 * Math.min(14, 1.5 + Math.log10(m.L + 1) * 3);
        while (S.acc >= 1) {
          S.acc--;
          const path = C.randomPath(); if (!path) break;
          const fails = Math.random() < m.err, slow = Math.min(4, m.lat / m.s.baseLatencyMs);
          spawn(path, { color: fails ? '#ff4d4f' : m.u > 0.7 ? '#e3b341' : '#3fb950', dur: 360 * slow, fail: fails ? Math.max(1, Math.floor(path.length / 2)) : -1, lat: m.lat * (0.6 + Math.random() * 0.8) });
        }
      }
      const newHot = !!(C.sim.running && m && m.u > 1);
      if (newHot !== S.hot) { S.hot = newHot; setHot(newHot); }
      if (!S.packets.length) { if (g && g.childElementCount) g.innerHTML = ''; raf = requestAnimationFrame(tick); return; }
      let out = '';
      for (let i = S.packets.length - 1; i >= 0; i--) {
        const p = S.packets[i];
        if (p.path.some(id => !C.cardById(id))) { S.packets.splice(i, 1); continue; }
        p.t += dt / p.dur;
        if (p.t >= 1) {
          p.t = 0; p.hop++; hit(p.path[p.hop], p.hop === p.fail);
          if (p.trace) setTrace(tr => (tr ? { ...tr, hop: p.hop } : tr));
          if (p.hop === p.fail) { C.sim.failed++; S.packets.splice(i, 1); continue; }
          if (p.hop >= p.path.length - 1) {
            if (!p.trace) { C.sim.served++; C.sim.lats.push(p.lat); if (C.sim.lats.length > 400) C.sim.lats.shift(); }
            else { const d = p.onDone, lg = p.linger; setTimeout(() => { setTrace(null); d && d(); }, lg); }
            S.packets.splice(i, 1); continue;
          }
        }
        const [x1, y1] = centerOf(C.cardById(p.path[p.hop])), [x2, y2] = centerOf(C.cardById(p.path[p.hop + 1]));
        const ease = t => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2), t = ease(p.t);
        for (let k = 3; k >= 1; k--) {
          const tk = Math.max(0, p.t - k * 0.06), tt = ease(tk);
          out += `<circle cx="${x1 + (x2 - x1) * tt}" cy="${y1 + (y2 - y1) * tt - Math.sin(Math.PI * tk) * 18}" r="${p.r * (1 - k * 0.22)}" fill="${p.color}" opacity="${0.5 - k * 0.12}"/>`;
        }
        out += `<circle class="pkt" cx="${x1 + (x2 - x1) * t}" cy="${y1 + (y2 - y1) * t - Math.sin(Math.PI * p.t) * 18}" r="${p.r}" fill="${p.color}" style="color:${p.color}"/>`;
      }
      if (g) g.innerHTML = out;
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [setTrace]);

  // запуск трассировки эндпоинта (по событию из панели «Карта запросов»)
  useEffect(() => C.on('traceEndpoint', i => {
    const e = C.board().endpoints[i]; if (!e) return;
    const p = sim.current.spawn?.(e.flow, { color: '#ffffff', r: 8, dur: 1100, trace: true });
    if (p) setTrace({ i, path: p.path, e, hop: 0 });
  }), [setTrace]);

  // visual run of an autotest scenario: the same animation, nothing is executed
  useEffect(() => C.on('traceScenario', ({ s, onDone, linger }) => {
    const p = sim.current.spawn?.(s.path, { color: '#3fb950', r: 8, dur: 750, trace: true, linger: linger ?? 1800, onDone });
    if (p) setTrace({ i: -1, test: s, path: p.path, hop: 0 }); else onDone && onDone();
  }), [setTrace]);

  const onPath = trace ? new Set(trace.path) : null;
  return (
    <div id="graph" ref={graphRef} onMouseDown={onBgDown}>
      <div id="world" ref={worldRef}>
        <svg id="links">
          <defs>{Object.entries(C.LINK_COLORS).map(([k, col]) => (
            <marker key={k} id={`ar-${k}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill={col} /></marker>
          ))}</defs>
          {links}
          <g ref={pkRef} />
        </svg>
        {b.cards.map(c => (
          <Card key={c.id} c={c} dep={dep[c.id]} x={c.pos2d?.[0]} y={c.pos2d?.[1]} sel={c.id === selectedId} dim={!!onPath && !onPath.has(c.id)}
            hot={hot && ['backend', 'database'].includes(c.category)} flashN={flash.ids.includes(c.id) ? flash.n : 0}
            setupKey={b.activeSetup} rev={rev} onDown={onCardDown} />
        ))}
      </div>
      {!b.cards.length && (
        <div id="empty"><b>Your architecture will appear here</b><span>Type or dictate your idea in the chat — Claude will design the system,<br />its connections, three setups and a request map, and flag the risks.</span></div>
      )}
      {trace && <TraceBar trace={trace} />}
    </div>
  );
}

function TraceBar({ trace }) {
  const { e, path, hop } = trace, done = hop >= path.length - 1;
  if (trace.test) {
    const t = trace.test;
    return (
      <div id="trace" className="on">
        <b style={{ color: '#3fb950' }}>TEST</b> {C.cardName(t.suite)} <span className="muted">→ {C.cardName(t.target)}</span> <span className="muted">· visual walkthrough, nothing is executed</span><br />
        {path.map((id, k) => (
          <span key={k}>{k > 0 && ' → '}<span style={{ opacity: k <= hop ? 1 : 0.4, fontWeight: k === hop ? 700 : 400, color: k === hop ? '#58a6ff' : undefined }}>{C.cardName(id)}</span></span>
        ))}
        <br />
        {done ? <span style={{ color: '#3fb950' }}>the suite reaches {C.cardName(t.target)} in {path.length - 1} steps</span>
          : <span className="muted">{C.cardName(path[hop])} → {C.cardName(path[hop + 1])}: {t.via[hop] || C.linkLabel(path[hop], path[hop + 1])}</span>}
      </div>
    );
  }
  return (
    <div id="trace" className="on">
      <b style={{ color: C.METHOD_COLORS[e.method] || '#fff' }}>{e.method}</b> <code>{e.path}</code> {e.auth ? '· auth' : ''} — {e.desc}<br />
      {path.map((id, k) => (
        <span key={k}>{k > 0 && ' → '}<span style={{ opacity: k <= hop ? 1 : 0.4, fontWeight: k === hop ? 700 : 400, color: k === hop ? '#58a6ff' : undefined }}>{C.cardName(id)}</span></span>
      ))}
      <br />
      {done ? <span style={{ color: '#3fb950' }}>response returned to the client in {path.length - 1} steps</span>
        : <span className="muted">{C.cardName(path[hop])} → {C.cardName(path[hop + 1])}: {C.linkLabel(path[hop], path[hop + 1])}</span>}
    </div>
  );
}
