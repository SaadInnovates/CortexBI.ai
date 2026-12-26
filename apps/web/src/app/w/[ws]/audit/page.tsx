"use client";

import { Button, Notice, PageHeader, Spinner, useFieldId } from "@/components/ui";
import type { AuditEntry } from "@/lib/api/client";
import { describeEvent } from "@/lib/audit";
import { ago } from "@/lib/format";
import { useAuditLog, useWorkspace } from "@/lib/queries";
import { canAdmin } from "@/lib/roles";
import { useParams } from "next/navigation";
import { useState } from "react";

const GROUPS: { value: string; label: string }[] = [
  { value: "", label: "Everything" },
  { value: "member.", label: "Members" },
  { value: "invitation.", label: "Invitations" },
  { value: "dataset.", label: "Datasets" },
  { value: "connection.", label: "Data sources" },
  { value: "run.", label: "Analyses and reports" },
  { value: "dashboard.", label: "Dashboards" },
  { value: "notifications.", label: "Notifications" },
  { value: "api_key.", label: "API keys" },
  { value: "workspace.", label: "Workspace settings" },
];

const FULL = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

function Row({ entry }: { entry: AuditEntry }) {
  const who = entry.actor_name ?? entry.actor_email ?? (entry.actor_id ? "A former member" : "CortexBI");
  return (
    <li className="grid gap-1 px-5 py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-baseline sm:gap-4">
      <p className="min-w-0 text-frost">
        <span className="font-medium">{who}</span> {describeEvent(entry)}
      </p>
      <p className="text-sm text-dim sm:text-right">
        <time dateTime={entry.created_at} title={FULL.format(new Date(entry.created_at))}>
          {ago(entry.created_at)}
        </time>
        {entry.ip ? <span className="ml-3 font-mono text-xs">{entry.ip}</span> : null}
      </p>
    </li>
  );
}

export default function AuditPage() {
  const { ws } = useParams<{ ws: string }>();
  const { data: workspace } = useWorkspace(ws);
  const admin = canAdmin(workspace?.role);
  const [group, setGroup] = useState("");
  const log = useAuditLog(ws, group, admin);
  const filterId = useFieldId("audit-filter");
  const entries = log.data?.pages.flat() ?? [];

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="Audit log"
        description={
          <>
            Who changed what in {workspace?.name ?? "this workspace"}, newest first. Entries can&rsquo;t be edited or
            deleted.
          </>
        }
      />
      {!workspace ? (
        <Spinner label="Loading" />
      ) : !admin ? (
        <Notice tone="info">Only admins and owners can see the audit log.</Notice>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <label htmlFor={filterId} className="text-sm text-mist">
              Show
            </label>
            <select
              id={filterId}
              value={group}
              onChange={(e) => setGroup(e.target.value)}
              className="h-11 rounded-md border border-line-strong bg-deep px-2 text-sm text-frost focus:border-signal"
            >
              {GROUPS.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </div>
          {log.isPending ? (
            <Spinner label="Loading the audit log" />
          ) : log.error ? (
            <Notice>We couldn&rsquo;t load the audit log. Refresh to try again.</Notice>
          ) : entries.length === 0 ? (
            <p className="text-sm text-dim">
              {group ? "Nothing of this kind has happened yet." : "Nothing has happened yet."}
            </p>
          ) : (
            <>
              <ul aria-label="Audit log" className="divide-y divide-line rounded-2xl border border-line bg-deep shadow-card">
                {entries.map((e) => (
                  <Row key={e.id} entry={e} />
                ))}
              </ul>
              {log.hasNextPage ? (
                <Button
                  tone="quiet"
                  className="justify-self-start"
                  disabled={log.isFetchingNextPage}
                  onClick={() => log.fetchNextPage()}
                >
                  {log.isFetchingNextPage ? "Loading" : "Show older"}
                </Button>
              ) : (
                <p className="text-sm text-dim">That&rsquo;s everything.</p>
              )}
              {log.isFetchNextPageError && <Notice>We couldn&rsquo;t load older entries. Try again.</Notice>}
            </>
          )}
        </>
      )}
    </div>
  );
}
