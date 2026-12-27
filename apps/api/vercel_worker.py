"""Vercel Queues subscriber: runs each background job in its own function invocation.

Declared under ``[[tool.vercel.subscribers]]`` in pyproject.toml. The job logic lives in
``cortexbi_api.vercel_jobs``; this file only connects it to the queue.
"""

# ruff: noqa: I001 - vercel_bootstrap must be imported first
# No "from __future__ import annotations": the SDK reads the payload type from the annotation.

from typing import Any

import vercel_bootstrap  # noqa: F401 - must run before the app is imported
from cortexbi_api.vercel_jobs import MAX_ATTEMPTS, TOPIC, RetryJob, handle_message
from vercel.queue import Message, RetryAfter, subscribe


@subscribe(topic=TOPIC, consumer_group="cortexbi-worker", retry_after=60, max_attempts=MAX_ATTEMPTS)
async def handle(message: Message[dict[str, Any]]) -> None:
    try:
        await handle_message(message.payload, message.metadata.delivery_count)
    except RetryJob as retry:
        raise RetryAfter(retry.delay) from retry
