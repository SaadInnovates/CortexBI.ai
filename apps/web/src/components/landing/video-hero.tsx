"use client";

import { HERO_POSTER_URL, HERO_VIDEO_URL } from "@/lib/media";
import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

// Where each part of the hero video starts, in seconds, and what it shows.
const CHAPTERS = [
  {
    at: 0,
    label: "Your data",
    title: "Your data comes in.",
    body: "A CSV, Excel, Parquet or JSON file, or tables imported from a database or an API.",
  },
  {
    at: 9,
    label: "Structure",
    title: "It gets structure.",
    body: "Each column gets a role, like time, measure, category or customer, so the analysis knows what to add up and what to group by.",
  },
  {
    at: 16,
    label: "Patterns",
    title: "Patterns surface.",
    body: "What changed, by how much, and what drove it. In the sample data: December revenue up 24.5%, 68% of it from one product.",
  },
  {
    at: 22,
    label: "Forecast",
    title: "What comes next.",
    body: "Every metric gets a forecast with a likely range, and a note on how accurate the method was on past data.",
  },
  {
    at: 27,
    label: "Agents",
    title: "Agents answer your questions.",
    body: "A lead agent plans, specialists write read-only SQL and draw charts, and every number links to the query behind it.",
  },
] as const;
const STILL_AT = 19; // the bar chart: one frame that tells the story, for reduced motion

const chapterAt = (t: number) => Math.max(0, CHAPTERS.findLastIndex((c) => t >= c.at));
const pad = (n: number) => String(n).padStart(2, "0");

/**
 * A full-screen video that plays on a loop behind the hero. The headline and buttons stay put;
 * a caption at the bottom follows the video's chapters, with a progress bar you can click to jump
 * to one, and a pause button. Grayscale in both themes: ink on paper in light mode (the video
 * inverted), light on black in dark mode. It pauses while off screen. Reduced motion: one still
 * frame, no autoplay.
 */
export function VideoHero({ nav, intro }: { nav: ReactNode; intro: ReactNode }) {
  const section = useRef<HTMLElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const fills = useRef<(HTMLSpanElement | null)[]>([]);
  const [chapter, setChapter] = useState(0);
  const [paused, setPaused] = useState(false); // the visitor's choice, not the browser's
  const [reduced, setReduced] = useState(false);

  // Draw the progress bar every frame from the video's own clock, and track the chapter.
  useEffect(() => {
    const el = video.current;
    if (!el) return;
    let frame = 0;
    const draw = () => {
      const t = el.currentTime;
      const end = el.duration || 39;
      CHAPTERS.forEach((c, i) => {
        const next = CHAPTERS[i + 1]?.at ?? end;
        const p = Math.min(Math.max((t - c.at) / (next - c.at), 0), 1);
        const bar = fills.current[i];
        if (bar) bar.style.transform = `scaleX(${p})`;
      });
      setChapter(chapterAt(t));
      frame = el.paused ? 0 : requestAnimationFrame(draw);
    };
    const start = () => {
      if (!frame) frame = requestAnimationFrame(draw);
    };
    el.addEventListener("play", start);
    el.addEventListener("seeked", draw);
    el.addEventListener("loadedmetadata", draw);
    if (!el.paused) start();
    return () => {
      cancelAnimationFrame(frame);
      el.removeEventListener("play", start);
      el.removeEventListener("seeked", draw);
      el.removeEventListener("loadedmetadata", draw);
    };
  }, []);

  // Play only while the hero is on screen, the visitor hasn't paused it, and motion is welcome.
  useEffect(() => {
    const el = video.current;
    const box = section.current;
    if (!el || !box) return;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = true;

    const sync = () => {
      setReduced(motion.matches);
      if (motion.matches) {
        el.pause();
        const still = () => (el.currentTime = STILL_AT);
        if (el.readyState >= 1) still();
        else el.addEventListener("loadedmetadata", still, { once: true });
      } else if (visible && !paused) {
        el.play().catch(() => {}); // autoplay refused: the poster stays, the play button still works
      } else {
        el.pause();
      }
    };

    const seen = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      sync();
    });
    seen.observe(box);
    motion.addEventListener("change", sync);
    sync();
    return () => {
      seen.disconnect();
      motion.removeEventListener("change", sync);
    };
  }, [paused]);

  const jump = (i: number) => {
    const el = video.current;
    if (el) el.currentTime = CHAPTERS[i].at + 0.05;
  };

  const now = CHAPTERS[chapter];

  return (
    <section
      ref={section}
      aria-label="Introduction"
      className="relative h-dvh min-h-[40rem] overflow-hidden bg-deep text-frost"
    >
      <video
        ref={video}
        className="absolute inset-0 size-full object-cover grayscale invert contrast-[1.3] brightness-[1.05] dark:invert-0 dark:contrast-[1.1] dark:brightness-100"
        poster={HERO_POSTER_URL}
        autoPlay
        muted
        loop
        playsInline
        preload="auto"
        aria-hidden="true"
        tabIndex={-1}
      >
        <source src={HERO_VIDEO_URL} type="video/mp4" />
      </video>

      {/* Keeps the text legible: dark on the left where it sits, and under the nav. */}
      <div aria-hidden className="hero-scrim absolute inset-0" />

      <div className="relative z-10">{nav}</div>

      <div className="absolute inset-x-0 top-[46%] z-10 mx-auto w-full max-w-[80rem] -translate-y-1/2 px-5 sm:px-8">
        <div className="max-w-[44rem]">{intro}</div>
      </div>

      {/* What the video is showing right now. */}
      <div className="absolute inset-x-0 bottom-6 z-10 mx-auto w-full max-w-[80rem] px-5 sm:bottom-8 sm:px-8">
        <div className="max-w-md">
          {!reduced && (
            <div key={chapter} className="caption-in" aria-live="off">
              <p className="font-mono text-xs text-mist tabular-nums">
                {pad(chapter + 1)} / {pad(CHAPTERS.length)}
              </p>
              <p className="title mt-2 text-xl">{now.title}</p>
              <p className="mt-1.5 hidden text-sm text-mist sm:block">{now.body}</p>
            </div>
          )}

          <div className="mt-5 flex items-center gap-3">
            <button
              type="button"
              onClick={() => setPaused((p) => !p)}
              disabled={reduced}
              aria-label={paused || reduced ? "Play the video" : "Pause the video"}
              className="grid size-8 shrink-0 place-items-center rounded-full border border-line-strong bg-deep/60 text-frost backdrop-blur hover:bg-raised disabled:hidden"
            >
              {paused ? <Play aria-hidden className="size-3.5" /> : <Pause aria-hidden className="size-3.5" />}
            </button>
            <ol aria-label="Chapters of the video" className="flex flex-1 gap-1.5 motion-reduce:hidden">
              {CHAPTERS.map((c, i) => (
                <li key={c.label} className="flex-1">
                  <button
                    type="button"
                    onClick={() => jump(i)}
                    aria-label={`Show ${c.label}`}
                    aria-current={i === chapter ? "step" : undefined}
                    className="group block w-full py-2"
                  >
                    <span className="relative block h-0.5 overflow-hidden rounded-full bg-line-strong group-hover:bg-mist">
                      <span
                        ref={(n) => {
                          fills.current[i] = n;
                        }}
                        className="absolute inset-0 origin-left bg-frost"
                        style={{ transform: "scaleX(0)" }}
                      />
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </div>
        </div>
      </div>
    </section>
  );
}
