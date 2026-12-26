// DevOps → Domain: pick where the app lives. Free choices (you add your own name) or a domain you own.
import { useEffect, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Loader, useUi } from './ui.jsx';

const cleanLabel = s => s.toLowerCase().replace(/[^a-z0-9-]/g, '-').replace(/^-+/, '').slice(0, 42);

export function DomainPanel() {
  useCoreEvents('project');
  const { toast } = useUi();
  const [d, setD] = useState(null), [e, setE] = useState('');
  const [mode, setMode] = useState('sslip'), [name, setName] = useState(''), [token, setToken] = useState('');
  const [busy, setBusy] = useState(''), [chk, setChk] = useState(null);
  const pid = C.state.project?.id;
  const load = first => C.domainGet().then(x => { setD(x); setE(''); setName(n => n || x.current.name || x.suggest || ''); if (first && x.current.mode) setMode(x.current.mode); }).catch(x => setE(x.message));
  useEffect(() => { setChk(null); load(true); }, [pid]); // eslint-disable-line react-hooks/exhaustive-deps
  if (e) return <div className="muted small">Error: {e}</div>;
  if (!d) return <Loader />;
  const prov = d.providers.find(p => p.id === mode);
  const ipd = (d.ip || 'IP').replace(/\./g, '-');
  const preview = mode === 'own' ? (name.replace(/^https?:\/\//, '').split('/')[0] || 'app.mysite.com')
    : mode === 'duckdns' ? `${name || 'myapp'}.duckdns.org` : `${name || 'myapp'}.${ipd}.${prov.suffix}`;
  const body = { mode, name: mode === 'own' ? name : name.replace(/-+$/, ''), token };
  const run = (k, fn) => { setBusy(k); fn().catch(x => toast('Domain', x.message, 'var(--bad)')).finally(() => setBusy('')); };
  const check = () => run('check', () => C.domainCheck(body).then(setChk));
  const apply = () => run('apply', () => C.domainSet(body).then(r => { toast(r.ok ? 'Domain' : 'Domain (almost)', `${r.url}\n${r.note}`, r.ok ? 'var(--ok)' : 'var(--orange)'); setToken(''); setChk(null); return load(); }));
  const reset = () => run('reset', () => C.domainReset().then(() => { toast('Domain', 'Back to the default address', 'var(--mut)'); return load(); }));
  return (
    <div className="dm-panel">
      <div className="sv-head"><h3>Domain</h3><span className="muted small">the address people open</span></div>
      <div className="dm-now">
        <span className="muted small">Now</span>
        {d.url ? <a href={d.url} target="_blank" rel="noreferrer"><b>{d.url.replace('https://', '')}</b></a> : <span className="muted">no server yet</span>}
        {d.current.host ? <span className="chip">{d.current.mode === 'own' ? 'your domain' : d.current.mode}</span> : <span className="chip">default</span>}
        {d.current.host && <button className="mini" disabled={!!busy} onClick={reset}>{busy === 'reset' ? <i className="lt-spin" /> : 'Back to default'}</button>}
      </div>
      {!d.ip && <div className="op-note warn small">Make a server active (Servers) and deploy the app first — the address is attached to the app on the server.</div>}
      <div className="dm-prov">
        {d.providers.map(p => (
          <label key={p.id} className={'dm-card' + (mode === p.id ? ' on' : '')}>
            <input type="radio" name="dmp" checked={mode === p.id} onChange={() => { setMode(p.id); setChk(null); }} />
            <div><b>{p.title}</b> {p.free && <span className="chip ok">free</span>} {p.signup && <span className="chip">account needed</span>}
              <div className="muted small">{p.text}</div></div>
          </label>
        ))}
      </div>
      <div className="dm-form">
        <label className="small">{mode === 'own' ? 'Your domain' : 'Choose your own name'}
          <div className="dm-input">
            <input value={name} spellCheck={false} autoComplete="off" placeholder={mode === 'own' ? 'app.mysite.com' : 'myapp'} onChange={e2 => { setName(mode === 'own' ? e2.target.value.toLowerCase().trim() : cleanLabel(e2.target.value)); setChk(null); }} onBlur={() => mode !== 'own' && setName(n => n.replace(/-+$/, ''))} />
            {mode !== 'own' && <span className="muted">.{mode === 'duckdns' ? 'duckdns.org' : `${ipd}.${prov.suffix}`}</span>}
          </div></label>
        {mode === 'duckdns' && <label className="small">DuckDNS token <span className="muted">(saved only on this PC, in Secrets)</span>
          <input type="password" autoComplete="off" value={token} onChange={e2 => setToken(e2.target.value)} placeholder="from duckdns.org → your account" /></label>}
        {mode === 'duckdns' && <div className="muted small">1) sign in at duckdns.org (free) · 2) add the name “{name || 'myapp'}” · 3) paste the token here — Immersa points the name to your server.</div>}
        {mode === 'own' && <div className="muted small">At your domain's DNS: add an <b>A record</b> for this name with the value <code>{d.ip || 'the server IP'}</code>. Then press Check.</div>}
        <div className="dm-prev small">Address: <b>https://{preview}</b></div>
        {chk && <div className={'op-note small' + (chk.ok ? '' : ' warn')}>{chk.ok ? `✓ DNS is correct (${chk.host} → ${chk.ip})` : chk.why}</div>}
        <div className="row">
          <button className="mini" disabled={!!busy || !name || !d.ip} onClick={check}>{busy === 'check' ? <><i className="lt-spin" />{' Checking…'}</> : 'Check DNS'}</button>
          <button className="primary-btn" disabled={!!busy || !name || !d.ip} onClick={apply}>{busy === 'apply' ? <><i className="lt-spin" />{' Switching…'}</> : 'Use this address'}</button>
        </div>
        <div className="muted small">HTTPS is set up automatically (a free certificate). The old address stops working. {d.deployed ? '' : 'The app is not on the server yet — the address will be used at the first deploy.'}</div>
      </div>
    </div>
  );
}
