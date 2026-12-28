"""Email verification and password reset through the mounted issuer, with no email ever sent."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity.email import (
    EmailSendFailed,
    RecipientNotAllowed,
    RecordingEmailSender,
    render_password_changed,
    render_password_reset,
    render_registration_notice,
    render_verification,
)
from webbpulse.identity.glue import create_identity_tables, dynamo_stores
from webbpulse.identity.router import RESET_EMAIL_LIMIT, RESET_IP_LIMIT, VERIFY_EMAIL_LIMIT, VERIFY_IP_LIMIT
from webbpulse.identity.storage import CredentialRecord
from webbpulse.security import hash_password

from app.domains.identity import mail, router
from app.domains.identity.hooks import WatchlampIdentityHooks
from app.domains.identity.router import build_identity_settings
from app.domains.identity.users import WatchlampUser
from app.settings import get_settings
from app.wiring import build_app

if TYPE_CHECKING:
    from collections.abc import Iterator

    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource

PREFIX: Final = "watchlamp-test"
DASHBOARD: Final = "https://app.watchlamp.test"
OWNER: Final = "owner@example.com"
STRANGER: Final = "stranger@example.com"
OLD_PASSWORD: Final = "a long enough old password"  # noqa: S105
NEW_PASSWORD: Final = "a long enough new password"  # noqa: S105
INVALID_LINK: Final = "INVALID_LINK"


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> RecordingEmailSender:
    """Record the mail the per-address cap lets through, and answer requests without the timing floor.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The recorder.
    """
    sender = RecordingEmailSender()
    monkeypatch.setenv("IDENTITY_FRONTEND_BASE_URL", DASHBOARD)
    monkeypatch.setenv("IDENTITY_PRODUCT_NAME", "Watchlamp")
    monkeypatch.setenv("IDENTITY_EMAIL_REQUEST_MIN_SECONDS", "0")
    monkeypatch.setattr(
        router, "identity_email_sender", lambda _identity, settings: mail.capped_email_sender(sender, settings)
    )
    return sender


@pytest.fixture
def issuer(outbox: RecordingEmailSender, dynamodb_resource: DynamoDBServiceResource) -> Iterator[TestClient]:
    """Serve the application over mocked identity tables.

    Args:
        outbox: The recorder standing in for SES.
        dynamodb_resource: The mocked DynamoDB service resource.

    Yields:
        A test client over the whole surface.
    """
    _ = outbox
    create_identity_tables(dynamodb_resource.meta.client, PREFIX)
    with TestClient(build_app(), base_url="https://testserver") as client:
        yield client


@pytest.fixture
def owner_id(issuer: TestClient) -> str:
    """Create an unverified account with a password.

    Args:
        issuer: The served application, whose tables hold the account.

    Returns:
        The account's id.
    """
    _ = issuer
    user_id = str(_hooks().create_user(email=OWNER, attributes={"email_verified": False})["id"])
    dynamo_stores(PREFIX).require_credentials().put(
        CredentialRecord(
            user_id=user_id,
            credential_type="password",
            secret=hash_password(OLD_PASSWORD),
            created_at="2026-12-27T00:00:00Z",
            updated_at="2026-12-27T00:00:00Z",
        )
    )
    return user_id


def _hooks() -> WatchlampIdentityHooks:
    """Build the hooks over the mocked users table.

    Returns:
        The hooks.
    """
    return WatchlampIdentityHooks(model=WatchlampUser, prefix=PREFIX)


def _post(client: TestClient, path: str, **body: str) -> Response:
    """Post one identity request.

    Args:
        client: The client.
        path: The path under the issuer.
        **body: The JSON body.

    Returns:
        The response.
    """
    return client.post(f"/api/auth{path}", json=body)


def _token(outbox: RecordingEmailSender, page: str) -> str:
    """Read the token out of the last link mailed to the owner.

    Args:
        outbox: The recorder.
        page: The dashboard page the link must open.

    Returns:
        The token.
    """
    message = outbox.last_for(OWNER)
    assert message is not None
    match = re.search(rf"{re.escape(DASHBOARD)}{page}\?token=([\w.~%-]+)", message.text)
    assert match is not None
    return match.group(1)


def _expire_links(resource: DynamoDBServiceResource) -> None:
    """Move every stored link's expiry into the past.

    Args:
        resource: The mocked DynamoDB service resource.
    """
    table = resource.Table(f"{PREFIX}-identity-tokens")
    items = table.scan()["Items"]
    assert items
    for item in items:
        table.put_item(Item={**item, "expires_at": 1})


def _assert_dead_link(response: Response) -> None:
    """Assert the one answer every link that no longer works gets.

    Args:
        response: The confirm response.
    """
    assert response.status_code == 400
    assert response.json()["error_code"] == INVALID_LINK


def test_a_verification_link_verifies_the_address_once(
    issuer: TestClient, owner_id: str, outbox: RecordingEmailSender
) -> None:
    assert _post(issuer, "/verify-email", email=OWNER).json() == {"sent": True}
    token = _token(outbox, "/verify-email")

    assert _post(issuer, "/verify-email/confirm", token=token).status_code == 200

    assert (_hooks().load_user_by_id(owner_id) or {})["email_verified"] is True
    _assert_dead_link(_post(issuer, "/verify-email/confirm", token=token))


def test_a_reset_link_sets_the_password_once_and_ends_every_session(
    issuer: TestClient, owner_id: str, outbox: RecordingEmailSender
) -> None:
    _hooks().mark_email_verified(owner_id)
    assert _post(issuer, "/login", email=OWNER, password=OLD_PASSWORD).status_code == 200
    session = dict(issuer.cookies)
    assert _post(issuer, "/reset", email=OWNER).status_code == 200
    token = _token(outbox, "/reset-password")

    assert _post(issuer, "/reset/confirm", token=token, new_password=NEW_PASSWORD).json() == {"reset": True}

    issuer.cookies.update(session)
    assert _post(issuer, "/refresh").status_code == 401
    issuer.cookies.clear()
    assert _post(issuer, "/login", email=OWNER, password=OLD_PASSWORD).status_code == 401
    assert _post(issuer, "/login", email=OWNER, password=NEW_PASSWORD).status_code == 200
    _assert_dead_link(_post(issuer, "/reset/confirm", token=token, new_password=OLD_PASSWORD))


@pytest.mark.usefixtures("owner_id")
@pytest.mark.parametrize(
    ("request_path", "page", "body"),
    [("/verify-email", "/verify-email", {}), ("/reset", "/reset-password", {"new_password": NEW_PASSWORD})],
)
def test_an_expired_link_is_refused(  # noqa: PLR0913, PLR0917
    issuer: TestClient,
    outbox: RecordingEmailSender,
    dynamodb_resource: DynamoDBServiceResource,
    request_path: str,
    page: str,
    body: dict[str, str],
) -> None:
    _post(issuer, request_path, email=OWNER)
    token = _token(outbox, page)
    _expire_links(dynamodb_resource)

    _assert_dead_link(_post(issuer, f"{request_path}/confirm", token=token, **body))


@pytest.mark.usefixtures("owner_id")
def test_a_verification_link_cannot_reset_a_password(issuer: TestClient, outbox: RecordingEmailSender) -> None:
    _post(issuer, "/verify-email", email=OWNER)

    token = _token(outbox, "/verify-email")

    _assert_dead_link(_post(issuer, "/reset/confirm", token=token, new_password=NEW_PASSWORD))


@pytest.mark.usefixtures("owner_id")
@pytest.mark.parametrize("path", ["/verify-email", "/reset"])
def test_a_request_answers_alike_whether_or_not_the_address_has_an_account(
    issuer: TestClient, outbox: RecordingEmailSender, path: str
) -> None:
    known = _post(issuer, path, email=OWNER)
    unknown = _post(issuer, path, email=STRANGER)

    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    assert known.status_code == 200
    assert outbox.last_for(OWNER) is not None
    assert outbox.last_for(STRANGER) is None


@pytest.mark.usefixtures("owner_id", "rate_limits")
@pytest.mark.parametrize(("path", "limit"), [("/verify-email", VERIFY_EMAIL_LIMIT), ("/reset", RESET_EMAIL_LIMIT)])
def test_one_address_is_mailed_only_up_to_the_limit(
    issuer: TestClient, outbox: RecordingEmailSender, path: str, limit: tuple[int, int]
) -> None:
    allowed, _ = limit

    statuses = [_post(issuer, path, email=OWNER).status_code for _ in range(allowed + 1)]

    assert statuses == [200] * allowed + [429]
    assert len(outbox.sent) == allowed


@pytest.mark.usefixtures("rate_limits")
@pytest.mark.parametrize(("path", "limit"), [("/verify-email", VERIFY_IP_LIMIT), ("/reset", RESET_IP_LIMIT)])
def test_one_caller_cannot_work_through_many_addresses(issuer: TestClient, path: str, limit: tuple[int, int]) -> None:
    allowed, _ = limit

    statuses = [_post(issuer, path, email=f"user{n}@example.com").status_code for n in range(allowed + 1)]

    assert statuses == [200] * allowed + [429]


@pytest.mark.usefixtures("owner_id", "rate_limits")
def test_an_address_is_mailed_no_more_links_than_its_cap_and_the_answer_does_not_say_so(
    issuer: TestClient, outbox: RecordingEmailSender
) -> None:
    requests = ["/verify-email"] * VERIFY_EMAIL_LIMIT[0] + ["/reset"] * RESET_EMAIL_LIMIT[0]
    assert len(requests) > mail.REQUESTED_MAIL_PER_ADDRESS

    known = [_post(issuer, path, email=OWNER) for path in requests]
    unknown = [_post(issuer, path, email=STRANGER) for path in requests]

    assert [sent.to for sent in outbox.sent] == [OWNER] * mail.REQUESTED_MAIL_PER_ADDRESS
    assert {response.status_code for response in known} == {200}
    assert [(response.status_code, response.json()) for response in known] == [
        (response.status_code, response.json()) for response in unknown
    ]


def test_registration_stays_closed_and_mails_nobody(issuer: TestClient, outbox: RecordingEmailSender) -> None:
    response = _post(issuer, "/register", email=STRANGER, password=NEW_PASSWORD)

    assert response.status_code == 403
    assert response.json()["error_code"] == "REGISTRATION_DISABLED"
    assert outbox.last_for(STRANGER) is None
    assert _hooks().load_user_by_email(STRANGER) is None


@pytest.mark.parametrize("path", ["/email/change", "/email/change/confirm"])
def test_sign_in_address_changes_are_not_served(issuer: TestClient, path: str) -> None:
    assert _post(issuer, path, email=STRANGER).status_code == 404


class FakeSes:
    """Records `SendEmail` requests."""

    def __init__(self) -> None:
        """Start with no requests."""
        self.requests: list[dict[str, Any]] = []

    def send_email(self, **kwargs: Any) -> dict[str, str]:
        """Record one request.

        Args:
            **kwargs: The request.

        Returns:
            An SES response.
        """
        self.requests.append(kwargs)
        return {"MessageId": "ses-1"}


@pytest.mark.usefixtures("rate_limits")
def test_mail_goes_through_ses_from_the_configured_address(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = FakeSes()
    monkeypatch.setattr("boto3.client", lambda _service: ses)
    monkeypatch.setenv("IDENTITY_EMAIL_FROM", "no-reply@watchlamp.dev")
    monkeypatch.setenv("IDENTITY_SES_CONFIGURATION_SET", "watchlamp-test-alert-email")
    settings = build_identity_settings(get_settings())
    sender = mail.identity_email_sender(settings, get_settings())

    sender.send(render_password_reset(settings, to=OWNER, link=DASHBOARD, expiry="1 hour"))

    assert [(sent["FromEmailAddress"], sent["ConfigurationSetName"], sent["Destination"]) for sent in ses.requests] == [
        ("no-reply@watchlamp.dev", "watchlamp-test-alert-email", {"ToAddresses": [OWNER]})
    ]


@pytest.mark.usefixtures("rate_limits")
def test_one_address_past_its_cap_never_reaches_ses_and_others_still_do(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = FakeSes()
    monkeypatch.setattr("boto3.client", lambda _service: ses)
    monkeypatch.setenv("IDENTITY_EMAIL_FROM", "no-reply@watchlamp.dev")
    settings = build_identity_settings(get_settings())
    sender = mail.identity_email_sender(settings, get_settings())
    requested = [
        render_verification(settings, to=OWNER, link=DASHBOARD, expiry="1 day"),
        render_password_reset(settings, to=OWNER.upper(), link=DASHBOARD, expiry="1 hour"),
        render_registration_notice(settings, to=OWNER, link=DASHBOARD),
    ]

    accepted = [bool(sender.send(requested[n % len(requested)])) for n in range(mail.REQUESTED_MAIL_PER_ADDRESS + 1)]
    sender.send(render_password_reset(settings, to=STRANGER, link=DASHBOARD, expiry="1 hour"))

    assert accepted == [True] * mail.REQUESTED_MAIL_PER_ADDRESS + [False]
    assert len(ses.requests) == mail.REQUESTED_MAIL_PER_ADDRESS + 1
    assert ses.requests[-1]["Destination"] == {"ToAddresses": [STRANGER]}


@pytest.mark.usefixtures("rate_limits")
def test_a_flood_of_links_cannot_silence_a_password_change_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = FakeSes()
    monkeypatch.setattr("boto3.client", lambda _service: ses)
    monkeypatch.setenv("IDENTITY_EMAIL_FROM", "no-reply@watchlamp.dev")
    settings = build_identity_settings(get_settings())
    sender = mail.identity_email_sender(settings, get_settings())
    link = render_password_reset(settings, to=OWNER, link=DASHBOARD, expiry="1 hour")
    notice = render_password_changed(settings, to=OWNER, link=DASHBOARD)
    for _ in range(mail.REQUESTED_MAIL_PER_ADDRESS + 1):
        sender.send(link)

    accepted = [bool(sender.send(notice)) for _ in range(mail.ACCOUNT_NOTICES_PER_ADDRESS + 1)]

    assert accepted == [True] * mail.ACCOUNT_NOTICES_PER_ADDRESS + [False]


def test_mail_to_a_reserved_domain_never_reaches_ses(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = FakeSes()
    monkeypatch.setattr("boto3.client", lambda _service: ses)
    monkeypatch.setenv("IDENTITY_EMAIL_FROM", "no-reply@watchlamp.dev")
    settings = build_identity_settings(get_settings())
    message = render_password_reset(settings, to="tenant-a@isolation.invalid", link=DASHBOARD, expiry="1 hour")

    with pytest.raises(RecipientNotAllowed):
        mail.identity_email_sender(settings, get_settings()).send(message)

    assert ses.requests == []


def test_an_environment_with_no_from_address_refuses_every_send() -> None:
    settings = build_identity_settings(get_settings())
    message = render_password_reset(settings, to=OWNER, link=DASHBOARD, expiry="1 hour")

    with pytest.raises(EmailSendFailed):
        mail.identity_email_sender(settings, get_settings()).send(message)


def test_a_failed_send_is_not_disclosed(
    issuer: TestClient, owner_id: str, monkeypatch: pytest.MonkeyPatch, outbox: RecordingEmailSender
) -> None:
    _ = owner_id
    monkeypatch.setattr(outbox, "send", mail.DisabledEmailSender().send)

    known = _post(issuer, "/reset", email=OWNER)

    assert (known.status_code, known.json()) == (200, _post(issuer, "/reset", email=STRANGER).json())
