"""What happens to an owner's pending invites once they no longer own the org."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app.domains.orgs.repository import OrgRepository

if TYPE_CHECKING:
    from httpx2 import Response

    from tests.domains.orgs.conftest import OrgWorld

ORG = "org-ada"


@pytest.fixture
def owners(world: OrgWorld) -> OrgWorld:
    """Return the API with `ada` and `bob` owning one org and `cat` and `dan` outside it.

    Args:
        world: The API.

    Returns:
        The world.
    """
    for name in ("bob", "cat", "dan"):
        world.account(name)
    world.join("ada", "bob", role="owner")
    return world


def _invite(world: OrgWorld, sender: str, name: str, *, org_id: str = ORG) -> str:
    """Invite an account and return its link's token.

    Args:
        world: The API.
        sender: The owner inviting.
        name: The account invited.
        org_id: The org.

    Returns:
        The token.
    """
    body = {"email": f"{name}@acme.dev"}
    response = world.call(sender, "POST", "/invites", org_id=org_id, body=body)
    assert response.status_code == 201, response.text
    return world.token()


def _accept(world: OrgWorld, name: str, token: str) -> tuple[int, str | None]:
    """Accept an invite as an account.

    Args:
        world: The API.
        name: The account.
        token: The link's token.

    Returns:
        The status and the error code, None when accepted.
    """
    response = world.call(name, "POST", "/invites/accept", body={"token": token})
    return response.status_code, response.json().get("error_code")


def _end_ownership(world: OrgWorld, how: str, name: str = "bob") -> Response:
    """Demote or remove an owner, or have them leave.

    Args:
        world: The API.
        how: `demoted`, `removed` or `left`.
        name: The owner.

    Returns:
        The response.
    """
    if how == "demoted":
        return world.call("ada", "PATCH", f"/members/{name}", org_id=ORG, body={"role": "member"})
    return world.call("ada" if how == "removed" else name, "DELETE", f"/members/{name}", org_id=ORG)


@pytest.mark.parametrize("how", ["demoted", "removed", "left"])
def test_a_former_owners_invites_are_revoked_and_no_one_elses(owners: OrgWorld, how: str) -> None:
    theirs, others = _invite(owners, "bob", "cat"), _invite(owners, "ada", "dan")

    assert _end_ownership(owners, how).is_success

    listed = owners.call("ada", "GET", "/invites").json()["items"]
    assert [item["invited_by"] for item in listed] == ["ada"]
    assert _accept(owners, "cat", theirs) == (400, "INVALID_INVITE")
    assert _accept(owners, "dan", others) == (200, None)


@pytest.mark.parametrize("how", ["demoted", "removed", "left"])
def test_invites_the_same_person_sent_in_another_org_still_work(owners: OrgWorld, how: str) -> None:
    owners.set_plan("org-eve", "team")
    owners.account("eve")
    owners.join("eve", "bob", role="owner")
    elsewhere = _invite(owners, "bob", "cat", org_id="org-eve")

    assert _end_ownership(owners, how).is_success

    assert _accept(owners, "cat", elsewhere) == (200, None)
    assert owners.org_of("cat") == "org-eve"


@pytest.mark.parametrize("how", ["demoted", "left"])
def test_a_refused_change_revokes_nothing(world: OrgWorld, how: str) -> None:
    world.account("cat")
    token = _invite(world, "ada", "cat")

    refused = _end_ownership(world, how, "ada")

    assert (refused.status_code, refused.json()["error_code"]) == (409, "LAST_OWNER")
    assert _accept(world, "cat", token) == (200, None)


@pytest.mark.parametrize("how", ["demoted", "removed"])
def test_an_interrupted_revocation_never_brings_an_invite_back(
    owners: OrgWorld, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    token = _invite(owners, "bob", "cat")

    def interrupted(_self: OrgRepository, _org_id: str, _invite_id: str) -> bool:
        """Fail the way a lost connection would.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError

    with monkeypatch.context() as patch:
        patch.setattr(OrgRepository, "revoke_invite", interrupted)
        with pytest.raises(ConnectionError):
            _end_ownership(owners, how)

    assert _accept(owners, "cat", token) == (400, "INVALID_INVITE")
    if how == "demoted":
        restored = owners.call("ada", "PATCH", "/members/bob", body={"role": "owner"})
        assert restored.is_success, restored.text
    else:
        owners.orgs.clear_mail_cooldown(ORG, "bob@acme.dev")
        owners.join("ada", "bob", role="owner")
    member = owners.orgs.member(ORG, "bob")
    assert member is not None
    assert member.role == "owner"
    assert _accept(owners, "cat", token) == (400, "INVALID_INVITE")


def test_an_invite_being_sent_while_its_owner_is_demoted_is_not_stored(
    owners: OrgWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = OrgRepository.put_invite

    def demoted_first(self: OrgRepository, *args: object, **fields: object) -> None:
        """Demote the sender just before their invite is stored.

        Args:
            self: The repository.
            args: The positional arguments.
            fields: The keyword arguments.
        """
        assert _end_ownership(owners, "demoted").is_success
        store(self, *args, **fields)  # type: ignore[arg-type]

    sent = len(owners.sender.sent)
    monkeypatch.setattr(OrgRepository, "put_invite", demoted_first)

    refused = owners.call("bob", "POST", "/invites", org_id=ORG, body={"email": "cat@acme.dev"})

    assert (refused.status_code, refused.json()["error_code"]) == (403, "OWNER_REQUIRED")
    assert owners.call("ada", "GET", "/invites").json()["items"] == []
    assert len(owners.sender.sent) == sent


def test_an_invite_accepted_while_its_sender_is_removed_is_refused(
    owners: OrgWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = _invite(owners, "bob", "cat")
    accept = OrgRepository.accept

    def removed_first(self: OrgRepository, *args: object, **fields: object) -> None:
        """Take the sender's ownership away just before the invite is used.

        Args:
            self: The repository.
            args: The positional arguments.
            fields: The keyword arguments.
        """
        bob = self.member(ORG, "bob")
        assert bob is not None
        self.change_role(ORG, bob, "member", actor_id="ada")
        accept(self, *args, **fields)  # type: ignore[arg-type]

    monkeypatch.setattr(OrgRepository, "accept", removed_first)

    assert _accept(owners, "cat", token) == (400, "INVALID_INVITE")
    assert owners.orgs.member(ORG, "cat") is None
