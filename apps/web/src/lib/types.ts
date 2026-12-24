// Shapes of the analysis result stored on a run (the API returns it as free-form JSON).
import type { Fact } from "./format";

export type Kpi = { id: string; label: string; value: number; unit?: string };
export type Point = { period: string; value: number; partial?: boolean };
export type Trend = {
  metric: string;
  grain: string;
  points: Point[];
  total_change_pct: number;
  direction: string;
  significant: boolean;
};
export type Forecast = {
  metric: string;
  grain: string;
  method: string;
  horizon: { period: string; value: number; lower_80: number; upper_80: number }[];
  backtest_mape: number | null;
};
export type Comparison = {
  metric: string;
  current_period: string;
  previous_period: string;
  current_value: number;
  previous_value: number;
  delta: number;
  delta_pct: number | null;
};
export type Explanation = {
  metric: string;
  total_delta: number;
  dimension: string;
  explained_share: number;
  contributors: { value: string; previous: number; current: number; delta: number; share_of_change: number }[];
};
export type AnomalyRow = {
  row_index: number;
  score: number;
  contributions: { feature: string; robust_z: number }[];
  values: Record<string, unknown>;
};
export type Concentration = {
  dimension: string;
  metric: string;
  top_category: string;
  top_share: number;
  risk: string;
};
export type Driver = { metric: string; correlation: number; ci_low: number; ci_high: number; strength: string };

export type Claim = { text: string; fact_ids: string[] };
export type Narrative = {
  headline: string;
  summary: string;
  sections: { title: string; claims: Claim[] }[];
  recommendations: { action: string; rationale: string; priority: string; fact_ids: string[] }[];
  caveats: string[];
  review: { confidence: string; needs_human_review: boolean; reason: string };
  source: "llm" | "template";
  grounding_violations: string[];
  model: string | null;
};

export type AnalysisResult = {
  kpis: Kpi[];
  trends: Trend[];
  period_comparisons: Comparison[];
  forecasts: Forecast[];
  concentration: Concentration[];
  anomalies: { anomaly_count: number; anomaly_rate: number; row_count: number; rows: AnomalyRow[] } | null;
  change_explanations: Explanation[];
  drivers: { outcome: string; drivers: Driver[]; note: string } | null;
  facts: Fact[];
  narrative?: Narrative;
};

export type RunEvent = { seq: number; type: string; message: string; data: Record<string, unknown>; at: string };
