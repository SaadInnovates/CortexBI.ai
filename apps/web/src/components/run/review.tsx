"use client";

import { Button, Notice, useFieldId } from "@/components/ui";
import { useReview } from "@/lib/queries";
import { useState, type FormEvent } from "react";

export function ReviewPanel({
  workspaceId,
  runId,
  reason,
  canReview,
}: {
  workspaceId: string;
  runId: string;
  reason: string | null;
  canReview: boolean;
}) {
  const review = useReview(workspaceId, runId);
  const [changes, setChanges] = useState(false);
  const feedbackId = useFieldId("feedback");

  function requestChanges(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const feedback = String(new FormData(event.currentTarget).get("feedback") ?? "").trim();
    review.mutate({ decision: "request_changes", feedback });
  }

  return (
    <section aria-labelledby="review" className="grid grid-cols-1 gap-4 rounded-xl border border-agent/50 bg-agent/5 p-5">
      <div>
        <h2 id="review" className="font-semibold">
          This summary is waiting for review
        </h2>
        <p className="mt-1 text-mist">{reason ?? "Your workspace asks for a person to approve each summary."}</p>
      </div>
      {!canReview ? (
        <p className="text-sm text-dim">An editor, admin or owner of this workspace can approve it.</p>
      ) : changes ? (
        <form onSubmit={requestChanges} className="grid grid-cols-1 gap-3">
          <label htmlFor={feedbackId} className="text-sm text-mist">
            What should change? The summary will be rewritten with your notes, then come back for review.
          </label>
          <textarea
            id={feedbackId}
            name="feedback"
            required
            maxLength={4000}
            rows={3}
            className="rounded-md border border-line-strong bg-deep p-3 text-frost focus:border-signal focus:outline-none"
          />
          <div className="flex gap-3">
            <Button type="submit" disabled={review.isPending}>
              Send for rewrite
            </Button>
            <Button type="button" tone="quiet" onClick={() => setChanges(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap gap-3">
          <Button disabled={review.isPending} onClick={() => review.mutate({ decision: "approve" })}>
            Approve summary
          </Button>
          <Button tone="quiet" onClick={() => setChanges(true)}>
            Request changes
          </Button>
        </div>
      )}
      {review.error && <Notice>{review.error.message}</Notice>}
    </section>
  );
}
