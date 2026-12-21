from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse


class FetchError(Exception):
    """Scrape failed (expired cookie, blocked, bad URL, ...)."""


@dataclass
class ScrapedPost:
    external_id: str
    url: str
    text: str
    author: str = ""
    image_url: str = ""
    posted_at: datetime | None = None


@dataclass
class SourceSpec:
    """A page to scrape (built from a page entry in config.json)."""

    id: str
    name: str
    target: str
    max_posts: int

    @classmethod
    def from_page(cls, p: dict) -> "SourceSpec":
        return cls(id=p["id"], name=p["name"], target=p["url"], max_posts=p["max_posts"])


@dataclass
class FetchContext:
    """Resources shared within one run (e.g. a single browser)."""

    settings: dict[str, Any]
    data_dir: Path
    _resources: dict[str, Any] = field(default_factory=dict)
    _closers: list = field(default_factory=list)

    def resource(self, key: str, factory, closer=None):
        if key not in self._resources:
            self._resources[key] = factory()
            if closer:
                self._closers.append(lambda: closer(self._resources[key]))
        return self._resources[key]

    def close(self) -> None:
        for c in reversed(self._closers):
            try:
                c()
            except Exception:  # noqa: BLE001
                pass
        self._closers.clear()
        self._resources.clear()


# ---------- helpers ----------

_ID_PATTERNS = [
    re.compile(r"(pfbid[0-9A-Za-z]+)"),
    re.compile(r"/posts/(\d+)"),
    re.compile(r"story_fbid=(\d+)"),
    re.compile(r"/permalink/(\d+)"),
    re.compile(r"/videos/(?:[^/]+/)?(\d+)"),
    re.compile(r"/reel/(\d+)"),
    re.compile(r"[?&]fbid=(\d+)"),
    re.compile(r"/photos/[^/]+/(\d+)"),
]


def extract_post_id(url: str) -> str | None:
    for p in _ID_PATTERNS:
        m = p.search(url or "")
        if m:
            return m.group(1)
    return None


def text_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text or "").strip()[:500]
    return "h_" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:24]


_KEEP_QUERY = {"story_fbid", "id", "fbid", "v", "set"}


def clean_fb_url(url: str) -> str:
    """Strip FB tracking params (__cft__, __tn__, ...) and keep only the essential query."""
    if not url:
        return url
    p = urlparse(url)
    q = {k: v for k, v in parse_qs(p.query).items() if k in _KEEP_QUERY}
    return urlunparse(p._replace(query=urlencode(q, doseq=True), fragment=""))
