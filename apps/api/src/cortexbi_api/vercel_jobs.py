"""Background jobs on Vercel Queues: the same job functions the Arq worker runs, one message each.

The API publishes ``{"function": name, "kwargs": {...}}`` to one topic. Vercel delivers each
message to :func:`handle_job` in its own function invocation (``apps/api/vercel_jobs.py``
subscribes it). Behaviour matches Arq's: a job that raises ``arq.Retry`` runs again after the
delay it asks for, with ``ctx["job_try"]`` counting attempts; any other error is logged and
the job is dropped, as Arq marks it failed. Job functions already record their own failures
(a run is set to "failed", an email is logged).

Payloads are JSON, so ``bytes`` (email attachments) travel base64-encoded.
"""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from arq import Retry

from cortexbi_core.agents.tracing import flush_langsmith

from .observability import log

TOPIC = "cortexbi-jobs"
MAX_ATTEMPTS = 5
_BYTES = "$bytes"

JobFunction = Callable[..., Awaitable[Any]]


def encode(value: Any) -> Any:
    """JSON-safe copy: bytes become {"$bytes": base64}; tuples become lists."""
    if isinstance(value, bytes | bytearray | memoryview):
        return {_BYTES: base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, dict):
        return {key: encode(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [encode(item) for item in value]
    return value


def decode(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {_BYTES}:
            return base64.b64decode(value[_BYTES])
        return {key: decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [decode(item) for item in value]
    return value


class VercelQueue:
    """:class:`~.services.JobQueue` on Vercel Queues."""

    def __init__(self, send: Callable[..., Awaitable[Any]] | None = None) -> None:
        if send is None:
            from vercel.queue import send as vercel_send  # noqa: PLC0415 - only when JOB_QUEUE=vercel

            send = vercel_send
        self._send = send

    async def enqueue(self, function: str, **kwargs: Any) -> None:
        await self._send(TOPIC, {"function": function, "kwargs": encode(kwargs)})

    async def close(self) -> None:
        return None


def job_functions() -> dict[str, JobFunction]:
    """Every job and scheduled job the worker knows, by name."""
    from . import jobs  # noqa: PLC0415 - jobs imports most of the app

    functions = [
        *jobs.WorkerSettings.functions,
        jobs.scheduled_analyses,
        jobs.clean_up_demos,
        jobs.daily_digests,
    ]
    return {function.__name__: function for function in functions}


class RetryJob(Exception):  # noqa: N818 - mirrors arq.Retry
    """Raised to the queue so the message is delivered again after ``delay`` seconds."""

    def __init__(self, delay: float) -> None:
        super().__init__(f"retry in {delay:.0f}s")
        self.delay = delay


async def run_job(
    payload: dict[str, Any],
    *,
    attempt: int,
    ctx: dict[str, Any],
    functions: dict[str, JobFunction] | None = None,
) -> None:
    """Run one queued job with the worker's context. Raises :class:`RetryJob` to be run again."""
    name = str(payload.get("function", ""))
    function = (functions or job_functions()).get(name)
    if function is None:
        log.error("job.unknown", function=name)  # acknowledged: retrying can't help
        return
    ctx = {**ctx, "job_try": attempt}
    try:
        await function(ctx, **decode(payload.get("kwargs") or {}))
    except Retry as retry:
        if attempt >= MAX_ATTEMPTS:
            log.error("job.gave_up", function=name, attempt=attempt)
            return
        raise RetryJob((retry.defer_score or 0) / 1000) from retry
    except Exception:
        log.exception("job.failed", function=name, attempt=attempt)
    else:
        log.info("job.done", function=name, attempt=attempt)


class _Closeable(Protocol):
    async def close(self) -> None: ...


_started = False


async def handle_message(
    payload: dict[str, Any],
    delivery_count: int,
    *,
    build: Callable[[], Awaitable[_Closeable]] | None = None,
    functions: dict[str, JobFunction] | None = None,
) -> None:
    """One queue delivery: the app's services, the job, then cleanup. Raises RetryJob to retry."""
    global _started  # noqa: PLW0603 - once per function instance
    if build is None:
        from .services import build_services  # noqa: PLC0415
        from .settings import get_settings  # noqa: PLC0415
        from .telemetry import init_langsmith, init_sentry  # noqa: PLC0415

        settings = get_settings()
        if not _started:
            init_sentry(settings, "worker")
            init_langsmith(settings)
            _started = True

        async def build() -> _Closeable:
            return await build_services(settings)

    # A fresh engine and Redis client per job: each invocation may run on a new event loop.
    services = await build()
    try:
        await run_job(payload, attempt=delivery_count, ctx={"services": services}, functions=functions)
    finally:
        flush_langsmith()
        await services.close()
