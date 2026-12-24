"use client";

import { Button, Field, Notice, PageHeader, Spinner } from "@/components/ui";
import type { Channel } from "@/lib/api/client";
import { ago } from "@/lib/format";
import {
  useChannels,
  useCreateChannel,
  useDeleteChannel,
  useTestChannel,
  useUpdateChannel,
  useWorkspace,
} from "@/lib/queries";
import { canAdmin } from "@/lib/roles";
import { CircleAlert, CircleCheck, Hash, Send } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

type Severity = Channel["min_severity"];
type Mode = Channel["mode"];

const SEVERITIES: { value: Severity; label: string; hint: string }[] = [
  {
    value: "critical",
    label: "Critical only",
    hint: "Large drops, extreme outliers",
  },
  {
    value: "warning",
    label: "Warnings and critical",
    hint: "Anything that may need action",
  },
  { value: "info", label: "Everything", hint: "Including good news" },
];

const MODES: { value: Mode; label: string; hint: string }[] = [
  {
    value: "instant",
    label: "As they happen",
    hint: "One message after each analysis",
  },
  {
    value: "digest",
    label: "Daily digest",
    hint: "One message a day at 08:00 UTC",
  },
];

function describe(channel: Channel): string {
  const which =
    SEVERITIES.find((s) => s.value === channel.min_severity)?.label ??
    channel.min_severity;
  const when = channel.mode === "digest" ? "once a day" : "as they happen";
  return `${which}, ${when}`;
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
              value === o.value
                ? "border-signal bg-signal/5"
                : "border-line-strong hover:border-mist"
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

function ChannelForm({
  workspaceId,
  channel,
  onDone,
  cancellable = true,
}: {
  workspaceId: string;
  channel?: Channel;
  onDone: (message?: string) => void;
  cancellable?: boolean;
}) {
  const create = useCreateChannel(workspaceId);
  const update = useUpdateChannel(workspaceId);
  const test = useTestChannel(workspaceId);
  const [name, setName] = useState(channel?.name ?? "");
  const [url, setUrl] = useState("");
  const [severity, setSeverity] = useState<Severity>(
    channel?.min_severity ?? "warning",
  );
  const [mode, setMode] = useState<Mode>(channel?.mode ?? "instant");
  const pending = create.isPending || update.isPending || test.isPending;
  const error = create.error ?? update.error;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (channel) {
      await update.mutateAsync({
        id: channel.id,
        name: name.trim(),
        min_severity: severity,
        mode,
        ...(url.trim() ? { webhook_url: url.trim() } : {}),
      });
      onDone("Saved.");
      return;
    }
    const created = await create.mutateAsync({
      kind: "slack",
      name: name.trim(),
      webhook_url: url.trim(),
      min_severity: severity,
      mode,
    });
    // Prove it works straight away: a message should arrive in the channel now.
    const result = await test.mutateAsync(created.id);
    onDone(
      result.ok
        ? `Connected. A test message was posted to Slack.`
        : `Saved, but the test message failed: ${result.error ?? "unknown error"}`,
    );
  }

  return (
    <form
      onSubmit={submit}
      className="grid gap-5 rounded-xl border border-line bg-deep/50 p-5"
    >
      <h2 className="font-semibold">
        {channel ? `Edit ${channel.name}` : "Connect a Slack channel"}
      </h2>
      <div className="grid items-start gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <Field
          id="channel-name"
          label="Name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="#cortexbi-alerts"
          maxLength={80}
          required
        />
        <Field
          id="channel-url"
          label="Webhook URL"
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder={
            channel
              ? `Leave blank to keep the current one (${channel.secret_hint})`
              : "https://hooks.slack.com/services/…"
          }
          required={!channel}
          hint="Stored encrypted. It is never shown again, only its last 4 characters."
        />
      </div>
      <Choice
        legend="Which alerts"
        name="severity"
        options={SEVERITIES}
        value={severity}
        onChange={setSeverity}
      />
      <Choice
        legend="When"
        name="mode"
        options={MODES}
        value={mode}
        onChange={setMode}
      />
      {error && <Notice>{error.message}</Notice>}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          disabled={pending || !name.trim() || (!channel && !url.trim())}
        >
          {test.isPending
            ? "Sending a test message"
            : pending
              ? "Saving"
              : channel
                ? "Save changes"
                : "Connect and send a test"}
        </Button>
        {cancellable && (
          <Button
            type="button"
            tone="quiet"
            onClick={() => onDone()}
            disabled={pending}
          >
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

function ChannelRow({
  channel,
  workspaceId,
  admin,
}: {
  channel: Channel;
  workspaceId: string;
  admin: boolean;
}) {
  const update = useUpdateChannel(workspaceId);
  const remove = useDeleteChannel(workspaceId);
  const test = useTestChannel(workspaceId);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<string>();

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
    setNotice(result.ok ? "Test message posted to Slack." : undefined);
  }

  return (
    <li className="grid gap-3 rounded-xl border border-line px-5 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <Hash
            aria-hidden
            className={`mt-0.5 size-5 shrink-0 ${channel.enabled ? "text-signal" : "text-dim"}`}
          />
          <div className="min-w-0">
            <h3
              className={`font-medium ${channel.enabled ? "text-frost" : "text-mist"}`}
            >
              {channel.name}
              {!channel.enabled && (
                <span className="ml-2 text-xs font-normal text-dim">
                  Paused
                </span>
              )}
            </h3>
            <p className="text-sm text-mist">{describe(channel)}</p>
            <p className="text-xs text-dim">
              Slack webhook {channel.secret_hint}
              {channel.last_delivered_at
                ? `, last message ${ago(channel.last_delivered_at)}`
                : ", nothing sent yet"}
            </p>
          </div>
        </div>
        {admin && (
          <div className="flex flex-wrap gap-2">
            <Button
              tone="quiet"
              className="h-8 px-3"
              onClick={sendTest}
              disabled={test.isPending}
            >
              <Send aria-hidden className="size-3.5" />
              {test.isPending ? "Sending" : "Send test"}
            </Button>
            <Button
              tone="quiet"
              className="h-8 px-3"
              onClick={() =>
                update.mutate({ id: channel.id, enabled: !channel.enabled })
              }
              disabled={update.isPending}
            >
              {channel.enabled ? "Pause" : "Resume"}
            </Button>
            <Button
              tone="quiet"
              className="h-8 px-3"
              onClick={() => setEditing(true)}
            >
              Edit
            </Button>
            <Button
              tone="danger"
              className="h-8 px-3"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`Stop sending alerts to ${channel.name}?`))
                  remove.mutate(channel.id);
              }}
            >
              Remove
            </Button>
          </div>
        )}
      </div>
      {channel.last_error ? (
        <p className="flex items-start gap-2 text-sm text-danger" role="status">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            Last delivery failed
            {channel.last_error_at
              ? ` ${ago(channel.last_error_at)}`
              : ""}: {channel.last_error}. If the webhook was removed in Slack,
            create a new one and paste it in with Edit.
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
      {(update.error ?? remove.error ?? test.error) && (
        <Notice>{(update.error ?? remove.error ?? test.error)?.message}</Notice>
      )}
    </li>
  );
}

function SlackHelp() {
  return (
    <details className="max-w-2xl rounded-lg border border-line px-4 py-3 text-sm text-mist">
      <summary className="cursor-pointer text-frost">
        Where do I get a webhook URL?
      </summary>
      <ol className="mt-3 grid list-decimal gap-1.5 pl-5">
        <li>
          Go to{" "}
          <a
            href="https://api.slack.com/apps"
            target="_blank"
            rel="noreferrer"
            className="text-signal underline"
          >
            api.slack.com/apps
          </a>{" "}
          and choose Create New App, then From scratch.
        </li>
        <li>Open Incoming Webhooks and switch it on.</li>
        <li>Choose Add New Webhook, pick the channel, and allow it.</li>
        <li>
          Copy the URL that starts with https://hooks.slack.com/services/ and
          paste it here.
        </li>
      </ol>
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

  return (
    <div className="grid grid-cols-1 gap-6">
      <div className="grid gap-1">
        <Link
          href={`/w/${ws}/alerts`}
          className="w-fit text-sm text-dim hover:text-mist"
        >
          Alerts
        </Link>
        <PageHeader title="Notifications">
          {admin &&
            !adding &&
            channels &&
            channels.length > 0 &&
            channels.length < 5 && (
              <Button onClick={() => setAdding(true)}>Add a channel</Button>
            )}
        </PageHeader>
      </div>
      <p className="max-w-2xl text-mist">
        Send alerts to Slack, so the team hears about a sharp drop or an unusual
        month without opening CortexBI. Each message links back to the analysis
        behind it.
      </p>

      {!admin && workspace && (
        <Notice tone="info">
          Only owners and admins can change where alerts are sent.
        </Notice>
      )}
      {notice && (
        <p className="flex items-center gap-2 text-sm text-ok" role="status">
          <CircleCheck aria-hidden className="size-4" />
          {notice}
        </p>
      )}

      {isPending ? (
        <Spinner label="Loading notification channels" />
      ) : error ? (
        <Notice>{error.message}</Notice>
      ) : (
        <>
          {channels.length > 0 && (
            <ul className="grid gap-3">
              {channels.map((c) => (
                <ChannelRow
                  key={c.id}
                  channel={c}
                  workspaceId={ws}
                  admin={admin}
                />
              ))}
            </ul>
          )}
          {admin && (adding || channels.length === 0) && (
            <ChannelForm
              workspaceId={ws}
              cancellable={channels.length > 0}
              onDone={(message) => {
                setAdding(false);
                setNotice(message);
              }}
            />
          )}
          {!admin && channels.length === 0 && (
            <p className="text-mist">Alerts aren&apos;t sent anywhere yet.</p>
          )}
          {admin && <SlackHelp />}
        </>
      )}
    </div>
  );
}
