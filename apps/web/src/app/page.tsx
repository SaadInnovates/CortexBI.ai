import { ScrollVideoHero } from "@/components/landing/scroll-video";
import { Specimen } from "@/components/landing/specimen";
import { TryDemo } from "@/components/landing/try-demo";
import { Network } from "@/components/three";
import { ThemeToggle } from "@/components/theme-toggle";
import { LinkButton, Wordmark } from "@/components/ui";
import {
  ArrowUpRight,
  BellRing,
  Braces,
  Cable,
  DatabaseZap,
  FileCheck2,
  FileSpreadsheet,
  FileText,
  LayoutGrid,
  Leaf,
  MessagesSquare,
  ShieldCheck,
  Sheet,
  TrendingUp,
  UserCheck,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

// What CortexBI reads, in place of a customer logo strip: every one of these works today.
const SOURCES: { icon: LucideIcon; name: string }[] = [
  { icon: FileText, name: "CSV" },
  { icon: FileSpreadsheet, name: "Excel" },
  { icon: Sheet, name: "Parquet" },
  { icon: Braces, name: "JSON" },
  { icon: DatabaseZap, name: "PostgreSQL" },
  { icon: Leaf, name: "MongoDB" },
  { icon: Cable, name: "REST APIs" },
];

// Facts about the product, not marketing numbers: each one is enforced in the code.
const FACTS = [
  { value: "100 MB", label: "Largest file you can upload" },
  { value: "1,000", label: "Rows at most in any query an agent runs" },
  { value: "3", label: "Agents working on every question" },
  { value: "24 h", label: "Demo workspace, no account needed" },
];

const FEATURES: { icon: LucideIcon; tag: string; name: string; body: string; href: string; cta: string }[] = [
  {
    icon: FileCheck2,
    tag: "Instant analysis",
    name: "Upload a file, get a report",
    body: "CortexBI profiles each upload, finds what changed and why, and writes it up as a short report.",
    href: "#answers",
    cta: "See an example",
  },
  {
    icon: MessagesSquare,
    tag: "Plain-English questions",
    name: "Ask a question, see the query",
    body: "Agents write read-only SQL, check the result, and answer only with numbers they computed.",
    href: "#answers",
    cta: "See an answer",
  },
  {
    icon: TrendingUp,
    tag: "Forecasts and anomalies",
    name: "Know what's next and what looks wrong",
    body: "Each metric gets a forecast with a likely range, and records that don't fit the pattern are flagged.",
    href: "/signup",
    cta: "Try it on your data",
  },
  {
    icon: Cable,
    tag: "Data sources",
    name: "Connect a database or an API",
    body: "Import tables from PostgreSQL, MongoDB or a REST API, then refresh them when you need the latest rows.",
    href: "/signup",
    cta: "Connect a source",
  },
  {
    icon: BellRing,
    tag: "Alerts and reports",
    name: "Hear about changes before you ask",
    body: "Scheduled analyses email a report and raise alerts by email, Slack or a signed webhook.",
    href: "/signup",
    cta: "Set up alerts",
  },
  {
    icon: LayoutGrid,
    tag: "Dashboards",
    name: "Pin answers and share them",
    body: "Collect answers on a dashboard, refresh the data in one click, and share a read-only link.",
    href: "/signup",
    cta: "Build a dashboard",
  },
];

const SAFEGUARDS: { icon: LucideIcon; name: string; body: string }[] = [
  {
    icon: DatabaseZap,
    name: "Read-only by design",
    body: "Queries run in a sandbox that can't change data, open files or reach the network.",
  },
  {
    icon: FileCheck2,
    name: "Summaries are checked",
    body: "A summary that states a number the analysis didn't produce is rejected and rewritten.",
  },
  {
    icon: UserCheck,
    name: "People sign off",
    body: "Set a workspace to hold every summary until someone on your team approves it.",
  },
  {
    icon: ShieldCheck,
    name: "Workspaces stay separate",
    body: "Each workspace's data is isolated by the database itself, not only by the app.",
  },
];

// What the query sandbox does with each attempt (see cortexbi_core/agents/sql.py).
const ATTEMPTS = [
  { q: "SELECT region, SUM(revenue)", ok: true, at: "left-[6%] top-[12%]" },
  { q: "DROP TABLE data", ok: false, at: "right-[6%] top-[32%]" },
  { q: "read_csv('/etc/passwd')", ok: false, at: "left-[10%] bottom-[28%]" },
  { q: "COPY data TO 'out.csv'", ok: false, at: "right-[10%] bottom-[10%]" },
];

// Every answer here is true of the code as it stands; keep them in step with it.
const FAQS = [
  {
    q: "What does the AI actually see of my data?",
    a: "Column names and types, the number of rows, and the results of the queries the agents run, at most 1,000 rows each. The file itself is never sent to the model.",
  },
  {
    q: "Can CortexBI change or delete my data?",
    a: "No. Questions run as single read-only SELECT queries in a sandbox with a 10-second limit, and database connections are only ever read from.",
  },
  {
    q: "How do I know a number is right?",
    a: "Every figure in an answer links to the query and rows that produced it. Summaries are checked against the computed results, and you can require a person to approve them.",
  },
  {
    q: "Which files and sources can I use?",
    a: "CSV, TSV, Excel, Parquet and JSON files up to 100 MB, plus PostgreSQL, MongoDB and REST APIs as data sources.",
  },
  {
    q: "What happens to the demo workspace?",
    a: "It comes with sample sales and marketing data and is deleted, with everything in it, after 24 hours. Create an account to keep your work.",
  },
];

function Tag({ chip, children }: { chip: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-2 rounded-full border border-line bg-deep py-1 pl-1 pr-3 text-xs text-mist">
      <span className="rounded-full bg-ember/12 px-2 py-0.5 font-medium text-ember-ink">{chip}</span>
      {children}
    </span>
  );
}

function SectionHead({ chip, tag, children }: { chip: string; tag: string; children: ReactNode }) {
  return (
    <div className="flex flex-col items-center px-5 pb-14 pt-20 text-center sm:px-8">
      <Tag chip={chip}>{tag}</Tag>
      <h2 className="display mt-6 max-w-2xl text-[clamp(2.25rem,4.6vw,3.5rem)]">{children}</h2>
    </div>
  );
}

/** A field of dots that fades out toward its edges, for the closing section. */
function Halftone({ className }: { className: string }) {
  return (
    <div
      aria-hidden
      className={`pointer-events-none absolute bg-[radial-gradient(var(--color-dim)_1.3px,transparent_1.8px)] bg-[length:10px_10px] opacity-60 [mask-image:radial-gradient(closest-side,black_20%,transparent)] ${className}`}
    />
  );
}

export default function Landing() {
  const nav = (
    <header
      role="banner"
      className="mx-auto flex w-full max-w-[80rem] items-center justify-between gap-4 px-5 py-5 sm:px-8"
    >
      <Link href="/" aria-label="CortexBI home">
        <Wordmark />
      </Link>
      <nav aria-label="Sections" className="hidden items-center gap-1 text-sm text-mist md:flex">
        <a href="#features" className="rounded-full px-3 py-2 hover:text-frost">
          Features
        </a>
        <a href="#answers" className="rounded-full px-3 py-2 hover:text-frost">
          Answers
        </a>
        <a href="#safety" className="rounded-full px-3 py-2 hover:text-frost">
          Safety
        </a>
        <a href="#faq" className="rounded-full px-3 py-2 hover:text-frost">
          FAQ
        </a>
      </nav>
      <div className="flex items-center gap-1.5">
        <ThemeToggle />
        <Link href="/login" className="hidden rounded-full px-3 py-2 text-sm text-mist hover:text-frost sm:block">
          Sign in
        </Link>
        <LinkButton href="/signup" className="h-9 whitespace-nowrap px-4">
          Create an account <ArrowUpRight aria-hidden className="size-4" />
        </LinkButton>
      </div>
    </header>
  );

  const intro = (
    <>
      <div className="reveal">
        <Tag chip="New">A team of AI agents answers each question</Tag>
      </div>
      <h1 className="display reveal mt-7 text-[clamp(3rem,6.2vw,5.5rem)] [--d:60ms]">Every number shows its work.</h1>
      <p className="reveal mt-7 max-w-md text-lg text-mist [--d:120ms]">
        Upload your sales, subscription or marketing data. CortexBI explains what changed, forecasts what comes next
        and answers your questions, and every figure links to the query behind it.
      </p>
      <div className="reveal mt-8 flex flex-wrap items-start gap-3 [--d:180ms]">
        <TryDemo className="h-12 px-6 text-base" />
        <LinkButton href="/signup" tone="quiet" className="h-12 bg-deep/60! px-6 text-base backdrop-blur">
          Create an account
        </LinkButton>
      </div>
    </>
  );

  return (
    <main>
      {/* Full-screen video behind the hero; scrolling plays it, chapter by chapter. */}
      <ScrollVideoHero nav={nav} intro={intro} />

      <div className="px-2 sm:px-4">
        <div className="mx-auto max-w-[80rem] border-x border-line bg-deep">
          <section aria-label="What CortexBI reads" className="px-5 py-8 sm:px-8">
            <p className="text-sm text-mist">Reads the data you already have</p>
            <ul className="mt-5 flex flex-wrap items-center gap-x-10 gap-y-4 text-mist">
              {SOURCES.map(({ icon: Icon, name }) => (
                <li key={name} className="flex items-center gap-2 text-lg font-medium tracking-tight">
                  <Icon aria-hidden className="size-5" strokeWidth={1.6} />
                  {name}
                </li>
              ))}
            </ul>
          </section>

          <dl className="grid grid-cols-2 border-t border-line lg:grid-cols-4">
            {FACTS.map((fact, i) => (
              <div
                key={fact.label}
                className={`border-line px-5 py-8 sm:px-8 ${i % 2 ? "border-l" : ""} ${i === 2 ? "lg:border-l" : ""} ${i > 1 ? "border-t lg:border-t-0" : ""}`}
              >
                <dt className="sr-only">{fact.label}</dt>
                <dd className="display text-[clamp(2.25rem,4.4vw,3.25rem)] tabular-nums">{fact.value}</dd>
                <dd className="mt-3 max-w-[15rem] text-sm text-mist">{fact.label}</dd>
              </div>
            ))}
          </dl>

          <section id="features" className="scroll-mt-4 border-t border-line">
            <SectionHead chip="Features" tag="From upload to answer">
              Analysis that starts the moment your data lands
            </SectionHead>
            <ul className="grid border-t border-line sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map(({ icon: Icon, tag, name, body, href, cta }, i) => (
                <li
                  key={name}
                  className={`flex flex-col border-line p-8 ${i > 0 ? "border-t" : ""} ${i === 1 ? "sm:border-t-0" : ""} ${i % 2 ? "sm:border-l" : ""} ${i < 3 ? "lg:border-t-0" : "lg:border-t"} ${i % 3 ? "lg:border-l" : "lg:border-l-0"}`}
                >
                  <p className="flex items-center gap-2 text-sm text-mist">
                    <Icon aria-hidden className="size-4" strokeWidth={1.6} />
                    {tag}
                  </p>
                  <h3 className="title mt-6 text-[1.6rem]">{name}</h3>
                  <p className="mt-3 flex-1 text-mist">{body}</p>
                  <Link
                    href={href}
                    className="mt-8 inline-flex w-fit items-center gap-1.5 rounded-full border border-line-strong px-4 py-2 text-sm transition-colors hover:border-frost"
                  >
                    {cta} <ArrowUpRight aria-hidden className="size-4" />
                  </Link>
                </li>
              ))}
            </ul>
          </section>

          <section id="answers" className="scroll-mt-4 border-t border-line">
            <div className="grid gap-12 px-5 py-20 sm:px-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:items-start">
              <div className="lg:sticky lg:top-12">
                <Tag chip="Answers">Nothing taken on trust</Tag>
                <h2 className="display mt-6 text-[clamp(2.25rem,4.6vw,3.5rem)]">Check an answer before you repeat it</h2>
                <p className="mt-6 max-w-md text-mist">
                  Answers come from your data, not from the model&rsquo;s memory. Select any underlined number to see
                  the exact query and rows behind it. This is a real answer about the sample retail dataset.
                </p>
              </div>
              <Specimen />
            </div>
          </section>

          <section id="safety" className="scroll-mt-4 border-t border-line">
            <SectionHead chip="Safety" tag="Built for real company data">
              Safe to point at real data
            </SectionHead>
            <div className="grid border-t border-line lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
              <div className="relative min-h-[24rem] overflow-hidden bg-raised">
                <div
                  aria-hidden
                  className="absolute inset-0 bg-[radial-gradient(var(--color-line-strong)_1.2px,transparent_1.6px)] bg-[length:14px_14px] opacity-70"
                />
                <Network demo active={[]} className="absolute inset-0 grayscale" />
                <ul aria-label="What the query sandbox does with each attempt" className="absolute inset-0 text-sm">
                  {ATTEMPTS.map((chip) => (
                    <li
                      key={chip.q}
                      className={`absolute flex items-center gap-2 rounded-full border border-line bg-deep py-1.5 pl-1.5 pr-3 shadow-card ${chip.at}`}
                    >
                      <span
                        className={`rounded-full px-2 py-0.5 text-xs font-medium ${chip.ok ? "bg-ok/12 text-ok" : "bg-danger/10 text-danger"}`}
                      >
                        {chip.ok ? "Runs" : "Blocked"}
                      </span>
                      <code className="font-mono text-xs">{chip.q}</code>
                    </li>
                  ))}
                </ul>
              </div>
              <ul className="divide-y divide-line border-t border-line lg:border-l lg:border-t-0">
                {SAFEGUARDS.map(({ icon: Icon, name, body }) => (
                  <li key={name} className="flex gap-4 p-8">
                    <Icon aria-hidden className="mt-0.5 size-5 shrink-0" strokeWidth={1.6} />
                    <div>
                      <h3 className="font-medium">{name}</h3>
                      <p className="mt-1.5 text-sm text-mist">{body}</p>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </section>

          <section id="faq" className="scroll-mt-4 border-t border-line pb-20">
            <SectionHead chip="FAQ" tag="Got questions?">
              Clear answers to your questions
            </SectionHead>
            <div className="mx-5 max-w-3xl divide-y divide-line border-y border-line sm:mx-8 md:mx-auto">
              {FAQS.map((item, i) => (
                <details key={item.q} className="group" open={i === 0}>
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-6 py-5 text-lg [&::-webkit-details-marker]:hidden">
                    {item.q}
                    <span
                      aria-hidden
                      className="grid size-8 shrink-0 place-items-center rounded-lg border border-line-strong text-mist transition-colors group-open:border-frost group-open:text-frost"
                    >
                      <span className="group-open:hidden">+</span>
                      <span className="hidden group-open:inline">&minus;</span>
                    </span>
                  </summary>
                  <p className="max-w-2xl pb-6 text-mist">{item.a}</p>
                </details>
              ))}
            </div>
          </section>

          <section className="relative overflow-hidden border-t border-line px-5 py-24 sm:px-8">
            <Halftone className="-left-28 top-1/2 size-[28rem] -translate-y-1/2" />
            <Halftone className="-right-28 top-1/2 size-[28rem] -translate-y-1/2" />
            <div className="relative flex flex-col items-center text-center">
              <Wordmark />
              <h2 className="display mt-6 max-w-2xl text-[clamp(2.5rem,5.4vw,4rem)]">Try it with your own spreadsheet</h2>
              <div className="mt-9 flex flex-wrap items-start justify-center gap-3">
                <LinkButton href="/signup" className="h-12 px-6 text-base">
                  Create an account
                </LinkButton>
                <TryDemo
                  className="h-12 border border-line-strong bg-deep! px-6 text-base text-frost! hover:bg-raised!"
                  label="Try the demo"
                />
              </div>
            </div>
          </section>
        <footer role="contentinfo" className="grid gap-10 border-t border-line px-5 py-12 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)] sm:px-8">
          <div>
            <Wordmark />
            <p className="mt-4 max-w-xs text-sm text-mist">
              Upload business data and get findings, forecasts and answers, with the query behind every number.
            </p>
          </div>
          <nav aria-label="Product">
            <h2 className="text-sm font-medium">Product</h2>
            <ul className="mt-4 grid gap-2.5 text-sm text-mist">
              <li>
                <a href="#features" className="hover:text-frost">Features</a>
              </li>
              <li>
                <a href="#answers" className="hover:text-frost">Answers</a>
              </li>
              <li>
                <a href="#safety" className="hover:text-frost">Safety</a>
              </li>
              <li>
                <a href="#faq" className="hover:text-frost">FAQ</a>
              </li>
            </ul>
          </nav>
          <nav aria-label="Account">
            <h2 className="text-sm font-medium">Account</h2>
            <ul className="mt-4 grid gap-2.5 text-sm text-mist">
              <li>
                <Link href="/signup" className="hover:text-frost">Create an account</Link>
              </li>
              <li>
                <Link href="/login" className="hover:text-frost">Sign in</Link>
              </li>
            </ul>
          </nav>
        </footer>
        </div>
      </div>
    </main>
  );
}
