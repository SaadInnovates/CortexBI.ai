import { Providers } from "@/app/providers";
import { Spinner } from "@/components/ui";
import { Suspense } from "react";

// Everything under /w is per-user and depends on the URL, so it streams in after a static shell.
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <Providers>
      <Suspense
        fallback={
          <div className="grid min-h-dvh place-items-center">
            <Spinner label="Loading" />
          </div>
        }
      >
        {children}
      </Suspense>
    </Providers>
  );
}
