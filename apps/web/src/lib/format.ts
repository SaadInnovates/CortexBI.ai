// Number formatting shared by the narrative, KPIs, tables and charts.
// Mirrors the API's narrative formatter: K/M/B with 1 decimal, percentages with 1 decimal.

export type Unit = "currency" | "percent" | "ratio" | "count" | "number" | string | null | undefined;

export function compact(value: number, digits = 1): string {
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 1e9) return `${sign}${(abs / 1e9).toFixed(digits)}B`;
  if (abs >= 1e6) return `${sign}${(abs / 1e6).toFixed(digits)}M`;
  if (abs >= 1e4) return `${sign}${(abs / 1e3).toFixed(digits)}K`;
  return `${sign}${abs.toLocaleString("en-US", { maximumFractionDigits: abs < 10 ? 2 : 1 })}`;
}

export function formatValue(value: number | null | undefined, unit?: Unit): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "n/a";
  switch (unit) {
    case "currency":
      return `$${compact(value)}`;
    case "percent":
      return `${value.toFixed(1)}%`;
    case "ratio":
      return `${(value * 100).toFixed(1)}%`;
    case "count":
      return Math.round(value).toLocaleString("en-US");
    default:
      return compact(value);
  }
}

export function signedPct(value: number): string {
  return `${value > 0 ? "+" : ""}${value.toFixed(1)}%`;
}

export function cell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") {
    return Number.isInteger(value)
      ? value.toLocaleString("en-US")
      : value.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  const text = String(value);
  // Timestamps at midnight are dates: show 2024-01-31, not 2024-01-31T00:00:00.
  const midnight = /^(\d{4}-\d{2}-\d{2})[T ]00:00:00(?:\.0+)?(?:Z|[+-]00:?00)?$/.exec(text);
  if (midnight) return midnight[1];
  return text.replace(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?$/, "$1 $2");
}

/** Ends a message with a full stop if it has none, so text can follow it, e.g. an error that ends in a URL. */
export function sentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

export function bytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(0)} KB`;
  return `${(size / 1024 ** 2).toFixed(1)} MB`;
}

const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

export function ago(iso: string, now = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000);
  const abs = Math.abs(seconds);
  if (abs < 60) return "just now";
  if (abs < 3600) return relative.format(Math.round(seconds / 60), "minute");
  if (abs < 86400) return relative.format(Math.round(seconds / 3600), "hour");
  if (abs < 86400 * 30) return relative.format(Math.round(seconds / 86400), "day");
  return new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export type Fact = { id: string; label: string; value: number };

/** Exactly the API's narrative `format_value`, so rendered claims can be matched back to facts. */
export function formatFact(fact: Fact): string {
  const { value } = fact;
  if (!Number.isFinite(value)) return "n/a";
  if (fact.id.endsWith("_pct") || fact.label.includes("%") || fact.id.endsWith("share")) {
    return `${value.toFixed(1)}%`;
  }
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e4) return `${(value / 1e3).toFixed(1)}K`;
  if (Number.isInteger(value)) return Math.trunc(value).toLocaleString("en-US");
  return value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export type Segment = { text: string; fact?: Fact };

/** Split a rendered claim into plain text and the spans that are cited facts' values. */
export function citeSegments(text: string, facts: Fact[]): Segment[] {
  const marks: { start: number; end: number; fact: Fact }[] = [];
  for (const fact of facts) {
    const shown = formatFact(fact);
    let from = 0;
    for (;;) {
      const at = text.indexOf(shown, from);
      if (at === -1) break;
      const end = at + shown.length;
      const before = text[at - 1] ?? " ";
      const after = text[end] ?? " ";
      // Whole numbers only: "5.2M" must not match inside "15.2M" or "5.25M".
      if (!/[\d.]/.test(before) && !/\d/.test(after) && !marks.some((m) => at < m.end && end > m.start)) {
        marks.push({ start: at, end, fact });
        break;
      }
      from = at + 1;
    }
  }
  marks.sort((a, b) => a.start - b.start);
  const segments: Segment[] = [];
  let cursor = 0;
  for (const mark of marks) {
    if (mark.start > cursor) segments.push({ text: text.slice(cursor, mark.start) });
    segments.push({ text: text.slice(mark.start, mark.end), fact: mark.fact });
    cursor = mark.end;
  }
  if (cursor < text.length) segments.push({ text: text.slice(cursor) });
  return segments;
}

/** Up to two initials for an avatar: "Ada Lovelace" -> "AL". */
export function initials(name: string | undefined): string {
  if (!name) return "";
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");
}
