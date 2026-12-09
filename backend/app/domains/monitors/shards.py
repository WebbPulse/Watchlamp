"""The shard-membership interface the monitor API calls, and its no-op default.

The check engine implements it: joining a monitor to an interval shard and creating the
shard's schedule, and removing it again on pause or delete. Until then the API calls the
no-op, so the write path is already shaped for it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from app.domains.monitors.models import Monitor


class ShardMembership(Protocol):
    """Places active monitors into check shards and takes them out again."""

    def join(self, monitor: Monitor) -> None:
        """Add an active monitor to a shard for its interval.

        Args:
            monitor: The monitor that became active.
        """
        ...

    def leave(self, monitor: Monitor) -> None:
        """Remove a monitor from its shard, deleting the shard's schedule when it empties.

        Args:
            monitor: The monitor that was paused or deleted.
        """
        ...


class NoopShardMembership:
    """A shard membership that does nothing, until the check engine lands its own."""

    def join(self, monitor: Monitor) -> None:
        """Ignore a monitor becoming active.

        Args:
            monitor: The monitor, unused.
        """
        _ = monitor

    def leave(self, monitor: Monitor) -> None:
        """Ignore a monitor leaving.

        Args:
            monitor: The monitor, unused.
        """
        _ = monitor
