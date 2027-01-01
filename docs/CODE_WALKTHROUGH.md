# Code walkthrough

One run from start to sent email, in the order the code executes. Read it with the files open.

## 1. The guard starts: `guard/main.py`

`create_app` reads the settings and the policy, opens the database and connects to Odoo (or to
`DemoOdoo`). It puts three things into one web server: pages for people (`/`), the agent API (`/agent`)
and the MCP server (`/mcp`). `AgentToken` checks the token for the last two before any other code runs.

On start, `guard.recover()` looks for letters that were being sent during a crash. A background task calls
`guard.watch()` every 30 seconds.

## 2. The agent asks for work: `agent/worker.py`

`Worker.forever` calls `POST /agent/tick` every ten seconds. The answer comes from `Guard.tick`:

- it stores the time as a sign of life;
- if a run is still marked as running, the agent must have died, because a busy agent says so;
- `_next_trigger` compares the clock with the schedule (`guard/schedule.py`) and the earlier runs;
- `_nothing_to_do` looks into Odoo first. Without new work the run ends here, and no model is called;
- the monthly budget is checked before a new run starts.

With a `run_id`, `run_once` starts two tasks: the work itself, and a watcher that keeps sending ticks and cancels
the work when a person pauses. Whatever happens, `_report` tells the guard how it ended.

## 3. The model works: `agent/loop.py`

`AgentRun.execute` is the complete agent loop, about 30 lines:

1. check the step and cost limits;
2. send the conversation to the model;
3. add its answer to the conversation, unchanged;
4. no tool call? Then this is the final summary, and the run is over;
5. otherwise run the tools and add their results.

A refused tool call goes back to the model as an error text such as *"not allowed for this
customer: the total is above the limit"*, so it can choose something else.

`agent/llm.py` holds the only code that knows a model provider. `create_llm` picks Claude, OpenRouter or the stand-in, depending on the
key that is present (`agent/config.py`). `OpenRouterLLM` translates the conversation to the OpenAI format and back.

With Claude, every step repeats the conversation, so
`cache_control` is set and most of it is billed at the cache price. Only `tool_use` and `end_turn` are
accepted as endings. An answer cut off at the token limit could contain half a tool call.

## 4. A tool call arrives: `guard/tools.py` → `guard/service.py`

There are four tools: `list_overdue`, `customer_context`, `propose_reminder`, `escalate`.

`Guard.list_overdue` reads invoices, groups them by customer and adds `allowed_action`. That is the key idea:
**the rules say what is possible, the model chooses within them.** `_check_agent_action` checks the same rules
again when a proposal arrives, since the model may ignore what it was told.

On the way to Odoo, `OdooClient.search_read` calls `policy.check_read` with the model and every field name.
On the way back, `privacy.py` replaces the customer with a pseudonym and masks emails, phone numbers,
links, IBANs and the customer's name in the notes.

## 5. The letter: `agent/writer.py` and `guard/letter.py`

The model calls `remind_customer` with a tone and a *brief*, not with a text. `Writer` turns this into a letter,
from a template or with a cheap model behind an LLM gateway. The agent then sends it to the guard as `propose_reminder`.

`check_body` refuses digits, links, email addresses, legal threats and unknown placeholders. The text contains
`{{total}}`, never an amount, because `render` fills in the figures from Odoo.

## 6. A person decides: `guard/web.py` → `Guard.approve`

The page shows the letter exactly as it will be sent. `approve` then does, in this order:

1. check the (possibly edited) text again;
2. claim the item with `UPDATE … WHERE status = 'pending'`. Only one of two clicks can succeed;
3. read the invoices again. If one was paid or changed, stop: `outdated`;
4. send with the second Odoo key, once;
5. store the result. A lost connection becomes `unknown`, not a retry.

## 7. Everything is recorded: `guard/store.py`

`audit` writes who did what and when. Each row contains a hash of itself and of the previous row, so a changed row
breaks the chain. Triggers refuse updates and deletes.

## Tests worth reading first

| Test | Shows |
|---|---|
| `test_agent.py::test_hostile_model_achieves_nothing` | A model that tries everything forbidden |
| `test_agent.py::test_complete_run_and_what_the_model_got_to_see` | No personal data in the conversation |
| `test_approval.py::test_double_click_sends_once` | Five approvals at once, one email |
| `test_operations.py::test_agent_restart_is_noticed_and_the_run_repeated_later` | Crash recovery |
