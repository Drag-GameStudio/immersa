import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { ICONS } from '../icons.js';
import { Ico } from './icons.jsx';
import * as C from '../core.js';
import { state } from '../core.js';
import { useCoreEvents } from '../hooks.js';

// ---------- общий UI-контекст ПК: тосты, модалки, выбранная карточка, трассировка ----------
/** A colour of a kind, severity, language: the same hex as in VR, darker on the light theme so that it can be read. */
export const tone = hex => `color-mix(in srgb, ${hex || '#8b949e'} var(--keep), #000)`;

const Ctx = createContext(null);
export const useUi = () => useContext(Ctx);

export function UiProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const [modal, setModalRaw] = useState(null); // ReactNode
  const [modalCls, setModalCls] = useState('');
  const setModal = useCallback((node, cls = '') => { setModalRaw(node); setModalCls(cls); }, []);
  const [selectedId, setSelectedId] = useState(null);
  const [trace, setTrace] = useState(null); // { i, path, e, hop }
  const [flash, setFlash] = useState({ ids: [], n: 0 });
  const [chatDraft, setChatDraft] = useState(null);

  const toast = useCallback((title, text, color = 'var(--info)', onClick) => {
    const id = Math.random().toString(36).slice(2);
    setToasts(t => [...t.slice(-5), { id, title, text, color, onClick }]);
    setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 7000);
  }, []);
  const closeModal = useCallback(() => setModalRaw(null), []);
  const flashCards = useCallback(ids => setFlash(f => ({ ids, n: f.n + 1 })), []);

  const value = useMemo(() => ({ toast, modal, setModal, closeModal, selectedId, setSelectedId, trace, setTrace, flash, flashCards, chatDraft, setChatDraft }),
    [toast, modal, setModal, closeModal, selectedId, trace, flash, flashCards, chatDraft]);
  return (
    <Ctx.Provider value={value}>
      {children}
      <div id="toasts">
        <TestToast />
        {toasts.map(t => (
          <div key={t.id} className="toast" style={{ '--sc': t.color }} onClick={() => { t.onClick?.(); setToasts(x => x.filter(y => y.id !== t.id)); }}>
            <b>{t.title}</b><div style={{ whiteSpace: 'pre-line' }}>{t.text}</div>
          </div>
        ))}
      </div>
      <div id="modal" className={modal ? 'on' : ''} onClick={e => { if (e.target.id === 'modal') closeModal(); }}>
        {modal && <div className={'box ' + modalCls}>{modal}</div>}
      </div>
    </Ctx.Provider>
  );
}

// ---------- a notification on the right while tests run: how many passed, how many failed, and the result at the end ----------
function TestToast() {
  useCoreEvents('testLive');
  const L = state.testLive;
  const [gone, setGone] = useState(null);
  const [, tick] = useState(0);
  const [dx, setDx] = useState(0), [drag, setDrag] = useState(false), [fly, setFly] = useState(false);
  const x0 = useRef(null);
  useEffect(() => { if (!L || L.ended) return; const t = setInterval(() => tick(x => x + 1), 1000); return () => clearInterval(t); }, [L?.startedAt, L?.ended]);
  useEffect(() => { if (L?.ended && L.ok) { const t = setTimeout(() => setGone(L.startedAt), 10000); return () => clearTimeout(t); } }, [L?.ended, L?.ok, L?.startedAt]);
  if (!L || gone === L.startedAt) return null;
  const rows = L.checks.filter(Boolean), skipped = rows.filter(c => c.skipped).length;
  const ran = rows.filter(c => !c.skipped), failed = ran.filter(c => !c.ok && !c.ignored).length, passed = ran.filter(c => c.ok || c.ignored).length;
  const total = Math.max(L.total || 0, rows.length), done = rows.length;
  const secs = Math.round(((L.endedAt || Date.now()) - L.startedAt) / 1000);
  const where = L.target === 'local' || L.target === 'code' ? 'on this PC' : L.target ? 'on the server' : '';
  const open = () => { if (L.target === 'code') C.setWorld('tests'); else C.openDevops('tests'); dismiss(); };
  const st = !L.ended ? 'run' : L.ok ? 'ok' : 'bad';
  const dismiss = () => { setFly(true); setTimeout(() => { setGone(L.startedAt); setFly(false); setDx(0); }, 220); }; // the run itself goes on, only the card leaves
  const down = e => { if (e.target.closest('button')) return; x0.current = e.clientX; setDrag(true); try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* no active pointer */ } };
  const move = e => { if (x0.current != null) setDx(Math.max(0, e.clientX - x0.current)); }; // swipe to the right, the way it came in
  const up = () => { if (x0.current == null) return; x0.current = null; setDrag(false); if (dx > 70) dismiss(); else setDx(0); };
  const bad = ran.filter(c => !c.ok && !c.ignored).slice(0, 3);
  return (
    <div className={'toast test-toast tt-' + st} role="status" aria-live="polite" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
      onKeyDown={e => { if (e.key === 'Escape') dismiss(); }}
      style={{ transform: `translateX(${fly ? 420 : dx}px)`, opacity: fly ? 0 : Math.max(0.35, 1 - dx / 260), transition: drag ? 'none' : 'transform .22s var(--ease), opacity .22s', touchAction: 'pan-y' }}>
      <div className="tt-head">
        <b>{st === 'run' ? 'Running tests' : st === 'ok' ? 'All tests passed' : `${failed || 'Some'} test${failed === 1 ? '' : 's'} failed`}</b>
        <span className="muted small">{where}</span>
        <span style={{ flex: 1 }} />
        <button className="ghost tt-x" title="Dismiss (or swipe it to the right)" onClick={dismiss}><Ico n="cross" size={12} /></button>
      </div>
      <div className="tt-bar"><i style={{ width: (L.ended ? 100 : total ? Math.min(100, (done / total) * 100) : 12) + '%' }} /></div>
      <div className="tt-nums">
        <span className="ok"><Ico n="check" size={12} /> {passed} passed</span>
        <span className={failed ? 'bad' : 'muted'}><Ico n="cross" size={12} /> {failed} failed</span>
        {skipped > 0 && <span className="muted">{skipped} skipped</span>}
        <span style={{ flex: 1 }} />
        <span className="muted">{st === 'run' ? `${done}${total ? ' / ' + total : ''}` : ''} {secs}s</span>
      </div>
      {st === 'run' && L.phase && <div className="muted small tt-phase">{L.phase}</div>}
      {bad.map((c, i) => <div key={i} className="small tt-fail">{String(c.name).replace(/^[a-z]+:\s*/i, '')}</div>)}
      {L.ended && <div className="tt-act"><button className="mini" onClick={open}>{st === 'ok' ? 'Open results' : 'See what failed'}</button></div>}
    </div>
  );
}

// ---------- перетаскиваемая/изменяемая/сворачиваемая панель ----------
const LAYOUT_KEY = 'vrsb-pc-layout';
let layout = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}');
for (const v of Object.values(layout)) if (v && v.collapsed !== undefined && v.c === undefined) v.c = v.collapsed; // формат прежней версии
let zTop = 100;
const resetters = new Set();

export function defaults() {
  const W = innerWidth, H = innerHeight, top = 58;
  if (W < 1250) {
    const cw = Math.min(420, W * 0.45);
    return {
      chat: { x: W - cw - 8, y: top, w: cw, h: H - top - 12 },
      warnings: { x: 8, y: top, w: 300, h: 300, c: true }, endpoints: { x: 8, y: top + 46, w: 300, h: 320, c: true },
      sim: { x: 8, y: top + 92, w: 300, h: 320, c: true }, details: { x: 8, y: top + 138, w: 300, h: 300, c: true },
      live: { x: 8, y: top + 184, w: Math.max(300, W - cw - 30), h: 220, c: true }, history: { x: 8, y: top + 230, w: 300, h: 320, c: true },
    };
  }
  return {
    chat: { x: W - 432, y: top, w: 420, h: H - top - 12 },
    warnings: { x: 12, y: top, w: 340, h: Math.round((H - top) * 0.36) - 10 },
    endpoints: { x: 12, y: top + Math.round((H - top) * 0.36), w: 340, h: Math.round((H - top) * 0.34) - 10 },
    history: { x: 12, y: top + Math.round((H - top) * 0.7), w: 340, h: Math.round((H - top) * 0.3) - 12 },
    live: { x: 364, y: H - 232, w: W - 364 - 444, h: 220 },
    sim: { x: W - 432 - 332, y: top, w: 320, h: 330 },
    details: { x: 364, y: top, w: 300, h: 330 },
  };
}
export function resetLayout() {
  layout = {}; localStorage.removeItem(LAYOUT_KEY);
  resetters.forEach(fn => fn());
}
function save(id, L) { layout[id] = L; localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout)); }

/** Внутри <Bare> панели рисуются без собственного окна — как содержимое листа (инспектора). */
const BareCtx = createContext(false);
export const Bare = ({ children }) => <BareCtx.Provider value={true}>{children}</BareCtx.Provider>;
export function Panel(props) {
  const bare = useContext(BareCtx);
  if (bare) return <div className="bare"><div className="pbody" ref={props.bodyRef}>{props.children}</div>{props.footer && <div className="pfoot">{props.footer}</div>}</div>;
  return <FloatPanel {...props} />;
}
function FloatPanel({ id, title, icon, count, children, footer, bodyRef }) {
  const elRef = useRef(null);
  const [L, setL] = useState(() => layout[id] || defaults()[id]);
  const [z, setZ] = useState(() => ++zTop);
  useEffect(() => {
    const fn = () => setL(defaults()[id]);
    resetters.add(fn); return () => resetters.delete(fn);
  }, [id]);
  useEffect(() => { // размер панели меняется мышью за угол (CSS resize) — запоминаем
    const el = elRef.current; let t;
    const ro = new ResizeObserver(() => { clearTimeout(t); t = setTimeout(() => {
      if (L.c) return;
      const r = el.getBoundingClientRect();
      if (Math.abs(r.width - L.w) > 2 || Math.abs(r.height - L.h) > 2) { const n = { ...L, w: r.width, h: r.height }; save(id, n); }
    }, 300); });
    ro.observe(el); return () => { ro.disconnect(); clearTimeout(t); };
  }, [id, L]);
  const onHeadDown = e => {
    if (e.target.closest('button') || e.button !== 0) return;
    e.preventDefault();
    const el = elRef.current, r = el.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
    const mv = ev => { el.style.left = Math.max(0, Math.min(innerWidth - 80, ev.clientX - dx)) + 'px'; el.style.top = Math.max(48, Math.min(innerHeight - 40, ev.clientY - dy)) + 'px'; };
    const up = () => {
      removeEventListener('mousemove', mv); removeEventListener('mouseup', up);
      const r2 = el.getBoundingClientRect(); const n = { ...L, x: r2.left, y: r2.top }; setL(n); save(id, n);
    };
    addEventListener('mousemove', mv); addEventListener('mouseup', up);
  };
  const toggle = () => { const n = { ...L, c: !L.c }; setL(n); save(id, n); };
  const style = { left: Math.max(0, Math.min(innerWidth - 120, L.x)), top: Math.max(48, Math.min(innerHeight - 40, L.y)), width: L.w, height: L.c ? 40 : L.h, zIndex: z };
  return (
    <div ref={elRef} className={'panel' + (L.c ? ' collapsed' : '')} style={style} onMouseDown={() => setZ(++zTop)}>
      <div className="phead" onMouseDown={onHeadDown} onDoubleClick={toggle}>
        <div className="t">{icon} {title} {!!count && <span className="cnt">{count}</span>}</div>
        <button className="ghost" title="Collapse" onClick={toggle}>{L.c ? '▸' : '▾'}</button>
      </div>
      <div className="pbody" ref={bodyRef}>{children}</div>
      {footer && <div className="pfoot">{footer}</div>}
    </div>
  );
}

// ---------- мини-markdown для сообщений Claude ----------
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const MD = new Map();
export function mdToHtml(s) {
  const hit = MD.get(s); if (hit !== undefined) return hit;
  const r = mdRaw(s);
  if (MD.size > 300) MD.delete(MD.keys().next().value);
  MD.set(s, r); return r;
}
function mdRaw(s) {
  const svgIco = n => `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICONS[n]}"/></svg>`;
// Line-based markdown for chat messages: paragraphs, real lists, status lines (✓ ⚠ ✕), log blocks and code.
  const inline = x => x
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|[\s(«])(https?:\/\/[^\s<)»]+[^\s<)».,;:!?])/g, '$1<a href="$2" target="_blank" rel="noreferrer">$2</a>');
  const ST = /^\s*(✓|✔|⚠|⚠️|✕|✗|❌|·)\s*(.*)$/;
  const LOG = /^(\s*[\w.-]+-\d+\s*\||\s*(Mem|Swap):|\s*vrsb-[\w-]+(\s|$)|\s*\[\d+\]\s|\s*\d{4}-\d\d-\d\d[ T]\d\d:\d\d)/;
  const out = [], code = [];
  let t = esc(s).replace(/```[a-z-]*\n?([\s\S]*?)```/g, (_, c) => { code.push(c.replace(/\n$/, '')); return `\u0000${code.length - 1}\u0000`; });
  let list = null, log = [], para = [];
  const flushPara = () => { if (para.length) { out.push(`<p>${para.map(inline).join('<br>')}</p>`); para = []; } };
  const flushList = () => { if (list) { out.push(`<${list.t}>${list.items.map(i => `<li>${inline(i)}</li>`).join('')}</${list.t}>`); list = null; } };
  const flushLog = () => { if (log.length) { out.push(`<pre class="log">${log.join('\n')}</pre>`); log = []; } };
  const flush = () => { flushPara(); flushList(); flushLog(); };
  for (const raw of t.split('\n')) {
    const line = raw.replace(/\s+$/, '');
    let m;
    if (!line.trim()) { flush(); continue; }
    if ((m = line.match(/^\u0000(\d+)\u0000$/))) { flush(); out.push(`<pre>${code[+m[1]]}</pre>`); continue; }
    if (LOG.test(line)) { flushPara(); flushList(); log.push(line.trim()); continue; }
    flushLog();
    if ((m = line.match(/^#{1,4}\s+(.+)$/))) { flush(); out.push(`<p class="h">${inline(m[1])}</p>`); continue; }
    if ((m = line.match(ST))) {
      flushPara(); flushList();
      const k = /✓|✔/.test(m[1]) ? 'ok' : /⚠/.test(m[1]) ? 'warn' : m[1] === '·' ? 'skip' : 'bad';
      out.push(`<div class="msl msl-${k}"><i>${svgIco({ ok: 'check', warn: 'alert', skip: 'minus', bad: 'cross' }[k])}</i><span>${inline(m[2])}</span></div>`); continue;
    }
    if ((m = line.match(/^\s*(?:[-*•])\s+(.+)$/))) { flushPara(); if (list?.t !== 'ul') { flushList(); list = { t: 'ul', items: [] }; } list.items.push(m[1]); continue; }
    if ((m = line.match(/^\s*\d+[.)]\s+(.+)$/))) { flushPara(); if (list?.t !== 'ol') { flushList(); list = { t: 'ol', items: [] }; } list.items.push(m[1]); continue; }
    if (list && /^\s{2,}\S/.test(raw)) { list.items[list.items.length - 1] += ' ' + line.trim(); continue; }
    flushList(); para.push(line);
  }
  flush();
  return out.join('').replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${code[+i]}</code>`);
}

/** Всегда видимая кнопка «Стоп», пока Claude работает. */
export function StopBtn({ small }) {
  useCoreEvents('busy');
  const { toast } = useUi();
  const [wait, setWait] = useState(false);
  if (!state.busy) return null;
  const go = async e => {
    e?.stopPropagation(); setWait(true);
    try { await C.stopClaude(); } catch (err) { toast('Stop', err.message, 'var(--bad)'); }
    finally { setTimeout(() => setWait(false), 1500); }
  };
  return <button className={'stop-btn' + (small ? ' small' : '')} onClick={go} disabled={wait} title="Stop Claude (Shift+Esc)">{wait ? <i className="lt-spin" /> : '■ Stop'}</button>;
}


// Loading state with the animated Immersa mark (used everywhere instead of "Loading…").
export function Loader({ text = 'Loading', small = false }) {
  return <div className={'ld' + (small ? ' ld-s' : '')}><img src="/loader.svg" alt="" /><span>{text}…</span></div>;
}
