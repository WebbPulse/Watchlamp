"""Creating, listing, resending, revoking and accepting invites."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from app.domains.alerts.email_confirmations import email_recipient_repository
from app.domains.alerts.registry import PermanentDeliveryError, TransientDeliveryError
from app.domains.orgs.invite_mail import INVITE_TTL, MAIL_COOLDOWN
from app.domains.orgs.router import get_service
from app.settings import get_settings, reset_settings_cache

if TYPE_CHECKING:
    from collections.abc import Callable

    from mypy_boto3_dynamodb.service_resource import Table

    from tests.domains.orgs.conftest import OrgWorld


def _invite(world: OrgWorld, email: str = "bob@acme.dev", **fields: str) -> dict[str, Any]:
    response = world.call("ada", "POST", "/invites", body={"email": email, **fields})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _refused(world: OrgWorld, email: str) -> tuple[int, str]:
    response = world.call("ada", "POST", "/invites", body={"email": email})
    return response.status_code, response.json()["error_code"]


def _accept(world: OrgWorld, name: str, token: str) -> tuple[int, str | None]:
    response = world.call(name, "POST", "/invites/accept", body={"token": token})
    return response.status_code, response.json().get("error_code")


@pytest.fixture
def later(world: OrgWorld) -> Callable[[timedelta], None]:
    """Return a function that moves the service's clock forward.

    Args:
        world: The API whose service is replaced.

    Returns:
        The function, taking how far to move.
    """

    def move(by: timedelta) -> None:
        """Serve every later request that far in the future.

        Args:
            by: How far.
        """
        moment = datetime.now(UTC) + by
        app: Any = world.client.app
        app.dependency_overrides[get_service] = lambda: replace(get_service(world.sender), clock=lambda: moment)

    return move


def test_an_invite_is_emailed_listed_and_never_shows_its_token(world: OrgWorld, table: Table) -> None:
    created = _invite(world, "Bob@Acme.dev", role="owner")

    message = world.sender.sent[0]
    token = world.token()
    listed = world.call("ada", "GET", "/invites")
    assert (message.recipients, message.org_id) == (("bob@acme.dev",), "org-ada")
    assert "ada@acme.dev invited" in message.text
    assert (created["email"], created["role"], created["invited_by"]) == ("bob@acme.dev", "owner", "ada")
    assert created["last_sent_at"] is not None
    assert listed.json()["items"] == [created]
    assert "token" not in listed.text
    secret = token.partition(".")[2]
    assert secret
    assert secret not in listed.text
    assert secret not in str(table.scan()["Items"])


def test_accepting_joins_the_org_and_uses_the_invite_up(world: OrgWorld) -> None:
    world.account("bob")
    _invite(world)
    token = world.token()

    response = world.call("bob", "POST", "/invites/accept", body={"token": token})

    assert response.json() == {"org_id": "org-ada", "role": "member"}
    assert world.org_of("bob") == "org-ada"
    assert world.call("ada", "GET", "/invites").json()["items"] == []
    assert world.orgs.member("org-bob", "bob") is not None
    assert _accept(world, "bob", token) == (400, "INVALID_INVITE")


def test_an_account_cannot_accept_an_invite_to_another_address(world: OrgWorld) -> None:
    world.account("eve")
    _invite(world)

    assert _accept(world, "eve", world.token()) == (403, "WRONG_ACCOUNT")
    assert world.org_of("eve") == "org-eve"


def test_forged_and_malformed_tokens_are_refused_alike(world: OrgWorld) -> None:
    world.account("bob")
    _invite(world)
    subject = world.token().partition(".")[0]

    for token in (f"{subject}.forged", "", "nonsense", "x" * 1025, "!!.secret"):
        assert _accept(world, "bob", token) == (400, "INVALID_INVITE")


def test_an_expired_invite_is_refused_and_not_listed(world: OrgWorld, later: Callable[[timedelta], None]) -> None:
    world.account("bob")
    _invite(world)
    later(INVITE_TTL + timedelta(seconds=1))

    assert _accept(world, "bob", world.token()) == (400, "INVALID_INVITE")
    assert world.call("ada", "GET", "/invites").json()["items"] == []


def test_a_revoked_invite_is_refused(world: OrgWorld) -> None:
    world.account("bob")
    created = _invite(world)

    assert world.call("ada", "DELETE", f"/invites/{created['invite_id']}").status_code == 204

    assert _accept(world, "bob", world.token()) == (400, "INVALID_INVITE")
    assert world.call("ada", "DELETE", f"/invites/{created['invite_id']}").status_code == 404
    assert _refused(world, "bob@acme.dev") == (429, "RESEND_COOLDOWN")


def test_resending_waits_then_replaces_the_link(world: OrgWorld, later: Callable[[timedelta], None]) -> None:
    world.account("bob")
    created = _invite(world)
    path, first = f"/invites/{created['invite_id']}/resend", world.token()

    early = world.call("ada", "POST", path)
    later(MAIL_COOLDOWN + timedelta(seconds=1))
    resent = world.call("ada", "POST", path)

    assert (early.status_code, early.json()["error_code"]) == (429, "RESEND_COOLDOWN")
    assert 0 < int(early.headers["Retry-After"]) <= MAIL_COOLDOWN.total_seconds()
    assert resent.status_code == 200, resent.text
    assert resent.json()["expires_at"] > created["expires_at"]
    assert _accept(world, "bob", first) == (400, "INVALID_INVITE")
    assert _accept(world, "bob", world.token())[0] == 200


def test_another_org_cannot_touch_an_invite(world: OrgWorld) -> None:
    world.account("eve")
    created = _invite(world)

    for method, path in (("DELETE", ""), ("POST", "/resend")):
        response = world.call("eve", method, f"/invites/{created['invite_id']}{path}")
        assert (response.status_code, response.json()["error_code"]) == (404, "NOT_FOUND")
    assert world.call("eve", "GET", "/invites").json()["items"] == []
    assert len(world.sender.sent) == 1


def test_pending_invites_count_against_the_seat_limit(world: OrgWorld) -> None:
    world.set_plan("org-ada", "starter")
    _invite(world, "bob@acme.dev")
    _invite(world, "cat@acme.dev")

    assert _refused(world, "dan@acme.dev") == (403, "PLAN_LIMIT_EXCEEDED")
    assert len(world.sender.sent) == 2


def test_the_seat_limit_holds_when_accepting(world: OrgWorld) -> None:
    world.account("bob")
    _invite(world)
    world.set_plan("org-ada", "free")

    assert _accept(world, "bob", world.token()) == (403, "PLAN_LIMIT_EXCEEDED")
    assert world.org_of("bob") == "org-bob"
    world.set_plan("org-ada", "business")
    assert _accept(world, "bob", world.token())[0] == 200


def test_the_free_plan_has_one_seat(world: OrgWorld) -> None:
    world.set_plan("org-ada", "free")

    assert _refused(world, "bob@acme.dev") == (403, "PLAN_LIMIT_EXCEEDED")


def test_members_and_pending_addresses_are_not_invited_twice(world: OrgWorld) -> None:
    _invite(world)

    assert _refused(world, "BOB@acme.dev") == (409, "ALREADY_INVITED")
    assert _refused(world, "ada@acme.dev") == (409, "ALREADY_MEMBER")


def test_a_reserved_or_malformed_address_is_refused(world: OrgWorld) -> None:
    assert _refused(world, "bob@acme.test") == (422, "INVALID_EMAIL")
    assert world.call("ada", "POST", "/invites", body={"email": "not an address"}).status_code == 422
    assert world.sender.sent == []


def test_an_address_that_reported_spam_is_not_emailed(world: OrgWorld) -> None:
    recipients = email_recipient_repository(get_settings())
    recipients.put(
        {
            "PK": "ORG#org-ada",
            "SK": "EMAILRCPT#bob@acme.dev",
            "address": "bob@acme.dev",
            "status": "pending",
            "unconfirmed_reason": "complaint",
        }
    )

    assert _refused(world, "bob@acme.dev") == (409, "RECIPIENT_COMPLAINED")
    assert world.sender.sent == []


def test_a_refused_send_keeps_the_invite_and_can_be_retried_at_once(world: OrgWorld) -> None:
    world.sender.error = PermanentDeliveryError("rejected", disable_sink=False)
    created = _invite(world)
    path = f"/invites/{created['invite_id']}/resend"
    failed = world.call("ada", "POST", path)
    world.sender.error = None

    assert created["last_sent_at"] is None
    assert (failed.status_code, failed.json()["error_code"]) == (502, "EMAIL_SEND_FAILED")
    assert world.call("ada", "POST", path).json()["last_sent_at"] is not None


def test_a_send_that_may_have_gone_out_keeps_the_wait(world: OrgWorld) -> None:
    world.sender.error = TransientDeliveryError("timed out")
    created = _invite(world)

    response = world.call("ada", "POST", f"/invites/{created['invite_id']}/resend")

    assert response.json()["error_code"] == "RESEND_COOLDOWN"


def test_the_daily_email_cap_stops_invites(world: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERT_EMAIL_DAILY_CAP", "1")
    reset_settings_cache()
    _invite(world)

    assert _refused(world, "cat@acme.dev") == (429, "EMAIL_CAP_REACHED")
    assert _refused(world, "cat@acme.dev") == (429, "EMAIL_CAP_REACHED")


def test_no_invite_is_stored_when_email_is_not_configured(world: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERT_EMAIL_FROM", "")
    reset_settings_cache()

    assert _refused(world, "bob@acme.dev") == (503, "EMAIL_UNAVAILABLE")
    assert world.call("ada", "GET", "/invites").json()["items"] == []
