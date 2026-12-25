"use client";

import { Button, LinkButton, Notice, Spinner } from "@/components/ui";
import { api, refreshSession, type InvitationPreview, type User } from "@/lib/api/client";
import { keys, useAcceptInvitation, useInvitationPreview } from "@/lib/queries";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";

const ROLE_WORDS: Record<InvitationPreview["role"], string> = {
  viewer: "a viewer: you can read its analyses, dashboards and conversations",
  editor: "an editor: you can add data, run analyses and ask questions",
  admin: "an admin: you can also manage members, data sources and alerts",
  owner: "an owner, with full control of the workspace",
};

/** Who is signed in, or null. Unlike the app's API calls, a signed-out visitor stays on this page. */
function useSession() {
  return useQuery({
    queryKey: [...keys.me, "optional"],
    queryFn: async (): Promise<User | null> => {
      const me = () => fetch("/api/v1/auth/me", { credentials: "same-origin" });
      let response = await me();
      if (response.status === 401 && (await refreshSession())) response = await me();
      return response.ok ? ((await response.json()) as User) : null;
    },
    retry: false,
  });
}

export function Invitation() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const client = useQueryClient();
  const preview = useInvitationPreview(token);
  const session = useSession();
  const accept = useAcceptInvitation(token);
  const here = `/invite/${token}`;

  if (preview.isPending || session.isPending) return <Spinner label="Opening your invitation" />;

  if (preview.error || !preview.data) {
    return (
      <div className="grid gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">This invitation link doesn&rsquo;t work</h1>
        <p className="text-mist">{preview.error?.message}</p>
        <p className="text-mist">Ask the person who invited you to send a new invitation.</p>
        <LinkButton href="/login" tone="quiet" className="h-11 w-fit">
          Go to sign in
        </LinkButton>
      </div>
    );
  }

  const invite = preview.data;
  const user = session.data;
  const matches = user?.email.toLowerCase() === invite.email;
  const by = invite.invited_by_name ?? "Someone";
  const query = new URLSearchParams({ next: here, email: invite.email });

  async function join() {
    const { workspace_id } = await accept.mutateAsync();
    router.replace(`/w/${workspace_id}`);
  }

  async function switchAccount() {
    await api.POST("/api/v1/auth/logout");
    client.clear();
    router.replace(`/login?${query.toString()}`);
  }

  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          {by} invited you to {invite.workspace_name}
        </h1>
        <p className="text-mist">
          You&rsquo;d join as {ROLE_WORDS[invite.role]}. The invitation is for{" "}
          <span className="text-frost">{invite.email}</span>.
        </p>
      </div>

      {invite.expired ? (
        <Notice tone="warning">
          This invitation has expired. Ask {invite.invited_by_name ?? "the person who invited you"} to send a new one.
        </Notice>
      ) : !user ? (
        <div className="grid gap-3">
          {invite.account_exists ? (
            <>
              <LinkButton href={`/login?${query.toString()}`} className="h-11">
                Sign in to accept
              </LinkButton>
              <p className="text-sm text-dim">You already have a CortexBI account with this address.</p>
            </>
          ) : (
            <>
              <LinkButton href={`/signup?${new URLSearchParams({ invite: token, email: invite.email, next: here }).toString()}`} className="h-11">
                Create your account
              </LinkButton>
              <LinkButton href={`/login?${query.toString()}`} tone="quiet" className="h-11">
                I already have an account
              </LinkButton>
            </>
          )}
        </div>
      ) : matches ? (
        <div className="grid gap-3">
          <Button onClick={join} disabled={accept.isPending || accept.isSuccess} className="h-11">
            {accept.isPending || accept.isSuccess ? "Joining" : `Join ${invite.workspace_name}`}
          </Button>
          <p className="text-sm text-dim">Signed in as {user.email}.</p>
          {accept.error && <Notice>{accept.error.message}</Notice>}
        </div>
      ) : (
        <div className="grid gap-3">
          <Notice tone="warning">
            You&rsquo;re signed in as {user.email}. Sign in with {invite.email} to accept this invitation.
          </Notice>
          <Button onClick={switchAccount} tone="quiet" className="h-11">
            Sign out and switch account
          </Button>
        </div>
      )}
    </div>
  );
}
