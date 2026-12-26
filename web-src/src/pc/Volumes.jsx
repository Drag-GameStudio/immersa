// DevOps → Containers → Data: the data of the app (database, uploaded files) on this PC and on the server.
// Data sets = all volumes of one name. The project uses exactly one set; any unclaimed set can be chosen with one button.
// The list is loaded once per project and machine and kept until Refresh is pressed (asking Docker over SSH is slow).
import { useEffect, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Loader, useUi } from './ui.jsx';

const cache = new Map(); // `${pid}|${target}` -> { d, at }
const OWNER = { other: 'Another project', foreign: 'Not made by Immersa' };
const day = s => (s || '').slice(0, 10);
const clock = t => new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const total = vs => vs.map(v => v.size).filter(Boolean).join(' + ');

function VolRow({ v, ask, setAsk, busy, act }) {
  const used = v.usedBy.length > 0;
  return (
    <div className="vol-row">
      <div className="vol-main"><b>{v.key || v.name}</b>{v.running && <span className="chip ok">in use</span>}</div>
      <div className="muted small vol-meta">
        <code>{v.name}</code>{v.size ? ` · ${v.size}` : ''}{v.created ? ` · created ${day(v.created)}` : ''}
        {used ? ` · used by ${v.usedBy.join(', ')}` : ' · no container uses it'}
      </div>
      {!used && (ask === v.name
        ? <span className="vol-confirm"><span className="small">The data is lost for good.</span>
          <button className="mini danger" disabled={!!busy} onClick={() => act('delete', { name: v.name })}>Yes, delete</button>
          <button className="mini" onClick={() => setAsk('')}>Cancel</button></span>
        : <button className="mini" onClick={() => setAsk(v.name)}>Delete…</button>)}
    </div>
  );
}

function DataSet({ s, warn, ...rest }) {
  const { busy, act } = rest;
  return (
    <div className={'vol-set' + (s.current ? ' cur' : '')}>
      <div className="vol-set-head">
        <div>
          <b>{s.project}</b>
          <div className="muted small">{s.volumes.length ? `${s.volumes.map(v => v.key).join(', ')} · ${total(s.volumes) || 'size unknown'} · ${day(s.created)}` : 'no volumes yet — they are created by the next deploy'}</div>
        </div>
        <span style={{ flex: 1 }} />
        {s.current
          ? <span className="chip ok">Used by this project</span>
          : <>
            {warn && <button className="ghost-btn" disabled={!!busy} onClick={() => act('dismiss', { project: s.project })} title="Keep the data, stop warning about it">Not mine</button>}
            <button className="primary-btn" disabled={!!busy} onClick={() => act('adopt', { project: s.project })}>{busy === 'adopt' + s.project ? <i className="lt-spin" /> : 'Use this data'}</button>
          </>}
      </div>
      {!s.current && warn && <div className="op-note warn small">This app has no {warn} yet: if you deploy now it starts on a NEW EMPTY database. Choose the set it should use.</div>}
      {s.volumes.map(v => <VolRow key={v.name} v={v} {...rest} />)}
    </div>
  );
}

export function VolumesPanel() {
  useCoreEvents('project');
  const { toast } = useUi();
  const pid = C.state.project?.id;
  const [target, setTarget] = useState('local');
  const key = `${pid}|${target}`;
  const [hit, setHit] = useState(() => cache.get(key) || null);
  const [e, setE] = useState(''), [loading, setLoading] = useState(false), [busy, setBusy] = useState(''), [ask, setAsk] = useState('');
  const load = () => {
    setE(''); setLoading(true);
    return C.volumesGet(target).then(d => { const x = { d, at: Date.now() }; cache.set(key, x); setHit(x); })
      .catch(x => setE(x.message)).finally(() => setLoading(false));
  };
  useEffect(() => { const c = cache.get(key) || null; setHit(c); setE(''); setAsk(''); if (!c) load(); }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = (action, body) => {
    setBusy(action + (body.project || body.name || ''));
    C.volumesAct(action, { target, ...body })
      .then(r => { toast('Volumes', r.message || 'Done', 'var(--ok)'); setAsk(''); cache.delete(`${pid}|${target === 'local' ? 'oracle' : 'local'}`); return load(); })
      .catch(x => toast('Volumes', x.message, 'var(--bad)'))
      .finally(() => setBusy(''));
  };
  const d = hit?.d;
  const missing = d?.found?.length ? d.found.map(f => f.project) : [];
  const warnKeys = p => (d.found.find(f => f.project === p)?.volumes || []).map(v => v.key).join(', ');
  const rest = d?.ok ? d.volumes.filter(v => v.owner === 'other' || v.owner === 'foreign') : [];
  return (
    <div className="dm-panel">
      <div className="sv-head">
        <h3>Volumes</h3><span className="muted small">where the app keeps its database and files</span>
        <span style={{ flex: 1 }} />
        <div className="seg">
          <button className={'mini' + (target === 'local' ? ' on' : '')} onClick={() => setTarget('local')}>This PC</button>
          <button className={'mini' + (target === 'oracle' ? ' on' : '')} onClick={() => setTarget('oracle')}>Server</button>
        </div>
        <button className="mini" disabled={loading} onClick={load}>{loading ? <><i className="lt-spin" />{' Loading…'}</> : 'Refresh'}</button>
        {hit && <span className="muted small">updated {clock(hit.at)}</span>}
      </div>
      {e && <div className="muted small">Error: {e}</div>}
      {!d && !e && <Loader />}
      {d && !d.ok && <div className="op-note warn small">{d.error}</div>}
      {d?.ok && <>
        <div className="muted small">Pick the data this app should run on. Nothing is copied or deleted when you switch; press Deploy afterwards.</div>
        {d.sets.map(s => <DataSet key={s.project} s={s} warn={missing.includes(s.project) ? warnKeys(s.project) : ''} ask={ask} setAsk={setAsk} busy={busy} act={act} />)}
        {rest.length > 0 && <>
          <div className="sv-head"><h3 style={{ fontSize: 15 }}>Other volumes on this {target === 'oracle' ? 'server' : 'PC'}</h3><span className="muted small">not available for this project</span></div>
          {rest.map(v => <div key={v.name} className="vol-other"><VolRow v={v} ask={ask} setAsk={setAsk} busy={busy} act={act} /><span className="chip">{OWNER[v.owner]}</span></div>)}
        </>}
      </>}
    </div>
  );
}
