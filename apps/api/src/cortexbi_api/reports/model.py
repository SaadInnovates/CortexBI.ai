"""The report a finished analysis becomes: one view, rendered as Markdown, HTML or PDF.

Everything here is already formatted for reading (numbers, dates, percentages), so the three
renderers only lay it out and can't disagree about a value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime

from cortexbi_core.agents.narrative import Narrative
from cortexbi_core.analytics.models import AnalysisResult, MetricKind, SemanticModel

MONEY_KINDS = (MetricKind.REVENUE, MetricKind.COST, MetricKind.PROFIT)
MAX_ROWS = 8  # per table: a report is a summary; the app has the rest
MAX_FORECAST_POINTS = 6
GRAIN_WORD = {"day": "day", "week": "week", "month": "month", "quarter": "quarter", "year": "year"}


def compact(value: float, *, money: bool = False) -> str:
    """1234567 -> 1.23M, with a $ for money; the same style as the app and the narrative."""
    if not math.isfinite(value):
        return "n/a"
    sign, magnitude = ("-" if value < 0 else ""), abs(value)
    prefix = "$" if money else ""
    if magnitude >= 1e9:
        text = f"{magnitude / 1e9:.2f}B"
    elif magnitude >= 1e6:
        text = f"{magnitude / 1e6:.2f}M"
    elif magnitude >= 1e4:
        text = f"{magnitude / 1e3:.1f}K"
    elif float(magnitude).is_integer():
        text = f"{int(magnitude):,}"
    else:
        text = f"{magnitude:,.2f}"
    return f"{sign}{prefix}{text}"


def percent(value: float | None, *, signed: bool = False, fraction: bool = False) -> str:
    if value is None or not math.isfinite(value):
        return "n/a"
    shown = value * 100 if fraction else value
    return f"{shown:+.1f}%" if signed else f"{shown:.1f}%"


def period(value: date, grain: str) -> str:
    if grain == "year":
        return f"{value.year}"
    if grain == "quarter":
        return f"Q{(value.month - 1) // 3 + 1} {value.year}"
    if grain == "month":
        return value.strftime("%b %Y")
    return value.strftime("%d %b %Y").lstrip("0")


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    # Which columns hold numbers (right-aligned).
    numeric: tuple[int, ...] = ()
    note: str | None = None


@dataclass(frozen=True)
class Chart:
    title: str
    labels: tuple[str, ...]
    values: tuple[float, ...]
    money: bool = False


@dataclass(frozen=True)
class Block:
    """One titled part of the report: some paragraphs, bullets, a table and charts, in that order."""

    title: str
    paragraphs: tuple[str, ...] = ()
    bullets: tuple[str, ...] = ()
    table: Table | None = None
    charts: tuple[Chart, ...] = ()


@dataclass(frozen=True)
class Recommendation:
    priority: str
    action: str
    rationale: str


@dataclass(frozen=True)
class Report:
    dataset: str
    workspace: str
    generated_at: datetime
    analysed_at: datetime | None
    version: int | None
    rows: int
    columns: int
    link: str
    headline: str | None
    summary: str | None
    kpis: tuple[tuple[str, str], ...]
    findings: tuple[Block, ...]
    recommendations: tuple[Recommendation, ...]
    analysis: tuple[Block, ...]
    notes: tuple[str, ...]
    ai_written: bool
    reviewed: bool = False
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def filename_stem(self) -> str:
        safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in self.dataset.lower()).strip("-")
        day = (self.analysed_at or self.generated_at).strftime("%Y-%m-%d")
        return f"{safe or 'analysis'}-report-{day}"


def _money(model: SemanticModel, metric: str) -> bool:
    spec = next((m for m in model.metrics if metric in {m.column, m.display}), None)
    return spec is not None and spec.kind in MONEY_KINDS


def _kpis(result: AnalysisResult) -> tuple[tuple[str, str], ...]:
    def shown(unit: str, value: float) -> str:  # as the app's formatValue shows each unit
        if unit == "percent":
            return percent(value)
        if unit == "count":
            return f"{round(value):,}"
        return compact(value, money=unit == "currency")

    seen: dict[str, str] = {}
    for k in result.kpis:
        seen.setdefault(k.label, shown(k.unit, k.value))  # the same measure can come from two analyses
    return tuple(seen.items())[: MAX_ROWS + 4]


METHOD_WORDS = {
    "ets": "exponential smoothing",
    "damped": "damped trend",
    "seasonal": "seasonality",
    "linear": "a linear trend",
}


def method_words(method: str) -> str:
    """'ets_damped_seasonal' -> 'exponential smoothing, damped trend, seasonality'."""
    return ", ".join(METHOD_WORDS.get(part, part) for part in method.split("_") if part)


def _analysis(result: AnalysisResult) -> list[Block]:
    model, blocks = result.semantic_model, list[Block]()
    rows: tuple[tuple[str, ...], ...]

    if result.period_comparisons:
        listed: list[tuple[str, ...]] = []
        for c in result.period_comparisons[:MAX_ROWS]:
            money = _money(model, c.metric)
            listed.append(
                (
                    c.metric,
                    f"{period(c.current_period, c.grain)} vs {period(c.previous_period, c.grain)}",
                    compact(c.current_value, money=money),
                    compact(c.previous_value, money=money),
                    percent(c.delta_pct, signed=True),
                )
            )
        partial = next(
            (c.excluded_partial_period for c in result.period_comparisons if c.excluded_partial_period), None
        )
        blocks.append(
            Block(
                "Latest period",
                table=Table(
                    ("Metric", "Periods", "Latest", "Before", "Change"),
                    tuple(listed),
                    numeric=(2, 3, 4),
                    note=f"The incomplete period starting {partial:%d %b %Y} is left out."
                    if partial
                    else None,
                ),
            )
        )

    if result.trends:
        listed, charts = list[tuple[str, ...]](), list[Chart]()
        for t in result.trends[:MAX_ROWS]:
            word = GRAIN_WORD.get(t.grain, t.grain)
            verdict = "significant" if t.significant else "not significant"
            listed.append(
                (
                    t.metric,
                    t.direction,
                    percent(t.total_change_pct, signed=True),
                    f"{percent(t.change_pct_per_period, signed=True)} per {word}",
                    verdict,
                )
            )
            points = [p for p in t.points if not p.partial]
            if len(points) >= 3 and len(charts) < 2:
                charts.append(
                    Chart(
                        f"{t.metric} by {word}",
                        tuple(period(p.period, t.grain) for p in points),
                        tuple(p.value for p in points),
                        money=_money(model, t.metric),
                    )
                )
        blocks.append(
            Block(
                "Trends",
                table=Table(
                    ("Metric", "Direction", "Overall", "Typical change", "Statistically"),
                    tuple(listed),
                    numeric=(2,),
                ),
                charts=tuple(charts),
            )
        )

    for f in result.forecasts[:2]:
        money = _money(model, f.metric)
        rows = tuple(
            (
                period(p.period, f.grain),
                compact(p.value, money=money),
                f"{compact(p.lower_80, money=money)} to {compact(p.upper_80, money=money)}",
            )
            for p in f.horizon[:MAX_FORECAST_POINTS]
        )
        accuracy = (
            f" On past data it was off by {f.backtest_mape:.1f}% on average."
            if f.backtest_mape is not None
            else ""
        )
        blocks.append(
            Block(
                f"Forecast: {f.metric}",
                paragraphs=(
                    f"Projected from {f.training_points} past {GRAIN_WORD.get(f.grain, f.grain)}s "
                    f"({method_words(f.method)}).{accuracy}",
                ),
                table=Table(("Period", "Forecast", "Likely range (80%)"), rows, numeric=(1, 2)),
            )
        )

    for e in result.change_explanations[:2]:
        money = _money(model, e.metric)
        rows = tuple(
            (
                s.value,
                compact(s.previous, money=money),
                compact(s.current, money=money),
                compact(s.delta, money=money),
                percent(s.share_of_change, fraction=True),
            )
            for s in e.contributors[:MAX_ROWS]
        )
        blocks.append(
            Block(
                f"What drove the change in {e.metric}, by {e.dimension}",
                paragraphs=(
                    f"{e.metric} changed by {compact(e.total_delta, money=money)}. "
                    f"Breaking it down by {e.dimension} explains "
                    f"{percent(e.explained_share, fraction=True)} of that.",
                ),
                table=Table(
                    (e.dimension, "Before", "Latest", "Change", "Share of change"), rows, numeric=(1, 2, 3, 4)
                ),
            )
        )

    if result.concentration:
        rows = tuple(
            (
                c.dimension,
                c.top_category,
                percent(c.top_share, fraction=True),
                percent(c.top3_share, fraction=True),
                c.risk,
            )
            for c in result.concentration[:MAX_ROWS]
        )
        blocks.append(
            Block(
                "Concentration",
                paragraphs=("How much of the total depends on a few categories.",),
                table=Table(("By", "Largest", "Its share", "Top 3 share", "Risk"), rows, numeric=(2, 3)),
            )
        )

    if result.anomalies is not None and result.anomalies.anomaly_count:
        a = result.anomalies
        rows = tuple(
            (
                p.metric,
                period(p.period, "day"),
                compact(p.value, money=_money(model, p.metric)),
                compact(p.expected, money=_money(model, p.metric)),
            )
            for p in a.periods[:MAX_ROWS]
        )
        blocks.append(
            Block(
                "Unusual records",
                paragraphs=(
                    f"{a.anomaly_count:,} of {a.row_count:,} records "
                    f"({percent(a.anomaly_rate, fraction=True)}) stand out from the rest.",
                ),
                table=Table(("Metric", "Period", "Value", "Expected"), rows, numeric=(2, 3))
                if rows
                else None,
            )
        )

    if result.targets:
        rows = tuple(
            (
                t.target_name,
                compact(t.actual),
                compact(t.target),
                percent(t.variance_pct, signed=True),
                t.status.replace("_", " "),
            )
            for t in result.targets[:MAX_ROWS]
        )
        blocks.append(
            Block(
                "Targets",
                table=Table(("Target", "Actual", "Target", "Variance", "Status"), rows, numeric=(1, 2, 3)),
            )
        )

    if result.drivers is not None and result.drivers.drivers:
        d = result.drivers
        rows = tuple((m.metric, f"{m.correlation:+.2f}", m.strength) for m in d.drivers[:MAX_ROWS])
        blocks.append(
            Block(
                f"What moves with {d.outcome}",
                paragraphs=(d.note,),
                table=Table(("Metric", "Correlation", "Strength"), rows, numeric=(1,)),
            )
        )
    return blocks


def build_report(
    *,
    result: AnalysisResult,
    narrative: Narrative | None,
    dataset: str,
    workspace: str,
    link: str,
    generated_at: datetime,
    analysed_at: datetime | None,
    version: int | None,
    reviewed: bool = False,
) -> Report:
    findings = tuple(
        Block(s.title, bullets=tuple(c.text for c in s.claims))
        for s in (narrative.sections if narrative else [])
    )
    recommendations = tuple(
        Recommendation(r.priority, r.action, r.rationale)
        for r in (narrative.recommendations if narrative else [])
    )
    profile = result.profile
    notes = [
        *(narrative.caveats if narrative else []),
        *result.warnings,
        *profile.issues,
    ]
    if profile.duplicate_rows_removed:
        notes.append(f"{profile.duplicate_rows_removed:,} duplicate rows were removed before the analysis.")
    if profile.missing_cells_before:
        notes.append(f"{profile.missing_cells_before:,} empty cells were found in the data.")
    return Report(
        dataset=dataset,
        workspace=workspace,
        generated_at=generated_at,
        analysed_at=analysed_at,
        version=version,
        rows=profile.row_count,
        columns=profile.column_count,
        link=link,
        headline=narrative.headline if narrative else None,
        summary=narrative.summary if narrative else None,
        kpis=_kpis(result),
        findings=findings,
        recommendations=recommendations,
        analysis=tuple(_analysis(result)),
        notes=tuple(dict.fromkeys(n.strip() for n in notes if n.strip())),
        ai_written=narrative is not None and narrative.source == "llm",
        reviewed=reviewed,
    )
