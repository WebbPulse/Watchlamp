"""Publishing a rendered `status.json`."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domains.statuspages.publisher import (
    InMemoryStatusPublisher,
    S3StatusPublisher,
    StatusPublisher,
    status_key,
)


@dataclass
class RecordingS3:
    """An S3 client that records every object written.

    Attributes:
        calls: The keyword arguments of each `put_object` call.
    """

    calls: list[dict[str, object]] = field(default_factory=list)

    def put_object(
        self,
        *,
        Bucket: str,  # noqa: N803
        Key: str,  # noqa: N803
        Body: bytes,  # noqa: N803
        ContentType: str,  # noqa: N803
        CacheControl: str,  # noqa: N803
    ) -> object:
        """Record one write.

        Args:
            Bucket: The bucket.
            Key: The object key.
            Body: The object's bytes.
            ContentType: Its `Content-Type`.
            CacheControl: Its `Cache-Control`.

        Returns:
            An empty response.
        """
        self.calls.append(
            {"Bucket": Bucket, "Key": Key, "Body": Body, "ContentType": ContentType, "CacheControl": CacheControl}
        )
        return {}


def test_status_key() -> None:
    """Each page's document lives under its own prefix."""
    assert status_key("01J") == "pages/01J/status.json"


def test_s3_publisher_writes_json_with_a_short_cache() -> None:
    """The S3 publisher writes the page's key as JSON cached for 30 seconds."""
    client = RecordingS3()
    publisher: StatusPublisher = S3StatusPublisher(bucket="status-bucket", client=client)

    publisher.publish("page-1", b'{"status":"operational"}')

    assert client.calls == [
        {
            "Bucket": "status-bucket",
            "Key": "pages/page-1/status.json",
            "Body": b'{"status":"operational"}',
            "ContentType": "application/json",
            "CacheControl": "public, max-age=30",
        }
    ]


def test_in_memory_publisher_keeps_the_latest_document() -> None:
    """The fake keeps each page's latest document only."""
    publisher = InMemoryStatusPublisher()
    publisher.publish("page-1", b"one")
    publisher.publish("page-1", b"two")
    publisher.publish("page-2", b"other")

    assert publisher.latest("page-1") == b"two"
    assert publisher.latest("page-2") == b"other"
    assert publisher.latest("page-3") is None
