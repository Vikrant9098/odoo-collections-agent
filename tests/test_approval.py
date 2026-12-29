"""Sending happens at most once, only after approval, and only if nothing changed."""

import asyncio

import pytest

from guard.odoo import DeliveryUnknown, OdooError
from guard.policy import PolicyViolation
from tests.conftest import BODY


async def test_approved_letter_contains_the_facts(h):
    item = await h.propose("Deccan Spice Traders")
    assert await h.guard.approve(item, "asha", BODY) == "sent"
    (sent,) = h.odoo.sent
    assert "Deccan Spice Traders" in sent["html"] and "1,200.00 EUR" in sent["html"]
    assert "{{" not in sent["html"]


async def test_double_click_sends_once(h):
    item = await h.propose()
    results = await asyncio.gather(
        *(h.guard.approve(item, "asha", BODY) for _ in range(5)), return_exceptions=True
    )
    assert results.count("sent") == 1 and len(h.odoo.sent) == 1


async def test_paid_meanwhile_is_not_sent(h):
    item = await h.propose()
    h.odoo.invoices[0]["amount_residual_signed"] = 0.0
    assert await h.guard.approve(item, "asha", BODY) == "outdated"
    assert h.odoo.sent == []


async def test_partial_payment_needs_a_new_approval(h):
    item = await h.propose()
    h.odoo.invoices[0]["amount_residual_signed"] = 100.0
    assert await h.guard.approve(item, "asha", BODY) == "outdated"


async def test_lost_connection_is_never_repeated_automatically(h, monkeypatch):
    async def broken(*_):
        raise DeliveryUnknown("connection lost while sending")

    item = await h.propose()
    monkeypatch.setattr(h.odoo, "post_message", broken)
    assert await h.guard.approve(item, "asha", BODY) == "unknown"
    assert "check in Odoo" in h.alerts[0]
    with pytest.raises(PolicyViolation):
        await h.guard.approve(item, "asha", BODY)
    h.guard.confirm_delivery(item, "asha", was_sent=True)
    assert h.status(item) == "sent"


async def test_refused_by_odoo_can_be_tried_again(h, monkeypatch):
    async def down(*_):
        raise OdooError("Odoo is unreachable, nothing was sent")

    item = await h.propose()
    with monkeypatch.context() as patch:
        patch.setattr(h.odoo, "post_message", down)
        assert await h.guard.approve(item, "asha", BODY) == "pending"
    assert await h.guard.approve(item, "asha", BODY) == "sent"


async def test_crash_while_sending_is_shown_to_a_person(h):
    item = await h.propose()
    h.store.update("items", item, status="sending")
    await h.guard.recover()
    assert h.status(item) == "unknown" and len(h.alerts) == 1


async def test_old_proposals_expire(h):
    item = await h.propose()
    h.age("items", "created_at", days=4)
    with pytest.raises(PolicyViolation):
        await h.guard.approve(item, "asha", BODY)
    assert h.status(item) == "expired" and h.odoo.sent == []


async def test_edited_text_is_checked_too(h):
    item = await h.propose()
    with pytest.raises(PolicyViolation):
        await h.guard.approve(item, "asha", BODY + " See you in court.")
    assert h.status(item) == "pending"


async def test_pause_stops_reading_proposing_and_sending(h):
    ref, item = await h.ref("Deccan Spice Traders"), await h.propose()
    h.guard.pause("asha", True)
    for call in (
        h.guard.list_overdue(),
        h.guard.customer_context(ref),
        h.guard.escalate(ref, "x"),
        h.guard.approve(item, "asha", BODY),
    ):
        with pytest.raises(PolicyViolation, match="paused"):
            await call
    h.guard.pause("asha", False)
    assert await h.guard.approve(item, "asha", BODY) == "sent"


async def test_customer_is_left_alone_after_a_decision(h):
    item = await h.propose()
    h.guard.reject(item, "asha", "")
    with pytest.raises(PolicyViolation, match="less than 7 days"):
        await h.propose()
    h.age("items", "decided_at", days=8)
    await h.propose()


async def test_escalation_cannot_be_approved_as_a_letter(h):
    item = await h.guard.escalate(await h.ref("Atelier Marchand"), "dispute")
    with pytest.raises(PolicyViolation):
        await h.guard.approve(item, "asha", BODY)
    h.guard.resolve(item, "asha", "called them")
    assert h.status(item) == "resolved"
