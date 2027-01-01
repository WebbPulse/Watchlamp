"""The `/v1/monitors` API, exercised through HTTP against the mocked table."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from app.domains.monitors.models import REDACTED
from app.domains.monitors.repository import COUNT_ATTRIBUTE, COUNTER_SK, MonitorConflictError, monitor_key, org_pk
from app.domains.monitors.secrets import seal_headers
from app.settings import reset_settings_cache
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers, monitor_body

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from webbpulse.identity.crypto import SecretEnvelope

    from app.domains.monitors.plans import Plan
    from app.domains.monitors.repository import MonitorRepository
    from app.domains.monitors.secrets import MonitorHeaderOpener
    from tests.domains.monitors.conftest import RecordingShards

    Create = Callable[..., dict[str, Any]]

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)


def _fill_quota(repository: MonitorRepository, org_id: str, count: int) -> None:
    """Set an org's monitor counter as though it already held `count` monitors.

    Args:
        repository: The monitor repository.
        org_id: The org.
        count: The count to record.
    """
    repository.put({"PK": org_pk(org_id), "SK": COUNTER_SK, COUNT_ATTRIBUTE: count})


def test_create_then_read_round_trips(client: TestClient, create: Create) -> None:
    """A created monitor reads back identically, pending, version 1 and in the caller's org."""
    created = create()

    assert created["org_id"] == ORG_A
    assert created["state"] == "pending"
    assert created["version"] == 1
    assert created["shard_id"] is None
    assert client.get(f"/v1/monitors/{created['monitor_id']}", headers=A).json() == created


def test_header_values_are_never_returned(client: TestClient, create: Create, opener: MonitorHeaderOpener) -> None:
    """Custom header values are redacted on create, read and list, and open intact for the prober."""
    created = create()
    monitor_id = created["monitor_id"]
    responses = [
        client.get(f"/v1/monitors/{monitor_id}", headers=A),
        client.get("/v1/monitors", headers=A),
    ]

    assert created["check"]["headers"] == {"Authorization": REDACTED}
    assert responses[0].json()["check"]["headers"] == {"Authorization": REDACTED}
    assert responses[1].json()["items"][0]["check"]["headers"] == {"Authorization": REDACTED}
    assert all("s3cret" not in response.text for response in responses)
    check = opener.check_for(ORG_A, monitor_id)
    assert check is not None
    assert check.headers == {"Authorization": "Bearer s3cret"}


def test_header_values_are_sealed_in_the_table(create: Create, repository: MonitorRepository) -> None:
    """The stored item carries no plaintext header value anywhere, only its sealed form."""
    created = create()

    item = repository.get(monitor_key(ORG_A, created["monitor_id"]))

    assert item is not None
    assert "s3cret" not in repr(item)
    assert set(item["sealed_headers"]) == {"Authorization"}


def test_echoing_a_redacted_check_keeps_the_secret(
    client: TestClient, create: Create, opener: MonitorHeaderOpener
) -> None:
    """Sending a read check straight back in a PATCH does not overwrite the stored secret."""
    created = create()
    check = {**created["check"], "url": "https://example.com/status?deep=1"}

    response = client.patch(f"/v1/monitors/{created['monitor_id']}", json={"version": 1, "check": check}, headers=A)

    assert response.status_code == 200, response.text
    opened = opener.check_for(ORG_A, created["monitor_id"])
    assert opened is not None
    assert str(opened.url) == "https://example.com/status?deep=1"
    assert opened.headers == {"Authorization": "Bearer s3cret"}


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/health",
        "https://example.org/health",
        "https://api.example.com/health",
        "https://example.com:8443/health",
    ],
    ids=["scheme", "host", "subdomain", "port"],
)
def test_a_new_origin_refuses_stored_header_values(
    client: TestClient, create: Create, opener: MonitorHeaderOpener, url: str
) -> None:
    """A stored secret cannot be pointed at another origin, and the refusal names its header."""
    monitor_id = create()["monitor_id"]
    check = {"url": url, "headers": {"X-New": "typed", "Authorization": REDACTED}}

    response = client.patch(f"/v1/monitors/{monitor_id}", json={"version": 1, "check": check}, headers=A)

    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == "INVALID_HEADERS"
    [detail] = body["details"]
    assert detail["field"] == "check.headers"
    assert "'Authorization'" in detail["message"]
    assert "X-New" not in detail["message"]
    opened = opener.check_for(ORG_A, monitor_id)
    assert opened is not None
    assert str(opened.url) == "https://example.com/health"
    assert opened.headers == {"Authorization": "Bearer s3cret"}


@pytest.mark.parametrize("headers", [{"Authorization": "Bearer n3w"}, {}], ids=["replaced", "removed"])
def test_a_new_origin_takes_new_or_no_header_values(
    client: TestClient, create: Create, opener: MonitorHeaderOpener, headers: dict[str, str]
) -> None:
    """Moving a monitor works once every header has a new value or is gone."""
    monitor_id = create()["monitor_id"]
    check = {"url": "https://example.org/", "headers": headers}

    response = client.patch(f"/v1/monitors/{monitor_id}", json={"version": 1, "check": check}, headers=A)

    assert response.status_code == 200, response.text
    opened = opener.check_for(ORG_A, monitor_id)
    assert opened is not None
    assert opened.headers == headers


def test_the_same_origin_written_differently_keeps_the_secret(
    client: TestClient, create: Create, opener: MonitorHeaderOpener
) -> None:
    """Letter case in the host and a spelled-out default port are not a new origin."""
    monitor_id = create()["monitor_id"]
    check = {"url": "https://EXAMPLE.com:443/other", "headers": {"Authorization": REDACTED}}

    response = client.patch(f"/v1/monitors/{monitor_id}", json={"version": 1, "check": check}, headers=A)

    assert response.status_code == 200, response.text
    opened = opener.check_for(ORG_A, monitor_id)
    assert opened is not None
    assert opened.headers == {"Authorization": "Bearer s3cret"}


def test_patch_seals_a_replacement_header_value(
    client: TestClient, create: Create, opener: MonitorHeaderOpener
) -> None:
    """A new header value in a PATCH is sealed, never echoed, and replaces the old one."""
    created = create()
    check = {"url": "https://example.com/", "headers": {"Authorization": "Bearer n3w", "X-Key": "k3y"}}

    response = client.patch(f"/v1/monitors/{created['monitor_id']}", json={"version": 1, "check": check}, headers=A)

    assert response.status_code == 200, response.text
    assert "n3w" not in response.text
    assert "k3y" not in response.text
    assert response.json()["check"]["headers"] == {"Authorization": REDACTED, "X-Key": REDACTED}
    opened = opener.check_for(ORG_A, created["monitor_id"])
    assert opened is not None
    assert opened.headers == {"Authorization": "Bearer n3w", "X-Key": "k3y"}


UNSENDABLE = [
    ("X-Key", "s3cret-caf\u00e9"),
    ("X-Key", "s3cret\nX-Injected: yes"),
    ("X-Key", "s3cret\r"),
    ("X-Key", "s3cret\x00"),
    ("X-Key", " s3cret"),
    ("X-Key", "s3cret\t"),
    ("X-K\u00e9y", "s3cret"),
    ("X Key", "s3cret"),
    ("X-Key:", "s3cret"),
    ("X-Key\n", "s3cret"),
]


def _assert_names_header(response: Response, name: str) -> None:
    """Assert a response refuses one header by name, on the headers field, without its value.

    Args:
        response: The API's response.
        name: The refused header.
    """
    assert response.status_code == 422, response.text
    [detail] = response.json()["details"]
    assert detail["field"] == "check.headers"
    assert repr(name) in detail["message"]
    assert "s3cret" not in response.text


@pytest.mark.parametrize(("name", "value"), UNSENDABLE)
def test_an_unsendable_header_is_refused_on_create(
    client: TestClient, repository: MonitorRepository, name: str, value: str
) -> None:
    """A header no request can carry is refused by name, and nothing is stored."""
    body = monitor_body(check={"url": "https://example.com/", "headers": {"X-Fine": "ok", name: value}})

    response = client.post("/v1/monitors", json=body, headers=A)

    _assert_names_header(response, name)
    assert repository.monitor_count(ORG_A) == 0


@pytest.mark.parametrize(("name", "value"), UNSENDABLE)
def test_an_unsendable_header_is_refused_on_patch(client: TestClient, create: Create, name: str, value: str) -> None:
    """A PATCH cannot bring in a header no request can carry, and the monitor is unchanged."""
    path = f"/v1/monitors/{create()['monitor_id']}"
    check = {"url": "https://example.com/health", "headers": {"Authorization": REDACTED, name: value}}

    response = client.patch(path, json={"version": 1, "check": check}, headers=A)

    _assert_names_header(response, name)
    assert client.get(path, headers=A).json()["version"] == 1


def test_every_sendable_header_is_accepted(create: Create, opener: MonitorHeaderOpener) -> None:
    """Token punctuation in names, and inner spaces, tabs and an empty string in values, are kept."""
    headers = {"X-Key_1.a!#$%&'*+^`|~": 'a b\tc ~!"', "X-Empty": ""}

    created = create(check={"url": "https://example.com/", "headers": headers})

    check = opener.check_for(ORG_A, created["monitor_id"])
    assert check is not None
    assert check.headers == headers


def test_a_monitor_stored_with_an_unsendable_header_still_reads(
    client: TestClient, create: Create, repository: MonitorRepository, envelope: SecretEnvelope
) -> None:
    """A row written before the rule reads, lists and takes changes that leave its check alone."""
    monitor_id = create()["monitor_id"]
    path = f"/v1/monitors/{monitor_id}"
    stored = repository.find(ORG_A, monitor_id)
    assert stored is not None
    check = stored.monitor.check.model_copy(update={"headers": {"X K\u00e9y": REDACTED}})
    sealed = seal_headers(envelope, {"X K\u00e9y": "caf\u00e9"}, org_id=ORG_A, monitor_id=monitor_id, stored={})
    repository.replace(stored.monitor.model_copy(update={"check": check, "version": 2}), sealed, expected_version=1)

    assert client.get(path, headers=A).json()["check"]["headers"] == {"X K\u00e9y": REDACTED}
    assert len(client.get("/v1/monitors", headers=A).json()["items"]) == 1
    assert client.patch(path, json={"version": 2, "name": "Renamed"}, headers=A).status_code == 200


def test_a_redacted_header_on_create_is_refused(client: TestClient, repository: MonitorRepository) -> None:
    """A new monitor has nothing stored, so the redaction marker cannot stand in for a value."""
    _ = repository
    body = monitor_body(check={"url": "https://example.com/", "headers": {"Authorization": REDACTED}})

    response = client.post("/v1/monitors", json=body, headers=A)

    assert response.status_code == 422


def test_without_a_master_key_header_values_are_refused(
    client: TestClient, repository: MonitorRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no master key configured, a monitor with headers is refused rather than stored in plaintext."""
    monkeypatch.delenv("ENVELOPE_MASTER_KEY")
    reset_settings_cache()

    response = client.post("/v1/monitors", json=monitor_body(), headers=A)

    assert response.status_code == 503
    assert response.json()["error_code"] == "SECRETS_UNAVAILABLE"
    assert repository.monitor_count(ORG_A) == 0


def test_a_redacted_header_with_nothing_stored_is_refused(client: TestClient, create: Create) -> None:
    """The redaction marker cannot be planted as a literal header value."""
    created = create()
    check = {"url": "https://example.com/", "headers": {"X-Other": REDACTED}}

    response = client.patch(f"/v1/monitors/{created['monitor_id']}", json={"version": 1, "check": check}, headers=A)

    assert response.status_code == 422


def test_another_org_cannot_read_change_or_delete(client: TestClient, create: Create) -> None:
    """Every route answers 404 for another org's monitor, and its list stays empty."""
    monitor_id = create()["monitor_id"]
    path = f"/v1/monitors/{monitor_id}"

    assert client.get(path, headers=B).status_code == 404
    assert client.patch(path, json={"version": 1, "name": "taken"}, headers=B).status_code == 404
    assert client.delete(path, headers=B).status_code == 404
    assert client.get("/v1/monitors", headers=B).json()["items"] == []
    assert client.get(path, headers=A).json()["name"] == "Homepage"


def test_a_client_supplied_org_is_refused(client: TestClient, repository: MonitorRepository) -> None:
    """The org comes from the credential, and a body naming another org is refused outright."""
    _ = repository
    response = client.post("/v1/monitors", json=monitor_body(org_id=ORG_B), headers=A)

    assert response.status_code == 422


def test_a_credential_bound_to_no_org_is_forbidden(client: TestClient, repository: MonitorRepository) -> None:
    """A verified caller with no org gets 403 rather than a shared partition."""
    _ = repository
    response = client.get("/v1/monitors", headers=auth_headers(None))

    assert response.status_code == 403
    assert response.json()["error_code"] == "NO_ORGANIZATION"


def test_an_unauthenticated_caller_is_refused(client: TestClient, repository: MonitorRepository) -> None:
    """With no authorizer claims every route answers 401."""
    _ = repository
    assert client.get("/v1/monitors").status_code == 401
    assert client.post("/v1/monitors", json=monitor_body()).status_code == 401


def test_list_paginates_without_gaps_or_repeats(client: TestClient, create: Create) -> None:
    """Walking the cursor returns every monitor exactly once, by name within a state."""
    created = [create(name=f"m{index}")["monitor_id"] for index in range(5)]
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        body = client.get("/v1/monitors", params=params, headers=A).json()
        seen.extend(item["monitor_id"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == created
    assert pages == 3


def test_list_reports_the_exact_total_on_the_first_page_only(client: TestClient, create: Create) -> None:
    """The first page carries the org's exact monitor count, and later pages repeat none."""
    for index in range(3):
        create(name=f"m{index}")
    create(ORG_B)

    first = client.get("/v1/monitors", params={"limit": 2}, headers=A).json()
    last = client.get("/v1/monitors", params={"limit": 2, "cursor": first["next_cursor"]}, headers=A).json()

    assert (first["total"], first["total_is_lower_bound"]) == (3, False)
    assert first["next_cursor"] is not None
    assert len(last["items"]) == 1
    assert (last["next_cursor"], last["total"], last["total_is_lower_bound"]) == (None, None, False)


def test_an_empty_org_lists_a_zero_total(client: TestClient, repository: MonitorRepository) -> None:
    """An org with no monitors answers an exact total of zero and no cursor."""
    _ = repository
    body = client.get("/v1/monitors", headers=A).json()

    assert body == {"items": [], "next_cursor": None, "total": 0, "total_is_lower_bound": False}


def test_a_deleted_monitor_leaves_the_total(client: TestClient, create: Create) -> None:
    """Deleting a monitor takes it out of the reported total."""
    kept, dropped = create()["monitor_id"], create()["monitor_id"]
    assert client.delete(f"/v1/monitors/{dropped}", headers=A).status_code == 204

    body = client.get("/v1/monitors", headers=A).json()

    assert [item["monitor_id"] for item in body["items"]] == [kept]
    assert body["total"] == 1


def test_a_cursor_from_another_org_is_refused(client: TestClient, create: Create) -> None:
    """A cursor is scoped to the org it was issued to."""
    for _ in range(2):
        create()
    cursor = client.get("/v1/monitors", params={"limit": 1}, headers=A).json()["next_cursor"]

    assert cursor is not None
    response = client.get("/v1/monitors", params={"cursor": cursor}, headers=B)
    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_CURSOR"


def test_a_garbage_cursor_is_refused(client: TestClient, repository: MonitorRepository) -> None:
    """A cursor that is not one this API issued answers 400."""
    _ = repository
    assert client.get("/v1/monitors", params={"cursor": "not-a-cursor"}, headers=A).status_code == 400


def test_free_plan_stops_at_ten_monitors(client: TestClient, create: Create) -> None:
    """The eleventh monitor on Free is refused with the plan-limit code."""
    for index in range(10):
        create(name=f"m{index}")

    response = client.post("/v1/monitors", json=monitor_body(), headers=A)

    assert response.status_code == 403
    assert response.json()["error_code"] == "PLAN_LIMIT_EXCEEDED"
    assert len(client.get("/v1/monitors", headers=A).json()["items"]) == 10


@pytest.mark.parametrize(("plan", "limit"), [("starter", 25), ("team", 100), ("business", 300)])
def test_paid_plans_stop_at_their_quota(
    client: TestClient, repository: MonitorRepository, create: Create, plan: Plan, limit: int
) -> None:
    """Each paid plan admits its last monitor and refuses the next."""
    repository.set_plan(ORG_A, plan)
    _fill_quota(repository, ORG_A, limit - 1)

    create()
    response = client.post("/v1/monitors", json=monitor_body(), headers=A)

    assert response.status_code == 403
    assert repository.monitor_count(ORG_A) == limit


def test_quotas_are_per_org(client: TestClient, repository: MonitorRepository, create: Create) -> None:
    """One org at its quota does not hold back another."""
    _fill_quota(repository, ORG_A, 10)

    assert client.post("/v1/monitors", json=monitor_body(), headers=A).status_code == 403
    create(ORG_B)


def test_deleting_frees_quota(client: TestClient, repository: MonitorRepository, create: Create) -> None:
    """A delete uncounts the monitor so the org can create another."""
    _fill_quota(repository, ORG_A, 9)
    monitor_id = create()["monitor_id"]

    assert client.delete(f"/v1/monitors/{monitor_id}", headers=A).status_code == 204
    assert repository.monitor_count(ORG_A) == 9
    create()


@pytest.mark.parametrize(
    ("plan", "interval", "status_code"),
    [("free", 180, 201), ("free", 60, 403), ("starter", 60, 201), ("starter", 30, 403), ("team", 30, 201)],
)
def test_plan_gates_the_minimum_interval(
    client: TestClient, repository: MonitorRepository, plan: Plan, interval: int, status_code: int
) -> None:
    """Free runs every 3 minutes at most, Starter every minute, and 30 seconds needs Team."""
    repository.set_plan(ORG_A, plan)

    response = client.post("/v1/monitors", json=monitor_body(interval_s=interval), headers=A)

    assert response.status_code == status_code, response.text


def test_update_cannot_speed_past_the_plan(client: TestClient, create: Create) -> None:
    """A PATCH to an interval the plan refuses is a 403 and changes nothing."""
    created = create()
    path = f"/v1/monitors/{created['monitor_id']}"

    response = client.patch(path, json={"version": 1, "interval_s": 30}, headers=A)

    assert response.status_code == 403
    assert client.get(path, headers=A).json()["version"] == 1


def test_update_bumps_the_version(client: TestClient, create: Create) -> None:
    """A PATCH changes only what it names and moves the version on."""
    created = create()

    response = client.patch(
        f"/v1/monitors/{created['monitor_id']}", json={"version": 1, "name": "Renamed", "threshold": 3}, headers=A
    )

    body = response.json()
    assert response.status_code == 200
    assert (body["name"], body["threshold"], body["version"]) == ("Renamed", 3, 2)
    assert body["interval_s"] == created["interval_s"]
    assert body["created_at"] == created["created_at"]


def test_a_stale_version_is_a_conflict(client: TestClient, create: Create) -> None:
    """A PATCH based on an old read answers 409 and leaves the newer write in place."""
    created = create()
    path = f"/v1/monitors/{created['monitor_id']}"
    client.patch(path, json={"version": 1, "name": "First"}, headers=A)

    response = client.patch(path, json={"version": 1, "name": "Second"}, headers=A)

    assert response.status_code == 409
    assert response.json()["error_code"] == "VERSION_CONFLICT"
    assert client.get(path, headers=A).json()["name"] == "First"


def test_a_lost_race_is_caught_by_the_conditional_write(create: Create, repository: MonitorRepository) -> None:
    """The stored version guards the write itself, not only the read before it."""
    created = create()
    stored = repository.find(ORG_A, created["monitor_id"])
    assert stored is not None
    monitor, sealed = stored.monitor, stored.sealed_headers
    repository.replace(monitor.model_copy(update={"version": 2}), sealed, expected_version=1)

    with pytest.raises(MonitorConflictError):
        repository.replace(monitor.model_copy(update={"version": 2, "name": "late"}), sealed, expected_version=1)


def test_pause_and_resume_move_shard_membership(client: TestClient, create: Create, shards: RecordingShards) -> None:
    """Create joins, pause leaves, resume rejoins, and the state follows."""
    monitor_id = create()["monitor_id"]
    path = f"/v1/monitors/{monitor_id}"

    paused = client.patch(path, json={"version": 1, "paused": True}, headers=A).json()
    resumed = client.patch(path, json={"version": 2, "paused": False}, headers=A).json()

    assert (paused["paused"], paused["state"]) == (True, "paused")
    assert (resumed["paused"], resumed["state"]) == (False, "pending")
    assert shards.joined == [monitor_id, monitor_id]
    assert shards.left == [monitor_id]


def test_an_interval_change_moves_an_active_monitor_between_shards(
    client: TestClient, create: Create, shards: RecordingShards
) -> None:
    """An active monitor whose interval changes leaves its shard and joins one for the new interval."""
    monitor_id = create()["monitor_id"]

    client.patch(f"/v1/monitors/{monitor_id}", json={"version": 1, "name": "renamed"}, headers=A)
    client.patch(f"/v1/monitors/{monitor_id}", json={"version": 2, "interval_s": 180}, headers=A)

    assert shards.joined == [monitor_id, monitor_id]
    assert shards.left == [monitor_id]


def test_a_monitor_created_paused_joins_no_shard(create: Create, shards: RecordingShards) -> None:
    """A paused create stores the monitor without scheduling it."""
    created = create(paused=True)

    assert created["state"] == "paused"
    assert shards.joined == []


def test_delete_removes_and_leaves_its_shard(client: TestClient, create: Create, shards: RecordingShards) -> None:
    """A delete answers 204, the monitor is gone, and an active one leaves its shard."""
    monitor_id = create()["monitor_id"]
    path = f"/v1/monitors/{monitor_id}"

    assert client.delete(path, headers=A).status_code == 204
    assert client.get(path, headers=A).status_code == 404
    assert client.delete(path, headers=A).status_code == 404
    assert shards.left == [monitor_id]


def test_ssrf_targets_are_refused_through_the_api(client: TestClient, repository: MonitorRepository) -> None:
    """The API refuses a private target with a 422 and stores nothing."""
    for url in ("http://169.254.169.254/", "http://[::1]/"):
        response = client.post("/v1/monitors", json=monitor_body(check={"url": url}), headers=A)
        assert response.status_code == 422
    assert repository.monitor_count(ORG_A) == 0
