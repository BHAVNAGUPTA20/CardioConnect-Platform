"""Runtime configuration. All secrets come from the environment (see .env.example)."""

from __future__ import annotations

import base64
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CC_", env_file=".env", extra="ignore")

    environment: str = Field("development", description="development | test | production")

    # Database
    database_url: str = "postgresql+asyncpg://cc:cc_dev_pw@localhost:5432/cardioconnect"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout_s: int = 10

    # Tokens
    jwt_secret: str = Field("", description="≥32 random bytes, base64/hex/any string")
    jwt_issuer: str = "cardioconnect"
    jwt_audience: str = "cardioconnect-app"
    access_token_minutes: int = 15
    patient_refresh_days: int = 30
    staff_refresh_hours: int = 12
    staff_idle_minutes: int = 30

    # Keys for application-level encryption: "kid1:<base64 32 bytes>,kid2:..."
    master_keys: str = ""
    active_key_id: str = "k1"

    # Authentication policy
    require_staff_totp: bool = True
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    activation_code_hours: int = 72

    # Rate limiting (per worker process; use Redis for multi-host deployments)
    rate_limit_per_minute: int = 300
    login_rate_limit_per_minute: int = 10

    # Documents
    document_dir: str = "./data/documents"
    max_upload_mb: int = 15

    # Escalation: alerts not acknowledged within this time are flagged overdue
    alert_ack_sla_minutes: int = 240

    # Observability
    metrics_token: str = ""
    trusted_proxy_hops: int = 1

    @field_validator("environment")
    @classmethod
    def _env(cls, v: str) -> str:
        if v not in {"development", "test", "production"}:
            raise ValueError("environment must be development|test|production")
        return v

    def keyring(self) -> dict[str, bytes]:
        ring: dict[str, bytes] = {}
        for part in filter(None, (p.strip() for p in self.master_keys.split(","))):
            kid, _, b64 = part.partition(":")
            key = base64.b64decode(b64)
            if len(key) != 32:
                raise ValueError(f"master key {kid} must be 32 bytes")
            ring[kid] = key
        return ring

    def validate_for_runtime(self) -> None:
        problems = []
        if len(self.jwt_secret) < 32:
            problems.append("CC_JWT_SECRET must be at least 32 characters")
        try:
            ring = self.keyring()
            if self.active_key_id not in ring:
                problems.append("CC_ACTIVE_KEY_ID not present in CC_MASTER_KEYS")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"CC_MASTER_KEYS invalid: {exc}")
        if self.environment == "production":
            if not self.require_staff_totp:
                problems.append("staff TOTP must be required in production")
            if not self.metrics_token:
                problems.append("CC_METRICS_TOKEN must be set in production")
        if problems:
            raise RuntimeError("Configuration error: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
