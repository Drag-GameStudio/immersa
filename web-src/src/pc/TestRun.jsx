// Test run: every automated test of the project and what it calls. A visual walkthrough read from the code - nothing is executed.
import { useEffect, useMemo, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Ico } from './icons.jsx';
import { Loader } from './ui.jsx';
import { SIZE, dirName, flows, groupTests, layerColor, short, tree } from '../testgraph.js';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const where = s => (s && s.f ? `${s.f}${s.l ? ':' + s.l : ''}` : s ? s.q : '');

export function TestRunView() {
  useCoreEvents('project', 'testmap', 'testmapLoading');
  const map = C.state.testmap?.pid === C.state.project?.id ? C.state.testmap : null;
  const [sel, setSel] = useState(null), [q, setQ] = useState(''), [cur, setCur] = useState(-1), [playing, setPlaying] = useState(false);
  const [done, setDone] = useState({}), [speed, setSpeed] = useState(1), [side, setSide] = useState('steps'), [node, setNode] = useState(null);
  const run = useRef(0), speedRef = useRef(1), logRef = useRef(null), canvasRef = useRef(null);
  speedRef.current = speed;
  useEffect(() => { if (!map) C.loadTestmap(); }, [map]);
  useEffect(() => { if (map && !sel && map.tests.length) setSel(map.tests[0].id); }, [map]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { run.current++; }, []);
  const t = useMemo(() => (map && sel ? tree(map, sel) : null), [map, sel]);
  const groups = useMemo(() => (map ? groupTests(map.tests, q) : []), [map, q]);
  const test = map?.tests.find(x => x.id === sel);

  const stop = () => { run.current++; setPlaying(false); };
  const walk = async (id, my) => {
    const tr = tree(map, id);
    setSel(id); setNode(null); setSide('steps'); setCur(-1);
    await sleep(350 / speedRef.current);
    for (let i = 0; i < tr.steps.length; i++) {
      if (run.current !== my) return false;
      setCur(i);
      await sleep((tr.steps[i].ret ? 260 : 620) / speedRef.current);
    }
    await sleep(300 / speedRef.current);
    if (run.current !== my) return false;
    setDone(d => ({ ...d, [id]: true }));
    return true;
  };
  const playOne = async () => { if (!sel) return; const my = ++run.current; setPlaying(true); await walk(sel, my); if (run.current === my) setPlaying(false); };
  const playMany = async list => {
    const my = ++run.current; setPlaying(true); setDone({});
    for (const x of list) { if (run.current !== my) return; if (!(await walk(x.id, my))) return; }
    if (run.current === my) setPlaying(false);
  };
  const pick = id => { stop(); setSel(id); setNode(null); setCur(-1); setSide('steps'); };
  useEffect(() => { // keep the running step in view
    const el = logRef.current?.querySelector('.on'); el && el.scrollIntoView({ block: 'nearest' });
  }, [cur]);
  useEffect(() => { // the canvas follows the running step
    const el = canvasRef.current, tr = t; if (!el || !tr || cur < 0) return;
    const s = tr.steps[cur], n = s && tr.pos.get(s.to); if (!n) return;
    el.scrollTo({ left: Math.max(0, n.x + SIZE.NW / 2 - el.clientWidth / 2), top: Math.max(0, n.y - el.clientHeight / 2), behavior: 'smooth' });
  }, [cur]); // eslint-disable-line react-hooks/exhaustive-deps
  const openCode = f => { if (!f) return; C.setWorld('code'); setTimeout(() => C.emit('openFile', f), 60); };

  if (!map) return <div className="wview truns"><Header /><Loader text="Reading the tests (nothing is run)" /></div>;
  const visible = groups.flatMap(g => g.items);
  const step = t && cur >= 0 ? t.steps[cur] : null;
  const lit = new Set(), litEdges = new Set();
  if (t && cur >= 0) for (let i = 0; i <= cur; i++) { const s = t.steps[i]; if (!s.ret) { lit.add(s.from); lit.add(s.to); litEdges.add(s.from + '>' + s.to); } }
  const nowId = step ? step.to : null;
  const ctr = id => { const n = t.pos.get(id); return n ? [n.x + SIZE.NW / 2, n.y + SIZE.NH / 2] : [0, 0]; };
  const [px, py] = t && t.nodes.length ? ctr(nowId || sel) : [0, 0];
  return (
    <div className="wview truns">
      <Header map={map} onReload={() => C.loadTestmap(true)} />
      {!map.tests.length ? (
        <div className="tr-empty"><b>No tests found</b><span>Immersa looks for pytest and unittest tests (test_*.py), and Playwright, Cypress, Jest and Vitest tests (*.spec.ts, *.test.js). Add some, then press Rescan.</span></div>
      ) : (
        <div className="tr-grid">
          <div className="tr-list">
            <input placeholder="Find a test…" value={q} onChange={e => setQ(e.target.value)} />
            <div className="tr-play">
              <button className="ghost-btn" onClick={() => (playing ? stop() : playMany(visible))} disabled={!visible.length}><Ico n={playing ? 'stop' : 'play'} size={13} /> {playing ? 'Stop' : `Play all · ${visible.length}`}</button>
            </div>
            <div className="tr-body">
              {groups.map(g => (
                <details key={g.f} open={groups.length < 8 || !!q || g.items.some(x => x.id === sel)}>
                  <summary title={g.f}><span>{g.f.split('/').pop()}</span><small>{g.items.length}</small></summary>
                  {g.items.map(x => (
                    <div key={x.id} className={'tr-item' + (x.id === sel ? ' on' : '')} onClick={() => pick(x.id)} title={`${x.f}:${x.l}`}>
                      <i className={done[x.id] ? 'ok' : ''}>{done[x.id] ? '✓' : ''}</i>
                      <span>{x.cls ? <small>{x.cls} › </small> : null}{x.name}</span>
                      {x.params && <em>param</em>}
                    </div>
                  ))}
                </details>
              ))}
              {!groups.length && <p className="muted small">Nothing matches.</p>}
            </div>
          </div>
          <div className="tr-main">
            {test && (
              <div className="tr-bar">
                <div><b>{test.name}</b><small className="muted"> {test.f}:{test.l}</small></div>
                <span style={{ flex: 1 }} />
                <label className="small muted">Speed <select value={speed} onChange={e => setSpeed(+e.target.value)}><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option><option value={4}>4×</option></select></label>
                <button className="ghost-btn" onClick={() => openCode(test.f)}>Open in Code</button>
                <button className="primary-btn" onClick={() => (playing ? stop() : playOne())}><Ico n={playing ? 'stop' : 'play'} size={13} /> {playing ? 'Stop' : 'Play this test'}</button>
              </div>
            )}
            <div className="tr-canvas" ref={canvasRef}>
              {t && t.nodes.length > 0 && (
                <svg width={Math.max(t.width, 600)} height={Math.max(t.height, 120)}>
                  {t.edges.map(e => {
                    const a = t.pos.get(e.from), b = t.pos.get(e.to); if (!a || !b) return null;
                    const x1 = a.x + SIZE.NW, y1 = a.y + SIZE.NH / 2, x2 = b.x, y2 = b.y + SIZE.NH / 2, mx = (x1 + x2) / 2;
                    const on = litEdges.has(e.key);
                    return <path key={e.key} className={'tr-edge' + (on ? ' on' : '')} d={x2 > x1 ? `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}` : `M${x1},${y1} C${x1 + 60},${y1 - 40} ${x2 - 60},${y2 - 40} ${x2},${y2}`} />;
                  })}
                  {t.nodes.map(n => (
                    <g key={n.id} className={'tr-node' + (lit.has(n.id) || n.id === sel ? ' lit' : '') + (n.id === nowId ? ' now' : '') + (node === n.id ? ' pick' : '')} transform={`translate(${n.x},${n.y})`}
                      onClick={() => { setNode(n.id); setSide('node'); }}>
                      <title>{where(n.sym)}</title>
                      <rect width={SIZE.NW} height={SIZE.NH} rx="9" style={{ '--lc': layerColor(n.sym) }} />
                      <text x="10" y="16" className="t1">{short(n.sym).slice(0, 27)}</text>
                      <text x="10" y="30" className="t2">{(n.sym.k === 'ext' ? 'outside code' : dirName(n.sym)).slice(0, 30)}</text>
                    </g>
                  ))}
                  <circle className="tr-pkt" r="7" style={{ transform: `translate(${px}px,${py}px)`, transitionDuration: `${(step?.ret ? 220 : 520) / speed}ms`, opacity: cur >= 0 ? 1 : 0 }} />
                </svg>
              )}
              {t && !t.nodes.length && <p className="muted" style={{ padding: 20 }}>This test is not in the map yet. Press Rescan.</p>}
              {t?.truncated && <p className="muted small" style={{ padding: '0 20px 12px' }}>The tree is long: only the first {t.nodes.length} steps are drawn.</p>}
            </div>
            {t && t.nodes.length === 1 && <p className="muted small" style={{ padding: '0 4px' }}>This test calls nothing that Immersa could follow in the project (only the outside world, or code it could not resolve).</p>}
          </div>
          <div className="tr-side">
            <div className="seg mini">
              <button className={side === 'steps' ? 'on' : ''} onClick={() => setSide('steps')}>Steps</button>
              <button className={side === 'node' ? 'on' : ''} onClick={() => setSide('node')} disabled={!node}>Details</button>
              <button className={side === 'cov' ? 'on' : ''} onClick={() => setSide('cov')}>Coverage</button>
            </div>
            <div className="tr-sidebody" ref={logRef}>
              {side === 'steps' && t && <Steps t={t} map={map} cur={cur} onJump={i => { stop(); setCur(i); }} />}
              {side === 'node' && node && <Detail map={map} id={node} onOpen={openCode} />}
              {side === 'cov' && <Coverage map={map} onOpen={openCode} />}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Header({ map, onReload }) {
  const n = map ? map.tests.length : 0;
  return (
    <div className="wv-head">
      <h2><span className="wstep">4</span>Test run</h2>
      <span className="muted">{map ? `${n} tests · ${map.pyFiles} Python files · read from the code, nothing is run` : 'reading the tests…'}</span>
      <span style={{ flex: 1 }} />
      {onReload && <button className="ghost-btn" onClick={onReload} title="Read the code again">↻ Rescan</button>}
    </div>
  );
}

function Steps({ t, map, cur, onJump }) {
  const calls = t.steps.map((s, i) => [s, i]).filter(([s]) => !s.ret);
  return (
    <>
      <p className="muted small" style={{ margin: '2px 0 8px' }}>{calls.length} calls in the order they are written. Click a step to jump to it.</p>
      {calls.map(([s, i], k) => (
        <div key={i} className={'tr-step' + (i === cur ? ' on' : '') + (i < cur ? ' past' : '')} style={{ paddingLeft: 6 + (s.depth - 1) * 12 }} onClick={() => onJump(i)}>
          <span className="n">{k + 1}</span>
          <div><b>{short(map.syms[s.to])}</b><small className="muted"> {map.syms[s.from] ? 'from ' + short(map.syms[s.from]) : ''}{s.line ? ` · line ${s.line}` : ''}</small>
            {s.snippet && <code>{s.snippet}</code>}</div>
        </div>
      ))}
    </>
  );
}

function Detail({ map, id, onOpen }) {
  const s = map.syms[id]; if (!s) return null;
  const outs = (map.calls[id] || []);
  const users = Object.entries(map.calls).filter(([, l]) => l.some(x => x[0] === id)).map(([k]) => k);
  const tests = map.tests.filter(x => x.id === id || users.includes(x.id));
  return (
    <div className="tr-detail">
      <b>{short(s)}</b>
      <div className="muted small">{s.k === 'ext' ? 'outside code (a library or a service)' : where(s)}</div>
      {s.f && <button className="ghost-btn" onClick={() => onOpen(s.f)}>Open in Code</button>}
      {!!outs.length && <><h4>Calls <small>{outs.length}</small></h4>{outs.map((x, i) => <div key={i} className="lrow"><i style={{ background: layerColor(map.syms[x[0]]) }} />{short(map.syms[x[0]])}<small>{x[1] ? ` :${x[1]}` : ''}</small></div>)}</>}
      {!!users.length && <><h4>Called by <small>{users.length}</small></h4>{users.slice(0, 40).map(u => <div key={u} className="lrow"><i style={{ background: layerColor(map.syms[u]) }} />{short(map.syms[u])}</div>)}</>}
      {!!tests.length && s.k !== 'test' && <p className="muted small">Directly used by {tests.length} test{tests.length > 1 ? 's' : ''}.</p>}
    </div>
  );
}

function Coverage({ map, onOpen }) {
  const c = map.cov, pct = c.total ? Math.round(c.covered / c.total * 100) : 0;
  const fl = useMemo(() => flows(map).slice(0, 14), [map]);
  return (
    <div className="tr-cov">
      <div className="tr-big"><b>{pct}%</b><span className="muted"> of the project's functions are reached by a test ({c.covered} of {c.total})</span></div>
      {c.dirs.map(([d, tot, cv]) => (
        <div key={d} className="tr-bar2" title={`${cv} of ${tot}`}><span>{d.split('/').slice(-2).join('/') || '(root)'}</span><div><i style={{ width: (tot ? cv / tot * 100 : 0) + '%' }} /></div><small>{cv}/{tot}</small></div>
      ))}
      {!!fl.length && <><h4>Who calls whom</h4>{fl.map((f, i) => <div key={i} className="lrow"><b>{f.n}</b>&nbsp;{f.a} → {f.b}</div>)}</>}
      {!!c.miss.length && <><h4>Not reached by any test</h4>{c.miss.map(([f, q]) => (
        <div key={f} className="tr-miss" onClick={() => onOpen(f)}><b>{f}</b><small className="muted">{q.slice(0, 6).join(', ')}{q.length > 6 ? ` +${q.length - 6}` : ''}</small></div>
      ))}</>}
    </div>
  );
}
