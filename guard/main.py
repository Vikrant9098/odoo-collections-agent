"""Starts the guard: web pages, agent API, MCP tools and the background watch."""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from guard import web
from guard.config import Settings
from guard.demo_odoo import DemoOdoo
from guard.odoo import Odoo, OdooClient
from guard.policy import Policy
from guard.service import Alert, Guard
from guard.store import Store
from guard.tools import build_tools

logger = logging.getLogger(__name__)


class AgentToken:
    """Everything below /mcp and /agent needs the agent's token."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self._app, self._expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        area = scope.get("path", "").lstrip("/").split("/")[0]
        if scope["type"] == "http" and area in {"mcp", "agent"}:
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self._expected):
                await JSONResponse({"detail": "invalid token"}, 401)(scope, receive, send)
                return
        await self._app(scope, receive, send)


def webhook_alert(url: str) -> Alert:
    async def alert(text: str) -> None:
        # Alerts contain item and run numbers only, never client data.
        logger.warning("ALERT %s", text)
        if url:
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    (await client.post(url, json={"text": f"Collections agent: {text}"}))
            except httpx.HTTPError as exc:
                logger.error("alert could not be delivered: %s", type(exc).__name__)

    return alert


def create_app(settings: Settings | None = None, odoo: Odoo | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = settings or Settings()
    policy = Policy.load(settings.policy_file)
    if odoo is None:
        odoo = (
            DemoOdoo(policy)
            if settings.odoo_mode == "demo"
            else OdooClient(
                settings.odoo_url,
                settings.odoo_database,
                settings.odoo_reader_key.get_secret_value(),
                settings.odoo_sender_key.get_secret_value(),
                policy,
            )
        )
    store = Store(settings.data_dir / "guard.db")
    guard = Guard(
        settings, policy, store, odoo, webhook_alert(settings.alert_webhook.get_secret_value())
    )
    tools = build_tools(guard)
    mcp_app = tools.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # The Host check protects servers without authentication from browsers. This one
        # requires a token, and its host name depends on the deployment.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await guard.recover()
        watcher = asyncio.create_task(_watch(guard))
        async with tools.session_manager.run():
            yield
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
        await odoo.close()
        store.close()

    # The interactive API docs are off: this service has a small, private API.
    app = FastAPI(title="Collections guard", lifespan=lifespan, openapi_url=None)
    app.state.guard = guard
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"))
    app.mount("/", mcp_app)  # serves /mcp; mounted last, so it cannot hide other routes
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret.get_secret_value(),
        max_age=8 * 3600,
        same_site="strict",
        https_only=settings.environment == "production",
    )
    app.add_middleware(AgentToken, token=settings.agent_token.get_secret_value())

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(web.LoginRequired)
    async def to_login(_: Request, __: web.LoginRequired) -> Response:
        return RedirectResponse("/login", status_code=303)

    return app


async def _watch(guard: Guard) -> None:
    while True:
        try:
            await guard.watch()
        except Exception:
            logger.exception("the background check failed")
        await asyncio.sleep(30)
