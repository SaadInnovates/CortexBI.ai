"use client";

import { Shell } from "@/components/app/shell";
import { useParams } from "next/navigation";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  const { ws } = useParams<{ ws: string }>();
  return <Shell workspaceId={ws}>{children}</Shell>;
}
