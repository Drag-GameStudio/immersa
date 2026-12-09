import { useEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import Graph from './Graph.jsx';
import { ChatPanel, DetailsPanel, EndpointsPanel, TestRunPanel, WarningsPanel, useWarningToasts } from './panels.jsx';
import { Bare, StopBtn, UiProvider, useUi } from './ui.jsx';
import { OptimizeView } from './Optimize.jsx';
import { AppSettings, ServersView, CodeView, DevopsView, HubView, LogicView, WorldNav, WorldStage } from './worlds.jsx';
import { Gear, Home, Ico, Mic, Terminal, Visor, Wifi } from './icons.jsx';
import { nextTheme, setTheme, themeMode } from '../theme.js';

const { state } = C;

export default function PcApp() {
  return <UiProvider><Shell /></UiProvider>;
}

// "Update Immersa": compares with GitHub at start, lists what is new, updates on request and restarts the services.
// Installed program (no Git): the new installer is downloaded from the GitHub release and opened.
function InstallerDialog({ info, onClose }) {
  const hot = info.mode === 'hot'; // the update is only files: no installer, the program applies it itself
  const [st, setSt] = useState('ask');
  const [err, setErr] = useState('');
  const [res, setRes] = useState(null);
  const go = () => {
    setSt('working');
    (hot ? C.updateHot() : C.updateInstaller()).then(r => { setRes(r); setSt('done'); }).catch(e => { setErr(e.message); setSt('error'); });
  };
  const restart = () => restartAndReload(setSt);
  const cm = info.commits || [];
  return (
    <div className="confirm">
      <h3>{st === 'done' ? (hot ? 'Updated' : 'Installer opened') : 'Update Immersa'}</h3>
      {st === 'ask' && <>
        <p className="muted">{hot
          ? `${info.latest} is ready. Immersa downloads the new files, checks them and restarts itself, with no installer. Your projects, chats and keys stay untouched: they are stored outside the program.`
          : `${info.latest} on GitHub since this version was built. This one changes the program itself, so it comes as an installer. Your projects, chats and keys stay untouched.`}</p>
        {cm.length > 0 && <ul className="upd-list">{cm.map(x => <li key={x.sha}><code>{x.sha}</code> {x.title}</li>)}</ul>}
        <div className="row" style={{ justifyContent: 'flex-end' }}>
          <button className="ghost-btn" onClick={onClose}>Later</button>
          <a className="ghost-btn" href={info.url} target="_blank" rel="noreferrer">Release page</a>
          <button className="primary-btn" onClick={go}>{hot ? 'Update now' : 'Download and run installer'}</button>
        </div>
      </>}
      {st === 'working' && <p className="muted"><i className="lt-spin" /> {hot ? 'Downloading and checking the update…' : 'Downloading the installer…'}</p>}
      {st === 'done' && !hot && <><p className="muted">Follow the installer. It will ask to close Immersa, then start the new version.</p><div className="row" style={{ justifyContent: 'flex-end' }}><button className="primary-btn" onClick={onClose}>OK</button></div></>}
      {st === 'done' && hot && (res?.launcherChanged
        ? <><p className="muted">Version {res.version} is in place. Close Immersa and open it again to finish: this update also changes the starter.</p><div className="row" style={{ justifyContent: 'flex-end' }}><button className="primary-btn" onClick={onClose}>OK</button></div></>
        : <><p className="muted">Version {res?.version} is in place. Restart to use it: it takes a few seconds and this page reloads by itself.</p><div className="row" style={{ justifyContent: 'flex-end' }}><button className="ghost-btn" onClick={onClose}>Later</button><button className="primary-btn" onClick={restart}>Restart now</button></div></>)}
      {st === 'restarting' && <p className="muted"><i className="lt-spin" /> Restarting…</p>}
      {st === 'error' && <><p style={{ color: '#ff7b72' }}>{err}</p><div className="row" style={{ justifyContent: 'flex-end' }}><a className="ghost-btn" href={info.url} target="_blank" rel="noreferrer">Open the release page</a><button className="ghost-btn" onClick={onClose}>Close</button></div></>}
    </div>
  );
}

// restarts the services and reloads this page when they answer again
async function restartAndReload(setSt) {
  setSt('restarting');
  try { await C.updateRestart(); } catch { /* the services may already be going down */ }
  const t0 = Date.now(); let down = false;
  const tick = async () => {
    try { const r = await fetch('/api/version', { cache: 'no-store' }); if (r.status >= 500) throw new Error('down'); if (down || Date.now() - t0 > 12000) return location.reload(); }
    catch { down = true; }
    if (Date.now() - t0 > 90000) return location.reload();
    setTimeout(tick, 1000);
  };
  setTimeout(tick, 2500);
}

function UpdateDialog({ info, onClose }) {
  const [st, setSt] = useState('ask');
  const [res, setRes] = useState(null);
  const [err, setErr] = useState('');
  const go = async () => {
    setSt('working');
    try { const r = await C.updateApply(); if (r.ok) { setRes(r); setSt('done'); } else { setErr(r.error || 'The update failed.'); setSt('error'); } }
    catch (e) { setErr(e.message); setSt('error'); }
  };
  const restart = () => restartAndReload(setSt);
  const cm = info.commits || [];
  return (
    <div className="confirm">
      <h3>{st === 'done' ? 'Updated' : 'Update Immersa'}</h3>
      {st === 'ask' && <>
        <p className="muted">{info.behind} new change{info.behind === 1 ? '' : 's'} on GitHub. Your projects, chats and keys stay untouched.</p>
        {cm.length > 0 && <ul className="upd-list">{cm.map(x => <li key={x.sha}><code>{x.sha}</code> {x.title}</li>)}{info.behind > cm.length && <li className="muted">and {info.behind - cm.length} more…</li>}</ul>}
        {info.mode === 'reset' && <p className="muted small">The online history was rewritten. Your current state is saved first as a backup branch, so nothing is lost.</p>}
        <div className="row" style={{ justifyContent: 'flex-end' }}>
          <button className="ghost-btn" onClick={onClose}>Later</button>
          <button className="primary-btn" onClick={go}>Update now</button>
        </div>
      </>}
      {st === 'working' && <p className="muted"><i className="lt-spin" /> Updating…</p>}
      {st === 'done' && res && <>
        <p className="muted">{res.from} → {res.to} · {res.files} file{res.files === 1 ? '' : 's'} changed.</p>
        {res.pip && res.pip !== true && <p className="muted small" style={{ color: '#ff9f0a' }}>The Python packages could not be updated automatically. Run install.bat once. ({String(res.pip).slice(0, 160)})</p>}
        {res.backup && <p className="muted small">Your previous state is saved as the branch “{res.backup}”.</p>}
        {res.fullRestart
          ? <><p className="muted">This update changes the starter. Close the Immersa window and run <b>start.bat</b> to finish.</p><div className="row" style={{ justifyContent: 'flex-end' }}><button className="primary-btn" onClick={onClose}>OK</button></div></>
          : <><p className="muted">Restart Immersa to use the new version. It takes a few seconds and this page reloads by itself.</p><div className="row" style={{ justifyContent: 'flex-end' }}><button className="ghost-btn" onClick={onClose}>Later</button><button className="primary-btn" onClick={restart}>Restart now</button></div></>}
      </>}
      {st === 'restarting' && <p className="muted"><i className="lt-spin" /> Restarting…</p>}
      {st === 'error' && <>
        <p className="muted" style={{ color: '#ff7b72' }}>{err}</p>
        <div className="row" style={{ justifyContent: 'flex-end' }}><button className="primary-btn" onClick={onClose}>Close</button></div>
      </>}
    </div>
  );
}

// Version under the logo. At start Immersa compares itself with GitHub: a blue button offers the update
// (opened once per launch on its own); without Git it falls back to the "newer tag" link.
function Version() {
  const [v, setV] = useState(null);
  const [u, setU] = useState(null);
  const { setModal, closeModal, modal } = useUi();
  const mref = useRef(null);
  mref.current = modal;
  useEffect(() => {
    C.versionInfo().then(i => {
      setV(i);
      if (i.update && i.download && !sessionStorage.getItem('immersa-upd-asked')) {  // the installed program: offer the new installer once per launch
        sessionStorage.setItem('immersa-upd-asked', '1');
        setTimeout(() => { if (!mref.current) setModal(<InstallerDialog info={i} onClose={closeModal} />); }, 3500);
      }
    }).catch(() => {});
    C.updateInfo().then(i => {
      setU(i);
      if (i.canUpdate && !sessionStorage.getItem('immersa-upd-asked')) {
        sessionStorage.setItem('immersa-upd-asked', '1');
        setTimeout(() => { if (!mref.current) setModal(<UpdateDialog info={i} onClose={closeModal} />); }, 3500);
      }
    }).catch(() => {});
  }, []);
  if (!v) return null;
  if (u?.canUpdate) return <button className="ver-upd" onClick={() => setModal(<UpdateDialog info={u} onClose={closeModal} />)} title="A new version is on GitHub: see what changed and update">Update available · {u.behind} new</button>;
  if (v.update && v.download) return <button className="ver-upd" onClick={() => setModal(<InstallerDialog info={v} onClose={closeModal} />)} title="A newer installer is on GitHub: see what changed and update">Update available · {v.latest}</button>;
  return v.update
    ? <a className="ver-upd" href={v.url} target="_blank" rel="noreferrer" title={'Immersa ' + v.latest + ' is out — open the release page'}>Update available · {v.latest}</a>
    : <span className="ver" title="Immersa version">v{v.version}</span>;
}

function Shell() {
  const fitRef = useRef(() => {});
  const { toast, setModal, closeModal, setSelectedId, setTrace } = useUi();
  useWarningToasts();
  useCoreEvents('project', 'world');
  const [booted, setBooted] = useState(false);

  useEffect(() => {
    const offs = [
      C.on('needPin', () => { window.__splash?.(); setModal(<PinModal onDone={() => { closeModal(); boot(); }} />); }),
      C.on('error', e => toast('Error', e.message, '#ff7b72')),
      C.on('askKey', ({ name, why }) => setModal(<AppSettings tab="keys" focus={name} why={why} onRoot={() => setModal(<Settings />)} />)),
      C.on('alert', a => toast(a.level === 'ok' ? 'Back to normal' : 'Server alert', a.text, a.level === 'ok' ? '#3fb950' : '#ff9f0a')),
      // window version (no console): show the headset address once on the very first start
      C.on('info', i => { try { if (window.pywebview && i.rootChosen && i.pin && !localStorage.getItem('immersa-hs-shown')) { localStorage.setItem('immersa-hs-shown', '1'); setTimeout(() => setModal(<HeadsetModal />), 900); } } catch { /* storage blocked */ } }),
      C.on('info', i => { if (!i.rootChosen && i.pin && !sessionStorage.getItem('vrsb-asked-root')) { sessionStorage.setItem('vrsb-asked-root', '1'); setTimeout(() => setModal(<Settings first />), 600); } }),
      C.on('project', (p, switched) => {
        document.title = `${p.title} — Immersa`;
        if (switched) { setSelectedId(null); setTrace(null); if (p.board.cards.length) setTimeout(() => fitRef.current(), 60); }
        if (p.missing && !sessionStorage.getItem('vrsb-miss-' + p.id)) {
          sessionStorage.setItem('vrsb-miss-' + p.id, '1');
          toast('Project folder not found', `${p.workDirAbs}\nIf you moved it, pick its new location in Settings.`, '#ff7b72', () => setModal(<Settings />));
        }
      }),
    ];
    const boot = () => C.start().then(() => { setBooted(true); requestAnimationFrame(() => window.__splash?.('#brand .brand-logo')); })
      .catch(e => { window.__splash?.(); if (e.message !== 'PIN required') toast('Server unavailable', e.message, '#ff7b72'); });
    boot();
    return () => offs.forEach(f => f());
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const gl = state.world === 'servers' || state.world === 'optimize';
  const w = state.project || !booted || gl ? state.world : 'hub';
  const View = { logic: LogicView, devops: DevopsView, code: CodeView, servers: ServersView, optimize: OptimizeView }[w];
  return (
    <div className="pc" data-world={w}>
      <TopBar />
      <div className="hexbg" />
      {w === 'hub' && <WorldStage world="hub" className="full">{booted && <HubView openRootSettings={() => setModal(<Settings />)} />}</WorldStage>}
      {w === 'arch' && <WorldStage world="arch" className="full"><div className="world-cap"><span className="wstep">1</span><b>Architecture</b><span>What the system is made of · click a card for details · ask Claude in the chat to change anything</span><RebuildArch /></div><Graph fitRef={fitRef} />{booted && <ArchInspector fit={() => fitRef.current()} />}</WorldStage>}
      {View && <WorldStage world={w} className="full">{booted && <View />}</WorldStage>}
      {booted && w !== 'hub' && state.project && <><ChatPanel dock /><ChatFab /></>}
    </div>
  );
}

/** Инспектор архитектуры: один лист справа — компонент, риски или карта запросов. */
function RebuildArch() {
  const { toast } = useUi();
  useCoreEvents('busy', 'project');
  const st = C.state;
  if (!st.project || !st.project.codeFiles) return null;
  const go = () => {
    if (!confirm('Rebuild the architecture from the code?\n\nThe script rescans the project and Claude re-describes it. The current cards, their positions and descriptions will be replaced.')) return;
    C.runTask('analyze').catch(e => toast('Error', e.message, '#ff7b72'));
  };
  return <button className="ghost-btn rb-arch" disabled={!!st.busy} onClick={go} title="Read the code again and rebuild the architecture">↻ Rebuild architecture</button>;
}

function ArchInspector({ fit }) {
  useCoreEvents('project', 'boardLocal');
  const { selectedId, setSelectedId } = useUi();
  const [tab, setTab] = useState(null);
  useEffect(() => { if (selectedId) setTab('card'); C.setFocusCard(selectedId); }, [selectedId]);
  const b = C.board(), open = tab && (tab !== 'card' || selectedId);
  const close = () => { setTab(null); setSelectedId(null); };
  return (
    <>
      <div className="arch-pills">
        <button className="pill" onClick={fit} title="Fit the whole map">⤢</button>
        {b.cards.length > 1 && <button className="pill" onClick={() => C.emit('arrange')} title="Arrange the cards neatly by their links — fewer crossing arrows">▦ Arrange</button>}
        {!!b.warnings.length && <button className={'pill warn' + (tab === 'risks' ? ' on' : '')} onClick={() => setTab(t => t === 'risks' ? null : 'risks')}><Ico n="alert" size={13} /> Risks · {b.warnings.length}</button>}
        {C.isTests() && !!b.cards.length && <button className={'pill' + (tab === 'testrun' ? ' on' : '')} onClick={() => setTab(t => t === 'testrun' ? null : 'testrun')}>Test run · {C.testRun().list.length}</button>}
        {!!b.endpoints.length && <button className={'pill' + (tab === 'api' ? ' on' : '')} onClick={() => setTab(t => t === 'api' ? null : 'api')}>Requests · {b.endpoints.length}</button>}
      </div>
      <div className={'inspector' + (open ? ' open' : '')}>
        <div className="sh-head">
          <div className="seg mini">
            <button className={tab === 'card' ? 'on' : ''} disabled={!selectedId} onClick={() => setTab('card')}>Component</button>
            <button className={tab === 'risks' ? 'on' : ''} onClick={() => setTab('risks')}>Risks</button>
            {C.isWeb() && <button className={tab === 'api' ? 'on' : ''} onClick={() => setTab('api')}>Requests</button>}
            {C.isTests() && <button className={tab === 'testrun' ? 'on' : ''} onClick={() => setTab('testrun')}>Test run</button>}
          </div>
          <button className="ghost" onClick={close}>✕</button>
        </div>
        <div className="insp-body" key={tab}>
          <Bare>{tab === 'card' ? <DetailsPanel /> : tab === 'risks' ? <WarningsPanel /> : tab === 'api' ? <EndpointsPanel /> : tab === 'testrun' ? <TestRunPanel /> : null}</Bare>
        </div>
      </div>
    </>
  );
}

function ChatFab() {
  useCoreEvents('chatOpen', 'busy', 'unread', 'project');
  if (state.chatOpen) return null;
  const pl = C.plan();
  return (
    <div className="chat-fab-wrap">
      <button className={'chat-fab' + (state.busy ? ' busy' : '') + (pl ? ' plan' : '')} onClick={() => C.setChatOpen(true)} title="Claude">
        <span className="fab-orb" />{pl ? 'Plan waiting' : state.busy ? state.busy.title : 'Claude'}
        {!!state.unread && <b className="fab-badge">{state.unread}</b>}
      </button>
      <StopBtn small />
    </div>
  );
}

// How to open Immersa in the VR headset: the address (this PC in the local network) and the PIN. With the window version of the
// app there is no console that prints them, so they live here.
function HeadsetModal() {
  const { closeModal } = useUi();
  const [info, setInfo] = useState(state.info);
  useEffect(() => { C.api('/api/info').then(setInfo).catch(() => {}); }, []);
  const ips = info?.ips || [], port = info?.httpPort || 8080, sport = info?.httpsPort || 8443;
  const urls = ips.map(ip => `https://${ip}:${sport}`);
  const copy = (t, e) => { navigator.clipboard.writeText(t); const b = e.currentTarget, o = b.textContent; b.textContent = 'Copied ✓'; setTimeout(() => { b.textContent = o; }, 1400); };
  return (
    <>
      <h3 style={{ marginTop: 0 }}>Open Immersa in the VR headset</h3>
      <p className="muted" style={{ marginTop: 0 }}>Put the headset on the same Wi-Fi as this PC, open its browser and type the address below (HTTPS, port {sport}). The browser warns about the certificate once: choose “Advanced” → “Continue”. Then enter the PIN.</p>
      {urls.length ? urls.map(u => (
        <div key={u} className="row" style={{ alignItems: 'center', gap: 8, margin: '8px 0' }}>
          <code className="hs-url" style={{ flex: 1, fontSize: 18, padding: '9px 12px', background: '#0a0e14', borderRadius: 10 }}>{u}</code>
          <button onClick={e => copy(u, e)}>Copy</button>
        </div>
      )) : <p className="muted">No network address found. Connect this PC to Wi-Fi or a cable and open this window again.</p>}
      <div style={{ margin: '14px 0 4px', color: 'var(--mut, #8b949e)', fontSize: 13 }}>PIN</div>
      <div className="row" style={{ alignItems: 'center', gap: 8 }}>
        <code style={{ flex: 1, fontSize: 30, letterSpacing: 8, textAlign: 'center', padding: '8px 12px', background: '#0a0e14', borderRadius: 10 }}>{info?.pin || '——'}</code>
        {info?.pin && <button onClick={e => copy(info.pin, e)}>Copy</button>}
      </div>
      <p className="muted" style={{ fontSize: 13, marginBottom: 6 }}>
        If the page does not open: the first time Windows may ask to allow Immersa in the firewall (choose “Private networks”), or run the installer with “requirements” ticked (it opens ports {port} and {sport}).
        VR mode needs the secure (https) address. If the page does not open, check that port {sport} is allowed: the installer with “requirements” ticked opens it ({port} and {sport}).
      </p>
      <div className="row"><button className="pri" onClick={closeModal}>Done</button></div>
    </>
  );
}

function TopBar() {
  useCoreEvents('project', 'busy', 'connection', 'world', 'rec');
  const { toast, setModal } = useUi();
  const [stt, setStt] = useState(false);
  const mic = async () => {
    try {
      if (!C.recording()) {
        const need = C.missingKey('voice');
        if (need) { C.askKey(need.name, 'Voice input needs this key. Paste it once — it works right away, no restart.'); return; }
        await C.startRec(); return;
      }
      const { b64, seconds } = C.stopRec(); if (seconds < 0.6) return;
      setStt(true); C.setChatOpen(true);
      await C.sendChat({ audio: b64 });
    } catch (e) {
      if (/gemini|settings → keys/i.test(e.message)) { const k = (state.keys || []).find(x => x.feature === 'voice'); if (k) { C.askKey(k.name, 'Voice input needs this key. Paste it once — it works right away, no restart.'); return; } }
      toast('Microphone', e.message, '#ff7b72');
    }
    finally { setStt(false); }
  };
  useEffect(() => {
    const k = e => { if (e.key === 'Escape' && e.shiftKey && state.busy) C.stopClaude(); };
    addEventListener('keydown', k); return () => removeEventListener('keydown', k);
  }, []);
  return (
    <div id="top">
      <span id="brand" onClick={() => C.setWorld('hub')} title="Home"><img className="brand-logo" src="/logo.svg" alt="" />Immersa</span>
      <Version />
      <div id="grow" />
      <WorldNav />
      <div id="grow" />
      {state.busy && <StopBtn />}
      {state.project && state.world !== 'hub' && <KindChip />}
      {state.project && state.world !== 'hub' && <button className="proj-pill" onClick={() => C.setWorld('hub')} title="Switch project">{state.project.title}</button>}
      {state.project && <button className={'roundbtn' + (C.recording() ? ' rec' : '')} title="Talk to Claude" onClick={mic}>{stt ? <i className="lt-spin" /> : <Mic />}</button>}
      <ThemeBtn />
      <a href="https://drag-gamestudio.github.io/immersa/" target="_blank" rel="noreferrer" title="Immersa website on GitHub" style={{ display: 'inline-flex' }}><button className="roundbtn" tabIndex={-1} aria-label="Immersa website"><Ico n="globe" size={16} /></button></a>
      <button className="roundbtn" title="Settings" onClick={() => setModal(<AppSettings onRoot={() => setModal(<Settings />)} />)}><Gear /></button>
      <button className="roundbtn" title="Open in VR headset: address and PIN" onClick={() => setModal(<HeadsetModal />)}><Wifi /></button>
      <a href="/vr" title="Open VR"><button className="roundbtn" title="Open VR"><Visor /></button></a>
      <div id="conn" className={state.connected ? 'ok' : ''} title={state.connected ? 'Connected' : 'No connection to the server'} />
    </div>
  );
}

function PinModal({ onDone }) {
  const [pin, setPin] = useState(''), [err, setErr] = useState('');
  const go = async () => { try { await C.submitPin(pin.trim()); onDone(); } catch (e) { setErr(e.message); } };
  return (
    <>
      <img src="/logo.svg" alt="Immersa" width="48" height="48" style={{ display: 'block', margin: '0 auto 12px', borderRadius: 11 }} />
      <h3 style={{ marginTop: 0, textAlign: 'center' }}>Enter PIN</h3>
      <p className="muted">The PIN is in Immersa on your PC: the headset button (top right), or in the server console.</p>
      <input autoFocus inputMode="numeric" maxLength={6} value={pin} onChange={e => setPin(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') go(); }}
        style={{ width: '100%', fontSize: 22, letterSpacing: 6, textAlign: 'center' }} />
      <p style={{ color: '#ff7b72' }}>{err}</p>
      <button className="pri" style={{ width: '100%' }} onClick={go}>Sign in</button>
    </>
  );
}

function Settings({ first }) {
  const { closeModal, toast } = useUi();
  const info = state.info || {};
  const [cur, setCur] = useState(info.rootChosen ? info.projectsRoot : info.suggestedRoot);
  const [list, setList] = useState(null);
  const [pending, setPending] = useState(false);
  const [move, setMove] = useState(!info.rootChosen);
  const [newName, setNewName] = useState('');
  const [busy, setBusy] = useState(false);
  const join = (a, n) => a.replace(/[\\/]$/, '') + (a.includes('\\') ? '\\' : '/') + n;
  const go = async dir => {
    try { const r = await C.listDirs(dir); setCur(r.path); setList(r); setPending(false); }
    catch { try { setList(await C.listDirs()); setPending(true); } catch (e) { toast('Folders', e.message, '#ff7b72'); } }
  };
  useEffect(() => { go(cur); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const ok = async () => {
    setBusy(true);
    try {
      const r = await C.saveSettings(cur, move);
      closeModal();
      state.info = await C.api('/api/info'); C.emit('info', state.info);
      toast('Projects folder', r.projectsRoot + (r.moved.length ? `\nLinked/moved: ${r.moved.join(', ')}` : ''), '#3fb950');
      if (r.failed.length) toast('Could not move', r.failed.join('\n') + '\nClose apps that hold these folders (VS Code, Docker) and try again.', '#ff7b72');
      C.reloadProject();
    } catch (e) { setBusy(false); toast('Projects folder', e.message, '#ff7b72'); }
  };
  return (
    <>
      <h3 style={{ marginTop: 0 }}>Projects folder</h3>
      <p className="muted">{first ? 'Choose where projects live. ' : ''}Each project is its own folder inside, with its own version history (Git).</p>
      <div className="crumb">{cur}{pending ? '  (will be created)' : ''}</div>
      <div className="row" style={{ marginTop: 8 }}>
        <button disabled={!list?.parent || pending} onClick={() => go(list.parent)}><Ico n="up" size={13} /> Up</button>
        {list?.drives.map(d => <button key={d} onClick={() => go(d)}>{d}</button>)}
        {list && <button onClick={() => go(list.home)}><Home /></button>}
        <span style={{ flex: 1 }} />
        <input placeholder="New folder" style={{ width: 150 }} value={newName} onChange={e => setNewName(e.target.value)} />
        <button onClick={() => { if (!newName.trim()) return; setCur(join(cur, newName.trim())); setPending(true); setNewName(''); }}>＋</button>
      </div>
      <div className="dirs">
        {list && !pending && (list.dirs.length ? list.dirs.map(d => <div key={d} className="dir" onClick={() => go(join(list.path, d))}>{d}</div>) : <div className="dir muted">empty</div>)}
      </div>
      <label className="row" style={{ margin: '6px 0' }}><input type="checkbox" checked={move} onChange={e => setMove(e.target.checked)} /> Move existing projects there (code, history and chat included)</label>
      <div className="row" style={{ marginTop: 10 }}>
        <button className="pri" disabled={busy} onClick={ok}>{busy ? <><i className="lt-spin" />{' Moving…'}</> : 'Use this folder'}</button>
        <button onClick={closeModal}>{first ? 'Later' : 'Cancel'}</button>
      </div>
    </>
  );
}

// What this code is (web app, bot, script, library...). Guessed from the folder until the architecture says it; the person can correct it.
function KindChip() {
  useCoreEvents('project');
  const p = state.project; if (!p) return null;
  const k = p.kind || '';
  const why = p.kindSource === 'guess' ? 'Guessed from the folder: ' + (p.kindReason || '') + '. Pick another if it is wrong.' : p.kindSource === 'board' ? 'What this code is. Web-only tabs (DevOps, Servers) are shown for web apps.' : 'Not known yet: it is set when the architecture is built.';
  return (
    <select className="kind-chip" value={k} title={why} onChange={e => C.setKind(e.target.value)} aria-label="Kind of project">
      {!k && <option value="">Kind: not set</option>}
      {Object.entries(C.KINDS).map(([id, t]) => <option key={id} value={id}>{t}</option>)}
    </select>
  );
}

function ThemeBtn() {
  const [m, setM] = useState(themeMode());
  useEffect(() => { const f = () => setM(themeMode()); window.addEventListener('immersa-theme', f); return () => window.removeEventListener('immersa-theme', f); }, []);
  const label = { auto: 'Theme: follows your system', light: 'Theme: light', dark: 'Theme: dark' }[m];
  return <button className="roundbtn theme-btn" title={label + ' (click to change)'} aria-label={label} onClick={() => setTheme(nextTheme(m))}><Ico n={{ auto: 'auto', light: 'sun', dark: 'moon' }[m]} size={17} /></button>;
}
