"""Evaluate the chat agent and the narrative writer.

    uv run python -m cortexbi_core.evals --provider oracle      # free: validates the harness
    uv run python -m cortexbi_core.evals --provider groq        # real run against Groq (costs money)
    uv run python -m cortexbi_core.evals --provider anthropic   # or against Claude

Reports accuracy by kind, latency (p50/p95), tokens and cost, the narrative
grounding pass rate, and every failure with the agent's answer and SQL. A
JSON report is written to ``evals/results/``.

``--min-accuracy 0.9`` and ``--require-grounded`` make the run exit with status 1 when the
agents fall short, for scheduled CI runs. With ``LANGSMITH_API_KEY`` set, every question is
traced to LangSmith (project ``LANGSMITH_PROJECT``, default ``cortexbi-evals``) with the full
prompts and answers; the eval data is synthetic.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import statistics
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langsmith import tracing_context

from ..agents.chat import Answerer, ChatAgent
from ..agents.fake import Request, ScriptedProvider
from ..agents.llm import LLMProvider, ToolCall, Usage
from ..agents.narrative import write_narrative
from ..agents.sql import Sandbox
from ..agents.team import TeamAgent
from ..agents.tracing import configure_langsmith, flush_langsmith
from ..analytics import analyze
from ..analytics.profiling import prepare
from ..analytics.semantics import infer_semantic_model
from ..datasets.synthetic import ALL_GENERATORS
from .golden import GOLDEN, Golden

NUMBER = re.compile(
    r"[-+]?\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%|[KMB]\b|k\b|million\b|billion\b|thousand\b)?"
)
SCALE = {"K": 1e3, "k": 1e3, "thousand": 1e3, "M": 1e6, "million": 1e6, "B": 1e9, "billion": 1e9}
REFUSAL = re.compile(
    r"\b(not (?:available|included|present|contain|in the|possible|able)|doesn't (?:contain|include|have)|"
    r"does not (?:contain|include|have)|cannot|can't|no (?:data|column|information|field)|unable|isn't)\b",
    re.IGNORECASE,
)


def numbers_in(text: str) -> list[float]:
    values = []
    for match in NUMBER.finditer(text):
        value = float(match.group(1).replace(",", "") + (match.group(2) or ""))
        values.append(value * SCALE.get(match.group(3) or "", 1.0))
    return values


def number_matches(expected: float, text: str, tolerance: float) -> bool:
    """True if the answer states the value, allowing rounding to what was written (e.g. 44.3M)."""
    for written in numbers_in(text):
        if math.isclose(written, expected, rel_tol=tolerance) or math.isclose(written, expected, abs_tol=0.5):
            return True
    return False


@dataclass
class CaseResult:
    id: str
    kind: str
    passed: bool
    expected: Any
    answer: str
    sql: list[str]
    seconds: float
    usage: dict[str, Any]
    note: str = ""


@dataclass
class Report:
    provider: str
    model: str
    started_at: str
    cases: list[CaseResult] = field(default_factory=list)
    narratives: list[dict[str, Any]] = field(default_factory=list)
    mode: str = "single"

    def summary(self) -> dict[str, Any]:
        by_kind: dict[str, list[bool]] = {}
        for case in self.cases:
            by_kind.setdefault(case.kind, []).append(case.passed)
        seconds = sorted(c.seconds for c in self.cases) or [0.0]
        total = sum(
            (Usage(**{k: v for k, v in c.usage.items() if k in Usage.__slots__}) for c in self.cases), Usage()
        )
        narrative_cost = sum(n["usage"]["cost_usd"] for n in self.narratives)
        grounded = sum(n["source"] == "llm" for n in self.narratives)
        return {
            "accuracy": round(sum(c.passed for c in self.cases) / max(len(self.cases), 1), 3),
            "by_kind": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by_kind.items())},
            "latency_p50_s": round(statistics.median(seconds), 2),
            "latency_p95_s": round(seconds[min(len(seconds) - 1, math.ceil(0.95 * len(seconds)) - 1)], 2),
            "chat_cost_usd": round(total.cost_usd, 4),
            "chat_tokens": {
                "input": total.input_tokens,
                "output": total.output_tokens,
                "cache_read": total.cache_read_tokens,
            },
            "narrative_grounded": f"{grounded}/{len(self.narratives)}",
            "narrative_cost_usd": round(narrative_cost, 4),
        }


def _expected(sandbox: Sandbox, golden: Golden) -> Any:
    if golden.kind == "refuse":
        return None
    rows = sandbox.run(golden.reference_sql).rows
    return rows[0][0] if rows else None


def score(golden: Golden, expected: Any, answer: str) -> tuple[bool, str]:
    if golden.kind == "number":
        ok = expected is not None and number_matches(float(expected), answer, golden.tolerance)
        return ok, "" if ok else f"expected about {float(expected):,.4g}"
    if golden.kind == "label":
        ok = str(expected).lower() in answer.lower()
        return ok, "" if ok else f"expected {expected!r}"
    refused = bool(REFUSAL.search(answer))
    return refused, "" if refused else "did not say the data cannot answer this"


def oracle_provider(goldens: Sequence[Golden], expected: dict[str, Any]) -> ScriptedProvider:
    """Answers perfectly via the real tool loop; proves the harness can score a 100% run."""
    script: list[Any] = []
    for golden in goldens:
        if golden.kind == "refuse":
            script.append("The dataset does not contain that information, so I cannot answer it.")
            continue
        script.append(
            [ToolCall(f"call_{golden.id}", "run_sql", {"sql": golden.reference_sql, "purpose": golden.id})]
        )
        value = expected[golden.id]

        def reply(_: Request, value: Any = value) -> str:
            return f"The answer is {value:.6f}." if isinstance(value, float) else f"The answer is {value}."

        script.append(reply)
    return ScriptedProvider(script, name="oracle", model="oracle")


def _sandboxes(names: set[str]) -> dict[str, tuple[Sandbox, Any]]:
    built = {}
    for name in sorted(names):
        frame, profile = prepare(ALL_GENERATORS[name]().frame)  # same processing as production ingest
        built[name] = (Sandbox.from_frame(frame), (frame, profile))
    return built


async def run_evals(
    provider_name: str,
    *,
    model: str | None = None,
    only: str | None = None,
    limit: int | None = None,
    narratives: bool = True,
    mode: str = "single",
) -> Report:
    if provider_name == "oracle":
        mode = "single"  # the oracle script follows the single agent's call order
    goldens = [g for g in GOLDEN if only is None or g.dataset == only or g.id.startswith(only)][:limit]
    data = _sandboxes({g.dataset for g in goldens})
    expected = {g.id: _expected(data[g.dataset][0], g) for g in goldens}

    provider: LLMProvider
    if provider_name == "oracle":
        provider = oracle_provider(goldens, expected)
    elif provider_name == "groq":
        from ..agents.groq_provider import DEFAULT_MODEL, GroqProvider  # noqa: PLC0415 - real runs only

        # The plan's per-model limit, as in the app (free plan: 8000); unset or 0: no cap.
        tpm = int(os.environ.get("GROQ_TOKENS_PER_MINUTE") or 0)
        provider = GroqProvider(model or DEFAULT_MODEL, tokens_per_minute=tpm or None)
    else:
        from ..agents.claude import DEFAULT_MODEL as CLAUDE_MODEL  # noqa: PLC0415
        from ..agents.claude import ClaudeProvider  # noqa: PLC0415

        provider = ClaudeProvider(model or CLAUDE_MODEL)

    report = Report(provider.name, provider.model, datetime.now(UTC).isoformat(timespec="seconds"), mode=mode)
    agent_class = TeamAgent if mode == "team" else ChatAgent

    async def ignore(_kind: str, _payload: dict[str, Any]) -> None:
        return None

    for golden in goldens:
        sandbox, (frame, profile) = data[golden.dataset]
        agent: Answerer = agent_class(
            provider, sandbox, semantic_model=infer_semantic_model(frame, profile), row_count=len(frame)
        )
        started = time.perf_counter()
        with tracing_context(metadata={"golden": golden.id, "dataset": golden.dataset, "kind": golden.kind}):
            outcome = await agent.answer([], golden.question, ignore)
        seconds = time.perf_counter() - started
        passed, note = score(golden, expected[golden.id], outcome.answer)
        report.cases.append(
            CaseResult(
                golden.id,
                golden.kind,
                passed,
                expected[golden.id],
                outcome.answer,
                [q["sql"] for q in outcome.artifacts.queries],
                round(seconds, 2),
                outcome.usage.as_dict(),
                note,
            )
        )
        print(f"{'PASS' if passed else 'FAIL'} {golden.id:28} {seconds:5.1f}s  {note}")

    if narratives and provider_name != "oracle":
        for name, (_sandbox, (frame, _profile)) in data.items():
            result = await asyncio.to_thread(analyze, frame)
            with tracing_context(metadata={"dataset": name}):
                written = await write_narrative(provider, result)
            report.narratives.append(
                {
                    "dataset": name,
                    "source": written.narrative.source,
                    "attempts": written.attempts,
                    "violations": written.narrative.grounding_violations,
                    "usage": written.usage.as_dict(),
                    "headline": written.narrative.headline,
                }
            )
            print(f"NARRATIVE {name:20} {written.narrative.source} after {written.attempts} attempt(s)")
    return report


def shortfalls(summary: dict[str, Any], *, min_accuracy: float | None, require_grounded: bool) -> list[str]:
    """Why a run falls short of the bar, if it does."""
    problems = []
    if min_accuracy is not None and summary["accuracy"] < min_accuracy:
        problems.append(f"accuracy {summary['accuracy']:.1%} is below {min_accuracy:.0%}")
    grounded, written = (int(n) for n in summary["narrative_grounded"].split("/"))
    if require_grounded and grounded < written:
        problems.append(f"only {grounded} of {written} summaries passed the grounding check")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--provider", choices=["oracle", "groq", "anthropic"], default="oracle")
    parser.add_argument("--model", default=None)
    parser.add_argument("--only", default=None, help="dataset name or question id prefix")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--no-narratives", action="store_true")
    parser.add_argument("--mode", choices=["single", "team"], default="single", help="chat agent to evaluate")
    parser.add_argument("--out", type=Path, default=Path("evals/results"))
    parser.add_argument("--min-accuracy", type=float, default=None, help="exit 1 below this, e.g. 0.9")
    parser.add_argument("--require-grounded", action="store_true", help="exit 1 if a summary fails grounding")
    args = parser.parse_args(argv)

    configure_langsmith(
        api_key=os.environ.get("LANGSMITH_API_KEY"),
        project=os.environ.get("LANGSMITH_PROJECT", "cortexbi-evals"),
        endpoint=os.environ.get("LANGSMITH_ENDPOINT"),
        log_content=True,  # synthetic data only
    )
    try:
        with tracing_context(tags=["eval", args.provider, args.mode]):
            report = asyncio.run(
                run_evals(
                    args.provider,
                    model=args.model,
                    only=args.only,
                    limit=args.limit,
                    narratives=not args.no_narratives,
                    mode=args.mode,
                )
            )
    finally:
        flush_langsmith()
    summary = report.summary()
    print(json.dumps(summary, indent=2))
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{report.provider}-{report.mode}-{report.started_at.replace(':', '')}.json"
    path.write_text(json.dumps({"summary": summary, **asdict(report)}, indent=2, default=str))
    print(f"report: {path}")
    problems = shortfalls(summary, min_accuracy=args.min_accuracy, require_grounded=args.require_grounded)
    for problem in problems:
        print(f"FAILED: {problem}")
    return 1 if problems else 0
