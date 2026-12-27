"""The switchable e2e target answers on staging alone, and only its own org can flip it."""

from __future__ import annotations

from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import pytest
from fastapi.testclient import TestClient

from app.domains.e2e_target.repository import TARGET_LIFETIME, utc_now
from app.lazy_domains import build_lazy_app
from app.settings import get_settings
from app.wiring import DOMAINS, build_app
from tests.domains.monitors.conftest import ORG_A, ORG_B, auth_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from fastapi import FastAPI
    from mypy_boto3_dynamodb.service_resource import Table
    from webbpulse import composition

    from app.settings import Settings

TARGET: Final = "/e2e/target/0123456789abcdef0123456789abcdef"
NOW: Final = datetime(2026, 12, 27, 12, tzinfo=UTC)
UP: Final = {"status": 200}
DOWN: Final = {"status": 503}


def _build_full_app(domains: Sequence[composition.Domain], settings: Settings) -> FastAPI:
    """Build the application a workstation serves.

    Args:
        domains: The domains to serve.
        settings: The settings to build with.

    Returns:
        The application.
    """
    return build_app(domains, settings=settings)


def _app(environment: str, build: Callable[[Sequence[composition.Domain], Settings], FastAPI]) -> FastAPI:
    """Build the API as one environment serves it, without the identity issuer's KMS settings.

    Args:
        environment: The environment name Terraform sets.
        build: The factory, eager or lazy.

    Returns:
        The application.
    """
    domains = [domain for name, domain in DOMAINS.items() if name != "identity"]
    return build(domains, get_settings().model_copy(update={"environment": environment}))


@pytest.fixture
def staging_app(table: Table) -> FastAPI:
    """Build the API as staging's function serves it, over a mocked table.

    Args:
        table: The mocked single table.

    Returns:
        The application.
    """
    _ = table
    return _app("staging", build_lazy_app)


@pytest.fixture
def staging_client(staging_app: FastAPI) -> Iterator[TestClient]:
    """Serve the staging application.

    Args:
        staging_app: The application.

    Yields:
        The client.
    """
    with TestClient(staging_app) as client:
        yield client


@pytest.mark.parametrize("build", [_build_full_app, build_lazy_app])
@pytest.mark.parametrize("environment", ["production", "test", "local"])
def test_the_target_does_not_exist_outside_staging(
    table: Table, environment: str, build: Callable[[Sequence[composition.Domain], Settings], FastAPI]
) -> None:
    with TestClient(_app(environment, build)) as client:
        answers = [
            client.put(TARGET, json=UP, headers=auth_headers(ORG_A)),
            client.get(TARGET),
            client.delete(TARGET, headers=auth_headers(ORG_A)),
        ]

    assert [answer.status_code for answer in answers] == [HTTPStatus.NOT_FOUND] * 3
    assert all("E2E_TARGET_NOT_FOUND" not in answer.text for answer in answers)
    assert table.scan()["Items"] == []


def test_the_target_answers_what_it_was_last_switched_to(staging_client: TestClient) -> None:
    answers: list[int] = []
    for body in (UP, DOWN, UP):
        switched = staging_client.put(TARGET, json=body, headers=auth_headers(ORG_A))
        assert switched.status_code == HTTPStatus.NO_CONTENT
        answers.append(staging_client.get(TARGET).status_code)

    assert answers == [200, 503, 200]


def test_the_answer_carries_no_body_and_is_never_cached(staging_client: TestClient) -> None:
    staging_client.put(TARGET, json=DOWN, headers=auth_headers(ORG_A))

    answer = staging_client.get(TARGET)

    assert answer.content == b""
    assert answer.headers["cache-control"] == "no-store"


def test_an_unknown_target_answers_404(staging_client: TestClient) -> None:
    assert staging_client.get(TARGET).status_code == HTTPStatus.NOT_FOUND


def test_an_expired_target_answers_404_before_dynamodb_deletes_it(
    staging_app: FastAPI, staging_client: TestClient
) -> None:
    staging_client.get(TARGET)
    staging_app.dependency_overrides[utc_now] = lambda: NOW
    staging_client.put(TARGET, json=UP, headers=auth_headers(ORG_A))
    assert staging_client.get(TARGET).status_code == HTTPStatus.OK

    staging_app.dependency_overrides[utc_now] = lambda: NOW + TARGET_LIFETIME

    assert staging_client.get(TARGET).status_code == HTTPStatus.NOT_FOUND


def test_another_org_can_neither_flip_nor_delete_a_target(staging_client: TestClient) -> None:
    staging_client.put(TARGET, json=UP, headers=auth_headers(ORG_A))

    flipped = staging_client.put(TARGET, json=DOWN, headers=auth_headers(ORG_B))
    deleted = staging_client.delete(TARGET, headers=auth_headers(ORG_B))

    assert (flipped.status_code, deleted.status_code) == (HTTPStatus.NOT_FOUND, HTTPStatus.NOT_FOUND)
    assert staging_client.get(TARGET).status_code == HTTPStatus.OK


def test_a_deleted_target_is_gone(staging_client: TestClient, table: Table) -> None:
    staging_client.put(TARGET, json=UP, headers=auth_headers(ORG_A))

    assert staging_client.delete(TARGET, headers=auth_headers(ORG_A)).status_code == HTTPStatus.NO_CONTENT

    assert staging_client.get(TARGET).status_code == HTTPStatus.NOT_FOUND
    assert table.scan()["Items"] == []


@pytest.mark.parametrize(
    ("headers", "expected"),
    [({}, HTTPStatus.UNAUTHORIZED), (auth_headers(None), HTTPStatus.FORBIDDEN)],
)
def test_only_a_credential_bound_to_an_org_can_write(
    staging_client: TestClient, table: Table, headers: dict[str, str], expected: HTTPStatus
) -> None:
    switched = staging_client.put(TARGET, json=UP, headers=headers)
    deleted = staging_client.delete(TARGET, headers=headers)

    assert (switched.status_code, deleted.status_code) == (expected, expected)
    assert table.scan()["Items"] == []


@pytest.mark.parametrize("body", [{"status": 500}, {"status": 200, "location": "https://example.com"}, {}])
def test_a_target_takes_only_the_two_statuses(staging_client: TestClient, body: dict[str, object]) -> None:
    switched = staging_client.put(TARGET, json=body, headers=auth_headers(ORG_A))

    assert switched.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_a_guessable_target_id_is_refused(staging_client: TestClient) -> None:
    switched = staging_client.put("/e2e/target/homepage", json=UP, headers=auth_headers(ORG_A))

    assert switched.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_the_target_stays_out_of_the_api_document() -> None:
    document = _app("staging", _build_full_app).openapi()

    assert not [path for path in document["paths"] if path.startswith("/e2e/")]
