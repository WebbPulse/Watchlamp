"""Opting back in: who can undo an unsubscribe, for how long, and what stays silent until then."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webbpulse.logging import JsonFormatter

from app.domains.alerts.email_confirmations import ConfirmationMailer, email_recipient_repository, hash_secret
from app.domains.alerts.email_feedback import email_feedback_repository
from app.domains.alerts.email_unsubscribes import email_unsubscribe_repository, timestamp, unsubscribe_item_key
from app.domains.alerts.registry import PermanentDeliveryError, TransientDeliveryError
from app.domains.alerts.resubscribe_mail import ResubscribeMailer
from app.domains.alerts.router import get_mailer, get_resubscribe_mailer
from app.domains.alerts.unsubscribe_links import (
    issue_resubscribe_token,
    issue_token,
    parse_resubscribe_token,
    parse_token,
    resubscribe_key,
    unsubscribe_key,
)
from app.settings import get_settings, reset_settings_cache
from app.unsubscribe_redaction import ONE_CLICK_PATH, UNSUBSCRIBE_PATH
from app.wiring import build_app
from tests.domains.alerts.fakes import FakeEmailSender, FakeSendCap
from tests.domains.monitors.conftest import MASTER_KEY, ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Iterator

    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import Table

    from app.domains.alerts.records import UnconfirmedReason

SINKS = "/v1/alert-sinks"
ADDRESS = "oncall@example.com"
OTHER = "ops@example.com"
API_URL = "https://api.watchlamp.dev"
UNIFORM = {"unsubscribed": None, "resubscribe_token": None}


@dataclass
class Service:
    """The app with its outgoing mail captured.

    Attributes:
        client: The test client.
        table: The single table.
        confirmations: Captures confirmation mail.
        links: Captures mailed resubscribe links.
        cap: The daily allowance the resubscribe links spend.
    """

    client: TestClient
    table: Table
    confirmations: FakeEmailSender
    links: FakeEmailSender
    cap: FakeSendCap

    def create_sink(self, *recipients: str, org_id: str = ORG_A) -> str:
        """Save an email sink.

        Args:
            recipients: Its recipients.
            org_id: The org that owns it.

        Returns:
            The sink id.
        """
        body: dict[str, Any] = {"name": "On-call", "type": "email", "config": {"recipients": list(recipients)}}
        response = self.client.post(SINKS, json=body, headers=auth_headers(org_id))
        assert response.status_code == 201, response.text
        return str(response.json()["sink_id"])

    def post(self, token: str, action: str = "unsubscribe") -> Response:
        """Post to the unsubscribe page's endpoint.

        Args:
            token: The token.
            action: The action.

        Returns:
            The response.
        """
        return self.client.post(UNSUBSCRIBE_PATH, json={"token": token, "action": action})

    def statuses(self, sink_id: str, org_id: str = ORG_A) -> dict[str, str]:
        """Read each recipient's status from a sink.

        Args:
            sink_id: The sink.
            org_id: The org that owns it.

        Returns:
            The status by address.
        """
        sink = self.client.get(f"{SINKS}/{sink_id}", headers=auth_headers(org_id)).json()
        return {entry["address"]: entry["status"] for entry in sink["recipient_status"]}

    def backdate(self, sink_id: str, age: timedelta) -> str:
        """Move org A's first recipient's unsubscribe into the past.

        Args:
            sink_id: The sink it left through.
            age: How long ago it left.

        Returns:
            The stored time.
        """
        left_at = timestamp(datetime.now(UTC) - age)
        self.table.update_item(
            Key=unsubscribe_item_key(ORG_A, sink_id, ADDRESS),
            UpdateExpression="SET unsubscribed_at = :at",
            ExpressionAttributeValues={":at": left_at},
        )
        return left_at

    def mailed_token(self) -> str:
        """Read the token from the last mailed link.

        Returns:
            The token.
        """
        link = f"{API_URL}{UNSUBSCRIBE_PATH}#"
        return self.links.sent[-1].text.partition(link)[2].split()[0]


@pytest.fixture
def service(table: Table, monkeypatch: pytest.MonkeyPatch) -> Iterator[Service]:
    """Serve the app over the table with both mailers faked.

    Args:
        table: The created single table.
        monkeypatch: The pytest monkeypatch fixture.

    Yields:
        The service.
    """
    monkeypatch.setenv("ENVELOPE_MASTER_KEY", MASTER_KEY)
    reset_settings_cache()
    settings = get_settings()
    recipients = email_recipient_repository(settings)
    confirmations, links, cap = FakeEmailSender(), FakeEmailSender(), FakeSendCap()
    sender = "alerts@watchlamp.dev"
    app = build_app()
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_mailer] = lambda: ConfirmationMailer(
        repository=recipients, sender=confirmations, from_address=sender, api_url=API_URL, cap=FakeSendCap()
    )
    app.dependency_overrides[get_resubscribe_mailer] = lambda: ResubscribeMailer(
        unsubscribes=email_unsubscribe_repository(settings),
        recipients=recipients,
        sender=links,
        from_address=sender,
        api_url=API_URL,
        cap=cap,
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        yield Service(client, table, confirmations, links, cap)
    reset_settings_cache()


def _leave_token(sink_id: str, address: str = ADDRESS, org_id: str = ORG_A) -> str:
    """Issue an unsubscribe token under the app's key.

    Args:
        sink_id: The sink.
        address: The recipient.
        org_id: The org.

    Returns:
        The token.
    """
    return issue_token(unsubscribe_key(get_settings()), org_id, sink_id, address)


def _return_token(  # noqa: PLR0913
    sink_id: str,
    left_at: str,
    *,
    age: timedelta = timedelta(),
    address: str = ADDRESS,
    org_id: str = ORG_A,
    key: bytes | None = None,
) -> str:
    """Issue a resubscribe token.

    Args:
        sink_id: The sink.
        left_at: When the address left.
        age: How long ago the token was issued.
        address: The address.
        org_id: The org.
        key: The signing key, the app's when omitted.

    Returns:
        The token.
    """
    return issue_resubscribe_token(
        key or resubscribe_key(get_settings()),
        org_id,
        sink_id,
        address,
        left_at=left_at,
        issued_at=timestamp(datetime.now(UTC) - age),
    )


@pytest.mark.parametrize("spelling", [ADDRESS, "OnCall@example.com"])
def test_a_new_sink_does_not_reach_someone_who_left(service: Service, spelling: str) -> None:
    """Every later sink naming the address, in any case, shows it unsubscribed and mails no confirmation."""
    service.post(_leave_token(service.create_sink(ADDRESS)))
    service.confirmations.sent.clear()

    later = service.create_sink(spelling, OTHER)

    assert service.statuses(later) == {spelling: "unsubscribed", OTHER: "pending"}
    assert [message.recipients for message in service.confirmations.sent] == [(OTHER,)]
    resend = service.client.post(
        f"{SINKS}/{later}/recipients/resend", json={"address": spelling}, headers=auth_headers(ORG_A)
    )
    assert (resend.status_code, resend.json()["error_code"]) == (409, "RECIPIENT_UNSUBSCRIBED")


def test_adding_someone_who_left_to_a_sink_mails_nothing(service: Service) -> None:
    """Changing a sink to name the address does not ask it to confirm again."""
    service.post(_leave_token(service.create_sink(ADDRESS)))
    later = service.create_sink(OTHER)
    service.confirmations.sent.clear()

    changed = service.client.patch(
        f"{SINKS}/{later}", json={"version": 1, "config": {"recipients": [ADDRESS]}}, headers=auth_headers(ORG_A)
    )

    assert changed.status_code == 200, changed.text
    assert service.confirmations.sent == []


def test_leaving_one_org_leaves_the_others_alone(service: Service) -> None:
    """Another org's sink still asks the address to confirm."""
    service.post(_leave_token(service.create_sink(ADDRESS)))
    service.confirmations.sent.clear()

    elsewhere = service.create_sink(ADDRESS, org_id=ORG_B)

    assert service.statuses(elsewhere, ORG_B) == {ADDRESS: "pending"}
    assert len(service.confirmations.sent) == 1


def test_a_misclick_can_be_undone_once(service: Service) -> None:
    """The page's undo restores every sink the address left, keeps its confirmation, and is then spent."""
    first, second = service.create_sink(ADDRESS), service.create_sink(ADDRESS)
    service.table.update_item(
        Key={"PK": f"ORG#{ORG_A}", "SK": _recipient_sk(service.table)},
        UpdateExpression="SET #status = :confirmed",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={":confirmed": "confirmed"},
    )
    service.post(_leave_token(first))
    answer = service.post(_leave_token(second)).json()
    assert answer["unsubscribed"] is True
    assert service.statuses(first) == service.statuses(second) == {ADDRESS: "unsubscribed"}

    undone = service.post(answer["resubscribe_token"], "resubscribe")

    assert (undone.status_code, undone.json()) == (200, {"unsubscribed": False, "resubscribe_token": None})
    assert service.statuses(first) == service.statuses(second) == {ADDRESS: "confirmed"}
    assert service.post(answer["resubscribe_token"], "resubscribe").status_code == 400
    service.post(_leave_token(first))
    assert service.post(answer["resubscribe_token"], "resubscribe").status_code == 400
    assert service.statuses(first) == {ADDRESS: "unsubscribed"}


def _recipient_sk(table: Table) -> str:
    """Find the sort key of the only confirmation record.

    Args:
        table: The single table.

    Returns:
        The sort key.
    """
    keys = [str(item["SK"]) for item in table.scan()["Items"] if "token_hash" in item]
    assert len(keys) == 1
    return keys[0]


def test_the_undo_window_runs_from_the_first_unsubscribe(service: Service) -> None:
    """An hour on, neither the same link nor another sink's old link gets an undo."""
    first, second = service.create_sink(ADDRESS), service.create_sink(ADDRESS)
    assert service.post(_leave_token(first)).json()["resubscribe_token"]
    service.backdate(first, timedelta(minutes=59))
    assert service.post(_leave_token(first)).json()["resubscribe_token"]
    service.backdate(first, timedelta(minutes=61))

    for sink_id in (first, second):
        answer = service.post(_leave_token(sink_id))
        assert (answer.status_code, answer.json()) == (200, {"unsubscribed": True, "resubscribe_token": None})


def test_one_click_never_returns_a_token(service: Service) -> None:
    """The mail client's endpoint answers only that it worked."""
    token = _leave_token(service.create_sink(ADDRESS))

    assert service.client.post(f"{ONE_CLICK_PATH}?token={token}").json() == {"unsubscribed": True}


def test_neither_token_passes_for_the_other(service: Service) -> None:
    """Each action refuses the other's token, by its shape and by its key."""
    sink_id = service.create_sink(ADDRESS)
    leave = _leave_token(sink_id)
    back = service.post(leave).json()["resubscribe_token"]
    left_at = email_unsubscribe_repository(get_settings()).records(ORG_A)[0].unsubscribed_at

    assert parse_token(back) is None
    assert parse_resubscribe_token(leave) is None
    assert parse_resubscribe_token(f"r.{leave}") is None
    assert service.post(back).status_code == 400
    assert service.client.post(f"{ONE_CLICK_PATH}?token={back}").status_code == 400
    assert service.post(leave, "resubscribe").status_code == 400
    wrong_key = _return_token(sink_id, left_at, key=unsubscribe_key(get_settings()))
    assert service.post(wrong_key, "resubscribe").status_code == 400
    assert service.statuses(sink_id) == {ADDRESS: "unsubscribed"}


def test_a_resubscribe_token_is_bound_and_expires(service: Service) -> None:
    """It works only for its org, address and unsubscribe, for an hour, and refusals read alike."""
    sink_id = service.create_sink(ADDRESS, OTHER)
    service.post(_leave_token(sink_id))
    service.post(_leave_token(sink_id, OTHER))
    left_at = service.backdate(sink_id, timedelta(hours=3))
    good = _return_token(sink_id, left_at)
    fields, _, signature = good.removeprefix("r.").partition(".")
    earlier = _return_token(sink_id, left_at, age=timedelta(minutes=30))
    bad = [
        "r.",
        "r.PROBE",
        "r.PROBE.PROBE",
        "r.\u00e9.\u00e9",
        f"r.{'P' * 5000}",
        f"r.{fields}.{'B' if signature[0] == 'A' else 'A'}{signature[1:]}",
        f"r.{earlier.removeprefix('r.').partition('.')[0]}.{signature}",
        _return_token(sink_id, left_at, age=timedelta(minutes=61)),
        _return_token(sink_id, timestamp(datetime.now(UTC) - timedelta(hours=4))),
        _return_token(sink_id, left_at, address=OTHER),
        _return_token(sink_id, left_at, address="stranger@example.com"),
        _return_token(sink_id, left_at, org_id=ORG_B),
    ]

    answers = [service.post(token, "resubscribe") for token in bad]

    assert [answer.status_code for answer in answers] == [400] * len(bad)
    assert {answer.json()["error_code"] for answer in answers} == {"INVALID_LINK"}
    assert service.statuses(sink_id) == {ADDRESS: "unsubscribed", OTHER: "unsubscribed"}
    assert service.post(good, "resubscribe").status_code == 200
    assert service.statuses(sink_id) == {ADDRESS: "pending", OTHER: "unsubscribed"}


def test_leaving_again_outlives_an_earlier_token(service: Service) -> None:
    """A token issued before a later unsubscribe through another sink cannot undo it."""
    first, second = service.create_sink(ADDRESS), service.create_sink(ADDRESS)
    early = service.post(_leave_token(first)).json()["resubscribe_token"]
    service.post(_leave_token(second))

    assert service.post(early, "resubscribe").status_code == 400
    assert service.statuses(first) == {ADDRESS: "unsubscribed"}


def test_after_the_window_a_link_is_mailed_to_the_address(service: Service) -> None:
    """The request answers nothing useful; the link goes to the unsubscribed address, works once and expires."""
    sink_id = service.create_sink(ADDRESS, OTHER)
    service.post(_leave_token(sink_id))
    service.backdate(sink_id, timedelta(days=30))

    answer = service.post(_leave_token(sink_id), "email_link")

    assert (answer.status_code, answer.json()) == (200, UNIFORM)
    assert [message.recipients for message in service.links.sent] == [(ADDRESS,)]
    assert service.cap.taken == [(ORG_A, 1)]
    assert service.statuses(sink_id)[ADDRESS] == "unsubscribed"
    token = service.mailed_token()
    assert f"{API_URL}{UNSUBSCRIBE_PATH}#{token}" in service.links.sent[0].html
    assert service.post(token, "resubscribe").status_code == 200
    assert service.statuses(sink_id)[ADDRESS] == "pending"
    assert service.post(token, "resubscribe").status_code == 400


def test_a_deleted_sinks_link_still_opts_back_in(service: Service) -> None:
    """Someone who left can return with the old email even though its sink is gone."""
    sink_id = service.create_sink(ADDRESS)
    service.post(_leave_token(sink_id))
    service.backdate(sink_id, timedelta(days=30))
    assert service.client.delete(f"{SINKS}/{sink_id}", headers=auth_headers(ORG_A)).status_code == 204

    service.post(_leave_token(sink_id), "email_link")

    assert service.post(service.mailed_token(), "resubscribe").status_code == 200
    assert service.statuses(service.create_sink(ADDRESS)) == {ADDRESS: "pending"}


def test_asking_for_a_link_always_answers_the_same(service: Service) -> None:
    """Bad tokens and addresses that never left get the answer a mailed link gets, and no email."""
    sink_id = service.create_sink(ADDRESS, OTHER)
    service.post(_leave_token(sink_id))
    back = _return_token(sink_id, timestamp(datetime.now(UTC)))
    unmailed = [
        "",
        "junk",
        f"{_leave_token(sink_id)}x",
        back,
        _leave_token(sink_id, OTHER),
        _leave_token(sink_id, "stranger@example.com"),
        _leave_token("no-such-sink"),
    ]

    answers = [service.post(token, "email_link") for token in unmailed]
    assert service.links.sent == []
    answers.append(service.post(_leave_token(sink_id), "email_link"))
    assert len(service.links.sent) == 1
    answers.append(service.post(_leave_token(sink_id), "email_link"))

    assert {answer.status_code for answer in answers} == {200}
    assert [answer.json() for answer in answers] == [UNIFORM] * len(answers)
    assert len(service.links.sent) == 1


def test_without_a_master_key_asking_for_a_link_fails_the_same(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even a malformed token is told links cannot be checked."""
    token = _leave_token(service.create_sink(ADDRESS))
    monkeypatch.delenv("ENVELOPE_MASTER_KEY")
    reset_settings_cache()

    assert [service.post(value, "email_link").status_code for value in (token, "junk")] == [503, 503]


@pytest.mark.parametrize(
    "error", [PermanentDeliveryError("no", disable_sink=False), TransientDeliveryError("later"), None]
)
def test_a_link_is_mailed_at_most_hourly(service: Service, error: Exception | None) -> None:
    """The cooldown spans the org's sinks, holds after a failed send, spends no allowance and then ends."""
    first, second = service.create_sink(ADDRESS), service.create_sink(ADDRESS)
    service.post(_leave_token(first))
    service.post(_leave_token(second))
    service.links.error = error
    assert service.post(_leave_token(first), "email_link").json() == UNIFORM
    service.links.error = None
    service.links.sent.clear()

    for sink_id in (first, second):
        assert service.post(_leave_token(sink_id), "email_link").json() == UNIFORM
    assert service.links.sent == []
    assert service.cap.taken == [(ORG_A, 1)]

    service.table.update_item(
        Key=unsubscribe_item_key(ORG_A, first, ADDRESS),
        UpdateExpression="SET resubscribe_mailed_at = :at",
        ExpressionAttributeValues={":at": timestamp(datetime.now(UTC) - timedelta(minutes=61))},
    )
    service.post(_leave_token(second), "email_link")
    assert len(service.links.sent) == 1


def test_a_link_is_not_mailed_past_the_orgs_allowance(service: Service) -> None:
    """With the day's allowance spent nothing is mailed, and the answer does not say so."""
    sink_id = service.create_sink(ADDRESS)
    service.post(_leave_token(sink_id))
    service.cap.remaining = 0

    assert service.post(_leave_token(sink_id), "email_link").json() == UNIFORM
    assert service.links.sent == []


@pytest.mark.parametrize("reason", ["bounce", "complaint"])
def test_no_link_is_mailed_to_an_address_that_bounced_or_complained(
    service: Service, reason: UnconfirmedReason
) -> None:
    """The refusal is silent."""
    sink_id = service.create_sink(ADDRESS)
    now = datetime.now(UTC)
    email_recipient_repository(get_settings()).mark_sent(ORG_A, ADDRESS, token_hash=hash_secret("s"), sent_at=now)
    assert email_feedback_repository(get_settings()).unconfirm(ORG_A, ADDRESS, reason=reason, reported_at=now)
    service.post(_leave_token(sink_id))

    assert service.post(_leave_token(sink_id), "email_link").json() == UNIFORM
    assert service.links.sent == []
    assert service.cap.taken == []


def test_logs_never_hold_a_resubscribe_token(service: Service) -> None:
    """Neither using a token, failing to mail one, nor refusing one records it or the address."""
    sink_id = service.create_sink(ADDRESS)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(lambda record: not record.name.startswith("httpx"))
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        token = service.post(_leave_token(sink_id)).json()["resubscribe_token"]
        service.links.error = TransientDeliveryError("later")
        service.post(_leave_token(sink_id), "email_link")
        service.client.post(UNSUBSCRIBE_PATH, json={"token": [token], "action": "resubscribe"})
        service.post(f"{token}x", "resubscribe")
        service.post(token, "resubscribe")
    finally:
        root.removeHandler(handler)
        root.setLevel(level)

    written = stream.getvalue()
    assert "resubscribe email failed" in written
    for private in (*token.removeprefix("r.").split("."), ADDRESS):
        assert private not in written


def test_the_page_offers_the_way_back(service: Service) -> None:
    """The page knows a resubscribe link by its prefix and posts all three actions."""
    page = service.client.get(UNSUBSCRIBE_PATH).text

    assert "token.startsWith('r.')" in page
    for action in ("'unsubscribe'", "'resubscribe'", "'email_link'"):
        assert action in page
    for placeholder in ("RESUBSCRIBE_PREFIX", "UNSUBSCRIBE_PATH", "TOKEN_PARAMETER"):
        assert placeholder not in page
