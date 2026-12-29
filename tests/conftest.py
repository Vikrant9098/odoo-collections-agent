from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from guard.config import Settings
from guard.demo_odoo import DemoOdoo
from guard.policy import Policy
from guard.service import Guard
from guard.store import Store

ROOT = Path(__file__).resolve().parent.parent
BODY = "Hello {{customer}},\n\nplease look at this:\n\n{{invoices}}\n\nThank you, {{company}}"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, policy_file=ROOT / "policy.yaml", run_days="")


class Harness:
    """A guard with the demo Odoo, plus shortcuts for tests."""

    def __init__(self, settings: Settings) -> None:
        self.policy = Policy.load(settings.policy_file)
        self.odoo = DemoOdoo(self.policy)
        self.store = Store(settings.data_dir / "guard.db")
        self.alerts: list[str] = []

        async def alert(text: str) -> None:
            self.alerts.append(text)

        self.guard = Guard(settings, self.policy, self.store, self.odoo, alert)

    async def ref(self, name: str) -> str:
        customers = await self.guard._overdue()
        return next(c.ref for c in customers if c.partner["name"] == name)

    async def propose(self, name: str = "Fournil des Halles", body: str = BODY) -> int:
        return await self.guard.propose_reminder(await self.ref(name), "friendly", body, "why")

    def status(self, item_id: int) -> str:
        return str(self.guard._item(item_id)["status"])

    def age(self, table: str, column: str, **delta: float) -> None:
        """Pretend that everything in a table happened earlier."""
        moved = (datetime.now(UTC) - timedelta(**delta)).isoformat(timespec="seconds")
        self.store._db.execute(f"UPDATE {table} SET {column} = ?", (moved,))  # noqa: S608


@pytest.fixture
def h(settings: Settings) -> Iterator[Harness]:
    harness = Harness(settings)
    yield harness
    harness.store.close()


@pytest.fixture
def serve() -> Iterator[Callable[[Any], str]]:
    """Run an ASGI app on a real port, because the SDKs are tested over real HTTP."""
    servers: list[tuple[uvicorn.Server, threading.Thread]] = []

    def start(app: Any) -> str:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
        thread = threading.Thread(target=server.run)
        thread.start()
        servers.append((server, thread))
        while not server.started:
            time.sleep(0.01)
        return f"http://127.0.0.1:{port}"

    yield start
    for server, thread in servers:
        server.should_exit = True
        thread.join()
