"""The hostname to page id routes the status host router CloudFront Function reads.

Every page is reachable at `<slug>.<status domain>` and, when it has one, at its custom
domain. Each of those hostnames is a key in a CloudFront KeyValueStore whose value is the
page id, and the function rewrites `/status.json` to `/pages/<page_id>/status.json` from it.
The table's `SLUG#` and `HOST#` claims stay the source of truth: the routes follow each
write, and a route that fails to follow is logged rather than failing the tenant's write.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Final, Protocol

from botocore.exceptions import BotoCoreError, ClientError

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from mypy_boto3_cloudfront_keyvaluestore import CloudFrontKeyValueStoreClient

    from app.domains.statuspages.models import StatusPage
    from app.settings import Settings

_log: Final = logging.getLogger(__name__)

KVS_REGION: Final = "us-east-1"
MAX_ATTEMPTS: Final = 3


def page_hosts(page: StatusPage | None, status_domain: str) -> frozenset[str]:
    """Return every hostname a page is served at.

    Args:
        page: The page, or None for a page that no longer exists.
        status_domain: The shared status domain, or empty where none is served.

    Returns:
        The slug host under the status domain, when there is one, and the custom domain.
    """
    if page is None:
        return frozenset()
    hosts: set[str] = set()
    if status_domain:
        hosts.add(f"{page.slug}.{status_domain}")
    if page.custom_domain is not None:
        hosts.add(page.custom_domain)
    return frozenset(hosts)


class HostRouteStore(Protocol):
    """Where hostname to page id routes are kept."""

    def apply(self, *, puts: Mapping[str, str], deletes: Collection[str]) -> None:
        """Write and remove routes in one change.

        Args:
            puts: The page id each hostname now routes to.
            deletes: Hostnames that no longer route anywhere.
        """
        ...


@dataclass(slots=True)
class InMemoryHostRouteStore:
    """Keeps routes in memory, for tests and local runs.

    Attributes:
        routes: The page id each hostname routes to.
    """

    routes: dict[str, str] = field(default_factory=dict)

    def apply(self, *, puts: Mapping[str, str], deletes: Collection[str]) -> None:
        """Write and remove routes.

        Args:
            puts: The page id each hostname now routes to.
            deletes: Hostnames that no longer route anywhere.
        """
        for host in deletes:
            self.routes.pop(host, None)
        self.routes.update(puts)


class KeyValueStoreHostRoutes:
    """Keeps routes in the CloudFront KeyValueStore the status host router reads."""

    def __init__(self, kvs_arn: str, client: CloudFrontKeyValueStoreClient | None = None) -> None:
        """Bind the store.

        Args:
            kvs_arn: The KeyValueStore's ARN.
            client: A KeyValueStore client, or None to create one on first write.
        """
        self.kvs_arn = kvs_arn
        self._client = client
        self._lock = threading.Lock()

    def _kvs(self) -> CloudFrontKeyValueStoreClient:
        """Return the injected client, or a default one created on first use.

        Returns:
            The client.
        """
        with self._lock:
            if self._client is None:
                import boto3  # noqa: PLC0415

                client: CloudFrontKeyValueStoreClient = boto3.client("cloudfront-keyvaluestore", region_name=KVS_REGION)
                self._client = client
            return self._client

    def apply(self, *, puts: Mapping[str, str], deletes: Collection[str]) -> None:
        """Write and remove routes in one conditional update, retrying a lost race.

        Args:
            puts: The page id each hostname now routes to.
            deletes: Hostnames that no longer route anywhere.

        Raises:
            ClientError: When the store refuses the update, or keeps changing underneath it.
        """
        client = self._kvs()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            etag = client.describe_key_value_store(KvsARN=self.kvs_arn)["ETag"]
            try:
                client.update_keys(
                    KvsARN=self.kvs_arn,
                    IfMatch=etag,
                    Puts=[{"Key": host, "Value": page_id} for host, page_id in sorted(puts.items())],
                    Deletes=[{"Key": host} for host in sorted(deletes)],
                )
            except client.exceptions.ConflictException:
                if attempt == MAX_ATTEMPTS:
                    raise
            else:
                return


@dataclass(frozen=True, slots=True)
class HostRouter:
    """Keeps a page's routes in step with the hostnames it is served at.

    Attributes:
        status_domain: The shared status domain, or empty where none is served.
        store: Where the routes are kept.
    """

    status_domain: str
    store: HostRouteStore

    def sync(self, *, previous: StatusPage | None, current: StatusPage | None) -> None:
        """Route every hostname of the current page to it and drop the ones it gave up.

        A failure is logged rather than raised: the page write it follows has already landed.

        Args:
            previous: The page before the write, or None when it was just created.
            current: The page after the write, or None when it was deleted.
        """
        kept = page_hosts(current, self.status_domain)
        dropped = page_hosts(previous, self.status_domain) - kept
        puts = dict.fromkeys(kept, current.page_id) if current is not None else {}
        if not puts and not dropped:
            return
        try:
            self.store.apply(puts=puts, deletes=dropped)
        except (BotoCoreError, ClientError):
            page = current or previous
            _log.exception(
                "status_host_routes_sync_failed",
                extra={"page_id": page.page_id if page else None, "puts": sorted(puts), "deletes": sorted(dropped)},
            )

    def reserves(self, hostname: str) -> bool:
        """Report whether a custom domain falls inside the shared status domain.

        Args:
            hostname: The normalized custom domain.

        Returns:
            True when the wildcard already covers it, so no tenant may claim it.
        """
        if not self.status_domain:
            return False
        return hostname == self.status_domain or hostname.endswith(f".{self.status_domain}")


@lru_cache(maxsize=4)
def _key_value_store(kvs_arn: str) -> KeyValueStoreHostRoutes:
    """Return one process-wide store per KeyValueStore, so its client is reused.

    Args:
        kvs_arn: The KeyValueStore's ARN.

    Returns:
        The store.
    """
    return KeyValueStoreHostRoutes(kvs_arn)


def host_router(settings: Settings) -> HostRouter:
    """Build the host router for the process settings.

    Args:
        settings: The settings.

    Returns:
        A router over the KeyValueStore when one is named, otherwise over memory.
    """
    store: HostRouteStore = (
        _key_value_store(settings.status_hosts_kvs_arn) if settings.status_hosts_kvs_arn else InMemoryHostRouteStore()
    )
    return HostRouter(status_domain=settings.status_domain, store=store)
