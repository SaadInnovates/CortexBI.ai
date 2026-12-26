"use client";

import { MemberPicker } from "@/components/app/member-picker";
import { Button, Notice, useFieldId } from "@/components/ui";
import { useChannelOptions, useDownloadReport, useEmailReport, useMe, type ReportFormat } from "@/lib/queries";
import { ChevronDown, FileDown, Mail } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";

const OTHER_FORMATS: { format: ReportFormat; label: string; hint: string }[] = [
  { format: "html", label: "Web page (.html)", hint: "Opens in any browser, prints cleanly" },
  { format: "md", label: "Markdown (.md)", hint: "For a wiki, a ticket or a pull request" },
];

/** Download the finished analysis as a file, or open the email form. */
export function ReportActions({
  workspaceId,
  runId,
  emailing,
  onEmail,
}: {
  workspaceId: string;
  runId: string;
  emailing: boolean;
  /** Left out where reports can't be emailed (a demo). */
  onEmail?: () => void;
}) {
  const download = useDownloadReport(workspaceId, runId);
  const menu = useRef<HTMLDetailsElement>(null);
  const errorId = useFieldId("report-download-error");

  function save(format: ReportFormat) {
    if (menu.current) menu.current.open = false;
    download.mutate(format);
  }

  return (
    <>
      <div className="flex items-stretch">
        <Button
          tone="quiet"
          className="rounded-r-none"
          onClick={() => save("pdf")}
          disabled={download.isPending}
          aria-describedby={download.error ? errorId : undefined}
        >
          <FileDown size={16} aria-hidden />
          {download.isPending ? "Preparing…" : "Download PDF"}
        </Button>
        <details ref={menu} className="group relative">
          <summary
            aria-label="Other formats"
            className="flex h-10 cursor-pointer list-none items-center rounded-r-md border border-l-0 border-line-strong px-2.5 text-frost hover:border-mist hover:bg-raised focus-visible:outline-2 focus-visible:outline-signal [&::-webkit-details-marker]:hidden"
          >
            <ChevronDown size={16} aria-hidden className="transition-transform group-open:rotate-180" />
          </summary>
          <div className="absolute right-0 z-20 mt-2 grid w-64 gap-1 rounded-lg border border-line-strong bg-deep p-1.5 shadow-xl">
            {OTHER_FORMATS.map((f) => (
              <button
                key={f.format}
                type="button"
                onClick={() => save(f.format)}
                className="grid gap-0.5 rounded-md px-3 py-2 text-left hover:bg-raised focus-visible:outline-2 focus-visible:outline-signal"
              >
                <span className="text-sm text-frost">{f.label}</span>
                <span className="text-xs text-dim">{f.hint}</span>
              </button>
            ))}
          </div>
        </details>
      </div>
      {onEmail && (
        <Button tone="quiet" onClick={onEmail} aria-expanded={emailing}>
          <Mail size={16} aria-hidden />
          Email
        </Button>
      )}
      {download.error && (
        <span id={errorId} role="alert" className="text-sm text-danger">
          {download.error.message}
        </span>
      )}
    </>
  );
}

/** Send the report, PDF attached, to members of the workspace. */
export function EmailReport({
  workspaceId,
  runId,
  onClose,
}: {
  workspaceId: string;
  runId: string;
  onClose: () => void;
}) {
  const { data: me } = useMe();
  const { data: options } = useChannelOptions(workspaceId);
  const send = useEmailReport(workspaceId, runId);
  const [recipients, setRecipients] = useState<string[]>([]);
  const [sentTo, setSentTo] = useState<number | null>(null);
  const mailOff = options?.email === false;
  const headingId = useFieldId("email-report");

  async function submit(event: FormEvent) {
    event.preventDefault();
    const result = await send.mutateAsync(recipients);
    setSentTo(result.queued);
    setRecipients([]);
  }

  return (
    <section aria-labelledby={headingId} className="grid gap-4 rounded-xl border border-line-strong bg-deep p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={headingId} className="text-base font-semibold">
          Email this report
        </h2>
        <button type="button" onClick={onClose} className="text-sm text-mist hover:text-frost">
          Close
        </button>
      </div>
      {mailOff ? (
        <Notice tone="info">
          Email isn&rsquo;t set up on this server, so reports can&rsquo;t be sent yet. Download the PDF and share it
          instead.
        </Notice>
      ) : (
        <form onSubmit={submit} className="grid gap-4">
          <MemberPicker
            workspaceId={workspaceId}
            value={recipients}
            onChange={(value) => {
              setRecipients(value);
              setSentTo(null);
            }}
            note={`They get the summary in the email and the full report as a PDF${me ? `, sent in your name (${me.name})` : ""}.`}
          />
          {send.error && <Notice>{send.error.message}</Notice>}
          {sentTo !== null && (
            <Notice tone="info">
              Sending to {sentTo} {sentTo === 1 ? "member" : "members"}. It usually arrives within a minute.
            </Notice>
          )}
          <div>
            <Button type="submit" disabled={recipients.length === 0 || send.isPending}>
              {send.isPending
                ? "Sending…"
                : recipients.length > 1
                  ? `Send to ${recipients.length} members`
                  : "Send report"}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
