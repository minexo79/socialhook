"""Scheduling and the scrape-and-deliver flow."""
from __future__ import annotations

import logging
import re
import secrets
import threading
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from . import discord
from .scrapers import FetchContext, FetchError, ScrapedPost, SourceSpec, fetch_posts
from .store import Store, now_str, parse_time

log = logging.getLogger("socialhook.worker")

# Rounds never start exactly on time (60 s tick, other pages scraped first). Without a margin,
# a post published right after one check could be just too old at the next one.
AGE_MARGIN = timedelta(minutes=5)


def expired_reason(posted_at: datetime | None, interval_minutes: int) -> str:
    """Why this post is too old to send; "" if it is recent enough."""
    if posted_at is None:
        return "Post time could not be read"
    if datetime.now() - posted_at > timedelta(minutes=interval_minutes) + AGE_MARGIN:
        return f"Posted {posted_at:%Y-%m-%d %H:%M}, older than the check interval"
    return ""


def keyword_match(text: str, include: list[str], exclude: list[str]) -> bool:
    """Pass if any include keyword hits (empty = pass all); drop if any exclude keyword hits.
    A keyword starting with re: is treated as a regular expression."""

    def hit(kw: str) -> bool:
        if kw.startswith("re:"):
            try:
                return re.search(kw[3:], text, re.I) is not None
            except re.error:
                return False
        return kw.lower() in text.lower()

    if exclude and any(hit(k) for k in exclude):
        return False
    if include and not any(hit(k) for k in include):
        return False
    return True


class Poller:
    def __init__(self, store: Store, tick_seconds: int = 60, timezone: str = "Asia/Taipei"):
        self.store = store
        self.tick_seconds = tick_seconds
        self.scheduler = BackgroundScheduler(timezone=timezone)
        self._lock = threading.Lock()
        self.running = False
        self.current_page: str | None = None
        self.last_tick: str | None = None

    # ---------- scheduling ----------
    def start(self) -> None:
        self.scheduler.add_job(
            self.tick,
            "interval",
            seconds=self.tick_seconds,
            id="tick",
            max_instances=1,
            coalesce=True,
            next_run_time=datetime.now() + timedelta(seconds=10),
        )
        self.scheduler.start()
        log.info("Scheduler started, checking every %d s", self.tick_seconds)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def next_run(self) -> str | None:
        job = self.scheduler.get_job("tick") if self.scheduler.running else None
        if job and job.next_run_time:
            return job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
        return None

    def run_now(self, page_id: str | None = None) -> bool:
        """Run once in the background; page_id=None means all enabled pages."""
        if self.running:
            return False
        t = threading.Thread(target=self.tick, kwargs={"force_ids": [page_id] if page_id else "all"},
                             daemon=True)
        t.start()
        return True

    # ---------- main flow ----------
    def tick(self, force_ids: list[str] | str | None = None) -> None:
        """One scheduler round. Flow:
        1. Take the lock (skip if the previous round is still running).
        2. Pick the pages that are due: all enabled ones if forced, otherwise those whose
           last run is older than their interval.
        3. Share one FetchContext (one browser) across all due pages.
        4. For each page run _run_page: scrape -> drop already-seen posts -> drop old posts -> filter -> send to Discord.
        """
        if not self._lock.acquire(blocking=False):
            log.info("Previous run still in progress, skipping")
            return
        self.running = True
        ctx = None
        try:
            self.last_tick = now_str()
            now = datetime.now()
            pages = self.store.pages()
            if force_ids == "all":
                due = [p for p in pages if p["enabled"]]
            elif force_ids:
                due = [p for p in pages if p["id"] in force_ids]
            else:
                due = []
                for p in pages:
                    if not p["enabled"]:
                        continue
                    last = parse_time(self.store.page_state(p["id"])["last_run_at"])
                    if last is None or (now - last).total_seconds() >= p["interval_minutes"] * 60:
                        due.append(p)
            if not due:
                return

            settings = self.store.settings()
            ctx = FetchContext(settings=settings, data_dir=self.store.data_dir)
            for page in due:
                self.current_page = page["name"]
                self._run_page(page, settings, ctx)
        except Exception:  # noqa: BLE001
            log.exception("Unexpected error in scheduler run")
        finally:
            if ctx:
                ctx.close()
            self.current_page = None
            self.running = False
            self._lock.release()

    def _run_page(self, page: dict, settings: dict, ctx: FetchContext) -> None:
        """Scrape one page and deliver new posts. Flow:
        1. Scrape (errors are stored on the page state and shown in the UI).
        2. Dedupe: keep posts whose external_id is not in the page's "seen" list.
        3. First run: only record existing posts as "seeded" (unless notify_existing is on).
           Later runs: deliver each new post oldest -> newest via _deliver.
        4. Save state: new seen IDs, timestamps, post count, cleared error.
        """
        pid = page["id"]
        state = self.store.page_state(pid)
        try:
            items = fetch_posts(SourceSpec.from_page(page), ctx)
        except FetchError as e:
            log.error("[%s] Scrape failed: %s", page["name"], e)
            self.store.update_page_state(pid, last_run_at=now_str(), last_error=str(e))
            return
        except Exception as e:  # noqa: BLE001
            log.exception("[%s] Exception while scraping", page["name"])
            self.store.update_page_state(pid, last_run_at=now_str(), last_error=f"Exception: {e}")
            return

        seen = set(state["seen"])
        new_items = [i for i in items if i.external_id not in seen]
        new_items.reverse()  # newest first on the page; deliver oldest -> newest

        first_run = not state["initialized"]
        if first_run and not page["notify_existing"]:
            log.info("[%s] First run: recording %d existing posts (not sending)", page["name"], len(new_items))
            for it in new_items:
                self._history(page, it, "seeded")
        else:
            for it in new_items:
                self._deliver(page, it, settings)

        self.store.update_page_state(
            pid,
            initialized=True,
            seen=state["seen"] + [i.external_id for i in new_items],
            last_run_at=now_str(),
            last_success_at=now_str(),
            last_error="",
            last_count=len(items),
        )

    def _deliver(self, page: dict, item: ScrapedPost, settings: dict) -> None:
        """Deliver one post. Flow: age limit (the page's check interval) -> keyword filter -> build Discord embed -> POST to every webhook
        -> history entry: "expired" / "filtered" / "failed" (all webhooks failed) / "sent"."""
        reason = expired_reason(item.posted_at, page["interval_minutes"])
        if reason:
            log.info("[%s] Not sent: %s (%s)", page["name"], reason, item.url)
            self._history(page, item, "expired", reason)
            return
        if not keyword_match(item.text, page["include_keywords"], page["exclude_keywords"]):
            self._history(page, item, "filtered")
            return
        post = _post_dict(item)
        payload = discord.build_payload(post, page, settings)
        errors = []
        for url in page["webhooks"]:
            try:
                discord.send(url, payload)
            except discord.DiscordError as e:
                errors.append(str(e))
                log.error("[%s] Delivery failed: %s", page["name"], e)
        if errors and len(errors) == len(page["webhooks"]):
            self._history(page, item, "failed", "; ".join(errors))
        else:
            log.info("[%s] Sent %s", page["name"], item.url)
            self._history(page, item, "sent", "; ".join(errors))

    def _history(self, page: dict, item: ScrapedPost, status: str, error: str = "") -> None:
        self.store.add_history(
            {
                "uid": secrets.token_hex(6),
                "page_id": page["id"],
                "page_name": page["name"],
                "status": status,
                "error": error,
                **_post_dict(item),
            }
        )

    def resend(self, uid: str) -> None:
        h = self.store.find_history(uid)
        if not h:
            raise ValueError("History entry not found")
        page = self.store.get_page(h["page_id"])
        if not page:
            raise ValueError("This page has been deleted")
        payload = discord.build_payload(h, page, self.store.settings())
        for url in page["webhooks"]:
            discord.send(url, payload)


def _post_dict(item: ScrapedPost) -> dict:
    return {
        "external_id": item.external_id,
        "url": item.url,
        "author": item.author,
        "text": item.text[:4000],
        "image_url": item.image_url,
    }
