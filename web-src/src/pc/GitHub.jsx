// GitHub for the open project: publish, push, pull, pull request, the state of the checks. Shown above the version history (Code → Versions).
import { useEffect, useRef, useState } from 'react';
import * as C from '../core.js';
import { Ico } from './icons.jsx';
import { useCoreEvent, useCoreEvents } from '../hooks.js';
import { useUi } from './ui.jsx';

const { state } = C;
const OK = 'var(--ok)', BAD = 'var(--bad)', WARN = 'var(--warn)';
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
const Link = ({ href, children }) => <a href={href} target="_blank" rel="noreferrer">{children}</a>;

function Confirm({ text, yes, onYes }) {
  const { closeModal } = useUi();
  return <><h3 style={{ marginTop: 0 }}>This would be public</h3><p>{text}</p>
    <div className="row" style={{ justifyContent: 'flex-end' }}><button onClick={closeModal}>Cancel</button><button className="danger" onClick={() => { closeModal(); onYes(); }}>{yes}</button></div></>;
}

function PrForm({ branch, onGo }) {
  const { closeModal } = useUi();
  const [title, setTitle] = useState(''), [body, setBody] = useState('');
  return (
    <form onSubmit={e => { e.preventDefault(); if (title.trim()) { closeModal(); onGo({ title, body }); } }}>
      <h3 style={{ marginTop: 0 }}>Open a pull request</h3>
      <p className="muted">Your current state is saved as a version and proposed on GitHub{branch ? <> (from the branch <code>{branch}</code>; on the main branch a new branch is made first)</> : ''}. Nothing is merged by itself.</p>
      <label>Title<input autoFocus value={title} onChange={e => setTitle(e.target.value)} maxLength={250} style={{ width: '100%' }} /></label>
      <label style={{ display: 'block', marginTop: 8 }}>What changes and why (optional)<textarea value={body} onChange={e => setBody(e.target.value)} rows={5} style={{ width: '100%' }} /></label>
      <div className="row" style={{ justifyContent: 'flex-end', marginTop: 10 }}><button type="button" onClick={closeModal}>Cancel</button><button className="primary-btn" disabled={!title.trim()}>Open pull request</button></div>
    </form>
  );
}

export function GitHubCard() {
  useCoreEvents('project', 'busy');
  const { toast, setModal } = useUi();
  const [g, setG] = useState(null), [acc, setAcc] = useState(null), [wait, setWait] = useState('');
  const [name, setName] = useState(''), [priv, setPriv] = useState(true), [link, setLink] = useState(false);
  const pid = state.project?.id;
  const load = full => { if (pid) C.githubState(full).then(r => { setG(r); setName(n => n || r.suggest || ''); }).catch(() => {}); };
  useEffect(() => { setG(null); setName(''); setLink(false); load(false); load(true); C.githubAccount().then(setAcc).catch(() => {}); }, [pid]); // eslint-disable-line react-hooks/exhaustive-deps
  useCoreEvent('history', useRef(() => load(false)).current);
  if (!g || !g.available || g.readonly) return null;
  const run = (action, body = {}) => {
    setWait(action);
    C.githubDo(action, body).then(r => { toast('GitHub', r.text || 'Done', OK, r.url ? () => window.open(r.url, '_blank', 'noopener') : undefined); load(true); })
      .catch(e => {
        if (e.status === 428) setModal(<Confirm text={e.message} yes={action === 'create' ? 'Create a public repository' : 'Push anyway'} onYes={() => run(action, { ...body, confirm: true })} />);
        else { toast('GitHub', e.message, BAD); load(false); }
      }).finally(() => setWait(''));
  };
  const busy = !!wait || !!state.busy;
  const key = () => C.askKey('IMMERSA_GITHUB_TOKEN', 'Immersa needs it to publish your project and to push to it.');
  const ck = g.check, ckCol = !ck ? '' : ck.state === 'success' ? OK : ['failure', 'timed_out', 'startup_failure'].includes(ck.state) ? BAD : WARN;
  return (
    <div className="sv-card" style={{ padding: 10, marginBottom: 10 }}>
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <b>GitHub</b>
        {g.repo ? <Link href={g.url}>{g.repo}</Link> : <span className="muted small">not published</span>}
        {g.private === true && <span className="chip">private</span>}{g.private === false && <span className="chip">public</span>}
        <span style={{ flex: 1 }} />
        <span className="muted small">{acc?.signedIn ? `signed in as ${acc.login}` : acc ? 'not signed in' : ''}</span>
        {acc && !acc.signedIn && <button className="mini" onClick={key}><Ico n="key" size={12} /> Add a token</button>}
      </div>
      {acc?.error && <div className="small" style={{ color: WARN }}>{acc.error}</div>}

      {!g.repo && !link && <>
        <form className="row" style={{ gap: 8, marginTop: 8, flexWrap: 'wrap' }} onSubmit={e => { e.preventDefault(); run('create', { name, private: priv }); }}>
          <input value={name} onChange={e => setName(e.target.value)} aria-label="Repository name" placeholder="repository name" style={{ flex: '1 1 160px', minWidth: 0 }} />
          <label className="row" style={{ gap: 4 }}><input type="checkbox" checked={priv} onChange={e => setPriv(e.target.checked)} /> Private</label>
          <button className="primary-btn" disabled={busy || !acc?.signedIn || !name.trim()} title={acc?.signedIn ? 'Creates the repository and pushes every version' : 'Add a token first'}>{wait === 'create' ? 'Publishing…' : 'Publish'}</button>
        </form>
        <button className="ghost small" style={{ padding: 0, marginTop: 6 }} onClick={() => { setLink(true); setName(''); }}>Connect an existing repository instead</button>
      </>}
      {!g.repo && link && <form className="row" style={{ gap: 8, marginTop: 8, flexWrap: 'wrap' }} onSubmit={e => { e.preventDefault(); run('link', { name }); }}>
        <input autoFocus value={name} onChange={e => setName(e.target.value)} aria-label="Repository address" placeholder="https://github.com/owner/name" style={{ flex: '1 1 200px', minWidth: 0 }} />
        <button className="primary-btn" disabled={busy || !name.trim()}>{wait === 'link' ? 'Connecting…' : 'Connect'}</button>
        <button type="button" onClick={() => { setLink(false); setName(g.suggest || ''); }}>Back</button>
      </form>}

      {g.repo && <>
        <div className="small" style={{ marginTop: 4 }}>
          <code>{g.branch || 'an old version'}</code>{' '}
          {!g.published ? <span style={{ color: WARN }}>is not on GitHub yet</span> : !g.ahead && !g.behind ? <span style={{ color: OK }}>is up to date</span>
            : <span style={{ color: WARN }}>{[g.ahead ? `${plural(g.ahead, 'version')} to push` : '', g.behind ? `${plural(g.behind, 'commit')} to pull` : ''].filter(Boolean).join(', ')}</span>}
          {ck && <> · checks: {ck.url ? <Link href={ck.url}><b style={{ color: ckCol }}>{ck.state.replace(/_/g, ' ')}</b></Link> : ck.state}</>}
        </div>
        {g.error && <div className="small" style={{ color: BAD, marginTop: 4 }}>{g.error}</div>}
        {(g.pulls || []).map(p => <div key={p.number} className="small" style={{ marginTop: 2 }}>Pull request <Link href={p.url}>#{p.number} {p.title}</Link></div>)}
        <div className="row" style={{ gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
          <button className="primary-btn" disabled={busy || (g.published && !g.ahead && !g.error)} onClick={() => run('push')}>{wait === 'push' ? 'Pushing…' : 'Push'}</button>
          <button className="ghost-btn" disabled={busy} onClick={() => run('pull')}>{wait === 'pull' ? 'Pulling…' : 'Pull'}</button>
          <button className="ghost-btn" disabled={busy || !acc?.signedIn} onClick={() => setModal(<PrForm branch={g.branch} onGo={b => run('pr', b)} />)}>{wait === 'pr' ? 'Opening…' : 'Pull request…'}</button>
          <span style={{ flex: 1 }} />
          <button className="mini" disabled={busy} onClick={() => { if (confirm('Disconnect the project from GitHub?\n\nThe repository on GitHub and your files stay as they are.')) run('unlink'); }}>Disconnect</button>
        </div>
        <label className="row small" style={{ gap: 6, marginTop: 6 }}><input type="checkbox" checked={!!g.auto} disabled={busy} onChange={e => run('auto', { auto: e.target.checked })} /> Push every saved version by itself</label>
      </>}
    </div>
  );
}
