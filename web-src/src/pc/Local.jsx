// DevOps → Deploy: "Run on this PC" — start the app in Docker here to try it before it goes to the server.
// With the Docker files in place it is a plain script (no AI, no tokens, no server); the first time Claude writes the files.
import { useEffect, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { StopBtn, useUi } from './ui.jsx';

export function LocalCard({ goTests }) {
  useCoreEvents('project', 'busy');
  const { toast } = useUi();
  const p = C.state.project, busy = C.state.busy;
  const dk = p?.meta?.deploy?.docker || {};
  const [st, setSt] = useState(null);           // { running, tunnel } from Docker, not from the saved state (the PC may have restarted)
  const [working, setWorking] = useState('');
  const pid = p?.id;
  const poll = () => (pid && !working ? C.hostingStatus().then(setSt).catch(() => setSt(null)) : null);
  useEffect(() => { setSt(null); poll(); const t = setInterval(() => !document.hidden && !C.state.busy && poll(), 8000); return () => clearInterval(t); }, [pid, busy, working]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!p) return null;
  const block = C.deployBlock('docker');
  const running = st ? st.running === true : !!dk.running;
  const port = dk.port, url = port ? `http://localhost:${port}` : '';
  const pub = (p.meta?.deploy?.cloud?.urls || []).find(u => u.url)?.url;
  const first = !dk.ok;
  const start = () => { C.runLocal().then(() => { C.setChatOpen(true); toast('This PC', first ? 'Claude writes the Docker files and starts the app here.' : 'Building and starting the app on this PC…', 'var(--ok)'); }).catch(e => toast('This PC', e.message, 'var(--bad)')); };
  const stop = () => { setWorking('stop'); C.hostingDown().then(() => { toast('This PC', 'The app is stopped. Its data stays.', 'var(--mut)'); return poll(); }).catch(e => toast('This PC', e.message, 'var(--bad)')).finally(() => setWorking('')); };
  const tests = () => C.runTest('local').then(() => { C.setChatOpen(true); toast('Tests', 'Running the saved tests on this PC…', 'var(--ok)'); }).catch(e => toast('Tests', e.message, 'var(--bad)'));
  return (
    <div className="sv-card hs-deploy local-card">
      <div className="sv-top">
        <b>Run on this PC</b>
        <span className="muted small">try the app here first — nothing is sent to a server</span>
      </div>
      <div className="hs-step row">
        {busy
          ? <><i className="lt-spin" /><b>{busy.title}…</b><span style={{ flex: 1 }} /><button className="ghost-btn" onClick={() => C.setChatOpen(true)}>Details</button><StopBtn /></>
          : <>
            <i className={'gl-dot ' + (running ? 'g-ok' : 'g-warn')} />
            <b className="small">{running ? 'Running' : first ? 'Not started yet' : 'Stopped'}</b>
            <button className="primary-btn" disabled={!!block || !!working} title={block || ''} onClick={start}>{running ? 'Rebuild and restart' : first ? 'Run on this PC (AI)' : 'Run on this PC'}</button>
            {running && <button className="ghost-btn" disabled={!!working} onClick={stop}>{working === 'stop' ? <><i className="lt-spin" />{' Stopping…'}</> : 'Stop'}</button>}
            {running && url && <a className="ghost-btn" href={url} target="_blank" rel="noreferrer">Open {url.replace('http://', '')}</a>}
            {running && <button className="ghost-btn" onClick={tests}>Run tests here</button>}
            {goTests && <button className="ghost-btn" onClick={goTests}>Test results</button>}
          </>}
      </div>
      {block && !busy && <div className="muted small">{block}</div>}
      {!busy && running && pub && <div className="small">Public test link: <a href={pub} target="_blank" rel="noreferrer">{pub.replace('https://', '')}</a></div>}
      <div className="muted small">
        {first ? 'The first run lets Claude write the Docker files (uses tokens). After that “Run on this PC” is a plain script: no AI, no tokens.'
          : 'A plain script: it builds the images and starts the containers. No AI, no tokens.'}
        {' '}This copy has its own data (Docker volumes on this PC); the server&rsquo;s database is never touched.
      </div>
    </div>
  );
}
