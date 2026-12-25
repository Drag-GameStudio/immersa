// What the tests cover and what is newly covered. The data comes ready from the server (services/agent/covmap.py) every time the tests change.
// The big map: Tests tab of web apps (endpoints) and of every other project (files). The small card: the chat message about the change.
import { useState } from 'react';
import * as C from '../core.js';
import { Ico } from './icons.jsx';

const S = { // state -> look. Every state has its own sign and word: colour is never the only difference
  new: { sign: '+', name: 'Newly covered', cls: 'new' }, up: { sign: '↑', name: 'Covered more', cls: 'new' }, kept: { sign: '✓', name: 'Covered before', cls: 'kept' },
  down: { sign: '↓', name: 'Covered less', cls: 'lost' }, lost: { sign: '!', name: 'No longer covered', cls: 'lost' }, open: { sign: '○', name: 'No test yet', cls: 'open' },
};
const WHY = { written: 'after the tests were written', added: 'after tests were added', improved: 'after the tests were improved' };
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

/** One bar: what was covered before, what is new (or what was lost), and the line of the minimum. */
export function CoverageBar({ before, after, target }) {
  const base = Math.min(before, after), gain = Math.max(0, after - before), loss = Math.max(0, before - after);
  return (
    <div className="cm-bar" role="img" aria-label={`Coverage: ${before}% before, ${after}% now, minimum ${target}%`}>
      <i className="kept" style={{ width: base + '%' }} />{gain > 0 && <i className="new" style={{ width: gain + '%' }} />}{loss > 0 && <i className="lost" style={{ width: loss + '%' }} />}
      <b style={{ left: target + '%' }} title={`minimum ${target}%`} />
    </div>
  );
}

function Tile({ x, code }) {
  const [open, setOpen] = useState(false);
  const s = S[x.state] || S.open, more = !code && x.tests?.length > 0, Head = more ? 'button' : 'div';
  return (
    <div className={'cm-tile ' + s.cls + (open ? ' on' : '')}>
      <Head {...(more ? { 'aria-expanded': open, onClick: () => setOpen(o => !o) } : {})} className="cm-t" title={s.name + (x.fresh ? ' · new in the app' : '')}>
        <span className="cm-sign" aria-label={s.name}>{s.sign}</span>
        <code>{code ? x.title.split('/').pop() : x.title}</code>
        {x.fresh && <span className="cm-fresh">{code ? 'new file' : 'new in the app'}</span>}
        {!code && x.neg && <span className={'cm-neg' + (x.negNew ? ' new' : '')} title={(x.negNew ? 'New: a' : 'A') + ' test also checks that wrong input or missing rights are refused'}><Ico n="shield" size={12} /></span>}
        {code && <span className="cm-pct">{x.before !== x.after && !x.fresh ? <><s>{x.before}%</s> {x.after}%</> : `${x.after}%`}</span>}
      </Head>
      {code && <CoverageBar before={x.before} after={x.after} target={80} />}
      {open && <ul>{x.tests.map(t => <li key={t}>{t}</li>)}</ul>}
    </div>
  );
}

export function CoverageMap({ up, stale }) {
  const [pick, setPick] = useState('');
  if (!up) return null;
  const code = up.kind === 'code', c = up.counts, t = up.tests;
  const items = up.items.filter(x => !pick || x.state === pick);
  const groups = new Map();
  for (const x of items) { if (!groups.has(x.group)) groups.set(x.group, []); groups.get(x.group).push(x); }
  const news = g => g.filter(x => x.state !== 'kept' && x.state !== 'open').length;
  const order = [...groups.entries()].sort((a, b) => news(b[1]) - news(a[1]) || a[0].localeCompare(b[0]));
  return (
    <section className="sv-card cm" aria-label="Coverage map">
      <div className="row" style={{ alignItems: 'baseline', gap: 10, flexWrap: 'wrap' }}>
        <h4>What the tests cover</h4>
        <span className="muted small">{up.why === 'baseline' ? 'what is new will be marked when the tests change' : `the last change of the tests: ${C.ago(up.at)}${WHY[up.why] ? ', ' + WHY[up.why] : ''}`}</span>
      </div>
      {up.measured ? <>
        <div className="cm-head">{up.before !== up.after && <><span className="cm-from">{up.before}%</span><Ico n="right" size={16} /></>}<strong>{up.after}%</strong>
          <span className="muted small">{code ? 'of the lines of the program' : 'of the functions of the app'}, minimum {up.target}%</span></div>
        <CoverageBar before={up.before} after={up.after} target={up.target} />
        {up.after < up.before && !c.lost && !c.down && <p className="small" style={{ margin: 0 }}>Nothing lost its tests: the new code is covered less than the old code, so the total went down.</p>}
      </> : <p className="muted small">The coverage was not measured.</p>}
      <p className="small" style={{ margin: '8px 0' }}>{plural(t.now, 'test')}{t.added || t.removed ? ` (${[t.added ? `${t.added} new` : '', t.removed ? `${t.removed} removed` : ''].filter(Boolean).join(', ')})` : ''}{stale ? ' · the code has changed since then' : ''}</p>
      <div className="cm-legend" role="group" aria-label="Show">
        {Object.entries(S).filter(([k]) => c[k]).map(([k, s]) => (
          <button key={k} className={s.cls + (pick === k ? ' on' : '')} aria-pressed={pick === k} onClick={() => setPick(p => (p === k ? '' : k))}><span className="cm-sign">{s.sign}</span>{s.name} <b>{c[k]}</b></button>))}
      </div>
      {order.map(([g, xs]) => (
        <div key={g} className="cm-group"><div className="cm-gname">{g}</div><div className={'cm-tiles' + (code ? ' code' : '')}>{xs.map(x => <Tile key={x.title} x={x} code={code} />)}</div></div>))}
      {t.addedNames?.length > 0 && <details style={{ marginTop: 10 }}><summary className="small">New tests ({t.added})</summary><ul className="small cm-names">{t.addedNames.map((n, i) => <li key={i}>{n}</li>)}</ul></details>}
      {t.removedNames?.length > 0 && <details><summary className="small">Removed tests ({t.removed})</summary><ul className="small cm-names">{t.removedNames.map((n, i) => <li key={i}>{n}</li>)}</ul></details>}
    </section>
  );
}

/** In the chat: the change in one look, with a way to the full map. */
export function CoverageCard({ d }) {
  const go = () => { if (d.kind === 'code') C.setWorld('tests'); else C.openDevops('tests'); };
  const n = d.counts.new + d.counts.up, l = d.counts.lost + d.counts.down;
  return (
    <div className="cm cm-card">
      {d.measured && <><div className="cm-head"><span className="cm-from">{d.before}%</span><Ico n="right" size={14} /><strong>{d.after}%</strong><span className="muted small">covered, minimum {d.target}%</span></div>
        <CoverageBar before={d.before} after={d.after} target={d.target} /></>}
      {d.new.length > 0 && <div className="cm-tiles">{d.new.map(x => <span key={x} className="cm-mini new"><span className="cm-sign">+</span><code>{x}</code></span>)}{n > d.new.length && <span className="muted small">and {n - d.new.length} more</span>}</div>}
      {d.lost.length > 0 && <div className="cm-tiles">{d.lost.map(x => <span key={x} className="cm-mini lost"><span className="cm-sign">!</span><code>{x}</code></span>)}{l > d.lost.length && <span className="muted small">and {l - d.lost.length} more</span>}</div>}
      <button className="mini" onClick={go}>Open the coverage map</button>
    </div>
  );
}
