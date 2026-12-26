// DevOps: saved scenario tests. Claude writes them once (tests.json inside the project); this panel runs them any time without Claude and without tokens.
// They also run automatically on this PC in Docker BEFORE every deploy to a server. Settings say, per place, whether tests may create data and whether it is removed again.
import { useEffect, useState } from 'react';
import * as C from '../core.js';
import { Ico } from './icons.jsx';
import { useCoreEvents } from '../hooks.js';
import { useUi } from './ui.jsx';
import { CoverageMap } from './CoverageMap.jsx';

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

const PLACES = [['local', 'This PC (Docker)', 'runs before every deploy'], ['public', 'Server (public site)', 'runs with the button, and after a deploy']];
const rowOf = (run, name) => (run?.rows || []).find(r => r.name === name) || null;
const col = r => (!r || r.skipped ? 'var(--mut)' : r.ok ? 'var(--ok)' : r.ignored ? 'var(--warn)' : 'var(--bad)');
const Mark = ({ r }) => <b style={{ width: 92, textAlign: 'center', color: col(r) }} title={r?.skipped ? 'skipped' : r ? (r.ok ? 'passed' : r.ignored ? 'failed, but ignored by you' : 'failed') : 'not run yet'}>{!r ? '·' : r.skipped ? '–' : r.ok ? '✓' : r.ignored ? '~' : '✗'}</b>;
const cleanupNote = (a, b) => {
  const c = [a, b].filter(Boolean).map(r => r.cleanup);
  return c.some(x => x?.startsWith('failed')) ? ' · cleanup failed' : c.includes('done') ? ' · removed afterwards' : c.includes('off') ? ' · not removed (cleanup off)' : '';
};

// Shown when tests failed on this PC: let Claude fix them, or stop them from blocking the deploy.
function FixBar({ names, toast }) {
  const [wait, setWait] = useState(false);
  if (!names?.length) return null;
  const go = f => { setWait(true); f().catch(e => toast('Tests', e.message, 'var(--bad)')).finally(() => setWait(false)); };
  return (
    <div className="row" style={{ marginTop: 8, gap: 8, flexWrap: 'wrap' }}>
      <button className="primary-btn" disabled={wait || !!state.busy} onClick={() => go(() => C.fixTests(names))}
        title="Claude reads the failures, fixes the project (or a wrong test), then the project is rebuilt here and the tests run again">Fix all with Claude ({names.length})</button>
      <button className="ghost-btn" disabled={wait} onClick={() => go(() => C.ignoreTests(names, true))}
        title="These tests still run and stay visible, but a failure no longer stops a deploy. You can bring them back below.">Ignore ({names.length})</button>
    </div>
  );
}

function PlaceCard({ mode, title, sub, run, live, toast, onShow }) {
  const rows = run?.rows || [], ran = rows.filter(r => !r.skipped && !r.na), okN = ran.filter(r => r.ok || r.ignored).length;
  const bad = ran.filter(r => !r.ok && !r.ignored), nIgn = ran.filter(r => r.ignored).length;
  return (
    <div className="sv-card" style={{ flex: '1 1 300px', padding: 10 }}>
      <div className="row"><b>{title}</b><span className="muted small">{sub}</span></div>
      {live ? (
        <>
          <div className="lt-prog"><i style={{ width: live.total ? Math.min(100, (live.checks.filter(Boolean).length / live.total) * 100) + '%' : '20%' }} /></div>
          <div className="muted small">{live.phase || 'running…'}</div>
        </>
      ) : !run ? <div className="muted small" style={{ marginTop: 4 }}>{mode === 'local' ? 'Not run yet. It runs by itself before the next deploy to a server.' : 'Not run yet. Press “Run tests” after the site is deployed.'}</div> : (
        <>
          <div className="row" style={{ marginTop: 4 }}>
            <span className={'lt-state ' + (run.ok ? 'done' : 'error')}>{run.ok ? 'all passed' : `${bad.length} failed`}</span>
            <span className="muted small">{okN} of {ran.length} passed{nIgn ? ` · ${nIgn} ignored` : ''}{rows.some(r => r.skipped) ? ` · ${rows.filter(r => r.skipped).length} skipped` : ''} · {ago(run.at)}</span>
          </div>
          {run.history?.length > 1 && <div style={{ display: 'flex', gap: 2, marginTop: 6 }} title="Last runs, oldest first">
            {run.history.map((h, i) => <i key={i} style={{ width: 10, height: 10, borderRadius: 2, background: h.ok ? 'var(--ok)' : 'var(--bad)', opacity: 0.35 + 0.65 * ((i + 1) / run.history.length) }} title={`${h.passed}/${h.ran} · ${ago(h.at)}`} />)}
          </div>}
          {!ran.length && <div className="small" style={{ color: 'var(--bad)', marginTop: 3 }}>Nothing was checked here.</div>}
          {bad.slice(0, 3).map((r, i) => <button key={i} className="small ts-badline" title="Show it in the list below" onClick={onShow}>✗ {r.name.replace(/^[a-z]+:\s*/i, '')}: {String(r.detail).split('\n')[0].slice(0, 110)}</button>)}
          {bad.length > 3 && <button className="small ts-badline" onClick={onShow}>…and {bad.length - 3} more</button>}
          {mode === 'local' && <FixBar names={bad.map(r => r.tname || r.name)} toast={toast} />}
        </>
      )}
    </div>
  );
}

// A small card for the Deploy tab: the check that runs on this PC before a deploy to a server, live and the last result.
export function PreDeployCard({ goTests }) {
  useCoreEvents('project', 'testLive');
  const { toast } = useUi();
  const dep = ((state.project || {}).meta || {}).deploy || {};
  const live = state.testLive && !state.testLive.ended && state.testLive.target === 'local' ? state.testLive : null;
  const pre = dep.preDeploy;
  if (!live && !pre) return null;
  return (
    <div className="sv-card" style={{ padding: 10, marginBottom: 10 }}>
      <div className="row">
        <b>Tests before deploy</b><span className="muted small">the project is started in Docker on this PC and tested first; a failure stops the deploy</span>
        <span style={{ flex: 1 }} />
        <button className="mini" onClick={goTests}>Open results</button>
      </div>
      {live ? <>
        <div className="lt-prog"><i style={{ width: live.total ? Math.min(100, (live.checks.filter(Boolean).length / live.total) * 100) + '%' : '20%' }} /></div>
        <div className="muted small">{live.phase || 'starting the project in Docker…'}</div>
        {live.checks.filter(c => c && !c.ok).slice(0, 3).map((c, i) => <div key={i} className="small" style={{ color: 'var(--bad)' }}>✗ {c.name.replace(/^scenario: /, '')}</div>)}
      </> : (
        <div className="small" style={{ marginTop: 4 }}>
          <b style={{ color: pre.ok ? 'var(--ok)' : 'var(--bad)' }}>{pre.ok ? '✓ passed' : '✗ failed'}</b>
          <span className="muted"> · {pre.passed}/{pre.ran} tests{pre.skipped ? ` (${pre.skipped} skipped)` : ''} · {ago(pre.at)}{pre.ignored ? ` · ${pre.ignored} ignored` : ''}{pre.ok ? '' : ' · nothing was sent to the server'}</span>
          {!pre.ok && pre.failed?.length > 0 && <>
            {pre.failed.slice(0, 3).map((n, i) => <div key={i} className="small" style={{ color: 'var(--bad)', marginTop: 2 }}>✗ {String(n).replace(/^[a-z]+:\s*/i, '')}</div>)}
            {pre.failed.length > 3 && <div className="muted small">…and {pre.failed.length - 3} more</div>}
            <FixBar names={pre.failed} toast={toast} />
          </>}
        </div>
      )}
    </div>
  );
}

const GROUPS = {
  setup: ['Test account', 'The account the tests use is created once and removed at the end'],
  smoke: ['Is the site up?', 'Pages open, health check answers'],
  auth: ['Sign-up and sign-in', 'Registration, login, wrong passwords'],
  authz: ['Who can see what', 'Private pages need a login, one user cannot touch another one’s data'],
  crud: ['Create, read, change, delete', 'The main things the app does with its data'],
  validation: ['Bad input is rejected', 'Empty or broken data gets a clear error, not a crash'],
  errors: ['Clean errors', 'Unknown pages and ids answer politely, nothing internal leaks'],
  security: ['Security', 'Nothing secret in answers, safe headers'],
  cleanup: ['Clean-up after the tests', 'Whether the tests left their data in the database'],
  performance: ['Speed', 'Main pages answer fast enough'],
};
const gName = g => (GROUPS[g] || [g ? g[0].toUpperCase() + g.slice(1) : 'Other'])[0];
const human = n => String(n).replace(/^auto\s+[a-z]+:\s*/i, '').replace(/^[a-z]+:\s*/i, '');
const isAuto = n => /^auto\s/i.test(String(n));

/** Plain words for a technical failure line: “POST /x → 429 (5 ms), expected 401: {…}”. */
function explain(detail) {
  const first = String(detail || '').split('\n')[0];
  const m = first.match(/^([A-Z]+ \S+) → (\d{3}).*?, expected ([^:]+):/);
  if (m) {
    const [, req, got, exp] = m;
    const hint = got === '429' ? 'The site limits requests and does not know the test key. “Fix all with Claude” adds it.'
      : got === '500' ? 'The site crashed instead of answering properly.'
      : got === '405' ? 'That request type is not supported there — the endpoint may not exist in the deployed version.'
      : got === '404' ? 'The page or record was not found.' : got === '401' || got === '403' ? 'The site refused access.' : '';
    return { title: `${req}: expected ${exp.trim()}, the site answered ${got}`, hint };
  }
  const m2 = first.match(/^(.*?): (.*)$/);
  return { title: first.slice(0, 160), hint: m2 ? '' : '' };
}

const blocked = x => [x.rl, x.rp].some(r => r && r.blocked);
const status = (rl, rp) => {
  const all = [rl, rp].filter(Boolean).filter(r => !r.skipped), rs = all.filter(r => !r.na);
  if (!rs.length) return all.length ? 'na' : 'none';
  if (rs.some(r => !r.ok && !r.ignored)) return 'bad';
  if (rs.some(r => !r.ok && r.ignored)) return 'ign';
  return 'ok';
};
const SCOL = { ok: 'var(--ok)', bad: 'var(--bad)', ign: 'var(--warn)', none: 'var(--mut)', na: 'var(--mut)' };
const SICO = { ok: '✓', bad: '✗', ign: '~', none: '·', na: '–' };

/** One sentence that says how things are. */
function Verdict({ runs, cov, count }) {
  if (!count) return null;
  const pl = Object.entries(runs).filter(([, r]) => r?.rows);
  const bad = pl.reduce((n, [, r]) => n + r.rows.filter(x => !x.skipped && !x.ok && !x.ignored).length, 0);
  const total = pl.length ? Math.max(...pl.map(([, r]) => r.rows.filter(x => !x.skipped && !x.na).length)) : 0;
  const head = !pl.length ? ['Not tested yet', 'Press “Run tests” to check the site.', SCOL.none]
    : bad ? [`${bad} thing${bad === 1 ? '' : 's'} need${bad === 1 ? 's' : ''} attention`, 'Open the red lines below. “Fix all with Claude” can repair them.', SCOL.bad]
      : ['Everything works', `${total} checks passed${pl.length === 2 ? ' on this PC and on the server' : pl[0][0] === 'public' ? ' on the server' : ' on this PC'}.`, SCOL.ok];
  const pct = cov && cov.total ? Math.round((cov.covered / cov.total) * 100) : null;
  return (
    <div className="sv-card" style={{ padding: 14, margin: '12px 0', borderLeft: `4px solid ${head[2]}` }}>
      <div style={{ fontSize: 18, fontWeight: 700, color: head[2] }}>{head[0]}</div>
      <div className="muted">{head[1]}</div>
      {pct != null && (
        <div style={{ marginTop: 8 }} title={cov.uncovered?.length ? 'Not covered: ' + cov.uncovered.join(', ') : 'Every known endpoint has a test that uses it'}>
          <div className="muted small">Your tests really use {cov.covered} of {cov.total} functions of the app ({pct}%, minimum {cov.target || 80}%){cov.negative ? ` · ${cov.negative} also checked with wrong input or no rights` : ''}</div>
          <div style={{ height: 6, background: 'var(--line)', borderRadius: 3, marginTop: 3 }}><i style={{ display: 'block', height: 6, width: pct + '%', borderRadius: 3, background: pct >= (cov.target || 80) ? 'var(--ok)' : 'var(--warn)' }} /></div>
        </div>
      )}
    </div>
  );
}

/** Is the suite itself any good? Measured by code (services/agent/quality.py): real coverage, tests that prove nothing, a stack that is not like production. */
function Quality({ q, cov, onRaise, busy }) {
  const [open, setOpen] = useState(false);
  if (!q) return null;
  const list = q.findings || [], env = q.parity || [];
  const low = cov && cov.total > 0 && !cov.ok;
  const good = q.ok && !low;
  return (
    <div className="sv-card" style={{ padding: 12, margin: '10px 0', borderLeft: `4px solid ${good ? SCOL.ok : SCOL.ign}` }}>
      <div className="row" style={{ alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <b>{good ? 'The tests can be trusted' : 'The tests need work'}</b>
        <span className="muted small">{[low ? `coverage ${cov.pct}% is below ${cov.target}%` : '', q.bad ? `${q.bad} test${q.bad === 1 ? '' : 's'} prove nothing or leave data` : '',
          env.length ? 'the tested stack is not like production' : '', q.weak ? `${q.weak} could check more` : ''].filter(Boolean).join(' · ') || 'real requests, like in production, nothing skipped'}</span>
        <span style={{ flex: 1 }} />
        {(low || q.bad > 0) && <button className="primary-btn" disabled={busy} onClick={onRaise} title="Claude adds tests for what is not covered and repairs the listed ones">Raise quality with Claude</button>}
        {(list.length > 0 || env.length > 0) && <button className="mini" onClick={() => setOpen(o => !o)}>{open ? 'Hide' : 'Details'}</button>}
      </div>
      {open && <div className="small" style={{ marginTop: 6 }}>
        {env.map((x, i) => <div key={'e' + i} style={{ color: SCOL.bad }}>{x.file}, line {x.line}: {x.text}</div>)}
        {list.map((x, i) => <div key={i} style={{ marginTop: 2 }}><b style={{ color: x.level === 'bad' ? SCOL.bad : SCOL.ign }}>{x.level === 'bad' ? '✗' : '~'}</b> {human(x.test)}: <span className="muted">{x.text}</span></div>)}
      </div>}
    </div>
  );
}

/** Results by topic: problems first, filters, search, a plain explanation for every failure. */
function Board({ suite, runs, toast, flt, setFlt }) {
  const [q, setQ] = useState(''), [shut, setShut] = useState({}), [open, setOpen] = useState(null);
  const names = suite.names || [], groups = suite.groups || [];
  // Immersa's own checks around the tests (leftover data) are not in the saved file, only in the results. They count as failures, so they must be in the list too.
  const known = new Set(names), extra = [...new Set([runs.local, runs.public].flatMap(r => r?.rows || []).map(r => r.name))].filter(n => !known.has(n));
  const items = [...names, ...extra].map((n, i) => {
    const rl = rowOf(runs.local, n), rp = rowOf(runs.public, n);
    return { n, g: groups[i] || (/^cleanup:/.test(n) ? 'cleanup' : (rl || rp)?.group || 'other'), rl, rp, st: status(rl, rp), i };
  });
  const cnt = { all: items.length, bad: items.filter(x => x.st === 'bad').length, ign: items.filter(x => x.st === 'ign').length, blk: items.filter(blocked).length };
  const shown = items.filter(x => (flt === 'all' || (flt === 'blk' ? blocked(x) : x.st === flt)) && (!q.trim() || human(x.n).toLowerCase().includes(q.trim().toLowerCase())));
  const order = [...new Set(shown.map(x => x.g))].sort((a, b) => (shown.some(x => x.g === a && x.st === 'bad') ? 0 : 1) - (shown.some(x => x.g === b && x.st === 'bad') ? 0 : 1));
  const chip = (k, label) => (
    <button key={k} className={'mini' + (flt === k ? ' on' : '')} onClick={() => setFlt(k)}
      style={{ padding: '3px 10px', borderRadius: 12, border: '1px solid var(--line)', background: flt === k ? 'var(--text)' : 'transparent', color: flt === k ? 'var(--page)' : 'inherit', cursor: 'pointer' }}>{label}</button>
  );
  const go = f => f().catch(e => toast('Tests', e.message, 'var(--bad)'));
  return (
    <div id="ts-board" style={{ marginTop: 6 }}>
      <div className="row" style={{ gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
        {chip('all', `All ${cnt.all}`)}{chip('bad', `Problems ${cnt.bad}`)}{cnt.blk > 0 && chip('blk', `Blocked ${cnt.blk}`)}{cnt.ign > 0 && chip('ign', `Ignored ${cnt.ign}`)}
        <span style={{ flex: 1 }} />
        <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search checks…" style={{ minWidth: 160 }} />
      </div>
      {!shown.length && <p className="muted small" style={{ marginTop: 10 }}>{flt === 'bad' ? 'No problems' : 'Nothing found.'}</p>}
      {order.map(g => {
        const its = shown.filter(x => x.g === g), bad = its.filter(x => x.st === 'bad').length, ok = its.filter(x => x.st === 'ok').length, na = its.filter(x => x.st === 'na').length;
        const closed = shut[g] ?? (bad === 0 && flt === 'all' && !q);
        return (
          <div key={g} className="sv-card" style={{ padding: 0, margin: '10px 0', overflow: 'hidden' }}>
            <div className="row" style={{ padding: '8px 12px', cursor: 'pointer', alignItems: 'center' }} onClick={() => setShut(s => ({ ...s, [g]: !closed }))}>
              <span style={{ width: 14 }}>{closed ? '▸' : '▾'}</span>
              <b>{gName(g)}</b>
              <span className="muted small" title={(GROUPS[g] || [])[1] || ''}>{(GROUPS[g] || [])[1] || ''}</span>
              <span style={{ flex: 1 }} />
              <b style={{ color: bad ? SCOL.bad : na === its.length ? SCOL.na : SCOL.ok }}>{bad ? `${bad} problem${bad === 1 ? '' : 's'}` : na === its.length ? 'not checked' : `${ok}/${its.length - na} ✓`}</b>
            </div>
            {!closed && its.map(x => {
              const o = open === x.i, r = x.rl || x.rp;
              const bads = [x.rl && !x.rl.ok && !x.rl.skipped && !x.rl.ignored ? ['This PC', x.rl] : null, x.rp && !x.rp.ok && !x.rp.skipped && !x.rp.ignored ? ['Server', x.rp] : null].filter(Boolean);
              return (
                <div key={x.i} style={{ borderTop: '1px solid var(--line)', padding: '6px 12px' }}>
                  <div className="row" style={{ cursor: r ? 'pointer' : 'default', alignItems: 'center', gap: 8 }} onClick={() => r && setOpen(o ? null : x.i)}>
                    <b style={{ width: 16, color: SCOL[x.st] }}>{SICO[x.st]}</b>
                    <span style={{ flex: 1 }}>{human(x.n)}{isAuto(x.n) && <span className="muted small"> · made by Immersa</span>}{r?.mutates && <span className="muted small"> · creates test data{cleanupNote(x.rl, x.rp)}</span>}</span>
                    <span className="muted small" title="This PC / Server">PC <b style={{ color: SCOL[x.rl ? status(x.rl, null) : 'none'] }}>{SICO[x.rl ? status(x.rl, null) : 'none']}</b> · Server <b style={{ color: SCOL[x.rp ? status(null, x.rp) : 'none'] }}>{SICO[x.rp ? status(null, x.rp) : 'none']}</b></span>
                  </div>
                  {x.st === 'na' && <div className="small muted" style={{ margin: '2px 0 0 24px' }}>{(x.rl || x.rp).detail}</div>}
                  {bads.map(([w, row]) => { const e = explain(row.detail); return (
                    <div key={w} className="small" style={{ margin: '4px 0 0 24px', color: 'var(--bad)' }}>{w}: {e.title}{e.hint && <div className="muted">{e.hint}</div>}</div>
                  ); })}
                  {o && r && <div style={{ margin: '6px 0 4px 24px' }}>
                    {[['This PC', x.rl], ['Server', x.rp]].filter(([, row]) => row).map(([w, row]) => (
                      <details key={w} open={!row.ok} style={{ margin: '2px 0' }}><summary className="muted small">{w}: step by step</summary>
                        <pre className="ts-detail muted small" style={{ whiteSpace: 'pre-wrap', margin: '2px 0' }}>{row.detail}</pre></details>
                    ))}
                    {x.rl && !x.rl.ok && !x.rl.skipped && !x.rl.ignored && <div className="row" style={{ gap: 8, marginTop: 4 }}>
                      <button className="primary-btn" disabled={!!state.busy} onClick={() => go(() => C.fixTests([x.rl.tname || x.n]))}>Fix with Claude</button>
                      <button className="ghost-btn" onClick={() => go(() => C.ignoreTests([x.rl.tname || x.n], true))}>Ignore</button>
                    </div>}
                  </div>}
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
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
  const suite = dep.suite || {}, cov = suite.coverage || null;
  const runs = dep.suiteRuns || (dep.lastSuite ? { [dep.lastSuite.mode === 'public' ? 'public' : 'local']: dep.lastSuite } : {});
  const live = state.testLive && !state.testLive.ended ? state.testLive : null;
  const busy = !!state.busy;
  const deployed = !!(dep.oracle?.ok || dep.local || dep.docker?.ok || dep.lastTest);
  const count = suite.count || 0;
  const fail = e => toast('Tests', e.message, 'var(--bad)');

  const [flt, setFlt] = useState('all');
  const showBad = () => { setFlt('bad'); requestAnimationFrame(() => document.getElementById('ts-board')?.scrollIntoView({ behavior: 'smooth', block: 'start' })); };
  const run = () => C.runSuite('auto').catch(fail);
  const [sweeping, setSweeping] = useState('');
  const sweep = target => { setSweeping(target); C.sweepTests(target).then(r => toast('Test data', r.message, r.ok ? 'var(--ok)' : 'var(--bad)')).catch(fail).finally(() => setSweeping('')); };
  const write = () => {
    if (count && !window.confirm(`Claude will write the tests again and replace the ${count} saved ones. Continue?`)) return;
    C.runTask('tests').catch(fail);
  };
  const [est, setEst] = useState({});
  useEffect(() => { C.usage().then(u => setEst(u.week?.estimates || {})).catch(() => {}); }, []);
  const cost = k => (est[k] ? ` Usually about $${est[k]} (the median of your last runs).` : '');
  const more = () => C.runTask('moretests').catch(fail);
  const change = patch => {
    const next = { ...st, ...patch };
    setSt(next);
    C.setTestSettings(patch).then(setSt).catch(e => { fail(e); C.testSettings(pid).then(setSt).catch(() => {}); });
  };
  const place = (m, k) => v => change({ [m]: { ...st[m], [k]: v } });

  return (
    <div className="hs-panel">
      <div className="sv-head"><h3>Tests</h3><span className="muted small">Claude writes the checks once. Then one button tests your site, without Claude and without tokens.</span></div>

      <div className="row">
        <button className="primary-btn" disabled={busy || !count} onClick={run} title={count ? 'Runs every saved test against the running site' : 'No saved tests yet'}>▶ Run tests</button>
        <button className="ghost-btn" disabled={busy} onClick={write} title={deployed ? cost('tests').trim() : 'Deploy the project first: tests are written against the running site'}>{count ? 'Rewrite with Claude' : 'Write tests with Claude'}</button>
        <button className="ghost-btn" disabled={busy || !count || !deployed} onClick={more} title={'Claude finds what the saved tests do not cover yet (endpoints without a test, code changed after the tests were written) and ADDS tests for it. Existing tests stay untouched. If nothing is new, it costs nothing.' + cost('moretests')}><Ico n="plus" size={13} /> Add tests for latest changes</button>
        <button className="ghost-btn" disabled={busy || !!sweeping || !count} onClick={() => sweep('local')} title="Deletes the test users and other rows the tests left in the database on this PC (only rows with the tests' own unique names; real data is never touched)">{sweeping === 'local' ? <><i className="lt-spin" /> Cleaning…</> : <><Ico n="trash" size={13} /> Clean test data (PC)</>}</button>
        {dep.oracle?.ok && <button className="ghost-btn" disabled={busy || !!sweeping || !count} onClick={() => sweep('oracle')} title="The same on the server">{sweeping === 'oracle' ? <><i className="lt-spin" /> Cleaning…</> : <><Ico n="trash" size={13} /> Clean test data (server)</>}</button>}
        <span className="muted small">
          {count ? `${count} saved test${count === 1 ? '' : 's'}${suite.at ? ' · written ' + ago(suite.at) : ''} · file .immersa_cache/deploy/tests.json` : 'No saved tests yet.'}
        </span>
      </div>

      {!count && <p className="muted small">{deployed
        ? 'Press “Write tests with Claude”: he reads your code, writes scenarios that use the real running product like its users do (sign-up, sign-in, the main features, bad input, other people’s data), at least 80% of its functions, with clean-up of everything they create. Immersa measures the result and sends him back until it is good. After that “Run tests” takes seconds.'
        : 'Deploy the project first (Deploy tab) — tests are written and checked against the running site.'}</p>}

      <Verdict runs={runs} cov={cov} count={count} />
      {count > 0 && <CoverageMap up={suite.update} />}
      {count > 0 && <Quality q={suite.quality} cov={cov} busy={busy} onRaise={more} />}

      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', margin: '10px 0' }}>
        {PLACES.map(([m, title, sub]) => <PlaceCard key={m} mode={m} title={title} sub={sub} toast={toast} onShow={showBad} run={runs[m]} live={live && live.target !== 'code' && ((m === 'local') === (live.target === 'local')) ? live : null} />)}
      </div>

      {count > 0 && <Board suite={suite} runs={runs} toast={toast} flt={flt} setFlt={setFlt} />}

      {(dep.ignored || []).length > 0 && (
        <div className="muted small" style={{ margin: '8px 0' }}>Ignored (a failure does not block a deploy): {(dep.ignored || []).map((n, i) => <span key={i} style={{ marginRight: 8 }}>{String(n).replace(/^[a-z]+:\s*/i, '')} <a href="#" onClick={e => { e.preventDefault(); C.ignoreTests([n], false).catch(fail); }}>bring back</a></span>)}</div>
      )}

      <h4 style={{ margin: '16px 0 4px' }}>When the tests run</h4>
      <Opt on={st.preDeploy} set={v => change({ preDeploy: v })} title="Before every deploy to a server, run them on this PC in Docker"
        hint="The project is started locally first and tested. If a test fails, nothing is sent to the server. Needs Docker Desktop; skipped on the first deploy (no tests yet)." />
      <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', marginTop: 6 }}>
        <div style={{ flex: '1 1 260px' }}>
          <b>On this PC (Docker, before deploy)</b><br /><small className="muted">A throw-away copy: test users are harmless here.</small>
          <p className="muted small" style={{ margin: '4px 0' }}>Every test runs here, nothing is skipped.</p>
          <Opt on={st.local.cleanup} set={place('local', 'cleanup')} title="Delete the test data afterwards" hint="Runs each test's clean-up steps." />
        </div>
        <div style={{ flex: '1 1 260px' }}>
          <b>On the public site (the Run tests button after a deploy)</b><br /><small className="muted">Real users and a real database.</small>
          <Opt on={st.public.mutate} set={place('public', 'mutate')} title="Run tests that create data (sign-ups, posts…)" hint="Off = those checks are not made on the site and are shown as problems, not as passed." />
          <Opt on={st.public.cleanup} set={place('public', 'cleanup')} title="Delete the test data afterwards" hint="The created test user is removed again by the test's clean-up steps." />
        </div>
      </div>
      <p className="muted small">Each test signs up its own new test user (the name contains a random part) and never touches anyone else's data. If a clean-up step fails, the test shows a warning and tells you what to remove by hand. The full “Test” in the Deploy tab also runs these scenarios, together with container, log and memory checks.</p>
    </div>
  );
}
