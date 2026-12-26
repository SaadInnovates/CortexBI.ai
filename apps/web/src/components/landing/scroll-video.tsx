"use client";

import { HERO_POSTER_URL, HERO_VIDEO_URL } from "@/lib/media";
import { useEffect, useRef, useState, type ReactNode } from "react";

// Where each part of the hero video starts, in seconds, and what it stands for.
const CHAPTERS = [
  { at: 0, label: "Your data" },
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
    body: "What changed, by how much, and which products, regions or channels drove it. In the sample data: December revenue up 24.5%, 68% of it from one product.",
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

const chapterAt = (t: number) => CHAPTERS.findLastIndex((c) => t >= c.at);
const pad = (n: number) => String(n).padStart(2, "0");

/**
 * A full-screen video pinned behind the hero while the page scrolls; the scroll position
 * drives the video, and the text on the left follows its chapters. Grayscale in both themes:
 * ink on paper in light mode (the video inverted), light on black in dark mode. Reduced motion: one still frame, the intro only.
 */
export function ScrollVideoHero({ nav, intro }: { nav: ReactNode; intro: ReactNode }) {
  const track = useRef<HTMLElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [chapter, setChapter] = useState(0);

  useEffect(() => {
    const el = video.current;
    const section = track.current;
    if (!el || !section) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

    let frame = 0;
    let target = 0;
    let current = 0;

    // Ease toward the scroll position; seek only once the previous seek has landed.
    const tick = () => {
      frame = 0;
      const gap = target - current;
      if (Math.abs(gap) < 0.01) return;
      current += gap * 0.2;
      if (!el.seeking) el.currentTime = current;
      frame = requestAnimationFrame(tick);
    };

    const onScroll = () => {
      const box = section.getBoundingClientRect();
      const span = box.height - window.innerHeight;
      const p = span > 0 ? Math.min(Math.max(-box.top / span, 0), 1) : 0;
      setChapter(reduced.matches ? 0 : chapterAt(p * (el.duration || 39)));
      if (reduced.matches || !el.duration) return;
      target = p * (el.duration - 0.05);
      if (!frame) frame = requestAnimationFrame(tick);
    };

    const apply = () => {
      el.pause();
      if (reduced.matches) {
        if (el.duration) el.currentTime = STILL_AT;
      } else {
        current = el.currentTime;
      }
      onScroll();
    };

    el.addEventListener("loadedmetadata", apply);
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    reduced.addEventListener("change", apply);
    if (el.readyState >= 1) apply();
    else onScroll();

    return () => {
      cancelAnimationFrame(frame);
      el.removeEventListener("loadedmetadata", apply);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      reduced.removeEventListener("change", apply);
    };
  }, []);

  const shown = (i: number) =>
    `transition-[opacity,translate] duration-700 ease-out ${i === chapter ? "opacity-100" : "pointer-events-none translate-y-6 opacity-0"}`;

  return (
    <section
      ref={track}
      aria-label="Introduction"
      className="relative h-[460vh] bg-deep text-frost motion-reduce:h-auto"
    >
      <div className="sticky top-0 h-dvh min-h-[38rem] overflow-hidden motion-reduce:relative">
        <video
          ref={video}
          className="absolute inset-0 size-full object-cover grayscale invert contrast-[1.3] brightness-[1.05] dark:invert-0 dark:contrast-[1.1] dark:brightness-100"
          poster={HERO_POSTER_URL}
          muted
          playsInline
          preload="auto"
          aria-hidden="true"
          tabIndex={-1}
        >
          <source src={HERO_VIDEO_URL} type="video/mp4" />
        </video>

        {/* Keeps the text legible: dark on the left where it sits, and under the nav. */}
        <div
          aria-hidden
          className="hero-scrim absolute inset-0"
        />

        <div className="relative z-10">{nav}</div>

        <div className="absolute inset-x-0 top-1/2 z-10 mx-auto w-full max-w-[80rem] -translate-y-1/2 px-5 sm:px-8">
          <div className="relative max-w-[44rem]">
            {/* Chapter 1 is the hero itself; the others replace it as the video moves on. */}
            <div className={shown(0)} inert={chapter !== 0}>
              <p className="mb-6 font-mono text-xs text-mist tabular-nums">01 / {pad(CHAPTERS.length)}</p>
              {intro}
            </div>
            {CHAPTERS.slice(1).map((c, j) => {
              const i = j + 1;
              return (
                <div
                  key={c.label}
                  className={`absolute inset-x-0 top-1/2 -translate-y-1/2 ${shown(i)}`}
                  inert={chapter !== i}
                >
                  <p className="mb-6 font-mono text-xs text-mist tabular-nums">
                    {pad(i + 1)} / {pad(CHAPTERS.length)}
                  </p>
                  <h2 className="display text-[clamp(2.75rem,5.6vw,4.75rem)]">{"title" in c ? c.title : ""}</h2>
                  <p className="mt-6 max-w-md text-lg text-mist">{"body" in c ? c.body : ""}</p>
                </div>
              );
            })}
          </div>
        </div>

        {/* Where you are in the story. */}
        <ol
          aria-label="Chapters"
          className="absolute right-5 top-1/2 z-10 hidden -translate-y-1/2 flex-col gap-5 sm:right-8 motion-safe:sm:flex"
        >
          <span aria-hidden className="absolute bottom-1.5 right-[5px] top-1.5 w-px bg-line-strong" />
          {CHAPTERS.map((c, i) => (
            <li
              key={c.label}
              className="relative flex items-center justify-end gap-3"
              aria-current={i === chapter ? "step" : undefined}
            >
              <span
                className={`rounded-full border border-line bg-deep/80 px-2.5 py-1 text-xs font-medium backdrop-blur transition-opacity duration-300 ${i === chapter ? "opacity-100" : "opacity-0"}`}
              >
                {c.label}
              </span>
              <span
                aria-hidden
                className={`relative size-[11px] rounded-full border transition-colors duration-300 ${i <= chapter ? "border-ember bg-ember" : "border-line-strong bg-deep"}`}
              />
            </li>
          ))}
        </ol>

        <p
          aria-hidden
          className={`absolute bottom-7 left-1/2 z-10 flex -translate-x-1/2 flex-col items-center gap-3 text-xs tracking-[0.2em] text-mist transition-opacity duration-500 motion-reduce:hidden ${chapter === 0 ? "opacity-100" : "opacity-0"}`}
        >
          SCROLL TO EXPLORE
          <span className="flex h-8 w-5 justify-center rounded-full border border-line-strong pt-1.5">
            <span className="h-2 w-0.5 animate-bounce rounded-full bg-mist" />
          </span>
        </p>
      </div>
    </section>
  );
}
