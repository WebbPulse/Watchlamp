"""The probe: run one SSRF-guarded HTTP check, or a shard of them concurrently."""

from __future__ import annotations

import asyncio
import ssl
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx

from app.domains.checks.assertions import evaluate_assertion
from app.domains.checks.models import MAX_BODY_BYTES, MAX_REDIRECTS, MAX_SHARD_SIZE, CheckResult, Timings
from app.domains.checks.ssrf import DnsResolutionError, SsrfBlockedError, system_resolver, vet_url
from app.domains.checks.transport import pinned_transport

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.domains.checks.models import CheckConfig, ErrorKind
    from app.domains.checks.ssrf import Resolver
    from app.domains.checks.transport import TransportFactory


class _ProbeError(Exception):
    """A check failed in a way that maps to one error kind."""

    def __init__(self, *, kind: ErrorKind, detail: str) -> None:
        """Record the error kind and a human-readable detail.

        Args:
            kind: The classified error.
            detail: What went wrong.
        """
        super().__init__(detail)
        self.kind: ErrorKind = kind
        self.detail = detail


class _HopTimer:
    """Collects httpcore trace events for one request hop."""

    def __init__(self) -> None:
        """Start with no marks and no DNS time."""
        self.marks: dict[str, float] = {}
        self.dns_ms: float | None = None

    async def trace(self, event_name: str, _info: Mapping[str, object]) -> None:
        """Record when an httpcore trace event fired.

        Args:
            event_name: The trace event, such as `connection.connect_tcp.started`.
            _info: The event's details, unused.
        """
        self.marks[event_name] = time.perf_counter()

    def _span(self, start: str, end: str) -> float | None:
        """Measure milliseconds between two recorded events.

        Args:
            start: The starting event name.
            end: The ending event name.

        Returns:
            The span, or `None` if either event was not seen.
        """
        if start in self.marks and end in self.marks:
            return (self.marks[end] - self.marks[start]) * 1000
        return None

    def timings(self) -> Timings:
        """Summarise the hop's phases.

        Returns:
            DNS, connect, TLS and time-to-first-byte where observed.
        """
        return Timings(
            dns_ms=self.dns_ms,
            connect_ms=self._span("connection.connect_tcp.started", "connection.connect_tcp.complete"),
            tls_ms=self._span("connection.start_tls.started", "connection.start_tls.complete"),
            ttfb_ms=self._span("http11.send_request_headers.started", "http11.receive_response_headers.complete"),
        )


@dataclass(frozen=True, slots=True)
class _Fetched:
    """The final response of a check, after redirects."""

    status_code: int
    body: bytes
    url: str
    timings: Timings


@dataclass(frozen=True, slots=True)
class _Hop:
    """One request hop: its client, streaming response and timer."""

    client: httpx.AsyncClient
    response: httpx.Response
    timer: _HopTimer

    async def aclose(self) -> None:
        """Close the response and the client's pinned transport."""
        await self.response.aclose()
        await self.client.aclose()


def _is_tls_error(exc: BaseException) -> bool:
    """Report whether an error was caused by a TLS failure anywhere in its chain.

    Args:
        exc: The error raised by the transport.

    Returns:
        True when an `ssl.SSLError` is in the cause or context chain.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, ssl.SSLError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _classify_http_error(exc: httpx.HTTPError) -> _ProbeError:
    """Map an httpx error to a probe error kind.

    Args:
        exc: The error from httpx.

    Returns:
        The classified probe error.
    """
    if isinstance(exc, httpx.TimeoutException):
        return _ProbeError(kind="timeout", detail=str(exc) or "request timed out")
    if _is_tls_error(exc):
        return _ProbeError(kind="tls", detail=str(exc) or "TLS handshake failed")
    return _ProbeError(kind="connect", detail=str(exc) or type(exc).__name__)


async def _read_capped(response: httpx.Response) -> bytes:
    """Read a response body, refusing more than the cap.

    Args:
        response: A streaming response.

    Returns:
        The decoded body.

    Raises:
        _ProbeError: With kind `too_large` once the body exceeds the cap.
    """
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            msg = f"body exceeds {MAX_BODY_BYTES} bytes"
            raise _ProbeError(kind="too_large", detail=msg)
        chunks.append(chunk)
    return b"".join(chunks)


@dataclass(frozen=True, slots=True)
class Prober:
    """Runs HTTP checks from one region.

    The same code serves the primary run and the second-region confirmer;
    only `region` differs.

    Attributes:
        region: The AWS region the checks run from, recorded on each result.
        resolver: Resolves hostnames; injectable so tests never touch DNS.
        transport_factory: Builds the transport for a vetted target; the
            default connects only to the target's pinned address.
    """

    region: str
    resolver: Resolver = field(default=system_resolver)
    transport_factory: TransportFactory = field(default=pinned_transport)

    async def _open_hop(self, request: httpx.Request, timeout_s: float) -> _Hop:
        """Vet a request's URL, then send it over a transport pinned to the vetted address.

        Args:
            request: The request for this hop.
            timeout_s: The httpx timeout in seconds.

        Returns:
            The open hop; the caller closes it.

        Raises:
            _ProbeError: When the target is blocked or does not resolve.
        """
        timer = _HopTimer()
        started = time.perf_counter()
        try:
            target = await vet_url(request.url, self.resolver)
        except SsrfBlockedError as exc:
            raise _ProbeError(kind="ssrf_blocked", detail=str(exc)) from exc
        except DnsResolutionError as exc:
            raise _ProbeError(kind="dns", detail=str(exc)) from exc
        timer.dns_ms = (time.perf_counter() - started) * 1000
        request.extensions["trace"] = timer.trace
        client = httpx.AsyncClient(
            transport=self.transport_factory(target),
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(timeout_s),
        )
        try:
            response = await client.send(request, stream=True)
        except BaseException:
            await client.aclose()
            raise
        return _Hop(client=client, response=response, timer=timer)

    async def _fetch(self, config: CheckConfig) -> _Fetched:
        """Send the check's request, following and re-vetting redirects if enabled.

        Args:
            config: The check to run.

        Returns:
            The final response's status, capped body, URL and timings.

        Raises:
            _ProbeError: For blocked targets, DNS failures, transport errors and oversized bodies.
        """
        timeout_s = config.timeout_ms / 1000
        try:
            request = httpx.Request(
                config.method,
                str(config.url),
                headers=config.headers,
                content=config.body.encode() if config.body is not None else None,
            )
        except httpx.InvalidURL as exc:
            raise _ProbeError(kind="ssrf_blocked", detail=str(exc)) from exc
        hops = 0
        while True:
            try:
                hop = await self._open_hop(request, timeout_s)
            except httpx.HTTPError as exc:
                raise _classify_http_error(exc) from exc
            try:
                next_request = hop.response.next_request
                if config.follow_redirects and next_request is not None and hops < MAX_REDIRECTS:
                    hops += 1
                    request = next_request
                    continue
                body = b"" if request.method == "HEAD" else await _read_capped(hop.response)
                return _Fetched(
                    status_code=hop.response.status_code,
                    body=body,
                    url=str(request.url),
                    timings=hop.timer.timings(),
                )
            except httpx.HTTPError as exc:
                raise _classify_http_error(exc) from exc
            finally:
                await hop.aclose()

    async def check(self, config: CheckConfig) -> CheckResult:
        """Run one check under its timeout and classify the result.

        Args:
            config: The check to run.

        Returns:
            The result: `down` with an error kind on any failure, `degraded`
            when healthy but slower than `max_latency_ms`, otherwise `up`.
        """
        checked_at = datetime.now(UTC)
        started = time.perf_counter()
        fetched: _Fetched | None = None
        error: _ProbeError | None = None
        try:
            async with asyncio.timeout(config.timeout_ms / 1000):
                fetched = await self._fetch(config)
        except TimeoutError:
            error = _ProbeError(kind="timeout", detail=f"no complete response within {config.timeout_ms} ms")
        except _ProbeError as exc:
            error = exc
        latency_ms = (time.perf_counter() - started) * 1000
        if fetched is not None and error is None:
            if not config.accepts_status(fetched.status_code):
                error = _ProbeError(kind="status_mismatch", detail=f"status {fetched.status_code} is not expected")
            elif config.assertion is not None:
                failure = evaluate_assertion(config.assertion, fetched.body)
                if failure is not None:
                    error = _ProbeError(kind="assertion_failed", detail=failure)
        if error is not None:
            outcome = "down"
        elif config.max_latency_ms is not None and latency_ms > config.max_latency_ms:
            outcome = "degraded"
        else:
            outcome = "up"
        return CheckResult(
            outcome=outcome,
            status_code=fetched.status_code if fetched is not None else None,
            latency_ms=latency_ms,
            timings=fetched.timings if fetched is not None else Timings(),
            error_kind=error.kind if error is not None else None,
            error_detail=error.detail if error is not None else None,
            final_url=fetched.url if fetched is not None else str(config.url),
            region=self.region,
            checked_at=checked_at,
        )

    async def run_shard(
        self, configs: Sequence[CheckConfig], *, concurrency: int = MAX_SHARD_SIZE
    ) -> list[CheckResult]:
        """Run one shard of checks concurrently, each under its own timeout.

        Args:
            configs: Up to `MAX_SHARD_SIZE` checks.
            concurrency: The most checks in flight at once.

        Returns:
            One result per check, in the order given.

        Raises:
            ValueError: When the shard is too large or the concurrency is not positive.
        """
        if len(configs) > MAX_SHARD_SIZE:
            msg = f"a shard holds at most {MAX_SHARD_SIZE} checks, got {len(configs)}"
            raise ValueError(msg)
        if concurrency < 1:
            msg = "concurrency must be at least 1"
            raise ValueError(msg)
        limit = asyncio.Semaphore(concurrency)

        async def limited(config: CheckConfig) -> CheckResult:
            """Run one check once a concurrency slot is free.

            Args:
                config: The check to run.

            Returns:
                The check's result.
            """
            async with limit:
                return await self.check(config)

        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(limited(config)) for config in configs]
        return [task.result() for task in tasks]
