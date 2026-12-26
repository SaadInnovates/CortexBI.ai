import { Providers } from "@/app/providers";
import { ThemeToggle } from "@/components/theme-toggle";
import { Wordmark } from "@/components/ui";
import { HERO_POSTER_URL, HERO_VIDEO_URL } from "@/lib/media";
import Link from "next/link";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-dvh gap-3 p-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="flex flex-col px-3 py-5 sm:px-9">
        <div className="flex items-center justify-between">
          <Link href="/" className="w-fit" aria-label="CortexBI home">
            <Wordmark className="text-lg" />
          </Link>
          <ThemeToggle />
        </div>
        <main className="flex flex-1 items-center justify-center py-12">
          <div className="w-full max-w-sm">
            <Providers>{children}</Providers>
          </div>
        </main>
      </div>

      {/* The front page's video, in grayscale, behind a real answer from the sample data. */}
      <aside
        aria-hidden="true"
        className="relative hidden flex-col justify-between overflow-hidden rounded-[2rem] bg-[#111113] p-12 text-white lg:flex"
      >
        <div
          className="absolute inset-0 bg-cover bg-center grayscale"
          style={{ backgroundImage: `url(${HERO_POSTER_URL})` }}
        />
        <video
          className="absolute inset-0 size-full object-cover grayscale motion-reduce:hidden"
          autoPlay
          muted
          loop
          playsInline
          preload="metadata"
          tabIndex={-1}
        >
          <source src={HERO_VIDEO_URL} type="video/mp4" />
        </video>
        <div className="absolute inset-0 bg-[linear-gradient(180deg,rgb(17_17_19/0.8)_0%,rgb(17_17_19/0.2)_45%,rgb(17_17_19/0.85)_100%)]" />
        <p className="display relative max-w-md text-[clamp(2.5rem,4vw,3.5rem)]">
          Every number <strong>shows its work.</strong>
        </p>
        <div className="relative max-w-md rounded-2xl bg-white p-6 text-[#111114] shadow-[0_30px_60px_-30px_rgb(0_0_0/0.8)]">
          <p className="text-sm text-[#55555f]">You asked</p>
          <p className="mt-1 font-medium">Why did revenue jump in December?</p>
          <p className="mt-4 leading-relaxed">
            Revenue rose to <span className="font-semibold underline decoration-[#ff4f17] decoration-dotted underline-offset-4">$2.68M</span>,
            up 24.5% from November. Insights Cloud drove{" "}
            <span className="font-semibold underline decoration-[#ff4f17] decoration-dotted underline-offset-4">68%</span> of the
            increase.
          </p>
          <pre className="mt-5 overflow-hidden rounded-xl bg-[#f5f5f7] p-4 font-mono text-xs leading-relaxed text-[#55555f]">
            <code>{`SELECT product, SUM(revenue) ...
FROM data
GROUP BY 1 ORDER BY 2 DESC`}</code>
          </pre>
        </div>
      </aside>
    </div>
  );
}
