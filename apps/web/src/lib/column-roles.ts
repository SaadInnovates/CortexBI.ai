import type { SemanticModel, SemanticSuggestion } from "./api/client";

/** Column roles: converting between the editor's rows and the saved model, and checking them. */

export type ProfileColumn = {
  name: string;
  type: string;
  null_ratio: number;
  distinct_count: number;
  sample_values?: unknown[];
};

export type Suggested = SemanticSuggestion["columns"][number];
export type Role = Suggested["role"];
export type Kind = Suggested["kind"];
export type Aggregation = Suggested["aggregation"];
export type Row = {
  role: Role;
  kind: Kind;
  aggregation: Aggregation;
  label: string;
};
export type Rows = Record<string, Row>;

export const ROLES: { value: Role; label: string; help: string }[] = [
  {
    value: "time",
    label: "Time",
    help: "When each record happened. Trends and forecasts follow it.",
  },
  { value: "metric", label: "Measure", help: "A number to add up or average." },
  {
    value: "dimension",
    label: "Category",
    help: "A group to break results down by.",
  },
  {
    value: "entity",
    label: "Customer",
    help: "Who each record is about. Used for customer segments.",
  },
  {
    value: "identifier",
    label: "Identifier",
    help: "A unique reference, like an order number. Not analysed.",
  },
  { value: "ignore", label: "Not used", help: "Left out of the analysis." },
];
export const KINDS: { value: Kind; label: string }[] = [
  { value: "revenue", label: "Revenue" },
  { value: "cost", label: "Cost" },
  { value: "profit", label: "Profit" },
  { value: "volume", label: "Volume" },
  { value: "other", label: "Other" },
];
const KIND_ORDER = KINDS.map((k) => k.value); // the primary measure comes first, as on the server
/** Roles only one column can have. */
export const SINGLE_ROLES: ReadonlySet<Role> = new Set<Role>([
  "time",
  "entity",
]);
export const MAX_CATEGORY_VALUES = 200; // mirrors the server's limit
export const MAX_LABEL = 60;

export function rowsFromModel(
  columns: ProfileColumn[],
  model: SemanticModel | null | undefined,
): Rows {
  const rows: Rows = {};
  for (const { name } of columns) {
    const metric = model?.metrics?.find((m) => m.column === name);
    let role: Role = "ignore";
    if (model?.time_column === name) role = "time";
    else if (metric) role = "metric";
    else if (model?.dimensions?.includes(name)) role = "dimension";
    else if (model?.entity_column === name) role = "entity";
    else if (model?.identifier_columns?.includes(name)) role = "identifier";
    rows[name] = {
      role,
      kind: metric?.kind ?? "other",
      aggregation: metric?.aggregation ?? "sum",
      label: metric?.label ?? "",
    };
  }
  return rows;
}

export function modelFromRows(
  columns: ProfileColumn[],
  rows: Rows,
): SemanticModel {
  const having = (role: Role) =>
    columns.map((c) => c.name).filter((name) => rows[name]?.role === role);
  const metrics = having("metric")
    .map((column) => {
      const { kind, aggregation, label } = rows[column];
      return { column, kind, aggregation, label: label.trim() || null };
    })
    .sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind));
  return {
    time_column: having("time")[0] ?? null,
    entity_column: having("entity")[0] ?? null,
    metrics,
    dimensions: having("dimension"),
    identifier_columns: having("identifier"),
  };
}

/** Why a column can't take a role, in the same words the server uses; null when it can. */
export function roleProblem(column: ProfileColumn, role: Role): string | null {
  if (role === "metric" && column.type !== "numeric")
    return `${column.name} holds ${column.type} values, so it can't be a measure (measures are numbers).`;
  if (role === "time" && column.type !== "datetime")
    return `${column.name} isn't a date column.`;
  if (role === "dimension" && column.type === "datetime")
    return `${column.name} is a date: use it as the time column rather than a category.`;
  if (role === "dimension" && column.distinct_count > MAX_CATEGORY_VALUES)
    return `${column.name} has ${column.distinct_count.toLocaleString("en-US")} different values, too many to group by.`;
  return null;
}

export function rowProblems(columns: ProfileColumn[], rows: Rows): string[] {
  const problems: string[] = [];
  for (const column of columns) {
    const row = rows[column.name];
    const problem = roleProblem(column, row.role);
    if (problem) problems.push(problem);
    if (row.role === "metric" && row.label.trim().length > MAX_LABEL)
      problems.push(
        `The label for ${column.name} is longer than ${MAX_LABEL} characters.`,
      );
  }
  return problems;
}

export const sameRow = (a: Row, b: Row) =>
  a.role === b.role &&
  (a.role !== "metric" ||
    (a.kind === b.kind &&
      a.aggregation === b.aggregation &&
      a.label.trim() === b.label.trim()));
