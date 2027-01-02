"""The probe through its public interface: `Prober.check` and `Prober.run_shard`."""

from __future__ import annotations

import asyncio
import ssl
import time
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import TYPE_CHECKING

import httpcore
import httpx
import pytest

from app.domains.checks.models import MAX_BODY_BYTES, CheckConfig
from app.domains.checks.probe import Prober
from app.domains.checks.ssrf import VettedTarget
from app.domains.checks.transport import PinnedNetworkBackend, PinnedTransport
from tests.domains.checks.fakes import FakeResolver

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from app.domains.checks.ssrf import IPAddress

    type Handler = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]

pytestmark = pytest.mark.anyio

PUBLIC = "93.184.216.34"
OTHER_PUBLIC = "93.184.216.35"
REGION = "us-west-2"


def make_config(**overrides: object) -> CheckConfig:
    """Build a check against https://example.com/ with overrides.

    Args:
        **overrides: Fields to set on the check.

    Returns:
        The validated check.
    """
    return CheckConfig.model_validate({"url": "https://example.com/", **overrides})


class MockFactory:
    """A transport factory that serves every target from one handler and records the targets."""

    def __init__(self, handler: Handler) -> None:
        """Serve requests with a handler.

        Args:
            handler: Answers each request.
        """
        self.handler = handler
        self.targets: list[VettedTarget] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, target: VettedTarget) -> httpx.AsyncBaseTransport:
        """Build a mock transport for a vetted target.

        Args:
            target: The vetted target.

        Returns:
            A mock transport over the handler.
        """
        self.targets.append(target)

        async def handle(request: httpx.Request) -> httpx.Response:
            """Record the request and delegate to the handler.

            Args:
                request: The request.

            Returns:
                The handler's response.
            """
            self.requests.append(request)
            result = self.handler(request)
            return result if isinstance(result, httpx.Response) else await result

        return httpx.MockTransport(handle)


def prober(handler: Handler, resolver: FakeResolver | None = None) -> tuple[Prober, MockFactory, FakeResolver]:
    """Build a prober over a mock transport and a scripted resolver.

    Args:
        handler: Answers each request.
        resolver: The resolver; by default example.com resolves to a public address.

    Returns:
        The prober, its transport factory and its resolver.
    """
    resolver = resolver or FakeResolver({"example.com": [[PUBLIC]]})
    factory = MockFactory(handler)
    return Prober(region=REGION, resolver=resolver, transport_factory=factory), factory, resolver


def ok(_request: httpx.Request) -> httpx.Response:
    """Answer 200 with a small body.

    Args:
        _request: The request, unused.

    Returns:
        A 200 response.
    """
    return httpx.Response(200, text="all systems operational")


@dataclass
class WireLog:
    """What a recording network backend saw."""

    connects: list[tuple[str, int]] = field(default_factory=list)
    sni: list[str | None] = field(default_factory=list)
    written: list[bytes] = field(default_factory=list)


class RecordingStream(httpcore.AsyncNetworkStream):
    """A mock network stream that records TLS server names and written bytes."""

    def __init__(self, inner: httpcore.AsyncNetworkStream, log: WireLog) -> None:
        """Wrap a mock stream.

        Args:
            inner: The mock stream serving the canned response.
            log: Where to record what happens.
        """
        self._inner = inner
        self._log = log

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:  # noqa: ASYNC109
        """Read from the canned response.

        Args:
            max_bytes: The most bytes to read.
            timeout: The read timeout.

        Returns:
            The next bytes.
        """
        return await self._inner.read(max_bytes, timeout)

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:  # noqa: ASYNC109
        """Record written bytes.

        Args:
            buffer: The bytes written.
            timeout: The write timeout, unused.
        """
        del timeout
        self._log.written.append(buffer)

    async def aclose(self) -> None:
        """Close the inner stream."""
        await self._inner.aclose()

    async def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,  # noqa: ASYNC109
    ) -> httpcore.AsyncNetworkStream:
        """Record the SNI server name and pretend the handshake succeeded.

        Args:
            ssl_context: The TLS context, unused.
            server_hostname: The SNI name.
            timeout: The handshake timeout, unused.

        Returns:
            This stream.
        """
        del ssl_context, timeout
        self._log.sni.append(server_hostname)
        return self

    def get_extra_info(self, info: str) -> object:
        """Delegate stream metadata to the mock.

        Args:
            info: The metadata key.

        Returns:
            The mock's answer.
        """
        return self._inner.get_extra_info(info)


class RecordingBackend(httpcore.AsyncNetworkBackend):
    """A mock network backend that records where it was asked to connect."""

    def __init__(self, response: list[bytes]) -> None:
        """Serve a canned HTTP/1.1 response on every connection.

        Args:
            response: The raw response chunks.
        """
        self._mock = httpcore.AsyncMockBackend(response)
        self.log = WireLog()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore.AsyncNetworkStream:
        """Record the destination and open a mock stream.

        Args:
            host: The address connected to.
            port: The port connected to.
            timeout: The connect timeout.
            local_address: The local address, unused.
            socket_options: Socket options, unused.

        Returns:
            A recording stream over the canned response.
        """
        del local_address, socket_options
        self.log.connects.append((host, port))
        return RecordingStream(await self._mock.connect_tcp(host, port, timeout), self.log)


CANNED_OK = [b"HTTP/1.1 200 OK\r\n", b"Content-Length: 2\r\n", b"\r\n", b"ok"]


async def test_healthy_check_is_up() -> None:
    """A 200 within the default range is up, with the region and status recorded."""
    probe, factory, _ = prober(ok)
    result = await probe.check(make_config())
    assert result.outcome == "up"
    assert result.status_code == 200
    assert result.error_kind is None
    assert result.region == REGION
    assert result.final_url == "https://example.com/"
    assert result.latency_ms >= 0
    assert result.timings.dns_ms is not None
    assert factory.targets[0].address.compressed == PUBLIC


async def test_region_is_a_parameter() -> None:
    """The same code reports whichever region it runs in."""
    resolver = FakeResolver({"example.com": [[PUBLIC]]})
    confirmer = Prober(region="us-east-1", resolver=resolver, transport_factory=MockFactory(ok))
    assert (await confirmer.check(make_config())).region == "us-east-1"


async def test_request_carries_method_headers_and_body() -> None:
    """The configured method, headers and body are sent, with Host from the URL."""
    probe, factory, _ = prober(ok)
    await probe.check(make_config(method="POST", headers={"X-Watchlamp-Check": "s3cret"}, body='{"ping":1}'))
    sent = factory.requests[0]
    assert sent.method == "POST"
    assert sent.headers["x-watchlamp-check"] == "s3cret"
    assert sent.headers["host"] == "example.com"
    assert sent.content == b'{"ping":1}'


@pytest.mark.parametrize("headers", [{"X-Key": "s3cret-caf\u00e9"}, {"X-K\u00e9y": "s3cret"}])
async def test_a_header_outside_ascii_is_a_failed_result(headers: dict[str, str]) -> None:
    """A stored header that cannot be encoded fails its own check and leaves the shard running."""
    probe, factory, _ = prober(ok)
    failed, healthy = await probe.run_shard([make_config(headers=headers), make_config()])
    assert (failed.outcome, failed.error_kind) == ("down", "connect")
    assert failed.error_detail is not None
    assert repr(next(iter(headers))) in failed.error_detail
    assert "s3cret" not in failed.error_detail
    assert healthy.outcome == "up"
    assert len(factory.requests) == 1


async def test_a_header_the_client_refuses_fails_without_its_value() -> None:
    """The HTTP client quotes a value it refuses to send, and the result must not repeat it."""
    backend = RecordingBackend(CANNED_OK)
    probe = Prober(
        region=REGION,
        resolver=FakeResolver({"example.com": [[PUBLIC]]}),
        transport_factory=lambda target: PinnedTransport(target, network_backend=backend),
    )
    result = await probe.check(make_config(headers={"X-Key": "s3cret\nX-Injected: yes"}))
    assert (result.outcome, result.error_kind) == ("down", "connect")
    assert result.error_detail == "the request could not be sent; check its headers"
    assert backend.log.written == []


async def test_status_mismatch_is_down() -> None:
    """A status outside the expected set is down with `status_mismatch`."""
    probe, _, _ = prober(lambda _r: httpx.Response(503))
    result = await probe.check(make_config())
    assert result.outcome == "down"
    assert result.error_kind == "status_mismatch"
    assert result.status_code == 503


async def test_expected_status_can_accept_errors() -> None:
    """A check can expect a non-2xx code."""
    probe, _, _ = prober(lambda _r: httpx.Response(404))
    assert (await probe.check(make_config(expected_status=[404]))).outcome == "up"


async def test_keyword_must_be_absent() -> None:
    """A `not_contains` keyword passes when the body lacks it and says so when it does not."""
    probe, _, _ = prober(ok)
    passing = await probe.check(
        make_config(assertion={"kind": "keyword", "keyword": "Operational", "match": "not_contains"})
    )
    failing = await probe.check(
        make_config(assertion={"kind": "keyword", "keyword": "operational", "match": "not_contains"})
    )
    assert passing.outcome == "up"
    assert failing.error_kind == "assertion_failed"
    assert failing.error_detail == "body contains 'operational'"


async def test_keyword_assertion() -> None:
    """The keyword assertion passes on a match and fails with `assertion_failed` otherwise."""
    probe, _, _ = prober(ok)
    passing = await probe.check(make_config(assertion={"kind": "keyword", "keyword": "operational"}))
    failing = await probe.check(make_config(assertion={"kind": "keyword", "keyword": "Operational"}))
    assert passing.outcome == "up"
    assert failing.outcome == "down"
    assert failing.error_kind == "assertion_failed"


@pytest.mark.parametrize(
    ("assertion", "passes"),
    [
        ({"kind": "json_path", "path": "$.status"}, True),
        ({"kind": "json_path", "path": "$.status", "equals": "ok"}, True),
        ({"kind": "json_path", "path": "$.checks[1].healthy", "equals": True}, True),
        ({"kind": "json_path", "path": "$.checks[1].healthy", "equals": 1}, False),
        ({"kind": "json_path", "path": "$.checks[2]"}, False),
        ({"kind": "json_path", "path": "$.missing"}, False),
        ({"kind": "json_path", "path": "$.note", "equals": None}, True),
        ({"kind": "json_path", "path": "$.status", "equals": "degraded"}, False),
    ],
)
async def test_json_path_assertion(assertion: dict[str, object], passes: bool) -> None:  # noqa: FBT001
    """JSONPath assertions check presence and, when `equals` is given, the exact JSON value."""
    payload = {"status": "ok", "note": None, "checks": [{"healthy": False}, {"healthy": True}]}
    probe, _, _ = prober(lambda _r: httpx.Response(200, json=payload))
    result = await probe.check(make_config(assertion=assertion))
    assert (result.outcome == "up") is passes
    assert (result.error_kind == "assertion_failed") is not passes


async def test_json_path_on_non_json_fails() -> None:
    """A JSONPath assertion against a non-JSON body fails."""
    probe, _, _ = prober(ok)
    result = await probe.check(make_config(assertion={"kind": "json_path", "path": "$"}))
    assert result.error_kind == "assertion_failed"


async def test_body_over_one_megabyte_is_too_large() -> None:
    """Reading stops past 1 MB and the check is down with `too_large`."""
    probe, _, _ = prober(lambda _r: httpx.Response(200, content=b"x" * (MAX_BODY_BYTES + 1)))
    result = await probe.check(make_config())
    assert result.outcome == "down"
    assert result.error_kind == "too_large"


async def test_body_of_exactly_one_megabyte_is_read() -> None:
    """A body at the cap is read and asserted on."""
    body = b"x" * (MAX_BODY_BYTES - 3) + b"end"
    probe, _, _ = prober(lambda _r: httpx.Response(200, content=body))
    result = await probe.check(make_config(assertion={"kind": "keyword", "keyword": "end"}))
    assert result.outcome == "up"


async def test_head_requests_skip_the_body() -> None:
    """HEAD checks never read a body."""
    probe, _, _ = prober(lambda _r: httpx.Response(200, content=b"x" * (MAX_BODY_BYTES + 1)))
    assert (await probe.check(make_config(method="HEAD"))).outcome == "up"


async def test_slow_response_times_out() -> None:
    """A response slower than `timeout_ms` is down with `timeout`, bounded by the timeout."""

    async def slow(_request: httpx.Request) -> httpx.Response:
        """Answer after 5 s.

        Args:
            _request: The request, unused.

        Returns:
            A 200 response, too late.
        """
        await asyncio.sleep(5)
        return httpx.Response(200)

    probe, _, _ = prober(slow)
    result = await probe.check(make_config(timeout_ms=50))
    assert result.outcome == "down"
    assert result.error_kind == "timeout"
    assert result.status_code is None
    assert result.latency_ms < 2000


async def test_slow_dns_counts_against_the_timeout() -> None:
    """The timeout covers DNS resolution too."""

    async def slow_resolver(_host: str, _port: int) -> list[IPAddress]:
        """Never answer in time.

        Args:
            _host: The hostname, unused.
            _port: The port, unused.

        Returns:
            Nothing in time.
        """
        await asyncio.sleep(5)
        return []

    probe = Prober(region=REGION, resolver=slow_resolver, transport_factory=MockFactory(ok))
    assert (await probe.check(make_config(timeout_ms=50))).error_kind == "timeout"


async def test_httpx_timeout_is_classified() -> None:
    """A transport-level timeout is `timeout`."""

    def raise_timeout(request: httpx.Request) -> httpx.Response:
        """Raise a read timeout.

        Args:
            request: The request.

        Raises:
            httpx.ReadTimeout: Always.
        """
        msg = "read timed out"
        raise httpx.ReadTimeout(msg, request=request)

    probe, _, _ = prober(raise_timeout)
    assert (await probe.check(make_config())).error_kind == "timeout"


async def test_connection_refused_is_connect() -> None:
    """A refused connection is `connect`."""

    def refuse(request: httpx.Request) -> httpx.Response:
        """Refuse the connection.

        Args:
            request: The request.

        Raises:
            httpx.ConnectError: Always.
        """
        msg = "connection refused"
        raise httpx.ConnectError(msg, request=request)

    probe, _, _ = prober(refuse)
    assert (await probe.check(make_config())).error_kind == "connect"


async def test_certificate_failure_is_tls() -> None:
    """A connect error caused by an SSL error is `tls`."""

    def bad_certificate(request: httpx.Request) -> httpx.Response:
        """Fail certificate verification.

        Args:
            request: The request.

        Raises:
            httpx.ConnectError: Caused by a certificate verification error.
        """
        msg = "certificate verify failed"
        raise httpx.ConnectError(msg, request=request) from ssl.SSLCertVerificationError(msg)

    probe, _, _ = prober(bad_certificate)
    assert (await probe.check(make_config())).error_kind == "tls"


async def test_unresolvable_host_is_dns() -> None:
    """A hostname that does not resolve is `dns` and nothing is sent."""
    probe, factory, _ = prober(ok, FakeResolver({}))
    result = await probe.check(make_config())
    assert result.error_kind == "dns"
    assert factory.requests == []


@pytest.mark.parametrize("address", ["10.0.0.5", "169.254.169.254", "fd00:ec2::254", "::ffff:127.0.0.1", "100.64.1.1"])
async def test_private_resolution_is_blocked_before_connecting(address: str) -> None:
    """A hostname resolving into a blocked range is `ssrf_blocked` and no transport is built."""
    probe, factory, _ = prober(ok, FakeResolver({"example.com": [[address]]}))
    result = await probe.check(make_config())
    assert result.outcome == "down"
    assert result.error_kind == "ssrf_blocked"
    assert factory.targets == []


async def test_blocked_port_in_url() -> None:
    """A privileged port in the configured URL is blocked."""
    probe, factory, _ = prober(ok)
    assert (await probe.check(make_config(url="http://example.com:6379/"))).outcome == "up"
    assert (await probe.check(make_config(url="http://example.com:25/"))).error_kind == "ssrf_blocked"
    assert len(factory.targets) == 1


def redirect_to(location: str) -> Handler:
    """Build a handler that redirects example.com and answers 200 elsewhere.

    Args:
        location: Where example.com redirects.

    Returns:
        The handler.
    """

    def handle(request: httpx.Request) -> httpx.Response:
        """Redirect requests for example.com.

        Args:
            request: The request.

        Returns:
            A 302 for example.com, otherwise a 200.
        """
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"Location": location})
        return httpx.Response(200, text="landed")

    return handle


async def test_redirect_to_private_host_is_blocked() -> None:
    """A redirect hop whose host resolves privately is re-vetted and blocked."""
    resolver = FakeResolver({"example.com": [[PUBLIC]], "internal.example": [["10.0.0.5"]]})
    probe, factory, _ = prober(redirect_to("http://internal.example/admin"), resolver)
    result = await probe.check(make_config(follow_redirects=True))
    assert result.error_kind == "ssrf_blocked"
    assert [request.url.host for request in factory.requests] == ["example.com"]
    assert resolver.calls == ["example.com", "internal.example"]


@pytest.mark.parametrize(
    "location",
    ["http://169.254.169.254/latest/meta-data/", "http://[::1]:8080/", "http://127.0.0.1/", "gopher://example.org/"],
)
async def test_redirect_to_blocked_literal_is_blocked(location: str) -> None:
    """A redirect straight to a blocked address literal or scheme is refused."""
    probe, factory, _ = prober(redirect_to(location))
    result = await probe.check(make_config(follow_redirects=True))
    assert result.error_kind == "ssrf_blocked"
    assert len(factory.requests) == 1


async def test_public_redirect_is_followed_and_repinned() -> None:
    """A redirect to another public host is vetted, pinned to its own address and followed."""
    resolver = FakeResolver({"example.com": [[PUBLIC]], "www.example.org": [[OTHER_PUBLIC]]})
    probe, factory, _ = prober(redirect_to("https://www.example.org/home"), resolver)
    result = await probe.check(make_config(follow_redirects=True))
    assert result.outcome == "up"
    assert result.status_code == 200
    assert result.final_url == "https://www.example.org/home"
    assert [(t.hostname, t.address.compressed) for t in factory.targets] == [
        ("example.com", PUBLIC),
        ("www.example.org", OTHER_PUBLIC),
    ]


SECRET_HEADERS = {
    "X-Api-Key": "k-secret",
    "Authorization": "a-secret",
    "Cookie": "session=c-secret",
    "Content-Type": "application/x-secret",
}


def redirect_by_url(hops: dict[str, httpx.Response]) -> Handler:
    """Build a handler that answers listed URLs with a scripted response and 200 elsewhere.

    Args:
        hops: The response for each redirecting URL.

    Returns:
        The handler.
    """
    return lambda request: hops.get(str(request.url)) or httpx.Response(200, text="landed")


def public_resolver() -> FakeResolver:
    """Build a resolver under which every host the redirect tests use is public.

    Returns:
        The resolver.
    """
    return FakeResolver({"example.com": [[PUBLIC]], "www.example.com": [[PUBLIC]], "other.example": [[OTHER_PUBLIC]]})


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize(
    ("url", "location"),
    [
        ("https://example.com/", "https://other.example/"),
        ("https://example.com/", "https://www.example.com/"),
        ("https://example.com/", "https://example.com:8443/"),
        ("https://example.com/", "http://example.com/"),
        ("http://example.com/", "https://example.com/"),
    ],
    ids=["host", "subdomain", "port", "downgrade", "upgrade"],
)
async def test_cross_origin_redirect_drops_every_configured_header(url: str, location: str, status: int) -> None:
    """No configured header reaches another scheme, host or port."""
    handler = redirect_by_url({url: httpx.Response(status, headers={"Location": location})})
    probe, factory, _ = prober(handler, public_resolver())
    result = await probe.check(make_config(url=url, headers=SECRET_HEADERS, follow_redirects=True))
    first, second = factory.requests
    assert result.outcome == "up"
    assert result.final_url == location
    assert {name: first.headers[name] for name in SECRET_HEADERS} == SECRET_HEADERS
    assert dict(second.headers) == {"host": httpx.URL(location).netloc.decode()}


@pytest.mark.parametrize("location", ["/next", "https://example.com/next", "https://EXAMPLE.com:443/next"])
async def test_same_origin_redirect_keeps_configured_headers(location: str) -> None:
    """A redirect within the origin, however it is spelled, still carries the headers."""
    handler = redirect_by_url({"https://example.com/": httpx.Response(302, headers={"Location": location})})
    probe, factory, _ = prober(handler)
    await probe.check(make_config(headers={"X-Api-Key": "k", "Authorization": "a"}, follow_redirects=True))
    assert [request.url.path for request in factory.requests] == ["/", "/next"]
    assert factory.requests[1].headers["X-Api-Key"] == "k"
    assert factory.requests[1].headers["Authorization"] == "a"


async def test_headers_stay_dropped_after_returning_to_the_first_origin() -> None:
    """Once a redirect leaves the origin, no later hop gets the headers back."""
    handler = redirect_by_url(
        {
            "https://example.com/": httpx.Response(302, headers={"Location": "https://other.example/"}),
            "https://other.example/": httpx.Response(302, headers={"Location": "/again"}),
            "https://other.example/again": httpx.Response(302, headers={"Location": "https://example.com/back"}),
        }
    )
    probe, factory, _ = prober(handler, public_resolver())
    result = await probe.check(make_config(headers=SECRET_HEADERS, follow_redirects=True))
    assert result.final_url == "https://example.com/back"
    assert len(factory.requests) == 4
    for request in factory.requests[1:]:
        assert set(request.headers) == {"host"}


@pytest.mark.parametrize("framing", [{}, {"Content-Length": "4"}, {"Transfer-Encoding": "chunked"}])
async def test_cross_origin_redirect_resends_the_body_with_its_own_framing(framing: dict[str, str]) -> None:
    """A 307 keeps the method and body, framed afresh rather than by a configured header."""
    handler = redirect_by_url(
        {"https://example.com/": httpx.Response(307, headers={"Location": "https://other.example/"})}
    )
    probe, factory, _ = prober(handler, public_resolver())
    await probe.check(make_config(method="POST", body="ping", headers=framing, follow_redirects=True))
    second = factory.requests[1]
    assert second.method == "POST"
    assert await second.aread() == b"ping"
    assert dict(second.headers) == {"host": "other.example", "content-length": "4"}


async def test_cross_origin_redirect_keeps_only_the_cookie_the_response_set() -> None:
    """A cookie the redirect response set for the parent domain is sent, the configured one is not."""
    headers = {"Location": "https://www.example.com/", "Set-Cookie": "seen=1; Domain=example.com; Path=/"}
    handler = redirect_by_url({"https://example.com/": httpx.Response(302, headers=headers)})
    probe, factory, _ = prober(handler, public_resolver())
    await probe.check(make_config(headers=SECRET_HEADERS, follow_redirects=True))
    assert dict(factory.requests[1].headers) == {"host": "www.example.com", "cookie": "seen=1"}


async def test_redirects_not_followed_by_default() -> None:
    """Without `follow_redirects` the 302 itself is evaluated."""
    probe, factory, _ = prober(redirect_to("http://internal.example/"))
    result = await probe.check(make_config())
    assert result.status_code == 302
    assert result.outcome == "up"
    assert len(factory.requests) == 1


async def test_redirect_hops_are_capped_at_five() -> None:
    """After five hops the last redirect is evaluated as the final response."""

    def loop(request: httpx.Request) -> httpx.Response:
        """Redirect forever.

        Args:
            request: The request.

        Returns:
            A 302 to the next step.
        """
        step = int(request.url.params.get("n", "0"))
        return httpx.Response(302, headers={"Location": f"/?n={step + 1}"})

    probe, factory, _ = prober(loop)
    result = await probe.check(make_config(follow_redirects=True, expected_status=[200]))
    assert len(factory.requests) == 6
    assert result.error_kind == "status_mismatch"
    assert result.status_code == 302


async def test_dns_rebinding_cannot_move_the_connection() -> None:
    """The connection goes to the vetted address with SNI and Host on the hostname.

    The resolver answers public first and private afterwards; the pinned
    transport never resolves again, and the next check sees the private
    answer and is blocked before connecting.
    """
    resolver = FakeResolver({"example.com": [[PUBLIC], ["127.0.0.1"]]})
    backend = RecordingBackend(CANNED_OK)
    probe = Prober(
        region=REGION,
        resolver=resolver,
        transport_factory=lambda target: PinnedTransport(target, network_backend=backend),
    )
    result = await probe.check(make_config())
    assert result.outcome == "up"
    assert backend.log.connects == [(PUBLIC, 443)]
    assert backend.log.sni == ["example.com"]
    assert any(b"Host: example.com" in chunk for chunk in backend.log.written)
    assert resolver.calls == ["example.com"]
    assert result.timings.connect_ms is not None
    assert result.timings.tls_ms is not None
    assert result.timings.ttfb_ms is not None

    rebound = await probe.check(make_config())
    assert rebound.error_kind == "ssrf_blocked"
    assert backend.log.connects == [(PUBLIC, 443)]


async def test_pinned_backend_refuses_other_destinations() -> None:
    """The pinned backend will not connect anywhere but its vetted host and port."""
    target = VettedTarget(scheme="https", hostname="example.com", port=443, address=ip_address(PUBLIC))
    backend = PinnedNetworkBackend(target, RecordingBackend(CANNED_OK))
    with pytest.raises(httpcore.ConnectError):
        await backend.connect_tcp("attacker.example", 443)
    with pytest.raises(httpcore.ConnectError):
        await backend.connect_tcp("example.com", 8443)


async def test_degraded_when_slower_than_max_latency() -> None:
    """A healthy but slow response is degraded, not down."""

    async def slowish(_request: httpx.Request) -> httpx.Response:
        """Answer after 50 ms.

        Args:
            _request: The request, unused.

        Returns:
            A 200 response.
        """
        await asyncio.sleep(0.05)
        return httpx.Response(200)

    probe, _, _ = prober(slowish)
    result = await probe.check(make_config(max_latency_ms=10))
    assert result.outcome == "degraded"
    assert result.error_kind is None


async def test_shard_runs_concurrently_within_the_limit() -> None:
    """A shard runs checks in parallel, never above the limit, and keeps input order."""
    in_flight = 0
    peak = 0

    async def tracked(request: httpx.Request) -> httpx.Response:
        """Track concurrency while answering with the request's own path.

        Args:
            request: The request.

        Returns:
            A 200 echoing the path.
        """
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.02)
        in_flight -= 1
        return httpx.Response(200, text=request.url.path)

    probe, _, _ = prober(tracked)
    configs = [make_config(url=f"https://example.com/{index}") for index in range(12)]
    results = await probe.run_shard(configs, concurrency=4)
    assert peak == 4
    assert [result.final_url for result in results] == [f"https://example.com/{index}" for index in range(12)]
    assert all(result.outcome == "up" for result in results)


async def test_shard_applies_each_checks_timeout() -> None:
    """One slow check times out without holding up or failing the rest of the shard."""

    async def maybe_slow(request: httpx.Request) -> httpx.Response:
        """Hang on /slow, answer elsewhere.

        Args:
            request: The request.

        Returns:
            A 200 response.
        """
        if request.url.path == "/slow":
            await asyncio.sleep(5)
        return httpx.Response(200)

    probe, _, _ = prober(maybe_slow)
    configs = [make_config(url="https://example.com/slow", timeout_ms=50), make_config(), make_config()]
    results = await probe.run_shard(configs)
    assert [result.outcome for result in results] == ["down", "up", "up"]
    assert results[0].error_kind == "timeout"


async def slow_on_slow_paths(request: httpx.Request) -> httpx.Response:
    """Hang on paths starting /slow, answer 200 elsewhere.

    Args:
        request: The request.

    Returns:
        A 200 response.
    """
    if request.url.path.startswith("/slow"):
        await asyncio.sleep(5)
    return httpx.Response(200)


async def test_shard_budget_cancels_stragglers_and_keeps_finished_checks_in_order() -> None:
    """When the shard budget ends, running checks time out and finished ones keep their results, in input order."""
    probe, _, _ = prober(slow_on_slow_paths)
    paths = ["/fast-0", "/slow-1", "/fast-2", "/slow-3"]
    configs = [make_config(url=f"https://example.com{path}") for path in paths]
    started = time.perf_counter()
    results = await probe.run_shard(configs, budget_s=0.1)
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert elapsed_ms < 1000
    assert [result.final_url for result in results] == [f"https://example.com{path}" for path in paths]
    assert [result.outcome for result in results] == ["up", "down", "up", "down"]
    assert [result.error_kind for result in results] == [None, "timeout", None, "timeout"]
    assert [result.status_code for result in results] == [200, None, 200, None]
    assert all(result.region == REGION for result in results)
    assert results[1].error_detail == "cancelled when the shard's 0.1 s budget ran out"
    assert 0 < results[1].latency_ms <= elapsed_ms


async def test_shard_budget_times_out_checks_still_waiting_for_a_slot() -> None:
    """A check that never got a concurrency slot before the budget ended is reported as a timeout."""
    probe, factory, _ = prober(slow_on_slow_paths)
    configs = [make_config(url="https://example.com/slow"), make_config(url="https://example.com/fast")]
    results = await probe.run_shard(configs, concurrency=1, budget_s=0.05)
    assert [result.outcome for result in results] == ["down", "down"]
    assert [result.error_kind for result in results] == ["timeout", "timeout"]
    assert results[1].final_url == "https://example.com/fast"
    assert results[1].error_detail == "not started before the shard's 0.05 s budget ran out"
    assert [str(request.url) for request in factory.requests] == ["https://example.com/slow"]


async def test_shard_within_budget_returns_every_real_result() -> None:
    """A shard that finishes inside its budget returns every check's own result."""
    probe, _, _ = prober(ok)
    results = await probe.run_shard([make_config()] * 3, budget_s=5)
    assert [result.outcome for result in results] == ["up", "up", "up"]


def failing_beside_healthy(fail: Handler) -> Handler:
    """Build a handler that fails on /bad at once and answers 200 slowly elsewhere.

    Args:
        fail: Answers /bad.

    Returns:
        The handler.
    """

    async def handle(request: httpx.Request) -> httpx.Response:
        """Delegate /bad, and answer the rest after the failure has happened.

        Args:
            request: The request.

        Returns:
            The response.
        """
        if request.url.path == "/bad":
            result = fail(request)
            return result if isinstance(result, httpx.Response) else await result
        await asyncio.sleep(0.05)
        return httpx.Response(200)

    return handle


@pytest.mark.parametrize("follow_redirects", [True, False])
@pytest.mark.parametrize("location", ["/next", "https://www.example.com/"])
async def test_redirect_with_a_non_ascii_cookie_fails_only_its_own_check(
    location: str,
    follow_redirects: bool,  # noqa: FBT001
) -> None:
    """A redirect cookie httpx cannot encode is classified without its value, and the shard carries on."""
    cookie = "s=café-secret; Path=/; Domain=example.com".encode()

    def redirect(_request: httpx.Request) -> httpx.Response:
        """Redirect while setting the cookie.

        Args:
            _request: The request, unused.

        Returns:
            A 302 response.
        """
        return httpx.Response(302, headers=[(b"Location", location.encode()), (b"Set-Cookie", cookie)])

    probe, factory, _ = prober(failing_beside_healthy(redirect))
    bad = make_config(url="https://example.com/bad", follow_redirects=follow_redirects)
    results = await probe.run_shard([bad, make_config()])
    assert [result.outcome for result in results] == ["down", "up"]
    assert results[0].error_kind == "connect"
    assert results[0].error_detail == "the response redirects with a cookie that is not plain ASCII"
    assert results[1].status_code == 200
    assert len(factory.requests) == 2


def raise_unexpected(_request: httpx.Request) -> httpx.Response:
    """Raise an error the probe does not classify.

    Args:
        _request: The request, unused.

    Raises:
        RuntimeError: Always.
    """
    msg = "session=c-secret"
    raise RuntimeError(msg)


async def test_unexpected_error_in_one_check_leaves_the_rest_of_the_shard_alone(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unclassified error is one check's `down` result, logged by class; a healthy check keeps its own."""
    probe, _, _ = prober(failing_beside_healthy(raise_unexpected))
    results = await probe.run_shard([make_config(url="https://example.com/bad"), make_config()])
    assert [result.outcome for result in results] == ["down", "up"]
    assert results[0].error_kind == "connect"
    assert results[0].error_detail == "the check could not be completed because of an unexpected error"
    assert results[0].final_url == "https://example.com/bad"
    assert results[1].status_code == 200
    assert [record.getMessage() for record in caplog.records if record.name == "app.domains.checks.probe"] == [
        "a check failed with an unexpected RuntimeError"
    ]
    assert "c-secret" not in caplog.text


async def test_empty_shard_returns_no_results() -> None:
    """An empty shard returns an empty list."""
    probe, _, _ = prober(ok)
    assert await probe.run_shard([]) == []


async def test_shard_budget_must_be_positive() -> None:
    """A zero or negative budget is refused."""
    probe, _, _ = prober(ok)
    with pytest.raises(ValueError, match="budget_s"):
        await probe.run_shard([make_config()], budget_s=0)


async def test_shard_of_fifty_is_allowed_and_fifty_one_is_not() -> None:
    """A shard holds at most 50 checks, and the concurrency must be positive."""
    probe, _, _ = prober(ok)
    assert len(await probe.run_shard([make_config()] * 50)) == 50
    with pytest.raises(ValueError, match="at most 50"):
        await probe.run_shard([make_config()] * 51)
    with pytest.raises(ValueError, match="concurrency"):
        await probe.run_shard([make_config()], concurrency=0)
