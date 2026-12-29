"""The agent's tools, offered through the Model Context Protocol (MCP).

There is deliberately no tool that sends, pays, edits or deletes. The model cannot misuse
what does not exist. Any MCP client can use these tools, for example Claude Code.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from guard.odoo import OdooError
from guard.policy import PolicyViolation
from guard.service import Guard

CustomerRef = Annotated[str, Field(description="Reference from list_overdue, e.g. C-7K2QXM")]
Reason = Annotated[str, Field(description="One or two sentences for the person who decides")]


def build_tools(guard: Guard) -> MCPServer:
    server = MCPServer("odoo-collections-guard")

    @server.tool()
    async def list_overdue() -> list[dict[str, Any]]:
        """List customers with overdue invoices. 'allowed_action' says what the rules permit:
        remind (you may also escalate), escalate (only that), or wait (do nothing)."""
        return await _explain(guard.list_overdue())

    @server.tool()
    async def customer_context(customer: CustomerRef) -> dict[str, Any]:
        """Read the internal notes and recent messages about one customer. Do this before you
        decide: a dispute or a promise to pay changes what is appropriate."""
        return await _explain(guard.customer_context(customer))

    @server.tool()
    async def propose_reminder(
        customer: CustomerRef,
        tone: Literal["friendly", "firm"],
        body: Annotated[
            str,
            Field(
                description="Letter text in the customer's language. Must contain {{invoices}} "
                "once; may contain {{customer}}, {{total}} and {{company}}. No digits or links."
            ),
        ],
        reason: Reason,
    ) -> str:
        """Propose a payment reminder. A person reads it and decides whether it is sent."""
        item = await _explain(guard.propose_reminder(customer, tone, body, reason))
        return f"Proposal {item} is waiting for approval."

    @server.tool()
    async def escalate(customer: CustomerRef, reason: Reason) -> str:
        """Hand a customer over to a person, for example because of a dispute."""
        item = await _explain(guard.escalate(customer, reason))
        return f"Escalation {item} is waiting for a person."

    return server


async def _explain[T](call: Awaitable[T]) -> T:
    """Turn expected failures into messages the model can read and react to."""
    try:
        return await call
    except (PolicyViolation, OdooError) as exc:
        raise ToolError(str(exc)) from exc
