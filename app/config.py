"""Settings come from environment variables: the same image runs on a laptop, in CI and Docker."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from datetime import timedelta, timezone


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./data/warehouse.db"
    # No secret is ever hard-coded: without SECRET_KEY a random one is made per process.
    secret_key: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    seed_demo_data: bool = True
    admin_username: str = "admin"
    admin_password: str | None = None
    cashier_password: str | None = None
    token_ttl_minutes: int = 480
    utc_offset_hours: int = 5  # Asia/Tashkent, no daylight saving time
    secure_cookies: bool = False
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.getenv("DATABASE_URL") or cls.database_url,
            secret_key=os.getenv("SECRET_KEY") or secrets.token_urlsafe(32),
            seed_demo_data=_env_bool("SEED_DEMO_DATA", True),
            admin_username=os.getenv("ADMIN_USERNAME") or "admin",
            admin_password=os.getenv("ADMIN_PASSWORD") or None,
            cashier_password=os.getenv("CASHIER_PASSWORD") or None,
            token_ttl_minutes=int(os.getenv("TOKEN_TTL_MINUTES", "480")),
            utc_offset_hours=int(os.getenv("UTC_OFFSET_HOURS", "5")),
            secure_cookies=_env_bool("SECURE_COOKIES", False),
            log_level=(os.getenv("LOG_LEVEL") or "INFO").upper(),
        )

    @property
    def tz(self) -> timezone:
        return timezone(timedelta(hours=self.utc_offset_hours))
