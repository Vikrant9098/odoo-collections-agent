# Operations

## Run it 24/7

Any machine that stays on is enough: a small Linux server or an old laptop.

1. Fill in `.env` with your own secrets and set `GUARD_ENVIRONMENT=production`. Make each secret with:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Set `GUARD_ALERT_WEBHOOK` to a Slack-compatible webhook. Without it, alerts appear only in the log.
3. Start it. Docker restarts the containers after a crash and after a reboot, as long as Docker itself starts with the machine
   (Linux: `sudo systemctl enable docker`; Docker Desktop: *Settings → General → Start when you sign in*).

   ```bash
   docker compose up -d --build
   ```

In production, signing in needs HTTPS or `localhost`. For access from elsewhere use a VPN or a reverse proxy with HTTPS.

The guard cannot report its own death. Let an external monitor check `http://<host>:8080/healthz`.

## Change the schedule

Open the *Schedule* page: every 5 to 1440 minutes, once a day at a chosen time, or only by hand. It applies at once and is written to the
audit log. `GUARD_RUN_AT` and `GUARD_RUN_DAYS` are only the start values until something is saved there.

Click a run on the *Activity* page to see what it decided, every step, and every request to the AI model: address, model that answered,
attempt, HTTP status with the reason, time and tokens. The page updates while the run is going on. The same is in the log:

```bash
docker compose logs agent -f
```

Prompts, answers and keys are never logged.

## Daily check, one minute

*Activity* page: last run completed, last sign of life recent, cost plausible, audit log intact.

```bash
docker compose ps
```

```bash
docker compose logs --since 24h
```

Logs contain tool names, item numbers and errors, no client data.

## Alerts

| Alert | Meaning | What to do |
|---|---|---|
| `Run N failed: …` | The reason follows. Up to three attempts per day | HTTP 401: replace the key. HTTP 529: wait. Several days in a row: read the logs |
| `Run N interrupted` | The agent process died and is back | Nothing, unless it repeats. Then check memory: `docker stats` |
| `The agent has stopped reporting` | No sign of life for 5 minutes | `docker compose ps`, then `docker compose restart agent` |
| `Item N: sending was interrupted` | It is unknown whether the email left | Look at the invoice in Odoo, then press *It was sent* or *It was not sent* |
| `Monthly budget reached` | No more runs this month | Find out why on the *Activity* page before raising the limit |
| `The audit log was modified` | A row was changed outside the program | Treat as a security incident. Pause, keep the file, compare with a backup |

## The agent does something wrong

1. Press **Pause agent**. Reading, proposing and sending stop, and a run in progress ends within seconds.
2. Look at the audit log: which run, which customer, which reason.
3. Reject the open proposals.
4. Fix the cause: a rule in `policy.yaml` if something must *never* happen, the prompt in `agent/loop.py` if the judgement was poor.
5. Add the case to `demo/data.json` and `evals/run.py`, so that it is checked from now on.
6. Resume.

## Backup and restore

The guard makes a consistent copy every day and keeps 14, in the same volume. Copy them to another machine too:

```bash
docker compose cp guard:/srv/data/backups ./backups
```

Restore one, for example from 2027-01-15:

```bash
docker compose stop
```

```bash
docker compose run --rm --no-deps guard python -c "import sqlite3; sqlite3.connect('data/backups/2027-01-15.db').backup(sqlite3.connect('data/guard.db'))"
```

```bash
docker compose up -d
```

SQLite itself writes the copy back, so leftovers of a crash cannot damage it. After a restore, compare the last days with Odoo: letters sent after the backup are unknown to the guard, so the cooldown does not cover them.

`.env` is not part of the backup. Keep it in a password manager.

## Replace a key

Create the new key, change `.env`, then `docker compose up -d`. Delete the old key in Odoo or at Anthropic afterwards.

Changing `GUARD_SESSION_SECRET` signs everyone out and changes all pseudonyms. Nothing breaks, but old log entries can no longer be
matched by pseudonym.

## Update

```bash
docker compose cp guard:/srv/data/backups ./backups
```

```bash
docker compose up -d --build
```

Run the evaluation first if the model, the prompt or a tool description changed.

## What it costs

The *Activity* page shows tokens and cost per run. The cost of a run that was killed is not recorded, because the agent could not report it.
With the daily schedule, at most three attempts of $1.00 each are possible per day. With an interval, the monthly budget is the limit.
