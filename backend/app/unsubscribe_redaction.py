"""Keeps the one-click unsubscribe token out of request logs and trace spans.

A mail client posts to the RFC 8058 link as given, token and all, and OpenTelemetry records
a request's whole query string on its server span. This wraps the application outside its
tracing, moves the query string of an unsubscribe request to a private scope key, and leaves
nothing in the scope for anything downstream to record. It lives outside the alerts domain so
the application shell can install it without importing that domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qs

if TYPE_CHECKING:
    from fastapi import FastAPI
    from starlette.types import ASGIApp, Receive, Scope, Send

UNSUBSCRIBE_PATH: Final = "/v1/email-unsubscribes"
ONE_CLICK_PATH: Final = f"{UNSUBSCRIBE_PATH}/one-click"
TOKEN_PARAMETER: Final = "token"  # noqa: S105
REDACTED_QUERY_KEY: Final = "watchlamp.unsubscribe_query"


class UnsubscribeQueryRedaction:
    """Moves an unsubscribe request's query string out of the ASGI scope."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an application.

        Args:
            app: The next ASGI application, tracing included.
        """
        self.app: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Redact an unsubscribe request's query string, then pass the request on.

        Args:
            scope: The ASGI connection scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] == "http" and UNSUBSCRIBE_PATH in scope["path"]:
            scope = {**scope, "query_string": b"", REDACTED_QUERY_KEY: scope.get("query_string", b"")}
        await self.app(scope, receive, send)


def redacted_token(scope: Scope) -> str:
    """Read the token out of a redacted query string.

    Args:
        scope: The request's ASGI scope.

    Returns:
        The token, empty when the request carried none.
    """
    raw: bytes = scope.get(REDACTED_QUERY_KEY, b"")
    return parse_qs(raw.decode("latin-1")).get(TOKEN_PARAMETER, [""])[0]


def redact_unsubscribe_queries(app: FastAPI) -> None:
    """Put the redaction outside everything in the application, its server span included.

    `add_middleware` would land inside the tracing middleware, so this wraps the built stack.

    Args:
        app: The instrumented application, before its first request.
    """
    built = app.build_middleware_stack

    def build_middleware_stack() -> ASGIApp:
        """Build the application's stack and wrap it in the redaction.

        Returns:
            The wrapped stack.
        """
        return UnsubscribeQueryRedaction(built())

    app.build_middleware_stack = build_middleware_stack
