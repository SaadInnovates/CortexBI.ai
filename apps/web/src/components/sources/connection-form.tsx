"use client";

import { Button, Field, Notice, useFieldId } from "@/components/ui";
import type { Connection } from "@/lib/api/client";
import { useCheckSettings, useCreateConnection, useUpdateConnection } from "@/lib/queries";
import {
  KINDS,
  defaultConfig,
  pairsText,
  parseConnectionString,
  parsePairs,
  usesSecret,
  type Config,
  type Kind,
  type MongoConfig,
  type PostgresConfig,
  type RestConfig,
} from "@/lib/sources";
import { CircleAlert, CircleCheck } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";

export const SELECT =
  "h-11 rounded-md border border-line-strong bg-deep px-2 text-frost focus:border-signal focus:outline-none disabled:opacity-60";
export const TEXTAREA =
  "rounded-md border border-line-strong bg-deep p-3 font-mono text-sm text-frost placeholder:text-dim focus:border-signal focus:outline-none";

const SAFETY: Record<Kind, string> = {
  postgres:
    "Use a database user that can only read. CortexBI also runs every query in a read-only transaction with a time limit.",
  mongodb: "Use a user with the read role. CortexBI only reads, and refuses filters that run code on the server.",
  rest: "Any key you add is sent only to this site, never to another one that a redirect or next-page link points to.",
};

const AUTH: { value: RestConfig["auth"]; label: string }[] = [
  { value: "none", label: "None (public API)" },
  { value: "bearer", label: "Bearer token" },
  { value: "header", label: "API key in a header" },
  { value: "query", label: "API key in the address" },
  { value: "basic", label: "User name and password" },
];

export function Select({
  id,
  label,
  value,
  onChange,
  children,
  hint,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
  hint?: string;
}) {
  const selectId = useFieldId(id);
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={selectId} className="text-sm text-mist">
        {label}
      </label>
      <select
        id={selectId}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-describedby={hint ? `${selectId}-hint` : undefined}
        className={SELECT}
      >
        {children}
      </select>
      {hint && (
        <p id={`${selectId}-hint`} className="text-xs text-dim">
          {hint}
        </p>
      )}
    </div>
  );
}

function Check({ id, label, checked, onChange }: { id: string; label: string; checked: boolean; onChange: (v: boolean) => void }) {
  const inputId = useFieldId(id);
  return (
    <label htmlFor={inputId} className="flex items-center gap-2 text-sm text-mist">
      <input id={inputId} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="accent-signal" />
      {label}
    </label>
  );
}

const port = (value: string, fallback: number) => {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 && n < 65536 ? n : fallback;
};

function PostgresFields({ config, onChange }: { config: PostgresConfig; onChange: (c: PostgresConfig) => void }) {
  return (
    <div className="grid gap-4 sm:grid-cols-[minmax(0,3fr)_minmax(0,1fr)]">
      <Field id="pg-host" label="Host" value={config.host} required spellCheck={false} placeholder="db.example.com"
        onChange={(e) => onChange({ ...config, host: e.target.value.trim() })} />
      <Field id="pg-port" label="Port" inputMode="numeric" value={String(config.port)}
        onChange={(e) => onChange({ ...config, port: port(e.target.value, config.port) })} />
      <Field id="pg-database" label="Database" value={config.database} required spellCheck={false} placeholder="sales"
        onChange={(e) => onChange({ ...config, database: e.target.value.trim() })} />
      <Select id="pg-ssl" label="Encryption" value={config.ssl} onChange={(v) => onChange({ ...config, ssl: v as PostgresConfig["ssl"] })}>
        <option value="prefer">When available</option>
        <option value="require">Required</option>
        <option value="disable">Off</option>
      </Select>
      <Field id="pg-user" label="User" value={config.user} required spellCheck={false} autoComplete="off" placeholder="cortexbi_reader"
        onChange={(e) => onChange({ ...config, user: e.target.value.trim() })} />
    </div>
  );
}

function MongoFields({ config, onChange }: { config: MongoConfig; onChange: (c: MongoConfig) => void }) {
  return (
    <div className="grid gap-4">
      <Check id="mongo-srv" label="It's a mongodb+srv:// cluster address (MongoDB Atlas and similar)" checked={config.srv}
        onChange={(srv) => onChange({ ...config, srv, tls: srv || config.tls })} />
      <div className="grid gap-4 sm:grid-cols-[minmax(0,3fr)_minmax(0,1fr)]">
        <Field id="mongo-host" label={config.srv ? "Cluster address" : "Host"} value={config.host} required spellCheck={false}
          placeholder={config.srv ? "cluster0.ab12c.mongodb.net" : "mongo.example.com"}
          onChange={(e) => onChange({ ...config, host: e.target.value.trim() })} />
        {!config.srv && (
          <Field id="mongo-port" label="Port" inputMode="numeric" value={String(config.port)}
            onChange={(e) => onChange({ ...config, port: port(e.target.value, config.port) })} />
        )}
        <Field id="mongo-user" label="User (optional)" value={config.user ?? ""} spellCheck={false} autoComplete="off"
          onChange={(e) => onChange({ ...config, user: e.target.value.trim() || null })} />
        <Field id="mongo-auth" label="Sign-in database" value={config.auth_source} spellCheck={false}
          onChange={(e) => onChange({ ...config, auth_source: e.target.value.trim() || "admin" })} />
        <Field id="mongo-db" label="Default database (optional)" value={config.database ?? ""} spellCheck={false} placeholder="shop"
          onChange={(e) => onChange({ ...config, database: e.target.value.trim() || null })} />
      </div>
      {!config.srv && <Check id="mongo-tls" label="Use TLS" checked={config.tls} onChange={(tls) => onChange({ ...config, tls })} />}
    </div>
  );
}

function RestFields({
  config,
  onChange,
  headers,
  onHeaders,
}: {
  config: RestConfig;
  onChange: (c: RestConfig) => void;
  headers: string;
  onHeaders: (text: string) => void;
}) {
  const headersId = useFieldId("rest-headers");
  return (
    <div className="grid gap-4">
      <Field id="rest-url" label="Base address" value={config.base_url} required spellCheck={false} inputMode="url"
        placeholder="https://api.example.com/v1" hint="Each import adds its own path to this, like /orders."
        onChange={(e) => onChange({ ...config, base_url: e.target.value.trim() })} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Select id="rest-auth" label="Sign-in" value={config.auth} onChange={(v) => onChange({ ...config, auth: v as RestConfig["auth"] })}>
          {AUTH.map((a) => (
            <option key={a.value} value={a.value}>
              {a.label}
            </option>
          ))}
        </Select>
        {config.auth === "header" && (
          <Field id="rest-header" label="Header name" value={config.auth_header ?? ""} required spellCheck={false} placeholder="X-API-Key"
            onChange={(e) => onChange({ ...config, auth_header: e.target.value.trim() || null })} />
        )}
        {config.auth === "query" && (
          <Field id="rest-param" label="Parameter name" value={config.auth_param ?? ""} required spellCheck={false} placeholder="api_key"
            onChange={(e) => onChange({ ...config, auth_param: e.target.value.trim() || null })} />
        )}
        {config.auth === "basic" && (
          <Field id="rest-user" label="User name" value={config.username ?? ""} required spellCheck={false} autoComplete="off"
            onChange={(e) => onChange({ ...config, username: e.target.value.trim() || null })} />
        )}
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer text-mist hover:text-frost">Extra headers</summary>
        <div className="mt-3 grid gap-1.5">
          <label htmlFor={headersId} className="text-sm text-mist">
            One per line, as name=value
          </label>
          <textarea id={headersId} rows={3} value={headers} onChange={(e) => onHeaders(e.target.value)} spellCheck={false}
            placeholder="Accept-Language=en" aria-describedby={`${headersId}-hint`} className={TEXTAREA} />
          <p id={`${headersId}-hint`} className="text-xs text-dim">
            For settings only. Keys and tokens go in the sign-in above, where they are stored encrypted.
          </p>
        </div>
      </details>
    </div>
  );
}

function secretLabel(config: Config): string {
  if (config.kind !== "rest") return "Password";
  return config.auth === "bearer" ? "Token" : config.auth === "basic" ? "Password" : "API key";
}

export function ConnectionForm({
  workspaceId,
  connection,
  onDone,
  onCancel,
}: {
  workspaceId: string;
  connection?: Connection;
  onDone: (saved: Connection) => void;
  onCancel?: () => void;
}) {
  const create = useCreateConnection(workspaceId);
  const update = useUpdateConnection(workspaceId);
  const check = useCheckSettings(workspaceId);
  const [name, setName] = useState(connection?.name ?? "");
  const [config, setConfig] = useState<Config>(connection?.config ?? defaultConfig("postgres"));
  const [secret, setSecret] = useState("");
  const [headers, setHeaders] = useState(connection?.config.kind === "rest" ? pairsText(connection.config.headers) : "");
  const [paste, setPaste] = useState("");
  const [problem, setProblem] = useState<string>();
  const [result, setResult] = useState<{ ok: boolean; message: string }>();
  const pending = create.isPending || update.isPending;
  const error = problem ?? create.error?.message ?? update.error?.message ?? check.error?.message;
  const keepsSecret = Boolean(connection?.has_secret && connection.config.kind === config.kind);

  function change(next: Config) {
    setConfig(next);
    setResult(undefined);
    setProblem(undefined);
  }

  function choose(kind: Kind) {
    change(defaultConfig(kind));
    setSecret("");
    setHeaders("");
  }

  function fillFromString() {
    const parsed = parseConnectionString(paste);
    if (!parsed.ok) {
      setProblem(parsed.error);
      return;
    }
    const next = parsed.value.config;
    change(next);
    if (parsed.value.secret) setSecret(parsed.value.secret);
    if (!name.trim()) setName(next.kind === "postgres" ? next.database : next.kind === "mongodb" ? next.host : "");
    setPaste(""); // don't leave the password sitting in a plain text box
  }

  /** The settings to send, or null after explaining what's wrong. */
  function built(): Config | null {
    if (config.kind !== "rest") return config;
    const parsed = parsePairs(headers, "extra headers");
    if (!parsed.ok) {
      setProblem(parsed.error);
      return null;
    }
    return { ...config, headers: parsed.value };
  }

  async function test() {
    const settings = built();
    if (!settings) return;
    setResult(undefined);
    const answer = await check.mutateAsync({
      config: settings,
      secret: secret || null,
      connection_id: connection?.id ?? null,
    });
    setResult(answer);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const settings = built();
    if (!settings) return;
    const saved = connection
      ? await update.mutateAsync({ id: connection.id, name: name.trim(), config: settings, ...(secret ? { secret } : {}) })
      : await create.mutateAsync({ name: name.trim(), config: settings, secret: secret || null });
    onDone(saved);
  }

  const showSecret = usesSecret(config);
  return (
    <form onSubmit={submit} className="grid gap-5 rounded-2xl border border-line bg-deep shadow-card p-5">
      <h2 className="font-semibold">{connection ? `Edit ${connection.name}` : "Add a data source"}</h2>

      {!connection && (
        <fieldset className="grid gap-2">
          <legend className="mb-1.5 text-sm text-mist">Type</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {KINDS.map((k) => (
              <label
                key={k.kind}
                className={`grid cursor-pointer gap-0.5 rounded-lg border px-3 py-2.5 text-sm has-focus-visible:outline-2 has-focus-visible:outline-signal ${
                  config.kind === k.kind ? "border-signal bg-signal/5" : "border-line-strong hover:border-mist"
                }`}
              >
                <span className="flex items-center gap-2 text-frost">
                  <input type="radio" name="kind" value={k.kind} checked={config.kind === k.kind} onChange={() => choose(k.kind)}
                    className="accent-signal" />
                  {k.label}
                </span>
                <span className="pl-5 text-xs text-dim">{k.hint}</span>
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {config.kind !== "rest" && (
        <details className="rounded-lg border border-line px-4 py-3 text-sm">
          <summary className="cursor-pointer text-mist hover:text-frost">Paste a connection string instead</summary>
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <div className="min-w-0 flex-1">
              <Field id="paste" label="Connection string" value={paste} onChange={(e) => setPaste(e.target.value)} spellCheck={false}
                autoComplete="off" placeholder={config.kind === "postgres" ? "postgresql://user:password@host:5432/database" : "mongodb+srv://user:password@cluster/database"} />
            </div>
            <Button type="button" tone="quiet" onClick={fillFromString} disabled={!paste.trim()}>
              Fill in the fields
            </Button>
          </div>
        </details>
      )}

      <Field id="connection-name" label="Name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={80}
        placeholder={config.kind === "rest" ? "Billing API" : "Sales warehouse"} />

      {config.kind === "postgres" && <PostgresFields config={config} onChange={change} />}
      {config.kind === "mongodb" && <MongoFields config={config} onChange={change} />}
      {config.kind === "rest" && (
        <RestFields config={config} onChange={change} headers={headers} onHeaders={(text) => { setHeaders(text); setResult(undefined); }} />
      )}

      {showSecret && (
        <Field id="connection-secret" label={secretLabel(config)} type="password" autoComplete="new-password" spellCheck={false}
          value={secret} onChange={(e) => { setSecret(e.target.value); setResult(undefined); }}
          placeholder={keepsSecret ? "Leave blank to keep the saved one" : undefined}
          hint="Stored encrypted and never shown again." />
      )}

      <p className="text-sm text-dim">{SAFETY[config.kind]}</p>

      {result && (
        <p role="status" className={`flex items-start gap-2 text-sm ${result.ok ? "text-ok" : "text-danger"}`}>
          {result.ok ? <CircleCheck aria-hidden className="mt-0.5 size-4 shrink-0" /> : <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />}
          <span>{result.message}</span>
        </p>
      )}
      {error && <Notice>{error}</Notice>}

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={pending || !name.trim()}>
          {pending ? "Saving" : connection ? "Save changes" : "Save and import data"}
        </Button>
        <Button type="button" tone="quiet" onClick={test} disabled={check.isPending || pending}>
          {check.isPending ? "Connecting" : "Test connection"}
        </Button>
        {onCancel && (
          <Button type="button" tone="quiet" onClick={onCancel} disabled={pending}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}
