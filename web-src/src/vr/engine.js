import * as THREE from 'three';
import { FONT as AFONT } from './theme.js';
import { VRButton } from 'three/addons/webxr/VRButton.js';
import { XRControllerModelFactory } from 'three/addons/webxr/XRControllerModelFactory.js';
import * as C from '../core.js';
import { ICONS } from '../icons.js';
import { createSky, createFloor, createFlowMaterial, FlowCurve, frameTexture, createBeam, createOrbit } from './effects.js';
import { createWorlds } from './worlds3d.js';
const { state } = C;

export function startEngine(container, ui) {
const offs = [], timers = [];
const on = (e, f) => { offs.push(C.on(e, f)); };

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
container.appendChild(renderer.domElement);
const vrButton = VRButton.createButton(renderer); container.appendChild(vrButton);

const scene = new THREE.Scene();
scene.fog = new THREE.FogExp2(0x03050a, 0.03);
const RICH = QUALITY === 'sharp';
const sky = createSky(RICH); scene.add(sky);
const camera = new THREE.PerspectiveCamera(80, innerWidth / innerHeight, 0.05, 200);
scene.add(camera); // дети камеры (вспышка перехода между мирами) следуют за головой
// миры: у каждого своя группа объектов; globalG — то, что видно во всех мирах кроме меню (заголовок проекта)
const worldGroups = Object.fromEntries(['hub', 'arch', 'logic', 'devops', 'code'].map(k => { const g = new THREE.Group(); g.name = k; scene.add(g); return [k, g]; }));
const archG = worldGroups.arch, globalG = new THREE.Group(); scene.add(globalG);
const WORLD_IDS = Object.keys(worldGroups);
if (!WORLD_IDS.includes(state.world)) state.world = 'hub';
camera.position.set(0, 1.6, 0.3);
camera.lookAt(0, 1.5, -1);
const onResize = () => { camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix(); renderer.setSize(innerWidth, innerHeight); };
addEventListener('resize', onResize);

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
const floor = createFloor(); scene.add(floor);
const orbit = createOrbit(GLOW); orbit.visible = false; scene.add(orbit); // без «космической пыли» — спокойнее
const floorGlow = new THREE.Mesh(new THREE.CircleGeometry(3.2, 48), new THREE.MeshBasicMaterial({ map: radialTex('rgba(47,129,247,0.55)'), transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }));
floorGlow.rotation.x = -Math.PI / 2; floorGlow.position.y = 0.002; scene.add(floorGlow);
// парящие пылинки
const dust = (() => {
  const n = 220, pos = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) pos.set([(Math.random() - 0.5) * 8, Math.random() * 3, (Math.random() - 0.5) * 8], i * 3);
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const p = new THREE.Points(g, new THREE.PointsMaterial({ size: 0.02, map: GLOW, color: 0x7aa7ff, transparent: true, opacity: 0.18, depthWrite: false, blending: THREE.AdditiveBlending }));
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
// Перенос строк — самое дорогое в окнах (measureText). Кэшируем результат и режем длинные «слова» бинарным поиском.
const WRAP = new Map();
function wrap(ctx, text, maxW) {
  const key = ctx.font + '|' + maxW + '|' + text;
  const hit = WRAP.get(key); if (hit) return hit;
  const out = wrapRaw(ctx, String(text ?? ''), maxW);
  if (WRAP.size > 1500) { let n = 300; for (const k of WRAP.keys()) { WRAP.delete(k); if (!--n) break; } }
  WRAP.set(key, out); return out;
}
function fitChars(ctx, s, maxW) {
  let lo = 1, hi = s.length;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (ctx.measureText(s.slice(0, mid)).width <= maxW) lo = mid; else hi = mid - 1; }
  return lo;
}
function wrapRaw(ctx, text, maxW) {
  const out = [];
  for (const para of text.split('\n')) {
    let cur = '', curW = 0;
    for (const word of para.split(/(\s+)/)) {
      if (!word) continue;
      const ww = ctx.measureText(word).width;
      if (curW + ww > maxW && cur.trim()) { out.push(cur.trimEnd()); cur = word.trimStart(); curW = ctx.measureText(cur).width; }
      else { cur += word; curW += ww; }
      while (curW > maxW && cur.length > 1) { // очень длинное слово (путь, JSON, base64)
        const k = fitChars(ctx, cur, maxW);
        out.push(cur.slice(0, k)); cur = cur.slice(k); curW = ctx.measureText(cur).width;
      }
    }
    out.push(cur.trimEnd());
    if (out.length > 400) break;
  }
  return out;
}
function rrect(ctx, x, y, w, h, r, fill, stroke, lw = 2) {
  ctx.beginPath(); ctx.roundRect(x, y, w, h, r);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.lineWidth = lw; ctx.strokeStyle = stroke; ctx.stroke(); }
}
const FONT = AFONT;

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
  dock: [0, 0.7, 1.0], details: [0.62, 0.85, 1.45], chat: [-0.62, 0.85, 1.45], code: [0.62, 0.85, 1.45], console: [-1.3, 0.95, 1.42],
  history: [-2.5, 1.0, 1.45], prompt: [0.55, 0.78, 1.35], import: [0, 0.8, 1.2],
  logic: [0.62, 0.85, 1.45], devopsw: [0.62, 0.85, 1.45], menu_hub: [1.15, 0.9, 1.35], menu_arch: [1.15, 0.9, 1.35], menu_logic: [1.15, 0.9, 1.35], menu_code: [1.15, 0.9, 1.35], menu_devops: [0, 1.5, 2.0], warnings: [0.68 + 0.55, 0.9, 1.45], endpoints: [1.85, 0.95, 1.45], sim: [2.45, 1.0, 1.45],
};
function headPos() { const p = V(); camera.getWorldPosition(p); if (!renderer.xr.isPresenting) p.set(0, 1.6, 0); return p; }

// Плавная прокрутка: текст рисуется один раз в высокую «полосу» (slab), а прокрутка — это сдвиг UV-координат
// текстуры на видеокарте, без перерисовки холста. Полоса перерисовывается, только когда прокрутка выходит за её край.
const SLAB_EXTRA = 760;
const BORDER_MAT = new THREE.LineBasicMaterial({ color: 0x48484a, transparent: true, opacity: 0.35 });
const SB_MAT = new THREE.MeshBasicMaterial({ color: 0x8e8e93, transparent: true, opacity: 0.6, depthWrite: false });
const FADE_TEX = (() => {
  const cv = document.createElement('canvas'); cv.width = 4; cv.height = 64; const c = cv.getContext('2d'), g = c.createLinearGradient(0, 0, 0, 64);
  g.addColorStop(0, 'rgba(7,10,16,0)'); g.addColorStop(1, 'rgba(7,10,16,0.95)'); c.fillStyle = g; c.fillRect(0, 0, 4, 64);
  return new THREE.CanvasTexture(cv);
})();
// The icons of the PC UI, drawn on a canvas: the same outline paths (icons.js) through Path2D, so VR and PC show one icon set instead of emoji.
const iconPaths = {};
// Buttons get an icon by what they say, so the labels stay plain words (no emoji, no symbol typed into the text).
const ICON_FOR = [[/^Send$/, 'up'], [/^(Talk|Ask about this)/, 'mic'], [/^Stop/, 'stop'], [/^(Close|Clear selection|Remove|Delete)/, 'cross'], [/^Up$/, 'up'], [/^Import/, 'import'], [/^Optimize/, 'bolt'],
  [/^Arrange/, 'grid'], [/^Home$/, 'home'], [/^Risks/, 'alert'], [/^(New project|Add)/, 'plus'], [/^(Refresh|Rescan|Restore)/, 'restore'], [/^Details$/, 'search']];
const iconFor = label => (ICON_FOR.find(([r]) => r.test(label)) || [])[1];
function drawIco(ctx, name, x, y, size, color, lw = 1.7) {
  const d = ICONS[name]; if (!d) return false;
  const p = iconPaths[name] || (iconPaths[name] = new Path2D(d));
  ctx.save(); ctx.translate(x, y); ctx.scale(size / 24, size / 24);
  ctx.strokeStyle = color; ctx.lineWidth = lw; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.stroke(p); ctx.restore();
  return true;
}

class Win {
  constructor(id, title, icon, { w = 0.55, maxH = 0.7, follow = false, onClick = () => {}, world = null, when = null, everywhere = false } = {}) {
    Object.assign(this, { id, title, icon, w, maxH, follow, onClick, world, when, everywhere, ap: 0, blocks: [], regions: [], scroll: 0, scrollT: 0, contentH: 0,
      visH: 0.1, visPx: 100, slabTop: 0, slabH: 0, collapsed: false, hover: null, dirty: true, badge: '', badgeColor: '#2f81f7', lastRender: 0, headSig: '', hidden: false });
    this.W = Math.round(w * PPM);
    this.group = new THREE.Group();
    this.head = canvasPlane(w, HEAD_H, Math.round(this.W * K));
    this.head.userData.win = this; this.head.userData.part = 'head'; solid(this.head);
    this.bodyCv = document.createElement('canvas'); this.bodyCv.width = Math.round(this.W * K); this.bodyCv.height = 70;
    this.bodyTex = canvasTex(this.bodyCv);
    this.body = new THREE.Mesh(new THREE.PlaneGeometry(w, 0.1), new THREE.MeshBasicMaterial({ map: this.bodyTex, side: THREE.DoubleSide }));
    this.body.userData.win = this; this.body.userData.part = 'body';
    this.border = new THREE.LineSegments(new THREE.EdgesGeometry(this.body.geometry), BORDER_MAT); this.body.add(this.border);
    this.sb = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), SB_MAT); this.sb.position.z = 0.002; this.sb.visible = false; this.body.add(this.sb);
    this.fade = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ map: FADE_TEX, transparent: true, depthWrite: false }));
    this.fade.position.z = 0.001; this.fade.visible = false; this.body.add(this.fade);
    // подсветка под лучом — отдельная полупрозрачная плашка, без перерисовки текстуры
    this.hl = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ color: 0x58a6ff, transparent: true, opacity: 0.16, depthWrite: false }));
    this.hl.position.z = 0.0015; this.hl.visible = false; this.body.add(this.hl);
    this.group.add(this.head, this.body);
    (world ? worldGroups[world] : scene).add(this.group); windows.set(id, this);
    this.place(savedLayout[id]);
  }
  get shown() { return !this.hidden && (!this.when || this.when()) && (this.everywhere || (this.world ? state.world === this.world : state.world !== 'hub')); }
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
  set(blocks) { this.blocks = blocks; this.dirty = true; this.laid = null; }
  drawHead() {
    const sig = [this.title, this.icon, this.badge, this.badgeColor, this.collapsed].join('|');
    if (sig === this.headSig) return;
    this.headSig = sig;
    const cv = this.head.userData.canvas, ctx = cv.getContext('2d'), W = this.W, H = Math.round(HEAD_H * PPM);
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height); ctx.setTransform(K, 0, 0, K, 0, 0);
    rrect(ctx, 2, 2, W - 4, H - 4, 26, 'rgba(44,44,46,0.92)');
    ctx.fillStyle = 'rgba(235,235,245,0.3)'; rrect(ctx, W / 2 - 36, 10, 72, 7, 3.5, 'rgba(235,235,245,0.3)');
    const hasIco = drawIco(ctx, this.icon, 28, H / 2 - 17, 34, '#f5f5f7');
    ctx.fillStyle = '#f5f5f7'; ctx.font = FONT(32, true); ctx.fillText(this.title, hasIco ? 74 : 30, H / 2 + 14);
    if (this.badge) {
      ctx.font = FONT(26, true); const bw = ctx.measureText(this.badge).width + 28, bx = W - 92 - bw;
      rrect(ctx, bx, H / 2 - 20, bw, 40, 20, this.badgeColor); ctx.fillStyle = '#fff'; ctx.fillText(this.badge, bx + 14, H / 2 + 9);
    }
    ctx.fillStyle = 'rgba(235,235,245,0.6)'; ctx.font = FONT(32, true); ctx.fillText(this.collapsed ? '›' : '⌄', W - 52, H / 2 + 10);
    this.head.userData.tex.needsUpdate = true;
  }
  layout(ctx) {
    const W = this.W, ops = [], regions = [], bounds = [];
    const push = (fn, y0, y1) => { ops.push(fn); bounds.push([y0, y1]); };
    let y = PAD;
    const inner = W - PAD * 2;
    for (const b of this.blocks) {
      if (b.t === 'gap') { y += b.h ?? 10; continue; }
      if (b.t === 'hdr') {
        const yy = y;
        push(c => { c.font = FONT(21, true); c.fillStyle = '#7d8b9f'; c.fillText(b.text.toUpperCase(), PAD, yy + 22); c.fillStyle = '#1f2937'; c.fillRect(PAD, yy + 32, inner, 2); }, yy, yy + 44);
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
        push((c, hov, top, bot) => {
          if (b.bg || b.border || hov) rrect(c, x, yy, tw, h, 16, hov ? (b.bg ? lighten(b.bg) : '#ffffff10') : b.bg, b.border, 2);
          c.font = FONT(size, b.bold, b.mono); c.fillStyle = b.color || '#e6edf3';
          const base = yy + bx * 0.7 - lh * 0.26, i0 = Math.max(0, Math.floor((top - base) / lh) - 1), i1 = Math.min(lines.length, Math.ceil((bot - base) / lh) + 1);
          for (let i = i0; i < i1; i++) c.fillText(lines[i], x + bx, base + (i + 1) * lh);
        }, yy, yy + h);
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
        push((c, hov) => {
          rrect(c, x, yy, w, h, 16, hov ? '#1d2a3d' : (b.bg || '#121a26'), b.active ? '#58a6ff' : (b.border || '#223044'), b.active ? 4 : 2);
          if (b.stripe) { c.fillStyle = b.stripe; c.beginPath(); c.roundRect(x, yy, 7, h, [16, 0, 0, 16]); c.fill(); }
          if (b.badge) { c.font = FONT(19, true); rrect(c, x + p, yy + p * 0.8, bw, 30, 8, b.badgeColor || '#30363d'); c.fillStyle = b.badgeText || '#0b0f17'; c.fillText(b.badge, x + p + 11, yy + p * 0.8 + 22); }
          c.font = FONT(b.titleSize || 26, true); c.fillStyle = b.color || '#e6edf3';
          tl.forEach((l, i) => c.fillText(l, x + p + (bw ? bw + 12 : 0), yy + p * 0.8 + (i + 1) * tlh - tlh * 0.24));
          c.font = FONT(b.subSize || 22, false, b.mono); c.fillStyle = b.subColor || '#9da7b3';
          sl.forEach((l, i) => c.fillText(l, x + p, yy + p * 0.8 + tl.length * tlh + 6 + (i + 1) * slh - slh * 0.26));
        }, yy, yy + h);
        if (b.click) regions.push({ id: b.click, x, y, w, h, op: ops.length - 1 });
        y += h + (b.mb ?? 10); continue;
      }
      if (b.t === 'btns') {
        const size = b.size || 25, bh = Math.round(size * 1.85), gap = 10;
        ctx.font = FONT(size, true);
        let x = PAD, rowY = y;
        for (const it of b.items) {
          const ico = it.icon === null ? null : (it.icon || iconFor(it.label)), iw = ico ? Math.round(size * 0.95) + 9 : 0;
          const bw = Math.min(inner, ctx.measureText(it.label).width + 34 + iw);
          if (x + bw > W - PAD && x > PAD) { x = PAD; rowY += bh + gap; }
          const bx = x, by = rowY;
          push((c, hov) => {
            const fill = it.danger ? '#ff453a' : it.active ? '#0a84ff' : hov && !it.disabled ? 'rgba(118,118,128,0.42)' : 'rgba(118,118,128,0.26)';
            rrect(c, bx, by, bw, bh, bh / 2, fill);
            c.globalAlpha = it.disabled ? 0.35 : 1; c.font = FONT(size, true); c.fillStyle = '#ffffff';
            if (ico) drawIco(c, ico, bx + 15, by + bh / 2 - size * 0.475, size * 0.95, '#ffffff', 1.9);
            c.fillText(it.label, bx + 17 + iw, by + bh / 2 + size * 0.36); c.globalAlpha = 1;
          }, by, by + bh);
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
          push(c => {
            c.font = FONT(size); c.fillStyle = '#7d8b9f'; c.fillText(k, PAD, yy + lh * 0.78);
            c.font = FONT(size, true); c.fillStyle = col || '#e6edf3'; vl.forEach((l, i) => c.fillText(l, PAD + kw, yy + (i + 0.78) * lh));
          }, yy, yy + vl.length * lh);
          y += vl.length * lh + 4;
        }
        y += b.mb ?? 8; continue;
      }
    }
    return { ops, bounds, regions, h: y + PAD * 0.5 };
  }
  render() {
    this.dirty = false;
    this.drawHead();
    this.body.visible = !this.collapsed;
    if (this.collapsed) return;
    const ctx = this.bodyCv.getContext('2d');
    if (!this.laid) { ctx.setTransform(1, 0, 0, 1, 0, 0); this.laid = this.layout(ctx); }
    const { regions, h } = this.laid;
    const wasBottom = this.scrollT >= this.contentH - this.visPx - 4;
    this.contentH = h; this.regions = regions;
    const visPx = Math.round(Math.max(80, Math.min(h, this.maxH * PPM)));
    if (visPx !== this.visPx) {
      const prevH = this.visH;
      this.visPx = visPx; this.visH = visPx / PPM;
      this.body.geometry.dispose(); this.body.geometry = new THREE.PlaneGeometry(this.w, this.visH);
      this.border.geometry.dispose(); this.border.geometry = new THREE.EdgesGeometry(this.body.geometry);
      this.body.scale.y = Math.max(0.05, prevH / this.visH);
    }
    const maxScroll = Math.max(0, h - visPx);
    if (this.scroll === Infinity || this.scrollT === Infinity) { this.scroll = this.scrollT = maxScroll; }
    else if (this.follow && wasBottom) this.scrollT = maxScroll;
    this.scrollT = Math.max(0, Math.min(maxScroll, this.scrollT));
    this.scroll = Math.max(0, Math.min(maxScroll, this.scroll));
    this.paintSlab(true);
    this.lastRender = performance.now();
  }
  paintSlab(force) {
    const h = this.contentH, visPx = this.visPx;
    const slabH = Math.min(h, Math.max(visPx, Math.min(Math.floor(4000 / K), visPx + SLAB_EXTRA)));
    const inside = this.scroll >= this.slabTop && this.scroll + visPx <= this.slabTop + this.slabH;
    if (!force && inside && slabH === this.slabH) return false;
    this.slabTop = Math.round(Math.max(0, Math.min(h - slabH, this.scroll - (slabH - visPx) / 2)));
    if (slabH !== this.slabH) {
      this.slabH = slabH;
      this.bodyCv.height = Math.round(slabH * K);
      this.bodyTex.dispose(); this.bodyTex = canvasTex(this.bodyCv); this.body.material.map = this.bodyTex; this.body.material.needsUpdate = true;
    }
    const ctx = this.bodyCv.getContext('2d'), W = this.W, top = this.slabTop, bot = top + slabH;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = '#080d14'; ctx.fillRect(0, 0, this.bodyCv.width, this.bodyCv.height);
    ctx.setTransform(K, 0, 0, K, 0, -top * K);
    const { ops, bounds } = this.laid;
    for (let i = 0; i < ops.length; i++) if (bounds[i][1] >= top && bounds[i][0] <= bot) ops[i](ctx, false, top, bot);
    this.bodyTex.needsUpdate = true;
    this.applyScroll();
    return true;
  }
  applyScroll() {
    const t = this.bodyTex, r = this.visPx / Math.max(1, this.slabH);
    t.repeat.set(1, r); t.offset.set(0, 1 - (this.scroll - this.slabTop + this.visPx) / Math.max(1, this.slabH));
    const maxScroll = Math.max(0, this.contentH - this.visPx);
    this.sb.visible = this.fade.visible = maxScroll > 0;
    if (maxScroll > 0) {
      const H = this.visH, th = Math.max(0.03, H * this.visPx / this.contentH), ty = (H - th) * (this.scroll / maxScroll);
      this.sb.scale.set(0.006, th, 1); this.sb.position.set(this.w / 2 - 0.008, H / 2 - ty - th / 2, 0.002);
      this.fade.visible = this.scroll < maxScroll - 2;
      this.fade.scale.set(this.w, 0.04, 1); this.fade.position.set(0, -H / 2 + 0.02, 0.001);
    }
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
    const tgt = this.shown ? 1 : 0; // окна появляются и прячутся с пружиной, как в visionOS
    if (this.ap !== tgt) { this.ap += (tgt - this.ap) * Math.min(1, dt * 11); if (Math.abs(tgt - this.ap) < 0.01) this.ap = tgt; }
    this.group.visible = this.ap > 0.01;
    if (!this.group.visible) return;
    const k = tgt ? easeOutBack(this.ap) : this.ap; this.group.scale.setScalar(0.55 + 0.45 * k);
    if (this.dirty && renderBudget > 0 && now - this.lastRender > (RENDER_GAP[this.id] || 120)) { renderBudget--; this.render(); }
    if (!this.collapsed && this.laid && Math.abs(this.scrollT - this.scroll) > 0.3) { // инерционная прокрутка
      this.scroll += (this.scrollT - this.scroll) * Math.min(1, dt * 13);
      if (Math.abs(this.scrollT - this.scroll) <= 0.3) this.scroll = this.scrollT;
      if (!this.paintSlab(false)) this.applyScroll();
    }
    if (this.body.scale.y !== 1) { this.body.scale.y += (1 - this.body.scale.y) * Math.min(1, dt * 9); if (Math.abs(1 - this.body.scale.y) < 0.004) this.body.scale.y = 1; }
    this.body.position.y = -HEAD_H / 2 - 0.006 - (this.visH * this.body.scale.y) / 2;
  }
  regionAt(uv) {
    const x = uv.x * this.W, y = (1 - uv.y) * this.visPx + this.scroll;
    return this.regions.find(r => x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h)?.id || null;
  }
  scrollBy(px) { const max = Math.max(0, this.contentH - this.visPx); this.scrollT = Math.max(0, Math.min(max, this.scrollT + px)); }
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
let selectedId = null, showLabels = true, statusText = 'Press “Talk” and describe your idea.', statusColor = '#8b949e';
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
  wrap(ctx, unused ? 'Not used in this setup' : c.why, W - 52).slice(0, 4).forEach((l, i, a) => ctx.fillText(i === 3 && a.length === 4 ? l + '…' : l, 26, 132 + i * 28));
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
const FRAME_GEO = new THREE.PlaneGeometry(0.36 * 256 / 196, 0.22 * 170 / 110);
const beams = [];
function spawnBeam(c, i) {
  if (beams.length > 24) return;
  const b = createBeam(new THREE.Color(C.COLORS[c.category] || C.COLORS.other));
  b.userData.t = -i * 0.08; b.userData.cardId = c.id; b.visible = false; archG.add(b); beams.push(b);
}
function updateBeams(dt) {
  for (let i = beams.length - 1; i >= 0; i--) {
    const b = beams[i]; b.userData.t += dt / 1.1; const t = b.userData.t;
    const m = cardMeshes.get(b.userData.cardId);
    if (t >= 1 || !m) { archG.remove(b); b.geometry.dispose(); b.material.dispose(); beams.splice(i, 1); continue; }
    if (t < 0) continue;
    b.visible = true; m.getWorldPosition(b.position); b.position.y -= 0.0;
    b.scale.set(1 - t * 0.6, 1, 1 - t * 0.6); b.material.opacity = Math.sin(Math.PI * t) * 0.8;
  }
}
function rebuildCards(animate) {
  for (const m of cardMeshes.values()) { archG.remove(m); m.geometry.dispose(); m.material.map.dispose(); m.material.dispose(); m.userData.frame?.material.dispose(); m.userData.halo?.material.dispose(); m.userData.badge?.material.dispose(); }
  cardMeshes.clear();
  C.board().cards.forEach((c, i) => {
    const m = solid(canvasPlane(0.36, 0.22, QS.card));
    const ud = m.userData; ud.card = c; ud.pulse = 0; ud.flash = 0; ud.spawn = animate ? -i * 0.08 : 1;
    ud.halo = glowSprite(new THREE.Color(C.COLORS[c.category] || C.COLORS.other), 0.25); ud.halo.position.z = -0.015; ud.halo.scale.set(0.5, 0.34, 1); m.add(ud.halo);
    ud.badge = new THREE.Sprite(new THREE.SpriteMaterial({ map: badgeTex('#ff4d4f'), transparent: true, depthTest: false }));
    ud.frame = new THREE.Mesh(FRAME_GEO, new THREE.MeshBasicMaterial({ map: frameTexture(C.COLORS[c.category] || C.COLORS.other), transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false }));
    ud.frame.position.z = -0.004; m.add(ud.frame);
    if (animate) spawnBeam(c, i);
    ud.badge.position.set(0.17, 0.1, 0.01); ud.badge.scale.setScalar(0.055); ud.badge.renderOrder = 6; m.add(ud.badge);
    if (c.pos && c.rot) { m.position.fromArray(c.pos); m.quaternion.fromArray(c.rot); }
    archG.add(m); cardMeshes.set(c.id, m);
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
  for (const o of linkObjs) { archG.remove(o.line, o.cone, o.label, ...o.dots); o.line.geometry.dispose(); o.line.material.dispose(); o.cone.material.dispose(); o.label.material.map.dispose(); o.label.material.dispose(); o.dots.forEach(d => d.material.dispose()); }
  linkObjs.length = 0;
  for (const l of C.board().links) {
    if (!cardMeshes.has(l.from) || !cardMeshes.has(l.to)) continue;
    const color = new THREE.Color(C.LINK_COLORS[l.kind] || '#8b949e');
    const line = new THREE.Mesh(new THREE.BufferGeometry(), createFlowMaterial(color));
    line.material.uniforms.speed.value = l.kind === 'async' || l.kind === 'event' ? 0.5 : 0.9;
    const cone = new THREE.Mesh(coneGeo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.9 }));
    const label = labelSprite(l.label || l.kind, '#' + color.getHexString());
    const dots = [0, 0.5].map(() => { const s = glowSprite(color, 0.9); s.scale.setScalar(0.03); return s; });
    archG.add(line, cone, label, ...dots);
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
      o.line.geometry.dispose();
      o.line.geometry = new THREE.TubeGeometry(new FlowCurve(_a.clone(), _b.clone()), 20, hl ? 0.007 : 0.0055, 6, false);
      curvePt(_a, _b, 0.74, o.cone.position); curvePt(_a, _b, 0.78, _d);
      o.cone.quaternion.setFromUnitVectors(_up, _d.sub(o.cone.position).normalize());
      curvePt(_a, _b, 0.5, o.label.position); o.label.position.y += 0.025;
    }
    const on = !hl || hl.has([o.link.from, o.link.to].sort().join('>'));
    const u = o.line.material.uniforms; u.time.value = time + o.phase * 3;
    u.opacity.value = on ? (hl ? 1.6 : 0.85 + 0.15 * Math.sin(time * 2 + o.phase * 6)) : 0.08;
    o.cone.material.opacity = on ? 0.9 : 0.1;
    o.label.visible = on && (!!hl || (!!selectedId && (o.link.from === selectedId || o.link.to === selectedId))); // подписи — только для выбранного, без шума
    o.dots.forEach((d, k) => { const t = (time * 0.35 + o.phase + k * 0.5) % 1; curvePt(_a, _b, t, d.position); d.visible = on; d.material.opacity = 0.9 * Math.sin(Math.PI * t); });
  }
  linksDirty = false;
}
// заголовок проекта + индикатор работы Claude
const titleMesh = canvasPlane(1.4, 0.2, Math.round(1400 * Math.max(1, QS.k)));
titleMesh.position.set(0, 2.62, -2.0); titleMesh.lookAt(0, 1.6, 0); globalG.add(titleMesh);
const busyRing = new THREE.Mesh(new THREE.TorusGeometry(0.06, 0.006, 8, 48), new THREE.MeshBasicMaterial({ color: 0xe3b341, transparent: true, blending: THREE.AdditiveBlending }));
busyRing.position.set(-0.78, 2.62, -1.95); busyRing.lookAt(0, 1.6, 0); globalG.add(busyRing);
const titleHalo = new THREE.Mesh(new THREE.RingGeometry(0.62, 0.64, 96, 1, 0, Math.PI * 1.4), new THREE.MeshBasicMaterial({ color: 0x58a6ff, transparent: true, opacity: 0.12, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
titleHalo.position.set(0, 2.62, -2.03); titleHalo.lookAt(0, 1.6, 0); titleHalo.scale.set(1.25, 0.32, 1); globalG.add(titleHalo);
const titleHalo2 = titleHalo.clone(); titleHalo2.material = titleHalo.material.clone(); titleHalo2.material.color.set(0xa371f7); titleHalo2.scale.set(1.32, 0.36, 1); globalG.add(titleHalo2);
const busyGlow = glowSprite(0xe3b341, 0.6); busyGlow.scale.setScalar(0.3); busyRing.add(busyGlow);
function drawTitle() {
  const cv = titleMesh.userData.canvas, ctx = cv.getContext('2d'), sc = cv.width / 1400, W = 1400, H = Math.round(cv.height / sc), b = C.board();
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height); ctx.setTransform(sc, 0, 0, sc, 0, 0);
  const g = ctx.createLinearGradient(0, 0, W, 0); g.addColorStop(0, '#58a6ff'); g.addColorStop(1, '#a371f7');
  ctx.fillStyle = g; ctx.font = FONT(56, true); ctx.fillText(state.project?.title || 'Immersa', 30, 66);
  ctx.fillStyle = '#9da7b3'; ctx.font = FONT(27);
  wrap(ctx, b.summary || 'Say your idea — Claude will design the system, its connections, setups and request map, and flag the risks.', W - 60).slice(0, 3).forEach((l, i) => ctx.fillText(l, 30, 112 + i * 33));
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
    trail: [0.55, 0.42, 0.3, 0.2, 0.12, 0.06].map(opacity => new THREE.SpriteMaterial({ ...add, opacity })) };
  MATS.set(hex, m); return m;
}
function spawnPacket(path, o = {}) {
  path = (path || []).filter(id => cardMeshes.has(id));
  if (path.length < 2 || (!o.trace && packets.length > 45)) return null;
  const mats = packetMats(o.color || '#3fb950'), color = mats.core.color, size = o.size || 0.014;
  const mesh = new THREE.Mesh(sphereGeo, mats.core);
  mesh.scale.setScalar(size);
  const glow = new THREE.Sprite(mats.glow); glow.scale.setScalar(8); mesh.add(glow);
  const trail = mats.trail.map((m, k) => { const s = new THREE.Sprite(m); s.scale.setScalar(size * (3.2 - k * 0.45)); archG.add(s); return s; });
  archG.add(mesh);
  const p = { mesh, trail, path, hop: 0, t: 0, dur: o.dur || 0.45, fail: o.fail ?? -1, dead: 0, trace: !!o.trace, lat: o.lat || 0, color };
  packets.push(p); return p;
}
const ringPool = Array.from({ length: 14 }, () => {
  const r = new THREE.Mesh(ringGeo, new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, depthWrite: false }));
  r.visible = false; archG.add(r); return r;
});
function ripple(id, color) {
  const m = cardMeshes.get(id); const r = ringPool.find(x => !x.visible); if (!m || !r) return;
  r.material.color.set(color); m.getWorldPosition(r.position); r.quaternion.copy(m.quaternion); r.scale.setScalar(0.05); r.visible = true;
  ripples.push({ r, t: 0 });
}
function killPacket(i) { const p = packets[i]; archG.remove(p.mesh, ...p.trail); packets.splice(i, 1); }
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
    p.trail.forEach((s, k) => curvePt(_a, _b, Math.max(0, p.t - (k + 1) * 0.045), s.position));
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
    ud.frame.material.opacity = (0.1 + (ud.hover ? 0.35 : 0) + ud.pulse * 0.5 + (mesh.userData.card.id === selectedId ? 0.35 : 0)) * Math.min(1, Math.max(0, ud.spawn));
    if (red > 0.05) ud.frame.material.map = frameTexture('#ff4d4f'); else ud.frame.material.map = frameTexture(C.COLORS[ud.card.category] || C.COLORS.other);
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
  setStatus(`${e.method} ${e.path}${e.auth ? ' · auth' : ''} — ${e.desc}\n` + (done ? `response returned to the client in ${p.path.length - 1} steps`
    : `Step ${p.hop + 1}/${p.path.length - 1}: ${C.cardName(p.path[p.hop])} → ${C.cardName(p.path[p.hop + 1])} · ${C.linkLabel(p.path[p.hop], p.path[p.hop + 1])}`), '#58a6ff');
}
function endTrace() { trace = null; dirty('endpoints'); }

// =====================================================================
// ТОСТЫ (предупреждения перед глазами)
// =====================================================================
const toasts = [];
function showToast(w) {
  if (toasts.length >= 3) toasts[0].kill = true;
  const sv = C.SEV[w.severity];
  const m = canvasPlane(0.62, 0.15, 1240), cv = m.userData.canvas, ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  rrect(ctx, 4, 4, W - 8, H - 8, 30, '#1a0d10f2', sv.color, 8);
  drawIco(ctx, sv.icon, 34, 30, 38, sv.color, 2);
  ctx.fillStyle = sv.color; ctx.font = FONT(34, true); ctx.fillText(`${sv.label} · ${w.type}`, 84, 62);
  ctx.fillStyle = '#fff'; ctx.font = FONT(38, true); ctx.fillText(wrap(ctx, w.title, W - 72)[0], 36, 116);
  ctx.fillStyle = '#c3ccd6'; ctx.font = FONT(28); ctx.fillText(wrap(ctx, w.fix ? '' + w.fix : w.detail, W - 72)[0] || '', 36, 162);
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
    if (o.t > 7.4 || o.kill) { scene.remove(o.m); o.m.geometry.dispose(); o.m.material.map.dispose(); o.m.material.dispose(); o.glow.material.dispose(); toasts.splice(i, 1); }
  }
}

// =====================================================================
// СОДЕРЖИМОЕ ОКОН
// =====================================================================
var menusReady = false;
let archTab = null, devTier = false, codeTab = 'tree';
const control = new Win('dock', 'Immersa', 'home', { w: 0.6, maxH: 0.42, onClick: handle, everywhere: true });
const chatW = new Win('chat', 'Claude', 'chat', { w: 0.58, maxH: 0.8, follow: true, onClick: handle, when: () => state.chatOpen });
const detailsW = new Win('details', 'Component', 'search', { w: 0.52, maxH: 0.8, onClick: handle, world: 'arch', when: () => !!archTab });
const importW = new Win('import', 'Import project', 'import', { w: 0.6, maxH: 0.75, onClick: handle, world: 'hub' }); importW.hidden = true;
const logicW = new Win('logic', 'Module', 'logic', { w: 0.6, maxH: 0.85, onClick: handle, world: 'logic', when: () => !!logicMod });
const devopsW = new Win('devopsw', 'Load test', 'bolt', { w: 0.54, maxH: 0.8, onClick: handle, world: 'devops', when: () => false });
const menuWs = Object.fromEntries([['hub', 'Home', '◎'], ['arch', 'Architecture', '1'], ['logic', 'Logic', '2'], ['code', 'Code', '3']].map(([w, t, i]) => [w, new Win('menu_' + w, t + ' · menu', i, { w: 0.46, maxH: 0.6, onClick: handle, world: w })]));
const devopsM = new Win('menu_devops', 'DevOps', '4', { w: 0.7, maxH: 0.9, onClick: handle, world: 'devops', when: () => false });
menusReady = true;
const codeW = new Win('code', 'Project files', 'folder', { w: 0.62, maxH: 0.9, onClick: handle, world: 'code' });
// старые имена ведут в общие инспекторы: каждое окно показывает только свою вкладку
const warningsW = detailsW, endpointsW = detailsW, simW = devopsW, historyW = codeW, treeW = codeW, fileW = codeW, consoleW = chatW;
const tabsArch = () => ({ t: 'btns', size: 21, items: [
  { id: 'arch:card', label: 'Component', active: archTab === 'card', disabled: !selectedId },
  { id: 'arch:risks', label: `Risks · ${C.board().warnings.length}`, active: archTab === 'risks' },
  { id: 'arch:api', label: `Requests · ${C.board().endpoints.length}`, active: archTab === 'api' },
  { id: 'arch:close', label: '✕' }] });
const tabsCode = () => ({ t: 'btns', size: 21, items: [
  { id: 'code:tree', label: 'Files', active: codeTab === 'tree' }, { id: 'code:file', label: 'File', active: codeTab === 'file', disabled: W3?.code.sel == null },
  { id: 'code:versions', label: 'Versions', active: codeTab === 'versions' }] });
// ---------------- миры ----------------
let W3 = null;
W3 = createWorlds({ C, state, groups: worldGroups, canvasPlane, solid, FONT, rrect, wrap, glowSprite, GLOW, frameTexture, createFlowMaterial, FlowCurve, QS,
  openProject: async id => { selectedId = null; C.sim.running = false; endTrace(); if (id !== state.current) await C.selectProject(id); goWorld('arch'); },
  newProject: async () => { selectedId = null; C.sim.running = false; await C.newProject(); goWorld('arch'); setStatus('New project. Press “Talk” and describe your idea — Claude will show a plan first.', '#79b8ff'); },
  openImport: () => { importW.hidden = false; renderImport(); },
  run: kind => handle('run:' + kind),
  chooseTier: () => {},
  dvScene: () => dvScene(), act: id => handle(id),
  showModule: mod => { logicMod = mod?.id || null; renderLogicW(); if (logicW.collapsed) { logicW.collapsed = false; logicW.dirty = true; } },
  showFile: i => { codeTab = i == null ? 'tree' : 'file'; openFile(i); },
});
function openFile(i) {
  fileData = null; renderFileW(); renderTree();
  if (i == null) return;
  const f = state.codemap.files[i];
  C.loadFile(f.p).then(d => { if (W3.code.sel === i) { fileData = d; renderFileW(); fileW.scroll = fileW.scrollT = 0; } }).catch(e => { fileData = { path: f.p, binary: false, text: '' + e.message }; renderFileW(); });
  if (codeW.collapsed) { codeW.collapsed = false; codeW.dirty = true; }
}
// переход между мирами: вспышка HUD вокруг головы + пружинное появление нового мира
const warp = new THREE.Mesh(new THREE.SphereGeometry(0.5, 32, 16), new THREE.ShaderMaterial({
  side: THREE.BackSide, transparent: true, depthTest: false, depthWrite: false,
  uniforms: { fade: { value: 0 }, time: { value: 0 }, sweep: { value: 0 } },
  vertexShader: 'varying vec3 vP; void main(){ vP = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: `uniform float fade; uniform float time; uniform float sweep; varying vec3 vP;
    void main(){ vec3 d = normalize(vP); float lat = d.y, lon = atan(d.z, d.x);
      float grid = max(smoothstep(0.92, 1.0, abs(sin(lon * 18.0))), smoothstep(0.92, 1.0, abs(sin(lat * 14.0))));
      float ring = exp(-pow((lat - (sweep * 2.2 - 1.1)) * 9.0, 2.0));
      vec3 col = vec3(0.01, 0.03, 0.05) + vec3(0.37, 0.9, 1.0) * (grid * 0.35 + ring * 1.3);
      gl_FragColor = vec4(col, fade * (0.92 + ring * 0.08)); }`,
}));
warp.renderOrder = 999; warp.frustumCulled = false; warp.visible = false; camera.add(warp);
let trans = null;
function applyWorldVisibility() {
  for (const k of WORLD_IDS) worldGroups[k].visible = k === state.world;
  globalG.visible = state.world !== 'hub';
  cursor.visible = false;
}
function goWorld(w) {
  if (!worldGroups[w] || (w !== 'hub' && !state.project)) return;
  if (trans) { trans.to = w; return; }
  if (w === state.world) return;
  trans = { t: 0, to: w, switched: false };
  warp.visible = true; C.beep(520, 0.06, 0.04); setTimeout(() => C.beep(1040, 0.09, 0.04), 90);
}
function updateTransition(dt, time) {
  if (!trans) return;
  trans.t += dt;
  const T1 = 0.32, T2 = 0.6, u = warp.material.uniforms;
  u.time.value = time;
  if (trans.t < T1) { u.fade.value = trans.t / T1; u.sweep.value = trans.t / T1 * 0.5; }
  else {
    if (!trans.switched) {
      trans.switched = true;
      C.setWorld(trans.to);
      const G = worldGroups[trans.to]; G.scale.setScalar(0.82); trans.G = G;
    }
    const k = Math.min(1, (trans.t - T1) / T2);
    u.fade.value = 1 - k; u.sweep.value = 0.5 + k * 0.5;
    trans.G.scale.setScalar(0.82 + 0.18 * easeOutBack(k));
    if (k >= 1) { trans.G.scale.setScalar(1); warp.visible = false; const next = trans.to; trans = null; if (next !== state.world) goWorld(next); }
  }
}
let armedVersion = null;
function renderHistory() {
  if (codeTab !== 'versions') return;
  const hst = state.history || { available: true, commits: [] };
  if (!hst.available) { historyW.set([tabsCode(), { t: 'text', text: 'Git not found — install Git and restart the server.', color: '#ff7b72', size: 23 }]); return; }
  historyW.title = 'Versions'; historyW.icon = 'clock';
  const blocks = [tabsCode(), { t: 'btns', size: 24, items: [{ id: 'savever', label: 'Save version' }] }];
  if (!hst.commits.length) blocks.push({ t: 'text', text: 'Versions are saved automatically after each Claude step.', color: '#8b949e', size: 22 });
  hst.commits.slice(0, 40).forEach((c, i) => {
    const armed = armedVersion === c.hash;
    blocks.push({ t: 'item', click: i ? 'ver:' + c.hash : null, title: armed ? 'Press again to restore here' : c.subject, color: armed ? '#ff7b72' : null,
      border: armed ? '#da3633' : null, badge: i === 0 ? 'CURRENT' : c.short, badgeColor: i === 0 ? '#2f81f7' : '#30363d', badgeText: i === 0 ? '#fff' : '#c9d1d9',
      sub: `${armed ? c.subject + '\n' : ''}${C.ago(c.ts)}${c.files ? ` · ${c.files} file(s) +${c.plus} −${c.minus}` : ''}`, subSize: 20, titleSize: 23, mb: 8 });
  });
  historyW.set(blocks);
  historyW.badge = hst.commits.length ? String(hst.commits.length) : '';
}

function renderControl() {
  const busy = state.busy, rec = C.recording(), pl = C.plan(), hasP = !!state.project, w = state.world, b = C.board();
  const ctx = [];
  control.set([
    { t: 'btns', size: 26, items: C.visibleWorlds().filter(x => !x.pcOnly).map(x => ({ id: 'world:' + x.id, label: x.title, active: x.id === w, disabled: x.id !== 'hub' && !hasP })) },
    ...(pl ? [{ t: 'btns', size: 26, items: [{ id: 'chat:open', label: 'Plan waiting — open', active: true }] }] : []),
    ...(hasP && w !== 'hub' ? [{ t: 'btns', size: 25, items: [
      { id: 'rec', label: rec ? 'Send' : 'Talk', danger: rec },
      { id: 'chat', label: state.chatOpen ? 'Hide' : `Claude${state.unread ? ` · ${state.unread}` : ''}`, active: state.chatOpen },
      ...ctx] }] : []),
    ...(busy ? [{ t: 'btns', size: 26, items: [{ id: 'stop', label: 'Stop Claude', danger: true }] }] : []),
    { t: 'text', text: busy ? `${busy.title}…` : statusText, color: busy ? '#e3b341' : statusColor, size: 20 },
  ]);
  control.title = w === 'hub' ? 'Immersa' : (state.project?.title || 'Immersa');
  control.badge = rec ? 'REC' : pl ? 'PLAN' : ''; control.badgeColor = rec ? '#da3633' : '#0e7490';
  if (menusReady) renderMenus();
}
function setStatus(t, color = '#c9d1d9') { statusText = t; statusColor = color; ui.status(t.replace(/\n/g, ' · '), color); renderControl(); }

function renderChat() {
  const msgs = state.project?.chat || [], blocks = [];
  if (!msgs.length) blocks.push({ t: 'text', text: 'Describe your idea by voice (Talk) — Claude will design the system. This is an ongoing chat: Claude remembers the whole project conversation, and you can continue it on the PC or in a terminal.', color: '#8b949e', size: 23 });
  for (const m of msgs.slice(-40)) {
    const text = m.text.replace(/```[\s\S]*?```/g, '[code]').slice(0, 1800);
    if (m.role === 'user') blocks.push({ t: 'text', text, bubble: true, align: 'right', bg: '#1f3a5f', size: 26, mb: 4 });
    else if (m.role === 'assistant' && m.plan) {
      const live = C.plan()?.id === m.plan;
      blocks.push({ t: 'text', text: 'PLAN — needs your approval\n' + text, bubble: true, bg: '#0f2232', border: '#5ee7ff', size: 25, mb: 4 });
      if (live) blocks.push({ t: 'btns', size: 24, items: [{ id: 'approve', label: 'Run plan', disabled: !!state.busy }, { id: 'reject', label: 'Cancel' }], mb: 4 });
      else blocks.push({ t: 'text', text: 'plan closed', size: 18, color: '#56606d', mb: 2 });
    }
    else if (m.role === 'assistant') blocks.push({ t: 'text', text: text + (m.boardChanged ? '\narchitecture updated' : ''), bubble: true, bg: '#161f2c', border: '#243247', size: 26, mb: 4 });
    else blocks.push({ t: 'text', text, color: '#8b949e', size: 21, border: '#2d3745' });
    blocks.push({ t: 'text', text: C.fmtTime(m.ts), size: 17, color: '#56606d', align: m.role === 'user' ? 'right' : 'left', mb: 10, bubble: m.role === 'user' });
  }
  if (state.busy) blocks.push({ t: 'text', text: `${state.busy.title}…`, color: '#e3b341', size: 23, mb: 4 });
  if (state.busy) for (const e of state.activity.slice(-3)) { const [col] = C.KIND[e.kind] || C.KIND.info; blocks.push({ t: 'text', text: e.text.slice(0, 220), color: col, size: 19, mono: true, mb: 2 }); }
  blocks.push({ t: 'gap', h: 6 }, { t: 'btns', size: 25, items: [{ id: 'rec', label: C.recording() ? 'Send' : 'Talk', danger: C.recording() }, ...(state.busy ? [{ id: 'stop', label: '■ Stop', danger: true }] : []), { id: 'chat', label: '✕ Hide' }] });
  chatW.set(blocks);
  chatW.badge = msgs.length ? String(msgs.length) : '';
}
let consoleT = 0;
function renderConsole() { if (state.busy && state.chatOpen && performance.now() - consoleT > 600) { consoleT = performance.now(); renderChat(); } }
function renderWarnings() {
  if (archTab !== 'risks') return;
  const ws = C.board().warnings;
  const blocks = ws.length ? [] : [{ t: 'text', text: 'No risks yet. Say: “Find vulnerabilities and problems”.', color: '#8b949e', size: 23 }];
  ws.forEach((w, i) => {
    const sv = C.SEV[w.severity];
    blocks.push({ t: 'item', click: 'warn:' + i, badge: sv.label, badgeColor: sv.color, badgeText: '#fff', stripe: sv.color, title: w.title,
      sub: `${w.detail}${w.fix ? `\n${w.fix}` : ''}${w.cards.length ? `\n↳ ${w.cards.map(C.cardName).join(', ')}` : ''}`, mb: 4 });
    blocks.push({ t: 'btns', size: 20, items: [{ id: 'fix:' + i, label: 'Ask Claude to fix', disabled: !!state.busy }], mb: 14 });
  });
  detailsW.title = 'Risks'; detailsW.icon = 'shield'; detailsW.badge = '';
  detailsW.set([tabsArch(), ...blocks]);
}
const openGroups = new Set(JSON.parse(localStorage.getItem('vrsb-vr-groups') || '[]'));
let groupsTouched = localStorage.getItem('vrsb-vr-groups') !== null;
function renderEndpoints() {
  if (archTab !== 'api') return;
  const groups = C.groupEndpoints(), blocks = [];
  if (!groups.size) blocks.push({ t: 'text', text: 'No endpoints — they appear once the project has a backend.', color: '#8b949e', size: 23 });
  for (const [g, eps] of groups) {
    const open = groupsTouched ? openGroups.has(g) : true;
    blocks.push({ t: 'item', click: 'grp:' + g, title: `${open ? '▾' : '▸'} ${g}`, badge: String(eps.length), badgeColor: '#30363d', badgeText: '#c9d1d9', bg: '#0f1824', mb: 8 });
    if (!open) continue;
    for (const e of eps) blocks.push({ t: 'item', click: 'ep:' + e.i, active: trace?.i === e.i, badge: e.method, badgeColor: C.METHOD_COLORS[e.method] || '#8b949e',
      title: e.path + (e.auth ? ' · auth' : ''), titleSize: 23, sub: `${e.desc}\n${e.flow.map(C.cardName).join(' → ')}`, subSize: 19, mb: 6 });
    blocks.push({ t: 'gap', h: 8 });
  }
  detailsW.title = 'Request map'; detailsW.icon = 'route'; detailsW.badge = '';
  detailsW.set([tabsArch(), ...blocks]);
}
function renderSim() { renderDevopsW(); }
function renderDetails() {
  if (archTab === 'risks') return renderWarnings();
  if (archTab === 'api') return renderEndpoints();
  if (archTab !== 'card') return;
  detailsW.title = 'Component'; detailsW.icon = 'search';
  const c = selectedId && C.cardById(selectedId);
  if (!c) { detailsW.set([{ t: 'text', text: 'Point at a card and pull the trigger — its details, connections and risks appear here.', color: '#8b949e', size: 23 }]); detailsW.badge = ''; return; }
  const b = C.board(), { name } = C.choiceFor(c), ws = C.warningsFor(c.id);
  const out = b.links.filter(l => l.from === c.id), inn = b.links.filter(l => l.to === c.id);
  detailsW.set([tabsArch(),
    { t: 'text', text: c.category.toUpperCase(), color: C.COLORS[c.category], bold: true, size: 20, mb: 2 },
    { t: 'text', text: name, bold: true, size: 34, mb: 4 }, { t: 'text', text: c.why, size: 23, color: '#c3ccd6' },
    { t: 'hdr', text: 'By setup' }, { t: 'kv', rows: b.setups.map(s => [s.title, s.choices[c.id] || c.name, s.id === b.activeSetup ? '#79b8ff' : null]) },
    { t: 'hdr', text: 'Connections' }, { t: 'text', text: [...out.map(l => `→ ${C.cardName(l.to)} · ${l.label}`), ...inn.map(l => `← ${C.cardName(l.from)} · ${l.label}`)].join('\n') || '—', size: 22 },
    ...(ws.length ? [{ t: 'hdr', text: 'Risks' }, ...ws.map(w => ({ t: 'text', text: w.title, color: C.SEV[w.severity].color, size: 22 }))] : []),
    ...(c.alternatives.length ? [{ t: 'hdr', text: 'Alternatives' }, { t: 'btns', size: 21, items: c.alternatives.map((a, i) => ({ id: 'alt:' + i, label: '⇄ ' + a })) }] : []),
    { t: 'hdr', text: 'In code' },
    { t: 'btns', size: 22, items: [{ id: 'world:logic', label: `Modules · ${C.modulesOfCard(c.id).length}`, disabled: !C.modulesOfCard(c.id).length }, { id: 'world:code', label: `Files · ${C.filesOfCard(c.id).length}` }] },
    { t: 'btns', size: 23, items: [{ id: 'askcard', label: C.recording() ? 'Send' : 'Ask about this', danger: C.recording() }, { id: 'delcard', label: '✕ Remove' }] },
  ]);
  detailsW.badge = ws.length ? `${ws.length}` : ''; detailsW.badgeColor = ws[0] ? C.SEV[ws[0].severity].color : '#2f81f7';
}
function renderAllWindows() { renderControl(); renderChat(); renderConsole(); renderWarnings(); renderEndpoints(); renderSim(); renderDetails(); renderHistory(); renderLogicW(); renderDevopsW(); renderMenus(); renderTree(); renderFileW(); }

// ---------------- окна миров ----------------
let logicMod = null;
function renderLogicW() {
  const m = logicMod && C.logic().find(x => x.id === logicMod);
  if (!m) { logicW.set([{ t: 'text', text: C.logic().length ? 'Point at a module and pull the trigger — its functions, step-by-step logic and calls appear here.' : 'No logic yet. Press “Map the logic” on the dock.', color: '#8b949e', size: 23 }]); logicW.badge = String(C.logic().length || ''); return; }
  const card = C.cardById(m.card), blocks = [
    { t: 'btns', size: 20, items: [{ id: 'lclose', label: 'Close' }] },
    { t: 'text', text: `${(m.kind || '').toUpperCase()} · ${card ? C.choiceFor(card).name : m.card}`, color: C.COLORS[card?.category] || '#8b949e', bold: true, size: 20, mb: 2 },
    { t: 'text', text: m.name, bold: true, size: 34, mb: 4 },
    ...(m.purpose ? [{ t: 'text', text: m.purpose, size: 23, color: '#c3ccd6' }] : []),
  ];
  if (m.files?.length) blocks.push({ t: 'hdr', text: 'Files → Code world' }, { t: 'btns', size: 19, items: m.files.slice(0, 10).map((f, i) => ({ id: 'lf:' + i, label: '' + f })) });
  if (m.data?.length) blocks.push({ t: 'kv', rows: [['Data', m.data.join(', ')]] });
  blocks.push({ t: 'hdr', text: 'Functions' });
  for (const f of m.functions) {
    blocks.push({ t: 'item', title: f.signature || f.name, titleSize: 23, color: '#d2a8ff', sub: [f.purpose, ...(f.steps || []).map((x, i) => `${i + 1}. ${x}`), ...(f.errors?.length ? ['' + f.errors.join(' · ')] : [])].filter(Boolean).join('\n'), subSize: 20, mb: 4 });
    if (f.calls?.length) blocks.push({ t: 'btns', size: 18, items: f.calls.slice(0, 8).map(c => ({ id: 'lm:' + String(c).split('.')[0], label: '→ ' + c })), mb: 10 });
  }
  logicW.set(blocks); logicW.badge = `${m.functions.length} fn`;
}
// (the old price/tier window was removed: the PC DevOps has no such section)
function renderDevopsW() {}
const openDirs = new Set();
function renderTree() {
  if (codeTab !== 'tree') return;
  codeW.title = 'Project files'; codeW.icon = 'folder';
  const cm = state.codemap?.pid === state.project?.id ? state.codemap : null;
  if (!cm) { treeW.set([tabsCode(), { t: 'text', text: 'Scanning files (read-only)…', color: '#8b949e', size: 23 }]); return; }
  const blocks = [tabsCode(), { t: 'text', text: `${cm.files.length}${cm.truncated ? '+' : ''} files · ${cm.edges.length} imports · ${cm.http.length} API calls`, size: 20, color: '#8fb3c7' },
    { t: 'btns', size: 20, items: [{ id: 'rescan', label: 'Rescan' }, ...(W3.code.sel != null ? [{ id: 'cf:-1', label: 'Clear selection' }] : [])] }];
  const dirs = new Map(); cm.files.forEach((f, i) => { const d = f.p.includes('/') ? f.p.slice(0, f.p.lastIndexOf('/')) : ''; if (!dirs.has(d)) dirs.set(d, []); dirs.get(d).push(i); });
  let rows = 0;
  for (const d of [...dirs.keys()].sort()) {
    if (rows > 260) { blocks.push({ t: 'text', text: '… more files — pick them in the galaxy with the pointer', size: 19, color: '#6e7f99' }); break; }
    const open = !openDirs.has(d), depth = d ? d.split('/').length - 1 : 0; // всё дерево раскрыто; openDirs — свёрнутые
    blocks.push({ t: 'item', click: 'cd:' + d, title: `${'    '.repeat(depth)}${open ? '▾' : '▸'} ${d ? d.split('/').pop() : '(root)'}`, titleSize: 21, badge: String(dirs.get(d).length), badgeColor: '#30363d', badgeText: '#c9d1d9', bg: '#0f1824', mb: 4 }); rows++;
    if (open) for (const i of dirs.get(d)) { const f = cm.files[i]; blocks.push({ t: 'text', click: 'cf:' + i, text: `   ${i === W3.code.sel ? '◉' : '•'} ${f.p.split('/').pop()}${cm.out[i].length + cm.inn[i].length ? `  (${cm.out[i].length}→ ${cm.inn[i].length}←)` : ''}`, size: 20, mono: true, color: C.LANG_COLORS[f.l] || '#c9d1d9', mb: 2 }); rows++; }
  }
  treeW.set(blocks); treeW.badge = String(cm.files.length);
}
let fileData = null;
function renderFileW() {
  if (codeTab !== 'file') return;
  codeW.title = 'File'; codeW.icon = 'file';
  const cm = state.codemap, i = W3.code.sel;
  if (!cm || i == null) { fileW.set([tabsCode(), { t: 'text', text: 'Point at a file cube in the galaxy (or pick one in Project files) and pull the trigger to see its connections and code.', color: '#8b949e', size: 23 }]); fileW.badge = ''; return; }
  const f = cm.files[i], blocks = [tabsCode(), { t: 'text', text: f.p, bold: true, size: 27, mono: true, mb: 2 }, { t: 'text', text: `${f.l} · ${f.n || '?'} lines · ${(f.s / 1024).toFixed(1)} KB`, size: 19, color: '#6e7f99' }];
  const mods = C.logic().filter(m => (m.files || []).some(x => x === f.p || f.p.endsWith('/' + x) || x.endsWith('/' + f.p)));
  if (mods.length) blocks.push({ t: 'btns', size: 19, items: mods.map(m => ({ id: 'lm:' + m.id, label: '' + m.name })) });
  const L = (title, list, mk) => { if (list.length) blocks.push({ t: 'hdr', text: `${title} · ${list.length}` }, { t: 'btns', size: 18, items: list.slice(0, 14).map(mk) }); };
  L('← Imports', cm.out[i], j => ({ id: 'cf:' + j, label: cm.files[j].p.split('/').pop() }));
  L('Used by', cm.inn[i], j => ({ id: 'cf:' + j, label: cm.files[j].p.split('/').pop() }));
  L('Calls API', cm.calls.filter(c => c.f === i), c => ({ id: c.to >= 0 ? 'cf:' + cm.routes[c.to].f : 'noop', label: `${c.method} ${c.path}${c.to < 0 ? ' ✗' : ''}` }));
  L('Routes', cm.routes.filter(r => r.f === i), r => ({ id: 'noop', label: `${r.method} ${r.path}` }));
  blocks.push({ t: 'hdr', text: 'Code (read-only)' });
  if (!fileData || fileData.path !== f.p) blocks.push({ t: 'text', text: 'Loading…', color: '#8b949e', size: 20 });
  else if (fileData.binary) blocks.push({ t: 'text', text: 'Binary file', color: '#8b949e', size: 20 });
  else {
    const ls = (fileData.text || '').split('\n').slice(0, 400);
    blocks.push({ t: 'text', text: ls.map((l, k) => `${String(k + 1).padStart(4)}  ${l.slice(0, 160)}`).join('\n'), mono: true, size: 18, color: '#c9d1d9' });
    if (fileData.text.split('\n').length > 400) blocks.push({ t: 'text', text: '… the rest is on the PC in the Code world', size: 18, color: '#6e7f99' });
  }
  fileW.set(blocks); fileW.badge = String(cm.out[i].length + cm.inn[i].length);
}
let imp = null;
async function renderImport(path) {
  try { imp = await C.listDirs(path); } catch (e) { setStatus('Folders: ' + e.message, '#ff7b72'); if (!imp) return; }
  importW.set([
    { t: 'text', text: 'The project is linked READ-ONLY: Claude reads the code and builds the architecture, logic and file map without changing anything.', size: 21, color: '#9ff3ff' },
    { t: 'text', text: imp.path, mono: true, size: 21, bg: '#0a0e14', mb: 6 },
    { t: 'btns', size: 22, items: [{ id: 'imp:go', label: 'Import this folder' }, { id: 'imp:up', label: 'Up', disabled: !imp.parent }, { id: 'imp:home', label: 'Home' },
      ...imp.drives.map(d => ({ id: 'imp:drive:' + d, label: d })), { id: 'imp:close', label: '✕' }] },
    ...imp.dirs.slice(0, 120).map(d => ({ t: 'text', click: 'imp:dir:' + d, text: '' + d, size: 23, mb: 2 })),
  ]);
  importW.scroll = importW.scrollT = 0;
}

// =====================================================================
// ДЕЙСТВИЯ
// =====================================================================

// ---- Section menus. Every world has its own pop-up menu with the actions of that section only.
// DevOps has the same sections and functions as the PC: Deploy, Secrets, Domain, Containers, Load test, Memory, Tidy (+ Servers, Optimize).
const DV_TABS = [['deploy', 'Deploy'], ['secrets', 'Secrets'], ['domain', 'Domain'], ['monitor', 'Containers'], ['load', 'Tests'], ['memory', 'Memory'], ['tidy', 'Tidy']];
const dv = { tab: localStorage.getItem('vrsb-vr-dvtab') || 'deploy', d: {}, busy: '', err: '', sel: '', svc: '', log: null, ask: '', shown: '', preset: 'light', picks: new Set([0]), mode: '', at: {}, sid: '', scan: null, scanErr: '', vs: null, job: null };
const okc = '#3fb950', warnc = '#e3b341', badc = '#ff7b72', mutc = '#8b949e';
const gbv = b => (b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB');
const mbv = mb => (mb / 1024).toFixed(1) + ' GB';
const safe = (p, d = null) => p.catch(() => d);
const HOST_ST = { new: 'New', checking: 'Checking…', checked: 'Checked', setting_up: 'Setting up…', ready: 'Ready', updating: 'Updating…', error: 'Error' };
const LT_PRESETS = [{ id: 'light', name: 'Light', hint: '5 users · 15 s', users: 5, duration: 15, ramp: 0 }, { id: 'medium', name: 'Medium', hint: '25 users · 30 s', users: 25, duration: 30, ramp: 5 },
  { id: 'heavy', name: 'Heavy', hint: '100 users · 60 s', users: 100, duration: 60, ramp: 10 }, { id: 'spike', name: 'Spike', hint: '200 users · 20 s', users: 200, duration: 20, ramp: 0 }];
const nodePorts = n => (n.live?.published?.length ? n.live.published.map(x => String(x).split('→')[0]) : (n.ports || []).map(String));

const suiteSx = r => (r ? `${r.rows.filter(x => x.ok && !x.skipped).length}/${r.rows.filter(x => !x.skipped).length} ${r.ok ? '✓' : '✗'}` : 'not run');
async function dvFetch(tab = dv.tab) {
  const p = state.project, D = dv.d; if (!p) return;
  const ora = p.meta?.deploy?.oracle; dv.at[tab] = Date.now();
  try {
    if (tab === 'deploy') {
      const [plan, hosts, st] = await Promise.all([safe(C.deployPlan()), safe(C.hosts().then(x => x.hosts || []), []), safe(C.deploySettings())]);
      Object.assign(D, { plan, hosts, st });
      if (ora?.ok && !ora.deleted) { const [app, bk] = await Promise.all([safe(C.appState().then(x => x.services || []), []), safe(C.backupList())]); Object.assign(D, { app, bk }); } else Object.assign(D, { app: null, bk: null });
    } else if (tab === 'secrets') D.secrets = await C.secretsList();
    else if (tab === 'domain') D.domain = await C.domainGet();
    else if (tab === 'monitor') {
      const [stats, arch, st] = await Promise.all([C.serverStats().catch(e => ({ error: e.message })), safe(C.deployArch(1)), safe(C.deploySettings())]);
      Object.assign(D, { stats, arch, st });
    } else if (tab === 'load') {
      const [load, arch] = await Promise.all([safe(C.loadStatus()), D.endpoints ? D.arch : safe(C.deployArch(0))]);
      D.load = load && load.state !== 'idle' ? load : null; if (arch) { D.arch = arch; D.endpoints = arch.endpoints || []; }
    } else if (tab === 'memory') D.mem = await C.memoryGet();
    else if (tab === 'tidy') D.hyg = await C.hygieneGet();
    else if (tab === 'servers') D.hosts = (await C.hosts()).hosts || [];
    else if (tab === 'opt') { D.hosts = (await C.hosts()).hosts || []; if (dv.sid) dv.job = await safe(C.optJob(dv.sid)); }
    dv.err = '';
  } catch (e) { dv.err = e.message; }
  renderDvMenu();
}
async function dvScan(sid) {
  dv.tab = 'opt'; dv.sid = sid; dv.scan = null; dv.scanErr = ''; dv.job = null; dv.vs = null; renderDvMenu();
  try {
    const j = await C.optJob(sid); if (j.status && j.status !== 'none') { dv.job = j; if (j.status === 'running') return renderDvMenu(); }
    dv.scan = await C.optScan(sid); dv.vs = Object.fromEntries(dv.scan.variants.filter(v => v.recommended).map(v => [v.id, true]));
  } catch (e) { dv.scanErr = e.message; }
  renderDvMenu();
}
setInterval(() => {
  if (state.world !== 'devops' || !state.project || document.hidden) return;
  const t = dv.tab, age = Date.now() - (dv.at[t] || 0), L = dv.d.load, fast = (t === 'load' && L?.state === 'running') || (t === 'opt' && dv.job?.status === 'running');
  if (age > (fast ? 1500 : 8000)) dvFetch(t);
}, 1000);

function dvBlocks() {
  const p = state.project, D = dv.d, busy = state.busy, t = dv.tab, B = [];
  B.push({ t: 'btns', size: 21, items: [...DV_TABS.map(([id, n]) => ({ id: 'dv:tab:' + id, label: n, active: t === id })), { id: 'dv:tab:servers', label: 'Servers →', active: t === 'servers' || t === 'opt' }] });
  if (!p) return [...B, { t: 'text', text: 'Open a project first.', color: mutc, size: 22 }];
  if (dv.err) B.push({ t: 'text', text: '' + dv.err, size: 19, color: badc });
  const T = (text, o = {}) => B.push({ t: 'text', text, size: 20, ...o });
  const ora = p.meta?.deploy?.oracle;

  if (t === 'deploy') {
    const ready = (D.hosts || []).filter(h => h.status === 'ready'), O = ready.find(h => h.active) || ready[0] || null;
    const M = ready.length ? C.deployBlock('docker') : 'Set up a server first (Servers →)', plan = D.plan;
    const live = !!(ora?.ok && ora.running !== false && !ora.deleted);
    T(`Project “${p.title || p.id}”${O ? ' → ' + O.name : ''}`, { bold: true, size: 23 });
    if (busy) { T(`${busy.title}…`, { color: warnc }); B.push({ t: 'btns', size: 22, items: [{ id: 'chat:open', label: 'Details' }, { id: 'stop', label: '■ Stop', danger: true }] }); }
    else {
      const label = !ora?.ok || ora.deleted ? 'Deploy (AI)' : plan ? (plan.ai ? 'Update (AI)' : plan.kind === 'none' ? 'Redeploy (script)' : 'Update (script)') : 'Update';
      B.push({ t: 'btns', size: 24, items: [{ id: 'dv:deploy', label, active: true, disabled: !!M }] });
      if (M) T(M, { size: 18, color: warnc });
      const ch = plan?.changes;
      if (ch) { const parts = [ch.code?.length ? `${ch.code.length} code file(s)` : '', ...(ch.servicesAdded || []).map(x => '＋ ' + x), ...(ch.servicesRemoved || []).map(x => '－ ' + x), ...(ch.cardsAdded || []).map(x => '＋ card ' + x)].filter(Boolean); if (parts.length) T('Changes: ' + parts.join('  ·  '), { size: 17, color: '#93a4b8', mono: true }); }
    }
    if (live) T(ora.url, { color: '#8ab4ff', mono: true, size: 19 });
    if (D.app) {
      B.push({ t: 'hdr', text: 'App on the server' });
      B.push({ t: 'btns', size: 20, items: [{ id: 'dv:app:start', label: 'Start', disabled: !!dv.busy }, { id: 'dv:app:stop', label: 'Stop', disabled: !!dv.busy }, { id: 'dv:app:restart', label: 'Restart', disabled: !!dv.busy }, { id: dv.ask === 'del' ? 'dv:del!' : 'dv:del', label: dv.ask === 'del' ? 'Really delete?' : 'Delete from server', danger: dv.ask === 'del', disabled: !!dv.busy }] });
      if (dv.ask === 'del') T('Deletes containers, images, data volumes, uploaded files and the HTTPS address from the server. The project on the PC stays; Deploy puts the app back (with empty data).', { size: 17, color: warnc });
      for (const s of D.app) {
        const up = s.state === 'running', bad = s.health === 'unhealthy' || ['exited', 'dead', 'restarting'].includes(s.state);
        B.push({ t: 'item', title: s.service, sub: s.status || s.state, stripe: bad ? badc : up && s.health !== 'starting' ? okc : warnc, click: 'dv:svc:' + s.service, active: dv.svc === s.service, titleSize: 23, subSize: 17, mb: 4 });
        if (dv.svc === s.service) B.push({ t: 'btns', size: 19, items: [...(!up ? [{ id: 'dv:app:start:' + s.service, label: 'Start' }] : [{ id: 'dv:app:stop:' + s.service, label: 'Stop' }]), { id: 'dv:app:restart:' + s.service, label: 'Restart' }].map(x => ({ ...x, disabled: !!dv.busy })) });
      }
    }
    B.push({ t: 'hdr', text: 'Backups' });
    const bkOn = D.st?.backupBeforeDeploy !== false;
    B.push({ t: 'btns', size: 20, items: [{ id: 'dv:bk:toggle', label: (bkOn ? '☑ ' : '☐ ') + 'Back up before every update' }, { id: 'dv:bk:now', label: dv.busy === 'bk' ? 'Backing up…' : 'Backup now', disabled: !!busy || !!dv.busy || !ora?.ok || !O }] });
    if (D.bk) T(D.bk.backups?.length ? `${D.bk.backups.length} backup(s), newest ${String(D.bk.backups[0].at).replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d).*/, '$1-$2-$3 $4:$5')} UTC` : 'No backups yet', { size: 17, color: mutc });
  } else if (t === 'secrets') {
    const S = D.secrets; if (!S) { T('Loading…', { color: mutc }); return B; }
    const rows = S.secrets || [], needed = rows.filter(r => r.state === 'needed').length;
    T('API keys, tokens and passwords of this app — saved only on this PC, never in Git or in the chat.', { size: 18, color: '#93a4b8' });
    if (S.git?.length) T('Secret files are already in this project’s Git history: ' + S.git.join(', '), { size: 18, color: badc });
    if (needed) T(`${needed} variable(s) are read by the app but still empty.`, { size: 18, color: warnc });
    if (!rows.length) T('No variables yet.', { color: mutc });
    for (const r of rows) {
      B.push({ t: 'item', title: r.name, sub: `${r.source}${dv.shown === r.name && dv.val != null ? '\n' + dv.val : (r.state === 'set' || r.state === 'auto') ? '  ' + (r.hint || '••••') : ''}`, badge: r.state, badgeColor: r.state === 'needed' ? warnc : okc, click: 'dv:sc:' + r.name, active: dv.sel === r.name, mono: true, titleSize: 22, subSize: 17, mb: 4 });
      if (dv.sel === r.name) B.push({ t: 'btns', size: 19, items: [...((r.state === 'set' || r.state === 'auto') ? [{ id: 'dv:sc:show', label: dv.shown === r.name ? 'Hide' : 'Show (8 s)' }] : []), ...(r.sensitive ? [{ id: 'dv:sc:rand', label: 'Random' }] : []), ...(r.canDelete ? [{ id: dv.ask === 'sc' ? 'dv:sc:del!' : 'dv:sc:del', label: dv.ask === 'sc' ? 'Really remove?' : 'Remove', danger: dv.ask === 'sc' }] : [])] });
    }
    T('To type a new value or paste a .env file use the PC (Secrets) — typing is awkward in the headset. A key you say or paste in the chat is saved here automatically.', { size: 17, color: '#6e7f99' });
  } else if (t === 'domain') {
    const d = D.domain; if (!d) { T('Loading…', { color: mutc }); return B; }
    const mode = dv.mode || d.current.mode || d.providers.find(x => !x.signup)?.id || 'sslip';
    T(d.url ? `Now: ${d.url.replace('https://', '')}` : 'No server yet — deploy the app first.', { bold: true, size: 22, color: d.url ? '#8ab4ff' : mutc, mono: true });
    if (!d.ip) T('Make a server active and deploy the app first — the address is attached to the app on the server.', { size: 18, color: warnc });
    for (const pr of d.providers) B.push({ t: 'item', title: (mode === pr.id ? '◉ ' : '○ ') + pr.title, sub: pr.text, badge: pr.free ? 'free' : '', badgeColor: okc, click: 'dv:dom:mode:' + pr.id, active: mode === pr.id, titleSize: 22, subSize: 17, mb: 5 });
    const needTyping = mode === 'own' || mode === 'duckdns', name = d.current.name || d.suggest || '';
    if (needTyping) T('This option needs a name or token typed in — do it once on the PC (DevOps → Domain).', { size: 18, color: warnc });
    else T(`Address: https://${name || 'myapp'}.${(d.ip || 'IP').replace(/\./g, '-')}.${d.providers.find(x => x.id === mode)?.suffix || ''}`, { size: 18, mono: true, color: '#93a4b8' });
    B.push({ t: 'btns', size: 21, items: [{ id: 'dv:dom:apply', label: dv.busy === 'dom' ? 'Switching…' : 'Use this address', active: true, disabled: needTyping || !d.ip || !name || !!dv.busy }, ...(d.current.host ? [{ id: 'dv:dom:reset', label: 'Back to default', disabled: !!dv.busy }] : [])] });
    T('HTTPS is set up automatically (a free certificate). The old address stops working.', { size: 17, color: '#6e7f99' });
  } else if (t === 'monitor') {
    const s = D.stats, A = D.arch;
    B.push({ t: 'btns', size: 20, items: [{ id: 'dv:mon:refresh', label: 'Refresh' }, { id: dv.ask === 'clean' ? 'dv:mon:clean!' : 'dv:mon:clean', label: dv.ask === 'clean' ? 'Free up now' : 'Free up space', danger: dv.ask === 'clean' }, { id: 'dv:mon:alert', label: (D.st?.alerts !== false ? '☑ ' : '☐ ') + 'Alert me' }, ...(A?.nodes?.length ? [{ id: 'dv:mon:sync', label: 'Sync cards' }] : [])] });
    if (dv.ask === 'clean') T(dv.clean ? (dv.clean.images?.length ? `Removes ${dv.clean.images.length} unused Docker image(s), about ${gbv(dv.clean.total)}. Data, databases and the previous version of every app are kept.` : 'No unused images — nothing to remove.') : 'Looking for unused images…', { size: 18, color: warnc });
    if (s?.error && !/No server is selected/i.test(s.error)) T('' + s.error, { size: 18, color: badc });
    if (s?.error && /No server is selected/i.test(s.error)) T('No server is selected — set one active in Servers.', { size: 19, color: warnc });
    if (s && !s.error) {
      const m = s.mem, dk = s.disk, sw = s.swap, pc = x => Math.round(x.used / x.total * 100);
      B.push({ t: 'kv', rows: [['CPU', s.cpuPct != null ? s.cpuPct + ' %' : '—', s.cpuPct >= 90 ? badc : undefined], ...(m ? [['Memory', `${gbv(m.used)} of ${gbv(m.total)} (${pc(m)}%)`, pc(m) >= 90 ? badc : pc(m) >= 70 ? warnc : undefined]] : []), ...(dk ? [['Disk', `${gbv(dk.used)} of ${gbv(dk.total)} (${pc(dk)}%)`, pc(dk) >= 90 ? badc : pc(dk) >= 70 ? warnc : undefined]] : []), ...(sw && sw.total > 0 ? [['Swap', `${gbv(sw.used)} of ${gbv(sw.total)}`]] : []), ...(s.load ? [['Load', `${s.load.join(' · ')} on ${s.cpus} vCPU`]] : [])] });
      if (s.docker?.length) T('Docker: ' + s.docker.map(x => `${x.type} ${x.size}`).join(' · '), { size: 16, color: mutc });
    }
    if (!A) T('Reading containers…', { color: mutc });
    else if (!A.nodes?.length) T('No containers yet — deploy the app first.', { color: mutc });
    else {
      B.push({ t: 'hdr', text: 'What runs where' });
      for (const n of A.nodes) {
        const l = n.live, cls = !l ? 'idle' : l.state === 'running' ? (l.health === 'unhealthy' ? 'bad' : l.health === 'starting' ? 'warn' : 'ok') : l.state === 'missing' ? 'bad' : l.state === 'restarting' ? 'warn' : 'off';
        const ports = [...new Set(nodePorts(n))];
        B.push({ t: 'item', title: n.label || n.id, sub: `${n.kind || ''} · ${l?.status || (n.planned ? 'planned' : 'not running')}${ports.length ? ' · :' + ports.join(' :') : ' · internal'}`, stripe: { ok: okc, warn: warnc, bad: badc, off: '#636366', idle: '#636366' }[cls], click: 'dv:mon:' + n.id, active: dv.sel === n.id, titleSize: 22, subSize: 17, mb: 4 });
        if (dv.sel === n.id) {
          const f = []; if (l?.cpu) f.push('CPU ' + l.cpu); if (l?.mem) f.push('memory ' + String(l.mem).split('/')[0].trim()); if (n.image) f.push(String(n.image).replace('build: ', '')); if (n.volumes?.length) f.push('data: ' + n.volumes.join(', '));
          if (f.length) T(f.join(' · '), { size: 16, color: '#93a4b8', mono: true });
          B.push({ t: 'btns', size: 19, items: ['start', 'stop', 'restart'].map(a => ({ id: 'dv:mon:act:' + a, label: dv.busy === a ? '…' : a[0].toUpperCase() + a.slice(1), disabled: !!dv.busy })).concat([{ id: 'dv:mon:logs', label: dv.log == null ? 'Logs' : 'Refresh logs' }]) });
          if (dv.log != null) T(String(dv.log).split('\n').slice(-18).join('\n'), { size: 14, mono: true, color: '#c9d1d9', bg: '#0b0f17' });
        }
      }
    }
  } else if (t === 'load') {
    const r = D.load, running = r?.state === 'running', eps = (D.endpoints || []).slice(0, 8);
    { const sd = p.meta?.deploy || {}, su = sd.suite || {}, ls = sd.lastSuite;
      T(su.count ? `Saved tests: ${su.count} · this PC: ${suiteSx(sd.suiteRuns?.local)} · server: ${suiteSx(sd.suiteRuns?.public)}` + (su.coverage ? ` · endpoints ${su.coverage.covered}/${su.coverage.total}` : '') : 'No saved tests yet — Claude writes them once, then one button runs them.', { size: 18, color: ls ? (ls.ok ? okc : badc) : '#93a4b8' });
      B.push({ t: 'btns', size: 21, items: [{ id: 'dv:tests:run', label: 'Run tests', disabled: !su.count || !!busy }, { id: 'tests:write', label: su.count ? 'Rewrite (AI)' : 'Write tests (AI)', disabled: !!busy }] });
      (ls?.rows || []).filter(x => !x.ok).slice(0, 4).forEach(x => T('✗ ' + x.name + ': ' + String(x.detail).split('\n')[0].slice(0, 90), { size: 16, color: badc })); }
    T('Many requests from this PC to the app’s public address — speed, errors and server load.', { size: 18, color: '#93a4b8' });
    B.push({ t: 'btns', size: 21, items: LT_PRESETS.map(x => ({ id: 'dv:lt:p:' + x.id, label: x.name, active: dv.preset === x.id, disabled: running })) });
    T(LT_PRESETS.find(x => x.id === dv.preset)?.hint || '', { size: 17, color: mutc });
    B.push({ t: 'hdr', text: 'What to request' });
    B.push({ t: 'item', title: (dv.picks.has(0) ? '☑ ' : '☐ ') + 'GET /', sub: 'the main page', click: 'dv:lt:pick:0', active: dv.picks.has(0), titleSize: 21, subSize: 16, mb: 3 });
    eps.forEach((e, i) => B.push({ t: 'item', title: (dv.picks.has(i + 1) ? '☑ ' : '☐ ') + `${e.method} ${e.path}`, click: 'dv:lt:pick:' + (i + 1), active: dv.picks.has(i + 1), titleSize: 21, mb: 3, mono: true }));
    B.push({ t: 'btns', size: 24, items: running ? [{ id: 'dv:lt:stop', label: 'Stop test', danger: true }] : [{ id: 'dv:lt:start', label: dv.busy === 'lt' ? 'Starting…' : 'Start the test', active: true, disabled: !!dv.busy || !dv.picks.size }] });
    if (r) {
      const ms = n => (n >= 1000 ? (n / 1000).toFixed(2) + ' s' : (n >= 100 ? Math.round(n) : (+n).toFixed(1)) + ' ms');
      B.push({ t: 'hdr', text: running ? `Running · ${Math.round(r.elapsed)} of ${r.cfg?.duration} s` : 'Result' });
      if (r.total != null) B.push({ t: 'kv', rows: [['Requests / s', `${Math.round(r.rps)}  (avg ${r.rpsAvg}, peak ${r.rpsPeak})`], ['Requests', `${r.total}  ·  ${r.failed} failed`], ['Errors', r.errPct + ' %', r.errPct >= 5 ? badc : r.errPct >= 1 ? warnc : okc], ...(r.lat ? [['Response avg', ms(r.lat.avg)], ['p50 / p95 / p99', `${ms(r.lat.p50)} / ${ms(r.lat.p95)} / ${ms(r.lat.p99)}`, r.lat.p95 > 1500 ? warnc : undefined]] : [])] });
      const codes = Object.entries(r.status || {}).sort((a, b) => b[1] - a[1]).slice(0, 6); if (codes.length) T('Status codes: ' + codes.map(([k, v]) => `${k}×${v}`).join('  '), { size: 17, mono: true, color: '#93a4b8' });
      const errs = Object.entries(r.errors || {}).sort((a, b) => b[1] - a[1]).slice(0, 4); if (errs.length) T('Errors: ' + errs.map(([k, v]) => `${k}×${v}`).join('  '), { size: 17, mono: true, color: badc });
      if (!running && r.total > 0) T(r.errPct >= 20 ? 'Many requests failed — the site is overloaded or a request is wrong.' : r.errPct >= 1 ? 'Some requests failed — look at the error types.' : r.lat?.p95 > 1500 ? 'It works, but the slowest requests are slow.' : 'Looks healthy at this load.', { size: 19, bold: true, color: r.errPct >= 1 ? warnc : okc });
    }
  } else if (t === 'memory') {
    const m = D.mem; if (!m) { T('Loading…', { color: mutc }); return B; }
    T('Claude reads this file at the start of every task, so decisions are not forgotten between chats. Say “запомни …” (or “remember …”) to add a line.', { size: 18, color: '#93a4b8' });
    B.push({ t: 'btns', size: 22, items: [{ id: 'rec', label: C.recording() ? 'Send' : 'Talk', danger: C.recording() }, { id: 'dv:mem:reload', label: 'Reload' }] });
    T(m.text || '(empty)', { size: 17, mono: true, bg: '#0b0f17', color: '#c9d1d9' });
    T(m.path || '', { size: 15, color: '#6e7f99', mono: true });
  } else if (t === 'tidy') {
    const h = D.hyg; if (!h) { T('Loading…', { color: mutc }); return B; }
    const items = h.items || [], v = h.verdicts || {}, sure = items.filter(f => (v[f.id] || {}).verdict === 'remove');
    T(h.at ? 'checked ' + new Date(h.at * 1000).toLocaleString() : 'not checked yet', { size: 17, color: mutc });
    T('Leftovers after tasks (temp and backup files, empty folders, unused secrets). Nothing is removed without your tap.', { size: 18, color: '#93a4b8' });
    if ((h.removed || []).length) T('Removed automatically: ' + h.removed.join('; '), { size: 16, color: mutc });
    if (!items.length) T('Nothing left over ✓', { bold: true, color: okc });
    for (const f of items) {
      const a = v[f.id];
      B.push({ t: 'item', title: f.title, sub: f.detail + (a ? `\nAI: ${a.verdict === 'remove' ? 'looks like a leftover' : 'probably kept on purpose'} — ${a.why}` : ''), stripe: a?.verdict === 'remove' ? warnc : undefined, click: 'dv:ty:' + f.id, active: dv.sel === f.id, titleSize: 21, subSize: 16, mb: 4 });
      if (dv.sel === f.id) B.push({ t: 'btns', size: 19, items: [{ id: 'dv:ty:keep', label: 'Keep', disabled: !!dv.busy }, { id: 'dv:ty:fix', label: 'Remove', disabled: !!dv.busy }] });
    }
    B.push({ t: 'btns', size: 21, items: [...(sure.length ? [{ id: 'dv:ty:all', label: `Remove all AI marked (${sure.length})`, disabled: !!dv.busy }] : []), { id: 'dv:ty:scan', label: dv.busy === 'scan' ? 'Checking…' : 'Check now', active: true, disabled: !!dv.busy }] });
  } else if (t === 'servers') {
    const hs = D.hosts; if (!hs) { T('Loading servers…', { color: mutc }); return B; }
    B.push({ t: 'btns', size: 21, items: [{ id: 'dv:tab:opt', label: 'Optimize a server' }, { id: 'dv:srv:reload', label: 'Refresh' }] });
    if (!hs.length) T('No servers yet. Adding a server needs typing (address, login, key) — do it once on the PC: Servers → Add server. After that you can pick it here in VR.', { size: 19, color: warnc });
    for (const h of hs) {
      const bad = (h.report || []).some(x => x.level === 'bad');
      B.push({ t: 'item', title: h.name + (h.active ? '  · ACTIVE' : ''), sub: `${h.deployUser || h.user}@${h.host}:${h.port}${h.error ? '\n' + h.error : ''}`, badge: HOST_ST[h.status] || h.status, badgeColor: h.status === 'ready' ? okc : h.status === 'error' ? badc : warnc, active: h.active, titleSize: 23, subSize: 17, mb: 4 });
      const it = [];
      if (!h.trusted) T('Confirm the fingerprint on the PC first (Servers → “Yes, this is my server”).', { size: 17, color: warnc });
      else {
        if (h.status === 'ready' && !h.active) it.push({ id: 'dv:srv:act:' + h.id, label: 'Make active' });
        if (['new', 'error', 'checked', 'ready'].includes(h.status) && !(h.authMode === 'password' && !h.keyReady && h.status === 'new')) it.push({ id: 'dv:srv:chk:' + h.id, label: 'Check' });
        if (['checked', 'error'].includes(h.status) && h.report && !bad) it.push({ id: 'dv:srv:set:' + h.id, label: 'Set up' });
        if (h.status === 'ready') it.push({ id: 'dv:opt:' + h.id, label: 'Optimize…' });
      }
      if (it.length) B.push({ t: 'btns', size: 20, items: it.map(x => ({ ...x, disabled: !!dv.busy })) });
      for (const r of h.report || []) T(`${r.level === 'ok' ? '✓' : r.level === 'warn' ? '!' : '✗'} ${r.title}: ${r.detail || ''}`, { size: 15, mono: true, color: r.level === 'ok' ? '#7ee787' : r.level === 'warn' ? warnc : badc, mb: 2 });
      B.push({ t: 'gap', h: 8 });
    }
  } else if (t === 'opt') {
    const hs = D.hosts || [];
    B.push({ t: 'btns', size: 21, items: [{ id: 'dv:tab:servers', label: '← Servers' }, ...hs.filter(h => h.status === 'ready').map(h => ({ id: 'dv:opt:' + h.id, label: h.name, active: h.id === dv.sid }))] });
    T('One shared database and cache for all apps on a server (saves memory).', { size: 18, color: '#93a4b8' });
    const h = hs.find(x => x.id === dv.sid), j = dv.job, sc = dv.scan;
    if (dv.scanErr) { T('Could not read the server: ' + dv.scanErr, { color: badc }); B.push({ t: 'btns', size: 21, items: [{ id: 'dv:opt:' + dv.sid, label: 'Try again' }] }); }
    else if (j && j.status !== 'none' && (j.status === 'running' || !sc)) {
      B.push({ t: 'hdr', text: j.status === 'running' ? 'Optimizing…' : j.status === 'done' ? 'Finished' : 'Stopped with an error' });
      if (j.error) T(j.error, { size: 18, color: badc });
      const ic = { wait: '○', run: '◔', ok: '✓', bad: '✗', skip: '–' };
      for (const st of j.steps || []) T(`${ic[st.state] || '○'} ${st.title}${st.detail ? ' — ' + String(st.detail).split('\n')[0].slice(0, 110) : ''}`, { size: 17, color: st.state === 'bad' ? badc : st.state === 'ok' ? '#7ee787' : '#c9d1d9', mb: 3 });
      B.push({ t: 'btns', size: 21, items: j.status === 'running' ? [{ id: 'dv:opt:stop', label: 'Stop', danger: true }] : [{ id: 'dv:opt:' + dv.sid, label: 'Scan again' }] });
    } else if (dv.sid && !sc) T('Reading the server… nothing is changed.', { color: mutc });
    else if (sc) {
      const tt = sc.totals, chosen = sc.variants.filter(v => dv.vs?.[v.id]);
      B.push({ t: 'kv', rows: [['Memory', `${mbv(tt.memUsed)} of ${mbv(tt.memTotal)}`], ['Disk', `${mbv(tt.diskUsed)} of ${mbv(tt.diskTotal)}`], ['Immersa apps', String(sc.apps.length)]] });
      if (h && !h.active) T('This server is not active yet — make it active on the Servers tab first.', { size: 18, color: warnc });
      for (const v of sc.variants) B.push({ t: 'item', title: (dv.vs?.[v.id] ? '☑ ' : '☐ ') + v.title, sub: v.text + (v.savesMb > 0 ? `\nsaves ≈ ${mbv(v.savesMb)}` : ''), badge: v.recommended ? 'recommended' : v.running ? 'running' : '', badgeColor: okc, click: 'dv:var:' + v.id, active: !!dv.vs?.[v.id], subSize: 17, titleSize: 22, mb: 5 });
      for (const n of sc.notes || []) T(n, { size: 16, color: '#93a4b8' });
      T('Claude may change every app that is not blocked. A backup is taken first; old data is not deleted.', { size: 16, color: '#6e7f99' });
      B.push({ t: 'btns', size: 22, items: [{ id: 'dv:opt:go', label: chosen.length ? `Start (${chosen.length})` : 'Nothing selected', active: true, disabled: !chosen.length || !h?.active || !!dv.busy }, { id: 'dv:opt:' + dv.sid, label: 'Scan again' }] });
    }
  }
  return B;
}
function renderDvMenu() { if (state.world === 'devops') W3?.devops.rebuild(); devopsM.set(dvBlocks()); const h = (dv.d.hosts || []).find(x => x.active); devopsM.badge = dv.tab === 'servers' || dv.tab === 'opt' ? (h?.name || '') : ''; devopsM.badgeColor = '#238636'; }

async function dvRun(key, fn) { dv.busy = key; renderDvMenu(); try { return await fn(); } catch (e) { setStatus(e.message, badc); } finally { dv.busy = ''; await dvFetch(); } }
async function dvHandle(id) {
  const D = dv.d, a = id.slice(3);
  if (a.startsWith('tab:')) { dv.tab = a.slice(4); dv.ask = ''; dv.sel = ''; dv.log = null; if (!['servers', 'opt'].includes(dv.tab)) try { localStorage.setItem('vrsb-vr-dvtab', dv.tab); } catch { /* ignore */ } renderDvMenu(); devopsM.scroll = devopsM.scrollT = 0; await dvFetch(dv.tab); if (dv.tab === 'opt' && !dv.sid) { const r = (D.hosts || []).find(x => x.active && x.status === 'ready') || (D.hosts || []).find(x => x.status === 'ready'); if (r) dvScan(r.id); } return; }
  if (a === 'deploy') {
    const ready = (D.hosts || []).filter(h => h.status === 'ready'), O = ready.find(h => h.active) || ready[0];
    if (!O) return;
    if (!O.active) await C.hostActivate(O.id);
    await C.runOracle(); C.setChatOpen(true); setStatus(`Deploying to ${O.name}: build, start, test, publish.`, okc); return dvFetch('deploy');
  }
  if (a === 'tests:run') { await C.runSuite('auto'); C.setChatOpen(true); return setStatus('Running the saved tests on the live site (no Claude, no tokens)…', okc); }
  if (a.startsWith('svc:')) { dv.svc = dv.svc === a.slice(4) ? '' : a.slice(4); return renderDvMenu(); }
  if (a.startsWith('app:')) { const [, act, svc] = a.split(':'); return dvRun(act, async () => { const r = await C.appAction(act, svc || ''); setStatus(r.message, okc); }); }
  if (a === 'del') { dv.ask = 'del'; return renderDvMenu(); }
  if (a === 'del!') { dv.ask = ''; return dvRun('del', async () => { const r = await C.cleanup('oracle', 'delete'); setStatus(r.message || 'Deleted from the server', '#4c8dff'); }); }
  if (a === 'bk:toggle') { const on = !(D.st?.backupBeforeDeploy !== false); D.st = { ...(D.st || {}), backupBeforeDeploy: on }; renderDvMenu(); return C.setDeploySettings({ backupBeforeDeploy: on }).catch(e => setStatus(e.message, badc)); }
  if (a === 'bk:now') return dvRun('bk', async () => { const r = await C.backupNow(); setStatus(r.message, okc); });
  // secrets
  if (a === 'sc:show') { const n = dv.sel; if (dv.shown === n) { dv.shown = ''; return renderDvMenu(); } const r = await C.secretReveal(n); dv.shown = n; dv.val = r.value || '(empty)'; renderDvMenu(); setTimeout(() => { if (dv.shown === n) { dv.shown = ''; dv.val = null; renderDvMenu(); } }, 8000); return; }
  if (a === 'sc:rand') return dvRun('sc', async () => { await C.secretGenerate(dv.sel); setStatus(dv.sel + ' regenerated — the site gets it with the next update', okc); });
  if (a === 'sc:del') { dv.ask = 'sc'; return renderDvMenu(); }
  if (a === 'sc:del!') { dv.ask = ''; const n = dv.sel; dv.sel = ''; return dvRun('sc', async () => { await C.secretDelete(n); setStatus(n + ' removed', okc); }); }
  if (a.startsWith('sc:')) { const n = a.slice(3); dv.sel = dv.sel === n ? '' : n; dv.ask = ''; dv.shown = ''; return renderDvMenu(); }
  // domain
  if (a.startsWith('dom:mode:')) { dv.mode = a.slice(9); return renderDvMenu(); }
  if (a === 'dom:apply') { const d = D.domain, mode = dv.mode || d.current.mode || 'sslip'; return dvRun('dom', async () => { const r = await C.domainSet({ mode, name: d.current.name || d.suggest || '', token: '' }); setStatus(`${r.url}\n${r.note}`, r.ok ? okc : warnc); }); }
  if (a === 'dom:reset') return dvRun('dom', async () => { await C.domainReset(); setStatus('Back to the default address', mutc); });
  // containers
  if (a === 'mon:refresh') { setStatus('Reading the server…', '#5ee7ff'); return dvFetch('monitor'); }
  if (a === 'mon:alert') { const on = !(D.st?.alerts !== false); D.st = { ...(D.st || {}), alerts: on }; renderDvMenu(); return C.setDeploySettings({ alerts: on }).catch(e => setStatus(e.message, badc)); }
  if (a === 'mon:sync') return dvRun('sync', async () => { await C.archSync(); setStatus('Cards added for every container', okc); });
  if (a === 'mon:clean') { dv.ask = 'clean'; dv.clean = null; renderDvMenu(); try { dv.clean = await C.serverCleanup(true); } catch (e) { dv.ask = ''; setStatus(e.message, badc); } return renderDvMenu(); }
  if (a === 'mon:clean!') { dv.ask = ''; return dvRun('clean', async () => { const r = await C.serverCleanup(false); setStatus(`Space freed${r.disk ? `. Disk: ${gbv(r.disk.used)} of ${gbv(r.disk.total)}` : ''}`, okc); }); }
  if (a === 'mon:logs') return dvRun('logs', async () => { const r = await C.deployLogs(dv.sel, 150); dv.log = r.log || '(empty)'; });
  if (a.startsWith('mon:act:')) { const act = a.slice(8); return dvRun(act, async () => { const r = await C.appAction(act, dv.sel); setStatus(r.message, okc); }); }
  if (a.startsWith('mon:')) { const n = a.slice(4); dv.sel = dv.sel === n ? '' : n; dv.log = null; return renderDvMenu(); }
  // load test
  if (a.startsWith('lt:p:')) { dv.preset = a.slice(5); return renderDvMenu(); }
  if (a.startsWith('lt:pick:')) { const i = +a.slice(8); dv.picks.has(i) ? dv.picks.delete(i) : dv.picks.add(i); return renderDvMenu(); }
  if (a === 'lt:stop') return dvRun('lt', async () => { D.load = await C.loadStop(); });
  if (a === 'lt:start') {
    const P = LT_PRESETS.find(x => x.id === dv.preset), eps = D.endpoints || [];
    const targets = [...dv.picks].sort((x, y) => x - y).map(i => i === 0 ? { method: 'GET', path: '/' } : eps[i - 1] && { method: eps[i - 1].method, path: eps[i - 1].path }).filter(Boolean);
    return dvRun('lt', async () => { D.load = await C.loadStart({ targets, headers: {}, users: P.users, duration: P.duration, ramp: P.ramp, rps: 0, timeout: 10, stopErr: 50 }); });
  }
  if (a === 'mem:reload') return dvFetch('memory');
  // tidy
  if (a === 'ty:scan') return dvRun('scan', async () => { D.hyg = await C.hygieneScan(); });
  if (a === 'ty:keep') return dvRun('ty', async () => { D.hyg = await C.hygieneKeep([dv.sel]); dv.sel = ''; });
  if (a === 'ty:fix') return dvRun('ty', async () => { D.hyg = await C.hygieneFix([dv.sel]); dv.sel = ''; });
  if (a === 'ty:all') return dvRun('ty', async () => { const v = D.hyg.verdicts || {}; D.hyg = await C.hygieneFix((D.hyg.items || []).filter(f => (v[f.id] || {}).verdict === 'remove').map(f => f.id)); });
  if (a.startsWith('ty:')) { const n = a.slice(3); dv.sel = dv.sel === n ? '' : n; return renderDvMenu(); }
  // servers and optimize
  if (a === 'srv:reload') return dvFetch('servers');
  if (a.startsWith('srv:sel:')) { const n = a.slice(8); dv.sel = dv.sel === n ? '' : n; return renderDvMenu(); }
  const m = a.match(/^srv:(act|chk|set):(.+)$/);
  if (m) { const [, op, hid] = m; return dvRun(op, async () => { if (op === 'act') { await C.hostActivate(hid); setStatus('Server is now active', okc); } else if (op === 'chk') { setStatus('Reading the server… nothing is changed.', '#5ee7ff'); await C.hostCheck(hid, ''); } else { await C.hostSetup(hid); setStatus('Setting up the server — this takes a few minutes.', '#5ee7ff'); } }); }
  if (a === 'opt:stop') { await C.optStop(dv.sid); return setStatus('Stopping after the current step…', warnc); }
  if (a === 'opt:go') {
    const chosen = dv.scan.variants.filter(v => dv.vs?.[v.id]), touched = {};
    for (const v of chosen) for (const p of v.projects) if (!p.blocked) (touched[p.pid] = touched[p.pid] || []).push(v.id);
    return dvRun('opt', async () => { await C.optApply(dv.sid, { variants: chosen.map(v => v.id), projects: touched }); dv.job = await C.optJob(dv.sid); setStatus('Optimization started.', okc); });
  }
  if (a.startsWith('opt:')) { dv.tab = 'opt'; return dvScan(a.slice(4)); }
  if (a.startsWith('var:')) { const k = a.slice(4); dv.vs = { ...(dv.vs || {}), [k]: !dv.vs?.[k] }; return renderDvMenu(); }
}


// ---- the DevOps world: the selected section is drawn as a wall of 3D tiles (like the architecture), not a flat window
function dvScene() {
  const p = state.project, D = dv.d, busy = state.busy, t = dv.tab, T = [], E = [];
  const C0 = { blue: '#4c9aff', green: '#3ecf8e', amber: '#e0a030', red: '#ff6b6b', violet: '#a78bfa', grey: '#5b6b80', cyan: '#5ee7ff', gold: '#e6c34a' };
  const P = (key, col, row, w, h, o = {}) => T.push({ kind: 'pane', key, col, row, w, h, ...o });
  let r = 0, c = 0;
  const band = h => { const y = r; r += h + 0.2; return y; };
  const BTN = (key, col, row, w, title, role, click, o = {}) => T.push({ kind: 'btn', key, col, row, w, h: 0.55, title, role, click: click || '', ...o });
  // a toolbar: buttons laid out left to right on one band
  const bar = items => { let x = 0, row = band(0.55); for (const it of items) { const w = it.w || 2; if (x + w > 8.001) { x = 0; row = band(0.55); } BTN(it.key, x, row, w, it.title, it.role || 'neutral', it.disabled ? '' : it.click, { disabled: !!it.disabled, active: !!it.active }); x += w + 0.1; } };
  const tabs = [...DV_TABS, ['servers', 'Servers']];
  tabs.forEach(([id, n], i) => { const on = t === id || (id === 'servers' && t === 'opt'); BTN('tab:' + id, i, 0, 1, n, on ? 'primary' : 'neutral', 'dv:tab:' + id, { active: on, rail: true }); });
  r = 0.78;
  if (!p) { P('none', 2, band(1), 4, 1, { label: 'DevOps', title: 'Open a project first', color: C0.grey }); return { cols: 8, tiles: T, edges: E }; }
  if (dv.err) P('err', 0, band(0.7), 8, 0.7, { label: 'Problem', text: dv.err, color: C0.red });
  const loading = key => { P(key, 2.5, band(1), 3, 1, { title: 'Loading…', color: C0.grey }); return { cols: 8, tiles: T, edges: E }; };
  const ora = p.meta?.deploy?.oracle, ms = n => (n >= 1000 ? (n / 1000).toFixed(2) + ' s' : (n >= 100 ? Math.round(n) : (+n).toFixed(1)) + ' ms');
  const pct = x => Math.round(x.used / x.total * 100), tone = v => v >= 90 ? C0.red : v >= 70 ? C0.amber : C0.green;
  const lb = (a, n) => a.slice(0, n);

  if (t === 'deploy') {
    const ready = (D.hosts || []).filter(h => h.status === 'ready'), O = ready.find(h => h.active) || ready[0] || null;
    const M = ready.length ? C.deployBlock('docker') : 'Set up a server first (Servers)', plan = D.plan, ch = plan?.changes;
    const live = !!(ora?.ok && ora.running !== false && !ora.deleted), bkOn = D.st?.backupBeforeDeploy !== false;
    const label = !ora?.ok || ora.deleted ? 'Deploy (AI)' : plan ? (plan.ai ? 'Update (AI)' : plan.kind === 'none' ? 'Redeploy (script)' : 'Update (script)') : 'Update';
    const parts = ch ? [ch.code?.length ? `${ch.code.length} code file(s)` : '', ...(ch.servicesAdded || []).map(x => '＋ ' + x), ...(ch.servicesRemoved || []).map(x => '－ ' + x)].filter(Boolean) : [];
    const a = band(1.7);
    P('dp', 0, a, 5, 1.7, { label: 'Deploy', title: p.title || p.id, text: busy ? busy.title + '…' : O ? 'to ' + O.name : 'no server yet', sub: M && !busy ? M : parts.join('   '), color: busy ? C0.amber : C0.blue });
    P('live', 5, a, 3, 0.85, { label: live ? 'Live now' : 'Address', title: ora?.url ? String(ora.url).replace('https://', '') : 'not deployed yet', mono: true, titleSize: 30, color: live ? C0.green : C0.grey });
    P('bk', 5, a + 0.85, 3, 0.85, { label: 'Backups', text: D.bk ? (D.bk.backups?.length ? `${D.bk.backups.length} saved, newest ${String(D.bk.backups[0].at).replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d).*/, '$1-$2-$3 $4:$5')}` : 'none yet') : '', color: C0.violet });
    bar([busy ? { key: 'go', title: 'Stop', role: 'danger', click: 'stop', w: 2 } : { key: 'go', title: label, role: 'primary', click: 'dv:deploy', w: 2.4, disabled: !!M },
      { key: 'bkn', title: dv.busy === 'bk' ? 'Backing up…' : 'Back up now', role: 'neutral', click: 'dv:bk:now', w: 2, disabled: !!(busy || dv.busy || !ora?.ok || !O) },
      { key: 'bkt', title: (bkOn ? '☑' : '☐') + ' Back up before updates', role: 'neutral', click: 'dv:bk:toggle', w: 3.3 }]);
    if (D.app) {
      bar([{ key: 'as', title: 'Start app', role: 'ok', click: 'dv:app:start', w: 1.6, disabled: !!dv.busy }, { key: 'ap', title: 'Stop app', role: 'warn', click: 'dv:app:stop', w: 1.6, disabled: !!dv.busy }, { key: 'ar', title: 'Restart app', role: 'neutral', click: 'dv:app:restart', w: 1.9, disabled: !!dv.busy },
        { key: 'ad', title: dv.ask === 'del' ? 'Tap again: delete' : 'Delete from server', role: 'danger', click: dv.ask === 'del' ? 'dv:del!' : 'dv:del', w: 2.4, disabled: !!dv.busy }]);
      const svcs = D.app.slice(0, 8), a2 = band(Math.ceil(svcs.length / 4) * 1.0 - 0.1 || 0.1);
      svcs.forEach((s, i) => { const up = s.state === 'running', bad = s.health === 'unhealthy' || ['exited', 'dead', 'restarting'].includes(s.state);
        P('svc:' + s.service, (i % 4) * 2, a2 + Math.floor(i / 4) * 1.0, 1.9, 0.9, { label: bad ? 'stopped' : up ? 'running' : 'starting', title: s.service, sub: s.status || s.state, color: bad ? C0.red : up && s.health !== 'starting' ? C0.green : C0.amber, active: dv.svc === s.service, click: 'dv:svc:' + s.service }); });
      if (dv.svc) { const s = D.app.find(x => x.service === dv.svc), up = s?.state === 'running'; bar([{ key: 'sa1', title: (up ? 'Stop ' : 'Start ') + dv.svc, role: up ? 'warn' : 'ok', click: `dv:app:${up ? 'stop' : 'start'}:${dv.svc}`, w: 2.6, disabled: !!dv.busy }, { key: 'sa2', title: 'Restart ' + dv.svc, role: 'neutral', click: 'dv:app:restart:' + dv.svc, w: 2.6, disabled: !!dv.busy }]); }
    }
  } else if (t === 'secrets') {
    const S = D.secrets; if (!S) return loading('ld');
    const rows = S.secrets || [], a = band(0.95);
    P('sh', 0, a, S.git?.length ? 5 : 8, 0.95, { label: 'Secrets', text: 'Keys, tokens and passwords of this app. They stay on this PC.', sub: 'Type a new value on the PC (DevOps → Secrets).', color: C0.violet });
    if (S.git?.length) P('sg', 5, a, 3, 0.95, { label: 'Warning', text: 'Already in Git history: ' + S.git.join(', '), color: C0.red });
    if (!rows.length) P('se', 0, band(0.9), 4, 0.9, { label: 'Empty', text: 'No variables yet.', color: C0.grey });
    const shown = rows.slice(0, 16), a2 = band(Math.ceil(shown.length / 4) * 1.0 - 0.1 || 0.1);
    shown.forEach((q, i) => P('sc:' + q.name, (i % 4) * 2, a2 + Math.floor(i / 4) * 1.0, 1.9, 0.9, { label: q.source, title: q.name, titleSize: 28, mono: true, sub: dv.shown === q.name && dv.val != null ? dv.val : (q.state === 'set' || q.state === 'auto') ? (q.hint || '••••') : 'still empty', badge: q.state === 'needed' ? 'needed' : '', badgeColor: C0.amber, color: q.state === 'needed' ? C0.amber : C0.green, active: dv.sel === q.name, click: 'dv:sc:' + q.name }));
    if (rows.length > 16) P('smore', 0, band(0.6), 8, 0.6, { text: `+ ${rows.length - 16} more on the PC`, color: C0.grey });
    const q = rows.find(x => x.name === dv.sel);
    if (q) bar([...((q.state === 'set' || q.state === 'auto') ? [{ key: 'sa1', title: dv.shown === q.name ? 'Hide value' : 'Show value (8 s)', role: 'neutral', click: 'dv:sc:show', w: 2.8 }] : []), ...(q.sensitive ? [{ key: 'sa2', title: 'Make random', role: 'warn', click: 'dv:sc:rand', w: 2.4 }] : []), ...(q.canDelete ? [{ key: 'sa3', title: dv.ask === 'sc' ? 'Tap again: remove' : 'Remove', role: 'danger', click: dv.ask === 'sc' ? 'dv:sc:del!' : 'dv:sc:del', w: 2.6 }] : [])]);
  } else if (t === 'domain') {
    const d = D.domain; if (!d) return loading('ld');
    const mode = dv.mode || d.current.mode || d.providers.find(x => !x.signup)?.id || 'sslip', needTyping = mode === 'own' || mode === 'duckdns', name = d.current.name || d.suggest || '';
    const a = band(Math.max(1.7, d.providers.length * 0.9));
    P('dnow', 0, a, 5, 1.7, { label: 'The address people open', title: d.url ? d.url.replace('https://', '') : 'no server yet', titleSize: 36, mono: true, text: !d.ip ? 'Make a server active and deploy the app first.' : d.current.host ? 'custom (' + d.current.mode + ')' : 'default address', sub: needTyping ? 'This option needs a name or token — set it on the PC.' : 'HTTPS is set up automatically.', color: d.url ? C0.blue : C0.grey });
    d.providers.slice(0, 4).forEach((pr, i) => P('dm:' + pr.id, 5, a + i * 0.9, 3, 0.8, { label: pr.free ? 'free' : pr.signup ? 'needs an account' : '', title: pr.title, titleSize: 28, text: pr.text, color: mode === pr.id ? C0.blue : C0.grey, active: mode === pr.id, click: 'dv:dom:mode:' + pr.id }));
    bar([{ key: 'da', title: dv.busy === 'dom' ? 'Switching…' : 'Use this address', role: 'primary', click: 'dv:dom:apply', w: 2.8, disabled: needTyping || !d.ip || !name || !!dv.busy }, ...(d.current.host ? [{ key: 'dr', title: 'Back to default', role: 'neutral', click: 'dv:dom:reset', w: 2.6, disabled: !!dv.busy }] : [])]);
  } else if (t === 'monitor') {
    const s = D.stats, A = D.arch;
    bar([{ key: 'mr', title: 'Refresh', role: 'neutral', click: 'dv:mon:refresh', w: 1.5 }, { key: 'mc', title: dv.ask === 'clean' ? (dv.clean ? (dv.clean.images?.length ? `Free ${gbv(dv.clean.total)} now` : 'Nothing to free') : 'Looking…') : 'Free up space', role: dv.ask === 'clean' ? 'danger' : 'warn', click: dv.ask === 'clean' ? 'dv:mon:clean!' : 'dv:mon:clean', w: 2.4 },
      { key: 'ma', title: (D.st?.alerts !== false ? '☑' : '☐') + ' Alert me', role: 'neutral', click: 'dv:mon:alert', w: 1.9 }, ...(A?.nodes?.length ? [{ key: 'ms', title: 'Sync cards', role: 'neutral', click: 'dv:mon:sync', w: 1.6 }] : [])]);
    const nodes = A?.nodes || [];
    let layers = new Map(), colsM = new Map(), keys = [], rowsMax = 1;
    if (nodes.length) {
      const ids = nodes.map(n => n.id), out = new Map(ids.map(i => [i, []])); for (const e of A.edges || []) if (out.has(e.from) && out.has(e.to)) out.get(e.from).push(e.to);
      const roots = [A.entry, ...nodes.filter(n => n.public).map(n => n.id)].filter(Boolean); let q = [...new Set(roots)]; q.forEach(x => layers.set(x, 0));
      while (q.length) { const nx = []; for (const a of q) for (const b of out.get(a) || []) if ((!layers.has(b) || layers.get(b) < layers.get(a) + 1) && layers.get(a) + 1 < 3) { layers.set(b, layers.get(a) + 1); nx.push(b); } q = nx; }
      const maxL = Math.max(0, ...layers.values()); for (const n of nodes) if (!layers.has(n.id)) layers.set(n.id, n.kind === 'tools' || n.kind === 'assets' ? Math.min(2, maxL + 1) : Math.max(1, maxL));
      for (const n of nodes) { const l = layers.get(n.id); if (!colsM.has(l)) colsM.set(l, []); colsM.get(l).push(n); }
      keys = [...colsM.keys()].sort((a, b) => a - b); rowsMax = Math.min(4, Math.max(...[...colsM.values()].map(x => x.length)));
    }
    const a = band(Math.max(3.05, rowsMax * 1.15));
    if (s?.error) P('mst', 0, a, 2.4, 3.05, { label: 'Server load', text: /No server is selected/i.test(s.error) ? 'No server is selected. Make one active in Servers.' : s.error, color: C0.red });
    else if (s) {
      const m = s.mem, dk = s.disk;
      P('mcpu', 0, a, 2.4, 0.95, { label: 'CPU' + (s.cpus ? ` · ${s.cpus} vCPU` : ''), title: s.cpuPct != null ? s.cpuPct + ' %' : '—', titleSize: 44, bar: s.cpuPct != null ? { pct: s.cpuPct, color: tone(s.cpuPct) } : null, color: tone(s.cpuPct || 0) });
      if (m) P('mmem', 0, a + 1.05, 2.4, 0.95, { label: 'Memory', title: `${gbv(m.used)} / ${gbv(m.total)}`, titleSize: 32, bar: { pct: pct(m), color: tone(pct(m)) }, color: tone(pct(m)) });
      if (dk) P('mdisk', 0, a + 2.1, 2.4, 0.95, { label: 'Disk', title: `${gbv(dk.used)} / ${gbv(dk.total)}`, titleSize: 32, bar: { pct: pct(dk), color: tone(pct(dk)) }, color: tone(pct(dk)) });
    }
    if (nodes.length) {
      keys.forEach((k, ki) => colsM.get(k).slice(0, 4).forEach((n, ri) => {
        const l = n.live, cls = !l ? 'idle' : l.state === 'running' ? (l.health === 'unhealthy' ? 'bad' : l.health === 'starting' ? 'warn' : 'ok') : l.state === 'missing' ? 'bad' : l.state === 'restarting' ? 'warn' : 'off';
        const col = { ok: C0.green, warn: C0.amber, bad: C0.red, off: C0.grey, idle: C0.grey }[cls], ports = [...new Set(nodePorts(n))], rr = (rowsMax - Math.min(4, colsM.get(k).length)) / 2 + ri;
        P('nd:' + n.id, 2.7 + ki * 1.8, a + rr * 1.15, 1.6, 1.05, { label: n.kind || 'service', title: n.label || n.id, titleSize: 30, sub: `${l?.status || (n.planned ? 'planned' : 'not running')}${ports.length ? ' · :' + ports.join(' :') : ''}`, color: col, active: dv.sel === n.id, click: 'dv:mon:' + n.id });
      }));
      for (const e of A.edges || []) if (nodes.some(n => n.id === e.from) && nodes.some(n => n.id === e.to)) E.push(['nd:' + e.from, 'nd:' + e.to]);
      if (dv.sel && nodes.some(n => n.id === dv.sel)) {
        bar(['start', 'stop', 'restart'].map(x => ({ key: 'na:' + x, title: (dv.busy === x ? '…' : x[0].toUpperCase() + x.slice(1)) + ' ' + dv.sel, role: x === 'stop' ? 'warn' : x === 'start' ? 'ok' : 'neutral', click: 'dv:mon:act:' + x, w: 1.8, disabled: !!dv.busy })).concat([{ key: 'na:logs', title: dv.log == null ? 'Show logs' : 'Refresh logs', role: 'primary', click: 'dv:mon:logs', w: 1.9 }]));
        if (dv.log != null) P('nlog', 0, band(1.5), 8, 1.5, { label: 'Logs · ' + dv.sel, text: String(dv.log).split('\n').slice(-7).join('\n'), mono: true, textSize: 21, color: C0.grey });
      }
    } else P('mnone', 2.7, a, 5.3, 1, { label: 'Containers', text: A ? 'No containers yet. Deploy the app first.' : 'Reading containers…', color: C0.grey });
  } else if (t === 'load') {
    const rs = D.load, running = rs?.state === 'running', eps = (D.endpoints || []).slice(0, 7);
    { const sd = p.meta?.deploy || {}, su = sd.suite || {}, ls = sd.lastSuite, nOk = ls ? ls.rows.filter(x => x.ok && !x.skipped).length : 0, nRan = ls ? ls.rows.filter(x => !x.skipped).length : 0;
      P('tsi', 0, band(0.9), 8, 0.9, { label: 'Saved tests', title: su.count ? `${su.count} tests` : 'No tests yet', titleSize: 32, text: su.count ? `this PC (before deploy): ${suiteSx(sd.suiteRuns?.local)}   ·   server: ${suiteSx(sd.suiteRuns?.public)}` + (su.coverage ? `   ·   endpoints covered ${su.coverage.covered}/${su.coverage.total}` : '') : 'Claude writes them once; then one button runs them', color: !ls ? C0.grey : (sd.suiteRuns ? Object.values(sd.suiteRuns).every(x => x.ok) : ls.ok) ? C0.green : C0.red });
      bar([{ key: 'tr', title: 'Run tests', role: 'ok', click: 'dv:tests:run', w: 2.2, disabled: !su.count || !!busy }, { key: 'tw', title: su.count ? 'Rewrite (AI)' : 'Write tests (AI)', role: 'neutral', click: 'tests:write', w: 2.6, disabled: !!busy }]);
      const bad = (ls?.rows || []).filter(x => !x.ok).slice(0, 4);
      if (bad.length) { const fa = band(bad.length * 0.6 - 0.1); bad.forEach((x, i) => P('tf:' + i, 0, fa + i * 0.6, 8, 0.5, { small: true, title: '✗ ' + x.name.slice(0, 60), text: String(x.detail).split('\n')[0].slice(0, 110), color: C0.red })); } }
    bar([...LT_PRESETS.map(x => ({ key: 'lp:' + x.id, title: x.name, role: dv.preset === x.id ? 'primary' : 'neutral', click: 'dv:lt:p:' + x.id, w: 1.1, disabled: running, active: dv.preset === x.id })),
      running ? { key: 'lgo', title: `Stop (${Math.round(rs.elapsed)}/${rs.cfg?.duration} s)`, role: 'danger', click: 'dv:lt:stop', w: 2.7 } : { key: 'lgo', title: dv.busy === 'lt' ? 'Starting…' : 'Start the test', role: 'ok', click: 'dv:lt:start', w: 2.7, disabled: !!dv.busy || !dv.picks.size }]);
    const targets = [{ i: 0, t: 'GET /' }, ...eps.map((e, i) => ({ i: i + 1, t: `${e.method} ${e.path}` }))], a = band(Math.ceil(targets.length / 4) * 0.6 - 0.1);
    targets.forEach((x, k) => P('lt:' + x.i, (k % 4) * 2, a + Math.floor(k / 4) * 0.6, 1.9, 0.5, { small: true, title: (dv.picks.has(x.i) ? '☑ ' : '☐ ') + x.t.slice(0, 26), mono: true, color: dv.picks.has(x.i) ? C0.blue : C0.grey, active: dv.picks.has(x.i), click: running ? '' : 'dv:lt:pick:' + x.i }));
    P('lpre', 0, band(0.55), 8, 0.55, { small: true, text: (LT_PRESETS.find(x => x.id === dv.preset)?.hint || '') + ' — requests go to the app’s public address from this PC.', color: C0.grey });
    if (rs && rs.total != null) {
      const ser = rs.series || [], a3 = band(2.1);
      P('lrps', 0, a3, 3, 2.1, { label: 'Requests per second', title: String(Math.round(rs.rps)), titleSize: 60, sub: `avg ${rs.rpsAvg} · peak ${rs.rpsPeak} · ${rs.total} total`, chart: ser.length > 1 ? { series: ser.map(x => x.rps || 0), color: '#4c9aff', unit: '/s' } : null, color: C0.blue });
      P('lerr', 3, a3, 2, 1.0, { label: 'Errors', title: rs.errPct + ' %', titleSize: 44, sub: `${rs.failed} failed`, color: rs.errPct >= 5 ? C0.red : rs.errPct >= 1 ? C0.amber : C0.green });
      P('lstat', 3, a3 + 1.1, 2, 1.0, { label: 'Status codes', text: Object.entries(rs.status || {}).sort((x, y) => y[1] - x[1]).slice(0, 4).map(([k, v]) => `${k} ×${v}`).join('   ') || '—', mono: true, textSize: 24, color: C0.grey });
      P('llat', 5, a3, 3, 2.1, { label: 'Response time', title: rs.lat ? `p95 ${ms(rs.lat.p95)}` : '', titleSize: 36, sub: rs.lat ? `typical ${ms(rs.lat.p50)} · slowest 1% ${ms(rs.lat.p99)}` : '', chart: ser.length > 1 ? { series: ser.map(x => x.p95 || 0), series2: ser.map(x => x.avg || 0), color: '#cc8420', color2: '#4c9aff', names: ['p95', 'avg'], unit: ' ms' } : null, color: rs.lat?.p95 > 1500 ? C0.amber : C0.green });
      if (!running && rs.total > 0) P('lv', 0, band(0.7), 8, 0.7, { label: 'Verdict', title: rs.errPct >= 20 ? 'Many requests failed: overloaded, or a request is wrong' : rs.errPct >= 1 ? 'Some requests failed: look at the error types' : rs.lat?.p95 > 1500 ? 'Works, but the slowest requests are slow' : 'Looks healthy at this load', titleSize: 32, color: rs.errPct >= 1 ? C0.amber : C0.green });
    }
  } else if (t === 'memory') {
    const m = D.mem; if (!m) return loading('ld');
    bar([{ key: 'mt', title: C.recording() ? 'Send' : 'Say a line to remember', role: C.recording() ? 'danger' : 'primary', click: 'rec', w: 3.4 }, { key: 'mrl', title: 'Reload file', role: 'neutral', click: 'dv:mem:reload', w: 2.2 }]);
    P('mtext', 0, band(3.6), 8, 3.6, { label: 'Project memory · ' + (m.path || ''), text: m.text || '(empty)', mono: true, textSize: 23, color: C0.violet });
  } else if (t === 'tidy') {
    const h = D.hyg; if (!h) return loading('ld');
    const items = h.items || [], v = h.verdicts || {}, sure = items.filter(f => (v[f.id] || {}).verdict === 'remove');
    P('thead', 0, band(0.95), 8, 0.95, { label: 'Tidy', title: items.length ? `${items.length} leftover${items.length > 1 ? 's' : ''}` : 'Nothing left over', text: h.at ? 'checked ' + new Date(h.at * 1000).toLocaleString() : 'not checked yet', color: items.length ? C0.amber : C0.green });
    bar([{ key: 'ts', title: dv.busy === 'scan' ? 'Checking…' : 'Check now', role: 'primary', click: 'dv:ty:scan', w: 2.2, disabled: !!dv.busy }, ...(sure.length ? [{ key: 'ta', title: `Remove all AI marked (${sure.length})`, role: 'danger', click: 'dv:ty:all', w: 3.6, disabled: !!dv.busy }] : [])]);
    const shown = items.slice(0, 8), a = band(Math.ceil(shown.length / 4) * 1.2 - 0.1 || 0.1);
    shown.forEach((f, i) => { const x = v[f.id]; P('ty:' + f.id, (i % 4) * 2, a + Math.floor(i / 4) * 1.2, 1.9, 1.1, { label: x ? (x.verdict === 'remove' ? 'looks like a leftover' : 'maybe on purpose') : 'leftover', title: f.title, titleSize: 26, sub: f.detail, color: x?.verdict === 'remove' ? C0.amber : C0.grey, active: dv.sel === f.id, click: 'dv:ty:' + f.id }); });
    if (dv.sel) bar([{ key: 'tk', title: 'Keep it', role: 'ok', click: 'dv:ty:keep', w: 2, disabled: !!dv.busy }, { key: 'tf', title: 'Remove it', role: 'danger', click: 'dv:ty:fix', w: 2, disabled: !!dv.busy }]);
  } else if (t === 'servers') {
    const hs = D.hosts; if (!hs) return loading('ld');
    bar([{ key: 'so', title: 'Optimize a server', role: 'primary', click: 'dv:tab:opt', w: 2.8 }, { key: 'sr', title: 'Refresh', role: 'neutral', click: 'dv:srv:reload', w: 1.7 }]);
    if (!hs.length) P('snone', 0, band(1.2), 8, 1.2, { label: 'Servers', text: 'No servers yet. Adding one needs typing (address, login, key): do it once on the PC under Servers → Add server. Then pick it here.', color: C0.amber });
    const shown = hs.slice(0, 6), a = band(Math.ceil(shown.length / 3) * 1.3 - 0.1 || 0.1);
    shown.forEach((h, i) => P('sh:' + h.id, (i % 3) * 2.7, a + Math.floor(i / 3) * 1.3, 2.6, 1.2, { label: h.active ? 'active server' : 'server', title: h.name, titleSize: 32, text: `${h.deployUser || h.user}@${h.host}`, sub: h.error ? '' + h.error : '', badge: HOST_ST[h.status] || h.status, badgeColor: h.status === 'ready' ? C0.green : h.status === 'error' ? C0.red : C0.amber, color: h.active ? C0.blue : h.status === 'ready' ? C0.green : C0.grey, active: dv.sel === h.id, click: 'dv:srv:sel:' + h.id }));
    const h = hs.find(x => x.id === dv.sel);
    if (h) {
      const bad = (h.report || []).some(x => x.level === 'bad'), btns = [];
      if (!h.trusted) P('strust', 0, band(0.7), 8, 0.7, { label: h.name, text: 'Confirm the fingerprint on the PC first.', color: C0.amber });
      else {
        if (h.status === 'ready' && !h.active) btns.push({ key: 'x1', title: 'Make active', role: 'ok', click: 'dv:srv:act:' + h.id, w: 2.2, disabled: !!dv.busy });
        if (['new', 'error', 'checked', 'ready'].includes(h.status) && !(h.authMode === 'password' && !h.keyReady && h.status === 'new')) btns.push({ key: 'x2', title: 'Check server', role: 'neutral', click: 'dv:srv:chk:' + h.id, w: 2.2, disabled: !!dv.busy });
        if (['checked', 'error'].includes(h.status) && h.report && !bad) btns.push({ key: 'x3', title: 'Set up server', role: 'primary', click: 'dv:srv:set:' + h.id, w: 2.4, disabled: !!dv.busy });
        if (h.status === 'ready') btns.push({ key: 'x4', title: 'Optimize', role: 'warn', click: 'dv:opt:' + h.id, w: 1.8 });
        if (btns.length) bar(btns);
      }
      const rep = h.report || []; if (rep.length) P('srep', 0, band(1.5), 8, 1.5, { label: 'Check report', text: rep.slice(0, 5).map(x => `${x.level === 'ok' ? '✓' : x.level === 'warn' ? '!' : '✗'} ${x.title}`).join('\n'), mono: true, textSize: 23, color: bad ? C0.red : C0.green });
    }
  } else if (t === 'opt') {
    const hs = (D.hosts || []).filter(h => h.status === 'ready'), sc = dv.scan, j = dv.job, host = (D.hosts || []).find(x => x.id === dv.sid);
    bar([{ key: 'ob', title: '← Servers', role: 'neutral', click: 'dv:tab:servers', w: 1.8 }, ...hs.slice(0, 4).map(h => ({ key: 'oh:' + h.id, title: h.name, role: h.id === dv.sid ? 'primary' : 'neutral', click: 'dv:opt:' + h.id, w: 1.8, active: h.id === dv.sid }))]);
    if (dv.scanErr) P('oerr', 0, band(1), 8, 1, { label: 'Could not read the server', text: dv.scanErr, color: C0.red });
    else if (j && j.status !== 'none' && (j.status === 'running' || !sc)) {
      const ic = { wait: '○', run: '◔', ok: '✓', bad: '✗', skip: '–' };
      P('ojob', 0, band(3), 8, 3, { label: j.status === 'running' ? 'Optimizing…' : j.status === 'done' ? 'Finished' : 'Stopped with an error', text: (j.error ? j.error + '\n' : '') + (j.steps || []).slice(0, 8).map(st => `${ic[st.state] || '○'} ${st.title}`).join('\n'), textSize: 25, color: j.status === 'running' ? C0.amber : j.status === 'done' ? C0.green : C0.red });
      bar([j.status === 'running' ? { key: 'os', title: 'Stop', role: 'danger', click: 'dv:opt:stop', w: 1.8 } : { key: 'os', title: 'Scan again', role: 'primary', click: 'dv:opt:' + dv.sid, w: 2.2 }]);
    } else if (dv.sid && !sc) P('oload', 0, band(0.9), 8, 0.9, { label: 'Optimize', text: 'Reading the server. Nothing is changed.', color: C0.grey });
    else if (sc) {
      const tt = sc.totals, chosen = sc.variants.filter(v => dv.vs?.[v.id]), a = band(1.1);
      P('omem', 0, a, 3, 1.1, { label: 'Memory', title: `${mbv(tt.memUsed)} / ${mbv(tt.memTotal)}`, titleSize: 32, bar: { pct: tt.memUsed / tt.memTotal * 100, color: tone(tt.memUsed / tt.memTotal * 100) }, color: C0.blue });
      P('odisk', 3, a, 3, 1.1, { label: 'Disk', title: `${mbv(tt.diskUsed)} / ${mbv(tt.diskTotal)}`, titleSize: 32, bar: { pct: tt.diskUsed / tt.diskTotal * 100, color: tone(tt.diskUsed / tt.diskTotal * 100) }, color: C0.blue });
      P('oapps', 6, a, 2, 1.1, { label: 'Immersa apps', title: String(sc.apps.length), titleSize: 52, color: C0.violet });
      const vs = sc.variants.slice(0, 6), a2 = band(Math.ceil(vs.length / 3) * 1.5 - 0.1 || 0.1);
      vs.forEach((v, i) => P('ov:' + v.id, (i % 3) * 2.7, a2 + Math.floor(i / 3) * 1.5, 2.6, 1.4, { label: v.recommended ? 'recommended' : v.running ? 'already running' : '', title: (dv.vs?.[v.id] ? '☑ ' : '☐ ') + v.title, titleSize: 28, sub: v.text + (v.savesMb > 0 ? `  Saves about ${mbv(v.savesMb)}.` : ''), color: dv.vs?.[v.id] ? C0.blue : C0.grey, active: !!dv.vs?.[v.id], click: 'dv:var:' + v.id }));
      if (host && !host.active) P('onote', 0, band(0.6), 8, 0.6, { small: true, text: 'This server is not active yet. Make it active on the Servers tab first.', color: C0.amber });
      bar([{ key: 'og', title: chosen.length ? `Start optimizing (${chosen.length})` : 'Pick what to share', role: 'ok', click: 'dv:opt:go', w: 3.4, disabled: !chosen.length || !host?.active || !!dv.busy }, { key: 'oc', title: 'Scan again', role: 'neutral', click: 'dv:opt:' + dv.sid, w: 2 }]);
    }
  }
  return { cols: 8, tiles: T, edges: E };
}

// ---- menus of the other sections
function sectionBlocks(w) {
  const busy = state.busy, b = C.board(), hasP = !!state.project;
  if (w === 'hub') return [{ t: 'btns', size: 24, items: [{ id: 'menu:new', label: '＋ New project' }, { id: 'menu:import', label: 'Import project' }] }, { t: 'text', text: 'Pick a project on the tiles, or start a new one by voice.', size: 19, color: '#8b949e' }];
  if (w === 'arch') return [{ t: 'btns', size: 24, items: [{ id: 'relayout', label: 'Arrange', disabled: b.cards.length < 2 }, { id: 'arch:risks', label: `Risks · ${b.warnings.length}`, active: archTab === 'risks' }, { id: 'arch:api', label: `Requests · ${b.endpoints.length}`, active: archTab === 'api' }] }];
  if (w === 'logic') { const fc = state.focusCard && C.cardById(state.focusCard); return [{ t: 'btns', size: 24, items: [{ id: 'run:logic', label: C.logic().length ? 'Rebuild logic' : 'Map the logic', disabled: !!busy || !b.cards.length }, ...(fc ? [{ id: 'unfocus', label: `◉ ${C.choiceFor(fc).name} ✕`, active: true }] : [])] }]; }
  if (w === 'code') { const fc = state.focusCard && C.cardById(state.focusCard); return [{ t: 'btns', size: 24, items: [{ id: 'impl', label: 'Write the code', disabled: !!busy || !b.cards.length || !!state.project?.meta?.readonly }, ...(fc ? [{ id: 'unfocus', label: `◉ ${C.choiceFor(fc).name} ✕`, active: true }] : [])] }]; }
  return [];
}
function renderMenus() { for (const w of ['hub', 'arch', 'logic', 'code']) menuWs[w].set(sectionBlocks(w)); renderDvMenu(); }

async function toggleRec(cardId) {
  try {
    if (!C.recording()) { await C.startRec(); setStatus('Listening… press “Send” when you’re done.', '#ff7b72'); C.beep(880, 0.08); return; }
    const { b64, seconds } = C.stopRec(); C.beep(520, 0.08);
    if (seconds < 0.7) return setStatus('Too short — try again');
    setStatus('Transcribing and sending to Claude…', '#e3b341');
    const r = await C.sendChat({ audio: b64, cardId: cardId || selectedId || undefined });
    setStatus(`You said: “${r.text}”. Claude is working — watch the console and chat.`, '#79b8ff');
  } catch (e) { setStatus('Error: ' + e.message, '#ff7b72'); }
  finally { renderControl(); renderChat(); renderDetails(); }
}
async function handle(id) {
  const b = C.board();
  try {
    if (id === 'noop') return;
    if (id.startsWith('dv:')) return await dvHandle(id);
    if (id === 'menu:new') { selectedId = null; C.sim.running = false; await C.newProject(); goWorld('arch'); return setStatus('New project. Press “Talk” and describe your idea — Claude will show a plan first.', '#79b8ff'); }
    if (id === 'menu:import') { importW.hidden = false; return renderImport(); }
    if (id.startsWith('world:')) return goWorld(id.slice(6));
    if (id === 'chat') { C.setChatOpen(!state.chatOpen); return; }
    if (id === 'unfocus') { C.setFocusCard(null); return; }
    if (id === 'deploy') { await C.runDocker(); C.setChatOpen(true); return setStatus('Deploying containers on this PC and opening a public link — your code is not changed.', '#5ee7ff'); }
    if (id === 'tests:write') { await C.runTask('tests'); C.setChatOpen(true); return setStatus('Claude is writing scenario tests and checking them on the site…', '#5ee7ff'); }
    if (id === 'test:deployed') { const d = state.project.meta.deploy; await C.runTest(d.oracle?.ok ? 'oracle' : 'local'); return setStatus('Testing the deployment: containers, endpoints, logs, HTTPS…', '#5ee7ff'); }
    if (id === 'oracle') { await C.runOracle(); C.setChatOpen(true); return setStatus('Deploying to your server (set it up first in the PC app: Servers).', '#5ee7ff'); }
    if (id === 'hostdown') { setStatus('Stopping hosting…', '#e3b341'); const r = await C.hostingDown(); return setStatus((r.message || 'hosting stopped'), '#8fb3c7'); }
    if (id === 'cloud') { await C.runOracle(); C.setChatOpen(true); return setStatus('Deploying to your server.', '#5ee7ff'); }
    if (id.startsWith('free:')) { const t = id.slice(5); setStatus(`Freeing space on ${t === 'oracle' ? 'the server' : 'this PC'}… (data is kept)`, '#e3b341'); const r = await C.cleanup(t, 'free'); return setStatus('✓ ' + r.message, '#3fb950'); }
    if (id === 'chat:open') { C.setChatOpen(true); chatW.scroll = Infinity; return; }
    if (id.startsWith('arch:')) { const t = id.slice(5); archTab = t === 'close' ? null : archTab === t && t !== 'card' ? null : t; if (t === 'close') selectCard(null); renderDetails(); return renderControl(); }
    if (id === 'dev:close') { devTier = false; return; }
    if (id.startsWith('code:')) { codeTab = id.slice(5); renderTree(); renderFileW(); renderHistory(); codeW.scroll = codeW.scrollT = 0; return; }
    if (id === 'approve') { await C.approvePlan(); return setStatus('Plan approved — Claude is running it. Watch the console.', '#3fb950'); }
    if (id === 'reject') { await C.rejectPlan(); return setStatus('Plan cancelled.', '#8b949e'); }
    if (id.startsWith('run:')) { const k = id.slice(4); await C.runTask(k); return setStatus(k === 'devops' ? 'Claude is looking up current prices online…' : 'Claude is mapping the code logic…', '#e3b341'); }
    if (id === 'voice') { C.setSetting('voice', !state.settings.voice); return renderControl(); }
    if (id.startsWith('tier:')) { b.activeSetup = id.slice(5); C.resetSim(); C.saveBoardSoon(100); W3.devops.rebuild(); renderDevopsW(); renderSim(); return setStatus(`Selected tier “${b.setups.find(x => x.id === b.activeSetup)?.title || b.activeSetup}” — used in the build prompt and the load simulation.`, '#3fb950'); }
    if (id.startsWith('lm:')) { const mid = id.slice(3); if (state.world !== 'logic') goWorld('logic'); W3.logic.select(mid); return; }
    if (id === 'lclose') { logicMod = null; W3.logic.select(null, true); return; }
    if (id.startsWith('lf:')) {
      const m = C.logic().find(x => x.id === logicMod), f = m?.files?.[+id.slice(3)]; if (!f) return;
      goWorld('code'); const cm = await C.loadCodemap(); const i = cm && (cm.byPath.get(f) ?? cm.files.findIndex(x => x.p.endsWith('/' + f) || f.endsWith('/' + x.p)));
      if (i == null || i < 0) return setStatus(`${f} is not in the project yet.`, '#8b949e');
      return W3.code.select(i);
    }
    if (id.startsWith('cf:')) { const i = +id.slice(3); codeTab = i < 0 ? 'tree' : 'file'; return W3.code.select(i < 0 ? null : i); }
    if (id.startsWith('cd:')) { const d = id.slice(3); openDirs.has(d) ? openDirs.delete(d) : openDirs.add(d); return renderTree(); }
    if (id === 'rescan') { await C.loadCodemap(true); return; }
    if (id.startsWith('imp:')) {
      const a = id.slice(4);
      if (a === 'close') { importW.hidden = true; return; }
      if (a === 'up') return renderImport(imp?.parent);
      if (a === 'home') return renderImport(imp?.home);
      if (a.startsWith('drive:')) return renderImport(a.slice(6));
      if (a.startsWith('dir:')) { const sep = imp.path.includes('\\') ? '\\' : '/'; return renderImport(imp.path.replace(/[\\/]$/, '') + sep + a.slice(4)); }
      if (a === 'go') {
        setStatus('Linking project…', '#e3b341');
        const r = await C.importProject(imp.path); importW.hidden = true; goWorld('arch');
        return setStatus(r.created ? `“${r.title}” is linked read-only. Claude is reading the code and mapping its architecture and logic…` : `“${r.title}” was already imported — opened it.`, '#5ee7ff');
      }
    }
    if (id === 'rec') return toggleRec();
    if (id === 'askcard') return toggleRec(selectedId);
    if (id === 'spec') { await C.makeSpec(); return setStatus('Claude is writing the spec — watch the console.', '#e3b341'); }
    if (id === 'impl') { await C.buildPrompt(); await C.implement(); C.setChatOpen(true); return setStatus('Claude is preparing an implementation plan — approve it and it will start coding.', '#e3b341'); }
    if (id === 'stop') return C.stopClaude();
    if (id === 'labels') { showLabels = !showLabels; return renderControl(); }
    if (id === 'relayout') { layoutCards(true); linksDirty = true; C.saveBoardSoon(); return setStatus('Cards arranged by layer: client → API → logic → data'); }
    if (id === 'quality') { localStorage.setItem('vrsb-quality', QUALITY === 'sharp' ? 'fast' : 'sharp'); setStatus('Changing quality — the page will reload, enter VR again.', '#e3b341'); setTimeout(() => location.reload(), 900); return; }
    if (id === 'savever') { const r = await C.commitVersion('Saved from VR'); return setStatus(r.nothing ? 'No changes — nothing to save' : `Version ${r.hash} saved`, r.nothing ? '#8b949e' : '#3fb950'); }
    if (id.startsWith('ver:')) {
      const hsh = id.slice(4);
      if (armedVersion !== hsh) { armedVersion = hsh; renderHistory(); setTimeout(() => { if (armedVersion === hsh) { armedVersion = null; renderHistory(); } }, 5000); return; }
      armedVersion = null; renderHistory();
      setStatus('Restoring project…', '#e3b341');
      await C.restoreVersion(hsh);
      return setStatus(`Restored to ${hsh.slice(0, 7)}. The previous state was saved as a version.`, '#3fb950');
    }
    if (id === 'resetwin') { localStorage.removeItem(LAYOUT_KEY); savedLayout = {}; windows.forEach(w => w.place(null)); return saveLayout(); }
    if (id === 'newproj') { selectedId = null; C.sim.running = false; await C.newProject(); return setStatus('New project created. Press “Talk” and describe your idea.', '#79b8ff'); }
    if (id.startsWith('proj:')) { selectedId = null; C.sim.running = false; endTrace(); return C.selectProject(id.slice(5)); }
    if (id.startsWith('quick:')) { await C.sendChat({ text: C.QUICK[+id.slice(6)], cardId: selectedId || undefined }); return setStatus('Sent to Claude.', '#79b8ff'); }
    if (id.startsWith('warn:')) { const w = b.warnings[+id.slice(5)]; w.cards.forEach(cid => { const m = cardMeshes.get(cid); if (m) { m.userData.flash = 1; ripple(cid, new THREE.Color(C.SEV[w.severity].color)); } }); if (w.cards[0]) selectCard(w.cards[0]); return; }
    if (id.startsWith('fix:')) { const w = b.warnings[+id.slice(4)]; await C.sendChat({ text: `Fix this architecture risk “${w.title}”: ${w.fix || w.detail}` }); return setStatus('Asked Claude to fix the risk.', '#79b8ff'); }
    if (id.startsWith('grp:')) { const g = id.slice(4); if (!groupsTouched) { groupsTouched = true; C.groupEndpoints().forEach((_, k) => openGroups.add(k)); } openGroups.has(g) ? openGroups.delete(g) : openGroups.add(g); localStorage.setItem('vrsb-vr-groups', JSON.stringify([...openGroups])); return renderEndpoints(); }
    if (id.startsWith('ep:')) return startTrace(+id.slice(3));
    if (id.startsWith('setup:')) { b.activeSetup = id.slice(6); C.resetSim(); C.saveBoardSoon(); refreshCardDecor(); renderSim(); renderDetails(); const s = C.activeSetup(); return setStatus(`Setup “${s.title}”: ${s.summary}`); }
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
      selectedId = null; C.saveBoardSoon(); rebuildCards(false); renderAllWindows(); return setStatus(`Removed: ${c.name}`);
    }
  } catch (e) { setStatus('Error: ' + e.message, '#ff7b72'); }
}
function selectCard(id) {
  const prev = selectedId; selectedId = id;
  for (const k of [prev, id]) { const m = k && cardMeshes.get(k); if (m) drawCard(m); }
  archTab = id ? 'card' : (archTab === 'card' ? null : archTab); C.setFocusCard(id); renderDetails(); detailsW.pulse(0x58a6ff);
  if (detailsW.collapsed) { detailsW.collapsed = false; detailsW.dirty = true; }
}

// =====================================================================
// КОНТРОЛЛЕРЫ: курок — нажать/тащить окно за шапку, grip — взять, стик — прокрутка/дальность
// =====================================================================
const raycaster = new THREE.Raycaster();
const rotM = new THREE.Matrix4();
const cursor = glowSprite(0x9ecbff, 0.9); cursor.scale.setScalar(0.025); cursor.visible = false; scene.add(cursor);
function targets() {
  if (trans) return [];
  const t = state.world === 'arch' ? [...cardMeshes.values()] : state.world in W3 ? W3[state.world].targets() : [];
  for (const w of windows.values()) { if (!w.shown) continue; t.push(w.head); if (!w.collapsed) t.push(w.body); }
  for (const o of toasts) t.push(o.m);
  return t;
}
function rayHit(ctrl, list) {
  rotM.identity().extractRotation(ctrl.matrixWorld);
  raycaster.ray.origin.setFromMatrixPosition(ctrl.matrixWorld);
  raycaster.ray.direction.set(0, 0, -1).applyMatrix4(rotM);
  return raycaster.intersectObjects(list || targets(), false)[0];
}
function worldPress(hit) {
  const ud = hit.object.userData;
  if (ud.tile) { if (ud.tile.onClick) { C.beep(1100, 0.04, 0.04); ud.tile.onClick(); } return true; }
  if (hit.object.isInstancedMesh && hit.instanceId != null) { C.beep(1300, 0.03, 0.03); W3.code.select(hit.instanceId); return true; }
  return false;
}
// тактильный отклик: лёгкий «тик» при наведении на новый элемент, сильнее — при нажатии
function buzz(ctrl, v = 0.15, ms = 14) {
  try { const h = ctrl?.userData.source?.gamepad?.hapticActuators?.[0]; if (h?.pulse) h.pulse(v, ms); else h?.playEffect?.('dual-rumble', { duration: ms, strongMagnitude: v, weakMagnitude: v }); } catch {}
}
function grab(ctrl, obj) { obj.userData.home = obj.parent; ctrl.attach(obj); ctrl.userData.grabbed = obj; obj.userData.grabbed = true; }
function release(ctrl) {
  const obj = ctrl.userData.grabbed; if (!obj) return;
  (obj.userData.home || scene).attach(obj); ctrl.userData.grabbed = null; obj.userData.grabbed = false;
  if (obj.userData.card) { linksDirty = true; obj.userData.card.pos = obj.position.toArray(); obj.userData.card.rot = obj.quaternion.toArray(); C.saveBoardSoon(); }
  else { obj.lookAt(headPos()); saveLayout(); }
}
function press(ctrl, hit, viaGrip) {
  if (!hit) return;
  buzz(ctrl, viaGrip ? 0.6 : 0.45, viaGrip ? 50 : 35);
  const o = hit.object, ud = o.userData;
  if (worldPress(hit)) return;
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

let hoverCard = null, worldHover = null;
const hoveredTiles = [];
function updateControllers(dt) {
  let cursorSet = false;
  const hov = new Map(); let newHoverCard = null;
  const list = targets();
  for (const ctrl of controllers) {
    const gp = ctrl.userData.source?.gamepad, y = gp ? (gp.axes[3] || 0) : 0, held = ctrl.userData.grabbed;
    if (held?.userData.card) linksDirty = true;
    if (held && Math.abs(y) > 0.15) held.position.z = Math.min(-0.15, Math.max(-6, held.position.z + y * dt * 1.5));
    const hit = held ? null : rayHit(ctrl, list);
    // новая цель под лучом → короткий тик
    const key = hit ? (hit.object.uuid + ':' + (hit.instanceId ?? (hit.object.userData.win && hit.object.userData.part === 'body' ? hit.object.userData.win.regionAt(hit.uv) : ''))) : null;
    if (key !== ctrl.userData.hoverKey) { ctrl.userData.hoverKey = key; if (key && !key.endsWith(':null')) buzz(ctrl, 0.12, 12); }
    ctrl.userData.line.scale.z = hit ? hit.distance : 3;
    if (!hit) continue;
    if (!cursorSet) { cursor.position.copy(hit.point); cursor.visible = true; cursorSet = true; }
    const ud = hit.object.userData;
    if (!worldHover && (ud.tile || hit.object.isInstancedMesh)) worldHover = hit;
    if (ud.card) newHoverCard = hit.object;
    if (ud.win) {
      if (ud.part === 'body') { hov.set(ud.win, ud.win.regionAt(hit.uv)); if (Math.abs(y) > 0.15) ud.win.scrollBy(y * dt * 1100); }
      else hov.set(ud.win, '__head');
    }
  }
  if (!cursorSet) cursor.visible = false;
  // наведение на плитки миров и кубики файлов
  const wh = worldHover;
  for (const t of hoveredTiles) t.hover = false; hoveredTiles.length = 0;
  if (wh?.object.userData.tile) { wh.object.userData.tile.hover = true; hoveredTiles.push(wh.object.userData.tile); }
  if (state.world === 'code') W3.code.hover(wh?.object.isInstancedMesh ? wh.instanceId : null);
  worldHover = null;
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
const onClick = e => {
  raycaster.setFromCamera(new THREE.Vector2(e.clientX / innerWidth * 2 - 1, -(e.clientY / innerHeight) * 2 + 1), camera);
  const hit = raycaster.intersectObjects(targets(), false)[0];
  press({ attach() {}, userData: {} }, hit, false);
};
renderer.domElement.addEventListener('click', onClick);
renderer.domElement.addEventListener('wheel', e => {
  raycaster.setFromCamera(new THREE.Vector2(e.clientX / innerWidth * 2 - 1, -(e.clientY / innerHeight) * 2 + 1), camera);
  const hit = raycaster.intersectObjects(targets(), false)[0];
  if (hit?.object.userData.part === 'body') hit.object.userData.win.scrollBy(e.deltaY);
  else { camera.rotation.y -= e.deltaY * 0.0015; }
});

// =====================================================================
// СОБЫТИЯ ЯДРА
// =====================================================================
let lastProjectId = null, lastSig = '', lastTitleSig = '', lastMetaSig = '';
const boardSig = b => JSON.stringify([b.cards.map(c => [c.id, c.name, c.why, c.category, c.layer, c.alternatives]), b.links, b.warnings.map(w => [w.id, w.severity, w.cards]), b.activeSetup, b.setups.map(s => s.choices)]);
on('project', (p, switched) => {
  const newProj = p.id !== lastProjectId; lastProjectId = p.id;
  if (selectedId && !C.cardById(selectedId)) selectedId = null;
  const sig = boardSig(p.board);
  if (newProj || switched || sig !== lastSig) { lastSig = sig; rebuildCards(newProj || switched); }
  const tsig = p.title + '|' + p.board.summary;
  if (tsig !== lastTitleSig) { lastTitleSig = tsig; drawTitle(); }
  const msig = JSON.stringify([p.meta?.logic?.updatedAt, p.meta?.devops?.updatedAt, p.board.activeSetup, sig.length]);
  if (newProj || msig !== lastMetaSig) { lastMetaSig = msig; W3.logic.rebuild(); W3.devops.rebuild(); }
  if (newProj) { logicMod = null; W3.code.select(null, true); W3.code.rebuild(); if (state.world === 'code') C.loadCodemap(); }
  renderAllWindows();
  if (newProj) { chatW.scroll = Infinity; archTab = null; devTier = false; codeTab = 'tree'; setStatus(`Project “${p.title}”`, '#79b8ff'); }
});
on('projects', () => { drawTitle(); W3.hub.rebuild(); });
on('world', () => { applyWorldVisibility(); renderControl(); if (state.world === 'code') { renderTree(); renderFileW(); } });
on('codemap', () => { W3.code.rebuild(); renderTree(); renderFileW(); });
on('settings', () => { renderControl(); W3.hub.rebuild(); });
on('chat', m => { chatW.scroll = Infinity; renderChat(); chatW.pulse(m.role === 'user' ? 0x2f81f7 : 0x3fb950); if (m.role === 'assistant') C.beep(740, 0.1, 0.05); });
on('activity', () => renderConsole());
on('testLive', () => { if (state.world === 'devops') renderDevopsW(); });
on('focusCard', () => { W3.logic.refocus(); W3.code.refocus(); renderControl(); });
on('chatOpen', () => { if (state.chatOpen) { chatW.scroll = Infinity; renderChat(); } renderControl(); });
on('unread', () => renderControl());
on('busy', () => { renderMenus(); renderControl(); renderChat(); renderConsole(); renderWarnings(); });
on('rec', () => { renderControl(); renderChat(); renderDetails(); });
on('newWarnings', ws => {
  C.beep(660, 0.15); setTimeout(() => C.beep(990, 0.2), 170);
  ws.slice(0, 3).forEach((w, i) => setTimeout(() => showToast(w), i * 400));

});
on('history', () => renderHistory());
on('error', e => setStatus('Error: ' + e.message, '#ff7b72'));
on('connection', ok => { if (!ok) setStatus('Lost connection to the server — reconnecting…', '#ff7b72'); });
on('needPin', () => { ui.needPin(true); ui.status('Enter the PIN — it’s shown in the server window and in PC mode.'); });
timers.push(setInterval(() => { if (C.sim.running) renderSim(); }, 700));

(async () => {
  let msg = '';
  if (!window.isSecureContext) msg = `VR and microphone are disabled: chrome://flags → “Insecure origins treated as secure” → ${location.origin} → Enabled → Relaunch.`;
  else if (!navigator.xr) msg = 'No WebXR — open this in the Quest browser (on a PC use PC mode).';
  else if (!(await navigator.xr.isSessionSupported('immersive-vr').catch(() => false))) msg = 'VR isn’t available on this device — on a PC open PC mode (/pc).';
  if (msg) ui.status(msg, '#ff7b72');
})();
async function boot() { try { await C.start(); } catch (e) { if (e.message !== 'PIN required') setStatus('Server unavailable: ' + e.message, '#ff7b72'); } }
window.__vrsb = { goWorld, handle, W3, windows, state, scene, camera, renderer }; // для отладки из консоли
renderAllWindows(); drawTitle(); W3.hub.rebuild(); W3.logic.rebuild(); W3.devops.rebuild(); W3.code.rebuild(); applyWorldVisibility(); boot();

// =====================================================================
// ЦИКЛ
// =====================================================================
const clock = new THREE.Clock();
renderer.setAnimationLoop(() => {
  const dt = Math.min(0.1, clock.getDelta()), time = clock.elapsedTime;
  if (renderer.xr.isPresenting) updateControllers(dt);
  stars.rotation.y += dt * 0.004; dust.rotation.y -= dt * 0.02;
  floorGlow.material.opacity = 0.75 + 0.25 * Math.sin(time * 0.8);
  sky.userData.update(time); floor.userData.update(time); orbit.userData.update(time);
  titleHalo.rotation.z = time * 0.25; titleHalo2.rotation.z = -time * 0.18;
  titleHalo.material.opacity = 0.25 + 0.1 * Math.sin(time * 1.3) + (state.busy ? 0.25 : 0);
  updateBeams(dt);
  busyRing.visible = !!state.busy; if (state.busy) { busyRing.rotation.z -= dt * 4; busyGlow.material.opacity = 0.4 + 0.3 * Math.sin(time * 5); }
  updateTransition(dt, time);
  if (state.world === 'arch') { updateLinks(dt, time); updateSim(dt); }
  else if (W3[state.world]) W3[state.world].update(dt, time);
  updateToasts(dt);
  renderBudget = 1; const now = performance.now();
  for (const w of windows.values()) w.update(dt, now);
  renderer.render(scene, camera);
});

return {
  submitPin: async pin => { await C.submitPin(pin); ui.needPin(false); boot(); },
  initMic: async () => { await C.initMic(); ui.status('Microphone ready. Press “ENTER VR” below.', '#3fb950'); },
  dispose() {
    renderer.setAnimationLoop(null);
    offs.forEach(f => f && f()); timers.forEach(clearInterval);
    removeEventListener('resize', onResize);
    renderer.domElement.removeEventListener('click', onClick);
    renderer.dispose(); renderer.domElement.remove(); vrButton.remove();
  },
};
}
