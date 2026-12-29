"""Settings of the agent, read from AGENT_* environment variables or Docker secrets."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SECRETS_DIR = "/run/secrets"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENT_",
        secrets_dir=SECRETS_DIR if Path(SECRETS_DIR).is_dir() else None,
        extra="ignore",
    )

    guard_url: str = "http://localhost:8080"
    guard_token: SecretStr = SecretStr("dev-agent-token")
    tick_seconds: float = 10

    # "scripted" follows fixed rules instead of calling a model: free, for demos and tests.
    llm: Literal["scripted", "claude"] = "scripted"
    anthropic_api_key: SecretStr = SecretStr("")
    model: str = "claude-opus-5-6"
    effort: Literal["low", "medium", "high"] = "medium"
    # USD per million tokens. Keep them in line with the model above.
    input_price: float = 4.00
    output_price: float = 20.00
    cache_write_price: float = 5.00
    cache_read_price: float = 0.20

    # A run stops at whichever limit it reaches first.
    max_steps: int = 40
    max_run_cost_usd: float = 1.00
    max_run_minutes: int = 15

    # Optional: let a cheap model behind an OpenAI-compatible gateway write the letters.
    gateway_url: str = ""
    gateway_api_key: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def claude_needs_a_key(self) -> Settings:
        if self.llm == "claude" and not self.anthropic_api_key.get_secret_value():
            raise ValueError("AGENT_LLM=claude needs AGENT_ANTHROPIC_API_KEY")
        return self
