"""OpenAI-compatible adapter (OpenRouter, Gemini) and the fallback chain, offline."""

from __future__ import annotations

from typing import Any

import httpx2
import openai
import pytest
from openai.types.chat import ChatCompletion, ChatCompletionChunk

from cortexbi_core.agents.fake import ScriptedProvider
from cortexbi_core.agents.fallback import FallbackProvider
from cortexbi_core.agents.groq_provider import _to_messages
from cortexbi_core.agents.llm import (
    LLMError,
    LLMRefusalError,
    LLMResponse,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
)
from cortexbi_core.agents.openai_compat import SKIP_SIGNATURE, OpenAICompatProvider

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/"
TOOL = ToolSpec(
    name="run_sql",
    description="Run SQL.",
    input_schema={"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
)
SIGNATURE = {"google": {"thought_signature": "sig-abc"}}


def _chunk(delta: dict[str, Any], finish: str | None = None, usage: dict[str, Any] | None = None) -> Any:
    return ChatCompletionChunk.model_validate(
        {
            "id": "c1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if delta or finish else [],
            "usage": usage,
        }
    )


class _Stream:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks

    def __aiter__(self) -> Any:
        async def gen() -> Any:
            for c in self._chunks:
                yield c

        return gen()


class _Stub:
    def __init__(self, *responses: Any) -> None:
        self.calls: list[dict[str, Any]] = []
        self._responses = list(responses)
        outer = self

        class _Completions:
            async def create(self, **params: Any) -> Any:
                outer.calls.append(params)
                item = outer._responses.pop(0)
                if isinstance(item, Exception):
                    raise item
                return _Stream(item) if params.get("stream") else item

        self.chat = type("Chat", (), {"completions": _Completions()})()


def _status(cls: type[openai.APIStatusError], code: int, headers: dict[str, str] | None = None) -> Any:
    request = httpx2.Request("POST", "https://example.test/chat/completions")
    response = httpx2.Response(code, request=request, headers=headers or {})
    return cls("error", response=response, body=[{"error": {"message": "account detail"}}])


def _provider(
    stub: _Stub, *, base_url: str = "https://openrouter.ai/api/v1", sleeps: list[float] | None = None
) -> Any:
    async def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    return OpenAICompatProvider("m", client=stub, base_url=base_url, sleep=sleep)  # type: ignore[arg-type]


async def test_streams_text_and_assembles_tool_calls_keeping_gemini_signatures() -> None:
    stub = _Stub(
        [
            _chunk({"role": "assistant", "content": "Checking."}),
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "run_sql", "arguments": '{"sql": '},
                            "extra_content": SIGNATURE,
                        }
                    ]
                }
            ),
            _chunk(
                {"tool_calls": [{"index": 0, "function": {"arguments": '"SELECT 1"}'}}]}, finish="tool_calls"
            ),
            _chunk({}, usage={"prompt_tokens": 30, "completion_tokens": 7, "total_tokens": 37}),
        ]
    )
    seen: list[str] = []

    async def on_text(delta: str) -> None:
        seen.append(delta)

    response = await _provider(stub, base_url=GEMINI).complete(
        system="s", turns=[Turn(role="user", text="q")], tools=[TOOL], on_text=on_text
    )
    assert seen == ["Checking."]
    assert response.stop_reason == "tool_use"
    assert response.tool_calls == (ToolCall("call_1", "run_sql", {"sql": "SELECT 1"}),)
    assert (response.usage.input_tokens, response.usage.output_tokens) == (30, 7)
    assert stub.calls[0]["stream_options"] == {"include_usage": True}
    assert stub.calls[0]["tools"][0]["function"]["name"] == "run_sql"
    # The signature is stored for replay to Gemini, and dropped for providers that would reject it.
    assert _to_messages(response.turn, extras=True)[0]["tool_calls"][0]["extra_content"] == SIGNATURE
    assert "extra_content" not in _to_messages(response.turn)[0]["tool_calls"][0]


async def test_parallel_calls_without_an_index_stay_separate() -> None:
    # Gemini streams each parallel call whole and leaves out the index (the SDK accepts that leniently).
    def unindexed(call_id: str, name: str, arguments: str) -> Any:
        return ChatCompletionChunk.construct(
            id="c1",
            object="chat.completion.chunk",
            created=0,
            model="m",
            usage=None,
            choices=[
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": arguments},
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ],
        )

    stub = _Stub(
        [
            unindexed("call_a", "ask_data_analyst", '{"task": "revenue by region"}'),
            unindexed("call_b", "ask_chart_designer", '{"task": "chart it"}'),
            _chunk({}, finish="tool_calls"),
        ]
    )
    response = await _provider(stub, base_url=GEMINI).complete(
        system="s", turns=[Turn(role="user", text="q")], tools=[TOOL]
    )
    assert response.tool_calls == (
        ToolCall("call_a", "ask_data_analyst", {"task": "revenue by region"}),
        ToolCall("call_b", "ask_chart_designer", {"task": "chart it"}),
    )
    replay = _to_messages(response.turn, extras=True)[0]["tool_calls"]
    arguments = [c["function"]["arguments"] for c in replay]
    assert arguments == ['{"task": "revenue by region"}', '{"task": "chart it"}']


async def test_gemini_gets_a_placeholder_signature_on_calls_another_provider_made() -> None:
    groq_turn = Turn(
        role="assistant",
        text="",
        tool_calls=(ToolCall("call_x", "run_sql", {"sql": "SELECT 1"}),),
        provider_state={
            "provider": "groq",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "call_x", "type": "function", "function": {"name": "run_sql", "arguments": "{}"}}
                ],
            },
        },
    )
    result = Turn(role="user", text="", tool_results=(ToolResult(tool_call_id="call_x", content="[]"),))
    done = [_chunk({"content": "Done."}, finish="stop")]
    history = [Turn(role="user", text="q"), groq_turn, result]

    gemini = _Stub(done)
    await _provider(gemini, base_url=GEMINI).complete(system="s", turns=history, tools=[TOOL])
    assert gemini.calls[0]["messages"][2]["tool_calls"][0]["extra_content"] == SKIP_SIGNATURE

    openrouter = _Stub(list(done))
    await _provider(openrouter).complete(system="s", turns=history, tools=[TOOL])
    assert "extra_content" not in openrouter.calls[0]["messages"][2]["tool_calls"][0]


async def test_structured_output_uses_json_mode_with_the_schema_in_the_prompt() -> None:
    completion = ChatCompletion.model_validate(
        {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": '{"a": 1}'}, "finish_reason": "stop"}
            ],
        }
    )
    stub = _Stub(completion)
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    response = await _provider(stub).complete(
        system="s", turns=[Turn(role="user", text="q")], output_schema=schema
    )
    assert response.text == '{"a": 1}'
    assert stub.calls[0]["response_format"] == {"type": "json_object"}
    assert '"integer"' in stub.calls[0]["messages"][0]["content"]
    assert "stream" not in stub.calls[0]


async def test_errors_become_llm_errors_without_the_providers_text() -> None:
    cases = [
        (openai.AuthenticationError, 401, "credentials"),
        (openai.APIStatusError, 402, "no credit"),
        (openai.InternalServerError, 503, "503"),
    ]
    for cls, code, words in cases:
        with pytest.raises(LLMError, match=words) as raised:
            await _provider(_Stub(_status(cls, code))).complete(
                system="s", turns=[Turn(role="user", text="q")]
            )
        assert "account detail" not in str(raised.value)
    with pytest.raises(LLMError, match="credentials are missing"):
        await OpenAICompatProvider("m", api_key=None).complete(
            system="s", turns=[Turn(role="user", text="q")]
        )


async def test_short_rate_limits_are_retried_and_long_ones_fail_fast() -> None:
    sleeps: list[float] = []
    stub = _Stub(
        _status(openai.RateLimitError, 429, {"retry-after": "1"}), [_chunk({"content": "ok"}, "stop")]
    )
    response = await _provider(stub, sleeps=sleeps).complete(system="s", turns=[Turn(role="user", text="q")])
    assert (response.text, sleeps) == ("ok", [1.0])

    slow = _Stub(_status(openai.RateLimitError, 429, {"retry-after": "3600"}))
    with pytest.raises(LLMError, match="rate limit"):
        await _provider(slow, sleeps=sleeps).complete(system="s", turns=[Turn(role="user", text="q")])


class _Failing:
    name = "failing"
    model = "broken"

    def __init__(self, error: Exception, *, stream_first: bool = False) -> None:
        self.error = error
        self.stream_first = stream_first
        self.calls = 0

    async def complete(self, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        if self.stream_first and kwargs.get("on_text") is not None:
            await kwargs["on_text"]("partial ")
        raise self.error


async def test_fallback_answers_when_the_main_provider_fails_and_skips_it_while_cooling() -> None:
    now = [0.0]
    main = _Failing(LLMError("Groq refused this account"))
    backup = ScriptedProvider(model="backup-model")
    backup.script = ["from backup", "again", "third"]
    chain = FallbackProvider([main, backup], cooldown=60, clock=lambda: now[0])
    assert (chain.name, chain.model) == ("failing", "broken")

    first = await chain.complete(system="s", turns=[Turn(role="user", text="q")])
    assert (first.text, main.calls) == ("from backup", 1)
    await chain.complete(system="s", turns=[Turn(role="user", text="q")])
    assert main.calls == 1  # cooling down: the backup goes first, the main one is not retried yet
    now[0] = 61
    await chain.complete(system="s", turns=[Turn(role="user", text="q")])
    assert main.calls == 2  # cooled down: tried first again


async def test_fallback_raises_when_text_already_streamed_refused_or_every_provider_failed() -> None:
    backup = ScriptedProvider()
    backup.script = ["never used"]

    async def on_text(delta: str) -> None:
        pass

    streamed = FallbackProvider([_Failing(LLMError("dropped"), stream_first=True), backup])
    with pytest.raises(LLMError, match="dropped"):
        await streamed.complete(system="s", turns=[Turn(role="user", text="q")], on_text=on_text)

    refused = FallbackProvider([_Failing(LLMRefusalError("refused")), backup])
    with pytest.raises(LLMRefusalError):
        await refused.complete(system="s", turns=[Turn(role="user", text="q")])

    everything = FallbackProvider([_Failing(LLMError("one")), _Failing(LLMError("two"))])
    with pytest.raises(LLMError, match="two"):
        await everything.complete(system="s", turns=[Turn(role="user", text="q")])
    assert backup.script == ["never used"]
