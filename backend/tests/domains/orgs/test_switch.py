"""Listing the orgs an account belongs to and switching between them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from webbpulse.testing import make_request_context_headers

from app.domains.identity.hooks import TENANT_CLAIM, WatchlampIdentityHooks
from app.domains.identity.users import WatchlampUser
from app.domains.orgs.repository import OrgRepository
from app.settings import get_settings
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from httpx2 import Response
    from mypy_boto3_dynamodb.service_resource import Table

    from tests.domains.orgs.conftest import OrgWorld


@pytest.fixture
def member(world: OrgWorld) -> OrgWorld:
    """Return the API with `bob` a member of `org-ada`, acting in it, and still the owner of `org-bob`.

    Args:
        world: The API.

    Returns:
        The world.
    """
    world.account("bob")
    world.join("ada", "bob")
    return world


def _switch(world: OrgWorld, name: str, org_id: str, *, signed_into: str | None = None) -> Response:
    """Ask to act in an org.

    Args:
        world: The API.
        name: The account.
        org_id: The org to act in.
        signed_into: The org the access token names, None for the one the account acts in now.

    Returns:
        The response.
    """
    return world.call(name, "POST", "/switch", org_id=signed_into, body={"org_id": org_id})


def _orgs(world: OrgWorld, name: str, *, signed_into: str | None = None) -> dict[str, tuple[str, bool]]:
    """List an account's orgs.

    Args:
        world: The API.
        name: The account.
        signed_into: The org the access token names, None for the one the account acts in now.

    Returns:
        The role and current mark by org.
    """
    response = world.call(name, "GET", "/memberships", org_id=signed_into)
    assert response.status_code == 200, response.text
    return {item["org_id"]: (item["role"], item["current"]) for item in response.json()["items"]}


def test_the_list_names_every_org_and_marks_the_one_acted_in(member: OrgWorld) -> None:
    assert _orgs(member, "bob") == {"org-bob": ("owner", False), "org-ada": ("member", True)}
    assert _orgs(member, "ada") == {"org-ada": ("owner", True)}


def test_an_org_never_written_down_is_listed_and_the_read_writes_nothing(world: OrgWorld, table: Table) -> None:
    before = table.scan()["Count"]

    assert _orgs(world, "ada") == {"org-ada": ("owner", True)}
    assert table.scan()["Count"] == before


def test_a_switch_binds_the_next_access_token_and_can_be_undone(member: OrgWorld) -> None:
    hooks = WatchlampIdentityHooks(model=WatchlampUser, prefix=get_settings().dynamodb_table_prefix)

    for org_id, role in (("org-bob", "owner"), ("org-ada", "member")):
        switched = _switch(member, "bob", org_id)

        assert (switched.status_code, switched.json()) == (200, {"org_id": org_id, "role": role})
        assert hooks.claims_for(hooks.load_user_by_id("bob") or {}) == {TENANT_CLAIM: org_id}
        assert _orgs(member, "bob")[org_id] == (role, True)


def test_until_the_token_is_refreshed_the_old_org_stays_current(member: OrgWorld) -> None:
    assert _switch(member, "bob", "org-bob").status_code == 200

    assert _orgs(member, "bob", signed_into="org-ada") == {"org-bob": ("owner", False), "org-ada": ("member", True)}


def test_switching_to_the_org_already_acted_in_changes_nothing(world: OrgWorld, table: Table) -> None:
    before = table.scan()["Count"]

    assert _switch(world, "ada", "org-ada").json() == {"org_id": "org-ada", "role": "owner"}
    assert world.org_of("ada") == "org-ada"
    assert table.scan()["Count"] == before


def test_an_org_the_caller_is_not_in_is_refused_like_one_that_does_not_exist(member: OrgWorld, table: Table) -> None:
    member.account("eve")
    before = table.scan()["Count"]

    foreign, missing = _switch(member, "eve", "org-ada"), _switch(member, "eve", "org-nobody")

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["error_code"] == missing.json()["error_code"] == "NOT_FOUND"
    assert foreign.json()["message"] == missing.json()["message"]
    assert member.org_of("eve") == "org-eve"
    assert table.scan()["Count"] == before


def test_a_token_naming_the_org_does_not_stand_in_for_membership(member: OrgWorld) -> None:
    member.account("eve")

    assert _switch(member, "eve", "org-ada", signed_into="org-ada").status_code == 404
    assert _orgs(member, "eve", signed_into="org-ada") == {"org-eve": ("owner", False)}


def test_a_removed_member_cannot_switch_back_and_no_longer_sees_the_org(member: OrgWorld) -> None:
    assert member.call("ada", "DELETE", "/members/bob").status_code == 204

    assert _switch(member, "bob", "org-ada", signed_into="org-ada").status_code == 404
    assert member.org_of("bob") == "org-bob"
    assert _orgs(member, "bob", signed_into="org-ada") == {"org-bob": ("owner", False)}


def test_a_membership_removed_during_the_switch_is_refused(member: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _switch(member, "bob", "org-bob").status_code == 200
    switch = OrgRepository.switch

    def remove_first(self: OrgRepository, user_id: str, *, old: str, new: str) -> None:
        assert member.call("ada", "DELETE", "/members/bob").status_code == 204
        switch(self, user_id, old=old, new=new)

    monkeypatch.setattr(OrgRepository, "switch", remove_first)

    assert _switch(member, "bob", "org-ada").status_code == 404
    assert member.org_of("bob") == "org-bob"


def test_an_api_key_can_neither_list_nor_switch(member: OrgWorld) -> None:
    created = member.client.post(
        "/v1/api-keys",
        json={"name": "CI", "scopes": ["read", "write"]},
        headers=auth_headers("org-ada", subject="ada"),
    )
    assert created.status_code == 201, created.text
    context = make_request_context_headers(extra={"authorizer": {"lambda": {"auth_source": "api_key"}}})
    headers = {**context, "Authorization": f"Bearer {created.json()['secret']}"}

    for method, path, body in (("GET", "memberships", None), ("POST", "switch", {"org_id": "org-ada"})):
        response = member.client.request(method, f"/v1/org/{path}", json=body, headers=headers)
        assert (response.status_code, response.json()["error_code"]) == (403, "PERSON_REQUIRED"), path


@pytest.mark.parametrize("body", [{}, {"org_id": ""}, {"org_id": "x" * 65}, {"org_id": "org-ada", "role": "owner"}])
def test_a_malformed_switch_is_refused(world: OrgWorld, body: dict[str, Any]) -> None:
    assert world.call("ada", "POST", "/switch", body=body).status_code == 422
