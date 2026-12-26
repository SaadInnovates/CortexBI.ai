import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Workspace = Schemas["WorkspaceOut"];
export type Dataset = Schemas["DatasetOut"];
export type DatasetDetail = Schemas["DatasetDetail"];
export type DatasetVersion = Schemas["DatasetVersionOut"];
export type Run = Schemas["RunOut"];
export type ApiKey = Schemas["ApiKeyOut"];
export type ApiKeyCreated = Schemas["ApiKeyCreated"];
export type ApiKeyIn = Schemas["ApiKeyIn"];
export type AuditEntry = Schemas["AuditOut"];
export type RunDetail = Schemas["RunDetail"];
export type Conversation = Schemas["ConversationOut"];
export type ConversationDetail = Schemas["ConversationDetail"];
export type ChatMessage = Schemas["ChatMessageOut"];
export type User = Schemas["UserOut"];
export type AiUsage = Schemas["AiUsageOut"];
export type UsageBreakdown = Schemas["UsageBreakdown"];
export type Dashboard = Schemas["DashboardOut"];
export type DashboardDetail = Schemas["DashboardDetail"];
export type Widget = Schemas["WidgetOut"];
export type Alert = Schemas["AlertOut"];
export type Schedule = Schemas["ScheduleOut"];
export type Channel = Schemas["ChannelOut"];
export type ChannelIn = Schemas["ChannelIn"];
export type ChannelUpdate = Schemas["ChannelUpdate"];
export type SemanticModel = Schemas["SemanticModel"];
export type SemanticSuggestion = Schemas["SemanticSuggestionOut"];
export type ColumnSuggestion = Schemas["ColumnSuggestionOut"];
export type Connection = Schemas["ConnectionOut"];
export type ConnectionIn = Schemas["ConnectionIn"];
export type ConnectionUpdate = Schemas["ConnectionUpdate"];
export type ConnectedDatasetIn = Schemas["ConnectedDatasetIn"];
export type SourcePreview = Schemas["SourcePreviewOut"];
export type DatasetSource = Schemas["DatasetSource"];
export type Member = Schemas["MemberOut"];
export type Role = Schemas["MemberOut"]["role"];
export type Invitation = Schemas["InvitationOut"];
export type InvitationPreview = Schemas["InvitationPreview"];

const AUTH_PATHS = ["/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/refresh"];

let refreshing: Promise<boolean> | null = null;

/** One refresh at a time: concurrent 401s wait for the same rotation. */
export function refreshSession(): Promise<boolean> {
  refreshing ??= fetch("/api/v1/auth/refresh", { method: "POST", credentials: "same-origin" })
    .then((response) => response.ok)
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

/**
 * fetch for API calls: same-origin cookies, and on a 401 one silent refresh and retry.
 * Used by the typed client and directly for uploads and streamed (SSE) responses.
 */
export async function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const request = new Request(input, { credentials: "same-origin", ...init });
  const retry = request.clone();
  const response = await fetch(request);
  const path = new URL(request.url, location.origin).pathname;
  if (response.status !== 401 || AUTH_PATHS.includes(path)) return response;
  if (!(await refreshSession())) {
    if (!location.pathname.startsWith("/login")) {
      // Outside React (no router here); a full load also drops any cached data from the old session.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
    }
    return response;
  }
  return fetch(retry);
}

export const api = createClient<paths>({ baseUrl: "", fetch: (request) => apiFetch(request) });

/** RFC 7807 problem details from the API, as a readable message. */
export function problemMessage(error: unknown, fallback = "Something went wrong. Try again."): string {
  if (error && typeof error === "object") {
    const e = error as { detail?: unknown; title?: unknown; errors?: { msg?: string; loc?: unknown[] }[] };
    if (Array.isArray(e.errors) && e.errors[0]?.msg) return fieldMessage(e.errors[0]);
    if (Array.isArray(e.detail)) {
      const first = e.detail[0] as { msg?: string } | undefined;
      if (first?.msg) return String(first.msg).replace(/^Value error, /, "");
    }
    if (typeof e.detail === "string" && e.detail) return e.detail;
    if (typeof e.title === "string" && e.title) return e.title;
  }
  return fallback;
}

function fieldMessage(error: { msg?: string; loc?: unknown[] }): string {
  const raw = String(error.msg ?? "").replace(/^Value error, /, "");
  const name = String(error.loc?.at(-1) ?? "");
  const field = name ? name.charAt(0).toUpperCase() + name.slice(1).replaceAll("_", " ") : "This field";
  const atLeast = /at least (\d+) character/.exec(raw);
  if (atLeast) return `${field} must be at least ${atLeast[1]} characters.`;
  const atMost = /at most (\d+) character/.exec(raw);
  if (atMost) return `${field} must be at most ${atMost[1]} characters.`;
  if (/email/i.test(name) || /email address/i.test(raw)) return "Enter a valid email address.";
  if (/field required/i.test(raw)) return `${field} is required.`;
  return raw.charAt(0).toUpperCase() + raw.slice(1);
}

/** Unwrap an openapi-fetch result or throw with the API's message (for TanStack Query). */
export function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (result.error !== undefined || result.data === undefined) {
    throw new Error(problemMessage(result.error));
  }
  return result.data;
}
