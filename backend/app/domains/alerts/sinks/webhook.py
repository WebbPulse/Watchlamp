"""The webhook sink: a signed JSON POST to a tenant's HTTPS endpoint.

The URL and the signing secret are both sealed, since a webhook URL often carries a token
of its own. The URL is vetted by the SSRF guard when the sink is saved, and again before
every delivery and every redirect hop, each hop pinned to the address that was vetted and
refused unless it is https, so a redirect cannot send the signed body in the clear. Each
hop has one deadline for the whole exchange, and at most a few KB of the answer are read.
The whole delivery, every hop together, has its own deadline well inside the worker
Lambda's 60s timeout, so an overrun is a retry the worker records rather than a timeout
that kills the invocation.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, ClassVar, Final

import httpx
from pydantic import HttpUrl, SecretStr, ValidationError, field_validator

from app.domains.alerts.registry import (
    DeliveryResult,
    PermanentDeliveryError,
    RateLimitedError,
    SinkConfig,
    SinkPlugin,
    TransientDeliveryError,
)
from app.domains.alerts.standupless import parse_retry_after
from app.domains.alerts.webhook import sign_webhook
from app.domains.checks.models import MAX_REDIRECTS
from app.domains.checks.ssrf import DnsResolutionError, SsrfBlockedError, vet_url
from app.domains.monitors.models import validate_target

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from app.domains.alerts.registry import Delivery, Sink, SinkDependencies
    from app.domains.checks.ssrf import Resolver, VettedTarget
    from app.domains.checks.transport import TransportFactory

MIN_SECRET_LENGTH: Final = 16
MAX_SECRET_LENGTH: Final = 256
MAX_URL_LENGTH: Final = 2048
DELIVERY_TIMEOUT_S: Final = 10.0
DELIVERY_DEADLINE_S: Final = 40.0
MAX_RESPONSE_BYTES: Final = 4096
HTTP_UNAUTHORIZED: Final = 401
HTTP_FORBIDDEN: Final = 403
HTTP_REQUEST_TIMEOUT: Final = 408
HTTP_TOO_MANY_REQUESTS: Final = 429
HTTP_SERVER_ERROR: Final = 500


def validate_webhook_url(url: str) -> str:
    """Vet a webhook URL without resolving it: HTTPS, no credentials, a public host and port.

    Args:
        url: The URL as given.

    Returns:
        The URL as given.

    Raises:
        ValueError: When the URL is malformed, not HTTPS, or names a blocked target.
    """
    if len(url) > MAX_URL_LENGTH:
        msg = f"the URL is longer than {MAX_URL_LENGTH} characters"
        raise ValueError(msg)
    try:
        parsed = HttpUrl(url)
    except ValidationError:
        msg = "the URL is not a valid HTTP URL"
        raise ValueError(msg) from None
    if parsed.scheme != "https":
        msg = "a webhook URL must use https"
        raise ValueError(msg)
    validate_target(parsed)
    return url


class WebhookSinkConfig(SinkConfig):
    """Where a webhook is sent and the secret it is signed with.

    Attributes:
        url: The HTTPS endpoint. Sealed, since it may carry a token.
        secret: The signing secret, shared with the receiver to verify `Watchlamp-Signature`.
    """

    secret_fields: ClassVar[tuple[str, ...]] = ("url", "secret")

    url: SecretStr | None = None
    secret: SecretStr | None = None

    @field_validator("url")
    @classmethod
    def _vet_url(cls, value: SecretStr | None) -> SecretStr | None:
        """Vet the URL's shape at write time.

        Args:
            value: The URL, or None to keep the stored one.

        Returns:
            The URL unchanged.
        """
        if value is not None:
            validate_webhook_url(value.get_secret_value())
        return value

    @field_validator("secret")
    @classmethod
    def _secret_length(cls, value: SecretStr | None) -> SecretStr | None:
        """Require a signing secret long enough to resist guessing.

        Args:
            value: The secret, or None to keep the stored one.

        Returns:
            The secret unchanged.

        Raises:
            ValueError: When the secret is too short or too long.
        """
        if value is not None and not MIN_SECRET_LENGTH <= len(value.get_secret_value()) <= MAX_SECRET_LENGTH:
            msg = f"the secret must be {MIN_SECRET_LENGTH} to {MAX_SECRET_LENGTH} characters"
            raise ValueError(msg)
        return value

    async def vet(self, resolver: Resolver) -> None:
        """Resolve the URL's host and refuse it unless every address is public.

        Args:
            resolver: Resolves the hostname.

        Raises:
            ValueError: When the URL is missing, blocked by the SSRF guard or does not resolve.
        """
        if self.url is None:
            msg = "a webhook needs a url"
            raise ValueError(msg)
        try:
            await vet_url(httpx.URL(self.url.get_secret_value()), resolver)
        except SsrfBlockedError:
            msg = "the URL resolves to an address that is not public"
            raise ValueError(msg) from None
        except DnsResolutionError:
            msg = "the URL's host does not resolve"
            raise ValueError(msg) from None


def _classify(response: httpx.Response, now: datetime) -> DeliveryResult:
    """Turn the final response into an outcome, raising for anything but success.

    Args:
        response: The receiver's response, redirects already followed.
        now: The current time, for a Retry-After date.

    Returns:
        A delivered outcome for any 2xx.

    Raises:
        RateLimitedError: On 429, carrying its Retry-After.
        TransientDeliveryError: On 408 or any 5xx.
        PermanentDeliveryError: On 401 or 403, disabling the sink, or any other status.
    """
    status = response.status_code
    if response.is_success:
        return DeliveryResult(status="delivered")
    if status == HTTP_TOO_MANY_REQUESTS:
        retry_after = parse_retry_after(response.headers.get("Retry-After"), now)
        msg = "the receiver answered 429"
        raise RateLimitedError(msg, retry_after=retry_after)
    if status in {HTTP_UNAUTHORIZED, HTTP_FORBIDDEN}:
        msg = f"the receiver refused the delivery with {status}"
        raise PermanentDeliveryError(msg, disable_sink=True)
    if status == HTTP_REQUEST_TIMEOUT or status >= HTTP_SERVER_ERROR:
        msg = f"the receiver answered {status}"
        raise TransientDeliveryError(msg)
    msg = f"the receiver rejected the delivery with {status}"
    raise PermanentDeliveryError(msg, disable_sink=False)


class WebhookSink:
    """POSTs signed webhooks, re-vetting the target on every hop."""

    def __init__(
        self,
        resolver: Resolver,
        transport_factory: TransportFactory,
        clock: Callable[[], datetime],
        deadline_s: float = DELIVERY_TIMEOUT_S,
        total_deadline_s: float = DELIVERY_DEADLINE_S,
    ) -> None:
        """Bind the sink to its network seams.

        Args:
            resolver: Resolves hostnames for the SSRF guard.
            transport_factory: Builds the transport pinned to each vetted address.
            clock: The current time, for the signature timestamp.
            deadline_s: The most one hop may take, from connecting to the last byte read.
            total_deadline_s: The most a whole delivery may take, every redirect hop included.
        """
        self._resolver = resolver
        self._transport_factory = transport_factory
        self._clock = clock
        self._deadline_s = deadline_s
        self._total_deadline_s = total_deadline_s

    async def _exchange(self, request: httpx.Request, target: VettedTarget) -> httpx.Response:
        """Send one hop pinned to its vetted address, reading at most `MAX_RESPONSE_BYTES`.

        Args:
            request: The request for this hop.
            target: The vetted target to connect to.

        Returns:
            The response, closed, its status and headers intact.
        """
        async with httpx.AsyncClient(
            transport=self._transport_factory(target),
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self._deadline_s),
        ) as client:
            response = await client.send(request, stream=True)
            try:
                received = 0
                async for chunk in response.aiter_raw():
                    received += len(chunk)
                    if received >= MAX_RESPONSE_BYTES:
                        break
            finally:
                await response.aclose()
            return response

    async def _send_hop(self, request: httpx.Request) -> httpx.Response:
        """Vet one hop's URL and send the request pinned to the vetted address, within the deadline.

        Args:
            request: The request for this hop.

        Returns:
            The response, its body read no further than `MAX_RESPONSE_BYTES`.

        Raises:
            PermanentDeliveryError: When the hop is not https, or its target is blocked,
                which disables the sink.
            TransientDeliveryError: When the host does not resolve, the hop overruns its
                deadline, or the request fails.
        """
        if request.url.scheme != "https":
            msg = "the webhook was redirected to a URL that is not https"
            raise PermanentDeliveryError(msg, disable_sink=False)
        try:
            target = await vet_url(request.url, self._resolver)
        except SsrfBlockedError as error:
            msg = "the webhook target resolves to an address that is not public"
            raise PermanentDeliveryError(msg, disable_sink=True) from error
        except DnsResolutionError as error:
            msg = "the webhook host does not resolve"
            raise TransientDeliveryError(msg) from error
        try:
            async with asyncio.timeout(self._deadline_s):
                return await self._exchange(request, target)
        except (TimeoutError, httpx.TimeoutException) as error:
            msg = "the webhook timed out"
            raise TransientDeliveryError(msg) from error
        except httpx.HTTPError as error:
            msg = f"the webhook request failed: {type(error).__name__}"
            raise TransientDeliveryError(msg) from error

    async def _follow(self, request: httpx.Request, now: datetime) -> DeliveryResult:
        """Send the request, following and re-vetting a bounded number of redirects.

        Args:
            request: The signed first request.
            now: When it was signed, for a Retry-After date.

        Returns:
            The outcome of the final response.

        Raises:
            PermanentDeliveryError: When the redirects loop.
        """
        for _ in range(MAX_REDIRECTS + 1):
            response = await self._send_hop(request)
            next_request = response.next_request if response.is_redirect else None
            if next_request is None:
                return _classify(response, now)
            request = next_request
        msg = f"the webhook redirected more than {MAX_REDIRECTS} times"
        raise PermanentDeliveryError(msg, disable_sink=False)

    async def _deliver(self, delivery: Delivery) -> DeliveryResult:
        """Sign the event and POST it within the delivery deadline, redirects included.

        Args:
            delivery: The event and the sink.

        Returns:
            The outcome.

        Raises:
            PermanentDeliveryError: When the configuration is incomplete or redirects loop.
            TransientDeliveryError: When the delivery as a whole overruns its deadline.
        """
        config = delivery.config
        if not isinstance(config, WebhookSinkConfig) or config.url is None or config.secret is None:
            msg = "the webhook's url or secret is missing"
            raise PermanentDeliveryError(msg, disable_sink=True)
        now = self._clock()
        signed = sign_webhook(delivery.event, [config.secret.get_secret_value()], int(now.timestamp()))
        request = httpx.Request(
            "POST", config.url.get_secret_value(), content=signed["body"], headers=signed["headers"]
        )
        try:
            async with asyncio.timeout(self._total_deadline_s):
                return await self._follow(request, now)
        except TimeoutError as error:
            msg = "the webhook delivery overran its deadline"
            raise TransientDeliveryError(msg) from error

    async def trigger(self, delivery: Delivery) -> DeliveryResult:
        """POST an incident's opening.

        Args:
            delivery: The opening and the sink.

        Returns:
            The outcome.
        """
        return await self._deliver(delivery)

    async def update(self, delivery: Delivery) -> DeliveryResult:
        """Skip an update: the v1 webhook payload has no update action.

        Args:
            delivery: The change and the sink.

        Returns:
            A skipped outcome.
        """
        del delivery
        return DeliveryResult(status="skipped", detail="the v1 webhook payload has no update action")

    async def resolve(self, delivery: Delivery) -> DeliveryResult:
        """POST an incident's resolution.

        Args:
            delivery: The resolution and the sink.

        Returns:
            The outcome.
        """
        return await self._deliver(delivery)


def _build(dependencies: SinkDependencies) -> Sink:
    """Build the webhook sink from the shared dependencies.

    Args:
        dependencies: The resolver, transport factory and clock.

    Returns:
        The sink.
    """
    return WebhookSink(dependencies.resolver, dependencies.transport_factory, dependencies.clock)


SINK: Final = SinkPlugin(type="webhook", config_model=WebhookSinkConfig, build=_build)
