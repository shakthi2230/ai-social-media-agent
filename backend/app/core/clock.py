"""Timezone helpers: the app's 'today' follows TIMEZONE (default Asia/Kolkata), not UTC."""

import os
from datetime import date, datetime, timedelta, timezone, tzinfo


def _tz() -> tzinfo:
    name = os.getenv("TIMEZONE") or "Asia/Kolkata"
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        if name in ("Asia/Kolkata", "Asia/Calcutta"):
            return timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving time
        return timezone.utc


def now_local() -> datetime:
    return datetime.now(_tz())


def today_local() -> date:
    return now_local().date()


def to_local_date(value) -> date | None:
    """created_at is stored as UTC without a timezone; convert it to the local calendar date."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_tz()).date()