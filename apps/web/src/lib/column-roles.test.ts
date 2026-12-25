import { describe, expect, it } from "vitest";
import type { SemanticModel } from "./api/client";
import { modelFromRows, roleProblem, rowProblems, rowsFromModel, sameRow, type ProfileColumn } from "./column-roles";

const col = (name: string, type: string, distinct = 10): ProfileColumn => ({
  name,
  type,
  null_ratio: 0,
  distinct_count: distinct,
});

const columns = [
  col("order_id", "text", 5000),
  col("order_date", "datetime", 365),
  col("customer_id", "text", 800),
  col("region", "categorical", 4),
  col("units", "numeric"),
  col("revenue", "numeric"),
  col("notes", "text", 3000),
];

const saved: SemanticModel = {
  time_column: "order_date",
  entity_column: "customer_id",
  metrics: [
    { column: "revenue", kind: "revenue", aggregation: "sum", label: null },
    { column: "units", kind: "volume", aggregation: "mean", label: "Units per order" },
  ],
  dimensions: ["region"],
  identifier_columns: ["order_id"],
};

describe("column roles", () => {
  it("round-trips a saved model through the editor rows", () => {
    const rows = rowsFromModel(columns, saved);
    expect(rows.notes.role).toBe("ignore");
    expect(rows.units).toEqual({ role: "metric", kind: "volume", aggregation: "mean", label: "Units per order" });
    expect(modelFromRows(columns, rows)).toEqual(saved);
  });

  it("puts the primary measure first, as the server does", () => {
    const rows = rowsFromModel(columns, saved);
    rows.units = { ...rows.units, kind: "revenue" };
    rows.revenue = { ...rows.revenue, kind: "other" };
    expect(modelFromRows(columns, rows).metrics.map((m) => m.column)).toEqual(["units", "revenue"]);
  });

  it("treats blank display names as none and ignores kind changes on non-measures", () => {
    const rows = rowsFromModel(columns, saved);
    const edited = { ...rows.units, label: "   " };
    expect(modelFromRows(columns, { ...rows, units: edited }).metrics[1].label).toBeNull();
    expect(sameRow({ ...rows.region, kind: "cost" }, rows.region)).toBe(true);
    expect(sameRow({ ...rows.units, aggregation: "sum" }, rows.units)).toBe(false);
  });

  it("refuses roles a column can't take, in plain words", () => {
    expect(roleProblem(col("region", "categorical"), "metric")).toMatch(/can't be a measure/);
    expect(roleProblem(col("revenue", "numeric"), "time")).toMatch(/isn't a date/);
    expect(roleProblem(col("notes", "text", 3000), "dimension")).toMatch(/3,000 different values/);
    expect(roleProblem(col("order_date", "datetime"), "dimension")).toMatch(/time column/);
    expect(roleProblem(col("revenue", "numeric"), "metric")).toBeNull();

    const rows = rowsFromModel(columns, saved);
    rows.units = { ...rows.units, label: "x".repeat(61) };
    expect(rowProblems(columns, rows)).toEqual(["The label for units is longer than 60 characters."]);
  });
});
