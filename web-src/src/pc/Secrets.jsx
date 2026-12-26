// Secrets (API keys, tokens, passwords): the DevOps "Secrets" tab and the key dialog of the chat.
// Values live only on this PC (deploy/.env + user-secrets.json), never in git and never in the chat. Claude sees the names only.
import { useEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import { Ico } from './icons.jsx';
import { useUi } from './ui.jsx';

const STATE_TXT = { set: 'set', auto: 'generated for you', needed: 'needed by the app', empty: 'empty' };
// what a key looks like → the variable it usually goes into (only a suggestion for the name field)
const GUESS = [[/^sk-ant-/, 'ANTHROPIC_API_KEY'], [/^sk-/, 'OPENAI_API_KEY'], [/^(gh[pousr]_|github_pat_)/, 'GITHUB_TOKEN'], [/^xkeysib-/, 'BREVO_API_KEY'], [/^SG\./, 'SENDGRID_API_KEY'],
  [/^(sk|rk)_(live|test)_/, 'STRIPE_SECRET_KEY'], [/^AIza/, 'GOOGLE_API_KEY'], [/^xox[baprs]-/, 'SLACK_TOKEN'], [/^hf_/, 'HF_TOKEN'], [/^\d{8,10}:[\w-]{30,}$/, 'TELEGRAM_BOT_TOKEN']];
const guess = v => (GUESS.find(([rx]) => rx.test((v || '').trim())) || [])[1] || '';
const cleanName = s => s.toUpperCase().replace(/[^A-Z0-9_]/g, '_').replace(/^(\d)/, '_$1').slice(0, 64);

/** The key button of the chat opens this: the key goes straight to the secret store, the chat only gets "saved NAME". */
export function KeyDialog() {
  const { closeModal, toast } = useUi();
  const [name, setName] = useState(''), [val, setVal] = useState(''), [what, setWhat] = useState(''), [wire, setWire] = useState(true), [busy, setBusy] = useState(false);
  const touched = useRef(false);
  const onVal = v => { setVal(v); if (!touched.current) setName(guess(v)); };
  const save = async () => {
    const n = cleanName(name.trim());
    if (!n || !val.trim()) { toast('Key', 'Give the variable a name and paste the key.', 'var(--bad)'); return; }
    setBusy(true);
    try {
      await C.secretPut(n, val.trim());
      setVal('');
      closeModal();
      toast('Saved', `${n} is stored on this PC — not in Git, not in the chat.`, 'var(--ok)');
      if (wire) await C.sendChat({ text: `I saved the secret ${n}${what.trim() ? ` (${what.trim()})` : ''}. Wire it into the app where it is needed: read it from the environment variable ${n}, add the name to .env.example and pass it to the containers. You do not see the value — do not ask for it.` });
    } catch (e) { toast('Error', e.message, 'var(--bad)'); setBusy(false); }
  };
  return (
    <>
      <h3 style={{ marginTop: 0 }}>Add an API key</h3>
      <p className="muted small">The key is saved only on this PC: it never appears in the chat history, never goes to Git or GitHub, and Claude sees just its name. Claude then connects it where it is needed.</p>
      <div className="sc-form">
        <label>Key<input type="password" autoComplete="off" autoFocus value={val} onChange={e => onVal(e.target.value)} placeholder="Paste the key" /></label>
        <label>Variable name<input value={name} onChange={e => { touched.current = true; setName(cleanName(e.target.value)); }} placeholder="e.g. OPENAI_API_KEY" spellCheck={false} /></label>
        <label>What is it for? <span className="muted">(optional)</span><input value={what} onChange={e => setWhat(e.target.value)} placeholder="e.g. sending e-mails" /></label>
      </div>
      <label className="sc-check"><input type="checkbox" checked={wire} onChange={e => setWire(e.target.checked)} /> Ask Claude to connect it to the app</label>
      <div className="row"><button className="primary-btn" disabled={busy} onClick={save}>{busy ? <><i className="lt-spin" />{' Saving…'}</> : 'Save key'}</button><button onClick={closeModal}>Cancel</button></div>
    </>
  );
}

function Row({ s, reload, flash }) {
  const { toast } = useUi();
  const [shown, setShown] = useState(''), [edit, setEdit] = useState(false), [v, setV] = useState(''), [busy, setBusy] = useState(false), [ask, setAsk] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  const run = (p, msg) => { setBusy(true); p.then(() => { flash(); reload(); if (msg) toast('Secrets', msg, 'var(--ok)'); }).catch(e => toast('Error', e.message, 'var(--bad)')).finally(() => { setBusy(false); setEdit(false); setV(''); setAsk(false); }); };
  const show = () => {
    if (shown) { setShown(''); return; }
    C.secretReveal(s.name).then(r => { setShown(r.value || '(empty)'); clearTimeout(timer.current); timer.current = setTimeout(() => setShown(''), 8000); }).catch(e => toast('Error', e.message, 'var(--bad)'));
  };
  return (
    <div className={'sc-row ' + s.state}>
      <code className="sc-name">{s.name}</code>
      <span className={'sc-src ' + s.source.replace(' ', '-')}>{s.source}</span>
      {edit ? (
        <span className="sc-edit"><input type="password" autoComplete="off" autoFocus value={v} onChange={e => setV(e.target.value)} placeholder="New value" onKeyDown={e => e.key === 'Enter' && v.trim() && run(C.secretPut(s.name, v.trim()), s.name + ' updated')} />
          <button className="mini primary-btn" disabled={busy || !v.trim()} onClick={() => run(C.secretPut(s.name, v.trim()), s.name + ' updated')}>Save</button><button className="mini" onClick={() => { setEdit(false); setV(''); }}>Cancel</button></span>
      ) : (
        <span className={'sc-val' + (shown ? ' open' : '')}>{shown || (s.state === 'set' || s.state === 'auto' ? (s.hint || '••••') : <i>{STATE_TXT[s.state]}</i>)}</span>
      )}
      {!edit && (
        <span className="sc-act">
          {(s.state === 'set' || s.state === 'auto') && <button className="mini" onClick={show}>{shown ? 'Hide' : 'Show'}</button>}
          <button className="mini" onClick={() => setEdit(true)}>{s.state === 'set' || s.state === 'auto' ? 'Change' : 'Set'}</button>
          {s.sensitive && <button className="mini" disabled={busy} title="Put a new random value" onClick={() => run(C.secretGenerate(s.name), s.name + ' regenerated')}>Random</button>}
          {s.canDelete && (ask ? <button className="mini bad" disabled={busy} onClick={() => run(C.secretDelete(s.name), s.name + ' removed')}>Really remove?</button> : <button className="mini" onClick={() => { setAsk(true); setTimeout(() => setAsk(false), 4000); }}>Remove</button>)}
        </span>
      )}
    </div>
  );
}

export function SecretsPanel({ goDeploy }) {
  const { toast } = useUi();
  const pid = C.state.project?.id;
  const [data, setData] = useState(null), [err, setErr] = useState(''), [name, setName] = useState(''), [val, setVal] = useState(''), [busy, setBusy] = useState(false);
  const [bulk, setBulk] = useState(''), [showBulk, setShowBulk] = useState(false), [changed, setChanged] = useState(false);
  const load = () => C.secretsList().then(d => { setData(d); setErr(''); }).catch(e => setErr(e.message));
  useEffect(() => { setData(null); setChanged(false); if (pid) load(); }, [pid]); // eslint-disable-line react-hooks/exhaustive-deps
  const add = () => {
    const n = cleanName(name.trim());
    if (!n || !val.trim()) return;
    setBusy(true);
    C.secretPut(n, val.trim()).then(d => { setData(d); setName(''); setVal(''); setChanged(true); toast('Secrets', n + ' saved', 'var(--ok)'); }).catch(e => toast('Error', e.message, 'var(--bad)')).finally(() => setBusy(false));
  };
  const addBulk = () => {
    setBusy(true);
    C.secretsBulk(bulk).then(d => { setData(d); setBulk(''); setShowBulk(false); setChanged(true); toast('Secrets', `${d.added.length} saved`, 'var(--ok)'); }).catch(e => toast('Error', e.message, 'var(--bad)')).finally(() => setBusy(false));
  };
  const rows = data?.secrets || [];
  const unused = ((C.state.project?.meta?.hygiene || {}).items || []).filter(f => f.kind === 'secret' && rows.some(r => r.name === f.target)).map(f => f.target);
  const needed = rows.filter(r => r.state === 'needed').length;
  return (
    <div className="hs-panel sc-panel">
      <div className="sv-head"><h3>Secrets</h3><span className="muted small">API keys, tokens and passwords of this app — saved only on this PC, never in Git or in the chat</span></div>
      {err && <div className="hs-err small">{err}</div>}
      {data?.git?.length > 0 && <div className="sc-warn small"><Ico n="alert" size={13} /> These files with secrets are already inside this project's Git history: <code>{data.git.join(', ')}</code>. Remove them from Git and replace the keys — anything that was pushed before is no longer private.</div>}
      {needed > 0 && <div className="sc-warn soft small">{needed} variable{needed > 1 ? 's are' : ' is'} read by the app but still empty — set {needed > 1 ? 'them' : 'it'} below.</div>}
      {unused.length > 0 && <div className="muted small">Nothing in the project uses: {unused.join(', ')}. Delete {unused.length === 1 ? 'it' : 'them'} if you no longer need {unused.length === 1 ? 'it' : 'them'}.</div>}
      {changed && (
        <div className="sc-note small">Saved. The running site gets the new values with the next update.
          <button className="mini primary-btn" onClick={goDeploy}>Go to Deploy</button></div>
      )}
      <div className="sc-list">
        {data && !rows.length && <div className="muted small">No variables yet. Add the first key below, or press the key button in the chat and paste it there.</div>}
        {rows.map(r => <Row key={r.name} s={r} reload={load} flash={() => setChanged(true)} />)}
      </div>
      <div className="sc-add">
        <input className="sc-n" value={name} onChange={e => setName(cleanName(e.target.value))} placeholder="NAME, e.g. STRIPE_SECRET_KEY" spellCheck={false} />
        <input className="sc-v" type="password" autoComplete="off" value={val} onChange={e => { setVal(e.target.value); if (!name) setName(guess(e.target.value)); }} onKeyDown={e => e.key === 'Enter' && add()} placeholder="Value" />
        <button className="primary-btn" disabled={busy || !name.trim() || !val.trim()} onClick={add}>Add</button>
        <button className="mini" onClick={() => setShowBulk(!showBulk)}>{showBulk ? 'Close' : 'Paste a .env file'}</button>
      </div>
      {showBulk && (
        <div className="sc-bulk">
          <textarea rows={5} value={bulk} onChange={e => setBulk(e.target.value)} placeholder={'OPENAI_API_KEY=sk-…\nSMTP_PASSWORD=…'} spellCheck={false} />
          <button className="primary-btn" disabled={busy || !bulk.trim()} onClick={addBulk}>Save all</button>
        </div>
      )}
      <div className="muted small">Claude sees only the names. Keys you paste into the chat are cut out of the message automatically and saved here. If a key ever lands in a code file, it is kept out of the saved version.</div>
    </div>
  );
}
