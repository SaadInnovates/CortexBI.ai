"use client";

import { Wordmark } from "@/components/ui";
import { api } from "@/lib/api/client";
import { useMe, useUnreadAlerts, useWorkspace, useWorkspaces } from "@/lib/queries";
import { ago, initials } from "@/lib/format";
import { canAdmin, canEdit } from "@/lib/roles";
import { useQueryClient } from "@tanstack/react-query";
import {
  Cable,
  ChevronsUpDown,
  Database,
  Bell,
  Gauge,
  KeyRound,
  LayoutGrid,
  LogOut,
  MessagesSquare,
  ScrollText,
  Search,
  Users,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { CommandMenu } from "./command-menu";

const ROLE_LABEL: Record<string, string> = {
  owner: "Owner",
  admin: "Admin",
  editor: "Editor",
  viewer: "View only",
};

type NavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  active: (path: string) => boolean;
  badge?: { count: number; urgent: boolean };
};

function WorkspaceSwitcher({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const { data: workspaces } = useWorkspaces();
  const { data: workspace } = useWorkspace(workspaceId);
  const others = (workspaces ?? []).filter((w) => w.id !== workspaceId);
  return (
    <details className="group relative">
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-lg border border-line bg-raised/50 px-2.5 py-2 hover:border-line-strong">
        <span className="grid size-8 shrink-0 place-items-center rounded-md bg-signal/15 text-xs font-semibold text-signal">
          {initials(workspace?.name)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold">{workspace?.name ?? "\u00a0"}</span>
          <span className="block text-xs text-dim">{workspace ? ROLE_LABEL[workspace.role] : "\u00a0"}</span>
        </span>
        <ChevronsUpDown aria-hidden className="size-4 text-dim" />
      </summary>
      <div className="absolute inset-x-0 top-full z-30 mt-1 rounded-lg border border-line-strong bg-deep p-1 shadow-xl shadow-black/50">
        {others.length === 0 ? (
          <p className="px-3 py-2 text-xs text-dim">This is your only workspace.</p>
        ) : (
          others.map((w) => (
            <button
              key={w.id}
              type="button"
              onClick={(event) => {
                (event.currentTarget.closest("details") as HTMLDetailsElement).open = false;
                router.push(`/w/${w.id}`);
              }}
              className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left text-sm text-mist hover:bg-raised hover:text-frost"
            >
              <span className="grid size-6 place-items-center rounded bg-raised text-[0.65rem] font-semibold">
                {initials(w.name)}
              </span>
              <span className="truncate">{w.name}</span>
            </button>
          ))
        )}
        <Link href="/w" className="mt-1 block border-t border-line px-3 pt-2 pb-1.5 text-xs text-mist hover:text-frost">
          All workspaces
        </Link>
      </div>
    </details>
  );
}

/** A demo workspace says so on every page, with when it goes and the way to keep going. */
function DemoBanner({ expiresAt }: { expiresAt: string }) {
  return (
    <div className="mb-8 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-xl border border-signal/30 bg-signal/[0.06] px-5 py-4">
      <p className="max-w-2xl text-sm text-mist">
        <span className="font-medium text-frost">You&rsquo;re exploring a demo with sample data.</span> Ask questions,
        run analyses and build dashboards. Everything here is deleted {ago(expiresAt)}.
      </p>
      <Link
        href="/signup"
        className="shrink-0 rounded-md bg-signal px-4 py-2 text-sm font-semibold text-abyss hover:bg-[#6fe0f4] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-signal"
      >
        Create a free account
      </Link>
    </div>
  );
}

export function Shell({ workspaceId, children }: { workspaceId: string; children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const client = useQueryClient();
  const { data: me } = useMe();
  const { data: unread } = useUnreadAlerts(workspaceId);
  const { data: workspace } = useWorkspace(workspaceId);
  const [menuOpen, setMenuOpen] = useState(false);
  const base = `/w/${workspaceId}`;

  const nav: NavItem[] = [
    {
      href: base,
      label: "Data",
      icon: Database,
      active: (p) => p === base || p.includes("/datasets/") || p.includes("/runs/"),
    },
    ...(canEdit(workspace?.role) && !workspace?.demo_expires_at
      ? [{ href: `${base}/sources`, label: "Data sources", icon: Cable, active: (p: string) => p.startsWith(`${base}/sources`) }]
      : []),
    {
      href: `${base}/alerts`,
      label: "Alerts",
      icon: Bell,
      active: (p) => p.startsWith(`${base}/alerts`),
      badge: unread && unread.unread > 0 ? { count: unread.unread, urgent: unread.critical > 0 } : undefined,
    },
    { href: `${base}/ask`, label: "Conversations", icon: MessagesSquare, active: (p) => p.includes("/ask") },
    {
      href: `${base}/dashboards`,
      label: "Dashboards",
      icon: LayoutGrid,
      active: (p) => p.startsWith(`${base}/dashboards`),
    },
    { href: `${base}/team`, label: "Team", icon: Users, active: (p) => p.startsWith(`${base}/team`) },
    { href: `${base}/usage`, label: "AI usage", icon: Gauge, active: (p) => p.startsWith(`${base}/usage`) },
    ...(canAdmin(workspace?.role)
      ? [
          { href: `${base}/api-keys`, label: "API keys", icon: KeyRound, active: (p: string) => p.startsWith(`${base}/api-keys`) },
          { href: `${base}/audit`, label: "Audit log", icon: ScrollText, active: (p: string) => p.startsWith(`${base}/audit`) },
        ]
      : []),
  ];

  async function signOut() {
    await api.POST("/api/v1/auth/logout");
    client.clear();
    router.replace("/login");
  }

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[16rem_minmax(0,1fr)] lg:bg-[linear-gradient(to_right,var(--color-deep)_16rem,transparent_16rem)]">
      <aside className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line bg-deep px-4 py-3 lg:sticky lg:top-0 lg:h-dvh lg:flex-col lg:flex-nowrap lg:items-stretch lg:justify-start lg:border-r lg:border-b-0 lg:p-4">
        <Link href={base} className="w-fit px-1.5 lg:pt-1 lg:pb-4">
          <Wordmark />
        </Link>
        <div className="hidden lg:block">
          <WorkspaceSwitcher workspaceId={workspaceId} />
        </div>
        <button
          type="button"
          onClick={() => setMenuOpen(true)}
          className="flex items-center gap-2 rounded-lg border border-line px-2.5 py-1.5 text-sm text-dim hover:border-line-strong hover:text-mist lg:mt-3"
        >
          <Search aria-hidden className="size-4" />
          <span className="lg:flex-1 lg:text-left">Search</span>
          <kbd className="hidden rounded border border-line px-1.5 font-mono text-[0.65rem] sm:inline">Ctrl K</kbd>
        </button>
        <nav
          aria-label="Workspace"
          className="order-last flex w-full gap-1 overflow-x-auto sm:order-none sm:w-auto lg:mt-5 lg:flex-col lg:overflow-visible"
        >
          {nav.map((item) => {
            const active = item.active(pathname);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={`relative flex items-center gap-2.5 whitespace-nowrap rounded-md px-3 py-2 text-sm ${
                  active ? "bg-raised text-frost" : "text-mist hover:bg-raised/60 hover:text-frost"
                }`}
              >
                {active && (
                  <span aria-hidden className="absolute inset-y-2 left-0 hidden w-0.5 rounded-full bg-signal lg:block" />
                )}
                <Icon aria-hidden className={`size-4 ${active ? "text-signal" : "text-dim"}`} />
                {item.label}
                {item.badge && (
                  <span
                    className={`ml-auto min-w-5 rounded-full px-1.5 text-center text-xs font-semibold tabular-nums ${
                      item.badge.urgent ? "bg-danger text-abyss" : "bg-raised text-frost ring-1 ring-line-strong"
                    }`}
                  >
                    {item.badge.count > 99 ? "99+" : item.badge.count}
                    <span className="sr-only">
                      {" "}
                      unread{item.badge.urgent ? ", including critical" : ""}
                    </span>
                  </span>
                )}
              </Link>
            );
          })}
        </nav>
        <div className="hidden items-center gap-3 border-t border-line px-1 pt-4 lg:mt-auto lg:flex">
          <span className="grid size-8 shrink-0 place-items-center rounded-full bg-raised text-xs font-semibold">
            {initials(me?.name)}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm">{me?.name ?? "\u00a0"}</span>
            <span className="block truncate text-xs text-dim">{me?.demo_expires_at ? "Temporary account" : (me?.email ?? "\u00a0")}</span>
          </span>
          <button type="button" onClick={signOut} aria-label="Sign out" title="Sign out" className="rounded p-1.5 text-dim hover:bg-raised hover:text-frost">
            <LogOut aria-hidden className="size-4" />
          </button>
        </div>
        <button type="button" onClick={signOut} className="shrink-0 whitespace-nowrap text-sm text-mist hover:text-frost lg:hidden">
          Sign out
        </button>
      </aside>
      <main className="mx-auto w-full min-w-0 max-w-6xl px-5 py-8 lg:px-10 lg:py-10">
        {workspace?.demo_expires_at && <DemoBanner expiresAt={workspace.demo_expires_at} />}
        {children}
      </main>
      <CommandMenu
        workspaceId={workspaceId}
        pages={nav.map(({ label, href }) => ({ label, href }))}
        open={menuOpen}
        onOpenChange={setMenuOpen}
      />
    </div>
  );
}
