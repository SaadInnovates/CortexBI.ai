"""The tool-use loop every agent runs: ask the model, run its tool calls, repeat.

Written by hand rather than with a framework runner because each step is also
a UI event (text deltas, SQL, results, charts, delegations), and because the
same loop must work with every :class:`LLMProvider`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from .llm import Effort, LLMError, LLMProvider, TextCallback, ToolCall, ToolResult, ToolSpec, Turn, Usage
from .tracing import traced_tool

ToolFn = Callable[[ToolCall], Awaitable[ToolResult]]


@dataclass(frozen=True, slots=True)
class LoopOutcome:
    text: str
    new_turns: tuple[Turn, ...]
    usage: Usage
    stopped_early: bool = False
    error: str | None = None  # set when the provider failed
    cut_off: bool = False  # the final text hit the output limit, so its end is missing


async def run_tool_loop(
    provider: LLMProvider,
    *,
    system: str,
    history: Sequence[Turn],
    message: str,
    tools: Sequence[ToolSpec],
    run_tool: ToolFn,
    max_steps: int,
    effort: Effort = "medium",
    on_text: TextCallback | None = None,
    parallel_tools: bool = False,
    max_tokens: int = 64_000,
) -> LoopOutcome:
    """Run until the model answers without tool calls, fails, or uses up ``max_steps``.

    With ``parallel_tools`` the calls of one model turn run concurrently (used for
    delegations, which are independent LLM calls); otherwise in order.
    """
    turns = [*history, Turn(role="user", text=message)]
    start = len(history)
    usage = Usage()
    for _ in range(max_steps):
        try:
            response = await provider.complete(
                system=system, turns=turns, tools=tools, effort=effort, on_text=on_text, max_tokens=max_tokens
            )
        except LLMError as error:
            return LoopOutcome(str(error), tuple(turns[start:]), usage, stopped_early=True, error=str(error))
        usage = usage + response.usage
        turns.append(response.turn)
        if not response.tool_calls:
            cut_off = response.stop_reason == "max_tokens"
            return LoopOutcome(response.text, tuple(turns[start:]), usage, cut_off=cut_off)
        if parallel_tools:
            results = list(
                await asyncio.gather(*(traced_tool(run_tool, call) for call in response.tool_calls))
            )
        else:
            results = [await traced_tool(run_tool, call) for call in response.tool_calls]
        # All results of one assistant turn go back in a single user turn.
        turns.append(Turn(role="user", tool_results=tuple(results)))
    return LoopOutcome("", tuple(turns[start:]), usage, stopped_early=True)
