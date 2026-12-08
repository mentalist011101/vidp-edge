"""Horodatages en UTC à la milliseconde (D8)."""

from __future__ import annotations

from datetime import UTC, datetime


def format_utc(moment: datetime) -> str:
    """ISO 8601 en UTC, à la milliseconde, suffixe Z : 2026-12-04T15:13:15.123Z."""
    if moment.tzinfo is None:
        raise ValueError("horodatage sans fuseau : utiliser datetime.now(UTC)")
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def utc_now() -> str:
    """Maintenant, au format de format_utc."""
    return format_utc(datetime.now(UTC))
