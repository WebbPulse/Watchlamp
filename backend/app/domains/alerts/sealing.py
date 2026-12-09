"""The one seam every alert sink secret is sealed and opened through.

Each secret is sealed under its sink type's purpose and bound to the org, the sink and the
field, rebuilt from what the caller asked about and never read from the row, so a sealed
value copied to another sink or org cannot be opened. Today the envelopes are the
PurposeEnvelope master key ones; moving to per-org keys replaces `EnvelopeSinkSealer` and
nothing that calls it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from app.crypto import context, master_key_source
from app.domains.alerts.tokens import linear_token_envelope, standupless_token_envelope, webhook_secret_envelope

if TYPE_CHECKING:
    from pydantic import SecretStr
    from webbpulse.identity.crypto import MasterKeySource, SealedSecret, SecretEnvelope

    from app.domains.alerts.records import SinkType
    from app.settings import Settings


class SinkSealer(Protocol):
    """Seals and opens one field of one sink's secrets."""

    def seal(self, sink_type: SinkType, *, org_id: str, sink_id: str, field: str, value: str) -> SealedSecret:
        """Seal a secret for one sink.

        Args:
            sink_type: The sink's type, which picks the purpose.
            org_id: The org that owns the sink.
            sink_id: The sink.
            field: The configuration field the secret belongs to.
            value: The plaintext.

        Returns:
            The sealed value.
        """
        ...

    def open(self, sink_type: SinkType, *, org_id: str, sink_id: str, field: str, sealed: SealedSecret) -> str:
        """Open a secret sealed for one sink.

        Args:
            sink_type: The sink's type, which picks the purpose.
            org_id: The org the caller is acting for.
            sink_id: The sink the caller is acting on.
            field: The configuration field the secret belongs to.
            sealed: The sealed value.

        Returns:
            The plaintext.
        """
        ...


def sink_secret_context(org_id: str, sink_id: str, field: str) -> str:
    """Return the context one sink secret is bound to.

    Args:
        org_id: The org that owns the sink.
        sink_id: The sink.
        field: The configuration field.

    Returns:
        `<org_id>#<sink_id>#<field>`.
    """
    return context(org_id, sink_id, field)


class EnvelopeSinkSealer:
    """Seals sink secrets under the master key, one purpose per sink type."""

    def __init__(self, master: SecretStr | MasterKeySource) -> None:
        """Bind the sealer to the master key.

        Args:
            master: The master key, or where it is read from on every seal and open.
        """
        self._master = master

    def _envelope(self, sink_type: SinkType) -> SecretEnvelope:
        """Return the envelope for a sink type's secrets.

        Args:
            sink_type: The sink's type.

        Returns:
            The envelope.

        Raises:
            ValueError: For email, which has no secrets.
        """
        match sink_type:
            case "webhook":
                return webhook_secret_envelope(self._master)
            case "linear":
                return linear_token_envelope(self._master)
            case "standupless":
                return standupless_token_envelope(self._master)
            case "email":
                msg = "email sinks have no secrets to seal"
                raise ValueError(msg)

    def seal(self, sink_type: SinkType, *, org_id: str, sink_id: str, field: str, value: str) -> SealedSecret:
        """Seal a secret for one sink.

        Args:
            sink_type: The sink's type, which picks the purpose.
            org_id: The org that owns the sink.
            sink_id: The sink.
            field: The configuration field the secret belongs to.
            value: The plaintext.

        Returns:
            The sealed value.
        """
        return self._envelope(sink_type).seal(value.encode(), context=sink_secret_context(org_id, sink_id, field))

    def open(self, sink_type: SinkType, *, org_id: str, sink_id: str, field: str, sealed: SealedSecret) -> str:
        """Open a secret sealed for one sink.

        Args:
            sink_type: The sink's type, which picks the purpose.
            org_id: The org the caller is acting for.
            sink_id: The sink the caller is acting on.
            field: The configuration field the secret belongs to.
            sealed: The sealed value.

        Returns:
            The plaintext.
        """
        envelope = self._envelope(sink_type)
        return envelope.open(sealed, context=sink_secret_context(org_id, sink_id, field)).decode()


def sink_sealer(settings: Settings) -> SinkSealer:
    """Return the sealer for the given settings' master key.

    Args:
        settings: The settings naming the master key.

    Returns:
        The sealer.
    """
    return EnvelopeSinkSealer(master_key_source(settings))
