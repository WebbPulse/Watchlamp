"""The staging isolation suite's adapter: credentials, orgs, held ids, cases and the report-only gate."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

import pytest
from webbpulse.e2e.isolation import DEFAULT_ORG_PARAMS, Tenant, run_isolation
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.tenancy.core import Org, parse_org_id

from app.wiring import build_app
from e2e.isolation_tenants import (
    ACTION_PATHS,
    EMPTY_FOR_A_FOREIGN_INCIDENT,
    RESOURCE_KINDS,
    HeldResources,
    enforced,
    held_resources,
    isolation_cases,
    isolation_failure,
    listed_ids,
    read_credential,
    tenant_org,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from webbpulse.e2e.isolation import JsonValue

ORG_A: Final = "01JB0000000000000000000AAA"
"""The first test org."""

ORG_B: Final = "01JB0000000000000000000BBB"
"""The second test org."""


@dataclass(frozen=True)
class FakeResponse:
    """A canned HTTP answer.

    Attributes:
        status_code: The status.
        text: The body.
    """

    status_code: int
    text: str


@dataclass
class FakeApi:
    """A deployed API stand-in that answers each org from its own resources.

    Attributes:
        resources: Each org's ids per id field.
        leak: When set, every list answers the first org's items to everyone.
    """

    resources: Mapping[str, Mapping[str, tuple[str, ...]]]
    leak: bool = False
    seen: list[str] = field(default_factory=list)

    def requester(self, org_id: str) -> FakeRequester:
        """Build the requester acting as one org.

        Args:
            org_id: The org.

        Returns:
            The requester.
        """
        return FakeRequester(api=self, org_id=org_id)


@dataclass
class FakeRequester:
    """Sends requests to a `FakeApi` as one org.

    Attributes:
        api: The API.
        org_id: The org the requester acts as.
    """

    api: FakeApi
    org_id: str

    def request(
        self, method: str, url: str, /, *, json: JsonValue = None, params: Mapping[str, str] | None = None
    ) -> FakeResponse:
        """Answer a read as the API would for this org.

        Args:
            method: The HTTP method, always GET.
            url: The concrete path.
            json: The body, unused.
            params: The query, unused.

        Returns:
            The answer.
        """
        _ = (method, json, params)
        self.api.seen.append(url)
        owner = ORG_A if self.api.leak else self.org_id
        own = self.api.resources[owner]
        for kind in RESOURCE_KINDS:
            if url == kind.list_path:
                items = [{kind.id_field: value, "org_id": owner} for value in own[kind.id_field]]
                return FakeResponse(200, _dumps({"items": items}))
        if url.endswith("/deliveries"):
            return FakeResponse(200, _dumps({"items": []}))
        held = {value for values in self.api.resources[self.org_id].values() for value in values}
        if url.rstrip("/").split("/")[3] in held:
            return FakeResponse(200, _dumps({}))
        return FakeResponse(404, _dumps({"detail": "Not found."}))


def _dumps(value: object) -> str:
    """Serialise a body.

    Args:
        value: The body.

    Returns:
        Its JSON text.
    """
    return json.dumps(value)


def _org(org_id: str) -> Org:
    """Build a kit org.

    Args:
        org_id: The org id.

    Returns:
        The org.
    """
    return Org(
        org_id=parse_org_id(org_id), slug=org_id.lower(), name=org_id, status="active", created_at=datetime.now(UTC)
    )


def _resources(suffix: str, *, sinks: bool = True) -> dict[str, tuple[str, ...]]:
    """One org's ids of every kind.

    Args:
        suffix: Makes the ids the org's own.
        sinks: Whether the org holds an alert sink.

    Returns:
        The ids per id field.
    """
    return {
        "monitor_id": (f"mon-{suffix}",),
        "page_id": (f"page-{suffix}",),
        "incident_id": (f"inc-{suffix}",),
        "maintenance_id": (f"mw-{suffix}",),
        "sink_id": (f"sink-{suffix}",) if sinks else (),
        "org_id": (f"org-{suffix}",),
        "user_id": (f"user-{suffix}",),
        "invite_id": (f"invite-{suffix}",),
        "key_id": (f"key-{suffix}",),
    }


def _report(api: FakeApi) -> str | None:
    """Run the suite's cases over a fake API as both orgs.

    Args:
        api: The API.

    Returns:
        The failure, or `None` when isolation held.
    """
    held = {parse_org_id(org_id): HeldResources(ids=ids) for org_id, ids in api.resources.items()}
    tenants = [
        Tenant(org=_org(org_id), owner_user_id=f"isolation:{org_id}", requester=api.requester(org_id))
        for org_id in api.resources
    ]
    return isolation_failure(run_isolation(isolation_cases(held), tenants))


def test_a_refusing_api_passes_every_read_route() -> None:
    api = FakeApi(resources={ORG_A: _resources("a"), ORG_B: _resources("b")})

    assert _report(api) is None
    assert "/v1/monitors/mon-a" in api.seen
    assert "/v1/integrations/linear/sinks/sink-b/teams" in api.seen


def test_a_list_serving_another_orgs_items_fails() -> None:
    api = FakeApi(resources={ORG_A: _resources("a"), ORG_B: _resources("b")}, leak=True)

    failure = _report(api)

    assert failure is not None
    assert "/v1/monitors" in failure
    assert "body leaked" in failure
    assert "mon-a" not in failure


def test_a_kind_one_account_lacks_is_listed_but_not_probed_by_id() -> None:
    held = {
        parse_org_id(ORG_A): HeldResources(ids=_resources("a")),
        parse_org_id(ORG_B): HeldResources(ids=_resources("b", sinks=False)),
    }

    paths = {case.path for case in isolation_cases(held)}

    assert "/v1/alert-sinks" in paths
    assert "/v1/alert-sinks/{sink_id}" not in paths
    assert "/v1/monitors/{monitor_id}" in paths


def test_only_the_delivery_list_may_answer_a_foreign_incident_with_200() -> None:
    held = {
        parse_org_id(ORG_A): HeldResources(ids=_resources("a")),
        parse_org_id(ORG_B): HeldResources(ids=_resources("b")),
    }

    lenient = {case.path for case in isolation_cases(held) if 200 in case.denied}

    assert lenient == {"/v1/incidents/{incident_id}/deliveries"}
    assert frozenset({200, 403, 404}) == EMPTY_FOR_A_FOREIGN_INCIDENT


def test_every_tenant_read_route_with_an_id_is_covered() -> None:
    paths = build_app().openapi()["paths"]
    reads_by_id = {path for path, item in paths.items() if "get" in item and "{" in path}

    covered = {path for kind in RESOURCE_KINDS for path in kind.detail_paths}

    assert covered == reads_by_id


def test_every_tenant_action_with_an_id_is_covered() -> None:
    paths = build_app().openapi()["paths"]

    assert set(ACTION_PATHS) == {path for path, item in paths.items() if "post" in item and "{" in path}


def test_no_route_names_the_tenant_in_its_path() -> None:
    paths = build_app().openapi()["paths"]

    assert not [path for path in paths for name in DEFAULT_ORG_PARAMS if f"{{{name}}}" in path]


def test_held_resources_reads_each_list_and_needs_a_monitor() -> None:
    listings: dict[str, object] = {kind.list_path: {"items": []} for kind in RESOURCE_KINDS}
    listings["/v1/monitors"] = {"items": [{"monitor_id": "mon-1"}, {"monitor_id": ""}, "junk"], "next_cursor": None}

    assert held_resources(listings).markers == ("mon-1",)
    listings["/v1/monitors"] = {"items": []}
    with pytest.raises(ValueError, match="no monitor"):
        held_resources(listings)


def test_listed_ids_refuses_a_body_without_items() -> None:
    with pytest.raises(ValueError, match="items list"):
        listed_ids([], "monitor_id")


def test_tenant_org_reads_the_tenant_claim() -> None:
    assert tenant_org({TENANT_CLAIM: ORG_A}, "tenant-a").org_id == ORG_A
    with pytest.raises(ValueError, match="tenant-b"):
        tenant_org({"sub": "user"}, "tenant-b")


def test_read_credential_never_exposes_the_password() -> None:
    class Ssm:
        """An SSM stand-in holding one parameter."""

        def get_parameter(self, *, Name: str, WithDecryption: bool) -> Mapping[str, Mapping[str, object]]:  # noqa: N803
            """Answer the stored credential.

            Args:
                Name: The parameter's name, unused.
                WithDecryption: Must be true.

            Returns:
                The response.
            """
            _ = Name
            assert WithDecryption
            return {"Parameter": {"Value": '{"email": "a@example.com", "password": "hunter22"}'}}

    credential = read_credential(Ssm(), "/watchlamp/staging/e2e/isolation/tenant-a")

    assert credential.email == "a@example.com"
    assert credential.password.get_secret_value() == "hunter22"
    assert "hunter22" not in repr(credential)


@pytest.mark.parametrize(
    ("value", "expected"), [("", False), ("0", False), ("1", True), ("true", True), (" YES ", True)]
)
def test_the_gate_is_report_only_until_enforced(value: str, expected: bool) -> None:  # noqa: FBT001
    assert enforced({"E2E_ISOLATION_ENFORCE": value}) is expected
    assert not enforced({})
