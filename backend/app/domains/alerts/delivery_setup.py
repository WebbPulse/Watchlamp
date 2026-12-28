"""What a delivery needs before it is sent: the sink dependencies and the opened configuration.

The alert worker and the test-alert route both deliver through the same sink plugins, so
both build what those plugins draw on here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError
from webbpulse.identity.crypto import EnvelopeDecryptionFailed

from app.domains.alerts.email_confirmations import daily_email_cap, email_recipient_repository
from app.domains.alerts.email_unsubscribes import email_unsubscribe_repository
from app.domains.alerts.linear_client import linear_client_secret_source
from app.domains.alerts.registry import PermanentDeliveryError, SinkDependencies
from app.domains.alerts.secret_store import SealedSinkSecretStore
from app.domains.alerts.ses import SesEmailSender
from app.domains.alerts.unsubscribe_links import unsubscribe_links

if TYPE_CHECKING:
    from app.domains.alerts.records import StoredSink
    from app.domains.alerts.registry import SinkConfig, SinkPlugin
    from app.domains.alerts.repository import AlertSinkRepository
    from app.domains.alerts.sealing import SinkSealer
    from app.settings import Settings


def sink_dependencies(
    settings: Settings, repository: AlertSinkRepository, sealer: SinkSealer, *, single_attempt: bool = False
) -> SinkDependencies:
    """Build what sink factories draw on for the given settings.

    Args:
        settings: The process settings.
        repository: The sink repository, where rotated secrets are written back.
        sealer: Seals and opens sink secrets.
        single_attempt: Whether the email sender mails at most once per call.

    Returns:
        The dependencies.
    """
    recipients = email_recipient_repository(settings)
    return SinkDependencies(
        email_sender=SesEmailSender(
            configuration_set=settings.alert_email_configuration_set, single_attempt=single_attempt
        ),
        email_from=settings.alert_email_from,
        email_recipients=recipients,
        email_cap=daily_email_cap(settings, recipients),
        email_links=unsubscribe_links(settings),
        email_ledger=email_unsubscribe_repository(settings),
        standupless_alerts_url=settings.standupless_alerts_url,
        dashboard_url=settings.dashboard_url,
        linear_client_id=settings.linear_client_id,
        linear_client_secret=linear_client_secret_source(settings),
        sink_secrets=SealedSinkSecretStore(repository, sealer),
    )


def opened_config(plugin: SinkPlugin, stored: StoredSink, sealer: SinkSealer) -> SinkConfig:
    """Rebuild a sink's configuration with its secrets opened for its own org and id.

    Args:
        plugin: The sink type's plugin.
        stored: The sink and its sealed secrets.
        sealer: Opens the secrets. Its `MasterKeyUnavailable` passes through.

    Returns:
        The configuration.

    Raises:
        PermanentDeliveryError: When a secret cannot be opened or the configuration is no
            longer valid, disabling the sink.
    """
    sink = stored.sink
    try:
        secrets = {
            name: sealer.open(sink.type, org_id=sink.org_id, sink_id=sink.sink_id, field=name, sealed=sealed)
            for name, sealed in stored.sealed.items()
        }
    except EnvelopeDecryptionFailed as error:
        msg = "the sink's secrets cannot be opened"
        raise PermanentDeliveryError(msg, disable_sink=True) from error
    try:
        return plugin.config_model.from_stored(sink.config, secrets)
    except ValidationError as error:
        msg = "the sink's configuration is no longer valid"
        raise PermanentDeliveryError(msg, disable_sink=True) from error
