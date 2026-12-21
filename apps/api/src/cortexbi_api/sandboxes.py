"""Per-process cache of read-only SQL sandboxes, one per dataset version.

Chat questions on the same dataset reuse the loaded DuckDB table instead of
downloading the Parquet file each time. Versions are immutable, so entries
never go stale; the least recently used one is evicted beyond ``capacity``.
"""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from collections import OrderedDict
from pathlib import Path

import anyio

from cortexbi_core.agents.sql import Sandbox

from .storage import Storage


class SandboxCache:
    def __init__(self, capacity: int = 4) -> None:
        self.capacity = capacity
        self._items: OrderedDict[uuid.UUID, Sandbox] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get(self, storage: Storage, version_id: uuid.UUID, parquet_key: str) -> Sandbox:
        async with self._lock:
            if version_id in self._items:
                self._items.move_to_end(version_id)
                return self._items[version_id]
            with tempfile.TemporaryDirectory() as tmp:
                local = Path(tmp) / "data.parquet"
                await storage.download_file(parquet_key, local)
                sandbox = await anyio.to_thread.run_sync(Sandbox.from_parquet, local)
            self._items[version_id] = sandbox
            while len(self._items) > self.capacity:
                _, evicted = self._items.popitem(last=False)
                evicted.close()
            return sandbox

    def close(self) -> None:
        for sandbox in self._items.values():
            sandbox.close()
        self._items.clear()
