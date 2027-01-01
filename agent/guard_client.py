"""Connection to the guard: its MCP tools, and the calls that report progress."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import httpx2  # the HTTP library of the MCP SDK
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


class McpTools:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def list(self) -> list[dict[str, Any]]:
        listed = await self._client.list_tools()
        return [
            {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
            for t in listed.tools
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        result = await self._client.call_tool(name, arguments)
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if not result.is_error and result.structured_content is not None:
            # A list arrives as one text block per element; the structured form is one document.
            text = json.dumps(result.structured_content, ensure_ascii=False)
        return text or "(empty)", bool(result.is_error)


class GuardClient:
    def __init__(self, url: str, token: str) -> None:
        self._url = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}"}
        # A tick may take a while: the guard looks into Odoo before it starts a run.
        self._http = httpx.AsyncClient(base_url=self._url, headers=self._headers, timeout=150)

    async def tick(self, busy: bool) -> dict[str, Any]:
        response = await self._http.post("/agent/tick", json={"busy": busy})
        response.raise_for_status()
        return dict(response.json())

    async def report(self, run_id: int, **result: Any) -> None:
        (await self._http.post(f"/agent/runs/{run_id}", json=result)).raise_for_status()

    async def report_call(self, run_id: int, **call: Any) -> None:
        response = await self._http.post(f"/agent/runs/{run_id}/calls", json=call, timeout=10)
        response.raise_for_status()

    @asynccontextmanager
    async def tools(self) -> AsyncIterator[McpTools]:
        async with httpx2.AsyncClient(headers=self._headers, timeout=60) as http:
            transport = streamable_http_client(f"{self._url}/mcp", http_client=http)
            async with Client(transport) as client:
                yield McpTools(client)

    async def close(self) -> None:
        await self._http.aclose()
