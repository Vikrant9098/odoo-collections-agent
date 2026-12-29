import json

import httpx
import pytest

from guard.odoo import DeliveryUnknown, OdooClient, OdooError
from guard.policy import PolicyViolation
from tests.conftest import ROOT, Policy


def client(handler):
    policy = Policy.load(ROOT / "policy.yaml")
    transport = httpx.MockTransport(handler)
    return OdooClient("http://odoo", "prod", "reader", "sender", policy, transport)


async def test_reading_and_sending_use_different_keys():
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers["authorization"]))
        assert request.headers["x-odoo-database"] == "prod"
        return httpx.Response(200, json=[42])

    odoo = client(handler)
    await odoo.search_read("res.partner", [], ["name"])
    assert await odoo.post_message(1, 2, "s", "<p>x</p>") == 42
    assert seen == [
        ("/json/2/res.partner/search_read", "bearer reader"),
        ("/json/2/account.move/message_post", "bearer sender"),
    ]


async def test_policy_is_checked_before_any_request():
    def handler(_):
        raise AssertionError("no request expected")

    with pytest.raises(PolicyViolation):
        await client(handler).search_read("res.users", [], ["login"])


async def test_errors_do_not_leak_the_traceback():
    body = {"name": "odoo.exceptions.AccessError", "message": "secret", "debug": "Traceback"}
    odoo = client(lambda _: httpx.Response(403, content=json.dumps(body)))
    with pytest.raises(OdooError) as error:
        await odoo.search_read("res.partner", [], ["name"])
    assert str(error.value) == "Odoo returned HTTP 403 odoo.exceptions.AccessError"


async def test_reads_are_retried_but_sending_never(monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr("guard.odoo.asyncio.sleep", no_wait)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        raise httpx.ReadTimeout("slow")

    with pytest.raises(OdooError):
        await client(handler).search_read("res.partner", [], ["name"])
    assert len(calls) == 3
    calls.clear()
    with pytest.raises(DeliveryUnknown):
        await client(handler).post_message(1, 2, "s", "x")
    assert len(calls) == 1
