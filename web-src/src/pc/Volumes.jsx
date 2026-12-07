// DevOps → Volumes: the data of the app (database, uploaded files) on this PC and on the server.
// Shows who owns each volume and warns when old data exists that the app is NOT using (the cause of "my database is empty after a redeploy").
import { useEffect, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Loader, useUi } from './ui.jsx';

const OWNER = {
  this: ['This project', 'ok'],
  other: ['Another project', ''],
  orphan: ['Unclaimed old data', 'warn'],
  foreign: ['Not made by Immersa', ''],
};
const day = s => (s || '').slice(0, 10);

function Found({ f, target, busy, act }) {
  const keys = f.volumes.map(v => v.key + (v.size ? ` (${v.size})` : '')).join(', ');
  return (
    <div className="op-note warn vol-found">
      <b>Old data found: {keys}</b>
      <div className="small">It belongs to no project (<code>{f.project}</code>, last changed {day(f.created)}). If this is your app's database, the app is running on a NEW EMPTY one.</div>
      <div className="vol-actions">
        <button className="primary-btn" disabled={!!busy} onClick={() => act('adopt', { project: f.project })}>{busy === 'adopt' + f.project ? '…' : 'Use this data'}</button>
        <button className="ghost-btn" disabled={!!busy} onClick={() => act('dismiss', { project: f.project })}>Start empty (keep the old data)</button>
      </div>
    </div>
  );
}

export function VolumesPanel() {
  useCoreEvents('project');
  const { toast } = useUi();
  const pid = C.state.project?.id;
  const [target, setTarget] = useState('local');
  const [d, setD] = useState(null), [e, setE] = useState(''), [busy, setBusy] = useState(''), [ask, setAsk] = useState('');
  const load = () => { setE(''); return C.volumesGet(target).then(setD).catch(x => setE(x.message)); };
  useEffect(() => { setD(null); load(); }, [pid, target]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = (action, body) => {
    setBusy(action + (body.project || body.name || ''));
    C.volumesAct(action, { target, ...body })
      .then(r => { toast('Volumes', r.message || 'Done', '#3fb950'); setAsk(''); return load(); })
      .catch(x => toast('Volumes', x.message, '#ff7b72'))
      .finally(() => setBusy(''));
  };
  return (
    <div className="dm-panel">
      <div className="sv-head">
        <h3>Volumes</h3><span className="muted small">where the app keeps its database and files</span>
        <span style={{ flex: 1 }} />
        <div className="seg">
          <button className={'mini' + (target === 'local' ? ' on' : '')} onClick={() => setTarget('local')}>This PC</button>
          <button className={'mini' + (target === 'oracle' ? ' on' : '')} onClick={() => setTarget('oracle')}>Server</button>
        </div>
        <button className="mini" onClick={() => { setD(null); load(); }}>Refresh</button>
      </div>
      {e && <div className="muted small">Error: {e}</div>}
      {!d && !e && <Loader />}
      {d && !d.ok && <div className="op-note warn small">{d.error}</div>}
      {d && d.ok && <>
        <div className="dm-now">
          <span className="muted small">Name of this project's data</span>
          <b>{d.name}</b>
          <span className="muted small">It is saved in the project folder and stays the same even if the project is re-created, so the database is never lost by a name change.</span>
        </div>
        {d.found.map(f => <Found key={f.project} f={f} target={target} busy={busy} act={act} />)}
        {d.volumes.length === 0 && <div className="muted small">No volumes on this {target === 'oracle' ? 'server' : 'PC'} yet. They appear after the first deploy.</div>}
        <div className="vol-list">
          {d.volumes.map(v => {
            const [label, tone] = OWNER[v.owner] || OWNER.foreign;
            const used = v.usedBy.length > 0;
            return (
              <div key={v.name} className={'vol-row ' + tone}>
                <div className="vol-main">
                  <b>{v.key || v.name}</b>
                  <span className={'chip ' + tone}>{label}</span>
                  {v.running && <span className="chip ok">in use</span>}
                </div>
                <div className="muted small vol-meta">
                  <code>{v.name}</code>
                  {v.size ? ` · ${v.size}` : ''}{v.created ? ` · created ${day(v.created)}` : ''}
                  {used ? ` · used by ${v.usedBy.join(', ')}` : ' · no container uses it'}
                </div>
                {!used && (ask === v.name
                  ? <span className="vol-confirm"><span className="small">The data is lost for good.</span>
                    <button className="mini danger" disabled={!!busy} onClick={() => act('delete', { name: v.name })}>Yes, delete</button>
                    <button className="mini" onClick={() => setAsk('')}>Cancel</button></span>
                  : <button className="mini" onClick={() => setAsk(v.name)}>Delete…</button>)}
              </div>
            );
          })}
        </div>
      </>}
    </div>
  );
}
