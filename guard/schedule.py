"""When the agent runs. The start value comes from the environment, people change it on a page."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta
from typing import Any

from guard.config import Settings
from guard.store import Store

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MODES = ("interval", "daily", "off")
MIN_MINUTES, MAX_MINUTES = 5, 1440


@dataclass(frozen=True)
class Schedule:
    mode: str  # interval | daily | off
    every_minutes: int
    run_at: str  # HH:MM in the client's time zone
    days: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError("unknown kind of schedule")
        if not MIN_MINUTES <= self.every_minutes <= MAX_MINUTES:
            raise ValueError(f"the interval must be {MIN_MINUTES} to {MAX_MINUTES} minutes")
        time.fromisoformat(self.run_at)
        if not set(self.days) <= set(DAYS):
            raise ValueError("unknown day")
        if self.mode == "daily" and not self.days:
            raise ValueError("choose at least one day")

    @classmethod
    def load(cls, store: Store, settings: Settings) -> Schedule:
        saved = store.get("schedule")
        if saved:
            values: dict[str, Any] = json.loads(saved)
            return cls(
                values["mode"], values["every_minutes"], values["run_at"], tuple(values["days"])
            )
        days = tuple(d for d in DAYS if d in settings.run_days)
        return cls("daily" if days else "off", 15, f"{settings.run_at:%H:%M}", days)

    def save(self, store: Store) -> None:
        store.set("schedule", json.dumps(asdict(self)))

    def describe(self) -> str:
        if self.mode == "interval":
            return f"every {self.every_minutes} minutes"
        if self.mode == "daily":
            return f"{', '.join(d.capitalize() for d in self.days)} at {self.run_at}"
        return "only by hand"

    def is_due(self, local: datetime) -> bool:
        """For the daily mode: is it a chosen day, and has the time passed?"""
        return DAYS[local.weekday()] in self.days and local.time() >= time.fromisoformat(
            self.run_at
        )

    def next_daily(self, local: datetime) -> datetime | None:
        for offset in range(8):
            day = local + timedelta(days=offset)
            at = datetime.combine(day.date(), time.fromisoformat(self.run_at), local.tzinfo)
            if at > local and DAYS[at.weekday()] in self.days:
                return at
        return None
