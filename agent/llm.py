"""Language models behind one small interface: Claude, OpenRouter, and a scripted stand-in."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import httpx

from agent.config import Settings
from agent.trace import ModelCall, Traced, one_line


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


class ClaudeLLM(Traced):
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
        url, started = f"{str(self._client.base_url).rstrip('/')}/v1/messages", time.perf_counter()
        self.sending(url, self.name, 1)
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
            await self._trace(url, started, f"HTTP {exc.status_code}", detail=exc.message)
            raise ModelError(f"Claude API returned HTTP {exc.status_code}") from exc
        except anthropic.AnthropicError as exc:
            await self._trace(url, started, type(exc).__name__)
            raise ModelError(f"Claude API call failed: {type(exc).__name__}") from exc
        await self._trace(url, started, "HTTP 200", response)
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

    async def _trace(
        self, url: str, started: float, status: str, response: Any = None, detail: str = ""
    ) -> None:
        """One record per answer. Repeats inside the SDK are included in its time."""
        used = response.usage if response else None
        cached = (
            (used.cache_creation_input_tokens or 0) + (used.cache_read_input_tokens or 0)
            if used
            else 0
        )
        await self.received(
            ModelCall(
                url=url,
                model=response.model if response else self.name,
                attempt=1,
                status=status,
                seconds=round(time.perf_counter() - started, 1),
                input_tokens=used.input_tokens + cached if used else 0,
                output_tokens=used.output_tokens if used else 0,
                detail=one_line(detail, self._settings.anthropic_api_key.get_secret_value()),
            )
        )


class OpenRouterLLM(Traced):
    """Any model behind an OpenAI-compatible API, by default the free ones of OpenRouter.

    The run keeps its conversation in Claude's format. This class translates in both directions.
    """

    _RETRY = frozenset({408, 429, 500, 502, 503, 504})

    def __init__(self, settings: Settings, retry_seconds: float = 5) -> None:
        self.name = settings.openrouter_model
        self._retry_seconds = retry_seconds
        self._url = settings.openrouter_url.rstrip("/") + "/chat/completions"
        key = settings.openrouter_api_key.get_secret_value().strip()
        self._key = key
        self._headers = {"Authorization": f"Bearer {key}"}

    async def respond(
        self, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Turn:
        answer = await self._post(
            {
                "model": self.name,
                "max_tokens": 8000,
                "messages": [{"role": "system", "content": system}, *_to_openai(messages)],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": tool["name"],
                            "description": tool.get("description", ""),
                            "parameters": tool["input_schema"],
                        },
                    }
                    for tool in tools
                ],
            }
        )
        try:
            choice = answer["choices"][0]
            message = choice["message"]
            calls = [
                ToolCall(c["id"], c["function"]["name"], _arguments(c["function"]["arguments"]))
                for c in message.get("tool_calls") or []
            ]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelError("the model service sent an unusable answer") from exc
        if choice.get("finish_reason") not in {"stop", "tool_calls"}:
            raise ModelError(f"the model stopped early: {choice.get('finish_reason')}")
        text = message.get("content") or ""
        if not calls and not text.strip():
            raise ModelError("the model gave an empty answer")
        usage = answer.get("usage") or {}
        return Turn(
            content=message,  # unchanged, sent back on the next step
            text=text,
            tool_calls=calls,
            input_tokens=usage.get("prompt_tokens") or 0,
            output_tokens=usage.get("completion_tokens") or 0,
            cost_usd=float(usage.get("cost") or 0),  # reported by OpenRouter, 0 for free models
        )

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """Free models are often busy for a moment, so wait and try again a few times."""
        problem = ""
        async with httpx.AsyncClient(timeout=180, headers=self._headers) as client:
            for attempt in range(4):
                if attempt:
                    await asyncio.sleep(self._retry_seconds * 2 ** (attempt - 1))
                self.sending(self._url, self.name, attempt + 1)
                started = time.perf_counter()
                try:
                    response = await client.post(self._url, json=body)
                    answer = response.json()
                except httpx.TransportError as exc:
                    problem = type(exc).__name__
                    await self._trace(started, attempt, problem)
                    continue
                except ValueError as exc:
                    await self._trace(
                        started, attempt, f"HTTP {response.status_code}", detail="not JSON"
                    )
                    raise ModelError(f"model service: HTTP {response.status_code}") from exc
                # Some errors arrive with HTTP 200 and an "error" object in the answer.
                error = answer.get("error") if isinstance(answer, dict) else None
                if response.is_success and not error:
                    await self._trace(started, attempt, "HTTP 200", answer)
                    return dict(answer)
                code = error.get("code") if isinstance(error, dict) else None
                status = code if response.is_success else response.status_code
                problem = f"HTTP {status}"
                await self._trace(started, attempt, problem, detail=_reason(error))
                if status not in self._RETRY:
                    break
        raise ModelError(f"model service: {problem}")

    async def _trace(
        self, started: float, attempt: int, status: str, answer: Any = None, detail: str = ""
    ) -> None:
        answer = answer if isinstance(answer, dict) else {}
        usage = answer.get("usage") or {}
        await self.received(
            ModelCall(
                url=self._url,
                # With openrouter/free this shows which model was really used.
                model=str(answer.get("model") or self.name),
                attempt=attempt + 1,
                status=status,
                seconds=round(time.perf_counter() - started, 1),
                input_tokens=usage.get("prompt_tokens") or 0,
                output_tokens=usage.get("completion_tokens") or 0,
                detail=one_line(detail, self._key),
            )
        )


def _reason(error: Any) -> str:
    """OpenRouter puts the provider's own words into the metadata."""
    if not isinstance(error, dict):
        return str(error or "")
    metadata = error.get("metadata")
    more = metadata if isinstance(metadata, dict) else {}
    parts = (more.get("provider_name"), error.get("message"), more.get("raw"))
    return " - ".join(str(part) for part in parts if part)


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


def _to_openai(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for message in messages:
        content = message["content"]
        if message["role"] == "assistant":
            converted.append(content)  # already in this format, see OpenRouterLLM.respond
        elif isinstance(content, str):
            converted.append({"role": "user", "content": content})
        else:
            converted += [
                {
                    "role": "tool",
                    "tool_call_id": block["tool_use_id"],
                    # This format has no error flag, so the text has to say it.
                    "content": f"ERROR: {block['content']}"
                    if block["is_error"]
                    else block["content"],
                }
                for block in content
            ]
    return converted


def _arguments(text: str) -> dict[str, Any]:
    """Weaker models sometimes write broken JSON. The tool then answers what is missing."""
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def create_llm(settings: Settings) -> LLM:
    if settings.llm == "claude":
        return ClaudeLLM(settings)
    if settings.llm == "openrouter":
        return OpenRouterLLM(settings)
    return ScriptedLLM()
