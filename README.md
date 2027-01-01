# Odoo Collections Agent

An AI agent that looks after overdue invoices in Odoo, on its own, once a day or every few minutes. It reads
the invoices, understands the notes, drafts a reminder in the customer's language, or hands the case to a
person. **Nothing is sent until a person approves it.**

![Approval page](docs/images/approvals.png)

The agent is the easy half. This project is mostly about the other half: what the agent can
never do, what the model never gets to see, and what happens when something breaks at 3 a.m.

## How it works

```mermaid
flowchart LR
    M["Claude or<br/>OpenRouter"] <-->|"masked data only"| A
    A["Agent<br/><i>model key</i><br/>no Odoo key, no database"] <-->|"MCP: 4 tools, none sends"| G
    G["Guard<br/><i>Odoo keys</i><br/>rules, schedule, audit log"] -->|read-only key| O[(Odoo)]
    P([Person]) -->|"approve / reject / pause"| G
    G -->|"sending key, after approval"| O
    O -->|email| C([Customer])
```

1. The **guard** decides that it is time to work. The **agent** picks the run up.
2. The model lists overdue customers. It sees `C-7K2QXM`, never a name, email or phone number.
3. For each customer it reads the notes, then prepares a reminder or escalates.
4. The guard checks every proposal against [`policy.yaml`](policy.yaml) and stores it.
5. A person approves. The guard checks that nothing was paid meanwhile, fills in the real figures
   and sends the letter through Odoo, at most once.

## Try it in two minutes

You need only [Docker](https://www.docker.com/products/docker-desktop/). No accounts, no keys, no cost.

```bash
docker compose up --build
```

Open <http://localhost:8080>, sign in with `demo` / `demo` and click **Run agent now**. Eight
invented customers are built in, among them a dispute, a missing email address and a note that
tries to take over the agent (`Brightline Studio`).

By default a **scripted stand-in** replaces the model. It shows the complete process for free, but it
is not AI. Put a **Claude** or a free **OpenRouter** key into `.env` and the agent uses it: see [docs/SETUP.md](docs/SETUP.md). The same
guide starts a **real Odoo 20** with a local mailbox.

Every run has its own page with the decisions, the reasons and each step:

![One run](docs/images/run.png)

## What it demonstrates

| Topic | How | Where |
|---|---|---|
| Least privilege | Two processes, two Odoo keys, field-level allowlist | [`guard/odoo.py`](guard/odoo.py), [`policy.yaml`](policy.yaml) |
| Human approval | Exact text approved, atomic claim, re-check before sending | [`guard/service.py`](guard/service.py) |
| Anonymisation | Pseudonyms and scrubbing before anything reaches the model | [`guard/privacy.py`](guard/privacy.py) |
| Prompt injection | The model has no dangerous tool and cannot write figures or links | [`guard/letter.py`](guard/letter.py) |
| Runs unattended | Schedule set on a page, catch-up, retries, crash recovery, alerts, backups | [`guard/service.py`](guard/service.py), [`agent/worker.py`](agent/worker.py) |
| Cost control | No model call without new work, limits per run and per month, prompt caching, cheap model for wording | [`agent/loop.py`](agent/loop.py), [`agent/writer.py`](agent/writer.py) |
| Audit | Append-only log, chained with hashes | [`guard/store.py`](guard/store.py) |
| MCP | The tools work with any MCP client, also Claude Code | [`guard/tools.py`](guard/tools.py) |

## What was tested, and what was not

| | |
|---|---|
| ✅ Automated tests | Rules, exactly-once sending, crashes, budget, a hostile model, no personal data in the conversation |
| ✅ Real Odoo 20 | Complete path in containers: read, propose, approve, email received in a local mailbox |
| ✅ Crash | Both processes killed with `kill -9`, the agent in the middle of a run: restarted, alerted and repeated without help |
| ⚠️ Real models | Claude and OpenRouter are tested against stand-in servers. **Not yet run against the live APIs** |
| ⚠️ Long-term operation | Not yet run for days or with a real client |

Known limits: names of people inside free-text notes are not recognised by the masking, there is
one approver account, and letters exist in French and English only. More in
[docs/SECURITY.md](docs/SECURITY.md#known-limits).

## Project structure

```
agent/            Talks to the model. Has no Odoo key.
  trace.py          one record per request to the model service
  worker.py         always-on process: asks for work, reports the result
  loop.py           the tool loop, its limits and the system prompt
  llm.py            Claude, OpenRouter, and the scripted stand-in
  writer.py         letter wording: templates or a cheap model behind a gateway
  guard_client.py   MCP and HTTP connection to the guard
guard/            Holds the Odoo keys and enforces the rules.
  service.py        proposals, approvals, schedule, watchdog
  schedule.py       when the agent runs, changed on the Schedule page
  policy.py         allowlist from policy.yaml
  tools.py          the four MCP tools
  privacy.py        pseudonyms and scrubbing
  letter.py         text checks, figures filled in
  odoo.py           JSON-2 client          demo_odoo.py  built-in stand-in
  store.py          SQLite, audit log, backup
  web.py            approval pages and agent API
evals/            Does the model decide correctly?
tests/            Automated tests
demo/             Invented customers, and a script that fills a test Odoo
policy.yaml       What the agent may read, write and never touch
```

## Documentation

| Document | Content |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Components, life of a proposal, failure handling |
| [CODE_WALKTHROUGH](docs/CODE_WALKTHROUGH.md) | One run followed through the code, file by file |
| [SECURITY](docs/SECURITY.md) | What the agent must never do, threats, known limits |
| [SETUP](docs/SETUP.md) | Demo, real models, real Odoo, gateway, development |
| [OPERATIONS](docs/OPERATIONS.md) | Running it 24/7, incidents, backup and restore |
| [DESIGN_DECISIONS](docs/DESIGN_DECISIONS.md) | Why it is built this way, and when Odoo's own agent is enough |

## License

[MIT](LICENSE)
