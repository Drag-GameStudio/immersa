// Миры ПК-режима: Главное меню, Логика кода, DevOps и цены, Код. Архитектура — это Graph + панели (PcApp).
import { Fragment, memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Bare, Loader, StopBtn, useUi } from './ui.jsx';
import { HistoryPanel, SimPanel } from './panels.jsx';
import { Gear, Home, Ico, Mic, Terminal, Visor } from './icons.jsx';
import { Tour, tourDone } from './Tour.jsx';
import { ArchPanel, ServerStats } from './Arch.jsx';
import { DomainPanel } from './Domain.jsx';
import { DeployPanel, HostsPanel } from './Servers.jsx';
import { LoadPanel } from './Load.jsx';
import { TestsPanel, PreDeployCard } from './Tests.jsx';
import { SecretsPanel } from './Secrets.jsx';
import { VolumesPanel } from './Volumes.jsx';
import { LocalCard } from './Local.jsx';

const { state } = C;
const money = v => v == null || isNaN(v) ? '—' : v === 0 ? '$0' : `$${Number(v).toLocaleString('en-US', { maximumFractionDigits: v < 10 ? 2 : 0 })}`;
const hostOk = s => s.verified ?? (s.kind === 'api' || /^(this pc|your server|your vps|cloudflare)/i.test(s.provider || ''));
const Empty = ({ icon, text }) => <div className="empty"><div className="ei">{icon}</div><div>{text}</div></div>;
const fail = toast => e => toast('Error', e.message, '#ff7b72');

// ===================== навигация между мирами =====================
export function WorldNav() {
  useCoreEvents('world', 'project');
  const ref = useRef(null);
  const [pill, setPill] = useState(null);
  useLayoutEffect(() => {
    const el = ref.current?.querySelector('.wn.on');
    if (el) setPill({ left: el.offsetLeft, width: el.offsetWidth });
  }, [state.world]);
  const usable = w => w.id === 'hub' || w.global || !!state.project;
  const shown = C.visibleWorlds().filter(w => w.nav !== false);
  useEffect(() => { // Ctrl/Cmd + 1..7 switch the world, like the tabs of a native app
    const k = e => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || !/^[1-9]$/.test(e.key)) return;
      const w = shown[+e.key - 1];
      if (w && usable(w) && !/input|textarea|select/i.test(document.activeElement?.tagName || '')) { e.preventDefault(); C.setWorld(w.id); }
    };
    addEventListener('keydown', k); return () => removeEventListener('keydown', k);
  });
  const arrows = e => { // arrow keys walk the menu, Home / End jump to the ends
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const bs = [...ref.current.querySelectorAll('.wn:not(:disabled)')]; const i = bs.indexOf(document.activeElement);
    if (i < 0) return; e.preventDefault();
    const n = e.key === 'Home' ? bs[0] : e.key === 'End' ? bs[bs.length - 1] : bs[(i + (e.key === 'ArrowRight' ? 1 : -1) + bs.length) % bs.length];
    n.focus(); n.click();
  };
  return (
    <div id="worldNav" ref={ref} role="tablist" aria-label="Sections" onKeyDown={arrows}>
      {pill && <div className="wn-pill" style={{ transform: `translateX(${pill.left}px)`, width: pill.width }} />}
      {shown.map(w => (
        <button key={w.id} data-w={w.id} className={'wn' + (state.world === w.id || (w.id === 'servers' && state.world === 'optimize') ? ' on' : '')} style={{ '--wc': w.color }} title={`${w.hint}  ·  Ctrl+${shown.indexOf(w) + 1}`} role="tab" aria-selected={state.world === w.id} tabIndex={state.world === w.id ? 0 : -1}
          onClick={() => C.setWorld(w.id)} disabled={w.id !== 'hub' && !w.global && !state.project}>
          <span className="wi"><Icon id={w.id} /></span><span className="wt">{w.title}</span>
        </button>
      ))}
    </div>
  );
}

const ICONS = {
  hub: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
  arch: <><circle cx="6" cy="6" r="2.5" /><circle cx="18" cy="6" r="2.5" /><circle cx="12" cy="18" r="2.5" /><path d="M8 7.5l3 8M16 7.5l-3 8M8.5 6h7" /></>,
  logic: <><path d="M4 6h10M4 12h16M4 18h7" /><circle cx="18" cy="6" r="2" /><circle cx="15" cy="18" r="2" /></>,
  devops: <><path d="M4 17l5-5 4 4 7-8" /><path d="M15 8h5v5" /></>,
  code: <><path d="M9 7l-5 5 5 5M15 7l5 5-5 5" /></>,
  tests: <><path d="M5 5h14v14H5z" /><path d="M8.5 12.5l2.5 2.5 4.5-5" /></>,
  testrun: <><circle cx="12" cy="12" r="9" /><path d="M10 8.5v7l6-3.5z" /></>,
  servers: <><rect x="3" y="4" width="18" height="6" rx="1.5" /><rect x="3" y="14" width="18" height="6" rx="1.5" /><path d="M7 7h.01M7 17h.01" /></>,
  optimize: <><path d="M13 3L5 13h6l-1 8 8-10h-6z" /></>,
};
export const Icon = ({ id }) => <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{ICONS[id]}</svg>;

/** Обёртка мира: «apple»-появление + HUD-сканер в стиле Железного человека. */
export function WorldStage({ world, children, className = '' }) {
  return (
    <div key={world} className={'stage ' + className} data-world={world}>
      <div className="hud-scan" />
      <div className="hud-corners"><i /><i /><i /><i /></div>
      {children}
    </div>
  );
}

// ===================== сборка: архитектура → логика → DevOps → промпт → код =====================
export function BuildBar() {
  useCoreEvents('project', 'busy');
  const { toast, setModal } = useUi();
  const p = state.project; if (!p || C.isCompiled()) return null; // a finished program: there is nothing to build step by step
  const m = p.meta || {}, busy = !!state.busy;
  const steps = [
    ['arch', 'Architecture', p.board.cards.length > 0],
    ['logic', 'Logic', (m.logic?.modules || []).length > 0],
    ...(C.isWeb() ? [['devops', 'DevOps', (m.devops?.tiers || []).length > 0]] : [['tests', 'Tests', !!m.codeTests?.ok]]),
    ['prompt', 'Prompt', !!m.prompt?.text],
  ];
  const openPrompt = async () => {
    try { const r = await C.buildPrompt(); setModal(<PromptModal text={r.text} path={r.path} />, 'wide'); } catch (e) { fail(toast)(e); }
  };
  return (
    <div className="buildbar">
      {steps.map(([id, label, ok], i) => (
        <Fragment key={id}>
          {i > 0 && <span className={'bb-line' + (ok ? ' ok' : '')} />}
          <button className={'bb-step' + (ok ? ' ok' : '') + (state.world === id ? ' cur' : '')}
            onClick={() => id === 'prompt' ? openPrompt() : C.setWorld(id)}>{ok ? '✓ ' : ''}{label}</button>
        </Fragment>
      ))}
      <span className="bb-line" />
      <button className="bb-go" disabled={busy || !p.board.cards.length || m.readonly}
        title={m.readonly ? 'Read-only project' : 'Claude drafts an implementation plan, then writes the code once you approve it'}
        onClick={() => C.implement().then(() => toast('Implementation plan', 'Claude is preparing a plan — approve it in the chat.', '#5ee7ff')).catch(fail(toast))}>
        Write the code
      </button>
    </div>
  );
}

function PromptModal({ text, path }) {
  const { closeModal } = useUi();
  return (
    <>
      <h3 style={{ marginTop: 0 }}>Build prompt</h3>
      <p className="muted">Assembled from every world: architecture, logic, pricing. {path ? <>Saved to <code>{path}</code>.</> : 'Read-only project — file not written.'}</p>
      <pre className="prompt-pre">{text}</pre>
      <div className="row">
        <button className="pri" onClick={e => { navigator.clipboard.writeText(text); e.currentTarget.textContent = 'Copied ✓'; }}>Copy</button>
        <button onClick={closeModal}>Close</button>
      </div>
    </>
  );
}

/** Кнопка, которая объясняет, почему она неактивна (подсказка при наведении). */
export function TipButton({ reason, className = 'primary-btn', onClick, children }) {
  return (
    <span className={'tip' + (reason ? ' has' : '')} data-tip={reason || undefined}>
      <button className={className} disabled={!!reason} onClick={onClick}>{children}</button>
    </span>
  );
}

// ===================== память проекта =====================
export function MemoryPanel() {
  useCoreEvents('project');
  const { toast } = useUi();
  const pid = state.current;
  const [d, setD] = useState(null), [text, setText] = useState(''), [busy, setBusy] = useState(false);
  useEffect(() => { if (pid) C.memoryGet().then(r => { setD(r); setText(r.text); }).catch(fail(toast)); }, [pid]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!pid) return <div className="muted">Open a project first.</div>;
  if (!d) return <Loader />;
  const dirty = text !== d.text;
  const save = () => { setBusy(true); C.memorySave(text).then(r => { setD(r); setText(r.text); toast('Memory', 'Saved — Claude reads it in every task', '#3fb950'); }).catch(fail(toast)).finally(() => setBusy(false)); };
  return (
    <div className="sv-card mem-card">
      <div className="sv-top"><b>Project memory</b><span className="muted small">{d.path}</span></div>
      <p className="muted small">Claude reads this file at the start of every task, so decisions are not forgotten between chats. “Facts” is updated by Immersa; add your own lines under “Decisions”, or write “запомни …” in the chat. API keys are kept in Secrets — only their names appear here.</p>
      <textarea className="mem-text" spellCheck={false} value={text} onChange={e => setText(e.target.value)} />
      <div className="row"><span style={{ flex: 1 }} />{dirty && <button className="mini" onClick={() => setText(d.text)}>Undo</button>}<button className="primary-btn" disabled={!dirty || busy} onClick={save}>{busy ? <><i className="lt-spin" />{' Saving…'}</> : 'Save'}</button></div>
    </div>
  );
}

// ===================== план с подтверждением =====================
export function PlanActions({ planId }) {
  useCoreEvents('project', 'busy');
  const { toast } = useUi();
  const pl = C.plan();
  // The plan lives in project.meta; right after the message arrives the project may still be loading — check once before calling it closed.
  const [checked, setChecked] = useState(false);
  const missing = !pl || pl.id !== planId;
  useEffect(() => { if (missing && !checked) C.reloadProject().finally(() => setChecked(true)); }, [missing, checked]);
  if (missing) return <div className="plan-done">{checked ? 'plan closed' : <Loader small text="Loading plan" />}</div>;
  return (
    <div className="plan-actions">
      <button className="pri glow" disabled={!!state.busy} onClick={() => C.approvePlan().catch(fail(toast))}>Run plan</button>
      <button onClick={() => C.rejectPlan().catch(fail(toast))}>Cancel</button>
      <button className="ghost-btn" disabled={!!state.busy} title="Uses the model for big and risky tasks (Settings → Models), whatever the size of this plan."
        onClick={() => C.approvePlan(true).catch(fail(toast))}>Run with strongest model</button>
      <span className="muted">or tell Claude in the chat what to change</span>
    </div>
  );
}

// ===================== ГЛАВНОЕ МЕНЮ =====================
const plural = (n, a, b, c) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? a : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? b : c}`;

export function HubView() {
  useCoreEvents('projects', 'project', 'busy', 'info');
  const { setModal, toast, modal } = useUi();
  const [tour, setTour] = useState(false);
  // First launch: show the tour once any first-run dialog (folder choice, PIN) is closed.
  useEffect(() => { if (!tour && !modal && !tourDone()) { const t = setTimeout(() => setTour(true), 500); return () => clearTimeout(t); } }, [modal]); // eslint-disable-line react-hooks/exhaustive-deps
  const open = async id => { C.sim.running = false; if (id !== state.current) await C.selectProject(id); C.setWorld('arch'); };
  const create = () => setModal(<NewProject />);
  const cur = state.projects.find(p => p.id === state.current);
  return (
    <div className="hub">
      <div className="hub-hero">
        <div className="hub-title">
          <h1>Projects</h1>
          <p className="hub-lead">Describe an idea — Immersa designs the architecture, maps the logic, writes the code, then deploys and tests it.</p>
          <div className="hub-steps">{C.WORLDS.filter(w => w.step && !w.notWeb).map(w => <span key={w.id}><b>{w.step}</b>{w.title}<small>{w.hint}</small></span>)}</div>
          <p className="hub-meta">{state.info?.engine || 'Claude Code'} · {state.projects.length} project{state.projects.length === 1 ? '' : 's'}{state.info?.fullAccess ? ' · full PC access' : ''} · <button className="linkbtn" onClick={() => setTour(true)}>Take the tour</button></p>
          <div className="row hub-actions">
            {cur && <button className="primary-btn" onClick={() => open(cur.id)}>Continue “{cur.title}”</button>}
            <button className="ghost-btn" onClick={create}>New project</button>
            <button className="ghost-btn" onClick={() => setModal(<ImportModal />, 'wide')}>Import</button>
            <button className="ghost-btn" title="Build the inner architecture of a finished program: .exe, .dll, .jar, .apk" onClick={() => setModal(<ImportModal program />, 'wide')}>Take a program apart</button>
          </div>
        </div>
      </div>
      <div className="hub-grid stagger">
        {state.projects.map((p, i) => <ProjectTile key={p.id} p={p} i={i} cur={p.id === state.current} onOpen={() => open(p.id)} />)}
        <div className="ptile add" style={{ '--i': state.projects.length }} onClick={create}><div className="plus">＋</div><div>New project</div></div>
      </div>
      {tour && <Tour onClose={() => setTour(false)} onNew={create} onImport={() => setModal(<ImportModal />, 'wide')} />}
    </div>
  );
}

/** The name comes first: it is also the name of the folder, and the folder is not renamed later. */
function NewProject() {
  const { closeModal, toast } = useUi();
  const [name, setName] = useState(''), [wait, setWait] = useState(false);
  const clean = name.replace(/\s+/g, ' ').trim();
  const same = state.projects.some(p => p.title.toLowerCase() === clean.toLowerCase());
  const go = async e => {
    e.preventDefault(); if (!clean || wait) return; setWait(true);
    try { await C.newProject(clean); closeModal(); C.setWorld('arch'); toast(clean, 'Describe your idea in the chat — Claude will show a plan first.', '#5ee7ff'); }
    catch (x) { setWait(false); toast('New project', x.message, '#ff7b72'); }
  };
  return (
    <form onSubmit={go}>
      <h3 style={{ marginTop: 0 }}>New project</h3>
      <label className="muted" htmlFor="np-name">What is it called?</label>
      <input id="np-name" autoFocus maxLength={60} value={name} onChange={e => setName(e.target.value)} placeholder="For example: Coffee shop bot" style={{ width: '100%', boxSizing: 'border-box', marginTop: 6 }} />
      <p className="muted small" style={{ minHeight: 18 }}>{same ? 'You already have a project with this name. The new one gets its own folder.' : 'The project folder gets this name too.'}</p>
      <div className="row" style={{ justifyContent: 'flex-end' }}>
        <button type="button" onClick={closeModal}>Cancel</button>
        <button className="primary-btn" disabled={!clean || wait}>{wait ? 'Creating…' : 'Create'}</button>
      </div>
    </form>
  );
}

function DeleteProject({ p }) {
  const { closeModal, toast } = useUi();
  const [srv, setSrv] = useState(false), [wait, setWait] = useState(false);
  const go = async () => {
    setWait(true);
    try {
      const was = state.project?.id === p.id;
      await C.deleteProject(p.id, srv);
      closeModal(); toast('Project', `“${p.title}” deleted`, '#8b949e');
      if (was) location.reload(); else C.refreshProjects && C.refreshProjects();
    } catch (e) { setWait(false); toast('Error', e.message, '#ff7b72'); }
  };
  return (
    <div className="confirm">
      <h3>Delete “{p.title}”?</h3>
      <p className="muted">The project leaves Immersa: its chat, architecture, logic and settings. The folder with the code on this PC is <b>not</b> touched ({p.workDir}) — import it again later and everything comes back.</p>
      <label className="small dp-ck"><input type="checkbox" checked={srv} onChange={e => setSrv(e.target.checked)} />
        <span>Also remove it from the server: containers, images, its data volumes and the address. <b>Its data on the server is lost.</b> (A database in the shared PostgreSQL stays.)</span></label>
      <div className="row dp-actions">
        <button className="ghost-btn" onClick={closeModal} disabled={wait}>Cancel</button>
        <button className="danger-btn" onClick={go} disabled={wait}>{wait ? <><i className="lt-spin" />{' Deleting…'}</> : 'Delete'}</button>
      </div>
    </div>
  );
}

function RenameProject({ p }) {
  const { closeModal, toast } = useUi();
  const [name, setName] = useState(p.title), [wait, setWait] = useState(false), ref = useRef(null);
  useEffect(() => { ref.current?.focus(); ref.current?.select(); }, []);
  const go = async () => {
    const t = name.trim();
    if (!t || t === p.title) return closeModal();
    setWait(true);
    try { await C.renameProject(p.id, t); closeModal(); toast('Project', `Renamed to “${t.slice(0, 60)}”`, '#30d158'); C.refreshProjects && C.refreshProjects(); }
    catch (e) { setWait(false); toast('Error', e.message, '#ff7b72'); }
  };
  return (
    <div className="confirm">
      <h3>Rename project</h3>
      <input ref={ref} className="rn-input" value={name} maxLength={60} spellCheck={false} onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') go(); }} />
      <div className="row dp-actions">
        <button className="ghost-btn" onClick={closeModal} disabled={wait}>Cancel</button>
        <button className="primary-btn" onClick={go} disabled={wait || !name.trim()}>{wait ? <><i className="lt-spin" />{' Saving…'}</> : 'Rename'}</button>
      </div>
    </div>
  );
}

const ProjectTile = memo(function ProjectTile({ p, i, cur, onOpen }) {
  const { setModal } = useUi();
  return (
    <div className={'ptile' + (cur ? ' cur' : '')} style={{ '--i': i }} onClick={onOpen}>
      <button className="pt-del pt-ren" title="Rename project" aria-label="Rename project" disabled={!!p.busy} onClick={e => { e.stopPropagation(); setModal(<RenameProject p={p} />); }}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 20h4l10.5-10.5a2.1 2.1 0 00-3-3L5 17v3zM13.5 8.5l3 3" /></svg>
      </button>
      <button className="pt-del" title="Delete project" aria-label="Delete project" disabled={!!p.busy} onClick={e => { e.stopPropagation(); setModal(<DeleteProject p={p} />); }}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 002 2h6a2 2 0 002-2l1-12M9 7V4h6v3" /></svg></button>
      <div className="pt-head">
        <div className="pt-title">{p.busy ? '· ' : ''}{p.title}</div>
        {p.imported && <span className="tag">imported</span>}{p.readonly && <span className="tag ro">read-only</span>}
      </div>
      <div className="pt-sum">{p.summary || (p.cards ? '' : 'Empty — describe your idea')}</div>
      <div className="pt-dots">{(p.categories || []).map((c, k) => <i key={k} style={{ background: C.COLORS[c] || C.COLORS.other }} />)}</div>
      <div className="pt-stats">
        <span>{`${p.cards} component${p.cards === 1 ? '' : 's'}`}</span><span>{`${p.modules || 0} module${p.modules === 1 ? '' : 's'}`}</span>{p.warnings ? <span className="w"><Ico n="alert" size={12} /> {p.warnings}</span> : null}
        {p.prices?.length ? <span className="price">{p.prices.map(money).join(' · ')}</span> : null}
      </div>
      <div className="pt-foot">{p.missing ? <><Ico n="alert" size={12} /> folder not found</> : C.ago(p.updatedAt)}</div>
    </div>
  );
});

export function Reactor({ busy, small }) {
  return (
    <div className={'reactor' + (busy ? ' busy' : '') + (small ? ' small' : '')}>
      <div className="r r1" /><div className="r r2" /><div className="r r3" /><div className="r r4" /><div className="core" />
    </div>
  );
}

function FolderPicker({ onPick, pickLabel }) {
  const { toast } = useUi();
  const [list, setList] = useState(null);
  const go = async dir => { try { setList(await C.listDirs(dir)); } catch (e) { toast('Folders', e.message, '#ff7b72'); } };
  useEffect(() => { go(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const join = (a, n) => a.replace(/[\\/]$/, '') + (a.includes('\\') ? '\\' : '/') + n;
  if (!list) return <Loader />;
  return (
    <>
      <div className="crumb">{list.path}</div>
      <div className="row" style={{ marginTop: 8 }}>
        <button disabled={!list.parent} onClick={() => go(list.parent)}><Ico n="up" size={13} /> Up</button>
        {list.drives.map(d => <button key={d} onClick={() => go(d)}>{d}</button>)}
        <button onClick={() => go(list.home)}><Home /></button>
        <span style={{ flex: 1 }} />
        <button className="pri" onClick={() => onPick(list.path)}>{pickLabel}</button>
      </div>
      <div className="dirs">
        {list.dirs.length ? list.dirs.map(d => <div key={d} className="dir" onClick={() => go(join(list.path, d))}>{d}</div>) : <div className="dir muted">empty</div>}
      </div>
    </>
  );
}

/** What will be brought before the first analysis. The tools are free and open source; they stay in Immersa's own data folder. */
function ReTools() {
  const [t, setT] = useState(null);
  useEffect(() => { C.reTools().then(setT).catch(() => {}); }, []);
  if (!t) return null;
  const need = t.tools.filter(x => !x.ready), mb = need.reduce((n, x) => n + x.mb, 0);
  return <p className="muted small">{t.problem || (need.length ? `Tools used: ${t.tools.map(x => x.title).join(', ')} (free, open source). Missing ones are downloaded when the program needs them, up to ${mb} MB, once.` : 'All tools are ready.')}</p>;
}

function ImportModal({ program = false }) {
  const { closeModal, toast } = useUi();
  const [busy, setBusy] = useState(false);
  const [path, setPath] = useState(null);   // the chosen folder
  const [guess, setGuess] = useState(null); // what Immersa thinks it is
  const [kind, setKind] = useState('');     // '' = decide automatically
  const [url, setUrl] = useState('');       // or: a GitHub repository to download
  const [name, setName] = useState('');     // of a compiled program
  const [typed, setTyped] = useState('');   // a pasted path: a folder or one file
  const comp = guess?.compiled?.compiled;
  const clone = async e => {
    e.preventDefault(); setBusy(true);
    try { const r = await C.githubClone(url.trim()); closeModal(); C.setWorld('arch'); toast('GitHub', `“${r.title}” was downloaded to ${r.path}. Reading the code…`, '#3fb950'); }
    catch (x) { setBusy(false); toast('GitHub', x.message, '#ff7b72'); }
  };
  const pick = async p => {
    setPath(p); setGuess(null); setKind('');
    try {
      const g = await C.detectKind(p); setGuess(g);
      if (g.compiled?.compiled) { setKind(program || !g.codeFiles ? 'compiled' : ''); setName(p.replace(/[\\/]+$/, '').split(/[\\/]/).pop().replace(/\.(exe|dll|jar|apk)$/i, '')); }
      else if (program) { setPath(null); toast('No program here', 'There is no .exe, .jar or .apk in this folder. Choose the folder the program is installed in.', '#ff7b72'); }
    } catch (e) { setPath(null); toast('Import', e.message, '#ff7b72'); }
  };
  const go = async () => {
    setBusy(true);
    try {
      const prog = kind === 'compiled';
      const r = await C.importProject(path, prog ? name.trim() || undefined : undefined, prog ? undefined : kind || undefined, prog);
      closeModal(); C.setWorld('arch');
      if (prog) { toast(r.title, r.created ? 'Taking the program apart. It takes from one to twenty minutes; the steps are shown in the chat.' : 'This program was already taken apart — opened it.', '#5ee7ff'); return; }
      toast('Import', r.created ? `“${r.title}” is linked read-only. Claude is reading the code and mapping its architecture and logic…` : `“${r.title}” was already imported — opened it.`, '#5ee7ff');
    } catch (e) { setBusy(false); toast('Import', e.message, '#ff7b72'); }
  };
  const auto = guess?.kind ? `Automatically: looks like ${guess.title.toLowerCase()} (${guess.reason})` : 'Automatically: Claude decides when it reads the code';
  return (
    <>
      <h3 style={{ marginTop: 0 }}>{program ? 'Take a program apart' : 'Import an existing project'}</h3>
      {!path && <>
        {program ? <p className="muted">Pick the folder of an installed program, without its source code: Windows (.exe, .dll), Java, Android, Electron, Unity. Immersa restores what it can and builds the inner architecture.
          The program is <b>only read</b>: it is not started and not changed. Use it for your own programs and for those you may study.</p> : <p className="muted">Pick the project folder. It is linked <b>read-only</b>: Immersa and Claude never change it —
          Claude reads the code and builds the architecture, logic and file map. You can allow edits later in the Code world.</p>}
        <form className="row" style={{ gap: 8, marginBottom: 8 }} onSubmit={e => { e.preventDefault(); const v = typed.trim().replace(/^"|"$/g, ''); if (v) pick(v); }}>
          <input value={typed} onChange={e => setTyped(e.target.value)} placeholder={program ? 'Paste a path: C:\\Program Files\\App or C:\\App\\app.exe' : 'Paste a path, or choose below'} aria-label="Path" style={{ flex: 1, minWidth: 0 }} />
          <button className="ghost-btn" disabled={!typed.trim()}>Open</button>
        </form>
        <FolderPicker onPick={pick} pickLabel="Choose this folder" />
        {!program && <form className="row" style={{ gap: 8, marginTop: 12 }} onSubmit={clone}>
          <input value={url} onChange={e => setUrl(e.target.value)} placeholder="Or a GitHub repository: https://github.com/owner/name" aria-label="GitHub repository" style={{ flex: 1, minWidth: 0 }} />
          <button className="ghost-btn" disabled={busy || !url.trim()}>{busy ? 'Downloading…' : 'Download from GitHub'}</button>
        </form>}
      </>}
      {path && <>
        <div className="crumb">{path}</div>
        {kind === 'compiled' && <>
          <label className="muted" htmlFor="prog-name" style={{ display: 'block', marginTop: 10 }}>Name of the project</label>
          <input id="prog-name" value={name} maxLength={60} onChange={e => setName(e.target.value)} style={{ width: '100%', boxSizing: 'border-box', marginTop: 4 }} />
          <p className="muted small">Found: {guess.compiled.reason}. The result goes into a new project folder, nothing is written next to the program.</p>
          <ReTools />
        </>}
        {!program && <p className="muted" style={{ margin: '10px 0 6px' }}>What is it? Immersa works on any code. The choice decides which tabs and panels the project gets.</p>}
        {!program && <div className="kind-pick" role="radiogroup" aria-label="What is it">
          <label className={'kp' + (kind === '' ? ' on' : '')}><input type="radio" name="kind" checked={kind === ''} onChange={() => setKind('')} />
            <span><b>Detect automatically</b><small>{guess ? auto : 'Looking at the folder…'}</small></span></label>
          {comp && <label className={'kp' + (kind === 'compiled' ? ' on' : '')}><input type="radio" name="kind" checked={kind === 'compiled'} onChange={() => setKind('compiled')} />
            <span><b>Compiled program</b><small>No source code: take the .exe apart and build its architecture</small></span></label>}
          {Object.entries(C.KINDS).map(([id, title]) => (
            <label key={id} className={'kp' + (kind === id ? ' on' : '')}><input type="radio" name="kind" checked={kind === id} onChange={() => setKind(id)} />
              <span><b>{title}</b><small>{KIND_NOTE[id]}</small></span></label>
          ))}
        </div>}
      </>}
      <div className="row" style={{ marginTop: 12, justifyContent: 'flex-end' }}>
        <button onClick={path && !busy ? () => setPath(null) : closeModal}>{path ? 'Back' : 'Cancel'}</button>
        {path && <button className="primary-btn" disabled={busy || !guess} onClick={go}>{busy ? 'Linking…' : kind === 'compiled' ? 'Take apart' : 'Import'}</button>}
      </div>
    </>
  );
}
const KIND_NOTE = {
  web: 'Routes, a front end, a place to run. Gets DevOps, servers and load tests',
  bot: 'Reacts to chat events: Telegram, Discord, Slack',
  script: 'Runs, does the job, exits; maybe on a schedule',
  cli: 'Commands with arguments and options',
  lib: 'Code that other programs import',
  worker: 'Takes jobs from a queue, a stream or files',
  ml: 'Data in, model or analysis out; notebooks',
  tests: 'Automated tests for another system: UI, API, e2e, load',
  app: 'Desktop or mobile app, a game',
  other: 'Anything else',
};

/** Options of a model list: automatic, the newest of a family, then every version. */
export function ModelOptions({ auto }) {
  const m = state.models; if (!m) return <option value="auto">Auto</option>;
  return (
    <>
      <option value="auto">{auto}</option>
      <optgroup label="Always the newest">{m.aliases.map(a => <option key={a.id} value={a.id}>{a.name.replace(', always the newest', '')} (now {a.now.replace(/^\S+ /, '')})</option>)}</optgroup>
      {['opus', 'sonnet', 'haiku', 'fable'].map(f => (
        <optgroup key={f} label={f[0].toUpperCase() + f.slice(1)}>
          {m.models.filter(x => x.family === f).map(x => <option key={x.id} value={x.id} disabled={x.old}>{x.name}{x.old ? ` — needs Claude Code ${x.needs}` : x.note ? ` — ${x.note}` : ''}</option>)}
        </optgroup>))}
    </>
  );
}

/** Settings → Models: one model for everything, or another one per role. */
function ModelsPanel() {
  useCoreEvents('models');
  const { toast } = useUi();
  useEffect(() => { C.loadModels(); }, []);
  const m = state.models; if (!m) return <Loader small text="Loading models" />;
  const set = (k, v) => C.setModels({ [k]: v }).catch(e => toast('Models', e.message, '#ff7b72'));
  const one = m.chosen.main !== 'auto', row = m.models.find(x => x.id === m.chosen.main) || m.models.find(x => x.family === m.chosen.main);
  return (
    <>
      <label className="set-row"><span><b>Model for all work</b><br /><small className="muted">{one ? `Chats, plans, code, deploy and tests use it.${row ? ` $${row.price[0]} in / $${row.price[3]} out per million tokens.` : ''}` : 'Auto: Immersa picks by the size of the task, as set below.'}</small></span>
        <select value={m.chosen.main} onChange={e => set('main', e.target.value)}><ModelOptions auto="Auto (recommended)" /></select></label>
      {Object.entries(m.roles).map(([id, name]) => {
        const note = { everyday: 'Chats, plans, analysis, tests, small and medium changes', hard: 'Big changes, and “Run with strongest model”', simple: 'Sizing a task and tidying up. A cheap model is enough' }[id];
        const now = m.chosen[id] !== 'auto' ? '' : one && id !== 'simple' ? C.modelName(m.chosen.main) : m.defaults[id];
        return <label key={id} className="set-row"><span><b>{name}</b><br /><small className="muted">{note}</small></span>
          <select value={m.chosen[id]} onChange={e => set(id, e.target.value)}><ModelOptions auto={`Auto (${now || m.defaults[id]})`} /></select></label>;
      })}
      {m.models.some(x => x.old) && <p className="muted small">Your Claude Code is {m.claude}. Run <code>claude update</code> in a terminal and restart Immersa to use the newest models.</p>}
      <p className="muted small">If your plan does not include a model, Immersa says so in the activity line and uses Claude Code’s default for that task.</p>
    </>
  );
}

export function AppSettings({ onRoot, tab: tab0 = 'general', focus = null, why = '' }) {
  useCoreEvents('settings');
  const { closeModal, setModal } = useUi();
  const [tab, setTab] = useState(tab0);
  const s = state.settings, i = state.info;
  return (
    <>
      <h3 style={{ marginTop: 0 }}>Settings</h3>
      <div className="set-tabs">
        {[['general', 'General'], ['models', 'Models'], ['keys', 'Keys'], ['backup', 'Backup']].map(([id, n]) => <button key={id} className={tab === id ? 'on' : ''} onClick={() => setTab(id)}>{n}{id === 'keys' && (state.keys || []).some(k => !k.set) ? <span className="tab-dot" /> : null}</button>)}
      </div>
      {tab === 'backup' ? <BackupPanel /> : tab === 'models' ? <ModelsPanel /> : tab === 'keys' ? <KeysPanel focus={focus} why={why} /> : <>
      <label className="switch-row">
        <span><b>Read Claude’s short replies aloud</b><br /><small className="muted">Short replies (up to ~2–3 sentences) and new plans are spoken. Set separately on PC and headset.</small></span>
        <Switch on={s.voice} set={v => C.setSetting('voice', v)} />
      </label>
      {i && <div className="set-row"><span><b>Headset</b><br /><small className="muted">{i.ips.map(ip => `https://${ip}:${i.httpsPort || 8443}`).join('  ·  ')}</small></span>{i.pin && <b className="pin">PIN {i.pin}</b>}</div>}
      {state.project && <div className="set-row"><span><b>Project memory</b><br /><small className="muted">Decisions Claude keeps in mind. It is written by itself; say “remember …” in the chat to add a line.</small></span><button onClick={() => setModal(<MemoryPanel />, 'wide')}>Open</button></div>}
      {onRoot && <div className="set-row"><span><b>Projects folder</b><br /><small className="muted">{i?.projectsRoot}</small></span><button onClick={onRoot}>Change</button></div>}
      {i?.fullAccess && <div className="set-row"><span><b><Ico n="alert" size={14} /> Full PC access</b><br /><small className="muted">Claude can work across the whole computer — but only changes things after you approve a plan.</small></span></div>}
      <div className="row" style={{ marginTop: 10 }}>
        <button onClick={() => C.speak('Hi! This is how my voice sounds.')} disabled={!s.voice}>▶ Test voice</button>
        <span style={{ flex: 1 }} />
        <button className="pri" onClick={closeModal}>Done</button>
      </div>
      </>}
    </>
  );
}

// Settings → Backup: Immersa's own settings in one JSON file - to move to another PC or to survive a Windows reinstall.
function BackupPanel() {
  const { toast } = useUi();
  const [secrets, setSecrets] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(null);
  const [file, setFile] = useState(null); // { name, doc, info }
  const [what, setWhat] = useState({ general: true, projects: true, servers: true, keys: true, ui: true });
  const [res, setRes] = useState(null);
  const fileRef = useRef(null);
  const fail = e => toast('Backup', e.message, '#ff7b72');

  const doExport = async () => {
    setBusy(true); setSaved(null);
    try {
      const r = await C.backupExport(secrets);
      setSaved(r.savedTo);
      if (!window.pywebview) { // in a normal browser also start a download
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([JSON.stringify(r.doc, null, 2)], { type: 'application/json' }));
        a.download = r.savedTo.split(/[\\/]/).pop(); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      }
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const pickFile = async ev => {
    const f = ev.target.files?.[0]; ev.target.value = ''; setRes(null);
    if (!f) return;
    try {
      const doc = JSON.parse(await f.text());
      const info = await C.backupInspect(doc);
      setFile({ name: f.name, doc, info });
    } catch (e) { setFile(null); fail(e instanceof SyntaxError ? new Error('This file is not valid JSON') : e); }
  };
  const doImport = async () => {
    setBusy(true);
    try { setRes(await C.backupImport(file.doc, what)); } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const tick = (k, label, n) => <label className="switch-row" style={{ padding: '4px 0' }}><span>{label}{n != null ? <small className="muted"> · {n}</small> : null}</span><input type="checkbox" checked={!!what[k]} onChange={e => setWhat(w => ({ ...w, [k]: e.target.checked }))} /></label>;

  return (
    <>
      <p className="muted small" style={{ marginTop: 0 }}>Save Immersa's settings to one JSON file and restore them on a new PC or after reinstalling Windows.
        The file holds the projects folder, the list of projects, your servers (address and login) and interface preferences. Project files stay in their own folders.</p>

      <h4 style={{ margin: '12px 0 4px' }}>Export</h4>
      <label className="switch-row">
        <span><b>Include keys</b><br /><small className="muted">API keys from Settings → Keys and the SSH keys that open your servers. Without them, servers must be re-added. Passwords are never saved anywhere.</small></span>
        <input type="checkbox" checked={secrets} onChange={e => setSecrets(e.target.checked)} />
      </label>
      {secrets && <p className="small" style={{ color: '#d29922', margin: '4px 0' }}>With keys the file gives access to your servers. Keep it private: do not put it in Git, e-mail or a chat.</p>}
      <div className="row"><button className="primary-btn" disabled={busy} onClick={doExport}>Export settings</button>
        {saved && <span className="muted small">Saved: <code>{saved}</code></span>}</div>

      <h4 style={{ margin: '16px 0 4px' }}>Import</h4>
      <div className="file-pick">
        <input ref={fileRef} type="file" accept=".json,application/json" onChange={pickFile} disabled={busy} />
        <button className="primary-btn" disabled={busy} onClick={() => fileRef.current?.click()}>Choose settings file…</button>
        <span className="file-name">{file ? file.name : 'No file chosen (a .json file made by Export)'}</span>
      </div>
      {file && (
        <div style={{ marginTop: 8 }}>
          <div className="muted small">{file.name} · made {file.info.exportedAt || '?'} · Immersa {file.info.appVersion || '?'}{file.info.includesSecrets ? ' · contains keys' : ''}</div>
          {tick('general', 'Projects folder')}
          {tick('projects', 'Projects (re-add the ones whose folders exist)', file.info.projects)}
          {tick('servers', 'Servers', file.info.servers)}
          {file.info.includesSecrets && tick('keys', 'API keys', file.info.keys)}
          {tick('ui', 'Interface preferences', file.info.ui)}
          <p className="muted small">Existing servers are never overwritten. Nothing is deleted.</p>
          <div className="row"><button className="primary-btn" disabled={busy} onClick={doImport}>Import selected</button></div>
        </div>
      )}
      {res && (
        <div className="set-row" style={{ display: 'block' }}>
          <b>Done</b>
          <div className="small">Servers added: {res.servers}{res.serversSkipped ? ` (${res.serversSkipped} already here)` : ''} · SSH keys: {res.sshKeys} · API keys: {res.keys} · projects: {res.projects}{res.projectsRoot ? ' · projects folder set' : ''}</div>
          {res.projectsRootSkipped && <div className="small muted">Projects folder {res.projectsRootSkipped} does not exist on this PC — pick one in Settings → General.</div>}
          {(res.projectsMissing || []).map((m, i) => <div key={i} className="small muted">• {m}</div>)}
          {res.servers > 0 && <div className="small muted">Servers show as “new”: open Servers and press Check once to verify the connection.</div>}
        </div>
      )}
    </>
  );
}

// Settings → Keys: every key Immersa can use, in one place. Saved into .env on this PC, works without a restart.
function KeysPanel({ focus, why }) {
  useCoreEvents('keys');
  const { closeModal, toast } = useUi();
  useEffect(() => { C.loadKeys(); }, []);
  const keys = state.keys;
  if (!keys) return <Loader />;
  return (
    <>
      <p className="muted small" style={{ marginTop: 0 }}>Keys are stored only on this PC (in <code>.env</code>), never in Git or the chat. Claude itself needs no key — it runs on your Claude subscription.</p>
      {keys.map(k => <KeyRow key={k.name} k={k} focus={focus === k.name} why={focus === k.name ? why : ''} toast={toast} />)}
      <div className="row" style={{ marginTop: 10 }}><span style={{ flex: 1 }} /><button className="pri" onClick={closeModal}>Done</button></div>
    </>
  );
}

function KeyRow({ k, focus, why, toast }) {
  const [v, setV] = useState(''), [busy, setBusy] = useState(false), [res, setRes] = useState(null);
  const ref = useRef(null);
  useEffect(() => { if (focus) setTimeout(() => ref.current?.focus(), 80); }, [focus]);
  const save = async () => {
    setBusy(true); setRes(null);
    try { await C.saveKey(k.name, v.trim()); setV(''); const r = v.trim() ? await C.checkKey(k.name) : { ok: true, text: 'Removed' }; setRes(r); if (r.ok) toast('Keys', `${k.title}: ${r.text}`, '#3fb950'); }
    catch (e) { setRes({ ok: false, text: e.message }); } finally { setBusy(false); }
  };
  return (
    <div className={'key-card' + (focus ? ' focus' : '')}>
      {why && <div className="key-why">{why}</div>}
      <div className="row" style={{ gap: 8 }}>
        <b>{k.title}</b>
        <span className={'chip ' + (k.set ? 'ok' : 'warn')}>{k.set ? `saved ${k.hint}` : 'not set'}</span>
        {k.free && <span className="chip">free</span>}
        <span style={{ flex: 1 }} />
        <a href={k.url} target="_blank" rel="noreferrer" className="small">Get a key ↗</a>
      </div>
      <div className="muted small" style={{ margin: '4px 0 8px' }}>{k.use}</div>
      <div className="row" style={{ gap: 8 }}>
        <input ref={ref} type="password" autoComplete="off" spellCheck={false} placeholder={k.set ? 'Paste a new key to replace' : 'Paste the key here'} value={v}
          onChange={e => setV(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && v.trim()) save(); }} style={{ flex: 1 }} />
        <button className="pri" disabled={busy || !v.trim()} onClick={save}>{busy ? <><i className="lt-spin" />{' Saving…'}</> : 'Save'}</button>
        {k.set && !v && <button disabled={busy} onClick={async () => { setBusy(true); setRes(await C.checkKey(k.name).catch(e => ({ ok: false, text: e.message }))); setBusy(false); }}>Check</button>}
        {k.set && !v && <button className="ghost-btn" disabled={busy} onClick={() => { if (confirm(`Remove the ${k.title} key from this PC?`)) { setV(''); C.saveKey(k.name, '').then(() => setRes({ ok: true, text: 'Removed' })); } }}>Remove</button>}
      </div>
      {res && <div className="small" style={{ marginTop: 6, color: res.ok ? '#3fb950' : '#ff7b72' }}>{res.ok ? '✓ ' : '✕ '}{res.text}</div>}
    </div>
  );
}

function Switch({ on, set }) {
  return <button className={'switch' + (on ? ' on' : '')} onClick={() => set(!on)}><i /></button>;
}

// ===================== ЛОГИКА КОДА =====================
/** Плашка «в фокусе компонент X» — выбран в архитектуре. */
function FocusPill() {
  useCoreEvents('focusCard');
  const id = state.focusCard; if (!id || !C.cardById(id)) return null;
  const c = C.cardById(id);
  return <button className="pill on focus-pill" onClick={() => C.setFocusCard(null)}><i style={{ background: C.COLORS[c.category] }} />{C.choiceFor(c).name} — show all ✕</button>;
}

export function LogicView() {
  useCoreEvents('project', 'busy', 'focusCard');
  const { toast } = useUi();
  const [open, setOpen] = useState(() => new Set());
  const [flash, setFlash] = useState(null);
  const [focus, setFocus] = useState(null);
  const mods = C.logic(), b = C.board();
  const fc = state.focusCard;
  const rel = useMemo(() => focus ? C.logicRelated(focus) : fc ? new Set(mods.filter(m => m.card === fc).map(m => m.id)) : null, [focus, mods, fc]);
  useEffect(() => { if (fc && !focus) setTimeout(() => document.querySelector('.lcol:not(.dim)')?.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' }), 400); }, [fc]); // eslint-disable-line
  const byCard = useMemo(() => {
    const m = new Map(b.cards.map(c => [c.id, []]));
    for (const x of mods) (m.get(x.card) || m.set(x.card, []).get(x.card)).push(x);
    return [...m.entries()].filter(([, l]) => l.length);
  }, [mods, b.cards]);
  const toggle = id => { setFocus(f => f === id ? null : id); setOpen(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; }); };
  const jump = call => {
    const id = String(call).split('.')[0];
    setOpen(s => new Set(s).add(id)); setFlash(id); setFocus(id);
    setTimeout(() => document.getElementById('mod-' + id)?.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' }), 30);
    setTimeout(() => setFlash(null), 1600);
  };
  const toFile = f => { C.setWorld('code'); setTimeout(() => C.emit('openFile', f), 50); };
  return (
    <div className="wview">
      <div className="wv-head">
        <h2><span className="wstep">2</span>Logic</h2>
        {focus ? <button className="pill on" onClick={() => setFocus(null)}>Show all ✕</button> : <FocusPill />}
        <span className="muted">{mods.length ? `${mods.length} modules · ${mods.reduce((a, m) => a + m.functions.length, 0)} functions` : 'every architecture component broken into modules, functions and step-by-step logic'}</span>
        <span style={{ flex: 1 }} />
        <button className="ghost-btn" disabled={!!state.busy || !b.cards.length} onClick={() => C.runTask('logic').catch(fail(toast))}>{mods.length ? 'Rebuild logic' : 'Map the logic'}</button>
      </div>
      {!mods.length ? <Empty icon="" text={b.cards.length ? 'No logic yet. Press “Map the logic” — Claude will break every component into modules and functions.' : 'Create an architecture first — describe your idea in the chat.'} /> : (
        <div className={'logic-cols stagger' + (rel ? ' focusing' : '')} onClick={e => { if (e.target === e.currentTarget) setFocus(null); }}>
          {byCard.map(([cid, list], i) => {
            const card = C.cardById(cid), col = C.COLORS[card?.category] || C.COLORS.other;
            return (
              <div key={cid} className={'lcol' + (rel && !list.some(m => rel.has(m.id)) ? ' dim' : '')} style={{ '--i': i, '--c': col }}>
                <div className="lcol-h"><i style={{ background: col }} />{card ? C.choiceFor(card).name : cid}<small>{card?.category}</small></div>
                {list.map(m => (
                  <div key={m.id} id={'mod-' + m.id} className={'mod' + (open.has(m.id) ? ' open' : '') + (flash === m.id ? ' flash' : '') + (rel ? (m.id === focus ? ' focus' : rel.has(m.id) ? ' rel' : ' dim') : '')}>
                    <div className="mod-h" onClick={() => toggle(m.id)}>
                      <span className="kind">{m.kind}</span><b>{m.name}</b><span className="muted">{m.functions.length} fn</span>
                    </div>
                    {m.purpose && <div className="mod-p">{m.purpose}</div>}
                    {open.has(m.id) && <>
                      {!!m.files?.length && <div className="files">{m.files.map(f => <span key={f} className="fchip" onClick={() => toFile(f)}>{f}</span>)}</div>}
                      {m.functions.map(f => (
                        <div key={f.name} className="fn">
                          <div className="fn-sig">{f.signature || f.name}</div>
                          {f.purpose && <div className="muted">{f.purpose}</div>}
                          {!!f.steps?.length && <ol>{f.steps.map((s, k) => <li key={k}>{s}</li>)}</ol>}
                          {!!f.calls?.length && <div className="calls">→ {f.calls.map(c => <span key={c} className="cchip" onClick={() => jump(c)}>{c}</span>)}</div>}
                          {!!f.errors?.length && <div className="errs"><Ico n="alert" size={13} /> {f.errors.join(' · ')}</div>}
                        </div>
                      ))}
                    </>}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ===================== DEVOPS: only "set up a server" + free side services =====================
// Four tabs: what needs your decision. The rest happens by itself: leftovers go to the trash after every task, the memory is written during the work (Settings → General shows it).
const DEVOPS_TABS = [
  { id: 'deploy', name: 'Deploy' },
  { id: 'secrets', name: 'Secrets' },
  { id: 'monitor', name: 'Containers' },
  { id: 'tests', name: 'Tests' },
];
const MOVED = { domain: 'deploy', volumes: 'monitor', load: 'tests', memory: 'deploy', tidy: 'deploy' }; // tabs of 1.1 and before
const TAB_KEY = 'vrsb-devops-tab';
function loadTab() {
  try { const v = localStorage.getItem(TAB_KEY), t = MOVED[v] || v; if (DEVOPS_TABS.some(x => x.id === t)) return t; } catch { /* none saved */ }
  return 'deploy';
}

export function ServersView() {
  return (
    <div className="wview dv">
      <div className="wv-head">
        <h2><span className="wstep">S</span>Servers</h2>
        <span className="muted">Every connected server, its state and what runs on it</span>
        <span style={{ flex: 1 }} />
        <button className="primary-btn" onClick={() => C.setWorld('optimize')}><Ico n="bolt" size={14} /> Optimize a server</button>
      </div>
      <div className="dv-body"><HostsPanel /></div>
    </div>
  );
}

/** A section that is needed now and then: one line until it is opened (its data is read only then). */
function More({ id, title, hint, children }) {
  const key = 'vrsb-more-' + id;
  const [open, setOpen] = useState(() => { try { return localStorage.getItem(key) === '1' || localStorage.getItem(TAB_KEY) === id; } catch { return false; } });
  const flip = () => setOpen(o => { try { localStorage.setItem(key, o ? '0' : '1'); } catch { /* private mode */ } return !o; });
  return (
    <section className="sv-card" style={{ padding: 12, marginTop: 14 }}>
      <button className="ghost" style={{ display: 'flex', width: '100%', gap: 8, alignItems: 'baseline', textAlign: 'left' }} aria-expanded={open} onClick={flip}><span>{open ? '▾' : '▸'}</span><b>{title}</b><span className="muted small">{hint}</span></button>
      {open && <div style={{ marginTop: 10 }}>{children}</div>}
    </section>
  );
}

export function DevopsView() {
  const [tab, setTab] = useState(() => (C.state.devTab = loadTab())); // set while rendering: the chat next to it is drawn in the same pass and must already know the tab
  const go = id => { setTab(id); C.setDevTab(id); try { localStorage.setItem(TAB_KEY, id); } catch { /* private mode */ } };
  useEffect(() => C.on('devopsTab', id => { if (DEVOPS_TABS.some(t => t.id === id)) go(id); }), []); // eslint-disable-line react-hooks/exhaustive-deps  (a button elsewhere opens a tab)
  useEffect(() => { C.setDevTab(tab); return () => C.setDevTab(''); }, []); // eslint-disable-line react-hooks/exhaustive-deps  (the chat follows the tab)
  const onKey = e => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    const i = DEVOPS_TABS.findIndex(x => x.id === tab), n = DEVOPS_TABS[(i + (e.key === 'ArrowRight' ? 1 : DEVOPS_TABS.length - 1)) % DEVOPS_TABS.length];
    go(n.id); e.currentTarget.querySelector(`[data-tab="${n.id}"]`)?.focus();
  };
  return (
    <div className="wview dv">
      <div className="wv-head">
        <h2><span className="wstep">4</span>DevOps</h2>
        <div className="dv-tabs" role="tablist" aria-label="DevOps sections" onKeyDown={onKey}>
          {DEVOPS_TABS.map(t => (
            <button key={t.id} role="tab" data-tab={t.id} aria-selected={tab === t.id} tabIndex={tab === t.id ? 0 : -1} className={tab === t.id ? 'on' : ''} onClick={() => go(t.id)}>{t.name}</button>
          ))}
        </div>
        <span style={{ flex: 1 }} />
        <button className="ghost-btn" onClick={() => C.setWorld('servers')} title="Connected servers: add, check, set up">Servers →</button>
      </div>
      <div className="dv-body" key={tab} role="tabpanel">
        {tab === 'deploy' && <><PreDeployCard goTests={() => go('tests')} /><LocalCard goTests={() => go('tests')} /><DeployPanel /><More id="domain" title="Domain" hint="your own address and HTTPS"><DomainPanel /></More></>}
        {tab === 'secrets' && <SecretsPanel goDeploy={() => go('deploy')} />}
        {tab === 'monitor' && <><ServerStats /><ArchPanel /><More id="volumes" title="Data" hint="the database and files of the app; which data the app runs on"><VolumesPanel /></More></>}
        {tab === 'tests' && <><TestsPanel /><More id="load" title="Load test" hint="many requests at once: speed, errors, server load"><LoadPanel /></More></>}
      </div>
    </div>
  );
}

// ===================== КОД: иерархия файлов и связи =====================
function buildTree(files) {
  const root = { name: '', path: '', dirs: new Map(), files: [] };
  files.forEach((f, i) => {
    const parts = f.p.split('/'); let n = root;
    for (let k = 0; k < parts.length - 1; k++) {
      const name = parts[k];
      if (!n.dirs.has(name)) n.dirs.set(name, { name, path: parts.slice(0, k + 1).join('/'), dirs: new Map(), files: [] });
      n = n.dirs.get(name);
    }
    n.files.push(i);
  });
  return root;
}

const TreeDir = memo(function TreeDir({ node, d, cm, sel, onSel, filter, openDirs, toggleDir }) {
  const isOpen = filter || d === 0 || !openDirs.has(node.path); // всё дерево раскрыто; openDirs — свёрнутые папки
  const dirs = [...node.dirs.values()];
  const files = filter ? node.files.filter(i => cm.files[i].p.toLowerCase().includes(filter)) : node.files;
  if (filter && !files.length && !dirs.some(x => hasMatch(x, cm, filter))) return null;
  return (
    <div className="tdir">
      {d > 0 && <div className="trow dir" style={{ paddingLeft: d * 12 }} onClick={() => toggleDir(node.path)}>{isOpen ? '▾' : '▸'} {node.name}</div>}
      {isOpen && <>
        {dirs.map(x => <TreeDir key={x.path} node={x} d={d + 1} cm={cm} sel={sel} onSel={onSel} filter={filter} openDirs={openDirs} toggleDir={toggleDir} />)}
        {files.map(i => {
          const f = cm.files[i];
          const links = cm.out[i].length + cm.inn[i].length + cm.httpOut[i].length + cm.httpIn[i].length;
          return (
            <div key={i} className={'trow file' + (sel === i ? ' sel' : '')} style={{ paddingLeft: d * 12 + 16 }} onClick={() => onSel(i)}>
              <i style={{ background: C.LANG_COLORS[f.l] || C.LANG_COLORS.other }} />{f.p.split('/').pop()}
              {links ? <small>{links}</small> : null}
            </div>
          );
        })}
      </>}
    </div>
  );
});
function hasMatch(n, cm, f) { return n.files.some(i => cm.files[i].p.toLowerCase().includes(f)) || [...n.dirs.values()].some(x => hasMatch(x, cm, f)); }

export function CodeView() {
  useCoreEvents('project', 'codemap', 'codemapLoading', 'busy');
  const { toast } = useUi();
  const cm = state.codemap?.pid === state.project?.id ? state.codemap : null;
  const [sel, setSel] = useState(null);
  const [filter, setFilter] = useState('');
  const [openDirs, setOpenDirs] = useState(() => new Set());
  const [file, setFile] = useState(null);
  const tree = useMemo(() => cm ? buildTree(cm.files) : null, [cm]);
  useEffect(() => { if (!cm) C.loadCodemap(); }, [cm]);
  useEffect(() => C.on('openFile', p => { const d = state.codemap; const i = d?.byPath.get(p); if (i != null) select(i); else toast('File', `${p} is not in the project yet`, '#8b949e'); }), []); // eslint-disable-line
  const select = i => {
    setSel(i); setFile(null);
    if (i == null) return;
    const d = state.codemap; if (!d) return;
    const parts = d.files[i].p.split('/'); setOpenDirs(s => { const n = new Set(s); for (let k = 1; k < parts.length; k++) n.delete(parts.slice(0, k).join('/')); return n; });
    C.loadFile(d.files[i].p).then(setFile).catch(e => setFile({ error: e.message }));
  };
  const toggleDir = p => setOpenDirs(s => { const n = new Set(s); n.has(p) ? n.delete(p) : n.add(p); return n; });
  const ro = !!state.project?.meta?.readonly;
  const langs = useMemo(() => {
    if (!cm) return [];
    const m = new Map(); for (const f of cm.files) m.set(f.l, (m.get(f.l) || 0) + (f.n || 1));
    const tot = [...m.values()].reduce((a, b) => a + b, 0) || 1;
    return [...m.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).map(([l, n]) => [l, n / tot]);
  }, [cm]);
  const [tab, setTab] = useState('files');
  const busy = !!state.busy;
  const write = async () => { try { await C.buildPrompt(); await C.implement(); C.setChatOpen(true); toast('Code', 'Claude is preparing an implementation plan — approve it.', '#5ee7ff'); } catch (e) { fail(toast)(e); } };
  const modsFor = i => cm ? C.logic().filter(m => (m.files || []).some(f => f === cm.files[i].p || cm.files[i].p.endsWith('/' + f) || f.endsWith('/' + cm.files[i].p))) : [];
  return (
    <div className="wview code">
      <div className="wv-head">
        <h2><span className="wstep">3</span>Code</h2>
        <span className="muted">{cm ? `${cm.files.length}${cm.truncated ? '+' : ''} files · ${cm.edges.length} imports · ${cm.routes.length} routes · ${cm.http.length} API calls` : 'scanning…'}</span>
        <span style={{ flex: 1 }} />
        <div className="seg mini"><button className={tab === 'files' ? 'on' : ''} onClick={() => setTab('files')}>Files</button><button className={tab === 'versions' ? 'on' : ''} onClick={() => setTab('versions')}>Versions</button></div>
        {!C.isCompiled() && <label className="switch-row inline" title="Allow Claude to change the project files">
          <span>{ro ? 'Read-only' : 'Editing allowed'}</span>
          <Switch on={!ro} set={v => C.setReadonly(!v).catch(fail(toast))} />
        </label>}
        {C.isCompiled() && <PortButton busy={busy} />}
        {C.isCompiled() ? <button className="ghost-btn" disabled={busy} title="Read the program again and rebuild the architecture" onClick={() => C.runTask('compiled').catch(e => toast('Error', e.message, '#ff7b72'))}>Take apart again</button>
          : <button className="primary-btn" disabled={busy || ro || !C.board().cards.length} onClick={write}>Write the code</button>}
      </div>
      {tab === 'files' && C.isCompiled() && <ProgramChanges busy={busy} />}
      {tab === 'files' && C.isCompiled() && <Ports busy={busy} />}
      {tab === 'versions' && <div className="versions-wrap"><Bare><HistoryPanel /></Bare></div>}
      {tab === 'files' && langs.length > 0 && <div className="langbar">{langs.map(([l, k]) => <i key={l} style={{ flex: k, background: C.LANG_COLORS[l] || C.LANG_COLORS.other }} title={`${l} ${Math.round(k * 100)}%`}><span>{k > 0.06 ? l : ''}</span></i>)}</div>}
      {tab !== 'files' ? null : !cm ? <Empty icon="" text="Scanning project files (read-only)…" /> : !cm.files.length ? <Empty icon="" text="No files yet. After “Write the code” you’ll see the full tree and every connection here." /> : (
        <div className={'code-grid' + (sel != null ? ' with-file' : '')}>
          <div className="ctree">
            <input placeholder="Find a file…" value={filter} onChange={e => setFilter(e.target.value.toLowerCase())} />
            <div className="ctree-body"><TreeDir node={tree} d={0} cm={cm} sel={sel} onSel={select} filter={filter} openDirs={openDirs} toggleDir={toggleDir} /></div>
          </div>
          <div className="cmain">
            <TreeMap cm={cm} sel={sel} onSel={select} />
          </div>
          {sel != null && (
            <div className="fpane side">
              <FileLinks cm={cm} i={sel} onSel={select} mods={modsFor(sel)} />
              <FileViewer file={file} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const priceRange = ([a, b]) => { const f = x => x < 10 ? x.toFixed(1) : Math.round(x); return `$${f(a)}–${f(b)}`; };

function PortButton({ busy }) {
  const { setModal } = useUi();
  return <button className="ghost-btn" disabled={busy} title="Full reverse engineering, then the same program in C++, Python or Rust" onClick={() => setModal(<PortModal />, 'wide')}>Port to another language</button>;
}

/** First the free analysis for all three languages, then the choice. */
function PortModal() {
  const { closeModal, toast } = useUi();
  const [d, setD] = useState(null), [err, setErr] = useState(''), [lang, setLang] = useState(''), [few, setFew] = useState(true), [wait, setWait] = useState(false);
  useEffect(() => { C.loadPort().then(x => { setD(x); setLang(x.analysis.best); }).catch(e => setErr(e.message)); }, []);
  if (err) return <><h3 style={{ marginTop: 0 }}>Port to another language</h3><p>{err}</p><div className="row" style={{ justifyContent: 'flex-end' }}><button onClick={closeModal}>Close</button></div></>;
  if (!d) return <><h3 style={{ marginTop: 0 }}>Port to another language</h3><Loader text="Checking whether the program can be written in C++, Python and Rust" /></>;
  const a = d.analysis, L = a.langs.find(x => x.id === lang), old = d.ports[lang], many = a.steps > 3;
  const go = () => { setWait(true); C.runPort(lang, few && many ? 3 : 0).then(() => { closeModal(); C.setChatOpen(true); }).catch(e => { setWait(false); toast('Port', e.message, '#ff7b72'); }); };
  return (
    <div className="port-modal">
      <h3 style={{ marginTop: 0 }}>{a.name} in another language</h3>
      <p>{a.stop || a.about}</p>
      {!a.stop && <div className="port-langs" role="radiogroup" aria-label="Language">{a.langs.map(x => (
        <label key={x.id} className={`pl ${x.verdict}${lang === x.id ? ' on' : ''}`}>
          <span className="pl-top"><input type="radio" name="port-lang" checked={lang === x.id} disabled={x.verdict === 'no'} onChange={() => setLang(x.id)} /><b>{x.title}</b>{a.best === x.id && <span className="muted small">best fit</span>}</span>
          <span className={'pl-verdict ' + x.verdict}>{x.label}</span>
          <span className="small">{x.why}</span>
          {x.against.length > 0 && <span className="small">Why not fully: {x.against.join(' ')}</span>}
          {d.ports[x.id] && <span className="small muted">Begun: {d.ports[x.id].done} of {d.ports[x.id].steps.length} steps</span>}
        </label>))}</div>}
      {L?.how.length > 0 && <div className="pc-list"><b>What replaces what in {L.title}</b>{L.how.map(x => <div key={x}>{x}</div>)}</div>}
      {!a.stop && a.notes.length > 0 && <div className="pc-list"><b>What to know before</b>{a.notes.map(x => <div key={x}>{x}</div>)}</div>}
      {!a.stop && <p>
        {a.needs_full ? 'About ' : ''}{a.size.sources.toLocaleString('en')} {a.size.unit}, {a.needs_full ? 'about ' : ''}{a.steps} step{a.steps !== 1 ? 's' : ''}, roughly {priceRange(a.cost)} for everything at API prices; a subscription uses its limit instead. This is an estimate, not a measurement.
        {a.needs_full && ' Before the first step every function is decompiled. That costs no tokens, but a big program takes up to two hours.'}</p>}
      {!a.stop && many && <label className="port-few"><input type="checkbox" checked={few} onChange={e => setFew(e.target.checked)} /> Do only 3 steps now, so I can look at the result first</label>}
      {!a.stop && <p className="muted small">The result is a new program in port/{lang}/ that does the same work. The original stays as it is. Use this for your own programs and for those whose licence allows it.</p>}
      <div className="row" style={{ marginTop: 12, justifyContent: 'flex-end' }}>
        <button onClick={closeModal}>{a.stop ? 'Close' : 'Cancel'}</button>
        {!a.stop && <button className="primary-btn" disabled={wait || !L || L.verdict === 'no'} onClick={go}>{wait ? 'Starting…' : old ? `Go on with ${L?.title}` : `Port to ${L?.title || '…'}`}</button>}
      </div>
    </div>
  );
}

/** The ports that were begun: how far, does it compile, what is missing. */
function Ports({ busy }) {
  useCoreEvents('program');
  const { toast } = useUi();
  const [d, setD] = useState(null), [open, setOpen] = useState(''), [said, setSaid] = useState(null), [wait, setWait] = useState('');
  const pid = state.project?.id, stamp = state.program;
  useEffect(() => { let on = true; C.loadPort().then(x => on && setD({ pid, ...x })).catch(() => on && setD(null)); return () => { on = false; }; }, [pid, busy, stamp]);
  if (!d || d.pid !== pid) return null;
  const act = (what, lang) => async () => {
    setWait(what + lang); setSaid(null);
    try { const r = await C.programAction(what, { lang }); if (what === 'port-start') setSaid({ lang, ...r }); }
    catch (e) { if (what === 'port-start') setSaid({ lang, ok: false, text: e.message }); else toast('Port', e.message, '#ff7b72'); }
    setWait('');
  };
  return Object.entries(d.ports).map(([k, x]) => {
    const c = x.coverage, r = x.check, all = x.done === x.steps.length, pct = c.total ? Math.round(100 * c.done / c.total) : 0;
    return (
      <div key={k} className={'prog-changes' + (r && !r.ok ? ' bad' : x.finished ? ' good' : '')}>
        <div className="pc-row">
          <span><b>{x.title}:</b> {x.finished ? 'all steps are done' : `${x.done} of ${x.steps.length} steps`}. Claude marked {c.done} of {c.total} pieces ({pct}%) as carried over{c.skipped ? `, ${c.skipped} left out with a reason` : ''}{c.missing && all ? `, ${c.missing} missing` : ''}. {r ? r.ok ? `${k === 'python' ? 'It loads' : 'It compiles'}${r.tests.run ? `, ${r.tests.run - r.tests.failed} of ${r.tests.run} tests passed` : ''}.${r.warnings.length ? ' See the notes in Details.' : ' Compare it with the original yourself.'}` : 'It has errors.' : ''}</span>
          <span style={{ flex: 1 }} />
          <button className="ghost-btn" onClick={() => setOpen(open === k ? '' : k)}>{open === k ? 'Hide' : 'Details'}</button>
          <button className="ghost-btn" disabled={!!wait} onClick={act('port-open', k)}>Open folder</button>
          {x.runs && <button className="ghost-btn" disabled={!!wait} onClick={act('port-start', k)}>{wait === 'port-start' + k ? 'Starting…' : 'Start'}</button>}
          {!x.finished && <button className="primary-btn" disabled={busy} onClick={() => C.runPort(k, 3).then(() => C.setChatOpen(true)).catch(e => toast('Port', e.message, '#ff7b72'))}>Go on</button>}
        </div>
        {said?.lang === k && <pre className={'pc-said' + (said.ok ? '' : ' bad')}>{said.text}</pre>}
        {open === k && <div className="pc-more">
          {r?.errors.length > 0 && <div className="pc-list bad"><b>Errors</b>{r.errors.slice(0, 12).map((e, i) => <div key={i}>{e}</div>)}</div>}
          {r?.warnings.length > 0 && <div className="pc-list warn"><b>Notes</b>{r.warnings.map((e, i) => <div key={i}>{e}</div>)}</div>}
          <div className="pc-list"><b>Steps</b>{x.steps.map((s, i) => <div key={i}>{s.status === 'done' ? '✓' : s.status === 'errors' ? '✕' : '·'} {s.name} <span className="muted">({s.count})</span></div>)}</div>
          {c.reasons.length > 0 && <div className="pc-list"><b>Left out, and why</b>{c.reasons.map((e, i) => <div key={i}>{e}</div>)}</div>}
        </div>}
      </div>);
  });
}

/** A compiled program: what is changed, building the changed copy and starting it. The original program is never touched. */
function ProgramChanges({ busy }) {
  useCoreEvents('program');
  const { toast } = useUi();
  const [wait, setWait] = useState(''), [open, setOpen] = useState(false), [said, setSaid] = useState(null);
  const pid = state.project?.id;
  useEffect(() => { if (!busy) C.loadProgram().catch(() => {}); }, [pid, busy]);
  const s = state.program?.pid === pid ? state.program : null;
  if (!s) return null;
  const n = s.files.length, r = s.last, fine = s.fresh;
  const act = (what, body) => async () => {
    setWait(what); setSaid(null);
    try { const x = await C.programAction(what, body); if (what === 'start') setSaid(x); if (what === 'undo') { await C.loadProgram(); C.loadCodemap(true); } }
    catch (e) { if (what === 'start') setSaid({ ok: false, text: e.message }); else toast('Program', e.message, '#ff7b72'); }
    setWait('');
  };
  const build = () => C.runTask('rebuild').then(() => C.setChatOpen(true)).catch(e => toast('Build', e.message, '#ff7b72'));
  const L = (title, items, cls) => items?.length ? <div className={'pc-list ' + (cls || '')}><b>{title}</b>{items.slice(0, 12).map((x, i) => <div key={i}>{x}</div>)}{items.length > 12 && <div className="muted">and {items.length - 12} more</div>}</div> : null;
  return (
    <div className={'prog-changes' + (!n ? '' : r && !r.ok && !fine ? ' bad' : fine ? ' good' : '')}>
      <div className="pc-row">
        <span>{!n ? <>Nothing is changed. <span className="muted">Write in the chat what should be different: Claude changes a copy, the original stays as it is.</span></>
          : <><b>{n} file{n !== 1 ? 's' : ''} changed.</b> {fine ? 'The changed program is built and checked.' : r && !r.ok ? 'The last build found errors.' : 'Not built yet.'}</>}</span>
        <span style={{ flex: 1 }} />
        {n > 0 && <button className="ghost-btn" onClick={() => setOpen(o => !o)}>{open ? 'Hide' : 'Details'}</button>}
        {n > 0 && <button className={fine ? 'ghost-btn' : 'primary-btn'} disabled={busy || !!wait} onClick={build}>{fine ? 'Build again' : 'Build'}</button>}
        {s.built && <button className="ghost-btn" disabled={busy || !!wait} onClick={act('open')}>Open folder</button>}
        {s.built && <button className={fine ? 'primary-btn' : 'ghost-btn'} disabled={busy || !!wait} title={fine ? 'Start the changed copy' : 'Starts the last copy that was built'} onClick={act('start')}>{wait === 'start' ? 'Starting…' : 'Start'}</button>}
      </div>
      {said && <pre className={'pc-said' + (said.ok ? '' : ' bad')}>{said.text}</pre>}
      {open && n > 0 && <div className="pc-more">
        <div className="pc-list"><b>Files</b>{s.files.map(f => <div key={f} className="pc-file"><span className="link" onClick={() => C.emit('openFile', 'changes/' + f)}>{f}</span><button className="ghost" disabled={busy || !!wait} title="Take this change back" onClick={act('undo', { path: f })}>✕</button></div>)}</div>
        {r && <>{L('Errors', r.errors, 'bad')}{L('Changed', r.changed)}{L('New', r.added)}{L('Check these: the restored code differs from the original', r.doubts, 'warn')}{L('Notes', r.warnings)}
          {r.ok && r.same > 0 && <p className="muted small">Compared with the original: {r.same.toLocaleString('en')} other parts are the same.</p>}</>}
      </div>}
    </div>
  );
}

function FileLinks({ cm, i, onSel, mods }) {
  const f = cm.files[i];
  const routes = cm.routes.map((r, k) => [r, k]).filter(([r]) => r.f === i);
  const calls = cm.calls.filter(c => c.f === i);
  const L = (title, items, render) => items.length ? <div className="lk"><h4>{title} <small>{items.length}</small></h4>{items.map(render)}</div> : null;
  const F = j => <div key={j} className="lrow" onClick={() => onSel(j)}><i style={{ background: C.LANG_COLORS[cm.files[j].l] }} />{cm.files[j].p}</div>;
  return (
    <div className="flinks">
      <div className="fl-head"><i style={{ background: C.LANG_COLORS[f.l] }} /><b>{f.p}</b><span className="muted">{f.n ? `${f.n} lines · ` : ''}{(f.s / 1024).toFixed(1)} KB</span><button className="ghost" onClick={() => onSel(null)}>✕</button></div>
      {!!mods.length && <div className="lk"><h4>Logic modules</h4>{mods.map(m => <div key={m.id} className="lrow" onClick={() => C.setWorld('logic')}>{m.name} <span className="muted">— {m.purpose}</span></div>)}</div>}
      <div className="lk-grid">
        {L('← Imports', cm.out[i], F)}
        {L('Used by', cm.inn[i], F)}
        {L('Calls API', calls, (c, k) => <div key={k} className={'lrow' + (c.to < 0 ? ' miss' : '')} onClick={() => c.to >= 0 && onSel(cm.routes[c.to].f)}>
          <span className="m" style={{ color: C.METHOD_COLORS[c.method] }}>{c.method}</span>{c.path}<small>{c.to >= 0 ? ` → ${cm.files[cm.routes[c.to].f].p}` : ' → route not found'}</small></div>)}
        {L('Routes in this file', routes, ([r, k]) => {
          const callers = cm.httpIn[i].filter(([, kk]) => kk === k);
          return <div key={k} className="lrow"><span className="m" style={{ color: C.METHOD_COLORS[r.method] }}>{r.method}</span>{r.path}
            <small>{callers.length ? ` ← ${callers.map(([a]) => cm.files[a].p.split('/').pop()).join(', ')}` : ' ← not called anywhere'}</small></div>;
        })}
      </div>
    </div>
  );
}

function FileViewer({ file }) {
  if (!file) return <div className="fview"><Loader text="Opening file" /></div>;
  if (file.error) return <div className="fview muted">{file.error}</div>;
  if (file.binary) return <div className="fview muted">Binary file ({(file.size / 1024).toFixed(1)} KB)</div>;
  const lines = file.text.split('\n');
  return (
    <div className="fview">
      <pre><code>{lines.map((l, k) => <div key={k} className="ln"><span>{k + 1}</span>{l || ' '}</div>)}</code></pre>
      {file.truncated && <div className="muted">… file truncated</div>}
    </div>
  );
}

/** Всё дерево файлов: папки — ветки, файлы — плитка под папкой (файлы одного компонента — рядом).
 *  Колесо — масштаб, перетаскивание — сдвиг. При выборе файла связанные подсвечиваются, остальные тускнеют. */
function TreeMap({ cm, sel, onSel }) {
  useCoreEvents('project');
  const T = useMemo(() => C.codeTree(cm), [cm, state.project?.meta?.logic?.updatedAt]); // eslint-disable-line react-hooks/exhaustive-deps
  const box = useRef(null);
  const [view, setView] = useState(null);
  const [hov, setHov] = useState(null);
  const S = 14, PAD = 3;
  const moved = useRef(false);
  const fit = () => { const el = box.current; if (!el || !el.clientWidth) return;
    const k = Math.min(el.clientWidth / ((T.W + PAD * 2) * S), (el.clientHeight - 76) / ((T.H + 8) * S), 1.6);
    setView({ k, x: (el.clientWidth - T.W * S * k) / 2, y: 70 }); }; // y: room for the legend and the root label above the tree
  useEffect(() => { // вписать дерево и вписывать при изменении размера, пока пользователь сам не двигал
    moved.current = false; fit();
    const ro = new ResizeObserver(() => { if (!moved.current) fit(); }); ro.observe(box.current); return () => ro.disconnect();
  }, [T]); // eslint-disable-line react-hooks/exhaustive-deps
  useCoreEvents('focusCard');
  const fc = state.focusCard;
  const rel = useMemo(() => {
    if (sel == null) { if (!fc) return null; const r = new Set(); T.comp.forEach((c, i) => c === fc && r.add(i)); return r; }
    return new Set([sel, ...cm.out[sel], ...cm.inn[sel], ...cm.httpOut[sel].map(x => x[0]), ...cm.httpIn[sel].map(x => x[0])]);
  }, [sel, cm, fc, T]);
  const wheel = e => { e.preventDefault(); const r = box.current.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
    moved.current = true; setView(v => { const k2 = Math.max(0.08, Math.min(4, v.k * Math.exp(-e.deltaY * 0.0015))); return { k: k2, x: mx - (mx - v.x) * k2 / v.k, y: my - (my - v.y) * k2 / v.k }; }); };
  useEffect(() => { const el = box.current; if (!el) return; el.addEventListener('wheel', wheel, { passive: false }); return () => el.removeEventListener('wheel', wheel); });
  const down = e => {
    if (e.button !== 0 || e.target.closest('.tm-file, .tm-dir')) return;
    const sx = e.clientX, sy = e.clientY, v0 = view;
    const mv = ev => { moved.current = true; setView({ ...v0, x: v0.x + ev.clientX - sx, y: v0.y + ev.clientY - sy }); };
    const up = () => { removeEventListener('mousemove', mv); removeEventListener('mouseup', up); };
    addEventListener('mousemove', mv); addEventListener('mouseup', up);
  };
  if (!view) return <div className="treemap" ref={box} />;
  const X = x => (x + 0.5) * S, Y = y => y * S;
  const edges = [];
  if (sel != null) {
    const add = (a, b, col) => edges.push(<path key={edges.length} d={`M${X(T.fx[a])},${Y(T.fy[a])} C${X(T.fx[a])},${Y(T.fy[a]) - 60} ${X(T.fx[b])},${Y(T.fy[b]) - 60} ${X(T.fx[b])},${Y(T.fy[b])}`} stroke={col} className="tm-edge" />);
    cm.out[sel].forEach(b => add(sel, b, '#5ee7ff')); cm.inn[sel].forEach(a => add(a, sel, '#a371f7'));
    cm.httpOut[sel].forEach(([b]) => add(sel, b, '#ffb547')); cm.httpIn[sel].forEach(([a]) => add(a, sel, '#ffb547'));
  }
  const hf = hov != null ? cm.files[hov] : null;
  return (
    <div className="treemap" ref={box} onMouseDown={down}>
      <div className="tm-legend"><span><i style={{ background: '#5ee7ff' }} />imports</span><span><i style={{ background: '#a371f7' }} />used by</span><span><i style={{ background: '#ffb547' }} />HTTP call</span>
        <span style={{ marginLeft: 'auto', pointerEvents: 'auto' }}><FocusPill /></span>
        <button className="pill" style={{ marginLeft: 0 }} onClick={() => { moved.current = false; fit(); }}>⤢ Fit</button></div>
      <svg width="100%" height="100%">
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`} className={rel ? 'focusing' : ''}>
          {T.dirs.map((d, k) => d.parent < 0 ? null : (() => { const p = T.dirs[d.parent]; const my = Y(d.y) - S * 1.2;
            return <path key={'b' + k} d={`M${X(p.x - 0.5)},${Y(p.y) + 5} V${my} H${X(d.x - 0.5)} V${Y(d.y) - 5}`} className="tm-branch" />; })())}
          {T.dirs.map((d, k) => (
            <g key={'d' + k} className="tm-dir" transform={`translate(${X(d.x - 0.5)},${Y(d.y)})`}>
              <circle r={d.depth === 0 ? 7 : 5} style={{ stroke: C.COLORS[C.cardById(d.comp)?.category] || '#5ee7ff' }} />
              <text y={-9} textAnchor="middle">{d.depth === 0 ? d.name : d.name + '/'}</text>
            </g>
          ))}
          {cm.files.map((f, i) => (
            <rect key={i} className={'tm-file' + (i === sel ? ' sel' : rel ? (rel.has(i) ? ' rel' : ' dim') : '')} x={X(T.fx[i]) - 5} y={Y(T.fy[i]) - 5} width={10} height={10} rx={2.5}
              style={{ fill: C.LANG_COLORS[f.l] || C.LANG_COLORS.other, stroke: T.comp[i] ? C.COLORS[C.cardById(T.comp[i])?.category] : 'none' }}
              onMouseEnter={() => setHov(i)} onMouseLeave={() => setHov(h => h === i ? null : h)} onClick={() => onSel(i === sel ? null : i)} />
          ))}
          <g className="tm-edges">{edges}</g>
        </g>
      </svg>
      {hf && <div className="tm-tip"><b>{hf.p}</b><span>{hf.l} · {hf.n || '?'} lines · {cm.out[hov].length}→ {cm.inn[hov].length}←{T.comp[hov] ? ` · component “${C.cardName(T.comp[hov])}”` : ''}</span></div>}
    </div>
  );
}
