"""Configuration management for PactPilot AI."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    pactpilot_provider: Literal["ollama", "gemini", "mock"] = Field(default="ollama")
    ollama_base_url: str = Field(default="http://localhost:11434")
    ollama_model: str = Field(default="qwen2.5:3b")

    gemini_api_key: str | None = Field(default=None)
    gemini_model: str = Field(default="gemini-2.5-flash")

    pactpilot_llm_timeout_seconds: float = Field(default=45.0, gt=0)
    pactpilot_workflow_timeout_seconds: float = Field(default=180.0, gt=0)
    pactpilot_max_revisions: int = Field(default=3, ge=1, le=10)
    pactpilot_max_file_size_bytes: int = Field(default=5 * 1024 * 1024, gt=0)

    pactpilot_db_path: str = Field(default="./pactpilot.db")
    pactpilot_api_host: str = Field(default="127.0.0.1")
    pactpilot_api_port: int = Field(default=8000, ge=1, le=65535)
    pactpilot_api_url: str = Field(default="http://127.0.0.1:8000")
    pactpilot_api_key: str | None = Field(default=None)
    pactpilot_require_auth: bool = Field(default=False)
    pactpilot_trust_user_header: bool = Field(
        default=False,
        description="Trust X-User-Id only when set by an authenticated reverse proxy.",
    )
    pactpilot_log_level: str = Field(default="INFO")


def get_settings() -> Settings:
    """Return a freshly loaded Settings instance."""
    return Settings()
