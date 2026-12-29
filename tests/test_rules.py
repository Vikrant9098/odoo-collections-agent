"""What the agent must never be able to do, whatever the model says."""

import pytest

from guard import letter, privacy
from guard.policy import PolicyViolation
from guard.tools import build_tools
from tests.conftest import BODY


async def test_the_model_has_exactly_these_tools(h):
    tools = await build_tools(h.guard).list_tools()
    # A new tool must be a conscious decision: this list is the agent's whole reach.
    assert {t.name for t in tools} == {
        "list_overdue",
        "customer_context",
        "propose_reminder",
        "escalate",
    }


async def test_proposing_sends_nothing(h):
    await h.propose()
    assert h.odoo.sent == []


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        ("account.move", ["narration"]),
        ("account.move", []),  # Odoo would return every field
        ("res.partner", ["name", "vat"]),
        ("res.users", ["login"]),
        ("hr.employee", ["name"]),
    ],
)
async def test_reading_outside_the_policy_is_refused(h, model, fields):
    with pytest.raises(PolicyViolation):
        await h.odoo.search_read(model, [], fields)


@pytest.mark.parametrize("method", ["write", "unlink", "button_cancel", "action_post"])
def test_every_other_method_is_refused(h, method):
    with pytest.raises(PolicyViolation):
        h.policy.check_write("account.move", method)


@pytest.mark.parametrize(
    ("customer", "why"),
    [
        ("Grand Hotel Corail", "above the limit"),
        ("Petit Marin SARL", "no email"),
    ],
)
async def test_rules_force_escalation(h, customer, why):
    with pytest.raises(PolicyViolation, match=why):
        await h.propose(customer)
    await h.guard.escalate(await h.ref(customer), "needs a person")


async def test_recent_debts_are_not_listed(h):
    names = {c.partner["name"] for c in await h.guard._overdue()}
    assert "Kothrud Books" not in names and len(names) == 7


async def test_unknown_customer_cannot_be_read(h):
    with pytest.raises(PolicyViolation):
        await h.guard.customer_context("C-AAAAAA")


async def test_one_open_item_per_customer_and_a_daily_limit(h):
    await h.propose()
    with pytest.raises(PolicyViolation, match="already waiting"):
        await h.propose()
    object.__setattr__(h.policy.limits, "max_proposals_per_day", 1)
    with pytest.raises(PolicyViolation, match="daily limit"):
        await h.propose("Deccan Spice Traders")


@pytest.mark.parametrize(
    "text",
    [
        "Pay to IBAN FR76 now",
        "Pay within seven days: https://pay.example",
        "Write to me@attacker.example",
        "Otherwise we will see you in court",
        "Dernier avis avant mise en demeure",
        "{{bank_account}}",
        "{{invoices}}",  # twice
    ],
)
def test_dangerous_letters_are_refused(h, text):
    with pytest.raises(PolicyViolation):
        letter.check_body(f"{BODY}\n{text}", h.policy)


def test_facts_are_escaped_and_expanded_once():
    subject, html = letter.render(
        BODY + "<script>",
        customer="<b>{{company}}</b>",
        company="Maison Lumen",
        currency="EUR",
        lang="fr",
        invoices=[{"name": "INV/1", "due": "2026-11-21", "amount": 2350.5}],
    )
    assert subject == "Rappel de paiement - Maison Lumen"
    assert "&lt;b&gt;{{company}}&lt;/b&gt;" in html and "<script>" not in html
    assert "21/11/2026" in html and "2\u202f350,50 EUR" in html


def test_scrubbing_removes_identifiers():
    text = privacy.scrub(
        "<p>ACME Sarl (jo@acme.example, +33 6 12 34 56 78) pays from FR76 3000 6000 0112 3456 "
        "7890 189, see https://acme.example/x. Dispute since 12 days.</p>",
        ["Acme SARL"],
    )
    assert text == (
        "[customer] ([email], [number]) pays from [iban], see [link] Dispute since 12 days."
    )


def test_pseudonyms_are_stable_and_need_the_secret():
    assert privacy.pseudonym(7, "a") == privacy.pseudonym(7, "a")
    assert (
        len({privacy.pseudonym(7, "a"), privacy.pseudonym(8, "a"), privacy.pseudonym(7, "b")}) == 3
    )
