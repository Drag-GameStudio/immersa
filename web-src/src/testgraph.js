// The call tree of one automated test, read from the test map (nothing is executed): test -> steps -> pages -> components -> the outside world.
const MAX_NODES = 70, MAX_STEPS = 400, MAX_DEPTH = 10, COLW = 236, ROWH = 50, NW = 190, NH = 38;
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

export function tree(map, testId) {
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
    if (nodes.size >= MAX_NODES) { truncated = true; return null; }
    const n = { id, sym: symOf(id) || { q: id, f: '', l: 0, k: 'func', y: '' }, col: depth, row: 0 };
    nodes.set(id, n); order.push(n); return n;
  };
  const expanded = new Set();
  const visit = (id, depth, stack) => {
    if (expanded.has(id)) return;
    expanded.add(id);
    for (const [to, line, snippet] of map.calls[id] || []) {
      if (preSet.has(to)) continue; // shared setup: it is the Prestart node, not a part of this test
      if (steps.length >= MAX_STEPS) { truncated = true; return; }
      const again = nodes.has(to);
      const t = add(to, depth + 1);
      if (!t) continue;
      const key = id + '>' + to;
      if (!edges.has(key)) edges.set(key, { key, from: id, to, line, snippet, n: 0 });
      edges.get(key).n++;
      steps.push({ from: id, to, line, snippet, ret: false, depth: depth + 1 });
      if (!stack.has(to) && depth + 1 < MAX_DEPTH && !again) {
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
const VERBS = [
  [/^(dblclick|double_click)$/, 'Double-click'], [/^(click|tap|press_button)$/, 'Click'], [/^(fill|type|send_keys|set_value|input|enter|set_input_files)$/, 'Type into'],
  [/^(goto|navigate|open|open_url|visit|get_url|go_to|navigate_to)$/, 'Open'], [/^(check|tick)$/, 'Tick'], [/^(uncheck)$/, 'Untick'], [/^(select_option|select|choose)$/, 'Select'],
  [/^(press|key|keyboard)$/, 'Press'], [/^(hover|mouse_over)$/, 'Hover over'], [/^(wait|wait_for\w*|sleep|until)$/, 'Wait for'],
  [/^(expect|assert\w*|verify\w*|should\w*|to_have\w*|to_be\w*)$/, 'Check'], [/^(execute|executemany|query|fetchone|fetchall|cursor)$/, 'Run a database query'],
  [/^(connect|login|log_in|sign_in|authenticate)$/, 'Sign in / connect'], [/^(upload)$/, 'Upload'], [/^(screenshot)$/, 'Take a screenshot'], [/^(close|quit)$/, 'Close'],
  [/^(get|post|put|patch|delete|request|send)$/, 'Send a request'], [/^(locator|get_by_\w+|find_element\w*|query_selector\w*)$/, 'Find'],
];
const words = n => String(n || '').replace(/^_+/, '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/_+/g, ' ').trim().toLowerCase();
const cap = s => (s ? s[0].toUpperCase() + s.slice(1) : s);

// snippet: the source line of the call; ext: the call leaves the project (a browser, a driver, an API)
export function describe(snippet, ext, name) {
  const m = /([A-Za-z_][\w.]*)\s*\(/.exec(snippet || '');
  const callee = m ? m[1] : '';
  const method = (callee.split('.').pop() || name || '').trim();
  const args = m ? snippet.slice(m.index + m[0].length).replace(/\)\s*[;:]?\s*$/, '') : '';
  const lit = /(['"`])((?:\\.|(?!\1).)*)\1/.exec(args);
  const first = lit ? lit[2] : (args.split(',')[0] || '').replace(/^\s*(\w+\s*=)?\s*/, '').trim();
  const verb = ext ? (VERBS.find(([re]) => re.test(method)) || [])[1] : null;
  const label = verb || cap(words(method || name));
  return { verb: label, arg: first.slice(0, 48), known: !!verb };
}

// the steps of a test, in the order they are written: one row each, with where it is written and by which function
export function script(map, t) {
  const rows = []; let n = 0;
  t.steps.forEach((s, i) => {
    if (s.ret) return;
    const to = t.sym(s.to), from = t.sym(s.from);
    if (s.from === PRE) { rows.push({ i, n: ++n, depth: 1, kind: 'pre', verb: 'Before the test', arg: '', text: s.snippet.replace('runs before the test: ', ''), file: to && to.f, fn: 'prestart', line: 0 }); return; }
    const ext = to && to.k === 'ext';
    const d = describe(s.snippet, ext, to && to.q);
    rows.push({ i, n: ++n, depth: s.depth, kind: ext ? 'act' : 'call', verb: ext ? d.verb : cap(words(to ? to.q.split(/[.:]+/).pop() : '')), arg: d.arg, text: ext ? (to && to.q) : '',
      file: ext ? (from && from.f) : (to && to.f), fn: ext ? short(from) : short(to), line: ext ? s.line : (to && to.l) });
  });
  const top = Math.min(...rows.filter(r => r.kind !== 'pre').map(r => r.depth)); // the test's own calls are level 1, whatever the Prestart shifted
  if (Number.isFinite(top)) rows.forEach(r => { if (r.kind !== 'pre') r.depth -= top - 1; });
  return rows;
}

// ---- the map: the same test, but one node per file (and per outside system) instead of one per function ----
export function overview(map, t) {
  const gid = id => { const s = t.sym(id); return id === PRE ? PRE : !s ? id : s.k === 'ext' ? 'ext:' + s.q : s.f ? 'f:' + s.f : id; };
  const groups = new Map();
  for (const n of t.nodes) {
    const id = gid(n.id), g = groups.get(id) || { id, col: n.col, members: [], first: n.id, sym: null };
    g.col = Math.min(g.col, n.col); g.members.push(n.id); groups.set(id, g);
  }
  const rank = [...groups.values()].sort((a, b) => a.col - b.col);
  // a node's column = the shortest path from the test, so a file used by two layers sits after the first of them
  const rows = new Map();
  for (const g of rank) {
    const s0 = t.sym(g.first);
    const names = g.members.map(m => t.sym(m)).filter(Boolean).map(s => short(s).split('::').pop());
    const uniq = [...new Set(names)];
    g.uses = uniq;
    g.sym = s0 && s0.k === 'pre' ? s0
      : s0 && s0.k === 'ext' ? s0
      : { ...s0, q: (s0.f || s0.q).split('/').pop(), k: s0.k === 'test' || g.members.some(m => t.sym(m)?.k === 'test') ? 'test' : s0.k, y: s0.y, uses: uniq, all: g.members };
    const r = rows.get(g.col) || 0; g.row = r; rows.set(g.col, r + 1);
  }
  const nodes = rank.map(g => ({ id: g.id, first: g.first, sym: g.sym, col: g.col, row: g.row, x: 20 + g.col * COLW, y: 20 + g.row * ROWH, uses: g.uses, members: g.members }));
  const pos = new Map(nodes.map(n => [n.id, n]));
  const ed = new Map();
  for (const e of t.edges) {
    const a = gid(e.from), b = gid(e.to); if (a === b) continue;
    const key = a + '>' + b; if (!ed.has(key)) ed.set(key, { key, from: a, to: b, n: 0 }); ed.get(key).n += e.n;
  }
  const maxCol = Math.max(0, ...nodes.map(n => n.col)), maxRow = Math.max(1, ...rows.values());
  return { nodes, pos, edges: [...ed.values()], width: 40 + (maxCol + 1) * COLW, height: 40 + maxRow * ROWH, idOf: gid };
}
