"use client";

import * as THREE from "three";
import { Dots, fit, floor } from "../dots";
import { PALETTE, Stage, approach, type SceneSetup } from "../stage";

export type Bar = { value: number; tone: "signal" | "agent" | "dim" };
export type DotColumnsState = { bars: Bar[] };

const LEVELS = 24;
const STEP = 0.1;
const WIDTH = 9;

/** One column of stacked points per data column, as tall as its value; they rise in a wave. */
const setup: SceneSetup<DotColumnsState> = ({ scene, camera, state, pointer, still }) => {
  const view = { target: new THREE.Vector3(0, 1.3, 0), direction: new THREE.Vector3(0, 0.3, 1), halfWidth: 5.2, halfHeight: 1.9, scene };
  let band: [number, number] = [8, 17];
  scene.fog = new THREE.Fog(0x070b14, 9, 17);
  const root = new THREE.Group();
  scene.add(root);

  const ground = new Dots(1400, { near: 8, far: 17 });
  floor(ground, PALETTE.line, { width: WIDTH + 2, depth: 3.2 });
  ground.commit();
  root.add(ground.points);

  let columns: Dots | null = null;
  let built = "";
  let height = 1;
  let reveal = 0;

  const build = (bars: Bar[]) => {
    if (columns) {
      root.remove(columns.points);
      columns.dispose();
    }
    columns = new Dots(Math.max(bars.length, 1) * ((LEVELS + 2) * 9 + 24), { near: 8, far: 17 });
    const spacing = Math.min(1.1, WIDTH / Math.max(bars.length, 1));
    bars.forEach((bar, i) => {
      const levels = 2 + Math.round(Math.max(0, Math.min(1, bar.value)) * LEVELS);
      const x0 = (i - (bars.length - 1) / 2) * spacing;
      const color = PALETTE[bar.tone];
      for (let level = 0; level < levels; level++) {
        const top = level === levels - 1;
        const alpha = top ? 1 : 0.35 + (level / levels) * 0.5;
        const order = (i / Math.max(bars.length, 1)) * 0.55 + (level / LEVELS) * 0.45;
        for (const dx of [-1, 0, 1])
          for (const dz of [-1, 0, 1])
            columns!.add(x0 + dx * 0.075, level * STEP + 0.05, dz * 0.075, top ? PALETTE.frost.clone().lerp(color, 0.35) : color, top ? 0.085 : 0.065, alpha, order);
      }
      // A footprint ring on the floor under each column.
      for (let k = 0; k < 24; k++) {
        const a = (k / 24) * Math.PI * 2;
        columns!.add(x0 + Math.cos(a) * 0.24, 0.01, Math.sin(a) * 0.24, color, 0.04, 0.45, (i / Math.max(bars.length, 1)) * 0.55);
      }
    });
    columns.commit();
    columns.resize(height, camera.fov);
    columns.setFog(...band);
    root.add(columns.points);
    reveal = 0;
  };

  let turn = 0;
  return {
    resize(_, h) {
      height = h;
      ground.resize(h, camera.fov);
      columns?.resize(h, camera.fov);
      band = fit(camera, { ...view, layers: [ground, columns] });
    },
    update(t, dt) {
      const calm = still();
      const bars = state().bars;
      const signature = bars.map((b) => `${b.value.toFixed(3)}${b.tone}`).join();
      if (signature !== built) {
        built = signature;
        build(bars);
      }
      reveal = approach(reveal, 1.05, 1.1, dt, calm);
      if (columns) columns.reveal = reveal;
      turn = approach(turn, pointer.x * 0.3 + (calm ? 0 : Math.sin(t * 0.15) * 0.22), 1.5, dt, calm);
      root.rotation.y = turn;
    },
  };
};

export default function DotColumns({ className, bars }: DotColumnsState & { className?: string }) {
  return <Stage setup={setup} state={{ bars }} className={className} fov={32} />;
}
