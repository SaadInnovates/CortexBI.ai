"use client";

import { api, problemMessage, refreshSession } from "@/lib/api/client";
import { Button, Field, Notice } from "@/components/ui";
import { useAuthProviders } from "@/lib/queries";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

/** Only same-site paths, so a crafted ?next= can't send people to another site. */
function safeNext(value: string | null): string {
  return value && value.startsWith("/") && !value.startsWith("//") ? value : "/w";
}

/** What went wrong with Google sign-in, from the ?error= code the API sends back. */
const GOOGLE_ERRORS: Record<string, string> = {
  google_cancelled: "Google sign-in was cancelled. Try again, or use your email and password.",
  google_expired: "The Google sign-in took too long or was started in another tab. Try again.",
  google_failed: "Google sign-in didn't work this time. Try again in a moment.",
  google_unverified: "Your Google account's email address isn't verified, so it can't be used to sign in.",
  google_disabled: "This account has been disabled.",
  google_conflict:
    "This email belongs to an account that's linked to a different Google account. Sign in with your password instead.",
  google_invite:
    "Your invitation couldn't be used. It may have been withdrawn, expired, or sent to another address. Ask for a new one.",
  google_off: "Google sign-in isn't available on this server.",
};

function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden className="size-5">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  // From an invitation link: the invited address, and (signup) the token that joins its workspace.
  const invite = params.get("invite");
  const invitedEmail = params.get("email") ?? undefined;
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const { data: providers } = useAuthProviders();
  const googleError = GOOGLE_ERRORS[params.get("error") ?? ""];
  const googleQuery = new URLSearchParams({ next });
  if (invite) googleQuery.set("invite", invite);

  // Sent here because the short-lived access cookie expired? A valid refresh cookie gets you straight back.
  useEffect(() => {
    if (mode !== "login" || !params.has("next")) return;
    let cancelled = false;
    void refreshSession().then((ok) => {
      if (ok && !cancelled) router.replace(next);
    });
    return () => {
      cancelled = true;
    };
  }, [mode, next, params, router]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email") ?? "");
    const password = String(form.get("password") ?? "");
    setPending(true);
    setError(null);
    const result =
      mode === "login"
        ? await api.POST("/api/v1/auth/login", { body: { email, password } })
        : await api.POST("/api/v1/auth/register", {
            body: { email, password, name: String(form.get("name") ?? "").trim(), invitation_token: invite },
          });
    if (result.error !== undefined) {
      setPending(false);
      setError(
        problemMessage(
          result.error,
          mode === "login" ? "Sign-in failed. Try again." : "We couldn't create your account. Try again.",
        ),
      );
      return;
    }
    // Signing up with an invitation already joined its workspace (and used the link): go straight in.
    router.replace(mode === "signup" && invite ? "/w" : next);
  }

  const login = mode === "login";
  return (
    <>
      <h1 className="display text-[2.75rem]">{login ? "Sign in" : "Create your account"}</h1>
      <p className="mt-2 text-mist">
        {login
          ? invite || invitedEmail
            ? "Sign in to accept your invitation."
            : "Welcome back. Your workspaces are where you left them."
          : invite
            ? "You'll join the workspace you were invited to."
            : "Free to try. You'll get a workspace of your own."}
      </p>
      {googleError && !error && (
        <div className="mt-6">
          <Notice>{googleError}</Notice>
        </div>
      )}
      {providers?.google && (
        <>
          {/* A full page load: the API sends the browser on to Google and back. */}
          <a
            href={`/api/v1/auth/google/start?${googleQuery.toString()}`}
            className="mt-8 flex h-11 items-center justify-center gap-3 rounded-full border border-line-strong bg-deep text-sm font-medium text-frost transition-colors hover:border-mist hover:bg-raised focus-visible:outline-2 focus-visible:outline-signal"
          >
            <GoogleMark />
            Continue with Google
          </a>
          <div className="mt-6 flex items-center gap-3 text-xs text-dim" aria-hidden>
            <span className="h-px flex-1 bg-line" />
            or with email
            <span className="h-px flex-1 bg-line" />
          </div>
        </>
      )}
      <form onSubmit={submit} className={`${providers?.google ? "mt-6" : "mt-8"} grid gap-5`}>
        {!login && <Field id="name" name="name" label="Name" autoComplete="name" required maxLength={200} />}
        <Field
          id="email"
          name="email"
          type="email"
          label="Email"
          autoComplete="email"
          required
          defaultValue={invitedEmail}
          readOnly={!login && Boolean(invite && invitedEmail)}
          hint={!login && invite && invitedEmail ? "The address your invitation was sent to." : undefined}
        />
        <Field
          id="password"
          name="password"
          type="password"
          label="Password"
          autoComplete={login ? "current-password" : "new-password"}
          required
          minLength={login ? 1 : 10}
          hint={login ? undefined : "At least 10 characters."}
        />
        {error && <Notice>{error}</Notice>}
        <Button type="submit" disabled={pending} className="h-11">
          {pending ? (login ? "Signing in" : "Creating account") : login ? "Sign in" : "Create account"}
        </Button>
      </form>
      <p className="mt-8 text-sm text-mist">
        {login ? "New to CortexBI? " : "Already have an account? "}
        <Link
          href={`${login ? "/signup" : "/login"}${params.size > 0 ? `?${params.toString()}` : ""}`}
          className="font-medium text-frost underline underline-offset-4 hover:text-ember-ink"
        >
          {login ? "Create an account" : "Sign in"}
        </Link>
      </p>
    </>
  );
}
