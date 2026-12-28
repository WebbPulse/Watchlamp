"""The test alert route: one labelled send per sink type, its limits and what it leaves alone."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import SecretStr

from app.db import TABLE
from app.domains.alerts.linear import issue_id_for
from app.domains.alerts.registry import DeliveryResult, PermanentDeliveryError, SinkDependencies, SinkPlugin
from app.domains.alerts.repository import alert_sink_repository
from app.domains.alerts.router import get_resolver, get_sink_dependencies, get_test_quota
from app.domains.alerts.sink_test import (
    NOT_CLOSED,
    ORG_TESTS_PER_HOUR,
    TESTS_PER_HOUR,
    TIMED_OUT,
    QuotaRefusal,
    SinkTestQuota,
    build_test_event,
    send_test_alert,
    sink_test_quota,
)
from app.domains.alerts.sinks.webhook import WebhookSinkConfig
from app.settings import get_settings, reset_settings_cache
from tests.domains.alerts.fakes import (
    LINKS,
    PRIVATE_IP,
    PUBLIC_IP,
    WEBHOOK_HOST,
    WEBHOOK_SECRET,
    WEBHOOK_URL,
    FakeConfirmedRecipients,
    FakeEmailSender,
    FakeLedger,
    FakeSendCap,
    MockFactory,
    make_sink,
)
from tests.domains.checks.fakes import FakeResolver
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import Table
    from webbpulse.identity.crypto import SealedSecret

    from app.domains.alerts.registry import Delivery

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
SINKS = "/v1/alert-sinks"
CONFIRMED = "oncall@example.com"
UNCONFIRMED = "new@example.com"
LEFT = "left@example.com"
KEY = "stup_ik_0123456789abcdefSECRET"
ACCESS = "lin_oauth_access_SECRET"
ISSUE = {"id": "issue-1", "identifier": "ENG-1", "url": "https://linear.app/x/issue/ENG-1"}


@dataclass
class Far:
    """Every far end a test alert can reach, stubbed, with what each received.

    Attributes:
        sender: The email sender.
        cap: The org's daily email allowance.
        ledger: Who unsubscribed and who was reached.
        webhook: Answers webhook calls.
        api: Answers Standupless and Linear calls.
        webhooks: The webhook transport factory, recording each request.
        calls: Each Standupless or Linear request body.
    """

    sender: FakeEmailSender = field(default_factory=FakeEmailSender)
    cap: FakeSendCap = field(default_factory=FakeSendCap)
    ledger: FakeLedger = field(default_factory=lambda: FakeLedger(left=frozenset({LEFT})))
    webhook: Callable[[httpx.Request], httpx.Response] = field(default=lambda _request: httpx.Response(204))
    api: Callable[[dict[str, Any]], httpx.Response] = field(default=lambda _body: httpx.Response(500))
    webhooks: MockFactory = field(init=False)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Route webhook hops to the current webhook answer."""
        self.webhooks = MockFactory(self._answer_webhook)

    def _answer_webhook(self, request: httpx.Request) -> httpx.Response:
        """Answer one webhook hop with whatever `webhook` is now.

        Args:
            request: The request.

        Returns:
            The answer.
        """
        return self.webhook(request)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        """Record and answer one Standupless or Linear request.

        Args:
            request: The request.

        Returns:
            The answer.
        """
        body: dict[str, Any] = json.loads(request.read())
        self.calls.append(body)
        return self.api(body)

    def dependencies(self) -> SinkDependencies:
        """Build sink dependencies that reach only these stubs.

        Returns:
            The dependencies.
        """
        return SinkDependencies(
            email_sender=self.sender,
            email_from="alerts@watchlamp.dev",
            email_recipients=FakeConfirmedRecipients(frozenset({CONFIRMED, LEFT})),
            email_cap=self.cap,
            email_links=LINKS,
            email_ledger=self.ledger,
            resolver=FakeResolver({WEBHOOK_HOST: [[PUBLIC_IP]]}),
            transport_factory=self.webhooks,
            standupless_alerts_url="https://api.staging.standupless.dev/v1/alerts",
            http_transport=httpx.MockTransport(self._answer),
            dashboard_url="https://app.staging.watchlamp.dev",
        )


@pytest.fixture
def far() -> Far:
    """Return the stubbed far ends.

    Returns:
        The stubs.
    """
    return Far()


@pytest.fixture
def api(client: TestClient, table: Table, far: Far, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Return the client over the mocked table, every far end stubbed.

    Args:
        client: The test client.
        table: The created single table.
        far: The stubs.
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The client.
    """
    _ = table
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    app: Any = client.app
    app.dependency_overrides[get_resolver] = lambda: FakeResolver({WEBHOOK_HOST: [[PUBLIC_IP]]})
    app.dependency_overrides[get_sink_dependencies] = far.dependencies
    yield client
    app.dependency_overrides.pop(get_resolver, None)
    app.dependency_overrides.pop(get_sink_dependencies, None)
    reset_settings_cache()


class _ClockedQuota(SinkTestQuota):
    """The real quota, reading the time a test sets instead of the caller's."""

    now = datetime(2026, 12, 9, 12, 59, 0, tzinfo=UTC)

    def take(self, org_id: str, sink_id: str, now: datetime) -> QuotaRefusal | None:
        """Spend a test at the set time.

        Args:
            org_id: The org.
            sink_id: The sink.
            now: The caller's time, unused.

        Returns:
            The real quota's answer.
        """
        del now
        return super().take(org_id, sink_id, self.now)


@pytest.fixture
def clocked(api: TestClient) -> Iterator[_ClockedQuota]:
    """Put the route's quota on a clock the test moves.

    Args:
        api: The test client.

    Yields:
        The quota, one minute before an hour ends.
    """
    settings = get_settings()
    quota = _ClockedQuota(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
    app: Any = api.app
    app.dependency_overrides[get_test_quota] = lambda: quota
    yield quota
    app.dependency_overrides.pop(get_test_quota, None)


def _create(
    api: TestClient,
    sink_type: str,
    config: Mapping[str, object],
    *,
    enabled: bool = True,
    headers: dict[str, str] = A,
) -> str:
    """Create a sink, in org A unless told otherwise.

    Args:
        api: The test client.
        sink_type: The sink type.
        config: Its configuration, secrets included.
        enabled: Whether it is enabled.
        headers: The caller.

    Returns:
        The sink's id.
    """
    body = {"name": "Channel", "type": sink_type, "config": config, "enabled": enabled}
    response = api.post(SINKS, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["sink_id"]


def _webhook(api: TestClient, *, enabled: bool = True, headers: dict[str, str] = A) -> str:
    """Create a webhook sink, in org A unless told otherwise.

    Args:
        api: The test client.
        enabled: Whether it is enabled.
        headers: The caller.

    Returns:
        The sink's id.
    """
    return _create(api, "webhook", {"url": WEBHOOK_URL, "secret": WEBHOOK_SECRET}, enabled=enabled, headers=headers)


def _email(*recipients: str) -> dict[str, object]:
    """Build an email configuration.

    Args:
        *recipients: The addresses.

    Returns:
        The configuration.
    """
    return {"recipients": list(recipients)}


def _test(api: TestClient, sink_id: str, headers: dict[str, str] = A) -> Response:
    """Ask for a test alert.

    Args:
        api: The test client.
        sink_id: The sink.
        headers: The caller.

    Returns:
        The response.
    """
    return api.post(f"{SINKS}/{sink_id}/test", headers=headers)


def _linear(body: dict[str, Any], *, existing: bool = False) -> httpx.Response:
    """Answer Linear's GraphQL operations as a team with a completed state would.

    Args:
        body: The request body.
        existing: Whether an earlier test's issue already exists.

    Returns:
        The answer.
    """
    query: str = body["query"]
    data: dict[str, Any]
    if "attachmentsForURL" in query:
        data = {"attachmentsForURL": {"nodes": [{"issue": ISSUE}] if existing else []}}
    elif "issueCreate" in query:
        data = {"issueCreate": {"success": True, "issue": ISSUE}}
    else:
        data = {"commentCreate": {"success": True}, "issueUpdate": {"success": True, "issue": ISSUE}}
    return httpx.Response(200, json={"data": data})


def test_a_webhook_test_is_signed_labelled_and_sent_once(api: TestClient, far: Far) -> None:
    """The receiver gets one signed POST that says it is a test."""
    response = _test(api, _webhook(api))

    assert response.status_code == 200
    assert response.json() == {"status": "delivered", "detail": None}
    [request] = far.webhooks.requests
    assert "Test alert" in request.content.decode()
    assert request.headers["Watchlamp-Signature"]


def test_a_webhook_failure_is_explained_without_disabling_the_sink(api: TestClient, far: Far) -> None:
    """A 401 that would disable the sink on a real alert only fails the test, and leaks no secret."""
    far.webhook = lambda _request: httpx.Response(401)
    sink_id = _webhook(api)

    response = _test(api, sink_id)

    assert response.json() == {"status": "failed", "detail": "the receiver refused the delivery with 401"}
    assert WEBHOOK_SECRET not in response.text
    assert "t0ps3cret" not in response.text
    assert api.get(f"{SINKS}/{sink_id}", headers=A).json()["enabled"] is True


def test_a_webhook_that_now_resolves_privately_is_refused(api: TestClient, far: Far) -> None:
    """The SSRF guard vets the target again at send time."""
    app: Any = api.app
    app.dependency_overrides[get_sink_dependencies] = lambda: replace(
        far.dependencies(), resolver=FakeResolver({WEBHOOK_HOST: [[PRIVATE_IP]]})
    )

    response = _test(api, _webhook(api))

    assert response.json()["status"] == "failed"
    assert far.webhooks.requests == []


def test_an_email_test_reaches_only_confirmed_subscribed_recipients(api: TestClient, far: Far) -> None:
    """Unconfirmed and unsubscribed recipients get nothing, and the send spends the daily cap."""
    sink_id = _create(api, "email", _email(CONFIRMED, UNCONFIRMED, LEFT))

    response = _test(api, sink_id)

    assert response.json() == {"status": "delivered", "detail": "1 unconfirmed, 1 unsubscribed recipients left out"}
    [message] = far.sender.sent
    assert message.recipients == (CONFIRMED,)
    assert message.subject.startswith("[Watchlamp] Test alert")
    assert "Monitor is down" not in message.text + message.html
    assert "List-Unsubscribe" in message.headers
    assert far.cap.taken == [(ORG_A, 1)]


def test_a_repeated_email_test_is_sent_again(api: TestClient, far: Far) -> None:
    """The second test really sends, instead of counting the first one's recipients as reached."""
    sink_id = _create(api, "email", _email(CONFIRMED))

    assert [_test(api, sink_id).json()["status"] for _ in range(2)] == ["delivered", "delivered"]

    assert len(far.sender.sent) == 2
    assert len({message.headers["X-Watchlamp-Dedup-Key"] for message in far.sender.sent}) == 1
    assert far.ledger.mailed == {}


def test_an_email_test_with_nobody_confirmed_fails(api: TestClient, far: Far) -> None:
    """A sink whose only recipient never confirmed sends nothing and says why."""
    response = _test(api, _create(api, "email", _email(UNCONFIRMED)))

    assert response.json() == {"status": "failed", "detail": "no recipient has confirmed alert email"}
    assert far.sender.sent == []


def test_an_email_test_past_the_daily_cap_fails(api: TestClient, far: Far) -> None:
    """A test never sends past the org's daily allowance."""
    far.cap.remaining = 0

    response = _test(api, _create(api, "email", _email(CONFIRMED)))

    assert response.json() == {"status": "failed", "detail": "the org's daily alert email cap is reached"}
    assert far.sender.sent == []


def test_an_email_refusal_is_explained(api: TestClient, far: Far) -> None:
    """The provider's refusal reaches the caller."""
    far.sender.error = PermanentDeliveryError("SES rejected the message: MessageRejected", disable_sink=False)

    response = _test(api, _create(api, "email", _email(CONFIRMED)))

    assert response.json() == {"status": "failed", "detail": "SES rejected the message: MessageRejected"}


def test_a_standupless_test_opens_and_closes_one_low_severity_alert(api: TestClient, far: Far) -> None:
    """The alert is triggered at info severity, then resolved under the same dedup key."""
    far.api = lambda body: httpx.Response(
        202, json={"alert_id": "al_01", "dedup_key": body["dedup_key"], "status": "triggered"}
    )
    sink_id = _create(api, "standupless", {"integration_key": KEY})

    response = _test(api, sink_id)

    assert response.json() == {"status": "delivered", "detail": None}
    assert [call["event_action"] for call in far.calls] == ["trigger", "resolve"]
    assert {call["dedup_key"] for call in far.calls} == {f"watchlamp-test-{sink_id}"}
    assert {call["severity"] for call in far.calls} == {"info"}
    assert all(call["summary"].startswith("Test alert") for call in far.calls)


def test_a_standupless_refusal_is_explained(api: TestClient, far: Far) -> None:
    """A revoked key fails the test, names the reason, and never echoes the key."""
    far.api = lambda _body: httpx.Response(401, json={"error": "invalid_key"})

    response = _test(api, _create(api, "standupless", {"integration_key": KEY}))

    assert response.json() == {"status": "failed", "detail": "Standupless answered 401 (invalid_key)"}
    assert KEY not in response.text
    assert len(far.calls) == 1


def test_a_test_that_cannot_be_closed_still_counts_as_delivered(api: TestClient, far: Far) -> None:
    """The channel works, so the caller is told to close the leftover alert by hand."""
    far.api = lambda body: (
        httpx.Response(202, json={"alert_id": "al_01", "dedup_key": body["dedup_key"], "status": "triggered"})
        if body["event_action"] == "trigger"
        else httpx.Response(503)
    )

    response = _test(api, _create(api, "standupless", {"integration_key": KEY}))

    assert response.json() == {"status": "delivered", "detail": NOT_CLOSED}


@pytest.mark.parametrize("existing", [False, True])
def test_a_linear_test_uses_one_issue_and_completes_it(api: TestClient, far: Far, *, existing: bool) -> None:
    """The first test creates the sink's test issue; a later one finds it; both complete it."""
    far.api = lambda body: _linear(body, existing=existing)
    config = {"team_id": "team-0001", "completed_state_id": "state-done", "access_token": ACCESS}

    response = _test(api, _create(api, "linear", config))

    assert response.json() == {"status": "delivered", "detail": None}
    created = [call for call in far.calls if "issueCreate" in call["query"]]
    assert len(created) == (0 if existing else 1)
    assert "issueUpdate" in far.calls[-1]["query"]
    assert ACCESS not in response.text


def test_a_linear_refusal_is_explained(api: TestClient, far: Far) -> None:
    """A Linear outage fails the test."""
    config = {"team_id": "team-0001", "access_token": ACCESS}

    response = _test(api, _create(api, "linear", config))

    assert response.json()["status"] == "failed"
    assert response.json()["detail"]
    assert len(far.calls) == 1


def test_the_fixed_dedup_key_gives_one_linear_issue_id() -> None:
    """Two tests of one sink share an issue id, and another sink's test does not."""
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    later = datetime(2026, 12, 9, 13, 0, tzinfo=UTC)
    first, other = make_sink("linear").sink, make_sink("linear", sink_id="sink-2").sink

    assert issue_id_for(build_test_event(first, "trigger", now)) == issue_id_for(
        build_test_event(first, "trigger", later)
    )
    assert issue_id_for(build_test_event(first, "trigger", now)) != issue_id_for(
        build_test_event(other, "trigger", now)
    )


def test_a_disabled_sink_is_refused_and_sends_nothing(api: TestClient, far: Far) -> None:
    """A disabled sink answers 409 and spends none of its hourly tests."""
    sink_id = _webhook(api, enabled=False)

    response = _test(api, sink_id)

    assert (response.status_code, response.json()["error_code"]) == (409, "SINK_DISABLED")
    assert far.webhooks.requests == []


def test_another_orgs_sink_is_not_found_and_sends_nothing(api: TestClient, far: Far) -> None:
    """Org B cannot make org A's channel send, or learn that it exists."""
    response = _test(api, _webhook(api), headers=B)

    assert (response.status_code, response.json()["error_code"]) == (404, "NOT_FOUND")
    assert far.webhooks.requests == []


def test_each_sink_has_its_own_hourly_limit(api: TestClient, far: Far) -> None:
    """Past the limit a sink answers 429 with the wait, while another sink still sends."""
    sink_id, other = _webhook(api), _webhook(api)
    assert {_test(api, sink_id).status_code for _ in range(TESTS_PER_HOUR)} == {200}

    refused = _test(api, sink_id)

    assert (refused.status_code, refused.json()["error_code"]) == (429, "TEST_ALERT_LIMIT")
    assert 1 <= int(refused.headers["Retry-After"]) <= 3600
    assert len(far.webhooks.requests) == TESTS_PER_HOUR
    assert _test(api, other).status_code == 200


def test_the_limit_starts_again_each_hour_and_expires(table: Table) -> None:
    """The counter belongs to one clock hour and carries a TTL."""
    quota = sink_test_quota(get_settings())
    late = datetime(2026, 12, 9, 12, 59, 0, tzinfo=UTC)
    assert [quota.take(ORG_A, "s-1", late) for _ in range(TESTS_PER_HOUR)] == [None] * TESTS_PER_HOUR

    assert quota.take(ORG_A, "s-1", late) == QuotaRefusal(scope="sink", retry_after_s=60)
    assert quota.take(ORG_A, "s-1", datetime(2026, 12, 9, 13, 0, tzinfo=UTC)) is None

    assert TABLE in table.name
    items = table.scan()["Items"]
    assert len(items) == 4
    assert all("expires_at" in item for item in items)


def _spend_org_cap(api: TestClient) -> list[str]:
    """Send as many tests from org A as its hourly cap allows, over as few sinks as that takes.

    Args:
        api: The test client.

    Returns:
        The sinks used, each out of tests of its own.
    """
    sinks = [_webhook(api) for _ in range(ORG_TESTS_PER_HOUR // TESTS_PER_HOUR)]
    codes = [_test(api, sink_id).status_code for sink_id in sinks for _ in range(TESTS_PER_HOUR)]
    assert codes == [200] * ORG_TESTS_PER_HOUR
    return sinks


@pytest.mark.usefixtures("clocked")
def test_the_org_cap_refuses_a_sink_never_tested_before(api: TestClient, far: Far) -> None:
    """Past the org's cap an untested sink answers 429 with the wait and sends nothing."""
    _spend_org_cap(api)

    refused = _test(api, _webhook(api))

    assert (refused.status_code, refused.json()["error_code"]) == (429, "TEST_ALERT_LIMIT")
    assert "organization" in refused.text
    assert refused.headers["Retry-After"] == "60"
    assert len(far.webhooks.requests) == ORG_TESTS_PER_HOUR


@pytest.mark.usefixtures("clocked")
def test_recreating_a_sink_does_not_get_round_the_org_cap(api: TestClient, far: Far) -> None:
    """A deleted sink's tests still count, so its replacement is refused."""
    for sink_id in _spend_org_cap(api):
        assert api.delete(f"{SINKS}/{sink_id}", headers=A).status_code == 204

    assert _test(api, _webhook(api)).status_code == 429
    assert len(far.webhooks.requests) == ORG_TESTS_PER_HOUR


def test_the_org_cap_starts_again_the_next_hour(api: TestClient, clocked: _ClockedQuota) -> None:
    """An org at its cap can test again once the hour turns."""
    sink_id = _spend_org_cap(api)[0]
    assert _test(api, _webhook(api)).status_code == 429

    clocked.now = datetime(2026, 12, 9, 13, 0, tzinfo=UTC)

    assert _test(api, sink_id).status_code == 200


@pytest.mark.usefixtures("clocked")
def test_one_org_at_its_cap_leaves_another_alone(api: TestClient) -> None:
    """Org B still tests its own channel after org A runs out."""
    _spend_org_cap(api)
    assert _test(api, _webhook(api)).status_code == 429

    assert _test(api, _webhook(api, headers=B), headers=B).status_code == 200


@pytest.mark.usefixtures("clocked")
def test_a_sink_out_of_tests_uses_none_of_the_org_cap(api: TestClient) -> None:
    """Asking again and again for one refused sink does not lock the org's other sinks."""
    first = _webhook(api)
    codes = [_test(api, first).status_code for _ in range(ORG_TESTS_PER_HOUR + TESTS_PER_HOUR)]
    assert codes == [200] * TESTS_PER_HOUR + [429] * ORG_TESTS_PER_HOUR

    assert _test(api, _webhook(api)).status_code == 200


def test_a_test_opens_no_incident_and_records_no_delivery(api: TestClient, table: Table) -> None:
    """Besides the sink itself, a test leaves only its two hourly counters behind."""
    sink_id = _webhook(api)
    before = {(str(item["PK"]), str(item["SK"])) for item in table.scan()["Items"]}

    _test(api, sink_id)

    added = {(str(item["PK"]), str(item["SK"])) for item in table.scan()["Items"]} - before
    assert {sort_key.rpartition("#")[0] for _, sort_key in added} == {f"TEST_ALERT#{sink_id}", "TEST_ALERT_ORG"}


def test_unreadable_secrets_fail_the_test(api: TestClient, far: Far) -> None:
    """Secrets that no longer open are reported, not raised, and the sink stays enabled."""
    sink_id = _webhook(api)
    repository = alert_sink_repository(get_settings())
    stored = repository.find(ORG_A, sink_id)
    assert stored is not None
    swapped: dict[str, SealedSecret] = {"url": stored.sealed["secret"], "secret": stored.sealed["url"]}
    repository.replace_secrets(ORG_A, sink_id, swapped)

    response = _test(api, sink_id)

    assert response.json() == {"status": "failed", "detail": "the sink's secrets cannot be opened"}
    assert far.webhooks.requests == []


class _StuckSink:
    """A sink whose far end never answers."""

    async def trigger(self, delivery: Delivery) -> DeliveryResult:
        """Hang.

        Args:
            delivery: The opening and the sink, unused.

        Returns:
            Never.
        """
        del delivery
        await asyncio.Event().wait()
        return DeliveryResult(status="delivered")

    update = trigger
    resolve = trigger


@pytest.mark.anyio
async def test_a_channel_that_never_answers_fails_at_the_deadline(far: Far) -> None:
    """The caller gets an answer before the API Lambda's own timeout would cut it off."""
    plugin = SinkPlugin(type="webhook", config_model=WebhookSinkConfig, build=lambda _dependencies: _StuckSink())
    config = WebhookSinkConfig(url=SecretStr(WEBHOOK_URL), secret=SecretStr(WEBHOOK_SECRET))

    result = await send_test_alert(plugin, far.dependencies(), make_sink("webhook").sink, config, deadline_s=0.01)

    assert (result.status, result.detail) == ("failed", TIMED_OUT)
