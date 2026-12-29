"""Prepare a TEST Odoo 20 database: demo invoices and two restricted API users.

Runs inside "odoo shell", which provides the variable ``env``. Started by demo/seed.sh.
Prints the two API keys as KEY=VALUE lines.

* agent-reader : read-only API key. Odoo itself refuses every write made with it.
* agent-sender : may read invoices and post messages on them, but not change them.
"""

import json
from datetime import date, datetime, timedelta

with open("/demo/data.json", encoding="utf-8") as handle:
    data = json.load(handle)

env.ref("base.EUR").active = True
if not env["account.move"].search_count([]):
    env.company.currency_id = env.ref("base.EUR")
env.company.name = data["company"]
env.company.email = "billing@maison-lumen.example"
env["res.lang"]._activate_lang("fr_FR")
env["ir.config_parameter"].set_str("web.base.url", "http://localhost:8069")

# Outgoing mail goes to Mailpit, a local mailbox: nothing leaves this machine.
if not env["ir.mail_server"].search_count([("name", "=", "mailpit")]):
    env["ir.mail_server"].create(
        {"name": "mailpit", "smtp_host": "mailpit", "smtp_port": 1025, "smtp_encryption": "none"}
    )

if not env["account.journal"].search_count([("type", "=", "sale")]):
    env["account.chart.template"].try_loading("generic_coa", company=env.company)
service = env["product.product"].search([("name", "=", "Lighting service")], limit=1)
service = service or env["product.product"].create({"name": "Lighting service", "type": "service"})

for customer in data["customers"]:
    if env["res.partner"].search_count([("name", "=", customer["name"])]):
        continue  # already seeded
    partner = env["res.partner"].create(
        {
            "name": customer["name"],
            "is_company": True,
            "email": customer["email"] or False,
            "lang": customer["lang"],
            "comment": customer["notes"],
        }
    )
    for entry in customer["invoices"]:
        due = date.today() - timedelta(days=entry["days_overdue"])
        move = env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": partner.id,
                "invoice_date": due - timedelta(days=30),
                "invoice_date_due": due,
                "invoice_payment_term_id": False,
                "invoice_line_ids": [
                    (0, 0, {"product_id": service.id, "price_unit": entry["amount"], "tax_ids": []})
                ],
            }
        )
        move.action_post()
    for message in customer["messages"]:
        note = move.message_post(
            body=message["text"], message_type="comment", subtype_xmlid="mail.mt_note"
        )
        note.date = datetime.now() - timedelta(days=message["days_ago"])

for login, readonly in (("agent-reader", True), ("agent-sender", False)):
    user = env["res.users"].search([("login", "=", login)])
    if not user:
        groups = env.ref("base.group_user") + env.ref("account.group_account_readonly")
        user = env["res.users"].create(
            {
                "name": "Collections agent" if login == "agent-sender" else "Collections reader",
                "login": login,
                "email": "billing@maison-lumen.example",
                "group_ids": [(6, 0, groups.ids)],
            }
        )
    env["res.users.apikeys"].sudo().search([("user_id", "=", user.id)]).unlink()
    expires = datetime.now() + timedelta(days=90)
    key = env(user=user.id)["res.users.apikeys"].sudo()._generate(
        "rpc", "collections-agent", expires, readonly=readonly
    )
    name = "ODOO_READER_KEY" if readonly else "ODOO_SENDER_KEY"
    print(f"{name}={key}")
env.cr.commit()
