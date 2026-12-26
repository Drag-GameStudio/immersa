// Servers module: Add server → Check (read-only) → Set up → Ready. Deploy (Go live) works only on a Ready server.
import { useEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import * as Core from '../core.js'; // DeployPanel has a local variable named C
import { useCoreEvents } from '../hooks.js';
import { HostLive } from './Optimize.jsx';
import { Loader, StopBtn, useUi } from './ui.jsx';

const LEVEL = { ok: 'g-ok', warn: 'g-warn', bad: 'g-bad' };
const STATUS = {
  new: ['New', 'warn'], checking: ['Checking…', 'warn'], checked: ['Checked', 'ok'], setting_up: ['Setting up…', 'warn'],
  ready: ['Ready', 'ok'], updating: ['Updating…', 'warn'], error: ['Error', 'bad'],
};
const err = toast => e => toast('Error', e.message, 'var(--bad)');
const worst = rep => (rep || []).some(x => x.level === 'bad') ? 'bad' : (rep || []).some(x => x.level === 'warn') ? 'warn' : 'ok';

function Report({ rep }) {
  return (
    <div className="hs-report">
      {rep.map(x => (
        <div key={x.id} className="hs-row">
          <i className={'gl-dot ' + LEVEL[x.level]} />
          <b>{x.title}</b><span className="muted small">{x.detail}</span>
          {x.fix && <div className="hs-fix small">{x.fix}</div>}
        </div>
      ))}
    </div>
  );
}

function Dialog({ title, text, label, danger, onYes }) {
  const { closeModal } = useUi();
  const [wait, setWait] = useState(false);
  return (
    <div className="confirm">
      <h3>{title}</h3>
      <p className="muted">{text}</p>
      <div className="row" style={{ justifyContent: 'flex-end' }}>
        <button className="ghost-btn" onClick={closeModal} disabled={wait}>Cancel</button>
        <button className={danger ? 'danger-btn' : 'primary-btn'} disabled={wait}
          onClick={async () => { setWait(true); try { await onYes(); } finally { setWait(false); closeModal(); } }}>{wait ? <><i className="lt-spin" />{' Working…'}</> : label}</button>
      </div>
    </div>
  );
}

function TierTable() {
  return (
    <table className="hs-tiers small">
      <thead><tr><th>Size</th><th>Spec</th><th>Fits</th><th>Typical price (approx.)</th></tr></thead>
      <tbody>
        <tr><td>Minimum</td><td>1–2 vCPU, 1–2 GB RAM</td><td>1–3 light apps</td><td>$4–10 / month</td></tr>
        <tr><td>Recommended</td><td>2 vCPU, 4 GB, 80 GB</td><td>5–8 small apps</td><td>≈ $15 / month</td></tr>
        <tr><td>Comfortable</td><td>4 vCPU, 8 GB, 160 GB</td><td>10–20 apps</td><td>≈ $30 / month</td></tr>
      </tbody>
    </table>
  );
}

export function SizeGuide() {
  return (
    <div className="hs-guide">
      <h3>Which server to rent</h3>
      <p className="muted small">Any VPS works: KVM virtualization, Ubuntu 22.04/24.04 or Debian 12/13, a public IPv4 address and root (or sudo) access. Providers are your choice — Immersa checks the server before it changes anything.</p>
      <TierTable />
      <div className="muted small">Prices are rough market estimates, not an offer.</div>
    </div>
  );
}

function Steps({ hosts }) {
  const any = !!hosts.length, checked = hosts.some(h => h.report), ready = hosts.some(h => h.status === 'ready');
  const st = [['Add server', any], ['Check', checked], ['Set up', ready], ['Deploy', !!C.state.project?.meta?.deploy?.oracle?.ok]];
  return <div className="hs-steps">{st.map(([t, ok], i) => <span key={t} className={ok ? 'ok' : (i === 0 || st[i - 1][1]) ? 'now' : ''}><b>{ok ? '✓' : i + 1}</b>{t}</span>)}</div>;
}

function AddForm({ onDone }) {
  const { closeModal, toast } = useUi();
  const [f, setF] = useState({ name: '', host: '', port: '22', user: 'root', keyPath: '' });
  const [busy, setBusy] = useState(false), [msg, setMsg] = useState('');
  const set = k => e => setF({ ...f, [k]: e.target.value });
  const ok = f.host.trim() && f.user.trim() && +f.port > 0;
  const submit = () => { setBusy(true); setMsg(''); C.hostAdd({ ...f, port: +f.port }).then(h => { onDone(h); closeModal(); }).catch(e => setMsg(e.message)).finally(() => setBusy(false)); };
  return (
    <div className="confirm hs-add">
      <h3>Add a server</h3>
      <p className="muted small">Any VPS with Ubuntu 22.04/24.04 or Debian 12/13 (KVM), a public IPv4 and root or sudo. The password is used once for the first login to install this app's own SSH key and is never saved.</p>
      <div className="hs-form">
        <label>Name<input value={f.name} onChange={set('name')} placeholder="My server" /></label>
        <label>IP or host<input value={f.host} onChange={set('host')} placeholder="203.0.113.10" autoFocus /></label>
        <label>SSH port<input value={f.port} onChange={set('port')} inputMode="numeric" /></label>
        <label>Login<input value={f.user} onChange={set('user')} /></label>
        <label className="hs-wide">SSH key file (optional — instead of a password)<input value={f.keyPath} onChange={set('keyPath')} placeholder="C:\Users\you\.ssh\id_ed25519" /></label>
      </div>
      <TierTable />
      {msg && <div className="hs-err small">{msg}</div>}
      <div className="muted small">Prices are rough market estimates, not an offer.</div>
      <div className="row" style={{ justifyContent: 'flex-end' }}>
        <button className="ghost-btn" onClick={closeModal} disabled={busy}>Cancel</button>
        <button className="primary-btn" disabled={!ok || busy} onClick={submit}>{busy ? <><i className="lt-spin" />{' Reading the server fingerprint…'}</> : 'Add'}</button>
      </div>
    </div>
  );
}

function Host({ h, reload }) {
  const { toast, setModal } = useUi();
  const [pw, setPw] = useState('');
  const [busy, setBusy] = useState('');
  const logRef = useRef(null);
  useEffect(() => { if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight; }, [h.log?.length]);
  const [label, cls] = STATUS[h.status] || [h.status, 'warn'];
  const act = (name, fn, okMsg) => { setBusy(name); fn().then(r => { okMsg && toast(okMsg[0], okMsg[1], 'var(--ok)'); setPw(''); }).catch(err(toast)).finally(() => { setBusy(''); reload(); }); };
  const rep = h.report, bad = worst(rep) === 'bad';
  const prog = h.progress;
  return (
    <div className="sv-card hs-card">
      <div className="sv-top">
        <i className={'dot' + (h.status === 'ready' ? ' ok' : '')} /><b>{h.name}</b>
        <span className="muted small">{h.deployUser || h.user}@{h.host}:{h.port}</span>
        <span style={{ flex: 1 }} />
        <span className={'st ' + cls}>{label}</span>
      </div>
      {h.error && <div className="hs-err small">{h.error}</div>}

      {!h.trusted && (
        <div className="hs-step">
          <div className="small">Confirm this is your server. Its SSH fingerprint:</div>
          <code className="hs-fp">{h.fingerprint}</code>
          <div className="muted small">Compare it with the fingerprint in your provider's panel or console if they show one. If it changes later, the app stops and warns you.</div>
          <div className="row"><button className="primary-btn" disabled={!!busy} onClick={() => act('trust', () => C.hostTrust(h.id))}>Yes, this is my server</button>
            <button className="ghost-btn" onClick={() => C.hostRemove(h.id).then(reload)}>Remove</button></div>
        </div>
      )}

      {h.trusted && ['new', 'error', 'checked', 'ready'].includes(h.status) && (
        <div className="hs-step row">
          {h.authMode === 'password' && !h.keyReady && !rep && <input type="password" className="hs-pw" placeholder="Server password (used once, never saved)" value={pw} onChange={e => setPw(e.target.value)} autoComplete="off" />}
          <button className="mini" disabled={!!busy || (h.authMode === 'password' && !rep && !h.report && !pw && h.status === 'new')} onClick={() => act('check', () => C.hostCheck(h.id, pw))}>
            {busy === 'check' ? 'Checking…' : rep ? 'Check again' : 'Check (read-only)'}</button>
        </div>
      )}
      {h.status === 'checking' && <Loader small text="Reading the server (nothing is changed)" />}

      {rep && <Report rep={rep} />}

      {rep && ['checked', 'error'].includes(h.status) && (
        <div className="hs-step row">
          <button className="primary-btn" disabled={bad || !!busy} title={bad ? 'Fix the red items first' : ''} onClick={() => act('setup', () => C.hostSetup(h.id))}>
            {busy === 'setup' ? 'Starting…' : 'Set up the server'}</button>
          {bad ? <span className="muted small">Fix the red items, then check again.</span> : <span className="muted small">Safe to press again — finished steps are skipped.</span>}
        </div>
      )}

      {h.status === 'setting_up' && prog && (
        <div className="hs-step">
          <div className="hs-bar"><div style={{ width: `${Math.round(((prog.state === 'ok' ? prog.step : Math.max(prog.step - 1, 0)) / prog.total) * 100)}%` }} /></div>
          <div className="small">Step {prog.step} of {prog.total}: {prog.msg}</div>
        </div>
      )}
      {!!h.log?.length && (h.status === 'setting_up' || h.status === 'error') && <pre className="hs-log" ref={logRef}>{h.log.join('\n')}</pre>}

      {h.status === 'ready' && <HostLive h={h} />}

      {h.status === 'ready' && (
        <div className="hs-step row">
          {!h.hardened && <button className="mini" disabled={!!busy} onClick={() => setModal(<Dialog title="Turn off password login?" label="Turn off"
            text="After this the server accepts only SSH keys, and root cannot log in. The app first checks that key login as the 'deploy' user works, so you will not be locked out. Keep a copy of this app's key if you want to log in from another computer."
            onYes={() => C.hostHarden(h.id).then(() => toast('Server', 'Password and root login are off', 'var(--ok)')).catch(err(toast)).finally(reload)} />)}>Turn off password login</button>}
          {h.hardened && <span className="chip">passwords off</span>}
          <span className="muted small">Platform v{h.platform || '?'}</span>
        </div>
      )}

      <div className="hs-step row">
        <span style={{ flex: 1 }} />
        <button className="mini danger" disabled={!!busy} onClick={() => setModal(<Dialog title="Remove this server from the app?" danger label="Remove"
          text="Only the app forgets the server and its saved key. The server itself and its apps are not touched, and this app's key stays in its authorized_keys."
          onYes={() => C.hostRemove(h.id).then(() => toast('Server', 'Removed from the app', 'var(--mut)')).catch(err(toast)).finally(reload)} />)}>Remove from app</button>
      </div>
    </div>
  );
}

export function HostsPanel() {
  const { setModal, toast } = useUi();
  const [hosts, setHosts] = useState(null), [e, setE] = useState('');
  const load = () => C.hosts().then(d => { setHosts(d.hosts); setE(''); }).catch(x => setE(x.message));
  useEffect(() => { load(); }, []);
  const fast = (hosts || []).some(h => ['checking', 'setting_up', 'updating'].includes(h.status));
  useEffect(() => { const t = setInterval(() => !document.hidden && load(), fast ? 2000 : 10000); return () => clearInterval(t); }, [fast]);
  return (
    <div className="hs-panel">
      <div className="sv-head"><h3>Your servers</h3>
        <span className="muted small">add any VPS by IP and login</span>
        <span style={{ flex: 1 }} />
        <button className="primary-btn" onClick={() => setModal(<AddForm onDone={() => { load(); toast('Server added', 'Confirm its fingerprint, then run Check.', 'var(--ok)'); }} />)}>Add server</button></div>
      {hosts && <Steps hosts={hosts} />}
      {e && <div className="muted small">Error: {e}</div>}
      {hosts && !hosts.length && <div className="muted small">No servers yet. Add one: the app checks it (read-only), sets it up with Docker and automatic HTTPS, and and keeps it ready for your apps.</div>}
      {(hosts || []).map(h => <Host key={h.id} h={h} reload={load} />)}
    </div>
  );
}

// Where the frontend lives when it is NOT on the same address as the backend (Cloudflare, Vercel, Netlify, another server).
const FE_HOSTS = [[/\.workers\.dev/, 'Cloudflare Workers'], [/\.pages\.dev/, 'Cloudflare Pages'], [/\.vercel\.app/, 'Vercel'], [/\.netlify\.app/, 'Netlify'], [/\.github\.io/, 'GitHub Pages'], [/\.onrender\.com/, 'Render'], [/\.fly\.dev/, 'Fly.io']];
function frontendOf(p, backend) {
  if (!p) return null;
  const m = p.meta || {}, dep = m.deploy || {};
  if (dep.frontend?.manual) {  // set by the user: the only truth ("" = no separate frontend)
    const u = (dep.frontend.url || '').replace(/[.\/]+$/, '');
    return u ? { url: u, where: (FE_HOSTS.find(([re]) => re.test(u)) || [0, 'set by you'])[1] } : null;
  }
  const cands = [dep.frontend?.url, dep.frontendUrl,
    ...JSON.stringify([dep.oracle?.notes, dep.cloud?.urls, dep.cloud?.notes, dep.frontend]).match(/https:\/\/[a-z0-9.-]+\.[a-z]{2,}[^\s"',)\]]*/gi) || []];
  const strip = u => (u || '').replace(/[.\/]+$/, '');
  for (const u of cands.map(strip)) {
    if (!u || (backend && strip(backend) === u)) continue;
    const h = FE_HOSTS.find(([re]) => re.test(u));
    if (h || u === strip(dep.frontend?.url)) return { url: u, where: h ? h[1] : 'separate host' };
  }
  return null;
}

// Deploy the OPEN project to the selected Ready server (build → start → test → HTTPS link).
// The frontend address: found automatically, but the user can correct it (moved to another host) or say there is none.
function FrontendLink({ pid, FE, hasBack }) {
  const [edit, setEdit] = useState(false), [v, setV] = useState(''), [busy, setBusy] = useState(false), [err, setErr] = useState('');
  const save = url => { setBusy(true); setErr(''); Core.setFrontend(pid, url).then(() => setEdit(false)).catch(e => setErr(e.message)).finally(() => setBusy(false)); };
  if (edit) {
    return (
      <div className="fe-edit small">
        <input autoFocus value={v} placeholder="https://my-site.pages.dev" onChange={e => setV(e.target.value)} onKeyDown={e => e.key === 'Enter' && v.trim() && save(v.trim())} />
        <button className="mini primary-btn" disabled={busy || !v.trim()} onClick={() => save(v.trim())}>Save</button>
        {FE && <button className="mini" disabled={busy} onClick={() => save('')}>No separate frontend</button>}
        <button className="mini" disabled={busy} onClick={() => setEdit(false)}>Cancel</button>
        {err && <span className="hs-err">{err}</span>}
      </div>
    );
  }
  if (!FE) return hasBack ? <div className="small"><button className="linkbtn muted" onClick={() => { setV(''); setEdit(true); }}>+ Frontend is on another host? Add its address</button></div> : null;
  return (
    <div className="small"><i className="gl-dot g-ok" />{' Frontend: '}<a href={FE.url} target="_blank" rel="noreferrer">{FE.url.replace('https://', '')}</a>
      <span className="muted">{FE.where ? ` · ${FE.where}` : ''}</span> <button className="linkbtn muted" onClick={() => { setV(FE.url); setEdit(true); }}>change</button></div>
  );
}

// What changed since the last release on the server: every file with a line diff, settings by key name (values stay hidden).
function ChangesView({ pid }) {
  const { closeModal } = useUi();
  const [d, setD] = useState(null), [err, setErr] = useState(""), [sel, setSel] = useState(0);
  useEffect(() => { Core.deployChanges(pid).then(setD).catch(e => setErr(e.message)); }, [pid]);
  const files = d?.files || [], env = d?.env || [], f = files[sel];
  const KIND = { compose: "settings", build: "build", code: "code" };
  const ST = { added: "＋", removed: "－", changed: "~" };
  return (
    <div className="chv">
      <div className="chv-head">
        <h3>What changed since the last release</h3>
        {d?.releasedAt && <span className="muted small">released {new Date(d.releasedAt).toLocaleString()}</span>}
        <span style={{ flex: 1 }} />
        <button onClick={closeModal}>Close</button>
      </div>
      {err ? <p style={{ color: "var(--bad)" }}>{err}</p> : !d ? <Loader small text="Comparing" /> : !files.length && !env.length ? <p className="muted">{d.note || "Nothing changed since the last release."}</p> : (
        <div className="chv-body">
          <div className="chv-list">
            {files.map((x, i) => (
              <button key={x.path} className={"chv-f" + (i === sel ? " on" : "") + " s-" + x.status} onClick={() => setSel(i)} title={x.path}>
                <i>{ST[x.status]}</i><span className="p">{x.path}</span>
                <span className="n">{x.add > 0 && <b className="a">+{x.add}</b>}{x.rem > 0 && <b className="r">−{x.rem}</b>}</span>
                <small>{KIND[x.kind]}</small>
              </button>
            ))}
            {env.length > 0 && <div className="chv-env">
              <div className="muted small">Settings (.env) — values are hidden</div>
              {env.map((x, i) => <div key={i} className={"chv-k s-" + x.status}><i>{ST[x.status]}</i>{x.key || x.file}<small>{x.key ? x.file : "file " + x.status}</small></div>)}
            </div>}
          </div>
          <div className="chv-diff">
            {f ? <>
              <div className="chv-path">{f.path}</div>
              <pre>{(f.diff || "").split("\n").map((l, i) => <div key={i} className={l.startsWith("@@") ? "h" : l.startsWith("+") ? "a" : l.startsWith("-") ? "r" : ""}>{l || " "}</div>)}</pre>
            </> : <p className="muted">Only settings changed.</p>}
          </div>
        </div>
      )}
      {d && !d.exact && files.some(x => x.status === "changed") && <p className="muted small" style={{ margin: "8px 0 0" }}>Line diffs of code appear from the next release on: Immersa now keeps an exact copy of every release.</p>}
    </div>
  );
}

export function DeployPanel() {
  useCoreEvents("project", "busy", "activity");
  let { toast: e2, setModal: t } = useUi(), n = Core.state.project, s = n?.meta?.deploy?.oracle, r = Core.state.busy, [o, i] = useState([]), [l, c] = useState(false), [h, m] = useState(true), [d, w] = useState(false), [g, E] = useState(null), C = n?.id, [L, y] = useState(null), [f, D] = useState(""), [N, x] = useState(null);
  useEffect(() => {
    if (x(null), !C) return;
    let b = () => Core.deployPlan().then(x).catch(() => {
    });
    b();
    let A = setInterval(() => !document.hidden && !r && b(), 15e3);
    return () => clearInterval(A);
  }, [C, r, s?.at]);
  let P = () => C && s?.ok && !s.deleted ? Core.appState().then((b) => y(b.services || [])).catch(() => y([])) : y(null);
  useEffect(() => {
    P();
    let b = setInterval(() => !document.hidden && !r && P(), 6e3);
    return () => clearInterval(b);
  }, [C, s?.ok, s?.running, r]);
  let $ = (b, A = "") => {
    let K = b + ":" + A;
    D(K), Core.appAction(b, A).then((ee) => e2("App", ee.message, "var(--ok)")).catch((ee) => e2("Error", ee.message, "var(--bad)")).finally(() => {
      D(""), P();
    });
  };
  useEffect(() => {
    E(null), C && Core.deploySettings().then((b) => m(b.backupBeforeDeploy !== false)).catch(() => {
    });
  }, [C]);
  let v = () => C && s?.ok ? Core.backupList().then(E).catch(() => E({ backups: [], where: "" })) : null;
  useEffect(() => {
    v();
  }, [C, s?.ok, r]);
  let T = (b) => {
    m(b), Core.setDeploySettings({ backupBeforeDeploy: b }).catch((A) => e2("Error", A.message, "var(--bad)"));
  }, _ = () => {
    w(true), Core.backupNow().then((b) => {
      e2("Backup", b.message, "var(--ok)"), v();
    }).catch((b) => e2("Backup failed", b.message, "var(--bad)")).finally(() => w(false));
  }, z = () => Core.hosts().then((b) => i(b.hosts || [])).catch(() => {
  });
  useEffect(() => {
    z();
    let b = setInterval(() => !document.hidden && z(), 1e4);
    return () => clearInterval(b);
  }, [r]);
  let ie = o.filter((b) => b.status === "ready"), O = ie.find((b) => b.active) || ie[0] || null, M = n ? ie.length ? Core.deployBlock("docker") : "Set up a server above first" : "Open a project first", B = !!(s?.ok && s.running !== false && !s.deleted), F = B ? s.url : "", k = async () => {
    try {
      O && !O.active && await Core.hostActivate(O.id), await Core.runOracle(), Core.setChatOpen(true), e2("Deploy", `Deploying to ${O.name}: build, start, test, publish.`, "var(--ok)"), z();
    } catch (b) {
      e2("Error", b.message, "var(--bad)");
    }
  };
  const FE = frontendOf(n, F);
  return <div className="sv-card hs-deploy"><div className="sv-top"><b>Deploy</b><span className="muted small">{n ? `project \u201C${n.title || n.id}\u201D` : "no project open"}{O ? ` \u2192 ${O.name}` : ""}</span></div><div className="hs-step row">{r ? <><i className="lt-spin" /><b>{r.title}…</b><span style={{ flex: 1 }} /><button className="ghost-btn" onClick={() => Core.setChatOpen(true)}>Details</button><StopBtn /></> : <><button className="primary-btn" disabled={!!M} title={M || ""} onClick={k}>{!s?.ok || s.deleted ? "Deploy (AI)" : N ? N.ai ? "Update (AI)" : N.kind === "none" ? "Redeploy (script)" : "Update (script)" : "Update"}</button>{M && <span className="muted small">{M}</span>}</>}</div>{!r && N && <div className={"hs-plan k-" + N.kind}><div className="hs-step row">{N.label && <span className={"plan-n k-" + N.kind}>{N.label}</span>}<b className="small">{N.title}</b><span className="chip">{N.ai ? "runs the AI" : "plain script, no AI"}</span></div><ol className="small hs-plan-steps">{N.steps.map((b, A) => <li key={A}>{b}</li>)}</ol>{N.changes && <div className="hs-changes">{(N.changes.config || []).map((b) => <span className="mark m-cfg" title="settings" key={"c" + b}>{b}</span>)}{(N.changes.compose || []).map((b) => <span className="mark m-cfg" title="compose" key={"m" + b}>{b}</span>)}{(N.changes.build || []).map((b) => <span className="mark m-code" title="build file" key={"b" + b}>{b}</span>)}{(N.changes.code || []).length > 0 && <span className="mark m-code" title={N.changes.code.slice(0, 20).join(`
`)}>{N.changes.code.length}{" code file(s)"}</span>}{(N.changes.servicesAdded || []).map((b) => <span className="mark m-add" key={"a" + b}>{"＋ "}{b}</span>)}{(N.changes.servicesRemoved || []).map((b) => <span className="mark m-rem" key={"r" + b}>{"－ "}{b}</span>)}{(N.changes.cardsAdded || []).map((b) => <span className="mark m-add" title="architecture" key={"ca" + b}>{"＋ "}{b}</span>)}{(N.changes.cardsRemoved || []).map((b) => <span className="mark m-rem" title="architecture" key={"cr" + b}>{"－ "}{b}</span>)}<button className="ghost-btn small chv-open" onClick={() => t(<ChangesView pid={C} />, "wide")}>See what changed</button></div>}</div>}{!r && (F || FE) && <div className="hs-links"><FrontendLink pid={n?.id} FE={FE} hasBack={!!F} />{B && F && <div className="small"><i className="gl-dot g-ok" />{FE ? " Backend (API): " : " Live: "}<a href={F} target="_blank" rel="noreferrer">{F.replace("https://", "")}</a><span className="muted">{FE ? ` \u00B7 ${O ? O.name : "your server"}` : ""}</span></div>}</div>}{!r && s && !s.ok && s.error && <div className="hs-err small">{"Last deploy failed: "}{String(s.error).slice(0, 300)}</div>}{!r && s?.ok && !s.deleted && <div className="hs-app"><div className="hs-step row"><b className="small">This app</b><button className="mini" disabled={!!f} onClick={() => $("start")}>{f === "start:" ? <i className="lt-spin" /> : "Start"}</button><button className="mini" disabled={!!f} onClick={() => $("stop")}>{f === "stop:" ? <i className="lt-spin" /> : "Stop"}</button><button className="mini" disabled={!!f} onClick={() => $("restart")}>{f === "restart:" ? <i className="lt-spin" /> : "Restart"}</button><span style={{ flex: 1 }} /><button className="mini danger" disabled={!!f || l} onClick={() => t(<Dialog title="Delete this app from the server?" danger label="Delete from server" text="Everything of this app is deleted from the server: containers, images, data volumes, uploaded files and the HTTPS address. Your project on this PC is not touched, and Deploy puts the app back (with empty data). This cannot be undone." onYes={() => (c(true), Core.cleanup("oracle", "delete").then((b) => e2("Deleted from the server", b.message || "removed", "#4c8dff")).catch((b) => e2("Could not delete", b.message, "var(--bad)")).finally(() => c(false)))} />)}>Delete from server</button></div>{L && !L.length && <div className="muted small">No containers found on the server.</div>}{(L || []).map((b) => {
    let A = b.state === "running", K = b.health === "unhealthy" || ["exited", "dead", "restarting"].includes(b.state);
    return <div className="hs-row hs-svc" key={b.service}><i className={"gl-dot " + (K ? "g-bad" : A && b.health !== "starting" ? "g-ok" : "g-warn")} /><b>{b.service}</b><span className="muted small">{b.status || b.state}</span><span style={{ flex: 1 }} />{!A && <button className="mini" disabled={!!f} onClick={() => $("start", b.service)}>{f === "start:" + b.service ? <i className="lt-spin" /> : "Start"}</button>}{A && <button className="mini" disabled={!!f} onClick={() => $("stop", b.service)}>{f === "stop:" + b.service ? <i className="lt-spin" /> : "Stop"}</button>}<button className="mini" disabled={!!f} onClick={() => $("restart", b.service)}>{f === "restart:" + b.service ? <i className="lt-spin" /> : "Restart"}</button></div>;
  })}</div>}<label className="hs-check small"><input type="checkbox" checked={h} onChange={(b) => T(b.target.checked)} />{" Back up the app's data before every update"}</label><div className="hs-step row"><button className="mini" disabled={!!r || d || !s?.ok || !O} title={s?.ok ? "" : "Available after the first deploy"} onClick={_}>{d ? "Backing up\u2026" : "Backup now"}</button>{g && <span className="muted small">{g.backups.length ? `${g.backups.length} backup(s), newest ${g.backups[0].at.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d).*/, "$1-$2-$3 $4:$5")} UTC (${Math.max(1, Math.round(g.backups[0].kb / 1024))} MB)` : "no backups yet"}</span>}</div><div className="muted small">Immersa builds the images on this PC, ships only what changed, starts them and waits up to 60 s for every container to be healthy. If the new version does not start, the previous one is put back automatically. A backup holds database dumps (Postgres, MySQL/MariaDB), all data volumes and the compose files; the 7 newest are kept on the server{g?.where ? ` in ${g.where}` : ""}.</div></div>;
}
