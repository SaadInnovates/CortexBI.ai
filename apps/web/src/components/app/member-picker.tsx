"use client";

import { Spinner, useFieldId } from "@/components/ui";
import { useMembers } from "@/lib/queries";
import type { ReactNode } from "react";

/** Choose workspace members by email (lowercased). CortexBI only ever emails its own members. */
export function MemberPicker({
  workspaceId,
  value,
  onChange,
  legend = "Send to",
  note,
  disabled = false,
}: {
  workspaceId: string;
  value: string[];
  onChange: (value: string[]) => void;
  legend?: string;
  note?: ReactNode;
  disabled?: boolean;
}) {
  const { data: members, isPending } = useMembers(workspaceId);
  const id = useFieldId("recipient");
  if (isPending) return <Spinner label="Loading members" />;
  return (
    <fieldset className="grid gap-2" disabled={disabled}>
      <legend className="mb-1.5 text-sm text-mist">{legend}</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {members?.map((m) => {
          const email = m.email.toLowerCase();
          const checked = value.includes(email);
          return (
            <label
              key={m.user_id}
              htmlFor={`${id}-${m.user_id}`}
              className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 text-sm has-focus-visible:outline-2 has-focus-visible:outline-signal has-disabled:cursor-not-allowed has-disabled:opacity-60 ${
                checked ? "border-signal bg-signal/5" : "border-line-strong hover:border-mist"
              }`}
            >
              <input
                id={`${id}-${m.user_id}`}
                type="checkbox"
                checked={checked}
                onChange={() => onChange(checked ? value.filter((v) => v !== email) : [...value, email])}
                className="accent-signal"
              />
              <span className="min-w-0">
                <span className="block truncate text-frost">{m.name}</span>
                <span className="block truncate text-xs text-dim">{m.email}</span>
              </span>
            </label>
          );
        })}
      </div>
      {note && <p className="text-xs text-dim">{note}</p>}
    </fieldset>
  );
}
