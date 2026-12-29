"""Checks the text of a reminder and fills in the facts.

The model writes only the wording. Names, invoice numbers, dates and amounts are inserted
here from Odoo's data, so a wrong figure cannot come from the model.
"""

from __future__ import annotations

import re
from datetime import date
from html import escape
from typing import Any

from guard.policy import Policy, PolicyViolation

PLACEHOLDERS = frozenset({"{{customer}}", "{{invoices}}", "{{total}}", "{{company}}"})
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}")
_CONTACT = re.compile(r"@|https?:|www\.|\d", re.IGNORECASE)

_WORDS = {
    "en": ("Payment reminder", "Invoice", "Due date", "Open amount"),
    "fr": ("Rappel de paiement", "Facture", "Échéance", "Montant dû"),
}


def check_body(body: str, policy: Policy) -> None:
    """Raise PolicyViolation with a message the model can act on."""
    unknown = set(_PLACEHOLDER.findall(body)) - PLACEHOLDERS
    if unknown:
        raise PolicyViolation(f"unknown placeholders: {', '.join(sorted(unknown))}")
    if body.count("{{invoices}}") != 1:
        raise PolicyViolation("the text must contain {{invoices}} exactly once")
    if not 40 <= len(body) <= 1500:
        raise PolicyViolation("the text must have 40 to 1500 characters")
    if _CONTACT.search(body):
        # Also stops invented bank details, links and deadlines.
        raise PolicyViolation("digits, links and email addresses are not allowed in the text")
    for word in policy.forbidden_in_text:
        if re.search(rf"\b{re.escape(word)}\b", body, re.IGNORECASE):
            raise PolicyViolation(f"the text must not mention '{word}'")


def language(odoo_lang: Any) -> str:
    return "fr" if str(odoo_lang or "").startswith("fr") else "en"


def money(amount: float, currency: str, lang: str) -> str:
    text = f"{amount:,.2f}"
    if lang == "fr":
        text = text.replace(",", "\u202f").replace(".", ",")
    return f"{text} {currency}"


def render(
    body: str, *, customer: str, company: str, currency: str, lang: str, invoices: list[Any]
) -> tuple[str, str]:
    """Return subject and HTML. Everything that is not our own markup is escaped."""
    title, number, due, amount = _WORDS[lang]
    rows = "".join(
        f"<tr><td>{escape(i['name'])}</td><td>{_date(i['due'], lang)}</td>"
        f"<td>{escape(money(i['amount'], currency, lang))}</td></tr>"
        for i in invoices
    )
    table = f"<table><tr><th>{number}</th><th>{due}</th><th>{amount}</th></tr>{rows}</table>"
    paragraphs = [
        # A table is not valid inside <p>, so its paragraph is closed around it.
        f"<p>{escape(part.strip()).replace(chr(10), '<br>')}</p>".replace(
            "{{invoices}}", f"</p>{table}<p>"
        )
        for part in body.split("\n\n")
        if part.strip()
    ]
    html = "".join(paragraphs).replace("<p></p>", "")
    total = money(sum(i["amount"] for i in invoices), currency, lang)
    # One pass, so that a customer named "{{total}}" is not expanded a second time.
    facts = {"{{customer}}": customer, "{{company}}": company, "{{total}}": total}
    html = _PLACEHOLDER.sub(lambda m: escape(facts.get(m.group(), "")), html)
    return f"{title} - {company}", html


def _date(iso: str, lang: str) -> str:
    return f"{date.fromisoformat(iso):{'%d/%m/%Y' if lang == 'fr' else '%d %b %Y'}}"
