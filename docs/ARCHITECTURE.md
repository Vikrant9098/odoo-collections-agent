# Architecture

## Two processes, split by trust

A language model can be wrong or be manipulated by text it reads. So the process that talks to it
holds nothing worth stealing, and every action passes through a process that does not trust it.

| | Agent | Guard |
|---|---|---|
| Talks to | the model, the guard | Odoo, people, the agent |
| Holds | model key, guard token | Odoo keys, session secret, database |
| Decides | which allowed action fits a customer | what is allowed, when to work, what is sent |
| State | none | SQLite file |
| If it is taken over | can propose letters, which a person reads | everything is lost: keep it small |

## One run

```mermaid
sequenceDiagram
    participant A as Agent
    participant G as Guard
    participant O as Odoo
    participant M as Claude
    loop every 10 seconds
        A->>G: tick (idle)
    end
    G-->>A: run_id (it is time, and there is new work)
    A->>M: tools + "work through today's invoices"
    M-->>A: list_overdue
    A->>G: list_overdue (MCP)
    G->>O: search_read, read-only key
    G-->>A: C-7K2QXM, 38 days, allowed: remind
    A->>M: result
    M-->>A: customer_context, then remind_customer or escalate
    A->>G: propose_reminder
    G->>G: check rules and text, store
    A->>G: run report: steps, tokens, cost
```

During a run the agent keeps sending ticks. The answer tells it to stop when a person pressed *Pause*.

## Life of a proposal

```mermaid
stateDiagram-v2
    [*] --> pending: agent proposes
    pending --> rejected: person rejects
    pending --> expired: 3 days pass
    pending --> sending: person approves
    sending --> sent: Odoo confirms
    sending --> outdated: an invoice was paid or changed
    sending --> pending: Odoo refused, nothing sent
    sending --> unknown: connection lost or guard crashed
    unknown --> sent: person checked Odoo
    unknown --> rejected: person checked Odoo
```

Escalations are simpler: `pending` → `resolved`.

`unknown` is the important one. After a lost connection nobody can know whether Odoo sent the
email. Repeating could send it twice, so the system stops and asks a person.

## What happens when something fails

| Failure | Reaction |
|---|---|
| Agent process dies | Docker restarts it. Its first idle tick shows the guard that the run was interrupted: alert, then a new attempt after 10 minutes, at most 3 per day (with an interval: at the next interval) |
| Host is off at the planned time | Daily: the run starts when it is back on the same day. Interval: it starts at once |
| Model stops before every customer has a decision | It is told once which ones are missing. If some are still ignored, the run counts as failed and the next one repeats them |
| Interval runs keep failing | From the second failure in a row the interval doubles, up to a day |
| Agent is silent for 5 minutes | Alert, and another one when it returns |
| Guard restarts | The agent keeps asking. Items in `sending` become `unknown`, with an alert |
| Model API overloaded | The SDK retries four times, then the run fails and is repeated later |
| Model refuses or its answer is cut off | The run fails, nothing incomplete is used |
| Model never finishes | Limits: 40 steps, $1.00, 15 minutes per run |
| Month becomes expensive | No new runs above $20 per month, alert |
| Odoo unreachable | Reads are tried three times, sending never |
| Gateway for wording is down | A fixed template is used |

A repeated run does no harm: a customer with an open or recent item is `wait` and is skipped.

## Data

One SQLite file with `items`, `runs`, `audit` and `state`. It contains pseudonyms, Odoo ids, amounts,
invoice numbers and letter texts with placeholders. Names and email addresses are read from Odoo when
a page is shown and are not stored. What a person types into a note field is stored as typed.
