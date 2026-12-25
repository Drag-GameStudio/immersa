// Tests of a project that is not a web site (a bot, a script, a command, a library, a worker, ML, an app, a game): they live in the project itself, in its own language.
// "Run tests" needs no Claude and no tokens. The program measures them (services/agent/codetests.py): coverage, switched-off tests, tests that prove nothing.
import { useState } from 'react';
import * as C from '../core.js';
import { Ico } from './icons.jsx';
import { useCoreEvents } from '../hooks.js';
import { useUi } from './ui.jsx';
import { CoverageMap } from './CoverageMap.jsx';

const { state } = C;
const OK = '#3fb950', BAD = '#ff7b72', WARN = '#d29922';

function Row({ r }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ borderTop: '1px solid var(--line, #30363d)', padding: '6px 12px' }}>
      <button className="ghost" style={{ display: 'flex', width: '100%', gap: 8, textAlign: 'left', alignItems: 'baseline' }} aria-expanded={open} aria-disabled={!r.detail} onClick={() => setOpen(o => !o)}>
        <b style={{ width: 16, color: r.ok ? OK : BAD }}>{r.ok ? '✓' : '✗'}</b>
        <span style={{ flex: 1, overflowWrap: 'anywhere' }}>{r.name}</span>
        <span className="muted small">{r.skipped ? 'switched off' : r.ms ? `${r.ms} ms` : ''}</span>
      </button>
      {!r.ok && !open && r.detail && <div className="small" style={{ margin: '2px 0 0 24px', color: BAD }}>{r.detail.split('\n')[0].slice(0, 200)}</div>}
      {open && r.detail && <pre className="muted small" style={{ whiteSpace: 'pre-wrap', margin: '4px 0 0 24px' }}>{r.detail}</pre>}
    </div>
  );
}

function Bar({ pct, target }) {
  return <div style={{ position: 'relative', height: 6, background: 'var(--line, #30363d)', borderRadius: 3, margin: '4px 0' }} role="img" aria-label={`${pct}% covered, minimum ${target}%`}>
    <i style={{ display: 'block', height: 6, width: pct + '%', borderRadius: 3, background: pct >= target ? OK : WARN }} />
    <i style={{ position: 'absolute', left: target + '%', top: -3, width: 2, height: 12, background: 'currentColor', opacity: 0.6 }} title={`minimum ${target}%`} />
  </div>;
}

export function CodeTestsView() {
  useCoreEvents('project', 'busy', 'testLive');
  const { toast } = useUi();
  const [flt, setFlt] = useState('bad'), [q, setQ] = useState('');
  const p = state.project; if (!p) return null;
  const t = p.meta?.codeTests || null, live = state.testLive && !state.testLive.ended && state.testLive.target === 'code' ? state.testLive : null;
  const busy = !!state.busy, code = !!p.codeFiles, ro = !!p.meta?.readonly;
  const go = k => C.runTask(k).catch(e => toast('Tests', e.message, BAD));
  const cov = t?.coverage, rows = t?.rows || [], bad = rows.filter(r => !r.ok), find = t?.findings || [];
  const shown = rows.filter(r => (flt === 'all' || !r.ok || !bad.length) && (!q.trim() || r.name.toLowerCase().includes(q.trim().toLowerCase())));
  const head = !t ? ['Not tested yet', code ? 'Run the tests the project has, or let Claude write them.' : 'There is no code in the project yet.', '#8b949e']
    : !t.total ? ['There are no tests', 'Let Claude write them: they will use the real program like its users do.', WARN]
      : t.ok ? ['Everything works', `${t.total} tests passed, nothing is skipped.`, OK]
        : t.passed < t.total ? [`${t.total - t.passed} of ${t.total} tests failed`, 'Open the red lines. Claude can repair them.', BAD]
          : ['The tests pass, but they do not prove enough', [cov?.needed && !cov.ok ? 'too little of the code is covered' : '', find.some(x => x.level === 'bad') ? 'some tests prove nothing' : '', t.missing?.length ? 'some code has no tests' : ''].filter(Boolean).join(', ') + '.', WARN];
  return (
    <div className="hs-panel" style={{ overflow: 'auto', height: '100%', padding: '18px 22px' }}>
      <div className="sv-head"><h3>Tests</h3><span className="muted small">{C.KINDS[p.kind] || 'Project'}: the tests are part of the project and run on this PC, without Claude and without tokens.</span></div>
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <button className="primary-btn" disabled={busy || !code} onClick={() => go('codetests')}>▶ Run tests</button>
        <button className="ghost-btn" disabled={busy || !code || ro} onClick={() => go('codetests_write')}
          title={ro ? 'The project is read-only' : 'Claude writes tests that use the real program (no mocks of its own code, nothing skipped, wrong input too); Immersa runs them, measures the coverage and sends him back until they are good'}>
          {t?.total ? 'Repair and complete with Claude' : 'Write tests with Claude'}</button>
        {t && <span className="muted small">{t.tools.join(', ')}{t.at ? ' · ' + C.ago(t.at) : ''}{t.secs ? ` · ${t.secs} s` : ''}</span>}
      </div>

      {live && <div className="sv-card" style={{ padding: 10, margin: '12px 0' }}>
        <b>Running…</b> <span className="muted small">{live.checks.filter(Boolean).length} done{live.checks.some(c => c && !c.ok) ? `, ${live.checks.filter(c => c && !c.ok).length} failed` : ''}</span>
        <div className="muted small" style={{ overflowWrap: 'anywhere' }}>{live.phase}</div>
      </div>}

      <div className="sv-card" style={{ padding: 14, margin: '12px 0', borderLeft: `4px solid ${head[2]}` }}>
        <div style={{ fontSize: 18, fontWeight: 700, color: head[2] }}>{head[0]}</div>
        <div className="muted">{head[1]}</div>
        {cov?.needed && t.total > 0 && (cov.pct != null
          ? <div style={{ marginTop: 8 }}><span className="muted small">The tests execute {cov.pct}% of the code ({cov.covered} of {cov.total} lines, minimum {cov.target}%)</span><Bar pct={cov.pct} target={cov.target} /></div>
          : <div className="small" style={{ marginTop: 8, color: WARN }}>The coverage could not be measured{cov.unknown?.length ? ` for: ${cov.unknown.join(', ')}` : ''}. The chat says what to install.</div>)}
        {t?.missing?.length > 0 && <div className="small" style={{ marginTop: 6, color: BAD }}>No tests at all for the code in: {t.missing.join(', ')}</div>}
      </div>

      {t?.total > 0 && <CoverageMap up={t.update} />}

      {find.length > 0 && <details className="sv-card" style={{ padding: 10, margin: '10px 0' }} open={find.some(x => x.level === 'bad')}>
        <summary><b>Tests that prove too little</b> <span className="muted small">{find.length}</span></summary>
        {find.map((x, i) => <div key={i} className="small" style={{ marginTop: 3 }}><b style={{ color: x.level === 'bad' ? BAD : WARN }}>{x.level === 'bad' ? '✗' : '~'}</b> <code>{x.test}</code> <span className="muted">{x.text}</span></div>)}
      </details>}

      {!t.update && cov?.files?.length > 0 && <details className="sv-card" style={{ padding: 10, margin: '10px 0' }}>
        <summary><b>Least covered files</b></summary>
        {cov.files.map(f => <div key={f.file} className="row small" style={{ gap: 8, marginTop: 3 }}><code style={{ flex: 1, overflowWrap: 'anywhere' }}>{f.file}</code><span className="muted">{f.covered} of {f.total} lines</span></div>)}
      </details>}

      {rows.length > 0 && <div className="sv-card" style={{ padding: 0, margin: '10px 0' }}>
        <div className="row" style={{ padding: '8px 12px', gap: 8, flexWrap: 'wrap' }}>
          <b>{bad.length && flt === 'bad' ? `Problems (${bad.length})` : `All tests (${t.total})`}</b><span style={{ flex: 1 }} />
          {bad.length > 0 && <button className="mini" onClick={() => setFlt(f => (f === 'bad' ? 'all' : 'bad'))}>{flt === 'bad' ? 'Show all' : 'Only problems'}</button>}
          <label className="row" style={{ gap: 4 }}><Ico n="search" size={13} /><input value={q} onChange={e => setQ(e.target.value)} placeholder="Search tests…" aria-label="Search tests" /></label>
        </div>
        {shown.map((r, i) => <Row key={r.name + i} r={r} />)}
        {!shown.length && <p className="muted small" style={{ padding: '0 12px 8px' }}>Nothing found.</p>}
      </div>}
    </div>
  );
}
