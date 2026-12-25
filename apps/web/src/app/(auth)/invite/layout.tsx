import { Providers } from "@/app/providers";
import type { ReactNode } from "react";

export default function InviteLayout({ children }: { children: ReactNode }) {
  return <Providers>{children}</Providers>;
}
