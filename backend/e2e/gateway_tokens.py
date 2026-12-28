"""Whether API Gateway's authorizer let a token through to the API, read from the response.

The shared request-id middleware echoes the gateway's route key on every response the
function produces, so the header's presence proves a request passed the authorizer and its
absence proves the gateway refused it. The native JWT authorizer answers every refusal 401.
The Lambda authorizers, production's on the routes that take API keys and a gated staging's
on every route, answer 403 to a token they refuse.
"""

from __future__ import annotations

import re
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, Protocol

from webbpulse.http import ROUTE_KEY_HEADER
from webbpulse.identity.api_keys import API_KEY_PREFIX

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

GATEWAY_REFUSALS: Final = frozenset({int(HTTPStatus.UNAUTHORIZED), int(HTTPStatus.FORBIDDEN)})
"""What the gateway's authorizers may answer."""

UNKNOWN_API_KEY: Final = f"{API_KEY_PREFIX}gateway-probe-of-no-account"
"""A credential shaped like an API key that no org holds."""

UNKNOWN_ID: Final = "gateway-probe"
"""The id sent in a path, naming nothing, so a request that wrongly reaches the API changes nothing."""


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


class GatewayClient(Protocol):
    """The part of an e2e client the checks send with."""

    def request(self, method: str, path: str) -> GatewayResponse:
        """Send one request without a body.

        Args:
            method: The HTTP method.
            path: The path.

        Returns:
            The response.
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


def key_check_failure(response: GatewayResponse, route_key: str) -> str | None:
    """Describe why an unknown API key was not judged by the API, or `None` when it was.

    Args:
        response: The answer to a request carrying `UNKNOWN_API_KEY`.
        route_key: The gateway route key the request should match.

    Returns:
        The failure, or `None`.
    """
    served = response.headers.get(ROUTE_KEY_HEADER, "")
    if response.status_code == HTTPStatus.UNAUTHORIZED and served == route_key:
        return None
    return (
        f"{route_key} answered {response.status_code} to an unknown API key with "
        f"{ROUTE_KEY_HEADER}={served!r}; expected 401 from the API itself."
    )


def refusal_failure(response: GatewayResponse, route_key: str, label: str) -> str | None:
    """Describe why a request was not refused at the gateway, or `None` when it was.

    Args:
        response: The answer to the request.
        route_key: The gateway route key the request should match.
        label: What the request carried, for the message; never the token itself.

    Returns:
        The failure, or `None`.
    """
    served = response.headers.get(ROUTE_KEY_HEADER, "")
    if response.status_code in GATEWAY_REFUSALS and not served:
        return None
    return (
        f"{route_key} answered {response.status_code} to {label} with {ROUTE_KEY_HEADER}={served!r}; "
        f"expected {sorted(GATEWAY_REFUSALS)} from the gateway, before the API."
    )


def refusal_failures(client: GatewayClient, routes: Iterable[tuple[str, str]], label: str) -> tuple[str, ...]:
    """Send every route an id that names nothing and no body, and describe each the gateway let through.

    Args:
        client: Sends the requests, with no token or an invalid one.
        routes: The method and path template of each route.
        label: What the requests carry, for the message; never the token itself.

    Returns:
        The failures, empty when the gateway refused every request.
    """
    return tuple(
        failure
        for method, path in routes
        if (
            failure := refusal_failure(
                client.request(method, re.sub(r"\{[^}]+\}", UNKNOWN_ID, path)), f"{method} {path}", label
            )
        )
    )
