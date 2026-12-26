import * as THREE from "three";
import { isLight } from "./stage";

const vertexShader = /* glsl */ `
  uniform float uScale;
  uniform float uNear;
  uniform float uFar;
  uniform float uReveal;
  attribute vec3 aColor;
  attribute float aSize;
  attribute float aAlpha;
  attribute float aOrder;
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;
    float depth = -mv.z;
    gl_PointSize = max(aSize * uScale / depth, 1.0);
    float fog = 1.0 - smoothstep(uNear, uFar, depth);
    float reveal = smoothstep(aOrder - 0.04, aOrder, uReveal);
    vAlpha = aAlpha * fog * reveal;
    vColor = aColor;
  }
`;

const fragmentShader = /* glsl */ `
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    if (d > 0.5) discard;
    float a = 1.0 - smoothstep(0.1, 0.5, d);
    gl_FragColor = vec4(vColor, a * vAlpha);
  }
`;

/** Soft, depth-faded points: the one primitive every scene is drawn with. */
export class Dots {
  readonly points: THREE.Points;
  readonly material: THREE.ShaderMaterial;
  private readonly position: THREE.BufferAttribute;
  private readonly color: THREE.BufferAttribute;
  private readonly size: THREE.BufferAttribute;
  private readonly alpha: THREE.BufferAttribute;
  private readonly order: THREE.BufferAttribute;
  count = 0;

  constructor(
    readonly capacity: number,
    { near = 6, far = 20, additive = true }: { near?: number; far?: number; additive?: boolean } = {},
  ) {
    const geometry = new THREE.BufferGeometry();
    const attribute = (size: number) => new THREE.BufferAttribute(new Float32Array(capacity * size), size);
    this.position = attribute(3);
    this.color = attribute(3);
    this.size = attribute(1);
    this.alpha = attribute(1);
    this.order = attribute(1);
    geometry.setAttribute("position", this.position);
    geometry.setAttribute("aColor", this.color);
    geometry.setAttribute("aSize", this.size);
    geometry.setAttribute("aAlpha", this.alpha);
    geometry.setAttribute("aOrder", this.order);
    geometry.setDrawRange(0, 0);
    this.material = new THREE.ShaderMaterial({
      vertexShader,
      fragmentShader,
      uniforms: {
        uScale: { value: 600 },
        uNear: { value: near },
        uFar: { value: far },
        uReveal: { value: 1 },
      },
      transparent: true,
      depthWrite: false,
      blending: additive && !isLight() ? THREE.AdditiveBlending : THREE.NormalBlending,
    });
    this.points = new THREE.Points(geometry, this.material);
    this.points.frustumCulled = false;
  }

  /** Appends a point and returns its index. */
  add(x: number, y: number, z: number, color: THREE.Color, size: number, alpha: number, order = 0): number {
    const i = this.count++;
    this.write(i, x, y, z);
    const c = srgb(color);
    this.color.setXYZ(i, c.r, c.g, c.b);
    this.size.setX(i, size);
    this.alpha.setX(i, alpha);
    this.order.setX(i, order);
    this.points.geometry.setDrawRange(0, this.count);
    return i;
  }

  write(i: number, x: number, y: number, z: number) {
    this.position.setXYZ(i, x, y, z);
  }

  setAlpha(i: number, alpha: number) {
    this.alpha.setX(i, alpha);
  }

  setSize(i: number, size: number) {
    this.size.setX(i, size);
  }

  setColor(i: number, color: THREE.Color) {
    const c = srgb(color);
    this.color.setXYZ(i, c.r, c.g, c.b);
  }

  /** Call after changing points in a frame. */
  commit({ position = true, style = true } = {}) {
    if (position) this.position.needsUpdate = true;
    if (style) {
      this.color.needsUpdate = true;
      this.size.needsUpdate = true;
      this.alpha.needsUpdate = true;
    }
  }

  /** Keeps point sizes in world units as the canvas resizes. */
  resize(height: number, fov: number) {
    const ratio = Math.min(window.devicePixelRatio, 2);
    this.material.uniforms.uScale!.value = (height * ratio) / (2 * Math.tan((fov * Math.PI) / 360));
  }

  setFog(near: number, far: number) {
    this.material.uniforms.uNear!.value = near;
    this.material.uniforms.uFar!.value = far;
  }

  set reveal(value: number) {
    this.material.uniforms.uReveal!.value = value;
  }

  dispose() {
    this.points.geometry.dispose();
    this.material.dispose();
  }
}

// Shader output is written as-is, so convert the (linear) palette colours to sRGB first.
const scratch = new THREE.Color();
function srgb(color: THREE.Color) {
  return scratch.copy(color).convertLinearToSRGB();
}

/** Thin additive lines that fade with the scene fog. */
export function hairline(color: THREE.Color, opacity: number) {
  return new THREE.LineBasicMaterial({
    color,
    transparent: true,
    opacity,
    depthWrite: false,
    blending: isLight() ? THREE.NormalBlending : THREE.AdditiveBlending,
  });
}

/** A camera-facing circle outline. */
export function ring(radius: number, color: THREE.Color, opacity: number, arc = Math.PI * 2) {
  const points = Array.from({ length: 97 }, (_, i) => {
    const a = (i / 96) * arc;
    return new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius, 0);
  });
  return new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), hairline(color, opacity));
}

/** Deterministic random numbers, so a scene looks the same on every visit. */
export function seeded(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function gaussian(random: () => number) {
  const u = Math.max(random(), 1e-9);
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * random());
}

/** A faint floor of dots. */
export function floor(dots: Dots, color: THREE.Color, { width = 12, depth = 5, step = 0.32, y = 0 } = {}) {
  for (let x = -width / 2; x <= width / 2 + 1e-6; x += step) {
    for (let z = -depth / 2; z <= depth / 2 + 1e-6; z += step) dots.add(x, y, z, color, 0.04, 0.35);
  }
}

/**
 * Places the camera along `direction` from `target`, just far enough that a box of
 * halfWidth x halfHeight fits the canvas at any aspect ratio, and keeps the fog band around
 * the subject. Returns the [near, far] fog distances for point layers created later.
 */
export function fit(
  camera: THREE.PerspectiveCamera,
  { target, direction, halfWidth, halfHeight, scene, layers = [], depth = [4, 7] }: {
    target: THREE.Vector3;
    direction: THREE.Vector3;
    halfWidth: number;
    halfHeight: number;
    scene: THREE.Scene;
    layers?: (Dots | null)[];
    depth?: [number, number];
  },
): [number, number] {
  const tan = Math.tan((camera.fov * Math.PI) / 360);
  const distance = Math.max(halfHeight / tan, halfWidth / (tan * camera.aspect));
  camera.position.copy(direction).normalize().multiplyScalar(distance).add(target);
  camera.lookAt(target);
  const band: [number, number] = [Math.max(distance - depth[0], 0.1), distance + depth[1]];
  if (scene.fog instanceof THREE.Fog) [scene.fog.near, scene.fog.far] = band;
  for (const layer of layers) layer?.setFog(...band);
  return band;
}
