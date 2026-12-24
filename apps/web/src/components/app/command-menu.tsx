"use client";

import { useConversations, useDashboards, useDatasets, useWorkspaces } from "@/lib/queries";
import { CornerDownLeft, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

type Command = { id: string; group: string; label: string; hint?: string; href: string };

export type NavCommand = { label: string; href: string };

/** Ctrl+K / Cmd+K palette: jump to any page, dataset, conversation or workspace. */
export function CommandMenu({
  workspaceId,
  pages,
  open,
  onOpenChange,
}: {
  workspaceId: string;
  pages: NavCommand[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const router = useRouter();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const { data: datasets } = useDatasets(workspaceId);
  const { data: conversations } = useConversations(workspaceId);
  const { data: workspaces } = useWorkspaces();
  const { data: dashboards } = useDashboards(workspaceId);

  useEffect(() => {
    function onKey(event: globalThis.KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onOpenChange(!open);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onOpenChange]);

  useEffect(() => {
    const el = dialog.current;
    if (!el) return;
    if (open && !el.open) {
      el.showModal();
      setQuery("");
      setCursor(0);
      input.current?.focus();
    } else if (!open && el.open) {
      el.close();
    }
  }, [open]);

  const commands = useMemo<Command[]>(() => {
    const all: Command[] = [
      ...pages.map((p) => ({ id: `page:${p.href}`, group: "Go to", label: p.label, href: p.href })),
      ...(datasets ?? []).map((d) => ({
        id: `dataset:${d.id}`,
        group: "Datasets",
        label: d.name,
        hint: d.latest_version ? `${d.latest_version.row_count?.toLocaleString() ?? "?"} rows` : undefined,
        href: `/w/${workspaceId}/datasets/${d.id}`,
      })),
      ...(dashboards ?? []).map((d) => ({
        id: `dashboard:${d.id}`,
        group: "Dashboards",
        label: d.name,
        hint: `${d.widget_count} ${d.widget_count === 1 ? "widget" : "widgets"}`,
        href: `/w/${workspaceId}/dashboards/${d.id}`,
      })),
      ...(conversations ?? []).slice(0, 20).map((c) => ({
        id: `conversation:${c.id}`,
        group: "Conversations",
        label: c.title,
        href: `/w/${workspaceId}/ask/${c.id}`,
      })),
      ...(workspaces ?? [])
        .filter((w) => w.id !== workspaceId)
        .map((w) => ({ id: `workspace:${w.id}`, group: "Switch workspace", label: w.name, href: `/w/${w.id}` })),
    ];
    const q = query.trim().toLowerCase();
    return q ? all.filter((c) => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q)) : all;
  }, [pages, datasets, dashboards, conversations, workspaces, workspaceId, query]);

  function go(command: Command | undefined) {
    if (!command) return;
    onOpenChange(false);
    router.push(command.href);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setCursor((c) => Math.min(c + 1, commands.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setCursor((c) => Math.max(c - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      go(commands[cursor]);
    }
  }

  let lastGroup = "";
  return (
    <dialog
      ref={dialog}
      aria-label="Command menu"
      onClose={() => onOpenChange(false)}
      onClick={(event) => event.target === dialog.current && onOpenChange(false)}
      className="m-auto mt-[12vh] w-[min(36rem,calc(100vw-2rem))] overflow-hidden rounded-xl border border-line-strong bg-deep p-0 text-frost shadow-2xl shadow-black/60 backdrop:bg-abyss/70 backdrop:backdrop-blur-sm"
    >
      <div className="flex items-center gap-3 border-b border-line px-4">
        <Search aria-hidden className="size-4 text-dim" />
        <input
          ref={input}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setCursor(0);
          }}
          onKeyDown={onKeyDown}
          placeholder="Search pages, datasets, dashboards, conversations"
          aria-label="Search"
          aria-controls="command-results"
          aria-activedescendant={commands[cursor] ? `cmd-${cursor}` : undefined}
          style={{ outline: "none" }}
          className="h-12 w-full bg-transparent text-sm placeholder:text-dim"
        />
        <kbd className="rounded border border-line px-1.5 py-0.5 font-mono text-[0.65rem] text-dim">Esc</kbd>
      </div>
      <ul id="command-results" role="listbox" className="max-h-[min(24rem,60vh)] overflow-y-auto p-2">
        {commands.length === 0 && <li className="px-3 py-6 text-center text-sm text-dim">Nothing matches “{query}”.</li>}
        {commands.map((command, i) => {
          const header = command.group !== lastGroup ? command.group : null;
          lastGroup = command.group;
          return (
            <li key={command.id} role="presentation">
              {header && <p className="px-3 pt-3 pb-1 text-xs text-dim">{header}</p>}
              <button
                id={`cmd-${i}`}
                type="button"
                role="option"
                aria-selected={i === cursor}
                onMouseMove={() => setCursor(i)}
                onClick={() => go(command)}
                className={`flex w-full items-center justify-between gap-3 rounded-md px-3 py-2 text-left text-sm ${
                  i === cursor ? "bg-raised text-frost" : "text-mist"
                }`}
              >
                <span className="truncate">{command.label}</span>
                <span className="flex shrink-0 items-center gap-2 text-xs text-dim">
                  {command.hint}
                  {i === cursor && <CornerDownLeft aria-hidden className="size-3.5" />}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </dialog>
  );
}
