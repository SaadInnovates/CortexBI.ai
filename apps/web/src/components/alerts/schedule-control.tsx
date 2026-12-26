"use client";

import { MemberPicker } from "@/components/app/member-picker";
import { Button, useFieldId } from "@/components/ui";
import { ago } from "@/lib/format";
import { useSchedule, useSetSchedule, type Frequency } from "@/lib/queries";
import { useState } from "react";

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

function people(count: number): string {
  return count === 0 ? "nobody" : count === 1 ? "1 member" : `${count} members`;
}

/** Re-analyse a dataset on a timer; each run can raise alerts and email its report. */
export function ScheduleControl({
  workspaceId,
  datasetId,
  editable,
  emails = true,
}: {
  workspaceId: string;
  datasetId: string;
  editable: boolean;
  /** Whether scheduled reports can be emailed (not in a demo). */
  emails?: boolean;
}) {
  const { data: schedule } = useSchedule(workspaceId, datasetId);
  const set = useSetSchedule(workspaceId, datasetId);
  const selectId = useFieldId("schedule");
  const [picking, setPicking] = useState<string[] | null>(null);
  if (!schedule) return null;
  const recipients = schedule.report_recipients ?? [];

  async function saveRecipients() {
    if (!schedule || picking === null) return;
    await set.mutateAsync({ frequency: schedule.frequency, reportRecipients: picking });
    setPicking(null);
  }

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <label htmlFor={selectId} className="text-mist">
          Re-analyse
        </label>
        <select
          id={selectId}
          value={schedule.frequency}
          disabled={!editable || set.isPending}
          title={editable ? undefined : "Viewers can see the schedule but not change it."}
          onChange={(e) => set.mutate({ frequency: e.target.value as Frequency })}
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

      {emails && schedule.frequency !== "off" && picking === null && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          <span className="text-mist">
            Each report is emailed to <span className="text-frost">{people(recipients.length)}</span>
            {recipients.length > 0 ? ", with the PDF attached." : "."}
          </span>
          {editable && (
            <button
              type="button"
              onClick={() => setPicking(recipients)}
              className="text-signal underline-offset-4 hover:underline"
            >
              {recipients.length ? "Change who gets it" : "Choose who gets it"}
            </button>
          )}
        </p>
      )}

      {picking !== null && (
        <div className="grid gap-3 rounded-xl border border-line-strong bg-deep p-4">
          <MemberPicker
            workspaceId={workspaceId}
            value={picking}
            onChange={setPicking}
            legend="Email each scheduled report to"
            note="After every scheduled run (and after approval, if it needs a review) they get the summary and the full report as a PDF. Only members can get it."
          />
          <div className="flex flex-wrap gap-2">
            <Button onClick={saveRecipients} disabled={set.isPending}>
              {set.isPending ? "Saving…" : "Save"}
            </Button>
            <Button tone="quiet" onClick={() => setPicking(null)} disabled={set.isPending}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
