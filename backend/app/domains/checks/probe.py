"""The probe: run one SSRF-guarded HTTP check, or a shard of them concurrently."""

from __future__ import annotations

import asyncio
import logging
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

logger = logging.getLogger(__name__)

SHARD_BUDGET_S = 45.0


@dataclass(frozen=True, slots=True)
class _Started:
    """When a check in a shard got its concurrency slot and began."""

    checked_at: datetime
    perf: float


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
        The classified probe error. A request that breaks HTTP's own rules is described
        without the library's message, which quotes the offending header value.
    """
    if isinstance(exc, httpx.TimeoutException):
        return _ProbeError(kind="timeout", detail=str(exc) or "request timed out")
    if isinstance(exc, httpx.LocalProtocolError):
        return _ProbeError(kind="connect", detail="the request could not be sent; check its headers")
    if _is_tls_error(exc):
        return _ProbeError(kind="tls", detail=str(exc) or "TLS handshake failed")
    return _ProbeError(kind="connect", detail=str(exc) or type(exc).__name__)


def _refuse_unencodable_headers(headers: Mapping[str, str]) -> None:
    """Refuse headers outside ASCII, which httpx raises on instead of sending.

    Args:
        headers: The check's headers, by name.

    Raises:
        _ProbeError: When a header is not ASCII. It names the header, never its value.
    """
    for name, value in headers.items():
        if not (name.isascii() and value.isascii()):
            msg = f"header {name!r} cannot be sent because it is not plain ASCII"
            raise _ProbeError(kind="connect", detail=msg)


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    """Name the origin a URL belongs to.

    Args:
        url: The URL.

    Returns:
        Its scheme, host and port, the port `None` when it is the scheme's default.
    """
    return url.scheme, url.host, url.port


async def _redirected(request: httpx.Request, next_request: httpx.Request) -> httpx.Request:
    """Prepare a redirect's request, leaving the monitor's headers behind on a new origin.

    A change of scheme, host or port is a new origin, http to https included. The request is
    then rebuilt with only its method, URL, body and any cookie the redirect response itself
    set, so no header of the previous hop can reach the new origin. Later hops build on the
    rebuilt request, so a redirect back to the first origin does not restore them.

    Args:
        request: The request that was redirected.
        next_request: The request httpx built to follow the redirect.

    Returns:
        The request to send next.
    """
    if _origin(next_request.url) == _origin(request.url):
        return next_request
    cookie = next_request.headers.get("Cookie")
    return httpx.Request(
        next_request.method,
        next_request.url,
        headers={"Cookie": cookie} if cookie is not None else None,
        content=await next_request.aread(),
    )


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
            _ProbeError: When the target is blocked or does not resolve, or its redirect sets
                a cookie httpx cannot encode. httpx prepares the next request even when
                redirects are not followed.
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
        except UnicodeEncodeError as exc:
            await client.aclose()
            msg = "the response redirects with a cookie that is not plain ASCII"
            raise _ProbeError(kind="connect", detail=msg) from exc
        except BaseException:
            await client.aclose()
            raise
        return _Hop(client=client, response=response, timer=timer)

    async def _fetch(self, config: CheckConfig) -> _Fetched:
        """Send the check's request, following and re-vetting redirects if enabled.

        The check's headers are sent only to its own origin; see `_redirected`.

        Args:
            config: The check to run.

        Returns:
            The final response's status, capped body, URL and timings.

        Raises:
            _ProbeError: For blocked targets, DNS failures, unsendable headers, transport
                errors and oversized bodies.
        """
        _refuse_unencodable_headers(config.headers)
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
                    request = await _redirected(request, next_request)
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
        """Run one check, reporting any error it did not expect as that check's own failure.

        Args:
            config: The check to run.

        Returns:
            The result: `down` with an error kind on any failure, `degraded`
            when healthy but slower than `max_latency_ms`, otherwise `up`.
        """
        started = _Started(checked_at=datetime.now(UTC), perf=time.perf_counter())
        try:
            return await self._run(config)
        except Exception as exc:  # noqa: BLE001
            return self._unexpected(config, started, exc)

    async def _run(self, config: CheckConfig) -> CheckResult:
        """Run one check under its timeout and classify the failures a check can expect.

        Args:
            config: The check to run.

        Returns:
            The check's result.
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
        self,
        configs: Sequence[CheckConfig],
        *,
        concurrency: int = MAX_SHARD_SIZE,
        budget_s: float = SHARD_BUDGET_S,
    ) -> list[CheckResult]:
        """Run one shard of checks concurrently, each under its own timeout, within a wall-clock budget.

        Checks still running or still waiting for a slot when the budget ends
        are cancelled and reported `down` with the `timeout` error kind;
        checks that finished keep their real results. `check` turns any error into
        that check's own result, so one check never ends the others early.

        Args:
            configs: Up to `MAX_SHARD_SIZE` checks.
            concurrency: The most checks in flight at once.
            budget_s: The most seconds the whole shard may take.

        Returns:
            One result per check, in the order given.

        Raises:
            ValueError: When the shard is too large, the concurrency is not
                positive or the budget is not positive.
        """
        if len(configs) > MAX_SHARD_SIZE:
            msg = f"a shard holds at most {MAX_SHARD_SIZE} checks, got {len(configs)}"
            raise ValueError(msg)
        if concurrency < 1:
            msg = "concurrency must be at least 1"
            raise ValueError(msg)
        if budget_s <= 0:
            msg = "budget_s must be positive"
            raise ValueError(msg)
        if not configs:
            return []
        limit = asyncio.Semaphore(concurrency)
        started: dict[int, _Started] = {}

        async def limited(index: int, config: CheckConfig) -> CheckResult:
            """Run one check once a concurrency slot is free, recording when it started.

            Args:
                index: The check's position in the shard.
                config: The check to run.

            Returns:
                The check's result.
            """
            async with limit:
                started[index] = _Started(checked_at=datetime.now(UTC), perf=time.perf_counter())
                return await self.check(config)

        tasks = [asyncio.create_task(limited(index, config)) for index, config in enumerate(configs)]
        try:
            done, _ = await asyncio.wait(tasks, timeout=budget_s)
        finally:
            unfinished = [task for task in tasks if not task.done()]
            for task in unfinished:
                task.cancel()
            await asyncio.gather(*unfinished, return_exceptions=True)
        return [
            task.result()
            if task in done or (not task.cancelled() and task.exception() is None)
            else self._over_budget(config, started.get(index), budget_s)
            for index, (task, config) in enumerate(zip(tasks, configs, strict=True))
        ]

    def _unexpected(self, config: CheckConfig, started: _Started, exc: Exception) -> CheckResult:
        """Report a check that raised an error the probe does not classify.

        The error's message can quote what the monitored site sent, so only its class is
        logged and neither reaches the result.

        Args:
            config: The check that failed.
            started: When the check started.
            exc: The error it raised.

        Returns:
            A `down` result with the `connect` error kind.
        """
        logger.error("a check failed with an unexpected %s", type(exc).__name__)
        return CheckResult(
            outcome="down",
            status_code=None,
            latency_ms=(time.perf_counter() - started.perf) * 1000,
            timings=Timings(),
            error_kind="connect",
            error_detail="the check could not be completed because of an unexpected error",
            final_url=str(config.url),
            region=self.region,
            checked_at=started.checked_at,
        )

    def _over_budget(self, config: CheckConfig, started: _Started | None, budget_s: float) -> CheckResult:
        """Report a check cancelled because its shard ran out of budget.

        Args:
            config: The cancelled check.
            started: When the check started, or `None` if it never got a slot.
            budget_s: The shard's budget in seconds.

        Returns:
            A `down` result with the `timeout` error kind.
        """
        if started is None:
            return CheckResult(
                outcome="down",
                status_code=None,
                latency_ms=0.0,
                timings=Timings(),
                error_kind="timeout",
                error_detail=f"not started before the shard's {budget_s:g} s budget ran out",
                final_url=str(config.url),
                region=self.region,
                checked_at=datetime.now(UTC),
            )
        return CheckResult(
            outcome="down",
            status_code=None,
            latency_ms=(time.perf_counter() - started.perf) * 1000,
            timings=Timings(),
            error_kind="timeout",
            error_detail=f"cancelled when the shard's {budget_s:g} s budget ran out",
            final_url=str(config.url),
            region=self.region,
            checked_at=started.checked_at,
        )
