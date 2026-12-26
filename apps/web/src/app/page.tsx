import { HeroVideo } from "@/components/landing/hero-video";
import { Specimen } from "@/components/landing/specimen";
import { TryDemo } from "@/components/landing/try-demo";
import { Network } from "@/components/three";
import { LinkButton, Wordmark } from "@/components/ui";
import Link from "next/link";

// Every example below comes from CortexBI's own analysis of the bundled retail sample.
const FINDINGS = [
  {
    name: "What changed, and why",
    body: "Compares each period with the one before and splits the change by product, region and channel.",
    example: "December revenue rose 24.5%; Insights Cloud explains 68% of the increase.",
  },
  {
    name: "What comes next",
    body: "Forecasts each metric with a likely range, and reports how accurate the method was on past data.",
    example: "January 2026 revenue: about $2.86M, with an 80% chance of landing between $2.50M and $3.22M.",
  },
  {
    name: "What looks wrong",
    body: "Flags records that don't fit the pattern of similar records, and says which values are off.",
    example: "30 of 5,000 orders stand out, such as a West order with $84.9K revenue on $3.1K of cost.",
    flare: true,
  },
  {
    name: "Where you're exposed",
    body: "Shows how concentrated revenue is across products, regions or customers.",
    example: "Analytics Suite brings in 51.9% of all revenue.",
  },
];

const STEPS = [
  { who: "Lead agent", what: "Reads your question and breaks it into precise tasks for its team." },
  { who: "Data analyst agent", what: "Writes read-only SQL against your data, checks the result and reports back." },
  { who: "Chart designer agent", what: "Draws a chart from its own query when a picture makes the answer clearer." },
  { who: "Lead agent", what: "Writes the answer using only numbers the analyst computed, each one linked." },
];

const SAFEGUARDS = [
  {
    name: "Read-only by design",
    body: "Queries run in a sandbox that can't change data, open files or reach the network.",
  },
  {
    name: "Summaries are checked",
    body: "A summary that states a number the analysis didn't produce is rejected and rewritten.",
  },
  {
    name: "People sign off",
    body: "Set a workspace to hold every summary until someone on your team approves it.",
  },
  {
    name: "Workspaces stay separate",
    body: "Each workspace's data is isolated by the database itself, not only by the app.",
  },
];

export default function Landing() {
  return (
    <>
      <section className="relative isolate flex min-h-[92dvh] flex-col overflow-hidden">
        <HeroVideo />
        {/* Keeps the headline legible over the video's dark left third. */}
        <div
          aria-hidden="true"
          className="absolute inset-0 -z-0 bg-[linear-gradient(90deg,rgba(7,11,20,0.94)_0%,rgba(7,11,20,0.78)_38%,rgba(7,11,20,0.1)_70%),linear-gradient(0deg,var(--color-abyss)_0%,transparent_30%)]"
        />
        <nav className="relative mx-auto flex w-full max-w-6xl items-center justify-between px-6 py-6">
          <Wordmark className="text-lg" />
          <div className="flex items-center gap-2">
            <Link href="/login" className="rounded-md px-3 py-2 text-sm text-mist hover:text-frost">
              Sign in
            </Link>
            <LinkButton href="/signup" className="h-9">
              Create an account
            </LinkButton>
          </div>
        </nav>
        <div className="relative mx-auto flex w-full max-w-6xl flex-1 items-center px-6 pb-24">
          <div className="max-w-xl">
            <h1 className="text-[clamp(2.75rem,6.4vw,4.75rem)] font-semibold leading-[0.98] tracking-[-0.035em]">
              Every number shows its work.
            </h1>
            <p className="mt-6 max-w-[34rem] text-lg text-mist">
              Upload your sales, subscription or marketing data. CortexBI explains what changed, forecasts what
              comes next and answers your questions, and every figure links to the query that produced it.
            </p>
            <div className="mt-9 flex flex-wrap items-start gap-3">
              <TryDemo className="h-12 px-6 text-base" />
              <LinkButton href="/signup" tone="quiet" className="h-12 px-6 text-base">
                Create an account
              </LinkButton>
            </div>
            <p className="mt-4 text-sm text-dim">
              The demo needs no account: you get a workspace with sample sales and marketing data for 24 hours.
            </p>
          </div>
        </div>
      </section>

      <main>
        <section className="mx-auto grid max-w-6xl gap-12 px-6 py-24 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:items-start">
          <div className="lg:sticky lg:top-24">
            <h2 className="text-3xl font-semibold leading-tight tracking-tight">Check an answer before you repeat it.</h2>
            <p className="mt-5 text-mist">
              Answers come from your data, not from the model&rsquo;s memory. Select any underlined number to see
              the exact query and rows behind it. This is a real answer about the sample retail dataset.
            </p>
          </div>
          <Specimen />
        </section>

        <section className="border-y border-line bg-deep/60">
          <div className="mx-auto max-w-6xl px-6 py-24">
            <div className="grid items-center gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,28rem)]">
              <div>
                <h2 className="max-w-2xl text-3xl font-semibold leading-tight tracking-tight">
                  A small team of agents answers each question.
                </h2>
                <p className="mt-5 max-w-2xl text-mist">
                  One agent plans, specialists do the work in parallel, and every step appears as it happens.
                </p>
              </div>
              <Network demo active={[]} className="h-72 w-full" />
            </div>
            <ol className="mt-14 grid gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-2 lg:grid-cols-4">
              {STEPS.map((step, i) => (
                <li key={step.what} className="bg-abyss p-6">
                  <span className="grid size-8 place-items-center rounded-full border border-agent/60 text-sm text-agent">
                    {i + 1}
                  </span>
                  <h3 className="mt-5 font-semibold">{step.who}</h3>
                  <p className="mt-2 text-sm text-mist">{step.what}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section className="mx-auto max-w-6xl px-6 py-24">
          <h2 className="max-w-2xl text-3xl font-semibold leading-tight tracking-tight">
            Upload a file and it starts looking for you.
          </h2>
          <p className="mt-5 max-w-2xl text-mist">
            Every upload gets a full analysis, written up as a short report. From the sample retail data:
          </p>
          <dl className="mt-12 grid gap-x-12 gap-y-10 md:grid-cols-2">
            {FINDINGS.map((finding) => (
              <div key={finding.name} className="border-t border-line pt-6">
                <dt className="text-lg font-semibold">{finding.name}</dt>
                <dd className="mt-2 text-mist">{finding.body}</dd>
                <dd
                  className={`mt-4 border-l-2 pl-4 text-frost ${finding.flare ? "border-flare" : "border-signal"}`}
                >
                  {finding.example}
                </dd>
              </div>
            ))}
          </dl>
        </section>

        <section className="border-t border-line">
          <div className="mx-auto grid max-w-6xl gap-12 px-6 py-24 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
            <h2 className="text-3xl font-semibold leading-tight tracking-tight">Safe to point at real data.</h2>
            <ul className="grid gap-8 sm:grid-cols-2">
              {SAFEGUARDS.map((item) => (
                <li key={item.name}>
                  <h3 className="font-semibold">{item.name}</h3>
                  <p className="mt-2 text-sm text-mist">{item.body}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="border-t border-line bg-deep/60">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-6 px-6 py-16">
            <p className="text-2xl font-semibold tracking-tight">Try it with your own spreadsheet.</p>
            <div className="flex flex-wrap items-start gap-3">
              <LinkButton href="/signup" className="h-12 px-6 text-base">
                Create an account
              </LinkButton>
              <TryDemo className="h-12 px-6 text-base" label="Or try the demo" />
            </div>
          </div>
        </section>
      </main>

      <footer className="mx-auto flex max-w-6xl items-center justify-between px-6 py-10 text-sm text-dim">
        <Wordmark className="text-mist" />
        <p>Answers from your data, with the working shown.</p>
      </footer>
    </>
  );
}
