"""Schedule, retries, budget, alerts, backups and the audit log."""

import sqlite3
from datetime import datetime, time

import pytest

from guard.config import Settings
from guard.store import Store

EVERY_DAY = "mon,tue,wed,thu,fri,sat,sun"


@pytest.fixture
def scheduled(h):
    h.guard.settings.run_days, h.guard.settings.run_at = EVERY_DAY, time(0, 0)
    return h


async def test_missed_run_is_made_up_for_once(scheduled):
    run = (await scheduled.guard.tick(busy=False))["run_id"]
    assert run
    await scheduled.guard.finish_run(run, "completed")
    assert (await scheduled.guard.tick(busy=False))["run_id"] is None


async def test_not_before_the_scheduled_time_or_on_other_days(scheduled):
    scheduled.guard.settings.run_at = time(23, 59, 59)
    assert (await scheduled.guard.tick(busy=False))["run_id"] is None
    scheduled.guard.settings.run_at = time(0, 0)
    today = f"{datetime.now(scheduled.guard.settings.tz):%a}".lower()
    scheduled.guard.settings.run_days = EVERY_DAY.replace(today, "")
    assert (await scheduled.guard.tick(busy=False))["run_id"] is None


async def test_agent_restart_is_noticed_and_the_run_repeated_later(scheduled):
    first = (await scheduled.guard.tick(busy=False))["run_id"]
    # An idle tick while a run is open means that the process running it has died.
    assert (await scheduled.guard.tick(busy=False))["run_id"] is None
    assert "interrupted" in scheduled.alerts[0]
    scheduled.age("runs", "finished_at", minutes=11)
    second = (await scheduled.guard.tick(busy=False))["run_id"]
    assert second == first + 1


async def test_gives_up_after_three_attempts(scheduled):
    for _ in range(3):
        run = (await scheduled.guard.tick(busy=False))["run_id"]
        await scheduled.guard.finish_run(run, "failed", error="Claude API returned HTTP 529")
        scheduled.age("runs", "finished_at", minutes=11)
    assert (await scheduled.guard.tick(busy=False))["run_id"] is None
    assert len(scheduled.alerts) == 3


async def test_monthly_budget_stops_new_runs(h):
    h.store.set("run_requested", "asha")
    run = (await h.guard.tick(busy=False))["run_id"]
    await h.guard.finish_run(run, "completed", cost_usd=20.0)
    for _ in range(2):
        h.store.set("run_requested", "asha")
        assert (await h.guard.tick(busy=False))["run_id"] is None
    assert h.alerts == ["Monthly budget reached: no more runs until next month."]


async def test_pause_stops_a_running_agent(h):
    assert (await h.guard.tick(busy=True)) == {"stop": False}
    h.guard.pause("asha", True)
    assert (await h.guard.tick(busy=True)) == {"stop": True}


async def test_silent_agent_raises_one_alert_and_recovers(h):
    await h.guard.tick(busy=False)
    h.store.set("heartbeat", "2020-01-01T00:00:00+00:00")
    await h.guard.watch()
    await h.guard.watch()
    assert len(h.alerts) == 1 and "stopped reporting" in h.alerts[0]
    await h.guard.tick(busy=False)
    assert h.alerts[1:] == ["The agent is reporting again."]


async def test_daily_backup_can_be_opened_and_old_ones_go(h, settings):
    await h.propose()
    folder = settings.data_dir / "backups"
    folder.mkdir()
    for day in range(1, 20):
        (folder / f"2020-01-{day:02}.db").touch()
    await h.guard.watch()
    files = sorted(folder.iterdir())
    assert len(files) == settings.backups_to_keep
    restored = Store(files[-1])
    assert restored.one("SELECT customer FROM items") and restored.first_broken_audit_row() is None
    restored.close()


def test_audit_log_is_append_only_and_shows_tampering(h):
    for number in range(3):
        h.store.audit("asha", "approved", item=number)
    with pytest.raises(sqlite3.IntegrityError):
        h.store._db.execute("DELETE FROM audit")
    assert h.store.first_broken_audit_row() is None
    h.store._db.execute("DROP TRIGGER audit_no_update")  # someone with access to the file
    h.store._db.execute("UPDATE audit SET actor = 'somebody' WHERE id = 2")
    assert h.store.first_broken_audit_row() == 2


async def test_audit_log_and_database_contain_no_customer_names(h, settings):
    item = await h.propose()
    await h.guard.customer_context(await h.ref("Brightline Studio"))
    await h.guard.approve(item, "asha", h.guard._item(item)["body"])
    h.store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    content = (settings.data_dir / "guard.db").read_bytes()
    assert b"Fournil" not in content and b"Brightline" not in content


def test_production_refuses_development_secrets():
    with pytest.raises(ValueError, match="development secrets"):
        Settings(environment="production")
    with pytest.raises(ValueError, match="READER_KEY"):
        Settings(odoo_mode="live")
