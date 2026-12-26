"use client";

import { Button } from "@/components/ui";
import { api, problemMessage } from "@/lib/api/client";
import { useRouter } from "next/navigation";
import { useState } from "react";

/** Starts a demo: a temporary workspace with sample data, signed in, no account needed. */
export function TryDemo({ className = "", label = "Try the demo" }: { className?: string; label?: string }) {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setPending(true);
    setError(null);
    const { data, error: problem } = await api.POST("/api/v1/demo");
    if (!data) {
      setPending(false);
      setError(problemMessage(problem, "The demo couldn't start. Try again in a moment."));
      return;
    }
    router.push(`/w/${data.workspace_id}`);
  }

  return (
    <div className="grid gap-2">
      <Button onClick={start} disabled={pending} className={className}>
        {pending ? "Setting up your demo…" : label}
      </Button>
      {error && (
        <p role="alert" className="max-w-xs text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
