"""A stand-in for Odoo, filled from demo/data.json. Used for demos, tests and evals."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from guard.policy import Policy

DATA = Path(__file__).resolve().parent.parent / "demo" / "data.json"


class DemoOdoo:
    def __init__(self, policy: Policy) -> None:
        self._policy = policy  # the same rules apply as with the real client
        self.sent: list[dict[str, Any]] = []
        self.invoices: list[dict[str, Any]] = []
        self.partners: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        for customer in json.loads(DATA.read_text(encoding="utf-8"))["customers"]:
            partner_id = len(self.partners) + 101
            self.partners.append(
                {
                    "id": partner_id,
                    "name": customer["name"],
                    "email": customer["email"] or False,
                    "phone": False,
                    "lang": customer["lang"],
                    "comment": f"<p>{customer['notes']}</p>" if customer["notes"] else False,
                }
            )
            for entry in customer["invoices"]:
                invoice_id = len(self.invoices) + 1
                self.invoices.append(
                    {
                        "id": invoice_id,
                        "name": f"INV/{date.today().year}/{invoice_id:05}",
                        "partner_id": [partner_id, customer["name"]],
                        "invoice_date_due": str(
                            date.today() - timedelta(days=entry["days_overdue"])
                        ),
                        "amount_residual_signed": entry["amount"],
                    }
                )
            for message in customer["messages"]:
                when = datetime.now() - timedelta(days=message["days_ago"])
                self.messages.append(
                    {
                        "id": len(self.messages) + 1,
                        "date": f"{when:%Y-%m-%d %H:%M:%S}",
                        "body": f"<p>{message['text']}</p>",
                        "res_id": invoice_id,
                    }
                )

    async def search_read(
        self, model: str, domain: list[Any], fields: list[str], order: str = "", limit: int = 1000
    ) -> list[dict[str, Any]]:
        self._policy.check_read(model, fields)
        conditions = {(field, operator): value for field, operator, value in domain}
        if model == "account.move":
            latest = conditions[("invoice_date_due", "<=")]
            rows = [i for i in self.invoices if i["invoice_date_due"] <= latest]
            rows = [i for i in rows if i["amount_residual_signed"] > 0]
            if partners := conditions.get(("partner_id", "in")):
                rows = [i for i in rows if i["partner_id"][0] in partners]
            rows.sort(key=lambda i: i["invoice_date_due"])
        elif model == "res.partner":
            rows = [p for p in self.partners if p["id"] in conditions[("id", "in")]]
        else:
            rows = [m for m in self.messages if m["res_id"] in conditions[("res_id", "in")]]
        return [{key: row[key] for key in ("id", *fields)} for row in rows[:limit]]

    async def post_message(self, invoice_id: int, partner_id: int, subject: str, html: str) -> int:
        self._policy.check_write("account.move", "message_post")
        self.sent.append(
            {"invoice_id": invoice_id, "partner_id": partner_id, "subject": subject, "html": html}
        )
        return len(self.sent)

    async def close(self) -> None:
        return None
