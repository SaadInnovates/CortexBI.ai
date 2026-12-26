"use client";

import { Notice } from "@/components/ui";
import { useUploadDataset } from "@/lib/queries";
import { useRouter } from "next/navigation";
import { useId, useRef, useState, type DragEvent } from "react";

const ACCEPT = ".csv,.tsv,.xlsx,.parquet,.json";
const MAX_BYTES = 100 * 1024 * 1024;

export function Upload({ workspaceId, large = false }: { workspaceId: string; large?: boolean }) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const hintId = useId();
  const [dragging, setDragging] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const upload = useUploadDataset(workspaceId);

  function send(file: File | undefined) {
    if (!file) return;
    setLocalError(null);
    const extension = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    if (!ACCEPT.split(",").includes(extension)) {
      setLocalError("Use a .csv, .tsv, .xlsx, .parquet or .json file.");
      return;
    }
    if (file.size > MAX_BYTES) {
      setLocalError("That file is over 100 MB. Split it or upload a Parquet export.");
      return;
    }
    upload.mutate(
      { file, name: file.name.replace(/\.[^.]+$/, "") },
      { onSuccess: (dataset) => router.push(`/w/${workspaceId}/datasets/${dataset.id}`) },
    );
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    send(event.dataTransfer.files[0]);
  }

  const error = localError ?? (upload.error ? upload.error.message : null);
  return (
    <div className="grid gap-3">
      <div
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed text-center transition-colors ${
          large ? "px-6 py-16" : "px-6 py-8"
        } ${dragging ? "border-signal bg-signal/5" : "border-line-strong bg-deep"}`}
      >
        <p className={large ? "text-lg" : ""}>
          {upload.isPending ? "Uploading…" : "Drop a file here, or"}
          {!upload.isPending && (
            <>
              {" "}
              <button
                type="button"
                onClick={() => input.current?.click()}
                className="text-signal underline underline-offset-4"
                aria-describedby={hintId}
              >
                choose one
              </button>
            </>
          )}
        </p>
        <p id={hintId} className="text-sm text-dim">
          CSV, Excel, Parquet or JSON, up to 100 MB.
        </p>
        <input
          ref={input}
          type="file"
          accept={ACCEPT}
          className="sr-only"
          tabIndex={-1}
          aria-label="File to upload"
          aria-describedby={hintId}
          onChange={(event) => {
            send(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
      </div>
      {error && <Notice>{error}</Notice>}
    </div>
  );
}
