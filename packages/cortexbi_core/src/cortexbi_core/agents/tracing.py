"""Optional LangSmith tracing: every agent run, model call and tool call, as one tree.

Off unless :func:`configure_langsmith` is given an API key. Then each answer, summary or
column-role suggestion becomes a trace in LangSmith: the agent run at the top, its model calls
(with model, tokens and cost) and tool calls (SQL, charts, delegations) nested inside it.

Privacy: by default only the shape of each trace is sent, meaning names, timings, token counts,
cost and errors. Prompts, questions, SQL and query results stay out, because they hold customer
data. ``log_content=True`` sends them too; the evals use it, since their data is synthetic.

The agents are framework-free, so nothing is traced automatically: :class:`~.trace.Trace`
wraps every provider and records model calls here, :func:`traced_tool` wraps tool calls in the
tool loop, and :func:`agent_run` marks the entry points.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypeVar, cast

from langsmith import Client, traceable
from langsmith.run_trees import configure

from .llm import LLMResponse, ToolCall, ToolResult, ToolSpec, Turn

F = TypeVar("F", bound=Callable[..., Any])


def configure_langsmith(
    *,
    api_key: str | None,
    project: str = "cortexbi",
    endpoint: str | None = None,
    log_content: bool = False,
) -> Client | None:
    """Turn tracing on for this process (or explicitly off, without a key). Call once at startup."""
    if not api_key:
        configure(enabled=False)  # an environment variable alone must not start sending data
        return None
    hiding: dict[str, Any] = {} if log_content else {"hide_inputs": _no_content, "hide_outputs": _usage_only}
    client = Client(api_key=api_key, api_url=endpoint or None, **hiding)
    configure(client=client, enabled=True, project_name=project)
    global _client  # noqa: PLW0603 - one LangSmith client per process
    _client = client
    return client


_client: Client | None = None


def flush_langsmith() -> None:
    """Send traces still queued in the background, before the process exits."""
    if _client is not None:
        _client.flush()


def _no_content(_inputs: dict[str, Any]) -> dict[str, Any]:
    return {}


def _usage_only(outputs: dict[str, Any]) -> dict[str, Any]:
    # Token counts and cost are not customer data, and LangSmith needs them in the outputs.
    usage = outputs.get("usage_metadata") if isinstance(outputs, dict) else None
    return {"usage_metadata": usage} if usage else {}


# ----------------------------------------------------------------------------- model calls


def _messages(system: str, turns: Sequence[Turn]) -> list[dict[str, Any]]:
    """The conversation in OpenAI chat format, which LangSmith shows as messages."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in turns:
        for result in turn.tool_results:
            messages.append({"role": "tool", "tool_call_id": result.tool_call_id, "content": result.content})
        if turn.tool_results and not turn.text:
            continue
        message: dict[str, Any] = {"role": turn.role, "content": turn.text}
        if turn.tool_calls:
            message["tool_calls"] = [_tool_call(call) for call in turn.tool_calls]
        messages.append(message)
    return messages


def _tool_call(call: ToolCall) -> dict[str, Any]:
    return {
        "id": call.id,
        "type": "function",
        "function": {"name": call.name, "arguments": json.dumps(call.input)},
    }


def _drop(key: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def process(data: dict[str, Any] | None) -> dict[str, Any]:
        # None when the call failed: the run records the error instead.
        return {k: v for k, v in data.items() if k != key} if isinstance(data, dict) else {}

    return process


@traceable(run_type="llm", process_inputs=_drop("call"), process_outputs=_drop("response"))
async def _model_call(
    messages: list[dict[str, Any]],
    tools: list[str],
    call: Callable[[], Awaitable[LLMResponse]],
) -> dict[str, Any]:
    response = await call()
    usage = response.usage
    # Input tokens include cache reads and writes, as the usage page counts them.
    prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
    reply: dict[str, Any] = {"role": "assistant", "content": response.text}
    if response.tool_calls:
        reply["tool_calls"] = [_tool_call(c) for c in response.tool_calls]
    return {
        "messages": [reply],
        "usage_metadata": {
            "input_tokens": prompt,
            "output_tokens": usage.output_tokens,
            "total_tokens": prompt + usage.output_tokens,
            "total_cost": usage.cost_usd,
        },
        "response": response,  # handed back to the caller, never logged
    }


async def traced_model_call(
    call: Callable[[], Awaitable[LLMResponse]],
    *,
    agent: str,
    provider: str,
    model: str,
    system: str,
    turns: Sequence[Turn],
    tools: Sequence[ToolSpec],
) -> LLMResponse:
    """Run one model call as an ``llm`` run named after the agent that made it."""
    out = await _model_call(
        _messages(system, turns),
        [t.name for t in tools],
        call,
        langsmith_extra={
            "name": agent,
            "metadata": {"agent": agent, "ls_provider": provider, "ls_model_name": model},
        },
    )
    response: LLMResponse = out["response"]
    return response


# ----------------------------------------------------------------------------- tool calls


@traceable(run_type="tool", process_inputs=_drop("run"), process_outputs=_drop("result"))
async def _tool_call_run(
    arguments: dict[str, Any], run: Callable[[], Awaitable[ToolResult]]
) -> dict[str, Any]:
    result = await run()
    return {"output": result.content, "is_error": result.is_error, "result": result}


async def traced_tool(run_tool: Callable[[ToolCall], Awaitable[ToolResult]], call: ToolCall) -> ToolResult:
    """Run one tool call as a ``tool`` run named after the tool."""
    out = await _tool_call_run(
        call.input,
        lambda: run_tool(call),
        langsmith_extra={"name": call.name, "metadata": {"tool_call_id": call.id}},
    )
    result: ToolResult = out["result"]
    return result


# ----------------------------------------------------------------------------- agent runs


def _agent_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    # Only plain values: the question or feedback, never providers, callbacks or datasets.
    return {k: v for k, v in inputs.items() if k in {"question", "feedback"} and isinstance(v, str)}


def _agent_outputs(outcome: Any) -> dict[str, Any]:
    if hasattr(outcome, "answer"):
        return {"answer": outcome.answer, "stopped_early": getattr(outcome, "stopped_early", False)}
    narrative = getattr(outcome, "narrative", None)
    if narrative is not None:
        return {"headline": narrative.headline, "summary": narrative.summary, "attempts": outcome.attempts}
    return {}


def agent_run(name: str) -> Callable[[F], F]:
    """Mark an agent entry point as the ``chain`` run that its model and tool calls nest under."""
    decorator = traceable(
        run_type="chain", name=name, process_inputs=_agent_inputs, process_outputs=_agent_outputs
    )
    return cast(
        "Callable[[F], F]", decorator
    )  # the wrapper keeps the signature; it only adds langsmith_extra
