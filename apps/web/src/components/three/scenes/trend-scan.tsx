"use client";

import * as THREE from "three";
import { Dots, fit, floor, seeded } from "../dots";
import { PALETTE, Stage, approach, type SceneSetup } from "../stage";

export type ForecastStep = { value: number; lower: number; upper: number };
export type TrendScanState = { actual: number[]; forecast: ForecastStep[] };

const SPAN = 10;
const HEIGHT = 2.7;

/**
 * A measure over time as a scanned curve of points with curtains to the floor; the forecast
 * continues it, and its likely range appears as a cloud whose spread is the uncertainty.
 */
const setup: SceneSetup<TrendScanState> = ({ scene, camera, state, pointer, still }) => {
  const view = { target: new THREE.Vector3(0, 1.4, 0), direction: new THREE.Vector3(0, 0.2, 1), halfWidth: 5.8, halfHeight: 1.9, scene };
  scene.fog = new THREE.Fog(0x070b14, 9, 18);
  const { actual, forecast } = state();
  const values = [...actual, ...forecast.flatMap((f) => [f.lower, f.upper, f.value])];
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const steps = actual.length + forecast.length;
  const xAt = (i: number) => -SPAN / 2 + (SPAN * i) / Math.max(steps - 1, 1);
  const yAt = (v: number) => 0.25 + ((v - lo) / span) * HEIGHT;
  const orderAt = (x: number) => (x + SPAN / 2) / SPAN;

  const root = new THREE.Group();
  scene.add(root);
  const dots = new Dots(9000, { near: 8, far: 18 });
  floor(dots, PALETTE.line, { width: SPAN + 1.5, depth: 2.4 });

  const actualPoints = actual.map((v, i) => new THREE.Vector3(xAt(i), yAt(v), 0));
  if (actualPoints.length > 1) {
    const curve = new THREE.CatmullRomCurve3(actualPoints, false, "centripetal");
    for (const p of curve.getSpacedPoints(Math.max(actual.length * 14, 120)))
      dots.add(p.x, p.y, 0, PALETTE.signal, 0.06, 0.95, orderAt(p.x));
    // Curtains: a falling column of points under each observation.
    for (const p of actualPoints) {
      for (let y = p.y - 0.12; y > 0.05; y -= 0.12)
        dots.add(p.x, y, 0, PALETTE.signal, 0.04, 0.08 + (y / p.y) * 0.4, orderAt(p.x));
    }
  }

  const last = actualPoints.at(-1);
  if (last && forecast.length) {
    const ahead = [last, ...forecast.map((f, j) => new THREE.Vector3(xAt(actual.length + j), yAt(f.value), 0))];
    const curve = new THREE.CatmullRomCurve3(ahead, false, "centripetal");
    for (const p of curve.getSpacedPoints(forecast.length * 16))
      dots.add(p.x, p.y, 0, PALETTE.frost.clone().lerp(PALETTE.signal, 0.5), 0.05, 0.5, orderAt(p.x));
    const random = seeded(21);
    const half = SPAN / Math.max(steps - 1, 1) / 2;
    forecast.forEach((f, j) => {
      const x = xAt(actual.length + j);
      const low = yAt(f.lower);
      const high = yAt(f.upper);
      for (let k = 0; k < 110; k++) {
        const px = x + (random() * 2 - 1) * half;
        dots.add(px, low + random() * (high - low), (random() * 2 - 1) * 0.35, PALETTE.signal, 0.035, 0.22, orderAt(px));
      }
    });
  }
  if (last) {
    dots.add(last.x, last.y, 0, PALETTE.signal, 1.0, 0.12, orderAt(last.x));
    dots.add(last.x, last.y, 0, PALETTE.frost, 0.2, 1, orderAt(last.x));
  }
  dots.commit();
  root.add(dots.points);

  let reveal = 0;
  let turnY = 0;
  let turnX = 0;
  return {
    resize(_, height) {
      dots.resize(height, camera.fov);
      fit(camera, { ...view, layers: [dots] });
    },
    update(t, dt) {
      const calm = still();
      reveal = approach(reveal, 1.05, 0.9, dt, calm);
      dots.reveal = reveal;
      turnY = approach(turnY, pointer.x * 0.3 + (calm ? 0 : Math.sin(t * 0.12) * 0.22), 1.5, dt, calm);
      turnX = approach(turnX, -pointer.y * 0.1, 1.5, dt, calm);
      root.rotation.set(turnX, turnY, 0);
    },
  };
};

export default function TrendScan({ className, actual, forecast }: TrendScanState & { className?: string }) {
  return <Stage setup={setup} state={{ actual, forecast }} className={className} fov={32} />;
}
