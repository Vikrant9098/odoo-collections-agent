"""Client for Odoo's JSON-2 API (Odoo 19 and newer).

The older XML-RPC and JSON-RPC endpoints are deprecated and scheduled for removal in Odoo 22.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

import httpx

from guard.policy import Policy


class OdooError(Exception):
    """Odoo could not be reached or refused the call. Nothing was changed."""


class DeliveryUnknown(OdooError):
    """The connection broke while sending: the message may or may not have gone out."""


class Odoo(Protocol):
    async def search_read(
        self, model: str, domain: list[Any], fields: list[str], order: str = "", limit: int = 1000
    ) -> list[dict[str, Any]]: ...

    async def post_message(self, invoice_id: int, partner_id: int, subject: str, html: str) -> int:
        """Post on an invoice. Odoo emails it to the partner. Returns the message id."""
        ...

    async def close(self) -> None: ...


class OdooClient:
    def __init__(
        self,
        url: str,
        database: str,
        reader_key: str,
        sender_key: str,
        policy: Policy,
        transport: httpx.AsyncBaseTransport | None = None,  # replaced in tests
    ) -> None:
        self._policy = policy
        headers = {"X-Odoo-Database": database} if database else {}

        def client(key: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                base_url=url,
                timeout=30,
                headers={**headers, "Authorization": f"bearer {key}"},
                transport=transport,
            )

        # Two connections with different rights: reading can never use the sending key.
        self._reader, self._sender = client(reader_key), client(sender_key)

    async def search_read(
        self, model: str, domain: list[Any], fields: list[str], order: str = "", limit: int = 1000
    ) -> list[dict[str, Any]]:
        self._policy.check_read(model, fields)
        body: dict[str, Any] = {"domain": domain, "fields": fields, "limit": limit}
        if order:
            body["order"] = order
        for attempt in range(3):  # reading is harmless to repeat
            try:
                response = await self._reader.post(f"/json/2/{model}/search_read", json=body)
                if response.status_code not in {429, 502, 503, 504}:
                    return _result(response)  # type: ignore[no-any-return]
            except httpx.TransportError as exc:
                if attempt == 2:
                    raise OdooError(f"Odoo is unreachable ({type(exc).__name__})") from exc
            await asyncio.sleep(2**attempt)
        raise OdooError("Odoo is overloaded")

    async def post_message(self, invoice_id: int, partner_id: int, subject: str, html: str) -> int:
        self._policy.check_write("account.move", "message_post")
        body = {
            "ids": [invoice_id],
            "body": html,
            "body_is_html": True,
            "subject": subject,
            "partner_ids": [partner_id],
            "message_type": "comment",
            "subtype_xmlid": "mail.mt_comment",
        }
        try:
            response = await self._sender.post("/json/2/account.move/message_post", json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise OdooError("Odoo is unreachable, nothing was sent") from exc
        except httpx.TransportError as exc:
            # Never retried: a customer must not receive the same reminder twice.
            raise DeliveryUnknown("connection lost while sending") from exc
        if response.status_code in {502, 504}:
            raise DeliveryUnknown(f"proxy returned HTTP {response.status_code} while sending")
        return int(_result(response)[0])

    async def close(self) -> None:
        await self._reader.aclose()
        await self._sender.aclose()


def _result(response: httpx.Response) -> Any:
    if response.is_success:
        return response.json()
    try:
        # Odoo's error body contains a full traceback in "debug": keep only the exception name.
        name = response.json().get("name", "")
    except ValueError:
        name = ""
    raise OdooError(f"Odoo returned HTTP {response.status_code} {name}".strip())
