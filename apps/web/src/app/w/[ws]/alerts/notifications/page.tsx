"use client";

import { Button, Field, Notice, PageHeader, Spinner, useFieldId } from "@/components/ui";
import type { Channel } from "@/lib/api/client";
import { ago } from "@/lib/format";
import {
  useChannelOptions,
  useChannels,
  useCreateChannel,
  useDeleteChannel,
  useMe,
  useMembers,
  useRotateSigningSecret,
  useTestChannel,
  useUpdateChannel,
  useWorkspace,
} from "@/lib/queries";
import { canAdmin } from "@/lib/roles";
import { Check, CircleAlert, CircleCheck, Copy, Hash, Mail, Send, Webhook, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

type Severity = Channel["min_severity"];
type Mode = Channel["mode"];
type Kind = Channel["kind"];
type Done = (message?: string, signingSecret?: string) => void;

const SEVERITIES: { value: Severity; label: string; hint: string }[] = [
  { value: "critical", label: "Critical only", hint: "Large drops, extreme outliers" },
  { value: "warning", label: "Warnings and critical", hint: "Anything that may need action" },
  { value: "info", label: "Everything", hint: "Including good news" },
];

const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "instant", label: "As they happen", hint: "One message after each analysis" },
  { value: "digest", label: "Daily digest", hint: "One message a day at 08:00 UTC" },
];

const KINDS: { value: Kind; label: string; hint: string; icon: LucideIcon; placeholder: string }[] = [
  { value: "slack", label: "Slack", hint: "Post to a Slack channel", icon: Hash, placeholder: "#cortexbi-alerts" },
  { value: "email", label: "Email", hint: "Email members you choose", icon: Mail, placeholder: "Data team" },
  { value: "webhook", label: "Webhook", hint: "Send signed JSON to your system", icon: Webhook, placeholder: "Incident tool" },
];
const KIND = Object.fromEntries(KINDS.map((k) => [k.value, k])) as Record<Kind, (typeof KINDS)[number]>;

function describe(channel: Channel): string {
  const which = SEVERITIES.find((s) => s.value === channel.min_severity)?.label ?? channel.min_severity;
  const when = channel.mode === "digest" ? "once a day" : "as they happen";
  return `${which}, ${when}`;
}

function destination(channel: Channel): string {
  if (channel.kind === "email") {
    const n = channel.recipients.length;
    return `Email to ${n === 1 ? channel.recipients[0] : `${n} members`}`;
  }
  if (channel.kind === "webhook") return `Webhook to ${channel.host ?? "your endpoint"}`;
  return `Slack webhook ${channel.secret_hint}`;
}

function sentTo(channel: Channel): string {
  if (channel.kind === "email") return "A test email was sent.";
  if (channel.kind === "webhook") return "A signed test event was delivered.";
  return "A test message was posted to Slack.";
}

function fixHint(channel: Channel): string {
  if (channel.kind === "email") return "Check the recipients with Edit.";
  if (channel.kind === "webhook") return "Check that the endpoint is up and accepts POST requests, or change the address with Edit.";
  return "If the webhook was removed in Slack, create a new one and paste it in with Edit.";
}

function Choice<T extends string>({
  legend,
  name,
  options,
  value,
  onChange,
}: {
  legend: string;
  name: string;
  options: { value: T; label: string; hint: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1.5 text-sm text-mist">{legend}</legend>
      <div className="grid gap-2 sm:grid-cols-3">
        {options.map((o) => (
          <label
            key={o.value}
            className={`grid cursor-pointer gap-0.5 rounded-lg border px-3 py-2.5 text-sm has-focus-visible:outline-2 has-focus-visible:outline-signal ${
              value === o.value ? "border-signal bg-signal/5" : "border-line-strong hover:border-mist"
            }`}
          >
            <span className="flex items-center gap-2 text-frost">
              <input
                type="radio"
                name={name}
                value={o.value}
                checked={value === o.value}
                onChange={() => onChange(o.value)}
                className="accent-signal"
              />
              {o.label}
            </span>
            <span className="pl-5 text-xs text-dim">{o.hint}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Recipients({
  workspaceId,
  value,
  onChange,
}: {
  workspaceId: string;
  value: string[];
  onChange: (value: string[]) => void;
}) {
  const { data: members, isPending } = useMembers(workspaceId);
  const id = useFieldId("recipient");
  if (isPending) return <Spinner label="Loading members" />;
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1.5 text-sm text-mist">Send to</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {members?.map((m) => {
          const email = m.email.toLowerCase();
          const checked = value.includes(email);
          return (
            <label
              key={m.user_id}
              htmlFor={`${id}-${m.user_id}`}
              className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 text-sm has-focus-visible:outline-2 has-focus-visible:outline-signal ${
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
      <p className="text-xs text-dim">
        Alert emails go only to members of this workspace. Anyone you remove from the team stops getting them.
      </p>
    </fieldset>
  );
}

function SigningSecret({ secret }: { secret: string }) {
  const [copied, setCopied] = useState(false);
  const id = useFieldId("signing-secret");
  return (
    <div className="grid gap-2 rounded-lg border border-flare/50 bg-flare/5 p-4" role="status">
      <label htmlFor={id} className="text-sm font-medium text-frost">
        Signing secret
      </label>
      <p className="text-sm text-mist">
        Copy it now and store it with your receiver. It isn&rsquo;t shown again; if you lose it, make a new one.
      </p>
      <div className="flex gap-2">
        <input
          id={id}
          readOnly
          value={secret}
          onFocus={(e) => e.currentTarget.select()}
          className="h-9 min-w-0 flex-1 rounded-md border border-line-strong bg-deep px-3 font-mono text-xs text-frost"
        />
        <Button
          type="button"
          tone="quiet"
          className="h-9 px-3"
          onClick={async () => {
            await navigator.clipboard.writeText(secret);
            setCopied(true);
          }}
        >
          {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
    </div>
  );
}

function ChannelForm({
  workspaceId,
  channel,
  onDone,
  cancellable = true,
}: {
  workspaceId: string;
  channel?: Channel;
  onDone: Done;
  cancellable?: boolean;
}) {
  const create = useCreateChannel(workspaceId);
  const update = useUpdateChannel(workspaceId);
  const test = useTestChannel(workspaceId);
  const { data: options } = useChannelOptions(workspaceId);
  const { data: me } = useMe();
  const [kind, setKind] = useState<Kind>(channel?.kind ?? "slack");
  const [name, setName] = useState(channel?.name ?? "");
  const [url, setUrl] = useState("");
  const [recipients, setRecipients] = useState<string[]>(
    channel?.recipients ?? (me ? [me.email.toLowerCase()] : []),
  );
  const [severity, setSeverity] = useState<Severity>(channel?.min_severity ?? "warning");
  const [mode, setMode] = useState<Mode>(channel?.mode ?? "instant");
  const pending = create.isPending || update.isPending || test.isPending;
  const error = create.error ?? update.error;
  const email = kind === "email";
  const emailOff = email && options?.email === false;
  const ready = name.trim() && (email ? recipients.length > 0 && !emailOff : channel || url.trim());

  async function submit(event: FormEvent) {
    event.preventDefault();
    const address = !email && url.trim() ? { webhook_url: url.trim() } : {};
    if (channel) {
      await update.mutateAsync({
        id: channel.id,
        name: name.trim(),
        min_severity: severity,
        mode,
        ...address,
        ...(email ? { recipients } : {}),
      });
      onDone("Saved.");
      return;
    }
    const created = await create.mutateAsync({
      kind,
      name: name.trim(),
      min_severity: severity,
      mode,
      ...address,
      ...(email ? { recipients } : {}),
    });
    // Prove it works straight away: a test should arrive now.
    const result = await test.mutateAsync(created.id);
    onDone(
      result.ok ? `Connected. ${sentTo(created)}` : `Saved, but the test failed: ${result.error ?? "unknown error"}`,
      created.signing_secret ?? undefined,
    );
  }

  return (
    <form onSubmit={submit} className="grid gap-5 rounded-xl border border-line bg-deep/50 p-5">
      <h2 className="font-semibold">{channel ? `Edit ${channel.name}` : "Add a channel"}</h2>
      {!channel && <Choice legend="Send alerts by" name="kind" options={KINDS} value={kind} onChange={setKind} />}
      {emailOff && (
        <Notice tone="warning">
          Email isn&rsquo;t set up on this server, so alert emails can&rsquo;t be sent. Whoever runs CortexBI can add the
          SMTP settings.
        </Notice>
      )}
      <div className="grid items-start gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <Field
          id="channel-name"
          label="Name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={KIND[kind].placeholder}
          maxLength={80}
          required
        />
        {!email && (
          <Field
            id="channel-url"
            label={kind === "slack" ? "Webhook URL" : "Endpoint URL"}
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder={
              channel
                ? `Leave blank to keep the current one (${channel.secret_hint})`
                : kind === "slack"
                  ? "https://hooks.slack.com/services/…"
                  : "https://example.com/hooks/cortexbi"
            }
            required={!channel}
            hint={
              kind === "slack"
                ? "Stored encrypted. It is never shown again, only its last 4 characters."
                : "Must be a public https:// address. Stored encrypted, since it may contain a token."
            }
          />
        )}
      </div>
      {email && <Recipients workspaceId={workspaceId} value={recipients} onChange={setRecipients} />}
      <Choice legend="Which alerts" name="severity" options={SEVERITIES} value={severity} onChange={setSeverity} />
      <Choice legend="When" name="mode" options={MODES} value={mode} onChange={setMode} />
      {error && <Notice>{error.message}</Notice>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={pending || !ready}>
          {test.isPending ? "Sending a test" : pending ? "Saving" : channel ? "Save changes" : "Add and send a test"}
        </Button>
        {cancellable && (
          <Button type="button" tone="quiet" onClick={() => onDone()} disabled={pending}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

function ChannelRow({ channel, workspaceId, admin }: { channel: Channel; workspaceId: string; admin: boolean }) {
  const update = useUpdateChannel(workspaceId);
  const remove = useDeleteChannel(workspaceId);
  const test = useTestChannel(workspaceId);
  const rotate = useRotateSigningSecret(workspaceId);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<string>();
  const [secret, setSecret] = useState<string>();
  const Icon = KIND[channel.kind].icon;

  if (editing) {
    return (
      <li>
        <ChannelForm
          workspaceId={workspaceId}
          channel={channel}
          onDone={(message) => {
            setEditing(false);
            setNotice(message);
          }}
        />
      </li>
    );
  }

  async function sendTest() {
    const result = await test.mutateAsync(channel.id);
    setNotice(result.ok ? sentTo(channel) : undefined);
  }

  async function newSecret() {
    if (!window.confirm(`Make a new signing secret for ${channel.name}? The current one stops working right away.`)) return;
    const result = await rotate.mutateAsync(channel.id);
    setSecret(result.signing_secret ?? undefined);
    setNotice(undefined);
  }

  const problem = update.error ?? remove.error ?? test.error ?? rotate.error;

  return (
    <li className="grid gap-3 rounded-xl border border-line px-5 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <Icon aria-hidden className={`mt-0.5 size-5 shrink-0 ${channel.enabled ? "text-signal" : "text-dim"}`} />
          <div className="min-w-0">
            <h3 className={`font-medium ${channel.enabled ? "text-frost" : "text-mist"}`}>
              {channel.name}
              {!channel.enabled && <span className="ml-2 text-xs font-normal text-dim">Paused</span>}
            </h3>
            <p className="text-sm text-mist">{describe(channel)}</p>
            <p className="text-xs text-dim">
              {destination(channel)}
              {channel.last_delivered_at ? `, last sent ${ago(channel.last_delivered_at)}` : ", nothing sent yet"}
            </p>
          </div>
        </div>
        {admin && (
          <div className="flex flex-wrap gap-2">
            <Button tone="quiet" className="h-8 px-3" onClick={sendTest} disabled={test.isPending}>
              <Send aria-hidden className="size-3.5" />
              {test.isPending ? "Sending" : "Send test"}
            </Button>
            <Button
              tone="quiet"
              className="h-8 px-3"
              onClick={() => update.mutate({ id: channel.id, enabled: !channel.enabled })}
              disabled={update.isPending}
            >
              {channel.enabled ? "Pause" : "Resume"}
            </Button>
            <Button tone="quiet" className="h-8 px-3" onClick={() => setEditing(true)}>
              Edit
            </Button>
            {channel.kind === "webhook" && (
              <Button tone="quiet" className="h-8 px-3" onClick={newSecret} disabled={rotate.isPending}>
                New signing secret
              </Button>
            )}
            <Button
              tone="danger"
              className="h-8 px-3"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`Stop sending alerts to ${channel.name}?`)) remove.mutate(channel.id);
              }}
            >
              Remove
            </Button>
          </div>
        )}
      </div>
      {secret && <SigningSecret secret={secret} />}
      {channel.last_error ? (
        <p className="flex items-start gap-2 text-sm text-danger" role="status">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            Last delivery failed{channel.last_error_at ? ` ${ago(channel.last_error_at)}` : ""}: {channel.last_error}.{" "}
            {fixHint(channel)}
          </span>
        </p>
      ) : (
        notice && (
          <p className="flex items-center gap-2 text-sm text-ok" role="status">
            <CircleCheck aria-hidden className="size-4" />
            {notice}
          </p>
        )
      )}
      {problem && <Notice>{problem.message}</Notice>}
    </li>
  );
}

function SlackHelp() {
  return (
    <details className="max-w-2xl rounded-lg border border-line px-4 py-3 text-sm text-mist">
      <summary className="cursor-pointer text-frost">Where do I get a Slack webhook URL?</summary>
      <ol className="mt-3 grid list-decimal gap-1.5 pl-5">
        <li>
          Go to{" "}
          <a href="https://api.slack.com/apps" target="_blank" rel="noreferrer" className="text-signal underline">
            api.slack.com/apps
          </a>{" "}
          and choose Create New App, then From scratch.
        </li>
        <li>Open Incoming Webhooks and switch it on.</li>
        <li>Choose Add New Webhook, pick the channel, and allow it.</li>
        <li>Copy the URL that starts with https://hooks.slack.com/services/ and paste it here.</li>
      </ol>
    </details>
  );
}

function WebhookHelp() {
  return (
    <details className="max-w-2xl rounded-lg border border-line px-4 py-3 text-sm text-mist">
      <summary className="cursor-pointer text-frost">How do I check that a webhook came from CortexBI?</summary>
      <div className="mt-3 grid gap-3">
        <p>
          Each request is a JSON POST signed in the{" "}
          <a href="https://www.standardwebhooks.com/" target="_blank" rel="noreferrer" className="text-signal underline">
            Standard Webhooks
          </a>{" "}
          format, so its libraries can verify it. To check one yourself:
        </p>
        <ol className="grid list-decimal gap-1.5 pl-5">
          <li>
            Join the <code className="text-frost">webhook-id</code> header, the{" "}
            <code className="text-frost">webhook-timestamp</code> header and the raw body with full stops.
          </li>
          <li>
            Compute an HMAC-SHA256 of that, keyed with your signing secret (the part after{" "}
            <code className="text-frost">whsec_</code>, base64-decoded).
          </li>
          <li>
            It should equal the base64 value after <code className="text-frost">v1,</code> in the{" "}
            <code className="text-frost">webhook-signature</code> header. Reject timestamps older than five minutes.
          </li>
        </ol>
        <p>
          The body has a <code className="text-frost">type</code> (<code className="text-frost">alerts.created</code>,{" "}
          <code className="text-frost">alerts.digest</code> or <code className="text-frost">test</code>), the workspace,
          and the alerts with their severity, text, dataset and a link. A failed delivery is retried with the same{" "}
          <code className="text-frost">webhook-id</code>, so you can ignore repeats.
        </p>
      </div>
    </details>
  );
}

export default function NotificationsPage() {
  const { ws } = useParams<{ ws: string }>();
  const { data: workspace } = useWorkspace(ws);
  const { data: channels, isPending, error } = useChannels(ws);
  const admin = canAdmin(workspace?.role);
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState<string>();
  const [secret, setSecret] = useState<string>();

  return (
    <div className="grid grid-cols-1 gap-6">
      <div className="grid gap-1">
        <Link href={`/w/${ws}/alerts`} className="w-fit text-sm text-dim hover:text-mist">
          Alerts
        </Link>
        <PageHeader title="Notifications">
          {admin && !adding && channels && channels.length > 0 && channels.length < 5 && (
            <Button
              onClick={() => {
                setAdding(true);
                setSecret(undefined);
              }}
            >
              Add a channel
            </Button>
          )}
        </PageHeader>
      </div>
      <p className="max-w-2xl text-mist">
        Send alerts to Slack, to teammates by email, or to your own systems, so the team hears about a sharp drop or an
        unusual month without opening CortexBI. Each alert links back to the analysis behind it.
      </p>

      {!admin && workspace && <Notice tone="info">Only owners and admins can change where alerts are sent.</Notice>}
      {notice && (
        <p className="flex items-center gap-2 text-sm text-ok" role="status">
          <CircleCheck aria-hidden className="size-4" />
          {notice}
        </p>
      )}
      {secret && <SigningSecret secret={secret} />}

      {isPending ? (
        <Spinner label="Loading notification channels" />
      ) : error ? (
        <Notice>{error.message}</Notice>
      ) : (
        <>
          {channels.length > 0 && (
            <ul className="grid gap-3">
              {channels.map((c) => (
                <ChannelRow key={c.id} channel={c} workspaceId={ws} admin={admin} />
              ))}
            </ul>
          )}
          {admin && (adding || channels.length === 0) && (
            <ChannelForm
              workspaceId={ws}
              cancellable={channels.length > 0}
              onDone={(message, signingSecret) => {
                setAdding(false);
                setNotice(message);
                setSecret(signingSecret);
              }}
            />
          )}
          {!admin && channels.length === 0 && <p className="text-mist">Alerts aren&apos;t sent anywhere yet.</p>}
          {admin && (
            <div className="grid gap-3">
              <SlackHelp />
              <WebhookHelp />
            </div>
          )}
        </>
      )}
    </div>
  );
}
