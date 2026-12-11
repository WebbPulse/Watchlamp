"""The Linear HTTP layer: GraphQL and token calls, and a session that refreshes its token.

`linear.py` builds and reads every body; this module only sends them. A `LinearSession`
calls the GraphQL API with one installed sink's access token and, when Linear refuses it,
refreshes the token once, writes the new pair back to the sink, and repeats the call. When
two deliveries refresh at once and Linear refuses the loser's refresh token, the loser
adopts the pair the winner stored instead of disabling the sink.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Final

import httpx

from app.crypto import SecretsManagerMasterKey, master_key_source
from app.domains.alerts.linear import (
    LINEAR_GRAPHQL_URL,
    build_token_exchange_request,
    build_token_refresh_request,
    parse_linear_query,
    parse_token_response,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from pydantic import SecretStr
    from webbpulse.identity.crypto import MasterKeySource

    from app.domains.alerts.linear import TokenRequest, TokenResult
    from app.domains.alerts.records import AlertSink
    from app.domains.alerts.registry import SinkSecretStore
    from app.settings import Settings

LINEAR_TIMEOUT_S: Final = 10.0
LINEAR_DEADLINE_S: Final = 30.0
ACCESS_TOKEN_FIELD: Final = "access_token"  # noqa: S105
REFRESH_TOKEN_FIELD: Final = "refresh_token"  # noqa: S105
STATE_KEY_INFO: Final = b"watchlamp-linear-oauth-state"


class LinearUnavailableError(Exception):
    """Linear could not be reached or asked for a wait; worth retrying.

    Attributes:
        detail: Why, without any secret.
        retry_after: Seconds Linear asked to wait, when it said.
    """

    def __init__(self, detail: str, *, retry_after: float | None = None) -> None:
        """Record why and any wait Linear asked for.

        Args:
            detail: Why, without any secret.
            retry_after: Seconds to wait, or None.
        """
        super().__init__(detail)
        self.detail = detail
        self.retry_after = retry_after


class LinearAuthError(Exception):
    """The install's tokens are revoked or cannot be refreshed; the tenant must reinstall.

    Attributes:
        detail: Why, without any secret.
    """

    def __init__(self, detail: str) -> None:
        """Record why.

        Args:
            detail: Why, without any secret.
        """
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True, slots=True)
class LinearReply:
    """One raw Linear response.

    Attributes:
        status_code: The HTTP status.
        content: The body.
        headers: The headers.
    """

    status_code: int
    content: bytes
    headers: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class LinearTokens:
    """An install's token pair.

    Attributes:
        access_token: The bearer token GraphQL calls carry.
        refresh_token: The token that mints the next access token, None when Linear issued none.
    """

    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)

    def secrets(self) -> dict[str, str]:
        """Return the pair as sink secrets, by field.

        Returns:
            The access token, and the refresh token when there is one.
        """
        values = {ACCESS_TOKEN_FIELD: self.access_token}
        if self.refresh_token is not None:
            values[REFRESH_TOKEN_FIELD] = self.refresh_token
        return values


@dataclass(frozen=True, slots=True)
class LinearApp:
    """The Linear OAuth app Watchlamp installs as.

    Attributes:
        client_id: The app's client id, empty when none is configured.
        client_secret: Where the app's client secret is read from.
        redirect_uri: The registered callback URL, empty when none is configured.
    """

    client_id: str
    client_secret: Callable[[], SecretStr | None]
    redirect_uri: str = ""

    def credentials(self) -> tuple[str, str]:
        """Return the client id and secret.

        Returns:
            The id and the secret.

        Raises:
            LinearUnavailableError: When either is not configured.
        """
        secret = self.client_secret()
        if not self.client_id or secret is None or not secret.get_secret_value():
            msg = "the Linear OAuth app is not configured"
            raise LinearUnavailableError(msg)
        return self.client_id, secret.get_secret_value()


class LinearHttp:
    """Sends GraphQL and token requests to Linear."""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = LINEAR_TIMEOUT_S,
        deadline_s: float = LINEAR_DEADLINE_S,
    ) -> None:
        """Bind the client to its network seam.

        Args:
            transport: The HTTP transport, or None for the default network one.
            timeout_s: The most one exchange may take per phase.
            deadline_s: The most one call may take in all.
        """
        self._transport = transport
        self._timeout_s = timeout_s
        self._deadline_s = deadline_s

    async def _send(self, request: httpx.Request) -> LinearReply:
        """Send one request.

        Args:
            request: The request.

        Returns:
            The reply.

        Raises:
            LinearUnavailableError: When the request fails or overruns its deadline.
        """
        try:
            async with (
                asyncio.timeout(self._deadline_s),
                httpx.AsyncClient(
                    transport=self._transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=httpx.Timeout(self._timeout_s),
                ) as client,
            ):
                response = await client.send(request)
        except (TimeoutError, httpx.TimeoutException) as error:
            msg = "Linear timed out"
            raise LinearUnavailableError(msg) from error
        except httpx.HTTPError as error:
            msg = f"the Linear request failed: {type(error).__name__}"
            raise LinearUnavailableError(msg) from error
        return LinearReply(response.status_code, response.content, dict(response.headers))

    async def graphql(self, access_token: str, body: Mapping[str, object]) -> LinearReply:
        """POST one GraphQL document as the install.

        Args:
            access_token: The install's access token.
            body: The GraphQL request body.

        Returns:
            The reply.
        """
        request = httpx.Request(
            "POST", LINEAR_GRAPHQL_URL, json=body, headers={"Authorization": f"Bearer {access_token}"}
        )
        return await self._send(request)

    async def token(self, token_request: TokenRequest, now: int) -> TokenResult:
        """POST a form to Linear's token endpoint and classify the answer.

        Args:
            token_request: The exchange or refresh request.
            now: The current Unix time.

        Returns:
            The classified result.
        """
        request = httpx.Request(
            "POST", token_request["url"], content=token_request["body"], headers=token_request["headers"]
        )
        reply = await self._send(request)
        return parse_token_response(reply.status_code, reply.content, now)

    async def exchange(self, app: LinearApp, code: str, now: int) -> TokenResult:
        """Trade an authorization code for the install's tokens.

        Args:
            app: The OAuth app.
            code: The code Linear redirected back with.
            now: The current Unix time.

        Returns:
            The classified result.
        """
        client_id, client_secret = app.credentials()
        return await self.token(build_token_exchange_request(code, app.redirect_uri, client_id, client_secret), now)


class LinearSession:
    """Calls Linear as one installed sink, refreshing its access token once when refused."""

    def __init__(  # noqa: PLR0913
        self,
        http: LinearHttp,
        *,
        app: LinearApp,
        sink: AlertSink,
        tokens: LinearTokens,
        store: SinkSecretStore | None,
        clock: Callable[[], datetime],
    ) -> None:
        """Bind the session to the sink and its tokens.

        Args:
            http: Sends the requests.
            app: The OAuth app, for refreshing.
            sink: The installed sink.
            tokens: Its current tokens.
            store: Writes refreshed tokens back, None where nothing may.
            clock: The current time.
        """
        self._http = http
        self._app = app
        self._sink = sink
        self._tokens = tokens
        self._store = store
        self._clock = clock

    async def query(self, body: Mapping[str, object]) -> LinearReply:
        """Send one GraphQL document, refreshing the token and repeating once if it is refused.

        Args:
            body: The GraphQL request body.

        Returns:
            The reply to the last attempt.
        """
        reply = await self._http.graphql(self._tokens.access_token, body)
        if parse_linear_query(reply.status_code, reply.content, reply.headers, self._clock()).error != (
            "unauthenticated"
        ):
            return reply
        await self._refresh()
        return await self._http.graphql(self._tokens.access_token, body)

    def _stored_tokens(self) -> LinearTokens | None:
        """Read the tokens the sink holds now, which another delivery may have refreshed.

        Returns:
            The stored pair, or None when the sink or its access token is gone.
        """
        if self._store is None:
            return None
        stored = self._store.opened(self._sink.org_id, self._sink.sink_id)
        if stored is None or ACCESS_TOKEN_FIELD not in stored:
            return None
        return LinearTokens(stored[ACCESS_TOKEN_FIELD], stored.get(REFRESH_TOKEN_FIELD))

    async def _refresh(self) -> None:
        """Trade the refresh token for a new pair and store it.

        Raises:
            LinearAuthError: When there is no refresh token, or Linear refuses it and no
                newer pair is stored.
            LinearUnavailableError: When Linear or the app's configuration fails in a way a
                retry may fix.
        """
        refresh_token = self._tokens.refresh_token
        if refresh_token is None:
            msg = "Linear refused the access token and the install has no refresh token"
            raise LinearAuthError(msg)
        client_id, client_secret = self._app.credentials()
        result = await self._http.token(
            build_token_refresh_request(refresh_token, client_id, client_secret), int(self._clock().timestamp())
        )
        if result.outcome == "success" and result.access_token is not None:
            self._tokens = LinearTokens(result.access_token, result.refresh_token or refresh_token)
            if self._store is not None:
                self._store.replace(self._sink, self._tokens.secrets())
            return
        if result.error == "invalid_grant":
            stored = self._stored_tokens()
            if stored is not None and stored.refresh_token != refresh_token:
                self._tokens = stored
                return
            msg = "Linear refused the install's refresh token"
            raise LinearAuthError(msg)
        msg = f"refreshing the Linear token failed ({result.error})"
        raise LinearUnavailableError(msg)


def linear_client_secret_source(settings: Settings) -> MasterKeySource:
    """Return where the Linear OAuth app's client secret is read from.

    Secrets Manager wins when a secret is named; otherwise the locally configured value is
    used, which is how local runs and tests get one.

    Args:
        settings: The settings naming the secret or carrying a local value.

    Returns:
        The source; it answers None where neither is set.
    """
    if settings.linear_client_secret_id:
        return _secrets_manager_source(settings.linear_client_secret_id)
    local = settings.linear_client_secret
    return lambda: local


@lru_cache(maxsize=4)
def _secrets_manager_source(secret_id: str) -> SecretsManagerMasterKey:
    """Return the process-wide reader of one Secrets Manager secret.

    Args:
        secret_id: The secret's name or ARN.

    Returns:
        The cached reader, which reads the value once.
    """
    return SecretsManagerMasterKey(secret_id)


def linear_app(settings: Settings) -> LinearApp:
    """Return the Linear OAuth app the settings configure.

    Args:
        settings: The settings.

    Returns:
        The app.
    """
    return LinearApp(
        client_id=settings.linear_client_id,
        client_secret=linear_client_secret_source(settings),
        redirect_uri=settings.linear_redirect_uri,
    )


def linear_state_key(settings: Settings) -> str | None:
    """Derive the key OAuth `state` values are signed with from the envelope master key.

    Deriving it means there is no second secret to provision or rotate, and the label keeps
    it from ever equalling a key the master key is used as anywhere else.

    Args:
        settings: The settings naming the master key.

    Returns:
        The hex key, or None when the master key cannot be read.
    """
    master = master_key_source(settings)()
    if master is None:
        return None
    return hmac.new(master.get_secret_value().encode(), STATE_KEY_INFO, hashlib.sha256).hexdigest()
