"""Accounts, credentials and a recording email sender for the org membership tests."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
from webbpulse.identity import create_identity_tables
from webbpulse.identity.users import DynamoUsersRepository

from app.domains.identity.users import WatchlampUser
from app.domains.monitors.repository import monitor_repository
from app.domains.orgs.repository import OrgRepository, org_repository
from app.domains.orgs.router import get_sender
from app.settings import get_settings, reset_settings_cache
from tests.domains.alerts.fakes import FakeEmailSender
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

    from app.domains.monitors.plans import Plan

DASHBOARD_URL = "https://app.watchlamp.dev"
_LINK = re.compile(re.escape(DASHBOARD_URL) + r"/invites/accept#(\S+)")


@dataclass
class OrgWorld:
    """The API over the mocked tables, with accounts to act as.

    Attributes:
        client: Calls the API.
        users: Holds the accounts.
        orgs: Reads membership directly.
        sender: Records the emails sent.
    """

    client: TestClient
    users: DynamoUsersRepository[WatchlampUser]
    orgs: OrgRepository
    sender: FakeEmailSender

    def account(self, name: str) -> WatchlampUser:
        """Create an account in an org of its own.

        Args:
            name: The account's id and the local part of its address.

        Returns:
            The account.
        """
        user = WatchlampUser(id=name, email=f"{name}@acme.dev", org_id=f"org-{name}")
        self.users.create(user)
        return user

    def org_of(self, name: str) -> str:
        """Return the org an account acts in now.

        Args:
            name: The account.

        Returns:
            The org id.
        """
        user = self.users.get(name)
        assert user is not None
        return user.org_id

    def call(self, name: str, method: str, path: str, *, org_id: str | None = None, body: Any = None) -> Response:
        """Call the API as an account.

        Args:
            name: The account.
            method: The HTTP method.
            path: The path under `/v1/org`.
            org_id: The org its token names, None for the one it acts in now.
            body: The JSON body.

        Returns:
            The response.
        """
        headers = auth_headers(org_id or self.org_of(name), subject=name)
        return self.client.request(method, f"/v1/org{path}", json=body, headers=headers)

    def set_plan(self, org_id: str, plan: Plan) -> None:
        """Put an org on a plan.

        Args:
            org_id: The org.
            plan: The plan.
        """
        monitor_repository(get_settings()).set_plan(org_id, plan)

    def token(self) -> str:
        """Return the token in the last invite emailed.

        Returns:
            The token.
        """
        found = _LINK.search(self.sender.sent[-1].text)
        assert found is not None
        return found.group(1)

    def join(self, owner: str, name: str, role: str = "member") -> str:
        """Invite an account to an owner's org and accept as it.

        Args:
            owner: The inviting owner.
            name: The account invited, which must exist.
            role: The role granted.

        Returns:
            The org joined.
        """
        invited = self.call(owner, "POST", "/invites", body={"email": f"{name}@acme.dev", "role": role})
        assert invited.status_code == 201, invited.text
        accepted = self.call(name, "POST", "/invites/accept", body={"token": self.token()})
        assert accepted.status_code == 200, accepted.text
        org_id = self.org_of(owner)
        assert self.org_of(name) == org_id
        return org_id


@pytest.fixture
def world(
    monkeypatch: pytest.MonkeyPatch, table: Table, dynamodb_resource: DynamoDBServiceResource, client: TestClient
) -> OrgWorld:
    """Return the API with one account, `ada`, whose org is on the Team plan.

    Args:
        monkeypatch: Configures email.
        table: The created single table.
        dynamodb_resource: The mocked DynamoDB the identity tables are created in.
        client: The test client.

    Returns:
        The world.
    """
    _ = table
    monkeypatch.setenv("ALERT_EMAIL_FROM", "alerts@watchlamp.dev")
    monkeypatch.setenv("DASHBOARD_URL", DASHBOARD_URL)
    reset_settings_cache()
    settings = get_settings()
    create_identity_tables(dynamodb_resource.meta.client, settings.dynamodb_table_prefix)
    sender = FakeEmailSender()
    app: Any = client.app
    app.dependency_overrides[get_sender] = lambda: sender
    users = DynamoUsersRepository(model=WatchlampUser, prefix=settings.dynamodb_table_prefix)
    world = OrgWorld(client=client, users=users, orgs=org_repository(settings), sender=sender)
    world.set_plan(world.account("ada").org_id, "team")
    return world
