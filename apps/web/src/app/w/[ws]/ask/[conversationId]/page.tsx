"use client";

import { Blocks, type Block } from "@/components/chat/blocks";
import { Markdown } from "@/components/chat/markdown";
import { savedBlocks } from "@/components/chat/saved";
import { PinButton, type PinSource } from "@/components/dashboards/pin-button";
import { canEdit } from "@/lib/roles";
import { Trace, type TraceEntry } from "@/components/chat/trace";
import { Network } from "@/components/three";
import { Button, Notice, Spinner, useFieldId } from "@/components/ui";
import { useConversation, useDataset, useWorkspace } from "@/lib/queries";
import { useAsk, type LiveTurn } from "@/lib/use-ask";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

type Message = {
  id: number;
  role: string;
  content: string;
  artifacts: Record<string, unknown>;
  usage: Record<string, unknown>;
};


function Question({ text }: { text: string }) {
  return (
    <div className="ml-auto max-w-[min(36rem,85%)] rounded-xl bg-raised px-4 py-3 whitespace-pre-wrap">{text}</div>
  );
}

function Answer({
  text,
  blocks,
  working,
  trace,
  renderPin,
}: {
  text: string;
  blocks: Block[];
  working?: boolean;
  trace?: TraceEntry[];
  renderPin?: (pin: PinSource) => ReactNode;
}) {
  return (
    <div className="grid grid-cols-1 gap-4">
      {blocks.length > 0 && <Blocks blocks={blocks} renderPin={renderPin} />}
      {text ? (
        <Markdown text={text} />
      ) : working ? (
        <Spinner label="Working on the answer" />
      ) : null}
      {trace && trace.length > 0 && <Trace entries={trace} />}
    </div>
  );
}

function runningAgents(blocks: Block[]): string[] {
  const status = new Map<string, string>();
  for (const block of blocks) if (block.kind === "agent") status.set(block.agent, block.status);
  return [...status].filter(([, s]) => s === "started").map(([agent]) => agent);
}

const SUGGESTIONS = [
  "What changed most in the latest month, and why?",
  "Which category brings in the most revenue? Show a chart.",
  "Are there any records that look wrong?",
];

export default function ConversationPage() {
  const { ws, conversationId } = useParams<{ ws: string; conversationId: string }>();
  const { data: conversation, isPending, error } = useConversation(ws, conversationId);
  const { data: dataset } = useDataset(ws, conversation?.dataset_id ?? "");
  const { turn, ask, stop, busy } = useAsk(ws, conversationId);
  const { data: workspace } = useWorkspace(ws);
  const editable = canEdit(workspace?.role);
  const [draft, setDraft] = useState("");
  const questionId = useFieldId("question");
  const end = useRef<HTMLDivElement>(null);
  const messages = (conversation?.messages ?? []) as Message[];
  // Specialists whose latest event is "started": they are working right now.
  const running = busy ? runningAgents(turn?.blocks ?? []) : [];

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages.length, turn?.blocks.length, turn?.text.length]);

  function send(question: string) {
    const text = question.trim();
    if (!text || busy) return;
    setDraft("");
    void ask(text);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    send(draft);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send(draft);
    }
  }

  if (isPending) return <Spinner label="Loading the conversation" />;
  if (error || !conversation) return <Notice>We couldn&rsquo;t find this conversation.</Notice>;

  return (
    <div className="mx-auto grid min-h-[calc(100dvh-6rem)] w-full max-w-4xl grid-rows-[auto_1fr_auto] gap-6">
      <header className="grid grid-cols-1 items-center gap-4 sm:grid-cols-[minmax(0,1fr)_14rem]">
        <div className="grid grid-cols-1 gap-1">
        <h1 className="display text-[clamp(1.75rem,3.4vw,2.5rem)]">{conversation.title}</h1>
        {dataset && (
          <p className="mt-3 text-sm text-mist">
            Answers come from{" "}
            <Link href={`/w/${ws}/datasets/${conversation.dataset_id}`} className="text-frost underline-offset-4 hover:underline">
              {dataset.name}
            </Link>
            . Each one shows the queries it ran.
          </p>
        )}
        </div>
        <Network
          className="hidden h-32 sm:block"
          active={running}
          leadActive={busy && running.length === 0}
        />
      </header>

      <section aria-label="Messages" aria-live="polite" aria-busy={busy} className="grid grid-cols-1 content-start gap-8">
        {messages.length === 0 && !turn && (
          <div className="grid grid-cols-1 gap-3">
            <p className="text-mist">Ask anything about this data. A few places to start:</p>
            <ul className="flex flex-wrap gap-2">
              {SUGGESTIONS.map((s) => (
                <li key={s}>
                  <button
                    type="button"
                    onClick={() => send(s)}
                    className="rounded-full border border-line-strong px-3 py-1.5 text-sm text-mist hover:border-signal hover:text-frost"
                  >
                    {s}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {messages.map((m) =>
          m.role === "user" ? (
            <Question key={m.id} text={m.content} />
          ) : (
            <Answer
              key={m.id}
              text={m.content}
              blocks={savedBlocks(m.artifacts, m.id)}
              renderPin={editable ? (pin) => <PinButton workspaceId={ws} source={pin} /> : undefined}
              trace={(m.usage?.trace as TraceEntry[] | undefined) ?? []}
            />
          ),
        )}
        {turn && <LiveExchange turn={turn} />}
        <div ref={end} />
      </section>

      <form onSubmit={onSubmit} className="sticky bottom-0 grid gap-2 bg-abyss pb-4 pt-2">
        <label htmlFor={questionId} className="sr-only">
          Your question
        </label>
        <div className="flex items-end gap-3 rounded-xl border border-line-strong bg-deep p-2 focus-within:border-signal">
          <textarea
            id={questionId}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            rows={1}
            maxLength={2000}
            placeholder="Ask about this data"
            className="max-h-40 min-h-10 flex-1 resize-none bg-transparent px-2 py-2 text-frost placeholder:text-dim focus:outline-none"
          />
          {busy ? (
            <Button type="button" tone="quiet" onClick={stop}>
              Stop
            </Button>
          ) : (
            <Button type="submit" disabled={!draft.trim()}>
              Ask
            </Button>
          )}
        </div>
        <p className="text-xs text-dim">Enter sends; Shift+Enter adds a line.</p>
      </form>
    </div>
  );
}

function LiveExchange({ turn }: { turn: LiveTurn }) {
  return (
    <>
      <Question text={turn.question} />
      <Answer text={turn.text} blocks={turn.blocks} working={!turn.stopped && !turn.failed} />
      {turn.stopped && <p className="text-sm text-dim">Stopped. This answer wasn&rsquo;t saved.</p>}
    </>
  );
}
