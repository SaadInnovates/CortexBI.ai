"""Grounded executive narrative over an :class:`AnalysisResult`.

The model never types a number it was not given. It writes numbers as
``{fact:<id>}`` placeholders, which are rendered from the fact registry, and
it must cite facts for every claim and recommendation. :func:`check_grounding`
then rejects:

* citations or placeholders that reference unknown fact IDs,
* claims and recommendations that cite nothing,
* any *literal* number in the text that is not a cited fact's value (at the
  precision written) and not part of a cited fact's label (dates, periods).

One revision is requested with the violations as feedback; if it still fails,
or the provider errors, a deterministic template narrative is used instead,
so a run always ends with a correct summary.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..analytics.models import AnalysisResult, Fact
from .llm import Effort, LLMError, LLMProvider, Turn, Usage
from .tracing import agent_run

PLACEHOLDER = re.compile(r"\{fact:([A-Za-z0-9_.\-]+)\}")
NUMBER = re.compile(r"(?<![\w.])[-+]?\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%|[KMB]\b|k\b|bn\b)?")
MAX_FACTS_IN_PROMPT = 96
# Per kind of fact (the id's first segment). Forecasts alone emit ~30 facts; without a cap they crowd out
# everything else and the prompt eats the reply's share of a per-minute token limit.
MAX_FACTS_PER_KIND = 8
PROVIDER_ERROR = "provider error: "
RETRYABLE_PROVIDER_ERRORS = ("json_validate_failed",)  # the model's JSON was cut off or malformed
# Measured on gpt-oss-120b (2026-12-23): "high" spent 9.5k-25k output tokens per summary, mostly hidden
# reasoning, and once failed to produce JSON at all; "low" used ~3.5k and passed the grounding check.
NARRATIVE_EFFORT: Effort = "low"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Claim(_Strict):
    text: str
    fact_ids: list[str] = Field(default_factory=list)


class Section(_Strict):
    title: str
    claims: list[Claim]


class Recommendation(_Strict):
    action: str
    rationale: str
    priority: Literal["high", "medium", "low"]
    fact_ids: list[str] = Field(default_factory=list)


class ReviewSignal(_Strict):
    confidence: Literal["high", "medium", "low"]
    needs_human_review: bool
    reason: str


class NarrativeDraft(_Strict):
    """What the model returns (placeholders unrendered)."""

    headline: str
    summary: str
    sections: list[Section]
    recommendations: list[Recommendation]
    caveats: list[str]
    review: ReviewSignal


class Narrative(_Strict):
    """What the API stores: rendered text plus provenance."""

    headline: str
    summary: str
    sections: list[Section]
    recommendations: list[Recommendation]
    caveats: list[str]
    review: ReviewSignal
    source: Literal["llm", "template"]
    grounding_violations: list[str] = Field(default_factory=list)
    model: str | None = None


def _schema() -> dict[str, Any]:
    """JSON schema for structured output: every object closed, every field required."""

    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    string = {"type": "string"}
    ids = {"type": "array", "items": string}
    claim = obj({"text": string, "fact_ids": ids})
    return obj(
        {
            "headline": string,
            "summary": string,
            "sections": {
                "type": "array",
                "items": obj({"title": string, "claims": {"type": "array", "items": claim}}),
            },
            "recommendations": {
                "type": "array",
                "items": obj(
                    {
                        "action": string,
                        "rationale": string,
                        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                        "fact_ids": ids,
                    }
                ),
            },
            "caveats": {"type": "array", "items": string},
            "review": obj(
                {
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "needs_human_review": {"type": "boolean"},
                    "reason": string,
                }
            ),
        }
    )


NARRATIVE_SCHEMA = _schema()

SYSTEM_PROMPT = """You are the analyst who writes the executive summary for a business dataset.
You receive a registry of computed facts. Every fact has an ID, a label and an exact value.
The analytics are already done and correct; your job is to explain what matters and what to do.

Rules for numbers (these are checked automatically, and violations are rejected):
- Never type a number yourself. Write {fact:<id>} wherever a number belongs; it is replaced with the
  exact, formatted value. Example: "Revenue grew {fact:compare.revenue.delta_pct} month over month."
- Every claim and every recommendation must list the IDs of the facts it relies on in fact_ids.
- Only cite IDs that appear in the registry. Dates and periods may be written as they appear in labels.
- Describe a change by the period its label states: "vs previous month" is month-over-month, "over the
  horizon" is the change across the whole history. Never call one the other.
- Correlation is not causation: describe drivers as associations unless the facts show more.

Write for a busy operator: a one-line headline, a short summary, two to five sections of concrete
claims, and two to five prioritised recommendations. Put data-quality concerns in caveats.
In review, set needs_human_review to true when findings are surprising, conflicting, or rest on
weak evidence (for example a short history or a high forecast error), and say why."""


# --------------------------------------------------------------------------- rendering


# Fact units, from the stable fact-ID conventions of the analytics layer (not from labels: a label
# such as "95% lower bound" names an interval, not a percentage).
PERCENT_IDS = ("_pct", "mape")  # already in percent: 24.47 means 24.47%
FRACTION_IDS = ("share", "share_of_change", ".rate", "_rate")  # 0-1: 0.519 means 51.9%


def unit_of(fact: Fact) -> Literal["percent", "fraction", "number"]:
    if fact.id.endswith(PERCENT_IDS):
        return "percent"
    if fact.id.endswith(FRACTION_IDS):
        return "fraction"
    return "number"


def format_value(fact: Fact) -> str:  # noqa: PLR0911 - one return per display format
    value = fact.value
    if not math.isfinite(value):
        return "n/a"
    unit = unit_of(fact)
    if unit == "percent":
        return f"{value:.1f}%"
    if unit == "fraction":
        return f"{value * 100:.1f}%"
    magnitude = abs(value)
    if magnitude >= 1e9:
        return f"{value / 1e9:.2f}B"
    if magnitude >= 1e6:
        return f"{value / 1e6:.2f}M"
    if magnitude >= 1e4:
        return f"{value / 1e3:.1f}K"
    if float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}"


_RENDERABLE = re.compile(PLACEHOLDER.pattern + r"(\s?%)?")


def render(text: str, facts: Mapping[str, Fact]) -> str:
    def one(m: re.Match[str]) -> str:
        if m.group(1) not in facts:
            return m.group(0)
        shown, typed_pct = format_value(facts[m.group(1)]), m.group(2) or ""
        # Models often write "{fact:x}%"; the value already carries its unit, so don't double it.
        return shown if shown.endswith("%") else shown + typed_pct

    return _RENDERABLE.sub(one, text)


# --------------------------------------------------------------------------- grounding


def _literal_numbers(text: str) -> Iterable[tuple[str, float, str | None, int]]:
    for match in NUMBER.finditer(PLACEHOLDER.sub(" ", text)):
        integer, fraction, suffix = match.group(1), match.group(2), match.group(3)
        value = float(integer.replace(",", "") + (fraction or ""))
        decimals = len(fraction) - 1 if fraction else 0
        yield match.group(0).strip(), value, suffix, decimals


_SCALE = {"K": 1e3, "k": 1e3, "M": 1e6, "B": 1e9, "bn": 1e9}


def _matches(value: float, suffix: str | None, decimals: int, fact: Fact) -> bool:
    candidates = [fact.value, abs(fact.value)]
    if suffix == "%" and unit_of(fact) == "fraction":  # "51.9%" written for a share stored as 0.519
        candidates += [fact.value * 100, abs(fact.value) * 100]
    scale = _SCALE.get(suffix or "", 1.0)
    written = value * scale
    tolerance = 0.5 * 10 ** (-decimals) * scale  # half a unit in the last written place
    return any(abs(written - c) <= tolerance + 1e-9 for c in candidates)


def _label_numbers(facts: Iterable[Fact]) -> set[str]:
    numbers: set[str] = set()
    for fact in facts:
        numbers.update(re.findall(r"\d+", fact.label))
    return numbers


DATE_TOKEN = re.compile(r"\b(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?\b")


def _date_numbers(facts: Iterable[Fact]) -> set[str]:
    """Year/month/day tokens from dates in any fact label: periods are not measurements."""
    numbers: set[str] = set()
    for fact in facts:
        for match in DATE_TOKEN.finditer(fact.label):
            numbers.update(part for part in match.groups() if part)
    return numbers


def _check_one(
    text: str, cited: list[str], facts: Mapping[str, Fact], where: str, dates: set[str]
) -> list[str]:
    problems = []
    placeholder_ids = PLACEHOLDER.findall(text)
    all_ids = [*cited, *placeholder_ids]
    unknown = sorted({i for i in all_ids if i not in facts})
    if unknown:
        problems.append(f"{where}: unknown fact IDs {unknown}")
    known = [facts[i] for i in all_ids if i in facts]
    label_numbers = _label_numbers(known)
    for raw, value, suffix, decimals in _literal_numbers(text):
        digits = re.sub(r"\D", "", raw)
        if (
            digits in label_numbers
            or digits in dates
            or any(_matches(value, suffix, decimals, f) for f in known)
        ):
            continue
        problems.append(
            f"{where}: literal number {raw!r} is not a cited fact; use a {{fact:<id>}} placeholder"
        )
    return problems


# The period a change covers, as written next to a number and as stated in the fact's label.
_GRAINS = "day|week|month|quarter|year"
_ABBREVIATIONS = {"dod": "day", "wow": "week", "mom": "month", "qoq": "quarter", "yoy": "year"}
_PERIOD_OVER_PERIOD = re.compile(
    rf"\b(?:({_GRAINS})[- ]over[- ](?:{_GRAINS})|(DoD|WoW|MoM|QoQ|YoY)"
    rf"|(?:vs\.?|versus|from|over) (?:the )?(?:previous|prior|last) ({_GRAINS}))\b",
    re.IGNORECASE,
)
_WHOLE_PERIOD = re.compile(
    r"\b(?:over the (?:whole |full |entire )?(?:period|horizon)|overall|since the start)\b", re.IGNORECASE
)
# Punctuation ends a clause only before a space: "{fact:trend.revenue.x}" and "24.5" hold dots too.
_CLAUSE = re.compile(r"[.;:,](?=\s|$)|\b(?:and|while|but|whereas)\b", re.IGNORECASE)


def _fact_period(fact: Fact) -> str | None:
    """'horizon' for a change over the whole history, a grain for a change vs the previous one."""
    label = fact.label.lower()
    if "over the horizon" in label:
        return "horizon"
    previous = re.search(rf"vs\.? previous ({_GRAINS})", label)
    return previous.group(1) if previous else None


def _period_problems(text: str, facts: Mapping[str, Fact], where: str) -> list[str]:
    """A real number described as the wrong period ("26.7% month-over-month" for a whole-period change)."""
    problems = []
    for clause in _CLAUSE.split(text):
        written = [
            (m.group(0), (m.group(1) or _ABBREVIATIONS.get((m.group(2) or "").lower()) or m.group(3)).lower())
            for m in _PERIOD_OVER_PERIOD.finditer(clause)
        ]
        whole = _WHOLE_PERIOD.search(clause)
        for fact_id in PLACEHOLDER.findall(clause):
            fact = facts.get(fact_id)
            period = _fact_period(fact) if fact else None
            if fact is None or period is None:
                continue
            for phrase, grain in written:
                if period == "horizon" or grain != period:
                    problems.append(
                        f"{where}: {{fact:{fact_id}}} is the {fact.label!r}, but the text calls it {phrase!r}"
                    )
            if whole and period != "horizon":
                phrase = whole.group(0)
                problems.append(
                    f"{where}: {{fact:{fact_id}}} is the {fact.label!r}, but the text calls it {phrase!r}"
                )
    return problems


def check_grounding(draft: NarrativeDraft, facts: Mapping[str, Fact]) -> list[str]:
    dates = _date_numbers(facts.values())

    def _check_text(text: str, cited: list[str], facts: Mapping[str, Fact], where: str) -> list[str]:
        return _check_one(text, cited, facts, where, dates) + _period_problems(text, facts, where)

    problems: list[str] = []
    problems += _check_text(draft.headline, [], facts, "headline")
    problems += _check_text(draft.summary, [], facts, "summary")
    for s, section in enumerate(draft.sections):
        for c, claim in enumerate(section.claims):
            where = f"sections[{s}].claims[{c}]"
            if not claim.fact_ids and not PLACEHOLDER.search(claim.text):
                problems.append(f"{where}: cites no facts")
            problems += _check_text(claim.text, claim.fact_ids, facts, where)
    for r, rec in enumerate(draft.recommendations):
        where = f"recommendations[{r}]"
        if not rec.fact_ids:
            problems.append(f"{where}: cites no facts")
        problems += _check_text(f"{rec.action} {rec.rationale}", rec.fact_ids, facts, where)
    for k, caveat in enumerate(draft.caveats):
        problems += _check_text(caveat, [], facts, f"caveats[{k}]")
    return problems


def _rendered(draft: NarrativeDraft, facts: Mapping[str, Fact], model: str) -> Narrative:
    def claims(section: Section) -> list[Claim]:
        return [
            Claim(text=render(c.text, facts), fact_ids=sorted({*c.fact_ids, *PLACEHOLDER.findall(c.text)}))
            for c in section.claims
        ]

    return Narrative(
        headline=render(draft.headline, facts),
        summary=render(draft.summary, facts),
        sections=[Section(title=s.title, claims=claims(s)) for s in draft.sections],
        recommendations=[
            r.model_copy(update={"action": render(r.action, facts), "rationale": render(r.rationale, facts)})
            for r in draft.recommendations
        ],
        caveats=[render(c, facts) for c in draft.caveats],
        review=draft.review,
        source="llm",
        model=model,
    )


# --------------------------------------------------------------------------- template fallback


def template_narrative(result: AnalysisResult, violations: list[str] | None = None) -> Narrative:
    """Deterministic, always-correct narrative from the computed results alone."""
    facts = {f.id: f for f in result.facts}

    def claim(text: str, *ids: str) -> Claim | None:
        if not all(i in facts for i in ids):
            return None
        return Claim(text=render(text, facts), fact_ids=list(ids))

    overview = [
        claim("The dataset has {fact:kpi.rows} records.", "kpi.rows"),
        *(
            claim(f"{k.label} is {{fact:{fid}}}.", fid)
            for k in result.kpis[:4]
            if (fid := k.id) in facts and fid != "kpi.rows"
        ),
    ]
    sections = [Section(title="Overview", claims=[c for c in overview if c])]

    change = []
    for comparison in result.period_comparisons[:3]:
        base = f"compare.{comparison.metric}"
        found = claim(
            f"{comparison.metric} changed by {{fact:{base}.delta_pct}} versus the previous period.",
            f"{base}.delta_pct",
        )
        if found:
            change.append(found)
    if change:
        sections.append(Section(title="Recent change", claims=change))

    if result.anomalies and result.anomalies.anomaly_count:
        found = claim("{fact:anomalies.count} unusual records were flagged for review.", "anomalies.count")
        if found:
            sections.append(Section(title="Anomalies", claims=[found]))

    recommendations = []
    if "anomalies.count" in facts and facts["anomalies.count"].value > 0:
        recommendations.append(
            Recommendation(
                action="Review the flagged anomalies before acting on totals.",
                rationale="Unusual records can distort period comparisons.",
                priority="high",
                fact_ids=["anomalies.count"],
            )
        )
    first = next((f.id for f in result.facts), None)
    if first:
        recommendations.append(
            Recommendation(
                action="Track the headline KPIs weekly.",
                rationale="A regular cadence surfaces changes early.",
                priority="medium",
                fact_ids=[first],
            )
        )

    headline = sections[0].claims[0].text if sections[0].claims else "Analysis complete."
    return Narrative(
        headline=headline,
        summary="Automatically generated summary of the computed results.",
        sections=sections,
        recommendations=recommendations,
        caveats=list(result.warnings),
        review=ReviewSignal(
            confidence="medium",
            needs_human_review=bool(violations),
            reason="The AI narrative failed its grounding check; this summary was generated from the numbers."
            if violations
            else "Template summary.",
        ),
        source="template",
        grounding_violations=violations or [],
    )


# --------------------------------------------------------------------------- writer


def prompt_facts(result: AnalysisResult) -> list[Fact]:
    """The facts shown to the model: every kind represented, none dominating, original order kept.

    Grounding still checks against *all* facts, so a narrative can never cite a number that wasn't computed.
    """
    seen: dict[str, int] = {}
    chosen = []
    for fact in result.facts:
        kind = fact.id.split(".", 1)[0]
        if seen.get(kind, 0) < MAX_FACTS_PER_KIND:
            seen[kind] = seen.get(kind, 0) + 1
            chosen.append(fact)
    return chosen[:MAX_FACTS_IN_PROMPT]


def facts_prompt(result: AnalysisResult) -> str:
    model = result.semantic_model
    lines = [
        "Dataset semantics:",
        f"- time column: {model.time_column or 'none'}; entity: {model.entity_column or 'none'}",
        f"- metrics: {', '.join(m.column for m in model.metrics) or 'none'}",
        f"- dimensions: {', '.join(model.dimensions) or 'none'}",
        "",
        "Fact registry (id | label | value):",
    ]
    lines += [f"{f.id} | {f.label} | {f.value:.6g}" for f in prompt_facts(result)]
    if result.warnings:
        lines += ["", "Data warnings:", *(f"- {w}" for w in result.warnings)]
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class NarrativeOutcome:
    narrative: Narrative
    usage: Usage
    attempts: int


@agent_run("analysis summary")
async def write_narrative(
    provider: LLMProvider,
    result: AnalysisResult,
    *,
    feedback: str | None = None,
    effort: Effort = NARRATIVE_EFFORT,
) -> NarrativeOutcome:
    facts = {f.id: f for f in result.facts}
    if not facts:
        return NarrativeOutcome(template_narrative(result), Usage(), 0)

    # The fact registry is the stable, cacheable prefix; per-run instructions go in the user turn.
    system = f"{SYSTEM_PROMPT}\n\n{facts_prompt(result)}"
    ask = "Write the executive narrative as JSON matching the schema."
    if feedback:
        ask += f"\n\nA reviewer asked for these changes; address them:\n{feedback}"
    turns: list[Turn] = [Turn(role="user", text=ask)]
    usage = Usage()
    violations: list[str] = []

    for attempt in (1, 2):
        try:
            response = await provider.complete(
                system=system, turns=turns, output_schema=NARRATIVE_SCHEMA, effort=effort, max_tokens=32_000
            )
        except LLMError as error:
            violations = [f"{PROVIDER_ERROR}{error}"]
            if attempt == 1 and any(code in str(error) for code in RETRYABLE_PROVIDER_ERRORS):
                continue  # a cut-off reply usually succeeds on a second try; same request
            return NarrativeOutcome(template_narrative(result, violations), usage, attempt)
        usage = usage + response.usage
        try:
            draft = NarrativeDraft.model_validate(json.loads(response.text))
        except (json.JSONDecodeError, ValidationError) as error:
            violations = [f"output did not match the schema: {str(error).splitlines()[0]}"]
        else:
            violations = check_grounding(draft, facts)
            if not violations:
                return NarrativeOutcome(_rendered(draft, facts, response.model), usage, attempt)
        turns += [
            response.turn,
            Turn(
                role="user",
                text="The narrative failed validation. Fix every issue and return the full JSON again:\n- "
                + "\n- ".join(violations[:20]),
            ),
        ]
    return NarrativeOutcome(template_narrative(result, violations), usage, 2)
