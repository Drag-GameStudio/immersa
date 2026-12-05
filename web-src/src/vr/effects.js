// Красота для VR: небо-туманность, голографический пол, энергетические связи, свечение рамок, лучи появления.
// Всё на шейдерах и без пост-обработки — чтобы Quest держал частоту кадров.
import * as THREE from 'three';

const NOISE = `
float hash(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float noise(vec3 x){ vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z); }`;

/** Небо: тёмный градиент + медленно дрейфующая туманность (в «быстром» режиме — только градиент). */
export function createSky(rich) {
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, fog: false,
    uniforms: { time: { value: 0 } },
    vertexShader: `varying vec3 vDir; void main(){ vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `uniform float time; varying vec3 vDir; ${NOISE}
      void main(){
        vec3 d = normalize(vDir); float h = d.y;
        vec3 col = mix(vec3(0.0), vec3(0.055, 0.055, 0.062), smoothstep(-0.2, 0.8, h));
        ${rich ? `
        float n = noise(d * 3.0 + vec3(time * 0.010, 0.0, 0.0)) * 0.6 + noise(d * 7.0 - vec3(0.0, time * 0.014, 0.0)) * 0.4;
        vec3 neb = mix(vec3(0.20, 0.06, 0.42), vec3(0.00, 0.30, 0.55), noise(d * 2.0 + 1.7));
        float band = smoothstep(0.45, 0.0, abs(h - 0.18 + 0.18 * sin(d.x * 2.3 + d.z)));
        col += vec3(0.04) * pow(n, 3.0) * band;
        col += vec3(0.03) * pow(max(0.0, 1.0 - abs(h)), 6.0);` : ''}
        gl_FragColor = vec4(col, 1.0);
      }`,
  });
  const m = new THREE.Mesh(new THREE.SphereGeometry(80, 32, 16), mat);
  m.renderOrder = -10;
  m.userData.update = t => { mat.uniforms.time.value = t; };
  return m;
}

/** Голографический пол: светящаяся сетка, радиальное затухание и бегущие волны. */
export function createFloor() {
  const mat = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false,
    uniforms: { time: { value: 0 }, color: { value: new THREE.Color(0x2f81f7) }, accent: { value: new THREE.Color(0xa371f7) } },
    vertexShader: `varying vec2 vXZ; void main(){ vXZ = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `uniform float time; uniform vec3 color; uniform vec3 accent; varying vec2 vXZ;
      void main(){
        vec2 p = vXZ * 2.0; vec2 g = abs(fract(p - 0.5) - 0.5) / fwidth(p);
        float line = 1.0 - min(min(g.x, g.y), 1.0);
        float r = length(vXZ);
        float fade = smoothstep(11.0, 0.5, r);
        float wave = exp(-pow((r - mod(time * 1.1, 12.0)) * 2.2, 2.0));
        float core = smoothstep(3.2, 0.0, r);
        vec3 col = vec3(0.56, 0.56, 0.58) * (line * 0.5 + 0.08);
        float a = (line * 0.16 + 0.05 + core * 0.05) * fade;
        gl_FragColor = vec4(col, a);
      }`,
  });
  const m = new THREE.Mesh(new THREE.CircleGeometry(12, 64), mat);
  m.rotation.x = -Math.PI / 2; m.position.y = 0.002;
  m.userData.update = t => { mat.uniforms.time.value = t; };
  return m;
}

/** Энергетическая связь: трубка с бегущими «импульсами» по направлению вызова. */
const FLOW_VS = `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
const FLOW_FS = `uniform vec3 color; uniform float time; uniform float opacity; uniform float speed; varying vec2 vUv;
  void main(){
    float f = fract(vUv.x * 5.0 - time * speed);
    float pulse = smoothstep(0.0, 0.08, f) * smoothstep(0.45, 0.12, f);
    float rim = pow(abs(sin(vUv.y * 3.14159)), 0.6);
    float a = (0.22 + pulse * 0.85) * rim * opacity;
    gl_FragColor = vec4(color * (0.7 + pulse * 1.3), a);
  }`;
export function createFlowMaterial(color) {
  return new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    uniforms: { color: { value: new THREE.Color(color) }, time: { value: 0 }, opacity: { value: 1 }, speed: { value: 0.9 } },
    vertexShader: FLOW_VS, fragmentShader: FLOW_FS,
  });
}
export class FlowCurve extends THREE.Curve {
  constructor(a, b, lift = 0.08) { super(); this.a = a; this.b = b; this.lift = lift; }
  getPoint(t, out = new THREE.Vector3()) { out.lerpVectors(this.a, this.b, t); out.y += Math.sin(Math.PI * t) * this.lift; return out; }
}

/** Светящаяся рамка вокруг карточки (одна текстура на цвет). */
const FRAME = {};
export function frameTexture(color) {
  if (FRAME[color]) return FRAME[color];
  const W = 256, H = 170, cv = document.createElement('canvas'); cv.width = W; cv.height = H;
  const ctx = cv.getContext('2d');
  ctx.shadowColor = color; ctx.shadowBlur = 8; ctx.strokeStyle = color; ctx.lineWidth = 3; ctx.globalAlpha = 0.55; // мягкий контур, без неона
  ctx.beginPath(); ctx.roundRect(30, 30, W - 60, H - 60, 18); ctx.stroke(); ctx.stroke();
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace;
  return (FRAME[color] = t);
}

/** Вертикальный луч света — когда появляется новая карточка. */
let beamTex = null;
export function createBeam(color) {
  if (!beamTex) {
    const cv = document.createElement('canvas'); cv.width = 4; cv.height = 128;
    const ctx = cv.getContext('2d'), g = ctx.createLinearGradient(0, 0, 0, 128);
    g.addColorStop(0, 'rgba(255,255,255,0)'); g.addColorStop(0.55, 'rgba(255,255,255,0.9)'); g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, 4, 128);
    beamTex = new THREE.CanvasTexture(cv);
  }
  const m = new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.16, 2.4, 24, 1, true),
    new THREE.MeshBasicMaterial({ map: beamTex, color, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
  return m;
}

/** Медленно вращающееся кольцо частиц вокруг пользователя (ощущение «рабочего пространства»). */
export function createOrbit(texture) {
  const n = 160, pos = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2, r = 2.9 + Math.sin(i * 7.3) * 0.12;
    pos.set([Math.cos(a) * r, 0.25 + Math.sin(i * 3.1) * 0.05, Math.sin(a) * r], i * 3);
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const p = new THREE.Points(g, new THREE.PointsMaterial({ size: 0.05, map: texture, color: 0x79b8ff, transparent: true, opacity: 0.8, depthWrite: false, blending: THREE.AdditiveBlending }));
  p.userData.update = t => { p.rotation.y = t * 0.03; };
  return p;
}
