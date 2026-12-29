"""Settings of the guard, read from GUARD_* environment variables or Docker secrets."""

from __future__ import annotations

from datetime import time
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SECRETS_DIR = "/run/secrets"
_DEV_VALUES = {"dev-agent-token", "dev-session-secret", "demo"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GUARD_",
        # Each secret can also be a file, e.g. /run/secrets/guard_agent_token.
        secrets_dir=SECRETS_DIR if Path(SECRETS_DIR).is_dir() else None,
        extra="ignore",
    )

    environment: Literal["local", "production"] = "local"
    data_dir: Path = Path("data")
    policy_file: Path = Path("policy.yaml")

    # --- Odoo ("demo" is a built-in stand-in, no Odoo needed) ---
    odoo_mode: Literal["demo", "live"] = "demo"
    odoo_url: str = "http://localhost:8069"
    odoo_database: str = ""
    odoo_reader_key: SecretStr = SecretStr("")  # a read-only key: used by the agent's tools
    odoo_sender_key: SecretStr = SecretStr("")  # used only after a person approved
    company_name: str = "Maison Lumen"
    currency: str = "EUR"

    # --- Access ---
    agent_token: SecretStr = SecretStr("dev-agent-token")
    session_secret: SecretStr = SecretStr("dev-session-secret")  # also keys the pseudonyms
    approver_name: str = "demo"
    approver_password: SecretStr = SecretStr("demo")

    # --- Schedule and safety nets ---
    timezone: str = "Asia/Kolkata"
    run_at: time = time(8, 30)
    run_days: str = "mon,tue,wed,thu,fri"
    monthly_budget_usd: float = Field(default=20.0, ge=0)
    max_attempts_per_day: int = 3
    retry_after_minutes: int = 10
    silent_after_minutes: int = 5  # raise an alert when the agent stops reporting
    alert_webhook: SecretStr = SecretStr("")  # receives {"text": "..."}, as Slack expects
    backups_to_keep: int = 14

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @model_validator(mode="after")
    def refuse_unsafe_production(self) -> Settings:
        if self.odoo_mode == "live" and not (
            self.odoo_reader_key.get_secret_value() and self.odoo_sender_key.get_secret_value()
        ):
            raise ValueError("live mode needs GUARD_ODOO_READER_KEY and GUARD_ODOO_SENDER_KEY")
        if self.environment == "production":
            secrets = (self.agent_token, self.session_secret, self.approver_password)
            if any(s.get_secret_value() in _DEV_VALUES for s in secrets):
                raise ValueError("development secrets are not allowed in production")
        return self
