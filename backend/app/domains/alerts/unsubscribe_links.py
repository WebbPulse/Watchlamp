"""The unsubscribe links every alert email carries, the resubscribe links that undo them, and their tokens.

A token names an org and one of its sinks, followed by an HMAC over the org, the sink and
the recipient's address. The address itself is never in the token: the reader of a token
recomputes the HMAC for each of the sink's recipients and compares in constant time, so a
link is good for one recipient of one sink and reveals no address. Nothing is stored for a
token, and its key is derived from the envelope master key for this purpose alone.

The link in the email's footer carries the token in its fragment, which browsers never
send. The RFC 8058 header link must carry it in the query string, because mail clients post
to that URL as given; `UnsubscribeQueryRedaction` keeps it out of logs and spans.

A resubscribe token is signed under a key of its own and marked with a prefix, so neither kind
passes for the other. It also names when the address first unsubscribed and when the token was
issued: it expires `RESUBSCRIBE_TTL` after that, and an unsubscribe made later outlives it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final, Protocol

from webbpulse.email_unsubscribe import list_unsubscribe_headers
from webbpulse.identity.crypto import MasterKeyUnavailable
from webbpulse.security import derive_key

from app.crypto import master_key_source
from app.domains.alerts.email import EmailFooter
from app.unsubscribe_redaction import ONE_CLICK_PATH, TOKEN_PARAMETER, UNSUBSCRIBE_PATH

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from app.settings import Settings

KEY_CONTEXT: Final = "watchlamp.email-unsubscribe.v1"
RESUBSCRIBE_KEY_CONTEXT: Final = "watchlamp.email-resubscribe.v1"
RESUBSCRIBE_PREFIX: Final = "r."
RESUBSCRIBE_TTL: Final = timedelta(hours=1)
MAX_TOKEN_LENGTH: Final = 512


@dataclass(frozen=True, slots=True)
class UnsubscribeClaim:
    """What an unsubscribe token names, before its signature is checked.

    Attributes:
        org_id: The org that owns the sink.
        sink_id: The sink.
        signature: The HMAC binding both to one address.
    """

    org_id: str
    sink_id: str
    signature: bytes


@dataclass(frozen=True, slots=True)
class RecipientLinks:
    """What one recipient's copy of an alert email carries to unsubscribe with.

    Attributes:
        headers: The RFC 8058 one-click headers.
        footer: The links the body ends with.
    """

    headers: dict[str, str]
    footer: EmailFooter


class RecipientLinker(Protocol):
    """Builds one recipient's unsubscribe headers and footer links."""

    def links(self, org_id: str, sink_id: str, address: str) -> RecipientLinks:
        """Build the links for one recipient of one sink.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            address: The recipient.

        Returns:
            The headers and footer links.

        Raises:
            MasterKeyUnavailable: When the signing key cannot be read.
            ValueError: When no public HTTPS origin is configured.
        """
        ...


def _encode(raw: bytes) -> str:
    """Encode bytes as unpadded base64url.

    Args:
        raw: The bytes.

    Returns:
        The text.
    """
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    """Decode unpadded base64url, refusing any character outside its alphabet.

    Args:
        text: The text.

    Returns:
        The bytes.

    Raises:
        ValueError: When the text is not base64url.
    """
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def _signature(key: bytes, org_id: str, sink_id: str, address: str) -> bytes:
    """Sign one recipient of one sink.

    Args:
        key: The signing key.
        org_id: The org that owns the sink.
        sink_id: The sink.
        address: The recipient.

    Returns:
        The HMAC-SHA256.
    """
    return hmac.new(key, f"{org_id}\n{sink_id}\n{address}".encode(), hashlib.sha256).digest()


def issue_token(key: bytes, org_id: str, sink_id: str, address: str) -> str:
    """Issue the token that unsubscribes one recipient from one sink.

    Args:
        key: The signing key.
        org_id: The org that owns the sink.
        sink_id: The sink.
        address: The recipient.

    Returns:
        `<base64url org and sink>.<base64url HMAC>`.
    """
    return f"{_encode(f'{org_id}\n{sink_id}'.encode())}.{_encode(_signature(key, org_id, sink_id, address))}"


def parse_token(token: str) -> UnsubscribeClaim | None:
    """Read the org, sink and signature a token carries, without trusting them.

    Args:
        token: The token from a link.

    Returns:
        The claim, or None when the token is malformed.
    """
    if len(token) > MAX_TOKEN_LENGTH:
        return None
    subject, _, signature = token.partition(".")
    try:
        org_id, _, sink_id = _decode(subject).decode().partition("\n")
        signed = _decode(signature)
    except (binascii.Error, ValueError):
        return None
    if not org_id or not sink_id or len(signed) != hashlib.sha256().digest_size:
        return None
    return UnsubscribeClaim(org_id=org_id, sink_id=sink_id, signature=signed)


def signed_address(key: bytes, claim: UnsubscribeClaim, addresses: Iterable[str]) -> str | None:
    """Find which of a sink's recipients a token was issued to.

    Every address is compared, in constant time, whether or not an earlier one matched.

    Args:
        key: The signing key.
        claim: The token's claim.
        addresses: The recipients of the sink the claim names.

    Returns:
        The recipient, or None when the token was issued to none of them.
    """
    matches = [
        address
        for address in addresses
        if hmac.compare_digest(_signature(key, claim.org_id, claim.sink_id, address), claim.signature)
    ]
    return matches[0] if matches else None


@dataclass(frozen=True, slots=True)
class ResubscribeClaim:
    """What a resubscribe token names, before its signature is checked.

    Attributes:
        org_id: The org the address unsubscribed from.
        sink_id: The sink whose unsubscribe link the token was issued for.
        left_at: When the address first unsubscribed from the org.
        issued_at: When the token was issued.
        signature: The HMAC binding them all to one address.
    """

    org_id: str
    sink_id: str
    left_at: str
    issued_at: str
    signature: bytes

    @property
    def subject(self) -> str:
        """Join the fields the token carries in the open.

        Returns:
            The fields, one per line.
        """
        return f"{self.org_id}\n{self.sink_id}\n{self.left_at}\n{self.issued_at}"

    def expired(self, now: datetime) -> bool:
        """Whether the token is too old to use. Only meaningful once its signature is checked.

        Args:
            now: The current time.

        Returns:
            True once `RESUBSCRIBE_TTL` has passed since it was issued.
        """
        return now >= datetime.fromisoformat(self.issued_at) + RESUBSCRIBE_TTL


def _resubscribe_signature(key: bytes, subject: str, address: str) -> bytes:
    """Sign a resubscribe token's fields for one address.

    Args:
        key: The resubscribe signing key.
        subject: The token's fields.
        address: The address.

    Returns:
        The HMAC-SHA256.
    """
    return hmac.new(key, f"{subject}\n{address}".encode(), hashlib.sha256).digest()


def issue_resubscribe_token(  # noqa: PLR0913
    key: bytes, org_id: str, sink_id: str, address: str, *, left_at: str, issued_at: str
) -> str:
    """Issue the token that undoes one address's unsubscribe from an org.

    Args:
        key: The resubscribe signing key.
        org_id: The org.
        sink_id: The sink whose unsubscribe link was used.
        address: The address.
        left_at: When the address first unsubscribed from the org.
        issued_at: The current time.

    Returns:
        `r.<base64url fields>.<base64url HMAC>`.
    """
    subject = f"{org_id}\n{sink_id}\n{left_at}\n{issued_at}"
    signature = _resubscribe_signature(key, subject, address)
    return f"{RESUBSCRIBE_PREFIX}{_encode(subject.encode())}.{_encode(signature)}"


def parse_resubscribe_token(token: str) -> ResubscribeClaim | None:
    """Read the fields and signature a resubscribe token carries, without trusting them.

    Args:
        token: The token.

    Returns:
        The claim, or None when the token is malformed or is an unsubscribe token.
    """
    if len(token) > MAX_TOKEN_LENGTH or not token.startswith(RESUBSCRIBE_PREFIX):
        return None
    subject, _, signature = token.removeprefix(RESUBSCRIBE_PREFIX).partition(".")
    try:
        org_id, sink_id, left_at, issued_at = _decode(subject).decode().split("\n")
        signed = _decode(signature)
    except ValueError:
        return None
    if len(signed) != hashlib.sha256().digest_size:
        return None
    return ResubscribeClaim(org_id=org_id, sink_id=sink_id, left_at=left_at, issued_at=issued_at, signature=signed)


def resubscribe_address(key: bytes, claim: ResubscribeClaim, addresses: Iterable[str]) -> str | None:
    """Find which address a resubscribe token was issued to, comparing every one in constant time.

    Args:
        key: The resubscribe signing key.
        claim: The token's claim.
        addresses: The addresses that unsubscribed from the org the claim names.

    Returns:
        The address, or None when the token was issued to none of them.
    """
    matches = [
        address
        for address in addresses
        if hmac.compare_digest(_resubscribe_signature(key, claim.subject, address), claim.signature)
    ]
    return matches[0] if matches else None


def _derived_key(settings: Settings, context: str) -> bytes:
    """Derive the key for one purpose from the envelope master key.

    Args:
        settings: The settings naming the master key.
        context: The purpose.

    Returns:
        The 32-byte key.

    Raises:
        MasterKeyUnavailable: When the master key cannot be read.
    """
    master = master_key_source(settings)()
    if master is None:
        msg = "no master key to sign unsubscribe links with"
        raise MasterKeyUnavailable(msg)
    return derive_key(master.get_secret_value().encode(), context)


def resubscribe_key(settings: Settings) -> bytes:
    """Derive the key that signs resubscribe tokens from the envelope master key.

    Args:
        settings: The settings naming the master key.

    Returns:
        The 32-byte key.

    Raises:
        MasterKeyUnavailable: When the master key cannot be read.
    """
    return _derived_key(settings, RESUBSCRIBE_KEY_CONTEXT)


def unsubscribe_key(settings: Settings) -> bytes:
    """Derive the key that signs unsubscribe tokens from the envelope master key.

    Args:
        settings: The settings naming the master key.

    Returns:
        The 32-byte key.

    Raises:
        MasterKeyUnavailable: When the master key cannot be read.
    """
    return _derived_key(settings, KEY_CONTEXT)


@dataclass(frozen=True, slots=True)
class UnsubscribeLinks:
    """Builds unsubscribe links under the public API origin.

    Attributes:
        api_url: The public API origin, which serves the unsubscribe routes.
        site_url: The product site origin, which serves the privacy and terms pages.
        key: Reads the signing key.
    """

    api_url: str
    site_url: str
    key: Callable[[], bytes]

    def links(self, org_id: str, sink_id: str, address: str) -> RecipientLinks:
        """Build the links for one recipient of one sink.

        Args:
            org_id: The org that owns the sink.
            sink_id: The sink.
            address: The recipient.

        Returns:
            The headers and footer links.

        Raises:
            MasterKeyUnavailable: When the signing key cannot be read.
            ValueError: When the API or site origin is not configured, or is not HTTPS.
        """
        api, site = self.api_url.rstrip("/"), self.site_url.rstrip("/")
        if not site:
            msg = "no site origin is configured"
            raise ValueError(msg)
        token = issue_token(self.key(), org_id, sink_id, address)
        return RecipientLinks(
            headers=list_unsubscribe_headers(f"{api}{ONE_CLICK_PATH}?{TOKEN_PARAMETER}={token}"),
            footer=EmailFooter(
                unsubscribe_url=f"{api}{UNSUBSCRIBE_PATH}#{token}",
                privacy_url=f"{site}/privacy",
                terms_url=f"{site}/terms",
            ),
        )


def unsubscribe_links(settings: Settings) -> UnsubscribeLinks:
    """Return the link builder for the given settings.

    Args:
        settings: The settings naming the origins and the master key.

    Returns:
        The builder, which reads the master key only when a link is built.
    """
    return UnsubscribeLinks(
        api_url=settings.api_url, site_url=settings.dashboard_url, key=lambda: unsubscribe_key(settings)
    )
