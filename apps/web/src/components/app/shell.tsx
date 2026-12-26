"use client";

import { ThemeToggle } from "@/components/theme-toggle";
import { Wordmark } from "@/components/ui";
import { api } from "@/lib/api/client";
import { useAiUsage, useMe, useUnreadAlerts, useWorkspace, useWorkspaces } from "@/lib/queries";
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
  Plus,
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
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-2xl bg-raised px-2.5 py-2 hover:bg-line">
        <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-signal text-xs font-semibold text-on-signal">
          {initials(workspace?.name)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold">{workspace?.name ?? "\u00a0"}</span>
          <span className="block text-xs text-dim">{workspace ? ROLE_LABEL[workspace.role] : "\u00a0"}</span>
        </span>
        <ChevronsUpDown aria-hidden className="size-4 text-dim" />
      </summary>
      <div className="absolute inset-x-0 top-full z-30 mt-1 rounded-2xl border border-line-strong bg-raised p-1 shadow-xl shadow-black/50">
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
              className="flex w-full items-center gap-3 rounded-xl px-2 py-2 text-left text-sm text-mist hover:bg-line hover:text-frost"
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
    <div className="mb-8 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-2xl border border-ember/30 bg-ember/[0.07] px-5 py-4">
      <p className="max-w-2xl text-sm text-mist">
        <span className="font-medium text-frost">You&rsquo;re exploring a demo with sample data.</span> Ask questions,
        run analyses and build dashboards. Everything here is deleted {ago(expiresAt)}.
      </p>
      <Link
        href="/signup"
        className="shrink-0 rounded-full bg-signal px-4 py-2 text-sm font-medium text-on-signal hover:bg-signal/85 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-signal"
      >
        Create a free account
      </Link>
    </div>
  );
}

type NavGroup = { label: string; items: NavItem[] };

const usd = (value: number) =>
  value.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: value < 10 ? 2 : 0 });

/** This month's AI spend against the budget, the figure the workspace pays for. */
function SpendCard({ workspaceId }: { workspaceId: string }) {
  const { data: usage } = useAiUsage(workspaceId, 30);
  if (!usage) return null;
  const pct = usage.budget_used_pct;
  return (
    <Link
      href={`/w/${workspaceId}/usage`}
      className="block rounded-2xl border border-line bg-raised p-3.5 transition-colors hover:border-line-strong"
    >
      <span className="flex items-baseline justify-between gap-2">
        <span className="text-xs text-dim">AI spend this month</span>
        {pct !== null && <span className="text-xs text-mist tabular-nums">{Math.round(pct)}%</span>}
      </span>
      <span className="mt-1.5 block text-sm">
        <span className="font-semibold tabular-nums">{usd(usage.month_to_date_usd)}</span>
        <span className="text-dim">
          {usage.budget_usd !== null ? ` of ${usd(usage.budget_usd)}` : ", no budget set"}
        </span>
      </span>
      {pct !== null && (
        <span aria-hidden className="mt-2.5 block h-1 overflow-hidden rounded-full bg-line">
          <span
            className={`block h-full rounded-full ${pct >= 80 ? "bg-ember" : "bg-frost"}`}
            style={{ width: `${Math.min(pct, 100)}%` }}
          />
        </span>
      )}
    </Link>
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
  const alertBadge = unread && unread.unread > 0 ? { count: unread.unread, urgent: unread.critical > 0 } : undefined;

  const groups: NavGroup[] = [
    {
      label: "Workspace",
      items: [
        {
          href: base,
          label: "Data",
          icon: Database,
          active: (p) => p === base || p.includes("/datasets/") || p.includes("/runs/"),
        },
        ...(canEdit(workspace?.role) && !workspace?.demo_expires_at
          ? [{ href: `${base}/sources`, label: "Data sources", icon: Cable, active: (p: string) => p.startsWith(`${base}/sources`) }]
          : []),
        { href: `${base}/ask`, label: "Conversations", icon: MessagesSquare, active: (p) => p.includes("/ask") },
        {
          href: `${base}/dashboards`,
          label: "Dashboards",
          icon: LayoutGrid,
          active: (p) => p.startsWith(`${base}/dashboards`),
        },
        { href: `${base}/alerts`, label: "Alerts", icon: Bell, active: (p) => p.startsWith(`${base}/alerts`), badge: alertBadge },
      ],
    },
    {
      label: "Settings",
      items: [
        { href: `${base}/team`, label: "Team", icon: Users, active: (p) => p.startsWith(`${base}/team`) },
        { href: `${base}/usage`, label: "AI usage", icon: Gauge, active: (p) => p.startsWith(`${base}/usage`) },
        ...(canAdmin(workspace?.role)
          ? [
              { href: `${base}/api-keys`, label: "API keys", icon: KeyRound, active: (p: string) => p.startsWith(`${base}/api-keys`) },
              { href: `${base}/audit`, label: "Audit log", icon: ScrollText, active: (p: string) => p.startsWith(`${base}/audit`) },
            ]
          : []),
      ],
    },
  ];
  const nav = groups.flatMap((g) => g.items);
  const current = nav.find((item) => item.active(pathname));

  async function signOut() {
    await api.POST("/api/v1/auth/logout");
    client.clear();
    router.replace("/login");
  }

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[16.5rem_minmax(0,1fr)]">
      <aside className="theme-dark sheen m-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-2xl bg-deep px-4 py-3 text-frost lg:sticky lg:top-3 lg:m-3 lg:mr-0 lg:h-[calc(100dvh-1.5rem)] lg:flex-col lg:flex-nowrap lg:items-stretch lg:justify-start lg:overflow-y-auto lg:rounded-[1.75rem] lg:p-4">
        <Link href={base} className="w-fit px-1.5 lg:pt-1 lg:pb-5">
          <Wordmark />
        </Link>
        <div className="hidden lg:block">
          <WorkspaceSwitcher workspaceId={workspaceId} />
        </div>
        <Link
          href={`${base}/ask`}
          className="hidden h-10 items-center justify-center gap-2 rounded-full bg-signal text-sm font-medium text-on-signal transition-colors hover:bg-signal/85 lg:mt-3 lg:flex"
        >
          <Plus aria-hidden className="size-4" /> New conversation
        </Link>
        <nav
          aria-label="Workspace"
          className="order-last flex w-full gap-1 overflow-x-auto [scrollbar-width:none] sm:order-none sm:w-auto lg:mt-6 lg:flex-col lg:gap-6 lg:overflow-visible"
        >
          {groups.map((group) => (
            <div key={group.label} className="flex gap-1 lg:flex-col">
              <p className="hidden px-3.5 pb-1.5 text-xs text-dim lg:block">{group.label}</p>
              {group.items.map((item) => {
                const active = item.active(pathname);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={`relative flex items-center gap-2.5 whitespace-nowrap rounded-full px-3.5 py-2 text-sm transition-colors ${
                      active ? "bg-raised font-medium text-frost" : "text-mist hover:bg-raised/60 hover:text-frost"
                    }`}
                  >
                    <Icon aria-hidden className={`size-4 ${active ? "text-frost" : "text-dim"}`} />
                    {item.label}
                    {item.badge && (
                      <span
                        className={`ml-auto min-w-5 rounded-full px-1.5 text-center text-xs font-semibold tabular-nums ${
                          item.badge.urgent ? "bg-ember text-white" : "bg-signal text-on-signal"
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
            </div>
          ))}
        </nav>
        <div className="hidden lg:mt-auto lg:grid lg:gap-3 lg:pt-6">
          <SpendCard workspaceId={workspaceId} />
          <div className="flex items-center gap-3 border-t border-line px-1 pt-4">
            <span className="grid size-8 shrink-0 place-items-center rounded-full bg-raised text-xs font-semibold">
              {initials(me?.name)}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm">{me?.name ?? "\u00a0"}</span>
              <span className="block truncate text-xs text-dim">
                {me?.demo_expires_at ? "Temporary account" : (me?.email ?? "\u00a0")}
              </span>
            </span>
            <button
              type="button"
              onClick={signOut}
              aria-label="Sign out"
              title="Sign out"
              className="grid size-8 shrink-0 place-items-center rounded-full text-dim hover:bg-raised hover:text-frost"
            >
              <LogOut aria-hidden className="size-4" />
            </button>
          </div>
        </div>
        <button type="button" onClick={signOut} className="shrink-0 whitespace-nowrap text-sm text-mist hover:text-frost lg:hidden">
          Sign out
        </button>
      </aside>

      <div className="min-w-0">
        <div className="mx-auto flex w-full max-w-7xl items-center justify-between gap-4 px-5 pt-4 lg:px-10 lg:pt-6">
          <nav aria-label="Breadcrumb" className="min-w-0">
            <ol className="flex items-center gap-2 text-sm">
              <li className="hidden truncate text-dim sm:block">{workspace?.name ?? "\u00a0"}</li>
              {current && (
                <>
                  <li aria-hidden className="hidden text-line-strong sm:block">
                    /
                  </li>
                  <li className="truncate font-medium" aria-current="page">
                    {current.label}
                  </li>
                </>
              )}
            </ol>
          </nav>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => setMenuOpen(true)}
              className="flex h-10 items-center gap-2 rounded-full border border-line bg-deep px-3.5 text-sm text-dim transition-colors hover:border-line-strong hover:text-mist sm:w-60"
            >
              <Search aria-hidden className="size-4" />
              <span className="hidden flex-1 text-left sm:inline">Search</span>
              <span className="sr-only sm:hidden">Search</span>
              <kbd className="hidden rounded border border-line px-1.5 font-mono text-[0.65rem] sm:inline">Ctrl K</kbd>
            </button>
            <Link
              href={`${base}/alerts`}
              aria-label={alertBadge ? `Alerts, ${alertBadge.count} unread` : "Alerts"}
              className="relative grid size-10 place-items-center rounded-full border border-line bg-deep text-mist transition-colors hover:border-line-strong hover:text-frost"
            >
              <Bell aria-hidden className="size-4" />
              {alertBadge && (
                <span
                  aria-hidden
                  className={`absolute top-2 right-2.5 size-2 rounded-full ring-2 ring-deep ${alertBadge.urgent ? "bg-ember" : "bg-frost"}`}
                />
              )}
            </Link>
            <ThemeToggle />
            <span
              aria-hidden
              className="ml-1 hidden size-10 place-items-center rounded-full bg-signal text-xs font-semibold text-on-signal sm:grid"
            >
              {initials(me?.name)}
            </span>
          </div>
        </div>
        <main className="mx-auto w-full min-w-0 max-w-7xl px-5 py-8 lg:px-10 lg:pt-10 lg:pb-14">
          {workspace?.demo_expires_at && <DemoBanner expiresAt={workspace.demo_expires_at} />}
          {children}
        </main>
      </div>
      <CommandMenu
        workspaceId={workspaceId}
        pages={nav.map(({ label, href }) => ({ label, href }))}
        open={menuOpen}
        onOpenChange={setMenuOpen}
      />
    </div>
  );
}
