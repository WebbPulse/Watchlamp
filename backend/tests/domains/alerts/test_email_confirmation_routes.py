"""Saving an email sink mails confirmation links, and the public link page confirms."""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import SplitResult, urlsplit

import pytest

from app.domains.alerts.email_confirmations import (
    CONFIRMATION_PATH,
    RESEND_COOLDOWN,
    TOKEN_TTL,
    ConfirmationMailer,
    EmailRecipientRepository,
    email_recipient_repository,
    hash_secret,
    issue_token,
    parse_token,
)
from app.domains.alerts.email_feedback import email_feedback_repository
from app.domains.alerts.router import get_mailer
from app.domains.alerts.ses import TransientRefusalError
from app.settings import get_settings, reset_settings_cache
from app.wiring import build_app
from tests.domains.alerts.fakes import WEBHOOK_SECRET, FakeEmailSender, FakeSendCap
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    import io
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.records import UnconfirmedReason


A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
SINKS = "/v1/alert-sinks"
API = "https://api.watchlamp.dev"
ADDRESS = "oncall@example.com"


@pytest.fixture(autouse=True)
def master_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give the app an in-memory envelope master key.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        Nothing; the settings cache is reset on either side.
    """
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def recipients(table: Table) -> EmailRecipientRepository:
    """Return the confirmation repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    return email_recipient_repository(get_settings())


@pytest.fixture
def sender() -> FakeEmailSender:
    """Return a fake sender that records confirmation mail.

    Returns:
        The sender.
    """
    return FakeEmailSender()


@pytest.fixture
def api(client: TestClient, recipients: EmailRecipientRepository, sender: FakeEmailSender) -> Iterator[TestClient]:
    """Return the client with confirmation mail going to the fake sender.

    Args:
        client: The test client.
        recipients: The confirmation repository.
        sender: The fake sender.

    Yields:
        The client.
    """
    app: Any = client.app
    _set_mailer(client, recipients, sender)
    yield client
    app.dependency_overrides.pop(get_mailer, None)


def _set_mailer(
    client: TestClient, recipients: EmailRecipientRepository, sender: FakeEmailSender, **changes: Any
) -> None:
    """Point the app's confirmation mail at a mailer with some parts changed.

    Args:
        client: The test client.
        recipients: The confirmation repository.
        sender: The fake sender.
        changes: Mailer fields to override.
    """
    parts: dict[str, Any] = {"from_address": "alerts@watchlamp.dev", "api_url": API, "cap": FakeSendCap(), **changes}
    app: Any = client.app
    app.dependency_overrides[get_mailer] = lambda: ConfirmationMailer(repository=recipients, sender=sender, **parts)


def _create(api: TestClient, *, enabled: bool = True) -> dict[str, Any]:
    """Create an email sink to two recipients.

    Args:
        api: The test client.
        enabled: Whether the sink is enabled.

    Returns:
        The created sink.
    """
    body = {
        "name": "On-call",
        "type": "email",
        "enabled": enabled,
        "config": {"recipients": [ADDRESS, "ops@example.com"]},
    }
    response = api.post(SINKS, json=body, headers=A)
    assert response.status_code == 201, response.text
    return response.json()


def _link(sender: FakeEmailSender, address: str = ADDRESS) -> SplitResult:
    """Read the confirmation link mailed to an address.

    Args:
        sender: The sender that recorded the mail.
        address: The recipient.

    Returns:
        The link, split into its parts.
    """
    message = next(message for message in sender.sent if message.recipients == (address,))
    return urlsplit(next(line for line in message.text.splitlines() if line.startswith(API)))


def _confirm(api: TestClient, sender: FakeEmailSender) -> None:
    """Confirm the default address through its mailed link.

    Args:
        api: The test client.
        sender: The sender that recorded the mail.
    """
    response = api.post(CONFIRMATION_PATH, json={"token": _link(sender).fragment})
    assert response.status_code == 200, response.text


def test_saving_an_email_sink_mails_each_recipient_a_confirmation(api: TestClient, sender: FakeEmailSender) -> None:
    """Each recipient gets one confirmation mail; a disabled sink mails nobody."""
    _create(api, enabled=False)
    assert sender.sent == []

    _create(api)

    assert sorted(message.recipients for message in sender.sent) == [(ADDRESS,), ("ops@example.com",)]


def test_updating_an_email_sink_mails_new_recipients(api: TestClient, sender: FakeEmailSender) -> None:
    """Adding a recipient on update mails only the newcomer within the cooldown."""
    created = _create(api)
    sender.sent.clear()

    response = api.patch(
        f"{SINKS}/{created['sink_id']}",
        json={"version": 1, "config": {"recipients": [ADDRESS, "ops@example.com", "new@example.com"]}},
        headers=A,
    )

    assert response.status_code == 200, response.text
    assert [message.recipients for message in sender.sent] == [("new@example.com",)]


def test_the_link_carries_its_token_only_in_the_fragment(api: TestClient, sender: FakeEmailSender) -> None:
    """What a browser sends for the link is one fixed path, with no token, address or query."""
    _create(api)

    link = _link(sender)

    assert (link.path, link.query) == (CONFIRMATION_PATH, "")
    assert parse_token(link.fragment) is not None


def test_the_link_confirms_only_on_post(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository
) -> None:
    """Opening the link changes nothing; posting its token in the body confirms the address."""
    _create(api)
    link = _link(sender)

    assert api.get(link.path).status_code == 200
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()

    confirmed = api.post(CONFIRMATION_PATH, json={"token": link.fragment})

    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {"address": ADDRESS}
    assert recipients.confirmed(ORG_A, [ADDRESS, "ops@example.com"]) == frozenset({ADDRESS})


def test_a_link_confirms_only_once(api: TestClient, sender: FakeEmailSender) -> None:
    """The second post of the same token is refused."""
    _create(api)
    body = {"token": _link(sender).fragment}
    assert api.post(CONFIRMATION_PATH, json=body).status_code == 200

    again = api.post(CONFIRMATION_PATH, json=body)

    assert again.status_code == 400
    assert again.json()["error_code"] == "INVALID_LINK"


def test_an_expired_link_confirms_nothing(api: TestClient, recipients: EmailRecipientRepository) -> None:
    """A token whose lifetime has passed is refused."""
    token, token_hash = issue_token(ORG_A, ADDRESS)
    assert recipients.mark_sent(ORG_A, ADDRESS, token_hash=token_hash, sent_at=datetime.now(UTC) - TOKEN_TTL)

    response = api.post(CONFIRMATION_PATH, json={"token": token})

    assert response.status_code == 400
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()


def test_only_the_hash_of_the_secret_is_stored(api: TestClient, sender: FakeEmailSender, table: Table) -> None:
    """No stored item holds the mailed secret; the recipient's record holds its hash."""
    _create(api)
    claim = parse_token(_link(sender).fragment)
    assert claim is not None

    stored = str(table.scan()["Items"])

    assert claim.secret not in stored
    assert hash_secret(claim.secret) in stored


@pytest.mark.parametrize("token", ["garbage", "\u00e9.x", "b3JnLWEKb25jYWxsQGV4YW1wbGUuY29t.wrong-secret", "x" * 2000])
def test_a_bad_link_confirms_nothing(api: TestClient, recipients: EmailRecipientRepository, token: str) -> None:
    """A malformed, forged or oversized token answers 400, is not echoed and confirms nobody."""
    _create(api)

    response = api.post(CONFIRMATION_PATH, json={"token": token})

    assert response.status_code == 400
    assert token not in response.text
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()


def test_a_malformed_body_is_not_echoed(api: TestClient) -> None:
    """A body the schema refuses answers 422 without repeating what it held."""
    response = api.post(CONFIRMATION_PATH, json={"token": ["the-secret"]})

    assert response.status_code == 422
    assert "the-secret" not in response.text


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_link_in_the_old_path_format_answers_a_generic_404(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository, method: str
) -> None:
    """A valid token in the path confirms nothing, and the answer repeats none of it."""
    _create(api)
    token = _link(sender).fragment

    response = api.request(method, f"{CONFIRMATION_PATH}/{token}")

    assert response.status_code == 404
    assert not any(part in response.text for part in (*token.split("."), ADDRESS))
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()


def test_the_page_is_self_contained_and_sends_no_referrer(api: TestClient) -> None:
    """The policy allows the page's one inline script by hash and nothing from anywhere else."""
    page = api.get(CONFIRMATION_PATH)

    assert page.text.lower().count("<script") == 1
    script = page.text.partition("<script>")[2].partition("</script>")[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert f"script-src 'sha256-{digest}';" in policy
    assert "frame-ancestors 'none'" in policy
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["cache-control"] == "no-store"


def test_the_page_clears_the_fragment_as_soon_as_it_is_read(api: TestClient) -> None:
    """The statement after the one that reads the fragment takes it out of the address bar."""
    page = api.get(CONFIRMATION_PATH).text

    assert re.search(
        r"token = location\.hash\.slice\(1\);\s*history\.replaceState\(null, '', location\.pathname\);", page
    )


def test_no_route_takes_a_secret_in_its_path() -> None:
    """No served path template names a token, secret, code or address; an API key's public id is not its secret."""
    names = {name for path in build_app().openapi()["paths"] for name in re.findall(r"{(\w+)}", path)}

    assert not {name for name in names - {"key_id"} if re.search("token|secret|code|key|email|address", name)}


def test_confirming_declares_the_invalid_link_answer() -> None:
    """The post declares the 400 it answers for a bad link, so clients and the e2e suite expect it."""
    operation = build_app().openapi()["paths"][CONFIRMATION_PATH]["post"]

    assert "400" in operation["responses"]


def _resend(api: TestClient, sink_id: str, address: str = ADDRESS, headers: dict[str, str] = A) -> Response:
    """Ask for a recipient's confirmation email again.

    Args:
        api: The test client.
        sink_id: The sink.
        address: The recipient.
        headers: The caller's credential.

    Returns:
        The response.
    """
    return api.post(f"{SINKS}/{sink_id}/recipients/resend", json={"address": address}, headers=headers)


def test_an_email_sink_reports_each_recipients_state(api: TestClient, sender: FakeEmailSender) -> None:
    """Create, read, list and update all say who confirmed and when each was last mailed."""
    created = _create(api)
    assert [(state["address"], state["status"]) for state in created["recipient_status"]] == [
        (ADDRESS, "pending"),
        ("ops@example.com", "pending"),
    ]
    assert all(state["last_sent_at"] for state in created["recipient_status"])

    _confirm(api, sender)

    path = f"{SINKS}/{created['sink_id']}"
    fetched = api.get(path, headers=A).json()
    listed = api.get(SINKS, headers=A).json()["items"][0]
    updated = api.patch(path, json={"version": 1, "name": "Renamed"}, headers=A).json()
    for sink in (fetched, listed, updated):
        assert [state["status"] for state in sink["recipient_status"]] == ["confirmed", "pending"]
        assert "token_hash" not in str(sink)


def test_a_recipient_never_mailed_is_pending(api: TestClient) -> None:
    """A disabled sink mails nobody, so its recipients are pending with no send time."""
    created = _create(api, enabled=False)

    assert created["recipient_status"][0] == {
        "address": ADDRESS,
        "status": "pending",
        "last_sent_at": None,
        "unconfirmed_reason": None,
        "unconfirmed_at": None,
    }


def test_other_sink_types_carry_no_recipient_status(api: TestClient) -> None:
    """Only email sinks answer the field, and only email sinks have recipients to resend to."""
    body = {"name": "Hook", "type": "standupless", "config": {"integration_key": WEBHOOK_SECRET}}
    response = api.post(SINKS, json=body, headers=A)
    assert response.status_code == 201, response.text

    assert "recipient_status" not in response.json()
    assert "recipient_status" not in api.get(SINKS, headers=A).json()["items"][0]
    assert _resend(api, response.json()["sink_id"]).status_code == 404


def test_confirmation_in_one_org_does_not_show_in_another(api: TestClient, sender: FakeEmailSender) -> None:
    """The same address confirmed for one org still reads as pending in another."""
    _create(api)
    _confirm(api, sender)

    body = {"name": "Theirs", "type": "email", "config": {"recipients": [ADDRESS]}}
    theirs = api.post(SINKS, json=body, headers=B).json()

    assert [state["status"] for state in theirs["recipient_status"]] == ["pending"]


def test_resending_mails_a_pending_recipient_once_per_cooldown(api: TestClient, sender: FakeEmailSender) -> None:
    """A first send goes out; asking again within the cooldown answers 429 and mails nobody."""
    sink_id = _create(api, enabled=False)["sink_id"]

    sent = _resend(api, sink_id, address="oncall@EXAMPLE.com")
    again = _resend(api, sink_id)

    assert sent.status_code == 202, sent.text
    assert sent.json()["status"] == "pending"
    assert sent.json()["last_sent_at"]
    assert again.status_code == 429
    assert again.json()["error_code"] == "RESEND_COOLDOWN"
    assert 0 < int(again.headers["retry-after"]) <= 3600
    assert [message.recipients for message in sender.sent] == [(ADDRESS,)]


def test_resending_mails_a_link_with_its_token_in_the_fragment(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository
) -> None:
    """A resent link holds nothing in its path or query, and confirms the address."""
    sink_id = _create(api, enabled=False)["sink_id"]
    assert _resend(api, sink_id).status_code == 202

    link = _link(sender)

    assert (link.path, link.query) == (CONFIRMATION_PATH, "")
    _confirm(api, sender)
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset({ADDRESS})


def test_a_confirmed_recipient_is_not_mailed_again(api: TestClient, sender: FakeEmailSender) -> None:
    """Resending to a recipient that confirmed answers 409."""
    sink_id = _create(api)["sink_id"]
    _confirm(api, sender)
    sender.sent.clear()

    response = _resend(api, sink_id)

    assert response.status_code == 409
    assert response.json()["error_code"] == "RECIPIENT_ALREADY_CONFIRMED"
    assert sender.sent == []


def _report(org_id: str, reason: UnconfirmedReason) -> None:
    """Unconfirm the address in one org, as a bounce or complaint reported just now does.

    Args:
        org_id: The org whose email was reported.
        reason: What was reported.
    """
    reported_at = datetime.now(UTC) + timedelta(seconds=5)
    assert email_feedback_repository(get_settings()).unconfirm(org_id, ADDRESS, reason=reason, reported_at=reported_at)


def _after_cooldown() -> datetime:
    """Return a time at which an address mailed now is outside its resend cooldown.

    Returns:
        The time.
    """
    return datetime.now(UTC) + RESEND_COOLDOWN + timedelta(minutes=1)


def test_a_recipient_that_complained_is_never_mailed_again(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository
) -> None:
    """Resending answers 409 and re-saving mails nobody, in or out of the cooldown."""
    sink = _create(api)
    _confirm(api, sender)
    _report(ORG_A, "complaint")
    sender.sent.clear()

    during = _resend(api, sink["sink_id"])
    _set_mailer(api, recipients, sender, clock=_after_cooldown)
    after = _resend(api, sink["sink_id"])
    saved = api.patch(
        f"{SINKS}/{sink['sink_id']}",
        json={"version": 1, "config": {"recipients": [ADDRESS, "new@example.com"]}},
        headers=A,
    )

    for response in (during, after):
        assert response.status_code == 409
        assert response.json()["error_code"] == "RECIPIENT_COMPLAINED"
        assert "spam" in response.json()["message"]
    assert saved.status_code == 200, saved.text
    assert saved.json()["recipient_status"][0]["unconfirmed_reason"] == "complaint"
    assert [message.recipients for message in sender.sent] == [("new@example.com",)]


def test_a_recipient_that_bounced_can_confirm_again(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository
) -> None:
    """The cooldown still holds after a bounce; past it, a resend mails a link that confirms."""
    sink_id = _create(api)["sink_id"]
    _confirm(api, sender)
    _report(ORG_A, "bounce")
    sender.sent.clear()

    during = _resend(api, sink_id)
    _set_mailer(api, recipients, sender, clock=_after_cooldown)
    after = _resend(api, sink_id)

    assert during.json()["error_code"] == "RESEND_COOLDOWN"
    assert after.status_code == 202, after.text
    assert [message.recipients for message in sender.sent] == [(ADDRESS,)]
    _confirm(api, sender)
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset({ADDRESS})


def test_a_complaint_in_one_org_does_not_stop_anothers_confirmation(
    api: TestClient, sender: FakeEmailSender, recipients: EmailRecipientRepository
) -> None:
    """Another org can still ask the address to confirm, which leaves the complaint in place."""
    ours = _create(api)["sink_id"]
    _confirm(api, sender)
    _report(ORG_A, "complaint")
    sender.sent.clear()
    body = {"name": "Theirs", "type": "email", "enabled": False, "config": {"recipients": [ADDRESS]}}
    theirs = api.post(SINKS, json=body, headers=B).json()["sink_id"]

    response = _resend(api, theirs, headers=B)

    assert response.status_code == 202, response.text
    assert [message.org_id for message in sender.sent] == [ORG_B]
    _confirm(api, sender)
    assert recipients.confirmed(ORG_B, [ADDRESS]) == frozenset({ADDRESS})
    assert recipients.confirmed(ORG_A, [ADDRESS]) == frozenset()
    assert _resend(api, ours).json()["error_code"] == "RECIPIENT_COMPLAINED"


def test_a_complaint_reported_during_a_resend_still_stops_it(recipients: EmailRecipientRepository) -> None:
    """The write that precedes a send refuses an address whose complaint arrived after it was read."""
    sent_at = datetime.now(UTC)
    assert recipients.mark_sent(ORG_A, ADDRESS, token_hash=hash_secret("one"), sent_at=sent_at)
    _report(ORG_A, "complaint")

    assert not recipients.mark_sent(ORG_A, ADDRESS, token_hash=hash_secret("two"), sent_at=_after_cooldown())


def test_only_the_sinks_own_recipients_can_be_mailed(api: TestClient, sender: FakeEmailSender) -> None:
    """Another org's sink, an unknown sink and an address the sink does not name all answer 404."""
    sink_id = _create(api, enabled=False)["sink_id"]

    assert _resend(api, sink_id, headers=B).status_code == 404
    assert _resend(api, "01JB0000000000000000000ZZZ").status_code == 404
    assert _resend(api, sink_id, address="stranger@example.com").status_code == 404
    assert _resend(api, sink_id, address="not an address").status_code == 404
    assert sender.sent == []


@pytest.mark.parametrize(
    ("changes", "error", "status_code", "error_code"),
    [
        ({"cap": FakeSendCap(remaining=0)}, None, 429, "EMAIL_CAP_REACHED"),
        ({"from_address": ""}, None, 503, "EMAIL_UNAVAILABLE"),
        ({}, TransientRefusalError("SES failed: Throttling"), 502, "EMAIL_SEND_FAILED"),
    ],
)
def test_a_resend_that_cannot_send_says_why(  # noqa: PLR0913
    api: TestClient,
    recipients: EmailRecipientRepository,
    sender: FakeEmailSender,
    *,
    changes: dict[str, Any],
    error: Exception | None,
    status_code: int,
    error_code: str,
) -> None:
    """A spent allowance, missing configuration and a provider failure are told apart."""
    sink_id = _create(api, enabled=False)["sink_id"]
    sender.error = error
    _set_mailer(api, recipients, sender, **changes)

    response = _resend(api, sink_id)

    assert response.status_code == status_code
    assert response.json()["error_code"] == error_code


def test_no_log_line_names_a_recipient(api: TestClient, sender: FakeEmailSender, service_logs: io.StringIO) -> None:
    """Reads, resends, refusals and provider failures log nothing that identifies the address."""
    sink_id = _create(api, enabled=False)["sink_id"]
    sender.error = TransientRefusalError("SES failed: Throttling")
    _resend(api, sink_id)
    sender.error = None
    _resend(api, sink_id)
    _resend(api, sink_id)
    _resend(api, sink_id, address="stranger@example.com")
    api.get(SINKS, headers=A)

    logged = service_logs.getvalue()
    assert "email confirmation failed" in logged
    assert "oncall" not in logged
    assert "stranger" not in logged
