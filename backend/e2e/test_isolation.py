"""Cross-tenant isolation against the deployed API, as two dedicated test accounts.

Each account signs in through the stage's identity issuer and reads what it holds through
its own token. The other account then sends every tenant read route with those ids and must
be refused, and must get back none of them. The run only reads, because the stages are
read-only for e2e. The unit suite's `tests/test_isolation.py` probes the write routes against
the same code. Until `E2E_ISOLATION_ENFORCE` is set, a broken probe is reported as an expected
failure rather than failing the run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from webbpulse.e2e.identity import login
from webbpulse.e2e.isolation import Tenant, run_isolation

from e2e.isolation_tenants import (
    NOT_PROVISIONED_REASON,
    PREFIX_VARIABLE,
    RESOURCE_KINDS,
    TENANT_PARAMETERS,
    HeldResources,
    SsmReader,
    enforced,
    held_resources,
    isolation_cases,
    isolation_failure,
    read_credential,
    tenant_org,
)

if TYPE_CHECKING:
    import boto3
    from webbpulse.e2e.client import E2EClient
    from webbpulse.tenancy.core import Org


@dataclass(frozen=True)
class ProbeAccount:
    """One signed-in test account and the read-only client that acts as it.

    Attributes:
        org: The account's org, as the isolation kit's org.
        client: Sends requests with the account's token and refuses every write.
    """

    org: Org
    client: E2EClient


def ssm_prefix() -> str:
    """Return the SSM path of the test accounts' credentials, or skip when there is none.

    Returns:
        The prefix, without a trailing slash.
    """
    prefix = os.environ.get(PREFIX_VARIABLE, "").strip().rstrip("/")
    if not prefix:
        pytest.skip(NOT_PROVISIONED_REASON)
    return prefix


def read_held(account: ProbeAccount) -> HeldResources:
    """Read what an account holds through its own token.

    Args:
        account: The account.

    Returns:
        Its ids per resource kind.
    """
    listings: dict[str, object] = {}
    for kind in RESOURCE_KINDS:
        response = account.client.get(kind.list_path)
        if response.status_code != HTTPStatus.OK:
            pytest.fail(f"GET {kind.list_path} answered {response.status_code} for its own account")
        listings[kind.list_path] = response.json()
    return held_resources(listings)


@pytest.fixture(scope="module")
def probe_accounts(anon: E2EClient, boto3_session: boto3.session.Session) -> tuple[ProbeAccount, ...]:
    """Sign both test accounts in, each with a read-only client.

    Args:
        anon: The plugin's gated client with no identity.
        boto3_session: The plugin's boto3 session, under the e2e role.

    Returns:
        The accounts.
    """
    prefix = ssm_prefix()
    ssm: SsmReader = boto3_session.client("ssm")
    accounts: list[ProbeAccount] = []
    for parameter in TENANT_PARAMETERS:
        credential = read_credential(ssm, f"{prefix}/{parameter}")
        session = login(anon, credential.email, credential.password.get_secret_value(), read_only=True)
        accounts.append(ProbeAccount(org=tenant_org(session.claims, parameter), client=session.client))
    if accounts[0].org.org_id == accounts[1].org.org_id:
        pytest.fail("Both isolation test accounts are bound to the same org; bind each to its own (UPTM-90).")
    return tuple(accounts)


def test_accounts_read_nothing_of_each_other(probe_accounts: tuple[ProbeAccount, ...]) -> None:
    """Every tenant read route refuses the other account's ids and names none of them."""
    held = {account.org.org_id: read_held(account) for account in probe_accounts}
    tenants = [
        Tenant(org=account.org, owner_user_id=f"isolation:{account.org.org_id}", requester=account.client)
        for account in probe_accounts
    ]

    failure = isolation_failure(run_isolation(isolation_cases(held), tenants))

    if failure is None:
        return
    if enforced(os.environ):
        pytest.fail(failure)
    pytest.xfail(f"Report-only (UPTM-90): {failure}")
