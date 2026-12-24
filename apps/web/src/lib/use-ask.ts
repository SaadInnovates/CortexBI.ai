"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";
import type { ChartSpec } from "@/components/charts/charts";
import type { Block, QueryResult } from "@/components/chat/blocks";
import { apiFetch, problemMessage } from "./api/client";
import { keys } from "./queries";
import { readSSE } from "./sse";

export type LiveTurn = { question: string; blocks: Block[]; text: string; stopped: boolean; failed: boolean };

/** Sends a question and streams the answer's events into a live turn. */
export function useAsk(workspaceId: string, conversationId: string) {
  const client = useQueryClient();
  const [turn, setTurn] = useState<LiveTurn | null>(null);
  const controller = useRef<AbortController | null>(null);

  const ask = useCallback(
    async (question: string) => {
      controller.current?.abort();
      const abort = new AbortController();
      controller.current = abort;
      setTurn({ question, blocks: [], text: "", stopped: false, failed: false });
      // Set when the question never reached the agent: nothing was saved, so keep the error on screen.
      let failed = false;
      const push = (block: Block) => setTurn((t) => t && { ...t, blocks: [...t.blocks, block] });

      try {
        const response = await apiFetch(
          `/api/v1/workspaces/${workspaceId}/conversations/${conversationId}/messages`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ question }),
            signal: abort.signal,
          },
        );
        if (!response.ok) {
          failed = true;
          push({ kind: "error", message: problemMessage(await response.json().catch(() => null)) });
          return;
        }
        for await (const message of readSSE(response)) {
          const data = JSON.parse(message.data) as Record<string, unknown>;
          switch (message.event) {
            case "text":
              setTurn((t) => t && { ...t, text: t.text + String(data.delta ?? "") });
              break;
            case "agent":
              push({ kind: "agent", agent: String(data.agent), status: String(data.status), task: data.task as string });
              break;
            case "result":
              push({ kind: "query", query: data as unknown as QueryResult });
              break;
            case "chart":
              push({ kind: "chart", chart: data as unknown as ChartSpec });
              break;
            case "tool_error":
              push({ kind: "tool_error", message: String(data.message), agent: data.agent as string | undefined });
              break;
            case "error":
              push({ kind: "error", message: String(data.message) });
              break;
          }
        }
      } catch {
        failed = true;
        if (!abort.signal.aborted) push({ kind: "error", message: "The connection dropped before the answer finished." });
      } finally {
        if (controller.current === abort) controller.current = null;
        if (abort.signal.aborted || failed) {
          // Neither a stopped nor a failed answer is saved by the server; keep what arrived on screen.
          setTurn((t) => t && { ...t, stopped: abort.signal.aborted, failed });
        } else {
          // The saved conversation now holds this exchange; swap the live turn for it.
          await client.invalidateQueries({ queryKey: keys.conversation(workspaceId, conversationId) });
          setTurn(null);
        }
      }
    },
    [client, conversationId, workspaceId],
  );

  const stop = useCallback(() => controller.current?.abort(), []);
  return { turn, ask, stop, busy: turn !== null && !turn.stopped && !turn.failed };
}
