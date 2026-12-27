"""The user, monitor and monitor-counter rows each deployed isolation account needs.

The fixture `infra/templates/e2e_isolation.json` fixes each account's user, org and monitor
ids. Terraform reads it to write each account's sign-in into SSM; `e2e.seed_isolation` reads
it to write these rows, which Terraform cannot manage because the plan role may not read
table items.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

FIXTURE_PATH: Final = Path(__file__).resolve().parents[2] / "infra" / "templates" / "e2e_isolation.json"
"""The fixture Terraform and the seeder share."""

RowKind = Literal["user", "monitor", "monitor-counter"]

RowValue = str | int | bool

USER_ATTRIBUTES: Final = (
    "id",
    "email",
    "email_lower",
    "display_name",
    "email_verified",
    "disabled",
    "is_admin",
    "e2e_user",
    "created_at",
    "org_id",
)
"""Every attribute of an account's user row, which the seeder's grant is limited to."""

MONITOR_ATTRIBUTES: Final = (
    "PK",
    "SK",
    "monitor_id",
    "org_id",
    "name",
    "type",
    "interval_s",
    "threshold",
    "state",
    "consecutive_failures",
    "paused",
    "version",
    "created_at",
    "updated_at",
    "check_json",
    "monitor_count",
)
"""Every attribute of an account's monitor and monitor-counter rows, which the grant is limited to."""


@dataclass(frozen=True)
class IsolationTenant:
    """One isolation account's fixed ids.

    Attributes:
        name: The account's key, `tenant-a` or `tenant-b`.
        user_id: The account's user id.
        org_id: The org the account is bound to.
        monitor_id: The id of the account's paused monitor.
    """

    name: str
    user_id: str
    org_id: str
    monitor_id: str


@dataclass(frozen=True)
class IsolationFixture:
    """The shared fixture.

    Attributes:
        created_at: The timestamp every row carries.
        check_json: The monitor's check configuration, as the repository stores it.
        tenants: Each account by name.
    """

    created_at: str
    check_json: str
    tenants: Mapping[str, IsolationTenant]


def load_fixture(path: Path = FIXTURE_PATH) -> IsolationFixture:
    """Read the shared fixture.

    Args:
        path: The fixture file.

    Returns:
        The fixture.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    tenants = {
        name: IsolationTenant(
            name=name,
            user_id=str(tenant["user_id"]),
            org_id=str(tenant["org_id"]),
            monitor_id=str(tenant["monitor_id"]),
        )
        for name, tenant in raw["tenants"].items()
    }
    return IsolationFixture(created_at=str(raw["created_at"]), check_json=str(raw["check_json"]), tenants=tenants)


def user_item(fixture: IsolationFixture, tenant: IsolationTenant, email: str) -> dict[str, RowValue]:
    """Build an account's user row.

    Args:
        fixture: The shared fixture.
        tenant: The account.
        email: The account's email, as its SSM sign-in names it.

    Returns:
        The item, keyed by `id`.
    """
    return {
        "id": tenant.user_id,
        "email": email,
        "email_lower": email,
        "display_name": f"Watchlamp isolation {tenant.name}",
        "email_verified": True,
        "disabled": False,
        "is_admin": False,
        "e2e_user": False,
        "created_at": fixture.created_at,
        "org_id": tenant.org_id,
    }


def monitor_item(fixture: IsolationFixture, tenant: IsolationTenant) -> dict[str, RowValue]:
    """Build an account's paused monitor row, as the monitor repository writes one.

    Args:
        fixture: The shared fixture.
        tenant: The account.

    Returns:
        The item, keyed by `PK` and `SK`.
    """
    return {
        "PK": org_partition(tenant),
        "SK": f"MON#{tenant.monitor_id}",
        "monitor_id": tenant.monitor_id,
        "org_id": tenant.org_id,
        "name": f"Isolation probe {tenant.name}",
        "type": "http",
        "interval_s": 300,
        "threshold": 2,
        "state": "paused",
        "consecutive_failures": 0,
        "paused": True,
        "version": 1,
        "created_at": fixture.created_at,
        "updated_at": fixture.created_at,
        "check_json": fixture.check_json,
    }


def monitor_counter_item(tenant: IsolationTenant) -> dict[str, RowValue]:
    """Build the row counting an account's one monitor.

    Args:
        tenant: The account.

    Returns:
        The item, keyed by `PK` and `SK`.
    """
    return {"PK": org_partition(tenant), "SK": "COUNTER#MON", "monitor_count": 1}


def org_partition(tenant: IsolationTenant) -> str:
    """Return the main table partition key of an account's org.

    Args:
        tenant: The account.

    Returns:
        The partition key.
    """
    return f"ORG#{tenant.org_id}"
