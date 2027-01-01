"""One record per request to a model service: where it went, what came back, how long it took.

Never the prompt, the answer or the key: those do not belong in a log.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelCall:
    url: str
    model: str  # the one that answered, if the service says so
    attempt: int
    status: str  # "HTTP 200", or the kind of connection error
    seconds: float
    input_tokens: int = 0
    output_tokens: int = 0
    detail: str = ""  # the reason a service gives for an error


Listener = Callable[[ModelCall], Awaitable[None]]


class Traced:
    """Base of the models that call a service."""

    on_call: Listener | None = None  # the worker passes each record on to the guard

    @staticmethod
    def sending(url: str, model: str, attempt: int) -> None:
        logger.info("model request -> POST %s (%s, attempt %d)", url, model, attempt)

    async def received(self, call: ModelCall) -> None:
        logger.info(
            "model answer  <- %s in %.1f s from %s, tokens %d in / %d out%s",
            call.status,
            call.seconds,
            call.model,
            call.input_tokens,
            call.output_tokens,
            f": {call.detail}" if call.detail else "",
        )
        if self.on_call:
            await self.on_call(call)


def one_line(text: object, secret: str = "") -> str:
    """Error texts come from outside: short, on one line, and without our key."""
    clean = " ".join(str(text or "").split())
    return (clean.replace(secret, "***") if secret else clean)[:300]
