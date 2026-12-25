"use client";

import { useFieldId } from "@/components/ui";
import { ago } from "@/lib/format";
import { useSchedule, useSetSchedule } from "@/lib/queries";

type Frequency = "off" | "daily" | "weekly";

const OPTIONS: { value: Frequency; label: string }[] = [
  { value: "off", label: "Only when I run it" },
  { value: "daily", label: "Every day" },
  { value: "weekly", label: "Every week" },
];

function until(iso: string): string {
  const hours = Math.round((new Date(iso).getTime() - Date.now()) / 3_600_000);
  if (hours < 1) return "within the hour";
  if (hours < 48) return `in ${hours} hour${hours === 1 ? "" : "s"}`;
  return `in ${Math.round(hours / 24)} days`;
}

/** Re-analyse a dataset on a timer; each run can raise alerts. */
export function ScheduleControl({
  workspaceId,
  datasetId,
  editable,
}: {
  workspaceId: string;
  datasetId: string;
  editable: boolean;
}) {
  const { data: schedule } = useSchedule(workspaceId, datasetId);
  const set = useSetSchedule(workspaceId, datasetId);
  const selectId = useFieldId("schedule");
  if (!schedule) return null;

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      <label htmlFor={selectId} className="text-mist">
        Re-analyse
      </label>
      <select
        id={selectId}
        value={schedule.frequency}
        disabled={!editable || set.isPending}
        title={editable ? undefined : "Viewers can see the schedule but not change it."}
        onChange={(e) => set.mutate(e.target.value as Frequency)}
        className="h-9 rounded-md border border-line-strong bg-deep px-2 text-frost focus:border-signal disabled:opacity-60"
      >
        {OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      {schedule.next_run_at && (
        <span className="text-dim">
          Next run {until(schedule.next_run_at)}
          {schedule.last_run_at ? `, last ${ago(schedule.last_run_at)}` : ""}. New findings appear in Alerts.
        </span>
      )}
      {set.error && <span className="text-danger">{set.error.message}</span>}
    </div>
  );
}
