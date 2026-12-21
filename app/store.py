"""JSON file storage.

- data/config.json: user settings (global settings + page list); editable, importable and exportable from the web UI
- data/state.json : run state (seen post IDs, last run times, delivery history), maintained by the app

Writes always go "write temp file -> os.replace" so a power cut cannot corrupt the file.
"""
from __future__ import annotations

import copy
import json
import os
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)

UA_PRESETS: dict[str, str] = {
    "Chrome / Windows": DEFAULT_UA,
    "Chrome / macOS": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
    ),
    "Edge / Windows": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0"
    ),
    "Firefox / Windows": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:146.0) Gecko/20100101 Firefox/146.0"
    ),
}

BROWSER_CHANNELS: dict[str, str] = {
    "chromium": "Playwright bundled Chromium (use this in Docker)",
    "msedge": "Microsoft Edge installed on this computer",
    "chrome": "Google Chrome installed on this computer",
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "user_agent": DEFAULT_UA,
    "locale": "zh-TW",
    "viewport_width": 1280,
    "viewport_height": 2000,
    "scroll_times": 3,
    "page_timeout_sec": 45,
    "fb_cookies": "",
    # chromium = Playwright bundled (needs `playwright install chromium`)
    # chrome / msedge = use the Chrome / Edge already installed on this computer
    "browser_channel": "chromium",
    "browser_executable_path": "",
    "headless": True,
    "default_interval_minutes": 15,
    "webhook_username": "SocialHook",
    "webhook_avatar_url": "",
    "embed_color": "#1877F2",
    "theme_color": "#1877F2",
}

DEFAULT_PAGE: dict[str, Any] = {
    "id": "",
    "name": "",
    "url": "",
    "enabled": True,
    "interval_minutes": 15,
    "max_posts": 10,
    "webhooks": [],
    "include_keywords": [],
    "exclude_keywords": [],
    "mention": "",
    "notify_existing": False,
}

DEFAULT_PAGE_STATE: dict[str, Any] = {
    "initialized": False,
    "seen": [],
    "last_run_at": None,
    "last_success_at": None,
    "last_error": "",
    "last_count": 0,
}

MAX_SEEN = 500
MAX_HISTORY = 300

WEBHOOK_RE = re.compile(
    r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+/?$"
)


class ValidationError(ValueError):
    pass


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _split_lines(v: Any) -> list[str]:
    if isinstance(v, list):
        items = v
    else:
        items = re.split(r"[\n,]", str(v or ""))
    return [str(x).strip() for x in items if str(x).strip()]


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _read(path: Path, default: Any) -> Any:
    if not path.exists():
        return copy.deepcopy(default)
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        # back up a corrupt file instead of overwriting it
        path.rename(path.with_suffix(f".broken-{datetime.now():%Y%m%d%H%M%S}.json"))
        return copy.deepcopy(default)


def normalize_page(raw: dict, settings: dict | None = None) -> dict:
    """Validate and fill defaults for one page entry."""
    p = copy.deepcopy(DEFAULT_PAGE)
    if settings:
        p["interval_minutes"] = settings.get("default_interval_minutes", 15)
    p.update({k: v for k, v in raw.items() if k in DEFAULT_PAGE})

    p["id"] = str(p.get("id") or secrets.token_hex(4))
    p["name"] = str(p["name"]).strip()[:100]
    p["url"] = str(p["url"]).strip()
    p["enabled"] = bool(p["enabled"])
    p["notify_existing"] = bool(p["notify_existing"])
    p["mention"] = str(p["mention"] or "").strip()[:200]
    try:
        p["interval_minutes"] = max(1, int(p["interval_minutes"]))
        p["max_posts"] = min(50, max(1, int(p["max_posts"])))
    except (TypeError, ValueError) as e:
        raise ValidationError("Interval and post count must be integers") from e
    p["include_keywords"] = _split_lines(p["include_keywords"])
    p["exclude_keywords"] = _split_lines(p["exclude_keywords"])
    p["webhooks"] = list(dict.fromkeys(_split_lines(p["webhooks"])))

    if not p["url"]:
        raise ValidationError("The page URL is required")
    if not p["name"]:
        p["name"] = p["url"].rstrip("/").rsplit("/", 1)[-1] or p["url"]
    bad = [w for w in p["webhooks"] if not WEBHOOK_RE.match(w)]
    if bad:
        raise ValidationError(f"Not a valid Discord webhook URL: {bad[0][:60]}")
    if p["enabled"] and not p["webhooks"]:
        raise ValidationError("An enabled page needs at least one webhook")
    return p


def normalize_settings(raw: dict) -> dict:
    s = copy.deepcopy(DEFAULT_SETTINGS)
    s.update({k: v for k, v in raw.items() if k in DEFAULT_SETTINGS})
    for k in ("viewport_width", "viewport_height", "scroll_times", "page_timeout_sec",
              "default_interval_minutes"):
        try:
            s[k] = int(s[k])
        except (TypeError, ValueError) as e:
            raise ValidationError(f"{k} must be an integer") from e
    s["viewport_width"] = min(3840, max(320, s["viewport_width"]))
    s["viewport_height"] = min(8000, max(480, s["viewport_height"]))
    s["scroll_times"] = min(20, max(0, s["scroll_times"]))
    s["page_timeout_sec"] = min(180, max(10, s["page_timeout_sec"]))
    s["default_interval_minutes"] = max(1, s["default_interval_minutes"])
    s["user_agent"] = str(s["user_agent"]).strip() or DEFAULT_UA
    for k in ("embed_color", "theme_color"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(s[k])):
            s[k] = DEFAULT_SETTINGS[k]
    if s["browser_channel"] not in BROWSER_CHANNELS:
        s["browser_channel"] = "chromium"
    if isinstance(s["headless"], str):
        s["headless"] = s["headless"].lower() in {"1", "true", "on", "yes"}
    s["headless"] = bool(s["headless"])
    for k in ("locale", "fb_cookies", "webhook_username", "webhook_avatar_url",
              "browser_executable_path"):
        s[k] = str(s[k] or "").strip()
    return s


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.config_path = data_dir / "config.json"
        self.state_path = data_dir / "state.json"
        self._lock = threading.RLock()
        data_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._config = self._load_config()
            self._state = _read(self.state_path, {"pages": {}, "history": []})
            self._state.setdefault("pages", {})
            self._state.setdefault("history", [])
            self._save_config()

    # ---------- config ----------
    def _load_config(self) -> dict:
        raw = _read(self.config_path, {"settings": {}, "pages": []})
        settings = normalize_settings(raw.get("settings", {}))
        pages = []
        for p in raw.get("pages", []):
            try:
                pages.append(normalize_page(p, settings))
            except ValidationError:
                # hand-edited broken entry: keep it but disable it
                p = {**DEFAULT_PAGE, **p, "enabled": False}
                p["id"] = p.get("id") or secrets.token_hex(4)
                pages.append(p)
        return {"settings": settings, "pages": pages}

    def _save_config(self) -> None:
        _atomic_write(self.config_path, self._config)

    def reload(self) -> None:
        """Re-read config.json after a manual edit."""
        with self._lock:
            self._config = self._load_config()

    def settings(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._config["settings"])

    def update_settings(self, data: dict) -> dict:
        with self._lock:
            merged = {**self._config["settings"], **data}
            self._config["settings"] = normalize_settings(merged)
            self._save_config()
            return copy.deepcopy(self._config["settings"])

    def pages(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._config["pages"])

    def get_page(self, page_id: str) -> dict | None:
        with self._lock:
            for p in self._config["pages"]:
                if p["id"] == page_id:
                    return copy.deepcopy(p)
        return None

    def upsert_page(self, data: dict) -> dict:
        """Add or update a page: validate -> replace the entry with the same id (or append)
        -> if the URL changed, reset its seen-post state -> persist config.json."""
        with self._lock:
            page = normalize_page(data, self._config["settings"])
            pages = self._config["pages"]
            for i, p in enumerate(pages):
                if p["id"] == page["id"]:
                    url_changed = p["url"] != page["url"]
                    pages[i] = page
                    if url_changed:
                        self.reset_page_state(page["id"])
                    break
            else:
                pages.append(page)
            self._save_config()
            return copy.deepcopy(page)

    def delete_page(self, page_id: str) -> None:
        with self._lock:
            self._config["pages"] = [p for p in self._config["pages"] if p["id"] != page_id]
            self._state["pages"].pop(page_id, None)
            self._save_config()
            self._save_state()

    def set_page_enabled(self, page_id: str, enabled: bool) -> None:
        with self._lock:
            for p in self._config["pages"]:
                if p["id"] == page_id:
                    if enabled and not p["webhooks"]:
                        raise ValidationError("No webhook, cannot enable")
                    p["enabled"] = enabled
            self._save_config()

    def export_config(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._config)

    def import_config(self, raw: dict) -> None:
        if not isinstance(raw, dict) or "pages" not in raw:
            raise ValidationError("Invalid file: it must contain settings and pages")
        settings = normalize_settings(raw.get("settings", {}))
        pages = [normalize_page(p, settings) for p in raw.get("pages", [])]
        ids = [p["id"] for p in pages]
        if len(ids) != len(set(ids)):
            raise ValidationError("Duplicate id in pages")
        with self._lock:
            self._config = {"settings": settings, "pages": pages}
            self._save_config()

    # ---------- state ----------
    def _save_state(self) -> None:
        _atomic_write(self.state_path, self._state)

    def page_state(self, page_id: str) -> dict:
        with self._lock:
            st = self._state["pages"].get(page_id)
            return copy.deepcopy({**DEFAULT_PAGE_STATE, **(st or {})})

    def update_page_state(self, page_id: str, **changes) -> None:
        with self._lock:
            st = {**DEFAULT_PAGE_STATE, **self._state["pages"].get(page_id, {})}
            st.update(changes)
            st["seen"] = st["seen"][-MAX_SEEN:]
            self._state["pages"][page_id] = st
            self._save_state()

    def reset_page_state(self, page_id: str) -> None:
        with self._lock:
            self._state["pages"].pop(page_id, None)
            self._save_state()

    def add_history(self, entry: dict) -> None:
        with self._lock:
            entry = {"time": now_str(), **entry}
            self._state["history"].append(entry)
            self._state["history"] = self._state["history"][-MAX_HISTORY:]
            self._save_state()

    def history(self, page_id: str | None = None, status: str | None = None) -> list[dict]:
        with self._lock:
            items = list(reversed(self._state["history"]))
        if page_id:
            items = [h for h in items if h.get("page_id") == page_id]
        if status:
            items = [h for h in items if h.get("status") == status]
        return copy.deepcopy(items)

    def find_history(self, uid: str) -> dict | None:
        with self._lock:
            for h in self._state["history"]:
                if h.get("uid") == uid:
                    return copy.deepcopy(h)
        return None
