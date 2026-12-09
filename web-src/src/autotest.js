// Visual run of an autotest project: nothing is executed. The board already says which test suite calls which helper and which system it checks,
// so the scenarios are read from the links: every path from a suite (an "entry" card) to the things it touches.
const MAX_DEPTH = 7, MAX_PER_SUITE = 8;
const COVERABLE = new Set(['core', 'module', 'external', 'data', 'output', 'backend', 'frontend', 'auth', 'ai', 'engine']);

export function suites(board) {
  const cards = board.cards || [], links = board.links || [];
  const entries = cards.filter(c => c.category === 'entry');
  if (entries.length) return entries;
  const hasIn = new Set(links.map(l => l.to));
  return cards.filter(c => !hasIn.has(c.id) && links.some(l => l.from === c.id)); // no explicit entry: the cards nothing points to
}

export function scenarios(board) {
  const cards = board.cards || [], links = board.links || [];
  const byId = new Map(cards.map(c => [c.id, c]));
  const out = new Map();
  links.forEach(l => { if (byId.has(l.from) && byId.has(l.to) && l.from !== l.to) { if (!out.has(l.from)) out.set(l.from, []); out.get(l.from).push(l); } });
  const list = [], idle = [], reached = new Set();
  suites(board).forEach(s => {
    const paths = [];
    const walk = (path, via) => {
      if (paths.length >= MAX_PER_SUITE) return;
      const next = (out.get(path[path.length - 1]) || []).filter(l => !path.includes(l.to));
      if (!next.length || path.length >= MAX_DEPTH) { if (path.length > 1) paths.push({ path, via }); return; }
      next.forEach(l => walk([...path, l.to], [...via, l.label || l.kind || 'call']));
    };
    walk([s.id], []);
    if (!paths.length) idle.push(s.id);
    paths.forEach(p => {
      p.path.forEach(id => reached.add(id));
      list.push({ i: list.length, suite: s.id, path: p.path, via: p.via, target: p.path[p.path.length - 1] });
    });
  });
  const suiteIds = new Set(suites(board).map(s => s.id));
  const uncovered = cards.filter(c => !suiteIds.has(c.id) && !reached.has(c.id) && COVERABLE.has(c.category)).map(c => c.id);
  return { list, idle, uncovered };
}
