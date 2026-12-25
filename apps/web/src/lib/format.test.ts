import { describe, expect, it } from "vitest";
import { citeSegments, formatFact, formatValue, sentence } from "./format";

describe("formatFact mirrors the API's format_value", () => {
  it.each([
    [{ id: "kpi.total.revenue", label: "Total revenue", value: 44309206.22 }, "44.31M"],
    [{ id: "x", label: "x", value: 2.5e9 }, "2.50B"],
    [{ id: "x", label: "x", value: 35363 }, "35.4K"],
    [{ id: "kpi.rows", label: "Records", value: 5000 }, "5,000"],
    [{ id: "x", label: "x", value: 1234.5 }, "1,234.50"],
    [{ id: "compare.revenue.delta_pct", label: "Revenue change", value: 24.4669 }, "24.5%"],
    [{ id: "concentration.product.top_share", label: "Top share", value: 51.94 }, "51.9%"],
    [{ id: "x", label: "x", value: Number.NaN }, "n/a"],
  ])("%o -> %s", (fact, shown) => {
    expect(formatFact(fact)).toBe(shown);
  });
});

describe("citeSegments", () => {
  const revenue = { id: "kpi.total.revenue", label: "Total revenue", value: 44309206.22 };
  const delta = { id: "compare.revenue.delta_pct", label: "Change %", value: 24.4669 };

  it("marks each cited value once, in order", () => {
    const segments = citeSegments("Revenue reached 44.31M, up 24.5% on the month.", [delta, revenue]);
    expect(segments.map((s) => [s.text, s.fact?.id])).toEqual([
      ["Revenue reached ", undefined],
      ["44.31M", "kpi.total.revenue"],
      [", up ", undefined],
      ["24.5%", "compare.revenue.delta_pct"],
      [" on the month.", undefined],
    ]);
  });

  it("does not match inside a longer number", () => {
    const small = { id: "a", label: "a", value: 4.31e6 };
    expect(citeSegments("Total 44.31M.", [small]).some((s) => s.fact)).toBe(false);
  });

  it("leaves text without citations untouched", () => {
    expect(citeSegments("No numbers here.", [revenue])).toEqual([{ text: "No numbers here." }]);
  });
});

describe("formatValue", () => {
  it("formats by unit", () => {
    expect(formatValue(44309206.22, "currency")).toBe("$44.3M");
    expect(formatValue(5000, "count")).toBe("5,000");
    expect(formatValue(0.0062, "ratio")).toBe("0.6%");
  });
});

describe("sentence", () => {
  it("adds a full stop only when the message has no closing punctuation", () => {
    expect(sentence("HTTP 404 for https://api.example.com/orders.json")).toBe("HTTP 404 for https://api.example.com/orders.json.");
    expect(sentence("The table doesn't exist. ")).toBe("The table doesn't exist.");
    expect(sentence("Is the server running?")).toBe("Is the server running?");
  });
});

describe("cell", () => {
  it("shows midnight timestamps as dates and other timestamps without the T", async () => {
    const { cell } = await import("./format");
    expect(cell("2024-01-31T00:00:00")).toBe("2024-01-31");
    expect(cell("2024-01-31 00:00:00+00:00")).toBe("2024-01-31");
    expect(cell("2024-01-31T13:05:09")).toBe("2024-01-31 13:05:09");
    expect(cell(1234.567)).toBe("1,234.57");
    expect(cell(null)).toBe("");
  });
});
