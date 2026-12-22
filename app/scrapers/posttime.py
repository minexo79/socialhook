"""Turn the timestamp text Facebook shows on a post ("11h", "11小時", "昨天下午3:05") into a datetime.

Only whole-string matches count: anything unrecognised returns None rather than a guess.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

_DAY = 86400

# Single letters are case-sensitive so that a view count such as "5M" is not read as 5 minutes.
_RELATIVE = [
    (r"(?:s|秒|(?i:secs?|seconds?))", 1),
    (r"(?:m|分鐘|分钟|分|(?i:mins?|minutes?))", 60),
    (r"(?:h|小時|小时|(?i:hrs?|hours?))", 3600),
    (r"(?:d|天|(?i:days?))", _DAY),
    (r"(?:w|週|周|(?i:wks?|weeks?))", 7 * _DAY),
    (r"(?:y|年|(?i:yrs?|years?))", 365 * _DAY),
]

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

_CLOCK = r"(?:(?:\s*at\s+|\s*)(?P<ampm1>上午|下午|凌晨|晚上|中午)?\s*(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm2>(?i:am|pm))?)?"


def _clock(m: re.Match) -> tuple[int, int]:
    if m["hour"] is None:
        return 0, 0  # no time of day shown: assume the oldest possible moment
    hour, minute = int(m["hour"]), int(m["minute"])
    ampm = (m["ampm1"] or m["ampm2"] or "").lower()
    if ampm in ("下午", "晚上", "pm") and hour < 12:
        hour += 12
    elif ampm in ("上午", "凌晨", "am") and hour == 12:
        hour = 0
    return hour, minute


def _date(year: str | None, month: int, m: re.Match, now: datetime) -> datetime | None:
    hour, minute = _clock(m)
    try:
        d = datetime(int(year) if year else now.year, month, int(m["day"]), hour, minute)
        if not year and d > now:  # "12月30日" seen in early January means last year
            d = d.replace(year=d.year - 1)
    except ValueError:
        return None
    return d


def parse_post_time(text: str, now: datetime) -> datetime | None:
    t = re.sub(r"\s+", " ", text or "").strip()
    if t in ("剛剛", "刚刚") or t.lower() == "just now":
        return now

    for unit, seconds in _RELATIVE:
        m = re.fullmatch(rf"(\d{{1,3}}) ?{unit}(?:前| ago)?", t)
        if m:
            return now - timedelta(seconds=int(m[1]) * seconds)

    m = re.fullmatch(rf"(?:昨天|(?i:yesterday)){_CLOCK}", t)
    if m:
        hour, minute = _clock(m)
        return (now - timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)

    m = re.fullmatch(rf"(?:(?P<year>\d{{4}})年)?(?P<month>\d{{1,2}})月(?P<day>\d{{1,2}})日{_CLOCK}", t)
    if m:
        return _date(m["year"], int(m["month"]), m, now)

    m = re.fullmatch(rf"(?P<month>[A-Za-z]{{3,9}}) (?P<day>\d{{1,2}})(?:, (?P<year>\d{{4}}))?{_CLOCK}", t)
    if m and m["month"][:3].lower() in _MONTHS:
        return _date(m["year"], _MONTHS.index(m["month"][:3].lower()) + 1, m, now)

    return None
