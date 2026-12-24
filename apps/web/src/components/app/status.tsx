import type { Schemas } from "@/lib/api/client";

type DatasetStatus = Schemas["DatasetStatus"];
type RunStatus = Schemas["RunStatus"];

const DATASET: Record<DatasetStatus, { label: string; dot: string }> = {
  pending: { label: "Waiting to process", dot: "bg-mist" },
  ingesting: { label: "Processing", dot: "bg-signal animate-pulse" },
  ready: { label: "Ready", dot: "bg-ok" },
  failed: { label: "Couldn't process", dot: "bg-danger" },
};

const RUN: Record<RunStatus, { label: string; dot: string }> = {
  queued: { label: "Queued", dot: "bg-mist" },
  running: { label: "Analysing", dot: "bg-signal animate-pulse" },
  awaiting_review: { label: "Needs review", dot: "bg-agent" },
  succeeded: { label: "Complete", dot: "bg-ok" },
  failed: { label: "Failed", dot: "bg-danger" },
};

export function StatusLabel({ dataset, run }: { dataset?: DatasetStatus; run?: RunStatus }) {
  const status = dataset ? DATASET[dataset] : run ? RUN[run] : null;
  if (!status) return null;
  return (
    <span className="inline-flex items-center gap-2 text-sm text-mist">
      <span className={`size-2 rounded-full ${status.dot}`} aria-hidden="true" />
      {status.label}
    </span>
  );
}
