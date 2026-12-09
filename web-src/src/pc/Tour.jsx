import { useEffect, useLayoutEffect, useState } from 'react';
import { Ico } from './icons.jsx';
import { ICONS } from '../icons.js';
import { createPortal } from 'react-dom';

// First-run onboarding: a short spotlight tour over the real UI.
const KEY = 'immersa-tour-done';
export const tourDone = () => { try { return !!localStorage.getItem(KEY); } catch { return true; } };
const markDone = () => { try { localStorage.setItem(KEY, '1'); } catch { /* ignore */ } };

const STEPS = [
  { title: 'Welcome to Immersa', text: 'Turn an idea into a running, tested app. You describe it — Claude designs, codes, deploys and tests it, and you stay in control at every step.', badge: 'home' },
  { target: '[data-w="arch"]', badge: '1', title: 'Architecture', text: 'Claude lays out what the system is made of — frontend, backend, database — as cards. Click any card for details; risks are flagged in red.' },
  { target: '[data-w="logic"]', badge: '2', title: 'Logic', text: 'How each part works, step by step: modules, flows and endpoints. Use it to check the idea before any code is written.' },
  { target: '[data-w="code"]', badge: '3', title: 'Code', text: 'Every file and how they connect. Claude writes the code straight into your project folder.' },
  { target: '[data-w="devops"]', badge: '4', title: 'DevOps', text: 'Add your own server by IP and login, let Immersa check and set it up, then deploy your apps there with one button — with tests, a live map of what runs where, and sizing with monthly cost.' },
  { target: '.hub-actions', badge: 'sparkle', title: 'Start here', text: 'Create a new project and describe your idea in the chat (or by voice). Claude always shows a plan first — nothing runs until you approve it. Everything is saved in the project’s .immersa_cache folder.', last: true },
];

export function Tour({ onClose, onNew, onImport }) {
  const [i, setI] = useState(0);
  const [rect, setRect] = useState(null);
  const s = STEPS[i];

  useLayoutEffect(() => {
    const measure = () => {
      const el = s.target && document.querySelector(s.target);
      const r = el?.getBoundingClientRect();
      setRect(r && r.width ? { x: r.left, y: r.top, w: r.width, h: r.height } : null);
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [i, s.target]);

  const close = () => { markDone(); onClose(); };
  const next = () => (s.last ? close() : setI(i + 1));
  useEffect(() => {
    const k = e => {
      if (e.key === 'Escape') close();
      else if (e.key === 'ArrowRight' || e.key === 'Enter') next();
      else if (e.key === 'ArrowLeft' && i) setI(i - 1);
    };
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  });

  const pad = 8;
  // Card goes under the target, clamped to the viewport; centered when there is no target.
  let cardStyle = {};
  if (rect) {
    const W = 360, vw = window.innerWidth, vh = window.innerHeight;
    const left = Math.min(Math.max(16, rect.x + rect.w / 2 - W / 2), vw - W - 16);
    const below = rect.y + rect.h + pad + 14;
    cardStyle = below + 240 < vh ? { left, top: below } : { left, bottom: vh - rect.y + pad + 14 };
  }

  return createPortal(
    <div className="tour" role="dialog" aria-label="Immersa tour">
      {rect
        ? <div className="tour-hole" style={{ left: rect.x - pad, top: rect.y - pad, width: rect.w + pad * 2, height: rect.h + pad * 2 }} />
        : <div className="tour-dim" />}
      <div className={'tour-card' + (rect ? '' : ' center')} style={cardStyle} key={i}>
        <div className="tour-head"><b className="tour-badge">{ICONS[s.badge] ? <Ico n={s.badge} size={15} /> : s.badge}</b><h3>{s.title}</h3></div>
        <p>{s.text}</p>
        <div className="tour-foot">
          <div className="tour-dots">{STEPS.map((_, k) => <i key={k} className={k === i ? 'on' : ''} onClick={() => setI(k)} />)}</div>
          {!s.last && <button className="tour-skip" onClick={close}>Skip</button>}
          {i > 0 && <button className="ghost-btn" onClick={() => setI(i - 1)}>Back</button>}
          {s.last ? (
            <>
              <button className="ghost-btn" onClick={() => { close(); onImport(); }}>Import</button>
              <button className="primary-btn" onClick={() => { close(); onNew(); }}>New project</button>
            </>
          ) : <button className="primary-btn" onClick={next}>{i ? 'Next' : 'Show me'}</button>}
        </div>
      </div>
    </div>,
    document.body,
  );
}
