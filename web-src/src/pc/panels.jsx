import { Fragment, memo, useEffect, useLayoutEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvent, useCoreEvents } from '../hooks.js';
import { ModelOptions, PlanActions } from './worlds.jsx';
import { GitHubCard } from './GitHub.jsx';
import { CoverageCard } from './CoverageMap.jsx';
import { tone, Bare, Panel, StopBtn, mdToHtml, useUi } from './ui.jsx';
import { Clip, Gear, Home, Ico, Key, Mic, Terminal, Visor } from './icons.jsx';
import { KeyDialog } from './Secrets.jsx';

const { state } = C;
const atBottom = el => !el || el.scrollTop + el.clientHeight >= el.scrollHeight - 40;

// ======================= ЧАТ =======================
function usageText(u) {
  const v = /(fable|opus|sonnet|haiku)-(\d)(?:-(\d)(?!\d))?/i.exec(u.model || ''); // claude-opus-5-6 → Opus 5.6
  const name = v ? v[1][0].toUpperCase() + v[1].slice(1) + ' ' + v[2] + (v[3] ? '.' + v[3] : '') : (u.model || '').split('-')[0];
  const tok = (u.in || 0) + (u.out || 0);
  return ` · ${name}${tok ? ` · ${tok >= 1000 ? Math.round(tok / 1000) + 'k' : tok} tok` : ''}${u.cost ? ` · $${u.cost < 0.01 ? u.cost.toFixed(3) : u.cost.toFixed(2)}` : ''}`;
}

const LONG = 1600;
function PlanTag({ id }) {
  useCoreEvents('project');
  const open = state.project?.meta?.plan?.id === id;
  return <div className={'plan-tag' + (open ? '' : ' done')}>{open ? 'PLAN — needs your approval' : 'PLAN'}</div>;
}
/** Under “Tidied up”: everything of that cleaning goes back where it was. */
function TrashBack({ id }) {
  const { toast } = useUi();
  const [st, setSt] = useState('');
  const go = () => { setSt('wait'); C.trashRestore(id).then(r => { setSt('done'); toast('Restored', [...r.restored, ...r.problems].join('\n') || 'Nothing to restore', r.problems.length ? 'var(--warn)' : 'var(--ok)'); }).catch(e => { setSt(''); toast('Restore', e.message, 'var(--bad)'); }); };
  return st === 'done' ? <div className="muted small">Restored ✓</div> : <button className="mini" disabled={st === 'wait'} onClick={go}>{st === 'wait' ? 'Restoring…' : 'Restore'}</button>;
}

const Message = memo(function Message({ m }) {
  const [open, setOpen] = useState(false);
  if (m.divider) return <div className="chat-div"><span>New chat</span></div>;
  const txt = m.text && !(m.images?.length && m.text === '📷') ? m.text : '';
  const lines = txt ? txt.split('\n').length : 0;
  const long = !m.plan && (txt.length > LONG || lines > 28); // a plan waiting for approval is always shown in full
  return (
    <div className={'msg ' + m.role + (m.plan ? ' plan' : '')}>
      <div className="b">
        {m.plan && <PlanTag id={m.plan} />}
        {m.images?.length > 0 && <div className="msg-imgs">{m.images.map((t, i) => <img key={i} src={t} alt="attachment" />)}</div>}
        {txt && <div className={'md' + (long && !open ? ' clamp' : '')} dangerouslySetInnerHTML={{ __html: mdToHtml(txt) }} />}
        {long && <button className="more" onClick={() => setOpen(v => !v)}>{open ? 'Show less' : `Show all · ${lines} lines`}</button>}
        {m.boardChanged && <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>architecture updated</div>}
        {m.coverage && <CoverageCard d={m.coverage} />}
        {m.trash && <TrashBack id={m.trash} />}
        {m.plan && <PlanActions planId={m.plan} />}
      </div>
      <div className="tm">{C.fmtTime(m.ts)}{m.usage && <span className="usage" title="Model and token usage for this reply">{usageText(m.usage)}</span>}</div>
    </div>
  );
});

const CHATS = {
  arch: { name: 'Architecture', hint: 'Message Claude…', empty: 'Describe your idea or ask for a change. You can also attach a photo with the paperclip, or paste one with Ctrl+V.' },
  devops: { name: 'DevOps', hint: 'Ask about deploy, servers, secrets, logs…', empty: 'A separate chat for DevOps: deploy messages, server questions, “why is it slow”, logs. It has its own context, so it stays cheap.' },
  tests: { name: 'Tests', hint: 'Ask about the tests: add one, explain a failure…', empty: 'A separate chat for the tests: test runs, failures and fixes appear here. Ask Claude to add or change a test; it has its own context.' },
};

/** Which chat this is: just a label, the chat follows the app's tab. */
let nativeFlag = null; // is the Architecture chat a native Claude Code conversation (asked once)
function useNative() {
  const [n, setN] = useState(nativeFlag);
  useEffect(() => { if (nativeFlag === null) C.usage().then(u => { nativeFlag = !!u?.native; setN(nativeFlag); }).catch(() => {}); }, []);
  return n;
}
const ChatLabel = ({ ch }) => {
  const native = useNative();
  return (
    <span title="This chat follows the tab you are on" style={{ color: 'var(--acc)', fontWeight: 600 }}>{CHATS[ch].name}
      {native && <span className="native-chip" title={'Native Claude Code chat: one live conversation per project, Claude edits files directly (no plan cards), and Claude Code\'s own commands work: /context, /cost, /compact.'}
        style={{ marginLeft: 8, padding: '1px 7px', borderRadius: 9, fontSize: 11, fontWeight: 600, color: 'var(--ok)', border: '1px solid #3fb95066' }}>native</span>}
    </span>
  );
};

export function ChatPanel({ dock }) {
  useCoreEvents('project', 'chat', 'busy', 'rec', 'world', 'devTab');
  const { toast, setModal, closeModal, selectedId, chatDraft, setChatDraft } = useUi();
  const [text, setText] = useState('');
  const [sttBusy, setSttBusy] = useState(false);
  const [files, setFiles] = useState([]), [over, setOver] = useState(false), fileRef = useRef(null);
  const bodyRef = useRef(null), inRef = useRef(null), stick = useRef(true);
  const ch = C.chatChannel(); // the chat follows the app's tab; the header only says which one it is
  const chOf = m => m.ch || 'arch';
  const everything = state.project?.chat || [];
  const all = everything.filter(m => chOf(m) === ch);
  const [older, setOlder] = useState(false);
  let cut = -1; for (let i = all.length - 1; i >= 0; i--) if (all[i].divider) { cut = i; break; }
  const msgs = older || cut < 0 ? all : all.slice(cut + 1);
  const hidden = older || cut < 0 ? 0 : cut;
  const busy = state.busy;

  useEffect(() => { if (chatDraft != null) { setText(chatDraft); setChatDraft(null); inRef.current?.focus(); } }, [chatDraft, setChatDraft]);
  useLayoutEffect(() => { if (stick.current && bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight; });
  useEffect(() => { stick.current = true; }, [state.project?.id]);
  useEffect(() => { // автоподстройка высоты поля ввода
    const el = inRef.current; if (!el) return;
    el.style.height = 'auto'; el.style.height = Math.min(160, el.scrollHeight) + 'px';
  }, [text]);

  const addFiles = async list => {
    const imgs = [...list].filter(f => /^image\//.test(f.type));
    if (!imgs.length) return;
    try {
      const room = 4 - files.length; if (room <= 0) return toast('Photos', 'Up to 4 photos per message', 'var(--bad)');
      const out = await Promise.all(imgs.slice(0, room).map(C.prepImage));
      setFiles(x => [...x, ...out].slice(0, 4));
    } catch (e) { toast('Photo', e.message, 'var(--bad)'); }
  };
  const send = async t => {
    t = (t ?? text).trim(); if (!t && !files.length) return;
    try {
      stick.current = true;
      await C.sendChat({ text: t, ch, cardId: ch === 'arch' ? selectedId || undefined : undefined, ...(files.length ? { images: files.map(f => ({ name: f.name, data: f.data, thumb: f.thumb })) } : {}) });
      if (t === text.trim()) { setText(''); setFiles([]); }
    } catch (e) { toast('Error', e.message, 'var(--bad)'); }
  };
  const mic = async () => {
    try {
      if (!C.recording()) {
        const need = C.missingKey('voice');
        if (need) { C.askKey(need.name, 'Voice input needs this key. Paste it once — it works right away, no restart.'); return; }
        await C.startRec(); return;
      }
      const { b64, seconds } = C.stopRec();
      if (seconds < 0.6) return;
      setSttBusy(true);
      const r = await C.api('/api/stt', { audio: b64 });
      setText(x => (x ? x + ' ' : '') + r.text); inRef.current?.focus();
    } catch (e) {
      const k = /gemini|settings → keys/i.test(e.message) && (state.keys || []).find(x => x.feature === 'voice');
      if (k) C.askKey(k.name, 'Voice input needs this key. Paste it once — it works right away, no restart.'); else toast('Microphone', e.message, 'var(--bad)');
    } finally { setSttBusy(false); }
  };
  const fresh = () => setModal(
    <div className="confirm">
      <h3>Start a new chat?</h3>
      <p className="muted">Claude forgets this conversation and starts from a clean context — that is cheaper and faster. The architecture, code, secrets and servers stay as they are; the old messages stay above the line.</p>
      <div className="row" style={{ justifyContent: 'flex-end' }}>
        <button className="ghost-btn" onClick={closeModal}>Cancel</button>
        <button className="primary-btn" onClick={() => C.newChat(ch).then(() => { setOlder(false); closeModal(); toast('Chat', 'New chat started', 'var(--ok)'); }).catch(e => { closeModal(); toast('Error', e.message, 'var(--bad)'); })}>New chat</button>
      </div>
    </div>);
  const term = () => {
    const p = state.project, cmd = p?.resumeCmd || `cd /d "${p?.workDirAbs}" && claude`;
    setModal(<>
      <h3 style={{ marginTop: 0 }}>Continue in terminal</h3>
      <p className="muted">Project folder: <code>{p?.workDirAbs}</code><br />This is the same Claude session as the chat. Open a terminal and run:</p>
      <pre style={{ background: 'var(--sunk)', padding: 10, borderRadius: 8, whiteSpace: 'pre-wrap' }}>{cmd}</pre>
      {!p?.resumeCmd && <p className="muted">No session yet — send Claude a first message here.</p>}
      <div className="row"><button className="pri" onClick={e => { navigator.clipboard.writeText(cmd); e.currentTarget.textContent = 'Copied ✓'; }}>Copy</button><button onClick={closeModal}>Close</button></div>
    </>);
  };

  const footer = (
    <>
      {files.length > 0 && (
        <div className="att-strip">
          {files.map((f, i) => <div key={i} className="att"><img src={f.thumb} alt={f.name} /><button title="Remove" onClick={() => setFiles(x => x.filter((_, j) => j !== i))}>✕</button></div>)}
        </div>
      )}
      <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={e => { addFiles(e.target.files); e.target.value = ''; }} />
      <button className="roundbtn" title="Attach a photo" onClick={() => fileRef.current?.click()}><Clip /></button>
      <button className="roundbtn" title="Add an API key — saved only on this PC, hidden from the chat and Git" onClick={() => setModal(<KeyDialog />)}><Key /></button>
      <textarea id="chatIn" ref={inRef} rows={1} value={text} onChange={e => setText(e.target.value)}
        onPaste={e => { const f = [...(e.clipboardData?.files || [])].filter(x => /^image\//.test(x.type)); if (f.length) { e.preventDefault(); addFiles(f); } }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }}
        placeholder={CHATS[ch].hint} />
      <button id="micBtn" className={'roundbtn' + (C.recording() ? ' rec' : '')} title="Dictate" onClick={mic}>{sttBusy ? <i className="lt-spin" /> : <Mic />}</button>
      <button className="roundbtn pri" title="Send (Enter)" onClick={() => send()}>↑</button>
    </>
  );
  const Wrap = dock ? Sheet : Panel;
  return (
    <Wrap id="chat" title={<ChatLabel ch={ch} />} icon="" footer={footer} term={ch === 'arch' ? term : undefined} fresh={fresh} drop={{ over, setOver, addFiles }} bodyRef={el => {
      bodyRef.current = el;
      if (el && !el._bound) { el._bound = true; el.addEventListener('scroll', () => { stick.current = atBottom(el); }); }
    }}>
      {!dock && <div className="muted small" style={{ marginBottom: 6 }}><ChatLabel ch={ch} /></div>}
      {!msgs.length && <div className="sh-empty">{CHATS[ch].empty}</div>}
      {hidden > 0 && <button className="chat-older" onClick={() => setOlder(true)}>Show {hidden} earlier message{hidden === 1 ? '' : 's'}</button>}
      {msgs.map(m => <Message key={m.id} m={m} />)}
      <div className={'typing' + (busy ? ' on' : '')}><div className="spin" /><span>{busy ? `${busy.title}…` : ''}</span></div>
    </Wrap>
  );
}

/** Tokens spent today (this project / all projects). Refreshes after every run. */
function UsageMeter() {
  useCoreEvents('busy');
  const [u, setU] = useState(null);
  useEffect(() => { if (!state.busy) C.usage().then(setU).catch(() => {}); }, [state.busy, state.current]); // eslint-disable-line react-hooks/exhaustive-deps
  const t = u?.today; if (!t || !t.runs) return null;
  const k = n => n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1000 ? Math.round(n / 1000) + 'k' : String(n);
  const pr = u.project || { in: 0, out: 0, runs: 0 }, last = t.last;
  const models = Object.entries(t.byModel || {}).map(([m, n]) => `${m} ${k(n)}`).join(' · ');
  return (
    <div className="usage-meter" title={`Today, all projects: ${t.runs} runs, ${k(t.in)} in / ${k(t.out)} out${t.cost ? ` (≈ $${t.cost} at API prices)` : ''}\nBy model: ${models}\nThis project today: ${pr.runs} runs, ${k(pr.in + pr.out)} tokens\nLast run: ${last ? `${last.kind}, ${k(last.in + last.out)} tokens` : '—'}\nLast 7 days: ${k((u.week?.in || 0) + (u.week?.out || 0))} tokens`}>
      <span>{k(pr.in + pr.out)} today</span>
    </div>
  );
}

/** Сколько контекста занимает разговор с Claude; при сжатии показывает ход работы. */
function CtxMeter() {
  useCoreEvents('project', 'busy');
  const c = state.project?.meta?.ctx;
  if (!c || (!c.tokens && !c.compacting)) return <UsageMeter />;
  const pct = Math.min(100, Math.round((c.tokens / (c.limit || 400000)) * 100)), k = n => (n >= 1000 ? Math.round(n / 1000) + 'k' : n);
  return (
    <div className={'ctx' + (c.compacting ? ' compacting' : pct >= 85 ? ' hot' : pct >= 60 ? ' mid' : '')}
      title={c.compacting ? 'Compacting the conversation: ' + (c.step || '…') : `The conversation uses ${k(c.tokens)} of ${k(c.limit)} tokens. Past that limit it is compacted into a short summary and continues in a fresh session.`}>
      <div className="ctx-bar"><i style={{ width: (c.compacting ? 100 : Math.max(2, pct)) + '%' }} /></div>
      {c.compacting && <span>{c.step || 'Compacting…'}</span>}
      <UsageMeter />
    </div>
  );
}

/** The model of all work, one click away from the message. The full choice is in Settings → Models. */
function ModelPick() {
  useCoreEvents('models');
  const { toast } = useUi();
  useEffect(() => { if (!state.models) C.loadModels(); }, []);
  if (!state.models) return null;
  return (
    <label className="model-pick">Model <select aria-label="Claude model" title="Which Claude model works. It applies from the next message" value={state.models.chosen.main}
      onChange={e => C.setModels({ main: e.target.value }).catch(x => toast('Models', x.message, 'var(--bad)'))}><ModelOptions auto="Auto" /></select></label>
  );
}

/** Лист чата справа: выезжает с пружиной, внутри — переписка и живая строка «что делает Claude». */
function Sheet({ title, footer, bodyRef, children, term, drop, fresh }) {
  useCoreEvents('chatOpen', 'busy', 'activity');
  const [live, setLive] = useState(false);
  const busy = state.busy, last = state.activity[state.activity.length - 1];
  return (
    <div className={'sheet' + (state.chatOpen ? ' open' : '') + (drop?.over ? ' drop' : '')}
      onDragOver={e => { if (drop && [...(e.dataTransfer?.types || [])].includes('Files')) { e.preventDefault(); drop.setOver(true); } }}
      onDragLeave={e => { if (drop && !e.currentTarget.contains(e.relatedTarget)) drop.setOver(false); }}
      onDrop={e => { if (drop) { e.preventDefault(); drop.setOver(false); drop.addFiles(e.dataTransfer.files); } }}>
      <div className="sh-head">
        <div className="sh-title">{title}</div>
        <CtxMeter />
        {busy && <StopBtn small />}
        {fresh && !busy && <button className="ghost nc" title="New chat — clean context, saves tokens" onClick={fresh}>＋ New chat</button>}
        <button className="ghost" title="Continue in terminal" onClick={term}><Terminal /></button>
        <button className="ghost" title="Close" onClick={() => C.setChatOpen(false)}>✕</button>
      </div>
      <ModelPick />
      <div className="pbody" ref={bodyRef}>{children}</div>
      {(busy || live) && last && (
        <div className={'live-strip' + (live ? ' open' : '')}>
          <div className="ls-line" onClick={() => setLive(v => !v)}>{busy && <div className="spin" />}<span>{last.text}</span><b>{live ? '▾' : '▸'}</b></div>
          {live && <div className="ls-list"><Bare><LivePanel /></Bare></div>}
        </div>
      )}
      <div className="sh-foot">{footer}</div>
    </div>
  );
}

// ======================= LIVE =======================
const Ev = memo(function Ev({ e }) {
  const [col, ic] = C.KIND[e.kind] || C.KIND.info;
  return <div className="ev" style={{ color: col }}><span className="tm">{new Date(e.ts).toLocaleTimeString()}</span><Ico n={ic} size={12} style={{ marginRight: 5 }} />{e.text}</div>;
});
export function LivePanel() {
  useCoreEvents('activity', 'activityReset');
  const ref = useRef(null), stick = useRef(true);
  const box = () => ref.current?.closest('.ls-list') || ref.current; // inside the chat strip the scrolling element is .ls-list (the body itself does not scroll)
  useLayoutEffect(() => { const el = box(); if (stick.current && el) el.scrollTop = el.scrollHeight; });
  return (
    <Panel id="live" title="Claude — live" icon="" bodyRef={el => {
      ref.current = el;
      const sc = el && (el.closest('.ls-list') || el);
      if (sc && !sc._bound) { sc._bound = true; sc.addEventListener('scroll', () => { stick.current = atBottom(sc); }); }
    }}>
      <div className="ev-list">{state.activity.slice(-200).map(e => <Ev key={e.seq} e={e} />)}</div>
    </Panel>
  );
}

// ======================= РИСКИ =======================
export function WarningsPanel() {
  useCoreEvents('project');
  const { setSelectedId, flashCards, toast } = useUi();
  const ws = C.board().warnings;
  const fix = w => C.sendChat({ text: `Fix this architecture risk “${w.title}”: ${w.fix || w.detail}` }).catch(e => toast('Error', e.message, 'var(--bad)'));
  return (
    <Panel id="warnings" title="Risks & vulnerabilities" icon="" count={ws.length}>
      {!ws.length && <p className="muted">No risks yet. Ask Claude: “Find vulnerabilities and problems”.</p>}
      {ws.map(w => {
        const sv = C.SEV[w.severity];
        return (
          <div key={w.id} className="warn" style={{ '--sc': tone(sv.color) }} onClick={() => { flashCards(w.cards); if (w.cards[0]) setSelectedId(w.cards[0]); }}>
            <div className="h"><span><Ico n={sv.icon} size={14} /></span><span className="sv">{sv.label}</span><span className="tp">{w.type}</span></div>
            <div style={{ fontWeight: 650, marginTop: 3 }}>{w.title}</div>
            <p>{w.detail}</p>
            {w.fix && <p className="fx">{w.fix}</p>}
            <div>{w.cards.map(id => <span key={id} className="tag" onClick={e => { e.stopPropagation(); setSelectedId(id); }}>{C.cardName(id)}</span>)}</div>
            <div className="row" style={{ marginTop: 6 }}><button onClick={e => { e.stopPropagation(); fix(w); }} disabled={!!state.busy}>Ask Claude to fix</button></div>
          </div>
        );
      })}
    </Panel>
  );
}

// ======================= КАРТА ЗАПРОСОВ =======================
export function EndpointsPanel() {
  useCoreEvents('project');
  const { trace } = useUi();
  const [open, setOpen] = useState(() => new Set(JSON.parse(localStorage.getItem('vrsb-open-groups') || '[]')));
  const groups = C.groupEndpoints();
  const toggle = (g, isOpen) => setOpen(prev => {
    const n = new Set(prev); isOpen ? n.add(g) : n.delete(g);
    localStorage.setItem('vrsb-open-groups', JSON.stringify([...n])); return n;
  });
  return (
    <Panel id="endpoints" title="Request map" icon="" count={C.board().endpoints.length}>
      {!groups.size && <p className="muted">No endpoints. They appear once the project has a backend.</p>}
      {[...groups].map(([g, eps]) => (
        <details key={g} className="grp" open={open.has(g) || open.size === 0} onToggle={e => toggle(g, e.currentTarget.open)}>
          <summary><span>{g}</span><span className="cnt muted">{eps.length}</span></summary>
          {eps.map(e => (
            <div key={e.i} className={'ep' + (trace?.i === e.i ? ' on' : '')} onClick={() => C.emit('traceEndpoint', e.i)}>
              <span className="m" style={{ background: C.METHOD_COLORS[e.method] || 'var(--mut)' }}>{e.method}</span><span className="p">{e.path}</span> {e.auth ? '· auth' : ''}
              <div className="d">{e.desc}</div>
              <div className="d" style={{ fontSize: 11 }}>{e.flow.map(C.cardName).join(' → ')}</div>
            </div>
          ))}
        </details>
      ))}
    </Panel>
  );
}

// ======================= СИМУЛЯЦИЯ =======================
export function SimPanel() {
  useCoreEvents('project', 'boardLocal');
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => { if (C.sim.running) tick(x => x + 1); }, 400); return () => clearInterval(t); }, []);
  const b = C.board(), m = C.metrics();
  if (!m) return <Panel id="sim" title="Load simulation" icon=""><p className="muted">Needs an architecture with setups — describe your idea in the chat.</p></Panel>;
  const s = m.s, col = m.u > 1 ? 'var(--bad)' : m.u > 0.7 ? 'var(--warn)' : 'var(--ok)', tot = C.sim.served + C.sim.failed;
  const setSetup = id => { b.activeSetup = id; C.resetSim(); C.saveBoardSoon(); C.emit('boardLocal'); };
  return (
    <Panel id="sim" title="Load simulation" icon="">
      <div className="seg">{b.setups.map(x => <button key={x.id} className={x.id === b.activeSetup ? 'on' : ''} onClick={() => setSetup(x.id)}>{x.title}</button>)}</div>
      <div style={{ margin: '10px 0 2px' }}>{s.monthlyCost ? <><b>{s.monthlyCost}</b>{/(мес|\/mo)/.test(s.monthlyCost) ? '' : '/mo'}</> : null}{s.users ? ` · ${s.users}` : ''}<div className="muted" style={{ fontSize: 12.5 }}>{s.summary}</div></div>
      <div className="row" style={{ marginTop: 8 }}>
        <span className="muted">Load</span>
        <input type="range" min={0} max={C.LOADS.length - 1} value={C.sim.loadIdx} style={{ flex: 1 }} onChange={e => { C.sim.loadIdx = +e.target.value; C.sim.lats = []; tick(x => x + 1); }} />
        <b>{m.L.toLocaleString()} rps</b>
      </div>
      <div className="mgrid">
        <span className="k">Capacity</span><span className="v">{s.capacityRps.toLocaleString()} rps</span>
        <span className="k">Utilization</span><span className="v" style={{ color: col }}>{Math.round(m.u * 100)}%</span>
        <span className="k">Latency</span><span className="v">~{Math.round(m.lat)} ms</span>
        <span className="k">p95</span><span className="v">{m.p95 ? Math.round(m.p95) + ' ms' : '—'}</span>
        <span className="k">Errors</span><span className="v" style={{ color: m.err ? 'var(--bad)' : 'var(--ok)' }}>{(m.err * 100).toFixed(1)}%</span>
        <span className="k">Requests</span><span className="v">{tot ? `${C.sim.served}✓ ${C.sim.failed}✗` : '—'}</span>
        <span className="k">Status</span><span className="v" style={{ color: col }}>{m.status}</span>
      </div>
      <div className="row">
        <button className="pri" onClick={() => { C.sim.running = !C.sim.running; if (C.sim.running) C.resetSim(); tick(x => x + 1); }}>{C.sim.running ? <><Ico n="pause" size={13} /> Pause</> : <><Ico n="play" size={13} /> Run</>}</button>
        <button onClick={() => { C.resetSim(); tick(x => x + 1); }}>Reset</button>
      </div>
    </Panel>
  );
}

// ======================= КОМПОНЕНТ =======================
export function DetailsPanel() {
  useCoreEvents('project', 'boardLocal');
  const { selectedId, setSelectedId, setChatDraft } = useUi();
  const c = selectedId && C.cardById(selectedId);
  if (!c) return <Panel id="details" title="Component" icon=""><p className="muted">Click a card on the map to see details, connections and risks.</p></Panel>;
  const b = C.board(), { name } = C.choiceFor(c), ws = C.warningsFor(c.id);
  const out = b.links.filter(l => l.from === c.id), inn = b.links.filter(l => l.to === c.id);
  const swap = alt => {
    const old = c.name; c.name = alt; c.alternatives = c.alternatives.filter(a => a !== alt).concat(old);
    for (const s of b.setups) if (s.choices[c.id] === old) s.choices[c.id] = alt;
    C.saveBoardSoon(); C.emit('boardLocal');
  };
  const del = () => {
    b.cards = b.cards.filter(x => x.id !== c.id); b.links = b.links.filter(l => l.from !== c.id && l.to !== c.id);
    b.endpoints = b.endpoints.map(x => ({ ...x, flow: x.flow.filter(f => f !== c.id) })).filter(x => x.flow.length >= 2);
    setSelectedId(null); C.saveBoardSoon(); C.emit('boardLocal');
  };
  return (
    <Panel id="details" title="Component" icon="">
      <div className="kindline"><i style={{ background: tone(C.COLORS[c.category]) }} />{c.category}</div>
      <div style={{ fontSize: 19, fontWeight: 700 }}>{name}</div>
      <p style={{ margin: '6px 0' }}>{c.why}</p>
      {!!c.alternatives.length && <><h4>Alternatives</h4>{c.alternatives.map(a => <span key={a} className="tag" title="Swap" onClick={() => swap(a)}>{a}</span>)}</>}
      <h4>By setup</h4>
      <div className="kv">{b.setups.map(s => <Fragment key={s.id}><span className="k">{s.title}</span><span>{s.choices[c.id] || c.name}</span></Fragment>)}</div>
      <h4>Calls</h4>
      {out.length ? out.map((l, i) => <div key={i}>→ <span className="tag" onClick={() => setSelectedId(l.to)}>{C.cardName(l.to)}</span><span className="muted">{l.label}</span></div>) : <span className="muted">—</span>}
      <h4>Called by</h4>
      {inn.length ? inn.map((l, i) => <div key={i}>← <span className="tag" onClick={() => setSelectedId(l.from)}>{C.cardName(l.from)}</span><span className="muted">{l.label}</span></div>) : <span className="muted">—</span>}
      {!!ws.length && <><h4>Risks</h4>{ws.map(w => <div key={w.id} style={{ color: tone(C.SEV[w.severity].color) }}><Ico n={C.SEV[w.severity].icon} size={13} style={{ marginRight: 5 }} />{w.title}</div>)}</>}
      <h4>In code</h4>
      <div className="row">
        <button onClick={() => C.setWorld('logic')} disabled={!C.modulesOfCard(c.id).length}>Modules · {C.modulesOfCard(c.id).length}</button>
        <button onClick={() => C.setWorld('code')}>Files · {C.filesOfCard(c.id).length}</button>
      </div>
      {!C.modulesOfCard(c.id).length && <p className="muted" style={{ fontSize: 12 }}>Modules and files appear once Claude maps the code logic.</p>}
      <div className="row" style={{ marginTop: 12 }}>
        <button onClick={() => { setChatDraft(`About “${name}”: `); C.setChatOpen(true); }}>Ask about this</button>
        <button className="danger" onClick={del}>Remove</button>
      </div>
    </Panel>
  );
}

// ======================= ИСТОРИЯ ВЕРСИЙ =======================
/** The architecture follows the code: every saved version (and every commit made elsewhere) updates the cards, endpoints and modules. */
function ArchSync() {
  const { toast } = useUi();
  const [s, setS] = useState(null), [wait, setWait] = useState(false), [open, setOpen] = useState(false);
  const pid = state.project?.id;
  const load = () => { if (pid) C.archSyncState().then(setS).catch(() => {}); };
  useEffect(load, [pid]);
  useCoreEvent('history', useRef(() => load()).current);
  if (!s || !state.project?.board.cards.length || state.project.meta?.readonly) return null;
  const run = body => { setWait(true); C.archSyncSet(body).then(r => { setS(r); if (body.now) toast('Architecture', r.applied.length ? r.applied.slice(0, 6).join('\n') : 'Already matches the code', 'var(--ok)'); }).catch(e => toast('Architecture', e.message, 'var(--bad)')).finally(() => setWait(false)); };
  return (
    <div className="sv-card" style={{ padding: 10, marginBottom: 10 }}>
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <label className="row" style={{ gap: 6 }} title="Technologies, endpoints, files, functions and known risks are updated from the difference between two versions. Your texts and positions stay. No AI, no tokens.">
          <input type="checkbox" checked={s.auto} disabled={wait} onChange={e => run({ auto: e.target.checked })} /> <b>Architecture follows the code</b></label>
        <span style={{ flex: 1 }} />
        <button className="mini" disabled={wait || !!state.busy} onClick={() => run({ now: true })}>{wait ? 'Syncing…' : 'Sync now'}</button>
      </div>
      <div className="muted small">{!s.auto ? 'Switched off: the cards change only when you or Claude change them.' : s.commit ? <>In sync with version <code>{s.commit}</code>{s.changedAt ? ` · last change ${C.ago(s.changedAt)}` : ''}</> : 'Starts with the next saved version.'}</div>
      {s.changes.length > 0 && <button className="ghost small" style={{ padding: 0 }} aria-expanded={open} onClick={() => setOpen(o => !o)}>{open ? '▾' : '▸'} {s.changes.length} change{s.changes.length === 1 ? '' : 's'} the last time</button>}
      {open && <ul className="small" style={{ margin: '4px 0 0 16px', padding: 0 }}>{s.changes.map((c, i) => <li key={i}>{c}</li>)}</ul>}
    </div>
  );
}

export function HistoryPanel() {
  useCoreEvents('history', 'project');
  const { toast, setModal, closeModal } = useUi();
  const [msg, setMsg] = useState('');
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick(x => x + 1), 60000); return () => clearInterval(t); }, []);
  const h = state.history || { available: true, commits: [] };
  const saveVer = async () => {
    try { const r = await C.commitVersion(msg.trim() || 'Saved manually'); toast('Versions', r.nothing ? 'No changes — nothing to save' : `Saved version ${r.hash}`, r.nothing ? 'var(--mut)' : 'var(--ok)'); setMsg(''); }
    catch (e) { toast('Versions', e.message, 'var(--bad)'); }
  };
  const show = async hash => {
    const txt = await C.showVersion(hash).catch(e => e.message);
    setModal(<><h3 style={{ marginTop: 0 }}>Version {hash.slice(0, 7)}</h3>
      <pre style={{ background: 'var(--sunk)', padding: 10, borderRadius: 8, maxHeight: '60vh', overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 12 }}>{txt}</pre>
      <button onClick={closeModal}>Close</button></>);
  };
  const restore = c => setModal(<>
    <h3 style={{ marginTop: 0 }}>Restore project?</h3>
    <p>To version <code>{c.short}</code>: <b>{c.subject}</b></p>
    <p className="muted">Project files and architecture will match this version. The current state is saved as a version first — you can undo the restore.</p>
    <div className="row">
      <button className="danger" onClick={async () => { closeModal(); try { await C.restoreVersion(c.hash); toast('Restore', `Restored to ${c.short}`, 'var(--ok)'); } catch (e) { toast('Restore', e.message, 'var(--bad)'); } }}>Restore</button>
      <button onClick={closeModal}>Cancel</button>
    </div>
  </>);
  const footer = (
    <div className="row">
      <input value={msg} onChange={e => setMsg(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') saveVer(); }} placeholder="Version note (optional)" style={{ flex: 1, minWidth: 0 }} />
      <button className="pri" onClick={saveVer} title="Save the current project state">Save</button>
    </div>
  );
  return (
    <Panel id="history" title="Version history" icon="" count={h.commits.length} footer={footer}>
      {h.available && <GitHubCard />}
      {h.available && <ArchSync />}
      {!h.available && <p className="muted">Git not found. Install Git (git-scm.com) and restart the server.</p>}
      {h.available && !h.commits.length && <p className="muted">No versions yet. They are saved automatically after each Claude step.</p>}
      {h.commits.map((c, i) => (
        <div key={c.hash} className={'ver' + (/^(Автосохранение|Перед реализацией|Начало истории|Autosave|Before implementation|History start)/.test(c.subject) ? ' auto' : '')}>
          <div className="dot" />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="s">{c.subject}</div>
            <div className="m"><code>{c.short}</code> · {C.ago(c.ts)}{c.files ? <> · {c.files} file(s) <span className="plus">+{c.plus}</span> <span className="minus">−{c.minus}</span></> : null}{i === 0 && <> · <b style={{ color: 'var(--info)' }}>current</b></>}</div>
            <div className="a"><button onClick={() => show(c.hash)}>Changes</button>{i > 0 && <button onClick={() => restore(c)}><Ico n="restore" size={13} /> Restore to here</button>}</div>
          </div>
        </div>
      ))}
    </Panel>
  );
}

// новые риски → тосты со звуком
export function useWarningToasts() {
  const { toast, flashCards, setSelectedId } = useUi();
  useCoreEvent('newWarnings', useRef(ws => {
    C.beep(660, 0.15); setTimeout(() => C.beep(990, 0.18), 160);
    ws.slice(0, 4).forEach((w, i) => setTimeout(() => toast(C.SEV[w.severity].label, w.title, tone(C.SEV[w.severity].color),
      () => { flashCards(w.cards); if (w.cards[0]) setSelectedId(w.cards[0]); }), i * 350));
  }).current);
}
