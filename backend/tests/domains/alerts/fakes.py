"""Fakes for the alert sink tests: email, queues, visibility, sinks, windows and HTTP."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

import httpx

from app.domains.alerts.email import EmailFooter
from app.domains.alerts.records import AlertSink, StoredSink
from app.domains.alerts.unsubscribe_links import UnsubscribeLinks

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterable

    from app.domains.alerts.records import SinkConfigBody, SinkType
    from app.domains.alerts.ses import EmailMessage
    from app.domains.checks.ssrf import VettedTarget
    from app.domains.maintenance.models import MaintenanceWindow

ORG: Final = "org-a"
NOW_ISO: Final = "2026-12-09T12:00:00Z"
PUBLIC_IP: Final = "93.184.216.34"
PRIVATE_IP: Final = "10.0.0.7"
WEBHOOK_HOST: Final = "hooks.example.com"
WEBHOOK_URL: Final = f"https://{WEBHOOK_HOST}/watchlamp?token=t0ps3cret"
UNSUBSCRIBE_KEY: Final = b"unsubscribe-test-key"
LINKS: Final = UnsubscribeLinks(
    api_url="https://api.watchlamp.dev", site_url="https://watchlamp.dev", key=lambda: UNSUBSCRIBE_KEY
)
FOOTER: Final = EmailFooter(
    unsubscribe_url="https://api.watchlamp.dev/v1/email-unsubscribes#tok",
    privacy_url="https://watchlamp.dev/privacy",
    terms_url="https://watchlamp.dev/terms",
)
WEBHOOK_SECRET: Final = "whsec-0123456789abcdef"  # noqa: S105


def make_sink(
    sink_type: SinkType = "email",
    *,
    sink_id: str = "sink-1",
    enabled: bool = True,
    config: SinkConfigBody | None = None,
) -> StoredSink:
    """Build a stored sink with no sealed secrets.

    Args:
        sink_type: The sink type.
        sink_id: The sink id.
        enabled: Whether it is enabled.
        config: Its public configuration.

    Returns:
        The stored sink.
    """
    sink = AlertSink(
        sink_id=sink_id,
        org_id=ORG,
        name=f"{sink_type} sink",
        type=sink_type,
        enabled=enabled,
        config=config if config is not None else {},
        secrets_set=(),
        version=1,
        created_at=NOW_ISO,
        updated_at=NOW_ISO,
    )
    return StoredSink(sink=sink)


@dataclass
class FakeEmailSender:
    """Records every email and answers with a fixed id, or raises a scripted error.

    Attributes:
        sent: The messages sent, in order.
        error: Raised on send instead of sending, when set.
    """

    sent: list[EmailMessage] = field(default_factory=list)
    error: Exception | None = None

    def send(self, message: EmailMessage) -> str:
        """Record the message.

        Args:
            message: The message.

        Returns:
            A message id.

        Raises:
            Exception: The scripted error, when set.
        """
        if self.error is not None:
            raise self.error
        self.sent.append(message)
        return f"ses-{len(self.sent)}"


@dataclass
class RecordingQueue:
    """Records every message sent, failing for the queues named in `failing`.

    Attributes:
        sent: Each queue URL and body, in order.
        failing: Queue URLs whose sends raise.
    """

    sent: list[tuple[str, str]] = field(default_factory=list)
    failing: set[str] = field(default_factory=set)

    def send(self, queue_url: str, body: str) -> None:
        """Record the message.

        Args:
            queue_url: The queue.
            body: The message body.

        Raises:
            ConnectionError: For a queue in `failing`.
        """
        if queue_url in self.failing:
            msg = "queue unreachable"
            raise ConnectionError(msg)
        self.sent.append((queue_url, body))


@dataclass
class RecordingVisibility:
    """Records every visibility change.

    Attributes:
        changes: Each queue URL, receipt handle and timeout, in order.
    """

    changes: list[tuple[str, str, int]] = field(default_factory=list)

    def change(self, queue_url: str, receipt_handle: str, seconds: int) -> None:
        """Record the change.

        Args:
            queue_url: The queue.
            receipt_handle: The receipt.
            seconds: The new timeout.
        """
        self.changes.append((queue_url, receipt_handle, seconds))


@dataclass
class StaticSinks:
    """Answers every org with the same sinks, filtering out disabled ones.

    Attributes:
        sinks: The sinks.
    """

    sinks: list[StoredSink]

    def enabled_for(self, org_id: str) -> list[StoredSink]:
        """Return the enabled sinks.

        Args:
            org_id: The org, unused.

        Returns:
            The enabled sinks.
        """
        del org_id
        return [stored for stored in self.sinks if stored.sink.enabled]


@dataclass
class StaticWindows:
    """Answers every org with the same maintenance windows.

    Attributes:
        windows: The windows.
    """

    windows: list[MaintenanceWindow] = field(default_factory=list)

    def all_for(self, org_id: str) -> list[MaintenanceWindow]:
        """Return the windows.

        Args:
            org_id: The org, unused.

        Returns:
            The windows.
        """
        del org_id
        return list(self.windows)


class _UnreadBody(httpx.AsyncByteStream):
    """A response body not yet read, as a real transport hands it over."""

    def __init__(self, body: bytes) -> None:
        """Keep the body.

        Args:
            body: The bytes to stream.
        """
        self._body = body

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Stream the body in one chunk.

        Yields:
            The body.
        """
        yield self._body


class MockFactory:
    """A transport factory answering every hop from one handler, recording each vetted target."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        """Keep the handler.

        Args:
            handler: Answers each request.
        """
        self._handler = handler
        self.targets: list[VettedTarget] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, target: VettedTarget) -> httpx.AsyncBaseTransport:
        """Build a transport for one vetted hop.

        Args:
            target: The vetted target.

        Returns:
            A mock transport over the handler.
        """
        self.targets.append(target)

        def handle(request: httpx.Request) -> httpx.Response:
            """Record and answer one request.

            Args:
                request: The request.

            Returns:
                The handler's response, its body left unread as a real transport leaves it.
            """
            request.read()
            self.requests.append(request)
            response = self._handler(request)
            if not response.is_stream_consumed:
                return response
            return httpx.Response(response.status_code, headers=response.headers, stream=_UnreadBody(response.content))

        return httpx.MockTransport(handle)


@dataclass
class FakeConfirmedRecipients:
    """Answers that a fixed set of addresses confirmed, in any org.

    Attributes:
        addresses: The confirmed addresses.
    """

    addresses: frozenset[str] = frozenset()

    def confirmed(self, org_id: str, addresses: Iterable[str]) -> frozenset[str]:
        """Pick the confirmed addresses.

        Args:
            org_id: The org, ignored.
            addresses: The candidates.

        Returns:
            Those in the fixed set.
        """
        del org_id
        return frozenset(address for address in addresses if address in self.addresses)


@dataclass
class FakeSendCap:
    """A daily allowance held in memory, recording each take.

    Attributes:
        remaining: Recipients left today.
        taken: Each org and count taken, in order.
    """

    remaining: int = 1000
    taken: list[tuple[str, int]] = field(default_factory=list)

    def take(self, org_id: str, count: int) -> bool:
        """Take `count` from the allowance, all or nothing.

        Args:
            org_id: The org.
            count: How many recipients.

        Returns:
            True when the allowance covered them.
        """
        if count > self.remaining:
            return False
        self.remaining -= count
        self.taken.append((org_id, count))
        return True


@dataclass
class FakeLedger:
    """An in-memory record of who unsubscribed and who each change reached.

    Attributes:
        left: The addresses that unsubscribed.
        mailed: The addresses reached, by change.
        error: Raised when a recipient is recorded, when set.
    """

    left: frozenset[str] = frozenset()
    mailed: dict[str, set[str]] = field(default_factory=dict)
    error: Exception | None = None

    def unsubscribed(self, org_id: str, sink_id: str) -> frozenset[str]:
        """Answer with the configured addresses.

        Args:
            org_id: The org.
            sink_id: The sink.

        Returns:
            The addresses.
        """
        _ = (org_id, sink_id)
        return self.left

    def reached(self, org_id: str, sink_id: str, change: str) -> frozenset[str]:
        """Answer with the recipients recorded for a change.

        Args:
            org_id: The org.
            sink_id: The sink.
            change: The change.

        Returns:
            The addresses.
        """
        _ = (org_id, sink_id)
        return frozenset(self.mailed.get(change, set()))

    def mark_reached(self, org_id: str, sink_id: str, change: str, address: str) -> None:
        """Record a recipient.

        Args:
            org_id: The org.
            sink_id: The sink.
            change: The change.
            address: The recipient.

        Raises:
            Exception: The configured error.
        """
        _ = (org_id, sink_id)
        if self.error is not None:
            raise self.error
        self.mailed.setdefault(change, set()).add(address)
