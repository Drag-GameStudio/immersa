// DevOps: server stats and the container architecture (what runs where, ports, start/stop/restart, logs, test requests).
import { useEffect, useMemo, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Loader, useUi } from './ui.jsx';

const gb = b => (b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB');
const dur = s => { const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`; };
const lvl = p => (p >= 90 ? 'bad' : p >= 70 ? 'warn' : 'ok');

function Meter({ label, pct, text }) {
  const v = Math.max(0, Math.min(100, pct || 0));
  return (
    <div className="st-meter">
      <div className="st-l"><span>{label}</span><b>{text}</b></div>
      <div className={'st-bar ' + lvl(v)}><i style={{ width: v + '%' }} /></div>
    </div>
  );
}

function CleanDialog({ onDone }) {
  const { closeModal, toast } = useUi();
  const [plan, setPlan] = useState(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  useEffect(() => { C.serverCleanup(true).then(setPlan).catch(x => setErr(x.message)); }, []);
  const go = () => { setBusy(true); C.serverCleanup(false).then(r => { toast('Space freed', `${plan ? gb(plan.total) : ''} of old images removed.${r.disk ? ` Disk: ${gb(r.disk.used)} of ${gb(r.disk.total)}.` : ''}`, 'var(--ok)'); closeModal(); onDone(); }).catch(x => { setErr(x.message); setBusy(false); }); };
  return (
    <>
      <h3 style={{ marginTop: 0 }}>Free up space on the server</h3>
      {!plan && !err && <p className="muted">Looking for Docker images that nothing uses…</p>}
      {err && <p className="hs-err">{err}</p>}
      {plan && (
        <>
          <p className="muted small">Removed: Docker images that no container uses{plan.cache ? ' and the build cache' : ''}. Kept: everything that runs now and the previous version of every app, so “roll back” keeps working. Data volumes and databases are never touched.</p>
          {plan.images.length ? (
            <>
              <div className="small"><b>{plan.images.length}</b> image(s), about <b>{gb(plan.total)}</b>:</div>
              <ul className="small ar-clean">{plan.images.slice(0, 8).map((i, k) => <li key={k}>{i.name} <span className="muted">{gb(i.size)}</span></li>)}{plan.images.length > 8 && <li className="muted">… and {plan.images.length - 8} more</li>}</ul>
            </>
          ) : <p className="small">No unused images — nothing to remove{plan.cache ? ', only the build cache' : ''}.</p>}
        </>
      )}
      <div className="row"><button className="primary-btn" disabled={!plan || busy} onClick={go}>{busy ? <><i className="lt-spin" />{' Cleaning…'}</> : 'Free up space'}</button><button onClick={closeModal}>Cancel</button></div>
    </>
  );
}

export function ServerStats() {
  const { setModal, toast } = useUi();
  const [al, setAl] = useState(true);
  useEffect(() => { if (C.state.project?.id) C.deploySettings().then(r => setAl(r.alerts !== false)).catch(() => {}); }, [C.state.project?.id]);
  const toggleAl = v => { setAl(v); C.setDeploySettings({ alerts: v }).catch(x => toast('Error', x.message, 'var(--bad)')); };
  const [s, setS] = useState(null), [e, setE] = useState(''), [busy, setBusy] = useState(false);
  const none = useRef(false); // no server selected yet — nothing to poll
  const load = () => { setBusy(true); C.serverStats().then(d => { none.current = false; setS(d); setE(''); }).catch(x => { none.current = /No server is selected/i.test(x.message); setE(x.message); }).finally(() => setBusy(false)); };
  useEffect(() => { load(); const t = setInterval(() => !document.hidden && !none.current && load(), 15000); return () => clearInterval(t); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!s && /No server is selected/i.test(e)) return null;
  if (!s && !e) return <div className="hs-panel"><Loader small text="Reading the server" /></div>;
  const mem = s?.mem, disk = s?.disk, swap = s?.swap;
  const memPct = mem ? (mem.used / mem.total) * 100 : 0, diskPct = disk ? (disk.used / disk.total) * 100 : 0;
  return (
    <div className="hs-panel st-panel">
      <div className="sv-head"><h3>Server load</h3>
        {s?.uptime != null && <span className="muted small">up {dur(s.uptime)}</span>}
        {s?.load && <span className="muted small">load {s.load.join(' · ')} on {s.cpus} vCPU</span>}
        <span style={{ flex: 1 }} />
        <label className="small muted ar-alert" title="A message in the chat and a pop-up when a container stops, memory goes over 85% or the disk over 90%"><input type="checkbox" checked={al} onChange={ev => toggleAl(ev.target.checked)} /> Alert me</label>
        <button className="mini" onClick={() => setModal(<CleanDialog onDone={load} />)}>Free up space</button>
        <button className="mini" disabled={busy} onClick={load}>{busy ? <i className="lt-spin" /> : 'Refresh'}</button></div>
      {e && !s && <div className="hs-err small">{e}</div>}
      {s && (
        <div className="st-grid">
          <Meter label="CPU" pct={s.cpuPct} text={s.cpuPct != null ? s.cpuPct + ' %' : '—'} />
          {mem && <Meter label="Memory" pct={memPct} text={`${gb(mem.used)} of ${gb(mem.total)}`} />}
          {disk && <Meter label="Disk" pct={diskPct} text={`${gb(disk.used)} of ${gb(disk.total)}`} />}
          {swap && swap.total > 0 && <Meter label="Swap" pct={(swap.used / swap.total) * 100} text={`${gb(swap.used)} of ${gb(swap.total)}`} />}
        </div>
      )}
      {s && (memPct >= 85 || diskPct >= 85) && (
        <div className="hs-fix small">{memPct >= 85 ? 'Memory is almost full — the server may start killing containers. Stop something you do not need or move to a bigger server. ' : ''}{diskPct >= 85 ? 'Disk is almost full — old Docker images can be removed (see the Docker numbers below).' : ''}</div>
      )}
      {s?.docker?.length > 0 && (
        <div className="muted small st-docker">Docker: {s.docker.map(d => `${d.type} ${d.size}${d.reclaimable && !/^0B/.test(d.reclaimable) ? ` (${d.reclaimable} reclaimable)` : ''}`).join(' · ')}</div>
      )}
    </div>
  );
}

// ---------- layout ----------
const NW = 196, NH = 102, GX = 70, GY = 22;
function layout(data) {
  const nodes = data.nodes, ids = nodes.map(n => n.id);
  const out = new Map(ids.map(i => [i, []]));
  for (const e of data.edges) if (out.has(e.from) && out.has(e.to)) out.get(e.from).push(e.to);
  const layer = new Map();
  const roots = [data.entry, ...nodes.filter(n => n.public).map(n => n.id)].filter(Boolean);
  let q = [...new Set(roots)];
  q.forEach(r => layer.set(r, 0));
  while (q.length) {
    const nx = [];
    for (const a of q) for (const b of out.get(a) || []) if (!layer.has(b) || layer.get(b) < layer.get(a) + 1) { if ((layer.get(a) + 1) < 6) { layer.set(b, layer.get(a) + 1); nx.push(b); } }
    q = nx;
  }
  const maxL = Math.max(0, ...layer.values());
  for (const n of nodes) if (!layer.has(n.id)) layer.set(n.id, n.kind === 'tools' || n.kind === 'assets' ? maxL + 1 : Math.max(1, maxL));
  const cols = new Map();
  for (const n of nodes) { const l = layer.get(n.id); if (!cols.has(l)) cols.set(l, []); cols.get(l).push(n.id); }
  const keys = [...cols.keys()].sort((a, b) => a - b);
  // order inside the columns by the average place of the neighbours — fewer crossing arrows
  const idx = new Map();
  keys.forEach(k => cols.get(k).forEach((id, i) => idx.set(id, i)));
  const nb = new Map(ids.map(i => [i, []]));
  for (const e of data.edges) if (nb.has(e.from) && nb.has(e.to)) { nb.get(e.from).push(e.to); nb.get(e.to).push(e.from); }
  for (let pass = 0; pass < 4; pass++) {
    for (const k of (pass % 2 ? [...keys].reverse() : keys)) {
      const bc = id => { const a = nb.get(id).filter(x => layer.get(x) !== layer.get(id)); return a.length ? a.reduce((t, x) => t + idx.get(x), 0) / a.length : idx.get(id); };
      cols.get(k).sort((a, b) => bc(a) - bc(b) || idx.get(a) - idx.get(b)).forEach((id, i) => idx.set(id, i));
    }
  }
  const rows = Math.max(...[...cols.values()].map(c => c.length), data.notDeployed?.length || 0, 1);
  const pos = {};
  keys.forEach((k, ci) => cols.get(k).forEach((id, ri) => {
    const n = cols.get(k).length;
    pos[id] = { x: ci * (NW + GX), y: ((rows - n) / 2 + ri) * (NH + GY) };
  }));
  const planned = (data.notDeployed || []).map((c, i) => ({ ...c, x: keys.length * (NW + GX), y: i * (NH + GY) }));
  const w = (keys.length + (planned.length ? 1 : 0)) * (NW + GX) - GX, h = rows * (NH + GY) - GY;
  return { pos, planned, w, h };
}
const hostPorts = n => (n.live?.published?.length ? n.live.published.map(x => String(x).split('→')[0]) : (n.ports || []).map(String));
const STATE_CLS = n => {
  const l = n.live; if (!l) return 'idle';
  if (l.state === 'running') return l.health === 'unhealthy' ? 'bad' : l.health === 'starting' ? 'warn' : 'ok';
  return l.state === 'missing' ? 'bad' : l.state === 'restarting' ? 'warn' : 'off';
};
const KIND_LABEL = { database: 'database', hosting: 'proxy', assets: 'storage', tools: 'tool', frontend: 'frontend', backend: 'backend', other: 'service' };

function Edges({ lay, data }) {
  return (
    <svg className="ar-edges" width={lay.w} height={lay.h}>
      <defs><marker id="ar-arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L8 4L0 8z" fill="currentColor" /></marker></defs>
      {data.edges.map((e, i) => {
        const a = lay.pos[e.from], b = lay.pos[e.to]; if (!a || !b) return null;
        const fwd = b.x > a.x, x1 = a.x + (fwd ? NW : 0), x2 = b.x + (fwd ? 0 : NW), y1 = a.y + NH / 2, y2 = b.y + NH / 2, mx = (x1 + x2) / 2;
        return <path key={i} className={'ar-e k-' + e.kind} d={a.x === b.x ? `M${a.x + NW / 2},${a.y + NH} C${a.x + NW / 2 + 60},${a.y + NH + 20} ${b.x + NW / 2 + 60},${b.y - 20} ${b.x + NW / 2},${b.y}` : `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} markerEnd="url(#ar-arr)" />;
      })}
    </svg>
  );
}

function Detail({ n, reload, busyApp, setBusyApp }) {
  const { toast } = useUi();
  const [log, setLog] = useState(null), [logBusy, setLogBusy] = useState(false);
  const ref = useRef(null);
  useEffect(() => { setLog(null); }, [n.id]);
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight; }, [log]);
  const act = a => { setBusyApp(a); C.appAction(a, n.id).then(r => toast('Done', r.message, 'var(--ok)')).catch(e => toast('Error', e.message, 'var(--bad)')).finally(() => { setBusyApp(''); reload(); }); };
  const logs = () => { setLogBusy(true); C.deployLogs(n.id, 150).then(r => setLog(r.log || '(empty)')).catch(e => setLog('Error: ' + e.message)).finally(() => setLogBusy(false)); };
  const l = n.live, ports = [...new Set(hostPorts(n))];
  return (
    <div className="ar-detail">
      <div className="row">
        <b>{n.label}</b><span className="muted small">{n.id} · {n.image || 'image'}</span>
        <span style={{ flex: 1 }} />
        <button className="mini" disabled={!!busyApp} onClick={() => act('start')}>{busyApp === 'start' ? <i className="lt-spin" /> : 'Start'}</button>
        <button className="mini" disabled={!!busyApp} onClick={() => act('stop')}>{busyApp === 'stop' ? <i className="lt-spin" /> : 'Stop'}</button>
        <button className="mini" disabled={!!busyApp} onClick={() => act('restart')}>{busyApp === 'restart' ? <i className="lt-spin" /> : 'Restart'}</button>
        <button className="mini" disabled={logBusy} onClick={logs}>{logBusy ? <i className="lt-spin" /> : log == null ? 'Logs' : 'Refresh logs'}</button>
      </div>
      <div className="small muted ar-facts">
        {l?.status && <span>{l.status}</span>}
        {ports.length > 0 && <span>ports: {ports.join(', ')}</span>}
        {!ports.length && <span>not reachable from outside (internal only)</span>}
        {l?.cpu && <span>CPU {l.cpu}</span>}{l?.mem && <span>memory {l.mem.split('/')[0].trim()}</span>}
        {n.volumes?.length > 0 && <span>data: {n.volumes.join(', ')}</span>}
        {n.card && <span>architecture card: {n.label}</span>}
        {n.modules?.length > 0 && <span title={n.modules.map(m => m.name + ' — ' + m.proof).join('\n')}>inside (found in the code): {n.modules.map(m => m.name).join(', ')}</span>}
      </div>
      {log != null && <pre className="hs-log" ref={ref}>{log}</pre>}
    </div>
  );
}

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'];
function Tester({ data }) {
  const { toast } = useUi();
  const [method, setMethod] = useState('GET'), [path, setPath] = useState('/'), [body, setBody] = useState(''), [auth, setAuth] = useState('');
  const [res, setRes] = useState(null), [busy, setBusy] = useState(false);
  const eps = data.endpoints || [];
  const pick = i => { const e = eps[+i]; if (!e) return; setMethod(e.method); setPath(e.path); };
  const send = () => {
    setBusy(true); setRes(null);
    const headers = {}; if (auth.trim()) headers.Authorization = /^(bearer|basic) /i.test(auth.trim()) ? auth.trim() : 'Bearer ' + auth.trim();
    if (body.trim() && method !== 'GET') headers['Content-Type'] = 'application/json';
    C.probe({ method, path, body: method === 'GET' ? undefined : body || undefined, headers }).then(setRes).catch(e => toast('Error', e.message, 'var(--bad)')).finally(() => setBusy(false));
  };
  let shown = res?.body || '';
  try { if (shown && /json/i.test(res?.headers?.['content-type'] || '')) shown = JSON.stringify(JSON.parse(shown), null, 2); } catch { /* not JSON or cut */ }
  return (
    <div className="ar-test">
      <div className="row"><b>Test request</b><span className="muted small">sent from this PC to the public address — the real route</span></div>
      <div className="row ar-treq">
        {eps.length > 0 && <select defaultValue="" onChange={e => pick(e.target.value)}><option value="" disabled>Pick from the API…</option>
          {eps.map((e, i) => <option key={i} value={i}>{e.method} {e.path}{e.desc ? ' — ' + e.desc.slice(0, 40) : ''}</option>)}</select>}
        <select value={method} onChange={e => setMethod(e.target.value)}>{METHODS.map(m => <option key={m}>{m}</option>)}</select>
        <input className="ar-path" value={path} onChange={e => setPath(e.target.value)} onKeyDown={e => e.key === 'Enter' && send()} placeholder="/api/health" />
        <button className="primary-btn" disabled={busy} onClick={send}>{busy ? <><i className="lt-spin" />{' Sending…'}</> : 'Send'}</button>
      </div>
      <div className="row">
        <input className="ar-auth" type="password" value={auth} onChange={e => setAuth(e.target.value)} placeholder="Token for protected requests (optional, not saved)" autoComplete="off" />
      </div>
      {method !== 'GET' && <textarea className="ar-body" rows={3} value={body} onChange={e => setBody(e.target.value)} placeholder='JSON body, e.g. {"email": "a@b.c"}' />}
      {res && (
        <div className="ar-res">
          <div className="row">
            <span className={'ar-code ' + (res.ok ? 'ok' : 'bad')}>{res.status || 'error'}</span>
            <span className="muted small">{res.ms} ms</span><span className="muted small ar-url">{res.url}</span>
          </div>
          {res.error && <div className="hs-err small">{res.error}</div>}
          {res.headers && <div className="muted small">{Object.entries(res.headers).map(([k, v]) => `${k}: ${v}`).join(' · ')}</div>}
          {shown && <pre className="hs-log">{shown}{res.truncated ? '\n… (cut)' : ''}</pre>}
        </div>
      )}
    </div>
  );
}

export function ArchPanel({ showTest = true, showArch = true }) {
  useCoreEvents('project', 'busy');
  const { toast } = useUi();
  const pid = C.state.project?.id;
  const [data, setData] = useState(null), [sel, setSel] = useState(''), [busyApp, setBusyApp] = useState(''), [e, setE] = useState('');
  const busy = C.state.busy;
  const load = (live = 1) => C.deployArch(live).then(d => { setData(d); setE(''); }).catch(x => setE(x.message));
  const reload = () => load(1);
  useEffect(() => { setData(null); setSel(''); if (!pid) return; load(0).then(() => load(1)); }, [pid]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const t = setInterval(() => !document.hidden && !busy && data?.nodes?.length && load(1), 12000); return () => clearInterval(t); }, [busy, data?.nodes?.length, pid]); // eslint-disable-line react-hooks/exhaustive-deps
  const base = useMemo(() => (data?.nodes?.length ? layout(data) : null), [data]);
  const [moved, setMoved] = useState({});
  useEffect(() => { try { setMoved(JSON.parse(localStorage.getItem('vrsb-arch-pos:' + pid) || '{}')); } catch { setMoved({}); } }, [pid]);
  const lay = useMemo(() => {
    if (!base) return null;
    const pos = { ...base.pos }; for (const id of Object.keys(pos)) if (moved[id]) pos[id] = moved[id];
    const xs = Object.values(pos), w = Math.max(base.w, ...xs.map(p => p.x + NW)), h = Math.max(base.h, ...xs.map(p => p.y + NH));
    return { ...base, pos, w, h };
  }, [base, moved]);
  const drag = useRef(null), dragged = useRef(false);
  const onDown = (ev, id) => {
    if (ev.button !== 0 || !lay) return;
    const p0 = lay.pos[id]; drag.current = { id, sx: ev.clientX, sy: ev.clientY, x: p0.x, y: p0.y }; dragged.current = false;
    const mv = e2 => {
      const d = drag.current; if (!d) return;
      const dx = e2.clientX - d.sx, dy = e2.clientY - d.sy;
      if (!dragged.current && Math.hypot(dx, dy) < 5) return;
      dragged.current = true;
      setMoved(m => ({ ...m, [d.id]: { x: Math.max(0, Math.round(d.x + dx)), y: Math.max(0, Math.round(d.y + dy)) } }));
    };
    const up = () => {
      removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
      if (dragged.current) setMoved(m => { try { localStorage.setItem('vrsb-arch-pos:' + pid, JSON.stringify(m)); } catch { /* storage full */ } return m; });
      drag.current = null;
    };
    addEventListener('pointermove', mv); addEventListener('pointerup', up);
  };
  const [chk, setChk] = useState(false);
  const verifying = chk || !!data?.verifying;
  useEffect(() => { // while Claude reads the code, look again every few seconds; stop when it is done
    if (!data?.verifying && !chk) return undefined;
    const t = setInterval(() => load(0).then(d => { if (d && !d.verifying) setChk(false); }), 4000);
    return () => clearInterval(t);
  }, [data?.verifying, chk, pid]); // eslint-disable-line react-hooks/exhaustive-deps
  const checkCode = () => { setChk(true); C.archVerify().then(r => { if (!r.started && !r.verifying) { setChk(false); toast('Nothing to check', r.note || 'No planned items.', 'var(--mut)'); } }).catch(x => { setChk(false); toast('Error', x.message, 'var(--bad)'); }); };
  const resetLayout = () => { setMoved({}); try { localStorage.removeItem('vrsb-arch-pos:' + pid); } catch { /* ignore */ } };
  const node = data?.nodes?.find(n => n.id === sel);
  const sync = () => C.archSync().then(r => toast(r.added.length ? 'Architecture updated' : 'Already in sync', r.added.length ? r.added.slice(0, 5).join(', ') : 'Every container has its card.', 'var(--ok)')).catch(x => toast('Error', x.message, 'var(--bad)'));
  return (
    <div className="hs-panel ar-panel">
      {showArch && <>
      <div className="sv-head"><h3>Architecture on the server</h3>
        <span className="muted small">containers, ports and links — the same system as the Architecture tab</span>
        <span style={{ flex: 1 }} />
        <button className="mini" disabled={!data?.nodes?.length} onClick={resetLayout} title="Put the containers in neat columns again (forgets your manual placement)">Arrange</button>
        {data?.notDeployed?.length > 0 && <button className="mini" disabled={verifying} onClick={checkCode} title="Claude reads the project's code and marks what is already done — the planned tiles go away on their own">{verifying ? <><i className="lt-spin" />{' Checking the code…'}</> : 'Check code'}</button>}
        {data?.nodes?.length > 0 && <button className="mini" onClick={sync} title="Add a card in the Architecture tab for every container that has none">Sync cards</button>}
        {data?.url && <a className="mini-link" href={data.url} target="_blank" rel="noreferrer">Open site ↗</a>}</div>
      {e && <div className="hs-err small">{e}</div>}
      {data && !data.nodes.length && <div className="muted small">No containers yet. Press Deploy above — after the first release every container appears here, with its status, ports and links.</div>}
      {lay && (
        <div className="ar-scroll">
          <div className="ar-canvas" style={{ width: lay.w, height: lay.h }}>
            <Edges lay={lay} data={data} />
            {data.nodes.map(n => {
              const p = lay.pos[n.id], cls = STATE_CLS(n), l = n.live, ports = [...new Set(hostPorts(n))];
              return (
                <button key={n.id} className={'ar-node k-' + n.kind + (sel === n.id ? ' sel' : '') + (moved[n.id] ? ' moved' : '')} style={{ left: p.x, top: p.y, width: NW, height: NH }}
                  onPointerDown={ev => onDown(ev, n.id)} onClick={() => { if (!dragged.current) setSel(sel === n.id ? '' : n.id); dragged.current = false; }}>
                  <div className="ar-top"><i className={'ar-dot ' + cls} /><b>{n.label}</b><span className="ar-kind">{KIND_LABEL[n.kind]}</span></div>
                  <div className="ar-sub">{n.id}{n.image ? ' · ' + n.image.replace('build: ', '') : ''}</div>
                  {n.modules?.length > 0 && <div className="ar-mods" title={'Inside this container (found in the code):\n' + n.modules.map(m => m.name + (m.proof ? ' — ' + m.proof : '')).join('\n')}>{n.modules.map(m => m.name).join(' · ')}</div>}
                  <div className="ar-meta">
                    {ports.length > 0 ? <span className="ar-port">:{ports.join(' :')}</span> : <span className="ar-int">internal</span>}
                    {l?.cpu && <span>{l.cpu}</span>}{l?.mem && <span>{l.mem.split('/')[0].trim()}</span>}
                    {l && l.state !== 'running' && <span className="ar-bad">{l.state}</span>}
                  </div>
                </button>
              );
            })}
            {lay.planned.map(c => (
              <div key={c.id} className={'ar-node planned' + (c.partial ? ' partial' : '')} style={{ left: c.x, top: c.y, width: NW, height: NH }} title={(c.why || 'Nothing for it in the code yet') + '. When the code has it, this tile goes away on its own.' + (data.scan?.files != null ? `\nLooked through ${data.scan.files} files in “${data.scan.dir || '?'}”.` : '')}>
                <div className="ar-top"><i className="ar-dot idle" /><b>{c.name}</b><span className="ar-kind">{c.partial ? 'partly' : 'planned'}</span></div>
                <div className="ar-sub">{verifying ? 'checking the code…' : c.partial ? c.why.replace('Partly there: ', '') : 'not in the code yet'}</div>
              </div>
            ))}
          </div>
        </div>
      )}
      {node && <Detail n={node} reload={reload} busyApp={busyApp} setBusyApp={setBusyApp} />}
      </>}
      {showTest && data?.nodes?.length > 0 && <Tester data={data} />}
    </div>
  );
}
