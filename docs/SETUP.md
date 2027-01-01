# Setup

All commands are run in the project folder. They are the same in PowerShell and in a Linux or macOS shell unless stated.

## 1. Demo

```bash
docker compose up --build
```

<http://localhost:8080>, `demo` / `demo`. On a working day after 08:30 (Asia/Kolkata) the first run starts by itself. Choose another
time or an interval on the *Schedule* page. *Reset demo customers* on the same page gives the next run something to do again.

Stop with `Ctrl+C`. Remove the demo data as well:

```bash
docker compose down -v
```

## 2. Use a real model

Copy the example file:

```bash
cp .env.example .env
```

Fill in one key, or both. With `AGENT_LLM=auto` the agent uses whichever is present:

| Keys in `.env` | The agent uses |
|---|---|
| `AGENT_ANTHROPIC_API_KEY` | Claude |
| `AGENT_OPENROUTER_API_KEY` | OpenRouter |
| both | Claude |
| none | the scripted stand-in |

Restart, and check the choice in the log:

```bash
docker compose up -d
```

```bash
docker compose logs agent --tail 5
```

It says for example `agent ready, using openrouter: openrouter/free`.

**Claude** (paid, <https://platform.claude.com>). If you change `AGENT_MODEL`, also set `AGENT_INPUT_PRICE`, `AGENT_OUTPUT_PRICE`,
`AGENT_CACHE_WRITE_PRICE` and `AGENT_CACHE_READ_PRICE` (USD per million tokens). The budget depends on them.

**OpenRouter** (free models, <https://openrouter.ai/keys>). `openrouter/free` picks a free model for every step. For steadier results set
`AGENT_OPENROUTER_MODEL` to one model whose page lists *tools* as supported, for example `nvidia/nemotron-3-ultra-550b-a55b:free` (December 2026). Without credit, 50 requests a day are free. One run
needs about 16 when all demo customers are open, and none when there is nothing new. Failed requests count too. Free providers may store or train on what they receive: use them **only with the demo data**.

`AGENT_OPENROUTER_URL` can point to any other service with an OpenAI-compatible API and tool calls. Services that do not report a cost
count as free, so the budget cannot protect you there.

Before you rely on a model, check its decisions with the evaluation in [Development](#5-development).

## 3. Use a real Odoo 20 on your computer

This starts Odoo, its database and a mailbox that catches every email. The first start takes a few minutes.

```bash
docker compose -f docker-compose.yml -f docker-compose.odoo.yml up -d --wait odoo mailpit
```

Create the invented customers and the two API keys. Linux and macOS:

```bash
sh demo/seed.sh
```

Windows:

```powershell
powershell -ExecutionPolicy Bypass -File demo\seed.ps1
```

It prints two lines. Put them into `.env`, together with:

```
GUARD_ODOO_MODE=live
GUARD_ODOO_DATABASE=demo
GUARD_ODOO_READER_KEY=ro_...
GUARD_ODOO_SENDER_KEY=...
```

If you ran the demo before, remove its data **before** you start Odoo: `docker compose down -v`.
The demo customers have other ids. Then start everything:

```bash
docker compose -f docker-compose.yml -f docker-compose.odoo.yml up -d --build
```

| | |
|---|---|
| Approvals | <http://localhost:8080> |
| Odoo (`admin` / `admin`) | <http://localhost:8069> |
| Emails | <http://localhost:8025> |

### A client's Odoo

The client's administrator creates two users with *Accounting: read-only* rights and one API key for each, the first one
read-only. `demo/seed_odoo.py` shows the exact rights. Read-only keys were tested with Odoo 20. The JSON-2 API exists since Odoo 19.
Set `GUARD_COMPANY_NAME` and `GUARD_CURRENCY`, and go through `policy.yaml` with the client. Start with a copy of their database.

## 4. Let an LLM gateway write the letters (optional)

Works with any OpenAI-compatible gateway that accepts the model name `auto`, for example the LLM Gateway project:

```
AGENT_GATEWAY_URL=http://host.docker.internal:8000
AGENT_GATEWAY_API_KEY=gw_...
```

The decisions still go to the model from section 2, because that gateway does not support tool calls. In its simulated mode the gateway does not write
real letters, so you will see the templates.

## 5. Development

Python 3.13.

```bash
python -m venv .venv
```

Activate it, on Windows:

```powershell
.venv\Scripts\Activate.ps1
```

On Linux and macOS:

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements-dev.txt
```

```bash
pytest
```

```bash
ruff check . && mypy
```

Evaluation, free with the stand-in:

```bash
python -m evals.run
```

With a real model, after setting its key in the environment. `--runs 3` repeats it, since a model does not always decide the same:

```bash
python -m evals.run --llm claude --runs 3
```

```bash
python -m evals.run --llm openrouter
```

## 6. Use the tools from Claude Code

`.mcp.json` connects Claude Code to the running guard. Open the project folder in Claude Code, accept the server and ask for example:
*"Which customers are overdue, and what would you do?"* The same rules, masking and audit log apply.
