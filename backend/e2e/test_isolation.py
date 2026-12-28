"""Cross-tenant isolation against the deployed API, as two dedicated test accounts.

Each account signs in through the stage's identity issuer and reads what it holds through
its own token. The other account then sends every tenant read route with those ids and must
be refused, and must get back none of them. Each token must also pass the gateway's
authorizer and reach the API, where no token and a tampered one must not. The run changes
nothing, because the stages are read-only for e2e: the action routes are only sent requests
without a valid token, a body or a real id. The unit suite's `tests/test_isolation.py`
probes the write routes against the same code. Until
`E2E_ISOLATION_ENFORCE` is set, a broken probe is reported as an expected failure rather
than failing the run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from webbpulse.e2e.identity import login
from webbpulse.e2e.isolation import Tenant, run_isolation

from e2e.gateway_tokens import UNKNOWN_API_KEY, key_check_failure, reach_failure, refusal_failures, tampered
from e2e.isolation_tenants import (
    GUARDED_ROUTES,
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
        access_token: The token the sign-in issued, never printed.
    """

    org: Org
    client: E2EClient
    access_token: str = field(repr=False)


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
        org = tenant_org(session.claims, parameter)
        accounts.append(ProbeAccount(org=org, client=session.client, access_token=session.access_token))
    if accounts[0].org.org_id == accounts[1].org.org_id:
        pytest.fail("Both isolation test accounts are bound to the same org; bind each to its own (UPTM-90).")
    return tuple(accounts)


def test_a_valid_token_reaches_the_api(probe_accounts: tuple[ProbeAccount, ...]) -> None:
    """Every tenant list route lets each account's own token through the authorizer to the API."""
    failures = [
        failure
        for account in probe_accounts
        for kind in RESOURCE_KINDS
        if (failure := reach_failure(account.client.get(kind.list_path), f"GET {kind.list_path}"))
    ]

    if failures:
        pytest.fail("\n".join(failures))


def test_a_missing_or_tampered_token_never_reaches_the_api(
    anon: E2EClient, probe_accounts: tuple[ProbeAccount, ...]
) -> None:
    """Every tenant list, item and action route refuses no token, and a real token whose signature was altered."""
    forged = anon.with_token(tampered(probe_accounts[0].access_token))
    failures = [
        failure
        for label, client in (("no token", anon), ("a tampered token", forged))
        for failure in refusal_failures(client, GUARDED_ROUTES, label)
    ]

    if failures:
        pytest.fail("\n".join(failures))


@pytest.mark.usefixtures("probe_accounts")
def test_the_gateway_leaves_an_api_key_for_the_api_to_judge(anon: E2EClient) -> None:
    """A key no org holds reaches the API on a route that takes keys, and is refused there."""
    failure = key_check_failure(anon.with_token(UNKNOWN_API_KEY).get("/v1/monitors"), "GET /v1/monitors")

    if failure:
        pytest.fail(failure)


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
