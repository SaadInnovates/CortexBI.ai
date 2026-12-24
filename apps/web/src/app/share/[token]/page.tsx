"use client";

import { WidgetView } from "@/components/dashboards/widget-view";
import { Notice, Spinner, Wordmark } from "@/components/ui";
import { ago } from "@/lib/format";
import { useSharedDashboard } from "@/lib/queries";
import Link from "next/link";
import { useParams } from "next/navigation";

export default function SharedDashboardPage() {
  const { token } = useParams<{ token: string }>();
  const { data: dashboard, isPending, error } = useSharedDashboard(token);

  return (
    <div className="min-h-dvh">
      <header className="border-b border-line bg-deep">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-5 py-3 lg:px-10">
          <Link href="/" className="w-fit">
            <Wordmark />
          </Link>
          <span className="rounded-full border border-line-strong px-2.5 py-0.5 text-xs text-mist">Read-only</span>
        </div>
      </header>
      <main className="mx-auto grid max-w-6xl gap-8 px-5 py-8 lg:px-10 lg:py-10">
        {isPending ? (
          <Spinner label="Loading dashboard" />
        ) : error ? (
          <div className="grid max-w-lg gap-3">
            <h1 className="text-2xl font-semibold">This link doesn&rsquo;t work</h1>
            <p className="text-mist">
              It may have been turned off or replaced with a new one. Ask the person who shared it for the current
              link.
            </p>
          </div>
        ) : (
          <>
            <header className="border-b border-line pb-6">
              <p className="text-sm text-dim">{dashboard.workspace_name}</p>
              <h1 className="mt-1 text-2xl font-semibold tracking-tight">{dashboard.name}</h1>
              {dashboard.description && <p className="mt-2 max-w-prose text-mist">{dashboard.description}</p>}
              <p className="mt-3 text-xs text-dim">Updated {ago(dashboard.updated_at)}</p>
            </header>
            {dashboard.widgets.length === 0 ? (
              <Notice tone="info">This dashboard is empty.</Notice>
            ) : (
              <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                {dashboard.widgets.map((widget) => (
                  <article
                    key={widget.id}
                    className={`grid min-w-0 content-start gap-3 rounded-xl border border-line bg-deep/50 p-5 ${
                      widget.size === "full" ? "lg:col-span-2" : ""
                    }`}
                  >
                    <h2 className="font-semibold">{widget.title}</h2>
                    <WidgetView widget={widget} />
                  </article>
                ))}
              </div>
            )}
            <p className="border-t border-line pt-6 text-xs text-dim">
              Made with CortexBI. Figures are a snapshot from the workspace that shared this page.
            </p>
          </>
        )}
      </main>
    </div>
  );
}
