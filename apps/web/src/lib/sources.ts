/** Data sources: labels, defaults, and parsing what people paste (connection strings, JSON, parameters). */

import type { Schemas } from "./api/client";

export type Kind = "postgres" | "mongodb" | "rest";
export type PostgresConfig = Schemas["PostgresConfig"];
export type MongoConfig = Schemas["MongoConfig"];
export type RestConfig = Schemas["RestConfig"];
export type Config = PostgresConfig | MongoConfig | RestConfig;
export type PostgresQuery = Schemas["PostgresQuery"];
export type MongoQuery = Schemas["MongoQuery"];
export type RestQuery = Schemas["RestQuery"];
export type Query = PostgresQuery | MongoQuery | RestQuery;

export const KINDS: { kind: Kind; label: string; hint: string }[] = [
  { kind: "postgres", label: "PostgreSQL", hint: "A table, or the result of a SELECT query" },
  { kind: "mongodb", label: "MongoDB", hint: "A collection, with an optional filter" },
  { kind: "rest", label: "REST API", hint: "JSON from an HTTPS endpoint, across pages" },
];

export const KIND_LABEL: Record<Kind, string> = { postgres: "PostgreSQL", mongodb: "MongoDB", rest: "REST API" };

export function defaultConfig(kind: Kind): Config {
  if (kind === "postgres") return { kind, host: "", port: 5432, database: "", user: "", ssl: "prefer" };
  if (kind === "mongodb") return { kind, host: "", port: 27017, srv: false, user: null, auth_source: "admin", tls: false, database: null };
  return { kind, base_url: "https://", auth: "none", auth_header: null, auth_param: null, username: null, headers: {} };
}

/** Where a source lives, in a few words: "db.example.com:5432/sales". */
export function describeConfig(config: Config): string {
  if (config.kind === "postgres") return `${config.host}:${config.port}/${config.database}`;
  if (config.kind === "mongodb") {
    const where = config.srv ? config.host : `${config.host}:${config.port}`;
    return config.database ? `${where}/${config.database}` : where;
  }
  return config.base_url;
}

/** Whether these settings sign in with a password or key (mirrors the API's rule). */
export function usesSecret(config: Config): boolean {
  if (config.kind === "rest") return config.auth !== "none";
  if (config.kind === "mongodb") return Boolean(config.user);
  return true;
}

export type Parsed<T> = { ok: true; value: T } | { ok: false; error: string };

/**
 * Fields from a pasted connection string, so people can copy one from their provider's console. The
 * password comes back separately: it goes in the secret field and is never kept in the settings.
 */
export function parseConnectionString(text: string): Parsed<{ config: Config; secret: string }> {
  const raw = text.trim();
  const scheme = /^(postgres(?:ql)?|mongodb(?:\+srv)?):\/\//i.exec(raw)?.[1]?.toLowerCase();
  if (!scheme) return { ok: false, error: "Paste an address that starts with postgresql://, mongodb:// or mongodb+srv://." };
  if (raw.slice(scheme.length + 3).split("/")[0]?.includes(",")) {
    return { ok: false, error: "Addresses with several hosts aren't supported. Use the mongodb+srv:// address instead." };
  }
  let url: URL;
  try {
    url = new URL(`http://${raw.slice(scheme.length + 3)}`);
  } catch {
    return { ok: false, error: "That address couldn't be read. Check it for typos." };
  }
  const user = decodeURIComponent(url.username);
  const secret = decodeURIComponent(url.password);
  const database = decodeURIComponent(url.pathname.replace(/^\//, ""));
  const params = url.searchParams;
  const host = url.hostname.replace(/^\[|\]$/g, "");
  if (!host) return { ok: false, error: "The address has no host name." };

  if (scheme.startsWith("postgres")) {
    const mode = params.get("sslmode");
    const ssl = mode === "disable" ? "disable" : mode && mode !== "prefer" && mode !== "allow" ? "require" : "prefer";
    return {
      ok: true,
      value: { config: { kind: "postgres", host, port: Number(url.port || 5432), database, user, ssl }, secret },
    };
  }
  const srv = scheme === "mongodb+srv";
  const tlsParam = params.get("tls") ?? params.get("ssl");
  return {
    ok: true,
    value: {
      config: {
        kind: "mongodb",
        host,
        port: Number(url.port || 27017),
        srv,
        user: user || null,
        auth_source: params.get("authSource") ?? "admin",
        tls: srv ? tlsParam !== "false" : tlsParam === "true",
        database: database || null,
      },
      secret,
    },
  };
}

/** A JSON object from a text box; empty means none. */
export function parseJsonObject(text: string, what: string): Parsed<Record<string, unknown> | null> {
  if (!text.trim()) return { ok: true, value: null };
  try {
    const value: unknown = JSON.parse(text);
    if (value && typeof value === "object" && !Array.isArray(value)) return { ok: true, value: value as Record<string, unknown> };
    return { ok: false, error: `The ${what} must be a JSON object, like {"region": "North"}.` };
  } catch (error) {
    return { ok: false, error: `The ${what} isn't valid JSON: ${(error as Error).message}` };
  }
}

/** A JSON request body: an object or a list. */
export function parseJsonBody(text: string): Parsed<Record<string, unknown> | unknown[] | null> {
  if (!text.trim()) return { ok: true, value: null };
  try {
    const value: unknown = JSON.parse(text);
    if (value && typeof value === "object") return { ok: true, value: value as Record<string, unknown> | unknown[] };
    return { ok: false, error: "The request body must be a JSON object or list." };
  } catch (error) {
    return { ok: false, error: `The request body isn't valid JSON: ${(error as Error).message}` };
  }
}

/** "name=value" lines (headers or address parameters) as an object. */
export function parsePairs(text: string, what: string): Parsed<Record<string, string>> {
  const pairs: Record<string, string> = {};
  for (const [index, line] of text.split("\n").entries()) {
    if (!line.trim()) continue;
    const at = line.indexOf("=");
    const name = at > 0 ? line.slice(0, at).trim() : "";
    if (!name) return { ok: false, error: `Line ${index + 1} of the ${what} needs the form name=value.` };
    pairs[name] = line.slice(at + 1).trim();
  }
  return { ok: true, value: pairs };
}

export const pairsText = (pairs: Record<string, string> | undefined) =>
  Object.entries(pairs ?? {})
    .map(([name, value]) => `${name}=${value}`)
    .join("\n");

/** A dataset name from what is being imported: "orders" from "sales.orders" or "/v1/orders?page=1". */
export function suggestName(query: Query): string {
  const last =
    query.kind === "postgres"
      ? ((query.table ?? "").split(".").at(-1) ?? "")
      : query.kind === "mongodb"
        ? query.collection
        : ((query.path.split("?")[0] ?? "").split("/").filter(Boolean).at(-1) ?? "").replace(/\.[a-z0-9]+$/i, "");
  const words = last.replace(/[._-]+/g, " ").trim();
  if (!words) return query.kind === "postgres" ? "Query result" : "API data";
  return words.replace(/^\w/, (c) => c.toUpperCase());
}
