"use client";

import { Button, Notice } from "@/components/ui";
import type { SemanticModel, SemanticSuggestion } from "@/lib/api/client";
import {
  KINDS,
  MAX_LABEL,
  ROLES,
  SINGLE_ROLES,
  modelFromRows,
  roleProblem,
  rowProblems,
  rowsFromModel,
  sameRow,
  type Aggregation,
  type Kind,
  type ProfileColumn,
  type Role,
  type Row,
  type Rows,
} from "@/lib/column-roles";
import { ago, cell } from "@/lib/format";
import { useSaveColumnRoles, useSuggestColumnRoles } from "@/lib/queries";
import { Sparkles } from "lucide-react";

export type { ProfileColumn };
import { useMemo, useState, type ReactNode } from "react";

const money = (usd: number) =>
  usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

function samples(column: ProfileColumn): string {
  return (column.sample_values ?? [])
    .slice(0, 3)
    .map((v) => {
      const text = cell(v);
      return text.length > 24 ? `${text.slice(0, 23)}…` : text;
    })
    .join(", ");
}

const control =
  "h-9 rounded-md border border-line-strong bg-deep px-2 text-sm text-frost focus:border-signal disabled:opacity-60";

/**
 * What each column means: the time column, the measures, the categories. The analysis reads these roles,
 * so a wrong guess (an order ID summed as revenue) gives wrong answers. Editors review, ask the AI, and save.
 */
export function ColumnRoles({
  workspaceId,
  datasetId,
  columns,
  saved,
  confirmedAt,
  editable,
  onRunAnalysis,
  running,
  children,
}: {
  workspaceId: string;
  datasetId: string;
  columns: ProfileColumn[];
  saved: SemanticModel | null | undefined;
  confirmedAt: string | null | undefined;
  editable: boolean;
  onRunAnalysis: () => void;
  running: boolean;
  /** Shown between the heading and the table (the column chart). */
  children?: ReactNode;
}) {
  const savedRows = useMemo(
    () => rowsFromModel(columns, saved),
    [columns, saved],
  );
  const [rows, setRows] = useState<Rows>(savedRows);
  const [suggestion, setSuggestion] = useState<SemanticSuggestion | null>(null);
  // The AI's reason per row it changed; a row loses its reason once someone edits it.
  const [reasons, setReasons] = useState<ReadonlyMap<string, string>>(
    () => new Map(),
  );
  const [justSaved, setJustSaved] = useState<"saved" | "confirmed" | null>(
    null,
  );
  const suggest = useSuggestColumnRoles(workspaceId, datasetId);
  const save = useSaveColumnRoles(workspaceId, datasetId);

  const edited = columns
    .filter((c) => !sameRow(rows[c.name], savedRows[c.name]))
    .map((c) => c.name);
  const dirty = edited.length > 0;
  const problems = rowProblems(columns, rows);
  const measures = columns.filter((c) => rows[c.name].role === "metric").length;

  function change(name: string, patch: Partial<Row>) {
    setJustSaved(null);
    save.reset();
    // "The AI agreed with the current roles" stops being true at the first edit, so it goes;
    // a suggestion with changes stays, minus the reason on the row just edited.
    setSuggestion((s) => (s && !s.columns.some((c) => c.changed) ? null : s));
    setReasons((current) => {
      if (!current.has(name)) return current;
      const next = new Map(current);
      next.delete(name);
      return next;
    });
    setRows((current) => {
      const next = { ...current, [name]: { ...current[name], ...patch } };
      // The time and customer columns are single choices: picking a new one frees the old one.
      if (patch.role && SINGLE_ROLES.has(patch.role)) {
        for (const other of Object.keys(next))
          if (other !== name && next[other].role === patch.role)
            next[other] = { ...next[other], role: "ignore" };
      }
      return next;
    });
  }

  function applySuggestion(result: SemanticSuggestion) {
    setSuggestion(result);
    setReasons(
      new Map(
        result.columns.filter((c) => c.changed).map((c) => [c.column, c.reason]),
      ),
    );
    setJustSaved(null);
    setRows((current) => {
      const next = { ...current };
      for (const c of result.columns) {
        if (!c.changed || !(c.column in next)) continue;
        next[c.column] = {
          role: c.role,
          kind: c.kind,
          aggregation: c.aggregation,
          label: c.label ?? "",
        };
      }
      return next;
    });
  }

  function forgetSuggestion() {
    setSuggestion(null);
    setReasons(new Map());
  }

  function discard() {
    setRows(savedRows);
    forgetSuggestion();
    save.reset();
  }

  function submit() {
    const action = dirty ? "saved" : "confirmed";
    save.mutate(modelFromRows(columns, rows), {
      onSuccess: () => {
        forgetSuggestion();
        setJustSaved(action);
      },
    });
  }

  const suggestedChanges =
    suggestion?.columns.filter((c) => c.changed).length ?? 0;

  return (
    <section aria-labelledby="column-roles" className="grid grid-cols-1 gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid gap-1">
          <h2 id="column-roles" className="title text-[1.75rem]">
            Columns
          </h2>
          <p className="max-w-prose text-sm text-mist">
            {confirmedAt
              ? `Column roles confirmed ${ago(confirmedAt)}. The analysis reads them to know what to add up and group by.`
              : editable
                ? "These roles were guessed from column names and values. Check them and save, so every analysis adds up and groups the right columns."
                : "These roles were guessed from column names and values. An editor can check and confirm them."}
          </p>
        </div>
        {editable && (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              tone="quiet"
              disabled={suggest.isPending}
              onClick={() =>
                suggest.mutate(undefined, { onSuccess: applySuggestion })
              }
            >
              <Sparkles className="size-4" aria-hidden="true" />
              {suggest.isPending ? "Asking the AI" : "Suggest with AI"}
            </Button>
            {dirty && (
              <Button tone="quiet" onClick={discard} disabled={save.isPending}>
                Discard changes
              </Button>
            )}
            {(dirty || !confirmedAt) && (
              <Button
                onClick={submit}
                disabled={save.isPending || problems.length > 0}
              >
                {save.isPending
                  ? "Saving"
                  : dirty
                    ? "Save roles"
                    : "Confirm roles"}
              </Button>
            )}
          </div>
        )}
      </div>

      {children}

      {suggest.error && <Notice>{suggest.error.message}</Notice>}
      {save.error && <Notice>{save.error.message}</Notice>}
      {suggestion && (
        <Notice tone="info">
          {suggestion.source === "rules"
            ? `${suggestion.note ?? "The AI isn't available."} ${
                suggestedChanges === 0
                  ? "The automatic guesses match the current roles."
                  : `The automatic guesses differed in ${plural(suggestedChanges, "place")}, marked below.`
              }`
            : suggestedChanges === 0
              ? "The AI agrees with the current roles."
              : `The AI suggested ${plural(suggestedChanges, "change")}, marked below with its reasons. Review them, then save.`}
          {suggestion.source === "ai" && suggestion.note
            ? ` ${suggestion.note}`
            : ""}
          {suggestion.cost_usd > 0
            ? ` AI cost: ${money(suggestion.cost_usd)}.`
            : ""}
        </Notice>
      )}
      {justSaved && !dirty && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line-strong bg-deep px-3 py-2 text-sm"
        >
          <span className="text-mist">
            Roles {justSaved}. Analyses you already ran keep the old roles; run
            a new one to use these.
          </span>
          <Button tone="quiet" onClick={onRunAnalysis} disabled={running}>
            {running ? "Starting analysis" : "Run analysis"}
          </Button>
        </div>
      )}
      {problems.length > 0 && (
        <div
          role="alert"
          className="rounded-md border border-danger/40 bg-danger/5 px-3 py-2 text-sm text-danger"
        >
          <p>Fix these before saving:</p>
          <ul className="mt-1 list-disc pl-5">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      )}
      {measures === 0 && problems.length === 0 && (
        <Notice tone="info">
          No column is a measure, so the analysis has nothing to add up. Pick at
          least one.
        </Notice>
      )}

      <div className="overflow-x-auto rounded-2xl border border-line bg-deep shadow-card">
        <table className="w-full min-w-[46rem] text-sm">
          <caption className="sr-only">
            Each column with its detected type and the role the analysis gives
            it
          </caption>
          <thead className="text-left text-xs text-dim">
            <tr className="border-b border-line">
              <th scope="col" className="px-4 py-2 font-normal">
                Column
              </th>
              <th scope="col" className="px-3 py-2 font-normal">
                Role
              </th>
              <th scope="col" className="px-4 py-2 font-normal">
                Details
              </th>
            </tr>
          </thead>
          <tbody>
            {columns.map((column) => {
              const row = rows[column.name];
              const reason = reasons.get(column.name);
              const changed = edited.includes(column.name);
              const id = `role-${column.name.replace(/[^a-zA-Z0-9_-]/g, "_")}`;
              const help = ROLES.find((r) => r.value === row.role)?.help;
              return (
                <tr
                  key={column.name}
                  className={`border-b border-line align-top last:border-b-0 ${changed ? "bg-signal/5 shadow-[inset_3px_0_0_var(--color-signal)]" : ""}`}
                >
                  <th scope="row" className="px-4 py-3 text-left font-normal">
                    <span className="block font-medium text-frost">
                      {column.name}
                    </span>
                    <span className="block text-xs text-dim">
                      {column.type},{" "}
                      {column.distinct_count.toLocaleString("en-US")} distinct
                      {column.null_ratio > 0
                        ? `, ${(column.null_ratio * 100).toFixed(1)}% empty`
                        : ""}
                    </span>
                    {samples(column) && (
                      <span
                        className="mt-0.5 block max-w-[16rem] truncate text-xs text-dim"
                        title={samples(column)}
                      >
                        e.g. {samples(column)}
                      </span>
                    )}
                  </th>
                  <td className="px-3 py-3">
                    <select
                      id={id}
                      aria-label={`Role of ${column.name}`}
                      aria-describedby={reason ? `${id}-reason` : undefined}
                      value={row.role}
                      disabled={!editable}
                      onChange={(e) =>
                        change(column.name, { role: e.target.value as Role })
                      }
                      className={`${control} w-36`}
                    >
                      {ROLES.map((r) => (
                        <option
                          key={r.value}
                          value={r.value}
                          disabled={
                            r.value !== row.role &&
                            roleProblem(column, r.value) !== null
                          }
                        >
                          {r.label}
                        </option>
                      ))}
                    </select>
                    {changed && (
                      <span className="mt-1 block text-xs text-signal">
                        Not saved yet
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    {row.role === "metric" ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          aria-label={`What ${column.name} measures`}
                          value={row.kind}
                          disabled={!editable}
                          onChange={(e) =>
                            change(column.name, {
                              kind: e.target.value as Kind,
                            })
                          }
                          className={control}
                        >
                          {KINDS.map((k) => (
                            <option key={k.value} value={k.value}>
                              {k.label}
                            </option>
                          ))}
                        </select>
                        <select
                          aria-label={`How to combine ${column.name}`}
                          value={row.aggregation}
                          disabled={!editable}
                          onChange={(e) =>
                            change(column.name, {
                              aggregation: e.target.value as Aggregation,
                            })
                          }
                          className={control}
                        >
                          <option value="sum">Add up</option>
                          <option value="mean">Average</option>
                        </select>
                        <input
                          aria-label={`Display name for ${column.name}`}
                          placeholder="Display name (optional)"
                          value={row.label}
                          maxLength={MAX_LABEL + 20}
                          disabled={!editable}
                          onChange={(e) =>
                            change(column.name, { label: e.target.value })
                          }
                          className={`${control} w-48 placeholder:text-dim`}
                        />
                      </div>
                    ) : (
                      <span className="text-mist">{help}</span>
                    )}
                    {reason && (
                      <p
                        id={`${id}-reason`}
                        className="mt-2 flex gap-1.5 text-xs text-mist"
                      >
                        <Sparkles
                          className="mt-0.5 size-3.5 shrink-0 text-signal"
                          aria-hidden="true"
                        />
                        <span>
                          <span className="sr-only">AI suggestion: </span>
                          {reason}
                        </span>
                      </p>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
