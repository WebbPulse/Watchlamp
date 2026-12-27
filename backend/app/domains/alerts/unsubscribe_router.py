"""The public unsubscribe routes at `/v1/email-unsubscribes`.

They take no credential but the token, which is good for one address in one org. Opening
either URL serves a page and changes nothing; only a POST does. Unsubscribing stops the org's
alert email from every sink. Every refusal reads the same and repeats nothing the caller sent,
so a token cannot be probed for what it names.

Opting back in takes a resubscribe token. The page is handed one only while the address's
oldest unsubscribe is under an hour old, so a misclick can be undone. After that the token is
mailed to the address itself, so holding an old alert email is not enough to restart alerts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, SecretStr
from webbpulse.identity.crypto import MasterKeyUnavailable

from app.domains.alerts.email_unsubscribes import timestamp
from app.domains.alerts.router import SECRETS_UNAVAILABLE, Repo, ResubscribeMail, Unsubscribes, _error
from app.domains.alerts.sinks.email import EmailSinkConfig
from app.domains.alerts.unsubscribe_links import (
    RESUBSCRIBE_TTL,
    issue_resubscribe_token,
    parse_resubscribe_token,
    parse_token,
    resubscribe_address,
    resubscribe_key,
    signed_address,
    unsubscribe_key,
)
from app.domains.alerts.unsubscribe_page import PAGE, PAGE_HEADERS
from app.settings import get_settings
from app.unsubscribe_redaction import TOKEN_PARAMETER, UNSUBSCRIBE_PATH, redacted_token

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.domains.alerts.email_unsubscribes import EmailUnsubscribeRepository, UnsubscribeReason, UnsubscribeRecord
    from app.domains.alerts.repository import AlertSinkRepository
    from app.domains.alerts.resubscribe_mail import ResubscribeMailer
    from app.settings import Settings

INVALID_LINK: Final = "INVALID_LINK"
_REFUSALS: Final[dict[int | str, dict[str, object]]] = {
    status.HTTP_400_BAD_REQUEST: {"description": "The link is malformed, forged, expired, used or names nobody."},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "Links cannot be checked right now."},
}
_TOKEN_PARAMETER_SCHEMA: Final[dict[str, object]] = {
    "parameters": [
        {
            "name": TOKEN_PARAMETER,
            "in": "query",
            "required": True,
            "description": "The token from the email's List-Unsubscribe header.",
            "schema": {"type": "string"},
        }
    ]
}

router = APIRouter(prefix=UNSUBSCRIBE_PATH, tags=["alert-sinks"])


class UnsubscribeRequest(BaseModel):
    """The body the unsubscribe page posts.

    Attributes:
        token: The token from the link: a resubscribe token for `resubscribe`, else an
            unsubscribe token.
        action: What to do: stop the org's alert email, start it again, or mail the
            unsubscribed address a link that starts it again.
    """

    model_config = ConfigDict(extra="forbid")

    token: SecretStr
    action: Literal["unsubscribe", "resubscribe", "email_link"] = "unsubscribe"


class Unsubscribed(BaseModel):
    """The answer to an unsubscribe that took effect, now or earlier.

    Attributes:
        unsubscribed: Always true.
    """

    unsubscribed: Literal[True] = True


class SubscriptionAnswer(BaseModel):
    """The answer to the unsubscribe page.

    Attributes:
        unsubscribed: Whether the address is now unsubscribed. Null for `email_link`, which
            answers the same whatever the token names and whether or not anything was mailed.
        resubscribe_token: Undoes the unsubscribe, when it is recent enough to undo here.
    """

    unsubscribed: bool | None = None
    resubscribe_token: str | None = None


@dataclass(frozen=True, slots=True)
class _Recipient:
    """Who an unsubscribe token was issued to.

    Attributes:
        org_id: The org.
        sink_id: The sink.
        address: The address.
        left: Its unsubscribes in the org, oldest first.
    """

    org_id: str
    sink_id: str
    address: str
    left: list[UnsubscribeRecord]


def _signing_key(read: Callable[[Settings], bytes]) -> bytes:
    """Read one of the keys tokens are signed with.

    Args:
        read: Derives the key from the settings.

    Returns:
        The key.

    Raises:
        HTTPException: 503 when the master key cannot be read.
    """
    try:
        return read(get_settings())
    except MasterKeyUnavailable:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, SECRETS_UNAVAILABLE, "Links cannot be checked right now."
        ) from None


def _invalid_link() -> HTTPException:
    """Build the one refusal every bad token gets.

    Returns:
        The exception to raise.
    """
    return _error(status.HTTP_400_BAD_REQUEST, INVALID_LINK, "This link is not valid.")


def _recipient(
    token: str, key: bytes, *, sinks: AlertSinkRepository, unsubscribes: EmailUnsubscribeRepository
) -> _Recipient | None:
    """Find who an unsubscribe token was issued to.

    An address that already unsubscribed through the sink is still found once the sink is
    gone or no longer names it, so it can opt back in.

    Args:
        token: The token.
        key: The unsubscribe signing key.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The recipient, or None when the token is malformed, forged or names nobody.
    """
    claim = parse_token(token)
    if claim is None:
        return None
    stored = sinks.find(claim.org_id, claim.sink_id)
    left = unsubscribes.records(claim.org_id)
    candidates = {record.address for record in left if record.sink_id == claim.sink_id}
    if stored is not None and stored.sink.type == "email":
        candidates.update(EmailSinkConfig.model_validate(stored.sink.config).recipients)
    address = signed_address(key, claim, candidates)
    if address is None:
        return None
    own = [record for record in left if record.address.lower() == address.lower()]
    return _Recipient(claim.org_id, claim.sink_id, address, own)


def _unsubscribe(
    token: str,
    reason: UnsubscribeReason,
    *,
    sinks: AlertSinkRepository,
    unsubscribes: EmailUnsubscribeRepository,
) -> _Recipient:
    """Unsubscribe the recipient a token was issued to from the org's alert email.

    A malformed token is refused before the signing key is read, so junk costs no lookups.

    Args:
        token: The token.
        reason: How the recipient unsubscribed.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The recipient, as it was before.

    Raises:
        HTTPException: 400 when the token is malformed or forged, or names nobody; 503 when
            the signing key cannot be read.
    """
    if parse_token(token) is None:
        raise _invalid_link()
    recipient = _recipient(token, _signing_key(unsubscribe_key), sinks=sinks, unsubscribes=unsubscribes)
    if recipient is None:
        raise _invalid_link()
    unsubscribes.unsubscribe(recipient.org_id, recipient.sink_id, recipient.address, reason)
    return recipient


def _resubscribe_token(recipient: _Recipient, oldest: UnsubscribeRecord, now: datetime) -> str:
    """Issue the token that undoes a recipient's unsubscribes.

    Args:
        recipient: The recipient.
        oldest: Its oldest unsubscribe in the org.
        now: The current time.

    Returns:
        The token.

    Raises:
        HTTPException: 503 when the signing key cannot be read.
    """
    return issue_resubscribe_token(
        _signing_key(resubscribe_key),
        recipient.org_id,
        recipient.sink_id,
        recipient.address,
        left_at=oldest.unsubscribed_at,
        issued_at=timestamp(now),
    )


def _undo_token(recipient: _Recipient, unsubscribes: EmailUnsubscribeRepository) -> str | None:
    """Issue the page a token to undo an unsubscribe with, if the address first left just now.

    The window runs from the oldest unsubscribe in the org, so unsubscribing again through
    another sink's old email does not reopen it.

    Args:
        recipient: The recipient that unsubscribed.
        unsubscribes: The unsubscribe repository.

    Returns:
        The token, or None once the window has closed.

    Raises:
        HTTPException: 503 when the signing key cannot be read.
    """
    left = unsubscribes.records_of(recipient.org_id, recipient.address)
    now = datetime.now(UTC)
    if not left or now >= datetime.fromisoformat(left[0].unsubscribed_at) + RESUBSCRIBE_TTL:
        return None
    return _resubscribe_token(recipient, left[0], now)


def _resubscribe(token: str, unsubscribes: EmailUnsubscribeRepository) -> SubscriptionAnswer:
    """Undo the unsubscribes a resubscribe token was issued for.

    The confirmation record is left alone, so an address that never confirmed, bounced or
    reported spam is still sent nothing.

    Args:
        token: The token.
        unsubscribes: The unsubscribe repository.

    Returns:
        The answer.

    Raises:
        HTTPException: 400 when the token is malformed, forged, expired or used, or the
            address left again since; 503 when the signing key cannot be read.
    """
    claim = parse_resubscribe_token(token)
    if claim is None:
        raise _invalid_link()
    key = _signing_key(resubscribe_key)
    address = resubscribe_address(key, claim, {record.address for record in unsubscribes.records(claim.org_id)})
    if address is None or claim.expired(datetime.now(UTC)):
        raise _invalid_link()
    if not unsubscribes.resubscribe(claim.org_id, address, left_at=claim.left_at, issued_at=claim.issued_at):
        raise _invalid_link()
    return SubscriptionAnswer(unsubscribed=False)


def _email_link(
    token: str,
    *,
    sinks: AlertSinkRepository,
    unsubscribes: EmailUnsubscribeRepository,
    mailer: ResubscribeMailer,
) -> SubscriptionAnswer:
    """Mail an unsubscribed address the link that opts it back in, saying nothing about it.

    Args:
        token: The unsubscribe token.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.
        mailer: Mails the link.

    Returns:
        The same answer whether the token was bad, the address had not unsubscribed, or the
        email was sent, held back or failed.

    Raises:
        HTTPException: 503 when the signing key cannot be read, whatever the token.
    """
    recipient = _recipient(token, _signing_key(unsubscribe_key), sinks=sinks, unsubscribes=unsubscribes)
    if recipient is not None and recipient.left:
        oldest = recipient.left[0]
        link_token = _resubscribe_token(recipient, oldest, mailer.clock())
        mailer.send(recipient.org_id, recipient.address, oldest, link_token)
    return SubscriptionAnswer()


@router.get("", response_class=HTMLResponse)
def unsubscribe_page() -> HTMLResponse:
    """Serve the page an email's unsubscribe link opens, which changes nothing by itself.

    Returns:
        The page.
    """
    return HTMLResponse(PAGE, headers=PAGE_HEADERS)


@router.post("", responses=_REFUSALS)
def unsubscribe(
    body: UnsubscribeRequest, sinks: Repo, unsubscribes: Unsubscribes, mailer: ResubscribeMail
) -> SubscriptionAnswer:
    """Unsubscribe a recipient who confirmed on the page, or let one that left opt back in.

    Args:
        body: The token from the link and what to do.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.
        mailer: Mails the link that opts back in.

    Returns:
        The answer.
    """
    token = body.token.get_secret_value()
    if body.action == "resubscribe":
        return _resubscribe(token, unsubscribes)
    if body.action == "email_link":
        return _email_link(token, sinks=sinks, unsubscribes=unsubscribes, mailer=mailer)
    recipient = _unsubscribe(token, "link_page", sinks=sinks, unsubscribes=unsubscribes)
    return SubscriptionAnswer(unsubscribed=True, resubscribe_token=_undo_token(recipient, unsubscribes))


@router.get("/one-click", response_class=HTMLResponse)
def one_click_page() -> HTMLResponse:
    """Serve the same page to a reader or scanner that opens the one-click URL.

    Returns:
        The page.
    """
    return HTMLResponse(PAGE, headers=PAGE_HEADERS)


@router.post("/one-click", responses=_REFUSALS, openapi_extra=_TOKEN_PARAMETER_SCHEMA)
def one_click_unsubscribe(request: Request, sinks: Repo, unsubscribes: Unsubscribes) -> Unsubscribed:
    """Unsubscribe a recipient whose mail client posted to the RFC 8058 header link.

    The token is read from the redacted query string, never declared as a parameter, so a
    validation error cannot repeat it. The body is ignored.

    Args:
        request: The request.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The answer.
    """
    token = redacted_token(request.scope)
    _unsubscribe(token, "one_click", sinks=sinks, unsubscribes=unsubscribes)
    return Unsubscribed()
