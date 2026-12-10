"""An httpx transport pinned to a vetted address, so DNS cannot be rebound mid-check."""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import httpcore
import httpx

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from app.domains.checks.ssrf import IPAddress, VettedTarget

type SocketOption = tuple[int, int, int] | tuple[int, int, bytes | bytearray] | tuple[int, int, None, int]
type TransportFactory = Callable[[VettedTarget], httpx.AsyncBaseTransport]

EXCEPTION_MAP: tuple[tuple[type[Exception], type[httpx.TransportError]], ...] = (
    (httpcore.ConnectTimeout, httpx.ConnectTimeout),
    (httpcore.ReadTimeout, httpx.ReadTimeout),
    (httpcore.WriteTimeout, httpx.WriteTimeout),
    (httpcore.PoolTimeout, httpx.PoolTimeout),
    (httpcore.TimeoutException, httpx.TimeoutException),
    (httpcore.ConnectError, httpx.ConnectError),
    (httpcore.ReadError, httpx.ReadError),
    (httpcore.WriteError, httpx.WriteError),
    (httpcore.NetworkError, httpx.NetworkError),
    (httpcore.RemoteProtocolError, httpx.RemoteProtocolError),
    (httpcore.LocalProtocolError, httpx.LocalProtocolError),
    (httpcore.ProtocolError, httpx.ProtocolError),
    (httpcore.UnsupportedProtocol, httpx.UnsupportedProtocol),
)


@contextmanager
def _httpx_errors() -> Iterator[None]:
    """Re-raise httpcore errors as their httpx equivalents, chained to the original.

    Yields:
        Nothing; errors raised inside the block are translated.

    Raises:
        httpx.TransportError: In place of the matching httpcore error.
    """
    try:
        yield
    except Exception as exc:
        for core_error, httpx_error in EXCEPTION_MAP:
            if isinstance(exc, core_error):
                raise httpx_error(str(exc)) from exc
        raise


def _default_backend() -> httpcore.AsyncNetworkBackend:
    """Build the AnyIO network backend that opens real sockets.

    Returns:
        The AnyIO backend.

    Raises:
        TypeError: When httpcore was installed without AnyIO support.
    """
    backend = httpcore.AnyIOBackend()
    if not isinstance(backend, httpcore.AsyncNetworkBackend):
        msg = "httpcore has no AnyIO backend"
        raise TypeError(msg)
    return backend


@runtime_checkable
class _ClosableStream(Protocol):
    """An async byte stream that must be closed to release its connection."""

    def __aiter__(self) -> AsyncIterator[bytes]:
        """Iterate over the body's chunks."""
        ...

    async def aclose(self) -> None:
        """Release the underlying connection."""
        ...


class _ResponseStream(httpx.AsyncByteStream):
    """An httpcore response body exposed to httpx with translated errors."""

    def __init__(self, stream: AsyncIterable[bytes]) -> None:
        """Wrap an httpcore response stream.

        Args:
            stream: The httpcore response body.
        """
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield body chunks, translating httpcore errors.

        Yields:
            Each chunk of the body.
        """
        with _httpx_errors():
            async for chunk in self._stream:
                yield chunk

    async def aclose(self) -> None:
        """Close the httpcore stream and release its connection."""
        if isinstance(self._stream, _ClosableStream):
            await self._stream.aclose()


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """A network backend that only ever connects to one vetted address.

    httpcore still sees the original hostname, so TLS SNI and certificate
    checks use it; only the TCP connection is redirected to the pinned address.
    """

    def __init__(self, target: VettedTarget, inner: httpcore.AsyncNetworkBackend | None = None) -> None:
        """Pin connections for one target.

        Args:
            target: The vetted target whose address every connection goes to.
            inner: The backend that opens real sockets; AnyIO by default.
        """
        self._target = target
        self._inner = inner if inner is not None else _default_backend()

    @property
    def address(self) -> IPAddress:
        """The address every connection is made to."""
        return self._target.address

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: Iterable[SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        """Connect to the pinned address in place of the requested host.

        Args:
            host: The hostname httpcore asked for; must be the vetted hostname.
            port: The port httpcore asked for; must be the vetted port.
            timeout: The connect timeout in seconds.
            local_address: The local address to bind, if any.
            socket_options: Socket options to apply.

        Returns:
            The connected stream.

        Raises:
            httpcore.ConnectError: When asked for a host or port other than the vetted one.
        """
        if host.lower() != self._target.hostname or port != self._target.port:
            msg = f"refusing to connect to {host}:{port}; pinned to {self._target.hostname}:{self._target.port}"
            raise httpcore.ConnectError(msg)
        return await self._inner.connect_tcp(
            str(self._target.address),
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def sleep(self, seconds: float) -> None:
        """Sleep through the inner backend.

        Args:
            seconds: How long to sleep.
        """
        await self._inner.sleep(seconds)


class PinnedTransport(httpx.AsyncBaseTransport):
    """An HTTP/1.1 transport whose connections go only to a vetted address."""

    def __init__(self, target: VettedTarget, network_backend: httpcore.AsyncNetworkBackend | None = None) -> None:
        """Build a single-target connection pool.

        Args:
            target: The vetted target.
            network_backend: The backend that opens real sockets; AnyIO by default.
        """
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=PinnedNetworkBackend(target, network_backend),
            http1=True,
            http2=False,
            retries=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Send a request over the pinned pool.

        Args:
            request: The httpx request.

        Returns:
            The response, with its body still streaming.

        Raises:
            TypeError: When the request body is not an async stream.
        """
        if not isinstance(request.stream, httpx.AsyncByteStream):
            msg = "PinnedTransport needs an async request body"
            raise TypeError(msg)
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        with _httpx_errors():
            core_response = await self._pool.handle_async_request(core_request)
        if not isinstance(core_response.stream, AsyncIterable):
            msg = "httpcore returned a synchronous body"
            raise TypeError(msg)
        return httpx.Response(
            status_code=core_response.status,
            headers=core_response.headers,
            stream=_ResponseStream(core_response.stream),
            extensions=core_response.extensions,
        )

    async def aclose(self) -> None:
        """Close the pool and its connections."""
        await self._pool.aclose()


def pinned_transport(target: VettedTarget) -> httpx.AsyncBaseTransport:
    """Build the production transport for a vetted target.

    Args:
        target: The vetted target.

    Returns:
        A transport that connects only to the target's pinned address.
    """
    return PinnedTransport(target)
