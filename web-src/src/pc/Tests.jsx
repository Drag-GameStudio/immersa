// DevOps: saved scenario tests. Claude writes them once (tests.json inside the project); this panel runs them any time without Claude and without tokens.
// They also run automatically on this PC in Docker BEFORE every deploy to a server. Settings say, per place, whether tests may create data and whether it is removed again.
import { useEffect, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { useUi } from './ui.jsx';

const { state } = C;
const ago = t => {
  if (!t) return '';
  const s = Math.max(0, (Date.now() - t) / 1000);
  return s < 60 ? 'just now' : s < 3600 ? Math.round(s / 60) + ' min ago' : s < 86400 ? Math.round(s / 3600) + ' h ago' : Math.round(s / 86400) + ' d ago';
};
const DEF = { preDeploy: true, local: { mutate: true, cleanup: false }, public: { mutate: true, cleanup: true } };

function Opt({ on, set, title, hint }) {
  return (
    <label className="switch-row" style={{ padding: '3px 0' }}>
      <span>{title}{hint && <><br /><small className="muted">{hint}</small></>}</span>
      <input type="checkbox" checked={!!on} onChange={e => set(e.target.checked)} />
    </label>
  );
}

export function TestsPanel() {
  useCoreEvents('project', 'busy', 'testLive');
  const { toast } = useUi();
  const [open, setOpen] = useState(null);
  const [st, setSt] = useState(DEF);
  const pid = state.project?.id;
  useEffect(() => { if (pid) C.testSettings(pid).then(setSt).catch(() => {}); }, [pid]);
  const dep = ((state.project || {}).meta || {}).deploy || {};
  const suite = dep.suite || {}, last = dep.lastSuite || null, pre = dep.preDeploy || null;
  const live = state.testLive && !state.testLive.ended ? state.testLive : null;
  const busy = !!state.busy;
  const deployed = !!(dep.oracle?.ok || dep.local || dep.docker?.ok || dep.lastTest);
  const count = suite.count || 0;
  const byName = new Map((last?.rows || []).map(r => [r.name, r]));
  const fail = e => toast('Tests', e.message, '#ff7b72');
  const ran = last ? last.rows.filter(r => !r.skipped) : [];

  const run = () => C.runSuite('auto').catch(fail);
  const write = () => {
    if (count && !window.confirm(`Claude will write the tests again and replace the ${count} saved ones. Continue?`)) return;
    C.runTask('tests').catch(fail);
  };
  const change = patch => {
    const next = { ...st, ...patch };
    setSt(next);
    C.setTestSettings(patch).then(setSt).catch(e => { fail(e); C.testSettings(pid).then(setSt).catch(() => {}); });
  };
  const place = (m, k) => v => change({ [m]: { ...st[m], [k]: v } });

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
        ? 'Press “Write tests with Claude”: he reads your code, writes 8–25 HTTP scenarios (sign-up, sign-in, private pages that need an account, bad input), checks them on the running site, adds clean-up steps that delete the test users again, and saves everything. After that “Run tests” takes seconds.'
        : 'Deploy the project first (Deploy tab) — tests are written and checked against the running site.'}</p>}

      {live && <div className="lt-prog"><i style={{ width: live.total ? Math.min(100, (live.checks.filter(Boolean).length / live.total) * 100) + '%' : '20%' }} /></div>}
      {live && <div className="muted small">{live.phase || 'running…'}</div>}

      {last && !live && (
        <div className="row">
          <span className={'lt-state ' + (last.ok ? 'done' : 'error')}>{last.ok ? 'all passed' : `${ran.filter(r => !r.ok).length} failed`}</span>
          <span className="muted small">{ran.filter(r => r.ok).length}/{ran.length} ran{last.rows.length > ran.length ? ` · ${last.rows.length - ran.length} skipped` : ''} · {last.mode === 'public' ? 'public site' : 'this PC'} · {ago(last.at)}</span>
        </div>
      )}
      {pre && !live && (
        <div className="muted small">Last check before deploy (on this PC, in Docker): <b style={{ color: pre.ok ? '#3fb950' : '#ff7b72' }}>{pre.ok ? 'passed' : 'failed'}</b> · {ago(pre.at)}</div>
      )}

      {count > 0 && (
        <div className="lt-reqs">
          {(suite.names || []).map((name, i) => {
            const r = byName.get(name);
            const o = open === i;
            return (
              <div key={i} className="ts-row">
                <div className="row" style={{ cursor: r ? 'pointer' : 'default' }} onClick={() => r && setOpen(o ? null : i)}>
                  <b style={{ width: 18, color: !r || r.skipped ? 'var(--muted, #8b949e)' : r.ok ? '#3fb950' : '#ff7b72' }}>{!r ? '•' : r.skipped ? '–' : r.ok ? '✓' : '✗'}</b>
                  <span>{name}</span>
                  {r?.mutates && <span className="muted small">creates test data{r.cleanup === 'done' ? ' · removed afterwards' : r.cleanup === 'off' ? ' · not removed (cleanup is off)' : r.cleanup?.startsWith('failed') ? ' · ⚠ cleanup failed' : ''}</span>}
                  {r?.skipped && <span className="muted small">skipped</span>}
                </div>
                {o && r && <pre className="ts-detail muted small" style={{ whiteSpace: 'pre-wrap', margin: '4px 0 8px 26px' }}>{r.detail}</pre>}
              </div>
            );
          })}
          {(suite.count || 0) > (suite.names || []).length && <span className="muted small">…and {suite.count - suite.names.length} more</span>}
        </div>
      )}

      <h4 style={{ margin: '16px 0 4px' }}>When the tests run</h4>
      <Opt on={st.preDeploy} set={v => change({ preDeploy: v })} title="Before every deploy to a server, run them on this PC in Docker"
        hint="The project is started locally first and tested. If a test fails, nothing is sent to the server. Needs Docker Desktop; skipped on the first deploy (no tests yet)." />
      <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', marginTop: 6 }}>
        <div style={{ flex: '1 1 260px' }}>
          <b>On this PC (Docker, before deploy)</b><br /><small className="muted">A throw-away copy: test users are harmless here.</small>
          <Opt on={st.local.mutate} set={place('local', 'mutate')} title="Run tests that create data (sign-ups, posts…)" />
          <Opt on={st.local.cleanup} set={place('local', 'cleanup')} title="Delete the test data afterwards" hint="Runs each test's clean-up steps." />
        </div>
        <div style={{ flex: '1 1 260px' }}>
          <b>On the public site (the Run tests button after a deploy)</b><br /><small className="muted">Real users and a real database.</small>
          <Opt on={st.public.mutate} set={place('public', 'mutate')} title="Run tests that create data (sign-ups, posts…)" hint="Off = those tests are skipped; private pages are then not checked." />
          <Opt on={st.public.cleanup} set={place('public', 'cleanup')} title="Delete the test data afterwards" hint="The created test user is removed again by the test's clean-up steps." />
        </div>
      </div>
      <p className="muted small">Each test signs up its own new test user (the name contains a random part) and never touches anyone else's data. If a clean-up step fails, the test shows a warning and tells you what to remove by hand. The full “Test” in the Deploy tab also runs these scenarios, together with container, log and memory checks.</p>
    </div>
  );
}
