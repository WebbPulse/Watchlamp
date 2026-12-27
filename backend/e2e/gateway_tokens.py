"""Whether API Gateway's authorizer let a token through to the API, read from the response.

The shared request-id middleware echoes the gateway's route key on every response the
function produces, so the header's presence proves a request passed the authorizer and its
absence proves the gateway refused it. Production answers a refusal from the native JWT
authorizer, always 401; a gated staging answers from its access-gate authorizer, which may
answer 403.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Final, Protocol

from webbpulse.http import ROUTE_KEY_HEADER

if TYPE_CHECKING:
    from collections.abc import Mapping

PRODUCTION: Final = "production"
"""The environment whose tenant routes sit behind the native JWT authorizer."""

JWT_REFUSALS: Final = frozenset({int(HTTPStatus.UNAUTHORIZED)})
"""What the native JWT authorizer answers."""

GATE_REFUSALS: Final = frozenset({int(HTTPStatus.UNAUTHORIZED), int(HTTPStatus.FORBIDDEN)})
"""What a stage's access-gate authorizer may answer."""


class GatewayResponse(Protocol):
    """The part of an HTTP response the checks read."""

    @property
    def status_code(self) -> int:
        """Return the HTTP status.

        Returns:
            The status.
        """
        ...

    @property
    def headers(self) -> Mapping[str, str]:
        """Return the response headers.

        Returns:
            The headers.
        """
        ...


def tampered(token: str) -> str:
    """Alter a JWT's signature, leaving its header and claims as they were issued.

    Args:
        token: A signed compact JWT.

    Returns:
        The token with the first character of its signature replaced.

    Raises:
        ValueError: When the token is not a signed compact JWT.
    """
    head, _, signature = token.rpartition(".")
    if head.count(".") != 1 or not signature:
        msg = "Expected a signed compact JWT to tamper with."
        raise ValueError(msg)
    return f"{head}.{'B' if signature[0] == 'A' else 'A'}{signature[1:]}"


def reach_failure(response: GatewayResponse, route_key: str) -> str | None:
    """Describe why a valid token did not reach the API, or `None` when it did.

    Args:
        response: The answer to a request carrying the token.
        route_key: The gateway route key the request should match.

    Returns:
        The failure, or `None`.
    """
    served = response.headers.get(ROUTE_KEY_HEADER, "")
    if response.status_code == HTTPStatus.OK and served == route_key:
        return None
    return (
        f"{route_key} answered {response.status_code} to a valid token with "
        f"{ROUTE_KEY_HEADER}={served!r}; expected 200 from the API itself."
    )


def refusal_failure(response: GatewayResponse, route_key: str, label: str, environment: str) -> str | None:
    """Describe why a request was not refused at the gateway, or `None` when it was.

    Args:
        response: The answer to the request.
        route_key: The gateway route key the request should match.
        label: What the request carried, for the message; never the token itself.
        environment: The stage under test.

    Returns:
        The failure, or `None`.
    """
    expected = JWT_REFUSALS if environment == PRODUCTION else GATE_REFUSALS
    served = response.headers.get(ROUTE_KEY_HEADER, "")
    if response.status_code in expected and not served:
        return None
    return (
        f"{route_key} answered {response.status_code} to {label} with {ROUTE_KEY_HEADER}={served!r}; "
        f"expected {sorted(expected)} from the gateway, before the API."
    )
