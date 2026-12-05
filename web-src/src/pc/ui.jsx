import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import * as C from '../core.js';
import { state } from '../core.js';
import { useCoreEvents } from '../hooks.js';

// ---------- общий UI-контекст ПК: тосты, модалки, выбранная карточка, трассировка ----------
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

  const toast = useCallback((title, text, color = '#58a6ff', onClick) => {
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
  let t = esc(s);
  t = t.replace(/```[a-z-]*\n?([\s\S]*?)```/g, (_, c) => `<pre>${c}</pre>`);
  t = t.replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  t = t.replace(/^#{1,4}\s+(.+)$/gm, '<b>$1</b>').replace(/^\s*[-*]\s+(.+)$/gm, '• $1');
  return t.replace(/\n/g, '<br>').replace(/<pre>([\s\S]*?)<\/pre>/g, (_, c) => `<pre>${c.replace(/<br>/g, '\n')}</pre>`);
}

/** Всегда видимая кнопка «Стоп», пока Claude работает. */
export function StopBtn({ small }) {
  useCoreEvents('busy');
  const { toast } = useUi();
  const [wait, setWait] = useState(false);
  if (!state.busy) return null;
  const go = async e => {
    e?.stopPropagation(); setWait(true);
    try { await C.stopClaude(); } catch (err) { toast('Stop', err.message, '#ff7b72'); }
    finally { setTimeout(() => setWait(false), 1500); }
  };
  return <button className={'stop-btn' + (small ? ' small' : '')} onClick={go} disabled={wait} title="Stop Claude (Shift+Esc)">{wait ? '…' : '■ Stop'}</button>;
}


// Loading state with the animated Immersa mark (used everywhere instead of "Loading…").
export function Loader({ text = 'Loading', small = false }) {
  return <div className={'ld' + (small ? ' ld-s' : '')}><img src="/loader.svg" alt="" /><span>{text}…</span></div>;
}
