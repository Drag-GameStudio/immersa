// Server optimization: live numbers of a server + the wizard "scan → choose what to share → allow apps → watch it happen".
// The wizard only asks Claude to change an app after the user ticks that app. A backup is always taken first.
import { useEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import { Ico } from './icons.jsx';
import { Loader, useUi } from './ui.jsx';

const pct = (a, b) => (b ? Math.min(100, Math.round((a / b) * 100)) : 0);
const gb = mb => (mb >= 1024 ? (mb / 1024).toFixed(1) + ' GB' : Math.round(mb) + ' MB');
const err = toast => e => toast('Error', e.message, '#ff7b72');

function Bar({ label, used, total }) {
  const p = pct(used, total);
  return (
    <div className="op-bar" title={`${gb(used)} of ${gb(total)}`}>
      <span className="small">{label}</span>
      <div className={'op-track' + (p > 85 ? ' hot' : p > 65 ? ' warm' : '')}><div style={{ width: p + '%' }} /></div>
      <span className="muted small">{gb(used)} / {gb(total)}</span>
    </div>
  );
}

export function useScan(sid, enabled = true) {
  const [d, setD] = useState(null), [e, setE] = useState(''), [busy, setBusy] = useState(false);
  const load = () => { if (!sid) return Promise.resolve(); setBusy(true); return C.optScan(sid).then(x => { setD(x); setE(''); }).catch(x => setE(x.message)).finally(() => setBusy(false)); };
  useEffect(() => { setD(null); setE(''); if (enabled && sid) load(); }, [sid, enabled]); // eslint-disable-line react-hooks/exhaustive-deps
  return { d, e, busy, load };
}

/** The live block inside a server card of the Servers world. */
export function HostLive({ h }) {
  const { d, e, busy, load } = useScan(h.id, h.status === 'ready');
  const { toast } = useUi();
  if (h.status !== 'ready') return null;
  const t = d?.totals;
  return (
    <div className="hs-step op-live">
      <div className="row" style={{ alignItems: 'center' }}>
        <b className="small">Right now</b>
        {h.active ? <span className="chip">active · Deploy goes here</span>
          : <button className="mini" onClick={() => C.hostActivate(h.id).then(() => toast('Server', `${h.name} is now the target of Deploy`, '#3fb950')).catch(err(toast))}>Make active</button>}
        <span style={{ flex: 1 }} />
        <button className="mini" disabled={busy} onClick={load}>{busy ? <><i className="lt-spin" />{' Reading…'}</> : 'Refresh'}</button>
        <button className="primary-btn" onClick={() => { try { localStorage.setItem('vrsb-opt-server', h.id); } catch { /* ok */ } C.setWorld('optimize'); }}>Optimize</button>
      </div>
      {e && <div className="muted small">Could not read the server: {e}</div>}
      {!d && !e && <Loader small text="Reading the server" />}
      {t && (
        <>
          <Bar label="Memory" used={t.memUsed} total={t.memTotal} />
          {t.swapTotal > 0 && <Bar label="Swap" used={t.swapUsed} total={t.swapTotal} />}
          <Bar label="Disk" used={t.diskUsed} total={t.diskTotal} />
          <div className="op-apps">
            {d.apps.map(a => <span key={a.pid} className="chip" title={a.containers.map(c => `${c.service} · ${c.image} · ${Math.round(c.memMb)} MB`).join('\n')}>{a.title} · {a.containers.length} cont. · {gb(a.memMb)}</span>)}
            {!d.apps.length && <span className="muted small">No Immersa apps are running here yet.</span>}
            {d.shared.postgres && <span className="chip ok">shared PostgreSQL</span>}
            {d.shared.redis && <span className="chip ok">shared Redis</span>}
          </div>
        </>
      )}
    </div>
  );
}

const STEP_ICON = { wait: '○', run: '◔', ok: '✓', bad: '✗', skip: '–' };

function Job({ sid, onDone }) {
  const [j, setJ] = useState(null);
  const { toast } = useUi();
  const done = useRef(false);
  useEffect(() => {
    let live = true;
    const tick = () => C.optJob(sid).then(x => { if (!live) return; setJ(x); if (x.status !== 'running' && !done.current) { done.current = true; onDone && onDone(x); } }).catch(() => {});
    tick(); const t = setInterval(() => !document.hidden && tick(), 2000);
    return () => { live = false; clearInterval(t); };
  }, [sid]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!j || j.status === 'none') return null;
  return (
    <div className="op-job">
      <div className="row" style={{ alignItems: 'center' }}>
        <h3 style={{ margin: 0 }}>{j.status === 'running' ? <><i className="lt-spin" />{' Optimizing…'}</> : j.status === 'done' ? 'Finished' : 'Stopped with an error'}</h3>
        <span style={{ flex: 1 }} />
        {j.status === 'running' && <button className="mini danger" onClick={() => C.optStop(sid).then(() => toast('Optimize', 'Stopping after the current step…', '#ff9f0a')).catch(err(toast))}>Stop</button>}
      </div>
      {j.error && <div className="hs-err small">{j.error}</div>}
      {j.steps.map(s => (
        <div key={s.id} className={'op-step ' + s.state}>
          <i>{STEP_ICON[s.state] || '○'}</i><div><b>{s.title}</b>{s.detail && <div className="muted small op-detail">{s.detail}</div>}</div>
        </div>
      ))}
    </div>
  );
}

function Wizard({ h, onRefresh }) {
  const { d, e, busy, load } = useScan(h.id);
  const { toast } = useUi();
  const [vs, setVs] = useState(null);            // chosen variants {postgres:true,…}
  const [allow, setAllow] = useState({});        // `${pid}:${variant}` → true
  const [started, setStarted] = useState(false);
  const [wait, setWait] = useState(false);
  useEffect(() => { // pick the recommended ones the first time the scan arrives
    if (d && vs === null) setVs(Object.fromEntries(d.variants.filter(v => v.recommended).map(v => [v.id, true])));
  }, [d]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { C.optJob(h.id).then(j => { if (j.status === 'running') setStarted(true); }).catch(() => {}); }, [h.id]);

  if (started) return <Job sid={h.id} onDone={() => onRefresh && onRefresh()} />;
  if (e) return <div className="hs-err small">Could not read the server: {e}<div><button className="mini" onClick={load}>Try again</button></div></div>;
  if (!d) return <Loader text="Reading the server (nothing is changed)" />;

  const t = d.totals, chosen = d.variants.filter(v => vs?.[v.id]);
  const touched = {};  // pid → variants allowed
  for (const k of Object.keys(allow)) if (allow[k]) { const [pid, v] = k.split(':'); if (vs?.[v]) (touched[pid] = touched[pid] || []).push(v); }
  const nTouched = Object.keys(touched).length;
  const saves = chosen.reduce((a, v) => a + (v.id === 'cleanup' ? 0 : (v.projects.some(p => allow[`${p.pid}:${v.id}`]) ? v.savesMb : 0)), 0);
  const toggleVariant = v => setVs(s => ({ ...(s || {}), [v.id]: !s?.[v.id] }));
  const start = async () => {
    setWait(true);
    try { await C.optApply(h.id, { variants: chosen.map(v => v.id), projects: touched }); setStarted(true); }
    catch (x) { toast('Optimize', x.message, '#ff7b72'); } finally { setWait(false); }
  };
  const apps = d.apps.length;

  return (
    <div className="op-wiz">
      <div className="op-sum">
        <Bar label="Memory" used={t.memUsed} total={t.memTotal} />
        <Bar label="Disk" used={t.diskUsed} total={t.diskTotal} />
        <div className="muted small">{apps} app{apps === 1 ? '' : 's'} from Immersa on this server{d.other.length ? ` · ${d.other.length} other container${d.other.length === 1 ? '' : 's'} (not touched)` : ''}.</div>
      </div>
      {!h.active && <div className="op-note warn small">This server is not the active one yet. Optimizing changes how apps are deployed to it, so make it active first.
        <button className="mini" onClick={() => C.hostActivate(h.id).then(() => { toast('Server', 'Now active', '#3fb950'); onRefresh && onRefresh(); }).catch(err(toast))}>Make active</button></div>}

      <h3>What to share</h3>
      {d.variants.map(v => (
        <div key={v.id} className={'op-var' + (vs?.[v.id] ? ' on' : '')}>
          <label className="op-head"><input type="checkbox" checked={!!vs?.[v.id]} onChange={() => toggleVariant(v)} />
            <b>{v.title}</b>
            {v.recommended && <span className="chip ok">recommended</span>}
            {v.running && <span className="chip">already running</span>}
            {v.savesMb > 0 && <span className="chip">saves ≈ {gb(v.savesMb)}</span>}</label>
          <div className="muted small">{v.text}</div>
          {!!v.projects.length && vs?.[v.id] && (
            <div className="op-apps2">
              <div className="small"><b>Which apps may Claude change?</b> <span className="muted">Claude edits the app's deploy files, moves its data and tests it. A backup is taken first and the old data is not deleted.</span></div>
              {v.projects.map(p => (
                <label key={p.pid + p.container} className={'op-app' + (p.blocked ? ' off' : '')}>
                  <input type="checkbox" disabled={!!p.blocked} checked={!!allow[`${p.pid}:${v.id}`]} onChange={() => setAllow(a => ({ ...a, [`${p.pid}:${v.id}`]: !a[`${p.pid}:${v.id}`] }))} />
                  <b>{p.title}</b><span className="muted small">{p.service} · {p.image} · {gb(p.memMb)}</span>
                  {p.blocked && <span className="op-block small">{p.blocked}</span>}
                </label>
              ))}
              <div className="row small"><button className="mini" onClick={() => setAllow(a => ({ ...a, ...Object.fromEntries(v.projects.filter(p => !p.blocked).map(p => [`${p.pid}:${v.id}`, true])) }))}>Allow all</button>
                <button className="mini" onClick={() => setAllow(a => ({ ...a, ...Object.fromEntries(v.projects.map(p => [`${p.pid}:${v.id}`, false])) }))}>None</button></div>
            </div>
          )}
          {!v.projects.length && vs?.[v.id] && v.id !== 'cleanup' && <div className="muted small">No app uses its own {v.id === 'postgres' ? 'Postgres' : 'Redis'} yet — the shared one will just be prepared for new apps.</div>}
        </div>
      ))}
      {d.notes.map((n, i) => <div key={i} className="op-note small">{n}</div>)}

      <div className="op-go">
        <div className="small">{chosen.length ? `${chosen.length} thing${chosen.length === 1 ? '' : 's'} selected · ${nTouched} app${nTouched === 1 ? '' : 's'} will be changed` : 'Nothing selected'}{saves > 0 ? ` · frees ≈ ${gb(saves)} of memory` : ''}</div>
        <button className="primary-btn" disabled={wait || !chosen.length || !h.active} onClick={start}>{wait ? <><i className="lt-spin" />{' Starting…'}</> : 'Start optimization'}</button>
        <button className="ghost-btn" disabled={busy} onClick={load}>{busy ? <><i className="lt-spin" />{' Reading…'}</> : 'Scan again'}</button>
      </div>
      <div className="muted small">The app keeps running during the change; if its test fails afterwards you get a message in that app's chat, the old data is still there and a backup exists. Running apps of other projects are never touched.</div>
    </div>
  );
}

export function OptimizeView() {
  const [hosts, setHosts] = useState(null), [e, setE] = useState('');
  const [sid, setSid] = useState(() => { try { return localStorage.getItem('vrsb-opt-server') || ''; } catch { return ''; } });
  const load = () => C.hosts().then(d => { setHosts(d.hosts); setE(''); }).catch(x => setE(x.message));
  useEffect(() => { load(); }, []);
  const ready = (hosts || []).filter(h => h.status === 'ready');
  const cur = ready.find(h => h.id === sid) || ready.find(h => h.active) || ready[0];
  return (
    <div className="wview dv">
      <div className="wv-head">
        <h2><span className="wstep"><Ico n="bolt" size={15} /></span>Optimize a server</h2>
        <span className="muted">One database and one cache for all your apps instead of a copy in each</span>
        <span style={{ flex: 1 }} />
        <button className="mini" onClick={() => C.setWorld('servers')}>← Servers</button>
      </div>
      <div className="dv-body">
        <div className="hs-panel">
          {e && <div className="muted small">Error: {e}</div>}
          {hosts && !ready.length && <div className="muted">No server is in the Ready state yet. Open Servers, add one and run Check → Set up.</div>}
          {ready.length > 1 && (
            <div className="row" style={{ alignItems: 'center' }}><span className="small">Server</span>
              <select value={cur?.id || ''} onChange={ev => { setSid(ev.target.value); try { localStorage.setItem('vrsb-opt-server', ev.target.value); } catch { /* ok */ } }}>
                {ready.map(h => <option key={h.id} value={h.id}>{h.name} — {h.host}</option>)}</select></div>
          )}
          {cur && <Wizard key={cur.id} h={cur} onRefresh={load} />}
        </div>
      </div>
    </div>
  );
}
