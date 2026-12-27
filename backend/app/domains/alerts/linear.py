"""The Linear sink's GraphQL documents, response classification and OAuth (actor=app) helpers.

Everything here is pure: it builds request bodies and reads response bodies, and the HTTP layer
that sends them lives elsewhere.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Literal, TypedDict
from urllib.parse import quote, urlencode

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.domains.alerts.standupless import parse_retry_after
from app.domains.alerts.timestamps import rfc3339_utc

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.domains.alerts.models import AlertEvent, AlertSeverity

LINEAR_GRAPHQL_URL = "https://api.linear.app/graphql"
LINEAR_AUTHORIZE_URL = "https://linear.app/oauth/authorize"
LINEAR_OAUTH_GRANT_URL = "https://api.linear.app/oauth/token"

TITLE_MAX_LENGTH = 255
TRUNCATION_MARKER = "…"
DEFAULT_STATE_MAX_AGE_SECONDS = 600
DEFAULT_SCOPES: tuple[str, ...] = ("read", "write")

LinearPriority = Literal[0, 1, 2, 3, 4]
LinearOperation = Literal["create_issue", "find_issue", "comment", "resolve"]
LinearOutcome = Literal["success", "permanent_failure", "retryable_failure"]
LinearError = Literal[
    "unauthenticated",
    "forbidden",
    "rate_limited",
    "server_error",
    "invalid_input",
    "rejected",
    "malformed_response",
    "unexpected_status",
]
StateVerificationResult = Literal["valid", "malformed", "signature_mismatch", "expired"]
TokenOutcome = Literal["success", "permanent_failure", "retryable_failure"]
TokenError = Literal["invalid_grant", "invalid_client", "rejected", "server_error", "malformed_response"]

DEFAULT_PRIORITY_MAP: Mapping[AlertSeverity, LinearPriority] = {
    "critical": 1,
    "error": 2,
    "warning": 3,
    "info": 4,
}

_RATE_LIMIT_RESET_HEADERS = ("X-RateLimit-Requests-Reset", "X-RateLimit-Complexity-Reset")
_RETRYABLE_CODES = frozenset({"RATELIMITED", "INTERNAL_SERVER_ERROR", "INTERNAL_ERROR"})
_AUTH_CODES = frozenset({"AUTHENTICATION_ERROR", "UNAUTHENTICATED"})
_FORBIDDEN_CODES = frozenset({"FORBIDDEN"})
_INPUT_CODES = frozenset({"INVALID_INPUT", "INPUT_ERROR", "BAD_USER_INPUT", "GRAPHQL_VALIDATION_FAILED"})
_MARKDOWN_SPECIALS = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~])")

CREATE_ISSUE_DOCUMENT = """\
mutation WatchlampCreateIssue($issue: IssueCreateInput!, $attachment: AttachmentCreateInput!) {
  issueCreate(input: $issue) { success issue { id identifier url } }
  attachmentCreate(input: $attachment) { success }
}"""

FIND_ISSUE_DOCUMENT = """\
query WatchlampFindIssue($url: String!) {
  attachmentsForURL(url: $url) { nodes { issue { id identifier url } } }
}"""

COMMENT_DOCUMENT = """\
mutation WatchlampComment($comment: CommentCreateInput!) {
  commentCreate(input: $comment) { success comment { id issue { id identifier url } } }
}"""

RESOLVE_DOCUMENT = """\
mutation WatchlampResolveIssue($issueId: String!, $comment: CommentCreateInput!, $update: IssueUpdateInput!) {
  commentCreate(input: $comment) { success }
  issueUpdate(id: $issueId, input: $update) { success issue { id identifier url } }
}"""

DONE_STATE_DOCUMENT = """\
query WatchlampDoneState($teamId: String!) {
  team(id: $teamId) { states(filter: { type: { eq: "completed" } }) { nodes { id name position } } }
}"""

TEAMS_DOCUMENT = """\
query WatchlampTeams {
  teams(first: 250) { nodes { id key name } }
}"""


@dataclass(frozen=True)
class LinearSinkConfig:
    """A tenant's Linear routing, chosen when it installs the app.

    Attributes:
        team_id: The Linear team issues are created in.
        completed_state_id: The team's workflow state an issue moves to on resolve.
        app_base_url: The Watchlamp dashboard origin, for the dedup attachment URL.
        label_ids: Labels applied to every created issue.
        priority_map: The Linear priority for each alert severity.
    """

    team_id: str
    completed_state_id: str
    app_base_url: str
    label_ids: tuple[str, ...] = ()
    priority_map: Mapping[AlertSeverity, LinearPriority] = field(default_factory=lambda: dict(DEFAULT_PRIORITY_MAP))


class IssueCreateInput(TypedDict):
    """Linear's `IssueCreateInput`, as far as the sink fills it."""

    id: str
    teamId: str
    title: str
    description: str
    priority: LinearPriority
    labelIds: list[str]


class AttachmentCreateInput(TypedDict):
    """Linear's `AttachmentCreateInput`, carrying the dedup URL."""

    issueId: str
    url: str
    title: str
    subtitle: str


class CommentCreateInput(TypedDict):
    """Linear's `CommentCreateInput`."""

    id: str
    issueId: str
    body: str


class IssueUpdateInput(TypedDict):
    """Linear's `IssueUpdateInput`, as far as resolving needs it."""

    stateId: str


class CreateIssueVariables(TypedDict):
    """The variables of the create-issue mutation."""

    issue: IssueCreateInput
    attachment: AttachmentCreateInput


class FindIssueVariables(TypedDict):
    """The variables of the find-issue-by-dedup-URL query."""

    url: str


class CommentVariables(TypedDict):
    """The variables of the comment mutation."""

    comment: CommentCreateInput


class ResolveVariables(TypedDict):
    """The variables of the resolve mutation."""

    issueId: str
    comment: CommentCreateInput
    update: IssueUpdateInput


class CreateIssueRequest(TypedDict):
    """The JSON body that creates an issue and attaches its dedup URL in one round trip."""

    query: str
    operationName: Literal["WatchlampCreateIssue"]
    variables: CreateIssueVariables


class FindIssueRequest(TypedDict):
    """The JSON body that looks up an incident's existing issue by its dedup URL."""

    query: str
    operationName: Literal["WatchlampFindIssue"]
    variables: FindIssueVariables


class CommentRequest(TypedDict):
    """The JSON body that comments on an incident's issue."""

    query: str
    operationName: Literal["WatchlampComment"]
    variables: CommentVariables


class ResolveRequest(TypedDict):
    """The JSON body that comments on an issue and moves it to the completed state."""

    query: str
    operationName: Literal["WatchlampResolveIssue"]
    variables: ResolveVariables


class DoneStateVariables(TypedDict):
    """The variables of the team done-state query."""

    teamId: str


class DoneStateRequest(TypedDict):
    """The JSON body that lists a team's completed workflow states."""

    query: str
    operationName: Literal["WatchlampDoneState"]
    variables: DoneStateVariables


class TeamsRequest(TypedDict):
    """The JSON body that lists the teams the installed app can see."""

    query: str
    operationName: Literal["WatchlampTeams"]
    variables: dict[str, str]


class LinearDeliveryResult(BaseModel):
    """A classified Linear GraphQL response.

    Attributes:
        outcome: Whether the call landed, must never be retried, or may be retried.
        http_status: The response's status code.
        error: Why the call failed, or None on success.
        error_message: Linear's first error message, when it gave one.
        issue_id: The issue's UUID on success; None when a lookup found nothing.
        issue_identifier: The issue's human key, such as `ENG-123`.
        issue_url: The issue's URL in Linear.
        retry_after: Seconds to wait before retrying, when the response said.
    """

    model_config = ConfigDict(frozen=True)

    outcome: LinearOutcome
    http_status: int
    error: LinearError | None = None
    error_message: str | None = None
    issue_id: str | None = None
    issue_identifier: str | None = None
    issue_url: str | None = None
    retry_after: int | None = None


class _Issue(BaseModel):
    """The issue fields every document selects."""

    id: str
    identifier: str
    url: str


class _MutationPayload(BaseModel):
    """A mutation's `success` flag and the issue it touched, when selected."""

    success: bool
    issue: _Issue | None = None


class _CommentNode(BaseModel):
    """A created comment and its issue."""

    id: str
    issue: _Issue


class _CommentPayload(BaseModel):
    """The `commentCreate` payload when the comment and its issue are selected."""

    success: bool
    comment: _CommentNode | None = None


class _AttachmentNode(BaseModel):
    """One attachment from `attachmentsForURL`."""

    issue: _Issue


class _AttachmentConnection(BaseModel):
    """The `attachmentsForURL` connection."""

    nodes: list[_AttachmentNode]


class _ErrorExtensions(BaseModel):
    """The parts of a GraphQL error's `extensions` that classify it."""

    code: str | None = None
    type: str | None = None


class _GraphQLError(BaseModel):
    """One entry of a GraphQL `errors` array."""

    message: str = ""
    extensions: _ErrorExtensions = Field(default_factory=_ErrorExtensions)


class _GraphQLEnvelope(BaseModel):
    """A GraphQL response's top-level `data` and `errors`."""

    data: dict[str, object] | None = None
    errors: list[_GraphQLError] = Field(default_factory=list)


def stable_uuid(*parts: str) -> str:
    """Derive a UUID in version 4 format deterministically from its parts.

    Linear accepts a client-chosen id on create only in UUID v4 format, so a SHA-256 of the parts
    is stamped with the v4 version and variant bits: retries of one event always carry one id.

    Args:
        *parts: The values that identify the entity, such as org id and dedup key.

    Returns:
        The canonical lowercase UUID string.
    """
    digest = hashlib.sha256("\x1f".join(parts).encode()).digest()
    return str(uuid.UUID(bytes=digest[:16], version=4))


def issue_id_for(event: AlertEvent) -> str:
    """The deterministic Linear issue id for an incident.

    Args:
        event: Any event of the incident.

    Returns:
        The same UUID for every event that shares an org and dedup key.
    """
    return stable_uuid("issue", event.org_id, event.dedup_key)


def comment_id_for(event: AlertEvent) -> str:
    """The deterministic Linear comment id for one incident state change.

    Args:
        event: The acknowledge or resolve event.

    Returns:
        A UUID that a retry of the same event repeats and a later event does not.
    """
    return stable_uuid("comment", event.org_id, event.dedup_key, event.action, rfc3339_utc(event.occurred_at))


def dedup_url(event: AlertEvent, app_base_url: str) -> str:
    """The attachment URL that marks a Linear issue as belonging to an incident.

    Args:
        event: Any event of the incident.
        app_base_url: The Watchlamp dashboard origin.

    Returns:
        A stable URL under the dashboard, unique to the org and dedup key.
    """
    base = app_base_url.rstrip("/")
    return f"{base}/orgs/{quote(event.org_id, safe='')}/incidents/{quote(event.dedup_key, safe='')}"


def truncate_title(summary: str) -> str:
    """Shorten a summary to a Linear issue title, marking the cut.

    Args:
        summary: The full summary.

    Returns:
        The summary when it fits in 255 characters, otherwise its first 254 and an ellipsis.
    """
    flattened = " ".join(summary.split())
    if len(flattened) <= TITLE_MAX_LENGTH:
        return flattened
    return flattened[: TITLE_MAX_LENGTH - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER


def escape_markdown(text: str) -> str:
    """Escape Markdown syntax in untrusted text so it renders literally.

    Args:
        text: The text to escape.

    Returns:
        The text with Markdown special characters backslash-escaped and newlines flattened.
    """
    return _MARKDOWN_SPECIALS.sub(r"\\\1", " ".join(text.split()))


def build_issue_description(event: AlertEvent) -> str:
    """Render an incident as the Markdown body of its Linear issue.

    Args:
        event: The trigger event.

    Returns:
        The Markdown description, ending with the incident's dedup key.
    """
    lines = [
        escape_markdown(event.summary),
        "",
        f"- **Severity:** {event.severity}",
        f"- **Monitor:** `{event.monitor_id}`",
        f"- **Source:** {escape_markdown(event.source)}",
        f"- **Triggered at:** {rfc3339_utc(event.occurred_at)}",
    ]
    if event.links:
        lines += ["", "**Links**", ""]
        lines += [f"- [{escape_markdown(link.text or link.href)}](<{link.href}>)" for link in event.links]
    if event.custom_details:
        lines += ["", "**Details**", ""]
        lines += [
            f"- **{escape_markdown(key)}:** {escape_markdown(str(value))}"
            for key, value in sorted(event.custom_details.items())
        ]
    lines += ["", "---", f"Watchlamp incident `{event.dedup_key}`"]
    return "\n".join(lines)


def build_comment_body(event: AlertEvent) -> str:
    """Render an incident state change as a Linear comment.

    Args:
        event: The acknowledge or resolve event.

    Returns:
        The Markdown comment.
    """
    verb = {"trigger": "Triggered", "acknowledge": "Acknowledged", "resolve": "Resolved"}[event.action]
    return f"**{verb}** at {rfc3339_utc(event.occurred_at)}: {escape_markdown(event.summary)}"


def build_create_issue_request(event: AlertEvent, config: LinearSinkConfig) -> CreateIssueRequest:
    """Build the mutation that opens an incident's Linear issue.

    The issue id is derived from the dedup key and the dedup URL is attached in the same
    document, so a retry either finds the issue by URL or is refused as a duplicate id.

    Args:
        event: The trigger event.
        config: The tenant's Linear routing.

    Returns:
        The GraphQL request body.
    """
    issue_id = issue_id_for(event)
    return CreateIssueRequest(
        query=CREATE_ISSUE_DOCUMENT,
        operationName="WatchlampCreateIssue",
        variables=CreateIssueVariables(
            issue=IssueCreateInput(
                id=issue_id,
                teamId=config.team_id,
                title=truncate_title(event.summary),
                description=build_issue_description(event),
                priority=config.priority_map.get(event.severity, 0),
                labelIds=list(config.label_ids),
            ),
            attachment=AttachmentCreateInput(
                issueId=issue_id,
                url=dedup_url(event, config.app_base_url),
                title="Watchlamp incident",
                subtitle=event.dedup_key,
            ),
        ),
    )


def build_find_issue_request(event: AlertEvent, config: LinearSinkConfig) -> FindIssueRequest:
    """Build the query that finds an incident's existing issue by its dedup URL.

    Args:
        event: Any event of the incident.
        config: The tenant's Linear routing.

    Returns:
        The GraphQL request body.
    """
    return FindIssueRequest(
        query=FIND_ISSUE_DOCUMENT,
        operationName="WatchlampFindIssue",
        variables=FindIssueVariables(url=dedup_url(event, config.app_base_url)),
    )


def build_comment_request(event: AlertEvent, issue_id: str) -> CommentRequest:
    """Build the mutation that posts an incident update as a comment.

    Args:
        event: The acknowledge event, or any update that does not close the issue.
        issue_id: The incident's Linear issue id.

    Returns:
        The GraphQL request body.
    """
    return CommentRequest(
        query=COMMENT_DOCUMENT,
        operationName="WatchlampComment",
        variables=CommentVariables(
            comment=CommentCreateInput(id=comment_id_for(event), issueId=issue_id, body=build_comment_body(event))
        ),
    )


def build_resolve_request(event: AlertEvent, issue_id: str, config: LinearSinkConfig) -> ResolveRequest:
    """Build the mutation that comments on the resolution and completes the issue.

    Args:
        event: The resolve event.
        issue_id: The incident's Linear issue id.
        config: The tenant's Linear routing.

    Returns:
        The GraphQL request body.
    """
    return ResolveRequest(
        query=RESOLVE_DOCUMENT,
        operationName="WatchlampResolveIssue",
        variables=ResolveVariables(
            issueId=issue_id,
            comment=CommentCreateInput(id=comment_id_for(event), issueId=issue_id, body=build_comment_body(event)),
            update=IssueUpdateInput(stateId=config.completed_state_id),
        ),
    )


def _header(headers: Mapping[str, str], name: str) -> str | None:
    """Look up a header by name, ignoring case.

    Args:
        headers: The response headers.
        name: The header to find.

    Returns:
        The header's value, or None when absent.
    """
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def linear_retry_after(headers: Mapping[str, str], now: datetime) -> int | None:
    """Read how long Linear asked the caller to back off.

    Retry-After wins; otherwise the later of Linear's request and complexity reset headers,
    which are Unix times in milliseconds.

    Args:
        headers: The response headers, matched case-insensitively.
        now: The current time.

    Returns:
        The non-negative delay in seconds, or None when no header says.
    """
    retry_after = parse_retry_after(_header(headers, "Retry-After"), now)
    if retry_after is not None:
        return retry_after
    resets = [
        int(value.strip())
        for name in _RATE_LIMIT_RESET_HEADERS
        if (value := _header(headers, name)) is not None and value.strip().isdigit()
    ]
    if not resets:
        return None
    return max(0, math.ceil((max(resets) - now.timestamp() * 1000) / 1000))


def _error_codes(errors: Sequence[_GraphQLError]) -> set[str]:
    """Collect the normalised codes and types of a response's GraphQL errors.

    Args:
        errors: The GraphQL errors.

    Returns:
        Upper-case codes, with spaces in types turned into underscores.
    """
    codes: set[str] = set()
    for error in errors:
        for value in (error.extensions.code, error.extensions.type):
            if value:
                codes.add(value.strip().upper().replace(" ", "_"))
    return codes


def _classify_errors(http_status: int, errors: Sequence[_GraphQLError]) -> tuple[LinearOutcome, LinearError]:
    """Classify a failed response by its status code and GraphQL error codes.

    Args:
        http_status: The response's status code.
        errors: The GraphQL errors, possibly empty.

    Returns:
        Whether the failure may be retried, and why it failed.
    """
    codes = _error_codes(errors)
    rules: tuple[tuple[bool, tuple[LinearOutcome, LinearError]], ...] = (
        (http_status == HTTPStatus.TOO_MANY_REQUESTS or "RATELIMITED" in codes, ("retryable_failure", "rate_limited")),
        (http_status == HTTPStatus.UNAUTHORIZED or bool(codes & _AUTH_CODES), ("permanent_failure", "unauthenticated")),
        (http_status == HTTPStatus.FORBIDDEN or bool(codes & _FORBIDDEN_CODES), ("permanent_failure", "forbidden")),
        (
            http_status == HTTPStatus.REQUEST_TIMEOUT
            or http_status >= HTTPStatus.INTERNAL_SERVER_ERROR
            or bool(codes & _RETRYABLE_CODES),
            ("retryable_failure", "server_error"),
        ),
        (bool(codes & _INPUT_CODES), ("permanent_failure", "invalid_input")),
        (bool(errors) or http_status >= HTTPStatus.BAD_REQUEST, ("permanent_failure", "rejected")),
    )
    return next((result for matched, result in rules if matched), ("retryable_failure", "unexpected_status"))


def _issue_from_data(operation: LinearOperation, data: Mapping[str, object]) -> _Issue | None:
    """Pull the issue an operation succeeded on out of the response's `data`.

    Args:
        operation: Which document the response answers.
        data: The response's `data` object.

    Returns:
        The issue, or None when the operation did not succeed or a lookup found nothing.

    Raises:
        ValidationError: If the selected fields are not shaped as the document asked.
    """
    if operation == "find_issue":
        connection = _AttachmentConnection.model_validate(data.get("attachmentsForURL"))
        return connection.nodes[0].issue if connection.nodes else None
    if operation == "comment":
        comment = _CommentPayload.model_validate(data.get("commentCreate"))
        return comment.comment.issue if comment.success and comment.comment else None
    field_name = "issueCreate" if operation == "create_issue" else "issueUpdate"
    payload = _MutationPayload.model_validate(data.get(field_name))
    return payload.issue if payload.success else None


def _failure(
    http_status: int,
    errors: Sequence[_GraphQLError],
    headers: Mapping[str, str],
    now: datetime,
) -> LinearDeliveryResult:
    """Build the result for a response that did not succeed.

    Args:
        http_status: The response's status code.
        errors: The GraphQL errors, possibly empty.
        headers: The response headers.
        now: The current time.

    Returns:
        The classified failure.
    """
    outcome, error = _classify_errors(http_status, errors)
    return LinearDeliveryResult(
        outcome=outcome,
        http_status=http_status,
        error=error,
        error_message=errors[0].message if errors else None,
        retry_after=linear_retry_after(headers, now) if error == "rate_limited" else None,
    )


def _read_data(
    operation: LinearOperation,
    http_status: int,
    envelope: _GraphQLEnvelope,
    headers: Mapping[str, str],
    now: datetime,
) -> LinearDeliveryResult:
    """Turn a 200 response's `data` into a success, or classify why it is not one.

    Args:
        operation: Which document the response answers.
        http_status: The response's status code.
        envelope: The parsed response, whose `data` is present.
        headers: The response headers.
        now: The current time.

    Returns:
        The classified result.
    """
    try:
        issue = _issue_from_data(operation, envelope.data or {})
    except ValidationError:
        if envelope.errors:
            return _failure(http_status, envelope.errors, headers, now)
        return LinearDeliveryResult(outcome="retryable_failure", http_status=http_status, error="malformed_response")
    if issue is None and operation != "find_issue":
        return _failure(http_status, envelope.errors, headers, now)
    return LinearDeliveryResult(
        outcome="success",
        http_status=http_status,
        issue_id=issue.id if issue else None,
        issue_identifier=issue.identifier if issue else None,
        issue_url=issue.url if issue else None,
    )


def parse_linear_response(
    operation: LinearOperation,
    http_status: int,
    body: bytes,
    headers: Mapping[str, str],
    now: datetime | None = None,
) -> LinearDeliveryResult:
    """Classify a Linear GraphQL response as success, permanent failure or retryable failure.

    The primary field decides success even when a secondary one errored: an issue whose dedup
    attachment failed still exists, and its deterministic id keeps a retry from duplicating it.

    Args:
        operation: Which document the response answers.
        http_status: The response's status code.
        body: The raw response body.
        headers: The response headers, matched case-insensitively.
        now: The current time for Retry-After and rate-limit resets; defaults to now in UTC.

    Returns:
        The classified result. A successful lookup that found nothing has no issue id.
    """
    moment = now or datetime.now(UTC)
    try:
        envelope = _GraphQLEnvelope.model_validate(json.loads(body))
    except (ValueError, ValidationError):
        if HTTPStatus.OK <= http_status < HTTPStatus.MULTIPLE_CHOICES:
            return LinearDeliveryResult(
                outcome="retryable_failure", http_status=http_status, error="malformed_response"
            )
        return _failure(http_status, [], headers, moment)
    if http_status != HTTPStatus.OK or envelope.data is None:
        return _failure(http_status, envelope.errors, headers, moment)
    return _read_data(operation, http_status, envelope, headers, moment)


class LinearQueryResult(BaseModel):
    """A classified Linear GraphQL response to a query, carrying its `data` on success.

    Attributes:
        outcome: Whether the call landed, must never be retried, or may be retried.
        http_status: The response's status code.
        error: Why the call failed, or None on success.
        error_message: Linear's first error message, when it gave one.
        retry_after: Seconds to wait before retrying, when the response said.
        data: The response's `data` object on success.
    """

    model_config = ConfigDict(frozen=True)

    outcome: LinearOutcome
    http_status: int
    error: LinearError | None = None
    error_message: str | None = None
    retry_after: int | None = None
    data: dict[str, object] | None = None


def parse_linear_query(
    http_status: int,
    body: bytes,
    headers: Mapping[str, str],
    now: datetime | None = None,
) -> LinearQueryResult:
    """Classify a Linear GraphQL response to a query, keeping its `data` when it succeeded.

    Args:
        http_status: The response's status code.
        body: The raw response body.
        headers: The response headers, matched case-insensitively.
        now: The current time for Retry-After and rate-limit resets; defaults to now in UTC.

    Returns:
        The classified result; a 200 with `data` and no errors is a success.
    """
    moment = now or datetime.now(UTC)
    try:
        envelope = _GraphQLEnvelope.model_validate(json.loads(body))
    except (ValueError, ValidationError):
        if HTTPStatus.OK <= http_status < HTTPStatus.MULTIPLE_CHOICES:
            return LinearQueryResult(outcome="retryable_failure", http_status=http_status, error="malformed_response")
        envelope = _GraphQLEnvelope()
    if http_status != HTTPStatus.OK or envelope.data is None or envelope.errors:
        failure = _failure(http_status, envelope.errors, headers, moment)
        return LinearQueryResult(
            outcome=failure.outcome,
            http_status=http_status,
            error=failure.error,
            error_message=failure.error_message,
            retry_after=failure.retry_after,
        )
    return LinearQueryResult(outcome="success", http_status=http_status, data=envelope.data)


def build_done_state_request(team_id: str) -> DoneStateRequest:
    """Build the query that lists a team's completed workflow states.

    Args:
        team_id: The Linear team.

    Returns:
        The GraphQL request body.
    """
    return DoneStateRequest(
        query=DONE_STATE_DOCUMENT,
        operationName="WatchlampDoneState",
        variables=DoneStateVariables(teamId=team_id),
    )


def build_teams_request() -> TeamsRequest:
    """Build the query that lists the teams the installed app can see.

    Returns:
        The GraphQL request body.
    """
    return TeamsRequest(query=TEAMS_DOCUMENT, operationName="WatchlampTeams", variables={})


class _WorkflowState(BaseModel):
    """One workflow state of a team."""

    id: str
    position: float


class _StateConnection(BaseModel):
    """A team's workflow states."""

    nodes: list[_WorkflowState]


class _TeamStates(BaseModel):
    """A team and the workflow states the query selected."""

    states: _StateConnection


class LinearTeam(BaseModel):
    """A Linear team the installed app can create issues in.

    Attributes:
        id: The team's UUID, the `team_id` a Linear sink routes to.
        key: The team's short key, such as `ENG`.
        name: The team's name.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    key: str
    name: str


class _TeamConnection(BaseModel):
    """The `teams` connection."""

    nodes: list[LinearTeam]


def done_state_id(data: Mapping[str, object]) -> str | None:
    """Pick the team's first completed workflow state from a done-state query's `data`.

    A team may have several completed states; the one first in the team's workflow order is
    the one Linear itself treats as Done.

    Args:
        data: The `data` of a `WatchlampDoneState` response.

    Returns:
        The state's id, or None when the team is gone or has no completed state.

    Raises:
        ValidationError: If the data is not shaped as the document asked.
    """
    if data.get("team") is None:
        return None
    states = _TeamStates.model_validate(data.get("team")).states.nodes
    if not states:
        return None
    return min(states, key=lambda state: state.position).id


def teams_from(data: Mapping[str, object]) -> tuple[LinearTeam, ...]:
    """Read the teams out of a teams query's `data`.

    Args:
        data: The `data` of a `WatchlampTeams` response.

    Returns:
        The teams, ordered by key.

    Raises:
        ValidationError: If the data is not shaped as the document asked.
    """
    teams = _TeamConnection.model_validate(data.get("teams")).nodes
    return tuple(sorted(teams, key=lambda team: team.key))


@dataclass(frozen=True)
class OAuthStateClaims:
    """What a signed OAuth `state` vouches for.

    Attributes:
        org_id: The Watchlamp org that started the install.
        nonce: A random value that makes every state unique.
        issued_at: The Unix time the state was issued.
    """

    org_id: str
    nonce: str
    issued_at: int


@dataclass(frozen=True)
class StateVerification:
    """The result of checking an OAuth `state` returned on the callback.

    Attributes:
        result: `valid`, or why the state was rejected.
        claims: The verified claims when valid, otherwise None.
    """

    result: StateVerificationResult
    claims: OAuthStateClaims | None = None


class _StatePayload(BaseModel):
    """The signed part of an OAuth state."""

    model_config = ConfigDict(extra="forbid")

    org_id: str = Field(min_length=1)
    nonce: str = Field(min_length=1)
    issued_at: int = Field(ge=0)


def _b64url_encode(raw: bytes) -> str:
    """Encode bytes as unpadded URL-safe base64.

    Args:
        raw: The bytes to encode.

    Returns:
        The encoded text.
    """
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64url_decode(text: str) -> bytes:
    """Decode unpadded URL-safe base64.

    Args:
        text: The encoded text.

    Returns:
        The decoded bytes.

    Raises:
        ValueError: If the text is not valid URL-safe base64.
    """
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error as error:
        message = "invalid base64url"
        raise ValueError(message) from error


def _sign_state(secret: str, encoded_payload: str) -> str:
    """Compute the URL-safe HMAC-SHA256 tag over an encoded state payload.

    Args:
        secret: The state signing secret.
        encoded_payload: The base64url payload.

    Returns:
        The base64url signature.
    """
    return _b64url_encode(hmac.new(secret.encode(), encoded_payload.encode(), hashlib.sha256).digest())


def issue_install_state(secret: str, org_id: str, now: int, nonce: str | None = None) -> str:
    """Issue an HMAC-signed OAuth `state` binding the install to an org.

    Args:
        secret: The state signing secret.
        org_id: The org starting the install.
        now: The current Unix time.
        nonce: The nonce to embed; a fresh random one when None.

    Returns:
        `<base64url payload>.<base64url signature>`.
    """
    payload = _StatePayload(org_id=org_id, nonce=nonce or secrets.token_urlsafe(16), issued_at=now)
    encoded = _b64url_encode(payload.model_dump_json().encode())
    return f"{encoded}.{_sign_state(secret, encoded)}"


def verify_install_state(
    state: str,
    secret: str,
    now: int,
    max_age: int = DEFAULT_STATE_MAX_AGE_SECONDS,
) -> StateVerification:
    """Check an OAuth `state` from the callback against the signing secret and its age.

    Args:
        state: The `state` query parameter Linear redirected back with.
        secret: The state signing secret.
        now: The current Unix time.
        max_age: How many seconds a state stays valid after issue.

    Returns:
        `valid` with the claims, or why the state was rejected.
    """
    encoded, separator, signature = state.partition(".")
    if not separator or not encoded or not signature:
        return StateVerification(result="malformed")
    if not hmac.compare_digest(_sign_state(secret, encoded), signature):
        return StateVerification(result="signature_mismatch")
    try:
        payload = _StatePayload.model_validate_json(_b64url_decode(encoded))
    except (ValueError, ValidationError):
        return StateVerification(result="malformed")
    if now - payload.issued_at > max_age or payload.issued_at > now + DEFAULT_STATE_MAX_AGE_SECONDS:
        return StateVerification(result="expired")
    return StateVerification(
        result="valid",
        claims=OAuthStateClaims(org_id=payload.org_id, nonce=payload.nonce, issued_at=payload.issued_at),
    )


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    scopes: Sequence[str] = DEFAULT_SCOPES,
) -> str:
    """Build the Linear consent URL that installs the app as itself (`actor=app`).

    Args:
        client_id: The Linear OAuth app's client id.
        redirect_uri: The registered callback URL.
        state: A signed state from `issue_install_state`.
        scopes: The scopes to request.

    Returns:
        The URL to redirect the installing user to.

    Raises:
        ValueError: If no scope is requested.
    """
    if not scopes:
        message = "at least one scope is required"
        raise ValueError(message)
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": ",".join(scopes),
            "state": state,
            "actor": "app",
        }
    )
    return f"{LINEAR_AUTHORIZE_URL}?{query}"


class TokenRequest(TypedDict):
    """A form-encoded POST to Linear's token endpoint."""

    url: str
    headers: dict[str, str]
    body: bytes


def _token_request(form: Mapping[str, str]) -> TokenRequest:
    """Encode a token endpoint form.

    Args:
        form: The form fields.

    Returns:
        The request to send.
    """
    return TokenRequest(
        url=LINEAR_OAUTH_GRANT_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        body=urlencode(form).encode(),
    )


def build_token_exchange_request(code: str, redirect_uri: str, client_id: str, client_secret: str) -> TokenRequest:
    """Build the request that trades an authorization code for tokens.

    Args:
        code: The `code` Linear redirected back with.
        redirect_uri: The same callback URL the authorize request used.
        client_id: The Linear OAuth app's client id.
        client_secret: The Linear OAuth app's client secret.

    Returns:
        The request to send.
    """
    return _token_request(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        }
    )


def build_token_refresh_request(refresh_token: str, client_id: str, client_secret: str) -> TokenRequest:
    """Build the request that trades a refresh token for a new access token.

    Args:
        refresh_token: The install's current refresh token.
        client_id: The Linear OAuth app's client id.
        client_secret: The Linear OAuth app's client secret.

    Returns:
        The request to send.
    """
    return _token_request(
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "client_secret": client_secret,
        }
    )


class _TokenBody(BaseModel):
    """Linear's token endpoint success body."""

    access_token: str = Field(min_length=1)
    expires_in: int | None = None
    refresh_token: str | None = None
    scope: list[str] = Field(default_factory=list)

    @field_validator("scope", mode="before")
    @classmethod
    def split_scope(cls, value: object) -> object:
        """Accept scope as a space- or comma-separated string as well as a list.

        Args:
            value: The raw scope field.

        Returns:
            A list of scopes when given a string, otherwise the value unchanged.
        """
        if isinstance(value, str):
            return [scope for scope in re.split(r"[\s,]+", value) if scope]
        return value


class _TokenErrorBody(BaseModel):
    """An OAuth 2.0 error body."""

    error: str


class TokenResult(BaseModel):
    """A classified token endpoint response.

    Attributes:
        outcome: Whether tokens were issued, must not be retried, or may be retried.
        http_status: The response's status code.
        error: Why the exchange failed, or None on success.
        access_token: The access token on success.
        refresh_token: The refresh token, when Linear issued one.
        expires_at: The Unix time the access token expires, when Linear said.
        scopes: The scopes granted.
    """

    model_config = ConfigDict(frozen=True)

    outcome: TokenOutcome
    http_status: int
    error: TokenError | None = None
    access_token: str | None = Field(default=None, repr=False)
    refresh_token: str | None = Field(default=None, repr=False)
    expires_at: int | None = None
    scopes: tuple[str, ...] = ()


def _token_error(http_status: int, body: bytes) -> tuple[TokenOutcome, TokenError]:
    """Classify a failed token endpoint response.

    Args:
        http_status: The response's status code.
        body: The raw response body.

    Returns:
        Whether the failure may be retried, and why it failed.
    """
    if http_status == HTTPStatus.TOO_MANY_REQUESTS or http_status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return "retryable_failure", "server_error"
    try:
        code = _TokenErrorBody.model_validate(json.loads(body)).error
    except (ValueError, ValidationError):
        code = ""
    if code == "invalid_grant":
        return "permanent_failure", "invalid_grant"
    if code == "invalid_client" or http_status == HTTPStatus.UNAUTHORIZED:
        return "permanent_failure", "invalid_client"
    return "permanent_failure", "rejected"


def parse_token_response(http_status: int, body: bytes, now: int) -> TokenResult:
    """Classify a token exchange or refresh response.

    Args:
        http_status: The response's status code.
        body: The raw response body.
        now: The current Unix time, for turning `expires_in` into an expiry.

    Returns:
        The tokens on success, otherwise why the call failed.
    """
    if http_status != HTTPStatus.OK:
        outcome, error = _token_error(http_status, body)
        return TokenResult(outcome=outcome, http_status=http_status, error=error)
    try:
        token = _TokenBody.model_validate(json.loads(body))
    except (ValueError, ValidationError):
        return TokenResult(outcome="retryable_failure", http_status=http_status, error="malformed_response")
    return TokenResult(
        outcome="success",
        http_status=http_status,
        access_token=token.access_token,
        refresh_token=token.refresh_token,
        expires_at=now + token.expires_in if token.expires_in is not None else None,
        scopes=tuple(token.scope),
    )
