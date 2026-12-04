"""
Unified timezone-aware UTC time utilities for the Rezifi backend.

All timestamps stored or compared across services should use these helpers
instead of naive UTC calls.
"""

from datetime import datetime, timedelta, timezone


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (+00:00)."""
    return utc_now().isoformat()


def utc_days_ago_iso(days: int) -> str:
    """Return ISO-8601 UTC timestamp `days` prior to now."""
    return (utc_now() - timedelta(days=days)).isoformat()
