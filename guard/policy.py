"""Loads policy.yaml and answers one question: is this allowed?"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


class PolicyViolation(Exception):
    """Something outside the policy was attempted. It is refused and written to the audit log."""


@dataclass(frozen=True)
class Limits:
    grace_days: int
    max_amount: float
    cooldown_days: int
    max_proposals_per_day: int
    approval_expires_days: int


@dataclass(frozen=True)
class Policy:
    read: dict[str, frozenset[str]]
    write: dict[str, frozenset[str]]
    limits: Limits
    forbidden_in_text: tuple[str, ...]

    @classmethod
    def load(cls, path: Path) -> Policy:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(
            read={model: frozenset(fields) for model, fields in raw["read"].items()},
            write={model: frozenset(m) for model, m in raw["write_after_approval"].items()},
            limits=Limits(**raw["limits"]),
            forbidden_in_text=tuple(raw["forbidden_in_text"]),
        )

    def check_read(self, model: str, fields: list[str]) -> None:
        # An empty field list means "all fields" to Odoo, so it is refused as well.
        if not fields or not set(fields) <= self.read.get(model, frozenset()):
            raise PolicyViolation(f"reading {model} {fields} is not allowed")

    def check_write(self, model: str, method: str) -> None:
        if method not in self.write.get(model, frozenset()):
            raise PolicyViolation(f"calling {model}.{method} is not allowed")
