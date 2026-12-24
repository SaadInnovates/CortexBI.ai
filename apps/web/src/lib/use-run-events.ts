"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./api/client";
import { keys } from "./queries";
import { readSSE } from "./sse";
import type { RunEvent } from "./types";

const TERMINAL = new Set(["completed", "failed", "review_required"]);

/**
 * Follows a run's progress over SSE while it is active. Replays past events first (the API
 * stores them), resumes with Last-Event-ID after a dropped connection, and refreshes the run
 * when a terminal event arrives.
 */
export function useRunEvents(workspaceId: string, runId: string, active: boolean) {
  const client = useQueryClient();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [connectionLost, setConnectionLost] = useState(false);
  // Survives re-activation: after "Request changes" the run resumes and we continue from here.
  const lastSeq = useRef(0);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();

    async function follow(attempt: number): Promise<void> {
      try {
        const response = await apiFetch(`/api/v1/workspaces/${workspaceId}/runs/${runId}/events`, {
          headers: lastSeq.current ? { "Last-Event-ID": String(lastSeq.current) } : {},
          signal: controller.signal,
        });
        if (!response.ok) throw new Error(`status ${response.status}`);
        setConnectionLost(false);
        for await (const message of readSSE(response)) {
          const event = JSON.parse(message.data) as RunEvent;
          if (event.seq <= lastSeq.current) continue;
          lastSeq.current = event.seq;
          setEvents((current) => [...current, event]);
          if (TERMINAL.has(event.type)) {
            await client.invalidateQueries({ queryKey: keys.run(workspaceId, runId) });
            return;
          }
        }
        // The stream ended without a terminal event (for example a proxy timeout): reconnect.
        if (!controller.signal.aborted) return follow(0);
      } catch {
        if (controller.signal.aborted) return;
        setConnectionLost(attempt >= 2);
        await new Promise((resolve) => setTimeout(resolve, Math.min(1000 * 2 ** attempt, 10_000)));
        if (!controller.signal.aborted) return follow(attempt + 1);
      }
    }

    void follow(0);
    return () => controller.abort();
  }, [active, client, runId, workspaceId]);

  return { events, connectionLost };
}
