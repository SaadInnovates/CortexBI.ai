"use client";

import { useTheme, type Theme } from "@/components/theme-toggle";
import { useEffect, useRef } from "react";
import * as THREE from "three";

export type SceneContext<S> = {
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  /** The latest props-driven state; read it every frame instead of rebuilding the scene. */
  state: () => S;
  /** Pointer position over the canvas, -1..1 on each axis (0,0 when outside). */
  pointer: THREE.Vector2;
  /** True when the user prefers reduced motion: show the settled end state, no movement. */
  still: () => boolean;
};

export type SceneHandle = {
  /** Called once per frame with elapsed seconds; with reduced motion, called once with t = 0. */
  update: (t: number, dt: number) => void;
  resize?: (width: number, height: number) => void;
};

export type SceneSetup<S> = (ctx: SceneContext<S>) => SceneHandle;

function disposeScene(scene: THREE.Scene) {
  scene.traverse((object) => {
    const mesh = object as THREE.Mesh;
    mesh.geometry?.dispose();
    const material = mesh.material as THREE.Material | THREE.Material[] | undefined;
    if (Array.isArray(material)) material.forEach((m) => m.dispose());
    else material?.dispose();
  });
}

/**
 * A decorative WebGL canvas. Renders only while visible on screen and the tab is shown,
 * caps the pixel ratio, draws a single still frame for reduced motion, and frees GPU memory
 * on unmount. If WebGL is unavailable it renders nothing: the page never depends on it.
 */
export function Stage<S>({
  setup,
  state,
  className,
  fov = 35,
  cameraZ = 10,
}: {
  setup: SceneSetup<S>;
  state: S;
  className?: string;
  fov?: number;
  cameraZ?: number;
}) {
  const host = useRef<HTMLDivElement>(null);
  const latest = useRef(state);
  const theme = useTheme();
  const redraw = useRef<() => void>(() => {});

  useEffect(() => {
    latest.current = state;
    redraw.current(); // a paused or still canvas still shows the new state
  }, [state]);

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    applyPalette(theme); // scenes read PALETTE while they build, so a theme change rebuilds them

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
    } catch {
      return; // no WebGL: leave the space empty
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.domElement.style.display = "block";
    element.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(fov, 1, 0.1, 100);
    camera.position.set(0, 0, cameraZ);
    const pointer = new THREE.Vector2();
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    const handle = setup({ scene, camera, state: () => latest.current, pointer, still: () => reduced.matches });

    // Elapsed seconds while running; pauses with the loop so animations resume where they stopped.
    let elapsed = 0;
    let last = 0;
    let frame = 0;
    let onScreen = false;

    const draw = (t: number, dt: number) => {
      handle.update(t, dt);
      renderer.render(scene, camera);
    };

    const resize = () => {
      const { width, height } = element.getBoundingClientRect();
      if (!width || !height) return;
      renderer.setSize(width, height, false);
      renderer.domElement.style.width = `${width}px`;
      renderer.domElement.style.height = `${height}px`;
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      handle.resize?.(width, height);
      if (reduced.matches || !frame) draw(elapsed, 0);
    };

    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      const dt = Math.min((now - last) / 1000, 0.1);
      last = now;
      elapsed += dt;
      draw(elapsed, dt);
    };

    const sync = () => {
      const run = onScreen && !document.hidden && !reduced.matches;
      if (run && !frame) {
        last = performance.now();
        frame = requestAnimationFrame(loop);
      } else if (!run && frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      if (reduced.matches) draw(0, 0);
    };

    redraw.current = () => {
      if (!frame) draw(elapsed, 0);
    };

    const onPointer = (event: PointerEvent) => {
      const box = element.getBoundingClientRect();
      pointer.set(((event.clientX - box.left) / box.width) * 2 - 1, -(((event.clientY - box.top) / box.height) * 2 - 1));
    };
    const onLeave = () => pointer.set(0, 0);

    const sizeObserver = new ResizeObserver(resize);
    sizeObserver.observe(element);
    const viewObserver = new IntersectionObserver(([entry]) => {
      onScreen = entry?.isIntersecting ?? false;
      sync();
    });
    viewObserver.observe(element);
    document.addEventListener("visibilitychange", sync);
    reduced.addEventListener("change", sync);
    element.addEventListener("pointermove", onPointer);
    element.addEventListener("pointerleave", onLeave);
    resize();

    return () => {
      cancelAnimationFrame(frame);
      sizeObserver.disconnect();
      viewObserver.disconnect();
      document.removeEventListener("visibilitychange", sync);
      reduced.removeEventListener("change", sync);
      element.removeEventListener("pointermove", onPointer);
      element.removeEventListener("pointerleave", onLeave);
      redraw.current = () => {};
      disposeScene(scene);
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [setup, fov, cameraZ, theme]);

  return <div ref={host} aria-hidden="true" className={className} />;
}

/**
 * Scene colours. Dark: the glowing accents the scenes were drawn with. Light: ink and ember
 * on the pale page, drawn with normal blending (additive glow vanishes on white).
 */
const PALETTES: Record<Theme, Record<"signal" | "agent" | "flare" | "ok" | "frost" | "dim" | "line", string>> = {
  dark: {
    signal: "#ff6a33",
    agent: "#a291f7",
    flare: "#f2a93b",
    ok: "#5fd4a0",
    frost: "#f2f2f4",
    dim: "#5d5d66",
    line: "#38383f",
  },
  light: {
    signal: "#e2440f",
    agent: "#6a4ce2",
    flare: "#a86400",
    ok: "#127a45",
    frost: "#111114",
    dim: "#a3a3ad",
    line: "#cfcfd6",
  },
};

export const PALETTE = Object.fromEntries(
  Object.entries(PALETTES.dark).map(([k, v]) => [k, new THREE.Color(v)]),
) as Record<keyof (typeof PALETTES)["dark"], THREE.Color>;

let lightTheme = false;
/** True while the light theme is in effect: scenes draw with normal blending instead of additive. */
export const isLight = () => lightTheme;

function applyPalette(theme: Theme) {
  lightTheme = theme === "light";
  for (const [k, v] of Object.entries(PALETTES[theme])) PALETTE[k as keyof typeof PALETTE].set(v);
}

/** Ease toward a target at a frame-rate independent speed; jumps straight there when still. */
export const approach = (current: number, target: number, rate: number, dt: number, still = false) =>
  still ? target : current + (target - current) * (1 - Math.exp(-rate * dt));
