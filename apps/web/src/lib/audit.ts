import type { AuditEntry } from "@/lib/api/client";
import { bytes } from "@/lib/format";

type Details = Record<string, unknown>;
const str = (v: unknown) => (typeof v === "string" ? v : undefined);
const num = (v: unknown) => (typeof v === "number" ? v : undefined);
const role = (v: unknown) => (str(v) ? `as ${str(v)}` : "");

/** What happened, in words. Unknown actions fall back to the action name. */
const DESCRIBE: Record<string, (d: Details) => string> = {
  "workspace.created": () => "created the workspace",
  "workspace.updated": () => "changed workspace settings",
  "member.added": (d) => `added a member ${role(d.role)}`,
  "member.removed": () => "removed a member",
  "member.role_changed": (d) =>
    str(d.old) && str(d.new) ? `changed a member’s role from ${d.old} to ${d.new}` : "changed a member’s role",
  "invitation.created": (d) => `invited ${str(d.email) ?? "someone"} ${role(d.role)}`,
  "invitation.accepted": (d) => `joined from an invitation ${role(d.role)}`,
  "invitation.withdrawn": (d) => `withdrew the invitation for ${str(d.email) ?? "someone"}`,
  "dataset.uploaded": (d) => `uploaded a dataset${num(d.size_bytes) ? ` (${bytes(num(d.size_bytes)!)})` : ""}`,
  "dataset.imported": (d) => `imported a dataset${str(d.kind) ? ` from ${d.kind}` : ""}`,
  "dataset.refreshed": () => "refreshed a dataset",
  "dataset.deleted": (d) => `deleted the dataset ${str(d.name) ? `“${d.name}”` : ""}`.trim(),
  "dataset.schedule_set": () => "changed a dataset’s refresh schedule",
  "dataset.semantic_model_updated": () => "edited a dataset’s column roles",
  "connection.created": (d) => `added a ${str(d.kind) ?? ""} data source`.replace("  ", " "),
  "connection.updated": () => "edited a data source",
  "connection.deleted": () => "removed a data source",
  "run.created": () => "started an analysis",
  "conversation.created": () => "started a conversation",
  "dashboard.created": () => "created a dashboard",
  "dashboard.deleted": () => "deleted a dashboard",
  "dashboard.shared": () => "made a dashboard’s public link",
  "dashboard.unshared": () => "turned off a dashboard’s public link",
  "notifications.channel_created": (d) => `added a ${str(d.kind) ?? "notification"} channel`,
  "notifications.channel_updated": () => "edited a notification channel",
  "notifications.channel_deleted": () => "removed a notification channel",
  "notifications.secret_rotated": () => "rotated a webhook signing secret",
  "api_key.created": (d) => `created an API key${str(d.role) ? ` (${d.role === "editor" ? "read and change" : "read only"})` : ""}`,
  "api_key.revoked": () => "revoked an API key",
  "user.registered": () => "signed up",
  "demo.started": () => "started the demo",
};

export function describeEvent(entry: Pick<AuditEntry, "action" | "details">): string {
  const fn = DESCRIBE[entry.action];
  return fn ? fn(entry.details) : entry.action.replace(/[._]/g, " ");
}
