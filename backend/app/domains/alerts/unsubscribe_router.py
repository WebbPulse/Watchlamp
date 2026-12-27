"""The public unsubscribe routes at `/v1/email-unsubscribes`.

They take no credential but the token, which is good for one recipient of one sink. Opening
either URL serves a page and changes nothing; only a POST unsubscribes. Every refusal reads
the same and repeats nothing the caller sent, so a token cannot be probed for what it names.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, SecretStr
from webbpulse.identity.crypto import MasterKeyUnavailable

from app.domains.alerts.router import SECRETS_UNAVAILABLE, Repo, Unsubscribes, _error
from app.domains.alerts.sinks.email import EmailSinkConfig
from app.domains.alerts.unsubscribe_links import parse_token, signed_address, unsubscribe_key
from app.domains.alerts.unsubscribe_page import PAGE, PAGE_HEADERS
from app.settings import get_settings
from app.unsubscribe_redaction import TOKEN_PARAMETER, UNSUBSCRIBE_PATH, redacted_token

if TYPE_CHECKING:
    from app.domains.alerts.email_unsubscribes import EmailUnsubscribeRepository, UnsubscribeReason
    from app.domains.alerts.repository import AlertSinkRepository

INVALID_LINK: Final = "INVALID_LINK"
_REFUSALS: Final[dict[int | str, dict[str, object]]] = {
    status.HTTP_400_BAD_REQUEST: {"description": "The link is malformed, forged or no longer names a recipient."},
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
        token: The token from the link.
    """

    model_config = ConfigDict(extra="forbid")

    token: SecretStr


class Unsubscribed(BaseModel):
    """The answer to an unsubscribe that took effect, now or earlier.

    Attributes:
        unsubscribed: Always true.
    """

    unsubscribed: bool = True


def get_unsubscribe_key() -> bytes:
    """Return the key unsubscribe tokens are signed with.

    Returns:
        The key.

    Raises:
        HTTPException: 503 when the master key cannot be read.
    """
    try:
        return unsubscribe_key(get_settings())
    except MasterKeyUnavailable:
        raise _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, SECRETS_UNAVAILABLE, "Links cannot be checked right now."
        ) from None


SigningKey = Annotated[bytes, Depends(get_unsubscribe_key)]


def _invalid_link() -> HTTPException:
    """Build the one refusal every bad token gets.

    Returns:
        The exception to raise.
    """
    return _error(status.HTTP_400_BAD_REQUEST, INVALID_LINK, "This link is not valid.")


def _unsubscribe(
    token: str,
    reason: UnsubscribeReason,
    *,
    key: bytes,
    sinks: AlertSinkRepository,
    unsubscribes: EmailUnsubscribeRepository,
) -> Unsubscribed:
    """Unsubscribe the recipient a token was issued to from the sink it names.

    Args:
        token: The token.
        reason: How the recipient unsubscribed.
        key: The signing key.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The answer.

    Raises:
        HTTPException: 400 when the token is malformed or forged, or its sink no longer
            exists or names the recipient.
    """
    claim = parse_token(token)
    stored = sinks.find(claim.org_id, claim.sink_id) if claim is not None else None
    if claim is None or stored is None or stored.sink.type != "email":
        raise _invalid_link()
    address = signed_address(key, claim, EmailSinkConfig.model_validate(stored.sink.config).recipients)
    if address is None:
        raise _invalid_link()
    unsubscribes.unsubscribe(claim.org_id, claim.sink_id, address, reason)
    return Unsubscribed()


@router.get("", response_class=HTMLResponse)
def unsubscribe_page() -> HTMLResponse:
    """Serve the page an email's unsubscribe link opens, which changes nothing by itself.

    Returns:
        The page.
    """
    return HTMLResponse(PAGE, headers=PAGE_HEADERS)


@router.post("", responses=_REFUSALS)
def unsubscribe(body: UnsubscribeRequest, key: SigningKey, sinks: Repo, unsubscribes: Unsubscribes) -> Unsubscribed:
    """Unsubscribe a recipient who confirmed on the page.

    Args:
        body: The token from the link.
        key: The signing key.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The answer.
    """
    token = body.token.get_secret_value()
    return _unsubscribe(token, "link_page", key=key, sinks=sinks, unsubscribes=unsubscribes)


@router.get("/one-click", response_class=HTMLResponse)
def one_click_page() -> HTMLResponse:
    """Serve the same page to a reader or scanner that opens the one-click URL.

    Returns:
        The page.
    """
    return HTMLResponse(PAGE, headers=PAGE_HEADERS)


@router.post("/one-click", responses=_REFUSALS, openapi_extra=_TOKEN_PARAMETER_SCHEMA)
def one_click_unsubscribe(request: Request, key: SigningKey, sinks: Repo, unsubscribes: Unsubscribes) -> Unsubscribed:
    """Unsubscribe a recipient whose mail client posted to the RFC 8058 header link.

    The token is read from the redacted query string, never declared as a parameter, so a
    validation error cannot repeat it. The body is ignored.

    Args:
        request: The request.
        key: The signing key.
        sinks: The sink repository.
        unsubscribes: The unsubscribe repository.

    Returns:
        The answer.
    """
    token = redacted_token(request.scope)
    return _unsubscribe(token, "one_click", key=key, sinks=sinks, unsubscribes=unsubscribes)
