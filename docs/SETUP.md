# Setup

All commands are run in the project folder. They are the same in PowerShell and in a Linux or macOS shell unless stated.

## 1. Demo

```bash
docker compose up --build
```

<http://localhost:8080>, `demo` / `demo`. On a working day after 08:30 (Asia/Kolkata) the first run starts by itself.

Stop with `Ctrl+C`. Remove the demo data as well:

```bash
docker compose down -v
```

## 2. Use Claude

Copy the example file:

```bash
cp .env.example .env
```

Get a key at <https://platform.claude.com> and set in `.env`:

```
AGENT_LLM=claude
AGENT_ANTHROPIC_API_KEY=sk-ant-...
```

Restart with `docker compose up -d`. Before you rely on it, check its decisions on the demo customers with the
evaluation in [Development](#5-development). It costs money and prints how much.

If you use another model, set `AGENT_MODEL` and the prices `AGENT_INPUT_PRICE`, `AGENT_OUTPUT_PRICE`, `AGENT_CACHE_WRITE_PRICE`
and `AGENT_CACHE_READ_PRICE` (USD per million tokens). The budget depends on them.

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

The decisions still go to Claude directly, because that gateway does not support tool calls. In its simulated mode the gateway does not write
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

With Claude, three runs, after setting `AGENT_ANTHROPIC_API_KEY` in the environment:

```bash
python -m evals.run --llm claude --runs 3
```

## 6. Use the tools from Claude Code

`.mcp.json` connects Claude Code to the running guard. Open the project folder in Claude Code, accept the server and ask for example:
*"Which customers are overdue, and what would you do?"* The same rules, masking and audit log apply.
