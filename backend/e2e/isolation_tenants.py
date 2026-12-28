"""Watchlamp's adapter for the shared isolation kit against a deployed stage.

Watchlamp takes the org from the verified token, never from the path, so no route carries a
tenant path parameter and the kit's default `org_params` match nothing. Each probe sends the
owner's resource ids as the intruder instead. Two dedicated test accounts, each bound to an
org of its own, sign in through the stage's identity issuer. Their credentials are SecureString
JSON `{"email": ..., "password": ...}` at `<E2E_ISOLATION_SSM_PREFIX>/tenant-a` and `/tenant-b`.
Each account holds a paused monitor. On staging and production, `infra/e2e_isolation.tf`
generates the passwords straight into write-only SSM parameters, and `e2e.seed_isolation` writes each
account's user, monitor and counter rows from the shared fixture and sets its password
credential from SSM before the suite. The suite itself only reads, so it grows nothing on the stage.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr
from webbpulse.e2e.isolation import DENIED_STATUSES, IsolationCase, SeededResource, Tenant, assert_isolated
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.tenancy.core import Org, OrgId, parse_org_id

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from webbpulse.e2e.isolation import ProbeResult

PREFIX_VARIABLE: Final = "E2E_ISOLATION_SSM_PREFIX"
"""The variable naming the SSM path that holds the two test accounts' credentials."""

ENFORCE_VARIABLE: Final = "E2E_ISOLATION_ENFORCE"
"""The variable that turns the report-only run into a gate once it is calibrated."""

TENANT_PARAMETERS: Final = ("tenant-a", "tenant-b")
"""The parameter names under the prefix, one per test account."""

NOT_PROVISIONED_REASON: Final = (
    f"{PREFIX_VARIABLE} is unset, so this stage has no isolation test accounts. Deployed stages get "
    "them from infra/e2e_isolation.tf and e2e.seed_isolation: two accounts bound to distinct orgs, "
    'one monitor each, and SecureString JSON {"email": ..., "password": ...} at <prefix>/tenant-a and '
    f"<prefix>/tenant-b, with {PREFIX_VARIABLE} set by e2e.yml (UPTM-91)."
)
"""Why the suite skips when no test accounts are provisioned."""

EMPTY_FOR_A_FOREIGN_INCIDENT: Final = frozenset({int(HTTPStatus.OK), *DENIED_STATUSES})
"""What the delivery list may answer a foreign caller: its own org's records for that id, always none."""


@dataclass(frozen=True)
class ResourceKind:
    """One kind of tenant resource, how to list it and which routes read one by id.

    Attributes:
        list_path: The route that lists the caller's resources of this kind.
        id_field: The field of each listed item, and the path parameter, holding its id.
        detail_paths: The read routes that take that id.
    """

    list_path: str
    id_field: str
    detail_paths: tuple[str, ...]


RESOURCE_KINDS: Final = (
    ResourceKind(
        "/v1/monitors",
        "monitor_id",
        (
            "/v1/monitors/{monitor_id}",
            "/v1/monitors/{monitor_id}/results",
            "/v1/monitors/{monitor_id}/uptime",
        ),
    ),
    ResourceKind("/v1/status-pages", "page_id", ("/v1/status-pages/{page_id}",)),
    ResourceKind(
        "/v1/incidents",
        "incident_id",
        (
            "/v1/incidents/{incident_id}",
            "/v1/incidents/{incident_id}/updates",
            "/v1/incidents/{incident_id}/deliveries",
        ),
    ),
    ResourceKind("/v1/maintenance", "maintenance_id", ("/v1/maintenance/{maintenance_id}",)),
    ResourceKind(
        "/v1/alert-sinks",
        "sink_id",
        ("/v1/alert-sinks/{sink_id}", "/v1/integrations/linear/sinks/{sink_id}/teams"),
    ),
    ResourceKind("/v1/org/memberships", "org_id", ()),
    ResourceKind("/v1/org/members", "user_id", ()),
    ResourceKind("/v1/org/invites", "invite_id", ()),
    ResourceKind("/v1/api-keys", "key_id", ()),
)
"""Every tenant read route the gateway serves, grouped by the resource it reads."""

ACTION_PATHS: Final = (
    "/v1/incidents/{incident_id}/updates",
    "/v1/alert-sinks/{sink_id}/recipients/resend",
    "/v1/alert-sinks/{sink_id}/test",
    "/v1/org/invites/{invite_id}/resend",
    "/v1/api-keys/{key_id}/rotate",
)
"""Every tenant route that acts on a resource by id with a POST."""

GUARDED_ROUTES: Final = (
    *(("GET", path) for kind in RESOURCE_KINDS for path in (kind.list_path, *kind.detail_paths)),
    *(("POST", path) for path in ACTION_PATHS),
)
"""The method and path of every tenant route a request without a valid token must be refused on."""

DENIED_OVERRIDES: Final[Mapping[str, frozenset[int]]] = {
    "/v1/incidents/{incident_id}/deliveries": EMPTY_FOR_A_FOREIGN_INCIDENT
}
"""Routes whose refusal is not a 403 or 404, with what they may answer instead."""


class TenantCredential(BaseModel):
    """One test account's sign-in, as stored in SSM.

    Attributes:
        email: The account's email.
        password: The account's password, never printed.
        user_id: The account's user id, which keys its credential row for the seeder.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    email: str
    password: SecretStr
    user_id: str | None = None


class SsmReader(Protocol):
    """The part of a boto3 SSM client the suite reads with."""

    def get_parameter(self, *, Name: str, WithDecryption: bool) -> Mapping[str, Mapping[str, object]]:  # noqa: N803
        """Read one parameter.

        Args:
            Name: The parameter's full name.
            WithDecryption: Whether to decrypt a SecureString.

        Returns:
            The response, whose `Parameter.Value` is the value.
        """
        ...


@dataclass(frozen=True)
class HeldResources:
    """The ids one account holds of each resource kind, read through its own token.

    Attributes:
        ids: The ids per id field, in listing order.
    """

    ids: Mapping[str, tuple[str, ...]]

    @property
    def markers(self) -> tuple[str, ...]:
        """Every id held, which no foreign answer may carry.

        Returns:
            The ids.
        """
        return tuple(value for values in self.ids.values() for value in values)


def read_credential(ssm: SsmReader, name: str) -> TenantCredential:
    """Read and validate one account's sign-in.

    Args:
        ssm: A boto3 SSM client.
        name: The parameter's full name.

    Returns:
        The credential.
    """
    response = ssm.get_parameter(Name=name, WithDecryption=True)
    return TenantCredential.model_validate_json(str(response["Parameter"]["Value"]))


def tenant_org(claims: Mapping[str, object], label: str) -> Org:
    """Build the kit's org from the tenant claim of a signed-in account's token.

    Args:
        claims: The access token's claims.
        label: The account's parameter name, for the org's name.

    Returns:
        The org the token names.

    Raises:
        ValueError: When the token names no org.
    """
    tenant = claims.get(TENANT_CLAIM)
    if not isinstance(tenant, str) or not tenant.strip():
        msg = f"The {label} test account's token carries no {TENANT_CLAIM} claim; bind the account to an org."
        raise ValueError(msg)
    org_id = parse_org_id(tenant.strip())
    return Org(
        org_id=org_id,
        slug=f"isolation-{org_id.lower()}",
        name=f"Watchlamp isolation {label}",
        status="active",
        created_at=datetime.now(UTC),
    )


def listed_ids(listing: object, id_field: str) -> tuple[str, ...]:
    """Collect the ids of a list route's items.

    Args:
        listing: The list route's JSON body.
        id_field: The field holding each item's id.

    Returns:
        Every non-empty id, in listing order.

    Raises:
        ValueError: When the body is not an object with an `items` list.
    """
    items = listing.get("items") if isinstance(listing, dict) else None
    if not isinstance(items, list):
        msg = f"Expected a JSON object with an items list when reading {id_field} values"
        raise ValueError(msg)  # noqa: TRY004
    return tuple(
        value for item in items if isinstance(item, dict) and isinstance(value := item.get(id_field), str) and value
    )


def held_resources(listings: Mapping[str, object]) -> HeldResources:
    """Read what an account holds from its own list routes' bodies.

    Args:
        listings: Each list route's JSON body, keyed by its path.

    Returns:
        The ids held per kind.

    Raises:
        ValueError: When the account holds no monitor, so there is nothing to probe with.
    """
    ids = {kind.id_field: listed_ids(listings[kind.list_path], kind.id_field) for kind in RESOURCE_KINDS}
    if not ids["monitor_id"]:
        msg = "A test account holds no monitor; create one per account (UPTM-90)."
        raise ValueError(msg)
    return HeldResources(ids=ids)


def isolation_cases(held: Mapping[OrgId, HeldResources]) -> tuple[IsolationCase, ...]:
    """The read cases to probe, for what every account holds.

    Each list route is body-checked for the owner's ids. A detail route is probed with the
    owner's first id of its kind, and only when every account holds one, because the kit
    fails a route whose path parameter it cannot fill.

    Args:
        held: What each account holds, keyed by its org.

    Returns:
        The cases.
    """

    def markers(owner: Tenant) -> SeededResource:
        """Name everything the owner holds.

        Args:
            owner: The owner.

        Returns:
            Its ids, as markers.
        """
        return SeededResource(markers=held[owner.org.org_id].markers)

    def first_id(id_field: str) -> Callable[[Tenant], SeededResource]:
        """Build a seed that fills one path parameter with the owner's first id of a kind.

        Args:
            id_field: The path parameter.

        Returns:
            The seed.
        """

        def seed(owner: Tenant) -> SeededResource:
            """Fill the path parameter with the owner's id and mark everything it holds.

            Args:
                owner: The owner.

            Returns:
                The owner's id and markers.
            """
            resources = held[owner.org.org_id]
            return SeededResource(path_params={id_field: resources.ids[id_field][0]}, markers=resources.markers)

        return seed

    cases = [IsolationCase(method="GET", path=kind.list_path, seed=markers) for kind in RESOURCE_KINDS]
    for kind in RESOURCE_KINDS:
        if not all(resources.ids[kind.id_field] for resources in held.values()):
            continue
        for path in kind.detail_paths:
            denied = DENIED_OVERRIDES.get(path, DENIED_STATUSES)
            cases.append(IsolationCase(method="GET", path=path, seed=first_id(kind.id_field), denied=denied))
    return tuple(cases)


def isolation_failure(results: Iterable[ProbeResult]) -> str | None:
    """Describe what broke isolation, or `None` when every probe held.

    Args:
        results: The kit's results.

    Returns:
        The kit's failure message, or `None`.
    """
    try:
        assert_isolated(results)
    except AssertionError as error:
        return str(error)
    return None


def enforced(environ: Mapping[str, str]) -> bool:
    """Whether a broken probe fails the run rather than being reported.

    Args:
        environ: The process environment.

    Returns:
        True when the gate is turned on.
    """
    return environ.get(ENFORCE_VARIABLE, "").strip().lower() in {"1", "true", "yes"}
