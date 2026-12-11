"""The status page renderer's Lambda entrypoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

import boto3
import pytest

from app.domains.statuspages.models import PageComponent, StatusPage, Theme
from app.domains.statuspages.publisher import S3StatusPublisher, status_key
from app.domains.statuspages.repository import status_page_repository
from app.settings import Settings, get_settings
from app.status_worker import PageChange, build_refresher, handle, status_publisher
from tests.domains.statuspages.test_refresh import NOW, ORG

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_s3 import S3Client

BUCKET = "watchlamp-test-status-page"


@pytest.fixture
def s3(table: Table) -> S3Client:
    """Create the status page bucket in the mocked AWS.

    Args:
        table: The created single table, which starts the mock.

    Returns:
        The S3 client.
    """
    _ = table
    client: S3Client = boto3.client("s3", region_name="us-east-1")
    client.create_bucket(Bucket=BUCKET)
    return client


def test_a_change_names_its_monitors_singly_or_as_a_list() -> None:
    """Both detail shapes name their monitors, and naming none covers the whole org."""
    assert PageChange.model_validate({"org_id": ORG, "monitor_id": "mon-1"}).monitors() == {"mon-1"}
    assert PageChange.model_validate({"org_id": ORG, "monitor_ids": ["a", "b"], "kind": "x"}).monitors() == {"a", "b"}
    assert PageChange.model_validate({"org_id": ORG}).monitors() == frozenset()


def test_a_named_bucket_publishes_to_s3() -> None:
    """The bucket setting selects the S3 publisher."""
    publisher = status_publisher(Settings(status_page_bucket=BUCKET))

    assert isinstance(publisher, S3StatusPublisher)
    assert publisher.bucket == BUCKET


def test_bus_events_and_the_nightly_schedule_publish_to_the_bucket(s3: S3Client) -> None:
    """A state change renders the pages showing its monitor; the nightly run renders every page."""
    settings = get_settings().model_copy(update={"status_page_bucket": BUCKET})
    pages = status_page_repository(settings)
    for page_id, monitor_id in (("api", "mon-api"), ("web", "mon-web")):
        pages.create(
            StatusPage(
                page_id=page_id,
                org_id=ORG,
                slug=page_id,
                title=page_id,
                components=(PageComponent(monitor_id=monitor_id, name=monitor_id),),
                theme=Theme(),
                custom_domain=None,
                version=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
    refresher = build_refresher(settings)

    changed = handle(
        refresher,
        {"detail": {"org_id": ORG, "monitor_id": "mon-api"}},
    )
    assert changed == {"published": ["api"]}
    stored = s3.get_object(Bucket=BUCKET, Key=status_key("api"))
    assert stored["ContentType"] == "application/json"
    assert stored["CacheControl"] == "public, max-age=30"

    nightly = handle(refresher, {"action": "nightly"})
    assert sorted(nightly["published"]) == ["api", "web"]
    assert s3.get_object(Bucket=BUCKET, Key=status_key("web"))["ContentLength"] > 0
