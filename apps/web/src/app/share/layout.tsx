import { Providers } from "@/app/providers";
import { Spinner } from "@/components/ui";
import type { Metadata } from "next";
import { Suspense } from "react";

// The token in the URL is the only key: keep it out of search indexes and out of Referer headers.
export const metadata: Metadata = {
  title: "Shared dashboard",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function ShareLayout({ children }: { children: React.ReactNode }) {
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
