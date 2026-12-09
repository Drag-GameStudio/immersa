// Миры VR: главное меню (дуговой реактор и плитки проектов), логика кода, DevOps-башни цен, галактика файлов.
// Каждый мир — THREE.Group со своими объектами; движок только переключает их и передаёт лучи контроллеров.
import * as THREE from 'three';

const easeOutBack = t => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2); };
const money = v => v == null || isNaN(v) ? '—' : v === 0 ? '$0' : `$${Number(v).toLocaleString('en-US', { maximumFractionDigits: v < 10 ? 2 : 0 })}`;
const HUD = '#5ee7ff';

export function createWorlds(X) {
  const { C, state, groups, canvasPlane, solid, FONT, rrect, wrap, glowSprite, GLOW, frameTexture, createFlowMaterial, FlowCurve, QS } = X;
  const PX = QS.card;

  // ---------------- голографическая плитка ----------------
  const SCAN_MAT = new THREE.MeshBasicMaterial({ color: 0x9ff3ff, transparent: true, opacity: 0.9, blending: THREE.AdditiveBlending, depthWrite: false });
  const SCAN_GEO = new THREE.PlaneGeometry(1, 1);
  class Tile {
    constructor(parent, w, h, draw, { onClick = null, color = HUD, delay = 0, px = PX } = {}) {
      this.w = w; this.h = h; this.draw = draw; this.onClick = onClick; this.color = color; this.hover = false; this.sel = false; this.dim = false; this.dk = 1;
      this.mesh = solid(canvasPlane(w, h, px)); this.mesh.userData.tile = this;
      this.frame = new THREE.Mesh(new THREE.PlaneGeometry(w * 1.3, h * 1.55), new THREE.MeshBasicMaterial({ map: frameTexture(color), transparent: true,
        opacity: 0.2, blending: THREE.AdditiveBlending, depthWrite: false }));
      this.frame.position.z = -0.004; this.mesh.add(this.frame);
      this.scan = new THREE.Mesh(SCAN_GEO, SCAN_MAT); this.scan.scale.set(w * 1.04, 0.004, 1); this.scan.position.z = 0.003; this.mesh.add(this.scan);
      this.t = -delay; this.k = 1; this.mesh.scale.set(1, 0.001, 1);
      parent.add(this.mesh); this.redraw();
    }
    redraw() {
      const cv = this.mesh.userData.canvas, ctx = cv.getContext('2d'), sc = cv.width / 512, W = 512, H = Math.round(cv.height / sc);
      ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height); ctx.setTransform(sc, 0, 0, sc, 0, 0);
      const g = ctx.createLinearGradient(0, 0, 0, H); g.addColorStop(0, this.sel ? '#173049' : '#0f1b29'); g.addColorStop(1, '#080e16');
      rrect(ctx, 3, 3, W - 6, H - 6, Math.min(28, H / 4), g, this.sel ? '#ffffff' : this.color, this.sel ? 6 : 3);
      ctx.fillStyle = this.color; ctx.globalAlpha = 0.7; ctx.fillRect(22, 3, 70, 4); ctx.globalAlpha = 1;
      this.draw(ctx, W, H, this);
      this.mesh.userData.tex.needsUpdate = true;
    }
    update(dt, time) {
      if (this.t < 1) {
        this.t += dt / 0.75; const k = Math.max(0, Math.min(1, this.t));
        this.mesh.scale.y = Math.max(0.001, easeOutBack(k));
        this.scan.visible = k > 0 && k < 1; this.scan.position.y = this.h / 2 - k * this.h;
      } else this.scan.visible = false;
      const dt2 = this.dim ? 0.22 : 1; // тусклость плавно
      if (Math.abs(this.dk - dt2) > 0.005) { this.dk += (dt2 - this.dk) * Math.min(1, dt * 8); this.mesh.material.color.setScalar(this.dk); }
      const tk = this.hover ? 1.06 : this.sel ? 1.03 : this.dim ? 0.96 : 1;
      this.k += (tk - this.k) * Math.min(1, dt * 12);
      this.mesh.scale.x = this.k; if (this.t >= 1) this.mesh.scale.y = this.k;
      this.frame.material.opacity = this.dk * (this.hover ? 0.55 : this.sel ? 0.5 : 0.12) * Math.min(1, Math.max(0, this.t));
    }
    dispose() {
      this.mesh.parent?.remove(this.mesh);
      this.mesh.geometry.dispose(); this.mesh.material.map.dispose(); this.mesh.material.dispose();
      this.frame.geometry.dispose(); this.frame.material.dispose();
    }
  }
  const lines = (ctx, text, x, y, maxW, lh, max, font, color) => {
    ctx.font = font; ctx.fillStyle = color;
    const L = wrap(ctx, text || '', maxW); L.slice(0, max).forEach((l, i, a) => ctx.fillText(i === max - 1 && L.length > max ? l + '…' : l, x, y + i * lh));
    return Math.min(L.length, max);
  };
  const place = (o, a, r, y) => { o.position.set(Math.sin(a) * r, y, -Math.cos(a) * r); o.lookAt(0, y, 0); };

  // =====================================================================
  // ГЛАВНОЕ МЕНЮ
  // =====================================================================
  const hub = (() => {
    const G = groups.hub, tiles = [];
    // дуговой реактор
    const R = new THREE.Group(); R.position.set(0, 1.9, -2.05); R.lookAt(0, 1.6, 0); G.add(R);
    const add = THREE.AdditiveBlending;
    const ringTex = (draw, size = 512) => { const cv = document.createElement('canvas'); cv.width = cv.height = size; const c = cv.getContext('2d'); c.translate(size / 2, size / 2); draw(c, size / 2);
      const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace; return t; };
    const segTex = ringTex((c, r) => { c.strokeStyle = HUD; c.shadowColor = HUD; c.shadowBlur = 18; c.lineWidth = r * 0.07;
      for (let i = 0; i < 10; i++) { c.beginPath(); c.arc(0, 0, r * 0.8, i * Math.PI / 5 + 0.08, (i + 1) * Math.PI / 5 - 0.08); c.stroke(); } });
    const tickTex = ringTex((c, r) => { c.strokeStyle = '#9ff3ff'; c.lineWidth = 3; for (let i = 0; i < 90; i++) { const a = i / 90 * Math.PI * 2, l = i % 5 ? 0.05 : 0.11;
      c.beginPath(); c.moveTo(Math.cos(a) * r * 0.92, Math.sin(a) * r * 0.92); c.lineTo(Math.cos(a) * r * (0.92 - l), Math.sin(a) * r * (0.92 - l)); c.stroke(); }
      c.beginPath(); c.arc(0, 0, r * 0.97, 0, Math.PI * 2); c.lineWidth = 2; c.stroke(); });
    const triTex = ringTex((c, r) => { c.strokeStyle = HUD; c.lineWidth = 6; c.shadowColor = HUD; c.shadowBlur = 20; c.beginPath();
      for (let i = 0; i < 3; i++) { const a = -Math.PI / 2 + i * 2 * Math.PI / 3; c.lineTo(Math.cos(a) * r * 0.5, Math.sin(a) * r * 0.5); } c.closePath(); c.stroke(); });
    const disc = (tex, s, op) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(s, s), new THREE.MeshBasicMaterial({ map: tex, transparent: true, opacity: op, blending: add, depthWrite: false })); R.add(m); return m; };
    const seg = disc(segTex, 0.62, 0.95), ticks = disc(tickTex, 0.8, 0.7), tri = disc(triTex, 0.5, 0.8);
    const torus = new THREE.Mesh(new THREE.TorusGeometry(0.34, 0.008, 8, 96), new THREE.MeshBasicMaterial({ color: 0x5ee7ff, transparent: true, opacity: 0.22, blending: add }));
    R.add(torus);
    const core = glowSprite(0xbff6ff, 1); core.scale.setScalar(0.32); R.add(core);
    const halo = glowSprite(0x5ee7ff, 0.08); halo.scale.setScalar(0.9); R.add(halo);
    // луч проектора с пола
    const beam = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.55, 1.75, 40, 1, true), new THREE.MeshBasicMaterial({ color: 0x5ee7ff, transparent: true, opacity: 0.025, blending: add, depthWrite: false, side: THREE.DoubleSide }));
    beam.position.set(0, 0.95, -2.05); beam.visible = false; G.add(beam);
    // заголовок
    const title = canvasPlane(1.3, 0.16, 1400); title.position.set(0, 2.42, -2.0); title.lookAt(0, 1.6, 0); G.add(title);
    const drawTitle = () => {
      const cv = title.userData.canvas, c = cv.getContext('2d'); c.clearRect(0, 0, cv.width, cv.height);
      c.textAlign = 'center'; c.font = FONT(86, true); c.fillStyle = '#e6f9ff'; c.shadowBlur = 0;
      c.fillText('V R   S T A C K   B U I L D E R', cv.width / 2, 100); c.shadowBlur = 0;
      c.font = FONT(36); c.fillStyle = '#8fb3c7';
      c.fillText(`${state.projects.length} projects · pick one or create a new one`, cv.width / 2, 158);
      title.userData.tex.needsUpdate = true;
    };
    let page = 0;
    function rebuild() {
      tiles.splice(0).forEach(t => t.dispose());
      drawTitle();
      const list = state.projects, per = 12, pages = Math.max(1, Math.ceil(list.length / per));
      page = Math.min(page, pages - 1);
      const shown = list.slice(page * per, page * per + per);
      shown.forEach((p, i) => {
        const row = i % 2, col = Math.floor(i / 2), n = Math.ceil(shown.length / 2);
        const a = (col - (n - 1) / 2) * 0.34, y = row ? 0.82 : 1.11;
        const t = new Tile(G, 0.46, 0.25, (c, W, H) => {
          const cur = p.id === state.current;
          lines(c, (p.busy ? '' : '') + p.title, 24, 52, W - 48, 36, 1, FONT(32, true), cur ? '#ffffff' : '#e6edf3');
          let tag = [p.imported && 'imported', p.readonly && 'read-only', cur && '● current'].filter(Boolean).join('  ');
          if (tag) { c.font = FONT(19, true); c.fillStyle = HUD; c.fillText(tag, 24, 84); }
          lines(c, p.summary || (p.cards ? '' : 'Empty — describe your idea'), 24, tag ? 116 : 96, W - 48, 26, 3, FONT(21), '#93a4b8');
          (p.categories || []).forEach((k, j) => { c.fillStyle = C.COLORS[k] || C.COLORS.other; c.beginPath(); c.arc(30 + j * 20, H - 62, 6, 0, 7); c.fill(); });
          c.font = FONT(21, true); c.fillStyle = '#c9d1d9'; c.fillText(`${p.cards} components · ${p.modules || 0} modules${p.warnings ? `  ·  ${p.warnings} risk(s)` : ''}`, 24, H - 24);
          if (p.prices?.length) { c.textAlign = 'right'; c.fillStyle = '#7ee787'; c.fillText(p.prices.map(money).join(' · '), W - 24, H - 24); c.textAlign = 'left'; }
        }, { color: p.id === state.current ? HUD : '#2f81f7', delay: i * 0.05, onClick: () => X.openProject(p.id) });
        t.sel = p.id === state.current; t.redraw();
        place(t.mesh, a, 2.0, y); tiles.push(t);
      });
      // действия
      const acts = [
        ['＋ New project', '#3fb950', () => X.newProject()],
        ['Import project', HUD, () => X.openImport()],
        [state.settings.voice ? 'Voice: on' : 'Voice: off', '#a371f7', () => { C.setSetting('voice', !state.settings.voice); rebuild(); }],
        ...(pages > 1 ? [[`▶ More projects (${page + 1}/${pages})`, '#8b949e', () => { page = (page + 1) % pages; rebuild(); }]] : []),
      ];
      acts.forEach(([label, col, fn], i) => {
        const t = new Tile(G, 0.3, 0.075, (c, W, H) => { c.font = FONT(30, true); c.fillStyle = '#e6f6ff'; c.textAlign = 'center'; c.fillText(label, W / 2, H / 2 + 11); c.textAlign = 'left'; },
          { color: col, delay: 0.3 + i * 0.06, onClick: fn, px: 512 });
        const a = (i - (acts.length - 1) / 2) * 0.17; place(t.mesh, a, 1.75, 1.4); tiles.push(t);
      });
    }
    function update(dt, time) {
      seg.rotation.z += dt * (state.busy ? 1.6 : 0.4); ticks.rotation.z -= dt * 0.15; tri.rotation.z += dt * 0.25; torus.rotation.x = Math.sin(time * 0.5) * 0.3; torus.rotation.y = time * 0.3;
      const p = 0.85 + 0.15 * Math.sin(time * (state.busy ? 7 : 2));
      core.scale.setScalar(0.3 * p); halo.material.opacity = 0.12 + 0.05 * p;
      beam.material.opacity = 0.05 + 0.03 * Math.sin(time * 1.3);
      tiles.forEach(t => t.update(dt, time));
    }
    return { G, rebuild, update, targets: () => tiles.map(t => t.mesh), tiles };
  })();

  // =====================================================================
  // ЛОГИКА КОДА
  // =====================================================================
  const logic = (() => {
    const G = groups.logic, tiles = [], flows = [];
    let sel = null;
    const byId = new Map();
    function clear() {
      tiles.splice(0).forEach(t => t.dispose());
      flows.splice(0).forEach(f => { G.remove(f); f.geometry.dispose(); f.material.dispose(); });
      byId.clear();
    }
    function rebuild() {
      clear();
      const mods = C.logic(), b = C.board();
      if (!mods.length) {
        const t = new Tile(G, 0.7, 0.24, (c, W, H) => {
          c.textAlign = 'center';
          lines(c, b.cards.length ? 'No logic yet. Tap this tile — Claude will break every component into modules, functions and steps.' : 'Create an architecture first — describe your idea.', 40, 116, W - 80, 30, 3, FONT(23), '#c9d1d9');
          c.textAlign = 'left';
        }, { color: '#a371f7', onClick: b.cards.length ? () => X.run('logic') : null, px: 768 });
        place(t.mesh, 0, 1.6, 1.5); tiles.push(t); return;
      }
      const cols = [];
      const m = new Map(); for (const x of mods) { if (!m.has(x.card)) { m.set(x.card, []); cols.push(x.card); } m.get(x.card).push(x); }
      const n = cols.length, step = Math.min(0.52, 3.3 / Math.max(1, n));
      cols.forEach((cid, ci) => {
        const card = C.cardById(cid), col = C.COLORS[card?.category] || C.COLORS.other, a = (ci - (n - 1) / 2) * step;
        const head = new Tile(G, 0.4, 0.08, (c, W, H) => {
          c.fillStyle = col; c.beginPath(); c.arc(32, H / 2, 9, 0, 7); c.fill();
          lines(c, card ? C.choiceFor(card).name : cid, 54, H / 2 + 11, W - 150, 30, 1, FONT(30, true), '#ffffff');
          c.font = FONT(19); c.fillStyle = col; c.textAlign = 'right'; c.fillText(card?.category || '', W - 24, H / 2 + 8); c.textAlign = 'left';
        }, { color: col, delay: ci * 0.06, px: 512 });
        place(head.mesh, a, 2.05, 2.05); tiles.push(head); head.colMods = m.get(cid);
        const list = m.get(cid), dy = Math.min(0.17, 1.5 / list.length);
        list.forEach((mod, k) => {
          const t = new Tile(G, 0.38, Math.min(0.11, dy - 0.05), (c, W, H, self) => {
            c.font = FONT(17, true); const kw = c.measureText(mod.kind || '').width + 18;
            rrect(c, 22, 20, kw, 28, 7, '#1a2a3c'); c.fillStyle = '#9fc6ee'; c.fillText((mod.kind || '').toUpperCase(), 31, 40);
            lines(c, mod.name, 34 + kw, 42, W - 60 - kw - 60, 30, 1, FONT(27, true), '#ffffff');
            c.font = FONT(19); c.fillStyle = '#6e8fa9'; c.textAlign = 'right'; c.fillText(`${mod.functions.length} fn`, W - 22, 40); c.textAlign = 'left';
            if (H > 90) lines(c, mod.purpose, 22, 76, W - 44, 24, Math.floor((H - 60) / 24), FONT(19), '#93a4b8');
          }, { color: col, delay: ci * 0.06 + 0.1 + k * 0.04, onClick: () => select(mod.id), px: 512 });
          t.mod = mod; place(t.mesh, a, 2.05, 1.9 - k * dy - 0.02); tiles.push(t); byId.set(mod.id, t);
        });
      });
      // вызовы между модулями — энергетические трубки
      const seen = new Set();
      for (const mod of mods) for (const f of mod.functions) for (const call of f.calls || []) {
        const to = String(call).split('.')[0]; if (to === mod.id || !byId.has(to)) continue;
        const key = mod.id + '>' + to; if (seen.has(key)) continue; seen.add(key);
        const A = byId.get(mod.id).mesh.position.clone(), B = byId.get(to).mesh.position.clone();
        const tube = new THREE.Mesh(new THREE.TubeGeometry(new FlowCurve(A.multiplyScalar(0.985), B.multiplyScalar(0.985), 0.12), 24, 0.004, 5, false), createFlowMaterial(0xa371f7));
        tube.userData.from = mod.id; tube.userData.to = to; G.add(tube); flows.push(tube);
      }
      if (sel && !byId.has(sel)) sel = null;
      select(sel, true);
    }
    let rel = null;
    function select(id, quiet) {
      sel = id; rel = id ? C.logicRelated(id) : state.focusCard ? new Set(C.modulesOfCard(state.focusCard).map(m => m.id)) : null;
      if (rel && !rel.size) rel = null;
      for (const t of byId.values()) { const s = t.mod.id === id; t.dim = !!rel && !rel.has(t.mod.id); if (t.sel !== s) { t.sel = s; t.redraw(); } }
      for (const t of tiles) if (t.colMods) t.dim = !!rel && !t.colMods.some(m => rel.has(m.id));
      if (!quiet) X.showModule(byId.get(id)?.mod);
    }
    function update(dt, time) {
      tiles.forEach(t => t.update(dt, time));
      for (const f of flows) { const u = f.material.uniforms; u.time.value = time; u.opacity.value = !sel ? 0.9 : (f.userData.from === sel || f.userData.to === sel) ? 1.8 : 0.03; }
    }
    return { G, rebuild, update, select, refocus: () => select(sel, true), targets: () => tiles.filter(t => t.onClick).map(t => t.mesh), get sel() { return sel; }, tiles };
  })();

  // =====================================================================
  // DEVOPS: the selected section as a wall of 3D tiles (same look as the architecture); data and layout come from engine.js (dvScene)
  // =====================================================================
  const devops = (() => {
    const G = groups.devops, items = new Map(), tubes = []; let edgeSig = '';
    const UW = 0.40, UH = 0.27, GAP = 0.028, R = 2.1, TOP = 2.55;
    const LU = 833;                    // logical pixels per metre: 26 px text = 3.1 cm tall
    const ROLE = { primary: { b: '#2f7cf6', t: '#ffffff' }, ok: { b: '#1fa971', t: '#04170f' }, warn: { b: '#e0a030', t: '#1a1100' }, danger: { b: '#e5484d', t: '#ffffff' }, neutral: { b: '#3b475a', t: '#e6edf3' } };
    const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
    const shade = (h, f) => { const t = f < 0 ? 0 : 255, p = Math.abs(f); return '#' + hex(h).map(v => Math.round(v + (t - v) * p).toString(16).padStart(2, '0')).join(''); };
    const ease = k => 1 - Math.pow(1 - k, 3);
    const mkPlane = (w, h) => { const px = Math.min(1100, Math.floor(2048 / Math.max(1, w))) * w, m = canvasPlane(w, h, Math.max(64, Math.round(px))); m.geometry.dispose(); m.geometry = new THREE.PlaneGeometry(w, h, Math.max(1, Math.ceil(w / 0.04)), 1); bendPlane(m.geometry); return m; };
    const begin = (mesh, w, h) => { const cv = mesh.userData.canvas, c = cv.getContext('2d'), sc = cv.width / (w * LU); c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, cv.width, cv.height); c.setTransform(sc, 0, 0, sc, 0, 0); return c; };

    // bend everything around the viewer like a curved screen (cylinder of radius R)
    const cz = x => R * (1 - Math.cos(x / R));
    const bendPlane = geo => { const a = geo.attributes.position.array; for (let i = 0; i < a.length; i += 3) { const x = a[i]; a[i] = R * Math.sin(x / R); a[i + 2] += cz(x); } geo.attributes.position.needsUpdate = true; geo.computeBoundingSphere?.(); return geo; };

    class Base {
      constructor(sp, w, h, delay) {
        this.sp = sp; this.w = w; this.h = h; this.hover = false; this.t = -delay; this.hv = false; this.grp = new THREE.Group(); this.body = new THREE.Group(); this.grp.add(this.body);
        this.mats = []; this.fn = null; this.onClick = null; this.zk = 0;
      }
      fade(k) { for (const m of this.mats) m.opacity = k; }
      enter(dt) { if (this.t >= 1) return 1; this.t += dt / 0.42; const k = ease(Math.max(0, Math.min(1, this.t))); this.fade(k); return k; }
      dispose() {
        this.grp.parent?.remove(this.grp);
        this.grp.traverse(o => { o.geometry?.dispose(); if (o.material) { o.material.map?.dispose(); o.material.dispose(); } });
      }
    }

    // ---- flat information rectangle ----
    class Pane extends Base {
      constructor(sp, w, h, delay) {
        super(sp, w, h, delay);
        this.mesh = mkPlane(w, h); this.mesh.userData.tile = this; this.mesh.material.opacity = 0; this.mats.push(this.mesh.material); this.body.add(this.mesh); this.redraw();
      }
      redraw() {
        const sp = this.sp, c = begin(this.mesh, this.w, this.h), W = this.w * LU, H = this.h * LU, col = sp.color || '#5b6b80', act = !!sp.active, hov = this.hover && !!this.fn;
        rrect(c, 1.5, 1.5, W - 3, H - 3, 12, act ? '#102033' : hov ? '#101b29' : '#0c141f', act ? col : hov ? '#3a5372' : '#1d2b3d', act ? 3 : 1.5);
        rrect(c, 14, 18, 5, H - 36, 2.5, col);
        const x = 34, mw = W - x - 22; let y = 30;
        if (sp.badge) { c.font = FONT(20, true); const bw = c.measureText(sp.badge).width + 24; rrect(c, W - bw - 16, 14, bw, 32, 9, sp.badgeColor || '#30363d'); c.fillStyle = '#0b0f17'; c.fillText(sp.badge, W - bw - 4, 37); }
        if (sp.label) { c.font = FONT(22, true); c.fillStyle = '#8fa1b8'; c.fillText(String(sp.label).slice(0, Math.floor(mw / 11)), x, y + 8); y += 18; }
        if (sp.small) { c.font = FONT(26, true, sp.mono); c.fillStyle = act ? '#ffffff' : '#c9d1d9'; c.textBaseline = 'middle'; c.fillText(String(sp.title || sp.text || '').slice(0, Math.floor(mw / 13)), x, H / 2 + 1); c.textBaseline = 'alphabetic'; return this.done(); }
        const reserve = sp.bar ? 52 : sp.chart ? 0 : 16;
        if (sp.title) {
          let fs = sp.titleSize || 38; c.font = FONT(fs, true, sp.mono);
          while (fs > Math.max(20, (sp.titleSize || 38) * 0.6) && c.measureText(sp.title).width > mw) { fs -= 2; c.font = FONT(fs, true, sp.mono); }
          const n = lines(c, sp.title, x, y + fs + 4, mw, Math.round(fs * 1.15), sp.chart || sp.bar ? 1 : 2, FONT(fs, true, sp.mono), '#ffffff'); y += fs * 1.15 * n + 10;
        }
        if (sp.text) { const fs = sp.textSize || 26, room = Math.max(1, Math.floor((H - y - reserve) / (fs * 1.32))); const n = lines(c, sp.text, x, y + fs - 4, mw, Math.round(fs * 1.32), room, FONT(fs, false, sp.mono), '#dbe3ee'); y += n * fs * 1.32 + 6; }
        if (sp.sub) { const fs = 22; String(sp.sub).split('\n').forEach(ln => { const room = Math.floor((H - y - reserve) / (fs * 1.3)); if (room < 1) return; y += lines(c, ln, x, y + fs - 4, mw, Math.round(fs * 1.3), room, FONT(fs, false, sp.mono), '#93a4b8') * fs * 1.3; }); }
        if (sp.bar) { rrect(c, x, H - 36, mw, 12, 6, '#1a2736'); rrect(c, x, H - 36, Math.max(12, mw * Math.min(100, Math.max(0, sp.bar.pct)) / 100), 12, 6, sp.bar.color); }
        if (sp.chart && sp.chart.series.length > 1) this.chart(c, sp.chart, x, Math.max(y + 8, H * 0.4), W - 22, H - 24);
        this.done();
      }
      chart(c, ch, x0, y0, x1, y1) {
        const ser = [ch.series, ch.series2].filter(Boolean), cols = [ch.color, ch.color2], mx = Math.max(1, ...ser.flat()), n = ch.series.length;
        c.lineWidth = 1; c.strokeStyle = '#1a2736';
        for (const f of [0, 0.5, 1]) { const yy = y1 - (y1 - y0 - 18) * f - 2; c.beginPath(); c.moveTo(x0, yy); c.lineTo(x1, yy); c.stroke(); }
        c.font = FONT(18, false); c.fillStyle = '#6e7f99'; c.fillText(`max ${Math.round(mx)}${ch.unit || ''}`, x0, y0 + 10);
        ser.forEach((arr, k) => {
          const px = i => x0 + (x1 - x0 - 10) * i / (n - 1), py = v => y1 - 4 - (y1 - y0 - 24) * v / mx;
          if (ser.length === 1) { c.beginPath(); arr.forEach((v, i) => i ? c.lineTo(px(i), py(v)) : c.moveTo(px(i), py(v))); c.lineTo(px(n - 1), y1 - 4); c.lineTo(px(0), y1 - 4); c.closePath(); c.fillStyle = cols[0] + '24'; c.fill(); }
          c.beginPath(); arr.forEach((v, i) => i ? c.lineTo(px(i), py(v)) : c.moveTo(px(i), py(v))); c.lineWidth = 3; c.lineJoin = 'round'; c.strokeStyle = cols[k]; c.stroke();
          const lx = px(arr.length - 1), ly = py(arr[arr.length - 1]); c.beginPath(); c.arc(lx, ly, 6, 0, 7); c.fillStyle = cols[k]; c.fill(); c.lineWidth = 3; c.strokeStyle = '#0c141f'; c.stroke();
        });
        if (ch.names) { let lx = x1 - 6; c.font = FONT(20, true); [...ch.names].reverse().forEach((nm, ri) => { const k = ch.names.length - 1 - ri, tw = c.measureText(nm).width; lx -= tw; c.fillStyle = '#c9d1d9'; c.fillText(nm, lx, y0 + 10); lx -= 22; c.fillStyle = cols[k]; c.fillRect(lx, y0 + 1, 14, 4); c.fillRect(lx, y0 + 1, 14, 4); lx -= 22; }); }
      }
      done() { this.mesh.userData.tex.needsUpdate = true; }
      update(dt) {
        const k = this.enter(dt), zt = this.sp.active ? 0.014 : this.hover && this.fn ? 0.007 : 0;
        this.zk += (zt - this.zk) * Math.min(1, dt * 12); this.body.position.z = (1 - k) * -0.07 + this.zk;
        if (this.hover !== this.hv) { this.hv = this.hover; if (this.fn) this.redraw(); }
      }
    }

    // ---- raised 3D button: rounded slab (real depth) + a face that lifts on hover and sinks when pressed ----
    class Button extends Base {
      constructor(sp, w, h, delay) {
        super(sp, w, h, delay);
        this.r = Math.min(h * 0.3, 0.032); this.D = 0.018; this.d = 0.018; this.press = 0;
        const s = new THREE.Shape(), x = -w / 2, y = -h / 2, r = this.r, st = 0.04, ln = (x0, y0, x1, y1) => { const n = Math.max(1, Math.ceil(Math.abs(x1 - x0) / st)); for (let i = 1; i <= n; i++) s.lineTo(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n); };
        s.moveTo(x + r, y); ln(x + r, y, x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r); s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
        ln(x + w - r, y + h, x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r); s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y);
        this.slabMat = new THREE.MeshBasicMaterial({ color: 0x222222, transparent: true, opacity: 0 }); const pts = s.getPoints(6), np = pts.length, pos = new Float32Array(np * 2 * 3), idx = [];
        pts.forEach((q, i) => { pos[i * 6] = q.x; pos[i * 6 + 1] = q.y; pos[i * 6 + 3] = q.x; pos[i * 6 + 4] = q.y; pos[i * 6 + 5] = 1; });
        for (let i = 0; i < np; i++) { const j = (i + 1) % np; idx.push(i * 2, i * 2 + 1, j * 2, i * 2 + 1, j * 2 + 1, j * 2); }
        const sg = new THREE.BufferGeometry(); sg.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); sg.setIndex(idx); this.slabMat.side = THREE.DoubleSide; this.slab = new THREE.Mesh(sg, this.slabMat);
        { const arr = sg.attributes.position.array; this.ox = Float32Array.from({ length: arr.length / 3 }, (_, i) => arr[i * 3]); this.oz = Float32Array.from({ length: arr.length / 3 }, (_, i) => arr[i * 3 + 2]); } this.setDepth(this.d);
        this.mesh = mkPlane(w - 0.003, h - 0.003); this.mesh.userData.tile = this; this.mesh.material.opacity = 0; Object.assign(this.mesh.material, { polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }); this.mesh.renderOrder = 2; this.slab.renderOrder = 1;
        this.mats.push(this.slabMat, this.mesh.material); this.body.add(this.slab, this.mesh); this._click = () => { if (!this.fn) return; this.press = 0.16; this.fn(); this.redraw(); };
        this.redraw();
      }
      setDepth(d) { const a = this.slab.geometry.attributes.position, arr = a.array; for (let i = 0; i < this.ox.length; i++) { const x = this.ox[i]; arr[i * 3] = R * Math.sin(x / R); arr[i * 3 + 2] = this.oz[i] * d + cz(x); } a.needsUpdate = true; this.slab.geometry.computeBoundingSphere?.(); this.dd = d; }
      target() { const sp = this.sp; if (sp.disabled) return 0.003; if (this.press > 0 || (sp.active && sp.rail)) return 0.005; return this.hover ? 0.03 : this.D; }
      redraw() {
        const sp = this.sp, W = (this.w - 0.003) * LU, H = (this.h - 0.003) * LU, role = ROLE[sp.role] || ROLE.neutral, dis = !!sp.disabled, hov = this.hover && !dis, down = this.press > 0 || (sp.active && sp.rail);
        const base = dis ? '#2b3547' : hov ? shade(role.b, 0.14) : down ? shade(role.b, -0.08) : role.b, c = begin(this.mesh, this.w - 0.003, this.h - 0.003), r = this.r * LU;
        const g = c.createLinearGradient(0, 0, 0, H); g.addColorStop(0, dis ? '#303b4e' : shade(base, down ? 0.04 : 0.16)); g.addColorStop(0.55, base); g.addColorStop(1, shade(base, -0.12));
        rrect(c, 1.5, 1.5, W - 3, H - 3, r, g, shade(base, -0.38), 2.5);
        if (!dis && !down) { c.beginPath(); c.moveTo(r, 5); c.lineTo(W - r, 5); c.lineWidth = 2.5; c.strokeStyle = 'rgba(255,255,255,0.32)'; c.stroke(); }
        let fs = Math.min(H * 0.4, 34); c.font = FONT(fs, true); while (fs > 16 && c.measureText(sp.title).width > W - 28) { fs -= 1; c.font = FONT(fs, true); }
        c.fillStyle = dis ? '#9aa8bc' : role.t; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText(sp.title, W / 2, H / 2 + 2); c.textAlign = 'left'; c.textBaseline = 'alphabetic';
        if (sp.active && sp.rail) { c.fillStyle = 'rgba(255,255,255,0.9)'; rrect(c, W * 0.3, H - 15, W * 0.4, 4, 2, 'rgba(255,255,255,0.9)'); }
        this.slabMat.color.set(dis ? '#141b27' : shade(role.b, -0.52)); this.mesh.userData.tex.needsUpdate = true;
      }
      update(dt) {
        const k = this.enter(dt);
        if (this.press > 0) { this.press -= dt; if (this.press <= 0) this.redraw(); }
        this.d += (this.target() - this.d) * Math.min(1, dt * 16);
        if (Math.abs((this.dd ?? -1) - this.d) > 2e-4) this.setDepth(Math.max(0.001, this.d)); this.mesh.position.z = this.d + 0.002; this.body.position.z = (1 - k) * -0.07;
        if (this.hover !== this.hv) { this.hv = this.hover; this.redraw(); }
      }
    }

    const sigOf = sp => JSON.stringify([sp.kind, sp.title, sp.text, sp.sub, sp.label, sp.badge, sp.badgeColor, sp.color, sp.bar, sp.active, sp.chart, sp.dim, sp.role, sp.disabled, sp.mono, sp.small, !!sp.click]);
    const pos = sp => { const x = (sp.col + sp.w / 2 - 4) * UW, y = TOP - (sp.row + sp.h / 2) * UH; return [x / R, y]; };
    function clearTubes() { for (const o of tubes.splice(0)) { G.remove(o); o.geometry.dispose(); o.material.dispose?.(); } }
    function rebuild() {
      const S = X.dvScene ? X.dvScene() : { tiles: [], edges: [] }, keep = new Set(), at = new Map();
      for (const sp of S.tiles) {
        const w = sp.w * UW - GAP, h = sp.h * UH - GAP, k = `${sp.kind}:${sp.key}|${w.toFixed(2)}x${h.toFixed(2)}`, [a, y] = pos(sp);
        keep.add(k); let it = items.get(k); const sg = sigOf(sp);
        if (!it) { it = sp.kind === 'btn' ? new Button(sp, w, h, 0.02 * (sp.col + sp.row * 1.5)) : new Pane(sp, w, h, 0.02 * (sp.col + sp.row * 1.5)); it.sig = sg; items.set(k, it); G.add(it.grp); }
        else if (it.sig !== sg) { it.sig = sg; it.sp = sp; it.redraw(); } else it.sp = sp;
        it.fn = sp.click ? () => X.act(sp.click) : null;
        it.onClick = it.fn ? (it._click || (() => { it.fn(); })) : null;
        place(it.grp, a, R, y); at.set(sp.key, it.grp.position.clone());
      }
      for (const [k, it] of items) if (!keep.has(k)) { it.dispose(); items.delete(k); }
      const sig = JSON.stringify(S.edges) + [...at.values()].map(v => v.x.toFixed(2) + v.y.toFixed(2)).join();
      if (sig !== edgeSig) {
        edgeSig = sig; clearTubes();
        for (const [fa, fb] of S.edges) {
          const A = at.get(fa), B = at.get(fb); if (!A || !B) continue;
          const m = new THREE.Mesh(new THREE.TubeGeometry(new FlowCurve(A.clone().multiplyScalar(0.985), B.clone().multiplyScalar(0.985), 0.12), 24, 0.004, 5, false), createFlowMaterial(0x5ee7ff));
          G.add(m); tubes.push(m);
        }
      }
    }
    function update(dt, time) {
      items.forEach(t => t.update(dt, time));
      for (const m of tubes) { const u = m.material.uniforms; if (u) { u.time.value = time; u.opacity.value = 0.9; } }
    }
    return { G, rebuild, update, targets: () => [...items.values()].filter(t => t.onClick).map(t => t.mesh), get tiles() { return [...items.values()]; } };
  })();

  // =====================================================================
  // КОД: галактика файлов — кластеры папок, линии импортов и HTTP-вызовов
  // =====================================================================
  const code = (() => {
    const G = groups.code;
    let branches = null, dirNodes = [], bs = 1, comp = [];
    let inst = null, edgesI = null, edgesH = null, hlLines = null, labels = [], hoverLabel = null, selGlow = null, pos = [], baseCol = [], cm = null, sel = null, hov = null;
    const dummy = new THREE.Object3D(), tmpC = new THREE.Color();
    const BOX = 0.026;
    function clear() {
      if (branches) { G.remove(branches); branches.geometry.dispose(); branches.material.dispose(); branches = null; }
      dirNodes.forEach(n => { G.remove(n); n.material.dispose(); }); dirNodes = [];
      for (const o of [inst, edgesI, edgesH, hlLines, hoverLabel, selGlow]) if (o) { G.remove(o); o.geometry?.dispose(); o.material?.map?.dispose?.(); o.material?.dispose(); }
      labels.forEach(l => { G.remove(l); l.material.map.dispose(); l.material.dispose(); });
      inst = edgesI = edgesH = hlLines = hoverLabel = selGlow = null; labels = []; pos = []; baseCol = [];
    }
    function label(text, color = '#e6f6ff', h = 0.035) {
      const cv = document.createElement('canvas'), c = cv.getContext('2d'); c.font = FONT(30, true);
      cv.width = Math.min(1024, Math.ceil(c.measureText(text).width) + 36); cv.height = 48;
      c.font = FONT(30, true); rrect(c, 0, 0, cv.width, 48, 12, '#05090fdd', '#1f4a63', 2); c.fillStyle = color; c.fillText(text, 18, 34);
      const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace;
      const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, transparent: true, depthTest: false })); s.scale.set(cv.width / 48 * h, h, 1); s.renderOrder = 8; return s;
    }
    function rebuild() {
      clear();
      cm = state.codemap?.pid === state.project?.id ? state.codemap : null;
      if (!cm || !cm.files.length) {
        const s = label(cm ? 'No files yet — after “Write the code” a galaxy of files appears here' : 'Scanning project files (read-only)…', '#c9d1d9', 0.05);
        s.position.set(0, 1.6, -1.6); G.add(s); labels.push(s); return;
      }
      const N = Math.min(cm.files.length, 2500);
      const T = C.codeTree(cm); comp = T.comp;
      const R = 2.1, span = Math.min(2.9, Math.max(0.6, T.W * 0.034 / R)), ux = span / Math.max(1, T.W);
      const vy = Math.min(0.034, 1.75 / Math.max(1, T.H + 7)), top = 2.3;
      bs = Math.min(1, vy / 0.03, ux * R / 0.03);
      const P = (x, y) => { const a = (x - T.W / 2) * ux; return new THREE.Vector3(Math.sin(a) * R, top - y * vy, -Math.cos(a) * R); };
      inst = new THREE.InstancedMesh(new THREE.BoxGeometry(BOX, BOX, BOX), new THREE.MeshBasicMaterial({ color: 0xffffff }), N);
      pos = new Array(N);
      for (let i = 0; i < N; i++) pos[i] = P(T.fx[i], T.fy[i]);
      // ветки дерева: от папки вниз, вдоль, вниз к дочерней
      const br = [];
      for (const d of T.dirs) {
        if (d.parent < 0) continue;
        const p = T.dirs[d.parent], my = d.y - 1.3;
        const a = P(p.x - 0.5, p.y + 0.3), b = P(p.x - 0.5, my), c = P(d.x - 0.5, my), e = P(d.x - 0.5, d.y - 0.3);
        br.push(a, b); const steps = Math.max(1, Math.ceil(Math.abs(d.x - p.x) / 6));
        for (let k = 0; k < steps; k++) br.push(P(p.x - 0.5 + (d.x - p.x) * k / steps, my), P(p.x - 0.5 + (d.x - p.x) * (k + 1) / steps, my));
        br.push(c, e);
      }
      if (br.length) { const g = new THREE.BufferGeometry().setFromPoints(br);
        branches = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0x2f6f99, transparent: true, opacity: 0.55, depthWrite: false })); G.add(branches); }
      // узлы папок + подписи
      const nodeGeo = new THREE.OctahedronGeometry(BOX * 0.7);
      T.dirs.forEach((d, k) => {
        const col = new THREE.Color(C.COLORS[C.cardById(d.comp)?.category] || '#5ee7ff');
        const n = new THREE.Mesh(nodeGeo, new THREE.MeshBasicMaterial({ color: col })); n.position.copy(P(d.x - 0.5, d.y)); G.add(n); dirNodes.push(n);
        if (k < 90) { const lb = label(d.depth === 0 ? `◎ ${d.name}` : `${d.name}/ · ${d.nFiles}`, d.depth === 0 ? '#ffffff' : '#9ff3ff', d.depth === 0 ? 0.042 : 0.03);
          lb.position.copy(n.position).add(new THREE.Vector3(0, 0.035, 0)).multiplyScalar(0.985); G.add(lb); labels.push(lb); }
      });
      for (let i = 0; i < N; i++) {
        dummy.position.copy(pos[i]); dummy.lookAt(0, pos[i].y, 0); dummy.scale.setScalar(bs); dummy.updateMatrix(); inst.setMatrixAt(i, dummy.matrix);
        baseCol[i] = new THREE.Color(C.LANG_COLORS[cm.files[i].l] || C.LANG_COLORS.other); inst.setColorAt(i, baseCol[i]);
      }
      inst.instanceMatrix.needsUpdate = true; inst.instanceColor.needsUpdate = true; G.add(inst);
      const seg = (list, color, op) => {
        const arr = []; for (const [a, b] of list) if (a < N && b < N) arr.push(pos[a].x, pos[a].y, pos[a].z, pos[b].x, pos[b].y, pos[b].z);
        if (!arr.length) return null;
        const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(arr, 3));
        const l = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color, transparent: true, opacity: op, blending: THREE.AdditiveBlending, depthWrite: false })); G.add(l); return l;
      };
      edgesI = seg(cm.edges.slice(0, 6000), 0x5ee7ff, 0.07);
      edgesH = seg(cm.http.map(([a, b]) => [a, b]), 0xffb547, 0.6);
      hoverLabel = label(' '); hoverLabel.visible = false; G.add(hoverLabel);
      selGlow = glowSprite(0xffffff, 0.9); selGlow.scale.setScalar(0.09); selGlow.visible = false; G.add(selGlow);
      if (sel != null && sel < N) select(sel, true); else sel = null;
    }
    function setScale(i, s) { if (i == null || !inst || i >= pos.length) return; dummy.position.copy(pos[i]); dummy.lookAt(0, pos[i].y, 0); dummy.scale.setScalar(s * bs); dummy.updateMatrix(); inst.setMatrixAt(i, dummy.matrix); inst.instanceMatrix.needsUpdate = true; }
    function select(i, quiet) {
      if (!inst) return;
      if (sel != null) setScale(sel, 1);
      sel = i;
      if (hlLines) { G.remove(hlLines); hlLines.geometry.dispose(); hlLines.material.dispose(); hlLines = null; }
      const fc = state.focusCard, fcOn = i == null && fc && comp.some(c => c === fc);
      for (let k = 0; k < pos.length; k++) inst.setColorAt(k, i == null && !fcOn ? baseCol[k] : fcOn && comp[k] === fc ? tmpC.copy(baseCol[k]).multiplyScalar(1.4) : tmpC.copy(baseCol[k]).multiplyScalar(i == null ? 0.2 : 0.35));
      if (i != null) {
        const rel = new Set([i, ...cm.out[i], ...cm.inn[i], ...cm.httpOut[i].map(x => x[0]), ...cm.httpIn[i].map(x => x[0])]);
        rel.forEach(k => k < pos.length && inst.setColorAt(k, baseCol[k]));
        inst.setColorAt(i, tmpC.set(0xffffff)); setScale(i, 1.9);
        const arr = [], cols = [];
        const push = (a, b, c) => { if (a >= pos.length || b >= pos.length) return; arr.push(pos[a].x, pos[a].y, pos[a].z, pos[b].x, pos[b].y, pos[b].z); cols.push(c.r, c.g, c.b, c.r, c.g, c.b); };
        const cOut = new THREE.Color(0x5ee7ff), cIn = new THREE.Color(0xa371f7), cH = new THREE.Color(0xffb547);
        cm.out[i].forEach(b => push(i, b, cOut)); cm.inn[i].forEach(a => push(a, i, cIn));
        cm.httpOut[i].forEach(([b]) => push(i, b, cH)); cm.httpIn[i].forEach(([a]) => push(a, i, cH));
        if (arr.length) {
          const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(arr, 3)); g.setAttribute('color', new THREE.Float32BufferAttribute(cols, 3));
          hlLines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 1, blending: THREE.AdditiveBlending, depthWrite: false })); G.add(hlLines);
        }
        selGlow.position.copy(pos[i]); selGlow.visible = true;
      } else if (selGlow) selGlow.visible = false;
      inst.instanceColor.needsUpdate = true;
      if (edgesI) edgesI.material.opacity = i == null ? 0.07 : 0.0;
      if (branches) branches.material.opacity = i == null ? 0.55 : 0.2;
      if (!quiet) X.showFile(i);
    }
    function hover(i) {
      if (i === hov) return;
      if (hov != null && hov !== sel) setScale(hov, 1);
      hov = i;
      if (i == null || !cm) { if (hoverLabel) hoverLabel.visible = false; return; }
      if (i !== sel) setScale(i, 1.5);
      const f = cm.files[i];
      G.remove(hoverLabel); hoverLabel.material.map.dispose(); hoverLabel.material.dispose();
      hoverLabel = label(`${f.p}  ·  ${cm.out[i].length}→ ${cm.inn[i].length}←${cm.httpOut[i].length ? ` · web ${cm.httpOut[i].length}` : ''}`, '#ffffff', 0.032);
      hoverLabel.position.copy(pos[i]).add(new THREE.Vector3(0, 0.05, 0)).multiplyScalar(0.97); G.add(hoverLabel);
    }
    function update(dt, time) {
      if (selGlow?.visible) selGlow.material.opacity = 0.6 + 0.3 * Math.sin(time * 5);
      if (edgesH) edgesH.material.opacity = 0.45 + 0.2 * Math.sin(time * 3);
    }
    return { G, rebuild, update, select, hover, refocus: () => { if (inst && sel == null) select(null, true); }, targets: () => inst ? [inst] : [], get sel() { return sel; } };
  })();

  return { hub, logic, devops, code, Tile };
}
