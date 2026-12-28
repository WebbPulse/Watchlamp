"""Hostname routes for the status host router, and the KeyValueStore that keeps them."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest
from botocore.exceptions import ClientError

from app.domains.statuspages.hosts import (
    HostRouter,
    InMemoryHostRouteStore,
    KeyValueStoreHostRoutes,
    host_router,
    page_hosts,
)
from app.domains.statuspages.models import StatusPage, Theme
from app.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from mypy_boto3_cloudfront_keyvaluestore import CloudFrontKeyValueStoreClient

DOMAIN = "status.watchlamp.dev"
KVS_ARN = "arn:aws:cloudfront::123456789012:key-value-store/0123abcd-0000-0000-0000-000000000000"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _page(
    slug: str = "acme", custom_domain: str | None = None, page_id: str = "page-1", *, verified: bool = True
) -> StatusPage:
    """Build a page.

    Args:
        slug: Its slug.
        custom_domain: Its custom domain, or None.
        page_id: Its id.
        verified: Whether DNS has proven its custom domain.

    Returns:
        The page.
    """
    return StatusPage(
        page_id=page_id,
        org_id="org-1",
        slug=slug,
        title="Acme status",
        components=(),
        theme=Theme(),
        custom_domain=custom_domain,
        custom_domain_verified_at=T0 if custom_domain is not None and verified else None,
        version=1,
        created_at=T0,
        updated_at=T0,
    )


class ConflictError(ClientError):
    """The KeyValueStore's refusal of a stale ETag."""

    def __init__(self) -> None:
        """Build the refusal with the store's error shape."""
        super().__init__({"Error": {"Code": "ConflictException", "Message": "stale"}}, "UpdateKeys")


@dataclass
class _Exceptions:
    """The client's modelled exceptions the store catches."""

    ConflictException: type[ClientError] = ConflictError


@dataclass
class FakeKeyValueStore:
    """Records updates and refuses the first `conflicts` of them as stale.

    Attributes:
        conflicts: How many updates to refuse before accepting.
        updates: Every update the store was asked to make.
        exceptions: The modelled exceptions.
    """

    conflicts: int = 0
    updates: list[dict[str, Any]] = field(default_factory=list)
    exceptions: _Exceptions = field(default_factory=_Exceptions)

    def describe_key_value_store(self, *, KvsARN: str) -> dict[str, str]:  # noqa: N803
        """Return the store's current ETag.

        Args:
            KvsARN: The store.

        Returns:
            The description.
        """
        return {"KvsARN": KvsARN, "ETag": f"etag-{len(self.updates)}"}

    def update_keys(self, **kwargs: Any) -> dict[str, str]:
        """Record an update, refusing it while conflicts remain.

        Args:
            kwargs: The update.

        Returns:
            The new ETag.

        Raises:
            ConflictError: While conflicts remain.
        """
        self.updates.append(kwargs)
        if self.conflicts > 0:
            self.conflicts -= 1
            raise ConflictError
        return {"ETag": "next"}


def _store(fake: FakeKeyValueStore) -> KeyValueStoreHostRoutes:
    """Bind the KeyValueStore routes to a fake client.

    Args:
        fake: The fake client.

    Returns:
        The store.
    """
    return KeyValueStoreHostRoutes(KVS_ARN, client=cast("CloudFrontKeyValueStoreClient", fake))


@dataclass
class FailingStore:
    """A route store whose every write fails as an outage would.

    Attributes:
        code: The error code it fails with.
    """

    code: str = "InternalServerException"

    def apply(self, *, puts: Mapping[str, str], deletes: Collection[str]) -> None:
        """Fail.

        Args:
            puts: Ignored.
            deletes: Ignored.

        Raises:
            ClientError: Always.
        """
        _ = (puts, deletes)
        raise ClientError({"Error": {"Code": self.code, "Message": "down"}}, "UpdateKeys")


def test_page_hosts_cover_slug_and_custom_domain() -> None:
    """A page is served at its slug host and its custom domain."""
    assert page_hosts(_page(custom_domain="status.acme.com"), DOMAIN) == {f"acme.{DOMAIN}", "status.acme.com"}


def test_page_hosts_without_a_status_domain() -> None:
    """With no status domain a page has only its custom domain, and a missing page none."""
    assert page_hosts(_page(custom_domain="status.acme.com"), "") == {"status.acme.com"}
    assert page_hosts(_page(), "") == frozenset()
    assert page_hosts(None, DOMAIN) == frozenset()


def test_sync_routes_moves_and_drops_hosts() -> None:
    """Create routes every host, a change drops the hosts given up, and a delete drops them all."""
    store = InMemoryHostRouteStore()
    router = HostRouter(status_domain=DOMAIN, store=store)
    created = _page(custom_domain="status.acme.com")
    renamed = _page(slug="acme-co")

    router.sync(previous=None, current=created)
    assert store.routes == {f"acme.{DOMAIN}": "page-1", "status.acme.com": "page-1"}

    router.sync(previous=created, current=renamed)
    assert store.routes == {f"acme-co.{DOMAIN}": "page-1"}

    router.sync(previous=renamed, current=None)
    assert store.routes == {}


def test_an_unverified_custom_domain_is_never_routed() -> None:
    """A claimed domain DNS has not proven is left out of every sync."""
    store = InMemoryHostRouteStore()
    claimed = _page(custom_domain="status.acme.com", verified=False)
    HostRouter(status_domain=DOMAIN, store=store).sync(previous=None, current=claimed)

    assert page_hosts(claimed, DOMAIN) == {f"acme.{DOMAIN}"}
    assert store.routes == {f"acme.{DOMAIN}": "page-1"}


@pytest.mark.parametrize("current", [None, _page()], ids=["deleted", "detached"])
def test_giving_up_an_unverified_domain_still_drops_its_route(current: StatusPage | None) -> None:
    """A route a racing verification wrote does not outlive the page's claim on the domain."""
    store = InMemoryHostRouteStore(routes={"status.acme.com": "page-1"})
    previous = _page(custom_domain="status.acme.com", verified=False)
    HostRouter(status_domain=DOMAIN, store=store).sync(previous=previous, current=current)

    assert "status.acme.com" not in store.routes


def test_route_domain_reports_whether_the_route_was_written() -> None:
    """A failed route write is reported, so it is not recorded as verified."""
    store = InMemoryHostRouteStore()

    assert HostRouter(status_domain=DOMAIN, store=store).route_domain("status.acme.com", "page-1")
    assert store.routes == {"status.acme.com": "page-1"}
    assert not HostRouter(status_domain=DOMAIN, store=FailingStore()).route_domain("status.acme.com", "page-1")


@pytest.mark.parametrize(("code", "gone"), [("ResourceNotFoundException", True), ("InternalServerException", False)])
def test_dropping_a_route_that_never_existed_is_done(
    caplog: pytest.LogCaptureFixture, code: str, *, gone: bool
) -> None:
    """A missing key counts as dropped, and any other refusal is logged."""
    router = HostRouter(status_domain=DOMAIN, store=FailingStore(code=code))

    assert router.unroute_domain("status.acme.com") is gone
    assert ("status_host_routes_sync_failed" in caplog.messages) is not gone


def test_sync_with_nothing_to_route_writes_nothing() -> None:
    """With no status domain and no custom domain the store is not touched."""
    fake = FakeKeyValueStore()
    HostRouter(status_domain="", store=_store(fake)).sync(previous=None, current=_page())

    assert fake.updates == []


def test_sync_failure_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    """A store outage after the page write is logged rather than failing the write."""
    HostRouter(status_domain=DOMAIN, store=FailingStore()).sync(previous=None, current=_page())

    assert "status_host_routes_sync_failed" in caplog.messages


@pytest.mark.parametrize(
    ("hostname", "reserved"),
    [(DOMAIN, True), (f"acme.{DOMAIN}", True), ("status.acme.com", False), (f"x{DOMAIN}", False)],
)
def test_reserves_names_under_the_status_domain(hostname: str, *, reserved: bool) -> None:
    """The status domain and every name under it are reserved, and nothing else."""
    assert HostRouter(status_domain=DOMAIN, store=InMemoryHostRouteStore()).reserves(hostname) is reserved


def test_nothing_is_reserved_without_a_status_domain() -> None:
    """With no status domain, no custom domain is reserved."""
    assert not HostRouter(status_domain="", store=InMemoryHostRouteStore()).reserves(DOMAIN)


def test_key_value_store_update_is_conditional_on_the_etag() -> None:
    """Puts and deletes go in one update conditioned on the store's current ETag."""
    fake = FakeKeyValueStore()
    _store(fake).apply(puts={"b.example.com": "p2", "a.example.com": "p1"}, deletes={"old.example.com"})

    assert fake.updates == [
        {
            "KvsARN": KVS_ARN,
            "IfMatch": "etag-0",
            "Puts": [{"Key": "a.example.com", "Value": "p1"}, {"Key": "b.example.com", "Value": "p2"}],
            "Deletes": [{"Key": "old.example.com"}],
        }
    ]


def test_key_value_store_retries_a_stale_etag() -> None:
    """A conflicting writer is retried against the fresh ETag."""
    fake = FakeKeyValueStore(conflicts=1)
    _store(fake).apply(puts={"a.example.com": "p1"}, deletes=())

    assert [update["IfMatch"] for update in fake.updates] == ["etag-0", "etag-1"]


def test_key_value_store_gives_up_after_repeated_conflicts() -> None:
    """A store that keeps changing underneath the update is reported, not retried forever."""
    fake = FakeKeyValueStore(conflicts=5)

    with pytest.raises(ClientError):
        _store(fake).apply(puts={"a.example.com": "p1"}, deletes=())
    assert len(fake.updates) == 3


def test_host_router_uses_memory_until_a_store_is_named() -> None:
    """Without a KeyValueStore ARN, routes are kept in memory."""
    router = host_router(Settings(status_domain=DOMAIN))

    assert router.status_domain == DOMAIN
    assert isinstance(router.store, InMemoryHostRouteStore)


def test_host_router_uses_the_named_store() -> None:
    """With a KeyValueStore ARN, routes go to that store, one per process."""
    settings = Settings(status_domain=DOMAIN, status_hosts_kvs_arn=KVS_ARN)
    first = host_router(settings).store
    second = host_router(settings).store

    assert isinstance(first, KeyValueStoreHostRoutes)
    assert first.kvs_arn == KVS_ARN
    assert first is second
