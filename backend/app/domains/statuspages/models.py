"""Status pages: what a tenant defines, and the page it gets back.

A page lists the monitors it shows as components, each optionally in a named group, and is
served at `<slug>.<status-domain>` or, on paid plans, at the tenant's own custom domain.
"""

import re
from typing import Annotated, Final, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.domains.incidents.records import ComponentId

ThemeMode = Literal["light", "dark", "auto"]
CustomDomainState = Literal["pending_dns", "validating", "active", "failed"]
Slug = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{1,61}[a-zA-Z0-9])$"),
]
PageTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ComponentName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
GroupName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
AccentColor = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^#[0-9a-fA-F]{6}$")]

MAX_COMPONENTS: Final = 100
MAX_HOSTNAME: Final = 253
DEFAULT_ACCENT: Final = "#2563eb"
_LABEL: Final = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TLD: Final = re.compile(r"^[a-z][a-z0-9-]*[a-z0-9]$|^xn--[a-z0-9-]+$")


def normalize_hostname(value: str) -> str:
    """Lower-case a hostname, drop a trailing dot and refuse anything not a DNS name.

    Args:
        value: The hostname as written.

    Returns:
        The normalized hostname.

    Raises:
        ValueError: When it is not a fully qualified DNS name of at least two labels.
    """
    host = value.strip().lower().removesuffix(".")
    labels = host.split(".")
    valid = (
        0 < len(host) <= MAX_HOSTNAME
        and len(labels) >= 2  # noqa: PLR2004
        and all(_LABEL.match(label) for label in labels)
        and _TLD.match(labels[-1]) is not None
    )
    if not valid:
        msg = "custom_domain must be a fully qualified hostname such as status.example.com"
        raise ValueError(msg)
    return host


def unique_monitors(components: list["PageComponent"]) -> list["PageComponent"]:
    """Refuse a page that shows one monitor twice.

    Args:
        components: The components as written.

    Returns:
        The components unchanged.

    Raises:
        ValueError: When a monitor appears more than once.
    """
    ids = [component.monitor_id for component in components]
    if len(ids) != len(set(ids)):
        msg = "each monitor may appear on a page once"
        raise ValueError(msg)
    return components


class _Strict(BaseModel):
    """A frozen model that refuses unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class PageComponent(_Strict):
    """One monitor shown on a page.

    Attributes:
        monitor_id: The monitor whose health the component shows.
        name: The public name, which need not match the monitor's.
        group: The group it is listed under, or None for an ungrouped component.
    """

    monitor_id: ComponentId
    name: ComponentName
    group: GroupName | None = None


class Theme(_Strict):
    """How a page looks.

    Attributes:
        mode: Light, dark, or following the visitor's preference.
        accent_color: A `#rrggbb` accent.
    """

    mode: ThemeMode = "auto"
    accent_color: AccentColor = DEFAULT_ACCENT


Components = Annotated[list[PageComponent], Field(max_length=MAX_COMPONENTS)]


class StatusPageCreate(_Strict):
    """A status page a tenant creates.

    Attributes:
        slug: The page's label under the shared status domain.
        title: The public headline.
        components: The monitors it shows, in order.
        theme: How it looks.
        custom_domain: The tenant's own hostname, paid plans only, or None.
    """

    slug: Slug
    title: PageTitle
    components: Components = Field(default_factory=list)
    theme: Theme = Field(default_factory=Theme)
    custom_domain: str | None = None

    @field_validator("components")
    @classmethod
    def _unique(cls, value: list[PageComponent]) -> list[PageComponent]:
        """Refuse a repeated monitor.

        Args:
            value: The components as written.

        Returns:
            The components unchanged.
        """
        return unique_monitors(value)

    @field_validator("custom_domain")
    @classmethod
    def _hostname(cls, value: str | None) -> str | None:
        """Normalize the custom domain.

        Args:
            value: The hostname as written, or None.

        Returns:
            The normalized hostname, or None.
        """
        return None if value is None else normalize_hostname(value)


class StatusPageUpdate(_Strict):
    """A change to a page, made against the version the caller read.

    `custom_domain` set to null removes the domain; left out, it is kept.

    Attributes:
        version: The version the change was based on.
        slug: A new slug, or None to keep it.
        title: A new title, or None to keep it.
        components: A new component list, or None to keep it.
        theme: A new theme, or None to keep it.
        custom_domain: A new hostname, null to remove it, or absent to keep it.
    """

    version: int = Field(ge=1)
    slug: Slug | None = None
    title: PageTitle | None = None
    components: Components | None = None
    theme: Theme | None = None
    custom_domain: str | None = None

    @field_validator("components")
    @classmethod
    def _unique(cls, value: list[PageComponent] | None) -> list[PageComponent] | None:
        """Refuse a repeated monitor.

        Args:
            value: The components as written, or None.

        Returns:
            The components unchanged.
        """
        return None if value is None else unique_monitors(value)

    @field_validator("custom_domain")
    @classmethod
    def _hostname(cls, value: str | None) -> str | None:
        """Normalize the custom domain.

        Args:
            value: The hostname as written, or None.

        Returns:
            The normalized hostname, or None.
        """
        return None if value is None else normalize_hostname(value)

    @property
    def changes_custom_domain(self) -> bool:
        """Report whether the body names `custom_domain` at all, null included.

        Returns:
            True when the caller set or cleared the custom domain.
        """
        return "custom_domain" in self.model_fields_set


class StatusPage(_Strict):
    """A stored status page, as every read returns it.

    Attributes:
        page_id: The page's id, also its key in the CloudFront KeyValueStore.
        org_id: The owning org.
        slug: The page's label under the shared status domain.
        title: The public headline.
        components: The monitors it shows, in order.
        theme: How it looks.
        custom_domain: The tenant's own hostname, or None.
        version: Bumped on every change, for optimistic concurrency.
        created_at: When it was created.
        updated_at: When it last changed.
    """

    page_id: str
    org_id: str
    slug: Slug
    title: PageTitle
    components: tuple[PageComponent, ...]
    theme: Theme
    custom_domain: str | None
    custom_domain_verified_at: AwareDatetime | None = Field(default=None, exclude=True)
    """When DNS first proved the custom domain points at this page and it was routed, or None
    while it is not routed. Kept out of every response and of the API document."""
    version: int = Field(ge=1)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def _unique(self) -> Self:
        """Refuse a stored page that shows one monitor twice.

        Returns:
            The page unchanged.
        """
        unique_monitors(list(self.components))
        return self

    @property
    def monitor_ids(self) -> frozenset[str]:
        """Return the monitors the page shows.

        Returns:
            Their ids.
        """
        return frozenset(component.monitor_id for component in self.components)


class DnsRecord(_Strict):
    """A DNS record a tenant publishes.

    Attributes:
        name: The record's name.
        type: The record's type.
        value: What it points at.
    """

    name: str
    type: Literal["CNAME"]
    value: str


class CustomDomainStatus(_Strict):
    """How far a page's custom domain is from serving it.

    Attributes:
        state: `pending_dns` while the tenant has a record to publish, `validating` while the
            remaining step is Watchlamp's, `active` once it serves the page, and `failed` when
            the certificate authority gave up.
        reason: Why it is not active: `cname_missing`, `cname_mismatch` or
            `validation_record_missing` for `pending_dns`; `certificate_not_requested`,
            `certificate_not_attached` or `route_pending` for `validating`; ACM's own reason
            for `failed`. None when active.
        target: The CNAME that points the domain at this page.
        validation_record: The CNAME that validates its certificate, or None until one has
            been requested.
    """

    state: CustomDomainState
    reason: str | None
    target: DnsRecord
    validation_record: DnsRecord | None


class StatusPageDetail(StatusPage):
    """One status page read on its own, with the state of its custom domain.

    Attributes:
        custom_domain_status: The custom domain's state. None without a custom domain, and
            also when there is one but DNS or the certificate could not be checked.
    """

    custom_domain_status: CustomDomainStatus | None

    @classmethod
    def of(cls, page: StatusPage, custom_domain_status: CustomDomainStatus | None) -> Self:
        """Add the state of its custom domain to a page.

        Args:
            page: The page.
            custom_domain_status: The state, or None.

        Returns:
            The page with the state.
        """
        return cls.model_validate({**dict(page), "custom_domain_status": custom_domain_status})
