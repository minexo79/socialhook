"""Discord webhook delivery."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import requests

log = logging.getLogger("socialhook.discord")


class DiscordError(Exception):
    pass


def _truncate(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def build_payload(post: dict, page: dict, settings: dict) -> dict:
    color = int(settings.get("embed_color", "#1877F2").lstrip("#"), 16)
    embed: dict = {
        "title": _truncate(f"New post from {page['name']}", 256),
        "description": _truncate(post.get("text") or "(no text)", 4000),
        "color": color,
        "footer": {"text": _truncate(f"SocialHook · {post.get('author') or page['name']}", 2048)},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if post.get("url", "").startswith("http"):
        embed["url"] = post["url"]
    if post.get("image_url", "").startswith("http"):
        embed["image"] = {"url": post["image_url"]}

    payload: dict = {
        "username": settings.get("webhook_username") or "SocialHook",
        "embeds": [embed],
        "allowed_mentions": {"parse": ["everyone", "roles", "users"]},
    }
    if settings.get("webhook_avatar_url"):
        payload["avatar_url"] = settings["webhook_avatar_url"]
    if page.get("mention"):
        payload["content"] = page["mention"]
    return payload


def send(webhook_url: str, payload: dict, retries: int = 3) -> None:
    """POST to a webhook. Flow: network error -> back off and retry; HTTP 429 -> wait the
    retry_after Discord asks for; other HTTP >= 400 -> raise; success -> return."""
    for attempt in range(retries + 1):
        try:
            r = requests.post(webhook_url, json=payload, params={"wait": "true"}, timeout=15)
        except requests.RequestException as e:
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise DiscordError(f"Connection failed: {e}") from e

        if r.status_code == 429:
            try:
                wait = float(r.json().get("retry_after", 1))
            except ValueError:
                wait = 2.0
            log.warning("Discord rate limited, waiting %.1f s", wait)
            time.sleep(min(wait, 30) + 0.2)
            continue
        if r.status_code >= 400:
            raise DiscordError(f"HTTP {r.status_code}: {r.text[:200]}")
        return
    raise DiscordError("Still rate limited after several retries")


def send_test(webhook_url: str, settings: dict) -> None:
    payload = {
        "username": settings.get("webhook_username") or "SocialHook",
        "embeds": [
            {
                "title": "SocialHook test message",
                "description": "If you can see this, the webhook is set up correctly ✅",
                "color": int(settings.get("embed_color", "#1877F2").lstrip("#"), 16),
            }
        ],
    }
    if settings.get("webhook_avatar_url"):
        payload["avatar_url"] = settings["webhook_avatar_url"]
    send(webhook_url, payload, retries=1)
