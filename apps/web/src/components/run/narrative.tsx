"use client";

import { citeSegments, formatFact, type Fact } from "@/lib/format";
import type { Narrative } from "@/lib/types";
import { useId, useState } from "react";

/** A claim with its cited numbers as receipts; selecting one shows the fact it came from. */
function CitedText({ text, facts, as: Tag = "p" }: { text: string; facts: Fact[]; as?: "p" | "li" }) {
  const [open, setOpen] = useState<Fact | null>(null);
  const panelId = useId();
  const segments = citeSegments(text, facts);
  return (
    <Tag>
      {segments.map((segment, i) =>
        segment.fact ? (
          <button
            key={i}
            type="button"
            className="receipt"
            aria-expanded={open?.id === segment.fact.id}
            aria-controls={panelId}
            onClick={() => setOpen(open?.id === segment.fact?.id ? null : (segment.fact ?? null))}
          >
            {segment.text}
          </button>
        ) : (
          <span key={i}>{segment.text}</span>
        ),
      )}
      <span id={panelId} aria-live="polite" className="block">
        {open && (
          <span className="mt-2 block rounded-md border border-line bg-abyss px-3 py-2 text-sm text-mist">
            <span className="text-frost">{open.label}</span> is {formatFact(open)} (
            {open.value.toLocaleString("en-US", { maximumFractionDigits: 4 })} exactly), computed by the analysis
            from your data. Reference: <code className="font-mono text-xs">{open.id}</code>
          </span>
        )}
      </span>
    </Tag>
  );
}

const PRIORITY: Record<string, string> = { high: "High priority", medium: "Medium priority", low: "Low priority" };

export function NarrativeView({ narrative, facts }: { narrative: Narrative; facts: Fact[] }) {
  const byId = new Map(facts.map((f) => [f.id, f]));
  const cited = (ids: string[]) => ids.map((id) => byId.get(id)).filter((f): f is Fact => Boolean(f));

  return (
    <article className="grid grid-cols-1 gap-8">
      <header className="grid grid-cols-1 gap-3">
        <h2 className="max-w-3xl text-2xl font-semibold leading-snug tracking-tight">{narrative.headline}</h2>
        <p className="max-w-3xl text-lg text-mist">{narrative.summary}</p>
        <p className="text-sm text-dim">
          {narrative.source === "llm"
            ? `Written by ${narrative.model ?? "the AI model"} and checked against the analysis. Select an underlined number to see where it came from.`
            : "Written from the analysis by CortexBI's template, without AI. Select an underlined number to see where it came from."}
        </p>
      </header>

      {narrative.sections.map((section) => (
        <section key={section.title} className="grid grid-cols-1 max-w-3xl gap-3">
          <h3 className="font-semibold">{section.title}</h3>
          <ul className="grid list-disc gap-2 pl-5 text-frost marker:text-dim">
            {section.claims.map((claim, i) => (
              <CitedText key={i} as="li" text={claim.text} facts={cited(claim.fact_ids)} />
            ))}
          </ul>
        </section>
      ))}

      {narrative.recommendations.length > 0 && (
        <section className="grid grid-cols-1 max-w-3xl gap-4">
          <h3 className="font-semibold">Recommended next steps</h3>
          <ol className="grid grid-cols-1 gap-4">
            {narrative.recommendations.map((rec, i) => (
              <li key={i} className="border-l-2 border-signal pl-4">
                <p className="font-semibold">{rec.action}</p>
                <CitedText text={rec.rationale} facts={cited(rec.fact_ids)} />
                <p className="mt-1 text-sm text-dim">{PRIORITY[rec.priority] ?? rec.priority}</p>
              </li>
            ))}
          </ol>
        </section>
      )}

      {narrative.caveats.length > 0 && (
        <section className="grid grid-cols-1 max-w-3xl gap-2">
          <h3 className="font-semibold">Keep in mind</h3>
          <ul className="grid list-disc gap-1 pl-5 text-mist">
            {narrative.caveats.map((caveat) => (
              <li key={caveat}>{caveat}</li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}
