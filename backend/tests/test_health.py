"""The public probes, `/health`, `/ready` and `/`, exercised through HTTP."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.testclient import TestClient

from app.lambda_api import build
from app.version import VERSION
from app.wiring import build_app

if TYPE_CHECKING:
    import pytest
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

SHA = "0123456789abcdef0123456789abcdef01234567"


def test_health_reports_liveness_with_no_table(client: TestClient, dynamodb_resource: DynamoDBServiceResource) -> None:
    """`/health` answers 200 even when the table is missing, because it touches no dependency."""
    _ = dynamodb_resource
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["service"] == "watchlamp-api"
    assert body["version"] == VERSION
    assert "database" not in body


def test_health_reports_the_deployed_commit(aws_credentials: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """`/health` reports the commit the deploy stamped in `DEPLOY_COMMIT_SHA`."""
    _ = aws_credentials
    monkeypatch.setenv("DEPLOY_COMMIT_SHA", SHA)

    with TestClient(build_app()) as client:
        assert client.get("/health").json()["commit"] == SHA


def test_health_reports_a_null_commit_when_none_is_stamped(
    aws_credentials: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a stamped commit, `commit` is present and null."""
    _ = aws_credentials
    monkeypatch.delenv("DEPLOY_COMMIT_SHA", raising=False)
    monkeypatch.delenv("LAMBDA_TASK_ROOT", raising=False)

    with TestClient(build_app()) as client:
        body = client.get("/health").json()

    assert "commit" in body
    assert body["commit"] is None


def test_the_deployed_build_serves_health_without_building_a_domain(aws_credentials: None) -> None:
    """The deployed app answers `/health` from its shell, leaving every domain pending."""
    _ = aws_credentials
    app = build()

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200

    assert app.state.domain_loader.pending


def test_ready_answers_200_when_the_table_exists(client: TestClient, table: Table) -> None:
    """A reachable, active table makes `/ready` answer 200 with the database up."""
    _ = table
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "up"}


def test_ready_answers_503_when_the_table_is_missing(
    client: TestClient, dynamodb_resource: DynamoDBServiceResource
) -> None:
    """An unreachable table makes `/ready` answer 503 with a retry hint."""
    _ = dynamodb_resource
    response = client.get("/ready")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "2"


def test_root_names_the_service_and_version(client: TestClient) -> None:
    """The root route identifies the service and points at the liveness probe."""
    response = client.get("/")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "watchlamp-api"
    assert body["version"] == VERSION
    assert body["health"] == "/health"


def test_unknown_path_is_not_found(client: TestClient) -> None:
    """A path no router declares answers 404."""
    assert client.get("/does-not-exist").status_code == 404
