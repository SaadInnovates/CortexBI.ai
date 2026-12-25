"use client";

import { api, problemMessage, refreshSession } from "@/lib/api/client";
import { Button, Field, Notice } from "@/components/ui";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

/** Only same-site paths, so a crafted ?next= can't send people to another site. */
function safeNext(value: string | null): string {
  return value && value.startsWith("/") && !value.startsWith("//") ? value : "/w";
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
      <h1 className="text-2xl font-semibold tracking-tight">{login ? "Sign in" : "Create your account"}</h1>
      <p className="mt-2 text-mist">
        {login
          ? invite || invitedEmail
            ? "Sign in to accept your invitation."
            : "Welcome back. Your workspaces are where you left them."
          : invite
            ? "You'll join the workspace you were invited to."
            : "Free to try. You'll get a workspace of your own."}
      </p>
      <form onSubmit={submit} className="mt-8 grid gap-5">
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
          className="text-signal underline-offset-4 hover:underline"
        >
          {login ? "Create an account" : "Sign in"}
        </Link>
      </p>
    </>
  );
}
