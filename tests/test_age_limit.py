"""Run with: python -m unittest discover -s tests"""
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _stub_if_missing(name, **attrs):
    """Let these tests run without the web/scheduler packages installed."""
    try:
        __import__(name)
    except ImportError:
        parts = name.split(".")
        for i in range(1, len(parts) + 1):
            sys.modules.setdefault(".".join(parts[:i]), types.ModuleType(".".join(parts[:i])))
        sys.modules[name].__dict__.update(attrs)


_stub_if_missing("flask", Flask=object, abort=None, flash=None, request=None, session=None,
                 redirect=None, url_for=None, current_app=None)
_stub_if_missing("werkzeug.security", check_password_hash=None, generate_password_hash=None)
_stub_if_missing("apscheduler.schedulers.background", BackgroundScheduler=mock.MagicMock)

from app import worker  # noqa: E402
from app.scrapers import ScrapedPost  # noqa: E402
from app.scrapers.posttime import parse_post_time  # noqa: E402
from app.store import Store  # noqa: E402

NOW = datetime(2026, 12, 22, 15, 30)


class ParsePostTimeTest(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(parse_post_time(text, NOW), expected, text)

    def test_relative(self):
        for text, delta in [
            ("剛剛", timedelta()), ("Just now", timedelta()),
            ("30秒", timedelta(seconds=30)),
            ("5分鐘", timedelta(minutes=5)), ("5m", timedelta(minutes=5)),
            ("12 mins", timedelta(minutes=12)), ("5分钟", timedelta(minutes=5)),
            ("11小時", timedelta(hours=11)), ("11h", timedelta(hours=11)),
            ("2 hrs", timedelta(hours=2)),
            ("3天", timedelta(days=3)), ("3d", timedelta(days=3)),
            ("2週", timedelta(weeks=2)), ("2w", timedelta(weeks=2)),
            ("1y", timedelta(days=365)), ("1年", timedelta(days=365)),
            ("10小時前", timedelta(hours=10)),
        ]:
            self.check(text, NOW - delta)

    def test_yesterday(self):
        self.check("昨天下午3:05", datetime(2026, 12, 21, 15, 5))
        self.check("昨天上午12:10", datetime(2026, 12, 21, 0, 10))
        self.check("Yesterday at 3:05 PM", datetime(2026, 12, 21, 15, 5))
        self.check("昨天", datetime(2026, 12, 21, 0, 0))

    def test_dates(self):
        self.check("12月3日", datetime(2026, 12, 3))
        self.check("12月3日下午5:00", datetime(2026, 12, 3, 17, 0))
        self.check("2025年12月3日", datetime(2025, 12, 3))
        self.check("December 3 at 5:00 PM", datetime(2026, 12, 3, 17, 0))
        self.check("Dec 3, 2025", datetime(2025, 12, 3))

    def test_date_without_year_never_lands_in_the_future(self):
        self.check("12月30日", datetime(2025, 12, 30))

    def test_unreadable(self):
        for text in ["", "Sponsored", "贊助", "a3 k9 x", "13月40日"]:
            self.check(text, None)


class AgeLimitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.page = self.store.upsert_page({
            "name": "p", "url": "https://www.facebook.com/p", "interval_minutes": 60,
            "webhooks": "https://discord.com/api/webhooks/1/abc",
        })
        self.store.update_page_state(self.page["id"], initialized=True)
        self.poller = worker.Poller(self.store)

    def run_with(self, *posts):
        with mock.patch.object(worker, "fetch_posts", return_value=list(posts)), \
                mock.patch.object(worker.discord, "send") as send:
            self.poller._run_page(self.page, self.store.settings(), None)
        return send

    def post(self, pid, age_minutes):
        posted = None if age_minutes is None else datetime.now() - timedelta(minutes=age_minutes)
        return ScrapedPost(external_id=pid, url="https://www.facebook.com/p/posts/1", text=pid,
                           posted_at=posted)

    def statuses(self):
        return {h["external_id"]: h["status"] for h in self.store.history()}

    def test_only_posts_within_check_interval_are_sent(self):
        send = self.run_with(self.post("new", 10), self.post("old", 90))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.statuses(), {"new": "sent", "old": "expired"})

    def test_limit_follows_the_page_interval(self):
        self.page["interval_minutes"] = 120
        send = self.run_with(self.post("a", 90))
        self.assertEqual(send.call_count, 1)

    def test_small_margin_for_scheduler_delay(self):
        send = self.run_with(self.post("late", 61))
        self.assertEqual(send.call_count, 1)

    def test_unknown_time_is_not_sent(self):
        send = self.run_with(self.post("x", None))
        send.assert_not_called()
        self.assertEqual(self.statuses(), {"x": "expired"})

    def test_expired_post_is_remembered(self):
        self.run_with(self.post("old", 90))
        self.assertIn("old", self.store.page_state(self.page["id"])["seen"])

    def test_notify_existing_still_obeys_limit(self):
        self.store.reset_page_state(self.page["id"])
        self.page["notify_existing"] = True
        send = self.run_with(self.post("old", 600))
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
