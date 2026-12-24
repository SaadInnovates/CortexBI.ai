"use client";

import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

// Raw HTML in model output is never rendered (react-markdown escapes it by default).
const components: Components = {
  p: ({ children }) => <p className="leading-relaxed">{children}</p>,
  strong: ({ children }) => <strong className="font-semibold text-frost">{children}</strong>,
  ul: ({ children }) => <ul className="grid list-disc gap-1 pl-5 marker:text-dim">{children}</ul>,
  ol: ({ children }) => <ol className="grid list-decimal gap-1 pl-5 marker:text-dim">{children}</ol>,
  h1: ({ children }) => <h3 className="font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 className="font-semibold">{children}</h3>,
  h3: ({ children }) => <h3 className="font-semibold">{children}</h3>,
  code: ({ children }) => <code className="rounded bg-raised px-1 font-mono text-[0.85em]">{children}</code>,
  pre: ({ children }) => (
    <pre className="overflow-x-auto rounded-md border border-line bg-abyss p-3 font-mono text-xs">{children}</pre>
  ),
  a: ({ href, children }) =>
    href && /^https?:\/\//.test(href) ? (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-signal underline underline-offset-4">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  // Images in model output are dropped: charts come from make_chart, and a remote image URL could
  // carry data out of the page. Nothing is rendered, not even the alt text.
  img: () => null,
  table: ({ children }) => (
    <div className="overflow-x-auto rounded-md border border-line">
      <table className="w-full text-sm">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-raised text-left text-mist">{children}</thead>,
  tbody: ({ children }) => <tbody className="divide-y divide-line">{children}</tbody>,
  th: ({ children, style }) => (
    <th style={style} className="whitespace-nowrap px-3 py-2 font-normal">
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td style={style} className="px-3 py-1.5">
      {children}
    </td>
  ),
};

export function Markdown({ text }: { text: string }) {
  return (
    <div className="grid max-w-3xl gap-3">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
