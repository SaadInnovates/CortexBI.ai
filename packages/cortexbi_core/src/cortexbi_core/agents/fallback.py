"""An :class:`LLMProvider` that tries several providers in order.

When one fails (rate limit, refused account, outage, missing credentials) before any text
has streamed, the next one answers the same request. A provider that failed is tried last
for ``cooldown`` seconds, so later calls go straight to one that works instead of waiting
on the failing one every time; after that it is first again.

Once text has streamed to the user, a failure is raised as-is: answering again elsewhere
would show the text twice. Refusals are raised too: another model is no workaround.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

from .llm import Effort, LLMError, LLMProvider, LLMRefusalError, LLMResponse, TextCallback, ToolSpec, Turn

DEFAULT_COOLDOWN = 120.0  # seconds

log = logging.getLogger(__name__)


class FallbackProvider:
    def __init__(
        self,
        providers: Sequence[LLMProvider],
        *,
        cooldown: float = DEFAULT_COOLDOWN,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not providers:
            raise ValueError("FallbackProvider needs at least one provider")
        self.providers = list(providers)
        # Reported as the main provider (evals, traces); each response names the model that answered.
        self.name = self.providers[0].name
        self.model = self.providers[0].model
        self._cooldown = cooldown
        self._clock = clock
        self._failed_at: dict[int, float] = {}

    def _order(self) -> list[int]:
        now = self._clock()
        cooling = {i for i, at in self._failed_at.items() if now - at < self._cooldown}
        indices = range(len(self.providers))
        return [i for i in indices if i not in cooling] + [i for i in indices if i in cooling]

    async def complete(
        self,
        *,
        system: str,
        turns: Sequence[Turn],
        tools: Sequence[ToolSpec] = (),
        output_schema: dict[str, Any] | None = None,
        effort: Effort = "medium",
        max_tokens: int = 64_000,
        on_text: TextCallback | None = None,
    ) -> LLMResponse:
        streamed = False

        async def tracked(delta: str) -> None:
            nonlocal streamed
            streamed = True
            if on_text is not None:
                await on_text(delta)

        order = self._order()
        for position, index in enumerate(order):
            provider = self.providers[index]
            try:
                response = await provider.complete(
                    system=system,
                    turns=turns,
                    tools=tools,
                    output_schema=output_schema,
                    effort=effort,
                    max_tokens=max_tokens,
                    on_text=tracked if on_text is not None else None,
                )
            except LLMRefusalError:
                raise
            except LLMError as error:
                self._failed_at[index] = self._clock()
                if streamed or position == len(order) - 1:
                    raise
                following = self.providers[order[position + 1]]
                log.warning(
                    "%s (%s) failed: %s; trying %s (%s)",
                    provider.name,
                    provider.model,
                    error,
                    following.name,
                    following.model,
                )
                continue
            self._failed_at.pop(index, None)
            return response
        raise AssertionError("unreachable")  # the loop returns or raises
