"""Fixed-window rate limiting in Redis (atomic INCR + EXPIRE)."""

from __future__ import annotations

import time

from redis.asyncio import Redis

from .errors import RateLimited


async def enforce(redis: Redis, key: str, *, limit: int, window_seconds: int = 60) -> None:
    window = int(time.time() // window_seconds)
    bucket = f"cortexbi:ratelimit:{key}:{window}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(bucket)
        pipe.expire(bucket, window_seconds)
        count, _ = await pipe.execute()
    if int(count) > limit:
        retry_after = window_seconds - int(time.time()) % window_seconds
        raise RateLimited("Too many attempts, try again shortly", retry_after=retry_after)
