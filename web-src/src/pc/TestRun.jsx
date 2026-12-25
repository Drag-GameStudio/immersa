// Test run: every automated test of the project and what it calls. A visual walkthrough read from the code - nothing is executed.
import { useEffect, useMemo, useRef, useState } from 'react';
import * as C from '../core.js';
import { useCoreEvents } from '../hooks.js';
import { Ico } from './icons.jsx';
import { Loader } from './ui.jsx';
import { PRE, SIZE, chain, dirName, flows, groupTests, layerColor, chainView, labelOf, roleOf, script, short, tree } from '../testgraph.js';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const where = s => (s && s.f ? `${s.f}${s.l ? ':' + s.l : ''}` : s ? s.q : '');

export function TestRunView() {
  useCoreEvents('project', 'testmap', 'testmapLoading');
  const map = C.state.testmap?.pid === C.state.project?.id ? C.state.testmap : null;
  const [sel, setSel] = useState(null), [q, setQ] = useState(''), [cur, setCur] = useState(-1), [playing, setPlaying] = useState(false);
  const [done, setDone] = useState({}), [speed, setSpeed] = useState(1), [side, setSide] = useState('steps'), [node, setNode] = useState(null);
  const rkey = 'tr-roles:' + (C.state.project?.id || '');
  const [roles, setRoles] = useState(() => { try { return JSON.parse(localStorage.getItem(rkey) || '{}'); } catch { return {}; } });
  const [showSelf, setShowSelf] = useState(false);
  const [mode, setModeS] = useState(() => { try { return ['simple', 'steps'].includes(localStorage.getItem('tr-mode')) ? localStorage.getItem('tr-mode') : 'graph'; } catch { return 'graph'; } });
  const setMode = m => { setModeS(m); try { localStorage.setItem('tr-mode', m); } catch { /* no storage */ } };
  const simpleRef = useRef(null);
  const setRole = (f, r) => setRoles(o => { const n = { ...o, [f]: r }; try { localStorage.setItem(rkey, JSON.stringify(n)); } catch { /* no storage */ } return n; });
  const modeRef = useRef('graph');
  modeRef.current = mode;
  useEffect(() => { setDrill([]); setCn(null); }, [sel]);
  const run = useRef(0), speedRef = useRef(1), logRef = useRef(null), canvasRef = useRef(null);
  speedRef.current = speed;
  useEffect(() => { if (!map) C.loadTestmap(); }, [map]);
  useEffect(() => { // the tests are read again when the tab is opened or the window comes back, if a file changed
    if (!map) return;
    C.loadTestmap(false, true);
    const f = () => { if (!document.hidden) C.loadTestmap(false, true); };
    window.addEventListener('focus', f); document.addEventListener('visibilitychange', f);
    return () => { window.removeEventListener('focus', f); document.removeEventListener('visibilitychange', f); };
  }, [!!map]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { // the first visible test is open; a hidden one is never left selected
    if (!map) return;
    const vis = map.tests.filter(x => showSelf || noCases || roleOf(x, roles) === 'case');
    if (vis.length && !vis.some(x => x.id === sel)) { stop(); setSel(vis[0].id); setCur(-1); setNode(null); }
  }, [map, roles, showSelf]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { run.current++; }, []);
  useEffect(() => { // the chain wraps to the width of the canvas
    const el = canvasRef.current; if (!el) return;
    const f = () => setCw(el.clientWidth || 800); f();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(f); ro.observe(el); return () => ro.disconnect();
  }, [map, mode]);
  const t = useMemo(() => (map && sel ? tree(map, sel, mode !== 'graph') : null), [map, sel, mode]);
  const [cw, setCw] = useState(800), [cn, setCn] = useState(null), [tog, setTog] = useState({}), [drill, setDrill] = useState([]);
  const scope = drill.length ? drill[drill.length - 1].i : null;
  const isCol = title => (tog[sel + '|' + title] ?? (title === 'Before the test' || title === 'Helpers')); // the setup is folded: the test starts where the work with the product starts
  const ch = useMemo(() => (t && t.nodes.length ? chainView(map, t, Math.floor((cw - 24) / SIZE.COLW), isCol, scope) : null), [t, map, cw, tog, sel, drill]); // eslint-disable-line react-hooks/exhaustive-deps
  const fold = (title, v) => setTog(o => ({ ...o, [sel + '|' + title]: v ?? !isCol(title) }));
  const noCases = !!map && !map.tests.some(x => roleOf(x, roles) === 'case');
  const keep = x => showSelf || noCases || roleOf(x, roles) === 'case';
  const groups = useMemo(() => (map ? groupTests(map.tests, q, keep) : []), [map, q, roles, showSelf]); // eslint-disable-line react-hooks/exhaustive-deps
  const nSelf = map ? map.tests.filter(x => roleOf(x, roles) === 'self').length : 0;
  const nCase = map ? map.tests.length - nSelf : 0;
  const test = map?.tests.find(x => x.id === sel);

  const stop = () => { run.current++; setPlaying(false); };
  const walk = async (id, my, from = 0) => {
    const tr = tree(map, id, modeRef.current !== 'graph'), quick = modeRef.current !== 'graph';
    setSel(id); setNode(null); setSide('steps'); setCur(from > 0 ? from - 1 : -1);
    await sleep(350 / speedRef.current);
    for (let i = from; i < tr.steps.length; i++) {
      if (run.current !== my) return false;
      if (quick && tr.steps[i].ret) continue; // the report views only move forward
      setCur(i);
      await sleep((quick ? 380 : tr.steps[i].ret ? 260 : 620) / speedRef.current);
    }
    await sleep(300 / speedRef.current);
    if (run.current !== my) return false;
    setDone(d => ({ ...d, [id]: true }));
    return true;
  };
  const playOne = async () => { if (!sel) return; const my = ++run.current; setPlaying(true); await walk(sel, my); if (run.current === my) setPlaying(false); };
  const playFrom = async i => { if (!sel) return; const my = ++run.current; setPlaying(true); await walk(sel, my, i); if (run.current === my) setPlaying(false); };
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
    const s = tr.steps[cur], n = mode === 'steps' && ch ? ch.pos.get(ch.activeFor(cur)) : s && tr.pos.get(s.to); if (!n) return;
    const outX = n.x < el.scrollLeft + 10 || n.x + SIZE.NW > el.scrollLeft + el.clientWidth - 10;
    const outY = n.y < el.scrollTop + 10 || n.y + SIZE.NH > el.scrollTop + el.clientHeight - 10;
    if (outX || outY) el.scrollTo({ left: outX ? Math.max(0, n.x - 150) : el.scrollLeft, top: outY ? Math.max(0, n.y - el.clientHeight / 2) : el.scrollTop, behavior: 'smooth' }); // only when the step leaves the view
  }, [cur]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { // the simple list follows the running step too
    const el = simpleRef.current?.querySelector('.on'); el && el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [cur, mode]);
  const openCode = f => { if (!f) return; C.setWorld('code'); setTimeout(() => C.emit('openFile', f), 60); };

  if (!map) return <div className="wview truns"><Header /><Loader text="Reading the tests (nothing is run)" /></div>;
  const visible = groups.flatMap(g => g.items);
  const chainMode = mode === 'steps' && !!ch, view = chainMode ? ch : t, activeId = chainMode && cur >= 0 ? ch.activeFor(cur) : null;
  const idOf = x => x;
  const step = t && cur >= 0 ? t.steps[cur] : null;
  const lit = new Set(), litEdges = new Set();
  if (t && cur >= 0) for (let i = 0; i <= cur; i++) { const s = t.steps[i]; if (!s.ret) { lit.add(s.from); lit.add(s.to); litEdges.add(s.from + '>' + s.to); } }
  const nowId = chainMode ? activeId : step ? step.to : null;
  if (chainMode && cur >= 0) { lit.clear(); litEdges.clear(); ch.nodes.forEach(x => { if (x.i <= cur) lit.add(x.id); }); ch.edges.forEach(e => { if (lit.has(e.from) && lit.has(e.to)) litEdges.add(e.key); }); }
  const ctr = id => { const n = view.pos.get(id); return n ? [n.x + SIZE.NW / 2, n.y + SIZE.NH / 2] : [0, 0]; };
  const [px, py] = view && view.nodes.length ? ctr(nowId || (chainMode ? view.nodes[0].id : sel)) : [0, 0];
  return (
    <div className="wview truns">
      <Header map={map} nCase={nCase} nSelf={nSelf} onReload={() => C.loadTestmap(true)} />
      {!map.tests.length ? (
        <div className="tr-empty"><b>No tests found</b><span>Immersa looks for pytest and unittest tests (test_*.py), and Playwright, Cypress, Jest and Vitest tests (*.spec.ts, *.test.js). Add some, then press Rescan.</span></div>
      ) : (
        <div className="tr-grid">
          <div className="tr-list">
            <input placeholder="Find a test…" value={q} onChange={e => setQ(e.target.value)} />
            {nSelf > 0 && !noCases && (
              <label className="tr-self" title="Tests that only check the test program's own helpers (no browser, service or database is reached)">
                <input type="checkbox" checked={showSelf} onChange={e => setShowSelf(e.target.checked)} /> Also show tests of the test program ({nSelf})
              </label>
            )}
            {noCases && <p className="muted small" style={{ margin: '0 0 6px' }}>No test reaches a browser, a service or a database, so all tests are shown.</p>}
            <div className="tr-play">
              <button className="ghost-btn" onClick={() => (playing ? stop() : playMany(visible))} disabled={!visible.length}><Ico n={playing ? 'stop' : 'play'} size={13} /> {playing ? 'Stop' : `Play all · ${visible.length}`}</button>
            </div>
            <div className="tr-body">
              {groups.map(g => (
                <details key={g.f} open={groups.length < 8 || !!q || g.items.some(x => x.id === sel)}>
                  <summary title={g.f}><span>{g.f.split('/').pop()}</span><small>{g.items.length}</small>
                    {!noCases && <button className="tr-move" title={roleOf(g.items[0], roles) === 'self' ? 'This file is treated as a test of the test program. Click to treat it as a product test.' : 'Not a product test? Click to treat this file as a test of the test program.'}
                      onClick={e => { e.preventDefault(); e.stopPropagation(); setRole(g.f, roleOf(g.items[0], roles) === 'self' ? 'case' : 'self'); }}>{roleOf(g.items[0], roles) === 'self' ? 'program' : '⇄'}</button>}
                  </summary>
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
                <div><b>{test.name}</b><small className="muted"> {test.f}:{test.l}</small>{test.why && <small className="tr-why"> · {roleOf(test, roles) === 'self' ? 'program test' : 'product test'}: {test.why}</small>}</div>
                <span style={{ flex: 1 }} />
                {mode === 'steps' && ch && <><button className="ghost-btn" onClick={() => ch.sections.forEach(x => fold(x.title, true))}>Fold all</button><button className="ghost-btn" onClick={() => ch.sections.forEach(x => fold(x.title, false))}>Unfold all</button></>}
                <div className="seg mini" title="Graph: every call as a node. Steps: only the actions of the test, one after another. List: the same steps as plain lines.">
                  <button className={mode === 'graph' ? 'on' : ''} onClick={() => setMode('graph')}>Graph</button>
                  <button className={mode === 'steps' ? 'on' : ''} onClick={() => setMode('steps')}>Steps</button>
                  <button className={mode === 'simple' ? 'on' : ''} onClick={() => setMode('simple')}>List</button>
                </div>
                <label className="small muted">Speed <select value={speed} onChange={e => setSpeed(+e.target.value)}><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option><option value={4}>4×</option></select></label>
                <button className="ghost-btn" onClick={() => openCode(test.f)}>Open in Code</button>
                {chainMode && cn && cn.i >= 0 && <button className="ghost-btn" onClick={() => { stop(); playFrom(cn.i); }} title="Run the test from the selected step">▶ From selected step</button>}
                <button className="primary-btn" onClick={() => (playing ? stop() : playOne())}><Ico n={playing ? 'stop' : 'play'} size={13} /> {playing ? 'Stop' : 'Play this test'}</button>
              </div>
            )}
            {chainMode && drill.length > 0 && (
              <div className="tr-crumbs">
                <button className="ghost-btn" onClick={() => { stop(); setDrill(d => d.slice(0, -1)); setCn(null); }}>← Up</button>
                <a onClick={() => { stop(); setDrill([]); setCn(null); }}>Test</a>
                {drill.map((d, k) => <span key={d.i}> › {k === drill.length - 1 ? <b>{d.label}</b> : <a onClick={() => { stop(); setDrill(x => x.slice(0, k + 1)); setCn(null); }}>{d.label}</a>}</span>)}
              </div>
            )}
            {(mode === 'simple') && t && (
              <div className="tr-canvas tr-simple" ref={simpleRef}>
                <SimpleList rows={script(map, t).filter(r => r.kind === 'pre' || (r.kind === 'act' && r.known))} cur={cur} onJump={i => { stop(); setCur(i); }} onOpen={openCode} />
                {t.truncated && <p className="muted small" style={{ padding: '0 20px 12px' }}>The test is long: only the first {t.steps.length / 2 | 0} steps are listed.</p>}
              </div>
            )}
            <div className="tr-canvas" ref={canvasRef} style={mode === 'simple' ? { display: 'none' } : undefined}>
              {view && (chainMode ? view.sections.length > 0 : view.nodes.length > 0) && (
                <svg width={Math.max(view.width, 600)} height={Math.max(view.height, 120)}>
                  {view.edges.map(e => {
                    const a = view.pos.get(e.from), b = view.pos.get(e.to); if (!a || !b) return null;
                    const x1 = a.x + SIZE.NW, y1 = a.y + SIZE.NH / 2, x2 = b.x, y2 = b.y + SIZE.NH / 2, mx = (x1 + x2) / 2;
                    const on = litEdges.has(e.key);
                    return <path key={e.key} className={'tr-edge' + (on ? ' on' : '')} d={chainMode && b.y > a.y ? `M${a.x + SIZE.NW / 2},${a.y + SIZE.NH} C${a.x + SIZE.NW / 2},${a.y + SIZE.NH + 34} ${b.x + SIZE.NW / 2},${b.y - 34} ${b.x + SIZE.NW / 2},${b.y}` : x2 > x1 ? `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}` : `M${x1},${y1} C${x1 + 60},${y1 - 40} ${x2 - 60},${y2 - 40} ${x2},${y2}`} />;
                  })}
                  {chainMode && ch.sections.map(sc => <text key={sc.num} x="20" y={sc.y} className={'tr-sec' + (sc.id === nowId ? ' now' : '')} onClick={() => fold(sc.title)}><tspan className="tr-chev">{sc.collapsed ? '▸' : '▾'} </tspan><tspan>{sc.num}. {sc.title}</tspan>{sc.collapsed ? <tspan className="tr-sec2" dx="12">{sc.count} step{sc.count === 1 ? '' : 's'} · click to unfold</tspan> : sc.sub && <tspan className="tr-sec2" dx="12">{sc.sub}</tspan>}</text>)}
                  {view.nodes.map(n => chainMode ? (
                    <g key={n.id} className={'tr-node ' + (n.kind === 'cfg' ? 'pre' : n.kind) + (lit.has(n.id) ? ' lit' : '') + (n.id === nowId ? ' now' : '') + (cn && cn.id === n.id ? ' pick' : '')} transform={`translate(${n.x},${n.y})`} onClick={() => { setCn(n); setSide('node'); }} onDoubleClick={() => { if (n.drill) { stop(); setDrill(d => [...d, { i: n.i, label: n.label }]); setCn(null); } }}>
                      <title>{`${n.label}\n${n.kind === 'cfg' ? n.sub : (n.file || '') + (n.line ? ':' + n.line : '') + ' · ' + n.fn}`}</title>
                      <rect width={SIZE.NW} height={SIZE.NH} rx="9" style={{ '--lc': n.kind === 'act' ? '#3fb950' : n.kind === 'pre' || n.kind === 'cfg' ? '#e3b341' : '#58a6ff' }} />
                      <text x="10" y="16" className="t1">{n.label.length > 27 ? n.label.slice(0, 26) + '…' : n.label}</text>
                      <text x="10" y="30" className="t2">{(n.sub || '').slice(0, 34)}</text>
                      {n.i >= 0 && <g className="go" transform={`translate(${SIZE.NW - 22},${n.drill ? 3 : 10})`} onClick={e => { e.stopPropagation(); stop(); playFrom(n.i); }}><title>Run the test from this step</title><circle r="8" cx="8" cy="8" /><path d="M6,4.5 L12,8 L6,11.5 Z" /></g>}
                      {n.drill && <g className="go" transform={`translate(${SIZE.NW - 22},${19})`} onClick={e => { e.stopPropagation(); stop(); setDrill(d => [...d, { i: n.i, label: n.label }]); setCn(null); }}><title>Open this step: see its substeps as nodes</title><circle r="8" cx="8" cy="8" /><path d="M4.5,6 L8,10 L11.5,6" className="chev" /></g>}
                    </g>
                  ) : (
                    <g key={n.id} className={'tr-node' + (n.sym.k === 'pre' ? ' pre' : '') + (lit.has(n.id) || (!chainMode && n.id === sel) ? ' lit' : '') + (chainMode ? ' ' + n.kind : '') + (n.id === nowId ? ' now' : '') + (node === n.id ? ' pick' : '')} transform={`translate(${n.x},${n.y})`}
                      onClick={() => { if (chainMode) setCn(n); else setNode(n.id); setSide('node'); }}>
                      <title>{n.sym.k === 'pre' ? 'Shared by the tests: ' + n.sym.items.map(i => short(map.syms[i.id])).join(', ') : where(n.sym)}</title>
                      {n.sym.k === 'pre' && <rect className="stack" x="6" y="-6" width={SIZE.NW} height={SIZE.NH} rx="9" style={{ '--lc': layerColor(n.sym) }} />}
                      <rect width={SIZE.NW} height={SIZE.NH} rx="9" style={{ '--lc': layerColor(n.sym) }} />
                      <text x="10" y="16" className="t1">{short(n.sym).slice(0, 27)}</text>
                      <text x="10" y="30" className="t2">{(n.sym.k === 'pre' ? (n.sym.drivers.length ? n.sym.drivers.join(' · ') + ' · ' : '') + n.sym.items.length + ' shared' : n.sym.k === 'ext' ? 'outside code' : n.uses ? n.uses.slice(0, 2).join(', ') + (n.uses.length > 2 ? ' +' + (n.uses.length - 2) : '') : dirName(n.sym)).slice(0, 34)}</text>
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
              <button className={side === 'node' ? 'on' : ''} onClick={() => setSide('node')} disabled={!(chainMode ? cn : node)}>Details</button>
              <button className={side === 'cov' ? 'on' : ''} onClick={() => setSide('cov')}>Coverage</button>
            </div>
            <div className="tr-sidebody" ref={logRef}>
              {side === 'steps' && t && <Steps t={t} map={map} cur={cur} onJump={i => { stop(); setCur(i); }} />}
              {side === 'node' && chainMode && cn && <ChainDetail r={cn} onOpen={openCode} onPlay={i => { stop(); playFrom(i); }} onDrill={n => { stop(); setDrill(d => [...d, { i: n.i, label: n.label }]); setCn(null); }} />}
              {side === 'node' && !chainMode && node && (node === PRE ? <PrestartDetail map={map} t={t} onOpen={openCode} /> : <Detail map={map} id={node} onOpen={openCode} />)}
              {side === 'cov' && <Coverage map={map} onOpen={openCode} />}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function SimpleList({ rows, cur, onJump, onOpen }) {
  if (!rows.length) return <p className="muted" style={{ padding: 20 }}>This test calls nothing that Immersa could follow.</p>;
  return (
    <ol className="tr-script">
      {rows.map(r => (
        <li key={r.i} className={'tr-row ' + r.kind + (r.i === cur ? ' on' : '') + (r.i < cur ? ' past' : '')} style={{ marginLeft: Math.min(r.depth - 1, 5) * 18 }} onClick={() => onJump(r.i)}>
          <span className="n">{r.n}</span>
          <div>
            <div className="tr-sent"><b>{r.verb}</b>{r.arg && <span className="tr-arg"> «{r.arg}»</span>}{r.text && <span className="muted"> {r.kind === 'pre' ? r.text : '· ' + r.text}</span>}</div>
            {r.kind !== 'pre' && <div className="tr-via muted"><span>{r.kind === 'act' ? 'written in' : 'defined in'}</span> <a onClick={e => { e.stopPropagation(); onOpen(r.file); }}>{r.file}{r.line ? ':' + r.line : ''}</a> · <code>{r.fn}</code></div>}
          </div>
        </li>
      ))}
    </ol>
  );
}

function ChainDetail({ r, onOpen, onPlay, onDrill }) {
  return (
    <div className="tr-detail">
      <h4>{r.label || labelOf(r)}</h4>
      {typeof r.i === 'number' && r.i >= 0 && <button className="ghost-btn" onClick={() => onPlay(r.i)} title="Run the test from this step: the steps before it are shown as done">▶ Run from here</button>}
      {r.drill && <button className="ghost-btn" onClick={() => onDrill(r)} title="See the substeps of this step as nodes">⤵ Open inside</button>}
      {r.kind === 'cfg'
        ? <>
          <p className="muted small">The plumbing around the test: reading data, logging, helper calls. It is not something the test does in the system, so it is kept out of the chain.</p>
          {r.items.map(x => <div key={x.i} className="tr-pre-item"><div><b>{x.label}</b></div><div className="tr-via muted"><a onClick={() => onOpen(x.callFile || x.file)}>{x.callFile || x.file}{x.callLine ? ':' + x.callLine : ''}</a> · <code>{x.fn}</code></div></div>)}
        </>
        : r.kind === 'pre'
        ? <p className="muted small">What runs before the test: {r.text}.</p>
        : <>
          <div className="tr-dsec">Where it is written</div>
          <div className="tr-via"><a onClick={() => onOpen(r.callFile || r.file)}>{r.callFile || r.file}{r.callLine ? ':' + r.callLine : ''}</a> · <code>{r.kind === 'act' ? r.fn : r.path.length ? r.path[r.path.length - 1].caller : r.fn}</code></div>
          {r.snippet && <pre className="tr-code">{r.snippet}</pre>}
          <div className="tr-dsec">{r.kind === 'act' ? 'Where it goes' : 'Where the logic is'}</div>
          {r.kind === 'act'
            ? <p className="small">Outside the project: <b>{r.text}</b>. The call is made from <code>{r.fn}</code>.</p>
            : <div className="tr-via"><a onClick={() => onOpen(r.file)}>{r.file}{r.line ? ':' + r.line : ''}</a> · <code>{r.fn}</code></div>}
          {!!r.inner?.length && <>
            <div className="tr-dsec">What happens inside</div>
            {r.inner.map(x => <div key={x.i} className={'tr-in' + (x.kind === 'act' && !x.known ? ' dim' : '')} style={{ paddingLeft: Math.min(x.level - 1, 5) * 12 }}><b>{x.label}</b> <small className="muted">{x.file}{x.line ? ':' + x.line : ''}</small></div>)}
          </>}
          {r.path.length > 1 && <>
            <div className="tr-dsec">How the test gets here</div>
            <ol className="tr-path">{r.path.map((p, k) => <li key={k} style={{ paddingLeft: k * 12 }}><b>{p.name}</b><small className="muted"> {p.callFile}{p.callLine ? ':' + p.callLine : ''}</small></li>)}</ol>
          </>}
        </>}
    </div>
  );
}

function Header({ map, nCase, nSelf, onReload }) {
  return (
    <div className="wv-head">
      <h2><span className="wstep">4</span>Test run</h2>
      <span className="muted">{map ? `${nCase} test cases of the product${nSelf ? ` · ${nSelf} tests of the test program` : ''} · read from the code, nothing is run${map.at ? ' · read at ' + new Date(map.at * 1000).toLocaleTimeString() : ''}` : 'reading the tests…'}</span>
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
          <div><b>{short(t.sym(s.to))}</b><small className="muted"> {s.from !== PRE && t.sym(s.from) ? 'from ' + short(t.sym(s.from)) : ''}{s.line ? ` · line ${s.line}` : ''}</small>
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

function PrestartDetail({ map, t, onOpen }) {
  const items = t?.pre || [];
  return (
    <div className="tr-detail">
      <b>Prestart</b>
      <p className="muted small" style={{ margin: '4px 0 8px' }}>What the tests share and what runs before the test itself: the launch, the connection to the database, the login. It is shown once here instead of inside every test.</p>
      {items.map(it => {
        const sy = map.syms[it.id];
        return (
          <div key={it.id} className="tr-pre-item">
            <div><b>{short(sy)}</b>{!!it.drivers?.length && <span className="tr-drv"> {it.drivers.join(' · ')}</span>}</div>
            <div className="muted small">{it.why}{sy?.f ? ` · ${sy.f}:${sy.l}` : ''}</div>
            {sy?.f && <button className="ghost-btn" onClick={() => onOpen(sy.f)}>Open in Code</button>}
            {chain(map, it.id).map((c, i) => <div key={i} className="lrow" style={{ paddingLeft: 6 + (c.depth - 1) * 14 }}><i style={{ background: layerColor(map.syms[c.id]) }} />{short(map.syms[c.id])}</div>)}
          </div>
        );
      })}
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
