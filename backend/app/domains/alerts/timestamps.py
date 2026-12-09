"""RFC 3339 rendering shared by the alert payload builders."""

from __future__ import annotations

from datetime import UTC, datetime


def rfc3339_utc(moment: datetime) -> str:
    """Render an aware datetime as an RFC 3339 UTC timestamp with millisecond precision.

    Args:
        moment: A timezone-aware datetime.

    Returns:
        The timestamp, such as `2026-12-09T07:04:24.546Z`.
    """
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
