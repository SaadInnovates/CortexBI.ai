"use client";

import * as THREE from "three";
import { Dots, fit, hairline, ring, seeded } from "../dots";
import { PALETTE, Stage, approach, type SceneSetup } from "../stage";

export type NetworkState = {
  /** Specialists working right now: "data_analyst", "chart_designer". */
  active: string[];
  /** The lead agent is planning or writing. */
  leadActive?: boolean;
  /** Cycle through a sample delegation instead of following live state. */
  demo?: boolean;
};

const STREAM = 12;

/**
 * The agent team as a network: a lead agent delegates to a data analyst and a chart designer,
 * which query the dataset. Data streams along a connection while that agent works, over a
 * faint mesh of the wider model network.
 */
const setup: SceneSetup<NetworkState> = ({ scene, camera, state, pointer, still }) => {
  const view = { target: new THREE.Vector3(0, -0.1, 0), direction: new THREE.Vector3(0, 0.04, 1), halfWidth: 6.0, halfHeight: 2.9, scene };
  scene.fog = new THREE.Fog(0x070b14, 9, 18);
  const random = seeded(5);
  const root = new THREE.Group();
  scene.add(root);

  // Background mesh: many small nodes, each linked to its two nearest.
  const mesh = new Dots(240);
  const nodes = Array.from({ length: 140 }, () => {
    const v = new THREE.Vector3(random() * 2 - 1, random() * 2 - 1, random() * 2 - 1);
    return v.set(v.x * 5.6, v.y * 2.8, v.z * 2.6);
  });
  nodes.forEach((v) => mesh.add(v.x, v.y, v.z, PALETTE.signal, 0.05, 0.3));
  const links: number[] = [];
  nodes.forEach((a, i) => {
    nodes
      .map((b, j) => ({ j, d: a.distanceToSquared(b) }))
      .filter(({ j }) => j !== i)
      .sort((x, y) => x.d - y.d)
      .slice(0, 2)
      .forEach(({ j }) => links.push(a.x, a.y, a.z, nodes[j]!.x, nodes[j]!.y, nodes[j]!.z));
  });
  const linkGeometry = new THREE.BufferGeometry();
  linkGeometry.setAttribute("position", new THREE.Float32BufferAttribute(links, 3));
  root.add(new THREE.LineSegments(linkGeometry, hairline(PALETTE.signal, 0.028)));

  // The four principal nodes.
  const at = {
    lead: new THREE.Vector3(0, 1.55, 0.6),
    data_analyst: new THREE.Vector3(-2.9, -0.25, 0.4),
    chart_designer: new THREE.Vector3(2.9, -0.25, -0.2),
    data: new THREE.Vector3(0, -2.0, 0.2),
  };
  const tone = { lead: PALETTE.signal, data_analyst: PALETTE.agent, chart_designer: PALETTE.agent };
  const key = new Dots(80);
  const principal = (["lead", "data_analyst", "chart_designer"] as const).map((name) => {
    const p = at[name];
    const glow = key.add(p.x, p.y, p.z, tone[name], 2.2, 0.08);
    key.add(p.x, p.y, p.z, tone[name], 0.36, 1);
    key.add(p.x, p.y, p.z, PALETTE.frost, 0.13, 0.95);
    const outline = ring(0.55, tone[name], 0.7);
    const arc = ring(0.78, tone[name], 0, Math.PI * 1.2);
    outline.position.copy(p);
    arc.position.copy(p);
    root.add(outline, arc);
    return { name, glow, outline, arc, level: 0 };
  });
  // The dataset: a small lattice of cells.
  for (let x = -2; x <= 2; x++)
    for (let y = 0; y < 3; y++)
      for (let z = -1; z <= 1; z++)
        key.add(at.data.x + x * 0.2, at.data.y + y * 0.18, at.data.z + z * 0.2, PALETTE.frost, 0.075, 0.7);
  key.commit();
  root.add(mesh.points, key.points);
  mesh.commit();

  const edges = (
    [
      ["lead", "data_analyst", "data_analyst"],
      ["lead", "chart_designer", "chart_designer"],
      ["data_analyst", "data", "data_analyst"],
      ["chart_designer", "data", "chart_designer"],
    ] as const
  ).map(([from, to, agent]) => {
    const a = at[from];
    const b = at[to];
    const control = a.clone().add(b).multiplyScalar(0.5).add(new THREE.Vector3(0, 0.5, 0.9));
    const curve = new THREE.QuadraticBezierCurve3(a, control, b);
    const material = hairline(PALETTE.signal, 0.25);
    root.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(48)), material));
    return { curve, material, agent, level: 0 };
  });
  const stream = new Dots(edges.length * STREAM);
  edges.forEach(() => {
    for (let k = 0; k < STREAM; k++) stream.add(0, 0, 0, PALETTE.agent, 0.1, 0);
  });
  root.add(stream.points);

  const all = [mesh, key, stream];
  let tiltX = 0;
  let tiltY = 0;
  const point = new THREE.Vector3();

  return {
    resize(_, height) {
      all.forEach((d) => d.resize(height, camera.fov));
      fit(camera, { ...view, layers: all });
    },
    update(t, dt) {
      const calm = still();
      const current = state();
      let active = current.active;
      let leadActive = current.leadActive ?? false;
      if (current.demo) {
        const phase = calm ? 2 : t % 10;
        active = [
          ...(phase > 1.2 && phase < 5.5 ? ["data_analyst"] : []),
          ...(phase > 2.8 && phase < 7.2 ? ["chart_designer"] : []),
        ];
        leadActive = phase < 1.2 || phase > 7.6;
      }

      for (const node of principal) {
        const on = node.name === "lead" ? leadActive : active.includes(node.name);
        node.level = approach(node.level, on ? 1 : 0, 4, dt, calm);
        node.outline.lookAt(camera.position);
        node.arc.lookAt(camera.position);
        node.arc.rotateZ(calm ? 0 : t * 1.4);
        (node.arc.material as THREE.LineBasicMaterial).opacity = 0.7 * node.level;
        key.setAlpha(node.glow, 0.06 + node.level * (0.12 + (calm ? 0 : Math.sin(t * 4) * 0.04)));
      }

      edges.forEach((edge, e) => {
        edge.level = approach(edge.level, active.includes(edge.agent) ? 1 : 0, 4, dt, calm);
        edge.material.color.lerpColors(PALETTE.signal, PALETTE.agent, edge.level);
        edge.material.opacity = 0.22 + edge.level * 0.6;
        for (let k = 0; k < STREAM; k++) {
          const f = calm ? (k + 0.5) / STREAM : (t * 0.35 + k / STREAM) % 1;
          edge.curve.getPoint(f, point);
          const i = e * STREAM + k;
          stream.write(i, point.x, point.y, point.z);
          stream.setAlpha(i, edge.level * Math.sin(f * Math.PI) * 0.95);
        }
      });
      key.commit({ position: false });
      stream.commit();

      tiltY = approach(tiltY, pointer.x * 0.35 + (calm ? 0 : Math.sin(t * 0.12) * 0.18), 1.5, dt, calm);
      tiltX = approach(tiltX, -pointer.y * 0.15, 1.5, dt, calm);
      root.rotation.set(tiltX, tiltY, 0);
    },
  };
};

export default function Network({ className, ...state }: NetworkState & { className?: string }) {
  return <Stage setup={setup} state={state} className={className} fov={36} />;
}
