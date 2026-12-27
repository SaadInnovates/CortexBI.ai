"""LangSmith tracing: off without a key, a run tree when on, and no customer data by default."""

from __future__ import annotations

from typing import Any

from langsmith import Client, traceable, tracing_context
from langsmith.run_trees import RunTree, configure
from langsmith.utils import tracing_is_enabled

from cortexbi_core.agents.llm import LLMResponse, ToolCall, ToolResult, ToolSpec, Turn, Usage
from cortexbi_core.agents.loop import run_tool_loop
from cortexbi_core.agents.trace import Trace
from cortexbi_core.agents.tracing import (
    _agent_inputs,
    _no_content,
    _usage_only,
    configure_langsmith,
    flush_langsmith,
)

TOOL = ToolSpec("run_sql", "Run a query", {"type": "object"})


def _reply(text: str = "", calls: tuple[ToolCall, ...] = ()) -> LLMResponse:
    usage = Usage(input_tokens=100, output_tokens=20, cache_read_tokens=50, cost_usd=0.001, calls=1)
    return LLMResponse(Turn(role="assistant", text=text, tool_calls=calls), "end_turn", usage, "scripted")


class _Provider:
    """Replies with full responses, so a test can set cached tokens and cost."""

    name = "fake"
    model = "scripted"

    def __init__(self, replies: list[LLMResponse]) -> None:
        self._replies = replies

    async def complete(self, **_: Any) -> LLMResponse:
        return self._replies.pop(0)


def _provider() -> _Provider:
    return _Provider([_reply(calls=(ToolCall("c1", "run_sql", {"sql": "select 1"}),)), _reply("$604K")])


async def _run_sql(call: ToolCall) -> ToolResult:
    return ToolResult(call.id, "revenue = 604000")


async def _chat(provider: _Provider) -> str:
    outcome = await run_tool_loop(
        Trace().wrap(provider, "assistant"),
        system="You answer questions about a dataset.",
        history=(),
        message="What was total revenue?",
        tools=(TOOL,),
        run_tool=_run_sql,
        max_steps=3,
    )
    return outcome.text


def test_no_key_turns_tracing_off(monkeypatch: Any) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")  # an environment variable alone must not send data
    try:
        assert configure_langsmith(api_key=None) is None
        assert tracing_is_enabled() is False
        flush_langsmith()  # nothing configured: a no-op
    finally:
        configure(enabled=None)


async def test_untraced_calls_return_the_real_results() -> None:
    provider = _provider()
    with tracing_context(enabled=False):
        assert await _chat(provider) == "$604K"


async def test_a_chat_becomes_one_tree_of_model_and_tool_runs() -> None:
    provider = _provider()
    ended: list[RunTree] = []

    @traceable(run_type="chain", name="chat")
    async def chat() -> str:
        return await _chat(provider)

    with tracing_context(enabled="local", client=Client(api_key="unused")):  # builds the runs, sends nothing
        answer = await chat(langsmith_extra={"on_end": ended.append})

    assert answer == "$604K"
    (root,) = ended
    kinds = [(run.run_type, run.name) for run in root.child_runs]
    assert kinds == [("llm", "assistant"), ("tool", "run_sql"), ("llm", "assistant")]

    first = root.child_runs[0]
    assert first.extra["metadata"]["ls_provider"] == "fake"
    assert first.extra["metadata"]["ls_model_name"] == "scripted"
    assert first.outputs is not None
    assert first.outputs["usage_metadata"] == {
        "input_tokens": 150,  # cached input counts, as on the usage page
        "output_tokens": 20,
        "total_tokens": 170,
        "total_cost": 0.001,
    }
    assert "response" not in first.outputs  # the provider object stays out of the trace
    assert first.inputs["messages"][0] == {
        "role": "system",
        "content": "You answer questions about a dataset.",
    }
    assert first.inputs["messages"][-1] == {"role": "user", "content": "What was total revenue?"}

    tool = root.child_runs[1]
    assert tool.inputs == {"arguments": {"sql": "select 1"}}
    assert tool.outputs == {"output": "revenue = 604000", "is_error": False}


def test_the_configured_client_hides_content_unless_asked() -> None:
    message = {"messages": [{"role": "user", "content": "customer data"}]}
    usage = {"input_tokens": 1, "output_tokens": 2}
    try:
        hidden = configure_langsmith(api_key="test-key")
        assert hidden is not None
        assert hidden._hide_run_inputs(message) == {}
        assert hidden._hide_run_outputs({**message, "usage_metadata": usage}) == {"usage_metadata": usage}

        shown = configure_langsmith(api_key="test-key", log_content=True)
        assert shown is not None
        assert shown._hide_run_inputs(message) == message
    finally:
        configure(client=None, enabled=None, project_name=None)  # leave tracing off for other tests


def test_by_default_prompts_and_results_are_hidden() -> None:
    assert _no_content({"messages": [{"role": "user", "content": "customer data"}]}) == {}
    usage = {"input_tokens": 1, "output_tokens": 2}
    assert _usage_only({"messages": ["customer data"], "usage_metadata": usage}) == {"usage_metadata": usage}
    assert _usage_only({"output": "customer data"}) == {}


def test_agent_runs_log_only_the_question() -> None:
    inputs = {"self": object(), "history": ["earlier turns"], "question": "Revenue?", "emit": print}
    assert _agent_inputs(inputs) == {"question": "Revenue?"}
