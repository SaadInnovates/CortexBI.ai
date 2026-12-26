"use client";

import { Button, Field, Notice, PageHeader, Spinner, useFieldId } from "@/components/ui";
import type { Invitation, Member, Role } from "@/lib/api/client";
import { ago, initials } from "@/lib/format";
import {
  useChangeRole,
  useInvitations,
  useInvite,
  useMe,
  useMembers,
  useRemoveMember,
  useResendInvitation,
  useWithdrawInvitation,
  useWorkspace,
} from "@/lib/queries";
import { canAdmin } from "@/lib/roles";
import { Check, Copy, MailCheck } from "lucide-react";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";

const ROLES: { value: Role; label: string; can: string }[] = [
  { value: "viewer", label: "Viewer", can: "Can read analyses, dashboards and conversations." },
  { value: "editor", label: "Editor", can: "Everything a viewer can do, plus adding data, running analyses and asking questions." },
  { value: "admin", label: "Admin", can: "Everything an editor can do, plus managing members, data sources, alerts and the AI budget." },
  { value: "owner", label: "Owner", can: "Everything an admin can do, plus managing other owners." },
];
const LABEL = Object.fromEntries(ROLES.map((r) => [r.value, r.label])) as Record<Role, string>;
const SELECT =
  "h-9 rounded-md border border-line-strong bg-deep px-2 text-sm text-frost focus:border-signal disabled:opacity-60";

function Avatar({ name }: { name: string }) {
  return (
    <span
      aria-hidden
      className="grid size-9 shrink-0 place-items-center rounded-full bg-raised text-xs font-semibold text-frost"
    >
      {initials(name) || "?"}
    </span>
  );
}

function CopyLink({ link, expiresAt }: { link: string; expiresAt: string }) {
  const [copied, setCopied] = useState(false);
  const id = useFieldId("invite-link");
  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="text-sm text-mist">
        Invitation link
      </label>
      <div className="flex gap-2">
        <input
          id={id}
          readOnly
          value={link}
          onFocus={(e) => e.currentTarget.select()}
          className="h-9 min-w-0 flex-1 rounded-md border border-line-strong bg-deep px-3 font-mono text-xs text-frost"
        />
        <Button
          type="button"
          tone="quiet"
          className="h-9 px-3"
          onClick={async () => {
            await navigator.clipboard.writeText(link);
            setCopied(true);
          }}
        >
          {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <p className="text-xs text-dim">It only works for the invited address, and stops working {ago(expiresAt)}.</p>
    </div>
  );
}

function InviteForm({
  workspaceId,
  owner,
  pending,
}: {
  workspaceId: string;
  owner: boolean;
  pending: Invitation[] | undefined;
}) {
  const invite = useInvite(workspaceId);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("editor");
  const [sent, setSent] = useState<Invitation>();
  const roleId = useFieldId("invite-role");
  const choices = ROLES.filter((r) => owner || r.value !== "owner");
  // Resent or withdrawn since: this link no longer works, so stop offering it.
  const current = sent && pending?.some((i) => i.id === sent.id && i.sent_at === sent.sent_at);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSent(undefined);
    const result = await invite.mutateAsync({ email: email.trim(), role });
    setSent(result);
    setEmail("");
  }

  return (
    <section aria-labelledby="invite-heading" className="grid gap-4 rounded-2xl border border-line bg-deep shadow-card p-5">
      <h2 id="invite-heading" className="font-semibold">
        Invite someone
      </h2>
      <form onSubmit={submit} className="grid gap-4 md:grid-cols-[minmax(0,1fr)_12rem_auto] md:items-end">
        <Field
          id="invite-email"
          label="Email"
          type="email"
          required
          autoComplete="off"
          placeholder="colleague@company.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <div className="grid content-start gap-1.5">
          <label htmlFor={roleId} className="text-sm text-mist">
            Role
          </label>
          <select id={roleId} value={role} onChange={(e) => setRole(e.target.value as Role)} className={`${SELECT} h-11`}>
            {choices.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </div>
        <Button type="submit" disabled={invite.isPending} className="h-11">
          {invite.isPending ? "Sending" : "Send invitation"}
        </Button>
      </form>
      <p className="text-sm text-dim">{ROLES.find((r) => r.value === role)?.can} They don&rsquo;t need an account yet.</p>
      {invite.error && <Notice>{invite.error.message}</Notice>}
      {sent && current && (
        <div className="grid gap-3 rounded-lg border border-line-strong p-4" role="status">
          <p className="flex items-start gap-2 text-sm text-frost">
            <MailCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-ok" />
            {sent.emailed
              ? `Invitation emailed to ${sent.email}. You can also share the link yourself.`
              : `Email isn't set up on this server, so nothing was sent. Send ${sent.email} this link yourself.`}
          </p>
          {sent.link && <CopyLink link={sent.link} expiresAt={sent.expires_at} />}
        </div>
      )}
    </section>
  );
}

function MemberRow({
  member,
  workspaceId,
  you,
  viewerRole,
}: {
  member: Member;
  workspaceId: string;
  you: boolean;
  viewerRole: Role | undefined;
}) {
  const change = useChangeRole(workspaceId);
  const remove = useRemoveMember(workspaceId);
  const roleId = useFieldId("member-role");
  const admin = canAdmin(viewerRole);
  const owner = viewerRole === "owner";
  // Admins manage everyone but owners; only owners manage owners. Nobody edits their own access here.
  const manageable = admin && !you && (owner || member.role !== "owner");
  const choices = ROLES.filter((r) => owner || r.value !== "owner");
  const error = change.error ?? remove.error;

  return (
    <li className="grid gap-2 px-5 py-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <Avatar name={member.name} />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium text-frost">
            {member.name}
            {you && <span className="ml-2 text-sm font-normal text-dim">(you)</span>}
          </p>
          <p className="truncate text-sm text-mist">{member.email}</p>
        </div>
        <p className="hidden text-sm text-dim sm:block">Joined {ago(member.joined_at)}</p>
        {manageable ? (
          <>
            <label htmlFor={roleId} className="sr-only">
              Role for {member.name}
            </label>
            <select
              id={roleId}
              value={member.role}
              disabled={change.isPending}
              onChange={(e) => change.mutate({ userId: member.user_id, role: e.target.value as Role })}
              className={SELECT}
            >
              {choices.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
            <Button
              tone="danger"
              className="h-9 px-3"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`Remove ${member.name} from this workspace? They lose access right away.`)) {
                  remove.mutate(member.user_id);
                }
              }}
            >
              Remove
            </Button>
          </>
        ) : (
          <span className="rounded-full border border-line-strong px-2.5 py-0.5 text-sm text-mist">{LABEL[member.role]}</span>
        )}
      </div>
      {error && <Notice>{error.message}</Notice>}
    </li>
  );
}

function InvitationRow({ invitation, workspaceId, owner }: { invitation: Invitation; workspaceId: string; owner: boolean }) {
  const resend = useResendInvitation(workspaceId);
  const withdraw = useWithdrawInvitation(workspaceId);
  const fresh = resend.data;
  const by = invitation.invited_by_name ? ` by ${invitation.invited_by_name}` : "";
  const canResend = owner || invitation.role !== "owner";
  const error = resend.error ?? withdraw.error;

  return (
    <li className="grid gap-3 px-5 py-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium text-frost">{invitation.email}</p>
          <p className={`text-sm ${invitation.expired && !fresh ? "text-flare" : "text-dim"}`}>
            {LABEL[invitation.role]}, invited{by} {ago(fresh?.sent_at ?? invitation.sent_at)}.{" "}
            {invitation.expired && !fresh
              ? "The link has expired."
              : `The link expires ${ago(fresh?.expires_at ?? invitation.expires_at)}.`}
          </p>
        </div>
        {canResend && (
          <Button tone="quiet" className="h-9 px-3" disabled={resend.isPending} onClick={() => resend.mutate(invitation.id)}>
            {resend.isPending ? "Sending" : invitation.expired ? "Send a new link" : "Resend"}
          </Button>
        )}
        <Button
          tone="danger"
          className="h-9 px-3"
          disabled={withdraw.isPending}
          onClick={() => {
            if (window.confirm(`Withdraw the invitation to ${invitation.email}? The link stops working.`)) {
              withdraw.mutate(invitation.id);
            }
          }}
        >
          Withdraw
        </Button>
      </div>
      {fresh && (
        <div role="status" className="grid gap-3">
          <p className="text-sm text-mist">
            {fresh.emailed ? `A new link was emailed to ${fresh.email}. The old one no longer works.` : "Here is a new link. The old one no longer works."}
          </p>
          {fresh.link && <CopyLink link={fresh.link} expiresAt={fresh.expires_at} />}
        </div>
      )}
      {error && <Notice>{error.message}</Notice>}
    </li>
  );
}

export default function TeamPage() {
  const { ws } = useParams<{ ws: string }>();
  const { data: workspace } = useWorkspace(ws);
  const { data: me } = useMe();
  const { data: members, isPending, error } = useMembers(ws);
  const admin = canAdmin(workspace?.role);
  const owner = workspace?.role === "owner";
  const { data: invitations } = useInvitations(ws, admin);

  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="Team"
        description={
          <>
            Everyone who can open {workspace?.name ?? "this workspace"}.{" "}
            {admin
            ? "Invite people by email, including people who don't have a CortexBI account yet."
            : "An admin can invite people and change roles."}
          </>
        }
      />

      {admin && <InviteForm workspaceId={ws} owner={owner} pending={invitations} />}

      {isPending || !workspace ? (
        <Spinner label="Loading members" />
      ) : error ? (
        <Notice>We couldn&rsquo;t load the members. Refresh to try again.</Notice>
      ) : (
        <section aria-labelledby="members-heading" className="grid gap-3">
          <h2 id="members-heading" className="font-semibold">
            Members <span className="font-normal text-dim">({members.length})</span>
          </h2>
          <ul className="divide-y divide-line rounded-2xl border border-line bg-deep shadow-card">
            {members.map((m) => (
              <MemberRow key={m.user_id} member={m} workspaceId={ws} you={m.user_id === me?.id} viewerRole={workspace.role} />
            ))}
          </ul>
        </section>
      )}

      {admin && invitations && invitations.length > 0 && (
        <section aria-labelledby="invitations-heading" className="grid gap-3">
          <h2 id="invitations-heading" className="font-semibold">
            Waiting to join <span className="font-normal text-dim">({invitations.length})</span>
          </h2>
          <ul className="divide-y divide-line rounded-2xl border border-line bg-deep shadow-card">
            {invitations.map((i) => (
              <InvitationRow key={i.id} invitation={i} workspaceId={ws} owner={owner} />
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="roles-heading" className="grid gap-3">
        <h2 id="roles-heading" className="font-semibold">
          What each role can do
        </h2>
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[8rem_minmax(0,1fr)]">
          {ROLES.map((r) => (
            <div key={r.value} className="contents">
              <dt className="text-frost">{r.label}</dt>
              <dd className="text-mist">{r.can}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}
