"""Groq adapter tests, offline: a stub client replays real SDK model objects."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, cast

import groq
import httpx
import pytest
from groq.types.chat import ChatCompletion, ChatCompletionChunk

from cortexbi_core.agents.chat import TOOLS
from cortexbi_core.agents.groq_provider import GroqProvider, _to_messages, split_keys
from cortexbi_core.agents.llm import LLMError, ToolCall, ToolResult, Turn
from cortexbi_core.agents.narrative import NARRATIVE_SCHEMA

MODEL = "openai/gpt-oss-120b"


def _chunk(
    delta: dict[str, Any], finish: str | None = None, usage: dict[str, Any] | None = None
) -> ChatCompletionChunk:
    return ChatCompletionChunk.model_validate(
        {
            "id": "c1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": MODEL,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            "x_groq": {"id": "x", "usage": usage} if usage else None,
        }
    )


USAGE = {
    "prompt_tokens": 1000,
    "completion_tokens": 200,
    "total_tokens": 1200,
    "prompt_tokens_details": {"cached_tokens": 400},
}


class _Stream:
    def __init__(self, chunks: list[ChatCompletionChunk]) -> None:
        self._chunks = chunks

    def __aiter__(self) -> Any:
        async def gen() -> Any:
            for c in self._chunks:
                yield c

        return gen()


class _StubGroq:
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


async def test_streamed_tool_calls_are_assembled_from_fragments() -> None:
    stub = _StubGroq(
        [
            _chunk({"role": "assistant", "content": "Let me "}),
            _chunk({"content": "check."}),
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "run_sql", "arguments": '{"sql": "SELECT '},
                        }
                    ]
                }
            ),
            _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '1", "purpose": "p"}'}}]}),
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 1,
                            "id": "call_2",
                            "type": "function",
                            "function": {"name": "get_findings", "arguments": '{"prefix": ""}'},
                        }
                    ]
                }
            ),
            _chunk({}, finish="tool_calls", usage=USAGE),
        ]
    )
    deltas: list[str] = []

    async def on_text(delta: str) -> None:
        deltas.append(delta)

    provider = GroqProvider(client=stub)  # type: ignore[arg-type]
    response = await provider.complete(
        system="SYS", turns=[Turn(role="user", text="hi")], tools=TOOLS, effort="xhigh", on_text=on_text
    )

    assert response.stop_reason == "tool_use"
    assert response.tool_calls == (
        ToolCall("call_1", "run_sql", {"sql": "SELECT 1", "purpose": "p"}),
        ToolCall("call_2", "get_findings", {"prefix": ""}),
    )
    assert deltas == ["Let me ", "check."]
    # 600 uncached input at $0.33/M, 400 cached (billed at input rate), 200 output at $0.71/M
    assert response.usage.cache_read_tokens == 400
    assert response.usage.cost_usd == pytest.approx((600 * 0.33 + 400 * 0.33 + 200 * 0.71) / 1e6)

    params = stub.calls[0]
    assert params["stream"] is True
    assert params["messages"][0] == {"role": "system", "content": "SYS"}
    assert params["tool_choice"] == "auto"
    assert params["tools"][0]["type"] == "function"
    assert params["tools"][0]["function"]["name"] == "run_sql"
    assert params["reasoning_effort"] == "high"  # xhigh maps to Groq's highest level
    assert params["include_reasoning"] is False
    assert "response_format" not in params


async def test_structured_output_strict_schema_without_streaming() -> None:
    completion = ChatCompletion.model_validate(
        {
            "id": "c",
            "object": "chat.completion",
            "created": 0,
            "model": MODEL,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": '{"ok": true}'},
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }
    )
    stub = _StubGroq(completion)
    response = await GroqProvider(client=stub).complete(  # type: ignore[arg-type]
        system="S", turns=[Turn(role="user", text="x")], output_schema=NARRATIVE_SCHEMA, max_tokens=999_999
    )
    params = stub.calls[0]
    assert "stream" not in params  # Groq: structured outputs cannot stream
    assert "tools" not in params  # ...or use tools
    assert params["response_format"]["type"] == "json_schema"
    assert params["response_format"]["json_schema"]["strict"] is True
    assert params["max_completion_tokens"] == 65_536
    assert json.loads(response.text) == {"ok": True}


async def test_non_strict_model_gets_json_mode_with_schema_in_prompt() -> None:
    completion = ChatCompletion.model_validate(
        {
            "id": "c",
            "object": "chat.completion",
            "created": 0,
            "model": "llama-3.3-70b-versatile",
            "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "{}"}}
            ],
        }
    )
    stub = _StubGroq(completion)
    provider = GroqProvider("llama-3.3-70b-versatile", client=stub)  # type: ignore[arg-type]
    await provider.complete(system="S", turns=[Turn(role="user", text="x")], output_schema={"type": "object"})
    params = stub.calls[0]
    assert params["response_format"] == {"type": "json_object"}
    assert '{"type": "object"}' in params["messages"][0]["content"]
    assert "reasoning_effort" not in params  # only gpt-oss models take it


async def test_invalid_tool_arguments_become_a_validation_error_input() -> None:
    stub = _StubGroq(
        [
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "c",
                            "type": "function",
                            "function": {"name": "run_sql", "arguments": '{"sql": broken'},
                        }
                    ]
                }
            ),
            _chunk({}, finish="tool_calls"),
        ]
    )
    response = await GroqProvider(client=stub).complete(  # type: ignore[arg-type]
        system="S", turns=[Turn(role="user", text="x")], tools=TOOLS
    )
    assert response.tool_calls[0].input == {"_invalid_arguments": '{"sql": broken'}


def test_message_conversion_and_cross_provider_history() -> None:
    results = Turn(role="user", tool_results=(ToolResult("a", "rows"), ToolResult("b", "bad", is_error=True)))
    assert _to_messages(results) == [
        {"role": "tool", "tool_call_id": "a", "content": "rows"},
        {"role": "tool", "tool_call_id": "b", "content": "Error: bad"},
    ]
    # A turn written by Claude (list of content blocks) is rebuilt, not replayed.
    claude_turn = Turn(
        role="assistant",
        text="Checking.",
        tool_calls=(ToolCall("t1", "run_sql", {"sql": "SELECT 1", "purpose": "p"}),),
        provider_state=[{"type": "thinking", "thinking": "", "signature": "s"}],
    )
    (message,) = _to_messages(claude_turn)
    assert message["content"] == "Checking."
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {
        "sql": "SELECT 1",
        "purpose": "p",
    }


async def test_missing_key_and_api_errors_degrade_to_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    provider = GroqProvider()  # constructing never fails...
    with pytest.raises(LLMError, match="GROQ_API_KEY"):  # ...the first call reports the problem
        await provider.complete(system="s", turns=[Turn(role="user", text="q")])

    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    limited = groq.RateLimitError("slow", response=httpx.Response(429, request=request), body=None)

    async def no_wait(seconds: float) -> None:
        return None

    with pytest.raises(LLMError, match="rate limit"):  # still limited after every retry
        await GroqProvider(client=_StubGroq(limited, limited, limited), sleep=no_wait).complete(  # type: ignore[arg-type]
            system="s", turns=[Turn(role="user", text="q")]
        )
    bad = groq.BadRequestError(
        "bad",
        response=httpx.Response(400, request=request),
        body={"error": {"message": "tool_use_failed: invalid call", "code": "tool_use_failed"}},
    )
    with pytest.raises(LLMError, match="tool_use_failed"):
        await GroqProvider(client=_StubGroq(bad)).complete(  # type: ignore[arg-type]
            system="s", turns=[Turn(role="user", text="q")], tools=TOOLS
        )

    too_large = groq.APIStatusError(
        "too large",
        response=httpx.Response(413, request=request),
        body={
            "error": {
                "message": "Request too large in organization org_secret123 (TPM)",
                "code": "rate_limit_exceeded",
            }
        },
    )
    with pytest.raises(LLMError, match="new conversation") as caught:
        await GroqProvider(client=_StubGroq(too_large)).complete(  # type: ignore[arg-type]
            system="s", turns=[Turn(role="user", text="q")]
        )
    assert "org_secret123" not in str(caught.value)  # account details never reach the user


def _rate_limited(retry_after: str) -> groq.RateLimitError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(429, request=request, headers={"retry-after": retry_after})
    return groq.RateLimitError("slow down", response=response, body=None)


async def test_short_rate_limit_is_waited_out_then_retried() -> None:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    ok = [_chunk({"role": "assistant", "content": "done"}), _chunk({}, "stop", USAGE)]
    stub = _StubGroq(_rate_limited("1.5"), ok)
    provider = GroqProvider(client=stub, sleep=sleep)  # type: ignore[arg-type]
    response = await provider.complete(system="s", turns=[Turn(role="user", text="q")])
    assert response.text == "done"
    assert sleeps == [1.5]
    assert len(stub.calls) == 2  # the same request, sent again after the wait


async def test_long_rate_limit_fails_fast_instead_of_blocking() -> None:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    provider = GroqProvider(client=_StubGroq(_rate_limited("120")), sleep=sleep)  # type: ignore[arg-type]
    with pytest.raises(LLMError, match="rate limit"):
        await provider.complete(system="s", turns=[Turn(role="user", text="q")])
    assert sleeps == []


async def test_reply_reservation_is_capped_to_the_plans_per_minute_limit() -> None:
    ok = [_chunk({"role": "assistant", "content": "done"}), _chunk({}, "stop", USAGE)]
    stub = _StubGroq(ok, ok)
    long_prompt = "x" * 9000  # ~3000 tokens at the conservative estimate

    capped = GroqProvider(client=stub, tokens_per_minute=8000)  # type: ignore[arg-type]
    await capped.complete(system=long_prompt, turns=[Turn(role="user", text="q")])
    reserved = stub.calls[0]["max_completion_tokens"]
    assert 4000 < reserved < 8000 - 3000  # prompt + reservation stays under the limit

    uncapped = GroqProvider(client=stub)  # type: ignore[arg-type]
    await uncapped.complete(system=long_prompt, turns=[Turn(role="user", text="q")])
    assert stub.calls[1]["max_completion_tokens"] == 64_000


def _clients(stubs: dict[str, _StubGroq]) -> Callable[[str | None], groq.AsyncGroq]:
    return lambda key: cast("groq.AsyncGroq", stubs[str(key)])


def _rejected() -> groq.AuthenticationError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    return groq.AuthenticationError("invalid key", response=httpx.Response(401, request=request), body=None)


def _restricted() -> groq.BadRequestError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    body = {"error": {"message": "Organization has been restricted.", "type": "invalid_request_error"}}
    return groq.BadRequestError("restricted", response=httpx.Response(400, request=request), body=body)


def _done(text: str = "done") -> list[ChatCompletionChunk]:
    return [_chunk({"role": "assistant", "content": text}), _chunk({}, "stop", USAGE)]


def test_keys_are_split_on_commas() -> None:
    assert split_keys(" gsk_a, gsk_b,,gsk_a ,") == ["gsk_a", "gsk_b"]
    assert split_keys("") == split_keys(None) == []


async def test_a_rate_limited_key_hands_over_to_the_next_at_once() -> None:
    stubs = {"gsk_a": _StubGroq(_rate_limited("60")), "gsk_b": _StubGroq(_done(), _done("again"))}
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    provider = GroqProvider(
        api_key="gsk_a,gsk_b",
        sleep=sleep,
        make_client=_clients(stubs),
    )
    assert provider.key_count == 2
    response = await provider.complete(system="s", turns=[Turn(role="user", text="q")])
    assert response.text == "done"
    assert sleeps == []  # no waiting while another key is free
    # The next request starts on the key that worked.
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "again"
    assert len(stubs["gsk_a"].calls) == 1


async def test_a_rejected_key_is_skipped_and_every_key_is_tried_once() -> None:
    stubs = {"gsk_a": _StubGroq(_rejected()), "gsk_b": _StubGroq(_done())}
    provider = GroqProvider(api_key="gsk_a,gsk_b", make_client=_clients(stubs))
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "done"

    both_bad = {"gsk_a": _StubGroq(_rejected()), "gsk_b": _StubGroq(_rejected())}
    failing = GroqProvider(api_key="gsk_a,gsk_b", make_client=_clients(both_bad))
    with pytest.raises(LLMError, match="missing or invalid"):
        await failing.complete(system="s", turns=[Turn(role="user", text="q")])


async def test_a_key_from_a_restricted_account_hands_over_to_the_next() -> None:
    stubs = {"gsk_a": _StubGroq(_restricted()), "gsk_b": _StubGroq(_done(), _done("again"))}
    provider = GroqProvider(api_key="gsk_a,gsk_b", make_client=_clients(stubs))
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "done"
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "again"
    assert len(stubs["gsk_a"].calls) == 1  # not retried: the next request stays on the key that works

    alone = GroqProvider(client=_StubGroq(_restricted()))  # type: ignore[arg-type]
    with pytest.raises(LLMError, match="refused this account"):
        await alone.complete(system="s", turns=[Turn(role="user", text="q")])


async def test_refused_keys_leave_the_rotation_and_a_limit_waits_on_the_good_one() -> None:
    stubs = {
        "gsk_a": _StubGroq(_rate_limited("1"), _rate_limited("1"), _done(), _done("again")),
        "gsk_b": _StubGroq(_restricted()),
        "gsk_c": _StubGroq(_restricted()),
    }
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    provider = GroqProvider(api_key="gsk_a,gsk_b,gsk_c", sleep=sleep, make_client=_clients(stubs))
    # a is limited, b and c are refused: back on a, still limited, the request waits briefly.
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "done"
    assert sleeps == [1.0]
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "again"
    assert len(stubs["gsk_b"].calls) == len(stubs["gsk_c"].calls) == 1  # never tried again


async def test_when_every_key_is_limited_the_short_wait_still_applies() -> None:
    stubs = {"gsk_a": _StubGroq(_rate_limited("1")), "gsk_b": _StubGroq(_rate_limited("1"), _done())}
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    provider = GroqProvider(
        api_key="gsk_a,gsk_b",
        sleep=sleep,
        make_client=_clients(stubs),
    )
    assert (await provider.complete(system="s", turns=[Turn(role="user", text="q")])).text == "done"
    assert sleeps == [1.0]


def test_the_environment_variable_can_hold_several_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_a,gsk_b,gsk_c")
    assert GroqProvider().key_count == 3
