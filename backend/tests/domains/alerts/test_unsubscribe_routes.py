"""The public unsubscribe routes: who a token unsubscribes, and what is never recorded."""

from __future__ import annotations

import io
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from webbpulse.logging import JsonFormatter

from app.domains.alerts.email_confirmations import ConfirmationMailer, email_recipient_repository, hash_secret
from app.domains.alerts.email_feedback import email_feedback_repository
from app.domains.alerts.email_unsubscribes import email_unsubscribe_repository, unsubscribe_item_key
from app.domains.alerts.router import get_mailer
from app.domains.alerts.unsubscribe_links import issue_token, parse_token, signed_address, unsubscribe_key
from app.lazy_domains import build_lazy_app
from app.settings import get_settings, reset_settings_cache
from app.unsubscribe_redaction import ONE_CLICK_PATH, UNSUBSCRIBE_PATH
from app.wiring import DOMAINS, build_app
from scripts.export_openapi import BACKEND_DIR
from tests.domains.alerts.fakes import FakeEmailSender, FakeSendCap
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.records import UnconfirmedReason

SINKS = "/v1/alert-sinks"
ADDRESS = "oncall@example.com"
OTHER = "ops@example.com"


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    """Record every span the app and its AWS calls start.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The exporter holding the finished spans.
    """
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr("opentelemetry.trace._TRACER_PROVIDER", provider)
    instrumentor = BotocoreInstrumentor()
    instrumentor.instrument(tracer_provider=provider)
    yield exporter
    instrumentor.uninstrument()


@pytest.fixture
def logs() -> Iterator[io.StringIO]:
    """Capture what production's JSON formatter writes at INFO.

    The test client's own request log is left out: it is the caller's, not the app's.

    Yields:
        The written lines.
    """
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(lambda record: not record.name.startswith("httpx"))
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    yield stream
    root.removeHandler(handler)
    root.setLevel(level)


@pytest.fixture(params=["full", "lazy"])
def api(
    request: pytest.FixtureRequest, spans: InMemorySpanExporter, table: Table, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """Serve the traced app, both as the test root and as the lazily loaded Lambda root.

    Args:
        request: Names the root to build.
        spans: The exporter, installed before the app is built so its requests are traced.
        table: The created single table.
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The client.
    """
    _ = (spans, table)
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    app = build_app() if request.param == "full" else build_lazy_app(list(DOMAINS.values()), get_settings())
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    reset_settings_cache()


def _create_sink(api: TestClient, org_id: str = ORG_A) -> str:
    """Save an email sink with two recipients.

    Args:
        api: The test client.
        org_id: The org that owns it.

    Returns:
        The sink id.
    """
    body: dict[str, Any] = {"name": "On-call", "type": "email", "config": {"recipients": [ADDRESS, OTHER]}}
    response = api.post(SINKS, json=body, headers=auth_headers(org_id))
    assert response.status_code == 201, response.text
    return str(response.json()["sink_id"])


def _token(org_id: str, sink_id: str, address: str = ADDRESS) -> str:
    """Issue a token under the app's key.

    Args:
        org_id: The org.
        sink_id: The sink.
        address: The recipient.

    Returns:
        The token.
    """
    return issue_token(unsubscribe_key(get_settings()), org_id, sink_id, address)


def _record(table: Table, sink_id: str) -> dict[str, Any]:
    """Read the stored unsubscribe of org A's first recipient.

    Args:
        table: The single table.
        sink_id: The sink.

    Returns:
        The item.
    """
    item = table.get_item(Key=unsubscribe_item_key(ORG_A, sink_id, ADDRESS)).get("Item")
    assert item is not None
    return item


def _statuses(api: TestClient, sink_id: str, org_id: str = ORG_A) -> dict[str, str]:
    """Read each recipient's state from the sink, checking the list agrees.

    Args:
        api: The test client.
        sink_id: The sink.
        org_id: The org that owns it.

    Returns:
        The status by address.
    """
    sink = api.get(f"{SINKS}/{sink_id}", headers=auth_headers(org_id)).json()
    assert sink in api.get(SINKS, headers=auth_headers(org_id)).json()["items"]
    return {entry["address"]: entry["status"] for entry in sink["recipient_status"]}


def _state(api: TestClient, sink_id: str) -> dict[str, Any]:
    """Read the state of org A's first recipient on one sink.

    Args:
        api: The test client.
        sink_id: The sink.

    Returns:
        The recipient's entry in `recipient_status`.
    """
    entries = api.get(f"{SINKS}/{sink_id}", headers=auth_headers(ORG_A)).json()["recipient_status"]
    return next(entry for entry in entries if entry["address"] == ADDRESS)


def _resend_refusal(api: TestClient, sink_id: str) -> str:
    """Ask for org A's first recipient to be mailed another confirmation, expecting a refusal.

    Args:
        api: The test client.
        sink_id: The sink.

    Returns:
        The error code.
    """
    response = api.post(f"{SINKS}/{sink_id}/recipients/resend", json={"address": ADDRESS}, headers=auth_headers(ORG_A))
    return str(response.json()["error_code"])


def _fake_confirmation_mail(api: TestClient) -> FakeEmailSender:
    """Point the app's confirmation mail at a fake sender.

    Args:
        api: The test client.

    Returns:
        The sender, which records what would have been mailed.
    """
    sender = FakeEmailSender()
    mailer = ConfirmationMailer(
        repository=email_recipient_repository(get_settings()),
        sender=sender,
        from_address="alerts@watchlamp.dev",
        api_url="https://api.watchlamp.dev",
        cap=FakeSendCap(),
    )
    app = api.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_mailer] = lambda: mailer
    return sender


def test_a_mail_client_unsubscribes_with_one_post(api: TestClient, table: Table) -> None:
    """The RFC 8058 post unsubscribes that recipient alone, answers directly, and records why."""
    sink_id = _create_sink(api)

    response = api.post(
        f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_id)}",
        data={"List-Unsubscribe": "One-Click"},
        follow_redirects=False,
    )

    assert (response.status_code, response.json()) == (200, {"unsubscribed": True})
    assert _statuses(api, sink_id) == {ADDRESS: "unsubscribed", OTHER: "pending"}
    item = _record(table, sink_id)
    assert item["reason"] == "one_click"
    assert "expires_at" not in item


def test_the_page_unsubscribes_with_a_posted_token(api: TestClient, table: Table) -> None:
    """Confirming on the page unsubscribes; doing it again succeeds and keeps the first reason."""
    sink_id = _create_sink(api)
    token = _token(ORG_A, sink_id)

    assert api.post(UNSUBSCRIBE_PATH, json={"token": token}).status_code == 200
    assert api.post(f"{ONE_CLICK_PATH}?token={token}").status_code == 200

    assert _record(table, sink_id)["reason"] == "link_page"


def test_opening_either_link_changes_nothing(api: TestClient) -> None:
    """A scanner that fetches the links unsubscribes nobody and gets a self-contained page."""
    sink_id = _create_sink(api)

    for url in (UNSUBSCRIBE_PATH, f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_id)}"):
        page = api.get(url)
        assert page.status_code == 200
        assert page.headers["referrer-policy"] == "no-referrer"
        assert page.headers["cache-control"] == "no-store"
        assert "default-src 'none'; script-src 'sha256-" in page.headers["content-security-policy"]
        assert "history.replaceState" in page.text
        assert "src=" not in page.text
        assert "https://" not in page.text
        assert ADDRESS not in page.text

    assert _statuses(api, sink_id) == {ADDRESS: "pending", OTHER: "pending"}


def test_a_token_for_one_org_cannot_change_anothers_sink(api: TestClient) -> None:
    """Pointing org A's token at org B's sink, or B's org at A's sink, is refused."""
    sink_a, sink_b = _create_sink(api, ORG_A), _create_sink(api, ORG_B)
    signature = _token(ORG_A, sink_a).partition(".")[2]
    forged = [
        f"{_token(org_id, sink_id).partition('.')[0]}.{signature}"
        for org_id, sink_id in ((ORG_B, sink_b), (ORG_A, sink_b), (ORG_B, sink_a))
    ]
    forged.append(_token(ORG_A, sink_b))

    for token in forged:
        assert api.post(f"{ONE_CLICK_PATH}?token={token}").status_code == 400
        assert api.post(UNSUBSCRIBE_PATH, json={"token": token}).status_code == 400

    assert api.post(f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_a)}").status_code == 200
    assert _statuses(api, sink_a)[ADDRESS] == "unsubscribed"
    assert _statuses(api, sink_b, ORG_B) == {ADDRESS: "pending", OTHER: "pending"}


def test_every_bad_token_gets_the_same_answer(api: TestClient) -> None:
    """Malformed, tampered, stale and missing tokens read alike and are never repeated."""
    sink_id = _create_sink(api)
    good = _token(ORG_A, sink_id)
    subject, _, signature = good.partition(".")
    tampered = f"{subject}.{'B' if signature[0] == 'A' else 'A'}{signature[1:]}"
    bad = [
        "",
        "PROBE",
        "PROBE.<script>",
        "\u00e9.\u00e9",
        subject,
        tampered,
        f"{good}PROBE",
        "P" * 5000,
        _token(ORG_A, "no-such-sink"),
        _token(ORG_A, sink_id, "stranger@example.com"),
    ]

    answers = [api.post(UNSUBSCRIBE_PATH, json={"token": token}) for token in bad]
    answers += [api.post(ONE_CLICK_PATH, params={"token": token}) for token in bad]
    answers.append(api.post(ONE_CLICK_PATH))

    assert {answer.status_code for answer in answers} == {400}
    assert len({answer.json()["error_code"] for answer in answers}) == 1
    assert all(token not in answer.text for token in filter(None, bad) for answer in answers)
    assert _statuses(api, sink_id) == {ADDRESS: "pending", OTHER: "pending"}


def test_a_body_of_the_wrong_shape_echoes_nothing(api: TestClient) -> None:
    """A validation error repeats no value the caller sent."""
    for body in ({"token": ["PROBE"]}, {"token": "x", "extra": "PROBE"}):
        response = api.post(UNSUBSCRIBE_PATH, json=body)
        assert response.status_code == 422
        assert "PROBE" not in response.text


def test_a_removed_recipients_link_stops_working(api: TestClient) -> None:
    """Once the sink no longer names the address, or is gone, its link is refused."""
    sink_id = _create_sink(api)
    sink = f"{SINKS}/{sink_id}"
    changed = api.patch(sink, json={"version": 1, "config": {"recipients": [OTHER]}}, headers=auth_headers(ORG_A))
    assert changed.status_code == 200, changed.text
    assert api.post(f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_id)}").status_code == 400

    assert api.delete(sink, headers=auth_headers(ORG_A)).status_code == 204
    assert api.post(f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_id, OTHER)}").status_code == 400


def test_a_confirmation_cannot_be_resent_to_someone_who_left(api: TestClient) -> None:
    """A sink's owner cannot mail an unsubscribed recipient another confirmation from it."""
    sink_id = _create_sink(api)
    api.post(f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_id)}")

    response = api.post(f"{SINKS}/{sink_id}/recipients/resend", json={"address": ADDRESS}, headers=auth_headers(ORG_A))

    assert response.status_code == 409
    assert response.json()["error_code"] == "RECIPIENT_UNSUBSCRIBED"


@pytest.mark.parametrize(("reason", "refusal"), [("bounce", "RESEND_COOLDOWN"), ("complaint", "RECIPIENT_COMPLAINED")])
def test_unsubscribing_outranks_a_bounce_or_complaint(api: TestClient, reason: UnconfirmedReason, refusal: str) -> None:
    """An unconfirmed recipient shows why, and a resend says so, until it leaves the org and only that counts."""
    sink_id, other_id = _create_sink(api), _create_sink(api)
    now = datetime.now(UTC)
    assert email_recipient_repository(get_settings()).mark_sent(
        ORG_A, ADDRESS, token_hash=hash_secret("secret"), sent_at=now
    )
    assert email_feedback_repository(get_settings()).unconfirm(ORG_A, ADDRESS, reason=reason, reported_at=now)

    sender = _fake_confirmation_mail(api)
    before = _state(api, sink_id)
    assert (before["status"], before["unconfirmed_reason"]) == ("pending", reason)
    assert before["unconfirmed_at"] is not None
    assert _resend_refusal(api, sink_id) == refusal

    api.post(f"{ONE_CLICK_PATH}?token={_token(ORG_A, sink_id)}")

    after = _state(api, sink_id)
    assert (after["status"], after["unconfirmed_reason"], after["unconfirmed_at"]) == ("unsubscribed", None, None)
    assert _resend_refusal(api, sink_id) == "RECIPIENT_UNSUBSCRIBED"
    assert _state(api, other_id) == after
    assert _resend_refusal(api, other_id) == "RECIPIENT_UNSUBSCRIBED"
    assert sender.sent == []


def test_a_bounce_after_a_complaint_and_an_unsubscribe_changes_neither(api: TestClient) -> None:
    """The recipient stays unsubscribed, and the complaint still stands once it opts back in."""
    sink_id, other_id = _create_sink(api), _create_sink(api)
    now = datetime.now(UTC)
    feedback = email_feedback_repository(get_settings())
    assert email_recipient_repository(get_settings()).mark_sent(
        ORG_A, ADDRESS, token_hash=hash_secret("secret"), sent_at=now
    )
    assert feedback.unconfirm(ORG_A, ADDRESS, reason="complaint", reported_at=now)
    _fake_confirmation_mail(api)
    undo = api.post(UNSUBSCRIBE_PATH, json={"token": _token(ORG_A, sink_id)}).json()["resubscribe_token"]

    assert not feedback.unconfirm(ORG_A, ADDRESS, reason="bounce", reported_at=now + timedelta(hours=1))

    assert _state(api, sink_id)["status"] == "unsubscribed"
    assert api.post(UNSUBSCRIBE_PATH, json={"token": undo, "action": "resubscribe"}).status_code == 200
    assert _state(api, other_id)["unconfirmed_reason"] == "complaint"
    assert _resend_refusal(api, other_id) == "RECIPIENT_COMPLAINED"


def test_without_a_master_key_links_are_refused_for_now(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a signing key a well-formed link answers 503, and a malformed one is still refused."""
    sink_id = _create_sink(api)
    token = _token(ORG_A, sink_id)
    monkeypatch.delenv("ENVELOPE_MASTER_KEY")
    reset_settings_cache()

    assert api.post(f"{ONE_CLICK_PATH}?token={token}").status_code == 503
    assert api.post(ONE_CLICK_PATH).status_code == 400
    assert api.post(UNSUBSCRIBE_PATH, json={"token": "junk"}).status_code == 400


def test_logs_and_spans_never_hold_the_token(api: TestClient, logs: io.StringIO, spans: InMemorySpanExporter) -> None:
    """Every way a token can arrive, wrong method and trailing slash included, goes unrecorded."""
    sink_id = _create_sink(api)
    spans.clear()
    logs.truncate(0)
    token = _token(ORG_A, sink_id)

    api.get(f"{ONE_CLICK_PATH}?token={token}")
    api.get(f"{UNSUBSCRIBE_PATH}?token={token}")
    api.put(f"{ONE_CLICK_PATH}?token={token}")
    api.post(f"{ONE_CLICK_PATH}/?token={token}")
    api.post(f"{ONE_CLICK_PATH}?token={token}x")
    assert api.post(f"{ONE_CLICK_PATH}?token={token}").status_code == 200
    assert api.post(UNSUBSCRIBE_PATH, json={"token": token}).status_code == 200
    assert api.post(UNSUBSCRIBE_PATH, json={"token": [token]}).status_code == 422

    written = logs.getvalue()
    traced = "\n".join(span.to_json() for span in spans.get_finished_spans())
    assert ONE_CLICK_PATH in written
    assert ONE_CLICK_PATH in traced
    assert "DynamoDB" in traced
    for private in (*token.split("."), ADDRESS):
        assert private not in written
        assert private not in traced


def test_a_fault_while_unsubscribing_leaves_no_token_in_logs_or_spans(
    api: TestClient, logs: io.StringIO, spans: InMemorySpanExporter, table: Table
) -> None:
    """The traceback logged when storage fails holds neither the token nor the address."""
    token = _token(ORG_A, _create_sink(api))
    table.delete()

    assert api.post(f"{ONE_CLICK_PATH}?token={token}").status_code >= 500

    recorded = logs.getvalue() + "\n".join(span.to_json() for span in spans.get_finished_spans())
    assert "ResourceNotFoundException" in recorded
    for private in (*token.split("."), ADDRESS):
        assert private not in recorded


def test_the_ledger_keeps_sinks_and_changes_apart(table: Table) -> None:
    """Unsubscribes cover the whole org, and reached recipients one change, which expires."""
    _ = table
    ledger = email_unsubscribe_repository(get_settings())
    ledger.unsubscribe(ORG_A, "s1", ADDRESS, "one_click")
    ledger.mark_reached(ORG_A, "s1", "trigger#k", ADDRESS)
    ledger.mark_reached(ORG_A, "s1", "trigger#k", OTHER)

    assert ledger.unsubscribed(ORG_A) == {ADDRESS}
    assert ledger.unsubscribed(ORG_B) == frozenset()
    assert ledger.reached(ORG_A, "s1", "trigger#k") == {ADDRESS, OTHER}
    assert ledger.reached(ORG_A, "s1", "resolve#k") == frozenset()
    reached = [item for item in table.scan()["Items"] if "addresses" in item]
    assert len(reached) == 1
    assert "expires_at" in reached[0]


def test_a_token_is_bound_to_its_key_and_address() -> None:
    """A signature matches one address under one key."""
    claim = parse_token(issue_token(b"key", "org", "sink", ADDRESS))

    assert claim is not None
    assert signed_address(b"key", claim, [OTHER, ADDRESS]) == ADDRESS
    assert signed_address(b"key", claim, [OTHER]) is None
    assert signed_address(b"other", claim, [ADDRESS]) is None


def test_the_gateway_takes_unsubscribes_anonymously_and_logs_no_query_string() -> None:
    """All four routes carry no authorizer, and the access log has no variable holding the query."""
    source = (BACKEND_DIR.parent / "infra" / "apigateway.tf").read_text(encoding="utf-8")
    declared = {" ".join(line.split()) for line in source.splitlines()}

    for method in ("GET", "POST"):
        for path in (UNSUBSCRIBE_PATH, ONE_CLICK_PATH):
            assert f'"{method} {path}" = {{ integration = "api" }}' in declared
    log_format = source.partition("access_log_format = {")[2].partition("}")[0]
    assert "$context.routeKey" in log_format
    for leaking in ("queryString", "querystring", "$context.requestOverride", "$request"):
        assert leaking not in log_format
