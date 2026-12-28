"""API keys: who manages them, what they may do, and what is ever shown or stored."""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
from webbpulse.testing import make_request_context_headers

from app.domains.apikeys import router as apikeys_router
from app.domains.apikeys.store import HourlyApiKeyStore, api_key_store
from app.domains.orgs import router as orgs_router
from app.domains.orgs.service import OrgService
from app.settings import get_settings
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from httpx2 import Response

    from tests.domains.orgs.conftest import OrgWorld

MONITOR = {"name": "Home", "check": {"url": "https://example.com"}}


def _as_person(world: OrgWorld, name: str, method: str, path: str = "", body: Any = None) -> Response:
    """Call the key routes as a signed-in person.

    Args:
        world: The API.
        name: The account.
        method: The HTTP method.
        path: The path under `/v1/api-keys`.
        body: The JSON body.

    Returns:
        The response.
    """
    headers = auth_headers(world.org_of(name), subject=name)
    return world.client.request(method, f"/v1/api-keys{path}", json=body, headers=headers)


def _mint(world: OrgWorld, name: str = "ada", scopes: tuple[str, ...] = ("read", "write")) -> dict[str, Any]:
    """Create a key.

    Args:
        world: The API.
        name: The owner creating it.
        scopes: Its scopes.

    Returns:
        The created key, secret included.
    """
    response = _as_person(world, name, "POST", body={"name": "CI", "scopes": list(scopes)})
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def _with_key(world: OrgWorld, secret: str, method: str, path: str, body: Any = None) -> Response:
    """Call the API with a key, as the gateway passes one on: admitted by its prefix, carrying no claims.

    Args:
        world: The API.
        secret: The plaintext key.
        method: The HTTP method.
        path: The path.
        body: The JSON body.

    Returns:
        The response.
    """
    context = make_request_context_headers(extra={"authorizer": {"lambda": {"auth_source": "api_key"}}})
    return world.client.request(method, path, json=body, headers={**context, "Authorization": f"Bearer {secret}"})


def _hash(secret: str) -> str:
    """Hash a key the way the store holds it.

    Args:
        secret: The plaintext key.

    Returns:
        The hash.
    """
    return hashlib.sha256(secret.encode()).hexdigest()


def _refusal(response: Response) -> tuple[int, str]:
    """Return a refusal's status and code.

    Args:
        response: The response.

    Returns:
        The status and the error code.
    """
    return response.status_code, response.json()["error_code"]


def test_the_secret_is_shown_once_and_only_its_hash_is_stored(
    world: OrgWorld, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    created = _mint(world)
    secret = created["secret"]

    listed = _as_person(world, "ada", "GET")
    records = api_key_store(get_settings()).list_for_tenant("org-ada")

    assert listed.status_code == 200
    (item,) = listed.json()["items"]
    assert (item["key_id"], item["name"], item["scopes"]) == (created["key_id"], "CI", ["read", "write"])
    assert item["prefix"]
    assert item["created_at"]
    assert "last_used_at" in item
    assert "secret" not in item
    assert secret not in listed.text
    (record,) = records
    assert record.key_hash == _hash(secret)
    assert secret not in repr(record)
    assert record.tenant_id == "org-ada"
    assert secret not in caplog.text
    assert record.key_hash not in caplog.text


def test_a_key_acts_only_in_the_org_it_was_made_in(world: OrgWorld) -> None:
    world.account("eve")
    ada, eve = _mint(world)["secret"], _mint(world, "eve")["secret"]

    created = _with_key(world, ada, "POST", "/v1/monitors", MONITOR)

    assert created.status_code == 201, created.text
    monitor_id = created.json()["monitor_id"]
    assert _with_key(world, ada, "GET", f"/v1/monitors/{monitor_id}").status_code == 200
    assert _with_key(world, eve, "GET", f"/v1/monitors/{monitor_id}").status_code == 404
    assert _with_key(world, eve, "GET", "/v1/monitors").json()["items"] == []


@pytest.mark.parametrize(
    ("scope", "method", "path"),
    [
        ("read", "POST", "/v1/monitors"),
        ("read", "DELETE", "/v1/monitors/any"),
        ("write", "GET", "/v1/monitors"),
    ],
)
def test_a_key_without_the_scope_is_refused(world: OrgWorld, scope: str, method: str, path: str) -> None:
    secret = _mint(world, scopes=(scope,))["secret"]

    refused = _with_key(world, secret, method, path, MONITOR if method == "POST" else None)

    assert _refusal(refused) == (403, "INSUFFICIENT_SCOPE")


def test_a_revoked_an_expired_and_an_unknown_key_fail_authentication(world: OrgWorld) -> None:
    created = _mint(world)
    secret = created["secret"]
    assert _with_key(world, secret, "GET", "/v1/monitors").status_code == 200

    revoked = _as_person(world, "ada", "DELETE", f"/{created['key_id']}")

    assert revoked.is_success
    assert _with_key(world, secret, "GET", "/v1/monitors").status_code == 401
    assert _with_key(world, f"{secret[:-1]}x", "GET", "/v1/monitors").status_code == 401
    expiring = _mint(world)
    store = api_key_store(get_settings())
    past = int((datetime.now(UTC) - timedelta(minutes=1)).timestamp())
    store.supersede(_hash(expiring["secret"]), rotated_to="other", expires_at=past)
    assert _with_key(world, expiring["secret"], "GET", "/v1/monitors").status_code == 401


def test_rotating_replaces_the_secret_at_once(world: OrgWorld) -> None:
    old = _mint(world)

    rotated = _as_person(world, "ada", "POST", f"/{old['key_id']}/rotate", {})

    assert rotated.is_success, rotated.text
    assert _with_key(world, old["secret"], "GET", "/v1/monitors").status_code == 401
    assert _with_key(world, rotated.json()["secret"], "GET", "/v1/monitors").status_code == 200


def test_another_orgs_key_can_be_neither_seen_revoked_nor_rotated(world: OrgWorld) -> None:
    world.account("eve")
    created = _mint(world)

    assert _as_person(world, "eve", "GET").json()["items"] == []
    assert _as_person(world, "eve", "DELETE", f"/{created['key_id']}").status_code == 404
    assert _as_person(world, "eve", "POST", f"/{created['key_id']}/rotate", {}).status_code == 404
    assert _with_key(world, created["secret"], "GET", "/v1/monitors").status_code == 200


def test_only_an_owner_manages_keys(world: OrgWorld) -> None:
    created = _mint(world)
    world.account("bob")
    world.join("ada", "bob")

    for method, path, body in (
        ("GET", "", None),
        ("POST", "", {"name": "mine", "scopes": ["read"]}),
        ("POST", f"/{created['key_id']}/rotate", {}),
        ("DELETE", f"/{created['key_id']}", None),
    ):
        assert _as_person(world, "bob", method, path, body).status_code == 403


def test_a_key_can_manage_neither_keys_nor_members(world: OrgWorld) -> None:
    secret = _mint(world)["secret"]

    for method, path, body in (
        ("GET", "/v1/api-keys", None),
        ("POST", "/v1/api-keys", {"name": "more", "scopes": ["read"]}),
        ("GET", "/v1/org/members", None),
        ("POST", "/v1/org/invites", {"email": "mal@acme.dev"}),
    ):
        assert _refusal(_with_key(world, secret, method, path, body)) == (403, "PERSON_REQUIRED")
    assert world.sender.sent == []


def test_a_key_stops_working_when_its_maker_leaves_the_org(world: OrgWorld) -> None:
    world.account("bob")
    world.join("ada", "bob", role="owner")
    secret = _mint(world, "bob")["secret"]
    assert _with_key(world, secret, "GET", "/v1/monitors").status_code == 200

    removed = world.call("ada", "DELETE", "/members/bob")

    assert removed.is_success, removed.text
    refused = _with_key(world, secret, "GET", "/v1/monitors")
    assert refused.status_code in {401, 403}
    assert len(_as_person(world, "ada", "GET").json()["items"]) == 1


def _works(world: OrgWorld, secret: str) -> bool:
    """Report whether a key is accepted.

    Args:
        world: The API.
        secret: The plaintext key.

    Returns:
        True when a read with it succeeds.
    """
    return _with_key(world, secret, "GET", "/v1/monitors").status_code == 200


def _rejoin(world: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have `bob` join `ada`'s org again as an owner, a minute from now.

    Args:
        world: The API.
        monkeypatch: Moves the clock memberships are stamped with.
    """
    later = datetime.now(UTC) + timedelta(minutes=1)
    world.orgs.clear_mail_cooldown("org-ada", "bob@acme.dev")
    with monkeypatch.context() as patch:
        patch.setattr(orgs_router, "OrgService", partial(OrgService, clock=lambda: later))
        world.join("ada", "bob", role="owner")


@pytest.mark.parametrize("remover", ["ada", "bob"])
def test_the_keys_of_someone_who_left_or_was_removed_stay_refused_after_they_rejoin(
    world: OrgWorld, monkeypatch: pytest.MonkeyPatch, remover: str
) -> None:
    world.account("bob")
    org_id = world.join("ada", "bob", role="owner")
    theirs, others = _mint(world, "bob")["secret"], _mint(world)["secret"]

    assert world.call(remover, "DELETE", "/members/bob", org_id=org_id).status_code == 204

    record = api_key_store(get_settings()).get(_hash(theirs))
    assert record is not None
    assert record.is_revoked
    assert not _works(world, theirs)
    _rejoin(world, monkeypatch)
    assert not _works(world, theirs)
    assert _works(world, others)


def test_keys_the_same_person_made_in_another_org_keep_working(world: OrgWorld) -> None:
    world.account("bob")
    elsewhere = _mint(world, "bob")["secret"]
    org_id = world.join("ada", "bob", role="owner")
    here = _mint(world, "bob")["secret"]

    assert world.call("ada", "DELETE", "/members/bob", org_id=org_id).status_code == 204

    assert not _works(world, here)
    assert _works(world, elsewhere)


def test_a_refused_removal_revokes_no_key(world: OrgWorld) -> None:
    secret = _mint(world)["secret"]

    assert _refusal(world.call("ada", "DELETE", "/members/ada")) == (409, "LAST_OWNER")

    assert _works(world, secret)


def test_an_interrupted_revocation_never_brings_a_key_back(world: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    world.account("bob")
    world.join("ada", "bob", role="owner")
    old = _mint(world, "bob")["secret"]

    def interrupted(_self: HourlyApiKeyStore, _org_id: str, _user_id: str) -> int:
        """Fail the way a lost connection would.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError

    with monkeypatch.context() as patch:
        patch.setattr(HourlyApiKeyStore, "revoke_all_of_member", interrupted)
        with pytest.raises(ConnectionError):
            world.call("ada", "DELETE", "/members/bob")

    record = api_key_store(get_settings()).get(_hash(old))
    assert record is not None
    assert not record.is_revoked
    assert not _works(world, old)
    _rejoin(world, monkeypatch)
    assert not _works(world, old)


def test_a_scope_outside_the_vocabulary_is_refused(world: OrgWorld) -> None:
    refused = _as_person(world, "ada", "POST", body={"name": "CI", "scopes": ["admin"]})

    assert 400 <= refused.status_code < 500
    assert _as_person(world, "ada", "GET").json()["items"] == []


def test_an_org_holds_a_bounded_number_of_usable_keys(world: OrgWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apikeys_router, "MAX_LIVE_KEYS", 1)
    first = _mint(world)

    refused = _as_person(world, "ada", "POST", body={"name": "two", "scopes": ["read"]})

    assert _refusal(refused) == (409, "TOO_MANY_KEYS")
    assert _as_person(world, "ada", "DELETE", f"/{first['key_id']}").is_success
    _mint(world)


def test_last_use_is_recorded_at_most_once_an_hour(world: OrgWorld) -> None:
    key_hash = _hash(_mint(world)["secret"])
    store = api_key_store(get_settings())
    start = datetime(2026, 12, 28, 9, tzinfo=UTC)

    seen: list[str] = []
    for minutes in (0, 59, 60):
        store.touch(key_hash, used_at=(start + timedelta(minutes=minutes)).isoformat())
        record = store.get(key_hash)
        assert record is not None
        seen.append(record.last_used_at)

    assert seen == [start.isoformat(), start.isoformat(), (start + timedelta(hours=1)).isoformat()]
