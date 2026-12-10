"""The sink secret store: reads and rewrites a stored sink's sealed secrets.

A sink type whose far end rotates its credentials, such as Linear refreshing an OAuth
token, writes the new values back through here. Each value is sealed for the sink's own org,
id and field, exactly as the router seals it on save.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.domains.alerts.records import AlertSink
    from app.domains.alerts.repository import AlertSinkRepository
    from app.domains.alerts.sealing import SinkSealer


class SinkSecretStoreError(Exception):
    """The sink is gone, or holds no sealed secrets to replace."""


class SealedSinkSecretStore:
    """Opens and replaces sink secrets in the sink repository."""

    def __init__(self, repository: AlertSinkRepository, sealer: SinkSealer) -> None:
        """Bind the store to the repository and the sealer.

        Args:
            repository: Where sinks are stored.
            sealer: Seals and opens their secrets.
        """
        self._repository = repository
        self._sealer = sealer

    def opened(self, org_id: str, sink_id: str) -> dict[str, str] | None:
        """Read a sink's stored secrets, opened.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.

        Returns:
            Each stored secret by field, or None when the sink is gone.
        """
        stored = self._repository.find(org_id, sink_id)
        if stored is None:
            return None
        sink = stored.sink
        return {
            name: self._sealer.open(sink.type, org_id=sink.org_id, sink_id=sink.sink_id, field=name, sealed=sealed)
            for name, sealed in stored.sealed.items()
        }

    def replace(self, sink: AlertSink, secrets: Mapping[str, str]) -> None:
        """Seal and store new values for some of a sink's secrets, keeping the others.

        Args:
            sink: The sink, naming its org, id and type.
            secrets: The new plaintext values, by field.

        Raises:
            SinkSecretStoreError: When the sink is gone or holds no sealed secrets.
        """
        sealed = {
            name: self._sealer.seal(sink.type, org_id=sink.org_id, sink_id=sink.sink_id, field=name, value=value)
            for name, value in secrets.items()
        }
        if not self._repository.replace_secrets(sink.org_id, sink.sink_id, sealed):
            msg = "the sink is gone or holds no secrets"
            raise SinkSecretStoreError(msg)
