"""The state of a custom domain, and the DNS proof that lets it be routed."""

from __future__ import annotations

import socket
import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from botocore.exceptions import ClientError

from app.domains.monitors.repository import monitor_repository
from app.domains.statuspages.custom_domains import (
    ACM_TIMEOUT_S,
    CERTIFICATE_TTL_S,
    AcmCertificates,
    Certificate,
    CertificateUnavailableError,
    CustomDomains,
    DnsUnavailableError,
    DomainEvidence,
    SystemResolver,
    custom_domains,
    domain_status,
)
from app.domains.statuspages.hosts import HostRouter, InMemoryHostRouteStore
from app.domains.statuspages.repository import status_page_repository
from app.domains.statuspages.router import get_custom_domains, get_host_router
from app.settings import Settings, get_settings
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping

    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import Table

A = auth_headers(ORG_A)
B = auth_headers(ORG_B)
STATUS_DOMAIN = "status.watchlamp.dev"
HOST = "status.acme.com"
TARGET = f"01page.{STATUS_DOMAIN}"
SERVED_ARN = "arn:aws:acm:us-east-1:123456789012:certificate/served"
PENDING_ARN = "arn:aws:acm:us-east-1:123456789012:certificate/pending"
RECORD = {"name": f"_x.{HOST}", "type": "CNAME", "value": "_y.acm-validations.aws"}


def _answer(
    *hosts: str,
    status: str = "ISSUED",
    validation: str = "SUCCESS",
    in_use: bool = True,
    reason: str | None = None,
    record: bool = True,
) -> dict[str, Any]:
    """Build ACM's description of a certificate.

    Args:
        hosts: The names on it.
        status: Its status.
        validation: The validation status of each name.
        in_use: Whether a distribution serves it.
        reason: Why it failed, or None.
        record: Whether ACM has issued the validation records.

    Returns:
        The `DescribeCertificate` answer.
    """
    options: list[dict[str, Any]] = [
        {"DomainName": host, "ValidationStatus": validation, "ValidationMethod": "DNS"}
        | (
            {"ResourceRecord": {"Name": f"_x.{host}.", "Type": "CNAME", "Value": "_y.acm-validations.aws."}}
            if record
            else {}
        )
        for host in hosts
    ]
    certificate: dict[str, Any] = {
        "Status": status,
        "InUseBy": ["arn:aws:cloudfront::123456789012:distribution/E1"] if in_use else [],
        "DomainValidationOptions": options,
    }
    if reason is not None:
        certificate["FailureReason"] = reason
    return {"Certificate": certificate}


def _certificate(*hosts: str, **options: Any) -> Certificate:
    """Build a certificate as the reader returns it.

    Args:
        hosts: The names on it.
        options: What `_answer` takes.

    Returns:
        The certificate.
    """
    return Certificate.model_validate(_answer(*hosts, **options)["Certificate"])


@dataclass
class StubAcm:
    """Answers `DescribeCertificate` from a table.

    Attributes:
        answers: The answer for each certificate.
        calls: Every certificate asked about.
    """

    answers: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    def describe_certificate(self, *, CertificateArn: str) -> Mapping[str, Any]:  # noqa: N803
        """Describe a certificate.

        Args:
            CertificateArn: The certificate.

        Returns:
            The answer on file.

        Raises:
            ClientError: When none is on file.
        """
        self.calls.append(CertificateArn)
        if CertificateArn not in self.answers:
            raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "DescribeCertificate")
        return self.answers[CertificateArn]


@dataclass
class StubResolver:
    """Answers canonical names from a table.

    Attributes:
        names: The canonical name of each hostname; one that is absent does not resolve.
        down: Whether every lookup fails.
        before_answer: Called before each answer, to interleave another request.
    """

    names: dict[str, str] = field(default_factory=dict)
    down: bool = False
    before_answer: Callable[[], None] | None = None

    def canonical_name(self, hostname: str) -> str | None:
        """Return the canonical name on file.

        Args:
            hostname: The hostname.

        Returns:
            The name, or None.

        Raises:
            DnsUnavailableError: While down.
        """
        if self.before_answer is not None:
            self.before_answer()
        if self.down:
            raise DnsUnavailableError
        return self.names.get(hostname)


@dataclass
class FlakyStore(InMemoryHostRouteStore):
    """A route store that can be made to refuse writes.

    Attributes:
        failing: Whether writes are refused.
        writes: How many writes were made.
    """

    failing: bool = False
    writes: int = 0

    def apply(self, *, puts: Mapping[str, str], deletes: Collection[str]) -> None:
        """Write and remove routes unless failing.

        Args:
            puts: The routes to write.
            deletes: The routes to remove.

        Raises:
            ClientError: While failing.
        """
        self.writes += 1
        if self.failing:
            raise ClientError({"Error": {"Code": "InternalServerException", "Message": "down"}}, "UpdateKeys")
        InMemoryHostRouteStore.apply(self, puts=puts, deletes=deletes)


@dataclass
class World:
    """The stubbed outside world the API runs against.

    Attributes:
        store: The hostname routes.
        dns: The resolver.
        acm: The ACM client.
    """

    store: FlakyStore = field(default_factory=FlakyStore)
    dns: StubResolver = field(default_factory=StubResolver)
    acm: StubAcm = field(default_factory=StubAcm)


@pytest.fixture
def world(client: TestClient, table: Table) -> Iterator[World]:
    """Run the API against stubbed DNS, ACM and routes, with both orgs on a paid plan.

    Args:
        client: The test client.
        table: Requested so the table exists.

    Yields:
        The stubs.
    """
    _ = table
    stubs = World()
    stubs.acm.answers[SERVED_ARN] = _answer(f"*.{STATUS_DOMAIN}")
    hosts = HostRouter(status_domain=STATUS_DOMAIN, store=stubs.store)
    app: Any = client.app
    app.dependency_overrides[get_host_router] = lambda: hosts
    app.dependency_overrides[get_custom_domains] = lambda: CustomDomains(
        hosts=hosts,
        resolver=stubs.dns,
        certificates=AcmCertificates(client=stubs.acm),
        served_arn=SERVED_ARN,
    )
    plans = monitor_repository(get_settings())
    plans.set_plan(ORG_A, "team")
    plans.set_plan(ORG_B, "team")
    yield stubs
    app.dependency_overrides.pop(get_host_router, None)
    app.dependency_overrides.pop(get_custom_domains, None)


def _attach(client: TestClient, headers: dict[str, str] = A, slug: str = "acme") -> str:
    """Create a page holding the custom domain.

    Args:
        client: The test client.
        headers: The caller's credential.
        slug: The page's slug.

    Returns:
        The page's id.
    """
    body = {"slug": slug, "title": "Acme", "components": [], "custom_domain": HOST}
    response = client.post("/v1/status-pages", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["page_id"])


def _read(client: TestClient, page_id: str, headers: dict[str, str] = A) -> dict[str, Any]:
    """Read a page.

    Args:
        client: The test client.
        page_id: The page.
        headers: The caller's credential.

    Returns:
        The page's JSON.
    """
    response = client.get(f"/v1/status-pages/{page_id}", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _target(page_id: str) -> str:
    """Return the CNAME target of a page.

    Args:
        page_id: The page.

    Returns:
        The hostname.
    """
    return f"{page_id.lower()}.{STATUS_DOMAIN}"


WILDCARD = _certificate(f"*.{STATUS_DOMAIN}")
ACTIVE = DomainEvidence(
    hostname=HOST, target=TARGET, canonical=TARGET, routed=True, served=_certificate(HOST), pending=None
)
WAITING = _certificate(HOST, status="PENDING_VALIDATION", validation="PENDING_VALIDATION", in_use=False)


@pytest.mark.parametrize(
    ("evidence", "state", "reason"),
    [
        (ACTIVE, "active", None),
        (replace(ACTIVE, canonical=None), "pending_dns", "cname_missing"),
        (replace(ACTIVE, canonical=HOST), "pending_dns", "cname_missing"),
        (replace(ACTIVE, canonical=f"other.{STATUS_DOMAIN}"), "pending_dns", "cname_mismatch"),
        (replace(ACTIVE, served=WILDCARD, pending=WAITING), "pending_dns", "validation_record_missing"),
        (replace(ACTIVE, served=WILDCARD), "validating", "certificate_not_requested"),
        (replace(ACTIVE, served=None), "validating", "certificate_not_requested"),
        (
            replace(ACTIVE, served=WILDCARD, pending=_certificate(HOST, in_use=False)),
            "validating",
            "certificate_not_attached",
        ),
        (replace(ACTIVE, served=_certificate(HOST, in_use=False)), "validating", "certificate_not_attached"),
        (replace(ACTIVE, routed=False), "validating", "route_pending"),
        (
            replace(ACTIVE, served=WILDCARD, pending=_certificate(HOST, status="FAILED", reason="CAA_ERROR")),
            "failed",
            "CAA_ERROR",
        ),
        (
            replace(ACTIVE, canonical=None, pending=_certificate(HOST, status="VALIDATION_TIMED_OUT"), served=None),
            "failed",
            "VALIDATION_TIMED_OUT",
        ),
        (
            replace(ACTIVE, served=None, pending=_certificate(HOST, status="PENDING_VALIDATION", validation="FAILED")),
            "failed",
            "FAILED",
        ),
        (replace(ACTIVE, pending=_certificate(HOST, status="FAILED", reason="CAA_ERROR")), "active", None),
    ],
)
def test_each_state_and_reason(evidence: DomainEvidence, state: str, reason: str | None) -> None:
    """Failure is checked first, then the tenant's records, then Watchlamp's steps."""
    status = domain_status(evidence)

    assert (status.state, status.reason) == (state, reason)
    assert status.target.model_dump() == {"name": HOST, "type": "CNAME", "value": TARGET}


def test_validation_record_comes_from_the_certificate() -> None:
    """The record is ACM's without trailing dots, and null until ACM has issued one."""
    issued = domain_status(replace(ACTIVE, served=WILDCARD, pending=WAITING)).validation_record
    unissued = replace(ACTIVE, served=None, pending=_certificate(HOST, record=False))

    assert issued is not None
    assert issued.model_dump() == RECORD
    assert domain_status(unissued).validation_record is None
    assert domain_status(replace(ACTIVE, served=WILDCARD)).validation_record is None


def test_attaching_a_domain_does_not_route_it(client: TestClient, world: World) -> None:
    """A claimed domain stays unrouted while DNS is missing or points elsewhere."""
    page_id = _attach(client)
    missing = _read(client, page_id)
    world.dns.names[HOST] = f"acme.{STATUS_DOMAIN}"
    mismatched = _read(client, page_id)

    assert missing["custom_domain_status"] == {
        "state": "pending_dns",
        "reason": "cname_missing",
        "target": {"name": HOST, "type": "CNAME", "value": _target(page_id)},
        "validation_record": None,
    }
    assert mismatched["custom_domain_status"]["reason"] == "cname_mismatch"
    assert HOST not in world.store.routes


def test_matching_dns_routes_the_domain_once(client: TestClient, world: World) -> None:
    """The first read that finds the CNAME routes the domain, and later reads write nothing."""
    page_id = _attach(client)
    world.dns.names[HOST] = _target(page_id)
    world.acm.answers[SERVED_ARN] = _answer(f"*.{STATUS_DOMAIN}", HOST)
    first = _read(client, page_id)
    writes = world.store.writes
    second = _read(client, page_id)

    assert first["custom_domain_status"]["state"] == "active"
    assert first["version"] == 1
    assert "custom_domain_verified_at" not in first
    assert second == first
    assert world.store.routes[HOST] == page_id
    assert world.store.writes == writes


def test_a_failed_route_write_is_not_recorded_as_verified(client: TestClient, world: World) -> None:
    """A route that could not be written reads as pending and is retried on the next read."""
    page_id = _attach(client)
    world.dns.names[HOST] = _target(page_id)
    world.acm.answers[SERVED_ARN] = _answer(HOST)
    world.store.failing = True
    refused = _read(client, page_id)["custom_domain_status"]
    world.store.failing = False
    retried = _read(client, page_id)["custom_domain_status"]

    assert (refused["state"], refused["reason"]) == ("validating", "route_pending")
    assert retried["state"] == "active"


def test_lost_dns_changes_the_state_but_keeps_the_route(client: TestClient, world: World) -> None:
    """A routed domain whose CNAME disappears is reported, not taken down."""
    page_id = _attach(client)
    world.dns.names[HOST] = _target(page_id)
    _read(client, page_id)
    world.dns.names.clear()

    assert _read(client, page_id)["custom_domain_status"]["reason"] == "cname_missing"
    assert world.store.routes[HOST] == page_id


def test_other_edits_keep_a_verified_domain_routed(client: TestClient, world: World) -> None:
    """Editing the title keeps the proof; changing the domain clears it."""
    page_id = _attach(client)
    world.dns.names[HOST] = _target(page_id)
    _read(client, page_id)
    path = f"/v1/status-pages/{page_id}"
    client.patch(path, json={"version": 1, "title": "Acme 2"}, headers=A)
    kept = dict(world.store.routes)
    moved = client.patch(path, json={"version": 2, "custom_domain": "up.acme.com"}, headers=A)

    assert kept[HOST] == page_id
    assert moved.status_code == 200, moved.text
    assert set(world.store.routes) == {f"acme.{STATUS_DOMAIN}"}


@pytest.mark.parametrize("delete", [False, True], ids=["detach", "delete"])
def test_giving_up_a_domain_drops_its_route(client: TestClient, world: World, *, delete: bool) -> None:
    """Detaching the domain or deleting the page stops routing it."""
    page_id = _attach(client)
    world.dns.names[HOST] = _target(page_id)
    _read(client, page_id)
    path = f"/v1/status-pages/{page_id}"
    if delete:
        client.delete(path, headers=A)
    else:
        client.patch(path, json={"version": 1, "custom_domain": None}, headers=A)
        assert _read(client, page_id)["custom_domain_status"] is None

    assert HOST not in world.store.routes


def test_a_domain_claimed_by_another_org_is_refused(client: TestClient, world: World) -> None:
    """Another org's claim answers DOMAIN_TAKEN without naming the holder."""
    page_id = _attach(client)
    body = {"slug": "other", "title": "Other", "components": [], "custom_domain": HOST}
    response = client.post("/v1/status-pages", json=body, headers=B)

    assert response.status_code == 409
    assert response.json()["error_code"] == "DOMAIN_TAKEN"
    assert page_id not in response.text
    assert ORG_A not in response.text
    assert HOST not in world.store.routes


def test_a_leftover_cname_does_not_vouch_for_another_org(client: TestClient, world: World) -> None:
    """An org that reclaims a released domain is not routed by the last holder's CNAME."""
    first = _attach(client)
    world.dns.names[HOST] = _target(first)
    world.acm.answers[SERVED_ARN] = _answer(HOST)
    _read(client, first)
    client.delete(f"/v1/status-pages/{first}", headers=A)
    second = _attach(client, headers=B, slug="other")
    status = _read(client, second, headers=B)["custom_domain_status"]

    assert (status["state"], status["reason"]) == ("pending_dns", "cname_mismatch")
    assert HOST not in world.store.routes


@pytest.mark.parametrize("delete", [False, True], ids=["detach", "delete"])
def test_a_detach_racing_verification_leaves_no_route(client: TestClient, world: World, *, delete: bool) -> None:
    """A domain given up while its DNS is being looked up is not left routed."""
    page_id = _attach(client)
    path = f"/v1/status-pages/{page_id}"
    world.dns.names[HOST] = _target(page_id)

    def give_up() -> None:
        """Give the domain up between the page read and the proof."""
        world.dns.before_answer = None
        if delete:
            client.delete(path, headers=A)
        else:
            client.patch(path, json={"version": 1, "custom_domain": None}, headers=A)

    world.dns.before_answer = give_up
    response = client.get(path, headers=A)

    assert response.status_code == (404 if delete else 200)
    if not delete:
        assert response.json()["custom_domain"] is None
        assert response.json()["custom_domain_status"] is None
    assert HOST not in world.store.routes


def test_unreadable_dns_or_acm_reports_no_state(client: TestClient, world: World) -> None:
    """The status is null, and nothing is routed, when DNS or ACM cannot be read."""
    page_id = _attach(client)
    world.dns.down = True
    assert _read(client, page_id)["custom_domain_status"] is None
    assert HOST not in world.store.routes

    world.dns.down = False
    world.acm.answers.clear()
    unread = _read(client, page_id)
    assert unread["custom_domain"] == HOST
    assert unread["custom_domain_status"] is None


def test_the_list_does_not_check_domains(client: TestClient, world: World) -> None:
    """Listing pages neither looks up DNS nor reports a state."""
    page_id = _attach(client)
    world.dns.names[HOST] = _target(page_id)
    items = client.get("/v1/status-pages", headers=A).json()["items"]

    assert "custom_domain_status" not in items[0]
    assert HOST not in world.store.routes
    assert world.acm.calls == []


def test_attach_and_detach_are_logged(client: TestClient, world: World, caplog: pytest.LogCaptureFixture) -> None:
    """The operator who maintains the certificate can see each domain come and go."""
    _ = world
    with caplog.at_level("INFO", logger="app.domains.statuspages.router"):
        page_id = _attach(client)
        client.delete(f"/v1/status-pages/{page_id}", headers=A)

    assert "status_page_custom_domain_attached" in caplog.messages
    assert "status_page_custom_domain_detached" in caplog.messages


def test_verifying_a_domain_the_page_gave_up_records_nothing(client: TestClient, world: World) -> None:
    """The proof is only recorded against the domain it was made for."""
    _ = world
    page_id = _attach(client)
    repository = status_page_repository(get_settings())
    page = repository.find(ORG_A, page_id)
    assert page is not None

    assert repository.mark_domain_verified(page, "up.acme.com", datetime(2026, 12, 27, tzinfo=UTC)) is None
    stored = repository.find(ORG_A, page_id)
    assert stored is not None
    assert stored.custom_domain_verified_at is None


def test_certificates_are_cached_for_a_minute() -> None:
    """One answer serves every read in a minute, and the next minute asks again."""
    acm = StubAcm(answers={SERVED_ARN: _answer(HOST)})
    now = [0.0]
    reader = AcmCertificates(client=acm, clock=lambda: now[0])
    reader.read(SERVED_ARN)
    now[0] = CERTIFICATE_TTL_S - 1
    reader.read(SERVED_ARN)
    assert acm.calls == [SERVED_ARN]

    now[0] = CERTIFICATE_TTL_S
    reader.read(SERVED_ARN)
    assert acm.calls == [SERVED_ARN, SERVED_ARN]


@pytest.mark.parametrize("answers", [{}, {SERVED_ARN: {}}], ids=["refused", "malformed"])
def test_an_unreadable_certificate_is_unavailable(answers: dict[str, dict[str, Any]]) -> None:
    """A refusal and an answer without a certificate are both unavailable."""
    with pytest.raises(CertificateUnavailableError):
        AcmCertificates(client=StubAcm(answers=answers)).read(SERVED_ARN)


def _resolve_as(monkeypatch: pytest.MonkeyPatch, answer: Callable[[], list[Any]]) -> list[str]:
    """Replace the system resolver.

    Args:
        monkeypatch: Replaces `getaddrinfo`.
        answer: Produces the answer or raises.

    Returns:
        The hostnames looked up, filled as lookups happen.
    """
    asked: list[str] = []

    def lookup(host: str, *_args: object, **_kwargs: object) -> list[Any]:
        """Record the lookup and answer it.

        Args:
            host: The hostname.

        Returns:
            The answer.
        """
        asked.append(host)
        return answer()

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return asked


def test_resolver_returns_the_normalized_canonical_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lookup is absolute, and the answer is lower case without a trailing dot."""
    asked = _resolve_as(monkeypatch, lambda: [(2, 1, 6, "01PAGE.Status.Watchlamp.dev.", ("192.0.2.1", 0))])

    assert SystemResolver().canonical_name(HOST) == TARGET
    assert asked == [f"{HOST}."]


@pytest.mark.parametrize("canonical", ["", HOST])
def test_resolver_returns_the_hostname_without_a_cname(monkeypatch: pytest.MonkeyPatch, canonical: str) -> None:
    """A hostname with only addresses is its own canonical name."""
    _resolve_as(monkeypatch, lambda: [(2, 1, 6, canonical, ("192.0.2.1", 0))])

    assert SystemResolver().canonical_name(HOST) == HOST


def _raise(error: Exception) -> list[Any]:
    """Raise an error from a lookup.

    Args:
        error: The error.

    Returns:
        Never.

    Raises:
        Exception: The error.
    """
    raise error


def test_resolver_tells_a_missing_name_from_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name that does not exist is an answer; a resolver that cannot say is not."""
    _resolve_as(monkeypatch, lambda: _raise(socket.gaierror(socket.EAI_NONAME, "unknown")))
    assert SystemResolver().canonical_name(HOST) is None

    _resolve_as(monkeypatch, lambda: _raise(socket.gaierror(socket.EAI_AGAIN, "try again")))
    with pytest.raises(DnsUnavailableError):
        SystemResolver().canonical_name(HOST)


def test_resolver_gives_up_at_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tenant's stalled name server cannot hold the request."""
    release = threading.Event()

    def stall() -> list[Any]:
        """Wait until released.

        Returns:
            No addresses.
        """
        release.wait(ACM_TIMEOUT_S)
        return []

    _resolve_as(monkeypatch, stall)
    try:
        with pytest.raises(DnsUnavailableError):
            SystemResolver(timeout_s=0.01).canonical_name(HOST)
    finally:
        release.set()


def test_custom_domains_reads_both_certificates_from_settings() -> None:
    """The reporter is built with the certificates Terraform names, sharing one reader."""
    settings = Settings(status_certificate_arn=SERVED_ARN, status_pending_certificate_arn=PENDING_ARN)
    hosts = HostRouter(status_domain=STATUS_DOMAIN, store=InMemoryHostRouteStore())
    first = custom_domains(settings, hosts)

    assert (first.served_arn, first.pending_arn) == (SERVED_ARN, PENDING_ARN)
    assert first.certificates is custom_domains(settings, hosts).certificates
