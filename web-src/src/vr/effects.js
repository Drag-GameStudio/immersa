// The room around the person: a flat calm background, a floor of dots (the dots of the PC map), links and brackets.
// Everything is cheap to draw, so the Quest keeps its frame rate.
import * as THREE from 'three';

/** Background: the page colour, a little lighter at eye level. The noise removes bands on a dark gradient. */
export function createSky() {
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, fog: false,
    vertexShader: 'varying vec3 vDir; void main(){ vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `varying vec3 vDir;
      void main(){
        float h = normalize(vDir).y;
        vec3 col = mix(vec3(0.098, 0.108, 0.114), vec3(0.148, 0.162, 0.170), exp(-pow((h - 0.02) * 2.6, 2.0)));
        col += (fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5) / 255.0;
        gl_FragColor = vec4(col, 1.0);
      }`,
  });
  const m = new THREE.Mesh(new THREE.SphereGeometry(80, 32, 16), mat);
  m.renderOrder = -10;
  return m;
}

/** Floor: a grid of dots that fades with distance. It shows where the ground is and nothing more. */
export function createFloor() {
  const mat = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false,
    vertexShader: 'varying vec2 vXZ; void main(){ vXZ = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `varying vec2 vXZ;
      void main(){
        vec2 p = vXZ * 3.0; float d = length(fract(p - 0.5) - 0.5), w = length(fwidth(p));
        float dot_ = 1.0 - smoothstep(0.045, 0.045 + w, d);
        gl_FragColor = vec4(0.45, 0.50, 0.52, dot_ * 0.75 * smoothstep(8.0, 0.8, length(vXZ)));
      }`,
  });
  const m = new THREE.Mesh(new THREE.CircleGeometry(9, 48), mat);
  m.rotation.x = -Math.PI / 2; m.position.y = 0.002;
  return m;
}

/** A link: a flat line with a lighter stretch that moves in the direction of the call. */
export function createFlowMaterial(color) {
  return new THREE.ShaderMaterial({
    transparent: true, depthWrite: false,
    uniforms: { color: { value: new THREE.Color(color).convertLinearToSRGB() }, time: { value: 0 }, opacity: { value: 1 }, speed: { value: 0.6 } },
    vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `uniform vec3 color; uniform float time; uniform float opacity; uniform float speed; varying vec2 vUv;
      void main(){
        float f = fract(vUv.x * 2.0 - time * speed);
        float run = smoothstep(0.0, 0.25, f) * smoothstep(0.5, 0.25, f);
        gl_FragColor = vec4(mix(color, vec3(1.0), run * 0.35), min(1.0, (0.62 + run * 0.38) * opacity));
      }`,
  });
}

const wrapA = a => Math.atan2(Math.sin(a), Math.cos(a));
const angOf = p => Math.atan2(p.x, -p.z), radOf = p => Math.hypot(p.x, p.z);
/** A line around the viewer, slightly behind the tiles, so it never crosses the text of a tile that stands in between. */
export class FlowCurve extends THREE.Curve {
  constructor(a, b, bow = 0) { super(); this.set(a, b, bow); }
  set(a, b, bow = 0) {
    this.a0 = angOf(a); this.da = wrapA(angOf(b) - this.a0); this.r0 = radOf(a); this.dr = radOf(b) - this.r0; this.y0 = a.y; this.dy = b.y - a.y; this.bow = bow;
    this.back = 0.06 * Math.min(1, Math.abs(this.da) * 3); return this;
  }
  getPoint(t, out = new THREE.Vector3()) {
    const s = Math.sin(Math.PI * t), a = this.a0 + this.da * t + this.bow * s, r = this.r0 + this.dr * t + this.back * s, k = this.bow || Math.abs(this.da) < 0.1 ? t : t * t * (3 - 2 * t);
    return out.set(Math.sin(a) * r, this.y0 + this.dy * k, -Math.cos(a) * r);
  }
}
/** Where a link leaves a tile: the middle of the side that looks at the other tile (a little up or down, so several links spread out). */
const _r = new THREE.Vector3(), _u = new THREE.Vector3(), _q = new THREE.Quaternion(), _p1 = new THREE.Vector3(), _p2 = new THREE.Vector3(), _e1 = new THREE.Vector3(), _e2 = new THREE.Vector3();
function edge(mesh, p, dirX, dirY, w, h, out) {
  mesh.getWorldQuaternion(_q); _r.set(1, 0, 0).applyQuaternion(_q); _u.set(0, 1, 0).applyQuaternion(_q);
  return out.copy(p).addScaledVector(_r, dirX * w / 2).addScaledVector(_u, dirY * h / 2);
}
export function linkBetween(A, B, w, h, curve = new FlowCurve(new THREE.Vector3(0, 0, -1), new THREE.Vector3(1, 0, -1)), hB = h) {
  A.getWorldPosition(_p1); B.getWorldPosition(_p2);
  const da = wrapA(angOf(_p2) - angOf(_p1)), dy = _p2.y - _p1.y, out = 1 + 0.012 / w;
  if (Math.abs(da) * radOf(_p1) > w * 0.75) {
    const s = Math.sign(da), long = Math.abs(da) * radOf(_p1) > w * 2.6, k = long ? 0.55 : Math.max(-0.6, Math.min(0.6, dy * 0.9)); // a long link runs higher than the short ones
    return curve.set(edge(A, _p1, s * out, k, w, h, _e1), edge(B, _p2, -s * out, long ? 0.4 : -k * 0.7, w, hB, _e2), 0);
  }
  if (Math.abs(dy) < (h + hB) * 0.75) { const s = Math.sign(dy) || 1; return curve.set(edge(A, _p1, 0, s, w, h, _e1), edge(B, _p2, 0, -s, w, hB, _e2), 0); }
  const s = angOf(_p1) < 0 ? -1 : 1; // the same column with something in between: go around on the outer side
  return curve.set(edge(A, _p1, s * out, 0, w, h, _e1), edge(B, _p2, s * out, 0, w, hB, _e2), s * 0.045);
}

/** The brackets of the logo around a rectangle: the only sign of "selected" and "under the pointer". */
export function bracketGeometry(w, h, { gap = 0.014, len = 0.03, th = 0.005 } = {}) {
  const x = w / 2 + gap, y = h / 2 + gap, pos = [], idx = [];
  const bar = (x0, y0, x1, y1) => { const n = pos.length / 3; pos.push(x0, y0, 0, x1, y0, 0, x1, y1, 0, x0, y1, 0); idx.push(n, n + 1, n + 2, n, n + 2, n + 3); };
  for (const s of [-1, 1]) {
    const a = s * x, b = s * (x - th), c = s * (x - len), [l, r] = s < 0 ? [a, b] : [b, a], [m, q] = s < 0 ? [a, c] : [c, a];
    bar(l, -y, r, y); bar(m, y - th, q, y); bar(m, -y, q, -y + th);
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); return g;
}
export const createBrackets = (w, h, o) => {
  const m = new THREE.Mesh(bracketGeometry(w, h, o), new THREE.MeshBasicMaterial({ color: 0xb3aaff, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false }));
  m.visible = false; return m;
};
export const showBrackets = (m, k) => { m.material.opacity = k; m.visible = k > 0.02; };
