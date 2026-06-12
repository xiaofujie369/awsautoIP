from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data")).resolve()


def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _load_or_create_secret() -> str:
    env_secret = os.getenv("PANEL_SECRET_KEY")
    if env_secret:
        return env_secret

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    secret_file = DATA_DIR / ".panel-secret"
    if secret_file.exists():
        return secret_file.read_text(encoding="utf-8").strip()

    secret = secrets.token_urlsafe(48)
    secret_file.write_text(secret, encoding="utf-8")
    return secret


@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "Lightsail Auto IP")
    data_dir: Path = DATA_DIR
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'panel.db'}")
    panel_secret_key: str = _load_or_create_secret()
    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "change-me-now")
    session_cookie: str = os.getenv("SESSION_COOKIE", "aip_session")
    secure_cookie: bool = _bool_env("SECURE_COOKIE", False)
    rotation_dry_run: bool = _bool_env("ROTATION_DRY_RUN", True)
    rotation_cooldown_seconds: int = _int_env("ROTATION_COOLDOWN_SECONDS", 900)
    monitor_tick_seconds: int = _int_env("MONITOR_TICK_SECONDS", 10)
    sample_retention_days: int = _int_env("SAMPLE_RETENTION_DAYS", 30)
    request_timeout_seconds: int = _int_env("REQUEST_TIMEOUT_SECONDS", 10)
    allow_agent_task_pull: bool = _bool_env("ALLOW_AGENT_TASK_PULL", True)


settings = Settings()

