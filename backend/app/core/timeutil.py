from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalise datetimes coming from SQLite (naive) or Postgres (aware) to aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    dt = ensure_utc(dt)
    return dt.isoformat() if dt else None


def parse_dt(value: str | datetime | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return ensure_utc(value)
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return ensure_utc(dt)


def get_zone(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return ZoneInfo("UTC")


def local_now(tz_name: str | None) -> datetime:
    return datetime.now(get_zone(tz_name))


def day_bounds_utc(tz_name: str | None, now: datetime | None = None) -> tuple[datetime, datetime]:
    """Return [start_of_day, end_of_day) in UTC for the user's local day."""
    tz = get_zone(tz_name)
    now_utc = ensure_utc(now) or utcnow()
    local = now_utc.astimezone(tz)
    start_local = datetime.combine(local.date(), time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def local_date_str(tz_name: str | None, now: datetime | None = None) -> str:
    tz = get_zone(tz_name)
    return (ensure_utc(now) or utcnow()).astimezone(tz).date().isoformat()


def to_local(dt: datetime | None, tz_name: str | None) -> datetime | None:
    dt = ensure_utc(dt)
    return dt.astimezone(get_zone(tz_name)) if dt else None


def day_start_utc(d: date, tz_name: str | None) -> datetime:
    tz = get_zone(tz_name)
    return datetime.combine(d, time.min, tzinfo=tz).astimezone(timezone.utc)
