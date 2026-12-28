"""The Standupless sink: incidents page Standupless on-call through its alert intake.

Every change is one `POST /v1/alerts` (STUP-829) in the PagerDuty Events v2 shape, keyed by
the incident's `dedup_key`; the intake is idempotent on dedup key and action, so a retry is
safe. The tenant's integration key is the only secret: it is sealed at rest and sent as the
bearer credential, never logged or written into a delivery's detail. The intake URL is the
deployment's own, from settings, so no tenant input picks where the key is sent.

A 401 `invalid_key` or 403 `key_revoked` disables the sink; a 429 waits for its
Retry-After; a 5xx, a timeout or an unreadable 2xx is retried and, past the queue's receive
limit, dead-lettered.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, ClassVar, Final

import httpx
from pydantic import SecretStr, field_validator

from app.domains.alerts.registry import (
    DeliveryResult,
    PermanentDeliveryError,
    RateLimitedError,
    SinkConfig,
    SinkPlugin,
    TransientDeliveryError,
)
from app.domains.alerts.standupless import build_standupless_payload, parse_standupless_response

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from app.domains.alerts.registry import Delivery, Sink, SinkDependencies
    from app.domains.alerts.standupless import StanduplessDeliveryResult

MIN_KEY_LENGTH: Final = 16
MAX_KEY_LENGTH: Final = 512
DELIVERY_TIMEOUT_S: Final = 10.0
DELIVERY_DEADLINE_S: Final = 30.0


class StanduplessSinkConfig(SinkConfig):
    """The Standupless integration a tenant's alerts page through.

    Attributes:
        integration_key: The key minted on a Standupless team's alert integration, sent as
            the bearer credential. Sealed at rest.
    """

    secret_fields: ClassVar[tuple[str, ...]] = ("integration_key",)

    integration_key: SecretStr | None = None

    @field_validator("integration_key")
    @classmethod
    def _key_shape(cls, value: SecretStr | None) -> SecretStr | None:
        """Require a key of plausible length with no whitespace, so it is a valid bearer token.

        Args:
            value: The key, or None to keep the stored one.

        Returns:
            The key unchanged.

        Raises:
            ValueError: When the key is too short, too long, or contains whitespace.
        """
        if value is None:
            return value
        key = value.get_secret_value()
        if not MIN_KEY_LENGTH <= len(key) <= MAX_KEY_LENGTH or any(character.isspace() for character in key):
            msg = f"the integration key must be {MIN_KEY_LENGTH} to {MAX_KEY_LENGTH} characters with no spaces"
            raise ValueError(msg)
        return value


def _outcome(result: StanduplessDeliveryResult) -> DeliveryResult:
    """Turn a classified intake response into a delivery outcome, raising for any failure.

    Args:
        result: The classified response.

    Returns:
        Delivered with Standupless's alert id, or skipped when an acknowledge or resolve named
        a dedup key Standupless holds no alert for.

    Raises:
        RateLimitedError: On 429, carrying its Retry-After.
        TransientDeliveryError: On a 5xx, a timeout status or an unreadable success body.
        PermanentDeliveryError: On 401 or 403, disabling the sink, or on any other refusal.
    """
    if result.outcome == "success":
        if result.alert_status == "ignored" or not result.alert_id:
            return DeliveryResult(status="skipped", detail="Standupless holds no alert for this incident")
        return DeliveryResult(status="delivered", external_id=result.alert_id)
    detail = f"Standupless answered {result.http_status} ({result.error})"
    if result.error in {"invalid_key", "key_revoked"}:
        raise PermanentDeliveryError(detail, disable_sink=True)
    if result.error == "rate_limited":
        raise RateLimitedError(detail, retry_after=result.retry_after)
    if result.outcome == "retryable_failure":
        raise TransientDeliveryError(detail)
    raise PermanentDeliveryError(detail, disable_sink=False)


class StanduplessSink:
    """POSTs incident changes to the Standupless alert intake."""

    def __init__(
        self,
        intake_url: str,
        clock: Callable[[], datetime],
        transport: httpx.AsyncBaseTransport | None = None,
        deadline_s: float = DELIVERY_TIMEOUT_S,
        total_deadline_s: float = DELIVERY_DEADLINE_S,
    ) -> None:
        """Bind the sink to the intake and its network seam.

        Args:
            intake_url: The deployment's `POST /v1/alerts` URL, empty when none is configured.
            clock: The current time, for a Retry-After date.
            transport: The HTTP transport, or None for the default network one.
            deadline_s: The most one exchange may take per phase.
            total_deadline_s: The most a whole delivery may take.
        """
        self._intake_url = intake_url
        self._clock = clock
        self._transport = transport
        self._deadline_s = deadline_s
        self._total_deadline_s = total_deadline_s

    async def _post(self, delivery: Delivery) -> DeliveryResult:
        """Send the delivery's event to the intake and classify the answer.

        Args:
            delivery: The event and the sink.

        Returns:
            The outcome.

        Raises:
            TransientDeliveryError: When no intake URL is configured, or the request fails or
                overruns its deadline.
            PermanentDeliveryError: When the sink has no integration key.
        """
        if not self._intake_url:
            msg = "no Standupless alert intake URL is configured"
            raise TransientDeliveryError(msg)
        config = delivery.config
        if not isinstance(config, StanduplessSinkConfig) or config.integration_key is None:
            msg = "the Standupless integration key is missing"
            raise PermanentDeliveryError(msg, disable_sink=True)
        headers = {"Authorization": f"Bearer {config.integration_key.get_secret_value()}"}
        try:
            async with (
                asyncio.timeout(self._total_deadline_s),
                httpx.AsyncClient(
                    transport=self._transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=httpx.Timeout(self._deadline_s),
                ) as client,
            ):
                response = await client.post(
                    self._intake_url, json=build_standupless_payload(delivery.event), headers=headers
                )
        except (TimeoutError, httpx.TimeoutException) as error:
            msg = "the Standupless alert intake timed out"
            raise TransientDeliveryError(msg) from error
        except httpx.HTTPError as error:
            msg = f"the Standupless alert intake request failed: {type(error).__name__}"
            raise TransientDeliveryError(msg) from error
        return _outcome(
            parse_standupless_response(response.status_code, response.content, response.headers, self._clock())
        )

    async def trigger(self, delivery: Delivery) -> DeliveryResult:
        """Open, or append to, the Standupless alert for the incident.

        Args:
            delivery: The opening and the sink.

        Returns:
            The outcome, carrying Standupless's alert id.
        """
        return await self._post(delivery)

    async def update(self, delivery: Delivery) -> DeliveryResult:
        """Send a change to an open incident; Standupless appends it to the open alert.

        Args:
            delivery: The change and the sink.

        Returns:
            The outcome.
        """
        return await self._post(delivery)

    async def resolve(self, delivery: Delivery) -> DeliveryResult:
        """Resolve the Standupless alert paired with the incident's trigger by `dedup_key`.

        Args:
            delivery: The resolution and the sink.

        Returns:
            The outcome.
        """
        return await self._post(delivery)


def _build(dependencies: SinkDependencies) -> Sink:
    """Build the Standupless sink from the shared dependencies.

    Args:
        dependencies: The intake URL, the HTTP transport and the clock.

    Returns:
        The sink.
    """
    return StanduplessSink(dependencies.standupless_alerts_url, dependencies.clock, dependencies.http_transport)


SINK: Final = SinkPlugin(type="standupless", config_model=StanduplessSinkConfig, build=_build, keeps_alerts_open=True)
