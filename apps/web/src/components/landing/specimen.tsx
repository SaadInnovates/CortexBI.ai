"use client";

import { useId, useState } from "react";

// Real figures from the bundled retail sample dataset, with the queries that produce them.
const MONTHS_SQL = `SELECT date_trunc('month', order_date) AS month,
       SUM(revenue) AS revenue
FROM data
WHERE order_date >= DATE '2025-11-01'
GROUP BY 1
ORDER BY 1`;

const PRODUCTS_SQL = `SELECT product,
       SUM(revenue) FILTER (WHERE order_date >= DATE '2025-12-01')
     - SUM(revenue) FILTER (WHERE order_date < DATE '2025-12-01')
         AS change
FROM data
WHERE order_date >= DATE '2025-11-01'
GROUP BY 1
ORDER BY 2 DESC`;

type Evidence = {
  label: string;
  sql: string;
  columns: string[];
  rows: string[][];
  highlight: number; // row that holds the cited value
  note?: string;
};

const MONTHS = {
  sql: MONTHS_SQL,
  columns: ["month", "revenue"],
  rows: [
    ["2025-11", "2,156,929.99"],
    ["2025-12", "2,684,664.74"],
  ],
};

const PRODUCTS = {
  sql: PRODUCTS_SQL,
  columns: ["product", "change"],
  rows: [
    ["Insights Cloud", "359,716.09"],
    ["Reporting Hub", "147,002.80"],
    ["Data Connect", "50,659.33"],
    ["Analytics Suite", "-29,643.47"],
  ],
};

const EVIDENCE: Record<string, Evidence> = {
  dec: { label: "Revenue, December 2025", ...MONTHS, highlight: 1 },
  pct: {
    label: "Change from November",
    ...MONTHS,
    highlight: 1,
    note: "2,684,664.74 ÷ 2,156,929.99 − 1 = 24.47%",
  },
  nov: { label: "Revenue, November 2025", ...MONTHS, highlight: 0 },
  cloud: { label: "Insights Cloud, change in revenue", ...PRODUCTS, highlight: 0 },
  total: {
    label: "Total change in revenue",
    ...PRODUCTS,
    highlight: -1,
    note: "Sum of all products: 527,734.75",
  },
  share: {
    label: "Share of the increase from Insights Cloud",
    ...PRODUCTS,
    highlight: 0,
    note: "359,716.09 ÷ 527,734.75 = 68.2%",
  },
};

function Receipt({ id, open, onToggle, panelId, children }: {
  id: string;
  open: string | null;
  onToggle: (id: string) => void;
  panelId: string;
  children: string;
}) {
  return (
    <button
      type="button"
      className="receipt font-semibold"
      aria-expanded={open === id}
      aria-controls={panelId}
      onClick={() => onToggle(id)}
    >
      {children}
    </button>
  );
}

export function Specimen() {
  const [open, setOpen] = useState<string | null>("cloud");
  const panelId = useId();
  const toggle = (id: string) => setOpen((current) => (current === id ? null : id));
  const evidence = open ? EVIDENCE[open] : null;
  const r = (id: string, text: string) => (
    <Receipt id={id} open={open} onToggle={toggle} panelId={panelId}>
      {text}
    </Receipt>
  );

  return (
    <figure className="rounded-xl border border-line bg-deep/90 shadow-[0_30px_80px_-40px_rgba(67,211,238,0.35)]">
      <div className="border-b border-line px-6 py-4">
        <p className="text-sm text-mist">You asked</p>
        <p className="mt-1 text-lg">Why did revenue jump in December?</p>
      </div>
      <blockquote className="px-6 py-5 text-lg leading-relaxed">
        Revenue rose to {r("dec", "$2.68M")} in December 2025, up {r("pct", "24.5%")} from {r("nov", "$2.16M")} in
        November. Insights Cloud drove most of it: {r("cloud", "$359.7K")} of the {r("total", "$527.7K")} increase,
        or {r("share", "68%")}.
      </blockquote>
      <div id={panelId} aria-live="polite" className="border-t border-line bg-abyss/60 px-6 py-5">
        {evidence ? (
          <div className="grid gap-4">
            <p className="text-sm text-mist">
              <span className="text-frost">{evidence.label}</span>, computed by this query on the sample retail data:
            </p>
            <pre className="overflow-x-auto whitespace-pre-wrap rounded-md border border-line bg-deep p-4 font-mono text-[0.8rem] leading-relaxed text-mist">
              <code>{evidence.sql}</code>
            </pre>
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-dim">
                  {evidence.columns.map((c, j) => (
                    <th key={c} scope="col" className={`pb-1 font-normal ${j > 0 ? "text-right" : ""}`}>
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {evidence.rows.map((row, i) => (
                  <tr
                    key={row[0]}
                    className={i === evidence.highlight ? "text-signal" : "text-mist"}
                  >
                    {row.map((value, j) => (
                      <td key={evidence.columns[j]} className={`py-0.5 ${j > 0 ? "text-right tabular-nums" : ""}`}>
                        {value}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {evidence.note && <p className="text-sm text-mist">{evidence.note}</p>}
          </div>
        ) : (
          <p className="text-sm text-mist">Select an underlined number to see the query and rows behind it.</p>
        )}
      </div>
    </figure>
  );
}
