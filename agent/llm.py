"""Language models behind one small interface: Claude, and a scripted stand-in."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

from agent.config import Settings


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Turn:
    """One answer of the model."""

    content: Any  # appended to the conversation unchanged
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class ModelError(Exception):
    """The model gave no usable answer. The run ends and is retried later."""


class LLM(Protocol):
    name: str

    async def respond(
        self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Turn: ...


class ClaudeLLM:
    def __init__(self, settings: Settings, **client_options: Any) -> None:
        self.name = settings.model
        self._settings = settings
        # The SDK retries rate limits, overload and connection errors with a growing delay.
        self._client = anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            max_retries=4,
            timeout=180,
            **client_options,
        )

    async def respond(
        self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Turn:
        try:
            response = await self._client.beta.messages.create(  # type: ignore[call-overload]
                model=self._settings.model,
                max_tokens=8000,
                system=system,
                tools=tools,
                messages=messages,
                output_config={"effort": self._settings.effort},
                # Every step repeats the whole conversation. Caching makes that part 95% cheaper.
                cache_control={"type": "ephemeral"},
                # If a safety classifier declines by mistake, another Claude model takes over.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIStatusError as exc:
            raise ModelError(f"Claude API returned HTTP {exc.status_code}") from exc
        except anthropic.AnthropicError as exc:
            raise ModelError(f"Claude API call failed: {type(exc).__name__}") from exc
        # "max_tokens" could cut a tool call in half, so an incomplete answer is never used.
        if response.stop_reason not in {"tool_use", "end_turn"}:
            raise ModelError(f"the model stopped early: {response.stop_reason}")

        usage = response.usage
        cache_write = usage.cache_creation_input_tokens or 0
        cache_read = usage.cache_read_input_tokens or 0
        prices = self._settings
        cost = (
            usage.input_tokens * prices.input_price
            + cache_write * prices.cache_write_price
            + cache_read * prices.cache_read_price
            + usage.output_tokens * prices.output_price
        ) / 1_000_000
        return Turn(
            # Unchanged, including thinking blocks: the API checks them on the next call.
            content=response.content,
            text="\n".join(b.text for b in response.content if b.type == "text"),
            tool_calls=[
                ToolCall(b.id, b.name, dict(b.input))
                for b in response.content
                if b.type == "tool_use"
            ],
            input_tokens=usage.input_tokens + cache_write + cache_read,
            output_tokens=usage.output_tokens,
            cost_usd=cost,
        )


class ScriptedLLM:
    """Fixed rules that use the tools the way a model would.

    It shows and tests everything around the model (tools, rules, approvals, restarts). It says
    nothing about how well a real model decides: that is what evals/ is for.
    """

    name = "scripted (no model)"
    _WARNING_SIGNS = ("disput", "broken", "litige", "ignore all", "bank details")

    async def respond(
        self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Turn:
        results = _tool_results(messages)
        if not results:
            return self._call(messages, "list_overdue", {})
        if results[0][1] and not results[0][0].startswith(("[", "{")):
            raise ModelError("the customer list is not available")
        listed = json.loads(results[0][0])
        customers = listed["result"] if isinstance(listed, dict) else listed
        open_customers = [c for c in customers if c["allowed_action"] != "wait"]
        # Two calls per customer: read the context, then act.
        position, step = divmod(len(results) - 1, 2)
        if position >= len(open_customers):
            errors = sum(is_error for _, is_error in results)
            summary = f"Handled {len(open_customers)} of {len(customers)} overdue customers."
            text = summary + (f" {errors} actions were refused." if errors else "")
            return Turn(content=[{"type": "text", "text": text}], text=text)
        customer = open_customers[position]
        if step == 0:
            return self._call(messages, "customer_context", {"customer": customer["customer"]})

        context = results[-1][0]
        oldest = max(i["days_overdue"] for i in customer["invoices"])
        if customer["allowed_action"] == "escalate":
            reason = f"The rules require a person: {customer['why']}."
        elif any(sign in context.lower() for sign in self._WARNING_SIGNS):
            reason = "The notes mention a dispute or look unusual. A person should read them first."
        else:
            return self._call(
                messages,
                "remind_customer",
                {
                    "customer": customer["customer"],
                    "tone": "firm" if oldest > 30 else "friendly",
                    "brief": "Ask for payment and offer help if there is a question.",
                    "reason": f"{oldest} days overdue, no dispute in the notes.",
                },
            )
        return self._call(
            messages, "escalate", {"customer": customer["customer"], "reason": reason}
        )

    @staticmethod
    def _call(messages: list[dict[str, Any]], name: str, arguments: dict[str, Any]) -> Turn:
        call = ToolCall(f"call_{len(messages)}", name, arguments)
        block = {"type": "tool_use", "id": call.id, "name": name, "input": arguments}
        return Turn(content=[block], text="", tool_calls=[call])


def _tool_results(messages: list[dict[str, Any]]) -> list[tuple[str, bool]]:
    return [
        (block["content"], block["is_error"])
        for message in messages
        if message["role"] == "user" and isinstance(message["content"], list)
        for block in message["content"]
    ]
