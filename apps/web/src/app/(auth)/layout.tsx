import { Providers } from "@/app/providers";
import { Embedding } from "@/components/three";
import { Wordmark } from "@/components/ui";
import Link from "next/link";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="flex flex-col px-6 py-8 sm:px-12">
        <Link href="/" className="w-fit">
          <Wordmark className="text-lg" />
        </Link>
        <main className="flex flex-1 items-center py-12">
          <div className="w-full max-w-sm">
            <Providers>{children}</Providers>
          </div>
        </main>
      </div>
      <div
        aria-hidden="true"
        className="relative hidden overflow-hidden border-l border-line bg-[radial-gradient(ellipse_at_center,var(--color-deep)_0%,var(--color-abyss)_70%)] lg:block"
      >
        <Embedding className="absolute inset-0" />
      </div>
    </div>
  );
}
