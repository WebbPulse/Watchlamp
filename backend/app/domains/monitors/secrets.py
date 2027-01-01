"""Sealing monitor custom header values at rest, and opening them for the prober.

Header values often carry bearer tokens or API keys for a customer's endpoint, so each is
sealed under the `watchlamp-monitor-header` purpose and bound to the org, the monitor and
the header name. The context is always rebuilt from what the caller was asked about, never
read from the row, so a sealed value copied to another monitor or org cannot be opened.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from app.crypto import context, purpose_envelope
from app.domains.monitors.models import REDACTED

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import HttpUrl, SecretStr
    from webbpulse.identity.crypto import MasterKeySource, SealedSecret, SecretEnvelope

    from app.domains.checks.models import CheckConfig
    from app.domains.monitors.models import StoredMonitor
    from app.domains.monitors.repository import MonitorRepository

MONITOR_HEADER_PURPOSE: Final = "watchlamp-monitor-header"


class MissingHeaderValueError(ValueError):
    """A header has no stored value: it was echoed redacted, or never sealed."""


class MovedHeaderValueError(ValueError):
    """Stored header values were kept on a check whose URL moved to another origin."""


def monitor_header_envelope(master: SecretStr | MasterKeySource) -> SecretEnvelope:
    """Return the envelope for monitor header values.

    Args:
        master: The master key, or a source read on every seal and open.

    Returns:
        The envelope.
    """
    return purpose_envelope(master, MONITOR_HEADER_PURPOSE)


def header_context(org_id: str, monitor_id: str, header_name: str) -> str:
    """Return the context one header value is bound to.

    Args:
        org_id: The org that owns the monitor.
        monitor_id: The monitor.
        header_name: The header.

    Returns:
        `<org_id>#<monitor_id>#<header_name>`.
    """
    return context(org_id, monitor_id, header_name)


def _origin(url: HttpUrl) -> tuple[str, str | None, int | None]:
    """Return what decides who receives a request.

    Args:
        url: The parsed URL, its host already lowercased and its default port filled in.

    Returns:
        The scheme, host and port.
    """
    return url.scheme, url.host, url.port


def refuse_moved_values(headers: Mapping[str, str], *, current: HttpUrl, target: HttpUrl) -> None:
    """Refuse to carry stored header values over to another scheme, host or port.

    Values are write-only, so whoever can edit a monitor must not be able to have them sent
    to a host of their choosing. A new path or query on the same origin keeps them.

    Args:
        headers: The headers from the request, by name.
        current: The URL the stored values are sent to.
        target: The URL from the request.

    Raises:
        MovedHeaderValueError: When the origin changes and a header is still redacted. It
            names each one.
    """
    if _origin(current) == _origin(target):
        return
    kept = [name for name, value in headers.items() if value == REDACTED]
    if kept:
        names = ", ".join(repr(name) for name in kept)
        msg = (
            "the URL's scheme, host or port changed, so stored header values are not kept; "
            f"enter a new value for or remove: {names}"
        )
        raise MovedHeaderValueError(msg)


def seal_headers(
    envelope: SecretEnvelope,
    headers: Mapping[str, str],
    *,
    org_id: str,
    monitor_id: str,
    stored: Mapping[str, SealedSecret],
) -> dict[str, SealedSecret]:
    """Seal every header value a client sent, keeping stored ones it echoed back redacted.

    Args:
        envelope: The monitor header envelope.
        headers: The headers from the request, by name.
        org_id: The caller's org.
        monitor_id: The monitor the headers belong to.
        stored: The sealed values currently stored, by name.

    Returns:
        The sealed value of each header, by name. A stored header the request left out is
        dropped.

    Raises:
        MissingHeaderValueError: When a redacted value names a header with nothing stored.
    """
    sealed: dict[str, SealedSecret] = {}
    for name, value in headers.items():
        if value != REDACTED:
            sealed[name] = envelope.seal(value.encode(), context=header_context(org_id, monitor_id, name))
            continue
        kept = stored.get(name)
        if kept is None:
            msg = f"header {name!r} is redacted but has no stored value"
            raise MissingHeaderValueError(msg)
        sealed[name] = kept
    return sealed


def open_headers(
    envelope: SecretEnvelope,
    stored: StoredMonitor,
    *,
    org_id: str,
    monitor_id: str,
) -> CheckConfig:
    """Return a stored monitor's check with its header values opened, ready to probe.

    Args:
        envelope: The monitor header envelope.
        stored: The stored monitor.
        org_id: The org the caller is acting for.
        monitor_id: The monitor the caller is acting on.

    Returns:
        The check, carrying the plaintext header values.

    Raises:
        MissingHeaderValueError: When a header in the check has no sealed value.
    """
    headers: dict[str, str] = {}
    for name in stored.monitor.check.headers:
        sealed = stored.sealed_headers.get(name)
        if sealed is None:
            msg = f"header {name!r} has no sealed value"
            raise MissingHeaderValueError(msg)
        headers[name] = envelope.open(sealed, context=header_context(org_id, monitor_id, name)).decode()
    return stored.monitor.check.model_copy(update={"headers": headers})


class MonitorHeaderOpener:
    """What the prober uses to get a monitor's check with its header values in plaintext."""

    def __init__(self, repository: MonitorRepository, envelope: SecretEnvelope) -> None:
        """Bind the opener to the monitor storage and the header envelope.

        Args:
            repository: The monitor repository.
            envelope: The monitor header envelope.
        """
        self._repository = repository
        self._envelope = envelope

    def check_for(self, org_id: str, monitor_id: str) -> CheckConfig | None:
        """Read one monitor and open its header values.

        Args:
            org_id: The org the scheduled check belongs to.
            monitor_id: The monitor to probe.

        Returns:
            The check to run, or None when the org holds no monitor by that id.

        Raises:
            MissingHeaderValueError: When a header in the check has no sealed value.
        """
        stored = self._repository.find(org_id, monitor_id)
        if stored is None:
            return None
        return open_headers(self._envelope, stored, org_id=org_id, monitor_id=monitor_id)
