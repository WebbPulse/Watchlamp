"""The email feedback worker: consumes SES bounce and complaint events from their SQS queue.

SES publishes to an SNS topic that delivers each event raw to the queue, so a record's body
is the event itself. `app.domains.alerts.email_feedback` decides what an event changes: only
the org that sent the email is affected. A record that is not a valid event, or that fails to be stored, is
reported as a batch item failure, so SQS retries it and then moves it to the dead-letter
queue, which alarms. SES also publishes one plain-text notice when the topic is connected;
that is dropped.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import TYPE_CHECKING, Final, TypedDict

from pydantic import ValidationError
from webbpulse.logging import configure_logging

from app.domains.alerts.email_feedback import apply_feedback, email_feedback_repository, parse_feedback
from app.settings import get_settings

if TYPE_CHECKING:
    from app.domains.alerts.email_feedback import EmailFeedbackRepository

_log: Final = logging.getLogger(__name__)

TOPIC_CONNECTED_NOTICE: Final = "Successfully validated SNS topic"


class FeedbackRecord(TypedDict):
    """The fields of one SQS record the worker reads."""

    messageId: str
    body: str


class FeedbackBatch(TypedDict):
    """An SQS event source mapping's batch."""

    Records: list[FeedbackRecord]


class BatchItemFailure(TypedDict):
    """One record to leave on the queue for a retry."""

    itemIdentifier: str


class BatchResponse(TypedDict):
    """The partial batch response the event source mapping reads."""

    batchItemFailures: list[BatchItemFailure]


@lru_cache(maxsize=1)
def default_repository() -> EmailFeedbackRepository:
    """Configure logging and build the repository for the process settings, once per process.

    Returns:
        The repository.
    """
    settings = get_settings()
    configure_logging(service=f"watchlamp-{settings.environment}-email-feedback", environment=settings.environment)
    return email_feedback_repository(settings)


def _process(record: FeedbackRecord, repository: EmailFeedbackRepository) -> bool:
    """Act on one record.

    Args:
        record: The record.
        repository: Holds the confirmation records.

    Returns:
        True when the record is done with, False to retry it.
    """
    if record["body"].startswith(TOPIC_CONNECTED_NOTICE):
        return True
    try:
        apply_feedback(parse_feedback(record["body"]), repository)
    except ValidationError as error:
        _log.error(
            "email feedback rejected",
            extra={"message_id": record["messageId"], "errors": error.error_count()},
        )
        return False
    except Exception as error:  # noqa: BLE001
        _log.error(
            "email feedback failed",
            extra={"message_id": record["messageId"], "error": type(error).__name__},
        )
        return False
    return True


def handler(event: FeedbackBatch, context: object) -> BatchResponse:
    """Lambda entrypoint for the email feedback queue.

    Args:
        event: The SQS batch.
        context: The Lambda context, unused.

    Returns:
        The partial batch response.
    """
    del context
    repository = default_repository()
    return {
        "batchItemFailures": [
            {"itemIdentifier": record["messageId"]} for record in event["Records"] if not _process(record, repository)
        ]
    }
