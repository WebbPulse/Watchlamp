"""The Linear sink: idempotent issues, comments, done-state resolves, token refresh and backoff."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from app.alert_worker import AlertWorker, SqsEvent, SqsRecord
from app.domains.alerts.dispatcher import AlertMessage
from app.domains.alerts.linear import LINEAR_GRAPHQL_URL, LINEAR_OAUTH_GRANT_URL, issue_id_for
from app.domains.alerts.records import StoredSink
from app.domains.alerts.registry import (
    Delivery,
    PermanentDeliveryError,
    RateLimitedError,
    SinkDependencies,
    SinkRegistry,
    TransientDeliveryError,
    discover_plugins,
)
from app.domains.alerts.repository import AlertSinkRepository, alert_sink_repository
from app.domains.alerts.sealing import EnvelopeSinkSealer
from app.domains.alerts.secret_store import SealedSinkSecretStore
from app.domains.alerts.sinks.linear import SINK, LinearConfig
from app.settings import get_settings
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import ORG, FakeEmailSender, RecordingVisibility, make_sink

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.models import AlertAction
    from app.domains.alerts.records import DeliveryKind
    from app.domains.alerts.registry import Sink, SinkSecretStore

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
SEALER = EnvelopeSinkSealer(SecretStr("watchlamp-test-master-key-0123456789"))
DASHBOARD = "https://app.staging.watchlamp.dev"
TEAM = "team-0001"
DONE = "state-done"
ISSUE = {"id": "issue-1", "identifier": "ENG-1", "url": "https://linear.app/x/issue/ENG-1"}
ACCESS = "lin_oauth_access_SECRET"
REFRESH = "lin_oauth_refresh_SECRET"
QUEUE_ARN = "arn:aws:sqs:us-west-2:123456789012:watchlamp-test-alerts-linear"


class FakeLinear:
    """A stand-in for Linear: answers by GraphQL operation and records every request."""

    def __init__(self, answers: Mapping[str, Callable[[dict[str, Any]], httpx.Response]]) -> None:
        """Keep the answer for each operation; the token endpoint is the `token` answer.

        Args:
            answers: Builds the response for each operation name, from the request body.
        """
        self.answers = dict(answers)
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def transport(self) -> httpx.MockTransport:
        """Return a mock transport over the answers.

        Returns:
            The transport.
        """

        def handle(request: httpx.Request) -> httpx.Response:
            """Record and answer one request.

            Args:
                request: The request.

            Returns:
                The answer.
            """
            body_bytes = request.read()
            authorization = request.headers.get("Authorization", "")
            if str(request.url) == LINEAR_OAUTH_GRANT_URL:
                form = {key: values[0] for key, values in parse_qs(body_bytes.decode()).items()}
                self.calls.append(("token", form, authorization))
                return self.answers["token"](form)
            assert str(request.url) == LINEAR_GRAPHQL_URL
            body = json.loads(body_bytes)
            self.calls.append((body["operationName"], body, authorization))
            return self.answers[body["operationName"]](body)

        return httpx.MockTransport(handle)

    def operations(self) -> list[str]:
        """Name every operation called, in order.

        Returns:
            The operation names.
        """
        return [name for name, _, _ in self.calls]


def _data(payload: dict[str, Any]) -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer with a 200 carrying the given `data`.

    Args:
        payload: The data.

    Returns:
        The answer.
    """
    return lambda _body: httpx.Response(200, json={"data": payload})


def _not_found() -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer a dedup lookup with no issue.

    Returns:
        The answer.
    """
    return _data({"attachmentsForURL": {"nodes": []}})


def _found() -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer a dedup lookup with the issue.

    Returns:
        The answer.
    """
    return _data({"attachmentsForURL": {"nodes": [{"issue": ISSUE}]}})


def _created() -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer an issue create with success.

    Returns:
        The answer.
    """
    return _data({"issueCreate": {"success": True, "issue": ISSUE}, "attachmentCreate": {"success": True}})


def _commented() -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer a comment with success.

    Returns:
        The answer.
    """
    return _data({"commentCreate": {"success": True, "comment": {"id": "c-1", "issue": ISSUE}}})


def _resolved() -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer a resolve with success.

    Returns:
        The answer.
    """
    return _data({"commentCreate": {"success": True}, "issueUpdate": {"success": True, "issue": ISSUE}})


def _error(status_code: int, code: str, message: str = "nope") -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer with a GraphQL error.

    Args:
        status_code: The HTTP status.
        code: The error's extension code.
        message: The error's message.

    Returns:
        The answer.
    """
    return lambda _body: httpx.Response(
        status_code, json={"errors": [{"message": message, "extensions": {"code": code}}]}
    )


def _sequence(
    answers: Iterator[Callable[[dict[str, Any]], httpx.Response]],
) -> Callable[[dict[str, Any]], httpx.Response]:
    """Answer each call with the next answer in turn.

    Args:
        answers: The answers, in order.

    Returns:
        The answer.
    """

    def answer(body: dict[str, Any]) -> httpx.Response:
        """Answer with the next answer.

        Args:
            body: The request body.

        Returns:
            The response.
        """
        return next(answers)(body)

    return answer


class MemoryStore:
    """An in-memory sink secret store."""

    def __init__(self, secrets: dict[str, str]) -> None:
        """Hold the sink's secrets.

        Args:
            secrets: The secrets, by field.
        """
        self.secrets = dict(secrets)
        self.writes: list[dict[str, str]] = []

    def opened(self, org_id: str, sink_id: str) -> dict[str, str] | None:
        """Return the held secrets.

        Args:
            org_id: Unused.
            sink_id: Unused.

        Returns:
            The secrets.
        """
        _ = (org_id, sink_id)
        return dict(self.secrets)

    def replace(self, sink: object, secrets: Mapping[str, str]) -> None:
        """Merge new secrets in and record the write.

        Args:
            sink: Unused.
            secrets: The new values.
        """
        _ = sink
        self.secrets.update(secrets)
        self.writes.append(dict(secrets))


def _sink(linear: FakeLinear, store: SinkSecretStore | None = None, *, client_secret: str | None = "cs") -> Sink:  # noqa: S107
    """Build the Linear sink over the fake.

    Args:
        linear: The fake Linear.
        store: Where refreshed tokens go.
        client_secret: The OAuth client secret, None for an unconfigured app.

    Returns:
        The sink.
    """
    secret = None if client_secret is None else SecretStr(client_secret)
    return SINK.build(
        SinkDependencies(
            email_sender=FakeEmailSender(),
            clock=lambda: NOW,
            http_transport=linear.transport(),
            dashboard_url=DASHBOARD,
            linear_client_id="client-id",
            linear_client_secret=lambda: secret,
            sink_secrets=store,
        )
    )


def _delivery(
    action: AlertAction = "trigger",
    *,
    external_id: str | None = None,
    team_id: str | None = TEAM,
    completed_state_id: str | None = None,
    refresh_token: str | None = REFRESH,
) -> Delivery:
    """Build a delivery to a Linear sink.

    Args:
        action: The change.
        external_id: The issue the trigger recorded.
        team_id: The chosen team.
        completed_state_id: The configured done state.
        refresh_token: The install's refresh token.

    Returns:
        The delivery.
    """
    config = LinearConfig(
        team_id=team_id,
        completed_state_id=completed_state_id,
        access_token=SecretStr(ACCESS),
        refresh_token=None if refresh_token is None else SecretStr(refresh_token),
    )
    return Delivery(
        sink=make_sink("linear", sink_id="s-lin").sink,
        config=config,
        event=make_event(action),
        external_id=external_id,
    )


async def test_a_trigger_creates_the_issue_with_its_deterministic_id() -> None:
    """A first trigger looks the issue up, finds none, and creates it as the install."""
    linear = FakeLinear({"WatchlampFindIssue": _not_found(), "WatchlampCreateIssue": _created()})

    result = await _sink(linear).trigger(_delivery())

    assert (result.status, result.external_id) == ("delivered", "issue-1")
    assert linear.operations() == ["WatchlampFindIssue", "WatchlampCreateIssue"]
    _, body, authorization = linear.calls[1]
    assert authorization == f"Bearer {ACCESS}"
    assert body["variables"]["issue"]["id"] == issue_id_for(make_event("trigger"))
    assert body["variables"]["issue"]["teamId"] == TEAM


async def test_a_retried_trigger_finds_the_issue_and_creates_nothing() -> None:
    """The dedup URL lookup makes a retry after a lost response deliver without a second issue."""
    linear = FakeLinear({"WatchlampFindIssue": _found()})

    result = await _sink(linear).trigger(_delivery())

    assert (result.status, result.external_id) == ("delivered", "issue-1")
    assert linear.operations() == ["WatchlampFindIssue"]


async def test_a_create_refused_as_a_duplicate_adopts_the_existing_issue() -> None:
    """When the id already exists the sink looks the issue up again rather than failing."""
    lookups = iter([_not_found(), _found()])
    linear = FakeLinear(
        {
            "WatchlampFindIssue": _sequence(lookups),
            "WatchlampCreateIssue": _error(400, "INVALID_INPUT", "Entity already exists"),
        }
    )

    result = await _sink(linear).trigger(_delivery())

    assert (result.status, result.external_id) == ("delivered", "issue-1")


async def test_an_update_comments_on_the_recorded_issue() -> None:
    """An update posts one comment on the issue the trigger recorded."""
    linear = FakeLinear({"WatchlampComment": _commented()})

    result = await _sink(linear).update(_delivery("acknowledge", external_id="issue-1"))

    assert result.status == "delivered"
    assert linear.operations() == ["WatchlampComment"]
    assert linear.calls[0][1]["variables"]["comment"]["issueId"] == "issue-1"


async def test_a_repeated_comment_counts_as_delivered() -> None:
    """A comment Linear already holds under its deterministic id is not an error."""
    linear = FakeLinear({"WatchlampComment": _error(400, "INVALID_INPUT", "Comment with this id already exists")})

    result = await _sink(linear).update(_delivery("acknowledge", external_id="issue-1"))

    assert result.status == "delivered"


async def test_an_update_with_no_issue_is_skipped() -> None:
    """With no recorded issue and none found, an update has nothing to comment on."""
    linear = FakeLinear({"WatchlampFindIssue": _not_found()})

    result = await _sink(linear).update(_delivery("acknowledge"))

    assert result.status == "skipped"


async def test_a_resolve_moves_the_issue_to_the_teams_first_completed_state() -> None:
    """With no configured state the team's completed state lowest in its workflow is used."""
    states = {"team": {"states": {"nodes": [{"id": "late", "position": 9}, {"id": DONE, "position": 2}]}}}
    linear = FakeLinear({"WatchlampDoneState": _data(states), "WatchlampResolveIssue": _resolved()})

    result = await _sink(linear).resolve(_delivery("resolve", external_id="issue-1"))

    assert result.status == "delivered"
    assert linear.operations() == ["WatchlampDoneState", "WatchlampResolveIssue"]
    assert linear.calls[0][1]["variables"] == {"teamId": TEAM}
    variables = linear.calls[1][1]["variables"]
    assert (variables["issueId"], variables["update"]["stateId"]) == ("issue-1", DONE)


async def test_a_configured_done_state_skips_the_lookup() -> None:
    """A tenant-chosen completed state is used as is."""
    linear = FakeLinear({"WatchlampResolveIssue": _resolved()})

    await _sink(linear).resolve(_delivery("resolve", external_id="issue-1", completed_state_id="state-x"))

    assert linear.operations() == ["WatchlampResolveIssue"]
    assert linear.calls[0][1]["variables"]["update"]["stateId"] == "state-x"


async def test_a_team_with_no_completed_state_is_rejected_without_disabling() -> None:
    """A workflow with nowhere to resolve to is the tenant's to fix, not a reason to stop."""
    linear = FakeLinear({"WatchlampDoneState": _data({"team": {"states": {"nodes": []}}})})

    with pytest.raises(PermanentDeliveryError) as raised:
        await _sink(linear).resolve(_delivery("resolve", external_id="issue-1"))

    assert raised.value.disable_sink is False


async def test_a_rate_limit_backs_off_for_linears_reset() -> None:
    """A RATELIMITED answer waits for the reset Linear names."""
    reset_ms = int(NOW.timestamp() * 1000) + 120_000
    linear = FakeLinear(
        {
            "WatchlampFindIssue": lambda _body: httpx.Response(
                400,
                json={"errors": [{"message": "slow down", "extensions": {"code": "RATELIMITED"}}]},
                headers={"X-RateLimit-Requests-Reset": str(reset_ms)},
            )
        }
    )

    with pytest.raises(RateLimitedError) as raised:
        await _sink(linear).trigger(_delivery())

    assert raised.value.retry_after == pytest.approx(120, abs=1)


async def test_server_errors_are_transient() -> None:
    """A 5xx is retried on the queue's schedule."""
    linear = FakeLinear({"WatchlampFindIssue": _error(503, "INTERNAL_SERVER_ERROR")})

    with pytest.raises(TransientDeliveryError):
        await _sink(linear).trigger(_delivery())


async def test_a_refused_token_is_refreshed_once_and_stored() -> None:
    """An expired access token is refreshed, the new pair stored, and the call repeated with it."""
    attempts = iter([_error(401, "AUTHENTICATION_ERROR"), _found()])
    linear = FakeLinear(
        {
            "WatchlampFindIssue": _sequence(attempts),
            "token": lambda _form: httpx.Response(
                200, json={"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 86399}
            ),
        }
    )
    store = MemoryStore({"access_token": ACCESS, "refresh_token": REFRESH})

    result = await _sink(linear, store).trigger(_delivery())

    assert result.status == "delivered"
    assert linear.calls[1][0] == "token"
    assert linear.calls[1][1]["grant_type"] == "refresh_token"
    assert linear.calls[1][1]["refresh_token"] == REFRESH
    assert linear.calls[2][2] == "Bearer new-access"
    assert store.writes == [{"access_token": "new-access", "refresh_token": "new-refresh"}]


async def test_a_refresh_lost_to_another_delivery_adopts_the_stored_pair() -> None:
    """When a concurrent delivery already rotated the refresh token, its stored pair is used."""
    attempts = iter([_error(401, "AUTHENTICATION_ERROR"), _found()])
    linear = FakeLinear(
        {
            "WatchlampFindIssue": _sequence(attempts),
            "token": lambda _form: httpx.Response(400, json={"error": "invalid_grant"}),
        }
    )
    store = MemoryStore({"access_token": "winner-access", "refresh_token": "winner-refresh"})

    result = await _sink(linear, store).trigger(_delivery())

    assert result.status == "delivered"
    assert linear.calls[2][2] == "Bearer winner-access"


async def test_a_revoked_install_disables_the_sink() -> None:
    """A refused refresh token with nothing newer stored means the tenant must reinstall."""
    linear = FakeLinear(
        {
            "WatchlampFindIssue": _error(401, "AUTHENTICATION_ERROR"),
            "token": lambda _form: httpx.Response(400, json={"error": "invalid_grant"}),
        }
    )
    store = MemoryStore({"access_token": ACCESS, "refresh_token": REFRESH})

    with pytest.raises(PermanentDeliveryError) as raised:
        await _sink(linear, store).trigger(_delivery())

    assert raised.value.disable_sink is True


async def test_an_unconfigured_client_secret_is_transient() -> None:
    """A missing client secret is an operator fault, retried rather than disabling the tenant."""
    linear = FakeLinear({"WatchlampFindIssue": _error(401, "AUTHENTICATION_ERROR")})

    with pytest.raises(TransientDeliveryError):
        await _sink(linear, MemoryStore({}), client_secret=None).trigger(_delivery())


async def test_a_sink_with_no_team_is_disabled() -> None:
    """An install whose team was never picked cannot deliver and is turned off."""
    linear = FakeLinear({})

    with pytest.raises(PermanentDeliveryError) as raised:
        await _sink(linear).trigger(_delivery(team_id=None))

    assert raised.value.disable_sink is True
    assert linear.calls == []


def test_the_tokens_are_secret_and_the_refresh_token_optional() -> None:
    """Only routing is public, and an install without a refresh token is complete."""
    config = LinearConfig(team_id=TEAM, access_token=SecretStr(ACCESS))

    assert "access_token" not in config.public()
    assert config.missing_secrets() == []
    assert LinearConfig(team_id=TEAM).missing_secrets() == ["access_token"]


def test_malformed_team_ids_are_refused() -> None:
    """A team id must look like a Linear id."""
    with pytest.raises(ValueError, match="Linear id"):
        LinearConfig(team_id="team/../../x")


@pytest.fixture
def repository(table: Table) -> AlertSinkRepository:
    """Return the sink repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return alert_sink_repository(get_settings())


def _store(repository: AlertSinkRepository) -> StoredSink:
    """Store a Linear sink with its tokens sealed.

    Args:
        repository: The sink repository.

    Returns:
        The stored sink.
    """
    sink = make_sink("linear", sink_id="s-lin", config={"team_id": TEAM}).sink
    secrets = {"access_token": ACCESS, "refresh_token": REFRESH}
    sealed = {
        name: SEALER.seal("linear", org_id=ORG, sink_id=sink.sink_id, field=name, value=value)
        for name, value in secrets.items()
    }
    stored = StoredSink(sink=sink.model_copy(update={"secrets_set": tuple(sorted(secrets))}), sealed=sealed)
    repository.create(stored)
    return stored


def _batch(kind: DeliveryKind = "trigger") -> SqsEvent:
    """Build an SQS batch of one message for the Linear sink.

    Args:
        kind: The change.

    Returns:
        The batch.
    """
    message = AlertMessage(
        org_id=ORG,
        sink_id="s-lin",
        sink_type="linear",
        kind=kind,
        incident_id="inc-1",
        event=make_event("resolve" if kind == "resolve" else "trigger"),
    )
    record: SqsRecord = {
        "messageId": "m-1",
        "receiptHandle": "rh-1",
        "body": message.model_dump_json(),
        "eventSourceARN": QUEUE_ARN,
    }
    return {"Records": [record]}


def _worker(repository: AlertSinkRepository, linear: FakeLinear) -> AlertWorker:
    """Build a worker whose Linear calls go to the fake and whose refreshes are stored.

    Args:
        repository: The sink repository.
        linear: The fake Linear.

    Returns:
        The worker.
    """
    return AlertWorker(
        repository=repository,
        sealer=SEALER,
        registry=SinkRegistry(discover_plugins()),
        dependencies=SinkDependencies(
            email_sender=FakeEmailSender(),
            clock=lambda: NOW,
            http_transport=linear.transport(),
            dashboard_url=DASHBOARD,
            linear_client_id="client-id",
            linear_client_secret=lambda: SecretStr("cs"),
            sink_secrets=SealedSinkSecretStore(repository, SEALER),
        ),
        visibility=RecordingVisibility(),
    )


async def test_the_worker_refreshes_seals_and_records_the_issue(repository: AlertSinkRepository) -> None:
    """A refreshed pair is sealed back onto the sink, and the issue id lands on the record."""
    _store(repository)
    attempts = iter([_error(401, "AUTHENTICATION_ERROR"), _not_found()])
    linear = FakeLinear(
        {
            "WatchlampFindIssue": _sequence(attempts),
            "WatchlampCreateIssue": _created(),
            "token": lambda _form: httpx.Response(200, json={"access_token": "new-access", "refresh_token": "new-r"}),
        }
    )

    response = await _worker(repository, linear).handle(_batch())

    assert response == {"batchItemFailures": []}
    record = repository.delivery(ORG, "inc-1", "s-lin", "trigger")
    assert record is not None
    assert (record.status, record.external_id) == ("delivered", "issue-1")
    opened = SealedSinkSecretStore(repository, SEALER).opened(ORG, "s-lin")
    assert opened == {"access_token": "new-access", "refresh_token": "new-r"}
    found = repository.find(ORG, "s-lin")
    assert found is not None
    assert found.sink.version == 2
    assert found.sink.config == {"team_id": TEAM}
    assert found.sink.secrets_set == ("access_token", "refresh_token")


async def test_the_worker_disables_a_revoked_install(repository: AlertSinkRepository) -> None:
    """A revoked install turns the sink off and says why."""
    _store(repository)
    linear = FakeLinear(
        {
            "WatchlampFindIssue": _error(401, "AUTHENTICATION_ERROR"),
            "token": lambda _form: httpx.Response(400, json={"error": "invalid_grant"}),
        }
    )

    response = await _worker(repository, linear).handle(_batch())

    assert response == {"batchItemFailures": []}
    found = repository.find(ORG, "s-lin")
    assert found is not None
    assert found.sink.enabled is False
    assert "refresh token" in (found.sink.disabled_reason or "")


def test_replacing_secrets_of_a_missing_sink_changes_nothing(repository: AlertSinkRepository) -> None:
    """Rotated tokens are never written onto a sink that is gone."""
    sealed = {"access_token": SEALER.seal("linear", org_id=ORG, sink_id="gone", field="access_token", value="x")}

    assert repository.replace_secrets(ORG, "gone", sealed) is False
    assert repository.find(ORG, "gone") is None
