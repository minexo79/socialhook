"""App-level settings (environment variables). Page, webhook and UA settings editable in the UI live in data/config.json."""
from __future__ import annotations

import os
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()

    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

    # How often (seconds) the scheduler checks which pages are due
    SCHEDULER_TICK_SECONDS = int(os.environ.get("SCHEDULER_TICK_SECONDS", "60"))
    SCHEDULER_ENABLED = _bool("SCHEDULER_ENABLED", True)
    TIMEZONE = os.environ.get("TZ", "Asia/Taipei")

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # max size of an imported config.json
