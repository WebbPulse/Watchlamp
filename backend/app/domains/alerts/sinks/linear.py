"""The Linear sink: incidents open Linear issues through a tenant's Linear OAuth install.

A trigger opens one issue in the tenant's chosen team, an update comments on it, and a
resolve comments and moves it to the team's completed state. Creating is idempotent on the
incident's `dedup_key`: the issue id is derived from it and the issue carries a dedup URL
attachment, so a trigger first looks the issue up by that URL and a retry never opens a
second one.

The install's access and refresh tokens are sealed at rest. A refused access token is
refreshed once and the new pair written back; a refresh Linear refuses disables the sink
until the tenant reinstalls. A rate-limited call waits for Linear's reset; a 5xx, a timeout
or an unreadable answer is retried and, past the queue's receive limit, dead-lettered.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, Final

from pydantic import Field, SecretStr, field_validator

from app.domains.alerts.linear import (
    DEFAULT_PRIORITY_MAP,
    LinearPriority,
    LinearSinkConfig,
    build_comment_request,
    build_create_issue_request,
    build_done_state_request,
    build_find_issue_request,
    build_resolve_request,
    done_state_id,
    parse_linear_query,
    parse_linear_response,
)
from app.domains.alerts.linear_client import (
    ACCESS_TOKEN_FIELD,
    REFRESH_TOKEN_FIELD,
    LinearApp,
    LinearAuthError,
    LinearHttp,
    LinearSession,
    LinearTokens,
    LinearUnavailableError,
)
from app.domains.alerts.models import AlertSeverity  # noqa: TC001
from app.domains.alerts.registry import (
    DeliveryResult,
    PermanentDeliveryError,
    RateLimitedError,
    SinkConfig,
    SinkPlugin,
    TransientDeliveryError,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from app.domains.alerts.linear import LinearError, LinearOperation, LinearOutcome
    from app.domains.alerts.registry import Delivery, Sink, SinkDependencies, SinkSecretStore

MAX_LABELS: Final = 20
LINEAR_ID: Final = re.compile(r"^[A-Za-z0-9-]{1,64}$")
DUPLICATE_MARKERS: Final = ("already exists", "duplicate")


def _linear_id(value: str) -> str:
    """Require a Linear entity id: letters, digits and hyphens, at most 64 characters.

    Args:
        value: The id.

    Returns:
        The id unchanged.

    Raises:
        ValueError: When it is not shaped like a Linear id.
    """
    if not LINEAR_ID.fullmatch(value):
        msg = "must be a Linear id"
        raise ValueError(msg)
    return value


class LinearConfig(SinkConfig):
    """Where a tenant's Linear install routes incidents.

    The install creates the sink with its tokens; the tenant then picks the team, and may
    set labels, a completed state and a priority per severity.

    Attributes:
        team_id: The Linear team issues are created in; None until the tenant picks one.
        completed_state_id: The state a resolved issue moves to; None to use the team's
            first completed state.
        label_ids: Labels applied to every created issue.
        priority_map: The Linear priority for each alert severity.
        access_token: The install's OAuth access token. Sealed at rest.
        refresh_token: The install's OAuth refresh token, when Linear issued one. Sealed at rest.
    """

    secret_fields: ClassVar[tuple[str, ...]] = (ACCESS_TOKEN_FIELD, REFRESH_TOKEN_FIELD)
    optional_secret_fields: ClassVar[tuple[str, ...]] = (REFRESH_TOKEN_FIELD,)

    team_id: str | None = None
    completed_state_id: str | None = None
    label_ids: tuple[str, ...] = Field(default=(), max_length=MAX_LABELS)
    priority_map: dict[AlertSeverity, LinearPriority] = Field(default_factory=lambda: dict(DEFAULT_PRIORITY_MAP))
    access_token: SecretStr | None = None
    refresh_token: SecretStr | None = None

    @field_validator("team_id", "completed_state_id")
    @classmethod
    def _optional_id(cls, value: str | None) -> str | None:
        """Require a set team or state to be shaped like a Linear id.

        Args:
            value: The id, or None.

        Returns:
            The id unchanged.
        """
        return value if value is None else _linear_id(value)

    @field_validator("label_ids")
    @classmethod
    def _label_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Require every label to be shaped like a Linear id.

        Args:
            value: The label ids.

        Returns:
            The ids unchanged.
        """
        return tuple(_linear_id(label) for label in value)

    def routing(self, dashboard_url: str, completed_state_id: str = "") -> LinearSinkConfig:
        """Return the routing the request builders take.

        Args:
            dashboard_url: The dashboard origin the dedup URL lives under.
            completed_state_id: The state a resolve moves the issue to, when resolving.

        Returns:
            The routing.
        """
        return LinearSinkConfig(
            team_id=self.team_id or "",
            completed_state_id=completed_state_id,
            app_base_url=dashboard_url,
            label_ids=self.label_ids,
            priority_map=dict(self.priority_map),
        )


def _raise_failure(
    outcome: LinearOutcome, error: LinearError | None, http_status: int, retry_after: int | None
) -> None:
    """Raise the delivery error a failed Linear call ends in.

    Args:
        outcome: The call's classification.
        error: Why it failed.
        http_status: The response's status code.
        retry_after: Seconds Linear asked to wait, when it said.

    Raises:
        RateLimitedError: When Linear rate limited the call.
        PermanentDeliveryError: When Linear refused the install's token or its access,
            disabling the sink, or refused the request.
        TransientDeliveryError: On any other retryable failure.
    """
    detail = f"Linear answered {http_status} ({error})"
    if error == "rate_limited":
        raise RateLimitedError(detail, retry_after=retry_after)
    if error in {"unauthenticated", "forbidden"}:
        raise PermanentDeliveryError(detail, disable_sink=True)
    if outcome == "retryable_failure":
        raise TransientDeliveryError(detail)
    raise PermanentDeliveryError(detail, disable_sink=False)


def _is_duplicate(error_message: str | None) -> bool:
    """Tell whether Linear refused a create because the entity's id already exists.

    Args:
        error_message: Linear's first error message.

    Returns:
        True when it names a duplicate.
    """
    lowered = (error_message or "").lower()
    return any(marker in lowered for marker in DUPLICATE_MARKERS)


class LinearSink:
    """Opens, comments on and completes Linear issues for incidents."""

    def __init__(
        self,
        http: LinearHttp,
        app: LinearApp,
        dashboard_url: str,
        store: SinkSecretStore | None,
        clock: Callable[[], datetime],
    ) -> None:
        """Bind the sink to Linear, the OAuth app and the token store.

        Args:
            http: Sends requests to Linear.
            app: The OAuth app, for refreshing tokens.
            dashboard_url: The dashboard origin incidents' dedup URLs live under.
            store: Writes refreshed tokens back to the sink.
            clock: The current time.
        """
        self._http = http
        self._app = app
        self._dashboard_url = dashboard_url
        self._store = store
        self._clock = clock

    def _session(self, delivery: Delivery) -> tuple[LinearSession, LinearConfig]:
        """Open a session as the delivery's install.

        Args:
            delivery: The change and the sink.

        Returns:
            The session and the sink's configuration.

        Raises:
            TransientDeliveryError: When no dashboard URL is configured.
            PermanentDeliveryError: When the install has no access token or no team is
                chosen, disabling the sink.
        """
        if not self._dashboard_url:
            msg = "no dashboard URL is configured for Linear dedup links"
            raise TransientDeliveryError(msg)
        config = delivery.config
        if not isinstance(config, LinearConfig) or config.access_token is None:
            msg = "the Linear install has no access token"
            raise PermanentDeliveryError(msg, disable_sink=True)
        if config.team_id is None:
            msg = "no Linear team is chosen for this sink"
            raise PermanentDeliveryError(msg, disable_sink=True)
        tokens = LinearTokens(
            config.access_token.get_secret_value(),
            config.refresh_token.get_secret_value() if config.refresh_token is not None else None,
        )
        session = LinearSession(
            self._http, app=self._app, sink=delivery.sink, tokens=tokens, store=self._store, clock=self._clock
        )
        return session, config

    async def _query(self, session: LinearSession, body: Mapping[str, object]) -> tuple[int, bytes, dict[str, str]]:
        """Send one document as the install, mapping session failures to delivery errors.

        Args:
            session: The install's session.
            body: The GraphQL request body.

        Returns:
            The status, body and headers of Linear's answer.

        Raises:
            TransientDeliveryError: When Linear cannot be reached or the token refresh may
                succeed later.
            PermanentDeliveryError: When the install's tokens are revoked, disabling the sink.
        """
        try:
            reply = await session.query(body)
        except LinearUnavailableError as error:
            raise TransientDeliveryError(error.detail, retry_after=error.retry_after) from error
        except LinearAuthError as error:
            raise PermanentDeliveryError(error.detail, disable_sink=True) from error
        return reply.status_code, reply.content, dict(reply.headers)

    async def _call(self, session: LinearSession, operation: LinearOperation, body: Mapping[str, object]) -> str | None:
        """Send one issue document and return the issue it touched, raising for a failure.

        Comment ids are derived from the change, so Linear refusing a comment as a duplicate
        means an earlier attempt already posted it, which counts as success.

        Args:
            session: The install's session.
            operation: Which document it is.
            body: The GraphQL request body.

        Returns:
            The issue's id, or None when a lookup found nothing or a comment was already posted.
        """
        status, content, headers = await self._query(session, body)
        result = parse_linear_response(operation, status, content, headers, self._clock())
        if result.outcome == "success":
            return result.issue_id
        if operation == "comment" and _is_duplicate(result.error_message):
            return None
        _raise_failure(result.outcome, result.error, result.http_status, result.retry_after)
        return None

    async def _find(self, session: LinearSession, delivery: Delivery, config: LinearConfig) -> str | None:
        """Look the incident's issue up by its dedup URL.

        Args:
            session: The install's session.
            delivery: The change and the sink.
            config: The sink's configuration.

        Returns:
            The issue's id, or None when the incident has no issue.
        """
        request = build_find_issue_request(delivery.event, config.routing(self._dashboard_url))
        return await self._call(session, "find_issue", request)

    async def _issue_id(self, session: LinearSession, delivery: Delivery, config: LinearConfig) -> str | None:
        """Return the incident's issue: the id its trigger recorded, else a dedup URL lookup.

        Args:
            session: The install's session.
            delivery: The change and the sink.
            config: The sink's configuration.

        Returns:
            The issue's id, or None when the incident has no issue.
        """
        if delivery.external_id is not None:
            return delivery.external_id
        return await self._find(session, delivery, config)

    async def trigger(self, delivery: Delivery) -> DeliveryResult:
        """Open the incident's Linear issue, or find the one a lost earlier attempt opened.

        Args:
            delivery: The opening and the sink.

        Returns:
            Delivered, carrying the issue's id.

        Raises:
            PermanentDeliveryError: When Linear refuses the issue and no issue exists for it.
        """
        session, config = self._session(delivery)
        existing = await self._find(session, delivery, config)
        if existing is not None:
            return DeliveryResult(status="delivered", external_id=existing)
        request = build_create_issue_request(delivery.event, config.routing(self._dashboard_url))
        status, content, headers = await self._query(session, request)
        result = parse_linear_response("create_issue", status, content, headers, self._clock())
        if result.outcome == "success" and result.issue_id is not None:
            return DeliveryResult(status="delivered", external_id=result.issue_id)
        if result.outcome == "permanent_failure" and result.error in {"invalid_input", "rejected"}:
            existing = await self._find(session, delivery, config)
            if existing is not None:
                return DeliveryResult(status="delivered", external_id=existing)
        _raise_failure(result.outcome, result.error, result.http_status, result.retry_after)
        msg = "Linear did not return the created issue"
        raise TransientDeliveryError(msg)

    async def update(self, delivery: Delivery) -> DeliveryResult:
        """Post a change to an open incident as a comment on its issue.

        Args:
            delivery: The change and the sink.

        Returns:
            Delivered, or skipped when the incident has no issue.
        """
        session, config = self._session(delivery)
        issue_id = await self._issue_id(session, delivery, config)
        if issue_id is None:
            return DeliveryResult(status="skipped", detail="Linear holds no issue for this incident")
        await self._call(session, "comment", build_comment_request(delivery.event, issue_id))
        return DeliveryResult(status="delivered", external_id=issue_id)

    async def _done_state(self, session: LinearSession, config: LinearConfig) -> str:
        """Return the state a resolved issue moves to: the configured one, else the team's.

        Args:
            session: The install's session.
            config: The sink's configuration.

        Returns:
            The state's id.

        Raises:
            PermanentDeliveryError: When the team has no completed state.
            TransientDeliveryError: When Linear's answer cannot be read.
        """
        if config.completed_state_id is not None:
            return config.completed_state_id
        status, content, headers = await self._query(session, build_done_state_request(config.team_id or ""))
        result = parse_linear_query(status, content, headers, self._clock())
        if result.outcome != "success" or result.data is None:
            _raise_failure(result.outcome, result.error, result.http_status, result.retry_after)
            msg = "Linear answered no data"
            raise TransientDeliveryError(msg)
        try:
            state_id = done_state_id(result.data)
        except ValueError as error:
            msg = "Linear's workflow states could not be read"
            raise TransientDeliveryError(msg) from error
        if state_id is None:
            msg = "the Linear team has no completed state"
            raise PermanentDeliveryError(msg, disable_sink=False)
        return state_id

    async def resolve(self, delivery: Delivery) -> DeliveryResult:
        """Comment on the resolution and move the incident's issue to the done state.

        Args:
            delivery: The resolution and the sink.

        Returns:
            Delivered, or skipped when the incident has no issue.
        """
        session, config = self._session(delivery)
        issue_id = await self._issue_id(session, delivery, config)
        if issue_id is None:
            return DeliveryResult(status="skipped", detail="Linear holds no issue for this incident")
        state_id = await self._done_state(session, config)
        request = build_resolve_request(delivery.event, issue_id, config.routing(self._dashboard_url, state_id))
        await self._call(session, "resolve", request)
        return DeliveryResult(status="delivered", external_id=issue_id)


def _build(dependencies: SinkDependencies) -> Sink:
    """Build the Linear sink from the shared dependencies.

    Args:
        dependencies: The OAuth app, the dashboard URL, the token store, the transport and
            the clock.

    Returns:
        The sink.
    """
    return LinearSink(
        LinearHttp(dependencies.http_transport),
        LinearApp(dependencies.linear_client_id, dependencies.linear_client_secret),
        dependencies.dashboard_url,
        dependencies.sink_secrets,
        dependencies.clock,
    )


SINK: Final = SinkPlugin(type="linear", config_model=LinearConfig, build=_build, keeps_alerts_open=True)
