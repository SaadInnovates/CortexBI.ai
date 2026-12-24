"use client";

import { Notice, Spinner } from "@/components/ui";
import { useWorkspaces } from "@/lib/queries";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

/** /w opens your first workspace. */
export default function WorkspaceIndex() {
  const router = useRouter();
  const { data, error } = useWorkspaces();

  useEffect(() => {
    if (data?.[0]) router.replace(`/w/${data[0].id}`);
  }, [data, router]);

  return (
    <main className="grid min-h-dvh place-items-center p-6">
      {error ? (
        <Notice>We couldn&rsquo;t load your workspaces. Refresh the page to try again.</Notice>
      ) : data && data.length === 0 ? (
        <Notice tone="info">You aren&rsquo;t a member of any workspace yet. Ask a workspace owner to add you.</Notice>
      ) : (
        <Spinner label="Opening your workspace" />
      )}
    </main>
  );
}
