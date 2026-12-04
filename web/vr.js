import * as THREE from 'three';
import { VRButton } from 'three/addons/webxr/VRButton.js';
import { XRControllerModelFactory } from 'three/addons/webxr/XRControllerModelFactory.js';
import * as C from './core.js';
const { state, on } = C;

const $ = id => document.getElementById(id);
const V = () => new THREE.Vector3();
const _a = V(), _b = V(), _c = V(), _d = V(), _up = new THREE.Vector3(0, 1, 0);
const easeOutBack = t => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2); };

// =====================================================================
// СЦЕНА И ЭФФЕКТЫ
// =====================================================================
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(devicePixelRatio);
renderer.setSize(innerWidth, innerHeight);
renderer.xr.enabled = true;
renderer.xr.setReferenceSpaceType('local-floor');
// Качество: «чётко» — суперсэмплинг, мипмапы, без фовеации; «быстро» — для слабых сцен
const QUALITY = localStorage.getItem('vrsb-quality') || 'sharp';
const QS = QUALITY === 'sharp' ? { k: 1.25, mip: true, fov: 0, fb: 1.2, card: 768 } : { k: 0.75, mip: false, fov: 1, fb: 1.0, card: 512 };
renderer.xr.setFramebufferScaleFactor(QS.fb);
renderer.xr.setFoveation?.(QS.fov);
const MAX_ANISO = renderer.capabilities.getMaxAnisotropy();
document.body.appendChild(renderer.domElement);
document.body.appendChild(VRButton.createButton(renderer));

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x03050a);
scene.fog = new THREE.FogExp2(0x03050a, 0.045);
const camera = new THREE.PerspectiveCamera(80, innerWidth / innerHeight, 0.05, 200);
camera.position.set(0, 1.6, 0.3);
camera.lookAt(0, 1.5, -1);
addEventListener('resize', () => { camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix(); renderer.setSize(innerWidth, innerHeight); });

function radialTex(inner = 'rgba(255,255,255,1)', outer = 'rgba(255,255,255,0)', size = 128) {
  const cv = document.createElement('canvas'); cv.width = cv.height = size;
  const ctx = cv.getContext('2d'), g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  g.addColorStop(0, inner); g.addColorStop(0.35, inner.replace(/[\d.]+\)$/, '0.35)')); g.addColorStop(1, outer);
  ctx.fillStyle = g; ctx.fillRect(0, 0, size, size);
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace; return t;
}
const GLOW = radialTex();
const glowSprite = (color, opacity = 0.5) => new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false }));

// звёзды
const stars = (() => {
  const n = 900, pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    const r = 25 + Math.random() * 25, th = Math.random() * Math.PI * 2, ph = Math.acos(Math.random() * 1.6 - 0.6);
    pos.set([r * Math.sin(ph) * Math.cos(th), r * Math.cos(ph) + 2, r * Math.sin(ph) * Math.sin(th)], i * 3);
    const c = new THREE.Color().setHSL(0.55 + Math.random() * 0.2, 0.6, 0.6 + Math.random() * 0.4);
    col.set([c.r, c.g, c.b], i * 3);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3));
  const p = new THREE.Points(g, new THREE.PointsMaterial({ size: 0.12, map: GLOW, vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, fog: false }));
  scene.add(p); return p;
})();
// пол: сетка + свечение
const grid = new THREE.GridHelper(30, 60, 0x1f6feb, 0x0f1a2a);
grid.material.transparent = true; grid.material.opacity = 0.35; scene.add(grid);
const floorGlow = new THREE.Mesh(new THREE.CircleGeometry(3.2, 48), new THREE.MeshBasicMaterial({ map: radialTex('rgba(47,129,247,0.55)'), transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }));
floorGlow.rotation.x = -Math.PI / 2; floorGlow.position.y = 0.002; scene.add(floorGlow);
// парящие пылинки
const dust = (() => {
  const n = 220, pos = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) pos.set([(Math.random() - 0.5) * 8, Math.random() * 3, (Math.random() - 0.5) * 8], i * 3);
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const p = new THREE.Points(g, new THREE.PointsMaterial({ size: 0.025, map: GLOW, color: 0x7aa7ff, transparent: true, opacity: 0.6, depthWrite: false, blending: THREE.AdditiveBlending }));
  scene.add(p); return p;
})();

// =====================================================================
// ХОЛСТЫ И ТЕКСТ
// =====================================================================
function canvasPlane(w, h, px = 512) {
  const canvas = document.createElement('canvas');
  canvas.width = px; canvas.height = Math.max(8, Math.round(px * h / w));
  const tex = canvasTex(canvas);
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: tex, transparent: true, side: THREE.DoubleSide }));
  mesh.userData.canvas = canvas; mesh.userData.tex = tex;
  return mesh;
}
function canvasTex(cv) {
  const t = new THREE.CanvasTexture(cv);
  t.colorSpace = THREE.SRGBColorSpace; t.magFilter = THREE.LinearFilter;
  if (QS.mip) { t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; t.anisotropy = MAX_ANISO; }
  else { t.generateMipmaps = false; t.minFilter = THREE.LinearFilter; }
  return t;
}
// непрозрачные плоскости с вырезом по альфе: нет мерцания от сортировки прозрачных слоёв
function solid(mesh) { mesh.material.transparent = false; mesh.material.alphaTest = 0.5; mesh.material.needsUpdate = true; return mesh; }
function wrap(ctx, text, maxW) {
  const out = [];
  for (const para of String(text ?? '').split('\n')) {
    let cur = '';
    for (const word of para.split(/(\s+)/)) {
      if (!word) continue;
      const t = cur + word;
      if (ctx.measureText(t).width > maxW && cur.trim()) {
        out.push(cur.trimEnd()); cur = word.trimStart();
        while (ctx.measureText(cur).width > maxW && cur.length > 1) { // очень длинное слово
          let k = cur.length; while (k > 1 && ctx.measureText(cur.slice(0, k)).width > maxW) k--;
          out.push(cur.slice(0, k)); cur = cur.slice(k);
        }
      } else cur = t;
    }
    out.push(cur.trimEnd());
  }
  return out;
}
function rrect(ctx, x, y, w, h, r, fill, stroke, lw = 2) {
  ctx.beginPath(); ctx.roundRect(x, y, w, h, r);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.lineWidth = lw; ctx.strokeStyle = stroke; ctx.stroke(); }
}
const FONT = (size, bold, mono) => `${bold ? 'bold ' : ''}${size}px ${mono ? 'ui-monospace, Consolas, monospace' : 'system-ui, sans-serif'}`;

// =====================================================================
// ОКНА: двигаются, авто-высота с плавным раскрытием, скролл стиком
// =====================================================================
const PPM = 1500, K = QS.k, HEAD_H = 0.056, PAD = 22; // K — реальное разрешение текстур окон
const RENDER_GAP = { console: 400, chat: 250 };
let renderBudget = 1;
const windows = new Map();
const LAYOUT_KEY = 'vrsb-vr-layout';
let savedLayout = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}');
const DEFAULTS = { // угол (рад, минус — слева), дистанция, высота шапки
  control: [0, 0.62, 1.12], details: [0.62, 0.72, 1.18], chat: [-0.68, 0.85, 1.45], console: [-1.3, 0.95, 1.42],
  projects: [-1.9, 1.0, 1.5], history: [-2.5, 1.0, 1.45], warnings: [0.68 + 0.55, 0.9, 1.45], endpoints: [1.85, 0.95, 1.45], sim: [2.45, 1.0, 1.45],
};
function headPos() { const p = V(); camera.getWorldPosition(p); if (!renderer.xr.isPresenting) p.set(0, 1.6, 0); return p; }

class Win {
  constructor(id, title, icon, { w = 0.55, maxH = 0.7, follow = false, onClick = () => {} } = {}) {
    Object.assign(this, { id, title, icon, w, maxH, follow, onClick, blocks: [], regions: [], scroll: 0, contentH: 0,
      visH: 0.1, visPx: 100, collapsed: false, hover: null, dirty: true, badge: '', badgeColor: '#2f81f7', lastRender: 0, headSig: '' });
    this.W = Math.round(w * PPM);
    this.group = new THREE.Group();
    this.head = canvasPlane(w, HEAD_H, Math.round(this.W * K));
    this.head.userData.win = this; this.head.userData.part = 'head'; solid(this.head);
    this.bodyCv = document.createElement('canvas'); this.bodyCv.width = Math.round(this.W * K); this.bodyCv.height = 70;
    this.bodyTex = canvasTex(this.bodyCv);
    this.body = new THREE.Mesh(new THREE.PlaneGeometry(w, 0.1), new THREE.MeshBasicMaterial({ map: this.bodyTex, transparent: true, side: THREE.DoubleSide }));
    this.body.userData.win = this; this.body.userData.part = 'body'; solid(this.body);
    // подсветка под лучом — отдельная полупрозрачная плашка, без перерисовки текстуры
    this.hl = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ color: 0x58a6ff, transparent: true, opacity: 0.16, depthWrite: false }));
    this.hl.position.z = 0.0015; this.hl.visible = false; this.body.add(this.hl);
    this.group.add(this.head, this.body);
    scene.add(this.group); windows.set(id, this);
    this.place(savedLayout[id]);
  }
  place(L) {
    if (L) { this.group.position.fromArray(L.p); this.group.quaternion.fromArray(L.q); this.collapsed = !!L.c; }
    else {
      const [a, d, y] = DEFAULTS[this.id] || [0, 0.8, 1.3];
      this.group.position.set(Math.sin(a) * d, y, -Math.cos(a) * d);
      this.group.lookAt(0, 1.55, 0);
      this.collapsed = false;
    }
    this.dirty = true;
  }
  set(blocks) { this.blocks = blocks; this.dirty = true; }
  drawHead() {
    const sig = [this.title, this.badge, this.badgeColor, this.collapsed].join('|');
    if (sig === this.headSig) return;
    this.headSig = sig;
    const cv = this.head.userData.canvas, ctx = cv.getContext('2d'), W = this.W, H = Math.round(HEAD_H * PPM);
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height); ctx.setTransform(K, 0, 0, K, 0, 0);
    const g = ctx.createLinearGradient(0, 0, W, 0); g.addColorStop(0, '#16233a'); g.addColorStop(1, '#0f1622');
    rrect(ctx, 2, 2, W - 4, H - 4, 22, g, '#2b3a52', 3);
    ctx.fillStyle = '#6e7f99'; ctx.font = FONT(30, true); ctx.fillText('⠿', 18, H / 2 + 11);
    ctx.fillStyle = '#e6edf3'; ctx.font = FONT(34, true); ctx.fillText(`${this.icon} ${this.title}`, 52, H / 2 + 12);
    if (this.badge) {
      ctx.font = FONT(26, true); const bw = ctx.measureText(this.badge).width + 28, bx = W - 92 - bw;
      rrect(ctx, bx, H / 2 - 20, bw, 40, 20, this.badgeColor); ctx.fillStyle = '#fff'; ctx.fillText(this.badge, bx + 14, H / 2 + 9);
    }
    ctx.fillStyle = '#c9d1d9'; ctx.font = FONT(36, true); ctx.fillText(this.collapsed ? '▸' : '▾', W - 58, H / 2 + 13);
    this.head.userData.tex.needsUpdate = true;
  }
  layout(ctx) {
    const W = this.W, ops = [], regions = [];
    let y = PAD;
    const inner = W - PAD * 2;
    for (const b of this.blocks) {
      if (b.t === 'gap') { y += b.h ?? 10; continue; }
      if (b.t === 'hdr') {
        const yy = y;
        ops.push(c => { c.font = FONT(21, true); c.fillStyle = '#7d8b9f'; c.fillText(b.text.toUpperCase(), PAD, yy + 22); c.fillStyle = '#1f2937'; c.fillRect(PAD, yy + 32, inner, 2); });
        y += 44; continue;
      }
      if (b.t === 'text') {
        const size = b.size || 26, lh = Math.round(size * 1.32), bx = b.bg || b.border ? 16 : 0, indent = b.indent || 0;
        ctx.font = FONT(size, b.bold, b.mono);
        const maxW = inner - indent - bx * 2 - (b.bubble ? inner * 0.12 : 0);
        const lines = wrap(ctx, b.text, maxW);
        const tw = b.bubble ? Math.min(maxW, Math.max(...lines.map(l => ctx.measureText(l).width))) + bx * 2 : inner - indent;
        const h = lines.length * lh + bx * 1.4;
        const x = b.align === 'right' ? W - PAD - tw : PAD + indent, yy = y;
        ops.push((c, hov) => {
          if (b.bg || b.border || hov) rrect(c, x, yy, tw, h, 16, hov ? (b.bg ? lighten(b.bg) : '#ffffff10') : b.bg, b.border, 2);
          c.font = FONT(size, b.bold, b.mono); c.fillStyle = b.color || '#e6edf3';
          lines.forEach((l, i) => c.fillText(l, x + bx, yy + bx * 0.7 + (i + 1) * lh - lh * 0.26));
        });
        if (b.click) regions.push({ id: b.click, x, y, w: tw, h, op: ops.length - 1 });
        y += h + (b.mb ?? 8); continue;
      }
      if (b.t === 'item') {
        const yy = y, x = PAD, w = inner, p = 16;
        let bw = 0;
        ctx.font = FONT(19, true); if (b.badge) bw = ctx.measureText(b.badge).width + 22;
        ctx.font = FONT(b.titleSize || 26, true);
        const tl = wrap(ctx, b.title || '', w - p * 2 - (bw ? bw + 12 : 0));
        ctx.font = FONT(b.subSize || 22, false, b.mono);
        const sl = b.sub ? wrap(ctx, b.sub, w - p * 2) : [];
        const tlh = Math.round((b.titleSize || 26) * 1.3), slh = Math.round((b.subSize || 22) * 1.35);
        const h = p * 1.6 + tl.length * tlh + (sl.length ? 6 + sl.length * slh : 0);
        ops.push((c, hov) => {
          rrect(c, x, yy, w, h, 16, hov ? '#1d2a3d' : (b.bg || '#121a26'), b.active ? '#58a6ff' : (b.border || '#223044'), b.active ? 4 : 2);
          if (b.stripe) { c.fillStyle = b.stripe; c.beginPath(); c.roundRect(x, yy, 7, h, [16, 0, 0, 16]); c.fill(); }
          if (b.badge) { c.font = FONT(19, true); rrect(c, x + p, yy + p * 0.8, bw, 30, 8, b.badgeColor || '#30363d'); c.fillStyle = b.badgeText || '#0b0f17'; c.fillText(b.badge, x + p + 11, yy + p * 0.8 + 22); }
          c.font = FONT(b.titleSize || 26, true); c.fillStyle = b.color || '#e6edf3';
          tl.forEach((l, i) => c.fillText(l, x + p + (bw ? bw + 12 : 0), yy + p * 0.8 + (i + 1) * tlh - tlh * 0.24));
          c.font = FONT(b.subSize || 22, false, b.mono); c.fillStyle = b.subColor || '#9da7b3';
          sl.forEach((l, i) => c.fillText(l, x + p, yy + p * 0.8 + tl.length * tlh + 6 + (i + 1) * slh - slh * 0.26));
        });
        if (b.click) regions.push({ id: b.click, x, y, w, h, op: ops.length - 1 });
        y += h + (b.mb ?? 10); continue;
      }
      if (b.t === 'btns') {
        const size = b.size || 25, bh = Math.round(size * 1.85), gap = 10;
        ctx.font = FONT(size, true);
        let x = PAD, rowY = y;
        for (const it of b.items) {
          const bw = Math.min(inner, ctx.measureText(it.label).width + 34);
          if (x + bw > W - PAD && x > PAD) { x = PAD; rowY += bh + gap; }
          const bx = x, by = rowY;
          ops.push((c, hov) => {
            const fill = it.danger ? '#b62324' : it.active ? '#1f6feb' : hov && !it.disabled ? '#2b3a52' : '#1a2331';
            rrect(c, bx, by, bw, bh, bh / 2, fill, it.active ? '#79b8ff' : (it.color || '#33425a'), 2);
            c.globalAlpha = it.disabled ? 0.35 : 1; c.font = FONT(size, true); c.fillStyle = '#e6edf3';
            c.fillText(it.label, bx + 17, by + bh / 2 + size * 0.36); c.globalAlpha = 1;
          });
          if (!it.disabled) regions.push({ id: it.id, x: bx, y: by, w: bw, h: bh, op: ops.length - 1 });
          x += bw + gap;
        }
        y = rowY + bh + (b.mb ?? 12); continue;
      }
      if (b.t === 'kv') {
        const size = b.size || 23, lh = Math.round(size * 1.35), kw = Math.round(inner * (b.kw || 0.36));
        for (const [k, v, col] of b.rows) {
          ctx.font = FONT(size, true);
          const vl = wrap(ctx, String(v), inner - kw - 10), yy = y;
          ops.push(c => {
            c.font = FONT(size); c.fillStyle = '#7d8b9f'; c.fillText(k, PAD, yy + lh * 0.78);
            c.font = FONT(size, true); c.fillStyle = col || '#e6edf3'; vl.forEach((l, i) => c.fillText(l, PAD + kw, yy + (i + 0.78) * lh));
          });
          y += vl.length * lh + 4;
        }
        y += b.mb ?? 8; continue;
      }
    }
    return { ops, regions, h: y + PAD * 0.5 };
  }
  render() {
    this.dirty = false;
    this.drawHead();
    this.body.visible = !this.collapsed;
    if (this.collapsed) return;
    const ctx = this.bodyCv.getContext('2d');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    const { ops, regions, h } = this.layout(ctx);
    const atBottom = this.scroll >= this.contentH - this.visPx - 4;
    this.contentH = h; this.regions = regions;
    const visPx = Math.round(Math.max(80, Math.min(h, this.maxH * PPM)));
    if (visPx !== this.visPx) {
      const prevH = this.visH;
      this.visPx = visPx;
      this.bodyCv.height = Math.round(visPx * K);
      this.bodyTex.dispose();
      this.bodyTex = canvasTex(this.bodyCv);
      this.body.material.map = this.bodyTex; this.body.material.needsUpdate = true;
      this.visH = visPx / PPM;
      this.body.geometry.dispose(); this.body.geometry = new THREE.PlaneGeometry(this.w, this.visH);
      this.body.scale.y = Math.max(0.05, prevH / this.visH);
    }
    const maxScroll = Math.max(0, h - visPx);
    if (this.follow && (atBottom || this.scroll === Infinity)) this.scroll = maxScroll;
    this.scroll = Math.max(0, Math.min(maxScroll, this.scroll === Infinity ? maxScroll : this.scroll));
    const W = this.W, H = visPx;
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, this.bodyCv.width, this.bodyCv.height); ctx.setTransform(K, 0, 0, K, 0, 0);
    const g = ctx.createLinearGradient(0, 0, 0, H); g.addColorStop(0, '#0c121bF2'); g.addColorStop(1, '#070b11F2');
    rrect(ctx, 2, 2, W - 4, H - 4, 24, g, '#1e2a3b', 3);
    ctx.save(); ctx.beginPath(); ctx.roundRect(4, 4, W - 8, H - 8, 22); ctx.clip();
    ctx.translate(0, -this.scroll);
    ops.forEach(op => op(ctx, false));
    ctx.restore();
    if (maxScroll > 0) { // полоса прокрутки + «тень» снизу
      const th = Math.max(40, H * H / h), ty = (H - th) * (this.scroll / maxScroll);
      rrect(ctx, W - 14, ty + 6, 7, th - 12, 4, '#58a6ff88');
      if (this.scroll < maxScroll - 2) { const sg = ctx.createLinearGradient(0, H - 60, 0, H); sg.addColorStop(0, '#07090e00'); sg.addColorStop(1, '#07090eee'); ctx.fillStyle = sg; ctx.fillRect(4, H - 60, W - 8, 56); }
    }
    this.bodyTex.needsUpdate = true;
    this.lastRender = performance.now();
    this.placeHL();
  }
  placeHL() {
    const r = !this.collapsed && this.hover && this.regions.find(x => x.id === this.hover);
    const y0 = r ? r.y - this.scroll : 0;
    if (!r || y0 + r.h < 0 || y0 > this.visPx) { this.hl.visible = false; return; }
    this.hl.visible = true;
    this.hl.position.x = (r.x + r.w / 2) / PPM - this.w / 2;
    this.hl.position.y = this.visH / 2 - (y0 + r.h / 2) / PPM;
    this.hl.scale.set(r.w / PPM, r.h / PPM, 1);
  }
  update(dt, now) {
    if (this.dirty && renderBudget > 0 && now - this.lastRender > (RENDER_GAP[this.id] || 120)) { renderBudget--; this.render(); }
    if (this.body.scale.y !== 1) { this.body.scale.y += (1 - this.body.scale.y) * Math.min(1, dt * 9); if (Math.abs(1 - this.body.scale.y) < 0.004) this.body.scale.y = 1; }
    this.body.position.y = -HEAD_H / 2 - 0.006 - (this.visH * this.body.scale.y) / 2;
  }
  regionAt(uv) {
    const x = uv.x * this.W, y = (1 - uv.y) * this.visPx + this.scroll;
    return this.regions.find(r => x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h)?.id || null;
  }
  scrollBy(px) { const max = Math.max(0, this.contentH - this.visPx); const s = Math.max(0, Math.min(max, this.scroll + px)); if (s !== this.scroll) { this.scroll = s; this.dirty = true; } }
  pulse() {}
}
function lighten(hex) { return hex.length === 7 ? hex + 'cc' : '#1d2a3d'; }
function saveLayout() {
  savedLayout = {};
  for (const [id, w] of windows) savedLayout[id] = { p: w.group.position.toArray(), q: w.group.quaternion.toArray(), c: w.collapsed };
  localStorage.setItem(LAYOUT_KEY, JSON.stringify(savedLayout));
}
const dirty = (...ids) => ids.forEach(id => { const w = windows.get(id); if (w) w.dirty = true; });

// =====================================================================
// КАРТОЧКИ, СВЯЗИ, ЗАГОЛОВОК
// =====================================================================
const cardMeshes = new Map();
let selectedId = null, showLabels = true, statusText = 'Нажми «🎤 Говорить» и расскажи идею.', statusColor = '#8b949e';
function drawCard(m) {
  const c = m.userData.card, cv = m.userData.canvas, ctx = cv.getContext('2d'), sc = cv.width / 512, W = 512, H = Math.round(cv.height / sc);
  const col = C.COLORS[c.category] || C.COLORS.other, sel = c.id === selectedId, { name, unused } = C.choiceFor(c);
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height); ctx.setTransform(sc, 0, 0, sc, 0, 0);
  const g = ctx.createLinearGradient(0, 0, 0, H); g.addColorStop(0, sel ? '#1d2b42' : '#141c28'); g.addColorStop(1, '#0b1018');
  rrect(ctx, 4, 4, W - 8, H - 8, 26, g, sel ? '#ffffff' : col, sel ? 10 : 4);
  ctx.globalAlpha = unused ? 0.4 : 1;
  ctx.fillStyle = col; ctx.font = FONT(21, true); ctx.fillText(c.category.toUpperCase(), 26, 42);
  ctx.fillStyle = '#e6edf3'; ctx.font = FONT(40, true); ctx.fillText(wrap(ctx, name, W - 52)[0] || '', 26, 92);
  ctx.fillStyle = '#c3ccd6'; ctx.font = FONT(23);
  wrap(ctx, unused ? 'Не нужен в этом сетапе' : c.why, W - 52).slice(0, 4).forEach((l, i, a) => ctx.fillText(i === 3 && a.length === 4 ? l + '…' : l, 26, 132 + i * 28));
  ctx.globalAlpha = 1;
  m.userData.tex.needsUpdate = true;
}
const BADGE_TEX = {};
function badgeTex(color) {
  if (BADGE_TEX[color]) return BADGE_TEX[color];
  const cv = document.createElement('canvas'); cv.width = cv.height = 96; const ctx = cv.getContext('2d');
  ctx.fillStyle = color; ctx.beginPath(); ctx.arc(48, 48, 40, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = '#fff'; ctx.font = FONT(60, true); ctx.textAlign = 'center'; ctx.fillText('!', 48, 70);
  return (BADGE_TEX[color] = canvasTex(cv));
}
function layoutCards(force) {
  const b = C.board(), byLayer = new Map();
  for (const c of b.cards) { if (!byLayer.has(c.layer)) byLayer.set(c.layer, []); byLayer.get(c.layer).push(c); }
  const layers = [...byLayer.keys()].sort((a, b) => a - b);
  let changed = false;
  layers.forEach((ly, li) => {
    const col = byLayer.get(ly), base = layers.length === 1 ? 0 : (-1 + 2 * li / (layers.length - 1)) * 0.9;
    col.forEach((c, k) => {
      const m = cardMeshes.get(c.id); if (!m || (c.pos && c.rot && !force)) return;
      const sub = Math.floor(k / 4), idx = k % 4, n = Math.min(4, col.length - sub * 4);
      const a = base + sub * 0.19 * (base < 0 ? -1 : 1), r = 2.05 + sub * 0.05, y = 1.85 + ((n - 1) / 2 - idx) * 0.29;
      m.position.set(Math.sin(a) * r, y, -Math.cos(a) * r); m.lookAt(0, y - 0.2, 0);
      c.pos = m.position.toArray(); c.rot = m.quaternion.toArray(); changed = true;
    });
  });
  return changed;
}
function rebuildCards(animate) {
  for (const m of cardMeshes.values()) { scene.remove(m); m.geometry.dispose(); m.material.map.dispose(); m.material.dispose(); }
  cardMeshes.clear();
  C.board().cards.forEach((c, i) => {
    const m = solid(canvasPlane(0.36, 0.22, QS.card));
    const ud = m.userData; ud.card = c; ud.pulse = 0; ud.flash = 0; ud.spawn = animate ? -i * 0.08 : 1;
    ud.halo = glowSprite(new THREE.Color(C.COLORS[c.category] || C.COLORS.other), 0.25); ud.halo.position.z = -0.015; ud.halo.scale.set(0.5, 0.34, 1); m.add(ud.halo);
    ud.badge = new THREE.Sprite(new THREE.SpriteMaterial({ map: badgeTex('#ff4d4f'), transparent: true, depthTest: false }));
    ud.badge.position.set(0.17, 0.1, 0.01); ud.badge.scale.setScalar(0.055); ud.badge.renderOrder = 6; m.add(ud.badge);
    if (c.pos && c.rot) { m.position.fromArray(c.pos); m.quaternion.fromArray(c.rot); }
    scene.add(m); cardMeshes.set(c.id, m);
  });
  if (layoutCards(false)) C.saveBoardSoon(1500);
  linksDirty = true;
  refreshCardDecor(); rebuildLinks();
}
function refreshCardDecor() {
  for (const m of cardMeshes.values()) {
    const ws = C.warningsFor(m.userData.card.id);
    m.userData.badge.visible = ws.length > 0;
    if (ws.length) m.userData.badge.material.map = badgeTex(C.SEV[ws[0].severity].color);
    drawCard(m);
  }
}
let linksDirty = true;
const linkObjs = [];
const coneGeo = new THREE.ConeGeometry(0.014, 0.04, 10);
function labelSprite(text, color) {
  const cv = document.createElement('canvas'), ctx = cv.getContext('2d');
  ctx.font = FONT(28, true); cv.width = Math.min(1024, Math.ceil(ctx.measureText(text).width) + 32); cv.height = 44;
  ctx.font = FONT(28, true); rrect(ctx, 0, 0, cv.width, cv.height, 12, '#05080ddd'); ctx.fillStyle = color; ctx.fillText(text, 16, 31);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: canvasTex(cv), transparent: true, depthTest: false }));
  s.scale.set(cv.width / 44 * 0.028, 0.028, 1); s.renderOrder = 5; return s;
}
function rebuildLinks() {
  for (const o of linkObjs) { scene.remove(o.line, o.cone, o.label, ...o.dots); o.line.geometry.dispose(); o.line.material.dispose(); o.cone.material.dispose(); o.label.material.map.dispose(); o.label.material.dispose(); o.dots.forEach(d => d.material.dispose()); }
  linkObjs.length = 0;
  for (const l of C.board().links) {
    if (!cardMeshes.has(l.from) || !cardMeshes.has(l.to)) continue;
    const color = new THREE.Color(C.LINK_COLORS[l.kind] || '#8b949e');
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(Array.from({ length: 13 }, V)), new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.7 }));
    const cone = new THREE.Mesh(coneGeo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.9 }));
    const label = labelSprite(l.label || l.kind, '#' + color.getHexString());
    const dots = [0, 0.5].map(() => { const s = glowSprite(color, 0.9); s.scale.setScalar(0.03); return s; });
    scene.add(line, cone, label, ...dots);
    linkObjs.push({ link: l, line, cone, label, dots, phase: Math.random(), a: V(), b: V() });
  }
  linksDirty = true;
}
const curvePt = (a, b, t, out) => { out.lerpVectors(a, b, t); out.y += Math.sin(Math.PI * t) * 0.08; return out; };
function updateLinks(dt, time) {
  const hl = trace ? new Set(trace.path.slice(0, -1).map((id, i) => [id, trace.path[i + 1]].sort().join('>'))) : null;
  for (const o of linkObjs) {
    const _a = o.a, _b = o.b;
    if (linksDirty) {
      cardMeshes.get(o.link.from).getWorldPosition(_a); cardMeshes.get(o.link.to).getWorldPosition(_b);
      const pos = o.line.geometry.attributes.position;
      for (let i = 0; i <= 12; i++) { curvePt(_a, _b, i / 12, _c); pos.setXYZ(i, _c.x, _c.y, _c.z); }
      pos.needsUpdate = true; o.line.geometry.computeBoundingSphere();
      curvePt(_a, _b, 0.74, o.cone.position); curvePt(_a, _b, 0.78, _d);
      o.cone.quaternion.setFromUnitVectors(_up, _d.sub(o.cone.position).normalize());
      curvePt(_a, _b, 0.5, o.label.position); o.label.position.y += 0.025;
    }
    const on = !hl || hl.has([o.link.from, o.link.to].sort().join('>'));
    o.line.material.opacity = on ? (hl ? 1 : 0.55 + 0.15 * Math.sin(time * 2 + o.phase * 6)) : 0.08;
    o.cone.material.opacity = on ? 0.9 : 0.1;
    o.label.visible = showLabels && on;
    o.dots.forEach((d, k) => { const t = (time * 0.35 + o.phase + k * 0.5) % 1; curvePt(_a, _b, t, d.position); d.visible = on; d.material.opacity = 0.9 * Math.sin(Math.PI * t); });
  }
  linksDirty = false;
}
// заголовок проекта + индикатор работы Claude
const titleMesh = canvasPlane(1.4, 0.2, Math.round(1400 * Math.max(1, QS.k)));
titleMesh.position.set(0, 2.62, -2.0); titleMesh.lookAt(0, 1.6, 0); scene.add(titleMesh);
const busyRing = new THREE.Mesh(new THREE.TorusGeometry(0.06, 0.006, 8, 48), new THREE.MeshBasicMaterial({ color: 0xe3b341, transparent: true, blending: THREE.AdditiveBlending }));
busyRing.position.set(-0.78, 2.62, -1.95); busyRing.lookAt(0, 1.6, 0); scene.add(busyRing);
const busyGlow = glowSprite(0xe3b341, 0.6); busyGlow.scale.setScalar(0.3); busyRing.add(busyGlow);
function drawTitle() {
  const cv = titleMesh.userData.canvas, ctx = cv.getContext('2d'), sc = cv.width / 1400, W = 1400, H = Math.round(cv.height / sc), b = C.board();
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height); ctx.setTransform(sc, 0, 0, sc, 0, 0);
  const g = ctx.createLinearGradient(0, 0, W, 0); g.addColorStop(0, '#58a6ff'); g.addColorStop(1, '#a371f7');
  ctx.fillStyle = g; ctx.font = FONT(56, true); ctx.fillText(state.project?.title || 'VR Stack Builder', 30, 66);
  ctx.fillStyle = '#9da7b3'; ctx.font = FONT(27);
  wrap(ctx, b.summary || 'Скажи идею — Claude спроектирует систему, связи, сетапы, карту запросов и найдёт риски.', W - 60).slice(0, 3).forEach((l, i) => ctx.fillText(l, 30, 112 + i * 33));
  titleMesh.userData.tex.needsUpdate = true;
}

// =====================================================================
// СИМУЛЯЦИЯ: пакеты, следы, круги
// =====================================================================
const packets = [], ripples = [];
const sphereGeo = new THREE.SphereGeometry(1, 12, 8), ringGeo = new THREE.RingGeometry(0.8, 1, 40);
let trace = null, simAcc = 0;
const MATS = new Map();
function packetMats(hex) {
  if (MATS.has(hex)) return MATS.get(hex);
  const color = new THREE.Color(hex), add = { map: GLOW, color, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false };
  const m = { core: new THREE.MeshBasicMaterial({ color }), glow: new THREE.SpriteMaterial({ ...add, opacity: 0.85 }),
    trail: [0.45, 0.3, 0.18].map(opacity => new THREE.SpriteMaterial({ ...add, opacity })) };
  MATS.set(hex, m); return m;
}
function spawnPacket(path, o = {}) {
  path = (path || []).filter(id => cardMeshes.has(id));
  if (path.length < 2 || (!o.trace && packets.length > 45)) return null;
  const mats = packetMats(o.color || '#3fb950'), color = mats.core.color, size = o.size || 0.014;
  const mesh = new THREE.Mesh(sphereGeo, mats.core);
  mesh.scale.setScalar(size);
  const glow = new THREE.Sprite(mats.glow); glow.scale.setScalar(8); mesh.add(glow);
  const trail = mats.trail.map((m, k) => { const s = new THREE.Sprite(m); s.scale.setScalar(size * (3 - k * 0.7)); scene.add(s); return s; });
  scene.add(mesh);
  const p = { mesh, trail, path, hop: 0, t: 0, dur: o.dur || 0.45, fail: o.fail ?? -1, dead: 0, trace: !!o.trace, lat: o.lat || 0, color };
  packets.push(p); return p;
}
const ringPool = Array.from({ length: 14 }, () => {
  const r = new THREE.Mesh(ringGeo, new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, depthWrite: false }));
  r.visible = false; scene.add(r); return r;
});
function ripple(id, color) {
  const m = cardMeshes.get(id); const r = ringPool.find(x => !x.visible); if (!m || !r) return;
  r.material.color.set(color); m.getWorldPosition(r.position); r.quaternion.copy(m.quaternion); r.scale.setScalar(0.05); r.visible = true;
  ripples.push({ r, t: 0 });
}
function killPacket(i) { const p = packets[i]; scene.remove(p.mesh, ...p.trail); packets.splice(i, 1); }
function updateSim(dt) {
  const m = C.metrics();
  if (C.sim.running && m) {
    simAcc += dt * Math.min(12, 1.5 + Math.log10(m.L + 1) * 2.8);
    while (simAcc >= 1) {
      simAcc--;
      const path = C.randomPath(); if (!path) break;
      const fails = Math.random() < m.err, slow = Math.min(4, m.lat / m.s.baseLatencyMs);
      spawnPacket(path, { color: fails ? '#ff4d4f' : m.u > 0.7 ? '#e3b341' : '#3fb950', dur: 0.34 * slow,
        fail: fails ? Math.max(1, Math.floor(path.length / 2)) : -1, lat: m.lat * (0.6 + Math.random() * 0.8) });
    }
  }
  for (let i = packets.length - 1; i >= 0; i--) {
    const p = packets[i];
    if (p.path.some(id => !cardMeshes.has(id))) { killPacket(i); if (p.trace) endTrace(); continue; }
    if (p.dead) { p.dead -= dt; p.mesh.scale.multiplyScalar(Math.max(0.2, 1 - dt * 5)); p.trail.forEach(s => (s.visible = false)); if (p.dead <= 0) killPacket(i); continue; }
    p.t += dt / p.dur;
    if (p.t >= 1) {
      p.t = 0; p.hop++;
      const cm = cardMeshes.get(p.path[p.hop]); cm.userData.pulse = 1;
      if (Math.random() < (p.trace ? 1 : 0.35)) ripple(p.path[p.hop], p.color);
      if (p.trace) traceStatus(p);
      if (p.hop === p.fail) { cm.userData.flash = 1; C.sim.failed++; p.dead = 0.5; continue; }
      if (p.hop >= p.path.length - 1) {
        if (!p.trace) { C.sim.served++; C.sim.lats.push(p.lat); if (C.sim.lats.length > 400) C.sim.lats.shift(); }
        else setTimeout(endTrace, 2200);
        p.dead = 0.3; continue;
      }
    }
    cardMeshes.get(p.path[p.hop]).getWorldPosition(_a); cardMeshes.get(p.path[p.hop + 1]).getWorldPosition(_b);
    curvePt(_a, _b, p.t, p.mesh.position);
    p.trail.forEach((s, k) => curvePt(_a, _b, Math.max(0, p.t - (k + 1) * 0.07), s.position));
  }
  for (let i = ripples.length - 1; i >= 0; i--) {
    const r = ripples[i]; r.t += dt / 0.7;
    r.r.scale.setScalar(0.05 + r.t * 0.22); r.r.material.opacity = 0.8 * (1 - r.t);
    if (r.t >= 1) { r.r.visible = false; ripples.splice(i, 1); }
  }
  const overload = C.sim.running && m && m.u > 1;
  for (const mesh of cardMeshes.values()) {
    const ud = mesh.userData;
    if (ud.spawn < 1) ud.spawn = Math.min(1, ud.spawn + dt * 2.2);
    const sp = ud.spawn <= 0 ? 0.001 : easeOutBack(ud.spawn);
    ud.pulse = Math.max(0, ud.pulse - dt * 3); ud.flash = Math.max(0, ud.flash - dt * 1.3);
    if (!ud.grabbed) mesh.scale.setScalar(sp * (1 + 0.07 * ud.pulse));
    const hot = overload && ['backend', 'database'].includes(ud.card.category) ? 0.5 + 0.2 * Math.sin(performance.now() / 150) : 0;
    const red = Math.max(ud.flash, hot);
    mesh.material.color.setRGB(1, 1 - 0.55 * red, 1 - 0.6 * red);
    ud.halo.material.opacity = 0.2 + (ud.hover ? 0.35 : 0) + ud.pulse * 0.6 + red * 0.5;
    if (red > 0.05) ud.halo.material.color.set(0xff4d4f); else ud.halo.material.color.set(C.COLORS[ud.card.category] || C.COLORS.other);
    if (ud.badge.visible) ud.badge.scale.setScalar(0.05 + 0.01 * Math.sin(performance.now() / 220));
  }
}
function startTrace(i) {
  const e = C.board().endpoints[i]; if (!e) return;
  if (trace) endTrace();
  const p = spawnPacket(e.flow, { color: '#ffffff', size: 0.024, dur: 1.15, trace: true });
  if (!p) return;
  trace = { i, path: p.path, e };
  traceStatus(p); dirty('endpoints');
}
function traceStatus(p) {
  const e = trace.e, done = p.hop >= p.path.length - 1;
  setStatus(`${e.method} ${e.path}${e.auth ? ' 🔒' : ''} — ${e.desc}\n` + (done ? `✅ ответ вернулся клиенту за ${p.path.length - 1} шагов`
    : `Шаг ${p.hop + 1}/${p.path.length - 1}: ${C.cardName(p.path[p.hop])} → ${C.cardName(p.path[p.hop + 1])} · ${C.linkLabel(p.path[p.hop], p.path[p.hop + 1])}`), '#58a6ff');
}
function endTrace() { trace = null; dirty('endpoints'); }

// =====================================================================
// ТОСТЫ (предупреждения перед глазами)
// =====================================================================
const toasts = [];
function showToast(w) {
  const sv = C.SEV[w.severity];
  const m = canvasPlane(0.62, 0.15, 1240), cv = m.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  rrect(ctx, 4, 4, W - 8, H - 8, 30, '#1a0d10f2', sv.color, 8);
  ctx.fillStyle = sv.color; ctx.font = FONT(34, true); ctx.fillText(`${sv.icon} ${sv.label} · ${w.type}`, 36, 62);
  ctx.fillStyle = '#fff'; ctx.font = FONT(38, true); ctx.fillText(wrap(ctx, w.title, W - 72)[0], 36, 116);
  ctx.fillStyle = '#c3ccd6'; ctx.font = FONT(28); ctx.fillText(wrap(ctx, w.fix ? '🛠 ' + w.fix : w.detail, W - 72)[0] || '', 36, 162);
  m.userData.tex.needsUpdate = true;
  m.userData.toast = w;
  const glow = glowSprite(new THREE.Color(sv.color), 0.6); glow.scale.set(1.0, 0.35, 1); glow.position.z = -0.01; m.add(glow);
  const head = V(); camera.getWorldPosition(head);
  const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(camera.getWorldQuaternion(new THREE.Quaternion())); fwd.y = 0; fwd.normalize();
  m.position.copy(head).addScaledVector(fwd, 0.85); m.position.y = head.y - 0.12 + toasts.length * 0.17;
  m.lookAt(head); m.scale.setScalar(0.01);
  scene.add(m); toasts.push({ m, t: 0, glow });
}
function updateToasts(dt) {
  for (let i = toasts.length - 1; i >= 0; i--) {
    const o = toasts[i]; o.t += dt;
    const s = o.t < 0.4 ? easeOutBack(o.t / 0.4) : o.t > 7 ? Math.max(0.001, 1 - (o.t - 7) / 0.4) : 1;
    o.m.scale.setScalar(s); o.glow.material.opacity = 0.35 + 0.3 * Math.sin(o.t * 6);
    if (o.t > 7.4 || o.kill) { scene.remove(o.m); o.m.geometry.dispose(); o.m.material.map.dispose(); toasts.splice(i, 1); }
  }
}

// =====================================================================
// СОДЕРЖИМОЕ ОКОН
// =====================================================================
const control = new Win('control', 'Управление', '🎛', { w: 0.52, maxH: 0.5, onClick: handle });
const chatW = new Win('chat', 'Чат с Claude', '💬', { w: 0.58, maxH: 0.78, follow: true, onClick: handle });
const consoleW = new Win('console', 'Claude — в реальном времени', '📡', { w: 0.62, maxH: 0.72, follow: true, onClick: handle });
const projectsW = new Win('projects', 'Проекты', '📁', { w: 0.48, maxH: 0.7, onClick: handle });
const warningsW = new Win('warnings', 'Риски и уязвимости', '🛡', { w: 0.56, maxH: 0.78, onClick: handle });
const endpointsW = new Win('endpoints', 'Карта запросов', '🗺', { w: 0.56, maxH: 0.78, onClick: handle });
const simW = new Win('sim', 'Симуляция нагрузки', '⚡', { w: 0.52, maxH: 0.75, onClick: handle });
const detailsW = new Win('details', 'Компонент', '🔍', { w: 0.48, maxH: 0.7, onClick: handle });
const historyW = new Win('history', 'История версий', '🕘', { w: 0.5, maxH: 0.75, onClick: handle });
let armedVersion = null;
function renderHistory() {
  const hst = state.history || { available: true, commits: [] };
  if (!hst.available) { historyW.set([{ t: 'text', text: 'Git не найден — установи Git и перезапусти сервер.', color: '#ff7b72', size: 23 }]); return; }
  const blocks = [{ t: 'btns', size: 24, items: [{ id: 'savever', label: '💾 Сохранить версию' }] }];
  if (!hst.commits.length) blocks.push({ t: 'text', text: 'Версии сохраняются автоматически после каждого шага Claude.', color: '#8b949e', size: 22 });
  hst.commits.slice(0, 40).forEach((c, i) => {
    const armed = armedVersion === c.hash;
    blocks.push({ t: 'item', click: i ? 'ver:' + c.hash : null, title: armed ? '⏪ Нажми ещё раз — откатить сюда' : c.subject, color: armed ? '#ff7b72' : null,
      border: armed ? '#da3633' : null, badge: i === 0 ? 'ТЕКУЩАЯ' : c.short, badgeColor: i === 0 ? '#2f81f7' : '#30363d', badgeText: i === 0 ? '#fff' : '#c9d1d9',
      sub: `${armed ? c.subject + '\n' : ''}${C.ago(c.ts)}${c.files ? ` · ${c.files} файл(ов) +${c.plus} −${c.minus}` : ''}`, subSize: 20, titleSize: 23, mb: 8 });
  });
  historyW.set(blocks);
  historyW.badge = hst.commits.length ? String(hst.commits.length) : '';
}

function renderControl() {
  const busy = state.busy, rec = C.recording();
  control.set([
    { t: 'btns', size: 28, items: [
      { id: 'rec', label: rec ? '⏹ Отправить' : '🎤 Говорить', danger: rec },
      { id: 'spec', label: '📄 ТЗ', disabled: !!busy || !C.board().cards.length },
      { id: 'impl', label: '🤖 Реализовать', disabled: !!busy || !state.project?.hasSpec },
      { id: 'stop', label: '⏹ Стоп Claude', disabled: !busy },
    ] },
    { t: 'btns', size: 23, items: [
      { id: 'labels', label: showLabels ? '🏷 Подписи: вкл' : '🏷 Подписи: выкл' },
      { id: 'relayout', label: '🔄 Расставить карточки' }, { id: 'resetwin', label: '🪟 Окна на место' },
      { id: 'quality', label: QUALITY === 'sharp' ? '🔍 Чёткость: максимум' : '⚡ Чёткость: быстро' },
    ] },
    { t: 'text', text: (busy ? `⏳ ${busy.title}…\n` : '') + statusText, color: statusColor, size: 24, bg: '#0a1019', border: busy ? '#6b5313' : '#1e2a3b' },
  ]);
  control.badge = rec ? 'ЗАПИСЬ' : busy ? 'Claude работает' : '';
  control.badgeColor = rec ? '#da3633' : '#9e6a03';
}
function setStatus(t, color = '#c9d1d9') { statusText = t; statusColor = color; $('status').textContent = t.replace(/\n/g, ' · '); renderControl(); }

function renderChat() {
  const msgs = state.project?.chat || [], blocks = [];
  if (!msgs.length) blocks.push({ t: 'text', text: 'Расскажи идею голосом (кнопка 🎤) — Claude спроектирует систему. Это продолжаемый чат: Claude помнит всю переписку по проекту, её можно продолжить и с ПК, и в терминале.', color: '#8b949e', size: 23 });
  for (const m of msgs.slice(-40)) {
    const text = m.text.replace(/```[\s\S]*?```/g, '[код]').slice(0, 1800);
    if (m.role === 'user') blocks.push({ t: 'text', text, bubble: true, align: 'right', bg: '#1f3a5f', size: 26, mb: 4 });
    else if (m.role === 'assistant') blocks.push({ t: 'text', text: text + (m.boardChanged ? '\n🧩 архитектура обновлена' : ''), bubble: true, bg: '#161f2c', border: '#243247', size: 26, mb: 4 });
    else blocks.push({ t: 'text', text, color: '#8b949e', size: 21, border: '#2d3745' });
    blocks.push({ t: 'text', text: C.fmtTime(m.ts), size: 17, color: '#56606d', align: m.role === 'user' ? 'right' : 'left', mb: 10, bubble: m.role === 'user' });
  }
  if (state.busy) blocks.push({ t: 'text', text: `⏳ ${state.busy.title}…`, color: '#e3b341', size: 23 });
  blocks.push({ t: 'gap', h: 6 }, { t: 'hdr', text: 'Быстрые просьбы' },
    { t: 'btns', size: 21, items: C.QUICK.map((q, i) => ({ id: 'quick:' + i, label: q, disabled: !!state.busy })) },
    { t: 'btns', size: 26, items: [{ id: 'rec', label: C.recording() ? '⏹ Отправить' : '🎤 Сказать', danger: C.recording() }] });
  chatW.set(blocks);
  chatW.badge = msgs.length ? String(msgs.length) : '';
}
function renderConsole() {
  const list = state.activity.slice(-45);
  consoleW.set(list.length ? list.map(e => {
    const [col, ic] = C.KIND[e.kind] || C.KIND.info;
    return { t: 'text', text: `${new Date(e.ts).toLocaleTimeString().slice(0, 8)} ${ic} ${e.text.slice(0, 500)}`, color: col, size: 22, mono: true, mb: 3 };
  }) : [{ t: 'text', text: 'Здесь видно каждое действие Claude: что думает, какие файлы читает и пишет, какие команды запускает.', color: '#6e7681', size: 22 }]);
  consoleW.badge = state.busy ? '● LIVE' : ''; consoleW.badgeColor = '#9e6a03';
}
function renderProjects() {
  projectsW.set([
    ...state.projects.map(p => ({ t: 'item', click: 'proj:' + p.id, active: p.id === state.current, title: (p.busy ? '⏳ ' : '') + p.title,
      sub: `${p.cards} компонентов${p.warnings ? ` · ⚠ ${p.warnings} рисков` : ''} · ${new Date(p.updatedAt).toLocaleString().slice(0, 17)}`, mb: 8 })),
    { t: 'btns', size: 25, items: [{ id: 'newproj', label: '＋ Новый проект' }] },
  ]);
  projectsW.badge = String(state.projects.length);
}
function renderWarnings() {
  const ws = C.board().warnings;
  const blocks = ws.length ? [] : [{ t: 'text', text: 'Рисков пока нет. Скажи: «Найди уязвимости и проблемы».', color: '#8b949e', size: 23 }];
  ws.forEach((w, i) => {
    const sv = C.SEV[w.severity];
    blocks.push({ t: 'item', click: 'warn:' + i, badge: sv.label, badgeColor: sv.color, badgeText: '#fff', stripe: sv.color, title: w.title,
      sub: `${w.detail}${w.fix ? `\n🛠 ${w.fix}` : ''}${w.cards.length ? `\n↳ ${w.cards.map(C.cardName).join(', ')}` : ''}`, mb: 4 });
    blocks.push({ t: 'btns', size: 20, items: [{ id: 'fix:' + i, label: '🛠 Попросить Claude исправить', disabled: !!state.busy }], mb: 14 });
  });
  warningsW.set(blocks);
  warningsW.badge = ws.length ? String(ws.length) : '';
  warningsW.badgeColor = ws[0] ? C.SEV[ws[0].severity].color : '#2f81f7';
}
const openGroups = new Set(JSON.parse(localStorage.getItem('vrsb-vr-groups') || '[]'));
let groupsTouched = localStorage.getItem('vrsb-vr-groups') !== null;
function renderEndpoints() {
  const groups = C.groupEndpoints(), blocks = [];
  if (!groups.size) blocks.push({ t: 'text', text: 'Эндпоинтов нет — они появятся, когда у проекта есть бэкенд.', color: '#8b949e', size: 23 });
  for (const [g, eps] of groups) {
    const open = groupsTouched ? openGroups.has(g) : true;
    blocks.push({ t: 'item', click: 'grp:' + g, title: `${open ? '▾' : '▸'} ${g}`, badge: String(eps.length), badgeColor: '#30363d', badgeText: '#c9d1d9', bg: '#0f1824', mb: 8 });
    if (!open) continue;
    for (const e of eps) blocks.push({ t: 'item', click: 'ep:' + e.i, active: trace?.i === e.i, badge: e.method, badgeColor: C.METHOD_COLORS[e.method] || '#8b949e',
      title: e.path + (e.auth ? ' 🔒' : ''), titleSize: 23, sub: `${e.desc}\n${e.flow.map(C.cardName).join(' → ')}`, subSize: 19, mb: 6 });
    blocks.push({ t: 'gap', h: 8 });
  }
  endpointsW.set(blocks);
  endpointsW.badge = C.board().endpoints.length ? String(C.board().endpoints.length) : '';
}
function renderSim() {
  const b = C.board(), m = C.metrics();
  if (!m) { simW.set([{ t: 'text', text: 'Нужна архитектура с тремя сетапами — расскажи идею.', color: '#8b949e', size: 23 }]); return; }
  const col = m.u > 1 ? '#ff7b72' : m.u > 0.7 ? '#e3b341' : '#3fb950', tot = C.sim.served + C.sim.failed;
  simW.set([
    { t: 'btns', size: 23, items: b.setups.map(s => ({ id: 'setup:' + s.id, label: s.title, active: s.id === b.activeSetup })) },
    { t: 'text', text: `${m.s.monthlyCost || '?'} / мес · ${m.s.users}\n${m.s.summary}`, size: 22, color: '#c3ccd6' },
    { t: 'kv', rows: [['Нагрузка', `${m.L.toLocaleString()} rps`], ['Выдержит', `${m.s.capacityRps.toLocaleString()} rps`], ['Загрузка', `${Math.round(m.u * 100)}%`, col],
      ['Задержка', `~${Math.round(m.lat)} мс${m.p95 ? ` · p95 ${Math.round(m.p95)}` : ''}`], ['Ошибки', `${(m.err * 100).toFixed(1)}%${tot ? ` · ${C.sim.failed}/${tot}` : ''}`, m.err ? '#ff7b72' : '#3fb950'],
      ['Статус', m.status, col]] },
    { t: 'btns', size: 26, items: [{ id: 'load:-', label: '− нагрузка' }, { id: 'sim', label: C.sim.running ? '⏸ Пауза' : '▶ Запуск', active: C.sim.running }, { id: 'load:+', label: '+ нагрузка' }] },
  ]);
  simW.badge = C.sim.running ? m.status.toUpperCase() : ''; simW.badgeColor = m.u > 1 ? '#da3633' : m.u > 0.7 ? '#9e6a03' : '#238636';
}
function renderDetails() {
  const c = selectedId && C.cardById(selectedId);
  if (!c) { detailsW.set([{ t: 'text', text: 'Наведи луч на карточку и нажми курок — тут появятся подробности, связи и риски компонента.', color: '#8b949e', size: 23 }]); detailsW.badge = ''; return; }
  const b = C.board(), { name } = C.choiceFor(c), ws = C.warningsFor(c.id);
  const out = b.links.filter(l => l.from === c.id), inn = b.links.filter(l => l.to === c.id);
  detailsW.set([
    { t: 'text', text: c.category.toUpperCase(), color: C.COLORS[c.category], bold: true, size: 20, mb: 2 },
    { t: 'text', text: name, bold: true, size: 34, mb: 4 }, { t: 'text', text: c.why, size: 23, color: '#c3ccd6' },
    { t: 'hdr', text: 'По сетапам' }, { t: 'kv', rows: b.setups.map(s => [s.title, s.choices[c.id] || c.name, s.id === b.activeSetup ? '#79b8ff' : null]) },
    { t: 'hdr', text: 'Связи' }, { t: 'text', text: [...out.map(l => `→ ${C.cardName(l.to)} · ${l.label}`), ...inn.map(l => `← ${C.cardName(l.from)} · ${l.label}`)].join('\n') || '—', size: 22 },
    ...(ws.length ? [{ t: 'hdr', text: 'Риски' }, ...ws.map(w => ({ t: 'text', text: `${C.SEV[w.severity].icon} ${w.title}`, color: C.SEV[w.severity].color, size: 22 }))] : []),
    ...(c.alternatives.length ? [{ t: 'hdr', text: 'Альтернативы' }, { t: 'btns', size: 21, items: c.alternatives.map((a, i) => ({ id: 'alt:' + i, label: '⇄ ' + a })) }] : []),
    { t: 'btns', size: 23, items: [{ id: 'askcard', label: C.recording() ? '⏹ Отправить' : '🎤 Спросить про это', danger: C.recording() }, { id: 'delcard', label: '✕ Удалить' }] },
  ]);
  detailsW.badge = ws.length ? `⚠ ${ws.length}` : ''; detailsW.badgeColor = ws[0] ? C.SEV[ws[0].severity].color : '#2f81f7';
}
function renderAllWindows() { renderControl(); renderChat(); renderConsole(); renderProjects(); renderWarnings(); renderEndpoints(); renderSim(); renderDetails(); renderHistory(); }

// =====================================================================
// ДЕЙСТВИЯ
// =====================================================================
async function toggleRec(cardId) {
  try {
    if (!C.recording()) { await C.startRec(); setStatus('Слушаю… нажми «⏹ Отправить», когда закончишь.', '#ff7b72'); C.beep(880, 0.08); return; }
    const { b64, seconds } = C.stopRec(); C.beep(520, 0.08);
    if (seconds < 0.7) return setStatus('Слишком коротко — попробуй ещё раз');
    setStatus('Распознаю речь и отправляю Claude…', '#e3b341');
    const r = await C.sendChat({ audio: b64, cardId: cardId || selectedId || undefined });
    setStatus(`Ты сказал: «${r.text}». Claude работает — смотри консоль и чат.`, '#79b8ff');
  } catch (e) { setStatus('Ошибка: ' + e.message, '#ff7b72'); }
  finally { renderControl(); renderChat(); renderDetails(); }
}
async function handle(id) {
  const b = C.board();
  try {
    if (id === 'rec') return toggleRec();
    if (id === 'askcard') return toggleRec(selectedId);
    if (id === 'spec') { await C.makeSpec(); return setStatus('Claude пишет ТЗ — смотри консоль.', '#e3b341'); }
    if (id === 'impl') { await C.implement(); return setStatus('Claude пишет код — каждый шаг в консоли.', '#e3b341'); }
    if (id === 'stop') return C.stopClaude();
    if (id === 'labels') { showLabels = !showLabels; return renderControl(); }
    if (id === 'relayout') { layoutCards(true); linksDirty = true; C.saveBoardSoon(); return setStatus('Карточки расставлены по слоям: клиент → API → логика → данные'); }
    if (id === 'quality') { localStorage.setItem('vrsb-quality', QUALITY === 'sharp' ? 'fast' : 'sharp'); setStatus('Меняю качество — страница перезагрузится, зайди в VR снова.', '#e3b341'); setTimeout(() => location.reload(), 900); return; }
    if (id === 'savever') { const r = await C.commitVersion('Сохранено из VR'); return setStatus(r.nothing ? 'Изменений нет — сохранять нечего' : `💾 Версия ${r.hash} сохранена`, r.nothing ? '#8b949e' : '#3fb950'); }
    if (id.startsWith('ver:')) {
      const hsh = id.slice(4);
      if (armedVersion !== hsh) { armedVersion = hsh; renderHistory(); setTimeout(() => { if (armedVersion === hsh) { armedVersion = null; renderHistory(); } }, 5000); return; }
      armedVersion = null; renderHistory();
      setStatus('Откатываю проект…', '#e3b341');
      await C.restoreVersion(hsh);
      return setStatus(`⏪ Проект откатан к ${hsh.slice(0, 7)}. Текущее состояние сохранено отдельной версией.`, '#3fb950');
    }
    if (id === 'resetwin') { localStorage.removeItem(LAYOUT_KEY); savedLayout = {}; windows.forEach(w => w.place(null)); return saveLayout(); }
    if (id === 'newproj') { selectedId = null; C.sim.running = false; await C.newProject(); return setStatus('Новый проект создан. Нажми «🎤 Говорить» и расскажи идею.', '#79b8ff'); }
    if (id.startsWith('proj:')) { selectedId = null; C.sim.running = false; endTrace(); return C.selectProject(id.slice(5)); }
    if (id.startsWith('quick:')) { await C.sendChat({ text: C.QUICK[+id.slice(6)], cardId: selectedId || undefined }); return setStatus('Отправлено Claude.', '#79b8ff'); }
    if (id.startsWith('warn:')) { const w = b.warnings[+id.slice(5)]; w.cards.forEach(cid => { const m = cardMeshes.get(cid); if (m) { m.userData.flash = 1; ripple(cid, new THREE.Color(C.SEV[w.severity].color)); } }); if (w.cards[0]) selectCard(w.cards[0]); return; }
    if (id.startsWith('fix:')) { const w = b.warnings[+id.slice(4)]; await C.sendChat({ text: `Исправь в архитектуре риск «${w.title}»: ${w.fix || w.detail}` }); return setStatus('Попросил Claude исправить риск.', '#79b8ff'); }
    if (id.startsWith('grp:')) { const g = id.slice(4); if (!groupsTouched) { groupsTouched = true; C.groupEndpoints().forEach((_, k) => openGroups.add(k)); } openGroups.has(g) ? openGroups.delete(g) : openGroups.add(g); localStorage.setItem('vrsb-vr-groups', JSON.stringify([...openGroups])); return renderEndpoints(); }
    if (id.startsWith('ep:')) return startTrace(+id.slice(3));
    if (id.startsWith('setup:')) { b.activeSetup = id.slice(6); C.resetSim(); C.saveBoardSoon(); refreshCardDecor(); renderSim(); renderDetails(); const s = C.activeSetup(); return setStatus(`Сетап «${s.title}»: ${s.summary}`); }
    if (id === 'load:-' || id === 'load:+') { C.sim.loadIdx = Math.max(0, Math.min(C.LOADS.length - 1, C.sim.loadIdx + (id === 'load:+' ? 1 : -1))); C.sim.lats = []; return renderSim(); }
    if (id === 'sim') { C.sim.running = !C.sim.running; if (C.sim.running) C.resetSim(); return renderSim(); }
    if (id.startsWith('alt:')) {
      const c = C.cardById(selectedId), alt = c.alternatives[+id.slice(4)], old = c.name;
      c.name = alt; c.alternatives = c.alternatives.filter(a => a !== alt).concat(old);
      for (const s of b.setups) if (s.choices[c.id] === old) s.choices[c.id] = alt;
      C.saveBoardSoon(); refreshCardDecor(); renderDetails(); return setStatus(`${old} → ${alt}`);
    }
    if (id === 'delcard') {
      const c = C.cardById(selectedId); if (!c) return;
      b.cards = b.cards.filter(x => x.id !== c.id); b.links = b.links.filter(l => l.from !== c.id && l.to !== c.id);
      b.endpoints = b.endpoints.map(e => ({ ...e, flow: e.flow.filter(f => f !== c.id) })).filter(e => e.flow.length >= 2);
      selectedId = null; C.saveBoardSoon(); rebuildCards(false); renderAllWindows(); return setStatus(`Удалено: ${c.name}`);
    }
  } catch (e) { setStatus('Ошибка: ' + e.message, '#ff7b72'); }
}
function selectCard(id) {
  const prev = selectedId; selectedId = id;
  for (const k of [prev, id]) { const m = k && cardMeshes.get(k); if (m) drawCard(m); }
  renderDetails(); detailsW.pulse(0x58a6ff);
  if (detailsW.collapsed) { detailsW.collapsed = false; detailsW.dirty = true; }
}

// =====================================================================
// КОНТРОЛЛЕРЫ: курок — нажать/тащить окно за шапку, grip — взять, стик — прокрутка/дальность
// =====================================================================
const raycaster = new THREE.Raycaster();
const rotM = new THREE.Matrix4();
const cursor = glowSprite(0x9ecbff, 0.9); cursor.scale.setScalar(0.025); cursor.visible = false; scene.add(cursor);
function targets() {
  const t = [...cardMeshes.values()];
  for (const w of windows.values()) { t.push(w.head); if (!w.collapsed) t.push(w.body); }
  for (const o of toasts) t.push(o.m);
  return t;
}
function rayHit(ctrl, list) {
  rotM.identity().extractRotation(ctrl.matrixWorld);
  raycaster.ray.origin.setFromMatrixPosition(ctrl.matrixWorld);
  raycaster.ray.direction.set(0, 0, -1).applyMatrix4(rotM);
  return raycaster.intersectObjects(list || targets(), false)[0];
}
function grab(ctrl, obj) { ctrl.attach(obj); ctrl.userData.grabbed = obj; obj.userData.grabbed = true; }
function release(ctrl) {
  const obj = ctrl.userData.grabbed; if (!obj) return;
  scene.attach(obj); ctrl.userData.grabbed = null; obj.userData.grabbed = false;
  if (obj.userData.card) { linksDirty = true; obj.userData.card.pos = obj.position.toArray(); obj.userData.card.rot = obj.quaternion.toArray(); C.saveBoardSoon(); }
  else { obj.lookAt(headPos()); saveLayout(); }
}
function press(ctrl, hit, viaGrip) {
  if (!hit) return;
  const o = hit.object, ud = o.userData;
  if (ud.toast) { ud.toast.cards.forEach(cid => { const m = cardMeshes.get(cid); if (m) m.userData.flash = 1; }); if (ud.toast.cards[0]) selectCard(ud.toast.cards[0]); const t = toasts.find(x => x.m === o); if (t) t.kill = true; return; }
  if (ud.card) { if (viaGrip) { o.scale.setScalar(1); grab(ctrl, o); } else selectCard(ud.card.id === selectedId ? null : ud.card.id); return; }
  if (ud.win) {
    const w = ud.win;
    if (ud.part === 'head' && hit.uv.x > 0.86 && !viaGrip) { w.collapsed = !w.collapsed; w.dirty = true; saveLayout(); return; }
    if (ud.part === 'head' || viaGrip) { grab(ctrl, w.group); w.pulse(0x58a6ff); return; }
    const r = w.regionAt(hit.uv);
    if (r) { w.pulse(0x58a6ff); w.onClick(r); C.beep(1200, 0.03, 0.03); }
  }
}
const factory = new XRControllerModelFactory();
const controllers = [0, 1].map(i => {
  const ctrl = renderer.xr.getController(i);
  const g = new THREE.BufferGeometry().setFromPoints([V(), new THREE.Vector3(0, 0, -1)]);
  g.setAttribute('color', new THREE.Float32BufferAttribute([0.35, 0.65, 1, 0.1, 0.2, 0.5], 3));
  const line = new THREE.Line(g, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.9, blending: THREE.AdditiveBlending }));
  line.scale.z = 3; ctrl.add(line); ctrl.userData.line = line;
  ctrl.addEventListener('connected', e => { ctrl.userData.source = e.data; });
  ctrl.addEventListener('disconnected', () => { ctrl.userData.source = null; });
  ctrl.addEventListener('selectstart', () => press(ctrl, rayHit(ctrl), false));
  ctrl.addEventListener('squeezestart', () => press(ctrl, rayHit(ctrl), true));
  ctrl.addEventListener('squeezeend', () => release(ctrl));
  scene.add(ctrl);
  const grip = renderer.xr.getControllerGrip(i); grip.add(factory.createControllerModel(grip)); scene.add(grip);
  return ctrl;
});
// окна, взятые за шапку курком, отпускаются при отпускании курка
controllers.forEach(ctrl => ctrl.addEventListener('selectend', () => { const g = ctrl.userData.grabbed; if (g && !g.userData.card) release(ctrl); }));

let hoverCard = null;
function updateControllers(dt) {
  let cursorSet = false;
  const hov = new Map(); let newHoverCard = null;
  const list = targets();
  for (const ctrl of controllers) {
    const gp = ctrl.userData.source?.gamepad, y = gp ? (gp.axes[3] || 0) : 0, held = ctrl.userData.grabbed;
    if (held?.userData.card) linksDirty = true;
    if (held && Math.abs(y) > 0.15) held.position.z = Math.min(-0.15, Math.max(-6, held.position.z + y * dt * 1.5));
    const hit = held ? null : rayHit(ctrl, list);
    ctrl.userData.line.scale.z = hit ? hit.distance : 3;
    if (!hit) continue;
    if (!cursorSet) { cursor.position.copy(hit.point); cursor.visible = true; cursorSet = true; }
    const ud = hit.object.userData;
    if (ud.card) newHoverCard = hit.object;
    if (ud.win) {
      if (ud.part === 'body') { hov.set(ud.win, ud.win.regionAt(hit.uv)); if (Math.abs(y) > 0.15) ud.win.scrollBy(y * dt * 1100); }
      else hov.set(ud.win, '__head');
    }
  }
  if (!cursorSet) cursor.visible = false;
  for (const w of windows.values()) {
    const h = hov.get(w) ?? null, region = h === '__head' ? null : h;
    if (w.hover !== region) { w.hover = region; w.placeHL(); }
  }
  if (newHoverCard !== hoverCard) {
    if (hoverCard) hoverCard.userData.hover = false;
    hoverCard = newHoverCard;
    if (hoverCard) hoverCard.userData.hover = true;
  }
}
// мышь — для проверки без шлема
renderer.domElement.addEventListener('click', e => {
  raycaster.setFromCamera(new THREE.Vector2(e.clientX / innerWidth * 2 - 1, -(e.clientY / innerHeight) * 2 + 1), camera);
  const hit = raycaster.intersectObjects(targets(), false)[0];
  press({ attach() {}, userData: {} }, hit, false);
});
renderer.domElement.addEventListener('wheel', e => {
  raycaster.setFromCamera(new THREE.Vector2(e.clientX / innerWidth * 2 - 1, -(e.clientY / innerHeight) * 2 + 1), camera);
  const hit = raycaster.intersectObjects(targets(), false)[0];
  if (hit?.object.userData.part === 'body') hit.object.userData.win.scrollBy(e.deltaY);
  else { camera.rotation.y -= e.deltaY * 0.0015; }
});

// =====================================================================
// СОБЫТИЯ ЯДРА
// =====================================================================
let lastProjectId = null, lastSig = '', lastTitleSig = '';
const boardSig = b => JSON.stringify([b.cards.map(c => [c.id, c.name, c.why, c.category, c.layer, c.alternatives]), b.links, b.warnings.map(w => [w.id, w.severity, w.cards]), b.activeSetup, b.setups.map(s => s.choices)]);
on('project', (p, switched) => {
  const newProj = p.id !== lastProjectId; lastProjectId = p.id;
  if (selectedId && !C.cardById(selectedId)) selectedId = null;
  const sig = boardSig(p.board);
  if (newProj || switched || sig !== lastSig) { lastSig = sig; rebuildCards(newProj || switched); }
  const tsig = p.title + '|' + p.board.summary;
  if (tsig !== lastTitleSig) { lastTitleSig = tsig; drawTitle(); }
  renderAllWindows();
  if (newProj) { chatW.scroll = Infinity; consoleW.scroll = Infinity; setStatus(`Проект «${p.title}»`, '#79b8ff'); }
});
on('projects', () => { renderProjects(); drawTitle(); });
on('chat', m => { chatW.scroll = Infinity; renderChat(); chatW.pulse(m.role === 'user' ? 0x2f81f7 : 0x3fb950); if (m.role === 'assistant') C.beep(740, 0.1, 0.05); });
on('activity', () => { renderConsole(); consoleW.pulse(0xe3b341); });
on('activityReset', () => { consoleW.scroll = Infinity; renderConsole(); });
on('busy', () => { renderControl(); renderChat(); renderConsole(); renderWarnings(); });
on('rec', () => { renderControl(); renderChat(); renderDetails(); });
on('newWarnings', ws => {
  C.beep(660, 0.15); setTimeout(() => C.beep(990, 0.2), 170);
  ws.slice(0, 3).forEach((w, i) => setTimeout(() => showToast(w), i * 400));
  warningsW.pulse(0xff4d4f);
});
on('history', () => { renderHistory(); historyW.pulse(); });
on('error', e => setStatus('Ошибка: ' + e.message, '#ff7b72'));
on('connection', ok => { if (!ok) setStatus('Связь с сервером потеряна — переподключаюсь…', '#ff7b72'); });
on('needPin', () => { $('pinBox').classList.add('on'); $('status').textContent = 'Введи PIN — он показан в окне сервера и в ПК-режиме.'; });
$('pinGo').onclick = async () => { try { await C.submitPin($('pinIn').value.trim()); $('pinBox').classList.remove('on'); boot(); } catch (e) { $('status').textContent = e.message; } };
$('micBtn').onclick = async () => { try { await C.initMic(); $('micBtn').textContent = '✅ Микрофон готов'; $('status').textContent = 'Жми «ENTER VR» внизу.'; } catch (e) { $('status').textContent = 'Микрофон: ' + e.message; } };
setInterval(() => { if (C.sim.running) renderSim(); }, 700);

(async () => {
  let msg = '';
  if (!window.isSecureContext) msg = `VR и микрофон выключены: chrome://flags → «Insecure origins treated as secure» → ${location.origin} → Enabled → Relaunch.`;
  else if (!navigator.xr) msg = 'Нет WebXR — открой в браузере шлема Quest (на ПК удобнее ПК-режим).';
  else if (!(await navigator.xr.isSessionSupported('immersive-vr').catch(() => false))) msg = 'VR недоступен на этом устройстве — на ПК открой ПК-режим (/pc).';
  if (msg) { $('status').textContent = msg; $('status').style.color = '#ff7b72'; }
})();
async function boot() { try { await C.start(); } catch (e) { if (e.message !== 'Нужен PIN') setStatus('Сервер недоступен: ' + e.message, '#ff7b72'); } }
renderAllWindows(); drawTitle(); boot();

// =====================================================================
// ЦИКЛ
// =====================================================================
const clock = new THREE.Clock();
renderer.setAnimationLoop(() => {
  const dt = Math.min(0.1, clock.getDelta()), time = clock.elapsedTime;
  if (renderer.xr.isPresenting) updateControllers(dt);
  stars.rotation.y += dt * 0.004; dust.rotation.y -= dt * 0.02;
  floorGlow.material.opacity = 0.75 + 0.25 * Math.sin(time * 0.8);
  busyRing.visible = !!state.busy; if (state.busy) { busyRing.rotation.z -= dt * 4; busyGlow.material.opacity = 0.4 + 0.3 * Math.sin(time * 5); }
  updateLinks(dt, time); updateSim(dt); updateToasts(dt);
  renderBudget = 1; const now = performance.now();
  for (const w of windows.values()) w.update(dt, now);
  renderer.render(scene, camera);
});
