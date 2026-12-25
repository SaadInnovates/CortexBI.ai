"use client";

import { DataTable } from "@/components/charts/charts";
import { Select, TEXTAREA } from "@/components/sources/connection-form";
import { Button, Field, Notice, PageHeader, Spinner, useFieldId } from "@/components/ui";
import type { Connection } from "@/lib/api/client";
import { useConnections, useImportDataset, usePreviewSource, useSourceList, useWorkspace } from "@/lib/queries";
import { canEdit } from "@/lib/roles";
import { KIND_LABEL, describeConfig, parseJsonBody, parseJsonObject, parsePairs, suggestName, type Query } from "@/lib/sources";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";

function Area({
  id,
  label,
  hint,
  value,
  onChange,
  rows = 3,
  placeholder,
}: {
  id: string;
  label: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
  rows?: number;
  placeholder?: string;
}) {
  const areaId = useFieldId(id);
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={areaId} className="text-sm text-mist">
        {label}
      </label>
      <textarea id={areaId} rows={rows} value={value} onChange={(e) => onChange(e.target.value)} spellCheck={false}
        placeholder={placeholder} aria-describedby={hint ? `${areaId}-hint` : undefined} className={TEXTAREA} />
      {hint && (
        <p id={`${areaId}-hint`} className="text-xs text-dim">
          {hint}
        </p>
      )}
    </div>
  );
}

/** A text box with suggestions from the source, so a name can still be typed if listing isn't allowed. */
function SourcePicker({
  id,
  label,
  value,
  onChange,
  options,
  loading,
  error,
  placeholder,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: string[] | undefined;
  loading: boolean;
  error: string | undefined;
  placeholder: string;
}) {
  const hint = loading
    ? "Loading the list from the source"
    : error
      ? `Couldn't list them (${error}). You can still type a name.`
      : options
        ? `${options.length} found. Start typing to filter.`
        : undefined;
  const inputId = useFieldId(id);
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={inputId} className="text-sm text-mist">
        {label}
      </label>
      <input id={inputId} list={`${inputId}-options`} value={value} onChange={(e) => onChange(e.target.value)} required spellCheck={false}
        autoComplete="off" placeholder={placeholder} aria-describedby={hint ? `${inputId}-hint` : undefined}
        className="h-11 rounded-md border border-line-strong bg-deep px-3 text-frost placeholder:text-dim focus:border-signal focus:outline-none" />
      <datalist id={`${inputId}-options`}>
        {(options ?? []).map((o) => (
          <option key={o} value={o} />
        ))}
      </datalist>
      {hint && (
        <p id={`${inputId}-hint`} className={`text-xs ${error ? "text-flare" : "text-dim"}`}>
          {hint}
        </p>
      )}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-4">
      <h2 className="font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Importer({ workspaceId, connection }: { workspaceId: string; connection: Connection }) {
  const router = useRouter();
  const kind = connection.kind;
  const preview = usePreviewSource(workspaceId, connection.id);
  const importer = useImportDataset(workspaceId);
  const listing = useSourceList(workspaceId, connection.id, kind !== "rest");

  const [mode, setMode] = useState<"table" | "sql">("table");
  const [table, setTable] = useState("");
  const [sql, setSql] = useState("");
  const [collection, setCollection] = useState("");
  const [filter, setFilter] = useState("");
  const [projection, setProjection] = useState("");
  const [path, setPath] = useState("");
  const [method, setMethod] = useState<"GET" | "POST">("GET");
  const [params, setParams] = useState("");
  const [body, setBody] = useState("");
  const [recordsPath, setRecordsPath] = useState("");
  const [nextPath, setNextPath] = useState("");
  const [name, setName] = useState("");
  const [named, setNamed] = useState(false);
  const [description, setDescription] = useState("");
  const [problem, setProblem] = useState<string>();

  /** Any change to what is imported makes the preview out of date. */
  function edit<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setProblem(undefined);
      preview.reset();
    };
  }

  function query(): Query | null {
    const fail = (message: string) => {
      setProblem(message);
      return null;
    };
    if (kind === "postgres") {
      if (mode === "sql") return sql.trim() ? { kind, sql: sql.trim(), table: null } : fail("Write a SELECT query.");
      return table.trim() ? { kind, table: table.trim(), sql: null } : fail("Choose a table.");
    }
    if (kind === "mongodb") {
      const picked = collection.trim();
      if (!picked) return fail("Choose a collection.");
      const dot = picked.indexOf(".");
      const [database, name] = dot > 0 ? [picked.slice(0, dot), picked.slice(dot + 1)] : [null, picked];
      if (!database && !(connection.config.kind === "mongodb" && connection.config.database)) {
        return fail("Name the collection as database.collection, for example shop.orders.");
      }
      const parsedFilter = parseJsonObject(filter, "filter");
      if (!parsedFilter.ok) return fail(parsedFilter.error);
      const parsedProjection = parseJsonObject(projection, "field list");
      if (!parsedProjection.ok) return fail(parsedProjection.error);
      return { kind, database, collection: name, filter: parsedFilter.value ?? {}, projection: parsedProjection.value };
    }
    const parsedParams = parsePairs(params, "parameters");
    if (!parsedParams.ok) return fail(parsedParams.error);
    const parsedBody = method === "POST" ? parseJsonBody(body) : ({ ok: true, value: null } as const);
    if (!parsedBody.ok) return fail(parsedBody.error);
    return {
      kind: "rest",
      path: path.trim(),
      params: parsedParams.value,
      method,
      body: parsedBody.value,
      records_path: recordsPath.trim(),
      next_path: nextPath.trim(),
    };
  }

  function showPreview() {
    const q = query();
    if (!q) return;
    preview.mutate(q, {
      onSuccess: () => {
        if (!named) setName(suggestName(q));
      },
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const q = query();
    if (!q) return;
    const dataset = await importer.mutateAsync({
      connection_id: connection.id,
      query: q,
      name: name.trim() || suggestName(q),
      description: description.trim() || null,
    });
    router.push(`/w/${workspaceId}/datasets/${dataset.id}`);
  }

  const error = problem ?? preview.error?.message ?? importer.error?.message;
  return (
    <form onSubmit={submit} className="grid max-w-5xl grid-cols-1 gap-8">
      <Section title="What to import">
        {kind === "postgres" && (
          <>
            <fieldset className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
              <legend className="sr-only">Import a table or a query</legend>
              {(["table", "sql"] as const).map((m) => (
                <label key={m} className="flex items-center gap-2 text-frost">
                  <input type="radio" name="mode" checked={mode === m} onChange={() => edit(setMode)(m)} className="accent-signal" />
                  {m === "table" ? "A whole table" : "The result of a SELECT query"}
                </label>
              ))}
            </fieldset>
            {mode === "table" ? (
              <SourcePicker id="table" label="Table" value={table} onChange={edit(setTable)} options={listing.data}
                loading={listing.isPending && listing.fetchStatus !== "idle"} error={listing.error?.message} placeholder="public.orders" />
            ) : (
              <Area id="sql" label="Query" rows={7} value={sql} onChange={edit(setSql)}
                placeholder={"SELECT order_date, region, revenue\nFROM public.orders\nWHERE order_date >= '2025-01-01'"}
                hint="One SELECT statement. It runs read-only, with a time limit." />
            )}
          </>
        )}

        {kind === "mongodb" && (
          <>
            <SourcePicker id="collection" label="Collection" value={collection} onChange={edit(setCollection)} options={listing.data}
              loading={listing.isPending && listing.fetchStatus !== "idle"} error={listing.error?.message} placeholder="shop.orders" />
            <div className="grid gap-4 lg:grid-cols-2">
              <Area id="filter" label="Filter (optional)" value={filter} onChange={edit(setFilter)} placeholder='{"status": "paid"}'
                hint="MongoDB JSON. Dates as {&quot;$date&quot;: &quot;2025-01-01T00:00:00Z&quot;}." />
              <Area id="projection" label="Fields to include (optional)" value={projection} onChange={edit(setProjection)}
                placeholder='{"_id": 0, "items": 0}' hint="Leave blank to import every field." />
            </div>
          </>
        )}

        {kind === "rest" && (
          <>
            <div className="grid gap-4 sm:grid-cols-[8rem_minmax(0,1fr)]">
              <Select id="method" label="Method" value={method} onChange={(v) => edit(setMethod)(v as "GET" | "POST")}>
                <option value="GET">GET</option>
                <option value="POST">POST</option>
              </Select>
              <Field id="path" label="Path" value={path} onChange={(e) => edit(setPath)(e.target.value)} spellCheck={false}
                placeholder="/orders" hint={`Added to ${connection.config.kind === "rest" ? connection.config.base_url : "the base address"}.`} />
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <Area id="params" label="Parameters (optional)" value={params} onChange={edit(setParams)} placeholder={"status=paid\nlimit=500"}
                hint="One per line, as name=value. Keys go in the data source's sign-in, not here." />
              {method === "POST" && (
                <Area id="body" label="Request body (optional)" value={body} onChange={edit(setBody)} placeholder='{"region": "North"}'
                  hint="JSON, sent with every page request." />
              )}
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="records" label="Where the records are (optional)" value={recordsPath} spellCheck={false} placeholder="data.items"
                onChange={(e) => edit(setRecordsPath)(e.target.value)} hint="Leave blank to find the list automatically." />
              <Field id="next" label="Where the next page's address is (optional)" value={nextPath} spellCheck={false} placeholder="links.next"
                onChange={(e) => edit(setNextPath)(e.target.value)} hint="Leave blank to read one page." />
            </div>
          </>
        )}

        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" tone="quiet" onClick={showPreview} disabled={preview.isPending}>
            {preview.isPending ? "Fetching a preview" : "Preview"}
          </Button>
          {preview.data && (
            <span className="text-sm text-mist">
              {preview.data.rows.length === 0
                ? "No rows came back."
                : `First ${preview.data.rows.length} rows, ${preview.data.columns.length} columns.`}
            </span>
          )}
        </div>
        {error && <Notice>{error}</Notice>}
        {preview.data && preview.data.rows.length > 0 && (
          <DataTable caption={`Preview of ${name || "the import"}`} columns={preview.data.columns} rows={preview.data.rows} />
        )}
      </Section>

      <Section title="Save as a dataset">
        <div className="grid gap-4 lg:grid-cols-2">
          <Field id="name" label="Name" value={name} maxLength={200} placeholder="Orders"
            onChange={(e) => { setName(e.target.value); setNamed(true); }} />
          <Field id="description" label="Description (optional)" value={description} maxLength={2000}
            onChange={(e) => setDescription(e.target.value)} />
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Button type="submit" disabled={importer.isPending}>
            {importer.isPending ? "Importing" : "Import"}
          </Button>
          <p className="text-sm text-dim">
            CortexBI copies the rows now. Refresh the dataset whenever you want the latest ones.
          </p>
        </div>
      </Section>
    </form>
  );
}

export default function ImportPage() {
  const { ws, connectionId } = useParams<{ ws: string; connectionId: string }>();
  const { data: workspace } = useWorkspace(ws);
  const editor = canEdit(workspace?.role);
  const { data: connections, isPending, error } = useConnections(ws, editor);
  const connection = connections?.find((c) => c.id === connectionId);

  const back = (
    <Link href={`/w/${ws}/sources`} className="inline-flex w-fit items-center gap-1.5 text-sm text-mist hover:text-frost">
      <ArrowLeft aria-hidden className="size-4" />
      Data sources
    </Link>
  );
  if (!workspace || (editor && isPending)) return <Spinner label="Loading the data source" />;
  if (!editor) return <Notice tone="info">Editors and admins can import data. Ask an admin for access.</Notice>;
  if (error || !connection) {
    return (
      <div className="grid gap-4">
        {back}
        <Notice>We couldn&rsquo;t find this data source. It may have been removed.</Notice>
      </div>
    );
  }
  return (
    <div className="grid grid-cols-1 gap-6">
      {back}
      <PageHeader title={`Import from ${connection.name}`} />
      <p className="-mt-3 text-mist">
        {KIND_LABEL[connection.kind]} at {describeConfig(connection.config)}
      </p>
      <Importer key={connection.id} workspaceId={ws} connection={connection} />
    </div>
  );
}
