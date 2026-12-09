"""Runtime settings. Everything that can change behaviour lives here, nothing is hard-coded elsewhere."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Immutable settings object (``frozen=True`` so a request can never mutate the policy)."""

    as_of: date | None = None  # pin "today" for reproducible quotes; None = real today
    max_attempts: int = 3  # the triple check retries at most this many times, then refuses
    retention_days: int = 30  # message text is purged after this many days
    audit_path: str | None = None  # JSONL file for the hash chain; None = in memory only
    admin_token: str = "demo-admin"  # demo value; override with FAMA_ADMIN_TOKEN
    allow_fault_simulation: bool = True  # lets the demo inject LLM faults per attempt
    risk_threshold: float = 0.5  # advisory model score above which review is suggested
    catalog_path: Path = ROOT / "data" / "catalog.json"
    model_dir: Path = ROOT / "artifacts"
    llm_backend: str = "mock"  # mock | openai | anthropic
    pii_salt: bytes = field(default_factory=lambda: secrets.token_bytes(16))

    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from FAMA_* environment variables (all optional)."""
        env = os.environ
        as_of = env.get("FAMA_AS_OF")
        return cls(
            as_of=date.fromisoformat(as_of) if as_of else None,
            audit_path=env.get("FAMA_AUDIT_PATH") or None,
            admin_token=env.get("FAMA_ADMIN_TOKEN", "demo-admin"),
            allow_fault_simulation=env.get("FAMA_ALLOW_FAULTS", "1") == "1",
            llm_backend=env.get("FAMA_LLM", "mock"),
            pii_salt=env.get("FAMA_PII_SALT", "").encode() or secrets.token_bytes(16),
        )

    def today(self) -> date:
        return self.as_of or date.today()
