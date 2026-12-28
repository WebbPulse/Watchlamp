"""The sink interface, the errors a delivery ends in, and the registry of sink types.

Every sink type is one module under `app.domains.alerts.sinks` that exposes a `SINK`
plugin: its configuration model and a factory for the `Sink` that delivers trigger, update
and resolve, all keyed by the incident's `dedup_key`. The registry discovers those modules,
so adding a sink type is adding one module and touches nothing shared.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, ClassVar, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr

from app.domains.checks.ssrf import system_resolver
from app.domains.checks.transport import pinned_transport

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    import httpx

    from app.domains.alerts.email_confirmations import ConfirmedRecipients, EmailSendCap
    from app.domains.alerts.email_unsubscribes import EmailDeliveryLedger
    from app.domains.alerts.models import AlertEvent
    from app.domains.alerts.records import AlertSink, SinkType
    from app.domains.alerts.ses import EmailSender
    from app.domains.alerts.unsubscribe_links import RecipientLinker
    from app.domains.checks.ssrf import Resolver
    from app.domains.checks.transport import TransportFactory

SINKS_PACKAGE = "app.domains.alerts.sinks"
PLUGIN_ATTRIBUTE = "SINK"


class DeliveryError(Exception):
    """A delivery did not reach the sink's far end.

    Attributes:
        detail: Why, safe to store and show the tenant: never a secret or a full URL.
    """

    def __init__(self, detail: str) -> None:
        """Record why the delivery failed.

        Args:
            detail: Why, without any secret.
        """
        super().__init__(detail)
        self.detail = detail


class TransientDeliveryError(DeliveryError):
    """A failure worth retrying: a 5xx, a timeout, a network or DNS error.

    Attributes:
        retry_after: Seconds the far end asked to wait, None to use the retry schedule.
    """

    def __init__(self, detail: str, *, retry_after: float | None = None) -> None:
        """Record the failure and any wait the far end asked for.

        Args:
            detail: Why, without any secret.
            retry_after: Seconds to wait before the next attempt, or None.
        """
        super().__init__(detail)
        self.retry_after = retry_after


class RateLimitedError(TransientDeliveryError):
    """The far end answered 429; the next attempt waits for its Retry-After."""


class PermanentDeliveryError(DeliveryError):
    """A failure no retry will fix, such as a 401 or a refused target.

    Attributes:
        disable_sink: True when the sink itself is broken and must stop receiving deliveries.
    """

    def __init__(self, detail: str, *, disable_sink: bool) -> None:
        """Record the failure and whether it disables the sink.

        Args:
            detail: Why, without any secret.
            disable_sink: Whether the sink must be turned off.
        """
        super().__init__(detail)
        self.disable_sink = disable_sink


class SinkConfig(BaseModel):
    """A sink type's configuration: a public part, and secrets named in `secret_fields`.

    Secret fields are `SecretStr | None`, so an update can leave one out to keep the stored
    value. Every secret field not named in `optional_secret_fields` must be set once the
    stored and the given values are merged.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    secret_fields: ClassVar[tuple[str, ...]] = ()
    optional_secret_fields: ClassVar[tuple[str, ...]] = ()

    def missing_secrets(self) -> list[str]:
        """Name the required secrets this configuration does not carry.

        Returns:
            Each required secret field left unset, in declaration order.
        """
        given = self.secret_values()
        return [name for name in self.secret_fields if name not in given and name not in self.optional_secret_fields]

    def secret_values(self) -> dict[str, str]:
        """Return the plaintext of each secret this configuration carries.

        Returns:
            Each secret given, by field name; one left out is absent.
        """
        values: dict[str, str] = {}
        for name in self.secret_fields:
            value: object = getattr(self, name, None)
            if isinstance(value, SecretStr):
                values[name] = value.get_secret_value()
        return values

    def public(self) -> dict[str, JsonValue]:
        """Return the part of the configuration stored in the clear and shown on reads.

        Returns:
            The configuration without its secrets.
        """
        dumped: dict[str, JsonValue] = self.model_dump(mode="json", exclude=set(self.secret_fields), exclude_none=True)
        return dumped

    @classmethod
    def from_stored(cls, public: Mapping[str, JsonValue], secrets: Mapping[str, str]) -> Self:
        """Rebuild the configuration from its stored public part and its opened secrets.

        Args:
            public: The stored public part.
            secrets: The opened secrets, by field name.

        Returns:
            The configuration.
        """
        return cls.model_validate({**public, **secrets})

    async def vet(self, resolver: Resolver) -> None:
        """Check the configuration's targets before it is saved; nothing to check by default.

        Args:
            resolver: Resolves hostnames for the SSRF guard.
        """
        del resolver


@dataclass(frozen=True, slots=True)
class Delivery:
    """One incident change on its way to one sink.

    Attributes:
        sink: The sink.
        config: Its configuration, secrets opened.
        event: The change, keyed by the incident's `dedup_key`.
        external_id: The id the far end gave this incident's first delivery, if any.
    """

    sink: AlertSink
    config: SinkConfig
    event: AlertEvent
    external_id: str | None = None


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """How a delivery that raised nothing ended.

    Attributes:
        status: `delivered`; `skipped` when the sink type does not send this change or has
            nobody to send it to; `dropped_for_cap` when the org's send cap held it back.
        external_id: The id the far end gave the delivery, if any.
        detail: Why it was skipped or dropped, or what part of it was left out.
    """

    status: Literal["delivered", "skipped", "dropped_for_cap"]
    external_id: str | None = None
    detail: str | None = None


class Sink(Protocol):
    """Delivers an incident's trigger, updates and resolve to one sink type's far end.

    Each method raises a `TransientDeliveryError` to be retried, or a
    `PermanentDeliveryError` to be dropped, possibly disabling the sink.
    """

    async def trigger(self, delivery: Delivery) -> DeliveryResult:
        """Deliver an incident's opening.

        Args:
            delivery: The opening and the sink.

        Returns:
            The outcome.
        """
        ...

    async def update(self, delivery: Delivery) -> DeliveryResult:
        """Deliver a change to an open incident.

        Args:
            delivery: The change and the sink.

        Returns:
            The outcome.
        """
        ...

    async def resolve(self, delivery: Delivery) -> DeliveryResult:
        """Deliver an incident's resolution, paired with its trigger by `dedup_key`.

        Args:
            delivery: The resolution and the sink.

        Returns:
            The outcome.
        """
        ...


class SinkSecretStore(Protocol):
    """Reads and rewrites one stored sink's secrets, for sink types that rotate them."""

    def opened(self, org_id: str, sink_id: str) -> dict[str, str] | None:
        """Read a sink's stored secrets, opened.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.

        Returns:
            Each stored secret by field, or None when the sink is gone.
        """
        ...

    def replace(self, sink: AlertSink, secrets: Mapping[str, str]) -> None:
        """Seal and store new values for some of a sink's secrets, keeping the others.

        Args:
            sink: The sink, naming its org, id and type.
            secrets: The new plaintext values, by field.
        """
        ...


def _no_client_secret() -> SecretStr | None:
    """Answer that no OAuth client secret is configured.

    Returns:
        None.
    """
    return None


def _utc_now() -> datetime:
    """Return the current UTC time.

    Returns:
        The time.
    """
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class SinkDependencies:
    """What sink factories may draw on, injectable so tests never touch the network.

    Attributes:
        email_sender: Sends email; SES in production.
        email_from: The verified address alert email is sent from, empty when none is set.
        email_recipients: Answers which email recipients confirmed, None where nobody can,
            so email sends nothing.
        email_cap: The per-org daily email allowance, None where none can be spent, so
            email sends nothing.
        email_links: Builds each recipient's unsubscribe links, None where none can be
            signed, so email is retried rather than sent without one.
        email_ledger: Answers who unsubscribed and who was already reached, None where
            nobody can say, so email is retried.
        resolver: Resolves hostnames for the SSRF guard.
        transport_factory: Builds the transport pinned to a vetted address.
        clock: The current time, for signatures.
        standupless_alerts_url: The Standupless alert intake (`POST /v1/alerts`) URL, empty
            when none is configured.
        http_transport: The transport for calls to fixed first-party and vendor APIs, None
            for the default network one.
        dashboard_url: The Watchlamp dashboard origin, which tracker sinks link incidents to.
        linear_client_id: The Linear OAuth app's client id, empty when none is configured.
        linear_client_secret: Where the Linear OAuth app's client secret is read from.
        sink_secrets: Rewrites a sink's secrets when its far end rotates them, None where
            nothing may.
    """

    email_sender: EmailSender
    email_from: str = ""
    email_recipients: ConfirmedRecipients | None = None
    email_cap: EmailSendCap | None = None
    email_links: RecipientLinker | None = None
    email_ledger: EmailDeliveryLedger | None = None
    resolver: Resolver = field(default=system_resolver)
    transport_factory: TransportFactory = field(default=pinned_transport)
    clock: Callable[[], datetime] = field(default=_utc_now)
    standupless_alerts_url: str = ""
    http_transport: httpx.AsyncBaseTransport | None = None
    dashboard_url: str = ""
    linear_client_id: str = ""
    linear_client_secret: Callable[[], SecretStr | None] = field(default=_no_client_secret)
    sink_secrets: SinkSecretStore | None = None


@dataclass(frozen=True, slots=True)
class SinkPlugin:
    """One sink type: its configuration model and how to build its sink.

    Attributes:
        type: The sink type.
        config_model: Validates the type's configuration.
        build: Builds the sink from the shared dependencies.
        keeps_alerts_open: Whether the far end holds an alert open until it is resolved, so a
            test alert has to be closed again.
    """

    type: SinkType
    config_model: type[SinkConfig]
    build: Callable[[SinkDependencies], Sink]
    keeps_alerts_open: bool = False


class DuplicateSinkTypeError(ValueError):
    """Two plugins registered the same sink type."""


class SinkRegistry:
    """The sink types that can be configured and delivered to."""

    def __init__(self, plugins: Iterable[SinkPlugin]) -> None:
        """Register each plugin.

        Args:
            plugins: The plugins, one per sink type.

        Raises:
            DuplicateSinkTypeError: When two plugins claim one type.
        """
        self._plugins: dict[SinkType, SinkPlugin] = {}
        for plugin in plugins:
            if plugin.type in self._plugins:
                msg = f"sink type {plugin.type!r} is registered twice"
                raise DuplicateSinkTypeError(msg)
            self._plugins[plugin.type] = plugin

    def get(self, sink_type: SinkType) -> SinkPlugin | None:
        """Return the plugin for a sink type.

        Args:
            sink_type: The type.

        Returns:
            The plugin, or None when no module registers the type yet.
        """
        return self._plugins.get(sink_type)

    @property
    def types(self) -> tuple[SinkType, ...]:
        """The registered sink types, in registration order."""
        return tuple(self._plugins)


def discover_plugins(package_name: str = SINKS_PACKAGE) -> list[SinkPlugin]:
    """Import every module in a package and collect the `SINK` each exposes.

    Args:
        package_name: The package holding one module per sink type.

    Returns:
        The plugins, in module name order.
    """
    package = importlib.import_module(package_name)
    plugins: list[SinkPlugin] = []
    for module_info in sorted(pkgutil.iter_modules(package.__path__), key=lambda info: info.name):
        module = importlib.import_module(f"{package_name}.{module_info.name}")
        plugin: object = getattr(module, PLUGIN_ATTRIBUTE, None)
        if isinstance(plugin, SinkPlugin):
            plugins.append(plugin)
    return plugins


@lru_cache(maxsize=1)
def default_registry() -> SinkRegistry:
    """Return the registry of every sink module in the sinks package.

    Returns:
        The process-wide registry.
    """
    return SinkRegistry(discover_plugins())
