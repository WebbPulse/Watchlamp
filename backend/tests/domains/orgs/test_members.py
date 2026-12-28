"""Listing members, changing roles, removing and leaving."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.domains.orgs.refusals import OrgRefusalError, Refusal
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

    from tests.domains.orgs.conftest import OrgWorld


def _roles(world: OrgWorld, name: str) -> dict[str, str]:
    response = world.call(name, "GET", "/members")
    assert response.status_code == 200, response.text
    return {item["user_id"]: item["role"] for item in response.json()["items"]}


def test_an_account_owns_its_own_org_and_reading_writes_nothing(world: OrgWorld, table: Table) -> None:
    before = table.scan()["Count"]

    response = world.call("ada", "GET", "/members")

    body = response.json()
    assert [(item["user_id"], item["email"], item["role"]) for item in body["items"]] == [
        ("ada", "ada@acme.dev", "owner")
    ]
    assert body["seat_limit"] == 10
    assert table.scan()["Count"] == before


def test_a_member_lists_members_but_changes_nothing(world: OrgWorld) -> None:
    world.account("bob")
    world.join("ada", "bob")

    assert _roles(world, "bob") == {"ada": "owner", "bob": "member"}
    for method, path, body in (
        ("GET", "/invites", None),
        ("POST", "/invites", {"email": "eve@acme.dev"}),
        ("DELETE", "/invites/any", None),
        ("POST", "/invites/any/resend", None),
        ("PATCH", "/members/bob", {"role": "owner"}),
        ("DELETE", "/members/ada", None),
    ):
        response = world.call("bob", method, path, body=body)
        assert (response.status_code, response.json()["error_code"]) == (403, "OWNER_REQUIRED"), path


def test_an_owner_promotes_and_demotes(world: OrgWorld) -> None:
    world.account("bob")
    world.join("ada", "bob")

    assert world.call("ada", "PATCH", "/members/bob", body={"role": "owner"}).json()["role"] == "owner"
    assert world.call("bob", "PATCH", "/members/ada", body={"role": "member"}).json()["role"] == "member"
    assert _roles(world, "ada") == {"ada": "member", "bob": "owner"}


@pytest.mark.parametrize("others", [False, True])
def test_the_last_owner_cannot_be_demoted_or_leave(world: OrgWorld, *, others: bool) -> None:
    if others:
        world.account("bob")
        world.join("ada", "bob")

    demoted = world.call("ada", "PATCH", "/members/ada", body={"role": "member"})
    left = world.call("ada", "DELETE", "/members/ada")

    for response in (demoted, left):
        assert (response.status_code, response.json()["error_code"]) == (409, "LAST_OWNER")
    assert _roles(world, "ada")["ada"] == "owner"


def test_repeating_a_role_changes_no_count(world: OrgWorld) -> None:
    assert world.call("ada", "PATCH", "/members/ada", body={"role": "owner"}).status_code == 200

    assert world.call("ada", "DELETE", "/members/ada").json()["error_code"] == "LAST_OWNER"


def test_a_removed_member_loses_access_and_returns_to_their_own_org(world: OrgWorld) -> None:
    world.account("bob")
    org_id = world.join("ada", "bob")

    assert world.call("ada", "DELETE", "/members/bob").status_code == 204

    assert world.org_of("bob") == "org-bob"
    assert _roles(world, "bob") == {"bob": "owner"}
    stale = world.call("bob", "GET", "/members", org_id=org_id)
    assert (stale.status_code, stale.json()["error_code"]) == (403, "NOT_A_MEMBER")
    assert _roles(world, "ada") == {"ada": "owner"}


def test_an_owner_who_leaves_gets_a_new_org_when_they_have_no_other(world: OrgWorld) -> None:
    world.account("bob")
    org_id = world.join("ada", "bob", role="owner")

    assert world.call("ada", "DELETE", "/members/ada").status_code == 204

    assert world.org_of("ada") not in {org_id, "org-bob"}
    assert _roles(world, "ada") == {"ada": "owner"}
    assert _roles(world, "bob") == {"bob": "owner"}


def test_removing_someone_who_acts_elsewhere_leaves_them_there(world: OrgWorld) -> None:
    world.account("bob")
    world.set_plan(world.account("cat").org_id, "team")
    world.join("ada", "bob")
    world.join("cat", "bob")

    assert world.call("ada", "DELETE", "/members/bob").status_code == 204

    assert world.org_of("bob") == "org-cat"
    assert world.orgs.member("org-ada", "bob") is None
    assert world.orgs.member("org-cat", "bob") is not None


def test_a_member_of_another_org_is_not_found(world: OrgWorld) -> None:
    world.account("eve")

    for method, body in (("PATCH", {"role": "member"}), ("DELETE", None)):
        response = world.call("ada", method, "/members/eve", body=body)
        assert (response.status_code, response.json()["error_code"]) == (404, "NOT_FOUND")
    assert _roles(world, "eve") == {"eve": "owner"}


def test_a_token_for_an_org_the_account_does_not_act_in_is_refused(world: OrgWorld) -> None:
    world.account("eve")

    for method, path, body in (
        ("GET", "/members", None),
        ("GET", "/invites", None),
        ("DELETE", "/members/ada", None),
        ("POST", "/invites", {"email": "mal@acme.dev"}),
    ):
        response = world.call("eve", method, path, org_id="org-ada", body=body)
        assert (response.status_code, response.json()["error_code"]) == (403, "NOT_A_MEMBER")
    assert not world.orgs.has_roster("org-ada")


def test_an_api_key_credential_is_refused(world: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.tenancy.is_api_key_actor", lambda _claims: True)

    response = world.client.get("/v1/org/members", headers=auth_headers("org-ada", subject="ada"))

    assert (response.status_code, response.json()["error_code"]) == (403, "PERSON_REQUIRED")


def test_two_owners_removing_each_other_cannot_both_win(world: OrgWorld) -> None:
    world.account("bob")
    org_id = world.join("ada", "bob", role="owner")
    ada, bob = world.orgs.member(org_id, "ada"), world.orgs.member(org_id, "bob")
    assert ada is not None
    assert bob is not None
    world.orgs.remove(org_id, bob, actor_id="ada", acts_in=org_id, other_org=None, fresh_org="org-new-bob")

    with pytest.raises(OrgRefusalError) as refused:
        world.orgs.remove(org_id, ada, actor_id="bob", acts_in=org_id, other_org=None, fresh_org="org-new-ada")

    assert refused.value.refusal is Refusal.LAST_OWNER
    assert _roles(world, "ada") == {"ada": "owner"}


def test_a_demoted_owner_cannot_finish_a_change_they_started(world: OrgWorld) -> None:
    for name in ("bob", "cat"):
        world.account(name)
    world.join("ada", "bob", role="owner")
    org_id = world.join("ada", "cat")
    cat = world.orgs.member(org_id, "cat")
    assert cat is not None
    world.call("ada", "PATCH", "/members/bob", body={"role": "member"})

    with pytest.raises(OrgRefusalError) as refused:
        world.orgs.change_role(org_id, cat, "owner", actor_id="bob")

    assert refused.value.refusal is Refusal.OWNER_REQUIRED
    assert _roles(world, "ada")["cat"] == "member"
