"use client";

import { Button, Field, Notice, PageHeader, Spinner, useFieldId } from "@/components/ui";
import type { ApiKey, ApiKeyCreated, ApiKeyIn } from "@/lib/api/client";
import { ago } from "@/lib/format";
import { useApiKeys, useCreateApiKey, useRevokeApiKey, useWorkspace } from "@/lib/queries";
import { canAdmin } from "@/lib/roles";
import { Check, Copy, KeyRound } from "lucide-react";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

type Access = ApiKeyIn["role"];
type Lifetime = "30" | "90" | "365" | "never";

const ACCESS: { value: Access; label: string; hint: string }[] = [
  { value: "viewer", label: "Read only", hint: "Datasets, analyses, alerts and dashboards" },
  { value: "editor", label: "Read and change", hint: "Also upload data, run analyses and ask questions" },
];
const LIFETIMES: { value: Lifetime; label: string }[] = [
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
  { value: "365", label: "1 year" },
  { value: "never", label: "Never" },
];
const SELECT =
  "h-11 rounded-md border border-line-strong bg-deep px-2 text-sm text-frost focus:border-signal disabled:opacity-60";

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      tone="quiet"
      className="h-9 shrink-0 px-3"
      aria-label={copied ? `${label} copied` : `Copy ${label}`}
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
      }}
    >
      {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

/** The new key, once: it can't be shown again. */
function NewKey({ created, workspaceId }: { created: ApiKeyCreated; workspaceId: string }) {
  const keyId = useFieldId("new-key");
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  const example = `curl -H "Authorization: Bearer ${created.key}" \\\n  ${origin}/api/v1/workspaces/${workspaceId}/datasets`;
  return (
    <div className="grid min-w-0 gap-4 rounded-lg border border-flare/50 bg-flare/5 p-4" role="status">
      <p className="text-sm text-frost">
        Copy &ldquo;{created.name}&rdquo; now. For your safety it won&rsquo;t be shown again; if you lose it, revoke it
        and make a new one.
      </p>
      <div className="grid min-w-0 gap-1.5">
        <label htmlFor={keyId} className="text-sm text-mist">
          API key
        </label>
        <div className="flex gap-2">
          <input
            id={keyId}
            readOnly
            value={created.key}
            onFocus={(e) => e.currentTarget.select()}
            className="h-9 min-w-0 flex-1 rounded-md border border-line-strong bg-deep px-3 font-mono text-xs text-frost"
          />
          <CopyButton text={created.key} label="API key" />
        </div>
      </div>
      <div className="grid min-w-0 gap-1.5">
        <p className="text-sm text-mist">Try it: list this workspace&rsquo;s datasets</p>
        <div className="flex min-w-0 items-start gap-2">
          <pre className="min-w-0 flex-1 overflow-x-auto rounded-md border border-line bg-abyss p-3 font-mono text-xs leading-relaxed text-frost">
            {example}
          </pre>
          <CopyButton text={example} label="example" />
        </div>
      </div>
    </div>
  );
}

function CreateKey({ workspaceId }: { workspaceId: string }) {
  const create = useCreateApiKey(workspaceId);
  const [name, setName] = useState("");
  const [access, setAccess] = useState<Access>("viewer");
  const [lifetime, setLifetime] = useState<Lifetime>("90");
  const [created, setCreated] = useState<ApiKeyCreated>();
  const nameId = useFieldId("key-name");
  const accessId = useFieldId("key-access");
  const lifetimeId = useFieldId("key-lifetime");
  const headingId = useFieldId("create-key");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setCreated(undefined);
    const result = await create.mutateAsync({
      name: name.trim(),
      role: access,
      expires_in_days: lifetime === "never" ? null : (Number(lifetime) as 30 | 90 | 365),
    });
    setCreated(result);
    setName("");
  }

  return (
    <section aria-labelledby={headingId} className="grid min-w-0 gap-4 rounded-2xl border border-line bg-deep shadow-card p-5">
      <h2 id={headingId} className="font-semibold">
        Create a key
      </h2>
      <form onSubmit={submit} className="grid min-w-0 gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
        <div className="sm:col-span-3">
          <Field
            id={nameId}
            label="Name"
            required
            maxLength={80}
            autoComplete="off"
            placeholder="Nightly export"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="grid min-w-0 content-start gap-1.5">
          <label htmlFor={accessId} className="text-sm text-mist">
            Access
          </label>
          <select id={accessId} value={access} onChange={(e) => setAccess(e.target.value as Access)} className={SELECT}>
            {ACCESS.map((a) => (
              <option key={a.value} value={a.value}>
                {a.label}
              </option>
            ))}
          </select>
        </div>
        <div className="grid min-w-0 content-start gap-1.5">
          <label htmlFor={lifetimeId} className="text-sm text-mist">
            Expires after
          </label>
          <select
            id={lifetimeId}
            value={lifetime}
            onChange={(e) => setLifetime(e.target.value as Lifetime)}
            className={SELECT}
          >
            {LIFETIMES.map((l) => (
              <option key={l.value} value={l.value}>
                {l.label}
              </option>
            ))}
          </select>
        </div>
        <Button type="submit" disabled={create.isPending || !name.trim()} className="h-11">
          {create.isPending ? "Creating" : "Create key"}
        </Button>
      </form>
      <p className="text-sm text-dim">
        {ACCESS.find((a) => a.value === access)?.hint}. A key acts as you, so it never does more than you can; if you
        leave this workspace, your keys stop working.
      </p>
      {create.error && <Notice>{create.error.message}</Notice>}
      {created && <NewKey created={created} workspaceId={workspaceId} />}
    </section>
  );
}

function KeyRow({ apiKey, workspaceId }: { apiKey: ApiKey; workspaceId: string }) {
  const revoke = useRevokeApiKey(workspaceId);
  const access = ACCESS.find((a) => a.value === apiKey.role)?.label ?? apiKey.role;
  const expiry = apiKey.expires_at
    ? apiKey.expired
      ? `Expired ${ago(apiKey.expires_at)}`
      : `Expires ${ago(apiKey.expires_at)}`
    : "Never expires";
  return (
    <li className="grid gap-2 px-5 py-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <KeyRound aria-hidden className={`size-5 shrink-0 ${apiKey.expired ? "text-dim" : "text-signal"}`} />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium text-frost">
            {apiKey.name}
            <span className="ml-2 font-mono text-xs font-normal text-dim">{apiKey.prefix}…</span>
          </p>
          <p className="text-sm text-mist">
            {access}. Made {apiKey.created_by_name ? `by ${apiKey.created_by_name} ` : ""}
            {ago(apiKey.created_at)}, {apiKey.last_used_at ? `last used ${ago(apiKey.last_used_at)}` : "not used yet"}.{" "}
            <span className={apiKey.expired ? "text-flare" : undefined}>{expiry}.</span>
          </p>
        </div>
        <Button
          tone="danger"
          className="h-9 px-3"
          disabled={revoke.isPending}
          onClick={() => {
            if (window.confirm(`Revoke "${apiKey.name}"? Anything using it stops working right away.`)) {
              revoke.mutate(apiKey.id);
            }
          }}
        >
          {revoke.isPending ? "Revoking" : "Revoke"}
        </Button>
      </div>
      {revoke.error && <Notice>{revoke.error.message}</Notice>}
    </li>
  );
}

export default function ApiKeysPage() {
  const { ws } = useParams<{ ws: string }>();
  const { data: workspace } = useWorkspace(ws);
  const admin = canAdmin(workspace?.role);
  const { data: keys, isPending, error } = useApiKeys(ws, admin);

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="API keys"
        description={
          <>
            Let scripts and other tools use {workspace?.name ?? "this workspace"} through the API. Send the key in an{" "}
            <code className="font-mono text-sm text-frost">Authorization: Bearer</code> header. A key works only in this
            workspace.
          </>
        }
      />
      {!workspace ? (
        <Spinner label="Loading" />
      ) : !admin ? (
        <Notice tone="info">Only admins and owners can create and revoke API keys. Ask one if you need a key.</Notice>
      ) : (
        <>
          <CreateKey workspaceId={ws} />
          {isPending ? (
            <Spinner label="Loading keys" />
          ) : error ? (
            <Notice>We couldn&rsquo;t load the keys. Refresh to try again.</Notice>
          ) : keys.length === 0 ? (
            <p className="text-sm text-dim">No keys yet. Keys you create appear here, with when each was last used.</p>
          ) : (
            <ul aria-label="API keys" className="divide-y divide-line rounded-2xl border border-line bg-deep shadow-card">
              {keys.map((k) => (
                <KeyRow key={k.id} apiKey={k} workspaceId={ws} />
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
