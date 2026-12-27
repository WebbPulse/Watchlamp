"""An outage opens an incident only once us-east-1 agrees, and a recovery resolves it.

Staging alone serves a target that can be taken down (`app.domains.e2e_target`), so the case
skips everywhere else. As the second isolation test account, which holds no alert sink, it
watches a target of its own on the Free plan's shortest interval, takes the target down, brings
it back, and deletes the monitor and the target afterwards. The resolved incident stays in that
test org, because no route deletes one.

Each of the three states waits for a scheduled check, so the case runs for about nine minutes.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final

import pytest
from webbpulse.e2e.identity import login

from e2e.down_target import (
    CHECK_INTERVAL_S,
    MONITOR_NAME_PREFIX,
    CheckEntry,
    ListedMonitor,
    OpenedIncident,
    TransitionNotSeenError,
    confirmation_failure,
    left_behind,
    wait_until,
)
from e2e.isolation_tenants import (
    NOT_PROVISIONED_REASON,
    PREFIX_VARIABLE,
    TENANT_PARAMETERS,
    SsmReader,
    read_credential,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    import boto3
    from webbpulse.e2e import E2EEnvironment
    from webbpulse.e2e.client import E2EClient

TARGET_ENVIRONMENT: Final = "staging"
"""The one stage that serves the target."""

MONITORS_PATH: Final = "/v1/monitors"
INCIDENTS_PATH: Final = "/v1/incidents"
SINKS_PATH: Final = "/v1/alert-sinks"


@dataclass(frozen=True)
class WatchedTarget:
    """A monitor on a target the case can switch.

    Attributes:
        client: The account's client.
        target_path: The target's path on the API under test.
        monitor_id: The monitor watching it.
    """

    client: E2EClient
    target_path: str
    monitor_id: str

    def switch(self, status: HTTPStatus) -> None:
        """Change what the target answers.

        Args:
            status: 200 for up, 503 for down.
        """
        _switch(self.client, self.target_path, status)

    def results(self) -> list[CheckEntry]:
        """Read the monitor's newest results.

        Returns:
            The results.
        """
        items = _items(self.client, f"{MONITORS_PATH}/{self.monitor_id}/results")
        return [CheckEntry.model_validate(item) for item in items]

    def incident(self) -> OpenedIncident | None:
        """Read the monitor's newest incident.

        Returns:
            The incident, or None when it has none.
        """
        incidents = (OpenedIncident.model_validate(item) for item in _items(self.client, INCIDENTS_PATH))
        return next((incident for incident in incidents if incident.monitor_id == self.monitor_id), None)

    def first_up(self) -> CheckEntry | None:
        """Read the first scheduled check that found the target up.

        Returns:
            The check, or None before there is one.
        """
        return next((entry for entry in self.results() if entry.role == "primary" and entry.outcome == "up"), None)

    def resolved_incident(self) -> OpenedIncident | None:
        """Read the monitor's incident once it is resolved.

        Returns:
            The incident, or None while it is open.
        """
        incident = self.incident()
        return incident if incident is not None and incident.status == "resolved" else None


def _items(client: E2EClient, path: str) -> list[dict[str, Any]]:
    """Read the first page of a list route, failing the case when it refuses.

    Args:
        client: The account's client.
        path: The list route.

    Returns:
        The page's items.
    """
    response = client.get(path)
    if response.status_code != HTTPStatus.OK:
        pytest.fail(f"GET {path} answered {response.status_code}")
    return list(response.json()["items"])


def _switch(client: E2EClient, target_path: str, status: HTTPStatus) -> None:
    """Create a target or change what it answers, failing the case when that is refused.

    Args:
        client: The account's client.
        target_path: The target's path.
        status: What it answers from now on.
    """
    switched = client.put(target_path, json={"status": int(status)})
    if switched.status_code != HTTPStatus.NO_CONTENT:
        pytest.fail(f"PUT of the case's target answered {switched.status_code}")


@pytest.fixture
def quiet_client(e2e_env: E2EEnvironment, anon: E2EClient, boto3_session: boto3.session.Session) -> E2EClient:
    """Sign the second isolation test account in, and refuse to go on if it could alert anyone.

    Args:
        e2e_env: The run's environment.
        anon: The plugin's gated client with no identity.
        boto3_session: The plugin's boto3 session, under the e2e role.

    Returns:
        The account's client.
    """
    if e2e_env.environment != TARGET_ENVIRONMENT:
        pytest.skip(f"Only {TARGET_ENVIRONMENT} serves a target that can be taken down (infra/e2e_target.tf).")
    prefix = os.environ.get(PREFIX_VARIABLE, "").strip().rstrip("/")
    if not prefix:
        pytest.skip(NOT_PROVISIONED_REASON)
    ssm: SsmReader = boto3_session.client("ssm")
    credential = read_credential(ssm, f"{prefix}/{TENANT_PARAMETERS[1]}")
    client = login(anon, credential.email, credential.password.get_secret_value()).client
    sinks = _items(client, SINKS_PATH)
    if sinks:
        pytest.fail(f"The account holds {len(sinks)} alert sink(s), so an incident here could alert someone")
    return client


@pytest.fixture
def watched_target(quiet_client: E2EClient, e2e_env: E2EEnvironment) -> Iterator[WatchedTarget]:
    """Watch a healthy target of this run's own, and delete both afterwards.

    Args:
        quiet_client: The account's client.
        e2e_env: The run's environment.

    Yields:
        The monitor and its target.
    """
    monitors = [ListedMonitor.model_validate(item) for item in _items(quiet_client, MONITORS_PATH)]
    for monitor_id in left_behind(monitors, datetime.now(UTC)):
        quiet_client.delete(f"{MONITORS_PATH}/{monitor_id}")

    target_id = uuid.uuid4().hex
    target_path = f"/e2e/target/{target_id}"
    _switch(quiet_client, target_path, HTTPStatus.OK)
    monitor_path: str | None = None
    try:
        created = quiet_client.post(
            MONITORS_PATH,
            json={
                "name": f"{MONITOR_NAME_PREFIX}{target_id[:8]}",
                "check": {"url": f"{e2e_env.api_base_url.rstrip('/')}{target_path}"},
                "interval_s": CHECK_INTERVAL_S,
                "threshold": 1,
            },
        )
        if created.status_code != HTTPStatus.CREATED:
            pytest.fail(f"POST {MONITORS_PATH} answered {created.status_code}")
        monitor_id = str(created.json()["monitor_id"])
        monitor_path = f"{MONITORS_PATH}/{monitor_id}"
        yield WatchedTarget(client=quiet_client, target_path=target_path, monitor_id=monitor_id)
    finally:
        paths = [path for path in (monitor_path, target_path) if path is not None]
        answers = [quiet_client.delete(path).status_code for path in paths]
        if any(answer != HTTPStatus.NO_CONTENT for answer in answers):
            pytest.fail(f"Deleting the case's monitor and target answered {answers}")


def test_an_incident_opens_on_the_second_regions_word_and_resolves_on_recovery(watched_target: WatchedTarget) -> None:
    """A healthy target opens nothing, a confirmed outage opens one incident, and recovery resolves it."""
    try:
        wait_until(watched_target.first_up, "scheduled check that found the target up")
        if watched_target.incident() is not None:
            pytest.fail("An incident opened while the target was up")

        watched_target.switch(HTTPStatus.SERVICE_UNAVAILABLE)
        opened = wait_until(watched_target.incident, "incident after the target went down")
        failure = confirmation_failure(opened, watched_target.results())
        if failure is not None:
            pytest.fail(failure)

        watched_target.switch(HTTPStatus.OK)
        resolved = wait_until(watched_target.resolved_incident, "resolved incident after the target recovered")
    except TransitionNotSeenError as error:
        pytest.fail(str(error), pytrace=False)

    if resolved.incident_id != opened.incident_id:
        pytest.fail("The outage opened a second incident instead of resolving the first")
