"""Where a rendered `status.json` is published, behind a protocol the renderer writes to.

In AWS the document goes to `s3://<bucket>/pages/<page_id>/status.json`, served by
CloudFront with a 30-second cache, so a page view never reaches a Lambda. Tests and local
runs use the in-memory publisher instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Protocol

STATUS_CONTENT_TYPE: Final = "application/json"
STATUS_CACHE_CONTROL: Final = "public, max-age=30"


def status_key(page_id: str) -> str:
    """Return the object key a page's `status.json` is stored at.

    Args:
        page_id: The page.

    Returns:
        The key, `pages/<page_id>/status.json`.
    """
    return f"pages/{page_id}/status.json"


class StatusPublisher(Protocol):
    """Publishes a page's rendered `status.json`."""

    def publish(self, page_id: str, document: bytes) -> None:
        """Publish one page's document, replacing the previous one.

        Args:
            page_id: The page.
            document: The rendered JSON.
        """
        ...


class ObjectPutter(Protocol):
    """The one S3 client call the S3 publisher makes."""

    def put_object(
        self,
        *,
        Bucket: str,  # noqa: N803
        Key: str,  # noqa: N803
        Body: bytes,  # noqa: N803
        ContentType: str,  # noqa: N803
        CacheControl: str,  # noqa: N803
    ) -> object:
        """Store one object.

        Args:
            Bucket: The bucket.
            Key: The object key.
            Body: The object's bytes.
            ContentType: Its `Content-Type`.
            CacheControl: Its `Cache-Control`.

        Returns:
            The client's response.
        """
        ...


@dataclass(frozen=True, slots=True)
class S3StatusPublisher:
    """Publishes each page's document to the status page bucket.

    Attributes:
        bucket: The status page bucket.
        client: The S3 client.
    """

    bucket: str
    client: ObjectPutter

    def publish(self, page_id: str, document: bytes) -> None:
        """Write one page's document with its JSON type and 30-second cache.

        Args:
            page_id: The page.
            document: The rendered JSON.
        """
        self.client.put_object(
            Bucket=self.bucket,
            Key=status_key(page_id),
            Body=document,
            ContentType=STATUS_CONTENT_TYPE,
            CacheControl=STATUS_CACHE_CONTROL,
        )


@dataclass(slots=True)
class InMemoryStatusPublisher:
    """Keeps each page's latest document in memory, for tests and local runs.

    Attributes:
        documents: The latest document of each page, by object key.
    """

    documents: dict[str, bytes] = field(default_factory=dict)

    def publish(self, page_id: str, document: bytes) -> None:
        """Keep one page's document, replacing the previous one.

        Args:
            page_id: The page.
            document: The rendered JSON.
        """
        self.documents[status_key(page_id)] = document

    def latest(self, page_id: str) -> bytes | None:
        """Return a page's latest document.

        Args:
            page_id: The page.

        Returns:
            The document, or None when none was published.
        """
        return self.documents.get(status_key(page_id))
