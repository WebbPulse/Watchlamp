"""The webhook sink: signing, status classification, and the SSRF guard on every hop."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.domains.alerts.registry import Delivery, PermanentDeliveryError, RateLimitedError, TransientDeliveryError
from app.domains.alerts.sinks.webhook import MAX_RESPONSE_BYTES, WebhookSink, WebhookSinkConfig
from app.domains.alerts.webhook import SIGNATURE_HEADER, verify_webhook_signature
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import (
    PRIVATE_IP,
    PUBLIC_IP,
    WEBHOOK_HOST,
    WEBHOOK_SECRET,
    WEBHOOK_URL,
    MockFactory,
    make_sink,
)
from tests.domains.checks.fakes import FakeResolver

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _config(url: str = WEBHOOK_URL) -> WebhookSinkConfig:
    """Build a webhook configuration.

    Args:
        url: The endpoint.

    Returns:
        The configuration.
    """
    return WebhookSinkConfig(url=SecretStr(url), secret=SecretStr(WEBHOOK_SECRET))


def _delivery(url: str = WEBHOOK_URL) -> Delivery:
    """Build a webhook delivery of a trigger.

    Args:
        url: The endpoint.

    Returns:
        The delivery.
    """
    return Delivery(sink=make_sink("webhook").sink, config=_config(url), event=make_event())


def _sink(
    factory: MockFactory,
    answers: dict[str, list[list[str]]] | None = None,
    *,
    deadline_s: float = 10.0,
    total_deadline_s: float = 40.0,
) -> tuple[WebhookSink, FakeResolver]:
    """Build a webhook sink over a mock transport and a scripted resolver.

    Args:
        factory: The mock transport factory.
        answers: The resolver's script; the webhook host resolves publicly by default.
        deadline_s: The per-hop deadline.
        total_deadline_s: The deadline for the whole delivery.

    Returns:
        The sink and its resolver.
    """
    resolver = FakeResolver(answers or {WEBHOOK_HOST: [[PUBLIC_IP]]})
    return WebhookSink(resolver, factory, lambda: NOW, deadline_s, total_deadline_s), resolver


async def test_a_trigger_is_signed_and_posted_to_the_vetted_address() -> None:
    """The receiver can verify the body with the shared secret, and the hop is pinned."""
    factory = MockFactory(lambda _request: httpx.Response(204))
    sink, _ = _sink(factory)

    result = await sink.trigger(_delivery())

    assert result.status == "delivered"
    (request,) = factory.requests
    assert request.method == "POST"
    assert str(request.url) == WEBHOOK_URL
    header = request.headers[SIGNATURE_HEADER]
    assert verify_webhook_signature(header, request.content, WEBHOOK_SECRET, int(NOW.timestamp())) == "valid"
    assert str(factory.targets[0].address) == PUBLIC_IP


async def test_an_update_is_skipped() -> None:
    """The v1 payload has no update action, so nothing is sent."""
    factory = MockFactory(lambda _request: httpx.Response(204))
    sink, _ = _sink(factory)

    assert (await sink.update(_delivery())).status == "skipped"
    assert factory.requests == []


@pytest.mark.parametrize("status_code", [500, 502, 503, 408])
async def test_server_errors_are_transient(status_code: int) -> None:
    """A 5xx or 408 is retried."""
    sink, _ = _sink(MockFactory(lambda _request: httpx.Response(status_code)))

    with pytest.raises(TransientDeliveryError) as raised:
        await sink.trigger(_delivery())
    assert not isinstance(raised.value, RateLimitedError)


async def test_a_timeout_is_transient() -> None:
    """A receiver that does not answer in time is retried."""

    def hang(request: httpx.Request) -> httpx.Response:
        """Time out.

        Args:
            request: The request.

        Raises:
            httpx.ReadTimeout: Always.
        """
        msg = "slow"
        raise httpx.ReadTimeout(msg, request=request)

    sink, _ = _sink(MockFactory(hang))

    with pytest.raises(TransientDeliveryError, match="timed out"):
        await sink.trigger(_delivery())


async def test_a_slow_drip_receiver_is_cut_off_at_the_deadline() -> None:
    """A receiver that trickles its answer cannot hold the worker past one hop's deadline."""

    async def drip() -> AsyncIterator[bytes]:
        """Send one byte every 50ms for two seconds.

        Yields:
            One byte at a time.
        """
        for _ in range(40):
            await asyncio.sleep(0.05)
            yield b"x"

    sink, _ = _sink(MockFactory(lambda _request: httpx.Response(200, content=drip())), deadline_s=0.2)

    with pytest.raises(TransientDeliveryError, match="timed out"):
        await sink.trigger(_delivery())


async def test_slow_redirect_hops_are_cut_off_at_the_delivery_deadline() -> None:
    """Hops that each finish inside their own deadline still cannot add up past the delivery's."""

    def slow_redirect(_request: httpx.Request) -> httpx.Response:
        """Redirect back to the webhook after a pause in the body.

        Args:
            _request: The request.

        Returns:
            A 307 whose body takes 150ms.
        """

        async def pause() -> AsyncIterator[bytes]:
            """Wait, then end the body.

            Yields:
                An empty chunk.
            """
            await asyncio.sleep(0.15)
            yield b""

        return httpx.Response(307, headers={"Location": WEBHOOK_URL}, content=pause())

    sink, resolver = _sink(MockFactory(slow_redirect), deadline_s=1.0, total_deadline_s=0.4)

    with pytest.raises(TransientDeliveryError, match="overran its deadline"):
        await sink.trigger(_delivery())
    assert len(resolver.calls) < 6


async def test_an_oversize_answer_is_not_read_in_full() -> None:
    """Only the first few KB of the answer are read; the rest is never pulled into memory."""
    chunk = b"x" * 1024
    pulled: list[int] = []

    async def flood() -> AsyncIterator[bytes]:
        """Offer ten megabytes in 1 KB chunks, counting each one pulled.

        Yields:
            One chunk at a time.
        """
        for index in range(10_000):
            pulled.append(index)
            yield chunk

    sink, _ = _sink(MockFactory(lambda _request: httpx.Response(200, content=flood())))

    assert (await sink.trigger(_delivery())).status == "delivered"
    assert len(pulled) * len(chunk) <= MAX_RESPONSE_BYTES


async def test_a_redirect_to_plain_http_is_refused_without_disabling() -> None:
    """The signed body and signature never travel in the clear, and the sink stays on."""

    def handle(request: httpx.Request) -> httpx.Response:
        """Redirect https to http, accept on http.

        Args:
            request: The request.

        Returns:
            A 307 or a 200.
        """
        if request.url.scheme == "https":
            return httpx.Response(307, headers={"Location": f"http://{WEBHOOK_HOST}/in"})
        return httpx.Response(200)

    factory = MockFactory(handle)
    sink, _ = _sink(factory)

    with pytest.raises(PermanentDeliveryError, match="not https") as raised:
        await sink.trigger(_delivery())
    assert raised.value.disable_sink is False
    assert [request.url.scheme for request in factory.requests] == ["https"]


async def test_429_carries_its_retry_after() -> None:
    """A rate limit is retried no sooner than the receiver asked."""
    sink, _ = _sink(MockFactory(lambda _request: httpx.Response(429, headers={"Retry-After": "120"})))

    with pytest.raises(RateLimitedError) as raised:
        await sink.trigger(_delivery())
    assert raised.value.retry_after == 120


@pytest.mark.parametrize("status_code", [401, 403])
async def test_auth_failures_disable_the_sink(status_code: int) -> None:
    """A receiver that refuses the credentials will keep refusing them."""
    sink, _ = _sink(MockFactory(lambda _request: httpx.Response(status_code)))

    with pytest.raises(PermanentDeliveryError) as raised:
        await sink.trigger(_delivery())
    assert raised.value.disable_sink is True


async def test_other_client_errors_are_dropped_without_disabling() -> None:
    """A 400 rejects this payload, not the sink."""
    sink, _ = _sink(MockFactory(lambda _request: httpx.Response(400)))

    with pytest.raises(PermanentDeliveryError) as raised:
        await sink.trigger(_delivery())
    assert raised.value.disable_sink is False


async def test_a_host_that_now_resolves_privately_is_refused_and_disables_the_sink() -> None:
    """DNS rebinding after save is caught at delivery, before any connection."""
    factory = MockFactory(lambda _request: httpx.Response(204))
    sink, _ = _sink(factory, {WEBHOOK_HOST: [[PRIVATE_IP]]})

    with pytest.raises(PermanentDeliveryError) as raised:
        await sink.trigger(_delivery())
    assert raised.value.disable_sink is True
    assert factory.requests == []
    assert "t0ps3cret" not in raised.value.detail


async def test_a_redirect_to_a_private_address_is_refused() -> None:
    """Every redirect hop is vetted again, so a public URL cannot bounce into the VPC."""

    def redirect(request: httpx.Request) -> httpx.Response:
        """Redirect the first hop to metadata.

        Args:
            request: The request.

        Returns:
            A 307 to a private host.
        """
        del request
        return httpx.Response(307, headers={"Location": "https://internal.example.com/"})

    factory = MockFactory(redirect)
    sink, resolver = _sink(factory, {WEBHOOK_HOST: [[PUBLIC_IP]], "internal.example.com": [[PRIVATE_IP]]})

    with pytest.raises(PermanentDeliveryError):
        await sink.trigger(_delivery())
    assert resolver.calls == [WEBHOOK_HOST, "internal.example.com"]
    assert len(factory.requests) == 1


async def test_a_public_redirect_is_followed_with_the_body() -> None:
    """A 308 to another public host keeps the method and the signed body."""

    def handle(request: httpx.Request) -> httpx.Response:
        """Redirect the first host, accept on the second.

        Args:
            request: The request.

        Returns:
            A 308 or a 200.
        """
        if request.url.host == WEBHOOK_HOST:
            return httpx.Response(308, headers={"Location": "https://moved.example.com/in"})
        return httpx.Response(200)

    factory = MockFactory(handle)
    sink, _ = _sink(factory, {WEBHOOK_HOST: [[PUBLIC_IP]], "moved.example.com": [["93.184.216.35"]]})

    assert (await sink.trigger(_delivery())).status == "delivered"
    first, second = factory.requests
    assert second.method == "POST"
    assert second.content == first.content


async def test_a_redirect_loop_is_dropped() -> None:
    """A receiver that redirects forever is given up on."""
    factory = MockFactory(lambda _request: httpx.Response(307, headers={"Location": WEBHOOK_URL}))
    sink, _ = _sink(factory)

    with pytest.raises(PermanentDeliveryError, match="redirected"):
        await sink.trigger(_delivery())


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/x",
        "https://localhost/x",
        "https://10.0.0.1/x",
        "https://169.254.169.254/latest",
        "https://user:pw@hooks.example.com/x",
        "https://hooks.example.com:22/x",
        "not a url",
    ],
    ids=[
        "plain-http",
        "localhost",
        "private-address",
        "link-local-metadata",
        "credentials-in-url",
        "privileged-port",
        "not-a-url",
    ],
)
def test_unsafe_urls_are_refused_at_validation(url: str) -> None:
    """The URL must be HTTPS to a public host on an allowed port, without credentials."""
    with pytest.raises(ValidationError):
        _config(url)


def test_a_short_secret_is_refused() -> None:
    """The signing secret must resist guessing."""
    with pytest.raises(ValidationError):
        WebhookSinkConfig(url=SecretStr(WEBHOOK_URL), secret=SecretStr("short"))


def test_the_url_and_secret_are_never_public() -> None:
    """Both are secret fields, so nothing of either is stored in the clear."""
    config = _config()

    assert config.public() == {}
    assert config.secret_values() == {"url": WEBHOOK_URL, "secret": WEBHOOK_SECRET}


async def test_vetting_resolves_the_host() -> None:
    """Saving a URL whose host resolves to a private address is refused."""
    with pytest.raises(ValueError, match="not public"):
        await _config().vet(FakeResolver({WEBHOOK_HOST: [[PRIVATE_IP]]}))
    with pytest.raises(ValueError, match="does not resolve"):
        await _config().vet(FakeResolver({}))
    await _config().vet(FakeResolver({WEBHOOK_HOST: [[PUBLIC_IP]]}))
