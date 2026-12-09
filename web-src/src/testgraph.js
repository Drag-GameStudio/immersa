// The call tree of one automated test, read from the test map (nothing is executed): test -> steps -> pages -> components -> the outside world.
const MAX_NODES = 70, MAX_STEPS = 400, MAX_DEPTH = 10, COLW = 290, ROWH = 50, NW = 240, NH = 38;
export const SIZE = { COLW, ROWH, NW, NH };

export const PRE = '__prestart';
// what the tests share (launching the browser, the database connection, a login...) comes first as one composite node
export function preFor(map, file) {
  return (map.prestart?.items || []).filter(i => (i.file ? i.file === file : !i.dir || file.startsWith(i.dir + '/')));
}
export function preSym(items) {
  const drivers = [...new Set(items.flatMap(i => i.drivers || []))];
  return { q: 'Prestart', f: '', l: 0, k: 'pre', y: '', items, drivers, parts: items.reduce((a, i) => a + 1 + (i.parts || 0), 0) };
}
export const short = s => (s ? (s.q.includes('::') ? s.q : s.q.split('.').slice(-2).join('.')) : '?');
export const dirName = s => (s && s.y ? s.y.split('/').slice(-2).join('/') : s && s.k === 'ext' ? 'outside' : '(root)');

export function tree(map, testId, full = false) {
  const LIM = full ? { n: 900, s: 8000, d: 18 } : { n: MAX_NODES, s: MAX_STEPS, d: MAX_DEPTH }; // the report views walk the whole test, the graph only draws a part
  const nodes = new Map(), edges = new Map(), steps = [], order = [];
  let truncated = false;
  const test = (map.tests || []).find(x => x.id === testId);
  const pre = test ? preFor(map, test.f) : [];
  const preSet = new Set(pre.map(i => i.id));
  const preNode = pre.length ? preSym(pre) : null;
  const base = preNode ? 1 : 0;
  const symOf = id => (id === PRE ? preNode : map.syms[id]);
  const add = (id, depth) => {
    if (nodes.has(id)) return nodes.get(id);
    if (nodes.size >= LIM.n) { truncated = true; return null; }
    const n = { id, sym: symOf(id) || { q: id, f: '', l: 0, k: 'func', y: '' }, col: depth, row: 0 };
    nodes.set(id, n); order.push(n); return n;
  };
  const expanded = new Set();
  const visit = (id, depth, stack) => {
    if (!full && expanded.has(id)) return; // the report views open a function every time it is called, with its own arguments
    expanded.add(id);
    for (const [to, line, snippet] of map.calls[id] || []) {
      if (preSet.has(to)) continue; // shared setup: it is the Prestart node, not a part of this test
      if (steps.length >= LIM.s) { truncated = true; return; }
      const again = nodes.has(to);
      const t = add(to, depth + 1);
      if (!t) continue;
      const key = id + '>' + to;
      if (!edges.has(key)) edges.set(key, { key, from: id, to, line, snippet, n: 0 });
      edges.get(key).n++;
      steps.push({ from: id, to, line, snippet, ret: false, depth: depth + 1 });
      if (!stack.has(to) && depth + 1 < LIM.d && (full || !again)) {
        stack.add(to); visit(to, depth + 1, stack); stack.delete(to);
      }
      steps.push({ from: to, to: id, line, snippet: '', ret: true, depth });
    }
  };
  if (preNode) add(PRE, 0);
  if (!add(testId, base)) return { nodes: [], edges: [], steps: [], width: 0, height: 0, truncated, sym: symOf, pre };
  if (preNode) {
    edges.set(PRE + '>' + testId, { key: PRE + '>' + testId, from: PRE, to: testId, line: 0, snippet: '', n: 1 });
    steps.push({ from: PRE, to: testId, line: 0, snippet: 'runs before the test: ' + pre.map(i => short(map.syms[i.id])).join(', '), ret: false, depth: 1 });
  }
  visit(testId, base, new Set([testId]));
  const rows = new Map();
  order.forEach(n => { const r = rows.get(n.col) || 0; n.row = r; rows.set(n.col, r + 1); });
  const list = order.map(n => ({ ...n, x: 20 + n.col * COLW, y: 20 + n.row * ROWH }));
  const pos = new Map(list.map(n => [n.id, n]));
  const maxCol = Math.max(...list.map(n => n.col)), maxRow = Math.max(...rows.values());
  return { nodes: list, pos, edges: [...edges.values()], steps, width: 40 + (maxCol + 1) * COLW, height: 40 + maxRow * ROWH, truncated, sym: symOf, pre };
}

// what is inside a node, flattened for the side panel: a fixture and everything it starts
export function chain(map, id, depth = 0, seen = new Set(), out = []) {
  if (out.length >= 60 || seen.has(id) || depth > 6) return out;
  seen.add(id);
  for (const [to] of map.calls[id] || []) {
    if (out.length >= 60) break;
    out.push({ id: to, depth: depth + 1 });
    if (!to.startsWith('ext:')) chain(map, to, depth + 1, seen, out);
  }
  return out;
}

// a stable colour for a folder (the layer of the code): the same folder always gets the same hue
export function layerColor(sym) {
  if (!sym) return '#8b949e';
  if (sym.k === 'ext') return '#f778ba';
  if (sym.k === 'test') return '#58a6ff';
  if (sym.k === 'pre') return '#e3b341';
  const name = sym.y || '(root)';
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return `hsl(${h % 360} 62% 62%)`;
}

// how the layers talk to each other: folder -> folder, how many calls (reached code only)
export function flows(map) {
  const m = new Map();
  for (const [from, list] of Object.entries(map.calls)) {
    const a = dirName(map.syms[from]);
    for (const [to] of list) {
      const b = dirName(map.syms[to]);
      if (a === b) continue;
      const k = a + '\u0000' + b; m.set(k, (m.get(k) || 0) + 1);
    }
  }
  return [...m].map(([k, n]) => { const [a, b] = k.split('\u0000'); return { a, b, n }; }).sort((x, y) => y.n - x.n);
}

export function groupTests(tests, q = '', keep = () => true) {
  const low = q.trim().toLowerCase();
  const files = new Map();
  for (const t of tests) {
    if (!keep(t)) continue;
    if (low && !(t.name + ' ' + t.f + ' ' + t.cls).toLowerCase().includes(low)) continue;
    if (!files.has(t.f)) files.set(t.f, []);
    files.get(t.f).push(t);
  }
  return [...files].map(([f, items]) => ({ f, items }));
}

// Is it a test case of the PRODUCT, or a test of the test program itself? Immersa guesses (testmap.py); the person can move a whole file.
export const roleOf = (t, overrides = {}) => overrides[t.f] || t.role || 'case';

// ---- simplified view: every step as one plain sentence ("Click «Save»  via pages/main.py · MainPage.save") ----
const words = n => String(n || '').replace(/^_+/, '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/_+/g, ' ').trim().toLowerCase();
const cap = s => (s ? s[0].toUpperCase() + s.slice(1) : s);

// libraries and builtins that are plumbing, not something the test does in the system under test
const PLUMBING = new Set('str int float bool list dict set tuple len print isinstance getattr setattr hasattr sorted sum min max range enumerate zip open json os sys time re pathlib path datetime logging log logger subprocess shutil random uuid copy typing collections itertools functools math base64 hashlib traceback dataclasses argparse tempfile csv io textwrap string pytest unittest exception valueerror runtimeerror keyerror type repr format abs any all next iter map filter'.split(' '));
const BROWSER = /playwright|selenium|cypress|puppeteer|splinter|webdriver/i;
const HTTP = /^(requests|httpx|aiohttp|urllib|urllib3|http|session)/i;
const lits = a => [...a.matchAll(/(['"`])((?:\\.|(?!\1).)*)\1/g)].map(m => m[2]);
const variable = a => { const v = (a.split(',')[0] || '').replace(/^\s*(\w+\s*=)?\s*/, '').trim(); return /^[A-Za-z_][\w.]*$/.test(v) ? '‹' + v.split('.').pop() + '›' : ''; };

// what a locator line points at: ['button', 'Save'], ['text', 'Saved'], ['', '#acc']
const target = sn => {
  let m;
  if ((m = /get_?by_?role\(\s*['"]([^'"]+)['"]/i.exec(sn))) return [m[1], (/name\s*[=:]\s*['"]([^'"]+)['"]/.exec(sn) || [])[1] || ''];
  if (/get_?by_?text|cy\.contains/i.test(sn)) return ['text', lits(sn)[0] || ''];
  if (/get_?by_?(label|placeholder)/i.test(sn)) return ['field', lits(sn)[0] || ''];
  if (/get_?by_?(test_?id|alt_?text|title)/i.test(sn)) return ['element', lits(sn)[0] || ''];
  if (/\b(locator|find_element\w*|query_selector\w*|cy\.get)\(/.test(sn)) return ['', lits(sn)[0] || ''];
  return null;
};

// snippet: the source line of the call; ext: the call leaves the project (a browser, a driver, an API)
// -> { verb, arg, rest, known }: "Go to page «/accounts»", "Type «Ann» into «#name»", "Find button «Save»", "Check text «Saved»"
export function describe(snippet, ext, name) {
  const sn = snippet || '';
  const m = /([A-Za-z_][\w.]*)\s*\(/.exec(sn);
  const callee = m ? m[1] : '';
  const method = (callee.split('.').pop() || name || '').trim();
  const args = m ? sn.slice(m.index + m[0].length).replace(/\)\s*[;:]?\s*$/, '') : '';
  const L = lits(sn), A = lits(args);
  const one = (verb, arg, rest = '') => ({ verb, arg: (arg || variable(args)).slice(0, 60), rest, known: true });
  if (!ext || PLUMBING.has(String(name || '').split(/[.:]/)[0].toLowerCase())) return { verb: cap(words(method || name)), arg: (A[0] || variable(args)).slice(0, 48), rest: '', known: false };
  const tail = /\.(click|dblclick|fill|type|check|uncheck|hover|press|select_option)\(([^()]*)\)\s*$/.exec(sn), tg = tail && target(sn);
  if (tail && tg) { // `page.get_by_role('button', name='Save').click()`: find and act in one line
    const [word, name] = tg, w = word ? ' ' + word : '', tgs = (word ? word + ' ' : '') + (name ? '«' + name + '»' : '');
    const val = lits(tail[2])[0] || variable(tail[2]);
    if (tail[1] === 'fill' || tail[1] === 'type') return one('Fill ' + (word || 'field'), name, val ? 'with ' + (/^‹/.test(val) ? val : '«' + val + '»') : '');
    if (tail[1] === 'select_option') return one('Choose', val, 'in ' + tgs.trim());
    const v = { click: 'Click', dblclick: 'Double-click', check: 'Tick', uncheck: 'Untick', hover: 'Hover over', press: 'Press key in' }[tail[1]];
    return one(v + w, name);
  }
  if (/to_be_visible|toBeVisible|should\(['"]be\.visible/.test(sn)) return one('Check that', L[0], 'is visible');
  if (/to_have_text|to_contain_text|to_have_value|toHaveText|toContainText|should\(['"](contain|have\.text)/.test(sn)) return one('Check text', L[L.length - 1], L.length > 1 ? `in «${L[0]}»` : '');
  if (/to_have_url|toHaveURL|url\(\)\.should/.test(sn)) return one('Check page address', L[0]);
  const role = /get_by_role\(\s*['"]([^'"]+)['"]/.exec(sn) || /getByRole\(\s*['"]([^'"]+)['"]/.exec(sn);
  if (role) return one('Find ' + role[1], (/name\s*[=:]\s*['"]([^'"]+)['"]/.exec(sn) || [])[1] || '');
  if (/get_by_text|getByText|cy\.contains/.test(sn)) return one('Find text', L[0]);
  if (/get_by_label|get_by_placeholder|getByLabel|getByPlaceholder/.test(sn)) return one('Find field', L[0]);
  if (/get_by_test_id|get_by_alt_text|get_by_title|getByTestId/.test(sn)) return one('Find element', L[0]);
  if (method === 'wait_for_selector') return one('Wait until', L[0], 'appears');
  if (/^(locator|find_element\w*|query_selector\w*|find_elements?|\$|\$\$)$/.test(method) || /cy\.get\(/.test(sn)) return one('Find', L[L.length - 1]);
  if (/^(goto|navigate|navigate_to|open|open_url|visit|go_to|to)$/.test(method) || (method === 'get' && /driver|browser|page/.test(callee))) return one('Open page', L[0], BROWSER.test(name || '') ? 'in browser' : '');
  if (/^(dblclick|double_click)$/.test(method)) return one('Double-click', L[0]);
  if (/^(click|tap|press_button)$/.test(method)) return one('Click', L[0]);
  if (/^(fill|type|send_keys|set_value|input|enter|clear_and_type)$/.test(method)) return A.length > 1 || /,/.test(args) ? one('Fill field', A[0] || variable(args), (A[1] || /,\s*([A-Za-z_][\w.]*)\s*$/.exec(args)) ? 'with ' + (A[1] ? '«' + A[1] + '»' : '‹' + /,\s*([A-Za-z_][\w.]*)\s*$/.exec(args)[1].split('.').pop() + '›') : '') : one('Fill field', A[0]);
  if (/^(set_input_files|upload)$/.test(method)) return one('Upload file', L[0]);
  if (/^(check|tick)$/.test(method)) return one('Tick', L[0]);
  if (/^uncheck$/.test(method)) return one('Untick', L[0]);
  if (/^(select_option|select|choose)$/.test(method)) return one('Choose', A[A.length - 1] || '', A.length > 1 ? `in «${A[0]}»` : '');
  if (/^(press|key|keyboard)$/.test(method)) return one('Press key', L[0]);
  if (/^(hover|mouse_over)$/.test(method)) return one('Hover over', L[0]);
  if (/^wait_for_url$/.test(method)) return one('Wait for page', L[0]);
  if (/^wait_for_load_state$/.test(method)) return one('Wait until the page loads', '');
  if (/^(wait|wait_for\w*|wait_until|sleep|until)$/.test(method)) return one('Wait', L[0]);
  if (/^(expect|assert\w*|verify\w*|should\w*|to_have\w*|to_be\w*)$/.test(method)) return one('Check', L[0]);
  if (/^(execute|executemany|query|fetchone|fetchall|cursor|exec)$/.test(method)) return one('Run SQL', (L[0] || '').replace(/\s+/g, ' ').slice(0, 40));
  if (/^(connect|login|log_in|sign_in|authenticate)$/.test(method)) return one('Sign in / connect', '');
  if (/^screenshot$/.test(method)) return one('Take a screenshot', '');
  if (/^(close|quit)$/.test(method)) return one('Close', '');
  if (/^(get|post|put|patch|delete|request|send)$/.test(method)) return one('Send ' + (/^(get|post|put|patch|delete)$/.test(method) ? method.toUpperCase() : 'request'), L[0]);
  return { verb: cap(words(method || name)), arg: (A[0] || variable(args)).slice(0, 48), rest: '', known: false };
}

// the steps of a test, in the order they are written: one row each, with where it is written and by which function
export function script(map, t) {
  const rows = []; let n = 0; const stack = [];
  t.steps.forEach((s, i) => {
    if (s.ret) return;
    const to = t.sym(s.to), from = t.sym(s.from);
    stack.length = Math.max(0, s.depth - 1);
    if (s.from !== PRE) stack.push({ name: short(to), defFile: to && to.k !== 'ext' ? to.f : '', defLine: to && to.l, callFile: from && from.f, callLine: s.line, caller: short(from), snippet: s.snippet, ext: !!(to && to.k === 'ext') });
    const path = stack.slice();
    if (s.from === PRE) { rows.push({ i, n: ++n, path: [], depth: 1, kind: 'pre', verb: 'Before the test', arg: '', text: s.snippet.replace('runs before the test: ', ''), file: to && to.f, fn: 'prestart', line: 0 }); return; }
    const ext = to && to.k === 'ext';
    const d = describe(s.snippet, ext, to && to.q);
    rows.push({ i, n: ++n, path, snippet: s.snippet, depth: s.depth, kind: ext ? 'act' : 'call', verb: ext ? d.verb : cap(words(to ? to.q.split(/[.:]+/).pop() : '')), arg: !ext && /^‹/.test(d.arg) ? '' : d.arg, rest: ext ? d.rest : '', known: ext && d.known, text: ext ? (to && to.q) : '',
      file: ext ? (from && from.f) : (to && to.f), fn: ext ? short(from) : short(to), line: ext ? s.line : (to && to.l) });
  });
  const top = Math.min(...rows.filter(r => r.kind !== 'pre').map(r => r.depth)); // the test's own calls are level 1, whatever the Prestart shifted
  if (Number.isFinite(top)) rows.forEach(r => { if (r.kind !== 'pre') r.depth -= top - 1; });
  return rows;
}


// ---- the steps chain: only the actions, one after another, no jumps back into other blocks ----
const quote = a => (!a ? '' : /^‹/.test(a) ? a : '«' + a + '»');
const nice = fn => cap(String(fn || '').split('.').map(words).join(' · '));
export const labelOf = r => [r.verb, quote(r.arg), r.rest].filter(Boolean).join(' ');
// "Open → Fill ×2 → Click": what a step does, in one line
const gist = acts => { const out = []; for (const r of acts) { const w = r.verb.split(' ')[0]; const l = out[out.length - 1]; if (l && l[0] === w) l[1]++; else out.push([w, 1]); } return out.map(([w, c]) => w + (c > 1 ? ' ×' + c : '')).join(' → '); };
const LIMIT = 6; // a step with more actions than this is opened up into its own substeps
export function chainView(map, t, per = 3, isCollapsed = () => false, scope = null) {
  const PER = Math.max(1, per | 0), HEAD = 30, GAP = 22;
  const rows = script(map, t);
  const pre = rows.find(r => r.kind === 'pre');
  // the calls as a tree: the test's own calls are the top level
  const root = { kids: [] }, stack = [];
  for (const r of rows) {
    if (r.kind === 'pre' || (r.kind === 'act' && /^fixture /.test(r.snippet || ''))) continue;
    const node = { r, kids: [], hi: r.i };
    while (stack.length && stack[stack.length - 1].r.depth >= r.depth) stack.pop();
    (stack.length ? stack[stack.length - 1] : root).kids.push(node);
    stack.forEach(x => { x.hi = r.i; });
    stack.push(node);
  }
  const flat = (n, out = []) => { n.kids.forEach(k => { out.push(k); flat(k, out); }); return out; };
  const acts = n => flat(n).concat([n]).filter(x => x.r.kind === 'act' && x.r.known);
  const isFixture = n => /^fixture /.test(n.r.snippet || '');
  const mk = (n, into, parent) => {
    const a = acts(n), r = n.r, inner = flat(n);
    const one = a.length === 1 ? a[0].r : null;
    const node = { ...r, id: 'c' + r.i, hi: n.hi, drill: inner.filter(x => x.r.kind === 'act' && x.r.known).length > 1, nActs: a.length, prod: a.filter(x => !/^Sign in/.test(x.r.verb)).length, parent,
      label: one ? labelOf(one) : labelOf(r),
      sub: one && one.fn !== r.fn ? nice(r.fn) + ' · ' + nice(one.fn) : a.length > 1 ? gist(a.map(x => x.r)) : nice(r.fn),
      inner: inner.filter(x => x.r.kind === 'act' && x.r.known).map(x => ({ ...x.r, label: labelOf(x.r), level: x.r.depth - r.depth })) };
    into.push(node);
  };
  let top = root, scopeInfo = null; // drilled into a big block: its own substeps become the nodes
  if (scope != null) { const f = flat(root).find(n => n.r.i === scope); if (f) { top = f; scopeInfo = { lo: f.r.i, hi: f.hi, label: f.r.kind === 'act' ? labelOf(f.r) : (acts(f).length === 1 ? labelOf(acts(f)[0].r) : labelOf(f.r)), sub: `${f.r.file || ''}${f.r.line ? ':' + f.r.line : ''} · ${f.r.fn}` }; } }
  const test = [], setup = [], helpers = [];
  const place = (n, parent) => {
    const a = acts(n).length;
    if (isFixture(n)) { mk(n, setup, parent); return; }
    if (a === 0 && n.r.kind !== 'act') { mk(n, helpers, parent); return; } // reading data, logging: no action in the system
    if (n.r.kind === 'act' && !n.r.known) { mk(n, helpers, parent); return; }
    if (n.kids.length && a > LIMIT) { n.kids.forEach(k => place(k, nice(n.r.fn))); return; } // too much inside for one node
    mk(n, test, parent);
  };
  top.kids.forEach(k => place(k, ''));
  if (!test.length) test.push(...helpers.filter(n => n.kind !== 'act').sort((x, y) => x.i - y.i)); // nothing recognised as an action (own wrappers): show the calls themselves rather than an empty test
  const first = test.findIndex(n => n.prod > 0); // the test starts where the work with the product starts; what comes before (connections, preparation) is setup
  if (first > 0 && !scopeInfo) setup.push(...test.splice(0, first));
  const secs = [
    { title: scopeInfo ? 'Inside «' + scopeInfo.label + '»' : 'Test', sub: scopeInfo ? scopeInfo.sub : (t.nodes.find(n => n.sym && n.sym.k === 'test') || { sym: null }).sym ? short(t.nodes.find(n => n.sym && n.sym.k === 'test').sym) : '', nodes: test },
    { title: 'Before the test', sub: 'setup and fixtures', nodes: scopeInfo ? [] : [...(pre ? [{ ...pre, id: 'c' + pre.i, hi: pre.i, label: pre.verb, sub: pre.text, inner: [] }] : []), ...setup] },
  ].filter(x => x.nodes.length);
  const nodes = [], edges = [], heads = [], all = [], pos = new Map(); let y = 20, wide = 1;
  secs.forEach((sc, si) => {
    const col = isCollapsed(sc.title), id = 'sec' + si;
    heads.push({ num: si + 1, id, title: sc.title, sub: sc.sub, y: y + 12, collapsed: col, count: sc.nodes.length });
    pos.set(id, { id, x: 20, y: y - 4 });
    y += HEAD;
    const placed = [];
    sc.nodes.forEach((n, k) => {
      const node = { ...n, x: 20 + (k % PER) * COLW, y: y + Math.floor(k / PER) * (ROWH + 30), sec: si, secId: id, hidden: col };
      all.push(node);
      if (col) return;
      nodes.push(node); placed.push(node);
      if (k > 0) edges.push({ key: placed[placed.length - 2].id + '>' + n.id, from: placed[placed.length - 2].id, to: n.id });
    });
    if (!col) { wide = Math.max(wide, Math.min(sc.nodes.length, PER)); y += Math.ceil(sc.nodes.length / PER) * (ROWH + 30); }
    y += GAP;
  });
  nodes.forEach(n => pos.set(n.id, n));
  const byI = [...all].sort((a, b) => a.i - b.i);
  return { nodes, sections: heads, pos, edges, width: 40 + wide * COLW, height: y + 10,
    // the step being played -> the node it happens in (or the next one)
    scope: scopeInfo,
    activeFor: cur => { if (scopeInfo && (cur < scopeInfo.lo || cur > scopeInfo.hi)) return null; const n = byI.find(x => x.i <= cur && cur <= x.hi) || byI.find(x => x.i >= cur) || byI[byI.length - 1]; return n ? (n.hidden ? n.secId : n.id) : null; } };
}
