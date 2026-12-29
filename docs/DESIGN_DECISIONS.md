# Design decisions

## Why not simply use the agent in Odoo?

It should be the first option to check. An agent inside Odoo has the data, the users and the rights already, and there is nothing to host.

| Odoo's own agent is enough when | Build your own when |
|---|---|
| a user is present and sees the result | it works alone and must report when it fails |
| the data may go to the configured provider as it is | names must be masked first |
| Odoo's user rights describe the limits | limits are finer: fields, amounts, words, frequency |
| the process stays inside Odoo | several systems, your own model choice or budget are needed |

For *"draft a reminder for this invoice"*, use Odoo. This project covers the second column. The price is a service that someone has to operate.

## Why not a normal script?

Finding overdue invoices is a query, and here it is one. A script fails at the notes: *"will pay when the replacement arrives"* means
don't send a reminder. The model does only this part. Everything that can be a rule is a rule.

## Why two processes?

With one process, any bug that leaks its memory or environment leaks the Odoo keys together with the model's conversation. Two processes make the statement
"the agent cannot send" true by construction. Cost: an extra container and an internal API.

## Why MCP between them?

The tools need a protocol anyway. With MCP, Claude Code or another client can use the same tools under the same rules, which helps when developing and when investigating.

## Why does the guard hold the schedule?

A cron job next to the agent would have to know about missed runs, retries, the budget and the pause button. The guard knows all that. The agent
stays without state and may die at any time.

## Why at most once, and not a retry?

Email cannot be made exactly-once across two systems. A missing reminder is found the next week. A duplicate one annoys a customer. So the
system prefers to ask.

## Why is the letter written separately?

Deciding needs judgement, wording does not. The split allows a strong model for the first and a cheap one, or a template, for the second. It also keeps
text generation replaceable: whatever writes the letter, the same checks apply.

## Why a hand-written loop instead of a framework?

The loop has about 30 lines, and its limits, error handling and cost count are the interesting part of an unattended agent. A framework such as LangGraph or the Claude Agent
SDK pays off with several cooperating agents, long conversations or many built-in tools. The guard would not change.

## Why SQLite?

One guard writes a few hundred rows a day. A backup is one file. PostgreSQL would be the next step for several guards or many clients in one installation.

## What would come next

1. A run of several weeks with real Claude on a test database, with the evaluation extended by every mistake.
2. Accounts for several approvers.
3. A local model that masks names in notes.
4. A second process, such as missing purchase receipts, to find out what a reusable kit needs. The guard's approval, audit and schedule are generic, `service.py` still
   mixes them with invoices.
