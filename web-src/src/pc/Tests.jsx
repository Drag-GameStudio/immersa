// DevOps: saved scenario tests. Claude writes them once (tests.json inside the project); this panel runs them any time without Claude and without tokens.
import { useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { useUi } from './ui.jsx';

const { state } = C;
const ago = t => {
  if (!t) return '';
  const s = Math.max(0, (Date.now() - t) / 1000);
  return s < 60 ? 'just now' : s < 3600 ? Math.round(s / 60) + ' min ago' : s < 86400 ? Math.round(s / 3600) + ' h ago' : Math.round(s / 86400) + ' d ago';
};

export function TestsPanel() {
  useCoreEvents('project', 'busy', 'testLive');
  const { toast } = useUi();
  const [open, setOpen] = useState(null);
  const dep = ((state.project || {}).meta || {}).deploy || {};
  const suite = dep.suite || {}, last = dep.lastSuite || null;
  const live = state.testLive && !state.testLive.ended ? state.testLive : null;
  const busy = !!state.busy;
  const deployed = !!(dep.oracle?.ok || dep.local || dep.docker?.ok || dep.lastTest);
  const count = suite.count || 0;
  const byName = new Map((last?.rows || []).map(r => [r.name, r]));
  const fail = e => toast('Tests', e.message, '#ff7b72');

  const run = () => C.runSuite('auto').catch(fail);
  const write = () => {
    if (count && !window.confirm(`Claude will write the tests again and replace the ${count} saved ones. Continue?`)) return;
    C.runTask('tests').catch(fail);
  };

  return (
    <div className="hs-panel">
      <div className="sv-head"><h3>Tests</h3><span className="muted small">Claude writes the scenarios once; you run them with one button, without Claude and without tokens</span></div>

      <div className="row">
        <button className="primary-btn" disabled={busy || !count} onClick={run} title={count ? 'Runs every saved test against the running site' : 'No saved tests yet'}>▶ Run tests</button>
        <button className="ghost-btn" disabled={busy} onClick={write} title={deployed ? '' : 'Deploy the project first: tests are written against the running site'}>{count ? '✍ Rewrite with Claude' : '✍ Write tests with Claude'}</button>
        <span className="muted small">
          {count ? `${count} saved test${count === 1 ? '' : 's'}${suite.at ? ' · written ' + ago(suite.at) : ''} · file .immersa_cache/deploy/tests.json` : 'No saved tests yet.'}
        </span>
      </div>

      {!count && <p className="muted small">{deployed
        ? 'Press “Write tests with Claude”: he reads your code, writes 8–25 HTTP scenarios (sign-up, sign-in, protected pages, bad input), checks them on the running site and saves them. After that “Run tests” takes seconds.'
        : 'Deploy the project first (Deploy tab) — tests are written and checked against the running site.'}</p>}

      {live && <div className="lt-prog"><i style={{ width: live.total ? Math.min(100, (live.checks.filter(Boolean).length / live.total) * 100) + '%' : '20%' }} /></div>}
      {live && <div className="muted small">{live.phase || 'running…'}</div>}

      {last && !live && (
        <div className="row">
          <span className={'lt-state ' + (last.ok ? 'done' : 'error')}>{last.ok ? 'all passed' : `${last.rows.filter(r => !r.ok).length} failed`}</span>
          <span className="muted small">{last.rows.filter(r => r.ok).length}/{last.rows.length} · {ago(last.at)} · {last.base}</span>
        </div>
      )}

      {count > 0 && (
        <div className="lt-reqs">
          {(suite.names || []).map((name, i) => {
            const r = byName.get(name);
            const o = open === i;
            return (
              <div key={i} className="ts-row">
                <div className="row" style={{ cursor: r ? 'pointer' : 'default' }} onClick={() => r && setOpen(o ? null : i)}>
                  <b style={{ width: 18, color: !r ? 'var(--muted, #8b949e)' : r.ok ? '#3fb950' : '#ff7b72' }}>{!r ? '•' : r.ok ? '✓' : '✗'}</b>
                  <span>{name}</span>
                  {r?.mutates && <span className="muted small">creates test data</span>}
                </div>
                {o && r && <pre className="ts-detail muted small" style={{ whiteSpace: 'pre-wrap', margin: '4px 0 8px 26px' }}>{r.detail}</pre>}
              </div>
            );
          })}
          {(suite.count || 0) > (suite.names || []).length && <span className="muted small">…and {suite.count - suite.names.length} more</span>}
        </div>
      )}
      <p className="muted small">Tests create new test users on each run (names contain a random part) and never delete or change anyone else's data. The full “Test” in the Deploy tab also runs these scenarios, together with container, log and memory checks.</p>
    </div>
  );
}
