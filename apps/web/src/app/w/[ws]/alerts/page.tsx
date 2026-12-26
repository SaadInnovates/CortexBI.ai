"use client";

import { Button, LinkButton, Notice, PageHeader, Spinner } from "@/components/ui";
import type { Alert } from "@/lib/api/client";
import { ago } from "@/lib/format";
import { useAlerts, useMarkAlertRead, useMarkAllAlertsRead } from "@/lib/queries";
import { Bell, BellRing, CheckCheck, Info, OctagonAlert, TriangleAlert, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

const SEVERITY: Record<Alert["severity"], { label: string; icon: LucideIcon; tone: string }> = {
  critical: { label: "Critical", icon: OctagonAlert, tone: "text-danger" },
  warning: { label: "Warning", icon: TriangleAlert, tone: "text-flare" },
  info: { label: "Info", icon: Info, tone: "text-signal" },
};

const KIND: Record<string, string> = {
  change: "Period change",
  anomaly: "Unusual period",
  forecast: "Forecast",
  concentration: "Concentration risk",
  target: "Target",
  shift: "Changed since last analysis",
  system: "Schedule",
};

function AlertRow({ alert, workspaceId }: { alert: Alert; workspaceId: string }) {
  const router = useRouter();
  const markRead = useMarkAlertRead(workspaceId);
  const severity = SEVERITY[alert.severity];
  const Icon = severity.icon;
  const unread = alert.read_at === null;

  function open() {
    if (unread) markRead.mutate(alert.id);
    router.push(
      alert.run_id
        ? `/w/${workspaceId}/runs/${alert.run_id}`
        : `/w/${workspaceId}/datasets/${alert.dataset_id}`,
    );
  }

  return (
    <li
      className={`grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 px-5 py-4 sm:grid-cols-[auto_minmax(0,1fr)_auto] ${
        unread ? "bg-raised/40" : ""
      }`}
    >
      <span className={`row-span-2 mt-0.5 ${severity.tone}`} title={severity.label}>
        <Icon aria-hidden className="size-5" />
      </span>
      <div className="min-w-0">
        <p className="flex flex-wrap items-baseline gap-x-2 text-xs text-dim">
          <span className={`font-medium ${severity.tone}`}>{severity.label}</span>
          <span>{KIND[alert.kind] ?? alert.kind}</span>
          <span aria-hidden>/</span>
          <Link href={`/w/${workspaceId}/datasets/${alert.dataset_id}`} className="hover:text-mist">
            {alert.dataset_name}
          </Link>
          <span aria-hidden>/</span>
          <time dateTime={alert.created_at}>{ago(alert.created_at)}</time>
        </p>
        <h2 className={`mt-1 text-[0.95rem] ${unread ? "font-semibold text-frost" : "font-medium text-mist"}`}>
          {unread && <span className="sr-only">Unread: </span>}
          {alert.title}
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-mist">{alert.body}</p>
      </div>
      <div className="col-start-2 mt-2 flex items-start gap-2 sm:col-start-3 sm:row-span-2 sm:row-start-1 sm:mt-0">
        <Button tone="quiet" onClick={open} className="h-8 px-3 text-sm">
          {alert.run_id ? "Open analysis" : "Open dataset"}
        </Button>
        {unread && (
          <Button
            tone="quiet"
            onClick={() => markRead.mutate(alert.id)}
            disabled={markRead.isPending}
            className="h-8 px-3 text-sm"
          >
            Mark read
          </Button>
        )}
      </div>
    </li>
  );
}

export default function AlertsPage() {
  const { ws } = useParams<{ ws: string }>();
  const [unreadOnly, setUnreadOnly] = useState(false);
  const { data, isPending, error } = useAlerts(ws, unreadOnly);
  const markAll = useMarkAllAlertsRead(ws);

  const filters = [
    { value: false, label: "All" },
    { value: true, label: `Unread${data ? ` (${data.unread})` : ""}` },
  ];

  return (
    <div className="grid grid-cols-1 gap-6">
      <PageHeader
        title="Alerts"
        description="Every analysis is checked for sharp changes, unusual periods, falling forecasts, missed targets and revenue that depends on one customer or region. Anything worth a look shows up here."
      >
        <LinkButton tone="quiet" href={`/w/${ws}/alerts/notifications`}>
          <BellRing aria-hidden className="size-4" />
          Notifications
        </LinkButton>
        {data && data.unread > 0 && (
          <Button tone="quiet" onClick={() => markAll.mutate()} disabled={markAll.isPending}>
            <CheckCheck aria-hidden className="size-4" />
            Mark all read
          </Button>
        )}
      </PageHeader>

      <div role="group" aria-label="Show" className="flex w-fit gap-1 rounded-lg border border-line p-1">
        {filters.map((f) => (
          <button
            key={f.label}
            type="button"
            aria-pressed={unreadOnly === f.value}
            onClick={() => setUnreadOnly(f.value)}
            className={`rounded-md px-3 py-1 text-sm ${
              unreadOnly === f.value ? "bg-raised text-frost" : "text-mist hover:text-frost"
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {isPending ? (
        <Spinner label="Loading alerts" />
      ) : error ? (
        <Notice>{error.message}</Notice>
      ) : data.items.length === 0 ? (
        unreadOnly ? (
          <p className="text-mist">You&apos;re all caught up.</p>
        ) : (
          <section className="grid max-w-xl gap-3 rounded-[1.75rem] border border-line bg-deep p-8 shadow-card">
            <Bell aria-hidden className="size-6 text-signal" />
            <h2 className="title text-[1.5rem]">Nothing needs your attention yet</h2>
            <p className="text-mist">
              Every analysis is checked for sharp changes, unusual periods, falling forecasts, missed targets and
              revenue that depends on one customer or region. Anything worth a look shows up here.
            </p>
            <p className="text-mist">
              To be told without asking, open a dataset and set it to re-analyse daily or weekly.
            </p>
          </section>
        )
      ) : (
        <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-deep shadow-card">
          {data.items.map((alert) => (
            <AlertRow key={alert.id} alert={alert} workspaceId={ws} />
          ))}
        </ul>
      )}
    </div>
  );
}
