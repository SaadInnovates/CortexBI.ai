"use client";

import { Network } from "@/components/three";
import { Button, Notice, PageHeader, Spinner } from "@/components/ui";
import { ago } from "@/lib/format";
import { useConversations, useDatasets, useStartConversation } from "@/lib/queries";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

export default function ConversationsPage() {
  const { ws } = useParams<{ ws: string }>();
  const router = useRouter();
  const { data: conversations, isPending } = useConversations(ws);
  const { data: datasets } = useDatasets(ws);
  const start = useStartConversation(ws);
  const ready = (datasets ?? []).filter((d) => d.latest_version?.status === "ready");
  const [datasetId, setDatasetId] = useState("");
  const names = new Map((datasets ?? []).map((d) => [d.id, d.name]));

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const id = datasetId || ready[0]?.id;
    if (id) start.mutate(id, { onSuccess: (c) => router.push(`/w/${ws}/ask/${c.id}`) });
  }

  return (
    <div className="grid grid-cols-1 gap-10">
      <div className="grid grid-cols-1 items-center gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="grid grid-cols-1 gap-3">
          <PageHeader title="Conversations" />
          <p className="max-w-xl text-mist">
            A lead agent reads your question and hands the work to a data analyst, who writes and runs SQL, and a
            chart designer. Each answer shows every query it ran.
          </p>
        </div>
        <Network demo active={[]} className="hidden h-48 lg:block" />
      </div>

      {ready.length > 0 ? (
        <form onSubmit={onSubmit} className="flex flex-wrap items-end gap-3">
          <label className="grid grid-cols-1 gap-1.5 text-sm text-mist">
            Ask about
            <select
              value={datasetId || ready[0]?.id}
              onChange={(e) => setDatasetId(e.target.value)}
              className="min-w-64 rounded-md border border-line-strong bg-deep px-3 py-2 text-frost"
            >
              {ready.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
          <Button type="submit" disabled={start.isPending}>
            Start a conversation
          </Button>
        </form>
      ) : (
        <p className="text-mist">
          Conversations need a dataset to answer from.{" "}
          <Link href={`/w/${ws}`} className="text-signal underline-offset-4 hover:underline">
            Upload a file
          </Link>{" "}
          first.
        </p>
      )}
      {start.error && <Notice>{start.error.message}</Notice>}

      {isPending ? (
        <Spinner label="Loading conversations" />
      ) : conversations && conversations.length > 0 ? (
        <ul className="divide-y divide-line rounded-xl border border-line">
          {conversations.map((c) => (
            <li key={c.id}>
              <Link
                href={`/w/${ws}/ask/${c.id}`}
                className="flex flex-wrap items-baseline justify-between gap-3 px-5 py-3 hover:bg-deep"
              >
                <span>{c.title}</span>
                <span className="text-sm text-dim">
                  {names.get(c.dataset_id) ?? "Dataset"}, {ago(c.updated_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-mist">No conversations yet.</p>
      )}
    </div>
  );
}
