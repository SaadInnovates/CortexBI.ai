import type { RunEvent } from "@/lib/types";

const STAGES = [
  { key: "started", label: "Loading the data" },
  { key: "profile", label: "Checking data quality" },
  { key: "kpis", label: "Calculating key figures" },
  { key: "timeseries", label: "Finding trends and forecasting" },
  { key: "anomalies", label: "Looking for unusual records" },
  { key: "drivers", label: "Explaining changes and drivers" },
  { key: "narrative", label: "Writing the summary" },
];

export const STAGE_COUNT = STAGES.length;

/** Which stage the run has reached (-1 before the first event) and whether it has finished. */
export function stageOf(events: RunEvent[]) {
  const reached = new Set(events.map((e) => (e.type === "progress" ? String(e.data.stage ?? "") : e.type)));
  const done = reached.has("completed") || reached.has("review_required");
  const index = done ? STAGES.length : STAGES.reduce((last, s, i) => (reached.has(s.key) ? i : last), -1);
  return { index, done };
}

/** The analysis pipeline as a checklist, driven by the run's live events. */
export function Progress({ events }: { events: RunEvent[] }) {
  const currentIndex = stageOf(events).index;

  return (
    <ol className="grid grid-cols-1 gap-3" aria-label="Analysis progress">
      {STAGES.map((stage, i) => {
        const state = i < currentIndex ? "done" : i === currentIndex ? "active" : "waiting";
        return (
          <li key={stage.key} className="flex items-center gap-3" aria-current={state === "active" ? "step" : undefined}>
            <span
              aria-hidden="true"
              className={`grid size-5 place-items-center rounded-full border text-[0.65rem] ${
                state === "done"
                  ? "border-signal bg-signal text-on-signal"
                  : state === "active"
                    ? "animate-pulse border-signal"
                    : "border-line-strong"
              }`}
            >
              {state === "done" ? "✓" : ""}
            </span>
            <span className={state === "waiting" ? "text-dim" : "text-frost"}>
              {stage.label}
              <span className="sr-only">{state === "done" ? " (done)" : state === "active" ? " (in progress)" : ""}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
