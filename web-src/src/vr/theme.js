// The look of Immersa in VR: one place that repaints the whole scene with the tokens of the PC app (pc/immersa.css, dark theme).
// Older colours used across the VR code are mapped to those tokens, for canvas drawing and for three.js materials.
// Import it FIRST, before any material is created.
import * as THREE from 'three';

export const T = { bg: '#1d2022', panel: '#25292b', panel2: '#2d3235', panel3: '#3a4144', line: '#3a4144', line2: '#59646a', text: '#e9edec', mut: '#a9b3b6', mut2: '#95a1a5',
  acc: '#b3aaff', ok: '#6fc493', warn: '#dcb163', orange: '#e59d69', bad: '#f08d83', teal: '#72c3c4', purple: '#cda0e6', pink: '#e79dc0', info: '#8fb7eb', on: '#15181a' };

const groups = [
  [T.info, '5ee7ff 79c0ff 79b8ff 8ab4ff 9ecbff 58a6ff 2f81f7 1f6feb 4c8dff 4c9aff'],
  [T.acc, 'a78bfa 9ff3ff'],
  [T.purple, 'a371f7 c3a6ff d2a8ff 8957e5'], [T.pink, 'f778ba'], [T.teal, '56d4dd 41b883'],
  [T.ok, '3fb950 7ee787 238636 2ea043 3ecf8e'],
  [T.bad, 'ff7b72 f85149 da3633 b62324 ff4d4f ff6b6b ff5d01'],
  [T.warn, 'e3b341 ffb340 d29922 e0a030 e6c34a'], [T.orange, 'ffb547 9e6a03 ff9e3d'],
  [T.text, 'e6edf3 e6f6ff e6f9ff c9d1d9 bff6ff ffffff dbe3ee'],
  [T.mut, 'c3ccd6 8b949e 9da7b3 8fb3c7 93a4b8 8fa1b8 7d8b9f 6e8fa9 7aa7ff'],
  [T.mut2, '6e7f99 56606d 6e7681 636366 5b6b80 484f58'],
  [T.panel, '080d14 05080d 0c141f 121a26 0f1824 161f2c 0f2232 05090f'],
  [T.panel2, '0b0f17 0a0e14 0d1622 11263a 121923 1a2331 101b29 102033 1a2736 1a2a3c 1d2a3d'],
  [T.line, '1f2937 30363d 243247 33425a 2a5a73 2a4766 223044 2d3745 1d2b3d 1f3a5f 1f4a63'],
  [T.line2, '2b3a52 2f6f99 3a5372'], [T.bg, '03050a'],
];
const M = {};
for (const [to, from] of groups) for (const k of from.split(' ')) M[k] = to;
export const tone = v => {
  if (typeof v !== 'string' || v[0] !== '#' || (v.length !== 7 && v.length !== 9)) return v;
  const m = M[v.slice(1, 7).toLowerCase()];
  return m ? (v.length === 9 ? m + v.slice(7) : m) : v;
};
for (const prop of ['fillStyle', 'strokeStyle', 'shadowColor']) {
  const d = Object.getOwnPropertyDescriptor(CanvasRenderingContext2D.prototype, prop);
  if (d?.set) Object.defineProperty(CanvasRenderingContext2D.prototype, prop, { get: d.get, set(v) { d.set.call(this, tone(v)); }, configurable: true });
}
const setHex = THREE.Color.prototype.setHex;
THREE.Color.prototype.setHex = function (h, cs) {
  const m = M[(h >>> 0).toString(16).padStart(6, '0')];
  return setHex.call(this, m ? parseInt(m.slice(1), 16) : h, cs);
};
const setStyle = THREE.Color.prototype.setStyle;
THREE.Color.prototype.setStyle = function (s, cs) { return setStyle.call(this, tone(s), cs); };

export const FONT = (size, bold, mono) => `${bold ? '600 ' : '400 '}${size}px ${mono ? '"Cascadia Mono", "SF Mono", ui-monospace, Menlo, monospace' : '"Golos Text", system-ui, Roboto, sans-serif'}`;
// Text on a canvas does not wait for a web font, so the scene starts when the font is there (or after a moment without it).
export const fontsReady = () => Promise.race([
  Promise.all(['400 20px "Golos Text"', '600 20px "Golos Text"'].map(f => document.fonts.load(f, 'AaЖяЇї'))).catch(() => {}),
  new Promise(r => setTimeout(r, 2500)),
]);
export const cap = s => { s = String(s || ''); return s.length < 3 ? s.toUpperCase() : s.charAt(0).toUpperCase() + s.slice(1).toLowerCase(); };
