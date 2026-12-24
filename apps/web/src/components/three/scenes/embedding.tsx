"use client";

import * as THREE from "three";
import { Dots, fit, gaussian, hairline, seeded } from "../dots";
import { PALETTE, Stage, approach, type SceneSetup } from "../stage";

const NEIGHBOURS = 14;
const PERIOD = 4.2;

/**
 * An embedding space: records as points that group into clusters by similarity. Every few
 * seconds a query point lights up and reaches for its nearest neighbours, the way semantic
 * retrieval finds related rows.
 */
const setup: SceneSetup<null> = ({ scene, camera, pointer, still }) => {
  const view = { target: new THREE.Vector3(0, 0, 0), direction: new THREE.Vector3(0, 0.06, 1), halfWidth: 4.9, halfHeight: 3.6, scene };
  scene.fog = new THREE.Fog(0x070b14, 9, 20);
  const random = seeded(11);
  const root = new THREE.Group();
  root.rotation.x = 0.12;
  scene.add(root);

  const field = new Dots(5200, { near: 9, far: 20 });
  const clusters = Array.from({ length: 7 }, (_, k) => {
    const direction = new THREE.Vector3(gaussian(random), gaussian(random) * 0.6, gaussian(random)).normalize();
    const center = direction.multiplyScalar(2.2 + random() * 1.6);
    const spread = 0.38 + random() * 0.32;
    const tone = k === 2 || k === 5 ? PALETTE.agent : PALETTE.signal;
    const members: THREE.Vector3[] = [];
    for (let i = 0; i < 480; i++) {
      const p = new THREE.Vector3(
        center.x + gaussian(random) * spread,
        center.y + gaussian(random) * spread * 0.8,
        center.z + gaussian(random) * spread,
      );
      members.push(p);
      const color = tone.clone().lerp(PALETTE.frost, random() * 0.3);
      field.add(p.x, p.y, p.z, color, 0.035 + random() * 0.045, 0.25 + random() * 0.5);
    }
    return members;
  });
  // Unclustered records: sparse, faint.
  for (let i = 0; i < 1500; i++) {
    const p = new THREE.Vector3(gaussian(random), gaussian(random) * 0.7, gaussian(random)).multiplyScalar(3.2);
    field.add(p.x, p.y, p.z, PALETTE.dim, 0.03, 0.18);
  }
  field.commit();
  root.add(field.points);

  // The query and its neighbours.
  const focus = new Dots(NEIGHBOURS + 2, { near: 9, far: 20 });
  const query = focus.add(0, 0, 0, PALETTE.frost, 0.2, 0);
  const halo = focus.add(0, 0, 0, PALETTE.signal, 1.1, 0);
  const neighbourIndex = Array.from({ length: NEIGHBOURS }, () => focus.add(0, 0, 0, PALETTE.signal, 0.11, 0));
  root.add(focus.points);

  const rayPositions = new Float32Array(NEIGHBOURS * 6);
  const rayGeometry = new THREE.BufferGeometry();
  rayGeometry.setAttribute("position", new THREE.BufferAttribute(rayPositions, 3));
  const rayMaterial = hairline(PALETTE.signal, 0);
  root.add(new THREE.LineSegments(rayGeometry, rayMaterial));

  let round = -1;
  let origin = new THREE.Vector3();
  let targets: THREE.Vector3[] = [];
  const pick = (n: number) => {
    const pickRandom = seeded(97 + n * 13);
    const members = clusters[Math.floor(pickRandom() * clusters.length)]!;
    origin = members[Math.floor(pickRandom() * members.length)]!;
    targets = members
      .filter((p) => p !== origin)
      .map((p) => ({ p, d: p.distanceToSquared(origin) }))
      .sort((a, b) => a.d - b.d)
      .slice(0, NEIGHBOURS)
      .map(({ p }) => p);
  };

  let spinX = 0.12;
  let spinY = 0;
  let tilt = 0;
  return {
    resize(_, height) {
      field.resize(height, camera.fov);
      focus.resize(height, camera.fov);
      fit(camera, { ...view, layers: [field, focus] });
    },
    update(t, dt) {
      const calm = still();
      const n = calm ? 0 : Math.floor(t / PERIOD);
      if (n !== round) {
        round = n;
        pick(n);
      }
      const phase = calm ? 0.5 : (t % PERIOD) / PERIOD;
      const reach = Math.min(1, phase / 0.3);
      const fade = phase < 0.08 ? phase / 0.08 : phase > 0.8 ? Math.max(0, (1 - phase) / 0.2) : 1;

      focus.write(query, origin.x, origin.y, origin.z);
      focus.write(halo, origin.x, origin.y, origin.z);
      focus.setAlpha(query, fade);
      focus.setAlpha(halo, 0.12 * fade);
      targets.forEach((p, i) => {
        const lit = reach > (i + 1) / (NEIGHBOURS + 1) ? fade : 0;
        focus.write(neighbourIndex[i]!, p.x, p.y, p.z);
        focus.setAlpha(neighbourIndex[i]!, 0.9 * lit);
        const end = origin.clone().lerp(p, reach);
        rayPositions.set([origin.x, origin.y, origin.z, end.x, end.y, end.z], i * 6);
      });
      focus.commit();
      rayGeometry.attributes.position!.needsUpdate = true;
      rayMaterial.opacity = 0.5 * fade;

      spinY = calm ? 0.6 : spinY + dt * 0.03;
      spinX = approach(spinX, 0.12 - pointer.y * 0.15, 2, dt, calm);
      tilt = approach(tilt, pointer.x * 0.25, 2, dt, calm);
      root.rotation.set(spinX, spinY + tilt, 0);
    },
  };
};

export default function Embedding({ className }: { className?: string }) {
  return <Stage setup={setup} state={null} className={className} fov={32} />;
}
