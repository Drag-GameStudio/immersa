// Apple · тёмная тема для VR (в духе visionOS): одна точка перекраски всей сцены.
// Старая неоновая палитра → системные цвета Apple. Работает для canvas-окон (fillStyle/strokeStyle/градиенты)
// и для материалов three.js (Color.setHex/setStyle). Подключается ПЕРВЫМ — до создания материалов.
import * as THREE from 'three';

const M = {
  // акценты
  '5ee7ff': '#64d2ff', '9ff3ff': '#e5e5ea', 'bff6ff': '#f2f2f7', 'e6f9ff': '#f5f5f7',
  '79c0ff': '#409cff', '79b8ff': '#409cff', '8ab4ff': '#409cff', '9ecbff': '#8ec5ff', '7aa7ff': '#8e8e93',
  '58a6ff': '#0a84ff', '2f81f7': '#0a84ff', '1f6feb': '#0a84ff', '4c8dff': '#0a84ff', '1f3a5f': '#0a84ff',
  'a371f7': '#bf5af2', 'c3a6ff': '#da8fff', 'd2a8ff': '#da8fff',
  '3fb950': '#30d158', '7ee787': '#30d158', '238636': '#248a3d', '2ea043': '#30d158',
  'ff7b72': '#ff453a', 'f85149': '#ff453a', 'da3633': '#ff453a', 'b62324': '#ff453a', 'ff4d4f': '#ff453a',
  'e3b341': '#ffd60a', 'ffb547': '#ff9f0a', 'ffb340': '#ff9f0a', '9e6a03': '#ff9f0a',
  // текст
  'e6edf3': '#f5f5f7', 'e6f6ff': '#f5f5f7', 'c9d1d9': '#ebebf0', 'c3ccd6': '#d1d1d6', 'ffffff': '#ffffff',
  '8b949e': '#98989d', '9da7b3': '#98989d', '7d8b9f': '#8e8e93', '6e8fa9': '#8e8e93', '8fb3c7': '#98989d', '93a4b8': '#98989d',
  '6e7f99': '#636366', '56606d': '#636366', '6e7681': '#636366',
  // поверхности
  '080d14': '#1c1c1e', '0b0f17': '#2c2c2e', '0a0e14': '#2c2c2e', '05080d': '#1c1c1e', '0d1622': '#2c2c2e', '11263a': '#2c2c2e',
  '0f1824': '#2c2c2e', '161f2c': '#2c2c2e', '1a2331': '#3a3a3c', '0f2232': '#0a2a4a', '121923': '#2c2c2e', '2b3a52': '#48484a',
  '1f2937': '#3a3a3c', '30363d': '#3a3a3c', '243247': '#3a3a3c', '33425a': '#3a3a3c', '2a5a73': '#3a3a3c', '2a4766': '#3a3a3c',
  '2f6f99': '#48484a', '03050a': '#000000',
};
export const tone = v => {
  if (typeof v !== 'string' || v[0] !== '#' || (v.length !== 7 && v.length !== 9)) return v;
  const m = M[v.slice(1, 7).toLowerCase()];
  return m ? (v.length === 9 ? m + v.slice(7) : m) : v;
};
for (const prop of ['fillStyle', 'strokeStyle', 'shadowColor']) {
  const d = Object.getOwnPropertyDescriptor(CanvasRenderingContext2D.prototype, prop);
  if (d?.set) Object.defineProperty(CanvasRenderingContext2D.prototype, prop, { get: d.get, set(v) { d.set.call(this, tone(v)); }, configurable: true });
}
const acs = CanvasGradient.prototype.addColorStop;
CanvasGradient.prototype.addColorStop = function (o, c) { return acs.call(this, o, tone(c)); };
const setHex = THREE.Color.prototype.setHex;
THREE.Color.prototype.setHex = function (h, cs) {
  const m = M[(h >>> 0).toString(16).padStart(6, '0')];
  return setHex.call(this, m ? parseInt(m.slice(1), 16) : h, cs);
};
const setStyle = THREE.Color.prototype.setStyle;
THREE.Color.prototype.setStyle = function (s, cs) { return setStyle.call(this, tone(s), cs); };

// Шрифт как у Apple: SF Pro на устройствах Apple, иначе системный (Roboto на Quest)
export const FONT = (size, bold, mono) => `${bold ? '600 ' : '400 '}${size}px ${mono ? 'ui-monospace, "SF Mono", Menlo, monospace'
  : '-apple-system, "SF Pro Display", "Segoe UI Variable Display", system-ui, Roboto, sans-serif'}`;
