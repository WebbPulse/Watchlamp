"""Email verification and password reset through the mounted issuer, with no email ever sent."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity.email import EmailSendFailed, RecipientNotAllowed, RecordingEmailSender, render_password_reset
from webbpulse.identity.glue import create_identity_tables, dynamo_stores
from webbpulse.identity.router import RESET_EMAIL_LIMIT, RESET_IP_LIMIT, VERIFY_EMAIL_LIMIT, VERIFY_IP_LIMIT
from webbpulse.identity.storage import CredentialRecord
from webbpulse.ratelimit import RATE_LIMIT_TABLE, TTL_ATTRIBUTE, RateLimiter
from webbpulse.security import hash_password
from webbpulse.testing import create_table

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
    """Record the issuer's mail instead of sending it, and answer requests without the timing floor.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The recorder.
    """
    sender = RecordingEmailSender()
    monkeypatch.setenv("IDENTITY_FRONTEND_BASE_URL", DASHBOARD)
    monkeypatch.setenv("IDENTITY_PRODUCT_NAME", "Watchlamp")
    monkeypatch.setenv("IDENTITY_EMAIL_REQUEST_MIN_SECONDS", "0")
    monkeypatch.setattr(router, "identity_email_sender", lambda _settings: sender)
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


@pytest.fixture
def rate_limits(dynamodb_resource: DynamoDBServiceResource, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create the counter table `infra/identity.tf` declares, without which every limit fails open.

    The limiter's clock is pinned, so a test never straddles two windows.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.
        monkeypatch: The pytest monkeypatch fixture.
    """
    started = time.time()
    defaults = RateLimiter.__init__.__kwdefaults__
    assert defaults is not None
    monkeypatch.setitem(defaults, "clock", lambda: started)
    create_table(dynamodb_resource, f"{PREFIX}-{RATE_LIMIT_TABLE}", ttl_attribute=TTL_ATTRIBUTE)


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


def test_terraform_declares_the_counter_table_the_limiter_writes() -> None:
    source = (Path(__file__).resolve().parents[4] / "infra" / "identity.tf").read_text(encoding="utf-8")
    declared = re.search(r'module "rate_limits" \{.*?\n\}', source, re.DOTALL)
    grant = re.search(r'resource "aws_iam_role_policy" "api_rate_limits" \{.*?\n\}', source, re.DOTALL)

    assert declared is not None
    assert f"{RATE_LIMIT_TABLE} = {{" in declared.group()
    assert re.search(rf'ttl_attribute\s*= "{TTL_ATTRIBUTE}"', declared.group())
    assert grant is not None
    assert set(re.findall(r'"dynamodb:(\w+)"', grant.group())) == {"DeleteItem", "PutItem", "UpdateItem"}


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


def test_mail_goes_through_ses_from_the_configured_address(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = FakeSes()
    monkeypatch.setattr("boto3.client", lambda _service: ses)
    monkeypatch.setenv("IDENTITY_EMAIL_FROM", "no-reply@watchlamp.dev")
    monkeypatch.setenv("IDENTITY_SES_CONFIGURATION_SET", "watchlamp-test-alert-email")
    settings = build_identity_settings(get_settings())
    sender = mail.identity_email_sender(settings)

    sender.send(render_password_reset(settings, to=OWNER, link=DASHBOARD, expiry="1 hour"))

    assert [(sent["FromEmailAddress"], sent["ConfigurationSetName"], sent["Destination"]) for sent in ses.requests] == [
        ("no-reply@watchlamp.dev", "watchlamp-test-alert-email", {"ToAddresses": [OWNER]})
    ]


def test_mail_to_a_reserved_domain_never_reaches_ses(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = FakeSes()
    monkeypatch.setattr("boto3.client", lambda _service: ses)
    monkeypatch.setenv("IDENTITY_EMAIL_FROM", "no-reply@watchlamp.dev")
    settings = build_identity_settings(get_settings())
    message = render_password_reset(settings, to="tenant-a@isolation.invalid", link=DASHBOARD, expiry="1 hour")

    with pytest.raises(RecipientNotAllowed):
        mail.identity_email_sender(settings).send(message)

    assert ses.requests == []


def test_an_environment_with_no_from_address_refuses_every_send() -> None:
    settings = build_identity_settings(get_settings())
    message = render_password_reset(settings, to=OWNER, link=DASHBOARD, expiry="1 hour")

    with pytest.raises(EmailSendFailed):
        mail.identity_email_sender(settings).send(message)


def test_a_failed_send_is_not_disclosed(
    issuer: TestClient, owner_id: str, monkeypatch: pytest.MonkeyPatch, outbox: RecordingEmailSender
) -> None:
    _ = owner_id
    monkeypatch.setattr(outbox, "send", mail.DisabledEmailSender().send)

    known = _post(issuer, "/reset", email=OWNER)

    assert (known.status_code, known.json()) == (200, _post(issuer, "/reset", email=STRANGER).json())
