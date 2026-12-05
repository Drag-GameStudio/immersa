// DevOps: load test — many requests from this PC to the project's public address, with live speed, errors and server load.
import { useEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import { useUi } from './ui.jsx';

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'];
const PRESETS = [
  { id: 'light', name: 'Light', hint: '5 users · 15 s', users: 5, duration: 15, ramp: 0, rps: 0 },
  { id: 'medium', name: 'Medium', hint: '25 users · 30 s', users: 25, duration: 30, ramp: 5, rps: 0 },
  { id: 'heavy', name: 'Heavy', hint: '100 users · 60 s', users: 100, duration: 60, ramp: 10, rps: 0 },
  { id: 'spike', name: 'Spike', hint: '200 users at once · 20 s', users: 200, duration: 20, ramp: 0, rps: 0 },
];
const num = (v, d = 0) => { const n = parseFloat(v); return Number.isFinite(n) ? n : d; };
const fmt = n => (n >= 10000 ? (n / 1000).toFixed(1) + 'k' : String(Math.round(n)));
const ms = n => (n >= 1000 ? (n / 1000).toFixed(2) + ' s' : (n >= 100 ? Math.round(n) : (+n).toFixed(1)) + ' ms');
const kb = b => (b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.round(b / 1e3) + ' KB');

// Small SVG chart: bars and/or lines over time
function Chart({ title, series, lines, bars, unit, h = 96 }) {
  const W = 600, pad = 4, n = Math.max(series.length, 2);
  const max = Math.max(1, ...series.map(p => Math.max(...lines.map(l => p[l.k] || 0), bars ? p[bars.k] || 0 : 0)));
  const x = i => pad + (i / (n - 1)) * (W - pad * 2), y = v => h - pad - (v / max) * (h - pad * 2);
  const bw = Math.max(1, (W - pad * 2) / n - 1);
  return (
    <div className="lt-chart">
      <div className="row"><b>{title}</b><span className="muted small">{lines.map(l => <span key={l.k} className="lt-key" style={{ '--c': l.c }}>{l.name}</span>)}{bars && <span className="lt-key" style={{ '--c': bars.c }}>{bars.name}</span>}</span><span style={{ flex: 1 }} /><span className="muted small">max {fmt(max)}{unit}</span></div>
      <svg viewBox={`0 0 ${W} ${h}`} preserveAspectRatio="none" role="img" aria-label={title}>
        <line x1="0" x2={W} y1={h - pad} y2={h - pad} className="lt-axis" />
        {bars && series.map((p, i) => p[bars.k] > 0 && <rect key={i} x={x(i) - bw / 2} width={bw} y={y(p[bars.k])} height={h - pad - y(p[bars.k])} fill={bars.c} opacity=".55" />)}
        {lines.map(l => <polyline key={l.k} fill="none" stroke={l.c} strokeWidth="2" strokeLinejoin="round" vectorEffect="non-scaling-stroke" points={series.map((p, i) => `${x(i)},${y(p[l.k] || 0)}`).join(' ')} />)}
      </svg>
    </div>
  );
}

function Tile({ label, value, sub, tone }) {
  return <div className={'lt-tile' + (tone ? ' ' + tone : '')}><span>{label}</span><b>{value}</b>{sub && <small>{sub}</small>}</div>;
}

function verdict(r) {
  if (!r.total) return '';
  const lead = `${r.rpsAvg} requests/s on average (peak ${r.rpsPeak}), ${r.errPct}% errors, typical answer ${ms(r.lat.p50)}, slowest 5% over ${ms(r.lat.p95)}.`;
  if (r.errPct >= 20) return lead + ' Many requests failed — the site is overloaded or a request is wrong (check the status codes below).';
  if (r.errPct >= 1) return lead + ' Some requests failed — look at the error types below.';
  if (r.lat.p95 > 1500) return lead + ' It works, but the slowest requests are slow — that is where users will notice.';
  return lead + ' Looks healthy at this load.';
}

export function LoadPanel() {
  const { toast } = useUi();
  const pid = C.state.project?.id;
  const [cfg, setCfg] = useState({ users: 10, duration: 20, ramp: 0, rps: 0, timeout: 10, stopErr: 50 });
  const [reqs, setReqs] = useState([{ method: 'GET', path: '/', body: '' }]);
  const [auth, setAuth] = useState('');
  const [preset, setPreset] = useState('');
  const [r, setR] = useState(null), [busy, setBusy] = useState(false), [endpoints, setEndpoints] = useState([]);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const set = (k, v) => { setCfg(c => ({ ...c, [k]: v })); setPreset(''); };
  const running = r?.state === 'running';

  useEffect(() => { setEndpoints([]); if (pid) C.deployArch(0).then(d => alive.current && setEndpoints(d.endpoints || [])).catch(() => {}); }, [pid]);
  useEffect(() => { setR(null); if (pid) C.loadStatus().then(x => alive.current && setR(x.state === 'idle' ? null : x)).catch(() => {}); }, [pid]);
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => C.loadStatus().then(x => alive.current && setR(x)).catch(() => {}), 1000);
    return () => clearInterval(t);
  }, [running, pid]);

  const pick = p => { setPreset(p.id); setCfg(c => ({ ...c, users: p.users, duration: p.duration, ramp: p.ramp, rps: p.rps })); };
  const setReq = (i, k, v) => setReqs(a => a.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  const addFromApi = i => { const e = endpoints[+i]; if (e) setReqs(a => (a.length >= 5 ? a : [...a, { method: e.method, path: e.path, body: '' }])); };

  const start = () => {
    setBusy(true);
    const headers = {};
    if (auth.trim()) headers.Authorization = /^(bearer|basic) /i.test(auth.trim()) ? auth.trim() : 'Bearer ' + auth.trim();
    const targets = reqs.filter(q => q.path.trim()).map(q => ({ method: q.method, path: q.path.trim(), body: q.method === 'GET' ? undefined : q.body || undefined }));
    C.loadStart({ targets, headers, users: num(cfg.users, 10), duration: num(cfg.duration, 20), ramp: num(cfg.ramp), rps: num(cfg.rps), timeout: num(cfg.timeout, 10), stopErr: num(cfg.stopErr) })
      .then(setR).catch(e => toast('Load test', e.message, '#ff7b72')).finally(() => setBusy(false));
  };
  const stop = () => { setBusy(true); C.loadStop().then(setR).catch(e => toast('Error', e.message, '#ff7b72')).finally(() => setBusy(false)); };

  const series = r?.series || [];
  const codes = Object.entries(r?.status || {}).sort((a, b) => b[1] - a[1]);
  const errs = Object.entries(r?.errors || {}).sort((a, b) => b[1] - a[1]);
  const srv = r?.serverSeries?.length ? r.serverSeries[r.serverSeries.length - 1] : null;
  const cts = Object.entries(r?.server || {}).sort((a, b) => b[1].cpuPeak - a[1].cpuPeak);
  const pct = r ? Math.min(100, (r.elapsed / Math.max(1, r.cfg.duration)) * 100) : 0;

  return (
    <div className="hs-panel lt-panel">
      <div className="sv-head"><h3>Load test</h3><span className="muted small">many requests from this PC to your public address — speed, errors and server load</span></div>

      <div className="lt-presets">
        {PRESETS.map(p => <button key={p.id} className={'chip' + (preset === p.id ? ' on' : '')} disabled={running} onClick={() => pick(p)} title={p.hint}>{p.name}<small>{p.hint}</small></button>)}
      </div>

      <div className="lt-form">
        <label>Users at once<input type="number" min="1" max="300" value={cfg.users} disabled={running} onChange={e => set('users', e.target.value)} /></label>
        <label>Duration, s<input type="number" min="1" max="300" value={cfg.duration} disabled={running} onChange={e => set('duration', e.target.value)} /></label>
        <label title="Users join gradually during this time instead of all at once">Ramp-up, s<input type="number" min="0" value={cfg.ramp} disabled={running} onChange={e => set('ramp', e.target.value)} /></label>
        <label title="0 = as fast as the users can go">Limit, req/s<input type="number" min="0" max="3000" value={cfg.rps} disabled={running} onChange={e => set('rps', e.target.value)} /></label>
        <label>Timeout, s<input type="number" min="1" max="30" value={cfg.timeout} disabled={running} onChange={e => set('timeout', e.target.value)} /></label>
        <label title="Stops the test by itself when this share of requests fails (0 = never)">Stop at errors, %<input type="number" min="0" max="100" value={cfg.stopErr} disabled={running} onChange={e => set('stopErr', e.target.value)} /></label>
      </div>

      <div className="lt-reqs">
        {reqs.map((q, i) => (
          <div key={i} className="row lt-req">
            <select value={q.method} disabled={running} onChange={e => setReq(i, 'method', e.target.value)}>{METHODS.map(m => <option key={m}>{m}</option>)}</select>
            <input className="ar-path" value={q.path} disabled={running} onChange={e => setReq(i, 'path', e.target.value)} placeholder="/api/health" />
            {q.method !== 'GET' && <input className="lt-body" value={q.body} disabled={running} onChange={e => setReq(i, 'body', e.target.value)} placeholder='JSON body, e.g. {"q":"x"}' />}
            {reqs.length > 1 && <button className="mini" disabled={running} onClick={() => setReqs(a => a.filter((_, j) => j !== i))} title="Remove this request">✕</button>}
          </div>
        ))}
        <div className="row">
          {reqs.length < 5 && <button className="mini" disabled={running} onClick={() => setReqs(a => [...a, { method: 'GET', path: '/', body: '' }])}>+ Add request</button>}
          {endpoints.length > 0 && reqs.length < 5 && <select defaultValue="" disabled={running} onChange={e => { addFromApi(e.target.value); e.target.value = ''; }}><option value="" disabled>Add from the API…</option>
            {endpoints.map((e, i) => <option key={i} value={i}>{e.method} {e.path}</option>)}</select>}
          {reqs.length > 1 && <span className="muted small">requests are sent in turn</span>}
          <span style={{ flex: 1 }} />
          <input className="ar-auth lt-auth" type="password" value={auth} disabled={running} onChange={e => setAuth(e.target.value)} placeholder="Token for protected requests (optional, not saved)" autoComplete="off" />
        </div>
      </div>

      <div className="row">
        {running ? <button className="mini bad" disabled={busy} onClick={stop}>Stop test</button>
          : <button className="primary-btn" disabled={busy} onClick={start}>{r && r.state !== 'idle' ? 'Run again' : 'Start test'}</button>}
        <span className="muted small">Only your own site is tested. A heavy test can slow the real site down — stop it any time.</span>
      </div>

      {r && r.state !== 'idle' && (
        <div className="lt-out">
          <div className="lt-prog"><i style={{ width: pct + '%' }} /></div>
          <div className="row">
            <span className={'lt-state ' + r.state}>{running ? `running · ${r.active} users` : r.state === 'done' ? 'finished' : r.state === 'stopped' ? 'stopped' : 'error'}</span>
            <span className="muted small">{Math.round(r.elapsed)} of {r.cfg.duration} s · {r.url}</span>
            {r.reason && <span className="muted small">· {r.reason}</span>}
          </div>
          <div className="lt-tiles">
            <Tile label="Requests / s" value={fmt(r.rps)} sub={`avg ${r.rpsAvg} · peak ${r.rpsPeak}`} />
            <Tile label="Requests" value={fmt(r.total)} sub={kb(r.bytes) + ' received'} />
            <Tile label="Errors" value={r.errPct + ' %'} sub={`${fmt(r.failed)} failed`} tone={r.errPct >= 5 ? 'bad' : r.errPct >= 1 ? 'warn' : 'ok'} />
            <Tile label="Response, avg" value={ms(r.lat.avg)} sub={`min ${ms(r.lat.min)}`} />
            <Tile label="p50 (typical)" value={ms(r.lat.p50)} />
            <Tile label="p95" value={ms(r.lat.p95)} tone={r.lat.p95 > 1500 ? 'warn' : ''} sub="5% are slower" />
            <Tile label="p99" value={ms(r.lat.p99)} sub={`max ${ms(r.lat.max)}`} />
          </div>
          {series.length > 1 && (
            <div className="lt-charts">
              <Chart title="Speed" series={series} lines={[{ k: 'rps', c: 'var(--acc, #0a84ff)', name: 'req/s' }]} bars={{ k: 'err', c: 'var(--bad, #ff453a)', name: 'errors' }} unit=" /s" />
              <Chart title="Response time" series={series} lines={[{ k: 'avg', c: 'var(--ok, #30d158)', name: 'avg' }, { k: 'p95', c: 'var(--warn, #ff9f0a)', name: 'p95' }]} unit=" ms" />
            </div>
          )}
          <div className="lt-cols">
            <div><b className="small">Status codes</b>
              <div className="lt-chips">{codes.length ? codes.map(([k, v]) => <span key={k} className={'ar-code ' + (+k < 400 ? 'ok' : 'bad')}>{k} <small>× {fmt(v)}</small></span>) : <span className="muted small">—</span>}</div></div>
            <div><b className="small">Errors without an answer</b>
              <div className="lt-chips">{errs.length ? errs.map(([k, v]) => <span key={k} className="ar-code bad">{k} <small>× {fmt(v)}</small></span>) : <span className="muted small">none</span>}</div>
              {errs.some(([k]) => k === 'Timeout') && <div className="muted small">Timeout = the server did not answer in {r.cfg.timeout} s.</div>}</div>
          </div>
          {(srv || cts.length > 0) && (
            <div className="lt-srv"><b className="small">Server during the test</b>
              {srv && <span className="muted small"> now: CPU {srv.cpu != null ? srv.cpu + ' %' : '—'} · memory {srv.mem != null ? srv.mem + ' %' : '—'}</span>}
              <div className="lt-chips">{cts.slice(0, 8).map(([k, v]) => <span key={k} className="lt-ct">{k}<small>peak CPU {v.cpuPeak} % · {Math.round(v.memPeak)} MB</small></span>)}</div></div>
          )}
          {!running && r.total > 0 && <div className="lt-verdict">{verdict(r)}</div>}
        </div>
      )}
    </div>
  );
}
