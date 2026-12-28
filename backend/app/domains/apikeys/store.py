"""The shared API key store over Watchlamp's own `api-keys` table.

The table stands apart from the single table for two reasons: an expired key stays listed, which
the single table's TTL would prevent, and only the API function may read key hashes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from webbpulse.dynamodb import Repository
from webbpulse.identity.api_keys import API_KEY_TABLE, DynamoApiKeyStore

if TYPE_CHECKING:
    from app.settings import Settings

LAST_USED_RESOLUTION: Final = timedelta(hours=1)
"""How stale a key's last use may read, which bounds the writes a busy key causes."""


class HourlyApiKeyStore(DynamoApiKeyStore):
    """The shared store, recording a key's last use at most once per hour."""

    def revoke_all_of_member(self, org_id: str, user_id: str) -> int:
        """Revoke every live key one person made in one org.

        Args:
            org_id: The org.
            user_id: The person.

        Returns:
            How many keys were revoked.
        """
        return sum(
            self.revoke(record.key_hash) is not None
            for record in self.list_for_tenant(org_id)
            if record.user_id == user_id and not record.is_revoked
        )

    def touch(self, key_hash: str, *, used_at: str | None = None) -> None:
        """Record that a key was used, unless its recorded use is recent enough.

        Args:
            key_hash: The key's stored hash.
            used_at: When it was used, None for now.
        """
        now = datetime.fromisoformat(used_at) if used_at else datetime.now(UTC)
        record = self.get(key_hash)
        if record is None:
            return
        if record.last_used_at and now - datetime.fromisoformat(record.last_used_at) < LAST_USED_RESOLUTION:
            return
        super().touch(key_hash, used_at=used_at)


def api_key_store(settings: Settings) -> HourlyApiKeyStore:
    """Return the key store for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        The store.
    """
    return HourlyApiKeyStore(
        Repository(
            API_KEY_TABLE.logical_name,
            prefix=settings.dynamodb_table_prefix,
            endpoint_url=settings.dynamodb_endpoint_url,
        )
    )
