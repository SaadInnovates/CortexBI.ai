"use client";

import * as THREE from "three";
import { Dots, fit, hairline, ring, seeded } from "../dots";
import { PALETTE, Stage, approach, type SceneSetup } from "../stage";

export type FlowState = { total: number; reached: number; done: boolean };

const PARTICLES = 900;

/**
 * The analysis pipeline as a stream of data passing through one gate per stage. The stream is
 * bright up to the stage being worked on and ghosted beyond it; finished gates stay lit.
 */
const setup: SceneSetup<FlowState> = ({ scene, camera, state, pointer, still }) => {
  const view = { target: new THREE.Vector3(0, 0, 0), direction: new THREE.Vector3(-0.75, 0.42, 1), halfWidth: 5.6, halfHeight: 2.1, scene };
  scene.fog = new THREE.Fog(0x070b14, 8, 17);
  const total = Math.max(state().total, 2);
  const stations = Array.from({ length: total }, (_, i) => {
    const x = -4.6 + (9.2 * i) / (total - 1);
    return new THREE.Vector3(x, Math.sin(i * 0.85) * 0.45, Math.cos(i * 0.85) * 0.9);
  });
  const curve = new THREE.CatmullRomCurve3(stations, false, "centripetal");
  const at = stations.map((_, i) => i / (total - 1)); // gates sit at even arc-length fractions (close enough)
  const root = new THREE.Group();
  scene.add(root);

  root.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getSpacedPoints(200)), hairline(PALETTE.line, 0.8)));

  const gates = stations.map((_, i) => {
    const point = curve.getPointAt(at[i]!);
    const tangent = curve.getTangentAt(at[i]!);
    const outline = ring(0.4, PALETTE.line, 1);
    const inner = ring(0.26, PALETTE.signal, 0);
    for (const r of [outline, inner]) {
      r.position.copy(point);
      r.lookAt(point.clone().add(tangent));
      root.add(r);
    }
    return { outline, inner, level: 0 };
  });

  const random = seeded(3);
  const particles = Array.from({ length: PARTICLES }, () => ({
    u: random(),
    speed: 0.025 + random() * 0.035,
    radius: Math.sqrt(random()) * 0.16,
    angle: random() * Math.PI * 2,
    spin: (random() - 0.5) * 1.5,
  }));
  const dots = new Dots(PARTICLES);
  particles.forEach(() => dots.add(0, 0, 0, PALETTE.signal, 0.055, 0));
  root.add(dots.points);

  const point = new THREE.Vector3();
  let progress = 0;
  let turnY = 0;
  let turnX = 0;
  return {
    resize(_, height) {
      dots.resize(height, camera.fov);
      fit(camera, { ...view, layers: [dots] });
    },
    update(t, dt) {
      const calm = still();
      const { reached, done } = state();
      const goal = done ? 1 : Math.max(0, reached) / (total - 1);
      progress = approach(progress, goal, 2.5, dt, calm);

      particles.forEach((p, i) => {
        if (!calm) p.u = (p.u + p.speed * dt * (p.u < progress ? 1 : 0.35)) % 1;
        curve.getPointAt(p.u, point);
        const a = p.angle + (calm ? 0 : t * p.spin);
        dots.write(i, point.x, point.y + Math.cos(a) * p.radius, point.z + Math.sin(a) * p.radius);
        const lit = p.u <= progress;
        const edge = Math.max(0, 1 - (p.u - progress) / 0.06);
        dots.setAlpha(i, lit ? 0.8 : 0.12 + 0.5 * edge);
        dots.setColor(i, lit ? PALETTE.signal : PALETTE.dim);
      });
      dots.commit();

      gates.forEach((gate, i) => {
        const finished = done || i < reached;
        const current = !done && i === reached;
        gate.level = approach(gate.level, finished ? 1 : current ? 0.7 : 0, 4, dt, calm);
        const outline = gate.outline.material as THREE.LineBasicMaterial;
        outline.color.lerpColors(PALETTE.line, PALETTE.signal, gate.level);
        const inner = gate.inner.material as THREE.LineBasicMaterial;
        inner.opacity = current ? 0.5 + (calm ? 0 : Math.sin(t * 4) * 0.3) : finished ? 0.6 : 0;
        gate.inner.scale.setScalar(current && !calm ? 1 + Math.sin(t * 4) * 0.12 : 1);
      });

      turnY = approach(turnY, pointer.x * 0.25 + (calm ? 0 : Math.sin(t * 0.1) * 0.12), 1.5, dt, calm);
      turnX = approach(turnX, -pointer.y * 0.12, 1.5, dt, calm);
      root.rotation.set(turnX, turnY, 0);
    },
  };
};

export default function Flow({ className, ...state }: FlowState & { className?: string }) {
  return <Stage setup={setup} state={state} className={className} fov={34} />;
}
