"""Org-keyed storage for status pages on the single table, with the host claims that route them.

Each page is `ORG#<org>` / `PAGE#<id>`. Beside it, the table holds one claim per name the
page is served at: `SLUG#<slug>` for its label under the shared status domain and
`HOST#<hostname>` for its custom domain. A claim is written in the same transaction as the
page under a not-exists condition, so no two pages, in any org, can hold the same slug or
domain, and each claim answers which page a host serves with a single read.

Every page is also listed in the directory partition, `STATUSPAGES` / `<org>#<page>`, written
and removed in the same transactions, so the nightly re-render reads every page across every
org with one query instead of a table scan.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from boto3.dynamodb.conditions import Attr, Key
from webbpulse.dynamodb import ConditionFailed, Repository, TransactionCanceled
from webbpulse.listing import count_within_budget

from app.db import TABLE
from app.domains.statuspages.models import StatusPage

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from webbpulse.listing import ListTotal

    from app.settings import Settings

PAGE_PREFIX: Final = "PAGE#"
SLUG_PREFIX: Final = "SLUG#"
HOST_PREFIX: Final = "HOST#"
CLAIM_SK: Final = "CLAIM"
DIRECTORY_PK: Final = "STATUSPAGES"
COMPONENTS_ATTRIBUTE: Final = "components_json"
THEME_ATTRIBUTE: Final = "theme_json"
VERIFIED_ATTRIBUTE: Final = "custom_domain_verified_at"
INTEGER_ATTRIBUTES: Final = ("version",)
"""Numeric attributes DynamoDB hands back as `Decimal`, read back as integers."""

FailureKind = Literal["page", "slug", "domain"]


class StatusPageConflictError(Exception):
    """A write lost a race: the page changed, vanished or already exists."""


class SlugTakenError(Exception):
    """Another page already holds the slug."""


class DomainTakenError(Exception):
    """Another page already holds the custom domain."""


@dataclass(frozen=True, slots=True)
class HostClaim:
    """The page a slug or custom domain routes to.

    Attributes:
        org_id: The org that owns the page.
        page_id: The page.
    """

    org_id: str
    page_id: str


def org_pk(org_id: str) -> str:
    """Return the partition key holding one org's items.

    Args:
        org_id: The org.

    Returns:
        The partition key.
    """
    return f"ORG#{org_id}"


def page_key(org_id: str, page_id: str) -> dict[str, str]:
    """Return the primary key of one page.

    Args:
        org_id: The org that owns it.
        page_id: The page.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": org_pk(org_id), "SK": f"{PAGE_PREFIX}{page_id}"}


def slug_key(slug: str) -> dict[str, str]:
    """Return the key of the claim on a slug.

    Args:
        slug: The slug.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": f"{SLUG_PREFIX}{slug}", "SK": CLAIM_SK}


def host_key(hostname: str) -> dict[str, str]:
    """Return the key of the claim on a custom domain.

    Args:
        hostname: The normalized hostname.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": f"{HOST_PREFIX}{hostname}", "SK": CLAIM_SK}


def directory_key(org_id: str, page_id: str) -> dict[str, str]:
    """Return the key of a page's entry in the directory of every page.

    Args:
        org_id: The org that owns it.
        page_id: The page.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": DIRECTORY_PK, "SK": f"{org_id}#{page_id}"}


def _to_item(page: StatusPage) -> dict[str, Any]:
    """Render a page as a table item.

    Components and theme are stored as JSON so they read back with their exact shape.

    Args:
        page: The page.

    Returns:
        The item, keyed under the page's org.
    """
    item: dict[str, Any] = page.model_dump(mode="json", exclude={"components", "theme", "custom_domain"})
    item.update(page_key(page.org_id, page.page_id))
    item[COMPONENTS_ATTRIBUTE] = json.dumps([component.model_dump(mode="json") for component in page.components])
    item[THEME_ATTRIBUTE] = page.theme.model_dump_json()
    if page.custom_domain is not None:
        item["custom_domain"] = page.custom_domain
    if page.custom_domain_verified_at is not None:
        item[VERIFIED_ATTRIBUTE] = page.custom_domain_verified_at.isoformat()
    return item


def _from_item(item: Mapping[str, Any]) -> StatusPage:
    """Read a page back from a table item.

    Args:
        item: The stored item.

    Returns:
        The page.
    """
    fields = {name: value for name, value in item.items() if name in StatusPage.model_fields}
    for name in INTEGER_ATTRIBUTES:
        fields[name] = int(item[name])
    fields.setdefault("custom_domain", None)
    fields["components"] = json.loads(str(item[COMPONENTS_ATTRIBUTE]))
    fields["theme"] = json.loads(str(item[THEME_ATTRIBUTE]))
    return StatusPage.model_validate(fields)


def _claim_item(key: Mapping[str, str], page: StatusPage) -> dict[str, Any]:
    """Build the claim item that routes a name to a page.

    Args:
        key: The claim's key.
        page: The page it routes to.

    Returns:
        The item.
    """
    return {**key, "org_id": page.org_id, "page_id": page.page_id}


class StatusPageRepository(Repository):
    """Status pages and their slug and domain claims, on the single table."""

    logical_name = TABLE

    def find(self, org_id: str, page_id: str) -> StatusPage | None:
        """Read one of the org's pages.

        Args:
            org_id: The org.
            page_id: The page.

        Returns:
            The page, or None when the org holds no page by that id.
        """
        item = self.get(page_key(org_id, page_id), consistent=True)
        return _from_item(item) if item is not None else None

    def list_page(
        self, org_id: str, *, limit: int, start_key: dict[str, Any] | None
    ) -> tuple[list[StatusPage], dict[str, Any] | None]:
        """Read one page of the org's status pages, oldest first.

        Args:
            org_id: The org.
            limit: The most pages to return.
            start_key: Where the previous page stopped, or None for the first page.

        Returns:
            The pages and the key to resume after, None when there are no more.
        """
        result = self.query(
            Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(PAGE_PREFIX),
            limit=limit,
            start_key=start_key,
        )
        return [_from_item(item) for item in result.items], result.last_evaluated_key

    def total(self, org_id: str) -> ListTotal:
        """Count the org's status pages, within the shared page budget.

        A bounded `Select=COUNT` query on the list's own key condition, so it is exact for
        any list the budget reaches the end of and a lower bound past it.

        Args:
            org_id: The org.

        Returns:
            The count, exact when every page was read and a lower bound otherwise.
        """
        return count_within_budget(self.count_pages(Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(PAGE_PREFIX)))

    def all_for(self, org_id: str) -> list[StatusPage]:
        """Read every one of the org's status pages, oldest first.

        Args:
            org_id: The org.

        Returns:
            The pages.
        """
        pages = self.query_pages(Key("PK").eq(org_pk(org_id)) & Key("SK").begins_with(PAGE_PREFIX))
        items = self.iter_all(pages, reason="completeness-check")
        return [_from_item(item) for item in items]

    def directory(self) -> list[HostClaim]:
        """List every page in every org.

        Returns:
            Each page's org and id.
        """
        return [
            HostClaim(org_id=str(item["org_id"]), page_id=str(item["page_id"]))
            for item in self.iter_all(self.query_pages(Key("PK").eq(DIRECTORY_PK)), reason="bulk-edit")
        ]

    def claim_for_slug(self, slug: str) -> HostClaim | None:
        """Return the page a slug routes to.

        Args:
            slug: The slug.

        Returns:
            The claim, or None when no page holds the slug.
        """
        return self._claim(slug_key(slug))

    def claim_for_domain(self, hostname: str) -> HostClaim | None:
        """Return the page a custom domain routes to.

        Args:
            hostname: The normalized hostname.

        Returns:
            The claim, or None when no page holds the domain.
        """
        return self._claim(host_key(hostname))

    def _claim(self, key: Mapping[str, str]) -> HostClaim | None:
        """Read one claim.

        Args:
            key: The claim's key.

        Returns:
            The claim, or None when absent.
        """
        item = self.get(key, consistent=True)
        if item is None:
            return None
        return HostClaim(org_id=str(item["org_id"]), page_id=str(item["page_id"]))

    def create(self, page: StatusPage) -> None:
        """Store a new page and claim its slug and custom domain.

        Args:
            page: The page.

        Raises:
            StatusPageConflictError: When a page with that id already exists.
            SlugTakenError: When another page holds the slug.
            DomainTakenError: When another page holds the custom domain.
        """
        absent = Attr("PK").not_exists()
        actions = [self.put_action(_to_item(page), condition=absent)]
        kinds: list[FailureKind] = ["page"]
        actions.append(self.put_action(_claim_item(slug_key(page.slug), page), condition=absent))
        kinds.append("slug")
        if page.custom_domain is not None:
            actions.append(self.put_action(_claim_item(host_key(page.custom_domain), page), condition=absent))
            kinds.append("domain")
        actions.append(self.put_action(_claim_item(directory_key(page.org_id, page.page_id), page)))
        kinds.append("page")
        self._transact(actions, kinds)

    def replace(self, page: StatusPage, *, previous: StatusPage) -> None:
        """Overwrite a page at the version the caller read, moving any claim that changed.

        Args:
            page: The page's new state, carrying its next version.
            previous: The page as the caller read it.

        Raises:
            StatusPageConflictError: When the stored version differs or the page is gone.
            SlugTakenError: When another page holds the new slug.
            DomainTakenError: When another page holds the new custom domain.
        """
        absent = Attr("PK").not_exists()
        owned = Attr("page_id").eq(page.page_id)
        actions = [self.put_action(_to_item(page), condition=Attr("version").eq(previous.version))]
        kinds: list[FailureKind] = ["page"]
        if page.slug != previous.slug:
            actions.append(self.delete_action(slug_key(previous.slug), condition=owned))
            kinds.append("page")
            actions.append(self.put_action(_claim_item(slug_key(page.slug), page), condition=absent))
            kinds.append("slug")
        if page.custom_domain != previous.custom_domain:
            if previous.custom_domain is not None:
                actions.append(self.delete_action(host_key(previous.custom_domain), condition=owned))
                kinds.append("page")
            if page.custom_domain is not None:
                actions.append(self.put_action(_claim_item(host_key(page.custom_domain), page), condition=absent))
                kinds.append("domain")
        self._transact(actions, kinds)

    def mark_domain_verified(self, page: StatusPage, hostname: str, verified_at: datetime) -> StatusPage | None:
        """Record that DNS proved a page's custom domain, provided the page still holds it.

        The version is left alone: nothing the tenant wrote has changed.

        Args:
            page: The page.
            hostname: The domain that was proven.
            verified_at: When.

        Returns:
            The page as stored, or None when it is gone or no longer holds the domain.
        """
        try:
            item = self.set_attributes(
                page_key(page.org_id, page.page_id),
                {VERIFIED_ATTRIBUTE: verified_at.isoformat()},
                condition=Attr("custom_domain").eq(hostname),
            )
        except ConditionFailed:
            return None
        return _from_item(item) if item is not None else None

    def remove(self, page: StatusPage) -> None:
        """Delete a page and release its claims.

        Args:
            page: The page as the caller read it.

        Raises:
            StatusPageConflictError: When the page changed or vanished since it was read.
        """
        owned = Attr("page_id").eq(page.page_id)
        actions = [
            self.delete_action(page_key(page.org_id, page.page_id), condition=Attr("version").eq(page.version)),
            self.delete_action(slug_key(page.slug), condition=owned),
            self.delete_action(directory_key(page.org_id, page.page_id)),
        ]
        if page.custom_domain is not None:
            actions.append(self.delete_action(host_key(page.custom_domain), condition=owned))
        self._transact(actions, ["page"] * len(actions))

    def _transact(self, actions: list[dict[str, Any]], kinds: list[FailureKind]) -> None:
        """Run a transaction, naming the claim or page whose condition failed.

        Args:
            actions: The transaction's actions.
            kinds: What a failed condition on each action means, in the same order.

        Raises:
            StatusPageConflictError: When a page or owned-claim condition failed.
            SlugTakenError: When a slug claim already existed.
            DomainTakenError: When a domain claim already existed.
        """
        try:
            self.transact_write(actions)
        except TransactionCanceled as error:
            failed = [
                kind
                for kind, reason in zip(kinds, error.reasons, strict=False)
                if reason.get("Code") == "ConditionalCheckFailed"
            ]
            if not failed:
                raise
            if "page" in failed:
                raise StatusPageConflictError from error
            if "slug" in failed:
                raise SlugTakenError from error
            raise DomainTakenError from error


def status_page_repository(settings: Settings) -> StatusPageRepository:
    """Return the status page repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return StatusPageRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
